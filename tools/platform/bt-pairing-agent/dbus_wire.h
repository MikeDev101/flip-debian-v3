/* Minimal, strict POSIX D-Bus v1 wire-protocol client/object transport.
 *
 * Speaks AF_UNIX SOCK_STREAM directly to dbus-daemon without libdbus or GLib,
 * allowing static compilation for armhf alongside native x86_64 host builds.
 */
#ifndef FLIP_DBUS_WIRE_H
#define FLIP_DBUS_WIRE_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define DBUS_MAX_MSG_SIZE 65536u
#define DBUS_RX_CAP       131072u
#define DBUS_FDS_CAP      16u

enum dbus_msg_type {
	DBUS_TYPE_INVALID       = 0,
	DBUS_TYPE_METHOD_CALL   = 1,
	DBUS_TYPE_METHOD_RETURN = 2,
	DBUS_TYPE_ERROR         = 3,
	DBUS_TYPE_SIGNAL        = 4,
};

enum dbus_msg_flags {
	DBUS_FLAG_NO_REPLY_EXPECTED = 0x01,
	DBUS_FLAG_NO_AUTO_START     = 0x02,
};

struct dbus_msg {
	uint8_t     type;
	uint8_t     flags;
	bool        big_endian;
	uint32_t    serial;
	uint32_t    reply_serial;
	char        path[192];
	char        interface[128];
	char        member[96];
	char        error_name[128];
	char        destination[128];
	char        sender[128];
	char        signature[64];
	const uint8_t *body;
	size_t      body_len;
	size_t      body_base_offset; /* offset of body within wire message (multiple of 8) */
	uint8_t     raw[DBUS_MAX_MSG_SIZE];
	size_t      raw_len;
	int         passed_fd;  /* the one descriptor that came with it, now the receiver's to close; -1: none */
};

struct dbus_reader {
	const uint8_t *buf;      /* points to start of entire wire message (for alignment) */
	size_t         pos;      /* current offset from buf */
	size_t         end;      /* end offset from buf */
	bool           big_endian;
};

struct dbus_writer {
	uint8_t  buf[DBUS_MAX_MSG_SIZE];
	size_t   len;
	bool     overflow;
};

struct dbus_conn {
	int      fd;
	uint32_t next_serial;
	char     unique_name[128];
	uint8_t  rx[DBUS_RX_CAP];
	size_t   rx_len;
	bool     eof;
	bool     protocol_error;
	bool     takes_fds;     /* dbus_conn_open_fds(); otherwise a message with descriptors is an error */
	int      fds[DBUS_FDS_CAP];
	size_t   fd_count;
};

int  dbus_conn_open(struct dbus_conn *c, const char *bus_address, int timeout_ms);
/* The same, and messages may bring a file descriptor (BlueZ's Profile1.NewConnection). */
int  dbus_conn_open_fds(struct dbus_conn *c, const char *bus_address, int timeout_ms);
void dbus_conn_close(struct dbus_conn *c);

/* Non-blocking socket fill + frame extraction.
 * dbus_conn_pop_msg returns: 1 = message decoded into *out, 0 = need more bytes, -1 = error/EOF. */
int  dbus_conn_pump_rx(struct dbus_conn *c);
int  dbus_conn_pop_msg(struct dbus_conn *c, struct dbus_msg *out);

/* Blocking send (bounded by timeout_ms) of a complete framed D-Bus message; scrubs w->buf on exit. */
int  dbus_conn_send(struct dbus_conn *c, struct dbus_writer *w, int timeout_ms, uint32_t *serial_out);

/* Synchronous call helper used during setup/teardown; queues any interleaved
 * signals/calls into *deferred (up to cap) so no bus message is ever lost. */
int  dbus_conn_call_sync(struct dbus_conn *c, struct dbus_writer *req, int timeout_ms,
			 struct dbus_msg *reply, struct dbus_msg *deferred,
			 size_t *deferred_count, size_t deferred_cap);

/* Message builders */
/* A method call to DEST; without one (NULL) a signal. */
void dbus_build_method_call_begin(struct dbus_writer *w, uint8_t flags,
				  const char *dest, const char *path,
				  const char *iface, const char *member,
				  const char *sig, size_t *fields_len_pos,
				  size_t *body_start_pos);
void dbus_build_method_return_begin(struct dbus_writer *w, const char *dest,
				    uint32_t reply_serial, const char *sig,
				    size_t *fields_len_pos, size_t *body_start_pos);
void dbus_build_error_begin(struct dbus_writer *w, const char *dest,
			    uint32_t reply_serial, const char *error_name,
			    const char *error_text);
bool dbus_build_finish(struct dbus_writer *w, size_t fields_len_pos, size_t body_start_pos);

/* Body writer primitives */
void dbus_write_align(struct dbus_writer *w, size_t align);
void dbus_write_u8(struct dbus_writer *w, uint8_t v);
void dbus_write_bool(struct dbus_writer *w, bool v);
void dbus_write_u16(struct dbus_writer *w, uint16_t v);
void dbus_write_u32(struct dbus_writer *w, uint32_t v);
void dbus_write_str(struct dbus_writer *w, const char *s);
void dbus_write_objpath(struct dbus_writer *w, const char *s);
void dbus_write_sig(struct dbus_writer *w, const char *s);
void dbus_write_variant_bool(struct dbus_writer *w, bool v);
void dbus_write_variant_u32(struct dbus_writer *w, uint32_t v);
void dbus_write_variant_str(struct dbus_writer *w, const char *s);
/* An array: begin writes the length slot and aligns for the elements; end patches the length. */
size_t dbus_write_array_begin(struct dbus_writer *w, size_t elem_align, size_t *elem_start);
void dbus_write_array_end(struct dbus_writer *w, size_t len_pos, size_t elem_start);

/* Body reader primitives */
void dbus_reader_init_body(struct dbus_reader *r, const struct dbus_msg *m);
bool dbus_read_u8(struct dbus_reader *r, uint8_t *out);
bool dbus_read_bool(struct dbus_reader *r, bool *out);
bool dbus_read_u16(struct dbus_reader *r, uint16_t *out);
bool dbus_read_u32(struct dbus_reader *r, uint32_t *out);
bool dbus_read_str(struct dbus_reader *r, const char **out, uint32_t *len_out);
bool dbus_read_objpath(struct dbus_reader *r, const char **out);
bool dbus_read_sig(struct dbus_reader *r, const char **out);
bool dbus_read_align(struct dbus_reader *r, size_t align);
/* Reads an array's length and aligns to its first element; *end is where the array stops. */
bool dbus_read_array_begin(struct dbus_reader *r, size_t elem_align, size_t *end);
bool dbus_skip_signature(struct dbus_reader *r, const char **sig, int depth);
bool dbus_valid_object_path(const char *p);

#endif
