//! Durable work list for album-wide embedded thumbnails.
//! The library SQLite database is deliberately not used for long-running jobs.

use rusqlite::{Connection, OptionalExtension, params};
use std::collections::{HashMap, HashSet};
use std::fs;
use std::path::{Path, PathBuf};
use std::time::Duration;

#[derive(Clone, Debug)]
pub struct EmbedJob {
    pub id: i64,
    pub album_path: PathBuf,
    pub album_key: String,
    pub release_mbid: String,
    /// Empty for automatic and pre-Apply IDs jobs.
    pub applied_inventory: String,
    pub label: String,
    pub thumbnail: Vec<u8>,
    pub side: u32,
    pub cover_width: u32,
    pub cover_height: u32,
    pub total: usize,
    pub completed: usize,
    pub state: String,
    pub detail: String,
}

pub fn local_queue_path(config: &crate::config::Config) -> Result<PathBuf, String> {
    let storage = config.storage().ok_or("The Windows storage root is unavailable.")?;
    crate::review_storage::checked(&storage.path("queue_sqlite"))
}

pub fn lock_worker(path: &Path) -> Result<fs::File, String> {
    let parent = path.parent().ok_or("The embed queue path has no parent directory.")?;
    fs::create_dir_all(parent).map_err(|error| format!("Unable to create embed queue directory: {error}"))?;
    let lock = fs::OpenOptions::new().read(true).write(true).create(true).truncate(false)
        .open(path.with_extension("sqlite.worker-lock"))
        .map_err(|error| format!("Unable to open the Embedding Queue worker lock: {error}"))?;
    lock.try_lock().map_err(|error| format!("Cannot obtain exclusive Embedding Queue worker access: {error}"))?;
    Ok(lock)
}

#[cfg(test)]
#[test]
fn verifies_journal_durability_and_worker_exclusion() {
    let parent = std::env::var_os("SPLINED_QUEUE_TEST_PARENT").map(PathBuf::from);
    let temp = match parent {
        Some(parent) => tempfile::Builder::new().prefix("splined-pr448-queue-").tempdir_in(parent),
        None => tempfile::tempdir(),
    }.unwrap();
    let database = crate::storage::Storage::new(temp.path().join("v4_common")).unwrap().path("queue_sqlite");
    let worker = lock_worker(&database).unwrap();
    assert!(lock_worker(&database).is_err());
    let origin = open(&database).unwrap();
    let contender = open(&database).unwrap();
    let mode: String = contender.pragma_query_value(None, "journal_mode", |row| row.get(0)).unwrap();
    let expected = if crate::safe_write::is_remote_path(&database) { "delete" } else { "wal" };
    assert_eq!(mode, expected);
    if expected == "delete" {
        let synchronous: u8 = contender.pragma_query_value(None, "synchronous", |row| row.get(0)).unwrap();
        assert_eq!(synchronous, 2);
    }
    let album = temp.path().join("Album");
    let id = enqueue(&database, &album, "Fixture", b"artwork", 1200, (1200, 1200), 2, ("", "", "")).unwrap();
    start_staged(&database).unwrap();
    assert_eq!(claim_next(&database).unwrap().unwrap().id, id);
    assert!(claim_next(&database).unwrap().is_none());
    drop((origin, contender, worker));
    let _worker = lock_worker(&database).unwrap();
    recover_interrupted(&database).unwrap();
    let recovered = list(&database).unwrap();
    assert_eq!((recovered[0].state.as_str(), recovered[0].thumbnail.as_slice()),
               ("paused", &b"artwork"[..]));
}

fn open(path: &Path) -> Result<Connection, String> {
    let parent = path
        .parent()
        .ok_or("The embed queue path has no parent directory.")?;
    fs::create_dir_all(parent)
        .map_err(|error| format!("Unable to create local embed queue directory: {error}"))?;
    let mut connection = Connection::open(path)
        .map_err(|error| format!("Unable to open local embed queue: {error}"))?;
    connection
        .busy_timeout(Duration::from_secs(5))
        .map_err(|error| format!("Unable to configure embed queue timeout: {error}"))?;
    let expected = if crate::safe_write::is_remote_path(path) { "delete" } else { "wal" };
    let effective: String = connection.query_row(
        &format!("PRAGMA journal_mode={expected}"), [], |row| row.get(0),
    ).map_err(|error| format!("Unable to select the Embedding Queue journal mode: {error}"))?;
    if !effective.eq_ignore_ascii_case(expected) {
        return Err(format!("Embedding Queue requires {expected} journal mode at this location, but SQLite returned {effective}."));
    }
    if expected == "delete" {
        connection.pragma_update(None, "synchronous", "FULL")
            .map_err(|error| format!("Unable to configure Embedding Queue write durability: {error}"))?;
    }
    connection
        .execute_batch(
            "CREATE TABLE IF NOT EXISTS embed_jobs (
                 id INTEGER PRIMARY KEY,
                 album_path TEXT NOT NULL,
                 album_key TEXT NOT NULL DEFAULT '',
                 release_mbid TEXT NOT NULL DEFAULT '',
                 applied_inventory TEXT NOT NULL DEFAULT '',
                 label TEXT NOT NULL,
                 thumbnail BLOB NOT NULL,
                 side INTEGER NOT NULL,
                 cover_width INTEGER NOT NULL DEFAULT 0,
                 cover_height INTEGER NOT NULL DEFAULT 0,
                 total INTEGER NOT NULL,
                 completed INTEGER NOT NULL DEFAULT 0,
                 state TEXT NOT NULL DEFAULT 'staged',
                 detail TEXT NOT NULL DEFAULT '',
                 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
             );
             CREATE INDEX IF NOT EXISTS embed_jobs_state_id ON embed_jobs(state, id);
             CREATE UNIQUE INDEX IF NOT EXISTS embed_jobs_one_active_album_v2
             ON embed_jobs(album_path) WHERE state IN ('staged','queued','running','paused');",
        )
        .map_err(|error| format!("Unable to initialize local embed queue: {error}"))?;
    let migrations = [
        ("cover_width", "INTEGER NOT NULL DEFAULT 0"),
        ("cover_height", "INTEGER NOT NULL DEFAULT 0"),
        ("album_key", "TEXT NOT NULL DEFAULT ''"),
        ("release_mbid", "TEXT NOT NULL DEFAULT ''"),
        ("applied_inventory", "TEXT NOT NULL DEFAULT ''"),
    ];
    let columns = queue_columns(&connection)?;
    if migrations.iter().any(|(column, _)| !columns.iter().any(|existing| existing == column)) {
        let schema = connection
            .transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)
            .map_err(|error| format!("Unable to lock the Embedding Queue schema: {error}"))?;
        let columns = queue_columns(&schema)?;
        for (column, definition) in migrations {
            if !columns.iter().any(|existing| existing == column) {
                schema.execute(&format!("ALTER TABLE embed_jobs ADD COLUMN {column} {definition}"), [])
                    .map_err(|error| format!("Unable to update local embed queue: {error}"))?;
            }
        }
        schema.commit()
            .map_err(|error| format!("Unable to commit the Embedding Queue schema: {error}"))?;
    }
    Ok(connection)
}

fn queue_columns(connection: &Connection) -> Result<Vec<String>, String> {
    connection
        .prepare("PRAGMA table_info(embed_jobs)")
        .and_then(|mut query| {
            query
                .query_map([], |row| row.get::<_, String>(1))?
                .collect::<rusqlite::Result<_>>()
        })
        .map_err(|error| format!("Unable to inspect local embed queue: {error}"))
}

pub fn recover_interrupted(path: &Path) -> Result<(), String> {
    open(path)?
        .execute(
            "UPDATE embed_jobs SET state='paused', detail='Interrupted; resume to retry album.' WHERE state='running'",
            [],
        )
        .map_err(|error| format!("Unable to recover interrupted embed jobs: {error}"))?;
    Ok(())
}

pub fn enqueue(
    path: &Path,
    album_path: &Path,
    label: &str,
    thumbnail: &[u8],
    side: u32,
    cover_dimensions: (u32, u32),
    total: usize,
    identity: (&str, &str, &str),
) -> Result<i64, String> {
    if total == 0 || thumbnail.is_empty() || !(300..=4000).contains(&side) {
        return Err(
            "A queue job needs audio tracks and a prepared thumbnail at the preferred size.".into(),
        );
    }
    let (cover_width, cover_height) = cover_dimensions;
    let album_text = album_path.to_string_lossy();
    let connection = open(path)?;
    let existing: Option<i64> = connection
        .query_row(
            "SELECT id FROM embed_jobs WHERE album_path=?1 AND state IN ('staged','queued','running','paused') ORDER BY id LIMIT 1",
            [album_text.as_ref()],
            |row| row.get(0),
        )
        .optional()
        .map_err(|error| format!("Unable to check queued album: {error}"))?;
    if let Some(id) = existing {
        return Err(format!(
            "This album is already in the embed queue (job {id}). Remove or finish that job before queueing another cover."
        ));
    }
    connection
        .execute(
            "INSERT INTO embed_jobs(album_path,label,thumbnail,side,cover_width,cover_height,total,state,album_key,release_mbid,applied_inventory) VALUES (?1,?2,?3,?4,?5,?6,?7,'staged',?8,?9,?10)",
            params![album_text.as_ref(), label, thumbnail, side, cover_width, cover_height, total as i64, identity.0, identity.1, identity.2],
        )
        .map_err(|error| format!("Unable to queue album embedding: {error}"))?;
    Ok(connection.last_insert_rowid())
}

pub fn bind_legacy_identity(path: &Path, id: i64, album_key: &str, release_mbid: &str) -> Result<(), String> {
    let changed = open(path)?.execute(
        "UPDATE embed_jobs SET album_key=?2,release_mbid=?3 WHERE id=?1 AND state='running' AND album_key='' AND release_mbid=''",
        params![id, album_key, release_mbid],
    ).map_err(|error| format!("Unable to bind the verified Album to its existing queue job: {error}"))?;
    if changed != 1 {
        return Err("The queued Album identity changed during verification.".into());
    }
    Ok(())
}

pub fn replace_staged_thumbnail(
    path: &Path,
    id: i64,
    thumbnail: &[u8],
    side: u32,
) -> Result<(), String> {
    if thumbnail.is_empty() || !(300..=4000).contains(&side) {
        return Err("A staged embed job needs a prepared thumbnail at the preferred size.".into());
    }
    let changed = open(path)?
        .execute(
            "UPDATE embed_jobs SET thumbnail=?2,side=?3 WHERE id=?1 AND state='staged'",
            params![id, thumbnail, side],
        )
        .map_err(|error| format!("Unable to bind the verified cover to its embed job: {error}"))?;
    if changed != 1 {
        return Err(
            "The Album embed job was no longer staged while its cover was verified.".into(),
        );
    }
    Ok(())
}

fn map_job(row: &rusqlite::Row<'_>) -> rusqlite::Result<EmbedJob> {
    Ok(EmbedJob {
        id: row.get(0)?,
        album_path: PathBuf::from(row.get::<_, String>(1)?),
        label: row.get(2)?,
        thumbnail: row.get(3)?,
        side: row.get::<_, i64>(4)? as u32,
        cover_width: row.get::<_, i64>(5)? as u32,
        cover_height: row.get::<_, i64>(6)? as u32,
        total: row.get::<_, i64>(7)? as usize,
        completed: row.get::<_, i64>(8)? as usize,
        state: row.get(9)?,
        detail: row.get(10)?,
        album_key: row.get(11)?,
        release_mbid: row.get(12)?,
        applied_inventory: row.get(13)?,
    })
}

pub fn list(path: &Path) -> Result<Vec<EmbedJob>, String> {
    let connection = open(path)?;
    let mut statement = connection
        .prepare("SELECT id,album_path,label,thumbnail,side,cover_width,cover_height,total,completed,state,detail,album_key,release_mbid,applied_inventory FROM embed_jobs ORDER BY id DESC LIMIT 100")
        .map_err(|error| format!("Unable to list embed jobs: {error}"))?;
    statement
        .query_map([], map_job)
        .map_err(|error| format!("Unable to read embed jobs: {error}"))?
        .collect::<Result<Vec<_>, _>>()
        .map_err(|error| format!("Unable to decode embed jobs: {error}"))
}

pub fn active_album_states(path: &Path) -> Result<HashMap<String, String>, String> {
    let connection = open(path)?;
    let mut statement = connection
        .prepare("SELECT album_path,state FROM embed_jobs WHERE state IN ('staged','queued','running','paused')")
        .map_err(|error| format!("Unable to inspect active embed albums: {error}"))?;
    statement
        .query_map([], |row| {
            Ok((
                row.get::<_, String>(0)?.to_lowercase(),
                row.get::<_, String>(1)?,
            ))
        })
        .map_err(|error| format!("Unable to read active embed albums: {error}"))?
        .collect::<Result<HashMap<_, _>, _>>()
        .map_err(|error| format!("Unable to decode active embed albums: {error}"))
}

pub fn active_album_paths(path: &Path) -> Result<HashSet<String>, String> {
    Ok(active_album_states(path)?.into_keys().collect())
}

pub fn start_staged(path: &Path) -> Result<usize, String> {
    let count = open(path)?
        .execute(
            "UPDATE embed_jobs SET state='queued' WHERE state='staged'",
            [],
        )
        .map_err(|error| format!("Unable to start staged embed albums: {error}"))?;
    Ok(count)
}

pub fn claim_next(path: &Path) -> Result<Option<EmbedJob>, String> {
    let mut connection = open(path)?;
    let transaction = connection
        .transaction()
        .map_err(|error| format!("Unable to start embed job claim: {error}"))?;
    let id: Option<i64> = transaction
        .query_row(
            "SELECT id FROM embed_jobs WHERE state='queued' ORDER BY id LIMIT 1",
            [],
            |row| row.get(0),
        )
        .optional()
        .map_err(|error| format!("Unable to find queued album: {error}"))?;
    let Some(id) = id else { return Ok(None) };
    transaction
        .execute(
            "UPDATE embed_jobs SET state='running', detail='' WHERE id=?1 AND state='queued'",
            [id],
        )
        .map_err(|error| format!("Unable to claim queued album: {error}"))?;
    let job = transaction
        .query_row(
            "SELECT id,album_path,label,thumbnail,side,cover_width,cover_height,total,completed,state,detail,album_key,release_mbid,applied_inventory FROM embed_jobs WHERE id=?1",
            [id],
            map_job,
        )
        .map_err(|error| format!("Unable to read claimed album: {error}"))?;
    transaction
        .commit()
        .map_err(|error| format!("Unable to commit embed job claim: {error}"))?;
    Ok(Some(job))
}

pub fn progress(path: &Path, id: i64, completed: usize, total: usize) -> Result<(), String> {
    open(path)?
        .execute(
            "UPDATE embed_jobs SET completed=?2,total=?3 WHERE id=?1 AND state='running'",
            params![id, completed as i64, total as i64],
        )
        .map_err(|error| format!("Unable to save embed progress: {error}"))?;
    Ok(())
}

pub fn finish(path: &Path, id: i64, error: Option<&str>) -> Result<(), String> {
    let (state, detail) = match error {
        Some(error) => ("failed", error),
        None => ("done", "All album track thumbnails replaced."),
    };
    open(path)?
        .execute(
            "UPDATE embed_jobs SET state=?2,detail=?3 WHERE id=?1 AND state='running'",
            params![id, state, detail],
        )
        .map_err(|error| format!("Unable to save embed result: {error}"))?;
    Ok(())
}

pub fn pause_running(path: &Path, id: i64, completed: usize, total: usize) -> Result<(), String> {
    open(path)?
        .execute(
            "UPDATE embed_jobs SET state='paused',completed=?2,total=?3,detail='Paused after the current track; resume to continue.' WHERE id=?1 AND state='running'",
            params![id, completed as i64, total as i64],
        )
        .map_err(|error| format!("Unable to pause embed album: {error}"))?;
    Ok(())
}

pub fn retry(path: &Path, id: i64) -> Result<(), String> {
    open(path)?
        .execute(
            "UPDATE embed_jobs SET state='queued',completed=CASE WHEN state='failed' THEN 0 ELSE completed END,detail='' WHERE id=?1 AND state IN ('failed','paused')",
            [id],
        )
        .map_err(|error| format!("Unable to resume embed job: {error}"))?;
    Ok(())
}

pub fn resume_paused(path: &Path) -> Result<usize, String> {
    open(path)?
        .execute(
            "UPDATE embed_jobs SET state='queued',detail='' WHERE state='paused'",
            [],
        )
        .map_err(|error| format!("Unable to resume paused embed albums: {error}"))
}

pub fn remove(path: &Path, id: i64) -> Result<(), String> {
    open(path)?
        .execute(
            "DELETE FROM embed_jobs WHERE id=?1 AND state!='running'",
            [id],
        )
        .map_err(|error| format!("Unable to remove embed job: {error}"))?;
    Ok(())
}

/// Clear only successfully embedded albums. Staged, active, paused, and
/// failed jobs remain available for the operator to review or retry.
pub fn remove_completed(path: &Path) -> Result<usize, String> {
    open(path)?
        .execute("DELETE FROM embed_jobs WHERE state='done'", [])
        .map_err(|error| format!("Unable to remove completed embed jobs: {error}"))
}

pub fn remove_all(path: &Path) -> Result<usize, String> {
    let connection = open(path)?;
    let running: i64 = connection
        .query_row(
            "SELECT COUNT(*) FROM embed_jobs WHERE state='running'",
            [],
            |row| row.get(0),
        )
        .map_err(|error| format!("Unable to inspect running embed albums: {error}"))?;
    if running > 0 {
        return Err(
            "Pause All Albums and wait for the current track before removing the queue.".into(),
        );
    }
    connection
        .execute("DELETE FROM embed_jobs", [])
        .map_err(|error| format!("Unable to remove all embed albums: {error}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn queue_is_durable_and_claims_one_album_at_a_time() {
        let temp = tempfile::tempdir().unwrap();
        let database = temp.path().join("queue.sqlite");
        let album = temp.path().join("Album");
        let first = enqueue(
            &database,
            &album,
            "Artist — Album",
            b"thumbnail",
            1200,
            (1600, 1600),
            2,
            ("album-key", "release-id", ""),
        )
        .unwrap();
        assert!(
            enqueue(
                &database,
                &album,
                "duplicate",
                b"other",
                1200,
                (1200, 1200),
                2,
                ("album-key", "release-id", ""),
            )
            .unwrap_err()
            .contains("already in the embed queue")
        );
        assert_eq!(list(&database).unwrap().len(), 1);
        let job = list(&database).unwrap().remove(0);
        assert_eq!(job.state, "staged");
        assert_eq!((job.album_key.as_str(), job.release_mbid.as_str()), ("album-key", "release-id"));
        assert_eq!(
            active_album_states(&database)
                .unwrap()
                .get(&album.to_string_lossy().to_lowercase())
                .map(String::as_str),
            Some("staged")
        );
        assert!(
            active_album_paths(&database)
                .unwrap()
                .contains(&album.to_string_lossy().to_lowercase())
        );
        assert!(claim_next(&database).unwrap().is_none());
        assert_eq!(start_staged(&database).unwrap(), 1);
        assert_eq!(
            active_album_states(&database)
                .unwrap()
                .get(&album.to_string_lossy().to_lowercase())
                .map(String::as_str),
            Some("queued")
        );
        let claimed = claim_next(&database).unwrap().unwrap();
        assert_eq!(
            active_album_states(&database)
                .unwrap()
                .get(&album.to_string_lossy().to_lowercase())
                .map(String::as_str),
            Some("running")
        );
        assert_eq!(claimed.id, first);
        assert_eq!(claimed.thumbnail, b"thumbnail");
        assert_eq!((claimed.cover_width, claimed.cover_height), (1600, 1600));
        assert!(claim_next(&database).unwrap().is_none());
        progress(&database, first, 1, 2).unwrap();
        pause_running(&database, first, 1, 2).unwrap();
        assert_eq!(list(&database).unwrap()[0].state, "paused");
        assert_eq!(
            active_album_states(&database)
                .unwrap()
                .get(&album.to_string_lossy().to_lowercase())
                .map(String::as_str),
            Some("paused")
        );
        assert_eq!(list(&database).unwrap()[0].completed, 1);
        assert_eq!(resume_paused(&database).unwrap(), 1);
        assert_eq!(claim_next(&database).unwrap().unwrap().completed, 1);
        recover_interrupted(&database).unwrap();
        assert_eq!(list(&database).unwrap()[0].state, "paused");
        retry(&database, first).unwrap();
        assert!(claim_next(&database).unwrap().is_some());
        finish(&database, first, None).unwrap();
        assert_eq!(list(&database).unwrap()[0].state, "done");
        assert!(active_album_paths(&database).unwrap().is_empty());
        remove(&database, first).unwrap();
        assert!(list(&database).unwrap().is_empty());
    }

    #[test]
    fn remove_completed_keeps_staged_and_failed_jobs() {
        let temp = tempfile::tempdir().unwrap();
        let database = temp.path().join("queue.sqlite");
        let done = enqueue(
            &database,
            &temp.path().join("Done"),
            "Done",
            b"a",
            1200,
            (1200, 1200),
            1,
            ("", "", ""),
        )
        .unwrap();
        let staged = enqueue(
            &database,
            &temp.path().join("Staged"),
            "Staged",
            b"b",
            1200,
            (1200, 1200),
            1,
            ("", "", ""),
        )
        .unwrap();
        assert_eq!(start_staged(&database).unwrap(), 2);
        let first = claim_next(&database).unwrap().unwrap();
        assert_eq!(first.id, done);
        finish(&database, done, None).unwrap();
        let second = claim_next(&database).unwrap().unwrap();
        assert_eq!(second.id, staged);
        finish(&database, staged, Some("test failure")).unwrap();
        let kept = enqueue(
            &database,
            &temp.path().join("Waiting"),
            "Waiting",
            b"c",
            1200,
            (1200, 1200),
            1,
            ("", "", ""),
        )
        .unwrap();
        assert_eq!(remove_completed(&database).unwrap(), 1);
        let jobs = list(&database).unwrap();
        assert_eq!(jobs.len(), 2);
        assert!(
            jobs.iter()
                .any(|job| job.id == staged && job.state == "failed")
        );
        assert!(
            jobs.iter()
                .any(|job| job.id == kept && job.state == "staged")
        );
        assert_eq!(remove_all(&database).unwrap(), 2);
        assert!(list(&database).unwrap().is_empty());
    }

    #[test]
    fn existing_queue_keeps_staged_jobs_and_gains_album_identity_columns() {
        let temp = tempfile::tempdir().unwrap();
        let database = temp.path().join("queue.sqlite");
        let connection = Connection::open(&database).unwrap();
        connection.execute_batch("CREATE TABLE embed_jobs (id INTEGER PRIMARY KEY, album_path TEXT NOT NULL, label TEXT NOT NULL, thumbnail BLOB NOT NULL, side INTEGER NOT NULL, total INTEGER NOT NULL, completed INTEGER NOT NULL DEFAULT 0, state TEXT NOT NULL DEFAULT 'staged', detail TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);").unwrap();
        let album = temp.path().join("Album");
        connection.execute(
            "INSERT INTO embed_jobs (album_path,label,thumbnail,side,total) VALUES (?1,?2,?3,?4,?5)",
            params![album.to_string_lossy().as_ref(), "Album", b"thumb".as_slice(), 1200, 1],
        ).unwrap();
        drop(connection);
        start_staged(&database).unwrap();
        let job = claim_next(&database).unwrap().unwrap();
        assert_eq!(job.thumbnail, b"thumb");
        assert!(job.album_key.is_empty() && job.release_mbid.is_empty() && job.applied_inventory.is_empty());

        let release = "11111111-1111-4111-8111-111111111111";
        bind_legacy_identity(&database, job.id, "album-key", release).unwrap();
        let bound = list(&database).unwrap().remove(0);
        assert_eq!((bound.album_key.as_str(), bound.release_mbid.as_str()), ("album-key", release));
    }
}
