//! Explicit native SQLite participation in Storage v2 filename maintenance.

use crate::config::load_config_at_path;
use crate::media_database::{database_path, with_storage_maintenance_database};
use crate::portable::installation_storage;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use crate::storage::sha256_hex;
use std::collections::BTreeMap;
use std::ffi::OsStr;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::OnceLock;

const VERSION: u32 = 2;
const CORRECTABLE: &[&str] = &[
    "artist_art", "navidrome", "default_thumb_cache", "active_thumbs", "inactive_thumbs",
    "artist_search", "embedded_previews", "comp_report", "samples", "unknown_banner", "unknown_portrait",
];

fn legacy_thumbnail_paths() -> &'static BTreeMap<String, String> {
    static PATHS: OnceLock<BTreeMap<String, String>> = OnceLock::new();
    PATHS.get_or_init(|| {
        serde_json::from_str(include_str!("../../WEBGui/webgui/storage-legacy-thumbnail-paths.json"))
            .expect("valid checked-in legacy thumbnail sources")
    })
}

fn source_directory(storage: &crate::storage::Storage, purpose: &str) -> PathBuf {
    match legacy_thumbnail_paths().get(purpose) {
        Some(relative) => storage.root().join(relative),
        None => storage.path(purpose),
    }
}

#[derive(Debug, PartialEq, Serialize, Deserialize)]
struct AlbumReference {
    key: String,
    path: String,
    name: Option<String>,
    names: String,
}

#[derive(Deserialize)]
struct ReferenceChange {
    old: AlbumReference,
    new: AlbumReference,
}

#[derive(Deserialize)]
struct Winner {
    sha256: String,
}

#[derive(Deserialize)]
struct Correction {
    purpose: String,
    subdirectories: Vec<String>,
    files: Vec<Source>,
    destination: String,
    winner: Winner,
}

#[derive(Deserialize)]
struct Source {
    purpose: String,
    subdirectories: Vec<String>,
    name: String,
}

#[derive(Deserialize)]
struct Plan {
    version: u32,
    windows_root: PathBuf,
    corrections: Vec<Correction>,
    sqlite_references: Vec<ReferenceChange>,
}

fn report(path: &Path, value: &Value) -> Result<(), String> {
    let body = serde_json::to_string_pretty(value).map_err(|error| error.to_string())?;
    crate::safe_write::replace_text_file(path, &body, "storage maintenance report", |candidate| {
        serde_json::from_str::<Value>(candidate).map(|_| ()).map_err(|error| error.to_string())
    })
}

fn storage_path_state(path: &Path) -> &'static str {
    match fs::symlink_metadata(path) {
        Ok(metadata) if is_alias(&metadata) => "aliased",
        Ok(_) => "present",
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => "absent",
        Err(_) => "unavailable",
    }
}

fn storage_layout(storage: &crate::storage::Storage) -> BTreeMap<String, &'static str> {
    let mut layout = BTreeMap::new();
    let paths = crate::storage::paths();
    for (purpose, relative) in paths {
        layout.insert(purpose.clone(), storage_path_state(&storage.path(purpose)));
        for parent in Path::new(relative).ancestors().skip(1)
            .filter(|path| !path.as_os_str().is_empty())
        {
            let name = parent.to_string_lossy();
            if !paths.values().any(|value| value == &name) {
                layout.entry(format!("directory:{name}"))
                    .or_insert_with(|| storage_path_state(&storage.root().join(parent)));
            }
        }
    }
    layout
}

fn safe_component(value: &str) -> bool {
    let name = Path::new(value);
    name.components().count() == 1
        && name.file_name() == Some(OsStr::new(value))
        && !value.ends_with(['.', ' '])
        && !value.contains(['\\', '/', ':', '*', '?', '"', '<', '>', '|'])
        && !value.chars().any(char::is_control)
}

fn checked_path(
    storage: &crate::storage::Storage, purpose: &str, parents: &[String], name: &str, source: bool,
) -> Result<PathBuf, String> {
    if !(CORRECTABLE.contains(&purpose) || source && legacy_thumbnail_paths().contains_key(purpose))
        || (!parents.is_empty() && (purpose != "samples" || parents.len() != 2))
        || !safe_component(name)
        || !parents.iter().all(|component| safe_component(component))
    {
        return Err("Invalid storage filename in the reviewed plan.".into());
    }
    let path = source_directory(storage, purpose).join(parents.iter().collect::<PathBuf>()).join(name);
    for ancestor in path.ancestors().take_while(|ancestor| *ancestor != storage.root()) {
        match fs::symlink_metadata(ancestor) {
            Ok(metadata) if is_alias(&metadata) => return Err("A reviewed storage path uses an alias.".into()),
            Ok(_) => {}
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => {}
            Err(error) => return Err(error.to_string()),
        }
    }
    Ok(path)
}

fn is_alias(metadata: &fs::Metadata) -> bool {
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        metadata.file_attributes() & 0x400 != 0 // FILE_ATTRIBUTE_REPARSE_POINT
    }
    #[cfg(not(windows))]
    metadata.file_type().is_symlink()
}

fn inspect_names(directory: &Path, nested: usize, names: &mut Vec<String>) -> Result<(), String> {
    match fs::symlink_metadata(directory) {
        Ok(metadata) if is_alias(&metadata) => return Err("A naming inventory directory uses an alias.".into()),
        Ok(_) => {}
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(()),
        Err(error) => return Err(error.to_string()),
    }
    for entry in fs::read_dir(directory).map_err(|error| error.to_string())? {
        let entry = entry.map_err(|error| error.to_string())?;
        let metadata = fs::symlink_metadata(entry.path()).map_err(|error| error.to_string())?;
        if is_alias(&metadata) {
            continue;
        }
        if nested != 0 && metadata.is_dir() {
            inspect_names(&entry.path(), nested - 1, names)?;
        } else if nested == 0 && metadata.is_file() {
            if let Ok(name) = entry.file_name().into_string() {
                names.push(name);
            }
        }
    }
    Ok(())
}

fn inventory() -> Result<Value, String> {
    let storage = installation_storage()?;
    let config = load_config_at_path(&storage.path("config_windows").join("config.toml"), storage.root())?;
    let database = database_path(&config.scan.cache_dir);
    let layout = storage_layout(&storage);
    let legacy_thumbnail_sources: BTreeMap<_, _> = legacy_thumbnail_paths().keys()
        .map(|purpose| (purpose, storage_path_state(&source_directory(&storage, purpose))))
        .collect();
    match fs::metadata(&database) {
        Ok(metadata) if metadata.is_file() => {}
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
            // A missing file under an accessible database directory is
            // evidence of absence. An offline or inaccessible root is not.
            fs::read_dir(database.parent().expect("catalog parent"))
                .map_err(|error| format!("Unable to inspect the SQLite directory: {error}"))?;
            return Ok(json!({"version": VERSION, "windows_root": storage.root(), "layout": layout,
            "legacy_thumbnail_sources": legacy_thumbnail_sources,
                "artists": [], "sqlite_references": [], "opaque_references": []}));
        }
        _ => return Err("The configured SQLite catalog is unavailable.".into()),
    }
    with_storage_maintenance_database(&config, false, |db| {
        let mut artist_rows = db.prepare("SELECT DISTINCT artist_name, COALESCE(musicbrainz_artistid,'') FROM artists")
            .map_err(|error| error.to_string())?;
        let names = artist_rows.query_map([], |row| { Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?)) })
            .map_err(|error| error.to_string())?
            .collect::<Result<Vec<_>, _>>().map_err(|error| error.to_string())?;
        let artists: Vec<Value> = names.into_iter().map(|(name, mbid)| {
            let name = name.trim();
            let lower = sha256_hex(name.to_lowercase().as_bytes());
            let fold = sha256_hex(crate::artist_unicode::casefold(name).as_bytes());
            json!({"name": name, "mbid": mbid, "keys": [
                crate::storage::artist_art_name_key(name),
                format!("name-{}", &lower[..32]), format!("name-{}", &fold[..32])
            ]})
        }).collect();
        let mut album_rows = db.prepare(
            "SELECT album_key, cover_path, cover_name, cover_names_json FROM albums
             WHERE instr('/' || lower(replace(cover_path, char(92), '/')), '/_shared/') > 0
                OR instr('/' || lower(replace(cover_path, char(92), '/')), '/_cache/') > 0",
        ).map_err(|error| error.to_string())?;
        let references = album_rows.query_map([], |row| Ok(AlbumReference {
            key: row.get(0)?, path: row.get(1)?, name: row.get(2)?, names: row.get(3)?,
        })).map_err(|error| error.to_string())?
            .collect::<Result<Vec<_>, _>>().map_err(|error| error.to_string())?;
        let mut cache_rows = db.prepare(
            "SELECT payload_json FROM cache_entries",
        ).map_err(|error| error.to_string())?;
        let opaque = cache_rows.query_map([], |row| row.get::<_, String>(0))
            .map_err(|error| error.to_string())?
            .collect::<Result<Vec<_>, _>>().map_err(|error| error.to_string())?;
        // Report filenames only. Cache payloads can contain private paths.
        let mut files = Vec::new();
        for purpose in CORRECTABLE.iter().copied().chain(legacy_thumbnail_paths().keys().map(String::as_str)) {
            inspect_names(&source_directory(&storage, purpose), if purpose == "samples" { 2 } else { 0 }, &mut files)?;
        }
        let opaque = opaque.join("\n").to_lowercase();
        files.sort();
        files.dedup();
        let protected: Vec<_> = files.iter().filter(|name| opaque.contains(&name.to_lowercase())).collect();
        Ok(json!({"version": VERSION, "windows_root": storage.root(), "layout": layout,
            "legacy_thumbnail_sources": legacy_thumbnail_sources, "artists": artists,
            "sqlite_references": references, "opaque_references": protected}))
    })
}

fn apply(plan_bytes: &[u8]) -> Result<Value, String> {
    apply_at_storage(plan_bytes, &installation_storage()?)
}

fn apply_at_storage(plan_bytes: &[u8], storage: &crate::storage::Storage) -> Result<Value, String> {
    let plan: Plan = serde_json::from_slice(plan_bytes).map_err(|error| error.to_string())?;
    if plan.version != VERSION || storage.root() != plan.windows_root {
        return Err("The reviewed plan does not match this Windows Storage Root.".into());
    }
    let mut renames = Vec::new();
    for correction in &plan.corrections {
        let path = checked_path(storage, &correction.purpose, &correction.subdirectories, &correction.destination, false)?;
        if !fs::symlink_metadata(&path).is_ok_and(|metadata| metadata.is_file()) {
            return Err("A canonical file has not been staged or is unsafe.".into());
        }
        let bytes = fs::read(&path).map_err(|error| error.to_string())?;
        if sha256_hex(&bytes) != correction.winner.sha256 {
            return Err("A canonical file does not match the approved winner.".into());
        }
        for original in &correction.files {
            let source = checked_path(storage, &original.purpose, &original.subdirectories, &original.name, true)?;
            renames.push((source, path.clone()));
        }
    }
    for change in &plan.sqlite_references {
        if change.old.key != change.new.key || !renames.iter().any(|(old, new)| {
            let normalized = |path: &Path| path.to_string_lossy().replace('\\', "/");
            normalized(old) == normalized(Path::new(&change.old.path))
                && normalized(new) == normalized(Path::new(&change.new.path))
        }) {
            return Err("An SQLite reference does not match the reviewed filenames.".into());
        }
    }
    if !plan.sqlite_references.is_empty() {
        let config = load_config_at_path(&storage.path("config_windows").join("config.toml"), storage.root())?;
        with_storage_maintenance_database(&config, true, |db| {
            fn read(db: &rusqlite::Connection, key: &str) -> Result<AlbumReference, String> {
                db.query_row("SELECT album_key, cover_path, cover_name, cover_names_json FROM albums WHERE album_key=?1",
                    [key], |row| Ok(AlbumReference {
                        key: row.get(0)?, path: row.get(1)?, name: row.get(2)?, names: row.get(3)?,
                    })).map_err(|error| error.to_string())
            }
            let tx = db.transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)
                .map_err(|error| error.to_string())?;
            for change in &plan.sqlite_references {
                let live = read(&tx, &change.old.key)?;
                if live == change.new {
                    continue;
                }
                if live != change.old {
                    return Err("A reviewed SQLite reference changed. No SQLite changes were committed.".into());
                }
                tx.execute(
                    "UPDATE albums SET cover_path=?1, cover_name=?2, cover_names_json=?3 WHERE album_key=?4",
                    rusqlite::params![change.new.path, change.new.name, change.new.names, change.new.key],
                ).map_err(|error| error.to_string())?;
            }
            tx.commit().map_err(|error| error.to_string())?;
            for change in &plan.sqlite_references {
                if read(db, &change.new.key)? != change.new {
                    return Err("SQLite reference readback failed. Keep the staged files for resumption.".into());
                }
            }
            Ok(())
        })?;
    }
    Ok(json!({"version": VERSION, "plan_sha256": sha256_hex(plan_bytes),
        "references_verified": plan.sqlite_references.len()}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn former_thumbnail_paths_can_only_be_maintenance_sources() {
        let fixture = tempfile::tempdir().unwrap();
        let storage = crate::storage::Storage::new(fixture.path()).unwrap();
        let layout = storage_layout(&storage);
        for (purpose, relative) in legacy_thumbnail_paths() {
            assert!(!layout.contains_key(purpose));
            let directory = storage.root().join(relative);
            let name = "thumbnail.png";
            assert_eq!(checked_path(&storage, purpose, &[], name, true).unwrap(), directory.join(name));
            assert!(checked_path(&storage, purpose, &[], name, false).is_err());
            assert!(!directory.exists());
        }
    }

    #[test]
    fn verifies_and_updates_only_reviewed_sqlite_references() {
        let fixture = tempfile::tempdir().unwrap();
        let storage = crate::storage::Storage::new(fixture.path()).unwrap();
        let config_dir = storage.path("config_windows");
        fs::create_dir_all(&config_dir).unwrap();
        let mut config = crate::config::Config::default();
        config.scan.sqlite_shared = true;
        config.scan.windows_client_lock = false;
        fs::write(config_dir.join("config.toml"), toml::to_string(&config).unwrap()).unwrap();
        let dir = storage.path("artist_art");
        fs::create_dir_all(&dir).unwrap();
        let name = "artist-name-0123456789abcdef0123456789abcdef.png";
        let target = dir.join(name);
        let legacy = dir.join("legacy.png");
        image::RgbaImage::new(8, 8).save(&target).unwrap();
        let pixels = fs::read(&target).unwrap();
        fs::create_dir_all(storage.path("sqlite")).unwrap();
        let path = database_path(storage.path("sqlite"));
        let db = rusqlite::Connection::open(&path).unwrap();
        db.execute_batch("CREATE TABLE albums(album_key TEXT PRIMARY KEY, cover_path TEXT, cover_name TEXT, cover_names_json TEXT, title TEXT);").unwrap();
        db.execute(
            "INSERT INTO albums VALUES('approved',?1,'legacy.png','[\"legacy.png\"]','preserve this title')",
            [legacy.to_str().unwrap()],
        ).unwrap();
        db.execute("INSERT INTO albums VALUES('other','/music/cover.png','cover.png','[]','preserve')", []).unwrap();
        let plan = json!({
            "version": VERSION, "windows_root": storage.root(),
            "corrections": [{"purpose": "artist_art", "destination": name, "subdirectories": [],
                             "winner": {"sha256": sha256_hex(&pixels)},
                             "files": [{"purpose": "artist_art", "subdirectories": [], "name": "legacy.png"}]}],
            "sqlite_references": [{
                "old": {"key": "approved", "path": legacy, "name": "legacy.png", "names": "[\"legacy.png\"]"},
                "new": {"key": "approved", "path": target, "name": name, "names": serde_json::to_string(&[name]).unwrap()},
            }],
        });
        let approved = serde_json::to_vec(&plan).unwrap();
        let receipt = apply_at_storage(&approved, &storage).unwrap();
        assert_eq!(receipt["plan_sha256"], sha256_hex(&approved));
        assert_eq!(receipt["references_verified"], 1);
        assert_eq!(apply_at_storage(&approved, &storage).unwrap(), receipt);
        let approved_row: (String, String) = db.query_row(
            "SELECT cover_path,title FROM albums WHERE album_key='approved'", [], |row| Ok((row.get(0)?, row.get(1)?)),
        ).unwrap();
        assert_eq!(approved_row, (target.to_string_lossy().to_string(), "preserve this title".into()));
        let other: String = db.query_row("SELECT cover_path FROM albums WHERE album_key='other'", [], |row| row.get(0)).unwrap();
        assert_eq!(other, "/music/cover.png");
        fs::write(&target, b"invalid artwork").unwrap();
        assert!(apply_at_storage(&approved, &storage).is_err());
    }
}

pub fn command() -> Option<Result<(), String>> {
    let arguments: Vec<_> = std::env::args_os().skip(1).collect();
    let (result, output) = match arguments.as_slice() {
        [flag, output] if flag == "--storage-name-report" => (inventory(), output),
        [flag, plan, output, stopped] if flag == "--storage-name-apply" && stopped == "--writers-stopped" => (
            fs::read(plan).map_err(|error| error.to_string()).and_then(|bytes| apply(&bytes)),
            output,
        ),
        [flag, ..] if flag == "--storage-name-report" || flag == "--storage-name-apply" =>
            return Some(Err("Use --storage-name-report REPORT or --storage-name-apply PLAN RECEIPT --writers-stopped.".into())),
        _ => return None,
    };
    Some(match result {
        Ok(value) => report(Path::new(output), &value),
        Err(error) => {
            report(Path::new(output), &json!({"error": error})).and(Err(error))
        }
    })
}
