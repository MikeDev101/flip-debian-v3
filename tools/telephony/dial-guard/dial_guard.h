/* Dial guard for unattended handset testing: while a policy file exists, nothing leaves the radio adapters
 * except calls and texts to numbers the tester listed. Design and threat trace: DESIGN.md, THREATS.md here.
 * Dependency-free C99 for flip-rild (single translation unit, like ecc.c) and flip-modemd; no allocation.
 *
 *   struct dial_guard g;
 *   if (dial_guard_load(FLIP_DIAL_GUARD_PATH, &g, 0) != DIAL_GUARD_ABSENT)
 *       reason = dial_guard_request(&g, code, data, size, emergency, context);   (flip-rild, every RIL request)
 *       reason = dial_guard_at(&g, command, emergency, context);                 (flip-modemd, every raw line)
 *   reason == DIAL_GUARD_PASS: hand the request on unchanged; anything else: refuse it.
 *
 * The file (root-owned, not group/other-writable, regular, at most DIAL_GUARD_FILE_MAX bytes, ASCII):
 *     flip-dial-guard 1
 *     call +15550100123          0..DIAL_GUARD_ENTRIES_MAX lines per kind, any order: "call " or "sms " and
 *     sms +15550100123           an optional '+' and 7..20 digits, exactly as the number will be dialled
 *     end
 * Every line ends with one line feed and nothing follows "end". A file with no entries is valid: it refuses
 * every call and text. A file that exists but is anything else (unreadable, a symbolic link, a directory or
 * FIFO, wrong owner or mode, too big, a NUL, a CR, a duplicate, an unknown word, a short number) is INVALID:
 * still armed, and every call, text and service code is refused. Only "no such file" means not armed.
 *
 * Armed, these pass: calls (raw "ATD<number>;" or DIAL) and texts (SEND_SMS, inline CMGS) whose number is
 * exactly listed for that kind and is not an emergency candidate; every request in the fixed set of codes that
 * cannot originate anything; raw AT commands of the fixed non-originating shapes. Everything else is refused:
 * emergency dial, service codes (USSD), SIM-toolkit call acceptance, any request code not classified here. */
#ifndef FLIP_DIAL_GUARD_H
#define FLIP_DIAL_GUARD_H
#include <stddef.h>
#include <sys/types.h>

/* FLIP_DIAL_GUARD_TEST_UNGUARDED compiles the guard out of both adapters (rild-dial-guard.h, flip-modemd.c): the
 * "before" build of the host tests (guard_fixture.py), so before and after are the same sources and cannot drift.
 * Refused in any build but the adapters' host test builds; no build script names it (test_dial_guard_rild.py). */
#if defined(FLIP_DIAL_GUARD_TEST_UNGUARDED) && !defined(FLIP_RILD_HOST_TEST) && !defined(FLIP_MODEMD_HOST_TEST)
#error "FLIP_DIAL_GUARD_TEST_UNGUARDED is only for the host test builds of tools/telephony/dial-guard"
#endif
#ifndef FLIP_DIAL_GUARD_PATH
#define FLIP_DIAL_GUARD_PATH "/etc/flip/dial-guard"
#endif
#define DIAL_GUARD_FILE_MAX 1024
#define DIAL_GUARD_ENTRIES_MAX 16          /* per kind */
#define DIAL_GUARD_DIGITS_MIN 7            /* no listed number can be a short code or an emergency number */
#define DIAL_GUARD_DIGITS_MAX 20
#define DIAL_GUARD_RIL_ERROR 0x46470001    /* completion error for a refused request; no RIL uses it */
#define DIAL_GUARD_REPLY "ERROR not allowed\n"

enum dial_guard_state { DIAL_GUARD_ABSENT, DIAL_GUARD_ARMED, DIAL_GUARD_INVALID };
enum dial_guard_kind { DIAL_GUARD_CALL, DIAL_GUARD_SMS };
enum dial_guard_reason {
	DIAL_GUARD_PASS,
	DIAL_GUARD_INVALID_POLICY,         /* armed, policy unusable: no call or text passes */
	DIAL_GUARD_EMERGENCY,              /* an emergency dial, or a number some emergency source lists */
	DIAL_GUARD_NOT_LISTED,             /* a well-formed number that is not on the list for its kind */
	DIAL_GUARD_MALFORMED,              /* a dial string or PDU this guard does not fully understand */
	DIAL_GUARD_SERVICE_CODE,           /* USSD */
	DIAL_GUARD_TOOLKIT,                /* the SIM asked to set up a call: only "decline" passes */
	DIAL_GUARD_RAW_COMMAND,            /* a raw AT command outside the fixed non-originating shapes */
	DIAL_GUARD_UNKNOWN_REQUEST,        /* a RIL request code this guard has not classified */
	DIAL_GUARD_NO_EMERGENCY_LIST,      /* armed on a transport with no current emergency list: no call or text */
};

struct dial_guard {
	enum dial_guard_state state;
	int count[2];                                                     /* by enum dial_guard_kind */
	char number[2][DIAL_GUARD_ENTRIES_MAX][DIAL_GUARD_DIGITS_MAX + 2]; /* '+' and digits, NUL-terminated */
	int no_emergency_list; /* set by a frontend that holds no current emergency list (flip-modemd): every call and
	                        * text is refused while armed, listed or not; non-originating commands still pass */
};

/* Is this number an emergency number in some list the caller knows (radio list, property, SIM)? 1 yes. */
typedef int (*dial_guard_emergency_fn)(const char *number, void *context);

/* Reads the policy now. owner is the uid the file must belong to (0 on the phone). Returns g->state. */
enum dial_guard_state dial_guard_load(const char *path, struct dial_guard *g, uid_t owner);
/* One RIL request as flip-rild hands it to the vendor library. g must not be ABSENT. */
enum dial_guard_reason dial_guard_request(const struct dial_guard *g, int code, const void *data, size_t size,
					  dial_guard_emergency_fn emergency, void *context);
/* One raw AT command line (without CR/LF). g must not be ABSENT. */
enum dial_guard_reason dial_guard_at(const struct dial_guard *g, const char *command,
				     dial_guard_emergency_fn emergency, void *context);
/* Short stable word for logs; never contains a number. */
const char *dial_guard_reason_name(enum dial_guard_reason reason);
#endif
