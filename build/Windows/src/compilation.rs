//! Curated-compilation authority and MusicBrainz match projection.
//!
//! Eligibility is explicit: the representative track has no Album/Release
//! MBID. The local Album title is never used as MusicBrainz identity. Local
//! Recording/Artist IDs are the only fallback identity. Filename, Artist text,
//! and Track Title text are never used to invent MusicBrainz matches.

use crate::comp_report_policy::{
    CompReportPolicy, PolicySnapshot, artist_names_compatible as policy_artist_names_compatible,
    artist_similarity_score, policy_snapshot,
};
use crate::config::Config;
use crate::media_database::{RecordingReleaseCacheRow, cache_recording_releases};
use crate::musicbrainz::{
    MusicBrainzClient, RecordingLookup, RecordingRelease, RecordingSearchHit, WorkRecording,
};
use crate::scan_musicbrainz::LocalTrackEvidence;
use serde::{Deserialize, Serialize};
use std::collections::{HashMap, HashSet};
use std::sync::{Mutex, OnceLock};

const MAX_WORK_RECORDING_LOOKUPS: usize = 8;
const MUSICBRAINZ_EMBEDDED_RELEASE_LIMIT: usize = 25;
const MAX_INTERACTIVE_RECORDING_RELEASES: usize = 500;
const MAX_INTERACTIVE_RESOLUTION_CACHE: usize = 128;
const ADVANCED_EDITIONS_PER_FAMILY: usize = 20;
const ADVANCED_EDITION_LIMIT: usize = 100;

static INTERACTIVE_RESOLUTION_CACHE: OnceLock<Mutex<HashMap<String, MusicBrainzResolution>>> =
    OnceLock::new();

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum ReleaseClass {
    Album,
    Single,
    Ep,
    Soundtrack,
    Compilation,
    Broadcast,
    Other,
}

impl ReleaseClass {
    pub fn rank(self) -> u8 {
        match self {
            Self::Album => 0,
            Self::Single => 1,
            Self::Ep => 2,
            Self::Soundtrack => 3,
            Self::Compilation => 4,
            Self::Broadcast => 5,
            Self::Other => 6,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct MusicBrainzMatch {
    pub recording_mbid: String,
    pub recording_title: String,
    pub recording_artist: String,
    pub artist_mbids: Vec<String>,
    pub release_mbid: String,
    pub release_group_mbid: Option<String>,
    pub release_group_title: Option<String>,
    pub release_class: ReleaseClass,
    pub release_title: String,
    pub release_artist: String,
    pub release_date: Option<String>,
    pub country: Option<String>,
    pub score: u16,
    #[serde(default)]
    pub verified_recording_id: bool,
    pub url: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MusicBrainzResolution {
    pub matches: Vec<MusicBrainzMatch>,
    pub warnings: Vec<String>,
    pub lookup_incomplete: bool,
    pub identity_status: String,
    pub identity_message: String,
    pub recording_status: String,
    pub artist_status: String,
    pub friendly_artist: String,
    pub friendly_title: String,
    pub used_fuzzy_search: bool,
    pub focused_artist_mbid: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, serde::Deserialize)]
pub struct AdvancedMusicBrainzSearch {
    pub link: String,
    pub artist: String,
    pub album: String,
    #[serde(default)]
    pub track: String,
    pub recording_id: String,
    pub artist_id: String,
}

impl AdvancedMusicBrainzSearch {
    fn linked_entity(&self) -> Result<Option<(String, String)>, String> {
        if self.link.trim().is_empty() {
            return Ok(None);
        }
        let error =
            || "Enter a MusicBrainz Artist, Recording, Release or Release Group URL.".to_string();
        let link = reqwest::Url::parse(self.link.trim()).map_err(|_| error())?;
        if !matches!(link.scheme(), "https" | "http")
            || !matches!(
                link.host_str(),
                Some("musicbrainz.org" | "www.musicbrainz.org")
            )
            || !link.username().is_empty() || link.password().is_some() || link.port().is_some()
        {
            return Err(error());
        }
        let mut parts = link.path_segments().ok_or_else(error)?;
        let kind = parts
            .next()
            .filter(|kind| matches!(*kind, "artist" | "recording" | "release" | "release-group"))
            .ok_or_else(error)?;
        let id = parts.next().and_then(one_mbid).ok_or_else(error)?;
        Ok(Some((kind.to_owned(), id)))
    }
}

impl MusicBrainzResolution {
    fn failed(
        message: impl Into<String>,
        recording_status: &str,
        artist_status: &str,
        friendly_artist: impl Into<String>,
        friendly_title: impl Into<String>,
    ) -> Self {
        let message = message.into();
        Self {
            matches: Vec::new(),
            warnings: vec![message.clone()],
            lookup_incomplete: false,
            identity_status: "failed".to_string(),
            identity_message: message,
            recording_status: recording_status.to_string(),
            artist_status: artist_status.to_string(),
            friendly_artist: friendly_artist.into(),
            friendly_title: friendly_title.into(),
            used_fuzzy_search: false,
            focused_artist_mbid: None,
        }
    }

    fn can_cache(&self) -> bool {
        !self.lookup_incomplete && !self.matches.is_empty() && self.artist_status == "valid"
    }
}

#[derive(Default)]
struct TitleReleaseMatches {
    matches: Vec<MusicBrainzMatch>,
    lookup_error: Option<String>,
}

pub struct CompilationMatchCache {
    recording: HashMap<String, Vec<MusicBrainzMatch>>,
    browser: HashMap<String, Vec<MusicBrainzMatch>>,
    policy_snapshot: PolicySnapshot,
}

impl Default for CompilationMatchCache {
    fn default() -> Self {
        Self {
            recording: HashMap::new(),
            browser: HashMap::new(),
            policy_snapshot: policy_snapshot(),
        }
    }
}

impl CompilationMatchCache {
    pub fn policy_revision(&self) -> i64 {
        self.policy_snapshot.revision
    }

    pub fn policy(&self) -> CompReportPolicy {
        self.policy_snapshot.policy.clone()
    }

    pub async fn automatic_matches(
        &mut self,
        client: &MusicBrainzClient,
        config: &Config,
        recording_mbid: Option<&str>,
        local_artist_mbids: &[String],
        artist: &str,
        title: &str,
    ) -> MusicBrainzResolution {
        self.resolve_identity_matches(
            client,
            Some(config),
            recording_mbid,
            local_artist_mbids,
            artist,
            title,
        )
        .await
    }

    async fn resolve_identity_matches(
        &mut self,
        client: &MusicBrainzClient,
        config: Option<&Config>,
        recording_mbid: Option<&str>,
        local_artist_mbids: &[String],
        artist: &str,
        title: &str,
    ) -> MusicBrainzResolution {
        let cache_key = format!(
            "{}|{}|{}|{}|{}|{}",
            if config.is_some() {
                "automatic"
            } else {
                "browser"
            },
            recording_mbid.unwrap_or("").trim().to_ascii_lowercase(),
            artist_key(local_artist_mbids),
            artist.trim().to_ascii_lowercase(),
            title.trim().to_ascii_lowercase(),
            self.policy_snapshot.revision,
        );
        if let Some(cached) = INTERACTIVE_RESOLUTION_CACHE
            .get_or_init(|| Mutex::new(HashMap::new()))
            .lock()
            .ok()
            .and_then(|cache| cache.get(&cache_key).cloned())
        {
            return cached;
        }
        let resolution = self
            .resolve_identity_matches_uncached(
                client,
                config,
                recording_mbid,
                local_artist_mbids,
                artist,
                title,
            )
            .await;
        if resolution.can_cache()
            && let Ok(mut cache) = INTERACTIVE_RESOLUTION_CACHE
                .get_or_init(|| Mutex::new(HashMap::new()))
                .lock()
        {
            if cache.len() >= MAX_INTERACTIVE_RESOLUTION_CACHE {
                cache.clear();
            }
            cache.insert(cache_key, resolution.clone());
        }
        resolution
    }

    async fn resolve_identity_matches_uncached(
        &mut self,
        client: &MusicBrainzClient,
        config: Option<&Config>,
        recording_mbid: Option<&str>,
        local_artist_mbids: &[String],
        artist: &str,
        title: &str,
    ) -> MusicBrainzResolution {
        let policy = self.policy_snapshot.policy.clone();
        let mut validated_artist = None;
        let mut last_lookup_error = None;
        for artist_mbid in local_artist_mbids {
            match client.lookup_artist(artist_mbid).await {
                Ok(lookup)
                    if std::iter::once(&lookup.name)
                        .chain(&lookup.aliases)
                        .any(|name| {
                            policy_artist_names_compatible(artist, name, &policy)
                                || primary_comp_credit(artist).is_some_and(|primary| {
                                    policy_artist_names_compatible(primary, name, &policy)
                                })
                        }) =>
                {
                    validated_artist = Some((artist_mbid.clone(), lookup.name));
                    break;
                }
                Ok(_) => {}
                Err(error) => last_lookup_error = Some(error),
            }
        }
        let mut artist_recovery_warning = None;
        if validated_artist.is_none() && policy.artist_identity.musicbrainz_artist_search.enabled {
            let names = std::iter::once(artist).chain(primary_comp_credit(artist));
            let query = names
                .map(|name| {
                    let name = escape_lucene_phrase(name);
                    format!("\"{name}\"")
                })
                .collect::<Vec<_>>()
                .join(" OR ");
            match client
                .search_artists(
                    &query,
                    policy.artist_identity.musicbrainz_artist_search.limit,
                )
                .await
            {
                Ok(mut hits) => {
                    let mut hits = hits
                        .drain(..)
                        .filter_map(|hit| {
                            if hit.score
                                < policy
                                    .artist_identity
                                    .musicbrainz_artist_search
                                    .minimum_score
                            {
                                return None;
                            }
                            let similarity = |input| {
                                std::iter::once(&hit.name)
                                    .chain(&hit.aliases)
                                    .map(|name| artist_similarity_score(input, name, &policy))
                                    .max()
                                    .unwrap_or_default()
                            };
                            let full = similarity(artist);
                            let score = full.max(primary_comp_credit(artist).map_or(0, similarity));
                            (score >= policy.artist_identity.local_artist_alias.minimum_score)
                                .then_some((
                                    full >= policy.artist_identity.local_artist_alias.minimum_score,
                                    score,
                                    hit,
                                ))
                        })
                        .collect::<Vec<_>>();
                    hits.sort_by(|left, right| {
                        (right.0, right.1, right.2.score)
                            .cmp(&(left.0, left.1, left.2.score))
                            .then_with(|| {
                                left.2.name.to_lowercase().cmp(&right.2.name.to_lowercase())
                            })
                            .then_with(|| left.2.id.cmp(&right.2.id))
                    });
                    if let Some((_, _, hit)) = hits.into_iter().next() {
                        artist_recovery_warning = Some(format!(
                            "Tagged Artist identity was missing or mismatched; recovered {} by selected-Artist name search.",
                            hit.name
                        ));
                        validated_artist = Some((hit.id, hit.name));
                    }
                }
                Err(error) => last_lookup_error = Some(error),
            }
        }
        let Some((focused_artist_mbid, friendly_artist)) = validated_artist else {
            return MusicBrainzResolution::failed(
                last_lookup_error.unwrap_or_else(|| {
                    format!("No MusicBrainz Artist name matched the selected artist {artist}.")
                }),
                if recording_mbid.is_some() {
                    "pending"
                } else {
                    "invalid"
                },
                "invalid",
                artist,
                title,
            );
        };
        let focused_artist_ids = vec![focused_artist_mbid.clone()];

        let mut verified_recording_without_release = false;
        let exact_error = if let Some(recording_mbid) =
            recording_mbid.filter(|value| !value.trim().is_empty())
        {
            let exact = if let Some(config) = config {
                self.recording_matches(client, config, recording_mbid, &focused_artist_ids)
                    .await
            } else {
                self.browser_matches_exact(client, recording_mbid, &focused_artist_ids)
                    .await
            };
            match exact {
                Ok(mut matches) if !matches.is_empty() => {
                    // A tagged Recording can have only one eligible release even
                    // though MusicBrainz knows other recordings of the same song
                    // by this artist. Keep the exact result authoritative, but
                    // offer those title matches as visibly lower-score choices.
                    // This never broadens the Artist MBID constraint.
                    let mut supplemental_warnings = Vec::new();
                    let needs_artist_album = !has_focused_artist_album(&matches, &friendly_artist);
                    if release_family_count(&matches) <= 1 || needs_artist_album {
                        match self.artist_title_suggestions(
                            client,
                            &focused_artist_mbid,
                            &friendly_artist,
                            title,
                            false,
                            false,
                        )
                        .await
                        {
                            Ok(mut alternatives) => {
                                // 100 denotes the exact tagged Recording; a
                                // different Recording must not look identical.
                                for alternative in &mut alternatives.matches {
                                    if !alternative
                                        .recording_mbid
                                        .eq_ignore_ascii_case(recording_mbid)
                                    {
                                        alternative.score = alternative
                                            .score
                                            .min(policy.recording_search.maximum_non_exact_score);
                                    }
                                }
                                matches.extend(alternatives.matches);
                                supplemental_warnings.extend(alternatives.lookup_error.map(|error| {
                                    format!("Some artist/title suggestions were unavailable: {error}")
                                }));
                            }
                            Err(error) => supplemental_warnings.push(format!(
                                "Additional artist/title suggestions were unavailable: {error}"
                            )),
                        }
                    }
                    if needs_artist_album {
                        match same_title_artist_album_matches(
                            client,
                            &focused_artist_mbid,
                            &friendly_artist,
                            title,
                            &policy,
                        )
                        .await
                        {
                            Ok(alternatives) => {
                                matches.extend(alternatives.matches);
                                supplemental_warnings.extend(alternatives.lookup_error.map(|error| {
                                    format!("Some artist-album suggestions were unavailable: {error}")
                                }));
                            }
                            Err(error) => supplemental_warnings.push(format!(
                                "Additional artist-album suggestions were unavailable: {error}"
                            )),
                        }
                    }
                    finalize_interactive_matches(&mut matches);
                    let has_alternatives = matches.iter().any(|item| item.score < 95);
                    let friendly_title = matches
                        .first()
                        .map(|item| item.recording_title.clone())
                        .filter(|value| !value.trim().is_empty())
                        .unwrap_or_else(|| title.to_string());
                    return MusicBrainzResolution {
                        matches,
                        lookup_incomplete: !supplemental_warnings.is_empty(),
                        warnings: artist_recovery_warning
                            .into_iter()
                            .chain(supplemental_warnings)
                            .collect(),
                        identity_status: "valid".to_string(),
                        identity_message: if has_alternatives {
                            format!(
                                "Validated Recording and Artist identity: {friendly_artist} — {friendly_title}. Lower-percentage results are same-artist title suggestions, not the tagged Recording ID."
                            )
                        } else {
                            format!(
                                "Validated Recording and Artist identity: {friendly_artist} — {friendly_title}"
                            )
                        },
                        recording_status: "valid".to_string(),
                        artist_status: "valid".to_string(),
                        friendly_artist,
                        friendly_title,
                        used_fuzzy_search: has_alternatives,
                        focused_artist_mbid: Some(focused_artist_mbid),
                    };
                }
                Ok(_) => {
                    verified_recording_without_release = true;
                    // Automatic COMP choices exclude Remix/Live releases. If
                    // that leaves no containing release, expose official
                    // releases of the *same* verified Recording for manual
                    // artwork-source review before trying title recovery.
                    if config.is_some()
                        && let Ok(mut matches) = self
                            .browser_matches_exact(client, recording_mbid, &focused_artist_ids)
                            .await
                        && !matches.is_empty()
                    {
                        finalize_interactive_matches(&mut matches);
                        return MusicBrainzResolution {
                            matches,
                            lookup_incomplete: false,
                            warnings: vec!["No release met the automatic COMP policy; official releases containing the verified Recording are available for manual artwork review.".to_string()],
                            identity_status: "valid".to_string(),
                            identity_message: format!(
                                "Validated Recording and Artist identity: {friendly_artist} — {title}. Review a containing release to search artwork sources; this does not assign an Album ID to the COMP track."
                            ),
                            recording_status: "valid".to_string(),
                            artist_status: "valid".to_string(),
                            friendly_artist,
                            friendly_title: title.to_string(),
                            used_fuzzy_search: false,
                            focused_artist_mbid: Some(focused_artist_mbid),
                        };
                    }
                    "The Recording and Artist IDs are valid, but no eligible official release was found through the Recording or its related Work.".to_string()
                }
                Err(error) => error,
            }
        } else {
            "The track has no valid MusicBrainz Recording ID.".to_string()
        };

        match self.artist_title_suggestions(
            client,
            &focused_artist_mbid,
            &friendly_artist,
            title,
            true,
            false,
        )
        .await
        {
            Ok(TitleReleaseMatches { mut matches, lookup_error }) if !matches.is_empty() => {
                finalize_interactive_matches(&mut matches);
                let warning = exact_error.clone();
                MusicBrainzResolution {
                    matches,
                    lookup_incomplete: lookup_error.is_some(),
                    warnings: artist_recovery_warning
                        .clone()
                        .into_iter()
                        .chain(std::iter::once(warning.clone()))
                        .chain(lookup_error)
                        .collect(),
                    identity_status: if verified_recording_without_release {
                        "valid"
                    } else {
                        "invalid"
                    }
                    .to_string(),
                    identity_message: if verified_recording_without_release {
                        format!(
                            "{warning} Artist-restricted title suggestions are shown for manual artwork-source review; they are not the tagged Recording."
                        )
                    } else {
                        format!(
                            "{warning} Artist-restricted title recovery is shown below; choose a release or correct Advanced IDs."
                        )
                    },
                    recording_status: if verified_recording_without_release {
                        "valid"
                    } else {
                        "invalid"
                    }
                    .to_string(),
                    artist_status: "valid".to_string(),
                    friendly_artist,
                    friendly_title: title.to_string(),
                    used_fuzzy_search: true,
                    focused_artist_mbid: Some(focused_artist_mbid),
                }
            }
            Ok(outcome) => {
                let mut result = MusicBrainzResolution::failed(
                    exact_error,
                    if verified_recording_without_release {
                        "valid"
                    } else {
                        "invalid"
                    },
                    "valid",
                    friendly_artist,
                    title,
                );
                if let Some(warning) = artist_recovery_warning.clone() {
                    result.warnings.insert(0, warning);
                }
                result.lookup_incomplete = outcome.lookup_error.is_some();
                result.warnings.extend(outcome.lookup_error);
                if verified_recording_without_release {
                    result.identity_status = "valid".to_string();
                }
                result.focused_artist_mbid = Some(focused_artist_mbid);
                result
            }
            Err(error) => {
                let mut result = MusicBrainzResolution::failed(
                    format!(
                        "{} Artist-restricted recovery also failed: {error}",
                        exact_error
                    ),
                    if verified_recording_without_release {
                        "valid"
                    } else {
                        "invalid"
                    },
                    "valid",
                    friendly_artist,
                    title,
                );
                result.lookup_incomplete = true;
                if let Some(warning) = artist_recovery_warning.clone() {
                    result.warnings.insert(0, warning);
                }
                if verified_recording_without_release {
                    result.identity_status = "valid".to_string();
                }
                result.focused_artist_mbid = Some(focused_artist_mbid);
                result
            }
        }
    }

    pub async fn recording_matches(
        &mut self,
        client: &MusicBrainzClient,
        config: &Config,
        recording_mbid: &str,
        local_artist_mbids: &[String],
    ) -> Result<Vec<MusicBrainzMatch>, String> {
        if local_artist_mbids.is_empty() {
            return Err(
                "Track has no valid embedded MusicBrainz Artist ID for its Recording ID."
                    .to_string(),
            );
        }
        let cache_key = format!(
            "{}|{}",
            recording_mbid.trim().to_ascii_lowercase(),
            artist_key(local_artist_mbids)
        );
        if let Some(cached) = self.recording.get(&cache_key) {
            return Ok(cached.clone());
        }
        let artist_mbids_key = artist_key(local_artist_mbids);
        let lookup = client.lookup_recording_releases(recording_mbid).await?;
        let canonical_recording_mbid = lookup.id.clone();
        let work_mbids = lookup.work_mbids.clone();
        let direct_artist_matches = ids_subset(local_artist_mbids, &lookup.artist_mbids);
        let mut matches = if direct_artist_matches {
            project_releases(
                &lookup.id,
                &lookup.title,
                &lookup.artist_credit,
                &lookup.artist_mbids,
                lookup.releases,
                100,
                true,
            )
        } else {
            Vec::new()
        };
        let used_work_fallback = release_family_count(&matches) <= 1 && !work_mbids.is_empty();
        if used_work_fallback {
            matches.extend(
                work_fallback_matches(
                    client,
                    &canonical_recording_mbid,
                    &work_mbids,
                    local_artist_mbids,
                    true,
                )
                .await?,
            );
            finalize_interactive_matches(&mut matches);
        }
        if matches.is_empty() && !direct_artist_matches {
            return Err(
                "MusicBrainz Recording Artist IDs do not match the locally tagged Artist IDs, and its Work has no Recording for that Artist ID."
                    .to_string(),
            );
        }
        // MusicBrainz can redirect a merged Recording MBID to its canonical
        // identity. The SQL parent row is keyed by the requested/tagged MBID,
        // while projected children correctly carry the canonical MBID; mixing
        // those identities would violate the candidate foreign key. Return the
        // canonical live result and leave that redirected lookup uncached.
        if !used_work_fallback
            && recording_cache_identity_matches(recording_mbid, &canonical_recording_mbid)
        {
            let cache_rows = matches
                .iter()
                .enumerate()
                .map(|(rank, item)| RecordingReleaseCacheRow {
                    recording_mbid: item.recording_mbid.clone(),
                    release_mbid: item.release_mbid.clone(),
                    release_group_mbid: item.release_group_mbid.clone(),
                    release_class: format!("{:?}", item.release_class).to_ascii_lowercase(),
                    class_rank: item.release_class.rank(),
                    candidate_rank: rank,
                    release_title: item.release_title.clone(),
                    release_artist: item.release_artist.clone(),
                    artist_mbids_key: artist_key(&item.artist_mbids),
                    release_date: item.release_date.clone(),
                })
                .collect::<Vec<_>>();
            cache_recording_releases(
                config,
                &canonical_recording_mbid,
                &artist_mbids_key,
                &cache_rows,
            )?;
        }
        self.recording.insert(cache_key, matches.clone());
        Ok(matches)
    }

    pub async fn browser_matches(
        &mut self,
        client: &MusicBrainzClient,
        recording_mbid: Option<&str>,
        local_artist_mbids: &[String],
        artist: &str,
        title: &str,
    ) -> Result<Vec<MusicBrainzMatch>, String> {
        Ok(self
            .resolve_identity_matches(
                client,
                None,
                recording_mbid,
                local_artist_mbids,
                artist,
                title,
            )
            .await
            .matches)
    }

    async fn browser_matches_exact(
        &mut self,
        client: &MusicBrainzClient,
        recording_mbid: &str,
        local_artist_mbids: &[String],
    ) -> Result<Vec<MusicBrainzMatch>, String> {
        let key = format!(
            "{}|{}",
            recording_mbid.trim().to_ascii_lowercase(),
            artist_key(local_artist_mbids)
        );
        if let Some(cached) = self.browser.get(&key) {
            return Ok(cached.clone());
        }
        if local_artist_mbids.is_empty() {
            return Err(
                "Track has no valid embedded MusicBrainz Artist ID for its Recording ID."
                    .to_string(),
            );
        }
        let lookup = client.lookup_recording_releases(recording_mbid).await?;
        let canonical_recording_mbid = lookup.id.clone();
        let work_mbids = lookup.work_mbids.clone();
        let direct_artist_matches = ids_subset(local_artist_mbids, &lookup.artist_mbids);
        let releases = if direct_artist_matches
            && lookup.releases.len() >= MUSICBRAINZ_EMBEDDED_RELEASE_LIMIT
            && !lookup.releases.iter().any(|release| {
                classify_release(release) == Some(ReleaseClass::Album)
                    && ids_subset(local_artist_mbids, &release.artist_mbids)
            }) {
            client
                .browse_recording_releases(
                    &canonical_recording_mbid,
                    MAX_INTERACTIVE_RECORDING_RELEASES,
                )
                .await
                .unwrap_or(lookup.releases)
        } else {
            lookup.releases
        };
        let mut matches = if direct_artist_matches {
            project_releases(
                &lookup.id,
                &lookup.title,
                &lookup.artist_credit,
                &lookup.artist_mbids,
                releases,
                100,
                true,
            )
        } else {
            Vec::new()
        };
        if release_family_count(&matches) <= 1 && !work_mbids.is_empty() {
            matches.extend(
                work_fallback_matches(
                    client,
                    &canonical_recording_mbid,
                    &work_mbids,
                    local_artist_mbids,
                    false,
                )
                .await?,
            );
        }
        if matches.is_empty() && !direct_artist_matches {
            return Err(
                "MusicBrainz Recording Artist IDs do not match the locally tagged Artist IDs, and its Work has no Recording for that Artist ID."
                    .to_string(),
            );
        }
        finalize_interactive_matches(&mut matches);
        self.browser.insert(key, matches.clone());
        Ok(matches)
    }

    pub async fn edited_authority_matches(
        &mut self,
        client: &MusicBrainzClient,
        recording_value: &str,
        artist_value: &str,
        _release_value: &str,
        artist: &str,
        title: &str,
    ) -> Result<MusicBrainzResolution, String> {
        let recording_ids = extract_mbids(recording_value);
        if recording_ids.len() != 1 {
            return Err("Recording ID must be one canonical MusicBrainz UUID.".to_string());
        }
        let artist_ids = extract_mbids(artist_value);
        if artist_ids.is_empty()
            || !artist_value
                .split(|ch: char| ch.is_whitespace() || matches!(ch, ',' | ';' | '/' | '\\' | '|'))
                .filter(|part| !part.is_empty())
                .all(|part| one_mbid(part).is_some())
        {
            return Err("Artist IDs must be canonical MusicBrainz UUIDs.".to_string());
        }
        Ok(self
            .resolve_identity_matches(
                client,
                None,
                recording_ids.first().map(String::as_str),
                &artist_ids,
                artist,
                title,
            )
            .await)
    }

    pub async fn advanced_matches(
        &mut self,
        client: &MusicBrainzClient,
        input: &AdvancedMusicBrainzSearch,
        current_artist: &str,
        title: &str,
        focused_artist_id: Option<&str>,
    ) -> Result<MusicBrainzResolution, String> {
        let fields = [&input.link, &input.artist, &input.album, &input.track, &input.recording_id, &input.artist_id];
        if fields.iter().all(|field| field.trim().is_empty()) {
            return Err("Enter at least one MusicBrainz search field.".into());
        }
        if fields.iter().any(|field| field.chars().count() > 512) {
            return Err("MusicBrainz search fields must be at most 512 characters.".into());
        }
        let link = input.linked_entity()?;
        let linked_id = |kind: &str| {
            link.as_ref()
                .filter(|(entity, _)| entity == kind)
                .map(|(_, id)| id.as_str())
        };
        if let Some((kind, id)) = link.as_ref().filter(|(kind, _)| matches!(kind.as_str(), "release" | "release-group")) {
            let releases = if kind == "release" {
                vec![client.lookup_artwork_release(id).await?]
            } else {
                client.search_releases(&format!("rgid:{id}"), ADVANCED_EDITION_LIMIT as u8).await?
            };
            let matches = linked_artwork_matches(releases, kind, id);
            return Ok(MusicBrainzResolution {
                matches,
                warnings: Vec::new(),
                lookup_incomplete: false,
                identity_status: "pending".into(),
                identity_message: "MusicBrainz link selected as the artwork source".into(),
                recording_status: "pending".into(),
                artist_status: "pending".into(),
                friendly_artist: current_artist.into(),
                friendly_title: title.into(),
                used_fuzzy_search: false,
                focused_artist_mbid: None,
            });
        }
        let one_id = |value: &str, label| {
            if value.trim().is_empty() {
                Ok(None)
            } else {
                one_mbid(value.trim())
                    .map(Some)
                    .ok_or_else(|| format!("{label} must be a MusicBrainz UUID."))
            }
        };
        let requested_recording = one_id(&input.recording_id, "Recording ID")?;
        let requested_artist = one_id(&input.artist_id, "Artist ID")?;
        if [("recording", requested_recording.as_deref()), ("artist", requested_artist.as_deref())]
            .iter().any(|(kind, supplied)| supplied.is_some() && linked_id(kind).is_some()
                && *supplied != linked_id(kind))
        {
            return Err("The MusicBrainz link and ID identify different entries.".into());
        }
        if let Some(artist_id) = focused_artist_id
            && !input.track.trim().is_empty()
            && [&input.link, &input.artist, &input.album, &input.recording_id, &input.artist_id]
                .iter().all(|field| field.trim().is_empty())
        {
            let track = input.track.trim();
            let outcome = fuzzy_artist_title_matches(
                client, artist_id, current_artist, track, &self.policy_snapshot.policy, true, true,
            ).await?;
            let mut matches = outcome.matches;
            limit_advanced_matches(&mut matches);
            return Ok(MusicBrainzResolution {
                matches,
                warnings: outcome.lookup_error.into_iter().collect(),
                lookup_incomplete: false,
                identity_status: "pending".into(),
                identity_message: "Advanced MusicBrainz search · review the matching release families".into(),
                recording_status: "pending".into(),
                artist_status: "valid".into(),
                friendly_artist: current_artist.into(),
                friendly_title: track.into(),
                used_fuzzy_search: true,
                focused_artist_mbid: Some(artist_id.into()),
            });
        }
        let recording = linked_id("recording").or(requested_recording.as_deref());
        let title = if input.track.trim().is_empty() { title } else { input.track.trim() };
        let artist_id = linked_id("artist").or(requested_artist.as_deref()).or(
            if !input.track.trim().is_empty() && input.artist.trim().is_empty() { focused_artist_id } else { None }
        );
        let artist_ids: Vec<_> = artist_id.into_iter().map(str::to_owned).collect();
        let name = if input.artist.trim().is_empty() {
            match artist_id {
                Some(id) => client.lookup_artist(id).await?.name,
                _ => current_artist.into(),
            }
        } else {
            input.artist.trim().to_owned()
        };
        if recording.is_some() && input.track.trim().is_empty() && input.album.trim().is_empty()
        {
            let mut result = self
                .resolve_identity_matches(client, None, recording, &artist_ids, &name, title)
                .await;
            result.matches.retain(|item| result.recording_status == "valid"
                && recording == Some(item.recording_mbid.as_str()));
            for item in &mut result.matches {
                item.verified_recording_id = true;
            }
            limit_advanced_matches(&mut result.matches);
            if !result.matches.is_empty() {
                result.identity_message = "Advanced MusicBrainz search · review the matching release families".into();
            }
            return Ok(result);
        }

        let policy = self.policy_snapshot.policy.clone();
        let mut clauses = vec![
            recording
                .map(|id| format!("rid:{id}"))
                .unwrap_or_else(|| recording_title_clause(title)),
        ];
        if !input.album.trim().is_empty() {
            clauses.push(format!(
                "release:\"{}\"",
                escape_lucene_phrase(input.album.trim())
            ));
        }
        let recovered = if artist_id.is_none() && !name.trim().is_empty()
        {
            let phrase = escape_lucene_phrase(&name);
            client
                .search_artists(
                    &format!("\"{phrase}\""),
                    policy.artist_identity.musicbrainz_artist_search.limit,
                )
                .await?
                .into_iter()
                .find(|hit| {
                    hit.score
                        >= policy
                            .artist_identity
                            .musicbrainz_artist_search
                            .minimum_score
                        && std::iter::once(&hit.name).chain(&hit.aliases).any(|alias| {
                            artist_similarity_score(&name, alias, &policy)
                                >= policy.artist_identity.local_artist_alias.minimum_score
                        })
                })
                .map(|hit| hit.id)
        } else {
            None
        };
        let focused = artist_id.or(recovered.as_deref());
        if let Some(id) = focused {
            clauses.push(format!("arid:{id}"));
        } else if !name.is_empty() {
            let phrase = escape_lucene_phrase(&name);
            clauses.push(format!(
                "(artistname:\"{phrase}\" OR creditname:\"{phrase}\")"
            ));
        }
        let mut hits = client.search_recordings(&clauses.join(" AND "), policy.recording_search.limit).await?;
        if hits.is_empty() && recording.is_none()
            && let Some(clause) = lazy_recording_clause(title, !input.track.trim().is_empty())
        {
            clauses[0] = clause;
            hits = client.search_recordings(&clauses.join(" AND "), policy.recording_search.limit).await?;
        }
        let mut matches = Vec::new();
        let mut detail_budget = policy.recording_search.detail_lookup_limit;
        for hit in hits
            .into_iter()
            .filter(|hit| hit.score >= policy.recording_search.minimum_score)
        {
            if recording.is_some_and(|id| hit.id != id)
                || focused.is_some_and(|id| !hit.artist_mbids.iter().any(|value| value == id))
            {
                continue;
            }
            let mut releases = hit.releases;
            if releases.is_empty() && detail_budget > 0
            {
                detail_budget -= 1;
                if let Ok(detail) = client.lookup_recording_releases(&hit.id).await {
                    releases.extend(detail.releases);
                }
            }
            releases.retain(|release| {
                input.album.trim().is_empty()
                        || release
                            .title
                            .to_lowercase()
                            .contains(&input.album.trim().to_lowercase())
            });
            let exact = recording == Some(hit.id.as_str());
            matches.extend(project_releases(
                &hit.id,
                &hit.title,
                &hit.artist_credit,
                &hit.artist_mbids,
                releases,
                if exact {
                    policy.recording_search.exact_recording_score
                } else {
                    hit.score.min(100)
                },
                false,
            ).into_iter().map(|mut item| {
                item.verified_recording_id = exact;
                item
            }));
        }
        limit_advanced_matches(&mut matches);
        Ok(MusicBrainzResolution {
            identity_message: "Advanced MusicBrainz search · review the matching release families"
                .into(),
            identity_status: "pending".into(),
            recording_status: "pending".into(),
            artist_status: "pending".into(),
            friendly_artist: name,
            friendly_title: title.into(),
            warnings: Vec::new(),
            lookup_incomplete: false,
            matches,
            used_fuzzy_search: true,
            focused_artist_mbid: focused.map(str::to_owned),
        })
    }

    async fn artist_title_suggestions(
        &mut self,
        client: &MusicBrainzClient,
        artist_mbid: &str,
        artist_name: &str,
        title: &str,
        allow_lazy_retry: bool,
        allow_typos: bool,
    ) -> Result<TitleReleaseMatches, String> {
        let key = format!("title|{artist_mbid}|{}|{allow_lazy_retry}|{allow_typos}", title.trim().to_lowercase());
        if let Some(cached) = self.browser.get(&key) {
            return Ok(TitleReleaseMatches { matches: cached.clone(), lookup_error: None });
        }
        let outcome = fuzzy_artist_title_matches(
            client, artist_mbid, artist_name, title, &self.policy_snapshot.policy,
            allow_lazy_retry, allow_typos,
        ).await?;
        if outcome.lookup_error.is_none() && !outcome.matches.is_empty()
            && self.browser.len() < MAX_INTERACTIVE_RESOLUTION_CACHE
        {
            self.browser.insert(key, outcome.matches.clone());
        }
        Ok(outcome)
    }
}

async fn work_fallback_matches(
    client: &MusicBrainzClient,
    tagged_recording_mbid: &str,
    work_mbids: &[String],
    local_artist_mbids: &[String],
    strict_compilation_policy: bool,
) -> Result<Vec<MusicBrainzMatch>, String> {
    let mut combined = Vec::new();
    let mut last_error = None;

    for work_mbid in work_mbids {
        let recordings = match client.lookup_work_recordings(work_mbid).await {
            Ok(recordings) => {
                matching_work_recordings(recordings, tagged_recording_mbid, local_artist_mbids)
            }
            Err(error) => {
                last_error = Some(error);
                continue;
            }
        };

        for recording in recordings.into_iter().take(MAX_WORK_RECORDING_LOOKUPS) {
            let lookup = match client.lookup_recording_releases(&recording.id).await {
                Ok(lookup) => lookup,
                Err(error) => {
                    last_error = Some(error);
                    continue;
                }
            };
            if !ids_subset(local_artist_mbids, &lookup.artist_mbids) {
                continue;
            }
            let release_count = lookup.releases.len();
            let projected = project_releases(
                &lookup.id,
                &lookup.title,
                &lookup.artist_credit,
                &lookup.artist_mbids,
                lookup.releases,
                95,
                strict_compilation_policy,
            );
            combined.extend(projected);
            // MusicBrainz embeds at most 25 releases in one Recording lookup.
            // One full page plus all earlier same-Artist recordings is enough
            // to avoid an unbounded Work crawl while retaining every distinct
            // release already discovered.
            if release_count >= MUSICBRAINZ_EMBEDDED_RELEASE_LIMIT && !combined.is_empty() {
                finalize_interactive_matches(&mut combined);
                return Ok(combined);
            }
        }
        if !combined.is_empty() {
            finalize_interactive_matches(&mut combined);
            return Ok(combined);
        }
    }

    if let Some(error) = last_error {
        Err(error)
    } else {
        Ok(Vec::new())
    }
}

fn primary_comp_credit(credit: &str) -> Option<&str> {
    credit
        .split_once(" & ")
        .map(|(primary, _)| primary.trim())
        .filter(|name| !name.is_empty())
}

async fn fuzzy_artist_title_matches(
    client: &MusicBrainzClient,
    artist_mbid: &str,
    artist_name: &str,
    title: &str,
    policy: &CompReportPolicy,
    allow_lazy_retry: bool,
    advanced: bool,
) -> Result<TitleReleaseMatches, String> {
    let title = title.trim();
    if title.is_empty() {
        return Ok(TitleReleaseMatches::default());
    }
    let query = format!("{} AND arid:{artist_mbid}", recording_title_clause(title));
    let retry = allow_lazy_retry.then(|| lazy_recording_clause(title, advanced))
        .flatten().map(|clause| format!("{clause} AND arid:{artist_mbid}"));
    let mut outcome = TitleReleaseMatches::default();
    let mut remaining_details = policy.recording_search.detail_lookup_limit;
    for query in std::iter::once(query).chain(retry) {
        let hits = client.search_recordings(&query, policy.recording_search.limit).await?;
        let had_hits = !hits.is_empty();
        let result = title_search_release_matches(
            hits, artist_mbid, artist_name, policy, advanced, &mut remaining_details,
            async |id| client.lookup_recording_releases(&id).await,
        ).await;
        outcome.matches.extend(result.matches);
        if result.lookup_error.is_some() {
            outcome.lookup_error = result.lookup_error;
        }
        if !outcome.matches.is_empty() || (had_hits && !advanced) {
            break;
        }
    }
    finalize_interactive_matches(&mut outcome.matches);
    Ok(outcome)
}

async fn title_search_release_matches(
    hits: Vec<RecordingSearchHit>,
    artist_mbid: &str,
    artist_name: &str,
    policy: &CompReportPolicy,
    advanced: bool,
    remaining_details: &mut usize,
    mut lookup_recording: impl AsyncFnMut(String) -> Result<RecordingLookup, String>,
) -> TitleReleaseMatches {
    let mut outcome = TitleReleaseMatches::default();
    let artist_ids = [artist_mbid.to_string()];
    for hit in hits.into_iter()
        .filter(|hit| hit.score >= policy.recording_search.minimum_score)
        .filter(|hit| ids_subset(&artist_ids, &hit.artist_mbids))
    {
        let score = if advanced { hit.score.min(100) }
            else { hit.score.min(policy.recording_search.maximum_non_exact_score) };
        let (id, title, credit, credits, releases) = if hit.releases.is_empty() {
            if *remaining_details == 0 {
                continue;
            }
            *remaining_details -= 1;
            let lookup = match lookup_recording(hit.id).await {
                Ok(lookup) if ids_subset(&artist_ids, &lookup.artist_mbids) => lookup,
                Ok(_) => continue,
                Err(error) => {
                    outcome.lookup_error = Some(error);
                    continue;
                }
            };
            (lookup.id, lookup.title, lookup.artist_credit, lookup.artist_mbids, lookup.releases)
        } else {
            (hit.id, hit.title, hit.artist_credit, hit.artist_mbids, hit.releases)
        };
        outcome.matches.extend(project_releases(
            &id, &title, if credit.trim().is_empty() { artist_name } else { &credit },
            &credits, releases, score, false,
        ));
    }
    outcome
}

fn lazy_recording_clause(title: &str, allow_typos: bool) -> Option<String> {
    let terms = title
        .split(|character: char| !character.is_alphanumeric())
        .filter(|word| !word.is_empty())
        .take(12)
        .map(|word| if allow_typos && word.chars().count() >= 3 {
            format!("{word}~1")
        } else {
            format!("\"{word}\"")
        })
        .collect::<Vec<_>>();
    if terms.len() == 1 && !allow_typos {
        return Some(format!("alias:\"{}\"", escape_lucene_phrase(title)));
    }
    (!terms.is_empty()).then(|| {
        let terms = terms.join(" AND ");
        format!("(recording:({terms}) OR alias:({terms}))")
    })
}

fn recording_title_clause(title: &str) -> String {
    format!("recording:\"{}\"", escape_lucene_phrase(title))
}

async fn same_title_artist_album_matches(
    client: &MusicBrainzClient,
    artist_mbid: &str,
    artist_name: &str,
    title: &str,
    policy: &CompReportPolicy,
) -> Result<TitleReleaseMatches, String> {
    let query = format!(
        "{} AND arid:{} AND release:\"{}\"",
        recording_title_clause(title),
        artist_mbid,
        escape_lucene_phrase(title)
    );
    let hits = client.search_recordings(&query, 25).await?;
    let mut outcome = TitleReleaseMatches::default();
    for hit in hits
        .into_iter()
        .filter(|hit| hit.score >= policy.recording_search.minimum_score)
        .filter(|hit| ids_subset(&[artist_mbid.to_string()], &hit.artist_mbids))
        .take(4)
    {
        let releases = match client.browse_recording_releases(
            &hit.id, MAX_INTERACTIVE_RECORDING_RELEASES,
        ).await {
            Ok(releases) => releases,
            Err(error) => {
                outcome.lookup_error = Some(error);
                continue;
            }
        };
        let releases = releases
            .into_iter()
            .filter(|release| {
                release
                    .release_group_primary_type
                    .as_deref()
                    .is_some_and(|kind| kind.eq_ignore_ascii_case("album"))
                    && ids_subset(&[artist_mbid.to_string()], &release.artist_mbids)
            })
            .collect();
        outcome.matches.extend(
            project_releases(
                &hit.id,
                &hit.title,
                &hit.artist_credit,
                &hit.artist_mbids,
                releases,
                hit.score
                    .min(policy.recording_search.maximum_non_exact_score),
                true,
            )
            .into_iter()
            .filter(|item| {
                matches!(
                    item.release_class,
                    ReleaseClass::Album | ReleaseClass::Compilation
                ) && artist_names_compatible(artist_name, &item.release_artist)
            }),
        );
    }
    finalize_interactive_matches(&mut outcome.matches);
    Ok(outcome)
}

fn has_focused_artist_album(matches: &[MusicBrainzMatch], artist_name: &str) -> bool {
    matches.iter().any(|item| {
        item.release_class == ReleaseClass::Album
            && artist_names_compatible(artist_name, &item.release_artist)
    })
}

fn preferred_artist_release(item: &MusicBrainzMatch) -> bool {
    matches!(
        item.release_class,
        ReleaseClass::Album | ReleaseClass::Compilation
    ) && artist_names_compatible(&item.release_artist, &item.recording_artist)
}

fn escape_lucene_phrase(value: &str) -> String {
    value
        .chars()
        .flat_map(|character| match character {
            '\\' | '"' => vec!['\\', character],
            _ => vec![character],
        })
        .collect()
}

fn artist_names_compatible(local: &str, musicbrainz: &str) -> bool {
    let policy = crate::comp_report_policy::policy();
    policy_artist_names_compatible(local, musicbrainz, &policy)
}

fn matching_work_recordings(
    recordings: Vec<WorkRecording>,
    tagged_recording_mbid: &str,
    local_artist_mbids: &[String],
) -> Vec<WorkRecording> {
    let mut recordings = recordings
        .into_iter()
        .filter(|recording| {
            !recording.id.eq_ignore_ascii_case(tagged_recording_mbid)
                && ids_subset(local_artist_mbids, &recording.artist_mbids)
        })
        .collect::<Vec<_>>();
    // MusicBrainz relationship order is meaningful enough to retain within a
    // tier. Prefer unqualified recordings over live/remix/partial relations,
    // but never relax the exact Artist-MBID constraint.
    recordings.sort_by_key(|recording| usize::from(!recording.attributes.is_empty()));
    recordings
}

pub fn manual_album_eligible(tracks: &[LocalTrackEvidence]) -> bool {
    tracks.first().is_some_and(|track| {
        track
            .musicbrainz_album_id
            .as_deref()
            .unwrap_or("")
            .trim()
            .is_empty()
    })
}

pub fn track_authority(track: &LocalTrackEvidence) -> (Option<String>, Vec<String>) {
    (
        track.musicbrainz_track_id.as_deref().and_then(one_mbid),
        extract_mbids(track.musicbrainz_artist_id.as_deref().unwrap_or("")),
    )
}

pub fn classify_release(release: &RecordingRelease) -> Option<ReleaseClass> {
    if !release
        .status
        .as_deref()
        .unwrap_or("")
        .eq_ignore_ascii_case("official")
    {
        return None;
    }
    let secondary = release
        .release_group_secondary_types
        .iter()
        .map(|value| value.trim().to_ascii_lowercase())
        .collect::<HashSet<_>>();
    if secondary.iter().any(|value| {
        matches!(
            value.as_str(),
            "dj-mix" | "live" | "mixtape/street" | "remix"
        )
    }) {
        return None;
    }
    if secondary.contains("soundtrack") {
        return Some(ReleaseClass::Soundtrack);
    }
    if secondary.contains("compilation") {
        return Some(ReleaseClass::Compilation);
    }
    if release
        .release_group_primary_type
        .as_deref()
        .is_some_and(|value| value.eq_ignore_ascii_case("album"))
        && secondary.is_empty()
    {
        return Some(ReleaseClass::Album);
    }
    None
}

pub fn classify_release_for_browser(release: &RecordingRelease) -> Option<ReleaseClass> {
    if !release
        .status
        .as_deref()
        .unwrap_or("")
        .eq_ignore_ascii_case("official")
    {
        return None;
    }
    let secondary = release
        .release_group_secondary_types
        .iter()
        .map(|value| value.trim().to_ascii_lowercase())
        .collect::<HashSet<_>>();
    if secondary.contains("soundtrack") {
        return Some(ReleaseClass::Soundtrack);
    }
    if secondary.contains("compilation") {
        return Some(ReleaseClass::Compilation);
    }
    Some(
        match release
            .release_group_primary_type
            .as_deref()
            .unwrap_or("")
            .trim()
            .to_ascii_lowercase()
            .as_str()
        {
            "album" => ReleaseClass::Album,
            "single" => ReleaseClass::Single,
            "ep" => ReleaseClass::Ep,
            "broadcast" => ReleaseClass::Broadcast,
            _ => ReleaseClass::Other,
        },
    )
}

pub fn decade(date: Option<&str>) -> String {
    date.and_then(|value| value.get(0..4))
        .and_then(|year| year.parse::<u16>().ok())
        .map(|year| format!("{}0s", year / 10))
        .unwrap_or_else(|| "Unknown".to_string())
}

fn project_releases(
    recording_mbid: &str,
    recording_title: &str,
    recording_artist: &str,
    recording_artist_mbids: &[String],
    releases: Vec<RecordingRelease>,
    score: u16,
    strict_compilation_policy: bool,
) -> Vec<MusicBrainzMatch> {
    let mut projected = releases
        .into_iter()
        .filter_map(|release| {
            let release_class = if strict_compilation_policy {
                classify_release(&release)?
            } else {
                classify_release_for_browser(&release)?
            };
            let artist_mbids = if recording_artist_mbids.is_empty() {
                release.artist_mbids.clone()
            } else {
                recording_artist_mbids.to_vec()
            };
            let release_group_mbid = release
                .release_group_id
                .map(|value| value.to_ascii_lowercase());
            let release_group_title = release.release_group_title;
            Some(MusicBrainzMatch {
                recording_mbid: recording_mbid.to_ascii_lowercase(),
                recording_title: recording_title.to_string(),
                recording_artist: recording_artist.to_string(),
                artist_mbids,
                release_mbid: release.id.to_ascii_lowercase(),
                release_group_mbid,
                release_group_title,
                release_class,
                release_title: release.title,
                release_artist: release.artist_credit,
                release_date: release.date,
                country: release.country,
                score,
                verified_recording_id: false,
                url: format!("https://musicbrainz.org/release/{}", release.id),
            })
        })
        .collect::<Vec<_>>();
    sort_and_deduplicate(&mut projected);
    projected
}

fn sort_and_deduplicate(matches: &mut Vec<MusicBrainzMatch>) {
    matches.sort_by(|left, right| {
        decade(right.release_date.as_deref())
            .cmp(&decade(left.release_date.as_deref()))
            .then(left.release_class.rank().cmp(&right.release_class.rank()))
            .then(
                left.release_date
                    .as_deref()
                    .unwrap_or("9999-99-99")
                    .cmp(right.release_date.as_deref().unwrap_or("9999-99-99")),
            )
            .then(right.score.cmp(&left.score))
            .then(
                left.release_title
                    .to_ascii_lowercase()
                    .cmp(&right.release_title.to_ascii_lowercase()),
            )
            .then(left.release_mbid.cmp(&right.release_mbid))
    });
    let mut seen = HashSet::new();
    // A release edition is one user choice even when several same-Artist
    // recordings of the Work lead to it. Keep the highest-ranked path and do
    // not repeat the same edition under every related Recording.
    matches.retain(|item| seen.insert(item.release_mbid.clone()));
}

fn finalize_interactive_matches(matches: &mut Vec<MusicBrainzMatch>) {
    sort_and_deduplicate(matches);
    let fuzzy = matches.iter().any(|item| item.score < 95);
    matches.sort_by(|left, right| {
        // A same-artist album is the preferred artwork choice even when its
        // Recording differs from the tagged compilation Recording. Scores
        // still disclose that distinction within each release tier.
        (!preferred_artist_release(left))
            .cmp(&(!preferred_artist_release(right)))
            .then_with(|| {
                if fuzzy {
                    right.score.cmp(&left.score)
                } else {
                    std::cmp::Ordering::Equal
                }
            })
            .then_with(|| left.release_class.rank().cmp(&right.release_class.rank()))
            .then_with(|| release_family_title(left).cmp(&release_family_title(right)))
            .then_with(|| release_family_id(left).cmp(&release_family_id(right)))
            .then_with(|| release_country_rank(left).cmp(&release_country_rank(right)))
            .then_with(|| {
                left.release_date
                    .as_deref()
                    .unwrap_or("9999-99-99")
                    .cmp(right.release_date.as_deref().unwrap_or("9999-99-99"))
            })
            .then_with(|| left.release_mbid.cmp(&right.release_mbid))
    });
}

fn limit_advanced_matches(matches: &mut Vec<MusicBrainzMatch>) {
    finalize_interactive_matches(matches);
    let limit = ADVANCED_EDITION_LIMIT.min((matches.len() * 4).div_ceil(5));
    matches.sort_by_key(|item| std::cmp::Reverse(item.score));
    let mut editions = HashMap::new();
    let mut additional_editions = Vec::new();
    for item in std::mem::take(matches) {
        let count = editions.entry(release_family_id(&item)).or_insert(0);
        if *count == 0 {
            matches.push(item);
        } else if *count < ADVANCED_EDITIONS_PER_FAMILY {
            additional_editions.push(item);
        }
        *count += 1;
    }
    matches.extend(additional_editions);
    matches.truncate(limit);
    finalize_interactive_matches(matches);
}

fn linked_artwork_matches(releases: Vec<RecordingRelease>, kind: &str, id: &str) -> Vec<MusicBrainzMatch> {
    let mut matches = releases.into_iter().filter(|release| {
        if kind == "release" {
            release.id.eq_ignore_ascii_case(id)
        } else {
            release.release_group_id.as_deref().is_some_and(|group| group.eq_ignore_ascii_case(id))
        }
    }).map(|release| MusicBrainzMatch {
        release_class: classify_release_for_browser(&release).unwrap_or(ReleaseClass::Other),
        url: format!("https://musicbrainz.org/release/{}", release.id),
        release_mbid: release.id,
        release_group_mbid: release.release_group_id,
        release_group_title: release.release_group_title,
        release_title: release.title,
        release_artist: release.artist_credit,
        release_date: release.date,
        country: release.country,
        recording_mbid: String::new(),
        recording_title: String::new(),
        recording_artist: String::new(),
        artist_mbids: Vec::new(),
        score: 0,
        verified_recording_id: false,
    }).collect::<Vec<_>>();
    limit_advanced_matches(&mut matches);
    matches
}

fn release_family_count(matches: &[MusicBrainzMatch]) -> usize {
    matches
        .iter()
        .map(release_family_id)
        .collect::<HashSet<_>>()
        .len()
}

fn release_family_title(item: &MusicBrainzMatch) -> String {
    item.release_group_title
        .as_deref()
        .unwrap_or(&item.release_title)
        .trim()
        .to_ascii_lowercase()
}

fn release_family_id(item: &MusicBrainzMatch) -> String {
    item.release_group_mbid
        .as_deref()
        .unwrap_or(&item.release_mbid)
        .to_ascii_lowercase()
}

fn release_country_rank(item: &MusicBrainzMatch) -> u8 {
    match item.country.as_deref().unwrap_or("").trim() {
        country if country.eq_ignore_ascii_case("US") => 0,
        country if country.eq_ignore_ascii_case("XW") => 1,
        "" => 3,
        _ => 2,
    }
}

pub fn extract_mbids(value: &str) -> Vec<String> {
    let mut ids = value
        .split(|character: char| {
            character.is_whitespace() || matches!(character, ',' | ';' | '/' | '\\' | '|')
        })
        .filter_map(one_mbid)
        .collect::<Vec<_>>();
    ids.sort();
    ids.dedup();
    ids
}

fn one_mbid(value: &str) -> Option<String> {
    let value = value.trim();
    (value.len() == 36
        && value.bytes().enumerate().all(|(index, byte)| {
            matches!(index, 8 | 13 | 18 | 23) && byte == b'-'
                || !matches!(index, 8 | 13 | 18 | 23) && byte.is_ascii_hexdigit()
        }))
    .then(|| value.to_ascii_lowercase())
}

fn artist_key(values: &[String]) -> String {
    let mut values = values
        .iter()
        .map(|value| value.trim().to_ascii_lowercase())
        .filter(|value| !value.is_empty())
        .collect::<Vec<_>>();
    values.sort();
    values.dedup();
    values.join(",")
}

fn ids_subset(expected: &[String], actual: &[String]) -> bool {
    let actual = actual
        .iter()
        .map(|value| value.to_ascii_lowercase())
        .collect::<HashSet<_>>();
    expected
        .iter()
        .all(|value| actual.contains(&value.to_ascii_lowercase()))
}

fn recording_cache_identity_matches(requested: &str, resolved: &str) -> bool {
    requested.trim().eq_ignore_ascii_case(resolved.trim())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn failed_recording_detail_keeps_other_same_artist_editions_and_allows_a_retry() {
        let artist = "609e7afd-3552-4102-9501-7611858ea320";
        let edition = |id: &str, title: &str| RecordingRelease {
            id: id.into(),
            title: title.into(),
            artist_credit: "Big Pun".into(),
            status: Some("Official".into()),
            date: None,
            country: None,
            artist_mbids: vec![artist.into()],
            release_group_id: Some(id.into()),
            release_group_title: Some(title.into()),
            release_group_primary_type: Some("Album".into()),
            release_group_secondary_types: Vec::new(),
        };
        let hit = |id: &str, releases| RecordingSearchHit {
            id: id.into(),
            score: 100,
            title: "Still Not a Player".into(),
            artist_credit: "Big Pun featuring Joe".into(),
            artist_mbids: vec![artist.into(), "joe".into()],
            video: false,
            disambiguation: None,
            releases,
        };
        let exact = edition("rap-essentials", "Rap Essentials: The Rebirth");
        let hits = vec![
            hit("tagged-recording", vec![exact.clone()]),
            hit("unavailable-recording", Vec::new()),
            hit("album-recording", Vec::new()),
            hit("other-recording", vec![edition("essential-rnb", "Essential R&B: 90s Anthems")]),
        ];
        let policy = crate::comp_report_policy::policy();
        for fail_detail in [true, false] {
            let mut budget = policy.recording_search.detail_lookup_limit;
            let partial = title_search_release_matches(
                hits.clone(), artist, "Big Pun", &policy, false, &mut budget,
                async |id| {
                    if fail_detail && id == "unavailable-recording" {
                        return Err("fixture recording lookup returned HTTP 503".into());
                    }
                    Ok(RecordingLookup {
                        id: id.clone(),
                        title: "Still Not a Player".into(),
                        artist_credit: "Big Pun featuring Joe".into(),
                        artist_mbids: vec![artist.into(), "joe".into()],
                        work_mbids: Vec::new(),
                        video: false,
                        disambiguation: None,
                        releases: vec![edition(&id, "The Legacy: The Best of Big Pun")],
                    })
                },
            ).await;

            let mut matches = project_releases(
                "tagged-recording", "Still Not a Player", "Big Pun", &[artist.into()],
                vec![exact.clone()], 100, true,
            );
            matches.extend(partial.matches);
            finalize_interactive_matches(&mut matches);
            assert_eq!(release_family_count(&matches), if fail_detail { 3 } else { 4 });
            assert_eq!(matches[0].release_mbid, "rap-essentials");
            assert_eq!(matches[0].score, 100);
            assert!(matches[1..].iter().all(|item| item.score == 94));
            assert_eq!(budget, policy.recording_search.detail_lookup_limit - 2);

            let mut resolution = MusicBrainzResolution::failed("", "valid", "valid", "Big Pun", "Still Not a Player");
            resolution.matches = matches;
            resolution.lookup_incomplete = partial.lookup_error.is_some();
            assert_eq!(resolution.lookup_incomplete, fail_detail);
            assert_eq!(resolution.can_cache(), !fail_detail);
        }
    }

    #[test]
    fn advanced_caps_a_large_search_and_keeps_lower_scoring_release_families() {
        let edition = |family: usize, index: usize, score: u16| MusicBrainzMatch {
            recording_mbid: "recording".into(),
            recording_title: "Fixture Track".into(),
            recording_artist: "Michael Jackson".into(),
            artist_mbids: Vec::new(),
            release_mbid: format!("{family}-{index}"),
            release_group_mbid: Some(family.to_string()),
            release_group_title: Some(format!("Album {family}")),
            release_class: ReleaseClass::Album,
            release_title: format!("Album {family}"),
            release_artist: "Michael Jackson".into(),
            release_date: None,
            country: None,
            score,
            verified_recording_id: false,
            url: String::new(),
        };
        let mut results = (0..6)
            .flat_map(|family| (0..25).map(move |index| edition(family, index, 94 - 2 * family as u16)))
            .collect::<Vec<_>>();
        let mut orchestra = edition(6, 0, 67);
        orchestra.recording_artist = "Fixture Orchestra · Fixture Conductor · Michael Jackson".into();
        orchestra.artist_mbids = vec!["orchestra".into(), "conductor".into(), "michael".into()];
        assert!(ids_subset(&["michael".into()], &orchestra.artist_mbids));
        results.push(orchestra);
        finalize_interactive_matches(&mut results);
        assert_eq!(results.len(), 151);
        limit_advanced_matches(&mut results);
        assert_eq!(results.len(), 100);
        assert_eq!([0, 1, 2, 3, 4, 5, 6].map(|family| results.iter().filter(|item| release_family_id(item) == family.to_string()).count()),
                   [20, 20, 20, 20, 18, 1, 1]);
        assert_eq!(results.iter().find(|item| item.release_mbid == "6-0").unwrap().score, 67);

        let mut ten_editions = (0..10).map(|index| edition(0, index, 94 - index as u16)).collect::<Vec<_>>();
        limit_advanced_matches(&mut ten_editions);
        assert_eq!(ten_editions.len(), 8);
        assert!(ten_editions.iter().all(|item| item.score >= 87));
    }

    #[test]
    fn advanced_musicbrainz_accepts_release_links_and_keeps_lazy_title_terms_bounded() {
        let mut fields = AdvancedMusicBrainzSearch {
            link: "https://musicbrainz.org/release/104b7812-5e6d-4b9d-a26d-33c110482537".into(),
            artist: "Big Punisher".into(),
            album: String::new(),
            track: String::new(),
            recording_id: String::new(),
            artist_id: String::new(),
        };
        assert_eq!(
            fields.linked_entity().unwrap(),
            Some(("release".into(), "104b7812-5e6d-4b9d-a26d-33c110482537".into()))
        );
        fields.link.push_str("/aliases");
        assert!(fields.linked_entity().unwrap().is_some());
        fields.link = fields.link.replace("musicbrainz.org", "musicbrainz.org.example");
        assert!(fields.linked_entity().is_err());
        assert_eq!(primary_comp_credit("Big Punisher & Joe"), Some("Big Punisher"));
        assert_eq!(
            lazy_recording_clause("Still Not a Player (explicit)", false).as_deref(),
            Some("(recording:(\"Still\" AND \"Not\" AND \"a\" AND \"Player\" AND \"explicit\") OR alias:(\"Still\" AND \"Not\" AND \"a\" AND \"Player\" AND \"explicit\"))")
        );
        assert_eq!(lazy_recording_clause("little old man", true).as_deref(),
                   Some("(recording:(little~1 AND old~1 AND man~1) OR alias:(little~1 AND old~1 AND man~1))"));
        assert_eq!(recording_title_clause("Still Not a Player"), "recording:\"Still Not a Player\"");
    }

    #[test]
    fn featured_artist_id_can_validate_a_multi_credit_recording() {
        let jason = "6de0f914-3e60-4418-be3b-42e0feb6eb4d".to_string();
        let chainz = "dff0d392-4cd5-4052-9fbb-f485df3891e5".to_string();
        let credits = vec![jason.clone(), chainz.clone()];
        assert!(ids_subset(&[chainz], &credits));
        assert!(artist_names_compatible("2 Chainz", "2 Chainz"));
        assert!(artist_names_compatible(
            "Jason Derulo\x002 Chainz",
            "2 Chainz"
        ));
        assert_eq!(extract_mbids(&credits.join(", ")).len(), 2);
    }

    #[test]
    fn explicit_release_links_offer_artwork_without_creating_recording_evidence() {
        let edition = RecordingRelease {
            id: "2b106b64-2447-49cf-bd0c-8c94cf9de314".into(),
            title: "Loud Rocks".into(),
            artist_credit: "Various Artists".into(),
            status: Some("Official".into()),
            date: None,
            country: None,
            artist_mbids: vec!["89ad4ac3-39f7-470e-963a-56509c546377".into()],
            release_group_id: Some("d78350a0-9ea4-4d6f-a49d-225feec92875".into()),
            release_group_title: Some("Loud Rocks".into()),
            release_group_primary_type: Some("Album".into()),
            release_group_secondary_types: vec!["Compilation".into()],
        };
        let release_id = edition.id.clone();
        let group_id = edition.release_group_id.as_deref().unwrap().to_string();
        for (kind, id) in [("release", &release_id), ("release-group", &group_id)] {
            let matches = linked_artwork_matches(vec![edition.clone()], kind, id);
            assert_eq!(matches.len(), 1);
            assert_eq!(matches[0].release_mbid, release_id);
            assert_eq!(matches[0].score, 0);
            assert!(matches[0].recording_mbid.is_empty());
            assert!(matches[0].artist_mbids.is_empty());
            assert!(!matches[0].verified_recording_id);
        }
        assert!(linked_artwork_matches(vec![edition], "release-group", &release_id).is_empty());
    }

    #[test]
    fn release_policy_is_album_then_soundtrack_then_compilation_only() {
        let release = |primary: Option<&str>, secondary: &[&str]| RecordingRelease {
            id: "5d05694f-2b0f-427e-9df8-78dbc0983681".into(),
            title: "Fixture".into(),
            artist_credit: "Artist".into(),
            status: Some("Official".into()),
            date: Some("2017".into()),
            country: Some("US".into()),
            artist_mbids: Vec::new(),
            release_group_id: None,
            release_group_title: None,
            release_group_primary_type: primary.map(str::to_string),
            release_group_secondary_types: secondary
                .iter()
                .map(|value| value.to_string())
                .collect(),
        };
        assert_eq!(
            classify_release(&release(Some("Album"), &[])),
            Some(ReleaseClass::Album)
        );
        assert_eq!(
            classify_release(&release(Some("Album"), &["Soundtrack"])),
            Some(ReleaseClass::Soundtrack)
        );
        assert_eq!(
            classify_release(&release(Some("Album"), &["Compilation"])),
            Some(ReleaseClass::Compilation)
        );
        assert_eq!(classify_release(&release(Some("Album"), &["Live"])), None);
        assert_eq!(
            classify_release_for_browser(&release(Some("Single"), &[])),
            Some(ReleaseClass::Single)
        );
        assert_eq!(
            classify_release_for_browser(&release(Some("EP"), &[])),
            Some(ReleaseClass::Ep)
        );
        assert_eq!(
            classify_release_for_browser(&release(Some("Album"), &["Soundtrack"])),
            Some(ReleaseClass::Soundtrack)
        );
    }

    #[test]
    fn verified_comp_recording_can_offer_remix_album_for_manual_artwork_search() {
        // MusicBrainz Recording 827560c6 (R. Kelly, "Ignition - Remix") is
        // on the official Remix City Volume 1 album. The automatic COMP
        // policy excludes Remix releases, but the interactive source picker
        // must still be able to search artwork for this containing release.
        let artist_mbid = "c2d25856-a09a-4d15-b404-77dd19c19e63".to_string();
        let release = RecordingRelease {
            id: "8db84f4f-9cac-4c77-9a85-ef786806d19d".into(),
            title: "Remix City Volume 1".into(),
            artist_credit: "Various Artists".into(),
            status: Some("Official".into()),
            date: Some("2005-11-14".into()),
            country: Some("XW".into()),
            artist_mbids: Vec::new(),
            release_group_id: Some("20b65846-6a69-3dab-af1a-eb9dcc029916".into()),
            release_group_title: Some("Remix City, Volume 1".into()),
            release_group_primary_type: Some("Album".into()),
            release_group_secondary_types: vec!["Remix".into()],
        };
        assert!(
            project_releases(
                "827560c6-089b-4195-a64c-f3af3c446ba0",
                "Ignition - Remix",
                "R. Kelly",
                std::slice::from_ref(&artist_mbid),
                vec![release.clone()],
                100,
                true,
            )
            .is_empty()
        );
        let manual = project_releases(
            "827560c6-089b-4195-a64c-f3af3c446ba0",
            "Ignition - Remix",
            "R. Kelly",
            &[artist_mbid],
            vec![release],
            100,
            false,
        );
        assert_eq!(manual.len(), 1);
        assert_eq!(manual[0].release_title, "Remix City Volume 1");
        assert_eq!(
            manual[0].recording_mbid,
            "827560c6-089b-4195-a64c-f3af3c446ba0"
        );
    }

    #[test]
    fn album_eligibility_uses_only_representative_track() {
        let mut track = LocalTrackEvidence {
            album_artist_mbids: None,
            release_group_mbid: None,
            tag_source: "fixture",
            path: "fixture.mp3".into(),
            title: "Song".into(),
            artist: "Artist".into(),
            album: Some("Curated".into()),
            album_artist: Some("Various Artists".into()),
            musicbrainz_album_id: None,
            musicbrainz_track_id: None,
            musicbrainz_artist_id: None,
            compilation: Some("1".into()),
        };
        assert!(manual_album_eligible(std::slice::from_ref(&track)));
        track.musicbrainz_album_id = Some("823b3eeb-e62b-42c6-9029-5fc47279b7fc".to_string());
        assert!(!manual_album_eligible(&[track]));
    }

    #[test]
    fn recording_id_projection_preserves_exact_recording_and_artist_authority() {
        let recording_artist_id = "837555ba-012e-45f1-9a9c-9628da13ee54".to_string();
        let release_artist_id = "89ad4ac3-39f7-470e-963a-56509c546377".to_string();
        let projected = project_releases(
            "29b6fe53-6c45-4328-ad87-b4b3334a1436",
            "Spanish Harlem",
            "Ben E. King",
            std::slice::from_ref(&recording_artist_id),
            vec![RecordingRelease {
                id: "823b3eeb-e62b-42c6-9029-5fc47279b7fc".into(),
                title: "Spanish Harlem".into(),
                artist_credit: "Various Artists".into(),
                status: Some("Official".into()),
                date: Some("2012-10-03".into()),
                country: Some("XW".into()),
                artist_mbids: vec![release_artist_id],
                release_group_id: None,
                release_group_title: None,
                release_group_primary_type: Some("Album".into()),
                release_group_secondary_types: Vec::new(),
            }],
            100,
            true,
        );
        assert_eq!(projected.len(), 1);
        assert_eq!(
            projected[0].recording_mbid,
            "29b6fe53-6c45-4328-ad87-b4b3334a1436"
        );
        assert_eq!(projected[0].artist_mbids, vec![recording_artist_id]);
        assert_eq!(projected[0].release_artist, "Various Artists");
    }

    #[test]
    fn redirected_recording_identity_is_not_sql_cache_compatible() {
        assert!(recording_cache_identity_matches(
            "29b6fe53-6c45-4328-ad87-b4b3334a1436",
            "29B6FE53-6C45-4328-AD87-B4B3334A1436"
        ));
        assert!(!recording_cache_identity_matches(
            "b5386435-a43c-4fe5-ae3c-337176914ca6",
            "29b6fe53-6c45-4328-ad87-b4b3334a1436"
        ));
    }

    #[test]
    fn work_fallback_rejects_other_artists_and_prefers_unqualified_recordings() {
        let local_artist = "f37c537b-3557-4031-bfd6-ab63ced32854".to_string();
        let other_artist = "11111111-1111-4111-8111-111111111111".to_string();
        let recording = |id: &str, artist: String, attributes: &[&str]| WorkRecording {
            id: id.to_string(),
            title: "I'm Not in Love".to_string(),
            artist_credit: "10cc".to_string(),
            artist_mbids: vec![artist],
            attributes: attributes.iter().map(|value| value.to_string()).collect(),
        };
        let recordings = matching_work_recordings(
            vec![
                recording("tagged", local_artist.clone(), &[]),
                recording("other", other_artist, &[]),
                recording("live", local_artist.clone(), &["live"]),
                recording("studio", local_artist.clone(), &[]),
            ],
            "tagged",
            std::slice::from_ref(&local_artist),
        );

        assert_eq!(
            recordings
                .iter()
                .map(|item| item.id.as_str())
                .collect::<Vec<_>>(),
            vec!["studio", "live"]
        );
    }

    #[test]
    fn track_authority_accepts_only_valid_embedded_musicbrainz_ids() {
        let mut track = LocalTrackEvidence {
            album_artist_mbids: None,
            release_group_mbid: None,
            tag_source: "fixture",
            path: "fixture.mp3".into(),
            title: "Best of My Love".into(),
            artist: "The Emotions".into(),
            album: Some("Billboard".into()),
            album_artist: Some("Various Artists".into()),
            musicbrainz_album_id: None,
            musicbrainz_track_id: Some("not-a-recording-id".into()),
            musicbrainz_artist_id: Some("also-not-an-id".into()),
            compilation: Some("1".into()),
        };
        assert_eq!(track_authority(&track), (None, Vec::new()));

        track.musicbrainz_track_id = Some("29b6fe53-6c45-4328-ad87-b4b3334a1436".into());
        track.musicbrainz_artist_id = Some("837555ba-012e-45f1-9a9c-9628da13ee54".into());
        assert_eq!(
            track_authority(&track),
            (
                Some("29b6fe53-6c45-4328-ad87-b4b3334a1436".into()),
                vec!["837555ba-012e-45f1-9a9c-9628da13ee54".into()]
            )
        );
    }

    #[test]
    fn interactive_results_keep_release_editions_grouped_with_us_primary() {
        let edition = |release: &str, group: &str, title: &str, country: &str| MusicBrainzMatch {
            recording_mbid: "29b6fe53-6c45-4328-ad87-b4b3334a1436".to_string(),
            recording_title: "Song".to_string(),
            recording_artist: "Artist".to_string(),
            artist_mbids: Vec::new(),
            release_mbid: release.to_string(),
            release_group_mbid: Some(group.to_string()),
            release_group_title: Some(title.to_string()),
            release_class: ReleaseClass::Compilation,
            release_title: title.to_string(),
            release_artist: "Various Artists".to_string(),
            release_date: Some("2020".to_string()),
            country: Some(country.to_string()),
            score: 100,
            verified_recording_id: true,
            url: String::new(),
        };
        let mut matches = vec![
            edition("group-b-gb", "group-b", "Second Family", "GB"),
            edition("group-a-gb", "group-a", "First Family", "GB"),
            edition("group-a-us", "group-a", "First Family", "US"),
        ];

        finalize_interactive_matches(&mut matches);

        assert_eq!(matches.len(), 3);
        assert_eq!(matches[0].release_mbid, "group-a-us");
        assert_eq!(matches[1].release_mbid, "group-a-gb");
        assert_eq!(matches[2].release_mbid, "group-b-gb");
    }

    #[test]
    fn work_expansion_deduplicates_the_same_release_across_recordings() {
        let candidate = |recording: &str, score: u16| MusicBrainzMatch {
            recording_mbid: recording.to_string(),
            recording_title: "The Things We Do for Love".to_string(),
            recording_artist: "10cc".to_string(),
            artist_mbids: vec!["f37c537b-3557-4031-bfd6-ab63ced32854".to_string()],
            release_mbid: "02d5630b-52e3-42e6-a420-6d0e41c3d572".to_string(),
            release_group_mbid: Some("family".to_string()),
            release_group_title: Some("100x Liefde 2009".to_string()),
            release_class: ReleaseClass::Compilation,
            release_title: "100x Liefde 2009".to_string(),
            release_artist: "Various Artists".to_string(),
            release_date: Some("2009-01-30".to_string()),
            country: Some("NL".to_string()),
            score,
            verified_recording_id: false,
            url: String::new(),
        };
        let mut matches = vec![candidate("exact", 100), candidate("work-recording", 95)];

        finalize_interactive_matches(&mut matches);

        assert_eq!(matches.len(), 1);
        assert_eq!(matches[0].recording_mbid, "exact");
        assert_eq!(matches[0].score, 100);
    }

    #[test]
    fn fuzzy_recovery_groups_higher_percentage_before_release_family() {
        let candidate = |release: &str, family: &str, score: u16| MusicBrainzMatch {
            recording_mbid: format!("recording-{score}"),
            recording_title: "The Things We Do for Love".to_string(),
            recording_artist: "10cc".to_string(),
            artist_mbids: vec!["f37c537b-3557-4031-bfd6-ab63ced32854".to_string()],
            release_mbid: release.to_string(),
            release_group_mbid: Some(family.to_string()),
            release_group_title: Some(family.to_string()),
            release_class: ReleaseClass::Compilation,
            release_title: family.to_string(),
            release_artist: "Various Artists".to_string(),
            release_date: Some("2009".to_string()),
            country: Some("US".to_string()),
            score,
            verified_recording_id: false,
            url: String::new(),
        };
        let mut matches = vec![
            candidate("low", "A Family", 61),
            candidate("high", "Z Family", 94),
            candidate("middle", "M Family", 78),
        ];

        finalize_interactive_matches(&mut matches);

        assert_eq!(
            matches.iter().map(|item| item.score).collect::<Vec<_>>(),
            vec![94, 78, 61]
        );
    }

    #[test]
    fn same_artist_album_is_visible_ahead_of_exact_compilation_editions() {
        let candidate = |release: &str, artist: &str, class, score| MusicBrainzMatch {
            recording_mbid: format!("recording-{score}"),
            recording_title: "The Loco-Motion".to_string(),
            recording_artist: "Little Eva".to_string(),
            artist_mbids: vec!["531643e6-b3ba-4c7f-9d0d-f2831dc42317".to_string()],
            release_mbid: release.to_string(),
            release_group_mbid: Some(format!("family-{release}")),
            release_group_title: Some(release.to_string()),
            release_class: class,
            release_title: release.to_string(),
            release_artist: artist.to_string(),
            release_date: Some("1962".to_string()),
            country: Some("US".to_string()),
            score,
            verified_recording_id: false,
            url: String::new(),
        };
        let mut matches = vec![
            candidate("comp-a", "Various Artists", ReleaseClass::Compilation, 100),
            candidate("comp-b", "Various Artists", ReleaseClass::Compilation, 100),
            candidate(
                "db5caf84-8053-4ab8-a7f5-eb1cd8c954d6",
                "Little Eva",
                ReleaseClass::Compilation,
                94,
            ),
        ];
        assert!(!has_focused_artist_album(&matches[..2], "Little Eva"));
        finalize_interactive_matches(&mut matches);
        assert!(preferred_artist_release(&matches[0]));
        assert_eq!(
            matches[0].release_mbid,
            "db5caf84-8053-4ab8-a7f5-eb1cd8c954d6"
        );
        assert_eq!(matches[0].score, 94);
    }

    #[test]
    fn artist_identity_name_validation_rejects_the_wrong_performer() {
        assert!(artist_names_compatible("The Beatles", "Beatles"));
        assert!(artist_names_compatible(
            "Earth, Wind & Fire",
            "Earth Wind and Fire"
        ));
        assert!(!artist_names_compatible("10cc", "Elton John"));
    }
}
