//! In-process Rust scan orchestration for the Windows application.

use crate::application::{ApplicationState, RunPhase, ScanTarget};
use crate::config::{Config, resolve_sources};
use crate::gui_events::{self, ScanContext};
use crate::media_database::{
    CatalogPublicationError, CatalogSnapshotSource, DatabaseResetResult, MediaSnapshot,
    SCHEMA_VERSION, media_snapshot_with_progress, reset_media_database,
};
use crate::scan_runtime::run_scan_library_read_report;
use serde_json::Value;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Condvar, Mutex, TryLockError, mpsc};
use std::time::{Duration, Instant};

pub type ProcessingDebugSink = Arc<dyn Fn(String) + Send + Sync + 'static>;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ControllerNotice {
    /// Status text/progress changed without changing the projected library or
    /// review controls. The UI can paint this without rebuilding every Artist.
    StatusChanged,
    StateChanged,
    AlbumEvidenceChanged(String),
    RunFinished,
}

#[derive(Debug, Default)]
struct RefreshFlightState {
    generation: u64,
    active: bool,
    result: Option<Result<(), String>>,
}

#[derive(Debug, Default)]
struct RefreshFlight {
    state: Mutex<RefreshFlightState>,
    completed: Condvar,
}

enum RefreshClaim {
    Leader(u64),
    Attached(u64),
}

impl RefreshFlight {
    fn claim(&self) -> RefreshClaim {
        let mut state = self
            .state
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        if state.active {
            return RefreshClaim::Attached(state.generation);
        }
        state.generation = state.generation.saturating_add(1);
        state.active = true;
        state.result = None;
        RefreshClaim::Leader(state.generation)
    }

    fn wait(&self, generation: u64) -> Result<(), String> {
        let mut state = self
            .state
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        while state.active && state.generation == generation {
            state = self
                .completed
                .wait(state)
                .unwrap_or_else(|poisoned| poisoned.into_inner());
        }
        if state.generation != generation {
            return Err("The attached Refresh DB generation was superseded.".to_string());
        }
        state.result.clone().unwrap_or_else(|| {
            Err("The attached Refresh DB generation ended without a result.".to_string())
        })
    }

    fn finish(&self, generation: u64, result: Result<(), String>) {
        let mut state = self
            .state
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        if state.active && state.generation == generation {
            state.result = Some(result);
            state.active = false;
            self.completed.notify_all();
        }
    }
}

pub struct ScanController {
    state: Arc<Mutex<ApplicationState>>,
    running: Arc<AtomicBool>,
    refreshing: Arc<AtomicBool>,
    refresh_cancelled: Arc<AtomicBool>,
    refresh_flight: Arc<RefreshFlight>,
    musicbrainz_requested: Arc<AtomicBool>,
    notices: mpsc::Sender<ControllerNotice>,
    debug: Option<ProcessingDebugSink>,
}

struct TargetRunRequest<'a> {
    config: &'a crate::config::Config,
    sources: &'a [String],
    target: &'a ScanTarget,
    auto_ideal: bool,
}

fn same_catalog_config(left: &Config, right: &Config) -> bool {
    left.library == right.library
        && left.scan.cache_dir == right.scan.cache_dir
        && left.scan.artist_separator_regex == right.scan.artist_separator_regex
        && left.output.file_name == right.output.file_name
}

#[derive(PartialEq, Eq)]
struct ResidentCatalog {
    database: String,
    canonical_root: String,
    local_root: String,
}

impl ResidentCatalog {
    fn capture(app: &ApplicationState) -> Self {
        Self {
            database: app.library.database_path.clone(),
            canonical_root: app.library.canonical_root.clone(),
            local_root: app.library.local_root.clone(),
        }
    }

    fn accepts(&self, snapshot: &MediaSnapshot) -> bool {
        self.database == snapshot.database_path
            && self.canonical_root == snapshot.canonical_root
            && self.local_root == snapshot.local_root
    }

    fn is_current(&self, app: &ApplicationState) -> bool {
        self.database == app.library.database_path
            && self.canonical_root == app.library.canonical_root
            && self.local_root == app.library.local_root
    }
}

const CATALOG_PUBLICATION_WINDOW: Duration = Duration::from_secs(4);
const CATALOG_PUBLICATION_RETRY: Duration = Duration::from_millis(15);
const CATALOG_PUBLICATION_MAX_READS: usize = 3;

#[cfg(test)]
#[path = "catalog_publication_tests.rs"]
mod catalog_publication_tests;

/// A successful target has already committed and emitted its runtime evidence.
/// Reconcile its indexed view without transferring that evidence to a newer
/// catalog or confusing the current UI selection with the processing target.
fn publish_completed_target(
    state: &Mutex<ApplicationState>,
    refreshing: &AtomicBool,
    config: &Config,
    target: &ScanTarget,
) -> Result<(), String> {
    let (resident, mut revision, mut projection_settings) = {
        let mut app = state
            .lock()
            .map_err(|_| "Application state is unavailable.")?;
        if !same_catalog_config(config, &app.config) {
            return Ok(());
        }
        app.library.mark_target_completed(target);
        (
            ResidentCatalog::capture(&app),
            app.library.catalog_publication_revision(),
            app.library.catalog_projection_settings(),
        )
    };
    let started = Instant::now();
    let mut reads = 0;
    let mut pending = None;
    let mut retried_read_error = false;
    let mut retried = false;
    let mut waiting_for_app = false;
    loop {
        if retried && (gui_events::cancelled() || started.elapsed() >= CATALOG_PUBLICATION_WINDOW) {
            break;
        }
        if waiting_for_app {
            // UI synchronization can hold state for much longer than a
            // retry interval. Poll state alone after a miss to give other
            // SQLite clients access while the UI finishes.
            match state.try_lock() {
                Ok(_) => waiting_for_app = false,
                Err(TryLockError::WouldBlock) => {
                    #[cfg(test)]
                    catalog_publication_tests::checkpoint(
                        catalog_publication_tests::Stage::WaitingForApp,
                    );
                    std::thread::sleep(CATALOG_PUBLICATION_RETRY);
                    continue;
                }
                Err(TryLockError::Poisoned(_)) => {
                    return Err("Application state is unavailable.".into());
                }
            }
        }
        if pending.is_none() {
            #[cfg(test)]
            catalog_publication_tests::checkpoint(catalog_publication_tests::Stage::Reading);
            match CatalogSnapshotSource::read(config) {
                Ok((source, snapshot)) => {
                    #[cfg(test)]
                    catalog_publication_tests::checkpoint(catalog_publication_tests::Stage::Read);
                    if !resident.accepts(&snapshot) {
                        return Err("The SQLite catalog or its path mapping changed.".into());
                    }
                    // The pinned read and optional shared-client lock have already
                    // ended. Prepare from that evidence before acquiring the guard.
                    #[cfg(test)]
                    catalog_publication_tests::checkpoint(
                        catalog_publication_tests::Stage::Preparing,
                    );
                    let projection = projection_settings.prepare_publication(snapshot)?;
                    #[cfg(test)]
                    catalog_publication_tests::checkpoint(
                        catalog_publication_tests::Stage::Prepared,
                    );
                    pending = Some((source, Some(projection)));
                    reads += 1;
                }
                Err(CatalogPublicationError::Busy) => {}
                // A failure during the pinned bulk read can surface through
                // the existing loader's diagnostic string. Allow one fresh
                // connection for recovery, without rebuilding the index.
                Err(CatalogPublicationError::Unavailable(reason)) => {
                    #[cfg(test)]
                    catalog_publication_tests::checkpoint(
                        catalog_publication_tests::Stage::ReadFailed,
                    );
                    if retried_read_error || gui_events::cancelled() {
                        return Err(reason);
                    }
                    retried_read_error = true;
                }
            }
        }
        let mut superseded = false;
        if let Some((source, projection)) = &mut pending {
            match source.guard() {
                Ok(Some(guard)) => {
                    #[cfg(test)]
                    catalog_publication_tests::checkpoint(
                        catalog_publication_tests::Stage::Guarded,
                    );
                    // Several UI/catalog paths take application state before
                    // SQLite. Never wait in the opposite order. Move only
                    // the guarded installation under both locks.
                    match state.try_lock() {
                        Err(TryLockError::WouldBlock) => waiting_for_app = true,
                        Err(TryLockError::Poisoned(_)) => {
                            return Err("Application state is unavailable.".into());
                        }
                        Ok(mut app) => {
                            if !same_catalog_config(config, &app.config)
                                || !resident.is_current(&app)
                            {
                                return Ok(());
                            }
                            let current = app.library.catalog_publication_revision();
                            if current != revision || !projection_settings.matches(&app.library) {
                                superseded = true;
                                revision = current;
                                projection_settings = app.library.catalog_projection_settings();
                            } else if !refreshing.load(Ordering::SeqCst) {
                                let projection = projection
                                    .take()
                                    .expect("guarded publication has a prepared projection");
                                app.library.install_prepared_catalog(projection);
                                drop(app);
                                drop(guard);
                                return Ok(());
                            }
                        }
                    }
                    drop(guard);
                }
                Ok(None) => superseded = true,
                Err(CatalogPublicationError::Busy) => {}
                Err(CatalogPublicationError::Unavailable(reason)) => return Err(reason),
            }
        }
        if superseded {
            pending = None;
            #[cfg(test)]
            catalog_publication_tests::checkpoint(catalog_publication_tests::Stage::Rejected);
        }
        // STOP can arrive after a verified commit. Allow the current
        // nonblocking publication attempt, then yield without further work.
        if gui_events::cancelled() || (superseded && reads >= CATALOG_PUBLICATION_MAX_READS) {
            break;
        }
        retried = true;
        #[cfg(test)]
        catalog_publication_tests::checkpoint(catalog_publication_tests::Stage::Retry);
        std::thread::sleep(CATALOG_PUBLICATION_RETRY);
    }
    Err("A current SQLite snapshot could not be published after the target committed.".into())
}

struct CompilationQueueGuard {
    selection_epoch: u64,
    artist_report: Option<(String, u64)>,
    direct_musicbrainz: bool,
}

impl CompilationQueueGuard {
    fn capture(app: &ApplicationState, direct_musicbrainz: bool) -> Self {
        let artist_report =
            (!direct_musicbrainz
                && app.library.focused_album_key.is_none()
                && app.library.view == crate::application::LibraryView::Artists
                && !app.library.show_tracks
                && !app.compilation_report_artist.is_empty()
                && app.library.focused_artist.as_deref().is_some_and(|artist| {
                    artist.eq_ignore_ascii_case(&app.compilation_report_artist)
                }))
            .then(|| {
                (
                    app.compilation_report_artist.clone(),
                    app.compilation_report_generation,
                )
            });
        Self {
            selection_epoch: app.library.selection_epoch,
            artist_report,
            direct_musicbrainz,
        }
    }

    fn allows(&self, app: &ApplicationState, target: &ScanTarget) -> bool {
        let Some(track) = target.compilation_track_path.as_deref() else {
            return true;
        };
        if app.library.selection_epoch != self.selection_epoch
            || (!self.direct_musicbrainz
                && !app
                    .library
                    .selected_compilation_track_paths
                    .contains(&track.to_ascii_lowercase()))
        {
            return false;
        }
        if let Some((artist, generation)) = self.artist_report.as_ref() {
            // A report queues several albums without focusing one album card.
            // Keep its Artist and generation as the authority for the whole run.
            app.library.view == crate::application::LibraryView::Artists
                && !app.library.show_tracks
                && app
                    .library
                    .focused_artist
                    .as_deref()
                    .is_some_and(|focused| focused.eq_ignore_ascii_case(artist))
                && app.compilation_report_artist.eq_ignore_ascii_case(artist)
                && app.compilation_report_generation == *generation
        } else {
            app.library
                .focused_album_key
                .as_deref()
                .is_some_and(|key| key.eq_ignore_ascii_case(&target.album_key))
        }
    }
}

fn musicbrainz_review_target(state: &ApplicationState) -> Result<ScanTarget, String> {
    let album_key = state
        .library
        .focused_album_key
        .as_deref()
        .ok_or_else(|| "Select an Artist or Album before opening MusicBrainz.".to_string())?;
    let album = state
        .library
        .albums
        .iter()
        .find(|album| album.snapshot.album_key.eq_ignore_ascii_case(album_key))
        .ok_or_else(|| "The selected album is no longer available.".to_string())?;
    let compilation_track_path = if state.library.is_curated_fallback(album)
        || album.snapshot.compilation_tracks.iter().any(|track| {
            state.library.selected_compilation_track_paths.contains(&track.path.to_ascii_lowercase())
        })
    {
        // An explicitly selected fallback track is the user's authority. Do not
        // silently replace it with the first incomplete track in the compilation;
        // that can search and preview artwork for an entirely different artist.
        album
            .snapshot
            .compilation_tracks
            .iter()
            .find(|track| {
                state
                    .library
                    .selected_compilation_track_paths
                    .contains(&track.path.to_ascii_lowercase())
            })
            .or_else(|| {
                album
                    .snapshot
                    .compilation_tracks
                    .iter()
                    .find(|track| !track.embedded_artwork_recorded)
            })
            .or_else(|| album.snapshot.compilation_tracks.first())
            .map(|track| track.path.clone())
            .or_else(|| {
                (!album.snapshot.representative_file.is_empty())
                    .then(|| album.snapshot.representative_file.clone())
            })
    } else {
        None
    };
    Ok(ScanTarget {
        album_key: album.snapshot.album_key.clone(),
        artist: album.snapshot.artist.clone(),
        album: album.snapshot.title.clone(),
        path: album.snapshot.path.clone(),
        compilation_track_path,
        bypass_override: album.bypass_override,
    })
}

impl ScanController {
    pub fn new(state: Arc<Mutex<ApplicationState>>) -> (Self, mpsc::Receiver<ControllerNotice>) {
        Self::new_with_debug(state, None)
    }

    pub fn new_with_debug(
        state: Arc<Mutex<ApplicationState>>,
        debug: Option<ProcessingDebugSink>,
    ) -> (Self, mpsc::Receiver<ControllerNotice>) {
        let (notices, receiver) = mpsc::channel();
        (
            Self {
                state,
                running: Arc::new(AtomicBool::new(false)),
                refreshing: Arc::new(AtomicBool::new(false)),
                refresh_cancelled: Arc::new(AtomicBool::new(false)),
                refresh_flight: Arc::new(RefreshFlight::default()),
                musicbrainz_requested: Arc::new(AtomicBool::new(false)),
                notices,
                debug,
            },
            receiver,
        )
    }

    pub fn is_running(&self) -> bool {
        self.running.load(Ordering::SeqCst)
    }

    pub fn is_refreshing(&self) -> bool {
        self.refreshing.load(Ordering::SeqCst)
    }

    pub fn cancel_refresh(&self) -> bool {
        if !self.is_refreshing() {
            return false;
        }
        self.refresh_cancelled.store(true, Ordering::SeqCst);
        if let Ok(mut app) = self.state.lock() {
            app.media_refresh_cancel_requested = true;
            app.operation_status =
                "Stopping the active library index at its next checkpoint…".into();
            app.operation_tone = "orange".into();
        }
        let _ = self.notices.send(ControllerNotice::StatusChanged);
        true
    }

    pub fn start(&self) -> Result<(), String> {
        self.start_internal(false, None)
    }

    pub fn open_musicbrainz(&self) -> Result<(), String> {
        if self.is_running() {
            let (phase, back_available) = {
                let state = self
                    .state
                    .lock()
                    .map_err(|_| "The SPLINED application state is unavailable.".to_string())?;
                (state.phase, state.musicbrainz_back_available)
            };
            return match phase {
                RunPhase::AwaitingCandidate => self.submit_decision(serde_json::json!({
                    "action": if back_available { "back_musicbrainz" } else { "retry_musicbrainz" }
                })),
                RunPhase::AwaitingMusicBrainz => Ok(()),
                RunPhase::Running => {
                    self.musicbrainz_requested.store(true, Ordering::SeqCst);
                    gui_events::set_musicbrainz_requested(true);
                    if let Ok(mut state) = self.state.lock() {
                        state.operation_status =
                            "MusicBrainz will open after the current search…".to_string();
                        state.push_log(
                            "MusicBrainz results requested for the current album.".to_string(),
                        );
                    }
                    let _ = self.notices.send(ControllerNotice::StatusChanged);
                    Ok(())
                }
                _ => {
                    Err("The active scan is stopping; wait before opening MusicBrainz.".to_string())
                }
            };
        }
        self.start_internal(true, None)
    }

    /// Restrict Desktop discovery to the exact folders checked by its cover preflight.
    /// Even with automatic scanning enabled, this path requires a manual decision.
    pub fn start_desktop_review(&self, folders: &[(String, String)]) -> Result<(), String> {
        self.start_internal(false, Some(folders))
    }

    fn start_internal(
        &self,
        open_musicbrainz: bool,
        review: Option<&[(String, String)]>,
    ) -> Result<(), String> {
        if self
            .running
            .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
            .is_err()
        {
            return Err("A SPLINED run is already active.".to_string());
        }
        if self.refreshing.load(Ordering::SeqCst) {
            self.running.store(false, Ordering::SeqCst);
            return Err("Wait for Refresh DB to finish before starting a run.".to_string());
        }

        let (base_config, queue, launch_mode, auto_ideal, compilation_guard) = {
            let mut state = self
                .state
                .lock()
                .map_err(|_| "The SPLINED application state is unavailable.".to_string())?;
            let mut queue = if open_musicbrainz {
                match musicbrainz_review_target(&state) {
                    Ok(target) => vec![target],
                    Err(error) => {
                        self.running.store(false, Ordering::SeqCst);
                        return Err(error);
                    }
                }
            } else {
                state.launch_targets()
            };
            if let Some(folders) = review {
                queue.retain(|target| {
                    target.compilation_track_path.is_none()
                        && folders.iter().any(|(key, folder)| {
                            *key == target.album_key && *folder == target.path
                        })
                        && state.library.albums.iter().any(|album| {
                            album.snapshot.album_key == target.album_key
                                && album.snapshot.path == target.path
                                && !state.library.is_curated_fallback(album)
                        })
                });
            }
            if queue.is_empty() {
                self.running.store(false, Ordering::SeqCst);
                if !open_musicbrainz && state.artist_overview_loading {
                    return Err("The selected Artist is loading. Select an Album when it is ready.".to_string());
                }
                return Err("Select at least one eligible album before launching.".to_string());
            }
            state.phase = RunPhase::Running;
            state.last_error = None;
            state.run_total = queue.len();
            state.run_completed = 0;
            state.run_skipped = 0;
            state.run_failed = 0;
            state.operation_busy = true;
            state.operation_status = if open_musicbrainz {
                "Preparing MusicBrainz results for the selected album…".to_string()
            } else {
                "Preparing selected library targets…".to_string()
            };
            state.operation_tone = "cyan".to_string();
            let launch_label = match state.launch_mode {
                crate::application::LaunchMode::Read => "READ",
                crate::application::LaunchMode::LiveWrite => "LIVE WRITE",
            };
            state.push_log(format!(
                "Starting {} album{} in {} mode.",
                queue.len(),
                if queue.len() == 1 { "" } else { "s" },
                launch_label
            ));
            let mut config = state.config.clone();
            if open_musicbrainz {
                // An explicit MusicBrainz click is a one-run override, not a
                // persisted change to the user's automatic source policy.
                config.musicbrainz.enabled = true;
            }
            (
                config,
                queue,
                state.launch_mode,
                review.is_none() && !open_musicbrainz && state.auto_scan_enabled,
                CompilationQueueGuard::capture(&state, open_musicbrainz),
            )
        };
        self.musicbrainz_requested
            .store(open_musicbrainz, Ordering::SeqCst);
        debug_record(
            &self.debug,
            format!(
                "processing-start mode={} albums={}",
                match launch_mode {
                    crate::application::LaunchMode::Read => "read",
                    crate::application::LaunchMode::LiveWrite => "live-write",
                },
                queue.len()
            ),
        );
        let _ = self.notices.send(ControllerNotice::StateChanged);

        let state = Arc::clone(&self.state);
        let running = Arc::clone(&self.running);
        let refreshing = Arc::clone(&self.refreshing);
        let musicbrainz_requested = Arc::clone(&self.musicbrainz_requested);
        let notices = self.notices.clone();
        let debug = self.debug.clone();
        std::thread::spawn(move || {
            let runtime = match tokio::runtime::Builder::new_multi_thread()
                .enable_all()
                .build()
            {
                Ok(runtime) => runtime,
                Err(error) => {
                    finish_with_error(
                        &state,
                        &running,
                        &notices,
                        &debug,
                        format!("Unable to start the SPLINED runtime: {error}"),
                    );
                    return;
                }
            };

            let mut selection_changed = false;
            let mut catalog_publication_error = None;
            for target in queue {
                if gui_events::cancelled() {
                    break;
                }
                if let Some(track_path) = target.compilation_track_path.as_deref() {
                    let still_selected = state
                        .lock()
                        .is_ok_and(|app| compilation_guard.allows(&app, &target));
                    if !still_selected {
                        debug_record(
                            &debug,
                            format!(
                                "processing-comp-queue-aborted selection-changed album_key={} next_track={}",
                                quoted(&target.album_key),
                                quoted(track_path)
                            ),
                        );
                        if let Ok(mut app) = state.lock() {
                            app.push_log("COMP track list stopped because the selection changed; completed tracks remain green.".to_string());
                        }
                        selection_changed = true;
                        break;
                    }
                }
                debug_record(
                    &debug,
                    format!(
                        "processing-target-start album_key={} path={} compilation_track={}",
                        quoted(&target.album_key),
                        quoted(&target.path),
                        quoted(target.compilation_track_path.as_deref().unwrap_or(""))
                    ),
                );
                let mut config = base_config.clone();
                config.mode = launch_mode.config_mode();
                config.scan.scan_library_dir = target.path.clone();
                let sources = match resolve_sources(
                    &config.sources,
                    &config.source_policies,
                    None,
                    None,
                    &[],
                ) {
                    Ok(sources) => sources,
                    Err(error) => {
                        finish_with_error(&state, &running, &notices, &debug, error);
                        return;
                    }
                };

                if let Err(error) = run_target(
                    &runtime,
                    &state,
                    &notices,
                    TargetRunRequest {
                        config: &config,
                        sources: &sources,
                        target: &target,
                        auto_ideal,
                    },
                    debug.clone(),
                    Arc::clone(&musicbrainz_requested),
                ) {
                    debug_record(
                        &debug,
                        format!(
                            "processing-target-error album_key={} error={}",
                            quoted(&target.album_key),
                            quoted(&error)
                        ),
                    );
                    if !gui_events::cancelled()
                        && let Ok(mut app) = state.lock()
                    {
                        app.run_failed = app.run_failed.saturating_add(1);
                        app.last_error = Some(error.clone());
                        app.push_log(format!("ERROR: {error}"));
                    }
                    break;
                }
                debug_record(
                    &debug,
                    format!(
                        "processing-target-finished album_key={} path={}",
                        quoted(&target.album_key),
                        quoted(&target.path)
                    ),
                );

                catalog_publication_error =
                    publish_completed_target(&state, &refreshing, &base_config, &target).err();
                let _ = notices.send(ControllerNotice::StateChanged);
            }

            gui_events::end_in_process();
            let cancelled = gui_events::cancelled();
            gui_events::reset_cancel();
            if let Ok(mut app) = state.lock() {
                app.phase = RunPhase::Idle;
                app.candidates.clear();
                app.selected_candidate = None;
                if cancelled {
                    app.push_log("SPLINED run stopped by the operator.".to_string());
                } else if !selection_changed && app.last_error.is_none() {
                    app.push_log("SPLINED run completed.".to_string());
                }
                app.operation_result = if cancelled {
                    format!(
                        "Stopped · {} of {} completed",
                        app.run_completed, app.run_total
                    )
                } else if selection_changed {
                    format!(
                        "Selection changed · {} of {} completed",
                        app.run_completed, app.run_total
                    )
                } else if app.run_failed > 0 || app.last_error.is_some() {
                    format!(
                        "Run stopped · {} completed · {} failed",
                        app.run_completed,
                        app.run_failed.max(1)
                    )
                } else if app.run_skipped > 0 {
                    format!("Review finished · {} completed · {} skipped", app.run_completed, app.run_skipped)
                } else {
                    format!("Run complete · {} completed", app.run_completed)
                };
                app.operation_busy = false;
                app.operation_status = if let Some(error) = catalog_publication_error {
                    app.push_log(format!(
                        "Catalog view retained: {error} Reopen SPLINED or use Refresh DB when the catalog is available."
                    ));
                    "Catalog view needs reload".to_string()
                } else {
                    String::new()
                };
                app.operation_tone = if cancelled || app.last_error.is_some() {
                    "red".to_string()
                } else if selection_changed || app.run_skipped > 0 || !app.operation_status.is_empty() {
                    "orange".to_string()
                } else {
                    "cyan".to_string()
                };
                // A failed search is recoverable operator context, not a
                // completed run. Keep the focused Artist/Album and current
                // cover visible so the user can retry or choose another
                // action instead of landing on an empty Artist Overview.
                if !selection_changed && app.last_error.is_none() && app.run_failed == 0 {
                    app.clear_completed_workspace(cancelled);
                } else {
                    if !app.current_compilation_track_path.is_empty()
                        && !app.library.show_tracks
                        && app.library.focused_album_key.as_deref().is_some_and(|key| {
                            app.library.albums.iter().any(|album| {
                                album.snapshot.album_key.eq_ignore_ascii_case(key)
                                    && !app.library.is_curated_fallback(album)
                            })
                        })
                    {
                        app.synchronize_focused_album();
                    }
                    app.completion_message.clear();
                    app.completion_dialog_visible = false;
                }
            }
            let (completed, failed) = state
                .lock()
                .map(|app| (app.run_completed, app.run_failed))
                .unwrap_or_default();
            debug_record(
                &debug,
                format!(
                    "processing-finished cancelled={cancelled} selection_changed={selection_changed} completed={completed} failed={failed}"
                ),
            );
            running.store(false, Ordering::SeqCst);
            musicbrainz_requested.store(false, Ordering::SeqCst);
            let _ = notices.send(ControllerNotice::RunFinished);
        });

        Ok(())
    }

    pub fn stop(&self) {
        if self.is_running() {
            debug_record(&self.debug, "processing-stop-requested".to_string());
            gui_events::request_cancel();
            if let Ok(mut state) = self.state.lock() {
                state.phase = RunPhase::Stopping;
                state.operation_busy = true;
                state.operation_status =
                    "Stopping after the active operation releases…".to_string();
                state.operation_tone = "orange".to_string();
                state.push_log("Stopping after the active operation releases…".to_string());
            }
            let _ = self.notices.send(ControllerNotice::StateChanged);
        }
    }

    pub fn submit_decision(&self, decision: Value) -> Result<(), String> {
        self.submit_artwork_decision(decision, None)
    }

    pub fn submit_artwork_decision(&self, decision: Value, prepared: Option<gui_events::PreparedCompThumbnail>) -> Result<(), String> {
        let action = decision
            .get("action")
            .and_then(Value::as_str)
            .unwrap_or("unknown")
            .to_string();
        debug_record(
            &self.debug,
            format!("processing-decision action={}", quoted(&action)),
        );
        {
            let mut state = self.state.lock()
                .map_err(|_| "The SPLINED application state is unavailable.".to_string())?;
            if !matches!(state.phase, RunPhase::AwaitingCandidate | RunPhase::AwaitingMusicBrainz) {
                return Err("This review is no longer waiting for a decision.".to_string());
            }
            if prepared.as_ref().is_some_and(|thumbnail| {
                !state.current_compilation_track_path.eq_ignore_ascii_case(&thumbnail.track_path)
            }) {
                return Err("The prepared COMP thumbnail belongs to a different track.".into());
            }
            gui_events::submit_artwork_decision(decision, prepared)?;
            state.phase = RunPhase::Running;
            state.operation_busy = true;
            state.operation_status = match action.as_str() {
                "use" => "Saving selected artwork…".to_string(),
                "bypass" => "Saving album bypass…".to_string(),
                "skip_album" => "Skipping album and preparing the next target…".to_string(),
                "retry" | "retry_musicbrainz" => "Searching MusicBrainz again…".to_string(),
                _ => "Applying the selected artwork decision…".to_string(),
            };
            state.operation_tone = if action == "bypass" || action == "skip_album" {
                "orange".to_string()
            } else {
                "magenta".to_string()
            };
            state.push_log("Operator decision submitted.".to_string());
        }
        let _ = self.notices.send(ControllerNotice::StateChanged);
        Ok(())
    }

    pub fn write_selected_musicbrainz(&self, decision: Value, prepared: Option<gui_events::PreparedCompThumbnail>) -> Result<(), String> {
        let ready = self
            .state
            .lock()
            .map_err(|_| "The SPLINED application state is unavailable.".to_string())?
            .phase
            == RunPhase::AwaitingMusicBrainz;
        if !ready {
            return Err("A MusicBrainz cover is not ready to write.".to_string());
        }
        debug_record(
            &self.debug,
            "processing-musicbrainz-write-requested".to_string(),
        );
        self.submit_artwork_decision(decision, prepared)
    }

    pub fn refresh_library(&self, full_refresh: bool) -> Result<(), String> {
        let generation = match self.refresh_flight.claim() {
            RefreshClaim::Attached(generation) => return self.refresh_flight.wait(generation),
            RefreshClaim::Leader(generation) => generation,
        };
        self.refresh_cancelled.store(false, Ordering::SeqCst);
        if self
            .refreshing
            .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
            .is_err()
        {
            let result = Err("A database reset is already in progress.".to_string());
            self.refresh_flight.finish(generation, result.clone());
            return result;
        }
        let result = (|| {
            if self.is_running() {
                return Err("The media library cannot be rebuilt during an active run.".to_string());
            }
            let (config, expected_albums) = {
                let mut app = self
                    .state
                    .lock()
                    .map_err(|_| "The SPLINED application state is unavailable.".to_string())?;
                app.media_refresh_phase = "starting".into();
                app.media_refresh_current_path.clear();
                app.media_refresh_completed = 0;
                app.media_refresh_total = app.library.albums.len() as i64;
                app.media_refresh_percent = 0;
                app.media_refresh_errors = 0;
                app.media_refresh_cancel_requested = false;
                (app.config.clone(), app.library.albums.len() as i64)
            };
            let cancelled = Arc::clone(&self.refresh_cancelled);
            let state = Arc::clone(&self.state);
            let notices = self.notices.clone();
            let progress_batch =
                i64::try_from(config.scan.index_batch_size.clamp(1, 64)).unwrap_or(16);
            let snapshot = media_snapshot_with_progress(&config, full_refresh, &mut |status| {
                let remaining_estimate = if status.phase == "publishing" {
                    0
                } else {
                    progress_batch
                };
                let total = expected_albums
                    .max(status.discovered_albums.saturating_add(remaining_estimate))
                    .max(status.completed_albums)
                    .max(1);
                let percent =
                    ((status.completed_albums.saturating_mul(100) / total).clamp(0, 99)) as i32;
                if let Ok(mut app) = state.lock() {
                    app.media_refresh_phase = status.phase.clone();
                    app.media_refresh_current_path = status.current_path.clone();
                    app.media_refresh_completed = status.completed_albums;
                    app.media_refresh_percent = percent;
                    app.media_refresh_errors = status.error_count;
                    if status.phase == "Navidrome" {
                        // Artist and song pages do not report an album percentage.
                        app.media_refresh_total = 0;
                        app.operation_status = format!("Navidrome · {}", status.current_path);
                    } else {
                        app.media_refresh_total = total;
                        app.operation_status = format!(
                            "Index {} · {}% · {}/~{} Albums · {} changed · {} errors · {}",
                            status.phase,
                            percent,
                            status.completed_albums,
                            total,
                            status.changed_albums,
                            status.error_count,
                            status.current_path
                        );
                    }
                    app.operation_tone = if status.error_count > 0 {
                        "red".into()
                    } else {
                        "orange".into()
                    };
                }
                let _ = notices.send(ControllerNotice::StatusChanged);
                !cancelled.load(Ordering::SeqCst)
            })?;
            self.state
                .lock()
                .map_err(|_| "The SPLINED application state is unavailable.".to_string())?
                .library
                .replace_snapshot(snapshot)?;
            let _ = self.notices.send(ControllerNotice::StateChanged);
            Ok(())
        })();
        self.refreshing.store(false, Ordering::SeqCst);
        self.refresh_flight.finish(generation, result.clone());
        result
    }

    pub fn reset_library_database(&self) -> Result<DatabaseResetResult, String> {
        if self
            .refreshing
            .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
            .is_err()
        {
            return Err("A database refresh or reset is already in progress.".to_string());
        }
        let result = (|| {
            if self.is_running() {
                return Err("The database cannot be reset during an active run.".to_string());
            }
            let config = self
                .state
                .lock()
                .map_err(|_| "The SPLINED application state is unavailable.".to_string())?
                .config
                .clone();
            let reset = reset_media_database(&config)?;
            let empty = MediaSnapshot {
                artist_catalog: None,
                schema_version: SCHEMA_VERSION,
                database_path: reset.database_path.to_string_lossy().into_owned(),
                canonical_root: config.library.music_library.clone(),
                local_root: config.library.music_library.clone(),
                albums: Vec::new(),
            };
            let mut app = self
                .state
                .lock()
                .map_err(|_| "The SPLINED application state is unavailable.".to_string())?;
            app.library.replace_snapshot(empty)?;
            app.current_artist.clear();
            app.current_album.clear();
            app.current_album_path.clear();
            app.current_cover_path.clear();
            app.compilation_report_artist.clear();
            app.compilation_report_summary.clear();
            app.compilation_report_preview_album_key.clear();
            app.compilation_report_preview_track_path.clear();
            app.compilation_report_collapsed_albums.clear();
            let _ = self.notices.send(ControllerNotice::StateChanged);
            Ok(reset)
        })();
        self.refreshing.store(false, Ordering::SeqCst);
        result
    }
}

fn run_target(
    runtime: &tokio::runtime::Runtime,
    state: &Arc<Mutex<ApplicationState>>,
    notices: &mpsc::Sender<ControllerNotice>,
    request: TargetRunRequest<'_>,
    debug: Option<ProcessingDebugSink>,
    musicbrainz_requested: Arc<AtomicBool>,
) -> Result<(), String> {
    let (event_sender, event_receiver) = mpsc::channel::<Value>();
    gui_events::begin_in_process(event_sender, true, request.auto_ideal)?;
    gui_events::set_musicbrainz_requested(musicbrainz_requested.load(Ordering::SeqCst));
    gui_events::set_bypass_overrides(
        request
            .target
            .bypass_override
            .then(|| PathBuf::from(&request.target.path)),
    );
    let (focused_artist, indexed_album_release_evidence) = state
        .lock()
        .map(|app| {
            let evidence = app.library.albums.iter()
                .find(|album| album.snapshot.album_key == request.target.album_key)
                .and_then(|album| {
                    request.target.compilation_track_path.is_none()
                        .then(|| app.library.indexed_album_release_evidence(album)).flatten()
                });
            (app.library.focused_artist.clone(), evidence)
        })
        .unwrap_or_default();
    gui_events::set_scan_context(ScanContext {
        compilation_track_path: request
            .target
            .compilation_track_path
            .as_ref()
            .map(PathBuf::from),
        fallback_album: None,
        fallback_artist: focused_artist,
        indexed_album_path: Some(PathBuf::from(&request.target.path)),
        indexed_album_key: Some(request.target.album_key.clone()),
        indexed_album_release_evidence,
    });

    let relay_state = Arc::clone(state);
    let relay_notices = notices.clone();
    let relay_debug = debug.clone();
    let relay = std::thread::spawn(move || {
        while let Ok(event) = event_receiver.recv() {
            debug_record(&relay_debug, runtime_event_summary(&event));
            if let Ok(mut app) = relay_state.lock() {
                app.apply_runtime_event(&event);
            }
            match event.get("event").and_then(Value::as_str) {
                Some("musicbrainz_matches") => {
                    musicbrainz_requested.store(false, Ordering::SeqCst);
                    gui_events::set_musicbrainz_requested(false);
                }
                Some("album_completed" | "album_skipped" | "album_postponed" | "album_error") => {
                    musicbrainz_requested.store(false, Ordering::SeqCst);
                    gui_events::set_musicbrainz_requested(false);
                }
                Some("decision_required")
                    if musicbrainz_requested.swap(false, Ordering::SeqCst) =>
                {
                    gui_events::set_musicbrainz_requested(false);
                    let action = if event
                        .get("musicbrainz_back_available")
                        .and_then(Value::as_bool)
                        .unwrap_or(false)
                    {
                        "back_musicbrainz"
                    } else {
                        "retry_musicbrainz"
                    };
                    let result = gui_events::submit_decision(serde_json::json!({"action": action}));
                    debug_record(
                        &relay_debug,
                        format!(
                            "processing-musicbrainz-request action={} result={}",
                            quoted(action),
                            quoted(if result.is_ok() { "queued" } else { "failed" })
                        ),
                    );
                }
                _ => {}
            }
            let album_completed_in_write_mode = event.get("event").and_then(Value::as_str)
                == Some("album_completed")
                && event.get("mode").and_then(Value::as_str) == Some("write")
                && event.get("action").and_then(Value::as_str) != Some("Bypassed");
            let path = album_completed_in_write_mode
                .then(|| event.get("album_path").and_then(Value::as_str))
                .flatten();
            let notice = path.map_or_else(
                || runtime_event_notice(&event),
                |path| ControllerNotice::AlbumEvidenceChanged(path.to_owned()),
            );
            let _ = relay_notices.send(notice);
        }
    });

    let outcome = runtime.block_on(run_scan_library_read_report(
        request.config,
        request.sources,
    ));
    gui_events::end_in_process();
    let _ = relay.join();
    match outcome {
        Ok(summary) if summary.failed == 0 => {
            debug_record(
                &debug,
                format!(
                    "processing-runtime-finished albums={} resolved={} unresolved={} failed={} installed={} unchanged={} read_only={}",
                    summary.albums,
                    summary.resolved,
                    summary.unresolved,
                    summary.failed,
                    summary.installed,
                    summary.unchanged,
                    summary.read_only
                ),
            );
            Ok(())
        }
        Ok(summary) => {
            debug_record(
                &debug,
                format!(
                    "processing-runtime-finished albums={} resolved={} unresolved={} failed={} installed={} unchanged={} read_only={}",
                    summary.albums,
                    summary.resolved,
                    summary.unresolved,
                    summary.failed,
                    summary.installed,
                    summary.unchanged,
                    summary.read_only
                ),
            );
            Err(format!(
                "Processing failed for {} album operation{}.",
                summary.failed,
                if summary.failed == 1 { "" } else { "s" }
            ))
        }
        Err(error) => {
            debug_record(
                &debug,
                format!("processing-runtime-error error={}", quoted(&error)),
            );
            Err(error)
        }
    }
}

fn runtime_event_notice(event: &Value) -> ControllerNotice {
    match event.get("event").and_then(Value::as_str).unwrap_or_default() {
        // These events update the persistent activity text or diagnostics log
        // only. Reprojecting the complete Artist/Album model for each one can
        // starve Slint's scroll and paint loop during provider searches.
        "activity"
        | "post_cover_timing"
        | "source_results_cache_hit"
        | "provider_diagnostics"
        | "compilation_lookup_warning"
        | "compilation_candidate_title_retry"
        | "comp_report_policy_pinned"
        | "compilation_existing_artwork"
        | "compilation_track_skipped"
        | "album_postponed"
        | "album_skipped"
        | "scan_completed" => ControllerNotice::StatusChanged,
        _ => ControllerNotice::StateChanged,
    }
}

fn finish_with_error(
    state: &Arc<Mutex<ApplicationState>>,
    running: &Arc<AtomicBool>,
    notices: &mpsc::Sender<ControllerNotice>,
    debug: &Option<ProcessingDebugSink>,
    error: String,
) {
    debug_record(
        debug,
        format!("processing-controller-error error={}", quoted(&error)),
    );
    gui_events::end_in_process();
    gui_events::reset_cancel();
    if let Ok(mut state) = state.lock() {
        state.phase = RunPhase::Idle;
        state.run_failed = state.run_failed.saturating_add(1);
        state.last_error = Some(error.clone());
        state.operation_busy = false;
        state.operation_status = format!("Processing error · {error}");
        state.operation_result = state.operation_status.clone();
        state.operation_tone = "red".to_string();
        state.push_log(format!("ERROR: {error}"));
    }
    running.store(false, Ordering::SeqCst);
    let _ = notices.send(ControllerNotice::RunFinished);
}

fn debug_record(debug: &Option<ProcessingDebugSink>, event: String) {
    if let Some(debug) = debug {
        debug(event);
    }
}

fn quoted(value: &str) -> String {
    serde_json::to_string(value).unwrap_or_else(|_| "\"<unavailable>\"".to_string())
}

fn runtime_event_summary(event: &Value) -> String {
    let name = event
        .get("event")
        .and_then(Value::as_str)
        .unwrap_or("unknown");
    let mut fields = vec![format!("name={}", quoted(name))];
    for key in [
        "album_path",
        "track_path",
        "artist",
        "title",
        "album_artist",
        "album",
        "source",
        "status",
        "action",
        "reason",
        "message",
    ] {
        if let Some(value) = event.get(key).and_then(Value::as_str)
            && !value.trim().is_empty()
        {
            fields.push(format!("{key}={}", quoted(value)));
        }
    }
    if let Some(items) = event.get("items").and_then(Value::as_array) {
        fields.push(format!("items={}", items.len()));
    }
    if name == "compilation_track_completed" {
        for key in ["width", "height"] {
            if let Some(value) = event.get(key).and_then(Value::as_u64) {
                fields.push(format!("{key}={value}"));
            }
        }
        if let Some(value) = event.get("embed_thumbnails").and_then(Value::as_bool) {
            fields.push(format!("embed_thumbnails={value}"));
        }
        if let Some(value) = event.get("upscale_backend").and_then(Value::as_str) {
            fields.push(format!("upscale_backend={}", quoted(value)));
        }
    }
    format!("processing-event {}", fields.join(" "))
}

impl Drop for ScanController {
    fn drop(&mut self) {
        self.stop();
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::application::{LaunchMode, ScanScope};
    use crate::config::Config;
    use crate::media_database::{
        MediaAlbumSnapshot, MediaSnapshot, MediaTrackSnapshot, database_path,
    };
    use rusqlite::Connection;
    use std::fs::{self, File};
    use std::sync::Barrier;
    use std::time::Duration;

    fn state_without_selection() -> ApplicationState {
        let snapshot = MediaSnapshot {
            artist_catalog: None,
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: String::new(),
            canonical_root: String::new(),
            local_root: String::new(),
            albums: vec![MediaAlbumSnapshot {
                album_key: "album".to_string(),
                artist: "Artist".to_string(),
                tagged_artist: "Artist".to_string(),
                title: "Album".to_string(),
                path: r"C:\missing\album".to_string(),
                representative_file: String::new(),
                status: "processed".to_string(),
                compilation: false,
                compilation_track_art_eligible: false,
                compilation_tracks: Vec::new(),
                track_count: 0,
                compilation_completed_tracks: 0,
                release_year: String::new(),
                artist_mbid: String::new(),
                album_mbid: "release-album".to_string(),
                release_group_mbid: String::new(),
                has_local_artwork: false,
                local_artwork_files: Vec::new(),
                cover_path: String::new(),
                cover_name: String::new(),
                cover_format: String::new(),
                cover_width: 0,
                cover_height: 0,
                root_files: 0,
                cover_files: 0,
                processed_at: None,
                timeout_until: None,
                selected_source: None,
            }],
        };
        let mut state = ApplicationState::new(Config::default(), snapshot).unwrap();
        state.scan_scope = ScanScope::Selected;
        state.launch_mode = LaunchMode::Read;
        state
    }

    #[test]
    fn launch_is_rejected_without_a_valid_queue() {
        let state = Arc::new(Mutex::new(state_without_selection()));
        let (controller, _notices) = ScanController::new(state);
        let error = controller.start().unwrap_err();
        assert!(error.contains("Select at least one"));
        assert!(!controller.is_running());
    }

    #[test]
    fn duplicate_refresh_claims_attach_to_the_active_generation_result() {
        let flight = Arc::new(RefreshFlight::default());
        let generation = match flight.claim() {
            RefreshClaim::Leader(generation) => generation,
            RefreshClaim::Attached(_) => panic!("the first refresh must own the generation"),
        };
        let barrier = Arc::new(Barrier::new(2));
        let attached_flight = Arc::clone(&flight);
        let attached_barrier = Arc::clone(&barrier);
        let attached = std::thread::spawn(move || {
            let attached_generation = match attached_flight.claim() {
                RefreshClaim::Attached(generation) => generation,
                RefreshClaim::Leader(_) => panic!("a duplicate refresh must not become a leader"),
            };
            attached_barrier.wait();
            attached_flight.wait(attached_generation)
        });
        barrier.wait();
        std::thread::sleep(Duration::from_millis(20));
        assert!(
            !attached.is_finished(),
            "the duplicate must wait for its generation"
        );
        flight.finish(generation, Ok(()));
        assert_eq!(attached.join().unwrap(), Ok(()));

        let next = match flight.claim() {
            RefreshClaim::Leader(generation) => generation,
            RefreshClaim::Attached(_) => panic!("a completed generation must release its lease"),
        };
        assert!(next > generation);
        let expected = Err("forced generation failure".to_string());
        flight.finish(next, expected.clone());
        assert_eq!(flight.wait(next), expected);
    }

    #[test]
    fn artist_report_queue_can_cross_albums_and_still_cancels_on_navigation() {
        let mut app = state_without_selection();
        app.library.view = crate::application::LibraryView::Artists;
        app.library.focused_artist = Some("Alan Jackson".into());
        app.library.focused_album_key = None;
        app.compilation_report_artist = "Alan Jackson".into();
        app.compilation_report_generation = 7;
        let target = |key: &str, track: &str| ScanTarget {
            album_key: key.into(),
            artist: "Various Artists".into(),
            album: key.into(),
            path: format!("C:/missing/{key}"),
            compilation_track_path: Some(track.into()),
            bypass_override: false,
        };
        let first = target("first", "C:/missing/first/one.mp3");
        let second = target("second", "C:/missing/second/two.mp3");
        for target in [&first, &second] {
            app.library.selected_compilation_track_paths.insert(
                target
                    .compilation_track_path
                    .as_ref()
                    .unwrap()
                    .to_ascii_lowercase(),
            );
        }
        let guard = CompilationQueueGuard::capture(&app, false);
        assert!(guard.allows(&app, &first));
        app.library.mark_target_completed(&first);
        assert!(guard.allows(&app, &second));
        app.library.selection_epoch += 1;
        assert!(!guard.allows(&app, &second));
        app.library.selection_epoch -= 1;
        app.compilation_report_generation += 1;
        assert!(!guard.allows(&app, &second));
        app.compilation_report_generation -= 1;
        app.library.focused_artist = Some("Aerosmith".into());
        assert!(!guard.allows(&app, &second));
        app.library.focused_album_key = Some("first".into());
        app.compilation_report_artist = "Aerosmith".into();
        let single_album = CompilationQueueGuard::capture(&app, false);
        assert!(single_album.artist_report.is_none());
        assert!(!single_album.allows(&app, &second));
        app.library.focused_album_key = Some("second".into());
        app.compilation_report_generation += 1;
        assert!(single_album.allows(&app, &second));
    }

    #[test]
    fn direct_musicbrainz_reaches_the_pinned_comp_track_from_album_focus() {
        let mut app = state_without_selection();
        app.library.apply_album_category_override("album", "fallback").unwrap();
        let track = "C:/missing/album/one.mp3";
        app.library.albums[0].snapshot.album_mbid.clear();
        app.library.albums[0].snapshot.compilation_tracks = vec![MediaTrackSnapshot {
            path: track.into(),
            title: "One".into(),
            artist: "Artist".into(),
            embedded_artwork_recorded: false,
        }];
        app.library.focused_album_key = Some("album".into());
        assert!(app.library.selected_compilation_track_paths.is_empty());
        let pinned = musicbrainz_review_target(&app).unwrap();
        assert_eq!(pinned.compilation_track_path.as_deref(), Some(track));
        assert!(!CompilationQueueGuard::capture(&app, false).allows(&app, &pinned));
        let direct = CompilationQueueGuard::capture(&app, true);
        app.library.selection_epoch += 1;
        assert!(!direct.allows(&app, &pinned));
        app.library.selection_epoch -= 1;

        let state = Arc::new(Mutex::new(app));
        let events = Arc::new(Mutex::new(Vec::<String>::new()));
        let captured = Arc::clone(&events);
        let (controller, notices) = ScanController::new_with_debug(
            state,
            Some(Arc::new(move |event| captured.lock().unwrap().push(event))),
        );
        controller.open_musicbrainz().unwrap();
        let deadline = std::time::Instant::now() + Duration::from_secs(10);
        while controller.is_running() && std::time::Instant::now() < deadline {
            let _ = notices.recv_timeout(Duration::from_millis(100));
        }
        assert!(!controller.is_running());
        let events = events.lock().unwrap();
        assert!(
            events
                .iter()
                .any(|event| event.contains("processing-target-start") && event.contains(track))
        );
        assert!(
            !events
                .iter()
                .any(|event| event.contains("processing-comp-queue-aborted"))
        );
    }

    #[test]
    fn artist_report_launch_reaches_processing_without_a_focused_album() {
        let mut app = state_without_selection();
        let track = "C:/missing/album/one.mp3";
        app.library.albums[0].snapshot.album_mbid.clear();
        app.library.albums[0].snapshot.compilation_tracks = vec![MediaTrackSnapshot {
            path: track.into(),
            title: "One".into(),
            artist: "Alan Jackson".into(),
            embedded_artwork_recorded: false,
        }];
        app.library.albums[0].selected = true;
        app.library.focused_artist = Some("Alan Jackson".into());
        app.library.focused_album_key = None;
        app.compilation_report_artist = "Alan Jackson".into();
        app.library
            .selected_compilation_track_paths
            .insert(track.to_ascii_lowercase());
        let state = Arc::new(Mutex::new(app));
        let events = Arc::new(Mutex::new(Vec::<String>::new()));
        let captured = Arc::clone(&events);
        let (controller, notices) = ScanController::new_with_debug(
            Arc::clone(&state),
            Some(Arc::new(move |event| captured.lock().unwrap().push(event))),
        );
        controller.start().unwrap();
        let deadline = std::time::Instant::now() + std::time::Duration::from_secs(10);
        while controller.is_running() && std::time::Instant::now() < deadline {
            let _ = notices.recv_timeout(std::time::Duration::from_millis(100));
        }
        assert!(!controller.is_running());
        let events = events.lock().unwrap();
        assert!(
            events
                .iter()
                .any(|event| event.contains("processing-target-start"))
        );
        assert!(
            !events
                .iter()
                .any(|event| event.contains("processing-comp-queue-aborted"))
        );
    }

    #[test]
    fn musicbrainz_requires_album_context_without_claiming_a_run() {
        let state = Arc::new(Mutex::new(state_without_selection()));
        let (controller, _notices) = ScanController::new(state);
        let error = controller.open_musicbrainz().unwrap_err();
        assert!(error.contains("Select an Artist or Album"));
        assert!(!controller.is_running());
    }

    #[test]
    fn musicbrainz_uses_the_explicitly_selected_compilation_track() {
        let mut app = state_without_selection();
        let ace_of_base = r"C:\Music\Various Artists\Billboard 1994\01 - Ace of Base.mp3";
        let ten_thousand_maniacs =
            r"C:\Music\Various Artists\Billboard 1994\40 - 10,000 Maniacs.mp3";
        app.library.albums[0].snapshot.album_mbid.clear();
        app.library.albums[0].snapshot.compilation = true;
        app.library.albums[0].snapshot.compilation_tracks = vec![
            MediaTrackSnapshot {
                path: ace_of_base.to_string(),
                title: "The Sign".to_string(),
                artist: "Ace of Base".to_string(),
                embedded_artwork_recorded: false,
            },
            MediaTrackSnapshot {
                path: ten_thousand_maniacs.to_string(),
                title: "Because the Night".to_string(),
                artist: "10,000 Maniacs".to_string(),
                embedded_artwork_recorded: false,
            },
        ];
        assert_eq!(
            app.library
                .toggle_compilation_track("album", ten_thousand_maniacs, false,),
            crate::application::SelectionResult::Changed
        );

        let target = musicbrainz_review_target(&app).unwrap();

        assert_eq!(
            target.compilation_track_path.as_deref(),
            Some(ten_thousand_maniacs)
        );
    }

    #[test]
    fn musicbrainz_can_review_a_focused_processed_album_without_selection() {
        let state = Arc::new(Mutex::new(state_without_selection()));
        {
            let mut app = state.lock().unwrap();
            assert!(app.library.focus_album("album"));
            assert!(app.library.queue(ScanScope::Selected).is_empty());
        }
        let (controller, notices) = ScanController::new(Arc::clone(&state));
        controller.open_musicbrainz().unwrap();
        let deadline = std::time::Instant::now() + std::time::Duration::from_secs(10);
        while controller.is_running() && std::time::Instant::now() < deadline {
            let _ = notices.recv_timeout(std::time::Duration::from_millis(100));
        }
        assert!(!controller.is_running());
        let app = state.lock().unwrap();
        assert_eq!(app.run_total, 1);
        assert_eq!(app.library.focused_album_key.as_deref(), Some("album"));
    }

    #[test]
    fn musicbrainz_request_during_search_is_queued() {
        let state = Arc::new(Mutex::new(state_without_selection()));
        let (controller, _notices) = ScanController::new(Arc::clone(&state));
        controller.running.store(true, Ordering::SeqCst);
        state.lock().unwrap().phase = RunPhase::Running;
        controller.open_musicbrainz().unwrap();
        assert!(controller.musicbrainz_requested.load(Ordering::SeqCst));
        assert!(
            state
                .lock()
                .unwrap()
                .operation_status
                .contains("MusicBrainz")
        );
        controller.running.store(false, Ordering::SeqCst);
        gui_events::set_musicbrainz_requested(false);
    }

    #[test]
    fn stopping_an_idle_controller_is_safe() {
        let state = Arc::new(Mutex::new(state_without_selection()));
        let (controller, _notices) = ScanController::new(state);
        controller.stop();
        assert!(!controller.is_running());
    }

    #[test]
    fn refresh_cancellation_is_separate_and_visible_to_the_index_callback() {
        let state = Arc::new(Mutex::new(state_without_selection()));
        let (controller, _notices) = ScanController::new(Arc::clone(&state));
        assert!(!controller.cancel_refresh());
        controller.refreshing.store(true, Ordering::SeqCst);
        assert!(controller.cancel_refresh());
        assert!(controller.refresh_cancelled.load(Ordering::SeqCst));
        let app = state.lock().unwrap();
        assert!(app.media_refresh_cancel_requested);
        assert!(app.operation_status.contains("Stopping"));
        drop(app);
        controller.refreshing.store(false, Ordering::SeqCst);
    }

    #[test]
    fn windows_index_progress_cancellation_preserves_published_catalog() {
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        let baseline = library.join("Progress Artist").join("Baseline");
        fs::create_dir_all(&baseline).unwrap();
        File::create(baseline.join("01.mp3")).unwrap();

        let mut app = state_without_selection();
        app.config.library.music_library = library.to_string_lossy().into_owned();
        app.config.scan.cache_dir = temp.path().join("cache").to_string_lossy().into_owned();
        app.config.scan.index_batch_size = 1;
        let state = Arc::new(Mutex::new(app));
        let (controller, _notices) = ScanController::new(Arc::clone(&state));
        controller.refresh_library(true).unwrap();

        let database = database_path(&state.lock().unwrap().config.scan.cache_dir);
        let initial_generation: String = Connection::open(&database)
            .unwrap()
            .query_row(
                "SELECT active_generation_id FROM catalog_index_state WHERE singleton=1",
                [],
                |row| row.get(0),
            )
            .unwrap();
        for number in 0..300 {
            let album = library
                .join("Progress Artist")
                .join(format!("Album {number:03}"));
            fs::create_dir_all(&album).unwrap();
            File::create(album.join("01.mp3")).unwrap();
        }

        let controller = Arc::new(controller);
        let worker = Arc::clone(&controller);
        let refresh = std::thread::spawn(move || worker.refresh_library(true));
        let deadline = std::time::Instant::now() + Duration::from_secs(5);
        while !controller.is_refreshing() && std::time::Instant::now() < deadline {
            std::thread::sleep(Duration::from_millis(1));
        }
        assert!(controller.cancel_refresh());
        let error = refresh.join().unwrap().unwrap_err();
        assert!(error.to_ascii_lowercase().contains("cancelled"));

        let connection = Connection::open(&database).unwrap();
        let state_row: (String, String, String, i64) = connection
            .query_row(
                "SELECT active_generation_id,maintenance_generation_id,catalog_state,\
                 (SELECT count(*) FROM albums) FROM catalog_index_state WHERE singleton=1",
                [],
                |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?, row.get(3)?)),
            )
            .unwrap();
        assert_eq!(state_row.0, initial_generation);
        assert_eq!(state_row.1, "");
        assert_eq!(state_row.2, "ready");
        assert_eq!(state_row.3, 1);
        assert_eq!(
            connection
                .query_row(
                    "SELECT state FROM catalog_generations ORDER BY created_at DESC LIMIT 1",
                    [],
                    |row| row.get::<_, String>(0),
                )
                .unwrap(),
            "cancelled"
        );
        let app = state.lock().unwrap();
        assert!(app.media_refresh_completed < app.media_refresh_total);
        assert!(app.media_refresh_percent < 100);
    }

    #[test]
    fn processing_debug_summary_keeps_actionable_runtime_fields() {
        let summary = runtime_event_summary(&serde_json::json!({
            "event": "album_error",
            "album_path": r"N:\\media\\music\\Artist\\Album",
            "source": "Discogs",
            "status": "Failed",
            "message": "provider timeout"
        }));
        assert!(summary.contains("name=\"album_error\""));
        assert!(summary.contains("source=\"Discogs\""));
        assert!(summary.contains("status=\"Failed\""));
        assert!(summary.contains("message=\"provider timeout\""));
        let track = runtime_event_summary(&serde_json::json!({
            "event": "compilation_track_completed",
            "track_path": "N:/music/comp/one.mp3",
            "width": 1200,
            "height": 1200,
            "embed_thumbnails": true,
            "upscale_backend": "lanczos"
        }));
        assert!(track.contains("width=1200 height=1200 embed_thumbnails=true"));
        assert!(track.contains("upscale_backend=\"lanczos\""));
    }

    #[test]
    fn activity_notices_do_not_request_a_full_library_projection() {
        for event in [
            "activity",
            "post_cover_timing",
            "compilation_lookup_warning",
            "compilation_existing_artwork",
        ] {
            assert_eq!(
                runtime_event_notice(&serde_json::json!({"event": event})),
                ControllerNotice::StatusChanged
            );
        }
        for event in [
            "album_started",
            "candidates",
            "decision_required",
            "musicbrainz_matches",
            "compilation_track_completed",
        ] {
            assert_eq!(
                runtime_event_notice(&serde_json::json!({"event": event})),
                ControllerNotice::StateChanged
            );
        }
    }

    #[test]
    fn musicbrainz_direct_write_uses_the_previewed_cover_and_is_explicit() {
        let directory = tempfile::tempdir().unwrap();
        let cover = directory.path().join("caa.jpg");
        std::fs::write(&cover, b"preview").unwrap();
        let mut state = state_without_selection();
        state.apply_runtime_event(&serde_json::json!({
            "event": "musicbrainz_matches",
            "items": [{"index": 2, "release_mbid": "release", "release_title": "Album"}]
        }));
        state.selected_musicbrainz_result = Some(2);
        state.musicbrainz_cover_preview_path = cover.to_string_lossy().into_owned();
        state.phase = RunPhase::AwaitingMusicBrainz;
        let decision = state.write_musicbrainz_preview_decision().unwrap();
        assert_eq!(decision["action"], "write_musicbrainz_preview");
        assert_eq!(decision["index"], 2);
        assert_eq!(decision["cover_path"], cover.to_string_lossy().as_ref());
    }

    #[test]
    fn stop_requests_native_cancellation_and_enters_stopping_phase() {
        let state = Arc::new(Mutex::new(state_without_selection()));
        let (controller, _notices) = ScanController::new(Arc::clone(&state));
        controller.running.store(true, Ordering::SeqCst);
        gui_events::reset_cancel();
        controller.stop();
        assert!(gui_events::cancelled());
        assert_eq!(state.lock().unwrap().phase, RunPhase::Stopping);
        controller.running.store(false, Ordering::SeqCst);
        gui_events::reset_cancel();
    }

    #[test]
    fn failed_album_remains_selected_and_the_controller_recovers() {
        let state = Arc::new(Mutex::new(state_without_selection()));
        {
            let mut app = state.lock().unwrap();
            assert_eq!(
                app.library.toggle_album("album", false),
                crate::application::SelectionResult::Changed
            );
            app.library.focused_artist = Some("Artist".to_string());
            app.library.focused_album_key = Some("album".to_string());
            app.current_artist = "Artist".to_string();
            app.current_album = "Album".to_string();
            app.current_album_path = r"C:\missing\album".to_string();
        }
        let (controller, notices) = ScanController::new(Arc::clone(&state));
        controller.start().unwrap();
        let deadline = std::time::Instant::now() + std::time::Duration::from_secs(10);
        while controller.is_running() && std::time::Instant::now() < deadline {
            let _ = notices.recv_timeout(std::time::Duration::from_millis(100));
        }
        assert!(!controller.is_running(), "missing-path run did not finish");
        let app = state.lock().unwrap();
        assert_eq!(app.phase, RunPhase::Idle);
        assert!(app.last_error.is_some());
        assert_eq!(app.run_failed, 1);
        assert!(app.library.albums[0].selected);
        assert_eq!(app.library.focused_artist.as_deref(), Some("Artist"));
        assert_eq!(app.library.focused_album_key.as_deref(), Some("album"));
        assert_eq!(app.current_artist, "Artist");
        assert_eq!(app.current_album, "Album");
        assert_eq!(app.current_album_path, r"C:\missing\album");
    }
}
