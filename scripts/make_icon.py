"""Draw Daybook's app icon: the sidebar's four sound-wave bars, white on a cobalt tile.

Writes frontend/public/daybook.ico (window, taskbar, desktop shortcut),
frontend/public/favicon.png (browser tab, tray) and frontend/public/daybook-mac.png
(the Mac app icon). Needs only numpy. Run: python scripts/make_icon.py
"""

import struct
import zlib
from pathlib import Path

import numpy as np

COBALT = (0x24, 0x43, 0xC8)
WHITE = (0xFF, 0xFF, 0xFF)
# Bars from the sidebar logo (22-unit grid): x, width, height; all centered vertically.
BARS = [(1, 3, 6), (6, 3, 16), (11, 3, 10), (16, 3, 4)]
GROUP_W, GROUP_H, GROUP_X0 = 18, 16, 1
SIZES = [16, 20, 24, 32, 40, 48, 64, 128, 256]
# Vite copies public/ into src/daybook/web on every build.
OUT = Path(__file__).resolve().parent.parent / "frontend" / "public"


def rounded_rect(xs, ys, x0, y0, x1, y1, r):
    """Coverage mask (bool) of a rounded rectangle at the sample points."""
    cx = np.clip(xs, x0 + r, x1 - r)
    cy = np.clip(ys, y0 + r, y1 - r)
    return (xs >= x0) & (xs <= x1) & (ys >= y0) & (ys <= y1) & ((xs - cx) ** 2 + (ys - cy) ** 2 <= r * r)


def render(size: int, ss: int = 8) -> np.ndarray:
    n = size * ss
    coords = (np.arange(n) + 0.5) / ss  # sample centers in pixel units
    xs, ys = np.meshgrid(coords, coords)
    tile = rounded_rect(xs, ys, 0, 0, size, size, size * 0.225)

    # Small icons get slightly bigger bars so they stay legible.
    fill = 0.70 if size <= 24 else 0.62
    scale = size * fill / GROUP_W
    ox = (size - GROUP_W * scale) / 2 - GROUP_X0 * scale
    mid = size / 2
    bars = np.zeros_like(tile)
    for x, w, h in BARS:
        x0, x1 = ox + x * scale, ox + (x + w) * scale
        y0, y1 = mid - h * scale / 2, mid + h * scale / 2
        bars |= rounded_rect(xs, ys, x0, y0, x1, y1, w * scale / 2)

    def coverage(mask):
        return mask.reshape(size, ss, size, ss).mean(axis=(1, 3))

    alpha = coverage(tile)
    white = coverage(bars & tile)
    rgb = np.zeros((size, size, 3))
    for i in range(3):
        # Premultiplied mix inside the tile, then un-premultiply.
        num = white * WHITE[i] + (alpha - white) * COBALT[i]
        rgb[..., i] = np.divide(num, alpha, out=np.zeros_like(num), where=alpha > 0)
    rgba = np.dstack([rgb, alpha * 255]).round().clip(0, 255).astype(np.uint8)
    return rgba


def png_bytes(rgba: np.ndarray) -> bytes:
    h, w, _ = rgba.shape
    raw = b"".join(b"\x00" + rgba[y].tobytes() for y in range(h))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")


def ico_bytes(images: list[tuple[int, bytes]]) -> bytes:
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries, blobs = b"", b""
    for size, data in images:
        dim = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
        blobs += data
    return header + entries + blobs


def mac_icon(size: int = 1024) -> np.ndarray:
    """macOS app icons sit on a transparent canvas with a margin around the tile."""
    inner = round(size * 824 / 1024)
    canvas = np.zeros((size, size, 4), dtype=np.uint8)
    pad = (size - inner) // 2
    canvas[pad : pad + inner, pad : pad + inner] = render(inner, ss=4)
    return canvas


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    images = [(s, png_bytes(render(s))) for s in SIZES]
    (OUT / "daybook.ico").write_bytes(ico_bytes(images))
    (OUT / "favicon.png").write_bytes(png_bytes(render(64)))
    # install.sh turns this into the Mac app icon (daybook.icns) with sips and iconutil.
    (OUT / "daybook-mac.png").write_bytes(png_bytes(mac_icon()))
    print(f"Wrote {OUT / 'daybook.ico'}, favicon.png and daybook-mac.png")


if __name__ == "__main__":
    main()
