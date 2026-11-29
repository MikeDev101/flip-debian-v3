// fbkeys: tiny framebuffer + evdev test tool for the flip phone bring-up.
//   fbkeys fill RRGGBB [fbdev]   fill framebuffer with a colour and pan/refresh it
//   fbkeys info [fbdev]          print geometry/pixel format (one parseable line)
//   fbkeys keys [seconds]        log key events from all /dev/input/event*; each
//                                press recolours fb0 so it is visible on screen
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/fb.h>
#include <linux/input.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

static int fb_fill(const char *dev, uint32_t rgb)
{
	int fd = open(dev, O_RDWR);
	if (fd < 0) { perror(dev); return 1; }
	struct fb_var_screeninfo v; struct fb_fix_screeninfo f;
	if (ioctl(fd, FBIOGET_VSCREENINFO, &v) || ioctl(fd, FBIOGET_FSCREENINFO, &f)) {
		perror("FBIOGET"); close(fd); return 1;
	}
	size_t len = f.line_length * v.yres_virtual;
	uint8_t *p = mmap(NULL, len, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
	if (p == MAP_FAILED) { perror("mmap"); close(fd); return 1; }
	uint8_t r = rgb >> 16, g = rgb >> 8, b = rgb;
	for (unsigned y = 0; y < v.yres_virtual; y++) {
		uint8_t *row = p + y * f.line_length;
		for (unsigned x = 0; x < v.xres; x++) {
			uint32_t px = ((uint32_t)(r >> (8 - v.red.length)) << v.red.offset) |
				      ((uint32_t)(g >> (8 - v.green.length)) << v.green.offset) |
				      ((uint32_t)(b >> (8 - v.blue.length)) << v.blue.offset);
			if (v.transp.length)
				px |= ((1u << v.transp.length) - 1) << v.transp.offset;
			if (v.bits_per_pixel == 32) ((uint32_t *)row)[x] = px;
			else if (v.bits_per_pixel == 16) ((uint16_t *)row)[x] = px;
		}
	}
	msync(p, len, MS_SYNC);
	v.yoffset = 0;
	v.activate = FB_ACTIVATE_NOW | FB_ACTIVATE_FORCE;
	int r1 = ioctl(fd, FBIOPAN_DISPLAY, &v);
	int r2 = ioctl(fd, FBIOPUT_VSCREENINFO, &v);
	printf("%s: %ux%u virt %ux%u bpp=%u line=%u rgba=%u/%u,%u/%u,%u/%u,%u/%u pan=%d put=%d\n",
	       dev, v.xres, v.yres, v.xres_virtual, v.yres_virtual, v.bits_per_pixel,
	       f.line_length, v.red.offset, v.red.length, v.green.offset, v.green.length,
	       v.blue.offset, v.blue.length, v.transp.offset, v.transp.length, r1, r2);
	munmap(p, len);
	close(fd);
	return 0;
}

static int keys(int seconds)
{
	struct pollfd pfd[32]; char names[32][64]; int n = 0;
	DIR *d = opendir("/dev/input");
	if (!d) { perror("/dev/input"); return 1; }
	struct dirent *e;
	while ((e = readdir(d)) && n < 32) {
		if (strncmp(e->d_name, "event", 5)) continue;
		char path[300]; snprintf(path, sizeof path, "/dev/input/%s", e->d_name);
		int fd = open(path, O_RDONLY | O_NONBLOCK);
		if (fd < 0) continue;
		names[n][0] = 0;
		ioctl(fd, EVIOCGNAME(sizeof names[n]), names[n]);
		printf("listening %s (%s)\n", path, names[n]);
		pfd[n].fd = fd; pfd[n].events = POLLIN; n++;
	}
	closedir(d);
	fflush(stdout);
	static const uint32_t pal[] = { 0xff0000, 0x00ff00, 0x0000ff, 0xffff00, 0xff00ff, 0x00ffff, 0xffffff };
	time_t end = seconds > 0 ? time(NULL) + seconds : 0;
	unsigned presses = 0;
	while (!end || time(NULL) < end) {
		int rc = poll(pfd, n, 1000);
		if (rc <= 0) continue;
		for (int i = 0; i < n; i++) {
			if (!(pfd[i].revents & POLLIN)) continue;
			struct input_event ev;
			while (read(pfd[i].fd, &ev, sizeof ev) == sizeof ev) {
				if (ev.type != EV_KEY) continue;
				printf("KEY dev=\"%s\" code=%u value=%d\n", names[i], ev.code, ev.value);
				fflush(stdout);
				if (ev.value == 1) fb_fill("/dev/fb0", pal[presses++ % 7]);
			}
		}
	}
	return 0;
}

static int fb_info(const char *dev)
{
	int fd = open(dev, O_RDONLY);
	if (fd < 0) { perror(dev); return 1; }
	struct fb_var_screeninfo v; struct fb_fix_screeninfo f;
	if (ioctl(fd, FBIOGET_VSCREENINFO, &v) || ioctl(fd, FBIOGET_FSCREENINFO, &f)) {
		perror("FBIOGET"); close(fd); return 1;
	}
	printf("xres=%u yres=%u xvirt=%u yvirt=%u xoff=%u yoff=%u bpp=%u line=%u "
	       "r=%u/%u g=%u/%u b=%u/%u a=%u/%u\n", v.xres, v.yres, v.xres_virtual,
	       v.yres_virtual, v.xoffset, v.yoffset, v.bits_per_pixel, f.line_length,
	       v.red.offset, v.red.length, v.green.offset, v.green.length,
	       v.blue.offset, v.blue.length, v.transp.offset, v.transp.length);
	close(fd);
	return 0;
}

int main(int argc, char **argv)
{
	if (argc >= 2 && !strcmp(argv[1], "info"))
		return fb_info(argc > 2 ? argv[2] : "/dev/fb0");
	if (argc >= 3 && !strcmp(argv[1], "fill"))
		return fb_fill(argc > 3 ? argv[3] : "/dev/fb0", strtoul(argv[2], NULL, 16));
	if (argc >= 2 && !strcmp(argv[1], "keys"))
		return keys(argc > 2 ? atoi(argv[2]) : 0);
	fprintf(stderr, "usage: %s fill RRGGBB [fbdev] | info [fbdev] | keys [seconds]\n", argv[0]);
	return 2;
}
