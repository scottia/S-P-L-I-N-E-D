// Artist Art v3.0.51 rendering. Keep this separate from cover/COMP preparation.
use image::{DynamicImage, ImageDecoder, ImageReader, RgbImage, Rgba, RgbaImage, imageops};
use splined_core::config::OutputConfig;
use std::io::Cursor;

pub const FILTERS: [&str; 12] = [
    "Default",
    "Clarity",
    "Vivid Color",
    "Warm/Cool Color",
    "Low/Dark Light",
    "Soft/Sharper",
    "High/Low Contrast",
    "Portrait Mode",
    "Blur Background",
    "Custom A",
    "Custom B",
    "Custom C",
];
pub const DETAILS: [&str; 7] = [
    "Default",
    "Hue",
    "Tint",
    "Gamma",
    "Picture",
    "Exposure",
    "Brightness",
];
pub type Effects = [i32; 18];

pub fn index(name: &str) -> Option<usize> {
    FILTERS.iter().position(|&label| label == name).or_else(|| {
        DETAILS[1..]
            .iter()
            .position(|&label| label == name)
            .map(|i| i + 12)
    })
}

fn byte(value: f32) -> u8 {
    value.clamp(0.0, 255.0) as u8
}

fn luminance([red, green, blue, _]: [u8; 4]) -> u8 {
    ((19_595 * u32::from(red) + 38_470 * u32::from(green) + 7_471 * u32::from(blue) + 32_768) >> 16)
        as u8
}

fn blend(from: u8, to: u8, factor: f32) -> u8 {
    byte(f32::from(from) + (f32::from(to) - f32::from(from)) * factor)
}

fn brightness(image: &mut RgbaImage, factor: f32) {
    if factor != 1.0 {
        for pixel in image.pixels_mut() {
            for channel in &mut pixel.0[..3] {
                *channel = byte(f32::from(*channel) * factor);
            }
        }
    }
}

fn contrast(image: &mut RgbaImage, factor: f32) {
    if factor == 1.0 {
        return;
    }
    let sum: u64 = image
        .pixels()
        .map(|pixel| u64::from(luminance(pixel.0)))
        .sum();
    let mean = (sum as f64 / (f64::from(image.width()) * f64::from(image.height()))).round() as u8;
    for pixel in image.pixels_mut() {
        for channel in &mut pixel.0[..3] {
            *channel = blend(mean, *channel, factor);
        }
    }
}

fn color(image: &mut RgbaImage, factor: f32) {
    if factor != 1.0 {
        for pixel in image.pixels_mut() {
            let gray = luminance(pixel.0);
            for channel in &mut pixel.0[..3] {
                *channel = blend(gray, *channel, factor);
            }
        }
    }
}

fn shift_hue(image: &mut RgbaImage, degrees: f32) {
    let shift = (f64::from(degrees) * 255.0 / 360.0).round_ties_even() as i32;
    if degrees == 0.0 {
        return;
    }
    for pixel in image.pixels_mut() {
        let [red, green, blue, _] = pixel.0.map(f32::from);
        let max = red.max(green).max(blue);
        let min = red.min(green).min(blue);
        let chroma = max - min;
        if chroma == 0.0 {
            continue;
        }
        let hue = if max == red {
            (green - blue) / chroma
        } else if max == green {
            (blue - red) / chroma + 2.0
        } else {
            (red - green) / chroma + 4.0
        };
        let hue_byte = (hue.rem_euclid(6.0) * (255.0 / 6.0)) as i32;
        let hue = (hue_byte + shift).rem_euclid(256) as f32 * (6.0 / 255.0);
        let saturation = byte(255.0 * chroma / max);
        let sector = hue.floor();
        let fraction = hue - sector;
        let saturation = f32::from(saturation) / 255.0;
        let low = byte((max * (1.0 - saturation)).round());
        let falling = byte((max * (1.0 - saturation * fraction)).round());
        let rising = byte((max * (1.0 - saturation * (1.0 - fraction))).round());
        let high = max as u8;
        let rgb = match sector as u8 % 6 {
            0 => [high, rising, low],
            1 => [falling, high, low],
            2 => [low, high, rising],
            3 => [low, falling, high],
            4 => [rising, low, high],
            _ => [high, low, falling],
        };
        pixel.0[..3].copy_from_slice(&rgb);
    }
}

fn blur_rgb(image: &mut RgbaImage, radius: f32, strength: f32) {
    if radius <= 0.0 {
        return;
    }
    let rgb = RgbImage::from_fn(image.width(), image.height(), |x, y| {
        let [red, green, blue, _] = image.get_pixel(x, y).0;
        image::Rgb([red, green, blue])
    });
    let blurred = gaussian_rgb(rgb, radius);
    for (pixel, softened) in image.pixels_mut().zip(blurred.pixels()) {
        for (channel, target) in pixel.0[..3].iter_mut().zip(softened.0) {
            *channel = blend(*channel, target, strength);
        }
    }
}

// The browser renderer uses three extended box passes on each axis. The
// fractional edge weights preserve the slider response below one pixel.
fn gaussian_rgb(mut image: RgbImage, radius: f32) -> RgbImage {
    let variance = f64::from(radius).powi(2) / 3.0;
    let whole = (((12.0 * variance + 1.0).sqrt() - 1.0) / 2.0).floor();
    let fraction = (2.0 * whole + 1.0) * (whole * (whole + 1.0) - 3.0 * variance)
        / (6.0 * (variance - (whole + 1.0).powi(2)));
    let whole = whole as i32;
    const UNIT: u32 = 1 << 24;
    let inner = (f64::from(UNIT) / (2.0 * (f64::from(whole) + fraction) + 1.0)) as u32;
    let edge = (UNIT - (2 * whole + 1) as u32 * inner) / 2;
    for vertical in [false, true] {
        let (lines, length) = if vertical {
            image.dimensions()
        } else {
            (image.height(), image.width())
        };
        for _ in 0..3 {
            let mut next = RgbImage::new(image.width(), image.height());
            for line in 0..lines {
                let sample = |position: i32| {
                    let position = position.clamp(0, length as i32 - 1) as u32;
                    let (x, y) = if vertical {
                        (line, position)
                    } else {
                        (position, line)
                    };
                    image.get_pixel(x, y).0.map(u32::from)
                };
                let mut sum = [0; 3];
                for offset in -whole..=whole {
                    for (sum, value) in sum.iter_mut().zip(sample(offset)) {
                        *sum += value;
                    }
                }
                for cursor in 0..length as i32 {
                    let leading = sample(cursor - whole - 1);
                    let trailing = sample(cursor + whole + 1);
                    let pixel = std::array::from_fn(|channel| {
                        ((sum[channel] * inner
                            + (leading[channel] + trailing[channel]) * edge
                            + UNIT / 2)
                            >> 24) as u8
                    });
                    let (x, y) = if vertical {
                        (line, cursor as u32)
                    } else {
                        (cursor as u32, line)
                    };
                    next.put_pixel(x, y, image::Rgb(pixel));
                    let outgoing = sample(cursor - whole);
                    for channel in 0..3 {
                        sum[channel] = sum[channel] + trailing[channel] - outgoing[channel];
                    }
                }
            }
            image = next;
        }
    }
    image
}

fn sharpness(image: &mut RgbaImage, factor: f32) {
    if factor == 1.0 || image.width() < 3 || image.height() < 3 {
        return;
    }
    let original = image.clone();
    for y in 1..original.height() - 1 {
        for x in 1..original.width() - 1 {
            let pixel = image.get_pixel_mut(x, y);
            for (index, channel) in pixel.0[..3].iter_mut().enumerate() {
                let mut sum = 4 * u16::from(*channel);
                for row in y - 1..=y + 1 {
                    for column in x - 1..=x + 1 {
                        sum += u16::from(original.get_pixel(column, row).0[index]);
                    }
                }
                *channel = blend(((sum + 6) / 13) as u8, *channel, factor);
            }
        }
    }
}

fn adjusted(mut image: RgbaImage, effects: Effects) -> RgbaImage {
    if effects == [0; 18] {
        return image;
    }
    let value = |index: usize| effects[index] as f32;
    let light = (1.0
        + (value(4) + value(16) + value(17) + value(0) * 0.4 + value(14) * 0.35) / 220.0)
        .max(0.35);
    let depth = (1.0 + (value(1) + value(6) + value(15) * 0.4 + value(9) * 0.3) / 190.0).max(0.35);
    let saturation = (1.0 + (value(2) + value(7) * 0.25 + value(10) * 0.4) / 120.0).max(0.0);
    brightness(&mut image, light);
    contrast(&mut image, depth);
    color(&mut image, saturation);
    shift_hue(
        &mut image,
        value(12) * 1.8 + value(3) * 0.2 + value(11) * 0.5,
    );

    let sepia = (value(13).abs() / 140.0 + value(3).max(0.0) / 450.0).clamp(0.0, 0.8);
    if sepia > 0.0 {
        for pixel in image.pixels_mut() {
            let [r, g, b, _] = pixel.0.map(f32::from);
            let toned = [
                byte((0.393 * r + 0.769 * g + 0.189 * b).round()),
                byte((0.349 * r + 0.686 * g + 0.168 * b).round()),
                byte((0.272 * r + 0.534 * g + 0.131 * b).round()),
            ];
            for (channel, target) in pixel.0[..3].iter_mut().zip(toned) {
                *channel = blend(*channel, target, sepia);
            }
        }
    }
    let blur = (value(8) + (-value(5)).max(0.0)).max(0.0) / 32.0;
    blur_rgb(&mut image, blur, 1.0);
    sharpness(&mut image, 1.0 + value(5).max(0.0) / 30.0);
    image
}

fn enhancement_defaults(image: &mut RgbaImage, output: &OutputConfig) {
    sharpness(image, 1.0 + output.upscale_picture_percent as f32 / 100.0);
    sharpness(image, 1.0 + output.upscale_sharpen_percent as f32 / 30.0);
    let softness = output.upscale_softness_percent as f32;
    blur_rgb(image, softness / 40.0, softness / 100.0);
    contrast(image, 1.0 + output.upscale_contrast_percent as f32 / 100.0);
    brightness(
        image,
        (output.upscale_exposure_percent as f32 / 100.0).exp2(),
    );
    brightness(
        image,
        1.0 + output.upscale_brightness_percent as f32 / 100.0,
    );
    let gamma = f64::from(output.upscale_gamma_percent) / 100.0;
    if gamma != 0.0 {
        let exponent = if gamma >= 0.0 {
            (1.0 + gamma).recip()
        } else {
            1.0 - gamma
        };
        let table: [u8; 256] = std::array::from_fn(|index| {
            ((index as f64 / 255.0).powf(exponent) * 255.0).round_ties_even() as u8
        });
        for pixel in image.pixels_mut() {
            for channel in &mut pixel.0[..3] {
                *channel = table[usize::from(*channel)];
            }
        }
    }
    color(image, 1.0 + output.upscale_color_temperature as f32 / 100.0);
    shift_hue(image, output.upscale_hue_degrees as f32);
    if output.upscale_tint_percent != 0 {
        let tint = output.upscale_tint_color.trim().trim_start_matches('#');
        let channels = [0, 2, 4].map(|offset| {
            tint.get(offset..offset + 2)
                .and_then(|pair| u8::from_str_radix(pair, 16).ok())
                .unwrap_or(255)
        });
        let target = if output.upscale_tint_percent > 0 {
            channels
        } else {
            let grayscale = image::GrayImage::from_fn(image.width(), image.height(), |x, y| {
                image::Luma([luminance(image.get_pixel(x, y).0)])
            });
            let sample = imageops::resize(&grayscale, 32, 32, imageops::FilterType::Triangle);
            let sum: u32 = sample.pixels().map(|pixel| u32::from(pixel.0[0])).sum();
            [(f64::from(sum) / 1024.0).round_ties_even() as u8; 3]
        };
        let strength = output.upscale_tint_percent.unsigned_abs() as f32 / 100.0;
        for pixel in image.pixels_mut() {
            for (channel, tint) in pixel.0[..3].iter_mut().zip(target) {
                *channel = blend(*channel, tint, strength);
            }
        }
    }
    brightness(image, 1.0 - output.upscale_darkness_percent as f32 / 100.0);
}

pub fn decode(source: &[u8]) -> Result<DynamicImage, String> {
    let mut decoder = ImageReader::new(Cursor::new(source))
        .with_guessed_format()
        .map_err(|e| e.to_string())?
        .into_decoder()
        .map_err(|e| e.to_string())?;
    let (w, h) = decoder.dimensions();
    if u64::from(w) * u64::from(h) > 64 * 1024 * 1024 {
        return Err("Artwork exceeds the pixel limit".into());
    }
    let orientation = decoder.orientation().map_err(|e| e.to_string())?;
    let mut image = DynamicImage::from_decoder(decoder).map_err(|e| e.to_string())?;
    image.apply_orientation(orientation);
    Ok(image)
}

// The visible frame samples the original on the same fractional grid as the
// complete resized banner, including source pixels beyond the frame edge.
fn banner_weights(length: u32, offset: f64, step: f64, count: u32) -> Vec<(u32, Vec<i32>)> {
    use std::f64::consts::PI;
    let scale = step.max(1.0);
    let support = 3.0 * scale;
    let sinc = |x: f64| {
        if x == 0.0 {
            1.0
        } else {
            (x * PI).sin() / (x * PI)
        }
    };
    (0..count)
        .map(|index| {
            let center = (offset + f64::from(index) + 0.5) * step;
            let start = (center - support + 0.5).max(0.0) as u32;
            let end = ((center + support + 0.5) as u32).min(length);
            let weights: Vec<f64> = (start..end)
                .map(|sample| {
                    let distance = (f64::from(sample) + 0.5 - center) / scale;
                    if distance.abs() >= 3.0 {
                        0.0
                    } else {
                        sinc(distance) * sinc(distance / 3.0)
                    }
                })
                .collect();
            let total: f64 = weights.iter().sum();
            (
                start,
                weights
                    .iter()
                    .map(|weight| (weight / total * f64::from(1 << 22)).round() as i32)
                    .collect(),
            )
        })
        .collect()
}

fn sample_region(
    image: &RgbaImage,
    offset: (f64, f64),
    step: (f64, f64),
    size: (f64, f64),
) -> RgbaImage {
    let width = size.0 as u32;
    let height = size.1 as u32;
    if step == (1.0, 1.0) && offset.0.fract() == 0.0 && offset.1.fract() == 0.0 {
        return imageops::crop_imm(image, offset.0 as u32, offset.1 as u32, width, height)
            .to_image();
    }
    let horizontal = banner_weights(image.width(), offset.0, step.0, width);
    let vertical = banner_weights(image.height(), offset.1, step.1, height);
    let convolve = |weights: &[i32], sample: &mut dyn FnMut(u32) -> [u8; 4]| {
        let mut sums = [1 << 21; 4];
        for (slot, weight) in weights.iter().enumerate() {
            for (sum, value) in sums.iter_mut().zip(sample(slot as u32)) {
                *sum += weight * i32::from(value);
            }
        }
        sums.map(|sum| (sum >> 22).clamp(0, 255) as u8)
    };
    // Keep only the horizontally fitted source rows needed by the next output row.
    let mut rows = std::collections::VecDeque::<Vec<[u8; 4]>>::new();
    let mut first_row = vertical[0].0;
    let mut output = RgbaImage::new(width, height);
    for (y, (start, weights)) in vertical.iter().enumerate() {
        while first_row < *start && !rows.is_empty() {
            rows.pop_front();
            first_row += 1;
        }
        if rows.is_empty() {
            first_row = *start;
        }
        for row in first_row + rows.len() as u32..*start + weights.len() as u32 {
            rows.push_back(
                horizontal
                    .iter()
                    .map(|(left, weights)| {
                        convolve(weights, &mut |x| {
                            let mut p = image.get_pixel(left + x, row).0;
                            let alpha = u32::from(p[3]);
                            for value in &mut p[..3] {
                                *value = ((u32::from(*value) * alpha + 127) / 255) as u8;
                            }
                            p
                        })
                    })
                    .collect(),
            );
        }
        for x in 0..width {
            let mut pixel = convolve(weights, &mut |row| rows[row as usize][x as usize]);
            let alpha = u32::from(pixel[3]);
            if alpha != 0 && alpha != 255 {
                for channel in &mut pixel[..3] {
                    *channel = (u32::from(*channel) * 255 / alpha).min(255) as u8;
                }
            }
            output.put_pixel(x, y as u32, Rgba(pixel));
        }
    }
    output
}

pub fn rgb_fingerprint(image: &DynamicImage) -> Vec<u8> {
    let rgb = DynamicImage::ImageRgb8(image.to_rgb8()).into_rgba8();
    let ratio = (
        f64::from(rgb.width()) / 16.0,
        f64::from(rgb.height()) / 16.0,
    );
    DynamicImage::ImageRgba8(sample_region(&rgb, (0.0, 0.0), ratio, (16.0, 16.0)))
        .into_rgb8()
        .into_raw()
}

pub fn render(
    source: &[u8],
    banner: bool,
    fx: Effects,
    package: Effects,
    position: (f32, f32, f32),
    fill: bool,
    upscale: bool,
    defaults: &OutputConfig,
) -> Result<Vec<u8>, String> {
    let mut image = adjusted(decode(source)?.to_rgba8(), fx);
    if banner && upscale {
        enhancement_defaults(&mut image, defaults);
    }
    let (sw, sh) = (image.width() as f64, image.height() as f64);
    let aspect = 1400.0 / 600.0;
    let fill = !banner || fill;
    let (width, height) = if banner {
        let mut width = if sh == (sw / aspect).round_ties_even().max(1.0) {
            sw
        } else {
            sw.min(4096.0)
        };
        if upscale || fill {
            let ceiling = if fill {
                sw.min(sh * aspect)
            } else {
                sw.max(sh * aspect)
            } * if upscale { 2.0 } else { 1.0 };
            let ceiling = ceiling.floor();
            if fill {
                width = width.min(ceiling);
            }
            if upscale {
                width = width.max(3840.0_f64.min(ceiling));
            }
        }
        (
            width.max(1.0) as u32,
            (width / aspect).round_ties_even().max(1.0) as u32,
        )
    } else {
        (sw.min(sh) as u32, sw.min(sh) as u32)
    };
    if u64::from(width) * u64::from(height) > 64 * 1024 * 1024 {
        return Err("Fitted artwork exceeds the pixel limit".into());
    }
    let (zoom, x, y) = position;
    let (sx, sy) = (width as f64 / sw, height as f64 / sh);
    let scale = if fill { sx.max(sy) } else { sx.min(sy) } * f64::from(zoom.clamp(0.5, 8.0));
    let (rw, rh) = (
        (sw * scale).round_ties_even().max(1.0),
        (sh * scale).round_ties_even().max(1.0),
    );
    if !banner && rw * rh > 64.0 * 1024.0 * 1024.0 {
        return Err("Fitment exceeds the pixel limit".into());
    }
    let (dx, dy) = (
        ((width as f64 - rw) / 2.0 + width as f64 * x as f64).round_ties_even(),
        ((height as f64 - rh) / 2.0 + height as f64 * y as f64).round_ties_even(),
    );
    let mut canvas = RgbaImage::from_pixel(width, height, Rgba([0, 0, 0, 0]));
    let (left, top, right, bottom) = (
        dx.max(0.0),
        dy.max(0.0),
        (dx + rw).min(width as f64),
        (dy + rh).min(height as f64),
    );
    if right > left && bottom > top {
        let fitted = sample_region(
            &image,
            (left - dx, top - dy),
            (sw / rw, sh / rh),
            (right - left, bottom - top),
        );
        imageops::replace(&mut canvas, &fitted, left as i64, top as i64);
    }
    canvas = adjusted(canvas, package);
    if !banner && upscale {
        enhancement_defaults(&mut canvas, defaults);
        let target = width.max(1800.min(width.saturating_mul(2)));
        if target != width {
            let scale = f64::from(width) / f64::from(target);
            let size = f64::from(target);
            canvas = sample_region(&canvas, (0.0, 0.0), (scale, scale), (size, size));
        }
    }
    let mut body = Cursor::new(Vec::new());
    DynamicImage::ImageRgba8(canvas)
        .write_to(&mut body, image::ImageFormat::Png)
        .map_err(|e| e.to_string())?;
    Ok(body.into_inner())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn source(w: u32, h: u32) -> Vec<u8> {
        let image = DynamicImage::ImageRgba8(RgbaImage::from_fn(w, h, |x, _| {
            if x < w / 2 {
                Rgba([192, 40, 20, 255])
            } else {
                Rgba([40, 120, 192, 255])
            }
        }));
        let mut bytes = Cursor::new(Vec::new());
        image.write_to(&mut bytes, image::ImageFormat::Png).unwrap();
        bytes.into_inner()
    }

    #[test]
    fn artist_v351_blur_matches_the_reference_pixels() {
        let image = RgbImage::from_fn(11, 9, |x, y| {
            image::Rgb([
                if x >= 5 { 237 } else { 12 },
                if y >= 4 { 146 } else { 29 },
                if (x + y) % 3 == 0 { 42 } else { 251 },
            ])
        });
        let blurred = gaussian_rgb(image, 1.75);
        assert_eq!(blurred.get_pixel(0, 0).0, [13, 31, 172]);
        assert_eq!(blurred.get_pixel(3, 3).0, [57, 75, 182]);
        assert_eq!(blurred.get_pixel(5, 4).0, [149, 100, 182]);
        assert_eq!(blurred.get_pixel(10, 8).0, [237, 146, 172]);
    }

    #[test]
    fn artist_v351_fractional_banner_fit_samples_the_reference_pixels() {
        let image = RgbaImage::from_fn(12, 9, |x, y| {
            Rgba([
                (17 * x) as u8,
                (27 * y) as u8,
                ((13 * x + 17 * y) % 256) as u8,
                255,
            ])
        });
        let fitted = sample_region(&image, (1.5, 1.0), (1.2, 1.5), (7.0, 5.0));
        assert_eq!(fitted.get_pixel(0, 0).0, [33, 47, 55, 255]);
        assert_eq!(fitted.get_pixel(2, 2).0, [73, 128, 136, 255]);
        assert_eq!(fitted.get_pixel(6, 4).0, [154, 209, 235, 255]);
    }

    #[test]
    fn artist_v351_neutral_fit_and_themed_fill_match_reference_geometry() {
        let bytes = source(200, 300);
        let config = OutputConfig::default();
        let neutral = render(
            &bytes,
            true,
            [0; 18],
            [0; 18],
            (1.0, 0.0, 0.0),
            false,
            false,
            &config,
        )
        .unwrap();
        let neutral = decode(&neutral).unwrap().to_rgba8();
        assert_eq!(neutral.dimensions(), (200, 86));
        assert_eq!(neutral.get_pixel(0, 43)[3], 0);
        assert_eq!(neutral.get_pixel(100, 43)[3], 255);
        let themed = render(
            &bytes,
            true,
            [0; 18],
            [0; 18],
            (1.0, 0.0, 0.0),
            true,
            true,
            &config,
        )
        .unwrap();
        let themed = decode(&themed).unwrap().to_rgba8();
        assert_eq!(themed.dimensions(), (400, 171));
        assert_eq!(themed.get_pixel(0, 0)[3], 255);
    }

    #[test]
    fn artist_v351_portrait_fit_upscale_and_package_effects_are_independent() {
        let bytes = source(120, 60);
        let config = OutputConfig::default();
        let neutral = render(
            &bytes,
            false,
            [0; 18],
            [0; 18],
            (1.0, 0.0, 0.0),
            false,
            false,
            &config,
        )
        .unwrap();
        let neutral = decode(&neutral).unwrap().to_rgba8();
        assert_eq!(neutral.dimensions(), (60, 60));
        assert_eq!(neutral.get_pixel(0, 0)[3], 255);
        let mut effects = [0; 18];
        effects[index("Brightness").unwrap()] = 50;
        let mut package = [0; 18];
        package[index("Vivid Color").unwrap()] = -100;
        let preview = render(
            &bytes,
            false,
            effects,
            package,
            (0.5, 0.25, 0.0),
            false,
            true,
            &config,
        )
        .unwrap();
        let saved = render(
            &bytes,
            false,
            effects,
            package,
            (0.5, 0.25, 0.0),
            false,
            true,
            &config,
        )
        .unwrap();
        assert_eq!(preview, saved);
        let preview = decode(&preview).unwrap().to_rgba8();
        assert_eq!(preview.dimensions(), (120, 120));
        assert_eq!(preview.get_pixel(0, 0)[3], 0);
        assert_eq!(decode(&bytes).unwrap().to_rgba8().dimensions(), (120, 60));
    }
}
