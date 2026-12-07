//! Portable presentation data. Catalog membership and biography edits remain in their databases.

use crate::storage::{Storage, artist_art_name_key, sha256_hex};
use serde::{Deserialize, Serialize};
use std::{
    fs,
    io::{ErrorKind, Read},
    path::{Path, PathBuf},
    sync::atomic::{AtomicUsize, Ordering},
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
        let storage = Storage::new(root.path()).unwrap();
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
    fn windows_and_webgui_open_and_extend_the_same_portable_profile() {
        let root = tempfile::tempdir().unwrap();
        let storage = Storage::new(root.path()).unwrap();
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
        if let Some(python) = std::env::var_os("SPLINED_STORAGE_TEST_PYTHON") {
            let script = r#"
from hashlib import sha256
from pathlib import Path
import sys
from webgui.artist_overview import Store, overview, provider_key
from webgui.storage import Storage, navidrome_artwork_filename
from PIL import Image
root, path = map(Path, sys.argv[1:3])
store = Store(Storage(root), "STRASSE")
assert store.path.samefile(path)
key = provider_key("https://navidrome.invalid")
doc = store.read()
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
            fs::read_dir(storage.path("default_thumb_cache"))
                .unwrap()
                .count(),
            1
        );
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

static ACTIVE_PROVIDER_REFRESHES: AtomicUsize = AtomicUsize::new(0);

pub struct RefreshSlot;

impl RefreshSlot {
    pub fn acquire() -> Option<Self> {
        ACTIVE_PROVIDER_REFRESHES
            .fetch_update(Ordering::AcqRel, Ordering::Acquire, |active| {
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
            .path("default_thumb_cache")
            .join(format!("artist-{identity}-overview.json"));
        Self {
            storage,
            identity,
            artist: artist.trim().into(),
            path,
        }
    }

    pub fn read(&self) -> Option<Profile> {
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
        let profile: Profile = serde_json::from_slice(&bytes).ok()?;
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
        let mut profile = match self.read() {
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
        Some(result)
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
        let Ok(relative) = path.strip_prefix(self.storage.root()) else {
            return String::new();
        };
        let name = relative.to_string_lossy().replace('\\', "/");
        self.artwork(&name).map_or_else(String::new, |_| name)
    }

    pub fn artwork(&self, reference: &str) -> Option<PathBuf> {
        let (parent, name) = reference.rsplit_once('/')?;
        let allowed = [
            "artist_art",
            "navidrome",
            "default_thumb_cache",
            "active_thumbs",
            "inactive_thumbs",
        ];
        if !allowed
            .iter()
            .any(|purpose| crate::storage::paths()[*purpose] == parent)
            || name.is_empty()
            || name.contains(['\\', ':', '\0'])
        {
            return None;
        }
        let path = self.storage.root().join(reference);
        if !matches!(
            path.extension()?.to_str()?.to_ascii_lowercase().as_str(),
            "png" | "jpg" | "jpeg" | "webp"
        ) || !fs::symlink_metadata(&path).ok()?.is_file()
        {
            return None;
        }
        let root = self.storage.root().canonicalize().ok()?;
        path.canonicalize().ok()?.starts_with(root).then_some(path)
    }
}
