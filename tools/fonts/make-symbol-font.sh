#!/bin/sh
# The Symbols table's font (build/gui/font_symbols_22.c, docs/ui/terminal.md): Roboto Regular 22 px (the stock system
# font, build/logs/takeover), only stock's Latin symbol table (KikaIME_TF LanguageModel.getCurrentLanguageSymbolTable:
# the 32 ASCII punctuation marks and ¡ ¿ × ÷ • ˚ √ ® © £ ¥ € ¢), falling back to Montserrat 28 for the new-line mark.
# Run from the repository root.
set -eu
npx -y lv_font_conv@1.5.3 --size 22 --bpp 4 --format lvgl --no-compress \
	--font build/logs/takeover/Roboto-Regular.ttf \
	--symbols '.,@!?-:&'"'"'()#+=/¡¿*;$\"<>%^_~`|[]×{}÷•˚√®©£¥€¢' \
	--lv-font-name flip_font_symbols_22 --lv-fallback lv_font_montserrat_28 --lv-include lvgl.h \
	-o build/gui/font_symbols_22.c
