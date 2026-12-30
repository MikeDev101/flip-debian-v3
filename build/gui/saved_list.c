#include "saved_list.h"
#include "flipui.h"
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define SAVED_BYTES (STATIONS_MAX * (STATION_ADDRESS_MAX + 2 * STATION_NAME_MAX + 3))

void saved_list_read(struct saved_list *s, const char *path)
{
    if (s->state == SAVED_READ) return;
    FILE *f = fopen(path, "re");
    if (!f && errno == ENOENT) { stations_parse(&s->list, s->first, strlen(s->first)); s->state = SAVED_READ; return; }
    char *text = f ? malloc(SAVED_BYTES) : NULL; size_t length = text ? fread(text, 1, SAVED_BYTES, f) : 0;
    bool whole = text && !ferror(f);
    if (f) fclose(f);
    if (whole) stations_parse(&s->list, text, length);
    free(text);
    s->state = whole ? SAVED_READ : SAVED_UNREADABLE;       /* never written over while it cannot be read */
}
bool saved_list_change(struct saved_list *s, const char *path, const char *url, const char *name, const char *info)
{
    saved_list_read(s, path);
    if (s->state != SAVED_READ) { shell_toast("Could not save"); return false; }
    int at = stations_find(&s->list, url);
    if (at < 0 && name && s->list.count >= STATIONS_MAX) { shell_toast(s->full); return false; }
    char *text = stations_text(&s->list); struct stations changed = {NULL, 0};
    if (text) stations_parse(&changed, text, strlen(text));
    bool ok = text && changed.count == s->list.count;       /* a copy cut short by memory is not one */
    free(text); text = NULL;
    if (ok && name) ok = stations_put(&changed, url, name, info);
    else if (ok && at >= 0) stations_remove(&changed, (unsigned)at);
    if (ok) ok = (text = stations_text(&changed)) != NULL;
    if (!ok) shell_toast("Could not save");
    else ok = plat_write_file(path, text);                  /* says so itself when it fails */
    free(text);
    if (!ok) { stations_free(&changed); return false; }
    stations_free(&s->list); s->list = changed;
    return true;
}
void saved_list_rename(const char *url, const char *name, void (*renamed)(void *url, const char *name))
{
    page_text_entry(&(struct page_entry){.title = "Rename", .placeholder = "Name", .verb = "Save", .initial = name}, renamed, strdup(url), free);
}
