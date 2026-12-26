#!/usr/bin/env python3
"""Generate subtle background musical cadence undertones (OGG Vorbis)
to layer gracefully beneath built-in WoW spell sounds in ui/audio.lua.

Purpose:
  Blizzard's built-in FileDataIDs provide 100% of the lightning/holy/arcane
  impact grit. These quiet, warm stereo pad tones add a clear rising musical
  cadence across Stack 1 -> Stack 2 -> Stack 3 -> Unleash (major resolution)
  without fighting the game SFX.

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
    w = TWO_PI * max(30.0, min(hz, SAMPLE_RATE * 0.45)) / SAMPLE_RATE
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
    w = TWO_PI * max(20.0, min(hz, SAMPLE_RATE * 0.45)) / SAMPLE_RATE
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


def soft_reverb(left: list[float], right: list[float], wet: float = 0.42, rt60: float = 1.1) -> tuple[list[float], list[float]]:
    n = len(left)
    delays_ms = [31.7, 41.3, 53.1, 67.7, 79.3, 91.9]
    k = len(delays_ms)
    lens = [int(SAMPLE_RATE * ms / 1000.0) for ms in delays_ms]
    gains = [10.0 ** (-3.0 * (d / SAMPLE_RATE) / rt60) for d in lens]
    bufs = [[0.0] * d for d in lens]
    idxs = [0] * k
    lps = [0.0] * k
    ol = [0.0] * n
    orr = [0.0] * n
    hk = 2.0 / k
    inorm = 1.0 / math.sqrt(k)
    for i in range(n):
        mid = (left[i] + right[i]) * 0.5
        side = (left[i] - right[i]) * 0.5
        vals = [0.0] * k
        tot = 0.0
        for j in range(k):
            lp = lps[j] * 0.38 + bufs[j][idxs[j]] * 0.62
            lps[j] = lp
            vals[j] = lp * gains[j]
            tot += vals[j]
        hs = tot * hk
        yl = yr = 0.0
        for j in range(k):
            bufs[j][idxs[j]] = (vals[j] - hs) + (mid + (side if (j & 1) == 0 else -side)) * inorm
            idxs[j] = (idxs[j] + 1) % lens[j]
            if (j & 1) == 0:
                yl += vals[j]
            else:
                yr += vals[j]
        ol[i] = left[i] + yl * wet * 0.48
        orr[i] = right[i] + yr * wet * 0.48
    return ol, orr


def make_cadence_tone(tier: int, profile: str) -> tuple[list[float], list[float]]:
    """Warm, quiet, velvet stereo pad tone providing a musical 1->2->3->Unleash cadence."""
    is_rgt = (profile == "righteousness")
    rng = random.Random((8400 if is_rgt else 4400) + tier * 29)
    # Command = D (D3 146.83 Hz), Righteousness = E (E3 164.81 Hz)
    root = 164.81 if is_rgt else 146.83
    st = lambda s: root * (2.0 ** (s / 12.0))  # noqa: E731

    if tier == 1:
        dur = 0.62
        notes = [(st(0), 1.0)]                                              # root
        atk, rel, lp_hz, target_rms, target_pk = 0.025, 0.22, 1400.0, 0.065, 0.30
    elif tier == 2:
        dur = 0.80
        notes = [(st(0), 0.75), (st(7), 1.0)]                               # root + fifth (rising tension)
        atk, rel, lp_hz, target_rms, target_pk = 0.028, 0.28, 1750.0, 0.075, 0.34
    elif tier == 3:
        dur = 1.15
        notes = [(st(0), 0.65), (st(7), 0.85), (st(12), 1.0), (st(15), 0.50)]  # full minor overcharge
        atk, rel, lp_hz, target_rms, target_pk = 0.032, 0.40, 2100.0, 0.085, 0.38
    else:
        dur = 1.45
        notes = [(st(-12), 0.60), (st(0), 0.85), (st(7), 0.90), (st(12), 0.85), (st(16), 0.72)]  # major Picardy release
        atk, rel, lp_hz, target_rms, target_pk = 0.024, 0.52, 2400.0, 0.092, 0.42

    n = int(dur * SAMPLE_RATE)
    out_l = [0.0] * n
    out_r = [0.0] * n
    detunes = [-10.0, -3.5, 3.5, 10.0]

    for f0, ng in notes:
        for vi, cents in enumerate(detunes):
            f = f0 * (2.0 ** (cents / 1200.0))
            pan = 0.18 + 0.64 * (vi / (len(detunes) - 1))
            gl = math.cos(pan * math.pi * 0.5) * ng
            gr = math.sin(pan * math.pi * 0.5) * ng
            ph = rng.uniform(0.0, TWO_PI)
            dph = TWO_PI * f / SAMPLE_RATE
            for i in range(n):
                t = i / SAMPLE_RATE
                u = i / max(n - 1, 1)
                env = smoothstep(0.0, atk, t) * math.exp(-max(0.0, t - atk) / rel) * smoothstep(1.0, 0.82, u)
                # Warm organ/pad blend (fundamental + gentle 2nd & 3rd harmonics, zero harsh buzz)
                s = (math.sin(ph) + 0.32 * math.sin(2.0 * ph) + 0.11 * math.sin(3.0 * ph)) * env
                out_l[i] += s * gl
                out_r[i] += s * gr
                ph += dph

    out_l = highpass(lowpass(out_l, lp_hz), 65.0)
    out_r = highpass(lowpass(out_r, lp_hz), 65.0)
    out_l, out_r = soft_reverb(out_l, out_r, wet=0.45, rt60=0.95 + 0.15 * tier)

    # Master intentionally quiet so it sits smoothly beneath Blizzard's full-volume game SFX
    rms = math.sqrt((sum(v * v for v in out_l) + sum(v * v for v in out_r)) / (2.0 * n))
    pk = max(max(abs(v) for v in out_l), max(abs(v) for v in out_r), 1e-6)
    g = min(target_rms / max(rms, 1e-6), target_pk / pk)
    out_l = [v * g for v in out_l]
    out_r = [v * g for v in out_r]
    fade = min(n, int(0.025 * SAMPLE_RATE))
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
            left, right = make_cadence_tone(tier, profile)
            write_ogg_stereo(os.path.join(sound_dir, f"{name}.ogg"), left, right)
            pk = max(max(abs(v) for v in left), max(abs(v) for v in right))
            rms = math.sqrt((sum(v * v for v in left) + sum(v * v for v in right)) / (2.0 * len(left)))
            print(f"wrote {name}.ogg (dur={len(left)/SAMPLE_RATE:.2f}s pk={pk:.2f} rms={rms:.3f})")


if __name__ == "__main__":
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    generate_all(os.path.join(root, "media", "sounds"))
