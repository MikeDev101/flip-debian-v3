/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * Vortex V3 Native Recovery Graphical UI (standalone static C, zero external libs).
 * Uses direct Linux DRM/KMS dumb-buffer ioctls + /dev/input/event* keypad input
 * and delegates all storage/power operations to /bin/vortex-recovery.
 */
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/input.h>
#include <linux/reboot.h>
#include <poll.h>
#include <stdint.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/syscall.h>
#include <sys/utsname.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#include <drm/drm.h>
#include <drm/drm_mode.h>
#include "vortex-recovery-icons.h"
#include "vortex-recovery-font.h"

/* Minimal 5x7 uppercase/lowercase/digit/symbol bitmap font (ASCII 32..126). */
static const uint8_t font5x7[95][5] = {
	{0x00,0x00,0x00,0x00,0x00}, {0x00,0x00,0x5f,0x00,0x00}, {0x00,0x07,0x00,0x07,0x00},
	{0x14,0x7f,0x14,0x7f,0x14}, {0x24,0x2a,0x7f,0x2a,0x12}, {0x23,0x13,0x08,0x64,0x62},
	{0x36,0x49,0x55,0x22,0x50}, {0x00,0x05,0x03,0x00,0x00}, {0x00,0x1c,0x22,0x41,0x00},
	{0x00,0x41,0x22,0x1c,0x00}, {0x14,0x08,0x3e,0x08,0x14}, {0x08,0x08,0x3e,0x08,0x08},
	{0x00,0x50,0x30,0x00,0x00}, {0x08,0x08,0x08,0x08,0x08}, {0x00,0x60,0x60,0x00,0x00},
	{0x20,0x10,0x08,0x04,0x02}, {0x3e,0x51,0x49,0x45,0x3e}, {0x00,0x42,0x7f,0x40,0x00},
	{0x42,0x61,0x51,0x49,0x46}, {0x21,0x41,0x45,0x4b,0x31}, {0x18,0x14,0x12,0x7f,0x10},
	{0x27,0x45,0x45,0x45,0x39}, {0x3c,0x4a,0x49,0x49,0x30}, {0x01,0x71,0x09,0x05,0x03},
	{0x36,0x49,0x49,0x49,0x36}, {0x06,0x49,0x49,0x29,0x1e}, {0x00,0x36,0x36,0x00,0x00},
	{0x00,0x56,0x36,0x00,0x00}, {0x08,0x14,0x22,0x41,0x00}, {0x14,0x14,0x14,0x14,0x14},
	{0x00,0x41,0x22,0x14,0x08}, {0x02,0x01,0x51,0x09,0x06}, {0x32,0x49,0x79,0x41,0x3e},
	{0x7e,0x11,0x11,0x11,0x7e}, {0x7f,0x49,0x49,0x49,0x36}, {0x3e,0x41,0x41,0x41,0x22},
	{0x7f,0x41,0x41,0x22,0x1c}, {0x7f,0x49,0x49,0x49,0x41}, {0x7f,0x09,0x09,0x09,0x01},
	{0x3e,0x41,0x49,0x49,0x7a}, {0x7f,0x08,0x08,0x08,0x7f}, {0x00,0x41,0x7f,0x41,0x00},
	{0x20,0x40,0x41,0x3f,0x01}, {0x7f,0x08,0x14,0x22,0x41}, {0x7f,0x40,0x40,0x40,0x40},
	{0x7f,0x02,0x0c,0x02,0x7f}, {0x7f,0x04,0x08,0x10,0x7f}, {0x3e,0x41,0x41,0x41,0x3e},
	{0x7f,0x09,0x09,0x09,0x06}, {0x3e,0x41,0x51,0x21,0x5e}, {0x7f,0x09,0x19,0x29,0x46},
	{0x46,0x49,0x49,0x49,0x31}, {0x01,0x01,0x7f,0x01,0x01}, {0x3f,0x40,0x40,0x40,0x3f},
	{0x1f,0x20,0x40,0x20,0x1f}, {0x3f,0x40,0x38,0x40,0x3f}, {0x63,0x14,0x08,0x14,0x63},
	{0x07,0x08,0x70,0x08,0x07}, {0x61,0x51,0x49,0x45,0x43}, {0x00,0x7f,0x41,0x41,0x00},
	{0x02,0x04,0x08,0x10,0x20}, {0x00,0x41,0x41,0x7f,0x00}, {0x04,0x02,0x01,0x02,0x04},
	{0x40,0x40,0x40,0x40,0x40}, {0x00,0x01,0x02,0x04,0x00}, {0x20,0x54,0x54,0x54,0x78},
	{0x7f,0x48,0x44,0x44,0x38}, {0x38,0x44,0x44,0x44,0x20}, {0x38,0x44,0x44,0x48,0x7f},
	{0x38,0x54,0x54,0x54,0x18}, {0x08,0x7e,0x09,0x01,0x02}, {0x0c,0x52,0x52,0x52,0x3e},
	{0x7f,0x08,0x04,0x04,0x78}, {0x00,0x44,0x7d,0x40,0x00}, {0x20,0x40,0x44,0x3d,0x00},
	{0x7f,0x10,0x28,0x44,0x00}, {0x00,0x41,0x7f,0x40,0x00}, {0x7c,0x04,0x18,0x04,0x78},
	{0x7c,0x08,0x04,0x04,0x78}, {0x38,0x44,0x44,0x44,0x38}, {0x7c,0x14,0x14,0x14,0x08},
	{0x08,0x14,0x14,0x18,0x7c}, {0x7c,0x08,0x04,0x04,0x08}, {0x48,0x54,0x54,0x54,0x20},
	{0x04,0x3f,0x44,0x40,0x20}, {0x3c,0x40,0x40,0x20,0x7c}, {0x1c,0x20,0x40,0x20,0x1c},
	{0x3c,0x40,0x30,0x40,0x3c}, {0x44,0x28,0x10,0x28,0x44}, {0x0c,0x50,0x50,0x50,0x3c},
	{0x44,0x64,0x54,0x4c,0x44}, {0x00,0x08,0x36,0x41,0x00}, {0x00,0x00,0x7f,0x00,0x00},
	{0x00,0x41,0x36,0x08,0x00}, {0x08,0x04,0x08,0x10,0x08}
};

struct drm_fb {
	int fd;
	uint32_t conn_id, crtc_id, fb_id, handle;
	uint32_t w, h, pitch;
	uint64_t size;
	uint32_t *pix;
};

static int64_t now_ms(void)
{
	struct timespec ts;

	clock_gettime(CLOCK_MONOTONIC, &ts);
	return (int64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

static void set_backlight_dev(const char *name, int on)
{
	char p[96], m[96];
	int val = 0;

	snprintf(p, sizeof(p), "/sys/class/backlight/%s/brightness", name);
	snprintf(m, sizeof(m), "/sys/class/backlight/%s/max_brightness", name);
	if (on) {
		FILE *fm = fopen(m, "r");
		val = 128;
		if (fm) {
			if (fscanf(fm, "%d", &val) != 1 || val <= 0)
				val = 128;
			fclose(fm);
		}
	}
	FILE *fp = fopen(p, "w");
	if (fp) {
		fprintf(fp, "%d\n", val);
		fclose(fp);
	}
}

static void set_backlight(int on)
{
	set_backlight_dev("inner-lcd-backlight", on);
}

static void set_outer_backlight(int on)
{
	set_backlight_dev("outer-lcd-backlight", on);
}

static int drm_init(struct drm_fb *fb, const char *dev)
{
	struct drm_mode_card_res res = { 0 };
	uint32_t conns[8] = { 0 }, crtcs[8] = { 0 };
	struct drm_mode_get_connector conn = { 0 };
	struct drm_mode_modeinfo modes[8] = { 0 };
	struct drm_mode_create_dumb creq = { 0 };
	struct drm_mode_map_dumb mreq = { 0 };
	struct drm_mode_fb_cmd fcmd = { 0 };
	struct drm_mode_crtc crtc = { 0 };

	memset(fb, 0, sizeof(*fb));
	fb->fd = open(dev, O_RDWR | O_CLOEXEC);
	if (fb->fd < 0)
		return -1;

	res.connector_id_ptr = (uint64_t)(uintptr_t)conns;
	res.count_connectors = 8;
	res.crtc_id_ptr = (uint64_t)(uintptr_t)crtcs;
	res.count_crtcs = 8;
	if (ioctl(fb->fd, DRM_IOCTL_MODE_GETRESOURCES, &res) < 0 ||
	    res.count_connectors == 0 || res.count_crtcs == 0)
		goto err;

	fb->conn_id = conns[0];
	fb->crtc_id = crtcs[0];
	conn.connector_id = fb->conn_id;
	/* First call with count_modes=0 forces kernel connector probe. */
	if (ioctl(fb->fd, DRM_IOCTL_MODE_GETCONNECTOR, &conn) < 0) {
		perror("GETCONNECTOR(probe)");
		goto err;
	}
	if (conn.count_modes == 0) {
		fprintf(stderr, "DRM: connector %u has 0 modes\n", fb->conn_id);
		goto err;
	}
	if (conn.count_modes > 8)
		conn.count_modes = 8;
	conn.modes_ptr = (uint64_t)(uintptr_t)modes;
	conn.count_props = 0;
	conn.count_encoders = 0;
	if (ioctl(fb->fd, DRM_IOCTL_MODE_GETCONNECTOR, &conn) < 0) {
		perror("GETCONNECTOR(modes)");
		goto err;
	}

	fb->w = modes[0].hdisplay;
	fb->h = modes[0].vdisplay;
	creq.width = fb->w;
	creq.height = fb->h;
	creq.bpp = 32;
	if (ioctl(fb->fd, DRM_IOCTL_MODE_CREATE_DUMB, &creq) < 0)
		goto err;

	fb->handle = creq.handle;
	fb->pitch = creq.pitch;
	fb->size = creq.size;

	fcmd.width = fb->w;
	fcmd.height = fb->h;
	fcmd.pitch = fb->pitch;
	fcmd.bpp = 32;
	fcmd.depth = 24;
	fcmd.handle = fb->handle;
	if (ioctl(fb->fd, DRM_IOCTL_MODE_ADDFB, &fcmd) < 0)
		goto err;
	fb->fb_id = fcmd.fb_id;

	mreq.handle = fb->handle;
	if (ioctl(fb->fd, DRM_IOCTL_MODE_MAP_DUMB, &mreq) < 0)
		goto err;
	fb->pix = mmap(NULL, fb->size, PROT_READ | PROT_WRITE, MAP_SHARED,
		       fb->fd, mreq.offset);
	if (fb->pix == MAP_FAILED)
		goto err;

	crtc.crtc_id = fb->crtc_id;
	crtc.fb_id = fb->fb_id;
	crtc.set_connectors_ptr = (uint64_t)(uintptr_t)&fb->conn_id;
	crtc.count_connectors = 1;
	crtc.mode = modes[0];
	crtc.mode_valid = 1;
	if (ioctl(fb->fd, DRM_IOCTL_MODE_SETCRTC, &crtc) < 0)
		goto err;

	return 0;
err:
	if (fb->fd >= 0)
		close(fb->fd);
	return -1;
}

static void drm_flush(struct drm_fb *fb)
{
	if (fb->fd < 0)
		return;
	struct drm_clip_rect clip = { 0, 0, (uint16_t)fb->w, (uint16_t)fb->h };
	struct drm_mode_fb_dirty_cmd dirty = {
		.fb_id = fb->fb_id,
		.num_clips = 1,
		.clips_ptr = (uint64_t)(uintptr_t)&clip,
	};
	ioctl(fb->fd, DRM_IOCTL_MODE_DIRTYFB, &dirty);
}

static void fill_rect(struct drm_fb *fb, int x, int y, int w, int h, uint32_t c)
{
	uint32_t stride = fb->pitch / 4;
	for (int j = y; j < y + h; j++) {
		if (j < 0 || j >= (int)fb->h) continue;
		for (int i = x; i < x + w; i++) {
			if (i < 0 || i >= (int)fb->w) continue;
			fb->pix[j * stride + i] = c;
		}
	}
}

static int text_width_font(const struct recovery_glyph *glyphs, const char *s)
{
	int w = 0;

	for (; *s; s++) {
		int ch = (unsigned char)*s;
		if (ch < 32 || ch > 126) ch = '?';
		w += glyphs[ch - 32].adv;
	}
	return w;
}

static int text_width(const char *s)
{
	return text_width_font(recovery_ui_glyphs, s);
}

static int text_width_title(const char *s)
{
	return text_width_font(recovery_title_glyphs, s);
}

static int text_width_small(const char *s)
{
	return text_width_font(recovery_small_glyphs, s);
}

static void draw_text_font(struct drm_fb *fb, int x, int y, const char *s,
			   uint32_t fg, const struct recovery_glyph *glyphs,
			   const uint8_t *alpha_buf)
{
	uint32_t stride = fb->pitch / 4;
	uint32_t fr = (fg >> 16) & 0xff, fg_c = (fg >> 8) & 0xff, fb_c = fg & 0xff;

	for (; *s; s++) {
		int ch = (unsigned char)*s;
		if (ch < 32 || ch > 126) ch = '?';
		const struct recovery_glyph *g = &glyphs[ch - 32];
		const uint8_t *alpha = &alpha_buf[g->off];

		for (int row = 0; row < g->h; row++) {
			int py = y + g->yoff + row;
			if (py < 0 || py >= (int)fb->h)
				continue;
			for (int col = 0; col < g->w; col++) {
				int px = x + g->xoff + col;
				uint8_t a = alpha[row * g->w + col];
				if (px < 0 || px >= (int)fb->w || a == 0)
					continue;
				if (a == 255) {
					fb->pix[py * stride + px] = fg;
				} else {
					uint32_t bg = fb->pix[py * stride + px];
					uint32_t br = (bg >> 16) & 0xff, bg_c = (bg >> 8) & 0xff, bb = bg & 0xff;
					uint32_t r = (fr * a + br * (255 - a)) / 255;
					uint32_t gr = (fg_c * a + bg_c * (255 - a)) / 255;
					uint32_t b = (fb_c * a + bb * (255 - a)) / 255;
					fb->pix[py * stride + px] = (r << 16) | (gr << 8) | b;
				}
			}
		}
		x += g->adv;
	}
}

static void draw_text(struct drm_fb *fb, int x, int y, const char *s, uint32_t fg, int unused_scale)
{
	(void)unused_scale;
	draw_text_font(fb, x, y, s, fg, recovery_ui_glyphs, recovery_ui_alpha);
}

static void draw_mono_text(struct drm_fb *fb, int x, int y, const char *s, uint32_t fg)
{
	draw_text_font(fb, x, y, s, fg, recovery_mono_glyphs, recovery_mono_alpha);
}

static void draw_text_title(struct drm_fb *fb, int x, int y, const char *s, uint32_t fg)
{
	draw_text_font(fb, x, y, s, fg, recovery_title_glyphs, recovery_title_alpha);
}

static void draw_text_small(struct drm_fb *fb, int x, int y, const char *s, uint32_t fg)
{
	draw_text_font(fb, x, y, s, fg, recovery_small_glyphs, recovery_small_alpha);
}

static int read_sysfs_int(const char *path, int *out)
{
	FILE *f = fopen(path, "r");
	int v;

	if (!f)
		return -1;
	if (fscanf(f, "%d", &v) != 1) {
		fclose(f);
		return -1;
	}
	fclose(f);
	*out = v;
	return 0;
}

static int g_sim_telemetry = 0;
static int g_sim_pct = 69;
static int g_sim_mw = -310;
static int g_sim_charging = 0;

static int read_battery_pct(void)
{
	int v = -1;

	if (g_sim_telemetry)
		return g_sim_pct;
	if (read_sysfs_int("/sys/class/power_supply/battery/capacity", &v) < 0)
		return -1;
	return (v >= 0 && v <= 100) ? v : -1;
}

/* Returns 0 on success with power in milliwatts (negative=discharging, positive=charging). */
static int read_battery_mw(int *out_mw)
{
	int uv = 0, ua = 0;

	if (g_sim_telemetry) {
		*out_mw = g_sim_mw;
		return 0;
	}
	if (read_sysfs_int("/sys/class/power_supply/battery/voltage_now", &uv) < 0 ||
	    read_sysfs_int("/sys/class/power_supply/battery/current_now", &ua) < 0)
		return -1;
	*out_mw = (int)(((int64_t)uv * (int64_t)ua) / 1000000000LL);
	return 0;
}

static void draw_icon(struct drm_fb *fb, int x, int y, const uint8_t *mask, uint32_t fg)
{
	uint32_t stride = fb->pitch / 4;
	uint32_t fr = (fg >> 16) & 0xff, fg_c = (fg >> 8) & 0xff, fb_c = fg & 0xff;

	for (int j = 0; j < RECOVERY_ICON_SIZE; j++) {
		int py = y + j;
		if (py < 0 || py >= (int)fb->h)
			continue;
		for (int i = 0; i < RECOVERY_ICON_SIZE; i++) {
			int px = x + i;
			uint8_t a = mask[j * RECOVERY_ICON_SIZE + i];
			if (px < 0 || px >= (int)fb->w || a == 0)
				continue;
			if (a == 255) {
				fb->pix[py * stride + px] = fg;
			} else {
				uint32_t bg = fb->pix[py * stride + px];
				uint32_t br = (bg >> 16) & 0xff, bg_c = (bg >> 8) & 0xff, bb = bg & 0xff;
				uint32_t r = (fr * a + br * (255 - a)) / 255;
				uint32_t g = (fg_c * a + bg_c * (255 - a)) / 255;
				uint32_t b = (fb_c * a + bb * (255 - a)) / 255;
				fb->pix[py * stride + px] = (r << 16) | (g << 8) | b;
			}
		}
	}
}

static int is_battery_charging(void)
{
	char s[32] = { 0 };
	if (g_sim_telemetry)
		return g_sim_charging;
	FILE *f = fopen("/sys/class/power_supply/battery/status", "r");

	if (!f)
		return 0;
	if (!fgets(s, sizeof(s), f))
		s[0] = '\0';
	fclose(f);
	return strncmp(s, "Charging", 8) == 0;
}

static const uint8_t *menu_icons[9] = {
	icon_rotate_cw,
	icon_info,
	icon_battery,
	icon_hard_drive,
	icon_usb,
	icon_wrench,
	icon_file_text,
	icon_refresh_cw,
	icon_power,
};

static const char *menu_items[] = {
	"Reboot into Debian",
	"Device information",
	"Battery information",
	"Storage management",
	"USB recovery tools",
	"Filesystem diagnostics",
	"Export diagnostic logs",
	"Reboot to bootloader",
	"Power off",
};
#define NUM_ITEMS 9

static void draw_round_rect(struct drm_fb *fb, int x, int y, int w, int h, uint32_t col);

static void render_menu(struct drm_fb *fb, int sel, const char *detail)
{
	const uint32_t bg = 0x0d1117;
	const uint32_t div = 0x262c36;
	const uint32_t fg = 0xe6edf3;
	const uint32_t white = 0xffffff;
	const uint32_t muted = 0x94a3b8;
	const uint32_t blue = 0x2563eb;
	const uint32_t chg_green = 0x86efac;
	char wbuf[24] = { 0 }, pbuf[16] = { 0 };
	int pct = read_battery_pct();
	int mw = 0, has_mw = (read_battery_mw(&mw) == 0);
	int charging = is_battery_charging();
	const uint8_t *bicon = charging ? icon_battery_charging :
		(pct >= 75 ? icon_battery_full :
		 (pct >= 25 ? icon_battery_medium : icon_battery_low));
	uint32_t bcol = charging ? chg_green : (pct >= 0 && pct < 20 ? 0xf85149 : fg);

	fill_rect(fb, 0, 0, (int)fb->w, (int)fb->h, bg);
	draw_text(fb, 10, 4, "Recovery", fg, 1);

	if (pct >= 0)
		snprintf(pbuf, sizeof(pbuf), "%d%%", pct);
	else
		snprintf(pbuf, sizeof(pbuf), "N/A");
	int px = (int)fb->w - text_width_small(pbuf) - 8;
	draw_text_small(fb, px, 6, pbuf, bcol);
	int ix = px - RECOVERY_ICON_SIZE - 4;
	draw_icon(fb, ix, 4, bicon, bcol);
	if (has_mw) {
		int amw = mw < 0 ? -mw : mw;
		char sign = mw < 0 ? '-' : '+';
		snprintf(wbuf, sizeof(wbuf), "%c%d.%02dW",
			 sign, amw / 1000, (amw % 1000) / 10);
		draw_text_small(fb, ix - text_width_small(wbuf) - 5, 6, wbuf, charging ? chg_green : muted);
	}
	fill_rect(fb, 0, 25, (int)fb->w, 1, div);

	if (detail && detail[0]) {
		int y = 32;
		const char *p = detail;
		while (*p && y < (int)fb->h - 30) {
			char line[34];
			int n = 0;
			while (p[n] && p[n] != '\n' && n < 30) n++;
			memcpy(line, p, (size_t)n);
			line[n] = '\0';
			draw_mono_text(fb, 10, y, line, fg);
			y += RECOVERY_MONO_LINE_H;
			p += n;
			if (*p == '\n') p++;
		}
		fill_rect(fb, 0, (int)fb->h - 24, (int)fb->w, 1, div);
		draw_text_small(fb, 10, (int)fb->h - 17, "<- Back", muted);
		draw_text_small(fb, (int)fb->w - text_width_small("OK Close") - 10,
				(int)fb->h - 17, "OK Close", muted);
		drm_flush(fb);
		return;
	}

	int avail = (int)fb->h - 24 - 28;
	int step = avail / NUM_ITEMS;
	int pill_h = step - 3;
	int y = 28 + (avail - step * NUM_ITEMS) / 2;
	for (int i = 0; i < NUM_ITEMS; i++) {
		int is_sel = (i == sel);
		if (is_sel)
			draw_round_rect(fb, 8, y, (int)fb->w - 16, pill_h, blue);
		draw_icon(fb, 14, y + (pill_h - RECOVERY_ICON_SIZE) / 2,
			  menu_icons[i], is_sel ? white : muted);
		draw_text(fb, 36, y + (pill_h - RECOVERY_FONT_LINE_H) / 2,
			  menu_items[i], is_sel ? white : fg, 1);
		y += step;
	}

	fill_rect(fb, 0, (int)fb->h - 24, (int)fb->w, 1, div);
	draw_text_small(fb, 10, (int)fb->h - 17, "Up/Dn Navigate", muted);
	draw_text_small(fb, (int)fb->w - text_width_small("OK Select") - 10,
			(int)fb->h - 17, "OK Select", muted);
	drm_flush(fb);
}

static void run_recovery(const char *subcmd, char *out, size_t outsz)
{
	int pfd[2];
	pid_t pid;
	size_t n = 0;
	int status = 0;

	if (pipe(pfd) < 0) {
		snprintf(out, outsz, "pipe() failed: %s", strerror(errno));
		return;
	}

	pid = fork();
	if (pid < 0) {
		close(pfd[0]);
		close(pfd[1]);
		snprintf(out, outsz, "fork() failed: %s", strerror(errno));
		return;
	}

	if (pid == 0) {
		char *argv[] = {
			"/bin/busybox", "sh", "/bin/vortex-recovery",
			(char *)subcmd, NULL
		};
		close(pfd[0]);
		dup2(pfd[1], STDOUT_FILENO);
		dup2(pfd[1], STDERR_FILENO);
		close(pfd[1]);
		execv("/bin/busybox", argv);
		_exit(127);
	}

	close(pfd[1]);
	while (n + 1 < outsz) {
		ssize_t r = read(pfd[0], out + n, outsz - 1 - n);
		if (r <= 0)
			break;
		n += (size_t)r;
	}
	close(pfd[0]);
	out[n] = '\0';
	waitpid(pid, &status, 0);

	if (n == 0) {
		int rc = WIFEXITED(status) ? WEXITSTATUS(status) : -1;
		snprintf(out, outsz, "Command '%s' exited with rc=%d", subcmd, rc);
	}
}

#include "vortex-charge-view.h"

static const char *g_outer_title = "Recovery";	/* "Charging" in charging-only mode */

static void render_outer_status(struct drm_fb *outer)
{
	const uint32_t bg = 0x10151c;
	const uint32_t fg = 0xe2e8f0;
	const uint32_t muted = 0x94a3b8;
	const uint32_t chg_green = 0x86efac;
	int pct = read_battery_pct();
	int mw = 0, has_mw = (read_battery_mw(&mw) == 0);
	int charging = is_battery_charging();
	const uint8_t *bicon = charging ? icon_battery_charging :
		(pct >= 75 ? icon_battery_full :
		 (pct >= 25 ? icon_battery_medium : icon_battery_low));
	uint32_t bcol = charging ? chg_green : (pct >= 0 && pct < 20 ? 0xf85149 : fg);
	char pbuf[24], wbuf[24];
	struct charge_view v;
	uint32_t scol;

	if (!outer->pix)
		return;
	fill_rect(outer, 0, 0, (int)outer->w, (int)outer->h, bg);
	draw_text(outer, ((int)outer->w - text_width(g_outer_title)) / 2, 12, g_outer_title, muted, 1);
	draw_icon(outer, ((int)outer->w - RECOVERY_ICON_SIZE) / 2, 36, bicon, bcol);
	if (pct >= 0)
		snprintf(pbuf, sizeof(pbuf), "%d%%", pct);
	else
		snprintf(pbuf, sizeof(pbuf), "N/A");
	draw_text(outer, ((int)outer->w - text_width(pbuf)) / 2, 58, pbuf, bcol, 1);
	if (has_mw) {
		int amw = mw < 0 ? -mw : mw;
		snprintf(wbuf, sizeof(wbuf), "%c%d.%02dW",
			 mw < 0 ? '-' : '+', amw / 1000, (amw % 1000) / 10);
		draw_text(outer, ((int)outer->w - text_width(wbuf)) / 2, 78, wbuf, bcol, 1);
	}
	charge_read(&v);
	const char *st = charge_label(&v, 0, &scol);
	draw_text(outer, ((int)outer->w - text_width(st)) / 2, 100, st, muted, 1);
	drm_flush(outer);
}

static void draw_round_rect(struct drm_fb *fb, int x, int y, int w, int h, uint32_t col)
{
	fill_rect(fb, x + 2, y, w - 4, h, col);
	fill_rect(fb, x, y + 2, w, h - 4, col);
	fill_rect(fb, x + 1, y + 1, w - 2, h - 2, col);
}

static void draw_circle_ring(struct drm_fb *fb, int cx, int cy, int r_in, int r_out, uint32_t col)
{
	for (int dy = -r_out; dy <= r_out; dy++) {
		for (int dx = -r_out; dx <= r_out; dx++) {
			int d2 = dx * dx + dy * dy;
			if (d2 >= r_in * r_in && d2 <= r_out * r_out)
				fill_rect(fb, cx + dx, cy + dy, 1, 1, col);
		}
	}
}

static void draw_status_bar(struct drm_fb *fb, const char *title)
{
	const uint32_t fg = 0xe6edf3;
	const uint32_t div = 0x262c36;
	const uint32_t muted = 0x94a3b8;
	const uint32_t chg_green = 0x86efac;
	char wbuf[24] = { 0 }, pbuf[16] = { 0 };
	int pct = read_battery_pct();
	int mw = 0, has_mw = (read_battery_mw(&mw) == 0);
	int charging = is_battery_charging();
	const uint8_t *bicon = charging ? icon_battery_charging :
		(pct >= 75 ? icon_battery_full :
		 (pct >= 25 ? icon_battery_medium : icon_battery_low));
	uint32_t bcol = charging ? chg_green : (pct >= 0 && pct < 20 ? 0xf85149 : fg);

	draw_text(fb, 10, 4, title, fg, 1);
	if (pct >= 0)
		snprintf(pbuf, sizeof(pbuf), "%d%%", pct);
	else
		snprintf(pbuf, sizeof(pbuf), "N/A");
	int px = (int)fb->w - text_width_small(pbuf) - 8;
	draw_text_small(fb, px, 6, pbuf, bcol);
	int ix = px - RECOVERY_ICON_SIZE - 4;
	draw_icon(fb, ix, 4, bicon, bcol);
	if (has_mw) {
		int amw = mw < 0 ? -mw : mw;
		char sign = mw < 0 ? '-' : '+';
		snprintf(wbuf, sizeof(wbuf), "%c%d.%02dW",
			 sign, amw / 1000, (amw % 1000) / 10);
		draw_text_small(fb, ix - text_width_small(wbuf) - 5, 6, wbuf, charging ? chg_green : muted);
	}
	fill_rect(fb, 0, 25, (int)fb->w, 1, div);
}

#include "vortex-recovery-screens.h"

static void render_splash(struct drm_fb *fb, int frame)
{
	render_transition_screen(fb, "Recovery starting...", NULL,
				 "Preparing recovery tools", frame);
}

static void render_low_battery(struct drm_fb *fb)
{
	const uint32_t bg = 0x0d1117;
	const uint32_t fg = 0xe6edf3;
	const uint32_t dim = 0x94a3b8;
	const uint32_t red = 0xf85149;
	const uint32_t green = 0x3fb950;
	int pct = read_battery_pct();
	int charging = is_battery_charging();
	char pbuf[16];
	const char *l1 = "The battery is very low.";
	const char *l2 = "Please wait.";
	const char *st = charging ? "Charging" : "Not charging";

	fill_rect(fb, 0, 0, (int)fb->w, (int)fb->h, bg);
	/* Red rounded battery outline + terminal + green bolt */
	draw_round_rect(fb, 80, 74, 74, 38, red);
	draw_round_rect(fb, 83, 77, 68, 32, bg);
	fill_rect(fb, 155, 85, 5, 16, red);
	/* Green lightning bolt only when actually charging */
	if (charging)
		draw_bolt(fb, 117, 93, green);
	snprintf(pbuf, sizeof(pbuf), "%d%%", pct >= 0 ? pct : 0);
	draw_text_title(fb, ((int)fb->w - text_width_title(pbuf)) / 2, 126, pbuf, fg);
	draw_text_title(fb, ((int)fb->w - text_width_title(l1)) / 2, 158, l1, fg);
	draw_text(fb, ((int)fb->w - text_width(l2)) / 2, 182, l2, dim, 1);
	draw_text(fb, ((int)fb->w - text_width(st)) / 2, 222, st, charging ? green : dim, 1);
	drm_flush(fb);
}

enum ui_screen {
	SCREEN_MENU = 0,
	SCREEN_BATTERY,
	SCREEN_DEVICE,
	SCREEN_STORAGE,
	SCREEN_FS_DIAG,
	SCREEN_FS_RESULT,
	SCREEN_USB_TOOLS,
	SCREEN_RW_WARN,
	SCREEN_LOG,
};

/* The level and the time to full need samples from all the time, whatever is on the display. */
static void sample_charge(struct charge_history *h)
{
	static int64_t next;
	struct charge_view v;
	struct timespec ts;

	clock_gettime(CLOCK_BOOTTIME, &ts);
	if (ts.tv_sec < next)
		return;
	next = ts.tv_sec + CHARGE_SAMPLE_SEC;
	charge_read(&v);
	charge_add(h, &v, (int)ts.tv_sec, (long long)ts.tv_sec * 1000 + ts.tv_nsec / 1000000);
}

static void collect_device_info(struct ui_device_info *d)
{
	struct utsname u;
	memset(d, 0, sizeof(*d));
	if (uname(&u) == 0) {
		snprintf(d->kernel_rel, sizeof(d->kernel_rel), "%.22s", u.release);
		const char *p = strchr(u.version, '#');
		if (p)
			snprintf(d->kernel_build, sizeof(d->kernel_build), "%.10s", p);
		else
			snprintf(d->kernel_build, sizeof(d->kernel_build), "SMP");
	}
	snprintf(d->slot, sizeof(d->slot), "Slot A");
	snprintf(d->boot_mode, sizeof(d->boot_mode), "Recovery");
}

static int path_is_mounted(const char *dev)
{
	FILE *f = fopen("/proc/mounts", "r");
	char line[256];
	int found = 0;
	if (!f)
		return 0;
	while (fgets(line, sizeof(line), f)) {
		if (strstr(line, dev)) {
			found = 1;
			break;
		}
	}
	fclose(f);
	return found;
}

static void collect_fs_info(struct ui_fs_info *fi, const char *last)
{
	memset(fi, 0, sizeof(*fi));
	fi->emmc_mounted = path_is_mounted("/dev/mmcblk0p45");
	fi->sd_present = (access("/dev/mmcblk1p1", F_OK) == 0);
	fi->sd_mounted = fi->sd_present && path_is_mounted("/dev/mmcblk1p1");
	snprintf(fi->sd_desc, sizeof(fi->sd_desc), "/dev/mmcblk1p1");
	snprintf(fi->last_check, sizeof(fi->last_check), "%s",
		 (last && last[0]) ? last : "Not performed");
}

static void collect_usb_info(struct ui_usb_info *ui, int export_sd, int rw_enabled)
{
	FILE *f;
	char buf[64] = { 0 };
	memset(ui, 0, sizeof(*ui));
	ui->connected = (access("/dev/ttyGS0", F_OK) == 0);
	ui->serial_on = ui->connected;
	ui->ssh_on = (system("pidof dropbear >/dev/null 2>&1") == 0);
	f = fopen("/config/usb_gadget/vortexdiag/functions/mass_storage.0/lun.0/file", "r");
	if (f) {
		if (fgets(buf, sizeof(buf), f) && buf[0] && buf[0] != '\n')
			ui->mass_on = 1;
		fclose(f);
	}
	ui->export_sd = export_sd;
	if (ui->mass_on) {
		int lun_ro = 1;
		read_sysfs_int("/config/usb_gadget/vortexdiag/functions/mass_storage.0/lun.0/ro", &lun_ro);
		ui->rw_enabled = (lun_ro == 0);
	} else {
		ui->rw_enabled = rw_enabled;
	}
}

static int run_e2fsck_ro(struct drm_fb *fb, const char *dev, const char *label,
			 struct ui_fs_result *res, char *logbuf, size_t logsz)
{
	int pfd[2];
	memset(res, 0, sizeof(*res));
	snprintf(res->partition, sizeof(res->partition), "%s", dev);
	if (pipe(pfd) < 0) {
		res->exit_code = -1;
		snprintf(logbuf, logsz, "Failed to create pipe for e2fsck");
		return -1;
	}
	pid_t pid = fork();
	if (pid == 0) {
		close(pfd[0]);
		dup2(pfd[1], STDOUT_FILENO);
		dup2(pfd[1], STDERR_FILENO);
		close(pfd[1]);
		execl("/sbin/e2fsck", "e2fsck", "-n", "-f", dev, (char *)NULL);
		_exit(127);
	}
	close(pfd[1]);
	if (pid < 0) {
		close(pfd[0]);
		res->exit_code = -1;
		snprintf(logbuf, logsz, "Failed to fork e2fsck");
		return -1;
	}
	fcntl(pfd[0], F_SETFL, O_NONBLOCK);
	size_t used = 0;
	int status = 0;
	int done = 0;
	for (int frame = 0; !done; frame++) {
		render_transition_screen(fb, "Checking", label, "Read-only e2fsck", frame);
		for (;;) {
			ssize_t n = (used + 1 < logsz) ?
				read(pfd[0], logbuf + used, logsz - 1 - used) : 0;
			if (n > 0)
				used += (size_t)n;
			else
				break;
		}
		if (waitpid(pid, &status, WNOHANG) == pid) {
			done = 1;
			for (;;) {
				ssize_t n = (used + 1 < logsz) ?
					read(pfd[0], logbuf + used, logsz - 1 - used) : 0;
				if (n > 0) used += (size_t)n;
				else break;
			}
			break;
		}
		usleep(160000);
	}
	close(pfd[0]);
	logbuf[used] = '\0';
	res->exit_code = WIFEXITED(status) ? WEXITSTATUS(status) : -1;
	if (strstr(logbuf, "Pass 1:")) res->pass_done[0] = 1;
	if (strstr(logbuf, "Pass 2:")) res->pass_done[1] = 1;
	if (strstr(logbuf, "Pass 3:")) res->pass_done[2] = 1;
	if (strstr(logbuf, "Pass 4:")) res->pass_done[3] = 1;
	if (strstr(logbuf, "Pass 5:")) res->pass_done[4] = 1;
	return res->exit_code;
}

static int run_transition_action(struct drm_fb *fb, const char *l1, const char *l2,
				 const char *cmd, char *errbuf, size_t errsz)
{
	pid_t pid = fork();
	if (pid == 0) {
		execl("/bin/sh", "sh", "-c", cmd, (char *)NULL);
		_exit(127);
	}
	if (pid < 0) {
		snprintf(errbuf, errsz, "Failed to start action");
		return -1;
	}
	int status = 0;
	for (int frame = 0; frame < 100; frame++) {
		render_transition_screen(fb, l1, l2, NULL, frame);
		pid_t r = waitpid(pid, &status, WNOHANG);
		if (r == pid) {
			if (WIFEXITED(status) && WEXITSTATUS(status) == 0)
				return 0;
			snprintf(errbuf, errsz, "Action failed (exit %d)",
				 WIFEXITED(status) ? WEXITSTATUS(status) : -1);
			return -1;
		}
		usleep(160000);
	}
	snprintf(errbuf, errsz, "Action timed out");
	return -1;
}

/* Opens every key and switch device. @lid_closed (may be NULL): the lid as it is now, before any event. */
static int open_inputs(struct pollfd *fds, int max, int *lid_closed)
{
	int n = 0;

	if (lid_closed)
		*lid_closed = 0;
	for (int i = 0; i < 8 && n < max; i++) {
		unsigned char sw[(SW_MAX + 7) / 8] = { 0 };
		char path[32];
		int fd;

		snprintf(path, sizeof(path), "/dev/input/event%d", i);
		fd = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC);
		if (fd < 0)
			continue;
		if (lid_closed && ioctl(fd, EVIOCGSW(sizeof(sw)), sw) >= 0 && (sw[SW_LID / 8] & (1 << (SW_LID % 8))))
			*lid_closed = 1;
		fds[n].fd = fd;
		fds[n++].events = POLLIN;
	}
	return n;
}

static int is_ok_key(int code)
{
	return code == KEY_ENTER || code == KEY_KPENTER || code == KEY_OK;
}

static int is_back_key(int code)
{
	return code == KEY_BACK || code == KEY_ESC || code == KEY_BACKSPACE;
}

#include "vortex-charger-mode.h"
#include "vortex-keypad-light.h"

static void write_ppm(const char *path, const struct drm_fb *fb)
{
	FILE *f = fopen(path, "wb");
	if (!f)
		return;
	fprintf(f, "P6\n%u %u\n255\n", fb->w, fb->h);
	for (uint32_t y = 0; y < fb->h; y++) {
		for (uint32_t x = 0; x < fb->w; x++) {
			uint32_t p = fb->pix[y * (fb->pitch / 4) + x];
			uint8_t rgb[3] = { (p >> 16) & 0xff, (p >> 8) & 0xff, p & 0xff };
			fwrite(rgb, 1, 3, f);
		}
	}
	fclose(f);
}

static volatile sig_atomic_t capture;

static void on_capture(int sig)
{
	(void)sig;
	capture = 1;
}

#include "vortex-restart-notice.h"

static const struct charge_view sim_unplugged = {
	.state = "no_usb", .source = "none", .reason = "none", .fresh = 1, .pct = 69,
	.gauge_ua = -77000, .vbat_uv = 4020000, .temp_0p1c = 215
};

/* The battery screen in the states worth looking at, with made-up numbers. */
static const struct charge_view sim_charging = {
	.state = "charging", .source = "usb", .fresh = 1, .pct = 46, .gauge_ua = 410000, .path_ua = 450000,
	.vbat_uv = 3842000, .usb_uv = 4950000, .temp_0p1c = 251, .charge_sec = 1260,
};
static const struct charge_view sim_very_low = {
	.state = "charging", .source = "usb", .fresh = 1, .pct = 2, .gauge_ua = 380000, .path_ua = 450000,
	.vbat_uv = 3610000, .usb_uv = 4900000, .temp_0p1c = 231, .charge_sec = 60,
};
static const struct charge_view sim_unplugged_low = {
	.state = "no_usb", .source = "none", .fresh = 1, .pct = 12, .gauge_ua = -95000,
	.vbat_uv = 3690000, .temp_0p1c = 240,
};

/* Charging-only screens for recovery-preview.sh, with made-up numbers. */
static void dump_charger(struct drm_fb *fb, const char *dir)
{
	struct charge_history h = { .to_full_min = 95, .seen = 1, .avg_ma = 412 };
	struct charge_history h0 = { .to_full_min = -1, .seen = 1, .avg_ma = 375 };
	char path[256];

	render_charger_screen(fb, &sim_charging, &h, -1, -1);
	snprintf(path, sizeof(path), "%s/17_charger.ppm", dir); write_ppm(path, fb);
	render_charger_screen(fb, &sim_very_low, &h0, -1, -1);
	snprintf(path, sizeof(path), "%s/18_charger_very_low.ppm", dir); write_ppm(path, fb);
	render_charger_screen(fb, &sim_charging, &h, 60, -1);
	snprintf(path, sizeof(path), "%s/19_charger_hold.ppm", dir); write_ppm(path, fb);
	render_charger_screen(fb, &sim_unplugged_low, &h0, -1, 7);
	snprintf(path, sizeof(path), "%s/20_charger_unplugged.ppm", dir); write_ppm(path, fb);
}

static void dump_battery(struct drm_fb *fb, const char *dir)
{
	static const struct { const char *file; struct charge_view end; int pct_from, min, no_current; } shots[] = {
		{ "02_battery", { "charging", "computer", "none", 1, 0, 69, 344000, 446000, 4080000, 4900000, 243, 2400, 0 }, 45, 40, 0 },
		{ "02_battery_topping_off", { "topping_off", "charger", "none", 1, 0, 90, 180000, 250000, 4390000, 5020000, 238, 5400, 0 }, 82, 20, 0 },
		{ "02_battery_full", { "full", "computer", "none", 1, 0, 100, -82000, 0, 4350000, 5060000, 226, 7200, 0 }, 92, 40, 0 },
		{ "02_battery_stalled", { "stalled", "computer", "none", 1, 0, 60, -80000, 0, 3890000, 5050000, 232, 1700, 0 }, 60, 30, 18 },
		{ "02_battery_killed", { "killed", "computer", "temperature", 1, 1, 71, -85000, 0, 4010000, 5050000, 481, 0, 0 }, 73, 30, 0 },
	};
	static struct charge_history h;
	struct charge_view v;
	char path[256];

	for (size_t i = 0; i < sizeof(shots) / sizeof(shots[0]); i++) {
		int n = shots[i].min * 60 / CHARGE_SAMPLE_SEC;

		memset(&h, 0, sizeof(h));
		v = shots[i].end;
		for (int k = 0; k <= n; k++) {
			v.pct = shots[i].pct_from + (shots[i].end.pct - shots[i].pct_from) * k / n;
			charge_add(&h, &v, 200 + k * CHARGE_SAMPLE_SEC, k * CHARGE_SAMPLE_SEC * 1000LL);
			v.car_uah += v.gauge_ua * CHARGE_SAMPLE_SEC / 3600;
		}
		h.no_current = shots[i].no_current;
		render_battery_screen(fb, &v, &h);
		snprintf(path, sizeof(path), "%s/%s.ppm", dir, shots[i].file);
		write_ppm(path, fb);
	}
	memset(&h, 0, sizeof(h));
	render_battery_screen(fb, &sim_unplugged, &h);
	snprintf(path, sizeof(path), "%s/02_battery_unplugged.ppm", dir);
	write_ppm(path, fb);
	memset(&v, 0, sizeof(v));
	render_battery_screen(fb, &v, &h);
	snprintf(path, sizeof(path), "%s/02_battery_no_data.ppm", dir);
	write_ppm(path, fb);
}

int main(int argc, char **argv)
{
	struct drm_fb fb, outer;
	struct pollfd fds[8];
	int nfds = 0;
	int sel = 0;
	enum ui_screen screen = SCREEN_MENU;
	enum ui_screen log_return_screen = SCREEN_MENU;
	int sub_sel = 0;
	int usb_export_sd = 0;
	int usb_rw_enabled = 0;
	char last_fs_check[48] = "Not performed";
	struct charge_view charge;
	static struct charge_history history;
	struct ui_device_info dev_info;
	struct ui_fs_info fs_info;
	struct ui_fs_result fs_res;
	struct ui_usb_info usb_info;
	int lid_closed = 0;
	int64_t outer_until_ms = 0;
	int preview = (argc > 1 && strcmp(argv[1], "--preview") == 0);
	int splash_only = (argc > 1 && strcmp(argv[1], "--splash") == 0);
	int low_batt = (argc > 1 && strcmp(argv[1], "--low-battery") == 0);
	int boot_notice = (argc > 1 && strcmp(argv[1], "--boot-notice") == 0);
	const char *start = getenv("RECOVERY_START");	/* "menu" or "filesystem": already answered in the boot notice */
	const struct restart_cause *cause = NULL;
	int charger = (argc > 1 && strcmp(argv[1], "--charger") == 0);
	const char *wait_ready = (argc > 2 && strcmp(argv[1], "--wait-ready") == 0) ? argv[2] : NULL;
	const char *demo_name = (argc > 2 && strcmp(argv[1], "--demo") == 0) ? argv[2] : NULL;
	char detail[1024] = { 0 };

	if (argc > 2 && strcmp(argv[1], "--dump-ppm") == 0) {
		char path[256];
		struct ui_device_info d = { "6.18.67-vortex-v3", "#133 SMP", "Slot A", "Recovery" };
		struct ui_fs_info fi = { 0, 1, 0, "SR64G - 59.5 GiB", "Not performed" };
		struct ui_fs_result fr = { "/dev/mmcblk0p45", 0, { 1, 1, 1, 1, 1 } };
		struct ui_usb_info ui = { 1, 1, 1, 0, 0, 0 };

		g_sim_charge = &sim_unplugged;
		g_sim_telemetry = 1;
		g_sim_pct = 69;
		g_sim_mw = -310;
		g_sim_charging = 0;

		memset(&fb, 0, sizeof(fb));
		fb.fd = -1; fb.w = 240; fb.h = 320; fb.pitch = 240 * 4;
		fb.pix = calloc(240 * 320, sizeof(uint32_t));
		if (!fb.pix) return 1;

		render_menu(&fb, 0, "");
		snprintf(path, sizeof(path), "%s/01_menu.ppm", argv[2]); write_ppm(path, &fb);
		dump_battery(&fb, argv[2]);
		render_device_screen(&fb, &d);
		snprintf(path, sizeof(path), "%s/03_device.ppm", argv[2]); write_ppm(path, &fb);
		render_fs_diag_screen(&fb, &fi, 0);
		snprintf(path, sizeof(path), "%s/04_fs_diag.ppm", argv[2]); write_ppm(path, &fb);
		render_fs_result_screen(&fb, &fr);
		snprintf(path, sizeof(path), "%s/05_fs_result.ppm", argv[2]); write_ppm(path, &fb);
		for (size_t i = 0; i < sizeof(restart_causes) / sizeof(restart_causes[0]); i++) {
			render_restart_notice(&fb, &restart_causes[i], 0, 10 - (int)i);
			snprintf(path, sizeof(path), "%s/06_restart_%zu_%s.ppm", argv[2], i, restart_causes[i].reason);
			write_ppm(path, &fb);
		}
		render_restart_notice(&fb, &restart_causes[0], 1, -1);
		snprintf(path, sizeof(path), "%s/06_restart_recovery.ppm", argv[2]); write_ppm(path, &fb);
		render_integrity_passed_screen(&fb, "/dev/mmcblk0p45", 0);
		snprintf(path, sizeof(path), "%s/07_integrity.ppm", argv[2]); write_ppm(path, &fb);
		g_sim_pct = 0; g_sim_charging = 1;
		render_low_battery(&fb);
		snprintf(path, sizeof(path), "%s/09_low_batt.ppm", argv[2]); write_ppm(path, &fb);
		g_sim_pct = 69; g_sim_charging = 0;
		render_splash(&fb, 0);
		snprintf(path, sizeof(path), "%s/10_splash.ppm", argv[2]); write_ppm(path, &fb);
		render_usb_tools_screen(&fb, &ui, 0);
		snprintf(path, sizeof(path), "%s/11_usb_tools.ppm", argv[2]); write_ppm(path, &fb);
		render_rw_warning_screen(&fb, 0);
		snprintf(path, sizeof(path), "%s/12_rw_warn.ppm", argv[2]); write_ppm(path, &fb);
		render_transition_screen(&fb, "Rebooting into", "Debian now...", NULL, 0);
		snprintf(path, sizeof(path), "%s/13_reboot_debian.ppm", argv[2]); write_ppm(path, &fb);
		render_transition_screen(&fb, "Rebooting to", "bootloader...", NULL, 1);
		snprintf(path, sizeof(path), "%s/14_reboot_bl.ppm", argv[2]); write_ppm(path, &fb);
		render_transition_screen(&fb, "Starting Debian...", NULL, NULL, 0);
		snprintf(path, sizeof(path), "%s/08_starting_debian.ppm", argv[2]); write_ppm(path, &fb);
		render_transition_screen(&fb, "Shutting down...", NULL, NULL, 2);
		snprintf(path, sizeof(path), "%s/15_poweroff.ppm", argv[2]); write_ppm(path, &fb);
		dump_charger(&fb, argv[2]);
		free(fb.pix);

		memset(&outer, 0, sizeof(outer));
		outer.fd = -1; outer.w = 128; outer.h = 160; outer.pitch = 128 * 4;
		outer.pix = calloc(128 * 160, sizeof(uint32_t));
		if (outer.pix) {
			render_outer_status(&outer);
			snprintf(path, sizeof(path), "%s/16_outer.ppm", argv[2]); write_ppm(path, &outer);
			free(outer.pix);
		}
		return 0;
	}

	/* An orderly start costs nothing here: the display is not even opened. */
	if (boot_notice) {
		cause = restart_cause_read();
		if (!cause)
			return NOTICE_CONTINUE;
		alarm(20);
	}

	if (drm_init(&fb, "/dev/dri/card0") < 0) {
		fprintf(stderr, "vortex-recovery-ui: DRM init failed, falling back to serial\n");
		return 1;
	}
	if (wait_ready) {
		set_backlight(1);
		for (int frame = 0; frame < 85 && access(wait_ready, F_OK) != 0; frame++) {
			render_splash(&fb, frame);
			usleep(180000);
		}
	}
	if (demo_name) {
		/* Dry-run hardware screen viewer: never touches charger, storage, or power. */
		set_backlight(1);
		if (strcmp(demo_name, "charger") == 0) {
			struct charge_history h = { .to_full_min = 95, .seen = 1, .avg_ma = 412 };

			g_sim_charge = &sim_charging;
			render_charger_screen(&fb, &sim_charging, &h, -1, -1);
		} else if (strcmp(demo_name, "low-battery") == 0) {
			g_sim_telemetry = 1;
			g_sim_pct = 0;
			g_sim_charging = 1;
			render_low_battery(&fb);
		} else if (strcmp(demo_name, "unexpected-restart") == 0) {
			render_restart_notice(&fb, restart_cause_find("panic", ""), 0, NOTICE_SEC);
		} else if (strcmp(demo_name, "forced-restart") == 0) {
			render_restart_notice(&fb, restart_cause_find("long_press", ""), 0, NOTICE_SEC);
		} else if (strcmp(demo_name, "fs-damage") == 0) {
			render_fs_damage_screen(&fb, "/dev/mmcblk0p45", 0);
		} else if (strcmp(demo_name, "fs-repair") == 0) {
			render_fs_repair_confirm_screen(&fb, 0);
		} else if (strcmp(demo_name, "integrity-passed") == 0) {
			render_integrity_passed_screen(&fb, "/dev/mmcblk0p45", 0);
		} else if (strcmp(demo_name, "integrity-failed") == 0) {
			struct ui_fs_result bad = { "/dev/mmcblk0p45", 4, { 1, 1, 0, 0, 0 } };
			render_fs_result_screen(&fb, &bad);
		} else if (strcmp(demo_name, "reboot-debian") == 0) {
			for (int f = 0; f < 18; f++) {
				render_transition_screen(&fb, "Rebooting into", "Debian now...", "Dry-run preview", f);
				usleep(160000);
			}
			return 0;
		} else if (strcmp(demo_name, "reboot-bootloader") == 0) {
			for (int f = 0; f < 18; f++) {
				render_transition_screen(&fb, "Rebooting to", "bootloader...", "Dry-run preview", f);
				usleep(160000);
			}
			return 0;
		} else if (strcmp(demo_name, "poweroff") == 0) {
			for (int f = 0; f < 18; f++) {
				render_transition_screen(&fb, "Shutting down...", NULL, "Dry-run preview", f);
				usleep(160000);
			}
			return 0;
		}
		sleep(6);
		return 0;
	}
	if (splash_only || low_batt) {
		set_backlight(1);
		if (splash_only) {
			for (int frame = 0; ; frame++) {
				render_splash(&fb, frame);
				usleep(180000);
			}
		} else {
			render_low_battery(&fb);
			pause();
		}
		return 0;
	}
	if (drm_init(&outer, "/dev/dri/card1") < 0)
		outer.fd = -1;
	signal(SIGUSR1, on_capture);	/* save what is on the display */
	if (boot_notice)
		return restart_notice(&fb, &outer, cause, 1);

	/* Charging-only mode; falls through to the menu only when asked to (or when its reboot failed). */
	if (charger)
		keypad_light(0, now_ms());
	if (charger && charger_main(&fb, &outer) != CHARGER_EXIT_RECOVERY)
		return 0;

	set_backlight(1);
	set_outer_backlight(0);
	keypad_light(1, now_ms());
	if (!charger && !start && !preview && (cause = restart_cause_read()) != NULL) {
		int answer = restart_notice(&fb, &outer, cause, 0);

		if (answer == NOTICE_CONTINUE)
			run_transition_action(&fb, "Rebooting into", "Debian now...", "/bin/vortex-recovery reboot",
					      detail, sizeof(detail));
		else if (answer == NOTICE_FILESYSTEM)
			start = "filesystem";
		set_backlight(1);
	}
	nfds = open_inputs(fds, 8, NULL);
	if (start && strcmp(start, "filesystem") == 0) {
		screen = SCREEN_FS_DIAG;
		collect_fs_info(&fs_info, last_fs_check);
		render_fs_diag_screen(&fb, &fs_info, sub_sel);
	} else {
		render_menu(&fb, sel, detail);
	}

	for (;;) {
		if (capture) {
			capture = 0;
			write_ppm("/run/vortex-recovery-ui.ppm", lid_closed && outer.fd >= 0 ? &outer : &fb);
		}
		sample_charge(&history);
		int timeout = (screen == SCREEN_BATTERY) ? 1000 : 5000;
		if (lid_closed && outer_until_ms > 0) {
			int64_t rem = outer_until_ms - now_ms();
			if (rem <= 0) {
				set_outer_backlight(0);
				outer_until_ms = 0;
			} else if (rem < timeout) {
				timeout = (int)rem;
			}
		}
		timeout = keypad_light_tick(now_ms(), timeout);

		int r = poll(fds, (nfds_t)nfds, timeout);
		if (r == 0) {
			if (lid_closed) {
				if (outer_until_ms > 0 && now_ms() >= outer_until_ms) {
					set_outer_backlight(0);
					outer_until_ms = 0;
				} else if (outer_until_ms > 0) {
					render_outer_status(&outer);
				}
			} else {
				switch (screen) {
				case SCREEN_BATTERY:
					charge_read(&charge);
					render_battery_screen(&fb, &charge, &history);
					break;
				case SCREEN_DEVICE:
					collect_device_info(&dev_info);
					render_device_screen(&fb, &dev_info);
					break;
				case SCREEN_STORAGE:
					collect_fs_info(&fs_info, last_fs_check);
					collect_usb_info(&usb_info, usb_export_sd, usb_rw_enabled);
					render_storage_screen(&fb, &fs_info, usb_info.mass_on, sub_sel);
					break;
				case SCREEN_FS_DIAG:
					collect_fs_info(&fs_info, last_fs_check);
					render_fs_diag_screen(&fb, &fs_info, sub_sel);
					break;
				case SCREEN_FS_RESULT:
					render_fs_result_screen(&fb, &fs_res);
					break;
				case SCREEN_USB_TOOLS:
					collect_usb_info(&usb_info, usb_export_sd, usb_rw_enabled);
					render_usb_tools_screen(&fb, &usb_info, sub_sel);
					break;
				case SCREEN_RW_WARN:
					render_rw_warning_screen(&fb, sub_sel);
					break;
				case SCREEN_LOG:
				case SCREEN_MENU:
				default:
					render_menu(&fb, sel, detail);
					break;
				}
			}
			continue;
		}
		if (r < 0)
			continue;

		for (int i = 0; i < nfds; i++) {
			struct input_event ev;
			if (!(fds[i].revents & POLLIN)) continue;
			while (read(fds[i].fd, &ev, sizeof(ev)) == (ssize_t)sizeof(ev)) {
				if (ev.type == EV_SW && ev.code == SW_LID) {
					lid_closed = (ev.value != 0);
					keypad_light(!lid_closed, now_ms());
					if (lid_closed) {
						set_backlight(0);
						render_outer_status(&outer);
						set_outer_backlight(1);
						outer_until_ms = now_ms() + 10000;
					} else {
						set_outer_backlight(0);
						outer_until_ms = 0;
						set_backlight(1);
						goto redraw;
					}
					continue;
				}
				if (ev.type != EV_KEY || ev.value != 1)
					continue;

				if (lid_closed) {
					/* Any action/side button re-shows outer status for 10s. */
					render_outer_status(&outer);
					set_outer_backlight(1);
					outer_until_ms = now_ms() + 10000;
					continue;
				}
				keypad_light(1, now_ms());

				if (screen != SCREEN_MENU) {
					if (is_back_key(ev.code)) {
						if (screen == SCREEN_LOG)
							screen = log_return_screen;
						else if (screen == SCREEN_FS_RESULT)
							screen = SCREEN_FS_DIAG;
						else
							screen = SCREEN_MENU;
						detail[0] = '\0';
					} else if (screen == SCREEN_STORAGE) {
						if (ev.code == KEY_UP) sub_sel = (sub_sel + 2) % 3;
						else if (ev.code == KEY_DOWN) sub_sel = (sub_sel + 1) % 3;
						else if (is_ok_key(ev.code)) {
							if (sub_sel == 0 && !usb_info.mass_on) {
								run_recovery(fs_info.emmc_mounted ? "umount" : "mount-ro",
									     detail, sizeof(detail));
							} else if (sub_sel == 1 && !usb_info.mass_on && fs_info.sd_present) {
								run_recovery(fs_info.sd_mounted ? "sd-umount" : "sd-mount-ro",
									     detail, sizeof(detail));
							} else if (sub_sel == 2) {
								run_recovery("storage-status", detail, sizeof(detail));
								log_return_screen = SCREEN_STORAGE;
								screen = SCREEN_LOG;
							}
						}
					} else if (screen == SCREEN_FS_DIAG) {
						if (ev.code == KEY_UP || ev.code == KEY_DOWN)
							sub_sel ^= 1;
						else if (is_ok_key(ev.code)) {
							const char *dev = sub_sel ? "/dev/mmcblk1p1" : "/dev/mmcblk0p45";
							int rc = run_e2fsck_ro(&fb, dev,
									       sub_sel ? "microSD card..." : "internal storage...",
									       &fs_res, detail, sizeof(detail));
							snprintf(last_fs_check, sizeof(last_fs_check), "%s (%s)",
								 sub_sel ? "microSD" : "eMMC", rc == 0 ? "Clean" : "Issues");
							screen = SCREEN_FS_RESULT;
						}
					} else if (screen == SCREEN_FS_RESULT) {
						if (is_ok_key(ev.code)) {
							log_return_screen = SCREEN_FS_RESULT;
							screen = SCREEN_LOG;
						}
					} else if (screen == SCREEN_USB_TOOLS) {
						if (ev.code == KEY_UP) sub_sel = (sub_sel + 4) % 5;
						else if (ev.code == KEY_DOWN) sub_sel = (sub_sel + 1) % 5;
						else if (is_ok_key(ev.code)) {
							if (sub_sel == 0) {
								if (usb_info.ssh_on)
									system("/bin/vortex-recovery ssh-stop >/dev/null 2>&1");
								else
									system("/bin/vortex-recovery ssh-start >/dev/null 2>&1");
							} else if (sub_sel == 2) {
								if (usb_info.mass_on) {
									run_recovery("detach", detail, sizeof(detail));
								} else if (usb_rw_enabled) {
									run_recovery(usb_export_sd ? "sd-export-rw" : "export-rw",
										     detail, sizeof(detail));
								} else {
									run_recovery(usb_export_sd ? "sd-export-ro" : "export-ro",
										     detail, sizeof(detail));
								}
							} else if (sub_sel == 3) {
								usb_export_sd ^= 1;
							} else if (sub_sel == 4) {
								if (usb_rw_enabled) {
									usb_rw_enabled = 0;
									if (usb_info.mass_on) {
										run_recovery("detach", detail, sizeof(detail));
										run_recovery(usb_export_sd ? "sd-export-ro" : "export-ro",
											     detail, sizeof(detail));
									}
								} else {
									sub_sel = 0;
									screen = SCREEN_RW_WARN;
								}
							}
						}
					} else if (screen == SCREEN_RW_WARN) {
						if (ev.code == KEY_UP || ev.code == KEY_DOWN)
							sub_sel ^= 1;
						else if (is_ok_key(ev.code)) {
							usb_rw_enabled = (sub_sel == 1) ? 1 : 0;
							if (usb_rw_enabled && usb_info.mass_on) {
								run_recovery(usb_export_sd ? "sd-export-rw" : "export-rw",
									     detail, sizeof(detail));
							}
							sub_sel = 4;
							screen = SCREEN_USB_TOOLS;
						}
					} else if (screen == SCREEN_LOG) {
						if (is_ok_key(ev.code)) {
							screen = SCREEN_MENU;
							detail[0] = '\0';
						}
					}
					goto redraw;
				}

				if (detail[0]) {
					detail[0] = '\0';
					render_menu(&fb, sel, detail);
					continue;
				}

				if (ev.code == KEY_UP) {
					sel = (sel + NUM_ITEMS - 1) % NUM_ITEMS;
				} else if (ev.code == KEY_DOWN) {
					sel = (sel + 1) % NUM_ITEMS;
				} else if (is_ok_key(ev.code)) {
					if (preview) {
						snprintf(detail, sizeof(detail),
							"PREVIEW MODE (safe)\nSelected: %s\nNo storage or power\nactions executed.",
							menu_items[sel]);
					} else {
						switch (sel) {
						case 0:
							run_transition_action(&fb, "Rebooting into", "Debian now...",
									      "/bin/vortex-recovery reboot", detail, sizeof(detail));
							break;
						case 1:
							screen = SCREEN_DEVICE;
							break;
						case 2:
							screen = SCREEN_BATTERY;
							break;
						case 3:
							sub_sel = 0;
							screen = SCREEN_STORAGE;
							break;
						case 4:
							sub_sel = 0;
							screen = SCREEN_USB_TOOLS;
							break;
						case 5:
							sub_sel = 0;
							screen = SCREEN_FS_DIAG;
							break;
						case 6:
							run_recovery("export-logs", detail, sizeof(detail));
							log_return_screen = SCREEN_MENU;
							screen = SCREEN_LOG;
							break;
						case 7:
							run_transition_action(&fb, "Rebooting to", "bootloader...",
									      "/bin/vortex-restart2 bootloader", detail, sizeof(detail));
							break;
						case 8:
							run_transition_action(&fb, "Shutting down...", NULL,
									      "/bin/vortex-recovery poweroff", detail, sizeof(detail));
							break;
						}
					}
				}
redraw:
				switch (screen) {
				case SCREEN_BATTERY:
					charge_read(&charge);
					render_battery_screen(&fb, &charge, &history);
					break;
				case SCREEN_DEVICE:
					collect_device_info(&dev_info);
					render_device_screen(&fb, &dev_info);
					break;
				case SCREEN_STORAGE:
					collect_fs_info(&fs_info, last_fs_check);
					collect_usb_info(&usb_info, usb_export_sd, usb_rw_enabled);
					render_storage_screen(&fb, &fs_info, usb_info.mass_on, sub_sel);
					break;
				case SCREEN_FS_DIAG:
					collect_fs_info(&fs_info, last_fs_check);
					render_fs_diag_screen(&fb, &fs_info, sub_sel);
					break;
				case SCREEN_FS_RESULT:
					render_fs_result_screen(&fb, &fs_res);
					break;
				case SCREEN_USB_TOOLS:
					collect_usb_info(&usb_info, usb_export_sd, usb_rw_enabled);
					render_usb_tools_screen(&fb, &usb_info, sub_sel);
					break;
				case SCREEN_RW_WARN:
					render_rw_warning_screen(&fb, sub_sel);
					break;
				case SCREEN_LOG:
				case SCREEN_MENU:
				default:
					render_menu(&fb, sel, detail);
					break;
				}
			}
		}
	}
	return 0;
}
