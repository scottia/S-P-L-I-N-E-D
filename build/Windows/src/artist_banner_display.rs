use super::{AppWindow, full_edit_preview_bytes};
use image::{DynamicImage, ImageReader, RgbaImage, imageops::FilterType};
use slint::ComponentHandle;
use std::{
    io::Cursor,
    sync::{Arc, Mutex, mpsc},
    time::Duration,
};

const SURFACES: usize = 3;
const MAX_VIEWPORT_SIDE: f32 = 3840.0;
const MAX_VIEWPORT_PIXELS: f32 = 4.0 * 1024.0 * 1024.0;
const RESIZE_SETTLE: Duration = Duration::from_millis(100);

#[derive(PartialEq)]
struct Viewport {
    path: String,
    width: u32,
    height: u32,
    cover: bool,
}

pub(super) fn bind(ui: &AppWindow) {
    let latest = Arc::new(Mutex::new([const { None::<Arc<Viewport>> }; SURFACES]));
    let (wake, receiver) = mpsc::sync_channel::<()>(1);
    let mut receiver = Some(receiver);
    let weak = ui.as_weak();
    let weak_request = weak.clone();

    ui.on_sample_artist_banner(move |slot, path, width, height, cover, source_changed| {
        let Ok(slot) = usize::try_from(slot) else {
            return;
        };
        if slot >= SURFACES {
            return;
        }
        if path.is_empty()
            || !width.is_finite()
            || !height.is_finite()
            || width < 1.0
            || height < 1.0
        {
            let was_requested = latest.lock().unwrap()[slot].take().is_some();
            if was_requested && let Some(ui) = weak_request.upgrade() {
                set_sample(&ui, slot, slint::Image::default());
            }
            return;
        }
        // Bound memory while dragging and when a monitor or interactive zoom
        // requests a surface larger than the normal desktop workspace.
        let scale = (MAX_VIEWPORT_SIDE / width.max(height))
            .min((MAX_VIEWPORT_PIXELS / (width * height)).sqrt())
            .min(1.0);
        let request = Viewport {
            path: path.into(),
            width: (width * scale).round().max(1.0) as u32,
            height: (height * scale).round().max(1.0) as u32,
            cover,
        };
        {
            let mut latest = latest.lock().unwrap();
            if !source_changed && latest[slot].as_deref() == Some(&request) {
                return;
            }
            latest[slot] = Some(Arc::new(request));
        }
        if source_changed && let Some(ui) = weak_request.upgrade() {
            set_sample(&ui, slot, slint::Image::default());
        }
        if let Some(receiver) = receiver.take() {
            let latest = Arc::clone(&latest);
            let weak = weak.clone();
            std::thread::spawn(move || {
                let mut last = [const { None::<Arc<Viewport>> }; SURFACES];
                while receiver.recv().is_ok() {
                    // One rolling request per surface. Never queue a bitmap for
                    // each intermediate step of a live resize or fit drag.
                    while receiver.recv_timeout(RESIZE_SETTLE).is_ok() {}
                    let pending = latest.lock().unwrap().clone();
                    for (slot, request) in pending.into_iter().enumerate() {
                        let Some(request) = request else {
                            last[slot] = None;
                            continue;
                        };
                        if last[slot]
                            .as_ref()
                            .is_some_and(|done| Arc::ptr_eq(done, &request))
                        {
                            continue;
                        }
                        last[slot] = Some(Arc::clone(&request));
                        let pixels = load_sample(&request);
                        let latest = Arc::clone(&latest);
                        let _ = weak.upgrade_in_event_loop(move |ui| {
                            let is_current = latest.lock().unwrap()[slot]
                                .as_ref()
                                .is_some_and(|current| Arc::ptr_eq(current, &request));
                            if is_current {
                                let image = pixels.map_or_else(slint::Image::default, |pixels| {
                                    let buffer = slint::SharedPixelBuffer::<
                                                slint::Rgba8Pixel,
                                            >::clone_from_slice(
                                                pixels.as_raw(),
                                                pixels.width(),
                                                pixels.height(),
                                            );
                                    slint::Image::from_rgba8(buffer)
                                });
                                set_sample(&ui, slot, image);
                            }
                        });
                    }
                }
            });
        }
        let _ = wake.try_send(());
    });
}

fn set_sample(ui: &AppWindow, slot: usize, image: slint::Image) {
    match slot {
        0 => ui.set_sampled_overview_banner(image),
        1 => ui.set_sampled_enhancement_banner(image),
        _ => ui.set_sampled_selected_banner(image),
    }
}

fn load_sample(request: &Viewport) -> Option<RgbaImage> {
    let bytes = if request.path.starts_with("memory-preview://") {
        full_edit_preview_bytes(&request.path)?
    } else {
        std::fs::read(&request.path).ok()?
    };
    let reader = || {
        ImageReader::new(Cursor::new(&bytes))
            .with_guessed_format()
            .ok()
    };
    let (width, height) = reader()?.into_dimensions().ok()?;
    if u64::from(width) * u64::from(height) > 64 * 1024 * 1024 {
        return None;
    }
    Some(sample_viewport(&reader()?.decode().ok()?, request))
}

fn sample_viewport(image: &DynamicImage, request: &Viewport) -> RgbaImage {
    let Viewport {
        width,
        height,
        cover,
        ..
    } = *request;
    if cover {
        // Match CSS center/cover. Crop first so a wide original behind a tall
        // pane cannot create a large intermediate outside the viewport.
        let (iw, ih) = (image.width(), image.height());
        let aspect = f64::from(width) / f64::from(height);
        let cw = (f64::from(ih) * aspect).round().clamp(1.0, f64::from(iw)) as u32;
        let ch = (f64::from(iw) / aspect).round().clamp(1.0, f64::from(ih)) as u32;
        image
            .crop_imm((iw - cw) / 2, (ih - ch) / 2, cw, ch)
            .resize_exact(width, height, FilterType::Lanczos3)
            .into_rgba8()
    } else {
        let scaled = image
            .resize(width, height, FilterType::Lanczos3)
            .into_rgba8();
        let mut canvas = RgbaImage::new(width, height);
        let x = i64::from((width - scaled.width()) / 2);
        let y = i64::from((height - scaled.height()) / 2);
        image::imageops::replace(&mut canvas, &scaled, x, y);
        canvas
    }
}
