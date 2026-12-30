/* flip-bt-receive: files sent to the phone over Bluetooth (OBEX Object Push), each only after the person's yes.
 *
 * Runs BlueZ's obexd (its child, Object Push only: no browsing, no messages, no contacts) and is its Agent1. For every
 * file it asks the interface on SOCKET; on yes obexd writes a hidden file in Downloads, which gets its name there once
 * whole (flip-media received). No interface, no answer within obexd's 60 s, or no room: refused. One file at a time.
 *
 * One SOCK_SEQPACKET connection to the interface per file, text messages with tab-separated fields:
 *   ->  ask SIZE DEVICE NAME        <-  yes | no
 *   ->  got BYTES (as it arrives)   ->  saved PATH | failed
 * Either side closing ends it: here, the question is void (the sender left, or 60 s); there, no, or stop the transfer.
 *
 *   flip-bt-receive        runs until obexd or the bus goes (the service starts it again)
 *   flip-bt-receive send ADDRESS FILE...    the interface's Share > Bluetooth: files to a paired device, one after another,
 *                          through the service's obexd. Exit 0 once the interface shows it; the rest goes on behind:
 *   ->  send SIZE NAME (each file)  ->  got BYTES   ->  sent COUNT | failed        The interface closing stops it.
 * In Minimal mode (docs/ui/minimal-mode.md) only contact cards pass, either way: others are refused unasked, and one that
 * is not a card inside is not kept.
 * Host tests: FLIP_MINIMAL_MODE (the setting's file), FLIP_BT_BUS_ADDRESS, FLIP_BT_RECEIVE_SOCK, FLIP_MEDIA_ROOT, FLIP_OBEXD, FLIP_MEDIA_HELPER,
 * FLIP_BT_RECEIVE_SPARE. */
#define _GNU_SOURCE
#include "../bt-pairing-agent/dbus_wire.h"
#include "../bt-pairing-agent/bt_pair_proto.h"
#include "../../../build/tools/flip-person.h"
#include "../settings/flip_read_setting.h"
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#define OBEX "org.bluez.obex"
#define AGENT_PATH "/org/flip/bt/receive"
#define STAGED ".flip-bt-"
#define DEFERRED_MAX 8
#define SPARE_BYTES "33554432"           /* left free on the phone's storage after a file */

static struct dbus_conn bus;
static struct dbus_msg deferred[DEFERRED_MAX], reply, incoming;
static size_t deferred_count;
static char obex_owner[128], downloads[256];
static enum { IDLE, ASKING, RECEIVING } phase;
static int ui = -1;
static struct { char path[192], name[256], staged[320], sender[128]; uint32_t serial; unsigned long long size; } file;

static const char *setting(const char *name, const char *otherwise)
{
	const char *value = getenv(name);
	return value && value[0] ? value : otherwise;
}

/* Minimal mode: whether a file so NAMEd, and with these CONTENTS (a path; NULL: not here yet), may pass */
static bool may_pass(const char *name, const char *contents)
{
	static const char card[] = "BEGIN:VCARD";
	char start[sizeof card + 3] = "";                 /* a UTF-8 mark may stand before it */
	const char *dot = strrchr(name, '.');
	if (flip_read_setting_int(setting("FLIP_MINIMAL_MODE", "/etc/flip/minimal_mode"), 0) != 1) return true;
	if (!dot || strcasecmp(dot, ".vcf")) return false;
	if (!contents) return true;
	int fd = open(contents, O_RDONLY | O_CLOEXEC | O_NONBLOCK);
	ssize_t n = fd < 0 ? -1 : read(fd, start, sizeof start - 1);
	if (fd >= 0) close(fd);
	return n > 0 && !strncasecmp(start + (strncmp(start, "\xEF\xBB\xBF", 3) ? 0 : 3), card, sizeof card - 1);
}

/* ------------------------------------------------------------------------------------------- the bus */
static bool call(struct dbus_writer *w, size_t fields, size_t body)
{
	return dbus_build_finish(w, fields, body) &&
	       dbus_conn_call_sync(&bus, w, 3000, &reply, deferred, &deferred_count, DEFERRED_MAX) >= 0 &&
	       reply.type == DBUS_TYPE_METHOD_RETURN;
}

/* METHOD with string arguments (NULL-ended); FIRST_IS_PATH: the first is an object path */
static bool call_strings(const char *to, const char *path, const char *interface, const char *method, const char *signature,
			 const char *a, const char *b)
{
	struct dbus_writer w; size_t fields = 0, body = 0;
	dbus_build_method_call_begin(&w, DBUS_FLAG_NO_AUTO_START, to, path, interface, method, signature, &fields, &body);
	if (a) { if (signature[0] == 'o') dbus_write_objpath(&w, a); else dbus_write_str(&w, a); }
	if (b) dbus_write_str(&w, b);
	return call(&w, fields, body);
}

/* A property that is a string, an object path or a 64-bit number: the text in OUT, the number in NUMBER */
static bool property(const char *to, const char *path, const char *interface, const char *name, char *out, size_t size,
		     unsigned long long *number)
{
	struct dbus_reader r; const char *signature, *text;
	if (!call_strings(to, path, "org.freedesktop.DBus.Properties", "Get", "ss", interface, name)) return false;
	dbus_reader_init_body(&r, &reply);
	if (!dbus_read_sig(&r, &signature)) return false;
	if (number) {
		uint32_t half[2];
		if (strcmp(signature, "t") || !dbus_read_align(&r, 8) || !dbus_read_u32(&r, &half[0]) || !dbus_read_u32(&r, &half[1]))
			return false;
		*number = r.big_endian ? (unsigned long long)half[0] << 32 | half[1] : (unsigned long long)half[1] << 32 | half[0];
		return true;
	}
	if (!strcmp(signature, "s") ? !dbus_read_str(&r, &text, NULL) : strcmp(signature, "o") || !dbus_read_objpath(&r, &text))
		return false;
	return snprintf(out, size, "%s", text) < (int)size;
}

static void answer(const char *to, uint32_t serial, const char *text, const char *error)
{
	struct dbus_writer w; size_t fields = 0, body = 0;
	if (error) dbus_build_error_begin(&w, to, serial, error, "");
	else {
		dbus_build_method_return_begin(&w, to, serial, text ? "s" : "", &fields, &body);
		if (text) dbus_write_str(&w, text);
		if (!dbus_build_finish(&w, fields, body)) return;
	}
	dbus_conn_send(&bus, &w, 2000, NULL);
}

/* ------------------------------------------------------------------------------------- the interface */
static bool tell(const char *text)
{
	return ui >= 0 && send(ui, text, strlen(text), MSG_NOSIGNAL | MSG_DONTWAIT) == (ssize_t)strlen(text);
}
static void leave_ui(void) { if (ui >= 0) close(ui); ui = -1; }

static bool reach_ui(void)
{
	struct sockaddr_un address = {.sun_family = AF_UNIX};
	const char *path = setting("FLIP_BT_RECEIVE_SOCK", "/run/flip-ui/bt-receive");
	struct ucred peer; socklen_t length = sizeof peer;
	if (strlen(path) >= sizeof address.sun_path) return false;
	strcpy(address.sun_path, path);
	ui = socket(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
	if (ui >= 0 && !connect(ui, (struct sockaddr *)&address, sizeof address) &&
	    !getsockopt(ui, SOL_SOCKET, SO_PEERCRED, &peer, &length) && (peer.uid == geteuid() || peer.uid == FLIP_PERSON_UID))
		return true;
	leave_ui();
	return false;
}

/* one line of text for the screen: what would break a field or the line becomes a space */
static void plain(char *text) { for (; *text; text++) if ((unsigned char)*text < 32 || *text == 127) *text = ' '; }

/* ------------------------------------------------------------------------------------------ one file */
static void end(const char *said)
{
	if (file.staged[0]) unlink(file.staged);
	if (said) tell(said);
	leave_ui();
	memset(&file, 0, sizeof file);
	phase = IDLE;
}

static void refuse(void)
{
	answer(file.sender, file.serial, NULL, OBEX ".Error.Rejected");
	end(NULL);
}

static void device_name(char *out, size_t size)
{
	char session[192], address[18] = "", path[64], raw[256] = "";
	if (property(obex_owner, file.path, OBEX ".Transfer1", "Session", session, sizeof session, NULL) &&
	    property(obex_owner, session, OBEX ".Session1", "Destination", address, sizeof address, NULL) && bt_valid_address(address)) {
		snprintf(path, sizeof path, "/org/bluez/hci0/dev_%s", address);
		for (char *c = path + 20; *c; c++) if (*c == ':') *c = '_';
		if (!property("org.bluez", path, "org.bluez.Device1", "Alias", raw, sizeof raw, NULL)) raw[0] = 0;
		bt_sanitize_name(raw, address, out, size);
	} else snprintf(out, size, "Bluetooth device");
}

static void asked(const struct dbus_msg *m)
{
	struct dbus_reader r; const char *path;
	dbus_reader_init_body(&r, m);
	if (phase != IDLE || strcmp(m->signature, "o") || !dbus_read_objpath(&r, &path) || strlen(path) >= sizeof file.path) {
		answer(m->sender, m->serial, NULL, OBEX ".Error.Rejected");
		return;
	}
	snprintf(file.path, sizeof file.path, "%s", path);
	snprintf(file.sender, sizeof file.sender, "%s", m->sender);
	file.serial = m->serial;
	phase = ASKING;
	struct statvfs disk; char device[BT_NAME_MAX_LEN + 1], text[512];
	if (!property(obex_owner, file.path, OBEX ".Transfer1", "Name", file.name, sizeof file.name, NULL) || !file.name[0])
		snprintf(file.name, sizeof file.name, "File");
	if (!may_pass(file.name, NULL)) { refuse(); return; }
	if (!property(obex_owner, file.path, OBEX ".Transfer1", "Size", NULL, 0, &file.size)) file.size = 0;   /* not said */
	if (statvfs(downloads, &disk) || (unsigned long long)disk.f_bavail * disk.f_frsize < file.size ||
	    (unsigned long long)disk.f_bavail * disk.f_frsize - file.size < strtoull(setting("FLIP_BT_RECEIVE_SPARE", SPARE_BYTES), NULL, 10)) {
		fprintf(stderr, "flip-bt-receive: no room for a file\n");
		refuse(); return;
	}
	device_name(device, sizeof device);
	plain(file.name);
	snprintf(text, sizeof text, "ask\t%llu\t%s\t%s", file.size, device, file.name);
	if (!reach_ui() || !tell(text)) { fprintf(stderr, "flip-bt-receive: the interface cannot be asked\n"); refuse(); }
}

static void ui_ready(void)
{
	char text[16]; ssize_t n = recv(ui, text, sizeof text - 1, 0);
	if (n < 0 && (errno == EAGAIN || errno == EINTR)) return;
	text[n > 0 ? n : 0] = 0;
	if (phase == RECEIVING) {                    /* it has nothing to say then: it left, so stop */
		if (n > 0) return;
		leave_ui();                          /* obexd reports the transfer's end, which removes the file */
		call_strings(obex_owner, file.path, OBEX ".Transfer1", "Cancel", "", NULL, NULL);
	} else if (phase == ASKING && !strcmp(text, "yes")) {
		unsigned char random[8];
		if (getentropy(random, sizeof random)) { refuse(); return; }
		size_t used = (size_t)snprintf(file.staged, sizeof file.staged, "%s/" STAGED, downloads);
		for (unsigned i = 0; i < sizeof random; i++) used += (size_t)snprintf(file.staged + used, sizeof file.staged - used, "%02x", random[i]);
		phase = RECEIVING;
		answer(file.sender, file.serial, file.staged, NULL);
	} else refuse();
}

/* obexd says complete only for a file as long as announced. It gets its name in Downloads (flip-media: the one place that names and publishes a file). */
static void received(void)
{
	int out[2]; char text[768] = "saved\t"; size_t used = 6; ssize_t n; int status = -1;
	if (!may_pass(file.name, file.staged) || pipe2(out, O_CLOEXEC)) { end("failed"); return; }
	pid_t pid = fork();
	if (!pid) {
		const char *helper = setting("FLIP_MEDIA_HELPER", "/usr/local/sbin/flip-media");
		dup2(out[1], 1);
		execl(helper, helper, "received", "--", file.staged, file.name, (char *)NULL);
		_exit(127);
	}
	close(out[1]);
	while (used < sizeof text - 1 && ((n = read(out[0], text + used, sizeof text - 1 - used)) > 0 || (n < 0 && errno == EINTR)))
		if (n > 0) used += (size_t)n;
	close(out[0]);
	if (pid > 0) while (waitpid(pid, &status, 0) < 0 && errno == EINTR) {}
	text[6 + strcspn(text + 6, "\t\n")] = 0;
	end(!status && text[6] == '/' ? text : "failed");
}

/* PropertiesChanged of the file's transfer */
static void changed(const struct dbus_msg *m)
{
	struct dbus_reader r; const char *interface, *key, *signature, *text; size_t stop;
	dbus_reader_init_body(&r, m);
	if (phase != RECEIVING || strcmp(m->path, file.path) || strcmp(m->signature, "sa{sv}as") || !dbus_read_str(&r, &interface, NULL) ||
	    strcmp(interface, OBEX ".Transfer1") || !dbus_read_array_begin(&r, 8, &stop)) return;
	while (r.pos < stop) {
		if (!dbus_read_align(&r, 8) || !dbus_read_str(&r, &key, NULL) || !dbus_read_sig(&r, &signature)) return;
		if (!strcmp(key, "Status") && !strcmp(signature, "s")) {
			if (!dbus_read_str(&r, &text, NULL)) return;
			if (!strcmp(text, "complete")) { received(); return; }
			if (!strcmp(text, "error")) { end("failed"); return; }
		} else if (!dbus_skip_signature(&r, &signature, 0)) return;
	}
	struct stat got; char told[40];
	if (!stat(file.staged, &got)) { snprintf(told, sizeof told, "got\t%llu", (unsigned long long)got.st_size); tell(told); }
}

static bool handle(const struct dbus_msg *m)          /* false: obexd is gone */
{
	if (m->type == DBUS_TYPE_SIGNAL && !strcmp(m->sender, "org.freedesktop.DBus")) return strcmp(m->member, "NameOwnerChanged") != 0;
	if (strcmp(m->sender, obex_owner)) {
		if (m->type == DBUS_TYPE_METHOD_CALL) answer(m->sender, m->serial, NULL, "org.freedesktop.DBus.Error.AccessDenied");
	} else if (m->type == DBUS_TYPE_SIGNAL) {
		if (!strcmp(m->member, "PropertiesChanged")) changed(m);
		else if (!strcmp(m->member, "InterfacesRemoved") && phase != IDLE) {      /* its transfer went without an end */
			struct dbus_reader r; const char *path;
			dbus_reader_init_body(&r, m);
			if (dbus_read_objpath(&r, &path) && !strcmp(path, file.path)) end(phase == RECEIVING ? "failed" : NULL);
		}
	} else if (m->type == DBUS_TYPE_METHOD_CALL) {
		if (!strcmp(m->member, "AuthorizePush")) { asked(m); return true; }
		answer(m->sender, m->serial, NULL, NULL);
		if (!strcmp(m->member, "Cancel") && phase == ASKING) end(NULL);
	}
	return true;
}

/* ------------------------------------------------------------------------------------------- start */
static void sweep(void)              /* what a loss of power or an end in the middle left */
{
	DIR *d = opendir(downloads);
	for (struct dirent *e; d && (e = readdir(d));) if (!strncmp(e->d_name, STAGED, sizeof STAGED - 1)) unlinkat(dirfd(d), e->d_name, 0);
	if (d) closedir(d);
}

/* ------------------------------------------------------------------------------------------- sending */
#define SILENCE_MS 90000                 /* no word from obexd for so long: the other device is gone, or nobody answers it */

static bool request(struct dbus_writer *w, size_t fields, size_t body, uint32_t *serial)
{
	return dbus_build_finish(w, fields, body) && dbus_conn_send(&bus, w, 3000, serial) >= 0;
}

static bool open_session(const char *address, uint32_t *serial)
{
	struct dbus_writer w; size_t fields = 0, body = 0, start;
	dbus_build_method_call_begin(&w, DBUS_FLAG_NO_AUTO_START, OBEX, "/org/bluez/obex", OBEX ".Client1", "CreateSession", "sa{sv}", &fields, &body);
	dbus_write_str(&w, address);
	size_t length = dbus_write_array_begin(&w, 8, &start);
	dbus_write_align(&w, 8); dbus_write_str(&w, "Target"); dbus_write_variant_str(&w, "opp");
	dbus_write_array_end(&w, length, start);
	return request(&w, fields, body, serial);
}

static bool send_file(const char *session, const char *path, uint32_t *serial)
{
	struct dbus_writer w; size_t fields = 0, body = 0; struct stat info; char text[512], name[256];
	if (stat(path, &info) || !S_ISREG(info.st_mode)) return false;
	snprintf(name, sizeof name, "%s", strrchr(path, '/') + 1);
	plain(name);
	snprintf(text, sizeof text, "send\t%lld\t%s", (long long)info.st_size, name);
	if (!tell(text)) return false;
	dbus_build_method_call_begin(&w, DBUS_FLAG_NO_AUTO_START, OBEX, session, OBEX ".ObjectPush1", "SendFile", "s", &fields, &body);
	dbus_write_str(&w, path);
	return request(&w, fields, body, serial);
}

/* What PropertiesChanged of our transfer says: 1 complete, -1 error, 0 neither; the bytes sent are passed on */
static int sent_so_far(const struct dbus_msg *m)
{
	struct dbus_reader r; const char *interface, *key, *signature, *text; size_t stop; uint32_t half[2]; char told[40]; int status = 0;
	dbus_reader_init_body(&r, m);
	if (strcmp(m->signature, "sa{sv}as") || !dbus_read_str(&r, &interface, NULL) || !dbus_read_array_begin(&r, 8, &stop)) return 0;
	while (r.pos < stop && dbus_read_align(&r, 8) && dbus_read_str(&r, &key, NULL) && dbus_read_sig(&r, &signature)) {
		if (!strcmp(key, "Status") && !strcmp(signature, "s")) {
			if (!dbus_read_str(&r, &text, NULL)) break;
			status = !strcmp(text, "complete") ? 1 : !strcmp(text, "error") ? -1 : 0;
		} else if (!strcmp(key, "Transferred") && !strcmp(signature, "t")) {
			if (!dbus_read_align(&r, 8) || !dbus_read_u32(&r, &half[0]) || !dbus_read_u32(&r, &half[1])) break;
			snprintf(told, sizeof told, "got\t%llu", r.big_endian ? (unsigned long long)half[0] << 32 | half[1] :
				 (unsigned long long)half[1] << 32 | half[0]);
			tell(told);
		} else if (!dbus_skip_signature(&r, &signature, 0)) break;
	}
	return status;
}

/* Its end, for whatever reason, closes the bus: obexd then ends a session of ours, and a file on its way with it. */
static int send_files(const char *address, char *const *files, int count)
{
	static const char *const rules[] = {
		"type='signal',sender='org.freedesktop.DBus',member='NameOwnerChanged',arg0='" OBEX "'",
		"type='signal',sender='" OBEX "',member='PropertiesChanged',path_namespace='/org/bluez/obex/client'",
	};
	struct stat info; struct dbus_reader r; const char *path; uint32_t serial = 0; char text[32]; int next = 0;
	for (int i = 0; i < count; i++)
		if (files[i][0] != '/' || stat(files[i], &info) || !S_ISREG(info.st_mode) || !may_pass(files[i], files[i])) return 1;
	if (!bt_valid_address(address) || dbus_conn_open(&bus, NULL, 5000)) return 1;
	for (unsigned i = 0; i < sizeof rules / sizeof *rules; i++)
		if (!call_strings("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "AddMatch", "s", rules[i], NULL)) return 1;
	const char *first = strrchr(files[0], '/') + 1;
	char shown[512]; snprintf(shown, sizeof shown, "send\t0\t%s", first); plain(shown + 7);
	if (!reach_ui() || !tell(shown)) return 1;                        /* "Sending file", while the device is reached */
	pid_t pid = fork();
	if (pid) return pid < 0;
	int nowhere = open("/dev/null", O_RDWR);
	for (int fd = 0; fd <= 2; fd++) dup2(nowhere, fd);
	setsid();
	bool going = open_session(address, &serial);
	file.path[0] = 0;                                                 /* the transfer; its session is in file.sender */
	while (going) {
		int got = deferred_count ? 1 : dbus_conn_pop_msg(&bus, &incoming);
		if (got < 0) break;
		if (!got) {
			struct pollfd ready[2] = {{bus.fd, POLLIN, 0}, {ui, POLLIN, 0}};
			int events = poll(ready, 2, SILENCE_MS);
			if (events < 0 && errno == EINTR) continue;
			if (events <= 0 || ready[1].revents || dbus_conn_pump_rx(&bus) < 0) break;    /* the interface has nothing to say: it left */
			continue;
		}
		if (deferred_count) { incoming = deferred[0]; memmove(deferred, deferred + 1, --deferred_count * sizeof *deferred); }
		if (serial && incoming.reply_serial == serial && incoming.type == DBUS_TYPE_ERROR) break;
		if (serial && incoming.reply_serial == serial && incoming.type == DBUS_TYPE_METHOD_RETURN) {
			dbus_reader_init_body(&r, &incoming);
			if (!dbus_read_objpath(&r, &path)) break;
			serial = 0;
			if (!file.sender[0]) {
				if (snprintf(file.sender, sizeof file.sender, "%s", path) >= (int)sizeof file.sender) break;
				going = send_file(file.sender, files[next], &serial);
			} else if (snprintf(file.path, sizeof file.path, "%s", path) >= (int)sizeof file.path) break;
		} else if (incoming.type == DBUS_TYPE_SIGNAL && !strcmp(incoming.member, "NameOwnerChanged")) break;
		else if (incoming.type == DBUS_TYPE_SIGNAL && file.path[0] && !strcmp(incoming.path, file.path)) {
			int status = sent_so_far(&incoming);
			if (status < 0) break;
			if (!status) continue;
			file.path[0] = 0;
			if (++next == count) { snprintf(text, sizeof text, "sent\t%d", count); tell(text); _exit(0); }
			going = send_file(file.sender, files[next], &serial);
		}
	}
	tell("failed");
	_exit(1);
}

static bool start_obexd(void)
{
	const char *obexd = setting("FLIP_OBEXD", "/usr/libexec/bluetooth/obexd");
	pid_t parent = getpid(), pid = fork();
	if (!pid) {
		prctl(PR_SET_PDEATHSIG, SIGTERM);
		if (getppid() != parent) _exit(1);
		execl(obexd, "obexd", "--nodetach", "--system-bus", "--plugin=bluetooth,filesystem,opp", "--root", downloads, (char *)NULL);
		_exit(127);
	}
	for (int i = 0; pid > 0 && i < 100; i++) {
		if (call_strings(OBEX, "/org/bluez/obex", OBEX ".AgentManager1", "RegisterAgent", "o", AGENT_PATH, NULL)) {
			snprintf(obex_owner, sizeof obex_owner, "%s", reply.sender);
			return true;
		}
		if (bus.eof || waitpid(pid, NULL, WNOHANG) == pid) break;
		nanosleep(&(struct timespec){.tv_nsec = 100000000}, NULL);
	}
	return false;
}

int main(int argc, char **argv)
{
	static const char *const rules[] = {
		"type='signal',sender='org.freedesktop.DBus',member='NameOwnerChanged',arg0='" OBEX "'",
		"type='signal',sender='" OBEX "',member='PropertiesChanged',path_namespace='/org/bluez/obex/server'",
		"type='signal',sender='" OBEX "',member='InterfacesRemoved'",
	};
	signal(SIGPIPE, SIG_IGN);
	umask(077);
	if (argc > 3 && !strcmp(argv[1], "send")) return send_files(argv[2], argv + 3, argc - 3);
	if (argc > 1) return 2;
	const char *root = setting("FLIP_MEDIA_ROOT", "/var/lib/flip/media");
	if (snprintf(downloads, sizeof downloads, "%s/Downloads", root) >= (int)sizeof downloads) return 1;
	mkdir(root, 0700); mkdir(downloads, 0700);
	sweep();
	if (dbus_conn_open(&bus, NULL, 5000) || !start_obexd()) { fprintf(stderr, "flip-bt-receive: obexd did not start\n"); return 1; }
	for (unsigned i = 0; i < sizeof rules / sizeof *rules; i++)
		if (!call_strings("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "AddMatch", "s", rules[i], NULL)) return 1;
	/* obexd gone before the watch above: nobody would say so */
	if (!call_strings("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "GetNameOwner", "s", OBEX, NULL)) return 1;
	for (;;) {
		while (deferred_count) {
			incoming = deferred[0];
			memmove(deferred, deferred + 1, --deferred_count * sizeof *deferred);
			if (!handle(&incoming)) goto gone;
		}
		int got = dbus_conn_pop_msg(&bus, &incoming);
		if (got < 0) goto gone;
		if (got) { if (!handle(&incoming)) goto gone; continue; }
		struct pollfd ready[2] = {{bus.fd, POLLIN, 0}, {ui, POLLIN, 0}};       /* no interface: -1, not polled */
		if (poll(ready, 2, -1) < 0 && errno != EINTR) goto gone;
		if (ready[0].revents && dbus_conn_pump_rx(&bus) < 0) goto gone;
		if (ui >= 0 && ready[1].revents) ui_ready();
	}
gone:
	end("failed");
	fprintf(stderr, "flip-bt-receive: obexd or the bus went away\n");
	return 1;
}
