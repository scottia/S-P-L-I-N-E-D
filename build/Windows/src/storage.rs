//! Installation-owned storage. The layout is shared with the WebGUI resolver.

use std::collections::HashMap;
use std::path::{Component, Path, PathBuf};
use std::sync::LazyLock;

static PATHS: LazyLock<HashMap<String, String>> = LazyLock::new(|| {
    serde_json::from_str(include_str!("../../../schema/storage-layout.json"))
        .expect("checked-in SPLINED storage layout")
});

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Storage(PathBuf);

impl Storage {
    pub fn new(root: &Path) -> Result<Self, String> {
        if !root.is_absolute()
            || root.file_name().is_none()
            || root.components().any(|part| part == Component::ParentDir)
        {
            return Err("SPLINED storage root must be an absolute installation directory.".into());
        }
        Ok(Self(root.to_path_buf()))
    }

    pub fn root(&self) -> &Path {
        &self.0
    }

    pub fn path(&self, purpose: &str) -> PathBuf {
        self.0.join(&PATHS[purpose])
    }

    pub fn checked_path(&self, purpose: &str) -> Result<PathBuf, String> {
        let path = self.path(purpose);
        for component in path
            .ancestors()
            .take_while(|ancestor| *ancestor != self.root())
        {
            match component.symlink_metadata() {
                Ok(metadata) if is_reparse_point(&metadata) => {
                    return Err(format!(
                        "Storage path crosses a reparse point: {}",
                        component.display()
                    ));
                }
                Ok(_) => {}
                Err(error) if error.kind() == std::io::ErrorKind::NotFound => {}
                Err(error) => return Err(format!("Unable to inspect storage path: {error}")),
            }
        }
        Ok(path)
    }

    pub fn apply(&self, config: &mut crate::config::Config) {
        let path = |purpose| self.path(purpose).to_string_lossy().into_owned();
        config.storage_root = self.root().to_string_lossy().into_owned();
        config.configuration_path = path("windows_config");
        config.scan.cache_dir = path("sqlite");
        config.scan.temporary_cache_dir = path("temporary");
        config.scan.shared_artist_art_dir = path("artist_art");
        config.scan.log_dir = path("sqlite_logs");
        config.credentials.credential_dir = path("windows_credentials");
        config.samples.sample_dir = path("samples");
    }
}

fn is_reparse_point(metadata: &std::fs::Metadata) -> bool {
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        metadata.file_attributes() & 0x400 != 0
    }
    #[cfg(not(windows))]
    {
        metadata.file_type().is_symlink()
    }
}
