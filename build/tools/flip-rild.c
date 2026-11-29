/* Debian control socket backed by the phone's actual MediaTek RIL.
 * Compiled for stock ARM32 bionic; no Android framework or Android OS boot.
 * RIL tokens begin with a real serial integer, as required by MTK's dispatcher.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <pthread.h>
#include <stdbool.h>
#include <signal.h>
#include <stddef.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

struct ril_env {
    void (*complete)(void *, int, void *, size_t);
    void (*unsolicited)(int, const void *, size_t, int);
    void (*timer)(void (*)(void *), void *, const struct timeval *);
    void (*ack)(void *);
};
struct ril_functions {
    int version;
    void (*request)(int, void *, size_t, void *, int);
    int (*state)(int);
    int (*supports)(int);
    void (*cancel)(void *);
    const char *(*version_string)(void);
    void (*connection)(int,int);
};
_Static_assert(offsetof(struct ril_functions,connection)==6*sizeof(void *),"MTK seventh connection callback");
enum { COMMAND, STATUS, BOOT, SMS_ACK, CALLS, SMS_SEND, DATA_SETUP, DATA_LIST, CALL_APPROVE, SHUTDOWN_STEP, DEVICE_POLICY, DATA_REGISTRATION, STK_REPLY, SIM_CODE, SIM_APP, DTMF, SIM_READ, RADIO_POWER, OPERATOR_POLL, CALLBACK_EXIT, SUPP_SERVICE };
enum { REFRESH_OPERATOR = 8192 };
struct sms_result { int reference; char *ack_pdu; int error_code; };
struct data_result {
    int status, retry, cid, active;
    char *type, *interface, *addresses, *dns, *gateways, *pcscf;
    int mtu;
};
#ifndef FLIP_RILD_HOST_TEST
_Static_assert(sizeof(struct data_result) == 44, "stock ARM32 data-call ABI");
_Static_assert(sizeof(struct sms_result) == 12, "stock ARM32 SMS result ABI");
#endif
#include "rild-ecc.h"
#include "rild-sim-app.h"
struct request {
    int serial, kind, fd, completed, error;
    struct ecc_dial dial; struct ecc_request_data emergency;
    int integers[2];
    unsigned long long generation;
    union {
        int call_approval[4];
        int radio_power[3];
    };
    char command[1024], prefix[64];
    char *arguments[2];
};
_Static_assert(offsetof(struct request, serial) == 0, "MTK token serial at offset 0");
_Static_assert(sizeof(((struct request *)0)->prefix)>=SIM_AID_CAP,"SIM AID storage");
#include "rild-sim-read.h"
static struct {
    struct request request;
    struct sim_io_request io;
    char aid[SIM_AID_CAP];
    bool waiting;
} sim_reader = { .request = { .completed = 1 } };
static const struct ril_functions *ril;

static void request_radio_power(struct request *request, bool enabled, bool emergency)
{
    /* Stock RtcRadioController reads all three integers: power, forEcc, preEcc.
     * RadioImpl::setRadioPower_1_5 sends {1,1,1} for an emergency call (RadioOnHelper). */
    request->radio_power[0] = enabled;
    request->radio_power[1] = request->radio_power[2] = emergency;
    ril->request(23, request->radio_power, sizeof request->radio_power, request, 0);
}
static pthread_mutex_t mutex = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t completed;
static int wakeup[2] = {-1, -1};
static unsigned refresh = 15, next_serial = 10000;
static int sim = -1, strength = 99;
/* Distinguishes replies across SIM changes and backend restarts in this boot. */
static unsigned long long sim_generation; /* guarded by mutex */
/* This backend's lifetime token: 16 hex digits drawn from /dev/urandom when it starts (backend_instance_init); without a
 * random device, derived from the time and pid (still different per run). Call identities begin with it
 * (rild-callctl.h) and every spool name carries it (save_incoming), so two backends' names differ (a random one can
 * repeat with chance 2^-64; one derived from the time cannot be relied on). It says nothing about the SIM. Written
 * once before any thread starts. */
static char backend_instance[17];
static int network_registration[3] = {-1, -1, -1};
static int network_technology[3] = {7, 0, 0};
static char socket_path[108] = "/run/flip-modem.sock";
static char status_path[128], event_path[128], calls_path[128];
static int calls_active;
static bool emergency_dial_pending;  /* guarded by mutex */
/* Guarded by mutex: a dispatched emergency call is up until a call list requested after it shows no call;
 * a listed call whose number is an emergency number counts too (airplane mode is refused during either). */
static bool emergency_call_up, emergency_call_listed;
static int emergency_after_serial, calls_reply_serial;
static int framework_connected;
static int shutting_down, shutdown_complete, shutdown_result, ims_deregistered;
static void cb_network_state(int registered);
static void clir_network_state(int registered);
static void cb_config_changed(void);
static const char *cb_channel_path(void);
static void cb_modem_ready(void);

#ifdef FLIP_RILD_HOST_TEST
enum { SHUTDOWN_MS = 1200, DEREGISTER_MS = 500, RADIO_OFF_MS = 200, BOOT_READY_MS = 600 };
#else
enum { SHUTDOWN_MS = 12000, DEREGISTER_MS = 5000, RADIO_OFF_MS = 2000, BOOT_READY_MS = 12000 };
#endif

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

#include "flip-write-all.h"

/* Called under mutex. Write atomically so the keypad status bar never sees a
 * half-written snapshot. Only this backend's PID is published. */
#include "rild-signal.h"

static void publish(void)
{
    int registration = -1, technology = -1;
    if (sim == 1) {
        for (unsigned i = 0; i < 3; i++) {
            int state = network_registration[i];
            if (state == 1 || state == 5) {
                registration = state; technology = network_technology[i]; break;
            }
            if (state == 2) registration = 2;
            else if (registration != 2 && registration < 0 && state >= 0) registration = state;
        }
    }
    cb_network_state(registration==1 || registration==5);
    clir_network_state(registration==1 || registration==5);
    signal_rat=technology;
    signal_bars=registration==1 || registration==5 ? signal_level_for(technology):0;
    /* Every registration query and signal report lands here, mostly with nothing changed. An unchanged snapshot
     * is not rewritten: each rewrite is three directory events in /run that wake every watcher there (the GUI
     * while the screens are dark). It is rewritten when the published file is gone or is not ours. */
    static char published[96];
    static dev_t published_device;
    static ino_t published_inode;
    char line[96];
    snprintf(line, sizeof line, "%ld %d %d %d %d %d\n", (long)getpid(), sim, registration, technology, strength,signal_bars);
    struct stat current;
    if (!strcmp(line, published) && !stat(status_path, &current) &&
        current.st_dev == published_device && current.st_ino == published_inode) return;
    char temporary[144];
    snprintf(temporary, sizeof temporary, "%s.tmp", status_path);
    FILE *f = fopen(temporary, "w");
    if (!f) return;
    int written = fputs(line, f) >= 0;
    struct stat file;
    if (fstat(fileno(f), &file)) written = 0;
    if (fclose(f) || !written || rename(temporary, status_path)) { unlink(temporary); published[0] = 0; return; }
    snprintf(published, sizeof published, "%s", line);
    published_device = file.st_dev; published_inode = file.st_ino;
}

#include "flip-journal.h"
/* The radio event journal: bounded, rotated, 0640 radio's (flip-journal.h). */
static void event(const char *line) { (void)flip_journal_append(event_path, line); }

#include "rild-dial-guard.h"
#include "rild-ecbm.h"
#include "rild-scbm.h"
#include "rild-ussd.h"
#include "rild-ss.h"
static void wake_backend(void)
{
    if (wakeup[1] >= 0) {
        const char byte = 1;
        while (write(wakeup[1], &byte, 1) < 0 && errno == EINTR) {}
    }
}

#include "rild-boot-milestone.h"

static void ims_deregistration_done(void)
{
    pthread_mutex_lock(&mutex);
    ims_deregistered = 1;
    bm_clear_ims_locked();
    pthread_cond_broadcast(&completed);
    pthread_mutex_unlock(&mutex);
    event("+FLIPIMS: deregistration complete");
}

static void carrier_restore_sim_locked(int previous, int state);
static void radio_line(const char *line)
{
    const char *value = strchr(line, ':');
    if (!value) return;
    value++;
    while (*value == ' ') value++;
    if (!strncmp(line, "+CPIN:", 6)) {
        int state = !strcmp(value, "READY") ? 1 : strstr(value, "PIN") || strstr(value, "PUK") ? 2 : -1;
        int prev_sim = sim;
        if (sim != state) sim_generation++;
        sim = state;
        if (sim != 1) {strength=99;signal_reset();for (unsigned i = 0; i < 3; i++) network_registration[i] = -1;}
        bm_on_sim_state_locked(prev_sim, state);
        carrier_restore_sim_locked(prev_sim, state);
    } else if (!strncmp(line, "+CEREG:", 7) || !strncmp(line, "+CGREG:", 7) || !strncmp(line, "+CREG:", 6)) {
        unsigned domain = !strncmp(line, "+CEREG:", 7) ? 0 : !strncmp(line, "+CGREG:", 7) ? 1 : 2;
        char *end;
        long first = strtol(value, &end, 10);
        if (end == value) return;
        if (*end == ',') {
            const char *second = end + 1;
            while (*second == ' ') second++;
            if (*second >= '0' && *second <= '9') first = strtol(second, &end, 10);
        }
        if (first >= 0 && first <= 5) network_registration[domain] = (int)first;
        /* Stock polls data registration on every change; it carries the serving
         * MCC for network time as well as the boost channel. */
        if (domain==0 && (first==1 || first==5))
            __atomic_store_n(&signal_request_dirty,1,__ATOMIC_RELAXED);
        // LAC/TAC and cell are the first two quoted fields. CGREG may have
        // a later quoted RAC; the final quote does not identify the RAT.
        int parsed_rat = -1;
        const char *cell = strchr(value, '"');
        for (unsigned i = 0; cell && i < 3; i++) cell = strchr(cell + 1, '"');
        if (cell && cell[1] == ',') {
            long rat = strtol(cell + 2, &end, 10);
            if (end != cell + 2 && rat >= 0 && rat <= 20) {
                parsed_rat = (int)rat;
                network_technology[domain] = parsed_rat;
            }
        }
        if (domain == 0) bm_on_cereg_locked((int)first, parsed_rat);
    } else if (!strncmp(line, "+CSQ:", 5) || !strncmp(line, "+ECSQ:", 6)) {
        long rssi = strtol(value, NULL, 10);
        strength = rssi >= 0 && rssi <= 31 ? (int)rssi : 99;
    }
    publish();
}

static void request_refresh(unsigned flags)
{
    pthread_mutex_lock(&mutex);
    refresh |= flags;
    pthread_cond_broadcast(&completed);
    pthread_mutex_unlock(&mutex);
    wake_backend();
}

#ifdef FLIP_RILD_HOST_TEST
/* the host harness's stand-in for a running hook: it "ends" when FLIP_TEST_CB_GATE is removed */
struct hook_child {pid_t pid;void (*done)(int);};
static void *reap_audio_hook(void *argument)
{
    struct hook_child *child=argument;
    const char *gate=getenv("FLIP_TEST_CB_GATE");
    while (gate && access(gate,F_OK)==0) usleep(1000);
    void (*done)(int)=child->done;free(child);
    if (done) done(0);
    return NULL;
}
static void (*fake_restore_done)(int);     /* the held restore child; AT+TESTRESTOREDONE=N ends it */
#endif
/* The hooks run in flip-hookd (build/tools/flip-hookd.c), not here: they write the person's stores and the clock,
 * and this process is to run as stock's radio user. One request per connection: the program and its arguments,
 * NUL-separated; the reply is its wait status, which DONE gets as waitpid's used to. */
#ifndef FLIP_RILD_HOST_TEST
struct hook_request {int fd;void (*done)(int);};
static void *hook_reply(void *argument)
{
    struct hook_request *request=argument;int status=-1;
    ssize_t n;
    while ((n=recv(request->fd,&status,sizeof status,0))<0 && errno==EINTR) {}
    if (n!=(ssize_t)sizeof status) status=-1;
    close(request->fd);
    void (*done)(int)=request->done;free(request);
    if (done) done(status);
    return NULL;
}
/* The request sent: the connection its reply comes on, or -1 (said in the journal). */
static int hook_send(char *const arguments[])
{
    char message[1024];size_t length=0;
    for (size_t i=0;arguments[i];i++) {
        size_t n=strlen(arguments[i])+1;
        if (length+n>sizeof message) {event("ERROR hook request too long");return -1;}
        memcpy(message+length,arguments[i],n);length+=n;
    }
    struct sockaddr_un address={.sun_family=AF_UNIX,.sun_path="/run/flip-hookd.sock"};
    int fd=socket(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC,0);
    if (fd<0||connect(fd,(struct sockaddr *)&address,sizeof address)||send(fd,message,length,MSG_NOSIGNAL)!=(ssize_t)length) {
        if (fd>=0) close(fd);
        char line[160];snprintf(line,sizeof line,"ERROR hook runner unavailable for %s",arguments[0]);event(line);
        return -1;
    }
    return fd;
}
/* A hook that must have finished before the caller goes on (the emergency path's saved choice): its wait status. */
static int hook_run(char *const arguments[])
{
    int fd=hook_send(arguments),status=-1;
    if (fd<0) return -1;
    ssize_t n;
    while ((n=recv(fd,&status,sizeof status,0))<0 && errno==EINTR) {}
    close(fd);
    return n==(ssize_t)sizeof status ? status:-1;
}
#endif
static int spawn_arguments_done(char *const arguments[],void (*done)(int))
{
    const char *path=arguments[0];
#ifndef FLIP_RILD_HOST_TEST
    (void)path;
    int fd=hook_send(arguments);
    if (fd<0) return 0;
    struct hook_request *request=calloc(1,sizeof *request);
    pthread_t thread;
    if (request) {request->fd=fd;request->done=done;}
    if (!request||pthread_create(&thread,NULL,hook_reply,request)) {
        /* no thread to wait in: wait here (the hook still runs; DONE still hears how it ended) */
        if (request) hook_reply(request); else close(fd);
        return 1;
    }
    pthread_detach(thread);
    return 1;
#else
    if (done && strstr(path,"flip-radio-restore")) {
        pthread_mutex_lock(&mutex);int busy=fake_restore_done!=NULL;if(!busy)fake_restore_done=done;pthread_mutex_unlock(&mutex);
        event(busy?"TEST restore overlap":"TEST restore started");
        return !busy;
    }
    if (done && getenv("FLIP_TEST_CB_GATE")) {
        struct hook_child *child=calloc(1,sizeof *child);if (!child) return 0;
        child->done=done;pthread_t worker;event("TEST alert processor started");
        if (!pthread_create(&worker,NULL,reap_audio_hook,child)) {pthread_detach(worker);return 1;}
        free(child);return 0;
    }
    if (!strcmp(path, "/usr/local/sbin/flip-call-event")) event("TEST call owner run");   /* harnesses run it */
    return 1;
#endif
}
static int spawn_hook_done(const char *path,void (*done)(int))
{
    char *arguments[] = {(char *)path, NULL};
    return spawn_arguments_done(arguments,done);
}
static void spawn_hook(const char *path) {(void)spawn_hook_done(path,NULL);}
static void spawn_arguments(char *const arguments[]) {(void)spawn_arguments_done(arguments,NULL);}

#include "rild-dtmf.h"
#include "rild-callctl.h"
#include "rild-carrier-restore.h"
#include "rild-nitz.h"
#include "rild-sar.h"
#include "rild-data-reconcile.h"
#include "rild-data-retry.h"

static void publish_calls(void *data, size_t size)
{
    char snapshot[1024] = ""; size_t used = 0;
    int offhook=0, setup=0;
    unsigned connected = 0;
    struct { int index, state; bool ims, unknown, emergency; char number[64]; } listed[16]; unsigned count = 0;  /* per snapshot line */
    char **lines = data;
    bool emergency = false;
    if (data && size % sizeof(char *) == 0) {
        for (size_t i = 0; i < size / sizeof(char *); i++) {
            int index, direction, state, mode, multiparty;
            const char *line = lines[i];
            if (!line || sscanf(line, "+CLCC: %d,%d,%d,%d,%d", &index, &direction, &state, &mode, &multiparty) != 5 ||
                index < 1 || index > 32 || direction < 0 || direction > 1 || state < 0 || state > 5) continue;
            char number[64] = "";
            const char *start = strchr(line, '"');
            if (start) {
                start++;
                size_t n = strspn(start, "+0123456789*#");
                if (n < sizeof number && start[n] == '"') memcpy(number, start, n);
            }
            bool ims, unknown;
            state = call_state(index, state, mode, number, &ims, &unknown);       /* rild-callctl.h: IMS hold state */
            if (state<4) offhook=1;
            if (state==2 || state==3) setup=1;
            if (state==0) connected |= 1u << (index-1);
            bool this_emergency = false;
            if (number[0]) { ecc_refresh_extras(); this_emergency = ecc_match(&ecc_numbers, number, sim != 0, NULL) != 0; }
            emergency |= this_emergency;
            if (used < sizeof snapshot - 128 && count < sizeof listed / sizeof listed[0]) {
                used += (size_t)snprintf(snapshot + used, sizeof snapshot - used,
                    "+FLIPCALL: %d,%d,%d,\"%s\"\n", state, direction, index, number);
                listed[count].index = index; listed[count].state = state;
                listed[count].ims = ims; listed[count].unknown = unknown; listed[count].emergency = this_emergency;
                memcpy(listed[count].number, number, sizeof number); count++;
            }
        }
    }
    if (!used) snprintf(snapshot, sizeof snapshot, "+FLIPCALL: idle\n");
    emergency_call_listed = emergency;
    if (!used && calls_reply_serial - emergency_after_serial >= 0) emergency_call_up = false;
    dtmf_active_calls = connected;
    if (dtmf_index && !dtmf_connected()) dtmf_due=milliseconds();
    int was_active = __atomic_exchange_n(&calls_active, used != 0, __ATOMIC_RELAXED);
    if (was_active != (used != 0)) ecbm_timer_locked(1);   /* stock: stopped during a call, started again after */
    sar_offhook=offhook;
    /* No call in setup: the tone can never outlive the call it was raised for. */
    int ringback_cleared = !setup && ringback_changed(0, 0);
    static char previous[1024];
    if (!strcmp(previous, snapshot)) {                     /* the same calls in the same states; what is known may differ */
        for (unsigned i = 0; i < count; i++) { live_call[listed[i].index].ims = listed[i].ims; live_call[listed[i].index].unknown = listed[i].unknown; }
        if (ringback_cleared) spawn_hook("/usr/local/sbin/flip-call-event");
        return;
    }
    snprintf(previous, sizeof previous, "%s", snapshot);
    char temporary[144]; snprintf(temporary, sizeof temporary, "%s.tmp", calls_path);
    /* The snapshot names the callers: root's consumers only, whatever the umask. */
    /* 0640, radio's: read by root's consumers and the GUI, the dialer (group radio; privileges.md, The GUI) */
    int snapshot_fd = open(temporary, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC | O_NOFOLLOW, 0640);
    FILE *f = snapshot_fd >= 0 && !fchmod(snapshot_fd, 0640) ? fdopen(snapshot_fd, "w") : NULL;
    if (!f && snapshot_fd >= 0) close(snapshot_fd);
    if (f) {
        fprintf(f, "%ld\n%s", (long)getpid(), snapshot);
        if (!fclose(f)) rename(temporary, calls_path);
    }
    /* Every call line is preceded by "+FLIPCALLID: <index>,<identity>" (rild-callctl.h): a call keeps its identity
     * while it is listed, a new one gets a fresh one. Both are journal records like any other event. */
    __typeof__(live_call) next; memset(next, 0, sizeof next);
    char *cursor = snapshot;
    for (unsigned i = 0; *cursor; i++) {
        char *end = strchr(cursor, '\n'); if (!end) break;
        *end = 0;
        if (i < count) {
            int x = listed[i].index;
            bool fresh = call_fresh(x, listed[i].number);
            if (fresh) call_identity_new(next[x].identity, sizeof next[x].identity);
            else snprintf(next[x].identity, sizeof next[x].identity, "%s", live_call[x].identity);
            snprintf(next[x].number, sizeof next[x].number, "%s", listed[i].number[0] || fresh ? listed[i].number : live_call[x].number);
            next[x].state = listed[i].state; next[x].ims = listed[i].ims; next[x].unknown = listed[i].unknown;
            /* An emergency call is said before its records: the call log leaves it out unless the carrier allows it
             * (stock CallLogManager, allow_emergency_numbers_in_call_log_bool; call_store.py). */
            char named[80];
            if (listed[i].emergency) { snprintf(named, sizeof named, "+FLIPCALLECC: %d", x); event(named); }
            snprintf(named, sizeof named, "+FLIPCALLID: %d,%s", x, next[x].identity);
            event(named);
        }
        event(cursor);
        *end = '\n'; cursor = end + 1;
    }
    memcpy(live_call, next, sizeof live_call);
    carrier_restore_calls_locked();
    spawn_hook("/usr/local/sbin/flip-call-event");
}

static void json_string(int fd, const char *value)
{
    flip_write_all(fd, "\"", 1);
    if (value) {
        for (size_t i = 0; value[i] && i < 2048; i++) {
            unsigned char c = (unsigned char)value[i];
            if (c == '"' || c == '\\') flip_write_all(fd, "\\", 1);
            if (c < 32) {
                char escape[8]; snprintf(escape, sizeof escape, "\\u%04x", c);
                flip_write_all(fd, escape, strlen(escape));
            } else flip_write_all(fd, &c, 1);
        }
    }
    flip_write_all(fd, "\"", 1);
}

static void data_json(int fd, const struct data_result *d)
{
    char numbers[160];
    snprintf(numbers, sizeof numbers, "{\"status\":%d,\"retry\":%d,\"cid\":%d,\"active\":%d,\"mtu\":%d",
             d->status, d->retry, d->cid, d->active, d->mtu);
    flip_write_all(fd, numbers, strlen(numbers));
    const char *keys[] = {"type", "interface", "addresses", "dns", "gateways", "pcscf"};
    const char *values[] = {d->type, d->interface, d->addresses, d->dns, d->gateways, d->pcscf};
    for (unsigned i = 0; i < 6; i++) {
        flip_write_all(fd, ",", 1); json_string(fd, keys[i]); flip_write_all(fd, ":", 1); json_string(fd, values[i]);
    }
    flip_write_all(fd, "}", 1);
}

#include "rild-device-state.h"

/* The acknowledgement of "network state changed" (unsolicited 1002). Stock's ServiceStateTracker answers each one
 * with its poll, which includes RIL_REQUEST_OPERATOR (22), and the vendor library waits for exactly that request:
 * RmcNetworkRealTimeRequestHandler::onHandleRequest sets its notify flag and advances its counter after
 * requestOperator (libmtk-ril.so 0x21ac54), and until the counter has moved
 * RmcNetworkHandler::onHandleRetryNotifySystem sends the same notification again every 3 s (0x20c994, the
 * 3,000,000,000 ns it re-arms). Without this request the adapter would poll the modem every 3 s for as long as
 * the radio is on (measured on the phone: 20 polls a minute since boot). The reply is not used: the
 * operator's name and code come from the SIM and the registration. */
static void operator_poll(void)
{
    struct request *r = calloc(1, sizeof *r);
    if (!r) return;                          /* not acknowledged: the library asks again in 3 s */
    r->kind = OPERATOR_POLL; r->fd = -1; r->serial = (int)__atomic_fetch_add(&next_serial, 1, __ATOMIC_RELAXED);
    ril->request(22, NULL, 0, r, 0);
}

static void response(void *token, int error, void *data, size_t size)
{
    struct request *r = token;
    if (!r) return;
    const int kind = r->kind;
    pthread_mutex_lock(&mutex);
    if (r->kind == DATA_REGISTRATION) {
        dr_info info;
        if (!error && dr_parse(data,size,&info)) error=2;
        if (!error) {int earfcn=dr_serving_earfcn(data,size);signal_earfcn=earfcn<0 ? INT_MAX:earfcn;publish();}
        if (!error && info.cell_type==DR_TYPE_LTE && (info.reg_state==1 || info.reg_state==5)) nitz_country(info.mcc);
        bm_on_data_registration_locked(error, error ? NULL : &info, r->generation);
        device_response(r,error);
    } else if (r->kind == DEVICE_POLICY) device_response(r,error);
    else if (r->kind == SMS_SEND) {
        if (!error && data && size >= sizeof(struct sms_result)) {
            const struct sms_result *result = data;
            if (result->reference >= 0 && result->reference <= 255) {
                char reply[64]; snprintf(reply, sizeof reply, "+CMGS: %d\nOK\n", result->reference);
                flip_write_all(r->fd, reply, strlen(reply));
            } else error = 2;
        } else if (!error) error = 2;
        if (error) { char reply[64]; snprintf(reply, sizeof reply, "ERROR SMS RIL %d\n", error); flip_write_all(r->fd, reply, strlen(reply)); }
    } else if (r->kind == DATA_SETUP || r->kind == DATA_LIST) {
        if (!error && (size % sizeof(struct data_result) || (size && !data) ||
                       (r->kind == DATA_SETUP && size != sizeof(struct data_result)))) error = 2;
        if (!error) {
            sar_data(data,size,r->kind==DATA_LIST);
            const struct data_result *results = data;
            flip_write_all(r->fd, "[", 1);
            for (size_t i = 0; i < size / sizeof *results; i++) {
                if (i) flip_write_all(r->fd, ",", 1);
                data_json(r->fd, &results[i]);
            }
            flip_write_all(r->fd, "]\n", 2);
            if (r->kind == DATA_SETUP && results[0].status) error = results[0].status;
        }
        if (error) { char reply[64]; snprintf(reply, sizeof reply, "ERROR data connection %d\n", error); flip_write_all(r->fd, reply, strlen(reply)); }
        else flip_write_all(r->fd, "OK\n", 3);
    } else if (r->kind == COMMAND || r->kind == STATUS || r->kind == CALLS) {
        if (!error && data && size % sizeof(char *) == 0) {
            char **lines = data;
            for (size_t i = 0; i < size / sizeof(char *); i++) {
                if (!lines[i]) continue;
                radio_line(lines[i]);
                if (r->fd >= 0 && (flip_write_all(r->fd, lines[i], strlen(lines[i])) || flip_write_all(r->fd, "\n", 1))) {
                    r->fd = -1; /* The serving thread owns and closes this FD. */
                }
            }
        }
        if (r->fd >= 0) {
            char final[64];
            if (error) snprintf(final, sizeof final, "ERROR RIL %d\n", error);
            else snprintf(final, sizeof final, "OK\n");
            flip_write_all(r->fd, final, strlen(final));
        }
        /* Two call polls can be in flight (the fallback poll and an indication's refresh) and their replies can
         * come in either order; a reply older than the list already published describes an older state (it would
         * unpublish a call that exists, or bring back one that ended), so only a newer one is applied. */
        if (r->kind == CALLS && !error && (!calls_reply_serial || r->serial - calls_reply_serial > 0)) {
            calls_reply_serial = r->serial; publish_calls(data, size);
        }
    } else if (r->kind == SIM_APP) {
        if (!error && (r != &sim_reader.request || sim_reader.waiting) &&
            sim_application_aid(data,size,r->prefix,&r->integers[0],&r->integers[1])) error=43;
    } else if (r->kind == SIM_READ) {
        if (!error && sim_reader.waiting && !sim_io_response(r,data,size)) error=2;
    } else if (r->kind == SIM_CODE) {
        /* int[1]: attempts left (2, 3, 6, 43) or the lock state (42). Never a string array. */
        if (data && size >= sizeof(int)) memcpy(&r->integers[1], data, sizeof(int));
    } else if (r->kind == CALL_APPROVE) {
        event(error ? "ERROR incoming call approval failed" : "+FLIPINCOMING: approved");
    } else if (r->kind == SUPP_SERVICE) {
        error = ss_response_locked(r, r->integers[0], error, data, size);
    } else if (r->kind == CALLBACK_EXIT) {
        if (error) event("ERROR callback mode exit refused");   /* stock asks once; the modem may still end it */
    } else if (r->kind == STK_REPLY) {
        if (error) event("ERROR SIM toolkit reply rejected");
    } else if (r->kind == SMS_ACK) {
        if (error) event("ERROR incoming SMS acknowledgement failed");
    } else if (r->kind == BOOT && r->integers[1] == 1 && !error && data && size >= sizeof(int)) {
        int card_state;
        memcpy(&card_state, data, sizeof card_state);
        if (card_state == 0) {
            if (sim != 0) sim_generation++;
            sim = 0; strength = 99;signal_reset();
            for (unsigned i = 0; i < 3; i++) network_registration[i] = -1;
            bm_clear_all_locked();
            publish();
        }
    }
    if (r == &sim_reader.request && !sim_reader.waiting) memset(sim_reader.aid,0,sizeof sim_reader.aid);
    r->error = error;
    r->completed = 1;
    pthread_cond_broadcast(&completed);
    pthread_mutex_unlock(&mutex);
    if (kind == SHUTDOWN_STEP) {
        char line[96]; snprintf(line, sizeof line, "+FLIPRADIO: shutdown step %d completed error=%d", r->integers[1], error);
        event(line);
    }
    if (kind == CALL_APPROVE && !error) request_refresh(16);
    if (kind==CALLS || kind==DATA_SETUP || kind==DATA_LIST) request_refresh(1024);
    if (kind==DTMF) request_refresh(0);
    if (__atomic_exchange_n(&signal_request_dirty,0,__ATOMIC_RELAXED)) request_refresh(512);
    if (kind == DEVICE_POLICY || kind==DATA_REGISTRATION) request_refresh(64);
    if (kind == SMS_ACK || kind == CALL_APPROVE || kind == DEVICE_POLICY || kind==DATA_REGISTRATION || kind == STK_REPLY ||
        kind == OPERATOR_POLL || kind == CALLBACK_EXIT) free(r);
}

#include "rild-stk.h"

/* This backend's receipts, numbered once each (save_incoming): with its token in the name a spool name is never used
 * twice by one backend, whatever the clock says, also after the store consumed an earlier file of the same
 * millisecond (link's no-overwrite only guards a name that still exists). Never wraps: the last value is refused (the
 * PDU is then not saved and is NACKed, as any save failure), so a number is never handed out twice. */
static unsigned long long admission_sequence;
#ifdef FLIP_RILD_HOST_TEST
/* the harness starts the numbering near its end to show the last value is refused, never wrapped */
__attribute__((constructor)) static void admission_seed(void)
{
    const char *start = getenv("FLIP_TEST_ADMISSION_START");
    if (start) admission_sequence = strtoull(start, NULL, 10);
}
#endif

static int admission_next(unsigned long long *out)
{
    unsigned long long current = __atomic_load_n(&admission_sequence, __ATOMIC_RELAXED);
    do {
        if (current == ~0ULL) return 0;
    } while (!__atomic_compare_exchange_n(&admission_sequence, &current, current + 1, 0, __ATOMIC_RELAXED,
                                          __ATOMIC_RELAXED));
    *out = current;
    return 1;
}

/* A PDU as the spool holds it: an even number (2..8192) of hex digits. */
static int spool_pdu_valid(const char *pdu, size_t length)
{
    if (!length || length % 2 || length > 8192) return 0;
    for (size_t i = 0; i < length; i++)
        if (!((pdu[i] >= '0' && pdu[i] <= '9') || (pdu[i] >= 'A' && pdu[i] <= 'F') ||
              (pdu[i] >= 'a' && pdu[i] <= 'f'))) return 0;
    return 1;
}

/* Gives the complete temporary NAME in the spool DIR its spool name, "<time>-<ms>-n<admission>.r<token>.pdu"
 * (message_store.py SPOOL_ENTRY), by an atomic no-overwrite link, and removes the temporary name. 1 when published
 * (the caller syncs the directory), 0 when not (the temporary is left to the caller). */
static int spool_publish(int dir, const char *name)
{
    char path[160];
    for (unsigned attempt = 0; attempt < 100; attempt++) {
        /* a taken name (only another backend's: a token drawn without a random device) takes the next number */
        unsigned long long admission;
        if (!admission_next(&admission)) return 0;
        if (snprintf(path, sizeof path, "%ld-%lld-n%llu.r%s.pdu", (long)time(NULL), milliseconds(), admission,
                     backend_instance) >= (int)sizeof path) return 0;
        /* An inbox refresh can never consume an empty/partial file while its producer is still writing it. */
        if (linkat(dir, name, dir, path, 0)) {
            if (errno == EEXIST) continue;
            return 0;
        }
        unlinkat(dir, name, 0);
        return 1;
    }
    return 0;
}

static int save_incoming(const void *data, size_t size)
{
    const char *pdu = data;
    if (!pdu || size < 2 || size > 8192) return 0;
    size_t length = strnlen(pdu, size);
    if (!spool_pdu_valid(pdu, length)) return 0;
    const char *directory = memory_directory();
    mkdir("/var/lib/flip", 0700);
    if (mkdir(directory, 0700) && errno != EEXIST) return 0;
    char temporary[512];
    if (snprintf(temporary, sizeof temporary, "%s/.incoming-XXXXXX", directory) >= (int)sizeof temporary) return 0;
    int dir = open(directory, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (dir < 0) return 0;
    int fd = mkostemp(temporary, O_CLOEXEC);
    if (fd < 0) { close(dir); return 0; }
    int durable = !flip_write_all(fd, pdu, length) && !flip_write_all(fd, "\n", 1) && !fsync(fd);
    close(fd);
    const char *name = strrchr(temporary, '/') + 1;
    int ok = durable && spool_publish(dir, name) && !fsync(dir);
    if (!ok) unlinkat(dir, name, 0);           /* nothing when it was published: the name is gone already */
    close(dir);
    return ok;
}

/* Unfinished receipts: a crash or power cut inside save_incoming leaves its ".incoming-XXXXXX" temporary, which the
 * store never reads (message_store.SPOOL_ENTRY). None of them was acknowledged (the 1003/1004 handler acknowledges only
 * after save_incoming returned success, and that is after the directory sync), so the network delivers each again.
 * One that holds the whole PDU line was fsynced before its name was linked: the receipt was durable, only its name was
 * not (seen on the phone: a reset between the link and the directory sync, and the network had not delivered the
 * text again 28 minutes later). As stock shows a text whose raw row was committed before a crash, it is published
 * under a spool name and stored, and the network's copy is folded by the store's duplicate rule (inbound-dedup/
 * STOCK-RULE.md). Anything else of that name (empty, cut short, not a PDU) is removed. Runs once at start
 * (backend_main), under the "<socket>.lock" that admits one adapter and before the vendor RIL is initialised, so no
 * receipt of this adapter is in flight and no other producer exists. Only regular files of exactly mkostemp's name
 * ([A-Za-z0-9]{6}), seen and opened without following a link, published or removed by name in the spool's descriptor
 * (no recursion): a link or directory of that name is not this adapter's and is left. The memory probe's
 * ".memory-check-XXXXXX" (rild-sms-memory.h) is left the same way by a crash: it never holds a PDU, and its worker
 * starts only after the RIL does, so it is removed here. The store is asked to take what was published once the radio
 * has asked for SMS framework readiness (flip-hookd may not be listening this early). */
static unsigned incoming_recovered;

static int incoming_complete(int dir, const char *name)
{
    if (strncmp(name, ".incoming-", 10)) return 0;
    int fd = openat(dir, name, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
    if (fd < 0) return 0;
    char line[8194]; ssize_t got = 0, n = 0; struct stat st;
    if (!fstat(fd, &st) && S_ISREG(st.st_mode))
        while (got < (ssize_t)sizeof line && (n = read(fd, line + got, sizeof line - got)) > 0) got += n;
    close(fd);
    return n >= 0 && got >= 3 && got < (ssize_t)sizeof line && line[got - 1] == '\n' &&
           spool_pdu_valid(line, (size_t)got - 1);
}

static int adapter_temporary(const char *name)
{
    static const char letters[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789";
    static const char *const prefixes[] = {".incoming-", ".memory-check-"};
    for (size_t i = 0; i < sizeof prefixes / sizeof *prefixes; i++) {
        size_t length = strlen(prefixes[i]);
        if (strlen(name) == length + 6 && !strncmp(name, prefixes[i], length) && strspn(name + length, letters) == 6)
            return 1;
    }
    return 0;
}

static void incoming_temporaries_settle(void)
{
    int fd = open(memory_directory(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    DIR *spool = fd < 0 ? NULL : fdopendir(fd);
    if (!spool) {
        int error = errno;
        if (fd >= 0) close(fd);
        if (error != ENOENT) event("ERROR unfinished receipt temporaries not checked");
        return;
    }
    unsigned removed = 0, kept = 0, recovered = 0;
    struct dirent *entry;
    struct stat st;
    while ((entry = readdir(spool))) {
        const char *name = entry->d_name;
        if (!adapter_temporary(name)) continue;
        if (fstatat(dirfd(spool), name, &st, AT_SYMLINK_NOFOLLOW) || !S_ISREG(st.st_mode)) continue;
        if (incoming_complete(dirfd(spool), name) && spool_publish(dirfd(spool), name)) recovered++;
        else if (unlinkat(dirfd(spool), name, 0)) kept++;
        else removed++;
    }
    int synced = !(removed || recovered) || !fsync(dirfd(spool));
    closedir(spool);
    incoming_recovered = synced ? recovered : 0;
    if (!removed && !kept && !recovered) return;
    char line[160];
    if (!kept && synced) snprintf(line, sizeof line, "+FLIPSMS: recovered %u unfinished receipts, removed %u unfinished "
                                  "receipt temporaries", recovered, removed);
    else snprintf(line, sizeof line, "ERROR unfinished receipt temporaries: %u recovered, %u removed, %u kept%s",
                  recovered, removed, kept, synced ? "" : ", spool not synced");
    event(line);
}

#include "rild-mwi.h"

static int indication_number(const char *value, int *out)
{
    if (!value || !*value || strnlen(value, 12) > 10 || strspn(value, "0123456789") != strlen(value)) return 0;
    char *end; long number = strtol(value, &end, 10);
    if (*end || number < 0 || number > 2147483647) return 0;
    *out = (int)number; return 1;
}

static void cb_received_page(const void *,size_t);
static void etws_received_notification(const void *,size_t);
static void unsolicited(int code, const void *data, size_t size, int slot)
{
    if (code == 1011 && slot == 0) { callctl_notification(data, size); return; }
    if ((code == 3031 || code == 52064) && slot == 0) { callctl_progress(data, size); return; }
    if (code==1021 && slot==0) {cb_received_page(data,size);return;}
    if (code==3010 && slot==0) {etws_received_notification(data,size);return;}
    if ((code==1047 || code==56526) && device_initialized && !__atomic_load_n(&shutting_down,__ATOMIC_RELAXED)) {
        /* A surviving frontend cannot retain applied policy/APN caches across
         * a modem reset. The existing native owner restarts/replays everything. */
        event("+FLIPRADIO: modem restart indication; fresh backend required");_exit(1);
    }
    if ((code == 1024 || code == 1033) && slot == 0) { ecbm_changed(code == 1024); return; }
    if ((code == 12004 || code == 12005) && slot == 0) { scbm_changed(code == 12004); return; }
    if (code == 1006 && slot == 0) { ussd_received(data, size); return; }
    if (code == 1029 && slot == 0) { ringback_changed(data && size >= sizeof(int) && *(const int *)data == 1, 1); return; }
    if (code == 3059 && slot == 0) { data_retry_count_reset(); return; }   /* RFX 53035, rild-data-retry.h */
    if (__atomic_load_n(&shutting_down, __ATOMIC_RELAXED)) {
        char line[96]; snprintf(line, sizeof line, "+FLIPRADIO: shutdown urc code=%d slot=%d", code, slot); event(line);
    }
    if (slot != 0) return;
    if (code==1008) {
        pthread_mutex_lock(&mutex);nitz_received(data,size);pthread_mutex_unlock(&mutex);
    } else if (code==1010) {
        pthread_mutex_lock(&mutex);sar_data(data,size,1);pthread_mutex_unlock(&mutex);
        request_refresh(1024);
        data_list_changed();
    } else if (code == 3015 || code == 52044) {
        // Firmware: RFX incoming52044 -> external3015, eight strings.
        // Android approves alerting via request2016 / internal52040,
        // int[4] = {allow0, callId, sequence, cause-1}. This is NOT ATA:
        // the user still decides whether to answer after the phone alerts.
        const char *const *fields = data;
        int call_id, sequence;
        if (!ril || !data || size < 5 * sizeof(char *) || size % sizeof(char *) ||
            !indication_number(fields[0], &call_id) || call_id < 1 || call_id > 255 ||
            !indication_number(fields[4], &sequence)) {
            event("ERROR malformed incoming call indication"); return;
        }
        struct request *r = calloc(1, sizeof *r);
        if (!r) { event("ERROR incoming call approval unavailable"); return; }
        r->serial = (int)__atomic_fetch_add(&next_serial, 1, __ATOMIC_RELAXED);
        r->kind = CALL_APPROVE; r->fd = -1;
        r->call_approval[0] = 0; r->call_approval[1] = call_id;
        r->call_approval[2] = sequence; r->call_approval[3] = -1;
        event("+FLIPINCOMING: approval requested");
        ril->request(2016, r->call_approval, sizeof r->call_approval, r, 0);
    } else if (code == 1009 && data && size >= sizeof(int)) {
        static int diagnostic;
        if (!diagnostic && getenv("FLIP_RIL_SIGNAL_DEBUG")) {
            char line[512]; size_t used = (size_t)snprintf(line, sizeof line, "+FLIPSIGNAL: %zu", size);
            for (size_t i = 0; i < size / sizeof(int) && i < 27 && used < sizeof line - 16; i++) {
                int value; memcpy(&value, (const char *)data + i * sizeof(int), sizeof value);
                used += (size_t)snprintf(line + used, sizeof line - used, ",%d", value);
            }
            event(line); diagnostic = 1;
        }
        int rssi; memcpy(&rssi, data, sizeof rssi);
        /* Stock Gen93 emits 108-byte v12/MTK strength: GSM timingAdvance
         * shifts LTE to int8/9. Older v10 uses int7/8. Verified live capture
         * and the stock serializer; do not interpret timingAdvance as LTE. */
        pthread_mutex_lock(&mutex);
        if (size >= 9 * sizeof(int)) {
            size_t lte_index = size >= 108 ? 8 : 7;
            memcpy(&lte_asu,(const char *)data+lte_index*sizeof(int),sizeof(int));
            memcpy(&lte_rsrp,(const char *)data+(lte_index+1)*sizeof(int),sizeof(int));
            lte_rsrq=lte_rssnr=INT_MAX;
            if (size>=(lte_index+3)*sizeof(int)) memcpy(&lte_rsrq,(const char *)data+(lte_index+2)*sizeof(int),sizeof(int));
            if (size>=(lte_index+4)*sizeof(int)) memcpy(&lte_rssnr,(const char *)data+(lte_index+3)*sizeof(int),sizeof(int));
            if (lte_rsrp>=-140 && lte_rsrp<=-43) lte_rsrp=-lte_rsrp;
            if (lte_rsrq>=-34 && lte_rsrq<=-3) lte_rsrq=-lte_rsrq;
            if (rssi<0 || rssi>31) rssi=lte_asu;
        }
        strength = rssi >= 0 && rssi <= 31 ? rssi : 99;
        publish();
        pthread_mutex_unlock(&mutex);
    } else if (code == 3052 || code == 53574) {
        ims_deregistration_done();
    } else if (code == BM_IMS_DISABLE_URC || code == BM_IMS_DISABLE_RFX) {
        pthread_mutex_lock(&mutex);
        bm_clear_ims_locked();
        pthread_mutex_unlock(&mutex);
    } else if (code == BM_IMS_REG_URC || code == BM_IMS_REG_RFX) {
        bm_on_ims_reg_info(data, size);
    } else if (code == BM_PS_STATE_URC || code == BM_PS_STATE_RFX) {
        if (bm_on_ps_network_urc(data, size) && !__atomic_load_n(&shutting_down, __ATOMIC_RELAXED))
            request_refresh(512);
    } else if (code == BM_SIM_PLUG_OUT_URC || code == BM_SIM_PLUG_OUT_RFX) {
        pthread_mutex_lock(&mutex);
        if (sim != 0) sim_generation++;
        carrier_sim_changed=1;
        sim = 0; strength = 99; signal_reset();
        for (unsigned i = 0; i < 3; i++) network_registration[i] = -1;
        bm_clear_all_locked();
        publish();
        pthread_mutex_unlock(&mutex);
    } else if (code==3012) {
        cb_modem_ready();
    } else if (code == 1000 || code == 1002 || code == 1019) {
        if (code == 1000 || code == 1019) {
            pthread_mutex_lock(&mutex);
            if (code == 1019) { sim_generation++; bm_clear_lte_locked(); carrier_sim_changed=1; }
            else bm_invalidate_radio_state_locked();
            pthread_mutex_unlock(&mutex);
        }
        if (code==1000) cb_config_changed();
        if (!__atomic_load_n(&shutting_down, __ATOMIC_RELAXED))
            request_refresh((code == 1019 ? 63 : code == 1000 ? (3 | BM_REFRESH_RADIO) : 3) | (code == 1002 ? REFRESH_OPERATOR : 0));
    } else if (code == MWI_URC) {
        pthread_mutex_lock(&mutex);mwi_received(data,size);pthread_mutex_unlock(&mutex);
    } else if (code == 1003 || code == 1004) {
        int saved = save_incoming(data, size);
        event(saved ? "+FLIPSMS: stored" : "ERROR incoming SMS could not be saved");
        if (ril) {
            struct request *r = calloc(1, sizeof *r);
            if (!r) return;
            r->serial = (int)__atomic_fetch_add(&next_serial, 1, __ATOMIC_RELAXED);
            r->kind = SMS_ACK; r->fd = -1;
            r->integers[0] = saved ? 1 : 0;
            r->integers[1] = saved ? 0 : 0xd3;
            ril->request(37, r->integers, sizeof r->integers, r, 0);
        }
        if (saved) spawn_hook("/usr/local/sbin/flip-sms-event");
        else if (device_initialized) memory_failed();
    } else if (code == 1001) {
        request_refresh(16);
    } else if (code == ECC_LIST_URC) {
        /* Complete list each time; a malformed one keeps the previous list. */
        pthread_mutex_lock(&mutex);
        int bad = ecc_list_update(&ecc_numbers, data, size);
        pthread_mutex_unlock(&mutex);
        if (bad) event("ERROR malformed emergency number list");
    }
}

struct timer { void (*fn)(void *); void *argument; struct timeval delay; };
static void *timer_thread(void *argument)
{
    struct timer *t = argument;
    struct timespec delay = { t->delay.tv_sec, t->delay.tv_usec * 1000L };
    while (nanosleep(&delay, &delay) && errno == EINTR) {}
    t->fn(t->argument); free(t); return NULL;
}
static void later(void (*fn)(void *), void *argument, const struct timeval *delay)
{
    struct timer *t = calloc(1, sizeof *t);
    if (!t) return;
    t->fn = fn; t->argument = argument;
    if (delay) t->delay = *delay;
    pthread_t thread;
    if (!pthread_create(&thread, NULL, timer_thread, t)) pthread_detach(thread);
    else free(t);
}
static void acknowledged(void *token) { (void)token; }

static int wait_response(struct request *r, int timeout)
{
    struct timespec until;
    clock_gettime(CLOCK_MONOTONIC, &until);
    until.tv_sec += timeout;
    pthread_mutex_lock(&mutex);
    while (!r->completed) {
        if (pthread_cond_timedwait(&completed, &mutex, &until) == ETIMEDOUT) {
            if (r->fd >= 0) flip_write_all(r->fd, "TIMEOUT\n", 8);
            /* A late callback must never write into a reused client descriptor. */
            event("ERROR stock radio request timed out; backend restart required");
            _exit(1);
        }
    }
    int error = r->error;
    pthread_mutex_unlock(&mutex);
    return error;
}

static int wait_deadline(struct request *r, long long deadline)
{
    struct timespec until = {.tv_sec = deadline / 1000, .tv_nsec = (deadline % 1000) * 1000000};
    pthread_mutex_lock(&mutex);
    while (!r->completed) {
        if (pthread_cond_timedwait(&completed, &mutex, &until) == ETIMEDOUT) {
            pthread_mutex_unlock(&mutex); return ETIMEDOUT;
        }
    }
    int result = r->error; pthread_mutex_unlock(&mutex); return result;
}

/* Caller holds mutex. RF is gone: no registration or signal survives it. */
static void radio_lost_locked(void)
{
    for (unsigned i = 0; i < 3; i++) network_registration[i] = -1;
    bm_invalidate_radio_state_locked();
    strength = 99; signal_reset(); publish();
}

static int shutdown_radio(int fd)
{
    long long deadline = milliseconds() + SHUTDOWN_MS;
    if (__atomic_exchange_n(&shutting_down, 1, __ATOMIC_RELAXED)) {
        struct timespec until = {.tv_sec = deadline / 1000, .tv_nsec = (deadline % 1000) * 1000000};
        pthread_mutex_lock(&mutex);
        while (!shutdown_complete)
            if (pthread_cond_timedwait(&completed, &mutex, &until) == ETIMEDOUT) break;
        int result = shutdown_complete ? shutdown_result : ETIMEDOUT;
        pthread_mutex_unlock(&mutex);
        flip_write_all(fd, result ? "ERROR radio shutdown incomplete\n" : "OK\n", result ? 32 : 3);
        return result;
    }
    const char *marker = getenv("FLIP_RADIO_SHUTDOWN_MARKER");
    if (!marker) marker = "/run/flip-radio-shutdown";
    int flag = open(marker, O_CREAT | O_WRONLY | O_CLOEXEC, 0600);
    if (flag >= 0) close(flag);
    event("+FLIPRADIO: shutdown started");
    // Process-lifetime tokens stay valid even when firmware replies after
    // the shutdown deadline. This sequence may run only once per backend.
    static struct request steps[3];
    for (unsigned i = 0; i < 3; i++) {
        steps[i].serial = (int)__atomic_fetch_add(&next_serial, 1, __ATOMIC_RELAXED);
        steps[i].kind = SHUTDOWN_STEP; steps[i].fd = -1;
        steps[i].integers[1] = (int)i;
    }
    pthread_mutex_lock(&mutex); ims_deregistered = 0; bm_invalidate_radio_state_locked(); pthread_mutex_unlock(&mutex);
    long long dereg_deadline = milliseconds() + DEREGISTER_MS;
    steps[0].integers[0] = 1; // exact stock deregistration cause
    /* The answer is the completion: the modem answers AT+EIMSDEREG=1 only after IMS has deregistered (on the phone,
     * the RIL log: the bare "+EIMSDEREG", the IMS stack's UNREGISTERED, then OK). The completion URC 3052
     * never comes on this firmware (the RIL drops the bare line, docs/telephony/radio-shutdown.md); waiting for it
     * cost the whole bound on every shutdown. */
    ril->request(2082, steps[0].integers, sizeof(int), &steps[0], 0);
    int dereg = wait_deadline(&steps[0], dereg_deadline);
    if (!dereg) event("+FLIPIMS: deregistration complete");
    event("+FLIPRADIO: powering off");
    request_radio_power(&steps[1], false, false);
    // Reserve time for EPOF even if RADIO_POWER never completes. Both tokens
    // remain valid when the stock worker eventually delivers a late response.
    int power = wait_deadline(&steps[1], milliseconds() + RADIO_OFF_MS);
    ril->request(129, NULL, 0, &steps[2], 0);
    int off = wait_deadline(&steps[2], deadline);
    char results[96];
    snprintf(results, sizeof results, "+FLIPRADIO: shutdown results dereg=%d radio=%d modem=%d", dereg, power, off);
    event(results);
    pthread_mutex_lock(&mutex);
    radio_lost_locked();
    shutdown_result = power ? power : off;
    shutdown_complete = 1; pthread_cond_broadcast(&completed);
    pthread_mutex_unlock(&mutex);
    event(shutdown_result ? "ERROR radio shutdown incomplete" : "+FLIPRADIO: shutdown sequence complete");
    if (shutdown_result) flip_write_all(fd, "ERROR radio shutdown incomplete\n", 32);
    else flip_write_all(fd, "OK\n", 3);
    return shutdown_result;
}

#include "rild-flight.h"
static int command(const char *text, int fd);
#include "rild-clir.h"
#include "rild-cb.h"
static void cb_modem_ready(void) {__atomic_store_n(&cb_sms_ready,1,__ATOMIC_RELAXED);cb_config_changed();}
static void cb_received_page(const void *data,size_t size) {cb_received(data,size);}
#include "rild-etws.h"
static void etws_received_notification(const void *data,size_t size) {etws_received(data,size);}

static void prefix_for(struct request *r)
{
    r->arguments[0] = r->command;
    r->arguments[1] = r->prefix;
    if (strncmp(r->command, "AT+", 3)) return;
    size_t length = strcspn(r->command + 3, "=?;\r\n");
    if (length > sizeof r->prefix - 3) length = sizeof r->prefix - 3;
    r->prefix[0] = '+';
    memcpy(r->prefix + 1, r->command + 3, length);
    r->prefix[length + 1] = ':';
    if (!strcmp(r->prefix, "+CIMI:") || !strcmp(r->prefix, "+CGSN:")) r->prefix[length + 1] = 0;
}

#include "rild-data-profile.h"

static int setup_data(const char *kind, int fd)
{
    struct {
        struct request request;
        char values[16][256];
        char *arguments[16];
    } data = {.request = {.kind = DATA_SETUP, .fd = fd}};
    data.request.serial = (int)__atomic_fetch_add(&next_serial, 1, __ATOMIC_RELAXED);
    if (strcmp(kind, "mms") && strcmp(kind, "default") && strcmp(kind, "dun")) { flip_write_all(fd, "ERROR invalid profile\n", 22); return 1; }
    char path[160];
#ifdef FLIP_RILD_HOST_TEST
    snprintf(path, sizeof path, "%s.data-%s.args", socket_path, kind);
#else
    snprintf(path, sizeof path, "/run/flip-data-%s.args", kind);
#endif
    FILE *file = fopen(path, "r"); int valid = file != NULL;
    for (unsigned i = 0; valid && i < 16; i++) {
        char *value = data.values[i];
        if (!fgets(value, sizeof data.values[i], file) || !strchr(value, '\n')) valid = 0;
        else { value[strcspn(value, "\r\n")] = 0; data.arguments[i] = value; }
    }
    if (file) fclose(file);
    if (!valid) { const char message[] = "ERROR data profile unavailable\n"; flip_write_all(fd, message, sizeof message - 1); return 1; }
    /* librilfusion RadioImpl::setupDataCall v15 passes exactly16strings:
     * RAT+2,profile,APN,user,password,auth,protocol,roamingProtocol,types,
     * bearer,modemCognitive,MTU,MVNOtype,MVNOdata,roamingAllowed,reason. */
    ril->request(27, data.arguments, sizeof data.arguments, &data.request, 0);
    return wait_response(&data.request, 130);
}

static int send_sms_request(struct request *r)
{
    char *end;
    long declared = strtol(r->command + 8, &end, 10);
    if (declared < 1 || declared > 255 || end[0] != ',' || end[1] != '"') return -1;
    char *pdu = end + 2, *quote = strchr(pdu, '"');
    if (!quote || quote[1] || quote - pdu < 2 || (quote - pdu) % 2) return -1;
    *quote = 0;
    if (strspn(pdu, "0123456789abcdefABCDEF") != strlen(pdu)) return -1;
    char length_byte[3] = {pdu[0], pdu[1], 0};
    unsigned smsc = (unsigned)strtoul(length_byte, NULL, 16);
    size_t skip = 2 * (smsc + 1);
    if (smsc > 12 || strlen(pdu) < skip || (strlen(pdu) - skip) / 2 != (size_t)declared) return -1;
    memcpy(r->prefix, pdu, skip); r->prefix[skip] = 0;
    r->arguments[0] = smsc ? r->prefix : NULL;
    r->arguments[1] = pdu + skip;
    r->kind = SMS_SEND;
    ril->request(25, r->arguments, sizeof r->arguments, r, 0);
    return wait_response(r, 70);
}

static int ecc_query(const char *number,int fd)
{
    char normalized[ECC_NUMBER_MAX+1],line[256];uint32_t category=0;
    if (ecc_normalize(number,normalized)) {
        const char error[]="ERROR invalid emergency candidate\n";return flip_write_all(fd,error,sizeof error-1);
    }
    pthread_mutex_lock(&mutex);ecc_refresh_extras();
    int candidate=ecc_match(&ecc_numbers,number,sim!=0,&category);
    int n=snprintf(line,sizeof line,"{\"candidate\":%s,\"category\":%u,\"routing\":0,\"radio_count\":%d,\"property_count\":%d,\"connected\":%d,\"admission\":1}\nOK\n",
        candidate ? "true":"false",category,ecc_numbers.count,ecc_numbers.extra_count,framework_connected);
    pthread_mutex_unlock(&mutex);return flip_write_all(fd,line,(size_t)n);
}

/* An emergency-only client must never fall through to raw ATD, even if the
 * live SIM or network list changed after the initial classification. */
static bool ecc_dispatch(struct request *r, const char *number, bool required, int *status)
{
    /* Temporary CLIR is presentation, not part of an emergency address. Stock's
     * MMI layer strips one prefix before the call tracker classifies the number.
     * Keep the client's ordinary dial untouched; required ECC requests stay exact. */
    const char *address = number;
    if (!required && (!strncmp(address, "#31#", 4) || !strncmp(address, "*31#", 4))) address += 4;
    char normalized[ECC_NUMBER_MAX + 1];
    bool valid = !ecc_normalize(address, normalized) && strcmp(normalized, "+") &&
                 (!required || !strcmp(number, normalized));
    uint32_t category = 0;
    pthread_mutex_lock(&mutex);
    ecc_refresh_extras();
    bool emergency = valid && ecc_match(&ecc_numbers, normalized, sim != 0, &category);
    bool busy = emergency && emergency_dial_pending;
    if (emergency && !busy) emergency_dial_pending = true;
    pthread_mutex_unlock(&mutex);

    if (!emergency && !required) return false;
    if (!emergency || busy) {
        const char *reason = busy ? "ERROR emergency dial in progress\n" :
                             !valid ? "ERROR invalid emergency dial\n" : "ERROR not an emergency number\n";
        if (r->fd >= 0) flip_write_all(r->fd, reason, strlen(reason));
        *status = 1;
        return true;
    }

    ecc_request(&r->emergency, &r->dial, normalized, category);
    flight_for_emergency();
    event("+FLIPCALL: emergency dial");
    ril->request(ECC_REQUEST, &r->emergency, sizeof r->emergency, r, 0);
    *status = wait_response(r, 70);
    pthread_mutex_lock(&mutex);
    emergency_dial_pending = false;
    if (!*status) {
        emergency_call_up = true;
        emergency_after_serial = (int)__atomic_load_n(&next_serial, __ATOMIC_RELAXED);
    }
    pthread_mutex_unlock(&mutex);
    /* Let the call-snapshot hook route audio from the confirmed call state. */
    if (!*status) request_refresh(16);
    return true;
}
#include "rild-simpin.h"

#ifdef FLIP_RILD_HOST_TEST
enum { SIM_READ_WAIT_MS = 200 };
#else
enum { SIM_READ_WAIT_MS = 2300 };
#endif

static int sim_read_command(const char *text,int fd)
{
    /* The stock HAL passes NULL here. An empty but non-NULL data pointer
     * enters the read builder, then skips progress as though it were a write. */
    struct sim_io_request io={0};
    if (fd<0) return 1;
    struct ucred peer;
    socklen_t peer_size=sizeof peer;
    /* radio (this adapter's own user) or root: the voicemail number and the phone's own number are read by root's
     * tools (flip-voicemail-number, flip-device-identity, through flip-hookd). Refusing root would make
     * voicemail by "1" say "Voicemail unavailable". */
    if (getsockopt(fd,SOL_SOCKET,SO_PEERCRED,&peer,&peer_size) ||
        peer_size!=sizeof peer || (peer.uid!=geteuid() && peer.uid!=0)) {
        const char denied[]="ERROR SIM read requires radio owner\n";
        flip_write_all(fd,denied,sizeof denied-1);
        return 1;
    }
    if (!sim_io_parameters(text,&io)) {
        static const char invalid[]="ERROR invalid SIM read\n";
        flip_write_all(fd,invalid,sizeof invalid-1);
        return 1;
    }
    /* A timed-out request retains its token and payload until the vendor
     * callback. Other radio operations keep using their own tokens. */
    struct request *request=&sim_reader.request;
    pthread_mutex_lock(&mutex);
    if (sim_reader.waiting || !request->completed ||
        __atomic_load_n(&shutting_down,__ATOMIC_RELAXED)) {
        pthread_mutex_unlock(&mutex);
        static const char busy[]="ERROR SIM read busy\n";
        flip_write_all(fd,busy,sizeof busy-1);
        return 1;
    }
    sim_reader.waiting=true;
    unsigned long long generation=sim_generation;
    *request=(struct request){.kind=SIM_APP,.fd=-1,
        .serial=(int)__atomic_fetch_add(&next_serial,1,__ATOMIC_RELAXED)};
    pthread_mutex_unlock(&mutex);

    ril->request(1,NULL,0,request,0);
    int error=wait_deadline(request,milliseconds()+SIM_READ_WAIT_MS);
    if (error==ETIMEDOUT) event("ERROR SIM application read timed out");
    char reply[SIM_IO_HEX_MAX+128]="ERROR SIM read unavailable\n";
    pthread_mutex_lock(&mutex);
    int application=request->integers[0];
    if (!error && generation==sim_generation &&
        !__atomic_load_n(&shutting_down,__ATOMIC_RELAXED) &&
        (application==1 || application==2) && request->integers[1]==5) {
        io.path=sim_io_path(application,io.file);
        memcpy(sim_reader.aid,request->prefix,sizeof sim_reader.aid);
        io.aid=sim_reader.aid;
        sim_reader.io=io;
        *request=(struct request){.kind=SIM_READ,.fd=-1,
            .serial=(int)__atomic_fetch_add(&next_serial,1,__ATOMIC_RELAXED)};
        pthread_mutex_unlock(&mutex);
        ril->request(SIM_IO_REQUEST,&sim_reader.io,sizeof io,request,0);
        error=wait_deadline(request,milliseconds()+SIM_READ_WAIT_MS);
        if (error==ETIMEDOUT) event("ERROR SIM file read timed out");
        pthread_mutex_lock(&mutex);
        if (!error && (generation!=sim_generation ||
            __atomic_load_n(&shutting_down,__ATOMIC_RELAXED))) error=ESTALE;
        if (!error)
            snprintf(reply,sizeof reply,
                "{\"sw1\":%d,\"sw2\":%d,\"data\":\"%.*s\",\"application\":%d,\"session\":\"%ld-%llu\"}\nOK\n",
                request->integers[0],request->integers[1],SIM_IO_HEX_MAX,request->command,
                application,(long)getpid(),generation);
    } else if (!error) error=EPROTO;

    sim_reader.waiting=false;
    if (request->completed) {
        memset(sim_reader.aid,0,sizeof sim_reader.aid);
        memset(request->prefix,0,sizeof request->prefix);
        memset(request->command,0,sizeof request->command);
    }
    pthread_mutex_unlock(&mutex);
    int status=flip_write_all(fd,reply,strlen(reply));
    return error ? 1:status;
}

static int command(const char *text, int fd)
{
    if (!strcmp(text, "AT+FLIPSHUTDOWN")) return shutdown_radio(fd);
    if (__atomic_load_n(&shutting_down, __ATOMIC_RELAXED)) {
        if (fd >= 0) { const char error[] = "ERROR radio is shutting down\n"; flip_write_all(fd, error, sizeof error - 1); }
        return 1;
    }
    if (!strncmp(text, "AT+FLIPRADIO", 12)) return flight_command(text + 12, fd);
    if (flight_outbound(text) && strncasecmp(text, "ATD", 3) && flight_fenced())
        return flight_reply(fd, "ERROR airplane mode\n");
    if (!strncmp(text, "AT+FLIPP", 8) && (!strncmp(text + 8, "IN", 2) || !strncmp(text + 8, "UK=", 3)))
        return simpin_command(!strncmp(text + 8, "UK=", 3) ? text + 8 : text + 10, fd);
    if (!strncmp(text,"AT+FLIPSIMREAD=",sizeof("AT+FLIPSIMREAD=")-1))
        return sim_read_command(text+sizeof("AT+FLIPSIMREAD=")-1,fd);
    if (!strcmp(text,"AT+FLIPDEVICESTATE")) return device_query(fd);
    if (!strcmp(text,"AT+FLIPSIGNALSTATE")) return signal_query(fd);
    if (!strcmp(text,"AT+FLIPSARSTATE")) return sar_query(fd);
    if (!strcmp(text,"AT+FLIPMEMORYSTATE")) return memory_query(fd);
    if (!strcmp(text,"AT+FLIPRESTORE")) {
        carrier_restore_request();if(fd>=0)flip_write_all(fd,"OK\n",3);return 0;
    }
    if (!strcmp(text,"AT+FLIPCB")) return cb_apply(fd);
    if (!strcmp(text,"AT+FLIPCBSTATE")) return cb_query(fd);
    if (!strncmp(text,"AT+FLIPECC=",sizeof("AT+FLIPECC=")-1)) return ecc_query(text+sizeof("AT+FLIPECC=")-1,fd);
    struct request r = { .kind = fd < 0 ? STATUS : COMMAND, .fd = fd };
    if (!strcmp(text, "AT+CLCC")) r.kind = CALLS;
    r.serial = (int)__atomic_fetch_add(&next_serial, 1, __ATOMIC_RELAXED);
    snprintf(r.command, sizeof r.command, "%s", text);
    if (!strcmp(text,"AT+FLIPDATASETTINGS=?")) {
        const char reply[]="[{\"version\":1}]\nOK\n";flip_write_all(fd,reply,sizeof reply-1);return 0;
    }
    if (!strncmp(text,"AT+FLIPDATASETTINGS=",sizeof("AT+FLIPDATASETTINGS=")-1)) {
        const char *values=text+sizeof("AT+FLIPDATASETTINGS=")-1;size_t n=strlen(values);
        if ((n!=5 && n!=6) || (values[0]!='0' && values[0]!='1') || values[1]!=',' ||
            (values[2]!='0' && values[2]!='1') || values[3]!=',' ||
            !((n==5 && values[4]=='0') || (n==6 && values[4]=='-' && values[5]=='2'))) {
            const char error[]="ERROR invalid data settings\n";flip_write_all(fd,error,sizeof error-1);return 1;
        }
        /* MtkRIL.syncDataSettingsToMd(int[]) -> RFX53014, three int32s:
         * user data, roaming, default-data slot (0, or -2 to retain it).
         * Raw EDALLOW/ECNCFG bypass the RTC/MCL cached settings. */
        int settings[]={values[0]-'0',values[2]-'0',n==5 ? 0:-2};
        ril->request(53014,settings,sizeof settings,&r,0);return wait_response(&r,70);
    }
    if (!strncmp(text,"AT+FLIPDATARESET=",sizeof("AT+FLIPDATARESET=")-1)) {
        int status=data_retry_reset(text+sizeof("AT+FLIPDATARESET=")-1,&r);
        if (status<0) { const char error[]="ERROR invalid APN\n";flip_write_all(fd,error,sizeof error-1); }
        return status ? 1:0;
    }
    if (!strcmp(text,"AT+FLIPPROFILES=?")) {
        const char reply[]="+FLIPPROFILES: 1\nOK\n";flip_write_all(fd,reply,sizeof reply-1);return 0;
    }
    if (!strcmp(text,"AT+FLIPPROFILES")) return sync_data_profiles(fd);
    if (!strcmp(text,"AT+FLIPIA=?")) {
        const char reply[]="+FLIPIA: 1\nOK\n";flip_write_all(fd,reply,sizeof reply-1);return 0;
    }
    if (!strcmp(text,"AT+FLIPIA")) return sync_initial_attach(fd);
    if (!strncmp(text, "AT+FLIPDATA=", 12)) return setup_data(text + 12, fd);
    if (!strcmp(text, "AT+FLIPDATALIST")) {
        r.kind = DATA_LIST; ril->request(57, NULL, 0, &r, 0); return wait_response(&r, 30);
    }
    if (!strcmp(text, "AT+FLIPSTK=1")) {
        /* Stock REPORT_STK_SERVICE_IS_RUNNING: from now on the RIL delivers the SIM's commands. */
        r.kind = STATUS; r.fd = -1;
        ril->request(103, NULL, 0, &r, 0);
        int error = wait_response(&r, 70);
        flip_write_all(fd, error ? "ERROR SIM toolkit\n" : "OK\n", error ? 18 : 3);
        return error;
    }
    if (!strcmp(text,"AT+FLIPDTMF?")) {
        const char reply[]="+FLIPDTMF: 1\nOK\n";return flip_write_all(fd,reply,sizeof reply-1);
    }
    if (!strncmp(text,"AT+FLIPDTMFSTART=",17)) return dtmf_start_command(text+17,fd);
    if (!strncmp(text,"AT+FLIPDTMFSTOP=",16)) return dtmf_stop_command(text+16,fd);
    /* rild-callctl.h: a client's AT+CHLD is refused; the adapter's own AT+CHLD=1x (fd -1) is for the modem. */
    if (!strncasecmp(text, "AT+CHLD", 7) && fd >= 0) return flight_reply(fd, "ERROR call action unsupported\n");
    if (!strncmp(text, "AT+FLIPEND=", 11)) return callctl_identified(text + 11, CALL_END, fd);
    if (!strncmp(text, "AT+FLIPANSWER=", 14)) return callctl_identified(text + 14, CALL_ANSWER, fd);
    if (!strncmp(text, "AT+FLIPHOLD=", 12)) return callctl_identified(text + 12, CALL_HOLD, fd);
    if (!strncmp(text, "AT+FLIPRESUME=", 14)) return callctl_identified(text + 14, CALL_RESUME, fd);
    if (!strncmp(text, "AT+FLIPDATAOFF=", 15)) {
        const char *cid = text + 15;
        if (!*cid || strlen(cid) > 5 || strspn(cid, "0123456789") != strlen(cid) || atoi(cid) > 65535) {
            const char invalid[] = "ERROR invalid data context\n"; flip_write_all(fd, invalid, sizeof invalid - 1); return 1;
        }
        snprintf(r.command, sizeof r.command, "%s", cid);
        r.arguments[0] = r.command; r.arguments[1] = "0";
        ril->request(41, r.arguments, sizeof r.arguments, &r, 0); return wait_response(&r, 70);
    }
    if (!strncmp(text, "AT+FLIPECBM", 11)) return ecbm_command(text + 11, fd);
    if (!strncmp(text, "AT+FLIPSCBM", 11)) return scbm_command(text + 11, fd);
    if (!strncmp(text, "AT+FLIPUSSD", 11)) return ussd_command(text + 11, fd);
    if (!strncmp(text, "AT+FLIPSS=", 10)) return ss_command(text + 9, fd);
    if (!strncmp(text, "AT+CMGS=", 8)) {
        int result = send_sms_request(&r);
        if (result < 0) { const char invalid[] = "ERROR invalid SMS PDU\n"; flip_write_all(fd, invalid, sizeof invalid - 1); }
        return result;
    }
    static const char emergency_dial[] = "AT+FLIPECCDIAL=";
    bool required = !strncmp(text, emergency_dial, sizeof emergency_dial - 1);
    int dial_status;
    if ((required || !strncasecmp(text, "ATD", 3)) &&
        ecc_dispatch(&r, text + (required ? sizeof emergency_dial - 1 : 3), required, &dial_status))
        return dial_status;
    if (!strncasecmp(text, "ATD", 3) && flight_fenced()) return flight_reply(fd, "ERROR airplane mode\n");
    if (clir_dial(&r)) return flight_reply(fd, "ERROR dial string too long\n");
    prefix_for(&r);
    ril->request(60, r.arguments, sizeof r.arguments, &r, 0);
    int timeout = !strncmp(text, "AT+COPS=", 8) ? 190 : !strncmp(text, "AT+CGATT=", 9) ? 130 : 70;
    int result = wait_response(&r, timeout);
    if (!result && (!strncasecmp(text, "ATD", 3) || !strcmp(text, "ATA") || !strcmp(text, "ATH"))) request_refresh(16);
    return result;
}

static int read_command(int fd, char *buffer, size_t capacity)
{
    size_t used = 0;
    long long deadline = milliseconds() + 2000;
    while (used < capacity - 1) {
        long long remaining = deadline - milliseconds();
        if (remaining <= 0) return -1;
        struct pollfd ready = {fd, POLLIN, 0};
        int result = poll(&ready, 1, (int)remaining);
        if (result < 0 && errno == EINTR) continue;
        if (result <= 0) return -1;
        ssize_t n = read(fd, buffer + used, capacity - used - 1);
        if (n < 0 && errno == EINTR) continue;
        if (n < 0) return -1;
        if (!n) break;
        if (memchr(buffer + used, 0, (size_t)n)) return -1;
        used += (size_t)n;
        if (memchr(buffer, '\n', used) || memchr(buffer, '\r', used)) break;
    }
    if (!used || used == capacity - 1) return -1;
    buffer[used] = 0;
    buffer[strcspn(buffer, "\r\n")] = 0;
    return strncmp(buffer, "AT", 2) ? -1 : 0;
}

static unsigned clients;
static void *serve_client(void *argument)
{
    int fd = *(int *)argument; free(argument);
    struct timeval timeout = {.tv_sec = 2};
    setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof timeout);
    char line[1024];
    if (read_command(fd, line, sizeof line)) {
        const char invalid[] = "ERROR invalid or incomplete command\n";
        flip_write_all(fd, invalid, sizeof invalid - 1);
    } else command(line, fd);
    close(fd);
    __atomic_fetch_sub(&clients, 1, __ATOMIC_RELAXED);
    return NULL;
}

static int serve(void)
{
    int server = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    struct sockaddr_un address = {.sun_family = AF_UNIX};
    snprintf(address.sun_path, sizeof address.sun_path, "%s", socket_path);
    unlink(socket_path);
    if (server < 0 || bind(server, (struct sockaddr *)&address, sizeof address) || listen(server, 8)) return 1;
    chmod(socket_path, 0660);
    if (device_setup()) {event("ERROR device-state monitor unavailable");return 1;}
    if (ril->connection) {ril->connection(0,1);framework_connected=1;event("+FLIPRADIO: framework connected");}
    cb_resume();
#ifndef FLIP_RILD_HOST_TEST
    {   /* a callback mode's wake lock an earlier adapter left (it crashed in the mode): never held past it */
        int fd = open("/sys/power/wake_unlock", O_WRONLY | O_CLOEXEC);
        if (fd >= 0) { if (write(fd, "flip-ecbm", 9) < 0) {} close(fd); }
        fd = open("/sys/power/wake_unlock", O_WRONLY | O_CLOEXEC);
        if (fd >= 0) { if (write(fd, "flip-scbm", 9) < 0) {} close(fd); }
    }
#endif
    event("+FLIPRADIO: stock backend ready");
    if(getenv("FLIP_RADIO_RESTORE")&&!strcmp(getenv("FLIP_RADIO_RESTORE"),"1")) {
        char owner[32];snprintf(owner,sizeof owner,"%ld",(long)getpid());
        setenv("FLIP_RADIO_RESTORE_OWNER",owner,1);
        carrier_restore_request();
    }
    for (;;) {
        dtmf_pump();
        callback_pump();
        carrier_restore_pump();
        device_pump();
        cb_config_pump();
        struct pollfd p[3] = {{server, POLLIN, 0}, {wakeup[0], POLLIN, 0},{device_watch,POLLIN,0}};
        int timeout=device_timeout(__atomic_load_n(&calls_active,__ATOMIC_RELAXED)?2000:-1);
        int bounded=callback_timeout(dtmf_timeout(timeout));
        int polled=poll(p,3,bounded);
        if (polled < 0) { if (errno == EINTR) continue; return 1; }
        if (!polled) {
            dtmf_pump();
            callback_pump();
            if (bounded==timeout && __atomic_load_n(&calls_active,__ATOMIC_RELAXED)) command("AT+CLCC",-1);
            continue;
        }
        if (p[2].revents&POLLIN) device_events();
        if (p[0].revents & POLLIN) {
            int fd = accept4(server, NULL, NULL, SOCK_CLOEXEC);
            if (fd >= 0) {
                /* The stock RIL serializes its own command channels. A slow
                 * data connection must not prevent another client answering
                 * a call, and idle clients must not stall the control socket. */
                int *client = __atomic_load_n(&clients, __ATOMIC_RELAXED) < 8 ? malloc(sizeof *client) : NULL;
                if (client) {
                    *client = fd;
                    __atomic_fetch_add(&clients, 1, __ATOMIC_RELAXED);
                    pthread_attr_t attributes; pthread_attr_init(&attributes);
                    pthread_attr_setstacksize(&attributes, 128 * 1024);
                    pthread_t thread;
                    int error = pthread_create(&thread, &attributes, serve_client, client);
                    pthread_attr_destroy(&attributes);
                    if (!error) { pthread_detach(thread); fd = -1; }
                    else { __atomic_fetch_sub(&clients, 1, __ATOMIC_RELAXED); free(client); }
                }
                if (fd >= 0) {
                    const char busy[] = "ERROR radio busy\n"; flip_write_all(fd, busy, sizeof busy - 1);
                    close(fd);
                }
            }
        }
        if (p[1].revents & POLLIN) {
            char drain[256]; while (read(wakeup[0], drain, sizeof drain) > 0) {}
            pthread_mutex_lock(&mutex);
            unsigned flags = refresh; refresh = 0;
            pthread_mutex_unlock(&mutex);
            if (flags & BM_REFRESH_RECEIPT) bm_start_receipt_writer();
            if (__atomic_load_n(&shutting_down, __ATOMIC_RELAXED)) continue;
            if (flags & BM_REFRESH_RADIO) bm_refresh_radio_state();
            if (flags&1024) device_inputs();
            if (flags&512) {
                pthread_mutex_lock(&mutex);
                device_policies[4].desired=device_policies[4].desired==INT_MAX ? 1:device_policies[4].desired+1;
                device_policies[4].failures=0;device_policies[4].due=0;
                pthread_mutex_unlock(&mutex);
            }
            if (flags & 8) {
                struct request r = {.serial = 1, .kind = BOOT, .fd = -1, .integers = {0, 1}};
                ril->request(1, NULL, 0, &r, 0); wait_response(&r, 30);
            }
            if (flags & REFRESH_OPERATOR) operator_poll();
            if (flags & REFRESH_CLIR) clir_sync();
            if (flags & 1) command("AT+CPIN?", -1);
            if (flags & 2) {
                command("AT+CEREG?", -1);
                command("AT+CGREG?", -1);
                command("AT+CREG?", -1);
            }
            if (flags & 4) command("AT+CSQ", -1);
#ifdef FLIP_RILD_HOST_TEST
            /* a slow radio poll: only a list the action itself published can be current at its reply */
            if ((flags & 16) && getenv("FLIP_TEST_POLL_DELAY_MS")) usleep(1000u * (unsigned)atoi(getenv("FLIP_TEST_POLL_DELAY_MS")));
#endif
            if (flags & 16) command("AT+CLCC", -1);
            if ((flags & 32) && sim == 1) {
                /* Exact stock SMS initialization literals. Direct PDU delivery
                 * and status-report URCs are handled by our durable callbacks. */
                if (command("AT+CSMS=1", -1) || command("AT+CMGF=0", -1) ||
                    command("AT+CNMI=1,2,2,1,1", -1)) event("ERROR SMS indication configuration pending");
                pthread_mutex_lock(&mutex);device_policies[7].applied=-1;
                device_policies[7].failures=0;device_policies[7].due=0;
                memory_blocked=1;memory_full_pending=device_policies[7].desired==0;
                memory_probe_due=memory_probe_inflight ? LLONG_MAX:milliseconds()+memory_retry_ms();
                pthread_mutex_unlock(&mutex);
            }
        }
    }
}

#ifdef FLIP_RILD_HOST_TEST
static int fake_radio_available = 1;
static int fake_radio_powered=1;
static int fake_earfcn=800;
static int fake_mcc=311;
static pthread_mutex_t fake_bm_lock = PTHREAD_MUTEX_INITIALIZER;
static __thread int fake_in_ril;
static unsigned fake_reentrant_state_calls;
static int fake_dr_reg = 1, fake_dr_rat = 14, fake_dr_type = DR_TYPE_LTE, fake_dr_error;
static int fake_cpin_fail;
static char fake_cpin_reply[32] = "+CPIN: READY";
static char fake_cereg_reply[64] = "+CEREG: 3,1,\"5103\",\"013DE502\",7";
static int fake_dr_hold_next;
static void *fake_dr_held;
static unsigned fake_ril_total, fake_ril_r21, fake_ril_r22, fake_ril_r60, fake_ril_r112;
/* The vendor library's retry (see operator_poll): after a "network state changed" it sends the same again every
 * 3 s until request 22 arrives. Here every 100 ms (time enough for a sanitized build to answer first), and at most
 * 40 times so that an adapter that never acknowledges still ends its test. */
static unsigned fake_notify_counter, fake_notify_retries;
static void fake_notify_state_changed(void);
static void *fake_notify_retry(void *argument)
{
    unsigned sent = (unsigned)(uintptr_t)argument;
    usleep(100000);
    if (__atomic_load_n(&fake_notify_counter, __ATOMIC_ACQUIRE) != sent) return NULL;        /* acknowledged meanwhile */
    if (__atomic_fetch_add(&fake_notify_retries, 1, __ATOMIC_ACQ_REL) >= 40) return NULL;
    fake_notify_state_changed();
    return NULL;
}
static void fake_notify_state_changed(void)
{
    pthread_t thread;
    unsolicited(1002, NULL, 0, 0);
    if (!pthread_create(&thread, NULL, fake_notify_retry, (void *)(uintptr_t)__atomic_load_n(&fake_notify_counter, __ATOMIC_ACQUIRE)))
        pthread_detach(thread);
}
/* A boot where the time signal arrives before the serving country is known. */
__attribute__((constructor)) static void fake_mcc_start(void)
{
    const char *value = getenv("FLIP_TEST_MCC");
    if (value) fake_mcc = atoi(value);
    const char *rstate = getenv("FLIP_TEST_RADIO_STATE");
    if (rstate && !strcmp(rstate, "unavailable")) fake_radio_available = 0;
    else if (rstate && !strcmp(rstate, "off")) fake_radio_powered = 0;
    const char *cpin = getenv("FLIP_TEST_INITIAL_CPIN");
    if (cpin && *cpin) {
        if (!strcmp(cpin, "ERROR")) fake_cpin_fail = 1;
        else snprintf(fake_cpin_reply, sizeof fake_cpin_reply, "+CPIN: %s", cpin);
    }
    const char *reg = getenv("FLIP_TEST_INITIAL_REG");
    if (reg && *reg) {
        int cs = 2, ca = 7, dr = 2, drat = 0;
        if (sscanf(reg, "%d,%d,%d,%d", &cs, &ca, &dr, &drat) >= 2) {
            if (ca < 0) snprintf(fake_cereg_reply, sizeof fake_cereg_reply, "+CEREG: 3,%d", cs);
            else snprintf(fake_cereg_reply, sizeof fake_cereg_reply, "+CEREG: 3,%d,\"5103\",\"013DE502\",%d", cs, ca);
            fake_dr_reg = dr;
            fake_dr_rat = drat;
            fake_dr_type = (drat == 14 || drat == 19) ? DR_TYPE_LTE : 1;
        }
    }
}
static int fake_state_raw(void)
{
    return __atomic_load_n(&fake_radio_available, __ATOMIC_RELAXED) ?
        (__atomic_load_n(&fake_radio_powered,__ATOMIC_RELAXED)?10:0) : 1;
}
static int fake_state(int slot)
{
    (void)slot;
    if (fake_in_ril > 0)
        __atomic_fetch_add(&fake_reentrant_state_calls, 1, __ATOMIC_RELAXED);
    return fake_state_raw();
}
static void fake_ready(void *unused)
{
    (void)unused;
    __atomic_store_n(&fake_radio_available, 1, __ATOMIC_RELAXED);
    request_refresh(1);
}
static void *fake_dtmf_held;
static struct request *fake_sim_read_held;
static int fake_sim_read_hold_used;
static bool fake_hold_sim_read(struct request *request, const char *stage)
{
    const char *hold=getenv("FLIP_TEST_SIM_READ_HOLD");
    if (request!=&sim_reader.request || !hold || strcmp(hold,stage) ||
        __atomic_exchange_n(&fake_sim_read_hold_used,1,__ATOMIC_ACQ_REL)) return false;
    __atomic_store_n(&fake_sim_read_held,request,__ATOMIC_RELEASE);
    event("TEST SIM read held");
    return true;
}
static void fake_device_reply(void *token) {fake_in_ril++;response(token,0,NULL,0);fake_in_ril--;}
static void *fake_ussd_held, *fake_ussd_cancel_held; static int fake_ussd_cancel_result;
static const char *fake_sim_aid(void)
{
    const char *mode=getenv("FLIP_TEST_SIM_APP");
    if(mode && !strcmp(mode,"cdma"))return "A0000003431002CAFE";
    return mode && (!strcmp(mode,"plain") || !strcmp(mode,"aidless")) ? "":"A0000000871002F17E";
}
/* enabled -1: either power; emergency only with power on. */
static bool fake_radio_power_payload(const void *data, size_t size, int enabled)
{
    const int *args = data;
    if (!args || size != 3 * sizeof *args || (enabled >= 0 && args[0] != enabled) || (args[0] != 0 && args[0] != 1) ||
        args[1] != args[2] || (args[1] != 0 && args[1] != 1) || (args[1] && !args[0])) return false;
    char line[48]; snprintf(line, sizeof line, "TEST radio power args %d,%d,%d", args[0], args[1], args[2]);
    event(line);
    return true;
}
static void fake_radio_power_late(void *token)
{
    __atomic_store_n(&fake_radio_powered, ((struct request *)token)->radio_power[0], __ATOMIC_RELAXED);
    unsolicited(1000, NULL, 0, 0);
}

/* The simulated modem's call-progress indication for call ID: URC 3031, char *[10] as the RIL sends it (+ECPI: id,
 * message, ibt, tch, direction, mode 20 = IMS voice, number (left empty), type, ...). */
static void fake_progress(int id, int message)
{
    char call[12], kind[12]; snprintf(call, sizeof call, "%d", id); snprintf(kind, sizeof kind, "%d", message);
    char *fields[10] = {call, kind, "0", "1", "1", "20", "", "129", "", ""};
    unsolicited(3031, fields, sizeof fields, 0);
}
static void fake_progress_late(void *argument) { long v = (long)argument; fake_progress((int)(v / 1000), (int)(v % 1000)); }
/* AT+TESTCLCCLATE=1: the next empty call list is answered late, after newer lists (two polls in flight). */
static int fake_clcc_late;
static void fake_clcc_late_reply(void *token) { response(token, 0, NULL, 0); }

static void fake_request(int, void *, size_t, void *, int);
static void fake_request_inner(int code, void *data, size_t size, void *token, int slot)
{
    (void)slot;
    static int data_up, call;
    struct request *request = token;
    bool is_test_cmd = code == 60 && data && size >= sizeof(char *) &&
                       *(char *const *)data && !strncmp(*(char *const *)data, "AT+TEST", 7);
    if (!is_test_cmd) {
        __atomic_fetch_add(&fake_ril_total, 1, __ATOMIC_RELAXED);
        if (code == 21) __atomic_fetch_add(&fake_ril_r21, 1, __ATOMIC_RELAXED);
        if (code == 22) __atomic_fetch_add(&fake_ril_r22, 1, __ATOMIC_RELAXED);
        if (code == 60) __atomic_fetch_add(&fake_ril_r60, 1, __ATOMIC_RELAXED);
        if (code == 112) __atomic_fetch_add(&fake_ril_r112, 1, __ATOMIC_RELAXED);
    }
    if (code >= 31 && code <= 36 && request && request->kind == SUPP_SERVICE) {
        /* Call settings: FLIP_TEST_SS=refuse answers every one with INTERNAL_ERR, what the stock RIL returns for
         * a modem answer it has no mapping for (seen on the handset for every query on a Verizon-network line);
         * otherwise call waiting on, caller ID network default, forwarding when unanswered on after 20 s to a test
         * number, and every set accepted. The request's own payload is checked and logged. */
        const char *mode = getenv("FLIP_TEST_SS");
        if (mode && !strcmp(mode, "refuse")) { response(token, 38, NULL, 0); return; }
        char line[96];
        if (code == 33 || code == 34) {
            const struct ss_forward *f = data;
            if (!f || size != sizeof *f) { response(token, 44, NULL, 0); return; }
            snprintf(line, sizeof line, "TEST ss %d status=%d reason=%d class=%d toa=%d seconds=%d number=%s", code,
                     f->status, f->reason, f->service_class, f->toa, f->seconds, f->number ? f->number : "(null)");
        } else if (code == 31) snprintf(line, sizeof line, "TEST ss 31 size=%zu", size);
        else {
            int v[2] = {-1, -1};
            if (!data || (size != sizeof(int) && size != 2 * sizeof(int))) { response(token, 44, NULL, 0); return; }
            memcpy(v, data, size);
            snprintf(line, sizeof line, "TEST ss %d %d,%d", code, v[0], v[1]);
            if (code == 32) clir_fake_saved(v[0]);
        }
        event(line);
        if (code == 35) { int on[2] = {1, 1}; response(token, 0, on, sizeof on); return; }
        if (code == 31) { int clir[2] = {0, 4}; response(token, 0, clir, sizeof clir); return; }
        if (code == 33) {
            const struct ss_forward *q = data;
            static struct ss_forward answer; static struct ss_forward *answers[1] = {&answer};
            answer = (struct ss_forward){.status = q->reason == 2, .reason = q->reason, .service_class = 1, .toa = 145,
                                         .number = q->reason == 2 ? "+15550100123" : NULL, .seconds = q->reason == 2 ? 20 : 0};
            response(token, 0, answers, sizeof answers); return;
        }
        response(token, 0, NULL, 0); return;
    }
    if (code == 22) {                        /* the operator poll: the library's acknowledgement (its counter moves) */
        __atomic_fetch_add(&fake_notify_counter, 1, __ATOMIC_ACQ_REL);
        char *names[3] = {"Test Network", "Test", "311480"};
        response(token, 0, names, sizeof names); return;
    }
    if (code == 1 && request->kind == BOOT) {
        pthread_mutex_lock(&fake_bm_lock);
        int absent = fake_cpin_fail;
        pthread_mutex_unlock(&fake_bm_lock);
        const char *mode = getenv("FLIP_TEST_SIM_APP");
        int card = (absent || (mode && !strcmp(mode, "absent"))) ? 0 : 1;
        response(token, 0, &card, sizeof card);
        return;
    }
    if(code==1 && request->kind==SIM_APP) {
        if (fake_hold_sim_read(request,"application")) return;
        event("TEST sim application query");
        struct sim_card_status card={.card=1,.gsm=0,.cdma=-1,.ims=-1,.count=1};
        card.apps[0]=(struct sim_application_status){.type=2,.state=5,.aid=fake_sim_aid()};
        const char *mode=getenv("FLIP_TEST_SIM_APP");
        if(mode) {
            if(!strcmp(mode,"plain"))card.apps[0].type=1;
            if(!strcmp(mode,"multi")) {
                card.apps[1]=card.apps[0];card.apps[0].type=5;card.apps[0].aid="A0000000871004CAFE";
                card.gsm=1;card.ims=0;card.count=2;
            }
            if(!strcmp(mode,"cdma")) {
                card.apps[1]=card.apps[0];card.apps[1].type=4;card.apps[0].type=5;
                card.gsm=-1;card.cdma=1;card.ims=0;card.count=2;
            }
            if(!strcmp(mode,"absent"))card.card=0;
            if(!strcmp(mode,"bad-index"))card.gsm=8;
            if(!strcmp(mode,"bad-count"))card.count=9;
            if(!strcmp(mode,"aidless"))card.apps[0].aid=NULL;
            if(!strcmp(mode,"bad-aid"))card.apps[0].aid="not-an-AID";
            if(!strcmp(mode,"unknown"))card.apps[0].type=0;
            if(!strcmp(mode,"locked"))card.apps[0].state=2;
        }
        response(token,mode && !strcmp(mode,"error") ? 1:0,&card,
            mode && !strcmp(mode,"truncated") ? sizeof card-1:sizeof card);return;
    }
    if (code==SIM_IO_REQUEST && request->kind==SIM_READ) {
        if (fake_hold_sim_read(request,"file")) return;
        const struct sim_io_request *io=data;
        if (!io || size!=sizeof *io || !io->path || !io->aid || strcmp(io->aid,fake_sim_aid())) {
            response(token,2,NULL,0);return;
        }
        /* The real vendor fails to advance B0/B2 with a non-NULL empty data
         * pointer. Model its missing response for that ABI regression. */
        if (io->data && !*io->data && io->command!=SIM_IO_META) return;
        if (io->data || io->pin2) {response(token,2,NULL,0);return;}
        char line[112];
        snprintf(line,sizeof line,"TEST SIM read %04X %02X %s %d %d %d",(unsigned)io->file,
                 (unsigned)io->command,io->path,io->p1,io->p2,io->p3);
        event(line);
        const char *data_fixture=getenv("FLIP_TEST_SIM_READ_DATA");
        const struct sim_io_result result={0x90,0,data_fixture ? data_fixture:"C1D7"};
        response(token,0,(void *)&result,sizeof result);
        return;
    }
    if (code==53015) {
        const char *apn=data;char line[160];
        int valid=apn && size==sizeof(char *) && apn[0] && strlen(apn)<100;
        snprintf(line,sizeof line,"TEST data retry reset %s",valid ? apn:"invalid");
        event(line);response(token,valid && !getenv("FLIP_TEST_RETRY_RESET_FAIL") ? 0:2,NULL,0);return;
    }
    if (code==53014) {
        int *v=data;int valid=data && size==3*sizeof *v && (v[0]==0 || v[0]==1) &&
            (v[1]==0 || v[1]==1) && (v[2]==0 || v[2]==-2);char line[80];
        if (valid) snprintf(line,sizeof line,"TEST data settings %d %d %d",v[0],v[1],v[2]);
        else snprintf(line,sizeof line,"TEST data settings invalid");
        event(line);response(token,valid && !getenv("FLIP_TEST_DATA_SETTINGS_FAIL") ? 0:2,NULL,0);return;
    }
    if (code==111) {
        struct initial_attach *p=data;
        int valid=p && size==sizeof *p && p->apn && p->protocol && p->roaming_protocol && p->user && p->password;
        for (unsigned i=0;valid && i<7;i++) if (p->reserved[i]) valid=0;
        char line[256];
        /* Synthetic credentials only in host mode; length, not their content. */
        if (valid) snprintf(line,sizeof line,"TEST initial attach apn %s protocol %s/%s auth %d user-bytes %u password-bytes %u tail-zero",
            p->apn,p->protocol,p->roaming_protocol,p->auth,(unsigned)strlen(p->user),(unsigned)strlen(p->password));
        else snprintf(line,sizeof line,"TEST initial attach invalid");
        event(line);response(token,valid && !getenv("FLIP_TEST_IA_FAIL") ? 0:2,NULL,0);return;
    }
    if (code==128) {
        struct data_profile **profiles=data;
        int valid=data && size && size%sizeof *profiles==0;
        for (size_t i=0;valid && i<size/sizeof *profiles;i++) {
            struct data_profile *p=profiles[i];char line[512];
            valid=p && p->apn && p->protocol && p->roaming_protocol && p->user && p->password && p->mvno_type && p->mvno_data;
            if (!valid) break;
            /* Only fixture values, never subscriber credentials. */
            snprintf(line,sizeof line,"TEST profiles %u id %d apn %s protocol %s/%s auth %d type %d limits %d/%d/%d enabled %d masks %u/%u mtu %d mvno %s/%s timer %d",
                (unsigned)i,p->id,p->apn,p->protocol,p->roaming_protocol,p->auth,p->type,p->max_conns_time,p->max_conns,p->wait_time,p->enabled,p->types,p->bearer,p->mtu,p->mvno_type,p->mvno_data,p->inactive_timer);
            event(line);
        }
        response(token,valid && !getenv("FLIP_TEST_PROFILES_FAIL") ? 0:2,NULL,0);return;
    }
    if (code==90 || code==91) {
        char line[512]="TEST alert activation";size_t used;
        if (code==91) snprintf(line,sizeof line,"TEST alert activation %d",data && size==sizeof(int) ? *(int *)data:-1);
        else {
            struct cb_config **list=data;used=(size_t)snprintf(line,sizeof line,"TEST alert channels");
            int valid=data && size && size%sizeof *list==0;
            for (size_t i=0;valid && i<size/sizeof *list && used<sizeof line-32;i++)
                used+=(size_t)snprintf(line+used,sizeof line-used," %d-%d/%d-%d/%d",list[i]->from,list[i]->to,list[i]->from_scheme,list[i]->to_scheme,list[i]->selected);
            if (!valid) snprintf(line,sizeof line,"TEST alert channels invalid");
        }
        event(line);
        if (getenv("FLIP_TEST_CB_DELAY") && code==90) {
            struct timeval delay={.tv_usec=100000};later(fake_device_reply,token,&delay);return;
        }
        response(token,getenv("FLIP_TEST_CB_FAIL") && atoi(getenv("FLIP_TEST_CB_FAIL"))==code ? 2:0,NULL,0);return;
    }
    if (code==21) {
        if (__atomic_exchange_n(&fake_dr_hold_next, 0, __ATOMIC_ACQ_REL)) {
            __atomic_store_n(&fake_dr_held, token, __ATOMIC_RELEASE);
            event("TEST data registration held");
            return;
        }
        pthread_mutex_lock(&fake_bm_lock);
        int dr_reg = fake_dr_reg, dr_rat = fake_dr_rat, dr_type = fake_dr_type, dr_err = fake_dr_error;
        int mcc = fake_mcc, earfcn = fake_earfcn;
        pthread_mutex_unlock(&fake_bm_lock);
        if (dr_err) { response(token, dr_err, NULL, 0); return; }
        unsigned char bytes[DR_RESPONSE_LEN]={0};
        memcpy(bytes,&dr_reg,4);
        memcpy(bytes+4,&dr_rat,4);
        memcpy(bytes+0x10,&dr_type,4);
        memcpy(bytes+0x18,&mcc,4);
        memcpy(bytes+0x30,&earfcn,4);
        response(token,0,bytes,sizeof bytes);return;
    }
    if (code==102) {
        int valid=data && size==sizeof(int) && (*(int *)data==0 || *(int *)data==1);
        char line[64];snprintf(line,sizeof line,"TEST SMS memory %d",valid ? *(int *)data:-1);event(line);
        const char *failure=getenv("FLIP_TEST_MEMORY_FAIL_FILE");
        FILE *f=failure ? fopen(failure,"r"):NULL;int fail=-1;
        if (f) {if (fscanf(f,"%d",&fail)!=1) fail=-1;fclose(f);}
        response(token,valid && *(int *)data!=fail ? 0:2,NULL,0);return;
    }
    if (code==138 || code==139) {
        int *v=data;int valid=data && size==(code==139 ? 1:2)*sizeof(int) &&
            (code==139 ? v[0]>=0 && v[0]<=127:v[0]>=0 && v[0]<=2 && (v[1]==0 || v[1]==1));
        char line[96];snprintf(line,sizeof line,"TEST device request %d %d %d",code,v ? v[0]:-1,code==138 && v ? v[1]:-1);event(line);
        const char *failure=getenv("FLIP_TEST_DEVICE_FAIL");
        if (valid && code==138 && v[0]!=2 && getenv("FLIP_TEST_DEVICE_UNSUPPORTED")) {response(token,6,NULL,0);return;}
        const char *hang=getenv("FLIP_TEST_DEVICE_HANG");
        if (hang && atoi(hang)==code) return;
        if (getenv("FLIP_TEST_DEVICE_DELAY")) {struct timeval delay={.tv_usec=100000};later(fake_device_reply,token,&delay);return;}
        response(token,valid && !(failure && atoi(failure)==code) ? 0:2,NULL,0);return;
    }
    if (request->kind == BOOT && (code == 23 || code == 123 || code == 57556)) {
        if (code == 57556) { event("TEST boot SMS ready"); return; }
        bool valid = (code == 23 ? fake_radio_power_payload(data, size, -1) && !((int *)data)[1] :
                      data && size == sizeof(int) && *(int *)data == 1) && fake_state_raw() != 1;
        if (valid && code==23) __atomic_store_n(&fake_radio_powered,((int *)data)[0],__ATOMIC_RELAXED);
        event(code == 23 ? "TEST boot radio power" : "TEST boot data allow");
        response(token, valid ? 0 : 2, NULL, 0); return;
    }
    if (code==49) {
        const char *digit=data;
        if (!digit || size!=sizeof(char *) || !digit[0] || digit[1] || !strchr("0123456789*#",digit[0])) {
            event("TEST invalid DTMF ABI");response(token,2,NULL,0);return;
        }
        char line[32];
        snprintf(line,sizeof line,"TEST DTMF start %c",digit[0]);event(line);
        const char *mode=getenv("FLIP_TEST_DTMF");
        if (mode && !strcmp(mode,"hold")) {
            __atomic_store_n(&fake_dtmf_held,token,__ATOMIC_RELEASE);return;
        }
        response(token,mode && !strcmp(mode,"reject") ? 2:0,NULL,0);return;
    }
    if (code==50) {
        event("TEST DTMF stop");
        response(token,data || size?2:0,NULL,0);return;
    }
    /* Simulated calls: fake_calls[x] is the +CLCC state of call x (0 active, 1 held, 4 ringing, 5 waiting), -1 none.
     * Set with AT+TESTCALLS=<x>:<state>,...; AT+TESTCALLREFUSED=1 makes the radio refuse every call action. */
    static int fake_calls[8] = {-1, -1, -1, -1, -1, -1, -1, -1}, fake_call_refused, fake_incoming[8];
    /* AT+TESTCALLHOLD=1: the next raw ATH, AT+CHLD=1x or ATA acts on the call at once, but its reply waits for
     * AT+TESTCALLREPLY=<error> (a late reply, possibly after the next call rang); a held ATA connects the call
     * only when that reply is a success. */
    static int fake_call_hold, fake_held_answer, fake_hold_ignored; static void *fake_call_held;
    /* AT+TESTIMSCALLS=1: the calls are VoLTE, as on the handset: +CLCC lists them in mode 20 and keeps a held one
     * active (stat 0); the modem's hold is fake_ims_held, told by the call-progress indication 3031 (131 held, 132
     * active): a new call gets 0 (incoming) or 130 (dialled), an ended one 133. =2: VoLTE calls whose setup this
     * adapter never saw (it restarted mid-call): no indications until a hold or resume; AT+TESTIMSHELD=<x>: the
     * modem holds call x. AT+TESTIMSHOLD=<how> answers 2084/2085 as: before (the indication, then the reply 0:
     * the RIL replies only after the modem's +ECCTRL result, handset order), after (the reply, the indication 100
     * ms later), none (reply 0, nothing done, no indication), refused (reply 0, the indication of the unchanged
     * state), error (reply 501: +ECCTRL error 1000), ended (the call ends: 133, then 501, as RtcCallController
     * answers a pending hold of a call that disconnects), gone (133 and reply 0 while +CLCC still lists the call).
     * AT+TESTECPI=<id>,<message> sends one indication. */
    static int fake_ims, fake_ims_held[8]; static char fake_ims_hold[16] = "before";
    if (code == 2084 || code == 2085) {             /* IMS HOLD_CALL / RESUME_CALL, int[1] call id (AT+ECCTRL) */
        int index = data && size == sizeof(int) ? *(const int *)data : 0, from = code == 2084 ? 0 : 1;
        char line[64]; snprintf(line, sizeof line, "TEST call action %d %d", code, index); event(line);
        if (fake_ims) {
            int done = from ? 132 : 131;
            if (fake_call_refused || index < 1 || index > 7 || fake_calls[index] != 0 || fake_ims_held[index] != from ||
                !strcmp(fake_ims_hold, "error")) { response(token, fake_call_refused ? 2 : 501, NULL, 0); return; }
            if (!strcmp(fake_ims_hold, "ended")) {
                fake_calls[index] = -1; fake_ims_held[index] = 0; fake_progress(index, 133); response(token, 501, NULL, 0); return;
            }
            if (!strcmp(fake_ims_hold, "refused")) { fake_progress(index, from ? 131 : 132); response(token, 0, NULL, 0); return; }
            if (!strcmp(fake_ims_hold, "gone")) { fake_progress(index, 133); response(token, 0, NULL, 0); return; }
            if (strcmp(fake_ims_hold, "none")) fake_ims_held[index] = !from;
            if (!strcmp(fake_ims_hold, "before")) fake_progress(index, done);
            response(token, 0, NULL, 0);
            if (!strcmp(fake_ims_hold, "after")) {
                struct timeval delay = {.tv_usec = 100000}; later(fake_progress_late, (void *)(long)(index * 1000 + done), &delay);
            }
            return;
        }
        if (fake_call_refused || index < 1 || index > 7 || fake_calls[index] != from) { response(token, 2, NULL, 0); return; }
        if (!fake_hold_ignored) fake_calls[index] = !from;   /* AT+TESTHOLDIGNORED=1: acknowledged, not done (handset) */
        response(token, 0, NULL, 0); return;
    }
    if (code == 23 && request->kind == RADIO_POWER) {
        /* Airplane mode: FLIP_TEST_RADIO_POWER = error (RIL error 2), hang (no reply), lie (OK, state unchanged),
         * late (OK, state 100 ms later), off-error (error only when switching off), on-error (only on). */
        if (!fake_radio_power_payload(data, size, -1)) { response(token, 2, NULL, 0); return; }
        const char *mode = getenv("FLIP_TEST_RADIO_POWER");
        const char *path = getenv("FLIP_TEST_RADIO_POWER_FILE");     /* a mode that can change while running */
        char changing[16] = "";
        FILE *f = path ? fopen(path, "r") : NULL;
        if (f) { if (!fgets(changing, sizeof changing, f)) changing[0] = 0; fclose(f); changing[strcspn(changing, "\n")] = 0; mode = changing; }
        int on = ((int *)data)[0];
        if (mode && !strcmp(mode, "hang")) return;
        if (mode && (!strcmp(mode, "error") || (!strcmp(mode, on ? "on-error" : "off-error")))) { response(token, 2, NULL, 0); return; }
        if (mode && !strcmp(mode, "lie")) { response(token, 0, NULL, 0); return; }
        if (mode && !strcmp(mode, "late")) {
            response(token, 0, NULL, 0);
            struct timeval delay = {.tv_usec = 100000}; later(fake_radio_power_late, token, &delay); return;
        }
        __atomic_store_n(&fake_radio_powered, on, __ATOMIC_RELAXED);
        response(token, 0, NULL, 0);
        unsolicited(1000, NULL, 0, 0);
        return;
    }
    if (code == 2019) {
        event("TEST hang up all");
        for (int x = 0; x < 8; x++) fake_calls[x] = -1;
        __atomic_store_n(&call, 0, __ATOMIC_RELAXED);
        response(token, getenv("FLIP_TEST_HANGUP_FAIL") ? 2 : 0, NULL, 0); return;
    }
    if (code == 2082 || code == 129 || code == 23) {
        char message[64]; snprintf(message, sizeof message, "TEST shutdown request %d", code); event(message);
        bool valid = code == 129 ? !data && !size : code == 23 ? fake_radio_power_payload(data, size, 0) :
            data && size == sizeof(int) && *(int *)data == 1;
        if (!valid) { response(token, 2, NULL, 0); return; }
        const char *mode = getenv("FLIP_TEST_SHUTDOWN");
        if (mode && ((!strcmp(mode, "radio-timeout") && code == 23) ||
                     (!strcmp(mode, "dereg-timeout") && code == 2082) ||
                     !strcmp(mode, "no-replies"))) return;
        response(token, mode && !strcmp(mode, "modem-error") && code == 129 ? 2 : 0, NULL, 0);
        if (code == 2082 && !(mode && !strcmp(mode, "no-dereg-event"))) unsolicited(3052, NULL, 0, 0);
        return;
    }
    if (code == 29 || code == 30) {
        /* Simulated network: *225# answers at once, *100# asks a question and answers the reply, *0# is refused. */
        static int asked;
        const char *text = code == 29 ? data : "";
        /* The simulated network logs what reached it; codes are not secrets, answers are never logged. */
        char line[256]; snprintf(line, sizeof line, code == 29 ? "TEST service code %.200s" : "TEST service code cancel%s", text);
        event(line);
        /* *300# is accepted but not answered until AT+TESTUSSDFINISH=<error>: a send that is still pending.
         * AT+TESTUSSDCANCEL=<error> sets the result of the next cancel; 9 means the cancel is never answered. */
        if (code == 29 && !strcmp(text, "*300#")) {
            const char *gate=getenv("FLIP_TEST_USSD_SUBMIT_GATE");
            while(gate && access(gate,F_OK)==0)usleep(1000);
            __atomic_store_n(&fake_ussd_held, token, __ATOMIC_RELEASE); return;
        }
        if (code == 30) {
            int result = __atomic_exchange_n(&fake_ussd_cancel_result, 0, __ATOMIC_ACQ_REL);
            if(!result)asked = 0;
            if (result==8) {__atomic_store_n(&fake_ussd_cancel_held,token,__ATOMIC_RELEASE);return;}
            if (result != 9) response(token, result, NULL, 0);
            return;
        }
        int refused = code == 29 && !strcmp(text, "*0#");
        response(token, refused ? 2 : 0, NULL, 0);
        if (refused) return;
        char *fields[2];
        if (asked) { asked = 0; fields[0] = "0"; fields[1] = !strcmp(text, "1") ? "Balance: $5.00" : "Invalid choice"; }
        else if (!strcmp(text, "*100#")) { asked = 1; fields[0] = "1"; fields[1] = "1 Balance\n2 Data"; }
        else if (!strcmp(text, "*225#")) { fields[0] = "0"; fields[1] = "Balance: $12.34\nExpires 12/01"; }
        else { fields[0] = "4"; fields[1] = NULL; }
        unsolicited(1006, fields, sizeof fields, 0);
        return;
    }
    if (code == 11013) {
        event("TEST text callback mode exit request");
        response(token, getenv("FLIP_TEST_SCBM_FAIL") ? 2 : 0, NULL, 0);
        if (!getenv("FLIP_TEST_SCBM_FAIL")) unsolicited(12005, NULL, 0, 0);
        return;
    }
    if (code == 99) {
        event("TEST callback mode exit request");
        response(token, getenv("FLIP_TEST_ECBM_FAIL") ? 2 : 0, NULL, 0);
        if (!getenv("FLIP_TEST_ECBM_FAIL")) unsolicited(1033, NULL, 0, 0);
        return;
    }
    if (code == 2 || code == 3 || code == 6 || code == 42 || code == 43) {
        /* Simulated SIM: PIN 1234, PUK 12345678, 3 PIN and 10 PUK attempts. Codes are never written to the events. */
        static char pin[9] = "1234"; static int tries = 3, puk_tries = 10, locked = 1;
        char **f = data; int n = (int)(size / sizeof(char *)), left = tries, error = 0;
        char line[64]; snprintf(line, sizeof line, "TEST sim code request %d fields=%d", code, n); event(line);
        int expected=code==42 ? 4:code==43 ? 5:code==2 ? 2:3;
        if(!f || size!=(size_t)expected*sizeof(char *) || !f[n-1] || strcmp(f[n-1],fake_sim_aid()) ||
           ((code==42 || code==43) && (!f[0] || strcmp(f[0],"SC") || !f[code==42 ? 2:3] || strcmp(f[code==42 ? 2:3],"7")))) {
            response(token,43,NULL,0);return;
        }
        if(code==42 && getenv("FLIP_TEST_SIM_APP") && !strcmp(getenv("FLIP_TEST_SIM_APP"),"aidless")) {response(token,43,NULL,0);return;}
        if (code == 42) {
            const char *mode=getenv("FLIP_TEST_SIM_APP");
            left=mode && !strcmp(mode,"bad-lock-status") ? 2:locked;
        }
        else if (code == 3) {
            if (n != 3 || strcmp(f[0], "12345678")) { error = 3; if (puk_tries) puk_tries--; left = puk_tries; }
            else { snprintf(pin, sizeof pin, "%s", f[1]); tries = 3; puk_tries = 10; left = 3; }
        } else {
            const char *given = code == 43 ? f[2] : f[0];
            if (!tries) { error = 3; left = 0; }                       /* blocked: only the PUK helps */
            else if (strcmp(given, pin)) { error = 3; tries--; left = tries; }
            else {
                tries = 3; left = 3;
                if (code == 6) snprintf(pin, sizeof pin, "%s", f[1]);
                if (code == 43) locked = f[1][0] == '1';
            }
        }
        response(token, error, &left, sizeof left);
        return;
    }
    if (code == 2016) {
        int *values = data;
        int valid = size == 4 * sizeof(int) && values[0] == 0 && values[1] == 1 && values[2] == 101 && values[3] == -1;
        event(valid ? "TEST incoming permission accepted" : "TEST incoming permission invalid");
        if (valid) __atomic_store_n(&call, 2, __ATOMIC_RELAXED);
        response(token, valid ? 0 : 2, NULL, 0); return;
    }
    if (code == 70 || code == 71 || code == 103) {
        char line[1400];
        if (code == 70) snprintf(line, sizeof line, "TEST toolkit response %s%s", size == sizeof(char *) ? "" : "BAD-LENGTH ", data ? (const char *)data : "");
        else if (code == 71) snprintf(line, sizeof line, "TEST toolkit call decision %d", data && size == sizeof(int) ? *(int *)data : -1);
        else snprintf(line, sizeof line, "TEST toolkit service running");
        event(line);
        response(token, 0, NULL, 0); return;
    }
    if (code == 25) {
        struct sms_result result = {.reference = 73};
        response(token, size == 2 * sizeof(char *) ? 0 : 2, &result, sizeof result); return;
    }
    if (code == 27 || code == 57) {
        if (code == 27) {
            char **values = data;
            if (size != 16 * sizeof(char *) || strcmp(values[15], "1")) { response(token, 2, NULL, 0); return; }
            __atomic_store_n(&data_up, 1, __ATOMIC_RELAXED);
        }
        struct data_result result = {.status = 0, .retry = -1, .cid = 3, .active = 2,
            .type = "IPV4V6", .interface = "ccmni7", .addresses = "192.0.2.2/32 2001:db8::2/64",
            .dns = "192.0.2.53", .gateways = "192.0.2.1", .pcscf = "", .mtu = 1428};
        int up = __atomic_load_n(&data_up, __ATOMIC_RELAXED);
        response(token, 0, up ? &result : NULL, up ? sizeof result : 0); return;
    }
    if (code == ECC_REQUEST) {
        const struct ecc_request_data *e = data; char line[128];
        int valid = e && size == sizeof *e && e->dial && e->dial->address && !e->dial->uus;
        snprintf(line, sizeof line, "TEST emergency dial %s category=%d routing=%d testing=%d",
                 valid ? e->dial->address : "invalid", valid ? e->category : -1, valid ? e->routing : -1, valid ? e->testing : -1);
        event(line);
        const char *gate = getenv("FLIP_TEST_ECC_SUBMIT_GATE");
        long long until = milliseconds() + 3000;
        while (gate && access(gate, F_OK) == 0 && milliseconds() < until) usleep(1000);
        if (getenv("FLIP_TEST_ECC_REFUSED")) valid = 0;
        if (valid) __atomic_store_n(&call, 1, __ATOMIC_RELAXED);
        response(token, valid ? 0 : 2, NULL, 0); return;
    }
    if (code == 41) __atomic_store_n(&data_up, 0, __ATOMIC_RELAXED);
    if (code == 60) {
        char **args = data;
        if (!strcmp(args[0],"AT+TESTSMSREADY")) unsolicited(3012,NULL,0,0);
        if (!strncmp(args[0],"AT+TESTRINGBACK=",16)) { int on=args[0][16]=='1'; unsolicited(1029,&on,sizeof on,0); }
        if (!strncmp(args[0],"AT+TESTUSSD=",12) && args[0][12] && args[0][13]==',') {
            char type[2]={args[0][12],0}; char *fields[2]={type,(char *)args[0]+14}; unsolicited(1006,fields,sizeof fields,0);
        }
        if (!strncmp(args[0],"AT+TESTUSSDCANCEL=",18)) __atomic_store_n(&fake_ussd_cancel_result,args[0][18]-'0',__ATOMIC_RELEASE);
        if (!strncmp(args[0],"AT+TESTUSSDCANCELFINISH=",sizeof("AT+TESTUSSDCANCELFINISH=")-1)) {
            void *held=__atomic_exchange_n(&fake_ussd_cancel_held,NULL,__ATOMIC_ACQ_REL);
            if(held)response(held,args[0][sizeof("AT+TESTUSSDCANCELFINISH=")-1]-'0',NULL,0);
        }
        if (!strncmp(args[0],"AT+TESTUSSDFINISH=",18)) {
            void *held=__atomic_exchange_n(&fake_ussd_held,NULL,__ATOMIC_ACQ_REL);
            if (held) {
                response(held,args[0][18]-'0',NULL,0);
                if (args[0][18]=='0') { char *fields[2]={"0","Late answer"}; unsolicited(1006,fields,sizeof fields,0); }
            }
        }
        if (!strcmp(args[0],"AT+TESTUSSDBAD")) { char *fields[2]={"9","x"}; unsolicited(1006,fields,sizeof fields,0); unsolicited(1006,fields,sizeof(char *),0); }
        if (!strncmp(args[0],"AT+TESTRADIO=",13)) {
            __atomic_store_n(&fake_radio_powered,args[0][13]=='1',__ATOMIC_RELAXED);
            unsolicited(1000,NULL,0,0);
        }
        if (!strncmp(args[0],"AT+TESTCB=",sizeof("AT+TESTCB=")-1)) {
            unsigned char page[CB_PAGE_MAX+8];size_t n=0;const char *hex=args[0]+sizeof("AT+TESTCB=")-1;
            for (unsigned value;n<sizeof page && 2*n+1<strlen(hex) && sscanf(hex+2*n,"%2x",&value)==1;n++) page[n]=(unsigned char)value;
            unsolicited(1021,page,n,0);
        }
        if (!strncmp(args[0],"AT+TESTETWS=",sizeof("AT+TESTETWS=")-1)) {
            /* type,id,serial[,security hex]; "short" sends a truncated struct */
            static char security[160];struct etws_notification n={0,0,0,"00101",NULL};security[0]=0;
            const char *text=args[0]+sizeof("AT+TESTETWS=")-1;
            if (!strcmp(text,"short")) unsolicited(3010,&n,sizeof n-1,0);
            else {
                if (sscanf(text,"%d,%d,%d,%159s",&n.warning_type,&n.message_id,&n.serial,security)==4) n.security=security;
                unsolicited(3010,&n,sizeof n,0);
            }
        }
        if (request->kind==DEVICE_POLICY && request->call_approval[0]==5) {
            char line[96];snprintf(line,sizeof line,"TEST cellular SAR %s",args[0]);event(line);
        }
        if (!strncmp(args[0],"AT+TESTBEARER=",sizeof("AT+TESTBEARER=")-1)) {
            struct data_result bearer={.active=2};
            unsolicited(1010,&bearer,args[0][sizeof("AT+TESTBEARER=")-1]=='1' ? sizeof bearer:0,0);
        }
        if (!strcmp(args[0],"AT+TESTRETRYRESET")) unsolicited(3059,NULL,0,0);
        if (!strncmp(args[0],"AT+TESTEARFCN=",sizeof("AT+TESTEARFCN=")-1)) fake_earfcn=atoi(args[0]+sizeof("AT+TESTEARFCN=")-1);
        if (!strncmp(args[0],"AT+TESTSIGNAL=",sizeof("AT+TESTSIGNAL=")-1)) {
            int ss,p,q,n;
            if (sscanf(args[0]+sizeof("AT+TESTSIGNAL=")-1,"%d,%d,%d,%d",&ss,&p,&q,&n)==4) {
                int values[27];for (unsigned i=0;i<27;i++) values[i]=INT_MAX;
                values[0]=99;values[8]=ss;values[9]=p;values[10]=q;values[11]=n;
                unsolicited(1009,values,sizeof values,0);
            }
        }
        if (!strncmp(args[0],"AT+TESTMCC=",sizeof("AT+TESTMCC=")-1)) fake_mcc=atoi(args[0]+sizeof("AT+TESTMCC=")-1);
        if (!strncmp(args[0],"AT+TESTCLOCK=",13)) {pthread_mutex_lock(&mutex);nitz_test_clock=atoll(args[0]+13);pthread_mutex_unlock(&mutex);}
        if (!strncmp(args[0],"AT+TESTNITZ=",sizeof("AT+TESTNITZ=")-1)) {
            const char *text=args[0]+sizeof("AT+TESTNITZ=")-1;unsolicited(1008,text,strlen(text),0);
        }
        if (!strcmp(args[0],"AT+TESTMODEMRESET")) {unsolicited(1047,NULL,0,0);return;}
        if (!strncmp(args[0],"AT+EFUN=",8)) {     /* raw stock power command: RF follows it, as on the modem */
            __atomic_store_n(&fake_radio_powered,strcmp(args[0]+8,"0")!=0,__ATOMIC_RELAXED);
            response(token,0,NULL,0);unsolicited(1000,NULL,0,0);return;
        }
        if (!strcmp(args[0], "ATD123;")) __atomic_store_n(&call, 1, __ATOMIC_RELAXED);
        if (!strcmp(args[0], "ATH")) {
            event("TEST modem ATH"); __atomic_store_n(&call, 0, __ATOMIC_RELAXED); for (int x = 0; x < 8; x++) fake_calls[x] = -1;
            if (fake_call_hold && !fake_call_held) { fake_call_held = token; return; }   /* acted on; reply later */
        }
        if (!strncmp(args[0], "AT+CHLD=1", 9) && args[0][9] >= '1' && args[0][9] <= '7' && !args[0][10]) {
            char line[48]; snprintf(line, sizeof line, "TEST modem %s", args[0]); event(line);
            int x = args[0][9] - '0';                            /* the modem refuses a call it does not have */
            if (fake_call_refused || fake_calls[x] < 0) { response(token, 2, NULL, 0); return; }
            fake_calls[x] = -1;
            if (fake_call_hold && !fake_call_held) { fake_call_held = token; return; }
        }
        if (!strcmp(args[0], "ATA")) {
            event("TEST modem ATA");                    /* held: the call connects only with the reply */
            if (fake_call_hold && !fake_call_held) { fake_call_held = token; fake_held_answer = 1; return; }
            for (int x = 1; x < 8; x++) if (fake_calls[x] >= 4) fake_calls[x] = 0;
        }
        if (!strncmp(args[0], "AT+TESTCALLHOLD=", 16)) fake_call_hold = args[0][16] == '1';
        if (!strncmp(args[0], "AT+TESTHOLDIGNORED=", 19)) fake_hold_ignored = args[0][19] == '1';
        if (!strncmp(args[0], "AT+TESTIMSCALLS=", 16)) fake_ims = args[0][16] - '0';
        if (!strncmp(args[0], "AT+TESTIMSHELD=", 15) && args[0][15] >= '1' && args[0][15] <= '7') fake_ims_held[args[0][15] - '0'] = 1;
        if (!strncmp(args[0], "AT+TESTIMSHOLD=", 15)) snprintf(fake_ims_hold, sizeof fake_ims_hold, "%s", args[0] + 15);
        if (!strncmp(args[0], "AT+TESTECPI=", 12)) {
            const char *how = args[0] + 12; int id, message; char *two[2] = {"1", "131"};
            if (sscanf(how, "%d,%d", &id, &message) == 2) fake_progress(id, message);
            else if (!strcmp(how, "short")) unsolicited(3031, two, sizeof two[0], 0);
            else if (!strcmp(how, "odd")) unsolicited(3031, two, sizeof two - 1, 0);
            else if (!strcmp(how, "null")) unsolicited(3031, NULL, sizeof two, 0);
            else if (!strcmp(how, "text")) { two[0] = "x"; unsolicited(3031, two, sizeof two, 0); }
            else if (!strcmp(how, "rfx")) unsolicited(52064, two, sizeof two, 0);
        }
        if (!strncmp(args[0], "AT+TESTCALLREPLY=", 17)) {           /* the held reply: 0 success, else that error */
            void *held = fake_call_held; int error = atoi(args[0] + 17); fake_call_held = NULL;
            if (held && fake_held_answer && !error) for (int x = 1; x < 8; x++) if (fake_calls[x] >= 4) fake_calls[x] = 0;
            fake_held_answer = 0;
            if (held) response(held, error, NULL, 0);
        }
        if (!strcmp(args[0],"AT+TESTSIMCHANGE")) unsolicited(1019,NULL,0,0);
        if (!strncmp(args[0],"AT+TESTRESTOREDONE=",19)) {
            pthread_mutex_lock(&mutex);void (*done)(int)=fake_restore_done;fake_restore_done=NULL;pthread_mutex_unlock(&mutex);
            if (done) {event("TEST restore finished");done(atoi(args[0]+19)<<8);}
        }
        if (!strcmp(args[0],"AT+TESTSIMREADREPLY")) {
            struct request *held=__atomic_exchange_n(&fake_sim_read_held,NULL,__ATOMIC_ACQ_REL);
            if (held && held->kind==SIM_APP) fake_request(1,NULL,0,held,0);
            else if (held) fake_request(SIM_IO_REQUEST,&sim_reader.io,sizeof sim_reader.io,held,0);
        }
        if (!strcmp(args[0],"AT+TESTDTMFREPLY")) {
            void *held=__atomic_exchange_n(&fake_dtmf_held,NULL,__ATOMIC_ACQ_REL);
            if (held) response(held,0,NULL,0);
            response(token,held?0:2,NULL,0);return;
        }
        if (!strncmp(args[0], "AT+TESTCALLS=", 13)) {
            int before[8]; memcpy(before, fake_calls, sizeof before);
            for (int x = 0; x < 8; x++) fake_calls[x] = -1;
            for (const char *p = args[0] + 13; p[0] >= '1' && p[0] <= '7' && p[1] == ':' && p[2] >= '0' && p[2] <= '5'; p += p[3] == ',' ? 4 : 3) {
                fake_calls[p[0] - '0'] = p[2] - '0'; fake_incoming[p[0] - '0'] = p[2] >= '4';   /* answered: still incoming */
            }
            for (int x = 1; x < 8 && fake_ims; x++) {                  /* a call listed before and now is the same call */
                if ((before[x] < 0) == (fake_calls[x] < 0)) continue;
                fake_ims_held[x] = 0;
                if (fake_ims == 1) fake_progress(x, fake_calls[x] < 0 ? 133 : fake_incoming[x] ? 0 : 130);
            }
        }
        if (!strncmp(args[0], "AT+TESTCALLREFUSED=", 19)) fake_call_refused = args[0][19] == '1';
        if (!strcmp(args[0], "AT+TESTCLCCLATE=1")) fake_clcc_late = 1;
        if (!strncmp(args[0], "AT+TESTSSN=", 11)) {
            struct { int type, code, index, numbering; char *number; } notice = {0, 0, 0, 129, "+15550100100"};
            if (sscanf(args[0] + 11, "%d,%d", &notice.type, &notice.code) == 2) unsolicited(1011, &notice, sizeof notice, 0);
            else unsolicited(1011, &notice, sizeof(int), 0);                     /* a truncated one */
        }
        if (!strcmp(args[0], "AT+CLCC")) {
            int listed = 0; char rows[8][96], *lines[8];   /* per reply: two polls answer at once (a shared buffer
                                                             * was rewritten under the other reply: an empty line) */
            for (int x = 1; x < 8; x++) if (fake_calls[x] >= 0) {
                snprintf(rows[listed], sizeof rows[0], "+CLCC: %d,%d,%d,%d,0,\"555010010%d\",129", x, fake_incoming[x], fake_calls[x],
                         fake_ims ? 20 : 0, x);
                lines[listed] = rows[listed]; listed++;
            }
            if (fake_clcc_late && !listed) {        /* AT+TESTCLCCLATE=1: this "no calls" reply comes 300 ms late */
                fake_clcc_late = 0;
                struct timeval delay = {.tv_usec = 300000}; later(fake_clcc_late_reply, token, &delay); return;
            }
            if (listed) { response(token, 0, lines, (size_t)listed * sizeof lines[0]); return; }
            int active = __atomic_load_n(&call, __ATOMIC_RELAXED);
            char *line = active == 2 ? "+CLCC: 1,1,4,20,0,\"123\",129" : "+CLCC: 1,0,2,20,0,\"123\",129";
            response(token, 0, active ? &line : NULL, active ? sizeof line : 0);
            return;
        }
        if (!strncmp(args[0], "AT+TESTSTK=", 11)) {
            const char *hex = args[0] + 11;
            if (!strcmp(hex, "call")) stk_unsolicited(1015, NULL, 0, 0);
            else stk_unsolicited(1013, hex, strlen(hex), 0);
        }
        if (!strcmp(args[0], "AT+TESTINCOMING") || !strcmp(args[0], "AT+TESTBADINCOMING")) {
            const char *fields[] = {"1", "123", "129", "20", "101", "", "", "0"};
            if (!strcmp(args[0], "AT+TESTBADINCOMING")) fields[4] = "bad";
            unsolicited(3015, fields, sizeof fields, 0);
        }
        if (!strncmp(args[0], "AT+TESTLINE=", 12)) {
            char *line = args[0] + 12;
            response(token, 0, &line, sizeof line); return;
        }
        if (!strncmp(args[0], "AT+TESTECC=", 11)) {
            /* comma-separated numbers; "number/category" sets the category; "bad" = malformed size */
            static char numbers[8][20]; struct ecc_ril_entry list[8]; size_t count = 0;
            const char *p = args[0] + 11;
            while (*p && count < 8) {
                size_t n = strcspn(p, ","); if (n >= sizeof numbers[0]) n = sizeof numbers[0] - 1;
                memcpy(numbers[count], p, n); numbers[count][n] = 0;
                char *slash = strchr(numbers[count], '/');
                list[count] = (struct ecc_ril_entry){numbers[count], "", "", slash ? (uint32_t)atoi(slash + 1) : 0, 0, 8};
                if (slash) *slash = 0;
                count++; p += n; if (*p == ',') p++;
            }
            int bad = !strcmp(args[0] + 11, "bad");
            unsolicited(ECC_LIST_URC, list, bad ? sizeof list[0] - 1 : count * sizeof list[0], 0);
        }
        if (!strcmp(args[0], "AT+TESTSMS")) {
            const char pdu[] = "00000A9121436587090000621115221000000548E8329BFD";
            unsolicited(1003, pdu, sizeof pdu - 1, 0);
        }
        if (!strncmp(args[0], "AT+TESTSMS=", 11)) unsolicited(1003, args[0] + 11, strlen(args[0] + 11), 0);   /* a given PDU */
        if (!strncmp(args[0], "AT+TESTECBM=", 12)) unsolicited(args[0][12] == '1' ? 1024 : 1033, NULL, 0, 0);
        if (!strncmp(args[0], "AT+TESTSCBM=", 12)) unsolicited(args[0][12] == '1' ? 12004 : 12005, NULL, 0, args[0][13] == 's' ? 1 : 0);
        if (!strcmp(args[0], "AT+TESTLTE")) {
            const int signal[] = {99, 99, -1, -1, -1, -1, -1, 99, 103};
            unsolicited(1009, signal, sizeof signal, 0);
        }
        if (!strncmp(args[0], "AT+TESTMWI=", 11)) {
            /* <index>,<total>,<data>: one stock URC 3098 part */
            char index[8] = "", total[8] = ""; const char *p = args[0] + 11;
            size_t n = strcspn(p, ","); if (n < sizeof index) memcpy(index, p, n);
            p += n + (p[n] == ','); n = strcspn(p, ","); if (n < sizeof total) memcpy(total, p, n);
            p += n + (p[n] == ',');
            const char *fields[] = {"0", "3", index, total, p, "0"};
            unsolicited(MWI_URC, fields, sizeof fields, 0);
        }
        if (!strcmp(args[0], "AT+TESTMTKLTE")) {
            const int signal[27] = {99, 99, 2147483647, 2147483647, 2147483647,
                2147483647, 2147483647, 2147483647, 17, 92};
            unsolicited(1009, signal, sizeof signal, 0);
        }
        if (!strcmp(args[0], "AT+TESTBOOTSTATE")) {
            char state_json[352];
            bm_test_format_state(state_json, sizeof state_json,
                __atomic_load_n(&fake_reentrant_state_calls, __ATOMIC_RELAXED));
            char *line = state_json;
            response(token, 0, &line, sizeof line);
            return;
        }
        if (!strcmp(args[0], "AT+TESTRILCOUNTS")) {
            char counts[192];
            snprintf(counts, sizeof counts, "{\"total\":%u,\"r21\":%u,\"r22\":%u,\"retries\":%u,\"r60\":%u,\"r112\":%u}",
                __atomic_load_n(&fake_ril_total, __ATOMIC_RELAXED),
                __atomic_load_n(&fake_ril_r21, __ATOMIC_RELAXED),
                __atomic_load_n(&fake_ril_r22, __ATOMIC_RELAXED),
                __atomic_load_n(&fake_notify_retries, __ATOMIC_RELAXED),
                __atomic_load_n(&fake_ril_r60, __ATOMIC_RELAXED),
                __atomic_load_n(&fake_ril_r112, __ATOMIC_RELAXED));
            char *line = counts;
            response(token, 0, &line, sizeof line);
            return;
        }
        if (!strncmp(args[0], "AT+TESTBOOTMS=", 14)) {
            pthread_mutex_lock(&mutex);
            __atomic_store_n(&bm_test_boottime_ms, atoll(args[0] + 14), __ATOMIC_RELAXED);
            pthread_mutex_unlock(&mutex);
        }
        if (!strcmp(args[0], "AT+TESTREGGEN=max")) {
            pthread_mutex_lock(&mutex);
            bm_reg_generation = ULLONG_MAX;
            pthread_mutex_unlock(&mutex);
        }
        if (!strncmp(args[0], "AT+TESTIMSREG=", 14)) {
            int payload[3] = {0, 0, 0};
            if (sscanf(args[0] + 14, "%d,%d,%d", &payload[0], &payload[1], &payload[2]) >= 2)
                unsolicited(BM_IMS_REG_URC, payload, sizeof payload, 0);
        }
        if (!strncmp(args[0], "AT+TESTIMSREGRFX=", 17)) {
            int payload[3] = {0, 0, 0};
            if (sscanf(args[0] + 17, "%d,%d,%d", &payload[0], &payload[1], &payload[2]) >= 2)
                unsolicited(BM_IMS_REG_RFX, payload, sizeof payload, 0);
        }
        if (!strncmp(args[0], "AT+TESTIMSREGSLOT=", 18)) {
            int cb_slot = 1, payload[3] = {1, 1, 0};
            if (sscanf(args[0] + 18, "%d,%d,%d,%d", &cb_slot, &payload[0], &payload[1], &payload[2]) == 4)
                unsolicited(BM_IMS_REG_URC, payload, sizeof payload, cb_slot);
        }
        if (!strncmp(args[0], "AT+TESTIMSREGBAD=", 17)) {
            const char *kind = args[0] + 17;
            int payload[3] = {1, 1, 0};
            if (!strcmp(kind, "null")) unsolicited(BM_IMS_REG_URC, NULL, sizeof payload, 0);
            else if (!strcmp(kind, "short")) unsolicited(BM_IMS_REG_URC, payload, sizeof(int), 0);
            else if (!strcmp(kind, "odd")) unsolicited(BM_IMS_REG_URC, payload, 10, 0);
            else if (!strcmp(kind, "two")) unsolicited(BM_IMS_REG_URC, payload, 2 * sizeof(int), 0);
            else if (!strcmp(kind, "badreg")) { payload[0] = 2; unsolicited(BM_IMS_REG_URC, payload, sizeof payload, 0); }
            else if (!strcmp(kind, "negext")) { payload[1] = -1; unsolicited(BM_IMS_REG_URC, payload, sizeof payload, 0); }
            else if (!strcmp(kind, "untyped")) unsolicited(1037, NULL, 0, 0);
            else if (!strcmp(kind, "urc3136")) {
                struct { int report_type, account_id, expire_time, error_code; const char *uri, *error_msg; } info =
                    {0, 0, 3600, 0, "sip:+15550100199@ims.example.invalid", ""};
                unsolicited(3136, &info, sizeof info, 0);
            }
        }
        if (!strcmp(args[0], "AT+TESTIMSDISABLE")) unsolicited(BM_IMS_DISABLE_URC, NULL, 0, 0);
        if (!strcmp(args[0], "AT+TESTIMSDEREG")) unsolicited(3052, NULL, 0, 0);
        if (!strncmp(args[0], "AT+TESTNETSTATE=", 16)) {
            int cs = 1, ca = 7;
            if (sscanf(args[0] + 16, "%d,%d", &cs, &ca) >= 1) {
                pthread_mutex_lock(&fake_bm_lock);
                if (ca < 0) snprintf(fake_cereg_reply, sizeof fake_cereg_reply, "+CEREG: 3,%d", cs);
                else snprintf(fake_cereg_reply, sizeof fake_cereg_reply, "+CEREG: 3,%d,\"5103\",\"013DE502\",%d", cs, ca);
                pthread_mutex_unlock(&fake_bm_lock);
                fake_notify_state_changed();
            }
        }
        if (!strncmp(args[0], "AT+TESTPSSTATE=", 15)) {
            int ps[3] = {0, 0, 0};
            if (sscanf(args[0] + 15, "%d,%d,%d", &ps[0], &ps[1], &ps[2]) == 3) {
                pthread_mutex_lock(&fake_bm_lock);
                fake_dr_reg = ps[0];
                fake_dr_rat = ps[2];
                fake_dr_type = (ps[2] == 14 || ps[2] == 19) ? DR_TYPE_LTE : 1;
                fake_dr_error = 0;
                int act = ps[2] == 19 ? 9 : ps[2] == 14 ? 7 : ps[2] == 3 ? 2 : 0;
                if (ps[0] == 1 || ps[0] == 5)
                    snprintf(fake_cereg_reply, sizeof fake_cereg_reply, "+CEREG: 3,%d,\"5103\",\"013DE502\",%d", ps[0], act);
                else
                    snprintf(fake_cereg_reply, sizeof fake_cereg_reply, "+CEREG: 3,%d", ps[0] >= 0 && ps[0] <= 5 ? ps[0] : 0);
                pthread_mutex_unlock(&fake_bm_lock);
                unsolicited(BM_PS_STATE_URC, ps, sizeof ps, 0);
            }
        }
        if (!strcmp(args[0], "AT+TESTPSBAD")) {
            int ps[2] = {0, 0};
            unsolicited(BM_PS_STATE_URC, ps, sizeof ps, 0);
        }
        if (!strncmp(args[0], "AT+TESTDATAREGCFG=", 18)) {
            int r_reg = 1, r_rat = 14, r_type = DR_TYPE_LTE, r_err = 0;
            if (sscanf(args[0] + 18, "%d,%d,%d,%d", &r_reg, &r_rat, &r_type, &r_err) == 4) {
                pthread_mutex_lock(&fake_bm_lock);
                fake_dr_reg = r_reg; fake_dr_rat = r_rat; fake_dr_type = r_type; fake_dr_error = r_err;
                pthread_mutex_unlock(&fake_bm_lock);
            }
        }
        if (!strncmp(args[0], "AT+TESTDATAREGHOLD=", 19))
            __atomic_store_n(&fake_dr_hold_next, args[0][19] == '1', __ATOMIC_RELEASE);
        if (!strncmp(args[0], "AT+TESTDATAREGFINISH=", 21)) {
            int err = 0, s_reg = -1, s_rat = -1, s_type = -1;
            int parsed = sscanf(args[0] + 21, "%d,%d,%d,%d", &err, &s_reg, &s_rat, &s_type);
            void *held = __atomic_exchange_n(&fake_dr_held, NULL, __ATOMIC_ACQ_REL);
            if (held) {
                if (err) response(held, err, NULL, 0);
                else {
                    pthread_mutex_lock(&fake_bm_lock);
                    int dr_reg = parsed >= 4 ? s_reg : fake_dr_reg;
                    int dr_rat = parsed >= 4 ? s_rat : fake_dr_rat;
                    int dr_type = parsed >= 4 ? s_type : fake_dr_type;
                    int mcc = fake_mcc, earfcn = fake_earfcn;
                    pthread_mutex_unlock(&fake_bm_lock);
                    unsigned char bytes[DR_RESPONSE_LEN] = {0};
                    memcpy(bytes, &dr_reg, 4);
                    memcpy(bytes + 4, &dr_rat, 4);
                    memcpy(bytes + 0x10, &dr_type, 4);
                    memcpy(bytes + 0x18, &mcc, 4);
                    memcpy(bytes + 0x30, &earfcn, 4);
                    response(held, 0, bytes, sizeof bytes);
                }
            }
        }
        if (!strncmp(args[0], "AT+TESTCPIN=", 12)) {
            const char *val = args[0] + 12;
            pthread_mutex_lock(&fake_bm_lock);
            if (!strcmp(val, "ERROR")) fake_cpin_fail = 1;
            else {
                fake_cpin_fail = 0;
                snprintf(fake_cpin_reply, sizeof fake_cpin_reply, "+CPIN: %s", val);
            }
            pthread_mutex_unlock(&fake_bm_lock);
            unsolicited(1019, NULL, 0, 0);
        }
        if (!strcmp(args[0], "AT+TESTSIMPLUGOUT")) {
            pthread_mutex_lock(&fake_bm_lock);
            fake_cpin_fail = 1;
            pthread_mutex_unlock(&fake_bm_lock);
            unsolicited(BM_SIM_PLUG_OUT_URC, NULL, 0, 0);
        }
        char cpin_buf[32], cereg_buf[64];
        int cpin_err;
        pthread_mutex_lock(&fake_bm_lock);
        cpin_err = fake_cpin_fail;
        memcpy(cpin_buf, fake_cpin_reply, sizeof cpin_buf);
        memcpy(cereg_buf, fake_cereg_reply, sizeof cereg_buf);
        pthread_mutex_unlock(&fake_bm_lock);
        if (!strcmp(args[0], "AT+CPIN?") && cpin_err) { response(token, 2, NULL, 0); return; }
        int powered = __atomic_load_n(&fake_radio_powered, __ATOMIC_RELAXED);      /* RF off: no network */
        char *reply = !strcmp(args[0], "AT+CPIN?") ? cpin_buf :
                      !strcmp(args[0], "AT+CEREG?") ? (powered ? cereg_buf : "+CEREG: 3,0") :
                      !strcmp(args[0], "AT+CSQ") ? (powered ? "+CSQ: 17,99" : "+CSQ: 99,99") : "test response";
        response(token, !strcmp(args[0], "AT+FAIL") ? 2 : 0, &reply, sizeof reply);
    } else {
        if (code == 37) {
            int *values = data;
            event(values[0] ? "TEST SMS ACK accepted" : "TEST SMS ACK rejected");
        }
        int absent = 0; response(token, 0, &absent, sizeof absent);
    }
}
static void fake_request(int code, void *data, size_t size, void *token, int slot)
{
    fake_in_ril++;
    fake_request_inner(code, data, size, token, slot);
    fake_in_ril--;
}
static void fake_connection(int slot,int connected)
{
    char line[64];snprintf(line,sizeof line,"TEST framework connection %d %d",slot,connected);event(line);
}
static const struct ril_functions fake_ril = {.version = 15, .request = fake_request, .state = fake_state,.connection=fake_connection};
static const struct ril_functions fake_ril_nostate = {.version = 15, .request = fake_request, .state = NULL,.connection=fake_connection};
#endif

static int boot_radio(void)
{
    // Stock getRadioState reads its per-slot state. UNAVAILABLE(1) means the
    // RIL transport is not ready; OFF(0) and ON(10) both accept RADIO_POWER.
    // State-change URCs wake this predicate, with the old12s wait as a ceiling.
    long long deadline = milliseconds() + BOOT_READY_MS;
    struct timespec until = {.tv_sec = deadline / 1000, .tv_nsec = (deadline % 1000) * 1000000};
    pthread_mutex_lock(&mutex);
    while (ril->state && ril->state(0) == 1)
        if (pthread_cond_timedwait(&completed, &mutex, &until) == ETIMEDOUT) break;
    pthread_mutex_unlock(&mutex);
    pthread_mutex_lock(&mutex); bool airplane = flight_off; pthread_mutex_unlock(&mutex);
    event(airplane ? "+FLIPRADIO: keeping radio power off" : "+FLIPRADIO: requesting radio power");
    // Keep tokens alive if the vendor callback arrives after our deadline.
    static struct request power = {.serial = 23, .kind = BOOT, .fd = -1, .integers = {1, 0}};
    request_radio_power(&power, !airplane, false);
    if (wait_response(&power, 30)) return 1;
    static struct request allow = {.serial = 123, .kind = BOOT, .fd = -1, .integers = {1, 0}};
    ril->request(123, allow.integers, sizeof(int), &allow, 0);
    if (wait_response(&allow, 30)) return 1;
    // Exact stock SMS framework readiness; it need not produce a response.
    static struct request sms_framework = {.serial = 57556, .kind = BOOT, .fd = -1};
    ril->request(57556, NULL, 0, &sms_framework, 0);
    event("+FLIPSMS: framework readiness requested");
    if (incoming_recovered)        /* the receipts recovered at start: stored now, not only with the next text */
        event(spawn_hook_done("/usr/local/sbin/flip-sms-event", NULL) ? "+FLIPSMS: recovered receipts handed to the store"
              : "ERROR recovered receipts not handed to the store (the next text's ingest takes them)");
    return 0;
}

static int backend_main(int argc, char **argv, char **environment)
{
    (void)argc; (void)argv; (void)environment;
    struct timespec started;
    if (clock_gettime(CLOCK_MONOTONIC,&started)) return 1;
    sim_generation=(unsigned long long)started.tv_sec*1000000000ULL+started.tv_nsec;
    backend_instance_init();
    const char *path = getenv("FLIP_MODEM_SOCK");
    if (path) snprintf(socket_path, sizeof socket_path, "%s", path);
    snprintf(status_path, sizeof status_path, "%s.status", socket_path);
    snprintf(calls_path, sizeof calls_path, "%s.calls", socket_path);
    snprintf(data_retry_path, sizeof data_retry_path, "%s.data-retry-reset", socket_path);
    snprintf(event_path, sizeof event_path, "%s", "/run/flip-modem.events");
#ifdef FLIP_RILD_HOST_TEST
    snprintf(event_path, sizeof event_path, "%s.events", socket_path);
    if (!getenv("FLIP_DEVICE_DIR")) {char directory[128];snprintf(directory,sizeof directory,"%s.device",socket_path);setenv("FLIP_DEVICE_DIR",directory,1);}
    if (!getenv("FLIP_SIGNAL_CONFIG")) {char path[128];snprintf(path,sizeof path,"%s.signal-conf",socket_path);setenv("FLIP_SIGNAL_CONFIG",path,1);}
    if (!getenv("FLIP_CB_CHANNELS")) {char path[144];snprintf(path,sizeof path,"%s.cb-channels",socket_path);setenv("FLIP_CB_CHANNELS",path,1);}
    if (!getenv("FLIP_RADIO_FIRST_READY")) {char path[144];snprintf(path,sizeof path,"%s.first-ready",socket_path);setenv("FLIP_RADIO_FIRST_READY",path,1);}
#endif
    data_retry_marker_init();                     /* after the journal's path: it may log */
    char lock_path[128]; snprintf(lock_path, sizeof lock_path, "%s.lock", socket_path);
    int lock = open(lock_path, O_RDWR | O_CREAT | O_CLOEXEC, 0600);
    struct flock ownership = {.l_type = F_WRLCK, .l_whence = SEEK_SET};
    if (lock < 0 || fcntl(lock, F_SETLK, &ownership)) return 1;
    incoming_temporaries_settle();                /* the only adapter, before any receipt can arrive */
    bm_init();
    sig_load(&signal_config,signal_config_path());
    signal(SIGPIPE, SIG_IGN);
    prctl(PR_SET_NAME, "flip-rild", 0, 0, 0);
    pthread_condattr_t attributes;
    pthread_condattr_init(&attributes);
    pthread_condattr_setclock(&attributes, CLOCK_MONOTONIC);
    pthread_cond_init(&completed, &attributes);
    pthread_condattr_destroy(&attributes);
    if (pipe2(wakeup, O_NONBLOCK | O_CLOEXEC)) return 1;
#ifdef FLIP_RILD_HOST_TEST
    const char *rstate = getenv("FLIP_TEST_RADIO_STATE");
    ril = (rstate && !strcmp(rstate, "nostate")) ? &fake_ril_nostate : &fake_ril;
    dial_guard_install();
    if (!getenv("FLIP_TEST_CB_NOT_READY")) cb_modem_ready();
    flight_boot();
    const char *boot_mode = getenv("FLIP_TEST_BOOT_SEQUENCE");
    if (boot_mode) {
        __atomic_store_n(&fake_radio_powered,0,__ATOMIC_RELAXED);
        if (!strcmp(boot_mode, "delayed") || !strcmp(boot_mode, "unavailable")) {
            __atomic_store_n(&fake_radio_available, 0, __ATOMIC_RELAXED);
            if (!strcmp(boot_mode, "delayed")) {
                struct timeval delay = {.tv_usec = 100000};
                later(fake_ready, NULL, &delay);
            }
        }
        if (boot_radio()) return 1;
    }
    if (getenv("FLIP_TEST_IMS_BEFORE_RADIO_SAMPLE")) {
        const int first_ims[3] = {1, 1, 0};
        unsolicited(BM_IMS_REG_URC, first_ims, sizeof first_ims, 0);
    }
    (void)later;
    acknowledged(NULL);
#else
    flight_boot();      /* before the vendor library reads the property */
    void *library = dlopen("/vendor/lib/libmtk-ril.so", RTLD_NOW);
    if (!library) { fprintf(stderr, "%s\n", dlerror()); return 1; }
    const struct ril_functions *(*init)(const struct ril_env *, int, char **) = dlsym(library, "RIL_Init");
    if (!init) return 1;
    static const struct ril_env callbacks = {response, stk_unsolicited, later, acknowledged};
    char *arguments[] = {"rild", "-d", "/dev/ttyC0", NULL};
    ril = init(&callbacks, 3, arguments);
    if (!ril || ril->version != 15) return 1;
    dial_guard_install();
    /* Stock offset0x18 is a verified branch veneer to the connection export,
     * so pointer identity with dlsym is not required. It must map to the same
     * shipped provider as RIL_Init. */
    Dl_info provider={0},connection={0};
    if (!ril->connection || !dladdr((void *)init,&provider) ||
        !dladdr((void *)ril->connection,&connection) || provider.dli_fbase!=connection.dli_fbase) {
        fprintf(stderr,"Unexpected MTK connection callback ABI\n");return 1;
    }
    /* Exact stock RFX_MSG_REQUEST_SET_SMS_FWK_READY. Its controller holds
     * incoming SMS/report URCs until this framework signal, independently of
     * CNMI. The dispatcher accepts internal IDs >50000 unchanged (1615be).
     * This notification need not reply; keep its token alive permanently. */
    if (boot_radio()) return 1;
#endif
    bm_refresh_radio_state();
    pthread_mutex_lock(&mutex); publish(); pthread_mutex_unlock(&mutex);
    request_refresh(63);
    return serve();
}

#ifdef FLIP_RILD_HOST_TEST
int main(int argc, char **argv) { return backend_main(argc, argv, NULL); }
#else
#include "flip-bionic-entry.h"
FLIP_BIONIC_ENTRY(backend_main)
#endif
