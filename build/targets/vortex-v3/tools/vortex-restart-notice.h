/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * The notice after a restart nobody asked for: a kernel panic, the watchdog, a crash of the boot loader, the power key
 * held until the phone reset, or a restart that skipped the shutdown. Nothing is shown after an orderly restart or
 * shutdown, nor after the battery was away.
 *
 * Two uses of the same screen:
 *   --boot-notice, run by the init script before Debian starts: goes on into Debian by itself after NOTICE_SEC, or
 *       NOTICE_IDLE_SEC after the last key. Exit code NOTICE_CONTINUE, NOTICE_RECOVERY or NOTICE_FILESYSTEM.
 *   at the start of the recovery: stays until answered; "Continue" restarts into Debian.
 *
 * The cause is the kernel's own record (/sys/kernel/vortex_reset, drivers/power/reset/vortex-v3-reset.c). The boot
 * loader's androidboot.bootreason is not used: it goes on repeating an old crash of its own.
 *
 * Included by vortex-recovery-ui.c after the screens, like vortex-charger-mode.h.
 */
#ifndef _VORTEX_RESTART_NOTICE_H_
#define _VORTEX_RESTART_NOTICE_H_

#define NOTICE_SEC 10
#define NOTICE_IDLE_SEC 60
#define NOTICE_CONTINUE 0
#define NOTICE_RECOVERY 10
#define NOTICE_FILESYSTEM 11

struct restart_cause {
	const char *reason;	/* vortex_reset/reason, or boot_loader */
	int forced;		/* somebody's hand, not a fault */
	const char *line1, *line2;
	const char *label, *cause;
};

static const struct restart_cause restart_causes[] = {
	{ "panic", 0, "Your phone restarted because", "of a serious system error.", "Cause", "Kernel panic" },
	{ "watchdog", 0, "Your phone stopped responding", "and restarted itself.", "Cause", "Watchdog reset" },
	{ "boot_loader", 0, "Your phone had a problem", "while it was starting.", "Cause", "Bootloader crash" },
	{ "long_press", 1, "It looks like you restarted", "your phone forcefully.", "Reset source", "Power key held" },
	{ "forced_restart", 1, "Your phone restarted without", "shutting down first.", "Reset source", "Forced by software" },
	/* No record of how: the watchdog's full power chip reset after a hang wipes it, as does a loss of power. */
	{ "unknown_forced", 0, "Your phone stopped without", "shutting down first.", "Cause", "Hang or loss of power" },
};

/* NULL: nothing to tell. The two files of vortex_reset, "" where there is none. */
static const struct restart_cause *restart_cause_find(const char *reason, const char *boot_loader_crash)
{
	for (size_t i = 0; i < sizeof(restart_causes) / sizeof(restart_causes[0]); i++)
		if (!strcmp(reason, restart_causes[i].reason))
			return &restart_causes[i];
	return strcmp(boot_loader_crash, "new") ? NULL : restart_cause_find("boot_loader", "");
}

static void read_line(const char *path, char *out, size_t size)
{
	FILE *f = fopen(path, "r");

	if (!f || !fgets(out, (int)size, f))
		out[0] = '\0';
	if (f)
		fclose(f);
	out[strcspn(out, "\n")] = '\0';
}

static const struct restart_cause *restart_cause_read(void)
{
	char reason[32], crash[32];

	read_line("/sys/kernel/vortex_reset/reason", reason, sizeof(reason));
	read_line("/sys/kernel/vortex_reset/boot_loader_crash", crash, sizeof(crash));
	return restart_cause_find(reason, crash);
}

/* @in_sec: seconds until Debian starts by itself, else -1. */
static void render_restart_notice(struct drm_fb *fb, const struct restart_cause *c, int sel, int in_sec)
{
	static const char *const rows[3] = {
		"Continue booting Debian", "Verify filesystem integrity", "More recovery options",
	};
	const uint8_t *const icons[3] = { icon_rotate_cw, icon_wrench, icon_file_text };
	const uint32_t bg = 0x0d1117, card = 0x161b22, fg = 0xe6edf3, dim = 0x94a3b8, blue = 0x2563eb;
	const char *title = c->forced ? "Forced restart" : "Unexpected restart";
	char left[32] = "Up/Dn Navigate";

	fill_rect(fb, 0, 0, (int)fb->w, (int)fb->h, bg);
	draw_status_bar(fb, "Recovery");
	if (c->forced) {
		draw_filled_circle(fb, 120, 54, 20, 0x152238);
		draw_circle_ring(fb, 120, 54, 17, 20, 0x60a5fa);
		draw_icon(fb, 120 - RECOVERY_ICON_SIZE / 2, 54 - RECOVERY_ICON_SIZE / 2, icon_power, 0x60a5fa);
	} else {
		draw_warning_triangle(fb, 120, 54, 18, 0xd29922);
	}
	draw_text_title(fb, ((int)fb->w - text_width_title(title)) / 2, 84, title, fg);
	draw_text_small(fb, ((int)fb->w - text_width_small(c->line1)) / 2, 108, c->line1, dim);
	draw_text_small(fb, ((int)fb->w - text_width_small(c->line2)) / 2, 122, c->line2, dim);
	draw_round_rect(fb, 10, 144, 220, 42, card);
	draw_text_small(fb, 18, 149, c->label, dim);
	draw_text(fb, 18, 164, c->cause, fg, 1);
	for (int i = 0; i < 3; i++) {
		int y = 196 + i * 32;

		if (i == sel)
			draw_round_rect(fb, 10, y, 220, 27, blue);
		draw_icon(fb, 18, y + 5, icons[i], i == sel ? 0xffffff : dim);
		draw_text(fb, 40, y + 5, rows[i], i == sel ? 0xffffff : fg, 1);
	}
	if (in_sec >= 0)
		snprintf(left, sizeof(left), "Debian starts in %d s", in_sec);
	draw_footer(fb, left, "OK Select");
	drm_flush(fb);
}

/* @at_boot: before Debian. Returns one of the NOTICE_ codes. */
static int restart_notice(struct drm_fb *fb, struct drm_fb *outer, const struct restart_cause *c, int at_boot)
{
	struct pollfd fds[8];
	int lid_closed, sel = 0, answer = -1;
	int nfds = open_inputs(fds, 8, &lid_closed);
	int64_t until = now_ms() + NOTICE_SEC * 1000;

	set_backlight(!lid_closed);
	set_outer_backlight(lid_closed && outer->fd >= 0);
	keypad_light(!lid_closed, now_ms());
	fprintf(stderr, "vortex-recovery-ui: restart notice: %s\n", c->reason);

	while (answer < 0) {
		int64_t left = until - now_ms();

		/* Whatever goes wrong with the display or the keys must not keep the phone from starting. */
		if (at_boot)
			alarm(20);
		if (at_boot && left <= 0) {
			answer = NOTICE_CONTINUE;
			break;
		}
		if (lid_closed && outer->fd >= 0)
			render_outer_status(outer);
		else
			render_restart_notice(fb, c, sel, at_boot && left <= NOTICE_SEC * 1000 ? (int)((left + 999) / 1000) : -1);
		if (capture) {
			capture = 0;
			write_ppm("/run/vortex-recovery-ui.ppm", fb);
		}
		if (poll(fds, (nfds_t)nfds, keypad_light_tick(now_ms(), 250)) <= 0)
			continue;
		for (int i = 0; i < nfds; i++) {
			struct input_event ev;

			if (!(fds[i].revents & POLLIN))
				continue;
			while (answer < 0 && read(fds[i].fd, &ev, sizeof(ev)) == (ssize_t)sizeof(ev)) {
				if (ev.type == EV_SW && ev.code == SW_LID) {
					lid_closed = ev.value != 0;
					set_backlight(!lid_closed);
					set_outer_backlight(lid_closed && outer->fd >= 0);
					keypad_light(!lid_closed, now_ms());
					until = now_ms() + NOTICE_SEC * 1000;
				}
				if (ev.type != EV_KEY || ev.value != 1 || lid_closed)
					continue;
				until = now_ms() + NOTICE_IDLE_SEC * 1000;
				keypad_light(1, now_ms());
				if (ev.code == KEY_UP)
					sel = (sel + 2) % 3;
				else if (ev.code == KEY_DOWN)
					sel = (sel + 1) % 3;
				else if (is_ok_key(ev.code))
					answer = sel == 0 ? NOTICE_CONTINUE : sel == 1 ? NOTICE_FILESYSTEM : NOTICE_RECOVERY;
				else if (!at_boot && is_back_key(ev.code))
					answer = NOTICE_RECOVERY;
			}
		}
	}
	for (int i = 0; i < nfds; i++)
		close(fds[i].fd);
	set_outer_backlight(0);
	if (at_boot) {
		/* What was on the display, for tests on the phone: the init script hands it to Debian in /run. */
		render_restart_notice(fb, c, sel, 0);
		write_ppm("/tmp/restart-notice.ppm", fb);
		if (answer == NOTICE_CONTINUE)
			render_transition_screen(fb, "Starting Debian...", NULL, NULL, 0);
	}
	fprintf(stderr, "vortex-recovery-ui: restart notice answered: %s\n",
		answer == NOTICE_CONTINUE ? "Debian" : answer == NOTICE_FILESYSTEM ? "filesystem" : "recovery");
	return answer;
}

#endif /* _VORTEX_RESTART_NOTICE_H_ */
