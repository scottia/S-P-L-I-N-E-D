//! Local artist presentation cache. Catalog membership and biography edits remain in their databases.

use crate::storage::{Storage, artist_art_name_key, sha256_hex};
use serde::{Deserialize, Serialize};
use std::{
    collections::{BTreeMap, VecDeque},
    fs,
    io::{ErrorKind, Read},
    path::{Path, PathBuf},
    sync::{Mutex, OnceLock, atomic::{AtomicUsize, Ordering}},
    time::{SystemTime, UNIX_EPOCH},
};

const MAX_BYTES: u64 = 128 * 1024;
const REFRESH_SECONDS: u64 = 600;
const RETRY_SECONDS: u64 = 30;
const ATTEMPT_SECONDS: u64 = 90;

#[derive(Clone, Debug, Default, Deserialize, Serialize, PartialEq)]
#[serde(default)]
pub struct Similar {
    pub name: String,
    pub artwork: String,
    pub provider_id: String,
    pub cover_id: String,
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn preserves_verified_data_on_failed_and_superseded_attempts() {
        let root = tempfile::tempdir().unwrap();
        let storage = Storage::new(root.path().join("v4_common")).unwrap();
        let store = Store::new(storage, "Straße");
        let key = provider_key("https://navidrome.invalid/");
        let revision = store.begin(&key, false).unwrap();
        assert!(store.begin(&key, true).is_none());
        store.finish(
            &key,
            revision,
            Some(Overview {
                biography: "Verified".into(),
                top_songs: vec!["One".into()],
                ..Overview::default()
            }),
        );
        let fresh = store.begin(&key, true).unwrap();
        store.finish(
            &key,
            revision,
            Some(Overview {
                biography: "Stale".into(),
                ..Overview::default()
            }),
        );
        store.finish(&key, fresh, None);
        let doc = store.read().unwrap();
        assert_eq!(doc.provider_for(&key).biography, "Verified");
        assert_eq!(doc.provider_for(&key).top_songs, ["One"]);
        assert!(doc.delay(&key) <= RETRY_SECONDS && doc.delay(&key) > 0);
        assert!(doc.provider_for("").biography.is_empty());
        assert!(store.artwork("_shared/navidrome/../relative.png").is_none());
        assert!(store.artwork("C:/music/portrait.png").is_none());
    }

    #[test]
    fn external_portraits_round_trip_using_the_portable_artwork_reference() {
        let fixture = tempfile::tempdir().unwrap();
        let art = fixture.path().join("External images");
        fs::create_dir(&art).unwrap();
        let portrait = art.join("portrait.png");
        image::RgbaImage::new(2, 2).save(&portrait).unwrap();
        let storage = Storage::new(fixture.path().join("v4_common")).unwrap()
            .with_directories(&crate::config::WindowsDirectories {
                artist_art: art.display().to_string(),
                ..Default::default()
            });
        let music = fixture.path().join("Music");
        let reference = portable_reference(&portrait, &music, &storage).unwrap();
        assert_eq!(reference, "storage/_shared/art/artist_art/portrait.png");
        assert_eq!(resolve_picture(&reference, &music, &storage).unwrap(), portrait);
        let store = Store::new(storage, "Artist");
        assert_eq!(store.reference(&portrait), "_shared/art/artist_art/portrait.png");
        assert_eq!(store.artwork(&store.reference(&portrait)).unwrap(), portrait);
        assert!(store.artwork("_shared/art/artist_art/../outside.png").is_none());
    }

    #[test]
    fn windows_and_webgui_open_and_extend_the_same_portable_profile() {
        let root = tempfile::tempdir().unwrap();
        let storage = Storage::new(root.path().join("v4_common")).unwrap();
        let store = Store::new(storage.clone(), "Straße");
        let key = provider_key("https://navidrome.invalid/");
        let image_root = storage.path("navidrome");
        fs::create_dir_all(&image_root).unwrap();
        let portrait = image_root.join(crate::storage::navidrome_artwork_filename(
            "https://navidrome.invalid",
            "portrait",
            192,
        ));
        image::RgbaImage::new(16, 16).save(&portrait).unwrap();
        let contents = fs::read(&portrait).unwrap();
        let reference = store.reference(&portrait);
        let revision = store.begin(&key, false).unwrap();
        store.finish(
            &key,
            revision,
            Some(Overview {
                biography: "Windows provider biography".into(),
                biography_source: "Navidrome".into(),
                portrait: reference.clone(),
                banner: reference,
                similar: vec![Similar {
                    name: "Álfa".into(),
                    ..Similar::default()
                }],
                genres: vec!["Jazz".into()],
                top_songs: vec!["One".into()],
                ..Overview::default()
            }),
        );
        let reopened = Store::new(storage.clone(), "STRASSE");
        assert_eq!(reopened.path, store.path);
        assert_eq!(reopened.read().unwrap().provider.top_songs, ["One"]);
        let music = root.path().join("music");
        let album = music.join("Straße").join("Fixture");
        fs::create_dir_all(&album).unwrap();
        let cover = album.join("cover.png");
        image::RgbaImage::new(16, 16).save(&cover).unwrap();
        let folder = portable_reference(&album, &music, &storage).unwrap();
        let card = Card {
            version: 1,
            albums: BTreeMap::from([(folder.clone(), CardAlbum {
                title: "Fixture".into(), display_title: "Fixture".into(),
                category: "artist".into(), year: "2003".into(),
                cover: Some(CardPicture {
                    reference: portable_reference(&cover, &music, &storage).unwrap(),
                    stamp: file_stamp(&cover, false).unwrap(),
                }),
                ..CardAlbum::default()
            })]),
            ..Card::default()
        };
        assert!(store.save_card(0, 10, card.clone()));
        assert!(reopened.save_card(1, 11, card.clone()));
        assert_eq!(reopened.read().unwrap().card_revision, 1);
        if let Some(python) = std::env::var_os("SPLINED_STORAGE_TEST_PYTHON") {
            let script = r#"
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import sys
from webgui.artist_overview import Store, file_stamp, overview, provider_key, resolve_reference
from webgui.storage import Storage, navidrome_artwork_filename
from PIL import Image
root, path = map(Path, sys.argv[1:3])
store = Store(Storage(root), "STRASSE")
assert store.path.samefile(path)
key = provider_key("https://navidrome.invalid")
doc = store.read()
card = deepcopy(doc["card"])
album = card["albums"]["music/Straße/Fixture"]
cover = resolve_reference(album["cover"]["reference"], root / "music", store.storage, artwork=True)
assert cover.samefile(root / "music" / "Straße" / "Fixture" / "cover.png")
assert album["cover"]["stamp"] == file_stamp(cover)
album["rating"] = 5
assert store.save_card(doc["card_revision"], card, seen=12)
provider = store.provider_for(doc, key)
assert provider["biography"] == "Windows provider biography"
assert provider["top_songs"] == ["One"] and provider["genres"] == ["Jazz"]
assert provider["similar"][0]["name"] == "Álfa"
portrait = store.artwork(provider["portrait"])
assert portrait.samefile(store.artwork(provider["banner"]))
assert sha256(portrait.read_bytes()).hexdigest() == sys.argv[3]
lease = store.begin(key, force=True)
peer = portrait.parent / navidrome_artwork_filename("https://navidrome.invalid", "peer", 192)
Image.new("RGBA", (16, 16), "blue").save(peer)
store.finish(key, lease, overview(biography="WebGUI provider biography", biography_source="Navidrome",
                               external_url="https://fixture.invalid/artist", banner=store.reference(peer),
                               similar=[{"name": "Álfa", "artwork": store.reference(peer),
                                         "cover_id": "peer", "provider_id": "peer-1"}],
                               genres=["Soul"], top_songs=["Two"]))
"#;
            let output = std::process::Command::new(python)
                .args(["-c", script])
                .arg(root.path())
                .arg(&store.path)
                .arg(sha256_hex(&contents))
                .output()
                .unwrap();
            assert!(
                output.status.success(),
                "{}",
                String::from_utf8_lossy(&output.stderr)
            );
            let result = reopened.read().unwrap();
            assert_eq!(result.card.unwrap().albums[&folder].rating, Some(5));
            assert_eq!(result.provider.biography, "WebGUI provider biography");
            assert_eq!(result.provider.top_songs, ["Two"]);
            assert_eq!(result.provider.genres, ["Soul"]);
            assert_eq!(
                result.provider.external_url,
                "https://fixture.invalid/artist"
            );
            let banner = reopened.artwork(&result.provider.banner).unwrap();
            assert_eq!(
                banner,
                reopened
                    .artwork(&result.provider.similar[0].artwork)
                    .unwrap()
            );
            assert_ne!(fs::read(banner).unwrap(), contents);
            assert_eq!(
                reopened.artwork(&result.provider.portrait).unwrap(),
                portrait
            );
            assert_eq!(fs::read(portrait).unwrap(), contents);
        }
        assert_eq!(
            fs::read_dir(storage.path("cache").join("windows/artist-overview"))
                .unwrap()
                .count(),
            1
        );
    }

    #[test]
    fn card_publication_preserves_old_readers_and_rejects_stale_writers() {
        let root = tempfile::tempdir().unwrap();
        let store = Store::new(Storage::new(root.path().join("v4_common")).unwrap(), "Artist");
        store.save_local(5, Overview { biography: "Verified".into(), ..Overview::default() });
        let original = fs::read(&store.path).unwrap();
        let claim = store.path.with_extension("json.pending");
        fs::File::create(&claim).unwrap();
        let card = Card { version: 1, ..Card::default() };
        assert!(!store.save_card(0, 10, card.clone()));
        assert_eq!(fs::read(&store.path).unwrap(), original);
        assert_eq!(store.read().unwrap().local.biography, "Verified");
        fs::remove_file(claim).unwrap();
        assert!(store.save_card(0, 10, card.clone()));
        let different = Card { roles: vec!["Featured".into()], ..card };
        assert!(!store.save_card(0, 11, different.clone()));
        assert!(!store.save_card(1, 9, different.clone()));
        assert!(store.save_card(1, 12, different));
        assert_eq!(store.read().unwrap().card_revision, 2);
    }
}

#[derive(Clone, Debug, Default, Deserialize, Serialize, PartialEq)]
#[serde(default)]
pub struct Overview {
    pub portrait: String,
    pub banner: String,
    pub biography: String,
    pub biography_source: String,
    pub external_url: String,
    pub genres: Vec<String>,
    pub similar: Vec<Similar>,
    pub top_songs: Vec<String>,
}

impl Overview {
    fn has_evidence(&self) -> bool {
        !self.portrait.is_empty()
            || !self.banner.is_empty()
            || !self.biography.is_empty()
            || !self.external_url.is_empty()
            || !self.genres.is_empty()
            || !self.similar.is_empty()
            || !self.top_songs.is_empty()
    }

    pub fn merge(&mut self, update: Self) {
        if !update.biography.is_empty() {
            self.biography = update.biography;
            self.biography_source = update.biography_source;
        }
        if !update.portrait.is_empty() {
            self.portrait = update.portrait;
        }
        if !update.banner.is_empty() {
            self.banner = update.banner;
        }
        if !update.external_url.is_empty() {
            self.external_url = update.external_url;
        }
        if !update.genres.is_empty() {
            self.genres = update.genres;
        }
        if !update.similar.is_empty() {
            let existing = &self.similar;
            self.similar = update
                .similar
                .into_iter()
                .map(|mut similar| {
                    if similar.artwork.is_empty()
                        && !similar.cover_id.is_empty()
                        && let Some(previous) = existing.iter().find(|previous| {
                            previous.provider_id == similar.provider_id
                                && previous.cover_id == similar.cover_id
                        })
                    {
                        similar.artwork.clone_from(&previous.artwork);
                    }
                    similar
                })
                .collect();
        }
        if !update.top_songs.is_empty() {
            self.top_songs = update.top_songs;
        }
    }
}

#[derive(Clone, Debug, Deserialize, Serialize)]
pub struct Profile {
    pub version: u32,
    pub identity: String,
    pub artist: String,
    pub local: Overview,
    pub local_revision: u64,
    pub provider: Overview,
    pub provider_key: String,
    pub provider_revision: u64,
    pub attempt_key: String,
    pub attempt_revision: u64,
    pub retry_at: u64,
    pub refreshing: bool,
    #[serde(default, skip_serializing_if = "Option::is_none", deserialize_with = "read_card")]
    pub card: Option<Card>,
    #[serde(default, skip_serializing_if = "is_zero")]
    pub card_revision: u64,
    #[serde(default, skip_serializing_if = "is_zero")]
    pub card_seen: u64,
}

fn is_zero(value: &u64) -> bool { *value == 0 }

fn read_card<'de, D: serde::Deserializer<'de>>(value: D) -> Result<Option<Card>, D::Error> {
    let decoded = serde_json::Value::deserialize(value)?;
    Ok(serde_json::from_value::<Card>(decoded).ok().filter(|card| card.version == 1))
}

pub type FileStamp = [u64; 2];

#[derive(Clone, Debug, Default, Deserialize, Serialize, PartialEq, Eq)]
pub struct Card {
    pub version: u8,
    pub mbid: String,
    pub roles: Vec<String>,
    pub genres: Vec<String>,
    pub indexed_tracks: Vec<String>,
    pub albums: BTreeMap<String, CardAlbum>,
    pub art: Option<CardArt>,
}

#[derive(Clone, Debug, Default, Deserialize, Serialize, PartialEq, Eq)]
pub struct CardAlbum {
    pub title: String,
    pub display_title: String,
    pub year: String,
    pub mbid: String,
    pub category: String,
    pub featured: bool,
    pub rating: Option<u8>,
    pub cover_stem: String,
    pub indexed_cover: String,
    pub directory_stamp: Option<FileStamp>,
    pub cover: Option<CardPicture>,
}

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq, Eq)]
pub struct CardPicture {
    pub reference: String,
    pub stamp: FileStamp,
}

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq, Eq)]
pub struct CardArt {
    pub targets: Vec<CardArtTarget>,
    pub images: Vec<CardArtImage>,
}

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq, Eq)]
pub struct CardArtTarget {
    pub directory: String,
    pub stem: String,
    pub stamp: FileStamp,
}

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq, Eq)]
pub struct CardArtImage {
    #[serde(flatten)]
    pub picture: CardPicture,
    pub role: String,
    pub width: u32,
    pub height: u32,
    pub frames: u32,
    pub format: String,
}

pub fn file_stamp(path: &Path, directory: bool) -> Option<FileStamp> {
    let stat = fs::symlink_metadata(path).ok()?;
    if if directory { !stat.is_dir() } else { !stat.is_file() } {
        return None;
    }
    let timestamp = stat.modified().ok()?.duration_since(UNIX_EPOCH).ok()?.as_nanos();
    Some([timestamp.try_into().ok()?, if directory { 0 } else { stat.len() }])
}

fn reference_parts(reference: &str) -> Option<(&str, &str)> {
    if reference.contains(['\\', ':', '\0']) {
        return None;
    }
    let (prefix, suffix) = reference.split_once('/')?;
    if suffix.split('/').any(|part| part.is_empty() || part.ends_with(['.', ' '])) {
        return None;
    }
    match prefix {
        "music" => Some((prefix, suffix)),
        "storage" if suffix == "_shared/art/artist_art" || suffix.starts_with("_shared/art/artist_art/") =>
            Some((prefix, suffix)),
        _ => None,
    }
}

pub fn portable_reference(path: &Path, music: &Path, storage: &Storage) -> Option<String> {
    for (prefix, root) in [
        ("music", music),
        ("storage/_shared/art/artist_art", storage.path("artist_art").as_path()),
    ] {
        if let Ok(relative) = path.strip_prefix(root) {
            let value = format!("{prefix}/{}", relative.to_str()?.replace('\\', "/"));
            if reference_parts(&value).is_some() {
                return Some(value);
            }
        }
    }
    None
}

pub fn resolve_picture(reference: &str, music: &Path, storage: &Storage) -> Option<PathBuf> {
    let (kind, suffix) = reference_parts(reference)?;
    let (root, path) = if kind == "music" {
        (music.to_path_buf(), music.join(suffix))
    } else {
        let root = storage.path("artist_art");
        let relative = Path::new(suffix).strip_prefix(crate::storage::paths().get("artist_art")?).ok()?;
        let path = root.join(relative);
        (root, path)
    };
    if !matches!(path.extension()?.to_str()?.to_ascii_lowercase().as_str(), "jpg" | "jpeg" | "png" | "webp") {
        return None;
    }
    path.canonicalize().ok()?.starts_with(root.canonicalize().ok()?).then_some(path)
}

impl Profile {
    pub fn provider_for(&self, key: &str) -> Overview {
        if !key.is_empty() && key == self.provider_key {
            self.provider.clone()
        } else {
            Overview::default()
        }
    }

    pub fn delay(&self, key: &str) -> u64 {
        if !key.is_empty() && self.attempt_key == key {
            self.retry_at.saturating_sub(now())
        } else {
            0
        }
    }
}

pub fn provider_key(server: &str) -> String {
    sha256_hex(server.trim().trim_end_matches('/').as_bytes())
}

fn now() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
}

pub fn observation() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis() as u64
}

pub fn card_observation() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).ok()
        .and_then(|time| time.as_nanos().try_into().ok()).unwrap_or_default()
}

static ACTIVE_PROVIDER_REFRESHES: AtomicUsize = AtomicUsize::new(0);

pub struct RefreshSlot;

impl RefreshSlot {
    pub fn acquire() -> Option<Self> {
        ACTIVE_PROVIDER_REFRESHES
            .try_update(Ordering::AcqRel, Ordering::Acquire, |active| {
                (active < 2).then_some(active + 1)
            })
            .ok()
            .map(|_| Self)
    }
}

impl Drop for RefreshSlot {
    fn drop(&mut self) {
        ACTIVE_PROVIDER_REFRESHES.fetch_sub(1, Ordering::Release);
    }
}

pub struct Store {
    storage: Storage,
    identity: String,
    artist: String,
    path: PathBuf,
}

type ProfileStamp = (u64, Option<SystemTime>, Option<SystemTime>);
type ProfileCache = VecDeque<(PathBuf, ProfileStamp, Profile)>;
static PROFILE_CACHE: OnceLock<Mutex<ProfileCache>> = OnceLock::new();

struct Publication(PathBuf);

impl Drop for Publication {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.0);
    }
}

impl Store {
    pub fn new(storage: Storage, artist: &str) -> Self {
        let identity = artist_art_name_key(artist);
        let path = storage
            .path("cache").join("windows/artist-overview")
            .join(format!("artist-{identity}-overview.json"));
        Self {
            storage,
            identity,
            artist: artist.trim().into(),
            path,
        }
    }

    pub fn read(&self) -> Option<Profile> {
        let metadata = fs::symlink_metadata(&self.path).ok()?;
        if !metadata.is_file() {
            return None;
        }
        let stamp = (metadata.len(), metadata.modified().ok(), metadata.created().ok());
        let cache = PROFILE_CACHE.get_or_init(|| Mutex::new(VecDeque::new()));
        if let Ok(mut items) = cache.lock()
            && let Some(index) = items.iter().position(|(path, key, _)| path == &self.path && *key == stamp)
            && let Some(item) = items.remove(index)
        {
            let profile = item.2.clone();
            items.push_front(item);
            return Some(profile);
        }
        let profile = self.read_uncached()?;
        if let Ok(mut items) = cache.lock() {
            items.retain(|(path, _, _)| path != &self.path);
            items.push_front((self.path.clone(), stamp, profile.clone()));
            items.truncate(64);
        }
        Some(profile)
    }

    fn read_uncached(&self) -> Option<Profile> {
        if !fs::symlink_metadata(&self.path).ok()?.is_file() {
            return None;
        }
        let mut bytes = Vec::new();
        fs::File::open(&self.path)
            .ok()?
            .take(MAX_BYTES + 1)
            .read_to_end(&mut bytes)
            .ok()?;
        if bytes.len() as u64 > MAX_BYTES {
            return None;
        }
        let mut profile: Profile = serde_json::from_slice(&bytes).ok()?;
        if profile.card.is_none() || profile.card_revision == 0 {
            profile.card = None;
            profile.card_revision = 0;
            profile.card_seen = 0;
        }
        (profile.version == 1
            && profile.identity == self.identity
            && artist_art_name_key(&profile.artist) == self.identity)
            .then_some(profile)
    }

    fn empty(&self) -> Profile {
        Profile {
            version: 1,
            identity: self.identity.clone(),
            artist: self.artist.clone(),
            local: Overview::default(),
            local_revision: 0,
            provider: Overview::default(),
            provider_key: String::new(),
            provider_revision: 0,
            attempt_key: String::new(),
            attempt_revision: 0,
            retry_at: 0,
            refreshing: false,
            card: None,
            card_revision: 0,
            card_seen: 0,
        }
    }

    fn update<T>(&self, edit: impl FnOnce(&mut Profile) -> Option<T>) -> Option<T> {
        let parent = self.path.parent()?;
        fs::create_dir_all(parent).ok()?;
        let claim = self.path.with_extension("json.pending");
        let mut attempts = 0;
        let _publication = loop {
            match fs::OpenOptions::new()
                .create_new(true)
                .write(true)
                .open(&claim)
            {
                Ok(file) => {
                    drop(file);
                    break Publication(claim);
                }
                Err(error) if error.kind() == ErrorKind::AlreadyExists && attempts < 6 => {
                    attempts += 1;
                    std::thread::sleep(std::time::Duration::from_millis(10));
                }
                Err(_) => return None,
            }
        };
        let mut profile = match self.read_uncached() {
            Some(profile) => profile,
            None if fs::symlink_metadata(&self.path).is_ok() => return None,
            None => self.empty(),
        };
        let result = edit(&mut profile)?;
        let body = serde_json::to_vec(&profile).ok()?;
        if body.len() as u64 > MAX_BYTES {
            return None;
        }
        crate::safe_write::replace_binary_file(
            &self.path,
            &body,
            "Artist Overview cache",
            |path| {
                let verified: Profile =
                    serde_json::from_slice(&fs::read(path).map_err(|e| e.to_string())?)
                        .map_err(|e| e.to_string())?;
                (verified.version == 1 && verified.identity == self.identity)
                    .then_some(())
                    .ok_or_else(|| "Unexpected Artist Overview identity".into())
            },
        )
        .ok()?;
        if let Some(cache) = PROFILE_CACHE.get()
            && let Ok(mut items) = cache.lock()
        {
            items.retain(|(path, _, _)| path != &self.path);
        }
        Some(result)
    }

    pub fn save_card(&self, expected_revision: u64, seen: u64, card: Card) -> bool {
        if let Some(current) = self.read() && current.card.as_ref() == Some(&card) {
            return current.card_revision == expected_revision;
        }
        self.update(|profile| {
            if profile.card_revision != expected_revision || profile.card_seen > seen {
                return None;
            }
            if profile.card.as_ref() == Some(&card) {
                return None;
            }
            profile.card_revision = expected_revision.checked_add(1)?;
            profile.card_seen = seen;
            profile.card = Some(card);
            Some(())
        }).is_some()
    }

    pub fn save_local(&self, seen: u64, local: Overview) {
        if local == Overview::default() || self.read().is_some_and(|profile| profile.local == local)
        {
            return;
        }
        self.update(|profile| {
            let mut merged = profile.local.clone();
            merged.merge(local);
            if seen <= profile.local_revision || profile.local == merged {
                return None;
            }
            profile.local_revision = seen;
            profile.local = merged;
            Some(())
        });
    }

    pub fn begin(&self, key: &str, force: bool) -> Option<u64> {
        if key.is_empty() {
            return None;
        }
        let may_start = |profile: &Profile| {
            profile.retry_at <= now()
                || (profile.attempt_key != key || force) && !profile.refreshing
        };
        if self.read().is_some_and(|profile| !may_start(&profile)) {
            return None;
        }
        self.update(|profile| {
            if !may_start(profile) {
                return None;
            }
            profile.attempt_key = key.into();
            profile.attempt_revision = profile.attempt_revision.checked_add(1)?;
            profile.retry_at = now() + ATTEMPT_SECONDS;
            profile.refreshing = true;
            Some(profile.attempt_revision)
        })
    }

    pub fn finish(&self, key: &str, revision: u64, data: Option<Overview>) {
        let data = data.filter(Overview::has_evidence);
        self.update(|profile| {
            if profile.attempt_key != key
                || profile.attempt_revision != revision
                || !profile.refreshing
            {
                return None;
            }
            profile.refreshing = false;
            profile.retry_at = now()
                + if data.is_some() {
                    REFRESH_SECONDS
                } else {
                    RETRY_SECONDS
                };
            if let Some(data) = data {
                if profile.provider_key != key {
                    profile.provider = Overview::default();
                }
                profile.provider_key = key.into();
                profile.provider_revision = revision;
                profile.provider.merge(data);
            }
            Some(())
        });
    }

    pub fn reference(&self, path: &Path) -> String {
        let Some(parent) = path.parent() else { return String::new() };
        let Some(purpose) = Self::ARTWORK_FOLDERS.iter().find(|key| self.storage.path(key) == parent) else {
            return String::new();
        };
        let Some(name) = path.file_name().and_then(|name| name.to_str()) else {
            return String::new();
        };
        let reference = format!("{}/{name}", crate::storage::paths()[*purpose]);
        self.artwork(&reference).map_or_else(String::new, |_| reference)
    }

    const ARTWORK_FOLDERS: [&str; 5] = [
        "artist_art", "navidrome", "default_thumb_cache", "active_thumbs", "inactive_thumbs",
    ];

    pub fn artwork(&self, reference: &str) -> Option<PathBuf> {
        let (parent, name) = reference.rsplit_once('/')?;
        let purpose = Self::ARTWORK_FOLDERS.iter().find(|key| crate::storage::paths()[**key] == parent)?;
        if name == "." || name == ".."
            || name.is_empty()
            || name.contains(['\\', ':', '\0'])
        {
            return None;
        }
        let root = self.storage.path(purpose);
        let path = root.join(name);
        if !matches!(
            path.extension()?.to_str()?.to_ascii_lowercase().as_str(),
            "png" | "jpg" | "jpeg" | "webp"
        ) || !fs::symlink_metadata(&path).ok()?.is_file()
        {
            return None;
        }
        let root = root.canonicalize().ok()?;
        path.canonicalize().ok()?.starts_with(root).then_some(path)
    }
}
