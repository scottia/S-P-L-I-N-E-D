use super::*;
use slint::platform::software_renderer::{MinimalSoftwareWindow, RepaintBufferType};
use slint::platform::{EventLoopProxy, Platform, PlatformError, WindowAdapter};
use slint::{ComponentHandle, EventLoopError, PhysicalSize, Rgb8Pixel};
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpListener, TcpStream};
use std::sync::mpsc;

#[path = "artist_overview_bench.rs"]
mod benchmark;

type GuiEvent = Box<dyn FnOnce() + Send>;
pub(super) static ALBUM_DISCOVERY: AtomicU64 = AtomicU64::new(0);
pub(super) static ARTIST_DISCOVERY: AtomicU64 = AtomicU64::new(0);
pub(super) static ROW_MODELS: AtomicU64 = AtomicU64::new(0);

struct TestPlatform(Rc<MinimalSoftwareWindow>, mpsc::Sender<GuiEvent>);

struct EventProxy(mpsc::Sender<GuiEvent>);

impl EventLoopProxy for EventProxy {
    fn quit_event_loop(&self) -> Result<(), EventLoopError> {
        Ok(())
    }

    fn invoke_from_event_loop(&self, event: GuiEvent) -> Result<(), EventLoopError> {
        self.0
            .send(event)
            .map_err(|_| EventLoopError::EventLoopTerminated)
    }
}

impl Platform for TestPlatform {
    fn create_window_adapter(&self) -> Result<Rc<dyn WindowAdapter>, PlatformError> {
        Ok(self.0.clone())
    }

    fn new_event_loop_proxy(&self) -> Option<Box<dyn EventLoopProxy>> {
        Some(Box::new(EventProxy(self.1.clone())))
    }
}

const ARTIST: &str = "50 Cent";
const MBID: &str = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const BIOGRAPHY: &str = "In 2003, the scene was in transition. Carefully written albums, production techniques, and memorable collaborations reached listeners around the world. A second sentence establishes the punctuation.\nThe next paragraph retains accents such as Beyoncé, and is long enough to test justified words, spacing, and the clickable expansion at a narrow window width.";
const PORTRAIT: [u8; 3] = [214, 26, 29];
const BANNER: [u8; 3] = [38, 134, 53];
const PROVIDER_PORTRAIT: [u8; 3] = [39, 51, 230];

struct Provider {
    address: SocketAddr,
    requests: Arc<AtomicU64>,
    online: Arc<AtomicBool>,
    restored: Arc<AtomicBool>,
    stop: Arc<AtomicBool>,
    worker: Option<std::thread::JoinHandle<()>>,
}

impl Provider {
    fn start() -> Self {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let address = listener.local_addr().unwrap();
        let online = Arc::new(AtomicBool::new(true));
        let restored = Arc::new(AtomicBool::new(false));
        let stop = Arc::new(AtomicBool::new(false));
        let requests = Arc::new(AtomicU64::new(0));
        let worker_requests = Arc::clone(&requests);
        let flags = (online.clone(), restored.clone(), stop.clone());
        let worker = std::thread::spawn(move || {
            for mut stream in listener.incoming().map_while(Result::ok) {
                if flags.2.load(Ordering::SeqCst) {
                    break;
                }
                stream
                    .set_read_timeout(Some(Duration::from_secs(1)))
                    .unwrap();
                let mut request = Vec::new();
                while !request.ends_with(b"\r\n\r\n") && request.len() < 8192 {
                    let mut byte = [0];
                    if stream.read_exact(&mut byte).is_err() {
                        break;
                    }
                    request.push(byte[0]);
                }
                let method = std::str::from_utf8(&request)
                    .unwrap_or_default()
                    .split("/rest/")
                    .nth(1)
                    .unwrap_or("")
                    .split('.')
                    .next()
                    .unwrap_or("");
                worker_requests.fetch_add(1, Ordering::Relaxed);
                let artist = serde_json::json!({"id":"artist", "name":ARTIST, "musicBrainzId": MBID, "coverArt":"provider-portrait"});
                let biography = if flags.1.load(Ordering::SeqCst) {
                    format!("Restored. {BIOGRAPHY}")
                } else {
                    BIOGRAPHY.into()
                };
                let body = match method {
                    "getArtists" => serde_json::json!({"artists":{"index":[{"artist":[artist]}]}}),
                    "getArtistInfo2" => {
                        serde_json::json!({"artistInfo2":{"biography":biography, "musicBrainzId":MBID}})
                    }
                    "getAlbumList2" => serde_json::json!({"albumList2":{"album":[]}}),
                    "getArtist" => serde_json::json!({"artist":artist}),
                    "search3" => serde_json::json!({"searchResult3":{"song":[]}}),
                    "getTopSongs" => serde_json::json!({"topSongs":{"song":[]}}),
                    _ => serde_json::json!({}),
                };
                let mut body = body.as_object().unwrap().clone();
                body.insert("status".into(), "ok".into());
                let json =
                    serde_json::to_vec(&serde_json::json!({"subsonic-response":body})).unwrap();
                let (status, json) = if flags.0.load(Ordering::SeqCst) {
                    ("200 OK", json.as_slice())
                } else {
                    ("503 Unavailable", &[][..])
                };
                let _ = write!(
                    stream,
                    "HTTP/1.1 {status}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
                    json.len()
                );
                let _ = stream.write_all(json);
            }
        });
        Self {
            address,
            requests,
            online,
            restored,
            stop,
            worker: Some(worker),
        }
    }

    fn url(&self) -> String {
        format!("http://{}", self.address)
    }
}

impl Drop for Provider {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::SeqCst);
        let _ = TcpStream::connect(self.address);
        self.worker.take().unwrap().join().unwrap();
    }
}

fn open_overview(config: &Config, album: &Path) -> (AppWindow, Arc<Mutex<ApplicationState>>) {
    let cover = album.join("cover.png");
    let covered = cover.is_file();
    let album: splined_core::media_database::MediaAlbumSnapshot = serde_json::from_value(serde_json::json!({
        "album_key":"fixture-release", "artist":ARTIST, "tagged_artist":ARTIST, "title":"Fixture Album",
        "path":album.to_string_lossy(), "representative_file":"", "status":"incomplete",
        "compilation":false, "compilation_track_art_eligible":false, "compilation_tracks":[],
        "track_count":1, "release_year":"2003", "artist_mbid":MBID, "album_mbid":"bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        "release_group_mbid":"", "has_local_artwork":covered, "local_artwork_files":[],
        "cover_path":if covered {cover.to_string_lossy().into_owned()} else {String::new()},
        "cover_name":if covered {"cover.png"} else {""}, "cover_format":if covered {"PNG"} else {""},
        "cover_width":if covered {128} else {0}, "cover_height":if covered {128} else {0},
        "root_files":1, "cover_files":if covered {1} else {0}
    })).unwrap();
    open_overview_with_albums(config, vec![album])
}

fn open_overview_with_albums(
    config: &Config,
    albums: Vec<splined_core::media_database::MediaAlbumSnapshot>,
) -> (AppWindow, Arc<Mutex<ApplicationState>>) {
    let root = config.library.music_library.clone();
    let snapshot = MediaSnapshot {
        schema_version: splined_core::media_database::SCHEMA_VERSION,
        database_path: config.scan.cache_dir.clone(),
        canonical_root: root.clone(),
        local_root: root,
        albums,
        artist_catalog: None,
    };
    let state = Arc::new(Mutex::new(
        ApplicationState::new(config.clone(), snapshot).unwrap(),
    ));
    let (controller, _) = ScanController::new(state.clone());
    let ui = AppWindow::new().unwrap();
    bind_biography_text_callbacks(&ui);
    let preferences = UiPreferences::default();
    let layout = Rc::new(RefCell::new(WorkspaceLayout::from_preferences(
        &preferences,
    )));
    apply_workspace_layout(&ui, &layout.borrow());
    bind_callbacks(
        &ui,
        state.clone(),
        Arc::new(controller),
        WindowCallbackContext {
            workspace_layout: layout,
            appearance: Rc::new(RefCell::new("Default".into())),
            custom_window_state: CustomWindowState::from_preferences(&preferences),
            diagnostics: UiWindowDiagnostics {
                maximize_guard: MaximizeGuard::new(false),
                ui_debug_log: None,
            },
            interface_restore_pending_restart: Arc::new(AtomicBool::new(false)),
            last_preferences: Rc::new(RefCell::new(preferences)),
        },
    );
    ui.set_setup_required(false);
    sync_ui(&ui, &state);
    ui.show().unwrap();
    (ui, state)
}

fn wait_for(events: &mpsc::Receiver<GuiEvent>, mut ready: impl FnMut() -> bool) {
    let deadline = Instant::now() + Duration::from_secs(42);
    while !ready() {
        assert!(
            Instant::now() < deadline,
            "Artist Overview fixture did not reach the expected state"
        );
        slint::platform::update_timers_and_animations();
        if let Ok(event) = events.recv_timeout(Duration::from_millis(15)) {
            event();
        }
    }
}

#[test]
fn windows_artist_banner_samples_the_viewport_at_its_monitor_dpi() {
        if !in_gui_fixture_process("windows_artist_banner_samples_the_viewport_at_its_monitor_dpi") { return; }
    use slint::platform::WindowEvent;

    let fixture = tempfile::tempdir().unwrap();
    let path = fixture.path().join("banner.png");
    let lines = image::RgbaImage::from_fn(1920, 900, |x, _| {
        let shade = if x % 2 == 0 { 10 } else { 240 };
        image::Rgba([shade, shade, shade, 255])
    });
    lines.save(&path).unwrap();
    let original = fs::read(&path).unwrap();

    let window = MinimalSoftwareWindow::new(RepaintBufferType::NewBuffer);
    let (sender, events) = mpsc::channel();
    slint::platform::set_platform(Box::new(TestPlatform(window.clone(), sender))).unwrap();
    let ui = AppWindow::new().unwrap();
    artist_banner_display::bind(&ui);
    ui.set_setup_required(false);
    ui.set_artist_overview_active(true);
    ui.set_overview_mode("Artist".into());
    ui.set_artist_overview_banner_path(path.to_string_lossy().as_ref().into());
    ui.set_artist_overview_banner(slint::Image::load_from_path(&path).unwrap());
    ui.show().unwrap();

    let paint = |width, height| {
        window.draw_if_needed(|renderer| {
            let mut pixels = vec![Rgb8Pixel::default(); width * height];
            renderer.render(&mut pixels, width);
        });
    };
    window.set_size(PhysicalSize::new(1680, 1080));
    wait_for(&events, || {
        paint(1680, 1080);
        ui.get_sampled_overview_banner().size().width > 0
    });
    let overview = ui.get_sampled_overview_banner();
    let centered = overview.to_rgba8().unwrap();
    assert!(centered.as_slice().iter().filter(|pixel| (35..215).contains(&pixel.r)).count() > 1000);
    assert!(centered.as_slice().iter().all(|pixel| pixel.a == 255));

    window.dispatch_event(WindowEvent::ScaleFactorChanged { scale_factor: 1.25 });
    window.set_size(PhysicalSize::new(2100, 1350));
    wait_for(&events, || {
        paint(2100, 1350);
        ui.get_sampled_overview_banner().size().width > overview.size().width * 6 / 5
    });
    let high_dpi = ui.get_sampled_overview_banner().size();
    assert!(high_dpi.width.abs_diff(overview.size().width * 5 / 4) <= 2);
    assert!(high_dpi.height.abs_diff(overview.size().height * 5 / 4) <= 2);
    assert_eq!(ui.get_display_scale_percent(), 100);

    ui.set_artist_artwork_mode(true);
    ui.set_artist_banner_radio_active(true);
    ui.set_artist_banner_preview_rendered(true);
    ui.set_artist_banner_preview_path(path.to_string_lossy().as_ref().into());
    ui.set_artist_banner_preview(slint::Image::load_from_path(&path).unwrap());
    ui.set_workspace_mode(2);
    wait_for(&events, || {
        paint(2100, 1350);
        ui.get_sampled_enhancement_banner().size().width > 0
            && ui.get_sampled_selected_banner().size().width > 0
    });
    assert_eq!(fs::read(&path).unwrap(), original);
}

fn assert_artwork(ui: &AppWindow) {
    let source_rows = ui.get_source_rows();
    let local = (0..source_rows.row_count())
        .filter_map(|row| source_rows.row_data(row))
        .find(|source| source.name == "local")
        .unwrap();
    assert_eq!(local.artist_count, 2);
    assert_eq!(ui.get_candidate_rows().row_count(), 2);
    let portrait = ui.get_artist_overview_artwork().to_rgba8().unwrap();
    let banner = ui.get_artist_overview_banner().to_rgba8().unwrap();
    let center = portrait.width() as usize * (portrait.height() as usize / 2)
        + portrait.width() as usize / 2;
    let pixel = portrait.as_slice()[center];
    assert_eq!(
        [pixel.r, pixel.g, pixel.b, pixel.a],
        [PORTRAIT[0], PORTRAIT[1], PORTRAIT[2], 255]
    );
    assert_eq!(portrait.as_slice()[0].a, 0);
    assert_eq!(banner.as_bytes()[..3], BANNER);
    assert_eq!(ui.get_selected_artwork_source(), "Local");
    assert_eq!(ui.get_selected_artwork_dimensions(), "128 × 128");
}

fn wait_for_local_artist_thumbnail(ui: &AppWindow, events: &mpsc::Receiver<GuiEvent>) {
    ui.invoke_library_thumbnail_needed(ARTIST.into(), "artist".into());
    wait_for(events, || {
        let rows = ui.get_library_rows();
        (0..rows.row_count()).filter_map(|index| rows.row_data(index)).any(|row| {
            if row.key != ARTIST || row.kind != "artist" {
                return false;
            }
            row.artwork.to_rgba8().is_some_and(|image| {
                let center = (image.height() as usize / 2) * image.width() as usize
                    + image.width() as usize / 2;
                image.as_slice().get(center).is_some_and(|pixel| [pixel.r, pixel.g, pixel.b] == PORTRAIT)
            })
        })
    });
}

fn fixture_config(root: &Path) -> (Config, splined_core::storage::Storage) {
    let storage = splined_core::storage::Storage::new(root.join("v4_common")).unwrap();
    let mut config = Config::default();
    config.apply_storage(&storage);
    config.library.music_library = root.join("music").to_string_lossy().into_owned();
    (config, storage)
}

#[test]
fn windows_startup_window_centers_in_the_launch_monitor_work_area() {
    use windows::Win32::Foundation::RECT;
    use windows::Win32::UI::HiDpi::AdjustWindowRectExForDpi;
    use windows::Win32::UI::WindowsAndMessaging::{WINDOW_EX_STYLE, WS_OVERLAPPEDWINDOW};

    let work = RECT { left: -1600, top: 48, right: 0, bottom: 948 };
    let size = PhysicalSize::new(950, 538);
    let dpi = 120;
    let position = startup_window_position(work, size, dpi);
    let mut frame = RECT { left: 0, top: 0, right: size.width as i32, bottom: size.height as i32 };
    unsafe { AdjustWindowRectExForDpi(&mut frame, WS_OVERLAPPEDWINDOW, false, WINDOW_EX_STYLE(0), dpi) }.unwrap();
    let right = position.x + frame.right - frame.left;
    let bottom = position.y + frame.bottom - frame.top;
    assert!(((position.x - work.left) - (work.right - right)).abs() <= 1);
    assert!(((position.y - work.top) - (work.bottom - bottom)).abs() <= 1);
    assert_eq!(startup_window_position(work, PhysicalSize::new(1800, 950), dpi),
               slint::PhysicalPosition::new(work.left, work.top));
}

fn in_gui_fixture_process(test: &str) -> bool {
    isolated_gui_fixture(&format!("artist_overview_render_tests::{test}"))
}

pub(super) fn isolated_gui_fixture(test: &str) -> bool {
    // Each GUI fixture needs its own Slint platform instance.
    const CHILD: &str = "SPLINED_NATIVE_GUI_FIXTURE";
    if std::env::var(CHILD).is_ok_and(|name| name == test) {
        return true;
    }
    let result = std::process::Command::new(std::env::current_exe().unwrap())
        .args(["--exact", test, "--test-threads=1"])
        .env(CHILD, test)
        .env_remove(splined_core::storage::ROOT_ENV)
        .output()
        .unwrap();
    let output = String::from_utf8_lossy(&result.stdout);
    assert!(result.status.success() && output.contains("1 passed"), "{output}");
    false
}

#[test]
fn windows_setup_keeps_library_and_local_sqlite_controls_available_after_portable_settings() {
    if !in_gui_fixture_process(
        "windows_setup_keeps_library_and_local_sqlite_controls_available_after_portable_settings",
    ) {
        return;
    }
    use slint::LogicalPosition;
    use slint::platform::{PointerEventButton, WindowEvent};

    let (sender, events) = mpsc::channel();
    let window = MinimalSoftwareWindow::new(RepaintBufferType::NewBuffer);
    slint::platform::set_platform(Box::new(TestPlatform(window.clone(), sender))).unwrap();
    let fixture = tempfile::tempdir().unwrap();
    let storage = splined_core::storage::Storage::new(fixture.path().join("v4_common")).unwrap();
    let mut draft = Config::default();
    draft.library.music_library.clear();
    draft.apply_storage(&storage);
    let archive = fixture.path().join("settings.spl");
    let exported = splined_core::media_classification_settings::export_spl(
        &draft,
        splined_core::media_classification_settings::portable_interface(&UiPreferences::default()).unwrap(),
    ).unwrap();
    fs::write(&archive, exported).unwrap();
    let (ui, _state) = open_overview_with_albums(&draft, Vec::new());
    ui.set_setup_required(true);
    ui.set_page_index(3);
    set_settings_ui(&ui, &draft);
    let logs = fixture.path().join("Setup Logs");
    ui.set_settings_log_dir(logs.to_string_lossy().into_owned().into());
    ui.set_restore_path(archive.to_string_lossy().into_owned().into());
    ui.invoke_load_setup_settings_file();
    wait_for(&events, || !ui.get_setup_saving());
    assert_eq!(ui.get_setup_progress_phase(), "Settings loaded");
    assert_eq!(Path::new(ui.get_setup_loaded_archive_path().as_str()), archive);
    assert_eq!(Path::new(ui.get_settings_log_dir().as_str()), logs);

    ui.set_settings_database_dir(r"\\server\media\v4_common\_db\sqlite".into());
    assert!(!ui.get_setup_ready());
    assert!(ui.get_settings_music_library().is_empty());
    ui.invoke_use_launch_database();
    assert_eq!(
        Path::new(ui.get_settings_database_dir().as_str()),
        splined_core::portable::state_root().unwrap().join("v4_common/_db/sqlite"),
    );

    let browsed = Rc::new(RefCell::new(std::collections::HashSet::new()));
    let clicked = Rc::clone(&browsed);
    ui.on_browse_setting_directory(move |target| {
        clicked.borrow_mut().insert(target.to_string());
    });
    // Fit the entire scrollable Setup form, including the last two folder fields.
    const HEIGHT: u32 = 2400;
    window.set_size(PhysicalSize::new(1600, HEIGHT));
    ui.show().unwrap();
    window.draw_if_needed(|renderer| {
        renderer.render(&mut vec![Rgb8Pixel::default(); 1600 * HEIGHT as usize], 1600);
    });
    let click = |x: f32, y: f32| {
        let position = LogicalPosition::new(x, y);
        ui.window().dispatch_event(WindowEvent::PointerMoved { position });
        ui.window().dispatch_event(WindowEvent::PointerPressed {
            position, button: PointerEventButton::Left,
        });
        ui.window().dispatch_event(WindowEvent::PointerReleased {
            position, button: PointerEventButton::Left,
        });
    };

    for y in (365..HEIGHT).step_by(10) {
        click(1438.0, y as f32);
        if browsed.borrow().contains("credentials") { break; }
    }
    for target in ["music", "database", "artist-art", "temporary", "logs", "credentials"] {
        assert!(browsed.borrow().contains(target), "{target} Browse is unreachable. Reached {:?}", browsed.borrow());
    }
    assert!(ui.get_settings_music_library().is_empty());
    assert!(!storage.path("sqlite").join("workspace-v4.sqlite").exists());
    ui.set_settings_configuration_dir(storage.root().to_string_lossy().as_ref().into());
    ui.set_settings_music_library(fixture.path().to_string_lossy().as_ref().into());
    assert!(ui.get_setup_ready(), "A mapped root must not block saving a Windows-only catalog");
}

#[test]
fn windows_setup_browsing_existing_configuration_populates_saved_paths_and_sqlite_options() {
    if !in_gui_fixture_process(
        "windows_setup_browsing_existing_configuration_populates_saved_paths_and_sqlite_options",
    ) {
        return;
    }
    let (sender, events) = mpsc::channel();
    let window = MinimalSoftwareWindow::new(RepaintBufferType::NewBuffer);
    slint::platform::set_platform(Box::new(TestPlatform(window, sender))).unwrap();
    let ui = AppWindow::new().unwrap();
    ui.set_setup_required(true);
    let fixture = tempfile::tempdir().unwrap();
    let storage = splined_core::storage::Storage::new(fixture.path().join("v4_common")).unwrap();
    let music = fixture.path().join("Music");
    fs::create_dir_all(&music).unwrap();
    let logs = fixture.path().join("Custom Logs");
    let mut config = Config::default();
    config.library.music_library = splined_core::portable::display_path(&music);
    config.windows_directories.logs = splined_core::portable::display_path(&logs);
    config.apply_storage(&storage);

    let config_directory = storage.path("config_windows");
    fs::create_dir_all(&config_directory).unwrap();
    let config_path = config_directory.join("workspace.toml");
    let original = toml::to_string_pretty(&config).unwrap();
    fs::write(&config_path, &original).unwrap();

    let draft = Arc::new(Mutex::new(Config::default()));
    bind_setup_storage_selection(&ui, Arc::clone(&draft));
    assert!(ui.get_settings_music_library().is_empty());
    ui.invoke_setup_storage_edited(config_directory.to_string_lossy().into_owned().into(), true);
    wait_for(&events, || ui.get_setup_progress_phase() == "Existing configuration loaded");

    assert_eq!(Path::new(ui.get_settings_configuration_dir().as_str()), storage.root());
    assert_eq!(Path::new(ui.get_settings_music_library().as_str()), music);
    assert_eq!(Path::new(ui.get_settings_log_dir().as_str()), logs);
    assert_eq!(Path::new(ui.get_settings_database_dir().as_str()), storage.path("sqlite"));

    let new_logs = fixture.path().join("New Logs");
    ui.set_settings_log_dir(new_logs.to_string_lossy().into_owned().into());
    let mut edited = draft.lock().unwrap().clone();
    apply_settings_ui(&ui, &mut edited, &storage).unwrap();
    assert_eq!(Path::new(&edited.scan.log_dir), new_logs);

    let local = fixture.path().join("Launch folder/v4_common/_db/sqlite");
    let scratch = fixture.path().join("Scratch");
    let credentials = fixture.path().join("Credentials");
    ui.set_settings_database_dir(local.to_string_lossy().into_owned().into());
    ui.set_settings_temporary_cache_dir(scratch.to_string_lossy().into_owned().into());
    ui.set_settings_credential_dir(credentials.to_string_lossy().into_owned().into());
    let other = splined_core::storage::Storage::new(fixture.path().join("Share/v4_common")).unwrap();
    ui.invoke_setup_storage_edited("partial".into(), false);
    ui.invoke_setup_storage_edited(other.root().to_string_lossy().into_owned().into(), true);
    assert_eq!(Path::new(ui.get_settings_shared_artist_art_dir().as_str()), other.path("artist_art"));
    apply_settings_ui(&ui, &mut edited, &other).unwrap();
    assert_eq!(Path::new(&edited.scan.log_dir), new_logs);
    assert_eq!(Path::new(&edited.scan.cache_dir), local);
    assert_eq!(Path::new(&edited.scan.temporary_cache_dir), scratch);
    assert_eq!(Path::new(&edited.credentials.credential_dir), credentials);

    ui.set_setup_required(false);
    set_settings_ui(&ui, &edited);
    apply_settings_section_ui(&ui, &mut edited, "Library").unwrap();
    apply_settings_section_ui(&ui, &mut edited, "Connections").unwrap();
    assert_eq!(Path::new(&edited.scan.cache_dir), local);
    assert_eq!(Path::new(&edited.scan.temporary_cache_dir), scratch);
    assert_eq!(Path::new(&edited.credentials.credential_dir), credentials);
    ui.set_settings_database_dir(other.path("sqlite").to_string_lossy().into_owned().into());
    apply_settings_section_ui(&ui, &mut edited, "Library").unwrap();
    assert!(edited.windows_directories.database.is_empty());
    assert_eq!(Path::new(&edited.scan.cache_dir), other.path("sqlite"));
    assert_eq!(fs::read_to_string(config_path).unwrap(), original);
    assert!(!storage.path("sqlite").join("workspace-v4.sqlite").exists());
}


#[test]
fn artist_count_cycles_album_views_only_in_artists() {
    if !in_gui_fixture_process("artist_count_cycles_album_views_only_in_artists") {
        return;
    }
    use slint::platform::{PointerEventButton, WindowEvent};
    use splined_core::application::ArtistAlbumView;
    let window = MinimalSoftwareWindow::new(RepaintBufferType::NewBuffer);
    let (sender, _) = mpsc::channel();
    slint::platform::set_platform(Box::new(TestPlatform(window.clone(), sender))).unwrap();
    let ui = AppWindow::new().unwrap();
    ui.set_setup_required(false);
    ui.set_media_pane_width(300.);
    let view = Rc::new(std::cell::Cell::new(ArtistAlbumView::default()));
    let current = view.clone();
    ui.on_cycle_artist_albums(move || current.set(current.get().next()));
    let (width, height) = (1500, 900);
    window.set_size(PhysicalSize::new(width, height));
    ui.show().unwrap();
    let render = |count| {
        ui.set_artist_inventory_count(count);
        let mut pixels = vec![Rgb8Pixel::default(); (width * height) as usize];
        window.request_redraw();
        assert!(window.draw_if_needed(|renderer| {
            renderer.render(&mut pixels, width as usize);
        }));
        pixels
    };
    // Locate the actual digits so the test follows the layout and system font.
    let before = render(5381);
    let after = render(5387);
    let digit = before.iter().zip(&after).position(|(a, b)| a != b).unwrap() as u32;
    let x = (digit % width) as f32;
    let y = (digit / width) as f32;
    assert!(x > 240. && x < 300., "Count should be right aligned at {x}, {y}");
    let click = |x| {
        let position = slint::LogicalPosition::new(x, y);
        ui.window().dispatch_event(WindowEvent::PointerMoved { position });
        ui.window().dispatch_event(WindowEvent::PointerPressed { position, button: PointerEventButton::Left });
        ui.window().dispatch_event(WindowEvent::PointerReleased { position, button: PointerEventButton::Left });
    };
    click(x - 90.);
    assert_eq!(view.get(), ArtistAlbumView::Collapsed);
    for next in [ArtistAlbumView::Expanded, ArtistAlbumView::Nonempty, ArtistAlbumView::Collapsed] {
        ui.set_artist_album_action(view.get().action().into());
        click(x);
        assert_eq!(view.get(), next);
    }
    ui.set_library_view_label("V/A OST".into());
    ui.set_album_inventory_count(3896);
    click(x);
    assert_eq!(view.get(), ArtistAlbumView::Collapsed);
    ui.set_show_tracks(true);
    ui.set_fallback_inventory_count(1000);
    click(x);
    assert_eq!(view.get(), ArtistAlbumView::Collapsed);
}

#[test]
fn windows_settings_source_card_click_loads_provider_policy() {
    if !in_gui_fixture_process("windows_settings_source_card_click_loads_provider_policy") {
        return;
    }
    use slint::LogicalPosition;
    use slint::platform::{PointerEventButton, WindowEvent};
    let window = MinimalSoftwareWindow::new(RepaintBufferType::NewBuffer);
    let (sender, _) = mpsc::channel();
    slint::platform::set_platform(Box::new(TestPlatform(window.clone(), sender))).unwrap();
    let ui = AppWindow::new().unwrap();
    ui.set_setup_required(false);
    ui.set_settings_section("Sources".into());
    ui.set_page_index(1);
    ui.set_settings_policy_source("itunes".into());
    ui.set_settings_source_rows(model(vec![UiSourceRow {
        name: "navidrome".into(),
        label: "Navidrome".into(),
        enabled: true,
        ..Default::default()
    }]));
    ui.on_make_source_drag_data(|source| slint::DataTransfer::from(source));
    let mut config = Config::default();
    config.source_policies.entry("navidrome".into()).or_default().minimum_width = Some(1777);
    let weak = ui.as_weak();
    ui.on_load_source_policy(move |source| {
        set_source_policy_ui(&weak.upgrade().unwrap(), &config, source.as_str());
    });
    window.set_size(PhysicalSize::new(1700, 1100));
    ui.show().unwrap();
    for y in (310..451).step_by(20) {
        let position = LogicalPosition::new(300.0, y as f32);
        ui.window().dispatch_event(WindowEvent::PointerMoved { position });
        ui.window().dispatch_event(WindowEvent::PointerPressed { position, button: PointerEventButton::Left });
        ui.window().dispatch_event(WindowEvent::PointerReleased { position, button: PointerEventButton::Left });
        if ui.get_settings_policy_source() == "navidrome" {
            break;
        }
    }
    assert_eq!(ui.get_settings_policy_source().as_str(), "navidrome");
    assert_eq!(ui.get_settings_policy_minimum_width().as_str(), "1777");
}

#[test]
fn windows_settings_enhancement_resets_and_apply_keep_the_preview_in_place() {
    if !in_gui_fixture_process(
        "windows_settings_enhancement_resets_and_apply_keep_the_preview_in_place",
    ) {
        return;
    }
    use slint::LogicalPosition;
    use slint::platform::{PointerEventButton, WindowEvent};

    let window = MinimalSoftwareWindow::new(RepaintBufferType::NewBuffer);
    let (sender, _) = mpsc::channel();
    slint::platform::set_platform(Box::new(TestPlatform(window.clone(), sender))).unwrap();
    let ui = AppWindow::new().unwrap();
    let root = tempfile::tempdir().unwrap();
    let (config, _) = fixture_config(root.path());
    let app = Rc::new(
        ApplicationState::new(
            config,
            MediaSnapshot {
                artist_catalog: None,
                schema_version: splined_core::media_database::SCHEMA_VERSION,
                database_path: String::new(),
                canonical_root: String::new(),
                local_root: String::new(),
                albums: Vec::new(),
            },
        )
        .unwrap(),
    );
    ui.set_setup_required(false);
    ui.set_page_index(1);
    ui.set_settings_section("Enhancement".into());
    ui.global::<AppTheme>().set_appearance("Dark".into());
    ui.set_adjustment_preset_rows(model(
        app.adjustment_presets
            .iter()
            .enumerate()
            .map(|(index, preset)| UiAdjustmentPresetRow {
                index: index as i32,
                name: preset.name.as_str().into(),
                ..Default::default()
            })
            .collect(),
    ));
    let weak = ui.as_weak();
    let reset_app = Rc::clone(&app);
    ui.on_settings_preset_reset(move |factory| {
        reset_settings_preset(&weak.upgrade().unwrap(), &reset_app, factory)
    });
    let weak = ui.as_weak();
    ui.on_settings_preset_apply(move || {
        let ui = weak.upgrade().unwrap();
        let status = if ui.get_settings_preset_status().is_empty() {
            "Could not save the preset."
        } else {
            ""
        };
        ui.set_settings_preset_status(status.into());
    });

    let (width, height) = (1800, 1250);
    window.set_size(PhysicalSize::new(width, height));
    ui.show().unwrap();
    let render = || {
        let mut pixels = vec![Rgb8Pixel::default(); (width * height) as usize];
        window.request_redraw();
        assert!(window.draw_if_needed(|renderer| {
            renderer.render(&mut pixels, width as usize);
        }));
        pixels
    };
    let preview_top = || {
        let pixels = render();
        (350..height)
            .find(|row| {
                let pixel = pixels[(row * width + 315) as usize];
                [pixel.r, pixel.g, pixel.b] == [7, 19, 35]
            })
            .expect("Enhancement preview painted")
    };
    let click = |x, y| {
        let position = LogicalPosition::new(x, y);
        ui.window()
            .dispatch_event(WindowEvent::PointerMoved { position });
        ui.window().dispatch_event(WindowEvent::PointerPressed {
            position,
            button: PointerEventButton::Left,
        });
        ui.window().dispatch_event(WindowEvent::PointerReleased {
            position,
            button: PointerEventButton::Left,
        });
    };

    for index in 1..=4 {
        load_settings_preset(&ui, &app, index);
        let rows = ui.get_settings_enhancement_rows();
        let mut picture = rows.row_data(0).unwrap();
        picture.value = 15;
        rows.set_row_data(0, picture);
        click(580.0, preview_top() as f32 - 20.0);
        assert_eq!(ui.get_settings_preview_preset_index(), index);
        assert_eq!(
            settings_preset_adjustments(&ui, &app.config).slider_values(),
            [0; 11]
        );
    }

    let pixels = render();
    let glyph = (270..310)
        .find_map(|y| {
            (350..390)
                .find(|x| {
                    let pixel = pixels[(y * width + x) as usize];
                    [pixel.r, pixel.g, pixel.b] == [154, 114, 210]
                })
                .map(|x| (x, y))
        })
        .expect("Purple reset arrow painted next to Default");
    click(glyph.0 as f32, glyph.1 as f32);
    assert_eq!(ui.get_settings_preview_preset_index(), 0);
    assert_eq!(
        settings_preset_adjustments(&ui, &app.config).slider_values(),
        [2, 4, 0, 10, -5, -1, -6, 0, 0, 0, 0]
    );
    let before = preview_top();
    click(510.0, before as f32 - 57.0);
    assert_eq!(
        ui.get_settings_preset_status(),
        "Could not save the preset."
    );
    assert_eq!(preview_top(), before);
    click(510.0, before as f32 - 57.0);
    assert!(ui.get_settings_preset_status().is_empty());
    assert_eq!(preview_top(), before);
}

#[test]
fn windows_storage_root_selection_uses_the_selected_workspace_after_close() {
    if !in_gui_fixture_process("windows_storage_root_selection_uses_the_selected_workspace_after_close") {
        return;
    }
    let window = MinimalSoftwareWindow::new(RepaintBufferType::NewBuffer);
    let (sender, events) = mpsc::channel();
    slint::platform::set_platform(Box::new(TestPlatform(window, sender))).unwrap();
    let root = tempfile::tempdir().unwrap();
    let (config, storage) = fixture_config(root.path());
    let album = root.path().join("music").join(ARTIST).join("Fixture Album");
    fs::create_dir_all(&album).unwrap();
    let (ui, _) = open_overview(&config, &album);
    set_settings_ui(&ui, &config);
    let pending = Arc::new(Mutex::new(None));
    bind_settings_storage_root(&ui, Arc::clone(&pending));

    let alternative = splined_core::storage::Storage::new(root.path().join("alternate/v4_common")).unwrap();
    let config_dir = alternative.path("config_windows");
    fs::create_dir_all(&config_dir).unwrap();
    let mut legacy = config.clone();
    legacy.credentials.credential_dir = "credentials".into();
    let config_path = config_dir.join("workspace.toml");
    let text = toml::to_string(&legacy).unwrap();
    fs::write(&config_path, &text).unwrap();
    ui.set_settings_next_storage_root(alternative.root().to_string_lossy().into_owned().into());
    ui.invoke_select_settings_storage_root();
    wait_for(&events, || !ui.get_settings_storage_checking());
    assert_eq!(pending.lock().unwrap().as_ref(), Some(&alternative));
    assert_eq!(Path::new(ui.get_settings_configuration_dir().as_str()), storage.root());
    let selected = splined_core::config::load_config_at_path(&config_path, root.path()).unwrap();
    assert_eq!(Path::new(&selected.credentials.credential_dir), alternative.path("credentials_windows"));
    assert_eq!(fs::read_to_string(&config_path).unwrap(), text);
    assert!(!alternative.path("credentials_windows").exists());
}


#[test]
fn windows_comp_report_preview_enables_selected_artwork_actions() {
    if !in_gui_fixture_process("windows_comp_report_preview_enables_selected_artwork_actions") {
        return;
    }
    let window = MinimalSoftwareWindow::new(RepaintBufferType::NewBuffer);
    let (sender, events) = mpsc::channel();
    slint::platform::set_platform(Box::new(TestPlatform(window, sender))).unwrap();

    let root = tempfile::tempdir().unwrap();
    let (mut config, _) = fixture_config(root.path());
    config.mode = Mode::Write;
    config.output.embedded_thumbnail_size = 300;
    let curated = root.path().join("music").join("Curated");
    let album = curated.join("Fixture Compilation");
    config.library.curated_compilations_path = curated.to_string_lossy().into_owned();
    fs::create_dir_all(&album).unwrap();
    let track = album.join("01 Track.mp3");
    let mut frame = [0; 417];
    frame[..4].copy_from_slice(&[0xff, 0xfb, 0x90, 0x64]);
    fs::write(&track, frame.repeat(8)).unwrap();
    let mut artwork = std::io::Cursor::new(Vec::new());
    image::DynamicImage::new_rgb8(300, 300)
        .write_to(&mut artwork, image::ImageFormat::Png)
        .unwrap();
    replace_embedded_front(&track, artwork.get_ref()).unwrap();

    let album_key = "fixture-compilation";
    let track_path = track.to_string_lossy().into_owned();
    let compiled_album = serde_json::from_value(serde_json::json!({
        "album_key": album_key, "artist": "Various Artists", "tagged_artist": "Various Artists",
        "title": "Fixture Compilation", "path": album, "representative_file": track_path,
        "status": "processed", "compilation": true, "compilation_track_art_eligible": true,
        "compilation_tracks": [{
            "path": track_path, "title": "Track", "artist": ARTIST, "embedded_artwork_recorded": true
        }],
        "track_count": 1, "compilation_completed_tracks": 1, "release_year": "2003",
        "artist_mbid": "", "album_mbid": "", "release_group_mbid": "", "has_local_artwork": false,
        "local_artwork_files": [], "cover_path": "", "cover_name": "", "cover_format": "",
        "cover_width": 0, "cover_height": 0, "root_files": 1, "cover_files": 0
    })).unwrap();
    let (ui, state) = open_overview_with_albums(&config, vec![compiled_album]);
    {
        let mut app = state.lock().unwrap();
        app.intro_dismissed = true;
        app.library.focused_artist = Some(ARTIST.into());
        app.compilation_report_artist = ARTIST.into();
        app.artist_overview_album_keys.insert(album_key.into());
        app.current_album_path = root.path().join("Queued Album").to_string_lossy().into_owned();
        let unrelated_album = app.current_album_path.to_lowercase();
        app.embed_locked_album_paths.insert(unrelated_album);
    }
    sync_ui(&ui, &state);
    ui.invoke_set_compilation_report_preview(true);
    ui.invoke_compilation_report_track_activated(album_key.into(), track_path.as_str().into(), false);
    wait_for(&events, || ui.get_selected_artwork_has_track_preview());
    let assert_preview_actions = || {
        assert!(ui.get_compilation_report_preview_mode());
        assert!(ui.get_selected_artwork_has_track_preview());
        assert!(!ui.get_intro_active());
        assert!(!ui.get_operation_busy());
        assert!(!ui.get_selected_artwork_queue_locked());
        assert_eq!(ui.get_selected_artwork_write_label(), "EMBED Comp");
        assert!(ui.get_selected_artwork_write_ready());
        assert!(!ui.get_selected_artwork_embed_available());
    };
    assert_preview_actions();
    ui.invoke_set_upscale_preview(true);
    wait_for(&events, || ui.get_selected_artwork_thumbnail_ready());
    assert_eq!(ui.get_selected_artwork_dimensions(), "300 × 300");
    assert_eq!(ui.get_selected_artwork_metric(), "cyan");
    assert!(ui.get_selected_artwork_size_comparison());

    sync_ui(&ui, &state);
    assert_preview_actions();

    state.lock().unwrap().embed_locked_album_paths.insert(album.to_string_lossy().to_lowercase());
    sync_ui(&ui, &state);
    assert!(ui.get_selected_artwork_queue_locked());
    assert!(!ui.get_selected_artwork_write_ready());
}

#[test]
fn renders_local_artwork_candidates_and_biography_across_provider_changes() {
        if !in_gui_fixture_process("renders_local_artwork_candidates_and_biography_across_provider_changes") { return; }
    let window = MinimalSoftwareWindow::new(RepaintBufferType::NewBuffer);
    let (sender, events) = mpsc::channel();
    slint::platform::set_platform(Box::new(TestPlatform(window.clone(), sender))).unwrap();
    const REOPEN_FIXTURE: &str = "SPLINED_TEST_OVERVIEW_REOPEN_FIXTURE";
    if let Some(root) = std::env::var_os(REOPEN_FIXTURE) {
        let root = PathBuf::from(root);
        let (config, storage) = fixture_config(&root);
        let album = root.join("music").join("The 50 Cent").join("Fixture Album");
        let (ui, state) = open_overview(&config, &album);
        window.set_size(PhysicalSize::new(1050, 850));
        let seed = std::env::var_os("SPLINED_MATERIALIZED_SEED").is_some();
        let reuse = std::env::var_os("SPLINED_MATERIALIZED_REUSE").is_some();
        let cover_scans = ALBUM_DISCOVERY.load(Ordering::Relaxed);
        let store = OverviewStore::new(storage, ARTIST);
        if store.read().and_then(|profile| profile.card).and_then(|card| card.art).is_some() {
            let artist_scans = ARTIST_DISCOVERY.load(Ordering::Relaxed);
            wait_for_local_artist_thumbnail(&ui, &events);
            assert_eq!(ARTIST_DISCOVERY.load(Ordering::Relaxed), artist_scans);
        }
        ui.invoke_library_row_activated(ARTIST.into(), false);
        wait_for(&events, || {
            (seed || ui.get_artist_overview_biography().contains("In 2003,"))
                && ui.get_candidate_rows().row_count() == 2
                && !state.lock().unwrap().artist_overview_hydrating
        });
        assert_artwork(&ui);
        if reuse {
            assert_eq!(ALBUM_DISCOVERY.load(Ordering::Relaxed), cover_scans);
        }
        assert!(window.draw_if_needed(|renderer| {
            renderer.render(&mut vec![Rgb8Pixel::default(); 1050 * 850], 1050);
        }));
        return;
    }
    let root = tempfile::tempdir().unwrap();
    let music = root.path().join("music");
    // WebGUI accepts this dedicated Artist folder using the existing directory
    // normalization even though the Album tags omit the leading article.
    let artist = music.join("The 50 Cent");
    let album = artist.join("Fixture Album");
    fs::create_dir_all(&album).unwrap();
    let (config, storage) = fixture_config(root.path());
    let provider = Provider::start();
    fs::create_dir_all(storage.path("credentials_windows")).unwrap();
    let credential = splined_core::credential_store::credential_path(&config, "Navidrome").unwrap();
    fs::write(credential, serde_json::json!({
        "server_url":provider.url(), "auth_method":"password", "username":"fixture", "password":"fixture"
    }).to_string()).unwrap();
    fs::create_dir_all(storage.path("navidrome")).unwrap();
    let provider_portrait =
        storage
            .path("navidrome")
            .join(splined_core::storage::navidrome_artwork_filename(
                &provider.url(),
                "provider-portrait",
                192,
            ));
    image::RgbaImage::from_pixel(
        192,
        192,
        image::Rgba([
            PROVIDER_PORTRAIT[0],
            PROVIDER_PORTRAIT[1],
            PROVIDER_PORTRAIT[2],
            255,
        ]),
    )
    .save(&provider_portrait)
    .unwrap();
    let provider_banner =
        storage
            .path("navidrome")
            .join(splined_core::storage::navidrome_artwork_filename(
                &provider.url(),
                "provider-banner",
                1500,
            ));
    image::RgbaImage::from_pixel(140, 60, image::Rgba([140, 62, 230, 255]))
        .save(&provider_banner)
        .unwrap();
    image::RgbImage::from_pixel(128, 128, image::Rgb(PORTRAIT))
        .save(artist.join("artist.png"))
        .unwrap();
    image::RgbImage::from_pixel(280, 120, image::Rgb(BANNER))
        .save(artist.join("banner.png"))
        .unwrap();
    image::RgbImage::from_pixel(128, 128, image::Rgb([101, 40, 211]))
        .save(album.join("cover.png"))
        .unwrap();

    let profile_path = storage.path("cache").join("windows/artist-overview").join(format!(
        "artist-{}-overview.json",
        splined_core::storage::artist_art_name_key(ARTIST)
    ));
    let store = OverviewStore::new(storage, ARTIST);
    let key = artist_overview::provider_key(&provider.url());
    let (ui, state) = open_overview(&config, &album);
    window.set_size(PhysicalSize::new(1050, 850));
    wait_for_local_artist_thumbnail(&ui, &events);
    assert_eq!(provider.requests.load(Ordering::Relaxed), 0);
    ui.invoke_library_row_activated(ARTIST.into(), false);
    wait_for(&events, || {
        ui.get_artist_overview_biography().contains("In 2003,")
            && !state.lock().unwrap().artist_overview_hydrating
    });
    assert_artwork(&ui);
    // Keep a distinct provider banner in the Windows-only artist cache.
    // A fresh client should still prefer the local files.
    let mut cached = store.read().unwrap();
    let card = cached.card.as_ref().unwrap();
    let album_card = &card.albums["music/The 50 Cent/Fixture Album"];
    assert_eq!(album_card.title, "Fixture Album");
    assert_eq!(album_card.year, "2003");
    assert_eq!(album_card.cover.as_ref().unwrap().reference, "music/The 50 Cent/Fixture Album/cover.png");
    assert_eq!(card.art.as_ref().unwrap().images.len(), 2);
    assert_eq!(ui.get_artist_overview_albums().row_count(), 1);
    assert!(cached.provider_for(&key).biography.contains("In 2003,"));
    cached.provider.portrait = store.reference(&provider_portrait);
    cached.provider.banner = store.reference(&provider_banner);
    fs::write(profile_path, serde_json::to_vec(&cached).unwrap()).unwrap();
    // A sidebar/provider refresh may publish a separate thumbnail. Only the
    // native Artist Overview's explicit artwork controls this panel.
    state
        .lock()
        .unwrap()
        .library
        .set_artist_artwork_path(ARTIST, &provider_portrait);
    sync_ui(&ui, &state);
    assert_artwork(&ui);
    let requests = provider.requests.load(Ordering::Relaxed);
    let artist_scans = ARTIST_DISCOVERY.load(Ordering::Relaxed);
    state.lock().unwrap().thumbnail_hydration_attempts.remove("artist:50 cent");
    wait_for_local_artist_thumbnail(&ui, &events);
    assert_eq!(ARTIST_DISCOVERY.load(Ordering::Relaxed), artist_scans);
    assert_eq!(provider.requests.load(Ordering::Relaxed), requests);
    ui.invoke_library_row_activated(ARTIST.into(), false);
    wait_for(&events, || !state.lock().unwrap().artist_overview_hydrating);
    assert_artwork(&ui);

    let mut pixels = vec![Rgb8Pixel::default(); 1050 * 850];
    window.request_redraw();
    assert!(window.draw_if_needed(|renderer| {
        renderer.render(&mut pixels, 1050);
    }));
    for color in [PORTRAIT, BANNER] {
        assert!(
            pixels.iter().filter(|p| [p.r, p.g, p.b] == color).count() > 100,
            "approved artwork must be painted on the Slint surface"
        );
    }
    if let Some(path) = std::env::var_os("SPLINED_OVERVIEW_TEST_SCREENSHOT") {
        let bytes = pixels
            .iter()
            .flat_map(|pixel| [pixel.r, pixel.g, pixel.b])
            .collect::<Vec<_>>();
        image::save_buffer(path, &bytes, 1050, 850, image::ColorType::Rgb8).unwrap();
    }
    ui.hide().unwrap();
    drop(ui);
    drop(state);

    provider.online.store(false, Ordering::SeqCst);
    let restart = std::process::Command::new(std::env::current_exe().unwrap())
        .args([
            "--exact",
            concat!(
                module_path!(),
                "::renders_local_artwork_candidates_and_biography_across_provider_changes"
            )
            .trim_start_matches("splined::"),
            "--test-threads=1",
        ])
        .env(REOPEN_FIXTURE, root.path())
        .output()
        .unwrap();
    let restart_results = String::from_utf8_lossy(&restart.stdout);
    assert!(
        restart.status.success() && restart_results.contains("1 passed"),
        "{restart_results}"
    );
    let (reopened, state) = open_overview(&config, &album);
    reopened.invoke_library_row_activated(ARTIST.into(), false);
    wait_for(&events, || {
        reopened
            .get_artist_overview_biography()
            .contains("In 2003,")
            && reopened.get_candidate_rows().row_count() == 2
            && !state.lock().unwrap().artist_overview_hydrating
    });
    assert_artwork(&reopened);
    reopened.invoke_refresh_artist_info();
    wait_for(&events, || !state.lock().unwrap().artist_overview_hydrating);
    assert_artwork(&reopened);
    assert!(
        reopened
            .get_artist_overview_biography()
            .contains("In 2003,")
    );
    assert_eq!(
        store.read().unwrap().provider_revision,
        cached.provider_revision
    );

    provider.restored.store(true, Ordering::SeqCst);
    provider.online.store(true, Ordering::SeqCst);
    wait_for(&events, || {
        reopened
            .get_artist_overview_biography()
            .contains("Restored.")
            && !state.lock().unwrap().artist_overview_hydrating
    });
    assert_artwork(&reopened);
    assert!(store.read().unwrap().provider_revision > cached.provider_revision);
}
