// flipterm: the recovery console of the TCL flip (240x320, keypad only), run by flip-session when the GUI cannot
// (/etc/flip/no-gui, or a GUI that keeps crashing). The everyday terminal is the GUI's Terminal app
// (build/gui/terminal.c); both use build/flipterm/vt_core.h (shells, screens, scrollback, Terminus glyphs) and
// build/input/multitap.h (the keypad's letters). docs/ui/terminal.md.
//
// Keypad (as every text field): digits multi-tap (abc/Abc/ABC/123), # the input mode, 0 a space, * and MESSAGES the
// symbols, OK Enter, the right soft key and BACK Backspace, CALL Esc, CONTACTS Alt (next key), the d-pad arrows,
// VOL+/VOL- scrollback, POWER screen off/on, lid closed: screen off.
// SOFT_LEFT tap: Ctrl (next key); hold: Options (the terminals, New terminal, Close terminal, Text size).
//
// usage: flipterm [command args...]   (default: /bin/login -p -f root)
#define _GNU_SOURCE
#include <dirent.h>
#include <linux/fb.h>
#include <linux/input.h>
#include <sys/mman.h>
#include "vt_core.h"
#include "multitap.h"

#define SCR_W 240
#define SCR_H 320
#define BAR_H 18                       /* the status bar and the softkey bar, medium text */
#define HOLD_MS 600                    /* the left softkey held this long opens Options */
#define KEY_LID 252
#define KEY_NUM_STAR 522
#define KEY_NUM_POUND 523
#define MAX_TERMS 8
/* the OS's dark palette (build/gui/shell.c): title bar, page, focus, divider, text, dim text */
#define C_BAR 0x161b23
#define C_PAGE 0x0e1116
#define C_FOCUS 0x26354f
#define C_DIVIDER 0x303744
#define C_TEXT 0xffffff
#define C_DIM 0xaeb6c2

static const char *size_name[VT_SIZES] = { "Small", "Medium", "Large" };
static const char *size_file = "/etc/flip/terminal_size";
static int text_size = VT_MEDIUM;
static const struct font *F = &fonts[VT_MEDIUM], *UI = &fonts[VT_MEDIUM];
static int cols, rows;

static uint32_t shadow[SCR_H][SCR_W];          /* 0xAARRGGBB; converted to the panel's format on flush */
static int fb_fd = -1;
static uint8_t *fb_mem;
static struct fb_var_screeninfo vinfo;
static struct fb_fix_screeninfo finfo;
static int dirty = 1, need_redraw;
static struct vt *terms[MAX_TERMS];
static int nterms;
static struct vt *cur;
static char **shell_argv;
static int exit_requested;

static int screen_on = 1, lid_closed, time_24h;
static long long last_input, screen_timeout_ms = 60000;
static const char *backlight = "/sys/class/leds/lcd-backlight/brightness";
static int backlight_level = 120;

enum { MENU_NONE, MENU_OPTIONS, MENU_SIZE, MENU_CLOSE };
static int menu, menu_at, menu_top;
static long long hold_deadline;

enum { M_abc, M_Abc, M_ABC, M_123, M_COUNT };
static const char *mode_name[M_COUNT] = { "abc", "Abc", "ABC", "123" };
static int mode = M_abc, ctrl_armed, alt_armed;
static int tap_key = -1, tap_idx, tap_sent;
static long long tap_deadline;
static uint32_t tap_char;

static void format_clock(char *out, size_t size, const struct tm *tm)
{
	strftime(out, size, time_24h ? "%H:%M" : "%I:%M", tm);
	if (!time_24h && out[0] == '0') memmove(out, out + 1, strlen(out));
}
static void write_sysfs(const char *path, int v)
{
	int fd = open(path, O_WRONLY);
	if (fd >= 0) { char b[16]; int n = snprintf(b, sizeof b, "%d", v); if (write(fd, b, (size_t)n) < 0) {} close(fd); }
}
static int battery_pct(void)
{
	FILE *f = fopen("/sys/class/power_supply/battery/capacity", "r");
	int v = -1;
	if (f) { if (fscanf(f, "%d", &v) != 1) v = -1; fclose(f); }
	return v;
}
static void set_backlight(int on)
{
	write_sysfs(backlight, on ? backlight_level : 0);
	screen_on = on;
	write_sysfs("/sys/class/leds/button-backlight/brightness", on ? 255 : 0);
	int fd = open(on ? "/sys/power/wake_lock" : "/sys/power/wake_unlock", O_WRONLY);   /* screen on: stay awake */
	if (fd >= 0) { if (write(fd, "flipterm", 8) < 0) {} close(fd); }
	dirty = 1;
}

/* ------------------------------------------------------------- drawing -- */
static void fill(int x0, int y0, int w, int h, uint32_t c)
{
	for (int y = y0; y < y0 + h && y < SCR_H; y++) for (int x = x0; x < x0 + w && x < SCR_W; x++) shadow[y][x] = c;
}
static int draw_text(int x, int y, int right, const char *s, uint32_t fg, uint32_t bg)
{
	while (*s && x + UI->w <= right) {
		uint32_t cp = (unsigned char)*s++;
		if (cp >= 0xc0) {
			int more = cp >= 0xe0 ? 2 : 1;
			cp &= more == 2 ? 0x0f : 0x1f;
			while (more-- && (*s & 0xc0) == 0x80) cp = cp << 6 | (*s++ & 0x3f);
		}
		vt_put_glyph(&shadow[0][0], SCR_W, UI, x, y, cp, fg, bg, false);
		x += UI->w;
	}
	return x;
}
static int text_width(const char *s) { int n = 0; for (; *s; s++) n += (*s & 0xc0) != 0x80; return n * UI->w; }
static uint32_t rgb(uint32_t c) { return 0xff000000u | c; }
static int term_index(struct vt *t) { for (int i = 0; i < nterms; i++) if (terms[i] == t) return i; return -1; }

static void draw_bars(const char *left, const char *middle, const char *right)
{
	uint32_t bar = rgb(C_BAR), text = rgb(C_TEXT);
	int pad = (BAR_H - UI->h) / 2;
	char status[48] = "", side[16] = "", clock[12], info[40];
	fill(0, 0, SCR_W, BAR_H, bar);
	if (!menu) {
		if (tap_key >= 0 && vt_now_ms() < tap_deadline) snprintf(side, sizeof side, " [%c]", (char)tap_char);
		snprintf(status, sizeof status, "%s%s%s%s", mode_name[mode], ctrl_armed ? " Ctrl" : "", alt_armed ? " Alt" : "", side);
		if (cur->scroll_off) { size_t n = strlen(status); snprintf(status + n, sizeof status - n, " \xe2\x86\x91%d", cur->scroll_off); }
	} else
		snprintf(status, sizeof status, "%s", menu == MENU_SIZE ? "Text size" : menu == MENU_CLOSE ? "Close terminal?" : "Terminals");
	time_t now = time(NULL);
	struct tm tm;
	localtime_r(&now, &tm);
	format_clock(clock, sizeof clock, &tm);
	int pct = battery_pct(), n = 0;
	if (nterms > 1 && !menu) n += snprintf(info + n, sizeof info - (size_t)n, "%d/%d  ", term_index(cur) + 1, nterms);
	n += snprintf(info + n, sizeof info - (size_t)n, "%s", clock);
	if (pct >= 0) snprintf(info + n, sizeof info - (size_t)n, " %d%%", pct);
	int iw = text_width(info);
	draw_text(4, pad, SCR_W - iw - 8, status, text, bar);
	draw_text(SCR_W - iw - 4, pad, SCR_W, info, text, bar);
	fill(0, SCR_H - BAR_H, SCR_W, BAR_H, bar);
	draw_text(4, SCR_H - BAR_H + pad, SCR_W, left, text, bar);
	draw_text((SCR_W - text_width(middle)) / 2, SCR_H - BAR_H + pad, SCR_W, middle, text, bar);
	draw_text(SCR_W - text_width(right) - 4, SCR_H - BAR_H + pad, SCR_W, right, text, bar);
}

static int menu_rows(char row[][48], int max)
{
	int n = 0;
	if (menu == MENU_OPTIONS) {
		for (int i = 0; i < nterms && n < max; i++) {
			char cmd[24];
			vt_command(terms[i], cmd, sizeof cmd);
			snprintf(row[n++], 48, "%d  %s", i + 1, cmd);
		}
		if (nterms < MAX_TERMS && n < max) snprintf(row[n++], 48, "New terminal");
		if (n < max) snprintf(row[n++], 48, "Close terminal");
		if (n < max) snprintf(row[n++], 48, "Text size");
	} else if (menu == MENU_SIZE)
		for (int i = 0; i < VT_SIZES; i++) snprintf(row[n++], 48, "%s", size_name[i]);
	else if (menu == MENU_CLOSE) {
		char cmd[24];
		vt_command(cur, cmd, sizeof cmd);
		snprintf(row[n++], 48, "%d  %s", term_index(cur) + 1, cmd);
	}
	return n;
}

#define MENU_ROW_H 32
static void draw_menu(void)
{
	char row[MAX_TERMS + 3][48];
	int n = menu_rows(row, MAX_TERMS + 3), visible = (SCR_H - 2 * BAR_H) / MENU_ROW_H;
	if (menu_at >= n) menu_at = n - 1;
	if (menu_at < menu_top) menu_top = menu_at;
	if (menu_at >= menu_top + visible) menu_top = menu_at - visible + 1;
	fill(0, BAR_H, SCR_W, SCR_H - 2 * BAR_H, rgb(C_PAGE));
	if (menu == MENU_CLOSE) {                       /* the question's one line, centred, as the GUI's confirmations */
		draw_text((SCR_W - text_width(row[0])) / 2, (SCR_H - UI->h) / 2, SCR_W, row[0], rgb(C_TEXT), rgb(C_PAGE));
		return;
	}
	for (int i = menu_top; i < n && i < menu_top + visible; i++) {
		int y = BAR_H + (i - menu_top) * MENU_ROW_H;
		int focus = i == menu_at;
		uint32_t bg = rgb(focus ? C_FOCUS : C_PAGE);
		int current = (menu == MENU_OPTIONS && i < nterms && terms[i] == cur) || (menu == MENU_SIZE && i == text_size);
		fill(0, y, SCR_W, MENU_ROW_H - 1, bg);
		fill(8, y + MENU_ROW_H - 1, SCR_W - 16, 1, rgb(C_DIVIDER));
		draw_text(12, y + (MENU_ROW_H - UI->h) / 2, SCR_W - 30, row[i], rgb(current || focus ? C_TEXT : C_DIM), bg);
		if (current) draw_text(SCR_W - 12 - UI->w, y + (MENU_ROW_H - UI->h) / 2, SCR_W, "\xe2\x97\x8f", rgb(C_TEXT), bg);
	}
}

static void view_damage(struct vt *t, int r0, int r1, int c0, int c1)
{
	if (t != cur || menu) return;
	if (t->scroll_off) { need_redraw = 1; return; }
	for (int r = r0; r < r1; r++) for (int c = c0; c < c1; c++) vt_draw_cell(t, F, &shadow[BAR_H][0], SCR_W, r, c);
	dirty = 1;
}
static void view_bell(struct vt *t)
{
	if (t != cur) return;
	int fd = open("/sys/class/leds/vibrator/brightness", O_WRONLY);   /* best effort */
	if (fd >= 0) { if (write(fd, "1", 1) < 0) {} close(fd); }
}
static const struct vt_view view = { .damage = view_damage, .bell = view_bell };

static void redraw_all(void)
{
	if (menu) { draw_menu(); return; }
	fill(0, BAR_H, SCR_W, SCR_H - 2 * BAR_H, rgb(0));
	for (int r = 0; r < rows; r++) for (int c = 0; c < cols; c++) vt_draw_cell(cur, F, &shadow[BAR_H][0], SCR_W, r, c);
}

static uint32_t pack(uint32_t argb)
{
	uint32_t r = argb >> 16 & 0xff, g = argb >> 8 & 0xff, b = argb & 0xff;
	uint32_t px = (r >> (8 - vinfo.red.length)) << vinfo.red.offset | (g >> (8 - vinfo.green.length)) << vinfo.green.offset |
		      (b >> (8 - vinfo.blue.length)) << vinfo.blue.offset;
	if (vinfo.transp.length) px |= ((1u << vinfo.transp.length) - 1) << vinfo.transp.offset;
	return px;
}
static void flush(void)
{
	if (menu == MENU_CLOSE) draw_bars("Close", "", "Cancel");
	else if (menu) draw_bars("", "Select", "Back");
	else draw_bars("Ctrl", "Enter", "Delete");
	int bpp = (int)vinfo.bits_per_pixel / 8;
	for (int y = 0; y < SCR_H && y < (int)vinfo.yres; y++) {
		uint8_t *dst = fb_mem + y * finfo.line_length;
		for (int x = 0; x < SCR_W; x++) {
			uint32_t px = pack(shadow[y][x]);
			if (bpp == 4) ((uint32_t *)dst)[x] = px; else ((uint16_t *)dst)[x] = (uint16_t)px;
		}
	}
	vinfo.yoffset = 0;
	vinfo.activate = FB_ACTIVATE_NOW | FB_ACTIVATE_FORCE;
	ioctl(fb_fd, FBIOPAN_DISPLAY, &vinfo);
	dirty = 0;
}

/* ----------------------------------------------------------- terminals -- */
static void geometry(void)
{
	F = &fonts[text_size];
	cols = SCR_W / F->w;
	rows = (SCR_H - 2 * BAR_H) / F->h;
}
static struct vt *term_new(void)
{
	if (nterms >= MAX_TERMS) return NULL;
	int used = 0;
	for (int i = 0; i < nterms; i++) used |= 1 << terms[i]->number;
	struct vt *t = vt_new(rows, cols, F, shell_argv, nterms == 0, &view, NULL);
	if (!t) return NULL;
	for (t->number = 1; used & 1 << t->number; t->number++) {}
	terms[nterms++] = t;
	return t;
}
static void term_free(struct vt *t)
{
	int i = term_index(t);
	if (i < 0) return;
	memmove(terms + i, terms + i + 1, sizeof *terms * (size_t)(nterms - i - 1));
	nterms--;
	if (cur == t) cur = nterms ? terms[i < nterms ? i : nterms - 1] : NULL;
	vt_free(t);
	need_redraw = 1;
}
static void set_text_size(int size)
{
	text_size = size;
	geometry();
	for (int i = 0; i < nterms; i++) vt_resize(terms[i], rows, cols, F);
	FILE *f = fopen(size_file, "w");
	if (f) { fprintf(f, "%s\n", size_name[size]); fclose(f); }
	need_redraw = 1;
}

/* ---------------------------------------------------------------- keys -- */
static VTermModifier mods(void) { return (ctrl_armed ? VTERM_MOD_CTRL : 0) | (alt_armed ? VTERM_MOD_ALT : 0); }
static void send_char(uint32_t c)
{
	vterm_keyboard_unichar(cur->vt, c, mods());
	ctrl_armed = alt_armed = 0;
	if (mode == M_Abc && c >= 'A' && c <= 'Z') mode = M_abc;
	dirty = 1;
}
static void send_key(VTermKey k) { vterm_keyboard_key(cur->vt, k, mods()); ctrl_armed = alt_armed = 0; dirty = 1; }
static uint32_t tap_value(void)
{
	const char *set = tap_key == 10 ? multitap_symbols : multitap_letters[tap_key];
	uint32_t c = (unsigned char)set[tap_idx % strlen(set)];
	if ((mode == M_ABC || mode == M_Abc) && c >= 'a' && c <= 'z') c -= 32;
	return c;
}
static void tap_commit(void)          /* finish a held (Ctrl/Alt) composition */
{
	if (tap_key >= 0 && !tap_sent) send_char(tap_char);
	else if (tap_key >= 0 && mode == M_Abc && tap_char >= 'A' && tap_char <= 'Z') mode = M_abc;
	tap_key = -1;
	dirty = 1;
}
static void tap(int key)
{
	long long t = vt_now_ms();
	int composing = ctrl_armed || alt_armed;
	if (tap_key == key && t < tap_deadline) { tap_idx++; if (tap_sent) vt_write(cur, "\x7f", 1); }
	else { tap_commit(); tap_key = key; tap_idx = 0; }
	tap_deadline = t + MULTITAP_MS;
	tap_char = tap_value();
	if (composing) tap_sent = 0;                     /* sent once, with the modifiers, on commit */
	else { tap_sent = 1; vterm_keyboard_unichar(cur->vt, tap_char, 0); }
	dirty = 1;
}

static void menu_open(int which)
{
	menu = which; menu_top = 0; need_redraw = 1;
	menu_at = which == MENU_SIZE ? text_size : which == MENU_OPTIONS ? term_index(cur) : 0;
}
static void menu_key(int code)
{
	char row[MAX_TERMS + 3][48];
	int n = menu_rows(row, MAX_TERMS + 3);
	switch (code) {
	case KEY_UP:   menu_at = menu_at > 0 ? menu_at - 1 : n - 1; need_redraw = 1; return;
	case KEY_DOWN: menu_at = menu_at < n - 1 ? menu_at + 1 : 0; need_redraw = 1; return;
	case KEY_BACK: case KEY_B:                     /* from a question or Text size: Options, on the row that led there */
		if (menu == MENU_OPTIONS) { menu = MENU_NONE; need_redraw = 1; return; }
		{
			const char *from = menu == MENU_SIZE ? "Text size" : "Close terminal";
			menu_open(MENU_OPTIONS);
			n = menu_rows(row, MAX_TERMS + 3);
			for (int i = 0; i < n; i++) if (!strcmp(row[i], from)) menu_at = i;
		}
		return;
	case KEY_MENU:
		if (menu == MENU_CLOSE) { menu = MENU_NONE; term_free(cur); }
		return;
	case KEY_ENTER: break;
	default: return;
	}
	if (menu == MENU_SIZE) { set_text_size(menu_at); menu = MENU_NONE; need_redraw = 1; return; }
	if (menu == MENU_CLOSE) return;
	menu = MENU_NONE; need_redraw = 1;
	if (menu_at < nterms) { tap_commit(); cur = terms[menu_at]; return; }
	if (!strcmp(row[menu_at], "New terminal")) { struct vt *t = term_new(); if (t) { tap_commit(); cur = t; } return; }
	if (!strcmp(row[menu_at], "Close terminal")) { menu_open(MENU_CLOSE); return; }
	if (!strcmp(row[menu_at], "Text size")) menu_open(MENU_SIZE);
}

static void handle_key(int code, int value)
{
	if (code == KEY_LID) { lid_closed = value != 0; tap_commit(); set_backlight(!lid_closed); return; }
	if (code == KEY_MENU && value == 0 && hold_deadline) {       /* released before the hold: Ctrl */
		hold_deadline = 0; tap_commit(); ctrl_armed = !ctrl_armed; dirty = 1; return;
	}
	if (value == 0) return;
	int repeat = value == 2;
	last_input = vt_now_ms();
	if (!screen_on) { if (!repeat && !lid_closed) set_backlight(1); return; }
	if (menu) { if (!repeat) menu_key(code); return; }
	if (code == KEY_MENU) { if (!repeat && !hold_deadline) hold_deadline = last_input + HOLD_MS; return; }
	if ((code == KEY_VOLUMEUP || code == KEY_VOLUMEDOWN) && !cur->altscreen) {
		cur->scroll_off += code == KEY_VOLUMEUP ? rows / 2 : -rows / 2;
		if (cur->scroll_off > cur->sb_count) cur->scroll_off = cur->sb_count;
		if (cur->scroll_off < 0) cur->scroll_off = 0;
		need_redraw = 1;
		return;
	}
	if (cur->scroll_off) { cur->scroll_off = 0; need_redraw = 1; }
	if (code >= KEY_1 && code <= KEY_0) {
		if (repeat) return;
		int d = code == KEY_0 ? 0 : code - KEY_1 + 1;
		if (mode == M_123) { tap_commit(); send_char('0' + (uint32_t)d); }
		else if (d == 0) { tap_commit(); send_char(' '); }
		else tap(d);
		return;
	}
	if (repeat && code != KEY_BACK && code != KEY_B && code != KEY_UP && code != KEY_DOWN && code != KEY_LEFT && code != KEY_RIGHT)
		return;
	switch (code) {
	case KEY_A:          tap(10); return;                                   /* MESSAGES: symbols */
	case KEY_NUM_STAR:   if (mode == M_123) { tap_commit(); send_char('*'); } else tap(10); return;
	case KEY_NUM_POUND:  tap_commit(); if (mode == M_123) send_char('#'); else mode = (mode + 1) % M_COUNT; dirty = 1; return;
	case KEY_HELP:       tap_commit(); alt_armed = !alt_armed; dirty = 1; return;   /* CONTACTS */
	case KEY_POWER:      tap_commit(); set_backlight(!screen_on); return;
	}
	tap_commit();
	switch (code) {
	case KEY_ENTER:      send_key(VTERM_KEY_ENTER); break;
	case KEY_BACK: case KEY_B: send_key(VTERM_KEY_BACKSPACE); break;
	case KEY_UP:         send_key(VTERM_KEY_UP); break;
	case KEY_DOWN:       send_key(VTERM_KEY_DOWN); break;
	case KEY_LEFT:       send_key(VTERM_KEY_LEFT); break;
	case KEY_RIGHT:      send_key(VTERM_KEY_RIGHT); break;
	case KEY_SEND:       send_key(VTERM_KEY_ESCAPE); break;
	default: break;
	}
}

/* ----------------------------------------------------------------- main -- */
static int open_inputs(int *fds, int max)
{
	int n = 0;
	if (getenv("FLIPTERM_FAKEFB")) return 0;
	DIR *d = opendir("/dev/input");
	struct dirent *e;
	while (d && (e = readdir(d)) && n < max) {
		if (strncmp(e->d_name, "event", 5)) continue;
		char path[300];
		snprintf(path, sizeof path, "/dev/input/%s", e->d_name);
		int fd = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC);
		if (fd < 0) continue;
		unsigned long keys[(KEY_MAX + 8 * sizeof(unsigned long)) / (8 * sizeof(unsigned long))] = {0};
		if (ioctl(fd, EVIOCGKEY(sizeof keys), keys) >= 0 &&
		    (keys[KEY_LID / (8 * sizeof(unsigned long))] & (1ul << (KEY_LID % (8 * sizeof(unsigned long))))))
			lid_closed = 1;
		fds[n++] = fd;
	}
	if (d) closedir(d);
	return n;
}
static void cleanup(void)
{
	while (nterms) term_free(terms[nterms - 1]);
	int fd = open("/sys/power/wake_unlock", O_WRONLY);
	if (fd >= 0) { if (write(fd, "flipterm", 8) < 0) {} close(fd); }
}
static void request_quit(int sig) { (void)sig; exit_requested = 1; }
static void child_ended(int sig) { (void)sig; }     /* only wakes poll; the loop waits for the children */

static void read_settings(void)
{
	char word[16] = "";
	if (getenv("FLIPTERM_SIZE_FILE")) size_file = getenv("FLIPTERM_SIZE_FILE");     /* tests */
	FILE *f = fopen(size_file, "r");
	if (f) { if (fscanf(f, "%15s", word) != 1) word[0] = 0; fclose(f); }
	for (int i = 0; i < VT_SIZES; i++) if (!strcmp(word, size_name[i])) text_size = i;
	if (getenv("FLIPTERM_TIMEOUT")) screen_timeout_ms = atoll(getenv("FLIPTERM_TIMEOUT")) * 1000;
	else if ((f = fopen("/etc/flip/screen_timeout", "r"))) {
		long seconds;
		if (fscanf(f, "%ld", &seconds) == 1 && seconds >= 0) screen_timeout_ms = seconds * 1000LL;
		fclose(f);
	}
	if ((f = fopen("/etc/flip/time_format", "r"))) { int format = 12; if (fscanf(f, "%d", &format) == 1) time_24h = format == 24; fclose(f); }
}
static int open_fb(void)
{
	const char *fake = getenv("FLIPTERM_FAKEFB");       /* a file with the phone's pixel format (host tests) */
	if (fake) {
		vinfo.xres = 240; vinfo.yres = 320; vinfo.xres_virtual = 256; vinfo.yres_virtual = 960; vinfo.bits_per_pixel = 32;
		vinfo.red.offset = 0; vinfo.green.offset = 8; vinfo.blue.offset = 16; vinfo.transp.offset = 24;
		vinfo.red.length = vinfo.green.length = vinfo.blue.length = vinfo.transp.length = 8;
		finfo.line_length = 1024;
		fb_fd = open(fake, O_RDWR | O_CREAT | O_CLOEXEC, 0644);
		if (fb_fd < 0 || ftruncate(fb_fd, 1024 * 960)) { perror(fake); return -1; }
		backlight = "/dev/null";
	} else {
		fb_fd = open("/dev/fb0", O_RDWR | O_CLOEXEC);
		if (fb_fd < 0) { perror("/dev/fb0"); return -1; }
		ioctl(fb_fd, FBIOGET_VSCREENINFO, &vinfo);
		ioctl(fb_fd, FBIOGET_FSCREENINFO, &finfo);
		vinfo.yoffset = 0;   /* mtkfb ignores the very first pan after boot: prime it */
		vinfo.activate = FB_ACTIVATE_NOW | FB_ACTIVATE_FORCE;
		ioctl(fb_fd, FBIOPAN_DISPLAY, &vinfo);
	}
	fb_mem = mmap(NULL, finfo.line_length * vinfo.yres_virtual, PROT_READ | PROT_WRITE, MAP_SHARED, fb_fd, 0);
	if (fb_mem == MAP_FAILED) { perror("mmap"); return -1; }
	return 0;
}

int main(int argc, char **argv)
{
	static char *def_argv[] = { "/bin/login", "-p", "-f", "root", NULL };
	shell_argv = argc > 1 ? argv + 1 : def_argv;
	signal(SIGPIPE, SIG_IGN);
	signal(SIGTERM, request_quit);
	signal(SIGINT, request_quit);
	struct sigaction chld = { .sa_handler = child_ended, .sa_flags = SA_NOCLDSTOP };
	sigaction(SIGCHLD, &chld, NULL);
	atexit(cleanup);
	const char *exit_after = getenv("FLIPTERM_EXIT_AFTER");     /* tests: quit after so many seconds */
	long long quit_at = exit_after ? vt_now_ms() + atoi(exit_after) * 1000LL : 0;
	read_settings();
	geometry();
	if (open_fb()) return 1;
	int input_fd[32], ninput = open_inputs(input_fd, 32);
	if (!(cur = term_new())) return 1;
	last_input = vt_now_ms();
	set_backlight(!lid_closed);
	redraw_all();
	flush();

	/* FLIPTERM_KEYSCRIPT="code[hHOLD][:wait_ms],...": injected key presses (tests); HOLD ms between press and release */
	int ks_codes[256], ks_wait[256], ks_hold[256], ks_n = 0, ks_i = 0, ks_up = -1;
	long long ks_next = vt_now_ms() + 800, ks_release = 0;
	const char *ks = getenv("FLIPTERM_KEYSCRIPT");
	while (ks && *ks && ks_n < 256) {
		ks_wait[ks_n] = 150; ks_hold[ks_n] = 0;
		ks_codes[ks_n] = (int)strtol(ks, (char **)&ks, 10);
		if (*ks == 'h') ks_hold[ks_n] = (int)strtol(ks + 1, (char **)&ks, 10);
		if (*ks == ':') ks_wait[ks_n] = (int)strtol(ks + 1, (char **)&ks, 10);
		ks_n++;
		if (*ks == ',') ks++;
	}

	long long last_flush = 0, last_status = 0;
	for (;;) {
		struct pollfd pfd[32 + MAX_TERMS];
		int n = 0, hung = 0;
		long long t = vt_now_ms();
		for (int i = 0; i < ninput; i++) pfd[n++] = (struct pollfd){ input_fd[i], POLLIN, 0 };
		int at_term = n;
		for (int i = 0; i < nterms; i++) {             /* a line hung up a moment ago is left out for 50 ms */
			pfd[n++] = (struct pollfd){ terms[i]->hup_until > t ? -1 : terms[i]->pty, POLLIN, 0 };
			hung |= terms[i]->hup_until > t;
		}
		int timeout = screen_on || lid_closed ? 1000 : -1;
		long long left;
		if (tap_key >= 0) { left = tap_deadline - t; timeout = left < 0 ? 0 : (int)left; }
		if (hold_deadline) { left = hold_deadline - t; int l = left < 0 ? 0 : (int)left; timeout = timeout < 0 || l < timeout ? l : timeout; }
		if (dirty) timeout = timeout >= 0 && timeout < 30 ? timeout : 30;
		if (screen_timeout_ms > 0 && screen_on && !lid_closed) {
			left = last_input + screen_timeout_ms - t;
			int l = left < 0 ? 0 : (int)(left > 1000 ? 1000 : left);
			timeout = timeout < 0 || l < timeout ? l : timeout;
		}
		if (ks_i < ks_n || ks_up >= 0 || hung) timeout = timeout >= 0 && timeout < 20 ? timeout : 20;
		if (quit_at) { left = quit_at - t; int l = left < 0 ? 0 : (int)left; timeout = timeout < 0 || l < timeout ? l : timeout; }
		poll(pfd, (nfds_t)n, timeout);
		t = vt_now_ms();

		vt_reap(terms, nterms);
		int nt = nterms;
		struct vt *ended[MAX_TERMS];
		int nended = 0;
		for (int i = 0; i < nt; i++) {
			struct vt *x = terms[i];
			if ((pfd[at_term + i].revents & (POLLIN | POLLHUP | POLLERR)) || x->dead) vt_pump(x, pfd[at_term + i].revents);
			if (x->dead) ended[nended++] = x;
		}
		long long lived = 0;
		for (int i = 0; i < nended; i++) {
			if (menu == MENU_CLOSE && ended[i] == cur) menu = MENU_NONE;
			lived = t - ended[i]->started;
			term_free(ended[i]);
		}
		if (!nterms) {                                  /* a new shell, not faster than one a second */
			if (lived < 1000) sleep(1);
			if (!(cur = term_new())) return 1;
			need_redraw = 1;
		}
		for (int i = 0; i < ninput; i++) {
			if (!(pfd[i].revents & POLLIN)) continue;
			struct input_event ev;
			while (read(input_fd[i], &ev, sizeof ev) == sizeof ev) if (ev.type == EV_KEY) handle_key(ev.code, ev.value);
		}
		if (ks_up >= 0 && t >= ks_release) { handle_key(ks_up, 0); ks_up = -1; }
		if (ks_i < ks_n && ks_up < 0 && t >= ks_next) {
			handle_key(ks_codes[ks_i], 1);
			if (ks_hold[ks_i]) { ks_up = ks_codes[ks_i]; ks_release = t + ks_hold[ks_i]; }
			else handle_key(ks_codes[ks_i], 0);
			ks_next = t + ks_hold[ks_i] + ks_wait[ks_i]; ks_i++;
		}
		if (hold_deadline && t >= hold_deadline) { hold_deadline = 0; tap_commit(); menu_open(MENU_OPTIONS); }
		if (exit_requested) return 0;
		if (tap_key >= 0 && t >= tap_deadline) tap_commit();
		if (t - last_status >= 1000) { last_status = t; dirty = 1; }
		if (need_redraw) { redraw_all(); need_redraw = 0; dirty = 1; }
		if (screen_on && !lid_closed && screen_timeout_ms > 0 && t - last_input > screen_timeout_ms) set_backlight(0);
		if (dirty && screen_on && t - last_flush >= 30) { flush(); last_flush = t; }
		if (quit_at && t >= quit_at) { flush(); return 0; }
	}
}
