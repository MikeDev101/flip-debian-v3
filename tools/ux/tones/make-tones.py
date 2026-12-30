#!/usr/bin/python3 -B
"""This system's own sounds, made from numbers: nobody's recording, the same bytes at every build.

    make-tones.py notifications|system NAME     the WAV file, on standard output (the image manifests' gen lines)
    make-tones.py                               the names, "FOLDER NAME" a line

48 kHz, one channel, 16 bit. A note is a few sine waves that die away, struck at its own time; frequencies in Hz."""
import array
import io
import math
import sys
import wave

RATE = 48000
C5, D5, E5, G5, A5 = 523.25, 587.33, 659.26, 783.99, 880.0
C6, D6, E6, G6, A6, C7, E7 = 1046.5, 1174.66, 1318.51, 1567.98, 1760.0, 2093.0, 2637.02
# partials: (times the note's frequency, loudness, seconds until it has died to a third)
BELL = ((1, 1, .30), (2, .5, .18), (2.76, .25, .10), (5.4, .12, .05))
GLASS = ((1, 1, .22), (3.01, .3, .07), (6.2, .1, .03))
WOOD = ((1, 1, .07), (3.9, .35, .03), (9.2, .1, .012))
SOFT = ((1, 1, .16), (2, .15, .08))
CLICK = ((1, 1, .012), (2.3, .4, .006))
# name: (timbre, length in seconds, loudness, ((start, frequency), ...)); a pair of frequencies glides
NOTIFICATIONS = {
    "Chime": (BELL, 1.3, .55, ((0, E6), (.14, C7))),
    "Bell": (BELL, 1.4, .6, ((0, A5),)),
    "Glass": (GLASS, .9, .55, ((0, C7), (.09, E7))),
    "Marimba": (WOOD, .8, .8, ((0, G5), (.11, C6), (.22, E6))),
    "Pebble": (WOOD, .4, .8, ((0, D6),)),
    "Drop": (SOFT, .5, .6, ((0, (A6, E6)),)),
    "Bubble": (SOFT, .6, .6, ((0, (C5, C6)), (.12, (E5, E6)))),
    "Spark": (GLASS, 1.0, .5, ((0, C6), (.06, E6), (.12, G6), (.18, C7))),
    "Signal": (SOFT, .7, .6, ((0, A6), (.12, A6), (.24, A6))),
    "Evening": (BELL, 1.7, .5, ((0, G5), (.2, E5), (.4, C5))),
}
SYSTEM = {
    "startup": (BELL, 1.9, .5, ((0, C5), (.16, G5), (.32, C6), (.48, E6))),
    "shutdown": (BELL, 1.2, .5, ((0, E6), (.14, C6), (.28, G5))),
    "lock": (CLICK, .16, .8, ((0, 1300), (.05, 780))),
    "unlock": (CLICK, .16, .8, ((0, 780), (.05, 1300))),
    "low_battery": (SOFT, .8, .6, ((0, D6), (.18, A5))),
}


def samples(timbre, seconds, loudness, notes):
    count = round(seconds * RATE)
    mixed = [0.0] * count
    for start, frequency in notes:
        first, last = frequency if isinstance(frequency, tuple) else (frequency, frequency)
        begin = round(start * RATE)
        for times, level, decay in timbre:
            phase = 0.0
            for i in range(count - begin):
                t = i / RATE
                now = first + (last - first) * min(t / .12, 1)
                phase += 2 * math.pi * times * now / RATE
                mixed[begin + i] += level * math.exp(-t / decay * 1.1) * min(t / .002, 1) * math.sin(phase)
    peak = max(map(abs, mixed))
    fade = round(.03 * RATE)                            # no click where it is cut
    return array.array("h", (round(32767 * loudness * x / peak * min((count - i) / fade, 1)) for i, x in enumerate(mixed)))


def main(arguments):
    folders = {"notifications": NOTIFICATIONS, "system": SYSTEM}
    if not arguments:
        print("\n".join("%s %s" % (folder, name) for folder, sounds in folders.items() for name in sounds))
        return 0
    if len(arguments) != 2 or arguments[1] not in folders.get(arguments[0], {}):
        print(__doc__, file=sys.stderr)
        return 64
    data = samples(*folders[arguments[0]][arguments[1]])
    if sys.byteorder == "big":
        data.byteswap()
    whole = io.BytesIO()
    with wave.open(whole, "wb") as out:
        out.setnchannels(1); out.setsampwidth(2); out.setframerate(RATE); out.writeframes(data.tobytes())
    sys.stdout.buffer.write(whole.getvalue())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
