from __future__ import annotations

import argparse
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
SUPERSAMPLE = 16

# Match the dark-theme in-app logo gradient:
# linear-gradient(145deg, var(--accent), var(--accent-strong))
ACCENT_START = (255, 138, 80)  # #ff8a50
ACCENT_END = (237, 117, 58)  # #ed753a
LETTER_COLOR = (255, 255, 255)


def _font_candidates() -> tuple[str, ...]:
    windows_fonts = Path(r"C:\Windows\Fonts")
    return (
        str(windows_fonts / "SegUIVar.ttf"),
        str(windows_fonts / "segoeuib.ttf"),
        str(windows_fonts / "seguisb.ttf"),
    )


def _load_font(size: int) -> ImageFont.FreeTypeFont:
    for candidate in _font_candidates():
        path = Path(candidate)
        if not path.is_file():
            continue
        font = ImageFont.truetype(str(path), size)
        if path.name.lower() == "seguivar.ttf":
            try:
                # CSS uses font-weight 750; the variable font tops out at 700.
                font.set_variation_by_axes([700, 20])
            except (AttributeError, OSError):
                pass
        return font
    raise RuntimeError("找不到 Segoe UI 字体，无法生成 NodeScope 图标。")


def _gradient_base(size: int = 512) -> Image.Image:
    """Build a linear gradient matching CSS linear-gradient(145deg, ...)."""

    angle = math.radians(145.0)
    dx = math.sin(angle)
    dy = -math.cos(angle)
    min_projection = min(0.0, dx) + min(0.0, dy)
    max_projection = max(0.0, dx) + max(0.0, dy)
    span = max_projection - min_projection
    pixels: list[tuple[int, int, int]] = []
    for y in range(size):
        ty = y / (size - 1)
        for x in range(size):
            tx = x / (size - 1)
            position = (tx * dx + ty * dy - min_projection) / span
            position = max(0.0, min(1.0, position))
            pixels.append(
                (
                    round(
                        ACCENT_START[0]
                        + (ACCENT_END[0] - ACCENT_START[0]) * position
                    ),
                    round(
                        ACCENT_START[1]
                        + (ACCENT_END[1] - ACCENT_START[1]) * position
                    ),
                    round(
                        ACCENT_START[2]
                        + (ACCENT_END[2] - ACCENT_START[2]) * position
                    ),
                )
            )
    result = Image.new("RGB", (size, size))
    result.putdata(pixels)
    return result


def _render_letter_mask(side: int) -> Image.Image:
    """Render the narrow bold N used in the app and crop to its ink bounds."""

    # Natural Segoe UI Bold N is wider than tall. The in-app CSS glyph appears
    # narrower because of the font size/weight combination; compress the ink
    # horizontally while keeping the vertical stems clean and legible.
    font = _load_font(max(8, round(side * 0.65)))
    probe = Image.new("L", (1, 1), 0)
    bbox = ImageDraw.Draw(probe).textbbox((0, 0), "N", font=font)
    left, top, right, bottom = bbox
    ink_width = max(1, right - left)
    ink_height = max(1, bottom - top)
    glyph = Image.new("L", (ink_width, ink_height), 0)
    ImageDraw.Draw(glyph).text(
        (-left, -top),
        "N",
        font=font,
        fill=255,
    )
    target_width = max(1, round(side * 0.36))
    target_height = max(1, round(side * 0.40))
    return glyph.resize(
        (target_width, target_height),
        Image.Resampling.LANCZOS,
    )


def render_frame(size: int) -> Image.Image:
    """Render one ICO frame with halo-free alpha and clean rounded corners."""

    scale = SUPERSAMPLE
    canvas_side = size * scale
    inset = max(1, round(size * 0.05))
    shape_side = size - inset * 2
    high_inset = inset * scale
    high_shape_side = shape_side * scale
    high_right = canvas_side - high_inset - 1
    radius = round(high_shape_side * 0.265)

    # Keep RGB fully defined beyond the transparent edge. The alpha mask is
    # downsampled separately, so transparent pixels cannot bleed black/cyan
    # into the antialiased boundary (the artifact visible in the old icon).
    rgb = _gradient_base().resize(
        (canvas_side, canvas_side),
        Image.Resampling.BICUBIC,
    )
    letter_mask = _render_letter_mask(high_shape_side)
    letter_x = (canvas_side - letter_mask.width) // 2
    letter_y = (canvas_side - letter_mask.height) // 2
    white = Image.new("RGB", letter_mask.size, LETTER_COLOR)
    rgb.paste(white, (letter_x, letter_y), letter_mask)

    alpha_high = Image.new("L", (canvas_side, canvas_side), 0)
    ImageDraw.Draw(alpha_high).rounded_rectangle(
        (high_inset, high_inset, high_right, high_right),
        radius=radius,
        fill=255,
    )

    # BOX is exact area averaging at integer supersampling factors: smooth
    # geometric antialiasing without negative/positive ringing halos.
    rgb_small = rgb.resize((size, size), Image.Resampling.BOX)
    alpha_small = alpha_high.resize((size, size), Image.Resampling.BOX)
    rgb_small.putalpha(alpha_small)
    return rgb_small


def save_ico(output: Path) -> None:
    frames = [render_frame(size) for size in SIZES]
    frames[-1].save(
        output,
        format="ICO",
        sizes=[(size, size) for size in SIZES],
        append_images=frames[:-1],
    )


def save_preview(output: Path) -> None:
    """Create a contact sheet for visual inspection on a dark background."""

    preview_sizes = (16, 20, 24, 32, 48, 64, 128, 256)
    scaled: list[tuple[int, Image.Image]] = []
    for size in preview_sizes:
        frame = render_frame(size)
        zoom = 3 if size <= 32 else 2 if size <= 64 else 1
        scaled.append(
            (size, frame.resize((size * zoom, size * zoom), Image.Resampling.NEAREST))
        )
    width = sum(image.width for _, image in scaled) + 20 * (len(scaled) + 1)
    height = max(image.height for _, image in scaled) + 64
    sheet = Image.new("RGB", (width, height), (20, 22, 30))
    x = 20
    draw = ImageDraw.Draw(sheet)
    for size, image in scaled:
        y = 20 + (max(item.height for _, item in scaled) - image.height)
        sheet.paste(image, (x, y), image)
        draw.text((x, height - 28), f"{size}px", fill=(235, 235, 240))
        x += image.width + 20
    sheet.save(output)


def main() -> None:
    parser = argparse.ArgumentParser(description="生成 NodeScope 多尺寸应用图标")
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).resolve().parent.parent / "assets" / "nodescope.ico",
    )
    parser.add_argument("--preview", type=Path)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    save_ico(args.output)
    if args.preview:
        args.preview.parent.mkdir(parents=True, exist_ok=True)
        save_preview(args.preview)


if __name__ == "__main__":
    main()
