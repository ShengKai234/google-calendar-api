"""Tests for the factory-reset confirm and resetting panel screens."""
from pathlib import Path

from gcal_epd.render.layout import BG, HEIGHT, PALETTE, WIDTH
from gcal_epd.render.reset_screens import render_reset_confirm, render_resetting

PROJECT_ROOT = Path(__file__).resolve().parents[2]
FONT = str(PROJECT_ROOT / "assets" / "fonts" / "NotoSansCJKtc-Regular.otf")


def _colors(img):
    return {c for _, c in img.getcolors(maxcolors=WIDTH * HEIGHT)}


def _assert_uses_panel_palette(img, *required):
    """Dominant colour is the dark background; named palette colours appear.

    FreeType anti-aliases text against black into greys that are not in the
    seven-colour panel set — the same as the other screens — so we only
    require the intentional fills (header accent, body type) to be exact.
    """
    counts = img.getcolors(maxcolors=WIDTH * HEIGHT)
    assert max(counts)[1] == BG
    colors = {c for _, c in counts}
    for name in required:
        assert PALETTE[name] in colors


def test_render_reset_confirm_size_palette_and_output(tmp_path):
    out = tmp_path / "confirm.png"
    img = render_reset_confirm(15, output_path=str(out), font_path=FONT)
    assert img.size == (WIDTH, HEIGHT)
    _assert_uses_panel_palette(img, "red", "white")
    assert out.is_file() and out.stat().st_size > 0


def test_render_reset_confirm_includes_window_and_is_not_blank():
    """Different window_s values must change the drawn pixels (the number is shown)."""
    a = render_reset_confirm(15, font_path=FONT)
    b = render_reset_confirm(99, font_path=FONT)
    assert a.tobytes() != b.tobytes()
    assert PALETTE["white"] in _colors(a)
    assert PALETTE["red"] in _colors(a)


def test_render_resetting_size_palette_and_output(tmp_path):
    out = tmp_path / "resetting.png"
    img = render_resetting(output_path=str(out), font_path=FONT)
    assert img.size == (WIDTH, HEIGHT)
    _assert_uses_panel_palette(img, "orange", "white")
    assert out.is_file() and out.stat().st_size > 0
