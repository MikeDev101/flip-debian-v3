#!/usr/bin/env python3
"""Convert a raw framebuffer dump to PNG.

usage: fb2png.py RAW OUT.png "INFO"
INFO is the line printed by `fbkeys info` on the phone, e.g.
  xres=240 yres=320 xvirt=256 yvirt=960 xoff=0 yoff=0 bpp=32 line=1024 r=0/8 g=8/8 b=16/8 a=24/8
Only the visible (xres x yres) window at the current pan offset is kept.
"""
import sys

from PIL import Image


def parse(info):
    out = {}
    for tok in info.split():
        k, v = tok.split("=", 1)
        out[k] = tuple(int(x) for x in v.split("/")) if "/" in v else int(v)
    return out


def main():
    raw_path, png_path, info = sys.argv[1], sys.argv[2], sys.argv[3]
    i = parse(info)
    data = open(raw_path, "rb").read()
    bpp, line = i["bpp"], i["line"]
    w, h, xo, yo = i["xres"], i["yres"], i["xoff"], i["yoff"]
    bytes_pp = bpp // 8
    img = Image.new("RGB", (w, h))
    px = img.load()

    def chan(v, off_len):
        off, length = off_len
        c = (v >> off) & ((1 << length) - 1)
        return (c * 255) // ((1 << length) - 1) if length else 0

    for y in range(h):
        row = (y + yo) * line + xo * bytes_pp
        for x in range(w):
            o = row + x * bytes_pp
            v = int.from_bytes(data[o:o + bytes_pp], "little")
            px[x, y] = (chan(v, i["r"]), chan(v, i["g"]), chan(v, i["b"]))
    img.save(png_path)


if __name__ == "__main__":
    main()
