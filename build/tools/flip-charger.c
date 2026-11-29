/* flip-charger: the power-off charging screen, as stock's kpoc_charger draws it with libshowlogo (mapped from the
 * stock binaries in docs/platform/power-off-charging.md). init runs it as the only screen program of runlevel 4,
 * which the ramdisk enters when the bootloader started the kernel to charge (boot tag mode 8 or 9).
 *
 * - Pictures: stock's own, from the logo partition (tools/extract-charger-images.py, /opt/android/media/charger).
 *   Lid open: the main display, 200 ms frames; lid closed: the outer display, 300 ms frames. Lit for 6 s after the
 *   start, a key, the lid or a charger change; dark in between (backlight off, panel powered down, wake lock released).
 * - Hot, cold or charger over-voltage (BatteryNotify, kernel mtk_charger_intf.h bits) show stock's warning picture.
 * - The power key held more than 0.5 s restarts into the normal system when the battery is above 3.45 V; at or below
 *   it, stock's low-battery picture (logo 2) stays until the next press, which checks again (kpoc_charger: the long
 *   press check, 500 ms, then get_voltage, the health HAL's mV times 1000, against 3450000 µV: "VBAT <= %d"). An
 *   unreadable voltage is 0 there: no restart. No charging source for 3 s powers the phone off.
 * Event-driven: input devices and power-supply uevents; no timer runs while the screens are dark.
 *
 * Test knobs (tests/test_flip_charger.py): FLIP_CHARGER_SYS (sysfs root), FLIP_CHARGER_IMAGES, FLIP_CHARGER_FB0/FB1
 * (plain files instead of framebuffers), FLIP_CHARGER_INPUT (directory of event devices), FLIP_CHARGER_UEVENTS (a
 * FIFO of uevent lines instead of netlink), FLIP_CHARGER_ACTION (append "reboot"/"poweroff" there and exit instead),
 * FLIP_CHARGER_BRIGHTNESS (the brightness setting), FLIP_CHARGER_MS_DIV (divides every duration). */
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/fb.h>
#include <linux/input.h>
#include <linux/netlink.h>
#include <poll.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#define W 240
#define H 320
#define OUTER 128
#define KEY_LID_CODE 252        /* the hall switch, reported as a key (build/gui/flipui.h K_LID) */

/* libshowlogo's 240x320 table (charg_anim_ui_dimen): battery inside, first digit, percent sign, top wave */
struct rect { int left, top, right, bottom; };
static const struct rect CAPACITY = {82, 122, 158, 239}, NUMBER = {92, 67, 108, 90}, PERCENT = {124, 67, 144, 90},
	WAVE = {82, 160, 158, 173};
enum { PIC_LOW_BATTERY = 2, PIC_OVER_VOLTAGE = 3, PIC_DIGIT = 4, PIC_PERCENT = 14, PIC_WAVE = 16, PIC_LOW = 26, PIC_BACKGROUND = 35,
       PIC_LINE = 36, PIC_FULL = 37, PIC_COLD = 42, PIC_HOT = 43, PIC_OUTER = 44, PIC_OUTER_COLD = 54,
       PIC_OUTER_HOT = 55, PICTURES = 56 };
#define FRAMES 9                /* stock cycles 9 frames: waves 16..24, low battery 26..34 */
/* kernel mtk_charger_intf.h notify_code bits */
#define VBUS_OV (1u << 0)
#define BAT_OT  (1u << 1)
#define BAT_LT  (1u << 5)

static int ms_div = 1;
#define FRAME_MS (200 / ms_div)
#define OUTER_MS (300 / ms_div)
#define LIT_MS (6000 / ms_div)
#define HOLD_MS (500 / ms_div)
#define BOOT_MICROVOLTS 3450000L   /* kpoc_charger's threshold (.data 0xb170): a restart needs more than this */
#define ABSENT_MS (3000 / ms_div)

static const char *sys = "/sys";
static const uint32_t *picture[PICTURES];
static uint32_t frame[W * H];

static long long now_ms(void)
{
	struct timespec t;
	clock_gettime(CLOCK_BOOTTIME, &t);
	return t.tv_sec * 1000LL + t.tv_nsec / 1000000;
}

static const char *env(const char *name, const char *fallback)
{
	const char *value = getenv(name);
	return value && *value ? value : fallback;
}

static int read_int(const char *path, int fallback)
{
	char text[24] = "";
	int fd = open(path, O_RDONLY | O_CLOEXEC);
	if (fd < 0) return fallback;
	ssize_t n = read(fd, text, sizeof text - 1);
	close(fd);
	char *end;
	long value = n > 0 ? strtol(text, &end, 0) : 0;
	return n > 0 && end != text ? (int)value : fallback;
}

static int read_sys(const char *path, int fallback)
{
	char full[256];
	snprintf(full, sizeof full, "%s/%s", sys, path);
	return read_int(full, fallback);
}

static void write_sys(const char *path, const char *value)
{
	char full[256];
	snprintf(full, sizeof full, "%s/%s", sys, path);
	int fd = open(full, O_WRONLY | O_TRUNC | O_CLOEXEC);      /* sysfs ignores O_TRUNC; the test's files need it */
	if (fd < 0) return;
	if (write(fd, value, strlen(value)) < 0) { /* a missing light is not fatal */ }
	close(fd);
}

static void load_pictures(const char *directory)
{
	for (int i = 0; i < PICTURES; i++) {
		char path[512];
		snprintf(path, sizeof path, "%s/%02d.bgra", directory, i);
		int fd = open(path, O_RDONLY | O_CLOEXEC);
		struct stat info;
		if (fd < 0) continue;
		if (!fstat(fd, &info) && info.st_size > 0) {
			void *map = mmap(NULL, info.st_size, PROT_READ, MAP_PRIVATE, fd, 0);
			if (map != MAP_FAILED) picture[i] = map;
		}
		close(fd);
	}
}

/* stock's charging layout is complete (the extractor checked each size) */
static bool stock_pictures(void)
{
	for (int i = PIC_DIGIT; i <= PIC_PERCENT; i++) if (!picture[i]) return false;
	for (int i = 0; i < FRAMES; i++) if (!picture[PIC_WAVE + i] || !picture[PIC_LOW + i]) return false;
	return picture[PIC_BACKGROUND] && picture[PIC_LINE] && picture[PIC_FULL] && picture[PIC_OVER_VOLTAGE] &&
	       picture[PIC_COLD] && picture[PIC_HOT];
}

static void blit(const uint32_t *source, int x, int y, int width, int height)
{
	for (int row = 0; row < height; row++)
		memcpy(frame + (y + row) * W + x, source + row * width, width * sizeof *frame);
}

static void fill(int left, int top, int right, int bottom, uint32_t color)
{
	for (int y = top; y < bottom; y++)
		for (int x = left; x < right; x++) frame[y * W + x] = color;
}

/* Without stock's pictures (a build without the logo input): a plain battery outline filled to the level. */
static void draw_plain(int capacity)
{
	fill(0, 0, W, H, 0xff000000);
	fill(CAPACITY.left - 4, CAPACITY.top - 4, CAPACITY.right + 4, CAPACITY.bottom + 4, 0xffc0c0c0);
	fill(CAPACITY.left, CAPACITY.top, CAPACITY.right, CAPACITY.bottom, 0xff000000);
	fill(CAPACITY.left + 30, CAPACITY.top - 12, CAPACITY.right - 30, CAPACITY.top - 4, 0xffc0c0c0);
	int level = capacity < 0 ? 0 : capacity > 100 ? 100 : capacity;
	int top = CAPACITY.bottom - (CAPACITY.bottom - CAPACITY.top) * level / 100;
	fill(CAPACITY.left, top, CAPACITY.right, CAPACITY.bottom, level <= 15 ? 0xffff6a00 : 0xff1e88e5);
}

static void digit(int value, int slot)
{
	int width = NUMBER.right - NUMBER.left;
	blit(picture[PIC_DIGIT + value], NUMBER.left + slot * width, NUMBER.top, width, NUMBER.bottom - NUMBER.top);
}

/* libshowlogo fill_animation_battery_new for 240x320, step COUNTER of its 9-frame cycle */
static void draw_main(int capacity, unsigned notify, int counter, bool low_battery)
{
	if (!stock_pictures()) { draw_plain(capacity); return; }
	if (low_battery && picture[PIC_LOW_BATTERY]) { blit(picture[PIC_LOW_BATTERY], 0, 0, W, H); return; }
	if (notify & (VBUS_OV | BAT_OT | BAT_LT)) {
		blit(picture[notify & VBUS_OV ? PIC_OVER_VOLTAGE : notify & BAT_OT ? PIC_HOT : PIC_COLD], 0, 0, W, H);
		return;
	}
	if (capacity >= 100) { blit(picture[PIC_FULL], 0, 0, W, H); return; }
	if (capacity < 0) capacity = 0;
	int width = CAPACITY.right - CAPACITY.left;
	if (capacity <= 9) {
		blit(picture[PIC_LOW + counter], 0, 0, W, H);
		digit(capacity, 1);
	} else {
		int top = CAPACITY.bottom - (CAPACITY.bottom - CAPACITY.top) * (capacity - 10) / 90;
		blit(picture[PIC_BACKGROUND], 0, 0, W, H);
		for (int y = top; y < CAPACITY.bottom; y++) blit(picture[PIC_LINE], CAPACITY.left, y, width, 1);
		digit(capacity / 10, 0);
		digit(capacity % 10, 1);
		if (capacity <= 90) {
			int height = WAVE.bottom - WAVE.top;
			blit(picture[PIC_WAVE + counter], WAVE.left, top - height, width, height);
		}
	}
	blit(picture[PIC_PERCENT], PERCENT.left, PERCENT.top, PERCENT.right - PERCENT.left, PERCENT.bottom - PERCENT.top);
}

/* ShowExtScreen::showExtScreen: hot or cold picture, full at 100, else frames from the level's tenth up to full */
static int outer_picture(int capacity, unsigned notify, int *step)
{
	if (notify & BAT_OT) return PIC_OUTER_HOT;
	if (notify & BAT_LT) return PIC_OUTER_COLD;
	if (capacity >= 100) return PIC_OUTER + 9;
	int first = capacity < 10 ? 0 : capacity / 10 - 1;
	if (*step < first || *step > 9) *step = first;
	return PIC_OUTER + (*step)++;
}

struct display { int fd; bool fake; uint8_t *memory; size_t size; struct fb_var_screeninfo v; struct fb_fix_screeninfo f; };
static struct display main_fb = {.fd = -1}, outer_fb = {.fd = -1};

static void open_display(struct display *d, const char *fake, const char *device, int width, int height, int bytes)
{
	d->fake = fake != NULL;
	d->fd = open(fake ? fake : device, O_RDWR | O_CLOEXEC | (fake ? O_CREAT : 0), 0600);
	if (d->fd < 0) { perror(fake ? fake : device); return; }
	if (d->fake || ioctl(d->fd, FBIOGET_VSCREENINFO, &d->v) || ioctl(d->fd, FBIOGET_FSCREENINFO, &d->f)) {
		memset(&d->v, 0, sizeof d->v);
		d->v.xres = width; d->v.yres = height; d->v.bits_per_pixel = bytes * 8;
		d->v.red.offset = bytes == 4 ? 16 : 11; d->v.green.offset = bytes == 4 ? 8 : 5;
		d->f.line_length = width * bytes;
		d->fake = true;
	}
	d->size = (size_t)d->f.line_length * d->v.yres;
	/* the main panel shows what is in its memory once panned (as flip-ui and flip-bootanim draw it); the outer
	 * panel only takes a frame written to it (flip-ui flush_outer) */
	if (!d->fake && bytes == 4) {
		d->memory = mmap(NULL, d->size, PROT_READ | PROT_WRITE, MAP_SHARED, d->fd, 0);
		if (d->memory == MAP_FAILED) { perror(device); d->memory = NULL; }
	} else d->memory = calloc(1, d->size);
}

static void show_main(void)
{
	struct display *d = &main_fb;
	if (!d->memory || d->v.xres < W || d->v.yres < H) return;
	for (int y = 0; y < H; y++) {
		uint32_t *row = (uint32_t *)(d->memory + y * d->f.line_length);
		for (int x = 0; x < W; x++) {
			uint32_t c = frame[y * W + x];
			row[x] = ((c >> 16 & 255) << d->v.red.offset) | ((c >> 8 & 255) << d->v.green.offset) |
				 ((c & 255) << d->v.blue.offset) | (d->v.transp.length ? 255u << d->v.transp.offset : 0);
		}
	}
	if (d->fake && pwrite(d->fd, d->memory, d->size, 0) != (ssize_t)d->size) perror("main display write");
	if (!d->fake) {
		d->v.yoffset = 0;
		d->v.activate = FB_ACTIVATE_NOW | FB_ACTIVATE_FORCE;
		if (ioctl(d->fd, FBIOPAN_DISPLAY, &d->v)) perror("main display pan");     /* the panel refreshes on pan */
	}
}

static void show_outer(int index)
{
	struct display *d = &outer_fb;
	if (!d->memory || d->v.xres < OUTER || d->v.yres < OUTER) return;
	const uint32_t *source = picture[index];
	for (int y = 0; y < OUTER; y++) {
		uint16_t *row = (uint16_t *)(d->memory + y * d->f.line_length);
		for (int x = 0; x < OUTER; x++) {
			uint32_t c = source ? source[y * OUTER + x] : 0;
			row[x] = (uint16_t)((c >> 8 & 0xf800) | (c >> 5 & 0x07e0) | (c >> 3 & 0x001f));
		}
	}
	if (pwrite(d->fd, d->memory, d->size, 0) != (ssize_t)d->size) perror("outer display write");
	if (!d->fake && fsync(d->fd)) perror("outer display sync");
}

static void power(struct display *d, bool on)
{
	if (!d->fake && d->fd >= 0 && ioctl(d->fd, FBIOBLANK, on ? FB_BLANK_UNBLANK : FB_BLANK_POWERDOWN))
		perror("display power");
}

struct state { int capacity; unsigned notify; bool online; };

static struct state read_state(void)
{
	struct state s;
	s.capacity = read_sys("class/power_supply/battery/capacity", -1);
	s.notify = (unsigned)read_sys("devices/platform/charger/BatteryNotify", 0);
	s.online = read_sys("class/power_supply/charger/online", 0) == 1 || read_sys("class/power_supply/usb/online", 0) == 1 ||
		   read_sys("class/power_supply/ac/online", 0) == 1;
	return s;
}

static void act(const char *what)
{
	const char *log = getenv("FLIP_CHARGER_ACTION");
	fprintf(stderr, "flip-charger: %s\n", what);
	if (log) {
		FILE *out = fopen(log, "a");
		if (out) { fprintf(out, "%s\n", what); fclose(out); }
		exit(0);
	}
	char path[32];
	snprintf(path, sizeof path, "/sbin/%s", what);
	execl(path, what, (char *)NULL);
	perror(path);
	exit(1);
}

#define MAX_INPUTS 8
static int inputs[MAX_INPUTS], input_count;

static bool open_inputs(const char *directory)
{
	bool lid = false;
	DIR *dir = opendir(directory);
	struct dirent *entry;
	while (dir && (entry = readdir(dir)) && input_count < MAX_INPUTS) {
		if (strncmp(entry->d_name, "event", 5)) continue;
		char path[512];
		snprintf(path, sizeof path, "%s/%s", directory, entry->d_name);
		int fd = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC);
		if (fd < 0) continue;
		unsigned long keys[KEY_CNT / (8 * sizeof(long)) + 1] = {0};
		if (ioctl(fd, EVIOCGKEY(sizeof keys), keys) >= 0 &&
		    keys[KEY_LID_CODE / (8 * sizeof(long))] >> (KEY_LID_CODE % (8 * sizeof(long))) & 1) lid = true;
		inputs[input_count++] = fd;
	}
	if (dir) closedir(dir);
	return lid;
}

static int open_uevents(void)
{
	const char *fifo = getenv("FLIP_CHARGER_UEVENTS");
	if (fifo) return open(fifo, O_RDWR | O_NONBLOCK | O_CLOEXEC);
	int fd = socket(AF_NETLINK, SOCK_DGRAM | SOCK_NONBLOCK | SOCK_CLOEXEC, NETLINK_KOBJECT_UEVENT);
	struct sockaddr_nl address = {.nl_family = AF_NETLINK, .nl_groups = 1};
	if (fd >= 0 && bind(fd, (struct sockaddr *)&address, sizeof address)) { close(fd); fd = -1; }
	if (fd < 0) perror("uevent socket");
	return fd;
}

int main(void)
{
	sys = env("FLIP_CHARGER_SYS", "/sys");
	ms_div = atoi(env("FLIP_CHARGER_MS_DIV", "1"));
	if (ms_div < 1) ms_div = 1;
	load_pictures(env("FLIP_CHARGER_IMAGES", "/opt/android/media/charger"));
	open_display(&main_fb, getenv("FLIP_CHARGER_FB0"), "/dev/fb0", W, H, 4);
	open_display(&outer_fb, getenv("FLIP_CHARGER_FB1"), "/dev/fb1", OUTER, OUTER, 2);
	bool lid_closed = open_inputs(env("FLIP_CHARGER_INPUT", "/dev/input"));
	int uevents = open_uevents();
	char brightness[16];
	snprintf(brightness, sizeof brightness, "%d", read_int(env("FLIP_CHARGER_BRIGHTNESS", "/etc/flip/brightness"), 120));

	struct state s = read_state();
	long long now = now_ms(), lit_until = 0, next_frame = 0, absent_since = -1, power_down = -1;
	bool lit = false, lit_main = false, light_pending = false, low_battery = false;
	int counter = 0, outer_step = -1;
	bool wake = true;               /* light at the start */
	for (;;) {
		now = now_ms();
		if (wake) {
			if (!lit) write_sys("power/wake_lock", "flip-charger");
			bool want_main = !lid_closed;
			if (!lit || want_main != lit_main) {
				/* the panel is powered before its backlight, and its backlight is off before it powers down */
				struct display *on = want_main ? &main_fb : &outer_fb, *off = want_main ? &outer_fb : &main_fb;
				write_sys(want_main ? "class/leds/subbacklight/brightness" : "class/leds/lcd-backlight/brightness", "0");
				power(off, false);
				power(on, true);
				outer_step = -1;
				light_pending = true;    /* the backlight comes on with the first frame */
			}
			lit = true; lit_main = want_main; lit_until = now + LIT_MS; next_frame = now; wake = false;
		}
		if (!s.online) {
			if (absent_since < 0) absent_since = now;
			if (now - absent_since >= ABSENT_MS) act("poweroff");
		} else absent_since = -1;
		if (power_down >= 0 && now - power_down > HOLD_MS) {
			/* the health HAL's batteryVoltage is voltage_now in mV; stock multiplies it back by 1000 */
			long microvolts = read_sys("class/power_supply/battery/voltage_now", 0) / 1000 * 1000;
			if (microvolts > BOOT_MICROVOLTS) act("reboot");
			fprintf(stderr, "flip-charger: VBAT <= %ld\n", BOOT_MICROVOLTS);
			low_battery = wake = true;      /* stock's low-battery picture until the next press */
			power_down = -1;
			continue;
		}
		if (lit && now >= lit_until) {
			write_sys("class/leds/lcd-backlight/brightness", "0");
			write_sys("class/leds/subbacklight/brightness", "0");
			write_sys("class/leds/button-backlight/brightness", "0");
			power(&main_fb, false);
			power(&outer_fb, false);
			write_sys("power/wake_unlock", "flip-charger");
			lit = false;
		}
		if (lit && now >= next_frame) {
			if (lit_main) {
				draw_main(s.capacity, s.notify, counter, low_battery);
				counter = (counter + 1) % FRAMES;
				show_main();
				next_frame = now + FRAME_MS;
			} else {
				show_outer(outer_picture(s.capacity, s.notify, &outer_step));
				next_frame = now + OUTER_MS;
			}
			if (light_pending) {
				write_sys(lit_main ? "class/leds/lcd-backlight/brightness" : "class/leds/subbacklight/brightness",
					  lit_main ? brightness : "120");
				light_pending = false;
			}
		}

		long long deadline = -1;
#define SOONER(t) do { if ((t) >= 0 && (deadline < 0 || (t) < deadline)) deadline = (t); } while (0)
		if (lit) { SOONER(next_frame); SOONER(lit_until); }
		if (absent_since >= 0) SOONER(absent_since + ABSENT_MS);
		if (power_down >= 0) SOONER(power_down + HOLD_MS + 1);
		struct pollfd fds[MAX_INPUTS + 1];
		for (int i = 0; i < input_count; i++) fds[i] = (struct pollfd){.fd = inputs[i], .events = POLLIN};
		fds[input_count] = (struct pollfd){.fd = uevents, .events = POLLIN};
		int timeout = deadline < 0 ? -1 : deadline > now ? (int)(deadline - now) : 0;
		if (poll(fds, input_count + 1, timeout) < 0 && errno != EINTR) { perror("poll"); return 1; }

		for (int i = 0; i < input_count; i++) {
			struct input_event e;
			if (fds[i].revents & (POLLERR | POLLHUP | POLLNVAL) && !(fds[i].revents & POLLIN)) {
				close(inputs[i]);       /* a device gone: never poll it again (it would wake us at once) */
				inputs[i] = -1;
			}
			while (fds[i].revents & POLLIN && read(inputs[i], &e, sizeof e) == (ssize_t)sizeof e) {
				if (e.type != EV_KEY) continue;
				if (e.code == KEY_LID_CODE) { lid_closed = e.value != 0; wake = true; }
				else if (e.code == KEY_POWER) {
					if (e.value == 1) { power_down = now_ms(); low_battery = false; wake = true; }
					else if (e.value == 0) power_down = -1;
				} else if (e.value == 1) wake = true;
			}
		}
		if (uevents >= 0 && fds[input_count].revents & POLLIN) {
			char message[4096];
			while (read(uevents, message, sizeof message) > 0) {}
			struct state was = s;
			s = read_state();
			if (s.online != was.online || s.notify != was.notify) wake = true;
		} else if (lit) s = read_state();       /* the level shown keeps up while lit */
	}
}
