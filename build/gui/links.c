/* Web addresses and parts of a text, for every app that shows one: what to do with an address (Browser, Radio, copy,
 * share), a received file that is only an address, and the page a part of a message is copied from. What counts as an
 * address or a word: tools/ux/links/links.c. docs/ui/links.md. */
#define _GNU_SOURCE
#include "flipui.h"
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/stat.h>
#include <unistd.h>

static void open_browser(void *address) { web_view(address); }
static void open_radio(void *address) { radio_play_address(address); }
static void copy(void *address) { page_clipboard_copy(address); }
static void share(void *address) { apps_share_text(address); }
void link_choose(const char *address)
{
	struct page_option items[4]; unsigned n = 0;
	char *own = strdup(address);
	if (!own) { shell_toast("Memory unavailable"); return; }
	if (apps_offers(web_open)) items[n++] = (struct page_option){FLIP_SYMBOL_GLOBE, "Open in Browser", open_browser};
	if (apps_offers(radio_open)) items[n++] = (struct page_option){FLIP_SYMBOL_RADIO, "Play in Radio", open_radio};
	items[n++] = (struct page_option){LV_SYMBOL_COPY, "Copy link", copy};
	items[n++] = (struct page_option){LV_SYMBOL_UPLOAD, "Share", share};
	page_t *before = page_top(); char shown[sizeof before->title];
	const char *name = strstr(address, "://");
	snprintf(shown, sizeof shown, "%s", name ? name + 3 : address);        /* where it leads is seen before it is opened */
	page_options_owned(items, n, own, free);
	if (page_top() != before) page_set_title(page_top(), shown);
}
bool link_received(const char *path, const char *name)
{
	static const char *const kinds[] = {"html", "htm", "url", "webloc", NULL};
	char text[16385], address[2000]; struct stat info; size_t used = 0;
	if (!files_any_extension(name, kinds)) return false;
	int fd = open(path, O_RDONLY | O_CLOEXEC | O_NONBLOCK);
	if (fd < 0) return false;
	bool small = !fstat(fd, &info) && S_ISREG(info.st_mode) && info.st_size < (off_t)sizeof text;
	while (small && used < sizeof text - 1) {
		ssize_t n = read(fd, text + used, sizeof text - 1 - used);
		if (n < 0 && errno == EINTR) continue;
		if (n <= 0) break;
		used += (size_t)n;
	}
	close(fd); text[used] = 0;
	if (!small || !link_file(address, sizeof address, name, text)) return false;
	link_choose(address);
	return true;
}

/* ---- a part of a text to copy: a word is chosen and moves with the arrows; OK begins there, OK again copies up to it */
struct selection { lv_obj_t *label; struct span word, first; bool begun; };
static struct span chosen(const struct selection *s)
{
	if (!s->begun) return s->word;
	return (struct span){LV_MIN(s->word.start, s->first.start), LV_MAX(s->word.end, s->first.end)};
}
static void selection_show(page_t *p)
{
	struct selection *s = p->ctx; struct span all = chosen(s);
	page_text_mark(s->label, &all); page_text_visible(s->label, s->word, p->root, true);
	page_set_softkeys(p, "", s->begun ? "Copy" : "Select", s->begun ? "Cancel" : "Back");
}
/* The word at or after AT, or the last one; BEFORE: the last one that begins before it (none: an empty one). */
static struct span word_near(const char *text, size_t at, bool before)
{
	struct span word = {0, 0}, next;
	for (size_t from = 0; text_word(text, from, &next) && !(before && next.start >= at); from = next.end) {
		word = next;
		if (!before && word.end > at) break;
	}
	return word;
}
/* The word above or below: the next line that has another one. */
static struct span word_over(const struct selection *s, int way)
{
	int x, height, top = page_text_top(s->label, s->word.start, &x); size_t length = strlen(lv_label_get_text(s->label));
	int last = page_text_top(s->label, length, NULL);
	height = page_text_line(s->label);
	for (int y = top + way * height; y >= 0 && y <= last; y += way * height) {
		struct span word = word_near(lv_label_get_text(s->label), page_text_at(s->label, x, y + height / 2), false);
		if (way > 0 ? word.start > s->word.start : word.start < s->word.start) return word;
	}
	return s->word;
}
static bool selection_key(page_t *p, int code)
{
	struct selection *s = p->ctx; const char *text = lv_label_get_text(s->label); struct span next, all;
	switch (code) {
	case K_RIGHT: if (text_word(text, s->word.end, &next)) s->word = next; break;
	case K_LEFT: next = word_near(text, s->word.start, true); if (next.end) s->word = next; break;
	case K_UP: s->word = word_over(s, -1); break;
	case K_DOWN: s->word = word_over(s, 1); break;
	case K_OK:
		if (!s->begun) { s->begun = true; s->first = s->word; break; }
		all = chosen(s);
		char *part = strndup(text + all.start, all.end - all.start);
		page_pop(); page_clipboard_copy(part); free(part);
		return true;
	case K_BACK: case K_SOFT_RIGHT:
		if (!s->begun) return false;
		s->begun = false; break;
	default: return false;
	}
	selection_show(p);
	return true;
}
static void selection_closed(page_t *p) { free(p->ctx); }
void text_select_open(const char *text)
{
	struct selection *s = calloc(1, sizeof *s); page_t *p = s ? page_push("Select text") : NULL;
	if (!p) { free(s); return; }
	p->ctx = s; p->on_destroy = selection_closed; p->on_key = selection_key;
	s->label = page_label(p->root, text, NULL); page_text_links(s->label);
	s->word = word_near(text, 0, false);
	selection_show(p);
}
