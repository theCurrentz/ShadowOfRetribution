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


def apply_reverb(samples: list[float], wet: float = 0.14) -> list[float]:
    """Crisp, wide trance plate-style micro-reverb (brighter tail, zero muddy bass)."""
    delays_ms = [21.7, 29.3, 37.9, 46.1]
    gains = [0.58, 0.54, 0.49, 0.44]
    n = len(samples)
    comb_sum = [0.0] * n
    for ms, g in zip(delays_ms, gains):
        d = int(SAMPLE_RATE * ms / 1000.0)
        buf = [0.0] * d
        idx = 0
        lp = 0.0
        for i in range(n):
            y = buf[idx]
            # Keep reverb airy (light damping) so trance supersaw gleams
            lp = lp * 0.25 + y * 0.75
            buf[idx] = samples[i] + lp * g
            idx += 1
            if idx >= d:
                idx = 0
            comb_sum[i] += y * 0.25
    # High-pass the wet tail so sub-bass stays 100% dry & tight
    wet_hp = biquad_highpass_static(comb_sum, 320.0)
    return [samples[i] + wet_hp[i] * wet for i in range(n)]


def normalize_stereo_clean(left: list[float], right: list[float], peak: float = 0.92, ceiling_trim: float = 0.80) -> tuple[list[float], list[float]]:
    """Loud, punchy transparent mastering: brings up trance supersaw & sub body,
    softly tames only the very tallest zap needle spikes (> ceiling_trim) with NO
    overall squishy saturation!
    """
    n = min(len(left), len(right))
    if n == 0:
        return left, right
    # Scale to a target RMS window (~0.24) while gently limiting only rare peaks
    rms = math.sqrt((sum(s * s for s in left) + sum(s * s for s in right)) / (2 * n))
    if rms < 1e-6:
        return left, right
    target_rms = 0.24
    gain = target_rms / rms
    # Clamp extreme gain on short quiet cues (stack 1)
    peak_raw = max(max(abs(s) for s in left), max(abs(s) for s in right))
    if peak_raw * gain > 1.65:
        gain = 1.65 / peak_raw

    def trim(x: float) -> float:
        y = x * gain
        ay = abs(y)
        if ay <= ceiling_trim:
            return y
        sign = 1.0 if y >= 0.0 else -1.0
        excess = ay - ceiling_trim
        head = peak - ceiling_trim
        return sign * (ceiling_trim + head * math.tanh(excess / max(head, 1e-4)))

    out_l = [trim(s) for s in left]
    out_r = [trim(s) for s in right]
    m = max(max(abs(s) for s in out_l), max(abs(s) for s in out_r))
    if m > peak:
        s = peak / m
        out_l = [v * s for v in out_l]
        out_r = [v * s for v in out_r]
    return out_l, out_r


def biquad_lowpass_static(samples: list[float], cutoff_hz: float) -> list[float]:
    """Butterworth Q=0.707 non-resonant lowpass."""
    w0 = 2.0 * math.pi * max(40.0, min(cutoff_hz, SAMPLE_RATE * 0.45)) / SAMPLE_RATE
    cos_w0 = math.cos(w0)
    alpha = math.sin(w0) / math.sqrt(2.0)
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
    """Clean Q=0.707 highpass to separate trance/zap layers from the dubstep sub."""
    w0 = 2.0 * math.pi * max(20.0, min(cutoff_hz, SAMPLE_RATE * 0.45)) / SAMPLE_RATE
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


def add_electric_zap(
    left: list[float],
    right: list[float],
    start_s: float,
    dur_s: float,
    f_start: float,
    f_end: float,
    amp: float,
    fm_index: float = 2.4,
    fm_ratio: float = 3.17,
    seed: int = 1,
) -> None:
    """Razor-sharp high-voltage lightning zap transient (clean FM pitch chirp + crack)."""
    rng = random.Random(seed)
    start_i = int(start_s * SAMPLE_RATE)
    n = min(int(dur_s * SAMPLE_RATE), len(left) - start_i)
    if n <= 0:
        return
    two_pi = 2.0 * math.pi
    phase_c = 0.0
    phase_m = 0.0
    delay_r = int(0.00055 * SAMPLE_RATE)  # tiny stereo Haas electric wideness
    zap_l = [0.0] * n
    for i in range(n):
        t = i / SAMPLE_RATE
        u = i / max(n - 1, 1)
        # Hyper-fast exponential lightning whip drop
        freq = f_end + (f_start - f_end) * math.exp(-t / (dur_s * 0.22))
        phase_m += two_pi * (freq * fm_ratio) / SAMPLE_RATE
        phase_c += two_pi * freq / SAMPLE_RATE
        mod = math.sin(phase_m) * fm_index * (1.0 - u * 0.5)
        sig = math.sin(phase_c + mod)
        # Sprinkle tiny electric bite impulse noise in the first 12ms
        if t < 0.014:
            sig += rng.uniform(-1.0, 1.0) * 0.38 * math.exp(-t / 0.005)
        env = (1.0 - math.exp(-t / 0.0006)) * math.exp(-t / (dur_s * 0.34))
        zap_l[i] = sig * env * amp

    # Bright crisp highpass so it snaps cleanly right on top of everything
    zap_l = biquad_highpass_static(zap_l, 420.0)
    for i in range(n):
        left[start_i + i] += zap_l[i] * 0.92
        ri = i - delay_r
        if ri >= 0:
            right[start_i + i] += zap_l[ri] * 0.98
        else:
            right[start_i + i] += zap_l[i] * 0.45


def add_arc_crackle_stereo(
    left: list[float],
    right: list[float],
    start_s: float,
    dur_s: float,
    amp: float,
    density: float,
    seed: int,
    decay_exp: float = 2.0,
) -> None:
    """Stereo electric spark micro-arcs (NOT static hiss!) flying across L/R."""
    rng = random.Random(seed)
    start_i = int(start_s * SAMPLE_RATE)
    n = min(int(dur_s * SAMPLE_RATE), len(left) - start_i)
    if n <= 0:
        return
    raw_l = [0.0] * n
    raw_r = [0.0] * n
    pos = 0
    while pos < n:
        gap = max(32, int(rng.expovariate(max(density, 1.0)) * SAMPLE_RATE))
        pos += gap
        if pos >= n:
            break
        pan = rng.random()
        strength = rng.uniform(0.45, 1.0)
        # Tiny damped high-frequency ring burst = electric spark tick
        blen = rng.randint(12, 46)
        bfreq = rng.uniform(2600.0, 9800.0)
        bph = 0.0
        for j in range(min(blen, n - pos)):
            bph += 2.0 * math.pi * bfreq / SAMPLE_RATE
            val = math.sin(bph) * math.exp(-j / (blen * 0.28)) * strength
            raw_l[pos + j] += val * (1.0 - pan * 0.85)
            raw_r[pos + j] += val * (0.15 + pan * 0.85)
    fl = biquad_highpass_static(raw_l, 1900.0)
    fr = biquad_highpass_static(raw_r, 1900.0)
    for i in range(n):
        u = i / max(n - 1, 1)
        env = math.sin(math.pi * clamp01(min(u / 0.08, 1.0) * 0.5)) * math.exp(-u * decay_exp)
        left[start_i + i] += fl[i] * env * amp
        right[start_i + i] += fr[i] * env * amp


def add_trance_supersaw(
    left: list[float],
    right: list[float],
    start_s: float,
    dur_s: float,
    freq: float,
    amp: float,
    spread_cents: float = 38.0,
    voices: int = 9,
    hp_hz: float = 185.0,
    lp_hz: float = 12500.0,
    attack_s: float = 0.005,
    hold_s: float = 0.04,
    decay_s: float = 0.20,
    seed: int = 1,
    detune_sweep: float = 0.0,
) -> None:
    """Wide, blazing JP-8000 / Serum trance supersaw — open, sparkling, zero mud!

    High-passed cleanly above the dubstep sub so the mix breathes and gleams.
    """
    rng = random.Random(seed)
    start_i = int(start_s * SAMPLE_RATE)
    n = min(int(dur_s * SAMPLE_RATE), len(left) - start_i)
    if n <= 0:
        return

    norms = [((v / max(voices - 1, 1)) * 2.0 - 1.0) for v in range(voices)]
    pans = []
    for v, nm in enumerate(norms):
        if abs(nm) < 0.05:
            pans.append(0.5)
        else:
            pans.append(0.5 + (0.48 if v % 2 == 0 else -0.48) * (abs(nm) ** 0.5))

    phases = [rng.random() for _ in range(voices)]
    raw_l = [0.0] * n
    raw_r = [0.0] * n
    v_norm = 1.0 / math.sqrt(voices)

    for i in range(n):
        u = i / max(n - 1, 1)
        cur_spread = spread_cents + detune_sweep * u
        sl = 0.0
        sr = 0.0
        for v in range(voices):
            det = 2.0 ** ((norms[v] * cur_spread) / 1200.0)
            p = (phases[v] + (freq * det) / SAMPLE_RATE) % 1.0
            phases[v] = p
            # PolyBLEP-lite clean anti-harsh saw edge blend for silky trance sparkle
            saw = 2.0 * p - 1.0
            pan = pans[v]
            sl += saw * (1.0 - pan)
            sr += saw * pan
        raw_l[i] = sl * v_norm
        raw_r[i] = sr * v_norm

    # Carve out sub mud cleanly while letting shimmering 4-12.5kHz trance air soar!
    fl = biquad_lowpass_static(biquad_highpass_static(raw_l, hp_hz), lp_hz)
    fr = biquad_lowpass_static(biquad_highpass_static(raw_r, hp_hz), lp_hz)

    for i in range(n):
        t = i / SAMPLE_RATE
        u = i / max(n - 1, 1)
        atk = 1.0 - math.exp(-t / max(attack_s, 0.001))
        if t <= hold_s:
            env = 1.0
        else:
            env = math.exp(-(t - hold_s) / max(decay_s, 0.01))
        tail = smoothstep(1.0, 0.88, u)
        g = atk * env * tail * amp
        left[start_i + i] += fl[i] * g
        right[start_i + i] += fr[i] * g


def add_dubstep_fm_growl(
    left: list[float],
    right: list[float],
    start_s: float,
    dur_s: float,
    freq: float,
    amp: float,
    mod_ratio: float = 2.0,
    mod_index_peak: float = 5.2,
    wub_hz: float = 0.0,
    pitch_drop_hz: float = 0.0,
    seed: int = 1,
) -> None:
    """Crisp metallic dubstep FM bass growl / surge (articulate, NOT squishy!)."""
    start_i = int(start_s * SAMPLE_RATE)
    n = min(int(dur_s * SAMPLE_RATE), len(left) - start_i)
    if n <= 0:
        return
    two_pi = 2.0 * math.pi
    pc_l = 0.0
    pc_r = 0.08
    pm_l = 0.0
    pm_r = 0.14
    raw_l = [0.0] * n
    raw_r = [0.0] * n
    det_r = 1.0055

    for i in range(n):
        t = i / SAMPLE_RATE
        u = i / max(n - 1, 1)
        f_inst = max(40.0, freq + pitch_drop_hz * math.exp(-t / 0.14))
        # Modulator envelope shapes the iconic sharp metallic dubstep articulation
        if wub_hz > 0.0:
            wub = 0.35 + 0.65 * (0.5 - 0.5 * math.cos(two_pi * wub_hz * t))
            idx = mod_index_peak * wub * math.exp(-u * 1.1)
        else:
            idx = mod_index_peak * (1.0 - math.exp(-t / 0.006)) * math.exp(-t / (dur_s * 0.42))

        pm_l += two_pi * (f_inst * mod_ratio) / SAMPLE_RATE
        pm_r += two_pi * (f_inst * mod_ratio * det_r) / SAMPLE_RATE
        pc_l += two_pi * f_inst / SAMPLE_RATE
        pc_r += two_pi * (f_inst * det_r) / SAMPLE_RATE

        # Carrier + secondary harmonic fold for gritty electrified dubstep texture
        gl = math.sin(pc_l + idx * math.sin(pm_l))
        gr = math.sin(pc_r + idx * math.sin(pm_r))
        # Gentle harmonic wavefold edge (light, crisp — NOT flat tanh squash!)
        raw_l[i] = math.sin(gl * 1.45)
        raw_r[i] = math.sin(gr * 1.45)

    # Keep bass/sub zone clean by high-passing FM growl at 110Hz & rolling super-fizz above 5.2kHz
    fl = biquad_lowpass_static(biquad_highpass_static(raw_l, 110.0), 5200.0)
    fr = biquad_lowpass_static(biquad_highpass_static(raw_r, 110.0), 5200.0)

    for i in range(n):
        t = i / SAMPLE_RATE
        u = i / max(n - 1, 1)
        atk = 1.0 - math.exp(-t / 0.003)
        rel = math.exp(-u * 2.2)
        if wub_hz > 0.0:
            amp_mod = 0.55 + 0.45 * (0.5 - 0.5 * math.cos(two_pi * wub_hz * t))
        else:
            amp_mod = 1.0
        tail = smoothstep(1.0, 0.88, u)
        g = atk * rel * amp_mod * tail * amp
        left[start_i + i] += fl[i] * g
        right[start_i + i] += fr[i] * g


def add_clean_sub_drop(
    left: list[float],
    right: list[float],
    start_s: float,
    dur_s: float,
    f_start: float,
    f_end: float,
    amp: float,
    drop_tau: float = 0.032,
) -> None:
    """Pure, undistorted mono dubstep sub-bass sine hit (zero squash, massive weight!)."""
    start_i = int(start_s * SAMPLE_RATE)
    n = min(int(dur_s * SAMPLE_RATE), len(left) - start_i)
    if n <= 0:
        return
    two_pi = 2.0 * math.pi
    phase = 0.0
    for i in range(n):
        t = i / SAMPLE_RATE
        u = i / max(n - 1, 1)
        freq = f_end + (f_start - f_end) * math.exp(-t / drop_tau)
        phase += two_pi * freq / SAMPLE_RATE
        env = (1.0 - math.exp(-t / 0.002)) * math.exp(-t / (dur_s * 0.48))
        tail = smoothstep(1.0, 0.82, u)
        v = math.sin(phase) * env * tail * amp
        left[start_i + i] += v
        right[start_i + i] += v


def make_stack_sound(tier: int, profile: str) -> tuple[list[float], list[float]]:
    """Holy Paladin meets Trance Supersaw meets Dubstep!

    Zero triple-tanh squash, zero resonant envelope swoosh, zero sleepy sine bells.
    command       = Solar D-sus2/major radiant power (D / A / E / F# — sub D1 36.7 Hz)
    righteousness = Celestial E-sus2/major lightning arc (E / B / F# / G# — sub E1 41.2 Hz)
    """
    is_rgt = (profile == "righteousness")
    seed_base = 1200 if is_rgt else 800
    # Soaring trance voicing roots (high-passed above the pure dubstep sub!)
    sub_root = 41.20 if is_rgt else 36.71   # E1 vs D1
    f_bass = 82.41 if is_rgt else 73.42     # E2 vs D2 (for FM growl)
    f_root = 164.81 if is_rgt else 146.83   # E3 vs D3
    f_fifth = f_root * 1.4983               # B3 / A3
    f_oct = f_root * 2.0                    # E4 / D4
    f_9th = f_root * 2.2449                 # F#4 / E4 (radiant Paladin sus2 lift!)
    f_3rd = f_root * 2.5198                 # G#4 / F#4 (blazing holy major sheen)
    spread = 42.0 if is_rgt else 36.0
    zap_mul = 1.18 if is_rgt else 1.0

    if tier == 1:
        # Crisp electric zap + clean sub punch + quick radiant supersaw flash
        dur = 0.34
        n = int(dur * SAMPLE_RATE)
        l, r = [0.0] * n, [0.0] * n
        add_clean_sub_drop(l, r, 0.00, 0.22, 130 * zap_mul, sub_root * 1.5, 0.62, drop_tau=0.022)
        add_electric_zap(l, r, 0.00, 0.085, 5800 * zap_mul, 240 * zap_mul, 0.44, fm_index=2.8, seed=seed_base + 1)
        add_dubstep_fm_growl(l, r, 0.00, 0.22, f_bass, 0.30, mod_ratio=2.0, mod_index_peak=3.8, seed=seed_base + 2)
        add_trance_supersaw(l, r, 0.00, 0.30, f_oct, 0.44, spread_cents=spread, voices=9, hp_hz=220, lp_hz=11500, attack_s=0.003, hold_s=0.02, decay_s=0.11, seed=seed_base + 3)
        add_arc_crackle_stereo(l, r, 0.00, 0.24, 0.28, density=65.0, seed=seed_base + 4, decay_exp=2.8)
        l = apply_reverb(l, wet=0.11)
        r = apply_reverb(r, wet=0.11)
        return normalize_stereo_clean(l, r, peak=0.84)

    if tier == 2:
        # Bigger electric zap + soaring power-fifth trance stack + tighter FM surge
        dur = 0.48
        n = int(dur * SAMPLE_RATE)
        l, r = [0.0] * n, [0.0] * n
        add_clean_sub_drop(l, r, 0.00, 0.30, 155 * zap_mul, sub_root * 1.5, 0.72, drop_tau=0.025)
        add_electric_zap(l, r, 0.00, 0.11, 7200 * zap_mul, 210 * zap_mul, 0.54, fm_index=3.4, seed=seed_base + 11)
        add_dubstep_fm_growl(l, r, 0.00, 0.34, f_bass, 0.42, mod_ratio=2.0, mod_index_peak=5.0, seed=seed_base + 12)
        add_trance_supersaw(l, r, 0.00, 0.42, f_root, 0.40, spread_cents=spread, voices=9, hp_hz=190, lp_hz=12000, attack_s=0.004, hold_s=0.035, decay_s=0.16, seed=seed_base + 13)
        add_trance_supersaw(l, r, 0.00, 0.42, f_fifth, 0.40, spread_cents=spread + 4, voices=9, hp_hz=230, lp_hz=12500, attack_s=0.004, hold_s=0.035, decay_s=0.16, seed=seed_base + 14)
        add_trance_supersaw(l, r, 0.01, 0.40, f_9th, 0.28, spread_cents=spread + 6, voices=7, hp_hz=300, lp_hz=13500, attack_s=0.006, hold_s=0.025, decay_s=0.15, seed=seed_base + 15)
        add_arc_crackle_stereo(l, r, 0.00, 0.38, 0.38, density=95.0, seed=seed_base + 16, decay_exp=2.3)
        l = apply_reverb(l, wet=0.15)
        r = apply_reverb(r, wet=0.15)
        return normalize_stereo_clean(l, r, peak=0.88)

    if tier == 3:
        # HOLY PALADIN MEETS DUBSTEP OVERCHARGE!
        # Electric snap -> surging triple-rate FM wub grit -> blazing full trance supersaw chord!
        dur = 0.84
        n = int(dur * SAMPLE_RATE)
        l, r = [0.0] * n, [0.0] * n
        add_clean_sub_drop(l, r, 0.00, 0.38, 175 * zap_mul, sub_root, 0.82, drop_tau=0.028)
        add_clean_sub_drop(l, r, 0.20, 0.46, 145 * zap_mul, sub_root, 0.72, drop_tau=0.030)
        # Twin lightning zaps (sharp lead + harmonic octave reply)
        add_electric_zap(l, r, 0.00, 0.13, 8600 * zap_mul, 195 * zap_mul, 0.62, fm_index=3.8, seed=seed_base + 21)
        add_electric_zap(l, r, 0.06, 0.10, 6200 * zap_mul, 380 * zap_mul, 0.34, fm_index=2.9, fm_ratio=2.41, seed=seed_base + 22)
        # Dubstep FM articulate surge wub!
        add_dubstep_fm_growl(l, r, 0.00, 0.68, f_bass, 0.56, mod_ratio=3.0 if is_rgt else 2.0, mod_index_peak=6.2, wub_hz=9.5, seed=seed_base + 23)
        # Soaring radiant holy-trance supersaw anthem chord (root + 5th + oct + sus2 + bright 3rd!)
        add_trance_supersaw(l, r, 0.00, 0.78, f_root, 0.38, spread_cents=spread + 4, voices=9, hp_hz=180, lp_hz=13000, attack_s=0.005, hold_s=0.14, decay_s=0.28, seed=seed_base + 24, detune_sweep=10.0)
        add_trance_supersaw(l, r, 0.00, 0.78, f_fifth, 0.36, spread_cents=spread + 6, voices=9, hp_hz=220, lp_hz=13200, attack_s=0.006, hold_s=0.14, decay_s=0.28, seed=seed_base + 25, detune_sweep=10.0)
        add_trance_supersaw(l, r, 0.01, 0.76, f_oct, 0.36, spread_cents=spread + 8, voices=9, hp_hz=280, lp_hz=13500, attack_s=0.007, hold_s=0.12, decay_s=0.27, seed=seed_base + 26, detune_sweep=12.0)
        add_trance_supersaw(l, r, 0.02, 0.74, f_9th, 0.30, spread_cents=spread + 10, voices=7, hp_hz=320, lp_hz=14000, attack_s=0.009, hold_s=0.11, decay_s=0.26, seed=seed_base + 27)
        add_trance_supersaw(l, r, 0.03, 0.72, f_3rd, 0.28, spread_cents=spread + 12, voices=7, hp_hz=360, lp_hz=14500, attack_s=0.010, hold_s=0.10, decay_s=0.25, seed=seed_base + 28)
        # Crackling lightning aura across the stereo field
        add_arc_crackle_stereo(l, r, 0.00, 0.72, 0.52, density=145.0, seed=seed_base + 29, decay_exp=1.8)
        l = apply_reverb(l, wet=0.19)
        r = apply_reverb(r, wet=0.19)
        return normalize_stereo_clean(l, r, peak=0.92)

    # UNLEASH (tier == 4): DIVINE DUBSTEP DROP!
    # Massive lightning crack + pure sub dive + tearing metallic FM rip + exploding trance wall!
    dur = 0.78
    n = int(dur * SAMPLE_RATE)
    l, r = [0.0] * n, [0.0] * n
    add_clean_sub_drop(l, r, 0.00, 0.62, 195 * zap_mul, sub_root * 0.90, 0.92, drop_tau=0.042)
    add_electric_zap(l, r, 0.00, 0.16, 10200 * zap_mul, 140 * zap_mul, 0.70, fm_index=4.4, fm_ratio=3.73, seed=seed_base + 31)
    add_electric_zap(l, r, 0.025, 0.14, 7400 * zap_mul, 210 * zap_mul, 0.42, fm_index=3.2, fm_ratio=2.11, seed=seed_base + 32)
    # Tearing downward metallic FM rip
    add_dubstep_fm_growl(l, r, 0.00, 0.56, f_bass * 1.15, 0.68, mod_ratio=2.0, mod_index_peak=7.2, pitch_drop_hz=44.0, seed=seed_base + 33)
    # Exploding wide-stereo trance chord releasing outward
    add_trance_supersaw(l, r, 0.00, 0.72, f_root, 0.40, spread_cents=spread + 12, voices=9, hp_hz=175, lp_hz=13000, attack_s=0.002, hold_s=0.09, decay_s=0.25, seed=seed_base + 34, detune_sweep=22.0)
    add_trance_supersaw(l, r, 0.00, 0.72, f_fifth, 0.38, spread_cents=spread + 14, voices=9, hp_hz=210, lp_hz=13500, attack_s=0.002, hold_s=0.09, decay_s=0.25, seed=seed_base + 35, detune_sweep=22.0)
    add_trance_supersaw(l, r, 0.00, 0.68, f_oct, 0.36, spread_cents=spread + 16, voices=9, hp_hz=260, lp_hz=14000, attack_s=0.002, hold_s=0.08, decay_s=0.24, seed=seed_base + 36, detune_sweep=24.0)
    add_trance_supersaw(l, r, 0.00, 0.64, f_3rd, 0.30, spread_cents=spread + 18, voices=7, hp_hz=340, lp_hz=14500, attack_s=0.003, hold_s=0.07, decay_s=0.22, seed=seed_base + 37, detune_sweep=26.0)
    # High-voltage scattered lightning arcs
    add_arc_crackle_stereo(l, r, 0.00, 0.68, 0.66, density=190.0, seed=seed_base + 38, decay_exp=2.1)
    l = apply_reverb(l, wet=0.21)
    r = apply_reverb(r, wet=0.21)
    return normalize_stereo_clean(l, r, peak=0.92)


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
    crest_db = 20.0 * math.log10(max(peak, 1e-6) / max(rms, 1e-6))
    zcr = sum(1 for i in range(1, n) if (left[i] >= 0) != (left[i - 1] >= 0)) / (n / SAMPLE_RATE)
    diff = math.sqrt(sum((left[i] - right[i]) ** 2 for i in range(n)) / n)
    dur = n / SAMPLE_RATE
    return f"dur={dur:.2f}s peak={peak:.2f} rms={rms:.2f} crest={crest_db:.1f}dB zcr={zcr:.0f}Hz width={diff:.2f}"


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
