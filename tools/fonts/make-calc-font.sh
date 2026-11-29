#!/bin/sh
# The calculator's display font (docs/ui/calculator.md): Roboto Regular 28 px, only the characters the calculator
# shows (digits, separators, E, the operators × ÷ − + ±, =, the point ·, "NaN" and "Error"), falling back to
# Montserrat 28. Roboto is the stock system font, read from the stock image (build/logs/takeover, as for
# font_roboto_14.c). Regenerates both display sizes; run from the repository root.
set -eu
npx -y lv_font_conv@1.5.3 --size 28 --bpp 4 --format lvgl --no-compress \
	--font build/logs/takeover/Roboto-Regular.ttf --symbols '0123456789,.E+=NaErro×÷−±·' \
	--lv-font-name flip_font_calc_28 --lv-fallback lv_font_montserrat_28 --lv-include lvgl.h \
	-o build/gui/font_calc_28.c
npx -y lv_font_conv@1.5.3 --size 22 --bpp 4 --format lvgl --no-compress \
	--font build/logs/takeover/Roboto-Regular.ttf --symbols '0123456789,.E+=NaErro×÷−±·' \
	--lv-font-name flip_font_calc_22 --lv-fallback lv_font_montserrat_20 --lv-include lvgl.h \
	-o build/gui/font_calc_22.c
# lv_font_conv emits a final blank line; keep generated sources whitespace-clean.
sed -i '${/^$/d;}' build/gui/font_calc_22.c
