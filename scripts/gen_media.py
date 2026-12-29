#!/usr/bin/env python3
"""Generate procedural Spell Activation Overlay textures (TGA) and invoke the
Diablo 2 holy wrathful lightning sound engine (gen_sounds.py).

Pure stdlib Python (no Pillow/numpy required).
"""

from __future__ import annotations

import math
import os
import struct
import zlib

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
MEDIA_DIR = os.path.join(ROOT, "media")
SOUND_DIR = os.path.join(MEDIA_DIR, "sounds")


def clamp01(v: float) -> float:
    if v <= 0.0:
        return 0.0
    if v >= 1.0:
        return 1.0
    return v


def smoothstep(edge0: float, edge1: float, x: float) -> float:
    if edge0 == edge1:
        return 0.0
    t = clamp01((x - edge0) / (edge1 - edge0))
    return t * t * (3.0 - 2.0 * t)


def value_noise(x: float, y: float, seed: int = 17) -> float:
    xi = math.floor(x)
    yi = math.floor(y)
    xf = x - xi
    yf = y - yi
    u = xf * xf * (3.0 - 2.0 * xf)
    v = yf * yf * (3.0 - 2.0 * yf)

    def h(ix: int, iy: int) -> float:
        n = (ix * 374761393 + iy * 668265263 + seed * 1442695041) & 0xFFFFFFFF
        n = ((n ^ (n >> 13)) * 1274126177) & 0xFFFFFFFF
        n = (n ^ (n >> 16)) & 0xFFFFFFFF
        return n / 4294967295.0

    a = h(xi, yi)
    b = h(xi + 1, yi)
    c = h(xi, yi + 1)
    d = h(xi + 1, yi + 1)
    return a + (b - a) * u + (c - a) * v + (a - b - c + d) * u * v


def fbm(x: float, y: float, octaves: int = 4, seed: int = 17) -> float:
    val = 0.0
    amp = 0.5
    freq = 1.0
    norm = 0.0
    for i in range(octaves):
        val += amp * value_noise(x * freq, y * freq, seed + i * 31)
        norm += amp
        amp *= 0.5
        freq *= 2.03
    return val / norm if norm > 0 else 0.0


def write_tga(path: str, width: int, height: int, rgba_top_down: list[tuple[float, float, float, float]]) -> None:
    """Write 32-bit uncompressed BGRA TGA (bottom-left origin, matching WoW)."""
    buf = bytearray(width * height * 4)
    for y in range(height):
        src_y = height - 1 - y
        row_off = src_y * width
        dst_off = y * width * 4
        for x in range(width):
            r, g, b, a = rgba_top_down[row_off + x]
            i = dst_off + x * 4
            buf[i] = int(round(clamp01(b) * 255))
            buf[i + 1] = int(round(clamp01(g) * 255))
            buf[i + 2] = int(round(clamp01(r) * 255))
            buf[i + 3] = int(round(clamp01(a) * 255))

    header = bytearray(18)
    header[2] = 2  # uncompressed true-color
    struct.pack_into("<HH", header, 12, width, height)
    header[16] = 32
    header[17] = 0x08  # 8 alpha bits, bottom-left origin
    with open(path, "wb") as fh:
        fh.write(header)
        fh.write(buf)


def write_png_preview(path: str, width: int, height: int, rgba_top_down: list[tuple[float, float, float, float]]) -> None:
    """Write a quick RGBA PNG preview composited over dark slate so inspectable with read_file."""
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        row_off = y * width
        for x in range(width):
            r, g, b, a = rgba_top_down[row_off + x]
            # Composite onto dark navy-charcoal so additive glow reads clearly
            bg = 0.06
            cr = clamp01(bg + r * a)
            cg = clamp01(bg + g * a)
            cb = clamp01(bg + b * a)
            raw.extend((int(round(cr * 255)), int(round(cg * 255)), int(round(cb * 255)), 255))

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw), 6)
    with open(path, "wb") as fh:
        fh.write(b"\x89PNG\r\n\x1a\n")
        fh.write(chunk(b"IHDR", ihdr))
        fh.write(chunk(b"IDAT", idat))
        fh.write(chunk(b"IEND", b""))


def arc_coords(u: float, v: float) -> tuple[float, float, float, float]:
    """Map normalized pixel (u in [0,1], v in [0,1], top-down) to polar arc coords.

    Returns (signed_dr, theta, along, r) for a graceful left-side SAO crescent.
    """
    x = (u - 1.38) * 1.48
    y = (v - 0.5) * 2.18
    r = math.hypot(x, y)
    theta = math.atan2(y, -x)  # 0 at center-left horizontal, +/- at top/bottom

    max_theta = 0.86
    along = theta / max_theta  # -1 bottom tip, 0 middle, +1 top tip
    target_r = 1.14 - 0.06 * (along * along)
    dr = r - target_r  # positive = outer side, negative = inner side (toward player)
    return dr, theta, along, r


def gen_arc_segment(seg_index: int, w: int = 256, h: int = 512) -> list[tuple[float, float, float, float]]:
    """Generate one of 3 sculpted crescent segments (1=bottom, 2=middle, 3=top).

    Each segment has crisp beveled ends along the polar arc so 1 -> 2 -> 3 stacks
    read unmistakably as a 3-stage stack tracker that ignites into full SAO at 3.
    """
    # along > 0 is bottom of arc, along < 0 is top of arc.
    if seg_index == 1:
        a_min, a_max = 0.27, 1.00
    elif seg_index == 2:
        a_min, a_max = -0.29, 0.29
    else:
        a_min, a_max = -1.00, -0.27

    pixels = []
    for y in range(h):
        v = y / (h - 1)
        for x in range(w):
            u = x / (w - 1)
            dr, theta, along, _ = arc_coords(u, v)
            aa = abs(along)
            if aa >= 1.02 or along < a_min - 0.06 or along > a_max + 0.06:
                pixels.append((0.0, 0.0, 0.0, 0.0))
                continue

            # Crisp beveled segment mask along the arc
            low_edge = smoothstep(a_min - 0.04, a_min + 0.045, along) if seg_index != 3 else smoothstep(1.00, 0.48, aa)
            high_edge = smoothstep(a_max + 0.04, a_max - 0.045, along) if seg_index != 1 else smoothstep(1.00, 0.48, aa)
            seg_mask = low_edge * high_edge

            taper = math.pow(clamp01(1.0 - aa * aa), 1.05)
            n = fbm(u * 7.0, v * 12.0, octaves=3, seed=11 + seg_index * 7)

            # Bold, readable glowing crescent bar for stack-tracker clarity
            if dr < 0.0:
                sigma_in = 0.015 + 0.018 * taper
                spine = math.exp(-((dr / sigma_in) ** 2))
                halo = 0.42 * math.exp(-((-dr) / (0.055 * taper + 0.012)) ** 1.35)
            else:
                sigma_out = 0.022 + 0.030 * taper
                spine = math.exp(-((dr / sigma_out) ** 2))
                halo = 0.56 * math.exp(-((dr) / (0.110 * taper + 0.018)) ** 1.30)

            core = math.exp(-(((dr + 0.003) / (0.0085 + 0.009 * taper)) ** 2))
            rail = 0.48 * math.exp(-(((dr - 0.058 * taper - 0.012) / 0.0065) ** 2))

            edge_x = smoothstep(0.0, 0.16, u) * smoothstep(1.0, 0.86, u)
            edge_y = smoothstep(0.0, 0.08, v) * smoothstep(1.0, 0.92, v)

            val = (core * 1.25 + spine * 0.85 + halo * (0.76 + 0.30 * n) + rail) * seg_mask * edge_x * edge_y
            alpha = clamp01(val)
            lum = clamp01(0.80 + 0.20 * core)
            pixels.append((lum, lum, lum, alpha))
    return pixels


def gen_arc_base(w: int = 256, h: int = 512) -> list[tuple[float, float, float, float]]:
    """Graceful tapered glowing crescent spine (white RGB, alpha carries luminance)."""
    pixels = []
    for y in range(h):
        v = y / (h - 1)
        for x in range(w):
            u = x / (w - 1)
            dr, theta, along, _ = arc_coords(u, v)
            aa = abs(along)
            if aa >= 1.02:
                pixels.append((0.0, 0.0, 0.0, 0.0))
                continue

            taper = math.pow(clamp01(1.0 - aa * aa), 1.15)
            tip_fade = smoothstep(1.00, 0.42, aa)

            n = fbm(u * 7.0, v * 12.0, octaves=4, seed=11)
            wisp = fbm(u * 13.0 + 3.1, v * 19.0 - 0.7, octaves=3, seed=29)

            # Slim sculpted crescent: razor-sharp inner spine, delicate feathered outer halo
            if dr < 0.0:
                sigma_in = 0.012 + 0.015 * taper
                spine = math.exp(-((dr / sigma_in) ** 2))
                inner_halo = 0.38 * math.exp(-((-dr) / (0.048 * taper + 0.010)) ** 1.35)
            else:
                sigma_out = 0.018 + 0.026 * taper
                spine = math.exp(-((dr / sigma_out) ** 2))
                inner_halo = 0.50 * math.exp(-((dr) / (0.105 * taper + 0.016)) ** 1.30)

            # Crisp bright lancet core hugging the inner curve
            core = math.exp(-(((dr + 0.004) / (0.0065 + 0.0075 * taper)) ** 2))
            # Delicate sweeping outer ribbon
            ridge = 0.34 * math.exp(-(((dr - 0.054 * taper - 0.012) / (0.012 + 0.008 * taper)) ** 2)) * (0.50 + 0.70 * wisp)

            edge_x = smoothstep(0.0, 0.16, u) * smoothstep(1.0, 0.86, u)
            edge_y = smoothstep(0.0, 0.09, v) * smoothstep(1.0, 0.91, v)

            val = (core * 1.18 + spine * 0.78 + inner_halo * (0.72 + 0.36 * n) + ridge) * tip_fade * edge_x * edge_y
            alpha = clamp01(val)
            lum = clamp01(0.78 + 0.22 * core)
            pixels.append((lum, lum, lum, alpha))
    return pixels


def gen_arc_runes(w: int = 256, h: int = 512) -> list[tuple[float, float, float, float]]:
    """Ornate Paladin holy filigree: sacred parallel hairlines, diamond nodes, and ray ticks."""
    pixels = []
    for y in range(h):
        v = y / (h - 1)
        for x in range(w):
            u = x / (w - 1)
            dr, theta, along, _ = arc_coords(u, v)
            aa = abs(along)
            if aa >= 0.96:
                pixels.append((0.0, 0.0, 0.0, 0.0))
                continue

            tip_fade = smoothstep(0.92, 0.38, aa)
            taper = math.pow(clamp01(1.0 - aa * aa), 0.95)

            # Two crisp cathedral lancet lines cleanly offset from the spine
            rail_in = math.exp(-(((dr + 0.042 * taper + 0.012) / 0.0042) ** 2))
            rail_out = math.exp(-(((dr - 0.068 * taper - 0.014) / 0.0048) ** 2))

            # Delicate outer dashed sacred ring
            phase_dash = math.sin(along * 44.0)
            dash_mask = smoothstep(0.20, 0.72, phase_dash)
            rail_far = 0.58 * dash_mask * math.exp(-(((dr - 0.122 * taper - 0.018) / 0.0040) ** 2))

            # Repeating geometric diamond sigils floating on the outer sacred lane
            node_val = 0.0
            for k in range(-3, 4):
                center_a = k * 0.22
                da = abs(along - center_a) * 1.18
                dd = abs(dr - (0.095 * taper + 0.016)) * 2.15
                dist_d = da + dd
                sz = 0.062 if k == 0 else (0.044 if abs(k) <= 1 else 0.032)
                dia_fill = smoothstep(sz, sz * 0.32, dist_d) * 0.48
                dia_rim = math.exp(-(((dist_d - sz) / 0.0075) ** 2))
                node_val = max(node_val, dia_fill + dia_rim)

            # Fine starburst ray ticks radiating outward
            tick_wave = math.pow(max(0.0, math.cos(along * 38.0)), 18.0)
            tick_span = smoothstep(0.03, 0.07, dr) * smoothstep(0.20 * taper + 0.06, 0.09 * taper + 0.02, dr)
            ticks = 0.85 * tick_wave * tick_span

            # Center horizontal sacred spear flare
            center_ray = math.exp(-((along / 0.022) ** 2)) * smoothstep(-0.09, 0.02, dr) * smoothstep(0.26, 0.04, dr) * 0.92

            edge_x = smoothstep(0.0, 0.16, u) * smoothstep(1.0, 0.88, u)
            edge_y = smoothstep(0.0, 0.10, v) * smoothstep(1.0, 0.90, v)

            val = (rail_in * 0.78 + rail_out * 0.88 + rail_far + node_val * 0.95 + ticks + center_ray) * tip_fade * edge_x * edge_y
            a = clamp01(val)
            pixels.append((1.0, 1.0, 1.0, a))
    return pixels


def gen_arc_flare(w: int = 256, h: int = 512) -> list[tuple[float, float, float, float]]:
    """Blazing outward flame-like holy wisps & aura bloom for 2–3 stack escalation."""
    pixels = []
    for y in range(h):
        v = y / (h - 1)
        for x in range(w):
            u = x / (w - 1)
            dr, theta, along, _ = arc_coords(u, v)
            aa = abs(along)
            if aa >= 1.04:
                pixels.append((0.0, 0.0, 0.0, 0.0))
                continue

            taper = math.pow(clamp01(1.0 - aa * aa), 0.92)
            tip_fade = smoothstep(1.02, 0.44, aa)

            warp_x = fbm(u * 5.0, v * 8.0, octaves=3, seed=41) * 0.14
            warp_y = fbm(u * 6.0 + 4.2, v * 7.0 + 1.3, octaves=3, seed=73) * 0.14
            flames = fbm((u + warp_x) * 9.5, (v * 1.15 + warp_y - 0.18 * dr) * 11.0, octaves=4, seed=97)
            flames = math.pow(clamp01((flames - 0.28) / 0.68), 1.45)

            if dr < 0.0:
                env = math.exp(-((-dr) / (0.072 * taper + 0.016)) ** 1.50)
            else:
                env = math.exp(-((dr) / (0.21 * taper + 0.028)) ** 1.28)

            hot = 0.66 * math.exp(-(((dr - 0.016) / (0.068 * taper + 0.014)) ** 2))

            edge_x = smoothstep(0.0, 0.24, u) * smoothstep(1.0, 0.84, u)
            edge_y = smoothstep(0.0, 0.12, v) * smoothstep(1.0, 0.88, v)

            val = (env * (0.28 + 1.12 * flames) + hot * 0.56) * tip_fade * edge_x * edge_y
            a = clamp01(val)
            pixels.append((1.0, 1.0, 1.0, a))
    return pixels


def gen_halo_burst(size: int = 256) -> list[tuple[float, float, float, float]]:
    """Radial holy shockwave ring with 8 crisp starlight rays for Unleash & 3-stack climax."""
    c = (size - 1) / 2.0
    pixels = []
    for y in range(size):
        dy = (y - c) / c
        for x in range(size):
            dx = (x - c) / c
            r = math.hypot(dx, dy)
            if r > 1.0:
                pixels.append((0.0, 0.0, 0.0, 0.0))
                continue

            ang = math.atan2(dy, dx)
            # Crisp thin shockwave ring + delicate inner rune ring
            ring = math.exp(-(((r - 0.72) / 0.028) ** 2))
            ring_soft = 0.36 * math.exp(-(((r - 0.70) / 0.11) ** 2))
            inner_ring = 0.48 * math.exp(-(((r - 0.44) / 0.014) ** 2))

            # 4 needle-sharp cardinal rays + 4 gentle diagonal rays
            card = math.pow(abs(math.cos(ang * 2.0)), 34.0) * math.exp(-r * 1.9)
            diag = math.pow(abs(math.sin(ang * 2.0)), 42.0) * math.exp(-r * 2.8) * 0.65
            core = math.exp(-((r / 0.13) ** 2)) * 0.90

            edge = smoothstep(1.0, 0.82, r)
            val = (ring * 0.92 + ring_soft + inner_ring + card * 0.95 + diag + core) * edge
            pixels.append((1.0, 1.0, 1.0, clamp01(val)))
    return pixels


def gen_spark(size: int = 64) -> list[tuple[float, float, float, float]]:
    """Sharp holy ember/spark with hot center and tiny cross-glint rays."""
    c = (size - 1) / 2.0
    pixels = []
    for y in range(size):
        dy = (y - c) / c
        for x in range(size):
            dx = (x - c) / c
            r = math.hypot(dx, dy)
            if r > 1.0:
                pixels.append((0.0, 0.0, 0.0, 0.0))
                continue
            core = math.exp(-((r / 0.22) ** 2))
            halo = 0.55 * math.exp(-((r / 0.52) ** 1.5))
            # Subtle 4-point star glint
            ray_h = math.exp(-((dy / 0.065) ** 2)) * math.exp(-((dx / 0.58) ** 2))
            ray_v = math.exp(-((dx / 0.065) ** 2)) * math.exp(-((dy / 0.58) ** 2))
            edge = smoothstep(1.0, 0.72, r)
            val = (core + halo + 0.58 * (ray_h + ray_v)) * edge
            pixels.append((1.0, 1.0, 1.0, clamp01(val)))
    return pixels


def gen_mote(size: int = 64) -> list[tuple[float, float, float, float]]:
    """Soft luminous ambient holy mote orb."""
    c = (size - 1) / 2.0
    pixels = []
    for y in range(size):
        dy = (y - c) / c
        for x in range(size):
            dx = (x - c) / c
            r = math.hypot(dx, dy)
            if r > 1.0:
                pixels.append((0.0, 0.0, 0.0, 0.0))
                continue
            core = math.exp(-((r / 0.28) ** 2))
            halo = 0.65 * math.exp(-((r / 0.60) ** 1.8))
            edge = smoothstep(1.0, 0.78, r)
            pixels.append((1.0, 1.0, 1.0, clamp01((core + halo) * edge)))
    return pixels


def gen_pip_diamond(size: int = 64, hollow: bool = False) -> list[tuple[float, float, float, float]]:
    """Crisp beveled Paladin Holy Power diamond crystal (filled or hollow socket)."""
    c = (size - 1) / 2.0
    pixels = []
    for y in range(size):
        dy = (y - c) / c
        for x in range(size):
            dx = (x - c) / c
            # Tall faceted kite-diamond proportions
            dist = abs(dx) * 1.48 + abs(dy) * 1.08
            if hollow:
                outer = math.exp(-(((dist - 0.68) / 0.068) ** 2))
                inner = 0.20 * smoothstep(0.68, 0.15, dist)
                pixels.append((0.92, 0.92, 0.96, clamp01(outer * 0.85 + inner)))
            else:
                fill = smoothstep(0.72, 0.56, dist)
                # Bright upper facet sheen + hot inner core
                facet = smoothstep(0.54, 0.0, dist) * (0.68 + 0.32 * clamp01(-dy))
                rim = math.exp(-(((dist - 0.64) / 0.055) ** 2))
                glow = 0.50 * math.exp(-(((max(0.0, dist - 0.52)) / 0.24) ** 2))
                edge = smoothstep(1.02, 0.82, math.hypot(dx, dy))
                val = (fill * 0.86 + facet * 0.45 + rim * 0.65 + glow) * edge
                lum = clamp01(0.84 + 0.16 * facet)
                pixels.append((lum, lum, lum, clamp01(val)))
    return pixels



def main() -> None:
    import sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import gen_sounds

    sounds_only = "--sounds-only" in sys.argv[1:]
    textures_only = "--textures-only" in sys.argv[1:]
    os.makedirs(MEDIA_DIR, exist_ok=True)
    os.makedirs(SOUND_DIR, exist_ok=True)
    preview_dir = os.environ.get("SOR_PREVIEW_DIR")
    if preview_dir:
        os.makedirs(preview_dir, exist_ok=True)

    if not sounds_only:
        textures = [
            ("arc_seg1", 256, 512, gen_arc_segment(1, 256, 512)),
            ("arc_seg2", 256, 512, gen_arc_segment(2, 256, 512)),
            ("arc_seg3", 256, 512, gen_arc_segment(3, 256, 512)),
            ("arc_base", 256, 512, gen_arc_base(256, 512)),
            ("arc_runes", 256, 512, gen_arc_runes(256, 512)),
            ("arc_flare", 256, 512, gen_arc_flare(256, 512)),
            ("halo_burst", 256, 256, gen_halo_burst(256)),
            ("spark", 64, 64, gen_spark(64)),
            ("mote", 64, 64, gen_mote(64)),
            ("pip_diamond", 64, 64, gen_pip_diamond(64, hollow=False)),
            ("pip_diamond_bg", 64, 64, gen_pip_diamond(64, hollow=True)),
        ]

        for name, w, h, px in textures:
            out_tga = os.path.join(MEDIA_DIR, f"{name}.tga")
            write_tga(out_tga, w, h, px)
            print(f"wrote {out_tga} ({w}x{h})")
            if preview_dir:
                write_png_preview(os.path.join(preview_dir, f"{name}.png"), w, h, px)

        if preview_dir:
            cw, ch = 600, 512
            comp = [(0.04, 0.04, 0.06, 1.0)] * (cw * ch)
            tex_map = {name: (w, h, px) for name, w, h, px in textures}
            for side, ox, mirror, col, core_col in [
                ("left", 16, False, (1.0, 0.72, 0.16), (1.0, 0.96, 0.76)),
                ("right", 328, True, (0.56, 0.85, 1.0), (0.96, 0.99, 1.0)),
            ]:
                for lname, gain, lcol in [
                    ("arc_flare", 0.85, col),
                    ("arc_base", 1.00, core_col),
                    ("arc_runes", 0.80, col),
                ]:
                    tw, th, tpx = tex_map[lname]
                    for y in range(th):
                        for x in range(tw):
                            sx = (tw - 1 - x) if mirror else x
                            _, _, _, a = tpx[y * tw + sx]
                            if a <= 0.0:
                                continue
                            dx = ox + x
                            if 0 <= dx < cw:
                                br, bg, bb, _ = comp[y * cw + dx]
                                add = a * gain
                                comp[y * cw + dx] = (
                                    clamp01(br + lcol[0] * add),
                                    clamp01(bg + lcol[1] * add),
                                    clamp01(bb + lcol[2] * add),
                                    1.0,
                                )
            write_png_preview(os.path.join(preview_dir, "composite_preview.png"), cw, ch, comp)

    if not textures_only:
        gen_sounds.generate_all(SOUND_DIR)


if __name__ == "__main__":
    main()
