/* flip-bt-pair: On-demand BlueZ pairing agent for a single selected peer.
 *
 * Lifecycle:
 *   1. Receives (op_id, peer_address) over a private AF_UNIX SOCK_SEQPACKET
 *      socket verified with SO_PEERCRED (or --op-id / --address in CLI mode).
 *   2. Acquires non-blocking flock on /run/lock/flip-bt-operation.lock.
 *   3. Connects to D-Bus, resolves org.bluez unique owner, watches
 *      NameOwnerChanged for daemon restart/loss, and verifies Adapter1/Device1
 *      typed properties via org.freedesktop.DBus.Properties.GetAll.
 *   4. Registers org.bluez.Agent1 ("KeyboardDisplay") on /org/bluez WITHOUT
 *      calling RequestDefaultAgent, then invokes org.bluez.Device1.Pair() on
 *      that exact same D-Bus connection so BlueZ binds the agent to this
 *      bonding request only.
 *   5. Relays prompts for the selected peer only over the bounded 256-byte
 *      SOCK_SEQPACKET channel, acknowledges explicit local actions with op_id,
 *      discards wrong-peer/wrong-op/stale messages, and scrubs all PIN/passkey
 *      memory immediately after use. Never prints or logs any PIN or passkey.
 *   6. Cancels/unregisters cleanly, restores temporary Pairable state, connects
 *      the audio of a headset or speaker it just bonded, reads authoritative Device1 typed properties, emits typed results, and exits.
 *
 * A peer found by a scan stays pairable from the list, as on stock: BlueZ drops an
 * unpaired Device1 about 30 s (TemporaryTimeout) after it was last seen, so when the
 * selected object is gone flip-bt-pair looks for that address again (discovery filtered
 * to it, bounded, event-driven on InterfacesAdded, always stopped) before Pair().
 */
#define _GNU_SOURCE
#include "bt_pair_proto.h"
#include "dbus_wire.h"
#include "../../../build/tools/flip-person.h"

#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/file.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>

#define ADAPTER_PATH  "/org/bluez/hci0"
#define ADAPTER_IFACE "org.bluez.Adapter1"
#define DEVICE_IFACE  "org.bluez.Device1"
#define AGENT_MGR_IF  "org.bluez.AgentManager1"
#define AGENT_IFACE   "org.bluez.Agent1"
#define PROPS_IFACE   "org.freedesktop.DBus.Properties"
#define INTROSPECT_IF "org.freedesktop.DBus.Introspectable"
#define OBJMGR_IFACE  "org.freedesktop.DBus.ObjectManager"

/* A2DP Audio Sink: what a headset or speaker offers */
#define AUDIO_SINK_UUID "0000110b-0000-1000-8000-00805f9b34fb"

#define DEFERRED_MAX 32

struct adapter_props {
	bool     has_powered;
	bool     powered;
	bool     has_pairable;
	bool     pairable;
	bool     has_pairable_timeout;
	uint32_t pairable_timeout;
};

struct device_props {
	bool exists;
	bool valid;
	char adapter[64];
	char address[18];
	char name[97];
	bool paired;
	bool bonded;
	bool connected;
	bool trusted;
	bool audio_sink;
};

struct pair_ctx {
	int                  ui_fd;
	int                  lock_fd;
	int                  report_fd;
	bool                 print_props;
	uint64_t             op_id;
	char                 address[18];
	char                 device_path[64];
	char                 agent_path[96];
	char                 peer_name[97];

	struct dbus_conn     bus;
	char                 bluez_owner[128];
	struct dbus_msg      deferred[DEFERRED_MAX];
	size_t               deferred_count;

	bool                 agent_registered;
	bool                 restore_pairable;
	uint32_t             saved_pairable_timeout;
	bool                 initial_trusted;

	bool                 pair_in_flight;
	uint32_t             pair_serial;
	bool                 cancel_pairing_sent;
	char                 pair_error[64];

	uint32_t             next_req_id;
	uint32_t             active_req_id;
	enum bt_prompt_kind  active_prompt_kind;
	uint32_t             pending_agent_serial;
	char                 active_display_code[18];
	long long            prompt_deadline;
	long long            pair_deadline;
	int                  prompt_timeout_ms;
	int                  pair_timeout_ms;

	bool                 discovering;       /* our StartDiscovery is running */
	bool                 device_found;      /* InterfacesAdded(Device1) for device_path, from org.bluez */
	bool                 retried;           /* the one re-discovery after a Pair on a vanished object */
	long long            discover_deadline;
	long long            op_deadline;       /* bounds re-discovery plus Pair for the whole operation */
	int                  discover_timeout_ms;

	bool                 daemon_lost;
	bool                 user_rejected;
	bool                 timed_out;
	enum bt_cancel_reason cancel_reason;
};

static int sig_pipe[2] = { -1, -1 };

static void on_signal(int sig)
{
	int saved = errno;
	if (sig_pipe[1] >= 0) {
		uint8_t b = (uint8_t)sig;
		ssize_t n = write(sig_pipe[1], &b, 1);
		(void)n;
	}
	errno = saved;
}

static long long now_ms(void)
{
	struct timespec ts;
	clock_gettime(CLOCK_MONOTONIC, &ts);
	return ts.tv_sec * 1000LL + ts.tv_nsec / 1000000LL;
}

static int env_ms(const char *name, int fallback, int min_v, int max_v)
{
	const char *s = getenv(name);
	if (!s || !s[0])
		return fallback;
	char *end = NULL;
	long v = strtol(s, &end, 10);
	if (end == s || *end != '\0' || v < min_v || v > max_v)
		return fallback;
	return (int)v;
}

static bool verify_peer_uid(int fd)
{
	struct ucred cred;
	socklen_t len = sizeof(cred);
	if (getsockopt(fd, SOL_SOCKET, SO_PEERCRED, &cred, &len) < 0 || len != sizeof(cred))
		return false;
	/* the same user, or the GUI's (flip-hookd runs this as root for it, the socket handed over as FLIP_BT_PAIR_FD) */
	return cred.uid == geteuid() || cred.uid == FLIP_PERSON_UID;
}

static int connect_ui_sock_path(const char *path)
{
	if (!path || path[0] != '/')
		return -1;
	struct sockaddr_un sun;
	memset(&sun, 0, sizeof(sun));
	sun.sun_family = AF_UNIX;
	if (strlen(path) >= sizeof(sun.sun_path))
		return -1;
	strcpy(sun.sun_path, path);

	/* Verify parent directory is not world/group writable if inspectable. */
	char dir[256];
	const char *slash = strrchr(path, '/');
	if (!slash || (size_t)(slash - path) >= sizeof(dir))
		return -1;
	size_t dlen = slash == path ? 1 : (size_t)(slash - path);
	memcpy(dir, path, dlen);
	dir[dlen] = '\0';
	struct stat st;
	if (lstat(dir, &st) < 0 || !S_ISDIR(st.st_mode) || st.st_uid != geteuid() ||
	    (st.st_mode & 0077) != 0)
		return -1;

	int fd = socket(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0);
	if (fd < 0)
		return -1;
	if (connect(fd, (const struct sockaddr *)&sun, sizeof(sun)) < 0 || !verify_peer_uid(fd)) {
		close(fd);
		return -1;
	}
	fcntl(fd, F_SETFL, O_NONBLOCK);
	return fd;
}

static bool ui_send_msg(struct pair_ctx *ctx, struct bt_pair_msg *m)
{
	if (ctx->ui_fd < 0) {
		bt_scrub(m, sizeof(*m));
		return true;
	}
	long long deadline = now_ms() + 2000;
	for (;;) {
		ssize_t n = send(ctx->ui_fd, m, sizeof(*m), MSG_NOSIGNAL);
		if (n == (ssize_t)sizeof(*m)) {
			bt_scrub(m, sizeof(*m));
			return true;
		}
		if (n < 0 && errno == EINTR)
			continue;
		if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) {
			long long rem = deadline - now_ms();
			if (rem <= 0)
				break;
			struct pollfd pfd = { .fd = ctx->ui_fd, .events = POLLOUT };
			if (poll(&pfd, 1, (int)rem) <= 0)
				break;
			continue;
		}
		break;
	}
	bt_scrub(m, sizeof(*m));
	return false;
}

static void ui_send_ack(struct pair_ctx *ctx, uint32_t req_id, uint32_t action_seq,
			enum bt_ack_status st)
{
	struct bt_pair_msg ack;
	bt_msg_init(&ack, BT_MSG_ACK, ctx->op_id, ctx->address);
	ack.req_id = req_id;
	ack.action_seq = action_seq;
	ack.ack_status = (uint8_t)st;
	ui_send_msg(ctx, &ack);
}

static void ui_send_prompt_cancel(struct pair_ctx *ctx, uint32_t req_id,
				  enum bt_cancel_reason reason)
{
	if (!req_id || ctx->ui_fd < 0)
		return;
	struct bt_pair_msg m;
	bt_msg_init(&m, BT_MSG_PROMPT_CANCEL, ctx->op_id, ctx->address);
	m.req_id = req_id;
	m.cancel_reason = (uint8_t)reason;
	ui_send_msg(ctx, &m);
}

static void write_typed_props_fd(int fd, const struct bt_pair_msg *res)
{
	if (fd < 0)
		return;
	char buf[512];
	int n = snprintf(buf, sizeof(buf),
			 "op_id:t=%" PRIu64 "\n"
			 "address:s=%s\n"
			 "available:b=%s\n"
			 "paired:b=%s\n"
			 "bonded:b=%s\n"
			 "connected:b=%s\n"
			 "trusted:b=%s\n"
			 "outcome:s=%s\n"
			 "cancel_reason:s=%s\n"
			 "bluez_error:s=%s\n",
			 res->op_id,
			 res->address,
			 res->available ? "true" : "false",
			 res->paired ? "true" : "false",
			 res->bonded ? "true" : "false",
			 res->connected ? "true" : "false",
			 res->trusted ? "true" : "false",
			 bt_outcome_name((enum bt_pair_outcome)res->outcome),
			 bt_cancel_reason_name((enum bt_cancel_reason)res->cancel_reason),
			 res->bluez_error);
	if (n > 0 && (size_t)n < sizeof(buf)) {
		ssize_t wr = write(fd, buf, (size_t)n);
		(void)wr;
	}
}

/* ---- D-Bus helpers ---- */

static bool bus_reply_empty(struct pair_ctx *ctx, const struct dbus_msg *call)
{
	if (call->flags & DBUS_FLAG_NO_REPLY_EXPECTED)
		return true;
	struct dbus_writer w;
	size_t fl = 0, bs = 0;
	dbus_build_method_return_begin(&w, call->sender, call->serial, "", &fl, &bs);
	if (!dbus_build_finish(&w, fl, bs))
		return false;
	return dbus_conn_send(&ctx->bus, &w, 2000, NULL) == 0;
}

static bool bus_reply_error(struct pair_ctx *ctx, const char *dest, uint32_t serial,
			    uint8_t call_flags, const char *err_name, const char *err_msg)
{
	if ((call_flags & DBUS_FLAG_NO_REPLY_EXPECTED) || serial == 0)
		return true;
	struct dbus_writer w;
	dbus_build_error_begin(&w, dest, serial, err_name, err_msg);
	return dbus_conn_send(&ctx->bus, &w, 2000, NULL) == 0;
}

static bool bus_reply_u32(struct pair_ctx *ctx, const char *dest, uint32_t serial, uint32_t val)
{
	struct dbus_writer w;
	size_t fl = 0, bs = 0;
	dbus_build_method_return_begin(&w, dest, serial, "u", &fl, &bs);
	dbus_write_u32(&w, val);
	if (!dbus_build_finish(&w, fl, bs))
		return false;
	return dbus_conn_send(&ctx->bus, &w, 2000, NULL) == 0;
}

static bool bus_reply_str(struct pair_ctx *ctx, const char *dest, uint32_t serial, const char *val)
{
	struct dbus_writer w;
	size_t fl = 0, bs = 0;
	dbus_build_method_return_begin(&w, dest, serial, "s", &fl, &bs);
	dbus_write_str(&w, val);
	if (!dbus_build_finish(&w, fl, bs)) {
		bt_scrub(&w, sizeof(w));
		return false;
	}
	return dbus_conn_send(&ctx->bus, &w, 2000, NULL) == 0;
}

/* Sends a built call and waits for its reply; messages that arrive meanwhile are kept in
 * ctx->deferred. True on a method return; an error reply's name is copied to err if given. */
static bool bus_call(struct pair_ctx *ctx, struct dbus_writer *w, size_t fl, size_t bs,
		     int timeout_ms, char *err, size_t err_cap)
{
	struct dbus_msg rep;
	if (!dbus_build_finish(w, fl, bs) ||
	    dbus_conn_call_sync(&ctx->bus, w, timeout_ms, &rep,
				ctx->deferred, &ctx->deferred_count, DEFERRED_MAX) < 0)
		return false;
	bool ok = rep.type == DBUS_TYPE_METHOD_RETURN;
	if (!ok && err && rep.type == DBUS_TYPE_ERROR)
		snprintf(err, err_cap, "%.*s", (int)err_cap - 1, rep.error_name);
	bt_scrub(&rep, sizeof(rep));
	return ok;
}

static bool bus_add_match(struct pair_ctx *ctx, const char *rule)
{
	struct dbus_writer w;
	size_t fl = 0, bs = 0;
	dbus_build_method_call_begin(&w, 0, "org.freedesktop.DBus",
				     "/org/freedesktop/DBus",
				     "org.freedesktop.DBus", "AddMatch",
				     "s", &fl, &bs);
	dbus_write_str(&w, rule);
	return bus_call(ctx, &w, fl, bs, 3000, NULL, 0);
}

static bool bus_watch_and_resolve_bluez(struct pair_ctx *ctx)
{
	struct dbus_writer w;
	struct dbus_msg rep;
	size_t fl = 0, bs = 0;
	char added_rule[256];
	/* Daemon loss, and the selected device's object coming (back) into existence. */
	snprintf(added_rule, sizeof(added_rule),
		 "type='signal',sender='org.bluez',interface='" OBJMGR_IFACE "',"
		 "member='InterfacesAdded',path='/',arg0path='%s'", ctx->device_path);
	if (!bus_add_match(ctx, "type='signal',sender='org.freedesktop.DBus',"
				"interface='org.freedesktop.DBus',member='NameOwnerChanged',"
				"arg0='org.bluez'") ||
	    !bus_add_match(ctx, added_rule))
		return false;

	dbus_build_method_call_begin(&w, 0, "org.freedesktop.DBus",
				     "/org/freedesktop/DBus",
				     "org.freedesktop.DBus", "GetNameOwner",
				     "s", &fl, &bs);
	dbus_write_str(&w, "org.bluez");
	if (!dbus_build_finish(&w, fl, bs) ||
	    dbus_conn_call_sync(&ctx->bus, &w, 3000, &rep,
				ctx->deferred, &ctx->deferred_count, DEFERRED_MAX) < 0 ||
	    rep.type != DBUS_TYPE_METHOD_RETURN ||
	    strcmp(rep.signature, "s") != 0) {
		bt_scrub(&rep, sizeof(rep));
		return false;
	}
	struct dbus_reader r;
	dbus_reader_init_body(&r, &rep);
	const char *owner = NULL;
	bool ok = dbus_read_str(&r, &owner, NULL) && owner[0] != '\0' &&
		  strlen(owner) < sizeof(ctx->bluez_owner);
	if (ok)
		strcpy(ctx->bluez_owner, owner);
	bt_scrub(&rep, sizeof(rep));
	return ok;
}

static bool bus_read_adapter(struct pair_ctx *ctx, struct adapter_props *out)
{
	memset(out, 0, sizeof(*out));
	struct dbus_writer w;
	struct dbus_msg rep;
	size_t fl = 0, bs = 0;
	dbus_build_method_call_begin(&w, 0, ctx->bluez_owner, ADAPTER_PATH,
				     PROPS_IFACE, "GetAll", "s", &fl, &bs);
	dbus_write_str(&w, ADAPTER_IFACE);
	if (!dbus_build_finish(&w, fl, bs) ||
	    dbus_conn_call_sync(&ctx->bus, &w, 3000, &rep,
				ctx->deferred, &ctx->deferred_count, DEFERRED_MAX) < 0)
		return false;
	if (rep.type != DBUS_TYPE_METHOD_RETURN || strcmp(rep.signature, "a{sv}") != 0) {
		bt_scrub(&rep, sizeof(rep));
		return false;
	}

	struct dbus_reader r;
	dbus_reader_init_body(&r, &rep);
	size_t arr_end = 0;
	if (!dbus_read_array_begin(&r, 8, &arr_end)) {
		bt_scrub(&rep, sizeof(rep));
		return false;
	}
	while (r.pos < arr_end) {
		const char *key = NULL, *vsig = NULL;
		if (!dbus_read_align(&r, 8) || r.pos >= arr_end ||
		    !dbus_read_str(&r, &key, NULL) || !dbus_read_sig(&r, &vsig)) {
			bt_scrub(&rep, sizeof(rep));
			return false;
		}
		if (strcmp(key, "Powered") == 0) {
			if (strcmp(vsig, "b") != 0 || !dbus_read_bool(&r, &out->powered)) {
				bt_scrub(&rep, sizeof(rep));
				return false;
			}
			out->has_powered = true;
		} else if (strcmp(key, "Pairable") == 0) {
			if (strcmp(vsig, "b") != 0 || !dbus_read_bool(&r, &out->pairable)) {
				bt_scrub(&rep, sizeof(rep));
				return false;
			}
			out->has_pairable = true;
		} else if (strcmp(key, "PairableTimeout") == 0) {
			if (strcmp(vsig, "u") != 0 || !dbus_read_u32(&r, &out->pairable_timeout)) {
				bt_scrub(&rep, sizeof(rep));
				return false;
			}
			out->has_pairable_timeout = true;
		} else {
			if (!dbus_skip_signature(&r, &vsig, 0) || *vsig != '\0') {
				bt_scrub(&rep, sizeof(rep));
				return false;
			}
		}
	}
	bt_scrub(&rep, sizeof(rep));
	return out->has_powered && out->has_pairable && out->has_pairable_timeout;
}

/* Returns: 1 = read valid Device1, 0 = Device1 absent (UnknownObject/UnknownInterface), -1 = error/type mismatch. */
static int bus_read_device(struct pair_ctx *ctx, struct device_props *out)
{
	memset(out, 0, sizeof(*out));
	struct dbus_writer w;
	struct dbus_msg rep;
	size_t fl = 0, bs = 0;
	dbus_build_method_call_begin(&w, 0, ctx->bluez_owner, ctx->device_path,
				     PROPS_IFACE, "GetAll", "s", &fl, &bs);
	dbus_write_str(&w, DEVICE_IFACE);
	if (!dbus_build_finish(&w, fl, bs) ||
	    dbus_conn_call_sync(&ctx->bus, &w, 3000, &rep,
				ctx->deferred, &ctx->deferred_count, DEFERRED_MAX) < 0)
		return -1;
	if (rep.type == DBUS_TYPE_ERROR) {
		bool absent = strcmp(rep.error_name, "org.freedesktop.DBus.Error.UnknownObject") == 0 ||
			      strcmp(rep.error_name, "org.freedesktop.DBus.Error.UnknownInterface") == 0 ||
			      strcmp(rep.error_name, "org.bluez.Error.DoesNotExist") == 0;
		bt_scrub(&rep, sizeof(rep));
		return absent ? 0 : -1;
	}
	if (rep.type != DBUS_TYPE_METHOD_RETURN || strcmp(rep.signature, "a{sv}") != 0) {
		bt_scrub(&rep, sizeof(rep));
		return -1;
	}

	struct dbus_reader r;
	dbus_reader_init_body(&r, &rep);
	size_t arr_end = 0;
	if (!dbus_read_array_begin(&r, 8, &arr_end)) {
		bt_scrub(&rep, sizeof(rep));
		return -1;
	}
	if (arr_end == r.pos) {
		/* BlueZ GetAll on a non-existent path/interface can return an empty dict. */
		bt_scrub(&rep, sizeof(rep));
		return 0;
	}

	bool has_adapter = false, has_addr = false;
	bool has_paired = false, has_bonded = false, has_conn = false, has_trust = false;
	char raw_alias[256] = "", raw_name[256] = "";

	while (r.pos < arr_end) {
		const char *key = NULL, *vsig = NULL;
		if (!dbus_read_align(&r, 8) || r.pos >= arr_end ||
		    !dbus_read_str(&r, &key, NULL) || !dbus_read_sig(&r, &vsig)) {
			bt_scrub(&rep, sizeof(rep));
			return -1;
		}
		if (strcmp(key, "Adapter") == 0) {
			const char *v = NULL;
			if (strcmp(vsig, "o") != 0 || !dbus_read_objpath(&r, &v) ||
			    strlen(v) >= sizeof(out->adapter)) {
				bt_scrub(&rep, sizeof(rep));
				return -1;
			}
			strcpy(out->adapter, v);
			has_adapter = true;
		} else if (strcmp(key, "Address") == 0) {
			const char *v = NULL;
			if (strcmp(vsig, "s") != 0 || !dbus_read_str(&r, &v, NULL) ||
			    !bt_valid_address(v)) {
				bt_scrub(&rep, sizeof(rep));
				return -1;
			}
			memcpy(out->address, v, 18);
			has_addr = true;
		} else if (strcmp(key, "Paired") == 0) {
			if (strcmp(vsig, "b") != 0 || !dbus_read_bool(&r, &out->paired)) {
				bt_scrub(&rep, sizeof(rep));
				return -1;
			}
			has_paired = true;
		} else if (strcmp(key, "Bonded") == 0) {
			if (strcmp(vsig, "b") != 0 || !dbus_read_bool(&r, &out->bonded)) {
				bt_scrub(&rep, sizeof(rep));
				return -1;
			}
			has_bonded = true;
		} else if (strcmp(key, "Connected") == 0) {
			if (strcmp(vsig, "b") != 0 || !dbus_read_bool(&r, &out->connected)) {
				bt_scrub(&rep, sizeof(rep));
				return -1;
			}
			has_conn = true;
		} else if (strcmp(key, "Trusted") == 0) {
			if (strcmp(vsig, "b") != 0 || !dbus_read_bool(&r, &out->trusted)) {
				bt_scrub(&rep, sizeof(rep));
				return -1;
			}
			has_trust = true;
		} else if (strcmp(key, "Alias") == 0) {
			const char *v = NULL;
			if (strcmp(vsig, "s") != 0 || !dbus_read_str(&r, &v, NULL)) {
				bt_scrub(&rep, sizeof(rep));
				return -1;
			}
			snprintf(raw_alias, sizeof(raw_alias), "%s", v);
		} else if (strcmp(key, "Name") == 0) {
			const char *v = NULL;
			if (strcmp(vsig, "s") != 0 || !dbus_read_str(&r, &v, NULL)) {
				bt_scrub(&rep, sizeof(rep));
				return -1;
			}
			snprintf(raw_name, sizeof(raw_name), "%s", v);
		} else if (strcmp(key, "UUIDs") == 0) {
			size_t end = 0;
			bool ok = strcmp(vsig, "as") == 0 && dbus_read_array_begin(&r, 4, &end);
			while (ok && r.pos < end) {
				const char *v = NULL;
				ok = dbus_read_str(&r, &v, NULL) && r.pos <= end;
				if (ok && strcasecmp(v, AUDIO_SINK_UUID) == 0)
					out->audio_sink = true;
			}
			if (!ok) {
				bt_scrub(&rep, sizeof(rep));
				return -1;
			}
		} else {
			if (!dbus_skip_signature(&r, &vsig, 0) || *vsig != '\0') {
				bt_scrub(&rep, sizeof(rep));
				return -1;
			}
		}
	}
	bt_scrub(&rep, sizeof(rep));

	if (!has_adapter || !has_addr || !has_paired || !has_bonded || !has_conn || !has_trust)
		return -1;
	if (strcmp(out->adapter, ADAPTER_PATH) != 0 || strcmp(out->address, ctx->address) != 0)
		return -1;
	bt_sanitize_name(raw_alias[0] ? raw_alias : raw_name, ctx->address,
			 out->name, sizeof(out->name));
	out->exists = true;
	out->valid = true;
	return 1;
}

/* Properties.Set of one boolean (is_bool) or uint32 property. */
static bool bus_set_prop(struct pair_ctx *ctx, const char *path, const char *iface,
			 const char *prop, bool is_bool, uint32_t val)
{
	struct dbus_writer w;
	size_t fl = 0, bs = 0;
	dbus_build_method_call_begin(&w, 0, ctx->bluez_owner, path,
				     PROPS_IFACE, "Set", "ssv", &fl, &bs);
	dbus_write_str(&w, iface);
	dbus_write_str(&w, prop);
	if (is_bool)
		dbus_write_variant_bool(&w, val != 0);
	else
		dbus_write_variant_u32(&w, val);
	return bus_call(ctx, &w, fl, bs, 3000, NULL, 0);
}

static bool bus_set_prop_bool(struct pair_ctx *ctx, const char *path, const char *iface,
			      const char *prop, bool val)
{
	return bus_set_prop(ctx, path, iface, prop, true, val);
}

static bool bus_set_prop_u32(struct pair_ctx *ctx, const char *path, const char *iface,
			     const char *prop, uint32_t val)
{
	return bus_set_prop(ctx, path, iface, prop, false, val);
}

/* An Adapter1 method without arguments (StartDiscovery, StopDiscovery). */
static bool bus_adapter_call(struct pair_ctx *ctx, const char *member, int timeout_ms,
			     char *err, size_t err_cap)
{
	struct dbus_writer w;
	size_t fl = 0, bs = 0;
	dbus_build_method_call_begin(&w, 0, ctx->bluez_owner, ADAPTER_PATH,
				     ADAPTER_IFACE, member, "", &fl, &bs);
	return bus_call(ctx, &w, fl, bs, timeout_ms, err, err_cap);
}

/* Discovery for the selected address only, on both transports: BlueZ's Pattern is a
 * prefix of the address (or name), so the whole address leaves just that peer. Best
 * effort; an unfiltered discovery finds the peer too. */
static void bus_filter_discovery(struct pair_ctx *ctx)
{
	struct dbus_writer w;
	size_t fl = 0, bs = 0, start = 0;
	dbus_build_method_call_begin(&w, 0, ctx->bluez_owner, ADAPTER_PATH,
				     ADAPTER_IFACE, "SetDiscoveryFilter", "a{sv}", &fl, &bs);
	size_t len_pos = dbus_write_array_begin(&w, 8, &start);
	dbus_write_align(&w, 8);
	dbus_write_str(&w, "Transport");
	dbus_write_variant_str(&w, "auto");
	dbus_write_align(&w, 8);
	dbus_write_str(&w, "Pattern");
	dbus_write_variant_str(&w, ctx->address);
	dbus_write_array_end(&w, len_pos, start);
	bus_call(ctx, &w, fl, bs, 3000, NULL, 0);
}

static void bus_stop_discovery(struct pair_ctx *ctx)
{
	if (!ctx->discovering)
		return;
	ctx->discovering = false;
	if (!ctx->daemon_lost && ctx->bus.fd >= 0 && !ctx->bus.protocol_error)
		bus_adapter_call(ctx, "StopDiscovery", 2000, NULL, 0);
}

static bool bus_register_agent(struct pair_ctx *ctx)
{
	struct dbus_writer w;
	struct dbus_msg rep;
	size_t fl = 0, bs = 0;
	/* RegisterAgent ONLY — NEVER RequestDefaultAgent. */
	dbus_build_method_call_begin(&w, 0, ctx->bluez_owner, "/org/bluez",
				     AGENT_MGR_IF, "RegisterAgent", "os", &fl, &bs);
	dbus_write_objpath(&w, ctx->agent_path);
	dbus_write_str(&w, "KeyboardDisplay");
	if (!dbus_build_finish(&w, fl, bs) ||
	    dbus_conn_call_sync(&ctx->bus, &w, 3000, &rep,
				ctx->deferred, &ctx->deferred_count, DEFERRED_MAX) < 0)
		return false;
	bool ok = (rep.type == DBUS_TYPE_METHOD_RETURN);
	bt_scrub(&rep, sizeof(rep));
	if (ok)
		ctx->agent_registered = true;
	return ok;
}

static void bus_unregister_agent(struct pair_ctx *ctx)
{
	if (!ctx->agent_registered || ctx->daemon_lost || ctx->bus.fd < 0 || ctx->bus.protocol_error)
		return;
	struct dbus_writer w;
	struct dbus_msg rep;
	size_t fl = 0, bs = 0;
	dbus_build_method_call_begin(&w, 0, ctx->bluez_owner, "/org/bluez",
				     AGENT_MGR_IF, "UnregisterAgent", "o", &fl, &bs);
	dbus_write_objpath(&w, ctx->agent_path);
	if (dbus_build_finish(&w, fl, bs)) {
		dbus_conn_call_sync(&ctx->bus, &w, 2000, &rep, NULL, NULL, 0);
		bt_scrub(&rep, sizeof(rep));
	}
	ctx->agent_registered = false;
}

static bool bus_start_pair_async(struct pair_ctx *ctx)
{
	struct dbus_writer w;
	size_t fl = 0, bs = 0;
	dbus_build_method_call_begin(&w, 0, ctx->bluez_owner, ctx->device_path,
				     DEVICE_IFACE, "Pair", "", &fl, &bs);
	if (!dbus_build_finish(&w, fl, bs))
		return false;
	if (dbus_conn_send(&ctx->bus, &w, 3000, &ctx->pair_serial) < 0)
		return false;
	ctx->pair_in_flight = true;
	ctx->pair_deadline = now_ms() + ctx->pair_timeout_ms;
	if (ctx->op_deadline && ctx->op_deadline < ctx->pair_deadline)
		ctx->pair_deadline = ctx->op_deadline;
	return true;
}

static void bus_send_cancel_pairing_async(struct pair_ctx *ctx)
{
	if (!ctx->pair_in_flight || ctx->cancel_pairing_sent || ctx->daemon_lost ||
	    ctx->bus.fd < 0 || ctx->bus.protocol_error)
		return;
	struct dbus_writer w;
	size_t fl = 0, bs = 0;
	dbus_build_method_call_begin(&w, 0, ctx->bluez_owner, ctx->device_path,
				     DEVICE_IFACE, "CancelPairing", "", &fl, &bs);
	if (dbus_build_finish(&w, fl, bs))
		dbus_conn_send(&ctx->bus, &w, 2000, NULL);
	ctx->cancel_pairing_sent = true;
	long long cap = now_ms() + 3000;
	if (cap < ctx->pair_deadline)
		ctx->pair_deadline = cap;
}

/* Pair() leaves a headset with a bare link and no audio. Connect its A2DP sink, as stock does after a bond, and read
 * the device again into *dev (returns bus_read_device's result). A bare link is not reported as connected. */
static int connect_audio(struct pair_ctx *ctx, struct device_props *dev)
{
	if (!dev->bonded || !dev->trusted || !dev->audio_sink || ctx->cancel_reason != BT_CANCEL_NONE)
		return 1;
	struct dbus_writer w;
	size_t fl = 0, bs = 0;
	char err[64] = "";
	dbus_build_method_call_begin(&w, 0, ctx->bluez_owner, ctx->device_path,
				     DEVICE_IFACE, "ConnectProfile", "s", &fl, &bs);
	dbus_write_str(&w, AUDIO_SINK_UUID);
	bool audio = bus_call(ctx, &w, fl, bs, 10000, err, sizeof(err)) ||
		     strcmp(err, "org.bluez.Error.AlreadyConnected") == 0;
	int rc = bus_read_device(ctx, dev);
	if (!audio)
		dev->connected = false;
	return rc;
}

/* ---- Agent1 method handling ---- */

static const char agent_introspect_xml[] =
	"<!DOCTYPE node PUBLIC \"-//freedesktop//DTD D-BUS Object Introspection 1.0//EN\"\n"
	"\"http://www.freedesktop.org/standards/dbus/1.0/introspect.dtd\">\n"
	"<node>\n"
	"  <interface name=\"org.bluez.Agent1\">\n"
	"    <method name=\"Release\"/>\n"
	"    <method name=\"RequestPinCode\"><arg name=\"device\" type=\"o\" direction=\"in\"/>"
	"<arg name=\"pincode\" type=\"s\" direction=\"out\"/></method>\n"
	"    <method name=\"DisplayPinCode\"><arg name=\"device\" type=\"o\" direction=\"in\"/>"
	"<arg name=\"pincode\" type=\"s\" direction=\"in\"/></method>\n"
	"    <method name=\"RequestPasskey\"><arg name=\"device\" type=\"o\" direction=\"in\"/>"
	"<arg name=\"passkey\" type=\"u\" direction=\"out\"/></method>\n"
	"    <method name=\"DisplayPasskey\"><arg name=\"device\" type=\"o\" direction=\"in\"/>"
	"<arg name=\"passkey\" type=\"u\" direction=\"in\"/>"
	"<arg name=\"entered\" type=\"q\" direction=\"in\"/></method>\n"
	"    <method name=\"RequestConfirmation\"><arg name=\"device\" type=\"o\" direction=\"in\"/>"
	"<arg name=\"passkey\" type=\"u\" direction=\"in\"/></method>\n"
	"    <method name=\"RequestAuthorization\"><arg name=\"device\" type=\"o\" direction=\"in\"/></method>\n"
	"    <method name=\"AuthorizeService\"><arg name=\"device\" type=\"o\" direction=\"in\"/>"
	"<arg name=\"uuid\" type=\"s\" direction=\"in\"/></method>\n"
	"    <method name=\"Cancel\"/>\n"
	"  </interface>\n"
	"</node>\n";

static void clear_active_prompt(struct pair_ctx *ctx, bool notify_ui, enum bt_cancel_reason reason)
{
	if (ctx->pending_agent_serial != 0) {
		bus_reply_error(ctx, ctx->bluez_owner, ctx->pending_agent_serial, 0,
				"org.bluez.Error.Canceled", "Canceled");
		ctx->pending_agent_serial = 0;
	}
	if (notify_ui && ctx->active_req_id != 0)
		ui_send_prompt_cancel(ctx, ctx->active_req_id, reason);
	ctx->active_req_id = 0;
	ctx->active_prompt_kind = BT_PROMPT_NONE;
	ctx->prompt_deadline = 0;
	bt_scrub(ctx->active_display_code, sizeof(ctx->active_display_code));
}

static void dispatch_prompt_to_ui(struct pair_ctx *ctx, enum bt_prompt_kind kind,
				  const char *code, uint16_t entered, uint32_t dbus_serial,
				  uint8_t call_flags)
{
	/* Headless invocations have no keypad UI: never auto-approve! */
	if (ctx->ui_fd < 0) {
		if (dbus_serial != 0)
			bus_reply_error(ctx, ctx->bluez_owner, dbus_serial, call_flags,
					"org.bluez.Error.Rejected", "No keypad session");
		else
			bus_send_cancel_pairing_async(ctx);
		ctx->user_rejected = true;
		return;
	}

	/* DisplayPasskey keystroke updates for the same code update the existing req_id in place. */
	bool reuse_req = (kind == BT_PROMPT_DISPLAY_PASSKEY &&
			  ctx->active_prompt_kind == BT_PROMPT_DISPLAY_PASSKEY &&
			  ctx->active_req_id != 0 && code &&
			  strcmp(ctx->active_display_code, code) == 0);
	if (!reuse_req && ctx->active_req_id != 0)
		clear_active_prompt(ctx, true, BT_CANCEL_REMOTE);

	uint32_t req_id = reuse_req ? ctx->active_req_id : ++ctx->next_req_id;
	if (req_id == 0)
		req_id = ++ctx->next_req_id;

	ctx->active_req_id = req_id;
	ctx->active_prompt_kind = kind;
	ctx->pending_agent_serial = dbus_serial;
	ctx->prompt_deadline = now_ms() + ctx->prompt_timeout_ms;
	if (code)
		snprintf(ctx->active_display_code, sizeof(ctx->active_display_code), "%s", code);

	struct bt_pair_msg pm;
	bt_msg_init(&pm, BT_MSG_PROMPT, ctx->op_id, ctx->address);
	pm.req_id = req_id;
	pm.prompt_kind = (uint8_t)kind;
	pm.entered = entered;
	snprintf(pm.peer_name, sizeof(pm.peer_name), "%s", ctx->peer_name);
	if (code)
		snprintf(pm.secret, sizeof(pm.secret), "%s", code);

	if (!ui_send_msg(ctx, &pm)) {
		clear_active_prompt(ctx, false, BT_CANCEL_BACK);
		ctx->cancel_reason = BT_CANCEL_BACK;
		bus_send_cancel_pairing_async(ctx);
	}
}

static void handle_agent_call(struct pair_ctx *ctx, const struct dbus_msg *m)
{
	if (strcmp(m->path, ctx->agent_path) != 0) {
		bus_reply_error(ctx, m->sender, m->serial, m->flags,
				"org.freedesktop.DBus.Error.UnknownObject", "Unknown object");
		return;
	}
	if (strcmp(m->interface, INTROSPECT_IF) == 0 && strcmp(m->member, "Introspect") == 0) {
		if (!(m->flags & DBUS_FLAG_NO_REPLY_EXPECTED))
			bus_reply_str(ctx, m->sender, m->serial, agent_introspect_xml);
		return;
	}
	/* Reject any Agent1 invocation not originating from org.bluez's verified bus owner. */
	if (strcmp(m->sender, ctx->bluez_owner) != 0) {
		bus_reply_error(ctx, m->sender, m->serial, m->flags,
				"org.bluez.Error.Rejected", "Unauthorized sender");
		return;
	}
	if (strcmp(m->interface, AGENT_IFACE) != 0) {
		bus_reply_error(ctx, m->sender, m->serial, m->flags,
				"org.freedesktop.DBus.Error.UnknownMethod", "Unknown interface");
		return;
	}

	/* If a local cancel was already requested, immediately cancel late Agent1 calls. */
	if (ctx->cancel_reason != BT_CANCEL_NONE &&
	    strcmp(m->member, "Cancel") != 0 && strcmp(m->member, "Release") != 0) {
		bus_reply_error(ctx, m->sender, m->serial, m->flags,
				"org.bluez.Error.Canceled", "Canceled");
		return;
	}

	struct dbus_reader r;
	dbus_reader_init_body(&r, m);

	if (strcmp(m->member, "Release") == 0) {
		if (m->signature[0] != '\0') {
			bus_reply_error(ctx, m->sender, m->serial, m->flags,
					"org.bluez.Error.InvalidArguments", "Bad signature");
			return;
		}
		ctx->agent_registered = false;
		clear_active_prompt(ctx, true, BT_CANCEL_REMOTE);
		bus_reply_empty(ctx, m);
		return;
	}

	if (strcmp(m->member, "Cancel") == 0) {
		if (m->signature[0] != '\0') {
			bus_reply_error(ctx, m->sender, m->serial, m->flags,
					"org.bluez.Error.InvalidArguments", "Bad signature");
			return;
		}
		clear_active_prompt(ctx, true, BT_CANCEL_REMOTE);
		bus_reply_empty(ctx, m);
		return;
	}

	if (strcmp(m->member, "RequestConfirmation") == 0) {
		const char *dev = NULL;
		uint32_t passkey = 0;
		if (strcmp(m->signature, "ou") != 0 || !dbus_read_objpath(&r, &dev) ||
		    !dbus_read_u32(&r, &passkey) || passkey > 999999u) {
			bus_reply_error(ctx, m->sender, m->serial, m->flags,
					"org.bluez.Error.InvalidArguments", "Invalid arguments");
			return;
		}
		if (strcmp(dev, ctx->device_path) != 0) {
			bus_reply_error(ctx, m->sender, m->serial, m->flags,
					"org.bluez.Error.Rejected", "Wrong peer");
			return;
		}
		char code[8];
		snprintf(code, sizeof(code), "%06u", passkey);
		dispatch_prompt_to_ui(ctx, BT_PROMPT_CONFIRM_PASSKEY, code, 0,
				      (m->flags & DBUS_FLAG_NO_REPLY_EXPECTED) ? 0 : m->serial,
				      m->flags);
		bt_scrub(code, sizeof(code));
		return;
	}

	if (strcmp(m->member, "RequestAuthorization") == 0) {
		const char *dev = NULL;
		if (strcmp(m->signature, "o") != 0 || !dbus_read_objpath(&r, &dev)) {
			bus_reply_error(ctx, m->sender, m->serial, m->flags,
					"org.bluez.Error.InvalidArguments", "Invalid arguments");
			return;
		}
		if (strcmp(dev, ctx->device_path) != 0) {
			bus_reply_error(ctx, m->sender, m->serial, m->flags,
					"org.bluez.Error.Rejected", "Wrong peer");
			return;
		}
		dispatch_prompt_to_ui(ctx, BT_PROMPT_AUTHORIZE_PAIRING, NULL, 0,
				      (m->flags & DBUS_FLAG_NO_REPLY_EXPECTED) ? 0 : m->serial,
				      m->flags);
		return;
	}

	if (strcmp(m->member, "AuthorizeService") == 0) {
		const char *dev = NULL, *uuid = NULL;
		if (strcmp(m->signature, "os") != 0 || !dbus_read_objpath(&r, &dev) ||
		    !dbus_read_str(&r, &uuid, NULL) || !uuid[0] ||
		    !bt_valid_utf8_text(uuid, 64)) {
			bus_reply_error(ctx, m->sender, m->serial, m->flags,
					"org.bluez.Error.InvalidArguments", "Invalid arguments");
			return;
		}
		if (strcmp(dev, ctx->device_path) != 0) {
			bus_reply_error(ctx, m->sender, m->serial, m->flags,
					"org.bluez.Error.Rejected", "Wrong peer");
			return;
		}
		dispatch_prompt_to_ui(ctx, BT_PROMPT_AUTHORIZE_PAIRING, NULL, 0,
				      (m->flags & DBUS_FLAG_NO_REPLY_EXPECTED) ? 0 : m->serial,
				      m->flags);
		return;
	}

	if (strcmp(m->member, "RequestPasskey") == 0) {
		const char *dev = NULL;
		if (strcmp(m->signature, "o") != 0 || !dbus_read_objpath(&r, &dev)) {
			bus_reply_error(ctx, m->sender, m->serial, m->flags,
					"org.bluez.Error.InvalidArguments", "Invalid arguments");
			return;
		}
		if (strcmp(dev, ctx->device_path) != 0) {
			bus_reply_error(ctx, m->sender, m->serial, m->flags,
					"org.bluez.Error.Rejected", "Wrong peer");
			return;
		}
		dispatch_prompt_to_ui(ctx, BT_PROMPT_ENTER_PASSKEY, NULL, 0,
				      (m->flags & DBUS_FLAG_NO_REPLY_EXPECTED) ? 0 : m->serial,
				      m->flags);
		return;
	}

	if (strcmp(m->member, "RequestPinCode") == 0) {
		const char *dev = NULL;
		if (strcmp(m->signature, "o") != 0 || !dbus_read_objpath(&r, &dev)) {
			bus_reply_error(ctx, m->sender, m->serial, m->flags,
					"org.bluez.Error.InvalidArguments", "Invalid arguments");
			return;
		}
		if (strcmp(dev, ctx->device_path) != 0) {
			bus_reply_error(ctx, m->sender, m->serial, m->flags,
					"org.bluez.Error.Rejected", "Wrong peer");
			return;
		}
		dispatch_prompt_to_ui(ctx, BT_PROMPT_ENTER_PIN, NULL, 0,
				      (m->flags & DBUS_FLAG_NO_REPLY_EXPECTED) ? 0 : m->serial,
				      m->flags);
		return;
	}

	if (strcmp(m->member, "DisplayPasskey") == 0) {
		const char *dev = NULL;
		uint32_t passkey = 0;
		uint16_t entered = 0;
		if (strcmp(m->signature, "ouq") != 0 || !dbus_read_objpath(&r, &dev) ||
		    !dbus_read_u32(&r, &passkey) || !dbus_read_u16(&r, &entered) ||
		    passkey > 999999u) {
			bus_reply_error(ctx, m->sender, m->serial, m->flags,
					"org.bluez.Error.InvalidArguments", "Invalid arguments");
			return;
		}
		if (strcmp(dev, ctx->device_path) != 0) {
			bus_reply_error(ctx, m->sender, m->serial, m->flags,
					"org.bluez.Error.Rejected", "Wrong peer");
			return;
		}
		bus_reply_empty(ctx, m);
		char code[8];
		snprintf(code, sizeof(code), "%06u", passkey);
		dispatch_prompt_to_ui(ctx, BT_PROMPT_DISPLAY_PASSKEY, code, entered, 0, m->flags);
		bt_scrub(code, sizeof(code));
		return;
	}

	if (strcmp(m->member, "DisplayPinCode") == 0) {
		const char *dev = NULL, *pin = NULL;
		if (strcmp(m->signature, "os") != 0 || !dbus_read_objpath(&r, &dev) ||
		    !dbus_read_str(&r, &pin, NULL) || !bt_valid_pin(pin)) {
			bus_reply_error(ctx, m->sender, m->serial, m->flags,
					"org.bluez.Error.InvalidArguments", "Invalid arguments");
			return;
		}
		if (strcmp(dev, ctx->device_path) != 0) {
			bus_reply_error(ctx, m->sender, m->serial, m->flags,
					"org.bluez.Error.Rejected", "Wrong peer");
			return;
		}
		/* bluetoothd waits for DisplayPinCode's empty return before sending
		 * MGMT_OP_PIN_CODE_REPLY to the HCI controller while the user types
		 * the displayed PIN on the remote keyboard. */
		if (ctx->ui_fd < 0) {
			bus_reply_error(ctx, m->sender, m->serial, m->flags,
					"org.bluez.Error.Rejected", "No keypad session");
			bus_send_cancel_pairing_async(ctx);
			ctx->user_rejected = true;
			return;
		}
		bus_reply_empty(ctx, m);
		dispatch_prompt_to_ui(ctx, BT_PROMPT_DISPLAY_PIN, pin, 0, 0, m->flags);
		return;
	}

	bus_reply_error(ctx, m->sender, m->serial, m->flags,
			"org.freedesktop.DBus.Error.UnknownMethod", "Unknown method");
}

/* InterfacesAdded from the verified org.bluez owner that brings Device1 for the selected path. */
static bool is_selected_device_added(const struct pair_ctx *ctx, const struct dbus_msg *m)
{
	if (strcmp(m->interface, OBJMGR_IFACE) != 0 || strcmp(m->member, "InterfacesAdded") != 0 ||
	    strcmp(m->sender, ctx->bluez_owner) != 0 || strcmp(m->path, "/") != 0 ||
	    strcmp(m->signature, "oa{sa{sv}}") != 0)
		return false;
	struct dbus_reader r;
	dbus_reader_init_body(&r, m);
	const char *path = NULL;
	size_t end = 0;
	if (!dbus_read_objpath(&r, &path) || strcmp(path, ctx->device_path) != 0 ||
	    !dbus_read_array_begin(&r, 8, &end))
		return false;
	while (r.pos < end) {
		const char *iface = NULL, *props = "a{sv}";
		if (!dbus_read_align(&r, 8) || !dbus_read_str(&r, &iface, NULL))
			return false;
		if (strcmp(iface, DEVICE_IFACE) == 0)
			return true;
		if (!dbus_skip_signature(&r, &props, 0))
			return false;
	}
	return false;
}

static void handle_dbus_msg(struct pair_ctx *ctx, const struct dbus_msg *m)
{
	if (m->type == DBUS_TYPE_SIGNAL && is_selected_device_added(ctx, m)) {
		ctx->device_found = true;
		return;
	}
	if (m->type == DBUS_TYPE_SIGNAL &&
	    strcmp(m->interface, "org.freedesktop.DBus") == 0 &&
	    strcmp(m->member, "NameOwnerChanged") == 0 &&
	    strcmp(m->signature, "sss") == 0) {
		struct dbus_reader r;
		dbus_reader_init_body(&r, m);
		const char *name = NULL, *old_owner = NULL, *new_owner = NULL;
		if (dbus_read_str(&r, &name, NULL) &&
		    dbus_read_str(&r, &old_owner, NULL) &&
		    dbus_read_str(&r, &new_owner, NULL)) {
			if (strcmp(name, "org.bluez") == 0 &&
			    strcmp(old_owner, ctx->bluez_owner) == 0) {
				ctx->daemon_lost = true;
				ctx->agent_registered = false;
				ctx->pair_in_flight = false;
				ctx->pending_agent_serial = 0;
				clear_active_prompt(ctx, true, BT_CANCEL_DAEMON_RESTART);
				if (ctx->cancel_reason == BT_CANCEL_NONE)
					ctx->cancel_reason = BT_CANCEL_DAEMON_RESTART;
			}
		}
		return;
	}

	if ((m->type == DBUS_TYPE_METHOD_RETURN || m->type == DBUS_TYPE_ERROR) &&
	    ctx->pair_in_flight && m->reply_serial == ctx->pair_serial) {
		ctx->pair_in_flight = false;
		if (m->type == DBUS_TYPE_ERROR) {
			snprintf(ctx->pair_error, sizeof(ctx->pair_error), "%.63s", m->error_name);
			if (strcmp(m->error_name, "org.freedesktop.DBus.Error.ServiceUnknown") == 0 ||
			    (strcmp(m->error_name, "org.freedesktop.DBus.Error.NoReply") == 0 &&
			     ctx->daemon_lost)) {
				ctx->daemon_lost = true;
				ctx->agent_registered = false;
			}
		}
		clear_active_prompt(ctx, true, BT_CANCEL_NONE);
		return;
	}

	if (m->type == DBUS_TYPE_METHOD_CALL)
		handle_agent_call(ctx, m);
}

static void handle_ui_action(struct pair_ctx *ctx, struct bt_pair_msg *m)
{
	/* Discard wrong-op or wrong-peer messages completely without touching BlueZ. */
	if (m->type != BT_MSG_ACTION || m->op_id != ctx->op_id ||
	    strcmp(m->address, ctx->address) != 0)
		return;

	if (m->action == BT_ACTION_CANCEL_OP) {
		if (ctx->cancel_reason == BT_CANCEL_NONE)
			ctx->cancel_reason = (enum bt_cancel_reason)m->cancel_reason;
		clear_active_prompt(ctx, false, ctx->cancel_reason);
		bus_send_cancel_pairing_async(ctx);
		ui_send_ack(ctx, m->req_id, m->action_seq, BT_ACK_APPLIED);
		return;
	}

	/* Prompt-specific user decision: discard late/stale req_id without sending to BlueZ. */
	if (ctx->active_req_id == 0 || m->req_id != ctx->active_req_id) {
		ui_send_ack(ctx, m->req_id, m->action_seq, BT_ACK_STALE);
		return;
	}

	uint32_t dbus_serial = ctx->pending_agent_serial;
	enum bt_prompt_kind pkind = ctx->active_prompt_kind;

	switch (m->action) {
	case BT_ACTION_ACCEPT:
		if (pkind != BT_PROMPT_CONFIRM_PASSKEY && pkind != BT_PROMPT_AUTHORIZE_PAIRING) {
			ui_send_ack(ctx, m->req_id, m->action_seq, BT_ACK_INVALID);
			return;
		}
		ctx->pending_agent_serial = 0;
		clear_active_prompt(ctx, false, BT_CANCEL_NONE);
		if (dbus_serial != 0) {
			struct dbus_writer w;
			size_t fl = 0, bs = 0;
			dbus_build_method_return_begin(&w, ctx->bluez_owner, dbus_serial,
						       "", &fl, &bs);
			if (dbus_build_finish(&w, fl, bs))
				dbus_conn_send(&ctx->bus, &w, 2000, NULL);
		}
		ui_send_ack(ctx, m->req_id, m->action_seq, BT_ACK_APPLIED);
		return;

	case BT_ACTION_SUBMIT_PASSKEY: {
		if (pkind != BT_PROMPT_ENTER_PASSKEY || !bt_valid_digits(m->secret, BT_PASSKEY_LEN)) {
			ui_send_ack(ctx, m->req_id, m->action_seq, BT_ACK_INVALID);
			return;
		}
		uint32_t pk = 0;
		for (size_t i = 0; i < BT_PASSKEY_LEN; i++)
			pk = pk * 10u + (uint32_t)(m->secret[i] - '0');
		ctx->pending_agent_serial = 0;
		clear_active_prompt(ctx, false, BT_CANCEL_NONE);
		if (dbus_serial != 0)
			bus_reply_u32(ctx, ctx->bluez_owner, dbus_serial, pk);
		pk = 0;
		ui_send_ack(ctx, m->req_id, m->action_seq, BT_ACK_APPLIED);
		return;
	}

	case BT_ACTION_SUBMIT_PIN:
		if (pkind != BT_PROMPT_ENTER_PIN || !bt_valid_pin(m->secret)) {
			ui_send_ack(ctx, m->req_id, m->action_seq, BT_ACK_INVALID);
			return;
		}
		ctx->pending_agent_serial = 0;
		clear_active_prompt(ctx, false, BT_CANCEL_NONE);
		if (dbus_serial != 0)
			bus_reply_str(ctx, ctx->bluez_owner, dbus_serial, m->secret);
		ui_send_ack(ctx, m->req_id, m->action_seq, BT_ACK_APPLIED);
		return;

	case BT_ACTION_REJECT:
		ctx->user_rejected = true;
		ctx->pending_agent_serial = 0;
		clear_active_prompt(ctx, false, BT_CANCEL_NONE);
		if (dbus_serial != 0)
			bus_reply_error(ctx, ctx->bluez_owner, dbus_serial, 0,
					"org.bluez.Error.Rejected", "Rejected");
		else
			bus_send_cancel_pairing_async(ctx);
		ui_send_ack(ctx, m->req_id, m->action_seq, BT_ACK_APPLIED);
		return;

	default:
		ui_send_ack(ctx, m->req_id, m->action_seq, BT_ACK_INVALID);
		return;
	}
}

/* The GUI closed its end (or it failed): cancel the pairing, or the search for the peer. */
static void ui_lost(struct pair_ctx *ctx)
{
	close(ctx->ui_fd);
	ctx->ui_fd = -1;
	if (!ctx->pair_in_flight && !ctx->discovering)
		return;
	if (ctx->cancel_reason == BT_CANCEL_NONE)
		ctx->cancel_reason = BT_CANCEL_BACK;
	clear_active_prompt(ctx, false, ctx->cancel_reason);
	bus_send_cancel_pairing_async(ctx);
}

static void pump_ui_socket(struct pair_ctx *ctx)
{
	if (ctx->ui_fd < 0)
		return;
	for (unsigned i = 0; i < 16; i++) {
		struct bt_pair_msg msg;
		ssize_t n = recv(ctx->ui_fd, &msg, sizeof(msg), MSG_DONTWAIT | MSG_TRUNC);
		if (n < 0 && errno == EINTR)
			continue;
		if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) {
			bt_scrub(&msg, sizeof(msg));
			return;
		}
		if (n <= 0) {
			bt_scrub(&msg, sizeof(msg));
			ui_lost(ctx);
			return;
		}
		if ((size_t)n == sizeof(msg) && bt_msg_validate(&msg, (size_t)n))
			handle_ui_action(ctx, &msg);
		bt_scrub(&msg, sizeof(msg));
	}
}

static enum bt_pair_outcome classify_outcome(const struct pair_ctx *ctx,
					     bool available, const struct device_props *dev)
{
	if (!available)
		return BT_OUTCOME_UNAVAILABLE;
	if (dev->bonded) {
		if (!dev->trusted)
			return BT_OUTCOME_PAIRED_UNTRUSTED;
		return dev->connected ? BT_OUTCOME_CONNECTED : BT_OUTCOME_PAIRED;
	}
	if (ctx->cancel_reason != BT_CANCEL_NONE && ctx->cancel_reason != BT_CANCEL_TIMEOUT)
		return BT_OUTCOME_CANCELLED;
	/* MGMT_STATUS_CONNECT_FAILED (page timeout): stock's REMOTE_DEVICE_DOWN. */
	if (strcmp(ctx->pair_error, "org.bluez.Error.ConnectionAttemptFailed") == 0)
		return BT_OUTCOME_UNREACHABLE;
	if (ctx->user_rejected ||
	    strcmp(ctx->pair_error, "org.bluez.Error.AuthenticationRejected") == 0 ||
	    strcmp(ctx->pair_error, "org.bluez.Error.Rejected") == 0)
		return BT_OUTCOME_REJECTED;
	if (ctx->timed_out || ctx->cancel_reason == BT_CANCEL_TIMEOUT ||
	    strcmp(ctx->pair_error, "org.bluez.Error.AuthenticationTimeout") == 0 ||
	    strcmp(ctx->pair_error, "org.freedesktop.DBus.Error.NoReply") == 0 ||
	    strcmp(ctx->pair_error, "org.freedesktop.DBus.Error.Timeout") == 0)
		return BT_OUTCOME_TIMED_OUT;
	if (strcmp(ctx->pair_error, "org.bluez.Error.AuthenticationCanceled") == 0 ||
	    strcmp(ctx->pair_error, "org.bluez.Error.Canceled") == 0)
		return BT_OUTCOME_CANCELLED;
	if (strcmp(ctx->pair_error, "org.bluez.Error.InProgress") == 0 ||
	    strcmp(ctx->pair_error, "org.bluez.Error.Busy") == 0)
		return BT_OUTCOME_BUSY;
	if (dev->paired || dev->connected)
		return BT_OUTCOME_NOT_SAVED;
	return BT_OUTCOME_FAILED;
}

static void emit_final_result(struct pair_ctx *ctx, bool available,
			      const struct device_props *dev,
			      enum bt_pair_outcome forced_outcome)
{
	struct bt_pair_msg res;
	bt_msg_init(&res, BT_MSG_RESULT, ctx->op_id, ctx->address);
	res.available = available ? 1 : 0;
	if (available && dev && dev->exists) {
		res.paired = dev->paired ? 1 : 0;
		res.bonded = dev->bonded ? 1 : 0;
		res.connected = dev->connected ? 1 : 0;
		res.trusted = dev->trusted ? 1 : 0;
	}
	enum bt_pair_outcome outcome = forced_outcome != BT_OUTCOME_NONE
		? forced_outcome
		: classify_outcome(ctx, available, dev);
	res.outcome = (uint8_t)outcome;

	enum bt_cancel_reason creason = ctx->cancel_reason;
	if (outcome == BT_OUTCOME_CANCELLED && creason == BT_CANCEL_NONE)
		creason = BT_CANCEL_REMOTE;
	if (outcome == BT_OUTCOME_TIMED_OUT && creason == BT_CANCEL_NONE)
		creason = BT_CANCEL_TIMEOUT;
	if (outcome == BT_OUTCOME_PAIRED || outcome == BT_OUTCOME_CONNECTED ||
	    outcome == BT_OUTCOME_PAIRED_UNTRUSTED)
		creason = BT_CANCEL_NONE;
	res.cancel_reason = (uint8_t)creason;

	if (ctx->pair_error[0] && bt_valid_utf8_text(ctx->pair_error, sizeof(res.bluez_error)))
		snprintf(res.bluez_error, sizeof(res.bluez_error), "%s", ctx->pair_error);

	if (ctx->report_fd >= 0)
		write_typed_props_fd(ctx->report_fd, &res);
	if (ctx->print_props)
		write_typed_props_fd(STDOUT_FILENO, &res);
	ui_send_msg(ctx, &res);
}

/* Still waiting on BlueZ: a Pair() reply, or the selected device's object during a search. */
static bool loop_waiting(const struct pair_ctx *ctx)
{
	if (ctx->daemon_lost || ctx->bus.protocol_error)
		return false;
	if (ctx->pair_in_flight)
		return true;
	return ctx->discovering && !ctx->device_found && ctx->cancel_reason == BT_CANCEL_NONE;
}

static void mark_daemon_lost(struct pair_ctx *ctx)
{
	ctx->daemon_lost = true;
	ctx->agent_registered = false;
	clear_active_prompt(ctx, true, BT_CANCEL_DAEMON_RESTART);
}

/* Handles what arrived during synchronous calls, in order: signals always (daemon loss must
 * not be lost), calls and replies only while still waiting. */
static void drain_deferred(struct pair_ctx *ctx)
{
	for (size_t i = 0; i < ctx->deferred_count; i++) {
		if (ctx->deferred[i].type == DBUS_TYPE_SIGNAL || loop_waiting(ctx))
			handle_dbus_msg(ctx, &ctx->deferred[i]);
		bt_scrub(&ctx->deferred[i], sizeof(ctx->deferred[i]));
	}
	ctx->deferred_count = 0;
}

/* The single-threaded poll() loop: bus, GUI socket and signals, until loop_waiting() ends,
 * a deadline passes, or the operation is cancelled. */
static void run_loop(struct pair_ctx *ctx)
{
	while (loop_waiting(ctx)) {
		/* Drain any already-buffered D-Bus frames before sleeping in poll(). */
		bool drained = false;
		for (;;) {
			struct dbus_msg dm;
			int prc = dbus_conn_pop_msg(&ctx->bus, &dm);
			if (prc < 0) {
				ctx->pair_in_flight = false;
				mark_daemon_lost(ctx);
				bt_scrub(&dm, sizeof(dm));
				break;
			}
			if (prc == 0)
				break;
			drained = true;
			handle_dbus_msg(ctx, &dm);
			bt_scrub(&dm, sizeof(dm));
			if (!loop_waiting(ctx))
				break;
		}
		if (!loop_waiting(ctx))
			break;
		if (drained)
			continue;

		pump_ui_socket(ctx);
		if (!loop_waiting(ctx))
			break;

		long long t = now_ms();
		long long next_due;
		if (ctx->pair_in_flight) {
			if (ctx->prompt_deadline > 0 && t >= ctx->prompt_deadline) {
				ctx->timed_out = true;
				if (ctx->cancel_reason == BT_CANCEL_NONE)
					ctx->cancel_reason = BT_CANCEL_TIMEOUT;
				clear_active_prompt(ctx, true, BT_CANCEL_TIMEOUT);
				bus_send_cancel_pairing_async(ctx);
			}
			if (t >= ctx->pair_deadline) {
				ctx->timed_out = true;
				if (ctx->cancel_reason == BT_CANCEL_NONE)
					ctx->cancel_reason = BT_CANCEL_TIMEOUT;
				clear_active_prompt(ctx, true, BT_CANCEL_TIMEOUT);
				bus_send_cancel_pairing_async(ctx);
				break;
			}
			next_due = ctx->pair_deadline;
			if (ctx->prompt_deadline > 0 && ctx->prompt_deadline < next_due)
				next_due = ctx->prompt_deadline;
		} else {
			if (t >= ctx->discover_deadline)
				break;
			next_due = ctx->discover_deadline;
		}
		int wait_ms = (int)(next_due - t);
		if (wait_ms < 0) wait_ms = 0;
		if (wait_ms > 5000) wait_ms = 5000;

		struct pollfd pfds[3];
		nfds_t npfds = 0;
		int bus_idx = (int)npfds;
		pfds[npfds++] = (struct pollfd){ .fd = ctx->bus.fd, .events = POLLIN };
		int ui_idx = -1;
		if (ctx->ui_fd >= 0) {
			ui_idx = (int)npfds;
			pfds[npfds++] = (struct pollfd){ .fd = ctx->ui_fd, .events = POLLIN };
		}
		int sig_idx = -1;
		if (sig_pipe[0] >= 0) {
			sig_idx = (int)npfds;
			pfds[npfds++] = (struct pollfd){ .fd = sig_pipe[0], .events = POLLIN };
		}

		/* EINTR: the signal pipe below says why. */
		if (poll(pfds, npfds, wait_ms) < 0 && errno != EINTR)
			continue;
		if (sig_idx >= 0 && (pfds[sig_idx].revents & POLLIN)) {
			uint8_t sbuf[16];
			while (read(sig_pipe[0], sbuf, sizeof(sbuf)) > 0) {}
			if (ctx->cancel_reason == BT_CANCEL_NONE)
				ctx->cancel_reason = BT_CANCEL_BACK;
			clear_active_prompt(ctx, true, ctx->cancel_reason);
			bus_send_cancel_pairing_async(ctx);
			break;
		}
		if (ui_idx >= 0 && (pfds[ui_idx].revents & (POLLIN | POLLHUP | POLLERR)))
			pump_ui_socket(ctx);
		if ((pfds[bus_idx].revents & (POLLIN | POLLHUP | POLLERR)) &&
		    dbus_conn_pump_rx(&ctx->bus) < 0) {
			mark_daemon_lost(ctx);
			break;
		}
	}
}

/* Looks for the selected address again: discovery filtered to it, bounded by
 * discover_timeout_ms (and the operation's deadline), ended by InterfacesAdded for its
 * object, by cancellation or by daemon loss. Discovery is always stopped again. Returns
 * BT_OUTCOME_NONE once the object is back, otherwise the outcome to report. */
static enum bt_pair_outcome rediscover_device(struct pair_ctx *ctx)
{
	long long left = ctx->op_deadline - now_ms();
	if (ctx->daemon_lost || ctx->bus.protocol_error)
		return BT_OUTCOME_UNAVAILABLE;
	if (left <= 0)
		return BT_OUTCOME_UNREACHABLE;
	ctx->device_found = false;
	bus_filter_discovery(ctx);
	if (!bus_adapter_call(ctx, "StartDiscovery", 3000, ctx->pair_error, sizeof(ctx->pair_error)))
		return ctx->bus.protocol_error ? BT_OUTCOME_UNAVAILABLE : BT_OUTCOME_FAILED;
	ctx->discovering = true;
	ctx->discover_deadline = now_ms() + (left < ctx->discover_timeout_ms ? left : ctx->discover_timeout_ms);
	drain_deferred(ctx);
	run_loop(ctx);
	bus_stop_discovery(ctx);
	if (ctx->daemon_lost || ctx->bus.protocol_error)
		return BT_OUTCOME_UNAVAILABLE;
	if (ctx->cancel_reason != BT_CANCEL_NONE)
		return BT_OUTCOME_CANCELLED;
	return ctx->device_found ? BT_OUTCOME_NONE : BT_OUTCOME_UNREACHABLE;
}

/* Bonding needs Adapter1.Pairable: open a 30 s window when it is off, remembering what to
 * restore. On failure the adapter is put back and false is returned. */
static bool ensure_pairable(struct pair_ctx *ctx)
{
	struct adapter_props a;
	if (!bus_read_adapter(ctx, &a) || !a.powered)
		return false;
	if (a.pairable)
		return true;
	if (!ctx->restore_pairable)
		ctx->saved_pairable_timeout = a.pairable_timeout;
	if (bus_set_prop_u32(ctx, ADAPTER_PATH, ADAPTER_IFACE, "PairableTimeout", 30) &&
	    bus_set_prop_bool(ctx, ADAPTER_PATH, ADAPTER_IFACE, "Pairable", true)) {
		ctx->restore_pairable = true;
		return true;
	}
	bus_set_prop_bool(ctx, ADAPTER_PATH, ADAPTER_IFACE, "Pairable", false);
	bus_set_prop_u32(ctx, ADAPTER_PATH, ADAPTER_IFACE, "PairableTimeout", ctx->saved_pairable_timeout);
	ctx->restore_pairable = false;
	return false;
}

/* TemporaryTimeout can also strike between the look and the page: Pair() then fails before
 * any prompt and the object is gone. That case earns one more search. */
static bool pair_target_vanished(struct pair_ctx *ctx)
{
	if (ctx->retried || ctx->pair_in_flight || !ctx->pair_error[0] || ctx->next_req_id != 0 ||
	    ctx->user_rejected || ctx->timed_out || ctx->cancel_reason != BT_CANCEL_NONE ||
	    ctx->daemon_lost || ctx->bus.protocol_error)
		return false;
	struct device_props probe;
	return bus_read_device(ctx, &probe) == 0;
}

static bool read_start_from_ui(struct pair_ctx *ctx)
{
	long long deadline = now_ms() + 5000;
	for (;;) {
		struct bt_pair_msg m;
		ssize_t n = recv(ctx->ui_fd, &m, sizeof(m), MSG_DONTWAIT | MSG_TRUNC);
		if (n == (ssize_t)sizeof(m) && bt_msg_validate(&m, (size_t)n) &&
		    m.type == BT_MSG_START) {
			ctx->op_id = m.op_id;
			memcpy(ctx->address, m.address, 18);
			bt_scrub(&m, sizeof(m));
			return true;
		}
		bt_scrub(&m, sizeof(m));
		if (n >= 0)
			return false;
		if (errno == EINTR)
			continue;
		if (errno != EAGAIN && errno != EWOULDBLOCK)
			return false;
		long long rem = deadline - now_ms();
		if (rem <= 0)
			return false;
		struct pollfd pfd = { .fd = ctx->ui_fd, .events = POLLIN };
		if (poll(&pfd, 1, (int)rem) <= 0)
			return false;
	}
}

static bool acquire_operation_lock(struct pair_ctx *ctx)
{
	const char *lock_path = getenv("FLIP_BT_LOCK_PATH");
	if (!lock_path || !lock_path[0])
		lock_path = "/run/lock/flip-bt-operation.lock";
	int fd = open(lock_path, O_RDONLY | O_CREAT | O_NOFOLLOW | O_CLOEXEC, 0600);
	if (fd < 0)
		return false;
	if (flock(fd, LOCK_EX | LOCK_NB) < 0) {
		close(fd);
		return false;
	}
	ctx->lock_fd = fd;
	return true;
}

int main(int argc, char **argv)
{
	signal(SIGPIPE, SIG_IGN);
	struct pair_ctx ctx;
	memset(&ctx, 0, sizeof(ctx));
	ctx.ui_fd = -1;
	ctx.lock_fd = -1;
	ctx.report_fd = -1;
	ctx.bus.fd = -1;
	ctx.prompt_timeout_ms = env_ms("FLIP_BT_PROMPT_TIMEOUT_MS", 55000, 100, 60000);
	ctx.pair_timeout_ms = env_ms("FLIP_BT_PAIR_TIMEOUT_MS", 65000, 200, 120000);
	/* Stock Android's inquiry lasts about 12 s (10.24 s inquiry plus name requests). */
	ctx.discover_timeout_ms = env_ms("FLIP_BT_DISCOVERY_TIMEOUT_MS", 12000, 100, 30000);

	const char *bus_arg = NULL;
	const char *ui_sock_path = NULL;

	const char *env_fd = getenv("FLIP_BT_PAIR_FD");
	if (env_fd && env_fd[0]) {
		char *end = NULL;
		long v = strtol(env_fd, &end, 10);
		if (end == env_fd || *end != '\0' || v < 3 || v > 1024)
			return 2;
		ctx.ui_fd = (int)v;
	}

	for (int i = 1; i < argc; i++) {
		if (strcmp(argv[i], "--ui-fd") == 0 && i + 1 < argc) {
			char *end = NULL;
			long v = strtol(argv[++i], &end, 10);
			if (end == argv[i] || *end != '\0' || v < 3 || v > 1024)
				return 2;
			ctx.ui_fd = (int)v;
		} else if (strcmp(argv[i], "--ui-sock") == 0 && i + 1 < argc) {
			ui_sock_path = argv[++i];
		} else if (strcmp(argv[i], "--op-id") == 0 && i + 1 < argc) {
			char *end = NULL;
			unsigned long long v = strtoull(argv[++i], &end, 10);
			if (end == argv[i] || *end != '\0' || v == 0)
				return 2;
			ctx.op_id = (uint64_t)v;
		} else if (strcmp(argv[i], "--address") == 0 && i + 1 < argc) {
			const char *a = argv[++i];
			if (!bt_valid_address(a))
				return 2;
			memcpy(ctx.address, a, 18);
		} else if (strcmp(argv[i], "--bus") == 0 && i + 1 < argc) {
			bus_arg = argv[++i];
		} else if (strcmp(argv[i], "--report-fd") == 0 && i + 1 < argc) {
			char *end = NULL;
			long v = strtol(argv[++i], &end, 10);
			if (end == argv[i] || *end != '\0' || v < 1 || v > 1024)
				return 2;
			ctx.report_fd = (int)v;
		} else if (strcmp(argv[i], "--print-props") == 0) {
			ctx.print_props = true;
		} else {
			return 2;
		}
	}

	if (ui_sock_path) {
		ctx.ui_fd = connect_ui_sock_path(ui_sock_path);
		if (ctx.ui_fd < 0) {
			if (ctx.op_id != 0 && bt_valid_address(ctx.address))
				emit_final_result(&ctx, false, NULL, BT_OUTCOME_UNAVAILABLE);
			return 1;
		}
	} else if (ctx.ui_fd >= 0) {
		int st_type = 0;
		socklen_t slen = sizeof(st_type);
		if (getsockopt(ctx.ui_fd, SOL_SOCKET, SO_TYPE, &st_type, &slen) < 0 ||
		    st_type != SOCK_SEQPACKET || !verify_peer_uid(ctx.ui_fd)) {
			close(ctx.ui_fd);
			return 2;
		}
		fcntl(ctx.ui_fd, F_SETFL, O_NONBLOCK);
	}

	if (ctx.op_id == 0 || !bt_valid_address(ctx.address)) {
		if (ctx.ui_fd < 0 || !read_start_from_ui(&ctx)) {
			if (ctx.ui_fd >= 0) close(ctx.ui_fd);
			return 2;
		}
	}

	if (pipe2(sig_pipe, O_CLOEXEC | O_NONBLOCK) == 0) {
		struct sigaction sa;
		memset(&sa, 0, sizeof(sa));
		sa.sa_handler = on_signal;
		sigemptyset(&sa.sa_mask);
		sigaction(SIGINT, &sa, NULL);
		sigaction(SIGTERM, &sa, NULL);
		sigaction(SIGHUP, &sa, NULL);
	}

	/* Compute canonical BlueZ Device1 object path and unique private Agent1 path. */
	char addr_underscored[18];
	memcpy(addr_underscored, ctx.address, 18);
	for (unsigned i = 0; i < 17; i++) {
		if (addr_underscored[i] == ':')
			addr_underscored[i] = '_';
	}
	snprintf(ctx.device_path, sizeof(ctx.device_path),
		 "%s/dev_%s", ADAPTER_PATH, addr_underscored);
	snprintf(ctx.agent_path, sizeof(ctx.agent_path),
		 "/org/flip/bt/pair_agent_%ld_%" PRIu64,
		 (long)getpid(), ctx.op_id);

	struct device_props dev;
	memset(&dev, 0, sizeof(dev));
	enum bt_pair_outcome forced = BT_OUTCOME_NONE;

	if (!acquire_operation_lock(&ctx)) {
		emit_final_result(&ctx, false, NULL, BT_OUTCOME_BUSY);
		goto out_clean;
	}

	if (dbus_conn_open(&ctx.bus, bus_arg, 4000) < 0 ||
	    !bus_watch_and_resolve_bluez(&ctx)) {
		emit_final_result(&ctx, false, NULL, BT_OUTCOME_UNAVAILABLE);
		goto out_clean;
	}

	struct adapter_props adapter;
	if (!bus_read_adapter(&ctx, &adapter) || !adapter.powered) {
		emit_final_result(&ctx, false, NULL, BT_OUTCOME_UNAVAILABLE);
		goto out_clean;
	}
	/* Searching for the peer and pairing with it share one bound (flip-bt-peers allows for it). */
	ctx.op_deadline = now_ms() + ctx.discover_timeout_ms + ctx.pair_timeout_ms;

	int dev_rc = bus_read_device(&ctx, &dev);
	if (dev_rc == 0) {
		/* Found by a scan, then dropped by BlueZ: look for it again (stock keeps it pairable). */
		enum bt_pair_outcome why = rediscover_device(&ctx);
		if (why == BT_OUTCOME_NONE) {
			dev_rc = bus_read_device(&ctx, &dev);
			if (dev_rc == 0)
				why = BT_OUTCOME_UNREACHABLE;
		}
		if (why != BT_OUTCOME_NONE) {
			emit_final_result(&ctx, why != BT_OUTCOME_UNAVAILABLE, &dev, why);
			goto out_clean;
		}
	}
	if (dev_rc < 0) {
		emit_final_result(&ctx, false, NULL, BT_OUTCOME_UNAVAILABLE);
		goto out_clean;
	}

	snprintf(ctx.peer_name, sizeof(ctx.peer_name), "%s", dev.name);
	ctx.initial_trusted = dev.trusted;

	if (dev.bonded) {
		if (!dev.trusted)
			bus_set_prop_bool(&ctx, ctx.device_path, DEVICE_IFACE, "Trusted", true);
		dev_rc = bus_read_device(&ctx, &dev);
		if (dev_rc == 1)
			dev_rc = connect_audio(&ctx, &dev);
		emit_final_result(&ctx, dev_rc == 1, &dev, BT_OUTCOME_NONE);
		goto out_clean;
	}

	if (!bus_register_agent(&ctx)) {
		emit_final_result(&ctx, false, NULL, BT_OUTCOME_UNAVAILABLE);
		goto out_clean;
	}

	for (;;) {
		if (!ensure_pairable(&ctx)) {
			bus_unregister_agent(&ctx);
			emit_final_result(&ctx, false, NULL, BT_OUTCOME_UNAVAILABLE);
			goto out_clean;
		}
		if (!bus_start_pair_async(&ctx)) {
			emit_final_result(&ctx, false, NULL, BT_OUTCOME_UNAVAILABLE);
			goto out_teardown;
		}
		/* Process any signals/messages queued during synchronous setup calls. */
		drain_deferred(&ctx);
		/* Single-threaded poll() loop while Device1.Pair() is in flight. */
		run_loop(&ctx);
		if (!pair_target_vanished(&ctx))
			break;
		ctx.retried = true;
		ctx.pair_error[0] = '\0';
		ctx.cancel_pairing_sent = false;
		forced = rediscover_device(&ctx);
		if (forced != BT_OUTCOME_NONE)
			break;
	}

out_teardown:
	clear_active_prompt(&ctx, true, ctx.cancel_reason);
	if (ctx.pair_in_flight && !ctx.daemon_lost)
		bus_send_cancel_pairing_async(&ctx);
	if (ctx.restore_pairable && !ctx.daemon_lost && ctx.bus.fd >= 0 && !ctx.bus.protocol_error) {
		bus_set_prop_bool(&ctx, ADAPTER_PATH, ADAPTER_IFACE, "Pairable", false);
		bus_set_prop_u32(&ctx, ADAPTER_PATH, ADAPTER_IFACE, "PairableTimeout",
				 ctx.saved_pairable_timeout);
		ctx.restore_pairable = false;
	}
	bus_unregister_agent(&ctx);

	if (ctx.daemon_lost || ctx.bus.protocol_error) {
		emit_final_result(&ctx, false, NULL, BT_OUTCOME_UNAVAILABLE);
	} else {
		memset(&dev, 0, sizeof(dev));
		dev_rc = bus_read_device(&ctx, &dev);
		if (dev_rc == 1) {
			if (dev.bonded && !dev.trusted) {
				bus_set_prop_bool(&ctx, ctx.device_path, DEVICE_IFACE, "Trusted", true);
				dev_rc = bus_read_device(&ctx, &dev);
			} else if (!dev.bonded && dev.trusted && !ctx.initial_trusted) {
				bus_set_prop_bool(&ctx, ctx.device_path, DEVICE_IFACE, "Trusted", false);
				dev_rc = bus_read_device(&ctx, &dev);
			}
			if (dev_rc == 1)
				dev_rc = connect_audio(&ctx, &dev);
			emit_final_result(&ctx, dev_rc == 1, &dev, BT_OUTCOME_NONE);
		} else if (dev_rc == 0) {
			/* BlueZ may remove a temporary Device1 object after failed/cancelled pairing.
			 * Confirm Adapter1.Powered is still true to distinguish peer removal from daemon loss. */
			struct adapter_props post_ad;
			bool alive = bus_read_adapter(&ctx, &post_ad) && post_ad.powered;
			emit_final_result(&ctx, alive, &dev, forced);
		} else {
			emit_final_result(&ctx, false, NULL, BT_OUTCOME_UNAVAILABLE);
		}
	}

out_clean:
	dbus_conn_close(&ctx.bus);
	if (ctx.ui_fd >= 0)
		close(ctx.ui_fd);
	if (ctx.lock_fd >= 0)
		close(ctx.lock_fd);
	if (sig_pipe[0] >= 0) {
		close(sig_pipe[0]);
		close(sig_pipe[1]);
		sig_pipe[0] = sig_pipe[1] = -1;
	}
	bt_scrub(&ctx, sizeof(ctx));
	return 0;
}
