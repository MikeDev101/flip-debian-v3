/* Small boot splash. No UI toolkit, GPU, network or helper process. It draws on the framebuffer device; built with
 * NATIVE_DRM on a display without one, where one program at a time may draw: --release makes the running splash let
 * go of the display and exit; the kernel console returns until the next owner draws. */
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
#include <sys/socket.h>
#include <sys/un.h>
#include <stddef.h>
#include <time.h>
#include <unistd.h>
#include "boot-art.h"
#include "flip-run-file.h"
#ifdef NATIVE_DRM
#include "../gui/native_drm.h"
static struct native_drm *drm;
#endif

static volatile sig_atomic_t stopping;
#ifdef NATIVE_DRM
static volatile sig_atomic_t releasing;
#endif
static void stop_signal(int sig)
{
#ifdef NATIVE_DRM
    if (sig == SIGUSR1) { releasing = 1; return; }
#else
    (void)sig;
#endif
    stopping = 1;
}
static time_t seconds(void)                        /* since the start: the clock is set while this runs */
{
    struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec;
}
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
/* systemd waits for the first displayed frame before allowing the UI to take over. */
static int notify_ready(void)
{
    const char *path = getenv("NOTIFY_SOCKET");
    if (!path) return 0;
    struct sockaddr_un addr = {.sun_family = AF_UNIX};
    size_t len = strlen(path);
    if (!len || len >= sizeof addr.sun_path) return -1;
    memcpy(addr.sun_path, path, len + 1);
    if (addr.sun_path[0] == '@') addr.sun_path[0] = 0;
    int sock = socket(AF_UNIX, SOCK_DGRAM | SOCK_CLOEXEC, 0);
    if (sock < 0) return -1;
    ssize_t n = sendto(sock, "READY=1", 7, MSG_NOSIGNAL, (struct sockaddr *)&addr,
                       offsetof(struct sockaddr_un, sun_path) + len + (path[0] != '@'));
    close(sock);
    return n == 7 ? 0 : -1;
}
static bool ready_marker(const char *path)
{
    struct stat st;
    if (lstat(path, &st) || !S_ISREG(st.st_mode)) return false;
    if (st.st_uid == 0) return true;
#ifdef NATIVE_DRM
    /* This marker is written by the unprivileged UI after its first successful frame. */
    if (!strcmp(path, "/run/flip-ui/home-first-frame")) {
        struct stat parent;
        return !lstat("/run/flip-ui", &parent) && S_ISDIR(parent.st_mode) &&
               !(parent.st_mode & 0022) && st.st_uid == parent.st_uid;
    }
#endif
    return false;
}
static int stop_existing(int sig)
{
    long pid = 0;
    FILE *in = flip_run_marker("/run/flip-bootanim.pid") ? fopen("/run/flip-bootanim.pid", "r") : NULL;   /* root's */
    if (in) { if (fscanf(in, "%ld", &pid) != 1) pid = 0; fclose(in); }
    char path[64], comm[32] = "";
    snprintf(path, sizeof path, "/proc/%ld/comm", pid);
    in = pid > 1 ? fopen(path, "r") : NULL;
    if (in) { if (!fgets(comm, sizeof comm, in)) comm[0] = 0; fclose(in); }
    if (!strcmp(comm, "flip-bootanim\n")) {
        kill((pid_t)pid, sig);
        for (int i = 0; i < 25 && kill((pid_t)pid, 0) == 0; i++) {
            if (sig == SIGUSR1 && access("/run/flip-bootanim.pid", F_OK)) return 0;   /* let go of the display */
            usleep(20000);
        }
        if (kill((pid_t)pid, 0) == 0) {
            if (sig == SIGUSR1) return 1;   /* Never destroy the frame during a slow handover. */
            kill((pid_t)pid, SIGKILL);
        }
    }
    return 0;
}
int main(int argc, char **argv)
{
    const char *device = "/dev/fb0", *ready = "/run/flip-ui-ready";
    const char *pidfile = "/run/flip-bootanim.pid", *dump = NULL, *fake = NULL;
    int frames = 0, timeout = 240;
    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--stop")) return stop_existing(SIGTERM);
        if (!strcmp(argv[i], "--release")) return stop_existing(SIGUSR1);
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
    int fd = -1;
#ifdef NATIVE_DRM
    (void)device;
    if (!fake) {                                             /* whichever card is the 240x320 one */
        for (int tries = 0; tries < 30 && !drm; tries++) {
            drm = native_drm_open("/dev/dri/card0", 240, 320, 32);
            if (!drm) drm = native_drm_open("/dev/dri/card1", 240, 320, 32);
            if (!drm) usleep(100000);
        }
        if (!drm) return 1;
        v.xres = 240; v.yres = 320; v.bits_per_pixel = 32; v.red.offset = 16; v.green.offset = 8;
        f.line_length = 960;
    } else
#endif
    if ((fd = open(fake ? fake : device, O_RDWR | (fake ? O_CREAT : 0), 0600)) < 0) return 1;
    if (fake) {
        v.xres = 240; v.yres = 320; v.xres_virtual = 256; v.yres_virtual = 320;
        v.bits_per_pixel = 32; v.red.offset = 0; v.green.offset = 8;
        v.blue.offset = 16; v.transp.offset = 24; v.transp.length = 8;
        f.line_length = 1024;
        if (ftruncate(fd, f.line_length * v.yres)) return 1;
    } else if (fd >= 0 && (ioctl(fd, FBIOGET_VSCREENINFO, &v) || ioctl(fd, FBIOGET_FSCREENINFO, &f)))
        return 1;
    if (v.bits_per_pixel != 32 || v.xres < 160 || v.yres < 240) return 1;
    size_t size = f.line_length * v.yres;
    pixels = mmap(NULL, size, PROT_READ | PROT_WRITE, fd < 0 ? MAP_PRIVATE | MAP_ANONYMOUS : MAP_SHARED, fd, 0);
    if (pixels == MAP_FAILED) return 1;
    uint8_t *background = calloc(1, size);
    if (!background) return 1;
    for (unsigned y = 0; y < v.yres; y++)
        for (unsigned x = 0; x < v.xres; x++)
            ((uint32_t *)(background + y * f.line_length))[x] =
                pack(8 + y * 6 / v.yres, 17 + y * 9 / v.yres, 31 + y * 15 / v.yres);
    signal(SIGTERM, stop_signal); signal(SIGINT, stop_signal); signal(SIGUSR1, stop_signal);
    if (!fake) {
        int marker = flip_run_open(pidfile, O_WRONLY | O_TRUNC | O_CLOEXEC, 0600);
        if (marker < 0) return 1;
        if (dprintf(marker, "%ld\n", (long)getpid()) < 0) { close(marker); unlink(pidfile); return 1; }
        close(marker);
    }
    time_t started = seconds();
    for (int frame = 0; !stopping && (!frames || frame < frames); frame++) {
        if (ready_marker(ready) || seconds() - started >= timeout) break;   /* root's marker only */
#ifdef NATIVE_DRM
        if (drm && releasing) {
            /* Close the master FD so the unprivileged UI can open it. The kernel's
             * fbcon client restores its console on last-close, including on failures. */
            break;
        }
#endif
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
#ifdef NATIVE_DRM
        if (drm && native_drm_present(drm, pixels, f.line_length)) { stopping = 2; break; }
#endif
        if (fd >= 0 && !fake) {
            v.yoffset = 0; v.activate = FB_ACTIVATE_NOW | FB_ACTIVATE_FORCE;
            if (ioctl(fd, FBIOPAN_DISPLAY, &v)) { stopping = 2; break; }
        }
        if (!frame && !fake && notify_ready()) { stopping = 2; break; }
        if (dump) {
            char path[512]; snprintf(path, sizeof path, "%s/%03d.raw", dump, frame);
            int out = open(path, O_WRONLY | O_CREAT | O_TRUNC, 0600);
            if (out >= 0) { if (write(out, pixels, size) < 0) {} close(out); }
        }
        usleep(125000);
    }
    free(background); munmap(pixels, size);
#ifdef NATIVE_DRM
    native_drm_close(drm);
#endif
    if (fd >= 0) close(fd);
    if (!fake) unlink(pidfile);  /* --release acknowledges only after the DRM FD is closed */
    return stopping == 2 ? 1 : 0;
}
