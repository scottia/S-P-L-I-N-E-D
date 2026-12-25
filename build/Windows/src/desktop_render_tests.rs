use super::*;

#[test]
fn desktop_screens_render_offline() {
    if !in_gui_fixture_process("desktop::desktop_screens_render_offline") {
        return;
    }
    let window = MinimalSoftwareWindow::new(RepaintBufferType::NewBuffer);
    let (sender, events) = mpsc::channel();
    slint::platform::set_platform(Box::new(TestPlatform(window.clone(), sender))).unwrap();
    let ui = AppWindow::new().unwrap();
    controllers::profile::bind(&ui);
    let root = tempfile::tempdir().unwrap();
    let layout = root.path().join("profile.toml");
    let example = include_str!("../desktop-profile.example.toml");
    fs::write(
        &layout,
        example.replace("album_width = 220", "album_width = 180"),
    )
    .unwrap();
    ui.set_desktop_path(layout.to_string_lossy().as_ref().into());
    ui.invoke_desktop_profile(2);
    wait_for(&events, || !ui.get_desktop_loading());
    assert_eq!(ui.get_desktop_width(), 180);
    fs::write(&layout, format!("{example}command = 'rejected'\n")).unwrap();
    ui.invoke_desktop_profile(2);
    wait_for(&events, || !ui.get_desktop_loading());
    assert_eq!(
        ui.get_desktop_width(),
        180,
        "A rejected update must keep the last good layout"
    );
    ui.invoke_desktop_profile(0);
    assert_eq!(ui.get_desktop_width(), 220);
    assert!(ui.get_desktop_path().is_empty());
    ui.set_media_selector_expanded(true);
    ui.set_artist_overview_active(true);
    ui.set_overview_mode("Artist".into());
    ui.set_artist_overview_name("The Lanterns".into());
    ui.set_artist_overview_genres("Soul · R&B".into());
    ui.set_artist_summary_genres("Soul · R&B".into());
    ui.set_artist_overview_biography("An example of the native Desktop artist view.".into());
    let art = slint::Image::load_from_path(Path::new("gui/splined-app-icon.png")).unwrap();
    let portrait = load_round_artist_preview("gui/splined-app-icon.png", 320, (1.0, 0.0, 0.0));
    ui.set_artist_overview_artwork(portrait.clone());
    ui.set_artist_overview_similar_artists(model(
        ["Forest Lane", "Sea Glass", "Dusk", "West End"]
            .into_iter()
            .map(|name| UiSimilarArtistRow {
                name: name.into(),
                artwork: portrait.clone(),
                available: true,
            })
            .collect(),
    ));
    ui.set_artist_overview_banner(art.clone());
    let names = [
        "Alpine",
        "Blue Moon",
        "The Lanterns",
        "Lighthouse",
        "Prairie",
        "Radio",
        "South",
        "Tempest",
        "Violet",
        "West",
    ];
    ui.set_desktop_count(names.len() as i32);
    ui.set_library_rows(model(
        names
            .iter()
            .map(|name| UiLibraryRow {
                key: (*name).into(),
                primary: (*name).into(),
                kind: "artist".into(),
                artwork: portrait.clone(),
                has_artwork: true,
                secondary: "(4 Albums)".into(),
                expanded: *name == "The Lanterns",
                ..Default::default()
            })
            .collect(),
    ));
    ui.set_artist_overview_albums(model(
        (1..=6)
            .map(|index| UiArtistAlbumRow {
                title: format!("Record {index}").into(),
                display_title: format!("Record {index}").into(),
                key: index.to_string().into(),
                artwork: art.clone(),
                has_artwork: true,
                year: "2026".into(),
                frame_primary: Color::from_rgb_u8(60, 210, 150),
                banner_display: super::album_badge(["ARTIST", "FEATURED ON", "SOUNDTRACK", "VARIOUS", "COMPILED", "ARTIST"][index - 1]).into(),
                rating: (index - 1) as i32,
                has_release: index < 5,
                fully_complete: index < 5,
                banner_letters: Color::from_rgb_u8(240, 215, 104),
                banner_background: Color::from_rgb_u8(12, 70, 32),
                ..Default::default()
            })
            .collect(),
    ));
    ui.set_artist_overview_legend_counts(UiArtistOverviewLegendCounts {
        shown: 6,
        completed: 4,
        in_process: 2,
        ..Default::default()
    });
    ui.show().unwrap();
    let paint = |name: &str, width: usize, height: usize| {
        ui.set_viewport_height(height as f32);
        window.set_size(PhysicalSize::new(width as u32, height as u32));
        let mut frame = Vec::new();
        window.draw_if_needed(|renderer| {
            let mut pixels = vec![Rgb8Pixel::default(); width * height];
            renderer.render(&mut pixels, width);
            for p in pixels {
                frame.extend([p.r, p.g, p.b]);
            }
        });
        assert_eq!(frame.len(), 3 * width * height);
        assert!(frame.iter().filter(|&&b| b > 150).count() > 1024);
        if let Some(out) = std::env::var_os("SPLINED_DESKTOP_CAPTURE") {
            image::save_buffer(
                Path::new(&out).join(format!("{name}.png")),
                &frame,
                width as u32,
                height as u32,
                image::ColorType::Rgb8,
            )
            .unwrap();
        }
        frame
    };
    paint("compact", 960, 640);
    let overview = paint("overview", 1366, 810);
    let wide = paint("wide", 1920, 1080);
    ui.set_compact_albums(true);
    assert!(wide != paint("list", 1920, 1080));
    ui.set_compact_albums(false);
    ui.set_editing_album_key("1".into());
    ui.set_overview_album_key("1".into());
    let editor = paint("album", 1366, 810);
    assert!(overview != editor);
    ui.set_editing_album_key("".into());
    ui.set_overview_album_key("".into());
    assert_eq!(ui.get_library_rows().row_count(), names.len());
    assert!(editor != paint("returned", 1366, 810));
    ui.set_compilation_report_visible(true);
    ui.set_desktop_report_total(2);
    ui.set_compilation_report_green_count(1);
    ui.set_compilation_report_launchable(true);
    ui.set_compilation_report_existing_can_save(true);
    ui.set_compilation_report_rows(model(vec![
        UiCompilationReportRow {
            album_header: true,
            expanded: true,
            album_title: "Various Artists".into(),
            ..Default::default()
        },
        UiCompilationReportRow {
            artwork: art.clone(),
            file_name: "Picture".into(),
            recorded: true,
            status: "Green".into(),
            path: "one".into(),
            ..Default::default()
        },
        UiCompilationReportRow {
            file_name: "Morning".into(),
            status: "Blue".into(),
            path: "two".into(),
            ..Default::default()
        },
    ]));
    let report = paint("report", 1366, 810);
    assert_ne!(overview.get(50000..400000), report.get(50000..400000));
    ui.hide().unwrap();
}
