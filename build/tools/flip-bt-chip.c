/* flip-bt-chip: bring the MediaTek Bluetooth core up the way the stock Bluetooth HAL does, then hand the
 * controller to stpbt-vhci (BlueZ) and take it down again in the stock order.
 *
 * Stock (traced in tools/platform/bt-audio/DESIGN.md): android.hardware.bluetooth@1.0-impl-mediatek loads
 * /vendor/lib/libbt-vendor.so (AOSP bt_vendor_lib ABI) over libbluetooth_mtk.so. FW_CFG reads the phone's
 * NVRAM (BD address, voice/PCM, radio, TX power, coexistence) and /vendor/firmware/BT_FW.cfg and sends the
 * resulting HCI commands through the host's xmit callback, from its own thread, then reports fwcfg_cb.
 *
 *   setup     init(callbacks, bdaddr) -> POWER_CTRL on -> USERIAL_OPEN (the /dev/stpbt fd) -> FW_CFG
 *             while FW_CFG runs, this process is the only reader of the controller (one reader thread)
 *   hand-off  the reader stops; stpbt-vhci is started with the controller as fd 3 and becomes its only reader
 *   stop      SIGTERM: bridge stopped (bounded) -> EPILOG -> USERIAL_CLOSE -> POWER_CTRL off -> cleanup
 *
 * Every failure is reported on stderr (and /dev/kmsg when this user may write it: as stock's Bluetooth HAL user it
 * may not, and flip-bt reports the failure there) with a distinct exit status and releases the controller:
 * in the stock order when the library can be called again, otherwise by exiting (the kernel closes the
 * descriptor, which powers the Bluetooth function off).
 *   2 vendor library missing or wrong ABI   3 init, power or open refused   4 firmware configuration failed
 *   5 firmware configuration timed out      6 bridge failed                 7 stopped during setup
 *
 * Runs as a bionic program: LD_PRELOADed into a stock executable (as flip-audiod), which calls bt_chip_main.
 * Environment: FLIP_BT_VENDOR_LIB (libbt-vendor.so), FLIP_BT_BRIDGE (/usr/local/sbin/stpbt-vhci),
 * FLIP_BT_VHCI (/dev/vhci), FLIP_BT_FWCFG_MS (20000, 1000..120000). */
#define _GNU_SOURCE 1
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdarg.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/signalfd.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#include "h4.h"

/* AOSP hardware/libhardware/include/hardware/bt_vendor_lib.h (Android 11), as the stock library uses it. */
enum { VND_OP_POWER_CTRL, VND_OP_FW_CFG, VND_OP_SCO_CFG, VND_OP_USERIAL_OPEN, VND_OP_USERIAL_CLOSE,
       VND_OP_GET_LPM_IDLE_TIMEOUT, VND_OP_LPM_SET_MODE, VND_OP_LPM_WAKE_SET_STATE, VND_OP_SET_AUDIO_STATE,
       VND_OP_EPILOG };
enum { VND_PWR_OFF, VND_PWR_ON };
enum { VND_RESULT_SUCCESS, VND_RESULT_FAIL };
#define MSG_STACK_TO_HC_HCI_CMD 0x2000
#define MSG_HC_TO_STACK_HCI_EVT 0x1000
struct hc_buf { uint16_t event, len, offset, layer_specific; uint8_t data[]; };
typedef void (*cmd_cback)(void *event);
struct vendor_callbacks {
    size_t size;
    void (*fwcfg_cb)(int result);
    void (*scocfg_cb)(int result);
    void (*lpm_cb)(int result);
    void (*audio_state_cb)(int result);
    void *(*alloc)(int size);
    void (*dealloc)(void *buffer);
    uint8_t (*xmit_cb)(uint16_t opcode, void *buffer, cmd_cback cback);
    void (*epilog_cb)(int result);
    void (*a2dp_offload_cb)(int result, uint16_t opcode, uint8_t handle);
};
struct vendor_interface {
    size_t size;
    int (*init)(const struct vendor_callbacks *callbacks, unsigned char *bdaddr);
    int (*op)(int opcode, void *param);
    void (*cleanup)(void);
};
/* Offsets the stock library reads (libbluetooth_mtk.so: process_cmd_rsp +20/+24/+28, mtk_prepare_off +32,
 * GORM_FW_Init_Thread +4). */
_Static_assert(offsetof(struct vendor_callbacks, fwcfg_cb) == 4, "fwcfg_cb");
_Static_assert(offsetof(struct vendor_callbacks, alloc) == 20, "alloc");
_Static_assert(offsetof(struct vendor_callbacks, dealloc) == 24, "dealloc");
_Static_assert(offsetof(struct vendor_callbacks, xmit_cb) == 28, "xmit_cb");
_Static_assert(offsetof(struct vendor_callbacks, epilog_cb) == 32, "epilog_cb");
_Static_assert(sizeof(struct vendor_interface) == 16, "BLUETOOTH_VENDOR_LIB_INTERFACE is 16 bytes on stock");

enum { EXIT_ABI = 2, EXIT_START = 3, EXIT_FWCFG = 4, EXIT_TIMEOUT = 5, EXIT_BRIDGE = 6, EXIT_STOPPED = 7 };
#define STOP_WAIT_MS 2000
#define EPILOG_WAIT_MS 2000
#define XMIT_WAIT_MS 1000
#define MAX_PENDING 4

static const struct vendor_interface *vendor;
static int controller = -1;                   /* owned by the library: closed only by USERIAL_CLOSE */
static int wake[2] = { -1, -1 };              /* vendor callbacks -> main: "F"/"E" + result byte */
static int reader_stop[2] = { -1, -1 };
static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_mutex_t tx_lock = PTHREAD_MUTEX_INITIALIZER;
static struct { uint16_t opcode; void *command; cmd_cback cback; } pending[MAX_PENDING];
static int npending;
static unsigned long unmatched;

static void say(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
static void say(const char *fmt, ...)
{
    char line[256];
    va_list a; va_start(a, fmt);
    int n = vsnprintf(line, sizeof line - 1, fmt, a);
    va_end(a);
    if (n < 0) return;
    if (n > (int)sizeof line - 2) n = (int)sizeof line - 2;
    line[n++] = '\n';
    if (write(2, "flip-bt-chip: ", 14) < 0 || write(2, line, (size_t)n) < 0) { /* nothing else to report to */ }
    int k = open("/dev/kmsg", O_WRONLY | O_CLOEXEC);
    if (k >= 0) { char m[280]; int l = snprintf(m, sizeof m, "flip-bt-chip: %.*s", n, line); if (l > 0 && write(k, m, (size_t)l) < 0) { /* best effort */ } close(k); }
}

static void notify(char what, int result)
{
    char msg[2] = { what, (char)(result == VND_RESULT_SUCCESS ? 0 : 1) };
    if (write(wake[1], msg, 2) != 2) say("callback notification lost (%c)", what);
}
static void fwcfg_cb(int result) { notify('F', result); }
static void epilog_cb(int result) { notify('E', result); }
static void scocfg_cb(int result) { say("sco config result %d", result); }
static void lpm_cb(int result) { say("low power mode result %d", result); }
static void audio_state_cb(int result) { say("audio state result %d", result); }

/* Buffers carry their size so xmit can check what the library hands back. */
struct block { size_t size; uint64_t align; unsigned char data[]; };
static void *buffer_alloc(int size)
{
    if (size <= 0 || size > 65536) return NULL;
    struct block *b = malloc(sizeof *b + (size_t)size);
    if (!b) return NULL;
    b->size = (size_t)size;
    return b->data;
}
static void buffer_free(void *p)
{
    if (p) free((struct block *)((unsigned char *)p - offsetof(struct block, data)));
}
static size_t buffer_size(void *p) { return ((struct block *)((unsigned char *)p - offsetof(struct block, data)))->size; }

static int write_controller(const uint8_t *b, size_t n)
{
    struct timespec start; clock_gettime(CLOCK_MONOTONIC, &start);
    while (n) {
        ssize_t w = write(controller, b, n);
        if (w > 0) { b += w; n -= (size_t)w; continue; }
        if (w < 0 && errno != EAGAIN && errno != EINTR) return -1;
        struct timespec now; clock_gettime(CLOCK_MONOTONIC, &now);
        long spent = (now.tv_sec - start.tv_sec) * 1000 + (now.tv_nsec - start.tv_nsec) / 1000000;
        if (spent >= XMIT_WAIT_MS) { errno = ETIMEDOUT; return -1; }
        struct pollfd p = { .fd = controller, .events = POLLOUT };
        poll(&p, 1, (int)(XMIT_WAIT_MS - spent));
    }
    return 0;
}

/* The library's command path (AOSP vendor.c transmit_cb): send, keep the buffer until the controller answers.
 * Returns 0 (not sent, the library keeps its buffer) or 1 (sent, this process frees it). */
static uint8_t xmit_cb(uint16_t opcode, void *buffer, cmd_cback cback)
{
    struct hc_buf *c = buffer;
    if (!c || controller < 0) return 0;
    size_t room = buffer_size(c);
    if (c->len < 3 || sizeof *c + (size_t)c->offset + c->len > room || c->len > H4_MAX - 1) { say("command 0x%04x refused: bad buffer", opcode); return 0; }
    const uint8_t *cmd = c->data + c->offset;
    if ((uint16_t)(cmd[0] | cmd[1] << 8) != opcode || (size_t)cmd[2] + 3 != c->len) { say("command 0x%04x refused: header mismatch", opcode); return 0; }
    uint8_t out[H4_MAX];
    out[0] = H4_CMD;
    memcpy(out + 1, cmd, c->len);
    size_t packet_size = 1 + (size_t)c->len;
    pthread_mutex_lock(&tx_lock);
    pthread_mutex_lock(&lock);
    if (npending == MAX_PENDING) {
        pthread_mutex_unlock(&lock);
        pthread_mutex_unlock(&tx_lock);
        say("command 0x%04x refused: %d already pending", opcode, MAX_PENDING);
        return 0;
    }
    int slot = npending++;
    pending[slot].opcode = opcode; pending[slot].command = buffer; pending[slot].cback = cback;
    pthread_mutex_unlock(&lock);
    if (write_controller(out, packet_size)) {
        say("command 0x%04x not sent: %s", opcode, strerror(errno));
        pthread_mutex_lock(&lock);
        for (int i = 0; i < npending; i++)
            if (pending[i].command == buffer) { pending[i] = pending[--npending]; break; }
        pthread_mutex_unlock(&lock);
        pthread_mutex_unlock(&tx_lock);
        return 0;
    }
    pthread_mutex_unlock(&tx_lock);
    return 1;
}

/* Matches Command Complete / Command Status to the oldest pending command with that opcode. A complete event
 * goes to the library's callback (which frees it); a status event ends the command without one, as on AOSP. */
static int controller_packet(void *ctx, const uint8_t *p, size_t len)
{
    (void)ctx;
    int complete = len >= 6 && p[0] == H4_EVT && p[1] == 0x0e;
    int status = len >= 7 && p[0] == H4_EVT && p[1] == 0x0f;
    if (!complete && !status) { unmatched++; return 0; }
    uint16_t opcode = complete ? (uint16_t)(p[4] | p[5] << 8) : (uint16_t)(p[5] | p[6] << 8);
    pthread_mutex_lock(&lock);
    int found = -1;
    for (int i = 0; i < npending; i++) if (pending[i].opcode == opcode) { found = i; break; }
    if (found < 0) { pthread_mutex_unlock(&lock); unmatched++; return 0; }
    void *command = pending[found].command;
    cmd_cback cback = pending[found].cback;
    for (int i = found; i + 1 < npending; i++) pending[i] = pending[i + 1];   /* keep the order */
    npending--;
    pthread_mutex_unlock(&lock);
    buffer_free(command);
    if (status) { if (p[3]) say("command 0x%04x status 0x%02x", opcode, p[3]); return 0; }
    if (!cback) return 0;
    /* At least a full event's room: the stock callback reads the status byte at a fixed offset whatever the
     * event's length. */
    struct hc_buf *e = buffer_alloc((int)(sizeof *e + (len - 1 > 260 ? len - 1 : 260)));
    if (!e) { say("no memory for the 0x%04x answer", opcode); return 0; }
    e->event = MSG_HC_TO_STACK_HCI_EVT; e->len = (uint16_t)(len - 1); e->offset = 0; e->layer_specific = 0;
    memcpy(e->data, p + 1, len - 1);                /* the raw event, without the H4 type byte */
    cback(e);
    return 0;
}

static struct h4_reader setup_reader;
static void *reader_main(void *arg)
{
    (void)arg;
    uint8_t in[1024];
    for (;;) {
        struct pollfd p[2] = { { .fd = controller, .events = POLLIN }, { .fd = reader_stop[0], .events = POLLIN } };
        if (poll(p, 2, -1) < 0) { if (errno == EINTR) continue; say("reader poll: %s", strerror(errno)); return NULL; }
        if (p[1].revents) return NULL;
        if (p[0].revents & (POLLERR | POLLNVAL)) { say("controller error during setup"); return NULL; }
        if (!(p[0].revents & (POLLIN | POLLHUP))) continue;
        ssize_t n = read(controller, in, sizeof in);
        if (n == 0) { say("controller closed during setup"); return NULL; }
        if (n < 0) { if (errno == EAGAIN || errno == EINTR) continue; say("controller read: %s", strerror(errno)); return NULL; }
        h4_feed(&setup_reader, in, (size_t)n, controller_packet, NULL);
    }
}

static const struct vendor_callbacks callbacks = {
    sizeof(struct vendor_callbacks), fwcfg_cb, scocfg_cb, lpm_cb, audio_state_cb,
    buffer_alloc, buffer_free, xmit_cb, epilog_cb, NULL,
};

static long env_long(const char *name, long fallback, long lo, long hi)
{
    const char *v = getenv(name);
    if (!v || !*v) return fallback;
    char *end; long n = strtol(v, &end, 10);
    return *end || n < lo || n > hi ? fallback : n;
}
static int64_t now_ms(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (int64_t)t.tv_sec * 1000 + t.tv_nsec / 1000000;
}

/* Waits for a callback byte pair or a stop signal. Returns the result (0/1), -1 timeout, -2 stop signal. */
static int wait_callback(int sigfd, char what, int64_t deadline)
{
    for (;;) {
        int64_t left = deadline - now_ms();
        if (left <= 0) return -1;
        struct pollfd p[2] = { { .fd = wake[0], .events = POLLIN }, { .fd = sigfd, .events = POLLIN } };
        if (poll(p, 2, (int)left) < 0) { if (errno == EINTR) continue; return -1; }
        if (p[1].revents & POLLIN) {
            struct signalfd_siginfo si;
            if (read(sigfd, &si, sizeof si) == sizeof si && si.ssi_signo != SIGCHLD) return -2;
        }
        if (p[0].revents & POLLIN) {
            char m[2];
            if (read(wake[0], m, 2) == 2 && m[0] == what) return m[1];
        }
    }
}

static pthread_t reader;
static int reader_running;
static int reader_start(void)
{
    if (reader_running) return 0;
    if (pipe2(reader_stop, O_CLOEXEC)) return -1;
    int error = pthread_create(&reader, NULL, reader_main, NULL);
    if (error) {
        close(reader_stop[0]);
        close(reader_stop[1]);
        errno = error;
        return -1;
    }
    reader_running = 1;
    return 0;
}

static void reader_halt(void)
{
    if (!reader_running) return;
    if (write(reader_stop[1], "x", 1) != 1) say("reader stop failed");
    pthread_join(reader, NULL);
    close(reader_stop[0]);
    close(reader_stop[1]);
    reader_running = 0;
    if (setup_reader.len) say("%zu partial bytes discarded at hand-off", setup_reader.len);
    setup_reader.len = 0;
}
static void pending_clear(void)
{
    pthread_mutex_lock(&lock);
    for (int i = 0; i < npending; i++) buffer_free(pending[i].command);
    if (npending) say("%d commands unanswered", npending);
    npending = 0;
    pthread_mutex_unlock(&lock);
}

/* FW_CFG runs on its own thread: the stock op waits for connsys and NVRAM properties without a bound, and
 * a stuck op must not stop the deadline. */
static int fwcfg_returned;
static void *fwcfg_main(void *arg)
{
    (void)arg;
    int r = vendor->op(VND_OP_FW_CFG, NULL);
    if (r) { say("FW_CFG refused (%d)", r); notify('F', VND_RESULT_FAIL); }
    __atomic_store_n(&fwcfg_returned, r ? -1 : 1, __ATOMIC_RELEASE);
    notify('R', 0);
    return NULL;
}

/* Releases the controller in the stock order. opened: USERIAL_OPEN gave a descriptor. */
static void release(int opened, int epilog, int sigfd)
{
    int on = VND_PWR_OFF;
    if (epilog) {
        /* The bridge has exited. EPILOG may send an HCI command of its own. */
        int r = reader_start() || vendor->op(VND_OP_EPILOG, NULL) ? VND_RESULT_FAIL :
                wait_callback(sigfd, 'E', now_ms() + EPILOG_WAIT_MS);
        if (r) say("epilog %s", r == -1 ? "unanswered" : r == -2 ? "interrupted" : "failed");
    }
    reader_halt();                              /* no answer may reach the library once cleanup has begun */
    vendor->cleanup();                          /* joins the library's own thread before the descriptor goes */
    pending_clear();
    if (opened) vendor->op(VND_OP_USERIAL_CLOSE, NULL);
    vendor->op(VND_OP_POWER_CTRL, &on);
}

static int stop_bridge(pid_t child, int sigfd)
{
    int status = 0;
    if (waitpid(child, &status, WNOHANG) == child) return status;
    kill(child, SIGTERM);
    int64_t deadline = now_ms() + STOP_WAIT_MS;
    while (now_ms() < deadline) {
        if (waitpid(child, &status, WNOHANG) == child) return status;
        struct pollfd p = { .fd = sigfd, .events = POLLIN };
        int64_t left = deadline - now_ms();
        if (poll(&p, 1, left > 0 ? (int)left : 0) > 0) { struct signalfd_siginfo si; if (read(sigfd, &si, sizeof si) < 0) { /* drained */ } }
    }
    say("bridge did not stop in %d ms: killed", STOP_WAIT_MS);
    kill(child, SIGKILL);
    waitpid(child, &status, 0);
    return status;
}

int bt_chip_main(int argc, char **argv, char **envp)
{
    (void)argc; (void)argv; (void)envp;
    prctl(PR_SET_NAME, "flip-bt-chip", 0, 0, 0);
    const char *library = getenv("FLIP_BT_VENDOR_LIB"); if (!library || !*library) library = "libbt-vendor.so";
    const char *bridge = getenv("FLIP_BT_BRIDGE"); if (!bridge || !*bridge) bridge = "/usr/local/sbin/stpbt-vhci";
    const char *vhci = getenv("FLIP_BT_VHCI"); if (!vhci || !*vhci) vhci = "/dev/vhci";
    long fwcfg_ms = env_long("FLIP_BT_FWCFG_MS", 20000, 1000, 120000);

    /* Signals only through the signalfd, before any thread exists so every thread inherits the mask. */
    sigset_t mask, old;
    sigemptyset(&mask);
    sigaddset(&mask, SIGTERM); sigaddset(&mask, SIGINT); sigaddset(&mask, SIGHUP); sigaddset(&mask, SIGCHLD);
    sigprocmask(SIG_BLOCK, &mask, &old);
    signal(SIGPIPE, SIG_IGN);
    int sigfd = signalfd(-1, &mask, SFD_CLOEXEC);
    if (sigfd < 0 || pipe2(wake, O_CLOEXEC)) { say("setup: %s", strerror(errno)); return EXIT_START; }

    void *handle = dlopen(library, RTLD_NOW | RTLD_LOCAL);
    if (!handle) { say("vendor library: %s", dlerror()); return EXIT_ABI; }
    vendor = dlsym(handle, "BLUETOOTH_VENDOR_LIB_INTERFACE");
    if (!vendor || vendor->size != sizeof *vendor || !vendor->init || !vendor->op || !vendor->cleanup) {
        say("vendor library: no 16-byte BLUETOOTH_VENDOR_LIB_INTERFACE"); return EXIT_ABI;
    }
    unsigned char bdaddr[6] = { 0 };            /* none known yet: the library takes the NVRAM address */
    if (vendor->init(&callbacks, bdaddr)) { say("vendor init refused"); return EXIT_START; }
    int on = VND_PWR_ON;
    if (vendor->op(VND_OP_POWER_CTRL, &on)) { say("power on refused"); release(0, 0, sigfd); return EXIT_START; }
    int fds[4] = { -1, -1, -1, -1 };
    int nfds = vendor->op(VND_OP_USERIAL_OPEN, fds);
    if (nfds != 1 || fds[0] < 0) { say("controller open refused (%d fds)", nfds); release(0, 0, sigfd); return EXIT_START; }
    controller = fds[0];
    fcntl(controller, F_SETFD, FD_CLOEXEC);     /* reaches the bridge only as its fd 3 */

    if (reader_start()) { say("reader thread failed"); release(1, 0, sigfd); return EXIT_START; }
    pthread_t op_thread;
    if (pthread_create(&op_thread, NULL, fwcfg_main, NULL)) { say("FW_CFG thread failed"); release(1, 0, sigfd); return EXIT_START; }
    pthread_detach(op_thread);
    int64_t deadline = now_ms() + fwcfg_ms;
    int r = wait_callback(sigfd, 'F', deadline);
    if (!r && !__atomic_load_n(&fwcfg_returned, __ATOMIC_ACQUIRE))
        r = wait_callback(sigfd, 'R', deadline);
    if (!r && __atomic_load_n(&fwcfg_returned, __ATOMIC_ACQUIRE) < 0) r = VND_RESULT_FAIL;
    if (r) {
        int code = r == -1 ? EXIT_TIMEOUT : r == -2 ? EXIT_STOPPED : EXIT_FWCFG;
        say("firmware configuration %s", r == -1 ? "timed out" : r == -2 ? "stopped" : "failed");
        if (!__atomic_load_n(&fwcfg_returned, __ATOMIC_ACQUIRE)) {
            say("FW_CFG still inside the vendor library: releasing the controller by exiting");
            _exit(code);
        }
        release(1, 0, sigfd);
        return code;
    }
    reader_halt();                              /* from here on the bridge is the only reader */
    if (unmatched) say("%lu unrelated packets during setup", unmatched);
    pending_clear();
    say("controller configured");

    pid_t child = fork();
    if (child < 0) { say("fork: %s", strerror(errno)); release(1, 1, sigfd); return EXIT_BRIDGE; }
    if (child == 0) {
        sigprocmask(SIG_SETMASK, &old, NULL);
        signal(SIGPIPE, SIG_DFL);
        if (controller == 3) fcntl(3, F_SETFD, 0);
        else if (dup2(controller, 3) != 3) _exit(126);
        char *args[] = { (char *)bridge, (char *)"fd:3", (char *)vhci, NULL };
        execv(bridge, args);
        _exit(127);
    }
    say("bridge %d started", (int)child);
    int code = 0, status = 0;
    for (;;) {
        struct signalfd_siginfo si;
        ssize_t n = read(sigfd, &si, sizeof si);
        if (n != sizeof si) { if (n < 0 && errno == EINTR) continue; say("signal read failed"); code = EXIT_BRIDGE; break; }
        if (si.ssi_signo == SIGCHLD) {
            if (waitpid(child, &status, WNOHANG) == child) {
                say("bridge exited (%s %d)", WIFEXITED(status) ? "status" : "signal", WIFEXITED(status) ? WEXITSTATUS(status) : WTERMSIG(status));
                code = EXIT_BRIDGE; child = 0;
                break;
            }
            continue;
        }
        break;                                  /* SIGTERM, SIGINT, SIGHUP: orderly stop */
    }
    if (child) stop_bridge(child, sigfd);
    release(1, 1, sigfd);
    say("stopped");
    return code;
}

#ifdef FLIP_BT_HOST_TEST
int main(int argc, char **argv) { return bt_chip_main(argc, argv, NULL); }
#else
#include "flip-bionic-entry.h"
FLIP_BIONIC_ENTRY(bt_chip_main)
#endif
