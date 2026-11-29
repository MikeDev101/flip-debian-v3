/* Small framebuffer boot splash. No UI toolkit, GPU, network or helper process. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/fb.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
#include "boot-art.h"
#include "flip-run-file.h"

static volatile sig_atomic_t stopping;
static void stop_signal(int sig) { (void)sig; stopping = 1; }
static struct fb_var_screeninfo v;
static struct fb_fix_screeninfo f;
static uint8_t *pixels;
static uint32_t pack(unsigned r, unsigned g, unsigned b)
{
    return (r << v.red.offset) | (g << v.green.offset) | (b << v.blue.offset) |
        (v.transp.length ? ((1u << v.transp.length) - 1) << v.transp.offset : 0);
}
static void blend(int x, int y, unsigned color, unsigned alpha)
{
    if (x < 0 || y < 0 || x >= (int)v.xres || y >= (int)v.yres) return;
    uint32_t *p = (uint32_t *)(pixels + y * f.line_length) + x;
    unsigned r = (*p >> v.red.offset) & 255, g = (*p >> v.green.offset) & 255;
    unsigned b = (*p >> v.blue.offset) & 255;
    r = (r * (255 - alpha) + ((color >> 16) & 255) * alpha) / 255;
    g = (g * (255 - alpha) + ((color >> 8) & 255) * alpha) / 255;
    b = (b * (255 - alpha) + (color & 255) * alpha) / 255;
    *p = pack(r, g, b);
}
static void mask(int x, int y, int w, int h, const uint8_t *data,
                 unsigned color, unsigned opacity)
{
    for (int row = 0; row < h; row++)
        for (int col = 0; col < w; col++)
            if (data[row * w + col])
                blend(x + col, y + row, color, data[row * w + col] * opacity / 255);
}
static int stop_existing(void)
{
    long pid = 0;
    FILE *in = flip_run_marker("/run/flip-bootanim.pid") ? fopen("/run/flip-bootanim.pid", "r") : NULL;   /* root's */
    if (in) { if (fscanf(in, "%ld", &pid) != 1) pid = 0; fclose(in); }
    char path[64], comm[32] = "";
    snprintf(path, sizeof path, "/proc/%ld/comm", pid);
    in = pid > 1 ? fopen(path, "r") : NULL;
    if (in) { if (!fgets(comm, sizeof comm, in)) comm[0] = 0; fclose(in); }
    if (!strcmp(comm, "flip-bootanim\n")) {
        kill((pid_t)pid, SIGTERM);
        for (int i = 0; i < 25 && kill((pid_t)pid, 0) == 0; i++) usleep(20000);
        if (kill((pid_t)pid, 0) == 0) kill((pid_t)pid, SIGKILL);
    }
    return 0;
}
int main(int argc, char **argv)
{
    const char *device = "/dev/fb0", *ready = "/run/flip-ui-ready";
    const char *pidfile = "/run/flip-bootanim.pid", *dump = NULL, *fake = NULL;
    int frames = 0, timeout = 240;
    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--stop")) return stop_existing();
        if (i + 1 == argc) return 2;
        if (!strcmp(argv[i], "--fb")) device = argv[++i];
        else if (!strcmp(argv[i], "--ready")) ready = argv[++i];
        else if (!strcmp(argv[i], "--pidfile")) pidfile = argv[++i];
        else if (!strcmp(argv[i], "--frames")) frames = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--timeout")) timeout = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--dump")) dump = argv[++i];
        else if (!strcmp(argv[i], "--fake")) fake = argv[++i];
        else return 2;
    }
    int fd = open(fake ? fake : device, O_RDWR | (fake ? O_CREAT : 0), 0600);
    if (fd < 0) return 1;
    if (fake) {
        v.xres = 240; v.yres = 320; v.xres_virtual = 256; v.yres_virtual = 320;
        v.bits_per_pixel = 32; v.red.offset = 0; v.green.offset = 8;
        v.blue.offset = 16; v.transp.offset = 24; v.transp.length = 8;
        f.line_length = 1024;
        if (ftruncate(fd, f.line_length * v.yres)) return 1;
    } else if (ioctl(fd, FBIOGET_VSCREENINFO, &v) || ioctl(fd, FBIOGET_FSCREENINFO, &f))
        return 1;
    if (v.bits_per_pixel != 32 || v.xres < 160 || v.yres < 240) return 1;
    size_t size = f.line_length * v.yres;
    pixels = mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    if (pixels == MAP_FAILED) return 1;
    uint8_t *background = calloc(1, size);
    if (!background) return 1;
    for (unsigned y = 0; y < v.yres; y++)
        for (unsigned x = 0; x < v.xres; x++)
            ((uint32_t *)(background + y * f.line_length))[x] =
                pack(8 + y * 6 / v.yres, 17 + y * 9 / v.yres, 31 + y * 15 / v.yres);
    signal(SIGTERM, stop_signal); signal(SIGINT, stop_signal);
    if (!fake) {
        FILE *out = fopen(pidfile, "w");
        if (out) { fprintf(out, "%ld\n", (long)getpid()); fclose(out); }
    }
    time_t started = time(NULL);
    for (int frame = 0; !stopping && (!frames || frame < frames); frame++) {
        if (flip_run_marker(ready) || time(NULL) - started >= timeout) break;   /* root's marker only */
        memcpy(pixels, background, size);
        unsigned breath = frame % 32;
        if (breath > 16) breath = 32 - breath;
        mask((v.xres - SWIRL_W) / 2, 65, SWIRL_W, SWIRL_H, swirl, 0xd70a53, 207 + breath * 3);
        mask((v.xres - WORDMARK_W) / 2, 179, WORDMARK_W, WORDMARK_H, wordmark, 0xffffff, 255);
        static const unsigned levels[5] = {255, 160, 90, 50, 30};
        for (int dot = 0; dot < 5; dot++)
            for (int y = -3; y <= 3; y++)
                for (int x = -3; x <= 3; x++)
                    if (x*x + y*y <= 9) blend(v.xres / 2 - 28 + dot * 14 + x, 242 + y,
                        0xa6c9ff, levels[(dot + 5 - (frame / 2) % 5) % 5]);
        if (!fake) {
            v.yoffset = 0; v.activate = FB_ACTIVATE_NOW | FB_ACTIVATE_FORCE;
            if (ioctl(fd, FBIOPAN_DISPLAY, &v)) break;
        }
        if (dump) {
            char path[512]; snprintf(path, sizeof path, "%s/%03d.raw", dump, frame);
            int out = open(path, O_WRONLY | O_CREAT | O_TRUNC, 0600);
            if (out >= 0) { if (write(out, pixels, size) < 0) {} close(out); }
        }
        usleep(125000);
    }
    if (!fake) unlink(pidfile);
    free(background); munmap(pixels, size); close(fd);
    return 0;
}
