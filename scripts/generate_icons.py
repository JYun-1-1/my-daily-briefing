"""Generate dependency-free PNG PWA icons from simple project design tokens."""

from __future__ import annotations

import binascii
import struct
import zlib
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def chunk(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", binascii.crc32(kind + payload) & 0xFFFFFFFF)


def make_icon(size: int, output: Path) -> None:
    white = (255, 255, 255, 255)
    red = (200, 16, 46, 255)
    navy = (16, 45, 80, 255)
    gold = (161, 135, 96, 255)
    pixels = [[navy for _ in range(size)] for _ in range(size)]

    def rect(x1, y1, x2, y2, color):
        for y in range(max(0, y1), min(size, y2)):
            for x in range(max(0, x1), min(size, x2)):
                pixels[y][x] = color

    def scale(value):
        return round(value * size / 512)

    for x1, y1, x2, y2, color in (
        (138, 128, 374, 384, white), (171, 165, 341, 174, gold),
        (180, 196, 204, 294, navy), (308, 196, 332, 294, navy),
        (172, 288, 215, 296, navy), (297, 288, 340, 296, navy),
        (171, 322, 341, 331, navy), (171, 344, 248, 353, red), (264, 344, 341, 353, navy),
    ):
        rect(scale(x1), scale(y1), scale(x2), scale(y2), color)
    for y in range(scale(196), scale(275)):
        progress = (y - scale(196)) / (scale(275) - scale(196))
        left, right = 194 + progress * 52, 318 - progress * 52
        rect(scale(left), y, scale(left + 20), y + 1, navy)
        rect(scale(right - 20), y, scale(right), y + 1, navy)

    raw = bytearray()
    for row in pixels:
        raw.append(0)
        for pixel in row:
            raw.extend(pixel)
    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(bytes(raw), 9))
    png += chunk(b"IEND", b"")
    output.write_bytes(png)


if __name__ == "__main__":
    icons = ROOT / "public" / "icons"
    icons.mkdir(parents=True, exist_ok=True)
    make_icon(192, icons / "icon-192.png")
    make_icon(512, icons / "icon-512.png")

