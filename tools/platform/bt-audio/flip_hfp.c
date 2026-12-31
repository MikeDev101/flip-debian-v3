/* flip-hfp: the phone's end of a Bluetooth headset or car kit's calls (HFP audio gateway).
 *
 * BlueZ hands over the RFCOMM channel (Profile1.NewConnection); hfp_ag.c speaks the AT dialogue on it; this program
 * keeps the voice link (SCO) and tells flip-audiod when it is up (`sco ...`, `sco off`), which then moves the call. Every
 * decision is the interface's: which calls there are, whether a call's sound belongs on the headset, and what a button
 * of the headset does. One headset at a time. Nothing runs, and nothing wakes, while none is connected.
 *
 * One SOCK_SEQPACKET connection to the interface while a headset is connected; text, fields separated by tabs:
 *   ->  headset BATTERY KIND ADDRESS NAME     connected, or its battery changed (percent, -1: not said); KIND as flip-audiod's
 *   ->  audio on | off | failed               the voice link; off also when the headset itself let go of it
 *   ->  do answer | hangup | redial | dial NUMBER | dtmf KEY | chld 0..2        each answered:  <-  done RESULT (0, or HFP's error)
 *   ->  volume 0..15                          the headset's own volume keys
 *   <-  calls, then a line for each: INDEX OUTGOING STATE NUMBER NAME (the states of hfp_ag.h; the last two may be empty)
 *   <-  phone SERVICE SIGNAL ROAMING BATTERY OPERATOR (0..5 for signal and battery)
 *   <-  volume 0..15     <-  audio on | off
 * Its close says the headset is gone. Without the interface the headset is refused everything, and asked for again.
 *
 * The voice itself is not here: the modem and the Bluetooth chip exchange it (docs/platform/vortex-v3/BT-CALL-AUDIO.md).
 * Should samples arrive on the link after all, they are dropped and counted in the log: then that path is not in use. */
#define _GNU_SOURCE
#include "hfp_ag.h"
#include "../bt-pairing-agent/dbus_wire.h"
#include "../bt-pairing-agent/bt_pair_proto.h"
#include "../../../build/tools/flip-person.h"
#include "../settings/flip_read_setting.h"
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>

#define BLUEZ "org.bluez"
#define BUS "org.freedesktop.DBus"
#define PROFILE_PATH "/org/flip/bt/handsfree"
#define HFP_AG_UUID "0000111f-0000-1000-8000-00805f9b34fb"
enum { SLC_MS = 20000, AUDIO_MS = 10000, ANSWER_MS = 3000, RING_MS = 3000, UI_RETRY_MS = 1000 };
enum { CVSD = 1, MSBC = 2 };

static struct dbus_conn bus;
static struct dbus_msg message;
static char bluez[128];                              /* its name on the bus; "" while it is not there */
static uint32_t registering, asking_device;          /* the calls whose answers are awaited */

static struct hfp_ag ag;
static struct {
	int fd; char path[192], address[18], name[65]; const char *kind;
	int battery; bool ready;                     /* the service level is up */
	char input[512]; size_t used;                /* not taken yet: a command waits for the interface's word */
} headset = {.fd = -1};
static struct { int fd, listener; enum { VOICE_OFF, VOICE_ASKED, VOICE_CONNECTING, VOICE_ON } state; int codec; unsigned long long bytes; } voice = {.fd = -1, .listener = -1};
static bool wanted;                                  /* the interface wants the sound on the headset */
static int ui = -1;
static long long slc_by, voice_by, answer_by, ring_at, ui_at;     /* 0: not running */

static long long now_ms(void)
{
	struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t);
	return t.tv_sec * 1000LL + t.tv_nsec / 1000000;
}
static const char *setting(const char *name, const char *otherwise)
{
	const char *value = getenv(name);
	return value && value[0] ? value : otherwise;
}
/* TEXT in OUT, cut between two letters where it does not fit */
static void text_fit(char *out, size_t size, const char *text)
{
	size_t n = strlen(text);
	if (n >= size) for (n = size - 1; n && ((unsigned char)text[n] & 0xC0) == 0x80;) n--;
	memcpy(out, text, n);
	out[n] = 0;
}
static void close_fd(int *fd) { if (*fd >= 0) close(*fd); *fd = -1; }

/* ------------------------------------------------------------------------------------- the interface */
static void tell(const char *text)
{
	if (ui >= 0 && send(ui, text, strlen(text), MSG_NOSIGNAL | MSG_DONTWAIT) != (ssize_t)strlen(text))
		shutdown(ui, SHUT_RDWR);             /* its end is read in the loop */
}
static void tell_headset(void)
{
	char text[256];
	snprintf(text, sizeof text, "headset\t%d\t%s\t%s\t%s", headset.battery, headset.kind, headset.address, headset.name);
	tell(text);
}
static void take_input(void);
static void ui_lost(void)
{
	close_fd(&ui);
	ui_at = headset.ready ? now_ms() + UI_RETRY_MS : 0;
	if (ag.waiting) { answer_by = 0; hfp_ag_answer(&ag, 3); take_input(); }
}
static void ui_reach(void)
{
	struct sockaddr_un address = {.sun_family = AF_UNIX};
	const char *path = setting("FLIP_HFP_UI_SOCK", "/run/flip-ui/bt-handsfree");
	struct ucred peer; socklen_t length = sizeof peer;
	ui_at = now_ms() + UI_RETRY_MS;
	if (strlen(path) >= sizeof address.sun_path) return;
	strcpy(address.sun_path, path);
	ui = socket(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
	if (ui < 0 || connect(ui, (struct sockaddr *)&address, sizeof address) ||
	    getsockopt(ui, SOL_SOCKET, SO_PEERCRED, &peer, &length) || (peer.uid != geteuid() && peer.uid != FLIP_PERSON_UID)) {
		close_fd(&ui);
		return;
	}
	ui_at = 0;
	tell_headset();
	if (voice.state == VOICE_ON) tell("audio\ton");
}

/* ------------------------------------------------------------------------------------ the audio service */
static bool audiod(const char *command)
{
	struct sockaddr_un address = {.sun_family = AF_UNIX};
	const char *path = setting("FLIP_AUDIO_SOCK", "/run/flip-audio.sock");
	struct timeval patience = {.tv_sec = 5};
	char answer[64]; size_t used = 0; ssize_t n;
	if (strlen(path) >= sizeof address.sun_path) return false;
	strcpy(address.sun_path, path);
	int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
	bool sent = fd >= 0 && !setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &patience, sizeof patience) &&
		    !connect(fd, (struct sockaddr *)&address, sizeof address) &&
		    send(fd, command, strlen(command), MSG_NOSIGNAL) == (ssize_t)strlen(command);
	while (sent && used < sizeof answer - 1 && (n = read(fd, answer + used, sizeof answer - 1 - used)) > 0) used += (size_t)n;
	answer[used] = 0;
	if (fd >= 0) close(fd);
	return !strcmp(answer, "OK\n");
}

/* ---------------------------------------------------------------------------------------- the voice link */
/* What <bluetooth/sco.h> says; libbluetooth's headers are not needed for these few. */
struct sco_address { sa_family_t family; unsigned char address[6]; };
#ifndef SOL_BLUETOOTH
#define SOL_BLUETOOTH 274
#endif
enum { PROTO_SCO = 2, OPTION_DEFER = 7, OPTION_VOICE = 11, VOICE_CVSD = 0x0060, VOICE_TRANSPARENT = 0x0003 };

static bool voice_codec(int fd, int codec)
{
#ifdef FLIP_HFP_HOST_TEST
	(void)fd; (void)codec; return true;
#else
	unsigned short format = codec == MSBC ? VOICE_TRANSPARENT : VOICE_CVSD;
	return !setsockopt(fd, SOL_BLUETOOTH, OPTION_VOICE, &format, sizeof format);
#endif
}
/* A socket towards the headset, connecting (its name and the test's stand-in), or the listener for links it makes. */
static int voice_socket(int codec, bool listening)
{
#ifdef FLIP_HFP_HOST_TEST
	struct sockaddr_un where = {.sun_family = AF_UNIX};
	snprintf(where.sun_path, sizeof where.sun_path, "%s/%s", getenv("FLIP_HFP_SCO_DIR"), listening ? "phone" : codec == MSBC ? "headset-wb" : "headset-nb");
	int fd = socket(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
	const struct sockaddr *other = (struct sockaddr *)&where; socklen_t length = sizeof where;
	if (listening) unlink(where.sun_path);
	if (fd >= 0 && listening && bind(fd, other, length)) { close(fd); return -1; }
#else
	struct sco_address any = {.family = AF_BLUETOOTH}, peer = any;
	unsigned v[6];
	if (sscanf(headset.address, "%x:%x:%x:%x:%x:%x", &v[5], &v[4], &v[3], &v[2], &v[1], &v[0]) != 6) return -1;
	for (int i = 0; i < 6; i++) peer.address[i] = (unsigned char)v[i];
	int fd = socket(AF_BLUETOOTH, SOCK_SEQPACKET | SOCK_CLOEXEC | SOCK_NONBLOCK, PROTO_SCO), on = 1;
	const struct sockaddr *own = (struct sockaddr *)&any, *other = (struct sockaddr *)&peer; socklen_t length = sizeof any;
	/* the kernel takes "defer" only of a socket that is bound (sco_sock_setsockopt) */
	if (fd >= 0 && (bind(fd, own, length) || (listening && setsockopt(fd, SOL_BLUETOOTH, OPTION_DEFER, &on, sizeof on)))) {
		int error = errno;
		close(fd);
		errno = error;
		return -1;
	}
#endif
	if (fd >= 0 && voice_codec(fd, codec) && (listening ? !listen(fd, 1) :
	    !connect(fd, other, length) || errno == EINPROGRESS)) return fd;
	int error = errno;
	if (fd >= 0) close(fd);
	errno = error;
	return -1;
}

static void voice_end(const char *said)
{
	bool on = voice.state == VOICE_ON;
	if (voice.bytes) fprintf(stderr, "flip-hfp: %llu bytes of voice came to the processor on this link\n", voice.bytes);
	if (on && !audiod("sco off\n")) fprintf(stderr, "flip-hfp: the audio service was not told that the link ended\n");
	close_fd(&voice.fd);                         /* after the call has left the headset */
	voice.state = VOICE_OFF; voice.bytes = 0; voice_by = 0;
	ag.pending_codec = 0;
	if (said) { wanted = false; tell(said); }
}
static void voice_update(void);
static void voice_refused(int error)
{
	fprintf(stderr, "flip-hfp: %s link: %s\n", voice.codec == MSBC ? "wide band" : "voice", strerror(error));
	if (voice.codec != MSBC) { voice_end("audio\tfailed"); return; }
	hfp_ag_narrow_band(&ag);                     /* a chip or headset that cannot after all: the band every one has */
	close_fd(&voice.fd); voice.state = VOICE_OFF;
	voice_update();
}
static void voice_try(int codec)
{
	close_fd(&voice.fd);
	voice.codec = codec;
	voice.fd = voice_socket(codec, false);
	if (voice.fd < 0) { voice_refused(errno); return; }
	voice.state = VOICE_CONNECTING;
	voice_by = now_ms() + AUDIO_MS;
}
static void voice_update(void)
{
	if (!wanted) { if (voice.state != VOICE_OFF) { voice_end(NULL); tell("audio\toff"); } return; }
	if (!headset.ready || voice.state != VOICE_OFF) return;
	voice.state = VOICE_ASKED;
	voice_by = now_ms() + AUDIO_MS;
	if (hfp_ag_audio_connect(&ag)) voice_end("audio\tfailed");      /* else its AUDIO_CONNECT action, now or once the codec is agreed */
}
/* What was said, in the journal, for a headset or car that behaves oddly: FLIP_HFP_TRACE=1. No number or name of a
 * caller: what stands in quotes, after ATD and in AT+VTS is left out, and any five digits in a row. */
static void trace(const char *who, const char *bytes, size_t length)
{
	static int on = -1;
	char text[256]; size_t used = 0; bool quoted = false;
	if (on < 0) on = !strcmp(setting("FLIP_HFP_TRACE", "0"), "1");
	if (!on) return;
	for (size_t i = 0; i < length && used < sizeof text - 2; i++) {
		char c = bytes[i];
		if (c == '"') { quoted = !quoted; text[used++] = c; }
		else if (!quoted) text[used++] = (unsigned char)c < 32 ? ' ' : c;
	}
	text[used] = 0;
	for (const char *const *w = (const char *const[]){"ATD", "AT+VTS=", NULL}; *w; w++) {
		char *secret = strcasestr(text, *w);
		if (secret) secret[strlen(*w)] = 0;
	}
	for (char *at = text; *at; at += strcspn(at, "0123456789")) {
		size_t digits = strspn(at, "0123456789");
		if (digits > 4) memset(at, '#', digits);
		at += digits;
	}
	fprintf(stderr, "flip-hfp: %s:%s%s\n", who, text[0] == ' ' ? "" : " ", text);
}
static void voice_ready(void)                        /* the socket being connected has its answer, or the link has news */
{
	if (voice.state == VOICE_CONNECTING) {
		int error = 0; socklen_t length = sizeof error; char command[128];
		if (getsockopt(voice.fd, SOL_SOCKET, SO_ERROR, &error, &length)) error = errno;
		if (error) { voice_refused(error); return; }
		voice.state = VOICE_ON; voice_by = 0;
		trace("voice link", voice.codec == MSBC ? "wide band" : "narrow band", voice.codec == MSBC ? 9 : 11);
		snprintf(command, sizeof command, "sco %s %s %s%s%s\n", headset.kind, voice.codec == MSBC ? "wb" : "nb",
			 ag.nrec ? "nrec" : "no-nrec", headset.name[0] ? " " : "", headset.name);
		if (!audiod(command)) { voice_end("audio\tfailed"); return; }
		tell("audio\ton");
		return;
	}
	char samples[1024]; ssize_t n;
	while ((n = recv(voice.fd, samples, sizeof samples, MSG_DONTWAIT)) > 0) {
		if (!voice.bytes) fprintf(stderr, "flip-hfp: voice comes to the processor, not to the modem\n");
		voice.bytes += (unsigned long long)n;
	}
	if (n < 0 && (errno == EAGAIN || errno == EINTR)) return;
	voice_end("audio\toff");                     /* the headset took it away, or is out of reach */
}
/* The headset makes the link itself (its button, or an older car kit): taken while there is a call, refused otherwise. */
static void voice_arrives(void)
{
	int fd = accept4(voice.listener, NULL, NULL, SOCK_CLOEXEC | SOCK_NONBLOCK);
	if (fd < 0) return;
#ifndef FLIP_HFP_HOST_TEST
	struct sco_address from; socklen_t length = sizeof from; char address[18] = "";
	if (!getpeername(fd, (struct sockaddr *)&from, &length))
		snprintf(address, sizeof address, "%02X:%02X:%02X:%02X:%02X:%02X", from.address[5], from.address[4], from.address[3],
			 from.address[2], from.address[1], from.address[0]);
	bool ours = !strcmp(address, headset.address);
#else
	bool ours = true;
#endif
	int codec = ag.codec == MSBC ? MSBC : CVSD; char go;
	if (!ours || !ag.ncalls || voice.state == VOICE_ON || !voice_codec(fd, codec)) { close(fd); return; }
	(void)!read(fd, &go, 1);                     /* a deferred link is accepted by the first read of it */
	close_fd(&voice.fd);
	voice.fd = fd; voice.codec = codec; voice.state = VOICE_CONNECTING; voice_by = now_ms() + AUDIO_MS;
	wanted = true;
}

/* ------------------------------------------------------------------------------------------- the headset */
static void to_headset(void *unused, const char *bytes, size_t length)
{
	(void)unused;
	trace("phone", bytes, length);
	if (headset.fd >= 0 && send(headset.fd, bytes, length, MSG_NOSIGNAL | MSG_DONTWAIT) != (ssize_t)length)
		shutdown(headset.fd, SHUT_RDWR);     /* half a line would garble the rest: its end is read in the loop */
}
static int asked(void *unused, enum hfp_action what, int value, const char *number)
{
	static const char *const verbs[] = {[HFP_DO_ANSWER] = "answer", [HFP_DO_HANGUP] = "hangup", [HFP_DO_REDIAL] = "redial"};
	char text[96];
	(void)unused;
	switch (what) {
	case HFP_DO_HEADSET_BATTERY:
		if (headset.battery != value) { headset.battery = value; if (headset.ready) tell_headset(); }
		return 0;
	case HFP_DO_SPEAKER_GAIN: snprintf(text, sizeof text, "volume\t%d", value); tell(text); return 0;
	case HFP_DO_MIC_GAIN: case HFP_DO_NREC_OFF: return 0;       /* the gain is the headset's; the other goes with `sco` */
	case HFP_DO_AUDIO_CONNECT:                   /* the codec is agreed, whichever side asked for the link */
		if (!ag.ncalls) return 3;
		if (voice.state < VOICE_CONNECTING) { wanted = true; voice_try(value); }
		return 0;
	case HFP_DO_DIAL: snprintf(text, sizeof text, "do\tdial\t%s", number); break;
	case HFP_DO_DTMF: snprintf(text, sizeof text, "do\tdtmf\t%c", value); break;
	case HFP_DO_CHLD: snprintf(text, sizeof text, "do\tchld\t%d", value); break;
	default: snprintf(text, sizeof text, "do\t%s", verbs[what]);
	}
	if (ui < 0) return 3;
	tell(text);
	answer_by = now_ms() + ANSWER_MS;
	return HFP_LATER;
}
static const struct hfp_ag_ops ops = {to_headset, asked};

static void headset_gone(void)
{
	if (headset.fd < 0) return;
	wanted = false;
	voice_end(NULL);
	close_fd(&headset.fd); close_fd(&voice.listener); close_fd(&ui);
	fprintf(stderr, "flip-hfp: headset disconnected\n");
	headset.ready = false; headset.used = 0; ag.waiting = 0;
	slc_by = answer_by = ring_at = ui_at = 0;
}
static void take_input(void)
{
	size_t taken = hfp_ag_input(&ag, headset.input, headset.used);
	memmove(headset.input, headset.input + taken, headset.used -= taken);
	if (!ag.slc || headset.ready || headset.fd < 0) return;
	headset.ready = true; slc_by = 0;
	voice.listener = voice_socket(CVSD, true);
	if (voice.listener < 0) fprintf(stderr, "flip-hfp: voice links from the headset: %s\n", strerror(errno));
	fprintf(stderr, "flip-hfp: headset ready\n");
	ui_reach();
}
static void headset_speaks(void)
{
	ssize_t n = read(headset.fd, headset.input + headset.used, sizeof headset.input - headset.used);
	if (n < 0 && (errno == EAGAIN || errno == EINTR)) return;
	if (n <= 0) { headset_gone(); return; }
	trace("headset", headset.input + headset.used, (size_t)n);
	headset.used += (size_t)n;
	take_input();
}

/* ------------------------------------------------------------------------------ what the interface says */
static char *field(char **from) { char *value = strsep(from, "\t"); return value ? value : ""; }

static void calls_said(char *lines)
{
	struct hfp_call calls[HFP_AG_MAX_CALLS]; int n = 0; bool rings = false;
	for (char *line; (line = strsep(&lines, "\n")) && n < HFP_AG_MAX_CALLS;) {
		if (!line[0]) continue;
		struct hfp_call *c = &calls[n];
		c->index = atoi(field(&line)); c->outgoing = atoi(field(&line)) == 1;
		int state = atoi(field(&line));
		snprintf(c->number, sizeof c->number, "%.32s", field(&line));
		text_fit(c->name, sizeof c->name, field(&line));
		if (c->index < 1 || state < HFP_ACTIVE || state > HFP_WAITING) continue;
		c->state = (enum hfp_call_state)state;
		rings |= state == HFP_INCOMING;
		n++;
	}
	hfp_ag_calls(&ag, calls, n);
	if (rings && !ring_at) { hfp_ag_ring_tick(&ag); ring_at = now_ms() + RING_MS; }
	else if (!rings) ring_at = 0;
}
static void ui_speaks(void)
{
	char text[2048], *rest = text;
	ssize_t n = recv(ui, text, sizeof text - 1, 0);
	if (n < 0 && (errno == EAGAIN || errno == EINTR)) return;
	if (n <= 0) { ui_lost(); return; }
	text[n] = 0;
	if (!strncmp(text, "calls", 5) && (text[5] == '\n' || !text[5])) { calls_said(text + 5); return; }
	const char *word = field(&rest);
	if (!strcmp(word, "phone")) {
		int service = atoi(field(&rest)), signal = atoi(field(&rest)), roaming = atoi(field(&rest)), battery = atoi(field(&rest));
		hfp_ag_network(&ag, service, signal, roaming, field(&rest));
		hfp_ag_battery(&ag, battery);
	} else if (!strcmp(word, "volume")) hfp_ag_speaker_volume(&ag, atoi(field(&rest)));
	else if (!strcmp(word, "audio")) { wanted = !strcmp(field(&rest), "on"); voice_update(); }
	else if (!strcmp(word, "done") && ag.waiting) { answer_by = 0; hfp_ag_answer(&ag, atoi(field(&rest))); take_input(); }
}

/* ------------------------------------------------------------------------------------------- the bus */
static uint32_t request(struct dbus_writer *w, size_t fields, size_t body)
{
	uint32_t serial = 0;
	return dbus_build_finish(w, fields, body) && !dbus_conn_send(&bus, w, 3000, &serial) ? serial : 0;
}
static uint32_t call_text(const char *to, const char *path, const char *interface, const char *method, const char *text)
{
	struct dbus_writer w; size_t fields = 0, body = 0;
	dbus_build_method_call_begin(&w, DBUS_FLAG_NO_AUTO_START, to, path, interface, method, "s", &fields, &body);
	dbus_write_str(&w, text);
	return request(&w, fields, body);
}
static void answer(const char *error)                /* to `message` */
{
	struct dbus_writer w; size_t fields = 0, body = 0;
	if (error) dbus_build_error_begin(&w, message.sender, message.serial, error, "");
	else {
		dbus_build_method_return_begin(&w, message.sender, message.serial, "", &fields, &body);
		if (!dbus_build_finish(&w, fields, body)) return;
	}
	dbus_conn_send(&bus, &w, 2000, NULL);
}
static void option(struct dbus_writer *w, const char *name) { dbus_write_align(w, 8); dbus_write_str(w, name); }
static void register_profile(void)
{
	struct dbus_writer w; size_t fields = 0, body = 0, start;
	bool wide = flip_read_setting_int(setting("FLIP_HFP_WIDEBAND", "/etc/flip/bt_wideband"), 0) == 1;
	dbus_build_method_call_begin(&w, DBUS_FLAG_NO_AUTO_START, BLUEZ, "/org/bluez", BLUEZ ".ProfileManager1", "RegisterProfile", "osa{sv}", &fields, &body);
	dbus_write_objpath(&w, PROFILE_PATH); dbus_write_str(&w, HFP_AG_UUID);
	size_t length = dbus_write_array_begin(&w, 8, &start);
	option(&w, "Version"); dbus_write_sig(&w, "q"); dbus_write_u16(&w, 0x0107);
	option(&w, "Features"); dbus_write_sig(&w, "q"); dbus_write_u16(&w, wide ? 0x23 : 0x03);  /* three-way calls, echo canceller, wide band */
	option(&w, "AutoConnect"); dbus_write_variant_bool(&w, true);
	dbus_write_array_end(&w, length, start);
	registering = request(&w, fields, body);
}
/* The device behind PATH: its name and class, which say how the audio service calls it. */
static void device_said(void)
{
	struct dbus_reader r; size_t end; const char *key, *signature, *text; uint32_t class = 0;
	dbus_reader_init_body(&r, &message);
	if (strcmp(message.signature, "a{sv}") || !dbus_read_array_begin(&r, 8, &end)) return;
	while (r.pos < end && dbus_read_align(&r, 8) && dbus_read_str(&r, &key, NULL) && dbus_read_sig(&r, &signature)) {
		if (!strcmp(key, "Alias") && !strcmp(signature, "s")) {
			if (!dbus_read_str(&r, &text, NULL)) return;
			char raw[256], clean[BT_NAME_MAX_LEN + 1];
			snprintf(raw, sizeof raw, "%s", text);
			bt_sanitize_name(raw, headset.address, clean, sizeof clean);
			for (char *c = clean; *c; c++) if (strchr(";=\t", *c)) *c = ' ';       /* what separates, here and in the audio service */
			text_fit(headset.name, sizeof headset.name, clean);
		} else if (!strcmp(key, "Class") && !strcmp(signature, "u")) {
			if (!dbus_read_u32(&r, &class)) return;
		} else if (!dbus_skip_signature(&r, &signature, 0)) return;
	}
	/* stock's BtHelper: wearable headset and hands-free 0x20, car audio 0x40, anything else 0x10 */
	class &= 0x1ffc;
	headset.kind = class == 0x0404 || class == 0x0408 ? "headset" : class == 0x0420 ? "carkit" : "sco";
	if (headset.ready) tell_headset();
}
static void new_connection(void)
{
	struct dbus_reader r; const char *path, *device; int fd = message.passed_fd;
	message.passed_fd = -1;
	dbus_reader_init_body(&r, &message);
	bool good = fd >= 0 && !strncmp(message.signature, "oh", 2) && dbus_read_objpath(&r, &path) && strlen(path) < sizeof headset.path &&
		    (device = strstr(path, "/dev_")) && strlen(device) == 22;
	if (!good || headset.fd >= 0) {
		if (fd >= 0) close(fd);
		answer(BLUEZ ".Error.Rejected");
		return;
	}
	snprintf(headset.path, sizeof headset.path, "%s", path);
	snprintf(headset.address, sizeof headset.address, "%s", device + 5);
	for (char *c = headset.address; *c; c++) if (*c == '_') *c = ':';
	headset.fd = fd; headset.battery = -1; headset.kind = "sco"; headset.name[0] = 0;
	fcntl(fd, F_SETFL, O_NONBLOCK);
	hfp_ag_init(&ag, &ops, NULL, 1, flip_read_setting_int(setting("FLIP_HFP_WIDEBAND", "/etc/flip/bt_wideband"), 0) == 1);
	slc_by = now_ms() + SLC_MS;
	answer(NULL);
	asking_device = call_text(BLUEZ, headset.path, BUS ".Properties", "GetAll", BLUEZ ".Device1");
	fprintf(stderr, "flip-hfp: headset connected\n");
}
static bool handle(void)                             /* false: BlueZ takes no profile from us */
{
	struct dbus_reader r; const char *name, *before, *after, *path;
	dbus_reader_init_body(&r, &message);
	if (message.type == DBUS_TYPE_SIGNAL) {
		if (strcmp(message.sender, BUS) || strcmp(message.member, "NameOwnerChanged") || !dbus_read_str(&r, &name, NULL) ||
		    !dbus_read_str(&r, &before, NULL) || !dbus_read_str(&r, &after, NULL) || strcmp(name, BLUEZ)) return true;
		headset_gone();                      /* bluetoothd closes its channels when it goes, or they are dead */
		bluez[0] = 0;
		if (after[0]) register_profile();
	} else if (message.type == DBUS_TYPE_METHOD_CALL) {
		if (!bluez[0] || strcmp(message.sender, bluez) || strcmp(message.path, PROFILE_PATH)) answer(BUS ".Error.AccessDenied");
		else if (!strcmp(message.member, "NewConnection")) new_connection();
		else {
			if (!strcmp(message.member, "RequestDisconnection") && dbus_read_objpath(&r, &path) && !strcmp(path, headset.path)) headset_gone();
			answer(NULL);
		}
	} else if (registering && message.reply_serial == registering) {
		registering = 0;
		if (message.type == DBUS_TYPE_METHOD_RETURN) snprintf(bluez, sizeof bluez, "%s", message.sender);
		else if (strcmp(message.error_name, BUS ".Error.ServiceUnknown") && strcmp(message.error_name, BUS ".Error.NameHasNoOwner")) {
			fprintf(stderr, "flip-hfp: BlueZ refused the profile: %s\n", message.error_name);
			return false;
		}                                    /* BlueZ is not there: its NameOwnerChanged brings the next try */
	} else if (asking_device && message.reply_serial == asking_device) {
		asking_device = 0;
		if (message.type == DBUS_TYPE_METHOD_RETURN) device_said();
	}
	if (message.passed_fd >= 0) close(message.passed_fd);
	return true;
}

/* --------------------------------------------------------------------------------------------- the loop */
static int until_next(void)
{
	const long long all[] = {slc_by, voice_by, answer_by, ring_at, ui_at}; long long first = 0;
	for (unsigned i = 0; i < sizeof all / sizeof *all; i++) if (all[i] && (!first || all[i] < first)) first = all[i];
	if (!first) return -1;
	first -= now_ms();
	return first > 0 ? (int)first : 0;
}
static void deadlines(void)
{
	long long now = now_ms();
	if (slc_by && now >= slc_by) { fprintf(stderr, "flip-hfp: the headset does not speak\n"); headset_gone(); }
	if (voice_by && now >= voice_by) { fprintf(stderr, "flip-hfp: no voice link in time\n"); voice_end("audio\tfailed"); }
	if (answer_by && now >= answer_by) { answer_by = 0; hfp_ag_answer(&ag, 3); take_input(); }
	if (ring_at && now >= ring_at) { hfp_ag_ring_tick(&ag); ring_at = now + RING_MS; }
	if (ui_at && now >= ui_at) ui_reach();
}

int main(void)
{
	signal(SIGPIPE, SIG_IGN);
	if (dbus_conn_open_fds(&bus, NULL, 5000)) { fprintf(stderr, "flip-hfp: no system bus\n"); return 1; }
	if (!call_text(BUS, "/org/freedesktop/DBus", BUS, "AddMatch",
		       "type='signal',sender='" BUS "',member='NameOwnerChanged',arg0='" BLUEZ "'")) return 1;
	audiod("sco off\n");                         /* whatever an instance that crashed left on */
	register_profile();
	for (;;) {
		int got;
		while ((got = dbus_conn_pop_msg(&bus, &message)) > 0) if (!handle()) return 1;
		if (got < 0) break;
		enum { AT_BUS, AT_UI, AT_HEADSET, AT_VOICE, AT_LISTENER, ENDS };
		struct pollfd ready[ENDS] = {{bus.fd, POLLIN, 0}, {ui, POLLIN, 0}, {ag.waiting ? -1 : headset.fd, POLLIN, 0},
			{voice.fd, voice.state == VOICE_CONNECTING ? POLLOUT : POLLIN, 0}, {voice.listener, POLLIN, 0}};
		if (poll(ready, ENDS, until_next()) < 0) { if (errno == EINTR) continue; break; }
		/* Each only if its descriptor is still the one that was asked about: what comes first may have closed it. */
		if (ready[AT_BUS].revents && dbus_conn_pump_rx(&bus) < 0) break;
		if (ready[AT_UI].revents && ui == ready[AT_UI].fd) ui_speaks();
		if (ready[AT_HEADSET].revents && headset.fd == ready[AT_HEADSET].fd) headset_speaks();
		if (ready[AT_VOICE].revents && voice.fd == ready[AT_VOICE].fd) voice_ready();
		if (ready[AT_LISTENER].revents && voice.listener == ready[AT_LISTENER].fd) voice_arrives();
		deadlines();
	}
	headset_gone();
	fprintf(stderr, "flip-hfp: the bus went away\n");
	return 1;
}
