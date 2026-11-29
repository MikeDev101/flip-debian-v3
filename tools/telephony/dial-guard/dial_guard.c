/* See dial_guard.h. */
#include "dial_guard.h"

#include <errno.h>
#include <fcntl.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

/* ------------------------------------------------------------------ policy file */

static char *dial_guard_line(char **at, const char *end)
{
	char *start = *at, *feed = start < end ? memchr(start, '\n', (size_t)(end - start)) : NULL;
	if (!feed) return NULL;
	*feed = 0; *at = feed + 1;
	return start;
}

/* '+'? then digits only; the digit count within [least, DIAL_GUARD_DIGITS_MAX]. */
static int dial_guard_number_shape(const char *text, size_t least)
{
	const char *digits = text[0] == '+' ? text + 1 : text;
	size_t n = strlen(digits);
	return n >= least && n <= DIAL_GUARD_DIGITS_MAX && strspn(digits, "0123456789") == n;
}

static int dial_guard_parse(struct dial_guard *g, char *text, size_t size)
{
	char *at = text, *end = text + size, *line;
	if (memchr(text, 0, size)) return -1;
	if (!(line = dial_guard_line(&at, end)) || strcmp(line, "flip-dial-guard 1")) return -1;
	while ((line = dial_guard_line(&at, end)) && strcmp(line, "end")) {
		int kind = !strncmp(line, "call ", 5) ? DIAL_GUARD_CALL : !strncmp(line, "sms ", 4) ? DIAL_GUARD_SMS : -1;
		if (kind < 0) return -1;
		const char *number = line + (kind == DIAL_GUARD_CALL ? 5 : 4);
		if (!dial_guard_number_shape(number, DIAL_GUARD_DIGITS_MIN)) return -1;
		for (int i = 0; i < g->count[kind]; i++) if (!strcmp(g->number[kind][i], number)) return -1;
		if (g->count[kind] == DIAL_GUARD_ENTRIES_MAX) return -1;
		memcpy(g->number[kind][g->count[kind]++], number, strlen(number) + 1);
	}
	return line && at == end ? 0 : -1;            /* "end" seen, and it was the last line */
}

enum dial_guard_state dial_guard_load(const char *path, struct dial_guard *g, uid_t owner)
{
	memset(g, 0, sizeof *g);
	g->state = DIAL_GUARD_INVALID;                /* until the whole file is accepted */
	int fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK | O_NOCTTY);
	if (fd < 0) {
		if (errno == ENOENT) g->state = DIAL_GUARD_ABSENT;
		return g->state;
	}
	char text[DIAL_GUARD_FILE_MAX + 1];
	struct stat st;
	size_t used = 0;
	int valid = !fstat(fd, &st) && S_ISREG(st.st_mode) && st.st_uid == owner && !(st.st_mode & 022) &&
		st.st_size > 0 && st.st_size <= DIAL_GUARD_FILE_MAX;
	while (valid && used < sizeof text) {
		ssize_t n = read(fd, text + used, sizeof text - used);
		if (n < 0 && errno == EINTR) continue;
		if (n < 0) valid = 0;
		if (n <= 0) break;
		used += (size_t)n;
	}
	close(fd);
	if (valid && used == (size_t)st.st_size && !dial_guard_parse(g, text, used)) {
		g->state = DIAL_GUARD_ARMED;
		return g->state;
	}
	memset(g, 0, sizeof *g);
	g->state = DIAL_GUARD_INVALID;
	return g->state;
}

/* ------------------------------------------------------------------ decisions */

/* A whole number in canonical form ('+'? digits). Emergency first: an emergency number never passes, listed or
 * not. The list check is exact string equality: no prefix, no national/international equivalence. */
static enum dial_guard_reason dial_guard_number(const struct dial_guard *g, int kind, const char *number,
						dial_guard_emergency_fn emergency, void *context)
{
	static const char *const universal[] = {"112", "911", "000", "08", "110", "118", "119", "999"};
	if (g->state != DIAL_GUARD_ARMED) return DIAL_GUARD_INVALID_POLICY;
	if (g->no_emergency_list) return DIAL_GUARD_NO_EMERGENCY_LIST;
	if (!dial_guard_number_shape(number, 1)) return DIAL_GUARD_MALFORMED;
	const char *digits = number[0] == '+' ? number + 1 : number;
	for (size_t i = 0; i < sizeof universal / sizeof *universal; i++)
		if (!strcmp(digits, universal[i])) return DIAL_GUARD_EMERGENCY;
	int listed = 0;
	for (int i = 0; i < g->count[kind]; i++) if (!strcmp(g->number[kind][i], number)) listed = 1;
	if (!listed) return DIAL_GUARD_NOT_LISTED;
	/* Only a listed number gets here, so the caller's lookup runs only for a call that would otherwise pass. */
	if (emergency && (emergency(number, context) || (digits != number && emergency(digits, context))))
		return DIAL_GUARD_EMERGENCY;
	return DIAL_GUARD_PASS;
}

static int dial_guard_hex(char c)
{
	return c >= '0' && c <= '9' ? c - '0' : c >= 'A' && c <= 'F' ? c - 'A' + 10 : c >= 'a' && c <= 'f' ? c - 'a' + 10 : -1;
}

/* SMS-SUBMIT TPDU (hex) -> destination, the way flip-sms builds it (3GPP 23.040 9.2.2.2): first octet with
 * TP-MTI 01, TP-MR, TP-DA = digit count, type of address 0x91 (international) or 0x81 (unknown), semi-octets.
 * Anything else (another message type, an alphanumeric or other address type, a bad digit) is malformed. */
static enum dial_guard_reason dial_guard_sms(const struct dial_guard *g, const char *smsc, const char *tpdu,
					     dial_guard_emergency_fn emergency, void *context)
{
	if (g->state != DIAL_GUARD_ARMED) return DIAL_GUARD_INVALID_POLICY;
	if (smsc || !tpdu) return DIAL_GUARD_MALFORMED;           /* a service centre other than the SIM's own */
	size_t length = strlen(tpdu);
	if (length % 2 || length < 8) return DIAL_GUARD_MALFORMED;
	int octet[4];
	for (int i = 0; i < 4; i++) {
		int high = dial_guard_hex(tpdu[2 * i]), low = dial_guard_hex(tpdu[2 * i + 1]);
		if (high < 0 || low < 0) return DIAL_GUARD_MALFORMED;
		octet[i] = high * 16 + low;
	}
	int digits = octet[2], type = octet[3];
	if ((octet[0] & 3) != 1 || digits < 1 || digits > DIAL_GUARD_DIGITS_MAX || (type != 0x91 && type != 0x81))
		return DIAL_GUARD_MALFORMED;
	size_t needed = 8 + 2 * (size_t)((digits + 1) / 2);
	if (length < needed) return DIAL_GUARD_MALFORMED;
	char number[DIAL_GUARD_DIGITS_MAX + 2]; size_t n = 0;
	if (type == 0x91) number[n++] = '+';
	for (int i = 0; i < (digits + 1) / 2; i++) {
		int high = dial_guard_hex(tpdu[8 + 2 * i]), low = dial_guard_hex(tpdu[8 + 2 * i + 1]);
		if (high < 0 || low < 0 || low > 9) return DIAL_GUARD_MALFORMED;
		number[n++] = (char)('0' + low);
		if (2 * i + 1 < digits) {
			if (high > 9) return DIAL_GUARD_MALFORMED;
			number[n++] = (char)('0' + high);
		} else if (high != 0xF) return DIAL_GUARD_MALFORMED;  /* the filler of an odd count */
	}
	number[n] = 0;
	return dial_guard_number(g, DIAL_GUARD_SMS, number, emergency, context);
}

/* Extended commands that cannot originate a call, a text or a service code, as the system sends them
 * (flip-modem, flip-carrier, flip-ims, flip-radio-restore, flip-rild status/policy). Exact names. */
static const char *const dial_guard_safe_names[] = {
	"CEREG", "CEVDP", "CFUN", "CGATT", "CGDCONT", "CGREG", "CGSN", "CHLD", "CIMI", "CIREG", "CIREP", "CLCC", "CLIP",
	"CMEE", "CMER", "CMGF", "CNMI", "COPS", "CPIN", "CRC", "CREG", "CRSM", "CSMS", "CSQ",
	"EAPNLOCK", "EAPNSET", "EBOOT", "ECCAUSE", "ECFGSET", "ECNCFG", "ECSQ", "EDALLOW", "EDSBP", "EFUN", "EGTYPE",
	"EIAAPN", "EIAMDPREFER", "EIAREG", "EIMS", "EIMSCFG", "EIMSESS", "EIMSPDN", "EIMSVOLTE", "EPDN", "ERAT",
	"ERFIDX", "ESBP", "ESIMS", "ICCID",
};

/* Parameters: outside quotes only digits, ',' and '-'; inside quotes printable ASCII except '"' and '\'; quotes
 * balanced. A command chained behind a permitted one needs ';' and a letter, '+' or '&' outside quotes: none is
 * accepted (rejecting ';' as well is belt and braces; the mutation pass shows the letters are what matter). */
static int dial_guard_parameters(const char *p)
{
	int quoted = 0;
	for (; *p; p++) {
		unsigned char c = (unsigned char)*p;
		if (c == '"') quoted = !quoted;
		else if (quoted ? (c < 0x20 || c > 0x7e || c == '\\') : !((c >= '0' && c <= '9') || c == ',' || c == '-'))
			return 0;
	}
	return !quoted;
}

static enum dial_guard_reason dial_guard_line_at(const struct dial_guard *g, const char *command,
						 dial_guard_emergency_fn emergency, void *context)
{
	if (!command) return DIAL_GUARD_RAW_COMMAND;
	if (!strncmp(command, "ATD", 3)) {
		/* Exactly '+'? digits ';' : no modifiers (I, G, T, P, W, '>' memory, L last number), no pauses or
		 * post-dial digits (',' 'p' 'w'), no '*' '#' service strings, no separators to normalise. */
		char number[DIAL_GUARD_DIGITS_MAX + 2];
		const char *body = command + 3;
		size_t n = strlen(body);
		if (n < 2 || body[n - 1] != ';' || n - 1 > DIAL_GUARD_DIGITS_MAX + 1) return DIAL_GUARD_MALFORMED;
		memcpy(number, body, n - 1); number[n - 1] = 0;
		return dial_guard_number(g, DIAL_GUARD_CALL, number, emergency, context);
	}
	if (!strcmp(command, "AT") || !strcmp(command, "ATA") || !strcmp(command, "ATH") || !strcmp(command, "ATE0Q0V1"))
		return DIAL_GUARD_PASS;
	if (strncmp(command, "AT+", 3)) return DIAL_GUARD_RAW_COMMAND;
	const char *name = command + 3;
	size_t length = strspn(name, "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789");
	const char *rest = name + length;
	if (length == 4 && !strncmp(name, "CMGS", 4)) {
		/* flip-modemd inline PDU: AT+CMGS=<n>,"<SMSC octets><TPDU>"; only an empty SMSC (00) is accepted. */
		if (strncmp(rest, "=", 1)) return DIAL_GUARD_MALFORMED;
		const char *p = rest + 1;
		size_t digits = strspn(p, "0123456789");
		if (!digits || digits > 3 || strncmp(p + digits, ",\"00", 4)) return DIAL_GUARD_MALFORMED;
		char tpdu[DIAL_GUARD_FILE_MAX];
		const char *start = p + digits + 4, *quote = strchr(start, '"');
		if (!quote || quote[1] || (size_t)(quote - start) >= sizeof tpdu) return DIAL_GUARD_MALFORMED;
		memcpy(tpdu, start, (size_t)(quote - start)); tpdu[quote - start] = 0;
		return dial_guard_sms(g, NULL, tpdu, emergency, context);
	}
	int safe = 0;
	for (size_t i = 0; i < sizeof dial_guard_safe_names / sizeof *dial_guard_safe_names; i++)
		if (strlen(dial_guard_safe_names[i]) == length && !strncmp(dial_guard_safe_names[i], name, length)) safe = 1;
	if (!safe) return DIAL_GUARD_RAW_COMMAND;
	if (!*rest || !strcmp(rest, "?") || !strcmp(rest, "=?")) return DIAL_GUARD_PASS;
	return rest[0] == '=' && dial_guard_parameters(rest + 1) ? DIAL_GUARD_PASS : DIAL_GUARD_RAW_COMMAND;
}

/* Request codes flip-rild uses that cannot originate a call, a text or a service code: SIM status/PIN (1 2 3 6
 * 42 43, facility "SC" only, built by rild-simpin.h), call control on existing calls (12 13 14 15 16 52 72, IMS
 * hold and resume 2084 2085, and 2019 hang up all before airplane mode),
 * data/registration/policy (21 22 23 27 41 57 111 123 128 138 139 53014 53015 57556 102 2082 129; 22 is the operator
 * query that acknowledges "network state changed", docs/telephony/T-network-state-acknowledgement.md), SMS acknowledgement
 * 37, cancel USSD 30, DTMF in a connected call 49 50, SIM-toolkit terminal response and service running 70 103,
 * cell broadcast 90 91, leaving callback modes 99 11013, incoming-call approval 2016. */
static const int dial_guard_safe_codes[] = {
	1, 2, 3, 6, 12, 13, 14, 15, 16, 21, 22, 23, 27, 30, 37, 41, 42, 43, 49, 50, 52, 57, 70, 72, 90, 91, 99, 102,
	103, 111, 123, 128, 129, 138, 139, 2016, 2019, 2082, 2084, 2085, 11013, 53014, 53015, 57556,
};

/* With an unusable policy every refusal is reported as that, whatever else is wrong with the request. */
static enum dial_guard_reason dial_guard_invalid(const struct dial_guard *g, enum dial_guard_reason reason)
{
	return reason != DIAL_GUARD_PASS && g->state != DIAL_GUARD_ARMED ? DIAL_GUARD_INVALID_POLICY : reason;
}

enum dial_guard_reason dial_guard_at(const struct dial_guard *g, const char *command,
				     dial_guard_emergency_fn emergency, void *context)
{
	return dial_guard_invalid(g, dial_guard_line_at(g, command, emergency, context));
}

struct dial_guard_ril_dial { const char *address; int clir; void *uus; };

static enum dial_guard_reason dial_guard_code(const struct dial_guard *g, int code, const void *data, size_t size,
					      dial_guard_emergency_fn emergency, void *context)
{
	for (size_t i = 0; i < sizeof dial_guard_safe_codes / sizeof *dial_guard_safe_codes; i++)
		if (code == dial_guard_safe_codes[i]) return DIAL_GUARD_PASS;
	switch (code) {
	case 10: {                                    /* DIAL: RIL_Dial, not used by flip-rild today */
		const struct dial_guard_ril_dial *dial = data;
		if (!dial || size < sizeof *dial || !dial->address || dial->uus) return DIAL_GUARD_MALFORMED;
		return dial_guard_number(g, DIAL_GUARD_CALL, dial->address, emergency, context);
	}
	case 151: return DIAL_GUARD_EMERGENCY;          /* EMERGENCY_DIAL */
	case 29: return DIAL_GUARD_SERVICE_CODE;        /* SEND_USSD */
	case 71: return data && size == sizeof(int) && !*(const int *)data ? DIAL_GUARD_PASS : DIAL_GUARD_TOOLKIT;
	case 60: {                                    /* OEM_HOOK_STRINGS: raw AT */
		char *const *arguments = data;
		if (!arguments || size < sizeof(char *) || size % sizeof(char *)) return DIAL_GUARD_RAW_COMMAND;
		return dial_guard_line_at(g, arguments[0], emergency, context);
	}
	case 25: {                                    /* SEND_SMS: {SMSC or NULL, TPDU hex} */
		char *const *arguments = data;
		if (!arguments || size != 2 * sizeof(char *)) return DIAL_GUARD_MALFORMED;
		return dial_guard_sms(g, arguments[0], arguments[1], emergency, context);
	}
	default: return DIAL_GUARD_UNKNOWN_REQUEST;
	}
}

enum dial_guard_reason dial_guard_request(const struct dial_guard *g, int code, const void *data, size_t size,
					  dial_guard_emergency_fn emergency, void *context)
{
	return dial_guard_invalid(g, dial_guard_code(g, code, data, size, emergency, context));
}

const char *dial_guard_reason_name(enum dial_guard_reason reason)
{
	switch (reason) {
	case DIAL_GUARD_PASS: return "pass";
	case DIAL_GUARD_INVALID_POLICY: return "invalid-policy";
	case DIAL_GUARD_EMERGENCY: return "emergency";
	case DIAL_GUARD_NOT_LISTED: return "not-listed";
	case DIAL_GUARD_MALFORMED: return "malformed";
	case DIAL_GUARD_SERVICE_CODE: return "service-code";
	case DIAL_GUARD_TOOLKIT: return "toolkit-call";
	case DIAL_GUARD_RAW_COMMAND: return "raw-command";
	case DIAL_GUARD_UNKNOWN_REQUEST: return "unknown-request";
	case DIAL_GUARD_NO_EMERGENCY_LIST: return "no-emergency-list";
	}
	return "unknown";
}
