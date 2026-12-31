/* flip-ui apps: idle screen, app grid, Phone, Messages, Wi-Fi, Bluetooth,
 * Settings, Files, About, Power, Terminal hand-off. Hardware work is done by the
 * flip-* shell tools on the phone (flip-wifi, flip-bt, flip-modem, flip-audio). */
#define _GNU_SOURCE
#include "../../tools/ux/textutil/textutil.h"
#include "flipui.h"
#include "store_outcome.h"
#include "../tools/flip-ui-hook.h"
#include "../../tools/ux/mmi/mmi.h"
#include "../../tools/ux/mmi/dial_policy.h"
#include "../../tools/telephony/emergency/ecc.h"
#include "../../tools/platform/bt-pairing-agent/bt_pair_proto.h"
#include <dirent.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <fcntl.h>
#include <errno.h>
#include <time.h>
#include <unistd.h>

/* ================================================================ idle */
static lv_obj_t *idle_time, *idle_date, *idle_ampm;

void apps_theme_changed(void)
{
	page_grid_theme();
}

static void open_apps(page_t *p);
static void open_notifications(page_t *p);
static void bt_pair_interrupt(enum bt_cancel_reason reason);
static void bt_pair_tick(long long now);
static void open_shortcuts(page_t *p);
static unsigned new_messages, missed_calls;
/* The newest unread missed call, as the call log has it (flip-call-log missed-newest: raw start time, number), for the
 * outer card and the notice on opening (D25). Whether a call is missed or declined is the call log's decision. */
static char missed_number[64], missed_id[40];
static time_t missed_at;
static bool missed_unseen, missed_loaded;   /* logged while the lid was closed; the first (startup) read is done */
static bool missed_closed_at_end;           /* the lid was closed when the last ringing call ended (its log reply can come later) */
static bool message_newer(void) { return message_notifications_time() >= missed_at; }   /* ties: the message, as before */
/* What the outer card and the notice say: one call by name, several by count; when, as the message rows say it. */
/* The name a call's number goes by, as stock's CallerInfo: "Unknown number" for none, "Voicemail" for the SIM's voicemail
 * number (markAsVoiceMail; read through flip-voicemail-number, at most every 10 minutes, and whenever "1" dials it),
 * else the contact's name or the number. For calls only: Messages shows the number, as stock. */
static char voicemail_number[41];
static long long voicemail_read_at;
static bool voicemail_reading;
static bool history_same_number(const char *a, const char *b);
static void call_names_changed(void);
static void voicemail_number_set(const char *text, size_t length)
{
	char was[sizeof voicemail_number]; snprintf(was, sizeof was, "%s", voicemail_number);
	if (length >= sizeof voicemail_number) length = 0;
	memcpy(voicemail_number, text, length); voicemail_number[length] = 0;
	voicemail_read_at = plat_now_ms();
	if (strcmp(was, voicemail_number)) call_names_changed();
}
static void voicemail_number_read(int status, const char *output, void *user)
{
	(void)user; voicemail_reading = false;
	size_t length = output ? strcspn(output, "\n") : 0;
	if (!status && length && !strcmp(output + length, "\n")) voicemail_number_set(output, length);
	else if (status == 2) voicemail_number_set("", 0);                 /* this SIM has none */
	else voicemail_read_at = plat_now_ms();                           /* unreadable now: as it was, asked again later */
}
static void voicemail_number_refresh(void)
{
	if (voicemail_reading || (voicemail_read_at && plat_now_ms() - voicemail_read_at <= 600000)) return;
	static const char *const command[] = {"flip-voicemail-number", NULL};
	voicemail_reading = true;
	job_run_argv(command, voicemail_number_read, NULL, false);
}
static char call_number[64];
static char call_network_name[64];    /* the network's name for the shown caller (CNAP), "" when none */
static const char *call_name(const char *number)
{
	if (!number || !number[0]) return "Unknown number";
	voicemail_number_refresh();
	if (voicemail_number[0] && history_same_number(number, voicemail_number)) return "Voicemail";
	const char *name = contacts_name(number);
	/* no contact: the network's name for the caller on screen (stock's dialer: CNAP), the number then under it */
	return name == number && call_network_name[0] && !strcmp(number, call_number) ? call_network_name : name;
}
static void missed_text(char *title, size_t title_size, char *text, size_t text_size)
{
	char when[32] = "";
	if (missed_at) {
		time_t now = time(NULL); struct tm tm, today; localtime_r(&missed_at, &tm); localtime_r(&now, &today);
		size_t day = tm.tm_year == today.tm_year && tm.tm_yday == today.tm_yday ? 0 : strftime(when, sizeof when, "%b %d, ", &tm);
		shell_format_time(when + day, sizeof when - day, &tm, true);
	}
	if (missed_calls == 1 && !missed_id[0]) { snprintf(title, title_size, "Missed call"); snprintf(text, text_size, "%s", when); }
	else if (missed_calls == 1 && lock_hides_content()) { snprintf(title, title_size, "Missed call"); snprintf(text, text_size, "%s", when); }
	else if (missed_calls == 1) {
		snprintf(title, title_size, "%s", call_name(missed_number));
		snprintf(text, text_size, "Missed call%s%s", when[0] ? "\n" : "", when);
	} else { snprintf(title, title_size, "%u missed calls", missed_calls); snprintf(text, text_size, "%s", when); }
}
static void sms_update_visible(void);
/* UNREAD_OWNER_BEGIN: one authoritative total, separate from dismissed notification rows. */
static struct job_once sms_unread_job;
static uintptr_t sms_unread_serial;
static void sms_unread_refresh(void);
static bool sms_unread_parse(const char *output, unsigned *value)
{
 if(!output || *output<'0' || *output>'9')return false;
 if(output[0]=='0' && output[1]!='\n')return false;
 unsigned count=0;
 do {
  unsigned digit=(unsigned)(*output-'0');
  if(count>(99999u-digit)/10u)return false;
  count=count*10u+digit;output++;
 } while(*output>='0' && *output<='9');
 if(*output!='\n' || output[1])return false;
 *value=count;return true;
}
static void sms_unread_loaded(int status,const char *output,void *user)
{
 /* An obsolete reply must not even finish the live owner's newer job. */
 if(!sms_unread_job.running || (uintptr_t)user!=sms_unread_serial)return;
 bool again=job_once_done(&sms_unread_job);unsigned value;
 if(!again && !status && sms_unread_parse(output,&value)){
  bool changed=value!=new_messages;new_messages=value;
  message_notifications_refresh(false);
  if(changed){apps_notifications_changed();outer_draw();}
 }
 if(again)sms_unread_refresh();
}
static void sms_unread_refresh(void)
{
 if(!job_once_start(&sms_unread_job))return;
 if(!++sms_unread_serial)++sms_unread_serial;
 const char *count[]={"flip-message","unread-count",NULL};
 job_run_argv_global_read(count,sms_unread_loaded,(void *)sms_unread_serial);
}
/* UNREAD_OWNER_END */
static void call_history_open(bool missed);
static void dial_number(const char *number,bool call);
static void dial_tone(char symbol);
static void missed_calls_seen(void);
/* Opening the lid shows, once, on the shared notice, the newest of what came while it was closed (D25). */
static void missed_chosen(bool open, unsigned tag)
{
	if (open) call_history_open(true);
	else { missed_calls_seen(); apps_notifications_changed(); outer_draw(); }
}
static bool notice_blocked(void);
static void lid_opened_notice(void)
{
	bool missed = missed_unseen && missed_calls, message = message_notifications_unseen();
	missed_unseen = false;
	if (notice_blocked() || (!missed && !message)) { message_notifications_reveal(false); return; }
	bool last = message && message_newer();                /* the newer one comes in after, in front */
	if (!last) message_notifications_reveal(true);
	if (missed) {
		char title[160], text[48]; missed_text(title, sizeof title, text, sizeof text);
		shell_notice_show(title, text, missed_chosen, 0);
	}
	if (last) message_notifications_reveal(true);
}

static bool idle_key(page_t *p, int code)
{
	if ((code >= K_1 && code <= K_0)) { apps_open_dialer(code == K_0 ? 0 : code - K_1 + 1); return true; }
	if (code == K_STAR || code == K_POUND) { char symbol[] = {code == K_STAR ? '*' : '#', 0}; dial_tone(symbol[0]); dial_number(symbol, false); return true; }
	if (code == K_OK) { open_apps(p); return true; }
	if (code == K_BACK || code == K_UP || code == K_DOWN) return true;
	return false;
}

static bool net_connected(int status,const char *out)
{
 if(status)return false;
 for(const char *s=out;*s;) {
  const char *nl=strchr(s,'\n');size_t n=nl?(size_t)(nl-s):strlen(s);
  static const char completed[]="wpa_state=COMPLETED";
  if(n==sizeof completed-1 && !memcmp(s,completed,sizeof completed-1))return true;
  if(!nl)break;
  s=nl+1;
 }
 return false;
}
static void net_status_cb(int st, const char *out, void *u)
{
 (void)u;shell_set_wifi(net_connected(st,out));
}

/* ------------------------------------------------- modem events (flip-modemd) */
static page_t *incoming, *call_page;
/* A live emergency alert or a ringing alarm is in front (an ended call's page is not): no notice covers it. */
static bool notice_blocked(void) { page_t *top = page_top(); return top && top->urgent && top != call_page; }
static lv_obj_t *call_number_label, *call_where_label, *call_state_label;
static bool call_active, call_speaker, call_muted;
bool apps_call_in_progress(void) { return call_active; }
static int call_state = -1, call_pending;
static uintptr_t call_generation, call_session;
static unsigned jack_changes, toggle_jack_changes;   /* a speaker toggle answered after a jack change is re-checked */
static bool call_speaker_wanted;
static bool call_ending, ring_silenced;
/* This call: its identity, as the radio adapter names it on the "+FLIPCALLID: <index>,<identity>" record before
 * each of its +FLIPCALL lines (rild-callctl.h); call_store.py makes the call's id of the same identity. Answer and
 * hang-up pass it: the adapter acts only on that call while it is listed (never on the next call on the same
 * index), and only a hang-up the radio confirmed for this very call while it rang makes it Declined instead of
 * Missed. The interface never decides that itself: the missed count is read back from the call log when the call
 * ends and when the hang-up's reply comes. A call listed without the record (an older adapter, the call taken from
 * the snapshot at startup) has none and is answered and ended as before (ATA/ATH). */
static char call_origin[32];
static char call_identities[33][32];        /* by call index: the identity named by the latest +FLIPCALLID record */
static const char *event_origin;           /* the identity of the line modem_events is passing to call_event */
static void missed_refresh(void);
static long long call_connected_at, call_answer_until;
static bool call_ringing(void) { return call_state == 4 || call_state == 5; }
/* Two calls. The screen is about one call, the shown one, chosen from every call the adapter lists now as
 * stock InCallUI chooses its primary call: the ringing one, else the active or dialled one, else the held one. The
 * list is the adapter's snapshot, read again on each call record (the journal has one record per call and no list
 * boundary). Each index keeps the identity its last +FLIPCALLID named, its number and its own connected time; the
 * other call is named under the shown one. Without a snapshot the adapter wrote, the record is the list (one call). */
struct listed_call { int index, state, direction; char number[64], name[64]; };
static struct { char identity[32], number[64]; long long since; } call_slots[33];
static struct listed_call call_list[8], call_other;     /* call_other.index 0: no other call */
static int call_count, call_shown_index;                /* call_shown_index 0: a call dialled, not listed yet */
static lv_obj_t *call_other_label;
static void calls_show(const struct listed_call *list, int n);
/* The first listed call in one of STATES ("023": active or dialled), its identity when the adapter named it. */
static const struct listed_call *calls_first(const char *states)
{
	for (int i = 0; i < call_count; i++) if (strchr(states, '0' + call_list[i].state)) return &call_list[i];
	return NULL;
}
static const char *call_identity_of(const struct listed_call *c)
{
	return c && call_slots[c->index].identity[0] ? call_slots[c->index].identity : NULL;
}
/* An ended call's page closes by itself once (one-shot timer, owned by the page): stock InCallUI
 * CallList.getDelayForDisconnect keeps it 0 ms when rejected or missed, 200 ms when ended here, 2 s otherwise. */
static lv_timer_t *call_close_timer;
static bool call_close_due;
static void call_close_stop(void)
{
	if (call_close_timer) lv_timer_delete(call_close_timer);
	call_close_timer = NULL; call_close_due = false;
}
static void call_close_expired(lv_timer_t *timer)
{
	(void)timer; call_close_timer = NULL;            /* repeat count 1: LVGL deletes it after this */
	if (!call_page || call_state >= 0) return;
	if (page_top() == call_page) page_pop(); else call_close_due = true;   /* closes when shown again */
}
static void call_close_after(unsigned ms)
{
	call_close_stop();
	call_close_timer = lv_timer_create(call_close_expired, ms, NULL);
	if (call_close_timer) lv_timer_set_repeat_count(call_close_timer, 1);
}
static void vibrate(int ms)
{
	plat_vibrate(ms > 0 ? (unsigned)ms : 0);
}
int apps_ringer_mode(void)
{
	int mode = settings_read_int("ringer_mode", RINGER_NORMAL);
	return mode == RINGER_SILENT || mode == RINGER_VIBRATE ? mode : RINGER_NORMAL;
}
bool apps_ringer_sounds(void) { return apps_ringer_mode() == RINGER_NORMAL; }
bool apps_ringer_vibrates(const char *setting)
{
	int mode = apps_ringer_mode();
	return mode == RINGER_VIBRATE || (mode == RINGER_NORMAL && settings_read_int(setting, 1));
}
void apps_when_short(char *out, size_t size, time_t when)
{
	time_t now = time(NULL); struct tm tm, today; localtime_r(&when, &tm); localtime_r(&now, &today);
	if (tm.tm_year == today.tm_year && tm.tm_yday == today.tm_yday) shell_format_time(out, (unsigned)size, &tm, true);
	else strftime(out, size, "%b %d", &tm);
}
void apps_message_alert(void)               /* stock: the message tone, and vibration if it is on */
{
	char tone[512];
	if (apps_ringer_sounds() && message_tone_path(tone, sizeof tone)) sound_notify(tone);
	if (apps_ringer_vibrates("message_vibration")) vibrate(400);
}
static void call_back(page_t *p) { (void)p; page_pop(); }
static void call_answer(page_t *p);
static bool auto_speaker_due;          /* the call has just connected with "Auto with handsfree" on */
static void call_hangup(page_t *p);
static void call_speaker_toggle(page_t *p);
static void call_route_refresh(void);
static void call_options_opened(const char *title);
static void call_mute_toggle(page_t *p);
static void call_options_open(page_t *p);
static void call_options_close(void);
static void call_silence(void);
static void call_silence_action(page_t *p) {(void)p;call_silence();}
static bool call_end_shown(void);
static void call_end_answer(page_t *p) {(void)p;call_end_shown();}
static void call_softkeys(void)
{
	if (!call_page) return;
	if (call_ringing() && call_answer_until) {
		call_page->on_left = NULL;
		call_page->on_right = call_ending ? NULL : call_end_answer;
		page_set_softkeys(call_page, "", "", call_ending ? "" : "End");
		return;
	}
	bool ringing = call_ringing();
	call_page->on_left = ringing ? call_hangup : call_state < 0 ? NULL : call_options_open;
	call_page->on_right = call_state < 0 ? call_back : ringing ? call_silence_action : call_hangup;
	page_set_softkeys(call_page,ringing?"Decline":call_state<0?"":"Options",
			ringing?"Answer":call_state<0?"":bt_handsfree_connected()?"Audio":call_speaker?(shell_headset()?"Headset":"Earpiece"):"Speaker",
			call_state<0?"Back":ringing?"Silence":"End");
}
static void volume_show(void);
/* A connected Bluetooth headset has every call: INDEX OUTGOING STATE NUMBER NAME, as flip_hfp.c takes them. */
static void call_tell_headset(void)
{
	char lines[1000]; size_t used = 0; bool answered = false;
	struct listed_call dialled = {.index = 1, .state = call_state};          /* the radio does not list it yet */
	snprintf(dialled.number, sizeof dialled.number, "%s", call_number);
	int count = !call_active ? 0 : call_count ? call_count : 1;
	lines[0] = 0;
	for (int i = 0; i < count; i++) {
		const struct listed_call *c = call_count ? &call_list[i] : &dialled;
		char name[64]; snprintf(name, sizeof name, "%s", c->number[0] ? call_name(c->number) : "");
		for (char *at = name; *at; at++) if ((unsigned char)*at < ' ') *at = ' ';
		int size = snprintf(lines + used, sizeof lines - used, "%d\t%d\t%d\t%s\t%s\n", c->index, !c->direction, c->state, c->number,
				    strcmp(name, c->number) ? name : "");
		if (size < 0 || used + (size_t)size >= sizeof lines) { lines[used] = 0; break; }
		used += (size_t)size;
		answered |= c->state != 4 && c->state != 5;
	}
	bt_handsfree_calls(lines, answered);
}
static void call_answer_reset(void)
{
	call_answer_until = 0;
	if (call_ringing() && call_state_label) lv_label_set_text(call_state_label, "");
}
static void call_finished(void)
{
	bool ringing = call_ringing(), here = call_ending || call_pending == 3;
	long seconds = call_connected_at && !ringing ? (long)((plat_now_ms() - call_connected_at) / 1000) : -1;
	call_tones_index(0);
	if (ringing && call_active) { missed_closed_at_end = plat_lid_closed(); missed_refresh(); }   /* the call log decides */
	call_state = -1; call_active = false; incoming = NULL; call_pending = 0; call_ending = ring_silenced = false;
	call_origin[0] = 0;
	call_answer_until = 0;
	call_count = call_shown_index = 0; call_other.index = 0;
	if (call_other_label) lv_obj_add_flag(call_other_label, LV_OBJ_FLAG_HIDDEN);
	call_options_close();
	music_call_changed(false);
	unlink("/run/flip-ui/call-silenced");
	clock_call_state(-1);
	if (call_state_label && seconds >= 0)                /* stock shows the duration too; one line, as in the call */
		lv_label_set_text_fmt(call_state_label, "Call ended  \xC2\xB7  %ld:%02ld", seconds / 60, seconds % 60);
	else if (call_state_label) lv_label_set_text(call_state_label, "Call ended");
	if (call_page) call_close_after(ringing ? 0 : here ? 200 : 2000);
	call_softkeys();volume_show();
	call_tell_headset();
}
static void call_action_done(int status, const char *output, void *user)
{
	if ((uintptr_t)user != call_generation) return;
	int action = call_pending; call_pending = 0;
	if (!action) return;          /* its call ended meanwhile (call_finished): "Call ended" stays, no toast */
	if (status && action >= 6) {  /* hold/resume: the screen stays as the radio lists the call (stock wording) */
		const char *reason = output && strstr(output, "Busy") ? "Busy" : output && strstr(output, "Call ended") ? NULL :
			action == 6 ? "Can't hold calls" : action == 7 ? "Can't resume call" : "Can't switch calls";
		if (reason) shell_toast_outcome(reason);
	} else if (status && action == 1 && call_count) {   /* a call added beside another failed: back to the list */
		shell_toast_outcome("Call failed");
		calls_show(call_list, call_count);
		return;
	} else if (status) {
		if (action == 1) { call_state = -1; call_active = false; volume_show(); music_call_changed(false); if (call_page) call_close_after(2000); call_tell_headset(); }
		if (action == 2) call_answer_reset();
		else if (call_state_label) lv_label_set_text(call_state_label, action == 1 ? "Could not place call" : "Call action failed");
		shell_toast_outcome(action == 1 ? "Call failed" : "Call action failed");
	} else if (action == 2 && call_answer_until) call_answer_until = plat_now_ms() + 10000;
	else if (action == 3) { call_ending = true; call_finished(); }   /* ended here */
	else if (action == 4) {
		call_speaker = call_speaker_wanted;
		if (call_speaker && bt_handsfree_audio_coming()) bt_handsfree_use(false);     /* once the loudspeaker has it */
		if (toggle_jack_changes != jack_changes) call_route_refresh();   /* the jack moved the call meanwhile */
	}
	else if (action == 5) { call_muted = !call_muted; call_options_close(); }   /* (headset) its menu said the other */
	call_softkeys();
}
static void call_action(const char *const argv[], int action)       /* an argument list: no shell in between */
{
	if (call_pending) { shell_toast("Busy"); return; }
	call_pending = action;
	/* must finish: Home's job_cancel_all would drop it unanswered, and call_pending would then refuse every later
	 * call action ("Busy") until a restart. End stops a dial on purpose (call_dial_cancel). */
	job_run_argv(argv, call_action_done, (void *)call_generation, true);
}
static void call_answer_beside(bool end_active);
static void call_answer(page_t *p) { (void)p; call_answer_beside(false); }
static void call_answer_beside(bool end_active)        /* the call in progress is held, or ended */
{
	if (!call_ringing() || call_pending || call_answer_until || call_ending) return;
	call_answer_until = plat_now_ms() + 10000;
	plat_vibrate(0);
	if (call_state_label) lv_label_set_text(call_state_label, "Connecting...");
	call_softkeys();
	/* only this call, while it rings (see call_origin); beside another call, as stock (flip-call answer): a held call
	 * in the way is ended, the active one held, a call still being dialled ended */
	const char *argv[12] = {"flip-call", "answer"}; int k = 2;    /* at most 10 words and the terminator */
	const char *active = call_identity_of(calls_first("0")), *dialled = call_identity_of(calls_first("23"));
	const char *held = call_identity_of(calls_first("1"));
	if (call_origin[0]) {
		argv[k++] = "--call"; argv[k++] = call_origin;
		if (dialled) { argv[k++] = "--end"; argv[k++] = dialled; }
		if (active && held && !end_active) { argv[k++] = "--end"; argv[k++] = held; }
		if (active && end_active) { argv[k++] = "--end"; argv[k++] = active; }
		else if (active) { argv[k++] = "--hold"; argv[k++] = active; }
	}
	call_action(argv, 2);
}
static void call_hangup(page_t *p) { (void)p; call_end_shown(); }
static void call_speaker_toggle(page_t *p)
{
	(void)p;
	if (call_pending) { shell_toast("Busy"); return; }
	call_speaker_wanted = !call_speaker; toggle_jack_changes = jack_changes;
	const char *argv[] = {"flip-call", call_speaker ? "receiver" : "speaker", NULL};
	call_action(argv, 4);
}
/* The route the audio owner has the call on (its status: call=1 earpiece, 2 loudspeaker, 4 headset, 8
 * headphones), read after the jack changed: the owner moves a call by itself (flip-audiod jack_set). */
static void call_route_read(int status, const char *output, void *user)
{
	const char *route = !status && output ? strstr(output, "call=") : NULL;
	if (!route || (uintptr_t)user != call_generation || !call_active || call_ringing()) return;
	int device = atoi(route + 5);
	if (device <= 0) return;
	call_speaker = device == 2;
	call_softkeys();
	apps_tick();
}
static void call_route_refresh(void)
{
	plat_audio_query("status\n", call_route_read, (void *)call_generation);
}
/* Where the call is heard, with a Bluetooth headset connected: the places it is not. */
static void call_audio_bluetooth(void *user) { (void)user; bt_handsfree_use(true); }
static void call_audio_phone(void *user) { (void)user; if (call_speaker) call_speaker_toggle(NULL); else bt_handsfree_use(false); }
static void call_audio_speaker(void *user) { (void)user; if (!call_speaker) call_speaker_toggle(NULL); }
static void call_audio_open(void)
{
	struct page_option items[3]; unsigned n = 0;
	bool there = bt_handsfree_audio_coming() && !call_speaker;
	if (!there) items[n++] = (struct page_option){LV_SYMBOL_BLUETOOTH, "Bluetooth", call_audio_bluetooth};
	if (there || call_speaker) items[n++] = shell_headset() ? (struct page_option){LV_SYMBOL_AUDIO, "Headset", call_audio_phone} :
		(struct page_option){LV_SYMBOL_CALL, "Earpiece", call_audio_phone};
	if (!call_speaker) items[n++] = (struct page_option){LV_SYMBOL_VOLUME_MAX, "Speaker", call_audio_speaker};
	page_options(items, n, NULL);
	call_options_opened("Audio");
}
static void call_mute_toggle(page_t *p)
{
	(void)p;
	const char *argv[] = {"flip-audio-native", "mute", call_muted ? "0" : "1", NULL};
	call_action(argv, 5);
}
/* Options of a call: Mute, which gave its key to Options, then stock InCallFragment.updataMenu's "Hold call"
 * while the call is active, "Resume call" while it is held. Hold and resume name the call by its identity
 * (flip-call hold|resume --call); a call listed without one (taken from the snapshot at startup) offers Mute only.
 * With two calls: Swap call while the other is held, and Add call only while there is one; no merge. A menu
 * built for one state closes when the call changes, so it never offers what the call no longer is. */
static unsigned call_options_serial;
static int call_options_state = -1;
static void call_hold_request(bool hold)
{
	if (!call_active || call_ending || call_state != (hold ? 0 : 1) || !call_origin[0]) return;   /* changed meanwhile */
	const char *argv[] = {"flip-call", hold ? "hold" : "resume", "--call", call_origin, NULL};
	call_action(argv, hold ? 6 : 7);
}
static void call_option_hold(void *user) { (void)user; call_hold_request(true); }
static void call_option_resume(void *user) { (void)user; call_hold_request(false); }
static void call_option_mute(void *user) { (void)user; if (call_active && !call_ending && call_state >= 0 && !call_ringing()) call_mute_toggle(NULL); }
/* Stock "Swap call" (ImsPhoneCallTracker.switchWaitingOrHoldingAndActive): the active call is held, then the held
 * one taken back; also the headset button's short press with two calls (CallsManager.onMediaButton). */
static bool call_swap(void)
{
	const char *active = call_identity_of(calls_first("0")), *held = call_identity_of(calls_first("1"));
	if (!active || !held || call_count != 2 || call_ending) return false;
	const char *argv[] = {"flip-call", "swap", "--hold", active, "--resume", held, NULL};
	call_action(argv, 8);
	return true;
}
static void call_option_swap(void *user) { (void)user; call_swap(); }
static void dial_page(int first_digit);
static void call_option_add(void *user) { (void)user; if (call_active && !call_ending && call_count <= 1) dial_page(-1); }
static void call_options_open(page_t *p)
{
	(void)p;
	if (!call_active || call_ending || call_state < 0 || call_ringing()) return;
	struct page_option items[3] = {{NULL, call_muted ? "Unmute" : "Mute", call_option_mute}};
	unsigned n = 1;
	bool other_held = call_other.index && call_other.state == 1;
	if (call_origin[0] && call_state == 0)
		items[n++] = other_held ? (struct page_option){NULL, "Swap call", call_option_swap} :
		                          (struct page_option){NULL, "Hold call", call_option_hold};
	if (call_origin[0] && call_state == 1 && !call_other.index) items[n++] = (struct page_option){NULL, "Resume call", call_option_resume};
	/* stock "Add call": one call only (the radio holds it when the new one is dialled) */
	if (call_count <= 1 && ((call_state == 0 && call_origin[0]) || call_state == 1))
		items[n++] = (struct page_option){NULL, "Add call", call_option_add};
	page_options(items, n, NULL);
	call_options_opened(NULL);
}
static void call_options_opened(const char *title)
{
	page_t *menu = page_top();
	if (title && menu && menu != call_page) { snprintf(menu->title, sizeof menu->title, "%s", title); page_refresh_softkeys(); }
	call_options_serial = menu && menu != call_page ? menu->serial : 0; call_options_state = call_state;
}
static void call_options_close(void)
{
	page_t *top = page_top();
	if (call_options_serial && top && top->serial == call_options_serial) page_pop();
	call_options_serial = 0; call_options_state = -1;
}
static bool call_key(page_t *p, int code)
{
	/* "Call ended" shows only until it closes by itself; a digit typed meanwhile is meant for the page underneath
	 * (the dialler, the composer, Home): close now and pass the key on instead of losing it (D14). */
	if (call_state < 0 && p == call_page && page_top() == p &&
	    ((code >= K_1 && code <= K_0) || code == K_STAR || code == K_POUND)) {
		call_close_stop(); page_pop(); shell_key(code, 1); return true;
	}
	if (call_ringing() && call_answer_until) {
		if (code == K_BACK) { apps_end_call(); return true; }
		if (code == K_CALL || code == K_OK) return true;
	}
	if (call_state==0 && !call_ending && call_tones_key(code,true)) return true;
	if (code == K_CALL || code == K_OK) {
		if (call_state == 4 || call_state == 5) call_answer(p);
		else if (code == K_OK && call_state >= 0 && bt_handsfree_connected()) call_audio_open();
		else if (code == K_OK && call_state >= 0) call_speaker_toggle(p);
		return true;
	}
	if (code == K_BACK && (call_state == 4 || call_state == 5)) { call_hangup(p); return true; }
	/* Answer options "Any key" (stock AnswerFragment.onKeyDown): while it rings, a digit, * # or an arrow answers;
	 * the softkeys, End, the volume and the camera key do not. */
	if ((call_state == 4 || call_state == 5) && settings_read_int("any_key_to_answer_call", 1) == 1 &&
	    ((code >= K_1 && code <= K_0) || code == K_STAR || code == K_POUND || code == K_UP || code == K_DOWN ||
	     code == K_LEFT || code == K_RIGHT)) { call_answer(p); return true; }
	return false;
}
static void call_key_released(page_t *p,int code)
{(void)p;call_tones_key(code,false);}
static void call_hidden(page_t *p) {(void)p;call_tones_visible(false);}
static void call_shown(page_t *p) {(void)p;call_tones_visible(true);if(call_close_due)call_close_after(0);}
/* The caller's contact photo above the name (stock InCallUI contact photo), for the number the call has now. */
static lv_obj_t *call_photo;
static char call_photo_number[64];
static void call_photo_refresh(void)
{
	if (!call_page || !strcmp(call_number, call_photo_number)) return;
	if (call_photo) lv_obj_delete(call_photo);
	call_photo = call_number[0] ? contacts_photo(call_page->root, call_number) : NULL;
	if (call_photo) lv_obj_move_to_index(call_photo, 0);
	snprintf(call_photo_number, sizeof call_photo_number, "%s", call_number);
}
static void call_destroy(page_t *p)
{
	if (call_page == p) call_close_stop();            /* the close dies with the page */
	if (incoming == p) incoming = NULL;
	if (call_page == p) {
		call_tones_label(NULL);
		call_page = NULL; call_number_label = call_where_label = call_state_label = call_photo = call_other_label = NULL;
		call_photo_number[0] = 0;
		call_generation++; call_pending = 0;
	}
}
/* Under the caller: which of a contact's numbers it is; for a number that is no contact, where it is from when
 * that is known (stock's dialer: the geocoder's description). Nothing otherwise, and then no gap either. */
static void call_where_refresh(void)
{
	if (!call_where_label) return;
	const char *name = call_number[0] ? call_name(call_number) : NULL, *where = NULL;
	if (name && !strcmp(name, "Voicemail")) name = NULL;            /* stock: the name alone */
	else if (name && name != call_number) where = call_number;
	else if (name) where = caller_place(call_number);
	lv_label_set_text(call_where_label, where ? where : "");
	if (where) lv_obj_remove_flag(call_where_label, LV_OBJ_FLAG_HIDDEN);
	else lv_obj_add_flag(call_where_label, LV_OBJ_FLAG_HIDDEN);
}
/* The other call, under the shown one: its name and what it is ("On hold"). */
static void call_other_refresh(void)
{
	if (!call_other_label) return;
	const struct listed_call *o = &call_other;
	if (!o->index) { lv_obj_add_flag(call_other_label, LV_OBJ_FLAG_HIDDEN); return; }
	lv_label_set_text_fmt(call_other_label, "%s  \xC2\xB7  %s", call_name(o->number),
		o->state == 1 ? "On hold" : o->state == 0 ? "Connected" : o->state == 4 || o->state == 5 ? "Incoming call" : "Calling");
	lv_obj_remove_flag(call_other_label, LV_OBJ_FLAG_HIDDEN);
}
static void call_names_changed(void)          /* the voicemail number came: a call on screen may be voicemail */
{
	if (call_number_label) lv_label_set_text(call_number_label, call_name(call_number));
	call_where_refresh();
	call_other_refresh();
}
static void show_call(void)
{
	shell_notice_hide();
	shell_clear_pending_keys();
	if (call_page) { page_reveal(call_page); call_tones_visible(page_top()==call_page); return; }
	shell_wake_for_notice();
	page_t *p = page_push_urgent(call_state == 4 || call_state == 5 ? "Incoming call" : "Call");
	if(!p)return;
 call_page = p; call_generation++;
 p->on_key=call_key;p->on_key_release=call_key_released;p->on_destroy=call_destroy;
 p->on_hide=call_hidden;p->on_show=call_shown;
	lv_obj_set_flex_align(p->root, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
	call_number_label = page_text_role(page_label(p->root, call_name(call_number), NULL), PAGE_TEXT_LARGE);
	lv_obj_set_width(call_number_label, lv_pct(100));
	page_text_role(call_number_label, PAGE_TEXT_CENTRED);
	call_where_label = page_text_role(page_label(p->root, "", NULL), PAGE_TEXT_CENTRED | PAGE_TEXT_MUTED);
	call_where_refresh();
	call_state_label = page_text_role(page_label(p->root, "", NULL), PAGE_TEXT_CENTRED);
	call_other_label = page_text_role(page_label(p->root, "", NULL), PAGE_TEXT_CENTRED | PAGE_TEXT_MUTED);
	call_other_refresh();
	call_tones_label(page_label(p->root,"",&lv_font_montserrat_16));
	call_photo_refresh();
	call_softkeys();
}
static void update_call(int state, const char *number, const char *network_name)
{
	if (state < 0) { if (call_active) call_finished(); return; }
	bt_pair_interrupt(BT_CANCEL_INCOMING_CALL);
	bool was_idle = call_state < 0;
	if (was_idle) {
		media_interrupt(); web_call();
		music_call_changed(true);       /* stock: Telecom takes transient audio focus; music resumes after */
		call_connected_at = 0; call_speaker = call_muted = call_ending = ring_silenced = false;
		unlink("/run/flip-ui/call-silenced");
		call_session++;
		call_answer_until = 0;
		call_number[0] = call_network_name[0] = 0; call_generation++; call_pending = 0; call_origin[0] = 0;
	}
	if (state != 0) call_tones_index(0);
	if (state == 0 && call_state != 0 && !call_connected_at) {
		call_connected_at = plat_now_ms();
		/* Answer options "Auto with handsfree" (stock InCallFragment: the speaker route for the call; here once the
		 * call connects, when no answer or dial is still pending): not on a headset. */
		if (settings_read_int("auto_answer_with_handsfree", 0) == 1 && !shell_headset() && !bt_handsfree_connected() && !call_speaker && !call_pending)
			auto_speaker_due = true;
	}
	if (state != call_options_state) call_options_close();
	call_state = state; call_active = true; call_close_stop();volume_show();
	if (!call_ringing()) call_answer_until = 0;
	if (number && number[0]) {
		if (strcmp(number, call_number)) call_network_name[0] = 0;   /* another caller */
		snprintf(call_number, sizeof call_number, "%s", number);
	}
	if (network_name && network_name[0]) snprintf(call_network_name, sizeof call_network_name, "%s", network_name);
	clock_call_state(state);           /* a ringing alarm snoozes before the call page comes */
	if (was_idle || !call_page) show_call();
	if(call_page)snprintf(call_page->title,sizeof call_page->title,"%s",state==4 || state==5?"Incoming call":"Call");
	if (call_number_label) lv_label_set_text(call_number_label, call_name(call_number));
	call_where_refresh();
	call_photo_refresh();
	if (state == 4 || state == 5) incoming = call_page;
	else incoming = NULL;
	if (call_state_label) lv_label_set_text(call_state_label, state == 0 ? "Connected" : state == 1 ? "On hold" :
			state == 2 ? "Dialing..." : state == 3 ? "Ringing..." : call_answer_until ? "Connecting..." : "");
	call_softkeys();
	call_tell_headset();
	if (auto_speaker_due) { auto_speaker_due = false; call_speaker_toggle(call_page); }
}
static void show_incoming(const char *number)
{
	if (call_state != 4 && call_state != 5) call_number[0] = 0;
	update_call(4, number, NULL);
}
static bool call_routed;               /* a screened call rang unseen: the missed count is read at idle */
/* The adapter's whole call list (its snapshot: the producer's pid, then one +FLIPCALL line per call, or "idle"):
 * how many calls, or -1 when there is none the running adapter wrote. FLIPUI_CALLS: a fixture, any producer. */
static int calls_snapshot_read(struct listed_call *list, int max)
{
	const char *fixture = getenv("FLIPUI_CALLS");
	FILE *f = fopen(fixture ? fixture : "/run/flip-modem.sock.calls", "r");
	if (!f) return -1;
	long pid; char path[64], comm[32] = "", line[160]; int n = -1;
	if (fscanf(f, "%ld\n", &pid) == 1 && pid > 1) {
		snprintf(path, sizeof path, "/proc/%ld/comm", pid);
		FILE *process = fixture ? NULL : fopen(path, "r");
		if (process) { if (!fgets(comm, sizeof comm, process)) comm[0] = 0; fclose(process); }
		/* ModemManager: the Vortex V3's plugin publishes the same list (vortex-service.c) */
		if (fixture || !strcmp(comm, "flip-rild\n") || !strcmp(comm, "ModemManager\n")) {
			n = 0;
			while (fgets(line, sizeof line, f) && n < max) {
				struct listed_call c = {0};
				if (sscanf(line, "+FLIPCALL: %d,%d,%d,\"%63[^\"]\",\"%63[^\"]\"", &c.state, &c.direction, &c.index, c.number, c.name) >= 3 &&
				    c.state >= 0 && c.state <= 5 && c.direction >= 0 && c.direction <= 1 && c.index >= 1 && c.index <= 32)
					list[n++] = c;
			}
		}
	}
	fclose(f);
	return n;
}
static int call_rank(int state) { return state == 4 || state == 5 ? 0 : state == 1 ? 2 : 1; }
static void calls_show(const struct listed_call *list, int n)
{
	struct listed_call kept[8]; int count = 0;
	for (int i = 0; i < n && count < 8; i++) {
		const struct listed_call *c = &list[i];
		/* A caller routed to voicemail or blocked: the ring hook ends this call unanswered; no screen, no ring. Only a call it can
		 * name (its identity known, as the hook needs): one it cannot name rings, so it is shown. */
		if ((c->state == 4 || c->state == 5) && c->direction == 1 && call_slots[c->index].identity[0] &&
		    contacts_call_screened(c->number)) { call_routed = true; continue; }
		if (c->state == 0 && !call_slots[c->index].since) call_slots[c->index].since = plat_now_ms();
		kept[count++] = *c;
	}
	if (!count) return;
	memcpy(call_list, kept, sizeof kept[0] * (size_t)count); call_count = count;
	const struct listed_call *s = NULL, *o = NULL;
	for (int i = 0; i < count; i++) if (!s || call_rank(call_list[i].state) < call_rank(s->state)) s = &call_list[i];
	for (int i = 0; i < count; i++)
		if (&call_list[i] != s && (!o || call_rank(call_list[i].state) < call_rank(o->state))) o = &call_list[i];
	if (call_active && call_pending == 1 && !call_shown_index && call_rank(s->state) && !calls_first("23")) {
		call_other = *s; call_other_refresh();        /* the call being added is not listed yet: it stays shown */
		return;
	}
	if (s->index != call_shown_index) {                /* another call comes to the front */
		bool rang = call_active && call_ringing();
		call_shown_index = s->index;
		call_number[0] = 0; call_answer_until = 0; call_ending = false;
		call_connected_at = call_slots[s->index].since;
		call_options_close();
		if (call_active && (s->state == 4 || s->state == 5)) {   /* a new waiting call: an earlier Silence is over */
			ring_silenced = false; unlink("/run/flip-ui/call-silenced");
		}
		if (rang) missed_refresh();                    /* the ringing call left: the call log says if it was missed */
	}
	if (s->state == 0) call_tones_index((unsigned)s->index);
	update_call(s->state, s->number, s->name);
	if (!call_active) return;
	snprintf(call_origin, sizeof call_origin, "%s", call_slots[s->index].identity);
	if (call_connected_at) call_slots[s->index].since = call_connected_at;
	call_other = o ? *o : (struct listed_call){0};
	call_other_refresh();
}
static void call_event(const char *event)
{
	if (!strcmp(event, "+FLIPCALL: idle")) {
		if (call_routed && !call_active) missed_refresh();
		call_routed = false;
		memset(call_slots, 0, sizeof call_slots);
		update_call(-1, NULL, NULL); return;
	}
	struct listed_call line = {0};
	if (sscanf(event, "+FLIPCALL: %d,%d,%d,\"%63[^\"]\",\"%63[^\"]\"", &line.state, &line.direction, &line.index, line.number, line.name) < 3 ||
	    line.state < 0 || line.state > 5 || line.index < 1 || line.index > 32) return;
	char *identity = call_slots[line.index].identity;
	if (event_origin ? strcmp(identity, event_origin) != 0 : strcmp(call_slots[line.index].number, line.number) != 0) {
		memset(&call_slots[line.index], 0, sizeof call_slots[0]);          /* another call on this index */
		if (event_origin) snprintf(identity, sizeof call_slots[0].identity, "%s", event_origin);
	}
	snprintf(call_slots[line.index].number, sizeof call_slots[0].number, "%s", line.number);
	struct listed_call list[8]; int n = calls_snapshot_read(list, 8);
	if (n < 0) { list[0] = line; n = 1; }
	calls_show(list, n);
}
static void ecbm_tick(void);
static bool ecbm_on(void);
static const char *modem_events_path(void)
{
	const char *fixture = getenv("FLIPUI_EVENTS");
	return fixture ? fixture : "/run/flip-modem.events";
}
/* "<index>,<identity>": the identity of the next +FLIPCALL line of that index (rild-callctl.h's format). */
static void call_identity_line(const char *text)
{
	int index = 0, used = 0;
	if (sscanf(text, "%2d,%n", &index, &used) != 1 || !used || index < 1 || index > 32) return;
	const char *identity = text + used; size_t run = strspn(identity, "0123456789abcdef");
	size_t sequence = run == 16 && identity[16] == '.' ? strspn(identity + 17, "0123456789") : 0;
	if (!sequence || sequence > 9 || identity[17 + sequence]) return;
	snprintf(call_identities[index], sizeof call_identities[index], "%s", identity);
}
/* Hands every complete record of F from POS on to its consumer; returns the offset after the last one. An
 * incomplete final record stays for the next read; one longer than a line buffer is dropped whole. */
static long modem_events_read(FILE *f, long pos, bool *discard_line)
{
	if (fseek(f, pos, SEEK_SET)) return pos;
	char line[512];
    for(;;){
        long start=ftell(f);if(!fgets(line,sizeof line,f))break;
        /* Judged by the bytes actually consumed: a NUL inside a record would hide the rest from the string functions. */
        long consumed=ftell(f)-start;if(consumed<=0 || consumed>=(long)sizeof line)break;
        bool complete=line[consumed-1]=='\n',bad=memchr(line,0,(size_t)consumed)!=NULL;
        if((*discard_line)){if(complete)(*discard_line)=false;continue;}
        if(!complete){
            if(consumed==(long)sizeof line-1){(*discard_line)=true;continue;} /* drop the whole oversized record */
            fseek(f,start,SEEK_SET);break;      /* retain an incomplete final record for the next read */
        }
        if(bad)continue;                        /* a record with a NUL, whole now: dropped once, tail included */
		line[strcspn(line, "\r\n")] = 0;
		const char *ev = strchr(line, ' ');
		ev = ev ? ev + 1 : line;
		if (!strncmp(ev, "+FLIPCALLID: ", 13)) {
			call_identity_line(ev + 13);
		} else if (!strncmp(ev, "+FLIPCALL:", 10)) {
			int index = 0; sscanf(ev, "+FLIPCALL: %*d,%*d,%d,", &index);
			if (index >= 1 && index <= 32 && call_identities[index][0]) {   /* the record just before names it */
				event_origin = call_identities[index]; call_event(ev); event_origin = NULL; call_identities[index][0] = 0;
			} else {
				if (!strcmp(ev, "+FLIPCALL: idle")) memset(call_identities, 0, sizeof call_identities);
				call_event(ev);
			}
		} else if (!strcmp(ev, "+FLIPRADIO: stock backend ready")) {
			call_origin[0] = 0;               /* a restarted adapter gives its calls new identities */
			memset(call_identities, 0, sizeof call_identities);
		} else if (!strcmp(ev, "+FLIPRADIO: lost")) {
			/* the adapter died (flip-call-event, from the supervisor): its calls are over, as stock ends them when
			 * the RIL connection drops; a call the modem kept is reported again by the next adapter */
			memset(call_identities, 0, sizeof call_identities);
			call_event("+FLIPCALL: idle");
		} else if (!strncmp(ev, "+FLIPUSSD:", 10)) {
			service_event(ev);
		} else if (!strcmp(ev, "+FLIPSMS: received")) {
			sms_unread_refresh();
			shell_wake_for_notice();
			apps_message_alert();
			message_notifications_refresh(true);
			sms_update_visible();
		} else if (call_active && call_state >= 0 && call_state <= 3 &&
		           (!strcmp(ev, "RING") || !strncmp(ev, "+CRING:", 7) || !strncmp(ev, "+CLIP:", 6))) {
			/* a call beside this one: its +FLIPCALL record shows it, and the ring cadence (apps_tick) vibrates only
			 * beside a held call (stock rings then); a waiting call over an active one never vibrates */
		} else if (!strcmp(ev, "RING") || !strncmp(ev, "+CRING:", 7)) {
			if (!call_answer_until && !ring_silenced && apps_ringer_vibrates("call_vibration")) vibrate(800);
			show_incoming(NULL);
		} else if (!strncmp(ev, "+CLIP:", 6)) {
			char num[64] = "";
			sscanf(ev, "+CLIP: \"%63[^\"]\"", num);
			show_incoming(num);
		} else if (!strncmp(ev, "+FLIPECBM: ", 11) || !strncmp(ev, "+FLIPSCBM: ", 11)) {
			ecbm_tick();                          /* entered or exited: the notice and the row at once */
		} else if (!strcmp(ev, "+FLIPALERT: processed")) {
			alerts_refresh();
		} else if (!strcmp(ev, "NO CARRIER") && call_active) {
			call_finished();
		}
	}
    long next=ftell(f);
    return next<0?pos:next;
}
/* The journal was rotated (build/tools/flip-journal.h): the inode read last is final at "<path>.1". Its records
 * after POS are handed on before the new journal is read, so a rotation never loses an event. */
static void modem_events_retired(dev_t device, ino_t inode, long pos, const unsigned char *anchor, size_t anchor_size,
                                 bool *discard_line)
{
    char retired[PATH_MAX];
    if(snprintf(retired,sizeof retired,"%s.1",modem_events_path())>=(int)sizeof retired)return;
    int fd=open(retired,O_RDONLY|O_NONBLOCK|O_CLOEXEC|O_NOFOLLOW);
    struct stat identity;
    if(fd<0)return;
    if(fstat(fd,&identity) || !S_ISREG(identity.st_mode) || identity.st_dev!=device || identity.st_ino!=inode ||
       identity.st_size<pos){close(fd);return;}
    FILE *f=fdopen(fd,"r");if(!f){close(fd);return;}
    unsigned char previous[64];
    bool same=!anchor_size || (!fseek(f,pos-(long)anchor_size,SEEK_SET) && fread(previous,1,anchor_size,f)==anchor_size &&
                               !memcmp(previous,anchor,anchor_size));
    if(same)modem_events_read(f,pos,discard_line);
    fclose(f);
}
static void modem_events(void)
{
	static long pos = -1;
    static dev_t event_device;static ino_t event_inode;static bool discard_line;
    static unsigned char event_anchor[64];static size_t event_anchor_size;
	static bool snapshot_loaded;
	if (!snapshot_loaded) {
		struct listed_call list[8]; int n = calls_snapshot_read(list, 8);
		if (n >= 0) {
			for (int i = 0; i < n; i++) snprintf(call_slots[list[i].index].number, sizeof call_slots[0].number, "%s", list[i].number);
			if (n) calls_show(list, n);
			snapshot_loaded = true;
		}
	}
    int event_fd=open(modem_events_path(),O_RDONLY|O_NONBLOCK|O_CLOEXEC|O_NOFOLLOW);
    struct stat identity;
    if(event_fd<0){if(pos<0 && errno==ENOENT)pos=0;return;}
    if(fstat(event_fd,&identity) || !S_ISREG(identity.st_mode)){close(event_fd);return;}
    FILE *f=fdopen(event_fd,"r");if(!f){close(event_fd);return;}
    if(fseek(f,0,SEEK_END)){fclose(f);return;}long end=ftell(f);if(end<0){fclose(f);return;}
    bool replaced=event_device!=identity.st_dev || event_inode!=identity.st_ino || end<pos;
    if(!replaced && event_anchor_size){
        unsigned char previous[64];
        if(fseek(f,pos-(long)event_anchor_size,SEEK_SET) || fread(previous,1,event_anchor_size,f)!=event_anchor_size || memcmp(previous,event_anchor,event_anchor_size))replaced=true;
    }
    if(pos<0)pos=end;                         /* startup: restore current call state, skip old events */
    else if(replaced){
        if(event_device!=identity.st_dev || event_inode!=identity.st_ino)
            modem_events_retired(event_device,event_inode,pos,event_anchor,event_anchor_size,&discard_line);
        pos=0;discard_line=false;
    }
    event_device=identity.st_dev;event_inode=identity.st_ino;
	pos = modem_events_read(f, pos, &discard_line);
    event_anchor_size=pos<0?0:pos<64?(size_t)pos:64;
    if(event_anchor_size && (fseek(f,pos-(long)event_anchor_size,SEEK_SET) || fread(event_anchor,1,event_anchor_size,f)!=event_anchor_size))event_anchor_size=0;
	fclose(f);
}

void apps_tick(void)
{
	music_tick();
	plat_watch_modem_events(modem_events_path(), modem_events);
	clock_tick();
	alerts_tick();
	sim_lock_tick();
	settings_tick();
	time_t t = time(NULL);
	long long now = plat_now_ms();
	bt_pair_tick(now);
	ecbm_tick();
	if (!voicemail_read_at && !voicemail_reading) {          /* read once the SIM is there, before any list needs it */
		struct plat_modem modem; plat_modem_status(&modem);
		if (modem.sim == 1) voicemail_number_refresh();
	}
	if (call_answer_until && !call_pending && !call_ending && now >= call_answer_until) {
		call_answer_reset();
		call_softkeys();
		shell_toast("Call not connected");
	}
	if (call_state == 0 && call_state_label && call_connected_at) {
		long elapsed = (long)((now - call_connected_at) / 1000); if (elapsed < 0) elapsed = 0;
		/* one line in every state, so the name never moves: timer, then what is switched on */
		lv_label_set_text_fmt(call_state_label, "%ld:%02ld%s%s", elapsed / 60, elapsed % 60,
			call_muted ? "  \xC2\xB7  Muted" : "", call_speaker ? "  \xC2\xB7  Speaker" : bt_handsfree_audio() ? "  \xC2\xB7  Bluetooth" : "");
	}
	static long long last_ring;
	if (call_ringing() && !call_answer_until && !ring_silenced && !calls_first("023") && now - last_ring >= 3000) { if (apps_ringer_vibrates("call_vibration")) vibrate(800); last_ring = now; }
	struct tm tm;
	localtime_r(&t, &tm);
	char hm[8], date[32];
	shell_format_time(hm, sizeof hm, &tm, false);
	strftime(date, sizeof date, "%A, %d %B", &tm);
	if (idle_time) {
		lv_label_set_text(idle_time, hm);
		lv_label_set_text(idle_date, date);
		lv_label_set_text(idle_ampm, shell_24_hour_time() ? "" : tm.tm_hour < 12 ? "AM" : "PM");
	}
}

/* Call deadlines and the call timer are per second, on either display or none:
 * ring cadence, answer timeout, the elapsed time. */
bool apps_needs_seconds(void)
{
	return call_active || call_answer_until || ecbm_on();   /* the ended page closes on its own LVGL timer */
}

void outer_draw(void)
{
 time_t t=time(NULL);struct tm tm;localtime_r(&t,&tm);
 char hm[8],full[20],date[24],counters[64]="",power[32];shell_format_time(hm,sizeof hm,&tm,false);
 const char *ampm=shell_24_hour_time()?"":tm.tm_hour<12?"AM":"PM";
 snprintf(full,sizeof full,"%s%s%s",hm,ampm[0]?" ":"",ampm);
 if(call_active){
  char elapsed[24]="";if(call_state==0 && call_connected_at){long seconds=(plat_now_ms()-call_connected_at)/1000;if(seconds<0)seconds=0;snprintf(elapsed,sizeof elapsed,"%ld:%02ld",seconds/60,seconds%60);}
  outer_card(LV_SYMBOL_CALL,call_name(call_number),call_ringing()?call_answer_until?"Connecting...":"Incoming call":call_state==2 || call_state==3?"Calling":call_state==1?"On hold":elapsed,full);return;
 }
 if(clock_outer(full))return;
 if(camera_outer_draw())return;
 if(alerts_unread()){outer_card(LV_SYMBOL_WARNING,alerts_outer_title(),"",full);return;}
 bool hidden=lock_hides_notifications();    /* calls, alarms and alerts still show (stock full-screen ones) */
 shell_battery_text(power,sizeof power,plat_battery(),plat_battery_status());
 if(!hidden && !shell_outer_notice()){      /* what plays goes before notices, except while a new one is told; they are marks beside the picture */
  if(music_outer_draw(full,power,missed_calls && new_messages?LV_SYMBOL_CALL "\n" LV_SYMBOL_ENVELOPE:missed_calls?LV_SYMBOL_CALL:new_messages?LV_SYMBOL_ENVELOPE:""))return;
 }
 if(!hidden && low_battery_unseen()){
  char level[24];low_battery_text(level,sizeof level);
  outer_card(LV_SYMBOL_BATTERY_EMPTY,"Battery is low",level,full);return;
 }
 const char *heading,*told;char detail[300];
 if(!hidden && bt_receive_unseen(&heading,detail,sizeof detail)){outer_card(LV_SYMBOL_BLUETOOTH,heading,detail,full);return;}
 if(!hidden && web_notice_unseen(&heading,&told)){outer_card(LV_SYMBOL_BELL,heading,told,full);return;}
 if(!hidden && visual_voicemail_unseen()){outer_card(LV_SYMBOL_CALL,"New voicemail",visual_voicemail_newest(),full);return;}
 if(!hidden && missed_calls && (!message_notifications_count() || !message_newer())){
  char title[160],text[48];missed_text(title,sizeof title,text,sizeof text);outer_card(LV_SYMBOL_CALL,title,text,full);return;
 }
 if(!hidden && message_notifications_count()){outer_card(LV_SYMBOL_ENVELOPE,message_notifications_sender(),message_notifications_preview(),full);return;}
 if(!hidden && music_outer_draw(full,power,""))return;
 strftime(date,sizeof date,"%a %d %b",&tm);
 if(!hidden){
  if(missed_calls)snprintf(counters,sizeof counters,"%s %u",LV_SYMBOL_CALL,missed_calls);
  if(new_messages){size_t used=strlen(counters);snprintf(counters+used,sizeof counters-used,"%s%s %u",used?"   ":"",LV_SYMBOL_ENVELOPE,new_messages);}
 }
 {                                    /* the ringer mode, as the main display's status bar shows it */
  int mode=apps_ringer_mode();size_t used=strlen(counters);
  if(mode!=RINGER_NORMAL)snprintf(counters+used,sizeof counters-used,"%s%s",used?"   ":"",mode==RINGER_VIBRATE?"Vibrate":"Silent");
 }
 outer_clock(hm,ampm,date,counters,power);
}

/* The missed count is the call log's: read when a ringing call ends, when a decline's reply comes, after the
 * missed calls are seen and at startup. A count asked for before the calls were marked seen is stale. */
static unsigned missed_epoch;
static struct job_once missed_job;            /* flip-call-log missed-newest, one at a time */
/* "COUNT<tab>ID<tab>STARTED<tab>NUMBER": the unread missed calls and the newest one. A newest call the interface has
 * not seen before, logged while the lid is closed, is shown on the notice when it opens (not at startup: stock does
 * not alert again after a restart). */
static void missed_loaded_line(const char *output)
{
	char *end; unsigned long count = strtoul(output, &end, 10);
	if (end == output || count >= 100000 || *end != '\t') return;
	char id[sizeof missed_id] = "", number[sizeof missed_number] = ""; const char *field = end + 1;
	size_t n = strcspn(field, "\t\n"); if (n >= sizeof id || field[n] != '\t') return;
	memcpy(id, field, n); field += n + 1;
	long long started = strtoll(field, &end, 10); if (end == field || *end != '\t') return;
	field = end + 1; n = strcspn(field, "\t\n"); if (n >= sizeof number || strchr(field, '\\')) return;   /* numbers have no escapes */
	memcpy(number, field, n);
	/* Whether it came while the lid was closed is the lid when the call ended, not now: the reply can come after
	 * the lid reopened, and then the notice is shown on its arrival (it missed the opening). */
	bool fresh = count && strcmp(id, missed_id) && missed_loaded && missed_closed_at_end;
	if (fresh) missed_unseen = true;
	if (!count) missed_unseen = false;
	bool changed = count != missed_calls || strcmp(id, missed_id);
	missed_calls = (unsigned)count; missed_at = (time_t)started; missed_loaded = true;
	snprintf(missed_id, sizeof missed_id, "%s", id); snprintf(missed_number, sizeof missed_number, "%s", number);
	if (changed) { apps_notifications_changed(); outer_draw(); }
	if (fresh && !plat_lid_closed() && !call_active) lid_opened_notice();
}
static void missed_count_loaded(int status, const char *output, void *user)
{
	bool again = job_once_done(&missed_job);
	if (!status && (uintptr_t)user == missed_epoch) missed_loaded_line(output);
	if (again) missed_refresh();
}
static void missed_refresh(void)
{
	if (!job_once_start(&missed_job)) return;
	const char *args[] = {"flip-call-log", "missed-newest", NULL};
	job_run_argv(args, missed_count_loaded, (void *)(uintptr_t)missed_epoch, true);
}
static void missed_seen_done(int status, const char *output, void *user) { (void)status; (void)output; (void)user; missed_refresh(); }
static void missed_calls_seen(void)
{
	missed_calls = 0; missed_epoch++; missed_unseen = false; missed_id[0] = 0;
	const char *seen[] = {"flip-call-log", "seen", NULL}; job_run_argv(seen, missed_seen_done, NULL, true);
}
void apps_start(void)
{
	page_t *p = page_push("");
	if (!p) { plat_exit_code = 1; return; }
	missed_refresh();
	sms_unread_refresh();
	wallpaper_attach(p);
	p->sk_left = "Notifications"; p->sk_mid = "Menu"; p->sk_right = "Shortcuts";
	p->on_left = open_notifications; p->on_right = open_shortcuts; p->on_key = idle_key;
	lv_obj_set_flex_align(p->root, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
	page_clock_face(p, true, &idle_time, &idle_ampm, &idle_date);
	apps_theme_changed();
	page_refresh_softkeys();
	if(getenv("FLIPUI_MOCK")) {
		const char *argv[]={"wpa_cli","-i","wlan0","status",NULL};
		job_run_argv(argv,net_status_cb,NULL,false);
	} else plat_watch_wifi(shell_set_wifi);
	alerts_refresh();
	clock_start();
	apps_tick();
	outer_draw();          /* ready for when the lid closes */
}

/* ============================================================ app grid */
typedef void (*app_fn)(void);
static void app_phone(void) { apps_open_dialer(-1); }
static void app_messages(void) { apps_open_messages(); }
static void app_wifi(void);
static void app_bt(void);
static void bt_open(bool saved,char *files);
static void app_settings(void) { settings_open(); }
static void app_terminal(void) {terminal_open();}
static void app_files(void);
static void app_power(void);
static void app_clock(void) { clock_open(); }

static const struct { const char *icon, *name; app_fn fn; bool advanced; } APPS[] = {      /* advanced: not in Minimal mode */
	{ LV_SYMBOL_CALL, "Phone", app_phone },
	{ LV_SYMBOL_ENVELOPE, "Messages", app_messages },
	{ FLIP_SYMBOL_PERSON, "Contacts", contacts_open },
	{ LV_SYMBOL_KEYBOARD, "Terminal", app_terminal, true },
	{ LV_SYMBOL_DIRECTORY, "Files", app_files },
	{ LV_SYMBOL_SETTINGS, "Settings", app_settings },
	{ FLIP_SYMBOL_CAMERA, "Camera", camera_open },
	{ LV_SYMBOL_IMAGE, "Gallery", gallery_open },
	{ LV_SYMBOL_BELL, "Clock", app_clock },
	{ LV_SYMBOL_AUDIO, "Music", music_open },
	{ LV_SYMBOL_PLUS, "Calculator", calculator_open },    /* stock apps; last, so the others keep their digit keys */
	{ LV_SYMBOL_EDIT, "Note", note_open },
	{ FLIP_SYMBOL_MIC, "Recorder", media_recorder },
	{ FLIP_SYMBOL_RADIO, "Radio", radio_open, true },     /* internet radio */
	{ FLIP_SYMBOL_GLOBE, "Browser", web_open, true },
	{ FLIP_SYMBOL_VOICEMAIL, "Voicemail", visual_voicemail_open },
};

static void app_clicked(lv_event_t *e) { ((app_fn)lv_event_get_user_data(e))(); }
/* The app table for the Menu (menu.c): how many, whether this phone offers one now, each one's name, icon and launch. */
unsigned apps_count(void) { return sizeof APPS / sizeof APPS[0]; }
bool apps_offered(unsigned app)
{
	static int radio = -1, browser = -1, voicemail = -1;
	if (voicemail < 0) voicemail = plat_file_exists("FLIPUI_MOCK", "/usr/local/sbin", "flip-vvm");
	if (browser < 0) browser = plat_file_exists("FLIPUI_MOCK", "/usr/local/sbin", "flip-browser");
	if (radio < 0) radio = plat_file_exists("FLIPUI_MOCK", "/usr/local/bin", "flip-ffmpeg-live");
	if (app >= apps_count() || (APPS[app].advanced && minimal_mode())) return false;
	if (APPS[app].fn == web_open) return browser;       /* these only on a phone with their programs */
	if (APPS[app].fn == visual_voicemail_open) return voicemail;
	return radio || APPS[app].fn != radio_open;
}
const char *apps_name(unsigned app) { return app < apps_count() ? APPS[app].name : ""; }
const char *apps_icon(unsigned app) { return app < apps_count() ? APPS[app].icon : ""; }
void apps_launch(unsigned app) { if (apps_offered(app)) APPS[app].fn(); }
bool apps_offers(void (*open)(void)) { for (unsigned app = 0; app < apps_count(); app++) if (APPS[app].fn == open) return apps_offered(app); return false; }
void apps_open_browser(void) { if (apps_offers(web_open)) web_open(); }     /* its key */

static void notification_calls(lv_event_t *e) { (void)e; call_history_open(true); }
static void notification_alerts(lv_event_t *e) { (void)e; alerts_open(); }
static void notifications_clear(page_t *p)
{
	missed_calls_seen();
	message_notifications_clear();
	alerts_clear();
	clock_notifications_clear();
	voicemail_notice_clear(); low_battery_row_clear(); bt_receive_row_clear(); web_notice_clear();
	page_pop();
	open_notifications(page_top());
}
/* The callback modes after an emergency call or text: the network may call or text back. Stock: TeleService
 * EmergencyCallbackModeService / EmergencyCallbackModeExitDialog (the IMS wording) and, on OP12, Op12SCBMService /
 * Op12SCBMExitDialog for the SMS one. While the radio adapter publishes a mode, Notifications holds an ongoing row with
 * the time left counting down (its end: /run/flip-device/<mode>-ends; none while a call stops the emergency one's
 * time), first in the list, which Clear all leaves; when it begins, a notice; Open asks to leave it with stock's
 * question, and asks the radio; the mode ends on the radio's word. */
struct callback_mode {
	const char *flag, *ends, *title, *entered, *stopped, *question, *exiting, *request;
	int was;                                       /* -1 until first seen: the state at start gets no notice */
};
static struct callback_mode callback_modes[] = {
	{"ecbm", "ecbm-ends", "Emergency Callback Mode", "Entered Emergency Callback Mode",
	 "The phone is in emergency callback mode",
	 "The phone will be in emergency callback mode for %ld:%02ld minute%s.\nDo you want to exit now?",
	 "Exiting Emergency Callback mode", "AT+FLIPECBM=0\n", -1},
	/* stock's title, "Emergency SMS Callback Mode", is cut on this screen, and its question runs past the three lines
	 * a confirmation shows: the same words, shortened */
	{"scbm", "scbm-ends", "SMS Callback Mode", "Entered Emergency SMS Callback Mode",
	 "Emergency SMS Callback Mode",
	 "In Emergency SMS Callback mode for %ld:%02ld minute%s.\nDo you want to exit now?",
	 "Exiting Emergency SMS Callback mode", "AT+FLIPSCBM=0\n", -1},
};
#define CALLBACK_MODES (sizeof callback_modes / sizeof callback_modes[0])
#define CALLBACK_FULL_S 300                       /* stock's 5 minutes (ecm_exit_timer, Op12SCBMService) */
static bool callback_mode_on(const struct callback_mode *m) { return plat_device_flag(m->flag); }
static bool ecbm_on(void)                         /* any callback mode */
{
	for (size_t i = 0; i < CALLBACK_MODES; i++) if (callback_mode_on(&callback_modes[i])) return true;
	return false;
}
static long callback_mode_left(const struct callback_mode *m)   /* seconds left, or -1 while its time is stopped */
{
	long long ends = plat_device_number(m->ends);
	if (ends <= 0) return -1;
	long long left = ends - (long long)time(NULL);
	return left < 0 ? 0 : (long)left;
}
static void callback_mode_exit_done(int status, const char *output, void *user)
{
	(void)user;
	if (status || !output || !strstr(output, "OK")) shell_toast_outcome("Could not exit");
}
static void callback_mode_exit(void *user)
{
	const struct callback_mode *m = user;
	static const char *const client[] = {"flip-modemd", "-c-", NULL};
	shell_toast(m->exiting);
	job_run_argv_input(client, m->request, strlen(m->request), callback_mode_exit_done, NULL, false);
}
static void callback_mode_open(struct callback_mode *m)
{
	if (!callback_mode_on(m)) return;
	long left = callback_mode_left(m); if (left < 0) left = CALLBACK_FULL_S;
	char text[200];
	snprintf(text, sizeof text, m->question, left / 60, left % 60, left / 60 == 1 ? "" : "s");
	page_confirm_choice(m->title, text, "Exit", callback_mode_exit, NULL, m, false);
}
static void callback_mode_chosen(bool open, unsigned mode) { if (open) callback_mode_open(&callback_modes[mode]); }
static void callback_mode_clicked(lv_event_t *e) { callback_mode_open(lv_event_get_user_data(e)); }
static void ecbm_rows(page_t *p, lv_obj_t *list)
{
	for (size_t i = 0; i < CALLBACK_MODES; i++) {
		struct callback_mode *m = &callback_modes[i];
		if (!callback_mode_on(m)) continue;
		long left = callback_mode_left(m);
		char text[48];                        /* the countdown, as stock's chronometer, under the title */
		if (left >= 0) snprintf(text, sizeof text, "%ld:%02ld", left / 60, left % 60);
		else snprintf(text, sizeof text, "%s", m->stopped);
		lv_obj_t *item = page_notice_row(p, list, LV_SYMBOL_WARNING, m->title, text, "", false, NULL,
		                                 callback_mode_clicked, m);
		page_text_role(lv_obj_get_child(item, 0), PAGE_TEXT_ALERT);
	}
}
/* Every second while in a mode, and on the adapter's word: the notice when one begins, the rows' countdown. */
static void ecbm_tick(void)
{
	bool changed = false;
	for (size_t i = 0; i < CALLBACK_MODES; i++) {
		struct callback_mode *m = &callback_modes[i];
		int on = callback_mode_on(m);
		if (m->was < 0) { m->was = on; changed |= on; continue; }
		if (on && !m->was) { shell_wake_for_notice(); shell_notice_show("Callback mode", m->entered, callback_mode_chosen, (unsigned)i); }
		if (!on && m->was) shell_notice_dismiss(callback_mode_chosen, (unsigned)i);
		changed |= on || m->was;
		m->was = on;
	}
	if (changed) apps_notifications_changed();
}
/* Everything Notifications has a row for; a row that stands for several (missed calls, alerts, voicemails) as many. */
unsigned apps_notifications_count(void)
{
	int voicemails = voicemail_notice_shown() ? voicemail_waiting() : 0;
	return message_notifications_count() + missed_calls + alerts_unread() + clock_missed_count() + web_notice_count() +
	       (voicemails < 0 ? 1 : (unsigned)voicemails) + ecbm_on() + low_battery_row_shown() + bt_receive_row_shown();
}
static void notifications_refresh(page_t *p)
{
	/* rebuilt every second while a callback mode counts down, and on every notice: the reader keeps their row */
	struct page_place place = page_place_note(p);
	lv_obj_clean(p->root); p->list = NULL;
	p->sk_left = ""; p->on_left = NULL; p->sk_mid = "";
	if (!apps_notifications_count()) page_empty(p->root,message_notifications_state()<0?"Notifications unavailable":message_notifications_state()==0?"Loading":"No notifications");
	else {
		bool clearable = message_notifications_count() || missed_calls || alerts_unread() || clock_missed_count() ||
		                 voicemail_notice_shown() || low_battery_row_shown() || bt_receive_row_clearable() || web_notice_count();
		p->sk_left = clearable ? "Clear all" : ""; p->sk_mid = "Open";
		p->on_left = clearable ? notifications_clear : NULL;
		lv_obj_t *list = page_list(p);
		ecbm_rows(p, list);                              /* ongoing: first, and Clear all leaves them */
		bt_receive_row(p, list);
        if(message_notifications_state()<0)page_info_row(list,"Messages","Unavailable");
		char label[64];
		if (alerts_unread()) {
			snprintf(label, sizeof label, "Emergency alerts (%u)", alerts_unread());
			list_item(p, list, LV_SYMBOL_BELL, label, notification_alerts, NULL);
		}
        message_notifications_rows(p,list);
		web_notice_rows(p, list);
		if (missed_calls) {              /* who and when, as a message row: one call by name, several by count */
			char title[160], when[16] = "";
			const char *who = call_name(missed_number);
			if (missed_calls > 1) snprintf(title, sizeof title, "%u missed calls", missed_calls);
			else snprintf(title, sizeof title, "%s", missed_id[0] ? who : "Missed call");
			if (missed_at) apps_when_short(when, sizeof when, missed_at);
			lv_obj_t *item = page_notice_row(p, list, LV_SYMBOL_CALL, title,
			                                 missed_calls > 1 && missed_id[0] ? who : "Missed call", when, true, NULL, notification_calls, NULL);
			page_text_role(lv_obj_get_child(item, 0), PAGE_TEXT_ALERT);
		}
		clock_notification_rows(p, list);
		voicemail_notice_row(p, list);
		low_battery_row(p, list);
		page_place_restore(p, place, NULL);
	}
	page_refresh_softkeys();
}

static void notifications_shown(page_t *p){notifications_refresh(p);message_notifications_refresh(false);sms_unread_refresh();}
/* The notification centre, known by identity: Settings > Notifications has the same title, and a late snapshot
 * must never rebuild that page (queue 47: it freed the focused setting row). */
static page_t *notifications_page;
static page_t *inbox;
static void inbox_shown(page_t *p);
static void notifications_destroyed(page_t *p) { if (notifications_page == p) notifications_page = NULL; }
static void open_notifications(page_t *parent)
{
	(void)parent;
	page_t *p = page_push("Notifications");
	if (!p) return;
	p->rises = true;
	notifications_page = p;
	p->on_show = notifications_shown;
	p->on_destroy = notifications_destroyed;
	notifications_shown(p);
}
void apps_notifications_changed(void)
{
	if (notifications_page && page_top() == notifications_page) notifications_refresh(notifications_page);
	else if (inbox && page_top() == inbox) inbox_shown(inbox);
	else page_refresh_softkeys();                   /* the count at Home's bell */
}

static const char *shortcuts_path(void)
{
	static char path[512];
	snprintf(path, sizeof path, "%s/shortcuts", settings_directory());
	return path;
}
static unsigned shortcut_mask(void)
{
	FILE *f = fopen(shortcuts_path(), "r");
	unsigned mask = 0;
	char line[64];
	while (f && fgets(line, sizeof line, f)) {
		line[strcspn(line, "\r\n")] = 0;
		for (unsigned i = 0; i < sizeof APPS / sizeof APPS[0]; i++)
			if (!strcmp(line, APPS[i].name)) mask |= 1u << i;
	}
	if (f) fclose(f);
	return mask;
}
static void shortcuts_add(page_t *p);
static bool shortcuts_save(unsigned mask)
{
	char value[1024]="";size_t used=0;
	for (unsigned i = 0; i < sizeof APPS / sizeof APPS[0]; i++)
		if(mask & (1u << i)) {
			int n=snprintf(value+used,sizeof value-used,"%s\n",APPS[i].name);
			if(n<0 || (size_t)n>=sizeof value-used){shell_toast("Could not save");return false;}used+=(size_t)n;
		}
	return plat_write_file(shortcuts_path(),value);
}
static void shortcut_added(lv_event_t *e)
{
	if (!shortcuts_save(shortcut_mask() | 1u << (uintptr_t)lv_event_get_user_data(e))) return;
	page_pop(); page_pop(); open_shortcuts(page_top());
}
static void shortcut_add(void *unused) { (void)unused; shortcuts_add(page_top()); }
static void shortcut_remove(void *index)
{
	if (!shortcuts_save(shortcut_mask() & ~(1u << (uintptr_t)index))) return;
	page_pop(); open_shortcuts(page_top());
}
static void shortcut_options(void *index)
{
	page_options((const struct page_option[]){{LV_SYMBOL_PLUS, "Add", shortcut_add}, {LV_SYMBOL_TRASH, "Remove", shortcut_remove}}, 2, index);
}
static const struct page_row_keys shortcut_keys = {.options = shortcut_options};
static void shortcuts_add(page_t *parent)
{
	page_t *p = page_push("Add shortcuts");
	if (!p) return;
	lv_obj_t *list = page_list(p);
	unsigned mask = shortcut_mask();
	for (unsigned i = 0; i < sizeof APPS / sizeof APPS[0]; i++)
		if (!(mask & (1u << i)) && apps_offered(i)) list_item(p, list, APPS[i].icon, APPS[i].name,
			shortcut_added, (void *)(uintptr_t)i);
	if (lv_obj_get_child_count(list) == 0) { page_label(p->root, "All apps added", NULL); p->sk_mid = ""; }
	page_refresh_softkeys();
}
static bool shortcuts_empty_key(page_t *p, int code)
{
	if (code != K_OK) return false;
	shortcuts_add(p); return true;
}
static void open_shortcuts(page_t *parent)
{
	page_t *p = page_push("Shortcuts");
	if (!p) return;
	p->rises = true;
	unsigned mask = shortcut_mask();
	for (unsigned i = 0; i < apps_count(); i++) if (!apps_offered(i)) mask &= ~(1u << i);   /* kept in the file, not shown */
	p->sk_mid = "Open";
	if (!mask) {
		/* empty: the only action goes on the centre key, and the state is centred like Gallery's */
		p->sk_mid = "Add"; p->on_key = shortcuts_empty_key;
		lv_obj_set_flex_align(p->root, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
		page_empty(p->root, "No shortcuts");
	} else {
		lv_obj_t *list = page_list(p);
		for (unsigned i = 0; i < sizeof APPS / sizeof APPS[0]; i++)
			if (mask & (1u << i)) page_row_keys(list_item(p, list, APPS[i].icon, APPS[i].name, app_clicked, (void *)APPS[i].fn),
			                                    &shortcut_keys, (void *)(uintptr_t)i);
	}
	page_refresh_softkeys();
}

static void open_apps(page_t *parent) { (void)parent; menu_open(); }

/* =============================================================== phone */
enum { DIAL_MATCHES=3 };
struct dial_context {
 struct dial_context *next;
 page_t *page;
 lv_obj_t *input,*matches;                 /* matches: the contacts for the digits typed, under the number */
 struct dial_match found[DIAL_MATCHES];
 lv_timer_t *zero_timer;
 long long hold_pressed_at;
 uint32_t zero_cursor;
 int hold_key;
 bool checking, voicemail;
 bool beside;                              /* opened by Add call, beside a call: that call is no reason to stop */
 char number[MMI_DIAL_MAX+1];
};
static struct dial_context *dialers;
static void dial_history(page_t *p) { (void)p; if(!sim_lock_restricted())call_history_open(false); }
#define DIAL_NOT_EMERGENCY "Emergency call is not available on this number"   /* stock not_emergency_number */
static void dial_voice(const char *num)
{
 const char *digits = num[0] == '+' ? num + 1 : num;
 if (!digits[0] || strlen(num) > 40 || strspn(digits,"0123456789*#") != strlen(digits)) {
  shell_toast("Invalid number"); return;
 }
 static char held[32];
 const char *hold=NULL;
 if(call_active) {               /* Add call: the call shown is held first (flip-call dial --hold), then shown aside */
  if(call_count>1 || call_ending || call_pending || (call_state!=0 && call_state!=1) || (call_state==0 && !call_origin[0])) {
   shell_toast("Can't add call");show_call();return;
  }
  if(call_state==0) {snprintf(held,sizeof held,"%s",call_origin);hold=held;}
  call_other=(struct listed_call){.index=call_shown_index,.state=1};
  snprintf(call_other.number,sizeof call_other.number,"%s",call_number);
  call_shown_index=0;call_origin[0]=0;call_connected_at=0;call_answer_until=0;
 }
 snprintf(call_number,sizeof call_number,"%s",num);
 update_call(2,num,NULL);
 if(hold || call_other.index) {call_other_refresh();show_call();}
 const char *argv[]={"flip-call","dial",num,hold?"--hold":NULL,hold,NULL};
 call_action(argv,1);
}
static void dial_voicemail(page_t *p);
static void dial_classified(struct dial_context *c,bool emergency)
{
 if(emergency) { dial_voice(c->number); return; }      /* the radio leaves airplane mode for it (stock RadioOnHelper) */
 if(sim_lock_restricted()) {shell_toast(DIAL_NOT_EMERGENCY);return;}   /* stock EmergencyDialer while the SIM is locked */
 /* with Wi-Fi calling registered the call goes over Wi-Fi, airplane mode or not (stock) */
 if(settings_read_int("flight_mode",0)==1 && !plat_device_flag("vowifi")) {shell_toast("Airplane mode is on");return;}
 if(!strcmp(c->number,"1")) {dial_voicemail(c->page);return;}
 if(!strcmp(c->number,"*#07#")) {settings_open_elabel();return;}   /* a local page: never sent to a network */
 struct dial_policy policy;
 const char *path=getenv("FLIP_DIAL_POLICY");
 bool known=dial_policy_load(path ? path:DIAL_POLICY_PATH,&policy)==0;
 struct mmi_context context={.two_digit_numbers=policy.two_digit,.feature_access_codes=policy.feature_codes};
 struct mmi result;
 if(mmi_classify(c->number,known ? &context:NULL,&result)) {shell_toast("Invalid code");return;}
 /* A missing policy is not an empty carrier policy. Preserve unambiguous
  * voice calls, but never guess the route of an ambiguous service string. */
 if(!known && result.kind!=MMI_CALL) {shell_toast("Unavailable");return;}
 if(result.kind==MMI_CALL)dial_voice(result.text);
 else if(result.kind==MMI_USSD)service_open(result.text);
 else shell_toast("Not supported"); /* typed supplementary-service and CLIR screens remain separate work */
}
/* Is NUMBER an emergency number? Asked of the radio, whose answer dial_emergency_said reads (false: none). False: it cannot be one.
 * The native emergency-number ABI permits16 characters and a leading '+': a longer string or '+' in an MMI field cannot match that list. */
static bool dial_ask_emergency(const char *number,job_cb answered,void *user)
{
 if(strlen(number)>ECC_NUMBER_MAX || strchr(number+1,'+'))return false;
 char payload[64];int size=snprintf(payload,sizeof payload,"AT+FLIPECC=%s\n",number);
 static const char *const client[]={"flip-modemd","-c-",NULL};
 job_run_argv_input(client,payload,(size_t)size,answered,user,false);
 return true;
}
static bool dial_emergency_said(const char *output,bool *emergency)
{
 static const char yes[]="{\"candidate\":true,",no[]="{\"candidate\":false,";
 *emergency=output && !strncmp(output,yes,sizeof yes-1);
 return *emergency || (output && !strncmp(output,no,sizeof no-1));
}
static void dial_checked(int status,const char *output,void *user)
{
 struct dial_context *c=dialers;
 while(c && c!=user)c=c->next;
 if(!c || !c->checking)return;
 c->checking=false;
 if(page_top()!=c->page || strcmp(lv_textarea_get_text(c->input),c->number))return;
 bool emergency=false;
 if(status || !dial_emergency_said(output,&emergency)) {
  shell_toast("Could not call");return;
 }
 dial_classified(c,emergency);
}
static void dial_voicemail_cancel(page_t *p)
{
 struct dial_context *c=p->ctx;
 if(!c->voicemail)return;
 c->voicemail=c->checking=false;
 job_cancel_user(c);
 page_busy(p,NULL,NULL);
}
static void dial_voicemail_loaded(int status,const char *output,void *user)
{
 struct dial_context *c=dialers;
 while(c && c!=user)c=c->next;
 if(!c || !c->voicemail)return;
 c->voicemail=c->checking=false;
 page_busy(c->page,NULL,NULL);
 if(page_top()!=c->page || !plat_screen_on() || plat_lid_closed() || shell_end_pressed() || (call_active && !c->beside) ||
    strcmp(lv_textarea_get_text(c->input),"1"))return;
 if(status==2 && !output[0]) {shell_toast("Voicemail number not set");return;}
 size_t length=strcspn(output,"\n");
 if(status || !length || length>40 || strcmp(output+length,"\n")) {
  shell_toast("Voicemail unavailable");return;
 }
 char number[41];memcpy(number,output,length);number[length]=0;
 voicemail_number_set(number,length);
 dial_voice(number);
}
static void dial_voicemail(page_t *p)
{
 struct dial_context *c=p->ctx;
 if(c->checking || (call_active && !c->beside))return;
 static const char *const command[]={"flip-voicemail-number",NULL};
 c->voicemail=c->checking=true;
 page_busy(p,"Voicemail...",dial_voicemail_cancel);
 job_run_argv(command,dial_voicemail_loaded,c,false);
}
static void dial_call(page_t *p)
{
 struct dial_context *c=p->ctx;
 if(c->checking) {shell_toast("In progress");return;}
 const char *num=lv_textarea_get_text(c->input);size_t length=strlen(num);
 if(!length) {shell_toast("No number");return;}
 if(length>MMI_DIAL_MAX || !strcmp(num,"+") || strspn(num,"+0123456789*#")!=length) {shell_toast("Invalid number");return;}
 snprintf(c->number,sizeof c->number,"%s",num);
 c->checking=dial_ask_emergency(num,dial_checked,c);
 if(!c->checking)dial_classified(c,false);
}

#define DIAL_HOLD_MS 500
static void dial_hold_cancel(page_t *p)
{
 struct dial_context *c=p->ctx;
 if(c->zero_timer)lv_timer_delete(c->zero_timer);
 c->zero_timer=NULL;
 c->hold_key=0;
}
static void dial_hidden(page_t *p)
{
 dial_hold_cancel(p);
 struct dial_context *c=p->ctx;
 if(c->checking && !c->voicemail && !strcmp(c->number,"1")) {
  c->checking=false;
  job_cancel_user(c);
 }
 dial_voicemail_cancel(p);
}

static void dial_zero_replace(struct dial_context *c)
{
 if(page_top()!=c->page || !plat_screen_on() || plat_lid_closed() || shell_end_pressed() ||
    lv_textarea_get_cursor_pos(c->input)!=c->zero_cursor)return;
 lv_textarea_delete_char(c->input);
 lv_textarea_add_char(c->input,'+');
}

static void dial_zero_elapsed(lv_timer_t *timer)
{
 struct dial_context *c=lv_timer_get_user_data(timer);
 c->zero_timer=NULL;
 c->hold_key=0;
 dial_zero_replace(c);
}

/* Stock's dial pad tones: while the ringer is on Normal and their switch is on; the audio service keeps the rest of the
 * rules (a call, music). */
static void dial_tone(char symbol)
{
 if(apps_ringer_sounds())key_tone(symbol);
}
static void dial_digit(page_t *p,int digit)
{
 dial_tone((char)('0'+digit));
 struct dial_context *c=p->ctx;
 bool empty=!lv_textarea_get_text(c->input)[0];
 uint32_t cursor=lv_textarea_get_cursor_pos(c->input);
 lv_textarea_add_char(c->input,'0'+digit);
 c->zero_cursor=lv_textarea_get_cursor_pos(c->input);
 if(c->zero_cursor!=cursor+1 || (digit && (!empty || c->checking)))return;
 c->hold_key=digit ? K_1+digit-1:K_0;
 c->hold_pressed_at=plat_now_ms();
 if(!digit) {
  c->zero_timer=lv_timer_create(dial_zero_elapsed,DIAL_HOLD_MS,c);
  if(c->zero_timer)lv_timer_set_repeat_count(c->zero_timer,1);
 }
}

static void dial_key_release(page_t *p,int code)
{
 struct dial_context *c=p->ctx;
 if(code!=c->hold_key)return;
 bool held=plat_now_ms()-c->hold_pressed_at>=DIAL_HOLD_MS;
 dial_hold_cancel(p);
 if(!held)return;
 if(code==K_0) {dial_zero_replace(c);return;}
 if(!plat_screen_on() || plat_lid_closed() || shell_end_pressed() || call_active || sim_lock_restricted())return;
 int slot=code-K_1+1;
 const char *text=lv_textarea_get_text(c->input);
 if(text[0]!='0'+slot || text[1])return;
 if(slot==1){dial_call(p);return;}
 char number[MMI_DIAL_MAX+1];
 if(contacts_speed_hold(slot,number,sizeof number)) {
  lv_textarea_set_text(c->input,number);
  dial_call(p);
 }
}

static void dial_destroyed(page_t *p)
{
 dial_hold_cancel(p);
 struct dial_context *c=p->ctx,**at=&dialers;
 while(*at && *at!=c)at=&(*at)->next;
 if(*at)*at=c->next;
 /* Remove before targeted cancellation delivers its single completion. */
 if(c->checking)job_cancel_user(c);
 free(c);
}
/* Smart dial (stock Dialer: SmartDialMap and the search list of its dial pad): under the number, at most three
 * contacts whose name the digits spell on the keypad or whose number holds them. Down reaches them; OK or Call on
 * one dials its number. Not for service codes, and not on the emergency dialler (no contacts behind a locked SIM). */
static int dial_focused_match(const struct dial_context *c)
{
 lv_obj_t *focused=c->matches ? lv_group_get_focused(c->page->group) : NULL;
 if(!focused || lv_obj_get_parent(focused)!=c->matches)return -1;
 int32_t index=lv_obj_get_index(focused);
 return index>=0 && index<DIAL_MATCHES && c->found[index].number[0] ? (int)index : -1;
}
static void dial_matches_refresh(lv_event_t *e)
{
 struct dial_context *c=lv_event_get_user_data(e);
 if(!c->matches)return;
 lv_obj_clean(c->matches);memset(c->found,0,sizeof c->found);
 const char *typed=lv_textarea_get_text(c->input),*digits=typed[0]=='+' ? typed+1:typed;
 if(!digits[0] || digits[strspn(digits,"0123456789")])return;
 unsigned n=contacts_dial_matches(digits,c->found,DIAL_MATCHES);
 for(unsigned i=0;i<n;i++) {
  lv_obj_t *text,*summary;
  lv_obj_t *row=page_setting_row(c->page,c->matches,LV_SYMBOL_CALL,c->found[i].name,false,&text,&summary,NULL);
  lv_label_set_text(summary,c->found[i].number);
  page_add_focusable(c->page,row);         /* built after the page was: into the page's own focus group */
 }
 lv_group_focus_obj(c->input);              /* typing goes on in the number; the rows are a Down away */
}
static bool dial_key(page_t *p,int code)
{
 struct dial_context *c=p->ctx;
 dial_hold_cancel(p);
 if(code>=K_1 && code<=K_0){dial_digit(p,code==K_0?0:code-K_1+1);return true;}
 if(code==K_STAR || code==K_POUND)dial_tone(code==K_STAR?'*':'#');      /* the field types them */
 if(code==K_CALL || code==K_OK) {
  int match=dial_focused_match(c);
  if(match>=0) {char number[sizeof c->found[0].number];snprintf(number,sizeof number,"%s",c->found[match].number);lv_textarea_set_text(c->input,number);}
  dial_call(p);return true;
 }
 return false;
}
/* "*#06#" as typed (stock TeleService SpecialCharSequenceMgr.handleIMEIDisplay / showDeviceIdPanel, run on every
 * change of the dialler's digits, which are cleared): the device id under its label ("IMEI"), with stock's one
 * button, OK. Asked of flip-device-identity as About phone asks it; nothing reaches the network. */
static lv_obj_t *device_id_label;              /* the open page's, or NULL once it is gone */
static void device_id_close(page_t *p) { (void)p; page_pop(); }
static void device_id_destroyed(page_t *p) { (void)p; device_id_label = NULL; }
static bool device_id_key(page_t *p, int code) { if (code != K_OK) return false; device_id_close(p); return true; }
static void device_id_answered(int status, const char *output, void *user)
{
	if (!device_id_label || user != (void *)device_id_label) return;                    /* closed meanwhile */
	lv_obj_t *label = device_id_label;
	const char *line = status ? NULL : strstr(output ? output : "", "imei\t");
	char imei[24] = "";
	if (line) snprintf(imei, sizeof imei, "%.*s", (int)strcspn(line + 5, "\n"), line + 5);
	lv_label_set_text(label, imei[0] ? imei : "Unknown");
}
static void device_id_show(void)
{
	page_t *p = page_push("IMEI"); if (!p) return;
	p->on_key = device_id_key; p->on_right = device_id_close; p->on_destroy = device_id_destroyed;
	page_set_softkeys(p, "", "OK", "Back");
	lv_obj_set_flex_align(p->root, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
	lv_obj_t *label = page_text_role(page_label(p->root, "", NULL), PAGE_TEXT_CENTRED);   /* 15 digits on one line */
	lv_obj_set_width(label, lv_pct(100));
	device_id_label = label;
	static const char *const ask[] = {"flip-device-identity", "status", NULL};
	job_run_argv(ask, device_id_answered, label, false);
}
/* *#07# as typed (SpecialCharSequenceMgr.handleRegulatoryInfoDisplay, in GcsDialer and TeleService): stock sends
 * android.settings.SHOW_REGULATORY_INFO, which on this phone opens TctSettings' E-Label (AOSP's regulatory screen is
 * disabled there: config_show_regulatory_info is false); the digits are cleared. docs/ui/regulatory.md */
static void dial_codes_typed(lv_event_t *e)
{
	lv_obj_t *input = lv_event_get_target(e);
	const char *text = lv_textarea_get_text(input);
	bool device_id = !strcmp(text, "*#06#");
	if (!device_id && strcmp(text, "*#07#")) return;
	lv_textarea_set_text(input, "");
	if (device_id) device_id_show();
	else settings_open_elabel();
}
void apps_open_dialer(int first_digit)
{
 if(call_active) {show_call();return;}
 dial_page(first_digit);
}
static void dial_page(int first_digit)
{
 struct dial_context *c=calloc(1,sizeof *c);
 if(!c) {shell_toast("Unavailable");return;}
 /* From a locked SIM's unlock screen: stock's emergency dialer, no call log, no speed dial. */
 bool emergency=sim_lock_restricted();
 page_t *p=page_push(emergency?"Emergency call":"Phone");if(!p) {free(c);return;}
 c->next=dialers;dialers=c;c->page=p;p->ctx=c;p->on_destroy=dial_destroyed;c->beside=call_active;
 p->sk_left=emergency?"":"History";p->sk_mid="Call";p->sk_right="Back";
 p->on_left=dial_history;p->on_key=dial_key;p->on_key_release=dial_key_release;p->on_hide=dial_hidden;
 c->input=page_textarea(p,p->root,"",true,false,true);
 lv_textarea_set_max_length(c->input,MMI_DIAL_MAX);
 page_text_role(c->input,PAGE_TEXT_LARGE|PAGE_TEXT_CENTRED);
 page_field_fit(c->input);                 /* a long number in the size it fits in, as stock's dial pad */
 if(!emergency) {
  c->matches=page_list(p);
  lv_obj_add_event_cb(c->input,dial_matches_refresh,LV_EVENT_VALUE_CHANGED,c);
  lv_obj_add_event_cb(c->input,dial_codes_typed,LV_EVENT_VALUE_CHANGED,c);
 }
 if(first_digit>=0)dial_digit(p,first_digit);
 page_refresh_softkeys();
}
static void dial_number(const char *number,bool call)
{
 if(call_active) {show_call();return;}
 page_t *previous=page_top();apps_open_dialer(-1);page_t *p=page_top();
 if(!p || p==previous || p->on_key!=dial_key)return;
 struct dial_context *c=p->ctx;lv_textarea_set_text(c->input,number);
 if(call)dial_call(p);
}
void apps_dial_number(const char *number) {dial_number(number,true);}
void apps_dial_voicemail(void) {dial_number("1",true);}          /* as "1" typed: the SIM's number, or why not */
const char *apps_voicemail_number(void) {voicemail_number_refresh();return voicemail_number[0] ? voicemail_number : NULL;}

/* ============================================================ messages */
static uintptr_t sms_generation;
struct sms_promotion {
	uintptr_t generation;
	long long revision, closed_revision;
	char source[100], target[65];
	bool sent;
};
struct sms_compose_context {
	struct sms_compose_context *next;
	page_t *page;
	lv_obj_t *to, *body;
	uintptr_t generation;
	bool sending, sent, draft_loading, applying_draft, dirty, share_confirmed, share_confirming, draft_asking;
	char draft_key[65];
	char write_key[100];        /* where this composer saves and sends: the draft once committed, else its session */
	bool session_stored;        /* write_key is a session that exists in storage */
	bool primary_was_empty;
	long long revision, saved_revision, clear_promoted_revision;
	struct sms_promotion *promotion;
	char *share_text, *share_path;
	char *saved_draft;          /* a saved draft that arrived after the person had started: kept until they choose */
	char *attachments[8];
	unsigned attachment_count;
	lv_obj_t *attachment_label;
	lv_timer_t *draft_timer;
};
static struct sms_compose_context *composers;
struct sms_item { char *row, *field[6]; lv_obj_t *button; void *owner;
	/* a thread bubble's attachments: the first, shown in the bubble itself (a photo, a video's frame), how many
	 * there are and how many of them are pictures */
	char *media, *media_name; bool audio, photo, video; unsigned parts, pictures; lv_obj_t *picture;
	unsigned link;                             /* the link of its text that is chosen, from 1; 0: the message */ };
struct sms_list_context {
	struct sms_list_context *next;
	page_t *page;
	lv_obj_t *list;
	struct sms_item *items;
	unsigned count;
	uintptr_t generation;
	bool loading, canceling, again;
	struct page_search_scan scan;              /* the search in progress (page_search_collect) */
	char selected[65];
	unsigned selected_index, selected_link;
	bool thread;
	bool selecting;                            /* stock "Select thread": the shared multi-select (page_select_*) */
	struct page_picks picks;                   /* the selected threads, kept across the list's rebuilds */
	char thread_id[65], peer[1024];
};
static struct sms_list_context *message_lists;
struct sms_view_context {
	struct sms_view_context *next;
	page_t *page;
	lv_obj_t *list;
	char id[65], peer[1024], thread_key[65], detail_time[64], detail_status[64];
	char *body;                 /* the whole text (NULL until it is read): Forward and Copy text take all of it */
	uintptr_t generation;
	unsigned parts; bool multimedia, downloadable, downloading, deleted, details_loaded, outgoing;
};
static struct sms_view_context *message_views;
static void sms_refresh(page_t *p);
static void sms_compose(page_t *parent);
static void sms_apply_share(struct sms_compose_context *c);
static struct sms_compose_context *sms_share_draft(void);
static void sms_call_peer(const char *peer);
static bool sms_empty_key(page_t *p, int code) { if (code != K_OK) return false; sms_compose(p); return true; }
static void sms_open_conversation(const char *id, const char *peer);
static bool sms_fields(char *row, char **field) { return page_fields(row, field, true); }

/* One job per item, in turn (several conversations or calls deleted): argv_of gives item i's command, each says
 * whether it did what was asked, done runs once every item has answered. The list may be left meanwhile: nothing
 * here keeps a pointer to it. The struct comes first in its owner, which done frees. */
struct jobs_in_turn {
	unsigned n, next, ok, unconfirmed;
	void (*argv_of)(struct jobs_in_turn *t, unsigned i, const char **argv);
	bool (*each)(int status, const char *output);
	void (*done)(struct jobs_in_turn *t);
};
static void turn_next(struct jobs_in_turn *t);
static void turn_answered(int status, const char *output, void *user)
{
	struct jobs_in_turn *t = user;
	t->unconfirmed += store_outcome_of(status)==STORE_UNCONFIRMED;
	t->ok += t->each(status, output); t->next++;
	turn_next(t);
}
static void turn_next(struct jobs_in_turn *t)
{
	if (t->next >= t->n) { t->done(t); return; }
	const char *argv[8] = {0};
	t->argv_of(t, t->next, argv);
	job_run_argv(argv, turn_answered, t, true);
}
struct call_history_context {
	struct call_history_context *next;
	page_t *page; lv_obj_t *list;
	struct sms_item *items; unsigned count; uintptr_t generation;
    bool missed,canceling;struct page_search_scan scan;
	bool selecting;                            /* stock GcsDialer Select: the shared multi-select */
	struct page_picks picks;                   /* the selected calls by id, across the list's reloads */
	unsigned names;                            /* contacts_revision() its rows were named at */
	unsigned char group[100];                  /* calls in the group a row leads (stock CallLogGroupBuilder); 0: in one above */
	char focus_id[72];                         /* the call to focus when the rows come back (history_shown) */
};
static struct call_history_context *call_histories;
static uintptr_t history_generation;
static void history_search(page_t *p);
static void history_destroy(page_t *p)
{
	struct call_history_context *c = p->ctx;
	LIST_UNLINK(call_histories, c);
	for (unsigned i = 0; i < c->count; i++) free(c->items[i].row);
	c->canceling=true;job_cancel_user(c);page_search_scan_reset(&c->scan);free(c->items); free(c);
}
static bool history_dialable(const char *number) { return number[0] && strspn(number, "+0123456789*#") == strlen(number); }
/* Stock's grouping rule (GcsDialer CallLogGroupBuilder.equalNumbers: PhoneNumberUtils.compare, loose): the same
 * digits, or, when both have ten or more, the same last ten (a country prefix or a trunk 0 does not split a group;
 * the same for every country's long numbers). An empty number (withheld, unknown) never groups. */
static bool history_same_number(const char *a, const char *b)
{
	char x[48], y[48]; size_t n = 0, m = 0;
	for (; *a && n + 1 < sizeof x; a++) if (*a >= '0' && *a <= '9') x[n++] = *a;
	for (; *b && m + 1 < sizeof y; b++) if (*b >= '0' && *b <= '9') y[m++] = *b;
	x[n] = y[m] = 0;
	if (!n || !m) return false;
	if (n >= 10 && m >= 10) return !strcmp(x + n - 10, y + m - 10);
	return !strcmp(x, y);
}
static void history_number(struct sms_item *item, bool call)
{
	if (call_active) { show_call(); return; }
	if (history_dialable(item->field[4])) dial_number(item->field[4],call);
}
/* A call from a withheld or unknown number has nothing to open. */
static struct call_history_context *history_of(const struct sms_item *item);
static const char *history_centre(void *user)
{
	struct sms_item *item = user; struct call_history_context *c = history_of(item);
	if (c && c->selecting) return page_is_selected(item->button) ? "Deselect" : "Select";
	return call_active || history_dialable(item->field[4]) ? "Open" : "";
}
/* Options on a call (stock GcsDialer call log): Call, Send message, Add to contacts (a number with no contact),
 * Details, Delete, Delete all. The menu owns a copy of the row: the list may reload while it is open. */
enum { HISTORY_GROUP_SHOWN = 100 };            /* every call of a group (a page of the list holds 100): its Details
                                                 * list them all and its Delete takes them all */
struct history_call { char id[72], direction[12], status[16], date[32], seconds[16]; };
struct history_pick { uintptr_t generation; bool missed, all; char id[72], number[64], direction[12], status[16], date[32], seconds[16];
	unsigned calls; struct history_call call[HISTORY_GROUP_SHOWN]; };
static struct call_history_context *history_by_generation(uintptr_t generation)
{
	struct call_history_context *c = call_histories;
	while (c && c->generation != generation) c = c->next;
	return c;
}
static void history_reload(uintptr_t generation)
{
	struct call_history_context *c = history_by_generation(generation);
	if (c) { page_set_pending(c->page, true); history_search(c->page); }
}
static void history_option_call(void *user) { struct history_pick *h = user; if (call_active) show_call(); else dial_number(h->number, true); }
static void history_option_message(void *user) { apps_message_number(((struct history_pick *)user)->number); }
static void history_option_block(void *user) { const char *number = ((struct history_pick *)user)->number; call_filter_block(number, !call_filter_blocked(number)); }
static void history_option_contact(void *user) { contacts_new_number(((struct history_pick *)user)->number); }
static const char *history_kind(const char *status, const char *direction)
{
	return !strcmp(status, "Missed") || !strcmp(status, "Blocked") ? status : !strcmp(direction, "outgoing") ? "Outgoing" : "Incoming";
}
static void history_option_details(void *user)
{
	struct history_pick *h = user;
	page_t *p = page_push("Details"); if (!p) return;
	const char *name = call_name(h->number);
	page_info(p, "Name", name);
	if (h->number[0] && strcmp(name, h->number)) page_info(p, "Number", h->number);
	else if (caller_place(h->number)) page_info(p, "Location", caller_place(h->number));   /* stock's call details: where the number is from */
	if (h->calls > 1) {                        /* a group: each call, as stock's call details list them */
		for (unsigned i = 0; i < h->calls && i < HISTORY_GROUP_SHOWN; i++) {
			const struct history_call *k = &h->call[i]; char when[64]; long seconds = strtol(k->seconds, NULL, 10);
			if (seconds > 0) snprintf(when, sizeof when, "%s \xc2\xb7 %ld:%02ld", k->date, seconds / 60, seconds % 60);
			else snprintf(when, sizeof when, "%s", k->date);
			page_info(p, history_kind(k->status, k->direction), when);
		}
		page_set_softkeys(p, "", "", "Back");
		return;
	}
	page_info(p, "Type", history_kind(h->status, h->direction));
	page_info(p, "Time", h->date);
	long seconds = strtol(h->seconds, NULL, 10); char duration[24];
	if (seconds > 0) { snprintf(duration, sizeof duration, "%ld:%02ld", seconds / 60, seconds % 60); page_info(p, "Duration", duration); }
	page_set_softkeys(p, "", "", "Back");
}
static void history_deleted(int status, const char *output, void *user)
{
	(void)output;
	if (status) shell_toast_outcome(store_outcome_text(status,NULL,"Could not delete"));
	history_reload((uintptr_t)user);
}
static void history_delete_confirmed(void *user)     /* this call, or (all) every call of this list */
{
	struct history_pick *h = user;
	const char *argv[] = {"flip-call-log", h->all ? "delete-all" : "delete", h->all ? (h->missed ? "missed" : NULL) : h->id, NULL};
	job_run_argv(argv, history_deleted, (void *)h->generation, false);
	free(h);
}
/* The selected calls, deleted by one flip-call-log run (one commit), not one run per call. */
struct history_multi { struct jobs_in_turn turn; uintptr_t generation; char id[PAGE_PICKS][PAGE_PICK_ID]; };
static void history_multi_done(struct jobs_in_turn *t);
static struct history_multi *history_multi_new(uintptr_t generation)
{
	struct history_multi *m = calloc(1, sizeof *m);
	if (!m) { shell_toast("Memory unavailable"); return NULL; }
	m->turn = (struct jobs_in_turn){.done = history_multi_done};
	m->generation = generation;
	return m;
}
static struct history_pick *history_pick_copy(const struct history_pick *h)
{
	struct history_pick *copy = malloc(sizeof *copy);
	if (copy) *copy = *h; else shell_toast("Memory unavailable");
	return copy;
}
static void history_multi_confirmed(void *user);
static void history_option_delete(void *user)
{
	const struct history_pick *g = user;
	if (g->calls > 1) {                          /* a group: every call of it (stock deletes the group) */
		struct history_multi *m = history_multi_new(g->generation); if (!m) return;
		for (unsigned i = 0; i < g->calls && i < HISTORY_GROUP_SHOWN; i++) snprintf(m->id[m->turn.n++], sizeof m->id[0], "%s", g->call[i].id);
		char what[32]; snprintf(what, sizeof what, "%u calls", m->turn.n);
		page_confirm_choice("Delete calls?", what, "Delete", history_multi_confirmed, free, m, true);
		return;
	}
	struct history_pick *h = history_pick_copy(user); if (!h) return;
	page_confirm_choice("Delete call?", call_name(h->number), "Delete",
	                    history_delete_confirmed, free, h, true);
}
static void history_option_delete_all(void *user)
{
	struct history_pick *h = history_pick_copy(user); if (!h) return;
	h->all = true;
	page_confirm_choice(h->missed ? "Delete all missed calls?" : "Delete all calls?", "Call history", "Delete",
	                    history_delete_confirmed, free, h, true);
}
static struct call_history_context *history_of(const struct sms_item *item)
{
	struct call_history_context *c = call_histories;
	while (c && !(item >= c->items && item < c->items + c->count)) c = c->next;
	return c;
}
/* ---- stock GcsDialer Select (Select / Deselect, Select all) on the shared multi-select ---- */
static void history_select_end(page_t *p)
{
	struct call_history_context *c = p->ctx;
	c->selecting = false; c->picks.n = 0;
	history_search(p);                                /* rebuilt: the calls' own icons and keys again */
}
static bool history_select_key(page_t *p, int code)
{
	struct call_history_context *c = p->ctx;
	if (code == K_BACK) { history_select_end(p); return true; }
	if (code == K_CALL) return true;
	if (code != K_OK) return false;
	int i = page_focused_row(p, c->items, c->count, sizeof *c->items, offsetof(__typeof__(*c->items), button));
	if (i >= 0) page_pick_toggle(&c->picks, c->items[i].button, c->items[i].field[0]);
	page_refresh_softkeys();
	return true;
}
static void history_select_begin(void *user)
{
	struct history_pick *h = user; struct call_history_context *c = history_by_generation(h->generation);
	if (!c) return;
	c->selecting = true; c->picks.n = 0;
	history_search(c->page);
}
static void history_multi_done(struct jobs_in_turn *t)
{
	struct history_multi *m = (struct history_multi *)t;
	shell_toast_outcome(store_outcome_text(t->unconfirmed?3:t->ok==t->n?0:1,
		 t->n==1?"Call deleted":"Calls deleted","Could not delete"));
	struct call_history_context *c = history_by_generation(m->generation);
	if (c) { c->selecting = false; c->picks.n = 0; }
	history_reload(m->generation);
	free(m);
}
static void history_multi_answered(int status, const char *output, void *user)
{
	(void)output;
	struct history_multi *m = user;
	m->turn.unconfirmed = store_outcome_of(status) == STORE_UNCONFIRMED;
	m->turn.ok = status ? 0 : m->turn.n;
	history_multi_done(&m->turn);
}
static void history_multi_confirmed(void *user)
{
	struct history_multi *m = user;
	const char *argv[PAGE_PICKS + 3] = {"flip-call-log", "delete"};
	for (unsigned i = 0; i < m->turn.n; i++) argv[2 + i] = m->id[i];
	job_run_argv(argv, history_multi_answered, m, true);
}
static void history_select_delete(void *user)
{
	struct call_history_context *c = user;
	struct history_multi *m = history_multi_new(c->generation); if (!m) return;
	for (unsigned i = 0; i < c->count; i++)              /* a ticked row: every call of its group */
		if (c->group[i] && page_picks_has(&c->picks, c->items[i].field[0]))
			for (unsigned k = i; k < i + c->group[i] && m->turn.n < PAGE_PICKS; k++)
				snprintf(m->id[m->turn.n++], sizeof m->id[0], "%s", c->items[k].field[0]);
	if (!m->turn.n) { free(m); shell_toast("No call selected"); return; }
	char what[32]; snprintf(what, sizeof what, m->turn.n == 1 ? "%u call" : "%u calls", m->turn.n);
	page_confirm_choice("Delete calls?", what, "Delete", history_multi_confirmed, free, m, true);
}
static void history_select_all(void *user)
{
	struct call_history_context *c = user;
	PAGE_PICKS_ALL(&c->picks, c->items, c->count, button, field[0]);
	page_refresh_softkeys();
}
static void history_options(void *user)
{
	struct sms_item *item = user;
	struct call_history_context *c = history_of(item);
	if (!c) return;
	if (c->selecting) {
		page_select_options(c->list, history_select_all, NULL, history_select_delete, c);
		return;
	}
	struct history_pick *h = calloc(1, sizeof *h); if (!h) { shell_toast("Memory unavailable"); return; }
	h->generation = c->generation; h->missed = c->missed;
	snprintf(h->id, sizeof h->id, "%s", item->field[0]); snprintf(h->direction, sizeof h->direction, "%s", item->field[1]);
	snprintf(h->status, sizeof h->status, "%s", item->field[2]); snprintf(h->date, sizeof h->date, "%s", item->field[3]);
	snprintf(h->number, sizeof h->number, "%s", item->field[4]); snprintf(h->seconds, sizeof h->seconds, "%s", item->field[5]);
	unsigned at = (unsigned)(item - c->items), size = c->group[at] ? c->group[at] : 1;
	for (unsigned k = at; k < at + size && h->calls < HISTORY_GROUP_SHOWN; k++) {
		struct history_call *call = &h->call[h->calls++]; const struct sms_item *one = &c->items[k];
		snprintf(call->id, sizeof call->id, "%s", one->field[0]); snprintf(call->direction, sizeof call->direction, "%s", one->field[1]);
		snprintf(call->status, sizeof call->status, "%s", one->field[2]); snprintf(call->date, sizeof call->date, "%s", one->field[3]);
		snprintf(call->seconds, sizeof call->seconds, "%s", one->field[5]);
	}
	struct page_option items[8]; unsigned n = 0;
	bool dialable = history_dialable(h->number);
	if (dialable) {
		items[n++] = (struct page_option){LV_SYMBOL_CALL, "Call", history_option_call};
		items[n++] = (struct page_option){LV_SYMBOL_ENVELOPE, "Send message", history_option_message};
		if (!strcmp(call_name(h->number), h->number))          /* not for voicemail, as stock's call log */
			items[n++] = (struct page_option){LV_SYMBOL_PLUS, "Add to contacts", history_option_contact};
	}
	items[n++] = (struct page_option){LV_SYMBOL_LIST, "Details", history_option_details};
	items[n++] = (struct page_option){LV_SYMBOL_OK, "Select", history_select_begin};
	if (dialable)
		items[n++] = (struct page_option){LV_SYMBOL_CLOSE, call_filter_blocked(h->number) ? "Unblock number" : "Block number", history_option_block};
	items[n++] = (struct page_option){LV_SYMBOL_TRASH, "Delete", history_option_delete};
	items[n++] = (struct page_option){LV_SYMBOL_TRASH, "Delete all", history_option_delete_all};
	page_options_owned(items, n, h, free);
}
static const struct page_row_keys history_keys = {.options = history_options, .centre = history_centre};
static void history_selected(lv_event_t *e) { history_number(lv_event_get_user_data(e), false); }
static bool history_key(page_t *p, int code)
{
	if (code != K_CALL) return false;
	lv_obj_t *button = lv_group_get_focused(p->group);
	if (button && lv_obj_get_user_data(button)) history_number(lv_obj_get_user_data(button), true);
	return true;
}
static void history_loaded(int status,const char *output,void *user);
static void history_request(struct call_history_context *c)
{
 char offset[24];snprintf(offset,sizeof offset,"%u",c->scan.offset);
 const char *argv[]={"flip-call-log",c->missed?"missed-ui":"list-ui",offset,NULL};
 job_run_argv(argv,history_loaded,c,false);
}
static void history_search(page_t *p)
{
 struct call_history_context *c=p->ctx;page_search_restart(&c->scan,c,&c->canceling);
 page_set_pending(p,true);history_request(c);
}
/* Shown again, a page over it closed: when the contacts changed meanwhile (the caller was just saved by "Add to
 * contacts", or edited, or deleted), the rows are named anew, as stock's call log does on a contacts change; the
 * focus stays on its call. */
static void history_shown(page_t *p)
{
 struct call_history_context *c=p->ctx;
 if(c->names==contacts_revision())return;
 struct sms_item *focused=PAGE_FOCUSED(p,c->items,c->count,button);
 snprintf(c->focus_id,sizeof c->focus_id,"%s",focused?focused->field[0]:"");
 history_search(p);
}
static void history_loaded(int status, const char *output, void *user)
{
 struct call_history_context *c=call_histories;while(c && c!=user)c=c->next;
 if(!c || c->canceling)return;
 if(c->page->search[0] && !status) {
  int count=page_search_collect(c->page->search,output,&c->scan);
  if(count<0)status=12;
  if(!status && count==100 && c->scan.matches<100){c->scan.offset+=100;history_request(c);return;}
  output=c->scan.rows?c->scan.rows:"";
 }
 page_set_pending(c->page,false);lv_obj_clean(c->list);
 for(unsigned i=0;i<c->count;i++)free(c->items[i].row);
 free(c->items);c->count=0;c->names=contacts_revision();
	c->items = calloc(100, sizeof *c->items);
	while (!status && c->items && *output && c->count < 100) {
		const char *end = strchr(output, '\n'); if (!end) break;
		char *row = strndup(output, (size_t)(end - output)); output = end + 1;
		struct sms_item *item = &c->items[c->count];
		if (!row || !sms_fields(row, item->field)) { free(row); continue; }
		item->row = row; c->count++;
	}
	/* One row per group, its newest call's kind and time; the count after the name when the group has more. */
	for (unsigned i = 0, lead = 0; i < c->count; i++) {
		if (i && c->group[lead] < 255 && history_same_number(c->items[lead].field[4], c->items[i].field[4])) { c->group[lead]++; c->group[i] = 0; }
		else { lead = i; c->group[i] = 1; }
	}
	for (unsigned i = 0; i < c->count; i++) {
		struct sms_item *item = &c->items[i];
		if (!c->group[i]) { item->button = NULL; continue; }
		const char *name = call_name(item->field[4]);
		/* the count beside the time, as stock's second line puts "(3)" before the date: a long name or number is
		 * cut with "..." and must not take the count with it */
		char when[48];
		if (c->group[i] > 1) snprintf(when, sizeof when, "(%u)  %s", c->group[i], item->field[3]); else snprintf(when, sizeof when, "%s", item->field[3]);
		item->button = list_item(c->page,c->list,!strcmp(item->field[2],"Blocked")?LV_SYMBOL_CLOSE:!strcmp(item->field[1],"outgoing")?LV_SYMBOL_UP:LV_SYMBOL_DOWN,name,history_selected,item);
		if(!strcmp(item->field[2],"Missed"))page_text_role(lv_obj_get_child(item->button,0),PAGE_TEXT_ALERT);
		lv_obj_set_user_data(item->button, item);page_row_keys(item->button,&history_keys,item);
		page_row_time(item->button,when,c->group[i] > 1 ? 136 : 112);
	}
	for (unsigned i = 0, lead = 0; c->focus_id[0] && i < c->count; i++) {
		if (c->group[i]) lead = i;
		if (!strcmp(c->items[i].field[0], c->focus_id)) { lv_group_focus_obj(c->items[lead].button); break; }
	}
	c->focus_id[0] = 0;
	page_search_scan_reset(&c->scan);
	if (!c->count && (!c->page->search[0] || status)) page_empty(c->list, status ? "Calls unavailable" : "No calls");
	if (c->selecting && !c->count) { c->selecting = false; c->picks.n = 0; }
	if (c->selecting) {                               /* reloaded while selecting: the ticks come back from the ids kept */
		page_select_mode(c->list, true, "");
		for (unsigned i = 0; i < c->count; i++) if (page_picks_has(&c->picks, c->items[i].field[0])) page_select_toggle(c->items[i].button);
	}
	c->page->on_key = c->selecting ? history_select_key : history_key;
	c->page->on_right = c->selecting ? history_select_end : NULL;
	page_search_refresh(c->page);
	if (page_top() == c->page) page_refresh_softkeys();
}
static void call_history_open(bool missed)
{
	struct call_history_context *c = calloc(1, sizeof *c);
	if (!c) { shell_toast("Memory unavailable"); return; }
	page_t *p = page_push(missed ? "Missed calls" : "Call history");
	if (!p){free(c);return;}
    p->searchable=true;p->on_search=history_search;c->missed=missed;
	c->page = p; c->generation = ++history_generation; c->next = call_histories; call_histories = c;
	p->ctx = c; p->on_destroy = history_destroy; p->on_key = history_key; p->sk_mid = ""; p->on_show = history_shown;
	c->names = contacts_revision();
	c->list = page_list(p);
	page_set_pending(p,true);history_request(c);
	missed_calls_seen();   /* either list: stock GcsDialer CallLogActivity.onResume -> cancelAllMissedCalls */
	page_refresh_softkeys();
}

static struct sms_compose_context *sms_find_composer(uintptr_t generation)
{
 struct sms_compose_context *c = composers;
 while (c && c->generation != generation) c = c->next;
 return c;
}
/* The note under the message: its attachments (then it is a picture message), or else the length as stock's
 * composer counts it (FPMessaging updateCounter: SmsMessage.calculateLength, shown once the text runs into a second
 * part or has 10 or fewer characters left in its part: "remaining", or "remaining / parts"). */
static void sms_attachment_badge(struct sms_compose_context *c)
{
 sms_len length; const char *text = lv_textarea_get_text(c->body);
 if (!c->attachment_count && text[0]) sms_count(text, &length);
 if (c->attachment_count)
  lv_label_set_text_fmt(c->attachment_label, "%u attachment%s", c->attachment_count, c->attachment_count == 1 ? "" : "s");
 else if (text[0] && (length.segments > 1 || length.remaining <= 10)) {
  if (length.segments > 1) lv_label_set_text_fmt(c->attachment_label, "%d / %d", length.remaining, length.segments);
  else lv_label_set_text_fmt(c->attachment_label, "%d", length.remaining);
 } else { lv_obj_add_flag(c->attachment_label, LV_OBJ_FLAG_HIDDEN); return; }
 lv_obj_remove_flag(c->attachment_label, LV_OBJ_FLAG_HIDDEN);
}
static void sms_length_changed(lv_event_t *e) { sms_attachment_badge(lv_event_get_user_data(e)); }
static long long sms_now_revision(void)
{
 struct timespec ts; clock_gettime(CLOCK_MONOTONIC, &ts);
 return ts.tv_sec * 1000000000LL + ts.tv_nsec;
}
static void sms_draft_revision(char *out, size_t size) { snprintf(out, size, "%lld", sms_now_revision()); }
/* Drafts and editing sessions. A composer writes only to its own session ("KEY~id") until the saved draft KEY has
 * been read: typing before then is durable at once (Back, End, a call, a shutdown) and never touches the draft. Once
 * read, a composer with nothing of the person's in it takes the draft; one that has the person's work keeps it, the
 * draft is offered, never merged, and is written only after the person opens it. A draft that could not be read is
 * never written. */
static bool sms_bound(const struct sms_compose_context *c) { return !strcmp(c->write_key, c->draft_key); }
/* The revision of a write is when its content changed (a save of older content is refused by any newer write or
 * tombstone of that key), or now for a clear. */
static void sms_draft_command(const char *verb, const char *key, struct sms_compose_context *c, job_cb done, void *user)
{
 char revision[32];
 if (c && !c->revision) c->revision = sms_now_revision();
 if (c) snprintf(revision, sizeof revision, "%lld", c->revision); else sms_draft_revision(revision, sizeof revision);
 const char *argv[18] = {"flip-message", verb, "--revision", revision, key, NULL};
 if (c) {
  argv[5] = lv_textarea_get_text(c->to); argv[6] = lv_textarea_get_text(c->body);
  for (unsigned i = 0; i < c->attachment_count; i++) argv[7+i] = c->attachments[i];
  argv[7+c->attachment_count] = NULL;
 }
 job_run_argv(argv, done, user, true);
}
static bool sms_output_has_line(const char *output, const char *word)
{
 size_t want = strlen(word);
 for (const char *line = output; line && *line; ) {
  size_t len = strcspn(line, "\n");
  if (len == want && !strncmp(line, word, want)) return true;
  line += len + (line[len] == '\n');
 }
 return false;
}
static bool sms_promoted_revision(const char *output, long long expected, long long *out)
{
 for (const char *line = output; line && *line; ) {
  size_t len = strcspn(line, "\n");
  if (len == 8 && !strncmp(line, "PROMOTED", 8)) {
   const char *next = line + len + (line[len] == '\n');
   size_t digits = strspn(next, "0123456789");
   if (!digits || (next[digits] && next[digits] != '\n')) return false;
   errno = 0;
   long long revision = strtoll(next, NULL, 10);
   if (errno || revision <= 0 || (expected && revision != expected)) return false;
   *out = revision;
   return true;
  }
  line += len + (line[len] == '\n');
 }
 return false;
}
struct sms_save_state { uintptr_t generation; long long revision; char key[100]; };
static void sms_draft_saved(int status, const char *output, void *user)
{
 (void)output;
 struct sms_save_state *s = user;
 struct sms_compose_context *c = s ? sms_find_composer(s->generation) : NULL;
 if (!status && c && !strcmp(c->write_key, s->key) && s->revision > c->saved_revision)
  c->saved_revision = s->revision;
 /* A save the store refused (storage full, an error) is said, also after the composer closed: a draft is never lost
  * without a word (journey storage_exhausted). */
 if (status) shell_toast_outcome("Draft not saved");
 free(s);
}
static void sms_save_draft(struct sms_compose_context *c)
{
 if (c->sent || c->sending || !c->dirty || c->saved_revision >= c->revision) return;
 bool empty = !lv_textarea_get_text(c->to)[0] && !lv_textarea_get_text(c->body)[0] && !c->attachment_count;
 if (!sms_bound(c) && empty) {
  if (c->session_stored) sms_draft_command("draft-clear", c->write_key, NULL, NULL, NULL);
  c->session_stored = false; c->saved_revision = c->revision; return;
 }
 if (!c->revision) c->revision = sms_now_revision();
 /* closing or not, the outcome is heard (sms_draft_saved) */
 struct sms_save_state *s = calloc(1, sizeof *s);
 if (s) { s->generation = c->generation; s->revision = c->revision; snprintf(s->key, sizeof s->key, "%s", c->write_key); }
 sms_draft_command("draft-save", c->write_key, c, s ? sms_draft_saved : NULL, s);
 if (!sms_bound(c)) c->session_stored = true;
}
static void sms_session_to_draft(struct sms_compose_context *c, long long previous);
/* One store transaction promotes the session to the primary draft and tombstones the session. The composer stays
 * bound to its session until PROMOTED commits; a newer edit made meanwhile advances our promoted head or stays in
 * the session if another editor took the primary. */
static void sms_session_promoted(int status, const char *output, void *user)
{
 struct sms_promotion *p = user;
 long long committed = 0;
 bool promoted = !status && sms_promoted_revision(output, p->revision, &committed);
 struct sms_compose_context *c = sms_find_composer(p->generation);
 if (c && c->promotion == p) c->promotion = NULL;
 if (promoted && (p->sent || (c && c->sent) || (p->closed_revision && p->closed_revision != p->revision))) {
  char rev[32]; snprintf(rev, sizeof rev, "%lld", committed);
  const char *argv[] = {"flip-message", "draft-clear", "--revision", rev, p->target, NULL};
  job_run_argv(argv, NULL, NULL, true);
  free(p); return;
 }
 if (!c || c->sent || strcmp(c->write_key, p->source)) { free(p); return; }
 if (!promoted) {
  if (c->dirty && c->saved_revision < c->revision && !c->draft_timer && !c->sending) sms_save_draft(c);
  free(p); return;
 }
 if (c->sending) {
  c->clear_promoted_revision = committed;
  free(p); return;
 }
 if (c->dirty && c->revision != p->revision) {
  sms_session_to_draft(c, committed);
  free(p); return;
 }
 snprintf(c->write_key, sizeof c->write_key, "%s", c->draft_key);
 c->session_stored = false; c->dirty = false;
 c->revision = committed; c->saved_revision = committed;
 free(p);
}
static void sms_session_to_draft(struct sms_compose_context *c, long long previous)
{
 const char *to = lv_textarea_get_text(c->to), *body = lv_textarea_get_text(c->body);
 bool empty = !to[0] && !body[0] && !c->attachment_count;
 if (c->draft_timer) { lv_timer_delete(c->draft_timer); c->draft_timer = NULL; }
 if (empty && !previous) {
  if (c->session_stored) sms_draft_command("draft-clear", c->write_key, NULL, NULL, NULL);
  c->primary_was_empty = true;
  c->session_stored = false; c->dirty = false; c->saved_revision = c->revision;
  return;
 }
 c->primary_was_empty = false;
 struct sms_promotion *p = calloc(1, sizeof *p);
 if (!p) { if (c->dirty) sms_save_draft(c); return; }
 if (c->dirty && !c->revision) c->revision = sms_now_revision();
 /* A resumed prior-boot session also needs its revision before the job runs: choosing it in the
  * backend could tombstone a newer edit made while this promotion was pending. */
 p->generation = c->generation; p->revision = c->dirty ? c->revision : sms_now_revision();
 snprintf(p->source, sizeof p->source, "%s", c->write_key);
 snprintf(p->target, sizeof p->target, "%s", c->draft_key);
 c->promotion = p;
 char rev[32], prev[32];
 const char *argv[22]; unsigned n = 0;
 argv[n++] = "flip-message"; argv[n++] = "draft-promote";
 if (p->revision > 0) { snprintf(rev, sizeof rev, "%lld", p->revision); argv[n++] = "--revision"; argv[n++] = rev; }
 if (previous > 0) { snprintf(prev, sizeof prev, "%lld", previous); argv[n++] = "--previous"; argv[n++] = prev; }
 if (!previous && (!c->dirty || (c->saved_revision && c->saved_revision == c->revision))) argv[n++] = "--stored";
 argv[n++] = c->write_key; argv[n++] = to; argv[n++] = body;
 for (unsigned i = 0; i < c->attachment_count; i++) argv[n++] = c->attachments[i];
 argv[n] = NULL;
 job_run_argv(argv, sms_session_promoted, p, true);
}
static void sms_compose_destroy(page_t *p)
{
 struct sms_compose_context *c = p->ctx;
 if (c->draft_timer) { lv_timer_delete(c->draft_timer); c->draft_timer = NULL; }
 if (c->primary_was_empty && c->dirty && !c->sending && !c->sent) sms_session_to_draft(c, 0);
 if (c->promotion) {
  c->promotion->sent = c->sent;
  if (c->dirty && c->revision != c->promotion->revision) c->promotion->closed_revision = c->revision;
 }
 sms_save_draft(c);
 LIST_UNLINK(composers, c);
 if (c->draft_loading) job_cancel_user((void *)c->generation);
 for (unsigned i = 0; i < c->attachment_count; i++) free(c->attachments[i]);
 free(c->share_text); free(c->share_path); free(c->saved_draft); free(c);
}
static void sms_saved_draft_ask(struct sms_compose_context *c);
static void sms_compose_shown(page_t *p)
{
 struct sms_compose_context *c = p->ctx;
 if (c->sent) page_pop();
 else sms_saved_draft_ask(c);
}
static void sms_autosave(lv_timer_t *timer)
{
 struct sms_compose_context *c = lv_timer_get_user_data(timer);
 c->draft_timer = NULL;
 if (c->primary_was_empty && !c->sending && !c->sent) sms_session_to_draft(c, 0);
 else sms_save_draft(c);
}
static void sms_draft_dirty(struct sms_compose_context *c)
{
 c->dirty = true; c->revision = sms_now_revision();
 if (c->draft_timer) lv_timer_reset(c->draft_timer);
 else { c->draft_timer = lv_timer_create(sms_autosave, 2000, c); lv_timer_set_repeat_count(c->draft_timer, 1); }
}
static void sms_draft_changed(lv_event_t *e)
{
 struct sms_compose_context *c = lv_event_get_user_data(e);
 if (!c->applying_draft) sms_draft_dirty(c);
}
/* draft-ui rows: "KEY TO BODY" and "attachment PATH" for the draft, then "session SKEY TO BODY" and
 * "session-attachment SKEY PATH" for each editing session, newest first. Reads the draft (session NULL) or one
 * session; applied, it replaces the composer's text and attachments. True when it holds anything; its recipient
 * is copied to `to`. */
static bool sms_draft_rows(struct sms_compose_context *c, const char *output, const char *session, bool apply, char *to, size_t size)
{
 bool content = false, first = true;
 if (to && size) to[0] = 0;
 if (apply) {
  c->applying_draft = true;
  for (unsigned i = 0; i < c->attachment_count; i++) free(c->attachments[i]);
  c->attachment_count = 0;
 }
 while (*output) {
  const char *end = strchr(output, '\n'); if (!end) break;
  char *row = strndup(output, (size_t)(end-output)), *field[6]; output = end+1;
  if (row && page_fields(row, field, false)) {
   char **text = NULL; const char *path = NULL;
   if (!session && first && !strcmp(field[0], c->draft_key)) { text = field + 1; first = false; }
   else if (session && !strcmp(field[0], "session") && !strcmp(field[1], session)) text = field + 2;
   else if (!session && !strcmp(field[0], "attachment")) path = field[1];
   else if (session && !strcmp(field[0], "session-attachment") && !strcmp(field[1], session)) path = field[2];
   if (text) {
    content = content || text[0][0] || text[1][0];
    if (to && size) snprintf(to, size, "%s", text[0]);
    if (apply) { lv_textarea_set_text(c->to, text[0]); lv_textarea_set_text(c->body, text[1]); }
   } else if (path && strlen(path) < 512) {
    content = true;
    char *copy = apply && c->attachment_count < 8 ? strdup(path) : NULL;
    if (copy) c->attachments[c->attachment_count++] = copy;
   }
  }
  free(row);
 }
 if (apply) { sms_attachment_badge(c); c->applying_draft = false; c->dirty = false; }
 return content;
}
/* The newest session of this draft that is not this composer's own. */
static bool sms_other_session(const struct sms_compose_context *c, const char *output, char *key, size_t size)
{
 while (*output) {
  const char *end = strchr(output, '\n'); if (!end) break;
  char *row = strndup(output, (size_t)(end-output)), *field[6]; output = end+1;
  bool found = row && page_fields(row, field, false) && !strcmp(field[0], "session") && strcmp(field[1], c->write_key) &&
               strlen(field[1]) < size;
  if (found) snprintf(key, size, "%s", field[1]);
  free(row);
  if (found) return true;
 }
 return false;
}
/* Open: the person chose the saved draft; what was on screen (their session) is let go. */
static void sms_saved_draft_open(void *user)
{
 struct sms_compose_context *c = sms_find_composer((uintptr_t)user);
 if (!c || !c->saved_draft) return;
 c->draft_asking = false;
 if (c->session_stored) sms_draft_command("draft-clear", c->write_key, NULL, NULL, NULL);
 snprintf(c->write_key, sizeof c->write_key, "%s", c->draft_key); c->session_stored = false;
 c->revision = c->saved_revision = 0;
 if (c->draft_timer) { lv_timer_delete(c->draft_timer); c->draft_timer = NULL; }
 sms_draft_rows(c, c->saved_draft, NULL, true, NULL, 0);
 free(c->saved_draft); c->saved_draft = NULL;
 lv_group_focus_obj(c->to);
 if (page_top() == c->page) page_refresh_softkeys();
 sms_apply_share(c);
}
/* Cancel, Back, End: the person keeps what is on screen, in its session; the saved draft stays as it is. */
static void sms_saved_draft_kept(void *user)
{
 struct sms_compose_context *c = sms_find_composer((uintptr_t)user);
 if (!c || !c->saved_draft) return;
 c->draft_asking = false; free(c->saved_draft); c->saved_draft = NULL;
 if (c->dirty) sms_save_draft(c);
 sms_apply_share(c);
}
/* Asked over the composer only, never over a call or another page: else when the composer is next in front. */
static void sms_saved_draft_ask(struct sms_compose_context *c)
{
 char to[1024];
 if (!c->saved_draft || c->draft_asking || page_top() != c->page) return;
 sms_draft_rows(c, c->saved_draft, NULL, false, to, sizeof to);
 c->draft_asking = true;
 page_confirm_choice("Open saved draft?", to[0] ? contacts_name(to) : "", "Open", sms_saved_draft_open, sms_saved_draft_kept,
                     (void *)c->generation, true);
}
static void sms_draft_loaded(int status, const char *output, void *user)
{
 struct sms_compose_context *c = sms_find_composer((uintptr_t)user);
 if (!c) return;
 c->draft_loading = false;
 c->page->sk_left = "Options"; c->page->sk_mid = "Send";
 page_set_pending(c->page, false);
 if (status) shell_toast("Draft unavailable");          /* not read: never written; the session keeps the work */
 else {
  char other[100]; bool resumed = false;
  /* Nothing of the person's yet: the newest earlier session (typed before an earlier draft read, kept) resumes. */
  if (!c->dirty && sms_other_session(c, output, other, sizeof other) && sms_draft_rows(c, output, other, false, NULL, 0)) {
   sms_draft_rows(c, output, other, true, NULL, 0);
   snprintf(c->write_key, sizeof c->write_key, "%s", other); c->session_stored = resumed = true;
  }
  bool draft = sms_draft_rows(c, output, NULL, false, NULL, 0);
  if (!c->dirty && !resumed) {
   if (draft) {
    sms_draft_rows(c, output, NULL, true, NULL, 0);
    snprintf(c->write_key, sizeof c->write_key, "%s", c->draft_key);
   } else c->primary_was_empty = true;
  } else if (!draft) sms_session_to_draft(c, 0);
  else if (!(c->saved_draft = strdup(output))) shell_toast("Memory unavailable");
 }
 if (page_top() == c->page) page_refresh_softkeys();
 sms_saved_draft_ask(c);
 sms_apply_share(c);
}
static void sms_sent(int status, const char *output, void *user)
{
 struct sms_compose_context *c = sms_find_composer((uintptr_t)user);
 if (c) { c->sending = false; page_busy(c->page,NULL,NULL); }
 bool success = status == 0 && sms_output_has_line(output, "SENT");
 /* failed, and kept in the conversation as Failed with Resend (flip-message cleared its draft): the composer closes
  * as stock's does at Send, so the message is never in two places */
 bool kept = !success && sms_output_has_line(output, "STORED");
 if (success || kept) {
  if (c && c->clear_promoted_revision > 0) {
   char rev[32]; snprintf(rev, sizeof rev, "%lld", c->clear_promoted_revision);
   const char *argv[] = {"flip-message", "draft-clear", "--revision", rev, c->draft_key, NULL};
   job_run_argv(argv, NULL, NULL, true);
   c->clear_promoted_revision = 0;
  }
  shell_toast_outcome(kept ? "Not sent" : "Message sent");
  if (c) { c->sent = true; if (c->promotion) c->promotion->sent = true; if (page_top() == c->page) page_pop(); }
 } else {
  if (c && c->clear_promoted_revision > 0) {
   if (!c->dirty || c->revision == c->clear_promoted_revision) {
    snprintf(c->write_key, sizeof c->write_key, "%s", c->draft_key);
    c->session_stored = false; c->dirty = false; c->saved_revision = c->clear_promoted_revision;
   } else sms_session_to_draft(c, c->clear_promoted_revision);
   c->clear_promoted_revision = 0;
  }
  shell_toast_outcome(status == 3 || sms_output_has_line(output, "UNKNOWN") ? "Unconfirmed" : "Not sent");
 }
}
static void sms_send(page_t *p)
{
 struct sms_compose_context *c = p->ctx;
 if (c->sending || c->draft_loading) return;
 const char *to = lv_textarea_get_text(c->to), *body = lv_textarea_get_text(c->body);
 if (!to[0] || (!body[0] && !c->attachment_count)) { shell_toast("Incomplete message"); return; }
 if (settings_read_int("flight_mode", 0) == 1) { shell_toast("Airplane mode is on"); return; }   /* kept as typed */
 c->sending = true;
 if (!c->revision) c->revision = sms_now_revision();
 char revision[32]; snprintf(revision, sizeof revision, "%lld", c->revision);
 const char *argv[18] = {"flip-message", "send", "--revision", revision, c->write_key, to, body};
 for (unsigned i = 0; i < c->attachment_count; i++) argv[7+i] = c->attachments[i];
 argv[7+c->attachment_count] = NULL;
 page_busy(p,"Sending",NULL); job_run_argv(argv, sms_sent, (void *)c->generation, true);
}
static bool sms_compose_key(page_t *p, int code)
{
 if (code == K_OK) { sms_send(p); return true; }
 return false;
}
static void sms_media_selected(const char *path, void *user)
{
 struct sms_compose_context *c = sms_find_composer((uintptr_t)user);
 if (!c || c->sending) return;
 if (c->attachment_count >= 8) { shell_toast("Attachment limit"); return; }
 for (unsigned i = 0; i < c->attachment_count; i++) if (!strcmp(c->attachments[i], path)) { shell_toast("Already attached"); return; }
 if (strlen(path) >= 512) { shell_toast("File unavailable"); return; }
 if (files_is_audio(path) && !carrier_config_bool("allowAttachAudio")) { shell_toast("Audio not supported"); return; }
 char *copy = strdup(path); if (!copy) { shell_toast("Memory unavailable"); return; }
 c->attachments[c->attachment_count++] = copy; sms_draft_dirty(c); sms_attachment_badge(c);
}
static void sms_pick_kind(void *generation, const char *kind)
{
 struct sms_compose_context *c = sms_find_composer((uintptr_t)generation);
 if (!c || c->sending) return;
 media_pick(kind, sms_media_selected, generation);
}
static void sms_pick_image(void *generation) { sms_pick_kind(generation, "images"); }
static void sms_pick_video(void *generation) { sms_pick_kind(generation, "videos"); }
static void sms_pick_file(void *generation) { sms_pick_kind(generation, "files"); }
static void sms_pick_voice(void *generation)
{
 if (!sms_find_composer((uintptr_t)generation)) return;
 media_voice(sms_media_selected, generation);
}
static void sms_attachment_open(lv_event_t *e)
{
 struct sms_compose_context *c = sms_find_composer((uintptr_t)page_top()->ctx);
 unsigned index = (unsigned)(uintptr_t)lv_event_get_user_data(e);
 if (c && index < c->attachment_count) {
  const char *path = c->attachments[index];
  file_open(path);
 }
}
static void sms_attachments_refresh(page_t *p)
{
 struct sms_compose_context *c = sms_find_composer((uintptr_t)p->ctx);
 lv_obj_clean(p->root);
 if (!c) { page_set_softkeys(p, "", "", "Back"); return; }
 lv_obj_t *list = page_list(p);
 for (unsigned i = 0; i < c->attachment_count; i++) {
  const char *name = strrchr(c->attachments[i], '/');
  char friendly[256]; media_display_name(name ? name+1 : c->attachments[i], friendly, sizeof friendly);
  lv_obj_t *button = list_item(p, list, LV_SYMBOL_FILE, friendly, sms_attachment_open, (void *)(uintptr_t)i);
  lv_obj_set_user_data(button, (void *)(uintptr_t)(i+1));
 }
 if (!c->attachment_count) page_empty(list, "No attachments");
 page_set_softkeys(p, c->attachment_count ? "Remove" : "", c->attachment_count ? "Open" : "", "Back");
}
static void sms_attachment_remove(page_t *p)
{
 struct sms_compose_context *c = sms_find_composer((uintptr_t)p->ctx);
 lv_obj_t *focused = lv_group_get_focused(p->group);
 if (!c || !focused || !lv_obj_get_user_data(focused)) return;
 unsigned index = (unsigned)(uintptr_t)lv_obj_get_user_data(focused)-1;
 if (index >= c->attachment_count) return;
 free(c->attachments[index]);
 for (unsigned i = index+1; i < c->attachment_count; i++) c->attachments[i-1] = c->attachments[i];
 c->attachment_count--; sms_draft_dirty(c);
 sms_attachment_badge(c); sms_attachments_refresh(p);
}
static void sms_manage_attachments(void *generation)
{
 if (!sms_find_composer((uintptr_t)generation)) return;
 page_t *p = page_push("Attachments"); if (!p) return;
 p->ctx = generation; p->on_left = sms_attachment_remove; p->on_show = sms_attachments_refresh;
 sms_attachments_refresh(p);
}
static void sms_options(page_t *p)
{
 struct sms_compose_context *c = p->ctx;
 if (c->sending) return;
 struct page_option items[7] = {{LV_SYMBOL_IMAGE, "Image", sms_pick_image}, {LV_SYMBOL_VIDEO, "Video", sms_pick_video},
                                {LV_SYMBOL_FILE, "File", sms_pick_file}, {LV_SYMBOL_AUDIO, "Voice note", sms_pick_voice}};
 unsigned n = carrier_config_bool("allowAttachAudio") ? 4 : 3;   /* stock ComposeMessageActivity: no audio entry */
 if (c->attachment_count) items[n++] = (struct page_option){LV_SYMBOL_LIST, "Attachments", sms_manage_attachments};
 n += page_field_options(items + n, 7 - n);          /* Copy, Paste: the focused field's */
 page_options(items, n, (void *)c->generation);
}
static void sms_compose_for(const char *peer, const char *key);
static void sms_compose(page_t *parent)
{
 const char *peer = "", *key = "new";
 for (struct sms_list_context *thread = message_lists; thread; thread = thread->next)
  if (thread->page == parent && thread->thread) { peer = thread->peer; key = thread->thread_id; }
 for (struct sms_view_context *view = message_views; view; view = view->next)
  if (view->page == parent) { peer = view->peer; if (view->thread_key[0]) key = view->thread_key; }
 sms_compose_for(peer, key);
}
/* A new message to a number from outside Messages (Call history): its conversation's id, as flip-message gives it
 * even before the first message, keys the draft, so it is the same draft a reply in that conversation would use. */
static void message_number_thread(int status, const char *output, void *user)
{
 char *number = user, key[80] = "";
 if (!status && sscanf(output, "%64[0-9a-f]", key) == 1 && strlen(key) == 64) sms_compose_for(number, key);
 else shell_toast("Messages unavailable");
 free(number);
}
void apps_message_number(const char *number)
{
 char *copy = strdup(number); if (!copy) { shell_toast("Memory unavailable"); return; }
 const char *argv[] = {"flip-message", "thread-for", number, NULL};
 job_run_argv(argv, message_number_thread, copy, false);
}
static void sms_compose_for(const char *peer, const char *key)
{
 struct sms_compose_context *c = calloc(1, sizeof *c);
 if (!c) { shell_toast("Memory unavailable"); return; }
 snprintf(c->draft_key, sizeof c->draft_key, "%s", key);
 for (struct sms_compose_context *existing=composers;existing;existing=existing->next)
  if (!existing->sent && !strcmp(existing->draft_key,c->draft_key)) {free(c);page_reveal(existing->page);return;}
 page_t *p = page_push("New message"); if (!p) { free(c); return; }
 c->page = p; c->generation = ++sms_generation; c->next = composers; composers = c;
 static unsigned sessions;   /* this composer's own session: unique across composers and boots */
 snprintf(c->write_key, sizeof c->write_key, "%s~%08lx%012llx%012x", c->draft_key, (unsigned long)time(NULL) & 0xffffffffUL,
          (unsigned long long)plat_now_ms() & 0xffffffffffffULL, ++sessions);
 p->ctx = c; p->on_destroy = sms_compose_destroy; p->on_show = sms_compose_shown; p->on_key = sms_compose_key;
 p->sk_left = ""; p->sk_mid = ""; p->sk_right = "Back"; p->on_left = sms_options; p->type_ready = true;
 c->to = page_textarea(p, p->root, "To", true, false, true); lv_textarea_set_max_length(c->to, 1024);
 page_phone_input(c->to);
 lv_textarea_set_text(c->to, peer);
 c->body = page_textarea(p, p->root, "Message", false, false, false); lv_textarea_set_max_length(c->body, 16000);
 lv_obj_set_height(c->body, 120); lv_obj_set_flex_grow(c->body, 1);
 c->attachment_label = page_field_note(p->root);
 sms_attachment_badge(c);
 lv_obj_add_event_cb(c->to, sms_draft_changed, LV_EVENT_VALUE_CHANGED, c);
 lv_obj_add_event_cb(c->body, sms_draft_changed, LV_EVENT_VALUE_CHANGED, c);
 lv_obj_add_event_cb(c->body, sms_length_changed, LV_EVENT_VALUE_CHANGED, c);
 c->draft_loading = true; page_set_pending(p, true);
 const char *argv[] = {"flip-message", "draft-ui", c->draft_key, NULL};
 job_run_argv(argv, sms_draft_loaded, (void *)c->generation, false);
 if (peer[0]) lv_group_focus_obj(c->body);
 page_refresh_softkeys();
}
static void sms_view_destroy(page_t *p)
{
	struct sms_view_context *v = p->ctx;
	LIST_UNLINK(message_views, v);
	free(v->body); free(v);
}
static struct sms_view_context *sms_find_view(uintptr_t generation)
{
	struct sms_view_context *v = message_views;
	while (v && v->generation != generation) v = v->next;
	return v;
}
static void sms_view_shown(page_t *p)
{
 struct sms_view_context *v=p->ctx;
 if(v->deleted)page_pop();
}
static void sms_deleted(int status, const char *output, void *user)
{
 (void)output;sms_unread_refresh();
 struct sms_view_context *v=sms_find_view((uintptr_t)user);
 if(v) {
  v->deleted=!status;
  page_busy(v->page,NULL,NULL);
  if(page_top()==v->page)sms_view_shown(v->page);
 }
 if(store_outcome_of(status)==STORE_UNCONFIRMED)sms_update_visible();
 shell_toast_outcome(store_outcome_text(status,"Message deleted","Could not delete message"));
}
static void sms_delete_confirmed(void *user)
{
	struct sms_view_context *v = sms_find_view((uintptr_t)user);
	if (!v || v->deleted || v->page->busy_text[0]) return;
	const char *arguments[] = {"flip-sms", "delete", v->id, NULL};
	page_busy(v->page,"Deleting...",NULL);
	job_run_argv(arguments, sms_deleted, (void *)v->generation, true);
}
struct sms_parts_context {
 struct sms_parts_context *next;
 page_t *page; lv_obj_t *list;
 struct sms_item *items; unsigned count; uintptr_t generation;
 char id[65];
};
static struct sms_parts_context *attachment_views;
static void sms_parts_destroy(page_t *p)
{
 struct sms_parts_context *c = p->ctx;
 LIST_UNLINK(attachment_views, c);
 for (unsigned i = 0; i < c->count; i++) free(c->items[i].row);
 free(c->items); free(c);
}
static void sms_part_open(lv_event_t *e)
{
 struct sms_item *item = lv_event_get_user_data(e);
 struct sms_parts_context *c=item->owner;
 if(!strncmp(item->field[1],"image/",6) && c){
  struct media_photo photos[100];unsigned count=0,selected=0;
  for(unsigned i=0;i<c->count;i++)if(!strncmp(c->items[i].field[1],"image/",6)){
   if(&c->items[i]==item)selected=count;
   photos[count++]=(struct media_photo){c->items[i].field[4],c->items[i].field[3]};
  }
  media_view_photos(photos,count,selected);
 }else file_open_named(item->field[4],item->field[3]);
}
static void sms_parts_loaded(int status, const char *output, void *user)
{
 struct sms_parts_context *c = attachment_views;
 while (c && c->generation != (uintptr_t)user) c = c->next;
 if (!c) return;
 c->items = calloc(100, sizeof *c->items);
 while (!status && c->items && *output && c->count < 100) {
  const char *end = strchr(output, '\n'); if (!end) break;
  char *row = strndup(output, (size_t)(end-output)); output = end+1;
  struct sms_item *item = &c->items[c->count];
  if (!row || !page_fields(row, item->field, false) || item->field[4][0] != '/' || strlen(item->field[4]) >= 512) { free(row); continue; }
  item->row = row;item->owner=c; c->count++;
  const char *icon = !strncmp(item->field[1], "image/", 6) ? LV_SYMBOL_IMAGE :
   !strncmp(item->field[1], "audio/", 6) ? LV_SYMBOL_AUDIO : !strncmp(item->field[1], "video/", 6) ? LV_SYMBOL_VIDEO : LV_SYMBOL_FILE;
  char friendly[256]; media_display_name(item->field[3], friendly, sizeof friendly);
  item->button = list_item(c->page, c->list, icon, friendly, sms_part_open, item);
 }
 if (!c->count) page_empty(c->list, status ? "Attachments unavailable" : "No attachments");
 page_set_softkeys(c->page, "", c->count ? "Open" : "", "Back");
}
/* A message's every attachment (stock's slideshow page): from its Options, or OK on a bubble that holds several. */
static void sms_parts_show(const char *id)
{
 struct sms_parts_context *c = calloc(1, sizeof *c); if (!c) return;
 page_t *p = page_push("Attachments"); if (!p) { free(c); return; }
 snprintf(c->id, sizeof c->id, "%s", id);
 c->page = p; c->generation = ++sms_generation; c->next = attachment_views; attachment_views = c;
 p->ctx = c; p->on_destroy = sms_parts_destroy; c->list = page_list(p);
 page_set_softkeys(p, "", "", "Back");
 const char *argv[] = {"flip-message", "parts-ui", c->id, NULL};
 job_run_argv(argv, sms_parts_loaded, (void *)c->generation, false);
}
static void sms_parts_open(lv_event_t *e)
{
 struct sms_view_context *v = sms_find_view((uintptr_t)lv_event_get_user_data(e));
 if (v) sms_parts_show(v->id);
}
static void sms_loaded(int status, const char *output, void *user);
static void sms_download_done(int status, const char *output, void *user)
{
 (void)output;sms_unread_refresh();
 struct sms_view_context *v = sms_find_view((uintptr_t)user);
 if (v) {
  v->downloading = false;
  const char *argv[] = {"flip-message", "show-ui", v->id, NULL};
  job_run_argv(argv, sms_loaded, (void *)v->generation, true);
 }
 sms_update_visible(); shell_toast_outcome(status ? "Download unavailable" : "Message received");
}
static void sms_download(lv_event_t *e)
{
 struct sms_view_context *v = sms_find_view((uintptr_t)lv_event_get_user_data(e));
 if (!v || v->downloading) return;
 v->downloading = true;page_set_pending(v->page,true);
 const char *argv[] = {"flip-message", "download", v->id, NULL};
 job_run_argv(argv, sms_download_done, (void *)v->generation, true);
}
static void sms_delete_action(lv_event_t *e)
{
 struct sms_view_context *v = sms_find_view((uintptr_t)lv_event_get_user_data(e));
 if (!v) return;
 page_confirm("Delete message?", v->body && v->body[0] ? v->body : "Message", "Delete", sms_delete_confirmed, (void *)v->generation);
}
static void sms_details(lv_event_t *event)
{
 struct sms_view_context *v=sms_find_view((uintptr_t)lv_event_get_user_data(event));if(!v)return;
 page_t *p=page_push("Details");if(!p)return;
 if(v->details_loaded) {
  page_info(p,v->outgoing?"To":"From",v->peer);
  page_info(p,"Time",v->detail_time);
  if(v->detail_status[0])page_info(p,"Status",v->detail_status);
 } else page_empty(p->root,"Message unavailable");
 page_set_softkeys(p,"","","Back");
}
/* Call and Add to contacts from a message (stock FPMessaging menu_call, menu_add_to_contacts): one number only. The
 * number is copied before the menu closes. */
static void sms_number_action(lv_event_t *event, bool call)
{
 struct sms_view_context *v = sms_find_view((uintptr_t)lv_event_get_user_data(event)); if (!v) return;
 char number[sizeof v->peer]; snprintf(number, sizeof number, "%s", v->peer);
 page_pop();
 if (call) sms_call_peer(number); else contacts_new_number(number);
}
static void sms_call_action(lv_event_t *event) { sms_number_action(event, true); }
static void sms_contact_action(lv_event_t *event) { sms_number_action(event, false); }
/* Reply from Options: needed when the centre key opens the focused photo or voice note instead. */
static void sms_reply_action(lv_event_t *event) { (void)event; page_pop(); sms_compose(page_top()); }
/* Forward (stock menu_forward): the message's text and every attachment it holds (up to the composer's 8), into a
 * new message through the shared Share path. A message's parts come from parts-ui, as on its Attachments page. */
static void sms_forward_loaded(int status, const char *output, void *user)
{
 char *text = user, *paths = calloc(1, 8 * 513 + 1); unsigned count = 0;
 while (!status && paths && *output && count < 8) {
  const char *end = strchr(output, '\n'); if (!end) break;
  char *row = strndup(output, (size_t)(end - output)), *field[6]; output = end + 1;
  if (row && page_fields(row, field, false) && field[4][0] == '/' && strlen(field[4]) < 512 && !strchr(field[4], '\n')) {
   if (count++) strcat(paths, "\n");
   strcat(paths, field[4]);
  }
  free(row);
 }
 if (status || !paths || (!count && !text[0])) shell_toast("Message unavailable");
 else {
  struct sms_compose_context *c = sms_share_draft();
  if (c) {
   if (count) { free(c->share_path); c->share_path = paths; paths = NULL; }
   if (text[0]) { free(c->share_text); c->share_text = strdup(text); }
   sms_apply_share(c);
  }
 }
 free(paths); free(text);
}
static void sms_forward_action(lv_event_t *event)
{
 struct sms_view_context *v = sms_find_view((uintptr_t)lv_event_get_user_data(event)); if (!v) return;
 char *text = strdup(v->body ? v->body : ""); if (!text) { shell_toast("Memory unavailable"); return; }
 if (!v->parts) { page_pop(); apps_share_text(text); free(text); return; }
 const char *argv[] = {"flip-message", "parts-ui", v->id, NULL};
 job_run_argv(argv, sms_forward_loaded, text, false);
 page_pop();
}
/* Resend (stock menu_resend): only a text message that certainly did not go; flip-sms refuses anything else, so a
 * second press or a message that went meanwhile is never sent twice. The conversation shows the outcome. */
static void sms_resent(int status, const char *output, void *user)
{
 (void)user; sms_update_visible();
 shell_toast_outcome(!status && sms_output_has_line(output, "SENT") ? "Message sent" :
                     status == 3 || sms_output_has_line(output, "UNKNOWN") ? "Unconfirmed" : "Not sent");
}
static void sms_resend_action(lv_event_t *event)
{
 struct sms_view_context *v = sms_find_view((uintptr_t)lv_event_get_user_data(event)); if (!v) return;
 if (settings_read_int("flight_mode", 0) == 1) { shell_toast("Airplane mode is on"); return; }
 const char *argv[] = {"flip-message", "resend", v->id, NULL};
 job_run_argv(argv, sms_resent, NULL, true);
 page_pop(); shell_toast("Sending");
}
static void sms_with_text(lv_event_t *event, void (*act)(const char *))     /* the menu goes; its message's text stays for ACT */
{
 struct sms_view_context *v = sms_find_view((uintptr_t)lv_event_get_user_data(event)); if (!v || !v->body) return;
 char *text = strdup(v->body); if (!text) { shell_toast("Memory unavailable"); return; }
 page_pop(); act(text); free(text);
}
static void sms_copy_action(lv_event_t *event) { sms_with_text(event, page_clipboard_copy); }
static void sms_select_action(lv_event_t *event) { sms_with_text(event, text_select_open); }
static void sms_message_options(struct sms_view_context *v)
{
 page_t *p=v->page;lv_obj_t *list=v->list;lv_obj_clean(list);void *id=(void *)v->generation;
 if (v->outgoing && !strcmp(v->detail_status, "Failed")) list_item(p, list, LV_SYMBOL_REFRESH, "Resend", sms_resend_action, id);   /* text or picture */
 if (v->peer[0] && strspn(v->peer, "+0123456789") == strlen(v->peer)) list_item(p, list, LV_SYMBOL_EDIT, "Reply", sms_reply_action, id);
 if (history_dialable(v->peer)) {
  list_item(p, list, LV_SYMBOL_CALL, "Call", sms_call_action, id);
  if (!strcmp(contacts_name(v->peer), v->peer)) list_item(p, list, LV_SYMBOL_PLUS, "Add to contacts", sms_contact_action, id);
 }
 /* a multimedia message not retrieved yet has nothing of its own: its text is the store's "Multimedia message" */
 if (!v->downloadable && ((v->body && v->body[0]) || v->parts)) list_item(p, list, LV_SYMBOL_UPLOAD, "Forward", sms_forward_action, id);
 if (!v->downloadable && v->body && v->body[0]) {
  list_item(p, list, LV_SYMBOL_COPY, "Copy text", sms_copy_action, id);
  list_item(p, list, LV_SYMBOL_COPY, "Select text", sms_select_action, id);
 }
 if (v->parts) list_item(p, list, LV_SYMBOL_IMAGE, "Attachments", sms_parts_open, id);
 if (v->downloadable && !v->downloading) list_item(p, list, LV_SYMBOL_DOWNLOAD, "Download", sms_download, id);
 list_item(p,list,LV_SYMBOL_LIST,"Details",sms_details,id);
 list_item(p, list, LV_SYMBOL_TRASH, "Delete", sms_delete_action, id);
 page_set_softkeys(p, "", "Select", "Back");
}
static void sms_loaded(int status, const char *output, void *user)
{
 /* show-ui marks the message read even if the page went Home before its reply. */
 sms_unread_refresh();
 struct sms_view_context *v = sms_find_view((uintptr_t)user);
 if (!v) return;
 v->details_loaded = false;
 while (!status && *output) {
  const char *end = strchr(output, '\n'); if (!end) break;
  char *row = strndup(output, (size_t)(end-output)), *field[6]; output = end+1;
  if (row && sms_fields(row, field)) {
   if (!strcmp(field[1], "meta")) {
    v->multimedia = !strcmp(field[2], "mms"); v->parts = (unsigned)strtoul(field[3], NULL, 10);
    v->downloadable = !strcmp(field[4], "1");
   } else if (!strcmp(field[1],"incoming") || !strcmp(field[1],"outgoing")) {
    v->outgoing = !strcmp(field[1],"outgoing");
    snprintf(v->peer,sizeof v->peer,"%s",field[4]);
    snprintf(v->detail_time,sizeof v->detail_time,"%s",field[3]);
    snprintf(v->detail_status,sizeof v->detail_status,"%s",field[2]);
    free(v->body); v->body = strdup(field[5]);      /* NULL without memory: no Forward or Copy text of its text */
    v->details_loaded = true;
   }
  }
  free(row);
 }
 sms_message_options(v);page_set_pending(v->page,false);
}

static void sms_item_open(void *user)
{
	struct sms_item *item = user;
	struct sms_list_context *owner = item->owner;
	if (owner && !owner->thread) { sms_open_conversation(item->field[0], item->field[4]); return; }
	struct sms_view_context *v = calloc(1, sizeof *v);
	if (!v) { shell_toast("Memory unavailable"); return; }
	snprintf(v->id, sizeof v->id, "%s", item->field[0]);
	snprintf(v->peer, sizeof v->peer, "%s", item->field[4]);
	if (owner && owner->thread) snprintf(v->thread_key, sizeof v->thread_key, "%s", owner->thread_id);
	page_t *p = page_push("Options");
	if (!p) { free(v); return; }
	v->page = p; v->generation = ++sms_generation; v->next = message_views; message_views = v;
	p->ctx=v;p->on_destroy=sms_view_destroy;p->on_show=sms_view_shown;v->list=page_list(p);
	page_set_softkeys(p,"","","Back");page_set_pending(p,true);
	const char *arguments[] = {"flip-message", "show-ui", v->id, NULL};
	job_run_argv(arguments, sms_loaded, (void *)v->generation, true);
}
static void sms_view(lv_event_t *event) { sms_item_open(lv_event_get_user_data(event)); }
static void sms_items_free(struct sms_list_context *c)
{
	if (c->thread) media_inline_stop();      /* the bubble that shows the position is about to go */
	for (unsigned i = 0; i < c->count; i++) { free(c->items[i].row); free(c->items[i].media); free(c->items[i].media_name); }
	free(c->items); c->items = NULL; c->count = 0;
}
static void sms_list_destroy(page_t *p)
{
	struct sms_list_context *c = p->ctx;
	LIST_UNLINK(message_lists, c);
	c->canceling=true;job_cancel_user(c);lv_obj_clean(c->list);sms_items_free(c);page_search_scan_reset(&c->scan);free(c);
}
/* One attachment of a thread's message (thread-ui --parts: one row each, in order): the first is the one its
 * bubble shows; the others are counted. */
static void sms_bubble_part(struct sms_item *message, const char *type, const char *name, const char *path)
{
	bool picture = !strncmp(type, "image/", 6);
	message->pictures += picture;
	if (message->parts++) return;
	message->audio = !strncmp(type, "audio/", 6); message->photo = picture; message->video = !strncmp(type, "video/", 6);
	message->media_name = strdup(name[0] ? name : "");
	if (path[0] == '/' && strlen(path) < 512) message->media = strdup(path);     /* openable */
}
/* What a message holds, drawn in its bubble as stock MessageListItem: a photo itself, a video's first frame with a
 * play mark, a voice note's line that plays in place, another file's line; a message of several attachments (stock's
 * slideshow) also says how many, "3 attachments", and shows its first only if it is a photo or a video. */
static void sms_media_changed(void *user);
static void sms_bubble_media(struct sms_item *message)
{
	lv_obj_t *bubble = message->button; if (!bubble || !message->parts) return;
	if (message->parts > 1) {
		char count[32]; snprintf(count, sizeof count, "%u attachments", message->parts);
		bubble_set_line(bubble, LV_SYMBOL_FILE, count);              /* below what is drawn: content goes above it */
	}
	if (message->media && (message->photo || message->video)) {
		message->picture = message->photo ? inline_photo(bubble, message->media) : inline_video(bubble, message->media);
		if (message->picture) { bubble_set_content(bubble, message->picture, INLINE_PHOTO_SIDE); return; }
	}
	if (message->parts > 1) return;
	if (message->audio && message->media) {
		message->picture = inline_audio_line(bubble, message->media, sms_media_changed, message);
		if (message->picture) { bubble_set_content(bubble, message->picture, 114); return; }
	}
	const char *name = message->media_name && message->media_name[0] ? message->media_name : "File";
	message->picture = message->audio ? bubble_set_line(bubble, LV_SYMBOL_AUDIO, "Voice note") :
		message->video ? bubble_set_line(bubble, LV_SYMBOL_VIDEO, "Video") :
		message->photo ? bubble_set_line(bubble, LV_SYMBOL_IMAGE, "Photo") : bubble_set_line(bubble, LV_SYMBOL_FILE, name);
}
/* OK on a message of several attachments: its pictures in the viewer, one after another, when it holds nothing else;
 * otherwise all of them listed (stock opens its slideshow page). */
static bool sms_bubble_several(const struct sms_item *item) { return item->parts > 1; }
/* The centre key acts on the focused bubble: a photo or a video opens, a voice note plays in place, a message of
 * several attachments opens them, text is answered. */
static const char *sms_bubble_action(void *user)
{
	const struct sms_item *item = user;
	if (item->link || sms_bubble_several(item)) return "Open";
	if (!item->media) return "Reply";
	if (!item->audio) return "Open";
	return inline_audio_active(item->picture) ? "Stop" : "Play";
}
/* A message's links stand between it and the next one: Down goes from the message to each link in view, then on; Up
 * back again. OK on one asks what to do with it. False: no link there, the key is the list's. */
static bool sms_link_go(struct sms_item *item, unsigned link)
{
	struct sms_list_context *c = item->owner; lv_obj_t *text = bubble_text(item->button); struct span at;
	bool there = link && page_text_link(text, link - 1, &at);
	if (there && !page_text_visible(text, at, c->list, false)) return false;
	if (item->link || there) page_text_mark(text, there ? &at : NULL);
	item->link = there ? link : 0;
	return there;
}
static bool sms_link_step(struct sms_item *item, int key)
{
	bool was = item->link, taken = key == K_DOWN ? sms_link_go(item, item->link + 1) : was && (sms_link_go(item, item->link - 1), true);
	if (key == K_DOWN && !taken && was) sms_link_go(item, 0);
	if (was || taken) page_refresh_softkeys();
	return taken;
}
static void sms_link_open(struct sms_item *item)
{
	const char *text = lv_label_get_text(bubble_text(item->button)); struct span at; char address[2000];
	if (page_text_link(bubble_text(item->button), item->link - 1, &at) && link_address(address, sizeof address, text, at)) link_choose(address);
	else shell_toast("Address too long");
}
static void sms_bubble_left(lv_event_t *event) { struct sms_item *item = lv_event_get_user_data(event); if (item->link) sms_link_go(item, 0); }
static const struct page_row_keys sms_bubble_keys = {.options = sms_item_open, .centre = sms_bubble_action};
static void sms_media_changed(void *user)
{
 struct sms_item *item=user;struct sms_list_context *c=item->owner;
 if(c && page_top()==c->page && lv_group_get_focused(c->page->group)==item->button)page_refresh_softkeys();
}
static void sms_inline_hidden(page_t *p) {(void)p;inline_media_suspend();}
/* A conversation's Options in the Messages list, as stock's list menu (FPMessaging ConversationList.updateMenuBar),
 * with stock's left key, New, first: New, Mark all messages as read, Delete conversation. The thread and its last arrival
 * as listed are copied when the menu opens, and the interface's clock when the question is shown: flip-message
 * delete-thread removes only what had arrived by then and a draft saved before then, so a message that comes in
 * meanwhile, or a draft saved meanwhile, is kept, and the toast says so. */
struct sms_thread_action { char thread[65], arrived[65], peer[1024], revision[32]; };
static void sms_new_action(void *user) { (void)user; sms_compose(page_top()); }
static void sms_settings_action(void *user) { (void)user; settings_open_messaging(); }
/* stock's Messages menu: Settings (menu_preferences); with no conversation, the left key's only other entry is New */
PAGE_OPTIONS_KEY(sms_empty_options, {LV_SYMBOL_PLUS, "New", sms_new_action}, {LV_SYMBOL_SETTINGS, "Settings", sms_settings_action})
static void sms_mark_read_done(int status,const char *output,void *user)
{
 (void)user;
 /* storage full: the conversation is shown, only its read state cannot be stored yet (flip-message says so) */
 if(store_outcome_of(status)!=STORE_CONFIRMED)shell_toast_outcome(store_outcome_text(status,NULL,
     output && strstr(output,"Storage full") ? "Storage full" : "Messages unavailable"));
 sms_unread_refresh();
}
static void sms_read_all_done(int status, const char *output, void *user)
{
 sms_mark_read_done(status,output,user);
 if(store_outcome_of(status)!=STORE_UNCONFIRMED)sms_update_visible();
}
static void sms_read_all(void *user)
{
	(void)user; const char *argv[] = {"flip-message", "read-all", NULL};
	job_run_argv(argv, sms_read_all_done, NULL, true);
}
static void sms_lists_busy(const char *text)
{
	for (struct sms_list_context *c = message_lists; c; c = c->next) if (!c->thread) page_busy(c->page, text, NULL);
}
/* delete-thread's answer: one result line, then "DRAFT KEPT" when work saved after the question was shown was kept.
 * Other lines (a deferred notification's warning, merged in) say nothing about the delete and are skipped. The toast
 * for one conversation; *deleted: the conversation went (with or without a draft kept). */
static const char *sms_delete_outcome(int status, const char *output, bool *deleted)
{
	static const char *const results[][3] = {{"DELETED", "Conversation deleted", "Conversation deleted, draft kept"},
		{"NEWER", "New message kept", "New message and draft kept"}, {"CHANGED", "Conversation changed", NULL},
		{"BUSY", "Try again shortly", NULL}};
	int found = -1; bool kept = false;
	if(store_outcome_of(status)==STORE_UNCONFIRMED){if(deleted)*deleted=false;return "Unconfirmed";}
	for (const char *line = output; !status && output && *line; ) {
		size_t length = strcspn(line, "\n");
		for (unsigned i = 0; found < 0 && i < sizeof results / sizeof results[0]; i++)
			if (length == strlen(results[i][0]) && !strncmp(line, results[i][0], length)) found = (int)i;
		if (found >= 0 && length == 10 && !strncmp(line, "DRAFT KEPT", 10)) kept = true;
		line += length + (line[length] == '\n');
	}
	if (deleted) *deleted = found == 0;
	if (found < 0) return "Could not delete conversation";
	return !kept ? results[found][1] : results[found][2] ? results[found][2] : "Could not delete conversation";
}
static void sms_thread_deleted(int status, const char *output, void *user)
{
	const char *toast = sms_delete_outcome(status, output, NULL);
	free(user); sms_lists_busy(NULL); shell_toast_outcome(toast);
	sms_unread_refresh();
	sms_update_visible();
}
static void sms_thread_delete_confirmed(void *user)
{
	struct sms_thread_action *a = user;
	const char *argv[] = {"flip-message", "delete-thread", "--revision", a->revision, a->thread, a->arrived, NULL};
	sms_lists_busy("Deleting..."); job_run_argv(argv, sms_thread_deleted, a, true);
}
static void sms_thread_delete(void *user)
{
	struct sms_thread_action *a = malloc(sizeof *a);
	if (!a) { shell_toast("Memory unavailable"); return; }
	*a = *(struct sms_thread_action *)user;
	sms_draft_revision(a->revision, sizeof a->revision);      /* drafts saved from now on are newer than the question */
	page_confirm_choice("Delete conversation?", contacts_name(a->peer), "Delete", sms_thread_delete_confirmed, free, a, true);
}
static void sms_call_peer(const char *peer) { if (call_active) show_call(); else dial_number(peer, true); }
static void sms_thread_call(void *user) { sms_call_peer(((struct sms_thread_action *)user)->peer); }
static void sms_thread_contact(void *user) { contacts_new_number(((struct sms_thread_action *)user)->peer); }
/* ---- stock "Select thread" (FPMessaging conversation_multi_select_menu: Delete) on the shared multi-select ---- */
static struct sms_item *sms_focused_item(struct sms_list_context *c)
{
	int i = page_focused_row(c->page, c->items, c->count, sizeof *c->items, offsetof(__typeof__(*c->items), button));
	return i >= 0 ? &c->items[i] : NULL;
}
static void sms_select_softkeys(struct sms_list_context *c)
{
	struct sms_item *item = sms_focused_item(c);
	c->page->sk_mid = item && page_is_selected(item->button) ? "Deselect" : "Select";
	if (page_top() == c->page) page_refresh_softkeys();
}
static void sms_select_end(page_t *p)
{
	struct sms_list_context *c = p->ctx;
	c->selecting = false; c->picks.n = 0; p->on_right = NULL;
	sms_refresh(p);                                   /* the rows, their icons and the keys as they were */
}
static bool sms_select_key(page_t *p, int code)
{
	struct sms_list_context *c = p->ctx;
	if (code == K_BACK) { sms_select_end(p); return true; }
	if (code != K_OK) return false;
	struct sms_item *item = sms_focused_item(c);
	if (item) page_pick_toggle(&c->picks, item->button, item->field[0]);
	sms_select_softkeys(c);
	return true;
}
static void sms_row_focused(lv_event_t *event)
{
	struct sms_list_context *c = lv_event_get_user_data(event);
	if (c->selecting) sms_select_softkeys(c);
}
static void sms_select_begin(void *user)
{
	(void)user;
	for (struct sms_list_context *c = message_lists; c; c = c->next)
		if (!c->thread && page_top() == c->page) { c->selecting = true; c->picks.n = 0; sms_refresh(c->page); return; }
}
/* the selected conversations, each as a single delete would be (its own revision and last arrival) */
struct sms_multi_delete { struct jobs_in_turn turn; struct sms_thread_action a[100]; };
static void sms_multi_argv(struct jobs_in_turn *t, unsigned i, const char **argv)
{
	struct sms_thread_action *a = &((struct sms_multi_delete *)t)->a[i];
	const char *command[] = {"flip-message", "delete-thread", "--revision", a->revision, a->thread, a->arrived, NULL};
	memcpy(argv, command, sizeof command);
}
static bool sms_multi_each(int status, const char *output) { bool gone = false; sms_delete_outcome(status, output, &gone); return gone; }
static void sms_multi_done(struct jobs_in_turn *t)
{
	sms_lists_busy(NULL);
	shell_toast_outcome(store_outcome_text(t->unconfirmed?3:t->ok==t->n?0:1,
		 t->n==1?"Conversation deleted":"Conversations deleted",t->ok?"Some conversations kept":"Could not delete conversations"));
	free(t);
	for (struct sms_list_context *c = message_lists; c; c = c->next) if (c->selecting) { c->selecting = false; c->picks.n = 0; c->page->on_right = NULL; }
	sms_unread_refresh();
	sms_update_visible();
}
static void sms_multi_confirmed(void *user) { sms_lists_busy("Deleting..."); turn_next(user); }
static void sms_select_delete(void *user)
{
	struct sms_list_context *c = user;
	struct sms_multi_delete *m = calloc(1, sizeof *m);
	if (!m) { shell_toast("Memory unavailable"); return; }
	m->turn = (struct jobs_in_turn){.argv_of = sms_multi_argv, .each = sms_multi_each, .done = sms_multi_done};
	char revision[32]; sms_draft_revision(revision, sizeof revision);   /* drafts saved from now on are newer */
	for (unsigned i = 0; i < c->count && m->turn.n < 100; i++) {
		if (!page_picks_has(&c->picks, c->items[i].field[0])) continue;
		struct sms_thread_action *a = &m->a[m->turn.n++];
		snprintf(a->thread, sizeof a->thread, "%s", c->items[i].field[0]); snprintf(a->arrived, sizeof a->arrived, "%s", c->items[i].field[1]);
		snprintf(a->peer, sizeof a->peer, "%s", c->items[i].field[4]); snprintf(a->revision, sizeof a->revision, "%s", revision);
	}
	if (!m->turn.n) { free(m); shell_toast("No conversation selected"); return; }
	char what[40]; snprintf(what, sizeof what, m->turn.n == 1 ? "%u conversation" : "%u conversations", m->turn.n);
	page_confirm_choice("Delete conversations?", what, "Delete", sms_multi_confirmed, free, m, true);
}
static void sms_select_all(void *user)
{
	struct sms_list_context *c = user;
	PAGE_PICKS_ALL(&c->picks, c->items, c->count, button, field[0]);
	sms_select_softkeys(c);
}
static void sms_select_options(struct sms_list_context *c)
{
	page_select_options(c->list, sms_select_all, NULL, sms_select_delete, c);
}
static void sms_thread_options(void *user)
{
	struct sms_item *item = user; struct sms_list_context *c = item->owner;
	if (c->selecting) { sms_select_options(c); return; }
	struct sms_thread_action *a = calloc(1, sizeof *a);
	if (!a) { shell_toast("Memory unavailable"); return; }
	snprintf(a->thread, sizeof a->thread, "%s", item->field[0]); snprintf(a->arrived, sizeof a->arrived, "%s", item->field[1]);
	snprintf(a->peer, sizeof a->peer, "%s", item->field[4]);
	bool unread = new_messages > 0;
	for (unsigned j = 0; j < c->count; j++) unread = unread || !strncmp(c->items[j].field[2], "Unread", 6);
	struct page_option items[7] = {{LV_SYMBOL_PLUS, "New", sms_new_action}}; unsigned count = 1;
	if (history_dialable(a->peer)) {                     /* one number: call it, or save it (stock FPMessaging) */
		items[count++] = (struct page_option){LV_SYMBOL_CALL, "Call", sms_thread_call};
		if (!strcmp(contacts_name(a->peer), a->peer)) items[count++] = (struct page_option){LV_SYMBOL_PLUS, "Add to contacts", sms_thread_contact};
	}
	/* it acts on every conversation, not only on what a search shows */
	if (unread && !c->page->search[0]) items[count++] = (struct page_option){LV_SYMBOL_OK, "Mark all messages as read", sms_read_all};
	items[count++] = (struct page_option){LV_SYMBOL_OK, "Select", sms_select_begin};
	items[count++] = (struct page_option){LV_SYMBOL_TRASH, "Delete conversation", sms_thread_delete};
	items[count++] = (struct page_option){LV_SYMBOL_SETTINGS, "Settings", sms_settings_action};
	page_options_owned(items, count, a, free);
}
static const struct page_row_keys sms_thread_keys = {.options = sms_thread_options};
static void sms_listed(int status, const char *output, void *user)
{
	struct sms_list_context *c = message_lists;
	while (c && c != user) c = c->next;
	if (!c || c->canceling) return;
	if (!c->thread && c->page->search[0] && !status) {
        int source_count=page_search_collect(c->page->search,output,&c->scan);
        if(source_count<0)status=12;
		if(!status && source_count==50 && c->scan.matches<100) {
			c->scan.offset+=50;char offset[24];snprintf(offset,sizeof offset,"%u",c->scan.offset);
			const char *args[]={"flip-message-read","threads-ui",offset,NULL};job_run_argv(args,sms_listed,c,false);return;
		}
		output=c->scan.rows?c->scan.rows:"";
	} else if (c->thread && c->page->search[0] && !status) {                   /* the whole conversation is one answer */
		if (page_search_collect_rows(c->page->search, output, &c->scan, true) < 0) status = 12;
		output = c->scan.rows ? c->scan.rows : "";
	}
	c->loading = false; page_set_pending(c->page, false);
	lv_obj_clean(c->list); sms_items_free(c);
	c->items = calloc(100, sizeof *c->items);
	struct sms_item *found = NULL;
	const char *cursor = output;
	while (!status && c->items && *cursor && c->count < 100) {
		const char *end = strchr(cursor, '\n'); if (!end) break;
		char *row = strndup(cursor, (size_t)(end - cursor)); cursor = end + 1;
		struct sms_item *item = &c->items[c->count];
		if (!row || !sms_fields(row, item->field)) { free(row); continue; }
		if(c->thread && !strcmp(item->field[1],"part")) {
			for(unsigned i=c->count;i-->0;)if(!strcmp(c->items[i].field[0],item->field[0])) {   /* its message: just before */
				sms_bubble_part(&c->items[i],item->field[2],item->field[3],item->field[4]);break;
			}
			free(row);continue;
		}
		item->row = row; item->owner = c; c->count++;
		lv_obj_t *button;
        if(c->thread) {
            button=bubble_add(c->page,c->list,!strcmp(item->field[1],"outgoing"),item->field[5],item->field[3],NULL,NULL);
            /* the store's states for a message that did not go: "Failed", "Partially sent (k/n)"; "Unconfirmed"
             * may have gone and is not called Not sent; "Sending k/n" while its parts go */
            if(!strcmp(item->field[1],"outgoing") && (!strcmp(item->field[2],"Failed") || !strncmp(item->field[2],"Partially sent",14)))
                bubble_set_state(button,"Not sent",item->field[3],true);
            else if(!strcmp(item->field[1],"outgoing") && !strncmp(item->field[2],"Sending",7))
                bubble_set_state(button,"Sending...",item->field[3],false);
            page_row_keys(button,&sms_bubble_keys,item);
            lv_obj_add_event_cb(button,sms_bubble_left,LV_EVENT_DEFOCUSED,item);
        } else {
            /* status: "Unread", "Draft" (unsent work kept for it, stock's ", Draft"), "Unread Draft" or the last
             * message's; a row of nothing but unsent work ("-") already says Draft where the time goes */
            button=page_message_row(c->page,c->list,contacts_name(item->field[4]),item->field[5],item->field[3],
                                    !strncmp(item->field[2],"Unread",6),
                                    strcmp(item->field[1],"-") && strstr(item->field[2],"Draft")?"Draft":NULL,sms_view,item);
            page_row_keys(button,&sms_thread_keys,item);
            lv_obj_add_event_cb(button,sms_row_focused,LV_EVENT_FOCUSED,c);
        }
        item->button=button;
	}
	if (c->thread) for (unsigned i = 0; i < c->count; i++) sms_bubble_media(&c->items[i]);
	if (c->count) {
		unsigned focus = c->thread && !c->selected[0] ? c->count - 1 : c->selected_index < c->count ? c->selected_index : c->count - 1;
		for (unsigned i = 0; i < c->count; i++)
			if (!strcmp(c->items[i].field[0], c->selected)) { focus = i; break; }
		lv_group_focus_obj(c->items[focus].button);
		found = !strcmp(c->items[focus].field[0], c->selected) ? &c->items[focus] : NULL;
	}
	page_search_scan_reset(&c->scan);
	if (!c->count && (!c->page->search[0] || status)) page_empty(c->list, status ? "Messages unavailable" : "No messages");
	/* an empty Messages list has one useful action: put it on the centre key */
	bool start_new = !c->thread && !c->count && !status && !c->page->search[0];
	if (!c->thread) c->page->sk_mid = c->count ? "Open":start_new ? "New":"";
	if (!c->thread) {
		/* with conversations the left key is the focused one's Options (its row keys); without, New, unless New is on OK */
		bool new_left = !c->count && !start_new;
		c->page->sk_left = new_left ? "New" : start_new ? "Options" : "";
		c->page->on_left = new_left ? sms_compose : start_new ? sms_empty_options : NULL;
		c->page->on_key = start_new ? sms_empty_key : NULL;
		if (c->selecting && !c->count) { c->selecting = false; c->picks.n = 0; }
		if (c->selecting) {                       /* rebuilt while selecting: the ticks come back from the threads kept */
			page_select_mode(c->list, true, "");
			for (unsigned i = 0; i < c->count; i++) if (page_picks_has(&c->picks, c->items[i].field[0])) page_select_toggle(c->items[i].button);
			c->page->on_key = sms_select_key; c->page->on_right = sms_select_end;
			sms_select_softkeys(c);
		} else c->page->on_right = NULL;
	}
	if (page_top() == c->page) page_refresh_softkeys();
	page_search_refresh(c->page);
	if(c->thread && c->count) {
		lv_obj_t *focused=lv_group_get_focused(c->page->group);if(focused)lv_obj_scroll_to_view(focused,LV_ANIM_OFF);
        lv_obj_update_layout(c->page->root);inline_photos_load(c->list);
		if(found && c->selected_link && sms_link_go(found,c->selected_link) && page_top()==c->page)page_refresh_softkeys();
	}
	if (c->thread) {
		const char *read[] = {"flip-message", "read", c->thread_id, NULL};
		job_run_argv(read, sms_mark_read_done, NULL, true);
	}
	if (c->again) sms_refresh(c->page);
}
static void sms_refresh(page_t *p)
{
	struct sms_list_context *c = p->ctx;
	/* asked again while loading (a message arrived, a thread was deleted): that answer may predate the change */
	if (c->loading) { c->again = true; return; }
	if (c->thread && c->peer[0]) snprintf(p->title, sizeof p->title, "%s", contacts_name(c->peer));   /* saved as a contact meanwhile */
	int focused = page_focused_row(p, c->items, c->count, sizeof *c->items, offsetof(__typeof__(*c->items), button));
	if (focused >= 0) {
		snprintf(c->selected, sizeof c->selected, "%s", c->items[focused].field[0]);
		c->selected_index = (unsigned)focused; c->selected_link = c->items[focused].link;
	}
	c->generation = ++sms_generation; c->loading = true; c->again = false; page_set_pending(p, true);
	/* the C reader: what flip-message prints, in milliseconds instead of 0.7 s (it hands over when work is pending) */
	const char *arguments[] = {"flip-message-read", c->thread ? "thread-ui" : "threads-ui", c->thread ? c->thread_id : NULL,c->thread?"--parts":NULL, NULL};
	job_run_argv(arguments, sms_listed, c, false);
}
static void sms_search(page_t *p)
{
 struct sms_list_context *c=p->ctx;page_search_restart(&c->scan,c,&c->canceling);c->loading=false;
 sms_refresh(p);
}
static void sms_update_visible(void)
{
	for (struct sms_list_context *c = message_lists; c; c = c->next)
		if (page_top() == c->page) { sms_refresh(c->page); return; }
}
static void sms_thread_reply(page_t *p)
{
	sms_compose(p);
}
static bool sms_thread_key(page_t *p,int key)
{
	if(key!=K_OK && key!=K_UP && key!=K_DOWN)return false;
	struct sms_list_context *c=p->ctx;int i=page_focused_row(p,c->items,c->count,sizeof *c->items,offsetof(__typeof__(*c->items),button));
	if(key!=K_OK)return i>=0 && sms_link_step(&c->items[i],key);
	if(i>=0 && c->items[i].link){sms_link_open(&c->items[i]);return true;}
	if(i>=0 && sms_bubble_several(&c->items[i])) {
		const struct sms_item *item=&c->items[i];
		if(item->pictures==item->parts && item->media)media_view_message(item->media,item->media_name,item->field[0]);
		else sms_parts_show(item->field[0]);
		return true;
	}
	if(i>=0 && c->items[i].media) {
		if(c->items[i].audio)inline_audio_toggle(c->items[i].picture);
		else if(c->items[i].photo)media_view_message(c->items[i].media,c->items[i].media_name,c->items[i].field[0]);
		else file_open_named(c->items[i].media,c->items[i].media_name?c->items[i].media_name:"Attachment");
		return true;
	}
	sms_thread_reply(p);return true;
}
static void sms_list_open(const char *thread_id, const char *peer)
{
	struct sms_list_context *c = calloc(1, sizeof *c);
	if (!c) { shell_toast("Memory unavailable"); return; }
	page_t *p = page_push(thread_id ? contacts_name(peer) : "Messages");
	if (!p) { free(c); return; }
	c->thread = thread_id != NULL;
	if (thread_id) snprintf(c->thread_id, sizeof c->thread_id, "%s", thread_id);
	if (peer) snprintf(c->peer, sizeof c->peer, "%s", peer);
	c->page = p; c->next = message_lists; message_lists = c;
	p->ctx = c; p->on_destroy = sms_list_destroy; p->on_show = sms_refresh;
	if(c->thread)p->on_hide=sms_inline_hidden;
	p->on_search=sms_search;p->searchable=true;   /* type on the keypad: a name filters conversations, words a conversation */
	p->left_ready = !c->thread;
	p->sk_left = c->thread ? "" : "New"; p->sk_mid = c->thread ? "Reply" : "Open"; p->sk_right = "Back";
	p->on_left = c->thread ? NULL : sms_compose;
	p->on_key = c->thread ? sms_thread_key : NULL;
	c->list = page_list(p); page_refresh_softkeys(); sms_refresh(p);
}
static void sms_open_conversation(const char *id, const char *peer) { sms_list_open(id, peer); }
void apps_open_conversation(const char *id,const char *peer){sms_list_open(id,peer);}
bool apps_conversation_visible(const char *id){for(struct sms_list_context *c=message_lists;c;c=c->next)if(c->thread && page_top()==c->page && !strcmp(c->thread_id,id))return true;return false;}
/* Share puts the item in the composer at once (stock loads no draft for a share): it is the person's content, so a
 * saved draft that arrives later is offered, never merged into it. Into a composer already open (seen), Share asks
 * before adding. Every entry point uses this path. The To field receives focus for review. */
static void sms_share_cancelled(void *user)
{
 struct sms_compose_context *c=sms_find_composer((uintptr_t)user);if(!c)return;
 free(c->share_path);free(c->share_text);c->share_path=c->share_text=NULL;c->share_confirming=c->share_confirmed=false;
}
static void sms_share_confirmed(void *user)
{
 struct sms_compose_context *c=sms_find_composer((uintptr_t)user);if(!c)return;
 c->share_confirming=false;c->share_confirmed=true;sms_apply_share(c);
}
static void sms_apply_share(struct sms_compose_context *c)
{
 if (c->share_confirming || c->saved_draft || (!c->share_path && !c->share_text)) return;
 if(lv_textarea_get_text(c->to)[0] && !c->share_confirmed) {
  c->share_confirming=true;
  page_confirm_choice("Add to draft?",contacts_name(lv_textarea_get_text(c->to)),"Add",sms_share_confirmed,sms_share_cancelled,(void *)c->generation,false);return;
 }
 c->share_confirmed=false;
 if (c->share_path) {                           /* one path, or several (Forward), one per line */
  for (char *line=c->share_path,*next;line && *line;line=next) {
   next=strchr(line,'\n');if(next)*next++=0;
   sms_media_selected(line,(void *)c->generation);
  }
  free(c->share_path);c->share_path=NULL;
 }
 if (c->share_text) {
  size_t used=strlen(lv_textarea_get_text(c->body)), added=strlen(c->share_text);
  if (used+added+(used?1:0)>16000) shell_toast("Message too long");
  else {if(used)lv_textarea_add_text(c->body,"\n");lv_textarea_add_text(c->body,c->share_text);}
  free(c->share_text);c->share_text=NULL;
 }
 lv_group_focus_obj(c->to);page_refresh_softkeys();
}
static struct sms_compose_context *sms_share_draft(void)
{
 sms_compose(NULL);
 for(struct sms_compose_context *c=composers;c;c=c->next)if(c->page==page_top())return c;
 return NULL;
}
/* One file, or a selection (Gallery's and Files' select modes). In a message each becomes an attachment; more than it
 * holds is said and nothing is opened. */
static void share_message(void *user)
{
 unsigned count=1;for(const char *c=user;*c;c++)count+=*c=='\n';
 if(count>SHARE_MAX){shell_toast("8 attachments at most");return;}
 char *paths=strdup(user);if(!paths){shell_toast("Memory unavailable");return;}
 struct sms_compose_context *c=sms_share_draft();if(!c){free(paths);return;}
 free(c->share_path);c->share_path=paths;sms_apply_share(c);
}
static void share_bluetooth(void *user)
{
 if(bt_files_moving()){shell_toast("Bluetooth busy");return;}
 char *paths=strdup(user);
 if(paths)bt_open(false,paths);else shell_toast("Memory unavailable");
}
void apps_share_files(const char *const *paths,unsigned count)
{
 struct stat info;size_t size=1;
 if (!count) return;
 for (unsigned i=0;i<count;i++) {
  const char *path=paths[i];
  if (!path || path[0]!='/' || strlen(path)>=512 || strchr(path,'\n') || stat(path,&info) || !S_ISREG(info.st_mode)) {shell_toast("File unavailable");return;}
  size+=strlen(path)+1;
 }
 char *joined=malloc(size);if(!joined){shell_toast("Memory unavailable");return;}
 joined[0]=0;
 for (unsigned i=0;i<count;i++) {if(i)strcat(joined,"\n");strcat(joined,paths[i]);}
 /* a phone that cannot send over Bluetooth (a test says it can with a mock of the program) has nothing to ask, nor has
  * Minimal mode, where only contact cards go over Bluetooth */
 if(!plat_file_exists("FLIPUI_MOCK","/usr/local/sbin","flip-bt-receive") || !minimal_shares(paths,count)){share_message(joined);free(joined);return;}
 static const struct page_option where[]={{LV_SYMBOL_ENVELOPE,"Message",share_message},{LV_SYMBOL_BLUETOOTH,"Bluetooth",share_bluetooth}};
 page_t *before=page_top();
 page_options_owned(where,2,joined,free);
 if(page_top()!=before)page_set_title(page_top(),"Share");
}
void apps_share_file(const char *path) {apps_share_files(&path,1);}
void apps_share_text(const char *text)
{
 if(!text || !text[0])return;
 if(strlen(text)>16000){shell_toast("Message too long");return;}
 char *copy=strdup(text);if(!copy){shell_toast("Memory unavailable");return;}
 struct sms_compose_context *c=sms_share_draft();if(!c){free(copy);return;}
 free(c->share_text);c->share_text=copy;sms_apply_share(c);
}
void apps_open_messages(void) {
 for (struct sms_list_context *c = message_lists; c; c = c->next) if (!c->thread) { page_reveal(c->page); sms_refresh(c->page); return; }
 sms_list_open(NULL, NULL);
}

/* The Messages key of a phone that has one key for both (Vortex V3): what is new, and the way there. */
static void inbox_texts(lv_event_t *e) { (void)e; apps_open_messages(); }
static void inbox_voicemail(lv_event_t *e) { (void)e; visual_voicemail_open(); }
static void inbox_row(page_t *p, const char *icon, const char *title, int fresh, lv_event_cb_t open)     /* -1: some, not how many */
{
	char text[32] = "Nothing new";
	if (fresh > 0) snprintf(text, sizeof text, "%d new", fresh); else if (fresh) snprintf(text, sizeof text, "New");
	page_notice_row(p, p->list, icon, title, text, "", fresh != 0, NULL, open, NULL);
}
static void inbox_shown(page_t *p)
{
	struct page_place place = page_place_note(p);
	lv_obj_clean(p->list);
	inbox_row(p, LV_SYMBOL_ENVELOPE, "Text messages", (int)new_messages, inbox_texts);
	inbox_row(p, FLIP_SYMBOL_VOICEMAIL, "Voicemail", voicemail_waiting(), inbox_voicemail);
	page_place_restore(p, place, NULL);
	page_refresh_softkeys();
}
static void inbox_closed(page_t *p) { (void)p; inbox = NULL; }
void apps_open_inbox(void)
{
	if (!page_home_open(&inbox, "Messages", inbox_closed)) return;
	inbox->on_show = inbox_shown; inbox->sk_mid = "Open";
	inbox_shown(inbox); sms_unread_refresh();
}

/* ================================================================ wifi */
/* A network's security as the backend's scan names it (tools/platform/wifi/flip-wifi-config), with stock's words
 * for it (Settings: wifi_security_*) and whether this phone can join it: the store writes a pass-phrase or an open
 * network, nothing else. "secured": the kind could not be told; a pass-phrase is tried. */
static const struct wifi_security {const char *token,*words;bool joinable;} wifi_securities[]={
 {"open","None",true},{"secured","Secured",true},{"psk","WPA/WPA2-Personal",true},{"psk-sae","WPA2/WPA3-Personal",true},
 {"sae","WPA3-Personal",false},{"wep","WEP",false},{"eap","WPA/WPA2/WPA3-Enterprise",false},{"owe","Enhanced Open",false},
};
struct wifi_network {page_t *page;lv_obj_t *item;char hex[65],name[128];int dbm;bool saved,secured,connected;const struct wifi_security *security;};
struct wifi_list {page_t *page;struct wifi_network rows[64];unsigned count,generation,focus_index;char focus_hex[65];};
static struct wifi_network wifi_selected,wifi_forgetting;
static int wifi_forget_status;
static lv_obj_t *wifi_psk;
static page_t *wifi_pending_page;
static page_t *wifi_completed_page;
static bool wifi_connecting,wifi_close_editor;
static unsigned wifi_generation;
static void wifi_scan(page_t *p);
static void wifi_menu_forget(void *user);
static void wifi_connected(int st, const char *out, void *u)
{
 (void)out;(void)u;
 page_t *p=wifi_pending_page;bool visible=p && page_top()==p;
 if((st==0 || st==3) && !visible && wifi_close_editor)wifi_completed_page=p;
 wifi_pending_page=NULL;wifi_connecting=false;
 page_busy(p,NULL,NULL);
 if(st==0 || st==3) {
  wifi_generation++;
  if(visible){if(wifi_close_editor)page_pop();else wifi_scan(p);}
  shell_toast_outcome(st==3?"Settings sync failed":"Connected");
 } else shell_toast_outcome("Connection failed");
}
static void wifi_password_closed(page_t *p)
{if(wifi_pending_page==p)wifi_pending_page=NULL;if(wifi_completed_page==p)wifi_completed_page=NULL;wifi_psk=NULL;}
static void wifi_password_shown(page_t *p) {if(wifi_completed_page==p){wifi_completed_page=NULL;page_pop();}}
static void wifi_connect(page_t *p,const struct wifi_network *network,const char *password,bool close_editor)
{
 if(wifi_connecting){shell_toast("Connecting");return;}
 size_t n=password?strlen(password):0;
 if(n>64){shell_toast("Invalid password");return;}
 const char *argv[]={"flip-wifi",network->saved?"join":"connect","--hex",network->hex,network->saved?NULL:"--stdin",NULL};
 wifi_pending_page=p;wifi_connecting=true;wifi_close_editor=close_editor;
 page_busy(p,"Connecting...",NULL);
 /* Changing association completes across Home; only the original editor may close. */
 if(network->saved)job_run_argv(argv,wifi_connected,NULL,true);
 else {
  char input[66];if(n)memcpy(input,password,n);input[n++]='\n';
  job_run_argv_input(argv,input,n,wifi_connected,NULL,true);explicit_bzero(input,sizeof input);
 }
}
static void wifi_do_connect(page_t *p) {if(wifi_psk)wifi_connect(p,&wifi_selected,lv_textarea_get_text(wifi_psk),true);}
static void wifi_ready(lv_event_t *e) {wifi_do_connect(page_top());}
static void wifi_details_closed(page_t *p) {free(p->ctx);}
static bool wifi_details_key(page_t *p,int code)
{
 if(code!=K_OK)return false;
 if(wifi_connecting){shell_toast("In progress");return true;}
 wifi_forgetting=*(const struct wifi_network *)p->ctx;
 wifi_menu_forget(NULL);
 return true;
}
static void wifi_details(const struct wifi_network *network)
{
 page_t *p=page_push(network->name);if(!p)return;
 char address[48];
 page_info(p,"Security",network->security->words);
 page_info(p,"Signal",network->dbm>=-55?"Excellent":network->dbm>=-67?"Good":network->dbm>=-80?"Fair":"Weak");
 if(network->connected)page_info(p,"Status","Connected");
 else if(network->saved)page_info(p,"Status","Saved");
 if(network->connected && plat_wifi_address(address,sizeof address))page_info(p,"IP address",address);
 if(network->saved) {
  struct wifi_network *saved=malloc(sizeof *saved);
  if(saved) {
   *saved=*network;p->ctx=saved;p->on_destroy=wifi_details_closed;p->on_key=wifi_details_key;
  } else shell_toast("Memory unavailable");
 }
 page_set_softkeys(p,"",p->on_key?"Forget":"","Back");
}
static void wifi_pick(lv_event_t *e)
{
 const struct wifi_network *network=lv_event_get_user_data(e);
 if(network->connected){wifi_details(network);return;}
 if(wifi_connecting){shell_toast("Connecting");return;}
 if(!network->saved && !network->security->joinable) {     /* no password is asked for a network that cannot be joined */
  wifi_details(network);shell_toast("Not supported");return;
 }
 if(network->saved || !network->secured){wifi_connect(page_top(),network,NULL,false);return;}
 wifi_selected=*network;
 page_t *p=page_push(network->name);if(!p)return;
 p->on_destroy=wifi_password_closed;p->on_show=wifi_password_shown;
 p->sk_left="";p->sk_mid="Connect";p->sk_right="Back";
 wifi_psk=page_textarea(p,p->root,"password",false,true,true);
 lv_obj_add_event_cb(wifi_psk,wifi_ready,LV_EVENT_READY,NULL);page_refresh_softkeys();
}
static const char *wifi_centre(void *user)
{
 const struct wifi_network *network=user;
 return network->connected || (!network->saved && !network->security->joinable)?"Details":"Connect";
}
static const struct page_row_keys wifi_keys={.centre=wifi_centre};
static struct wifi_network *wifi_focused(page_t *p)
{
 struct wifi_list *c=p->ctx;return PAGE_FOCUSED(p,c->rows,c->count,item);
}
/* Split the backend's literal TSV. Its printable SSID is already sanitised;
 * generic message-field unescaping would corrupt names containing backslashes. */
static bool wifi_parse(char *line,struct wifi_network *network)
{
 char *f[6]={line};
 for(unsigned i=1;i<6;i++){char *tab=strchr(f[i-1],'\t');if(!tab)return false;*tab=0;f[i]=tab+1;}
 if(strchr(f[5],'\t') || !f[5][0] || strlen(f[5])>=sizeof network->name)return false;
 size_t n=strlen(f[1]);if(n<2 || n>64 || n%2 || strspn(f[1],"0123456789abcdefABCDEF")!=n)return false;
 char *end;long dbm=strtol(f[0],&end,10);if(end==f[0] || *end || dbm < -200 || dbm>0)return false;
 const struct wifi_security *security=NULL;
 for(unsigned i=0;i<sizeof wifi_securities/sizeof *wifi_securities;i++)if(!strcmp(f[2],wifi_securities[i].token))security=&wifi_securities[i];
 if(!security)return false;
 if(strcmp(f[3],"saved") && strcmp(f[3],"new"))return false;
 if(strcmp(f[4],"connected") && strcmp(f[4],"-"))return false;
 memset(network,0,sizeof *network);memcpy(network->hex,f[1],n+1);strcpy(network->name,f[5]);
 network->dbm=(int)dbm;network->security=security;network->secured=strcmp(f[2],"open")!=0;network->saved=!strcmp(f[3],"saved");network->connected=!strcmp(f[4],"connected");return true;
}
static void wifi_scanned(int st,const char *out,void *u)
{
 struct wifi_list *c=u;page_t *p=c->page;if(!p)return;
 lv_obj_clean(p->root);p->list=NULL;lv_obj_t *list=page_list(p);c->count=0;
 struct wifi_network *selected=NULL;
 if(st==0)for(const char *s=out;*s && c->count<64;) {
  const char *nl=strchr(s,'\n');size_t size=nl?(size_t)(nl-s):strlen(s);
  char line[320];struct wifi_network network;
  if(size<sizeof line){memcpy(line,s,size);line[size]=0;if(wifi_parse(line,&network)) {
   struct wifi_network *row=&c->rows[c->count++];*row=network;row->page=p;
   lv_obj_t *item=page_wifi_row(p,list,row->name,row->connected?"Connected":row->saved?"Saved":"",row->dbm,row->secured,wifi_pick,row);row->item=item;
   page_row_keys(item,&wifi_keys,row);
   if(!strcasecmp(row->hex,c->focus_hex))selected=row;
  }}
  if(!nl)break;
  s=nl+1;
 }
 if(!selected && c->count)selected=&c->rows[LV_MIN(c->focus_index,c->count-1)];
 if(selected)lv_group_focus_obj(selected->item);
 if(!c->count)page_empty(p->root,st==0?"No networks":"Wi-Fi unavailable");
 page_set_pending(p,false);if(p==page_top())page_refresh_softkeys();
}
static void wifi_scan_ready(int st,const char *out,void *u)
{
 struct wifi_list *c=u;if(!c->page)return;
 if(st){wifi_scanned(st,out,u);return;}
 const char *argv[]={"flip-wifi","scan",NULL};job_run_argv(argv,wifi_scanned,c,false);
}
static void wifi_scan(page_t *p)
{
 struct wifi_list *c=p->ctx;
 const struct wifi_network *focused=wifi_focused(p);
 if(focused) {
  c->focus_index=(unsigned)(focused-c->rows);
  strcpy(c->focus_hex,focused->hex);
 }
 job_cancel_user(c);lv_obj_clean(p->root);p->list=NULL;c->count=0;c->generation=wifi_generation;
 page_empty(p->root,"Scanning");page_set_pending(p,true);if(p==page_top())page_refresh_softkeys();
 /* A read-only rescan never re-powers an already-present interface. */
 if(!getenv("FLIPUI_MOCK") && !access("/sys/class/net/wlan0",F_OK))wifi_scan_ready(0,"",c);
 else {const char *argv[]={"flip-wifi","up",NULL};job_run_argv(argv,wifi_scan_ready,c,false);}
}
static void wifi_shown(page_t *p) {struct wifi_list *c=p->ctx;if(c->generation!=wifi_generation)wifi_scan(p);}
static void wifi_free(page_t *p)
{
 struct wifi_list *c=p->ctx;c->page=NULL;job_cancel_user(c);
 if(wifi_pending_page==p)wifi_pending_page=NULL;
 free(c);
}
static void wifi_off_done(int st,const char *out,void *user)
{
 (void)out;(void)user;wifi_connecting=false;
 page_t *p=wifi_pending_page;wifi_pending_page=NULL;
 page_busy(p,NULL,NULL);
 if(st==0){
  wifi_generation++;shell_toast_outcome("Wi-Fi off");
  if(p){struct wifi_list *c=p->ctx;c->generation=wifi_generation;c->count=0;lv_obj_clean(p->root);p->list=NULL;page_empty(p->root,"Wi-Fi off");if(p==page_top())page_refresh_softkeys();}
 }
 else shell_toast_outcome("Could not turn off");
}
static void wifi_menu_off(void *user)
{
 (void)user;if(wifi_connecting){shell_toast("Connecting");return;}
 wifi_pending_page=page_top();wifi_connecting=true;wifi_close_editor=false;page_busy(wifi_pending_page,"Turning off...",NULL);
 const char *argv[]={"flip-wifi","down",NULL};job_run_argv(argv,wifi_off_done,NULL,true);
}
static void wifi_menu_scan(void *user) {(void)user;wifi_scan(page_top());}
/* A failed restart can follow a successful removal. Read back the exact saved key before reporting. */
static int wifi_saved_contains(const char *out,const char *hex)
{
 if(!out)return -1;
 bool listed=false;size_t length=strlen(hex);
 for(const char *row=out;*row;) {
  size_t key=strcspn(row,"\t\n");
  if(row[key]!='\t' || key<2 || key>64 || key%2 || strspn(row,"0123456789abcdefABCDEF")!=key)return -1;
  const char *flags=row+key+1;
  if(strncmp(flags,"open\t",5) && strncmp(flags,"secured\t",8))return -1;
  if(key==length && !strncasecmp(row,hex,length))listed=true;
  const char *end=strchr(flags,'\n');
  if(!end)break;
  row=end+1;
 }
 return listed;
}
static void wifi_forget_checked(int st,const char *out,void *user)
{
 (void)user;
 int saved=st?-1:wifi_saved_contains(out,wifi_forgetting.hex);
 bool gone=saved>=0?!saved:wifi_forget_status==0 || wifi_forget_status==3;
 shell_toast_outcome(!gone?"Could not forget":wifi_forget_status==3?"Settings sync failed":
             wifi_forget_status?"Network forgotten. Wi-Fi error":"Network forgotten");
 page_t *p=wifi_pending_page;wifi_pending_page=NULL;wifi_connecting=false;
 page_busy(p,NULL,NULL);wifi_generation++;
 if(p && p==page_top())wifi_scan(p);
}
static void wifi_forgotten(int st,const char *out,void *user)
{
 (void)out;(void)user;wifi_forget_status=st;
 const char *argv[]={"flip-wifi","saved",NULL};job_run_argv(argv,wifi_forget_checked,NULL,true);
}
static void wifi_forget_confirmed(void *user)
{
 (void)user;page_t *p=page_top();
 if(wifi_connecting){shell_toast("In progress");return;}
 if(p && p->on_destroy==wifi_details_closed){page_pop();p=page_top();}
 if(!p || p->on_destroy!=wifi_free)return;
 wifi_pending_page=p;wifi_connecting=true;wifi_close_editor=false;page_busy(p,"Forgetting...",NULL);
 const char *argv[]={"flip-wifi","forget","--hex",wifi_forgetting.hex,NULL};job_run_argv(argv,wifi_forgotten,NULL,true);
}
static void wifi_menu_forget(void *user)
{
 (void)user;if(wifi_connecting){shell_toast("In progress");return;}
 page_confirm("Forget network?",wifi_forgetting.name,"Forget",wifi_forget_confirmed,NULL);
}
static void wifi_options(page_t *parent)
{
 const struct wifi_network *focused=wifi_focused(parent);
 struct page_option items[]={{LV_SYMBOL_REFRESH,"Rescan",wifi_menu_scan},{LV_SYMBOL_POWER,"Turn off",wifi_menu_off},{LV_SYMBOL_TRASH,"Forget",wifi_menu_forget}};
 unsigned count=2;
 if(focused && focused->saved){wifi_forgetting=*focused;count=3;}
 page_options(items,count,NULL);
}
static void app_wifi(void)
{
 struct wifi_list *c=calloc(1,sizeof *c);if(!c){shell_toast("Memory unavailable");return;}
 page_t *p=page_push("Wi-Fi");if(!p){free(c);return;}
 p->ctx=c;c->page=p;p->sk_left="Options";p->sk_mid="";p->sk_right="Back";
 p->on_left=wifi_options;p->on_destroy=wifi_free;p->on_show=wifi_shown;wifi_scan(p);
}

/* =========================================================== bluetooth */
enum { BT_UP, BT_SCAN, BT_LIST, BT_PAIR, BT_CONNECT, BT_DISCONNECT, BT_FORGET, BT_AUTO, BT_DOWN };
enum bt_state { BT_AVAILABLE, BT_PAIRED, BT_CONNECTED, BT_CONNECTED_UNPAIRED };
struct bt_context;
struct bt_row {
 struct bt_context *owner;
 lv_obj_t *object;
 char address[18], name[97];
 enum bt_state state;
 enum { BT_AUTO_NONE, BT_AUTO_ON, BT_AUTO_OFF } autoconnect;   /* only a saved headset or speaker has the choice */
};
struct bt_context {
 page_t *page;
 lv_obj_t *list;
 struct bt_row rows[32];
 unsigned count, stage;
 char address[18];
 bool saved;          /* the saved devices alone, without a search */
 char *files;         /* Share > Bluetooth: what to send, one path a line, to one of the devices that take files */
 bool away;           /* the Bluetooth page is open over it, to pair one */
 bool autoconnect;    /* the choice BT_AUTO stores */
};
struct bt_prompt_ctx {
 uint64_t op_id;
 uint32_t req_id;
 enum bt_prompt_kind kind;
 lv_obj_t *input;
 lv_obj_t *progress;
 bool dismissed;
};
struct bt_pair_state {
 struct bt_context *owner;
 uint64_t op_id;
 char address[18], peer_name[97];
 int sock_fd;
 pid_t child_pid;
 uint32_t active_req_id;
 enum bt_prompt_kind prompt_kind;
 uint32_t next_action_seq, pending_action_seq, last_acked_seq;
 uint8_t last_ack_status;
 bool cancel_sent, has_result, closing_prompt_from_agent;
 long long cancel_kill_deadline;
 struct bt_pair_msg last_result;
 unsigned discarded_messages;
 page_t *prompt_page;
 struct bt_prompt_ctx *prompt_ctx;
};
static struct bt_context *bt_busy;
static struct bt_pair_state bt_pair = { .sock_fd = -1, .child_pid = -1 };
static uint64_t bt_next_op_id;
static void bt_next(struct bt_context *c);
static void bt_done(int status,const char *output,void *user);
static void bt_cancel(page_t *p) {job_cancel_user(p->ctx);}
bool bt_operation_active(void) {return bt_pair.op_id || (bt_busy && (bt_busy->stage==BT_SCAN || bt_busy->stage==BT_PAIR));}
static bool bt_commits(unsigned stage) {return stage==BT_UP || (stage>=BT_CONNECT && stage<=BT_DOWN);}

static void bt_close_prompt_modal(void)
{
 page_t *p=bt_pair.prompt_page;
 struct bt_prompt_ctx *pc=bt_pair.prompt_ctx;
 if(!p)return;
 bt_pair.prompt_page=NULL;bt_pair.prompt_ctx=NULL;
 if(pc)pc->dismissed=true;
 if(page_top()==p){
  bt_pair.closing_prompt_from_agent=true;
  page_pop();
  bt_pair.closing_prompt_from_agent=false;
 }
}

static bool bt_pair_send(struct bt_pair_msg *m)
{
 if(bt_pair.sock_fd<0){bt_scrub(m,sizeof *m);return false;}
 ssize_t n;
 do{n=send(bt_pair.sock_fd,m,sizeof *m,MSG_NOSIGNAL);}while(n<0 && errno==EINTR);
 bt_scrub(m,sizeof *m);
 return n==(ssize_t)sizeof *m;
}

static void bt_pair_send_action(enum bt_action_kind action,uint32_t req_id,enum bt_cancel_reason reason,const char *secret)
{
 if(!bt_pair.op_id || bt_pair.sock_fd<0)return;
 uint32_t seq=++bt_pair.next_action_seq;if(!seq)seq=++bt_pair.next_action_seq;
 struct bt_pair_msg m;
 bt_msg_init(&m,BT_MSG_ACTION,bt_pair.op_id,bt_pair.address);
 m.req_id=req_id;m.action_seq=seq;m.action=(uint8_t)action;m.cancel_reason=(uint8_t)reason;
 if(secret)snprintf(m.secret,sizeof m.secret,"%s",secret);
 bt_pair.pending_action_seq=seq;
 bt_pair_send(&m);
}

static void bt_pair_request_cancel(enum bt_cancel_reason reason)
{
 if(!bt_pair.op_id)return;
 bt_close_prompt_modal();
 bt_pair.active_req_id=0;bt_pair.prompt_kind=BT_PROMPT_NONE;
 if(!bt_pair.cancel_sent){
  bt_pair.cancel_sent=true;
  bt_pair.cancel_kill_deadline=plat_now_ms()+3000;
  bt_pair_send_action(BT_ACTION_CANCEL_OP,0,reason,NULL);
  if(bt_pair.owner && bt_pair.owner->page)page_busy(bt_pair.owner->page,"Cancelling...",NULL);
 }
}

static void bt_pair_busy_cancel(page_t *p) {(void)p;bt_pair_request_cancel(BT_CANCEL_BACK);}

static void bt_pair_interrupt(enum bt_cancel_reason reason)
{
 if(bt_pair.op_id)bt_pair_request_cancel(reason);
}

static const char *bt_pair_outcome_toast(const struct bt_pair_msg *r)
{
 if(!r->available || r->outcome==BT_OUTCOME_UNAVAILABLE)return "Bluetooth state unavailable";
 if(r->bonded){
  if(!r->trusted || r->outcome==BT_OUTCOME_PAIRED_UNTRUSTED)return "Paired, trust unavailable";
  return r->connected || r->outcome==BT_OUTCOME_CONNECTED?"Connected":"Paired";
 }
 if(r->outcome==BT_OUTCOME_NOT_SAVED || r->paired || r->connected)return "Pairing not saved";
 if(r->outcome==BT_OUTCOME_BUSY)return "Bluetooth busy";
 if(r->outcome==BT_OUTCOME_REJECTED)return "Pairing rejected";
 if(r->outcome==BT_OUTCOME_TIMED_OUT)return "Pairing timed out";
 /* Stock bluetooth_pairing_device_down_error_message, without the name like the other outcomes. */
 if(r->outcome==BT_OUTCOME_UNREACHABLE)return "Can't communicate with device";
 if(r->outcome==BT_OUTCOME_CANCELLED)
  return r->cancel_reason==BT_CANCEL_REMOTE?"Pairing cancelled":NULL;
 return "Pairing failed";
}

static void bt_pair_finish(void)
{
 if(!bt_pair.op_id)return;
 bt_close_prompt_modal();
 if(bt_pair.sock_fd>=0){
  plat_unwatch_fd(bt_pair.sock_fd);
  close(bt_pair.sock_fd);bt_pair.sock_fd=-1;
 }
 struct bt_pair_msg res=bt_pair.last_result;
 if(!bt_pair.has_result){
  bt_msg_init(&res,BT_MSG_RESULT,bt_pair.op_id,bt_pair.address);
  res.available=0;res.outcome=BT_OUTCOME_UNAVAILABLE;
 }
 struct bt_context *c=bt_pair.owner;
 bt_pair.op_id=0;bt_pair.owner=NULL;bt_pair.active_req_id=0;
 bt_pair.prompt_kind=BT_PROMPT_NONE;bt_pair.cancel_kill_deadline=0;

 const char *toast=bt_pair_outcome_toast(&res);
 if(toast)shell_toast_outcome(toast);
 /* Stock scans again when the selected device ends unbonded (BluetoothPairingDetail
  * onDeviceBondStateChanged -> enableScanning), so the list shows who is in range now; not
  * after Back, End, a call or the lid (stock's page has stopped scanning by then). */
 bool interrupted=res.cancel_reason>=BT_CANCEL_BACK && res.cancel_reason<=BT_CANCEL_LID_CLOSED;
 bool rescan=res.available && !res.bonded && res.outcome!=BT_OUTCOME_UNAVAILABLE && !interrupted;
 bt_scrub(&res,sizeof res);

 if(!c)return;
 if(!c->page){
  if(bt_busy==c)bt_busy=NULL;
  free(c);return;
 }
 if(rescan){c->stage=BT_SCAN;page_busy(c->page,"Scanning...",bt_cancel);}
 else{c->stage=BT_LIST;page_busy(c->page,"Pairing...",NULL);}
 bt_next(c);
}

static bool bt_prompt_code_valid(const struct bt_prompt_ctx *pc)
{
 if(!pc || !pc->input)return false;
 const char *t=lv_textarea_get_text(pc->input);
 return pc->kind==BT_PROMPT_ENTER_PASSKEY?bt_valid_digits(t,BT_PASSKEY_LEN):bt_valid_pin(t);
}

static void bt_prompt_input_changed(lv_event_t *e)
{
 page_t *p=lv_event_get_user_data(e);
 struct bt_prompt_ctx *pc=p?p->ctx:NULL;
 if(!p || !pc)return;
 page_set_softkeys(p,"",bt_prompt_code_valid(pc)?"Pair":"","Cancel");
}

static void bt_prompt_submit(page_t *p)
{
 struct bt_prompt_ctx *pc=p?p->ctx:NULL;
 if(!pc || pc->dismissed || pc->op_id!=bt_pair.op_id || pc->req_id!=bt_pair.active_req_id)return;
 if(pc->kind==BT_PROMPT_CONFIRM_PASSKEY || pc->kind==BT_PROMPT_AUTHORIZE_PAIRING){
  uint32_t req=pc->req_id;
  bt_pair.active_req_id=0;bt_pair.prompt_kind=BT_PROMPT_NONE;
  bt_close_prompt_modal();
  if(bt_pair.owner && bt_pair.owner->page)page_busy(bt_pair.owner->page,"Pairing...",bt_pair_busy_cancel);
  bt_pair_send_action(BT_ACTION_ACCEPT,req,BT_CANCEL_NONE,NULL);
  return;
 }
 if((pc->kind==BT_PROMPT_ENTER_PASSKEY || pc->kind==BT_PROMPT_ENTER_PIN) && bt_prompt_code_valid(pc)){
  char secret[18];
  snprintf(secret,sizeof secret,"%s",lv_textarea_get_text(pc->input));
  lv_textarea_set_text(pc->input,"");
  uint32_t req=pc->req_id;
  enum bt_action_kind act=pc->kind==BT_PROMPT_ENTER_PASSKEY?BT_ACTION_SUBMIT_PASSKEY:BT_ACTION_SUBMIT_PIN;
  bt_pair.active_req_id=0;bt_pair.prompt_kind=BT_PROMPT_NONE;
  bt_close_prompt_modal();
  if(bt_pair.owner && bt_pair.owner->page)page_busy(bt_pair.owner->page,"Pairing...",bt_pair_busy_cancel);
  bt_pair_send_action(act,req,BT_CANCEL_NONE,secret);
  bt_scrub(secret,sizeof secret);
 }
}

static void bt_prompt_ready(lv_event_t *e) {bt_prompt_submit(lv_event_get_user_data(e));}

static bool bt_prompt_key(page_t *p,int code)
{
 struct bt_prompt_ctx *pc=p->ctx;
 if(!pc)return false;
 if(code==K_OK && (pc->kind==BT_PROMPT_CONFIRM_PASSKEY || pc->kind==BT_PROMPT_AUTHORIZE_PAIRING)){
  bt_prompt_submit(p);return true;
 }
 return false;
}

static void bt_prompt_right(page_t *p)
{
 struct bt_prompt_ctx *pc=p->ctx;
 if(pc && !pc->dismissed && pc->op_id==bt_pair.op_id && pc->req_id==bt_pair.active_req_id){
  uint32_t req=pc->req_id;
  if(pc->input)lv_textarea_set_text(pc->input,"");
  bt_pair.active_req_id=0;bt_pair.prompt_kind=BT_PROMPT_NONE;
  bt_close_prompt_modal();
  if(bt_pair.owner && bt_pair.owner->page)page_busy(bt_pair.owner->page,"Cancelling...",NULL);
  bt_pair_send_action(BT_ACTION_REJECT,req,BT_CANCEL_NONE,NULL);
  return;
 }
 page_pop();
}

static void bt_prompt_shown(page_t *p)
{
 struct bt_prompt_ctx *pc=p->ctx;
 if(!pc || pc->dismissed || bt_pair.prompt_page!=p || pc->op_id!=bt_pair.op_id){
  bt_pair.closing_prompt_from_agent=true;
  page_pop();
  bt_pair.closing_prompt_from_agent=false;
 }
}

static void bt_prompt_destroy(page_t *p)
{
 struct bt_prompt_ctx *pc=p->ctx;
 if(pc){
  if(pc->input)lv_textarea_set_text(pc->input,"");
  if(bt_pair.prompt_page==p){bt_pair.prompt_page=NULL;bt_pair.prompt_ctx=NULL;}
  if(!bt_pair.closing_prompt_from_agent && !pc->dismissed &&
     bt_pair.op_id==pc->op_id && !bt_pair.cancel_sent){
   bt_pair_request_cancel(shell_returning_home()?BT_CANCEL_END:BT_CANCEL_BACK);
  }
  free(pc);
 }
}

static void bt_open_prompt_modal(const struct bt_pair_msg *m)
{
 if(m->prompt_kind==BT_PROMPT_DISPLAY_PASSKEY && bt_pair.prompt_page &&
    bt_pair.prompt_ctx && bt_pair.active_req_id==m->req_id && bt_pair.prompt_ctx->progress){
  page_progress_set(bt_pair.prompt_ctx->progress,m->entered<=6?(int)m->entered:6);
  return;
 }
 bt_close_prompt_modal();
 if(bt_pair.owner && bt_pair.owner->page)page_busy(bt_pair.owner->page,NULL,NULL);

 struct bt_prompt_ctx *pc=calloc(1,sizeof *pc);
 if(!pc){bt_pair_request_cancel(BT_CANCEL_BACK);return;}
 pc->op_id=m->op_id;pc->req_id=m->req_id;pc->kind=(enum bt_prompt_kind)m->prompt_kind;

 page_t *p=NULL;
 if(pc->kind==BT_PROMPT_CONFIRM_PASSKEY){
  p=page_code_dialog("Pair with device?",m->peer_name,m->secret,0,NULL);
  if(p)page_set_softkeys(p,"","Pair","Cancel");
 }else if(pc->kind==BT_PROMPT_AUTHORIZE_PAIRING){
  p=page_code_dialog("Pair with device?",m->peer_name,NULL,0,NULL);
  if(p)page_set_softkeys(p,"","Pair","Cancel");
 }else if(pc->kind==BT_PROMPT_DISPLAY_PASSKEY){
  p=page_code_dialog("Pairing code",m->peer_name,m->secret,6,&pc->progress);
  if(p){
   page_progress_set(pc->progress,m->entered<=6?(int)m->entered:6);
   page_set_softkeys(p,"","","Cancel");
  }
 }else if(pc->kind==BT_PROMPT_DISPLAY_PIN){
  p=page_code_dialog("Pairing code",m->peer_name,m->secret,0,NULL);
  if(p)page_set_softkeys(p,"","","Cancel");
 }else if(pc->kind==BT_PROMPT_ENTER_PASSKEY || pc->kind==BT_PROMPT_ENTER_PIN){
  p=page_push(m->peer_name);
  if(p){
   bool passkey=pc->kind==BT_PROMPT_ENTER_PASSKEY;
   pc->input=page_code_input(p,passkey?"Passkey":"PIN",passkey?BT_PASSKEY_LEN:BT_PIN_MAX_LEN,
                             passkey,bt_prompt_input_changed,bt_prompt_ready,p);
   page_set_softkeys(p,"",bt_prompt_code_valid(pc)?"Pair":"","Cancel");
  }
 }
 if(!p){free(pc);bt_pair_request_cancel(BT_CANCEL_BACK);return;}
 p->ctx=pc;p->on_key=bt_prompt_key;p->on_right=bt_prompt_right;
 p->on_show=bt_prompt_shown;p->on_destroy=bt_prompt_destroy;
 bt_pair.prompt_page=p;bt_pair.prompt_ctx=pc;
 bt_pair.active_req_id=m->req_id;bt_pair.prompt_kind=pc->kind;
}

static void bt_pair_drain_fd(int fd)
{
 for(unsigned i=0;i<32 && bt_pair.op_id && bt_pair.sock_fd==fd;i++){
  struct bt_pair_msg msg;
  ssize_t n=recv(fd,&msg,sizeof msg,MSG_DONTWAIT|MSG_TRUNC);
  if(n==0){
   bt_scrub(&msg,sizeof msg);
   bt_pair_finish();return;
  }
  if(n<0){
   bt_scrub(&msg,sizeof msg);
   if(errno==EINTR)continue;
   if(errno==EAGAIN || errno==EWOULDBLOCK)return;
   bt_pair_finish();return;
  }
  if((size_t)n!=sizeof msg || !bt_msg_validate(&msg,(size_t)n) ||
     msg.op_id!=bt_pair.op_id || strcmp(msg.address,bt_pair.address)!=0){
   bt_pair.discarded_messages++;
   bt_scrub(&msg,sizeof msg);continue;
  }
  if(msg.type==BT_MSG_PROMPT){
   if(bt_pair.cancel_sent){bt_scrub(&msg,sizeof msg);continue;}
   if(plat_lid_closed()){bt_scrub(&msg,sizeof msg);bt_pair_request_cancel(BT_CANCEL_LID_CLOSED);continue;}
   if(apps_call_in_progress()){bt_scrub(&msg,sizeof msg);bt_pair_request_cancel(BT_CANCEL_INCOMING_CALL);continue;}
   bt_open_prompt_modal(&msg);
  }else if(msg.type==BT_MSG_PROMPT_CANCEL){
   if(!bt_pair.active_req_id || msg.req_id!=bt_pair.active_req_id)bt_pair.discarded_messages++;
   else{
    bt_close_prompt_modal();
    bt_pair.active_req_id=0;bt_pair.prompt_kind=BT_PROMPT_NONE;
    if(bt_pair.owner && bt_pair.owner->page)
     page_busy(bt_pair.owner->page,bt_pair.cancel_sent?"Cancelling...":"Pairing...",
               bt_pair.cancel_sent?NULL:bt_pair_busy_cancel);
   }
  }else if(msg.type==BT_MSG_ACK){
   if(!msg.action_seq || msg.action_seq>bt_pair.next_action_seq)bt_pair.discarded_messages++;
   else{
    bt_pair.last_acked_seq=msg.action_seq;bt_pair.last_ack_status=msg.ack_status;
    if(bt_pair.pending_action_seq==msg.action_seq)bt_pair.pending_action_seq=0;
   }
  }else if(msg.type==BT_MSG_RESULT){
   bt_pair.has_result=true;bt_pair.last_result=msg;
   bt_scrub(&msg,sizeof msg);
   bt_pair_finish();return;
  }else bt_pair.discarded_messages++;
  bt_scrub(&msg,sizeof msg);
 }
}

static void bt_pair_fd_ready(int fd,short events,void *user)
{
 (void)user;
 bt_pair_drain_fd(fd);
 if(bt_pair.op_id && bt_pair.sock_fd==fd && (events&(POLLERR|POLLNVAL)))bt_pair_finish();
}

static void bt_pair_child_exited(int status,void *user)
{
 (void)status;
 uint64_t exited_op=(uint64_t)(uintptr_t)user;
 if(bt_pair.op_id!=exited_op){return;}
 bt_pair.child_pid=-1;
 if(bt_pair.sock_fd>=0)bt_pair_drain_fd(bt_pair.sock_fd);
 if(bt_pair.op_id==exited_op)bt_pair_finish();
}

static void bt_pair_tick(long long now)
{
 if(bt_pair.op_id && bt_pair.cancel_kill_deadline && now>=bt_pair.cancel_kill_deadline){
  bt_pair.cancel_kill_deadline=0;
  if(bt_pair.child_pid>1){kill(-bt_pair.child_pid,SIGKILL);kill(bt_pair.child_pid,SIGKILL);waitpid(bt_pair.child_pid,NULL,0);bt_pair.child_pid=-1;}
  bt_pair_finish();
 }
}

#ifndef BT_PAIR_TRANSPORT_HOOK
static bool bt_pair_open_transport(uint64_t op_id,const char *address,int *out_fd,pid_t *out_pid)
{
 *out_fd=-1;*out_pid=-1;
 const char *mock=getenv("FLIPUI_MOCK");
 const char *sock_override=mock?getenv("FLIPUI_BT_PAIR_SOCK"):NULL;
 if(sock_override && sock_override[0]){
  struct sockaddr_un sun={.sun_family=AF_UNIX};
  if(strlen(sock_override)>=sizeof sun.sun_path)return false;
  strcpy(sun.sun_path,sock_override);
  int fd=socket(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC|SOCK_NONBLOCK,0);
  if(fd<0)return false;
  if(connect(fd,(const struct sockaddr *)&sun,sizeof sun)<0){close(fd);return false;}
  *out_fd=fd;return true;
 }
 const char *helper=NULL;
 if(mock){
  const char *test_helper=getenv("FLIPUI_BT_PAIR_HELPER");
  const char *test_bus=getenv("FLIP_BT_BUS_ADDRESS");
  if(test_helper && test_helper[0] && test_bus && test_bus[0])helper=test_helper;
  else{
   int sv[2];
   if(socketpair(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC|SOCK_NONBLOCK,0,sv)<0)return false;
   struct bt_pair_msg syn;
   bt_msg_init(&syn,BT_MSG_RESULT,op_id,address);
   syn.available=1;syn.paired=1;syn.bonded=1;syn.trusted=1;syn.outcome=BT_OUTCOME_PAIRED;
   /* A fixture can ask for another end: $FLIPUI_MOCK/flip-bt-pair = "OUTCOME [CANCEL_REASON]" in
    * flip-bt-pair's own names, e.g. "not-saved", "unreachable", "cancelled lid-closed". */
   char outcome_path[PATH_MAX],outcome[48]="";snprintf(outcome_path,sizeof outcome_path,"%s/flip-bt-pair",mock);
   FILE *wanted=fopen(outcome_path,"re");
   if(wanted){
    if(fgets(outcome,sizeof outcome,wanted)){
     outcome[strcspn(outcome,"\n")]=0;
     char *reason=strchr(outcome,' ');if(reason)*reason++=0;
     for(unsigned o=BT_OUTCOME_PAIRED;o<=BT_OUTCOME_UNREACHABLE;o++)
      if(!strcmp(outcome,bt_outcome_name((enum bt_pair_outcome)o)))syn.outcome=(uint8_t)o;
     for(unsigned k=BT_CANCEL_BACK;reason && k<=BT_CANCEL_TIMEOUT;k++)
      if(!strcmp(reason,bt_cancel_reason_name((enum bt_cancel_reason)k)))syn.cancel_reason=(uint8_t)k;
     if(syn.outcome!=BT_OUTCOME_PAIRED)syn.paired=syn.bonded=syn.trusted=0;
    }
    fclose(wanted);
   }
   ssize_t wr=send(sv[1],&syn,sizeof syn,MSG_NOSIGNAL);
   close(sv[1]);
   if(wr!=(ssize_t)sizeof syn){close(sv[0]);return false;}
   *out_fd=sv[0];return true;
  }
 }else helper="flip-bt-pair";

 int sv[2];
 if(socketpair(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC,0,sv)<0)return false;
 if(sv[1]<3){
  int moved=fcntl(sv[1],F_DUPFD_CLOEXEC,3);
  if(moved<0){close(sv[0]);close(sv[1]);return false;}
  close(sv[1]);sv[1]=moved;
 }
 pid_t pid=fork();
 if(pid<0){close(sv[0]);close(sv[1]);return false;}
 if(pid==0){
  int null_fd=open("/dev/null",O_RDWR|O_CLOEXEC);
  if(null_fd<0 || dup2(null_fd,0)<0 || dup2(null_fd,1)<0 || dup2(null_fd,2)<0)_exit(127);
  for(int fd=0;fd<=2;fd++)if(fcntl(fd,F_SETFD,0)<0)_exit(127);
  if(fcntl(sv[1],F_SETFD,0)<0)_exit(127);
  char fd_buf[16];snprintf(fd_buf,sizeof fd_buf,"%d",sv[1]);
  setenv("FLIP_BT_PAIR_FD",fd_buf,1);
  if(!mock)setenv("PATH","/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",1);
  setsid();
  char *const argv[]={(char *)helper,NULL};
  if(!mock)_exit(ui_hook_exit_code(ui_hook_run(argv,&sv[1],1)));   /* flip-hookd runs it: the socket is its 3 */
  execvp(helper,argv);
  _exit(127);
 }
 close(sv[1]);
 fcntl(sv[0],F_SETFL,O_NONBLOCK);
 *out_fd=sv[0];*out_pid=pid;return true;
}
#endif

static void bt_pair_begin(struct bt_row *row)
{
 if(!row)return;
 if(bt_busy || bt_pair.op_id){shell_toast("Bluetooth busy");return;}
 struct bt_context *c=row->owner;
 uint64_t op_id=++bt_next_op_id;if(!op_id)op_id=++bt_next_op_id;
 int fd=-1;pid_t pid=-1;
 if(!bt_pair_open_transport(op_id,row->address,&fd,&pid)){
  shell_toast_outcome("Bluetooth state unavailable");return;
 }
 if(!plat_watch_fd(fd,bt_pair_fd_ready,NULL)){
  close(fd);
  if(pid>1){kill(-pid,SIGKILL);kill(pid,SIGKILL);waitpid(pid,NULL,0);}
  shell_toast_outcome("Bluetooth state unavailable");return;
 }
 if(pid>0 && !plat_watch_child(pid,bt_pair_child_exited,(void *)(uintptr_t)op_id)){
  plat_unwatch_fd(fd);close(fd);
  kill(-pid,SIGKILL);kill(pid,SIGKILL);waitpid(pid,NULL,0);
  shell_toast_outcome("Bluetooth state unavailable");return;
 }
 unsigned saved_discarded=bt_pair.discarded_messages;
 memset(&bt_pair,0,sizeof bt_pair);
 bt_pair.discarded_messages=saved_discarded;
 bt_pair.owner=c;bt_pair.op_id=op_id;bt_pair.sock_fd=fd;bt_pair.child_pid=pid;
 memcpy(bt_pair.address,row->address,sizeof bt_pair.address);
 memcpy(bt_pair.peer_name,row->name,sizeof bt_pair.peer_name);
 memcpy(c->address,row->address,sizeof c->address);
 bt_busy=c;c->stage=BT_PAIR;
 page_busy(c->page,"Pairing...",bt_pair_busy_cancel);

 struct bt_pair_msg start;
 bt_msg_init(&start,BT_MSG_START,op_id,row->address);
 if(!bt_pair_send(&start)){
  bt_pair_drain_fd(fd);
  if(bt_pair.op_id==op_id)bt_pair_finish();
 }
}

static void bt_begin(struct bt_context *c,unsigned stage,const char *text)
{
 if(bt_busy || bt_pair.op_id){shell_toast("Bluetooth busy");return;}
 bt_busy=c;c->stage=stage;
 page_busy(c->page,text,NULL);bt_next(c);
}
static void bt_change(struct bt_row *row,unsigned stage,const char *text)
{
 if(!row)return;
 if(bt_busy || bt_pair.op_id){shell_toast("Bluetooth busy");return;}
 struct bt_context *c=row->owner;
 memcpy(c->address,row->address,sizeof c->address);
 bt_begin(c,stage,text);
}
/* Files to the device chosen. The program answers once its first word is on the way (bt_receive.c shows the rest). */
static void bt_send_begun(int status,const char *output,void *user)
{
 (void)output;(void)user;
 if(status)shell_toast_outcome("File not sent");
}
static void bt_send(struct bt_row *row)
{
 if(bt_files_moving()){shell_toast("Bluetooth busy");return;}
 const char *argv[PAGE_PICKS+4]={"flip-bt-receive","send",row->address};unsigned n=3;
 for(char *line=row->owner->files,*next;line && *line && n<PAGE_PICKS+3;line=next){
  next=strchr(line,'\n');if(next)*next++=0;
  argv[n++]=line;
 }
 job_run_argv(argv,bt_send_begun,NULL,true);
 page_pop();
}
static void bt_pick(lv_event_t *e)
{
 struct bt_row *row=lv_event_get_user_data(e);
 if(row->owner->files)bt_send(row);
 else if(row->state==BT_AVAILABLE || row->state==BT_CONNECTED_UNPAIRED)bt_pair_begin(row);
 else if(row->state==BT_PAIRED)bt_change(row,BT_CONNECT,"Connecting...");
}
static const char *bt_centre(void *user)
{
 struct bt_row *row=user;
 if(row->owner->files)return "Send";
 return row->state==BT_PAIRED?"Connect":row->state==BT_CONNECTED?"":"Pair";
}
static bool bt_parse_row(struct bt_row *row,const char *line,size_t length)
{
 if(length<20 || line[17]!='\t')return false;
 for(unsigned i=0;i<17;i++)
  if(i%3==2?line[i]!=':':!strchr("0123456789ABCDEF",line[i]))return false;
 const char *state=line+18,*name=memchr(state,'\t',length-18);
 if(!name)return false;
 size_t state_length=(size_t)(name-state);
 static const char *const autoconnect[]={"" /* BT_AUTO_NONE */," auto"," manual"};
 row->autoconnect=BT_AUTO_NONE;
 for(unsigned i=BT_AUTO_ON;i<=BT_AUTO_OFF;i++){
  size_t suffix=strlen(autoconnect[i]);
  if(state_length>suffix && !memcmp(name-suffix,autoconnect[i],suffix)){row->autoconnect=i;state_length-=suffix;break;}
 }
 if(state_length==9 && !memcmp(state,"available",9))row->state=BT_AVAILABLE;
 else if(state_length==6 && !memcmp(state,"paired",6))row->state=BT_PAIRED;
 else if(state_length==9 && !memcmp(state,"connected",9))row->state=BT_CONNECTED;
 else if(state_length==18 && !memcmp(state,"connected-unpaired",18))row->state=BT_CONNECTED_UNPAIRED;
 else return false;
 name++;
 size_t name_length=length-(size_t)(name-line);
 if(!name_length || name_length>=sizeof row->name || memchr(name,'\t',name_length) || memchr(name,'\r',name_length))return false;
 memcpy(row->address,line,17);row->address[17]=0;
 memcpy(row->name,name,name_length);row->name[name_length]=0;
 return true;
}
static struct bt_row *bt_focused(struct bt_context *c)
{
 return PAGE_FOCUSED(c->page,c->rows,c->count,object);
}
static void bt_render(struct bt_context *c,int status,const char *output,const char *empty)
{
 if(status==130 && c->count)return;
 struct page_place place=page_place_note(c->page);
 struct bt_row *focused=bt_focused(c);
 char address[18]="";
 if(focused)memcpy(address,focused->address,sizeof address);
 lv_obj_clean(c->list);c->count=0;
 lv_obj_t *same=NULL;
 static const struct page_row_keys keys={NULL,bt_centre};
 if(!status)for(const char *line=output;*line && c->count<sizeof c->rows/sizeof c->rows[0];){
  const char *end=strchr(line,'\n');
  if(!end){status=1;break;}
  struct bt_row *row=&c->rows[c->count];
  if(!bt_parse_row(row,line,(size_t)(end-line))){status=1;break;}
  c->count++;row->owner=c;
  const char *summary=row->state==BT_PAIRED?"Paired":row->state==BT_AVAILABLE?"":"Connected";
  lv_obj_t *text,*sub;
  row->object=page_setting_row(c->page,c->list,LV_SYMBOL_BLUETOOTH,row->name,false,&text,&sub,NULL);
  int battery=row->state==BT_CONNECTED || row->state==BT_CONNECTED_UNPAIRED?bt_battery(row->address):-1;
  if(battery>=0)lv_label_set_text_fmt(sub,"%s, %d%%",summary,battery);      /* no room for more */
  else lv_label_set_text_fmt(sub,"%s%s",summary,row->autoconnect==BT_AUTO_ON?", auto-connect":"");
  if(!summary[0])lv_obj_add_flag(sub,LV_OBJ_FLAG_HIDDEN);
  page_add_focusable(c->page,row->object);
  lv_obj_add_event_cb(row->object,bt_pick,LV_EVENT_CLICKED,row);
  page_row_keys(row->object,&keys,row);
  if(!strcmp(row->address,address))same=row->object;
  line=end+1;
 }
 if(status && c->count){lv_obj_clean(c->list);c->count=0;}
 if(c->count)page_place_restore(c->page,place,same);
 else page_empty(c->list,status==130?"Scan stopped":status?"Bluetooth unavailable":empty);
 page_set_softkeys(c->page,c->saved && !c->count?"":"Options",c->count || c->saved?"":c->files?"Pair":"Scan","Back");
}
static const char *bt_outcome(unsigned stage,int status,const char *output)
{
 if(status==3 || status==124)return "Bluetooth state unavailable";
 if(!status){
  if(!strcmp(output,"connected\n"))return "Connected";
  if(!strcmp(output,"paired\n"))return "Paired";
  if(!strcmp(output,"paired-untrusted\n"))return "Paired, trust unavailable";
  if(!strcmp(output,"not-saved\n"))return "Pairing not saved";
  if(!strcmp(output,"disconnected\n"))return "Disconnected";
  if(!strcmp(output,"forgotten\n"))return "Device forgotten";
  if(!strcmp(output,"auto-connect-on\n"))return "Auto-connect on";
  if(!strcmp(output,"auto-connect-off\n"))return "Auto-connect off";
  return "Bluetooth state unavailable";
 }
 static const char *const failures[]={"Pairing failed","Could not connect","Could not disconnect","Could not forget","Could not change"};
 return failures[stage-BT_PAIR];
}
static void bt_done(int status,const char *output,void *user)
{
 struct bt_context *c=user;
 if(!c->page){if(bt_commits(c->stage)){bt_busy=NULL;free(c);}return;}
 if(!status && c->stage==BT_UP){
  c->stage=c->files?BT_LIST:BT_SCAN;page_busy(c->page,c->files?"Loading...":"Scanning...",bt_cancel);bt_next(c);return;
 }
 if(c->stage==BT_SCAN && !status){c->stage=BT_LIST;bt_next(c);return;}
 if(c->stage>=BT_CONNECT && c->stage<=BT_AUTO){
  shell_toast_outcome(bt_outcome(c->stage,status,output));
  c->stage=BT_LIST;bt_next(c);return;
 }
 bt_busy=NULL;page_busy(c->page,NULL,NULL);
 if(c->stage==BT_DOWN){
  if(!status)bt_render(c,0,"","Bluetooth off");
  else shell_toast_outcome("Could not turn off");
 }else bt_render(c,status,output,c->saved?"No saved devices":"No devices");
}
static void bt_next(struct bt_context *c)
{
 const char *up[]={"flip-bt","up",NULL},*scan[]={"flip-bt-peers","scan",NULL};
 const char *list[]={"flip-bt-peers",c->files?"targets":c->saved?"saved":"list",NULL},*down[]={"flip-bt","down",NULL};
 static const char *const actions[]={"pair","connect","disconnect","forget","autoconnect"};
 const char *change[]={"flip-bt-peers",NULL,c->address,c->stage!=BT_AUTO?NULL:c->autoconnect?"on":"off",NULL};
 if(c->stage>=BT_PAIR && c->stage<=BT_AUTO)change[1]=actions[c->stage-BT_PAIR];
 const char *const *argv=c->stage==BT_UP?up:c->stage==BT_SCAN?scan:c->stage==BT_LIST?list:c->stage==BT_DOWN?down:change;
 job_run_argv(argv,bt_done,c,bt_commits(c->stage));
}
static void bt_free(page_t *p)
{
 struct bt_context *c=p->ctx;c->page=NULL;
 if(bt_pair.op_id && bt_pair.owner==c){
  bt_pair_request_cancel(shell_returning_home()?BT_CANCEL_END:BT_CANCEL_BACK);
  return;
 }
 if(bt_busy==c){
  if(bt_commits(c->stage))return;
  job_cancel_user(c);bt_busy=NULL;
 }
 free(c->files);free(c);
}
/* Share > Bluetooth: a device not paired yet is found and paired on the Bluetooth page, then the list is read again. */
static void bt_find(void *user) {struct bt_context *c=user;c->away=true;app_bt();}
static void bt_shown(page_t *p)
{
 struct bt_context *c=p->ctx;
 if(c->away){c->away=false;bt_begin(c,BT_UP,"Loading...");}
}
static void bt_begin_scan(page_t *p)
{
 bt_begin(p->ctx,BT_UP,"Turning on...");
}
static bool bt_key(page_t *p,int code)
{
 struct bt_context *c=p->ctx;
 if(code!=K_OK || c->count || c->saved)return false;
 if(c->files)bt_find(c);else bt_begin_scan(p);
 return true;
}
static void bt_menu_off(void *user)
{
 bt_begin(user,BT_DOWN,"Turning off...");
}
static void bt_menu_scan(void *user) {struct bt_context *c=user;bt_begin_scan(c->page);}
static void bt_menu_disconnect(void *user)
{
 bt_change(bt_focused(user),BT_DISCONNECT,"Disconnecting...");
}
static void bt_forget(void *user) {bt_change(user,BT_FORGET,"Forgetting...");}
static void bt_menu_forget(void *user)
{
 struct bt_row *row=bt_focused(user);
 if(row && (row->state==BT_PAIRED || row->state==BT_CONNECTED))page_confirm("Forget device?",row->name,"Forget",bt_forget,row);
}
static void bt_menu_autoconnect(void *user)
{
 struct bt_row *row=bt_focused(user);
 if(row){row->owner->autoconnect=row->autoconnect!=BT_AUTO_ON;bt_change(row,BT_AUTO,"Saving...");}
}
static void bt_options(page_t *parent)
{
 struct bt_context *c=parent->ctx;
 if(c->files){static const struct page_option find={LV_SYMBOL_BLUETOOTH,"Pair new device",bt_find};page_options(&find,1,c);return;}
 struct bt_row *row=bt_focused(c);
 struct page_option items[5];unsigned count=0;
 if(row && (row->state==BT_CONNECTED || row->state==BT_CONNECTED_UNPAIRED))items[count++]=(struct page_option){LV_SYMBOL_CLOSE,"Disconnect",bt_menu_disconnect};
 if(row && (row->state==BT_CONNECTED || row->state==BT_PAIRED))items[count++]=(struct page_option){LV_SYMBOL_TRASH,"Forget",bt_menu_forget};
 if(row && row->autoconnect)items[count++]=(struct page_option){LV_SYMBOL_LOOP,row->autoconnect==BT_AUTO_ON?"Turn off auto-connect":"Turn on auto-connect",bt_menu_autoconnect};
 if(!c->saved){
  items[count++]=(struct page_option){LV_SYMBOL_REFRESH,"Rescan",bt_menu_scan};
  items[count++]=(struct page_option){LV_SYMBOL_POWER,"Turn off",bt_menu_off};
 }
 if(count)page_options(items,count,c);
}
static void bt_open(bool saved,char *files)      /* FILES: its own from here on */
{
 struct bt_context *c=calloc(1,sizeof *c);if(!c){free(files);shell_toast("Memory unavailable");return;}
 page_t *p=page_push(files?"Send to":saved?"Saved devices":"Bluetooth");if(!p){free(files);free(c);return;}
 c->page=p;c->saved=saved;c->files=files;p->on_show=bt_shown;c->list=page_list(p);
 p->ctx=c;p->on_left=bt_options;p->on_destroy=bt_free;p->on_key=bt_key;
 page_set_softkeys(p,saved?"":"Options",saved || files?"":"Scan","Back");
 if(saved)bt_begin(c,BT_LIST,"Loading...");
 else bt_begin_scan(p);
}
static void app_bt(void) {bt_open(false,NULL);}

/* ============================================================ settings */
static bool write_setting(const char *name, int v) { return settings_write_int(name, v); }
/* Stock keypad brightness (TctSettings BrightnessSeekBarPreference): ten steps over these raw backlight levels,
 * shown as 10%..100%. A backlight with fewer levels of its own gets one step for each. A stored level outside the
 * table shows as its nearest step and is kept until changed. */
static const int bright_levels[] = { 10, 28, 56, 84, 112, 140, 168, 196, 224, 255 };
static int bright_steps(void)
{
	int own = plat_backlight_levels(), stock = (int)(sizeof bright_levels / sizeof bright_levels[0]);
	return own > 1 && own < stock ? own : stock;
}
static int bright_level(int step)
{
	int steps = bright_steps();
	return steps == (int)(sizeof bright_levels / sizeof bright_levels[0]) ? bright_levels[step] : (step + 1) * 255 / steps;
}
static int bright_step(int level)
{
	int best = 0;
	for (int i = 1; i < bright_steps(); i++)
		if (abs(bright_level(i) - level) < abs(bright_level(best) - level)) best = i;
	return best;
}
static void bright_label(lv_obj_t *label, int step) { if (label) lv_label_set_text_fmt(label, "%d%%", (step + 1) * 100 / bright_steps()); }
static void bright_changed(lv_event_t *e)
{
	lv_obj_t *control=lv_event_get_target(e);int step=lv_slider_get_value(control);   /* the slider's range is the table's */
	if(!write_setting("brightness",bright_level(step))){
		step=bright_step(settings_read_int("brightness",120));lv_slider_set_value(control,step,LV_ANIM_OFF);
	}
	bright_label(lv_event_get_user_data(e),step);
	plat_backlight(true);
}
static const int timeouts[] = { 15, 30, 60, 120, 300, 0 };
static void timeout_changed(lv_event_t *e)
{
	lv_obj_t *control=lv_event_get_target(e);unsigned choice=lv_dropdown_get_selected(control);
	if(choice>=sizeof timeouts/sizeof timeouts[0])return;
	if(!write_setting("screen_timeout",timeouts[choice])) {
		int saved=settings_read_int("screen_timeout",60);
		for(unsigned i=0;i<sizeof timeouts/sizeof timeouts[0];i++)if(timeouts[i]==saved)lv_dropdown_set_selected(control,i);
	}
}
/* One stored volume (0..100) for media and calls, moved in stock's steps (docs/ui/volume.md). A voice call has the
 * seven levels of the stock call volume (AudioService MAX_STREAM_VOLUME[STREAM_VOICE_CALL]); the audio service
 * derives the level from the same stored value with the same rule as volume_step() below. Anything else has the
 * fifteen steps of stock's media volume (MAX_STREAM_VOLUME[STREAM_MUSIC] = 15; TctSoundVolumeDialogActivity: 0..15,
 * one step per key, the step shown as a number); a stored value between two steps shows at the nearer one and is
 * kept until changed. Keys and the Sound slider move one step and show "step / steps". With nothing stored yet a
 * call is at the stock default, level 4. The open Sound page follows the value and the scale as calls come and go. */
#define VOLUME_STEPS 7
#define VOLUME_MEDIA_STEPS 15
#define VOLUME_CALL_DEFAULT 50   /* level 4 */
static int volume_target = 70, volume_sent, volume_applied = -1;
static bool volume_pending;
static lv_obj_t *volume_slider, *volume_label;
static page_t *sound_page, *sound_preview_page;
static void (*sound_preview_changed)(page_t *);
static bool volume_in_call(void) { return call_active && !call_ringing(); }
/* On a Bluetooth headset a call has the headset's own volume: 0..15, stock's STREAM_BLUETOOTH_SCO, media's steps. */
static bool volume_on_headset(void) { return volume_in_call() && bt_handsfree_audio() && !call_speaker; }
static bool volume_in_steps(void) { return volume_in_call() && !volume_on_headset(); }
static int volume_step(int value) { int step = value * VOLUME_STEPS / 100 + 1; return step > VOLUME_STEPS ? VOLUME_STEPS : step; }
static int volume_of_step(int step) { return ((step - 1) * 100 + (VOLUME_STEPS - 1) / 2) / (VOLUME_STEPS - 1); }
/* The scale in use: its first and last position, the position of a stored value and the value of a position. */
static int volume_first(void) { return volume_in_steps() ? 1 : 0; }
static int volume_last(void) { return volume_in_steps() ? VOLUME_STEPS : VOLUME_MEDIA_STEPS; }
static int volume_position(int value)
{ return volume_in_steps() ? volume_step(value) : (value * VOLUME_MEDIA_STEPS + 50) / 100; }
static int volume_of_position(int position)      /* past either end: volume_set() keeps it in 0..100 */
{
	return volume_in_steps() ? volume_of_step(position) : (position * 100 + VOLUME_MEDIA_STEPS / 2) / VOLUME_MEDIA_STEPS;
}
static int volume_value(void);
static int volume_at(void) { return volume_on_headset() ? bt_handsfree_volume() : volume_position(volume_value()); }
static int volume_value(void)    /* the stored value, or what applies while nothing is stored */
{
	int value = settings_read_int("volume", -1);
	return value >= 0 && value <= 100 ? value : volume_in_steps() ? VOLUME_CALL_DEFAULT : 70;
}
/* The ringer modes sit below the lowest level (stock's volume dialog): Down at level 0 is Vibrate, again Silent;
 * Up comes back through Vibrate to level 1. Not in a call and not during playback: there the keys are that
 * volume's and never reach the modes. */
static bool ringer_reachable(void) { return !volume_in_call() && !music_playing() && !media_playing(); }
static int ringer_shown(void) { return ringer_reachable() ? apps_ringer_mode() : RINGER_NORMAL; }
static const char *ringer_word(void)        /* what stands in the level's place; NULL in Normal, in a call, during playback */
{
	int mode = ringer_shown();
	return mode == RINGER_VIBRATE ? "Vibrate" : mode == RINGER_SILENT ? "Silent" : NULL;
}
void apps_volume_summary(char *out, size_t size)       /* Settings' Volume row: the level, or the mode in its place */
{
	const char *mode = ringer_word();
	if (mode) snprintf(out, size, "%s", mode);
	else snprintf(out, size, "%d / %d", volume_at(), volume_last());
}
/* The volume keys' panel (stock's volume dialog, named after the stream the keys move: STREAM_VOICE_CALL "Call",
 * STREAM_MUSIC "Media", else STREAM_RING "Alert sounds"). A key opens it, except over the Sound page, which shows
 * the level itself (stock's TctSoundVolumeDialogActivity takes the keys); while it is up, every change of the level,
 * the mode or the scale (a call starting or ending, a refused change put back) is shown in it. */
static void volume_panel(bool open)
{
	if (open ? sound_page && page_top() == sound_page : !page_volume_panel_shown()) return;
	int mode = ringer_shown();
	page_volume_panel(volume_on_headset() ? "Bluetooth call" : volume_in_call() ? "Call" : music_playing() || media_playing() ? "Media" : "Alert sounds",
		volume_at(), volume_last(),
		mode == RINGER_VIBRATE ? &stock_volume_vibrate_icon : mode == RINGER_SILENT ? &stock_volume_silent_icon : NULL,
		ringer_word());
}
static void volume_show(void)
{
	volume_panel(false);
	if (!volume_slider) return;
	page_set_softkeys(sound_page,"",call_active?"":apps_sound_preview_active(sound_page)?"Stop":"Test","Back");
	int position = volume_at();
	lv_slider_set_range(volume_slider, volume_first(), volume_last());
	lv_slider_set_value(volume_slider, position, LV_ANIM_OFF);
	const char *mode = ringer_word();
	if (mode) lv_label_set_text(volume_label, mode);
	else lv_label_set_text_fmt(volume_label, "%d / %d", position, volume_last());
}
static void volume_submit(void);
static void volume_done(int status, const char *output, void *user)
{
	(void)output; (void)user;
	volume_pending = false;
	if (status) {                    /* not applied: neither the stored value nor the screen may claim it */
		shell_toast("Audio unavailable");
		if (volume_applied >= 0) { volume_target = volume_applied; write_setting("volume", volume_applied); }
		volume_show(); return;
	}
	volume_applied = volume_sent;
	if (volume_target != volume_sent) volume_submit();
}
static void volume_submit(void)
{
	if (volume_pending) return;
	char value[8]; snprintf(value, sizeof value, "%d", volume_target);
	const char *args[] = {"flip-audio-native", "volume", value, NULL};
	volume_pending = true; volume_sent = volume_target;
	job_run_argv(args, volume_done, NULL, true);
}
static bool volume_set(int value)
{
	if (value < 0) value = 0;
	if (value > 100) value = 100;
	if (volume_applied < 0) volume_applied = volume_value();               /* what the audio service is using */
	bool saved = write_setting("volume", value);
	if (saved) { volume_target = value; volume_submit(); }
	volume_show();
	return saved;
}
static void volume_changed(lv_event_t *e)
{
	int position = lv_slider_get_value(lv_event_get_target(e));
	if (volume_on_headset()) { bt_handsfree_volume_set(position); volume_show(); }
	else volume_set(volume_of_position(position));
}
/* One step of the volume control, from the volume keys or the Sound page: the level, or below it the modes.
 * False when nothing could be saved (said by the settings writer). */
static bool volume_step_by(int direction)
{
	int mode = apps_ringer_mode(), position = volume_at();
	bool saved = true;
	if (volume_on_headset()) bt_handsfree_volume_set(position + direction);
	else if (ringer_reachable() && mode != RINGER_NORMAL) {
		if (direction < 0) { if (mode == RINGER_VIBRATE) saved = settings_write_int("ringer_mode", RINGER_SILENT); }
		else if (mode == RINGER_SILENT) saved = settings_write_int("ringer_mode", RINGER_VIBRATE);
		else saved = settings_write_int("ringer_mode", RINGER_NORMAL) && volume_set(volume_of_position(position > 1 ? position : 1));   /* a level set during music stays */
	} else if (ringer_reachable() && direction < 0 && position <= volume_first()) {
		saved = settings_write_int("ringer_mode", RINGER_VIBRATE);
		if (saved) vibrate(200);                               /* stock: entering Vibrate is felt */
	} else saved = volume_set(volume_of_position(position + direction));
	volume_show(); settings_tick(); page_refresh_softkeys();     /* the open Sound page's Volume row follows the keys */
	return saved;
}
static void sound_test_done(int status,const char *output,void *user)
{
	page_t *page=user;
	if (sound_preview_page!=page) return;
	sound_preview_page=NULL;
	sound_preview_changed(page);
	if (page_top()!=page || call_active) return;
	if (status==2) {
		if (!strncmp(output,"SKIPPED volume muted",20)) shell_toast("Volume muted");
		else if (!strncmp(output,"SKIPPED audio busy",18)) shell_toast("Audio busy");
	} else if (status && status!=130) shell_toast("Audio unavailable");
}
bool apps_sound_preview_active(page_t *page)
{
	return page && sound_preview_page==page;
}
void apps_sound_preview_play(page_t *page,const char *path,void (*changed)(page_t *))
{
	if (call_active || sound_preview_page) return;
	const char *args[]={"flip-audio-native","preview",path,NULL};
	sound_preview_page=page;
	sound_preview_changed=changed;
	changed(page);
	job_run_argv(args,sound_test_done,page,false);
}
void apps_sound_preview_cancel(page_t *page)
{
	if (sound_preview_page!=page) return;
	sound_preview_page=NULL;
	job_cancel_user(page);
	sound_preview_changed(page);
}
static void appearance_changed(lv_event_t *e)
{
	shell_set_dark_mode(lv_dropdown_get_selected(lv_event_get_target(e)) == 1);
	lv_dropdown_set_selected(lv_event_get_target(e),shell_dark_mode()?1:0);
}
static void display_wallpaper_focus(lv_event_t *event)
{
 page_t *page=lv_event_get_user_data(event);
 page->sk_mid=lv_event_get_code(event)==LV_EVENT_FOCUSED?"Open":"";
 if(page_top()==page)page_refresh_softkeys();
}
/* The Terminal's text size, also Zoom in / Zoom out in its Options (terminal.c) */
static void terminal_text_changed(lv_event_t *event) { terminal_set_text_size((int)lv_dropdown_get_selected(lv_event_get_target(event))); }
static void app_display(void)
{
	page_t *p = page_push("Display");
	if(!p)return;
	page_controls(p, true);
	p->sk_left = ""; p->sk_mid = ""; p->sk_right = "Back";
	int brightness = settings_read_int("brightness", 120), timeout = settings_read_int("screen_timeout", 60);
	unsigned chosen = 0;
	for (unsigned i = 0; i < sizeof timeouts / sizeof timeouts[0]; i++) if (timeouts[i] == timeout) chosen = i;
	lv_obj_t *value;
	page_slider_row(p, "Brightness", 0, bright_steps() - 1, bright_step(brightness), bright_changed, &value);
	bright_label(value, bright_step(brightness));
	page_choice_row(p, "Screen timeout", "15 seconds\n30 seconds\n1 minute\n2 minutes\n5 minutes\nNever", chosen, timeout_changed);
	page_choice_row(p, "Appearance", "Light\nDark", shell_dark_mode() ? 1 : 0, appearance_changed);
 lv_obj_t *wallpaper=list_item(p,p->root,LV_SYMBOL_IMAGE,"Wallpaper",wallpaper_open,NULL);
 lv_obj_add_event_cb(wallpaper,display_wallpaper_focus,LV_EVENT_FOCUSED,p);
 lv_obj_add_event_cb(wallpaper,display_wallpaper_focus,LV_EVENT_DEFOCUSED,p);
	if (!minimal_mode()) page_choice_row(p, "Terminal text", "Small\nMedium\nLarge", (unsigned)terminal_text_size(), terminal_text_changed);   /* last: the rows above keep their places */
 page_refresh_softkeys();
}

static void sound_test_changed(page_t *page) {(void)page;volume_show();}
static bool sound_key(page_t *page,int key)
{
	if (key==K_LEFT || key==K_RIGHT) {volume_step_by(key==K_RIGHT?1:-1);return true;}   /* the slider's steps, and the modes below it */
	if (key!=K_OK) return false;
	if (apps_sound_preview_active(page)) apps_sound_preview_cancel(page);
	else {                                     /* the chosen ringtone; the built-in tone when it is Off */
		char path[160];
		apps_sound_preview_play(page, tone_get(ringtone_choice(), false, path, sizeof path, NULL, 0) ? path : NULL, sound_test_changed);
	}
	return true;
}
static void sound_destroyed(page_t *page)
{
	apps_sound_preview_cancel(page);
	sound_page=NULL;
	volume_slider=volume_label=NULL;
}
void apps_open_sound(void)
{
	page_t *p = page_push("Volume");
	if (!p) return;
	page_controls(p, true);
	p->sk_left = ""; p->sk_mid = "Test";p->on_key=sound_key;
	p->on_destroy=sound_destroyed;p->on_hide=apps_sound_preview_cancel;
	sound_page=p;
	volume_slider=page_slider_row(p, "Volume", 0, VOLUME_MEDIA_STEPS, 0, volume_changed, &volume_label);
	volume_show();
	page_refresh_softkeys();
}
void apps_open_wifi(void) { app_wifi(); }
void apps_open_bt(void) { app_bt(); }
void apps_open_saved_bt(void) { bt_open(true,NULL); }
void apps_open_display(void) { app_display(); }
void apps_open_shortcut_settings(void) { open_shortcuts(page_top()); }

/* =============================================================== files */
static void app_files(void) { files_open(); }

/* =============================================================== power */
struct power_context {page_t *page;bool pending,reboot,going;};
static struct power_context *power_operation;
static void power_free(page_t *p)
{struct power_context *c=p->ctx;c->page=NULL;if(!c->pending && c!=power_operation)free(c);}
static void power_done(int status,const char *output,void *user)
{
 (void)output;struct power_context *c=user;c->pending=false;
 if(status){if(power_operation==c)power_operation=NULL;page_busy(c->page,NULL,NULL);shell_toast_outcome(c->reboot?"Could not reboot":"Could not power off");}
 if(!c->page && c!=power_operation)free(c);
}
/* The phone goes down once its sound has ended (POWER_SOUND_MS at most: a sound that hangs holds nothing up). */
#define POWER_SOUND_MS 3000
static void power_down(void)
{
 struct power_context *c=power_operation;if(!c || c->going)return;
 c->going=true;
 const char *argv[]={c->reboot?"reboot":"poweroff",NULL};job_run_argv(argv,power_done,c,true);
}
static void power_sounded(int status,const char *output,void *user){(void)status;(void)output;(void)user;power_down();}
static void power_waited(lv_timer_t *timer){(void)timer;power_down();}
static void power_start(bool reboot)
{
 page_t *p=page_top();if(!p || p->on_destroy!=power_free)return;
 struct power_context *c=p->ctx;if(power_operation || c->pending || p->busy_text[0])return;
 power_operation=c;c->pending=true;c->reboot=reboot;page_busy(p,reboot?"Restarting...":"Powering off...",NULL);
 c->going=false;
 char sound[256];lv_timer_t *limit=system_sound_path("power_off_sound","shutdown",sound,sizeof sound)?lv_timer_create(power_waited,POWER_SOUND_MS,NULL):NULL;
 if(!limit){power_down();return;}
 lv_timer_set_repeat_count(limit,1);
 const char *play[]={"flip-audio-native","notify",sound,NULL};job_run_argv(play,power_sounded,NULL,true);
}
static void power_confirmed(void *user) {power_start(user!=NULL);}
static void pw_confirm(lv_event_t *event)
{
 void *action=lv_event_get_user_data(event);
 page_confirm("Power",action?"Restart phone?":"Power off phone?",
              action?"Restart":"Power off",power_confirmed,action);
}
static void pw_screen(lv_event_t *e) { plat_backlight(false); page_pop(); }
static void app_power(void)
{
	if(power_operation && power_operation->page){page_reveal(power_operation->page);return;}
	struct power_context *c=power_operation?power_operation:calloc(1,sizeof *c);if(!c){shell_toast("Memory unavailable");return;}
	page_t *p = page_push("Power");if(!p){if(c!=power_operation)free(c);return;}
	c->page=p;p->ctx=c;p->on_destroy=power_free;
	p->sk_left = ""; p->sk_mid = "Select";
	lv_obj_t *l = page_list(p);
	/* Stock's power menu is "Power off", "Restart" (framework config_globalActionsList of this phone's build); its
	 * words are used. "Restart interface" is not offered: a tool of the bring-up, not a user's;
	 * the interface is restarted over the cable. "Screen off" stays until it is settled what stock's
	 * End key does at Home: with the lid open there is no other way to turn the screen off by hand. */
	list_item(p, l, LV_SYMBOL_EYE_CLOSE, "Screen off", pw_screen, NULL);
	list_item(p, l, LV_SYMBOL_LOOP, "Restart", pw_confirm, (void *)(uintptr_t)1);
	list_item(p, l, LV_SYMBOL_POWER, "Power off", pw_confirm, NULL);
	if(c==power_operation)page_busy(p,c->reboot?"Restarting...":"Powering off...",NULL);
	page_refresh_softkeys();
}

void apps_open_power(void) { app_power(); }
/* "Restart phone?" asked by another page (a setting that wants one): Cancel goes back to it, not to Power. */
static void restart_left(void *user)
{
	(void)user;
	page_t *p = page_top();
	if (p && p->on_destroy == power_free && !power_operation) page_pop();
}
static void restart_declined(void *user) { (void)user; lv_async_call(restart_left, NULL); }     /* the question is still going */
void apps_ask_restart(void)
{
	app_power();
	page_t *p = page_top();
	if (p && p->on_destroy == power_free && !power_operation)
		page_confirm_choice("Power", "Restart phone?", "Restart", power_confirmed, restart_declined, (void *)(uintptr_t)1, true);
}
static void call_end_done(int status, const char *output, void *user)
{
	(void)output;
	uintptr_t tag = (uintptr_t)user;                 /* session << 1 | issued while ringing */
	if (tag & 1) missed_refresh();                  /* the call log has this decline's outcome now (even a late one) */
	if (tag >> 1 != call_session) return;
	if (status) { call_ending = false; call_softkeys(); shell_toast_outcome("Call action failed"); }
}
/* Ends the calls named, in order, then takes back RESUME (a held call) if given. No call named: the only call (ATH). */
static bool call_end(const char *const ids[], int count, const char *resume)
{
	if (!(incoming || call_active) || call_ending) return false;
	const char *arguments[16] = {"flip-call", "hangup"}; int k = 2;
	for (int i = 0; i < count && k < 12; i++) if (ids[i] && ids[i][0]) { arguments[k++] = "--call"; arguments[k++] = ids[i]; }
	if (call_count > 1 && k == 2) return false;     /* several calls and none named: never ATH, it ends them all */
	if (resume) { arguments[k++] = "--resume"; arguments[k++] = resume; }
	call_ending = true;
	call_softkeys();
	call_tones_interrupt();
	job_run_argv(arguments, call_end_done, (void *)(call_session << 1 | (call_ringing() ? 1u : 0u)), true);
	return true;
}
static void call_dial_hangup_done(int status, const char *output, void *user) { (void)status; (void)output; (void)user; }
/* End while the dial is still on its way and the radio lists no call yet (the call audio or the radio not answering,
 * 2026-12-23 field test): the dial is stopped and the screen ends at once; the radio is told to end any call it was
 * still placing (ATH), and a call it lists after all comes back on screen from the call list. */
static bool call_dial_cancel(void)
{
	if (call_pending != 1 || call_count || call_origin[0] || call_ending) return false;
	call_pending = 0;                                 /* the stopped dial's completion is no failure to show */
	job_cancel_user((void *)call_generation);
	static const char *const hangup[] = {"flip-call", "hangup", NULL};
	job_run_argv(hangup, call_dial_hangup_done, NULL, true);
	call_ending = true;
	call_finished();
	return true;
}
/* Decline, and End while an answer connects: the call shown. */
static bool call_end_shown(void)
{
	if (call_dial_cancel()) return true;
	const char *ids[] = {call_origin};
	return call_end(ids, 1, NULL);
}
/* The End key (stock TelecomManager.endCall): the foreground call, active or dialled first, then ringing, then held.
 * A held call it leaves alone, no call ringing, is taken back (stock CallsManager.markCallAsRemoved). */
bool apps_end_call(void)
{
	if (call_count <= 1) return call_end_shown();
	if (call_pending == 1 && !call_shown_index) { shell_toast("Busy"); return true; }   /* the added call is not named yet */
	const struct listed_call *target = calls_first("023");
	const char *resume = target && !calls_first("45") ? call_identity_of(calls_first("1")) : NULL;
	if (!target) target = calls_first("45");
	if (!target) target = calls_first("1");
	const char *ids[] = {call_identity_of(target)};
	return call_end(ids, 1, resume);
}
/* Every call, ringing first (the lid). */
static bool call_end_all(void)
{
	if (call_count <= 1) return call_end_shown();
	const char *ids[8]; int n = 0;
	static const char *const groups[] = {"45", "023", "1"};
	for (size_t g = 0; g < sizeof groups / sizeof groups[0]; g++)
		for (int i = 0; i < call_count; i++)
			if (strchr(groups[g], '0' + call_list[i].state)) ids[n++] = call_identity_of(&call_list[i]);
	return call_end(ids, n, NULL);
}

/* The jack changed (shell_switch). The audio owner has moved the sound already; the call screen shows the route
 * it chose and the softkey that leaves it. */
void apps_headset_changed(int jack)
{
	(void)jack;
	jack_changes++;
	if (!call_active || call_ringing() || call_state < 0) return;
	call_options_close();                /* its choices were others */
	call_softkeys(); volume_show();
	call_route_refresh();
}
void apps_bt_volume_changed(void) { if (volume_on_headset()) { volume_show(); volume_panel(true); } }

/* A Bluetooth headset or a car: what its buttons and its display ask for (HFP's AT commands, each answered). The number it
 * dials goes the way of a dialled one: emergency numbers first, then the SIM, airplane mode and the carrier's rules. */
static struct dial_context bt_dial;
static void bt_dial_checked(int status, const char *output, void *user)
{
	(void)user;
	if (!bt_dial.checking) return;
	bt_dial.checking = false;
	bool emergency = false;
	if (status || !dial_emergency_said(output, &emergency)) { shell_toast_outcome("Could not call"); return; }
	dial_classified(&bt_dial, emergency);
}
static int bt_dial_number(const char *number)
{
	size_t length = strlen(number);
	if (bt_dial.checking || call_pending || call_ending || (call_active && call_ringing()) || length < 2 || length > MMI_DIAL_MAX ||
	    strspn(number + (number[0] == '+'), "0123456789") != length - (number[0] == '+')) return 3;
	snprintf(bt_dial.number, sizeof bt_dial.number, "%s", number);
	bt_dial.checking = dial_ask_emergency(number, bt_dial_checked, &bt_dial);
	if (!bt_dial.checking) dial_classified(&bt_dial, false);
	return 0;
}
static void bt_redial_found(int status, const char *output, void *user)
{
	(void)user;
	int result = 3;
	while (!status && result && *output) {
		char *row = strndup(output, strcspn(output, "\n")), *field[6];
		output += strcspn(output, "\n"); if (*output) output++;
		if (row && sms_fields(row, field) && !strcmp(field[1], "outgoing")) { result = bt_dial_number(field[4]); status = 1; }
		free(row);
	}
	bt_handsfree_answer(result);
}
static int bt_hold_action(int action)               /* AT+CHLD */
{
	const struct listed_call *waiting = calls_first("45"), *active = calls_first("0"), *held = calls_first("1");
	if (action == 0) {                           /* the waiting call refused, or the held one ended */
		const char *ids[] = {call_identity_of(waiting ? waiting : held)};
		return ids[0] && call_end(ids, 1, NULL) ? 0 : 3;
	}
	if (action == 1 && !waiting) return active && apps_end_call() ? 0 : 3;     /* and a held one is taken back */
	if (waiting) { call_answer_beside(action == 1); return call_pending == 2 ? 0 : 3; }
	if (active && held) return call_swap() ? 0 : 3;
	if (!active && !held) return 3;
	call_hold_request(active != NULL);
	return call_pending ? 0 : 3;
}
int apps_headset_asks(const char *what, const char *value)
{
	if (!strcmp(what, "hangup")) return apps_end_call() ? 0 : 3;
	if (!strcmp(what, "dtmf")) return call_state == 0 && !call_ending && call_tones_send(value[0]) ? 0 : 3;
	if (call_pending || call_ending) return 3;
	if (!strcmp(what, "answer")) {
		if (!call_ringing() || call_answer_until) return 3;
		call_answer(call_page);
		return 0;
	}
	if (!strcmp(what, "chld")) return call_active ? bt_hold_action(atoi(value)) : 3;
	if (!strcmp(what, "dial")) return bt_dial_number(value);
	if (!strcmp(what, "redial") && !call_active) {
		static const char *const argv[] = {"flip-call-log", "list-ui", "0", NULL};
		job_run_argv(argv, bt_redial_found, NULL, true);
		return -1;
	}
	return 3;
}

/* The headset button, as stock Telecom (HeadsetMediaButton, CallsManager.onMediaButton in TctGcsTelecom.apk):
 * ringing, a short press answers and a long one declines; in a call, short ends it and long toggles the
 * microphone; without a call, a short press plays or pauses (the viewer on top, else Music, as TclMusic's
 * MediaButtonIntentReceiver). A long press without a call does nothing (stock: the voice assistant). */
void apps_hook_key(bool long_press)
{
	if (call_active && call_ringing() && !call_answer_until) {
		if (long_press) call_hangup(call_page); else call_answer(call_page);
		return;
	}
	if (call_active && call_state >= 0) {        /* two calls: short swaps, long ends the current one */
		if (call_count > 1) { if (long_press || !call_swap()) apps_end_call(); }
		else if (long_press) call_mute_toggle(call_page); else apps_end_call();
		return;
	}
	if (!long_press && !media_button()) music_media_button();
}

void apps_lid_changed(bool closed)
{
	clock_lid_changed(closed);
	system_sound("lock_sounds",closed?"lock":"unlock");
 page_t *page=page_top();
 if(closed && page && page->on_key==dial_key)dial_hidden(page);
 if(closed)bt_pair_interrupt(BT_CANCEL_LID_CLOSED);
	camera_lid(closed);
	web_display(!closed);
	gallery_lid(closed);
	/* Closing the lid ends the calls when the call is on the earpiece (stock TctGcsTelecom CallsManager on
	 * ACTION_FLIP_STATE_CLOSE: route & (Bluetooth|wired|speaker) == 0 -> disconnectAllCalls); on a headset or the
	 * speaker the talk goes on. A ringing call is ended (stock counts it as ongoing). */
	bool talk_goes_on = shell_headset() || call_speaker || bt_handsfree_audio_coming();
	if (closed && call_active && (call_ringing() || !talk_goes_on)) {
		if (talk_goes_on && call_count > 1) call_end_shown();   /* the talk goes on: the waiting call is refused */
		else call_end_all();
	}
	else if (!closed && (call_state == 4 || call_state == 5) && !call_pending && !call_ending &&
	         settings_read_int("flip_open_to_answer_call", 1) == 1)      /* Answer options "Flip open" (stock default on) */
		call_answer(call_page);
	else if (!closed && !call_active) {
		if (call_page && page_top() == call_page) page_pop();   /* ended while closed: stock closes a missed call's screen at once */
		lid_opened_notice();
	}
}

static void call_silence(void)
{
	if (ring_silenced) return;
	ring_silenced = true;
	plat_vibrate(0);
	FILE *f = fopen("/run/flip-ui/call-silenced", "w");
	if (f) { fputs("1\n", f); fclose(f); }
	if (!plat_audio_control("ring-stop\n") && !access("/run/flip-audio.sock", F_OK)) {
		const char *args[] = {"flip-audio-native", "ring-stop", NULL};
		job_run_argv(args,NULL,NULL,true);
	}
	call_softkeys();
}
/* What rings is silenced by the side keys, whatever else they do: an alarm (as its own setting says) by the volume keys,
 * a call by the ringer key too. */
static bool silence_key(int code)
{
	if (code != K_RINGER && clock_volume_key(code)) return true;
	if (!call_ringing()) return false;
	if (!call_answer_until) call_silence();
	return true;
}
/* The lid is closed: the side keys do nothing (they are pressed by a pocket too: the ringer mode and the volume stay as
 * they are), but for what rings, the camera on the outer display, and what plays. Volume keys come once let go, or
 * HELD: the next or previous song. WAKING: the press that lights a dark outer display does that alone. */
bool apps_closed_press(int code, bool waking)
{
	if ((code == K_VOLUP || code == K_VOLDOWN || code == K_RINGER) && silence_key(code)) return true;
	if (waking) return true;
	if (code == K_CAMERA) camera_outer_toggle();
	else if (code == K_RINGER && camera_outer_open()) camera_outer_shoot();
	else if (code == K_RINGER && music_outer_controls()) music_media_button();
	else return code != K_VOLUP && code != K_VOLDOWN;
	return true;
}
/* A closed phone is held the other way up: the key that is Down on an open one is the upper one, so louder and next. */
void apps_closed_volume(int code, bool held)
{
	bool upper = code == K_VOLDOWN;
	if (camera_outer_open() || !music_outer_controls()) return;
	if (held) music_step(upper);
	else if (music_playing()) volume_step_by(upper ? 1 : -1);
}
void apps_volume_key(int code)
{
	if (silence_key(code)) return;
	if (volume_step_by(code == K_VOLUP ? 1 : -1)) volume_panel(true);   /* not saved: said by the settings writer */
}
/* A ringer-mode button (the Vortex V3 side button): Ring -> Vibrate -> Silent -> Ring, shown in the volume panel; it
 * silences a ringing call as the volume keys do. */
void apps_ringer_key(void)
{
	if (silence_key(K_RINGER)) return;
	int mode = apps_ringer_mode();
	int next = mode == RINGER_NORMAL ? RINGER_VIBRATE : mode == RINGER_VIBRATE ? RINGER_SILENT : RINGER_NORMAL;
	bool saved = settings_write_int("ringer_mode", next);
	if (saved && next == RINGER_NORMAL && volume_position(volume_value()) < 1) saved = volume_set(volume_of_position(1));
	if (saved && next == RINGER_VIBRATE) vibrate(200);                  /* entering Vibrate is felt, as from the keys */
	volume_show(); settings_tick(); page_refresh_softkeys(); outer_draw();   /* the outer display shows the mode too */
	if (saved) volume_panel(true);
}
