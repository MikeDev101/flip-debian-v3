/* What every radio backend starts with: its clock and the token that names this run of it. Shared by flip-rild and the
 * Vortex V3's ModemManager plugin; a program includes it once. */
#ifndef FLIP_BACKEND_H
#define FLIP_BACKEND_H
#include <fcntl.h>
#include <stdio.h>
#include <time.h>
#include <unistd.h>

/* This backend's lifetime token: 16 hex digits drawn from /dev/urandom when it starts (backend_instance_init); without a
 * random device, derived from the time and pid (still different per run). Call identities begin with it
 * (rild-callctl.h) and every spool name carries it (save_incoming), so two backends' names differ (a random one can
 * repeat with chance 2^-64; one derived from the time cannot be relied on). It says nothing about the SIM. Written
 * once before any thread starts. */
static char backend_instance[17];

static long long milliseconds(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000LL + t.tv_nsec / 1000000;
}

static void backend_instance_init(void)
{
    unsigned char raw[(sizeof backend_instance - 1) / 2]; ssize_t got = -1;
    int fd = open("/dev/urandom", O_RDONLY | O_CLOEXEC);
    if (fd >= 0) { got = read(fd, raw, sizeof raw); close(fd); }
    if (got != (ssize_t)sizeof raw) {               /* no random device: time and pid still differ per run */
        struct timespec now; clock_gettime(CLOCK_REALTIME, &now);
        unsigned long long mix = ((unsigned long long)now.tv_sec << 32) ^ (unsigned long long)now.tv_nsec ^
                                 ((unsigned long long)getpid() << 16);
        for (unsigned i = 0; i < sizeof raw; i++) raw[i] = (unsigned char)(mix >> (8 * i));
    }
    for (unsigned i = 0; i < sizeof raw; i++) snprintf(backend_instance + 2 * i, 3, "%02x", raw[i]);
}
#endif
