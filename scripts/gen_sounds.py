#!/usr/bin/env python3
"""Generate low, rumbley background cadence undertones (OGG Vorbis)
designed to sit underneath Blizzard's bright Missile Barrage proc (568341).

Missile Barrage owns the shimmering mids/highs; these tones stay strictly
dark and low (< 600 Hz) with warm sub-bass, dark distant thunder rumble,
and a clear rising pitch cadence across Stack 1 -> Stack 2 -> Stack 3 -> Unleash.

Pure stdlib Python + ffmpeg (Vorbis 160k stereo).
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


def lowpass(samples: list[float], hz: float, q: float = 0.707) -> list[float]:
    w = TWO_PI * max(25.0, min(hz, SAMPLE_RATE * 0.45)) / SAMPLE_RATE
    c = math.cos(w)
    a = math.sin(w) / (2.0 * q)
    a0 = 1.0 + a
    b0, b1, b2 = (1.0 - c) * 0.5 / a0, (1.0 - c) / a0, (1.0 - c) * 0.5 / a0
    a1, a2 = -2.0 * c / a0, (1.0 - a) / a0
    x1 = x2 = y1 = y2 = 0.0
    out = [0.0] * len(samples)
    for i, x0 in enumerate(samples):
        y0 = b0 * x0 + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
        x2, x1 = x1, x0
        y2, y1 = y1, y0
        out[i] = y0
    return out


def highpass(samples: list[float], hz: float, q: float = 0.707) -> list[float]:
    w = TWO_PI * max(18.0, min(hz, SAMPLE_RATE * 0.45)) / SAMPLE_RATE
    c = math.cos(w)
    a = math.sin(w) / (2.0 * q)
    a0 = 1.0 + a
    b0, b1, b2 = (1.0 + c) * 0.5 / a0, -(1.0 + c) / a0, (1.0 + c) * 0.5 / a0
    a1, a2 = -2.0 * c / a0, (1.0 - a) / a0
    x1 = x2 = y1 = y2 = 0.0
    out = [0.0] * len(samples)
    for i, x0 in enumerate(samples):
        y0 = b0 * x0 + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
        x2, x1 = x1, x0
        y2, y1 = y1, y0
        out[i] = y0
    return out


def _brown(n: int, rng: random.Random) -> list[float]:
    out = [0.0] * n
    acc = 0.0
    for i in range(n):
        acc = acc * 0.993 + rng.uniform(-1.0, 1.0) * 0.14
        out[i] = max(-1.0, min(1.0, acc))
    return out


def make_rumble_cadence(tier: int, profile: str) -> tuple[list[float], list[float]]:
    """Deep, dark, rumbley sub-bass + distant thunder tremor with rising cadence."""
    is_rgt = (profile == "righteousness")
    rng = random.Random((9400 if is_rgt else 5400) + tier * 31)
    rng_r = random.Random((9500 if is_rgt else 5500) + tier * 31)

    # Low register: Command = D2 (73.42 Hz), Righteousness = E2 (82.41 Hz)
    root = 82.41 if is_rgt else 73.42
    st = lambda s: root * (2.0 ** (s / 12.0))  # noqa: E731

    if tier == 1:
        dur = 0.60
        notes = [(st(-12), 0.70), (st(0), 1.00)]                               # D1 + D2 deep root rumble
        atk, rel, lp_hz, rumble_mix = 0.018, 0.22, 340.0, 0.55
        target_rms, target_pk = 0.095, 0.36
    elif tier == 2:
        dur = 0.78
        notes = [(st(-12), 0.65), (st(0), 0.85), (st(7), 0.95)]                # D1 + D2 + A2 rising fifth
        atk, rel, lp_hz, rumble_mix = 0.020, 0.30, 420.0, 0.62
        target_rms, target_pk = 0.112, 0.42
    elif tier == 3:
        dur = 1.10
        notes = [(st(-12), 0.70), (st(0), 0.85), (st(7), 0.90), (st(12), 0.95)]  # D1 + D2 + A2 + D3 overcharge
        atk, rel, lp_hz, rumble_mix = 0.022, 0.42, 520.0, 0.72
        target_rms, target_pk = 0.128, 0.48
    else:
        dur = 1.42
        notes = [(st(-12), 0.85), (st(0), 0.90), (st(7), 0.85), (st(12), 0.80), (st(16), 0.62)]  # low major release
        atk, rel, lp_hz, rumble_mix = 0.016, 0.56, 580.0, 0.85
        target_rms, target_pk = 0.145, 0.54

    n = int(dur * SAMPLE_RATE)
    tone_l = [0.0] * n
    tone_r = [0.0] * n
    detunes = [-11.0, -3.5, 3.5, 11.0]

    # 1) Dark low-octave rumbling drone/chord (stays cleanly under 580 Hz)
    for f0, ng in notes:
        for vi, cents in enumerate(detunes):
            f = f0 * (2.0 ** (cents / 1200.0))
            pan = 0.28 + 0.44 * (vi / (len(detunes) - 1))
            gl = math.cos(pan * math.pi * 0.5) * ng
            gr = math.sin(pan * math.pi * 0.5) * ng
            ph = rng.uniform(0.0, TWO_PI)
            dph = TWO_PI * f / SAMPLE_RATE
            for i in range(n):
                t = i / SAMPLE_RATE
                u = i / max(n - 1, 1)
                env = smoothstep(0.0, atk, t) * math.exp(-max(0.0, t - atk) / rel) * smoothstep(1.0, 0.78, u)
                # Warm dark sub + soft saw grit (low-passed heavily so it rumbles, never buzzes)
                s = (0.68 * math.sin(ph) + 0.24 * math.sin(2.0 * ph) + 0.08 * math.sin(3.0 * ph)) * env
                tone_l[i] += s * gl
                tone_r[i] += s * gr
                ph += dph

    tone_l = highpass(lowpass(tone_l, lp_hz), 28.0)
    tone_r = highpass(lowpass(tone_r, lp_hz), 28.0)

    # 2) Distant rolling low thunder tremor (32-160 Hz stereo brown-noise roll)
    bn_l = highpass(lowpass(_brown(n, rng), 155.0), 30.0)
    bn_r = highpass(lowpass(_brown(n, rng_r), 160.0), 30.0)
    rum_l = [0.0] * n
    rum_r = [0.0] * n
    for i in range(n):
        t = i / SAMPLE_RATE
        u = i / max(n - 1, 1)
        # Subtle rolling swell + secondary distant thunder wave
        env = smoothstep(0.0, 0.025, t) * (
            math.exp(-t / (rel * 0.85))
            + 0.42 * (1.0 if t > 0.14 else 0.0) * math.exp(-max(0.0, t - 0.14) / (rel * 1.15))
        ) * smoothstep(1.0, 0.72, u)
        rum_l[i] = bn_l[i] * env
        rum_r[i] = bn_r[i] * env

    # Normalize rumble relative to tone before summing
    t_rms = math.sqrt((sum(v * v for v in tone_l) + sum(v * v for v in tone_r)) / (2.0 * n)) or 1e-6
    r_rms = math.sqrt((sum(v * v for v in rum_l) + sum(v * v for v in rum_r)) / (2.0 * n)) or 1e-6
    r_scale = (t_rms * rumble_mix) / r_rms

    out_l = [math.tanh((tone_l[i] + rum_l[i] * r_scale) * 1.15) for i in range(n)]
    out_r = [math.tanh((tone_r[i] + rum_r[i] * r_scale) * 1.15) for i in range(n)]

    # Master cleanly to subtle low-end level beneath Missile Barrage
    rms = math.sqrt((sum(v * v for v in out_l) + sum(v * v for v in out_r)) / (2.0 * n))
    pk = max(max(abs(v) for v in out_l), max(abs(v) for v in out_r), 1e-6)
    g = min(target_rms / max(rms, 1e-6), target_pk / pk)
    out_l = [v * g for v in out_l]
    out_r = [v * g for v in out_r]
    fade = min(n, int(0.028 * SAMPLE_RATE))
    for i in range(fade):
        f = i / fade
        out_l[n - 1 - i] *= f
        out_r[n - 1 - i] *= f
    return out_l, out_r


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
             "-c:a", "vorbis", "-strict", "-2", "-b:a", "160k", path],
            check=True,
        )
    finally:
        if os.path.exists(wav_path):
            os.remove(wav_path)


def generate_all(sound_dir: str) -> None:
    os.makedirs(sound_dir, exist_ok=True)
    for entry in os.listdir(sound_dir):
        if entry.endswith(".ogg"):
            os.remove(os.path.join(sound_dir, entry))
    for profile in ("command", "righteousness"):
        for tier, cue in ((1, "stack_1"), (2, "stack_2"), (3, "stack_3"), (4, "unleash")):
            name = f"{cue}_{profile}"
            left, right = make_rumble_cadence(tier, profile)
            write_ogg_stereo(os.path.join(sound_dir, f"{name}.ogg"), left, right)
            pk = max(max(abs(v) for v in left), max(abs(v) for v in right))
            rms = math.sqrt((sum(v * v for v in left) + sum(v * v for v in right)) / (2.0 * len(left)))
            print(f"wrote {name}.ogg (dur={len(left)/SAMPLE_RATE:.2f}s pk={pk:.2f} rms={rms:.3f})")


if __name__ == "__main__":
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    generate_all(os.path.join(root, "media", "sounds"))
