//! Installation storage paths. Catalog and queue internals retain their native owners.

use std::collections::HashMap;
use std::path::{Component, Path, PathBuf};
use std::sync::OnceLock;
use sha2::{Digest, Sha256};

pub const ROOT_ENV: &str = "SPLINED_STORAGE_ROOT";
static PATHS: OnceLock<HashMap<String, String>> = OnceLock::new();

pub(crate) fn paths() -> &'static HashMap<String, String> {
    PATHS.get_or_init(|| {
        serde_json::from_str(include_str!("../../WEBGui/webgui/storage-paths.json"))
            .expect("valid checked-in storage paths")
    })
}

pub fn sha256_hex(bytes: &[u8]) -> String {
    use std::fmt::Write;
    let mut hex = String::with_capacity(64);
    for byte in Sha256::digest(bytes) {
        write!(hex, "{byte:02x}").expect("writing to a String");
    }
    hex
}

pub fn artist_art_name_key(name: &str) -> String {
    let name = crate::artist_unicode::search_literal(name);
    format!("name-{}", &sha256_hex(name.as_bytes())[..32])
}

pub fn navidrome_artwork_digest(server: &str, cover_id: &str, size: u32) -> String {
    let identity = format!("{}\n{}\n{size}", server.trim().trim_end_matches('/'), cover_id.trim());
    sha256_hex(identity.as_bytes())
}

pub fn navidrome_artwork_filename(server: &str, cover_id: &str, size: u32) -> String {
    format!("navidrome-{size}-{}.png", navidrome_artwork_digest(server, cover_id, size))
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Storage(PathBuf);

impl Storage {
    pub fn new(root: impl Into<PathBuf>) -> Result<Self, String> {
        let root = root.into();
        if !root.is_absolute() || root.components().any(|item| item == Component::ParentDir) {
            return Err("SPLINED storage root must be an absolute directory without parent traversal.".into());
        }
        if root.exists() && !root.is_dir() {
            return Err(format!("SPLINED storage root is not a directory: {}", root.display()));
        }
        Ok(Self(root))
    }

    pub fn root(&self) -> &Path {
        &self.0
    }

    pub fn path(&self, purpose: &str) -> PathBuf {
        paths()[purpose].split('/').fold(self.0.clone(), |path, part| path.join(part))
    }

    pub fn for_config_dir(directory: &Path) -> Option<Result<Self, String>> {
        if directory.file_name()? != "windows" || directory.parent()?.file_name()? != "_config" {
            return None;
        }
        Some(Self::new(directory.parent()?.parent()?))
    }

    pub fn thumbnail_cache(&self) -> PathBuf {
        let credential = self.path("credentials_windows").join("navidrome.json");
        let mode = if credential.is_file() { "navidrome" } else { "default_thumb_cache" };
        self.path(mode)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::{Config, load_config_at_path};

    #[test]
    fn windows_directory_choices_survive_reload_without_overriding_storage_authority() {
        let fixture = tempfile::tempdir().unwrap();
        let storage = Storage::new(fixture.path().join("v2_common")).unwrap();
        let mut config = Config::default();
        config.apply_storage(&storage);
        config.scan.sqlite_shared = true;
        config.windows_directories.artist_art = crate::portable::display_path(&fixture.path().join("art"));
        config.windows_directories.samples = crate::portable::display_path(&fixture.path().join("samples"));
        config.windows_directories.logs = crate::portable::display_path(&fixture.path().join("logs"));
        let file = storage.path("config_windows").join("config.toml");
        std::fs::create_dir_all(file.parent().unwrap()).unwrap();
        std::fs::write(&file, toml::to_string(&config).unwrap()).unwrap();

        let loaded = load_config_at_path(&file, fixture.path()).unwrap();
        assert_eq!(loaded.scan.shared_artist_art_dir, config.windows_directories.artist_art);
        assert_eq!(loaded.samples.sample_dir, config.windows_directories.samples);
        assert_eq!(loaded.scan.log_dir, config.windows_directories.logs);
        assert_eq!(Path::new(&loaded.scan.cache_dir), storage.path("sqlite"));
        assert_eq!(Path::new(&loaded.credentials.credential_dir), storage.path("credentials_windows"));
        assert!(loaded.scan.sqlite_shared);
        config.windows_directories.logs = "../unsafe".into();
        assert!(crate::config::parse_config(&toml::to_string(&config).unwrap()).is_err());
    }

    #[test]
    fn shared_artwork_filenames_follow_the_unicode_and_provider_contract() {
        assert_eq!(artist_art_name_key("Straße"), artist_art_name_key(" STRASSE "));
        assert_eq!(artist_art_name_key("Ｃafé"), artist_art_name_key("Cafe\u{301}"));
        let server = "https://navidrome.invalid/";
        let name = navidrome_artwork_filename(server, " cover-1 ", 192);
        assert_eq!(name, format!("navidrome-192-{}.png", sha256_hex(b"https://navidrome.invalid\ncover-1\n192")));
        assert_ne!(name, navidrome_artwork_filename(server, "cover-1", 1500));
    }

    #[test]
    fn active_registry_has_62_directories_and_excludes_legacy_thumbnail_sources() {
        let files = ["album_outbox", "comp_outbox", "queue_sqlite"];
        let directories: std::collections::BTreeSet<_> = paths().iter().flat_map(|(purpose, relative)| {
            Path::new(relative).ancestors().skip(usize::from(files.contains(&purpose.as_str())))
                .filter(|path| !path.as_os_str().is_empty())
        }).collect();
        assert_eq!(directories.len(), 62);
        let legacy: HashMap<String, String> = serde_json::from_str(include_str!(
            "../../WEBGui/webgui/storage-legacy-thumbnail-paths.json"
        )).unwrap();
        assert_eq!(legacy.len(), 8);
        assert!(legacy.iter().all(|(purpose, path)| {
            !paths().contains_key(purpose) && !directories.contains(Path::new(path))
        }));
    }

    #[test]
    fn windows_config_uses_derived_storage_without_touching_legacy_paths() {
        let fixture = tempfile::tempdir().unwrap();
        let storage = Storage::new(fixture.path().join("v2_common")).unwrap();
        let folder = storage.path("config_windows");
        std::fs::create_dir_all(&folder).unwrap();
        let config_path = folder.join("config.toml");
        let mut old = Config::default();
        old.scan.sqlite_shared = true;
        old.scan.temporary_cache_dir = fixture.path().join("_common/cache").display().to_string();
        std::fs::write(&config_path, toml::to_string(&old).unwrap()).unwrap();
        let loaded = load_config_at_path(&config_path, fixture.path()).unwrap();
        assert!(loaded.scan.sqlite_shared);
        assert_eq!(Path::new(&loaded.scan.cache_dir), storage.path("sqlite"));
        assert_eq!(Path::new(&loaded.scan.temporary_cache_dir), storage.path("tmp"));
        assert_eq!(Path::new(&loaded.credentials.credential_dir), storage.path("credentials_windows"));
        assert_eq!(storage.thumbnail_cache(), storage.path("default_thumb_cache"));
        let other_credential = storage.path("credentials_webgui").join("navidrome.json");
        std::fs::create_dir_all(other_credential.parent().unwrap()).unwrap();
        std::fs::write(other_credential, "{}").unwrap();
        assert_eq!(storage.thumbnail_cache(), storage.path("default_thumb_cache"));
        let credential = storage.path("credentials_windows").join("navidrome.json");
        std::fs::create_dir_all(credential.parent().unwrap()).unwrap();
        std::fs::write(credential, "{}").unwrap();
        assert_eq!(storage.thumbnail_cache(), storage.path("navidrome"));
        assert!(!storage.path("navidrome").exists());
        assert!(!fixture.path().join("_common").exists());
    }
}
