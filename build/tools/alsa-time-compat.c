/* Translate ALSA's time64 PCM ioctls for the stock 32-bit 4.14 kernel.
 * Debian trixie's libasound uses the new layouts. The kernel has neither
 * the time64 mmap pages nor these ioctls, so even opening a PCM fails.
 * All other ioctl calls pass straight through. Modern kernels keep using
 * their native interface; conversion is enabled only after ENOTTY.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdatomic.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/syscall.h>
#include <unistd.h>

typedef struct { int32_t sec, nsec; } Time32;
typedef struct { int64_t sec, nsec; } Time64;
typedef struct {
    uint32_t state, pad, hw_ptr;
    Time32 tstamp;
    uint32_t suspended_state;
    Time32 audio_tstamp;
} Mmap32;
typedef struct {
    uint32_t state, pad, hw_ptr, pad2;
    Time64 tstamp;
    uint32_t suspended_state, pad3;
    Time64 audio_tstamp;
} Mmap64;
typedef struct {
    uint32_t flags;
    union { Mmap32 status; unsigned char reserved[64]; } s;
    union { struct { uint32_t appl_ptr, avail_min; } control; unsigned char reserved[64]; } c;
} Sync32;
typedef struct {
    uint32_t flags, pad;
    union { Mmap64 status; unsigned char reserved[64]; } s;
    union { struct { uint32_t appl_ptr, avail_min; } control; unsigned char reserved[64]; } c;
} Sync64;
typedef struct {
    uint32_t state;
    Time32 trigger_tstamp, tstamp;
    uint32_t appl_ptr, hw_ptr;
    int32_t delay;
    uint32_t avail, avail_max, overrange, suspended_state, audio_tstamp_data;
    Time32 audio_tstamp, driver_tstamp;
    uint32_t audio_tstamp_accuracy;
    unsigned char reserved[36];
} Status32;
typedef struct {
    uint32_t state, pad;
    Time64 trigger_tstamp, tstamp;
    uint32_t appl_ptr, hw_ptr;
    int32_t delay;
    uint32_t avail, avail_max, overrange, suspended_state, audio_tstamp_data;
    Time64 audio_tstamp, driver_tstamp;
    uint32_t audio_tstamp_accuracy;
    unsigned char reserved[20];
} Status64;
_Static_assert(sizeof(Sync32) == 132, "old PCM sync layout");
_Static_assert(sizeof(Sync64) == 136, "new PCM sync layout");
_Static_assert(sizeof(Status32) == 108, "old PCM status layout");
_Static_assert(sizeof(Status64) == 128, "new PCM status layout");
static atomic_int old_sync, old_status;
static Time64 widen(Time32 t) { return (Time64){ t.sec, t.nsec }; }

int ioctl(int fd, unsigned long request, ...)
{
    va_list ap;
    va_start(ap, request);
    void *arg = va_arg(ap, void *);
    va_end(ap);
    unsigned nr = _IOC_NR(request);
    int sync = _IOC_TYPE(request) == 'A' && nr == 0x23 && _IOC_SIZE(request) == sizeof(Sync64);
    int status = _IOC_TYPE(request) == 'A' && (nr == 0x20 || nr == 0x24) && _IOC_SIZE(request) == sizeof(Status64);
    if (!sync && !status) return (int)syscall(SYS_ioctl, fd, request, arg);
    if (!(sync ? atomic_load(&old_sync) : atomic_load(&old_status))) {
        int ret = (int)syscall(SYS_ioctl, fd, request, arg);
        if (ret >= 0 || errno != ENOTTY) return ret;
        if (sync) atomic_store(&old_sync, 1); else atomic_store(&old_status, 1);
    }
    if (!arg) { errno = EFAULT; return -1; }
    if (sync) {
        Sync64 *n = arg;
        Sync32 o = {0};
        o.flags = n->flags;
        o.c.control.appl_ptr = n->c.control.appl_ptr;
        o.c.control.avail_min = n->c.control.avail_min;
        unsigned long req = _IOC(_IOC_DIR(request), 'A', nr, sizeof o);
        int ret = (int)syscall(SYS_ioctl, fd, req, &o);
        if (ret < 0) return ret;
        n->s.status.state = o.s.status.state;
        n->s.status.hw_ptr = o.s.status.hw_ptr;
        n->s.status.suspended_state = o.s.status.suspended_state;
        n->s.status.tstamp = widen(o.s.status.tstamp);
        n->s.status.audio_tstamp = widen(o.s.status.audio_tstamp);
        n->c.control.appl_ptr = o.c.control.appl_ptr;
        n->c.control.avail_min = o.c.control.avail_min;
        return ret;
    }
    Status64 *n = arg;
    Status32 o = {0};
    o.audio_tstamp_data = n->audio_tstamp_data;
    unsigned long req = _IOC(_IOC_DIR(request), 'A', nr, sizeof o);
    int ret = (int)syscall(SYS_ioctl, fd, req, &o);
    if (ret < 0) return ret;
    memset(n, 0, sizeof *n);
    n->state = o.state;
    n->trigger_tstamp = widen(o.trigger_tstamp); n->tstamp = widen(o.tstamp);
    n->appl_ptr = o.appl_ptr; n->hw_ptr = o.hw_ptr; n->delay = o.delay;
    n->avail = o.avail; n->avail_max = o.avail_max; n->overrange = o.overrange;
    n->suspended_state = o.suspended_state; n->audio_tstamp_data = o.audio_tstamp_data;
    n->audio_tstamp = widen(o.audio_tstamp); n->driver_tstamp = widen(o.driver_tstamp);
    n->audio_tstamp_accuracy = o.audio_tstamp_accuracy;
    return ret;
}
