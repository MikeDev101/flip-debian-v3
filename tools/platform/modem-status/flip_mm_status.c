/* flip-mm-status: ModemManager's modem as the radio status file the interface reads (/run/flip-modem.sock.status:
 * "pid sim registration technology rssi", what flip-modemd writes on phones with that daemon). Event-driven: every
 * change ModemManager signals is followed by one look at the whole modem. Read only; it never asks the modem anything.
 *
 *   sim            0 none, 1 ready, 2 it wants its PIN or PUK, -1 not known
 *   registration   27.007 <stat>: 1 home, 5 roaming, 2 searching, 3 refused, 0 none; -1 no modem
 *   technology     27.007 <AcT>: 7 LTE, 2 UMTS and HSPA, 0 GSM and EDGE; -1 none
 *   rssi           27.007 <rssi> 0-31, 99 not known
 *
 * That the SIM is locked is said by a file (vortex-sim-lock, the plugin): ModemManager gets the modem only with an open
 * SIM, and is not told when a wrong PIN closes it. While a data connection is up, /run/flip-mobile-data (vortex-mobile-data's
 * word that data failed) is removed.
 * The other direction: the Mobile data or Roaming switch moved (/etc/flip) makes /run/vortex-modem/data-changed, on which
 * systemd starts vortex-mobile-data. (Its own PathChanged misses a file replaced by a rename, which is how settings are written.)
 * The bus or a write failing ends the program; systemd starts it again. */
#define _GNU_SOURCE
#include "../bt-pairing-agent/dbus_wire.h"

#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/inotify.h>
#include <sys/stat.h>
#include <unistd.h>

#define MM "org.freedesktop.ModemManager1"
#define BUS "org.freedesktop.DBus"

struct modem { int state, failed, registration; uint32_t unlock, technologies, quality; bool found, quality_known; };

static struct dbus_conn bus;
static struct dbus_msg reply, incoming, deferred[8];
static size_t deferred_count;
static char status_path[256], failed_path[256], no_sim_path[256], locked_path[256], starting_path[256], changed_path[256], settings_path[256], modem_path[256];
static char published[80];

static bool call(const char *to, const char *path, const char *interface, const char *method, const char *argument)
{
	struct dbus_writer w; size_t fields = 0, body = 0;
	dbus_build_method_call_begin(&w, DBUS_FLAG_NO_AUTO_START, to, path, interface, method, argument ? "s" : NULL, &fields, &body);
	if (argument) dbus_write_str(&w, argument);
	return dbus_build_finish(&w, fields, body) &&
	       dbus_conn_call_sync(&bus, &w, 10000, &reply, deferred, &deferred_count, sizeof deferred / sizeof *deferred) >= 0;
}

/* One property of the modem: what is not used is skipped. */
static bool property(struct dbus_reader *r, const char *name, struct modem *m)
{
	static const struct { const char *name, *signature; size_t at; } numbers[] = {
		{"State", "i", offsetof(struct modem, state)},
		{"StateFailedReason", "u", offsetof(struct modem, failed)},
		{"UnlockRequired", "u", offsetof(struct modem, unlock)},
		{"AccessTechnologies", "u", offsetof(struct modem, technologies)},
		{"RegistrationState", "u", offsetof(struct modem, registration)},
	};
	const char *signature;
	if (!dbus_read_sig(r, &signature)) return false;
	for (unsigned i = 0; i < sizeof numbers / sizeof *numbers; i++) {
		uint32_t value;
		if (strcmp(name, numbers[i].name) || strcmp(signature, numbers[i].signature)) continue;
		if (!dbus_read_u32(r, &value)) return false;
		memcpy((char *)m + numbers[i].at, &value, sizeof value);
		return true;
	}
	if (!strcmp(name, "SignalQuality") && !strcmp(signature, "(ub)")) {
		bool recent;
		m->quality_known = true;
		return dbus_read_align(r, 8) && dbus_read_u32(r, &m->quality) && dbus_read_bool(r, &recent);
	}
	return dbus_skip_signature(r, &signature, 0);
}

/* The first modem in GetManagedObjects' answer, a{oa{sa{sv}}}. False: not that shape. */
static bool read_modem(const struct dbus_msg *answer, struct modem *m)
{
	struct dbus_reader r; size_t objects, interfaces, properties; const char *text;
	*m = (struct modem){.registration = -1};
	dbus_reader_init_body(&r, answer);
	if (strcmp(answer->signature, "a{oa{sa{sv}}}") || !dbus_read_array_begin(&r, 8, &objects)) return false;
	while (r.pos < objects && !m->found) {
		if (!dbus_read_align(&r, 8) || !dbus_read_objpath(&r, &text) || !dbus_read_array_begin(&r, 8, &interfaces)) return false;
		while (r.pos < interfaces) {
			if (!dbus_read_align(&r, 8) || !dbus_read_str(&r, &text, NULL) || !dbus_read_array_begin(&r, 8, &properties)) return false;
			bool wanted = !strcmp(text, MM ".Modem") || !strcmp(text, MM ".Modem.Modem3gpp");
			m->found |= wanted;
			if (!wanted) r.pos = properties;
			while (r.pos < properties)
				if (!dbus_read_align(&r, 8) || !dbus_read_str(&r, &text, NULL) || !property(&r, text, m)) return false;
		}
	}
	return true;
}

static int registration_of(const struct modem *m)
{
	switch (m->registration) {              /* MMModem3gppRegistrationState */
	case 1: case 6: case 9: return 1;       /* home, also with messages or without fallback calls only */
	case 5: case 7: case 10: return 5;
	case 2: return 2;
	case 3: return 3;
	default: return m->state == 7 ? 2 : 0;  /* MM_MODEM_STATE_SEARCHING */
	}
}
static int technology_of(uint32_t bits)         /* MMModemAccessTechnology */
{
	return bits & 1u << 14 ? 7 : bits & (0x1fu << 5) ? 2 : bits & (0xfu << 1) ? 0 : -1;
}

static bool publish(const struct modem *m)
{
	int sim = -1, registration = -1, technology = -1, rssi = 99;
	if (!access(locked_path, F_OK)) sim = 2;
	else if (!m->found) {
		if (!access(no_sim_path, F_OK)) sim = 0;
		else if (!access(starting_path, F_OK)) registration = 2;        /* the modem starts: not known yet */
	}
	else if (m->state == -1) sim = m->failed == 2 ? 0 : -1;         /* failed; MM_MODEM_STATE_FAILED_REASON_SIM_MISSING */
	else if (m->state >= 3) {                                       /* disabled or more: the SIM is open */
		sim = 1;
		registration = m->state < 6 ? 0 : registration_of(m);   /* enabled or more */
		if (registration == 1 || registration == 5) {
			technology = technology_of(m->technologies);
			if (m->quality_known) rssi = ((int)(m->quality > 100 ? 100 : m->quality) * 31 + 50) / 100;
		}
	}
	if (m->found && m->state == 11 && unlink(failed_path) && errno != ENOENT) perror(failed_path);
	char line[sizeof published], temporary[sizeof status_path + 4];
	snprintf(line, sizeof line, "%ld %d %d %d %d\n", (long)getpid(), sim, registration, technology, rssi);
	if (!strcmp(line, published)) return true;
	snprintf(temporary, sizeof temporary, "%s.tmp", status_path);
	FILE *f = fopen(temporary, "w");
	if (!f) { perror(temporary); return false; }
	bool written = fputs(line, f) >= 0;
	if (fclose(f) || !written || rename(temporary, status_path)) { perror(status_path); unlink(temporary); return false; }
	memcpy(published, line, sizeof published);
	return true;
}

static bool look(void)
{
	struct modem m = {0};
	deferred_count = 0;                     /* the look answers all that was signalled before it */
	if (!call(MM, "/org/freedesktop/ModemManager1", BUS ".ObjectManager", "GetManagedObjects", NULL)) return false;
	if (reply.type == DBUS_TYPE_METHOD_RETURN && !read_modem(&reply, &m)) {
		fprintf(stderr, "flip-mm-status: ModemManager's answer was not understood\n");
		return false;
	}
	return publish(&m);                     /* an error: ModemManager does not run, so there is no modem */
}

enum { SWITCH_MOVED = 1, START_MARKER = 2 };
/* What happened in the two folders: a data switch was written, the start's "starting", "no SIM" or "SIM locked" came or went. */
static unsigned happened(int watch)
{
	union { struct inotify_event event; char bytes[4096]; } read_in;
	unsigned what = 0;
	for (ssize_t n; (n = read(watch, read_in.bytes, sizeof read_in.bytes)) > 0;)
		for (char *at = read_in.bytes; at < read_in.bytes + n;) {
			const struct inotify_event *e = (const void *)at;
			if (e->mask & IN_Q_OVERFLOW) what = SWITCH_MOVED | START_MARKER;
			else if (!e->len) ;
			else if (!strcmp(e->name, "mobile_data") || !strcmp(e->name, "data_roaming")) what |= SWITCH_MOVED;
			else if (!strcmp(e->name, "no-sim") || !strcmp(e->name, "sim-locked") || !strcmp(e->name, "starting")) what |= START_MARKER;
			at += sizeof *e + e->len;
		}
	return what;
}

static void end(int number) { (void)number; unlink(status_path); _exit(0); }

int main(int argc, char **argv)
{
	static const char *const rules[] = {
		"type='signal',sender='" BUS "',member='NameOwnerChanged',arg0='" MM "'",
		"type='signal',sender='" MM "',interface='" BUS ".ObjectManager'",
		"type='signal',sender='" MM "',member='PropertiesChanged',arg0='" MM ".Modem'",
		"type='signal',sender='" MM "',member='PropertiesChanged',arg0='" MM ".Modem.Modem3gpp'",
	};
	if (argc > 2) { fprintf(stderr, "flip-mm-status [ROOT]\n"); return 2; }
	const char *root = argc == 2 ? argv[1] : "";
	if (snprintf(status_path, sizeof status_path, "%s/run/flip-modem.sock.status", root) >= (int)sizeof status_path - 8) return 2;
	snprintf(failed_path, sizeof failed_path, "%s/run/flip-mobile-data", root);
	snprintf(no_sim_path, sizeof no_sim_path, "%s/run/vortex-modem/no-sim", root);
	snprintf(locked_path, sizeof locked_path, "%s/run/vortex-modem/sim-locked", root);
	snprintf(starting_path, sizeof starting_path, "%s/run/vortex-modem/starting", root);
	snprintf(changed_path, sizeof changed_path, "%s/run/vortex-modem/data-changed", root);
	snprintf(modem_path, sizeof modem_path, "%s/run/vortex-modem", root);
	snprintf(settings_path, sizeof settings_path, "%s/etc/flip", root);
	signal(SIGPIPE, SIG_IGN);
	signal(SIGTERM, end); signal(SIGINT, end);
	umask(022);
	if (dbus_conn_open(&bus, NULL, 30000)) { fprintf(stderr, "flip-mm-status: no system bus\n"); return 1; }
	for (unsigned i = 0; i < sizeof rules / sizeof *rules; i++)
		if (!call(BUS, "/org/freedesktop/DBus", BUS, "AddMatch", rules[i]) || reply.type != DBUS_TYPE_METHOD_RETURN) return 1;
	int watch = inotify_init1(IN_NONBLOCK | IN_CLOEXEC);
	/* vortex-modem's folder: it learns that there is no SIM half a minute after this service has started */
	if (mkdir(modem_path, 0700) && errno != EEXIST) { perror(modem_path); return 1; }
	const char *const folders[] = {settings_path, modem_path};
	for (unsigned i = 0; i < 2; i++)
		if (inotify_add_watch(watch, folders[i], IN_MOVED_TO | IN_CLOSE_WRITE | IN_DELETE | IN_ONLYDIR) < 0) { perror(folders[i]); return 1; }
	const struct modem none = {0};
	if (!publish(&none)) return 1;          /* the interface may draw before ModemManager can answer */
	bool stale = true;
	for (;;) {
		int got;
		while ((got = dbus_conn_pop_msg(&bus, &incoming)) > 0) stale |= incoming.type == DBUS_TYPE_SIGNAL;
		stale |= deferred_count > 0;    /* signalled while the look waited for its answer */
		if (got < 0) break;
		if (stale) { stale = false; if (!look()) break; continue; }
		struct pollfd ready[] = {{bus.fd, POLLIN, 0}, {watch, POLLIN, 0}};
		if (poll(ready, 2, -1) < 0 && errno != EINTR) break;
		if (ready[0].revents && dbus_conn_pump_rx(&bus) < 0) break;
		unsigned what = ready[1].revents ? happened(watch) : 0;
		stale |= what & START_MARKER;
		if (what & SWITCH_MOVED) {
			int made = open(changed_path, O_WRONLY | O_CREAT | O_CLOEXEC, 0600);
			if (made >= 0) close(made);
			else perror(changed_path);
		}
	}
	fprintf(stderr, "flip-mm-status: the bus or the status file failed\n");
	return 1;
}
