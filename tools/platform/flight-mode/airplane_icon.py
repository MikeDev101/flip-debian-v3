#!/usr/bin/python3 -B
"""Status-bar airplane icon from the stock vector, as native LVGL ARGB8888 pixels (white, alpha coverage).

    python3 -I -B tools/platform/flight-mode/airplane_icon.py [SIZE]      prints the C definition

Stock source: JoySystemUI.apk res/drawable/stat_sys_airplane_mode.xml insets ic_qs_airplane.xml, a 24x24 vector
with this one path (read with `aapt dump xmltree`; nothing proprietary is copied but the path geometry). The
quadratic/cubic corner at the top is flattened to 16 segments; edges are anti-aliased by 16x supersampling."""
import sys
from PIL import Image, ImageDraw

SIZE = int(sys.argv[1]) if len(sys.argv) > 1 else 12
SCALE = 16


def cubic(p0, p1, p2, p3, steps=16):
    return [tuple((1 - t) ** 3 * a + 3 * (1 - t) ** 2 * t * b + 3 * (1 - t) * t * t * c + t ** 3 * d
                  for a, b, c, d in zip(p0, p1, p2, p3)) for t in (i / steps for i in range(1, steps + 1))]


# M21,16v-2l-8-5V3.5C13,2.67,12.33,2,11.5,2S10,2.67,10,3.5V9l-8,5v2l8-2.5V19l-2,1.5V22l3.5-1l3.5,1v-1.5L13,19v-5.5L21,16z
outline = [(21, 16), (21, 14), (13, 9), (13, 3.5)]
outline += cubic((13, 3.5), (13, 2.67), (12.33, 2), (11.5, 2))
outline += cubic((11.5, 2), (10.67, 2), (10, 2.67), (10, 3.5))          # S: first control point reflected
outline += [(10, 9), (2, 14), (2, 16), (10, 13.5), (10, 19), (8, 20.5), (8, 22), (11.5, 21), (15, 22), (15, 20.5),
            (13, 19), (13, 13.5)]

big = Image.new("L", (SIZE * SCALE, SIZE * SCALE), 0)
ImageDraw.Draw(big).polygon([(x * SIZE * SCALE / 24, y * SIZE * SCALE / 24) for x, y in outline], fill=255)
alpha = big.resize((SIZE, SIZE), Image.BOX)
data = []
for y in range(SIZE):
    for x in range(SIZE):
        data += [0xff, 0xff, 0xff, alpha.getpixel((x, y))]                 # B, G, R, A
print("/* Stock status-bar airplane icon (JoySystemUI ic_qs_airplane), %dx%d; tools/platform/flight-mode/airplane_icon.py. */" % (SIZE, SIZE))
print("static const uint8_t stock_airplane_icon_data[] = {")
for row in range(SIZE):
    print("    " + ",".join("0x%02x" % v for v in data[row * SIZE * 4:(row + 1) * SIZE * 4]) + ",")
print("};")
print("const lv_image_dsc_t stock_airplane_icon = {")
print("    .header = { .magic=LV_IMAGE_HEADER_MAGIC, .cf=LV_COLOR_FORMAT_ARGB8888, .w=%d, .h=%d, .stride=%d }," % (SIZE, SIZE, SIZE * 4))
print("    .data_size=%d, .data=stock_airplane_icon_data," % (SIZE * SIZE * 4))
print("};")
