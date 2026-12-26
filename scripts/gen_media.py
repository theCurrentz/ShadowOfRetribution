#!/usr/bin/env python3
"""Generate procedural Spell Activation Overlay textures (TGA) and holy magic
sound effects (OGG Vorbis via ffmpeg) for Shadow of Retribution.

Pure stdlib Python (no Pillow/numpy required).
"""

from __future__ import annotations

import math
import os
import random
import struct
import subprocess
import tempfile
import wave
import zlib

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
MEDIA_DIR = os.path.join(ROOT, "media")
SOUND_DIR = os.path.join(MEDIA_DIR, "sounds")
SAMPLE_RATE = 44100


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


def apply_reverb(samples: list[float], wet: float = 0.28) -> list[float]:
    """Warm stereo-inspired mono Schroeder reverb tail (comb + allpass)."""
    delays_ms = [29.7, 37.1, 41.1, 43.7]
    gains = [0.74, 0.71, 0.68, 0.66]
    n = len(samples)
    comb_sum = [0.0] * n
    for ms, g in zip(delays_ms, gains):
        d = int(SAMPLE_RATE * ms / 1000.0)
        buf = [0.0] * d
        idx = 0
        lp = 0.0
        for i in range(n):
            y = buf[idx]
            # Gentle lowpass damping inside feedback loop for cathedral warmth
            lp = lp * 0.38 + y * 0.62
            buf[idx] = samples[i] + lp * g
            idx += 1
            if idx >= d:
                idx = 0
            comb_sum[i] += y * 0.25

    # One allpass diffusion pass
    ad = int(SAMPLE_RATE * 11.3 / 1000.0)
    abuf = [0.0] * ad
    aidx = 0
    ag = 0.5
    out = [0.0] * n
    for i in range(n):
        x = comb_sum[i]
        delayed = abuf[aidx]
        y = -ag * x + delayed
        abuf[aidx] = x + ag * delayed
        aidx += 1
        if aidx >= ad:
            aidx = 0
        out[i] = samples[i] * (1.0 - wet * 0.35) + y * wet
    return out


def normalize_soft(samples: list[float], peak: float = 0.86) -> list[float]:
    m = max((abs(s) for s in samples), default=1.0)
    if m < 1e-6:
        return samples
    scale = peak / m
    return [math.tanh(s * scale * 1.15) / math.tanh(1.15) * peak for s in samples]


def add_bell_note(
    buf: list[float],
    start_s: float,
    freq: float,
    amp: float,
    decay_s: float,
    bright: float = 1.0,
    attack_s: float = 0.008,
) -> None:
    """Add a luminous harmonic bell tone with subtle chorus detune."""
    start_i = int(start_s * SAMPLE_RATE)
    n = len(buf)
    partials = [
        (1.000, 1.00, 1.00),
        (1.003, 0.28, 1.05),   # subtle shimmer chorus
        (2.000, 0.42 * bright, 0.65),
        (2.998, 0.22 * bright, 0.42),
        (4.010, 0.14 * bright, 0.30),
        (5.400, 0.06 * bright, 0.20),
    ]
    dur_s = min(decay_s * 5.0, (n - start_i) / SAMPLE_RATE)
    if dur_s <= 0:
        return
    count = int(dur_s * SAMPLE_RATE)
    two_pi = 2.0 * math.pi
    for i in range(count):
        t = i / SAMPLE_RATE
        atk = 1.0 - math.exp(-t / max(attack_s, 0.001))
        val = 0.0
        for ratio, pamp, dscale in partials:
            env = math.exp(-t / (decay_s * dscale))
            val += math.sin(two_pi * freq * ratio * t) * pamp * env
        buf[start_i + i] += val * atk * amp


def add_pad_swell(buf: list[float], start_s: float, freqs: list[float], amp: float, dur_s: float) -> None:
    """Warm ethereal choir-like harmonic swell."""
    start_i = int(start_s * SAMPLE_RATE)
    count = min(int(dur_s * SAMPLE_RATE), len(buf) - start_i)
    two_pi = 2.0 * math.pi
    for i in range(count):
        t = i / SAMPLE_RATE
        u = t / dur_s
        env = math.sin(math.pi * clamp01(u)) ** 1.4
        val = 0.0
        for idx, f in enumerate(freqs):
            det = 1.0 + (idx % 2 * 2 - 1) * 0.0022
            val += (
                0.65 * math.sin(two_pi * f * t)
                + 0.35 * math.sin(two_pi * f * det * t)
                + 0.16 * math.sin(two_pi * f * 2.0 * t)
            )
        buf[start_i + i] += (val / max(len(freqs), 1)) * env * amp


def add_shimmer_whoosh(buf: list[float], start_s: float, dur_s: float, amp: float, seed: int, brightness: float = 0.5) -> None:
    """Silky bandpass-swept golden sparkle whoosh."""
    rng = random.Random(seed)
    start_i = int(start_s * SAMPLE_RATE)
    count = min(int(dur_s * SAMPLE_RATE), len(buf) - start_i)
    lp1 = 0.0
    lp2 = 0.0
    for i in range(count):
        u = i / max(count - 1, 1)
        env = math.pow(clamp01(u / 0.18), 1.3) * math.exp(-max(0.0, u - 0.18) * 3.8)
        white = rng.uniform(-1.0, 1.0)
        # Sweep filter cutoff from crisp mid-high down gently
        c1 = 0.10 + brightness * 0.25 * (1.0 - 0.65 * u)
        lp1 += (white - lp1) * c1
        hp = white - lp1
        c2 = 0.04 + 0.18 * (1.0 - 0.5 * u)
        lp2 += (hp - lp2) * c2
        buf[start_i + i] += lp2 * env * amp


def make_stack_sound(tier: int, profile: str) -> list[float]:
    """Synthesize holy chime cues for stacks 1, 2, 3 and unleash burst."""
    is_rgt = (profile == "righteousness")
    # Command: warm D-major solar bells; Righteousness: brighter E-major celestial chimes
    base_root = 659.25 if is_rgt else 587.33  # E5 vs D5
    bright = 1.18 if is_rgt else 0.90

    if tier == 1:
        dur = 0.72
        buf = [0.0] * int(dur * SAMPLE_RATE)
        add_bell_note(buf, 0.00, base_root, 0.48, 0.22, bright=bright)
        add_bell_note(buf, 0.03, base_root * 2.0, 0.16, 0.14, bright=bright * 1.1)
        buf = apply_reverb(buf, wet=0.22)
        return normalize_soft(buf, 0.58)

    if tier == 2:
        dur = 0.90
        buf = [0.0] * int(dur * SAMPLE_RATE)
        add_bell_note(buf, 0.00, base_root, 0.34, 0.24, bright=bright)
        add_bell_note(buf, 0.045, base_root * 1.498, 0.46, 0.28, bright=bright * 1.08)
        add_bell_note(buf, 0.075, base_root * 2.996, 0.14, 0.16, bright=bright)
        buf = apply_reverb(buf, wet=0.28)
        return normalize_soft(buf, 0.68)

    if tier == 3:
        dur = 1.48
        buf = [0.0] * int(dur * SAMPLE_RATE)
        # Resonant holy major-9th bell arpeggio + ethereal swell
        add_bell_note(buf, 0.00, base_root * 0.5, 0.32, 0.62, bright=bright * 0.7, attack_s=0.015)
        add_bell_note(buf, 0.00, base_root, 0.42, 0.44, bright=bright)
        add_bell_note(buf, 0.035, base_root * 1.2599, 0.38, 0.48, bright=bright)  # major 3rd
        add_bell_note(buf, 0.070, base_root * 1.4983, 0.44, 0.52, bright=bright * 1.08)  # 5th
        add_bell_note(buf, 0.105, base_root * 2.0, 0.42, 0.58, bright=bright * 1.15)  # octave
        add_bell_note(buf, 0.130, base_root * 2.5198, 0.22, 0.40, bright=bright * 1.25)  # shimmering 10th
        add_pad_swell(buf, 0.00, [base_root * 0.5, base_root, base_root * 1.4983], 0.22, 1.05)
        add_shimmer_whoosh(buf, 0.00, 0.60, 0.18, seed=103 if is_rgt else 101, brightness=0.85 if is_rgt else 0.55)
        buf = apply_reverb(buf, wet=0.36)
        return normalize_soft(buf, 0.84)

    # Unleash (tier == 4): dramatic radiant release!
    dur = 1.22
    buf = [0.0] * int(dur * SAMPLE_RATE)
    add_shimmer_whoosh(buf, 0.00, 0.72, 0.52, seed=211 if is_rgt else 209, brightness=0.95 if is_rgt else 0.62)
    # Warm low holy sub-boom dropping subtly for impact weight
    sub_n = int(0.42 * SAMPLE_RATE)
    two_pi = 2.0 * math.pi
    f0 = 155.0 if is_rgt else 138.0
    phase = 0.0
    for i in range(sub_n):
        t = i / SAMPLE_RATE
        freq = f0 * math.exp(-t * 2.8) + 52.0
        phase += two_pi * freq / SAMPLE_RATE
        env = (1.0 - math.exp(-t / 0.006)) * math.exp(-t / 0.15)
        buf[i] += math.sin(phase) * env * 0.42
    # Sparkling ascending discharge burst
    add_bell_note(buf, 0.00, base_root * 1.4983, 0.40, 0.34, bright=bright * 1.2, attack_s=0.003)
    add_bell_note(buf, 0.025, base_root * 2.0, 0.46, 0.38, bright=bright * 1.25, attack_s=0.003)
    add_bell_note(buf, 0.055, base_root * 2.9966, 0.34, 0.42, bright=bright * 1.30, attack_s=0.003)
    add_bell_note(buf, 0.090, base_root * 4.0, 0.18, 0.32, bright=bright * 1.35, attack_s=0.003)
    buf = apply_reverb(buf, wet=0.38)
    return normalize_soft(buf, 0.88)


def write_ogg(path: str, samples: list[float]) -> None:
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        wav_path = tmp.name
    try:
        with wave.open(wav_path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(SAMPLE_RATE)
            pcm = struct.pack("<" + "h" * len(samples), *[int(max(-32767, min(32767, round(s * 32767)))) for s in samples])
            wf.writeframes(pcm)
        # Native ffmpeg vorbis encoder works reliably in stereo (-ac 2) with -strict -2.
        subprocess.run(
            [
                "ffmpeg", "-y", "-loglevel", "error",
                "-i", wav_path,
                "-ac", "2",
                "-c:a", "vorbis", "-strict", "-2",
                "-b:a", "96k",
                path,
            ],
            check=True,
        )
    finally:
        if os.path.exists(wav_path):
            os.remove(wav_path)


def main() -> None:
    os.makedirs(MEDIA_DIR, exist_ok=True)
    os.makedirs(SOUND_DIR, exist_ok=True)
    preview_dir = os.environ.get("SOR_PREVIEW_DIR")
    if preview_dir:
        os.makedirs(preview_dir, exist_ok=True)

    textures = [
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

    # Also render a composite tinted preview (left golden Command + right azure Righteousness) if requested.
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

    sounds = [
        ("stack_1_command", 1, "command"),
        ("stack_2_command", 2, "command"),
        ("stack_3_command", 3, "command"),
        ("unleash_command", 4, "command"),
        ("stack_1_righteousness", 1, "righteousness"),
        ("stack_2_righteousness", 2, "righteousness"),
        ("stack_3_righteousness", 3, "righteousness"),
        ("unleash_righteousness", 4, "righteousness"),
    ]
    for name, tier, profile in sounds:
        out_ogg = os.path.join(SOUND_DIR, f"{name}.ogg")
        write_ogg(out_ogg, make_stack_sound(tier, profile))
        print(f"wrote {out_ogg}")


if __name__ == "__main__":
    main()
