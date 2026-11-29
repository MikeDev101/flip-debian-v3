/* flip-nitz [--apply] [--mcc N] [--age-ms N] [--zoneinfo DIR] [--root DIR] [--rtc DEVICE] [NITZ-string]
 * flip-nitz --apply --replay                     (Settings, a switch turned on: the last signal again)
 * flip-nitz --set-time "YYYY-MM-DD HH:MM:SS"     (Settings, automatic date & time off: local time, zone in use)
 * flip-nitz --set-zone Area/City                 (Settings, automatic time zone off)
 * flip-nitz [--apply] --sntp ADDRESS [--sntp ADDRESS ...]   (a network came up: time from an SNTP server; numeric
 *                                                 addresses, at most four, asked in turn until one is believed)
 * Decide (and with --apply set) the clock, the hardware clock and the time zone from a NITZ URC and/or the
 * network country. Prints "time=<utc|-> zone=<name|-> clock=<set|kept|failed|off> tz=<set|kept|failed|off> rtc=<set|kept|failed|->".
 * Exit 0 ok, 1 a device write failed (everything else was still done), 2 bad input or refused.
 * The switches /etc/flip/auto_time and /etc/flip/auto_time_zone (default 1, stock Settings.Global) gate --apply:
 * with automatic time off neither clock is set ("off"), with automatic zone off no zone is applied ("off"). Every
 * --apply keeps the signal and country in /run/flip/nitz-last, so --replay can apply it when a switch is turned on.
 * The hardware clock is only ever given a network time that the decision accepted (never country-only, bogus
 * or stale input), and only when it differs; it is written from that time, so a failed write of one clock
 * never loses the other. A manual set writes and verifies the hardware clock before the system clock (see
 * nitz_manual_set). --root DIR is for fixtures: the zone link, the switches and the record go under DIR and the
 * system clock and /dev/rtc0 are never touched (an RTC named with --rtc still is); --boot-ms N stands for the
 * boot-time clock there.
 * Network time (--sntp) is the second source of automatic time, as on stock: it is used only while telephony has
 * given no time in the last 24 hours (clock=telephony otherwise) and automatic date & time is on (clock=off
 * otherwise); it never touches the zone. Prints the same line; exit 3 when no server gave a believable answer.
 * --sntp-port N is for fixtures (--root). */
#define _GNU_SOURCE
#include "nitz.h"
#include "sntp.h"

#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <poll.h>
#include <sys/random.h>
#include <sys/socket.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

/* /etc/localtime is authoritative. Serialize publication, sync both names, and repair the
 * descriptive timezone file if an interrupted earlier update left it absent or stale. */
static int set_zone(const char *root,const char *zoneinfo,const char *zone)
{
 char link[300],temporary[340],target[300],current[300],name[300],name_tmp[340],lock_path[300],directory[300];
 if(snprintf(link,sizeof link,"%s/etc/localtime",root)>=(int)sizeof link ||
    snprintf(target,sizeof target,"%s/%s",zoneinfo,zone)>=(int)sizeof target ||
    snprintf(name,sizeof name,"%s/etc/timezone",root)>=(int)sizeof name ||
    snprintf(lock_path,sizeof lock_path,"%s/etc/.flip-timezone.lock",root)>=(int)sizeof lock_path ||
    snprintf(directory,sizeof directory,"%s/etc",root)>=(int)sizeof directory) {errno=ENAMETOOLONG;return -1;}
 snprintf(temporary,sizeof temporary,"%s.new.%d",link,(int)getpid());
 snprintf(name_tmp,sizeof name_tmp,"%s.new.%d",name,(int)getpid());
 int lock=open(lock_path,O_CREAT|O_RDWR|O_CLOEXEC|O_NOFOLLOW,0600);if(lock<0)return -1;
 int result=-1,dir=-1;
 if(flock(lock,LOCK_EX))goto done;
 unlink(temporary);unlink(name_tmp);
 ssize_t n=readlink(link,current,sizeof current-1);if(n>=0)current[n]=0;
 int same=n>=0 && n<(ssize_t)sizeof current-1 && !strcmp(current,target),metadata_same=0;
 FILE *old=fopen(name,"re");
 if(old){char text[80];if(fgets(text,sizeof text,old)){size_t len=strlen(text);if(len && text[len-1]=='\n')text[len-1]=0;metadata_same=!strcmp(text,zone) && fgetc(old)==EOF;}fclose(old);}
 if(same && metadata_same){result=0;goto done;}
 dir=open(directory,O_RDONLY|O_DIRECTORY|O_CLOEXEC);if(dir<0)goto done;
 if(!metadata_same) {
  int fd=open(name_tmp,O_WRONLY|O_CREAT|O_EXCL|O_CLOEXEC|O_NOFOLLOW,0644);if(fd<0)goto done;
  char text[80];int length=snprintf(text,sizeof text,"%s\n",zone),error=0;size_t used=0;
  if(length<0 || length>=(int)sizeof text)error=ENAMETOOLONG;
  while(!error && used<(size_t)length) {
   ssize_t wrote=write(fd,text+used,(size_t)length-used);
   if(wrote<0 && errno==EINTR)continue;
   if(wrote<=0){error=wrote<0?errno:EIO;break;}used+=(size_t)wrote;
  }
  if(!error && fsync(fd))error=errno;
  if(close(fd) && !error)error=errno;
  if(error){errno=error;goto done;}
 }
 if(!same && (symlink(target,temporary) || rename(temporary,link)))goto done;
 if(!metadata_same && rename(name_tmp,name))goto done;
 if(fsync(dir))goto done;
 result=1;
done: ;
 int saved=errno;unlink(temporary);unlink(name_tmp);if(dir>=0)close(dir);close(lock);errno=saved;return result;
}

static long long boot_ms(void)
{
	struct timespec t;
	clock_gettime(CLOCK_BOOTTIME, &t);
	return t.tv_sec * 1000LL + t.tv_nsec / 1000000;
}

/* A zone the person picked: a plain name of a real tz database file. */
static int zone_file_ok(const char *zoneinfo, const char *zone)
{
	char path[300], magic[4];
	if (!nitz_zone_name_ok(zone) || snprintf(path, sizeof path, "%s/%s", zoneinfo, zone) >= (int)sizeof path) return 0;
	int fd = open(path, O_RDONLY | O_CLOEXEC);
	if (fd < 0) return 0;
	int ok = read(fd, magic, sizeof magic) == sizeof magic && !memcmp(magic, "TZif", sizeof magic);   /* a directory fails the read */
	close(fd);
	return ok;
}

static int refused(const char *why) { fprintf(stderr, "flip-nitz: %s\n", why); return 2; }

/* How old a network time signal may be and still set the clock, measured on the boot clock (suspend included):
 * stock Android 11 TimeDetectorStrategyImpl MAX_UTC_TIME_AGE_MILLIS = 24 telephony buckets of one hour. Network
 * time comes once, at registration, so a shorter limit left "Automatic date & time" turned on again unable to fix
 * the clock (found on the handset 2026-11-18, the limit was one hour). */
#define NITZ_MAX_AGE_MS (24LL * 3600000)

/* A network time the decision accepted, to both clocks: the system clock when it differs by more than the stock
 * threshold (never under a fixture root), the hardware clock when it is due. */
static void clocks_set(const char *root, const char *rtc, int64_t utc, long nsec, int *clock_set, int *rtc_state, int *failed)
{
	if (!root[0]) {
		struct timespec now;
		clock_gettime(CLOCK_REALTIME, &now);
		long long diff = (long long)utc - (long long)now.tv_sec;
		if (diff > NITZ_CLOCK_THRESHOLD_S || diff < -NITZ_CLOCK_THRESHOLD_S) {
			struct timespec t = {.tv_sec = (time_t)utc, .tv_nsec = nsec};
			if (!clock_settime(CLOCK_REALTIME, &t)) *clock_set = 1;
			else { *clock_set = -1; *failed = 1; fprintf(stderr, "flip-nitz: clock_settime: %s\n", strerror(errno)); }
		}
	}
	if (rtc) {
		*rtc_state = nitz_rtc_sync(rtc, utc);
		if (*rtc_state < 0) { *failed = 1; fprintf(stderr, "flip-nitz: %s: %s\n", rtc, strerror(errno)); }
	}
}

static int64_t clock_ms(clockid_t clock)
{
	struct timespec t;
	clock_gettime(clock, &t);
	return t.tv_sec * 1000LL + t.tv_nsec / 1000000;
}

/* One question to one SNTP server, a numeric IPv4 or IPv6 address (this tool is static: names are resolved by its
 * caller). The socket is connected, so only that server's packets arrive; an answer that is not believed (a stray
 * or forged packet) does not end the wait. 0 = believed, *offset_ms = its time minus ours. */
#define SNTP_WAIT_MS 3000
static int sntp_ask(const char *address, int port, int64_t *offset_ms)
{
	struct sockaddr_storage to;
	struct sockaddr_in *v4 = (struct sockaddr_in *)&to;
	struct sockaddr_in6 *v6 = (struct sockaddr_in6 *)&to;
	socklen_t length;
	memset(&to, 0, sizeof to);
	if (inet_pton(AF_INET, address, &v4->sin_addr) == 1) { v4->sin_family = AF_INET; v4->sin_port = htons((uint16_t)port); length = sizeof *v4; }
	else if (inet_pton(AF_INET6, address, &v6->sin6_addr) == 1) { v6->sin6_family = AF_INET6; v6->sin6_port = htons((uint16_t)port); length = sizeof *v6; }
	else { errno = EINVAL; return -1; }
	uint64_t nonce;
	unsigned char packet[SNTP_PACKET + 64];
	int fd = socket(to.ss_family, SOCK_DGRAM | SOCK_CLOEXEC, 0), result = -1;
	if (fd < 0) return -1;
	if (getrandom(&nonce, sizeof nonce, 0) == sizeof nonce && !connect(fd, (struct sockaddr *)&to, length)) {
		sntp_request(packet, nonce);
		int64_t sent = clock_ms(CLOCK_REALTIME), deadline = clock_ms(CLOCK_MONOTONIC) + SNTP_WAIT_MS;
		if (send(fd, packet, SNTP_PACKET, 0) == SNTP_PACKET) {
			for (;;) {
				int64_t left = deadline - clock_ms(CLOCK_MONOTONIC);
				struct pollfd wait = {.fd = fd, .events = POLLIN};
				if (left <= 0 || poll(&wait, 1, (int)left) <= 0) break;
				ssize_t size = recv(fd, packet, sizeof packet, 0);
				if (size < 0) break;                              /* refused: nobody listens there */
				if (!sntp_reply(packet, (size_t)size, nonce, sent, clock_ms(CLOCK_REALTIME), offset_ms)) { result = 0; break; }
			}
		}
	}
	close(fd);
	return result;
}

int main(int argc, char **argv)
{
	int apply = 0, mcc = 0, replay = 0, servers = 0, port = SNTP_PORT;
	const char *server[4];
	long long age = 0, now_boot = -1;
	const char *zoneinfo = "/usr/share/zoneinfo", *root = "", *text = NULL, *rtc = NULL, *set_time = NULL, *pick = NULL;
	for (int i = 1; i < argc; i++) {
		if (!strcmp(argv[i], "--apply")) apply = 1;
		else if (!strcmp(argv[i], "--replay")) replay = 1;
		else if (!strcmp(argv[i], "--mcc") && i + 1 < argc) mcc = atoi(argv[++i]);
		else if (!strcmp(argv[i], "--age-ms") && i + 1 < argc) age = atoll(argv[++i]);
		else if (!strcmp(argv[i], "--zoneinfo") && i + 1 < argc) zoneinfo = argv[++i];
		else if (!strcmp(argv[i], "--root") && i + 1 < argc) root = argv[++i];
		else if (!strcmp(argv[i], "--rtc") && i + 1 < argc) rtc = argv[++i];
		else if (!strcmp(argv[i], "--boot-ms") && i + 1 < argc) now_boot = atoll(argv[++i]);
		else if (!strcmp(argv[i], "--set-time") && i + 1 < argc) set_time = argv[++i];
		else if (!strcmp(argv[i], "--set-zone") && i + 1 < argc) pick = argv[++i];
		else if (!strcmp(argv[i], "--sntp") && i + 1 < argc && servers < 4) server[servers++] = argv[++i];
		else if (!strcmp(argv[i], "--sntp-port") && i + 1 < argc) port = atoi(argv[++i]);
		else if (argv[i][0] != '-' || argv[i][1] == 0) text = argv[i];
		else return 2;
	}
	if (now_boot >= 0 && !root[0]) return refused("--boot-ms is for fixtures (--root)");
	if (port != SNTP_PORT && (!root[0] || port < 1 || port > 65535)) return refused("--sntp-port is for fixtures (--root)");
	if (servers && (set_time || pick || replay || text || mcc || age)) return 2;
	if (now_boot < 0) now_boot = boot_ms();
	if (!rtc && !root[0]) rtc = "/dev/rtc0";
	if ((set_time != NULL) + (pick != NULL) + replay > 1 || ((set_time || pick) && (apply || text || mcc))) return 2;
	char link[300], record[300];
	snprintf(link, sizeof link, "%s/etc/localtime", root);
	snprintf(record, sizeof record, "%s/run/flip/nitz-last", root);
	if (set_time) {                                      /* manual date and time, in the zone in use */
		struct tm wanted;
		if (nitz_manual_parse(set_time, &wanted)) return refused("not a date and time from 2007 to 2037");
		if (nitz_switch(root, "auto_time")) return refused("automatic date & time is on");
		char spec[310];
		snprintf(spec, sizeof spec, ":%s", link);
		setenv("TZ", spec, 1);
		tzset();
		time_t utc = mktime(&wanted);                /* a time skipped by a DST change moves forward, as stock */
		if (utc == (time_t)-1) return refused("not a representable time");
		int rtc_state = -2, clock_state = 0, failed = 0;
		if (!root[0]) failed = nitz_manual_set(rtc, (int64_t)utc, &rtc_state, &clock_state) < 0;
		else if (rtc) failed = (rtc_state = nitz_rtc_sync(rtc, (int64_t)utc)) < 0;     /* fixture: never the system clock */
		if (failed) fprintf(stderr, "flip-nitz: %s: %s%s\n", clock_state < 0 ? "clock_settime" : rtc, strerror(errno),
				    rtc_state == -1 && clock_state < 0 ? " (hardware clock left at the new time)" : "");
		printf("time=%lld zone=- clock=%s tz=kept rtc=%s\n", (long long)utc,
		       clock_state > 0 ? "set" : clock_state ? "failed" : "kept",
		       rtc_state == -2 ? "-" : rtc_state == 2 ? "restored" : rtc_state > 0 ? "set" : rtc_state ? "failed" : "kept");
		return failed;
	}
	if (pick) {                                          /* manual zone */
		if (!zone_file_ok(zoneinfo, pick)) return refused("not a time zone");
		if (nitz_switch(root, "auto_time_zone")) return refused("automatic time zone is on");
		int zone_set = set_zone(root, zoneinfo, pick);
		if (zone_set < 0) fprintf(stderr, "flip-nitz: time zone: %s\n", strerror(errno));
		printf("time=- zone=%s clock=kept tz=%s rtc=-\n", pick, zone_set > 0 ? "set" : zone_set < 0 ? "failed" : "kept");
		return zone_set < 0;
	}
	char kept[80] = "";
	if (servers) {                                       /* network time: the second source, after telephony */
		int64_t offset = 0, said = 0;
		int answered = 0, kept_mcc = 0;
		for (int i = 0; i < servers && !answered; i++) {
			if (!sntp_ask(server[i], port, &offset)) answered = 1;
			else if (errno == EINVAL) return refused("--sntp takes a numeric address");
		}
		if (!answered) {
			fprintf(stderr, "flip-nitz: no network time server answered\n");
			puts("time=- zone=- clock=kept tz=kept rtc=-");
			return 3;
		}
		int64_t utc_ms = clock_ms(CLOCK_REALTIME) + offset;
		int telephony = !nitz_record_read(record, &said, &kept_mcc, kept, sizeof kept) && kept[0] &&
				now_boot - said >= 0 && now_boot - said <= NITZ_MAX_AGE_MS;
		int auto_time = !apply || nitz_switch(root, "auto_time");
		int clock_set = 0, rtc_state = -2, failed = 0;
		if (apply && auto_time && !telephony)
			clocks_set(root, rtc, utc_ms / 1000, (long)(utc_ms % 1000) * 1000000L, &clock_set, &rtc_state, &failed);
		printf("time=%lld zone=- clock=%s tz=kept rtc=%s\n", (long long)(utc_ms / 1000),
		       !auto_time ? "off" : telephony ? "telephony" : clock_set > 0 ? "set" : clock_set ? "failed" : "kept",
		       rtc_state == -2 ? "-" : rtc_state > 0 ? "set" : rtc_state ? "failed" : "kept");
		return failed;
	}
	if (replay) {                                        /* the last signal again, with its real age */
		int64_t said;
		if (!apply || text || mcc) return 2;
		if (nitz_record_read(record, &said, &mcc, kept, sizeof kept)) {
			if (errno != ENOENT) fprintf(stderr, "flip-nitz: %s: %s\n", record, strerror(errno));
			puts("time=- zone=- clock=kept tz=kept rtc=-");
			return 0;
		}
		age = now_boot - said;
		text = kept[0] && age >= 0 && age <= NITZ_MAX_AGE_MS ? kept : NULL;   /* older than a day: country only */
		if (!text) age = 0;
	}
	nitz_data data;
	const nitz_data *nitz = NULL;
	if (text) { if (nitz_parse(text, &data)) return 2; nitz = &data; }
	if (age < 0 || age > NITZ_MAX_AGE_MS) return 2;   /* a stale signal is not a time source */
	const char *iso = mcc == 1 ? "" : nitz_country(mcc);   /* 001 = test network; unknown MCC = no country */
	if (!nitz && !(iso && iso[0])) {
		if (!replay) return 2;
		puts("time=- zone=- clock=kept tz=kept rtc=-");
		return 0;
	}
	if (apply && !replay) {                              /* keep it for a switch turned on later */
		char directory[300];
		snprintf(directory, sizeof directory, "%s/run", root);
		mkdir(directory, 0755);
		snprintf(directory, sizeof directory, "%s/run/flip", root);
		mkdir(directory, 0755);
		if (nitz_record_write(record, now_boot - age, mcc, text))
			fprintf(stderr, "flip-nitz: %s: %s\n", record, strerror(errno));
	}
	int auto_time = !apply || nitz_switch(root, "auto_time"), auto_zone = !apply || nitz_switch(root, "auto_time_zone");
	char target[300], current[64] = "";      /* the zone in use: kept when it fits (stock bias) */
	ssize_t length = readlink(link, target, sizeof target - 1);
	size_t prefix = strlen(zoneinfo);
	if (length > 0) {
		target[length] = 0;
		if (!strncmp(target, zoneinfo, prefix) && target[prefix] == '/') snprintf(current, sizeof current, "%s", target + prefix + 1);
	}
	nitz_decision d;
	struct timespec now;
	clock_gettime(CLOCK_REALTIME, &now);
	nitz_decide(nitz, iso, current, age, (int64_t)now.tv_sec, zoneinfo, &d);
	int clock_set = 0, zone_set = 0, rtc_state = -2, failed = 0;      /* rtc_state: -2 not attempted */
	if (apply && d.have_time && auto_time)
		clocks_set(root, rtc, d.utc, (long)(age % 1000) * 1000000L, &clock_set, &rtc_state, &failed);
	if (apply && d.zone[0] && auto_zone) {
		zone_set = set_zone(root, zoneinfo, d.zone);
		if (zone_set < 0) { failed = 1; fprintf(stderr, "flip-nitz: time zone: %s\n", strerror(errno)); }
	}
	char when[32] = "-";
	if (d.have_time) snprintf(when, sizeof when, "%lld", (long long)d.utc);
	const char *clock_word = !auto_time && d.have_time ? "off" : clock_set > 0 ? "set" : clock_set ? "failed" : "kept";
	if (apply && d.have_time) {                          /* what the network's time did to the clock this boot: */
		char outcome[300], temporary[310], line[64];      /* the regression check reads it (35-time.silent) */
		snprintf(outcome, sizeof outcome, "%s/run/flip/nitz-outcome", root);
		snprintf(temporary, sizeof temporary, "%s.new", outcome);
		int n = snprintf(line, sizeof line, "%lld clock=%s\n", (long long)now_boot, clock_word);
		FILE *f = fopen(temporary, "w");
		if (!f || fwrite(line, 1, (size_t)n, f) != (size_t)n || fclose(f) || rename(temporary, outcome))
			fprintf(stderr, "flip-nitz: %s: %s\n", outcome, strerror(errno));
	}
	printf("time=%s zone=%s clock=%s tz=%s rtc=%s\n", when, d.zone[0] ? d.zone : "-",
	       clock_word,
	       !auto_zone && d.zone[0] ? "off" : zone_set > 0 ? "set" : zone_set < 0 ? "failed" : "kept",
	       rtc_state == -2 ? "-" : rtc_state > 0 ? "set" : rtc_state ? "failed" : "kept");
	return failed;
}
