/* Terminal, an app of the GUI (docs/ui/terminal.md): up to eight terminals, each a shell on its own pty
 * (build/flipterm/vt_core.h), drawn with the Terminus fonts into one canvas under the GUI's own status bar, title and
 * soft keys. Options (the left soft key, as everywhere) lists the terminals and offers New terminal, Close terminal,
 * Zoom in, Zoom out and Keys; Back (the right soft key) leaves and the terminals live on until their shells end or
 * the GUI does; the Clear key is Backspace.
 * The shells' output wakes the GUI through its event loop (plat_watch_fd), their ends through plat_watch_child:
 * no timer. Keys as in every text field: digits multi-tap (abc, Abc, ABC, 123), # the input mode, 0 a space,
 * * and Messages the symbols, Call Esc, OK Enter; the volume keys scroll back. */
#include "flipui.h"
#include "vt_core.h"
#include <poll.h>

#include "multitap.h"
enum { MAX_TERMS = 8, SETTINGS_ZOOM_DEFAULT = VT_MEDIUM };
static char *login_argv[] = { "/bin/login", "-p", "-f", "root", NULL };

static struct vt *terms[MAX_TERMS];
static int nterms;
static struct vt *cur;
static page_t *page;                        /* the Terminal page while it is on the stack */
static lv_obj_t *canvas;
static uint32_t *pixels;
static int width, height;                   /* the canvas: the page's content area */
static int zoom = -1;                       /* VT_SMALL .. VT_LARGE; -1: not read yet */
static int rows_of(void) { return height / fonts[zoom].h; }
static int cols_of(void) { return width / fonts[zoom].w; }

/* input: multi-tap as the GUI's fields, sent to the shell */
enum { M_abc, M_Abc, M_ABC, M_123, M_COUNT };
static const char *mode_name[M_COUNT] = { "abc", "Abc", "ABC", "123" };
static int mode = M_abc;
static int tap_key = -1, tap_idx;
static long long tap_deadline;
static bool ctrl_next, alt_next;           /* Keys › Ctrl / Alt: the next key is sent with it */

static void title_update(void);
static void redraw(void);

static int index_of(struct vt *t) { for (int i = 0; i < nterms; i++) if (terms[i] == t) return i; return -1; }

/* ------------------------------------------------------------------ drawing */
static void view_damage(struct vt *t, int r0, int r1, int c0, int c1)
{
	if (t != cur || !canvas || !pixels) return;
	if (t->scroll_off) { redraw(); return; }
	const struct font *f = &fonts[zoom];
	for (int r = r0; r < r1; r++) for (int c = c0; c < c1; c++) vt_draw_cell(t, f, pixels, width, r, c);
	lv_area_t at, a;                                    /* lv_obj_invalidate_area takes the screen's coordinates */
	lv_obj_get_coords(canvas, &at);
	a = (lv_area_t){ at.x1 + c0 * f->w, at.y1 + r0 * f->h, at.x1 + c1 * f->w - 1, at.y1 + r1 * f->h - 1 };
	lv_obj_invalidate_area(canvas, &a);
}
static const struct vt_view view = { .damage = view_damage };

static void redraw(void)
{
	if (!canvas || !pixels || !cur) return;
	for (int i = 0; i < width * height; i++) pixels[i] = 0xff000000u;
	for (int r = 0; r < cur->rows; r++) for (int c = 0; c < cur->cols; c++)
		vt_draw_cell(cur, &fonts[zoom], pixels, width, r, c);
	lv_obj_invalidate(canvas);
}

static void title_update(void)
{
	if (!page) return;
	char title[48], badge[16];
	int n = snprintf(title, sizeof title, "Terminal");
	if (nterms > 1) n += snprintf(title + n, sizeof title - (size_t)n, " %d/%d", index_of(cur) + 1, nterms);
	if (cur && cur->scroll_off) snprintf(title + n, sizeof title - (size_t)n, "  \xe2\x86\x91%d", cur->scroll_off);
	page_set_title(page, title);
	snprintf(badge, sizeof badge, "%s%s%s", ctrl_next ? "Ctrl " : alt_next ? "Alt " : "", mode_name[mode], "");
	page_set_input_badge(page, badge);                  /* the mode where every field shows it */
}

/* ------------------------------------------------------------------ shells */
static void term_close(struct vt *t);

static void pty_ready(int fd, short events, void *user);
static void rewatch(lv_timer_t *timer)
{
	struct vt *t = lv_timer_get_user_data(timer);
	lv_timer_delete(timer);
	if (index_of(t) >= 0 && !t->dead) plat_watch_fd(t->pty, pty_ready, t);
}
static void pty_ready(int fd, short events, void *user)
{
	(void)fd;
	struct vt *t = user;
	vt_pump(t, events);
	if (t->hup_until && !t->dead) {                     /* login's vhangup: leave the line out for 50 ms */
		t->hup_until = 0;
		plat_unwatch_fd(t->pty);
		lv_timer_t *timer = lv_timer_create(rewatch, 50, t);
		lv_timer_set_repeat_count(timer, 1);
		lv_timer_set_auto_delete(timer, false);
	}
}
static void shell_ended(int status, void *user)
{
	(void)status;
	struct vt *t = user;
	if (index_of(t) < 0) return;
	t->dead = true;
	vt_pump(t, 0);                                      /* its last output */
	term_close(t);
}

static struct vt *term_new(void)
{
	if (nterms >= MAX_TERMS) { shell_toast("Eight terminals are open"); return NULL; }
	int used = 0;
	for (int i = 0; i < nterms; i++) used |= 1 << terms[i]->number;
	/* FLIP_TERMINAL_COMMAND (host captures and tests): sh -c COMMAND in place of the login shell */
	static char *test_argv[] = { "/bin/sh", "-c", NULL, NULL };
	test_argv[2] = getenv("FLIP_TERMINAL_COMMAND");
	struct vt *t = vt_new(rows_of(), cols_of(), &fonts[zoom], test_argv[2] ? test_argv : login_argv, false, &view, NULL);
	if (!t) { shell_toast("Terminal unavailable"); return NULL; }
	for (t->number = 1; used & 1 << t->number; t->number++) {}
	if (!plat_watch_fd(t->pty, pty_ready, t) || !plat_watch_child(t->child, shell_ended, t)) {
		plat_unwatch_fd(t->pty);
		vt_free(t);
		shell_toast("Terminal unavailable");
		return NULL;
	}
	terms[nterms++] = t;
	return t;
}

static void show(struct vt *t)
{
	if (!t) return;
	cur = t;
	tap_key = -1;
	title_update();
	redraw();
}

static void term_close(struct vt *t)
{
	int i = index_of(t);
	if (i < 0) return;
	plat_unwatch_fd(t->pty);
	memmove(terms + i, terms + i + 1, sizeof *terms * (size_t)(nterms - i - 1));
	nterms--;
	if (cur == t) cur = nterms ? terms[i < nterms ? i : nterms - 1] : NULL;
	vt_free(t);                                         /* a live shell is hung up; plat_watch_child reaps it */
	if (!nterms) { if (page && page == page_top()) page_pop(); return; }
	show(cur);
}

/* ------------------------------------------------------------------ zoom */
static void zoom_apply(int size)
{
	if (size < VT_SMALL || size > VT_LARGE || size == zoom) return;
	zoom = size;
	settings_write_int("terminal_text_size", zoom);
	for (int i = 0; i < nterms; i++) vt_resize(terms[i], rows_of(), cols_of(), &fonts[zoom]);
	redraw();
}
static void zoom_in(void *user) { (void)user; zoom_apply(zoom + 1); }
static void zoom_out(void *user) { (void)user; zoom_apply(zoom - 1); }
int terminal_text_size(void) { return settings_read_int("terminal_text_size", SETTINGS_ZOOM_DEFAULT); }
void terminal_set_text_size(int size) { if (zoom < 0) settings_write_int("terminal_text_size", size); else zoom_apply(size); }

/* ------------------------------------------------------------------ keys */
/* A character (c) or a key (k, when c is 0) to the shell, with Ctrl or Alt when Keys armed them */
static void term_send(uint32_t c, VTermKey k)
{
	if (!cur) return;
	VTermModifier m = (ctrl_next ? VTERM_MOD_CTRL : 0) | (alt_next ? VTERM_MOD_ALT : 0);
	if (c) vterm_keyboard_unichar(cur->vt, c, m); else vterm_keyboard_key(cur->vt, k, m);
	if (ctrl_next || alt_next) { ctrl_next = alt_next = false; title_update(); }
}
static void send_char(uint32_t c) { term_send(c, VTERM_KEY_NONE); }
static void send_key(VTermKey k) { term_send(0, k); }

static void tap_done(void)
{
	if (tap_key >= 0 && mode == M_Abc) { mode = M_abc; title_update(); }   /* Abc: only the first letter */
	tap_key = -1;
}
/* One multi-tap press: the GUI's letter sets (shell_multitap_set); the same key again in time replaces the last
 * character (a Backspace, then the next one). With Ctrl or Alt pending the first letter goes at once. */
static void tap(int key)
{
	long long now = vt_now_ms();
	const char *set = shell_multitap_set(key);
	bool again = tap_key == key && now < tap_deadline && !ctrl_next && !alt_next;
	if (again) { tap_idx++; vt_write(cur, "\x7f", 1); }
	else { tap_done(); tap_key = key; tap_idx = 0; }
	tap_deadline = now + MULTITAP_MS;
	uint32_t c = (unsigned char)set[tap_idx % strlen(set)];
	if ((mode == M_ABC || mode == M_Abc) && c >= 'a' && c <= 'z') c -= 32;
	send_char(c);
}

/* A symbol from the Symbols table: its characters to the shell (the new line as Enter) */
static void terminal_symbol(const char *text, void *user)
{
	(void)user;
	if (!strcmp(text, "\n")) { send_key(VTERM_KEY_ENTER); return; }
	for (const unsigned char *s = (const unsigned char *)text; *s;) {
		uint32_t c = *s++;
		if (c >= 0xc0) {
			int more = c >= 0xf0 ? 3 : c >= 0xe0 ? 2 : 1;
			c &= 0x3f >> more;
			while (more-- && (*s & 0xc0) == 0x80) c = c << 6 | (*s++ & 0x3f);
		}
		send_char(c);
	}
}

static void scroll(int lines)
{
	if (!cur || cur->altscreen) return;
	cur->scroll_off += lines;
	if (cur->scroll_off > cur->sb_count) cur->scroll_off = cur->sb_count;
	if (cur->scroll_off < 0) cur->scroll_off = 0;
	title_update();
	redraw();
}

static bool on_key(page_t *p, int code)
{
	(void)p;
	if (!cur) return false;
	if (code == K_VOLUP || code == K_VOLDOWN) { scroll(code == K_VOLUP ? cur->rows / 2 : -cur->rows / 2); return true; }
	if (code == K_SOFT_RIGHT) { tap_done(); page_pop(); return true; }   /* Back: leave; the terminals live on */
	if (cur->scroll_off) { cur->scroll_off = 0; title_update(); redraw(); }
	if (code >= K_1 && code <= K_0) {
		int d = code == K_0 ? 0 : code - K_1 + 1;
		if (mode == M_123) { tap_done(); send_char('0' + (uint32_t)d); }
		else if (d == 0) { tap_done(); send_char(' '); }
		else tap(d);
		return true;
	}
	if (code == K_STAR) {                                       /* stock: * opens the symbols */
		tap_done();
		if (mode == M_123) send_char('*'); else page_symbols(true, terminal_symbol, NULL);
		return true;
	}
	if (code == K_MESSAGES) { tap(10); return true; }
	if (code == K_POUND) {
		tap_done();
		if (mode == M_123) send_char('#');
		else { mode = (mode + 1) % M_COUNT; title_update(); }
		return true;
	}
	tap_done();
	switch (code) {
	case K_OK: send_key(VTERM_KEY_ENTER); return true;
	case K_BACK: send_key(VTERM_KEY_BACKSPACE); return true;            /* the Clear key deletes, as in a field */
	case K_UP: send_key(VTERM_KEY_UP); return true;
	case K_DOWN: send_key(VTERM_KEY_DOWN); return true;
	case K_LEFT: send_key(VTERM_KEY_LEFT); return true;
	case K_RIGHT: send_key(VTERM_KEY_RIGHT); return true;
	case K_CALL: send_key(VTERM_KEY_ESCAPE); return true;
	}
	return false;
}

/* ------------------------------------------------------------------ Keys: what a shell needs and the keypad lacks */
struct key_choice { const char *label; VTermKey key; uint32_t ctrl; };
static const struct key_choice key_choices[] = {
	{ "Tab", VTERM_KEY_TAB, 0 }, { "Esc", VTERM_KEY_ESCAPE, 0 }, { "Ctrl (next key)", 0, 1 }, { "Alt (next key)", 0, 2 },
	{ "Ctrl-C", 0, 'c' }, { "Ctrl-D", 0, 'd' }, { "Ctrl-Z", 0, 'z' }, { "Ctrl-L", 0, 'l' },
	{ "Home", VTERM_KEY_HOME, 0 }, { "End", VTERM_KEY_END, 0 }, { "Page up", VTERM_KEY_PAGEUP, 0 },
	{ "Page down", VTERM_KEY_PAGEDOWN, 0 }, { "Insert", VTERM_KEY_INS, 0 }, { "Delete", VTERM_KEY_DEL, 0 },
	{ "F1", VTERM_KEY_FUNCTION(1), 0 }, { "F2", VTERM_KEY_FUNCTION(2), 0 }, { "F3", VTERM_KEY_FUNCTION(3), 0 },
	{ "F4", VTERM_KEY_FUNCTION(4), 0 }, { "F5", VTERM_KEY_FUNCTION(5), 0 }, { "F6", VTERM_KEY_FUNCTION(6), 0 },
	{ "F7", VTERM_KEY_FUNCTION(7), 0 }, { "F8", VTERM_KEY_FUNCTION(8), 0 }, { "F9", VTERM_KEY_FUNCTION(9), 0 },
	{ "F10", VTERM_KEY_FUNCTION(10), 0 }, { "F11", VTERM_KEY_FUNCTION(11), 0 }, { "F12", VTERM_KEY_FUNCTION(12), 0 },
};
enum { KEY_CHOICES = sizeof key_choices / sizeof key_choices[0] };
static void key_chosen(void *user)
{
	const struct key_choice *k = user;
	if (!cur) return;
	if (k->ctrl == 1) { ctrl_next = true; title_update(); }
	else if (k->ctrl == 2) { alt_next = true; title_update(); }
	else if (k->ctrl) { ctrl_next = true; send_char(k->ctrl); }
	else send_key(k->key);
}
static void keys_open(void *user)
{
	(void)user;
	static struct page_option items[KEY_CHOICES];
	for (unsigned i = 0; i < KEY_CHOICES; i++) items[i] = (struct page_option){ NULL, key_choices[i].label, key_chosen };
	static void *users[KEY_CHOICES];
	for (unsigned i = 0; i < KEY_CHOICES; i++) users[i] = (void *)&key_choices[i];
	page_options_each(items, KEY_CHOICES, users);
}

/* ------------------------------------------------------------------ Options */
static void choose_terminal(void *user) { show(terms[(intptr_t)user]); }
static void new_terminal(void *user) { (void)user; show(term_new()); }
static void close_confirmed(void *user) { struct vt *t = user; if (index_of(t) >= 0) term_close(t); }
static void close_terminal(void *user)
{
	(void)user;
	if (!cur) return;
	char what[40], command[24];
	vt_command(cur, command, sizeof command);
	snprintf(what, sizeof what, "%d  %s", index_of(cur) + 1, command);
	page_confirm_choice("Close terminal?", what, "Close", close_confirmed, NULL, cur, true);
}
static void options(page_t *p)
{
	(void)p;
	static char labels[MAX_TERMS][40];
	static struct page_option items[MAX_TERMS + 5];
	static void *users[MAX_TERMS + 5];
	unsigned n = 0;
	tap_done();
	for (int i = 0; nterms > 1 && i < nterms; i++) {          /* the terminals, when there is more than one */
		char command[24];
		vt_command(terms[i], command, sizeof command);
		snprintf(labels[i], sizeof labels[i], "%d  %s%s", i + 1, command, terms[i] == cur ? "  \xe2\x80\xa2" : "");
		items[n] = (struct page_option){ NULL, labels[i], choose_terminal }; users[n++] = (void *)(intptr_t)i;
	}
	items[n] = (struct page_option){ NULL, "Keys", keys_open }; users[n++] = NULL;
	if (nterms < MAX_TERMS) { items[n] = (struct page_option){ NULL, "New terminal", new_terminal }; users[n++] = NULL; }
	items[n] = (struct page_option){ NULL, "Close terminal", close_terminal }; users[n++] = NULL;
	if (zoom < VT_LARGE) { items[n] = (struct page_option){ NULL, "Zoom in", zoom_in }; users[n++] = NULL; }
	if (zoom > VT_SMALL) { items[n] = (struct page_option){ NULL, "Zoom out", zoom_out }; users[n++] = NULL; }
	page_options_each(items, n, users);
}

/* ------------------------------------------------------------------ the page */
static void on_destroy(page_t *p)
{
	(void)p;
	page = NULL; canvas = NULL; pixels = NULL;            /* page_canvas frees its pixels with the canvas */
	tap_done();
}

void terminal_close_all(void) { while (nterms) term_close(terms[nterms - 1]); }
void terminal_open(void)
{
	if (zoom < 0) zoom = terminal_text_size();
	if (zoom < VT_SMALL || zoom > VT_LARGE) zoom = SETTINGS_ZOOM_DEFAULT;
	page = page_push("Terminal");
	page->on_key = on_key;
	page->on_left = options;
	page->on_destroy = on_destroy;
	page->volume_keys = true;
	canvas = page_canvas(page, &pixels, &width, &height);
	if (!canvas) { page_pop(); return; }
	page_set_softkeys(page, "Options", "Enter", "Back");
	for (int i = 0; i < nterms; i++)                    /* the size of a page may differ from the last one's */
		if (terms[i]->rows != rows_of() || terms[i]->cols != cols_of()) vt_resize(terms[i], rows_of(), cols_of(), &fonts[zoom]);
	if (!nterms && !term_new()) { page_pop(); return; }
	show(cur ? cur : terms[0]);
}
