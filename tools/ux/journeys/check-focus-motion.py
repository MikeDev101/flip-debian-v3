#!/usr/bin/env python3
"""Check both labels and fills during the first focus move in Settings."""
import argparse
from concurrent.futures import ThreadPoolExecutor

from film import LINE, record

KEYS = "28,7,28:1500,108:1200"
ROWS = ((16, 51, 225, 94), (16, 106, 225, 139))


def row_pixels(raw, box):
    left, top, right, bottom = box
    return [raw[offset:offset + 3] for y in range(top, bottom)
            for offset in range(y * LINE + left * 4, y * LINE + right * 4, 4)]


def run(binary, theme):
    status, frames, _ = record(binary, KEYS, theme)
    if status or not frames:
        raise ValueError(f"{theme}: the scripted journey did not finish")
    start = [index for index, (moment, _) in enumerate(frames) if 1.7 < moment < 2.8]
    if not start:
        # The recorder reports changes only. The settled Settings frame can
        # have been drawn before 1.7 s and held until the key arrives.
        start = [index for index, (moment, _) in enumerate(frames) if 1.53 < moment < 2.8]
    if not start or frames[-1][0] < 2.8:
        raise ValueError(f"{theme}: the Settings waypoint or focus move was not observed")
    passage = frames[start[-1]:]
    reference = [(row_pixels(passage[0][1], box), row_pixels(passage[-1][1], box)) for box in ROWS]
    if any(sum(a != b for a, b in zip(before, after)) < 100 for before, after in reference):
        raise ValueError(f"{theme}: the focus did not move between the expected rows")
    intermediate = 0
    for _, raw in passage:
        if any(any(pixel != a and pixel != b for pixel, a, b in zip(row_pixels(raw, box), before, after))
               for box, (before, after) in zip(ROWS, reference)):
            intermediate += 1
    return len(passage), intermediate


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--before", required=True)
    parser.add_argument("--after", required=True)
    options = parser.parse_args()
    cases = [(side, theme) for theme in ("light", "dark") for side in ("before", "after")]
    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(lambda case: run(getattr(options, case[0]), case[1]), cases))
    failed = False
    for (side, theme), (frames, intermediate) in zip(cases, results):
        print(f"{side} {theme}: {intermediate}/{frames} frames with intermediate row colours")
        failed |= intermediate == 0 if side == "before" else intermediate != 0
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
