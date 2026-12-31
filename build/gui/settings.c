/* Keypad settings: live summaries, bounded async radio toggles, no local spinner. */
#include "flipui.h"
#include "../../tools/platform/calling/flip_calling.h"
#include "../../tools/platform/atomic-file/flip_write_file.h"
#include <dirent.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/utsname.h>
#include <time.h>
#include <unistd.h>

/* The pages this file draws, then what a row can do: a page of another file, or a switch. */
enum { ROOT, NETWORK, DEVICES, CALLS, SOUND, NOTIFY, SECURITY, SYSTEM, ABOUT, MOBILE, SHARING, SYSTEM_SOUNDS, ALERTS,
       BATTERY, STORAGE, DATETIME, SIM_LOCK, HARDWARE_INFO, SOFTWARE_INFO, STATUS_INFO, ELABEL, MESSAGING, HD_CALLING,
       WIFI=100, BT, BT_VISIBLE, BT_TETHERING, BT_SAVED, NETWORKS,
       PAIR, CALL_VIB, MESSAGE_VIB, CALL_SOUND, MESSAGE_SOUND, MY_SOUNDS, PREDICTIVE, POWER,
       ALERT_HISTORY, ALERT_SWITCH, DISPLAY, ANSWER, SPEED_DIAL, BLOCKED, FORWARDING, WAITING, AUTO_TIME, SET_DATE, SET_TIME, AUTO_ZONE, ZONE, TIME_FORMAT, AIRPLANE, HOTSPOT, USB_FILES, USB_NETWORK, USB_TETHERING,
       SIM_LOCK_SWITCH, SIM_PIN_CHANGE, MOBILE_DATA, ROAMING, HD_CALLING_ON, HD_CALLING_AUTOMATIC, SCREEN_LOCK_ROW, VOLUME, LEGAL_INFO, MINIMAL };
/* One line of the map below: the page it is on, what it says and does. */
struct entry { int section; const char *icon, *title; int action; const char *setting, *fact; bool (*offered)(void); };
/* A row on the screen; found: a result of the search, which says its page and opens it */
struct setting_row { int action; const char *setting, *fact_key; const struct entry *entry; bool found;
                     lv_obj_t *button, *text, *summary, *toggle; };
struct settings_page { struct settings_page *next; page_t *page; unsigned count, room; bool needs_facts;
                       struct setting_row rows[]; };
static struct settings_page *pages;
static struct { char key[32], value[128]; } facts[40];
static unsigned fact_count;
static bool collecting, radio_pending, airplane_pending, facts_loaded;
static struct job_once alert_job;           /* flip-alert apply, one at a time */
static long long next_collect;
static void open_section(int section);
static void found_open(const struct entry *e);
static void refresh(void);
static int setting_default(const char *name)
{
    if (!strcmp(name,"calling_automatic")) return flip_calling_load(settings_directory()).automatic;
    return strcmp(name,"alert_state_test") && strcmp(name,"alert_test") && strcmp(name,"data_roaming") &&
           strcmp(name,"minimal_mode") && strcmp(name,"key_sounds");
}
static void alert_apply(void);
static void alert_applied(int status,const char *output,void *user)
{
    (void)output;(void)user;bool again=job_once_done(&alert_job);
    if (status) shell_toast_outcome("Alert channels unavailable");
    if (again) alert_apply();
}
static void alert_apply(void)
{
    if (!job_once_start(&alert_job)) return;
    const char *args[]={"flip-alert","apply",NULL};
    job_run_argv(args,alert_applied,NULL,true);
}

const char *settings_directory(void)
{
    const char *fixture=getenv("FLIPUI_MOCK")?getenv("FLIP_SETTINGS_DIR"):NULL;
    return fixture?fixture:"/etc/flip";
}

/* At start: the staging file of a setting's write a power cut interrupted, removed (flip_write_sweep). */
void settings_sweep(void)
{
    if (getenv("FLIPUI_MOCK") && !getenv("FLIP_SETTINGS_DIR")) return;     /* a host run: never the host's /etc/flip */
    (void)flip_write_sweep(settings_directory());
}

int settings_read_int(const char *name, int fallback)
{
    char path[512];
    int n=snprintf(path,sizeof path,"%s/%s",settings_directory(),name);
    if(n<0 || (size_t)n>=sizeof path)return fallback;
    return flip_read_setting_int(path, fallback);
}
bool settings_path(const char *name, char *out, size_t size)
{
    int n=snprintf(out,size,"%s/%s",settings_directory(),name);
    return n>=0 && (size_t)n<size;
}
/* Settings the radio side reads as stock's radio user (flip-mobiled, docs/platform/privileges.md), as stock's
 * Settings.Global is readable by the phone process: 0640, group radio. Every other setting stays 0600. */
static bool radio_reads(const char *name)
{
    static const char *const names[]={"mobile_data","data_roaming","flight_mode"};
    for(size_t i=0;i<sizeof names/sizeof *names;i++)if(!strcmp(name,names[i]))return true;
    return false;
}
bool settings_write_text(const char *name, const char *text)
{
    char path[512];
    if(!settings_path(name,path,sizeof path))return false;
    mkdir(settings_directory(), 0755);
    return plat_write_file_group(path,text,radio_reads(name) ? (gid_t)1001 : (gid_t)-1);
}
bool settings_write_int(const char *name, int value)
{
    char text[32];
    snprintf(text,sizeof text,"%d\n",value);
    return settings_write_text(name,text);
}

/* ---- Date & time (stock TctSettings DateTimeSettings, the keypad page): the switches gate flip-nitz; a manual
 * date, time or zone is set by flip-nitz as root (RTC written and read back before the system clock). ---- */
static bool clock_busy;
static void clock_done(int status, const char *output, void *user)
{
    (void)output; clock_busy = false;
    if (status) { shell_toast_outcome(user); return; }                    /* the picker stays: nothing changed */
    if (job_completion_in_front() == 1) page_pop();
    shell_toast_outcome("Saved");
}
static void clock_run(const char *option, const char *value, const char *failure)
{
    if (clock_busy) return;
    const char *args[] = {"flip-nitz", option, value, NULL};
    clock_busy = true;
    job_run_argv(args, clock_done, (void *)failure, true);                 /* a clock change always completes */
}
static void replay_done(int status, const char *output, void *user)
{
    (void)output;
    if (status) shell_toast_outcome(user);
}
/* A switch turned on: stock applies the latest network suggestion at once. */
static void clock_replay(int action)
{
    const char *args[] = {"flip-nitz", "--apply", "--replay", NULL};
    job_run_argv(args, replay_done, action == AUTO_TIME ? "Time not set" : "Time zone not set", true);
}
static const char month_names[] = "Jan\nFeb\nMar\nApr\nMay\nJun\nJul\nAug\nSep\nOct\nNov\nDec";   /* stock array/month */
enum { YEAR_FIRST = 2007, YEAR_LAST = 2037 };                                 /* stock DatePreferenceController */
static unsigned month_days(unsigned month, unsigned year)
{
    static const unsigned char days[12] = {31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31};
    return days[month % 12] + (month == 1 && ((year % 4 == 0 && year % 100 != 0) || year % 400 == 0));
}
static const char *number_options(unsigned first, unsigned last, bool pad)
{
    static char text[2][256]; static unsigned which;
    char *out = text[which++ % 2]; size_t used = 0; out[0] = 0;
    for (unsigned i = first; i <= last && used < sizeof text[0] - 8; i++)
        used += (size_t)snprintf(out + used, sizeof text[0] - used, pad ? "%s%02u" : "%s%u", i > first ? "\n" : "", i);
    return out;
}
static void date_changed(page_t *p)
{
    unsigned month = page_columns_selected(p, 0), year = YEAR_FIRST + page_columns_selected(p, 2);
    page_columns_options(p, 1, number_options(1, month_days(month, year), false));
}
static void date_chosen(page_t *p)
{
    time_t now = time(NULL); struct tm tm; char text[64];
    if (!localtime_r(&now, &tm)) return;
    snprintf(text, sizeof text, "%04u-%02u-%02u %02d:%02d:%02d", YEAR_FIRST + page_columns_selected(p, 2),
             page_columns_selected(p, 0) + 1, page_columns_selected(p, 1) + 1, tm.tm_hour, tm.tm_min, tm.tm_sec);
    clock_run("--set-time", text, "Date not set");
}
static void date_open(void)
{
    time_t now = time(NULL); struct tm tm;
    if (!localtime_r(&now, &tm)) return;
    page_t *p = page_push("Set date");
    if (!p) return;
    unsigned year = (unsigned)LV_CLAMP(YEAR_FIRST, tm.tm_year + 1900, YEAR_LAST);
    struct page_column columns[3] = {
        {month_names, false, (unsigned)tm.tm_mon},
        {number_options(1, month_days((unsigned)tm.tm_mon, year), false), true, (unsigned)tm.tm_mday - 1},
        {number_options(YEAR_FIRST, YEAR_LAST, false), true, year - YEAR_FIRST},
    };
    page_columns(p, columns, 3, NULL, date_chosen);
    page_columns_changed(p, date_changed);
    page_set_softkeys(p, "", "Save", "Back");
}
static void time_chosen(page_t *p)
{
    time_t now = time(NULL); struct tm tm; char text[64];
    if (!localtime_r(&now, &tm)) return;
    unsigned hour = page_columns_selected(p, 0), minute = page_columns_selected(p, 1);
    if (!shell_24_hour_time()) hour = (hour + 1) % 12 + (page_columns_selected(p, 2) ? 12 : 0);   /* 1..12 + AM/PM */
    snprintf(text, sizeof text, "%04d-%02d-%02d %02u:%02u:00", tm.tm_year + 1900, tm.tm_mon + 1, tm.tm_mday, hour, minute);
    clock_run("--set-time", text, "Time not set");
}
static void time_open(void)
{
    time_t now = time(NULL); struct tm tm;
    if (!localtime_r(&now, &tm)) return;
    page_t *p = page_push("Set time");
    if (!p) return;
    bool twelve = !shell_24_hour_time();
    struct page_column columns[3] = {
        {twelve ? number_options(1, 12, false) : number_options(0, 23, true), true,
         twelve ? (unsigned)((tm.tm_hour + 11) % 12) : (unsigned)tm.tm_hour},
        {number_options(0, 59, true), true, (unsigned)tm.tm_min},
        {"AM\nPM", false, tm.tm_hour >= 12},
    };
    page_columns(p, columns, twelve ? 3 : 2, ":", time_chosen);
    page_set_softkeys(p, "", "Save", "Back");
}
/* Stock settingslib res/xml/timezones.xml, in its order (the keypad picker's list). */
static const char *const zones[] = {
    "Pacific/Midway", "Pacific/Honolulu", "America/Anchorage", "America/Los_Angeles", "America/Tijuana",
    "America/Phoenix", "America/Chihuahua", "America/Denver", "America/Costa_Rica", "America/Chicago",
    "America/Mexico_City", "America/Regina", "America/Bogota", "America/New_York", "America/Caracas",
    "America/Barbados", "America/Halifax", "America/Manaus", "America/Santiago", "America/St_Johns",
    "America/Recife", "America/Sao_Paulo", "America/Argentina/Buenos_Aires", "America/Godthab", "America/Montevideo",
    "Atlantic/South_Georgia", "Atlantic/Azores", "Atlantic/Cape_Verde", "Etc/UTC", "Africa/Casablanca",
    "Europe/London", "Europe/Amsterdam", "Europe/Belgrade", "Europe/Brussels", "Europe/Madrid",
    "Europe/Sarajevo", "Africa/Windhoek", "Africa/Brazzaville", "Asia/Amman", "Europe/Athens",
    "Europe/Istanbul", "Asia/Beirut", "Africa/Cairo", "Europe/Helsinki", "Asia/Jerusalem",
    "Europe/Minsk", "Africa/Harare", "Asia/Baghdad", "Europe/Moscow", "Asia/Kuwait",
    "Africa/Nairobi", "Asia/Tehran", "Asia/Baku", "Asia/Tbilisi", "Asia/Yerevan",
    "Asia/Dubai", "Asia/Kabul", "Asia/Karachi", "Asia/Oral", "Asia/Yekaterinburg",
    "Asia/Kolkata", "Asia/Colombo", "Asia/Kathmandu", "Asia/Almaty", "Asia/Yangon",
    "Asia/Krasnoyarsk", "Asia/Bangkok", "Asia/Jakarta", "Asia/Shanghai", "Asia/Hong_Kong",
    "Asia/Irkutsk", "Asia/Kuala_Lumpur", "Australia/Perth", "Asia/Taipei", "Asia/Seoul",
    "Asia/Tokyo", "Asia/Yakutsk", "Australia/Adelaide", "Australia/Darwin", "Australia/Brisbane",
    "Australia/Hobart", "Australia/Sydney", "Asia/Vladivostok", "Pacific/Guam", "Asia/Magadan",
    "Pacific/Noumea", "Pacific/Majuro", "Pacific/Auckland", "Pacific/Fiji", "Pacific/Tongatapu"};
enum { ZONE_COUNT = sizeof zones / sizeof zones[0] };
/* The place a zone is named after, as stock's picker shows it (the exemplar city). */
static void zone_place(const char *zone, char *out, size_t size)
{
    static const char *const named[][2] = {{"America/St_Johns", "St. John's"}, {"America/Godthab", "Nuuk"},
                                            {"Etc/UTC", "UTC"}};
    for (unsigned i = 0; i < sizeof named / sizeof named[0]; i++)
        if (!strcmp(zone, named[i][0])) { snprintf(out, size, "%s", named[i][1]); return; }
    const char *slash = strrchr(zone, '/');
    snprintf(out, size, "%s", slash ? slash + 1 : zone);
    for (char *c = out; *c; c++) if (*c == '_') *c = ' ';
}
static void zone_offset_text(long offset, char *out, size_t size)
{
    long minutes = labs(offset) / 60;
    snprintf(out, size, "GMT%c%02ld:%02ld", offset < 0 ? '-' : '+', minutes / 60, minutes % 60);
}
static void zone_chosen(lv_event_t *event)
{
    unsigned index = (unsigned)(uintptr_t)lv_event_get_user_data(event);
    if (index < ZONE_COUNT) clock_run("--set-zone", zones[index], "Time zone not set");
}
struct zone_order { long offset; unsigned index; };
static int zone_compare(const void *a, const void *b)
{
    const struct zone_order *x = a, *y = b;
    return x->offset != y->offset ? (x->offset < y->offset ? -1 : 1) : (int)x->index - (int)y->index;
}
static void zone_open(void)
{
    struct zone_order order[ZONE_COUNT]; unsigned count = 0; time_t now = time(NULL);
    for (unsigned i = 0; i < ZONE_COUNT; i++)
        if (plat_zone_offset(zones[i], now, &order[count].offset)) order[count++].index = i;
    qsort(order, count, sizeof *order, zone_compare);                        /* stock: by time zone */
    page_t *p = page_push("Select time zone");
    if (!p) return;
    p->searchable = true;
    lv_obj_t *list = page_list(p), *focus = NULL;
    char current[64], place[48], offset[16];
    plat_time_zone(current, sizeof current);
    for (unsigned i = 0; i < count; i++) {
        const char *zone = zones[order[i].index];
        bool chosen = !strcmp(zone, current);
        zone_place(zone, place, sizeof place);
        zone_offset_text(order[i].offset, offset, sizeof offset);
        lv_obj_t *row = list_item(p, list, chosen ? LV_SYMBOL_OK : "", place, zone_chosen, (void *)(uintptr_t)order[i].index);
        page_row_time(row, offset, 80);
        if (chosen) focus = row;
    }
    if (!count) page_empty(list, "No time zones");
    if (focus) { lv_group_focus_obj(focus); lv_obj_update_layout(list); lv_obj_scroll_to_view(focus, LV_ANIM_OFF); }
    page_set_softkeys(p, "", count ? "Select" : "", "Back");
}
static void datetime_summary(int action, char *value, size_t size)
{
    time_t now = time(NULL); struct tm tm;
    if (!localtime_r(&now, &tm)) return;
    if (action == SET_DATE) strftime(value, size, "%B %-d, %Y", &tm);
    else if (action == SET_TIME) shell_format_time(value, (unsigned)size, &tm, true);
    else {
        char zone[64], place[48], offset[16];
        zone_offset_text(tm.tm_gmtoff, offset, sizeof offset);
        if (plat_time_zone(zone, sizeof zone)) { zone_place(zone, place, sizeof place); snprintf(value, size, "%s %s", offset, place); }
        else snprintf(value, size, "%s", offset);
    }
}
static const char *fact(const char *key)
{
    for (unsigned i = 0; i < fact_count; i++) if (!strcmp(key, facts[i].key)) return facts[i].value;
    return "";
}
static bool usb_pending;
/* The USB switches (Bluetooth & USB, Hotspot & tethering), in USB_FILES' order: flip-usb's word and the fact that says its state */
static const char *const usb_switches[][2] = {{"file-transfer", "usb_file_transfer"}, {"networking", "usb_networking"}, {"tethering", "usb_tethering"}};
static bool is_usb(int action) { return action >= USB_FILES && action <= USB_TETHERING; }
static const char *usb_fact(int action) { return fact(usb_switches[action - USB_FILES][1]); }
static bool row_available(const struct setting_row *r)
{
    if (is_usb(r->action)) return !usb_pending;
    if (r->setting && !strcmp(r->setting, "alert_severe")) return settings_read_int("alert_extreme", 1);
    if (r->action == SET_DATE || r->action == SET_TIME) return !settings_read_int("auto_time", 1);
    if (r->action == ZONE) return !settings_read_int("auto_time_zone", 1);
    if (r->action == BT_VISIBLE || r->action == BT_TETHERING || r->action == BT_SAVED) return !radio_pending && atoi(fact("bluetooth_enabled"));
    if (r->action == SIM_LOCK_SWITCH) return sim_lock_settings_state() >= 0 && !sim_lock_settings_busy();
    if (r->action == SIM_PIN_CHANGE) return sim_lock_settings_state() == 1 && !sim_lock_settings_busy();
    return true;
}
static const char *service(void)
{
    struct plat_modem m;
    bool valid = plat_modem_status(&m);
    int sim = m.sim, reg = m.registration, rat = m.rat;
    bool airplane = settings_read_int("flight_mode", 0) == 1, registered = valid && (reg == 1 || reg == 5);
    if (airplane && !registered) return "Airplane mode";
    if (!valid) return "No service";
    if (sim == 0) return "No SIM";
    if (sim == 2) return "SIM locked";
    if (reg == 1 || reg == 5) return rat == 7 ? "LTE" : rat >= 2 && rat <= 6 ? "3G" : "2G";
    return reg == 2 ? "Searching" : "No service";
}
/* HD Calling (owner, 2026-12-25): calls over IMS, on LTE (VoLTE) and Wi-Fi (VoWiFi). One row on Calls with its
 * status, one page with the options. The files, what they mean and the status are flip_calling.h's; the radio side takes a
 * change up by itself (vortex-volte.path, vortex-wifi-calling.path). */
enum { CALLING_CHANGED_MS = 5000 };                 /* the radio side has taken a change up, and says so, by then */
static long long calling_changed_at = -CALLING_CHANGED_MS;
static lv_obj_t *calling_roaming, *calling_connection;      /* the open page's drop-downs */
static const char *calling_status(void)
{
    struct timespec now; clock_gettime(CLOCK_BOOTTIME, &now);
    struct flip_calling_facts f = {
        .enabled = settings_read_int("volte", setting_default("volte")), .airplane = settings_read_int("flight_mode", 0) == 1,
        .wifi = shell_wifi_connected(), .registered = plat_device_flag("volte"), .over_wifi = plat_device_flag("vowifi"),
        .refused = plat_device_flag("volte-problem"), .wifi_refused = plat_device_flag("wifi-calling-problem"),
        .changed = plat_now_ms() - calling_changed_at < CALLING_CHANGED_MS, .now = now.tv_sec,
        .activating = plat_device_number("volte-activating"), .switching = plat_device_number("calling-switching"),
        .handover = plat_device_number("calling-handover"),
        .mode = flip_calling_mode(flip_calling_load(settings_directory()), plat_device_flag("roaming"))};
    return flip_calling_status(&f);
}
static void calling_changed(void) { calling_changed_at = plat_now_ms(); }
static void calling_gone(lv_event_t *event) { (void)event; calling_roaming = calling_connection = NULL; }
static void calling_chosen(lv_event_t *event)
{
    lv_obj_t *choice = lv_event_get_target(event);
    if (settings_write_int(choice == calling_roaming ? "calling_roaming" : "calling_connection", (int)lv_dropdown_get_selected(choice)))
        calling_changed();
    refresh();                                      /* not saved: the old choice again */
}
static void calling_choice_focused(lv_event_t *event) { (void)event; page_t *p = page_top(); if (p) { p->sk_mid = ""; page_refresh_softkeys(); } }
static lv_obj_t *calling_choice(page_t *p, const char *title, const char *options, int chosen)
{
    lv_obj_t *choice = page_choice_row(p, title, options, (unsigned)chosen, calling_chosen);
    lv_obj_add_event_cb(choice, calling_choice_focused, LV_EVENT_FOCUSED, NULL);
    lv_obj_add_event_cb(choice, calling_gone, LV_EVENT_DELETE, NULL);
    return choice;
}
/* What is stored, while the page is open and no list is: a choice that is not used now is greyed and passed over */
static void calling_page_refresh(void)
{
    if (!calling_connection) return;
    struct flip_calling c = flip_calling_load(settings_directory());
    if (!lv_dropdown_is_open(calling_roaming)) lv_dropdown_set_selected(calling_roaming, (uint32_t)c.roaming);
    if (!lv_dropdown_is_open(calling_connection)) lv_dropdown_set_selected(calling_connection, (uint32_t)c.connection);
    page_choice_enable(calling_connection, !c.automatic);
}
/* What identifies the phone and its SIM, for About phone: asked of flip-device-identity when the page that shows
 * it opens (the number with About phone, Status, the E-Label), held only while the interface runs, shown nowhere
 * else, never logged. `answered` tells an answer of "none" from no answer yet; `none` is stock's word for none, and
 * a fact without one is a row stock leaves out when it has no value (the E-Label's Canada IC). `absent`: the tool
 * answered without naming the fact, as this model has no such row; kept while it is asked again. */
enum { IDENTITY_NUMBER = 1, IDENTITY_STATUS = 2, IDENTITY_LABEL = 4 };     /* the questions, and what each answers */
static struct identity_fact { const char *key; unsigned asked; const char *none; char value[288]; bool answered, absent; } identity[] = {
    {"number", IDENTITY_NUMBER, "Unknown"}, {"imei", IDENTITY_STATUS | IDENTITY_LABEL, "Unavailable"},
    {"iccid", IDENTITY_STATUS, "Unavailable"}, {"ims", IDENTITY_STATUS, "Unavailable"}, {"baseband", IDENTITY_STATUS, NULL},
    {"model", IDENTITY_LABEL, "Unavailable"}, {"manufactured", IDENTITY_LABEL, "Unknown"}, {"cu_reference", IDENTITY_LABEL, "NA"},
    {"bt_declaration", IDENTITY_LABEL, "Unavailable"}, {"fcc_id", IDENTITY_LABEL, "Unavailable"},
    {"serial", IDENTITY_LABEL, "Unavailable"}, {"canada_ic", IDENTITY_LABEL, NULL},
    {"hac", IDENTITY_LABEL, NULL}, {"sar_head", IDENTITY_LABEL, NULL}, {"sar_body", IDENTITY_LABEL, NULL}, {"part15", IDENTITY_LABEL, NULL}};
static struct identity_fact *identity_fact(const char *key)
{
    for (unsigned i = 0; i < sizeof identity / sizeof *identity; i++) if (!strcmp(identity[i].key, key)) return &identity[i];
    return NULL;
}
static void identity_answered(int status, const char *output, void *user)
{
    unsigned question = (unsigned)(uintptr_t)user;
    for (unsigned i = 0; i < sizeof identity / sizeof *identity; i++)
        if (identity[i].asked & question) { identity[i].value[0] = 0; identity[i].answered = true; identity[i].absent = !status; }
    for (const char *line = status ? NULL : output; line && *line; ) {
        const char *end = strchr(line, '\n'), *tab = end ? memchr(line, '\t', (size_t)(end - line)) : NULL; if (!end) break;
        char key[16] = ""; if (tab) snprintf(key, sizeof key, "%.*s", (int)(tab - line), line);
        struct identity_fact *fact = identity_fact(key);
        if (fact && (fact->asked & question)) { fact->absent = false; snprintf(fact->value, sizeof fact->value, "%.*s", (int)(end - tab - 1), tab + 1); }
        line = end + 1;
    }
    refresh();
}
static void identity_ask(unsigned question)
{
    static const char *const number[] = {"flip-device-identity", NULL}, *const status[] = {"flip-device-identity", "status", NULL},
                      *const label[] = {"flip-device-identity", "label", NULL};
    for (unsigned i = 0; i < sizeof identity / sizeof *identity; i++) if (identity[i].asked & question) identity[i].answered = false;
    job_run_argv(question == IDENTITY_LABEL ? label : question == IDENTITY_STATUS ? status : number, identity_answered,
                 (void *)(uintptr_t)question, false);
}
static void collected(int status, const char *output, void *user)
{
    (void)user; collecting = false;
    if (!status) {
        fact_count = 0; facts_loaded = true;
        while (*output && fact_count < sizeof facts / sizeof *facts) {
            const char *end = strchr(output, '\n'); if (!end) break;
            const char *tab = memchr(output, '\t', (size_t)(end-output));
            if (tab) {
                snprintf(facts[fact_count].key, sizeof facts[0].key, "%.*s", (int)(tab-output), output);
                snprintf(facts[fact_count].value, sizeof facts[0].value, "%.*s", (int)(end-tab-1), tab+1);
                fact_count++;
            }
            output = end + 1;
        }
    }
    refresh();
}
static void collect(void)
{
    if (collecting) return;
    collecting = true; next_collect = plat_now_ms() + 5000;
    const char *args[] = {"flip-settings-info", NULL};
    job_run_argv(args, collected, NULL, true);
}
static void radio_done(int status, const char *output, void *user)
{
    (void)output; (void)user; radio_pending = false;
    if (status == 3) shell_toast_outcome("Settings sync failed");    /* done, but not saved for the next start */
    else if (status) shell_toast_outcome("Connection failed");
    next_collect = 0;
    settings_tick();
}
static void visible_done(int status, const char *output, void *user)
{
    if (status) shell_toast_outcome("Could not change");
    radio_done(0, output, user);
}
static void tethering_done(int status, const char *output, void *user)
{
    if (status) shell_toast_outcome(user ? "Could not turn on" : "Could not turn off");
    radio_done(0, output, user);
}
static void usb_done(int status, const char *output, void *user)
{
    (void)output; usb_pending = false;
    if (status) shell_toast_outcome(user ? "Could not turn on" : "Could not turn off");
    next_collect = 0;
    settings_tick();
}
/* flip-flight: 0 done; 3 an emergency call, 4 a callback mode refused it (the choice goes back, as stock);
 * 1 a radio is not where the choice puts it (the choice stays, as stock; the status bar shows what is true). */
static void airplane_done(int status, const char *output, void *user)
{
    (void)output; airplane_pending = false;
    bool on = user != NULL;
    if (status == 3 || status == 4) {
        settings_write_int("flight_mode", 0);
        shell_toast_outcome(status == 3 ? "Emergency call active" : "Emergency callback mode");
    } else if (status) shell_toast_outcome(on ? "Could not turn off" : "Could not turn on");
    next_collect = 0;
    settings_tick();
}
static void airplane_apply(bool on, bool leave_callback)
{
    if (!settings_write_int("flight_mode", on)) { refresh(); return; }       /* the writer said why */
    const char *args[] = {"flip-flight", "apply", leave_callback ? "--leave-callback-mode" : NULL, NULL};
    airplane_pending = true; refresh();
    job_run_argv(args, airplane_done, on ? (void *)1 : NULL, true);
}
static void airplane_leave_callback(void *user) { (void)user; airplane_apply(true, true); }
/* flip-mobiled's one word (tools/platform/mobile-data): said under the Mobile data switch only when the network
 * refuses data, so a refusal is not mistaken for a working switch. */
const char *settings_mobile_data_problem(void)
{
    const char *fixture = getenv("FLIPUI_MOCK") ? getenv("FLIP_MOBILE_REPORT") : NULL;
    FILE *f = fopen(fixture ? fixture : "/run/flip-mobile-data", "r");
    char word[24] = "";
    if (f) { if (!fgets(word, sizeof word, f)) word[0] = 0; fclose(f); }
    word[strcspn(word, "\n")] = 0;
    return !strcmp(word, "no-plan") ? "No data plan" : !strcmp(word, "unavailable") ? "Unavailable" : "";
}
/* Stock RoamingPreferenceController: turning roaming on asks first (charges); turning it off does not. */
static void roaming_allowed(void *user) { (void)user; settings_write_int("data_roaming", 1); refresh(); }
/* ---- Legal info: stock tct_legal_info.xml's place in About phone (its entries are TCL's own texts, not copied); here
 * the licences of this system (docs/ui/about-phone.md, part 3): a row for each directory of /usr/share/doc holding a
 * copyright file (Debian's own record of each installed package; LVGL's), this system's own (flipian: NOTICE and the
 * licences it names, tools/open-source/phone-notice.py) first, 40 rows a page as Files; each opens its text. */
#define LEGAL_ROWS 40
#define LEGAL_OWN "flipian"
struct legal { char **names; unsigned count, offset; };
static const char *legal_root(void)
{
    const char *fixture = getenv("FLIPUI_MOCK") ? getenv("FLIP_LEGAL_DOCS") : NULL;
    return fixture ? fixture : "/usr/share/doc";
}
static bool legal_path(const char *name, char *out, size_t size)
{
    int n = snprintf(out, size, "%s/%s/copyright", legal_root(), name);
    return n > 0 && (size_t)n < size;
}
static int legal_order(const void *left, const void *right)
{
    const char *a = *(char *const *)left, *b = *(char *const *)right;
    bool own_a = !strcmp(a, LEGAL_OWN), own_b = !strcmp(b, LEGAL_OWN);
    return own_a != own_b ? (own_a ? -1 : 1) : strcmp(a, b);
}
static bool legal_text_key(page_t *p, int code)
{
    if (code != K_UP && code != K_DOWN) return false;
    page_text_file_scroll(p->ctx, code == K_UP ? -48 : 48); return true;
}
static void legal_text(lv_event_t *event)
{
    const char *name = lv_event_get_user_data(event); char path[512];
    page_t *p = legal_path(name, path, sizeof path) ? page_push(name) : NULL;
    if (!p) return;
    page_inset(p);
    p->ctx = page_text_file(p->root, path); p->on_key = legal_text_key;
    page_set_softkeys(p, "", "", "Back");
}
static void legal_turn(lv_event_t *event);
static void legal_render(page_t *p)
{
    struct legal *l = p->ctx; unsigned matched = 0, rows = 0;
    lv_obj_clean(p->list); p->search_empty = NULL;
    if (l->offset) list_item(p, p->list, LV_SYMBOL_UP, "Previous", legal_turn, NULL);
    for (unsigned i = 0; i < l->count; i++) {
        if (p->search[0] && !page_search_matches(l->names[i], p->search)) continue;
        if (matched++ < l->offset || rows == LEGAL_ROWS) continue;
        list_item(p, p->list, NULL, l->names[i], legal_text, l->names[i]); rows++;
    }
    if (l->offset + rows < matched) list_item(p, p->list, LV_SYMBOL_DOWN, "More", legal_turn, (void *)1);
    if (!l->count) page_empty(p->list, "Licences unavailable");
    page_set_softkeys(p, "", rows || l->offset ? "Open" : "", "Back");
    page_search_refresh(p);
}
static void legal_turn(lv_event_t *event)   /* Previous and More: the same list a page of rows earlier or later */
{
    page_t *p = page_top(); struct legal *l = p->ctx;
    l->offset = lv_event_get_user_data(event) ? l->offset + LEGAL_ROWS : l->offset >= LEGAL_ROWS ? l->offset - LEGAL_ROWS : 0;
    legal_render(p);
}
static void legal_search(page_t *p) { ((struct legal *)p->ctx)->offset = 0; legal_render(p); }
static void legal_destroyed(page_t *p)
{
    struct legal *l = p->ctx;
    for (unsigned i = 0; i < l->count; i++) free(l->names[i]);
    free(l->names); free(l);
}
static void legal_open(void)
{
    struct legal *l = calloc(1, sizeof *l);
    page_t *p = l ? page_push("Legal info") : NULL;
    if (!p) { free(l); return; }
    p->ctx = l; p->on_destroy = legal_destroyed; p->on_search = legal_search; page_list(p);
    DIR *directory = opendir(legal_root()); bool whole = true;
    for (struct dirent *entry; directory && (entry = readdir(directory));) {
        char path[512]; struct stat info;
        if (entry->d_name[0] == '.' || !legal_path(entry->d_name, path, sizeof path) || stat(path, &info) || !S_ISREG(info.st_mode)) continue;
        if (!(l->count % 64)) {
            char **grown = realloc(l->names, (l->count + 64) * sizeof *grown);
            if (!grown) { whole = false; break; }
            l->names = grown;
        }
        if (!(l->names[l->count] = strdup(entry->d_name))) { whole = false; break; }
        l->count++;
    }
    if (directory) closedir(directory);
    if (!whole) shell_toast("Memory unavailable");        /* the rows read so far are shown */
    if (l->count) qsort(l->names, l->count, sizeof *l->names, legal_order);
    p->searchable = l->count != 0;          /* nothing to search: "Licences unavailable" alone */
    legal_render(p);
}

/* Opens the page behind a row, of this file or another's */
static void perform(int action)
{
    switch (action) {
    case VOLUME: apps_open_sound(); break;
    case CALL_SOUND: ringtone_open(); break;
    case MESSAGE_SOUND: message_tone_open(); break;
    case MY_SOUNDS: my_sounds_open(); break;
    case DISPLAY: apps_open_display(); break;
    case NETWORKS: apps_open_wifi(); break;
    case PAIR: apps_open_bt(); break;
    case BT_SAVED: apps_open_saved_bt(); break;
    case SET_DATE: date_open(); break;
    case SET_TIME: time_open(); break;
    case ZONE: zone_open(); break;
    case POWER: apps_open_power(); break;
    case ANSWER: answer_options_open(); break;
    case SPEED_DIAL: contacts_speed_settings(); break;
    case BLOCKED: call_filter_open(); break;
    case FORWARDING: call_forwarding_open(); break;
    case WAITING: call_waiting_open(); break;
    case HOTSPOT: hotspot_open(); break;
    case SCREEN_LOCK_ROW: screen_lock_settings_open(); break;
    case ALERT_HISTORY: alerts_open(); break;
    case LEGAL_INFO: legal_open(); break;
    default: open_section(action); break;
    }
}
static void minimal_confirmed(void *user) { (void)user; bool on = minimal_set(true); refresh(); if (on) apps_ask_restart(); }
static void clicked(lv_event_t *event)
{
    struct setting_row *r = lv_event_get_user_data(event);
    if (r->found) { found_open(r->entry); return; }
    if (!row_available(r)) return;
    if (r->action == TIME_FORMAT) { shell_set_24_hour_time(!shell_24_hour_time()); refresh(); return; }
    if (r->action == SIM_LOCK_SWITCH) { sim_lock_settings_toggle(); return; }
    if (r->action == SIM_PIN_CHANGE) { sim_lock_settings_change(); return; }
    if (r->action == MINIMAL) {
        if (minimal_mode()) { minimal_set(false); refresh(); }
        else minimal_ask(minimal_confirmed);
        return;
    }
    if (r->action == ROAMING && !settings_read_int("data_roaming", 0)) {
        page_confirm("Allow data roaming?", "Roaming", "Allow", roaming_allowed, NULL);
        return;
    }
    if (r->setting) {
        bool enabled = !settings_read_int(r->setting, setting_default(r->setting));
        if (settings_write_int(r->setting, enabled)) {
            if ((r->action == AUTO_TIME || r->action == AUTO_ZONE) && enabled) clock_replay(r->action);
            if (r->action == HD_CALLING_ON || r->action == HD_CALLING_AUTOMATIC) calling_changed();
            if (r->action == PREDICTIVE) shell_set_predictive(enabled);
            if(!strcmp(r->setting,"message_preview") || !strncmp(r->setting,"lock_",5)){shell_notice_hide();outer_draw();}
            if (r->action == ALERT_SWITCH && strcmp(r->setting,"alert_vibration")) {
                if (!strcmp(r->setting,"alert_extreme") && !enabled) settings_write_int("alert_severe",0);
                alert_apply();
            }
        }
        refresh(); return;
    }
    if (r->action == AIRPLANE) {
        if (airplane_pending) { shell_toast("Updating"); return; }
        bool on = settings_read_int("flight_mode", 0) != 1;
        /* Stock asks before ending a callback mode: the network may still be calling back. */
        if (on && (plat_device_flag("ecbm") || plat_device_flag("scbm")))
            page_confirm("Exit callback mode?", "Airplane mode", "Exit", airplane_leave_callback, NULL);
        else airplane_apply(on, false);
        return;
    }
    if (r->action == WIFI || r->action == BT) {
        if (radio_pending || !facts_loaded) { shell_toast("Updating"); return; }
        bool enabled = atoi(fact(r->action == WIFI ? "wifi_enabled" : "bluetooth_enabled"));
        const char *action = enabled ? "down" : r->action == WIFI && access("/etc/wpa_supplicant/wpa_supplicant-wlan0.conf", R_OK) == 0 ? "reconnect" : "up";
        const char *args[] = {r->action == WIFI ? "flip-wifi" : "flip-bt", action, NULL};
        radio_pending = true; refresh(); job_run_argv(args, radio_done, NULL, true); return;
    }
    if (is_usb(r->action)) {
        bool on = strcmp(usb_fact(r->action), "on");
        const char *args[] = {"flip-usb", "set", usb_switches[r->action - USB_FILES][0], on ? "on" : "off", NULL};
        usb_pending = true; refresh(); job_run_argv(args, usb_done, on ? "on" : NULL, true); return;
    }
    if (r->action == BT_VISIBLE) {
        const char *args[] = {"flip-bt-peers", "visible", atoi(fact("bluetooth_visible")) ? "off" : "on", NULL};
        radio_pending = true; refresh(); job_run_argv(args, visible_done, NULL, true); return;
    }
    if (r->action == BT_TETHERING) {
        bool on = !atoi(fact("bluetooth_tethering"));
        const char *args[] = {"flip-bt-tether", "set", on ? "on" : "off", NULL};
        radio_pending = true; refresh(); job_run_argv(args, tethering_done, on ? "on" : NULL, true); return;
    }
    perform(r->action);
}
static void focused(lv_event_t *event)
{
    struct setting_row *r = lv_event_get_user_data(event);
    page_t *p = page_top();
    if (p) { p->sk_mid = r->toggle ? "Change" : "Open"; page_refresh_softkeys(); }
}
static void destroy(page_t *p)
{
    struct settings_page *c = p->ctx;
    LIST_UNLINK(pages, c);
    free(c);
}
static void shown(page_t *p) { (void)p; next_collect = 0; refresh(); }
static bool key(page_t *p, int code)
{
    if ((code == K_UP || code == K_DOWN) && lv_group_get_obj_count(p->group) == 0) {
        lv_obj_scroll_by_bounded(p->list, 0, code == K_UP ? 48 : -48, LV_ANIM_OFF); return true;
    }
    return false;
}
static bool elabel_key(page_t *p, int code)      /* stock's one button, OK, closes it */
{
    if (code != K_OK) return key(p, code);
    page_pop(); return true;
}
static struct settings_page *new_page(const char *title, bool rows_only, unsigned room)
{
    struct settings_page *c = calloc(1, sizeof *c + room * sizeof c->rows[0]);
    if (!c) { shell_toast("Memory unavailable"); return NULL; }
    page_t *p = page_push(title);
    if (!p) { free(c); return NULL; }
    c->page = p; c->room = room; c->next = pages; pages = c;
    p->ctx = c; p->on_destroy = destroy; p->on_show = shown; p->on_key = key;
    p->sk_mid = ""; p->searchable = true;
    if (rows_only) page_list(p); else p->list = p->root;        /* choices between the rows: page_controls */
    return c;
}
/* ---- The map (docs/ui/settings-map.md): every row of Settings, by page, in its order. One table draws the pages and is
 * what the main list's search looks through; the rows of a page another file draws are here for the search alone. A
 * page's title is the title of the row that opens it. */
static bool has_sbin(const char *name) { return plat_file_exists("FLIPUI_MOCK", "/usr/local/sbin", name); }
static bool has_usb(void) { return has_sbin("flip-usb"); }
static bool fixed_usb(void) { return !has_usb(); }                      /* its cable has the one use */
static bool shares_usb(void) { return !minimal_mode() && has_usb(); }
static bool shares_bluetooth(void) { return !minimal_mode() && has_sbin("flip-bt-tether"); }
static bool shares(void) { return shares_usb() || shares_bluetooth(); }
static bool shares_wifi(void) { return !minimal_mode(); }
static bool shares_wifi_only(void) { return !minimal_mode() && !shares(); }     /* no page for a single row */
static bool has_volte(void) { return plat_device_known("volte"); }      /* this OS runs the phone's IMS itself: /run/flip-device/volte */
static bool forwards(void) { return carrier_config_bool("call_forwarding_visibility_bool"); }
static bool call_waits(void) { return carrier_config_bool("additional_settings_call_waiting_visibility_bool"); }
static const struct entry entries[] = {
    {ROOT, LV_SYMBOL_WIFI, "Network", NETWORK},
    {ROOT, LV_SYMBOL_BLUETOOTH, "Bluetooth & USB", DEVICES},
    {ROOT, LV_SYMBOL_CALL, "Calls", CALLS},
    {ROOT, LV_SYMBOL_VOLUME_MAX, "Sound & vibration", SOUND},
    {ROOT, LV_SYMBOL_BELL, "Notifications", NOTIFY},
    {ROOT, LV_SYMBOL_IMAGE, "Display & Home", DISPLAY},
    {ROOT, LV_SYMBOL_EYE_CLOSE, "Security", SECURITY},
    {ROOT, LV_SYMBOL_SETTINGS, "System", SYSTEM},
    {ROOT, LV_SYMBOL_LIST, "About phone", ABOUT},

    {NETWORK, "", "Airplane mode", AIRPLANE},                           /* first, as stock tct_network_and_internet.xml */
    {NETWORK, LV_SYMBOL_WIFI, "Wi-Fi", WIFI},
    {NETWORK, LV_SYMBOL_WIFI, "Wi-Fi networks", NETWORKS},
    {NETWORK, LV_SYMBOL_CALL, "Mobile network", MOBILE},
    {NETWORK, LV_SYMBOL_WIFI, "Hotspot & tethering", SHARING, .offered = shares},
    {NETWORK, LV_SYMBOL_WIFI, "Hotspot", HOTSPOT, .offered = shares_wifi_only},
    /* stock mobile_network_settings.xml: the two switches first (flip-mobiled reads them) */
    {MOBILE, LV_SYMBOL_DOWNLOAD, "Mobile data", MOBILE_DATA, "mobile_data"},
    {MOBILE, LV_SYMBOL_GPS, "Roaming", ROAMING, "data_roaming"},
    {MOBILE, .title = "Carrier", .fact = "carrier"},
    {MOBILE, .title = "Service", .fact = ":service"},
    {MOBILE, .title = "Internet APN", .fact = "apn_default"},
    {MOBILE, .title = "IMS APN", .fact = "apn_ims"},
    {MOBILE, .title = "MMS APN", .fact = "apn_mms"},
    {SHARING, LV_SYMBOL_WIFI, "Hotspot", HOTSPOT, .offered = shares_wifi},
    {SHARING, LV_SYMBOL_USB, "USB tethering", USB_TETHERING, .offered = shares_usb},
    {SHARING, LV_SYMBOL_BLUETOOTH, "Bluetooth tethering", BT_TETHERING, .offered = shares_bluetooth},
    {SHARING, LV_SYMBOL_USB, "USB networking", USB_NETWORK, .offered = shares_usb},

    {DEVICES, LV_SYMBOL_BLUETOOTH, "Bluetooth", BT},
    {DEVICES, LV_SYMBOL_BLUETOOTH, "Pair new device", PAIR},
    {DEVICES, LV_SYMBOL_LIST, "Saved devices", BT_SAVED},
    {DEVICES, LV_SYMBOL_EYE_OPEN, "Visible to others", BT_VISIBLE},
    {DEVICES, LV_SYMBOL_DIRECTORY, "USB file transfer", USB_FILES, .offered = has_usb},
    {DEVICES, .title = "USB", .fact = "=USB networking", .offered = fixed_usb},

    {CALLS, LV_SYMBOL_CALL, "HD Calling", HD_CALLING, .offered = has_volte},
    {CALLS, LV_SYMBOL_CALL, "Answer options", ANSWER},
    {CALLS, LV_SYMBOL_CALL, "Speed dial", SPEED_DIAL},
    {CALLS, LV_SYMBOL_CLOSE, "Blocked calls", BLOCKED},
    {CALLS, LV_SYMBOL_CALL, "Call forwarding", FORWARDING, .offered = forwards},
    {CALLS, LV_SYMBOL_CALL, "Call waiting", WAITING, .offered = call_waits},
    {HD_CALLING, NULL, "Enable", HD_CALLING_ON, "volte", .offered = has_volte},
    {HD_CALLING, .title = "Roaming Preference", .offered = has_volte},
    {HD_CALLING, NULL, "Automatic Connection", HD_CALLING_AUTOMATIC, "calling_automatic", .offered = has_volte},
    {HD_CALLING, .title = "Connection Preference", .offered = has_volte},
    {ANSWER, .title = "Flip open"},                                     /* call_settings.c */
    {ANSWER, .title = "Any key"},
    {ANSWER, .title = "Auto with handsfree"},
    {BLOCKED, .title = "Allow calls from"},                             /* call_filter.c */
    {BLOCKED, .title = "Blocked numbers"},
    {FORWARDING, .title = "Always forward", .offered = forwards},       /* call_settings.c */
    {FORWARDING, .title = "When busy", .offered = forwards},
    {FORWARDING, .title = "When unanswered", .offered = forwards},
    {FORWARDING, .title = "When unreachable", .offered = forwards},

    /* everything that sounds or vibrates: each kind's tone, then its vibration */
    {SOUND, LV_SYMBOL_VOLUME_MAX, "Volume", VOLUME},
    {SOUND, LV_SYMBOL_AUDIO, "Ringtone", CALL_SOUND},
    {SOUND, LV_SYMBOL_CALL, "Call vibration", CALL_VIB, "call_vibration"},
    {SOUND, LV_SYMBOL_ENVELOPE, "Message tone", MESSAGE_SOUND},
    {SOUND, LV_SYMBOL_ENVELOPE, "Message vibration", MESSAGE_VIB, "message_vibration"},
    {SOUND, LV_SYMBOL_PLUS, "My sounds", MY_SOUNDS},
    {SOUND, LV_SYMBOL_BELL, "System sounds", SYSTEM_SOUNDS},            /* stock "Other sounds" */
    {SYSTEM_SOUNDS, LV_SYMBOL_KEYBOARD, "Dial pad tones", CALL_VIB, "dial_tones"},
    {SYSTEM_SOUNDS, LV_SYMBOL_KEYBOARD, "Key sounds", CALL_VIB, "key_sounds"},
    {SYSTEM_SOUNDS, LV_SYMBOL_CALL, "Call ended", CALL_VIB, "call_end_sound"},
    {SYSTEM_SOUNDS, LV_SYMBOL_EYE_CLOSE, "Lock and unlock", CALL_VIB, "lock_sounds"},
    {SYSTEM_SOUNDS, LV_SYMBOL_PLAY, "Start up", CALL_VIB, "startup_sound"},
    {SYSTEM_SOUNDS, LV_SYMBOL_POWER, "Power off", CALL_VIB, "power_off_sound"},

    /* stock configure_notification_settings: "On the lock screen" (its "alerting only" choice would act as "show
     * all" here: every notice alerts; so a switch), then "Sensitive notifications" */
    {NOTIFY, LV_SYMBOL_EYE_CLOSE, "On the lock screen", MESSAGE_VIB, "lock_notifications"},
    {NOTIFY, LV_SYMBOL_EYE_CLOSE, "Sensitive notifications", MESSAGE_VIB, "lock_sensitive"},
    {NOTIFY, LV_SYMBOL_ENVELOPE, "Message previews", MESSAGE_VIB, "message_preview"},
    {NOTIFY, LV_SYMBOL_BELL, "Emergency alerts", ALERTS},
    {ALERTS, LV_SYMBOL_BELL, "Allow alerts", ALERT_SWITCH, "alert_master"},
    {ALERTS, LV_SYMBOL_WARNING, "Extreme alerts", ALERT_SWITCH, "alert_extreme"},
    {ALERTS, LV_SYMBOL_WARNING, "Severe alerts", ALERT_SWITCH, "alert_severe"},
    {ALERTS, LV_SYMBOL_BELL, "AMBER alerts", ALERT_SWITCH, "alert_amber"},
    {ALERTS, LV_SYMBOL_BELL, "Public safety", ALERT_SWITCH, "alert_public"},
    {ALERTS, LV_SYMBOL_SETTINGS, "State/local tests", ALERT_SWITCH, "alert_state_test"},
    {ALERTS, LV_SYMBOL_SETTINGS, "Test alerts", ALERT_SWITCH, "alert_test"},
    {ALERTS, LV_SYMBOL_AUDIO, "Vibration", ALERT_SWITCH, "alert_vibration"},
    {ALERTS, LV_SYMBOL_LIST, "Alert history", ALERT_HISTORY},

    {DISPLAY, .title = "Brightness"},                                   /* apps.c */
    {DISPLAY, .title = "Screen timeout"},
    {DISPLAY, .title = "Appearance"},
    {DISPLAY, .title = "Wallpaper"},
    {DISPLAY, .title = "Shortcuts"},

    {SECURITY, LV_SYMBOL_EYE_CLOSE, "Screen lock", SCREEN_LOCK_ROW},    /* stock security_fragment.xml: first */
    {SECURITY, LV_SYMBOL_SETTINGS, "SIM lock", SIM_LOCK},
    {SIM_LOCK, LV_SYMBOL_SETTINGS, "Lock SIM card", SIM_LOCK_SWITCH},   /* stock sim_lock_settings.xml */
    {SIM_LOCK, LV_SYMBOL_EDIT, "Change SIM PIN", SIM_PIN_CHANGE},

    {SYSTEM, LV_SYMBOL_REFRESH, "Date & time", DATETIME},
    {SYSTEM, LV_SYMBOL_KEYBOARD, "Predictive text", PREDICTIVE, "predictive_text"},
    {SYSTEM, LV_SYMBOL_BATTERY_FULL, "Battery", BATTERY},
    {SYSTEM, LV_SYMBOL_DIRECTORY, "Storage", STORAGE},
    {SYSTEM, LV_SYMBOL_MINUS, "Minimal mode", MINIMAL, "minimal_mode"},
    {SYSTEM, LV_SYMBOL_POWER, "Power", POWER},
    {DATETIME, LV_SYMBOL_REFRESH, "Automatic date & time", AUTO_TIME, "auto_time"},      /* stock order (date_time_prefs.xml) */
    {DATETIME, LV_SYMBOL_EDIT, "Set date", SET_DATE},
    {DATETIME, LV_SYMBOL_EDIT, "Set time", SET_TIME},
    {DATETIME, LV_SYMBOL_REFRESH, "Automatic time zone", AUTO_ZONE, "auto_time_zone"},
    {DATETIME, LV_SYMBOL_GPS, "Select time zone", ZONE},
    {DATETIME, LV_SYMBOL_SETTINGS, "Use 24-hour format", TIME_FORMAT},
    {BATTERY, .title = "Battery level", .fact = ":battery"},
    {BATTERY, .title = "Status", .fact = ":charging"},
    {STORAGE, .title = "Available", .fact = "storage_free"},
    {STORAGE, .title = "Used", .fact = "storage_used"},
    {STORAGE, .title = "Total", .fact = "storage_total"},
    {POWER, .title = "Screen off"},                                     /* apps.c */
    {POWER, .title = "Restart"},
    {POWER, .title = "Power off"},

    /* stock tct_about_phone.xml: a list, each entry its own page (docs/ui/about-phone.md) */
    {ABOUT, .title = "My phone number", .fact = ":number"},
    {ABOUT, LV_SYMBOL_CALL, "Status", STATUS_INFO},
    {ABOUT, LV_SYMBOL_SETTINGS, "Hardware information", HARDWARE_INFO},
    {ABOUT, LV_SYMBOL_LIST, "Software information", SOFTWARE_INFO},
    {ABOUT, LV_SYMBOL_FILE, "Legal info", LEGAL_INFO},
    {ABOUT, LV_SYMBOL_FILE, "E-Label", ELABEL},
    /* stock tct_device_info_status.xml (its IMEI SV is not asked: the modem refuses the query) */
    {STATUS_INFO, .title = "IMEI", .fact = ":imei"},
    {STATUS_INFO, .title = "ICCID", .fact = ":iccid"},
    {STATUS_INFO, .title = "IMS registration state", .fact = ":ims"},
    {HARDWARE_INFO, .title = "Model number", .fact = "?model"},         /* stock tct_hardware_info.xml, in its order */
    {HARDWARE_INFO, .title = "Up time", .fact = "?uptime"},
    {HARDWARE_INFO, .title = "Wi-Fi MAC address", .fact = "?wifi_mac"},
    {HARDWARE_INFO, .title = "Bluetooth address", .fact = "?bt_address"},
    /* stock tct_software_info.xml: the modem, the kernel, the system, its release here, the stock build under it */
    {SOFTWARE_INFO, .title = "Baseband version", .fact = ":baseband"},
    {SOFTWARE_INFO, .title = "Kernel version", .fact = "?kernel"},
    {SOFTWARE_INFO, .title = "Software version", .fact = "?os_version"},
    {SOFTWARE_INFO, .title = "Release", .fact = "?release"},
    {SOFTWARE_INFO, .title = "Stock firmware", .fact = "?firmware"},
    /* stock TctElabelInfoActivity (tct_elabel_info.xml; *#07# too), in its order: docs/ui/regulatory.md */
    {ELABEL, .title = "Model number", .fact = ":model"},
    {ELABEL, .title = "Date of Manufacture", .fact = ":manufactured"},
    {ELABEL, .title = "CU reference", .fact = ":cu_reference"},
    {ELABEL, .title = "Bluetooth Declaration ID", .fact = ":bt_declaration"},
    {ELABEL, .title = "FCC ID", .fact = ":fcc_id"},
    {ELABEL, .title = "Serial number", .fact = ":serial"},
    {ELABEL, .title = "IMEI", .fact = ":imei"},
    {ELABEL, .title = "Canada IC", .fact = ":canada_ic"},
    {ELABEL, .title = "Hearing aid rating", .fact = ":hac"},
    {ELABEL, .title = "SAR, head", .fact = ":sar_head"},
    {ELABEL, .title = "SAR, body", .fact = ":sar_body"},
    {ELABEL, .title = "FCC part 15", .fact = ":part15"},

    /* Messages > Options > Settings, stock's Messaging settings (gflip_preferences.xml): its two multimedia rows, titles
     * as stock. That app's own, so no page of Settings leads to it and the search leaves it out. */
    {MESSAGING, LV_SYMBOL_DOWNLOAD, "Auto-retrieve", MESSAGE_VIB, "mms_auto_retrieve"},
    {MESSAGING, LV_SYMBOL_DOWNLOAD, "Roaming auto-retrieve", MESSAGE_VIB, "mms_roaming_retrieve"},
};
enum { ENTRIES = sizeof entries / sizeof *entries };
static bool offered(const struct entry *e) { return !e->offered || e->offered(); }
/* The row that opens a page: the page has its title. None opens the main list or Messages' own page. */
static const struct entry *page_entry(int section)
{
    for (unsigned i = 0; i < ENTRIES; i++) if (entries[i].action == section && section != ROOT) return &entries[i];
    return NULL;
}
static const char *page_name(int section) { const struct entry *e = page_entry(section); return e ? e->title : "Settings"; }
static bool is_switch(const struct entry *e)
{
    static const int switches[] = {WIFI, BT, BT_VISIBLE, BT_TETHERING, TIME_FORMAT, AIRPLANE, SIM_LOCK_SWITCH};
    for (unsigned i = 0; i < sizeof switches / sizeof *switches; i++) if (e->action == switches[i]) return true;
    return e->setting || is_usb(e->action);
}
/* A result of the search: a row that opens a page opens it; a switch, a choice or a fact is shown on its page */
static void found_open(const struct entry *e)
{
    if (e->action && !is_switch(e) && e->section != SIM_LOCK && e->section != DATETIME) { perform(e->action); return; }
    page_t *before = page_top();
    perform(e->section);
    if (page_top() != before) page_show_titled(page_top(), e->title);
}
static void row(struct settings_page *c, const struct entry *e, bool found)
{
    if (c->count == c->room) return;
    struct setting_row *r = &c->rows[c->count++];
    *r = (struct setting_row){.action = e->action, .setting = e->setting, .fact_key = e->fact, .entry = e, .found = found};
    lv_obj_t *list = c->page->list;
    if (!e->action && !found) {
        r->button = page_info_row(list, e->title, "");
        r->summary = lv_obj_get_child(r->button, 1);
        return;
    }
    lv_obj_t *b = r->button = page_setting_row(c->page, list, found && !e->icon ? page_entry(e->section)->icon : e->icon, e->title,
        !found && is_switch(e), &r->text, &r->summary, &r->toggle);
    if (e->action == AIRPLANE) page_row_image_icon(b, &stock_airplane_icon);
    if (found) { lv_label_set_text(r->summary, page_name(e->section)); lv_obj_set_height(b, 56); }
    page_add_focusable(c->page, b); c->page->sk_mid = "Open";
    lv_obj_add_event_cb(b, clicked, LV_EVENT_CLICKED, r);
    lv_obj_add_event_cb(b, focused, LV_EVENT_FOCUSED, r);
}
static void refresh(void)
{
    for (struct settings_page *c = pages; c; c = c->next) for (unsigned i = 0; i < c->count; i++) {
        struct setting_row *r = &c->rows[i]; char value[160] = ""; bool enabled = false;
        if (r->found) continue;                     /* says its page, which does not change */
        bool available = row_available(r);
        if (r->action || r->setting) {
            if (available) lv_obj_remove_state(r->button, LV_STATE_DISABLED);
            else lv_obj_add_state(r->button, LV_STATE_DISABLED);
        }
        if (r->setting) {
            enabled = available && settings_read_int(r->setting, setting_default(r->setting));
            if (r->action == MOBILE_DATA && enabled) snprintf(value, sizeof value, "%s", settings_mobile_data_problem());
        } else switch (r->action) {
        case HD_CALLING: snprintf(value, sizeof value, "%s", calling_status()); break;
        case NETWORK: snprintf(value, sizeof value, "%s / %s", fact("wifi_ssid")[0] ? fact("wifi_ssid") : atoi(fact("wifi_enabled")) ? "Wi-Fi on" : "Wi-Fi off", service()); break;
        case SHARING: if (atoi(fact("hotspot_on")) || atoi(fact("bluetooth_tethering")) || !strcmp(usb_fact(USB_TETHERING), "on")) snprintf(value, sizeof value, "On"); break;
        case VOLUME: apps_volume_summary(value, sizeof value); break;
        case CALL_SOUND: if (!tone_get(ringtone_choice(),false,NULL,0,value,sizeof value)) snprintf(value,sizeof value,"Off");break;
        case MESSAGE_SOUND: message_tone_label(value,sizeof value); break;
        case MY_SOUNDS: my_sounds_label(value,sizeof value); break;
        case ALERTS: if(!settings_read_int("alert_master",1))snprintf(value,sizeof value,"National alerts only");break;
        case ALERT_HISTORY: snprintf(value,sizeof value,"%u unread",alerts_unread());break;
        /* no summary that repeats the status bar or the page behind the row; Security speaks only when
         * the SIM needs attention */
        case SECURITY: case SIM_LOCK: if (strcmp(fact("sim_state"), "SIM ready")) snprintf(value, sizeof value, "%s", fact("sim_state")); break;
        case STORAGE: snprintf(value, sizeof value, "%s", fact("storage_free")); break;
        case SET_DATE: case SET_TIME: case ZONE: datetime_summary(r->action, value, sizeof value); break;
        case TIME_FORMAT: enabled = shell_24_hour_time(); break;
        case WIFI: enabled = atoi(fact("wifi_enabled")); snprintf(value, sizeof value, "%s", radio_pending ? "Updating" : fact("wifi_ssid")); break;
        case BT: enabled = atoi(fact("bluetooth_enabled")); if(radio_pending)snprintf(value,sizeof value,"Updating"); break;
        case BT_VISIBLE: enabled = atoi(fact("bluetooth_visible")); if(enabled)snprintf(value,sizeof value,"On for 2 minutes"); break;
        case BT_TETHERING: enabled = atoi(fact("bluetooth_tethering")); break;
        case AIRPLANE: enabled = settings_read_int("flight_mode", 0) == 1; if(airplane_pending)snprintf(value,sizeof value,"Updating"); break;
        case USB_FILES: case USB_NETWORK: case USB_TETHERING:
            enabled = !strcmp(usb_fact(r->action), "on");
            if (usb_pending) snprintf(value, sizeof value, "Updating");
            else if (!strcmp(usb_fact(r->action), "failed")) snprintf(value, sizeof value, "Stopped unexpectedly");
            break;
        case HOTSPOT: if (atoi(fact("hotspot_on"))) snprintf(value, sizeof value, "On"); break;
        case SCREEN_LOCK_ROW: {
            static const char *const kinds[] = {"None", "PIN", "Password"};
            int kind = screen_lock_kind();
            snprintf(value, sizeof value, "%s", kind >= 0 && kind <= 2 ? kinds[kind] : "");
            break;
        }
        case SIM_LOCK_SWITCH: {     /* the state read back from the SIM; why it cannot be changed when it cannot */
            enabled = sim_lock_settings_state() == 1;
            const char *state = service();
            if (sim_lock_settings_busy()) snprintf(value, sizeof value, "Updating");
            else if (!strcmp(state, "No SIM") || !strcmp(state, "SIM locked")) snprintf(value, sizeof value, "%s", state);
            else if (sim_lock_settings_state() < 0) snprintf(value, sizeof value, "Unavailable");
            break;
        }
        case MOBILE: {     /* no carrier beside airplane mode */
            const char *state = service();
            if (strcmp(state, "Airplane mode")) snprintf(value, sizeof value, "%s / %s", fact("carrier"), state);
            else snprintf(value, sizeof value, "%s", state);
            break;
        }
        default: break;
        }
        if (!facts_loaded && (r->action == NETWORK || r->action == DEVICES || r->action == STORAGE || r->action == WIFI || r->action == BT))
            snprintf(value, sizeof value, "Updating");
        if (r->action) lv_label_set_text(r->summary, value);
        else if (r->fact_key) {
            if (r->fact_key[0] == '=') lv_label_set_text(r->summary, r->fact_key + 1);     /* always the same */
            else if (!strcmp(r->fact_key, ":service")) lv_label_set_text(r->summary, service());
            else if (!strcmp(r->fact_key, ":battery")) {
                int capacity=plat_battery();
                if(capacity<0)lv_label_set_text(r->summary,"Unavailable");
                else lv_label_set_text_fmt(r->summary,"%d%%",capacity);
            }
            else if (!strcmp(r->fact_key, ":charging")) lv_label_set_text(r->summary, plat_battery_status());
            else if (r->fact_key[0] == ':' && identity_fact(r->fact_key + 1)) {     /* stock's words when there is none */
                const struct identity_fact *fact = identity_fact(r->fact_key + 1);
                lv_label_set_text(r->summary, !fact->answered ? "" : fact->value[0] ? fact->value : fact->none ? fact->none : "");
                lv_obj_update_flag(r->button, LV_OBJ_FLAG_HIDDEN, fact->absent || (!fact->none && !fact->value[0]));
            }
            else if (r->fact_key[0] == '?') {       /* a fact the page must answer for: stock's word when there is none */
                const char *value = fact(r->fact_key + 1);
                lv_label_set_text(r->summary, value[0] || !facts_loaded ? value : "Unavailable");
            }
            else lv_label_set_text(r->summary, fact(r->fact_key));
        }
        bool summary=lv_label_get_text(r->summary)[0]!=0;
        if(summary)lv_obj_remove_flag(r->summary,LV_OBJ_FLAG_HIDDEN);
        else lv_obj_add_flag(r->summary,LV_OBJ_FLAG_HIDDEN);
        if (r->action || r->setting) lv_obj_set_height(r->button,summary?56:44);   /* information rows size to their value */
        if (c->page == page_top() && lv_group_get_focused(c->page->group) == r->button)
            c->page->sk_mid = !available ? "" : r->toggle ? "Change" : "Open";
        if (r->toggle) { if (enabled) lv_obj_add_state(r->toggle, LV_STATE_CHECKED); else lv_obj_remove_state(r->toggle, LV_STATE_CHECKED); }
    }
    calling_page_refresh();
    page_refresh_softkeys();
}
/* The main list: its own rows, or while digits are typed every row of Settings they fit, each with its page */
static void root_rows(page_t *p)
{
    struct settings_page *c = p->ctx; const struct entry *kept = NULL;
    lv_obj_t *focus = lv_group_get_focused(p->group), *same = NULL;
    for (unsigned i = 0; i < c->count; i++) if (c->rows[i].button == focus) kept = c->rows[i].entry;
    c->count = 0; lv_obj_clean(p->list);
    for (const struct entry *e = entries; e < entries + ENTRIES; e++) {
        if (p->search[0] ? e->section == MESSAGING || !page_search_matches(e->title, p->search) : e->section != ROOT) continue;
        if (!offered(e)) continue;
        row(c, e, e->section != ROOT);
        if (e == kept) same = c->rows[c->count - 1].button;
    }
    if (same) lv_group_focus_obj(same);
    refresh();
    page_search_refresh(p);
}
static void open_section(int section)
{
    unsigned room = 0;
    for (unsigned i = 0; i < ENTRIES; i++) room += section == ROOT || entries[i].section == section;
    if (section < 0 || section > HD_CALLING) return;
    struct settings_page *c = new_page(page_name(section), section != HD_CALLING, room); if (!c) return;
    page_t *p = c->page;
    c->needs_facts = section == ROOT || section == NETWORK || section == DEVICES || section == SHARING ||
                     section == SECURITY || section == SYSTEM || section == STORAGE || section == MOBILE ||
                     section == HARDWARE_INFO || section == SOFTWARE_INFO;
    if (section == ROOT) { p->on_search = root_rows; root_rows(p); }
    else if (section == HD_CALLING) {
        struct flip_calling chosen = flip_calling_load(settings_directory());
        page_controls(p, true); p->searchable = false;
        for (const struct entry *e = entries; e < entries + ENTRIES; e++) if (e->section == section) {
            if (e->action) row(c, e, false);
            else if (!calling_roaming) calling_roaming = calling_choice(p, e->title, "WiFi while Roaming\nCellular while Roaming", chosen.roaming);
            else calling_connection = calling_choice(p, e->title, "WiFi Only\nCellular Only", chosen.connection);
        }
        calling_page_refresh();
    } else for (const struct entry *e = entries; e < entries + ENTRIES; e++) if (e->section == section && offered(e)) row(c, e, false);
    switch (section) {
    case SIM_LOCK: sim_lock_settings_query(); break;
    case ABOUT: identity_ask(IDENTITY_NUMBER); break;
    case STATUS_INFO: case SOFTWARE_INFO: identity_ask(IDENTITY_STATUS); break;
    case ELABEL: {
        identity_ask(IDENTITY_LABEL);
        /* under the rows, stock's two pictograms (the hearing warning, the crossed-out bin), extracted from this phone's
         * own firmware at build time (tools/extract-regulatory.py); absent there, nothing stands in for them */
        const char *directory = getenv("FLIP_REGULATORY");
        for (unsigned i = 0; i < 2; i++) {
            char path[512];
            snprintf(path, sizeof path, "%s/%s.bgra", directory ? directory : "/opt/android/media/regulatory", i ? "trash_can" : "audio_warning");
            page_mark(p->list, path, 48);
        }
        p->sk_mid = "OK"; p->on_key = elabel_key; break; }
    default: break;
    }
    if (c->needs_facts) next_collect = 0;
    settings_tick();
}
void settings_open(void) { open_section(ROOT); }
void settings_open_battery(void) { open_section(BATTERY); }
void settings_open_elabel(void) { open_section(ELABEL); }
void settings_open_messaging(void) { open_section(MESSAGING); }
void settings_open_time(void) { open_section(DATETIME); }
void settings_tick(void)
{
    for (struct settings_page *c = pages; c; c = c->next) if (page_top() == c->page) {
        refresh();
        if (c->needs_facts && plat_screen_on() && plat_now_ms() >= next_collect) collect();
        break;
    }
}
