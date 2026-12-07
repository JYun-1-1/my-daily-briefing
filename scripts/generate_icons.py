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
    blue = (139, 201, 238, 255)
    red = (200, 16, 46, 255)
    navy = (3, 32, 47, 255)
    pixels = [[white for _ in range(size)] for _ in range(size)]

    def rect(x1, y1, x2, y2, color):
        for y in range(max(0, y1), min(size, y2)):
            for x in range(max(0, x1), min(size, x2)):
                pixels[y][x] = color

    unit = size / 512
    rect(int(64 * unit), int(116 * unit), int(448 * unit), int(140 * unit), blue)
    rect(int(64 * unit), int(372 * unit), int(448 * unit), int(396 * unit), red)
    rect(int(120 * unit), int(184 * unit), int(170 * unit), int(336 * unit), navy)
    rect(int(342 * unit), int(184 * unit), int(392 * unit), int(336 * unit), navy)
    for y in range(int(184 * unit), int(306 * unit)):
        progress = (y - int(184 * unit)) / max(1, int(122 * unit))
        left = int((170 + progress * 86) * unit)
        right = int((342 - progress * 86) * unit)
        rect(left, y, min(size, left + max(1, int(16 * unit))), y + 1, navy)
        rect(max(0, right - max(1, int(16 * unit))), y, right, y + 1, navy)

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

