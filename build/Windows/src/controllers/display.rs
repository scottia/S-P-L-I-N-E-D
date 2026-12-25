//! Windows-only visual preferences. The main preference snapshot also saves these.
use super::*;
use splined_core::settings::DisplayPreferences;

fn rgb(c: slint::Color) -> [u8; 3] {
    [c.red(), c.green(), c.blue()]
}
fn color([r, g, b]: [u8; 3]) -> slint::Color {
    slint::Color::from_rgb_u8(r, g, b)
}

pub(in super::super) fn capture(ui: &AppWindow) -> DisplayPreferences {
    let t = ui.global::<AppTheme>();
    DisplayPreferences {
        icon_choice: t.get_icon_choice().clamp(0, 2) as u8,
        launch_mode: t.get_launch_mode().clamp(0, 2) as u8,
        use_unknown: t.get_use_unknown(),
        show_banner: t.get_show_banner(),
        stretch_banner: t.get_stretch_banner(),
        high_resolution: t.get_high_resolution(),
        halo: t.get_halo(),
        base_theme: t.get_base_theme().clamp(0, 4) as u8,
        liquid_glass: t.get_liquid_glass(),
        edge_blur: t.get_edge_blur().clamp(0, 2) as u8,
        tint: t.get_tint().clamp(0, 6) as u8,
        custom_tint: rgb(t.get_custom_tint()),
        frame_color: rgb(t.get_frame_color()),
        custom_frame: t.get_custom_frame(),
        separate_buttons: t.get_separate_buttons(),
        library_color: rgb(t.get_library_color()),
        artwork_layout: t.get_artwork_layout().clamp(0, 2) as u8,
        background_style: t.get_background_style().clamp(0, 2) as u8,
        control_style: t.get_control_style().clamp(0, 2) as u8,
        display_profile: if t.get_remember_display() {
            t.get_display_profile().clamp(0, 2) as u8
        } else {
            0
        },
        orientation: if t.get_remember_display() {
            t.get_orientation().clamp(0, 2) as u8
        } else {
            0
        },
        density: if t.get_remember_display() {
            t.get_density().clamp(0, 2) as u8
        } else {
            0
        },
        remember_display: t.get_remember_display(),
    }
}

pub(in super::super) fn restore(ui: &AppWindow, p: &DisplayPreferences) {
    let t = ui.global::<AppTheme>();
    t.set_icon_choice(i32::from(p.icon_choice.min(2)));
    t.set_launch_mode(i32::from(p.launch_mode.min(2)));
    t.set_use_unknown(p.use_unknown);
    t.set_show_banner(p.show_banner);
    t.set_stretch_banner(p.stretch_banner);
    t.set_high_resolution(p.high_resolution);
    t.set_halo(p.halo);
    t.set_base_theme(i32::from(p.base_theme.min(4)));
    t.set_liquid_glass(p.liquid_glass);
    t.set_edge_blur(i32::from(p.edge_blur.min(2)));
    t.set_tint(i32::from(p.tint.min(6)));
    t.set_custom_tint(color(p.custom_tint));
    t.set_frame_color(color(p.frame_color));
    t.set_custom_frame(p.custom_frame);
    t.set_separate_buttons(p.separate_buttons);
    t.set_library_color(color(p.library_color));
    t.set_artwork_layout(i32::from(p.artwork_layout.min(2)));
    t.set_background_style(i32::from(p.background_style.min(2)));
    t.set_control_style(i32::from(p.control_style.min(2)));
    t.set_display_profile(if p.remember_display {
        i32::from(p.display_profile.min(2))
    } else {
        0
    });
    t.set_orientation(if p.remember_display {
        i32::from(p.orientation.min(2))
    } else {
        0
    });
    t.set_density(if p.remember_display {
        i32::from(p.density.min(2))
    } else {
        0
    });
    t.set_remember_display(p.remember_display);
}

pub(in super::super) fn bind(ui: &AppWindow) {
    ui.on_softened(soften);
    let weak = ui.as_weak();
    ui.on_display_color(move |target| {
        let Some(ui) = weak.upgrade() else { return };
        let t = ui.global::<AppTheme>();
        let current = match target {
            0 => t.get_custom_tint(),
            1 => t.get_frame_color(),
            2 => t.get_library_color(),
            _ => return,
        };
        let Some(chosen) = choose_settings_tint(rgb(current)) else {
            return;
        };
        match target {
            0 => {
                t.set_custom_tint(color(chosen));
                t.set_tint(6);
            }
            1 => {
                t.set_frame_color(color(chosen));
                t.set_custom_frame(true);
            }
            _ => {
                t.set_library_color(color(chosen));
                t.set_separate_buttons(true);
            }
        }
    });
    let weak = ui.as_weak();
    ui.on_reset_custom_theme(move || {
        if let Some(ui) = weak.upgrade() {
            let p = capture(&ui);
            restore(
                &ui,
                &DisplayPreferences {
                    icon_choice: p.icon_choice,
                    launch_mode: p.launch_mode,
                    use_unknown: p.use_unknown,
                    show_banner: p.show_banner,
                    stretch_banner: p.stretch_banner,
                    high_resolution: p.high_resolution,
                    halo: p.halo,
                    remember_display: true,
                    display_profile: ui.global::<AppTheme>().get_display_profile() as u8,
                    orientation: ui.global::<AppTheme>().get_orientation() as u8,
                    density: ui.global::<AppTheme>().get_density() as u8,
                    ..Default::default()
                },
            );
            ui.global::<AppTheme>()
                .set_remember_display(p.remember_display);
        }
    });
}

// Reduce the display preview before blurring. Never read from a music file here.
fn soften(source: slint::Image) -> slint::Image {
    let Some(pixels) = source.to_rgba8() else {
        return Default::default();
    };
    let (w, h) = (pixels.width(), pixels.height());
    if w == 0 || h == 0 {
        return Default::default();
    }
    let small = image::RgbaImage::from_fn(40, 24, |x, y| {
        let px = pixels.as_slice()[((y * h / 24) * w + x * w / 40) as usize];
        image::Rgba([px.r, px.g, px.b, px.a])
    });
    let blurred = image::imageops::blur(&small, 3.0);
    slint::Image::from_rgba8(slint::SharedPixelBuffer::clone_from_slice(
        blurred.as_raw(),
        40,
        24,
    ))
}

pub(in super::super) fn opened(ui: &AppWindow) {
    use slint::winit_030::{WinitWindowAccessor, winit::window::Theme};
    let theme = ui.window().with_winit_window(|w| w.theme()).flatten();
    ui.global::<AppTheme>()
        .set_system_light(theme == Some(Theme::Light));
    if ui.global::<AppTheme>().get_launch_mode() != 0 {
        let weak = ui.as_weak();
        Timer::single_shot(std::time::Duration::from_millis(150), move || {
            launch(weak, 24)
        });
    }
}

// Use the filtered artist rows directly. Asking the virtual list for every
// visible row would also ask for thousands of thumbnails during startup.
fn launch(weak: slint::Weak<AppWindow>, retries: u8) {
    use rand::seq::IteratorRandom;
    let Some(ui) = weak.upgrade() else { return };
    let mode = ui.global::<AppTheme>().get_launch_mode();
    if mode == 0
        || ui.get_setup_required()
        || ui.get_page_index() != 0
        || !ui.get_artist_overview_name().is_empty()
        || ui.get_running()
        || ui.get_operation_busy()
    {
        return;
    }
    let model = ui.get_library_rows();
    if model.row_count() == 0 && retries > 0 {
        Timer::single_shot(std::time::Duration::from_millis(250), move || {
            launch(weak, retries - 1)
        });
        return;
    }
    let Some(rows) = model.as_any().downcast_ref::<LibraryUiModel>() else {
        return;
    };
    let Some(row) = rows
        .rows
        .iter()
        .filter(|r| r.kind == "artist" && r.status == "artist_complete")
        .choose(&mut rand::rng())
    else {
        return;
    };
    let name = row.primary.clone();
    ui.invoke_library_row_activated(row.key.as_str().into(), false);
    if mode == 2 {
        Timer::single_shot(std::time::Duration::from_millis(80), move || {
            if let Some(ui) = weak.upgrade()
                && ui.get_artist_overview_name().as_str() == name
            {
                ui.set_artist_biography_expanded(true);
            }
        });
    }
}
