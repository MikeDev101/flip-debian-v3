/* The GUI's hand-over to flip-hookd (docs/platform/privileges.md, step 3): the programs the GUI may have run with
 * root's rights, and the client that hands one over. One table for both sides: the GUI hands over exactly the
 * programs listed here, flip-hookd runs exactly those (with the first arguments listed).
 *
 * A hand-over is one SOCK_SEQPACKET message on the GUI's socket, NUL-separated: the number of entries that follow as
 * the argument list (decimal), the program's name and its arguments (any of them may be empty: a picture message
 * without text has an empty body), then NAME=VALUE entries for the variables its table entry names,
 * with the caller's standard input, output and error (and the extra descriptors its entry names, which the program
 * gets as 3 and 4: flip-bt-pair's pairing socket, the camera's control socket and frame memory) as SCM_RIGHTS. The
 * reply is the wait status (int), or -1 when refused or not started. Closing the connection ends the program. */
#ifndef FLIP_UI_HOOK_H
#define FLIP_UI_HOOK_H
#include "flip-person.h"
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <unistd.h>

#define UI_HOOK_SOCKET "/run/flip-ui-hook.sock"
#define UI_HOOK_MAX_ARGS 48          /* flip-message send: up to 17; the media parser: up to 40 */
#define UI_HOOK_MAX_MESSAGE 73728       /* a message body: up to 16000 characters (the composer's limit), UTF-8 */

enum ui_hook_rule {
	UI_HOOK_VERBS,          /* our own helper: its first argument one of the GUI's verbs ("" = none at all); the rest
	                         * any (a message's body has newlines and runs long; it reaches the helper as argv, no
	                         * shell between, and the helper parses and refuses its own), within the request */
	UI_HOOK_NONE,           /* no arguments at all */
	UI_HOOK_EXACT,          /* exactly the GUI's one use (tools not ours, with a wide command surface) */
	UI_HOOK_ANY,            /* any arguments: a program that runs without privileges (the media parser) */
};
struct ui_hook_program {
	const char *name, *path; enum ui_hook_rule rule;
	const char *const *list;         /* VERBS: the first arguments; EXACT: the whole argument list */
	const char *const *environment;  /* the variables the caller may pass (NULL: none) */
	int terminal;                    /* runs as the session leader of its descriptor 0, a terminal (the Terminal's login) */
	int descriptors;                 /* extra descriptors after 0, 1 and 2: the program's 3 (and 4) */
	unsigned uid;                    /* runs as this user and group, no other groups, no new privileges, bounded
	                                  * (0: root). Any served caller may ask: it holds more than the program gets. */
};

/* Each helper's verbs are the ones the GUI starts it with (build/gui); the helper's others (flip-sms
 * ingest, flip-flight emergency-off, flip-call route, ...) stay out of the GUI's reach. */
#define UI_HOOK_LIST(name, ...) static const char *const name[] = {__VA_ARGS__, NULL}
UI_HOOK_LIST(ui_hook_wifi, "up", "down", "scan", "saved", "forget", "join", "connect", "reconnect");
UI_HOOK_LIST(ui_hook_hotspot, "status", "start", "stop", "set");
UI_HOOK_LIST(ui_hook_usb, "set");
UI_HOOK_LIST(ui_hook_bt, "up", "down");
UI_HOOK_LIST(ui_hook_bt_tether, "set");
UI_HOOK_LIST(ui_hook_bt_peers, "scan", "list", "saved", "targets", "visible", "autoconnect", "pair", "connect", "disconnect", "forget");
UI_HOOK_LIST(ui_hook_flight, "apply");
UI_HOOK_LIST(ui_hook_nitz, "--apply", "--set-time", "--set-zone");
UI_HOOK_LIST(ui_hook_modem, "-c-");
UI_HOOK_LIST(ui_hook_call, "dial", "answer", "hangup", "receiver", "speaker", "hold", "resume", "swap");
UI_HOOK_LIST(ui_hook_sms, "delete");
UI_HOOK_LIST(ui_hook_identity, "", "status", "label");   /* About phone; label: the E-Label (*#07#) */
/* flip-message: only these reach the modem; its other verbs touch only the person's store (the GUI's user's) */
UI_HOOK_LIST(ui_hook_message, "send", "resend", "download");
/* visual voicemail; not "texts": the carrier's, from the message store */
UI_HOOK_LIST(ui_hook_vvm, "open", "on", "again", "off", "heard", "delete");
UI_HOOK_LIST(ui_hook_wpa, "-i", "wlan0", "status");
/* the camera's owner (root: it starts the stock camera HAL): its control socket and frame memory as 3 and 4 */
UI_HOOK_LIST(ui_hook_camera, "3", "4");
/* the browser's starter: the same two, and the picture's size (flip-web-protocol.h); it runs Firefox as flip-web */
UI_HOOK_LIST(ui_hook_browser, "3", "4", "240", "272");
/* the Terminal's root shell (its shells are root's): login on the Terminal's pty */
UI_HOOK_LIST(ui_hook_login, "-p", "-f", "root");
UI_HOOK_LIST(ui_hook_terminal_environment, "TERM", "FLIPTERM", "FLIP_MENU_RAN", "COLUMNS", "LINES");

static const struct ui_hook_program ui_hook_programs[] = {
	{.name = "flip-wifi", .path = "/usr/local/sbin/flip-wifi", .rule = UI_HOOK_VERBS, .list = ui_hook_wifi},
	{.name = "flip-hotspot", .path = "/usr/local/sbin/flip-hotspot", .rule = UI_HOOK_VERBS, .list = ui_hook_hotspot},
	{.name = "flip-usb", .path = "/usr/local/sbin/flip-usb", .rule = UI_HOOK_VERBS, .list = ui_hook_usb},
	{.name = "flip-bt", .path = "/usr/local/sbin/flip-bt", .rule = UI_HOOK_VERBS, .list = ui_hook_bt},
	{.name = "flip-bt-tether", .path = "/usr/local/sbin/flip-bt-tether", .rule = UI_HOOK_VERBS, .list = ui_hook_bt_tether},
	{.name = "flip-bt-peers", .path = "/usr/local/sbin/flip-bt-peers", .rule = UI_HOOK_VERBS, .list = ui_hook_bt_peers},
	{.name = "flip-bt-pair", .path = "/usr/local/sbin/flip-bt-pair", .rule = UI_HOOK_NONE, .descriptors = 1},
	{.name = "wpa_cli", .path = "/usr/sbin/wpa_cli", .rule = UI_HOOK_EXACT, .list = ui_hook_wpa},
	{.name = "flip-flight", .path = "/usr/local/sbin/flip-flight", .rule = UI_HOOK_VERBS, .list = ui_hook_flight},
	{.name = "flip-nitz", .path = "/usr/local/sbin/flip-nitz", .rule = UI_HOOK_VERBS, .list = ui_hook_nitz},
	{.name = "flip-modemd", .path = "/usr/local/sbin/flip-modemd", .rule = UI_HOOK_VERBS, .list = ui_hook_modem},
	{.name = "flip-call", .path = "/usr/local/sbin/flip-call", .rule = UI_HOOK_VERBS, .list = ui_hook_call},
	{.name = "flip-sms", .path = "/usr/local/sbin/flip-sms", .rule = UI_HOOK_VERBS, .list = ui_hook_sms},
	{.name = "flip-device-identity", .path = "/usr/local/sbin/flip-device-identity", .rule = UI_HOOK_VERBS,
	 .list = ui_hook_identity},
	{.name = "flip-voicemail-number", .path = "/usr/local/sbin/flip-voicemail-number", .rule = UI_HOOK_NONE},
	{.name = "flip-vvm", .path = "/usr/local/sbin/flip-vvm", .rule = UI_HOOK_VERBS, .list = ui_hook_vvm},
	{.name = "flip-settings-info", .path = "/usr/local/sbin/flip-settings-info", .rule = UI_HOOK_NONE},
	{.name = "flip-message", .path = "/usr/local/sbin/flip-message", .rule = UI_HOOK_VERBS, .list = ui_hook_message},
	{.name = "reboot", .path = "/usr/sbin/reboot", .rule = UI_HOOK_NONE},
	{.name = "poweroff", .path = "/usr/sbin/poweroff", .rule = UI_HOOK_NONE},
	{.name = "/bin/login", .path = "/bin/login", .rule = UI_HOOK_EXACT, .list = ui_hook_login,
	 .environment = ui_hook_terminal_environment, .terminal = 1},
	{.name = "flip-camera", .path = "/usr/local/sbin/flip-camera", .rule = UI_HOOK_EXACT, .list = ui_hook_camera,
	 .descriptors = 2},
	{.name = "flip-browser", .path = "/usr/local/sbin/flip-browser", .rule = UI_HOOK_EXACT, .list = ui_hook_browser,
	 .descriptors = 2},
	/* the media parser, not root: its own user, so a crafted picture or sound reaches nothing but what it is given:
	 * the file as descriptor 3 (`-fd 3 -i fd:`) and the output as 4 (`-fd 4 fd:`, or /dev/null and its standard
	 * output) */
	{.name = "flip-ffmpeg", .path = "/usr/local/bin/flip-ffmpeg", .rule = UI_HOOK_ANY, .descriptors = 2,
	 .uid = FLIP_PARSE_UID},
	/* internet radio (flip-music live): receives and decodes a station as the same user, so what a stranger's server
	 * sends reaches nothing either. Its bound of CPU time is hours of radio; past it the station is joined again. */
	{.name = "flip-ffmpeg-live", .path = "/usr/local/bin/flip-ffmpeg-live", .rule = UI_HOOK_ANY, .uid = FLIP_PARSE_UID},
};

static inline int ui_hook_listed(const char *const *list, const char *word)
{
	for (; *list; list++) if (!strcmp(*list, word ? word : "")) return 1;
	return 0;
}

/* The table's entry for ARGV (the GUI's own argument list, the bare program name first) when the GUI hands it over;
 * NULL when the GUI runs it itself (flip-message's store verbs: they touch only the person's own data). */
static inline const struct ui_hook_program *ui_hook_find(char *const *argv)
{
	for (size_t i = 0; i < sizeof ui_hook_programs / sizeof *ui_hook_programs; i++) {
		const struct ui_hook_program *p = &ui_hook_programs[i];
		if (strcmp(argv[0], p->name)) continue;
		if (!strcmp(p->name, "flip-message") && !ui_hook_listed(ui_hook_message, argv[1])) return NULL;
		return p;
	}
	return NULL;
}

static inline int ui_hook_printable(const char *text, size_t limit)
{
	size_t length = strlen(text);
	if (length > limit) return 0;
	for (size_t k = 0; k < length; k++) if ((unsigned char)text[k] < 0x20 || text[k] == 0x7f) return 0;
	return 1;
}

/* The table's entry flip-hookd runs for the GUI's ARGV (ARGC entries) and environment ENV (ENVC "NAME=VALUE"), or
 * NULL when refused: a listed program and its rule, at most UI_HOOK_MAX_ARGS arguments; only the variables its entry
 * names, each once, values printable and at most 64 bytes. (A rule of printable arguments of at most 256 bytes
 * would refuse real messages.) */
static inline const struct ui_hook_program *ui_hook_allowed(int argc, char *const *argv, int envc, char *const *env)
{
	const struct ui_hook_program *p = argc ? ui_hook_find(argv) : NULL;
	if (!p || argc - 1 > UI_HOOK_MAX_ARGS || (envc && !p->environment)) return NULL;
	for (int e = 0; e < envc; e++) {
		const char *equals = strchr(env[e], '='), *const *name = p->environment;
		for (; equals && *name; name++)
			if (strlen(*name) == (size_t)(equals - env[e]) && !strncmp(env[e], *name, (size_t)(equals - env[e]))) break;
		if (!equals || !*name || !ui_hook_printable(equals + 1, 64)) return NULL;
		for (int earlier = 0; earlier < e; earlier++)
			if (!strncmp(env[earlier], env[e], (size_t)(equals - env[e]) + 1)) return NULL;
	}
	if (p->rule == UI_HOOK_NONE) return argc == 1 ? p : NULL;
	if (p->rule == UI_HOOK_ANY) return p;
	if (p->rule == UI_HOOK_EXACT) {
		int i = 0;
		for (; p->list[i]; i++) if (i + 1 >= argc || strcmp(argv[i + 1], p->list[i])) return NULL;
		return argc == i + 1 ? p : NULL;
	}
	return ui_hook_listed(p->list, argc > 1 ? argv[1] : NULL) ? p : NULL;
}

/* Hand ARGV over with this process's descriptors 0, 1 and 2 and the EXTRAS descriptors EXTRA (the program's 3, 4);
 * wait for the program; its wait status, or -1 when refused, not started or the broker is unreachable. */
static inline int ui_hook_run(char *const *argv, const int *extra, int extras)
{
	const char *path = getenv("FLIP_UI_HOOK_SOCKET");
	struct sockaddr_un address = {.sun_family = AF_UNIX};
	if (!path) path = UI_HOOK_SOCKET;
	if (strlen(path) >= sizeof address.sun_path) return -1;
	strcpy(address.sun_path, path);
	char message[UI_HOOK_MAX_MESSAGE]; size_t length = 0;
	int entries = 0;
	while (argv[entries]) entries++;
	if (entries > UI_HOOK_MAX_ARGS + 1) return -1;
	length = (size_t)snprintf(message, sizeof message, "%d", entries) + 1;
	for (int i = 0; argv[i]; i++) {
		size_t n = strlen(argv[i]) + 1;
		if (i >= UI_HOOK_MAX_ARGS + 1 || length + n > sizeof message) return -1;
		memcpy(message + length, argv[i], n); length += n;
	}
	const struct ui_hook_program *entry = ui_hook_find(argv);
	if (entry && entry->environment) {          /* the variables it may take that are set */
		for (const char *const *name = entry->environment; *name; name++) {
			const char *value = getenv(*name);
			if (!value) continue;
			size_t n = strlen(*name) + 1 + strlen(value) + 1;
			if (length + n > sizeof message) return -1;
			length += (size_t)snprintf(message + length, n, "%s=%s", *name, value) + 1;
		}
	}
	if (extras < 0 || extras > 2) return -1;
	int fds[5] = {0, 1, 2, extras > 0 ? extra[0] : -1, extras > 1 ? extra[1] : -1}, count = 3 + extras;
	union { char buffer[CMSG_SPACE(sizeof fds)]; struct cmsghdr align; } control;
	memset(&control, 0, sizeof control);
	struct iovec part = {message, length};
	struct msghdr request = {.msg_iov = &part, .msg_iovlen = 1, .msg_control = control.buffer,
				 .msg_controllen = CMSG_SPACE(count * sizeof(int))};
	struct cmsghdr *header = CMSG_FIRSTHDR(&request);
	header->cmsg_level = SOL_SOCKET; header->cmsg_type = SCM_RIGHTS; header->cmsg_len = CMSG_LEN(count * sizeof(int));
	memcpy(CMSG_DATA(header), fds, count * sizeof(int));
	int connection = socket(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0);
	if (connection < 0) return -1;
	int status = -1;
	if (!connect(connection, (struct sockaddr *)&address, sizeof address) &&
	    sendmsg(connection, &request, MSG_NOSIGNAL) == (ssize_t)length) {
		ssize_t n;
		do n = recv(connection, &status, sizeof status, 0); while (n < 0 && errno == EINTR);
		if (n != (ssize_t)sizeof status) status = -1;
	}
	close(connection);
	return status;
}

/* The exit code a process ends with to report STATUS (as a shell reports a child's): -1 → 126. */
static inline int ui_hook_exit_code(int status)
{
	if (status == -1) return 126;
	if (WIFEXITED(status)) return WEXITSTATUS(status);
	if (WIFSIGNALED(status)) return 128 + WTERMSIG(status);
	return 126;
}
/* The media parser on INPUT, writing OUTPUT, from a forked child that becomes its stand-in (never returns): flip-hookd
 * runs flip-ffmpeg as its own user with this child's standard descriptors and those two as its 3 and 4, so a crafted
 * file reaches nothing else (ARGV[0] "flip-ffmpeg"; its arguments say `-fd 3 -i fd:`, and `-fd 4 fd:` or pipe:1).
 * Ending this child ends the parser. FLIP_FFMPEG (tests): a decoder run directly on the same descriptors. */
static inline void ui_hook_parse(char *const *argv, int input, int output)
{
	const char *direct = getenv("FLIP_FFMPEG");
	if (!direct) _exit(ui_hook_exit_code(ui_hook_run(argv, (int[]){input, output}, 2)));
	int in = fcntl(input, F_DUPFD_CLOEXEC, 5), out = fcntl(output, F_DUPFD_CLOEXEC, 5);
	if (in < 0 || out < 0 || dup2(in, 3) < 0 || dup2(out, 4) < 0) _exit(127);
	execv(direct, argv);
	_exit(127);
}

#endif
