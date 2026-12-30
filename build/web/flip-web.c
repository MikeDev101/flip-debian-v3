/* The browser's picture and keys: a Wayland server for one client, Firefox, without a display of its own.
 *   flip-web CONTROL_FD PIXELS_FD WIDTH HEIGHT PROGRAM [ARGUMENT]...
 * What Firefox draws is put together into the memfd that flip-ui shows (flip-web-protocol.h); the pointer, keys and
 * text come from flip-ui. Addresses, titles and tabs go over a socket ($XDG_RUNTIME_DIR/flip-web.sock) to flip.cfg,
 * which runs inside Firefox. Only shared-memory buffers; one output, one seat. */
#define _GNU_SOURCE
#include "../tools/flip-web-protocol.h"
#include "sound.h"
#include "text-input-unstable-v3-server.h"
#include "xdg-shell-server.h"
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/input-event-codes.h>
#include <signal.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#include <wayland-server.h>
#include <xkbcommon/xkbcommon.h>

struct box { int x, y, w, h; };
struct region { bool empty; struct box box; };          /* its bounds: enough for where a surface takes the pointer */
enum role { NO_ROLE, TOPLEVEL, POPUP, SUBSURFACE, CURSOR };
struct surface {
	struct wl_list link;                            /* all of them, the lowest first */
	struct wl_resource *resource, *xdg, *shell;     /* shell: the toplevel or popup */
	enum role role;
	struct surface *parent;
	int x, y;                                       /* in the parent */
	struct box geometry;                            /* the window inside the surface */
	uint32_t *pixels; int w, h; bool opaque;
	struct wl_resource *buffer; struct wl_listener buffer_gone; bool attached;
	struct wl_list callbacks;
	struct region input, input_next; bool input_whole, input_whole_next;
	bool configured;
};
struct positioner { int w, h; struct box anchor_rect; uint32_t anchor, gravity; int dx, dy; };

static struct wl_display *display;
static struct wl_event_loop *loop;
static struct wl_list surfaces;
static struct wl_list pointers, keyboards; static struct wl_resource *text_input;
static struct surface *under, *key_focus;
static int control, width, height, keymap_fd; static size_t keymap_size;
static uint32_t *screen;
static bool dirty, waiting, text_on, text_on_next, pointer_shown;
static int px, py;
static uint32_t text_done, clicked_at; static bool clicked; static int text_purpose; static char text_held[FWEB_TEXT]; static int text_cursor;
static pid_t browser;
static int script = -1; static struct wl_event_source *script_source;
static char script_in[8192]; static size_t script_used;

#define FRAME_MS 17                      /* no picture sooner after the last one: what the screen can show */
static uint32_t now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return (uint32_t)(t.tv_sec * 1000 + t.tv_nsec / 1000000); }
static uint32_t serial(void) { return wl_display_next_serial(display); }
static void tell(uint32_t type, int a, int b, int c, const char *text)
{
	struct fweb_message m = {.magic = FWEB_MAGIC, .type = type, .a = a, .b = b, .c = c};
	if (text) {                                     /* cut between characters, not inside one */
		size_t n = strnlen(text, sizeof m.text - 1);
		while (n && text[n] && ((unsigned char)text[n] & 0xc0) == 0x80) n--;
		memcpy(m.text, text, n);
	}
	if (send(control, &m, sizeof m, MSG_NOSIGNAL) < 0 && errno == EPIPE) wl_display_terminate(display);
}
static void destroy_resource(struct wl_client *c, struct wl_resource *r) { (void)c; wl_resource_destroy(r); }

/* ---- the picture ---- */
static void place(const struct surface *s, int *x, int *y)
{
	*x = *y = 0;
	for (; s; s = s->parent) {
		*x += s->x; *y += s->y;
		if (s->role == POPUP || s->role == TOPLEVEL) { *x -= s->geometry.x; *y -= s->geometry.y; }
		if (s->role == POPUP && s->parent) { *x += s->parent->geometry.x; *y += s->parent->geometry.y; }
	}
}
static bool shown(const struct surface *s)
{
	if (s->role == NO_ROLE || s->role == CURSOR || !s->pixels) return false;
	return s->role != SUBSURFACE || (s->parent && shown(s->parent));
}
static void draw(const struct surface *s)
{
	int x, y; place(s, &x, &y);
	int x1 = x < 0 ? 0 : x, x2 = x + s->w > width ? width : x + s->w;
	if (x2 <= x1) return;
	for (int row = y < 0 ? 0 : y; row < height && row < y + s->h; row++) {
		const uint32_t *in = s->pixels + (size_t)(row - y) * (size_t)s->w + (x1 - x);
		uint32_t *out = screen + row * width + x1;
		if (s->opaque) { memcpy(out, in, (size_t)(x2 - x1) * 4); continue; }
		for (int i = 0; i < x2 - x1; i++) {              /* premultiplied */
			uint32_t a = in[i] >> 24, back = 255 - a;
			if (!back) { out[i] = in[i]; continue; }
			uint32_t rb = (out[i] & 0xff00ff) * back, g = (out[i] & 0xff00) * back;
			out[i] = in[i] + ((((rb + 0x800080) >> 8) & 0xff00ff) | (((g + 0x8000) >> 8) & 0xff00));
		}
	}
}
/* An arrow, its tip at the pointer: X the outline, . the fill */
static const char *const arrow[] = {"X", "XX", "X.X", "X..X", "X...X", "X....X", "X.....X", "X......X", "X.......X", "X....XXXXX", "X..X..X",
	"X.X X..X", "XX  X..X", "X    X..X", "     X..X", "      XX"};
static void draw_pointer(void)
{
	for (unsigned row = 0; row < sizeof arrow / sizeof *arrow; row++)
		for (int i = 0; arrow[row][i]; i++) {
			int x = px + i, y = py + (int)row;
			if (arrow[row][i] != ' ' && x < width && y < height) screen[y * width + x] = arrow[row][i] == 'X' ? 0xff000000 : 0xffffffff;
		}
}
static void callbacks_send(struct surface *s)
{
	struct wl_resource *r, *next;
	wl_resource_for_each_safe(r, next, &s->callbacks) { wl_callback_send_done(r, now()); wl_resource_destroy(r); }
}
static uint32_t shown_at;
static void picture(void)
{
	if (!dirty || waiting) return;
	dirty = false; waiting = true;
	struct surface *s;
	memset(screen, 0xff, (size_t)(width * height) * 4);
	for (int popups = 0; popups < 2; popups++)              /* popups lie on top, whatever was made first */
		wl_list_for_each(s, &surfaces, link) {
			const struct surface *top = s;
			while (top->role == SUBSURFACE && top->parent) top = top->parent;
			if (shown(s) && (top->role == POPUP) == popups) draw(s);
		}
	if (pointer_shown) draw_pointer();
	shown_at = now(); tell(FWEB_FRAME, 0, 0, 0, NULL);
}
static bool beat_set; static struct wl_event_source *beat;
static void callbacks_all(void) { struct surface *s; wl_list_for_each(s, &surfaces, link) callbacks_send(s); }
static int beat_over(void *data) { (void)data; beat_set = false; if (!waiting) callbacks_all(); return 0; }     /* else with the ACK */
/* The next picture: after the ACK, and no sooner than the screen can show one (it does about 58 a second) */
static struct wl_event_source *pace;
static int next_picture(void *data) { (void)data; waiting = false; callbacks_all(); picture(); return 0; }
static void acknowledged(void)
{
	uint32_t gone = now() - shown_at;
	if (waiting && gone < FRAME_MS) wl_event_source_timer_update(pace, (int)(FRAME_MS - gone));
	else next_picture(NULL);
}

/* ---- pointer and keys ---- */
static bool takes(const struct surface *s, int x, int y)
{
	if (x < 0 || y < 0 || x >= s->w || y >= s->h) return false;
	if (s->input_whole) return true;
	const struct box *b = &s->input.box;
	return !s->input.empty && x >= b->x && y >= b->y && x < b->x + b->w && y < b->y + b->h;
}
static struct surface *surface_at(int x, int y)
{
	struct surface *s, *found = NULL;
	for (int popups = 1; popups >= 0 && !found; popups--)
		wl_list_for_each_reverse(s, &surfaces, link) {
			const struct surface *top = s; int sx, sy;
			while (top->role == SUBSURFACE && top->parent) top = top->parent;
			if (!shown(s) || (top->role == POPUP) != popups) continue;
			place(s, &sx, &sy);
			if (takes(s, x - sx, y - sy)) { found = s; break; }
		}
	return found;
}
/* GTK and Firefox each take a pointer and a keyboard from the seat, and each needs every event; a
 * second connection of its own (a probe of the display) must get none for another's surface. */
#define EACH(r, list, s) wl_resource_for_each(r, &(list)) if ((s) && wl_resource_get_client(r) == wl_resource_get_client((s)->resource))
static void pointers_frame(const struct surface *s) { struct wl_resource *r; EACH(r, pointers, s) if (wl_resource_get_version(r) >= WL_POINTER_FRAME_SINCE_VERSION) wl_pointer_send_frame(r); }
static void pointer_enter(struct wl_resource *r, int x, int y) { wl_pointer_send_enter(r, serial(), under->resource, wl_fixed_from_int(px - x), wl_fixed_from_int(py - y)); }
static void pointer_place(void)
{
	struct surface *s = pointer_shown ? surface_at(px, py) : NULL; int x = 0, y = 0;
	struct wl_resource *r;
	if (s) place(s, &x, &y);
	if (s != under) {
		if (under) { EACH(r, pointers, under) wl_pointer_send_leave(r, serial(), under->resource); pointers_frame(under); }
		under = s;
		if (s) EACH(r, pointers, s) pointer_enter(r, x, y);
	} else if (s) EACH(r, pointers, s) wl_pointer_send_motion(r, now(), wl_fixed_from_int(px - x), wl_fixed_from_int(py - y));
	if (s) pointers_frame(s);
}
static void popups_close(void)          /* a press beside an open list or menu closes it */
{
	struct surface *s, *next;
	wl_list_for_each_reverse_safe(s, next, &surfaces, link) if (s->role == POPUP && s->shell && s->pixels) xdg_popup_send_popup_done(s->shell);
}
static void button(uint32_t state)
{
	struct wl_resource *r; uint32_t n = serial();
	EACH(r, pointers, under) wl_pointer_send_button(r, n, now(), BTN_LEFT, state);
	pointers_frame(under);
}
static void click(void)
{
	pointer_place();
	const struct surface *top = under;
	while (top && top->role == SUBSURFACE) top = top->parent;
	if (!top || top->role != POPUP) popups_close();
	if (!under) return;
	clicked = true; clicked_at = now();
	button(WL_POINTER_BUTTON_STATE_PRESSED); button(WL_POINTER_BUTTON_STATE_RELEASED);
}
static void scroll(int dx, int dy)
{
	struct wl_resource *r;
	if (!under) { bool was = pointer_shown; pointer_shown = true; pointer_place(); pointer_shown = was; }
	if (!under) return;
	EACH(r, pointers, under) {
		if (wl_resource_get_version(r) >= WL_POINTER_AXIS_SOURCE_SINCE_VERSION) wl_pointer_send_axis_source(r, WL_POINTER_AXIS_SOURCE_CONTINUOUS);     /* pixels, not wheel steps */
		if (dy) wl_pointer_send_axis(r, now(), WL_POINTER_AXIS_VERTICAL_SCROLL, wl_fixed_from_int(dy));
		if (dx) wl_pointer_send_axis(r, now(), WL_POINTER_AXIS_HORIZONTAL_SCROLL, wl_fixed_from_int(dx));
	}
	pointers_frame(under);
}
static void key(uint32_t code)
{
	struct wl_resource *r; uint32_t n = serial();
	if (!key_focus) return;
	EACH(r, keyboards, key_focus) wl_keyboard_send_key(r, n, now(), code, WL_KEYBOARD_KEY_STATE_PRESSED);
	EACH(r, keyboards, key_focus) wl_keyboard_send_key(r, n, now(), code, WL_KEYBOARD_KEY_STATE_RELEASED);
}
static void keyboard_enter(struct wl_resource *r)
{
	struct wl_array none; wl_array_init(&none);
	wl_keyboard_send_enter(r, serial(), key_focus->resource, &none);
	wl_keyboard_send_modifiers(r, serial(), 0, 0, 0, 0);
}
static void focus_keys(struct surface *s)
{
	struct wl_resource *r;
	if (key_focus == s) return;
	if (key_focus) {
		EACH(r, keyboards, key_focus) wl_keyboard_send_leave(r, serial(), key_focus->resource);
		if (text_input) zwp_text_input_v3_send_leave(text_input, key_focus->resource);
	}
	key_focus = s;
	if (!s) return;
	EACH(r, keyboards, key_focus) keyboard_enter(r);
	if (text_input) zwp_text_input_v3_send_enter(text_input, s->resource);
}
/* The field's text is replaced: what lies around the cursor goes, the new text comes. */
static void fill(const char *text, bool enter)
{
	if (text_input && text_on) {
		uint32_t before = (uint32_t)text_cursor, after = (uint32_t)strlen(text_held) - before;
		if (before || after) zwp_text_input_v3_send_delete_surrounding_text(text_input, before, after);
		zwp_text_input_v3_send_commit_string(text_input, text);
		zwp_text_input_v3_send_done(text_input, text_done);
	}
	if (enter) key(KEY_ENTER);
}

/* ---- surfaces ---- */
static void buffer_gone(struct wl_listener *l, void *data) { (void)data; struct surface *s = wl_container_of(l, s, buffer_gone); s->buffer = NULL; wl_list_remove(&l->link); wl_list_init(&l->link); }
static void surface_attach(struct wl_client *c, struct wl_resource *r, struct wl_resource *buffer, int32_t x, int32_t y)
{
	(void)c; (void)x; (void)y;
	struct surface *s = wl_resource_get_user_data(r);
	wl_list_remove(&s->buffer_gone.link); wl_list_init(&s->buffer_gone.link);
	s->buffer = buffer; s->attached = true;
	if (buffer) wl_resource_add_destroy_listener(buffer, &s->buffer_gone);
}
static void surface_nothing4(struct wl_client *c, struct wl_resource *r, int32_t x, int32_t y, int32_t w, int32_t h) { (void)c; (void)r; (void)x; (void)y; (void)w; (void)h; }
static void surface_nothing1(struct wl_client *c, struct wl_resource *r, int32_t n) { (void)c; (void)r; (void)n; }
static void surface_offset(struct wl_client *c, struct wl_resource *r, int32_t x, int32_t y) { (void)c; (void)r; (void)x; (void)y; }
static void unlisted(struct wl_resource *r) { wl_list_remove(wl_resource_get_link(r)); }
static void surface_frame(struct wl_client *c, struct wl_resource *r, uint32_t id)
{
	struct surface *s = wl_resource_get_user_data(r);
	struct wl_resource *callback = wl_resource_create(c, &wl_callback_interface, 1, id);
	if (!callback) { wl_client_post_no_memory(c); return; }
	wl_resource_set_implementation(callback, NULL, NULL, unlisted);
	wl_list_insert(s->callbacks.prev, wl_resource_get_link(callback));
}
static void surface_opaque(struct wl_client *c, struct wl_resource *r, struct wl_resource *region) { (void)c; (void)r; (void)region; }
static void surface_input(struct wl_client *c, struct wl_resource *r, struct wl_resource *region)
{
	(void)c; struct surface *s = wl_resource_get_user_data(r);
	s->input_whole_next = !region;
	if (region) s->input_next = *(struct region *)wl_resource_get_user_data(region);
}
static void take_buffer(struct surface *s)
{
	struct wl_shm_buffer *shm = s->buffer ? wl_shm_buffer_get(s->buffer) : NULL;
	if (!shm) { free(s->pixels); s->pixels = NULL; s->w = s->h = 0; return; }
	int w = wl_shm_buffer_get_width(shm), h = wl_shm_buffer_get_height(shm), stride = wl_shm_buffer_get_stride(shm);
	if (w != s->w || h != s->h || !s->pixels) {
		uint32_t *grown = realloc(s->pixels, (size_t)w * (size_t)h * 4);
		if (!grown) return;
		s->pixels = grown; s->w = w; s->h = h;
	}
	s->opaque = wl_shm_buffer_get_format(shm) == WL_SHM_FORMAT_XRGB8888;
	wl_shm_buffer_begin_access(shm);
	const char *in = wl_shm_buffer_get_data(shm);
	for (int y = 0; y < h; y++) memcpy(s->pixels + (size_t)y * (size_t)w, in + (size_t)y * (size_t)stride, (size_t)w * 4);
	wl_shm_buffer_end_access(shm);
	wl_buffer_send_release(s->buffer);
}
static void surface_commit(struct wl_client *c, struct wl_resource *r)
{
	(void)c; struct surface *s = wl_resource_get_user_data(r);
	s->input = s->input_next; s->input_whole = s->input_whole_next;
	if ((s->role == TOPLEVEL || s->role == POPUP) && !s->configured && s->xdg && s->shell) {
		s->configured = true;
		if (s->role == TOPLEVEL) {
			struct wl_array states; wl_array_init(&states);
			uint32_t *state = wl_array_add(&states, 2 * sizeof *state);
			if (state) { state[0] = XDG_TOPLEVEL_STATE_FULLSCREEN; state[1] = XDG_TOPLEVEL_STATE_ACTIVATED; }
			xdg_toplevel_send_configure(s->shell, width, height, &states);
			wl_array_release(&states);
		} else xdg_popup_send_configure(s->shell, s->x, s->y, s->geometry.w, s->geometry.h);
		xdg_surface_send_configure(s->xdg, serial());
	}
	bool was = shown(s);
	if (s->attached) { take_buffer(s); s->attached = false; dirty = true; }
	if (s->role == TOPLEVEL && !was && shown(s)) focus_keys(s);
	if (was != shown(s)) pointer_place();
	/* a commit that changes no pixels still gets its frame callback, a beat later, or the browser would wait for ever */
	if (!dirty && !waiting && !wl_list_empty(&s->callbacks) && !beat_set) { beat_set = true; wl_event_source_timer_update(beat, FRAME_MS); }
	picture();
}
static const struct wl_surface_interface surface_calls = {
	.destroy = destroy_resource, .attach = surface_attach, .damage = surface_nothing4, .frame = surface_frame, .set_opaque_region = surface_opaque,
	.set_input_region = surface_input, .commit = surface_commit, .set_buffer_transform = surface_nothing1, .set_buffer_scale = surface_nothing1,
	.damage_buffer = surface_nothing4, .offset = surface_offset};
static void surface_gone(struct wl_resource *r)
{
	struct surface *s = wl_resource_get_user_data(r), *other;
	wl_list_for_each(other, &surfaces, link) if (other->parent == s) other->parent = NULL;
	if (under == s) under = NULL;
	if (key_focus == s) key_focus = NULL;
	struct wl_resource *callback, *next;
	wl_resource_for_each_safe(callback, next, &s->callbacks) wl_resource_destroy(callback);
	if (s->xdg) wl_resource_set_user_data(s->xdg, NULL);
	if (s->shell) wl_resource_set_user_data(s->shell, NULL);
	wl_list_remove(&s->buffer_gone.link); wl_list_remove(&s->link);
	free(s->pixels); free(s);
	dirty = true; picture();
}
static void surface_new(struct wl_client *c, struct wl_resource *r, uint32_t id)
{
	struct surface *s = calloc(1, sizeof *s);
	if (s) s->resource = wl_resource_create(c, &wl_surface_interface, wl_resource_get_version(r), id);
	if (!s || !s->resource) { free(s); wl_client_post_no_memory(c); return; }
	s->input_whole = s->input_whole_next = true;
	wl_list_init(&s->callbacks); wl_list_init(&s->buffer_gone.link); s->buffer_gone.notify = buffer_gone;
	wl_list_insert(surfaces.prev, &s->link);
	wl_resource_set_implementation(s->resource, &surface_calls, s, surface_gone);
}
static void region_add(struct wl_client *c, struct wl_resource *r, int32_t x, int32_t y, int32_t w, int32_t h)
{
	(void)c; struct region *g = wl_resource_get_user_data(r); struct box *b = &g->box;
	if (w <= 0 || h <= 0) return;
	if (g->empty) { *b = (struct box){x, y, w, h}; g->empty = false; return; }
	int x2 = b->x + b->w > x + w ? b->x + b->w : x + w, y2 = b->y + b->h > y + h ? b->y + b->h : y + h;
	if (x < b->x) b->x = x;
	if (y < b->y) b->y = y;
	b->w = x2 - b->x; b->h = y2 - b->y;
}
static const struct wl_region_interface region_calls = {.destroy = destroy_resource, .add = region_add, .subtract = surface_nothing4};
static void region_gone(struct wl_resource *r) { free(wl_resource_get_user_data(r)); }
static void region_new(struct wl_client *c, struct wl_resource *r, uint32_t id)
{
	struct region *g = calloc(1, sizeof *g);
	struct wl_resource *made = g ? wl_resource_create(c, &wl_region_interface, wl_resource_get_version(r), id) : NULL;
	if (!made) { free(g); wl_client_post_no_memory(c); return; }
	g->empty = true;
	wl_resource_set_implementation(made, &region_calls, g, region_gone);
}
static const struct wl_compositor_interface compositor_calls = {.create_surface = surface_new, .create_region = region_new};

/* ---- subsurfaces ---- */
static void subsurface_position(struct wl_client *c, struct wl_resource *r, int32_t x, int32_t y)
{ (void)c; struct surface *s = wl_resource_get_user_data(r); if (s) { s->x = x; s->y = y; dirty = true; } }
static void subsurface_order(struct wl_client *c, struct wl_resource *r, struct wl_resource *sibling) { (void)c; (void)r; (void)sibling; }
static void subsurface_mode(struct wl_client *c, struct wl_resource *r) { (void)c; (void)r; }
static const struct wl_subsurface_interface subsurface_calls = {.destroy = destroy_resource, .set_position = subsurface_position,
	.place_above = subsurface_order, .place_below = subsurface_order, .set_sync = subsurface_mode, .set_desync = subsurface_mode};
static void shell_gone(struct wl_resource *r)           /* a role ends: a subsurface, toplevel or popup */
{
	struct surface *s = wl_resource_get_user_data(r);
	if (!s) return;
	bool popup = s->role == POPUP;
	s->role = NO_ROLE; s->shell = NULL; s->configured = false; s->parent = NULL;
	if (under == s) under = NULL;
	if (key_focus == s) focus_keys(NULL);
	dirty = true; picture();
	if (popup) pointer_place();
}
static void subsurface_new(struct wl_client *c, struct wl_resource *r, uint32_t id, struct wl_resource *surface, struct wl_resource *parent)
{
	struct surface *s = wl_resource_get_user_data(surface);
	struct wl_resource *made = wl_resource_create(c, &wl_subsurface_interface, wl_resource_get_version(r), id);
	if (!made) { wl_client_post_no_memory(c); return; }
	s->role = SUBSURFACE; s->parent = wl_resource_get_user_data(parent); s->x = s->y = 0; s->shell = made;
	wl_resource_set_implementation(made, &subsurface_calls, s, shell_gone);
}
static const struct wl_subcompositor_interface subcompositor_calls = {.destroy = destroy_resource, .get_subsurface = subsurface_new};

/* ---- windows and popups ---- */
static void nothing(struct wl_client *c, struct wl_resource *r) { (void)c; (void)r; }
static void nothing_r(struct wl_client *c, struct wl_resource *r, struct wl_resource *o) { (void)c; (void)r; (void)o; }
static void nothing_s(struct wl_client *c, struct wl_resource *r, const char *t) { (void)c; (void)r; (void)t; }
static void nothing_u(struct wl_client *c, struct wl_resource *r, uint32_t n) { (void)c; (void)r; (void)n; }
static void nothing_uu(struct wl_client *c, struct wl_resource *r, uint32_t a, uint32_t b) { (void)c; (void)r; (void)a; (void)b; }     /* GTK sends no kind: flip.cfg does */
static void nothing_ii(struct wl_client *c, struct wl_resource *r, int32_t a, int32_t b) { (void)c; (void)r; (void)a; (void)b; }
static void toplevel_menu(struct wl_client *c, struct wl_resource *r, struct wl_resource *seat, uint32_t n, int32_t x, int32_t y) { (void)c; (void)r; (void)seat; (void)n; (void)x; (void)y; }
static void toplevel_move(struct wl_client *c, struct wl_resource *r, struct wl_resource *seat, uint32_t n) { (void)c; (void)r; (void)seat; (void)n; }
static void toplevel_resize(struct wl_client *c, struct wl_resource *r, struct wl_resource *seat, uint32_t n, uint32_t edges) { (void)c; (void)r; (void)seat; (void)n; (void)edges; }
static const struct xdg_toplevel_interface toplevel_calls = {.destroy = destroy_resource, .set_parent = nothing_r, .set_title = nothing_s, .set_app_id = nothing_s,
	.show_window_menu = toplevel_menu, .move = toplevel_move, .resize = toplevel_resize, .set_max_size = nothing_ii, .set_min_size = nothing_ii,
	.set_maximized = nothing, .unset_maximized = nothing, .set_fullscreen = nothing_r, .unset_fullscreen = nothing, .set_minimized = nothing};

static void positioner_size(struct wl_client *c, struct wl_resource *r, int32_t w, int32_t h) { (void)c; struct positioner *p = wl_resource_get_user_data(r); p->w = w; p->h = h; }
static void positioner_rect(struct wl_client *c, struct wl_resource *r, int32_t x, int32_t y, int32_t w, int32_t h) { (void)c; struct positioner *p = wl_resource_get_user_data(r); p->anchor_rect = (struct box){x, y, w, h}; }
static void positioner_anchor(struct wl_client *c, struct wl_resource *r, uint32_t a) { (void)c; struct positioner *p = wl_resource_get_user_data(r); p->anchor = a; }
static void positioner_gravity(struct wl_client *c, struct wl_resource *r, uint32_t g) { (void)c; struct positioner *p = wl_resource_get_user_data(r); p->gravity = g; }
static void positioner_offset(struct wl_client *c, struct wl_resource *r, int32_t x, int32_t y) { (void)c; struct positioner *p = wl_resource_get_user_data(r); p->dx = x; p->dy = y; }
static const struct xdg_positioner_interface positioner_calls = {.destroy = destroy_resource, .set_size = positioner_size, .set_anchor_rect = positioner_rect,
	.set_anchor = positioner_anchor, .set_gravity = positioner_gravity, .set_constraint_adjustment = nothing_u, .set_offset = positioner_offset,
	.set_reactive = nothing, .set_parent_size = nothing_ii, .set_parent_configure = nothing_u};
static void positioner_gone(struct wl_resource *r) { free(wl_resource_get_user_data(r)); }

static int side(uint32_t value, uint32_t low, uint32_t low2, uint32_t low3, uint32_t high, uint32_t high2, uint32_t high3)
{ return value == low || value == low2 || value == low3 ? -1 : value == high || value == high2 || value == high3 ? 1 : 0; }
static int within(int at, int size, int room) { if (at + size > room) at = room - size; return at < 0 ? 0 : at; }
/* Where the popup goes, in its parent's window; always moved into the picture. */
static void popup_place(struct surface *s, const struct positioner *p)
{
	const struct box *r = &p->anchor_rect;
	int ax = side(p->anchor, XDG_POSITIONER_ANCHOR_LEFT, XDG_POSITIONER_ANCHOR_TOP_LEFT, XDG_POSITIONER_ANCHOR_BOTTOM_LEFT, XDG_POSITIONER_ANCHOR_RIGHT, XDG_POSITIONER_ANCHOR_TOP_RIGHT, XDG_POSITIONER_ANCHOR_BOTTOM_RIGHT);
	int ay = side(p->anchor, XDG_POSITIONER_ANCHOR_TOP, XDG_POSITIONER_ANCHOR_TOP_LEFT, XDG_POSITIONER_ANCHOR_TOP_RIGHT, XDG_POSITIONER_ANCHOR_BOTTOM, XDG_POSITIONER_ANCHOR_BOTTOM_LEFT, XDG_POSITIONER_ANCHOR_BOTTOM_RIGHT);
	int gx = side(p->gravity, XDG_POSITIONER_GRAVITY_LEFT, XDG_POSITIONER_GRAVITY_TOP_LEFT, XDG_POSITIONER_GRAVITY_BOTTOM_LEFT, XDG_POSITIONER_GRAVITY_RIGHT, XDG_POSITIONER_GRAVITY_TOP_RIGHT, XDG_POSITIONER_GRAVITY_BOTTOM_RIGHT);
	int gy = side(p->gravity, XDG_POSITIONER_GRAVITY_TOP, XDG_POSITIONER_GRAVITY_TOP_LEFT, XDG_POSITIONER_GRAVITY_TOP_RIGHT, XDG_POSITIONER_GRAVITY_BOTTOM, XDG_POSITIONER_GRAVITY_BOTTOM_LEFT, XDG_POSITIONER_GRAVITY_BOTTOM_RIGHT);
	s->x = r->x + (ax + 1) * r->w / 2 + p->dx + (gx - 1) * p->w / 2;
	s->y = r->y + (ay + 1) * r->h / 2 + p->dy + (gy - 1) * p->h / 2;
	int x = 0, y = 0;
	if (s->parent) { place(s->parent, &x, &y); x += s->parent->geometry.x; y += s->parent->geometry.y; }
	s->x = within(x + s->x, p->w, width) - x; s->y = within(y + s->y, p->h, height) - y;
	s->geometry.w = p->w; s->geometry.h = p->h;
}
static void popup_grab(struct wl_client *c, struct wl_resource *r, struct wl_resource *seat, uint32_t n) { (void)c; (void)r; (void)seat; (void)n; }
static void popup_again(struct wl_client *c, struct wl_resource *r, struct wl_resource *positioner, uint32_t token)
{
	(void)c; struct surface *s = wl_resource_get_user_data(r);
	if (!s || !s->xdg) return;
	popup_place(s, wl_resource_get_user_data(positioner));
	xdg_popup_send_repositioned(r, token);
	xdg_popup_send_configure(r, s->x, s->y, s->geometry.w, s->geometry.h);
	xdg_surface_send_configure(s->xdg, serial());
	dirty = true; picture();
}
static const struct xdg_popup_interface popup_calls = {.destroy = destroy_resource, .grab = popup_grab, .reposition = popup_again};

static struct wl_resource *shell_new(struct wl_client *c, struct wl_resource *r, uint32_t id, enum role role, const struct wl_interface *interface, const void *calls)
{
	struct surface *s = wl_resource_get_user_data(r);
	struct wl_resource *made = s ? wl_resource_create(c, interface, wl_resource_get_version(r), id) : NULL;
	if (!made) { wl_client_post_no_memory(c); return NULL; }
	s->role = role; s->shell = made; s->configured = false; s->x = s->y = 0; s->geometry = (struct box){0};
	wl_resource_set_implementation(made, calls, s, shell_gone);
	return made;
}
static void toplevel_new(struct wl_client *c, struct wl_resource *r, uint32_t id) { shell_new(c, r, id, TOPLEVEL, &xdg_toplevel_interface, &toplevel_calls); }
static void popup_new(struct wl_client *c, struct wl_resource *r, uint32_t id, struct wl_resource *parent, struct wl_resource *positioner)
{
	if (!shell_new(c, r, id, POPUP, &xdg_popup_interface, &popup_calls)) return;
	struct surface *s = wl_resource_get_user_data(r);
	s->parent = parent ? wl_resource_get_user_data(parent) : NULL;
	popup_place(s, wl_resource_get_user_data(positioner));
}
static void xdg_geometry(struct wl_client *c, struct wl_resource *r, int32_t x, int32_t y, int32_t w, int32_t h)
{ (void)c; struct surface *s = wl_resource_get_user_data(r); if (s) s->geometry = (struct box){x, y, w, h}; }
static const struct xdg_surface_interface xdg_calls = {.destroy = destroy_resource, .get_toplevel = toplevel_new, .get_popup = popup_new,
	.set_window_geometry = xdg_geometry, .ack_configure = nothing_u};
static void xdg_gone(struct wl_resource *r) { struct surface *s = wl_resource_get_user_data(r); if (s) s->xdg = NULL; }
static void xdg_new(struct wl_client *c, struct wl_resource *r, uint32_t id, struct wl_resource *surface)
{
	struct surface *s = wl_resource_get_user_data(surface);
	struct wl_resource *made = wl_resource_create(c, &xdg_surface_interface, wl_resource_get_version(r), id);
	if (!made) { wl_client_post_no_memory(c); return; }
	s->xdg = made;
	wl_resource_set_implementation(made, &xdg_calls, s, xdg_gone);
}
static void positioner_new(struct wl_client *c, struct wl_resource *r, uint32_t id)
{
	struct positioner *p = calloc(1, sizeof *p);
	struct wl_resource *made = p ? wl_resource_create(c, &xdg_positioner_interface, wl_resource_get_version(r), id) : NULL;
	if (!made) { free(p); wl_client_post_no_memory(c); return; }
	wl_resource_set_implementation(made, &positioner_calls, p, positioner_gone);
}
static const struct xdg_wm_base_interface shell_calls = {.destroy = destroy_resource, .create_positioner = positioner_new, .get_xdg_surface = xdg_new, .pong = nothing_u};

/* ---- the seat ---- */
static void pointer_cursor(struct wl_client *c, struct wl_resource *r, uint32_t n, struct wl_resource *surface, int32_t x, int32_t y)
{ (void)c; (void)r; (void)n; (void)x; (void)y; if (surface) ((struct surface *)wl_resource_get_user_data(surface))->role = CURSOR; }
static const struct wl_pointer_interface pointer_calls = {.set_cursor = pointer_cursor, .release = destroy_resource};
static const struct wl_keyboard_interface keyboard_calls = {.release = destroy_resource};
static struct wl_resource *seat_new(struct wl_client *c, struct wl_resource *seat, uint32_t id, const struct wl_interface *interface, const void *calls, struct wl_list *list)
{
	struct wl_resource *r = wl_resource_create(c, interface, wl_resource_get_version(seat), id);
	if (!r) { wl_client_post_no_memory(c); return NULL; }
	wl_resource_set_implementation(r, calls, NULL, unlisted);
	wl_list_insert(list->prev, wl_resource_get_link(r));
	return r;
}
static void pointer_new(struct wl_client *c, struct wl_resource *seat, uint32_t id)
{
	struct wl_resource *r = seat_new(c, seat, id, &wl_pointer_interface, &pointer_calls, &pointers);
	if (r && under && wl_resource_get_client(under->resource) == c) { int x, y; place(under, &x, &y); pointer_enter(r, x, y); pointers_frame(under); }
}
static void keyboard_new(struct wl_client *c, struct wl_resource *seat, uint32_t id)
{
	struct wl_resource *r = seat_new(c, seat, id, &wl_keyboard_interface, &keyboard_calls, &keyboards);
	if (!r) return;
	wl_keyboard_send_keymap(r, WL_KEYBOARD_KEYMAP_FORMAT_XKB_V1, keymap_fd, (uint32_t)keymap_size);
	if (wl_resource_get_version(r) >= WL_KEYBOARD_REPEAT_INFO_SINCE_VERSION) wl_keyboard_send_repeat_info(r, 0, 0);
	if (key_focus && wl_resource_get_client(key_focus->resource) == c) keyboard_enter(r);
}
static void touch_new(struct wl_client *c, struct wl_resource *r, uint32_t id) { (void)c; (void)id; wl_resource_post_error(r, WL_SEAT_ERROR_MISSING_CAPABILITY, "no touch"); }
static const struct wl_seat_interface seat_calls = {.get_pointer = pointer_new, .get_keyboard = keyboard_new, .get_touch = touch_new, .release = destroy_resource};

/* ---- text fields (text-input-unstable-v3) ---- */
#define CLICK_MS 4000                   /* a page may be slow to answer a press */
static char text_next[FWEB_TEXT]; static int cursor_next;
static void text_enable(struct wl_client *c, struct wl_resource *r) { (void)c; (void)r; text_on_next = true; text_next[0] = 0; cursor_next = 0; }
static void text_disable(struct wl_client *c, struct wl_resource *r) { (void)c; (void)r; text_on_next = false; }
static void text_around(struct wl_client *c, struct wl_resource *r, const char *text, int32_t cursor, int32_t anchor)
{
	(void)c; (void)r; (void)anchor;
	snprintf(text_next, sizeof text_next, "%s", text);
	int n = (int)strlen(text_next); cursor_next = cursor < 0 ? 0 : cursor > n ? n : cursor;
}
/* A field is described in several commits (another field's text and no kind come first): told once they are over. */
#define SETTLE_MS 150
static struct wl_event_source *settle; static bool told_on; static int told_purpose; static char told_text[FWEB_TEXT];
static int text_settled(void *data)
{
	(void)data;
	const char *text = text_on && text_purpose != FWEB_PASSWORD ? text_held : "";
	bool asked = clicked && text_on && now() - clicked_at < CLICK_MS;     /* the person chose it: told even when nothing changed */
	if (asked) clicked = false;
	if (!asked && told_on == text_on && told_purpose == text_purpose && !strcmp(told_text, text)) return 0;
	told_on = text_on; told_purpose = text_purpose; snprintf(told_text, sizeof told_text, "%s", text);
	tell(FWEB_FIELD, text_on, text_purpose, asked, text);
	return 0;
}
static void text_commit(struct wl_client *c, struct wl_resource *r)
{
	(void)c; (void)r; text_done++;
	text_on = text_on_next; text_cursor = cursor_next; memcpy(text_held, text_next, sizeof text_held);
	wl_event_source_timer_update(settle, SETTLE_MS);
}
static const struct zwp_text_input_v3_interface text_calls = {.destroy = destroy_resource, .enable = text_enable, .disable = text_disable, .set_surrounding_text = text_around,
	.set_text_change_cause = nothing_u, .set_content_type = nothing_uu, .set_cursor_rectangle = surface_nothing4, .commit = text_commit};
static void text_gone(struct wl_resource *r) { if (text_input == r) text_input = NULL; }
static void text_new(struct wl_client *c, struct wl_resource *r, uint32_t id, struct wl_resource *seat)
{
	(void)seat;
	text_input = wl_resource_create(c, &zwp_text_input_v3_interface, wl_resource_get_version(r), id);
	if (!text_input) { wl_client_post_no_memory(c); return; }
	text_done = 0;
	wl_resource_set_implementation(text_input, &text_calls, NULL, text_gone);
	if (key_focus) zwp_text_input_v3_send_enter(text_input, key_focus->resource);
}
static const struct zwp_text_input_manager_v3_interface text_manager_calls = {.destroy = destroy_resource, .get_text_input = text_new};

/* ---- copy and paste: GTK wants the global; there is nothing to exchange with ---- */
static void source_offer(struct wl_client *c, struct wl_resource *r, const char *type) { (void)c; (void)r; (void)type; }
static const struct wl_data_source_interface source_calls = {.offer = source_offer, .destroy = destroy_resource, .set_actions = nothing_u};
static void device_drag(struct wl_client *c, struct wl_resource *r, struct wl_resource *s, struct wl_resource *o, struct wl_resource *i, uint32_t n) { (void)c; (void)r; (void)s; (void)o; (void)i; (void)n; }
static void device_selection(struct wl_client *c, struct wl_resource *r, struct wl_resource *s, uint32_t n) { (void)c; (void)r; (void)s; (void)n; }
static const struct wl_data_device_interface device_calls = {.start_drag = device_drag, .set_selection = device_selection, .release = destroy_resource};
static void source_new(struct wl_client *c, struct wl_resource *r, uint32_t id)
{ struct wl_resource *made = wl_resource_create(c, &wl_data_source_interface, wl_resource_get_version(r), id); if (made) wl_resource_set_implementation(made, &source_calls, NULL, NULL); else wl_client_post_no_memory(c); }
static void device_new(struct wl_client *c, struct wl_resource *r, uint32_t id, struct wl_resource *seat)
{ (void)seat; struct wl_resource *made = wl_resource_create(c, &wl_data_device_interface, wl_resource_get_version(r), id); if (made) wl_resource_set_implementation(made, &device_calls, NULL, NULL); else wl_client_post_no_memory(c); }
static const struct wl_data_device_manager_interface data_calls = {.create_data_source = source_new, .get_data_device = device_new};

/* ---- globals ---- */
static const struct wl_output_interface output_calls = {.release = destroy_resource};
static void bound(struct wl_client *c, void *data, uint32_t version, uint32_t id)
{
	const struct wl_interface *interface = data;
	struct wl_resource *r = wl_resource_create(c, interface, (int)version, id);
	if (!r) { wl_client_post_no_memory(c); return; }
	const void *calls = interface == &wl_compositor_interface ? (const void *)&compositor_calls : interface == &wl_subcompositor_interface ? (const void *)&subcompositor_calls :
		interface == &xdg_wm_base_interface ? (const void *)&shell_calls : interface == &wl_seat_interface ? (const void *)&seat_calls :
		interface == &zwp_text_input_manager_v3_interface ? (const void *)&text_manager_calls : interface == &wl_data_device_manager_interface ? (const void *)&data_calls :
		(const void *)&output_calls;
	wl_resource_set_implementation(r, calls, NULL, NULL);
	if (interface == &wl_seat_interface) {
		wl_seat_send_capabilities(r, WL_SEAT_CAPABILITY_POINTER | WL_SEAT_CAPABILITY_KEYBOARD);
		if (version >= WL_SEAT_NAME_SINCE_VERSION) wl_seat_send_name(r, "keypad");
	} else if (interface == &wl_output_interface) {
		wl_output_send_geometry(r, 0, 0, 36, 41, WL_OUTPUT_SUBPIXEL_NONE, "flip", "phone", WL_OUTPUT_TRANSFORM_NORMAL);
		wl_output_send_mode(r, WL_OUTPUT_MODE_CURRENT, width, height, 58000);
		if (version >= WL_OUTPUT_SCALE_SINCE_VERSION) wl_output_send_scale(r, 1);
		if (version >= WL_OUTPUT_DONE_SINCE_VERSION) wl_output_send_done(r);
	}
}
static void offer(const struct wl_interface *interface, int version)
{
	if (!wl_global_create(display, interface, version, (void *)interface, bound)) { fprintf(stderr, "flip-web: no %s\n", interface->name); exit(1); }
}
static bool keymap(void)
{
	struct xkb_context *context = xkb_context_new(XKB_CONTEXT_NO_FLAGS);
	struct xkb_keymap *map = context ? xkb_keymap_new_from_names(context, &(struct xkb_rule_names){.layout = "us"}, XKB_KEYMAP_COMPILE_NO_FLAGS) : NULL;
	char *text = map ? xkb_keymap_get_as_string(map, XKB_KEYMAP_FORMAT_TEXT_V1) : NULL;
	if (text) {
		keymap_size = strlen(text) + 1;
		keymap_fd = memfd_create("keymap", MFD_CLOEXEC | MFD_ALLOW_SEALING);
		if (keymap_fd < 0 || write(keymap_fd, text, keymap_size) != (ssize_t)keymap_size ||
		    fcntl(keymap_fd, F_ADD_SEALS, F_SEAL_SHRINK | F_SEAL_GROW | F_SEAL_WRITE)) keymap_size = 0;
	}
	free(text); xkb_keymap_unref(map); xkb_context_unref(context);
	return keymap_size;
}

/* ---- flip.cfg inside the browser: lines "WORD number number number text" both ways ---- */
static void script_say(const char *word, int a, const char *text)
{
	char line[FWEB_TEXT + 64], clean[FWEB_TEXT];
	size_t n = 0;
	for (; text && *text && n < sizeof clean - 1; text++) clean[n++] = *text == '\n' || *text == '\r' ? ' ' : *text;
	clean[n] = 0;
	int length = snprintf(line, sizeof line, "%s %d %s\n", word, a, clean);
	if (script >= 0 && send(script, line, (size_t)length, MSG_NOSIGNAL | MSG_DONTWAIT) != length) fprintf(stderr, "flip-web: the browser does not listen\n");
}
static void script_line(char *line)
{
	char word[16]; int a = 0, b = 0, c = 0, at = 0;
	if (sscanf(line, "%15s %d %d %d%n", word, &a, &b, &c, &at) < 4) return;
	const char *text = line[at] == ' ' ? line + at + 1 : line + at;
	if (!strcmp(word, "ready")) tell(FWEB_READY, 0, 0, 0, NULL);
	else if (!strcmp(word, "title")) tell(FWEB_TITLE, 0, 0, 0, text);
	else if (!strcmp(word, "address")) tell(FWEB_ADDRESS, 0, 0, 0, text);
	else if (!strcmp(word, "loading")) tell(FWEB_LOADING, a, 0, 0, NULL);
	else if (!strcmp(word, "kind")) { text_purpose = a; wl_event_source_timer_update(settle, SETTLE_MS); }
	else if (!strcmp(word, "state")) tell(FWEB_STATE, a, b, c, NULL);
	else if (!strcmp(word, "extension")) tell(FWEB_EXTENSION, a, b, c, text);
	else if (!strcmp(word, "ask")) tell(FWEB_ASK, a, b, 0, text);
	else if (!strcmp(word, "notice")) tell(FWEB_NOTICE, 0, 0, 0, text);
	else if (!strcmp(word, "media")) tell(FWEB_MEDIA, a, b, 0, text);
	else if (!strcmp(word, "notification")) tell(FWEB_NOTIFICATION, a, b, 0, text);
	else if (!strcmp(word, "account")) tell(FWEB_ACCOUNT, a, 0, 0, text);
	else if (!strcmp(word, "device")) tell(FWEB_DEVICE, a, b, c, text);
	else if (!strcmp(word, "theirs")) tell(FWEB_THEIRS, a, b, 0, text);
}
static int script_read(int fd, uint32_t mask, void *data)
{
	(void)data; (void)mask;
	ssize_t n = recv(fd, script_in + script_used, sizeof script_in - 1 - script_used, MSG_DONTWAIT);
	if (n < 0 && (errno == EAGAIN || errno == EINTR)) return 0;
	if (n <= 0) { wl_event_source_remove(script_source); close(script); script = -1; script_used = 0; return 0; }
	script_used += (size_t)n; script_in[script_used] = 0;
	char *line = script_in, *end;
	while ((end = strchr(line, '\n'))) { *end = 0; script_line(line); line = end + 1; }
	script_used -= (size_t)(line - script_in);
	memmove(script_in, line, script_used);
	if (script_used >= sizeof script_in - 1) script_used = 0;        /* no line is that long */
	return 0;
}
static int script_joined(int fd, uint32_t mask, void *data)
{
	(void)mask; (void)data;
	int joined = accept4(fd, NULL, NULL, SOCK_CLOEXEC);
	if (joined < 0) return 0;
	if (script >= 0) { close(joined); return 0; }            /* one browser */
	script = joined; script_source = wl_event_loop_add_fd(loop, script, WL_EVENT_READABLE, script_read, NULL);
	return 0;
}

/* ---- flip-ui ---- */
static void sound_tells(enum sound_said what) { tell(FWEB_SOUND, (int)what, 0, 0, NULL); }      /* from its thread: one send */
static ssize_t command_read(int fd, struct fweb_message *m, int *with)
{
	char room[CMSG_SPACE(sizeof(int))];
	struct msghdr h = {.msg_iov = &(struct iovec){m, sizeof *m}, .msg_iovlen = 1, .msg_control = room, .msg_controllen = sizeof room};
	ssize_t n = recvmsg(fd, &h, MSG_DONTWAIT | MSG_CMSG_CLOEXEC);
	struct cmsghdr *c = n > 0 ? CMSG_FIRSTHDR(&h) : NULL;
	*with = -1;
	if (c && c->cmsg_level == SOL_SOCKET && c->cmsg_type == SCM_RIGHTS) memcpy(with, CMSG_DATA(c), sizeof *with);
	return n;
}
/* A file for the browser, which runs as a user who can read none of the owner's: its own copy, one at a time, in its home. */
static bool received_folder(char *out, size_t size) { const char *home = getenv("HOME"); return home && snprintf(out, size, "%s/received", home) < (int)size; }
#define RECEIVED_MAX (200 << 20)
static void received_clear(void)
{
	char folder[256], path[600]; struct dirent *entry;
	if (!received_folder(folder, sizeof folder)) return;
	DIR *dir = opendir(folder);
	while (dir && (entry = readdir(dir)))
		if (strcmp(entry->d_name, ".") && strcmp(entry->d_name, "..") && snprintf(path, sizeof path, "%s/%s", folder, entry->d_name) < (int)sizeof path) unlink(path);
	if (dir) closedir(dir);
}
static bool copied(int from, int to)
{
	static char part[65536]; ssize_t n;
	while ((n = read(from, part, sizeof part)) != 0) {
		if (n < 0) { if (errno == EINTR) continue; return false; }
		for (ssize_t at = 0; at < n; ) { ssize_t put = write(to, part + at, (size_t)(n - at)); if (put <= 0) { if (put < 0 && errno == EINTR) continue; return false; } at += put; }
	}
	return true;
}
static void open_file(int from, const char *name)
{
	char folder[256], path[600], url[FWEB_TEXT] = "file://"; struct stat info;
	received_clear();
	if (from < 0 || fstat(from, &info) || !S_ISREG(info.st_mode) || !received_folder(folder, sizeof folder)) { tell(FWEB_NOTICE, 0, 0, 0, "File unavailable"); return; }
	if (info.st_size > RECEIVED_MAX) { tell(FWEB_NOTICE, 0, 0, 0, "File too large"); return; }
	mkdir(folder, 0700);
	int length = snprintf(path, sizeof path, "%s/%.255s", folder, name[0] ? name : "file");
	for (char *c = path + strlen(folder) + 1; *c; c++) if (*c == '/' || (unsigned char)*c < ' ' || (*c == '.' && c == path + strlen(folder) + 1)) *c = '_';
	int to = length < (int)sizeof path ? open(path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600) : -1;
	bool whole = to >= 0 && copied(from, to);
	if (to >= 0 && close(to)) whole = false;
	if (!whole) { received_clear(); tell(FWEB_NOTICE, 0, 0, 0, errno == ENOSPC ? "Storage full" : "File unavailable"); return; }
	size_t n = strlen(url);
	for (const char *c = path; *c && n + 4 < sizeof url; c++)
		n += (size_t)snprintf(url + n, sizeof url - n, strchr("/-_.~", *c) || (*c >= '0' && *c <= '9') || ((*c | 32) >= 'a' && (*c | 32) <= 'z') ? "%c" : "%%%02X", (unsigned char)*c);
	script_say("open", 0, url);
}
static int commanded(int fd, uint32_t mask, void *data)
{
	(void)data;
	static const char *const go[] = {"back", "forward", "reload", "stop", "newtab", "nexttab", "closetab"};
	struct fweb_message m;
	ssize_t n; int with;
	while ((n = command_read(fd, &m, &with)) == sizeof m) {
		if (m.magic == FWEB_MAGIC && m.type == FWEB_SPEAKER) { sound_speaker(with); continue; }
		if (m.magic == FWEB_MAGIC && m.type == FWEB_OPEN_FILE) { m.text[sizeof m.text - 1] = 0; open_file(with, m.text); if (with >= 0) close(with); continue; }
		if (with >= 0) close(with);
		if (m.magic != FWEB_MAGIC) continue;
		m.text[sizeof m.text - 1] = 0;
		switch (m.type) {
		case FWEB_ACK: acknowledged(); break;
		case FWEB_OPEN: script_say("open", 0, m.text); break;
		case FWEB_GO: if (m.a >= 0 && m.a < (int)(sizeof go / sizeof *go)) script_say(go[m.a], 0, NULL); break;
		case FWEB_EXTENSION_DO: script_say("extension", m.a, m.text); break;
		case FWEB_ANSWER: snprintf(m.text, sizeof m.text, "%d", m.b); script_say("answer", m.a, m.text); break;
		case FWEB_MEDIA_DO: script_say("media", m.a, NULL); break;
		case FWEB_NOTIFIED: script_say(m.b ? "opened" : "dismissed", m.a, NULL); break;
		case FWEB_ACCOUNT_DO: script_say("account", m.a, m.text); break;
		case FWEB_ZOOM: script_say("zoom", m.a, NULL); break;
		case FWEB_POINT:
			px = m.a < 0 ? 0 : m.a >= width ? width - 1 : m.a; py = m.b < 0 ? 0 : m.b >= height ? height - 1 : m.b;
			pointer_shown = m.c; pointer_place(); dirty = true; picture(); break;
		case FWEB_CLICK: click(); break;
		case FWEB_SCROLL: scroll(m.a, m.b); break;
		case FWEB_KEY: key((uint32_t)m.a); break;
		case FWEB_FILL: fill(m.text, m.a); break;
		case FWEB_REST: if (browser) kill(-browser, m.a ? SIGSTOP : SIGCONT); break;
		case FWEB_CLOSE: wl_display_terminate(display); return 0;
		}
	}
	if (!n || (mask & (WL_EVENT_HANGUP | WL_EVENT_ERROR))) wl_display_terminate(display);    /* flip-ui is gone */
	return 0;
}
static int browser_status;
static int child_ended(int sig, void *data)
{
	(void)sig; (void)data; int status; pid_t pid;
	while ((pid = waitpid(-1, &status, WNOHANG)) > 0)
		if (pid == browser) { browser = 0; browser_status = WIFEXITED(status) ? WEXITSTATUS(status) : 128 + WTERMSIG(status); wl_display_terminate(display); }
	return 0;
}
static int asked_to_end(int sig, void *data) { (void)sig; (void)data; wl_display_terminate(display); return 0; }

int main(int argc, char **argv)
{
	if (argc < 6 || !getenv("XDG_RUNTIME_DIR")) { fprintf(stderr, "flip-web CONTROL_FD PIXELS_FD WIDTH HEIGHT PROGRAM...\n"); return 2; }
	control = atoi(argv[1]); int pixels = atoi(argv[2]); width = atoi(argv[3]); height = atoi(argv[4]);
	if (width < 64 || height < 64 || width > 1024 || height > 1024) return 2;
	screen = mmap(NULL, (size_t)(width * height) * 4, PROT_READ | PROT_WRITE, MAP_SHARED, pixels, 0);
	if (screen == MAP_FAILED) { perror("flip-web: pixels"); return 1; }
	fcntl(control, F_SETFD, FD_CLOEXEC); fcntl(pixels, F_SETFD, FD_CLOEXEC);
	signal(SIGPIPE, SIG_IGN);
	display = wl_display_create(); loop = wl_display_get_event_loop(display);
	wl_list_init(&surfaces); wl_list_init(&pointers); wl_list_init(&keyboards);
	const char *name = wl_display_add_socket_auto(display);
	struct sockaddr_un at = {.sun_family = AF_UNIX};
	int listener = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
	bool fits = snprintf(at.sun_path, sizeof at.sun_path, "%s/flip-web.sock", getenv("XDG_RUNTIME_DIR")) < (int)sizeof at.sun_path;
	if (fits) unlink(at.sun_path);
	if (!name || !fits || listener < 0 || bind(listener, (struct sockaddr *)&at, sizeof at) || listen(listener, 1) || !keymap()) { perror("flip-web: start"); return 1; }
	char sounds[128];
	snprintf(sounds, sizeof sounds, "%s/flip-web-sound.sock", getenv("XDG_RUNTIME_DIR"));
	if (sound_listen(sounds, sound_tells)) perror("flip-web: sound");         /* it goes on without */
	wl_display_init_shm(display);
	offer(&wl_compositor_interface, 4); offer(&wl_subcompositor_interface, 1); offer(&wl_data_device_manager_interface, 3); offer(&wl_output_interface, 3);
	offer(&wl_seat_interface, 5); offer(&xdg_wm_base_interface, 3); offer(&zwp_text_input_manager_v3_interface, 1);
	wl_event_loop_add_fd(loop, control, WL_EVENT_READABLE, commanded, NULL);
	wl_event_loop_add_fd(loop, listener, WL_EVENT_READABLE, script_joined, NULL);
	wl_event_loop_add_signal(loop, SIGCHLD, child_ended, NULL); wl_event_loop_add_signal(loop, SIGTERM, asked_to_end, NULL);

	beat = wl_event_loop_add_timer(loop, beat_over, NULL); pace = wl_event_loop_add_timer(loop, next_picture, NULL); settle = wl_event_loop_add_timer(loop, text_settled, NULL);

	pid_t self = getpid();
	browser = fork();
	if (browser < 0) { perror("flip-web: fork"); return 1; }
	if (!browser) {
		setpgid(0, 0);                          /* its processes rest and end together */
		sigset_t none; sigemptyset(&none); sigprocmask(SIG_SETMASK, &none, NULL);
		signal(SIGPIPE, SIG_DFL);
		prctl(PR_SET_PDEATHSIG, SIGTERM);
		if (getppid() != self) _exit(1);
		setenv("WAYLAND_DISPLAY", name, 1); setenv("FLIP_WEB_SOCKET", at.sun_path, 1); setenv("FLIP_WEB_SOUND", sounds, 1);
		execvp(argv[5], argv + 5); perror(argv[5]); _exit(127);
	}
	wl_display_run(display);
	if (browser) received_clear();                  /* closed; one that ended by itself opens it again */
	if (browser) {                                  /* it saves its session on SIGTERM; not for ever */
		kill(-browser, SIGCONT); kill(browser, SIGTERM);
		wl_display_destroy_clients(display);
		for (int i = 0; i < 80 && waitpid(browser, NULL, WNOHANG) != browser; i++) {
			usleep(100000);
			if (i == 78) kill(-browser, SIGKILL);
		}
	}
	unlink(at.sun_path); unlink(sounds);
	tell(FWEB_ENDED, browser_status, 0, 0, NULL);
	wl_display_destroy(display);
	return 0;
}
