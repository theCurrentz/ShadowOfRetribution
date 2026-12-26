#!/usr/bin/env python3
"""Procedural Holy Wrath sound engine for Shadow of Retribution.

Cohesive 3-layer + trail architecture (every layer locked to one root note
and one low-to-high energy arc):
  1. Low Thunder -> Bright Lightning Power Surge
     Deep tuned storm impact (0 ms) crossfading smoothly (zero Q resonance)
     into a blinding high-voltage lightning crackle with a wild jagged release.
  2. Lower-Octave Modern-Trance Vocal Choir
     Deep D2/E2 stereo-unison glottal ensemble through warm low-Q OO/OH/AH
     vocal formants — velvety, tucked beneath the surge (zero bells/piano).
  3. Wild Trail: Stereo Ping-Pong Echo + Dark Vault Reverb + Falling Particles
     Echoing release tail showered with delicate high-frequency falling spark
     dust fading naturally into silence.

Pure stdlib Python + ffmpeg (Vorbis 192k stereo).
"""

from __future__ import annotations

import math
import os
import random
import struct
import subprocess
import tempfile
import wave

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


# ---------------------------------------------------------------------------
# Clean static filters (no resonant filter sweeps!)
# ---------------------------------------------------------------------------

def dc_block(samples: list[float], cutoff_hz: float = 22.0) -> list[float]:
    r = math.exp(-2.0 * math.pi * cutoff_hz / SAMPLE_RATE)
    out = [0.0] * len(samples)
    xp = yp = 0.0
    for i, x in enumerate(samples):
        y = x - xp + r * yp
        xp, yp = x, y
        out[i] = y
    return out


def biquad(samples: list[float], b0: float, b1: float, b2: float, a0: float, a1: float, a2: float) -> list[float]:
    ib0, ib1, ib2 = b0 / a0, b1 / a0, b2 / a0
    ia1, ia2 = a1 / a0, a2 / a0
    x1 = x2 = y1 = y2 = 0.0
    out = [0.0] * len(samples)
    for i, x0 in enumerate(samples):
        y0 = ib0 * x0 + ib1 * x1 + ib2 * x2 - ia1 * y1 - ia2 * y2
        x2, x1 = x1, x0
        y2, y1 = y1, y0
        out[i] = y0
    return out


def lowpass(samples: list[float], hz: float, q: float = 0.707) -> list[float]:
    w0 = 2.0 * math.pi * max(24.0, min(hz, SAMPLE_RATE * 0.46)) / SAMPLE_RATE
    c = math.cos(w0)
    a = math.sin(w0) / (2.0 * max(q, 0.1))
    return biquad(samples, (1.0 - c) * 0.5, 1.0 - c, (1.0 - c) * 0.5, 1.0 + a, -2.0 * c, 1.0 - a)


def highpass(samples: list[float], hz: float, q: float = 0.707) -> list[float]:
    w0 = 2.0 * math.pi * max(18.0, min(hz, SAMPLE_RATE * 0.46)) / SAMPLE_RATE
    c = math.cos(w0)
    a = math.sin(w0) / (2.0 * max(q, 0.1))
    return biquad(samples, (1.0 + c) * 0.5, -(1.0 + c), (1.0 + c) * 0.5, 1.0 + a, -2.0 * c, 1.0 - a)


def bandpass(samples: list[float], hz: float, q: float = 1.8) -> list[float]:
    w0 = 2.0 * math.pi * max(30.0, min(hz, SAMPLE_RATE * 0.46)) / SAMPLE_RATE
    c = math.cos(w0)
    a = math.sin(w0) / (2.0 * max(q, 0.1))
    return biquad(samples, a, 0.0, -a, 1.0 + a, -2.0 * c, 1.0 - a)


def norm_stereo(left: list[float], right: list[float], target_rms: float, max_peak: float = 1.05) -> tuple[list[float], list[float]]:
    n = min(len(left), len(right))
    if n == 0:
        return left, right
    rms = math.sqrt((sum(v * v for v in left) + sum(v * v for v in right)) / (2.0 * n))
    if rms < 1e-6:
        return left, right
    pk = max(max(abs(v) for v in left), max(abs(v) for v in right), 1e-6)
    g = target_rms / rms
    # Prevent sparse transient bursts from blowing up to 4-5x full scale and starving choir/thunder!
    if pk * g > max_peak:
        g = max_peak / pk
    return [v * g for v in left], [v * g for v in right]


def add_stereo(dst_l: list[float], dst_r: list[float], src_l: list[float], src_r: list[float], start_i: int = 0, gain: float = 1.0) -> None:
    n = min(len(src_l), len(src_r), len(dst_l) - start_i, len(dst_r) - start_i)
    if n <= 0 or gain == 0.0:
        return
    for i in range(n):
        dst_l[start_i + i] += src_l[i] * gain
        dst_r[start_i + i] += src_r[i] * gain


def _brown(n: int, rng: random.Random) -> list[float]:
    out = [0.0] * n
    acc = 0.0
    for i in range(n):
        acc = acc * 0.991 + rng.uniform(-1.0, 1.0) * 0.16
        out[i] = max(-1.0, min(1.0, acc))
    return out


# ---------------------------------------------------------------------------
# Layer 1: Low Thunder -> Bright Lightning Power Surge + Wild Release
# ---------------------------------------------------------------------------

def build_thunder_to_lightning_surge(
    n: int,
    root_sub_hz: float,
    surge_peak_s: float,
    surge_dur_s: float,
    brightness: float,
    intensity: float,
    seed: int,
) -> tuple[list[float], list[float], list[float], list[float]]:
    """Returns (full_l, full_r, trail_send_l, trail_send_r).

    One unified physical gesture:
      1) t=0: Deep low thunder punch + tuned sub-bass weight (clean, dry, <150 Hz)
      2) rises smoothly into surging mid-high plasma energy (crossfade, zero Q sweep!)
      3) breaks open into blazing bright lightning crackle + wild jagged release!
    """
    rng = random.Random(seed)
    rng_r = random.Random(seed + 131)

    # A) Low Thunder Impact (clean mono-centered sternum weight locked to root!)
    th_l = _brown(n, rng)
    th_r = _brown(n, rng_r)
    th_l = highpass(lowpass(th_l, 150.0, q=0.707), 30.0)
    th_r = highpass(lowpass(th_r, 155.0, q=0.707), 30.0)
    low_l = [0.0] * n
    low_r = [0.0] * n
    sub_phase = 0.0
    two_pi = 2.0 * math.pi
    for i in range(n):
        t = i / SAMPLE_RATE
        # Subtle pitched thunder chest fundamental sliding gently onto exact root
        f_sub = root_sub_hz * (1.0 + 0.85 * math.exp(-t / 0.045))
        sub_phase += two_pi * f_sub / SAMPLE_RATE
        sub_env = (1.0 - math.exp(-t / 0.005)) * math.exp(-t / (0.19 + 0.16 * intensity))
        sub_val = math.sin(sub_phase) * sub_env * 0.58
        # Broadband rolling storm impact right behind the hit
        rumble_env = (1.0 - math.exp(-t / 0.007)) * (
            0.95 * math.exp(-t / (0.15 + 0.11 * intensity))
            + 0.38 * math.exp(-max(0.0, t - 0.11) / (0.28 + 0.18 * intensity)) * (1.0 if t >= 0.11 else 0.0)
        )
        low_l[i] = math.tanh((th_l[i] * 2.2 * rumble_env + sub_val) * 1.15)
        low_r[i] = math.tanh((th_r[i] * 2.2 * rumble_env + sub_val) * 1.15)

    # B) Power-Surge Plasma Core (crossfading low-mid roar -> bright high-voltage rip)
    mid_raw_l = [0.0] * n
    mid_raw_r = [0.0] * n
    hi_raw_l = [0.0] * n
    hi_raw_r = [0.0] * n

    ph_l = 0.0
    ph_r = 0.17
    jit = 0.0
    jit_hold = 0
    for i in range(n):
        t = i / SAMPLE_RATE
        if jit_hold <= 0:
            jit = rng.uniform(-1.0, 1.0)
            jit_hold = rng.randint(18, 85)
        jit_hold -= 1

        # Electrified current carrier tied musically to root octave*2 (smooth power hum!)
        f_arc = root_sub_hz * 2.0 * (1.0 + 0.09 * jit)
        ph_l += f_arc / SAMPLE_RATE
        ph_r += (f_arc * 1.014) / SAMPLE_RATE
        if ph_l >= 1.0:
            ph_l -= 1.0
        if ph_r >= 1.0:
            ph_r -= 1.0

        # Surge texture: warm raw current + airy electrical noise
        cur_l = math.sin(two_pi * ph_l) * 0.45 + (2.0 * ph_l - 1.0) * 0.35 + rng.uniform(-1.0, 1.0) * 0.55
        cur_r = math.sin(two_pi * ph_r) * 0.45 + (2.0 * ph_r - 1.0) * 0.35 + rng_r.uniform(-1.0, 1.0) * 0.55

        # Envelope: swells rapidly OUT of the low thunder to crest, then bursts wildly outward!
        rise = smoothstep(0.0, surge_peak_s, t)
        if t <= surge_peak_s:
            body_env = rise
            wild = 1.0
        else:
            dt = t - surge_peak_s
            body_env = math.exp(-dt / max(surge_dur_s, 0.08))
            # Wild surging instability on the release (NOT a flat smooth fade!)
            wild = 0.72 + 0.48 * math.sin(two_pi * (11.0 + 4.5 * jit) * dt) * math.exp(-dt / 0.35)

        mid_env = (1.0 - math.exp(-t / 0.008)) * (1.0 - 0.55 * smoothstep(surge_peak_s * 0.7, surge_peak_s + 0.16, t)) * body_env
        hi_env = (smoothstep(surge_peak_s * 0.28, surge_peak_s, t)) * body_env * wild

        mid_raw_l[i] = cur_l * mid_env
        mid_raw_r[i] = cur_r * mid_env
        hi_raw_l[i] = (cur_l + rng.uniform(-1.0, 1.0) * 0.85) * hi_env
        hi_raw_r[i] = (cur_r + rng_r.uniform(-1.0, 1.0) * 0.85) * hi_env

    mid_l = highpass(lowpass(mid_raw_l, 900.0 * brightness, q=0.707), 150.0)
    mid_r = highpass(lowpass(mid_raw_r, 930.0 * brightness, q=0.707), 150.0)
    hi_l = lowpass(highpass(hi_raw_l, 1550.0 * brightness, q=0.707), min(12200.0, 10200.0 * brightness))
    hi_r = lowpass(highpass(hi_raw_r, 1600.0 * brightness, q=0.707), min(12200.0, 10500.0 * brightness))

    # C) Bright Lightning Crackle Burst right AT the surge crest -> wild stereo release!
    crk_raw_l = [0.0] * n
    crk_raw_r = [0.0] * n
    start_crk = max(0, int((surge_peak_s * 0.72) * SAMPLE_RATE))
    end_crk = min(n, int((surge_peak_s + surge_dur_s * 2.3) * SAMPLE_RATE))
    pos = start_crk
    while pos < end_crk:
        t_pos = pos / SAMPLE_RATE
        rel_u = clamp01((t_pos - surge_peak_s) / max(surge_dur_s * 1.9, 0.12))
        pan = rng.random()
        # Tight violent cluster at the crest, fanning wilder and wider on release
        burst_n = rng.randint(2, 5)
        b_amp = (1.15 - 0.62 * rel_u) * rng.uniform(0.55, 1.25)
        for _ in range(burst_n):
            if pos >= end_crk:
                break
            slen = rng.randint(10, 68)
            pol = 1.0 if rng.random() < 0.5 else -1.0
            for j in range(min(slen, end_crk - pos)):
                if rng.random() < 0.34:
                    pol = -pol
                env = math.exp(-j / max(slen * 0.28, 2.0))
                val = (pol * 0.72 + rng.uniform(-1.0, 1.0) * 0.62) * env * b_amp
                crk_raw_l[pos + j] += val * (1.0 - pan * 0.90)
                crk_raw_r[pos + j] += val * (0.10 + pan * 0.90)
            pos += rng.randint(18, 170)
        rate = (48.0 if t_pos <= surge_peak_s + 0.12 else 22.0) * (0.75 + 0.5 * intensity)
        pos += max(180, int(rng.expovariate(rate) * SAMPLE_RATE))

    crk_l = highpass(crk_raw_l, 2100.0 * brightness, q=0.707)
    crk_r = highpass(crk_raw_r, 2150.0 * brightness, q=0.707)
    crk_l = [math.tanh(v * 2.4) for v in crk_l]
    crk_r = [math.tanh(v * 2.4) for v in crk_r]

    # Combine unified spine with clean peak headroom (thunder -> warm surge -> bright crackle!)
    low_l, low_r = norm_stereo(low_l, low_r, 0.18 + 0.04 * intensity, max_peak=0.88)
    mid_l, mid_r = norm_stereo(mid_l, mid_r, 0.09 + 0.02 * intensity, max_peak=0.68)
    hi_l, hi_r = norm_stereo(hi_l, hi_r, 0.08 + 0.025 * intensity, max_peak=0.62)
    crk_l, crk_r = norm_stereo(crk_l, crk_r, 0.07 + 0.025 * intensity, max_peak=0.86)

    full_l = [low_l[i] + mid_l[i] + hi_l[i] + crk_l[i] for i in range(n)]
    full_r = [low_r[i] + mid_r[i] + hi_r[i] + crk_r[i] for i in range(n)]
    # Echo/reverb send gets ONLY the surging plasma & lightning crackle (thunder stays tight & clean!)
    send_l = [mid_l[i] * 0.45 + hi_l[i] * 0.90 + crk_l[i] * 1.15 for i in range(n)]
    send_r = [mid_r[i] * 0.45 + hi_r[i] * 0.90 + crk_r[i] * 1.15 for i in range(n)]
    return full_l, full_r, send_l, send_r


# ---------------------------------------------------------------------------
# Layer 2: Lower-Octave Modern-Trance Vocal/Vowel Choir (velvet, zero clang!)
# ---------------------------------------------------------------------------

def build_trance_vocal_choir(
    n: int,
    freqs: list[float],
    surge_peak_s: float,
    decay_s: float,
    target_rms: float,
    bright_open: float,
    seed: int,
) -> tuple[list[float], list[float]]:
    """Warm, wide, lower-octave modern-trance vocal pad (smooth OO -> OH/AH blend).

    Low-Q parallel formants avoid any synth-piano attack or whistling filter swoosh.
    """
    rng = random.Random(seed)
    two_pi = 2.0 * math.pi

    voices = []
    for f in freqs:
        # 7 silky stereo-spread voices per pitch (lush modern trance choir width!)
        cents = [-17.0, -10.0, -4.0, 0.0, 4.5, 10.5, 17.5]
        for vi, c in enumerate(cents):
            pan = 0.5 + (0.46 if vi % 2 == 0 else -0.46) * (abs(c) / 17.5) ** 0.7
            vib_rate = rng.uniform(3.9, 5.2)
            vib_ph = rng.uniform(0.0, two_pi)
            voices.append([f * (2.0 ** (c / 1200.0)), rng.random(), 1.0 - pan, pan, vib_rate, vib_ph])

    raw_l = [0.0] * n
    raw_r = [0.0] * n
    inv_norm = 1.0 / math.sqrt(len(voices))

    for i in range(n):
        t = i / SAMPLE_RATE
        sl = 0.0
        sr = 0.0
        for v in voices:
            base_f, ph, gl, gr, vr, vp = v
            # Subtle organic choir vibrato shimmer
            inst_f = base_f * (1.0 + 0.0038 * math.sin(two_pi * vr * t + vp))
            ph += inst_f / SAMPLE_RATE
            if ph >= 1.0:
                ph -= 1.0
            v[1] = ph
            # Soft warm glottal wave (saw softened by fundamental sine = human vocal warmth!)
            glottal = 0.60 * (2.0 * ph - 1.0) + 0.40 * math.sin(two_pi * ph)
            sl += glottal * gl
            sr += glottal * gr
        # Silky choir breath air
        breath_l = rng.uniform(-1.0, 1.0) * 0.06
        breath_r = rng.uniform(-1.0, 1.0) * 0.06
        raw_l[i] = sl * inv_norm + breath_l
        raw_r[i] = sr * inv_norm + breath_r

    # Two static gentle vowel banks (low Q = velvety, zero whistle/swoosh!):
    # Dark "OO" chest foundation + warm "OH/AH" modern-trance shimmer
    oo_l = [0.0] * n
    oo_r = [0.0] * n
    for hz, q, g in [(300.0, 2.0, 1.0), (640.0, 2.2, 0.55), (2150.0, 2.6, 0.14)]:
        bl = bandpass(raw_l, hz, q=q)
        br = bandpass(raw_r, hz, q=q)
        for i in range(n):
            oo_l[i] += bl[i] * g
            oo_r[i] += br[i] * g

    ah_l = [0.0] * n
    ah_r = [0.0] * n
    for hz, q, g in [(490.0, 2.1, 0.90), (1020.0, 2.3, 0.68), (2420.0, 2.7, 0.28)]:
        bl = bandpass(raw_l, hz, q=q)
        br = bandpass(raw_r, hz, q=q)
        for i in range(n):
            ah_l[i] += bl[i] * g
            ah_r[i] += br[i] * g

    # Crossfade gently OO -> OH/AH right as the power surge crests, then relax back to OO!
    out_l = [0.0] * n
    out_r = [0.0] * n
    for i in range(n):
        t = i / SAMPLE_RATE
        u = i / max(n - 1, 1)
        open_m = bright_open * smoothstep(0.0, surge_peak_s * 1.15, t) * (1.0 - 0.55 * smoothstep(surge_peak_s + 0.08, min(1.0, surge_peak_s + decay_s * 1.1), t))
        vl = oo_l[i] * (1.0 - open_m * 0.65) + ah_l[i] * open_m
        vr = oo_r[i] * (1.0 - open_m * 0.65) + ah_r[i] * open_m
        # Smooth velvet bloom (NEVER a piano/bell slap!)
        atk = smoothstep(0.0, max(0.045, surge_peak_s * 0.95), t)
        rel = math.exp(-max(0.0, t - surge_peak_s) / max(decay_s, 0.14))
        tail = smoothstep(1.0, 0.80, u)
        g = atk * rel * tail
        out_l[i] = vl * g
        out_r[i] = vr * g

    # Gentle low-shelf cleanup so thunder owns < 110 Hz cleanly while choir owns 130-2800 Hz
    out_l = lowpass(highpass(out_l, 105.0, q=0.707), 5200.0, q=0.707)
    out_r = lowpass(highpass(out_r, 105.0, q=0.707), 5200.0, q=0.707)
    return norm_stereo(out_l, out_r, target_rms)


# ---------------------------------------------------------------------------
# Layer 3: Falling Electric Particles / After-Effect Shimmer Trail
# ---------------------------------------------------------------------------

def build_falling_particles(
    n: int,
    start_s: float,
    dur_s: float,
    density: float,
    brightness: float,
    target_rms: float,
    seed: int,
) -> tuple[list[float], list[float]]:
    """Delicate shimmering electric dust / falling embers across the release tail."""
    rng = random.Random(seed)
    start_i = int(start_s * SAMPLE_RATE)
    end_i = min(n, int((start_s + dur_s) * SAMPLE_RATE))
    if end_i <= start_i:
        return [0.0] * n, [0.0] * n

    raw_l = [0.0] * n
    raw_r = [0.0] * n
    two_pi = 2.0 * math.pi
    pos = start_i
    while pos < end_i:
        u = (pos - start_i) / max(end_i - start_i, 1)
        # Particles scatter wider and cool downward in frequency as they fall!
        pan = rng.random()
        # High crystalline spark frequency descending slowly over the after-effect tail
        f_hi = (rng.uniform(4200.0, 10800.0) * (1.0 - 0.42 * u)) * min(brightness, 1.15)
        f_hi = max(1800.0, min(14500.0, f_hi))
        plen = rng.randint(int(0.008 * SAMPLE_RATE), int(0.032 * SAMPLE_RATE))
        mag = rng.uniform(0.35, 1.0) * math.exp(-u * 1.9)
        ph = 0.0
        for j in range(min(plen, end_i - pos)):
            jt = j / plen
            # Subtle downward micro-gliss per particle (falling ionized ember!)
            ph += two_pi * (f_hi * (1.0 - 0.14 * jt)) / SAMPLE_RATE
            grain_env = math.sin(math.pi * jt) ** 1.4
            spark = (math.sin(ph) * 0.65 + rng.uniform(-1.0, 1.0) * 0.35) * grain_env * mag
            raw_l[pos + j] += spark * (1.0 - pan * 0.92)
            raw_r[pos + j] += spark * (0.08 + pan * 0.92)
        # Denser burst right after release, gradually spacing out as embers settle
        cur_rate = max(6.0, density * (1.0 - 0.68 * u))
        pos += max(80, int(rng.expovariate(cur_rate) * SAMPLE_RATE))

    out_l = highpass(raw_l, 2600.0, q=0.707)
    out_r = highpass(raw_r, 2650.0, q=0.707)
    return norm_stereo(out_l, out_r, target_rms)


# ---------------------------------------------------------------------------
# Trail FX: Dark Ping-Pong Stereo Echo + Stone-Vault FDN Reverb
# ---------------------------------------------------------------------------

def ping_pong_echo(
    left: list[float],
    right: list[float],
    delay_ms: float = 145.0,
    feedback: float = 0.44,
    mix: float = 0.36,
) -> tuple[list[float], list[float]]:
    n = len(left)
    d = max(64, int(SAMPLE_RATE * delay_ms / 1000.0))
    buf_l = [0.0] * d
    buf_r = [0.0] * d
    idx = 0
    lp_l = lp_r = 0.0
    out_l = [0.0] * n
    out_r = [0.0] * n
    for i in range(n):
        el = buf_l[idx]
        er = buf_r[idx]
        # Darken each echo bounce naturally so trail melts into misty atmosphere
        lp_l = lp_l * 0.42 + el * 0.58
        lp_r = lp_r * 0.42 + er * 0.58
        buf_l[idx] = left[i] + lp_r * feedback
        buf_r[idx] = right[i] + lp_l * feedback
        idx += 1
        if idx >= d:
            idx = 0
        out_l[i] = lp_l * mix
        out_r[i] = lp_r * mix
    return out_l, out_r


def vault_reverb(
    left: list[float],
    right: list[float],
    wet: float = 0.34,
    rt60_s: float = 1.25,
    damp: float = 0.34,
) -> tuple[list[float], list[float]]:
    n = len(left)
    sl = highpass(left, 165.0)
    sr = highpass(right, 165.0)
    delays_ms = [29.3, 37.7, 46.1, 55.9, 64.3, 73.1]
    k = len(delays_ms)
    lens = [int(SAMPLE_RATE * ms / 1000.0) for ms in delays_ms]
    gains = [10.0 ** (-3.0 * (d / SAMPLE_RATE) / max(rt60_s, 0.25)) for d in lens]
    bufs = [[0.0] * d for d in lens]
    idxs = [0] * k
    lps = [0.0] * k
    out_l = [0.0] * n
    out_r = [0.0] * n
    inv_2k = 2.0 / k
    inv_n = 1.0 / math.sqrt(k)

    for i in range(n):
        mid = (sl[i] + sr[i]) * 0.5
        side = (sl[i] - sr[i]) * 0.5
        vals = [0.0] * k
        vsum = 0.0
        for j in range(k):
            lp = lps[j] * damp + bufs[j][idxs[j]] * (1.0 - damp)
            lps[j] = lp
            v = lp * gains[j]
            vals[j] = v
            vsum += v
        hs = vsum * inv_2k
        rl = rr = 0.0
        for j in range(k):
            inp = mid + (side if (j & 1) == 0 else -side)
            bufs[j][idxs[j]] = (vals[j] - hs) + inp * inv_n
            idx = idxs[j] + 1
            if idx >= lens[j]:
                idx = 0
            idxs[j] = idx
            if (j & 1) == 0:
                rl += vals[j]
            else:
                rr += vals[j]
        out_l[i] = rl * wet * 0.56
        out_r[i] = rr * wet * 0.56
    return out_l, out_r


def master(left: list[float], right: list[float], target_rms: float = 0.20, peak: float = 0.92, thresh: float = 0.72) -> tuple[list[float], list[float]]:
    l = dc_block(left)
    r = dc_block(right)
    n = min(len(l), len(r))
    if n == 0:
        return l, r
    raw_pk = max(max(abs(v) for v in l), max(abs(v) for v in r))
    if raw_pk < 1e-6:
        return l, r
    gate = raw_pk * 0.025
    sq = 0.0
    cnt = 0
    for i in range(n):
        if abs(l[i]) >= gate or abs(r[i]) >= gate:
            sq += l[i] * l[i] + r[i] * r[i]
            cnt += 2
    active_rms = math.sqrt(sq / max(cnt, 1))
    gain = min(target_rms / max(active_rms, 1e-5), 1.95 / raw_pk)

    def lim(x: float) -> float:
        y = x * gain
        ay = abs(y)
        if ay <= thresh:
            return y
        sgn = 1.0 if y >= 0.0 else -1.0
        head = peak - thresh
        return sgn * (thresh + head * math.tanh((ay - thresh) / max(head, 1e-4)))

    ol = [lim(v) for v in l]
    or_ = [lim(v) for v in r]
    m = max(max(abs(v) for v in ol), max(abs(v) for v in or_))
    if m > peak:
        s = peak / m
        ol = [v * s for v in ol]
        or_ = [v * s for v in or_]
    fade_n = min(n, int(0.028 * SAMPLE_RATE))
    for i in range(fade_n):
        f = i / max(fade_n, 1)
        idx = n - 1 - i
        ol[idx] *= f
        or_[idx] *= f
    return ol, or_


# ---------------------------------------------------------------------------
# Cue builders: Command (D1/D2) vs Righteousness (E1/E2) — zero bells!
# ---------------------------------------------------------------------------

def make_stack_sound(tier: int, profile: str) -> tuple[list[float], list[float]]:
    is_rgt = (profile == "righteousness")
    seed_base = 8200 if is_rgt else 5200

    if is_rgt:
        # Celestial lightning storm — E1 thunder sub, E2-B2-E3 lower-octave trance choir
        root_sub = 41.20
        choir_pitches = [82.41, 123.47, 164.81]           # deep E2 power fifth
        choir_full = [82.41, 123.47, 164.81, 196.00]      # dark Em add on Tier 3 / Unleash
        bright = 1.18
    else:
        # Solar judgment wrath — D1 thunder sub, D2-A2-D3 lower-octave trance choir
        root_sub = 36.71
        choir_pitches = [73.42, 110.00, 146.83]           # deep D2 power fifth
        choir_full = [73.42, 110.00, 146.83, 174.61]      # dark Dm add on Tier 3 / Unleash
        bright = 0.96

    if tier == 1:
        dur = 0.95
        n = int(dur * SAMPLE_RATE)
        surge_peak = 0.072
        l, r, send_l, send_r = build_thunder_to_lightning_surge(
            n, root_sub, surge_peak_s=surge_peak, surge_dur_s=0.14,
            brightness=bright, intensity=0.55, seed=seed_base + 1,
        )
        cl, cr = build_trance_vocal_choir(
            n, choir_pitches[:2], surge_peak_s=surge_peak, decay_s=0.30,
            target_rms=0.070, bright_open=0.45, seed=seed_base + 2,
        )
        pl, pr = build_falling_particles(
            n, start_s=surge_peak + 0.05, dur_s=0.60, density=46.0,
            brightness=bright, target_rms=0.046, seed=seed_base + 3,
        )
        add_stereo(l, r, cl, cr)
        add_stereo(l, r, pl, pr)
        add_stereo(send_l, send_r, cl, cr, gain=0.80)
        add_stereo(send_l, send_r, pl, pr, gain=0.90)
        el, er = ping_pong_echo(send_l, send_r, delay_ms=125.0, feedback=0.38, mix=0.30)
        vl, vr = vault_reverb(send_l, send_r, wet=0.28, rt60_s=0.84, damp=0.36)
        add_stereo(l, r, el, er)
        add_stereo(l, r, vl, vr)
        return master(l, r, target_rms=0.19, peak=0.89, thresh=0.70)

    if tier == 2:
        dur = 1.32
        n = int(dur * SAMPLE_RATE)
        surge_peak = 0.095
        l, r, send_l, send_r = build_thunder_to_lightning_surge(
            n, root_sub, surge_peak_s=surge_peak, surge_dur_s=0.22,
            brightness=bright, intensity=0.80, seed=seed_base + 11,
        )
        cl, cr = build_trance_vocal_choir(
            n, choir_pitches, surge_peak_s=surge_peak, decay_s=0.44,
            target_rms=0.092, bright_open=0.66, seed=seed_base + 12,
        )
        pl, pr = build_falling_particles(
            n, start_s=surge_peak + 0.06, dur_s=0.90, density=66.0,
            brightness=bright, target_rms=0.056, seed=seed_base + 13,
        )
        add_stereo(l, r, cl, cr)
        add_stereo(l, r, pl, pr)
        add_stereo(send_l, send_r, cl, cr, gain=0.88)
        add_stereo(send_l, send_r, pl, pr, gain=0.98)
        el, er = ping_pong_echo(send_l, send_r, delay_ms=145.0, feedback=0.44, mix=0.36)
        vl, vr = vault_reverb(send_l, send_r, wet=0.34, rt60_s=1.08, damp=0.34)
        add_stereo(l, r, el, er)
        add_stereo(l, r, vl, vr)
        return master(l, r, target_rms=0.21, peak=0.91, thresh=0.72)

    if tier == 3:
        dur = 1.88
        n = int(dur * SAMPLE_RATE)
        surge_peak = 0.125
        l, r, send_l, send_r = build_thunder_to_lightning_surge(
            n, root_sub, surge_peak_s=surge_peak, surge_dur_s=0.32,
            brightness=bright * 1.04, intensity=1.10, seed=seed_base + 21,
        )
        cl, cr = build_trance_vocal_choir(
            n, choir_full, surge_peak_s=surge_peak, decay_s=0.64,
            target_rms=0.115, bright_open=0.84, seed=seed_base + 22,
        )
        pl, pr = build_falling_particles(
            n, start_s=surge_peak + 0.08, dur_s=1.34, density=88.0,
            brightness=bright * 1.06, target_rms=0.068, seed=seed_base + 23,
        )
        add_stereo(l, r, cl, cr)
        add_stereo(l, r, pl, pr)
        add_stereo(send_l, send_r, cl, cr, gain=0.92)
        add_stereo(send_l, send_r, pl, pr, gain=1.06)
        el, er = ping_pong_echo(send_l, send_r, delay_ms=165.0, feedback=0.48, mix=0.41)
        vl, vr = vault_reverb(send_l, send_r, wet=0.40, rt60_s=1.36, damp=0.31)
        add_stereo(l, r, el, er)
        add_stereo(l, r, vl, vr)
        return master(l, r, target_rms=0.22, peak=0.93, thresh=0.73)

    # UNLEASH (tier == 4): Low tectonic thunder -> colossal wild power surge -> soaring trance choir -> cascading echo & embers!
    dur = 2.15
    n = int(dur * SAMPLE_RATE)
    surge_peak = 0.145
    l, r, send_l, send_r = build_thunder_to_lightning_surge(
        n, root_sub, surge_peak_s=surge_peak, surge_dur_s=0.38,
        brightness=bright * 1.08, intensity=1.28, seed=seed_base + 31,
    )
    cl, cr = build_trance_vocal_choir(
        n, choir_full, surge_peak_s=surge_peak, decay_s=0.80,
        target_rms=0.125, bright_open=0.92, seed=seed_base + 32,
    )
    pl, pr = build_falling_particles(
        n, start_s=surge_peak + 0.08, dur_s=1.60, density=108.0,
        brightness=bright * 1.08, target_rms=0.075, seed=seed_base + 33,
    )
    add_stereo(l, r, cl, cr)
    add_stereo(l, r, pl, pr)
    add_stereo(send_l, send_r, cl, cr, gain=0.95)
    add_stereo(send_l, send_r, pl, pr, gain=1.10)
    el, er = ping_pong_echo(send_l, send_r, delay_ms=178.0, feedback=0.52, mix=0.44)
    vl, vr = vault_reverb(send_l, send_r, wet=0.44, rt60_s=1.55, damp=0.29)
    add_stereo(l, r, el, er)
    add_stereo(l, r, vl, vr)
    return master(l, r, target_rms=0.23, peak=0.94, thresh=0.74)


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
                "-b:a", "192k",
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
    # Check low-thunder-to-bright-lightning spectral trajectory (early vs surge ZCR)
    a = min(n, int(0.06 * SAMPLE_RATE))
    b = min(n, int(0.24 * SAMPLE_RATE))
    zcr_early = sum(1 for i in range(1, max(a, 2)) if (left[i] >= 0) != (left[i - 1] >= 0)) / max(a / SAMPLE_RATE, 1e-4)
    zcr_mid = sum(1 for i in range(max(a, 1), max(b, a + 2)) if (left[i] >= 0) != (left[i - 1] >= 0)) / max((b - a) / SAMPLE_RATE, 1e-4)
    return f"dur={n/SAMPLE_RATE:.2f}s pk={peak:.2f} rms={rms:.2f} crest={crest_db:.1f}dB zcr={zcr_early:.0f}->{zcr_mid:.0f}->{zcr:.0f}Hz w={diff:.2f}"


def generate_all(sound_dir: str) -> None:
    os.makedirs(sound_dir, exist_ok=True)
    for entry in os.listdir(sound_dir):
        if entry.endswith(".ogg"):
            os.remove(os.path.join(sound_dir, entry))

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
        out_ogg = os.path.join(sound_dir, f"{name}.ogg")
        write_ogg_stereo(out_ogg, left, right)
        print(f"wrote {name}.ogg ({sound_stats(left, right)})")


if __name__ == "__main__":
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    generate_all(os.path.join(root, "media", "sounds"))
