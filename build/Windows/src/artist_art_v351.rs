// Artist Art v3.0.51 rendering. Keep this separate from cover/COMP preparation.
use image::{DynamicImage, ImageDecoder, ImageReader, Rgba, RgbaImage, imageops};
use splined_core::{config::OutputConfig, final_artwork::apply_selected_image_adjustments};
use std::io::Cursor;

pub const FILTERS: [&str; 12] = [
    "Default", "Clarity", "Vivid Color", "Warm/Cool Color", "Low/Dark Light",
    "Soft/Sharper", "High/Low Contrast", "Portrait Mode", "Blur Background",
    "Custom A", "Custom B", "Custom C",
];
pub const DETAILS: [&str; 7] = ["Default", "Hue", "Tint", "Gamma", "Picture", "Exposure", "Brightness"];
pub type Effects = [i32; 18];

pub fn index(name: &str) -> Option<usize> {
    FILTERS.iter().position(|&label| label == name)
        .or_else(|| DETAILS[1..].iter().position(|&label| label == name).map(|i| i + 12))
}

fn byte(n: f32) -> u8 { n.clamp(0.0, 255.0) as u8 }
fn luminance(p: [u8; 4]) -> f32 {
    (299.0 * p[0] as f32 + 587.0 * p[1] as f32 + 114.0 * p[2] as f32) / 1000.0
}
fn blend(a: u8, b: u8, factor: f32) -> u8 {
    byte(a as f32 + (b as f32 - a as f32) * factor)
}

fn adjusted(mut image: RgbaImage, fx: Effects) -> RgbaImage {
    if fx == [0; 18] { return image; }
    let v = |i: usize| fx[i] as f32;
    let brightness = (1.0 + (v(4) + v(16) + v(17) + v(0)*0.4 + v(14)*0.35)/220.0).max(0.35);
    let contrast = (1.0 + (v(1) + v(6) + v(15)*0.4 + v(9)*0.3)/190.0).max(0.35);
    let saturation = (1.0 + (v(2) + v(7)*0.25 + v(10)*0.4)/120.0).max(0.0);
    let hue = v(12)*1.8 + v(3)*0.2 + v(11)*0.5;
    let sepia = (v(13).abs()/140.0 + v(3).max(0.0)/450.0).clamp(0.0, 0.8);
    for p in image.pixels_mut() { for c in &mut p.0[..3] { *c = byte(*c as f32 * brightness); } }
    let mean = (image.pixels().map(|p| luminance(p.0).round() as f64).sum::<f64>()
        / (image.width() as f64 * image.height() as f64)).round() as u8;
    for p in image.pixels_mut() {
        for c in &mut p.0[..3] { *c = blend(mean, *c, contrast); }
        let grey = luminance(p.0).round() as u8;
        for c in &mut p.0[..3] { *c = blend(grey, *c, saturation); }
        if hue != 0.0 {
            let [r,g,b,_] = p.0.map(|c| c as f32 / 255.0);
            let hi = r.max(g).max(b); let lo = r.min(g).min(b); let d = hi-lo;
            if d > 0.0 {
                let base = if hi == r { (g-b)/d } else if hi == g { (b-r)/d+2.0 } else { (r-g)/d+4.0 };
                let h = (base + hue/60.0).rem_euclid(6.0);
                let x = d*(1.0-(h.rem_euclid(2.0)-1.0).abs());
                let (r,g,b) = match h as u32 { 0 => (d,x,0.0), 1 => (x,d,0.0), 2 => (0.0,d,x), 3 => (0.0,x,d), 4 => (x,0.0,d), _ => (d,0.0,x) };
                p.0[..3].copy_from_slice(&[byte((r+lo)*255.0),byte((g+lo)*255.0),byte((b+lo)*255.0)]);
            }
        }
        if sepia > 0.0 {
            let [r,g,b,_] = p.0.map(|c| c as f32);
            let toned = [byte(0.393*r+0.769*g+0.189*b), byte(0.349*r+0.686*g+0.168*b), byte(0.272*r+0.534*g+0.131*b)];
            for (c,t) in p.0[..3].iter_mut().zip(toned) { *c = blend(*c,t,sepia); }
        }
    }
    let blur = (v(8)+(-v(5)).max(0.0)).max(0.0)/32.0;
    if blur > 0.0 {
        let blurred = imageops::blur(&image, blur);
        for (p,b) in image.pixels_mut().zip(blurred.pixels()) { p.0[..3].copy_from_slice(&b.0[..3]); }
    }
    if v(5) > 0.0 {
        let smooth = imageops::filter3x3(&image, &[1.0/13.0,1.0/13.0,1.0/13.0,1.0/13.0,5.0/13.0,1.0/13.0,1.0/13.0,1.0/13.0,1.0/13.0]);
        for (p,s) in image.pixels_mut().zip(smooth.pixels()) {
            for c in 0..3 { p.0[c] = blend(s.0[c],p.0[c],1.0+v(5)/30.0); }
        }
    }
    image
}

pub fn decode(source: &[u8]) -> Result<DynamicImage, String> {
    let mut decoder = ImageReader::new(Cursor::new(source)).with_guessed_format()
        .map_err(|e| e.to_string())?.into_decoder().map_err(|e| e.to_string())?;
    let (w,h) = decoder.dimensions();
    if u64::from(w)*u64::from(h) > 64*1024*1024 { return Err("Artwork exceeds the pixel limit".into()); }
    let orientation = decoder.orientation().map_err(|e| e.to_string())?;
    let mut image = DynamicImage::from_decoder(decoder).map_err(|e| e.to_string())?;
    image.apply_orientation(orientation);
    Ok(image)
}

pub fn render(source: &[u8], banner: bool, fx: Effects, package: Effects,
    position: (f32,f32,f32), fill: bool, upscale: bool, defaults: &OutputConfig) -> Result<Vec<u8>,String> {
    let mut image = adjusted(decode(source)?.to_rgba8(),fx);
    if banner && upscale { image = apply_selected_image_adjustments(DynamicImage::ImageRgba8(image), defaults).to_rgba8(); }
    let (sw,sh) = (image.width() as f64,image.height() as f64);
    let aspect = 1400.0/600.0;
    let fill = !banner || fill;
    let (width,height) = if banner {
        let mut width = if sh == (sw/aspect).round_ties_even().max(1.0) { sw } else { sw.min(4096.0) };
        if upscale || fill {
            let ceiling = if fill { sw.min(sh*aspect) } else { sw.max(sh*aspect) } * if upscale {2.0} else {1.0};
            let ceiling = ceiling.floor();
            if fill { width = width.min(ceiling); }
            if upscale { width = width.max(3840.0_f64.min(ceiling)); }
        }
        (width.max(1.0) as u32,(width/aspect).round_ties_even().max(1.0) as u32)
    } else { (sw.min(sh) as u32,sw.min(sh) as u32) };
    if u64::from(width)*u64::from(height) > 64*1024*1024 { return Err("Fitted artwork exceeds the pixel limit".into()); }
    let (zoom,x,y) = position;
    let (sx,sy) = (width as f64/sw,height as f64/sh);
    let scale = if fill {sx.max(sy)} else {sx.min(sy)} * f64::from(zoom.clamp(0.5,8.0));
    let (rw,rh) = ((sw*scale).round_ties_even().max(1.0),(sh*scale).round_ties_even().max(1.0));
    if !banner && rw*rh > 64.0*1024.0*1024.0 { return Err("Fitment exceeds the pixel limit".into()); }
    let (dx,dy) = (((width as f64-rw)/2.0+width as f64*x as f64).round_ties_even(),
        ((height as f64-rh)/2.0+height as f64*y as f64).round_ties_even());
    let mut canvas = RgbaImage::from_pixel(width,height,Rgba([0,0,0,0]));
    if banner {
        let (left,top,right,bottom)=(dx.max(0.0),dy.max(0.0),(dx+rw).min(width as f64),(dy+rh).min(height as f64));
        if right>left && bottom>top {
            let (x0,y0,x1,y1)=(((left-dx)*sw/rw).floor() as u32,((top-dy)*sh/rh).floor() as u32,
                (((right-dx)*sw/rw).ceil() as u32).min(image.width()),(((bottom-dy)*sh/rh).ceil() as u32).min(image.height()));
            let cropped=imageops::crop_imm(&image,x0,y0,x1-x0,y1-y0).to_image();
            let fitted=imageops::resize(&cropped,(right-left) as u32,(bottom-top) as u32,imageops::FilterType::Lanczos3);
            imageops::replace(&mut canvas,&fitted,left as i64,top as i64);
        }
    } else {
        let fitted=imageops::resize(&image,rw as u32,rh as u32,imageops::FilterType::Lanczos3);
        imageops::replace(&mut canvas,&fitted,dx as i64,dy as i64);
    }
    canvas=adjusted(canvas,package);
    if !banner && upscale {
        canvas=apply_selected_image_adjustments(DynamicImage::ImageRgba8(canvas),defaults).to_rgba8();
        let target=width.max(1800.min(width.saturating_mul(2)));
        if target != width { canvas=imageops::resize(&canvas,target,target,imageops::FilterType::Lanczos3); }
    }
    let mut body=Cursor::new(Vec::new());
    DynamicImage::ImageRgba8(canvas).write_to(&mut body,image::ImageFormat::Png).map_err(|e| e.to_string())?;
    Ok(body.into_inner())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn source(w: u32, h: u32) -> Vec<u8> {
        let image = DynamicImage::ImageRgba8(RgbaImage::from_fn(w, h, |x, _| {
            if x < w / 2 { Rgba([192, 40, 20, 255]) }
            else { Rgba([40, 120, 192, 255]) }
        }));
        let mut bytes = Cursor::new(Vec::new());
        image.write_to(&mut bytes, image::ImageFormat::Png).unwrap();
        bytes.into_inner()
    }

    #[test]
    fn artist_v351_neutral_fit_and_themed_fill_match_reference_geometry() {
        let bytes = source(200, 300);
        let config = OutputConfig::default();
        let neutral = render(&bytes, true, [0;18], [0;18], (1.0,0.0,0.0), false, false, &config).unwrap();
        let neutral = decode(&neutral).unwrap().to_rgba8();
        assert_eq!(neutral.dimensions(), (200,86));
        assert_eq!(neutral.get_pixel(0,43)[3], 0);
        assert_eq!(neutral.get_pixel(100,43)[3], 255);
        let themed = render(&bytes, true, [0;18], [0;18], (1.0,0.0,0.0), true, true, &config).unwrap();
        let themed = decode(&themed).unwrap().to_rgba8();
        assert_eq!(themed.dimensions(), (400,171));
        assert_eq!(themed.get_pixel(0,0)[3], 255);
    }

    #[test]
    fn artist_v351_portrait_fit_upscale_and_package_effects_are_independent() {
        let bytes = source(120,60);
        let config = OutputConfig::default();
        let neutral = render(&bytes, false, [0;18], [0;18], (1.0,0.0,0.0), false, false, &config).unwrap();
        let neutral = decode(&neutral).unwrap().to_rgba8();
        assert_eq!(neutral.dimensions(), (60,60));
        assert_eq!(neutral.get_pixel(0,0)[3], 255);
        let mut effects = [0;18];
        effects[index("Brightness").unwrap()] = 50;
        let mut package = [0;18];
        package[index("Vivid Color").unwrap()] = -100;
        let preview = render(&bytes, false, effects, package, (0.5,0.25,0.0), false, true, &config).unwrap();
        let saved = render(&bytes, false, effects, package, (0.5,0.25,0.0), false, true, &config).unwrap();
        assert_eq!(preview, saved);
        let preview = decode(&preview).unwrap().to_rgba8();
        assert_eq!(preview.dimensions(), (120,120));
        assert_eq!(preview.get_pixel(0,0)[3], 0);
        assert_eq!(decode(&bytes).unwrap().to_rgba8().dimensions(), (120,60));
    }
}
