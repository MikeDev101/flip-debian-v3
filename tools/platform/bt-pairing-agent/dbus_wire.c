#define _GNU_SOURCE
#include "dbus_wire.h"
#include "bt_pair_proto.h"

#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>

enum {
	HDR_PATH         = 1,
	HDR_INTERFACE    = 2,
	HDR_MEMBER       = 3,
	HDR_ERROR_NAME   = 4,
	HDR_REPLY_SERIAL = 5,
	HDR_DESTINATION  = 6,
	HDR_SENDER       = 7,
	HDR_SIGNATURE    = 8,
	HDR_UNIX_FDS     = 9,
};

static long long mono_ms(void)
{
	struct timespec ts;
	clock_gettime(CLOCK_MONOTONIC, &ts);
	return ts.tv_sec * 1000LL + ts.tv_nsec / 1000000LL;
}

static int hex_val(char c)
{
	if (c >= '0' && c <= '9') return c - '0';
	if (c >= 'a' && c <= 'f') return 10 + (c - 'a');
	if (c >= 'A' && c <= 'F') return 10 + (c - 'A');
	return -1;
}

static bool parse_unix_bus_path(const char *addr, char *out, size_t cap)
{
	if (!addr || strncmp(addr, "unix:", 5) != 0)
		return false;
	const char *p = addr + 5;
	while (*p && *p != ';') {
		const char *comma = strchr(p, ',');
		const char *semi = strchr(p, ';');
		const char *end = p + strlen(p);
		if (comma && comma < end) end = comma;
		if (semi && semi < end) end = semi;
		if ((size_t)(end - p) > 5 && strncmp(p, "path=", 5) == 0) {
			const char *val = p + 5;
			size_t pos = 0;
			while (val < end) {
				char ch = *val++;
				if (ch == '%') {
					if (val + 2 > end) return false;
					int hi = hex_val(val[0]), lo = hex_val(val[1]);
					if (hi < 0 || lo < 0) return false;
					ch = (char)((hi << 4) | lo);
					val += 2;
				}
				if (ch == '\0' || pos + 1 >= cap)
					return false;
				out[pos++] = ch;
			}
			out[pos] = '\0';
			return pos > 0 && out[0] == '/';
		}
		if (!comma || (semi && semi < comma))
			break;
		p = comma + 1;
	}
	return false;
}

bool dbus_valid_object_path(const char *p)
{
	if (!p || p[0] != '/')
		return false;
	if (p[1] == '\0')
		return true;
	for (size_t i = 1; p[i]; i++) {
		char c = p[i];
		if (c == '/') {
			if (p[i - 1] == '/' || p[i + 1] == '\0')
				return false;
		} else if (!((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') ||
			     (c >= '0' && c <= '9') || c == '_')) {
			return false;
		}
	}
	return true;
}

static bool write_all_deadline(int fd, const void *buf, size_t len, long long deadline)
{
	const uint8_t *p = (const uint8_t *)buf;
	size_t sent = 0;
	while (sent < len) {
		long long rem = deadline - mono_ms();
		if (rem < 0)
			return false;
		ssize_t n = send(fd, p + sent, len - sent, MSG_NOSIGNAL);
		if (n > 0) {
			sent += (size_t)n;
			continue;
		}
		if (n < 0 && errno == EINTR)
			continue;
		if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) {
			struct pollfd pfd = { .fd = fd, .events = POLLOUT };
			int rc = poll(&pfd, 1, (int)(rem > 5000 ? 5000 : rem));
			if (rc < 0 && errno == EINTR)
				continue;
			if (rc <= 0 || (pfd.revents & (POLLERR | POLLHUP | POLLNVAL)))
				return false;
			continue;
		}
		return false;
	}
	return true;
}

static bool sasl_line(int fd, char *line, size_t cap, long long deadline);
static bool sasl_handshake(int fd, long long deadline, bool fds)
{
	char uid_dec[32], auth_cmd[128];
	int ulen = snprintf(uid_dec, sizeof(uid_dec), "%lu", (unsigned long)geteuid());
	if (ulen <= 0 || (size_t)ulen >= sizeof(uid_dec))
		return false;
	size_t pos = 0;
	auth_cmd[pos++] = '\0';
	const char prefix[] = "AUTH EXTERNAL ";
	memcpy(auth_cmd + pos, prefix, sizeof(prefix) - 1);
	pos += sizeof(prefix) - 1;
	for (int i = 0; i < ulen; i++) {
		static const char hex[] = "0123456789abcdef";
		unsigned char b = (unsigned char)uid_dec[i];
		auth_cmd[pos++] = hex[b >> 4];
		auth_cmd[pos++] = hex[b & 0x0f];
	}
	auth_cmd[pos++] = '\r';
	auth_cmd[pos++] = '\n';

	if (!write_all_deadline(fd, auth_cmd, pos, deadline))
		return false;

	char line[256];
	if (!sasl_line(fd, line, sizeof(line), deadline))
		return false;
	if (strncmp(line, "OK ", 3) != 0)
		return false;

	static const char fds_cmd[] = "NEGOTIATE_UNIX_FD\r\n";
	if (fds && (!write_all_deadline(fd, fds_cmd, sizeof(fds_cmd) - 1, deadline) ||
		    !sasl_line(fd, line, sizeof(line), deadline) || strcmp(line, "AGREE_UNIX_FD\r\n") != 0))
		return false;

	static const char begin_cmd[] = "BEGIN\r\n";
	return write_all_deadline(fd, begin_cmd, sizeof(begin_cmd) - 1, deadline);
}

/* One line of the server's, its CR LF included. */
static bool sasl_line(int fd, char *line, size_t cap, long long deadline)
{
	size_t lpos = 0;
	while (lpos + 1 < cap) {
		long long rem = deadline - mono_ms();
		if (rem < 0)
			return false;
		char ch;
		ssize_t n = recv(fd, &ch, 1, 0);
		if (n == 1) {
			line[lpos++] = ch;
			if (lpos >= 2 && line[lpos - 2] == '\r' && line[lpos - 1] == '\n') {
				line[lpos] = '\0';
				return true;
			}
			continue;
		}
		if (n == 0)
			return false;
		if (errno == EINTR)
			continue;
		if (errno == EAGAIN || errno == EWOULDBLOCK) {
			struct pollfd pfd = { .fd = fd, .events = POLLIN };
			int rc = poll(&pfd, 1, (int)(rem > 5000 ? 5000 : rem));
			if (rc < 0 && errno == EINTR)
				continue;
			if (rc <= 0)
				return false;
			continue;
		}
		return false;
	}
	return false;
}

/* ---- Writer ---- */

static void writer_put(struct dbus_writer *w, const void *src, size_t n)
{
	if (w->overflow || n > sizeof(w->buf) - w->len) {
		w->overflow = true;
		return;
	}
	memcpy(w->buf + w->len, src, n);
	w->len += n;
}

void dbus_write_align(struct dbus_writer *w, size_t align)
{
	static const uint8_t zeros[8] = {0};
	size_t rem = w->len % align;
	if (rem)
		writer_put(w, zeros, align - rem);
}

void dbus_write_u8(struct dbus_writer *w, uint8_t v)
{
	writer_put(w, &v, 1);
}

void dbus_write_u16(struct dbus_writer *w, uint16_t v)
{
	dbus_write_align(w, 2);
	writer_put(w, &v, 2);
}

void dbus_write_u32(struct dbus_writer *w, uint32_t v)
{
	dbus_write_align(w, 4);
	writer_put(w, &v, 4);
}

void dbus_write_bool(struct dbus_writer *w, bool v)
{
	dbus_write_u32(w, v ? 1u : 0u);
}

void dbus_write_str(struct dbus_writer *w, const char *s)
{
	if (!s) s = "";
	size_t n = strlen(s);
	if (n > DBUS_MAX_MSG_SIZE) {
		w->overflow = true;
		return;
	}
	dbus_write_u32(w, (uint32_t)n);
	writer_put(w, s, n);
	dbus_write_u8(w, 0);
}

void dbus_write_objpath(struct dbus_writer *w, const char *s)
{
	if (!dbus_valid_object_path(s)) {
		w->overflow = true;
		return;
	}
	dbus_write_str(w, s);
}

void dbus_write_sig(struct dbus_writer *w, const char *s)
{
	if (!s) s = "";
	size_t n = strlen(s);
	if (n > 255) {
		w->overflow = true;
		return;
	}
	dbus_write_u8(w, (uint8_t)n);
	writer_put(w, s, n);
	dbus_write_u8(w, 0);
}

void dbus_write_variant_bool(struct dbus_writer *w, bool v)
{
	dbus_write_sig(w, "b");
	dbus_write_bool(w, v);
}

void dbus_write_variant_u32(struct dbus_writer *w, uint32_t v)
{
	dbus_write_sig(w, "u");
	dbus_write_u32(w, v);
}

void dbus_write_variant_str(struct dbus_writer *w, const char *s)
{
	dbus_write_sig(w, "s");
	dbus_write_str(w, s);
}

size_t dbus_write_array_begin(struct dbus_writer *w, size_t elem_align, size_t *elem_start)
{
	dbus_write_align(w, 4);
	size_t len_pos = w->len;
	dbus_write_u32(w, 0);
	dbus_write_align(w, elem_align);
	*elem_start = w->len;
	return len_pos;
}

void dbus_write_array_end(struct dbus_writer *w, size_t len_pos, size_t elem_start)
{
	if (w->overflow || len_pos + 4 > w->len || elem_start > w->len)
		return;
	uint32_t n = (uint32_t)(w->len - elem_start);
	memcpy(w->buf + len_pos, &n, 4);
}

static void write_hdr_str_field(struct dbus_writer *w, uint8_t code, char type_ch, const char *val)
{
	if (!val || !val[0])
		return;
	char sig[2] = { type_ch, '\0' };
	dbus_write_align(w, 8);
	dbus_write_u8(w, code);
	dbus_write_sig(w, sig);
	if (type_ch == 'o')
		dbus_write_objpath(w, val);
	else if (type_ch == 'g')
		dbus_write_sig(w, val);
	else
		dbus_write_str(w, val);
}

static void write_hdr_u32_field(struct dbus_writer *w, uint8_t code, uint32_t val)
{
	dbus_write_align(w, 8);
	dbus_write_u8(w, code);
	dbus_write_sig(w, "u");
	dbus_write_u32(w, val);
}

static void msg_begin_common(struct dbus_writer *w, uint8_t type, uint8_t flags,
			     size_t *fields_len_pos)
{
	memset(w, 0, sizeof(*w));
	dbus_write_u8(w, 'l');
	dbus_write_u8(w, type);
	dbus_write_u8(w, flags);
	dbus_write_u8(w, 1);
	dbus_write_u32(w, 0); /* body_len patched in finish */
	dbus_write_u32(w, 0); /* serial patched in dbus_conn_send */
	*fields_len_pos = w->len;
	dbus_write_u32(w, 0); /* fields_array_len patched below */
}

void dbus_build_method_call_begin(struct dbus_writer *w, uint8_t flags,
				  const char *dest, const char *path,
				  const char *iface, const char *member,
				  const char *sig, size_t *fields_len_pos,
				  size_t *body_start_pos)
{
	msg_begin_common(w, dest ? DBUS_TYPE_METHOD_CALL : DBUS_TYPE_SIGNAL, flags, fields_len_pos);
	write_hdr_str_field(w, HDR_PATH, 'o', path);
	write_hdr_str_field(w, HDR_INTERFACE, 's', iface);
	write_hdr_str_field(w, HDR_MEMBER, 's', member);
	if (dest)
		write_hdr_str_field(w, HDR_DESTINATION, 's', dest);
	if (sig && sig[0])
		write_hdr_str_field(w, HDR_SIGNATURE, 'g', sig);
	uint32_t flen = (uint32_t)(w->len - 16);
	memcpy(w->buf + *fields_len_pos, &flen, 4);
	dbus_write_align(w, 8);
	*body_start_pos = w->len;
}

void dbus_build_method_return_begin(struct dbus_writer *w, const char *dest,
				    uint32_t reply_serial, const char *sig,
				    size_t *fields_len_pos, size_t *body_start_pos)
{
	msg_begin_common(w, DBUS_TYPE_METHOD_RETURN, DBUS_FLAG_NO_REPLY_EXPECTED, fields_len_pos);
	write_hdr_u32_field(w, HDR_REPLY_SERIAL, reply_serial);
	write_hdr_str_field(w, HDR_DESTINATION, 's', dest);
	if (sig && sig[0])
		write_hdr_str_field(w, HDR_SIGNATURE, 'g', sig);
	uint32_t flen = (uint32_t)(w->len - 16);
	memcpy(w->buf + *fields_len_pos, &flen, 4);
	dbus_write_align(w, 8);
	*body_start_pos = w->len;
}

void dbus_build_error_begin(struct dbus_writer *w, const char *dest,
			    uint32_t reply_serial, const char *error_name,
			    const char *error_text)
{
	size_t flpos = 0, bstart = 0;
	msg_begin_common(w, DBUS_TYPE_ERROR, DBUS_FLAG_NO_REPLY_EXPECTED, &flpos);
	write_hdr_str_field(w, HDR_ERROR_NAME, 's', error_name);
	write_hdr_u32_field(w, HDR_REPLY_SERIAL, reply_serial);
	write_hdr_str_field(w, HDR_DESTINATION, 's', dest);
	if (error_text && error_text[0])
		write_hdr_str_field(w, HDR_SIGNATURE, 'g', "s");
	uint32_t flen = (uint32_t)(w->len - 16);
	memcpy(w->buf + flpos, &flen, 4);
	dbus_write_align(w, 8);
	bstart = w->len;
	if (error_text && error_text[0])
		dbus_write_str(w, error_text);
	dbus_build_finish(w, flpos, bstart);
}

bool dbus_build_finish(struct dbus_writer *w, size_t fields_len_pos, size_t body_start_pos)
{
	(void)fields_len_pos;
	if (w->overflow || body_start_pos > w->len || w->len > DBUS_MAX_MSG_SIZE)
		return false;
	uint32_t body_len = (uint32_t)(w->len - body_start_pos);
	memcpy(w->buf + 4, &body_len, 4);
	return true;
}

/* ---- Reader ---- */

static uint16_t decode_u16(const uint8_t *p, bool be)
{
	return be ? (uint16_t)(((uint16_t)p[0] << 8) | p[1])
		  : (uint16_t)(((uint16_t)p[1] << 8) | p[0]);
}

static uint32_t decode_u32(const uint8_t *p, bool be)
{
	return be ? (((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) |
		     ((uint32_t)p[2] << 8) | (uint32_t)p[3])
		  : (((uint32_t)p[3] << 24) | ((uint32_t)p[2] << 16) |
		     ((uint32_t)p[1] << 8) | (uint32_t)p[0]);
}

bool dbus_read_align(struct dbus_reader *r, size_t align)
{
	size_t rem = r->pos % align;
	if (rem) {
		size_t pad = align - rem;
		if (pad > r->end - r->pos)
			return false;
		r->pos += pad;
	}
	return true;
}

void dbus_reader_init_body(struct dbus_reader *r, const struct dbus_msg *m)
{
	r->buf = m->raw;
	r->pos = m->body_base_offset;
	r->end = m->body_base_offset + m->body_len;
	r->big_endian = m->big_endian;
}

bool dbus_read_u8(struct dbus_reader *r, uint8_t *out)
{
	if (r->pos >= r->end)
		return false;
	*out = r->buf[r->pos++];
	return true;
}

bool dbus_read_u16(struct dbus_reader *r, uint16_t *out)
{
	if (!dbus_read_align(r, 2) || r->end - r->pos < 2)
		return false;
	*out = decode_u16(r->buf + r->pos, r->big_endian);
	r->pos += 2;
	return true;
}

bool dbus_read_u32(struct dbus_reader *r, uint32_t *out)
{
	if (!dbus_read_align(r, 4) || r->end - r->pos < 4)
		return false;
	*out = decode_u32(r->buf + r->pos, r->big_endian);
	r->pos += 4;
	return true;
}

bool dbus_read_bool(struct dbus_reader *r, bool *out)
{
	uint32_t v = 0;
	if (!dbus_read_u32(r, &v) || v > 1)
		return false;
	*out = (v == 1);
	return true;
}

bool dbus_read_str(struct dbus_reader *r, const char **out, uint32_t *len_out)
{
	uint32_t n = 0;
	if (!dbus_read_u32(r, &n))
		return false;
	if (n >= r->end - r->pos)
		return false;
	const char *s = (const char *)(r->buf + r->pos);
	if (memchr(s, '\0', n) != NULL || s[n] != '\0')
		return false;
	r->pos += (size_t)n + 1;
	*out = s;
	if (len_out)
		*len_out = n;
	return true;
}

bool dbus_read_objpath(struct dbus_reader *r, const char **out)
{
	const char *s = NULL;
	if (!dbus_read_str(r, &s, NULL) || !dbus_valid_object_path(s))
		return false;
	*out = s;
	return true;
}

bool dbus_read_array_begin(struct dbus_reader *r, size_t elem_align, size_t *end)
{
	uint32_t n = 0;
	if (!dbus_read_u32(r, &n) || !dbus_read_align(r, elem_align) || n > r->end - r->pos)
		return false;
	*end = r->pos + n;
	return true;
}

bool dbus_read_sig(struct dbus_reader *r, const char **out)
{
	uint8_t n = 0;
	if (!dbus_read_u8(r, &n))
		return false;
	if ((size_t)n >= r->end - r->pos)
		return false;
	const char *s = (const char *)(r->buf + r->pos);
	if (memchr(s, '\0', n) != NULL || s[n] != '\0')
		return false;
	r->pos += (size_t)n + 1;
	*out = s;
	return true;
}

static size_t sig_type_alignment(char c)
{
	switch (c) {
	case 'y': case 'g': case 'v': return 1;
	case 'n': case 'q':           return 2;
	case 'b': case 'i': case 'u':
	case 's': case 'o': case 'a':
	case 'h':                     return 4;
	case 'x': case 't': case 'd':
	case '(': case '{':           return 8;
	default:                      return 0;
	}
}

/* Advance *sig past exactly one complete type in a D-Bus signature without touching data. */
static bool advance_one_complete_type(const char **sig, int depth)
{
	if (depth > 32 || !*sig || !**sig)
		return false;
	char c = *(*sig)++;
	switch (c) {
	case 'y': case 'b': case 'n': case 'q': case 'i': case 'u':
	case 'x': case 't': case 'd': case 'h': case 's': case 'o':
	case 'g': case 'v':
		return true;
	case 'a':
		return advance_one_complete_type(sig, depth + 1);
	case '(':
		if (**sig == ')')
			return false;
		while (**sig && **sig != ')') {
			if (!advance_one_complete_type(sig, depth + 1))
				return false;
		}
		if (**sig != ')')
			return false;
		(*sig)++;
		return true;
	case '{':
		if (!**sig || sig_type_alignment(**sig) == 0 || **sig == 'a' ||
		    **sig == 'v' || **sig == '(' || **sig == '{')
			return false;
		(*sig)++;
		if (!advance_one_complete_type(sig, depth + 1))
			return false;
		if (**sig != '}')
			return false;
		(*sig)++;
		return true;
	default:
		return false;
	}
}

bool dbus_skip_signature(struct dbus_reader *r, const char **sig, int depth)
{
	if (depth > 32 || !sig || !*sig || !**sig)
		return false;
	char c = *(*sig)++;
	switch (c) {
	case 'y': {
		uint8_t v;
		return dbus_read_u8(r, &v);
	}
	case 'b': {
		bool v;
		return dbus_read_bool(r, &v);
	}
	case 'n':
	case 'q': {
		uint16_t v;
		return dbus_read_u16(r, &v);
	}
	case 'i':
	case 'u':
	case 'h': {
		uint32_t v;
		return dbus_read_u32(r, &v);
	}
	case 'x':
	case 't':
	case 'd':
		if (!dbus_read_align(r, 8) || r->end - r->pos < 8)
			return false;
		r->pos += 8;
		return true;
	case 's': {
		const char *s;
		return dbus_read_str(r, &s, NULL);
	}
	case 'o': {
		const char *s;
		return dbus_read_objpath(r, &s);
	}
	case 'g': {
		const char *s;
		return dbus_read_sig(r, &s);
	}
	case 'v': {
		const char *vsig = NULL;
		if (!dbus_read_sig(r, &vsig) || !*vsig)
			return false;
		if (!dbus_skip_signature(r, &vsig, depth + 1))
			return false;
		return *vsig == '\0';
	}
	case 'a': {
		const char *elem_sig = *sig;
		if (!elem_sig || !*elem_sig)
			return false;
		size_t elem_align = sig_type_alignment(*elem_sig);
		if (!elem_align)
			return false;
		const char *after_elem = elem_sig;
		if (!advance_one_complete_type(&after_elem, depth + 1))
			return false;
		uint32_t byte_len = 0;
		if (!dbus_read_u32(r, &byte_len))
			return false;
		if (!dbus_read_align(r, elem_align))
			return false;
		if (byte_len > r->end - r->pos)
			return false;
		size_t arr_end = r->pos + byte_len;
		struct dbus_reader sub = *r;
		sub.end = arr_end;
		while (sub.pos < sub.end) {
			const char *es = elem_sig;
			if (!dbus_skip_signature(&sub, &es, depth + 1))
				return false;
		}
		if (sub.pos != arr_end)
			return false;
		r->pos = arr_end;
		*sig = after_elem;
		return true;
	}
	case '(': {
		if (!dbus_read_align(r, 8) || **sig == ')')
			return false;
		while (**sig && **sig != ')') {
			if (!dbus_skip_signature(r, sig, depth + 1))
				return false;
		}
		if (**sig != ')')
			return false;
		(*sig)++;
		return true;
	}
	case '{': {
		if (!dbus_read_align(r, 8))
			return false;
		if (!dbus_skip_signature(r, sig, depth + 1))
			return false;
		if (!dbus_skip_signature(r, sig, depth + 1))
			return false;
		if (**sig != '}')
			return false;
		(*sig)++;
		return true;
	}
	default:
		return false;
	}
}

/* ---- Connection & Frame Decoding ---- */

static bool copy_bounded(char *dst, size_t cap, const char *src)
{
	size_t n = strlen(src);
	if (n >= cap)
		return false;
	memcpy(dst, src, n + 1);
	return true;
}

/* Descriptors come with the bytes they belong to, in the order of their messages: kept in that order. */
static bool keep_fds(struct dbus_conn *c, struct msghdr *mh)
{
	bool whole = !(mh->msg_flags & MSG_CTRUNC);
	for (struct cmsghdr *h = CMSG_FIRSTHDR(mh); h; h = CMSG_NXTHDR(mh, h)) {
		if (h->cmsg_level != SOL_SOCKET || h->cmsg_type != SCM_RIGHTS)
			continue;
		for (size_t i = 0; i < (h->cmsg_len - CMSG_LEN(0)) / sizeof(int); i++) {
			int fd;
			memcpy(&fd, CMSG_DATA(h) + i * sizeof(int), sizeof(fd));
			if (c->fd_count < DBUS_FDS_CAP) {
				c->fds[c->fd_count++] = fd;
			} else {
				close(fd);
				whole = false;
			}
		}
	}
	return whole;
}

/* The COUNT descriptors of the message being read: the first is its receiver's, more than one is never asked for. */
static bool take_fds(struct dbus_conn *c, uint32_t count, struct dbus_msg *out)
{
	if (count > c->fd_count || out->passed_fd >= 0)
		return false;
	for (uint32_t i = 0; i < count; i++) {
		if (i == 0)
			out->passed_fd = c->fds[0];
		else
			close(c->fds[i]);
	}
	c->fd_count -= count;
	memmove(c->fds, c->fds + count, c->fd_count * sizeof(c->fds[0]));
	return true;
}

int dbus_conn_pump_rx(struct dbus_conn *c)
{
	if (c->fd < 0 || c->protocol_error)
		return -1;
	while (c->rx_len < sizeof(c->rx)) {
		char control[CMSG_SPACE(DBUS_FDS_CAP * sizeof(int))];
		struct iovec part = { c->rx + c->rx_len, sizeof(c->rx) - c->rx_len };
		struct msghdr mh = { .msg_iov = &part, .msg_iovlen = 1 };
		if (c->takes_fds) {
			mh.msg_control = control;
			mh.msg_controllen = sizeof(control);
		}
		ssize_t n = recvmsg(c->fd, &mh, MSG_DONTWAIT | MSG_CMSG_CLOEXEC);
		if (n >= 0 && c->takes_fds && !keep_fds(c, &mh)) {
			c->protocol_error = true;
			return -1;
		}
		if (n > 0) {
			c->rx_len += (size_t)n;
			continue;
		}
		if (n == 0) {
			c->eof = true;
			return 0;
		}
		if (errno == EINTR)
			continue;
		if (errno == EAGAIN || errno == EWOULDBLOCK)
			return 0;
		c->protocol_error = true;
		return -1;
	}
	return 0;
}

int dbus_conn_pop_msg(struct dbus_conn *c, struct dbus_msg *out)
{
	if (c->protocol_error)
		return -1;
	if (c->rx_len < 16)
		return c->eof ? -1 : 0;

	uint8_t endian = c->rx[0];
	if (endian != 'l' && endian != 'B') {
		c->protocol_error = true;
		return -1;
	}
	bool be = (endian == 'B');
	uint8_t type = c->rx[1];
	uint8_t flags = c->rx[2];
	uint8_t ver = c->rx[3];
	if (ver != 1 || type < DBUS_TYPE_METHOD_CALL || type > DBUS_TYPE_SIGNAL) {
		c->protocol_error = true;
		return -1;
	}
	uint32_t body_len = decode_u32(c->rx + 4, be);
	uint32_t serial = decode_u32(c->rx + 8, be);
	uint32_t fields_len = decode_u32(c->rx + 12, be);
	if (serial == 0 || fields_len > DBUS_MAX_MSG_SIZE || body_len > DBUS_MAX_MSG_SIZE) {
		c->protocol_error = true;
		return -1;
	}
	size_t hdr_unaligned = 16u + (size_t)fields_len;
	size_t body_off = (hdr_unaligned + 7u) & ~7u;
	if (body_off > DBUS_MAX_MSG_SIZE || body_len > DBUS_MAX_MSG_SIZE - body_off) {
		c->protocol_error = true;
		return -1;
	}
	size_t total = body_off + (size_t)body_len;
	if (c->rx_len < total)
		return c->eof ? -1 : 0;

	memset(out, 0, sizeof(*out));
	out->passed_fd = -1;
	memcpy(out->raw, c->rx, total);
	out->raw_len = total;
	out->type = type;
	out->flags = flags;
	out->big_endian = be;
	out->serial = serial;
	out->body = out->raw + body_off;
	out->body_len = body_len;
	out->body_base_offset = body_off;

	/* Consume from rx buffer and scrub leftover tail. */
	size_t remain = c->rx_len - total;
	if (remain)
		memmove(c->rx, c->rx + total, remain);
	bt_scrub(c->rx + remain, total);
	c->rx_len = remain;

	/* Parse header fields array a(yv) from offset 16..hdr_unaligned. */
	struct dbus_reader hr = {
		.buf = out->raw,
		.pos = 16,
		.end = hdr_unaligned,
		.big_endian = be,
	};
	while (hr.pos < hr.end) {
		if (!dbus_read_align(&hr, 8)) {
			c->protocol_error = true;
			return -1;
		}
		uint8_t fcode = 0;
		const char *fsig = NULL;
		if (!dbus_read_u8(&hr, &fcode) || !dbus_read_sig(&hr, &fsig)) {
			c->protocol_error = true;
			return -1;
		}
		switch (fcode) {
		case HDR_PATH: {
			const char *v = NULL;
			if (strcmp(fsig, "o") != 0 || !dbus_read_objpath(&hr, &v) ||
			    !copy_bounded(out->path, sizeof(out->path), v)) {
				c->protocol_error = true;
				return -1;
			}
			break;
		}
		case HDR_INTERFACE: {
			const char *v = NULL;
			if (strcmp(fsig, "s") != 0 || !dbus_read_str(&hr, &v, NULL) ||
			    !copy_bounded(out->interface, sizeof(out->interface), v)) {
				c->protocol_error = true;
				return -1;
			}
			break;
		}
		case HDR_MEMBER: {
			const char *v = NULL;
			if (strcmp(fsig, "s") != 0 || !dbus_read_str(&hr, &v, NULL) ||
			    !copy_bounded(out->member, sizeof(out->member), v)) {
				c->protocol_error = true;
				return -1;
			}
			break;
		}
		case HDR_ERROR_NAME: {
			const char *v = NULL;
			if (strcmp(fsig, "s") != 0 || !dbus_read_str(&hr, &v, NULL) ||
			    !copy_bounded(out->error_name, sizeof(out->error_name), v)) {
				c->protocol_error = true;
				return -1;
			}
			break;
		}
		case HDR_REPLY_SERIAL:
			if (strcmp(fsig, "u") != 0 || !dbus_read_u32(&hr, &out->reply_serial) ||
			    out->reply_serial == 0) {
				c->protocol_error = true;
				return -1;
			}
			break;
		case HDR_DESTINATION: {
			const char *v = NULL;
			if (strcmp(fsig, "s") != 0 || !dbus_read_str(&hr, &v, NULL) ||
			    !copy_bounded(out->destination, sizeof(out->destination), v)) {
				c->protocol_error = true;
				return -1;
			}
			break;
		}
		case HDR_SENDER: {
			const char *v = NULL;
			if (strcmp(fsig, "s") != 0 || !dbus_read_str(&hr, &v, NULL) ||
			    !copy_bounded(out->sender, sizeof(out->sender), v)) {
				c->protocol_error = true;
				return -1;
			}
			break;
		}
		case HDR_SIGNATURE: {
			const char *v = NULL;
			if (strcmp(fsig, "g") != 0 || !dbus_read_sig(&hr, &v) ||
			    !copy_bounded(out->signature, sizeof(out->signature), v)) {
				c->protocol_error = true;
				return -1;
			}
			break;
		}
		case HDR_UNIX_FDS: {
			uint32_t count = 0;     /* 0 on a connection that never negotiated them */
			if (!c->takes_fds || strcmp(fsig, "u") != 0 || !dbus_read_u32(&hr, &count) ||
			    !take_fds(c, count, out)) {
				c->protocol_error = true;
				return -1;
			}
			break;
		}
		default:
			if (!dbus_skip_signature(&hr, &fsig, 0) || *fsig != '\0') {
				c->protocol_error = true;
				return -1;
			}
			break;
		}
	}
	return 1;
}

int dbus_conn_send(struct dbus_conn *c, struct dbus_writer *w, int timeout_ms, uint32_t *serial_out)
{
	if (!c || c->fd < 0 || !w || w->overflow || w->len < 16 || w->len > DBUS_MAX_MSG_SIZE) {
		if (w) bt_scrub(w->buf, sizeof(w->buf));
		return -1;
	}
	uint32_t serial = ++c->next_serial;
	if (serial == 0)
		serial = ++c->next_serial;
	memcpy(w->buf + 8, &serial, 4);
	long long deadline = mono_ms() + (timeout_ms > 0 ? timeout_ms : 5000);
	bool ok = write_all_deadline(c->fd, w->buf, w->len, deadline);
	bt_scrub(w->buf, sizeof(w->buf));
	if (!ok) {
		c->protocol_error = true;
		return -1;
	}
	if (serial_out)
		*serial_out = serial;
	return 0;
}

int dbus_conn_call_sync(struct dbus_conn *c, struct dbus_writer *req, int timeout_ms,
			struct dbus_msg *reply, struct dbus_msg *deferred,
			size_t *deferred_count, size_t deferred_cap)
{
	uint32_t serial = 0;
	long long deadline = mono_ms() + (timeout_ms > 0 ? timeout_ms : 5000);
	if (dbus_conn_send(c, req, timeout_ms, &serial) < 0)
		return -1;

	for (;;) {
		int rc = dbus_conn_pop_msg(c, reply);
		if (rc < 0)
			return -1;
		if (rc == 1) {
			if ((reply->type == DBUS_TYPE_METHOD_RETURN ||
			     reply->type == DBUS_TYPE_ERROR) &&
			    reply->reply_serial == serial) {
				return 0;
			}
			if (deferred && deferred_count && *deferred_count < deferred_cap)
				deferred[(*deferred_count)++] = *reply;
			bt_scrub(reply, sizeof(*reply));
			continue;
		}
		long long rem = deadline - mono_ms();
		if (rem <= 0)
			return -1;
		struct pollfd pfd = { .fd = c->fd, .events = POLLIN };
		int prc = poll(&pfd, 1, (int)(rem > 5000 ? 5000 : rem));
		if (prc == 0 || (prc < 0 && errno == EINTR))
			continue;               /* the deadline above ends the wait, also past one 5 s poll */
		if (prc < 0)
			return -1;
		if (dbus_conn_pump_rx(c) < 0)
			return -1;
	}
}

static int conn_open(struct dbus_conn *c, const char *bus_address, int timeout_ms, bool fds);

int dbus_conn_open(struct dbus_conn *c, const char *bus_address, int timeout_ms)
{
	return conn_open(c, bus_address, timeout_ms, false);
}

int dbus_conn_open_fds(struct dbus_conn *c, const char *bus_address, int timeout_ms)
{
	return conn_open(c, bus_address, timeout_ms, true);
}

static int conn_open(struct dbus_conn *c, const char *bus_address, int timeout_ms, bool fds)
{
	memset(c, 0, sizeof(*c));
	c->fd = -1;
	c->takes_fds = fds;

	const char *addr = bus_address;
	if (!addr || !addr[0])
		addr = getenv("FLIP_BT_BUS_ADDRESS");
	if (!addr || !addr[0])
		addr = "unix:path=/run/dbus/system_bus_socket";

	struct sockaddr_un sun;
	memset(&sun, 0, sizeof(sun));
	sun.sun_family = AF_UNIX;
	if (!parse_unix_bus_path(addr, sun.sun_path, sizeof(sun.sun_path)))
		return -1;

	int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
	if (fd < 0)
		return -1;

	long long deadline = mono_ms() + (timeout_ms > 0 ? timeout_ms : 4000);
	if (connect(fd, (const struct sockaddr *)&sun, sizeof(sun)) < 0) {
		if (errno != EINPROGRESS) {
			close(fd);
			return -1;
		}
		long long rem = deadline - mono_ms();
		struct pollfd pfd = { .fd = fd, .events = POLLOUT };
		if (rem <= 0 || poll(&pfd, 1, (int)rem) <= 0) {
			close(fd);
			return -1;
		}
		int err = 0;
		socklen_t elen = sizeof(err);
		if (getsockopt(fd, SOL_SOCKET, SO_ERROR, &err, &elen) < 0 || err != 0) {
			close(fd);
			return -1;
		}
	}

	if (!sasl_handshake(fd, deadline, fds)) {
		close(fd);
		return -1;
	}

	c->fd = fd;

	/* Mandatory initial org.freedesktop.DBus.Hello() call. */
	struct dbus_writer w;
	size_t flpos = 0, bstart = 0;
	dbus_build_method_call_begin(&w, 0, "org.freedesktop.DBus",
				     "/org/freedesktop/DBus",
				     "org.freedesktop.DBus", "Hello",
				     "", &flpos, &bstart);
	if (!dbus_build_finish(&w, flpos, bstart)) {
		dbus_conn_close(c);
		return -1;
	}
	struct dbus_msg reply;
	int rem = (int)(deadline - mono_ms());
	if (rem < 500) rem = 500;
	if (dbus_conn_call_sync(c, &w, rem, &reply, NULL, NULL, 0) < 0 ||
	    reply.type != DBUS_TYPE_METHOD_RETURN ||
	    strcmp(reply.signature, "s") != 0) {
		bt_scrub(&reply, sizeof(reply));
		dbus_conn_close(c);
		return -1;
	}
	struct dbus_reader r;
	dbus_reader_init_body(&r, &reply);
	const char *uname = NULL;
	if (!dbus_read_str(&r, &uname, NULL) || !uname[0] ||
	    !copy_bounded(c->unique_name, sizeof(c->unique_name), uname)) {
		bt_scrub(&reply, sizeof(reply));
		dbus_conn_close(c);
		return -1;
	}
	bt_scrub(&reply, sizeof(reply));
	return 0;
}

void dbus_conn_close(struct dbus_conn *c)
{
	if (!c)
		return;
	if (c->fd >= 0) {
		close(c->fd);
		c->fd = -1;
	}
	while (c->fd_count)
		close(c->fds[--c->fd_count]);
	bt_scrub(c->rx, sizeof(c->rx));
	c->rx_len = 0;
}
