#!/usr/bin/python3 -B
"""A stock Android vector icon (one pathData; viewport 24x24 unless given, nonzero fill unless evenOdd) as native LVGL ARGB8888 pixels: white,
with the coverage as alpha, so the image takes the text colour like the other stock pictures.

    python3 -I -B tools/ui-stock-icon.py C_NAME 'PATHDATA' [SIZE] [SOURCE NOTE] [VIEWPORT] [evenOdd]   prints the C definition
    python3 -I -B tools/ui-stock-icon.py C_NAME png:FILE [SIZE] [SOURCE NOTE]   a stock bitmap icon: its alpha (or, without
                                                                             alpha, its luminance) scaled to SIZE

The path geometry is read from the stock APK with `aapt dump xmltree` (nothing else is copied). Supported
commands: M m L l H h V v C c S s Z z (what the stock status-bar icons use). Rendered by cairo with
anti-aliasing at the target size."""
import re
import sys

import cairo


def commands(data):
    for command, numbers in re.findall(r"([MmLlHhVvCcSsZz])([^MmLlHhVvCcSsZz]*)", data):
        values = [float(v) for v in re.findall(r"-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", numbers)]
        yield command, values


def draw(context, data):
    x = y = start_x = start_y = 0.0
    last_control = None
    for command, values in commands(data):
        relative = command.islower()
        kind = command.upper()
        if kind == "Z":
            context.close_path(); x, y = start_x, start_y; last_control = None; continue
        size = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4}[kind]
        if not values or len(values) % size:
            raise ValueError(f"bad arguments for {command}: {values}")
        for i in range(0, len(values), size):
            v = values[i:i + size]
            if kind == "M":
                x, y = (x + v[0], y + v[1]) if relative else (v[0], v[1])
                if i == 0:
                    context.move_to(x, y); start_x, start_y = x, y
                else:
                    context.line_to(x, y)                    # further pairs of a moveto are linetos
                last_control = None
            elif kind == "L":
                x, y = (x + v[0], y + v[1]) if relative else (v[0], v[1])
                context.line_to(x, y); last_control = None
            elif kind == "H":
                x = x + v[0] if relative else v[0]; context.line_to(x, y); last_control = None
            elif kind == "V":
                y = y + v[0] if relative else v[0]; context.line_to(x, y); last_control = None
            else:
                points = [(x + v[j], y + v[j + 1]) if relative else (v[j], v[j + 1]) for j in range(0, len(v), 2)]
                if kind == "S":
                    first = (2 * x - last_control[0], 2 * y - last_control[1]) if last_control else (x, y)
                    points = [first] + points
                context.curve_to(*points[0], *points[1], *points[2])
                last_control = points[1]; x, y = points[2]


def main():
    name, data = sys.argv[1], sys.argv[2]
    size = int(sys.argv[3]) if len(sys.argv) > 3 else 12
    note = sys.argv[4] if len(sys.argv) > 4 else "stock vector"
    viewport = float(sys.argv[5]) if len(sys.argv) > 5 else 24.0          # the drawable's android:viewportWidth
    even_odd = len(sys.argv) > 6 and sys.argv[6] == "evenOdd"             # android:fillType="evenOdd"
    if data.startswith("png:"):                     # a bitmap drawable (framework stat_notify_voicemail): its coverage
        source = cairo.ImageSurface.create_from_png(data[4:])
        surface = cairo.ImageSurface(cairo.FORMAT_A8, size, size)
        context = cairo.Context(surface)
        context.scale(size / source.get_width(), size / source.get_height())
        context.set_source_surface(source, 0, 0)
        context.get_source().set_filter(cairo.FILTER_GOOD)
        context.paint()
    else:
        surface = cairo.ImageSurface(cairo.FORMAT_A8, size, size)
        context = cairo.Context(surface)
        context.scale(size / viewport, size / viewport)
        context.set_fill_rule(cairo.FILL_RULE_EVEN_ODD if even_odd else cairo.FILL_RULE_WINDING)
        draw(context, data)
        context.fill()
    surface.flush()
    stride, pixels = surface.get_stride(), surface.get_data()
    out = []
    for row in range(size):
        out.append(",".join("0xff,0xff,0xff,0x%02x" % pixels[row * stride + col] for col in range(size)))
    print(f"/* {note}, {size}x{size}; tools/ui-stock-icon.py. */")
    print(f"static const uint8_t {name}_data[] = {{")
    for line in out:
        print(f"    {line},")
    print("};")
    print(f"const lv_image_dsc_t {name} = {{")
    print(f"    .header = {{ .magic=LV_IMAGE_HEADER_MAGIC, .cf=LV_COLOR_FORMAT_ARGB8888, .w={size}, .h={size}, .stride={size * 4} }},")
    print(f"    .data_size={size * size * 4}, .data={name}_data,")
    print("};")


if __name__ == "__main__":
    main()
