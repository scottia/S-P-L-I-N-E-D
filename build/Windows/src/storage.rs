//! Installation storage paths. Catalog and queue internals retain their native owners.

use std::collections::HashMap;
use std::path::{Component, Path, PathBuf};
use sha2::{Digest, Sha256};

pub const ROOT_ENV: &str = "SPLINED_STORAGE_ROOT";

pub(crate) fn paths() -> &'static HashMap<String, String> {
    static PATHS: std::sync::OnceLock<HashMap<String, String>> = std::sync::OnceLock::new();
    PATHS.get_or_init(|| {
        let mut local = crate::review_storage::paths().clone();
        local.insert("queue_sqlite".into(), "_db/sqlite/embedding-queue-v4.sqlite".into());
        local
    })
}

// Resolve descendants too, so the queue, run logs and preview caches follow their parent.
pub(crate) fn resolve_path(root: &Path, dirs: &crate::config::WindowsDirectories, purpose: &str) -> PathBuf {
    let registry = paths();
    let relative = &registry[purpose];
    for (key, value) in [
        ("sqlite", &dirs.database),
        ("tmp", &dirs.temporary_cache),
        ("credentials_windows", &dirs.credentials),
        ("artist_art", &dirs.artist_art),
        ("sqlite_logs", &dirs.logs),
        ("samples", &dirs.samples),
    ] {
        if !value.trim().is_empty()
            && let Ok(rest) = Path::new(relative).strip_prefix(&registry[key])
        {
            return rest.components().fold(PathBuf::from(value.trim()), |path, part| path.join(part));
        }
    }
    Storage::default_path_at(root, purpose)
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
pub struct Storage(PathBuf, crate::config::WindowsDirectories);

impl Storage {
    pub fn new(root: impl Into<PathBuf>) -> Result<Self, String> {
        let root = root.into();
        if !root.is_absolute() || root.components().any(|item| item == Component::ParentDir) {
            return Err("SPLINED storage root must be an absolute directory without parent traversal.".into());
        }
        if root.exists() && !root.is_dir() {
            return Err(format!("SPLINED storage root is not a directory: {}", root.display()));
        }
        crate::review_storage::Storage::new(root.clone())?;
        // Check bootstrap paths before reading the Windows configuration. Other
        // folders may be on another drive, so only check their resolved paths.
        for purpose in ["config_windows", "backup_config_windows", "backup_sqlite", "diagnostics"] {
            crate::review_storage::checked(&Self::default_path_at(&root, purpose))?;
        }
        Ok(Self(root, Default::default()))
    }

    pub(crate) fn validate_paths(&self) -> Result<(), String> {
        for purpose in paths().keys() {
            crate::review_storage::checked(&self.path(purpose))?;
        }
        let database = self.path("sqlite");
        crate::review_storage::checked(&crate::media_database::database_path(&database))?;
        crate::review_storage::checked(&database.join("splined-v4.sqlite"))?;
        Ok(())
    }

    pub fn root(&self) -> &Path {
        &self.0
    }

    pub fn with_directories(mut self, directories: &crate::config::WindowsDirectories) -> Self {
        self.1 = directories.clone();
        self
    }

    pub fn default_path_at(root: &Path, purpose: &str) -> PathBuf {
        paths()[purpose].split('/').fold(root.to_owned(), |path, part| path.join(part))
    }

    pub fn path(&self, purpose: &str) -> PathBuf {
        resolve_path(self.root(), &self.1, purpose)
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
    fn common_root_keeps_windows_work_private_and_reuses_art() {
        let fixture = tempfile::tempdir().unwrap();
        let root = fixture.path().join("v4_common");
        let web = root.join("_config/webgui/workspace.toml");
        let art = root.join("_shared/art/artist_art/portrait.png");
        for path in [&web, &art] {
            std::fs::create_dir_all(path.parent().unwrap()).unwrap();
            std::fs::write(path, b"fixture").unwrap();
        }
        let storage = Storage::new(&root).unwrap();
        let mut config = Config::default();
        config.apply_storage(&storage);
        assert_eq!(storage.path("artist_art").join("portrait.png"), art);
        assert_eq!(storage.path("sqlite"), root.join("_db/sqlite"));
        assert_eq!(storage.path("tmp"), root.join("_cache/tmp/windows"));
        assert!(storage.path("artist_search").starts_with(storage.path("tmp")));
        assert_eq!(storage.path("config_windows"), root.join("_config/windows"));
        assert_eq!(storage.path("credentials_windows"), root.join("_credentials/windows"));
        assert!(!paths().contains_key("config_webgui"));
        assert!(!paths().contains_key("pgdata"));
        assert_eq!(std::fs::read(web).unwrap(), b"fixture");
        assert_eq!(std::fs::read(art).unwrap(), b"fixture");
    }

    #[test]
    fn windows_directory_choices_survive_reload_without_overriding_storage_authority() {
        let fixture = tempfile::tempdir().unwrap();
        let storage = Storage::new(fixture.path().join("v4_common")).unwrap();
        let mut config = Config::default();
        config.apply_storage(&storage);
        config.windows_directories.artist_art = crate::portable::display_path(&fixture.path().join("art"));
        config.windows_directories.samples = crate::portable::display_path(&fixture.path().join("samples"));
        config.windows_directories.logs = crate::portable::display_path(&fixture.path().join("logs"));
        let file = storage.path("config_windows").join("workspace.toml");
        std::fs::create_dir_all(file.parent().unwrap()).unwrap();
        std::fs::write(&file, toml::to_string(&config).unwrap()).unwrap();

        let loaded = load_config_at_path(&file, fixture.path()).unwrap();
        assert_eq!(loaded.scan.shared_artist_art_dir, config.windows_directories.artist_art);
        assert_eq!(loaded.samples.sample_dir, config.windows_directories.samples);
        assert_eq!(loaded.scan.log_dir, config.windows_directories.logs);
        assert_eq!(Path::new(&loaded.scan.cache_dir), storage.path("sqlite"));
        assert_eq!(Path::new(&loaded.credentials.credential_dir), storage.path("credentials_windows"));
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
    fn windows_config_uses_derived_storage_without_touching_legacy_paths() {
        let fixture = tempfile::tempdir().unwrap();
        let storage = Storage::new(fixture.path().join("v4_common")).unwrap();
        let folder = storage.path("config_windows");
        std::fs::create_dir_all(&folder).unwrap();
        let config_path = folder.join("workspace.toml");
        let mut old = Config::default();
        old.scan.temporary_cache_dir = fixture.path().join("_common/cache").display().to_string();
        std::fs::write(&config_path, toml::to_string(&old).unwrap()).unwrap();
        let loaded = load_config_at_path(&config_path, fixture.path()).unwrap();
        assert_eq!(Path::new(&loaded.scan.cache_dir), storage.path("sqlite"));
        assert_eq!(Path::new(&loaded.scan.temporary_cache_dir), storage.path("tmp"));
        assert_eq!(Path::new(&loaded.credentials.credential_dir), storage.path("credentials_windows"));
        assert_eq!(storage.thumbnail_cache(), storage.path("default_thumb_cache"));
        assert!(!paths().contains_key("credentials_webgui"));
        assert!(!paths().contains_key("pgdata"));
        assert!(Storage::new(fixture.path().join("v2_common")).is_err());
        let credential = storage.path("credentials_windows").join("navidrome.json");
        std::fs::create_dir_all(credential.parent().unwrap()).unwrap();
        std::fs::write(credential, "{}").unwrap();
        assert_eq!(storage.thumbnail_cache(), storage.path("navidrome"));
        assert!(!storage.path("navidrome").exists());
        assert!(!fixture.path().join("_common").exists());
    }
}
