/* SPDX-License-Identifier: GPL-2.0-only */
/* Dedicated graphical recovery screens matching vortex-recovery-mockups-v3.png */
#ifndef _VORTEX_RECOVERY_SCREENS_H_
#define _VORTEX_RECOVERY_SCREENS_H_

struct ui_device_info {
	char kernel_rel[64];
	char kernel_build[32];
	char slot[16];
	char boot_mode[32];
};

struct ui_fs_info {
	int emmc_mounted;
	int sd_present;
	int sd_mounted;
	char sd_desc[48];
	char last_check[48];
};

struct ui_fs_result {
	char partition[48];
	int exit_code;
	int pass_done[5];
};

struct ui_usb_info {
	int connected;
	int ssh_on;
	int serial_on;
	int mass_on;
	int export_sd;  /* 0 = Internal storage, 1 = microSD card */
	int rw_enabled; /* 0 = Read-only (default), 1 = Read-write (warned) */
};

static void draw_line_thick(struct drm_fb *fb, int x0, int y0, int x1, int y1,
			    int thick, uint32_t col)
{
	int dx = x1 - x0, dy = y1 - y0;
	int steps = (dx < 0 ? -dx : dx);
	int ady = (dy < 0 ? -dy : dy);
	if (ady > steps) steps = ady;
	if (steps == 0) {
		fill_rect(fb, x0, y0, thick, thick, col);
		return;
	}
	for (int i = 0; i <= steps; i++) {
		int x = x0 + (dx * i) / steps;
		int y = y0 + (dy * i) / steps;
		fill_rect(fb, x, y, thick, thick, col);
	}
}

static void draw_checkmark(struct drm_fb *fb, int x, int y, int sz, uint32_t col)
{
	/* Crisp 2px checkmark inside sz x sz box */
	draw_line_thick(fb, x, y + sz / 2, x + sz / 3, y + sz - 2, 2, col);
	draw_line_thick(fb, x + sz / 3, y + sz - 2, x + sz - 1, y + 1, 2, col);
}

static void draw_filled_circle(struct drm_fb *fb, int cx, int cy, int r, uint32_t col)
{
	for (int dy = -r; dy <= r; dy++) {
		for (int dx = -r; dx <= r; dx++) {
			if (dx * dx + dy * dy <= r * r)
				fill_rect(fb, cx + dx, cy + dy, 1, 1, col);
		}
	}
}

static void draw_warning_triangle(struct drm_fb *fb, int cx, int cy, int r, uint32_t col)
{
	draw_filled_circle(fb, cx, cy, r + 4, 0x2a2115);
	int tx = cx, ty = cy - r + 4;
	int lx = cx - r + 4, ly = cy + r - 6;
	int rx = cx + r - 4, ry = cy + r - 6;
	draw_line_thick(fb, tx, ty, lx, ly, 2, col);
	draw_line_thick(fb, tx, ty, rx, ry, 2, col);
	draw_line_thick(fb, lx, ly, rx, ry, 2, col);
	fill_rect(fb, cx - 1, cy - 5, 3, 7, col);
	fill_rect(fb, cx - 1, cy + 4, 3, 3, col);
}

static void draw_bolt(struct drm_fb *fb, int cx, int cy, uint32_t col)
{
	/* Angled lightning bolt centered at (cx, cy) */
	draw_line_thick(fb, cx + 2, cy - 9, cx - 4, cy, 2, col);
	fill_rect(fb, cx - 4, cy - 1, 9, 2, col);
	draw_line_thick(fb, cx + 4, cy, cx - 2, cy + 9, 2, col);
}

static void draw_lock_icon(struct drm_fb *fb, int x, int y, uint32_t col)
{
	fill_rect(fb, x + 2, y, 6, 2, col);
	fill_rect(fb, x + 2, y + 2, 2, 3, col);
	fill_rect(fb, x + 6, y + 2, 2, 3, col);
	draw_round_rect(fb, x, y + 5, 10, 7, col);
}

static void draw_footer(struct drm_fb *fb, const char *left, const char *right)
{
	const uint32_t div = 0x262c36;
	const uint32_t dim = 0x94a3b8;

	fill_rect(fb, 0, (int)fb->h - 24, (int)fb->w, 1, div);
	if (left && left[0])
		draw_text_small(fb, 10, (int)fb->h - 17, left, dim);
	if (right && right[0])
		draw_text_small(fb, (int)fb->w - text_width_small(right) - 10,
				(int)fb->h - 17, right, dim);
}

static void draw_toggle_switch(struct drm_fb *fb, int x, int y, int on, int disabled)
{
	uint32_t track = disabled ? 0x1e293b : (on ? 0x22c55e : 0x334155);
	uint32_t knob = disabled ? 0x64748b : 0xf8fafc;

	draw_round_rect(fb, x, y, 28, 15, track);
	draw_round_rect(fb, on ? (x + 15) : (x + 2), y + 2, 11, 11, knob);
}

static void draw_spinner_ring(struct drm_fb *fb, int cx, int cy, int frame)
{
	const uint32_t track = 0x212836;
	const uint32_t arc = 0x60a5fa;
	int quad = frame & 3;

	for (int dy = -22; dy <= 22; dy++) {
		for (int dx = -22; dx <= 22; dx++) {
			int d2 = dx * dx + dy * dy;
			if (d2 >= 19 * 19 && d2 <= 22 * 22) {
				int active = (quad == 0 && dx >= 0 && dy <= 0) ||
					     (quad == 1 && dx >= 0 && dy >= 0) ||
					     (quad == 2 && dx <= 0 && dy >= 0) ||
					     (quad == 3 && dx <= 0 && dy <= 0);
				fill_rect(fb, cx + dx, cy + dy, 1, 1, active ? arc : track);
			}
		}
	}
}

static void render_transition_screen(struct drm_fb *fb, const char *line1,
				     const char *line2, const char *sub, int frame)
{
	const uint32_t bg = 0x0d1117;
	const uint32_t fg = 0xe6edf3;
	const uint32_t dim = 0x94a3b8;

	fill_rect(fb, 0, 0, (int)fb->w, (int)fb->h, bg);
	draw_status_bar(fb, "Recovery");
	draw_spinner_ring(fb, (int)fb->w / 2, 128, frame);
	if (line1 && line1[0])
		draw_text_title(fb, ((int)fb->w - text_width_title(line1)) / 2, 174, line1, fg);
	if (line2 && line2[0])
		draw_text_title(fb, ((int)fb->w - text_width_title(line2)) / 2, 194, line2, fg);
	if (sub && sub[0])
		draw_text_small(fb, ((int)fb->w - text_width_small(sub)) / 2,
				(line2 && line2[0]) ? 218 : 198, sub, dim);
	drm_flush(fb);
}

/* The title font enlarged, smoothed between its pixels. */
static void draw_big(struct drm_fb *fb, int x, int y, const char *s, uint32_t fg, int scale)
{
	static uint32_t pix[100 * 24];
	struct drm_fb small = { .fd = -1, .w = 100, .h = 24, .pitch = 400, .pix = pix };
	int w = text_width_title(s) * scale;

	memset(pix, 0, sizeof(pix));
	draw_text_title(&small, 0, 0, s, 0xffffff);
	for (int j = 0; j < 23 * scale; j++) {
		for (int i = 0; i < w && i < 99 * scale; i++) {
			const uint32_t *p = &pix[j / scale * 100 + i / scale];
			int fx = i % scale, fy = j % scale, px = x + i, py = y + j;
			int a = ((int)(p[0] & 255) * (scale - fx) + (int)(p[1] & 255) * fx) * (scale - fy) +
				((int)(p[100] & 255) * (scale - fx) + (int)(p[101] & 255) * fx) * fy;
			uint32_t *at, r = 0;

			a /= scale * scale;
			if (!a || px < 0 || py < 0 || px >= (int)fb->w || py >= (int)fb->h)
				continue;
			at = &fb->pix[py * (int)(fb->pitch / 4) + px];
			for (int sh = 0; sh <= 16; sh += 8)
				r |= (uint32_t)(((int)((fg >> sh) & 255) * a + (int)((*at >> sh) & 255) * (255 - a)) / 255) << sh;
			*at = r;
		}
	}
}

static void minutes(char *out, size_t size, const char *prefix, int min)
{
	if (min >= 60)
		snprintf(out, size, "%s%d h %02d min", prefix, min / 60, min % 60);
	else
		snprintf(out, size, "%s%d min", prefix, min);
}

static void render_battery_screen(struct drm_fb *fb, const struct charge_view *v, const struct charge_history *h)
{
	enum { INTO, BATTERY, USB, TEMP, TIME, TO_FULL, KILL, ROWS };
	const char *names[ROWS] = {
		"Into battery", "Battery", "USB input", "Temperature", "Charging for", "To full, about", "Kill switch"
	};
	const uint32_t bg = 0x0d1117, card = 0x161b22, fg = 0xe6edf3, dim = 0x94a3b8, red = 0xf85149;
	int active = charge_is(v, "charging") || charge_is(v, "topping_off");
	int temp = abs(v->temp_0p1c), n = h->n, j = 0;
	uint32_t color;
	const char *label = charge_label(v, h->no_current, &color);
	char val[ROWS][40], pct[16] = "--";

	fill_rect(fb, 0, 0, (int)fb->w, (int)fb->h, bg);
	draw_text(fb, 10, 4, "Battery", fg, 1);
	if (v->fresh && strcmp(v->source, "none")) {
		const char *s = !strcmp(v->source, "computer") ? "Computer" : !strcmp(v->source, "charger") ? "Charger" : "USB";
		int x = 230 - text_width_small(s);

		draw_text_small(fb, x, 6, s, dim);
		draw_icon(fb, x - RECOVERY_ICON_SIZE - 4, 4, icon_usb, dim);
	}
	fill_rect(fb, 0, 25, (int)fb->w, 1, 0x262c36);

	draw_round_rect(fb, 10, 30, 220, 59, card);
	if (v->fresh)
		snprintf(pct, sizeof(pct), "%d%%", v->pct);
	draw_big(fb, 18, 33, pct, fg, 2);
	draw_text(fb, 222 - text_width(label), 46, label, color, 1);
	fill_rect(fb, 18, 79, 204, 5, 0x212836);
	if (v->fresh)
		fill_rect(fb, 18, 79, v->pct * 204 / 100, 5, color);

	for (int i = 0; i < ROWS; i++)
		snprintf(val[i], sizeof(val[i]), "--");
	if (v->fresh) {
		snprintf(val[INTO], sizeof(val[0]), "%+d mA", h->seen ? h->avg_ma : v->gauge_ua / 1000);
		snprintf(val[BATTERY], sizeof(val[0]), "%d.%02d V", v->vbat_uv / 1000000, v->vbat_uv / 10000 % 100);
		if (v->usb_uv)
			snprintf(val[USB], sizeof(val[0]), "%d.%02d V", v->usb_uv / 1000000, v->usb_uv / 10000 % 100);
		snprintf(val[TEMP], sizeof(val[0]), "%s%d.%d C", v->temp_0p1c < 0 ? "-" : "", temp / 10, temp % 10);
		if (h->no_current) {
			names[TIME] = "No current for";
			minutes(val[TIME], sizeof(val[0]), "", h->no_current * CHARGE_SAMPLE_SEC / 60);
		} else if (v->charge_sec) {
			minutes(val[TIME], sizeof(val[0]), "", v->charge_sec / 60);
		}
		if (charge_is(v, "full"))
			names[TIME] = "Charged in";
		if (active && !h->no_current && h->to_full_min >= 0)
			minutes(val[TO_FULL], sizeof(val[0]), "", h->to_full_min < 5 ? 5 : (h->to_full_min + 4) / 5 * 5);
		snprintf(val[KILL], sizeof(val[0]), "%s", v->killed ? "Tripped" : "Clear");
		if (v->killed) {
			names[TO_FULL] = "Reason";
			snprintf(val[TO_FULL], sizeof(val[0]), "%s",
				 !strcmp(v->reason, "kept_from_before_restart") ? "before restart" : v->reason);
			for (char *c = val[TO_FULL]; *c; c++)
				if (*c == '_')
					*c = ' ';
		}
	}
	for (int i = 0, y = 94; i < ROWS; i++, y += 16) {
		draw_text_small(fb, 14, y, names[i], dim);
		draw_mono_text(fb, 226 - text_width_font(recovery_mono_glyphs, val[i]), y - 1, val[i],
			       i == KILL && v->killed ? red : fg);
	}

	draw_round_rect(fb, 10, 209, 220, 82, card);
	draw_text_small(fb, 16, 211, "Level", dim);
	if (n >= 2) {
		int first = h->level[0].up, span = h->level[n - 1].up - first, prev = 0;

		minutes(val[0], sizeof(val[0]), "Last ", span / 60);
		draw_text_small(fb, 224 - text_width_small(val[0]), 211, val[0], dim);
		for (int i = 0; i < 212; i++) {
			int at = first + (int)((long long)span * i / 211), y;

			while (j + 1 < n && h->level[j + 1].up <= at)
				j++;
			y = 285 - h->level[j].pct * 55 / 100;
			if (i)
				fill_rect(fb, 14 + i, y < prev ? y : prev, 1, abs(y - prev) + 2, 0x3fb950);
			prev = y;
		}
	}
	draw_footer(fb, "<- Back", NULL);
	drm_flush(fb);
}

static void render_device_screen(struct drm_fb *fb, const struct ui_device_info *d)
{
	const uint32_t bg = 0x0d1117;
	const uint32_t card = 0x161b22;
	const uint32_t fg = 0xe6edf3;
	const uint32_t dim = 0x94a3b8;
	const uint32_t div = 0x262c36;

	fill_rect(fb, 0, 0, (int)fb->w, (int)fb->h, bg);
	draw_status_bar(fb, "Device info");

	/* Header card */
	draw_round_rect(fb, 10, 34, 220, 44, card);
	draw_icon(fb, 20, 48, icon_info, fg);
	draw_text_title(fb, 44, 40, "Vortex V3", fg);
	draw_text_small(fb, 44, 59, "MediaTek MT6739", dim);

	/* Structured rows with section icons */
	int y = 90;
	const char *t[4] = { "Processor", "Linux kernel", "Storage", "Boot environment" };
	const char *l[4] = { "4 x Cortex-A53", d->kernel_rel, "eMMC userdata", d->slot };
	const char *r[4] = { "aarch64", d->kernel_build, "mmcblk0p45", d->boot_mode };
	const uint8_t *icons[4] = { icon_wrench, icon_file_text, icon_hard_drive, icon_rotate_cw };

	for (int i = 0; i < 4; i++) {
		draw_icon(fb, 12, y, icons[i], dim);
		draw_text(fb, 34, y, t[i], fg, 1);
		draw_text_small(fb, 34, y + 18, l[i], dim);
		draw_mono_text(fb, 226 - text_width_font(recovery_mono_glyphs, r[i]), y + 17, r[i], fg);
		y += 46;
		if (i < 3)
			fill_rect(fb, 14, y - 8, 212, 1, div);
	}

	draw_footer(fb, "<- Back", NULL);
	drm_flush(fb);
}

static void render_storage_screen(struct drm_fb *fb, const struct ui_fs_info *f,
				  int usb_mass_on, int sel)
{
	const uint32_t bg = 0x0d1117;
	const uint32_t card = 0x161b22;
	const uint32_t fg = 0xe6edf3;
	const uint32_t dim = 0x94a3b8;
	const uint32_t green = 0x3fb950;
	const uint32_t amber = 0xd29922;
	const uint32_t blue = 0x2563eb;

	fill_rect(fb, 0, 0, (int)fb->w, (int)fb->h, bg);
	draw_status_bar(fb, "Storage");

	/* Internal storage card */
	draw_round_rect(fb, 10, 32, 220, 50, card);
	draw_icon(fb, 18, 40, icon_hard_drive, dim);
	draw_text(fb, 40, 36, "Internal storage", fg, 1);
	draw_mono_text(fb, 40, 52, "/dev/mmcblk0p45", dim);
	draw_text_small(fb, 40, 66, "ext4 - RO", dim);
	const char *es = usb_mass_on ? "USB Export" : (f->emmc_mounted ? "Mounted" : "Unmounted");
	draw_text_small(fb, 222 - text_width_small(es), 66, es,
			usb_mass_on ? amber : (f->emmc_mounted ? 0x60a5fa : green));

	/* microSD card */
	draw_round_rect(fb, 10, 88, 220, 50, card);
	draw_icon(fb, 18, 96, icon_hard_drive, dim);
	draw_text(fb, 40, 92, "microSD card", fg, 1);
	draw_mono_text(fb, 40, 108, f->sd_present ? f->sd_desc : "Not inserted", dim);
	draw_text_small(fb, 40, 122, f->sd_present ? "ext4 - RO" : "none", dim);
	const char *ss = !f->sd_present ? "Absent" : (f->sd_mounted ? "Mounted" : "Unmounted");
	draw_text_small(fb, 222 - text_width_small(ss), 122, ss,
			!f->sd_present ? dim : (f->sd_mounted ? 0x60a5fa : green));

	/* Ownership notice */
	draw_text_small(fb, 14, 146, usb_mass_on ? "Locked while USB export active" : "Exclusive storage ownership",
			usb_mass_on ? amber : dim);

	/* Action buttons */
	const char *b0 = f->emmc_mounted ? "Unmount internal storage" : "Mount internal (RO)";
	const char *b1 = f->sd_mounted ? "Unmount microSD card" : "Mount microSD (RO)";
	const char *btns[3] = { b0, b1, "View storage log" };
	int disabled[3] = { usb_mass_on, usb_mass_on || !f->sd_present, 0 };
	for (int i = 0; i < 3; i++) {
		int y = 168 + i * 34;
		if (sel == i)
			draw_round_rect(fb, 10, y, 220, 28, disabled[i] ? 0x1e293b : blue);
		draw_icon(fb, 18, y + 6, (i == 2) ? icon_file_text : icon_hard_drive,
			  disabled[i] ? 0x64748b : fg);
		draw_text(fb, 40, y + 6, btns[i], disabled[i] ? 0x64748b : fg, 1);
	}

	draw_footer(fb, "<- Back", "OK Select");
	drm_flush(fb);
}

static void render_fs_diag_screen(struct drm_fb *fb, const struct ui_fs_info *f, int sel)
{
	const uint32_t bg = 0x0d1117;
	const uint32_t card = 0x161b22;
	const uint32_t fg = 0xe6edf3;
	const uint32_t dim = 0x94a3b8;
	const uint32_t green = 0x3fb950;
	const uint32_t blue = 0x2563eb;

	fill_rect(fb, 0, 0, (int)fb->w, (int)fb->h, bg);
	draw_status_bar(fb, "Filesystem");

	/* Internal storage card */
	draw_round_rect(fb, 10, 32, 220, 50, card);
	draw_icon(fb, 18, 40, icon_hard_drive, dim);
	draw_text(fb, 40, 36, "Internal storage", fg, 1);
	draw_mono_text(fb, 40, 52, "/dev/mmcblk0p45", dim);
	draw_text_small(fb, 40, 66, "ext4", dim);
	const char *es = f->emmc_mounted ? "Mounted" : "Unmounted";
	draw_text_small(fb, 222 - text_width_small(es), 66, es, f->emmc_mounted ? 0xd29922 : green);

	/* microSD card */
	draw_round_rect(fb, 10, 88, 220, 50, card);
	draw_icon(fb, 18, 96, icon_hard_drive, dim);
	draw_text(fb, 40, 92, "microSD card", fg, 1);
	draw_mono_text(fb, 40, 108, f->sd_present ? f->sd_desc : "Not inserted", dim);
	draw_text_small(fb, 40, 122, f->sd_present ? "ext4" : "none", dim);
	const char *ss = !f->sd_present ? "Absent" : (f->sd_mounted ? "Mounted" : "Unmounted");
	draw_text_small(fb, 222 - text_width_small(ss), 122, ss,
			!f->sd_present ? dim : (f->sd_mounted ? 0xd29922 : green));

	/* Read-only notice with checkmark */
	draw_checkmark(fb, 14, 150, 10, green);
	draw_text_small(fb, 30, 148, "Read-only diagnostics", green);
	draw_text_small(fb, 30, 162, "No repairs will be performed.", dim);

	/* Action buttons */
	const char *btns[2] = { "Check internal storage", "Check microSD card" };
	for (int i = 0; i < 2; i++) {
		int y = 186 + i * 32;
		if (sel == i)
			draw_round_rect(fb, 10, y, 220, 26, blue);
		draw_icon(fb, 18, y + 5, icon_wrench, fg);
		draw_text(fb, 40, y + 5, btns[i], fg, 1);
	}

	char lbuf[64];
	snprintf(lbuf, sizeof(lbuf), "Last check: %s", f->last_check[0] ? f->last_check : "Not performed");
	draw_text_small(fb, 14, 262, lbuf, dim);

	draw_footer(fb, "<- Back", "OK Select");
	drm_flush(fb);
}

static void render_fs_result_screen(struct drm_fb *fb, const struct ui_fs_result *r)
{
	const uint32_t bg = 0x0d1117;
	const uint32_t card = 0x161b22;
	const uint32_t fg = 0xe6edf3;
	const uint32_t dim = 0x94a3b8;
	const uint32_t green = 0x3fb950;
	const uint32_t red = 0xf85149;
	const uint32_t blue = 0x2563eb;
	int clean = (r->exit_code == 0);
	const char *hdr = clean ? "Filesystem clean" : "Filesystem issues";
	const char *passes[5] = {
		"Inodes and blocks",
		"Directory structure",
		"Directory connectivity",
		"Reference counts",
		"Group summary",
	};

	fill_rect(fb, 0, 0, (int)fb->w, (int)fb->h, bg);
	draw_status_bar(fb, "Filesystem");

	draw_filled_circle(fb, 120, 58, 19, clean ? 0x12261c : 0x2d1619);
	draw_circle_ring(fb, 120, 58, 16, 19, clean ? green : red);
	if (clean)
		draw_checkmark(fb, 113, 52, 14, green);
	else
		draw_text_title(fb, 120 - text_width_title("!") / 2, 49, "!", red);

	draw_text_title(fb, ((int)fb->w - text_width_title(hdr)) / 2, 86, hdr, fg);
	draw_mono_text(fb, ((int)fb->w - text_width_font(recovery_mono_glyphs, r->partition)) / 2,
		       108, r->partition, dim);

	draw_round_rect(fb, 10, 130, 220, 92, card);
	for (int i = 0; i < 5; i++) {
		int y = 136 + i * 17;
		if (r->pass_done[i])
			draw_checkmark(fb, 20, y + 2, 9, green);
		else
			fill_rect(fb, 22, y + 6, 6, 2, dim);
		draw_text_small(fb, 38, y, passes[i], fg);
	}

	draw_round_rect(fb, 10, 232, 220, 28, blue);
	draw_icon(fb, 20, 238, icon_file_text, fg);
	draw_text(fb, 42, 238, "View diagnostic log", fg, 1);

	char ebuf[48];
	snprintf(ebuf, sizeof(ebuf), "Exit code: %d - Read-only check", r->exit_code);
	draw_text_small(fb, ((int)fb->w - text_width_small(ebuf)) / 2, 270, ebuf, dim);

	draw_footer(fb, "<- Back", "OK Select");
	drm_flush(fb);
}

static void render_usb_tools_screen(struct drm_fb *fb, const struct ui_usb_info *u, int sel)
{
	const uint32_t bg = 0x0d1117;
	const uint32_t card = 0x161b22;
	const uint32_t fg = 0xe6edf3;
	const uint32_t dim = 0x94a3b8;
	const uint32_t green = 0x3fb950;
	const uint32_t amber = 0xd29922;
	const uint32_t blue = 0x2563eb;

	fill_rect(fb, 0, 0, (int)fb->w, (int)fb->h, bg);
	draw_status_bar(fb, "USB tools");

	/* Connection status card */
	draw_round_rect(fb, 10, 30, 220, 34, card);
	draw_icon(fb, 16, 39, icon_usb, fg);
	draw_text(fb, 38, 33, u->connected ? "USB connected" : "USB standby", fg, 1);
	draw_text_small(fb, 38, 49, "Recovery gadget", dim);
	draw_round_rect(fb, 214, 44, 6, 6, u->connected ? green : dim);

	/* 3 toggle rows with feature icons */
	const char *titles[3] = { "USB Ethernet / SSH", "USB serial", "Mass storage" };
	const char *subs[3] = { "172.16.42.1:22", "/dev/ttyGS0",
				u->rw_enabled ? "READ-WRITE export" : "Read-only export" };
	const uint8_t *icons[3] = { icon_usb, icon_file_text, icon_hard_drive };
	int states[3] = { u->ssh_on, u->serial_on, u->mass_on };
	for (int i = 0; i < 3; i++) {
		int y = 70 + i * 44;
		draw_round_rect(fb, 10, y, 220, 38, (sel == i) ? blue : card);
		draw_icon(fb, 16, y + 11, icons[i], fg);
		draw_text(fb, 38, y + 4, titles[i], fg, 1);
		draw_mono_text(fb, 38, y + 21, subs[i],
			       (i == 2 && u->rw_enabled) ? amber : ((sel == i) ? 0xdbeafe : dim));
		draw_toggle_switch(fb, 194, y + 11, states[i], 0);
	}

	/* Export target + Write protection rows */
	int ty = 204;
	draw_round_rect(fb, 10, ty, 220, 36, (sel == 3) ? blue : card);
	draw_icon(fb, 16, ty + 10, icon_hard_drive, fg);
	draw_text_small(fb, 38, ty + 4, "Export target", (sel == 3) ? 0xdbeafe : dim);
	draw_text(fb, 38, ty + 17, u->export_sd ? "microSD card" : "Internal storage", fg, 1);
	draw_text(fb, 214, ty + 11, ">", fg, 1);

	int wy = 246;
	draw_round_rect(fb, 10, wy, 220, 36, (sel == 4) ? blue : card);
	draw_lock_icon(fb, 18, wy + 12, u->rw_enabled ? amber : green);
	draw_text_small(fb, 38, wy + 4, "Write protection", (sel == 4) ? 0xdbeafe : dim);
	draw_text(fb, 38, wy + 17, u->rw_enabled ? "Disabled (RW)" : "Enabled (RO)",
		  u->rw_enabled ? amber : fg, 1);
	draw_toggle_switch(fb, 194, wy + 10, !u->rw_enabled, 0);

	draw_footer(fb, "<- Back", "OK Toggle");
	drm_flush(fb);
}

static void render_rw_warning_screen(struct drm_fb *fb, int sel)
{
	const uint32_t bg = 0x0d1117;
	const uint32_t card = 0x161b22;
	const uint32_t fg = 0xe6edf3;
	const uint32_t dim = 0x94a3b8;
	const uint32_t amber = 0xd29922;
	const uint32_t blue = 0x2563eb;
	const char *hdr = "Disable write protect?";
	const char *s1 = "Host PC will have direct write";
	const char *s2 = "access to raw storage blocks.";

	fill_rect(fb, 0, 0, (int)fb->w, (int)fb->h, bg);
	draw_status_bar(fb, "USB tools");
	draw_warning_triangle(fb, 120, 62, 18, amber);
	draw_text_title(fb, ((int)fb->w - text_width_title(hdr)) / 2, 94, hdr, fg);
	draw_text_small(fb, ((int)fb->w - text_width_small(s1)) / 2, 118, s1, dim);
	draw_text_small(fb, ((int)fb->w - text_width_small(s2)) / 2, 134, s2, dim);

	draw_round_rect(fb, 10, 156, 220, 34, card);
	draw_text_small(fb, 18, 167, "Corrupting ext4 may break boot.", amber);

	const char *opts[2] = { "Keep Read-Only (Safe)", "Enable Read-Write" };
	for (int i = 0; i < 2; i++) {
		int y = 204 + i * 34;
		if (sel == i)
			draw_round_rect(fb, 10, y, 220, 28, blue);
		draw_text(fb, 20, y + 6, opts[i], fg, 1);
	}
	draw_footer(fb, "<- Back", "OK Select");
	drm_flush(fb);
}

static void render_integrity_passed_screen(struct drm_fb *fb, const char *part, int sel)
{
	const uint32_t bg = 0x0d1117;
	const uint32_t card = 0x161b22;
	const uint32_t fg = 0xe6edf3;
	const uint32_t dim = 0x94a3b8;
	const uint32_t green = 0x3fb950;
	const uint32_t blue = 0x2563eb;
	const char *title = "Integrity check passed";
	const char *s1 = "No filesystem errors detected.";
	const char *s2 = "You may continue booting.";

	fill_rect(fb, 0, 0, (int)fb->w, (int)fb->h, bg);
	draw_status_bar(fb, "Recovery");
	draw_filled_circle(fb, 120, 58, 19, 0x12261c);
	draw_circle_ring(fb, 120, 58, 16, 19, green);
	draw_checkmark(fb, 113, 52, 14, green);
	draw_text_title(fb, ((int)fb->w - text_width_title(title)) / 2, 88, title, fg);
	draw_text_small(fb, ((int)fb->w - text_width_small(s1)) / 2, 110, s1, dim);
	draw_text_small(fb, ((int)fb->w - text_width_small(s2)) / 2, 124, s2, dim);

	draw_round_rect(fb, 10, 144, 220, 52, card);
	draw_text_small(fb, 18, 150, "Checked partition", dim);
	draw_mono_text(fb, 18, 164, part, fg);
	draw_text_small(fb, 18, 180, "ext4 - Clean - Read-only", green);

	const char *opts[2] = { "Continue booting Debian", "View diagnostic log" };
	const uint8_t *opt_icons[2] = { icon_rotate_cw, icon_file_text };
	for (int i = 0; i < 2; i++) {
		int y = 208 + i * 32;
		if (sel == i)
			draw_round_rect(fb, 10, y, 220, 26, blue);
		draw_icon(fb, 18, y + 5, opt_icons[i], fg);
		draw_text(fb, 40, y + 5, opts[i], fg, 1);
	}

	draw_footer(fb, "Up/Dn Navigate", "OK Select");
	drm_flush(fb);
}

static void render_fs_damage_screen(struct drm_fb *fb, const char *part, int sel)
{
	const uint32_t bg = 0x0d1117;
	const uint32_t card = 0x161b22;
	const uint32_t fg = 0xe6edf3;
	const uint32_t dim = 0x94a3b8;
	const uint32_t amber = 0xd29922;
	const uint32_t blue = 0x2563eb;
	const char *hdr = "Filesystem damage";
	const char *s1 = "Errors were detected on your";
	const char *s2 = "internal storage.";

	fill_rect(fb, 0, 0, (int)fb->w, (int)fb->h, bg);
	draw_status_bar(fb, "Recovery");
	draw_warning_triangle(fb, 120, 58, 18, amber);
	draw_text_title(fb, ((int)fb->w - text_width_title(hdr)) / 2, 86, hdr, fg);
	draw_text_small(fb, ((int)fb->w - text_width_small(s1)) / 2, 108, s1, dim);
	draw_text_small(fb, ((int)fb->w - text_width_small(s2)) / 2, 122, s2, dim);

	draw_round_rect(fb, 10, 140, 220, 46, card);
	draw_text_small(fb, 18, 146, "Affected partition", dim);
	draw_mono_text(fb, 18, 160, part, fg);
	draw_text_small(fb, 222 - text_width_small("Errors detected"), 171, "Errors detected", amber);

	const char *opts[3] = {
		"View diagnostic log",
		"Attempt filesystem repair",
		"Continue booting Debian",
	};
	const uint8_t *icons[3] = { icon_file_text, icon_wrench, icon_rotate_cw };
	for (int i = 0; i < 3; i++) {
		int y = 196 + i * 32;
		if (sel == i)
			draw_round_rect(fb, 10, y, 220, 26, blue);
		draw_icon(fb, 18, y + 5, icons[i], fg);
		draw_text(fb, 40, y + 5, opts[i], fg, 1);
	}
	draw_footer(fb, "Up/Dn Navigate", "OK Select");
	drm_flush(fb);
}

static void render_fs_repair_confirm_screen(struct drm_fb *fb, int sel)
{
	const uint32_t bg = 0x0d1117;
	const uint32_t card = 0x1c1914;
	const uint32_t fg = 0xe6edf3;
	const uint32_t dim = 0x94a3b8;
	const uint32_t amber = 0xd29922;
	const uint32_t blue = 0x2563eb;
	const char *hdr = "Attempt repair?";
	const char *s1 = "Repairing the filesystem will";
	const char *s2 = "modify your internal storage.";

	fill_rect(fb, 0, 0, (int)fb->w, (int)fb->h, bg);
	draw_status_bar(fb, "Recovery");
	draw_warning_triangle(fb, 120, 58, 18, amber);
	draw_text_title(fb, ((int)fb->w - text_width_title(hdr)) / 2, 88, hdr, fg);
	draw_text_small(fb, ((int)fb->w - text_width_small(s1)) / 2, 112, s1, dim);
	draw_text_small(fb, ((int)fb->w - text_width_small(s2)) / 2, 126, s2, dim);

	draw_round_rect(fb, 10, 146, 220, 60, card);
	draw_text_small(fb, 18, 154, "Back up important data first.", amber);
	draw_text_small(fb, 18, 172, "Damaged files may be lost", fg);
	draw_text_small(fb, 18, 186, "during repair.", fg);

	const char *opts[2] = { "Cancel", "Attempt repair" };
	for (int i = 0; i < 2; i++) {
		int y = 214 + i * 34;
		if (sel == i)
			draw_round_rect(fb, 10, y, 220, 28, blue);
		if (i == 0) {
			/* Crisp X icon */
			draw_line_thick(fb, 19, y + 9, 29, y + 19, 2, fg);
			draw_line_thick(fb, 29, y + 9, 19, y + 19, 2, fg);
		} else {
			draw_checkmark(fb, 19, y + 9, 11, (sel == i) ? fg : amber);
		}
		draw_text(fb, 38, y + 6, opts[i], fg, 1);
	}
	draw_footer(fb, "Up/Dn Navigate", "OK Select");
	drm_flush(fb);
}

#endif /* _VORTEX_RECOVERY_SCREENS_H_ */
