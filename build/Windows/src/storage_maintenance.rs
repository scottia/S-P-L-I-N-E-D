//! Explicit native SQLite participation in shared artwork filename maintenance.

use crate::config::load_config_at_path;
use crate::media_database::{database_path, with_storage_maintenance_database};
use crate::portable::installation_storage;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use crate::storage::sha256_hex;
use std::ffi::OsStr;
use std::fs;
use std::path::{Path, PathBuf};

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
    destination: String,
    winner: Winner,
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

fn inventory() -> Result<Value, String> {
    let storage = installation_storage()?;
    let config = load_config_at_path(&storage.path("config_windows").join("config.toml"), storage.root())?;
    let database = database_path(&config.scan.cache_dir);
    match fs::metadata(&database) {
        Ok(metadata) if metadata.is_file() => {}
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
            // A missing file under an accessible database directory is
            // evidence of absence. An offline or inaccessible root is not.
            fs::read_dir(database.parent().expect("catalog parent"))
                .map_err(|error| format!("Unable to inspect the SQLite directory: {error}"))?;
            return Ok(json!({"version": 1, "windows_root": storage.root(),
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
             WHERE instr(lower(replace(cover_path, char(92), '/')), '/_shared/art/artist_art/') > 0",
        ).map_err(|error| error.to_string())?;
        let references = album_rows.query_map([], |row| Ok(AlbumReference {
            key: row.get(0)?, path: row.get(1)?, name: row.get(2)?, names: row.get(3)?,
        })).map_err(|error| error.to_string())?
            .collect::<Result<Vec<_>, _>>().map_err(|error| error.to_string())?;
        let mut cache_rows = db.prepare(
            "SELECT payload_json FROM cache_entries WHERE instr(lower(payload_json), 'artist_art') > 0",
        ).map_err(|error| error.to_string())?;
        let opaque = cache_rows.query_map([], |row| row.get::<_, String>(0))
            .map_err(|error| error.to_string())?
            .collect::<Result<Vec<_>, _>>().map_err(|error| error.to_string())?;
        // Report filenames only. Cache payloads can contain private paths.
        let files = fs::read_dir(storage.path("artist_art")).map(|entries| {
            entries.filter_map(Result::ok).filter_map(|entry| entry.file_name().into_string().ok())
                .collect::<Vec<_>>()
        }).unwrap_or_default();
        let protected: Vec<_> = files.iter().filter(|name| {
            opaque.iter().any(|payload| payload.to_lowercase().contains(&name.to_lowercase()))
        }).collect();
        Ok(json!({"version": 1, "windows_root": storage.root(), "artists": artists,
            "sqlite_references": references, "opaque_references": protected}))
    })
}

fn apply(plan_bytes: &[u8]) -> Result<Value, String> {
    apply_at_storage(plan_bytes, &installation_storage()?)
}

fn apply_at_storage(plan_bytes: &[u8], storage: &crate::storage::Storage) -> Result<Value, String> {
    let plan: Plan = serde_json::from_slice(plan_bytes).map_err(|error| error.to_string())?;
    if plan.version != 1 || storage.root() != plan.windows_root {
        return Err("The reviewed plan does not match this Windows Storage Root.".into());
    }
    let directory = storage.path("artist_art");
    for correction in &plan.corrections {
        let name = Path::new(&correction.destination);
        if name.components().count() != 1 || name.file_name() != Some(OsStr::new(&correction.destination)) {
            return Err("Invalid shared artwork filename in the plan.".into());
        }
        let path = directory.join(name);
        if !fs::symlink_metadata(&path).is_ok_and(|metadata| metadata.is_file()) {
            return Err("A canonical file has not been staged or is unsafe.".into());
        }
        let bytes = fs::read(path).map_err(|error| error.to_string())?;
        if sha256_hex(&bytes) != correction.winner.sha256 {
            return Err("A canonical file does not match the approved winner.".into());
        }
    }
    for change in &plan.sqlite_references {
        let old = Path::new(&change.old.path);
        let new = Path::new(&change.new.path);
        if change.old.key != change.new.key
            || old.parent() != Some(directory.as_path())
            || new.parent() != Some(directory.as_path())
            || !plan.corrections.iter().any(|item| new.file_name() == Some(OsStr::new(&item.destination)))
        {
            return Err("An SQLite reference in the reviewed plan is outside the approved artwork directory.".into());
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
    Ok(json!({"version": 1, "plan_sha256": sha256_hex(plan_bytes),
        "references_verified": plan.sqlite_references.len()}))
}

#[cfg(test)]
mod tests {
    use super::*;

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
            "version": 1, "windows_root": storage.root(),
            "corrections": [{"destination": name, "winner": {"sha256": sha256_hex(&pixels)}}],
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
