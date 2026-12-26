//! Paths for this Windows installation.

use sha2::{Digest, Sha256};
use std::collections::HashMap;
use std::path::{Component, Path, PathBuf};
use std::sync::OnceLock;

pub const ROOT_ENV: &str = "SPLINED_STORAGE_ROOT";
static PATHS: OnceLock<HashMap<String, String>> = OnceLock::new();

pub(crate) fn paths() -> &'static HashMap<String, String> {
    PATHS.get_or_init(|| {
        serde_json::from_str::<HashMap<String, String>>(include_str!(
            "../../WEBGui/webgui/storage-paths.json"
        ))
        .expect("valid checked-in storage paths")
        .into_iter()
        .filter(|(k, _)| {
            k != "queue_sqlite" && !k.contains("postgres") && !k.ends_with("_webgui") && k != "pgdata" && k != "web_images"
        })
        // Artwork stays at the common path. Scratch work belongs to this client.
        .map(|(key, mut rel)| {
            if rel == "_cache/tmp" || rel.starts_with("_cache/tmp/") {
                rel = rel.replacen("_cache/tmp", "_cache/tmp/windows", 1);
            } else if key == "comp_work" || key == "comp_report" {
                rel.push_str("/windows");
            }
            (key, rel)
        })
        .collect()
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

pub fn navidrome_artwork_digest(server: &str, cover_id: &str, size: u32) -> String {
    let identity = format!(
        "{}\n{}\n{size}",
        server.trim().trim_end_matches('/'),
        cover_id.trim()
    );
    sha256_hex(identity.as_bytes())
}

pub fn navidrome_artwork_filename(server: &str, cover_id: &str, size: u32) -> String {
    format!(
        "navidrome-{size}-{}.png",
        navidrome_artwork_digest(server, cover_id, size)
    )
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Storage(PathBuf, crate::config::WindowsDirectories);

impl Storage {
    pub fn new(root: impl Into<PathBuf>) -> Result<Self, String> {
        let root = root.into();
        if !root.is_absolute() || root.components().any(|item| item == Component::ParentDir) {
            return Err(
                "SPLINED storage root must be an absolute directory without parent traversal."
                    .into(),
            );
        }
        if root.exists() && !root.is_dir() {
            return Err(format!(
                "SPLINED storage root is not a directory: {}",
                root.display()
            ));
        }
        if root.file_name() != Some("v4_common".as_ref())
            || root
                .components()
                .any(|c| c.as_os_str().eq_ignore_ascii_case("v2_common"))
        {
            return Err("Choose a dedicated v4_common directory".into());
        }
        checked(&root)?;
        Ok(Self(root, Default::default()))
    }

    pub fn root(&self) -> &Path {
        &self.0
    }

    pub fn with_workspace(mut self) -> Result<Self, String> {
        let file = checked(&self.path("config_windows")?.join("workspace.toml"))?;
        if file.try_exists().map_err(|error| error.to_string())? {
            let config = crate::config::load_config_at_path(&file, &crate::portable::state_root()?)?;
            self.1 = config.windows_directories;
        }
        Ok(self)
    }

    pub fn setup(&self) -> Result<(), String> {
        for key in paths().keys() {
            std::fs::create_dir_all(self.path(key)?).map_err(|e| e.to_string())?;
        }
        Ok(())
    }

    pub fn path(&self, purpose: &str) -> Result<PathBuf, String> {
        if !paths().contains_key(purpose) {
            return Err("Unknown Windows storage path".into());
        }
        checked(&crate::storage::resolve_path(self.root(), &self.1, purpose))
    }

    pub fn config_file(&self) -> Result<PathBuf, String> {
        checked(&self.path("config_windows")?.join("config.toml"))
    }

    pub fn thumbnail_cache(&self) -> Result<PathBuf, String> {
        let c = checked(&self.path("credentials_windows")?.join("navidrome.json"))?;
        self.path(if c.is_file() {
            "navidrome"
        } else {
            "default_thumb_cache"
        })
    }
}

pub fn checked(p: &Path) -> Result<PathBuf, String> {
    for part in p.ancestors() {
        if part.as_os_str().is_empty() {
            continue;
        }
        let m = match part.symlink_metadata() {
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => continue,
            Err(e) => return Err(e.to_string()),
            Ok(m) => m,
        };
        #[cfg(windows)]
        let link = {
            use std::os::windows::fs::MetadataExt;
            m.file_attributes() & 0x400 != 0
        };
        #[cfg(not(windows))]
        let link = m.is_symlink();
        if link {
            return Err(format!("Redirected path: {}", part.display()));
        }
    }
    Ok(p.to_owned())
}
