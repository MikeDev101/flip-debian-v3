/* Included before LVGL's own Montserrat files (Makefile): their letters stop at "~", so a name with an accent showed
 * boxes at every size but the body's. This gives each of them the body font for the letters it lacks. The last field
 * every one of those files sets before its data is the underline's; the fallback is set with it. */
#include "lvgl.h"
LV_FONT_DECLARE(flip_font_roboto_14)
#define underline_thickness fallback = &flip_font_roboto_14, .underline_thickness
