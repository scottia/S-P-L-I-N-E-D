//! Opt-in fixture benchmark for the actual Windows selection callback and renderer.

use super::*;
use splined_core::media_database::MediaAlbumSnapshot;

fn albums(directory: &Path) -> Vec<MediaAlbumSnapshot> {
    let mut result = Vec::new();
    for (artist_number, artist) in ["First Artist", "Second Artist"].into_iter().enumerate() {
        let owner = directory.join(artist);
        fs::create_dir_all(&owner).unwrap();
        if !owner.join("artist.png").is_file() {
            image::RgbImage::from_pixel(128, 128, image::Rgb([210, 32, 61]))
                .save(owner.join("artist.png"))
                .unwrap();
            image::RgbImage::from_pixel(280, 120, image::Rgb([70, 199, 91]))
                .save(owner.join("banner.png"))
                .unwrap();
        }
        for index in 0..24 {
            let folder = owner.join(format!("Album {index}"));
            fs::create_dir_all(&folder).unwrap();
            let cover = folder.join("cover.png");
            if !cover.is_file() {
                image::RgbImage::from_pixel(160, 160, image::Rgb([42, 103, 170]))
                    .save(&cover)
                    .unwrap();
            }
            result.push(serde_json::from_value(serde_json::json!({
                "album_key": format!("{artist_number}-{index}"),
                "artist": artist, "tagged_artist": artist, "title": format!("Album {index}"),
                "path":folder.to_string_lossy(), "representative_file":"", "status":"incomplete",
                "compilation":false, "compilation_track_art_eligible":false, "compilation_tracks":[],
                "track_count":1, "release_year":"2003", "artist_mbid":"",
                "album_mbid": format!("bbbbbbbb-bbbb-4bbb-8bbb-{:012}", artist_number * 100 + index),
                "release_group_mbid":"", "has_local_artwork":true, "local_artwork_files":[],
                "cover_path":cover.to_string_lossy(), "cover_name":"cover.png", "cover_format":"PNG",
                "cover_width":160, "cover_height":160, "root_files":1, "cover_files":1,
            })).unwrap());
        }
    }
    result
}

fn render_selection(
    label: &str,
    artist: &str,
    ui: &AppWindow,
    state: &Arc<Mutex<ApplicationState>>,
    window: &MinimalSoftwareWindow,
    events: &mpsc::Receiver<GuiEvent>,
) {
    let mut pixels = vec![Rgb8Pixel::default(); 1050 * 850];
    let decodes = IMAGE_FILE_DECODES.load(Ordering::Relaxed);
    let album_scans = ALBUM_DISCOVERY.load(Ordering::Relaxed);
    let artist_scans = ARTIST_DISCOVERY.load(Ordering::Relaxed);
    let models = ROW_MODELS.load(Ordering::Relaxed);
    let start = Instant::now();
    ui.invoke_library_row_activated(artist.into(), false);
    wait_for(events, || {
        let app = state.lock().unwrap();
        ui.get_artist_overview_name() == artist
            && !app.artist_overview_loading
            && app.artist_overview_local_cards.is_some()
            && ui.get_artist_overview_artwork().size().width > 0
            && ui
                .get_artist_overview_albums()
                .row_data(0)
                .is_some_and(|album| album.has_artwork)
    });
    window.request_redraw();
    assert!(window.draw_if_needed(|renderer| {
        renderer.render(&mut pixels, 1050);
    }));
    let duration = start.elapsed().as_secs_f64() * 1000.0;
    wait_for(events, || !state.lock().unwrap().artist_overview_hydrating);
    println!(
        "{label}: {duration:.2} ms, {} decodes, {} Album scans, {} Artist scans, {} live row models",
        IMAGE_FILE_DECODES.load(Ordering::Relaxed) - decodes,
        ALBUM_DISCOVERY.load(Ordering::Relaxed) - album_scans,
        ARTIST_DISCOVERY.load(Ordering::Relaxed) - artist_scans,
        ROW_MODELS.load(Ordering::Relaxed) - models
    );
}

#[test]
#[ignore = "opt-in rendered fixture benchmark"]
fn materialized_overview_render_timings() {
    let window = MinimalSoftwareWindow::new(RepaintBufferType::NewBuffer);
    let (sender, events) = mpsc::channel();
    slint::platform::set_platform(Box::new(TestPlatform(window.clone(), sender))).unwrap();
    const RESTART: &str = "SPLINED_OVERVIEW_BENCH_RESTART";
    if let Some(root) = std::env::var_os(RESTART) {
        let (config, _) = fixture_config(Path::new(&root));
        let data = albums(Path::new(&config.library.music_library));
        let (ui, state) = open_overview_with_albums(&config, data);
        window.set_size(PhysicalSize::new(1050, 850));
        render_selection(
            "new process",
            "Second Artist",
            &ui,
            &state,
            &window,
            &events,
        );
        return;
    }
    let root = tempfile::tempdir().unwrap();
    let (config, storage) = fixture_config(root.path());
    let album_data = albums(Path::new(&config.library.music_library));
    let (ui, state) = open_overview_with_albums(&config, album_data.clone());
    window.set_size(PhysicalSize::new(1050, 850));
    render_selection("first", "First Artist", &ui, &state, &window, &events);
    for _ in 0..5 {
        render_selection("repeat", "First Artist", &ui, &state, &window, &events);
    }
    render_selection(
        "warm second",
        "Second Artist",
        &ui,
        &state,
        &window,
        &events,
    );
    for name in [
        "First Artist",
        "Second Artist",
        "First Artist",
        "Second Artist",
        "First Artist",
    ] {
        render_selection("switch", name, &ui, &state, &window, &events);
    }
    ui.hide().unwrap();
    drop(ui);
    drop(state);

    let provider = Provider::start();
    provider.online.store(false, Ordering::SeqCst);
    let credential = splined_core::credential_store::credential_path(&config, "Navidrome").unwrap();
    fs::create_dir_all(credential.parent().unwrap()).unwrap();
    fs::write(credential, serde_json::json!({
        "server_url":provider.url(), "auth_method":"password", "username":"fixture", "password":"fixture"
    }).to_string()).unwrap();
    let store = OverviewStore::new(storage, "Second Artist");
    let key = artist_overview::provider_key(&provider.url());
    let revision = store.begin(&key, true).unwrap();
    store.finish(
        &key,
        revision,
        Some(SharedOverview {
            biography: "Last known fixture profile".into(),
            ..SharedOverview::default()
        }),
    );
    let (reopened, state) = open_overview_with_albums(&config, album_data);
    render_selection(
        "reopen UI",
        "First Artist",
        &reopened,
        &state,
        &window,
        &events,
    );
    render_selection(
        "offline",
        "Second Artist",
        &reopened,
        &state,
        &window,
        &events,
    );
    let restart = std::process::Command::new(std::env::current_exe().unwrap())
        .args([
            "--ignored",
            "--exact",
            "workspace::artist_overview_render_tests::benchmark::materialized_overview_render_timings",
            "--nocapture",
            "--test-threads=1",
        ])
        .env(RESTART, root.path())
        .output()
        .unwrap();
    let output = String::from_utf8_lossy(&restart.stdout);
    assert!(
        restart.status.success() && output.contains("new process:"),
        "{output}"
    );
    print!("{output}");
    let memory = std::process::Command::new("powershell")
        .args([
            "-NoProfile",
            "-Command",
            &format!("(Get-Process -Id {}).WorkingSet64", std::process::id()),
        ])
        .output()
        .unwrap();
    println!(
        "working set bytes: {}",
        String::from_utf8_lossy(&memory.stdout).trim()
    );
}
