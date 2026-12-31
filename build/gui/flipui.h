/* flip-ui: keypad-driven LVGL GUI for the TCL flip (MT6739, 240x320 + 128x128 outer).
 *
 * platform.c  framebuffers (fb0 main, fb1 outer), evdev keys, backlight, lid,
 *             async shell jobs, test hooks (fake fb, key script, mocks)
 * shell.c     page stack, status bar, soft-key bar, key dispatch, multi-tap text input
 * apps.c      idle screen, app grid and the apps
 */
#ifndef FLIPUI_H
#define FLIPUI_H
#include <stddef.h>
#include <stdbool.h>
#include <stdint.h>
#include <sys/types.h>
#include <time.h>
#include "job_completion.h"
#include "../../tools/ux/links/links.h"
#include "lvgl/lvgl.h"
LV_FONT_DECLARE(flip_font_roboto_14);
LV_FONT_DECLARE(flip_font_symbols_22);
LV_IMAGE_DECLARE(stock_shortcut_icon);
LV_IMAGE_DECLARE(stock_airplane_icon);
LV_IMAGE_DECLARE(stock_hotspot_icon);      /* Wi-Fi hotspot on (stat_sys_hotspot) */
LV_IMAGE_DECLARE(stock_ringer_vibrate_icon);   /* ringer mode Vibrate (stat_sys_ringer_vibrate) */
LV_IMAGE_DECLARE(stock_ringer_silent_icon);    /* ringer mode Silent (stat_sys_ringer_silent) */
LV_IMAGE_DECLARE(stock_volume_vibrate_icon);   /* the volume panel in Vibrate (vibrate_only, 50x50) */
LV_IMAGE_DECLARE(stock_volume_silent_icon);    /* the volume panel in Silent (silent, 50x50) */
LV_IMAGE_DECLARE(stock_headset_icon);      /* headphones (no microphone) */
LV_IMAGE_DECLARE(stock_headset_mic_icon);  /* headset with its microphone */
LV_IMAGE_DECLARE(stock_voicemail_icon);      /* voicemail waiting (framework stat_notify_voicemail) */

#define SCR_W 240
#define SCR_H 320
#define STATUS_H 18              /* the status bar on top, the softkeys at the bottom */
#define SOFT_H 30
#define OUT_W 128
#define OUT_H 128

/* One owner-selected accent for both displays and every primary action; on a light surface, the readable blue of
 * the same family (Light's primary). */
#define FLIP_ACCENT_HEX 0x88b4ff
#define FLIP_ACCENT_LIGHT_HEX 0x0057b8

/* Linux key codes used by the phone (see docs / stock .kl files) */
#define K_SOFT_LEFT  139   /* KEY_MENU */
#define K_SOFT_RIGHT 48    /* KEY_B */
#define K_OK         28    /* KEY_ENTER */
#define K_BACK       158
#define K_UP         103
#define K_DOWN       108
#define K_LEFT       105
#define K_RIGHT      106
#define K_CALL       231   /* KEY_SEND */
#define K_MESSAGES   30    /* KEY_A */
#define K_CONTACTS   138   /* KEY_HELP */
#define K_STAR       522
#define K_POUND      523
#define K_VOLUP      115
#define K_VOLDOWN    114
#define K_POWER      116
#define K_CAMERA     212
#define K_MAIL       155   /* KEY_MAIL: the Vortex V3 key below Back */
#define K_BROWSER    150   /* KEY_WWW: the Vortex V3 key below SOS */
#define K_RINGER     183   /* KEY_F13: the Vortex V3 side button, Ring -> Vibrate -> Silent */
#define K_LID        252
#define K_HEADSET_HOOK 164  /* KEY_PLAYPAUSE: the headset button (MT6357 accdet MD_KEY) */
#define K_1          2     /* KEY_1 .. KEY_9 = 2..10, KEY_0 = 11 */
#define K_0          11

/* ---- sim_lock.c: SIM PIN / PUK (unlock screen; Settings > Security > SIM card lock) ---- */
void sim_lock_tick(void);                   /* apps_tick: follows the SIM state; shows and removes the unlock screen */
void sim_lock_after_unlock(void (*open)(bool open, unsigned tag), unsigned tag);   /* a notice chosen while locked: opened once unlocked */
bool lock_hides_notifications(void);        /* locked, "Notifications on lock screen" off: no notice, card or count */
bool lock_hides_content(void);              /* locked, "Sensitive notifications" off: no sender or text */
void sim_lock_home(void);                   /* after End took the stack home: the unlock screen comes back */
bool sim_lock_restricted(void);             /* the keyguard is up (SIM PIN/PUK or the phone lock): emergency calls only */
int screen_lock_kind(void);                 /* the phone lock: 0 none, 1 PIN, 2 password, -1 not known yet */
void screen_lock_settings_open(void);       /* Settings > Security > Screen lock: None, PIN, Password, then its codes */
bool sim_lock_unusable(void);               /* no PUK attempts left: the SIM is permanently disabled */
void sim_lock_settings_query(void);         /* read the lock back from the SIM (AT+FLIPPINLOCK?) */
int sim_lock_settings_state(void);          /* 1 locked, 0 not, -1 not known (no ready SIM, or the SIM did not say) */
bool sim_lock_settings_busy(void);          /* a query or a code is with the adapter */
void sim_lock_settings_toggle(void);        /* asks for the PIN, then turns the lock the other way */
void sim_lock_settings_change(void);        /* old PIN, new PIN, confirmation */

/* ---- platform.c ---- */
void plat_init(void);
long long plat_now_ms(void);
bool plat_poll(int timeout_ms);              /* evdev + jobs; calls shell_key(); < 0 waits for an event; true if one happened */
bool plat_outer_on(void);
bool plat_events_watched(void);              /* radio, battery and clock changes wake the loop */
long long plat_wall_minute(void);            /* time(NULL) / 60 */
long long plat_ms_to_next_minute(void);
bool plat_time_zone(char *out, size_t size);  /* tz database name of the zone in use, "" if none */
bool plat_zone_offset(const char *zone, time_t when, long *offset);   /* seconds east of UTC */
void plat_backlight(bool on);
int plat_backlight_levels(void);             /* the main backlight's own levels; 0: the raw 0..255 of a stock kernel */
bool plat_screen_on(void);
unsigned plat_screen_offs(void);          /* how many times the main display went dark: a dark spell is never missed */
void plat_draw_lit(void);                     /* only lit displays are drawn; call before lv_timer_handler */
void plat_watch_wifi(void (*changed)(bool connected));
/* Read once when attaching, then on every append; the directory is watched while the file is absent. */
void plat_watch_modem_events(const char *path, void (*changed)(void));
bool plat_lid_closed(void);
unsigned plat_switches(void);               /* EV_SW bits (bit N = switch N) of the input devices at start */
const char *plat_modem_status_path(void);
/* The radio backend's published state, only while the process that wrote it is a running flip-rild or flip-modemd.
 * sim: -1 unknown (no backend), 0 absent, 1 ready, 2 asks for a code (PIN, PUK or a network lock). */
struct plat_modem { long pid; int sim, registration, rat, rssi, level; bool legacy; };
bool plat_modem_status(struct plat_modem *modem);   /* false: no live backend (sim -1, registration -1, rssi 99) */
void plat_set_lid(bool closed);
void plat_shutdown(void);
void plat_outer(bool on);                    /* outer display backlight */
void plat_vibrate(unsigned milliseconds);
void plat_keep_awake(bool awake);            /* "flip-alarm" wake lock: an alarm rings with both displays off */
void plat_watch_time_zone(void (*changed)(void));   /* after the zone file was reloaded */
bool plat_audio_control(const char *command);
lv_display_t *plat_main_display(void);
lv_display_t *plat_outer_display(void);      /* NULL if no fb1 */
int plat_battery(void);
const char *plat_battery_status(void);
int plat_charger_online(void);
extern int plat_exit_code;                   /* main loop exits when >= 0 */
extern long long plat_quit_at;               /* test hook: exit at this time */

typedef void (*job_cb)(int status, const char *output, void *user);
void job_run_argv(const char *const argv[], job_cb cb, void *user, bool finish_on_home); /* exact arguments */
/* Global query intent, not a no-write promise: one reserved slot, no page/user cancellation; survives Home, terminates at UI exit without confirming backend mutations. */
void job_run_argv_global_read(const char *const argv[],job_cb cb,void *user);
void job_run_argv_progress(const char *const argv[], job_cb cb, job_cb progress, void *user, bool finish_on_home);
void job_run_argv_input(const char *const argv[],const void *input,size_t size,job_cb cb,void *user,bool finish_on_home); /* copies <=4096 bytes to stdin before returning; never logged */
bool plat_device_flag(const char *key);
bool plat_device_known(const char *key);     /* the radio side publishes it on this phone (0 or 1) */
bool plat_file_exists(const char *variable, const char *directory, const char *name);   /* in the folder VARIABLE of the environment names, else DIRECTORY */
long long plat_device_number(const char *key);       /* a number the radio adapter publishes there, else 0 */
bool plat_wifi_address(char *out, size_t size);   /* the phone's own IPv4 address on Wi-Fi; false when it has none */
int plat_wifi_rssi(void);                         /* Wi-Fi signal in dBm; 0 when not known */
int plat_serving_mcc(void);                  /* the serving network's country code (the radio publishes it); 0 unknown */
const char *caller_place(const char *number);   /* "New York, NY" for a number of a place it knows; else NULL (place.c) */
bool plat_write_file(const char *path,const char *text); /* true if published; failures/uncertain final sync are visible */
bool plat_write_file_group(const char *path,const char *text,gid_t group); /* the same, 0640 for GROUP to read */
int job_running(void);
bool job_output_line(const char *output, const char *line);   /* LINE is one whole line of a job's OUTPUT */
typedef void (*plat_fd_cb)(int fd,short events,void *user);
typedef void (*plat_child_cb)(int status,void *user);
bool plat_watch_fd(int fd,plat_fd_cb callback,void *user);
/* A deadline that wakes the phone from suspend: a timerfd on ALARM_CLOCK (an _ALARM clock), or on PLAIN_CLOCK without
 * CAP_WAKE_ALARM (*NO_WAKE: that errno), watched through an epoll set with EPOLLWAKEUP, so the kernel keeps the phone
 * awake from the wake until FIRED (given the timerfd) has run. Returns the timerfd to arm (-1: none); *WATCHED false:
 * not watched, the caller looks each second instead. Two at most (Clock's alarms and its timer). */
int plat_wake_timer(clockid_t alarm_clock, clockid_t plain_clock, plat_fd_cb fired, void *user, int *no_wake, bool *watched);
bool plat_watch_fd_events(int fd,short events,plat_fd_cb callback,void *user); /* e.g. POLLPRI: /proc/self/mountinfo */
void plat_unwatch_fd(int fd);
/* A socket (SOCK_SEQPACKET) of the interface's own in /run/flip-ui, for the phone's programs that run as its user:
 * ARRIVING takes each connection with plat_accept_own (-1: none, or another user's). TEST_PATH: where it is under FLIPUI_MOCK. */
void plat_listen(const char *name, const char *test_path, plat_fd_cb arriving);
int plat_accept_own(int listener);
bool plat_read_texts(const int *connection, void (*said)(char *text));     /* what came on it, while SAID keeps it open; false: the other end left */
bool plat_watch_child(int pid,plat_child_cb callback,void *user);
int job_cancel_all(void); /* page jobs: returns must-finish submissions; global reads survive without counting as page work */
void job_cancel_user(void *user); /* targeted cancellation, completes callbacks */
int job_completion_in_front(void); /* inside a job's completion: 1 if the page in front when it started still is, else 0; -1 outside */
/* Audio controls never wait on this thread. plat_audio_control sends an unscoped command and returns true once it
 * is sent. A session control is sent the same way and its reply comes back as a job completion (cb may be NULL;
 * job_cancel_user(user) drops it with status 130); plat_audio_reply reads that completion. */
enum plat_audio_reply { PLAT_AUDIO_ERR = 0, PLAT_AUDIO_OK = 1, PLAT_AUDIO_STALE = 2 };
void plat_audio_control_session(const char *token, const char *command, job_cb cb, void *user);
bool plat_audio_query(const char *command, job_cb cb, void *user);   /* one unscoped request; cb gets the reply */
enum plat_audio_reply plat_audio_reply(int status, const char *output);
int plat_audio_stream(unsigned rate, unsigned channels);   /* the audio service's stream, just asked for (S16; it says READY), or -1 */
bool plat_random_token(char out[33]);         /* 32 lowercase hex characters from the kernel; false: none */

typedef void (*media_pick_cb)(const char *path, void *user);
void media_pick(const char *kind, media_pick_cb selected, void *user);
void media_view(const char *path, const char *name);
void media_view_stored(const char *path, const char *name);   /* a file in storage: Options, not Save */
void media_view_collection(const char *path,const char *name,const char *order);
struct media_photo {const char *path,*name;};
void media_view_photos(const struct media_photo *photos,unsigned count,unsigned selected);
void media_view_message(const char *path,const char *name,const char *id);
void media_voice(media_pick_cb selected, void *user);
void media_recorder(void);                  /* the Recorder app: the same recorder, recordings kept in Recordings */
void files_open_folder(const char *name);   /* Files on one folder of phone storage (made if missing) */
void media_interrupt(void);
void media_headset_changed(int jack);       /* unplugged (0): playing sound is shown paused, an inline clip stops */
bool media_button(void);                    /* the headset button: play/pause the viewer on top; false: none */
/* Inline audio: one clip at a time, played where it is shown (a chat bubble, a list row). The callback reports
 * state 0 stopped, 1 preparing, 2 playing, with position and length in ms; toggling the playing clip stops it. */
typedef void (*media_inline_cb)(void *user, int state, unsigned elapsed_ms, unsigned duration_ms);
void media_inline_toggle(const char *path, media_inline_cb changed, void *user);
void media_inline_stop(void);
const char *media_inline_path(void);        /* clip being prepared or played, or "" */
#define INLINE_PHOTO_SIDE 140u
lv_obj_t *inline_photo(lv_obj_t *parent, const char *path);
/* A picture of side x side (at most INLINE_PHOTO_SIDE) drawn in place from the shared thumbnail worker and cache:
 * an image file, or the picture a song holds. `symbol` (in `font`, NULL: the body font) on the tile until it comes,
 * and for good when it cannot be made or path is NULL. inline_photos_load() asks for the visible ones. */
lv_obj_t *inline_picture(lv_obj_t *parent, const char *path, unsigned side, const char *symbol, const lv_font_t *font);
/* A video's first frame (the same worker) with a play mark over it; the mark alone until, or unless, it comes. */
lv_obj_t *inline_video(lv_obj_t *parent, const char *path);
/* Asks for the visible pictures. list: the conversation or list just laid out or scrolled (fitted if a short
 * conversation; its pictures out of sight give their pixels back past a bound), or NULL. */
void inline_photos_load(lv_obj_t *list);
/* The thumbnail cache Gallery and inline photos share: a token (the fixture's under mocks) and its directory; its
 * thumbnail files removed (and the directory with remove); one thumbnail of side x side read into image (pixels
 * returned, the caller frees them) if it is a thumbnail file of that directory, else NULL. */
bool media_cache_open(char token[33], char *directory, size_t size);
void media_cache_clean(const char *directory, bool remove);
unsigned char *media_thumb_read(const char *directory, const char *path, unsigned side, lv_image_dsc_t *image);
unsigned char *media_raw_read(const char *path, unsigned side, lv_image_dsc_t *image);   /* square BGRA, or NULL */
void inline_media_suspend(void);
unsigned inline_media_live(void);
size_t inline_media_kept(void);            /* bytes of decoded pictures held now (tests) */
lv_obj_t *inline_audio_line(lv_obj_t *parent, const char *path, void (*changed)(void *), void *user);
bool inline_audio_active(const lv_obj_t *label);
void inline_audio_toggle(lv_obj_t *label);
/* What such a line says of a clip in a media_inline_cb state; idle: its text while it does not play */
void inline_audio_text(lv_obj_t *label, int state, unsigned elapsed_ms, unsigned duration_ms, const char *idle);
/* A program that owns a picture (Camera, the browser), run as root or its own user by flip-hookd (HANDED) or here: a
 * SOCK_SEQPACKET socket and a memfd of BYTES are its descriptors 3 and 4. Its process, or -1; *control, *memory and
 * *shared (read-only) are the caller's to close either way (-1, -1 and NULL or MAP_FAILED when not made). */
int plat_owner_start(const char *path, char *const argv[], bool handed, size_t bytes, int *control, int *memory, void **shared);
void camera_open(void);
void web_open(void);                        /* the browser (web.c) */
void web_view(const char *address);     /* its page: on ADDRESS (or words to search for), or as it was (NULL) */
bool web_shows(const char *name);           /* a file of this name is one the browser shows, and there is a browser */
void web_file(const char *path, const char *name);           /* its page, on a copy of this file */
void web_display(bool lit);                 /* the main display went on or dark */
void web_call(void);                        /* a call begins */
struct web_media { int state; bool next, previous; char title[160], by[120]; };      /* state: enum fweb_media */
const struct web_media *web_media(void);    /* what a page plays or holds paused; NULL: nothing */
void web_media_do(int what);                /* enum fweb_media_do */
void web_media_silence(bool active);        /* a call, an alarm or an alert sounds: it is paused, and goes on after */
void camera_recover(void);
void camera_interrupt(void);
bool camera_lid(bool closed);                /* the camera in use goes on where it can be seen; true: camera_carry_on() is due */
void camera_carry_on(void);                  /* the outer display's view, in the Camera app: once unlocked, if locked */
bool camera_foreground(void);
void camera_outer_toggle(void);            /* the lid is closed: the camera on the outer display, or away from it */
bool camera_outer_open(void);
void camera_outer_shoot(void);
bool camera_outer_draw(void);
void gallery_open(void);
void gallery_lid(bool closed);
void media_view_gallery(const char *path);
/* Favourites (stock JrdGallery): whether a photo is one (the list flip-media keeps), and the Options entry that
 * marks or removes it (user: the photo's path, as page_options_file gives it). */
bool media_favourite(const char *path);
struct page_option media_favourite_option(const char *path);
void gallery_favourites_changed(void);   /* a favourite was marked or removed: a favourites view reloads */
#define FLIP_SYMBOL_CAMERA "\001camera"
#define FLIP_SYMBOL_PERSON "\001person"
#define FLIP_SYMBOL_MIC "\001mic"
#define FLIP_SYMBOL_RADIO "\001radio"
#define FLIP_SYMBOL_GLOBE "\001globe"
#define FLIP_SYMBOL_VOICEMAIL "\001voicemail"
bool page_symbol_drawn(const char *symbol);            /* one of these, not a character of a font */
void page_drawn_icon(lv_obj_t *parent,const char *symbol,unsigned size);   /* size: its height; 0: as in a list row */
void camera_icon(lv_obj_t *parent,unsigned size);      /* drawn icons, ui_components.c: size is the height */
void person_icon(lv_obj_t *parent,unsigned size);
void mic_icon(lv_obj_t *parent,unsigned size);
void microphone_icon(lv_obj_t *parent);               /* 64 x 72 */
void media_display_name(const char *name, char *out, unsigned size);
void files_open(void);
void files_pick_contacts(void);
void file_open(const char *path);
void file_size_text(char *out, size_t room, long long bytes);
void file_open_named(const char *path, const char *name);
/* File actions, the same in Files and Gallery: Details page; Delete after the shared confirmation. Both act
 * only on a regular file inside a storage root, and only if it is still the file the user chose. */
void file_details(const char *path);
/* The same page with rows of its own first (label, value pairs): a song's title, artist, album and length. */
void file_details_with(const char *path, const char *const *rows, unsigned pairs);
void file_delete(const char *path, const char *question, const char *what);   /* what: shown in the dialog; NULL = the file name */
void file_delete_after(const char *path,const char *question,const char *what,void (*deleted)(void)); /* only after actual deletion */
/* several (a select mode's Delete): "N files", each re-checked as a single delete; deleted() after any went */
void file_delete_many(const char *const *paths,unsigned n,const char *question,const char *one,const char *many,void (*deleted)(void));
/* a select mode's Delete and Share: CHOSEN fills the ticked paths (at most PAGE_PICKS) and says when none is */
void file_selection_delete(unsigned (*chosen)(const char **paths),const char *question,const char *one,const char *many,void (*deleted)(void));
void file_selection_share(unsigned (*chosen)(const char **paths));
/* The shared Rename page for a file (the extension is kept); renamed(new path) after the rename succeeded. */
void file_rename_after(const char *path,void (*renamed)(const char *path));
/* A name typed on its own page: `title`, one "Name" field holding `initial`, centre Save, right Back (Erase while
 * typing). Save trims spaces and refuses an empty name, one over 200 bytes, one starting with "." or holding "/"
 * ("Invalid name"); else save(user, name) runs, and closes the page (page_pop) when it is done with it. The page owns
 * `user` and calls release(user) when it closes. */
void page_name_entry(const char *title,const char *initial,void (*save)(void *user,const char *name),void *user,void (*release)(void *user));
/* The same page for any other line: its field's placeholder, the centre key's word, at most `max` characters (0: 100),
 * address: typing starts with small letters, not with words. done(user, text) gets it without the spaces around it,
 * never empty, and closes the page. */
struct page_entry { const char *title, *placeholder, *verb, *initial; unsigned max; bool address, secret, numeric; };
void page_text_entry(const struct page_entry *entry,void (*done)(void *user,const char *text),void *user,void (*release)(void *user));
/* The same for an address: small letters first. */
void page_address_entry(const char *title,const char *placeholder,const char *verb,const char *initial,unsigned max,void (*done)(void *user,const char *text));
void contacts_open(void);
void contacts_new_number(const char *number);   /* the contact editor, a new contact holding NUMBER */
void apps_message_number(const char *number);    /* a new message to NUMBER, in its conversation's draft */
void contacts_speed_settings(void);
void call_filter_open(void);               /* Settings > Calls > Blocked calls (call_filter.c) */
bool call_filter_blocked(const char *number);
bool call_filter_block(const char *number, bool on);     /* says itself how it went */
void answer_options_open(void);             /* these three: Settings > Calls (call_settings.c) */
void call_forwarding_open(void);
void call_waiting_open(void);
bool carrier_config_bool(const char *key);  /* the carrier's stock CarrierConfig boolean; true when absent */
bool files_any_extension(const char *name, const char *const *list);   /* one of LIST, which ends with NULL */
bool files_is_audio(const char *name);      /* an audio file, by its name (files.c) */
bool contacts_speed_hold(int slot, char *number, size_t size);
/* Service page (carrier service codes): docs/ui/service-codes.md. */
void service_open(const char *code);         /* send this code and show the exchange with the network */
void service_event(const char *event);       /* one modem event line; acts on "+FLIPUSSD: <type>,<bytes>" only */
void alerts_open(void);
void alerts_refresh(void);
void alerts_clear(void);
void alerts_ack_visible(void);
void alerts_tick(void);
unsigned alerts_unread(void);
const char *alerts_outer_title(void);
bool apps_call_in_progress(void);
void apps_notifications_changed(void);
unsigned apps_notifications_count(void);
void contacts_import(const char *path);
const char *contacts_name(const char *number);
/* Changes whenever the contacts may have (a save, a delete, an import, the store read again): a list that names
 * people keeps the value it was built at and builds itself anew when it is shown again under another. */
unsigned contacts_revision(void);
/* Smart dial (stock Dialer's dialpad search): the contacts for the digits typed on the keypad, best first: a name
 * the digits spell, initials, then a number that holds them. Only contacts that have a number. Returns how many. */
struct dial_match { char name[64], number[48]; };
unsigned contacts_dial_matches(const char *digits, struct dial_match *out, unsigned max);
bool contacts_call_screened(const char *number);
lv_obj_t *contacts_photo(lv_obj_t *parent, const char *number);   /* the caller's contact photo, or NULL */
void contacts_photo_choose(void *path);
void calculator_open(void);                                       /* the stock Calculator (docs/ui/calculator.md) */
void note_open(void);                                             /* the stock Note (docs/ui/note.md) */                           /* Gallery "Set as contact photo": pick the contact */   /* stock "Route to voicemail": the call screen stays down */
void apps_dial_number(const char *number);
/* Share: the one entry point for every app (photo, video, voice note, file; message text). Files ask where to, a
 * message or a Bluetooth device, on a phone that can send over Bluetooth; text goes into a message. */
/* The ringer mode, stock AudioManager's numbers as stored in /etc/flip/ringer_mode (docs/ui/sound-profile.md): only
 * Normal sounds; Vibrate vibrates whatever the switches say; Silent does neither. Alarms and emergency alerts keep
 * their own rules. A missing or unknown value is Normal, so nothing is ever hidden by a damaged file. */
enum { RINGER_SILENT, RINGER_VIBRATE, RINGER_NORMAL };
int apps_ringer_mode(void);
void apps_when_short(char *out, size_t size, time_t when);   /* a row's time: today's as the clock shows it, else the date */
void apps_message_alert(void);                       /* a message or a page's notification has come */
bool apps_ringer_sounds(void);                       /* a tone may play (Normal) */
bool apps_ringer_vibrates(const char *setting);      /* a vibration is due: SETTING's switch in Normal, always in Vibrate */
bool music_playing(void);                            /* music, or what a web page plays, is playing or about to */
bool music_playing_own(void);                        /* music alone */
void music_web_changed(void);                        /* what a web page plays has changed */
bool media_playing(void);                            /* a viewer's clip or an inline voice note is playing */
void apps_share_file(const char *path);
#define SHARE_MAX 8                      /* what a message holds (the composer's attachments) */
void apps_share_files(const char *const *paths,unsigned count);   /* a selection: one new message with them all */
void apps_share_text(const char *text);

/* ---- shell.c ---- */
typedef struct page page_t;
lv_obj_t *bubble_add(page_t *page, lv_obj_t *list, bool outgoing, const char *text, const char *time, lv_event_cb_t clicked, void *user);
lv_obj_t *bubble_text(lv_obj_t *bubble);          /* its message, a label */
void bubble_set_content(lv_obj_t *bubble, lv_obj_t *content, int width);
lv_obj_t *bubble_set_line(lv_obj_t *bubble, const char *symbol, const char *text);   /* content: one line */
void bubble_set_state(lv_obj_t *bubble, const char *state, const char *time, bool alert);   /* "Not sent", "Sending..." */

typedef void (*page_fn)(page_t *p);
struct page {
	char title[48];
	lv_obj_t *root;             /* content container (child of the content area) */
	lv_group_t *group;
	const char *sk_left, *sk_mid, *sk_right;
	page_fn on_left, on_right, on_destroy, on_show, on_hide;
	void (*on_key_release)(page_t *p,int code);
	bool (*on_end)(page_t *p);              /* End pressed on this page: true, it did something in place of going Home */
	bool (*on_key)(page_t *p, int code);   /* return true if consumed */
	int grid_cols;              /* >0: d-pad moves in a grid of this many columns */
	char busy_text[48];
	page_fn busy_cancel;        /* NULL: operation may commit and must finish */
	bool input_pending;         /* preserve keys while local page data loads */
	bool left_ready;            /* the left softkey needs none of that data: shown, and acting at once, while it loads */
	bool type_ready;            /* its text fields take typing while it loads; the page keeps what was typed over late data */
	lv_obj_t *list;             /* stable list identity; a search header may precede it */
	void (*on_search)(page_t *p); /* adapter for a collection larger than its visible page */
	bool search_has_matches;
	bool searchable;            /* keypad digits filter the page's list the T9 way (2 = a b c ...) */
	char search[25];            /* current query, digits */
	lv_obj_t *search_label, *search_empty;
	void *ctx;
	bool fullscreen;            /* content fills the panel, softkeys overlay its bottom edge */
	bool untitled;              /* no title bar: the content has its height (page_set_untitled) */
	bool urgent;                /* call or live emergency alert */
	bool rises;                 /* comes up from the bottom and goes down again, instead of sideways (motion.c) */
	bool warning;               /* its title bar is the alert red with a warning mark (page_title_warning) */
	bool volume_keys;           /* the volume keys go to on_key (the terminal's scrollback), not to the volume */
	char input_badge[16];       /* the title bar's input badge for a page that takes typing without a field */
	unsigned serial;            /* identity of this page for its toasts and its jobs; never reused */
};
/* Motion (motion.c). A page says before the change what moves: a part of it turns sideways like a leaf, or the
 * selection goes to another row. Page changes move by themselves. */
void motion_turn(lv_obj_t *part, bool back);
void motion_select(void);
void motion_home(void);                /* End: the page goes down, whatever it is */
/* Just before PART of a page is filled with another folder's rows: it turns as a page opened (WAY 1) or left (-1)
 * would, and WAY is 0 again; 0: the same folder, nothing turns. */
void page_way_shown(lv_obj_t *part, int *way);
int page_depth(void);
void motion_frame(const uint32_t *panel, unsigned pitch);      /* these five: platform.c, around each frame */
const uint32_t *motion_picture(const uint32_t *now, unsigned pitch);
bool motion_running(void);
void motion_stop(void);
void motion_dark(void);
void state_dump(const char *reason);       /* disabled unless explicitly configured */
void shell_init(void);
void shell_shutdown(void);
bool shell_end_pressed(void);
void shell_keep_screen_on(bool on);         /* the screen timeout waits until this is false again */
void shell_home(void);                       /* every page closes; a call goes on */
bool shell_returning_home(void);
bool shell_dark_mode(void);
void shell_set_dark_mode(bool dark);
bool shell_24_hour_time(void);
void shell_set_24_hour_time(bool enabled);
void shell_format_time(char *out, unsigned size, const struct tm *tm, bool meridiem);
page_t *page_push(const char *title);       /* empty title omits the header */
void page_title_warning(page_t *p);           /* an emergency alert's page: red title bar, a warning mark before the title */
void page_set_title(page_t *p, const char *title);   /* a title that changes while the page is shown */
void page_set_input_badge(page_t *p, const char *text);   /* the input mode badge, as a field shows it ("" hides it) */
lv_obj_t *page_canvas(page_t *page, uint32_t **pixels, int *width, int *height);   /* a drawing surface: the content area */
page_t *page_push_urgent(const char *title); /* defer outcomes from other pages during a call or live alert */
void page_pop(void);
void page_reveal(page_t *target);
page_t *page_top(void);
void page_set_softkeys(page_t *p, const char *l, const char *m, const char *r);
void page_refresh_softkeys(void);
void page_set_fullscreen(page_t *p, bool fullscreen);
void page_set_untitled(page_t *p);
void page_set_pending(page_t *p, bool pending);
void shell_clear_pending_keys(void);
lv_obj_t *page_add_focusable(page_t *p, lv_obj_t *obj);   /* add to the page group */
/* A row's own keys (list row, grid tile, bubble) on a page whose keys act on the focused row; the softkeys follow
 * the focus. options: the row's Options; the left key shows "Options" and runs it only on a row that has them, on a
 * page with no left key of its own. centre: the centre label for this row ("" if OK does nothing on it); NULL: the
 * page's. Both get `user`. No row has keys while a search matches nothing. Give keys before the page's softkeys are
 * next refreshed (page_set_softkeys after building the rows). */
struct page_row_keys { void (*options)(void *user); const char *(*centre)(void *user); };
void page_row_keys(lv_obj_t *row, const struct page_row_keys *keys, void *user);
void page_row_style(lv_obj_t *row, bool two_lines);
lv_obj_t *page_list(page_t *p);             /* scrollable vertical list filling the page */
lv_obj_t *list_item(page_t *p, lv_obj_t *list, const char *icon, const char *text,
		    lv_event_cb_t cb, void *user);
void page_row_thumbnail(lv_obj_t *row, int width, int height, uint32_t color, const uint16_t *pixels);
/* A list row's picture in place of its icon: inline_picture() of side x side, `symbol` until (or unless) it comes. */
lv_obj_t *page_row_picture(lv_obj_t *row, const char *path, unsigned side, const char *symbol);
lv_obj_t *page_row_photo(lv_obj_t *row, const char *path, unsigned side, unsigned shown, bool keep_place);   /* in a row */
lv_obj_t *page_textarea(page_t *p, lv_obj_t *parent, const char *placeholder,
			bool numeric, bool password, bool one_line);
void page_phone_input(lv_obj_t *field);
lv_obj_t *page_label(lv_obj_t *parent, const char *text, const lv_font_t *font);
/* Text roles: the only ways text differs from body text. Combine them; returns obj. On a container, its labels
 * inherit the colour. MUTED is secondary text (dates, captions); ON_BLACK is text on a picture surface (white, or
 * the role's dark-surface colour), whatever the theme; ACCENT and ALERT are the accent and the missed-call red.
 * Each colour follows the appearance and, inside a focused control, the tone of the fill it sits on. */
enum { PAGE_TEXT_CENTRED = 1, PAGE_TEXT_INSET = 2, PAGE_TEXT_MUTED = 4, PAGE_TEXT_ON_BLACK = 8, PAGE_TEXT_ACCENT = 16, PAGE_TEXT_ALERT = 32,
       PAGE_TEXT_LARGE = 64, PAGE_TEXT_END = 128 };   /* END: aligned to the right edge (a number being worked on) */   /* LARGE: the one thing a page is about (a number being dialled, a caller, a running time) */
lv_obj_t *page_text_role(lv_obj_t *obj, unsigned roles);
/* Re-reads the fill under obj's tree (shell: the old and the new control on a focus move, the focused ones on an
 * appearance change). */
void page_focus_surface(lv_obj_t *obj);
void page_inset(page_t *page);                  /* 16 px at the sides: a page of text or of controls */
void page_flush(page_t *page);                  /* no margins and no gaps: rows or a picture to the edges */
/* An app's first screen, a list, there once: brought to the front when it is open (false), else a new page in *home,
 * for the app to fill (true); closed() sets *home to NULL. */
bool page_home_open(page_t **home, const char *title, page_fn closed);
lv_obj_t *page_empty(lv_obj_t *parent, const char *text);
lv_obj_t *page_progress(lv_obj_t *parent, int maximum);
void page_progress_set(lv_obj_t *bar, int value);
/* The volume keys' panel, centred over any screen (stock's volume dialog): TITLE, LEVEL of LEVELS segments and the
 * number; or MODE (a ringer mode's word, with its stock mark) in their place. Each call shows it again for 3 s. */
void page_volume_panel(const char *title, int level, int levels, const lv_image_dsc_t *mode_mark, const char *mode);
bool page_volume_panel_shown(void);
void page_level_bar(lv_obj_t *bar, int level, int levels);     /* BAR drawn as LEVEL of LEVELS segments in its text colour, along its longer side */
const lv_obj_t *page_volume_panel_object(void);     /* for the state dump (NULL until first shown) */
page_t *page_code_dialog(const char *title, const char *peer, const char *code, int progress_max, lv_obj_t **progress_out);
lv_obj_t *page_code_input(page_t *p, const char *placeholder, unsigned max_len, bool digits_only,
			  lv_event_cb_t changed, lv_event_cb_t ready, void *user);
/* A code field becomes digits-only (max_len) or text (T9, letters): the same field, its text kept. */
void page_code_input_mode(lv_obj_t *ta, unsigned max_len, bool digits_only, bool letters_first);
void page_textarea_numeric(lv_obj_t *field, bool numeric);
void page_row_time(lv_obj_t *row, const char *time, int max_width);
void shell_battery_text(char *out, size_t size, int capacity, const char *status);
/* One 28px, 2px loading dash. Stop it whenever hidden; deleting its parent cleans up its animation. */
lv_obj_t *page_loading(lv_obj_t *parent);
void page_loading_active(lv_obj_t *loading,bool active);
/* A page that shows pictures: black behind everything, in either theme. */
void page_picture_surface(page_t *page,bool visible);
/* A picture of width x height (its source may be set later). zoom: inside a black viewport of that size that scrolls
 * (140 ms), the bitmap stretched to the picture's size, so the caller zooms by resizing the picture; the viewport is
 * lv_obj_get_parent() of the result. */
lv_obj_t *page_picture(lv_obj_t *parent, int width, int height, const lv_image_dsc_t *image, bool zoom);
lv_obj_t *page_photo(lv_obj_t *parent, const char *path, unsigned side, bool centred);   /* a square BGRA file, freed
                                       * with it (centred: in a full-width band, which is returned); NULL if none */
lv_obj_t *page_mark(lv_obj_t *parent, const char *path, unsigned side);   /* page_photo's band, the picture in the text
                                       * colour (a stock pictogram); NULL if none */
/* A text file of any length as a page of text (Files' text viewer, a licence under Legal info): at most
 * PAGE_TEXT_WINDOW bytes of it in memory and on screen at once, cut at a line's end. page_text_file_scroll moves STEP
 * pixels through it as page_scroll_step does, and past either end of the window on to the one before or after it.
 * NULL: the file is empty ("No text") or cannot be read ("Text unavailable"), said centred in PARENT. */
#define PAGE_TEXT_WINDOW 16384
lv_obj_t *page_text_file(lv_obj_t *parent, const char *path);
bool page_text_file_scroll(lv_obj_t *reader, int step);       /* false: at the file's end (or start), or NULL */
/* Options menu, the same on every screen: title "Options", centre "Select"; choosing an entry closes the
 * menu and runs it with `user`. Order by convention: act on it, Share, Edit, Details, Delete. */
struct page_option { const char *icon, *label; void (*run)(void *user); };
void page_options(const struct page_option *items, unsigned count, void *user);
/* A page key (page_fn) that opens a fixed Options list: PAGE_OPTIONS_KEY(name, {icon, label, run}, ...) */
#define PAGE_OPTIONS_KEY(name, ...) static void name(page_t *page) \
	{ (void)page; static const struct page_option items_[] = {__VA_ARGS__}; page_options(items_, sizeof items_ / sizeof *items_, NULL); }
/* Copy and Paste. The focused text field's entries, for a page that has its own Options to add them to
 * (a page whose left key is free gets "Options" with only these from the shell): Copy, its whole text (never a
 * secret field's), and Paste at the cursor while the clipboard holds text (a number field takes its dial characters,
 * nothing passes the field's limit). Returns how many were put in ITEMS (at most ROOM). */
unsigned page_field_options(struct page_option *items, unsigned room);
/* Put TEXT on the GUI's clipboard (in memory only, never logged) and say "Copied": a message's or a number's Copy. */
void page_clipboard_copy(const char *text);
/* A code (PIN, PUK, the lock screen's code, a pairing passkey) is typed, never copied or pasted: no Copy or Paste. */
void page_field_no_clipboard(lv_obj_t *field);
/* Menu owns a copy of the path through parent refresh and action dispatch; callbacks must copy for async work. */
void page_options_file(const struct page_option *items,unsigned count,const char *path);
/* The menu owns `user` until it closes and then calls release(user), after the chosen entry has run. */
void page_options_owned(const struct page_option *items,unsigned count,void *user,void (*release)(void *));
/* Each entry runs with its own users[i] (a list of choices: terminals, keys). */
void page_options_each(const struct page_option *items,unsigned count,void *const *users);
/* Symbols: stock's symbol table as a grid; OK calls chosen(the symbol as UTF-8, user) once the table has closed.
 * newline: offer the new line (multi-line fields, the terminal). The same for every text field and the Terminal. */
void page_symbols(bool newline, void (*chosen)(const char *text, void *user), void *user);
/* Confirmation, the same everywhere: the question is the title, the thing concerned is centred, the verb is
 * on the left key and Cancel on the right; OK does nothing, so a destructive action is never one press away. */
/* Columns of choices side by side (a time, a duration, a date). Up/Down change the focused column, Left/Right move
 * between columns, digits type the number of a numeric column (then the next column); OK calls `chosen`. The page
 * holds only the columns and its keys are theirs (on_key); `separator` stands between two numeric columns. */
struct page_column { const char *options; bool numeric; unsigned selected; };
void page_columns(page_t *p, const struct page_column *columns, unsigned count, const char *separator, page_fn chosen);
unsigned page_columns_selected(page_t *p, unsigned column);
/* page_columns_changed: called after any column changes (a date's day column follows its month);
 * page_columns_options: new options for a column, its choice kept or moved to the last one. */
void page_columns_changed(page_t *p, page_fn changed);
void page_columns_options(page_t *p, unsigned column, const char *options);
/* Sound list, the same for every sound setting: the chosen one is ticked; the left key plays (Play/Stop) the
 * focused sound, if it has a file; OK calls `chosen`, which returns true to close the list. Entries are copied. */
struct page_sound { const char *name, *path; };     /* path NULL: no sound (Off, Silent) */
void page_sound_picker(const char *title, const struct page_sound *sounds, unsigned count, unsigned selected,
		       bool (*chosen)(unsigned index, void *user), void *user);
bool sound_notify(const char *path);         /* a short sound that interrupts nothing; false: not played */
/* page_sound_more, right after page_sound_picker: OK's word for a sound, and a last row, "Add sound". It makes a sound of a
 * file the person picks; the list, if it is still there, then closes and ADDED gets the new sound's number.
 * page_sound_close: closes the list whose row was last chosen; false when it is no longer in front. */
void page_sound_more(const char *select, void (*added)(int number, void *user));
bool page_sound_close(void);
/* tones.c: ringtones by number (what every setting stores): 1 to FLIP_TONES shipped, TONE_ADDED to TONE_LAST the person's */
#define FLIP_TONES 3
enum { TONE_ADDED = 10, TONE_LAST = 32, TONES_MAX = FLIP_TONES + TONE_LAST - TONE_ADDED + 1, TONE_NAME = 48 };
bool tone_get(int number, bool brief, char *path, size_t path_size, char *name, size_t name_size);
int tone_or(int number, int otherwise);      /* NUMBER while it is 0 (Off) or a sound that is there */
int tone_of(const char *path);               /* the number of a ringtone's file, removed or not; 0: another file */
unsigned tone_rows(struct page_sound *rows, int *numbers, unsigned count, int first, bool brief);
void tone_add(void (*added)(int number, void *user), void *user);
int ringtone_choice(void);
void ringtone_open(void);
void message_tone_open(void);
bool message_tone_path(char *out, size_t size); /* the chosen message tone's file; false: none */
void message_tone_label(char *out, size_t size);
void my_sounds_open(void);
void my_sounds_label(char *out, size_t size);
bool system_sound(const char *setting, const char *name);    /* played if SETTING (NULL: none) and the ringer allow */
bool system_sound_path(const char *setting, const char *name, char *out, size_t size);
bool key_tone(char symbol);                 /* the dial pad's tone; false: switched off or not asked for */
void key_sound(int code, bool handled);
void startup_sound(void);
void page_confirm_choice(const char *question,const char *what,const char *verb,void (*confirmed)(void *),void (*cancelled)(void *),void *user,bool destructive);
void page_confirm(const char *question, const char *what, const char *verb, void (*confirmed)(void *user), void *user);
lv_obj_t *page_dialog_text(page_t *p,const char *text);
void page_show_titled(page_t *p, const char *title);   /* the row or control TITLE names comes into view and takes the focus */
void page_controls(page_t *page, bool spaced);   /* layout of a page of sliders and choices */
lv_obj_t *page_slider_row(page_t *page, const char *title, int min, int max, int value, lv_event_cb_t changed, lv_obj_t **value_label);
lv_obj_t *page_choice_row(page_t *page, const char *title, const char *options, unsigned selected, lv_event_cb_t changed);
void page_choice_enable(lv_obj_t *choice, bool enabled);
lv_obj_t *page_field(page_t *page, const char *title, bool numeric, unsigned max_length, const char *text);
lv_obj_t *page_field_note(lv_obj_t *parent);   /* a short accent line under a text field, in line with its text */
/* Information row: label left, value right, one line. Details and About pages are lists of these. */
lv_obj_t *page_info(page_t *p, const char *label, const char *value);
lv_obj_t *page_info_row(lv_obj_t *parent, const char *label, const char *value);
lv_obj_t *page_setting_row(page_t *p, lv_obj_t *list, const char *icon, const char *title, bool toggle, lv_obj_t **text, lv_obj_t **summary, lv_obj_t **switch_control);
lv_obj_t *page_row_summary(lv_obj_t *row);    /* the second line of a page_setting_row or page_notice_row */
void page_summary_whole(lv_obj_t *summary);   /* the row grows with its summary instead of ending it in dots: a sentence or number the person needs whole */
void page_row_image_icon(lv_obj_t *row, const lv_image_dsc_t *image);   /* a stock picture in the text colour */
/* secured: a padlock on the signal mark (an open network has none) */
lv_obj_t *page_wifi_row(page_t *p,lv_obj_t *list,const char *name,const char *summary,int dbm,bool secured,lv_event_cb_t clicked,void *user);
/* Centred grid with fixed columns. Partial rows keep the same columns as full rows.
 * Height 0 uses the page itself. A nonzero height gives Gallery its own scroll area. */
lv_obj_t *page_grid(page_t *p, int height, int gap);
/* A running time, the one thing a page is about (Clock's Timer and Stopwatch): centred, 48 px while it fits (8
 * characters) and 28 px beyond, a muted line under it (*UNDER). page_time_face_set puts a time in it. */
lv_obj_t *page_time_face(page_t *p, lv_obj_t **under);
void page_time_face_set(lv_obj_t *time, const char *text);
/* Tabs: an app's sibling pages (Clock: Alarm, Timer, Stopwatch, as stock's tabs). The strip, first on the page, names
 * them with the current one in the accent; Left and Right open the one beside it in this page's place (no wrap). */
struct page_tabs { unsigned count; const char *const *names; void (*const *open)(void); };
void page_tabs_strip(page_t *p, const struct page_tabs *tabs, unsigned current);
bool page_tabs_key(const struct page_tabs *tabs, unsigned current, int code);   /* true: Left/Right taken */
/* Page dots under a paged grid (stock page_indicate): COUNT dots, the CURRENT one in the accent; none for one page */
lv_obj_t *page_dots(lv_obj_t *parent);
void page_dots_set(lv_obj_t *dots, unsigned count, unsigned current);
lv_obj_t *page_grid_paged(page_t *page, int rows, int side, lv_obj_t **dots);   /* whole rows on the OS grid, dots under them */
void page_grid_paged_remove(page_t *page, lv_obj_t *grid, lv_obj_t *dots);
/* The Menu (menu.c) and the app table it shows (apps.c) */
void menu_open(void);
unsigned apps_count(void);
bool apps_offered(unsigned app);            /* this phone has it, and Minimal mode does not take it away */
bool apps_offers(void (*open)(void));       /* the same, of the app that OPEN opens */
const char *apps_name(unsigned app);
const char *apps_icon(unsigned app);
void apps_launch(unsigned app);
void apps_open_browser(void);              /* the Browser key: nothing where the Menu does not offer it */
/* A focusable tile of `side` px. Named tiles display an icon above the name.
 * Picture tiles show `symbol` until page_grid_picture() fills *picture. */
lv_obj_t *page_grid_tile(page_t *p, lv_obj_t *grid, int side, const char *symbol, const char *name, lv_obj_t **picture);
void page_grid_picture(lv_obj_t *picture, const lv_image_dsc_t *image);
void page_grid_theme(void);
void page_components_theme(void);
void bubble_theme(void);
void inline_media_theme(void);
/* Home's clock: time and AM/PM in a row, the date below; the caller sets their texts every tick. picture: white on
 * the wallpaper (Home); otherwise the page's text colour (the ringing alarm). */
void page_clock_face(page_t *page, bool picture, lv_obj_t **time, lv_obj_t **ampm, lv_obj_t **date);
/* Type-to-search, the same on every list (set page->searchable): call after rebuilding the list's rows. */
bool page_id_valid(const char *id);
bool page_fields(char *row,char **fields,bool check_id);
/* A search that scans a long list in pages (Calls, Messages): the matches collected so far and where to read next. */
struct page_search_scan { char *rows; size_t bytes; unsigned offset, matches; };
/* The row of rows[0..count) whose widget (the member at object_offset) has the page's focus, or -1. Use the macro:
 *   struct wifi_network *row = PAGE_FOCUSED(page, c->rows, c->count, item);   (NULL when nothing listed is focused) */
/* A one-shot timer kept in *slot: any pending one is cancelled, then one is armed for ms (0 = just cancel). The
 * callback must set *slot to NULL (LVGL deletes a one-shot timer after it runs). Returns the new timer or NULL. */
lv_timer_t *timer_once(lv_timer_t **slot, uint32_t ms, lv_timer_cb_t cb, void *user);
/* One job at a time, asked again while it runs = run once more after (a refresh that must not stack or be lost).
 *   if (!job_once_start(&j)) return;   ...start the job...      in its completion: if (job_once_done(&j)) refresh(); */
struct job_once { bool running, again; };
static inline bool job_once_start(struct job_once *j) { if (j->running) { j->again = true; return false; } j->running = true; j->again = false; return true; }
static inline bool job_once_done(struct job_once *j) { bool again = j->again; j->running = j->again = false; return again; }
/* Unlink node from the singly linked list at head (a list of live pages or widgets threaded through ->next). */
#define LIST_UNLINK(head, node) do { \
	__typeof__(node) *list_cursor_ = &(head); \
	while (*list_cursor_ && *list_cursor_ != (node)) list_cursor_ = &(*list_cursor_)->next; \
	if (*list_cursor_) *list_cursor_ = (node)->next; \
} while (0)
/* One step through text longer than its page (a page of labels, an alert, a note): STEP pixels (down positive) from
 * where a scroll still running will stop, so quick presses lose nothing, and never past the text's ends. False at
 * an end: nothing moved. */
bool page_scroll_step(lv_obj_t *area, int step);
/* A large one-line field that is typed into (the dialler's number) shows its text in the size it fits in, as stock's
 * dial pad shrinks its digits: 12 characters at the large size, 17 at the middle one, more at the small one (longer
 * still scrolls there). The field keeps the height of the large size, smaller text centred in it. Call it after
 * page_text_role(field, PAGE_TEXT_LARGE). */
void page_field_fit(lv_obj_t *field);
/* A label's one line in the largest of FONTS (largest first) that fits its width; never wrapped (ui_components.c). */
void page_text_fit(lv_obj_t *label, const char *text, const lv_font_t *const *fonts, unsigned count);
/* The links in a label's text (links.h), underlined; how many (at most PAGE_LINKS_MAX), and the INDEXth. */
#define PAGE_LINKS_MAX 32
unsigned page_text_links(lv_obj_t *label);
bool page_text_link(lv_obj_t *label, unsigned index, struct span *link);
void page_text_mark(lv_obj_t *label, const struct span *chosen);   /* a stretch of it shown as chosen; NULL: none */
int page_text_top(lv_obj_t *label, size_t byte, int *x);           /* where a character stands in the label */
size_t page_text_at(lv_obj_t *label, int x, int y);                /* the character that stands there */
int page_text_line(lv_obj_t *label);                               /* from one of its rows to the next */
bool page_text_visible(lv_obj_t *label, struct span s, lv_obj_t *area, bool scroll);     /* whether S is in view in AREA; scroll: brought there */
/* links.c: what to do with a web address: open it in Browser, play it in Radio, copy or share it. */
void link_choose(const char *address);
bool link_received(const char *path, const char *name);            /* a file that is only one link: the same choice */
void text_select_open(const char *text);                           /* the page to copy a part of TEXT from */
int page_focused_row(page_t *p, const void *rows, unsigned count, size_t stride, size_t object_offset);
#define PAGE_FOCUSED(p, rows, count, member) \
	({ int focused_ = page_focused_row((p), (rows), (count), sizeof *(rows), offsetof(__typeof__(*(rows)), member)); \
	   focused_ < 0 ? NULL : &(rows)[focused_]; })
void page_search_scan_reset(struct page_search_scan *scan);                     /* a new query: forget the matches */
/* A new query on a list whose jobs belong to owner: cancel them quietly (*canceling tells the callbacks), forget the
 * matches. */
void page_search_restart(struct page_search_scan *scan, void *owner, bool *canceling);
bool page_fields_n(char *row,char **fields,int count,bool check_id);   /* COUNT tab-separated fields */
int page_search_collect(const char *digits,const char *output,struct page_search_scan *scan);
/* The same over one conversation's rows: a message matches by its text only (every row has the same peer), and its
 * "part" rows (photo, voice note) that follow it come with it. */
int page_search_collect_rows(const char *digits,const char *output,struct page_search_scan *scan,bool text_only);
bool page_search_key(page_t *p, int code);
bool page_search_matches(const char *text, const char *digits);
void page_search_refresh(page_t *p);   /* centred empty/unavailable state */
/* Keep the reader's place in a list rebuilt in place (on return from a detail, an edit or a call): note the
 * focused row before rebuilding, then focus the same row if the caller found it again (`same`), else the row
 * that took its place, at the same height in the view. index -1: no row of the list was focused. */
struct page_place { int index, offset; };
struct page_place page_place_note(page_t *p);
void page_place_restore(page_t *p, struct page_place place, lv_obj_t *same);
void page_set_opacity(void *part,int32_t opacity);
lv_obj_t *page_notice_card(lv_obj_t *parent,const char *sender,const char *preview);
lv_obj_t *page_message_row(page_t *p,lv_obj_t *list,const char *sender,const char *preview,const char *time,bool unread,const char *mark,lv_event_cb_t clicked,void *user);
/* The same row for any notification: who, what, when, an unread mark (a missed call: the phone icon). `mark` (NULL:
 * none) follows the name in the alert colour, as stock's ", Draft" on a conversation with unsent work. */
/* multi-select (Note): rows' icon place empty, a tick when selected; page_selected gives the selected row numbers
 * (among the clickable rows) and, in *rows, how many rows there are */
void page_select_mode(lv_obj_t *list, bool on, const char *icon);
bool page_select_toggle(lv_obj_t *row);
void page_select_exclude(lv_obj_t *row);       /* a row select mode leaves as it is (a folder, More, Previous) */
bool page_is_selected(lv_obj_t *row);
#define PAGE_PICKS 100
#define PAGE_PICK_ID 256                       /* an id: a thread or call id, a file name */
struct page_picks { unsigned n; char id[PAGE_PICKS][PAGE_PICK_ID]; };   /* selected rows by id, across rebuilds */
bool page_picks_has(const struct page_picks *s, const char *id);
bool page_picks_set(struct page_picks *s, const char *id, bool on);   /* false: not kept (full, or too long an id) */
bool page_pick_toggle(struct page_picks *s, lv_obj_t *row, const char *id);   /* OK on a row: its tick and its id */
/* Select all of ITEMS (rows at row_at, ids as char * at id_at), or Deselect all once all are */
void page_picks_all(struct page_picks *s, const void *items, unsigned count, size_t size, size_t row_at, size_t id_at);
#define PAGE_PICKS_ALL(s, items, count, row, id) \
	page_picks_all((s), (items), (count), sizeof *(items), offsetof(__typeof__(*(items)), row), offsetof(__typeof__(*(items)), id))
void page_select_all(lv_obj_t *list, bool on);
bool page_select_any_unselected(lv_obj_t *list);     /* a selectable row not ticked yet: Select all, else Deselect all */
/* a select mode's Options: Select all / Deselect all, then EXTRA (Share, or NULL), then Delete; each run gets USER */
void page_select_options(lv_obj_t *list, void (*all)(void *), const struct page_option *extra, void (*del)(void *), void *user);
unsigned page_selected(lv_obj_t *list, unsigned *indexes, unsigned max, unsigned *rows);
lv_obj_t *page_notice_row(page_t *p,lv_obj_t *list,const char *icon,const char *sender,const char *preview,const char *time,bool unread,const char *mark,lv_event_cb_t clicked,void *user);
/* A card in front of the ones already there (notice.c). ACTION gets TAG back, which says which one of its cards it is; the
 * same two again replace the card. False: not now (lid closed, locked, busy). */
bool shell_notice_show(const char *sender,const char *preview,void (*action)(bool open,unsigned tag),unsigned tag);
void shell_notice_hide(void);
bool shell_notice_visible(void);
void shell_notice_dismiss(void (*action)(bool open,unsigned tag),unsigned tag);   /* that card alone, if it is there */
bool shell_notice_ready(void);
bool notice_key(int code,bool repeat);          /* these three: shell.c */
void notice_tick(long long now);
const lv_obj_t *notice_front(void);
void shell_wake_for_notice(void);
void shell_outer_wake(void);               /* lid closed: the outer display again, for its own time, with nothing new to tell */
bool shell_outer_notice(void);             /* the outer display was lit by something new, not by a key or the lid */
void outer_clock(const char *time,const char *ampm,const char *date,const char *counters,const char *battery);
void outer_card(const char *glyph,const char *title,const char *subtitle,const char *time);
void outer_playing(const char *title,const char *by,const char *picture,const char *time,const char *battery, const char *marks);
void outer_volume(int level, int levels);     /* over the foot of the clock or of what plays, gone 3 s after the last change */
bool outer_volume_shown(void);
lv_obj_t *outer_view(void);                /* the outer display, empty, for a picture; NULL: there is none */
void outer_view_say(const char *text);     /* one short line over it; "": none */
void message_notifications_refresh(bool announce);
unsigned message_notifications_count(void);
int message_notifications_state(void);
const char *message_notifications_sender(void);
const char *message_notifications_preview(void);
void message_notifications_rows(page_t *page,lv_obj_t *list);
void message_notifications_clear(void);
time_t message_notifications_time(void);           /* when the newest arrived (0: none or unknown) */
bool message_notifications_unseen(void);           /* the newest arrived while the lid was closed and is still there */
void message_notifications_reveal(bool show);       /* on opening: show it on the notice (or not), then forget it */
void apps_open_conversation(const char *id,const char *peer);
bool apps_conversation_visible(const char *id);
bool alerts_foreground(void);
/* Short message at the bottom. It belongs to the page in front: it goes when another page comes to the front
 * after it was seen (Back, End, a new page), and a job's completion says it only while the page that started the
 * job is still in front. Said and navigated away in the same event, it goes with the page landed on. */
void shell_toast(const char *msg);
const char *shell_multitap_set(int key);    /* the letters of a key for multi-tap: 0-9, 10 the symbols */
/* terminal.c: the Terminal app (docs/ui/terminal.md) */
void terminal_open(void);
void terminal_close_all(void);
/* The result of an action the person committed (saved, sent, deleted, connected, or that it failed), said as or
 * after its page closed: stays across navigation for its time. Results from elsewhere are deferred on urgent pages. */
void shell_toast_outcome(const char *msg);
/* Progress belongs to a live page; only its completion/cancel callback ends it. */
void page_busy(page_t *page,const char *text,page_fn cancel);
void shell_key(int code, int value);        /* from platform */
void shell_tick(void);                      /* once per second */
void shell_set_wifi(bool connected);        /* the status bar's Wi-Fi icon */
bool shell_wifi_connected(void);
void shell_set_media_mark(bool playing);    /* the note while media plays */
/* bt_status.c: the status bar's Bluetooth icon; busy: a scan, a pairing or a file on its way */
int shell_signal_bars(const struct plat_modem *modem, bool *connected);      /* 0..4, as the status bar draws them */
enum bt_status { BT_STATUS_OFF, BT_STATUS_ON, BT_STATUS_CONNECTED, BT_STATUS_BUSY };
enum bt_status bt_status(void);
bool bt_music_there(void);                  /* a Bluetooth headset, speaker or car that plays music is connected */
/* bt_player.c: Music towards it: the song's name on its display, its buttons. bt_status.c has the bus. */
struct dbus_conn; struct dbus_msg;
void bt_player_register(struct dbus_conn *bus);              /* BlueZ is there; NULL: it left */
void bt_player_asked(const struct dbus_msg *message);        /* a method call to us */
void bt_player_changed(void);               /* what plays, or whether it does */
struct music_now { char title[256], by[256]; unsigned length_ms, position_ms; bool plays; };
bool music_now(struct music_now *now);      /* what Now playing has; false: nothing */
void music_step_to(bool plays);             /* play or pause it, whichever it is not */
int bt_battery(const char *address);         /* a connected device's, in percent; -1: it does not say */
void bt_status_tick(void);
bool bt_operation_active(void);             /* apps.c: the Bluetooth page scans or pairs */
bool bt_file_moving(void);                  /* bt_receive.c: a file is being received or sent */
/* status_icons.c: the pictures of the status bar that change, drawn again only when what they show changes */
enum { STATUS_LIT_HEX = 0xffffff, STATUS_UNLIT_HEX = 0x555555, STATUS_ICON_H = 14 };
void status_icon_voice(lv_obj_t *image, bool wifi, int quality);          /* VoWiFi: quality 0-3 lights the dot and waves; else VoLTE */
void status_icon_signal(lv_obj_t *image, int bars, bool connected, bool data_problem);     /* not connected: room for the "x" */
void status_icon_wifi(lv_obj_t *image, int quality);                     /* quality 0-3 lights the dot and arcs */
const char *settings_mobile_data_problem(void);   /* why the network refuses mobile data, "" when it does not */
void shell_switch(int code, int value);     /* from platform: EV_SW (headset jack) */
int shell_headset(void);                    /* the jack (build/tools/flip-jack.h): 0, 4 headset, 8 headphones */
const char *shell_input_mode(void);

/* Connected-call keypad: label lifetime belongs to the call page. */
void call_tones_label(lv_obj_t *label);
void call_tones_visible(bool show);
void call_tones_index(unsigned index);
void call_tones_interrupt(void);
bool call_tones_key(int code,bool pressed);
bool call_tones_send(char digit);           /* a key of a headset or a car: sent, not heard here; false: no call to send it in */

/* Home wallpaper, shared by Display and Gallery. */
void page_backdrop(lv_obj_t *container,uint32_t color,const void *image);
void wallpaper_attach(page_t *page);
void wallpaper_open(lv_event_t *event);
void wallpaper_photo(void *path);

/* ---- settings.c ---- */
void settings_open(void);
void settings_sweep(void);     /* at start: the staging files of interrupted settings writes removed */
void hotspot_open(void);                    /* Settings > Network > Hotspot (hotspot.c) */
void hotspot_tick(void);                    /* once a second: the notice when the hotspot turned itself off */
void settings_open_battery(void);
void settings_open_elabel(void);     /* stock's E-Label (*#07#, About phone > E-Label) */
void settings_open_messaging(void);         /* Messages > Options > Settings: Auto-retrieve, Roaming auto-retrieve */
void settings_open_time(void);
void settings_tick(void);
const char *settings_directory(void);
int settings_read_int(const char *name, int fallback);
bool settings_write_int(const char *name, int value);
bool settings_write_text(const char *name, const char *text);    /* atomic, 0600, failures said */
bool settings_path(const char *name, char *out, size_t size);
void apps_open_wifi(void);
void apps_open_bt(void);
void apps_open_saved_bt(void);
void apps_open_display(void);
void apps_open_sound(void);                  /* the volume control (Settings > Sound & vibration > Volume) */
void apps_volume_summary(char *out, size_t size);
bool apps_sound_preview_active(page_t *page);
void apps_sound_preview_play(page_t *page,const char *path,void (*changed)(page_t *));
void apps_sound_preview_cancel(page_t *page);
void shell_set_predictive(bool enabled);

/* ---- apps.c ---- */
void apps_start(void);                      /* push the idle (home) screen */
void first_boot_start(void);                /* the first-boot pages over Home, while /etc/flip/setup_pending is 1 */
/* ---- minimal.c: Minimal mode (docs/ui/minimal-mode.md) ---- */
#define MINIMAL_ABOUT "Turns off some features and disables internet-dependent apps. Core features like voice calls and standard texts remain available."      /* the owner's words */
bool minimal_mode(void);
void minimal_ask(void (*confirmed)(void *));  /* "Turn on Minimal mode?", what goes with it; confirmed turns it on */
bool minimal_set(bool on);                  /* false: not saved (said); on: what it leaves out ends now */
bool minimal_shares(const char *const *paths, unsigned count);   /* whether these may go over Bluetooth */
void minimal_start(void);                   /* at start: nothing it leaves out runs on from before */
bool first_boot_on_top(void);               /* a first-boot page is the top page (the first screen a new install shows) */
void apps_open_dialer(int first_digit);
void apps_open_messages(void);
void apps_open_inbox(void);                 /* text messages or voicemail, and what is new of each */
void apps_tick(void);
bool apps_needs_seconds(void);              /* a call has a per-second deadline or display */
void apps_open_power(void);
void apps_ask_restart(void);                /* the Power page's "Restart phone?", for a setting that wants one */
bool apps_end_call(void);                    /* true when it started hanging up a call */
void apps_lid_changed(bool closed);
void apps_headset_changed(int jack);        /* the call screen follows the route the audio owner chose */
void apps_hook_key(bool long_press);        /* the headset button, after the shell timed it */
void apps_volume_key(int code);
void apps_bt_volume_changed(void);          /* by the headset's own keys */
int apps_headset_asks(const char *what, const char *value);  /* a Bluetooth headset's button (bt_handsfree.c): 0, HFP's error, or -1: bt_handsfree_answer follows */
void apps_ringer_key(void);
bool apps_closed_press(int code, bool waking);          /* a side key with the lid closed; false: a volume key, told when it is let go */
void apps_closed_volume(int code, bool held);
void outer_draw(void);
long long shell_outer_deadline(void);        /* monotonic ms the closed flip's outer display goes dark, or -1 */
/* Low-battery warning (low_battery.c): checked from shell_tick; unseen while not yet shown on the main display. */
/* Calls on a Bluetooth headset (bt_handsfree.c) */
void bt_handsfree_start(void);
bool bt_handsfree_connected(void);
bool bt_handsfree_audio(void);              /* the call is heard there */
bool bt_handsfree_audio_coming(void);       /* or about to be */
void bt_handsfree_use(bool on);             /* the person's choice for this call */
int bt_handsfree_volume(void);              /* 0..15, the headset's own */
void bt_handsfree_volume_set(int value);
int bt_handsfree_battery(const char *address);               /* percent; -1: not said, or another device */
void bt_handsfree_calls(const char *list, bool answered);    /* every call, a line each as flip_hfp.c takes them; ANSWERED: one is past ringing */
void bt_handsfree_answer(int result);
void bt_receive_start(void);                /* files over Bluetooth: listens for flip-bt-receive (bt_receive.c) */
void bt_receive_tick(void);                 /* once a second: the notice, when it could not be shown at once */
bool bt_receive_unseen(const char **heading, char *text, size_t room);
void bt_receive_row(page_t *p, lv_obj_t *list);
bool bt_receive_row_shown(void);
bool bt_files_moving(void);                /* one is asked about, received or sent: no other meanwhile */
bool bt_receive_row_clearable(void);        /* a question or a file on its way stays */
void bt_receive_row_clear(void);
void low_battery_tick(int capacity, const char *status);
bool low_battery_unseen(void);
void low_battery_text(char *out, size_t size);
void low_battery_row(page_t *p, lv_obj_t *list);    /* Notifications' row while a low-battery warning stands */
bool low_battery_row_shown(void);
void low_battery_row_clear(void);                   /* Clear all: hidden until the next warning */
int voicemail_waiting(void);                        /* voicemail_notice.c: n messages, -1 waiting, 0 none */
bool voicemail_notice_shown(void);
void voicemail_notice_clear(void);
void voicemail_notice_row(page_t *p, lv_obj_t *list);
void voicemail_notice_new(void);                    /* another one: shown again after Clear all */
/* visual_voicemail.c: the Voicemail app */
void visual_voicemail_start(void);
void visual_voicemail_open(void);
bool visual_voicemail_on(void);                     /* for this SIM */
bool visual_voicemail_current(void);                /* and the mailbox was reached: its count is the right one */
int visual_voicemail_waiting(void);                 /* as voicemail_waiting */
const char *visual_voicemail_newest(void);          /* who left the newest one not heard yet, or "" */
bool visual_voicemail_unseen(void);
void visual_voicemail_seen(void);
void visual_voicemail_tick(void);
/* web_notice.c: what pages notify of */
unsigned web_notice_count(void);
void web_notice_rows(page_t *page, lv_obj_t *list);
void web_notice_clear(void);
bool web_notice_unseen(const char **heading, const char **detail);
void web_notice_tick(void);
void apps_dial_voicemail(void);                     /* "1" through the dialler, as typed */
const char *apps_voicemail_number(void);            /* the SIM's voicemail number once read, else NULL */
void apps_theme_changed(void);
/* ---- clock.c (alarms; rules in tools/ux/clock-alarm/alarm_rules.c) ---- */
void clock_start(void);                       /* at start-up: store, wake-up timer, alarms missed while off */
void clock_open(void);
void clock_tick(void);                       /* only does work if the wake-up timer is unavailable */
void clock_call_state(int state);            /* apps.c call state: -1 none, 4/5 ringing in, else dialling or up */
void clock_lid_changed(bool closed);
bool clock_volume_key(int code);             /* true: an alarm took the key */
bool clock_outer(const char *now);           /* true: the ringing alarm's card was drawn */
unsigned clock_missed_count(void);
void clock_notification_rows(page_t *page, lv_obj_t *list);
void clock_notifications_clear(void);

/* ---- music.c ---- */
void music_open(void);
bool music_outer_draw(const char *time, const char *battery, const char *marks);    /* lid closed: what plays, while it does or a side key paused it */
bool music_outer_controls(void);            /* the side keys are its controls: the same */
void music_step(bool next);                 /* the next or the previous song, station, or what a page has */
void music_call_changed(bool active);       /* a call started (ring or dial) or ended */
/* An alarm or an emergency alert starts or stops sounding (stock: transient audio focus): music pauses and resumes
 * after, where it was, once nothing sounds. */
enum { MUSIC_BY_ALARM = 1, MUSIC_BY_ALERT = 2 };
void music_interruption(unsigned source, bool active);
void music_headset_changed(bool plugged);
bool music_media_button(void);              /* the headset button with no call: play/pause; false: no queue */
void music_shutdown(void);                  /* the interface stops: save where music is */
void music_tick(void);                     /* from apps_tick: the Now-playing clock follows the display */
/* Stations (internet radio) in the same player, for Radio (radio.c). */
const char *music_data_path(char *out, size_t size, const char *mock_name, const char *variable, const char *fallback);
bool music_play_stations(const char *const *urls, unsigned count, unsigned first);   /* and shows Now playing */
const char *music_station(void);           /* the address of the station it is on, playing or paused; NULL: none, or a song */
void music_now_row(page_t *page);          /* a first row that opens Now playing, when there is something in it */
void music_station_end(void);              /* a station it is on, playing or paused, is let go */
void music_station_renamed(void);          /* the name of a station changed: what is shown follows */

/* ---- radio.c ---- */
void radio_open(void);
void radio_play_address(const char *address);     /* a link, played as a station; not saved */
const char *radio_name(const char *url);   /* what a station is called: as saved, as its list had it, or its address */
void radio_heard(const char *url, const char *name);   /* the station said its name: for one known only by its address */
void radio_options(const char *url, void (*stop)(void *user));   /* a station's Options in Now playing, Stop first */
void music_end_key(void);                 /* End went Home: what the person paused stops */
void radio_changed(void);                  /* what plays changed: the marks on the Radio pages */
#endif
