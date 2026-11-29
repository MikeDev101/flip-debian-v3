/* flip-mobiled: mobile data as the phone's internet (docs/telephony/L-mobile-data.md).
 *
 * Decides WHEN the internet context ("default") is up; `flip-data` (data_connection.py) does the work in one-shot
 * steps, run as root by flip-hookd (netd's job; this daemon runs as stock's radio user, docs/platform/privileges.md),
 * which sends back the step's wait status and answer and ends the step when this daemon hangs up (the step bound): `flip-data connect default N` (bring it up or reuse it, main-table route behind Wi-Fi, name servers while
 * it is the route; answers "ok MS" | "retry MS" | "block" with the carrier bundle's stock retry rules),
 * `flip-data down default`, `flip-data reconcile`.
 *
 * Stock model (DcTracker, Android 11): data wanted while Mobile data is on, airplane mode off, a SIM registered, and
 * not roaming unless Roaming is on; Wi-Fi is preferred and the cellular context is torn down 30 s after Wi-Fi has an
 * address (linger); a failed setup follows the carrier's retry schedule (the modem's suggestion wins, "block" waits
 * for a change of SIM, carrier selection, radio adapter or registration); a dropped context is set up again after
 * carrier_data_call_apn_retry_after_disconnect_long; data stall: >= 10 packets sent and none received over the
 * alarm period (6 min, 1 min with the display on or while recovering) -> 1) re-read the context list,
 * 2) tear down and set up again. Steps 3 (re-register) and 4 (radio restart) are not implemented (README).
 * While the hotspot is on (/run/flip-device/tether = 1) it owns the context: nothing is done.
 *
 * Wakes only for: inotify (settings, modem status, the context's state file, Wi-Fi's address record, device
 * inputs), signalfd (TERM/INT), the running step's connection to flip-hookd, and one timerfd (linger, retry, stall
 * check).
 * No polling; nothing armed while data is off or Wi-Fi carries the traffic. Memory is fixed.
 *
 * Publishes one word for Settings and status (FLIP_MOBILE_REPORT, /run/flip-mobile-data), rewritten only when it
 * changes: off, airplane, no-sim, roaming, no-service, hotspot, wifi, connecting, connected, retrying, no-plan (the
 * network answered ESM #33, "requested service option not subscribed": the line has no data), unavailable.
 *
 * Environment (tests): FLIP_MOBILE_ETC (/etc/flip), FLIP_MOBILE_STATUS (/run/flip-modem.sock.status),
 * FLIP_MOBILE_STATE (/run/flip-data-default.json), FLIP_MOBILE_WIFI (/run/flip-wifi/network), FLIP_DEVICE_DIR
 * (/run/flip-device), FLIP_MOBILE_RESET (/run/flip-modem.sock.data-retry-reset), FLIP_MOBILE_HOOKD (/run/flip-hookd.sock), FLIP_MOBILE_NET (/sys/class/net),
 * FLIP_MOBILE_POWER (/sys/power), FLIP_MOBILE_LOG (/dev/kmsg; when this user may not write it, standard error), FLIP_MOBILE_REPORT (/run/flip-mobile-data).
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <signal.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/epoll.h>
#include <sys/signalfd.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/timerfd.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#include "../settings/flip_read_setting.h"
#include "../atomic-file/flip_write_file.h"
#include "../../../build/tools/flip-device-state.h"
#include "../../../build/tools/flip-file-watch.h"

#ifndef TIME_SCALE                     /* host tests build with a divisor; the product with 1 */
#define TIME_SCALE 1
#endif
#define LINGER_MS (30000 / TIME_SCALE)          /* stock: the cellular network lingers 30 s after Wi-Fi validates */
#define STALL_MS (360000 / TIME_SCALE)          /* DATA_STALL_ALARM_NON_AGGRESSIVE_DELAY_IN_MS_DEFAULT */
#define STALL_FAST_MS (60000 / TIME_SCALE)      /* ..._AGGRESSIVE_...: display on, or recovering */
#define STALL_SENT 10                           /* NUMBER_SENT_PACKETS_OF_HANG */
#define STEP_BOUND_MS (300000 / TIME_SCALE)     /* hang guard, above flip-data's own 160 s request bound */
#define BROKEN_RETRY_MS (60000 / TIME_SCALE)    /* a step that answered nothing usable */
#define DOWN_RETRY_MS (60000 / TIME_SCALE)
#define OUTPUT_MAX 256
#define WATCHES 10
#define STATE_WATCH 7                           /* S.state's index in watch_inputs() */
#define NOT_SUBSCRIBED 33                       /* ESM cause #33 (3GPP TS 24.301) */

enum step { NONE, CONNECT, DOWN, RECONCILE, SETTINGS };
static const char *const step_name[] = {"", "connect", "down", "reconcile", "settings"};

static struct {
	char etc[PATH_MAX], status[PATH_MAX], state[PATH_MAX], wifi[PATH_MAX], hookd[PATH_MAX], net[PATH_MAX],
	     power[PATH_MAX], log[PATH_MAX], report[PATH_MAX], reset[PATH_MAX];
	char reset_id[64];            /* the radio adapter's retry-reset marker as last seen */
	bool reset_pending;           /* it changed; applied once no step runs (a step's own answer comes first) */
	struct flip_file_watch watches[WATCHES];   /* each input file by name (build/tools/flip-file-watch.h) */
	int ep, sfd, tfd, out_fd;
	/* inputs, re-read on every evaluation */
	long pid; int sim, reg; bool data_on, roaming_on, airplane, wifi_up, tether, display, state_exists;
	char carrier_id[64];
	/* decisions */
	long connected_pid;           /* radio adapter for which the context was last set up (0: none of ours) */
	bool promoted;                /* our servers/route are the phone's (no Wi-Fi since the last connect) */
	bool blocked; int retries, cause; long long retry_at, linger_at, down_at, stall_at, after_drop_ms;
	char reported[16];
	int roaming_seen;             /* Roaming as last handed to the modem (-1: not yet; every connect hands it too) */
	char key[160]; bool was_allowed;
	/* stall */
	int stall_step; bool stall_armed; unsigned long long tx, rx;
	/* running step */
	enum step step; long long step_deadline; char out[OUTPUT_MAX]; bool wake_held;   /* out_fd: the step's connection */
	bool stop;
} S = {.ep = -1, .out_fd = -1, .after_drop_ms = 10000 / TIME_SCALE, .roaming_seen = -1};

static void note(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
static void note(const char *fmt, ...)
{
	char line[320];
	int n = snprintf(line, sizeof line, "flip-mobiled: ");
	va_list ap; va_start(ap, fmt); vsnprintf(line + n, sizeof line - (size_t)n, fmt, ap); va_end(ap);
	size_t len = strlen(line);
	if (len < sizeof line - 1) { line[len++] = '\n'; line[len] = 0; }
	int fd = open(S.log, O_WRONLY | O_APPEND | O_CREAT | O_CLOEXEC | O_NOCTTY, 0600);
	if (fd < 0 || write(fd, line, len) < 0) (void)!write(2, line, len);
	if (fd >= 0) close(fd);
}

static long long now_ms(void)
{
	struct timespec ts;
	clock_gettime(CLOCK_BOOTTIME, &ts);
	return ts.tv_sec * 1000LL + ts.tv_nsec / 1000000;
}

static void env_path(char *out, const char *name, const char *fallback)
{
	const char *value = getenv(name);
	snprintf(out, PATH_MAX, "%s", value && *value ? value : fallback);
}

static bool join(char *out, size_t size, const char *a, const char *b)
{
	int n = snprintf(out, size, "%s/%s", a, b);
	return n > 0 && (size_t)n < size;
}

static int setting(const char *name, int fallback)
{
	char path[PATH_MAX];
	return join(path, sizeof path, S.etc, name) ? flip_read_setting_int(path, fallback) : fallback;
}

/* A kernel wake lock while a step runs: opportunistic suspend must not freeze a setup or a teardown half way. */
static void wake(bool hold)
{
	if (hold == S.wake_held) return;
	char path[PATH_MAX];
	if (!join(path, sizeof path, S.power, hold ? "wake_lock" : "wake_unlock")) return;
	int fd = open(path, O_WRONLY | O_CLOEXEC);
	if (fd >= 0) { (void)!write(fd, "flip-mobiled", 12); close(fd); }
	S.wake_held = hold;
}

/* ------------------------------------------------------------------------------------------------ inputs */
static void read_status(void)
{
	S.pid = 0; S.sim = -1; S.reg = -1;
	FILE *f = fopen(S.status, "re");
	if (!f) return;
	long pid; int sim, reg;
	if (fscanf(f, "%ld %d %d", &pid, &sim, &reg) == 3 && pid > 1) { S.pid = pid; S.sim = sim; S.reg = reg; }
	fclose(f);
}

/* The carrier selection's identity: a new selection (new SIM, new APN rows) is a reason to try again. */
static void read_carrier(void)
{
	char path[PATH_MAX], id[64] = ""; struct stat st;
	if (join(path, sizeof path, S.etc, "carrier.json") && !stat(path, &st))
		snprintf(id, sizeof id, "%llu.%ld.%lld", (unsigned long long)st.st_ino,
		         (long)st.st_mtim.tv_sec, (long long)st.st_mtim.tv_nsec);
	snprintf(S.carrier_id, sizeof S.carrier_id, "%s", id);
}

/* The modem said its per-APN retry count was reset (URC 3059, published by flip-rild): stock MtkDcTracker
 * EVENT_MD_DATA_RETRY_COUNT_RESET clears the default APN's permanent failure; here: no more waiting. */
static void read_reset(void)
{
	char id[64] = ""; struct stat st;
	if (!stat(S.reset, &st))
		snprintf(id, sizeof id, "%llu.%ld.%ld", (unsigned long long)st.st_ino, (long)st.st_mtim.tv_sec,
		         (long)st.st_mtim.tv_nsec);
	if (strcmp(id, S.reset_id) && id[0] && S.reset_id[0]) S.reset_pending = true;
	snprintf(S.reset_id, sizeof S.reset_id, "%s", id[0] ? id : "-");
}

static void read_inputs(void)
{
	read_status();
	read_reset();
	read_carrier();
	S.data_on = setting("mobile_data", 1) == 1;          /* stock default: on */
	S.roaming_on = setting("data_roaming", 0) == 1;      /* stock default: off */
	S.airplane = setting("flight_mode", 0) == 1;
	S.wifi_up = access(S.wifi, F_OK) == 0;
	S.tether = flip_device_read("tether", 0, 0) == 1;
	S.display = flip_device_read("display", 0, 0) == 1;
	S.state_exists = access(S.state, F_OK) == 0;
}

/* "interface": "ccmniN" from the context's state file (written by data_connection.atomic_json) */
static bool state_interface(char *out, size_t size)
{
	char text[4096];
	int fd = open(S.state, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
	if (fd < 0) return false;
	ssize_t n = read(fd, text, sizeof text - 1);
	close(fd);
	if (n <= 0) return false;
	text[n] = 0;
	const char *at = strstr(text, "\"interface\": \"");
	if (!at) return false;
	at += 14;
	size_t len = strspn(at, "abcdefghijklmnopqrstuvwxyz0123456789");
	if (!len || at[len] != '"' || len >= size || strncmp(at, "ccmni", 5)) return false;
	memcpy(out, at, len); out[len] = 0;
	return true;
}

static bool counter(const char *iface, const char *name, unsigned long long *value)
{
	char path[PATH_MAX], text[32];
	if (snprintf(path, sizeof path, "%s/%s/statistics/%s", S.net, iface, name) >= (int)sizeof path) return false;
	int fd = open(path, O_RDONLY | O_CLOEXEC);
	if (fd < 0) return false;
	ssize_t n = read(fd, text, sizeof text - 1);
	close(fd);
	if (n <= 0) return false;
	text[n] = 0;
	char *end; errno = 0;
	*value = strtoull(text, &end, 10);
	return !errno && end != text;
}

/* ------------------------------------------------------------------------------------------------- steps */
static void step_done(int status);
/* The step's request to flip-hookd: flip-data and its arguments, NUL-separated (build/tools/flip-hookd.c). */
static void run_step(enum step step)
{
	char message[160]; int length;
	if (step == CONNECT) length = snprintf(message, sizeof message, "/usr/local/sbin/flip-data%cconnect%cdefault%c%d%c", 0, 0, 0, S.retries, 0);
	else if (step == DOWN) length = snprintf(message, sizeof message, "/usr/local/sbin/flip-data%cdown%cdefault%c", 0, 0, 0);
	else length = snprintf(message, sizeof message, "/usr/local/sbin/flip-data%c%s%c", 0, step == RECONCILE ? "reconcile" : "settings", 0);
	struct sockaddr_un address = {.sun_family = AF_UNIX};
	int path = snprintf(address.sun_path, sizeof address.sun_path, "%s", S.hookd);
	int fd = path > 0 && path < (int)sizeof address.sun_path ? socket(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0) : -1;
	if (fd < 0 || connect(fd, (struct sockaddr *)&address, sizeof address) ||
	    send(fd, message, (size_t)length, MSG_NOSIGNAL) != length) {
		if (fd >= 0) close(fd);
		note("ERROR: %s not started (flip-hookd unavailable)", step_name[step]);
		S.step = step; step_done(128);                /* as a step that answered nothing: its retry rules apply */
		return;
	}
	wake(true);
	S.out_fd = fd;
	struct epoll_event ev = {.events = EPOLLIN, .data.fd = S.out_fd};
	epoll_ctl(S.ep, EPOLL_CTL_ADD, S.out_fd, &ev);
	S.step = step; S.out[0] = 0;
	S.step_deadline = now_ms() + STEP_BOUND_MS;
}

/* The step's end: hookd's reply (its wait status, then the step's answer), or a hang-up that ends the step (the
 * bound, a stop: hookd then ends flip-data). Exit status 128 stands for "did not run to an end". */
static int step_reply(bool hang_up)
{
	int code = 128;
	if (!hang_up) {
		char reply[sizeof(int) + OUTPUT_MAX];
		ssize_t n;
		while ((n = recv(S.out_fd, reply, sizeof reply - 1, 0)) < 0 && errno == EINTR) {}
		int status;
		if (n >= (ssize_t)sizeof status) {
			memcpy(&status, reply, sizeof status);
			memcpy(S.out, reply + sizeof status, (size_t)n - sizeof status); S.out[n - sizeof status] = 0;
			if (status != -1 && WIFEXITED(status)) code = WEXITSTATUS(status);
		}
	}
	epoll_ctl(S.ep, EPOLL_CTL_DEL, S.out_fd, NULL);
	close(S.out_fd); S.out_fd = -1;
	return code;
}

static void connect_done(int status)
{
	long long ms = 0;
	int cause;
	char word[8];
	int fields = sscanf(S.out, "%7s %lld %d", word, &ms, &cause);
	if (fields == 2 && !strcmp(word, "block")) cause = (int)ms;        /* "block CAUSE" */
	if (status == 0 && fields == 2 && !strcmp(word, "ok") && ms >= 0) {
		if (S.retries) note("internet connected after %d retries", S.retries);
		else note("internet connected");
		S.connected_pid = S.pid; S.promoted = true; S.retries = 0; S.blocked = false; S.retry_at = 0; S.cause = 0;
		S.roaming_seen = S.roaming_on;
		S.after_drop_ms = ms / TIME_SCALE; S.stall_step = 0; S.stall_armed = false;
		return;
	}
	S.retries++;
	S.cause = (fields == 3 || (fields == 2 && !strcmp(word, "block"))) ? cause : 0;
	if (fields <= 2 && !strcmp(word, "block")) {
		S.blocked = true; S.retry_at = 0;
		note("internet not available; no retry until the SIM, carrier or registration changes");
	} else if (fields >= 2 && !strcmp(word, "retry") && ms >= 0) {
		S.retry_at = now_ms() + ms / TIME_SCALE;
		note("internet setup failed; retry %d in %lld ms", S.retries, ms);
	} else {
		S.retry_at = now_ms() + BROKEN_RETRY_MS;
		note("ERROR: connect step answered nothing usable (status %d)", status);
	}
}

static void step_done(int status)
{
	enum step step = S.step;
	S.step = NONE;
	wake(false);
	if (step == CONNECT) connect_done(status);
	else if (step == DOWN) {
		if (status) { note("ERROR: internet context not released (status %d)", status); S.down_at = now_ms() + DOWN_RETRY_MS; }
		else { S.connected_pid = 0; S.promoted = false; S.down_at = 0; }
	} else if (step == RECONCILE && status) note("ERROR: context list not re-read (status %d)", status);
	else if (step == SETTINGS) {
		if (status) note("ERROR: data settings not handed to the modem (status %d)", status);
		else S.roaming_seen = S.roaming_on;
	}
}

/* What the phone's mobile data is doing, for Settings (the shared durable writer; only on a change). */
static void report(const char *word)
{
	if (!strcmp(word, S.reported)) return;
	char text[24];
	int n = snprintf(text, sizeof text, "%s\n", word);
	if (flip_write_file(S.report, text, (size_t)n, 0644) != FLIP_WRITE_FAILED)
		snprintf(S.reported, sizeof S.reported, "%s", word);
}

/* The cause is the helper's effective one: the network's answer, or its last for this SIM selection when the modem
 * has only refused locally since (flip-data keeps that for every caller, so the hotspot says the same). */
static const char *failure_word(void)
{
	return S.cause == NOT_SUBSCRIBED ? "no-plan" : S.blocked ? "unavailable" : "retrying";
}

/* -------------------------------------------------------------------------------------------- decisions */
static void stall_check(long long now)
{
	char iface[24];
	unsigned long long tx, rx;
	S.stall_at = 0;
	if (!state_interface(iface, sizeof iface) || !counter(iface, "tx_packets", &tx) || !counter(iface, "rx_packets", &rx)) {
		S.stall_armed = false;
		return;
	}
	if (S.stall_armed && rx == S.rx && tx >= S.tx + STALL_SENT) {
		S.stall_step++;
		note("data stall: %llu packets sent, none received; recovery step %d", tx - S.tx, S.stall_step);
		if (S.stall_step == 1) run_step(RECONCILE);
		else {
			run_step(DOWN);
			S.retry_at = 0;                 /* set up again as soon as it is released (evaluate) */
			S.stall_step = 0;               /* re-register and radio restart are not implemented: start over */
		}
	} else if (rx != S.rx) S.stall_step = 0;
	S.tx = tx; S.rx = rx; S.stall_armed = true;
	S.stall_at = now + (S.display || S.stall_step ? STALL_FAST_MS : STALL_MS);
}

static void evaluate(void)
{
	if (S.watches[STATE_WATCH].fd >= 0 && S.watches[STATE_WATCH].file < 0 && !flip_file_watch_arm(&S.watches[STATE_WATCH]))
		note("ERROR: %s not watched", S.state);
	read_inputs();
	long long now = now_ms();
	bool registered = S.sim == 1 && (S.reg == 1 || S.reg == 5);
	bool hard_off = !S.data_on || S.airplane || S.sim != 1 || (S.reg == 5 && !S.roaming_on);
	bool allowed = !hard_off && registered;
	/* What a fresh attempt depends on: radio adapter, SIM, registration class, carrier selection. */
	char key[sizeof S.key];
	snprintf(key, sizeof key, "%ld %d %d %s", S.pid, S.sim, registered ? S.reg : 0, S.carrier_id);
	if (strcmp(key, S.key) || (allowed && !S.was_allowed)) {
		if (S.retries || S.blocked) note("retry state reset");
		S.retries = 0; S.blocked = false; S.retry_at = 0; S.cause = 0;
		snprintf(S.key, sizeof S.key, "%s", key);
	}
	S.was_allowed = allowed;
	bool ours = S.state_exists && S.connected_pid && S.connected_pid == S.pid;
	if (!S.state_exists && S.connected_pid && !S.step) {
		/* dropped under us (URC 1010 -> reconcile, the hotspot's own release, a stall teardown) */
		note("internet context dropped");
		S.connected_pid = 0; S.promoted = false; S.stall_armed = false;
		if (!S.retry_at) S.retry_at = now + S.after_drop_ms;
	}
	if (S.step) return;                                   /* one step at a time; re-evaluated when it ends */
	if (S.reset_pending) {                                /* even when it came while an attempt was running */
		S.reset_pending = false;
		if (S.blocked || S.retry_at) { note("modem retry count reset: trying again"); S.blocked = false; S.retry_at = 0; }
	}
	/* Stock hands a changed Roaming switch to the modem at once (syncDataSettingsToMd), not at the next setup. */
	if (S.roaming_seen >= 0 && S.roaming_seen != S.roaming_on && S.pid && !S.airplane) { run_step(SETTINGS); return; }
	if (S.tether) { S.linger_at = S.stall_at = 0; return; }   /* the hotspot owns the context */
	if (hard_off) {
		S.linger_at = S.stall_at = 0; S.retry_at = 0; S.stall_armed = false;
		if (S.state_exists && (!S.down_at || now >= S.down_at)) run_step(DOWN);
		return;
	}
	if (S.wifi_up) {
		S.retry_at = 0; S.stall_at = 0; S.stall_armed = false; S.promoted = false;
		if (!S.state_exists) { S.linger_at = 0; return; }
		if (!S.linger_at) S.linger_at = now + LINGER_MS;
		else if (now >= S.linger_at) { S.linger_at = 0; run_step(DOWN); }
		return;
	}
	S.linger_at = 0;
	if (S.down_at && now >= S.down_at) S.down_at = 0;
	if (!allowed) { S.stall_at = 0; return; }             /* searching: the modem keeps or drops the context */
	if (ours && S.promoted) {
		if (!S.stall_at) stall_check(now);                /* arms the first period */
		else if (now >= S.stall_at) stall_check(now);
		return;
	}
	if (S.blocked || (S.retry_at && now < S.retry_at)) return;
	S.retry_at = 0;
	run_step(CONNECT);
}

static void publish_state(void)
{
	bool registered = S.sim == 1 && (S.reg == 1 || S.reg == 5);
	report(!S.data_on ? "off" : S.airplane ? "airplane" : S.sim != 1 ? "no-sim" :
	       S.reg == 5 && !S.roaming_on ? "roaming" : S.tether ? "hotspot" : S.wifi_up ? "wifi" :
	       S.state_exists && S.connected_pid == S.pid && S.promoted ? "connected" : !registered ? "no-service" :
	       S.step == CONNECT ? "connecting" : S.retries || S.blocked ? failure_word() : "connecting");
}

static void arm_timer(void)
{
	long long at = 0;
	long long candidates[] = {S.linger_at, S.retry_at, S.stall_at, S.down_at, S.step ? S.step_deadline : 0};
	for (unsigned i = 0; i < sizeof candidates / sizeof *candidates; i++)
		if (candidates[i] && (!at || candidates[i] < at)) at = candidates[i];
	struct itimerspec spec = {0};
	if (at) {
		long long delta = at - now_ms();
		if (delta < 1) delta = 1;
		spec.it_value.tv_sec = delta / 1000; spec.it_value.tv_nsec = (delta % 1000) * 1000000;
	}
	timerfd_settime(S.tfd, 0, &spec, NULL);
}

/* ------------------------------------------------------------------------------------------------ watches */
/* Every input file is watched by name, never through its directory: /run and /etc/flip hold other files that are
 * rewritten often (the supervisor's own report, the radio's snapshots), and each of them woke this daemon. */
static void watch_inputs(void)
{
	const char *etc[] = {"mobile_data", "data_roaming", "flight_mode", "carrier.json"};
	const char *device[] = {"tether", "display"};
	char paths[WATCHES][PATH_MAX + 16];      /* too long: refused by flip_file_watch_open, and said */
	unsigned n = 0;
	for (unsigned i = 0; i < 4; i++) snprintf(paths[n++], sizeof paths[0], "%s/%s", S.etc, etc[i]);
	for (unsigned i = 0; i < 2; i++) snprintf(paths[n++], sizeof paths[0], "%s/%s", flip_device_directory(), device[i]);
	const char *files[] = {S.status, S.state, S.wifi, S.reset};
	for (unsigned i = 0; i < 4; i++) snprintf(paths[n++], sizeof paths[0], "%s", files[i]);
	for (unsigned i = 0; i < WATCHES; i++) {
		if (S.watches[i].fd >= 0) continue;
		/* The context's state file is made only by this daemon's own step (or the hotspot's, which this daemon
		 * then leaves alone): while it does not exist, /run is not watched for it; see evaluate(). */
		int fd = flip_file_watch_open(&S.watches[i], paths[i], i == STATE_WATCH);
		struct epoll_event ev = {.events = EPOLLIN, .data.fd = fd};
		if (fd < 0 || epoll_ctl(S.ep, EPOLL_CTL_ADD, fd, &ev)) {
			if (fd >= 0) flip_file_watch_close(&S.watches[i]);
			note("ERROR: %s not watched; read again on the next event", paths[i]);
		}
	}
}

/* An input file's watch is readable: true when the file changed (or its watch was lost: then made again). */
static bool watch_ready(int fd)
{
	for (unsigned i = 0; i < WATCHES; i++) {
		if (S.watches[i].fd != fd) continue;
		enum flip_watch_result result = flip_file_watch_read(&S.watches[i]);
		if (result == FLIP_WATCH_FAILED) { flip_file_watch_close(&S.watches[i]); watch_inputs(); }
		return result != FLIP_WATCH_QUIET;
	}
	return false;
}

/* ---------------------------------------------------------------------------------------------------- main */
int main(void)
{
	env_path(S.etc, "FLIP_MOBILE_ETC", "/etc/flip");
	env_path(S.status, "FLIP_MOBILE_STATUS", "/run/flip-modem.sock.status");
	env_path(S.state, "FLIP_MOBILE_STATE", "/run/flip-data-default.json");
	env_path(S.wifi, "FLIP_MOBILE_WIFI", "/run/flip-wifi/network");
	env_path(S.hookd, "FLIP_MOBILE_HOOKD", "/run/flip-hookd.sock");
	env_path(S.net, "FLIP_MOBILE_NET", "/sys/class/net");
	env_path(S.power, "FLIP_MOBILE_POWER", "/sys/power");
	env_path(S.log, "FLIP_MOBILE_LOG", "/dev/kmsg");
	env_path(S.report, "FLIP_MOBILE_REPORT", "/run/flip-mobile-data");
	env_path(S.reset, "FLIP_MOBILE_RESET", "/run/flip-modem.sock.data-retry-reset");
	for (unsigned i = 0; i < WATCHES; i++) S.watches[i].fd = -1;

	sigset_t mask; sigemptyset(&mask);
	sigaddset(&mask, SIGTERM); sigaddset(&mask, SIGINT); sigaddset(&mask, SIGHUP);
	sigprocmask(SIG_BLOCK, &mask, NULL);
	S.sfd = signalfd(-1, &mask, SFD_CLOEXEC | SFD_NONBLOCK);
	S.tfd = timerfd_create(CLOCK_BOOTTIME, TFD_CLOEXEC | TFD_NONBLOCK);
	S.ep = epoll_create1(EPOLL_CLOEXEC);
	if (S.sfd < 0 || S.tfd < 0 || S.ep < 0) { note("ERROR: cannot start"); return 1; }
	int fds[] = {S.sfd, S.tfd};
	for (unsigned i = 0; i < 2; i++) {
		struct epoll_event ev = {.events = EPOLLIN, .data.fd = fds[i]};
		epoll_ctl(S.ep, EPOLL_CTL_ADD, fds[i], &ev);
	}
	watch_inputs();
	note("started");
	evaluate(); publish_state(); arm_timer();
	while (!S.stop) {
		struct epoll_event events[4];
		int n = epoll_wait(S.ep, events, 4, -1);
		if (n < 0 && errno != EINTR) { note("ERROR: wait failed"); break; }
		bool again = false;
		for (int i = 0; i < n; i++) {
			int fd = events[i].data.fd;
			if (fd == S.sfd) {
				struct signalfd_siginfo si;
				while (read(S.sfd, &si, sizeof si) == sizeof si) {
					if (si.ssi_signo == SIGHUP) again = true;
					else S.stop = true;           /* a running step's connection closes with us: hookd ends it */
				}
			} else if (fd == S.tfd) {
				uint64_t ticks; (void)!read(S.tfd, &ticks, sizeof ticks);
				if (S.step && S.out_fd >= 0 && now_ms() >= S.step_deadline) {
					note("ERROR: %s step hung; stopped", step_name[S.step]);
					step_done(step_reply(true));
				}
				again = true;
			} else if (fd == S.out_fd) { step_done(step_reply(false)); again = true; }
			else if (watch_ready(fd)) again = true;
		}
		if (S.stop) continue;
		if (again) { evaluate(); publish_state(); arm_timer(); }
	}
	wake(false);
	note("stopped");
	return 0;
}
