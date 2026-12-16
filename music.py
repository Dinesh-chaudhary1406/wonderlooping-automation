"""Generate an original, royalty-free background track with numpy.

Every video gets a slightly different track (key, tempo, chord progression are
picked from a seed), so there is no copyright claim risk and no attribution needed.
"""
import wave

import numpy as np

SR = 44100

# chord voicings (MIDI) + bass root, per progression
PROGRESSIONS = [
    [([57, 60, 64], 45), ([57, 60, 65], 41), ([55, 60, 64], 48), ([55, 59, 62], 43)],  # Am F C G
    [([55, 60, 64], 48), ([55, 59, 62], 43), ([57, 60, 64], 45), ([57, 60, 65], 41)],  # C G Am F
    [([57, 62, 65], 50), ([58, 62, 65], 46), ([57, 60, 65], 41), ([55, 60, 64], 48)],  # Dm Bb F C
    [([57, 60, 64], 45), ([55, 59, 62], 43), ([57, 60, 65], 41), ([55, 59, 64], 40)],  # Am G F E7sus
]


def _hz(m):
    return 440.0 * 2 ** ((m - 69) / 12)


def _add(buf, start, sig):
    s = int(start * SR)
    if s >= buf.shape[0]:
        return
    e = min(buf.shape[0], s + sig.shape[0])
    buf[s:e] += sig[: e - s]


def generate(path, duration, seed=0):
    rng = np.random.default_rng(seed)
    prog = PROGRESSIONS[seed % len(PROGRESSIONS)]
    shift = int(rng.integers(-2, 3))
    bpm = float(rng.integers(92, 106))
    beat = 60.0 / bpm
    bar = 4 * beat
    n = int(duration * SR) + SR
    L = np.zeros(n)
    R = np.zeros(n)

    def tone(freq, length, harmonics=((1, 1.0),), detune=0.0):
        t = np.arange(int(length * SR)) / SR
        sig = sum(a * np.sin(2 * np.pi * freq * h * t) for h, a in harmonics)
        if detune:
            sig = sig + 0.5 * np.sin(2 * np.pi * freq * (1 + detune) * t)
        return sig, t

    n_bars = int(np.ceil(duration / bar)) + 1
    for b in range(n_bars):
        chord, root = prog[b % len(prog)]
        t0 = b * bar
        intro = b < 2

        # pad: soft sustained chord with slow attack/release
        for m in chord:
            sig, t = tone(_hz(m + shift), bar + 0.6, ((1, 1.0), (2, 0.18)), detune=0.004)
            env = np.minimum(1, t / 0.35) * np.minimum(1, np.maximum(0, (bar + 0.6 - t) / 0.6))
            p = 0.055 * sig * env
            _add(L, t0, p)
            _add(R, t0, p)

        # arpeggio: 8th notes through chord tones an octave up
        for k in range(8):
            m = (chord + [chord[0] + 12])[k % 4] + 12 + shift
            sig, t = tone(_hz(m), 0.5, ((1, 1.0), (3, 0.12)))
            p = 0.045 * sig * np.exp(-t / 0.16)
            pan = 0.7 if k % 2 == 0 else 0.3
            _add(L, t0 + k * beat / 2, p * (1 - pan) * 2)
            _add(R, t0 + k * beat / 2, p * pan * 2)

        if intro:
            continue

        for q in range(4):
            tb = t0 + q * beat
            # bass on 1, 3 and the "and" of 4
            if q in (0, 2):
                sig, t = tone(_hz(root + shift), beat * 1.2, ((1, 1.0), (2, 0.35)))
                p = 0.20 * sig * np.exp(-t / 0.45) * np.minimum(1, t / 0.01)
                _add(L, tb, p)
                _add(R, tb, p)
            # kick on 1 and 3
            if q in (0, 2):
                t = np.arange(int(0.35 * SR)) / SR
                f = 45 + 75 * np.exp(-t / 0.04)
                p = 0.45 * np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t / 0.12)
                _add(L, tb, p)
                _add(R, tb, p)
            # clap on 2 and 4
            if q in (1, 3):
                t = np.arange(int(0.25 * SR)) / SR
                noise = np.diff(rng.standard_normal(t.shape[0] + 1))
                p = 0.06 * noise * np.exp(-t / 0.07)
                _add(L, tb, p)
                _add(R, tb, p)
            # hats on off-beats
            t = np.arange(int(0.08 * SR)) / SR
            noise = np.diff(np.diff(rng.standard_normal(t.shape[0] + 2)))
            p = 0.018 * noise * np.exp(-t / 0.018)
            _add(L, tb + beat / 2, p * 0.8)
            _add(R, tb + beat / 2, p * 1.2)

    total = int(duration * SR)
    mix = np.stack([L[:total], R[:total]], axis=1)
    t = np.arange(total) / SR
    fade = np.minimum(1, t / 1.0) * np.minimum(1, np.maximum(0, (duration - t) / 2.5))
    mix *= fade[:, None]
    mix = np.tanh(mix * 1.2)
    mix *= 0.85 / max(1e-9, np.abs(mix).max())

    pcm = (mix * 32767).astype(np.int16)
    with wave.open(path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    return path
