use crate::source::{
    ArtworkProvider, ArtworkQuery, ArtworkReference, ProviderContext, ProviderDiscoveryFuture,
};
use reqwest::{Client, StatusCode, Url};
use serde::Deserialize;
use std::collections::HashSet;
use std::time::Duration;

const SEARCH_URL: &str = "https://itunes.apple.com/search";
const LOOKUP_URL: &str = "https://itunes.apple.com/lookup";
const REQUEST_TIMEOUT: Duration = Duration::from_secs(20);
const SEARCH_LIMIT: usize = 25;
const ARTWORK_SIZE: u32 = 3000;

#[derive(Debug, Deserialize)]
struct SearchResponse {
    #[serde(default)]
    results: Vec<SearchAlbum>,
}

#[derive(Debug, Deserialize)]
struct SearchAlbum {
    #[serde(rename = "collectionId")]
    collection_id: u64,
    #[serde(rename = "collectionName")]
    collection_name: String,
    #[serde(rename = "artistName")]
    artist_name: String,
    #[serde(rename = "artworkUrl100", default)]
    artwork_url_100: String,
}

#[derive(Debug, Deserialize)]
struct ArtistSearchResponse {
    #[serde(default)]
    results: Vec<ArtistSearchResult>,
}

#[derive(Debug, Deserialize)]
struct ArtistSearchResult {
    #[serde(rename = "artistId")]
    artist_id: u64,
    #[serde(rename = "artistName")]
    artist_name: String,
    #[serde(rename = "artistLinkUrl", default)]
    artist_link_url: String,
}

pub struct ITunes {
    client: Client,
}

impl ITunes {
    pub fn new() -> Result<Self, String> {
        let client = Client::builder()
            .user_agent(concat!("SPLINED/", env!("CARGO_PKG_VERSION")))
            .timeout(REQUEST_TIMEOUT)
            .build()
            .map_err(|error| format!("Unable to create iTunes HTTP client: {error}"))?;

        Ok(Self { client })
    }

    pub async fn discover_artist(&self, artist: &str) -> Result<Vec<ArtworkReference>, String> {
        let artist = artist.trim();
        if artist.is_empty() {
            return Ok(Vec::new());
        }
        // The iTunes artist result has an identity and profile URL, but no
        // artist artwork URL. The public artist page exposes its actual artist
        // portrait as og:image; never substitute an album's artworkUrl100.
        let response = self
            .client
            .get(SEARCH_URL)
            .query(&[
                ("term", artist),
                ("media", "music"),
                ("entity", "musicArtist"),
                ("country", "us"),
                ("limit", "10"),
            ])
            .send()
            .await
            .map_err(|error| format!("Unable to search iTunes artists for {artist}: {error}"))?;
        if response.status() != StatusCode::OK {
            return Err(format!(
                "iTunes artist search for {artist} returned HTTP {}",
                response.status()
            ));
        }
        let found = response
            .json::<ArtistSearchResponse>()
            .await
            .map_err(|error| format!("Invalid iTunes artist search response: {error}"))?;
        let mut references = Vec::new();
        for result in found
            .results
            .into_iter()
            .filter(|result| super::same_artist_art_name(&result.artist_name, artist))
        {
            let Ok(profile) = Url::parse(&result.artist_link_url) else {
                continue;
            };
            if profile.scheme() != "https" || profile.host_str() != Some("music.apple.com") {
                continue;
            }
            let response = self.client.get(profile).send().await
                .and_then(reqwest::Response::error_for_status)
                .map_err(|error| format!("Unable to read the iTunes Artist profile: {error}"))?;
            let html = response.text().await
                .map_err(|error| format!("Unable to read the iTunes Artist profile: {error}"))?;
            if let Some(url) = artist_profile_artwork_url(&html) {
                references.push(ArtworkReference {
                    source: "itunes".to_string(),
                    id: result.artist_id.to_string(),
                    url,
                    front: true,
                    approved: true,
                    types: vec!["ArtistImage".to_string()],
                });
                if references.len() >= 3 { break; }
            }
        }
        Ok(references)
    }

    async fn search_query(
        &self,
        artist: &str,
        album: &str,
        term: &str,
    ) -> Result<Vec<SearchAlbum>, String> {
        let limit = SEARCH_LIMIT.to_string();

        let response = self
            .client
            .get(SEARCH_URL)
            .query(&[
                ("term", term),
                ("media", "music"),
                ("entity", "album"),
                ("limit", limit.as_str()),
            ])
            .send()
            .await
            .map_err(|error| format!("Unable to query iTunes for {artist} - {album}: {error}"))?;

        let status = response.status();
        let final_url = response.url().clone();

        if status != StatusCode::OK {
            return Err(format!(
                "iTunes search for {artist} - {album} returned HTTP {status} from {final_url}"
            ));
        }

        let body = response.text().await.map_err(|error| {
            format!(
                "Unable to read iTunes response for {artist} - {album} from {final_url}: {error}"
            )
        })?;

        let payload = serde_json::from_str::<SearchResponse>(&body).map_err(|error| {
            let preview: String = body.chars().take(500).collect();
            format!(
                "Invalid iTunes JSON for {artist} - {album} from {final_url}: {error}\nResponse preview: {preview}"
            )
        })?;

        Ok(payload.results)
    }

    async fn search_album(
        &self,
        artist: &str,
        album: &str,
    ) -> Result<Vec<ArtworkReference>, String> {
        let terms = [format!("{artist} {album}"), album.to_string()];
        let mut references = Vec::new();
        let mut seen = HashSet::new();

        for term in terms {
            for item in self.search_query(artist, album, &term).await? {
                if item.artwork_url_100.trim().is_empty()
                    || !artist_matches(&item.artist_name, artist)
                    || !title_matches(&item.collection_name, album)
                    || !seen.insert(item.collection_id)
                {
                    continue;
                }

                references.push(ArtworkReference {
                    source: "itunes".to_string(),
                    id: item.collection_id.to_string(),
                    url: high_resolution_artwork_url(&item.artwork_url_100, ARTWORK_SIZE),
                    front: true,
                    approved: true,
                    types: vec!["Front".to_string()],
                });
            }

            if !references.is_empty() {
                break;
            }
        }

        Ok(references)
    }

    async fn lookup_collections(
        &self,
        artist: &str,
        album: &str,
        collection_ids: &[String],
    ) -> Result<Vec<ArtworkReference>, String> {
        let mut references = Vec::new();
        let mut seen = HashSet::new();
        for collection_id in collection_ids {
            if !seen.insert(collection_id.to_string()) {
                continue;
            }
            let response = self
                .client
                .get(LOOKUP_URL)
                .query(&[("id", collection_id.as_str()), ("country", "US")])
                .send()
                .await
                .map_err(|error| {
                    format!("Unable to query iTunes collection {collection_id}: {error}")
                })?;
            if response.status() != StatusCode::OK {
                continue;
            }
            let payload = response.json::<SearchResponse>().await.map_err(|error| {
                format!("Invalid iTunes collection response for {collection_id}: {error}")
            })?;
            if let Some(item) = payload.results.into_iter().find(|item| {
                !item.artwork_url_100.trim().is_empty()
                    && artist_matches(&item.artist_name, artist)
                    && title_matches(&item.collection_name, album)
            }) {
                references.push(ArtworkReference {
                    source: "itunes".to_string(),
                    id: item.collection_id.to_string(),
                    url: high_resolution_artwork_url(&item.artwork_url_100, ARTWORK_SIZE),
                    front: true,
                    approved: true,
                    types: vec!["Front".to_string()],
                });
            }
        }
        Ok(references)
    }

    async fn discover_release_context(
        &self,
        context: &ProviderContext,
    ) -> Result<Vec<ArtworkReference>, String> {
        let artist = context.artist_credit.trim();
        let release_title = context.release_title.trim();

        if artist.is_empty() || release_title.is_empty() {
            return Ok(Vec::new());
        }

        if !context.apple_collection_ids.is_empty() {
            let direct = self
                .lookup_collections(artist, release_title, &context.apple_collection_ids)
                .await?;
            if !direct.is_empty() {
                return Ok(direct);
            }
        }

        let mut titles = Vec::new();

        if let Some(group_title) = context.release_group_title.as_deref() {
            let group_title = group_title.trim();
            if !group_title.is_empty() {
                titles.push(group_title.to_string());
            }
        }

        if !titles.iter().any(|title| same_text(title, release_title)) {
            titles.push(release_title.to_string());
        }

        let mut references = Vec::new();
        let mut seen = HashSet::new();

        for title in titles {
            for reference in self.search_album(artist, &title).await? {
                if seen.insert(reference.id.clone()) {
                    references.push(reference);
                }
            }
        }

        Ok(references)
    }
}

impl ArtworkProvider for ITunes {
    fn name(&self) -> &'static str {
        "itunes"
    }

    fn discover<'a>(
        &'a self,
        _query: &'a ArtworkQuery,
        context: &'a ProviderContext,
    ) -> ProviderDiscoveryFuture<'a> {
        Box::pin(async move { self.discover_release_context(context).await })
    }
}

fn high_resolution_artwork_url(url: &str, size: u32) -> String {
    let replacement = format!("{size}x{size}bb");
    url.replacen("100x100bb", &replacement, 1)
}

fn artist_profile_artwork_url(html: &str) -> Option<String> {
    let meta = regex::Regex::new(r#"(?i)<meta\s+[^>]*property=["']og:image["'][^>]*content=["']([^"']+)"#).ok()?;
    let value = meta.captures(html)?.get(1)?.as_str().replace("&amp;", "&");
    let mut url = Url::parse(&value).ok()?;
    if url.scheme() != "https"
        || !url.host_str()?.ends_with(".mzstatic.com")
        || !url.path().starts_with("/image/thumb/")
    {
        return None;
    }
    let path = url.path();
    let (prefix, size) = path.rsplit_once('/')?;
    let (_, extension) = size.rsplit_once('.')?;
    let extension = extension.to_ascii_lowercase();
    if !["jpg", "jpeg", "png", "webp"].contains(&extension.as_str()) {
        return None;
    }
    url.set_path(&format!("{prefix}/1200x1200bb.{extension}"));
    Some(url.to_string())
}

fn normalized(value: &str) -> String {
    value
        .chars()
        .flat_map(char::to_lowercase)
        .filter(|character| character.is_alphanumeric())
        .collect()
}

fn same_text(left: &str, right: &str) -> bool {
    normalized(left) == normalized(right)
}

fn artist_matches(found: &str, requested: &str) -> bool {
    if same_text(found, requested) {
        return true;
    }
    let found = found
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
        .to_ascii_lowercase();
    let requested = requested
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
        .to_ascii_lowercase();
    !found.is_empty()
        && !requested.is_empty()
        && (found.starts_with(&(requested.clone() + " ")) || requested.starts_with(&(found + " ")))
}

pub fn apple_collection_id_from_url(url: &str) -> Option<String> {
    let lower = url.trim().to_ascii_lowercase();
    if !(lower.starts_with("https://music.apple.com/")
        || lower.starts_with("http://music.apple.com/")
        || lower.starts_with("https://itunes.apple.com/")
        || lower.starts_with("http://itunes.apple.com/"))
    {
        return None;
    }
    let album_position = lower.find("/album/")?;
    let tail = &lower[album_position + "/album/".len()..];
    tail.split(['/', '?', '#'])
        .filter_map(|part| {
            let digits = part.strip_prefix("id").unwrap_or(part);
            (!digits.is_empty() && digits.bytes().all(|byte| byte.is_ascii_digit()))
                .then(|| digits.to_string())
        })
        .next_back()
}

fn title_matches(found: &str, requested: &str) -> bool {
    let found = normalized(found);
    let requested = normalized(requested);

    !found.is_empty()
        && !requested.is_empty()
        && (found == requested || found.starts_with(&requested) || requested.starts_with(&found))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn search_response_parses_album_identity_and_artwork() {
        let json = r#"
        {
            "resultCount": 1,
            "results": [
                {
                    "collectionId": 573962245,
                    "collectionName": "Unorthodox Jukebox",
                    "artistName": "Bruno Mars",
                    "artworkUrl100": "https://is1-ssl.mzstatic.com/image/thumb/Music/v4/example/100x100bb.jpg"
                }
            ]
        }
        "#;

        let response: SearchResponse = serde_json::from_str(json).expect("fixture should parse");

        assert_eq!(response.results.len(), 1);
        assert_eq!(response.results[0].collection_id, 573962245);
        assert_eq!(response.results[0].artist_name, "Bruno Mars");
        assert_eq!(response.results[0].collection_name, "Unorthodox Jukebox");
    }

    #[test]
    fn artist_page_artwork_is_not_confused_with_album_art() {
        let found: ArtistSearchResponse = serde_json::from_str(
            r#"{"results":[{"artistId":405340,"artistName":"10cc","artistLinkUrl":"https://music.apple.com/us/artist/10cc/405340"}]}"#,
        ).unwrap();
        assert_eq!(found.results[0].artist_name, "10cc");
        let html = r#"<meta property="og:image" content="https://is1-ssl.mzstatic.com/image/thumb/Features125/example/pr_source.png/1200x630cw.png">"#;
        assert_eq!(
            artist_profile_artwork_url(html).as_deref(),
            Some(
                "https://is1-ssl.mzstatic.com/image/thumb/Features125/example/pr_source.png/1200x1200bb.png"
            )
        );
        assert!(
            artist_profile_artwork_url(
                r#"<meta property="og:image" content="https://evil.example/cover.jpg">"#
            )
            .is_none()
        );
    }

    #[test]
    fn missing_results_defaults_to_empty() {
        let response: SearchResponse = serde_json::from_str("{}").expect("fixture should parse");
        assert!(response.results.is_empty());
    }

    #[test]
    fn high_resolution_artwork_url_replaces_apple_size_token() {
        assert_eq!(
            high_resolution_artwork_url(
                "https://is1-ssl.mzstatic.com/image/thumb/Music/v4/example/100x100bb.jpg",
                3000,
            ),
            "https://is1-ssl.mzstatic.com/image/thumb/Music/v4/example/3000x3000bb.jpg"
        );
    }

    #[test]
    fn unknown_artwork_url_shape_is_preserved() {
        let url = "https://example.invalid/cover.jpg";
        assert_eq!(high_resolution_artwork_url(url, 3000), url);
    }

    #[test]
    fn matching_ignores_case_space_and_punctuation() {
        assert!(same_text("Bruno Mars", "BRUNO MARS"));
        assert!(same_text("AC/DC", "ACDC"));
    }

    #[test]
    fn title_match_allows_provider_edition_suffix() {
        assert!(title_matches(
            "Unorthodox Jukebox (Deluxe Edition)",
            "Unorthodox Jukebox"
        ));
    }

    #[test]
    fn title_match_allows_musicbrainz_edition_suffix() {
        assert!(title_matches(
            "Unorthodox Jukebox",
            "Unorthodox Jukebox (Hi-Res Version)"
        ));
    }

    #[test]
    fn title_match_rejects_unrelated_album() {
        assert!(!title_matches("24K Magic", "Unorthodox Jukebox"));
    }

    #[test]
    fn apple_relationship_urls_accept_slugged_and_current_album_forms() {
        assert_eq!(
            apple_collection_id_from_url("https://music.apple.com/us/album/1658654996"),
            Some("1658654996".to_string())
        );
        assert_eq!(
            apple_collection_id_from_url(
                "https://itunes.apple.com/us/album/just-push-play/id571803416"
            ),
            Some("571803416".to_string())
        );
    }
}
