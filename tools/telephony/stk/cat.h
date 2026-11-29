/* SIM Toolkit (CAT, ETSI TS 102 223 / 3GPP TS 31.111): parse proactive commands, build terminal responses and
 * envelopes. Dependency-free C99 for flip-rild. Hex strings in/out are exactly what the stock RIL uses:
 *   URC 1013 STK_PROACTIVE_COMMAND (hex)   -> cat_parse() -> cat_policy() -> UI or automatic answer
 *   request 70 STK_SEND_TERMINAL_RESPONSE   <- cat_terminal_response()
 *   request 69 STK_SEND_ENVELOPE_COMMAND    <- cat_envelope_menu_selection() / cat_envelope_event()
 *   URC 1014 STK_EVENT_NOTIFY: command the MODEM already handles (SEND SMS/SS/USSD, REFRESH, timers...): show
 *            its alpha text if any, never answer it.   URC 1015 CALL_SETUP -> request 71 int[1] accept 1/0.
 *   request 103 REPORT_STK_SERVICE_IS_RUNNING: send once this handler is wired, at SIM ready.
 * Unsupported commands are answered "command beyond terminal capabilities" (0x30), as the stock CatService does,
 * so the SIM never waits on us.
 */
#ifndef FLIP_CAT_H
#define FLIP_CAT_H

#include <stddef.h>
#include <stdint.h>

#define CAT_TEXT_MAX 512  /* UTF-8 bytes */
#define CAT_ITEMS_MAX 32
#define CAT_EVENTS_MAX 16

enum cat_type {
	CAT_REFRESH = 0x01, CAT_MORE_TIME = 0x02, CAT_POLL_INTERVAL = 0x03, CAT_POLLING_OFF = 0x04,
	CAT_SET_UP_EVENT_LIST = 0x05, CAT_SET_UP_CALL = 0x10, CAT_SEND_SS = 0x11, CAT_SEND_USSD = 0x12,
	CAT_SEND_SMS = 0x13, CAT_SEND_DTMF = 0x14, CAT_LAUNCH_BROWSER = 0x15, CAT_PLAY_TONE = 0x20,
	CAT_DISPLAY_TEXT = 0x21, CAT_GET_INKEY = 0x22, CAT_GET_INPUT = 0x23, CAT_SELECT_ITEM = 0x24,
	CAT_SET_UP_MENU = 0x25, CAT_PROVIDE_LOCAL_INFO = 0x26, CAT_TIMER_MANAGEMENT = 0x27,
	CAT_SET_UP_IDLE_MODE_TEXT = 0x28, CAT_LANGUAGE_NOTIFICATION = 0x35, CAT_OPEN_CHANNEL = 0x40,
	CAT_CLOSE_CHANNEL = 0x41, CAT_RECEIVE_DATA = 0x42, CAT_SEND_DATA = 0x43, CAT_GET_CHANNEL_STATUS = 0x44,
};

enum cat_result {
	CAT_OK = 0x00, CAT_OK_PARTIAL = 0x01, CAT_OK_MISSING_INFO = 0x02, CAT_OK_ICON_NOT_DISPLAYED = 0x04,
	CAT_TERMINATED_BY_USER = 0x10, CAT_BACKWARD = 0x11, CAT_NO_RESPONSE = 0x12, CAT_HELP_REQUESTED = 0x13,
	CAT_TERMINAL_UNABLE = 0x20, CAT_USER_REJECTED = 0x22, CAT_BEYOND_CAPABILITIES = 0x30,
	CAT_TYPE_NOT_UNDERSTOOD = 0x31, CAT_DATA_NOT_UNDERSTOOD = 0x32, CAT_REQUIRED_VALUES_MISSING = 0x36,
};

enum cat_action {
	CAT_ACT_REJECT,          /* answer cat_terminal_response(cmd, CAT_BEYOND_CAPABILITIES) now */
	CAT_ACT_ACK,             /* answer CAT_OK now (event list stored, language noted, idle text stored...) */
	CAT_ACT_STORE_MENU,      /* keep cmd as the SIM menu ("SIM services" app), answer CAT_OK now */
	CAT_ACT_REMOVE_MENU,     /* SET UP MENU with no items: remove the app, answer CAT_OK */
	CAT_ACT_UI_DISPLAY,      /* DISPLAY TEXT: show; answer CAT_OK when shown (immediate) or when the user dismisses */
	CAT_ACT_UI_INKEY,        /* GET INKEY: one key; answer with cat_terminal_response_text */
	CAT_ACT_UI_INPUT,        /* GET INPUT: text entry (min/max length, digits only?, hidden?) */
	CAT_ACT_UI_SELECT,       /* SELECT ITEM: list; answer with cat_terminal_response_item */
	CAT_ACT_LOCAL_INFO,      /* PROVIDE LOCAL INFORMATION date/time (qual 3) or language (qual 4): build & answer */
};

typedef struct {
	uint8_t id;
	char text[CAT_TEXT_MAX];
} cat_item;

typedef struct {
	uint8_t number, type, qualifier;
	uint8_t dest_device;           /* device identities destination (0x81 terminal, 0x82 display...) */
	int has_alpha;                 /* alpha identifier present (may be empty: "show nothing") */
	char alpha[CAT_TEXT_MAX];
	char text[CAT_TEXT_MAX];       /* text string (DISPLAY TEXT, GET INPUT prompt, idle text...) */
	char default_text[CAT_TEXT_MAX];
	int n_items;
	cat_item items[CAT_ITEMS_MAX];
	uint8_t default_item;          /* item identifier tag, 0 = none */
	uint8_t min_len, max_len;      /* response length (GET INPUT) */
	int n_events;
	uint8_t events[CAT_EVENTS_MAX];
	int duration_ms;               /* duration tag, -1 = none */
	char language[3];              /* LANGUAGE NOTIFICATION */
	int truncated;                 /* something did not fit (still usable) */
} cat_cmd;

/* hex (as in URC 1013) -> cmd. 0 ok, -1 malformed (answer CAT_DATA_NOT_UNDERSTOOD if cmd->type was read). */
int cat_parse(const char *hex, cat_cmd *cmd);
enum cat_action cat_policy(const cat_cmd *cmd);

/* Text decoding helpers (also used for alpha identifiers): result is UTF-8. */
int cat_decode_text(const uint8_t *v, size_t len, char *out, size_t cap);     /* TS 102 223 text string (DCS) */
int cat_decode_alpha(const uint8_t *v, size_t len, char *out, size_t cap);    /* TS 102 221 annex A alpha */

/* Responses, as hex for request 70; return length or -1 when cap is too small. */
int cat_terminal_response(const cat_cmd *cmd, uint8_t result, char *hex, size_t cap);
/* "Terminal currently unable to process command" (0x20) with its mandatory additional information:
 * 0x00 no specific cause, 0x01 screen is busy, 0x02 terminal busy on a call. The SIM may repeat the command. */
int cat_terminal_response_unable(const cat_cmd *cmd, uint8_t cause, char *hex, size_t cap);
int cat_terminal_response_text(const cat_cmd *cmd, const char *utf8, char *hex, size_t cap); /* GET INKEY/INPUT */
int cat_terminal_response_item(const cat_cmd *cmd, uint8_t item_id, char *hex, size_t cap);   /* SELECT ITEM */
/* PROVIDE LOCAL INFORMATION: qualifier 3 date/time/zone (t = unix time, tz_quarters = offset in 15 min),
 * qualifier 4 language ("en"). Other qualifiers: the modem answers them itself; reply BEYOND_CAPABILITIES. */
int cat_terminal_response_local_info(const cat_cmd *cmd, int64_t t, int tz_quarters, const char *lang,
				     char *hex, size_t cap);

/* Envelopes for request 69 */
int cat_envelope_menu_selection(uint8_t item_id, int help, char *hex, size_t cap);
enum cat_event { CAT_EV_USER_ACTIVITY = 0x04, CAT_EV_IDLE_SCREEN = 0x05, CAT_EV_LANGUAGE = 0x07 };
int cat_envelope_event(uint8_t event, const char *lang, char *hex, size_t cap);
int cat_event_requested(const cat_cmd *event_list, uint8_t event); /* from the stored SET UP EVENT LIST */

#endif
