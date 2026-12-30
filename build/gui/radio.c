/* Radio: internet stations. My stations (one file, kept here), the directory (flip-stations: Popular stations, Find
 * stations) and a typed address. Playing is Music's: a list of stations is its queue, so Now playing, the headset, calls,
 * alarms and the outer card are the same (music.c). docs/ui/radio.md. */
#define _GNU_SOURCE
#include "flipui.h"
#include "saved_list.h"
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* What a phone starts with, until its owner's first change: free to listen to, no account, all MP3. */
static const char FIRST_STATIONS[] =
    "http://icecast.radiofrance.fr/fip-midfi.mp3\tFIP\tFrance, 128 kbps\n"
    "https://ice2.somafm.com/groovesalad-128-mp3\tSomaFM Groove Salad\tUnited States, 128 kbps\n"
    "https://stream.radioparadise.com/mp3-128\tRadio Paradise\tUnited States, 128 kbps\n";

static struct saved_list saved = {.first = FIRST_STATIONS, .full = "Station list full"};
static struct stations queue;             /* the list that plays: its names, also when its page is gone */
static page_t *home;
static struct station_page {              /* the one list of stations that is open */
    page_t *page; bool mine; char find[STATION_NAME_MAX + 1];
    struct stations found; enum { FOUND_LOADING, FOUND_READY, FOUND_FAILED } state;
} open_list;
static void list_render(void);

static const char *saved_path(char *out, size_t size) { return music_data_path(out, size, "stations", "FLIP_STATIONS", "/var/lib/flip/music/stations"); }
static void saved_read(void) { char path[600]; saved_list_read(&saved, saved_path(path, sizeof path)); }
static bool saved_change(const char *url, const char *name, const char *info)
{
    char path[600]; bool ok = saved_list_change(&saved, saved_path(path, sizeof path), url, name, info);
    if (ok) music_station_renamed();
    return ok;
}

static const struct station *known(const char *url)
{
    saved_read();
    int at = stations_find(&saved.list, url); if (at >= 0) return &saved.list.items[at];
    at = stations_find(&queue, url); return at >= 0 ? &queue.items[at] : NULL;
}
const char *radio_name(const char *url) { const struct station *s = known(url); return s ? s->name : station_short(url); }
void radio_heard(const char *url, const char *name)
{
    if (!url || !name[0] || strcmp(radio_name(url), station_short(url))) return;     /* it has a name */
    stations_put(&queue, url, name, NULL);
    if (stations_find(&saved.list, url) >= 0) saved_change(url, name, NULL); else music_station_renamed();
}
static void play(const struct stations *list, unsigned first)
{
    struct stations copy = {NULL, 0}; const char *urls[STATIONS_MAX];
    for (unsigned i = 0; i < list->count; i++)
        if (!stations_put(&copy, list->items[i].url, list->items[i].name, list->items[i].info)) { stations_free(&copy); shell_toast("Memory unavailable"); return; }
    for (unsigned i = 0; i < copy.count; i++) urls[i] = copy.items[i].url;
    stations_free(&queue); queue = copy;
    music_play_stations(urls, queue.count, first);
}

void radio_play_address(const char *address)
{
    char url[STATION_ADDRESS_MAX + 1]; struct stations one = {NULL, 0};
    if (!station_address(url, sizeof url, address)) { shell_toast("Invalid address"); return; }
    if (!stations_put(&one, url, radio_name(url), NULL)) { shell_toast("Memory unavailable"); return; }
    play(&one, 0); stations_free(&one);
}

/* ------------------------------------------------------------------ a station's Options */
struct station_pick { char url[STATION_ADDRESS_MAX + 1], name[STATION_NAME_MAX + 1], info[STATION_NAME_MAX + 1]; };
static void option_save(void *user) { struct station_pick *k = user; if (saved_change(k->url, k->name, k->info)) shell_toast("Saved"); }
static void option_share(void *user)
{
    struct station_pick *k = user; char text[sizeof *k];
    snprintf(text, sizeof text, "%s\n%s", k->name, k->url); apps_share_text(text);
}
static void renamed(void *user, const char *name) { if (saved_change(user, name, NULL)) page_pop(); }
static void option_rename(void *user) { struct station_pick *k = user; saved_list_rename(k->url, k->name, renamed); }
static void option_remove(void *user) { struct station_pick *k = user; if (saved_change(k->url, NULL, NULL)) shell_toast("Removed"); }
/* `stop`: these are the Options of what plays, which begin with Stop. */
static void options_for(const struct station *s, void (*stop)(void *user))
{
    static struct page_option mine[] = {{LV_SYMBOL_STOP, "Stop", NULL}, {LV_SYMBOL_UPLOAD, "Share", option_share}, {LV_SYMBOL_EDIT, "Rename", option_rename},
                                              {LV_SYMBOL_MINUS, "Remove", option_remove}};
    static struct page_option other[] = {{LV_SYMBOL_STOP, "Stop", NULL}, {LV_SYMBOL_PLUS, "Save", option_save}, {LV_SYMBOL_UPLOAD, "Share", option_share}};
    struct station_pick *k = calloc(1, sizeof *k); if (!k) return;
    snprintf(k->url, sizeof k->url, "%s", s->url); snprintf(k->name, sizeof k->name, "%s", s->name); snprintf(k->info, sizeof k->info, "%s", s->info);
    bool is_saved = stations_find(&saved.list, k->url) >= 0;
    struct page_option *items = is_saved ? mine : other;
    items[0].run = stop;
    page_options_owned(items + !stop, (is_saved ? 3 : 2) + !!stop, k, free);
}
void radio_options(const char *url, void (*stop)(void *user))
{
    const struct station *s = known(url); char address[STATION_ADDRESS_MAX + 1], name[STATION_NAME_MAX + 1];
    if (s) { options_for(s, stop); return; }
    snprintf(address, sizeof address, "%s", url); snprintf(name, sizeof name, "%s", station_short(url));
    options_for(&(struct station){address, name, ""}, stop);
}

/* ------------------------------------------------------------------ a list of stations */
static const struct stations *shown(void) { return open_list.mine ? &saved.list : &open_list.found; }
static void station_clicked(lv_event_t *event)
{
    unsigned at = (unsigned)(uintptr_t)lv_event_get_user_data(event);
    if (at < shown()->count) play(shown(), at);
}
static void station_options(void *user) { unsigned at = (unsigned)(uintptr_t)user; if (at < shown()->count) options_for(&shown()->items[at], NULL); }
static const struct page_row_keys station_keys = {station_options, NULL};
static void found_done(int status, const char *output, void *user)
{
    (void)user;
    if (!open_list.page) return;                       /* the page closed: its search with it */
    stations_free(&open_list.found);
    if (!status && output) stations_parse(&open_list.found, output, strlen(output));
    open_list.state = status ? FOUND_FAILED : FOUND_READY;
    list_render();
}
static void find(void)
{
    open_list.state = FOUND_LOADING; list_render();
    const char *popular[] = {"flip-stations", "popular", NULL}, *named[] = {"flip-stations", "search", open_list.find, NULL};
    job_run_argv(open_list.find[0] ? named : popular, found_done, &open_list, false);
}
static void list_render(void)
{
    page_t *p = open_list.page; if (!p) return;
    struct page_place place = page_place_note(p);
    lv_obj_t *list = p->list; lv_obj_clean(list); p->search_empty = NULL;
    const struct stations *stations = shown(); const char *playing = music_station();
    for (unsigned i = 0; i < stations->count; i++) {
        lv_obj_t *text, *summary; const struct station *s = &stations->items[i];
        lv_obj_t *row = page_setting_row(p, list, playing && !strcmp(playing, s->url) ? LV_SYMBOL_PLAY : LV_SYMBOL_AUDIO, s->name, false, &text, &summary, NULL);
        lv_label_set_text(summary, s->info[0] ? s->info : strcmp(s->name, station_short(s->url)) ? station_short(s->url) : "");
        page_row_keys(row, &station_keys, (void *)(uintptr_t)i);
        page_add_focusable(p, row); lv_obj_add_event_cb(row, station_clicked, LV_EVENT_CLICKED, (void *)(uintptr_t)i);
    }
    bool failed = open_list.mine ? saved.state == SAVED_UNREADABLE : open_list.state == FOUND_FAILED;
    if (!stations->count) page_empty(list, failed ? "Stations unavailable" : !open_list.mine && open_list.state == FOUND_LOADING ? "Loading" : "No stations");
    page_set_softkeys(p, "", stations->count ? "Play" : failed ? "Retry" : "", "Back");
    page_search_refresh(p);
    page_place_restore(p, place, NULL);
}
static bool list_key(page_t *p, int code)
{
    (void)p;
    if (code != K_OK || shown()->count) return false;
    if (open_list.mine) { saved_read(); list_render(); } else if (open_list.state == FOUND_FAILED) find();
    return true;
}
static void list_shown(page_t *p) { (void)p; list_render(); }
static void list_closed(page_t *p)
{
    (void)p; open_list.page = NULL;
    job_cancel_user(&open_list); stations_free(&open_list.found);
}
static void list_open(const char *title, bool mine, const char *text)
{
    page_t *p = page_push(title); if (!p) return;
    open_list = (struct station_page){.page = p, .mine = mine};
    snprintf(open_list.find, sizeof open_list.find, "%s", text);
    p->on_destroy = list_closed; p->on_show = list_shown; p->on_key = list_key; p->searchable = true;
    page_list(p);
    if (mine) { saved_read(); list_render(); } else find();
}

/* ------------------------------------------------------------------ Radio (first screen) */
static void open_mine(lv_event_t *event) { (void)event; list_open("My stations", true, ""); }
static void open_popular(lv_event_t *event) { (void)event; list_open("Popular stations", false, ""); }
static void find_typed(void *user, const char *text)
{
    (void)user; char wanted[STATION_NAME_MAX + 1]; snprintf(wanted, sizeof wanted, "%s", text);
    page_pop(); list_open(wanted, false, wanted);
}
static void open_find(lv_event_t *event)
{
    (void)event; page_text_entry(&(struct page_entry){.title = "Find stations", .placeholder = "Name", .verb = "Search"}, find_typed, NULL, NULL);
}
/* An address: saved, and played at once, which also gives it the name the station has for itself. */
static void address_typed(void *user, const char *text)
{
    (void)user; char url[STATION_ADDRESS_MAX + 1];
    if (!station_address(url, sizeof url, text)) { shell_toast("Invalid address"); return; }
    saved_read();
    if (stations_find(&saved.list, url) < 0 && !saved_change(url, station_short(url), "")) return;
    page_pop(); play(&saved.list, (unsigned)stations_find(&saved.list, url));
}
static void open_add(lv_event_t *event)
{
    (void)event; page_address_entry("Add station", "Address", "Save", "", STATION_ADDRESS_MAX, address_typed);
}
static void home_render(void)
{
    if (!home) return;
    struct page_place place = page_place_note(home);
    lv_obj_t *list = home->list; lv_obj_clean(list);
    music_now_row(home);
    list_item(home, list, LV_SYMBOL_LIST, "My stations", open_mine, NULL);
    list_item(home, list, LV_SYMBOL_AUDIO, "Popular stations", open_popular, NULL);
    list_item(home, list, LV_SYMBOL_KEYBOARD, "Find stations", open_find, NULL);
    list_item(home, list, LV_SYMBOL_PLUS, "Add station", open_add, NULL);
    page_set_softkeys(home, "", "Open", "Back");
    page_place_restore(home, place, NULL);
}
/* Only the page in front is drawn again; one underneath is when it is shown. */
void radio_changed(void) { if (home && home == page_top()) home_render(); if (open_list.page && open_list.page == page_top()) list_render(); }
static void home_shown(page_t *p) { (void)p; home_render(); }
static void home_closed(page_t *p) { (void)p; home = NULL; }
void radio_open(void)
{
    if (page_home_open(&home, "Radio", home_closed)) { home->on_show = home_shown; home_render(); }
}
