"""
Panel screens for the two-press factory reset.

Confirm asks for a second long press within the window; Resetting is shown
by the root service while it erases data and reboots into setup.
"""
from PIL import Image, ImageDraw

from gcal_epd.render.draw import _load_font, _text, _truncate
from gcal_epd.render.layout import BG, FG, HEADER_H, HEIGHT, PADDING, PALETTE, WIDTH


def render_reset_confirm(
    window_s: int, output_path: str = "", font_path: str = "",
) -> Image.Image:
    """Warn that a second long press will erase calendars, settings and Wi-Fi."""
    img = Image.new("RGB", (WIDTH, HEIGHT), BG)
    draw = ImageDraw.Draw(img)
    xl = _load_font(font_path, 44)
    lg = _load_font(font_path, 22)
    md = _load_font(font_path, 18)

    accent = PALETTE["red"]
    draw.rounded_rectangle(
        [(PADDING, PADDING), (WIDTH - PADDING, PADDING + HEADER_H)],
        radius=14, outline=accent, width=3,
    )
    _text(draw, (PADDING + 20, PADDING + HEADER_H / 2), "Reset to setup?", xl,
          accent, anchor="lm", bold=1)

    max_w = WIDTH - 2 * PADDING - 20
    y = PADDING + HEADER_H + 36
    body = (
        f"Long-press the button again within {window_s} s to erase the "
        f"calendars, settings and saved Wi-Fi, and start setup again."
    )
    for line in _wrap(draw, body, lg, max_w):
        _text(draw, (PADDING + 20, y), line, lg, FG)
        y += 30
    y += 12
    cancel = "Any other press, or waiting, cancels."
    _text(draw, (PADDING + 20, y),
          _truncate(draw, cancel, md, max_w), md, FG)

    if output_path:
        img.save(output_path)
    return img


def render_resetting(output_path: str = "", font_path: str = "") -> Image.Image:
    """Shown while the root service erases state and reboots into setup."""
    img = Image.new("RGB", (WIDTH, HEIGHT), BG)
    draw = ImageDraw.Draw(img)
    xl = _load_font(font_path, 44)
    lg = _load_font(font_path, 22)

    accent = PALETTE["orange"]
    draw.rounded_rectangle(
        [(PADDING, PADDING), (WIDTH - PADDING, PADDING + HEADER_H)],
        radius=14, outline=accent, width=3,
    )
    _text(draw, (PADDING + 20, PADDING + HEADER_H / 2), "Resetting...", xl,
          accent, anchor="lm", bold=1)

    max_w = WIDTH - 2 * PADDING - 20
    y = PADDING + HEADER_H + 44
    body = (
        "Erasing calendars, settings and saved Wi-Fi. The display restarts "
        "into setup; this takes a few minutes."
    )
    for line in _wrap(draw, body, lg, max_w):
        _text(draw, (PADDING + 20, y), line, lg, FG)
        y += 30

    if output_path:
        img.save(output_path)
    return img


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, max_width: float) -> list[str]:
    """Split `text` into lines that fit `max_width` (word wrap)."""
    words = text.split()
    if not words:
        return [""]
    lines: list[str] = []
    current = words[0]
    for word in words[1:]:
        candidate = f"{current} {word}"
        if draw.textlength(candidate, font=font) <= max_width:
            current = candidate
        else:
            lines.append(current)
            current = word
    lines.append(current)
    return lines
