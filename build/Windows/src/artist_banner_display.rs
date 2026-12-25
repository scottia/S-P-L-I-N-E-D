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
    fill_backdrop: bool,
}

pub(super) fn bind(ui: &AppWindow) {
    let latest = Arc::new(Mutex::new([const { None::<Arc<Viewport>> }; SURFACES]));
    let (wake, receiver) = mpsc::sync_channel::<()>(1);
    let mut receiver = Some(receiver);
    let weak = ui.as_weak();
    let weak_request = weak.clone();

    ui.on_sample_artist_banner(move |slot, path, width, height, fill_backdrop, source_changed| {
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
            fill_backdrop,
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
    let (width, height) = (request.width, request.height);
    let scaled = image
        .resize(width, height, FilterType::Lanczos3)
        .into_rgba8();
    if scaled.dimensions() == (width, height) {
        return scaled;
    }
    // A wide or short window must not cut off people at either edge. Only
    // the overview fills spare space. Keep editing previews transparent.
    let mut canvas = if request.fill_backdrop {
        // Blur at thumbnail size to keep resize work bounded even on a 4K display.
        let mut tint = image.thumbnail_exact(48, 24).blur(5.0).to_rgba8();
        for pixel in tint.pixels_mut() {
            for c in &mut pixel.0[..3] {
                *c = (u16::from(*c) * 2 / 5) as u8;
            }
        }
        image::imageops::resize(&tint, width, height, FilterType::Triangle)
    } else {
        RgbaImage::new(width, height)
    };
    let x = i64::from((width - scaled.width()) / 2);
    let y = i64::from((height - scaled.height()) / 2);
    image::imageops::replace(&mut canvas, &scaled, x, y);
    canvas
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn overview_fits_all_four_edges_without_stretching_the_banner() {
        let original = DynamicImage::ImageRgba8(RgbaImage::from_fn(320, 180, |x, y| {
            let color = if y < 12 {
                [240, 0, 0, 255]
            } else if y >= 168 {
                [0, 240, 0, 255]
            } else if x < 12 {
                [0, 0, 240, 255]
            } else if x >= 308 {
                [240, 240, 0, 255]
            } else {
                [110, 110, 110, 255]
            };
            image::Rgba(color)
        }));
        for (width, height) in [(1032, 349), (320, 180), (288, 242)] {
            let mut request = Viewport {
                path: String::new(),
                width,
                height,
                fill_backdrop: true,
            };
            let preview = sample_viewport(&original, &request);
            let scale = (width as f32 / 320.0).min(height as f32 / 180.0);
            let x = (width - (320.0 * scale).round() as u32) / 2 + 3;
            let y = (height - (180.0 * scale).round() as u32) / 2 + 3;
            assert_eq!(preview.get_pixel(width / 2, y).0, [240, 0, 0, 255]);
            assert_eq!(
                preview.get_pixel(width / 2, height - y - 1).0,
                [0, 240, 0, 255]
            );
            assert_eq!(preview.get_pixel(x, height / 2).0, [0, 0, 240, 255]);
            assert_eq!(
                preview.get_pixel(width - x - 1, height / 2).0,
                [240, 240, 0, 255]
            );
            if x > 3 || y > 3 {
                assert_eq!(preview.get_pixel(0, 0)[3], 255);
                request.fill_backdrop = false;
                assert_eq!(sample_viewport(&original, &request).get_pixel(0, 0)[3], 0);
            }
        }
    }
}
