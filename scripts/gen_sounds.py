#!/usr/bin/env python3
"""Procedural Diablo 2-inspired HOLY WRATHFUL LIGHTNING sound engine
for Shadow of Retribution.

Acoustic palette (inspired by Fist of the Heavens, Holy Shock, Charged Bolt,
and Tristram / Act IV cathedral soundscapes):
  - Supersonic air-split lightning cracks (clustered bipolar whip spikes)
  - Sputtering high-voltage plasma arcs (discrete chaotic Tesla-coil snaps)
  - Forked chain-lightning crackle volleys darting across the stereo field
  - Multi-front rolling thunderclaps (noise-excited air punch + storm rumble)
  - Struck dark cathedral bronze/iron bells (beating inharmonic cast-bell modes)
  - Ominous liturgical choir/organ formant swell (static dark cathedral vowels)
  - 8-line Householder FDN stone-vault cathedral reverb

Zero EDM synths, zero sine chimes, zero pitch-chirp lasers, zero resonant sweeps.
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
# Filters (static, zero resonant envelope-sweep artifacts)
# ---------------------------------------------------------------------------

def dc_block(samples: list[float], cutoff_hz: float = 24.0) -> list[float]:
    r = math.exp(-2.0 * math.pi * cutoff_hz / SAMPLE_RATE)
    out = [0.0] * len(samples)
    x_prev = 0.0
    y_prev = 0.0
    for i, x in enumerate(samples):
        y = x - x_prev + r * y_prev
        x_prev = x
        y_prev = y
        out[i] = y
    return out


def biquad_filter(samples: list[float], b0: float, b1: float, b2: float, a0: float, a1: float, a2: float) -> list[float]:
    ib0 = b0 / a0
    ib1 = b1 / a0
    ib2 = b2 / a0
    ia1 = a1 / a0
    ia2 = a2 / a0
    x1 = x2 = y1 = y2 = 0.0
    out = [0.0] * len(samples)
    for i, x0 in enumerate(samples):
        y0 = ib0 * x0 + ib1 * x1 + ib2 * x2 - ia1 * y1 - ia2 * y2
        x2, x1 = x1, x0
        y2, y1 = y1, y0
        out[i] = y0
    return out


def lowpass(samples: list[float], cutoff_hz: float, q: float = 0.707) -> list[float]:
    w0 = 2.0 * math.pi * max(25.0, min(cutoff_hz, SAMPLE_RATE * 0.46)) / SAMPLE_RATE
    c = math.cos(w0)
    alpha = math.sin(w0) / (2.0 * max(q, 0.1))
    return biquad_filter(samples, (1.0 - c) * 0.5, 1.0 - c, (1.0 - c) * 0.5, 1.0 + alpha, -2.0 * c, 1.0 - alpha)


def highpass(samples: list[float], cutoff_hz: float, q: float = 0.707) -> list[float]:
    w0 = 2.0 * math.pi * max(18.0, min(cutoff_hz, SAMPLE_RATE * 0.46)) / SAMPLE_RATE
    c = math.cos(w0)
    alpha = math.sin(w0) / (2.0 * max(q, 0.1))
    return biquad_filter(samples, (1.0 + c) * 0.5, -(1.0 + c), (1.0 + c) * 0.5, 1.0 + alpha, -2.0 * c, 1.0 - alpha)


def bandpass(samples: list[float], center_hz: float, q: float = 1.4) -> list[float]:
    w0 = 2.0 * math.pi * max(30.0, min(center_hz, SAMPLE_RATE * 0.46)) / SAMPLE_RATE
    c = math.cos(w0)
    alpha = math.sin(w0) / (2.0 * max(q, 0.1))
    return biquad_filter(samples, alpha, 0.0, -alpha, 1.0 + alpha, -2.0 * c, 1.0 - alpha)


def peaking(samples: list[float], center_hz: float, gain_db: float, q: float = 1.0) -> list[float]:
    a = 10.0 ** (gain_db / 40.0)
    w0 = 2.0 * math.pi * max(30.0, min(center_hz, SAMPLE_RATE * 0.46)) / SAMPLE_RATE
    c = math.cos(w0)
    alpha = math.sin(w0) / (2.0 * max(q, 0.1))
    return biquad_filter(
        samples,
        1.0 + alpha * a, -2.0 * c, 1.0 - alpha * a,
        1.0 + alpha / a, -2.0 * c, 1.0 - alpha / a,
    )


def mix_into(dst: list[float], src: list[float], start_i: int, gain: float = 1.0) -> None:
    if start_i >= len(dst) or gain == 0.0:
        return
    n = min(len(src), len(dst) - start_i)
    for i in range(n):
        dst[start_i + i] += src[i] * gain


def _soft_norm(samples: list[float], target_peak: float = 0.92) -> list[float]:
    m = max((abs(v) for v in samples), default=0.0)
    if m < 1e-6:
        return samples
    s = target_peak / m
    return [v * s for v in samples]


# ---------------------------------------------------------------------------
# Cathedral stone-vault reverb (allpass diffusers + 8-line Householder FDN)
# ---------------------------------------------------------------------------

def allpass_chain(samples: list[float], delays_ms: list[float], g: float = 0.60) -> list[float]:
    cur = samples
    for ms in delays_ms:
        d = max(8, int(SAMPLE_RATE * ms / 1000.0))
        buf = [0.0] * d
        idx = 0
        nxt = [0.0] * len(cur)
        for i, x in enumerate(cur):
            b = buf[idx]
            y = -g * x + b
            buf[idx] = x + g * y
            idx += 1
            if idx >= d:
                idx = 0
            nxt[i] = y
        cur = nxt
    return cur


def cathedral_reverb(
    left: list[float],
    right: list[float],
    wet: float = 0.34,
    rt60_s: float = 1.25,
    damp_coeff: float = 0.32,
    predelay_ms: float = 13.0,
) -> tuple[list[float], list[float]]:
    n = len(left)
    send_l = highpass(left, 180.0)
    send_r = highpass(right, 180.0)
    diff_l = allpass_chain(send_l, [5.1, 9.3, 13.7], g=0.58)
    diff_r = allpass_chain(send_r, [6.2, 10.7, 15.3], g=0.58)

    pd = int(SAMPLE_RATE * predelay_ms / 1000.0)
    delays_ms = [31.1, 37.9, 44.3, 53.7, 61.3, 68.1, 75.7, 85.3]
    k = len(delays_ms)
    lens = [int(SAMPLE_RATE * ms / 1000.0) for ms in delays_ms]
    gains = [10.0 ** (-3.0 * (d / SAMPLE_RATE) / max(rt60_s, 0.25)) for d in lens]
    bufs = [[0.0] * d for d in lens]
    idxs = [0] * k
    lps = [0.0] * k

    out_l = [0.0] * n
    out_r = [0.0] * n
    inv_2_over_k = 2.0 / k
    inv_norm = 1.0 / math.sqrt(k)

    for i in range(n):
        src_i = i - pd
        il = diff_l[src_i] if src_i >= 0 else 0.0
        ir = diff_r[src_i] if src_i >= 0 else 0.0
        mid = (il + ir) * 0.5
        side = (il - ir) * 0.5

        vals = [0.0] * k
        vsum = 0.0
        for j in range(k):
            raw = bufs[j][idxs[j]]
            lp = lps[j] * damp_coeff + raw * (1.0 - damp_coeff)
            lps[j] = lp
            v = lp * gains[j]
            vals[j] = v
            vsum += v

        hs = vsum * inv_2_over_k
        rl = 0.0
        rr = 0.0
        for j in range(k):
            mixed = vals[j] - hs
            inp = mid + (side if (j & 1) == 0 else -side)
            bufs[j][idxs[j]] = mixed + inp * inv_norm
            idx = idxs[j] + 1
            if idx >= lens[j]:
                idx = 0
            idxs[j] = idx
            if (j & 1) == 0:
                rl += vals[j]
            else:
                rr += vals[j]

        out_l[i] = left[i] + rl * wet * 0.52
        out_r[i] = right[i] + rr * wet * 0.52

    return out_l, out_r


# ---------------------------------------------------------------------------
# Layer 1: Supersonic air-split lightning crack (razor-sharp 0-20 ms snap)
# ---------------------------------------------------------------------------

def add_air_snap(
    left: list[float],
    right: list[float],
    start_s: float,
    amp: float,
    brightness: float = 1.0,
    seed: int = 1,
    pan: float = 0.0,
) -> None:
    rng = random.Random(seed)
    start_i = int(start_s * SAMPLE_RATE)
    n = min(int(0.045 * SAMPLE_RATE), len(left) - start_i)
    if n <= 0:
        return

    raw_l = [0.0] * n
    raw_r = [0.0] * n

    # Tight whip spikes of supersonic breakdown (clean, NOT static mush)
    spike_t = 0
    while spike_t < int(0.011 * SAMPLE_RATE) and spike_t < n:
        pol = 1.0 if rng.random() < 0.5 else -1.0
        mag = rng.uniform(0.75, 1.30) * math.exp(-spike_t / (0.004 * SAMPLE_RATE))
        width = rng.randint(1, 4)
        for j in range(width):
            if spike_t + j < n:
                decay = math.exp(-j / max(width * 0.55, 0.7))
                raw_l[spike_t + j] += pol * mag * decay
                rj = spike_t + j + rng.randint(0, 7)
                if rj < n:
                    raw_r[rj] += pol * mag * decay * rng.uniform(0.78, 1.12)
        spike_t += rng.randint(16, 150)

    # Brief sharp high-voltage crack tear
    for i in range(n):
        t = i / SAMPLE_RATE
        env_hi = math.exp(-t / 0.0042)
        env_mid = math.exp(-t / 0.011)
        raw_l[i] += rng.uniform(-1.0, 1.0) * (0.65 * env_hi + 0.25 * env_mid)
        raw_r[i] += rng.uniform(-1.0, 1.0) * (0.65 * env_hi + 0.25 * env_mid)

    hp_hz = 680.0 * brightness
    fl = _soft_norm(peaking(highpass(raw_l, hp_hz), 3400.0 * brightness, 4.5, q=1.0), 0.92)
    fr = _soft_norm(peaking(highpass(raw_r, hp_hz), 3600.0 * brightness, 4.5, q=1.0), 0.92)

    gl = amp * (1.0 - max(0.0, pan) * 0.65)
    gr = amp * (1.0 - max(0.0, -pan) * 0.65)
    mix_into(left, fl, start_i, gl)
    mix_into(right, fr, start_i, gr)


# ---------------------------------------------------------------------------
# Layer 2: Discrete sputtering Tesla-coil / Diablo 2 plasma arc
# ---------------------------------------------------------------------------

def _make_plasma_channel(
    n: int,
    base_hz: float,
    ferocity: float,
    dur_s: float,
    brightness: float,
    seed: int,
) -> list[float]:
    rng = random.Random(seed)
    out = [0.0] * n
    phase = rng.random()
    jitter_val = 0.0
    jitter_hold = 0
    sputter = 1.0
    sputter_hold = 0
    dropout_left = 0

    for i in range(n):
        t = i / SAMPLE_RATE
        u = i / max(n - 1, 1)

        # Erratic stepped frequency jitter (live electric arc hunting through air)
        if jitter_hold <= 0:
            jitter_val = rng.uniform(-1.0, 1.0)
            jitter_hold = rng.randint(14, 72)
        jitter_hold -= 1

        # Distinct sputtering bursts & micro-gaps so electricity CRACKLES instead of buzzing flat
        if sputter_hold <= 0:
            if rng.random() < 0.34 * ferocity:
                dropout_left = rng.randint(25, 190)
                sputter = rng.uniform(0.03, 0.16)
            else:
                sputter = rng.uniform(0.60, 1.25)
            sputter_hold = rng.randint(85, 480)
        sputter_hold -= 1

        if dropout_left > 0:
            dropout_left -= 1
            gate = 0.05 + (0.65 if dropout_left == 0 else 0.0)
        else:
            gate = sputter

        inst_hz = max(36.0, base_hz * (1.0 + jitter_val * (0.22 + 0.24 * ferocity)))
        phase += inst_hz / SAMPLE_RATE
        if phase >= 1.0:
            phase -= 1.0

        # Tight narrow Tesla pulse spike + harmonic saw tooth = sharp electric snap-train!
        # Low duty cycle lets individual high-voltage arcs clearly pierce the mix.
        pulse = 1.0 if phase < (0.085 + 0.035 * jitter_val) else (-0.14 if phase < 0.24 else -0.02)
        saw = (2.0 * phase - 1.0) * 0.32
        # Tight corona fizz only right around the pulse edge (authentic AC breakdown!)
        corona = rng.uniform(-1.0, 1.0) * (0.28 + 0.20 * ferocity) * (1.0 if phase < 0.12 else 0.10)
        sig = (pulse + saw + corona) * gate

        # Clean asymmetric plasma saturation
        sig = math.tanh((sig + 0.18 * sig * sig) * (1.35 + 0.55 * ferocity))

        atk = 1.0 - math.exp(-t / 0.0016)
        decay = math.exp(-u * (1.85 / max(0.50, dur_s * 1.45)))
        tail = smoothstep(1.0, 0.80, u)
        out[i] = sig * atk * decay * tail

    out = dc_block(out)
    out = highpass(out, 195.0 * brightness)
    out = peaking(out, 2750.0 * brightness, 4.5, q=0.95)
    out = lowpass(out, min(13500.0, 11400.0 * brightness))
    # Gently tame single-sample needle spikes so the ferocious electric buzz density shines through
    out = [math.tanh(v * 2.1) for v in out]
    return _soft_norm(out, 0.92)


def add_plasma_arc(
    left: list[float],
    right: list[float],
    start_s: float,
    dur_s: float,
    base_hz: float,
    amp: float,
    ferocity: float = 0.85,
    brightness: float = 1.0,
    seed: int = 10,
) -> None:
    start_i = int(start_s * SAMPLE_RATE)
    n = min(int(dur_s * SAMPLE_RATE), len(left) - start_i)
    if n <= 0:
        return
    cl = _make_plasma_channel(n, base_hz, ferocity, dur_s, brightness, seed)
    cr = _make_plasma_channel(n, base_hz * 1.023, ferocity, dur_s, brightness, seed + 97)
    mix_into(left, cl, start_i, amp)
    mix_into(right, cr, start_i, amp)


# ---------------------------------------------------------------------------
# Layer 3: Forked chain-lightning crackle volleys (wide stereo jagged sparks)
# ---------------------------------------------------------------------------

def add_forked_crackle(
    left: list[float],
    right: list[float],
    start_s: float,
    dur_s: float,
    amp: float,
    volley_rate: float,
    brightness: float = 1.0,
    seed: int = 200,
    decay_exp: float = 1.85,
) -> None:
    rng = random.Random(seed)
    start_i = int(start_s * SAMPLE_RATE)
    n = min(int(dur_s * SAMPLE_RATE), len(left) - start_i)
    if n <= 0:
        return
    raw_l = [0.0] * n
    raw_r = [0.0] * n

    pos = int(0.002 * SAMPLE_RATE)
    while pos < n:
        pan = rng.random()
        volley_count = rng.randint(2, 6)
        volley_amp = rng.uniform(0.55, 1.15)
        for _ in range(volley_count):
            if pos >= n:
                break
            shard_len = rng.randint(12, 80)
            pol = 1.0 if rng.random() < 0.5 else -1.0
            for j in range(min(shard_len, n - pos)):
                if rng.random() < 0.30:
                    pol = -pol
                env = math.exp(-j / max(shard_len * 0.25, 2.0))
                val = (pol * 0.72 + rng.uniform(-1.0, 1.0) * 0.55) * env * volley_amp
                raw_l[pos + j] += val * (1.0 - pan * 0.90)
                raw_r[pos + j] += val * (0.10 + pan * 0.90)
            pos += rng.randint(22, 180)
        gap = max(210, int(rng.expovariate(max(volley_rate, 1.0)) * SAMPLE_RATE))
        pos += gap

    hp_hz = min(4800.0, 2100.0 * brightness)
    fl = peaking(highpass(raw_l, hp_hz), min(12000.0, 5400.0 * brightness), 4.5, q=0.95)
    fr = peaking(highpass(raw_r, hp_hz), min(12000.0, 5600.0 * brightness), 4.5, q=0.95)
    # Saturate only razor-tall micro-spikes so forked lightning crackles clearly above thunder & bell
    fl = [math.tanh(v * 2.6) for v in fl]
    fr = [math.tanh(v * 2.6) for v in fr]
    peak_c = max(max((abs(v) for v in fl), default=0.0), max((abs(v) for v in fr), default=0.0), 1e-6)
    sc = 0.92 / peak_c

    for i in range(n):
        u = i / max(n - 1, 1)
        env = math.exp(-u * decay_exp) * smoothstep(1.0, 0.85, u)
        left[start_i + i] += fl[i] * sc * env * amp
        right[start_i + i] += fr[i] * sc * env * amp


# ---------------------------------------------------------------------------
# Layer 4: Tight rolling thunderclap (sternum weight WITHOUT burying bell/arcs)
# ---------------------------------------------------------------------------

def _brown_noise(n: int, rng: random.Random) -> list[float]:
    out = [0.0] * n
    acc = 0.0
    for i in range(n):
        acc = acc * 0.992 + rng.uniform(-1.0, 1.0) * 0.14
        if acc > 1.0:
            acc = 1.0
        elif acc < -1.0:
            acc = -1.0
        out[i] = acc
    return out


def add_thunder_roll(
    left: list[float],
    right: list[float],
    start_s: float,
    dur_s: float,
    amp: float,
    weight: float = 1.0,
    seed: int = 300,
    num_fronts: int = 4,
) -> None:
    rng = random.Random(seed)
    start_i = int(start_s * SAMPLE_RATE)
    n = min(int(dur_s * SAMPLE_RATE), len(left) - start_i)
    if n <= 0:
        return

    nl = _brown_noise(n, rng)
    nr = _brown_noise(n, rng)
    deep_l = highpass(lowpass(nl, 155.0 * weight, q=0.75), 34.0)
    deep_r = highpass(lowpass(nr, 165.0 * weight, q=0.75), 34.0)

    fronts = [(0.0, 1.0, 0.095, 0.5)]
    for f in range(1, num_fronts):
        ft = 0.06 + f * (dur_s * 0.16) + rng.uniform(-0.02, 0.03)
        fg = rng.uniform(0.40, 0.78) * math.exp(-ft * 1.55)
        fw = rng.uniform(0.08, 0.18)
        fp = rng.uniform(0.15, 0.85)
        fronts.append((ft, fg, fw, fp))

    # Tight air-cannon sternum punch (36-125 Hz blast, NOT an 808 sine!)
    thump_n = min(n, int(0.20 * SAMPLE_RATE))
    thump_raw = [rng.uniform(-1.0, 1.0) * math.exp(-(i / SAMPLE_RATE) / 0.036) for i in range(thump_n)]
    thump = highpass(lowpass(thump_raw, 125.0 * weight, q=1.1), 36.0)

    out_l = [0.0] * n
    out_r = [0.0] * n
    for i in range(n):
        t = i / SAMPLE_RATE
        u = i / max(n - 1, 1)
        el = 0.0
        er = 0.0
        for ft, fg, fw, fp in fronts:
            dt = t - ft
            if dt >= 0.0:
                burst = (1.0 - math.exp(-dt / 0.008)) * math.exp(-dt / fw)
                el += fg * burst * (1.15 - fp * 0.45)
                er += fg * burst * (0.70 + fp * 0.45)
        tail = smoothstep(1.0, 0.72, u)
        out_l[i] = deep_l[i] * el * 2.2 * tail
        out_r[i] = deep_r[i] * er * 2.2 * tail

    mix_into(out_l, thump, 0, 2.5)
    mix_into(out_r, thump, 0, 2.5)
    peak_t = max(max((abs(v) for v in out_l), default=0.0), max((abs(v) for v in out_r), default=0.0), 1e-6)
    sc = 0.92 / peak_t
    out_l = [math.tanh(v * sc * 1.25) for v in out_l]
    out_r = [math.tanh(v * sc * 1.25) for v in out_r]
    mix_into(left, out_l, start_i, amp)
    mix_into(right, out_r, start_i, amp)


# ---------------------------------------------------------------------------
# Layer 5: Prominent dark cathedral cast-bronze / iron bell (sacred judgment!)
# ---------------------------------------------------------------------------

def add_sanctum_bell(
    left: list[float],
    right: list[float],
    start_s: float,
    dur_s: float,
    root_hz: float,
    amp: float,
    darkness: float = 1.0,
    silver_sheen: float = 0.0,
    seed: int = 400,
) -> None:
    rng = random.Random(seed)
    start_i = int(start_s * SAMPLE_RATE)
    n = min(int(dur_s * SAMPLE_RATE), len(left) - start_i)
    if n <= 0:
        return

    # Authentic cast-bronze minor-third/fifth church bell partials (beating pairs!)
    modes = [
        (0.500, 0.36, dur_s * 0.85, 0.55),
        (1.000, 0.92, dur_s * 0.72, 0.90),
        (1.189, 0.62, dur_s * 0.56, 1.35),   # solemn sacred minor-third tierce
        (1.498, 0.50, dur_s * 0.46, 1.15),   # dark fifth quint
        (2.000, 0.58, dur_s * 0.38, 1.85),   # nominal octave
        (2.756, 0.34 / darkness, dur_s * 0.22, 2.50),  # iron anvil clang
        (3.310, (0.24 + 0.18 * silver_sheen) / darkness, dur_s * 0.16, 3.20),
        (4.070, (0.18 + 0.22 * silver_sheen) / darkness, dur_s * 0.12, 4.10),
    ]

    two_pi = 2.0 * math.pi
    bell_l = [0.0] * n
    bell_r = [0.0] * n
    for ratio, ma, md, beat in modes:
        fa = root_hz * ratio
        fb = fa + beat
        pa = rng.uniform(0.0, two_pi)
        pb = rng.uniform(0.0, two_pi)
        da = two_pi * fa / SAMPLE_RATE
        db = two_pi * fb / SAMPLE_RATE
        for i in range(n):
            t = i / SAMPLE_RATE
            env = (1.0 - math.exp(-t / 0.0020)) * math.exp(-t / max(md, 0.02))
            va = math.sin(pa)
            vb = math.sin(pb)
            bell_l[i] += (va * 0.70 + vb * 0.30) * env * ma
            bell_r[i] += (va * 0.30 + vb * 0.70) * env * ma
            pa += da
            pb += db

    # Crisp iron-clapper impact transient
    clapper_n = min(n, int(0.020 * SAMPLE_RATE))
    clap = [rng.uniform(-1.0, 1.0) * math.exp(-(i / SAMPLE_RATE) / 0.004) for i in range(clapper_n)]
    clap_f = bandpass(clap, min(7200.0, root_hz * (12.0 + 4.0 * silver_sheen)), q=2.0)
    mix_into(bell_l, clap_f, 0, 1.15)
    mix_into(bell_r, clap_f, 0, 1.05)

    peak_b = max(max((abs(v) for v in bell_l), default=0.0), max((abs(v) for v in bell_r), default=0.0), 1e-6)
    sc = 0.92 / peak_b
    for i in range(n):
        tail = smoothstep(1.0, 0.80, i / max(n - 1, 1))
        left[start_i + i] += bell_l[i] * sc * tail * amp
        right[start_i + i] += bell_r[i] * sc * tail * amp


# ---------------------------------------------------------------------------
# Layer 6: Ominous audible cathedral choir / pipe-organ wrath swell
# ---------------------------------------------------------------------------

def add_wrath_choir(
    left: list[float],
    right: list[float],
    start_s: float,
    dur_s: float,
    freqs: list[float],
    amp: float,
    vowel: str = "oh",
    seed: int = 500,
) -> None:
    rng = random.Random(seed)
    start_i = int(start_s * SAMPLE_RATE)
    n = min(int(dur_s * SAMPLE_RATE), len(left) - start_i)
    if n <= 0:
        return

    if vowel == "ah":
        formants = [(560.0, 2.8, 0.85), (1120.0, 3.2, 0.62), (2480.0, 4.0, 0.28)]
    elif vowel == "oo":
        formants = [(320.0, 3.0, 0.90), (700.0, 3.4, 0.48), (2250.0, 4.2, 0.16)]
    else:  # "oh"
        formants = [(400.0, 2.9, 0.90), (790.0, 3.2, 0.56), (2360.0, 4.0, 0.24)]

    voices_l = []
    voices_r = []
    for f in freqs:
        for det_c, pan in [(-11.0, 0.12), (-3.0, 0.36), (3.5, 0.64), (11.5, 0.88)]:
            voices_l.append((f * (2.0 ** (det_c / 1200.0)), rng.random(), 1.0 - pan))
            voices_r.append((f * (2.0 ** ((-det_c * 0.92) / 1200.0)), rng.random(), pan))

    raw_l = [0.0] * n
    raw_r = [0.0] * n
    norm = 1.0 / math.sqrt(max(len(voices_l), 1))
    for i in range(n):
        sl = 0.0
        sr = 0.0
        for idx, (freq, ph, pan_g) in enumerate(voices_l):
            ph = (ph + freq / SAMPLE_RATE) % 1.0
            voices_l[idx] = (freq, ph, pan_g)
            sl += (2.0 * ph - 1.0) * pan_g
        for idx, (freq, ph, pan_g) in enumerate(voices_r):
            ph = (ph + freq / SAMPLE_RATE) % 1.0
            voices_r[idx] = (freq, ph, pan_g)
            sr += (2.0 * ph - 1.0) * pan_g
        air = rng.uniform(-1.0, 1.0) * 0.14
        raw_l[i] = (sl * norm) + air
        raw_r[i] = (sr * norm) + air

    out_l = [0.0] * n
    out_r = [0.0] * n
    for fhz, fq, fg in formants:
        bl = bandpass(raw_l, fhz, q=fq)
        br = bandpass(raw_r, fhz, q=fq)
        for i in range(n):
            out_l[i] += bl[i] * fg
            out_r[i] += br[i] * fg

    # Normalize choir bus cleanly so formant attenuation never buries it!
    peak_w = max(max((abs(v) for v in out_l), default=0.0), max((abs(v) for v in out_r), default=0.0), 1e-6)
    sc = 0.92 / peak_w
    for i in range(n):
        t = i / SAMPLE_RATE
        u = i / max(n - 1, 1)
        env = (1.0 - math.exp(-t / 0.042)) * math.exp(-u * 1.45) * smoothstep(1.0, 0.72, u)
        left[start_i + i] += out_l[i] * sc * env * amp
        right[start_i + i] += out_r[i] * sc * env * amp


# ---------------------------------------------------------------------------
# Transparent active-RMS mastering (violent crack + sacred resonance)
# ---------------------------------------------------------------------------

def master_diablo(
    left: list[float],
    right: list[float],
    target_rms: float = 0.21,
    peak: float = 0.93,
    limit_thresh: float = 0.74,
) -> tuple[list[float], list[float]]:
    l = dc_block(left)
    r = dc_block(right)
    n = min(len(l), len(r))
    if n == 0:
        return l, r

    raw_peak = max(max(abs(s) for s in l), max(abs(s) for s in r))
    if raw_peak < 1e-6:
        return l, r
    gate = raw_peak * 0.025
    sq_sum = 0.0
    count = 0
    for i in range(n):
        if abs(l[i]) >= gate or abs(r[i]) >= gate:
            sq_sum += l[i] * l[i] + r[i] * r[i]
            count += 2
    active_rms = math.sqrt(sq_sum / max(count, 1))
    gain = target_rms / max(active_rms, 1e-5)
    if raw_peak * gain > 2.0:
        gain = 2.0 / raw_peak

    def shape(x: float) -> float:
        y = x * gain
        ay = abs(y)
        if ay <= limit_thresh:
            return y
        sign = 1.0 if y >= 0.0 else -1.0
        excess = ay - limit_thresh
        head = peak - limit_thresh
        return sign * (limit_thresh + head * math.tanh(excess / max(head, 1e-4)))

    ol = [shape(s) for s in l]
    or_ = [shape(s) for s in r]
    m = max(max(abs(s) for s in ol), max(abs(s) for s in or_))
    if m > peak:
        s = peak / m
        ol = [v * s for v in ol]
        or_ = [v * s for v in or_]

    fade_n = min(n, int(0.020 * SAMPLE_RATE))
    for i in range(fade_n):
        f = i / max(fade_n, 1)
        idx = n - 1 - i
        ol[idx] *= f
        or_[idx] *= f
    return ol, or_


# ---------------------------------------------------------------------------
# Cue builders: D-minor Wrath (Command) vs A-minor Smite (Righteousness)
# ---------------------------------------------------------------------------

def make_stack_sound(tier: int, profile: str) -> tuple[list[float], list[float]]:
    is_rgt = (profile == "righteousness")
    seed_base = 7100 if is_rgt else 4100

    if is_rgt:
        # Celestial Smite / Piercing High-Voltage Arc (A minor / silver steel)
        buzz_hz = 104.0
        bell_hz = 220.00      # A3
        choir_freqs = [164.81, 220.00, 261.63, 329.63]  # E3-A3-C4-E4 piercing sacred Am
        bright = 1.24
        thunder_w = 1.08
        bell_dark = 0.80
        sheen = 1.0
    else:
        # Solar Wrath / Golden Judgment (D minor / heavy molten bronze thunder)
        buzz_hz = 68.0
        bell_hz = 146.83      # D3
        choir_freqs = [110.00, 146.83, 174.61, 220.00]  # A2-D3-F3-A3 dark wrathful Dm
        bright = 0.96
        thunder_w = 0.86
        bell_dark = 1.15
        sheen = 0.15

    if tier == 1:
        # Crisp lightning spark-lash + distinct sacred iron bell ping + tight stone snap
        dur = 0.74
        n = int(dur * SAMPLE_RATE)
        l, r = [0.0] * n, [0.0] * n
        add_air_snap(l, r, 0.000, 0.85, brightness=bright, seed=seed_base + 1, pan=-0.12 if not is_rgt else 0.12)
        add_plasma_arc(l, r, 0.002, 0.28, buzz_hz * 1.10, 0.64, ferocity=0.82, brightness=bright, seed=seed_base + 2)
        add_forked_crackle(l, r, 0.000, 0.42, 0.72, volley_rate=24.0, brightness=bright, seed=seed_base + 3, decay_exp=2.5)
        add_thunder_roll(l, r, 0.000, 0.36, 0.32, weight=thunder_w, seed=seed_base + 4, num_fronts=2)
        add_sanctum_bell(l, r, 0.004, 0.66, bell_hz * 2.0, 0.34, darkness=bell_dark, silver_sheen=sheen, seed=seed_base + 5)
        l, r = cathedral_reverb(l, r, wet=0.28, rt60_s=0.82, damp_coeff=0.35, predelay_ms=10.0)
        return master_diablo(l, r, target_rms=0.18, peak=0.89, limit_thresh=0.69)

    if tier == 2:
        # Twin high-voltage arc discharge + solemn bronze bell + low thunder + ominous choir swell
        dur = 1.02
        n = int(dur * SAMPLE_RATE)
        l, r = [0.0] * n, [0.0] * n
        add_air_snap(l, r, 0.000, 0.96, brightness=bright, seed=seed_base + 11, pan=-0.20)
        add_air_snap(l, r, 0.044, 0.64, brightness=bright * 1.15, seed=seed_base + 12, pan=0.26)
        add_plasma_arc(l, r, 0.000, 0.50, buzz_hz, 0.74, ferocity=0.95, brightness=bright, seed=seed_base + 13)
        add_forked_crackle(l, r, 0.000, 0.72, 0.88, volley_rate=30.0, brightness=bright, seed=seed_base + 14, decay_exp=2.0)
        add_thunder_roll(l, r, 0.004, 0.68, 0.44, weight=thunder_w, seed=seed_base + 15, num_fronts=3)
        add_sanctum_bell(l, r, 0.008, 0.92, bell_hz * (1.498 if is_rgt else 1.0), 0.42, darkness=bell_dark, silver_sheen=sheen, seed=seed_base + 16)
        add_wrath_choir(l, r, 0.018, 0.80, choir_freqs[:3], 0.40, vowel="oh", seed=seed_base + 17)
        l, r = cathedral_reverb(l, r, wet=0.33, rt60_s=1.08, damp_coeff=0.33, predelay_ms=12.0)
        return master_diablo(l, r, target_rms=0.20, peak=0.92, limit_thresh=0.73)

    if tier == 3:
        # FULL OVERCHARGE — Wrathful Heaven-Piercing Bolt!
        # Sky-split snaps -> sputtering Tesla arcs + forked sparks -> cathedral bell + choir + rolling storm
        dur = 1.46
        n = int(dur * SAMPLE_RATE)
        l, r = [0.0] * n, [0.0] * n
        add_air_snap(l, r, 0.000, 1.08, brightness=bright, seed=seed_base + 21, pan=-0.16)
        add_air_snap(l, r, 0.036, 0.78, brightness=bright * 1.18, seed=seed_base + 22, pan=0.34)
        add_air_snap(l, r, 0.140, 0.60, brightness=bright * 1.24, seed=seed_base + 23, pan=-0.40)
        add_plasma_arc(l, r, 0.000, 0.84, buzz_hz * 0.96, 0.76, ferocity=1.10, brightness=bright, seed=seed_base + 24)
        add_plasma_arc(l, r, 0.048, 0.62, buzz_hz * 1.92, 0.50, ferocity=0.98, brightness=bright * 1.2, seed=seed_base + 25)
        add_forked_crackle(l, r, 0.000, 1.12, 1.02, volley_rate=38.0, brightness=bright, seed=seed_base + 26, decay_exp=1.70)
        add_thunder_roll(l, r, 0.010, 1.08, 0.56, weight=thunder_w, seed=seed_base + 27, num_fronts=4)
        add_sanctum_bell(l, r, 0.016, 1.34, bell_hz, 0.46, darkness=bell_dark * 0.95, silver_sheen=sheen, seed=seed_base + 28)
        add_sanctum_bell(l, r, 0.026, 1.18, bell_hz * 2.0, 0.28, darkness=bell_dark * 0.85, silver_sheen=sheen, seed=seed_base + 29)
        add_wrath_choir(l, r, 0.020, 1.20, choir_freqs, 0.58, vowel="ah", seed=seed_base + 30)
        l, r = cathedral_reverb(l, r, wet=0.38, rt60_s=1.36, damp_coeff=0.31, predelay_ms=14.0)
        return master_diablo(l, r, target_rms=0.22, peak=0.93, limit_thresh=0.74)

    # UNLEASH (tier == 4): FIST OF THE HEAVENS!
    # Micro-choreographed: heaven splits (0ms) -> blazing forked descent -> bronze judgment + choir + storm!
    dur = 1.68
    n = int(dur * SAMPLE_RATE)
    l, r = [0.0] * n, [0.0] * n
    add_air_snap(l, r, 0.000, 1.18, brightness=bright * 1.08, seed=seed_base + 41, pan=0.0)
    add_air_snap(l, r, 0.024, 0.88, brightness=bright * 1.24, seed=seed_base + 42, pan=-0.46)
    add_air_snap(l, r, 0.056, 0.80, brightness=bright * 1.20, seed=seed_base + 43, pan=0.46)
    add_air_snap(l, r, 0.118, 0.64, brightness=bright * 1.28, seed=seed_base + 44, pan=-0.26)
    add_plasma_arc(l, r, 0.000, 0.94, buzz_hz * 0.88, 0.84, ferocity=1.22, brightness=bright * 1.05, seed=seed_base + 45)
    add_plasma_arc(l, r, 0.018, 0.72, buzz_hz * 1.98, 0.58, ferocity=1.12, brightness=bright * 1.22, seed=seed_base + 46)
    add_forked_crackle(l, r, 0.000, 1.32, 1.12, volley_rate=44.0, brightness=bright * 1.08, seed=seed_base + 47, decay_exp=1.55)
    add_thunder_roll(l, r, 0.014, 1.44, 0.66, weight=thunder_w * 0.92, seed=seed_base + 48, num_fronts=5)
    add_sanctum_bell(l, r, 0.018, 1.54, bell_hz, 0.50, darkness=bell_dark * 0.90, silver_sheen=sheen, seed=seed_base + 49)
    add_sanctum_bell(l, r, 0.028, 1.44, bell_hz * 1.498, 0.36, darkness=bell_dark * 0.85, silver_sheen=sheen, seed=seed_base + 50)
    add_wrath_choir(l, r, 0.018, 1.34, choir_freqs, 0.68, vowel="ah", seed=seed_base + 51)
    l, r = cathedral_reverb(l, r, wet=0.41, rt60_s=1.55, damp_coeff=0.30, predelay_ms=15.0)
    return master_diablo(l, r, target_rms=0.23, peak=0.94, limit_thresh=0.75)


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
    dur = n / SAMPLE_RATE
    return f"dur={dur:.2f}s peak={peak:.2f} rms={rms:.2f} crest={crest_db:.1f}dB zcr={zcr:.0f}Hz width={diff:.2f}"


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
