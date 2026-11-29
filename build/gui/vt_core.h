/* One terminal: a shell on a pty, its libvterm screen and scrollback, and drawing its cells with the Terminus
 * fonts (font.h) into a 32-bit pixel buffer. Shared by the GUI's Terminal (build/gui/terminal.c) and the recovery
 * console (flipterm.c); docs/ui/terminal.md. Header-only: each program includes it once.
 *
 * A terminal ends when its shell ends (vt_reap), never on a hangup of its line: login hangs its new line up as it
 * starts (vhangup), which the master sees as POLLHUP and EIO for a moment (vt_pump leaves the line out for 50 ms). */
#ifndef VT_CORE_H
#define VT_CORE_H
#define _GNU_SOURCE
#include "../tools/flip-ui-hook.h"
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pty.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#include <vterm.h>
#include "font_terminus.h"

#define VT_SB 500                          /* scrollback lines kept per terminal */
enum { VT_SMALL, VT_MEDIUM, VT_LARGE, VT_SIZES };      /* fonts[] of font.h: 6x12, 8x16, 10x20 */

struct vt;
struct vt_view {                           /* what the owner draws with; called from libvterm's callbacks */
	void (*damage)(struct vt *t, int start_row, int end_row, int start_col, int end_col);
	void (*bell)(struct vt *t);
};
struct vt {
	VTerm *vt;
	VTermScreen *screen;
	int pty, number, rows, cols;
	pid_t child;
	VTermPos cursor;
	int cursor_visible, altscreen;
	VTermScreenCell *sb_line[VT_SB];
	int sb_cols[VT_SB], sb_count, sb_next;
	int scroll_off;                        /* lines scrolled back; 0 = live */
	bool dead;                             /* its shell has ended (vt_reap) */
	long long hup_until, started;
	const struct vt_view *view;
	void *owner;
};

static inline long long vt_now_ms(void)
{
	struct timespec ts;
	clock_gettime(CLOCK_MONOTONIC, &ts);
	return ts.tv_sec * 1000LL + ts.tv_nsec / 1000000;
}

static void vt_write(struct vt *t, const char *s, size_t n)
{
	while (n > 0 && t->pty >= 0) {
		ssize_t w = write(t->pty, s, n);
		if (w < 0) { if (errno == EINTR) continue; return; }
		s += w; n -= (size_t)w;
	}
}
static void vt_out(const char *s, size_t len, void *user) { vt_write(user, s, len); }

static int vt_cb_damage(VTermRect r, void *u)
{
	struct vt *t = u;
	if (t->view && t->view->damage) t->view->damage(t, r.start_row, r.end_row, r.start_col, r.end_col);
	return 1;
}
static int vt_cb_movecursor(VTermPos pos, VTermPos old, int visible, void *u)
{
	struct vt *t = u;
	t->cursor = pos; t->cursor_visible = visible;
	if (t->view && t->view->damage) {
		t->view->damage(t, old.row, old.row + 1, old.col, old.col + 1);
		t->view->damage(t, pos.row, pos.row + 1, pos.col, pos.col + 1);
	}
	return 1;
}
static int vt_cb_settermprop(VTermProp prop, VTermValue *val, void *u)
{
	struct vt *t = u;
	if (prop == VTERM_PROP_CURSORVISIBLE) t->cursor_visible = val->boolean;
	if (prop == VTERM_PROP_ALTSCREEN) { t->altscreen = val->boolean; t->scroll_off = 0; }
	if (t->view && t->view->damage) t->view->damage(t, 0, t->rows, 0, t->cols);
	return 1;
}
static int vt_cb_bell(void *u) { struct vt *t = u; if (t->view && t->view->bell) t->view->bell(t); return 1; }
static int vt_cb_pushline(int cols, const VTermScreenCell *cells, void *u)
{
	struct vt *t = u;
	VTermScreenCell *copy = malloc(sizeof *copy * (size_t)cols);
	if (!copy) return 0;
	memcpy(copy, cells, sizeof *copy * (size_t)cols);
	free(t->sb_line[t->sb_next]);
	t->sb_line[t->sb_next] = copy;
	t->sb_cols[t->sb_next] = cols;
	t->sb_next = (t->sb_next + 1) % VT_SB;
	if (t->sb_count < VT_SB) t->sb_count++;
	if (t->scroll_off && t->scroll_off < t->sb_count) t->scroll_off++;   /* keep the view still */
	return 1;
}
/* No sb_popline: a taller screen (smaller text) gets blank lines below and does not take lines back from the
 * scrollback; taking them back undid a cleared screen (the login banner came back above the prompt). */
static const VTermScreenCallbacks vt_callbacks = {
	.sb_pushline = vt_cb_pushline, .damage = vt_cb_damage, .movecursor = vt_cb_movecursor,
	.settermprop = vt_cb_settermprop, .bell = vt_cb_bell,
};

static void vt_winsize(struct vt *t, const struct font *f)
{
	struct winsize ws = { .ws_row = (unsigned short)t->rows, .ws_col = (unsigned short)t->cols,
		.ws_xpixel = (unsigned short)(t->cols * f->w), .ws_ypixel = (unsigned short)(t->rows * f->h) };
	if (t->pty >= 0) ioctl(t->pty, TIOCSWINSZ, &ws);   /* the kernel tells the foreground program (SIGWINCH) */
}

/* A new terminal running argv with the size of `rows` x `cols` in font f. first: the text menu may open in it
 * (FLIP_MENU_RAN is set for every other terminal). */
static struct vt *vt_new(int rows, int cols, const struct font *f, char *const argv[], bool first,
			 const struct vt_view *view, void *owner)
{
	struct vt *t = calloc(1, sizeof *t);
	if (!t) return NULL;
	t->rows = rows; t->cols = cols; t->view = view; t->owner = owner; t->cursor_visible = 1; t->pty = -1;
	t->vt = vterm_new(rows, cols);
	if (!t->vt) { free(t); return NULL; }
	vterm_set_utf8(t->vt, 1);
	vterm_output_set_callback(t->vt, vt_out, t);
	t->screen = vterm_obtain_screen(t->vt);
	vterm_screen_set_callbacks(t->screen, &vt_callbacks, t);
	vterm_screen_enable_altscreen(t->screen, 1);
	/* no reflow: libvterm 0.3.3's reflow, narrowing lines a clear had erased after they wrapped (the login
	 * banner), drew cells of no character in random colours (seen on the phone). Lines on the screen keep
	 * their wrapping when the size changes; programs redraw on SIGWINCH. */
	vterm_screen_enable_reflow(t->screen, false);
	VTermColor fg, bg;
	vterm_color_rgb(&fg, 0xd0, 0xd0, 0xd0);
	vterm_color_rgb(&bg, 0, 0, 0);
	vterm_state_set_default_colors(vterm_obtain_state(t->vt), &fg, &bg);
	vterm_screen_reset(t->screen, 1);
	struct winsize ws = { .ws_row = (unsigned short)rows, .ws_col = (unsigned short)cols,
		.ws_xpixel = (unsigned short)(cols * f->w), .ws_ypixel = (unsigned short)(rows * f->h) };
	t->child = forkpty(&t->pty, NULL, NULL, &ws);
	if (t->child < 0) { vterm_free(t->vt); free(t); return NULL; }
	if (t->child == 0) {
		char n[16];
		closefrom(3);                          /* nothing of the owner's (screen, keys, sockets) reaches the shell */
		signal(SIGPIPE, SIG_DFL); signal(SIGCHLD, SIG_DFL);
		setenv("TERM", "xterm-256color", 1);
		setenv("FLIPTERM", "1", 1);            /* the login profile: the short prompt, the text menu */
		if (!first) setenv("FLIP_MENU_RAN", "1", 1);
		snprintf(n, sizeof n, "%d", cols); setenv("COLUMNS", n, 1);
		snprintf(n, sizeof n, "%d", rows); setenv("LINES", n, 1);
		/* not root (the GUI as flip-ui): login, a root shell, runs in flip-hookd on this pty;
		 * root (flipterm, the recovery console) starts it itself and never depends on the broker */
		if (geteuid() && ui_hook_find(argv)) _exit(ui_hook_exit_code(ui_hook_run(argv, NULL, 0)));
		execvp(argv[0], argv);
		perror(argv[0]);
		_exit(127);
	}
	fcntl(t->pty, F_SETFL, O_NONBLOCK);
	fcntl(t->pty, F_SETFD, FD_CLOEXEC);
	t->started = vt_now_ms();
	return t;
}

static void vt_free(struct vt *t)
{
	if (!t) return;
	if (t->pty >= 0) close(t->pty);
	if (t->child > 0 && !t->dead) { kill(-t->child, SIGHUP); kill(t->child, SIGHUP); }
	for (int k = 0; k < VT_SB; k++) free(t->sb_line[k]);
	vterm_free(t->vt);
	free(t);
}

static void vt_resize(struct vt *t, int rows, int cols, const struct font *f)
{
	t->rows = rows; t->cols = cols; t->scroll_off = 0;
	vterm_set_size(t->vt, rows, cols);
	vt_winsize(t, f);
}

/* Read what the shell wrote (at most 64 KiB, so a busy shell cannot keep the keys waiting; all of it once the shell
 * has ended). A hung-up line is left out of polling for 50 ms. Returns true when something was read. */
static bool vt_pump(struct vt *t, short revents)
{
	char buf[4096];
	ssize_t r = 0;
	bool any = false;
	for (int k = 0; (k < 16 || t->dead) && (r = read(t->pty, buf, sizeof buf)) > 0; k++) {
		vterm_input_write(t->vt, buf, (size_t)r);
		any = true;
	}
	if (!t->dead && ((revents & (POLLHUP | POLLERR)) || (r < 0 && errno == EIO))) t->hup_until = vt_now_ms() + 50;
	return any;
}

/* Wait for every ended child; mark the terminal whose shell it was. Returns how many terminals ended. Only for a
 * program whose children are all terminals (flipterm): the GUI watches each shell with plat_watch_child instead. */
static inline int vt_reap(struct vt *const *terms, int n)
{
	int ended = 0;
	pid_t pid;
	while ((pid = waitpid(-1, NULL, WNOHANG)) > 0)
		for (int i = 0; i < n; i++) if (terms[i]->child == pid) { terms[i]->dead = true; ended++; }
	return ended;
}

/* The cell at a row of the view (scrolled back by scroll_off) */
static int vt_view_cell(struct vt *t, int row, int col, VTermScreenCell *c)
{
	int line = row - t->scroll_off;
	if (line >= 0) return vterm_screen_get_cell(t->screen, (VTermPos){ .row = line, .col = col }, c);
	int age = -line;
	if (age > t->sb_count) return 0;
	int slot = (t->sb_next - age + VT_SB) % VT_SB;
	if (col < t->sb_cols[slot]) { *c = t->sb_line[slot][col]; return 1; }
	memset(c, 0, sizeof *c);
	vterm_state_get_default_colors(vterm_obtain_state(t->vt), &c->fg, &c->bg);
	return 1;
}

static int vt_glyph(const struct font *f, uint32_t cp)
{
	int lo = 0, hi = f->n - 1;
	while (lo <= hi) {
		int mid = (lo + hi) / 2;
		if (f->cp[mid] == cp) return mid;
		if (f->cp[mid] < cp) lo = mid + 1; else hi = mid - 1;
	}
	return cp == '?' ? 0 : vt_glyph(f, '?');
}

/* One glyph at (x0, y0) of a buffer of 0xAARRGGBB pixels with `stride` pixels a line */
static void vt_put_glyph(uint32_t *px, int stride, const struct font *f, int x0, int y0, uint32_t cp,
			 uint32_t fg, uint32_t bg, bool underline)
{
	const unsigned short *bits = f->bits + vt_glyph(f, cp ? cp : ' ') * f->h;
	for (int y = 0; y < f->h; y++) {
		unsigned short row = underline && y == f->h - 1 ? 0xffff : bits[y];
		uint32_t *line = px + (y0 + y) * stride + x0;
		for (int x = 0; x < f->w; x++) line[x] = (row & (0x8000 >> x)) ? fg : bg;
	}
}

/* Draw the view's cell (row, col) of t at its place in the buffer */
static void vt_draw_cell(struct vt *t, const struct font *f, uint32_t *px, int stride, int row, int col)
{
	VTermScreenCell c;
	if (row < 0 || col < 0 || row >= t->rows || col >= t->cols || !vt_view_cell(t, row, col, &c)) return;
	VTermColor fg = c.fg, bg = c.bg;
	vterm_screen_convert_color_to_rgb(t->screen, &fg);
	vterm_screen_convert_color_to_rgb(t->screen, &bg);
	uint32_t a = 0xff000000u | (uint32_t)fg.rgb.red << 16 | (uint32_t)fg.rgb.green << 8 | fg.rgb.blue;
	uint32_t b = 0xff000000u | (uint32_t)bg.rgb.red << 16 | (uint32_t)bg.rgb.green << 8 | bg.rgb.blue;
	if (c.attrs.reverse ^ (t->cursor_visible && !t->scroll_off && row == t->cursor.row && col == t->cursor.col)) {
		uint32_t x = a; a = b; b = x;
	}
	vt_put_glyph(px, stride, f, col * f->w, row * f->h, c.chars[0], a, b, c.attrs.underline);
}

/* The command in the terminal's foreground ("bash", "vim") */
static void vt_command(struct vt *t, char *out, size_t size)
{
	snprintf(out, size, "%s", "shell");
	pid_t pg = t->pty >= 0 ? tcgetpgrp(t->pty) : -1;
	char path[40];
	snprintf(path, sizeof path, "/proc/%d/comm", pg > 0 ? (int)pg : (int)t->child);
	FILE *fp = fopen(path, "r");
	if (fp) { if (fgets(out, (int)size, fp)) out[strcspn(out, "\n")] = 0; fclose(fp); }
}
#endif
