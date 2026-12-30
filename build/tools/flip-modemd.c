// flip-modemd: owns the modem AT port; serialises commands from clients and
// publishes unsolicited result codes (URCs).
//
//   flip-modemd [/dev/ttyC0] [/run/flip-modem.sock]      daemon
//   flip-modemd TTY SOCK IMS DATA RADIO NOTIFY NW       stock CMUX channels
//   flip-modemd -c 'AT+CSQ'                              client: one command
//   flip-modemd -c-                                      client: one command from stdin (private values)
//   flip-modemd -s NUMBER 'text'                         client: send SMS
//
// Clients connect to the UNIX stream socket, send ONE command line (e.g.
// "AT+CSQ"), and receive the modem's response lines up to and including the
// final OK / ERROR / +CME ERROR / +CMS ERROR (or "TIMEOUT"), then EOF.
// SMS encoding and multipart submission live in flip-sms; -s delegates to it.
// Lines that arrive while no command is pending are URCs: appended to
// /run/flip-modem.events as "<unix-time> <line>" and passed to the hook
// /etc/flip/modem-event (argv[1] = the line) if it is executable.
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <termios.h>
#include <time.h>
#include <unistd.h>

/* Dial guard (tools/telephony/dial-guard): while a policy file exists, only the fixed non-originating command
 * shapes reach the modem. This legacy frontend holds no current emergency list, so it refuses EVERY call and text
 * while armed, listed or not (flip-rild, which has the radio's list, is the path that lets listed numbers through). */
#include "../../tools/telephony/dial-guard/dial_guard.h"
#include "../../tools/telephony/dial-guard/dial_guard.c"
#ifndef FLIP_DIAL_GUARD_OWNER
#define FLIP_DIAL_GUARD_OWNER 0
#endif

#include "flip-journal.h"
#define EVENTS "/run/flip-modem.events"
#ifdef FLIP_MODEMD_HOST_TEST
static const char *events_path(void) { const char *path = getenv("FLIP_MODEM_EVENTS"); return path ? path : EVENTS; }
#else
#define events_path() EVENTS
#endif
#define HOOK "/etc/flip/modem-event"

static int mfd = -1;
static int ims_fd = -1, data_fd = -1, radio_fd = -1, command_fd = -1;
struct modem_port { int fd; const char *path; char line[2048]; size_t used; };
static struct modem_port ports[6];
static unsigned port_count;
static int client = -1;            /* client waiting for a response */
static long long deadline;
static char ims_queue[16][64], ims_active[64];
static unsigned ims_head, ims_count;
static int ims_pending;
static long long ims_deadline;
static char radio_status[128];
static int sim_ready = -1, eps_reg = -1, ps_reg = -1, cs_reg = -1;
static int eps_rat = 7, ps_rat, cs_rat, signal_rssi = 99;

static int registered(int state) { return state == 1 || state == 5; }
static void radio_line(const char *line)
{
	int changed = 0;
	if (!strncmp(line, "+CPIN:", 6)) {
		const char *value = line + 6;
		while (*value == ' ') value++;
		int ready = !strcmp(value, "READY") ? 1 : (strstr(value, "PIN") || strstr(value, "PUK")) ? 2 : -1;
		changed = ready != sim_ready; sim_ready = ready;
		if (ready != 1) { eps_reg = ps_reg = cs_reg = -1; signal_rssi = 99; }
	} else if (!strcmp(line, "+CME ERROR: 10") || strstr(line, "SIM not inserted")) {
		changed = sim_ready != 0; sim_ready = 0;
		eps_reg = ps_reg = cs_reg = -1; signal_rssi = 99;
	} else if (!strncmp(line, "+CSQ:", 5) || !strncmp(line, "+ECSQ:", 6)) {
		int rssi;
		if (sscanf(line, "%*[^:]: %d", &rssi) == 1) {
			if (rssi < 0 || rssi > 31) rssi = 99;
			changed = rssi != signal_rssi; signal_rssi = rssi;
		}
	} else if (!strncmp(line, "+CEREG:", 7) || !strncmp(line, "+CGREG:", 7) || !strncmp(line, "+CREG:", 6)) {
		int first, second, rat;
		int n = sscanf(line, "%*[^:]: %d,%d", &first, &second);
		if (n < 1) return;
		int *state = !strncmp(line, "+CEREG", 6) ? &eps_reg : !strncmp(line, "+CGREG", 6) ? &ps_reg : &cs_reg;
		int *technology = state == &eps_reg ? &eps_rat : state == &ps_reg ? &ps_rat : &cs_rat;
		int value = n == 2 ? second : first; /* query <n>,<stat>; URC <stat> */
		changed = *state != value; *state = value;
		const char *format = n == 2 ? "%*[^:]: %*d,%*d,\"%*[^\"]\",\"%*[^\"]\",%d" :
			"%*[^:]: %*d,\"%*[^\"]\",\"%*[^\"]\",%d";
		if (sscanf(line, format, &rat) == 1) { changed |= *technology != rat; *technology = rat; }
	}
	if (!changed || !radio_status[0]) return;
	int state = registered(eps_reg) ? eps_reg : registered(ps_reg) ? ps_reg : registered(cs_reg) ? cs_reg :
		(eps_reg == 2 || ps_reg == 2 || cs_reg == 2) ? 2 : eps_reg;
	int rat = registered(eps_reg) ? eps_rat : registered(ps_reg) ? ps_rat : cs_rat;
	char temporary[144]; snprintf(temporary, sizeof temporary, "%s.tmp", radio_status);
	FILE *f = fopen(temporary, "w");
	if (f) {
		fprintf(f, "%ld %d %d %d %d\n", (long)getpid(), sim_ready, state, rat, signal_rssi);
		if (fclose(f) == 0) rename(temporary, radio_status);
	}
}

static long long now_ms(void)
{
	struct timespec ts;
	clock_gettime(CLOCK_MONOTONIC, &ts);
	return ts.tv_sec * 1000LL + ts.tv_nsec / 1000000;
}

static int write_to(int fd, const char *s)
{
	size_t n = strlen(s);
	long long until = now_ms() + 3000;
	while (n) {
		ssize_t w = write(fd, s, n);
		if (w < 0) {
			if (errno == EINTR) continue;
			if (errno != EAGAIN && errno != EWOULDBLOCK) return -1;
			long long remaining = until - now_ms();
			if (remaining <= 0) return -1;
			struct pollfd p = { .fd = fd, .events = POLLOUT };
			int ready = poll(&p, 1, (int)remaining);
			if (ready < 0 && errno == EINTR) continue;
			if (ready <= 0 || (p.revents & (POLLERR | POLLHUP | POLLNVAL))) return -1;
			continue;
		}
		if (!w) return -1;
		s += w; n -= w;
	}
	return 0;
}

static void urc(const char *line)
{
	/* An SMS or status report delivered in full is a header ("+CMT: ,<length>") and a PDU line holding the
	 * numbers and the text. No journal consumer reads PDUs (the message store has its own spool), so that line
	 * is never journaled: the bounded journal (flip-journal.h, 0600) carries events, not message content. */
	static int pdu_follows;
	if (pdu_follows) pdu_follows = 0;
	else {
		pdu_follows = !strncmp(line, "+CMT:", 5) || !strncmp(line, "+CDS:", 5);
		(void)flip_journal_append(events_path(), line);
	}
	if (access(HOOK, X_OK) == 0 && fork() == 0) {
		setsid();
		execl(HOOK, HOOK, line, (char *)NULL);
		_exit(127);
	}
}

static int is_final(const char *l)
{
	return !strcmp(l, "OK") || !strcmp(l, "ERROR") || !strncmp(l, "+CME ERROR", 10) ||
	       !strncmp(l, "+CMS ERROR", 10) || !strcmp(l, "NO CARRIER") || !strcmp(l, "BUSY") ||
	       !strcmp(l, "NO ANSWER") || !strcmp(l, "CONNECT");
}

static void finish(const char *why)
{
	if (client >= 0) {
		if (why) { if (write(client, why, strlen(why)) < 0) {} }
		close(client);
	}
	client = -1;
}

static void queue_ims_confirmation(const char *line)
{
	int aid, action;
	char kind[16], command[64];
	if (sscanf(line, "+EIMSPDN: \"notify\", %d, %d, \"%15[^\"]\"", &aid, &action, kind) != 3 ||
	    aid < 0 || aid > 23 || (action != 0 && action != 1) ||
	    (strcmp(kind, "ims") && strcmp(kind, "emergency"))) return;
	/* Stock notifyImsBearerRequest confirms status0 when no framework bearer
	 * notification client is installed. IMSM owns the interface and SIP stack.
	 * Queue this through the same AT owner; an unsolicited write would let its
	 * OK complete an unrelated keypad command. */
	snprintf(command, sizeof command, "AT+EIMSPDN=\"confirm\",%d,0", aid);
	if (ims_pending && !strcmp(command, ims_active)) return;
	for (unsigned i = 0; i < ims_count; i++)
		if (!strcmp(command, ims_queue[(ims_head + i) % 16])) return;
	if (ims_count == 16) { urc("ERROR IMS confirmation queue full"); return; }
	snprintf(ims_queue[(ims_head + ims_count++) % 16], sizeof ims_queue[0], "%s", command);
}

static void send_ims_confirmation(void)
{
	if (client >= 0 || ims_pending || !ims_count) return;
	snprintf(ims_active, sizeof ims_active, "%s", ims_queue[ims_head]);
	ims_head = (ims_head + 1) % 16;
	ims_count--;
	char command[68]; snprintf(command, sizeof command, "%s\r", ims_active);
	if (write_to(ims_fd >= 0 ? ims_fd : mfd, command)) { urc("ERROR IMS confirmation write failed"); return; }
	ims_pending = 1;
	ims_deadline = now_ms() + 30000;
}

static void handle_line(char *l, int source)
{
	if (!*l) return;
	radio_line(l);
	queue_ims_confirmation(l);
	if (ims_pending && source == (ims_fd >= 0 ? ims_fd : mfd)) {
		if (is_final(l)) {
			ims_pending = 0;
			if (strcmp(l, "OK")) urc("ERROR IMS bearer confirmation rejected");
		} else urc(l);
		return;
	}
	if (client >= 0 && source == command_fd) {
		/* unsolicited lines can interleave; send everything to the client, but
		 * also record the classic URCs as events */
		if (!strncmp(l, "+CMTI:", 6) || !strcmp(l, "RING") || !strncmp(l, "+CLIP:", 6) ||
		    !strncmp(l, "+CRING:", 7) || !strncmp(l, "+CEREG:", 7) || !strncmp(l, "+CGREG:", 7) ||
		    !strncmp(l, "+CREG:", 6) || !strncmp(l, "+ECCAUSE:", 9) || !strncmp(l, "+EIAREG:", 8) ||
		    !strncmp(l, "+EMMRRS:", 8) || !strncmp(l, "+EREGINFO:", 10) || !strncmp(l, "+CIREG", 6) ||
		    !strncmp(l, "+CIREP", 6) || !strncmp(l, "+EIMS", 5) ||
		    !strncmp(l, "+ECSQ:", 6) ||
		    !strncmp(l, "+EPNWCAUSE:", 11) || !strncmp(l, "+ENWREJ:", 8) ||
		    !strncmp(l, "+EDSBP:", 7)) urc(l);
		dprintf(client, "%s\n", l);
		if (is_final(l)) finish(NULL);
	} else if (strcmp(l, "OK") && strcmp(l, "ERROR") && strcmp(l, ">") && strcmp(l, "> ")) {
		urc(l);           /* bare finals without a client are replies to our init commands */
	}
}

static void start_command(int c)
{
	char buf[1024];
	ssize_t n = read(c, buf, sizeof buf - 1);
	if (n <= 0) { close(c); return; }
	buf[n] = 0;
	if (n > (ssize_t)sizeof(buf) - 3) { close(c); return; }
	client = c;
	deadline = now_ms() + 30000;
	if (!strncmp(buf, "SMS ", 4)) {
		finish("ERROR use flip-sms for PDU submission\n");
		return;
	}
	buf[strcspn(buf, "\r\n")] = 0;
#ifndef FLIP_DIAL_GUARD_TEST_UNGUARDED     /* host tests' "before" build only (dial_guard.h) */
	struct dial_guard policy;
	if (dial_guard_load(FLIP_DIAL_GUARD_PATH, &policy, FLIP_DIAL_GUARD_OWNER) != DIAL_GUARD_ABSENT) {
		policy.no_emergency_list = 1;
		enum dial_guard_reason reason = dial_guard_at(&policy, buf, NULL, NULL);
		if (reason != DIAL_GUARD_PASS) {
			char line[64]; snprintf(line, sizeof line, "+FLIPGUARD: refused %s", dial_guard_reason_name(reason));
			urc(line);
			finish(DIAL_GUARD_REPLY);
			return;
		}
	}
#endif
	command_fd = mfd;
	if (ims_fd >= 0 && !strncmp(buf, "AT+EIMSPDN", 10)) command_fd = ims_fd;
	else if (data_fd >= 0 && (!strncmp(buf, "AT+EAPN", 7) || !strncmp(buf, "AT+EPDN", 7) ||
	         !strncmp(buf, "AT+EIAAPN", 9) || !strncmp(buf, "AT+EIAMDPREFER", 14) ||
	         !strncmp(buf, "AT+ECNCFG", 9) || !strncmp(buf, "AT+EDALLOW", 10))) command_fd = data_fd;
	else if (radio_fd >= 0 && (!strncmp(buf, "AT+EFUN", 7) || !strncmp(buf, "AT+CFUN", 7) ||
	         !strncmp(buf, "AT+ERAT", 7))) command_fd = radio_fd;
	if (!strncmp(buf, "AT+COPS=", 8)) deadline = now_ms() + 180000;
	else if (!strncmp(buf, "AT+CGATT=", 9)) deadline = now_ms() + 120000;
	else if (!strncmp(buf, "AT+CMGS=", 8)) deadline = now_ms() + 60000;
	strcat(buf, "\r");
	if (write_to(command_fd, buf)) finish("ERROR modem write failed\n");
}

static int open_port(const char *path)
{
	for (unsigned i = 0; i < port_count; i++)
		if (!strcmp(path, ports[i].path)) return ports[i].fd;
	int fd = open(path, O_RDWR | O_NOCTTY | O_NONBLOCK | O_CLOEXEC);
	if (fd < 0) return -1;
	struct termios t;
	if (tcgetattr(fd, &t) == 0) { cfmakeraw(&t); tcsetattr(fd, TCSANOW, &t); }
	ports[port_count].fd = fd;
	ports[port_count++].path = path;
	return fd;
}

#include "flip-write-all.h"

#ifndef FLIP_MODEM_CLIENT_TIMEOUT_MS
#define FLIP_MODEM_CLIENT_TIMEOUT_MS 250000
#endif
#ifndef FLIP_UT
#define FLIP_UT "/usr/local/sbin/flip-ut"
#endif
/* Call settings (AT+FLIPSS): on a phone with this program it keeps them with the carrier over LTE or Wi-Fi, or passes the
 * line on to the modem's socket itself when the carrier has no such service. It answers as the modem's side does. The
 * line goes in on standard input: it can hold a phone number. Returns only when there is no such program. */
static void call_settings_client(const char *req)
{
	int in[2];
	if (strncmp(req, "AT+FLIPSS=", 10) || access(FLIP_UT, X_OK) || pipe2(in, O_CLOEXEC)) return;
	/* a pipe holds the whole line (at most 4095 bytes), so nobody has to read while it is written */
	if (!flip_write_all(in[1], req, strlen(req)) && dup2(in[0], STDIN_FILENO) == STDIN_FILENO) {
		close(in[1]);
		execl(FLIP_UT, "flip-ut", "-c-", (char *)NULL);
	}
	perror("flip-ut");
	exit(2);
}

static int client_main(const char *req)
{
	call_settings_client(req);
	int fd = socket(AF_UNIX, SOCK_STREAM|SOCK_CLOEXEC, 0);
	if(fd<0)return 2;
	struct timeval timeout = { .tv_sec = 250 };
	setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof timeout);
	timeout.tv_sec = 5;
	setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof timeout);
	struct sockaddr_un a = { .sun_family = AF_UNIX };
	const char *path=getenv("FLIP_MODEM_SOCK");if(!path)path="/run/flip-modem.sock";
	if(strlen(path)>=sizeof a.sun_path){close(fd);return 2;}
	strcpy(a.sun_path,path);
	if (connect(fd, (struct sockaddr *)&a, sizeof a)) { perror("modem backend unavailable"); close(fd);return 2; }
	if (flip_write_all(fd, req, strlen(req))) {close(fd);return 2;}
	shutdown(fd, SHUT_WR);
	char buf[4096],line[256];size_t used=0,total=0;int overflow=0;
	ssize_t n;
	int rc = 1;
	long long deadline=now_ms()+FLIP_MODEM_CLIENT_TIMEOUT_MS;
	while (now_ms()<deadline) {
		struct pollfd ready={.fd=fd,.events=POLLIN};
		long long left=deadline-now_ms();if(left<=0){rc=2;break;}
		int result=poll(&ready,1,(int)left);
		if(result<0 && errno==EINTR)continue;
		if(result<=0){rc=2;break;}
		n=read(fd,buf,sizeof buf);
		if(n<0 && errno==EINTR)continue;
		if(n<0){rc=2;break;}
		if(!n)break;
		total+=(size_t)n;
		if(total>1024*1024 || flip_write_all(STDOUT_FILENO,buf,(size_t)n)){rc=2;break;}
		for(ssize_t i=0;i<n;i++) {
			if(buf[i]=='\n') {
				if(used && line[used-1]=='\r')used--;
				if(used || overflow)rc=!overflow && used==2 && !memcmp(line,"OK",2) ? 0:1;
				used=0;overflow=0;
			} else if(used<sizeof line)line[used++]=buf[i];
			else overflow=1;
		}
	}
	if(now_ms()>=deadline)rc=2;
	if(used || overflow)rc=1; /* a truncated final line is never success */
	close(fd);
	return rc;
}

static int client_stdin(void)
{
	char command[4098];size_t used=0;int c;
	while((c=fgetc(stdin))!=EOF) {
		if(used==sizeof command-1)return 2;
		command[used++]=(char)c;
	}
	if(ferror(stdin))return 2;
	if(used && command[used-1]=='\n')used--;
	if(used && command[used-1]=='\r')used--;
	if(!used || used>4095)return 2;
	for(size_t i=0;i<used;i++)if((unsigned char)command[i]<32 || command[i]==127)return 2;
	command[used]=0;
	return client_main(command);
}

int main(int argc, char **argv)
{
	signal(SIGPIPE,SIG_IGN);
	if (argc > 1 && !strcmp(argv[1], "-c-")) return argc==2 ? client_stdin():2;
	if (argc > 2 && !strcmp(argv[1], "-c")) return client_main(argv[2]);
	if (argc > 3 && !strcmp(argv[1], "-s")) {
		execl("/usr/local/sbin/flip-sms", "flip-sms", "send", argv[2], argv[3], (char *)NULL);
		perror("flip-sms"); return 2;
	}
	const char *tty = argc > 1 ? argv[1] : "/dev/ttyC0";
	const char *sock = argc > 2 ? argv[2] : "/run/flip-modem.sock";
	snprintf(radio_status, sizeof radio_status, "%s.status", sock);
	signal(SIGCHLD, SIG_IGN);
	/* Own the socket before opening the port. PTYs allow multiple readers;
	 * a duplicate daemon would otherwise steal replies from the first one. */
	char lock_path[sizeof(((struct sockaddr_un *)0)->sun_path) + 8];
	snprintf(lock_path, sizeof lock_path, "%s.lock", sock);
	int lock_fd = open(lock_path, O_RDWR | O_CREAT | O_CLOEXEC, 0600);
	struct flock ownership = { .l_type = F_WRLCK, .l_whence = SEEK_SET };
	if (lock_fd < 0 || fcntl(lock_fd, F_SETLK, &ownership) < 0) {
		fprintf(stderr, "flip-modemd: frontend already owned or lock unavailable\n");
		return 1;
	}

	mfd = open_port(tty);
	if (mfd < 0) { perror(tty); return 1; }
	/* Optional stock CMUX ports: IMS command10, data command4, radio command9,
	 * notification, network notification. Read every channel, but accept a final
	 * response only from the channel owning the active command. */
	for (int arg = 3; arg < argc && arg < 8; arg++) {
		int fd = open_port(argv[arg]);
		if (fd < 0) { perror(argv[arg]); return 1; }
		if (arg == 3) ims_fd = fd;
		else if (arg == 4) data_fd = fd;
		else if (arg == 5) radio_fd = fd;
	}

	int lfd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
	struct sockaddr_un a = { .sun_family = AF_UNIX };
	snprintf(a.sun_path, sizeof a.sun_path, "%s", sock);
	unlink(sock);
	if (bind(lfd, (struct sockaddr *)&a, sizeof a) || listen(lfd, 8)) { perror(sock); return 1; }
	chmod(sock, 0660);

	/* Configuration goes through the same serialized client path as later
	 * requests. Unsolicited startup writes could leave an unread OK that was
	 * mistaken for the next client's reply. flip-modem up owns the sequence. */
	fprintf(stderr, "flip-modemd: %s <-> %s\n", tty, sock);

	struct pollfd p[7] = { { .fd = lfd, .events = POLLIN } };
	for (unsigned i = 0; i < port_count; i++) {
		p[i + 1].fd = ports[i].fd;
		p[i + 1].events = POLLIN;
	}
	for (;;) {
		send_ims_confirmation();
		p[0].events = client < 0 && !ims_pending && !ims_count ? POLLIN : 0;
		/* Sleep until activity when idle; only pending commands need a timer. */
		int delay = -1;
		if (client >= 0 || ims_pending) {
			long long remaining = (ims_pending ? ims_deadline : deadline) - now_ms();
			delay = remaining > 0 ? (int)remaining : 0;
		}
		if (poll(p, port_count + 1, delay) < 0) {
			if (errno == EINTR) continue;
			perror("modem poll"); return 1;
		}
		for (unsigned port = 0; port < port_count; port++) {
			if (p[port + 1].revents & (POLLERR | POLLHUP | POLLNVAL)) {
				finish("ERROR modem disconnected\n"); return 1;
			}
			if (p[port + 1].revents & POLLIN) {
				char buf[512];
				ssize_t n = read(ports[port].fd, buf, sizeof buf);
				if (n == 0) { finish("ERROR modem disconnected\n"); return 1; }
				for (ssize_t i = 0; i < n; i++) {
					char c = buf[i];
					if (c == '\r' || c == '\n') {
						ports[port].line[ports[port].used] = 0;
						handle_line(ports[port].line, ports[port].fd);
						ports[port].used = 0;
					} else if (ports[port].used < sizeof ports[port].line - 1) {
						ports[port].line[ports[port].used++] = c;
					}
				}
			}
		}
		if ((p[0].revents & POLLIN) && !ims_pending && !ims_count) {
			int c = accept4(lfd, NULL, NULL, SOCK_CLOEXEC);
			if (c >= 0) {
				/* A client that never writes, or stops reading, must not freeze
				 * the shared modem frontend indefinitely. */
				struct timeval timeout = { .tv_sec = 2 };
				setsockopt(c, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof timeout);
				setsockopt(c, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof timeout);
				start_command(c);
			}
		}
		if (client >= 0 && now_ms() > deadline) finish("TIMEOUT\n");
		if (ims_pending && now_ms() >= ims_deadline) {
			/* Do not let a late internal OK acknowledge a future user's command. */
			urc("ERROR IMS confirmation timed out; frontend restart required");
			return 1;
		}
	}
}
