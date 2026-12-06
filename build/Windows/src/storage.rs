//! Installation storage paths. Catalog and queue internals retain their native owners.

use std::collections::HashMap;
use std::path::{Component, Path, PathBuf};
use std::sync::OnceLock;

pub const ROOT_ENV: &str = "SPLINED_STORAGE_ROOT";
static PATHS: OnceLock<HashMap<String, String>> = OnceLock::new();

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
        let paths = PATHS.get_or_init(|| {
            serde_json::from_str(include_str!("../../WEBGui/webgui/storage-paths.json"))
                .expect("valid checked-in storage paths")
        });
        paths[purpose].split('/').fold(self.0.clone(), |path, part| path.join(part))
    }

    pub fn for_config_dir(directory: &Path) -> Option<Result<Self, String>> {
        if directory.file_name()? != "windows" || directory.parent()?.file_name()? != "_config" {
            return None;
        }
        Some(Self::new(directory.parent()?.parent()?))
    }

    pub fn thumbnails(&self, kind: &str) -> PathBuf {
        let credential = self.path("credentials_windows").join("navidrome.json");
        let mode = if credential.is_file() { "navidrome" } else { "default" };
        self.path(&format!("{mode}_{kind}"))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::config::{Config, load_config_at_path};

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
        assert_eq!(storage.thumbnails("artist_portraits"), storage.path("default_artist_portraits"));
        let credential = storage.path("credentials_windows").join("navidrome.json");
        std::fs::create_dir_all(credential.parent().unwrap()).unwrap();
        std::fs::write(credential, "{}").unwrap();
        assert_eq!(storage.thumbnails("artist_portraits"), storage.path("navidrome_artist_portraits"));
        assert!(!storage.path("navidrome_artist_portraits").exists());
        assert!(!fixture.path().join("_common").exists());
    }
}
