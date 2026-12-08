use super::*;
use crate::media_database::{
    CompilationArtworkApplication, claim_shared_database, database_path, media_snapshot,
    media_snapshot_incremental, record_album_outcome, record_compilation_artwork_application,
    save_album_category_override,
};
use rusqlite::Connection;
use std::cell::RefCell;
use std::fs::{self, File};
use std::path::{Path, PathBuf};
use std::sync::mpsc::{Receiver, SyncSender, sync_channel};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) enum Stage {
    Reading,
    Read,
    Preparing,
    Prepared,
    ReadFailed,
    Guarded,
    Rejected,
    Retry,
    WaitingForApp,
}

type Hook = Box<dyn FnMut(Stage)>;

thread_local! {
    static HOOK: RefCell<Option<Hook>> = const { RefCell::new(None) };
}

pub(super) fn checkpoint(stage: Stage) {
    HOOK.with(|hook| {
        if let Some(hook) = hook.borrow_mut().as_mut() {
            hook(stage);
        }
    });
}

struct Gate {
    arrived: Receiver<()>,
    release: SyncSender<()>,
}

impl Gate {
    fn new(stage: Stage) -> (Self, impl FnMut(Stage)) {
        let (arrived, seen) = sync_channel(0);
        let (allow, release) = sync_channel(0);
        let mut reached = false;
        let hook = move |current| {
            if current == stage && !reached {
                reached = true;
                arrived.send(()).unwrap();
                release.recv_timeout(Duration::from_secs(15)).unwrap();
            }
        };
        (
            Self {
                arrived: seen,
                release: allow,
            },
            hook,
        )
    }

    fn wait(&self) {
        self.arrived.recv_timeout(Duration::from_secs(15)).unwrap();
    }

    fn proceed(self) {
        self.release.send(()).unwrap();
    }
}

struct Fixture {
    config: Config,
    state: Arc<Mutex<ApplicationState>>,
    ordinary: Vec<ScanTarget>,
    comp: Vec<ScanTarget>,
    _music: tempfile::TempDir,
    _database: tempfile::TempDir,
}

fn add_album(library: &Path, artist: &str, album: &str, tracks: usize) {
    let directory = library.join(artist).join(album);
    fs::create_dir_all(&directory).unwrap();
    for index in 1..=tracks {
        File::create(directory.join(format!("{index:02}.mp3"))).unwrap();
    }
}

impl Fixture {
    fn new(shared: bool, database_parent: Option<&Path>) -> Self {
        let music = tempfile::tempdir().unwrap();
        let database = if let Some(parent) = database_parent {
            tempfile::Builder::new()
                .prefix("splined-p2-02-")
                .tempdir_in(parent)
                .unwrap()
        } else {
            tempfile::tempdir().unwrap()
        };
        add_album(music.path(), "Artist", "Album One", 2);
        add_album(music.path(), "Artist", "Album Two", 2);
        add_album(music.path(), "Various Artists", "Compilation", 2);
        let mut config = Config::default();
        config.library.music_library = music.path().display().to_string();
        config.library.curated_compilations_path =
            music.path().join("Various Artists").display().to_string();
        config.scan.cache_dir = database.path().display().to_string();
        config.scan.sqlite_shared = shared;
        config.scan.windows_client_lock = false;
        config.scan.postgres_coordination = false;
        config.scan.scan_mode_timeout.0 = 0.0;
        config.mode = crate::config::Mode::Write;
        let snapshot = media_snapshot(&config, true).unwrap();
        let connection = Connection::open(database_path(&config.scan.cache_dir)).unwrap();
        for album in &snapshot.albums {
            if album.title != "Compilation" {
                connection
                    .execute(
                        "UPDATE albums SET musicbrainz_albumid=?1 WHERE album_key=?2",
                        [&album.album_key, &album.album_key],
                    )
                    .unwrap();
            }
        }
        drop(connection);
        let snapshot = media_snapshot(&config, false).unwrap();
        let target = |album: &crate::media_database::MediaAlbumSnapshot, track| ScanTarget {
            album_key: album.album_key.clone(),
            artist: album.artist.clone(),
            album: album.title.clone(),
            path: album.path.clone(),
            compilation_track_path: track,
            bypass_override: false,
        };
        let ordinary = snapshot
            .albums
            .iter()
            .filter(|album| album.title != "Compilation")
            .map(|album| target(album, None))
            .collect();
        let compilation = snapshot
            .albums
            .iter()
            .find(|album| album.title == "Compilation")
            .unwrap();
        let comp = compilation
            .compilation_tracks
            .iter()
            .map(|track| target(compilation, Some(track.path.clone())))
            .collect();
        let state = Arc::new(Mutex::new(
            ApplicationState::new(config.clone(), snapshot).unwrap(),
        ));
        Self {
            config,
            state,
            ordinary,
            comp,
            _music: music,
            _database: database,
        }
    }

    fn db(&self) -> Connection {
        let connection = Connection::open(database_path(&self.config.scan.cache_dir)).unwrap();
        connection.busy_timeout(Duration::ZERO).unwrap();
        connection
    }

    fn generation(&self) -> String {
        self.db()
            .query_row(
                "SELECT active_generation_id FROM catalog_index_state WHERE singleton=1",
                [],
                |row| row.get(0),
            )
            .unwrap()
    }

    fn commit_album(&self, index: usize) {
        let target = &self.ordinary[index];
        record_album_outcome(
            &self.config,
            Path::new(&target.path),
            "unchanged",
            Some("existing"),
        )
        .unwrap();
        self.state
            .lock()
            .unwrap()
            .apply_runtime_event(&serde_json::json!({
                "event": "album_completed", "mode": "write", "action": "Unchanged",
                "album_path": target.path
            }));
    }

    fn commit_comp(&self, index: usize) {
        let target = &self.comp[index];
        record_compilation_artwork_application(
            &self.config,
            CompilationArtworkApplication {
                album_path: Path::new(&target.path),
                track_path: Path::new(target.compilation_track_path.as_ref().unwrap()),
                recording_mbid: "fixture-recording",
                artist_mbids_key: "fixture-artist",
                source_kind: "local",
                source_locator: "fixture",
                release_mbid: None,
                artwork: b"fixture digest; no media mutation",
                outcome: "embedded-existing",
                total_tracks: 2,
                completed_tracks: index + 1,
                publish_coordination: false,
            },
        )
        .unwrap();
    }

    fn run(
        &self,
        target: &ScanTarget,
        hook: impl FnMut(Stage) + Send + 'static,
    ) -> std::thread::JoinHandle<Result<(), String>> {
        let app = Arc::clone(&self.state);
        let config = self.config.clone();
        let target = target.clone();
        std::thread::spawn(move || {
            HOOK.with(|slot| *slot.borrow_mut() = Some(Box::new(hook)));
            publish_completed_target(&app, &AtomicBool::new(false), &config, &target)
        })
    }
}

fn assert_current_evidence(fixture: &Fixture, expected_tracks: usize) {
    let app = fixture.state.lock().unwrap();
    let album = app
        .library
        .albums
        .iter()
        .find(|album| album.snapshot.album_key == fixture.comp[0].album_key)
        .unwrap();
    assert_eq!(
        album
            .snapshot
            .compilation_tracks
            .iter()
            .filter(|track| track.embedded_artwork_recorded)
            .count(),
        expected_tracks
    );
    assert_eq!(
        album.snapshot.compilation_completed_tracks,
        expected_tracks as i64
    );
}

fn same_generation_race(fixture: &Fixture) {
    let before = fixture.generation();
    fixture.commit_album(0);
    let (preparing, on_preparing) = Gate::new(Stage::Preparing);
    let (candidate, on_candidate) = Gate::new(Stage::Prepared);
    let (rejected, on_rejected) = Gate::new(Stage::Rejected);
    let mut hooks = [on_preparing, on_candidate, on_rejected];
    let worker = fixture.run(&fixture.ordinary[0], move |stage| {
        for hook in &mut hooks {
            hook(stage);
        }
    });
    preparing.wait();
    {
        let mut app = fixture
            .state
            .try_lock()
            .expect("application state must be free during projection");
        app.library.focus_album(&fixture.ordinary[1].album_key);
        app.library.set_artist_filter("Artist");
    }
    let writer = fixture.db();
    writer.execute_batch("BEGIN EXCLUSIVE; ROLLBACK").unwrap();
    preparing.proceed();
    candidate.wait();
    save_album_category_override(&fixture.config, &fixture.ordinary[1].album_key, "fallback")
        .unwrap();
    fixture.commit_comp(0);
    assert_eq!(fixture.generation(), before);
    candidate.proceed();
    rejected.wait();
    assert_current_evidence(fixture, 0);
    rejected.proceed();
    worker.join().unwrap().unwrap();
    assert_current_evidence(fixture, 1);

    let app = fixture.state.lock().unwrap();
    let key = &fixture.ordinary[1].album_key;
    assert_eq!(app.library.focused_album_key.as_ref(), Some(key));
    assert_eq!(app.library.artist_filter, "Artist");
    assert_eq!(
        app.library.album_category_dialog(key).unwrap().1,
        "fallback"
    );
    assert_eq!(app.run_completed, 1);
    assert!(
        app.library
            .albums
            .iter()
            .any(
                |album| album.snapshot.album_key == fixture.ordinary[0].album_key
                    && album.snapshot.status == "processed"
            )
    );
}

#[test]
fn windows_catalog_publication_rejects_same_generation_album_and_comp_writes() {
    same_generation_race(&Fixture::new(false, None));
    same_generation_race(&Fixture::new(true, None));
}

#[test]
fn windows_catalog_preparation_releases_the_optional_shared_client_lock() {
    let mut fixture = Fixture::new(true, None);
    fixture.config.scan.windows_client_lock = true;
    fixture.state.lock().unwrap().config.scan.windows_client_lock = true;
    fixture.commit_album(0);
    let (preparing, hook) = Gate::new(Stage::Preparing);
    let worker = fixture.run(&fixture.ordinary[0], hook);
    preparing.wait();
    let peer_guard = claim_shared_database(&database_path(&fixture.config.scan.cache_dir))
        .expect("projection must not hold the shared client lock");
    assert!(fixture.state.try_lock().is_ok());
    drop(peer_guard);
    preparing.proceed();
    worker.join().unwrap().unwrap();
}

#[test]
fn windows_catalog_preparation_rejects_a_snapshot_without_pinned_artist_inventory() {
    let fixture = Fixture::new(false, None);
    let (_, mut snapshot) = CatalogSnapshotSource::read(&fixture.config).unwrap();
    snapshot.artist_catalog = None;
    let settings = fixture.state.lock().unwrap().library.catalog_projection_settings();
    let result = settings.prepare_publication(snapshot);
    assert!(matches!(result, Err(error) if error.contains("no Artist catalog inventory")));
    fixture.commit_album(0);
    fixture.run(&fixture.ordinary[0], |_| {}).join().unwrap().unwrap();
    assert_eq!(fixture.state.lock().unwrap().run_completed, 1);
}

#[test]
fn windows_catalog_publication_rejects_other_clients_full_and_incremental_refreshes() {
    let fixture = Fixture::new(false, None);
    let library = Path::new(&fixture.config.library.music_library);
    for (full, title) in [(true, "New Full"), (false, "New Incremental")] {
        fixture.commit_album(0);
        let before = fixture.generation();
        let (read, on_read) = Gate::new(Stage::Prepared);
        let (rejected, on_rejected) = Gate::new(Stage::Rejected);
        let mut hooks = [on_read, on_rejected];
        let worker = fixture.run(&fixture.ordinary[0], move |stage| {
            for hook in &mut hooks {
                hook(stage);
            }
        });
        read.wait();
        assert!(fixture.state.try_lock().is_ok());
        add_album(library, "Artist", title, 1);
        let refreshed = if full {
            media_snapshot(&fixture.config, true)
        } else {
            media_snapshot_incremental(&fixture.config)
        }
        .unwrap();
        assert_ne!(fixture.generation(), before);
        fixture
            .state
            .lock()
            .unwrap()
            .library
            .replace_snapshot(refreshed)
            .unwrap();
        read.proceed();
        rejected.wait();
        rejected.proceed();
        worker.join().unwrap().unwrap();
        assert!(
            fixture
                .state
                .lock()
                .unwrap()
                .library
                .albums
                .iter()
                .any(|album| album.snapshot.title == title)
        );
    }
}

#[test]
fn windows_catalog_publication_releases_guard_before_retrying_a_busy_application() {
    for shared in [false, true] {
        let fixture = Fixture::new(shared, None);
        fixture.commit_album(0);
        let (guarded, on_guarded) = Gate::new(Stage::Guarded);
        let (retrying, on_retrying) = Gate::new(Stage::Retry);
        let (waiting, on_waiting) = Gate::new(Stage::WaitingForApp);
        let (rejected, on_rejected) = Gate::new(Stage::Rejected);
        let mut hooks = [on_guarded, on_retrying, on_waiting, on_rejected];
        let worker = fixture.run(&fixture.ordinary[0], move |stage| {
            for hook in &mut hooks {
                hook(stage);
            }
        });
        guarded.wait();
        let mut app = fixture.state.lock().unwrap();
        let writer = fixture.db();
        assert_eq!(
            writer
                .query_row("SELECT count(*) FROM albums", [], |row| row
                    .get::<_, i64>(0))
                .unwrap(),
            3
        );
        let error = writer
            .execute(
                "UPDATE albums SET selected_source='newer' WHERE album_key=?1",
                [&fixture.ordinary[0].album_key],
            )
            .unwrap_err();
        assert_eq!(
            error.sqlite_error_code(),
            Some(rusqlite::ErrorCode::DatabaseBusy)
        );
        guarded.proceed();
        retrying.wait();
        writer
            .execute(
                "UPDATE albums SET selected_source='newer' WHERE album_key=?1",
                [&fixture.ordinary[0].album_key],
            )
            .unwrap();
        retrying.proceed();
        waiting.wait();
        writer
            .execute(
                "UPDATE albums SET selected_source='latest' WHERE album_key=?1",
                [&fixture.ordinary[0].album_key],
            )
            .unwrap();
        app.library.note_catalog_evidence_changed();
        drop(app);
        waiting.proceed();
        rejected.wait();
        rejected.proceed();
        worker.join().unwrap().unwrap();
        let app = fixture.state.lock().unwrap();
        let album = app
            .library
            .albums
            .iter()
            .find(|album| album.snapshot.album_key == fixture.ordinary[0].album_key)
            .unwrap();
        assert_eq!(album.snapshot.selected_source.as_deref(), Some("latest"));
    }
}

#[test]
fn windows_catalog_publication_preserves_committed_comp_when_stopped_on_sqlite_busy() {
    let fixture = Fixture::new(false, None);
    fixture.commit_comp(0);
    let target = &fixture.comp[0];
    let track = target.compilation_track_path.as_ref().unwrap();
    {
        let mut app = fixture.state.lock().unwrap();
        app.apply_runtime_event(&serde_json::json!({
            "event": "compilation_track_completed", "track_path": track,
            "action": "EmbeddedExisting", "width": 1200, "height": 1200
        }));
        app.apply_runtime_event(&serde_json::json!({
            "event": "album_completed", "mode": "write", "action": "EmbeddedExisting", "album_path": target.path
        }));
    }
    let (controller, _) = ScanController::new(Arc::clone(&fixture.state));
    controller.running.store(true, Ordering::SeqCst);
    gui_events::reset_cancel();
    let (read, on_read) = Gate::new(Stage::Read);
    let (retry, on_retry) = Gate::new(Stage::Retry);
    let mut hooks = [on_read, on_retry];
    let worker = fixture.run(target, move |stage| {
        for hook in &mut hooks {
            hook(stage);
        }
    });
    read.wait();
    let writer = fixture.db();
    writer.execute_batch("BEGIN IMMEDIATE").unwrap();
    read.proceed();
    retry.wait();
    controller.stop();
    assert!(gui_events::cancelled());
    retry.proceed();
    let result = worker.join().unwrap();
    controller.running.store(false, Ordering::SeqCst);
    gui_events::reset_cancel();
    assert!(result.is_err());
    writer.execute_batch("ROLLBACK").unwrap();
    let app = fixture.state.lock().unwrap();
    assert_eq!(app.run_completed, 1);
    assert_eq!(app.phase, RunPhase::Stopping);
    let album = app
        .library
        .albums
        .iter()
        .find(|album| album.snapshot.album_key == target.album_key)
        .unwrap();
    assert!(
        album
            .snapshot
            .compilation_tracks
            .iter()
            .any(|entry| entry.path == *track && entry.embedded_artwork_recorded)
    );
    assert_eq!(
        album
            .snapshot
            .compilation_tracks
            .iter()
            .filter(|entry| entry.embedded_artwork_recorded)
            .count(),
        1
    );
    drop(app);
    fixture.run(target, |_| {}).join().unwrap().unwrap();
    fixture.commit_comp(1);
    fixture
        .run(&fixture.comp[1], |_| {})
        .join()
        .unwrap()
        .unwrap();
    assert_current_evidence(&fixture, 2);
}

#[test]
fn windows_catalog_publication_recovers_from_an_unavailable_read_and_skips_changed_config() {
    let fixture = Fixture::new(false, None);
    fixture.commit_album(0);
    let database = database_path(&fixture.config.scan.cache_dir);
    let backup = database.with_extension("fixture-hold");
    fixture
        .db()
        .execute_batch("PRAGMA wal_checkpoint(TRUNCATE)")
        .unwrap();
    fs::rename(&database, &backup).unwrap();
    let (failed, on_failed) = Gate::new(Stage::ReadFailed);
    let worker = fixture.run(&fixture.ordinary[0], on_failed);
    failed.wait();
    assert!(fixture.state.try_lock().is_ok());
    fs::rename(&backup, &database).unwrap();
    failed.proceed();
    worker.join().unwrap().unwrap();

    let (read, on_read) = Gate::new(Stage::Prepared);
    let worker = fixture.run(&fixture.ordinary[0], on_read);
    read.wait();
    let revision;
    {
        let mut app = fixture.state.lock().unwrap();
        revision = app.library.catalog_publication_revision();
        app.config.library.music_library.push_str("-new-mapping");
        app.config.scan.cache_dir.push_str("-new-database");
    }
    read.proceed();
    worker.join().unwrap().unwrap();
    let app = fixture.state.lock().unwrap();
    assert_eq!(app.library.catalog_publication_revision(), revision);
    assert_eq!(app.run_completed, 1);
}

#[test]
fn windows_catalog_publication_reconciles_newer_in_memory_evidence() {
    let fixture = Fixture::new(false, None);
    fixture.commit_album(0);
    let (read, on_read) = Gate::new(Stage::Preparing);
    let (rejected, on_rejected) = Gate::new(Stage::Rejected);
    let mut hooks = [on_read, on_rejected];
    let worker = fixture.run(&fixture.ordinary[0], move |stage| {
        for hook in &mut hooks {
            hook(stage);
        }
    });
    read.wait();
    let comp = &fixture.comp[0];
    {
        let mut app = fixture.state.lock().unwrap();
        app.apply_runtime_event(&serde_json::json!({
            "event": "compilation_track_completed",
            "track_path": comp.compilation_track_path,
            "action": "EmbeddedExisting",
            "width": 1200,
            "height": 1200
        }));
    }
    read.proceed();
    rejected.wait();
    rejected.proceed();
    worker.join().unwrap().unwrap();
    let app = fixture.state.lock().unwrap();
    let compilation = app
        .library
        .albums
        .iter()
        .find(|album| album.snapshot.album_key == comp.album_key)
        .unwrap();
    assert!(compilation.snapshot.compilation_tracks.iter().any(|track| {
        Some(&track.path) == comp.compilation_track_path.as_ref() && track.embedded_artwork_recorded
    }));
    assert_eq!(app.run_completed, 1);
}

#[test]
fn windows_catalog_publication_keeps_the_new_separator_when_settings_change_during_preparation() {
    let fixture = Fixture::new(false, None);
    fixture.commit_album(0);
    let (preparing, hook) = Gate::new(Stage::Preparing);
    let worker = fixture.run(&fixture.ordinary[0], hook);
    preparing.wait();
    let expected_revision = {
        let mut app = fixture.state.try_lock().unwrap();
        app.config.scan.artist_separator_regex = r"\s+with\s+".into();
        app.library.focus_album(&fixture.ordinary[1].album_key);
        app.library.catalog_publication_revision()
    };
    preparing.proceed();
    worker.join().unwrap().unwrap();
    let app = fixture.state.lock().unwrap();
    assert_eq!(app.config.scan.artist_separator_regex, r"\s+with\s+");
    assert_eq!(app.library.catalog_publication_revision(), expected_revision);
    assert_eq!(app.library.focused_album_key.as_ref(), Some(&fixture.ordinary[1].album_key));
    assert_eq!(app.run_completed, 1);
}

#[test]
fn windows_catalog_publication_preserves_committed_comp_when_stopped_before_installation() {
    for stage in [Stage::Preparing, Stage::Guarded] {
        let fixture = Fixture::new(false, None);
        fixture.commit_comp(0);
        let target = &fixture.comp[0];
        let (controller, _) = ScanController::new(Arc::clone(&fixture.state));
        controller.running.store(true, Ordering::SeqCst);
        gui_events::reset_cancel();
        let (before_install, hook) = Gate::new(stage);
        let worker = fixture.run(target, hook);
        before_install.wait();
        controller.stop();
        let cancelled = gui_events::cancelled();
        before_install.proceed();
        let result = worker.join().unwrap();
        controller.running.store(false, Ordering::SeqCst);
        gui_events::reset_cancel();
        assert!(cancelled);
        result.unwrap();
        assert_current_evidence(&fixture, 1);
        assert_eq!(fixture.state.lock().unwrap().phase, RunPhase::Stopping);
    }
}

#[cfg(windows)]
#[test]
fn windows_catalog_publication_read_only_wal_retains_verified_run_and_resident_state() {
    let fixture = Fixture::new(false, None);
    fixture.commit_album(0);
    let database = database_path(&fixture.config.scan.cache_dir);
    let original = fs::metadata(&database).unwrap().permissions();
    let mut read_only = original.clone();
    read_only.set_readonly(true);
    fs::set_permissions(&database, read_only).unwrap();
    let result = fixture.run(&fixture.ordinary[0], |_| {}).join();
    fs::set_permissions(&database, original).unwrap();
    assert!(
        result
            .unwrap()
            .unwrap_err()
            .to_ascii_lowercase()
            .contains("wal")
    );
    let app = fixture.state.lock().unwrap();
    assert_eq!(app.run_completed, 1);
    let album = app
        .library
        .albums
        .iter()
        .find(|album| album.snapshot.album_key == fixture.ordinary[0].album_key)
        .unwrap();
    assert_eq!(album.snapshot.status, "unprocessed");
    drop(app);
    fixture
        .run(&fixture.ordinary[0], |_| {})
        .join()
        .unwrap()
        .unwrap();
    let app = fixture.state.lock().unwrap();
    assert!(app.library.albums.iter().any(|album| {
        album.snapshot.album_key == fixture.ordinary[0].album_key
            && album.snapshot.status == "processed"
    }));
}

#[cfg(windows)]
#[test]
fn windows_catalog_publication_windows_handle_prevents_database_replacement() {
    let fixture = Fixture::new(false, None);
    let db = database_path(&fixture.config.scan.cache_dir);
    let destination = db.with_extension("renamed");
    let (source, _) = CatalogSnapshotSource::read(&fixture.config).unwrap();
    assert!(fs::rename(&db, &destination).is_err());
    drop(source);
    fs::rename(&db, &destination).unwrap();
    fs::rename(&destination, &db).unwrap();
}

#[cfg(windows)]
#[test]
fn windows_catalog_publication_shared_path_race_when_fixture_is_configured() {
    for variable in ["SPLINED_TEST_CATALOG_MAPPED", "SPLINED_TEST_CATALOG_UNC"] {
        if let Some(parent) = std::env::var_os(variable) {
            same_generation_race(&Fixture::new(true, Some(&PathBuf::from(parent))));
        }
    }
}
