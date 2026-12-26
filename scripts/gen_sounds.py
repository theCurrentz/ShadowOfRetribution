#!/usr/bin/env python3
"""Procedural HOLY WRATH sound engine for Shadow of Retribution.

Mix hierarchy (front -> back):
  1. CHOIR (lead)   Ensemble formant choir. Band-limited vowel wavetables
                    (additive harmonics shaped by real male/alto formant
                    envelopes), 5 detuned voices per note with vibrato,
                    pitch drift, onset jitter, and formant breath noise.
                    Vowel morphs "OH" -> "AH" as the hit blooms.
  2. THUNDER (low)  Dry sub + brown-noise boom under 160 Hz. Felt, not heard.
  3. STRIKE (top)   One short, controlled lightning crack. Not a noise bed.
  4. AFTERGLOW      Quiet tail: glassy pitched sparks falling through the
                    chord + sparse electric crackle, sent to ping-pong echo.
  5. SPACE          Long cathedral FDN reverb on everything but the thunder.

Missile Barrage-style proc arc: impact -> shimmering bloom -> echoing
sparkle tail. Pure stdlib Python + ffmpeg (Vorbis 192k stereo).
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
TWO_PI = 2.0 * math.pi


def clamp01(v: float) -> float:
    return 0.0 if v <= 0.0 else (1.0 if v >= 1.0 else v)


def smoothstep(e0: float, e1: float, x: float) -> float:
    if e0 == e1:
        return 0.0
    t = clamp01((x - e0) / (e1 - e0))
    return t * t * (3.0 - 2.0 * t)


# ---------------------------------------------------------------------------
# Filters
# ---------------------------------------------------------------------------

def dc_block(x: list[float], hz: float = 20.0) -> list[float]:
    r = math.exp(-TWO_PI * hz / SAMPLE_RATE)
    out = [0.0] * len(x)
    xp = yp = 0.0
    for i, v in enumerate(x):
        y = v - xp + r * yp
        xp, yp = v, y
        out[i] = y
    return out


def _biquad(x, b0, b1, b2, a0, a1, a2):
    b0, b1, b2, a1, a2 = b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0
    x1 = x2 = y1 = y2 = 0.0
    out = [0.0] * len(x)
    for i, x0 in enumerate(x):
        y0 = b0 * x0 + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
        x2, x1, y2, y1 = x1, x0, y1, y0
        out[i] = y0
    return out


def lowpass(x, hz, q=0.707):
    w = TWO_PI * max(20.0, min(hz, SAMPLE_RATE * 0.46)) / SAMPLE_RATE
    c, a = math.cos(w), math.sin(w) / (2.0 * q)
    return _biquad(x, (1 - c) / 2, 1 - c, (1 - c) / 2, 1 + a, -2 * c, 1 - a)


def highpass(x, hz, q=0.707):
    w = TWO_PI * max(20.0, min(hz, SAMPLE_RATE * 0.46)) / SAMPLE_RATE
    c, a = math.cos(w), math.sin(w) / (2.0 * q)
    return _biquad(x, (1 + c) / 2, -(1 + c), (1 + c) / 2, 1 + a, -2 * c, 1 - a)


def bandpass(x, hz, q=1.0):
    w = TWO_PI * max(20.0, min(hz, SAMPLE_RATE * 0.46)) / SAMPLE_RATE
    c, a = math.cos(w), math.sin(w) / (2.0 * q)
    return _biquad(x, a, 0.0, -a, 1 + a, -2 * c, 1 - a)


def rms_of(l, r):
    n = max(1, min(len(l), len(r)))
    return math.sqrt((sum(v * v for v in l) + sum(v * v for v in r)) / (2 * n))


def scale_to(l, r, target_rms, max_peak=1.0):
    rm = rms_of(l, r)
    if rm < 1e-9:
        return l, r
    pk = max(max(abs(v) for v in l), max(abs(v) for v in r))
    g = min(target_rms / rm, max_peak / max(pk, 1e-9))
    return [v * g for v in l], [v * g for v in r]


def mix(dl, dr, sl, sr, gain=1.0, start=0):
    n = min(len(sl), len(dl) - start)
    for i in range(max(0, n)):
        dl[start + i] += sl[i] * gain
        dr[start + i] += sr[i] * gain


# ---------------------------------------------------------------------------
# 1. Ensemble formant choir
# ---------------------------------------------------------------------------

# (freq, bandwidth, amplitude) — classic choir formant data
VOWELS = {
    "ah": [(730, 90, 1.00), (1090, 110, 0.50), (2440, 160, 0.22), (3400, 250, 0.12), (4500, 300, 0.05)],
    "oh": [(500, 80, 1.00), (850, 100, 0.42), (2500, 140, 0.10), (3300, 220, 0.06), (4300, 280, 0.03)],
    "oo": [(330, 70, 1.00), (720, 90, 0.25), (2400, 140, 0.05), (3200, 200, 0.03), (4200, 260, 0.015)],
    "eh": [(560, 85, 1.00), (1700, 120, 0.40), (2600, 160, 0.25), (3500, 250, 0.10), (4500, 300, 0.05)],
}


def _vowel_env(f: float, vowel: str) -> float:
    e = 0.0
    for fc, bw, amp in VOWELS[vowel]:
        d = (f - fc) / (bw * 0.5)
        e += amp / (1.0 + d * d)
    return e + 0.012


_TABLE_CACHE: dict = {}


def vowel_table(f0: float, vowel: str, size: int = 2048, seed: int = 0) -> list[float]:
    key = (round(f0, 2), vowel, seed)
    if key in _TABLE_CACHE:
        return _TABLE_CACHE[key]
    rng = random.Random(seed * 7919 + int(f0 * 10))
    kmax = int(min(6800.0, SAMPLE_RATE * 0.42) / f0)
    harm = []
    for k in range(1, kmax + 1):
        amp = _vowel_env(k * f0, vowel) / (k ** 0.75)
        harm.append((k, amp, rng.uniform(0.0, TWO_PI)))
    tab = [0.0] * (size + 1)
    for i in range(size):
        p = TWO_PI * i / size
        tab[i] = sum(a * math.sin(k * p + ph) for k, a, ph in harm)
    pk = max(abs(v) for v in tab) or 1.0
    tab = [v / pk for v in tab]
    tab[size] = tab[0]
    _TABLE_CACHE[key] = tab
    return tab


def build_choir(
    n: int,
    notes: list[tuple[float, float]],
    vowel_a: str,
    vowel_b: str,
    attack_s: float,
    hold_s: float,
    release_s: float,
    morph_s: float,
    seed: int,
) -> tuple[list[float], list[float]]:
    """notes: [(freq, gain)]. Returns dry stereo choir."""
    rng = random.Random(seed)
    size = 2048
    out_l = [0.0] * n
    out_r = [0.0] * n
    voices_per_note = 5

    for ni, (f0, note_gain) in enumerate(notes):
        ta = vowel_table(f0, vowel_a, size, seed=ni)
        tb = vowel_table(f0, vowel_b, size, seed=ni + 50)
        for v in range(voices_per_note):
            det = 2.0 ** (rng.uniform(-13.0, 13.0) / 1200.0)
            vib_rate = rng.uniform(4.6, 5.9)
            vib_depth = rng.uniform(0.0028, 0.0050)
            vib_ph = rng.uniform(0.0, TWO_PI)
            drift_rate = rng.uniform(0.25, 0.7)
            drift_ph = rng.uniform(0.0, TWO_PI)
            onset = int(rng.uniform(0.0, 0.028) * SAMPLE_RATE)
            pan = 0.5 + (v - (voices_per_note - 1) / 2) / (voices_per_note - 1) * 0.86 * (1 if (ni + v) % 2 else -1)
            pan = clamp01(pan)
            gl = math.cos(pan * math.pi / 2)
            gr = math.sin(pan * math.pi / 2)
            ph = rng.random()
            g = note_gain / voices_per_note ** 0.5
            for i in range(onset, n):
                t = (i - onset) / SAMPLE_RATE
                if t < attack_s:
                    env = smoothstep(0.0, attack_s, t)
                elif t < attack_s + hold_s:
                    env = 1.0
                else:
                    env = math.exp(-(t - attack_s - hold_s) / release_s)
                if env < 1e-4 and t > attack_s:
                    break
                fm = 1.0 + vib_depth * min(1.0, t / 0.18) * math.sin(TWO_PI * vib_rate * t + vib_ph) \
                    + 0.0018 * math.sin(TWO_PI * drift_rate * t + drift_ph)
                ph += f0 * det * fm / SAMPLE_RATE
                ph -= int(ph)
                x = ph * size
                j = int(x)
                fr = x - j
                a = ta[j] + (ta[j + 1] - ta[j]) * fr
                b = tb[j] + (tb[j + 1] - tb[j]) * fr
                m = smoothstep(0.0, morph_s, t)
                s = (a * (1.0 - m) + b * m) * env * g
                out_l[i] += s * gl
                out_r[i] += s * gr

    # Breath: noise through the target vowel's F1/F2 for a human air layer
    nl = [rng.uniform(-1, 1) for _ in range(n)]
    nr = [rng.uniform(-1, 1) for _ in range(n)]
    f1, f2 = VOWELS[vowel_b][0][0], VOWELS[vowel_b][1][0]
    bl = [p + q * 0.6 for p, q in zip(bandpass(nl, f1, 4.0), bandpass(nl, f2, 5.0))]
    br = [p + q * 0.6 for p, q in zip(bandpass(nr, f1, 4.0), bandpass(nr, f2, 5.0))]
    for i in range(n):
        t = i / SAMPLE_RATE
        env = smoothstep(0.0, attack_s, t) * (1.0 if t < attack_s + hold_s else math.exp(-(t - attack_s - hold_s) / release_s))
        out_l[i] += bl[i] * env * 0.05
        out_r[i] += br[i] * env * 0.05

    out_l = lowpass(highpass(out_l, 90.0), 7500.0)
    out_r = lowpass(highpass(out_r, 90.0), 7500.0)
    return out_l, out_r


# ---------------------------------------------------------------------------
# 2. Low thunder
# ---------------------------------------------------------------------------

def build_thunder(n: int, root_hz: float, length_s: float, seed: int) -> tuple[list[float], list[float]]:
    rng = random.Random(seed)
    acc_l = acc_r = 0.0
    bl = [0.0] * n
    br = [0.0] * n
    for i in range(n):
        acc_l = acc_l * 0.993 + rng.uniform(-1, 1) * 0.15
        acc_r = acc_r * 0.993 + rng.uniform(-1, 1) * 0.15
        bl[i], br[i] = acc_l, acc_r
    bl = highpass(lowpass(bl, 160.0), 32.0)
    br = highpass(lowpass(br, 165.0), 32.0)
    ph = 0.0
    out_l = [0.0] * n
    out_r = [0.0] * n
    for i in range(n):
        t = i / SAMPLE_RATE
        f = root_hz * (1.0 + 1.2 * math.exp(-t / 0.035))
        ph += TWO_PI * f / SAMPLE_RATE
        atk = 1.0 - math.exp(-t / 0.004)
        sub = math.sin(ph) * atk * math.exp(-t / (length_s * 0.40)) * 0.9
        roll = atk * (math.exp(-t / (length_s * 0.30)) + 0.35 * math.exp(-max(0.0, t - 0.09) / (length_s * 0.55)) * (t > 0.09))
        out_l[i] = math.tanh(sub + bl[i] * 3.0 * roll)
        out_r[i] = math.tanh(sub + br[i] * 3.0 * roll)
    return out_l, out_r


# ---------------------------------------------------------------------------
# 3. Lightning strike (one controlled crack)
# ---------------------------------------------------------------------------

def build_strike(n: int, start_s: float, intensity: float, seed: int) -> tuple[list[float], list[float]]:
    rng = random.Random(seed)
    out_l = [0.0] * n
    out_r = [0.0] * n
    s0 = int(start_s * SAMPLE_RATE)
    ln = min(n - s0, int(0.09 * SAMPLE_RATE))
    raw_l = [0.0] * ln
    raw_r = [0.0] * ln
    # a few forked sub-strikes, each a tiny decaying noise burst
    t_off = 0
    for k in range(2 + int(intensity * 2)):
        amp = (1.0 if k == 0 else rng.uniform(0.35, 0.7))
        pan = rng.uniform(0.2, 0.8)
        dec = rng.uniform(0.004, 0.012)
        for j in range(t_off, ln):
            tt = (j - t_off) / SAMPLE_RATE
            e = amp * math.exp(-tt / dec)
            if e < 1e-3:
                break
            v = rng.uniform(-1, 1) * e
            raw_l[j] += v * (1.0 - pan)
            raw_r[j] += v * pan
        t_off += int(rng.uniform(0.008, 0.022) * SAMPLE_RATE)
        if t_off >= ln:
            break
    fl = lowpass(highpass(raw_l, 1400.0), 9000.0)
    fr = lowpass(highpass(raw_r, 1400.0), 9000.0)
    for j in range(ln):
        out_l[s0 + j] = fl[j]
        out_r[s0 + j] = fr[j]
    return out_l, out_r


# ---------------------------------------------------------------------------
# 4. Afterglow: falling glass sparks + sparse electric crackle
# ---------------------------------------------------------------------------

def build_afterglow(n: int, start_s: float, dur_s: float, spark_freqs: list[float], density: float, seed: int):
    rng = random.Random(seed)
    sp_l = [0.0] * n
    sp_r = [0.0] * n
    s0 = int(start_s * SAMPLE_RATE)
    s1 = min(n, int((start_s + dur_s) * SAMPLE_RATE))
    pos = s0
    while pos < s1:
        u = (pos - s0) / max(1, s1 - s0)
        f = rng.choice(spark_freqs) * (2.0 if rng.random() < 0.3 else 1.0)
        dec = rng.uniform(0.05, 0.16)
        amp = rng.uniform(0.4, 1.0) * (1.0 - 0.75 * u)
        pan = rng.random()
        gl, gr = math.cos(pan * math.pi / 2), math.sin(pan * math.pi / 2)
        ln = min(s1 - pos, int(dec * 5 * SAMPLE_RATE))
        ph = 0.0
        for j in range(ln):
            tt = j / SAMPLE_RATE
            ph += TWO_PI * f * (1.0 - 0.025 * tt / dec) / SAMPLE_RATE  # slight fall in pitch
            e = amp * (1.0 - math.exp(-tt / 0.0015)) * math.exp(-tt / dec)
            v = (math.sin(ph) + 0.25 * math.sin(2.0 * ph + 0.7)) * e
            sp_l[pos + j] += v * gl
            sp_r[pos + j] += v * gr
        rate = density * (1.0 - 0.6 * u)
        pos += max(200, int(rng.expovariate(max(rate, 2.0)) * SAMPLE_RATE))

    ck_l = [0.0] * n
    ck_r = [0.0] * n
    pos = s0
    while pos < s1:
        u = (pos - s0) / max(1, s1 - s0)
        ln = rng.randint(30, 160)
        amp = rng.uniform(0.3, 1.0) * (1.0 - 0.8 * u)
        pan = rng.random()
        for j in range(min(ln, s1 - pos)):
            v = rng.uniform(-1, 1) * amp * math.exp(-j / (ln * 0.3))
            ck_l[pos + j] += v * (1 - pan)
            ck_r[pos + j] += v * pan
        pos += max(400, int(rng.expovariate(density * 0.45) * SAMPLE_RATE))
    ck_l = highpass(ck_l, 3200.0)
    ck_r = highpass(ck_r, 3200.0)
    return sp_l, sp_r, ck_l, ck_r


# ---------------------------------------------------------------------------
# 5. Space: ping-pong echo + cathedral FDN
# ---------------------------------------------------------------------------

def ping_pong(l, r, delay_ms, feedback, damp=0.45):
    n = len(l)
    d = int(SAMPLE_RATE * delay_ms / 1000.0)
    bl = [0.0] * d
    br = [0.0] * d
    idx = 0
    pl = pr = 0.0
    ol = [0.0] * n
    orr = [0.0] * n
    for i in range(n):
        el, er = bl[idx], br[idx]
        pl = pl * damp + el * (1 - damp)
        pr = pr * damp + er * (1 - damp)
        bl[idx] = l[i] + pr * feedback
        br[idx] = r[i] + pl * feedback
        idx = (idx + 1) % d
        ol[i], orr[i] = pl, pr
    return ol, orr


def cathedral(l, r, rt60, damp=0.30, predelay_ms=22.0):
    n = len(l)
    sl = highpass(l, 180.0)
    sr = highpass(r, 180.0)
    pd = int(SAMPLE_RATE * predelay_ms / 1000.0)
    delays = [37.1, 43.9, 51.7, 59.3, 67.9, 77.3, 86.9, 97.1]
    k = len(delays)
    lens = [int(SAMPLE_RATE * d / 1000.0) for d in delays]
    gains = [10.0 ** (-3.0 * (d / SAMPLE_RATE) / rt60) for d in lens]
    bufs = [[0.0] * d for d in lens]
    idxs = [0] * k
    lps = [0.0] * k
    ol = [0.0] * n
    orr = [0.0] * n
    hk = 2.0 / k
    inorm = 1.0 / math.sqrt(k)
    for i in range(n):
        si = i - pd
        a = sl[si] if si >= 0 else 0.0
        b = sr[si] if si >= 0 else 0.0
        mid, side = (a + b) * 0.5, (a - b) * 0.5
        vals = [0.0] * k
        tot = 0.0
        for j in range(k):
            lp = lps[j] * damp + bufs[j][idxs[j]] * (1 - damp)
            lps[j] = lp
            vals[j] = lp * gains[j]
            tot += vals[j]
        hs = tot * hk
        yl = yr = 0.0
        for j in range(k):
            bufs[j][idxs[j]] = (vals[j] - hs) + (mid + (side if j & 1 == 0 else -side)) * inorm
            idxs[j] = (idxs[j] + 1) % lens[j]
            if j & 1 == 0:
                yl += vals[j]
            else:
                yr += vals[j]
        ol[i], orr[i] = yl * 0.5, yr * 0.5
    return ol, orr


def master(l, r, target_rms, peak=0.93, thresh=0.70):
    l, r = dc_block(l), dc_block(r)
    n = len(l)
    pk = max(max(abs(v) for v in l), max(abs(v) for v in r))
    gate = pk * 0.03
    sq = c = 0
    for i in range(n):
        if abs(l[i]) > gate or abs(r[i]) > gate:
            sq += l[i] * l[i] + r[i] * r[i]
            c += 2
    g = min(target_rms / max(math.sqrt(sq / max(c, 1)), 1e-6), 2.0 / max(pk, 1e-6))

    def lim(x):
        y = x * g
        a = abs(y)
        if a <= thresh:
            return y
        h = peak - thresh
        return math.copysign(thresh + h * math.tanh((a - thresh) / h), y)

    ol = [lim(v) for v in l]
    orr = [lim(v) for v in r]
    fade = int(0.03 * SAMPLE_RATE)
    for i in range(fade):
        f = i / fade
        ol[n - 1 - i] *= f
        orr[n - 1 - i] *= f
    return ol, orr


# ---------------------------------------------------------------------------
# Cue design
# ---------------------------------------------------------------------------

def note(name_hz: float, gain: float = 1.0) -> tuple[float, float]:
    return (name_hz, gain)


# Tier settings: (dur, choir notes key, attack, hold, release, morph, thunder len,
#                 strike intensity, afterglow dur, spark density, echo ms, fb, rt60, layer levels)
def make_stack_sound(tier: int, profile: str) -> tuple[list[float], list[float]]:
    rgt = profile == "righteousness"
    seed = (9100 if rgt else 6100) + tier * 37
    # Root D (Command, darker "oh") / E (Righteousness, brighter "ah"/"eh")
    R = 41.20 if rgt else 36.71                    # E1 / D1
    st = lambda semis: R * 2.0 ** (semis / 12.0)    # noqa: E731

    root3, fifth3, root4, min3_4, maj3_4, fifth4, root5 = st(24), st(31), st(36), st(39), st(40), st(43), st(48)
    vowel_a, vowel_b = ("oh", "eh") if rgt else ("oo", "ah")

    if tier == 1:
        dur = 1.05
        notes = [note(root3, 1.0), note(fifth3, 0.8), note(root4, 0.7)]
        atk, hold, rel, morph = 0.020, 0.06, 0.22, 0.12
        th_len, strike_i = 0.45, 0.4
        ag_dur, ag_dens = 0.75, 16.0
        echo_ms, fb, rt60 = 150.0, 0.35, 1.5
        lv = dict(choir=0.150, thunder=0.075, strike=0.030, spark=0.020, crackle=0.008, echo=0.55, verb=0.45)
        tgt = 0.17
    elif tier == 2:
        dur = 1.45
        notes = [note(root3, 1.0), note(fifth3, 0.85), note(root4, 0.8), note(min3_4, 0.55)]
        atk, hold, rel, morph = 0.025, 0.10, 0.34, 0.18
        th_len, strike_i = 0.6, 0.7
        ag_dur, ag_dens = 1.05, 22.0
        echo_ms, fb, rt60 = 165.0, 0.40, 1.8
        lv = dict(choir=0.160, thunder=0.085, strike=0.034, spark=0.022, crackle=0.009, echo=0.58, verb=0.50)
        tgt = 0.19
    elif tier == 3:
        dur = 2.0
        notes = [note(R * 4, 0.55), note(root3, 1.0), note(fifth3, 0.9), note(root4, 0.85), note(min3_4, 0.65), note(fifth4, 0.5)]
        atk, hold, rel, morph = 0.035, 0.16, 0.50, 0.25
        th_len, strike_i = 0.8, 1.0
        ag_dur, ag_dens = 1.5, 28.0
        echo_ms, fb, rt60 = 180.0, 0.45, 2.1
        lv = dict(choir=0.170, thunder=0.095, strike=0.038, spark=0.024, crackle=0.010, echo=0.62, verb=0.55)
        tgt = 0.20
    else:
        # Unleash: wrath resolves to a MAJOR (Picardy) chord — holy judgement
        dur = 2.35
        notes = [note(R * 4, 0.65), note(root3, 1.0), note(fifth3, 0.9), note(root4, 0.85), note(maj3_4, 0.7), note(fifth4, 0.55), note(root5, 0.35)]
        atk, hold, rel, morph = 0.018, 0.20, 0.62, 0.20
        th_len, strike_i = 1.0, 1.3
        ag_dur, ag_dens = 1.8, 34.0
        echo_ms, fb, rt60 = 190.0, 0.50, 2.4
        lv = dict(choir=0.175, thunder=0.105, strike=0.042, spark=0.026, crackle=0.011, echo=0.66, verb=0.60)
        tgt = 0.21

    n = int(dur * SAMPLE_RATE)

    cl, cr = build_choir(n, notes, vowel_a, vowel_b, atk, hold, rel, morph, seed + 1)
    cl, cr = scale_to(cl, cr, lv["choir"])

    tl, tr = build_thunder(n, R, th_len, seed + 2)
    tl, tr = scale_to(tl, tr, lv["thunder"])

    sl, sr = build_strike(n, 0.004, strike_i, seed + 3)
    sl, sr = scale_to(sl, sr, lv["strike"], max_peak=0.45)

    spark_freqs = [root4 * 4, fifth4 * 2, root5 * 2, (maj3_4 if tier == 4 else min3_4) * 4]
    pl, pr, kl, kr = build_afterglow(n, 0.06, ag_dur, spark_freqs, ag_dens, seed + 4)
    pl, pr = scale_to(pl, pr, lv["spark"], max_peak=0.30)
    kl, kr = scale_to(kl, kr, lv["crackle"], max_peak=0.18)

    # Echo bus: sparks, crackle, a touch of choir
    el = [pl[i] + kl[i] + cl[i] * 0.18 for i in range(n)]
    er = [pr[i] + kr[i] + cr[i] * 0.18 for i in range(n)]
    el, er = ping_pong(el, er, echo_ms, fb)

    # Cathedral bus: choir, strike, afterglow (thunder stays dry)
    vl = [cl[i] + sl[i] * 0.6 + pl[i] + kl[i] * 0.5 + el[i] * 0.4 for i in range(n)]
    vr = [cr[i] + sr[i] * 0.6 + pr[i] + kr[i] * 0.5 + er[i] * 0.4 for i in range(n)]
    rl, rr = cathedral(vl, vr, rt60)

    out_l = [cl[i] + tl[i] + sl[i] + pl[i] + kl[i] + el[i] * lv["echo"] + rl[i] * lv["verb"] for i in range(n)]
    out_r = [cr[i] + tr[i] + sr[i] + pr[i] + kr[i] + er[i] * lv["echo"] + rr[i] * lv["verb"] for i in range(n)]
    return master(out_l, out_r, tgt)


# ---------------------------------------------------------------------------
# IO
# ---------------------------------------------------------------------------

def write_ogg_stereo(path: str, left: list[float], right: list[float]) -> None:
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        wav_path = tmp.name
    try:
        n = min(len(left), len(right))
        frames = bytearray()
        for i in range(n):
            frames += struct.pack(
                "<hh",
                int(max(-32767, min(32767, round(left[i] * 32767)))),
                int(max(-32767, min(32767, round(right[i] * 32767)))),
            )
        with wave.open(wav_path, "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(SAMPLE_RATE)
            wf.writeframes(bytes(frames))
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", wav_path, "-ac", "2",
             "-c:a", "vorbis", "-strict", "-2", "-b:a", "192k", path],
            check=True,
        )
    finally:
        if os.path.exists(wav_path):
            os.remove(wav_path)


def sound_stats(left: list[float], right: list[float]) -> str:
    n = len(left)
    peak = max(max(abs(s) for s in left), max(abs(s) for s in right))
    rms = rms_of(left, right)
    crest = 20.0 * math.log10(max(peak, 1e-6) / max(rms, 1e-6))
    width = math.sqrt(sum((left[i] - right[i]) ** 2 for i in range(n)) / n)
    return f"dur={n / SAMPLE_RATE:.2f}s pk={peak:.2f} rms={rms:.2f} crest={crest:.1f}dB w={width:.2f}"


def generate_all(sound_dir: str) -> None:
    os.makedirs(sound_dir, exist_ok=True)
    for entry in os.listdir(sound_dir):
        if entry.endswith(".ogg"):
            os.remove(os.path.join(sound_dir, entry))
    for profile in ("command", "righteousness"):
        for tier, cue in ((1, "stack_1"), (2, "stack_2"), (3, "stack_3"), (4, "unleash")):
            name = f"{cue}_{profile}"
            left, right = make_stack_sound(tier, profile)
            write_ogg_stereo(os.path.join(sound_dir, f"{name}.ogg"), left, right)
            print(f"wrote {name}.ogg ({sound_stats(left, right)})")


if __name__ == "__main__":
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    generate_all(os.path.join(root, "media", "sounds"))
