#!/usr/bin/env python3
"""Is a tone of a known frequency present in a recording? Used to hear the phone's own speaker through its own
microphone. Standard library only (runs on the phone).

    tone_level.py RECORDING.wav FREQUENCY_HZ [--min-ratio 8] [--min-level 0.002]

Prints one line: level of the tone, level of everything else, their ratio, and PRESENT or ABSENT.
PRESENT needs both: the tone at least --min-ratio times stronger than the average of four neighbouring
frequencies, and its level (0..1 of full scale) at least --min-level. Exit 0 present, 1 absent, 2 unusable
recording (missing, not 16-bit PCM, shorter than a quarter second, or clipped all the way)."""
import argparse
import math
import struct
import sys
import wave


def goertzel(samples, rate, frequency):
    """Amplitude (0..1 of full scale) of one frequency in the samples."""
    coefficient = 2 * math.cos(2 * math.pi * frequency / rate)
    previous = before = 0.0
    for sample in samples:
        previous, before = sample + coefficient * previous - before, previous
    power = previous * previous + before * before - coefficient * previous * before
    return 2 * math.sqrt(max(power, 0.0)) / len(samples)


def measure(path, frequency):
    """(tone level, mean level of neighbouring frequencies) or None when the recording cannot be judged."""
    try:
        with wave.open(path, "rb") as recording:
            if recording.getsampwidth() != 2 or recording.getcomptype() != "NONE":
                return None
            rate, channels, count = recording.getframerate(), recording.getnchannels(), recording.getnframes()
            raw = recording.readframes(count)
    except (OSError, EOFError, wave.Error):
        return None
    values = struct.unpack("<%dh" % (len(raw) // 2), raw[:len(raw) // 2 * 2])
    samples = [value / 32768.0 for value in values[::channels]]              # first channel
    if len(samples) < rate // 4 or frequency * 2.5 >= rate:
        return None
    samples = samples[len(samples) // 5:]                                       # skip the start: amplifier switching on
    if sum(1 for sample in samples if abs(sample) > 0.98) > len(samples) // 2:
        return None                                                             # clipped throughout: no judgement possible
    tone = goertzel(samples, rate, frequency)
    others = [goertzel(samples, rate, frequency * factor) for factor in (0.55, 0.7, 1.45, 1.8)]   # not harmonics
    return tone, sum(others) / len(others)


def main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("recording"); parser.add_argument("frequency", type=float)
    parser.add_argument("--min-ratio", type=float, default=8.0); parser.add_argument("--min-level", type=float, default=0.002)
    try:
        options = parser.parse_args(argv)
    except SystemExit:
        return 2
    found = measure(options.recording, options.frequency)
    if found is None:
        print("UNUSABLE recording")
        return 2
    tone, others = found
    ratio = tone / others if others > 0 else float("inf")
    present = ratio >= options.min_ratio and tone >= options.min_level
    print("tone=%.5f others=%.5f ratio=%.1f %s" % (tone, others, min(ratio, 9999.0), "PRESENT" if present else "ABSENT"))
    return 0 if present else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
