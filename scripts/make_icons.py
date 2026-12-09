#!/usr/bin/env python3
"""Regenerate the extension's transparent, integer-scaled pixel beaker icons."""

import struct
import zlib
from pathlib import Path


SPRITE = (
    "................",
    ".....CCCCCC.....",
    ".....CCCCCC.....",
    "......WWWW......",
    "......WNNW......",
    ".....WWNNWW.....",
    "....WWNNNNWW....",
    "...WWNWNNNNWW...",
    "...WNNNNNNNNW...",
    "...WBBTTBBBBW...",
    "...WTTBBBBBTW...",
    "...WBBBTBBBBW...",
    "...WBBBBBBBBW...",
    "...WWWWWWWWWW...",
    "................",
    "................",
)
PALETTE = {
    ".": bytes((0, 0, 0, 0)),
    "C": bytes.fromhex("E89A6BFF"),
    "W": bytes.fromhex("EAF2FFFF"),
    "N": bytes.fromhex("0F1626FF"),
    "B": bytes.fromhex("3B6FD8FF"),
    "T": bytes.fromhex("5EC8E5FF"),
}
ICON_DIR = Path(__file__).resolve().parents[1] / "extension" / "icons"


def png_chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def render(scale: int) -> bytes:
    size = len(SPRITE) * scale
    rows = []
    for row in SPRITE:
        pixels = b"".join(PALETTE[pixel] * scale for pixel in row)
        rows.append((b"\x00" + pixels) * scale)  # PNG filter byte, then one RGBA row.
    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + png_chunk(b"IHDR", header)
        + png_chunk(b"IDAT", zlib.compress(b"".join(rows), level=9))
        + png_chunk(b"IEND", b"")
    )


def main() -> None:
    ICON_DIR.mkdir(parents=True, exist_ok=True)
    for scale in (1, 3, 8):
        size = len(SPRITE) * scale
        (ICON_DIR / f"pb{size}.png").write_bytes(render(scale))


if __name__ == "__main__":
    main()
