use super::{
    AppWindow, CustomWindowState, MaximizeGuard, UiWindowDiagnostics, WindowCallbackContext,
    apply_workspace_layout, bind_callbacks, normalize_appearance, sync_ui,
};
use lofty::config::WriteOptions;
use lofty::id3::v2::Id3v2Tag;
use lofty::tag::{Accessor, TagExt};
use slint::platform::software_renderer::{MinimalSoftwareWindow, RepaintBufferType};
use slint::platform::{Platform, PlatformError, PointerEventButton, WindowAdapter, WindowEvent};
use slint::{ComponentHandle, LogicalPosition, Model, PhysicalSize, Rgb8Pixel, SharedString};
use splined_core::application::{ApplicationState, LaunchMode, RunPhase, ScanScope};
use splined_core::config::Config;
use splined_core::media_database::{media_snapshot, save_album_category_override};
use splined_core::scan_controller::{ControllerNotice, ScanController};
use splined_core::settings::{UiPreferences, WorkspaceLayout};
use std::cell::RefCell;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::rc::Rc;
use std::sync::{Arc, Mutex, atomic::AtomicBool, mpsc};
use std::time::{Duration, Instant};

const ARTIST: &str = "P1-01 Fixture Artist";
const ALBUM: &str = "23 Track Live Fixture";
const OTHER_ALBUM: &str = "Scope Sentinel Album";
const TEST_NAME: &str = concat!(
    module_path!(),
    "::single_unresolved_ordinary_album_skips_without_comp"
);

struct FixturePlatform(Rc<MinimalSoftwareWindow>);

impl Platform for FixturePlatform {
    fn create_window_adapter(&self) -> Result<Rc<dyn WindowAdapter>, PlatformError> {
        Ok(self.0.clone())
    }
}

#[test]
fn single_unresolved_ordinary_album_skips_without_comp() {
    // The scan relay and proxy environment are process-wide. Give the fixture
    // an independent scan session and send no synthetic credit data to providers.
    if std::env::var_os("SPLINED_SINGLE_ALBUM_TEST_CHILD").is_none() {
        let output = Command::new(std::env::current_exe().unwrap())
            .args([TEST_NAME.trim_start_matches("splined::"), "--exact", "--nocapture"])
            .env("SPLINED_SINGLE_ALBUM_TEST_CHILD", "1")
            .env("HTTPS_PROXY", "http://127.0.0.1:0")
            .env("HTTP_PROXY", "http://127.0.0.1:0")
            .env("ALL_PROXY", "http://127.0.0.1:0")
            .env("NO_PROXY", "")
            .output()
            .unwrap();
        assert!(
            output.status.success(),
            "{}\n{}",
            String::from_utf8_lossy(&output.stdout),
            String::from_utf8_lossy(&output.stderr)
        );
        assert!(String::from_utf8_lossy(&output.stdout).contains("1 passed"));
        return;
    }

    let directory = tempfile::tempdir().unwrap();
    let root = directory.path();
    let music = root.join("music");
    let mut files = write_album(&music, ALBUM, 23);
    files.extend(write_album(&music, OTHER_ALBUM, 1));
    let before = files
        .iter()
        .map(fs::read)
        .collect::<Result<Vec<_>, _>>()
        .unwrap();

    let mut config = Config::default();
    config.library.music_library = music.to_string_lossy().into_owned();
    config.scan.scan_library_dir = config.library.music_library.clone();
    config.scan.cache_dir = root.join("index").to_string_lossy().into_owned();
    config.scan.temporary_cache_dir = root.join("previews").to_string_lossy().into_owned();
    config.scan.shared_artist_art_dir = root.join("artist-art").to_string_lossy().into_owned();
    config.scan.log_dir = root.join("logs").to_string_lossy().into_owned();
    config.credentials.credential_dir = root.join("credentials").to_string_lossy().into_owned();
    config.sources.cover_sources = vec!["musicbrainz".into()];
    config.musicbrainz.enabled = false;

    let snapshot = media_snapshot(&config, true).unwrap();
    assert_eq!(snapshot.albums.len(), 2);
    let album = snapshot
        .albums
        .iter()
        .find(|album| album.title == ALBUM)
        .unwrap();
    assert!(album.album_mbid.is_empty());
    assert_eq!(album.track_count, 23);
    let album_key = album.album_key.clone();
    let album_path = album.path.clone();
    for row in &snapshot.albums {
        save_album_category_override(&config, &row.album_key, "artist").unwrap();
    }
    let snapshot = media_snapshot(&config, false).unwrap();
    let mut app = ApplicationState::new(config, snapshot).unwrap();
    app.scan_scope = ScanScope::Selected;
    app.launch_mode = LaunchMode::Read;
    let state = Arc::new(Mutex::new(app));
    let events = Arc::new(Mutex::new(Vec::new()));
    let event_log = Arc::clone(&events);
    let (controller, notices) = ScanController::new_with_debug(
        Arc::clone(&state),
        Some(Arc::new(move |event| event_log.lock().unwrap().push(event))),
    );

    let window = MinimalSoftwareWindow::new(RepaintBufferType::NewBuffer);
    slint::platform::set_platform(Box::new(FixturePlatform(window.clone()))).unwrap();
    let ui = AppWindow::new().unwrap();
    window.set_size(PhysicalSize::new(1440, 960));
    ui.set_viewport_width(1440.0);
    ui.set_viewport_height(960.0);
    ui.show().unwrap();
    ui.set_setup_required(false);
    ui.set_intro_active(false);
    // Exercise the expanded sidebar and the grid in the unified workspace.
    ui.set_desktop_album_view(1);
    let preferences = UiPreferences::default();
    let layout = Rc::new(RefCell::new(WorkspaceLayout::from_preferences(
        &preferences,
    )));
    let appearance = Rc::new(RefCell::new(normalize_appearance(&preferences.appearance)));
    ui.set_appearance_mode(appearance.borrow().clone().into());
    apply_workspace_layout(&ui, &layout.borrow());
    sync_ui(&ui, &state);
    bind_callbacks(
        &ui,
        Arc::clone(&state),
        Arc::new(controller),
        WindowCallbackContext {
            workspace_layout: layout,
            appearance,
            custom_window_state: CustomWindowState::from_preferences(&preferences),
            diagnostics: UiWindowDiagnostics {
                maximize_guard: MaximizeGuard::new(false),
                ui_debug_log: None,
            },
            interface_restore_pending_restart: Arc::new(AtomicBool::new(false)),
            last_preferences: Rc::new(RefCell::new(preferences)),
        },
    );

    for (from_album_card, direct_musicbrainz) in
        [(false, false), (false, true), (true, false), (true, true)]
    {
        events.lock().unwrap().clear();
        ui.set_editing_album_key(SharedString::default());
        ui.invoke_select_none();
        assert_eq!(ui.get_library_rows().row_count(), 0);
        ui.invoke_select_all();
        ui.invoke_library_row_activated(ARTIST.into(), false);
        if from_album_card {
            let albums = ui.get_artist_overview_albums();
            assert!((0..albums.row_count()).any(|i| albums.row_data(i).unwrap().key == album_key));
            ui.invoke_artist_overview_album_selected(SharedString::from(&album_key));
        } else {
            let rows = ui.get_library_rows();
            assert!((0..rows.row_count()).any(|i| {
                rows.row_data(i)
                    .is_some_and(|row| row.kind == "album-child" && row.key == album_key)
            }));
            ui.invoke_library_row_activated(SharedString::from(&album_key), false);
        }
        // Exercise manual toolbar launch independently of missing-cover discovery.
        ui.set_editing_album_key(SharedString::from(&album_key));
        assert!(ui.get_can_launch());
        assert_eq!(ui.get_selected_count(), 1);
        assert_eq!(ui.get_current_album(), ALBUM);
        assert!(!ui.get_compilation_report_visible());

        let mut pixels = vec![Rgb8Pixel::default(); 1440 * 960];
        window.draw_if_needed(|renderer| {
            renderer.render(&mut pixels, 1440);
        });
        // Click the right-hand Find Images and MusicBrainz controls at 100% scale.
        // Derive the button centers from the usable width so sidebar changes
        // cannot move a test click into an unrelated action.
        assert!(ui.get_album_screen());
        let panel = ((1440.0 - ui.get_media_pane_width() - 20.0) * 0.43).clamp(335.0, 640.0);
        let position = LogicalPosition::new(
            1440.0 - 18.0 - panel * if direct_musicbrainz { 0.5 } else { 0.82 },
            247.0,
        );
        window.dispatch_event(WindowEvent::PointerMoved { position });
        window.dispatch_event(WindowEvent::PointerPressed {
            position,
            button: PointerEventButton::Left,
        });
        window.dispatch_event(WindowEvent::PointerReleased {
            position,
            button: PointerEventButton::Left,
        });

        wait_for_notice(&notices, &events, |notice| {
            matches!(notice, ControllerNotice::RunFinished)
        });
        sync_ui(&ui, &state);
        assert_eq!(ui.get_operation_result(), "Review finished · 0 completed · 1 skipped");
        assert!(!ui.get_awaiting_musicbrainz());
        let app = state.lock().unwrap();
        assert_eq!(app.phase, RunPhase::Idle);
        assert_eq!(app.run_completed, 0);
        assert_eq!(app.run_skipped, 1);
        drop(app);
        let log = events.lock().unwrap();
        let targets: Vec<_> = log
            .iter()
            .filter(|event| event.starts_with("processing-target-start"))
            .collect();
        assert_eq!(targets.len(), 1, "{log:#?}");
        assert!(targets[0].contains(&album_key));
        assert!(
            log.iter().any(|event| event.contains("name=\"album_skipped\"")),
            "{log:#?}"
        );
        assert!(!targets[0].contains("01.wav"));
        assert!(!log.iter().any(|event| event.contains("name=\"compilation_track_started\"")));
        assert!(targets[0].contains(&serde_json::to_string(&album_path).unwrap()));
        assert!(log.iter().any(|event| event.starts_with(
            "processing-finished cancelled=false selection_changed=false completed=0 "
        )));
        assert!(
            !log.iter()
                .any(|event| event.contains("Scope Sentinel Album"))
        );
    }

    for (file, previous) in files.iter().zip(before) {
        assert_eq!(fs::read(file).unwrap(), previous, "{}", file.display());
    }
}

fn wait_for_notice(
    notices: &mpsc::Receiver<ControllerNotice>,
    events: &Mutex<Vec<String>>,
    mut matches: impl FnMut(ControllerNotice) -> bool,
) {
    let start = Instant::now();
    while let Some(remaining) = Duration::from_secs(20).checked_sub(start.elapsed()) {
        match notices.recv_timeout(remaining) {
            Ok(notice) if matches(notice.clone()) => return,
            Ok(_) => {}
            Err(_) => break,
        }
    }
    panic!(
        "Expected a processing transition. Events: {:#?}",
        events.lock().unwrap()
    );
}

fn write_album(music: &Path, title: &str, tracks: u32) -> Vec<PathBuf> {
    let album = music.join(ARTIST).join(title);
    fs::create_dir_all(&album).unwrap();
    // RIFF/WAVE, mono 16-bit PCM at 8 kHz, with 100 ms of silent samples.
    let mut wav = b"RIFF\x64\x06\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00\x40\x1f\x00\x00\x80\x3e\x00\x00\x02\x00\x10\x00data\x40\x06\x00\x00".to_vec();
    wav.resize(wav.len() + 1600, 0);
    (1..=tracks)
        .map(|number| {
            let path = album.join(format!("{number:02}.wav"));
            fs::write(&path, &wav).unwrap();
            let mut tag = Id3v2Tag::new();
            tag.set_artist(ARTIST.into());
            tag.set_album(title.into());
            tag.set_title(format!("Fixture Track {number:02}"));
            tag.set_track(number);
            tag.save_to_path(&path, WriteOptions::default()).unwrap();
            path
        })
        .collect()
}
