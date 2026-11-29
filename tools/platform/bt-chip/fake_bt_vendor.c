/* Test double for the stock libbt-vendor.so + libbluetooth_mtk.so (ARM, loaded by flip-bt-chip under qemu).
 * Behaves as traced (tools/platform/bt-audio/DESIGN.md): USERIAL_OPEN returns one non-blocking fd; FW_CFG runs a
 * thread that sends HCI commands through xmit_cb, waits up to 2 s for each answer, checks it (event 0x0E at
 * offset 8, status at offset 13) and frees it with dealloc, then calls fwcfg_cb; EPILOG calls epilog_cb at once;
 * USERIAL_CLOSE closes the fd; cleanup joins the thread. The controller end of the fd is served by a fake
 * controller thread. Everything is logged to FAKE_BT_LOG; FAKE_BT_MODE picks a fault. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

struct hc_buf { uint16_t event, len, offset, layer_specific; uint8_t data[]; };
typedef void (*cmd_cback)(void *);
struct cbs { size_t size; void (*fwcfg_cb)(int); void (*scocfg_cb)(int); void (*lpm_cb)(int); void (*audio_state_cb)(int);
             void *(*alloc)(int); void (*dealloc)(void *); uint8_t (*xmit_cb)(uint16_t, void *, cmd_cback); void (*epilog_cb)(int); };

static const struct cbs *cb;
static int host_fd = -1, chip_fd = -1, configured;
static pthread_t cfg_thread, chip_thread; static int cfg_started, chip_started;
static pthread_mutex_t m = PTHREAD_MUTEX_INITIALIZER; static pthread_cond_t c = PTHREAD_COND_INITIALIZER;
static int answered, answer_ok, quit, chip_closed;

static const char *mode(void) { const char *s = getenv("FAKE_BT_MODE"); return s ? s : "ok"; }
static int is(const char *name)                     /* FAKE_BT_MODE is a comma-separated list of exact names */
{
    size_t n = strlen(name);
    for (const char *p = mode(); *p; ) {
        const char *e = strchr(p, ','); size_t len = e ? (size_t)(e - p) : strlen(p);
        if (len == n && !strncmp(p, name, n)) return 1;
        if (!e) break;
        p = e + 1;
    }
    return 0;
}
static void logf_(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
static void logf_(const char *fmt, ...)
{
    static pthread_mutex_t lm = PTHREAD_MUTEX_INITIALIZER;
    pthread_mutex_lock(&lm);
    FILE *f = fopen(getenv("FAKE_BT_LOG"), "a");
    if (f) { va_list a; va_start(a, fmt); vfprintf(f, fmt, a); va_end(a); fputc('\n', f); fclose(f); }
    pthread_mutex_unlock(&lm);
}

static void chip_write(const uint8_t *b, size_t n)
{
    if (is("split")) { for (size_t i = 0; i < n; i++) { if (write(chip_fd, b + i, 1) != 1) return; usleep(2000); } return; }
    if (write(chip_fd, b, n) != (ssize_t)n) logf_("chip write failed");
}

/* The fake controller: answers commands, logs whether they came during configuration or after it. */
static void *chip_main(void *arg)
{
    (void)arg;
    uint8_t buf[512]; size_t len = 0;
    for (;;) {
        ssize_t n = read(chip_fd, buf + len, sizeof buf - len);
        if (n <= 0) {
            logf_("chip closed");
            pthread_mutex_lock(&m); chip_closed = 1; pthread_cond_broadcast(&c); pthread_mutex_unlock(&m);
            return NULL;
        }
        len += (size_t)n;
        while (len >= 4 && buf[0] == 0x01 && len >= 4u + buf[3]) {
            uint16_t op = (uint16_t)(buf[1] | buf[2] << 8); size_t total = 4u + buf[3];
            logf_("chip cmd 0x%04x %s", op, __atomic_load_n(&configured, __ATOMIC_ACQUIRE) ? "after" : "during");
            if (is("slow")) usleep(300000);
            if (is("garbage")) { uint8_t junk[] = { 0x00, 0x7f, 0x04, 0xff, 0x01, 0x42 }; chip_write(junk, sizeof junk); }
            if (is("noise")) { uint8_t vendor_evt[] = { 0x04, 0xff, 0x02, 0x99, 0x01 }; chip_write(vendor_evt, sizeof vendor_evt); }
            if (is("silent") && op == 0xfc72) { /* never answers */ }
            else if (is("status") && op == 0x0c26) { uint8_t s[] = { 0x04, 0x0f, 0x04, 0x01, 0x01, (uint8_t)op, (uint8_t)(op >> 8) }; chip_write(s, sizeof s); }
            else { uint8_t e[] = { 0x04, 0x0e, 0x04, 0x01, (uint8_t)op, (uint8_t)(op >> 8), (uint8_t)(is("badstatus") ? 0x0c : 0x00) }; chip_write(e, sizeof e); }
            memmove(buf, buf + total, len - total); len -= total;
        }
        if (len && buf[0] != 0x01) len = 0;
    }
}

static void on_answer(void *event)
{
    struct hc_buf *e = event; const uint8_t *raw = (const uint8_t *)event;
    int ok = e->event == 0x1000 && e->offset == 0 && raw[8] == 0x0e && raw[13] == 0x00;
    logf_("answer event=0x%04x len=%u code=0x%02x status=0x%02x", e->event, e->len, raw[8], raw[13]);
    cb->dealloc(event);
    pthread_mutex_lock(&m); answered = 1; answer_ok = ok; pthread_cond_signal(&c); pthread_mutex_unlock(&m);
}

static int send_cmd(uint16_t op, const uint8_t *params, uint8_t plen)
{
    struct hc_buf *b = cb->alloc(266);
    if (!b) return 0;
    b->event = 0x2000; b->offset = 0; b->layer_specific = 0; b->len = (uint16_t)(3 + plen);
    b->data[0] = (uint8_t)op; b->data[1] = (uint8_t)(op >> 8); b->data[2] = plen; memcpy(b->data + 3, params, plen);
    pthread_mutex_lock(&m); answered = 0; pthread_mutex_unlock(&m);
    if (!cb->xmit_cb(op, b, on_answer)) { logf_("xmit refused 0x%04x", op); cb->dealloc(b); return 0; }
    struct timespec t; clock_gettime(CLOCK_REALTIME, &t); t.tv_sec += 2;
    pthread_mutex_lock(&m);
    while (!answered && !quit) if (pthread_cond_timedwait(&c, &m, &t) == ETIMEDOUT) break;
    int ok = answered && answer_ok; pthread_mutex_unlock(&m);
    if (!ok) logf_("no good answer to 0x%04x", op);
    return ok;
}

static void *cfg_main(void *arg)
{
    (void)arg;
    static const uint8_t voice[] = { 0x60, 0x00 }, pcm[] = { 0x23, 0x10, 0x00, 0x00 };
    if (is("slow_cfg")) {                               /* a long configuration, abandoned on cleanup */
        struct timespec t; clock_gettime(CLOCK_REALTIME, &t); t.tv_sec += 20;
        pthread_mutex_lock(&m);
        while (!quit) if (pthread_cond_timedwait(&c, &m, &t) == ETIMEDOUT) break;
        pthread_mutex_unlock(&m);
    }
    int ok = send_cmd(0x1009, NULL, 0) && send_cmd(0x0c26, voice, 2) && send_cmd(0xfc72, pcm, 4);
    if (is("fwcfg_never")) { logf_("fwcfg no callback"); return NULL; }
    if (is("fwcfg_fail")) ok = 0;
    pthread_mutex_lock(&m); int q = quit; pthread_mutex_unlock(&m);
    if (q) { logf_("fwcfg abandoned"); return NULL; }
    __atomic_store_n(&configured, ok, __ATOMIC_RELEASE);
    logf_("fwcfg_cb %d", ok ? 0 : 1);
    if (cb) cb->fwcfg_cb(ok ? 0 : 1);
    return NULL;
}

static int vnd_init(const struct cbs *callbacks, unsigned char *bdaddr)
{
    cb = callbacks;
    logf_("init size=%zu bdaddr_zero=%d", callbacks->size, !(bdaddr[0] | bdaddr[1] | bdaddr[2] | bdaddr[3] | bdaddr[4] | bdaddr[5]));
    return is("init_fail") ? -1 : 0;
}

static int vnd_op(int op, void *param)
{
    switch (op) {
    case 0:
        if (!*(int *)param && chip_started) {          /* evidence: every copy of the host end is closed by now */
            struct timespec t; clock_gettime(CLOCK_REALTIME, &t); t.tv_sec += 2;
            pthread_mutex_lock(&m);
            while (!chip_closed) if (pthread_cond_timedwait(&c, &m, &t) == ETIMEDOUT) break;
            pthread_mutex_unlock(&m);
        }
        logf_("op power %d", *(int *)param);            /* after the wait: "chip closed" precedes it if closed */
        return is("power_fail") && *(int *)param ? -1 : 0;
    case 1:
        logf_("op fw_cfg");
        if (is("fwcfg_block")) { for (;;) pause(); }
        if (is("fwcfg_refuse")) return -1;
        cfg_started = !pthread_create(&cfg_thread, NULL, cfg_main, NULL);
        if (is("fwcfg_early_block")) { for (;;) pause(); }
        return 0;
    case 3: {
        logf_("op userial_open");
        if (is("open_fail")) return 0;
        if (is("open_zero")) { ((int *)param)[0] = 0; return 0; }   /* a valid-looking fd, but no fd reported */
        int sv[2];
        if (socketpair(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0, sv)) return 0;
        host_fd = sv[0]; chip_fd = sv[1];
        fcntl(host_fd, F_SETFL, O_NONBLOCK);             /* stock: open("/dev/stpbt", O_RDWR|O_NOCTTY|O_NONBLOCK) */
        fcntl(host_fd, F_SETFD, 0);                      /* stock opens without O_CLOEXEC */
        chip_started = !pthread_create(&chip_thread, NULL, chip_main, NULL);
        ((int *)param)[0] = host_fd;
        logf_("fd %d", host_fd);
        return 1;
    }
    case 4: logf_("op userial_close fd_valid=%d", fcntl(host_fd, F_GETFD) >= 0); if (host_fd >= 0) close(host_fd); host_fd = -1; return 0;
    case 9:
        logf_("op epilog");
        if (!is("epilog_none") && cb)
            cb->epilog_cb(is("epilog_hci") && !send_cmd(0x0c03, NULL, 0));
        return 0;
    default: logf_("op %d", op); return 0;
    }
}

static void vnd_cleanup(void)
{
    logf_("cleanup");
    pthread_mutex_lock(&m); quit = 1; pthread_cond_broadcast(&c); pthread_mutex_unlock(&m);
    if (cfg_started) { pthread_join(cfg_thread, NULL); cfg_started = 0; }
    cb = NULL;
}

struct { size_t size; int (*init)(const struct cbs *, unsigned char *); int (*op)(int, void *); void (*cleanup)(void); }
BLUETOOTH_VENDOR_LIB_INTERFACE = { 16, vnd_init, vnd_op, vnd_cleanup };

__attribute__((constructor)) static void abi_mode(void)      /* "abi_size": an interface of another ABI size */
{
    if (is("abi_size")) BLUETOOTH_VENDOR_LIB_INTERFACE.size = 12;
}
