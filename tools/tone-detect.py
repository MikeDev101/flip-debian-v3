#!/usr/bin/env python3
"""Detect a test tone in a WAV recording (speaker -> mic loopback self-test).

usage: tone-detect.py REC.wav FREQ_HZ
Prints the strongest frequency and the tone-to-median ratio; exit 0 if FREQ is
clearly present (>= 20 dB above the median spectrum level), else 1.
"""
import sys
import wave

import numpy as np


def measure(path, freq):
    """(rate, rms, strongest Hz, FREQ over the median spectrum in dB) of the first channel of the WAV at PATH; raises
    ValueError for a recording that cannot be read or is too short."""
    try:
        with wave.open(path) as w:
            rate, ch, sw = w.getframerate(), w.getnchannels(), w.getsampwidth()
            data = np.frombuffer(w.readframes(w.getnframes()), dtype={2: np.int16, 4: np.int32}[sw])
    except (OSError, EOFError, wave.Error, KeyError) as e:
        raise ValueError(f"no usable audio recording: {e}")
    x = data.reshape(-1, ch)[:, 0].astype(np.float64)
    if len(x) < rate // 4:
        raise ValueError("recording too short")
    x = x[len(x) // 10:]                     # skip start-up transient
    x -= x.mean()                           # codec ADCs can have a DC offset
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    f = np.fft.rfftfreq(len(x), 1 / rate)
    band = (f > freq * 0.97) & (f < freq * 1.03)
    usable = np.flatnonzero((f > 100) & (f < rate / 2 - 100))
    peak_f = f[usable[np.argmax(spec[usable])]]
    tone = spec[band].max()
    floor = np.median(spec[(f > 100) & (f < rate / 2 - 100)])
    return rate, float(np.sqrt(np.mean(x ** 2))), float(peak_f), float(20 * np.log10(tone / max(floor, 1e-9)))


def main():
    path, freq = sys.argv[1], float(sys.argv[2])
    try:
        rate, rms, peak_f, ratio_db = measure(path, freq)
    except ValueError as e:
        print(e); return 1
    print(f"rate={rate} rms={rms:.0f} strongest={peak_f:.0f}Hz tone@{freq:.0f}Hz={ratio_db:.1f}dB over median")
    return 0 if ratio_db >= 20 and rms >= 10 else 1


if __name__ == "__main__":
    sys.exit(main())
