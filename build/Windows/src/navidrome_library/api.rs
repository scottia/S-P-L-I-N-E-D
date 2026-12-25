//! Same two inventories as WebGUI. OpenSubsonic has the artist roles, while
//! native song rows supply the real path, primary identities and ordered credits.
use super::{Artist, Input, Track};
use crate::library::{Result, Setup};
use crate::review_storage::checked;
use crate::source::navidrome::{NavidromeCompanion, NavidromeCredential};
use serde_json::{Value, json};
use std::collections::BTreeMap;
use std::path::Path;
use std::time::{Duration, Instant};

const ARTIST_PAGE: usize = 1000;
const SONG_PAGE: usize = 500;

fn text<'a>(v: &'a Value, key: &str) -> Result<&'a str> {
    v[key]
        .as_str()
        .ok_or_else(|| format!("Navidrome returned an invalid {key}.").into())
}

fn mbid(v: &Value) -> String {
    let s = v.as_str().unwrap_or_default().trim().to_ascii_lowercase();
    if s.len() == 36
        && s != "00000000-0000-0000-0000-000000000000"
        && s.bytes().enumerate().all(|(i, b)| {
            if matches!(i, 8 | 13 | 18 | 23) {
                b == b'-'
            } else {
                b.is_ascii_hexdigit()
            }
        })
    {
        s
    } else {
        String::new()
    }
}

fn song(mut row: Value) -> Result<Track> {
    let mut roles = row["participants"].take();
    for people in roles
        .as_object_mut()
        .ok_or("Missing Navidrome participants")?
        .values_mut()
    {
        for person in people.as_array_mut().ok_or("Invalid Navidrome role")? {
            person
                .as_object_mut()
                .ok_or("Invalid Navidrome credit")?
                .retain(|k, _| matches!(k.as_str(), "id" | "name" | "subRole" | "mbzArtistId"));
        }
    }
    let credits = roles["artist"]
        .as_array()
        .ok_or("Missing Navidrome artist roles")?
        .iter()
        .map(|p| Ok(text(p, "id")?.to_owned()))
        .collect::<Result<Vec<_>>>()?;
    let owner = row["albumArtistId"]
        .as_str()
        .filter(|s| !s.is_empty())
        .or_else(|| roles["albumartist"][0]["id"].as_str())
        .ok_or("Missing Navidrome album artist")?;
    let date = row["date"]
        .as_str()
        .filter(|s| !s.is_empty())
        .map(str::to_owned)
        .or_else(|| row["year"].as_u64().map(|n| n.to_string()))
        .unwrap_or_default();
    let participants = json!({
        "artist_id": text(&row, "artistId")?, "album_artist_id": owner, "roles": roles,
        "album_artist": row["albumArtist"], "disc":row["discNumber"], "track":row["trackNumber"],
        "date":date, "genre":row["genre"], "size":row["size"], "duration":row["duration"],
        "mbz_artist_id":row["mbzArtistId"], "mbz_album_artist_id":row["mbzAlbumArtistId"],
        "mbz_release_group_id":row["mbzReleaseGroupId"], "mbz_release_track_id":row["mbzReleaseTrackId"]
    });
    Ok(Track {
        path: text(&row, "path")?.into(),
        album_id: text(&row, "albumId")?.into(),
        track_id: text(&row, "id")?.into(),
        title: text(&row, "title")?.into(),
        album: text(&row, "album")?.into(),
        artist: text(&row, "artist")?.into(),
        recording: mbid(&row["mbzRecordingID"]),
        release_id: mbid(&row["mbzAlbumId"]),
        compilation: row["compilation"].as_bool().unwrap_or(false),
        credits,
        participants,
    })
}

async fn check_library(client: &NavidromeCompanion, library: u64) -> Result<()> {
    let ping = client.request_value("ping", &[]).await?;
    if !text(&ping, "type")?.eq_ignore_ascii_case("navidrome") {
        return Err("Expected a Navidrome server.".into());
    }
    if ping["openSubsonic"] == true {
        client
            .request_value("getOpenSubsonicExtensions", &[])
            .await?;
    }
    let folders = client.request_value("getMusicFolders", &[]).await?;
    if !folders["musicFolders"]["musicFolder"]
        .as_array()
        .is_some_and(|rows| {
            rows.iter().any(|r| {
                r["id"].as_u64() == Some(library)
                    || r["id"].as_str().and_then(|s| s.parse::<u64>().ok()) == Some(library)
            })
        })
    {
        return Err("The saved connection cannot access the selected Navidrome library.".into());
    }
    Ok(())
}

async fn status(client: &NavidromeCompanion, method: &str) -> Result<Value> {
    let mut r = client.request_value(method, &[]).await?;
    if !r["scanStatus"]["scanning"].is_boolean() {
        return Err("Missing Navidrome scan status.".into());
    }
    Ok(r["scanStatus"].take())
}

async fn read(
    cfg: &Setup,
    scan: bool,
    progress: &mut dyn FnMut(String) -> Result<()>,
) -> Result<Input> {
    let library = cfg
        .navidrome
        .rsplit(':')
        .next()
        .and_then(|v| v.parse::<u64>().ok())
        .filter(|n| *n > 0)
        .ok_or("Invalid Navidrome library number.")?;
    let file =
        checked(&Path::new(&cfg.workspace.credentials.credential_dir).join("navidrome.json"))?;
    let credential = NavidromeCredential::load(file)
        .map_err(|_| "Check the Windows Navidrome connection in Settings.")?;
    let client = NavidromeCompanion::for_inventory(credential)?;
    check_library(&client, library).await?;
    let mut before = status(&client, "getScanStatus").await?;
    if scan {
        if before["scanning"] == false {
            before = status(&client, "startScan").await?;
        }
        let start = Instant::now();
        while before["scanning"] == true && start.elapsed() < Duration::from_secs(1800) {
            progress("Waiting for Navidrome scan".into())?;
            tokio::time::sleep(Duration::from_secs(3)).await;
            before = status(&client, "getScanStatus").await?;
        }
    }
    if before["scanning"] == true {
        return Err("Wait for Navidrome to finish scanning.".into());
    }
    let mut artists = BTreeMap::new();
    for page in 0..=5000 {
        if page == 5000 {
            return Err("Navidrome artist paging limit reached.".into());
        }
        progress(format!("{} artist credits", artists.len()))?;
        let mut result = client
            .request_value(
                "search3",
                &[
                    ("query", "\"\"".into()),
                    ("musicFolderId", library.to_string()),
                    ("artistCount", ARTIST_PAGE.to_string()),
                    ("artistOffset", artists.len().to_string()),
                    ("albumCount", "0".into()),
                    ("songCount", "0".into()),
                ],
            )
            .await?;
        if !result["searchResult3"].is_object() {
            return Err("Incomplete Navidrome artist inventory.".into());
        }
        let rows = &mut result["searchResult3"]["artist"];
        if rows.is_null() {
            break;
        }
        let rows = rows
            .as_array_mut()
            .ok_or("Invalid Navidrome artist page.")?;
        if rows.is_empty() {
            break;
        }
        if rows.len() > ARTIST_PAGE {
            return Err("Oversized Navidrome artist page.".into());
        }
        for row in rows {
            let id = text(row, "id")?.to_owned();
            let artist: Artist = serde_json::from_value(row.take())
                .map_err(|_| "Incomplete Navidrome artist or roles.")?;
            if artists.insert(id, artist).is_some() {
                return Err("Duplicate Navidrome artist.".into());
            }
        }
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    if artists.is_empty() {
        return Err("Empty Navidrome artist inventory.".into());
    }
    let token = client.native_token().await?;
    let mut tracks = Vec::new();
    // Read from the nearer end of the same ID ordering. Deep offsets can
    // trigger an ambiguous ID query on Navidrome. The final request stops
    // at the first half, even if the server has capped the page size.
    let (mut received, mut total) = (0usize, None::<usize>);
    let mut tail = None;
    while total.is_none_or(|n| received < n) {
        progress(format!("{received} songs"))?;
        if tail.is_none() && total.is_some_and(|n| received >= n.div_ceil(2)) {
            tail = Some((received, tracks.len()));
        }
        let offset = tail.map_or(received, |(first, _)| received - first);
        let limit = total.map_or(SONG_PAGE, |n| (n - received).min(SONG_PAGE));
        let (count, rows) = client
            .song_page(&token, library, offset, limit, tail.is_some())
            .await?;
        if total.is_some_and(|n| n != count)
            || rows.is_empty()
            || rows.len() > limit.min(count.saturating_sub(received))
        {
            return Err("Incomplete or changing Navidrome song inventory.".into());
        }
        total = Some(count);
        received += rows.len();
        for row in rows {
            if row["libraryId"].as_u64() != Some(library) {
                return Err("Song outside the selected Navidrome library.".into());
            }
            if row["missing"] == true {
                continue;
            }
            let path = Path::new(text(&row, "path")?);
            if path
                .extension()
                .is_some_and(|e| e.eq_ignore_ascii_case("mp3") || e.eq_ignore_ascii_case("flac"))
            {
                tracks.push(song(row)?);
            }
        }
    }
    if let Some((_, split)) = tail {
        tracks[split..].reverse();
    }
    let after = status(&client, "getScanStatus").await?;
    if after["scanning"] != false
        || before["count"] != after["count"]
        || before["lastScan"] != after["lastScan"]
    {
        return Err("Navidrome changed during import. Please refresh again.".into());
    }
    check_library(&client, library).await?;
    progress(format!("{} songs · verifying mapped files", tracks.len()))?;
    Input::build(cfg, artists, tracks)
}

pub(super) fn inventory(
    cfg: &Setup,
    scan: bool,
    progress: &mut dyn FnMut(String) -> Result<()>,
) -> Result<Input> {
    tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()?
        .block_on(read(cfg, scan, progress))
}
