/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * Charging-only mode: what the phone shows when the boot loader started it only because a charger was plugged in.
 * Built on the recovery's "very low battery" screen. It only reads the charger: the kernel's automatic charging does
 * the charging, as in every other mode. Storage stays read-only and unmounted; the init script has already made sure.
 *
 *   Hold power (2 s)       restart into Debian (a normal reboot, which tells the boot loader to skip charging mode)
 *   OK, with screen on     open the full recovery menu
 *   any key, lid, plug     turn the display on for CHARGER_SCREEN_MS
 *   charger removed        power off after CHARGER_UNPLUG_MS, as a phone that was off should stay off
 *
 * Included by vortex-recovery-ui.c after the screens, like vortex-recovery-screens.h.
 */
#ifndef _VORTEX_CHARGER_MODE_H_
#define _VORTEX_CHARGER_MODE_H_

#define CHARGER_SCREEN_MS 15000
#define CHARGER_HOLD_MS 2000		/* well under the PMIC's own long-press reset */
#define CHARGER_UNPLUG_MS 10000
#define CHARGER_VERY_LOW_PCT 5
#define CHARGER_EXIT_RECOVERY 3

/* The PMIC power key is KEY_F24 in vortex-v3.dts; KEY_POWER too, should that ever change. */
static int is_power_key(int code)
{
	return code == KEY_F24 || code == KEY_POWER;
}

static int charger_unplugged(const struct charge_view *v)
{
	return v->fresh && charge_is(v, "no_usb");
}

/*
 * @hold_pct: 0..100 while power is held, else -1. @off_in_sec: seconds left before power-off with the charger
 * removed, else -1.
 */
static void render_charger_screen(struct drm_fb *fb, const struct charge_view *v, const struct charge_history *h,
				  int hold_pct, int off_in_sec)
{
	const uint32_t bg = 0x0d1117;
	const uint32_t fg = 0xe6edf3;
	const uint32_t dim = 0x94a3b8;
	const uint32_t red = 0xf85149;
	const uint32_t amber = 0xd29922;
	const uint32_t green = 0x3fb950;
	const uint32_t track = 0x212836;
	int pct = v->fresh ? v->pct : read_battery_pct();
	int filling = v->fresh && (charge_is(v, "charging") || charge_is(v, "topping_off")) && h->no_current == 0;
	uint32_t level_col = pct < 15 ? red : (pct < 30 ? amber : green);
	uint32_t label_col;
	const char *label = charge_label(v, h->no_current, &label_col);
	char pbuf[16], sub[48] = "";
	const int bx = 61, by = 62, bw = 112, bh = 56;

	fill_rect(fb, 0, 0, (int)fb->w, (int)fb->h, bg);

	/* Battery outline with a level bar; the bolt only when current really reaches the battery. */
	draw_round_rect(fb, bx, by, bw, bh, pct >= 0 && pct < 15 ? red : dim);
	draw_round_rect(fb, bx + 3, by + 3, bw - 6, bh - 6, bg);
	fill_rect(fb, bx + bw + 1, by + 18, 6, bh - 36, pct >= 0 && pct < 15 ? red : dim);
	if (pct > 0) {
		int inner = bw - 12, fillw = inner * pct / 100;

		if (fillw < 3)
			fillw = 3;
		fill_rect(fb, bx + 6, by + 6, fillw, bh - 12, level_col);
	}
	if (filling)
		draw_bolt(fb, bx + bw / 2, by + bh / 2, pct >= 50 ? bg : fg);

	snprintf(pbuf, sizeof(pbuf), "%d%%", pct >= 0 ? pct : 0);
	draw_big(fb, ((int)fb->w - text_width_title(pbuf) * 2) / 2, 132, pbuf, fg, 2);

	if (off_in_sec >= 0) {
		draw_text_title(fb, ((int)fb->w - text_width_title("Charger removed")) / 2, 188, "Charger removed", amber);
		snprintf(sub, sizeof(sub), "Turning off in %d s", off_in_sec);
	} else if (pct >= 0 && pct < CHARGER_VERY_LOW_PCT) {
		/* The recovery's original message, for the case it was written for. */
		draw_text_title(fb, ((int)fb->w - text_width_title("The battery is very low.")) / 2, 188,
				"The battery is very low.", fg);
		snprintf(sub, sizeof(sub), "%s", filling ? "Please wait." : label);
	} else {
		draw_text_title(fb, ((int)fb->w - text_width_title(label)) / 2, 188, label, label_col);
		if (v->fresh && h->to_full_min >= 0 && !charge_is(v, "full"))
			minutes(sub, sizeof(sub), "Full in about ", h->to_full_min);
		else if (v->fresh && h->seen && filling)
			snprintf(sub, sizeof(sub), "%d mA into the battery", h->avg_ma);
	}
	if (sub[0])
		draw_text(fb, ((int)fb->w - text_width(sub)) / 2, 214, sub, dim, 1);

	if (hold_pct >= 0) {
		const char *k = "Keep holding to start";
		int w = (int)fb->w - 40;

		draw_text_small(fb, ((int)fb->w - text_width_small(k)) / 2, (int)fb->h - 50, k, fg);
		draw_round_rect(fb, 20, (int)fb->h - 30, w, 8, track);
		if (hold_pct > 0)
			draw_round_rect(fb, 20, (int)fb->h - 30, w * (hold_pct > 100 ? 100 : hold_pct) / 100, 8, green);
	} else {
		draw_footer(fb, "Hold power: start", "OK: recovery");
	}
	drm_flush(fb);
}

/* Returns CHARGER_EXIT_RECOVERY when the user asked for the recovery menu; does not return after a reboot/poweroff. */
static int charger_main(struct drm_fb *fb, struct drm_fb *outer)
{
	static struct charge_history history;
	struct charge_view v;
	struct pollfd fds[8];
	int nfds = 0, lid_closed = 0, screen_on = 1;
	int64_t now = now_ms(), screen_until = now + CHARGER_SCREEN_MS, outer_until = 0;
	int64_t hold_since = 0, unplug_since = 0;
	char err[96];

	nfds = open_inputs(fds, 8, &lid_closed);
	g_outer_title = "Charging";
	set_backlight(!lid_closed);
	set_outer_backlight(lid_closed && outer->fd >= 0);
	if (lid_closed)
		outer_until = now + CHARGER_SCREEN_MS;
	fprintf(stderr, "vortex-recovery-ui: charging-only mode\n");

	for (;;) {
		int hold_pct = -1, off_in = -1, wake = 0;

		now = now_ms();
		sample_charge(&history);
		charge_read(&v);

		if (charger_unplugged(&v)) {
			if (!unplug_since) {
				unplug_since = now;
				wake = 1;
			} else if (now - unplug_since >= CHARGER_UNPLUG_MS) {
				for (int i = 0; i < nfds; i++)
					close(fds[i].fd);
				set_backlight(1);
				run_transition_action(fb, "Shutting down...", NULL, "/bin/vortex-recovery poweroff",
						      err, sizeof(err));
				fprintf(stderr, "vortex-recovery-ui: power-off failed: %s\n", err);
				return 0;
			}
			off_in = (int)((CHARGER_UNPLUG_MS - (now - unplug_since) + 999) / 1000);
		} else {
			unplug_since = 0;
		}

		if (hold_since) {
			hold_pct = (int)((now - hold_since) * 100 / CHARGER_HOLD_MS);
			if (hold_pct >= 100) {
				for (int i = 0; i < nfds; i++)
					close(fds[i].fd);
				set_outer_backlight(0);
				set_backlight(1);
				run_transition_action(fb, "Starting", "Debian...", "/bin/vortex-recovery reboot",
						      err, sizeof(err));
				/* Still here: the reboot failed. Show it in the recovery menu. */
				fprintf(stderr, "vortex-recovery-ui: reboot failed: %s\n", err);
				return CHARGER_EXIT_RECOVERY;
			}
		}

		if (wake) {
			screen_until = now + CHARGER_SCREEN_MS;
			if (lid_closed)
				outer_until = screen_until;
		}
		if (!lid_closed) {
			int on = now < screen_until;

			if (on != screen_on)
				set_backlight(on);
			screen_on = on;
			if (on)
				render_charger_screen(fb, &v, &history, hold_pct, off_in);
		} else if (outer->fd >= 0) {
			int on = now < outer_until;

			if (on != screen_on)
				set_outer_backlight(on);
			screen_on = on;
			if (on)
				render_outer_status(outer);
		}

		int r = poll(fds, (nfds_t)nfds, hold_since || unplug_since ? 100 : 1000);
		if (r <= 0)
			continue;

		for (int i = 0; i < nfds; i++) {
			struct input_event ev;

			if (!(fds[i].revents & POLLIN))
				continue;
			while (read(fds[i].fd, &ev, sizeof(ev)) == (ssize_t)sizeof(ev)) {
				now = now_ms();
				if (ev.type == EV_SW && ev.code == SW_LID) {
					lid_closed = ev.value != 0;
					set_backlight(!lid_closed);
					set_outer_backlight(lid_closed && outer->fd >= 0);
					screen_on = 1;
					screen_until = outer_until = now + CHARGER_SCREEN_MS;
					continue;
				}
				if (ev.type != EV_KEY)
					continue;
				if (is_power_key(ev.code)) {
					if (ev.value == 1 && !hold_since)
						hold_since = now;
					else if (ev.value == 0)
						hold_since = 0;
				} else if (ev.value == 1 && !lid_closed && screen_on &&
					   is_ok_key(ev.code)) {
					for (int j = 0; j < nfds; j++)
						close(fds[j].fd);
					g_outer_title = "Recovery";
					set_backlight(1);
					return CHARGER_EXIT_RECOVERY;
				}
				if (ev.value == 1) {
					if (!screen_on) {
						if (lid_closed)
							set_outer_backlight(outer->fd >= 0);
						else
							set_backlight(1);
						screen_on = 1;
					}
					screen_until = outer_until = now + CHARGER_SCREEN_MS;
				}
			}
		}
	}
}

#endif /* _VORTEX_CHARGER_MODE_H_ */
