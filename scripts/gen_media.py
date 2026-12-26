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


def soft_drive(x: float, drive: float = 2.4, asym: float = 0.14) -> float:
    """Asymmetric tube/diode-style saturation for warm harmonic grit."""
    y = x * drive + asym * (x * drive) * (x * drive)
    return math.tanh(y) / math.tanh(drive)


def normalize_punch(samples: list[float], drive: float = 1.6, peak: float = 0.90) -> list[float]:
    m = max((abs(s) for s in samples), default=1.0)
    if m < 1e-6:
        return samples
    gain = 1.0 / m
    driven = [soft_drive(s * gain, drive=drive, asym=0.06) for s in samples]
    m2 = max((abs(s) for s in driven), default=1.0)
    scale = peak / m2
    return [s * scale for s in driven]


def biquad_bandpass_process(samples: list[float], f_start: float, f_end: float, q: float = 1.4, curve: float = 1.0) -> list[float]:
    """Swept resonant state-variable bandpass filter for roaring energy sweeps."""
    n = len(samples)
    out = [0.0] * n
    low = 0.0
    band = 0.0
    for i in range(n):
        u = (i / max(n - 1, 1)) ** curve
        fc = f_start + (f_end - f_start) * u
        fc = max(40.0, min(fc, SAMPLE_RATE * 0.24))
        f = 2.0 * math.sin(math.pi * fc / SAMPLE_RATE)
        damp = 1.0 / max(q, 0.5)
        x = samples[i]
        low += f * band
        high = x - low - damp * band
        band += f * high
        out[i] = band
    return out


def biquad_lowpass_process(samples: list[float], f_start: float, f_end: float, q: float = 1.1) -> list[float]:
    """Swept resonant lowpass filter for heavy plasma warmth."""
    n = len(samples)
    out = [0.0] * n
    low = 0.0
    band = 0.0
    for i in range(n):
        u = i / max(n - 1, 1)
        fc = max(45.0, min(f_start + (f_end - f_start) * u, SAMPLE_RATE * 0.24))
        f = 2.0 * math.sin(math.pi * fc / SAMPLE_RATE)
        damp = 1.0 / max(q, 0.5)
        low += f * band
        high = samples[i] - low - damp * band
        band += f * high
        out[i] = low
    return out


def band_noise(n: int, seed: int, f_start: float, f_end: float, q: float = 1.4, curve: float = 1.0) -> list[float]:
    rng = random.Random(seed)
    raw = [rng.uniform(-1.0, 1.0) for _ in range(n)]
    return biquad_bandpass_process(raw, f_start, f_end, q=q, curve=curve)


def add_crackle(buf: list[float], start_s: float, dur_s: float, amp: float, density: float, seed: int, bright: float = 1.0) -> None:
    """Short electric plasma micro-arcs/pops for real grit and energy."""
    rng = random.Random(seed)
    start_i = int(start_s * SAMPLE_RATE)
    end_i = min(len(buf), start_i + int(dur_s * SAMPLE_RATE))
    raw = [0.0] * (end_i - start_i)
    pos = 0
    while pos < len(raw):
        gap = max(18, int(rng.expovariate(max(density, 1.0)) * SAMPLE_RATE))
        pos += gap
        if pos >= len(raw):
            break
        burst_len = rng.randint(4, 22)
        polarity = 1.0 if rng.random() > 0.5 else -1.0
        strength = rng.uniform(0.35, 1.0)
        for j in range(min(burst_len, len(raw) - pos)):
            env = math.exp(-j / (burst_len * 0.42))
            raw[pos + j] += polarity * strength * env * (1.0 if j % 2 == 0 else -0.6)
    filt = biquad_bandpass_process(raw, 1800.0 * bright, 5200.0 * bright, q=1.1)
    for i, val in enumerate(filt):
        u = i / max(len(filt) - 1, 1)
        env = math.sin(math.pi * clamp01(u)) ** 0.55
        buf[start_i + i] += val * env * amp


def add_power_saw(
    buf: list[float],
    start_s: float,
    dur_s: float,
    f_start: float,
    f_end: float,
    amp: float,
    detune_cents: float = 14.0,
    drive: float = 2.6,
    filter_lo: float = 260.0,
    filter_hi: float = 2200.0,
    q: float = 2.0,
    curve: float = 0.75,
    attack_s: float = 0.012,
    release_exp: float = 2.8,
) -> None:
    """Detuned dual-saw + sub-square grit surge swept through a resonant lowpass filter."""
    start_i = int(start_s * SAMPLE_RATE)
    n = min(int(dur_s * SAMPLE_RATE), len(buf) - start_i)
    if n <= 0:
        return
    det_ratio = 2.0 ** (detune_cents / 1200.0)
    raw = [0.0] * n
    p1 = 0.0
    p2 = 0.37
    p3 = 0.71
    psub = 0.0
    fm_phase = 0.0
    two_pi = 2.0 * math.pi
    for i in range(n):
        t = i / SAMPLE_RATE
        u = i / max(n - 1, 1)
        fc = f_start + (f_end - f_start) * (u ** curve)
        # Tiny electric wobble via fast FM
        wob = 1.0 + 0.012 * math.sin(fm_phase)
        fm_phase += two_pi * (38.0 + 22.0 * u) / SAMPLE_RATE
        f_inst = fc * wob
        p1 = (p1 + f_inst / SAMPLE_RATE) % 1.0
        p2 = (p2 + (f_inst * det_ratio) / SAMPLE_RATE) % 1.0
        p3 = (p3 + (f_inst / det_ratio) / SAMPLE_RATE) % 1.0
        psub = (psub + (f_inst * 0.5) / SAMPLE_RATE) % 1.0
        saw = ((2.0 * p1 - 1.0) + (2.0 * p2 - 1.0) + (2.0 * p3 - 1.0)) / 3.0
        sub = 0.42 if psub < 0.5 else -0.42
        # Ring-mod edge for metallic holy-steel bite
        edge = saw * (0.78 + 0.38 * math.sin(two_pi * f_inst * 1.498 * t))
        raw[i] = soft_drive(edge * 0.78 + sub * 0.42, drive=drive)

    filtered = biquad_lowpass_process(raw, filter_lo, filter_hi, q=q)
    for i in range(n):
        t = i / SAMPLE_RATE
        u = i / max(n - 1, 1)
        atk = 1.0 - math.exp(-t / max(attack_s, 0.001))
        rel = math.exp(-max(0.0, u - 0.16) * release_exp)
        tail = smoothstep(1.0, 0.86, u)
        buf[start_i + i] += filtered[i] * atk * rel * tail * amp


def add_kinetic_punch(buf: list[float], start_s: float, dur_s: float, f_start: float, f_end: float, amp: float, grit: float = 0.35) -> None:
    """Chest-thumping transient impact drop (NOT a musical note)."""
    start_i = int(start_s * SAMPLE_RATE)
    n = min(int(dur_s * SAMPLE_RATE), len(buf) - start_i)
    if n <= 0:
        return
    two_pi = 2.0 * math.pi
    phase = 0.0
    for i in range(n):
        t = i / SAMPLE_RATE
        u = i / max(n - 1, 1)
        freq = f_end + (f_start - f_end) * math.exp(-t * 24.0)
        phase += two_pi * freq / SAMPLE_RATE
        env = (1.0 - math.exp(-t / 0.0025)) * math.exp(-t * (6.5 + 3.0 * u))
        sig = math.sin(phase) + grit * (1.0 if math.sin(phase) >= 0 else -1.0) * 0.35
        buf[start_i + i] += soft_drive(sig, drive=2.2) * env * amp


def add_noise_roar(buf: list[float], start_s: float, dur_s: float, f_start: float, f_end: float, amp: float, seed: int, q: float = 1.3, attack_s: float = 0.015, decay_exp: float = 3.2, curve: float = 0.8) -> None:
    start_i = int(start_s * SAMPLE_RATE)
    n = min(int(dur_s * SAMPLE_RATE), len(buf) - start_i)
    if n <= 0:
        return
    filt = band_noise(n, seed, f_start, f_end, q=q, curve=curve)
    for i in range(n):
        t = i / SAMPLE_RATE
        u = i / max(n - 1, 1)
        atk = 1.0 - math.exp(-t / max(attack_s, 0.001))
        rel = math.exp(-max(0.0, u - 0.14) * decay_exp)
        tail = smoothstep(1.0, 0.82, u)
        buf[start_i + i] += filt[i] * atk * rel * tail * amp


def add_transient_snap(buf: list[float], start_s: float, amp: float, seed: int, bright: float = 1.0) -> None:
    """Crisp micro-impact click/spark at t=0 so every stack locks in with authority."""
    n = int(0.045 * SAMPLE_RATE)
    start_i = int(start_s * SAMPLE_RATE)
    n = min(n, len(buf) - start_i)
    filt = band_noise(n, seed, 2400.0 * bright, 900.0 * bright, q=1.0)
    for i in range(n):
        t = i / SAMPLE_RATE
        env = math.exp(-t / 0.009)
        buf[start_i + i] += soft_drive(filt[i] * 2.2, drive=2.5) * env * amp


def make_stack_sound(tier: int, profile: str) -> list[float]:
    """Synthesize gritty, high-energy power-surge SFX (no musical sine chimes!).

    command       = heavier molten solar fire / plasma furnace
    righteousness = tighter crackling celestial lightning / arc energy
    """
    is_rgt = (profile == "righteousness")
    seed_base = 700 if is_rgt else 400
    f_mul = 1.24 if is_rgt else 1.0
    bright = 1.32 if is_rgt else 0.92
    detune = 18.0 if is_rgt else 12.0

    if tier == 1:
        # Tight tactile charge lock-in: crisp spark snap + short gritty conduit pulse
        dur = 0.34
        buf = [0.0] * int(dur * SAMPLE_RATE)
        add_kinetic_punch(buf, 0.00, 0.14, 155 * f_mul, 54, 0.56, grit=0.28)
        add_transient_snap(buf, 0.00, 0.38, seed_base + 1, bright=bright)
        add_power_saw(
            buf, 0.00, 0.28,
            f_start=92 * f_mul, f_end=150 * f_mul,
            amp=0.55, detune_cents=detune, drive=2.5,
            filter_lo=260 * bright, filter_hi=1250 * bright, q=2.2,
            attack_s=0.008, release_exp=4.4,
        )
        add_noise_roar(buf, 0.00, 0.26, 480 * bright, 1450 * bright, 0.30, seed_base + 2, q=1.8, attack_s=0.010, decay_exp=4.2)
        add_crackle(buf, 0.01, 0.20, 0.26, density=55.0, seed=seed_base + 3, bright=bright)
        buf = apply_reverb(buf, wet=0.10)
        return normalize_punch(buf, drive=1.45, peak=0.72)

    if tier == 2:
        # Stronger rising energy surge: punch + roaring upward sweep + crackling arc tail
        dur = 0.44
        buf = [0.0] * int(dur * SAMPLE_RATE)
        add_kinetic_punch(buf, 0.00, 0.18, 195 * f_mul, 58, 0.66, grit=0.40)
        add_transient_snap(buf, 0.00, 0.46, seed_base + 11, bright=bright * 1.1)
        add_power_saw(
            buf, 0.00, 0.38,
            f_start=112 * f_mul, f_end=235 * f_mul,
            amp=0.72, detune_cents=detune + 4, drive=3.0,
            filter_lo=340 * bright, filter_hi=2150 * bright, q=2.4,
            attack_s=0.010, release_exp=3.4,
        )
        add_noise_roar(buf, 0.00, 0.36, 560 * bright, 2600 * bright, 0.42, seed_base + 12, q=1.6, attack_s=0.012, decay_exp=3.5)
        add_crackle(buf, 0.01, 0.32, 0.38, density=82.0, seed=seed_base + 13, bright=bright * 1.1)
        buf = apply_reverb(buf, wet=0.13)
        return normalize_punch(buf, drive=1.65, peak=0.80)

    if tier == 3:
        # FULL OVERCHARGE / POWER SURGE! Visceral ignition + climbing turbine roar + razor crackle
        dur = 0.68
        buf = [0.0] * int(dur * SAMPLE_RATE)
        # Dual punch: deep initial slam + secondary lock-on thump at 0.16s
        add_kinetic_punch(buf, 0.00, 0.28, 220 * f_mul, 44, 0.88, grit=0.52)
        add_kinetic_punch(buf, 0.16, 0.24, 280 * f_mul, 68, 0.52, grit=0.45)
        add_transient_snap(buf, 0.00, 0.62, seed_base + 21, bright=bright * 1.25)
        # Lower furnace body
        add_power_saw(
            buf, 0.00, 0.62,
            f_start=88 * f_mul, f_end=265 * f_mul,
            amp=0.86, detune_cents=detune + 8, drive=3.6,
            filter_lo=280 * bright, filter_hi=3100 * bright, q=2.6,
            curve=0.65, attack_s=0.009, release_exp=2.8,
        )
        # Higher aggressive harmonic bite surging slightly behind
        add_power_saw(
            buf, 0.08, 0.50,
            f_start=176 * f_mul, f_end=410 * f_mul,
            amp=0.54, detune_cents=detune + 14, drive=3.2,
            filter_lo=680 * bright, filter_hi=4200 * bright, q=2.8,
            curve=0.70, attack_s=0.015, release_exp=3.0,
        )
        # Roaring plasma jet sweeping up then sizzling out
        add_noise_roar(buf, 0.00, 0.56, 360 * bright, 3400 * bright, 0.62, seed_base + 22, q=1.4, attack_s=0.012, decay_exp=2.9)
        add_noise_roar(buf, 0.08, 0.42, 1600 * bright, 5200 * bright, 0.34, seed_base + 23, q=2.2, attack_s=0.018, decay_exp=3.4)
        add_crackle(buf, 0.00, 0.58, 0.56, density=120.0, seed=seed_base + 24, bright=bright * 1.2)
        buf = apply_reverb(buf, wet=0.16)
        return normalize_punch(buf, drive=1.95, peak=0.90)

    # UNLEASH (tier == 4): violent plasma arc detonation & sweeping shockwave discharge!
    dur = 0.64
    buf = [0.0] * int(dur * SAMPLE_RATE)
    # Huge sharp crack + massive low shockwave drop
    add_kinetic_punch(buf, 0.00, 0.36, 260 * f_mul, 36, 1.00, grit=0.65)
    add_transient_snap(buf, 0.00, 0.85, seed_base + 31, bright=bright * 1.4)
    # Downward-ripping overloaded plasma core
    add_power_saw(
        buf, 0.00, 0.54,
        f_start=340 * f_mul, f_end=64 * f_mul,
        amp=0.88, detune_cents=detune + 18, drive=4.0,
        filter_lo=3800 * bright, filter_hi=320 * bright, q=2.2,
        curve=0.55, attack_s=0.003, release_exp=3.1,
    )
    # Ferocious broadband shockwave roar sweeping downward
    add_noise_roar(buf, 0.00, 0.56, 4400 * bright, 420 * bright, 0.84, seed_base + 32, q=1.1, attack_s=0.003, decay_exp=2.7, curve=0.55)
    add_noise_roar(buf, 0.00, 0.44, 1800 * bright, 260 * bright, 0.54, seed_base + 33, q=1.6, attack_s=0.004, decay_exp=3.2, curve=0.6)
    # Scattered post-detonation ember crackles
    add_crackle(buf, 0.00, 0.52, 0.68, density=145.0, seed=seed_base + 34, bright=bright * 1.25)
    buf = apply_reverb(buf, wet=0.18)
    return normalize_punch(buf, drive=2.10, peak=0.92)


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


def sound_stats(samples: list[float]) -> str:
    n = len(samples)
    if n == 0:
        return "empty"
    peak = max(abs(s) for s in samples)
    rms = math.sqrt(sum(s * s for s in samples) / n)
    zcr = sum(1 for i in range(1, n) if (samples[i] >= 0) != (samples[i - 1] >= 0)) / (n / SAMPLE_RATE)
    dur = n / SAMPLE_RATE
    return f"dur={dur:.2f}s peak={peak:.2f} rms={rms:.2f} zcr={zcr:.0f}Hz"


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
        samples = make_stack_sound(tier, profile)
        out_ogg = os.path.join(SOUND_DIR, f"{name}.ogg")
        write_ogg(out_ogg, samples)
        print(f"wrote {name}.ogg ({sound_stats(samples)})")


if __name__ == "__main__":
    main()
