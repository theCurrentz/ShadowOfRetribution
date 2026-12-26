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


def apply_reverb(samples: list[float], wet: float = 0.08) -> list[float]:
    """Tight, dark micro-room ambience so stacked bass stays punchy and never swooshes."""
    delays_ms = [17.3, 23.9, 29.3]
    gains = [0.48, 0.44, 0.40]
    n = len(samples)
    comb_sum = [0.0] * n
    for ms, g in zip(delays_ms, gains):
        d = int(SAMPLE_RATE * ms / 1000.0)
        buf = [0.0] * d
        idx = 0
        lp = 0.0
        for i in range(n):
            y = buf[idx]
            lp = lp * 0.55 + y * 0.45  # warm/dark damping
            buf[idx] = samples[i] + lp * g
            idx += 1
            if idx >= d:
                idx = 0
            comb_sum[i] += y * 0.33
    return [samples[i] * (1.0 - wet * 0.20) + comb_sum[i] * wet for i in range(n)]


def soft_drive(x: float, drive: float = 1.9, asym: float = 0.04) -> float:
    """Warm analog console/tube saturation for thick stacked tone."""
    y = x * drive + asym * (x * drive) * (x * drive)
    return math.tanh(y) / math.tanh(drive)


def normalize_stereo(left: list[float], right: list[float], drive: float = 1.35, peak: float = 0.92) -> tuple[list[float], list[float]]:
    m = max(max((abs(s) for s in left), default=1.0), max((abs(s) for s in right), default=1.0))
    if m < 1e-6:
        return left, right
    inv = 1.0 / m
    dl = [soft_drive(s * inv, drive=drive, asym=0.02) for s in left]
    dr = [soft_drive(s * inv, drive=drive, asym=0.02) for s in right]
    m2 = max(max((abs(s) for s in dl), default=1.0), max((abs(s) for s in dr), default=1.0))
    scale = peak / m2
    return [s * scale for s in dl], [s * scale for s in dr]


def biquad_lowpass_static(samples: list[float], cutoff_hz: float) -> list[float]:
    """Butterworth Q=0.707 non-resonant lowpass (zero swooshy peak!)."""
    w0 = 2.0 * math.pi * max(40.0, min(cutoff_hz, SAMPLE_RATE * 0.42)) / SAMPLE_RATE
    cos_w0 = math.cos(w0)
    alpha = math.sin(w0) / math.sqrt(2.0)  # Q = 0.7071 flat response
    b0 = (1.0 - cos_w0) * 0.5
    b1 = 1.0 - cos_w0
    b2 = (1.0 - cos_w0) * 0.5
    a0 = 1.0 + alpha
    a1 = -2.0 * cos_w0
    a2 = 1.0 - alpha
    b0 /= a0
    b1 /= a0
    b2 /= a0
    a1 /= a0
    a2 /= a0
    x1 = x2 = y1 = y2 = 0.0
    out = [0.0] * len(samples)
    for i, x0 in enumerate(samples):
        y0 = b0 * x0 + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
        x2, x1 = x1, x0
        y2, y1 = y1, y0
        out[i] = y0
    return out


def biquad_highpass_static(samples: list[float], cutoff_hz: float) -> list[float]:
    """Clean Q=0.707 highpass to keep upper click tight and non-muddy."""
    w0 = 2.0 * math.pi * max(20.0, min(cutoff_hz, SAMPLE_RATE * 0.42)) / SAMPLE_RATE
    cos_w0 = math.cos(w0)
    alpha = math.sin(w0) / math.sqrt(2.0)
    b0 = (1.0 + cos_w0) * 0.5
    b1 = -(1.0 + cos_w0)
    b2 = (1.0 + cos_w0) * 0.5
    a0 = 1.0 + alpha
    a1 = -2.0 * cos_w0
    a2 = 1.0 - alpha
    b0 /= a0
    b1 /= a0
    b2 /= a0
    a1 /= a0
    a2 /= a0
    x1 = x2 = y1 = y2 = 0.0
    out = [0.0] * len(samples)
    for i, x0 in enumerate(samples):
        y0 = b0 * x0 + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
        x2, x1 = x1, x0
        y2, y1 = y1, y0
        out[i] = y0
    return out


def add_supersaw_stereo(
    left: list[float],
    right: list[float],
    start_s: float,
    dur_s: float,
    freq: float,
    amp: float,
    spread_cents: float = 26.0,
    voices: int = 7,
    cutoff_hz: float = 1850.0,
    attack_s: float = 0.004,
    hold_s: float = 0.06,
    decay_s: float = 0.16,
    sub_amp: float = 0.65,
    pitch_drop_semitones: float = 0.0,
    seed: int = 1,
    pulse_mix: float = 0.25,
) -> None:
    """Wide true-stereo stacked unison supersaw + square/sine sub-bass stab.

    Opens immediately at full weight (flat Q=0.707 filter, zero resonant swoosh!).
    """
    rng = random.Random(seed)
    start_i = int(start_s * SAMPLE_RATE)
    n = min(int(dur_s * SAMPLE_RATE), len(left) - start_i)
    if n <= 0:
        return

    # Build symmetric detune offsets across voices (e.g. -26 .. 0 .. +26 cents)
    detunes = []
    pans = []
    for v in range(voices):
        norm = (v / max(voices - 1, 1)) * 2.0 - 1.0  # -1..+1
        detunes.append(2.0 ** ((norm * spread_cents) / 1200.0))
        # Alternate L/R stereo width while keeping center voice dead center
        if abs(norm) < 0.05:
            pans.append(0.5)
        else:
            pans.append(0.5 + (0.49 if v % 2 == 0 else -0.49) * abs(norm) ** 0.55)

    phases = [rng.random() for _ in range(voices)]
    sub_phase_sq = 0.0
    sub_phase_sin = 0.0
    chorus_rate = rng.uniform(1.6, 2.5)
    raw_l = [0.0] * n
    raw_r = [0.0] * n
    two_pi = 2.0 * math.pi
    v_norm = 1.0 / math.sqrt(voices)

    for i in range(n):
        t = i / SAMPLE_RATE
        # Subtle punchy pitch drop on attack only (e.g. 0-1.5 semitones, NOT a sweep)
        if pitch_drop_semitones != 0.0:
            f_inst = freq * (2.0 ** ((pitch_drop_semitones / 12.0) * math.exp(-t / 0.045)))
        else:
            f_inst = freq

        # Gentle slow stereo chorus drift (keeps stack lush & alive without swoosh)
        lfo = math.sin(two_pi * chorus_rate * t)
        sl = 0.0
        sr = 0.0
        for v in range(voices):
            drift = 1.0 + 0.0012 * lfo * (1 if v % 2 == 0 else -1)
            inc = (f_inst * detunes[v] * drift) / SAMPLE_RATE
            p = (phases[v] + inc) % 1.0
            phases[v] = p
            saw = 2.0 * p - 1.0
            if pulse_mix > 0.0:
                sq = 1.0 if p < 0.5 else -1.0
                osc = saw * (1.0 - pulse_mix) + sq * pulse_mix
            else:
                osc = saw
            pan = pans[v]
            sl += osc * (1.0 - pan)
            sr += osc * pan

        sl *= v_norm
        sr *= v_norm

        # Thick dual sub-bass: centered sine fundamental (-1 oct) + subtle square growl
        sub_inc = (f_inst * 0.5) / SAMPLE_RATE
        sub_phase_sin = (sub_phase_sin + sub_inc) % 1.0
        sub_phase_sq = (sub_phase_sq + (f_inst * 0.5) / SAMPLE_RATE) % 1.0
        sub = (
            math.sin(two_pi * sub_phase_sin) * 0.78
            + (0.36 if sub_phase_sq < 0.5 else -0.36) * 0.32
        ) * sub_amp

        raw_l[i] = soft_drive(sl * 1.15 + sub * 0.72, drive=1.55, asym=0.03)
        raw_r[i] = soft_drive(sr * 1.15 + sub * 0.72, drive=1.55, asym=0.03)

    # Flat non-resonant lowpass to tame harsh digital aliasing while keeping full body
    filt_l = biquad_lowpass_static(raw_l, cutoff_hz)
    filt_r = biquad_lowpass_static(raw_r, cutoff_hz)

    for i in range(n):
        t = i / SAMPLE_RATE
        atk = 1.0 - math.exp(-t / max(attack_s, 0.001))
        if t <= hold_s:
            env = 1.0
        else:
            env = math.exp(-(t - hold_s) / max(decay_s, 0.01))
        # Crisp micro-fade at end so zero click
        u = i / max(n - 1, 1)
        tail = smoothstep(1.0, 0.90, u)
        g = atk * env * tail * amp
        left[start_i + i] += filt_l[i] * g
        right[start_i + i] += filt_r[i] * g


def add_techno_kick_sub(
    left: list[float],
    right: list[float],
    start_s: float,
    dur_s: float,
    f_top: float,
    f_root: float,
    amp: float,
    drive: float = 2.0,
) -> None:
    """Tight, deep techno sub-bass punch (centered mono low end)."""
    start_i = int(start_s * SAMPLE_RATE)
    n = min(int(dur_s * SAMPLE_RATE), len(left) - start_i)
    if n <= 0:
        return
    two_pi = 2.0 * math.pi
    phase = 0.0
    for i in range(n):
        t = i / SAMPLE_RATE
        # Fast exponential kick pitch drop -> settles squarely on deep root bass
        freq = f_root + (f_top - f_root) * math.exp(-t / 0.022)
        phase += two_pi * freq / SAMPLE_RATE
        env = (1.0 - math.exp(-t / 0.0018)) * math.exp(-t / (dur_s * 0.42))
        tail = smoothstep(1.0, 0.85, i / max(n - 1, 1))
        val = soft_drive(math.sin(phase), drive=drive, asym=0.05) * env * tail * amp
        left[start_i + i] += val
        right[start_i + i] += val


def add_tight_click(left: list[float], right: list[float], start_s: float, amp: float, seed: int, cutoff: float = 2600.0) -> None:
    """Ultra-short 12ms percussive attack snap (zero swoosh tail)."""
    n = int(0.018 * SAMPLE_RATE)
    start_i = int(start_s * SAMPLE_RATE)
    n = min(n, len(left) - start_i)
    if n <= 0:
        return
    rng = random.Random(seed)
    raw = [rng.uniform(-1.0, 1.0) for _ in range(n)]
    filt = biquad_highpass_static(biquad_lowpass_static(raw, cutoff * 1.4), cutoff * 0.45)
    for i in range(n):
        t = i / SAMPLE_RATE
        env = math.exp(-t / 0.0032)
        v = soft_drive(filt[i] * 2.4, drive=2.0) * env * amp
        left[start_i + i] += v
        right[start_i + i] += v


def make_stack_sound(tier: int, profile: str) -> tuple[list[float], list[float]]:
    """Synthesize deep, wide-stereo techno multi-oscillator chorus bass stabs.

    Zero resonant envelope swooshes, zero bell sine chimes!
    command       = darker sub-heavy industrial D-minor power stack (73.4 Hz / D2)
    righteousness = tighter wide-chorus E-minor techno bass stack (82.4 Hz / E2)
    """
    is_rgt = (profile == "righteousness")
    seed_base = 900 if is_rgt else 500
    root = 82.41 if is_rgt else 73.42      # E2 vs D2 (sub layer drops to 41.2 / 36.7 Hz!)
    fifth = root * 1.4983                   # power fifth
    octave = root * 2.0                     # thick mid layer
    minor_3rd = root * 1.1892               # dark moody minor color on climax
    cutoff_scale = 1.18 if is_rgt else 0.94
    spread = 30.0 if is_rgt else 24.0

    if tier == 1:
        # Crisp deep single techno bass stab — immediate chest hit + fat chorus body
        dur = 0.28
        n = int(dur * SAMPLE_RATE)
        l, r = [0.0] * n, [0.0] * n
        add_techno_kick_sub(l, r, 0.00, 0.16, 145, root * 0.75, 0.78, drive=1.9)
        add_tight_click(l, r, 0.00, 0.30, seed_base + 1, cutoff=2400 * cutoff_scale)
        add_supersaw_stereo(
            l, r, 0.00, 0.25,
            freq=root, amp=0.78, spread_cents=spread + 6, voices=7,
            cutoff_hz=1900 * cutoff_scale, attack_s=0.003, hold_s=0.038, decay_s=0.10,
            sub_amp=0.80, pulse_mix=0.30, seed=seed_base + 2,
        )
        l = apply_reverb(l, wet=0.06)
        r = apply_reverb(r, wet=0.06)
        return normalize_stereo(l, r, drive=1.28, peak=0.78)

    if tier == 2:
        # Deeper, wider power-fifth stacked stab (root + 5th + tight kick)
        dur = 0.36
        n = int(dur * SAMPLE_RATE)
        l, r = [0.0] * n, [0.0] * n
        add_techno_kick_sub(l, r, 0.00, 0.20, 165, root * 0.75, 0.86, drive=2.1)
        add_tight_click(l, r, 0.00, 0.36, seed_base + 11, cutoff=2800 * cutoff_scale)
        add_supersaw_stereo(
            l, r, 0.00, 0.33,
            freq=root, amp=0.78, spread_cents=spread + 10, voices=7,
            cutoff_hz=2300 * cutoff_scale, attack_s=0.003, hold_s=0.058, decay_s=0.13,
            sub_amp=0.85, pulse_mix=0.32, seed=seed_base + 12,
        )
        add_supersaw_stereo(
            l, r, 0.00, 0.30,
            freq=fifth, amp=0.52, spread_cents=spread + 12, voices=5,
            cutoff_hz=2700 * cutoff_scale, attack_s=0.005, hold_s=0.048, decay_s=0.12,
            sub_amp=0.18, pulse_mix=0.20, seed=seed_base + 13,
        )
        l = apply_reverb(l, wet=0.08)
        r = apply_reverb(r, wet=0.08)
        return normalize_stereo(l, r, drive=1.35, peak=0.84)

    if tier == 3:
        # FULL OVERDRIVE TECHNO DOUBLE-STAB! Massive stacked unison bass chord + twin punch
        dur = 0.62
        n = int(dur * SAMPLE_RATE)
        l, r = [0.0] * n, [0.0] * n
        # Heavy double-pulse techno hit (bam - BAM!)
        add_techno_kick_sub(l, r, 0.00, 0.22, 185, root * 0.5, 0.96, drive=2.4)
        add_tight_click(l, r, 0.00, 0.42, seed_base + 21, cutoff=3100 * cutoff_scale)
        add_supersaw_stereo(
            l, r, 0.00, 0.16,
            freq=root, amp=0.68, spread_cents=spread + 8, voices=7,
            cutoff_hz=1900 * cutoff_scale, attack_s=0.002, hold_s=0.04, decay_s=0.075,
            sub_amp=0.92, pulse_mix=0.35, seed=seed_base + 22,
        )
        # Main massive locked-in dark power chord stack at 0.11s
        add_techno_kick_sub(l, r, 0.11, 0.34, 195, root * 0.5, 1.00, drive=2.5)
        add_tight_click(l, r, 0.11, 0.46, seed_base + 23, cutoff=3300 * cutoff_scale)
        add_supersaw_stereo(
            l, r, 0.11, 0.48,
            freq=root, amp=0.86, spread_cents=spread + 14, voices=7,
            cutoff_hz=2800 * cutoff_scale, attack_s=0.003, hold_s=0.11, decay_s=0.18,
            sub_amp=0.90, pulse_mix=0.36, seed=seed_base + 24,
        )
        add_supersaw_stereo(
            l, r, 0.11, 0.46,
            freq=fifth, amp=0.66, spread_cents=spread + 16, voices=7,
            cutoff_hz=3200 * cutoff_scale, attack_s=0.004, hold_s=0.095, decay_s=0.165,
            sub_amp=0.32, pulse_mix=0.24, seed=seed_base + 25,
        )
        add_supersaw_stereo(
            l, r, 0.11, 0.42,
            freq=octave, amp=0.46, spread_cents=spread + 18, voices=5,
            cutoff_hz=3600 * cutoff_scale, attack_s=0.004, hold_s=0.08, decay_s=0.15,
            sub_amp=0.0, pulse_mix=0.18, seed=seed_base + 26,
        )
        l = apply_reverb(l, wet=0.10)
        r = apply_reverb(r, wet=0.10)
        return normalize_stereo(l, r, drive=1.45, peak=0.92)

    # UNLEASH (tier == 4): earth-shaking low bass drop + thick wide-stereo power slam!
    dur = 0.56
    n = int(dur * SAMPLE_RATE)
    l, r = [0.0] * n, [0.0] * n
    add_techno_kick_sub(l, r, 0.00, 0.44, 210, 34.6, 1.05, drive=2.6)
    add_tight_click(l, r, 0.00, 0.56, seed_base + 31, cutoff=3500 * cutoff_scale)
    add_supersaw_stereo(
        l, r, 0.00, 0.50,
        freq=root, amp=0.88, spread_cents=spread + 18, voices=7,
        cutoff_hz=2400 * cutoff_scale, attack_s=0.002, hold_s=0.08, decay_s=0.19,
        sub_amp=0.92, pitch_drop_semitones=2.0, pulse_mix=0.40, seed=seed_base + 32,
    )
    add_supersaw_stereo(
        l, r, 0.00, 0.46,
        freq=minor_3rd * 0.5 * 2.0, amp=0.38, spread_cents=spread + 16, voices=5,
        cutoff_hz=2400 * cutoff_scale, attack_s=0.004, hold_s=0.06, decay_s=0.16,
        sub_amp=0.0, pitch_drop_semitones=1.5, pulse_mix=0.22, seed=seed_base + 33,
    )
    add_supersaw_stereo(
        l, r, 0.00, 0.48,
        freq=fifth, amp=0.60, spread_cents=spread + 20, voices=7,
        cutoff_hz=2900 * cutoff_scale, attack_s=0.003, hold_s=0.07, decay_s=0.18,
        sub_amp=0.22, pitch_drop_semitones=2.0, pulse_mix=0.25, seed=seed_base + 34,
    )
    l = apply_reverb(l, wet=0.11)
    r = apply_reverb(r, wet=0.11)
    return normalize_stereo(l, r, drive=1.52, peak=0.92)


def write_ogg_stereo(path: str, left: list[float], right: list[float]) -> None:
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        wav_path = tmp.name
    try:
        n = min(len(left), len(right))
        interleaved = [0] * (n * 2)
        for i in range(n):
            interleaved[i * 2] = int(max(-32767, min(32767, round(left[i] * 32767))))
            interleaved[i * 2 + 1] = int(max(-32767, min(32767, round(right[i] * 32767))))
        with wave.open(wav_path, "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(SAMPLE_RATE)
            wf.writeframes(struct.pack("<" + "h" * len(interleaved), *interleaved))
        subprocess.run(
            [
                "ffmpeg", "-y", "-loglevel", "error",
                "-i", wav_path,
                "-ac", "2",
                "-c:a", "vorbis", "-strict", "-2",
                "-b:a", "128k",
                path,
            ],
            check=True,
        )
    finally:
        if os.path.exists(wav_path):
            os.remove(wav_path)


def sound_stats(left: list[float], right: list[float]) -> str:
    n = len(left)
    if n == 0:
        return "empty"
    peak = max(max(abs(s) for s in left), max(abs(s) for s in right))
    rms = math.sqrt((sum(s * s for s in left) + sum(s * s for s in right)) / (2 * n))
    zcr = sum(1 for i in range(1, n) if (left[i] >= 0) != (left[i - 1] >= 0)) / (n / SAMPLE_RATE)
    diff = math.sqrt(sum((left[i] - right[i]) ** 2 for i in range(n)) / n)
    dur = n / SAMPLE_RATE
    return f"dur={dur:.2f}s peak={peak:.2f} rms={rms:.2f} zcr={zcr:.0f}Hz width={diff:.2f}"


def main() -> None:
    import sys

    sounds_only = "--sounds-only" in sys.argv[1:]
    os.makedirs(MEDIA_DIR, exist_ok=True)
    os.makedirs(SOUND_DIR, exist_ok=True)
    preview_dir = os.environ.get("SOR_PREVIEW_DIR")
    if preview_dir:
        os.makedirs(preview_dir, exist_ok=True)

    if not sounds_only:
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
        left, right = make_stack_sound(tier, profile)
        out_ogg = os.path.join(SOUND_DIR, f"{name}.ogg")
        write_ogg_stereo(out_ogg, left, right)
        print(f"wrote {name}.ogg ({sound_stats(left, right)})")


if __name__ == "__main__":
    main()
