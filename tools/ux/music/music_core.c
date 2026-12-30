/* Music: library model and player rules (see music_core.h). No toolkit, no I/O: host-tested. */
#define _GNU_SOURCE
#include "music_core.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <errno.h>

/* ------------------------------------------------------------------ library */
static void unescape(char *text, bool shown)
{
    char *out = text;
    for (char *in = text; *in; in++) {
        if (*in == '\\' && in[1]) { in++; *out++ = *in == 'n' ? '\n' : *in == 'r' ? '\r' : *in == 't' ? '\t' : *in; }
        else *out++ = *in;
    }
    *out = 0;
    if (shown) for (char *c = text; *c; c++) if ((unsigned char)*c < 32) *c = ' ';   /* one line on screen; a path stays exact */
}
static int by_path(const void *a, const void *b)
{
    return strcmp(((const struct music_song *)a)->path, ((const struct music_song *)b)->path);
}
static int playlist_order(const void *a, const void *b);
bool music_library_parse(struct music_library *library, const char *text, size_t length)
{
    memset(library, 0, sizeof *library);
    static const char header[] = "#flip-music 3\n";
    if (!text || length < sizeof header - 1 || memcmp(text, header, sizeof header - 1)) return false;
    library->text = malloc(length + 1);
    if (!library->text) return false;
    memcpy(library->text, text, length); library->text[length] = 0;
    unsigned lines = 1;
    for (size_t i = 0; i < length; i++) lines += library->text[i] == '\n';
    library->songs = calloc(lines, sizeof *library->songs);
    library->volumes = calloc(lines, sizeof *library->volumes);
    library->playlists = calloc(lines, sizeof *library->playlists);
    if (!library->songs || !library->volumes || !library->playlists) { music_library_free(library); return false; }
    char *line = library->text + sizeof header - 1, *next;
    for (; *line; line = next) {
        next = strchr(line, '\n');
        if (next) *next++ = 0; else next = line + strlen(line);
        if (!strncmp(line, "#volume\t", 8)) {                       /* #volume ID /root */
            char *id = line + 8, *root = strchr(id, '\t');
            if (!root || strchr(root + 1, '\t')) continue;
            *root++ = 0; unescape(id, false); unescape(root, false);
            if (id[0] && root[0] == '/') library->volumes[library->volume_count++] = (struct music_volume_root){id, root};
            continue;
        }
        if (!strncmp(line, "#playlist\t", 10)) {                    /* #playlist /path */
            char *path = line + 10; unescape(path, false);
            if (path[0] == '/' && music_playlist_file(path) && !(library->playlists[library->playlist_count] = strdup(path))) {
                music_library_free(library); return false;
            }
            if (path[0] == '/' && music_playlist_file(path)) library->playlist_count++;
            continue;
        }
        if (*line == '#') continue;                                  /* #decoder */
        char *field[14]; unsigned n = 0;
        for (char *cursor = line; n < 14; n++) {
            field[n] = cursor;
            char *tab = strchr(cursor, '\t');
            if (!tab) { n++; break; }
            *tab = 0; cursor = tab + 1;
        }
        if (n != 14 || strchr(field[13], '\t') || strcmp(field[13], "ok") || field[0][0] != '/') continue;
        for (unsigned i = 0; i < 10; i++) unescape(field[i], i > 0 && i < 5);
        char *end; unsigned long long identity[4];
        unsigned long track = strtoul(field[5], &end, 10); if (*end) continue;
        unsigned long duration = strtoul(field[6], &end, 10); if (*end || duration > 24UL * 3600 * 1000) continue;
        bool valid = field[9][0];
        for (unsigned i = 0; i < 4 && valid; i++) {                 /* added, then the file's identity */
            const char *number = field[i ? 9 + i : 8];
            identity[i] = strtoull(number, &end, 10); valid = number[0] && !*end;
        }
        if (!valid) continue;
        const char *picture = !strcmp(field[7], "=") || field[7][0] == '/' ? field[7] : "";
        library->songs[library->count++] = (struct music_song){field[0], field[1], field[2], field[3], field[4], picture, field[9],
            (unsigned)(track > 9999 ? 0 : track), (unsigned)duration, identity[0], identity[1], identity[2], identity[3]};
    }
    qsort(library->songs, library->count, sizeof *library->songs, by_path);
    qsort(library->playlists, library->playlist_count, sizeof *library->playlists, playlist_order);
    return true;
}
void music_library_free(struct music_library *library)
{
    for (unsigned i = 0; library->playlists && i < library->playlist_count; i++) free(library->playlists[i]);
    free(library->songs); free(library->volumes); free(library->playlists); free(library->text);
    memset(library, 0, sizeof *library);
}
int music_library_find(const struct music_library *library, const char *path)
{
    struct music_song key = {.path = path};
    struct music_song *found = library->songs ? bsearch(&key, library->songs, library->count, sizeof key, by_path) : NULL;
    return found ? (int)(found - library->songs) : -1;
}
const char *music_song_title(const struct music_song *song, char *buffer, size_t size)
{
    if (song->title[0]) return song->title;
    const char *base = strrchr(song->path, '/'); base = base ? base + 1 : song->path;
    const char *dot = strrchr(base, '.');
    size_t length = dot && dot != base ? (size_t)(dot - base) : strlen(base), used = 0;
    /* A name need not be UTF-8 (any byte but NUL and "/" is legal): what cannot be shown becomes U+FFFD. */
    const unsigned char *c = (const unsigned char *)base, *end = c + length;
    while (c < end && used + 4 < size) {
        unsigned need = *c < 0x80 ? 0 : (*c & 0xe0) == 0xc0 && *c >= 0xc2 ? 1 : (*c & 0xf0) == 0xe0 ? 2 : (*c & 0xf8) == 0xf0 && *c <= 0xf4 ? 3 : 4;
        bool valid = need < 4 && c + need < end + (need ? 0 : 1);
        for (unsigned i = 1; valid && i <= need; i++) valid = c + i < end && (c[i] & 0xc0) == 0x80;
        if (valid) { memcpy(buffer + used, c, need + 1); used += need + 1; c += need + 1; }
        else { memcpy(buffer + used, "\xef\xbf\xbd", 3); used += 3; c++; }
    }
    buffer[used < size ? used : size - 1] = 0;
    return buffer;
}
const char *music_song_artist(const struct music_song *song) { return song->artist[0] ? song->artist : "Unknown artist"; }
const char *music_song_album(const struct music_song *song) { return song->album[0] ? song->album : "Unknown album"; }
const char *music_song_album_artist(const struct music_song *song)
{
    return song->album_artist && song->album_artist[0] ? song->album_artist : music_song_artist(song);
}
const char *music_song_picture(const struct music_song *song)
{
    return !song->picture ? NULL : !strcmp(song->picture, "=") ? song->path : song->picture[0] == '/' ? song->picture : NULL;
}
void music_format_time(char *out, size_t size, unsigned ms)
{
    unsigned seconds = ms / 1000;
    if (seconds >= 3600) snprintf(out, size, "%u:%02u:%02u", seconds / 3600, seconds / 60 % 60, seconds % 60);
    else snprintf(out, size, "%u:%02u", seconds / 60, seconds % 60);
}

/* The one ordering for names: case-insensitive (C locale, as Files), then exact, so it is total and stable. */
static int names(const char *a, const char *b) { int c = strcasecmp(a, b); return c ? c : strcmp(a, b); }
static size_t folder_length(const char *path) { const char *slash = strrchr(path, '/'); return slash ? (size_t)(slash - path) : 0; }
static int folders(const char *a, const char *b)
{
    size_t la = folder_length(a), lb = folder_length(b);
    const char *ba = a + la, *bb = b + lb;            /* "/name" of the folder itself, then its whole path */
    while (ba > a && ba[-1] != '/') ba--;
    while (bb > b && bb[-1] != '/') bb--;
    size_t na = (size_t)(a + la - ba), nb = (size_t)(b + lb - bb);
    int c = strncasecmp(ba, bb, na < nb ? na : nb); if (c) return c;
    if (na != nb) return na < nb ? -1 : 1;
    c = strncmp(a, b, la < lb ? la : lb); if (c) return c;
    return la == lb ? 0 : la < lb ? -1 : 1;
}
struct order_context { const struct music_library *library; enum music_view kind; };
static int song_order(const void *a, const void *b, void *data)
{
    const struct order_context *o = data;
    const struct music_song *x = &o->library->songs[*(const unsigned *)a], *y = &o->library->songs[*(const unsigned *)b];
    char tx[256], ty[256]; int c = 0;
    if (o->kind == MUSIC_ARTIST && (c = names(music_song_album(x), music_song_album(y)))) return c;
    if (o->kind == MUSIC_ARTIST || o->kind == MUSIC_ALBUM) {
        if ((x->track == 0) != (y->track == 0)) return x->track == 0 ? 1 : -1;      /* numbered tracks first */
        if (x->track != y->track) return x->track < y->track ? -1 : 1;
    }
    if (o->kind == MUSIC_FOLDER) {
        const char *bx = strrchr(x->path, '/'), *by = strrchr(y->path, '/');
        if ((c = names(bx ? bx + 1 : x->path, by ? by + 1 : y->path))) return c;
    }
    if ((c = names(music_song_title(x, tx, sizeof tx), music_song_title(y, ty, sizeof ty)))) return c;
    if ((c = names(music_song_artist(x), music_song_artist(y)))) return c;
    return strcmp(x->path, y->path);
}
/* An album is its name and its album artist. */
static const char *album_key(const struct music_song *song, char *buffer, size_t size)
{
    snprintf(buffer, size, "%s" MUSIC_KEY_SEPARATOR "%s", music_song_album(song), music_song_album_artist(song));
    return buffer;
}
static bool in_view(const struct music_song *song, enum music_view kind, const char *key)
{
    char buffer[1100];
    switch (kind) {
    case MUSIC_ARTIST: return !strcmp(music_song_artist(song), key);
    case MUSIC_ALBUM: return !strcmp(album_key(song, buffer, sizeof buffer), key);
    case MUSIC_FOLDER: return folder_length(song->path) == strlen(key) && !strncmp(song->path, key, strlen(key));
    default: return true;
    }
}
unsigned *music_view_songs(const struct music_library *library, enum music_view kind, const char *key, unsigned *count)
{
    *count = 0;
    unsigned *out = malloc((library->count ? library->count : 1) * sizeof *out);
    if (!out) return NULL;
    for (unsigned i = 0; i < library->count; i++) if (in_view(&library->songs[i], kind, key ? key : "")) out[(*count)++] = i;
    struct order_context o = {library, kind};
    qsort_r(out, *count, sizeof *out, song_order, &o);
    return out;
}
const char *music_group_key(const struct music_library *library, enum music_view kind, unsigned song, char *buffer, size_t size)
{
    const struct music_song *s = &library->songs[song];
    if (kind == MUSIC_ARTIST) return music_song_artist(s);
    if (kind == MUSIC_ALBUM) return album_key(s, buffer, size);
    snprintf(buffer, size, "%.*s", (int)folder_length(s->path), s->path);
    return buffer;
}
static int group_order(const void *a, const void *b, void *data)
{
    const struct order_context *o = data;
    unsigned x = *(const unsigned *)a, y = *(const unsigned *)b;
    if (o->kind == MUSIC_FOLDER) { int c = folders(o->library->songs[x].path, o->library->songs[y].path); return c ? c : (x > y) - (x < y); }
    char bx[1100], by[1100];
    int c = names(music_group_key(o->library, o->kind, x, bx, sizeof bx), music_group_key(o->library, o->kind, y, by, sizeof by));
    if (c) return c;
    if (o->kind == MUSIC_ALBUM) {                     /* the album's first song with a picture comes first */
        bool px = music_song_picture(&o->library->songs[x]), py = music_song_picture(&o->library->songs[y]);
        if (px != py) return px ? -1 : 1;
        if ((c = song_order(a, b, data))) return c;
    }
    return (x > y) - (x < y);
}
static bool same_group(const struct music_library *library, enum music_view kind, unsigned a, unsigned b)
{
    if (kind == MUSIC_FOLDER) {
        const char *x = library->songs[a].path, *y = library->songs[b].path;
        return folder_length(x) == folder_length(y) && !strncmp(x, y, folder_length(x));
    }
    char bx[1100], by[1100];
    return !strcmp(music_group_key(library, kind, a, bx, sizeof bx), music_group_key(library, kind, b, by, sizeof by));
}
unsigned *music_view_groups(const struct music_library *library, enum music_view kind, unsigned *count)
{
    unsigned all = 0, *songs = music_view_songs(library, MUSIC_SONGS, NULL, &all);
    *count = 0;
    if (!songs) return NULL;
    struct order_context o = {library, kind};
    qsort_r(songs, all, sizeof *songs, group_order, &o);
    for (unsigned i = 0; i < all; i++)
        if (!*count || !same_group(library, kind, songs[*count - 1], songs[i])) songs[(*count)++] = songs[i];
    return songs;
}

const char *music_album_picture(const struct music_library *library, unsigned song)
{
    const struct music_song *s = &library->songs[song];
    const char *own = music_song_picture(s);
    if (own) return own;
    char key[1100], other[1100]; album_key(s, key, sizeof key);
    struct order_context o = {library, MUSIC_ALBUM}; int best = -1;
    for (unsigned i = 0; i < library->count; i++) {
        if (!music_song_picture(&library->songs[i]) || strcmp(album_key(&library->songs[i], other, sizeof other), key)) continue;
        unsigned candidate = i, current = (unsigned)best;
        if (best < 0 || song_order(&candidate, &current, &o) < 0) best = (int)i;
    }
    return best >= 0 ? music_song_picture(&library->songs[best]) : NULL;
}

/* ------------------------------------------------------------------ plays */
/* The one tab-separated field escape (index, plays, saved state): backslash, tab, newline and return as \\ \t \n \r.
 * Writes at *out, never past end - 3 (room for one escaped pair and the terminator the caller adds). */
void music_field_escape(char **out, const char *end, const char *text)
{
    for (const char *c = text; *c && *out < end - 3; c++) {
        if (*c == '\\' || *c == '\t' || *c == '\n' || *c == '\r') { *(*out)++ = '\\'; *(*out)++ = *c == '\t' ? 't' : *c == '\n' ? 'n' : *c == '\r' ? 'r' : '\\'; }
        else *(*out)++ = *c;
    }
}
static int stat_order(const void *a, const void *b)
{
    const struct music_stat *x = a, *y = b; int c = strcmp(x->path, y->path);
    return c ? c : strcmp(x->volume, y->volume);
}
static struct music_stat *stat_find(const struct music_stats *stats, const char *path, const char *volume)
{
    struct music_stat key = {(char *)path, (char *)volume, 0, 0};
    return stats->items ? bsearch(&key, stats->items, stats->count, sizeof key, stat_order) : NULL;
}
static void stat_evict(struct music_stats *stats)
{
    while (stats->count > MUSIC_STATS_MAX) {                  /* the song played longest ago goes */
        unsigned oldest = 0;
        for (unsigned i = 1; i < stats->count; i++) if (stats->items[i].last < stats->items[oldest].last) oldest = i;
        free(stats->items[oldest].path); free(stats->items[oldest].volume);
        memmove(&stats->items[oldest], &stats->items[oldest + 1], (stats->count - oldest - 1) * sizeof *stats->items);
        stats->count--;
    }
}
bool music_stats_parse(struct music_stats *stats, const char *text, size_t length)
{
    memset(stats, 0, sizeof *stats);
    static const char header[] = "#flip-music-plays 1\n";
    if (!text || length < sizeof header - 1 || memcmp(text, header, sizeof header - 1)) return false;
    char *copy = malloc(length + 1); if (!copy) return false;
    memcpy(copy, text, length); copy[length] = 0;
    unsigned lines = 1;
    for (size_t i = 0; i < length; i++) lines += copy[i] == '\n';
    stats->items = calloc(lines, sizeof *stats->items);
    if (!stats->items) { free(copy); return false; }
    for (char *line = copy + sizeof header - 1, *next; *line; line = next) {
        next = strchr(line, '\n'); if (next) *next++ = 0; else next = line + strlen(line);
        char *field[4]; unsigned n = 0;
        for (char *cursor = line; n < 4; n++) { field[n] = cursor; char *tab = strchr(cursor, '\t'); if (!tab) { n++; break; } *tab = 0; cursor = tab + 1; }
        if (n != 4 || strchr(field[3], '\t')) continue;
        unescape(field[2], false); unescape(field[3], false);
        char *end; unsigned long count = strtoul(field[0], &end, 10); if (*end || !field[0][0] || !count || count > 1000000) continue;
        long long last = strtoll(field[1], &end, 10); if (*end || !field[1][0] || last < 0) continue;
        if (field[3][0] != '/' || !field[2][0] || stat_find(stats, field[3], field[2])) continue;
        struct music_stat item = {strdup(field[3]), strdup(field[2]), (unsigned)count, last};
        if (!item.path || !item.volume) { free(item.path); free(item.volume); continue; }
        stats->items[stats->count++] = item;
        qsort(stats->items, stats->count, sizeof *stats->items, stat_order);   /* kept sorted for the duplicate check */
    }
    free(copy);
    stat_evict(stats);
    return true;
}
void music_stats_free(struct music_stats *stats)
{
    for (unsigned i = 0; stats->items && i < stats->count; i++) { free(stats->items[i].path); free(stats->items[i].volume); }
    free(stats->items); memset(stats, 0, sizeof *stats);
}
bool music_stats_played(struct music_stats *stats, const char *path, const char *volume, long long now_s)
{
    if (!path || path[0] != '/' || !volume || !volume[0]) return false;
    struct music_stat *found = stat_find(stats, path, volume);
    if (found) { if (found->count < 1000000) found->count++; found->last = now_s; return true; }
    struct music_stat *grown = realloc(stats->items, (stats->count + 1) * sizeof *grown);
    if (!grown) return false;
    stats->items = grown;
    struct music_stat item = {strdup(path), strdup(volume), 1, now_s};
    if (!item.path || !item.volume) { free(item.path); free(item.volume); return false; }
    unsigned at = 0;
    while (at < stats->count && stat_order(&stats->items[at], &item) < 0) at++;
    memmove(&stats->items[at + 1], &stats->items[at], (stats->count - at) * sizeof item);
    stats->items[at] = item; stats->count++;
    stat_evict(stats);
    return true;
}
static size_t stat_size(const struct music_stat *item) { return 48 + 2 * (strlen(item->path) + strlen(item->volume)); }
void music_stats_bound(struct music_stats *stats, size_t bytes)
{
    size_t size = 32;
    for (unsigned i = 0; i < stats->count; i++) size += stat_size(&stats->items[i]);
    while (size > bytes && stats->count) {                       /* the most the text can take; the oldest go */
        unsigned oldest = 0;
        for (unsigned i = 1; i < stats->count; i++) if (stats->items[i].last < stats->items[oldest].last) oldest = i;
        size -= stat_size(&stats->items[oldest]);
        free(stats->items[oldest].path); free(stats->items[oldest].volume);
        memmove(&stats->items[oldest], &stats->items[oldest + 1], (stats->count - oldest - 1) * sizeof *stats->items);
        stats->count--;
    }
}
char *music_stats_text(const struct music_stats *stats)
{
    size_t size = 32;
    for (unsigned i = 0; i < stats->count; i++) size += stat_size(&stats->items[i]);
    char *text = malloc(size), *o = text;
    if (!text) return NULL;
    o += sprintf(o, "#flip-music-plays 1\n");
    for (unsigned i = 0; i < stats->count; i++) {
        o += sprintf(o, "%u\t%lld\t", stats->items[i].count, stats->items[i].last);
        music_field_escape(&o, text + size, stats->items[i].volume); *o++ = '\t';
        music_field_escape(&o, text + size, stats->items[i].path); *o++ = '\n';
    }
    *o = 0;
    return text;
}
struct play_row { unsigned song, count; long long last; };
static int play_order(const void *a, const void *b, void *data)
{
    const struct play_row *x = a, *y = b; const struct order_context *o = data;
    if (o->kind == MUSIC_MOST_PLAYED && x->count != y->count) return x->count > y->count ? -1 : 1;
    if (o->kind == MUSIC_RECENTLY_PLAYED && x->last != y->last) return x->last > y->last ? -1 : 1;
    struct order_context titles = {o->library, MUSIC_SONGS};
    return song_order(&x->song, &y->song, &titles);
}
unsigned *music_view_plays(const struct music_library *library, const struct music_stats *stats, enum music_view kind,
                           long long now_s, unsigned *count)
{
    *count = 0;
    struct play_row *rows = malloc((library->count ? library->count : 1) * sizeof *rows);
    unsigned *out = malloc((library->count ? library->count : 1) * sizeof *out);
    if (!rows || !out) { free(rows); free(out); return NULL; }
    unsigned n = 0;
    for (unsigned i = 0; i < library->count; i++) {
        const struct music_song *s = &library->songs[i];
        const struct music_stat *st = stats ? stat_find(stats, s->path, s->volume) : NULL;
        bool in = kind == MUSIC_RECENTLY_ADDED ? (long long)s->added > now_s - MUSIC_RECENT_WEEKS * 7LL * 86400
                : kind == MUSIC_MOST_PLAYED || kind == MUSIC_RECENTLY_PLAYED ? st && st->count : false;
        if (in) rows[n++] = (struct play_row){i, st ? st->count : 0, st ? st->last : 0};
    }
    struct order_context o = {library, kind};
    qsort_r(rows, n, sizeof *rows, play_order, &o);
    for (unsigned i = 0; i < n; i++) out[i] = rows[i].song;
    *count = n; free(rows);
    return out;
}

/* ------------------------------------------------------------------ playlists */
bool music_playlist_file(const char *name)
{
    const char *dot = name ? strrchr(name, '.') : NULL, *slash = name ? strrchr(name, '/') : NULL;
    return dot && (!slash || dot > slash + 1) && (!strcasecmp(dot, ".m3u") || !strcasecmp(dot, ".m3u8"));
}
const char *music_playlist_name(const char *file, char *buffer, size_t size)
{
    const char *base = strrchr(file, '/'); base = base ? base + 1 : file;
    const char *dot = strrchr(base, '.');
    snprintf(buffer, size, "%.*s", (int)(dot && dot != base ? (size_t)(dot - base) : strlen(base)), base);
    for (char *c = buffer; *c; c++) if ((unsigned char)*c < 32) *c = ' ';
    return buffer;
}
static int playlist_order(const void *a, const void *b)
{
    const char *x = *(char *const *)a, *y = *(char *const *)b; char nx[256], ny[256];
    int c = names(music_playlist_name(x, nx, sizeof nx), music_playlist_name(y, ny, sizeof ny));
    return c ? c : strcmp(x, y);
}
bool music_playlist_name_used(const struct music_library *library, const char *name)
{
    char other[256];
    for (unsigned i = 0; i < library->playlist_count; i++)
        if (!strcasecmp(music_playlist_name(library->playlists[i], other, sizeof other), name)) return true;
    return false;
}
void music_playlist_new_name(const struct music_library *library, char *out, size_t size)
{
    for (unsigned n = 1; ; n++) {                            /* stock new_playlist_name_template "New playlist %d" */
        snprintf(out, size, "New playlist %u", n);
        if (!music_playlist_name_used(library, out) || n > 100000) return;
    }
}
bool music_library_playlist_add(struct music_library *library, const char *file)
{
    for (unsigned i = 0; i < library->playlist_count; i++) if (!strcmp(library->playlists[i], file)) return true;
    char **grown = realloc(library->playlists, (library->playlist_count + 1) * sizeof *grown);
    if (!grown) return false;
    library->playlists = grown;
    if (!(grown[library->playlist_count] = strdup(file))) return false;
    library->playlist_count++;
    qsort(library->playlists, library->playlist_count, sizeof *library->playlists, playlist_order);
    return true;
}
void music_library_playlist_remove(struct music_library *library, const char *file)
{
    for (unsigned i = 0; i < library->playlist_count; i++) if (!strcmp(library->playlists[i], file)) {
        free(library->playlists[i]);
        memmove(&library->playlists[i], &library->playlists[i + 1], (library->playlist_count - i - 1) * sizeof *library->playlists);
        library->playlist_count--; return;
    }
}
/* "a/./b/../c" -> "a/c", "//" -> "/"; the path is absolute. */
static void normalise(char *path)
{
    char *out = path, *in = path;
    while (*in) {
        while (*in == '/') in++;
        char *end = in; while (*end && *end != '/') end++;
        size_t n = (size_t)(end - in);
        if (n == 1 && in[0] == '.') {}
        else if (n == 2 && in[0] == '.' && in[1] == '.') { while (out > path && *--out != '/') {} }
        else if (n) { *out++ = '/'; memmove(out, in, n); out += n; }
        in = end;
    }
    if (out == path) *out++ = '/';
    *out = 0;
}
static const char *volume_root(const struct music_library *library, const char *id)
{
    for (unsigned i = 0; library && i < library->volume_count; i++) if (!strcmp(library->volumes[i].id, id)) return library->volumes[i].root;
    return NULL;
}
static char *resolve(const struct music_library *library, const char *folder, const char *line, size_t length)
{
    char text[4096];
    if (length >= sizeof text) return NULL;
    memcpy(text, line, length); text[length] = 0;
    for (char *c = text; *c; c++) if (*c == '\\') *c = '/';                       /* stock: '\\' read as '/' */
    char *path = text;
    if (!strncasecmp(path, "file://", 7)) {                                      /* a file URL: percent-decoded */
        path += 7; char *o = path;
        for (char *i = path; *i; i++) {
            unsigned v; if (*i == '%' && sscanf(i + 1, "%2x", &v) == 1 && v) { *o++ = (char)v; i += 2; } else *o++ = *i;
        }
        *o = 0;
    } else if (strstr(path, "://")) return NULL;                                  /* a stream address, not a file */
    /* where the stock phone keeps the same files: its shared storage, and a card named by its volume serial */
    static const char *const phone[] = {"/storage/emulated/0/", "/sdcard/", "/mnt/sdcard/"};
    const char *root = NULL, *rest = NULL; char card[40];
    for (unsigned i = 0; i < 3 && !root; i++) if (!strncmp(path, phone[i], strlen(phone[i]))) { root = volume_root(library, "phone"); rest = path + strlen(phone[i]); }
    unsigned hi, lo; int used = 0;
    if (!root && sscanf(path, "/storage/%4x-%4x/%n", &hi, &lo, &used) == 2 && used == 19) {
        snprintf(card, sizeof card, "vfat:%04x%04x", hi, lo); root = volume_root(library, card);
        if (!root) { snprintf(card, sizeof card, "exfat:%04x%04x", hi, lo); root = volume_root(library, card); }
        rest = path + used;
    }
    char joined[8192];
    if (root) snprintf(joined, sizeof joined, "%s/%s", root, rest);
    else if (path[0] == '/') snprintf(joined, sizeof joined, "%s", path);
    else snprintf(joined, sizeof joined, "%s/%s", folder, path);
    normalise(joined);
    return strdup(joined);
}
bool music_playlist_parse(struct music_playlist *pl, const struct music_library *library, const char *file, const char *text, size_t length)
{
    memset(pl, 0, sizeof *pl);
    if (!file || file[0] != '/' || length > MUSIC_PLAYLIST_MAX || (length && (!text || memchr(text, 0, length)))) return false;
    if (!(pl->text = malloc(length + 1))) return false;
    if (length) memcpy(pl->text, text, length);
    pl->text[length] = 0; pl->length = length;
    unsigned lines = 1;
    for (size_t i = 0; i < length; i++) lines += text[i] == '\n';
    if (!(pl->entries = calloc(lines, sizeof *pl->entries))) { music_playlist_free(pl); return false; }
    char folder[4096]; const char *slash = strrchr(file, '/');
    snprintf(folder, sizeof folder, "%.*s", (int)(slash - file), file);
    size_t at = !strncmp(pl->text, "\xef\xbb\xbf", 3) ? 3 : 0;                  /* a UTF-8 byte order mark */
    while (at < length) {
        const char *line = pl->text + at, *newline = memchr(line, '\n', length - at);
        size_t end = newline ? (size_t)(newline - pl->text) + 1 : length, n = (newline ? (size_t)(newline - line) : length - at);
        if (n && line[n - 1] == '\r') n--;
        if (n && line[0] != '#') {
            char *path = resolve(library, folder, line, n);
            pl->entries[pl->count++] = (struct music_entry){path, at, end};
        }
        at = end;
    }
    return true;
}
void music_playlist_free(struct music_playlist *pl)
{
    for (unsigned i = 0; pl->entries && i < pl->count; i++) free(pl->entries[i].path);
    free(pl->entries); free(pl->text); memset(pl, 0, sizeof *pl);
}
unsigned *music_playlist_songs(const struct music_library *library, const struct music_playlist *pl, unsigned **entries, unsigned *count)
{
    *count = 0; *entries = NULL;
    unsigned *songs = malloc((pl->count ? pl->count : 1) * sizeof *songs), *which = malloc((pl->count ? pl->count : 1) * sizeof *which);
    if (!songs || !which) { free(songs); free(which); return NULL; }
    for (unsigned i = 0; i < pl->count; i++) {
        int found = pl->entries[i].path ? music_library_find(library, pl->entries[i].path) : -1;
        if (found >= 0) { songs[*count] = (unsigned)found; which[(*count)++] = i; }
    }
    *entries = which;
    return songs;
}
char *music_playlist_add(const struct music_playlist *pl, const char *file, const char *const *songs, unsigned count)
{
    const char *slash = strrchr(file, '/'); size_t folder = slash ? (size_t)(slash - file) : 0;
    bool crlf = pl->text && strstr(pl->text, "\r\n");
    size_t size = pl->length + 16;
    for (unsigned i = 0; i < count; i++) {
        if (!songs[i] || songs[i][0] != '/' || strpbrk(songs[i], "\n\r\\")) { errno = EINVAL; return NULL; }
        size += strlen(songs[i]) + 4;
    }
    if (size > MUSIC_PLAYLIST_MAX) { errno = EFBIG; return NULL; }
    char *text = malloc(size + 1), *o = text;
    if (!text) return NULL;
    bool blank = true;
    for (size_t i = 0; i < pl->length && blank; i++) blank = pl->text[i] == ' ' || pl->text[i] == '\t' || pl->text[i] == '\r' || pl->text[i] == '\n';
    if (blank) o += sprintf(o, "#EXTM3U%s", crlf ? "\r\n" : "\n");
    else {
        memcpy(o, pl->text, pl->length); o += pl->length;
        if (o[-1] != '\n') { if (crlf) *o++ = '\r'; *o++ = '\n'; }
    }
    for (unsigned i = 0; i < count; i++) {
        const char *song = songs[i];
        bool inside = folder && !strncmp(song, file, folder) && song[folder] == '/';
        const char *line = inside ? song + folder + 1 : song;
        if (inside && (line[0] == '#' || line[0] == ' ')) o += sprintf(o, "./");   /* never read back as a comment */
        o += sprintf(o, "%s%s", line, crlf ? "\r\n" : "\n");
    }
    *o = 0;
    return text;
}
char *music_playlist_remove(const struct music_playlist *pl, unsigned entry)
{
    if (entry >= pl->count) { errno = EINVAL; return NULL; }
    size_t start = pl->entries[entry].start, end = pl->entries[entry].end;
    if (start) {                                              /* its #EXTINF line goes with it */
        size_t previous = start - 1;
        while (previous && pl->text[previous - 1] != '\n') previous--;
        if (!strncmp(pl->text + previous, "#EXTINF", 7)) start = previous;
    }
    char *text = malloc(pl->length - (end - start) + 1);
    if (!text) return NULL;
    memcpy(text, pl->text, start); memcpy(text + start, pl->text + end, pl->length - end);
    text[pl->length - (end - start)] = 0;
    return text;
}

/* ------------------------------------------------------------------ player */
void *(*music_core_allocate)(size_t size) = malloc;
static void changed(struct music_player *p) { if (p->fx.changed) p->fx.changed(p->fx.context); }
static long long now(struct music_player *p) { return p->fx.now(p->fx.context); }
static void retry_cancel(struct music_player *p)
{
    if (p->retry_armed) { p->retry_armed = false; p->fx.retry_timer(p->fx.context, 0); }
}
static void retry_arm(struct music_player *p, unsigned ms) { p->retry_armed = true; p->fx.retry_timer(p->fx.context, ms); }
/* A station (internet radio) is an address in the queue where a song is a path. It has no place to go back to: a pause
 * lets it go and playing again joins it as it is then, there is no seeking, and a lost connection is made again. */
bool music_path_live(const char *path) { return path && path[0] && path[0] != '/'; }
bool music_live(const struct music_player *p) { return music_path_live(music_current(p)); }
static void stream_drop(struct music_player *p)
{
    p->control = MUSIC_CONTROL_NONE;                  /* an answer still on its way is for a stream that is gone */
    if (p->stream_alive) { p->stream_alive = false; p->fx.stop(p->fx.context); }
    p->fx.release_timer(p->fx.context, false);
}
static unsigned next_random(struct music_player *p) { p->seed = p->seed * 1103515245u + 12345u; return p->seed >> 8; }
/* Shuffle: a permutation of the whole queue, walked in order, so each song plays once per round. A new round is
 * a new permutation whose first song is not the one that just played. */
static void shuffle(struct music_player *p, bool current_first)
{
    free(p->order); p->order = NULL; p->order_at = 0;
    if (p->mode != MUSIC_SHUFFLE || !p->count) return;
    p->order = music_core_allocate(p->count * sizeof *p->order);
    if (!p->order) return;                               /* without memory, shuffle plays in order */
    for (unsigned i = 0; i < p->count; i++) p->order[i] = i;
    for (unsigned i = p->count - 1; i > 0; i--) { unsigned j = next_random(p) % (i + 1), t = p->order[i]; p->order[i] = p->order[j]; p->order[j] = t; }
    for (unsigned i = 0; i < p->count; i++) if (p->order[i] == p->current) {
        unsigned other = current_first ? 0 : i ? i : p->count > 1 ? 1 + next_random(p) % (p->count - 1) : 0;
        p->order[i] = p->order[other]; p->order[other] = p->current;
        break;
    }
}
static void shuffle_from_current(struct music_player *p) { shuffle(p, true); }
static unsigned step(struct music_player *p, int direction);
static void start(struct music_player *p, unsigned offset)
{
    stream_drop(p); retry_cancel(p);
    if (music_live(p)) offset = 0;
    /* A file replaced, removed or on another card since the library read it is never played: the next one is,
     * and a queue with none left stops. */
    for (unsigned tried = 0; p->fx.playable && !p->fx.playable(p->fx.context, p->queue[p->current]); tried++) {
        if (!tried) p->fx.notice(p->fx.context, "File unavailable");
        if (tried + 1 >= p->count) { p->state = MUSIC_STOPPED; p->base_ms = 0; changed(p); return; }
        p->current = step(p, 1); offset = 0;
    }
    p->duration_ms = p->fx.duration ? p->fx.duration(p->fx.context, p->queue[p->current]) : 0;
    p->state = MUSIC_STARTING; p->base_ms = offset; p->stream_alive = true; p->count_play = true;
    p->fx.start(p->fx.context, p->queue[p->current], offset);
    changed(p);
}
static void free_queue(struct music_player *p)
{
    for (unsigned i = 0; i < p->count; i++) free(p->queue[i]);
    free(p->queue); free(p->order); p->queue = NULL; p->order = NULL; p->count = p->current = p->order_at = 0;
}
void music_player_init(struct music_player *p, const struct music_effects *fx, unsigned seed)
{
    memset(p, 0, sizeof *p); p->fx = *fx; p->seed = seed ? seed : 1; p->mode = MUSIC_REPEAT_ALL;
}
void music_player_free(struct music_player *p) { stream_drop(p); retry_cancel(p); free_queue(p); p->state = MUSIC_STOPPED; }
static bool take_queue(struct music_player *p, const char *const *paths, unsigned count, unsigned current)
{
    if (!count || current >= count || count > MUSIC_QUEUE_MAX) return false;
    char **queue = music_core_allocate(count * sizeof *queue);
    if (!queue) return false;
    memset(queue, 0, count * sizeof *queue);
    for (unsigned i = 0; i < count; i++)
        if (!(queue[i] = strdup(paths[i]))) { while (i--) free(queue[i]); free(queue); return false; }
    stream_drop(p); retry_cancel(p); free_queue(p);
    p->queue = queue; p->count = count; p->current = current; p->failures = 0;
    p->resume_after_call = false; p->interrupted_at = 0; p->retries = 0;
    shuffle_from_current(p);
    return true;
}
bool music_play(struct music_player *p, const char *const *paths, unsigned count, unsigned first)
{
    if (!take_queue(p, paths, count, first)) return false;
    start(p, 0); return true;
}
bool music_restore(struct music_player *p, const char *const *paths, unsigned count, unsigned current, unsigned position_ms)
{
    if (!take_queue(p, paths, count, current)) return false;
    p->state = MUSIC_PAUSED; p->base_ms = position_ms;
    p->duration_ms = p->fx.duration ? p->fx.duration(p->fx.context, p->queue[current]) : 0;
    changed(p); return true;
}
const char *music_current(const struct music_player *p) { return p->count ? p->queue[p->current] : NULL; }
unsigned music_position(const struct music_player *p)
{
    long long at = p->base_ms;
    if (p->state == MUSIC_PLAYING) at += p->fx.now(p->fx.context) - p->clock_from;
    if (at < 0) at = 0;
    if (p->duration_ms && at > p->duration_ms) at = p->duration_ms;
    return (unsigned)at;
}
bool music_active(const struct music_player *p) { return p->state == MUSIC_PLAYING || p->state == MUSIC_STARTING; }

static void hold(struct music_player *p)                  /* stop the clock where it is; the stream stays */
{
    p->base_ms = music_position(p); p->state = MUSIC_PAUSED;
}
void music_pause(struct music_player *p)
{
    if (p->control) return;                           /* an answer is awaited: the key is taken, nothing queued */
    retry_cancel(p); p->retries = 0; p->resume_after_call = false;
    if (p->state == MUSIC_PLAYING && !music_live(p)) {
        p->control = MUSIC_CONTROL_PAUSE; p->fx.pause(p->fx.context);   /* paused when the service says so */
        return;
    } else if (music_active(p)) {                          /* nothing was heard yet: start again from here; or a station */
        stream_drop(p); p->state = MUSIC_PAUSED;
    } else return;
    changed(p);
}
static void resume(struct music_player *p)
{
    if (!p->count) return;
    if (p->stream_alive && p->state == MUSIC_PAUSED) {
        p->control = MUSIC_CONTROL_RESUME; p->fx.resume(p->fx.context);  /* playing when the service says so */
    } else start(p, p->base_ms);
}
void music_toggle(struct music_player *p)
{
    if (p->control) return;
    if (music_active(p)) { music_pause(p); return; }
    retry_cancel(p); p->retries = 0; p->resume_after_call = false;
    if (p->count) resume(p);
}
static unsigned step(struct music_player *p, int direction)
{
    if (p->mode == MUSIC_SHUFFLE && p->order && !music_live(p)) {   /* stations are changed in the list's order */
        if (direction > 0 && p->order_at + 1 >= p->count) {   /* every song played once: a new round */
            shuffle(p, false);
            if (!p->order) return (p->current + 1) % p->count;   /* no memory for a new round: in order */
            return p->order[0];
        }
        p->order_at = direction > 0 ? p->order_at + 1 : p->order_at ? p->order_at - 1 : p->count - 1;
        return p->order[p->order_at % p->count];
    }
    return direction > 0 ? (p->current + 1) % p->count : p->current ? p->current - 1 : p->count - 1;
}
void music_next(struct music_player *p)
{
    if (!p->count) return;
    p->resume_after_call = false; p->retries = 0;
    p->current = step(p, 1); start(p, 0);
}
void music_previous(struct music_player *p)
{
    if (!p->count) return;
    p->resume_after_call = false; p->retries = 0;
    if (!music_live(p) && music_position(p) >= 5000) { music_seek(p, 0); return; }     /* stock: restart the song after 5 s */
    p->current = step(p, -1); start(p, 0);
}
void music_seek(struct music_player *p, unsigned position)
{
    if (!p->count || music_live(p)) return;
    if (p->duration_ms && position >= p->duration_ms) { music_next(p); return; }   /* stock scanForward: next */
    if (music_active(p)) { start(p, position); p->count_play = false; return; }   /* a seek is not a new play */
    stream_drop(p); p->base_ms = position; if (p->state == MUSIC_STOPPED) p->state = MUSIC_PAUSED;
    changed(p);                                                      /* paused stays paused, at the new place */
}
void music_stop(struct music_player *p)
{
    stream_drop(p); retry_cancel(p); free_queue(p);
    p->resume_after_call = false; p->failures = 0; p->retries = 0; p->interrupted_at = 0;
    p->state = MUSIC_STOPPED; p->base_ms = p->duration_ms = 0; changed(p);
}
bool music_paused(const struct music_player *p)
{
    return p->count && p->state == MUSIC_PAUSED && !p->resume_after_call && !p->in_call && !p->in_transient && !p->retry_armed;
}
void music_set_mode(struct music_player *p, enum music_mode mode)
{
    if (p->mode == mode) return;
    p->mode = mode; shuffle_from_current(p); changed(p);
}
unsigned music_scan_target(unsigned from, unsigned held, bool forward, unsigned duration)
{
    unsigned long long delta = held < 5000 ? held * 10ULL : 50000ULL + (held - 5000ULL) * 40ULL;
    if (!forward) return delta >= from ? 0 : from - (unsigned)delta;
    unsigned long long to = from + delta;
    return duration && to > duration ? duration : to > 0xffffffffULL ? 0xffffffffu : (unsigned)to;
}

void music_stream_playing(struct music_player *p, long long started)
{
    if (p->state != MUSIC_STARTING) return;
    p->state = MUSIC_PLAYING; p->clock_from = started; p->failures = 0;
    if (!music_live(p)) p->retries = 0;                /* a station: once it has played a while (live_lost) */
    if (p->count_play && p->fx.played) p->fx.played(p->fx.context, p->queue[p->current]);
    p->count_play = false;
    changed(p);
}
void music_control_done(struct music_player *p, enum music_ack ack)
{
    int control = p->control;
    if (!control) return;                             /* not ours any more: the stream was stopped or replaced */
    p->control = MUSIC_CONTROL_NONE;
    if (ack == MUSIC_ACK_FAILED) { p->fx.notice(p->fx.context, "Audio unavailable"); changed(p); return; }
    if (control == MUSIC_CONTROL_PAUSE) {
        hold(p);
        if (ack == MUSIC_ACK_STALE) { p->stream_alive = false; p->fx.release_timer(p->fx.context, false); }
        else p->fx.release_timer(p->fx.context, true);
        changed(p); return;
    }
    if (ack == MUSIC_ACK_STALE) { p->stream_alive = false; start(p, p->base_ms); return; }   /* gone: from where it was */
    p->fx.release_timer(p->fx.context, false);
    p->state = MUSIC_PLAYING; p->clock_from = now(p);
    if (p->fx.played) p->fx.played(p->fx.context, p->queue[p->current]);   /* stock play(): a resume is a play */
    changed(p);
}
/* A station's stream ended by itself: the connection was lost, or never made. It is made again, "Connecting" meanwhile,
 * after 1, 2, 4, 8, 15 and 15 s; then it is given up, paused. One that never played in this row of attempts is not a
 * lost one: said at once (a wrong address, no connection). Never another station instead: this one was chosen. */
#define LIVE_RETRIES 6
#define LIVE_STEADY_MS 30000
static void live_lost(struct music_player *p)
{
    static const unsigned wait[LIVE_RETRIES] = {1000, 2000, 4000, 8000, 15000, 15000};
    bool played = p->state == MUSIC_PLAYING;
    if (played && now(p) - p->clock_from >= LIVE_STEADY_MS) p->retries = 0;
    if ((played || p->retries) && p->retries < LIVE_RETRIES) {
        p->state = MUSIC_STARTING; p->base_ms = 0;
        retry_arm(p, wait[p->retries++]);
    } else {
        p->retries = 0; p->state = MUSIC_PAUSED; p->base_ms = 0;
        p->fx.notice(p->fx.context, "Station unavailable");
    }
    changed(p);
}
void music_stream_ended(struct music_player *p, enum music_end how)
{
    if (!p->stream_alive) return;                      /* the end of a stream already given up */
    p->stream_alive = false; p->control = MUSIC_CONTROL_NONE; p->fx.release_timer(p->fx.context, false);
    if (music_live(p) && (how == MUSIC_END_FINISHED || how == MUSIC_END_DECODER_FAILED || how == MUSIC_END_UNDECODABLE)) {
        live_lost(p); return;
    }
    switch (how) {
    case MUSIC_END_FINISHED:
        if (p->mode != MUSIC_REPEAT_ONE) p->current = step(p, 1);
        start(p, 0); return;
    case MUSIC_END_DECODER_FAILED:                     /* part of it played: say so, go on (not a broken queue) */
        p->fx.notice(p->fx.context, "Playback unavailable"); p->failures = 0;
        p->current = step(p, 1); start(p, 0); return;
    case MUSIC_END_ALERT:                              /* an alert has the loudspeaker: wait, quietly, never retry */
        if (music_active(p)) hold(p);
        p->interrupted_at = now(p);
        if (p->in_call || p->in_transient) p->resume_after_call = true;
        changed(p); return;
    case MUSIC_END_UNDECODABLE:
        p->fx.notice(p->fx.context, "Playback unavailable");
        if (++p->failures >= p->count) { p->failures = 0; p->state = MUSIC_STOPPED; p->base_ms = 0; changed(p); return; }
        p->current = step(p, 1); start(p, 0); return;   /* even in Repeat one: never the same broken file again */
    case MUSIC_END_INTERRUPTED:
        if (music_active(p)) hold(p);
        p->interrupted_at = now(p);
        if (p->in_call || p->in_transient) p->resume_after_call = true;
        changed(p); return;
    case MUSIC_END_REFUSED:
        if (music_active(p)) hold(p);
        p->interrupted_at = now(p);                     /* a ring refused us before the interface heard of the call */
        if (p->in_call || p->in_transient) p->resume_after_call = true;
        else if (p->retries < 5) { p->retries++; retry_arm(p, 1000); }   /* speech not yet closed after a call */
        else { p->retries = 0; p->fx.notice(p->fx.context, "Playback unavailable"); }
        changed(p); return;
    default:
        if (music_active(p)) hold(p);
        p->fx.notice(p->fx.context, "Playback unavailable"); changed(p); return;
    }
}
/* A call, an alarm or an alert: music that was playing pauses and resumes once all of them are over. */
static void interruption(struct music_player *p, bool active)
{
    if (active) {
        retry_cancel(p); p->retries = 0;
        if (music_active(p)) { hold(p); stream_drop(p); p->resume_after_call = true; changed(p); }
        else if (p->state == MUSIC_PAUSED && p->interrupted_at && now(p) - p->interrupted_at <= 5000) p->resume_after_call = true;
        return;
    }
    if (p->resume_after_call && !p->in_call && !p->in_transient) { p->resume_after_call = false; p->retries = 0; retry_arm(p, 800); }
}
void music_call(struct music_player *p, bool active) { p->in_call = active; interruption(p, active); }
void music_transient(struct music_player *p, bool active) { p->in_transient = active; interruption(p, active); }
void music_retry(struct music_player *p)
{
    if (!p->retry_armed) return;
    p->retry_armed = false;
    bool waiting = p->state == MUSIC_PAUSED || (p->state == MUSIC_STARTING && !p->stream_alive);   /* or a lost station */
    if (waiting && p->count && !p->in_call && !p->in_transient) start(p, p->base_ms);
}
void music_headset(struct music_player *p, bool plugged)
{
    if (!plugged && (music_active(p) || p->retry_armed || p->resume_after_call)) music_pause(p);
}
void music_release(struct music_player *p)
{
    if (p->state == MUSIC_PAUSED && p->stream_alive) { p->stream_alive = false; p->fx.stop(p->fx.context); }
}
/* Songs gone from storage leave the queue. If the current one is among them its stream ends at once (the helper
 * and the daemon's stream are released) and the queue goes on with the song that followed it, in the state it was
 * in: playing plays, paused stays paused at its start. With nothing left the queue is empty: Now playing closes and
 * no Music row or card is shown (stock MediaPlaybackService.removeTracksInternal). */
static void queue_drop(struct music_player *p, bool (*gone)(const char *path, const void *data), const void *data)
{
    if (!p->count) return;
    bool current_gone = gone(p->queue[p->current], data), was_active = music_active(p);
    unsigned kept = 0, current = 0; bool placed = false;
    for (unsigned i = 0; i < p->count; i++) {
        if (gone(p->queue[i], data)) { free(p->queue[i]); continue; }
        if (!placed && i >= p->current) { current = kept; placed = true; }   /* the current song, or the next one */
        p->queue[kept++] = p->queue[i];
    }
    p->count = kept; p->current = placed ? current : 0;                     /* past the end: wraps to the first */
    if (current_gone) {
        stream_drop(p); retry_cancel(p);
        p->resume_after_call = false; p->failures = 0; p->base_ms = 0; p->interrupted_at = 0;
        if (!kept) { free_queue(p); p->state = MUSIC_STOPPED; p->duration_ms = 0; changed(p); return; }
        if (p->mode == MUSIC_SHUFFLE) shuffle_from_current(p);
        if (was_active) { start(p, 0); return; }
        if (p->state != MUSIC_STOPPED) p->state = MUSIC_PAUSED;
        p->duration_ms = p->fx.duration ? p->fx.duration(p->fx.context, p->queue[p->current]) : 0;
        changed(p); return;
    }
    if (p->mode == MUSIC_SHUFFLE) shuffle_from_current(p);
    p->duration_ms = p->fx.duration ? p->fx.duration(p->fx.context, p->queue[p->current]) : p->duration_ms;
    changed(p);
}
static bool not_in_library(const char *path, const void *library) { return !music_path_live(path) && music_library_find(library, path) < 0; }
static bool same_path(const char *path, const void *removed) { return !strcmp(path, removed); }
void music_library_changed(struct music_player *p, const struct music_library *library) { queue_drop(p, not_in_library, library); }
static bool a_station(const char *path, const void *unused) { (void)unused; return music_path_live(path); }
void music_stations_removed(struct music_player *p) { queue_drop(p, a_station, NULL); }
void music_song_removed(struct music_player *p, const char *path) { if (path) queue_drop(p, same_path, path); }
