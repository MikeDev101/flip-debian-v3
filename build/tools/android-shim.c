// android-shim: minimal stand-ins for Android's logd and property service so
// vendor (bionic) daemons such as wmt_loader / wmt_launcher can run on Debian.
//
//   android-shim SOCKDIR PROPFILE
//     SOCKDIR/logdw             AF_UNIX DGRAM: liblog writes; printed to stdout
//     SOCKDIR/property_service  AF_UNIX STREAM: property_set(); stored in PROPFILE
//                               as "name=value" lines (last one wins) and printed
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <signal.h>
#include <sys/file.h>
#include <sys/inotify.h>
#include <sys/prctl.h>
#include <poll.h>
#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>

#define PROP_MSG_SETPROP 1
#define PROP_MSG_SETPROP2 0x00020001

static int bind_sock(const char *path, int type)
{
	int fd = socket(AF_UNIX, type | SOCK_CLOEXEC, 0);
	struct sockaddr_un a = { .sun_family = AF_UNIX };
	snprintf(a.sun_path, sizeof a.sun_path, "%s", path);
	unlink(path);
	if (fd < 0 || bind(fd, (struct sockaddr *)&a, sizeof a) < 0) { perror(path); exit(1); }
	chmod(path, 0666);
	if (type == SOCK_STREAM) listen(fd, 8);
	return fd;
}

#include "android-logs.h"
#include "flip-run-file.h"

static const char *prio_name(int p)
{
	static const char *n = "??VDIWEF";
	static char s[2];
	s[0] = (p >= 0 && p < 8) ? n[p] : '?';
	return s;
}

static void handle_log(int fd)
{
	unsigned char buf[4200];
	ssize_t n = recv(fd, buf, sizeof buf - 1, 0);
	/* header: u8 log_id, u16 tid, u32 sec, u32 nsec  (11 bytes), then prio, tag\0, msg\0 */
	if (n < 13) return;
	buf[n] = 0;
	int prio = buf[11];
	if(prio<vendor_log_level||prio>7)return;
	const char *tag = (const char *)buf + 12;
	const char *msg = tag + strlen(tag) + 1;
	if ((const unsigned char *)msg >= buf + n) msg = "";
	char record[4300];
	int length=snprintf(record,sizeof record,"log %s/%s: %s\n",prio_name(prio),tag,msg);
	if(length>0)vendor_emit(record,(size_t)length<sizeof record?(size_t)length:sizeof record-1);
}

static long long monotonic_ms(void);
static int read_until(int fd, void *p, size_t n,long long deadline)
{
	size_t got = 0;
	while (got < n) {
		long long left=deadline-monotonic_ms();if(left<=0)return -1;
		struct pollfd ready={.fd=fd,.events=POLLIN};
		int result=poll(&ready,1,(int)left);
		if(result<0&&errno==EINTR)continue;
		if(result<=0)return -1;
		ssize_t r = recv(fd, (char *)p + got, n - got,MSG_DONTWAIT);
		if(r<0&&(errno==EINTR||errno==EAGAIN))continue;
		if (r <= 0) return -1;
		got += r;
	}
	return 0;
}
static int read_full(int fd,void *p,size_t n) {return read_until(fd,p,n,monotonic_ms()+2000);}

/* Compact under a stable lock and publish atomically. Vendor daemons see a
 * complete last-value snapshot, and repeated property writes cannot grow /run. */
/* One atomic key=value writer for both stores. `limit` bounds the number of keys (an existing key can always be
 * updated); `private` writes 0600 and also syncs the directory, so a published file survives power loss. */
static int save_property_file(const char *path, const char *name, const char *value, size_t limit, int private)
{
	char lock_path[512], temporary[512];
	if (snprintf(lock_path, sizeof lock_path, "%s.lock", path) >= (int)sizeof lock_path ||
	    snprintf(temporary, sizeof temporary, "%s.XXXXXX", path) >= (int)sizeof temporary) return -1;
	int lock = flip_run_open(lock_path, O_RDWR, 0600);         /* root's own, never through a link */
	if (lock < 0) return -1;
	if (flock(lock, LOCK_EX)) { close(lock); return -1; }
	struct entry { char *key, *value; } *entries = NULL;
	size_t count = 0, capacity = 0;
	FILE *input = fopen(path, "r");
	int result = -1;
	if (!input && errno != ENOENT) goto done;
	char *line = NULL; size_t size = 0;
	for (;;) {
		const char *key = name, *val = value;
		int final = !input || getline(&line, &size, input) < 0;
		if (!final) {
			line[strcspn(line, "\r\n")] = 0;
			char *equal = strchr(line, '=');
			if (!equal || equal == line || line[0] == '#') continue;
			*equal = 0; key = line; val = equal + 1;
		} else if (input && ferror(input)) { free(line); fclose(input); goto done; }
		size_t i;
		for (i = 0; i < count && strcmp(entries[i].key, key); i++) {}
		if (i == count) {
			if (count == limit) { free(line); if (input) fclose(input); goto done; }
			if (count == capacity) {
				size_t next = capacity ? capacity * 2 : 64;
				void *grown = realloc(entries, next * sizeof *entries);
				if (!grown) { free(line); if (input) fclose(input); goto done; }
				entries = grown; capacity = next;
			}
			entries[count].key = strdup(key); entries[count].value = NULL;
			if (!entries[count].key) { free(line); if (input) fclose(input); goto done; }
			count++;
		}
		char *copy = strdup(val);
		if (!copy) { free(line); if (input) fclose(input); goto done; }
		free(entries[i].value); entries[i].value = copy;
		if (final) break;
	}
	free(line); if (input) fclose(input);
	int fd = mkostemp(temporary, O_CLOEXEC);
	if (fd < 0) goto done;
	FILE *output = fdopen(fd, "w");
	if (!output) { close(fd); unlink(temporary); goto done; }
	int failed = fchmod(fd, private ? 0600 : 0644);
	for (size_t i = 0; i < count && !failed; i++)
		if (fprintf(output, "%s=%s\n", entries[i].key, entries[i].value) < 0) failed = 1;
	if (fflush(output) || fsync(fd)) failed = 1;
	if (fclose(output)) failed = 1;
	if (!failed && !rename(temporary, path)) result = 0;
	else unlink(temporary);
	if (!result && private) {
		char directory[512]; snprintf(directory, sizeof directory, "%s", path);
		char *slash = strrchr(directory, '/'); if (slash) *slash = 0; else strcpy(directory, ".");
		int dir = open(directory, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
		if (dir >= 0) { (void)fsync(dir); close(dir); }
	}
done:
	for (size_t i = 0; i < count; i++) { free(entries[i].key); free(entries[i].value); }
	free(entries); close(lock); return result;
}

static int save_property(const char *path, const char *name, const char *value)
{
	return save_property_file(path, name, value, 4096, 0);
}

static int property_matches(const char *path, const char *key, const char *value);
/* Android keeps runtime persist.* writes across reboots (/data/property); the runtime store here is tmpfs.
 * Mirror them to a small private file that flip-android loads before vendor services start:
 *   - only when the value changed (a daemon re-setting the same value writes nothing);
 *   - private (0600), atomic (temp + fsync + rename + directory fsync);
 *   - bounded: PERSIST_KEYS keys, names up to PERSIST_NAME and values up to PERSIST_VALUE bytes (16 KiB at most);
 *   - debug and per-registration keys are not worth a flash write;
 *   - best effort: a failure never fails the setprop.
 * docs/platform/persistent-properties.md */
#define PERSIST_KEYS 64
#define PERSIST_NAME 96
#define PERSIST_VALUE 128
/* A persist.* value that could not be kept for the next boot is not an error for the caller (the value works
 * now), but it must not be invisible: the count and the last name affected are published in the runtime
 * store (flip.persist.unsaved, flip.persist.unsaved.last; names only, never values). */
static void persist_unsaved(const char *propfile, const char *name)
{
	static unsigned count;
	static char last[PERSIST_NAME + 1];
	char text[16];
	snprintf(text, sizeof text, "%u", ++count);
	/* Written straight to the runtime store: these two are not persist.* keys and do not pass through the
	 * property handler again, so reporting a failure can never cause another one. */
	(void)save_property(propfile, "flip.persist.unsaved", text);
	if (strncmp(last, name, sizeof last - 1)) {
		snprintf(last, sizeof last, "%s", name);          /* a name longer than the bound is shown cut */
		(void)save_property(propfile, "flip.persist.unsaved.last", last);
	}
}

static void persist_property(const char *propfile, const char *name, const char *value)
{
	static const char *const volatile_keys[] = {"persist.vendor.radio.dump", "persist.vendor.radio.mtk_data_type",
		"persist.vendor.radio.fd.off.counter", "persist.vendor.logmuch", NULL};
	if (strncmp(name, "persist.", 8)) return;
	for (int i = 0; volatile_keys[i]; i++) if (!strncmp(name, volatile_keys[i], strlen(volatile_keys[i]))) return;
	if (strlen(name) > PERSIST_NAME || strlen(value) > PERSIST_VALUE) { persist_unsaved(propfile, name); return; }
	const char *path = getenv("FLIP_PERSIST_PROPS");
	if (!path) { path = "/var/lib/flip/persist/props"; mkdir("/var/lib/flip", 0755); mkdir("/var/lib/flip/persist", 0700); }
	if (property_matches(path, name, value)) return;
	if (save_property_file(path, name, value, PERSIST_KEYS, 1)) persist_unsaved(propfile, name);
}

#include "android-init-services.h"

#include "android-dnsproxy.h"
static void handle_prop(int lfd, const char *propfile)
{
	int c = accept4(lfd, NULL, NULL, SOCK_CLOEXEC);
	if (c < 0) return;
	struct timeval tv = { 2, 0 };
	setsockopt(c, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof tv);
	uint32_t cmd;
	char name[256] = "", value[1024] = "";
	int32_t invalid_payload = 0;
	struct ucred peer; socklen_t peer_size=sizeof peer;
	int trusted=getsockopt(c,SOL_SOCKET,SO_PEERCRED,&peer,&peer_size)==0 && init_trusted(peer.uid);
	long long deadline=monotonic_ms()+2000;
	if (read_until(c, &cmd, 4,deadline) == 0) {
		if (cmd == PROP_MSG_SETPROP2) {
			uint32_t nl, vl;
			if (read_until(c, &nl, 4,deadline) || nl >= sizeof name || read_until(c, name, nl,deadline)) goto out;
			if (memchr(name, 0, nl)) invalid_payload = 0x0010;
			name[nl] = 0;
			if (read_until(c, &vl, 4,deadline) || vl >= sizeof value || read_until(c, value, vl,deadline)) goto out;
			if (memchr(value, 0, vl)) invalid_payload = 0x0014;
			value[vl] = 0;
		} else if (cmd == PROP_MSG_SETPROP) {
			/* legacy: fixed 32-byte name + 92-byte value */
			char n[32], v[92];
			if (read_until(c, n, 32,deadline) || read_until(c, v, 92,deadline)) goto out;
			snprintf(name, sizeof name, "%.*s", 32, n);
			snprintf(value, sizeof value, "%.*s", 92, v);
		} else {
			int32_t invalid = 0x001b; if (write(c, &invalid, 4) < 0) {} goto out;
		}
		int32_t ok = invalid_payload;
		if (ok) { /* malformed framed property */ }
		else if (!name[0] || strspn(name, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-") != strlen(name)) ok = 0x0010;
		else if (strpbrk(value, "\r\n")) ok = 0x0014;
		else if(!strcmp(name,"flip.debug.log_level")&&!trusted)ok=0x0018;
		else if(!strcmp(name,"flip.debug.log_level") &&
		        (strlen(value)!=1||value[0]<'2'||value[0]>'7'))ok=0x0014;
		else if (init_enabled && init_protected(name) && !trusted) ok=0x0018;
		else if (!strncmp(name,"ctl.",4)) ok=init_enabled?init_control(name+4,value):0x0020;
		else if (save_property(propfile, name, value)) ok = 0x0024;
		else {
			persist_property(propfile,name,value);
			if(!strcmp(name,"flip.debug.log_level"))vendor_log_level=value[0]-'0';
			if(init_enabled)init_property(name,value);
		}
		if(ok||vendor_log_level<=3) {
			char record[320];int length=snprintf(record,sizeof record,"setprop %s status=%d\n",name,ok);
			if(length>0)vendor_emit(record,(size_t)length);
		}
		if (write(c, &ok, 4) < 0) { /* ignore */ }
	}
out:
	close(c);
}

static long long monotonic_ms(void)
{
	struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t);
	return t.tv_sec * 1000LL + t.tv_nsec / 1000000;
}

static int property_matches(const char *path, const char *key, const char *value)
{
	int fd = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC);
	if (fd < 0) return 0;
	struct stat information;
	if (fstat(fd, &information) || !S_ISREG(information.st_mode)) { close(fd); return 0; }
	FILE *file = fdopen(fd, "r");
	if (!file) { close(fd); return 0; }
	char *line = NULL; size_t capacity = 0, length = strlen(key);
	int found = 0, matches = 0;
	while (getline(&line, &capacity, file) >= 0) {
		if (strncmp(line, key, length) || line[length] != '=') continue;
		line[strcspn(line, "\r\n")] = 0;
		found = 1; matches = !strcmp(line + length + 1, value);
	}
	free(line); fclose(file); return found && matches;
}

/* One-shot wait mode shares this existing binary; no new resident service or
 * polling loop. Watch the directory because property publication uses rename. */
static int wait_property(int argc, char **argv)
{
	prctl(PR_SET_NAME, "flip-prop-wait", 0, 0, 0);
	if (argc != 6 || !argv[3][0] || strspn(argv[3], "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-") != strlen(argv[3])) return 2;
	char *end; errno = 0;
	long timeout = strtol(argv[5], &end, 10);
	if (errno || !argv[5][0] || *end || timeout < 0 || timeout > 60000) return 2;
	if (property_matches(argv[2], argv[3], argv[4])) return 0;
	char *directory = strdup(argv[2]);
	if (!directory) return 3;
	char *slash = strrchr(directory, '/');
	const char *name = strrchr(argv[2], '/'); name = name ? name + 1 : argv[2];
	if (!*name) { free(directory); return 2; }
	if (slash == directory) slash[1] = 0;
	else if (slash) *slash = 0;
	else { free(directory); directory = strdup("."); if (!directory) return 3; }
	int fd = inotify_init1(IN_NONBLOCK | IN_CLOEXEC);
	int watch = fd < 0 ? -1 : inotify_add_watch(fd, directory, IN_CLOSE_WRITE | IN_MOVED_TO | IN_CREATE | IN_DELETE);
	free(directory);
	if (watch < 0) { if (fd >= 0) close(fd); return 3; }
	long long deadline = monotonic_ms() + timeout;
	int result = 1;
	while (!property_matches(argv[2], argv[3], argv[4])) {
	wait_event: ;
		long long remaining = deadline - monotonic_ms();
		if (remaining <= 0) goto done;
		struct pollfd p = {.fd = fd, .events = POLLIN};
		int ready = poll(&p, 1, (int)remaining);
		if (ready < 0 && errno == EINTR) continue;
		if (!ready) goto done;
		if (ready < 0 || (p.revents & (POLLERR | POLLHUP | POLLNVAL))) { result = 3; goto done; }
		union { char bytes[8192]; struct inotify_event alignment; } buffer;
		bool changed = false;
		ssize_t count;
		while ((count = read(fd, buffer.bytes, sizeof buffer)) > 0) {
			for (size_t offset = 0; offset < (size_t)count;) {
				struct inotify_event *event = (void *)(buffer.bytes + offset);
				if ((event->mask & IN_Q_OVERFLOW) || (event->len && !strcmp(event->name, name))) changed = true;
				offset += sizeof *event + event->len;
			}
		}
		// Avoid rereading a snapshot for unrelated directory changes.
		if (!changed) goto wait_event;
	}
	result = 0;
done:
	close(fd); return result;
}

/* A single property value on stdin, bounded and complete before connecting.
 * Requiring explicit input avoids clearing a value when stdin is already closed. */
static int property_input(char value[92])
{
    char input[93];size_t used=0;long long deadline=monotonic_ms()+2000;
    for(;;){
        long long left=deadline-monotonic_ms();if(left<=0)return 2;
        struct pollfd p={STDIN_FILENO,POLLIN,0};int ready=poll(&p,1,(int)left);
        if(ready<0 && errno==EINTR)continue;
        if(ready<=0 || (p.revents&(POLLERR|POLLNVAL)))return 2;
        ssize_t n=read(STDIN_FILENO,input+used,sizeof input-used);
        if(n<0 && errno==EINTR)continue;
        if(n<0)return 2;
        if(!n)break;
        used+=(size_t)n;if(used==sizeof input)return 2;
    }
    if(!used)return 2;
    if(input[used-1]=='\n')used--;
    if(used>=92 || memchr(input,0,used) || memchr(input,'\r',used) || memchr(input,'\n',used))return 2;
    memcpy(value,input,used);value[used]=0;return 0;
}

static int service_client(int argc,char **argv)
{
	prctl(PR_SET_NAME,"flip-svc-ctl",0,0,0);
	char key[256],input[92];const char *value,*path;
	if(argc>1&&!strcmp(argv[1],"--log-level")) {
		if(argc<3||argc>4||strlen(argv[2])!=1||argv[2][0]<'2'||argv[2][0]>'7')return 2;
		strcpy(key,"flip.debug.log_level");value=argv[2];path=argc==4?argv[3]:"/dev/socket/property_service";
	} else if(argc>1&&!strcmp(argv[1],"--property")) {
        if(argc<3||argc>4||!argv[2][0]||strlen(argv[2])>=sizeof key||
           strspn(argv[2],"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-")!=strlen(argv[2]))return 2;
        if(property_input(input))return 2;
        strcpy(key,argv[2]);value=input;path=argc==4?argv[3]:"/dev/socket/property_service";
    } else {
		if(argc<4||argc>5 || (strcmp(argv[2],"start")&&strcmp(argv[2],"stop")&&strcmp(argv[2],"restart")&&strcmp(argv[2],"reconfigure")))return 2;
		if(!argv[3][0]||strlen(argv[3])>127||strspn(argv[3],"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-")!=strlen(argv[3]))return 2;
		snprintf(key,sizeof key,"ctl.%s",argv[2]);value=argv[3];path=argc==5?argv[4]:"/dev/socket/property_service";
	}
	struct sockaddr_un a={.sun_family=AF_UNIX};
	if(strlen(path)>=sizeof a.sun_path)return 2;
	strcpy(a.sun_path,path);
	int fd=socket(AF_UNIX,SOCK_STREAM|SOCK_CLOEXEC,0);if(fd<0)return 1;
	struct timeval timeout={2,0};
	setsockopt(fd,SOL_SOCKET,SO_RCVTIMEO,&timeout,sizeof timeout);
	setsockopt(fd,SOL_SOCKET,SO_SNDTIMEO,&timeout,sizeof timeout);
	if(connect(fd,(struct sockaddr *)&a,sizeof a)) {close(fd);return 1;}
	char message[sizeof key+128+12];
	uint32_t code=PROP_MSG_SETPROP2,nl=(uint32_t)strlen(key),vl=(uint32_t)strlen(value);
	size_t used=0;
	memcpy(message+used,&code,4);used+=4;memcpy(message+used,&nl,4);used+=4;
	memcpy(message+used,key,nl);used+=nl;memcpy(message+used,&vl,4);used+=4;
	memcpy(message+used,value,vl);used+=vl;
	size_t sent=0;
	while(sent<used) {
		ssize_t n=send(fd,message+sent,used-sent,MSG_NOSIGNAL);
		if(n<0&&errno==EINTR)continue;
		if(n<=0) {close(fd);return 1;}
		sent+=(size_t)n;
	}
	uint32_t result=1;int read_error=read_full(fd,&result,4);close(fd);
	return read_error?1:result==0x0040?3:result?1:0;
}

int main(int argc, char **argv)
{
	if (argc > 1 && !strcmp(argv[1], "--wait-property")) return wait_property(argc, argv);
	if(argc>1&&(!strcmp(argv[1],"--service")||!strcmp(argv[1],"--log-level")||!strcmp(argv[1],"--property")))return service_client(argc,argv);
	if(argc>1&&!strcmp(argv[1],"--log-exec"))return vendor_log_exec(argc,argv);
	const char *log_path=NULL;
	for(;;) {
		if(argc>1&&!strcmp(argv[1],"--init-services")) {init_enabled=1;argc--;argv++;}
		else if(argc>2&&!strcmp(argv[1],"--log-file")) {log_path=argv[2];argc-=2;argv+=2;}
		else break;
	}
	if (argc < 3) { fprintf(stderr, "usage: %s SOCKDIR PROPFILE\n", argv[0]); return 2; }
	signal(SIGPIPE,SIG_IGN);
	if(init_enabled&&init_setup(argv[1],argv[2]))return 1;
	char p1[200], p2[200];
	mkdir(argv[1], 0755);
	char owner_path[PATH_MAX];
	if(snprintf(owner_path,sizeof owner_path,"%s/.android-shim.lock",argv[1])>=(int)sizeof owner_path)return 2;
	int owner=open(owner_path,O_CREAT|O_RDWR|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK,0600);
	struct stat owner_stat;
	if(owner<0||fstat(owner,&owner_stat)||!S_ISREG(owner_stat.st_mode)||flock(owner,LOCK_EX|LOCK_NB))return 1;
	/* As stock init, publish the protocol served here before listening: bionic reads ro.property_service.version once
	 * per process at its first set and, without "2", sends the old fixed 32+92-byte message, which cannot carry a
	 * name of 32 bytes or more (the set fails inside the caller, never reaching this service) and ignores refusals.
	 * docs/platform/persistent-properties.md */
	if(save_property(argv[2],"ro.property_service.version","2")) {fputs("Property store unavailable\n",stderr);return 1;}
	snprintf(p1, sizeof p1, "%s/logdw", argv[1]);
	snprintf(p2, sizeof p2, "%s/property_service", argv[1]);
	char p3[200];
	snprintf(p3, sizeof p3, "%s/dnsproxyd", argv[1]);
	struct pollfd pfd[5+LOG_STREAMS] = {
		{ .fd = bind_sock(p1, SOCK_DGRAM), .events = POLLIN },
		{ .fd = bind_sock(p2, SOCK_STREAM), .events = POLLIN },
		{ .fd = init_signal_fd, .events=POLLIN },
	};
	if(log_path&&vendor_log_open(log_path))fputs("Vendor log unavailable\n",stderr);
	for(int level=2;level<=7;level++) {
		char value[2]={(char)('0'+level),0};
		if(property_matches(argv[2],"flip.debug.log_level",value))vendor_log_level=level;
	}
	if(vendor_stdio_setup(argv[1]))return 1;
	pfd[3]=(struct pollfd){.fd=vendor_listener,.events=POLLIN};
	pfd[4]=(struct pollfd){.fd=bind_sock(p3,SOCK_STREAM),.events=POLLIN};   /* name lookups (android-dnsproxy.h) */
	setvbuf(stdout, NULL, _IOLBF, 0);
	printf("android-shim: %s %s\n", p1, p2);
	for (;;) {
		if(init_enabled) {
			init_tick();
			if(init_stopping&&(init_children_stopped()||init_now()>=init_stop_deadline))return 0;
		}
		for(unsigned i=0;i<LOG_STREAMS;i++)pfd[5+i]=(struct pollfd){.fd=vendor_streams[i].fd,.events=POLLIN};
		int polled=poll(pfd,5+LOG_STREAMS,init_enabled?init_timeout():-1);
		if(polled<0) {if(errno==EINTR)continue;return 1;}
		if (pfd[2].revents & POLLIN) init_signals();
		if (pfd[0].revents & POLLIN) handle_log(pfd[0].fd);
		if (pfd[1].revents & POLLIN) handle_prop(pfd[1].fd, argv[2]);
		if(pfd[3].revents&POLLIN)vendor_stdio_accept();
		if(pfd[4].revents&POLLIN)dnsproxy_accept(pfd[4].fd);
		for(unsigned i=0;i<LOG_STREAMS;i++)
			if(pfd[5+i].revents&(POLLIN|POLLHUP|POLLERR))vendor_stdio_read(i);
	}
}
