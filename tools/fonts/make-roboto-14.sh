#!/bin/sh
# The GUI's body font (build/gui/font_roboto_14.c): Roboto Regular 14 px, the stock system font read from the stock
# image (build/logs/takeover), Latin-1 and the symbols of stock's symbol table beyond it (˚ • √ €: KikaIME_TF's Latin
# table, docs/ui/terminal.md), falling back to Montserrat 14. Run from the repository root.
set -eu
npx -y lv_font_conv@1.5.3 --size 14 --bpp 4 --format lvgl --no-compress \
	--font build/logs/takeover/Roboto-Regular.ttf --range 0x20-0xff,0x2da,0x2022,0x221a,0x20ac \
	--lv-font-name flip_font_roboto_14 --lv-fallback lv_font_montserrat_14 --lv-include lvgl.h \
	-o build/gui/font_roboto_14.c
