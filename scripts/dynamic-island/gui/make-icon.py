#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Pure Python stdlib generator for Dynamic Island.app capsule AppIcon.icns."""

import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path


def _png_chunk(tag: bytes, payload: bytes) -> bytes:
    crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
    return struct.pack(">I4s", len(payload), tag) + payload + struct.pack(">I", crc)


def _encode_png_rgba(width: int, height: int, rows: list[bytes]) -> bytes:
    raw = bytearray()
    for row in rows:
        raw.append(0)  # filter type 0 (None)
        raw.extend(row)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw), level=6)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )


def _sdf_round_rect(px: float, py: float, bx: float, by: float, r: float) -> float:
    qx = abs(px) - bx + r
    qy = abs(py) - by + r
    ox = qx if qx > 0.0 else 0.0
    oy = qy if qy > 0.0 else 0.0
    m = qx if qx > qy else qy
    return math.hypot(ox, oy) + (m if m < 0.0 else 0.0) - r


def _clamp01(v: float) -> float:
    if v <= 0.0:
        return 0.0
    if v >= 1.0:
        return 1.0
    return v


def _smoothstep(edge0: float, edge1: float, x: float) -> float:
    t = _clamp01((x - edge0) / (edge1 - edge0))
    return t * t * (3.0 - 2.0 * t)


def render_icon_png(size: int) -> bytes:
    """Render a crisp macOS rounded-square display icon featuring a Dynamic Island capsule."""
    inv = 1.0 / float(size)
    aa = 1.5 * inv
    rows: list[bytes] = []

    # Normalized coordinates in [-0.5, 0.5]
    # Outer macOS squircle-like rounded rect (margin ~10%, radius ~18%)
    outer_bx = 0.402
    outer_by = 0.402
    outer_r = 0.182

    # Inner display bezel frame
    screen_bx = 0.340
    screen_by = 0.255
    screen_cy = 0.015
    screen_r = 0.068

    # Dynamic Island capsule near top-center of display
    pill_bx = 0.145
    pill_by = 0.044
    pill_cy = -0.155
    pill_r = 0.044

    # Lens dot inside capsule right side
    lens_cx = 0.088
    lens_cy = pill_cy
    lens_r = 0.020

    # Status indicator dot left side of capsule
    dot_cx = -0.095
    dot_cy = pill_cy
    dot_r = 0.013

    for y in range(size):
        ny = (y + 0.5) * inv - 0.5
        t_bg = _clamp01((ny + outer_by) / (2.0 * outer_by))
        # Deep indigo-to-slate vertical gradient background
        bg_r = 26.0 + (15.0 - 26.0) * t_bg
        bg_g = 46.0 + (23.0 - 46.0) * t_bg
        bg_b = 112.0 + (54.0 - 112.0) * t_bg

        t_scr = _clamp01((ny - (screen_cy - screen_by)) / (2.0 * screen_by))
        scr_r = 68.0 + (116.0 - 68.0) * t_scr
        scr_g = 152.0 + (96.0 - 152.0) * t_scr
        scr_b = 250.0 + (238.0 - 250.0) * t_scr

        row = bytearray(size * 4)
        for x in range(size):
            nx = (x + 0.5) * inv - 0.5
            d_outer = _sdf_round_rect(nx, ny, outer_bx, outer_by, outer_r)
            alpha_outer = 1.0 - _smoothstep(-aa, aa, d_outer)
            if alpha_outer <= 0.0:
                continue

            r = bg_r
            g = bg_g
            b = bg_b

            # Subtle outer border highlight
            rim = _smoothstep(-0.016, -0.004, d_outer) * (1.0 - _smoothstep(-0.004, aa, d_outer))
            if rim > 0.0:
                r += (255.0 - r) * (0.22 * rim)
                g += (255.0 - g) * (0.22 * rim)
                b += (255.0 - b) * (0.28 * rim)

            # Inner luminous display panel
            d_scr = _sdf_round_rect(nx, ny - screen_cy, screen_bx, screen_by, screen_r)
            a_scr = 1.0 - _smoothstep(-aa, aa, d_scr)
            if a_scr > 0.0:
                # Subtle radial glow near top center
                glow = _clamp01(1.0 - math.hypot(nx * 1.4, (ny + 0.10) * 1.8) * 1.5)
                sr = scr_r + 36.0 * glow
                sg = scr_g + 42.0 * glow
                sb = scr_b + 12.0 * glow
                r = r * (1.0 - a_scr) + sr * a_scr
                g = g * (1.0 - a_scr) + sg * a_scr
                b = b * (1.0 - a_scr) + sb * a_scr

                # Display hairline bevel
                srim = _smoothstep(-0.010, -0.002, d_scr) * (1.0 - _smoothstep(-0.002, aa, d_scr))
                if srim > 0.0:
                    r += (255.0 - r) * (0.35 * srim)
                    g += (255.0 - g) * (0.35 * srim)
                    b += (255.0 - b) * (0.40 * srim)

            # Dynamic Island black floating capsule
            d_pill = _sdf_round_rect(nx, ny - pill_cy, pill_bx, pill_by, pill_r)
            a_pill = 1.0 - _smoothstep(-aa, aa, d_pill)
            if a_pill > 0.0:
                pr, pg, pb = 8.0, 10.0, 14.0
                # Soft cyan-white top edge specular on pill
                if ny < pill_cy and d_pill > -0.010:
                    spec = _smoothstep(-0.010, -0.002, d_pill) * 0.35
                    pr += (210.0 - pr) * spec
                    pg += (230.0 - pg) * spec
                    pb += (255.0 - pb) * spec
                r = r * (1.0 - a_pill) + pr * a_pill
                g = g * (1.0 - a_pill) + pg * a_pill
                b = b * (1.0 - a_pill) + pb * a_pill

                # Camera lens ring & iris inside pill
                d_lens = math.hypot(nx - lens_cx, ny - lens_cy) - lens_r
                a_lens = 1.0 - _smoothstep(-aa, aa, d_lens)
                if a_lens > 0.0:
                    lr, lg, lb = 34.0, 62.0, 128.0
                    # Inner glint
                    d_glint = math.hypot(nx - (lens_cx - 0.006), ny - (lens_cy - 0.006)) - 0.006
                    a_glint = 1.0 - _smoothstep(-aa, aa, d_glint)
                    lr = lr * (1.0 - a_glint) + 170.0 * a_glint
                    lg = lg * (1.0 - a_glint) + 215.0 * a_glint
                    lb = lb * (1.0 - a_glint) + 255.0 * a_glint
                    r = r * (1.0 - a_lens) + lr * a_lens
                    g = g * (1.0 - a_lens) + lg * a_lens
                    b = b * (1.0 - a_lens) + lb * a_lens

                # Green active dot on left side of capsule
                d_dot = math.hypot(nx - dot_cx, ny - dot_cy) - dot_r
                a_dot = 1.0 - _smoothstep(-aa, aa, d_dot)
                if a_dot > 0.0:
                    r = r * (1.0 - a_dot) + 64.0 * a_dot
                    g = g * (1.0 - a_dot) + 224.0 * a_dot
                    b = b * (1.0 - a_dot) + 144.0 * a_dot

            # Subtle toggle bar beneath display
            d_bar = _sdf_round_rect(nx, ny - 0.320, 0.130, 0.020, 0.020)
            a_bar = 1.0 - _smoothstep(-aa, aa, d_bar)
            if a_bar > 0.0:
                r = r * (1.0 - a_bar) + 230.0 * a_bar
                g = g * (1.0 - a_bar) + 238.0 * a_bar
                b = b * (1.0 - a_bar) + 255.0 * a_bar

            idx = x * 4
            row[idx] = max(0, min(255, int(r + 0.5)))
            row[idx + 1] = max(0, min(255, int(g + 0.5)))
            row[idx + 2] = max(0, min(255, int(b + 0.5)))
            row[idx + 3] = max(0, min(255, int(alpha_outer * 255.0 + 0.5)))

        rows.append(bytes(row))

    return _encode_png_rgba(size, size, rows)


def _strip_icns_info_chunk(data: bytes) -> bytes:
    if len(data) < 8 or data[:4] != b"icns":
        raise ValueError("invalid icns header")
    total_len = int.from_bytes(data[4:8], "big")
    if total_len != len(data):
        raise ValueError("icns length mismatch")
    out = bytearray()
    pos = 8
    while pos < len(data):
        if pos + 8 > len(data):
            raise ValueError("truncated icns chunk")
        tag = data[pos : pos + 4]
        size = int.from_bytes(data[pos + 4 : pos + 8], "big")
        if size < 8 or pos + size > len(data):
            raise ValueError("invalid icns chunk size")
        if tag != b"info":
            out.extend(data[pos : pos + size])
        pos += size
    return b"icns" + (8 + len(out)).to_bytes(4, "big") + bytes(out)


def main() -> int:
    if len(sys.argv) != 2:
        print(f"usage: {sys.argv[0]} <output.icns>", file=sys.stderr)
        return 2
    out_path = Path(sys.argv[1])
    out_path.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="di-icon-") as td:
        iconset = Path(td) / "AppIcon.iconset"
        iconset.mkdir()

        # Render native resolutions up to 256 directly in pure Python stdlib,
        # and derive 512 / 1024 via built-in macOS sips when available (or direct render).
        native_cache: dict[int, bytes] = {}
        for sz in (16, 32, 64, 128, 256):
            native_cache[sz] = render_icon_png(sz)

        master_256 = Path(td) / "master_256.png"
        master_256.write_bytes(native_cache[256])

        def write_size(sz: int, dest: Path) -> None:
            if sz in native_cache:
                dest.write_bytes(native_cache[sz])
                return
            if shutil.which("sips"):
                subprocess.run(
                    ["sips", "-z", str(sz), str(sz), str(master_256), "--out", str(dest)],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            else:
                dest.write_bytes(render_icon_png(sz))

        for base in (16, 32, 128, 256, 512):
            write_size(base, iconset / f"icon_{base}x{base}.png")
            write_size(base * 2, iconset / f"icon_{base}x{base}@2x.png")

        raw_icns = Path(td) / "raw.icns"
        subprocess.run(
            ["iconutil", "-c", "icns", str(iconset), "-o", str(raw_icns)],
            check=True,
        )
        cleaned = _strip_icns_info_chunk(raw_icns.read_bytes())
        out_path.write_bytes(cleaned)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
