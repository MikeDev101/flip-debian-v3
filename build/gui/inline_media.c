/* Inline media components: content shows itself where it is listed (docs/ui/STANDARD.md C6).
 *   inline_picture()     a picture drawn in place at a given size: a photo in a conversation bubble (inline_photo),
 *                        a song's or an album's picture (Music); a designed symbol until it comes, or if it never does
 *   inline_video()       a video's first frame with a play mark over it (stock MessageListItem's video_play)
 *   inline_audio_line()  one line that plays a clip in place and shows its position
 * Apps pass data (a path) and get an object back; all drawing, loading and lifetime is here.
 * Lifetime: pixel buffers belong to the object and are freed when it is deleted; a late thumbnail result for a
 * deleted object is ignored; deleting the line that is playing stops playback; media_interrupt() (call, lid)
 * stops it too. Thumbnails come from the bounded worker the Gallery uses, newest twelve per request.
 * Memory: a list scrolled through keeps at most INLINE_KEPT bytes of pictures; past that, the ones scrolled out of
 * sight give their pixels back (their symbol returns) and are made again when they come back into view. */
#include "flipui.h"
#include <errno.h>
#include <dirent.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

struct photo { struct photo *next; lv_obj_t *object, *mark; char path[512]; unsigned side; unsigned char *pixels; lv_image_dsc_t image; bool requested, keep_mark; };
struct audio { struct audio *next; lv_obj_t *label; char path[512]; bool active; void (*changed)(void *user); void *user; };
static struct photo *photos;
static struct audio *lines;
static char token[33], cache[640];
static bool busy;
static unsigned worker;
static size_t kept;                    /* bytes of pictures decoded and held by live objects */
/* A conversation's pictures held at once: 16 of the 140 px bubble photos, as flip-media's cache (THUMB_BYTES). */
#define INLINE_KEPT (16u * INLINE_PHOTO_SIDE * INLINE_PHOTO_SIDE * 4u)
/* ---- the thumbnail cache, shared with Gallery: <FLIP_MEDIA_CACHE or /run/flip-media>/<token>/thumb-<32 hex>.bgra */
bool media_cache_open(char out[33], char *directory, size_t size)
{
	const char *fixture = getenv("FLIPUI_MOCK") ? getenv("FLIPUI_GALLERY_TOKEN") : NULL, *root = getenv("FLIP_MEDIA_CACHE");
	if (fixture && strlen(fixture) == 32 && strspn(fixture, "0123456789abcdef") == 32) snprintf(out, 33, "%s", fixture);
	else if (!plat_random_token(out)) return false;
	if (snprintf(directory, size, "%s/%s", root ? root : "/run/flip-media", out) < (int)size) return true;
	out[0] = directory[0] = 0; return false;
}
void media_cache_clean(const char *directory, bool remove)
{
	DIR *dir = opendir(directory); struct dirent *entry;
	while (dir && (entry = readdir(dir))) {
		if (strncmp(entry->d_name, "thumb-", 6) && strncmp(entry->d_name, ".thumb-", 7)) continue;
		char path[960]; if (snprintf(path, sizeof path, "%s/%s", directory, entry->d_name) < (int)sizeof path) unlink(path);
	}
	if (dir) closedir(dir);
	if (remove) rmdir(directory);
}
unsigned char *media_thumb_read(const char *directory, const char *path, unsigned side, lv_image_dsc_t *image)
{
	size_t prefix = strlen(directory);
	if (strncmp(path, directory, prefix) || path[prefix] != '/') return NULL;
	const char *name = path + prefix + 1;
	if (strlen(name) != 43 || strncmp(name, "thumb-", 6) || strspn(name + 6, "0123456789abcdef") != 32 || strcmp(name + 38, ".bgra")) return NULL;
	return media_raw_read(path, side, image);
}
/* A square BGRA raster of exactly side x side written by flip-media (a thumbnail, a contact photo): the pixels the
 * image describes, to free, or NULL (missing, a link, another size). */
unsigned char *media_raw_read(const char *path, unsigned side, lv_image_dsc_t *image)
{
	size_t bytes = (size_t)side * side * 4u;
	int fd = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW); struct stat info;
	if (fd < 0) return NULL;
	if (fstat(fd, &info) || !S_ISREG(info.st_mode) || (size_t)info.st_size != bytes) { close(fd); return NULL; }
	unsigned char *pixels = malloc(bytes); size_t used = 0;
	while (pixels && used < bytes) {
		ssize_t n = read(fd, pixels + used, bytes - used); if (n < 0 && errno == EINTR) continue;
		if (n <= 0) break;
		used += (size_t)n;
	}
	close(fd); if (!pixels || used != bytes) { free(pixels); return NULL; }
	memset(image, 0, sizeof *image);
	image->header.magic = LV_IMAGE_HEADER_MAGIC; image->header.cf = LV_COLOR_FORMAT_ARGB8888;
	image->header.w = image->header.h = side; image->header.stride = side * 4; image->data_size = bytes; image->data = pixels;
	return pixels;
}
static void clear_cache(void)
{
 if (!cache[0] || getenv("FLIPUI_MOCK")) return;
 media_cache_clean(cache, !photos);
 if(!photos)token[0]=cache[0]=0;
}
void inline_media_suspend(void)
{
 media_inline_stop();job_cancel_user(&worker);busy=false;
 for(struct photo *p=photos;p;p=p->next)if(!p->pixels && p->path[0])p->requested=false;
 clear_cache();
}


unsigned inline_media_live(void)
{
	unsigned count = 0;
	for (struct photo *p = photos; p; p = p->next) count++;
	for (struct audio *a = lines; a; a = a->next) count++;
	return count;
}
size_t inline_media_kept(void) { return kept; }
static bool setup(void) { return token[0] || media_cache_open(token, cache, sizeof cache); }

/* ------------------------------------------------------------------ photo */
static void photo_deleted(lv_event_t *event)
{
	struct photo *photo = lv_event_get_user_data(event);
	LIST_UNLINK(photos, photo);
	lv_image_cache_drop(&photo->image);
	if (photo->pixels) kept -= (size_t)photo->side * photo->side * 4u;
	free(photo->pixels); free(photo);
	if(!photos)inline_media_suspend();
}
static bool photo_show(struct photo *photo, const char *path)
{
	photo->pixels = media_thumb_read(cache, path, photo->side, &photo->image);
	if (!photo->pixels) return false;
	kept += (size_t)photo->side * photo->side * 4u;
	if (!photo->keep_mark) lv_obj_add_flag(photo->mark, LV_OBJ_FLAG_HIDDEN);      /* the placeholder symbol */
	lv_image_set_src(photo->object, &photo->image); return true;
}
/* Its pixels given back: the symbol again, and asked for anew when it is in sight. */
static void photo_release(struct photo *photo)
{
	lv_image_set_src(photo->object, NULL); lv_image_cache_drop(&photo->image);
	free(photo->pixels); photo->pixels = NULL; photo->requested = false;
	kept -= (size_t)photo->side * photo->side * 4u;
	lv_obj_remove_flag(photo->mark, LV_OBJ_FLAG_HIDDEN);
}
static void photos_loaded(int status, const char *output, void *user)
{
	(void)user; if(status)return; const char *cursor = output, *end;
	while ((end = strchr(cursor, '\n'))) {
		char *row = strndup(cursor, (size_t)(end - cursor)); cursor = end + 1;
		char *thumb = row ? strchr(row, '\t') : NULL, *state = thumb ? strchr(thumb + 1, '\t') : NULL;
		if (thumb && state) {
			*thumb++ = 0; *state++ = 0;
			if (state[0] == '0' && (state[1] == '\t' || !state[1]))
				for (struct photo *photo = photos; photo; photo = photo->next)      /* only objects that still exist */
					if (!photo->pixels && photo->requested && !strcmp(photo->path,row) && photo_show(photo,thumb)) break;   /* its size */
		}
		free(row);
	}
}
static lv_style_t photo_bg_style, photo_placeholder_style, play_mark_style;
static bool media_styles_ready;

void inline_media_theme(void)
{
	bool report = media_styles_ready;
	if (!media_styles_ready) {
		lv_style_init(&photo_bg_style);
		lv_style_set_bg_opa(&photo_bg_style, LV_OPA_COVER);
		lv_style_init(&photo_placeholder_style);
		/* stock video_play: a round 54 % black disc with a white triangle, the same over any frame and theme */
		lv_style_init(&play_mark_style);
		lv_style_set_bg_opa(&play_mark_style, LV_OPA_50); lv_style_set_bg_color(&play_mark_style, lv_color_black());
		lv_style_set_radius(&play_mark_style, LV_RADIUS_CIRCLE); lv_style_set_text_color(&play_mark_style, lv_color_white());
		lv_style_set_text_align(&play_mark_style, LV_TEXT_ALIGN_CENTER);
		media_styles_ready = true;
	}
	bool dark = shell_dark_mode();
	lv_style_set_bg_color(&photo_bg_style, lv_color_hex(dark ? 0x0b0e12 : 0xcfd6e0));
	lv_style_set_text_color(&photo_placeholder_style, lv_color_hex(dark ? 0xaeb6c2 : 0x6b7686));
	if (report) {
		lv_obj_report_style_change(&photo_bg_style);
		lv_obj_report_style_change(&photo_placeholder_style);
	}
}

static void scrolled(lv_event_t *event) {inline_photos_load(lv_event_get_current_target(event));}
lv_obj_t *inline_picture(lv_obj_t *parent, const char *path, unsigned side, const char *symbol, const lv_font_t *font)
{
	bool picture = path && path[0] == '/';                     /* none: the symbol for good, nothing is asked for */
	if ((picture && strlen(path) >= sizeof ((struct photo *)0)->path) || !side || side > INLINE_PHOTO_SIDE || (picture && !setup())) return NULL;
	if (!media_styles_ready) inline_media_theme();
	struct photo *photo = calloc(1, sizeof *photo); if (!photo) return NULL;
	photo->object = lv_image_create(parent); snprintf(photo->path, sizeof photo->path, "%s", picture ? path : "");
	photo->side = side; photo->requested = !picture;
	lv_obj_set_size(photo->object, (int32_t)side, (int32_t)side);
	lv_obj_add_style(photo->object, &photo_bg_style, 0);
	/* Until the thumbnail is there (or if it never comes) the place shows the symbol (a picture, a note), as a Gallery
	 * tile does, not an empty box. The thumbnail replaces it. */
	lv_obj_t *placeholder = photo->mark = lv_label_create(photo->object);
	lv_label_set_text(placeholder, symbol ? symbol : LV_SYMBOL_IMAGE);
	lv_obj_add_style(placeholder, &photo_placeholder_style, 0);
	if (font) lv_obj_set_style_text_font(placeholder, font, 0);
	lv_obj_center(placeholder);
	lv_obj_add_event_cb(photo->object, photo_deleted, LV_EVENT_DELETE, photo);
	photo->next = photos; photos = photo;
 for(lv_obj_t *list=parent;list;list=lv_obj_get_parent(list))if(lv_obj_check_type(list,&lv_list_class)) {
  if(!lv_obj_has_flag(list,LV_OBJ_FLAG_USER_2)){lv_obj_add_flag(list,LV_OBJ_FLAG_USER_2);lv_obj_add_event_cb(list,scrolled,LV_EVENT_SCROLL_END,NULL);}break;
 }
	return photo->object;
}
lv_obj_t *inline_photo(lv_obj_t *parent, const char *path)
{
	return path && path[0] == '/' ? inline_picture(parent, path, INLINE_PHOTO_SIDE, LV_SYMBOL_IMAGE, NULL) : NULL;
}
/* The play mark is the tile's symbol and stays over the frame once it comes (no frame: the mark alone). */
lv_obj_t *inline_video(lv_obj_t *parent, const char *path)
{
	lv_obj_t *poster = path && path[0] == '/' ? inline_picture(parent, path, INLINE_PHOTO_SIDE, LV_SYMBOL_PLAY, NULL) : NULL;
	if (!poster) return NULL;
	struct photo *photo = photos;                                 /* the one just made: the list head */
	photo->keep_mark = true;
	lv_obj_remove_style(photo->mark, &photo_placeholder_style, 0); lv_obj_add_style(photo->mark, &play_mark_style, 0);
	const lv_font_t *font = lv_obj_get_style_text_font(photo->mark, 0);
	lv_obj_set_size(photo->mark, 44, 44); lv_obj_set_style_pad_top(photo->mark, (44 - font->line_height) / 2, 0);
	lv_obj_set_style_pad_left(photo->mark, 3, 0);                 /* the triangle's weight, not its box, centred */
	lv_obj_center(photo->mark);
	return poster;
}
/* Past INLINE_KEPT, this list's pictures out of sight give their pixels back. Only this list's: a page below keeps
 * its pictures for when it comes back. */
static void release_hidden(lv_obj_t *list)
{
	for (struct photo *photo = photos; photo && kept > INLINE_KEPT; photo = photo->next) {
		if (!photo->pixels || lv_obj_is_visible(photo->object)) continue;
		lv_obj_t *parent = lv_obj_get_parent(photo->object);
		while (parent && parent != list) parent = lv_obj_get_parent(parent);
		if (parent) photo_release(photo);
	}
}
static void photos_finished(int status,const char *output,void *user)
{
 photos_loaded(status,output,user);busy=false;
 inline_photos_load(NULL);                     /* pictures of another size, or more than one batch, still waiting */
}
/* A short conversation should show both messages. Reduce a thumbnail only by the small overflow, never below 96 px:
 * when that cannot make both fit (two photo messages), the photo keeps its size and the thread scrolls as a long one
 * (it was shrunk to 96 px for nothing). Long threads keep normal free scrolling and the full 140 px thumbnail. It fits
 * the conversation it is given (the one just loaded or scrolled), never whichever page happens to be in front. */
static void fit_short_thread(lv_obj_t *list)
{
 if(!list || !lv_obj_has_flag(list,LV_OBJ_FLAG_USER_1) || lv_obj_get_child_count(list)>2)return;
 lv_obj_update_layout(list);int total=lv_obj_get_style_pad_row(list,0),available=lv_obj_get_content_height(list);
 for(unsigned i=0;i<lv_obj_get_child_count(list);i++)total+=lv_obj_get_height(lv_obj_get_child(list,i));
 if(total>available)for(struct photo *photo=photos;photo;photo=photo->next) {
  if(lv_obj_get_parent(lv_obj_get_parent(photo->object))!=list)continue;
  int side=lv_obj_get_height(photo->object)-(total-available);if(side<96)break;
  if(side<(int)INLINE_PHOTO_SIDE){lv_obj_set_size(photo->object,side,side);lv_image_set_inner_align(photo->object,LV_IMAGE_ALIGN_CENTER);lv_image_set_scale(photo->object,side*256/INLINE_PHOTO_SIDE);}
  break;
 }
 lv_obj_update_layout(list);
 total=lv_obj_get_style_pad_row(list,0);
 for(unsigned i=0;i<lv_obj_get_child_count(list);i++)total+=lv_obj_get_height(lv_obj_get_child(list,i));
 if(total<=available)lv_obj_scroll_to_y(list,0,LV_ANIM_OFF);
}
void inline_photos_load(lv_obj_t *list)
{
 fit_short_thread(list);
 if(list)release_hidden(list);
 if(busy)return;

	/* One batch is one size: the first waiting picture's (the worker makes one size per run). */
	unsigned side = 0; char size[12];
	for (struct photo *photo = photos; photo && !side; photo = photo->next)
		if (!photo->pixels && !photo->requested && lv_obj_is_visible(photo->object)) side = photo->side;
	if (!side) return;
	snprintf(size, sizeof size, "%u", side);
	const char *argv[20] = {"flip-media", "thumbnails", "--side", size, token}; unsigned count = 5;
	for (struct photo *photo = photos; photo && count < 17; photo = photo->next)      /* list head = newest */
		if (!photo->pixels && !photo->requested && photo->side == side && lv_obj_is_visible(photo->object)) { photo->requested = true; argv[count++] = photo->path; }
	if (count == 5 || !setup()) return;
	argv[count] = NULL;
	busy=true;job_run_argv_progress(argv, photos_finished, photos_loaded, &worker, true);
}

/* ------------------------------------------------------------------ audio line */
void inline_audio_text(lv_obj_t *label, int state, unsigned elapsed, unsigned duration, const char *idle)
{
	if (state == 2 && duration) lv_label_set_text_fmt(label, LV_SYMBOL_PAUSE "  %u:%02u / %u:%02u", elapsed / 60000, elapsed / 1000 % 60, duration / 60000, duration / 1000 % 60);
	else if (state == 2) lv_label_set_text_fmt(label, LV_SYMBOL_PAUSE "  %u:%02u", elapsed / 60000, elapsed / 1000 % 60);
	else lv_label_set_text(label, state == 1 ? LV_SYMBOL_AUDIO "  ..." : idle);
}
static void line_state(void *user, int state, unsigned elapsed, unsigned duration)
{
	(void)user; const char *path = media_inline_path();
	for (struct audio *line = lines; line; line = line->next) {
		if (strcmp(line->path, path)) continue;
		line->active = state != 0;
		inline_audio_text(line->label, state, elapsed, duration, LV_SYMBOL_AUDIO "  Voice note");
		if (line->changed) line->changed(line->user);
	}
}
static struct audio *line_of(const lv_obj_t *label)
{
	for (struct audio *line = lines; line; line = line->next) if (line->label == label) return line;
	return NULL;
}
static void line_deleted(lv_event_t *event)
{
	struct audio *line = lv_event_get_user_data(event);
	LIST_UNLINK(lines, line);                    /* unlinked first: the stop below must not touch it */
	if (line->active) media_inline_stop();
	free(line);
}
lv_obj_t *inline_audio_line(lv_obj_t *parent, const char *path, void (*changed)(void *user), void *user)
{
	if (!path || path[0] != '/' || strlen(path) >= sizeof ((struct audio *)0)->path) return NULL;
	struct audio *line = calloc(1, sizeof *line); if (!line) return NULL;
	line->label = lv_label_create(parent); snprintf(line->path, sizeof line->path, "%s", path);
	line->changed = changed; line->user = user;
	lv_label_set_text(line->label, LV_SYMBOL_AUDIO "  Voice note");
	lv_obj_set_width(line->label, lv_pct(100)); lv_label_set_long_mode(line->label, LV_LABEL_LONG_DOT);
	lv_obj_add_event_cb(line->label, line_deleted, LV_EVENT_DELETE, line);
	line->next = lines; lines = line;
	return line->label;
}
bool inline_audio_active(const lv_obj_t *label)
{
	struct audio *line = line_of(label);
	return line && line->active;
}
void inline_audio_toggle(lv_obj_t *label)
{
	struct audio *line = line_of(label); if (line) media_inline_toggle(line->path, line_state, NULL);
}
