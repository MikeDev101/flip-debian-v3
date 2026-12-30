/* The spool of incoming texts: each PDU is on flash under a name of its own before the network hears that it arrived;
 * message_store.py takes it from there. Shared by flip-rild and the Vortex V3's ModemManager plugin. The program that
 * includes it has event() for what is said and memory_directory() for the spool. */
#ifndef FLIP_SMS_SPOOL_H
#define FLIP_SMS_SPOOL_H
#include "flip-backend.h"
#include "flip-write-all.h"
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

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
#endif
