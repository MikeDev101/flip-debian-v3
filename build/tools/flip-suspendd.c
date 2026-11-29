/* Opportunistic suspend for the stock kernel's wakeup_count interface. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdbool.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/inotify.h>
#include <sys/stat.h>
#include <unistd.h>
#include "flip-run-file.h"

/* Compile-time prefix for host fixtures with a private sysfs substitute. */
#ifndef FLIP_SUSPEND_ROOT
#define FLIP_SUSPEND_ROOT ""
#endif
#define CONFIG_DIR FLIP_SUSPEND_ROOT "/etc/flip"
#define RUN_DIR FLIP_SUSPEND_ROOT "/run"
#define DEVMODE FLIP_SUSPEND_ROOT "/state/devmode"
#define COUNT_FILE FLIP_SUSPEND_ROOT "/sys/power/wakeup_count"
#define STATE_FILE FLIP_SUSPEND_ROOT "/sys/power/state"
#define COUNT_SIZE 12

enum policy { DISABLED, INHIBITED, ENABLED };

static bool is_directory(const char *path)
{
    struct stat info;
    return stat(path, &info) == 0 && S_ISDIR(info.st_mode);
}

/* The stage-1 bring-up root (/run/flip-root "legacy", build/initramfs/init): a supervised install runs over USB
 * and /state/devmode does not exist yet (stage 2 makes it), so it must never suspend. */
static bool bringup_root(void)
{
    char kind[16] = "";
    if (!flip_run_marker(RUN_DIR "/flip-root")) return false;         /* the ramdisk's (root's) record only */
    FILE *f = fopen(RUN_DIR "/flip-root", "re");
    if (!f) return false;
    bool read = fgets(kind, sizeof kind, f) != NULL;
    fclose(f);
    return read && strcmp(kind, "legacy\n") == 0;
}

static enum policy current_policy(void)
{
    /* On by default: standby needs suspend (docs/platform/wakeups.md). Off on a development phone (/state/devmode:
     * a suspended phone drops the USB network its host works through), unless /etc/flip/autosuspend asks for it
     * there too (the tests of suspend and its wake-ups). */
    struct stat info;
    if ((stat(CONFIG_DIR "/autosuspend", &info) != 0 && stat(DEVMODE, &info) == 0) || bringup_root())
        return DISABLED;
    /* root's inhibitor only (flip_run_marker: another user's file or link there does not keep the phone awake;
     * privileges.md, /run); what cannot be looked at inhibits, as before */
    if (!is_directory(RUN_DIR) || flip_run_marker(RUN_DIR "/flip-nosuspend"))
        return INHIBITED;
    if (lstat(RUN_DIR "/flip-nosuspend", &info) != 0 && errno != ENOENT)
        return INHIBITED;
    return ENABLED;
}

struct watched_path { const char *directory, *name; };
struct watch { int wd; const char *name; };

static const struct watched_path config_paths[] = {
    { CONFIG_DIR, "autosuspend" },
    { FLIP_SUSPEND_ROOT "/etc", "flip" },
    { FLIP_SUSPEND_ROOT "/", "etc" },
};
static const struct watched_path inhibitor_paths[] = {
    { RUN_DIR, "flip-nosuspend" },
    { FLIP_SUSPEND_ROOT "/", "run" },
};

/* Watch the closest existing directory. If a directory reappeared while
 * installing a parent watch, rebuild the watches at the new paths. */
static int install_watch(int fd, const struct watched_path *paths, size_t count, struct watch *watch)
{
    const uint32_t mask = IN_CREATE | IN_DELETE | IN_MOVED_FROM | IN_MOVED_TO |
                          IN_ATTRIB | IN_DELETE_SELF | IN_MOVE_SELF | IN_ONLYDIR;
    for (size_t i = 0; i < count; ++i) {
        int wd = inotify_add_watch(fd, paths[i].directory, mask);
        if (wd >= 0) {
            *watch = (struct watch){ wd, paths[i].name };
            return i != 0 && is_directory(paths[i - 1].directory);
        }
        if (errno != ENOENT && errno != ENOTDIR)
            break;
    }
    return -1;
}

static bool watch_changed(const struct inotify_event *event, struct watch watch)
{
    if (event->wd != watch.wd)
        return false;
    return (event->mask & (IN_DELETE_SELF | IN_MOVE_SELF | IN_IGNORED | IN_UNMOUNT)) ||
           (event->len == 0 && (event->mask & IN_ATTRIB)) ||
           (event->len != 0 && strcmp(event->name, watch.name) == 0);
}

static int wait_for_change(int fd, struct watch config, struct watch inhibitor)
{
    union { struct inotify_event align; char bytes[4096]; } buffer;
    for (;;) {
        ssize_t size = read(fd, buffer.bytes, sizeof(buffer.bytes));
        if (size < 0 && errno == EINTR)
            continue;
        if (size <= 0)
            return -1;
        for (ssize_t offset = 0; offset < size;) {
            const struct inotify_event *event = (const void *)(buffer.bytes + offset);
            if ((event->mask & IN_Q_OVERFLOW) || watch_changed(event, config) ||
                (inhibitor.wd >= 0 && watch_changed(event, inhibitor)))
                return 0;
            offset += sizeof(*event) + event->len;
        }
    }
}

static int wait_for_policy(enum policy policy)
{
    int fd = inotify_init1(IN_CLOEXEC);
    if (fd < 0)
        return -1;

    struct watch config, inhibitor = { .wd = -1 };
    int result = install_watch(fd, config_paths, sizeof(config_paths) / sizeof(*config_paths), &config);
    /* Only monitor /run while an enabled policy is inhibited. */
    if (result == 0 && policy == INHIBITED) {
        if (current_policy() != INHIBITED)
            result = 1;
        else
            result = install_watch(fd, inhibitor_paths, sizeof(inhibitor_paths) / sizeof(*inhibitor_paths), &inhibitor);
    }
    if (result == 0 && current_policy() == policy)
        result = wait_for_change(fd, config, inhibitor);

    int reason = errno;
    close(fd);
    errno = reason;
    return result;
}

static ssize_t read_count(char buffer[COUNT_SIZE])
{
    /* No O_NONBLOCK here. The kernel waits while wakeup sources are held. */
    int fd = open(COUNT_FILE, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0)
        return -1;
    ssize_t size = read(fd, buffer, COUNT_SIZE);
    close(fd);
    if (size < 2 || size >= COUNT_SIZE || buffer[size - 1] != '\n')
        return -1;

    unsigned int value = 0;
    for (ssize_t i = 0; i < size - 1; ++i) {
        unsigned int digit = (unsigned char)buffer[i] - '0';
        if (digit > 9 || value > (UINT_MAX - digit) / 10)
            return -1;
        value = value * 10 + digit;
    }
    return size;
}

static bool write_power(const char *path, const char *bytes, size_t size)
{
    int fd = open(path, O_WRONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0)
        return false;
    ssize_t written = write(fd, bytes, size);
    int closed = close(fd);
    return written == (ssize_t)size && closed == 0;
}

int main(void)
{
    /* Default termination interrupts both an inotify wait and the kernel's
     * blocking wakeup_count read. The daemon owns no state to flush on exit. */
    struct sigaction action = { .sa_handler = SIG_DFL };
    sigset_t signals;
    sigemptyset(&action.sa_mask);
    sigemptyset(&signals);
    sigaddset(&signals, SIGTERM);
    if (sigaction(SIGTERM, &action, NULL) < 0 || sigprocmask(SIG_UNBLOCK, &signals, NULL) < 0) {
        perror("flip-suspendd: SIGTERM setup");
        return EXIT_FAILURE;
    }

    for (;;) {
        enum policy policy = current_policy();
        if (policy != ENABLED) {
            if (wait_for_policy(policy) < 0) {
                perror("flip-suspendd: watch suspend policy");
                return EXIT_FAILURE;
            }
            continue;
        }

        char count[COUNT_SIZE];
        ssize_t size = read_count(count);
        if (current_policy() != ENABLED)
            continue;
        if (size < 0) {
            sleep(5);
            continue;
        }

        /* A changed wakeup count rejects the write. A newly revoked policy
         * also stops the attempt, even after a successful count write. */
        if (write_power(COUNT_FILE, count, (size_t)size) && current_policy() == ENABLED)
            write_power(STATE_FILE, "mem\n", sizeof("mem\n") - 1);
        /* Let the process responsible for the wakeup acquire its own lock. */
        sleep(3);
    }
}
