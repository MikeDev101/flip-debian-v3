/* flip-ui platform layer: framebuffers, evdev, backlight, async jobs, test hooks.
 *
 * Test hooks (host, qemu-arm):
 *   FLIPUI_FAKEFB=file      render main display into a file with the phone's
 *                           fb0 format (240x320 in a 256-wide 32bpp RGBA buffer)
 *   FLIPUI_FAKEFB1=file     same for the outer display (128x128 RGB565)
 *   FLIPUI_KEYSCRIPT="code[:wait_ms],..."   inject key presses; 4096+N=V sets switch N (EV_SW) to V
 *   FLIPUI_EXIT_AFTER=s     exit after s seconds
 *   FLIPUI_BATTERY="ms:level:status,..."   battery level and status from ms after start-up on
 *   FLIPUI_MOCK=dir         jobs: output of "cmd" is read from dir/<first word>; a first line "#exit N" makes
 *                           the job end with status N (a failed command), "#hang" makes it a command that never
 *                           answers (ended by the job timeout, as a real one); the line is not part of the output
 *   FLIPUI_JOB_INPUT_LOG=f  with FLIPUI_MOCK: append each mocked job's standard input (tests only)
 *   FLIPUI_DEVICE_LOG=file  fake framebuffer: append the audio controls, vibrations and wake locks asked for
 */
#define _GNU_SOURCE
#include "flipui.h"
#include "../tools/flip-ui-hook.h"
#include "t9.h"
#include "../tools/flip-device-state.h"
#include "../tools/flip-file-watch.h"
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <arpa/inet.h>
#include <ifaddrs.h>
#include <netinet/in.h>
#include <linux/fb.h>
#include <linux/input.h>
#include <linux/rtnetlink.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/time.h>
#include <sys/inotify.h>
#include <sys/mman.h>
#include <sys/epoll.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/timerfd.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#define FLIP_WRITE_LOCK_TRIES 1     /* UI never waits two seconds on another writer. */
#include "../../tools/platform/atomic-file/flip_write_file.h"

int plat_exit_code = -1;
long long plat_quit_at;

/* ------------------------------------------------------------ framebuffers */
struct fb {
	int fd;
	uint8_t *mem;
	struct fb_var_screeninfo v;
	struct fb_fix_screeninfo f;
	bool fake;
};
static struct fb fb0, fb1;

#ifdef FLIP_HAVE_NATIVE_DRM
#include "native_drm.h"

static struct native_drm *drm_inner;
static struct native_drm *drm_outer;

static struct native_drm *drm_for_fb(struct fb *fb)
{
	return fb == &fb0 ? drm_inner : drm_outer;
}
#endif

static lv_display_t *disp_main, *disp_outer;
static bool screen_on = true;
static bool outer_on;
/* Animations run while a display is lit: the inner one, or the outer one (what plays there scrolls). A new animation can
 * resume LVGL's timer while both are dark, so its callback must enforce this policy too, not just the lid transition. */
static void animation_tick(lv_timer_t *timer)
{
	if(screen_on || outer_on)lv_anim_refr_now();
	else lv_timer_pause(timer);
}
static bool initial_lid_closed;
static unsigned initial_switches;
static volatile sig_atomic_t quit_requested;
static int child_pipe[2]={-1,-1};
static int wifi_link_fd=-1;
static void (*wifi_link_changed)(bool connected);
/* Room to spare: with a headset connected and a song playing 16 are taken, and each page that shows a camera, a web page,
 * a terminal or a folder needs one more. Full is a defect: whoever asked then fails, and the journal says so. */
#define PLATFORM_WATCHES 64
/* Both watch tables begin each entry with what it watches (an fd or a pid) and whether the entry is in use, so one
 * function claims a slot in either (watch_claim). */
struct watch_key {int key;bool used;};
struct fd_watch {struct watch_key k;plat_fd_cb callback;void *user;unsigned generation;short events;};
struct child_watch {struct watch_key k;plat_child_cb callback;void *user;};
static struct fd_watch fd_watches[PLATFORM_WATCHES];
static struct child_watch child_watches[PLATFORM_WATCHES];
static unsigned watch_generation;
/* A published device input (/run/flip-device/KEY, the radio adapter's callback modes): 1 only when set. */
bool plat_device_flag(const char *key) { return flip_device_read(key,0,0)==1; }
bool plat_device_known(const char *key) { return flip_device_read(key,-1,-1)>=0; }
long long plat_device_number(const char *key) { return flip_device_read_number(key,0); }
int plat_serving_mcc(void)
{
	char path[512], text[8] = "";
	if (snprintf(path, sizeof path, "%s/serving-mcc", flip_device_directory()) >= (int)sizeof path) return 0;
	FILE *f = fopen(path, "re");
	if (!f) return 0;
	if (!fgets(text, sizeof text, f)) text[0] = 0;
	fclose(f);
	int mcc = atoi(text);
	return mcc >= 200 && mcc <= 799 ? mcc : 0;
}
/* Preview: FLIPUI_WIFI_ADDRESS (none without it). */
bool plat_wifi_address(char *out, size_t size)
{
	if (getenv("FLIPUI_MOCK")) {
		const char *preview = getenv("FLIPUI_WIFI_ADDRESS");
		return preview && snprintf(out, size, "%s", preview) < (int)size;
	}
	struct ifaddrs *list; bool found = false;
	if (getifaddrs(&list)) return false;
	for (struct ifaddrs *i = list; i && !found; i = i->ifa_next)
		if (i->ifa_addr && i->ifa_addr->sa_family == AF_INET && !strcmp(i->ifa_name, "wlan0"))
			found = inet_ntop(AF_INET, &((struct sockaddr_in *)i->ifa_addr)->sin_addr, out, (socklen_t)size) != NULL;
	freeifaddrs(list);
	return found;
}
/* The Wi-Fi signal in dBm from the kernel's wireless statistics (/proc/net/wireless, wlan0's level); 0 when not
   known. Preview: FLIPUI_WIFI_RSSI. */
int plat_wifi_rssi(void)
{
	if (getenv("FLIPUI_MOCK")) { const char *preview = getenv("FLIPUI_WIFI_RSSI"); return preview ? atoi(preview) : 0; }
	FILE *f = fopen("/proc/net/wireless", "re");
	if (!f) return 0;
	char line[256]; float level = 0; bool found = false;
	while (!found && fgets(line, sizeof line, f))
		found = sscanf(line, " wlan0: %*x %*f %f", &level) == 1;
	fclose(f);
	return found && level < 0 && level > -128 ? (int)level : 0;
}
bool plat_write_file(const char *path,const char *text) { return plat_write_file_group(path,text,(gid_t)-1); }
/* root, or a member of GROUP, may give a file to GROUP (the GUI as flip-ui is in group radio, privileges.md, The GUI) */
static bool may_give_to(gid_t group)
{
	if (!geteuid() || getegid() == group) return true;
	gid_t list[64]; int n = getgroups(64, list);
	for (int i = 0; i < n; i++) if (list[i] == group) return true;
	return false;
}
bool plat_write_file_group(const char *path,const char *text,gid_t group)
{
	if(!text || (getenv("FLIPUI_MOCK") && getenv("FLIPUI_WRITE_FAIL"))){shell_toast("Could not save");return false;}
	/* the phone's GUI gives the file to the group; host tests run as a user outside it, who keeps it private */
	enum flip_write_result result=group==(gid_t)-1 || !may_give_to(group) ? flip_write_file(path,text,strlen(text),0600)
		: flip_write_file_owned(path,text,strlen(text),0640,(uid_t)-1,group);
	if(result==FLIP_WRITE_FAILED){
        int error=errno;
        fprintf(stderr,"flip-ui: cannot save %s: errno=%d (%s)\n",path,error,strerror(error));
        shell_toast("Could not save");errno=error;return false;
    }
	if(result==FLIP_WRITE_UNCONFIRMED)shell_toast_outcome("Settings sync failed");
	return true;                    /* published, even if final durability is uncertain */
}
static int timezone_fd=-1;
static char timezone_path[512];
static void (*zone_changed)(void);
void plat_watch_time_zone(void (*changed)(void)) { zone_changed=changed; }
static int modem_watch_fd=-1;
static bool modem_event, battery_event;
static void (*modem_events_changed)(void);
static int uevent_fd=-1, clock_fd=-1;

/* glibc caches /etc/localtime even after its symlink changes. Reload the
 * authoritative file on replacement, using the existing event loop. */
static void timezone_reload(void)
{
	char magic[4];int fd=open(timezone_path,O_RDONLY|O_CLOEXEC);
	if(fd<0)return;
	ssize_t n=read(fd,magic,sizeof magic);close(fd);
	if(n!=sizeof magic || memcmp(magic,"TZif",sizeof magic))return;
	char value[sizeof timezone_path+1];snprintf(value,sizeof value,":%s",timezone_path);
	/* A POSIX zone clears glibc's file cache too: changing only the path spelling
	 * can retain a same-inode file rewritten within the same timestamp second. */
	if(setenv("TZ","UTC0",1))return;
	tzset();
	if(setenv("TZ",value,1))return;
	tzset();
	if(zone_changed)zone_changed();
}
/* The zone in use, as a tz database name ("America/New_York"), from the link the zone helper writes; "" if none. */
bool plat_time_zone(char *out,size_t size)
{
	char target[512];
	const char *link=timezone_path[0]?timezone_path:"/etc/localtime";
	ssize_t n=readlink(link,target,sizeof target-1);
	out[0]=0;
	if(n<=0)return false;
	target[n]=0;
	const char *name=strstr(target,"zoneinfo/");
	if(!name)return false;
	snprintf(out,size,"%s",name+9);
	return out[0]!=0;
}
/* UTC offset of a tz database zone at `when`, in seconds; false if the zone is not installed. The interface's
 * own zone is restored (TZ and glibc's cache) before returning. */
bool plat_zone_offset(const char *zone,time_t when,long *offset)
{
	char spec[300];struct tm tm;
	if(snprintf(spec,sizeof spec,"/usr/share/zoneinfo/%s",zone)>=(int)sizeof spec || access(spec,R_OK))return false;
	memmove(spec+1,spec,strlen(spec)+1);spec[0]=':';
	const char *own=getenv("TZ");char *saved=own?strdup(own):NULL;
	if(own && !saved)return false;
	bool ok=!setenv("TZ",spec,1);
	if(ok){tzset();ok=localtime_r(&when,&tm)!=NULL;if(ok)*offset=tm.tm_gmtoff;}
	if(saved){setenv("TZ",saved,1);free(saved);}else unsetenv("TZ");
	tzset();
	return ok;
}
static void timezone_events(int fd,short events,void *user)
{
	(void)events;(void)user;
	union {char bytes[4096];struct inotify_event align;} buffer;
	ssize_t n;bool changed=false;
	while((n=read(fd,buffer.bytes,sizeof buffer.bytes))>0) {
		for(char *p=buffer.bytes;p<buffer.bytes+n;) {
			struct inotify_event *event=(void *)p;
			if((event->mask&IN_Q_OVERFLOW) || (event->len && !strcmp(event->name,"localtime")))changed=true;
			p+=sizeof *event+event->len;
		}
	}
	if(changed)timezone_reload();
}
static void timezone_init(void)
{
	const char *directory=getenv("FLIPUI_TIMEZONE_DIR");
	/* An explicit caller-supplied TZ remains authoritative in previews/tools. */
	if(!directory && getenv("TZ"))return;
	if(!directory)directory="/etc";
	if(directory[0]!='/')return;
	if(snprintf(timezone_path,sizeof timezone_path,"%s/localtime",directory)>=(int)sizeof timezone_path)return;
	timezone_fd=inotify_init1(IN_CLOEXEC|IN_NONBLOCK);
	if(timezone_fd>=0 && (inotify_add_watch(timezone_fd,directory,IN_MOVED_TO|IN_CREATE|IN_CLOSE_WRITE|IN_ATTRIB)<0 ||
		!plat_watch_fd(timezone_fd,timezone_events,NULL))) {close(timezone_fd);timezone_fd=-1;}
	if(timezone_fd<0)fputs("flip-ui: timezone change watch unavailable\n",stderr);
	timezone_reload();
}

/* The free entry for a new watch of `key` in a table of PLATFORM_WATCHES entries `size` bytes apart, each beginning
 * with its watch_key; -1 when `key` is watched already or the table is full. */
static int watch_claim(void *table,size_t size,int key)
{
	int free_at=-1;
	for (unsigned i=0;i<PLATFORM_WATCHES;i++) {
		const struct watch_key *k=(const struct watch_key *)((const char *)table+i*size);
		if (k->used && k->key==key) return -1;
		if (!k->used && free_at<0) free_at=(int)i;
	}
	if (free_at<0) fprintf(stderr,"flip-ui: all %d watches are taken\n",PLATFORM_WATCHES);
	return free_at;
}
bool plat_watch_fd_events(int fd,short events,plat_fd_cb callback,void *user)
{
	int at=fd<0 || !callback ? -1 : watch_claim(fd_watches,sizeof fd_watches[0],fd);
	if (at<0) return false;
	fd_watches[at]=(struct fd_watch){{fd,true},callback,user,++watch_generation,events};
	return true;
}
bool plat_watch_fd(int fd,plat_fd_cb callback,void *user) {return plat_watch_fd_events(fd,POLLIN,callback,user);}
void plat_listen(const char *name, const char *test_path, plat_fd_cb arriving)
{
	struct sockaddr_un address = {.sun_family = AF_UNIX};
	const char *test = getenv("FLIPUI_MOCK") ? getenv(test_path) : NULL;
	if (getenv("FLIPUI_MOCK") && !test) return;
	if (snprintf(address.sun_path, sizeof address.sun_path, "%s%s", test ? test : "/run/flip-ui/", test ? "" : name) >= (int)sizeof address.sun_path) return;
	unlink(address.sun_path);
	int listener = socket(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
	if (listener < 0 || bind(listener, (struct sockaddr *)&address, sizeof address) || chmod(address.sun_path, 0600) ||
	    listen(listener, 4) || !plat_watch_fd(listener, arriving, NULL)) {
		fprintf(stderr, "flip-ui: %s cannot be listened to: %m\n", name);
		if (listener >= 0) close(listener);
	}
}
bool plat_read_texts(const int *connection, void (*said)(char *text))
{
	int fd = *connection;
	while (*connection == fd) {
		char text[1024]; ssize_t n = recv(fd, text, sizeof text - 1, MSG_DONTWAIT);
		if (n < 0 && errno == EINTR) continue;
		if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) return true;
		if (n <= 0) return false;
		text[n] = 0;
		said(text);
	}
	return true;
}
int plat_accept_own(int listener)
{
	struct ucred peer; socklen_t length = sizeof peer;
	int fd = accept4(listener, NULL, NULL, SOCK_CLOEXEC | SOCK_NONBLOCK);
	if (fd < 0 || (!getsockopt(fd, SOL_SOCKET, SO_PEERCRED, &peer, &length) && peer.uid == geteuid())) return fd;
	close(fd);
	return -1;
}

/* Deadlines that wake the phone from suspend (Clock's alarms and its timer): see flipui.h. */
struct wake_timer { int timer, epoll; plat_fd_cb fired; void *user; };
static struct wake_timer wake_timers[2];
static void wake_ready(int fd, short events, void *user)
{
	(void)fd;
	struct wake_timer *w = user;
	struct epoll_event event;
	if (w->epoll >= 0) epoll_wait(w->epoll, &event, 1, 0);       /* taken: the kernel keeps the phone awake meanwhile */
	w->fired(w->timer, events, w->user);
	if (w->epoll >= 0) epoll_wait(w->epoll, &event, 1, 0);       /* nothing pending: the wake-up source is released */
}
int plat_wake_timer(clockid_t alarm_clock, clockid_t plain_clock, plat_fd_cb fired, void *user, int *no_wake, bool *watched)
{
	struct wake_timer *w = NULL;
	for (unsigned i = 0; i < sizeof wake_timers / sizeof *wake_timers && !w; i++) if (!wake_timers[i].fired) w = &wake_timers[i];
	*watched = false; *no_wake = 0;
	if (!w) return -1;
	int timer = timerfd_create(alarm_clock, TFD_CLOEXEC | TFD_NONBLOCK);
	if (timer < 0) {
		*no_wake = errno;                                       /* no CAP_WAKE_ALARM: rings only while awake */
		timer = timerfd_create(plain_clock, TFD_CLOEXEC | TFD_NONBLOCK);
	}
	if (timer < 0) return -1;
	*w = (struct wake_timer){timer, epoll_create1(EPOLL_CLOEXEC), fired, user};
	struct epoll_event event = {.events = EPOLLIN | EPOLLWAKEUP, .data.fd = timer};
	if (w->epoll >= 0 && epoll_ctl(w->epoll, EPOLL_CTL_ADD, timer, &event) && errno == EPERM) {
		event.events = EPOLLIN;                                 /* no CAP_BLOCK_SUSPEND: the 3 s settle of flip-suspendd */
		epoll_ctl(w->epoll, EPOLL_CTL_ADD, timer, &event);
	}
	*watched = plat_watch_fd(w->epoll >= 0 ? w->epoll : timer, wake_ready, w);
	return timer;
}
void plat_unwatch_fd(int fd)
{
	for (unsigned i=0;i<PLATFORM_WATCHES;i++) if (fd_watches[i].k.used && fd_watches[i].k.key==fd) memset(&fd_watches[i],0,sizeof fd_watches[i]);
}

static void watch_close(int *fd)
{
	if (*fd < 0) return;
	plat_unwatch_fd(*fd);
	close(*fd);
	*fd = -1;
}

/* The journal is watched by name (build/tools/flip-file-watch.h): the file itself while it exists, its directory
 * only while it does not. /run also holds files other daemons replace many times a second. */
static struct flip_file_watch modem_watch = {.fd = -1, .file = -1, .directory = -1};

static void modem_watch_ready(int fd, short events, void *user)
{
	(void)fd; (void)user;
	enum flip_watch_result result = events & (POLLERR | POLLHUP | POLLNVAL) ? FLIP_WATCH_FAILED
	                                : flip_file_watch_read(&modem_watch);
	if (result == FLIP_WATCH_FAILED) watch_close(&modem_watch_fd);
	modem_event = result != FLIP_WATCH_QUIET;
	if (modem_event) modem_events_changed();
}

void plat_watch_modem_events(const char *path, void (*changed)(void))
{
	if (modem_watch_fd >= 0) return;
	modem_events_changed = changed;
	/* Establish the initial reader cursor before arming. A subsequent read
	 * covers any creation or append before the watch took effect. */
	changed();
	modem_watch_fd = flip_file_watch_open(&modem_watch, path, false);
	if (modem_watch_fd < 0) return;
	if (!plat_watch_fd(modem_watch_fd, modem_watch_ready, NULL)) {
		watch_close(&modem_watch_fd);
		return;
	}
	changed();
}

static void wifi_link_refresh(void)
{
 static bool connected;
 char carrier='0';
 int fd=open("/sys/class/net/wlan0/carrier",O_RDONLY|O_CLOEXEC);
 if(fd>=0) {
  if(read(fd,&carrier,1)!=1)carrier='0';
  close(fd);
 }
 bool up=carrier=='1';
 if(up!=connected){connected=up;wifi_link_changed(up);}
}

static void wifi_link_events(int fd,short events,void *user)
{
 (void)events;(void)user;
 /* A link event is a hint. Read the current carrier so delayed link messages
  * and dropped notifications cannot replay an older association. */
 char byte;
 for(unsigned i=0;i<16;i++)if(recv(fd,&byte,1,0)<0)break;
 wifi_link_refresh();
}

void plat_watch_wifi(void (*changed)(bool connected))
{
 wifi_link_changed=changed;
 wifi_link_fd=socket(AF_NETLINK,SOCK_RAW|SOCK_CLOEXEC|SOCK_NONBLOCK,NETLINK_ROUTE);
 struct sockaddr_nl address={.nl_family=AF_NETLINK,.nl_groups=RTMGRP_LINK};
 if(wifi_link_fd>=0 && (bind(wifi_link_fd,(struct sockaddr *)&address,sizeof address)<0 ||
    !plat_watch_fd(wifi_link_fd,wifi_link_events,NULL))) {close(wifi_link_fd);wifi_link_fd=-1;}
 if(wifi_link_fd<0)fputs("flip-ui: Wi-Fi link change watch unavailable\n",stderr);
 wifi_link_refresh();
}
bool plat_watch_child(int pid,plat_child_cb callback,void *user)
{
	int at=pid<=0 || !callback || child_pipe[0]<0 ? -1 : watch_claim(child_watches,sizeof child_watches[0],pid);
	if (at<0) return false;
	child_watches[at]=(struct child_watch){{pid,true},callback,user};
	return true;
}
static void child_signal(int signal_number)
{
	(void)signal_number;int error=errno;
	if (child_pipe[1]>=0) {char value=1;ssize_t n=write(child_pipe[1],&value,1);(void)n;}errno=error;
}
static void child_events(int fd,short events,void *user)
{
	(void)events;(void)user;char bytes[64];while (read(fd,bytes,sizeof bytes)>0) {}
	for (unsigned i=0;i<PLATFORM_WATCHES;i++) if (child_watches[i].k.used) {
		int status;int pid=waitpid(child_watches[i].k.key,&status,WNOHANG);
		if (pid<=0) continue;
		struct child_watch watch=child_watches[i];memset(&child_watches[i],0,sizeof child_watches[i]);
		watch.callback(status,watch.user);
	}
}

static int fb_open(struct fb *fb, const char *dev, const char *fake, int w, int h, int bpp)
{
	memset(fb, 0, sizeof *fb);
#ifdef FLIP_HAVE_NATIVE_DRM
	const char *use_drm = getenv("FLIPUI_DRM");

	if (!fake && use_drm && !strcmp(use_drm, "1")) {
		const char *path = fb == &fb0 ?
			"/dev/dri/by-path/platform-1400b000.display-dma-card" :
			"/dev/dri/by-path/platform-1100a000.spi-cs-0-card";

		struct native_drm *drm =
			native_drm_open(path, w, h, bpp);

		if (!drm)
			return -1;

		fb->fd = -1;
		fb->v.xres = fb->v.xres_virtual = w;
		fb->v.yres = fb->v.yres_virtual = h;
		fb->v.bits_per_pixel = bpp;
		fb->f.line_length = w * (bpp / 8);

		fb->v.red.offset = bpp == 32 ? 16 : 11;
		fb->v.green.offset = bpp == 32 ? 8 : 5;
		fb->v.blue.offset = 0;

		fb->v.red.length = bpp == 32 ? 8 : 5;
		fb->v.green.length = bpp == 32 ? 8 : 6;
		fb->v.blue.length = bpp == 32 ? 8 : 5;

		fb->mem = calloc(h, fb->f.line_length);

		if (!fb->mem) {
			native_drm_close(drm);
			return -1;
		}

		if (fb == &fb0)
			drm_inner = drm;
		else
			drm_outer = drm;

		return 0;
	}
#endif

	if (fake) {
		fb->fake = true;
		fb->v.xres = w; fb->v.yres = h; fb->v.bits_per_pixel = bpp;
		if (bpp == 32) {
			fb->v.xres_virtual = 256; fb->v.yres_virtual = h * 3; fb->f.line_length = 1024;
			fb->v.red.offset = 0; fb->v.green.offset = 8; fb->v.blue.offset = 16; fb->v.transp.offset = 24;
			fb->v.red.length = fb->v.green.length = fb->v.blue.length = fb->v.transp.length = 8;
		} else {
			fb->v.xres_virtual = w; fb->v.yres_virtual = h; fb->f.line_length = w * 2;
			fb->v.red.offset = 11; fb->v.red.length = 5; fb->v.green.offset = 5; fb->v.green.length = 6;
			fb->v.blue.offset = 0; fb->v.blue.length = 5;
		}
		fb->fd = open(fake, O_RDWR | O_CREAT | O_CLOEXEC, 0644);
		if (fb->fd < 0 || ftruncate(fb->fd, fb->f.line_length * fb->v.yres_virtual)) return -1;
	} else {
		fb->fd = open(dev, O_RDWR | O_CLOEXEC);
		if (fb->fd < 0) return -1;
		if (ioctl(fb->fd, FBIOGET_VSCREENINFO, &fb->v) || ioctl(fb->fd, FBIOGET_FSCREENINFO, &fb->f)) {
			close(fb->fd); return -1;
		}
	}
	fb->mem = mmap(NULL, fb->f.line_length * fb->v.yres_virtual, PROT_READ | PROT_WRITE, MAP_SHARED, fb->fd, 0);
	if (fb->mem == MAP_FAILED) { close(fb->fd); return -1; }
	return 0;
}

/* LVGL renders XRGB8888 (bytes B,G,R,X); fb0 wants R at offset 0 etc. */
/* Key to screen (the budget: <= 50 ms): the kernel's time of the first key press not yet shown and,
 * when the frame after it reaches the panel, the difference appended to /run/flip-ui/key-latency, only while a
 * measuring tool has created that file (tools/acceptance/phone-journey/journeys/key_latency.py). Otherwise one
 * failed open per frame that follows a key. */
static struct timeval key_unshown;
static void key_latency_shown(void)
{
	if (!key_unshown.tv_sec) return;
	struct timeval now;
	gettimeofday(&now, NULL);                              /* evdev's clock: CLOCK_REALTIME */
	long long ms = (now.tv_sec - key_unshown.tv_sec) * 1000LL + (now.tv_usec - key_unshown.tv_usec) / 1000;
	key_unshown = (struct timeval){0};
	int fd = ms >= 0 && ms < 2000 ? open("/run/flip-ui/key-latency", O_WRONLY | O_APPEND | O_CLOEXEC) : -1;
	if (fd < 0) return;
	char line[24];
	int n = snprintf(line, sizeof line, "%lld\n", ms);
	if (write(fd, line, (size_t)n) != n) {}
	close(fd);
}


static int fb_present(struct fb *fb)
{
#ifdef FLIP_HAVE_NATIVE_DRM
	struct native_drm *drm = drm_for_fb(fb);

	if (drm)
		return native_drm_present(
			drm, fb->mem, fb->f.line_length);
#endif

	fb->v.yoffset = 0;
	fb->v.activate = FB_ACTIVATE_NOW | FB_ACTIVATE_FORCE;

	return ioctl(fb->fd, FBIOPAN_DISPLAY, &fb->v);
}

static int fb_blank(struct fb *fb, bool on)
{
#ifdef FLIP_HAVE_NATIVE_DRM
	struct native_drm *drm = drm_for_fb(fb);

	if (drm)
		return native_drm_power(drm, on);
#endif

	return ioctl(fb->fd, FBIOBLANK,
		on ? FB_BLANK_UNBLANK : FB_BLANK_POWERDOWN);
}

/* Motion between pages and rows (motion.c): the timer runs only while something moves. */
static lv_timer_t *motion_timer;
static int main_present(void)
{
	unsigned pitch = fb0.f.line_length / 4;
	const uint32_t *moving = motion_picture((const uint32_t *)fb0.mem, pitch);
	if (moving && fb0.fake) {               /* tests: every picture of a motion, appended to a file */
		FILE *f = fopen(getenv("FLIPUI_SLIDES"), "ab");
		if (f) { fwrite(moving, fb0.f.line_length, SCR_H, f); fclose(f); }
	}
	if (fb0.fake) return 0;
#ifdef FLIP_HAVE_NATIVE_DRM
	if (moving && drm_inner) return native_drm_present(drm_inner, moving, fb0.f.line_length);
#endif
	motion_stop();                          /* a panel without page flips: the new picture at once */
	return fb_present(&fb0);
}
static void motion_tick(lv_timer_t *timer)
{
	(void)timer;
	if (motion_running() && !main_present()) key_latency_shown();
	if (motion_running()) return;
	lv_timer_delete(motion_timer);
	motion_timer = NULL;
}

static void flush_main(lv_display_t *d, const lv_area_t *a, uint8_t *px)
{
	if (screen_on) {
		static bool drawing;            /* at a frame's first part fb0 still holds the last picture */
		if (!drawing && (!fb0.fake || getenv("FLIPUI_SLIDES"))) motion_frame((const uint32_t *)fb0.mem, fb0.f.line_length / 4);
		drawing = !lv_display_flush_is_last(d);
		int w = lv_area_get_width(a);
		for (int y = a->y1; y <= a->y2; y++) {
			const uint32_t *src = (const uint32_t *)px + (y - a->y1) * w;
			uint32_t *dst = (uint32_t *)(fb0.mem + y * fb0.f.line_length) + a->x1;
			for (int x = 0; x < w; x++) {
				uint32_t c = src[x];
				uint32_t r = (c >> 16) & 0xff, g = (c >> 8) & 0xff, b = c & 0xff;
				dst[x] = (r << fb0.v.red.offset) | (g << fb0.v.green.offset) | (b << fb0.v.blue.offset) |
					 (fb0.v.transp.length ? 0xffu << fb0.v.transp.offset : 0);
			}
		}
		/* what is drawn while something moves shows with its next step */
		bool under_way = motion_timer && motion_running();
		if (!drawing && motion_running() && !motion_timer) motion_timer = lv_timer_create(motion_tick, LV_DEF_REFR_PERIOD, NULL);
		if (!drawing && fb0.fake) main_present();
		if (lv_display_flush_is_last(d) && !fb0.fake) {
			fb0.v.yoffset = 0;
			fb0.v.activate = FB_ACTIVATE_NOW | FB_ACTIVATE_FORCE;
			int shown = under_way ? -1 : main_present(); /* SPI refreshes on pan */
			if (!shown) key_latency_shown();
			static bool home_measured;
			page_t *page = page_top();
			/* Home, or the keyguard (phone lock, SIM PIN) or first setup (a new install) when it is the first
			 * screen: the first one a person can use; Home waited for the unlock otherwise (57 s "boot" after a
			 * locked reboot), and a new install's first boot would have no stamp at all */
			if (!shown && !home_measured && page && (!page->title[0] || sim_lock_restricted() || first_boot_on_top())) {
				home_measured = true;
				int fd = open("/run/flip-ui/home-first-frame", O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0644);
				if (fd >= 0) {
					struct timespec boot; clock_gettime(CLOCK_BOOTTIME, &boot);
					char line[80];
					int n = snprintf(line, sizeof line, "%ld %lld\n", (long)getpid(),
						boot.tv_sec * 1000LL + boot.tv_nsec / 1000000);
					if (write(fd, line, (size_t)n) != n) unlink("/run/flip-ui/home-first-frame");
					close(fd);
				}
			}
		}
	}
	lv_display_flush_ready(d);
}

/* outer display renders RGB565 directly (fb1 is standard little-endian RGB565) */
static void flush_outer(lv_display_t *d, const lv_area_t *a, uint8_t *px)
{
	int w = lv_area_get_width(a);
	for (int y = a->y1; y <= a->y2; y++)
		memcpy(fb1.mem + y * fb1.f.line_length + a->x1 * 2, px + (y - a->y1) * w * 2, w * 2);
	if (lv_display_flush_is_last(d) && !fb1.fake && outer_on) {
#ifdef FLIP_HAVE_NATIVE_DRM
		if (drm_outer) {
			if (fb_present(&fb1))
				perror("outer DRM present");
			lv_display_flush_ready(d);
			return;
		}
#endif

		/* fb_write marks the display dirty explicitly. A populated mmap alone
		 * does not prove that the SPI panel has received the frame. */
		size_t size = fb1.f.line_length * fb1.v.yres;
		if (pwrite(fb1.fd, fb1.mem, size, 0) != (ssize_t)size) perror("outer framebuffer write");
		if (fsync(fb1.fd) < 0) perror("outer framebuffer sync");
	}
	lv_display_flush_ready(d);
}

lv_display_t *plat_main_display(void) { return disp_main; }
lv_display_t *plat_outer_display(void) { return disp_outer; }

/* --------------------------------------------------------------- sysfs etc */
static void write_sysfs(const char *path, const char *val)
{
	int fd = open(path, O_WRONLY | O_CLOEXEC);
	if (fd < 0) return;
	if (write(fd, val, strlen(val)) < 0) { /* ignore */ }
	close(fd);
}

static int backlight_level = 120;
/* A mainline kernel's main backlight (Vortex V3): a few levels of its own, scaled from the setting's 0..255. The
 * display driver darkens it with the panel, so the level is only ever set for a lit screen. FLIPUI_BACKLIGHT: tests. */
static const char *main_backlight(void)
{
	const char *path = getenv("FLIPUI_BACKLIGHT");
	return path ? path : fb0.fake ? "" : "/sys/class/backlight/inner-lcd-backlight";
}
int plat_backlight_levels(void)
{
	static int levels = -1;
	if (levels >= 0) return levels;
	char path[160];
	snprintf(path, sizeof path, "%s/max_brightness", main_backlight());
	FILE *f = fopen(path, "r");
	if (!f || fscanf(f, "%d", &levels) != 1 || levels < 0) levels = 0;
	if (f) fclose(f);
	return levels;
}
static void write_main_level(int raw)
{
	int levels = plat_backlight_levels(), level = (raw * levels + 127) / 255;
	char path[160], value[16];
	snprintf(path, sizeof path, "%s/brightness", main_backlight());
	snprintf(value, sizeof value, "%d", level < 1 ? 1 : level > levels ? levels : level);
	write_sysfs(path, value);
}
/* The keypad light: lit with the screen and by every key, dark again after KEYPAD_LIGHT_MS without a key (or with the
 * screen), so it does not stay on for the whole screen timeout. */
#define KEYPAD_LIGHT_MS 10000
static long long keypad_off_at;            /* 0: dark */
static void keypad_light(bool on)
{
	if (on != (keypad_off_at != 0)) write_sysfs("/sys/class/leds/button-backlight/brightness", on ? "255" : "0");
	keypad_off_at = on ? plat_now_ms() + KEYPAD_LIGHT_MS : 0;
}
static unsigned screen_offs;     /* times the main display went dark (lid, timeout, power key): the phone lock counts them */
int plat_owner_start(const char *path, char *const argv[], bool handed, size_t bytes, int *control, int *memory, void **shared)
{
	int pair[2];
	*control = *memory = -1; *shared = NULL;
	if (socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC | SOCK_NONBLOCK, 0, pair)) return -1;
	*control = pair[0];
	*memory = memfd_create(argv[0], MFD_CLOEXEC | MFD_ALLOW_SEALING);
	if (*memory >= 0 && !ftruncate(*memory, (off_t)bytes) && !fcntl(*memory, F_ADD_SEALS, F_SEAL_GROW | F_SEAL_SHRINK | F_SEAL_SEAL))
		*shared = mmap(NULL, bytes, PROT_READ, MAP_SHARED, *memory, 0);
	if (!*shared || *shared == MAP_FAILED) { close(pair[1]); return -1; }
	int pid = fork();
	if (!pid) {
		/* Duplicate away from target descriptors first, so 3/4 can never
		 * clobber the socket or memfd that has yet to be duplicated. */
		int own = fcntl(pair[1], F_DUPFD_CLOEXEC, 20), pixels = fcntl(*memory, F_DUPFD_CLOEXEC, 20);
		if (own < 0 || pixels < 0 || dup2(own, 3) < 0 || dup2(pixels, 4) < 0) _exit(127);
		/* not root (the GUI as flip-ui): the owner runs in flip-hookd with these two (privileges.md, The GUI) */
		if (geteuid() && handed) {
			const int passed[2] = {3, 4};
			_exit(ui_hook_exit_code(ui_hook_run(argv, passed, 2)));
		}
		execv(path, argv); _exit(127);
	}
	close(pair[1]);
	return pid;
}
void plat_backlight(bool on)
{
	char b[16];
	FILE *f = fopen("/etc/flip/brightness", "r");
	if (f) { if (fscanf(f, "%d", &backlight_level) != 1) backlight_level = 120; fclose(f); }
	snprintf(b, sizeof b, "%d", on ? backlight_level : 0);
	if (on && plat_backlight_levels()) write_main_level(backlight_level);
	if (!fb0.fake) {
		/* The panel and its controller are powered down while the screen is off, as the outer display and stock
		 * (display power off): with only the backlight at 0 the panel kept scanning, ~62 tearing-effect interrupts
		 * a second. Power comes back before the backlight, so nothing stale is lit. */
		if (on && !screen_on && fb_blank(&fb0, true) < 0) perror("main display power");
		write_sysfs("/sys/class/leds/lcd-backlight/brightness", b);
		if (!on && screen_on && fb_blank(&fb0, false) < 0) perror("main display power");
		keypad_light(on);
		/* screen on = keep the system awake (flip-suspendd); off = allow suspend */
		write_sysfs(on ? "/sys/power/wake_lock" : "/sys/power/wake_unlock", "flip-ui");
        static int reported=-1;
        if (reported!=(int)on && !flip_device_publish("display",on)) reported=on;
	}
	bool was = screen_on;
	screen_on = on;
	if (was && !on) screen_offs++;
	lv_timer_t *animation=lv_anim_get_timer();
	if(!on)lv_timer_pause(animation);
	else if(!was && lv_anim_count_running())lv_timer_resume(animation);
	if (!on) motion_dark();
	if (on && !was) lv_obj_invalidate(lv_display_get_screen_active(disp_main));
	if (on != was) web_display(on);
}
bool plat_screen_on(void) { return screen_on; }
unsigned plat_screen_offs(void) { return screen_offs; }
bool plat_lid_closed(void) { return initial_lid_closed; }
unsigned plat_switches(void) { return initial_switches; }
bool plat_outer_on(void) { return disp_outer && outer_on; }
/* What the dark loop relies on to be woken instead of looking once a second. */
bool plat_events_watched(void)
{
	return child_pipe[0] >= 0 && modem_watch_fd >= 0 &&
		(fb0.fake || uevent_fd >= 0) && (!plat_outer_on() || clock_fd >= 0);
}
static void device_log(const char *format, const char *value)
{
    const char *path=getenv("FLIPUI_DEVICE_LOG");
    FILE *log=fb0.fake && path ? fopen(path,"a") : NULL;
    if(!log)return;
    fprintf(log,"%lld ",plat_now_ms());fprintf(log,format,value);fputc('\n',log);fclose(log);
}
void plat_keep_awake(bool awake)
{
    static bool held;
    if (held == awake) return;
    held = awake;
    device_log("%s flip-alarm", awake ? "wake_lock" : "wake_unlock");
    if (!fb0.fake) write_sysfs(awake ? "/sys/power/wake_lock" : "/sys/power/wake_unlock", "flip-alarm");
}
void plat_vibrate(unsigned milliseconds)
{
    char logged[16];snprintf(logged,sizeof logged,"%u",milliseconds);device_log("vibrate %s",logged);
    if (fb0.fake) return;
    char value[24];
    write_sysfs("/sys/class/leds/vibrator/trigger","transient");
    snprintf(value,sizeof value,"%u",milliseconds);
    if (milliseconds) write_sysfs("/sys/class/leds/vibrator/duration",value);
    write_sysfs("/sys/class/leds/vibrator/activate",milliseconds?"1":"0");
}

const char *plat_modem_status_path(void)
{
    const char *path=getenv("FLIPUI_MODEM_STATUS");
    return fb0.fake && path ? path:"/run/flip-modem.sock.status";
}
bool job_output_line(const char *output, const char *line)
{
    size_t length = strlen(line);
    for (const char *at = output; at && *at; at = strchr(at, '\n') ? strchr(at, '\n') + 1 : NULL)
        if (!strncmp(at, line, length) && (at[length] == '\n' || at[length] == '\r' || !at[length])) return true;
    return false;
}
bool plat_modem_status(struct plat_modem *m)
{
    *m=(struct plat_modem){.sim=-1,.registration=-1,.rat=-1,.rssi=99,.level=-1};
    FILE *f=fopen(plat_modem_status_path(),"r");
    if(!f)return false;
    long pid=0;int sim=-1,registration=-1,rat=-1,rssi=99,level=-1;
    bool valid=fscanf(f,"%ld %d %d %d %d %d",&pid,&sim,&registration,&rat,&rssi,&level)>=5;
    fclose(f);
    char path[64],comm[32]="";
    snprintf(path,sizeof path,"/proc/%ld/comm",pid);
    f=valid && pid>1 ? fopen(path,"r"):NULL;
    if(f){if(!fgets(comm,sizeof comm,f))comm[0]=0;fclose(f);}
    bool stock=!strcmp(comm,"flip-rild\n");       /* it publishes stock's level; the others the raw rssi */
    if(!stock && strcmp(comm,"flip-modemd\n") && strcmp(comm,"flip-mm-status\n"))return false;
    *m=(struct plat_modem){.pid=pid,.sim=sim,.registration=registration,.rat=rat,.rssi=rssi,.level=level,
                           .legacy=!stock};
    return true;
}
void plat_set_lid(bool closed) {initial_lid_closed=closed;}

/* A dark display is not drawn: LVGL records nothing to redraw on it and its refresh timer stays paused (a text or
 * layout change would resume it): an event while the screens are off no longer also renders a frame nobody sees,
 * about half its CPU time. Layout waits too; lit again, the display is laid out and drawn whole. */
static bool main_drawn = true, outer_drawn = true;
static void refresh_requested(lv_event_t *event)    /* runs after LVGL's own handler, which resumed the timer */
{
	if (!*(bool *)lv_event_get_user_data(event)) lv_timer_pause(lv_display_get_refr_timer(lv_event_get_target(event)));
}
static void display_drawn(lv_display_t *display, bool *drawn, bool lit)
{
	if (!display || *drawn == lit) return;
	*drawn = lit;
	lv_display_enable_invalidation(display, lit);
	lv_timer_t *refresh = lv_display_get_refr_timer(display);
	if (!lit) { lv_timer_pause(refresh); return; }
	lv_obj_invalidate(lv_display_get_screen_active(display));
	lv_timer_resume(refresh);       /* also when the whole screen was already invalid: that asks for no refresh */
}
void plat_draw_lit(void)
{
	display_drawn(disp_main, &main_drawn, screen_on);
	/* Previews (fake framebuffers) keep drawing the outer display while it is off: each capture shows both. */
	display_drawn(disp_outer, &outer_drawn, outer_on || fb1.fake);
}

void plat_outer(bool on)
{
	if (!disp_outer) return;
	outer_on = on;
	if (on && lv_anim_count_running()) lv_timer_resume(lv_anim_get_timer());
	display_drawn(disp_outer, &outer_drawn, on || fb1.fake);      /* before its first frame below */
	if (!fb1.fake) {
		write_sysfs("/sys/class/leds/subbacklight/brightness", "0");
		/* Backlight power and LCD controller power are separate. */
		if (fb_blank(&fb1, on) < 0)
			perror("outer display power");
	}
	if (on) {
		lv_obj_invalidate(lv_display_get_screen_active(disp_outer));
		lv_refr_now(disp_outer);
		if (!fb1.fake) write_sysfs("/sys/class/leds/subbacklight/brightness", "120");
	}
}

static long long fake_started;
static int fake_battery(const char **status)
{
	static char text[32];
	int level = getenv("FLIPUI_BATTERY_UNKNOWN") ? -1 : 87;
	*status = "Charging";
	const char *script = getenv("FLIPUI_MOCK") ? getenv("FLIPUI_BATTERY") : NULL;
	long long elapsed = plat_now_ms() - fake_started;
	for (; script && *script; script = strchr(script, ',') ? strchr(script, ',') + 1 : "") {
		long long at; int value; char word[32];
		if (sscanf(script, "%lld:%d:%31[^,]", &at, &value, word) != 3 || at > elapsed) break;
		level = value; *status = strcpy(text, word);
	}
	return level;
}
static long long fake_battery_next(void)          /* a scripted change stands in for a uevent */
{
	const char *script = getenv("FLIPUI_MOCK") ? getenv("FLIPUI_BATTERY") : NULL;
	long long elapsed = plat_now_ms() - fake_started, at;
	for (; script && *script; script = strchr(script, ',') ? strchr(script, ',') + 1 : "") {
		if (sscanf(script, "%lld:", &at) != 1) break;
		if (at > elapsed) return fake_started + at;
	}
	return -1;
}
int plat_battery(void)
{
	const char *status;
	if (fb0.fake) return fake_battery(&status);
	int v = -1;
	FILE *f = fopen("/sys/class/power_supply/battery/capacity", "r");
	if (f) { if (fscanf(f, "%d", &v) != 1) v = -1; fclose(f); }
	return v >= 0 && v <= 100 ? v : -1;
}

const char *plat_battery_status(void)
{
	const char *fake;
	if (fb0.fake) { fake_battery(&fake); return fake; }
	static char s[32];
	s[0] = 0;
	FILE *f = fopen("/sys/class/power_supply/battery/status", "r");
	if (f) { if (!fgets(s, sizeof s, f)) s[0] = 0; fclose(f); }
	s[strcspn(s, "\n")] = 0;
	return s;
}

int plat_charger_online(void)
{
	if (fb0.fake) return 1;
	int value = -1;
	FILE *f = fopen("/sys/class/power_supply/charger/online", "r");
	if (!f)
		f = fopen("/sys/class/power_supply/usb/online", "r");
	if (f) {
		if (fscanf(f, "%d", &value) != 1) value = -1;
		fclose(f);
	}
	return value == 0 || value == 1 ? value : -1;
}

long long plat_now_ms(void)
{
	struct timespec ts;
	clock_gettime(CLOCK_MONOTONIC, &ts);
	return ts.tv_sec * 1000LL + ts.tv_nsec / 1000000;
}
static uint32_t tick_cb(void) { return (uint32_t)plat_now_ms(); }
/* The clocks format time(NULL), which can trail CLOCK_REALTIME by a scheduler tick. */
long long plat_wall_minute(void) { return (long long)time(NULL) / 60; }
long long plat_ms_to_next_minute(void)
{
	struct timespec now;
	clock_gettime(CLOCK_REALTIME, &now);
	if ((long long)time(NULL) / 60 != (long long)now.tv_sec / 60) return 20;
	return (60 - now.tv_sec % 60) * 1000LL - now.tv_nsec / 1000000 + 20;
}

/* A set of the wall clock (network time, the user) cancels this far-off timer and
 * wakes the loop, which re-derives the minute deadline. */
static void clock_arm(void)
{
	struct itimerspec far = {0};
	if (!clock_gettime(CLOCK_REALTIME, &far.it_value)) {
		far.it_value.tv_sec += 366 * 24 * 3600;
		if (!timerfd_settime(clock_fd, TFD_TIMER_ABSTIME | TFD_TIMER_CANCEL_ON_SET, &far, NULL))
			return;
	}
	perror("flip-ui: clock change watch");
	watch_close(&clock_fd);
}
static void clock_changed(int fd, short events, void *user)
{
	(void)user;
	uint64_t expirations;
	if (events & (POLLHUP | POLLNVAL)) { watch_close(&clock_fd); return; }
	ssize_t size = read(fd, &expirations, sizeof expirations);
	if (size == sizeof expirations || (size < 0 && errno == ECANCELED)) clock_arm();
	else if (size >= 0 || (errno != EAGAIN && errno != EINTR)) watch_close(&clock_fd);
}
static void clock_init(void)
{
	clock_fd = timerfd_create(CLOCK_REALTIME, TFD_CLOEXEC | TFD_NONBLOCK);
	if (clock_fd >= 0 && !plat_watch_fd(clock_fd, clock_changed, NULL)) watch_close(&clock_fd);
	if (clock_fd >= 0) clock_arm();
	else fputs("flip-ui: clock change watch unavailable\n", stderr);
}

/* Match kernel power_supply events. Other uevents may wake the socket but
 * do not require a display update or a read of the battery state. */
static void uevent_ready(int fd, short events, void *user)
{
	(void)user;
	battery_event = false;
	if (events & (POLLHUP | POLLNVAL)) {
		watch_close(&uevent_fd);
		battery_event = true;
		return;
	}
	static const char power_supply[] = "\0SUBSYSTEM=power_supply";
	char message[2048];
	for (unsigned i = 0; i < 64; i++) {
		struct sockaddr_nl sender = {0};
		socklen_t address_size = sizeof sender;
		ssize_t size = recvfrom(fd, message, sizeof message, MSG_DONTWAIT | MSG_TRUNC,
			(struct sockaddr *)&sender, &address_size);
		if (size >= 0) {
			if (address_size == sizeof sender && sender.nl_pid == 0 &&
			    (size > (ssize_t)sizeof message || memmem(message, (size_t)size, power_supply, sizeof power_supply)))
				battery_event = true;
			continue;
		}
		if (errno == EINTR) continue;
		if (errno == ENOBUFS) { battery_event = true; continue; }
		if (errno != EAGAIN) { watch_close(&uevent_fd); battery_event = true; }
		break;
	}
}
static void uevent_init(void)
{
	if (fb0.fake) return;
	uevent_fd = socket(AF_NETLINK, SOCK_DGRAM | SOCK_CLOEXEC | SOCK_NONBLOCK, NETLINK_KOBJECT_UEVENT);
	struct sockaddr_nl address = {.nl_family = AF_NETLINK, .nl_groups = 1};
	if (uevent_fd >= 0 && (bind(uevent_fd, (struct sockaddr *)&address, sizeof address) < 0 ||
	    !plat_watch_fd(uevent_fd, uevent_ready, NULL))) watch_close(&uevent_fd);
	if (uevent_fd < 0) fputs("flip-ui: battery change watch unavailable\n", stderr);
}

bool plat_file_exists(const char *variable, const char *directory, const char *name)
{
	const char *chosen = getenv(variable);
	char path[512];
	return snprintf(path, sizeof path, "%s/%s", chosen ? chosen : directory, name) < (int)sizeof path && !access(path, F_OK);
}

/* ------------------------------------------------------------------- jobs */
#define MAXJOBS 8
#define JOB_SLOTS (MAXJOBS + 1) /* one bounded global read, never a Call/audio admission slot */
#define JOB_TIMEOUT_MS 120000         /* a command that has not answered by then is killed and fails */
#define JOB_HOME_TIMEOUT_MS 600000    /* the same for one that must finish even after Home */
#define JOB_TIMEOUT_STATUS 124
static struct job {
	pid_t pid;
	int fd;
	char *out;
	size_t len, cap;
	job_cb cb;
	job_cb progress;
	void *user;
	char *mock;              /* mock output (test mode) */
	int mock_status;
	long long deadline;
	bool finish_on_home, global_read;
	unsigned long serial;
	unsigned origin;         /* the page in front when it started */
} jobs[JOB_SLOTS];
static const unsigned *completion_origin;
/* Scoped callback evidence, not an assertion that a submitted operation changed storage. */
static bool completion_not_dispatched;
bool job_completion_not_dispatched(void) {return completion_not_dispatched;}
static void job_callback(bool not_dispatched,job_cb cb,int status,const char *output,void *user)
{
 bool previous=completion_not_dispatched;completion_not_dispatched=not_dispatched;
 if(cb)cb(status,output,user);
 completion_not_dispatched=previous;
}
int job_completion_in_front(void)
{
	if (!completion_origin) return -1;
	page_t *page = page_top();
	return page && page->serial == *completion_origin;
}
static const char *mock_dir;
static unsigned long job_serial;
static int job_pipe(int p[2])
{
	if(pipe2(p,O_CLOEXEC))return -1;
	/* A missing standard fd must not let one dup2 destroy another pipe end. */
	for(unsigned i=0;i<2;i++)if(p[i]<3) {
		int moved=fcntl(p[i],F_DUPFD_CLOEXEC,3);
		if(moved<0){int error=errno;close(p[0]);close(p[1]);errno=error;return -1;}
		close(p[i]);p[i]=moved;
	}
	return 0;
}

static struct job *job_claim(job_cb cb, job_cb progress, void *user, bool finish_on_home, bool global_read)
{
	struct job *j = NULL;
	if (global_read) { if (!jobs[MAXJOBS].cb) j = &jobs[MAXJOBS]; }
	else for (int i = 0; i < MAXJOBS; i++) if (!jobs[i].cb) { j = &jobs[i]; break; }
	if (!j) { job_callback(true,cb,-1,"too many jobs",user); return NULL; }
	memset(j, 0, sizeof *j);
	j->serial = ++job_serial;
	j->origin = global_read ? 0 : page_top() ? page_top()->serial : 0;
	j->cb = cb ? cb : (job_cb)(void *)1;   /* fire and forget: still reap */
	j->progress = progress;
	j->user = user;
	j->finish_on_home = finish_on_home; j->global_read = global_read;
	return j;
}
static void job_spawn(const char *const argv[], job_cb cb, job_cb progress, void *user, bool finish_on_home,const void *input,size_t input_size,bool global_read)
{
	/* A fresh pipe holds at least PIPE_BUF bytes. Pre-fill it before forking:
	 * bounded, no event-loop write wait, and no secret in argv/environment/logs. */
	if(input_size>4096 || (input_size && !input) || !argv || !argv[0] || !argv[0][0]) {
		job_callback(true,cb,-1,"Invalid action input",user);
		return;
	}
	struct job *j = job_claim(cb, progress, user, finish_on_home, global_read);
	if (!j) return;
	if (mock_dir) {
		const char *log_path = getenv("FLIPUI_JOB_LOG");
		FILE *trace = log_path ? fopen(log_path, "a") : NULL;
		if (trace) {
			for (unsigned i = 0; argv[i]; i++) fprintf(trace, "%s%s", i ? " " : "", argv[i]);
			fputc('\n', trace); fclose(trace);
		}
		const char *input_log = input_size ? getenv("FLIPUI_JOB_INPUT_LOG") : NULL;   /* tests only: what a mocked job was given */
		FILE *given = input_log ? fopen(input_log, "a") : NULL;
		if (given) { fwrite(input, 1, input_size, given); fclose(given); }
		char word[64], path[512];
		/* flip-message-read answers exactly as flip-message does (tests/test_message_read.py): one fixture for both */
		snprintf(word, sizeof word, "%s", strcmp(argv[0], "flip-message-read") ? argv[0] : "flip-message");
		snprintf(path, sizeof path, "%s/%s", mock_dir, word);
		if (argv && argv[1] && strspn(argv[1], "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-") == strlen(argv[1])) {
			char candidate[512]; snprintf(candidate, sizeof candidate, "%s/%s.%s", mock_dir, word, argv[1]);
			if (!access(candidate, R_OK)) snprintf(path, sizeof path, "%s", candidate);
            if (argv[2] && (!strcmp(word,"flip-message") || !strcmp(word,"flip-call-log")) &&
                strspn(argv[2],"0123456789")==strlen(argv[2])) {
                snprintf(candidate,sizeof candidate,"%s/%s.%s.%s",mock_dir,word,argv[1],argv[2]);
                if(!access(candidate,R_OK))snprintf(path,sizeof path,"%s",candidate);
            }
            if(!strcmp(word,"flip-media") && (!strcmp(argv[1],"prepare") || !strcmp(argv[1],"neighbors")) && argv[2]){
                const char *base=strrchr(argv[2],'/');base=base?base+1:argv[2];
                if(base[0] && strspn(base,"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-")==strlen(base)){
                    snprintf(candidate,sizeof candidate,"%s/%s.%s.%s",mock_dir,word,argv[1],base);
                    if(!access(candidate,R_OK))snprintf(path,sizeof path,"%s",candidate);
                }
            }
			if (!strcmp(word, "flip-media") && !strcmp(argv[1], "list") && argv[2] && argv[3]) {
				const char *base = strrchr(argv[3], '/'); base = base ? base + 1 : argv[3];
				if (!base[0]) base = "roots";
				if (strspn(base, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-") == strlen(base)) {
					snprintf(candidate, sizeof candidate, "%s/%s.list.%s", mock_dir, word, base);
					if (!access(candidate, R_OK)) snprintf(path, sizeof path, "%s", candidate);
				}
			}
		}
		FILE *f = fopen(path, "r");
		char *buf = calloc(1, 65536);
		if (!buf) { if (f) fclose(f); memset(j, 0, sizeof *j); job_callback(true,cb,-1,"Memory unavailable",user); return; }
		if (f) { size_t n = fread(buf, 1, 65535, f); buf[n] = 0; fclose(f); }
		bool hang = !strncmp(buf, "#hang\n", 6);
		if (!strncmp(buf, "#exit ", 6) || hang) {
			j->mock_status = hang ? JOB_TIMEOUT_STATUS : atoi(buf + 6);
			char *line = strchr(buf, '\n'); line = line ? line + 1 : buf + strlen(buf);
			memmove(buf, line, strlen(line) + 1);
		}
		j->mock = buf; j->pid = -1; j->fd = -1;
		const char *delay = getenv("FLIPUI_MOCK_DELAY_MS");
		long ms = delay ? strtol(delay, NULL, 10) : 0;
		j->deadline = plat_now_ms() + (hang ? (finish_on_home && !global_read ? JOB_HOME_TIMEOUT_MS : JOB_TIMEOUT_MS) : ms > 0 && ms <= 5000 ? ms : 0);
		return;
	}
	int p[2];
	if (job_pipe(p)) {j->cb=NULL;job_callback(true,cb,-1,"pipe failed",user);return;}
	int in[2]={-1,-1};
	if(input) {
		if(job_pipe(in)) {
			close(p[0]);close(p[1]);j->cb=NULL;job_callback(true,cb,-1,"pipe failed",user);return;
		}
		ssize_t written=0;
		if(input_size)do {written=write(in[1],input,input_size);}while(written<0 && errno==EINTR);
		close(in[1]);in[1]=-1;
		if(written!=(ssize_t)input_size) {
			close(in[0]);close(p[0]);close(p[1]);j->cb=NULL;job_callback(true,cb,-1,"Action input failed",user);return;
		}
	}
	pid_t pid = fork();
	if (pid < 0) {
		if(in[0]>=0)close(in[0]);
		close(p[0]); close(p[1]); j->cb = NULL;
		job_callback(true,cb,-1,"Could not start action",user);
		return;
	}
	if (pid == 0) {
		if(dup2(p[1],1)<0 || dup2(p[1],2)<0)_exit(127);
		int source=input?in[0]:open("/dev/null",O_RDONLY|O_CLOEXEC);
		if(source<0 || dup2(source,0)<0)_exit(127);
		/* dup2 onto an already equal descriptor keeps CLOEXEC. */
		for(int fd=0;fd<=2;fd++)if(fcntl(fd,F_SETFD,0)<0)_exit(127);
		setsid();
		setenv("PATH", "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", 1);
		/* a program with root's rights goes to flip-hookd with this child's descriptors; the child waits for it
		 * and exits with its status, so timeouts and cancels work as for any job (privileges.md, step 3) */
		if (ui_hook_find((char *const *)argv)) _exit(ui_hook_exit_code(ui_hook_run((char *const *)argv, NULL, 0)));
		execvp(argv[0], (char *const *)argv);
		perror(argv[0]);
		_exit(127);
	}
	close(p[1]);
	if(in[0]>=0)close(in[0]);
	fcntl(p[0], F_SETFL, O_NONBLOCK);
	j->pid = pid; j->fd = p[0];
	j->deadline = plat_now_ms() + (finish_on_home && !global_read ? JOB_HOME_TIMEOUT_MS : JOB_TIMEOUT_MS);
}

void job_run_argv(const char *const argv[], job_cb cb, void *user, bool finish_on_home) { job_spawn(argv, cb, NULL, user, finish_on_home,NULL,0,false); }
void job_run_argv_progress(const char *const argv[], job_cb cb, job_cb progress, void *user, bool finish_on_home) { job_spawn(argv, cb, progress, user, finish_on_home,NULL,0,false); }
void job_run_argv_global_read(const char *const argv[],job_cb cb,void *user) {job_spawn(argv,cb,NULL,user,true,NULL,0,true); }
void job_run_argv_input(const char *const argv[],const void *input,size_t size,job_cb cb,void *user,bool finish_on_home)
{job_spawn(argv,cb,NULL,user,finish_on_home,input,size,false);}

static void job_finish(struct job *j,int status);
/* Stop only an owned child; socket jobs have pid0. Retry interrupted reaping before releasing its slot. */
static void job_cleanup(struct job *j)
{
 if (j->pid > 1) {
  kill(-j->pid, SIGKILL);kill(j->pid, SIGKILL);
  while(waitpid(j->pid,NULL,0)<0 && errno==EINTR){}
 }
 if (j->fd >= 0) close(j->fd);
}
static void job_stop(struct job *j,bool complete)
{
 job_cleanup(j);
 if (complete) job_finish(j,130);
 else { free(j->out); free(j->mock); memset(j,0,sizeof *j); }
}

int job_cancel_all(void)
{
	int remaining = 0;
	for (int i = 0; i < JOB_SLOTS; i++) {
		struct job *j = &jobs[i];
		if (!j->cb || j->global_read) continue;
		if (j->finish_on_home) { remaining++; continue; }
		job_stop(j,false);
	}
	return remaining;
}

int job_running(void)
{
	int n = 0;
	for (int i = 0; i < JOB_SLOTS; i++) if (jobs[i].cb) n++;
	return n;
}

static bool job_finished;
static void job_finish(struct job *j, int status)
{
	job_finished = true;
	job_cb cb = j->cb;
	void *user = j->user;
	char *out = j->mock ? j->mock : j->out;
	unsigned origin = j->origin;
	/* A completion can immediately spawn another job into this slot. Clear
	 * the old job before the callback and never touch the reused slot after. */
	memset(j, 0, sizeof *j);
	if (cb && cb != (job_cb)(void *)1) {
		const unsigned *outer = completion_origin;   /* a callback can complete another job */
		completion_origin = &origin;
		job_callback(false,cb,status,out?out:"",user);
		completion_origin = outer;
	}
	free(out);
}

void job_cancel_user(void *user)
{
    for (int i = 0; i < JOB_SLOTS; i++) {
        struct job *j = &jobs[i];
        if (!j->cb || j->global_read || j->user != user) continue;
        job_stop(j,true);
    }
}

/* EOF closes the pipe, not necessarily the child. SIGCHLD/deadline wakes the poll without a dead fd. */
static void job_collect_exit(struct job *j,int socket_status)
{
 if (j->pid < 2) {job_finish(j,j->pid?-1:socket_status);return;}
 int status;pid_t done;
 do {done=waitpid(j->pid,&status,WNOHANG);} while(done<0 && errno==EINTR);
 if (!done) return;
 job_finish(j,done==j->pid && WIFEXITED(status)?WEXITSTATUS(status):-1);
}

static void jobs_poll(void)
{
	for (int i = 0; i < JOB_SLOTS; i++) {
		struct job *j = &jobs[i];
		if (!j->cb) continue;
		if (j->mock) {
			if (plat_now_ms() < j->deadline) continue;
			unsigned long serial = j->serial;
			if (j->progress) job_callback(false,j->progress,0,j->mock,j->user);
			if (j->cb && j->serial == serial) job_finish(j, j->mock_status);
			continue;
		}
		if (plat_now_ms() >= j->deadline) {
			job_cleanup(j);
			job_finish(j, JOB_TIMEOUT_STATUS);
			continue;
		}
		if (j->fd < 0) {job_collect_exit(j,0);continue;}
		char buf[4096];
		ssize_t n;
		size_t before = j->len;
		bool failed = false;
		while ((n = read(j->fd, buf, sizeof buf)) > 0) {
			if ((size_t)n > 4*1024*1024 - j->len) { failed = true; break; }
			if (j->len + n + 1 > j->cap) {
				size_t capacity = (j->len + n + 1) * 2;
				if (capacity > 4*1024*1024+1) capacity = 4*1024*1024+1;
				char *out = realloc(j->out, capacity);
				if (!out) { failed = true; break; }
				j->out = out; j->cap = capacity;
			}
			memcpy(j->out + j->len, buf, n);
			j->len += n;
			j->out[j->len] = 0;
		}
		if (failed) {
			job_cleanup(j);
			job_finish(j, 75); continue;
		}
		unsigned long serial = j->serial;
		if (j->progress && j->len != before) job_callback(false,j->progress,0,j->out,j->user);
		if (!j->cb || j->serial != serial) continue;
		if (n == 0 || (!j->pid && n < 0 && errno != EAGAIN && errno != EINTR)) {
			close(j->fd);j->fd=-1;
			job_collect_exit(j,n?-1:0);
		}
	}
}

/* --------------------------------------------------------- audio controls */
/* One request per socket to flip-audiod, riding the job table. A local stream socket connects (or fails) at once
 * and a line fits its empty buffer, so nothing here waits; jobs_poll reads the reply when it arrives. The bound is
 * above the daemon's 2 s per-request read limit, so a reply queued behind a stalled peer still counts. */
#define AUDIO_CONTROL_MS 2500
static int audio_send(const char *command, size_t length, bool more)   /* the socket with the request sent (MORE: sound follows), or -1 */
{
	const char *test_socket = fb0.fake ? getenv("FLIP_AUDIO_SOCK") : NULL;
	const char *path = test_socket ? test_socket : "/run/flip-audio.sock";
	struct sockaddr_un address = {.sun_family = AF_UNIX};
	if (strlen(path) >= sizeof address.sun_path) return -1;
	snprintf(address.sun_path, sizeof address.sun_path, "%s", path);
	int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
	if (fd >= 0 && !connect(fd, (const struct sockaddr *)&address, sizeof address) &&
	    send(fd, command, length, MSG_NOSIGNAL) == (ssize_t)length && (more || !shutdown(fd, SHUT_WR))) return fd;
	if (fd >= 0) close(fd);
	return -1;
}
/* NULL command: there is no session to address, so it completes as stale, unsent. A caller that wants the answer
 * needs a job slot first (else cb gets the failure and nothing is sent); a stop without one is still sent. */
static bool audio_request(const char *command, job_cb cb, void *user)
{
	struct job *j = job_claim(cb, NULL, user, true, false);
	if (!j && cb) return false;
	size_t length = command ? strlen(command) : 0;
	char text[128] = "";
	int status = -1;
	long long due = 0;
	bool sent = false;
	if (!command) { snprintf(text, sizeof text, "SKIPPED stale\n"); status = 0; }
	else if (!length || length >= 576 || command[length - 1] != '\n' || memchr(command, '\n', length - 1)) {}
	else if (mock_dir && !(fb0.fake && getenv("FLIP_AUDIO_SOCK"))) {
		const char *log_path = getenv("FLIPUI_JOB_LOG"), *delay = getenv("FLIPUI_MOCK_DELAY_MS");
		FILE *trace = log_path ? fopen(log_path, "a") : NULL;
		if (trace) { fprintf(trace, "flip-audio-control %s", command); fclose(trace); }
		char path[512]; snprintf(path, sizeof path, "%s/flip-audio-control", mock_dir);
		FILE *f = fopen(path, "r");
		size_t n = f ? fread(text, 1, sizeof text - 1, f) : 0; text[n] = 0;
		if (f) fclose(f); else snprintf(text, sizeof text, "OK\n");
		long ms = delay ? strtol(delay, NULL, 10) : 0;
		status = 0; due = plat_now_ms() + (ms > 0 && ms <= 5000 ? ms : 0); sent = true;
	} else {
		int fd = audio_send(command, length, false);
		sent = fd >= 0;
		if (sent && j) { j->pid = 0; j->fd = fd; j->deadline = plat_now_ms() + AUDIO_CONTROL_MS; return true; }
		if (sent) { close(fd); return true; }      /* the daemon still reads and acts on it */
	}
	if (!j) return sent;
	/* Unsent, stale or mocked: completes from the loop, never inside the caller. */
	j->pid = -1; j->fd = -1; j->mock_status = status; j->deadline = due;
	if (!(j->mock = strdup(text))) job_finish(j, -1);
	return sent;
}
int plat_audio_stream(unsigned rate, unsigned channels)
{
	char line[32]; int length = snprintf(line, sizeof line, "stream %u %u\n", rate, channels);
	if (mock_dir && !(fb0.fake && getenv("FLIP_AUDIO_SOCK"))) return -1;
	return audio_send(line, (size_t)length, true);
}
bool plat_audio_query(const char *command, job_cb cb, void *user) { return audio_request(command, cb, user); }
bool plat_audio_control(const char *command)
{
    char logged[64];snprintf(logged,sizeof logged,"%.*s",(int)strcspn(command,"\n"),command);device_log("audio %s",logged);
    return audio_request(command, NULL, NULL);
}
/* An absent or malformed token is never widened into an unscoped command: it completes as stale, unsent. */
void plat_audio_control_session(const char *token, const char *command, job_cb cb, void *user)
{
	char line[576];
	bool valid = token && strlen(token) == 32 && strspn(token, "0123456789abcdef") == 32 && command &&
		snprintf(line, sizeof line, "S:%s %s", token, command) < (int)sizeof line;
	audio_request(valid ? line : NULL, cb, user);
}
bool plat_random_token(char out[33])
{
	unsigned char random[16]; int fd = open("/dev/urandom", O_RDONLY | O_CLOEXEC);
	bool ok = fd >= 0 && read(fd, random, sizeof random) == (ssize_t)sizeof random;
	if (fd >= 0) close(fd);
	out[0] = 0;
	for (unsigned i = 0; ok && i < sizeof random; i++) snprintf(out + i * 2, 3, "%02x", random[i]);
	return ok;
}
enum plat_audio_reply plat_audio_reply(int status, const char *output)
{
	if (status || !output) return PLAT_AUDIO_ERR;
	return !strcmp(output, "OK\n") ? PLAT_AUDIO_OK : !strcmp(output, "SKIPPED stale\n") ? PLAT_AUDIO_STALE : PLAT_AUDIO_ERR;
}

/* ----------------------------------------------------------------- input */
static struct pollfd pfd[32];
static int ninput;
static int ks_codes[512], ks_values[512], ks_wait[512], ks_n, ks_i;
static long long ks_next;

static void inputs_open(void)
{
	DIR *d = opendir("/dev/input");
	struct dirent *e;
	while (d && (e = readdir(d)) && ninput < 31) {
		if (strncmp(e->d_name, "event", 5)) continue;
		char path[300];
		snprintf(path, sizeof path, "/dev/input/%s", e->d_name);
		int fd = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC);
		if (fd < 0) continue;
		char name[64] = "";
		ioctl(fd, EVIOCGNAME(sizeof name), name);
		if (strstr(name, "FlipMouse")) { close(fd); continue; }   /* Android leftover */
		unsigned long keys[(KEY_MAX + 8 * sizeof(unsigned long)) / (8 * sizeof(unsigned long))] = {0};
		if (ioctl(fd, EVIOCGKEY(sizeof keys), keys) >= 0 &&
		    (keys[K_LID / (8 * sizeof(unsigned long))] & (1ul << (K_LID % (8 * sizeof(unsigned long))))))
			initial_lid_closed = true;
		unsigned long switches[(SW_MAX + 8 * sizeof(unsigned long)) / (8 * sizeof(unsigned long))] = {0};
		if (ioctl(fd, EVIOCGSW(sizeof switches), switches) >= 0) {   /* the headset jack already in at start */
			initial_switches |= (unsigned)switches[0] & ((1u << SW_HEADPHONE_INSERT) | (1u << SW_MICROPHONE_INSERT) | (1u << SW_LINEOUT_INSERT));
			if (switches[0] & (1ul << SW_LID))
				initial_lid_closed = true;
		}
		pfd[ninput].fd = fd; pfd[ninput].events = POLLIN; ninput++;
	}
	if (d) closedir(d);
}

/* Translate Vortex physical keys into the GUI's logical keys. */
static int platform_keycode(int code)
{
#ifdef FLIP_HAVE_NATIVE_DRM
	if (drm_inner) {
		switch (code) {
		/* the row above the D-pad, confirmed on the physical keypad: SOS, Voice Control and Back sit under the
		 * three softkey labels, so each does what the label above it says */
		case KEY_F14:              /* SOS */
			return K_SOFT_LEFT;
		case KEY_F15:              /* Voice Control */
			return K_OK;
		case KEY_BACK:
			return K_SOFT_RIGHT;
		case KEY_KBDILLUMDOWN:     /* the Browser key, below SOS */
			return K_BROWSER;
		case KEY_KBDILLUMUP:       /* the Messages key, below Back */
			return K_MAIL;
		case KEY_F13:              /* the side button by the volume keys */
			return K_RINGER;
		case KEY_F24:
			return K_POWER;
		case KEY_SWITCHVIDEOMODE:  /* Vortex star key, confirmed on the physical keypad */
			return K_STAR;
		default:
			break;
		}
	}
#endif
	return code;
}

static void deadline_min(int *timeout_ms, long long remaining)
{
	if (remaining < 0) remaining = 0;
	if (remaining > 3600000) remaining = 3600000;
	if (*timeout_ms < 0 || remaining < *timeout_ms) *timeout_ms = (int)remaining;
}
/* Waits for an event or timeout_ms (< 0: no timeout) and handles it. True when
 * something happened: a descriptor event, a scripted key or battery change, a job end. */
bool plat_poll(int timeout_ms)
{
	if (quit_requested) { plat_exit_code = 0; return false; }
	struct pollfd ready[32 + JOB_SLOTS + PLATFORM_WATCHES];
	memcpy(ready, pfd, (size_t)ninput * sizeof *pfd);
	int count = ninput;
	long long now = plat_now_ms();
	/* Test hooks are deadlines too, so a test sleeps exactly like the phone. */
	if (ks_i < ks_n) deadline_min(&timeout_ms, ks_next - now);
	/* Within a second, as the 1 s loop always was: previews keep capturing the same frame. */
	if (plat_quit_at && (timeout_ms < 0 || timeout_ms > 1000)) deadline_min(&timeout_ms, plat_quit_at - now);
	long long battery_change = fb0.fake ? fake_battery_next() : -1;
	if (battery_change >= 0) deadline_min(&timeout_ms, battery_change - now);
	if (keypad_off_at && now >= keypad_off_at) keypad_light(false);
	if (keypad_off_at) deadline_min(&timeout_ms, keypad_off_at - now);
	for (int i = 0; i < JOB_SLOTS; i++) if (jobs[i].cb) {
		if (!jobs[i].mock && jobs[i].fd >= 0) ready[count++] = (struct pollfd){jobs[i].fd, POLLIN, 0};
		deadline_min(&timeout_ms, jobs[i].deadline - now);
	}
	struct fd_watch snapshot[PLATFORM_WATCHES];memcpy(snapshot,fd_watches,sizeof snapshot);
	int watched_start=count;
	for (unsigned i=0;i<PLATFORM_WATCHES;i++) if (snapshot[i].callback)
		ready[count++]=(struct pollfd){snapshot[i].k.key,snapshot[i].events,0};
	int signaled = poll(ready, (nfds_t)count, timeout_ms);
	bool event = false;
	for (int i = 0; i < ninput; i++) pfd[i].revents = ready[i].revents;
	for (int i = 0; i < ninput; i++) {
		if (!(pfd[i].revents & POLLIN)) continue;
		struct input_event ev;
		while (read(pfd[i].fd, &ev, sizeof ev) == sizeof ev) {
			if (ev.type == EV_KEY && ev.value == 1 && screen_on && !fb0.fake) keypad_light(true);
			if (ev.type == EV_KEY) { if (ev.value == 1 && !key_unshown.tv_sec) key_unshown = (struct timeval){ev.input_event_sec, ev.input_event_usec}; shell_key(platform_keycode(ev.code), ev.value); }
			else if (ev.type == EV_SW) shell_switch(ev.code, ev.value);   /* headset jack (accdet): SW_HEADPHONE_INSERT */
		}
	}
	long long t = plat_now_ms();
	if (ks_i < ks_n && t >= ks_next) {
		state_dump("before-key");
		if (ks_codes[ks_i] >= 0x1000) shell_switch(ks_codes[ks_i] - 0x1000, ks_values[ks_i] > 0);   /* test hook: a switch */
		else if (ks_values[ks_i] >= 0) shell_key(ks_codes[ks_i], ks_values[ks_i]);
		else { shell_key(ks_codes[ks_i], 1); shell_key(ks_codes[ks_i], 0); }
		ks_next = t + ks_wait[ks_i];
		ks_i++;
		event = true;
	}
	if (battery_change >= 0 && t >= battery_change) event = true;
	job_finished = false;
	jobs_poll();
	event |= job_finished;
	int watched_index=watched_start;
	for (unsigned i=0;i<PLATFORM_WATCHES;i++) if (snapshot[i].callback) {
		short events=ready[watched_index++].revents;
		if (events && fd_watches[i].callback && fd_watches[i].generation==snapshot[i].generation) {
			int fd = snapshot[i].k.key;
			bool journal = fd == modem_watch_fd, power = fd == uevent_fd;
			snapshot[i].callback(fd, events, snapshot[i].user);
			if ((journal && !modem_event) || (power && !battery_event)) signaled--;
		}
	}
	if (plat_exit_code<0 && plat_quit_at && t>=plat_quit_at) {
		state_dump("exit");
		plat_exit_code=0;
	}
	return event || signaled > 0;
}

/* ------------------------------------------------------------------ init */
/* Also through the self-pipe: a signal between the quit check and poll() must not
 * leave a loop without a timeout asleep (shutdown saves drafts and calls). */
static void request_quit(int sig) { quit_requested = 1; child_signal(sig); }
void plat_shutdown(void)
{
#ifdef FLIP_HAVE_NATIVE_DRM
	if (drm_inner) {
		native_drm_close(drm_inner);
		drm_inner = NULL;
		free(fb0.mem);
	}
	if (drm_outer) {
		native_drm_close(drm_outer);
		drm_outer = NULL;
		free(fb1.mem);
	}
#endif

	job_cancel_all();
	/* Global refresh is query intent: backend catch-up may write. Final exit relies on spool/SQLite recovery, not a mutation confirmation. */
	if (jobs[MAXJOBS].cb) job_stop(&jobs[MAXJOBS],false);
	watch_close(&modem_watch_fd);
	if(wifi_link_fd>=0) {plat_unwatch_fd(wifi_link_fd);close(wifi_link_fd);wifi_link_fd=-1;}
	if(timezone_fd>=0) {plat_unwatch_fd(timezone_fd);close(timezone_fd);timezone_fd=-1;}
	watch_close(&clock_fd);
	watch_close(&uevent_fd);
	signal(SIGCHLD,SIG_DFL);
	if (child_pipe[0]>=0) {plat_unwatch_fd(child_pipe[0]);close(child_pipe[0]);close(child_pipe[1]);child_pipe[0]=child_pipe[1]=-1;}
	if (!fb0.fake) write_sysfs("/sys/power/wake_unlock", "flip-ui");
}

void plat_init(void)
{
	signal(SIGPIPE, SIG_IGN);
	timezone_init();
	if (!pipe2(child_pipe,O_CLOEXEC|O_NONBLOCK)) {
		struct sigaction action={.sa_handler=child_signal,.sa_flags=SA_NOCLDSTOP};sigemptyset(&action.sa_mask);
		if (plat_watch_fd(child_pipe[0],child_events,NULL)) sigaction(SIGCHLD,&action,NULL);
		else {
			close(child_pipe[0]); close(child_pipe[1]);
			child_pipe[0] = child_pipe[1] = -1;
		}
	}
	signal(SIGTERM, request_quit);
	signal(SIGINT, request_quit);
	lv_init();
	lv_timer_set_cb(lv_anim_get_timer(),animation_tick);
	const char *dict = getenv("FLIP_T9_DICT");
	t9_load(dict ? dict : "/usr/share/flip/t9-en.tsv");
	lv_tick_set_cb(tick_cb);
	mock_dir = getenv("FLIPUI_MOCK");

	const char *fake0 = getenv("FLIPUI_FAKEFB");
	if (fb_open(&fb0, "/dev/fb0", fake0, SCR_W, SCR_H, 32)) { perror("fb0"); exit(1); }
	if (!fb0.fake) {        /* mtkfb ignores the very first pan after boot: prime it */
		fb0.v.yoffset = 0;
		fb0.v.activate = FB_ACTIVATE_NOW | FB_ACTIVATE_FORCE;
		fb_present(&fb0);
	}
	disp_main = lv_display_create(SCR_W, SCR_H);
	lv_display_set_color_format(disp_main, LV_COLOR_FORMAT_XRGB8888);
	size_t sz = SCR_W * SCR_H * 4;
	lv_display_set_buffers(disp_main, malloc(sz), NULL, sz, LV_DISPLAY_RENDER_MODE_PARTIAL);
	lv_display_set_flush_cb(disp_main, flush_main);

	const char *fake1 = getenv("FLIPUI_FAKEFB1");
	if ((fake1 || !fake0) && fb_open(&fb1, "/dev/fb1", fake1, OUT_W, OUT_H, 16) == 0 &&
	    fb1.v.bits_per_pixel == 16) {
		disp_outer = lv_display_create(OUT_W, OUT_H);
		lv_display_set_color_format(disp_outer, LV_COLOR_FORMAT_RGB565);
		size_t s1 = OUT_W * OUT_H * 2;
		lv_display_set_buffers(disp_outer, malloc(s1), NULL, s1, LV_DISPLAY_RENDER_MODE_PARTIAL);
		lv_display_set_flush_cb(disp_outer, flush_outer);
		lv_display_add_event_cb(disp_outer, refresh_requested, LV_EVENT_REFR_REQUEST, &outer_drawn);
	}
	lv_display_add_event_cb(disp_main, refresh_requested, LV_EVENT_REFR_REQUEST, &main_drawn);
	lv_display_set_default(disp_main);

	if (!fake0) inputs_open();
	clock_init();
	uevent_init();
	const char *ks = getenv("FLIPUI_KEYSCRIPT");
	ks_next = plat_now_ms() + 1000;
	fake_started = plat_now_ms();
	while (ks && *ks && ks_n < 512) {
		ks_wait[ks_n] = 200; ks_values[ks_n] = -1;
		ks_codes[ks_n] = (int)strtol(ks, (char **)&ks, 10);
		if (*ks == '=') ks_values[ks_n] = (int)strtol(ks + 1, (char **)&ks, 10);
		if (*ks == ':') ks_wait[ks_n] = (int)strtol(ks + 1, (char **)&ks, 10);
		ks_n++;
		if (*ks == ',') ks++;
	}
	if (getenv("FLIPUI_EXIT_AFTER")) plat_quit_at = plat_now_ms() + atoi(getenv("FLIPUI_EXIT_AFTER")) * 1000LL;
}
