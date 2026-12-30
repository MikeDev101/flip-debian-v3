/* See stations.h. */
#define _GNU_SOURCE
#include "stations.h"
#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>

static size_t scheme_length(const char *url)
{
    return !strncasecmp(url, "http://", 7) ? 7 : !strncasecmp(url, "https://", 8) ? 8 : 0;
}
const char *station_short(const char *url) { return url + scheme_length(url); }
/* A scheme, a host and only characters an address has: no spaces, no controls (it goes into a file of lines). */
static bool address_valid(const char *url)
{
    size_t scheme = scheme_length(url), length = strlen(url);
    unsigned char host = (unsigned char)url[scheme];       /* a letter or digit of any script, or [ of an IPv6 address */
    if (!scheme || length > STATION_ADDRESS_MAX || !(isalnum(host) || host == '[' || host >= 0x80)) return false;
    for (const unsigned char *c = (const unsigned char *)url; *c; c++) if (*c <= ' ' || *c == 0x7f) return false;
    return true;
}
bool station_address(char *out, size_t size, const char *typed)
{
    while (*typed && (unsigned char)*typed <= ' ') typed++;
    size_t length = strlen(typed);
    while (length && (unsigned char)typed[length - 1] <= ' ') length--;
    size_t scheme = scheme_length(typed);
    /* The scheme in small letters: a field that starts with a capital writes "Http://". */
    int n = snprintf(out, size, "%s%.*s", scheme == 8 ? "https://" : "http://", (int)(length > scheme ? length - scheme : 0), typed + scheme);
    return n > 0 && (size_t)n < size && !memmem(out + (scheme == 8 ? 8 : 7), strlen(out) - (scheme == 8 ? 8 : 7), "://", 3) && address_valid(out);
}

/* A copy without what a line cannot hold, cut at `max` bytes between characters. */
static char *field(const char *text, size_t length, size_t max)
{
    while (length && (unsigned char)text[0] <= ' ') { text++; length--; }
    if (length > max) { length = max; while (length && ((unsigned char)text[length] & 0xc0) == 0x80) length--; }
    while (length && (unsigned char)text[length - 1] <= ' ') length--;
    char *copy = strndup(text, length);
    for (char *c = copy; c && *c; c++) if ((unsigned char)*c < ' ' || *c == 0x7f) *c = ' ';
    return copy;
}
static void station_free(struct station *s) { free(s->url); free(s->name); free(s->info); }
int stations_find(const struct stations *list, const char *url)
{
    for (unsigned i = 0; url && i < list->count; i++) if (!strcmp(list->items[i].url, url)) return (int)i;
    return -1;
}
bool stations_put(struct stations *list, const char *url, const char *name, const char *info)
{
    if (!url || !address_valid(url)) return false;
    int at = stations_find(list, url);
    if (at < 0 && list->count >= STATIONS_MAX) return false;
    struct station fresh = {strdup(url), field(name ? name : "", name ? strlen(name) : 0, STATION_NAME_MAX),
                            info || at < 0 ? field(info ? info : "", info ? strlen(info) : 0, STATION_NAME_MAX) : strdup(list->items[at].info)};
    if (fresh.name && !fresh.name[0]) { free(fresh.name); fresh.name = strndup(station_short(url), STATION_NAME_MAX); }
    struct station *items = list->items;
    if (at < 0) { items = realloc(list->items, (list->count + 1) * sizeof *items); if (items) list->items = items; }
    if (!fresh.url || !fresh.name || !fresh.info || !items) { station_free(&fresh); return false; }
    if (at < 0) at = (int)list->count++; else station_free(&items[at]);
    items[at] = fresh;
    return true;
}
void stations_remove(struct stations *list, unsigned index)
{
    if (index >= list->count) return;
    station_free(&list->items[index]);
    memmove(list->items + index, list->items + index + 1, (--list->count - index) * sizeof *list->items);
}
void stations_free(struct stations *list)
{
    for (unsigned i = 0; i < list->count; i++) station_free(&list->items[i]);
    free(list->items); *list = (struct stations){NULL, 0};
}
void stations_parse(struct stations *list, const char *text, size_t length)
{
    *list = (struct stations){NULL, 0};
    for (const char *end = text + length; text < end; ) {
        const char *line_end = memchr(text, '\n', (size_t)(end - text)); if (!line_end) line_end = end;
        char *parts[3] = {NULL, NULL, NULL};
        for (unsigned i = 0; i < 3 && text <= line_end; i++) {
            const char *tab = memchr(text, '\t', (size_t)(line_end - text)); if (!tab) tab = line_end;
            parts[i] = strndup(text, (size_t)(tab - text)); text = tab + 1;
        }
        if (parts[0] && stations_find(list, parts[0]) < 0) stations_put(list, parts[0], parts[1], parts[2]);
        for (unsigned i = 0; i < 3; i++) free(parts[i]);
        text = line_end + 1;
    }
}
char *stations_text(const struct stations *list)
{
    char *text = NULL; size_t size = 0; FILE *out = open_memstream(&text, &size);
    if (!out) return NULL;
    for (unsigned i = 0; i < list->count; i++) fprintf(out, "%s\t%s\t%s\n", list->items[i].url, list->items[i].name, list->items[i].info);
    bool failed = ferror(out) != 0;
    if (fclose(out) || failed) { free(text); return NULL; }
    return text;
}
