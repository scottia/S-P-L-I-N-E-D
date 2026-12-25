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
    controllers::display::bind(&ui);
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
        ui.set_viewport_width(width as f32);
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
    assert!(!ui.get_ultrawide());
    paint("ultrawide", 2560, 1080);
    assert!(ui.get_ultrawide());
    ui.set_page_index(1);
    ui.set_settings_section("Display".into());
    ui.set_appearance_mode("Custom".into());
    let t = ui.global::<AppTheme>();
    t.set_appearance("Custom".into());
    t.set_tint(6);
    t.set_separate_buttons(true);
    t.set_control_style(1);
    t.set_artwork_layout(2);
    t.set_background_style(2);
    t.set_halo(true);
    t.set_launch_mode(2);
    t.set_display_profile(2);
    t.set_density(1);
    let prefs = controllers::display::capture(&ui);
    let saved = toml::to_string(&prefs).unwrap();
    ui.invoke_reset_custom_theme();
    assert_eq!(t.get_tint(), 0);
    assert_eq!(t.get_display_profile(), 2);
    assert_eq!(t.get_launch_mode(), 2);
    controllers::display::restore(&ui, &toml::from_str(&saved).unwrap());
    assert_eq!(controllers::display::capture(&ui), prefs);
    paint("display", 1440, 1080);
    // Exercise an actual switch in the visible settings page.
    use slint::platform::{PointerEventButton, WindowEvent};
    let position = slint::LogicalPosition::new(790.0, 314.0);
    window.dispatch_event(WindowEvent::PointerMoved { position });
    window.dispatch_event(WindowEvent::PointerPressed { position, button: PointerEventButton::Left });
    window.dispatch_event(WindowEvent::PointerReleased { position, button: PointerEventButton::Left });
    assert!(!t.get_use_unknown());
    t.set_use_unknown(true);
    paint("display-compact", 960, 640);
    assert!(ui.get_ultrawide());
    t.set_remember_display(false);
    let unpinned = controllers::display::capture(&ui);
    assert_eq!((unpinned.display_profile, unpinned.density), (0, 0));
    assert_eq!(unpinned.tint, 6);
    controllers::display::restore(&ui, &Default::default());
    t.set_appearance("Default".into());
    ui.set_appearance_mode("Default".into());
    ui.set_page_index(0);
    ui.set_compact_albums(true);
    assert!(wide != paint("list", 1920, 1080));
    ui.set_compact_albums(false);
    ui.set_editing_album_key("1".into());
    ui.set_overview_album_key("1".into());
    ui.set_current_album("Alpine".into());
    ui.set_selected_album_name("Alpine".into());
    ui.set_selected_album_track_count(14);
    ui.set_selected_album_embedded_count(14);
    ui.set_current_preview(art.clone());
    ui.set_original_preview(art.clone());
    ui.set_selected_artwork_existing(true);
    ui.set_selected_artwork_source("Local".into());
    ui.set_selected_artwork_dimensions("1200 × 1200".into());
    ui.set_selected_artwork_write_label("WRITE Cover".into());
    ui.set_intro_active(false);
    ui.set_can_launch(true);
    ui.set_selected_artwork_embed_available(true);
    assert!(ui.get_album_screen());
    let editor = paint("album", 1366, 810);
    ui.set_candidate_rows(model((0..6).map(|index| UiCandidateRow {
        index, source: "Local".into(), dimensions: "1200 × 1200".into(),
        selected: index == 0, preview: art.clone(), ..Default::default()
    }).collect()));
    paint("album-candidates", 1440, 900);
    paint("album-compact", 960, 640);
    ui.set_filter_menu_rows(model(["Brightness", "Contrast", "Saturation"].into_iter().map(|name| UiAdjustmentRow {
        name: name.into(), minimum: -5, maximum: 5, ..Default::default()
    }).collect()));
    ui.set_album_adjusting(true);
    paint("album-fitment", 1440, 900);
    assert!(ui.get_album_screen());
    ui.set_album_adjusting(false);
    ui.set_workspace_mode(2);
    assert!(!ui.get_album_screen());
    ui.set_workspace_mode(0);
    assert!(ui.get_album_screen());
    ui.set_candidate_rows(model(vec![]));
    assert!(overview != editor);
    ui.set_editing_album_key("".into());
    ui.set_overview_album_key("".into());
    assert!(!ui.get_album_screen());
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
