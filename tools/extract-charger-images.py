#!/usr/bin/env python3
"""Extract stock's power-off charging pictures from a stock logo partition image (MediaTek logo.bin), for
flip-charger (build/tools/flip-charger.c). Proprietary pictures: written into build/android-rt, never into git.

  extract-charger-images.py LOGO.img OUTDIR
  extract-charger-images.py --check OUTDIR        (exit 1 unless every picture is there at its size)

The logo partition is a 512-byte MediaTek header ("logo") and logo.bin: a count, the total size, one offset per
picture, then each picture as a zlib stream of raw BGRA pixels with no dimensions of its own. Each picture used is
written as OUTDIR/NN.bgra; its size must be the one stock's libshowlogo draws it at (docs/platform/power-off-charging.md
has the map), so a logo with another layout is refused instead of drawn wrongly."""
import struct
import sys
import zlib
from pathlib import Path

FULL, OUTER = 240 * 320 * 4, 128 * 128 * 4
DIGIT, PERCENT, WAVE, LINE = 16 * 23 * 4, 20 * 23 * 4, 76 * 13 * 4, 76 * 1 * 4
USED = {2: FULL, 3: FULL, **{i: DIGIT for i in range(4, 14)}, 14: PERCENT, **{i: WAVE for i in range(16, 25)},
        **{i: FULL for i in range(26, 36)}, 36: LINE, 37: FULL, 42: FULL, 43: FULL,
        **{i: OUTER for i in range(44, 56)}}


def pictures(data):
    if len(data) < 520 or struct.unpack_from("<I", data)[0] != 0x58881688 or data[8:12] != b"logo":
        raise ValueError("not a MediaTek logo partition")
    body = data[512:]
    count, total = struct.unpack_from("<II", body)
    if not 0 < count < 1000 or total > len(body) or 8 + 4 * count > total:
        raise ValueError("logo.bin header out of range")
    offsets = struct.unpack_from("<%dI" % count, body, 8) + (total,)
    if any(not 8 + 4 * count <= a < b <= total for a, b in zip(offsets, offsets[1:])):
        raise ValueError("logo.bin offsets out of order")
    return [body[a:b] for a, b in zip(offsets, offsets[1:])]


def extract(logo, out):
    found = pictures(Path(logo).read_bytes())
    if len(found) <= max(USED):
        raise ValueError(f"{len(found)} pictures; stock's charging layout has at least {max(USED) + 1}")
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    for index, size in sorted(USED.items()):
        raw = zlib.decompress(found[index])
        if len(raw) != size:
            raise ValueError(f"picture {index} is {len(raw)} bytes, not {size}: another logo layout")
        (out / f"{index:02d}.bgra").write_bytes(raw)
    return len(USED)


def check(directory):
    """The pictures of OUTDIR that are missing or of another size ([] when complete)."""
    return [f"{index:02d}.bgra" for index, size in sorted(USED.items())
            if not (Path(directory) / f"{index:02d}.bgra").is_file() or (Path(directory) / f"{index:02d}.bgra").stat().st_size != size]


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__.split("\n\n")[1])
    if sys.argv[1] == "--check":
        bad = check(sys.argv[2])
        if bad:
            sys.exit(f"extract-charger-images: {sys.argv[2]}: missing or wrong size: {' '.join(bad)}")
        sys.exit(0)
    try:
        print(f"extract-charger-images: {extract(sys.argv[1], sys.argv[2])} pictures")
    except (OSError, ValueError, zlib.error) as error:
        sys.exit(f"extract-charger-images: {error}")
