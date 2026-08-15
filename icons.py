"""Crisp microphone icons, shared by the tray (`tray.py`) and the app icon
builder (`make_icon.py`). Everything is drawn super-sampled and downscaled with
LANCZOS so it stays sharp at any size (the old 64px direct draw looked blurry)."""

from PIL import Image, ImageDraw

_SS = 8  # super-sampling factor


def _mic_glyph(d: ImageDraw.ImageDraw, size: int, color, width: float) -> None:
    """Draw a microphone glyph into a `size`×`size` canvas (design grid = 64u)."""
    u = size / 64.0
    cx = size / 2
    w = width * u
    # capsule body
    d.rounded_rectangle([cx - 12 * u, 7 * u, cx + 12 * u, 35 * u],
                        radius=12 * u, fill=color)
    # cradle arc (U under the capsule)
    d.arc([cx - 19 * u, 24 * u, cx + 19 * u, 51 * u],
          start=15, end=165, fill=color, width=int(w))
    # stem
    d.rounded_rectangle([cx - w / 2, 50 * u, cx + w / 2, 58 * u],
                        radius=w / 2, fill=color)
    # base
    d.rounded_rectangle([cx - 12 * u, 57 * u - w / 2, cx + 12 * u, 57 * u + w / 2],
                        radius=w / 2, fill=color)


def mic_icon(size: int, color) -> Image.Image:
    """Transparent-background microphone (used by the tray, recoloured per state)."""
    s = size * _SS
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    _mic_glyph(ImageDraw.Draw(img), s, color, width=4)
    return img.resize((size, size), Image.LANCZOS)


def _vertical_gradient(size: int, top, bottom) -> Image.Image:
    col = Image.new("RGB", (1, size))
    for y in range(size):
        t = y / (size - 1)
        col.putpixel((0, y), tuple(int(a * (1 - t) + b * t) for a, b in zip(top, bottom)))
    return col.resize((size, size))


def app_icon(size: int,
             top=(52, 211, 153), bottom=(5, 150, 105)) -> Image.Image:
    """Rounded emerald tile with a white microphone — the exe / desktop icon."""
    s = size * _SS
    tile = _vertical_gradient(s, top, bottom).convert("RGBA")
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, s - 1, s - 1],
                                           radius=int(s * 0.22), fill=255)
    out = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    out.paste(tile, (0, 0), mask)
    # white mic, slightly heavier stroke to read on the tile
    _mic_glyph(ImageDraw.Draw(out), s, (255, 255, 255, 255), width=4.5)
    return out.resize((size, size), Image.LANCZOS)
