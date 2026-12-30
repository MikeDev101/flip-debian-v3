/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * The keypad light in the recovery menu, by the same rule as in Debian (keypad_light() in build/gui/platform.c): lit
 * with the display and by every key, dark again after KEYPAD_LIGHT_MS without a key, or with the display.
 * Charging-only mode keeps it dark.
 */
#ifndef _VORTEX_KEYPAD_LIGHT_H_
#define _VORTEX_KEYPAD_LIGHT_H_

#include <stdint.h>
#include <stdio.h>

#define KEYPAD_LIGHT_MS 10000

static const char *keypad_led = "/sys/class/leds/button-backlight/brightness";
static int64_t keypad_off_at = -1;	/* 0: dark, -1: as the last system left it */

static void keypad_light(int on, int64_t now)
{
	if (keypad_off_at < 0 || on != (keypad_off_at > 0)) {
		FILE *f = fopen(keypad_led, "w");

		if (f) {
			fputs(on ? "255\n" : "0\n", f);
			fclose(f);
		}
	}
	keypad_off_at = on ? now + KEYPAD_LIGHT_MS : 0;
}

/* Darkens it when its time is over. Returns @timeout, or less when the light is due before that. */
static int keypad_light_tick(int64_t now, int timeout)
{
	if (keypad_off_at <= 0)
		return timeout;
	if (now >= keypad_off_at) {
		keypad_light(0, now);
		return timeout;
	}
	return keypad_off_at - now < timeout ? (int)(keypad_off_at - now) : timeout;
}

#endif /* _VORTEX_KEYPAD_LIGHT_H_ */
