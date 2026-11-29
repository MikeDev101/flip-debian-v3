/* Private, bounded IPC protocol between flip-ui and the on-demand BlueZ
 * pairing agent (flip-bt-pair).
 *
 * Transport: AF_UNIX SOCK_SEQPACKET (unnamed socketpair in production, or a
 * 0600 socket inside a 0700 directory verified via SO_PEERCRED in host tests).
 * Every datagram is exactly 256 bytes; oversized or truncated datagrams
 * (MSG_TRUNC) and mistyped fields are discarded before touching state.
 */
#ifndef FLIP_BT_PAIR_PROTO_H
#define FLIP_BT_PAIR_PROTO_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

#define BT_PAIR_MAGIC   0x42545031u /* "BTP1" */
#define BT_PAIR_VERSION 1u
#define BT_PAIR_MSG_LEN 256u
#define BT_PIN_MAX_LEN  16u
#define BT_PASSKEY_LEN  6u
#define BT_NAME_MAX_LEN 96u

enum bt_msg_type {
	BT_MSG_START         = 1, /* GUI -> Agent: bind op_id and peer address */
	BT_MSG_PROMPT        = 2, /* Agent -> GUI: show prompt for selected peer */
	BT_MSG_PROMPT_CANCEL = 3, /* Agent -> GUI: dismiss prompt (Cancel/Release/timeout) */
	BT_MSG_ACTION        = 4, /* GUI -> Agent: explicit local user action / cancel */
	BT_MSG_ACK           = 5, /* Agent -> GUI: acknowledge local action with op_id */
	BT_MSG_RESULT        = 6, /* Agent -> GUI: final typed properties for op_id */
};

enum bt_prompt_kind {
	BT_PROMPT_NONE              = 0,
	BT_PROMPT_CONFIRM_PASSKEY   = 1, /* RequestConfirmation(device, passkey) */
	BT_PROMPT_AUTHORIZE_PAIRING = 2, /* RequestAuthorization / AuthorizeService */
	BT_PROMPT_ENTER_PASSKEY     = 3, /* RequestPasskey(device) -> 6 digits */
	BT_PROMPT_ENTER_PIN         = 4, /* RequestPinCode(device) -> 1..16 ASCII */
	BT_PROMPT_DISPLAY_PASSKEY   = 5, /* DisplayPasskey(device, passkey, entered) */
	BT_PROMPT_DISPLAY_PIN       = 6, /* DisplayPinCode(device, pincode) */
};

enum bt_action_kind {
	BT_ACTION_NONE           = 0,
	BT_ACTION_ACCEPT         = 1,
	BT_ACTION_SUBMIT_PASSKEY = 2,
	BT_ACTION_SUBMIT_PIN     = 3,
	BT_ACTION_REJECT         = 4,
	BT_ACTION_CANCEL_OP      = 5,
};

enum bt_ack_status {
	BT_ACK_NONE    = 0,
	BT_ACK_APPLIED = 1,
	BT_ACK_STALE   = 2,
	BT_ACK_INVALID = 3,
};

enum bt_pair_outcome {
	BT_OUTCOME_NONE             = 0,
	BT_OUTCOME_PAIRED           = 1,
	BT_OUTCOME_CONNECTED        = 2,
	BT_OUTCOME_PAIRED_UNTRUSTED = 3,
	BT_OUTCOME_NOT_SAVED        = 4,
	BT_OUTCOME_CANCELLED        = 5,
	BT_OUTCOME_REJECTED         = 6,
	BT_OUTCOME_TIMED_OUT        = 7,
	BT_OUTCOME_FAILED           = 8,
	BT_OUTCOME_BUSY             = 9,
	BT_OUTCOME_UNAVAILABLE      = 10,
	BT_OUTCOME_UNREACHABLE      = 11, /* the peer never answered: not found again, or page timeout */
};

enum bt_cancel_reason {
	BT_CANCEL_NONE           = 0,
	BT_CANCEL_BACK           = 1,
	BT_CANCEL_END            = 2,
	BT_CANCEL_INCOMING_CALL  = 3,
	BT_CANCEL_LID_CLOSED     = 4,
	BT_CANCEL_REMOTE         = 5,
	BT_CANCEL_DAEMON_RESTART = 6,
	BT_CANCEL_TIMEOUT        = 7,
};

struct bt_pair_msg {
	uint32_t magic;
	uint16_t version;
	uint8_t  type;
	uint8_t  prompt_kind;
	uint64_t op_id;
	uint32_t req_id;
	uint32_t action_seq;
	uint16_t entered;
	uint8_t  action;
	uint8_t  ack_status;
	uint8_t  outcome;
	uint8_t  cancel_reason;
	uint8_t  available;
	uint8_t  paired;
	uint8_t  bonded;
	uint8_t  connected;
	uint8_t  trusted;
	uint8_t  reserved;
	char     address[18];     /* "AA:BB:CC:DD:EE:FF" */
	char     secret[18];      /* code/PIN/passkey (1..16 bytes), scrubbed */
	char     peer_name[97];   /* sanitized single-line UTF-8 display name */
	char     bluez_error[64]; /* D-Bus error name or "" */
	uint8_t  pad[23];
};

_Static_assert(sizeof(struct bt_pair_msg) == BT_PAIR_MSG_LEN,
	       "bt_pair_msg wire size must be 256 bytes");

static inline void bt_scrub(void *buf, size_t len)
{
	volatile unsigned char *p = (volatile unsigned char *)buf;
	while (len--)
		*p++ = 0;
}

static inline bool bt_valid_address(const char *addr)
{
	if (!addr)
		return false;
	for (unsigned i = 0; i < 17; i++) {
		char c = addr[i];
		if (i % 3 == 2) {
			if (c != ':')
				return false;
		} else if (!((c >= '0' && c <= '9') || (c >= 'A' && c <= 'F'))) {
			return false;
		}
	}
	return addr[17] == '\0';
}

static inline bool bt_valid_digits(const char *s, size_t exact_len)
{
	if (!s)
		return false;
	for (size_t i = 0; i < exact_len; i++) {
		if (s[i] < '0' || s[i] > '9')
			return false;
	}
	return s[exact_len] == '\0';
}

static inline bool bt_valid_pin(const char *s)
{
	if (!s || !s[0])
		return false;
	size_t i = 0;
	for (; s[i] && i <= BT_PIN_MAX_LEN; i++) {
		unsigned char c = (unsigned char)s[i];
		if (c < 0x20 || c > 0x7e)
			return false;
	}
	return i >= 1 && i <= BT_PIN_MAX_LEN && s[i] == '\0';
}

/* Reject NUL overrun, ASCII/C1 control characters, invalid UTF-8 sequences,
 * line/paragraph separators (U+2028/U+2029), and bidi overrides (U+202A..202E,
 * U+2066..2069) so a peer alias cannot spoof UI layout or direction. */
static inline bool bt_valid_utf8_text(const char *s, size_t cap)
{
	if (!s || !cap)
		return false;
	const unsigned char *u = (const unsigned char *)s;
	size_t len = 0;
	while (len < cap && u[len])
		len++;
	if (len >= cap)
		return false;
	for (size_t i = 0; i < len;) {
		unsigned char b0 = u[i];
		if (b0 < 0x80) {
			if (b0 < 0x20 || b0 == 0x7f)
				return false;
			i++;
		} else if ((b0 & 0xe0) == 0xc0) {
			if (i + 1 >= len || (u[i + 1] & 0xc0) != 0x80)
				return false;
			uint32_t cp = ((uint32_t)(b0 & 0x1f) << 6) | (u[i + 1] & 0x3f);
			if (cp < 0x80 || (cp >= 0x80 && cp <= 0x9f))
				return false;
			i += 2;
		} else if ((b0 & 0xf0) == 0xe0) {
			if (i + 2 >= len || (u[i + 1] & 0xc0) != 0x80 || (u[i + 2] & 0xc0) != 0x80)
				return false;
			uint32_t cp = ((uint32_t)(b0 & 0x0f) << 12) |
				      ((uint32_t)(u[i + 1] & 0x3f) << 6) |
				      (u[i + 2] & 0x3f);
			if (cp < 0x800 || (cp >= 0xd800 && cp <= 0xdfff))
				return false;
			if ((cp >= 0x2028 && cp <= 0x202e) || (cp >= 0x2066 && cp <= 0x2069))
				return false;
			i += 3;
		} else if ((b0 & 0xf8) == 0xf0) {
			if (i + 3 >= len || (u[i + 1] & 0xc0) != 0x80 ||
			    (u[i + 2] & 0xc0) != 0x80 || (u[i + 3] & 0xc0) != 0x80)
				return false;
			uint32_t cp = ((uint32_t)(b0 & 0x07) << 18) |
				      ((uint32_t)(u[i + 1] & 0x3f) << 12) |
				      ((uint32_t)(u[i + 2] & 0x3f) << 6) |
				      (u[i + 3] & 0x3f);
			if (cp < 0x10000 || cp > 0x10ffff)
				return false;
			i += 4;
		} else {
			return false;
		}
	}
	return true;
}

/* Sanitize an untrusted BlueZ Alias/Name into out[cap], matching flip-bt-peers
 * display_name() rules (single line, no bidi overrides, fallback to address). */
static inline void bt_sanitize_name(const char *raw, const char *address, char *out, size_t cap)
{
	if (!cap)
		return;
	out[0] = '\0';
	if (!raw)
		raw = "";
	const unsigned char *u = (const unsigned char *)raw;
	size_t in_len = strlen(raw), pos = 0;
	for (size_t i = 0; i < in_len;) {
		unsigned char b0 = u[i];
		if (b0 < 0x80) {
			char ch = (b0 < 0x20 || b0 == 0x7f) ? ' ' : (char)b0;
			if (pos + 1 >= cap)
				break;
			out[pos++] = ch;
			i++;
		} else if ((b0 & 0xe0) == 0xc0 && i + 1 < in_len && (u[i + 1] & 0xc0) == 0x80) {
			uint32_t cp = ((uint32_t)(b0 & 0x1f) << 6) | (u[i + 1] & 0x3f);
			if (cp < 0x80) {
				i++;
				continue;
			}
			if (cp <= 0x9f) {
				if (pos + 1 >= cap)
					break;
				out[pos++] = ' ';
			} else {
				if (pos + 2 >= cap)
					break;
				out[pos++] = (char)b0;
				out[pos++] = (char)u[i + 1];
			}
			i += 2;
		} else if ((b0 & 0xf0) == 0xe0 && i + 2 < in_len &&
			   (u[i + 1] & 0xc0) == 0x80 && (u[i + 2] & 0xc0) == 0x80) {
			uint32_t cp = ((uint32_t)(b0 & 0x0f) << 12) |
				      ((uint32_t)(u[i + 1] & 0x3f) << 6) |
				      (u[i + 2] & 0x3f);
			if (cp < 0x800 || (cp >= 0xd800 && cp <= 0xdfff)) {
				i++;
				continue;
			}
			if (cp == 0x2028 || cp == 0x2029) {
				if (pos + 1 >= cap)
					break;
				out[pos++] = ' ';
			} else if ((cp >= 0x202a && cp <= 0x202e) || (cp >= 0x2066 && cp <= 0x2069)) {
				/* Strip bidi overrides completely. */
			} else {
				if (pos + 3 >= cap)
					break;
				out[pos++] = (char)b0;
				out[pos++] = (char)u[i + 1];
				out[pos++] = (char)u[i + 2];
			}
			i += 3;
		} else if ((b0 & 0xf8) == 0xf0 && i + 3 < in_len &&
			   (u[i + 1] & 0xc0) == 0x80 && (u[i + 2] & 0xc0) == 0x80 &&
			   (u[i + 3] & 0xc0) == 0x80) {
			uint32_t cp = ((uint32_t)(b0 & 0x07) << 18) |
				      ((uint32_t)(u[i + 1] & 0x3f) << 12) |
				      ((uint32_t)(u[i + 2] & 0x3f) << 6) |
				      (u[i + 3] & 0x3f);
			if (cp < 0x10000 || cp > 0x10ffff) {
				i++;
				continue;
			}
			if (pos + 4 >= cap)
				break;
			out[pos++] = (char)b0;
			out[pos++] = (char)u[i + 1];
			out[pos++] = (char)u[i + 2];
			out[pos++] = (char)u[i + 3];
			i += 4;
		} else {
			i++;
		}
	}
	while (pos > 0 && out[pos - 1] == ' ')
		pos--;
	size_t lead = 0;
	while (lead < pos && out[lead] == ' ')
		lead++;
	if (lead > 0 && lead < pos) {
		memmove(out, out + lead, pos - lead);
		pos -= lead;
	} else if (lead == pos) {
		pos = 0;
	}
	out[pos] = '\0';
	if (!out[0] && address) {
		size_t alen = strlen(address);
		if (alen >= cap)
			alen = cap - 1;
		memcpy(out, address, alen);
		out[alen] = '\0';
	}
}

static inline void bt_msg_init(struct bt_pair_msg *m, uint8_t type, uint64_t op_id, const char *address)
{
	memset(m, 0, sizeof(*m));
	m->magic = BT_PAIR_MAGIC;
	m->version = BT_PAIR_VERSION;
	m->type = type;
	m->op_id = op_id;
	if (address && bt_valid_address(address))
		memcpy(m->address, address, 18);
}

static inline bool bt_msg_validate(const struct bt_pair_msg *m, size_t nbytes)
{
	if (!m || nbytes != sizeof(*m))
		return false;
	if (m->magic != BT_PAIR_MAGIC || m->version != BT_PAIR_VERSION)
		return false;
	if (m->op_id == 0 || m->reserved != 0 || !bt_valid_address(m->address))
		return false;
	for (size_t i = 0; i < sizeof(m->pad); i++) {
		if (m->pad[i] != 0)
			return false;
	}
	if (m->available > 1 || m->paired > 1 || m->bonded > 1 ||
	    m->connected > 1 || m->trusted > 1)
		return false;
	if (!bt_valid_utf8_text(m->peer_name, sizeof(m->peer_name)) ||
	    !bt_valid_utf8_text(m->bluez_error, sizeof(m->bluez_error)))
		return false;

	switch (m->type) {
	case BT_MSG_START:
		return m->req_id == 0 && m->action_seq == 0 && m->secret[0] == '\0';
	case BT_MSG_PROMPT:
		if (m->req_id == 0 || !m->peer_name[0])
			return false;
		switch (m->prompt_kind) {
		case BT_PROMPT_CONFIRM_PASSKEY:
		case BT_PROMPT_DISPLAY_PASSKEY:
			return bt_valid_digits(m->secret, BT_PASSKEY_LEN);
		case BT_PROMPT_DISPLAY_PIN:
			return bt_valid_pin(m->secret);
		case BT_PROMPT_AUTHORIZE_PAIRING:
		case BT_PROMPT_ENTER_PASSKEY:
		case BT_PROMPT_ENTER_PIN:
			return m->secret[0] == '\0';
		default:
			return false;
		}
	case BT_MSG_PROMPT_CANCEL:
		return m->req_id != 0 && m->cancel_reason <= BT_CANCEL_TIMEOUT &&
		       m->secret[0] == '\0';
	case BT_MSG_ACTION:
		if (m->action_seq == 0)
			return false;
		switch (m->action) {
		case BT_ACTION_ACCEPT:
			return m->req_id != 0 && m->secret[0] == '\0';
		case BT_ACTION_REJECT:
			return m->req_id != 0 && m->secret[0] == '\0';
		case BT_ACTION_SUBMIT_PASSKEY:
			return m->req_id != 0 && bt_valid_digits(m->secret, BT_PASSKEY_LEN);
		case BT_ACTION_SUBMIT_PIN:
			return m->req_id != 0 && bt_valid_pin(m->secret);
		case BT_ACTION_CANCEL_OP:
			return m->cancel_reason >= BT_CANCEL_BACK &&
			       m->cancel_reason <= BT_CANCEL_TIMEOUT &&
			       m->secret[0] == '\0';
		default:
			return false;
		}
	case BT_MSG_ACK:
		return m->action_seq != 0 &&
		       m->ack_status >= BT_ACK_APPLIED && m->ack_status <= BT_ACK_INVALID &&
		       m->secret[0] == '\0';
	case BT_MSG_RESULT:
		return m->outcome >= BT_OUTCOME_PAIRED &&
		       m->outcome <= BT_OUTCOME_UNREACHABLE &&
		       m->cancel_reason <= BT_CANCEL_TIMEOUT &&
		       m->secret[0] == '\0';
	default:
		return false;
	}
}

static inline const char *bt_outcome_name(enum bt_pair_outcome out)
{
	switch (out) {
	case BT_OUTCOME_PAIRED:           return "paired";
	case BT_OUTCOME_CONNECTED:        return "connected";
	case BT_OUTCOME_PAIRED_UNTRUSTED: return "paired-untrusted";
	case BT_OUTCOME_NOT_SAVED:        return "not-saved";
	case BT_OUTCOME_CANCELLED:        return "cancelled";
	case BT_OUTCOME_REJECTED:         return "rejected";
	case BT_OUTCOME_TIMED_OUT:        return "timed-out";
	case BT_OUTCOME_FAILED:           return "failed";
	case BT_OUTCOME_BUSY:             return "busy";
	case BT_OUTCOME_UNAVAILABLE:      return "unavailable";
	case BT_OUTCOME_UNREACHABLE:      return "unreachable";
	default:                          return "unavailable";
	}
}

static inline const char *bt_cancel_reason_name(enum bt_cancel_reason r)
{
	switch (r) {
	case BT_CANCEL_NONE:           return "";
	case BT_CANCEL_BACK:           return "back";
	case BT_CANCEL_END:            return "end";
	case BT_CANCEL_INCOMING_CALL:  return "incoming-call";
	case BT_CANCEL_LID_CLOSED:     return "lid-closed";
	case BT_CANCEL_REMOTE:         return "remote";
	case BT_CANCEL_DAEMON_RESTART: return "daemon-restart";
	case BT_CANCEL_TIMEOUT:        return "timeout";
	default:                       return "";
	}
}

#endif
