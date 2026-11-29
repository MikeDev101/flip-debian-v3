/* Note: stock com.android.note (docs/ui/note.md). Each note is a text file <media>/Note/<ms>.txt, written whole;
 * the list is the folder, newest first, its rows the text (stock's title) over the date and weekday. */
#include "flipui.h"
#include "../../tools/platform/atomic-file/flip_write_file.h"
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <time.h>
#include <unistd.h>

#define NOTE_MAX 200          /* the newest shown */
#define NOTE_BYTES 8192       /* what one note holds */
#define TITLE_CHARS 99        /* stock: the text's first 99 characters when longer than 100 */
struct note { char name[32]; time_t modified; off_t size; char title[TITLE_CHARS * 4 + 1]; };
struct notes { struct note *v; unsigned n; lv_obj_t *list; bool selecting; };   /* selecting: stock "Select" */
struct pick { char name[32]; page_t *view; };          /* an Options menu's note, owned by the menu */
struct editor { char name[32]; lv_obj_t *field; page_t *view; bool saved; };
struct viewer { char name[32]; };

static const char *folder(void)
{
	static char path[PATH_MAX - 64];                     /* room left for "/<name>" in note_path */
	const char *root = getenv("FLIP_MEDIA_ROOT");
	snprintf(path, sizeof path, "%s/Note", root && root[0] ? root : "/var/lib/flip/media");
	return path;
}
static bool note_name(const char *name)                /* <ms>.txt as stock writes them */
{
	size_t digits = strspn(name, "0123456789");
	return digits >= 1 && digits <= 19 && !strcmp(name + digits, ".txt");
}
static void note_path(const char *name, char *out, size_t size) { snprintf(out, size, "%s/%.31s", folder(), name); }

/* the text of a note (at most NOTE_BYTES), "" when it cannot be read */
static char *note_text(const char *name)
{
	char path[PATH_MAX]; note_path(name, path, sizeof path);
	char *text = calloc(1, NOTE_BYTES + 1);
	int fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
	if (!text || fd < 0) { if (fd >= 0) close(fd); return text; }
	size_t used = 0; ssize_t got;
	while (used < NOTE_BYTES && ((got = read(fd, text + used, NOTE_BYTES - used)) > 0 || (got < 0 && errno == EINTR)))
		if (got > 0) used += (size_t)got;
	close(fd);
	text[used] = 0;
	return text;
}

static void title_of(const char *text, char *out)    /* one line: whitespace runs as one space, 99 characters */
{
	size_t n = 0; unsigned chars = 0; bool space = false;
	for (const unsigned char *s = (const unsigned char *)text; *s && chars < TITLE_CHARS; s++) {
		if (*s == '\n' || *s == '\r' || *s == '\t' || *s == ' ') { space = n > 0; continue; }
		if (space) { out[n++] = ' '; chars++; space = false; if (chars >= TITLE_CHARS) break; }
		if ((*s & 0xC0) != 0x80) chars++;
		out[n++] = (char)*s;
	}
	while (n && ((unsigned char)out[n - 1] & 0xC0) == 0x80 && chars > TITLE_CHARS) n--;
	out[n] = 0;
}

static int newest_first(const void *a, const void *b)
{
	const struct note *x = a, *y = b;
	return x->modified < y->modified ? 1 : x->modified > y->modified ? -1 : strcmp(y->name, x->name);
}
static void load(struct notes *c)
{
	free(c->v); c->v = NULL; c->n = 0;
	DIR *d = opendir(folder());
	if (!d) return;
	unsigned cap = 0; struct dirent *e;
	while ((e = readdir(d))) {
		if (!note_name(e->d_name)) continue;
		struct stat info; char path[PATH_MAX];
		note_path(e->d_name, path, sizeof path);
		if (lstat(path, &info) || !S_ISREG(info.st_mode)) continue;
		if (c->n == cap) {
			struct note *more = realloc(c->v, (cap = cap ? cap * 2 : 16) * sizeof *more);
			if (!more) break;
			c->v = more;
		}
		struct note *n = &c->v[c->n++];
		snprintf(n->name, sizeof n->name, "%.31s", e->d_name);       /* note_name: at most 23 characters */
		n->modified = info.st_mtime; n->size = info.st_size;
		char *text = note_text(e->d_name);
		title_of(text ? text : "", n->title); free(text);
	}
	closedir(d);
	qsort(c->v, c->n, sizeof *c->v, newest_first);
	if (c->n > NOTE_MAX) c->n = NOTE_MAX;
}

static void date_line(time_t when, const char *format, char *out, size_t size)
{
	struct tm tm; localtime_r(&when, &tm);
	if (!strftime(out, size, format, &tm)) out[0] = 0;
}

/* ---------------------------------------------------------------- actions */
static void list_refresh(void);
static void option_select(void *user);
static void viewer_show(page_t *p);
static void editor_open(const char *name, page_t *view);

static void deleted(void *user)
{
	struct pick *pick = user; char path[PATH_MAX]; note_path(pick->name, path, sizeof path);
	bool gone = !unlink(path) || errno == ENOENT;
	if (gone && pick->view && page_top() == pick->view) page_pop();   /* its page goes with it */
	free(pick);
	if (!gone) { shell_toast("Couldn't delete"); return; }
	shell_toast_outcome("Note deleted");
	list_refresh();
}
static void option_delete(void *user)
{
	struct pick *pick = user, *owned = malloc(sizeof *owned);
	if (!owned) return;
	*owned = *pick;
	char *text = note_text(pick->name), title[TITLE_CHARS * 4 + 1] = "";
	title_of(text ? text : "", title); free(text);
	page_confirm_choice("Delete this note?", title, "Delete", deleted, free, owned, true);
}
static void option_edit(void *user) { struct pick *pick = user; editor_open(pick->name, pick->view); }
static void option_new(void *user) { (void)user; editor_open(NULL, NULL); }
static void option_share(void *user)
{
	char *text = note_text(((struct pick *)user)->name);
	if (text && text[0]) apps_share_text(text); else shell_toast("Note unavailable");
	free(text);
}
static void option_details(void *user)                 /* the file's Details, as Files shows them */
{
	char path[PATH_MAX]; note_path(((struct pick *)user)->name, path, sizeof path);
	file_details(path);
}
static void options(const char *name, page_t *view, bool from_list)
{
	struct pick *pick = calloc(1, sizeof *pick);
	if (!pick) return;
	snprintf(pick->name, sizeof pick->name, "%s", name ? name : ""); pick->view = view;
	struct page_option items[6]; unsigned n = 0;
	if (from_list) items[n++] = (struct page_option){LV_SYMBOL_PLUS, "New", option_new};
	if (name) {
		items[n++] = (struct page_option){LV_SYMBOL_EDIT, "Edit", option_edit};
		items[n++] = (struct page_option){LV_SYMBOL_UPLOAD, "Share", option_share};
		items[n++] = (struct page_option){LV_SYMBOL_LIST, "Details", option_details};
		if (from_list) items[n++] = (struct page_option){LV_SYMBOL_OK, "Select", option_select};
		items[n++] = (struct page_option){LV_SYMBOL_TRASH, "Delete", option_delete};
	}
	page_options_owned(items, n, pick, free);
}

/* ---------------------------------------------------------------- the editor (stock NewNoteActivity) */
static bool save(struct editor *e, bool said)
{
	const char *text = lv_textarea_get_text(e->field);
	const char *s = text; while (*s == ' ' || *s == '\n' || *s == '\t' || *s == '\r') s++;
	if (!*s) { if (said) shell_toast("There is nothing to save"); return false; }
	mkdir(folder(), 0700);
	struct timeval now; gettimeofday(&now, NULL);
	char name[32], path[PATH_MAX];
	snprintf(name, sizeof name, "%lld.txt", (long long)now.tv_sec * 1000 + now.tv_usec / 1000);
	note_path(name, path, sizeof path);
	if (flip_write_file(path, text, strlen(text), 0600) == FLIP_WRITE_FAILED) { shell_toast("Couldn't save"); return false; }
	if (e->name[0] && strcmp(e->name, name)) {        /* an edit replaces the old file, as stock */
		char old[PATH_MAX]; note_path(e->name, old, sizeof old); unlink(old);
	}
	snprintf(e->name, sizeof e->name, "%s", name);
	e->saved = true;
	if (e->view) { snprintf(((struct viewer *)e->view->ctx)->name, sizeof e->name, "%s", name); }
	shell_toast_outcome("Saved");
	return true;
}
static bool editor_key(page_t *p, int code)
{
	if (code != K_OK) return false;
	struct editor *e = p->ctx;
	if (save(e, true)) page_pop();
	return true;
}
static void editor_destroyed(page_t *p)
{
	struct editor *e = p->ctx;
	/* leaving (Back, End) keeps what was typed: saved, as a draft is (stock asks Discard / Save) */
	if (!e->saved && e->field) {
		char *before = e->name[0] ? note_text(e->name) : NULL;
		if (strcmp(lv_textarea_get_text(e->field), before ? before : "")) save(e, false);
		free(before);
	}
	free(e);
	list_refresh();
}
static void editor_open(const char *name, page_t *view)
{
	struct editor *e = calloc(1, sizeof *e);
	if (!e) return;
	page_t *p = page_push(name ? "Edit" : "New Note");
	if (!p) { free(e); return; }
	if (name) snprintf(e->name, sizeof e->name, "%s", name);
	e->view = view;
	p->ctx = e; p->on_key = editor_key; p->on_destroy = editor_destroyed;
	e->field = page_textarea(p, p->root, "", false, false, false);
	lv_obj_set_flex_grow(e->field, 1);                /* the page's height: a long note is written in a full page */
	lv_textarea_set_max_length(e->field, NOTE_BYTES);
	if (name) { char *text = note_text(name); lv_textarea_set_text(e->field, text ? text : ""); free(text); }
	p->sk_mid = "Save";
	page_refresh_softkeys();
}

/* ---------------------------------------------------------------- one note (stock EditNoteActivity) */
static void viewer_options(page_t *p) { options(((struct viewer *)p->ctx)->name, p, false); }
static bool viewer_key(page_t *p, int code)
{
	if (code != K_OK) return false;
	editor_open(((struct viewer *)p->ctx)->name, p);
	return true;
}
static void viewer_destroyed(page_t *p) { free(p->ctx); }
static void viewer_show(page_t *p)
{
	struct viewer *v = p->ctx;
	char path[PATH_MAX]; note_path(v->name, path, sizeof path);
	if (access(path, F_OK)) { page_pop(); return; }   /* deleted meanwhile */
	lv_obj_clean(p->root);
	char *text = note_text(v->name);
	page_inset(p);
	page_label(p->root, text ? text : "", NULL);
	free(text);
	page_set_softkeys(p, "Options", "Edit", "Back");
}
static void viewer_open(const char *name)
{
	struct viewer *v = calloc(1, sizeof *v);
	if (!v) return;
	page_t *p = page_push("Note");
	if (!p) { free(v); return; }
	snprintf(v->name, sizeof v->name, "%s", name);
	p->ctx = v; p->on_key = viewer_key; p->on_left = viewer_options; p->on_show = viewer_show;
	p->on_destroy = viewer_destroyed;
	viewer_show(p);
}

/* ---------------------------------------------------------------- the list (stock NotesListActivity) */
static page_t *list_page;
static void clicked(lv_event_t *event)
{
	struct notes *c = list_page ? list_page->ctx : NULL;
	unsigned i = (unsigned)(uintptr_t)lv_event_get_user_data(event);
	if (c && i < c->n) viewer_open(c->v[i].name);
}
static const char *focused_note(page_t *p)
{
	struct notes *c = p->ctx;
	lv_obj_t *row = lv_group_get_focused(p->group);
	for (unsigned i = 0; row && i < c->n; i++)
		if (lv_obj_get_parent(row) == c->list && lv_obj_get_index(row) == (int32_t)i) return c->v[i].name;
	return NULL;
}
/* ---- stock's Select mode: the shared multi-select; centre Select / Deselect, Options: Select all / Deselect all,
 * Share, Delete ("Delete these notes?"); Back leaves the mode */
static void list_softkeys(page_t *p)
{
	struct notes *c = p->ctx;
	if (!c->selecting) { page_set_softkeys(p, "Options", c->n ? "Open" : "New", "Back"); return; }
	lv_obj_t *row = lv_group_get_focused(p->group);
	page_set_softkeys(p, "Options", page_is_selected(row) ? "Deselect" : "Select", "Back");
}
static void select_end(page_t *p)
{
	struct notes *c = p->ctx;
	c->selecting = false; p->on_right = NULL;
	page_select_mode(c->list, false, LV_SYMBOL_EDIT);
	list_softkeys(p);
}
static void option_select(void *user)
{
	(void)user;
	page_t *p = list_page; struct notes *c = p ? p->ctx : NULL;
	if (!c || !c->n) return;
	c->selecting = true; p->on_right = select_end;
	page_select_mode(c->list, true, "");
	list_softkeys(p);
}
static unsigned chosen(struct notes *c, unsigned *picked)
{
	unsigned n = page_selected(c->list, picked, NOTE_MAX, NULL);
	if (!n) shell_toast("No note selected");
	return n;
}
static void selected_deleted(void *user)
{
	(void)user;
	page_t *p = list_page; struct notes *c = p ? p->ctx : NULL;
	if (!c) return;
	unsigned picked[NOTE_MAX], n = page_selected(c->list, picked, NOTE_MAX, NULL), gone = 0;
	for (unsigned i = 0; i < n; i++) {
		if (picked[i] >= c->n) continue;
		char path[PATH_MAX]; note_path(c->v[picked[i]].name, path, sizeof path);
		if (!unlink(path) || errno == ENOENT) gone++;
	}
	select_end(p);
	if (gone < n) shell_toast("Couldn't delete");
	else shell_toast_outcome(gone == 1 ? "Note deleted" : "Notes deleted");
	list_refresh();
}
static void selected_delete(void *user)
{
	(void)user;
	struct notes *c = list_page->ctx; unsigned picked[NOTE_MAX], n = chosen(c, picked);
	if (!n) return;
	char what[32]; snprintf(what, sizeof what, n == 1 ? "%u note" : "%u notes", n);
	page_confirm_choice("Delete these notes?", what, "Delete", selected_deleted, NULL, NULL, true);
}
static void selected_share(void *user)                 /* stock: the texts one after another */
{
	(void)user;
	struct notes *c = list_page->ctx; unsigned picked[NOTE_MAX], n = chosen(c, picked);
	char *all = n ? calloc(1, (size_t)n * (NOTE_BYTES + 2) + 1) : NULL;
	if (!all) return;
	for (unsigned i = 0; i < n; i++) {
		char *text = picked[i] < c->n ? note_text(c->v[picked[i]].name) : NULL;
		if (text && text[0]) { if (all[0]) strcat(all, "\n\n"); strcat(all, text); }
		free(text);
	}
	if (all[0]) apps_share_text(all); else shell_toast("Note unavailable");
	free(all);
}
static void select_all(void *user)
{
	(void)user;
	struct notes *c = list_page->ctx;
	page_select_all(c->list, page_select_any_unselected(c->list));
	list_softkeys(list_page);
}
static void list_options(page_t *p)
{
	struct notes *c = p->ctx;
	if (!c->selecting) { options(focused_note(p), NULL, true); return; }
	static const struct page_option share = {LV_SYMBOL_UPLOAD, "Share", selected_share};
	page_select_options(c->list, select_all, &share, selected_delete, NULL);
}
static void row_focused(lv_event_t *event) { (void)event; if (list_page) list_softkeys(list_page); }
static void list_show(page_t *p)
{
	struct notes *c = p->ctx;
	if (c->selecting) { list_softkeys(p); return; }   /* back from its Options: the rows and their ticks stay */
	load(c);
	lv_obj_clean(c->list);
	for (unsigned i = 0; i < c->n; i++) {
		char when[48]; date_line(c->v[i].modified, "%Y/%m/%d  %A", when, sizeof when);   /* stock yyyy/MM/dd, weekday */
		lv_obj_t *row = page_notice_row(p, c->list, LV_SYMBOL_EDIT, c->v[i].title, when, "", false, NULL, clicked,
						(void *)(uintptr_t)i);
		lv_obj_add_event_cb(row, row_focused, LV_EVENT_FOCUSED, NULL);
	}
	if (!c->n) page_empty(c->list, "No note");
	list_softkeys(p);
}
static void list_refresh(void) { if (list_page && page_top() == list_page) list_show(list_page); }
static bool list_key(page_t *p, int code)
{
	struct notes *c = p->ctx;
	if (c->selecting && code == K_OK) {
		lv_obj_t *row = lv_group_get_focused(p->group);
		if (row && lv_obj_get_parent(row) == c->list) page_select_toggle(row);
		list_softkeys(p);
		return true;
	}
	if (c->selecting && code == K_BACK) { select_end(p); return true; }
	if (code == K_OK && !c->n) { editor_open(NULL, NULL); return true; }
	return false;
}
static void list_destroyed(page_t *p) { struct notes *c = p->ctx; free(c->v); free(c); list_page = NULL; }

void note_open(void)
{
	if (list_page) return;
	struct notes *c = calloc(1, sizeof *c);
	if (!c) return;
	page_t *p = page_push("Note List");
	if (!p) { free(c); return; }
	list_page = p;
	p->ctx = c; p->on_left = list_options; p->on_key = list_key; p->on_show = list_show; p->on_destroy = list_destroyed;
	c->list = page_list(p);
	list_show(p);
}
