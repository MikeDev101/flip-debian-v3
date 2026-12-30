#!/usr/bin/env python3
"""Generate compact 8-bit antialiased alpha-mask UI + monospace font header."""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

UI_CANDIDATES = [
    "build/targets/vortex-v3/assets/recovery/fonts/Inter-Regular.ttf",
    "/usr/share/fonts/truetype/inter/Inter-Regular.ttf",
    "/usr/share/fonts/truetype/roboto/Roboto-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]
TITLE_CANDIDATES = [
    "build/targets/vortex-v3/assets/recovery/fonts/Inter-Bold.ttf",
    "/usr/share/fonts/truetype/inter/Inter-Bold.ttf",
    "/usr/share/fonts/truetype/roboto/Roboto-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]
MONO_CANDIDATES = [
    "build/targets/vortex-v3/assets/recovery/fonts/JetBrainsMono-Regular.ttf",
    "/usr/share/fonts/truetype/jetbrains-mono/JetBrainsMono-Regular.ttf",
    "/usr/share/fonts/truetype/noto/NotoSansMono-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
]
OUT = Path("build/targets/vortex-v3/tools/vortex-recovery-font.h")

def rasterize(font_path: str, px: int):
    font = ImageFont.truetype(font_path, px)
    ascent, descent = font.getmetrics()
    glyphs, bitmap = [], bytearray()
    for code in range(32, 127):
        ch = chr(code)
        adv = int(round(font.getlength(ch)))
        bbox = font.getbbox(ch, anchor="ls")
        if bbox is None:
            glyphs.append((0, 0, 0, 0, adv, 0))
            continue
        x0, y0, x1, y1 = bbox
        w, h = max(0, x1 - x0), max(0, y1 - y0)
        if w == 0 or h == 0:
            glyphs.append((0, 0, 0, 0, adv, 0))
            continue
        img = Image.new("L", (w, h), 0)
        ImageDraw.Draw(img).text((-x0, -y0), ch, fill=255, font=font, anchor="ls")
        off = len(bitmap)
        bitmap.extend(img.tobytes())
        glyphs.append((w, h, x0, y0 + ascent, adv, off))
    return glyphs, bitmap, ascent + descent

ui_path = next(p for p in UI_CANDIDATES if Path(p).is_file())
title_path = next(p for p in TITLE_CANDIDATES if Path(p).is_file())
mono_path = next(p for p in MONO_CANDIDATES if Path(p).is_file())

ui_g, ui_b, ui_lh = rasterize(ui_path, 13)
ti_g, ti_b, ti_lh = rasterize(title_path, 16)
sm_g, sm_b, sm_lh = rasterize(ui_path, 11)
mo_g, mo_b, mo_lh = rasterize(mono_path, 11)

lines = [
    "/* SPDX-License-Identifier: GPL-2.0-only */",
    f"/* Auto-generated: UI={Path(ui_path).name}(13px/11px), Title={Path(title_path).name}(16px), Mono={Path(mono_path).name}(11px) */",
    "#ifndef _VORTEX_RECOVERY_FONT_H_",
    "#define _VORTEX_RECOVERY_FONT_H_",
    "#include <stdint.h>",
    f"#define RECOVERY_FONT_LINE_H {ui_lh}",
    f"#define RECOVERY_TITLE_LINE_H {ti_lh}",
    f"#define RECOVERY_SMALL_LINE_H {sm_lh}",
    f"#define RECOVERY_MONO_LINE_H {mo_lh}",
    "",
    "struct recovery_glyph {",
    "\tuint8_t w, h;",
    "\tint8_t xoff, yoff;",
    "\tuint8_t adv;",
    "\tuint16_t off;",
    "};",
    "",
]

def emit(prefix, glyphs, bitmap):
    lines.append(f"static const struct recovery_glyph {prefix}_glyphs[95] = {{")
    for g in glyphs:
        lines.append(f"\t{{ {g[0]}, {g[1]}, {g[2]}, {g[3]}, {g[4]}, {g[5]} }},")
    lines.append("};")
    lines.append(f"static const uint8_t {prefix}_alpha[{len(bitmap)}] = {{")
    for i in range(0, len(bitmap), 16):
        lines.append("\t" + ", ".join(f"0x{b:02x}" for b in bitmap[i : i + 16]) + ",")
    lines.append("};")
    lines.append("")

emit("recovery_ui", ui_g, ui_b)
emit("recovery_title", ti_g, ti_b)
emit("recovery_small", sm_g, sm_b)
emit("recovery_mono", mo_g, mo_b)
lines.append("#endif /* _VORTEX_RECOVERY_FONT_H_ */")
OUT.write_text("\n".join(lines) + "\n")
print(f"Generated {OUT}: UI={Path(ui_path).name} ({len(ui_b)}B), Title={Path(title_path).name} ({len(ti_b)}B), Small ({len(sm_b)}B), Mono={Path(mono_path).name} ({len(mo_b)}B)")
