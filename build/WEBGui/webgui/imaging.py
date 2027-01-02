"""The same bounded pixel pipeline serves browser previews and saved artwork."""

from __future__ import annotations

from io import BytesIO
import math

from PIL import Image, ImageEnhance, ImageFilter, ImageOps


from splined import enhancement_output_values
from splined_artist_art import ADJUSTMENT_FIELDS, AdjustmentProfile, apply_adjustments

BANNER_ASPECT = 1400 / 600
ARTIST_BANNER_WIDTH = 3840
ARTIST_PORTRAIT_IDEAL = 1800
ARTIST_UPSCALE_MAX_PERCENT = 200


FILTER_FIELDS = ("Clarity", "Vivid Color", "Warm/Cool Color", "Low/Dark Light",
                 "Soft/Sharper", "High/Low Contrast", "Portrait Mode", "Blur Background")
DETAIL_FIELDS = tuple(field.title() for field in ADJUSTMENT_FIELDS)


def apply_profile(image, values, tint, filters):
    # The original eleven controls keep their Config v5 units and order.
    if filters and any(filters.get(key) for key in FILTER_FIELDS):
        image = _adjust_rgb(image.convert("RGBA"), {key: filters.get(key, 0) for key in FILTER_FIELDS})
    return apply_adjustments(image, AdjustmentProfile(*values, tint_color=tint))


def apply_enhancement_defaults(image, output, filters=None):
    values, tint = enhancement_output_values(output)
    return apply_profile(image, values, tint, filters)


def effective_details(values):
    details = [int(value) for value in values]
    bounds = [(-20, 20)] * 7 + [(-100, 100), (-180, 180), (0, 100), (-100, 100)]
    if len(details) != len(bounds) or any(not low <= x <= high for x, (low, high) in zip(details, bounds)):
        raise ValueError("Detailed adjustment is outside its allowed range")
    sharpen, softness = details[1:3]
    details[1:3] = min(20, max(0, sharpen) + max(0, -softness)), min(20, max(0, softness) + max(0, -sharpen))
    return details


def editor_profile(image, values):
    details = effective_details(values.get(key, 0) for key in DETAIL_FIELDS)
    return apply_profile(image, details, values.get("_tint", "#FFB36B"), values)


def adjusted(source, values=None):
    values = values or {}

    with Image.open(BytesIO(source) if isinstance(source, bytes) else source) as opened:
        if opened.width * opened.height > 64 * 1024 * 1024:
            raise ValueError("Artwork exceeds the pixel limit")
        image = ImageOps.exif_transpose(opened).convert("RGBA")
    if values.get("_profile"):
        return editor_profile(image, values)
    return _adjust_rgb(image, values)


def _adjust_rgb(image, values):
    def value(name):
        result = float(values.get(name, 0) or 0)
        if not math.isfinite(result) or not -100 <= result <= 100:
            raise ValueError("Artwork adjustment is outside its allowed range")
        return result

    alpha = image.getchannel("A")
    rgb = image.convert("RGB")
    brightness = max(
        0.35,
        1
        + (
            value("Low/Dark Light")
            + value("Exposure")
            + value("Brightness")
            + value("Default") * 0.4
            + value("Gamma") * 0.35
        )
        / 220,
    )
    contrast = max(
        0.35,
        1
        + (
            value("Clarity")
            + value("High/Low Contrast")
            + value("Picture") * 0.4
            + value("Custom A") * 0.3
        )
        / 190,
    )
    saturation = max(
        0,
        1
        + (
            value("Vivid Color")
            + value("Portrait Mode") * 0.25
            + value("Custom B") * 0.4
        )
        / 120,
    )
    rgb = ImageEnhance.Brightness(rgb).enhance(brightness)
    rgb = ImageEnhance.Contrast(rgb).enhance(contrast)
    rgb = ImageEnhance.Color(rgb).enhance(saturation)
    hue = value("Hue") * 1.8 + value("Warm/Cool Color") * 0.2 + value("Custom C") * 0.5
    if hue:
        h, s, v = rgb.convert("HSV").split()
        h = h.point([(n + round(hue / 360 * 255)) % 256 for n in range(256)])
        rgb = Image.merge("HSV", (h, s, v)).convert("RGB")
    sepia = max(
        0, min(0.8, abs(value("Tint")) / 140 + max(0, value("Warm/Cool Color")) / 450)
    )
    if sepia:
        toned = rgb.convert(
            "RGB",
            (0.393, 0.769, 0.189, 0, 0.349, 0.686, 0.168, 0, 0.272, 0.534, 0.131, 0),
        )
        rgb = Image.blend(rgb, toned, sepia)
    blur = max(0, (value("Blur Background") + max(0, -value("Soft/Sharper"))) / 32)
    if blur:
        rgb = rgb.filter(ImageFilter.GaussianBlur(blur))
    sharpness = value("Soft/Sharper")
    if sharpness > 0:
        rgb = ImageEnhance.Sharpness(rgb).enhance(1 + sharpness / 30)
    image = rgb.convert("RGBA")
    image.putalpha(alpha)
    return image


def _banner_frame_size(source_size, upscale=None, *, fill=False):
    source_width, source_height = source_size
    # Preserve already fitted artwork when it is used for an explicit write.
    fitted = source_height == max(1, round(source_width / BANNER_ASPECT))
    width = source_width if fitted else min(source_width, 4096)
    if upscale is not None or fill:
        target_width, max_percent = upscale or (width, 100)
        # Measure the native side that controls fit, before padding or zoom.
        fit_side = min if fill else max
        native_fit_width = fit_side(source_width, source_height * BANNER_ASPECT)
        ceiling = math.floor(native_fit_width * max_percent / 100)
        if fill:
            width = min(width, ceiling)
        width = max(width, min(target_width, ceiling))
    return width, max(1, round(width / BANNER_ASPECT))


def _visible_banner(image, canvas_size, scaled_size, position):
    width, height = canvas_size
    scaled_width, scaled_height = scaled_size
    x, y = position
    left, top = max(0, x), max(0, y)
    right, bottom = min(width, x + scaled_width), min(height, y + scaled_height)
    canvas = Image.new("RGBA", canvas_size)
    if right <= left or bottom <= top:
        return canvas
    # Sample the visible section from the source in one pass. The off-frame
    # parts of a highly zoomed banner never need to become a large bitmap.
    source_box = (
        (left - x) * image.width / scaled_width,
        (top - y) * image.height / scaled_height,
        (right - x) * image.width / scaled_width,
        (bottom - y) * image.height / scaled_height,
    )
    visible = image.resize(
        (right - left, bottom - top), Image.Resampling.LANCZOS, box=source_box
    )
    canvas.paste(visible, (left, top))
    return canvas


def framed(image, kind, fit=None, *, banner_upscale=None):
    if kind not in {"artist", "banner"}:
        return image
    fit = fit or {}
    zoom = float(fit.get("zoom", 1))
    x = float(fit.get("x", 0))
    y = float(fit.get("y", 0))
    if (
        not all(map(math.isfinite, (zoom, x, y)))
        or not 0.5 <= zoom <= 8
        or not -100 <= x <= 100
        or not -100 <= y <= 100
    ):
        raise ValueError("Fitment is outside its allowed range")
    fill = kind == "artist" or (kind == "banner" and fit.get("fill") is True)
    if kind == "banner":
        width, height = _banner_frame_size(image.size, banner_upscale, fill=fill)
    else:
        width = height = min(image.size)
    if width * height > 64 * 1024 * 1024:
        raise ValueError("Fitted artwork exceeds the pixel limit")
    # A plain banner contains its entire source. Themed Packaging can fill
    # the frame from the center when the operator has not set a fit.
    fit_scale = max if fill else min
    scale = fit_scale(width / image.width, height / image.height) * zoom
    scaled = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    position = (
        round((width - scaled[0]) / 2 + width * x / 100),
        round((height - scaled[1]) / 2 + height * y / 100),
    )
    if kind == "banner":
        return _visible_banner(image, (width, height), scaled, position)
    if scaled[0] * scaled[1] > 64 * 1024 * 1024:
        raise ValueError("Fitment exceeds the pixel limit")
    rendered = image.resize(scaled, Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    canvas.paste(rendered, position)
    return canvas


def upscale_to_policy(image, ideal=1800, max_percent=200):
    """Enlarge proportionally toward Ideal, bounded by Config v5 percent."""
    ideal = int(ideal)
    max_percent = int(max_percent)
    if ideal < 1 or not 100 <= max_percent <= 800:
        raise ValueError("Upscale settings are outside their allowed range")
    width, height = image.size
    short_side = min(width, height)
    target = min(ideal, short_side * max_percent // 100)
    if short_side < 1 or target <= short_side:
        return image, False, short_side
    scale = target / short_side
    output_size = (max(1, round(width * scale)), max(1, round(height * scale)))
    if output_size[0] * output_size[1] > 64 * 1024 * 1024:
        raise ValueError("Upscaled artwork exceeds the pixel limit")
    return image.resize(output_size, Image.Resampling.LANCZOS), True, target


def prepare_embedded_thumbnail(image, side):
    """Match Windows COMP squaring: crop near-square art, contain wider art."""
    side = int(side)
    if not 300 <= side <= 4000:
        raise ValueError("Embedded thumbnail size must be between 300 and 4000")
    source = ImageOps.exif_transpose(image).convert("RGBA")
    opaque = Image.new("RGB", source.size, (0, 0, 0))
    opaque.paste(source, mask=source.getchannel("A"))
    deviation = abs(opaque.width - opaque.height) / max(opaque.size)
    if deviation <= 0.02:
        return ImageOps.fit(
            opaque,
            (side, side),
            method=Image.Resampling.LANCZOS,
        )
    fitted = ImageOps.contain(
        opaque,
        (side, side),
        method=Image.Resampling.LANCZOS,
    )
    canvas = Image.new("RGB", (side, side), (0, 0, 0))
    canvas.paste(
        fitted,
        ((side - fitted.width) // 2, (side - fitted.height) // 2),
    )
    return canvas


def render(
    source,
    *,
    values=None,
    package_values=None,
    fit=None,
    kind="cover",
    banner_enhancement=None,
    banner_filters=None,
    upscale=False,
    upscale_ideal=1800,
    upscale_max_percent=200,
):
    image = adjusted(source, values)
    if banner_enhancement is not None:
        image = apply_enhancement_defaults(image, banner_enhancement, banner_filters)
    banner_upscale = (ARTIST_BANNER_WIDTH, ARTIST_UPSCALE_MAX_PERCENT) if upscale and kind == "banner" else None
    image = framed(image, kind, fit, banner_upscale=banner_upscale)
    if package_values:
        image = adjusted_bytes(image, package_values)
    if upscale and kind != "banner":
        image, _, _ = upscale_to_policy(image, upscale_ideal, upscale_max_percent)
    return image


def adjusted_bytes(image, values):
    body = BytesIO()
    image.save(body, format="PNG")
    return adjusted(body.getvalue(), values)


def encode(image, format="png"):
    output = BytesIO()
    if format in {"jpeg", "jpg"}:
        canvas = Image.new("RGB", image.size, (0, 0, 0))
        if image.mode == "RGBA":
            canvas.paste(image, mask=image.getchannel("A"))
        else:
            canvas.paste(image)
        canvas.save(output, format="JPEG", quality=95)
    else:
        image.save(output, format="PNG")
    return output.getvalue()
