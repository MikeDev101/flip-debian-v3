/* Host/QEMU acceptance fixture for GUI user-setting and wallpaper durability.
 *
 * Links against the real GUI modules (settings.c, apps.c, shell.c, wallpaper.c,
 * contacts_app.c, contacts.c, files.c, state_dump.c, ui_components.c, ...) and
 * compiles platform.c with syscall fault hooks around flip_write_file.h so every
 * persisted setting is exercised under:
 *   - write failure (ENOSPC and mid-stream partial write + EIO)
 *   - staging file fsync failure before renameat (EIO)
 *   - renameat failure (EACCES)
 *   - post-rename directory fsync failure (EIO -> FLIP_WRITE_UNCONFIRMED)
 *   - FLIPUI_WRITE_FAIL and FLIPUI_FILE_SYNC_FAIL hooks
 *   - leftover staging files, planted symlinks, held directory locks
 *   - async apply/helper failures and corrupt/mismatched read-back states
 *
 * Must run inside an isolated sandbox (bwrap private /etc, /var, /run, /tmp) with
 * FLIPUI_MOCK and FLIPUI_FAKEFB set. Prints "<passed>/<total> checks passed".
 */
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <linux/fb.h>
#include <linux/input.h>
#include <linux/rtnetlink.h>
#include <poll.h>
#include <signal.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/inotify.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

extern int __real_fsync(int fd);
extern int __real_rename(const char *oldpath, const char *newpath);

enum {
    FW_NONE = 0,
    FW_FAIL_OPENAT,
    FW_FAIL_WRITE,
    FW_FAIL_WRITE_MID,
    FW_FAIL_FCHMOD,
    FW_FAIL_FILE_SYNC,
    FW_FAIL_CLOSE,
    FW_FAIL_RENAME,
    FW_FAIL_DIR_SYNC
};

static int fw_mode;
static int fw_err;
static int fw_target_call;
static int fw_call_index;
static int fw_write_step;
static int fw_close_done;

static void fw_clear(void)
{
    fw_mode = FW_NONE;
    fw_err = 0;
    fw_target_call = 0;
    fw_call_index = 0;
    fw_write_step = 0;
    fw_close_done = 0;
}

static void fw_arm_nth(int mode, int err, int nth)
{
    fw_clear();
    fw_mode = mode;
    fw_err = err;
    fw_target_call = nth;
}

static void fw_arm(int mode, int err)
{
    fw_arm_nth(mode, err, 1);
}

static bool fw_active_call(void)
{
    return fw_mode != FW_NONE && fw_call_index == fw_target_call;
}

static int fx_open(const char *path, int flags, ...)
{
    mode_t mode = 0;
    if (flags & O_CREAT) {
        va_list ap;
        va_start(ap, flags);
        mode = (mode_t)va_arg(ap, int);
        va_end(ap);
    }
    if (fw_mode != FW_NONE && (flags & O_DIRECTORY)) {
        fw_call_index++;
        fw_write_step = 0;
        fw_close_done = 0;
    }
    return open(path, flags, mode);
}

static int fx_openat(int dfd, const char *path, int flags, ...)
{
    mode_t mode = 0;
    if (flags & O_CREAT) {
        va_list ap;
        va_start(ap, flags);
        mode = (mode_t)va_arg(ap, int);
        va_end(ap);
    }
    if (fw_active_call() && fw_mode == FW_FAIL_OPENAT) {
        errno = fw_err;
        return -1;
    }
    return openat(dfd, path, flags, mode);
}

static ssize_t fx_write(int fd, const void *buf, size_t count)
{
    if (fw_active_call()) {
        if (fw_mode == FW_FAIL_WRITE) {
            errno = fw_err;
            return -1;
        }
        if (fw_mode == FW_FAIL_WRITE_MID) {
            fw_write_step++;
            if (fw_write_step == 1 && count > 1)
                return write(fd, buf, 1);
            errno = fw_err;
            return -1;
        }
    }
    return write(fd, buf, count);
}

static int fx_fchmod(int fd, mode_t mode)
{
    if (fw_active_call() && fw_mode == FW_FAIL_FCHMOD) {
        errno = fw_err;
        return -1;
    }
    return fchmod(fd, mode);
}

static int fx_fsync(int fd)
{
    if (fw_active_call() && (fw_mode == FW_FAIL_FILE_SYNC || fw_mode == FW_FAIL_DIR_SYNC)) {
        struct stat st;
        if (!fstat(fd, &st)) {
            if (fw_mode == FW_FAIL_FILE_SYNC && S_ISREG(st.st_mode)) {
                errno = fw_err;
                return -1;
            }
            if (fw_mode == FW_FAIL_DIR_SYNC && S_ISDIR(st.st_mode)) {
                errno = fw_err;
                return -1;
            }
        }
    }
    return __real_fsync(fd);
}

static int fx_close(int fd)
{
    if (fw_active_call() && fw_mode == FW_FAIL_CLOSE && !fw_close_done && fd >= 0) {
        struct stat st;
        if (!fstat(fd, &st) && S_ISREG(st.st_mode)) {
            fw_close_done = 1;
            (void)close(fd);
            errno = fw_err;
            return -1;
        }
    }
    return close(fd);
}

static int fx_renameat(int olddfd, const char *oldpath, int newdfd, const char *newpath)
{
    if (fw_active_call() && fw_mode == FW_FAIL_RENAME) {
        errno = fw_err;
        return -1;
    }
    return renameat(olddfd, oldpath, newdfd, newpath);
}

#define open fx_open
#define openat fx_openat
#define write fx_write
#define fchmod fx_fchmod
#define fsync fx_fsync
#define close fx_close
#define renameat fx_renameat
#include "platform.c"
#undef open
#undef openat
#undef write
#undef fchmod
#undef fsync
#undef close
#undef renameat

/* Linker --wrap hooks for non-header writers such as fc_save() in contacts.c. */
enum { FC_NONE = 0, FC_FAIL_FILE_SYNC, FC_FAIL_RENAME, FC_FAIL_DIR_SYNC };
static int fc_fault;

int __wrap_fsync(int fd)
{
    if (fc_fault == FC_FAIL_FILE_SYNC || fc_fault == FC_FAIL_DIR_SYNC) {
        struct stat st;
        if (!fstat(fd, &st)) {
            if (fc_fault == FC_FAIL_FILE_SYNC && S_ISREG(st.st_mode)) {
                fc_fault = FC_NONE;
                errno = EIO;
                return -1;
            }
            if (fc_fault == FC_FAIL_DIR_SYNC && S_ISDIR(st.st_mode)) {
                fc_fault = FC_NONE;
                errno = EIO;
                return -1;
            }
        }
    }
    return __real_fsync(fd);
}

int __wrap_rename(const char *oldpath, const char *newpath)
{
    if (fc_fault == FC_FAIL_RENAME) {
        fc_fault = FC_NONE;
        errno = EACCES;
        return -1;
    }
    return __real_rename(oldpath, newpath);
}

int shell_state_roles(const lv_obj_t *objects[7]);

static int checks, fails;
#define CHECK(cond) do { \
    checks++; \
    if (!(cond)) { \
        fails++; \
        fprintf(stderr, "FAIL %s:%d: %s (errno=%d)\n", __FILE__, __LINE__, #cond, errno); \
    } \
} while (0)

static void settle(void)
{
    for (unsigned i = 0; i < 12; i++) {
        lv_timer_handler();
        plat_poll(10);
    }
}

static void press(int code)
{
    shell_key(code, 1);
    shell_key(code, 0);
    lv_timer_handler();
}

static void go_home_clean(void)
{
    fw_clear();
    fc_fault = FC_NONE;
    unsetenv("FLIPUI_WRITE_FAIL");
    unsetenv("FLIPUI_FILE_SYNC_FAIL");
    press(K_POWER);
    settle();
}

static lv_obj_t *toast_obj(void)
{
    const lv_obj_t *roles[7] = {0};
    shell_state_roles(roles);
    return (lv_obj_t *)roles[4];
}

static void clear_toast(void)
{
    lv_obj_t *t = toast_obj();
    if (t) {
        lv_label_set_text(t, "");
        lv_obj_add_flag(t, LV_OBJ_FLAG_HIDDEN);
    }
}

static bool toast_is(const char *expected)
{
    lv_obj_t *t = toast_obj();
    if (!t || lv_obj_has_flag(t, LV_OBJ_FLAG_HIDDEN))
        return false;
    return strcmp(lv_label_get_text(t), expected) == 0;
}

static bool toast_hidden(void)
{
    lv_obj_t *t = toast_obj();
    return !t || lv_obj_has_flag(t, LV_OBJ_FLAG_HIDDEN);
}

/* Complete any pending mocked jobs immediately with an explicit exit status. */
static unsigned finish_mock_jobs(int status)
{
    unsigned done = 0;
    for (int i = 0; i < MAXJOBS; i++) {
        if (jobs[i].cb && jobs[i].mock) {
            job_finish(&jobs[i], status);
            done++;
        }
    }
    lv_timer_handler();
    return done;
}

static bool write_raw_file(const char *path, const void *data, size_t len, mode_t mode)
{
    int fd = open(path, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, mode);
    if (fd < 0)
        return false;
    const unsigned char *p = data;
    size_t off = 0;
    while (off < len) {
        ssize_t n = write(fd, p + off, len - off);
        if (n <= 0) {
            close(fd);
            return false;
        }
        off += (size_t)n;
    }
    fchmod(fd, mode);
    close(fd);
    return true;
}

static bool put_text(const char *path, const char *text)
{
    return write_raw_file(path, text, strlen(text), 0600);
}

static bool file_equals(const char *path, const char *expected)
{
    int fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0)
        return false;
    char buf[4096];
    ssize_t n = read(fd, buf, sizeof buf);
    close(fd);
    size_t want = strlen(expected);
    return n >= 0 && (size_t)n == want && memcmp(buf, expected, want) == 0;
}

static mode_t file_mode(const char *path)
{
    struct stat st;
    if (lstat(path, &st))
        return 0;
    return st.st_mode & 07777;
}

static bool has_staging_files(const char *dir_path)
{
    DIR *d = opendir(dir_path);
    if (!d)
        return false;
    struct dirent *e;
    bool found = false;
    while ((e = readdir(d)) != NULL) {
        size_t len = strlen(e->d_name);
        if (e->d_name[0] == '.' && len > 6 && strcmp(e->d_name + len - 6, ".flipw") == 0)
            found = true;
        if (strncmp(e->d_name, "contacts.", 9) == 0 && len == 15)
            found = true;
    }
    closedir(d);
    return found;
}

static lv_obj_t *find_by_class(lv_obj_t *root, const lv_obj_class_t *cls)
{
    if (!root)
        return NULL;
    if (lv_obj_check_type(root, cls))
        return root;
    uint32_t count = lv_obj_get_child_count(root);
    for (uint32_t i = 0; i < count; i++) {
        lv_obj_t *found = find_by_class(lv_obj_get_child(root, (int32_t)i), cls);
        if (found)
            return found;
    }
    return NULL;
}

static bool obj_has_text(lv_obj_t *root, const char *needle)
{
    if (!root || lv_obj_has_flag(root, LV_OBJ_FLAG_HIDDEN))
        return false;
    if (lv_obj_check_type(root, &lv_label_class) && strstr(lv_label_get_text(root), needle))
        return true;
    uint32_t count = lv_obj_get_child_count(root);
    for (uint32_t i = 0; i < count; i++) {
        if (obj_has_text(lv_obj_get_child(root, (int32_t)i), needle))
            return true;
    }
    return false;
}

static bool obj_has_exact_label(lv_obj_t *root, const char *exact)
{
    if (!root || lv_obj_has_flag(root, LV_OBJ_FLAG_HIDDEN))
        return false;
    if (lv_obj_check_type(root, &lv_label_class) && strcmp(lv_label_get_text(root), exact) == 0)
        return true;
    uint32_t count = lv_obj_get_child_count(root);
    for (uint32_t i = 0; i < count; i++) {
        if (obj_has_exact_label(lv_obj_get_child(root, (int32_t)i), exact))
            return true;
    }
    return false;
}

static bool row_has_symbol(lv_obj_t *root, const char *sym)
{
    if (!root || lv_obj_has_flag(root, LV_OBJ_FLAG_HIDDEN))
        return false;
    if (lv_obj_check_type(root, &lv_image_class)) {
        const void *src = lv_image_get_src(root);
        if (src && lv_image_src_get_type(src) == LV_IMAGE_SRC_SYMBOL && strcmp((const char *)src, sym) == 0)
            return true;
    }
    if (lv_obj_check_type(root, &lv_label_class) && strcmp(lv_label_get_text(root), sym) == 0)
        return true;
    uint32_t count = lv_obj_get_child_count(root);
    for (uint32_t i = 0; i < count; i++) {
        if (row_has_symbol(lv_obj_get_child(root, (int32_t)i), sym))
            return true;
    }
    return false;
}

static bool row_switch_checked(unsigned index)
{
    page_t *p = page_top();
    lv_obj_t *row = p ? lv_group_get_obj_by_index(p->group, index) : NULL;
    lv_obj_t *sw = find_by_class(row, &lv_switch_class);
    return sw && lv_obj_has_state(sw, LV_STATE_CHECKED);
}

static bool row_disabled(unsigned index)
{
    page_t *p = page_top();
    lv_obj_t *row = p ? lv_group_get_obj_by_index(p->group, index) : NULL;
    return row && lv_obj_has_state(row, LV_STATE_DISABLED);
}

static void focus_index(unsigned index)
{
    page_t *p = page_top();
    lv_obj_t *obj = p ? lv_group_get_obj_by_index(p->group, index) : NULL;
    if (obj)
        lv_group_focus_obj(obj);
    lv_timer_handler();
}

/* A page of Settings, by the row that opens it */
static void open_row(const char *title)
{
    page_show_titled(page_top(), title);
    press(K_OK);
    settle();
}

static void open_notifications_settings(void)
{
    settings_open();
    open_row("Notifications");   /* On the lock screen, Sensitive notifications, Message previews, Emergency alerts */
}

static void open_sound_settings(void)
{
    settings_open();
    open_row("Sound & vibration");   /* Volume, Ringtone, Call vibration, Message tone, Message vibration */
}

static void open_alert_settings(void)
{
    open_notifications_settings();
    open_row("Emergency alerts");
}

static void open_input_settings(void)
{
    settings_open();
    open_row("System");              /* Date & time, then Predictive text */
}

/* 1. Direct plat_write_file wrapper, hooks, symlinks, leftovers, and lock bounds. */
static void test_plat_write_wrapper(void)
{
    mkdir("/etc/flip", 0755);
    const char *path = "/etc/flip/_probe";
    const char *stage = "/etc/flip/._probe.flipw";
    const char *link_path = "/etc/flip/_probe_link";
    unlink(path);
    unlink(stage);
    unlink(link_path);

    clear_toast();
    CHECK(plat_write_file(path, "alpha\n") && toast_hidden());
    CHECK(file_equals(path, "alpha\n") && file_mode(path) == 0600 && !has_staging_files("/etc/flip"));

    /* FLIPUI_WRITE_FAIL short-circuits before flip_write_file. */
    setenv("FLIPUI_WRITE_FAIL", "1", 1);
    clear_toast();
    CHECK(!plat_write_file(path, "blocked\n") && toast_is("Could not save"));
    CHECK(file_equals(path, "alpha\n") && !has_staging_files("/etc/flip"));
    unsetenv("FLIPUI_WRITE_FAIL");

    /* FLIPUI_FILE_SYNC_FAIL is in files.c, NOT platform.c: plat_write_file is unaffected. */
    setenv("FLIPUI_FILE_SYNC_FAIL", "1", 1);
    clear_toast();
    CHECK(plat_write_file(path, "beta\n") && toast_hidden());
    CHECK(file_equals(path, "beta\n"));
    unsetenv("FLIPUI_FILE_SYNC_FAIL");

    /* Every pre-publication syscall failure keeps old content and unlinks staging. */
    static const struct { int mode; int err; } pre_cases[] = {
        { FW_FAIL_OPENAT, ENOSPC },
        { FW_FAIL_WRITE, ENOSPC },
        { FW_FAIL_WRITE_MID, EIO },
        { FW_FAIL_FCHMOD, EPERM },
        { FW_FAIL_FILE_SYNC, EIO },
        { FW_FAIL_CLOSE, EIO },
        { FW_FAIL_RENAME, EACCES },
    };
    for (size_t i = 0; i < sizeof pre_cases / sizeof pre_cases[0]; i++) {
        fw_arm(pre_cases[i].mode, pre_cases[i].err);
        clear_toast();
        CHECK(!plat_write_file(path, "multi-byte-staging\n") && toast_is("Could not save"));
        fw_clear();
        CHECK(file_equals(path, "beta\n") && file_mode(path) == 0600 && !has_staging_files("/etc/flip"));
    }

    /* Post-rename directory fsync failure publishes new content AND shows "Settings sync failed". */
    fw_arm(FW_FAIL_DIR_SYNC, EIO);
    clear_toast();
    CHECK(plat_write_file(path, "gamma\n") && toast_is("Settings sync failed"));
    fw_clear();
    CHECK(file_equals(path, "gamma\n") && file_mode(path) == 0600 && !has_staging_files("/etc/flip"));

    /* Leftover staging file from an interrupted writer is removed on the next write. */
    CHECK(put_text(stage, "partial-power-loss"));
    clear_toast();
    CHECK(plat_write_file(path, "delta\n") && toast_hidden() && file_equals(path, "delta\n") && !has_staging_files("/etc/flip"));

    /* Planted symlink at staging name is unlinked without touching its target; symlink target is refused. */
    const char *victim = "/etc/flip/_victim";
    CHECK(put_text(victim, "keep\n") && symlink(victim, stage) == 0);
    CHECK(plat_write_file(path, "epsilon\n") && file_equals(victim, "keep\n") && !has_staging_files("/etc/flip"));
    CHECK(symlink(victim, link_path) == 0);
    clear_toast();
    CHECK(!plat_write_file(link_path, "overwrite\n") && toast_is("Could not save") && file_equals(victim, "keep\n"));
    unlink(link_path);
    unlink(victim);

    /* Held directory lock fails within FLIP_WRITE_LOCK_TRIES=1 (~10 ms), never blocking UI for seconds. */
    int dfd = open("/etc/flip", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    CHECK(dfd >= 0 && flock(dfd, LOCK_EX | LOCK_NB) == 0);
    clear_toast();
    long long t0 = plat_now_ms();
    CHECK(!plat_write_file(path, "locked\n") && toast_is("Could not save"));
    long long elapsed = plat_now_ms() - t0;
    CHECK(elapsed < 150 && file_equals(path, "epsilon\n"));
    close(dfd);
    unlink(path);
}

/* 2. Exercise boolean toggles in settings.c under write, sync, rename, and read-back faults. */
struct toggle_case {
    int section; /* 0 Notifications, 1 Emergency alerts, 2 System, 3 Sound & vibration */
    unsigned row_index;
    const char *name;
    int default_val;
};

static void open_toggle_section(int section)
{
    go_home_clean();
    if (section == 0)
        open_notifications_settings();
    else if (section == 1)
        open_alert_settings();
    else if (section == 3)
        open_sound_settings();
    else
        open_input_settings();
}

static void test_all_settings_toggles(void)
{
    static const struct toggle_case cases[] = {
        { 3, 2, "call_vibration", 1 },
        { 3, 4, "message_vibration", 1 },
        { 0, 2, "message_preview", 1 },
        { 1, 0, "alert_master", 1 },
        { 1, 1, "alert_extreme", 1 },
        { 1, 2, "alert_severe", 1 },
        { 1, 3, "alert_amber", 1 },
        { 1, 4, "alert_public", 1 },
        { 1, 5, "alert_state_test", 0 },
        { 1, 6, "alert_test", 0 },
        { 1, 7, "alert_vibration", 1 },
        { 2, 1, "predictive_text", 1 },
    };

    /* Ensure alert_extreme stays 1 while testing alert_severe independently. */
    put_text("/etc/flip/alert_extreme", "1\n");

    for (size_t i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        char path[96];
        snprintf(path, sizeof path, "/etc/flip/%s", cases[i].name);
        unlink(path);
        if (strcmp(cases[i].name, "alert_extreme") != 0)
            put_text("/etc/flip/alert_extreme", "1\n");

        open_toggle_section(cases[i].section);
        bool def = cases[i].default_val != 0;
        CHECK(row_switch_checked(cases[i].row_index) == def);

        /* Clean toggle write. */
        focus_index(cases[i].row_index);
        clear_toast();
        press(K_OK);
        finish_mock_jobs(0);
        bool flipped = !def;
        CHECK(toast_hidden());
        CHECK(row_switch_checked(cases[i].row_index) == flipped);
        CHECK(file_equals(path, flipped ? "1\n" : "0\n") && file_mode(path) == 0600);
        CHECK(!has_staging_files("/etc/flip"));

        /* Pre-publication faults: write ENOSPC, staging fsync EIO, renameat EACCES. */
        static const struct { int mode; int err; } faults[] = {
            { FW_FAIL_WRITE, ENOSPC },
            { FW_FAIL_FILE_SYNC, EIO },
            { FW_FAIL_RENAME, EACCES },
        };
        for (size_t f = 0; f < sizeof faults / sizeof faults[0]; f++) {
            fw_arm(faults[f].mode, faults[f].err);
            clear_toast();
            press(K_OK);
            fw_clear();
            finish_mock_jobs(0);
            CHECK(toast_is("Could not save"));
            CHECK(row_switch_checked(cases[i].row_index) == flipped);
            CHECK(file_equals(path, flipped ? "1\n" : "0\n") && !has_staging_files("/etc/flip"));
        }

        /* Post-rename directory fsync failure: published + "Settings sync failed". */
        fw_arm(FW_FAIL_DIR_SYNC, EIO);
        clear_toast();
        press(K_OK);
        fw_clear();
        finish_mock_jobs(0);
        CHECK(toast_is("Settings sync failed"));
        CHECK(row_switch_checked(cases[i].row_index) == def);
        CHECK(file_equals(path, def ? "1\n" : "0\n") && file_mode(path) == 0600);
        CHECK(!has_staging_files("/etc/flip"));

        /* Read-back corruption (non-numeric and empty): falls back to default, next click repairs file. */
        CHECK(put_text(path, "corrupt\n"));
        settings_tick();
        lv_timer_handler();
        CHECK(row_switch_checked(cases[i].row_index) == def);
        CHECK(put_text(path, ""));
        settings_tick();
        lv_timer_handler();
        CHECK(row_switch_checked(cases[i].row_index) == def);
        clear_toast();
        press(K_OK);
        finish_mock_jobs(0);
        CHECK(file_equals(path, flipped ? "1\n" : "0\n") && row_switch_checked(cases[i].row_index) == flipped);
    }

    /* Ringtone retains its previous selection if publication fails. */
    put_text("/etc/flip/call_sound", "2\n");
    open_sound_settings();
    focus_index(1);press(K_OK);                              /* Volume, then Ringtone */
    CHECK(!strcmp(page_top()->title,"Ringtone"));
    focus_index(3);
    fw_arm(FW_FAIL_WRITE, ENOSPC);
    clear_toast();press(K_OK);fw_clear();
    CHECK(toast_is("Could not save") && !strcmp(page_top()->title,"Ringtone"));
    CHECK(file_equals("/etc/flip/call_sound","2\n"));
    press(K_OK);
    CHECK(!strcmp(page_top()->title,"Sound & vibration") && file_equals("/etc/flip/call_sound","3\n"));

    /* Coupled write fault: disabling alert_extreme writes two files; failing the 2nd write
     * surfaces "Could not save" and leaves each file complete (never torn or with .flipw). */
    put_text("/etc/flip/alert_extreme", "1\n");
    put_text("/etc/flip/alert_severe", "1\n");
    open_alert_settings();
    CHECK(row_switch_checked(1) && row_switch_checked(2) && !row_disabled(2));
    fw_arm_nth(FW_FAIL_WRITE, ENOSPC, 2);
    clear_toast();
    focus_index(1);
    press(K_OK);
    fw_clear();
    finish_mock_jobs(0);
    CHECK(toast_is("Could not save") && !has_staging_files("/etc/flip"));
    CHECK(file_equals("/etc/flip/alert_extreme", "0\n") || file_equals("/etc/flip/alert_extreme", "1\n"));
    CHECK(file_equals("/etc/flip/alert_severe", "0\n") || file_equals("/etc/flip/alert_severe", "1\n"));

    /* Async alert_apply failure: setting stays written, toast "Alert channels unavailable". */
    put_text("/etc/flip/alert_master", "1\n");
    open_alert_settings();
    setenv("FLIPUI_MOCK_DELAY_MS", "500", 1);
    clear_toast();
    focus_index(0); /* Allow alerts: 1 -> 0 */
    press(K_OK);
    unsetenv("FLIPUI_MOCK_DELAY_MS");
    CHECK(finish_mock_jobs(1) >= 1);
    CHECK(toast_is("Alert channels unavailable"));
    CHECK(file_equals("/etc/flip/alert_master", "0\n") && !row_switch_checked(0));

    /* message_preview side-effect: failed write keeps notice visible; clean write hides it. */
    put_text("/etc/flip/message_preview", "1\n");
    open_notifications_settings();
    lv_obj_t *preview_row = lv_group_get_obj_by_index(page_top()->group, 2);   /* Message previews */
    shell_notice_show("+15550100199", "Synthetic preview", NULL, 0);
    CHECK(shell_notice_visible());
    fw_arm(FW_FAIL_WRITE, ENOSPC);
    lv_obj_send_event(preview_row, LV_EVENT_CLICKED, NULL);
    fw_clear();
    CHECK(shell_notice_visible() && file_equals("/etc/flip/message_preview", "1\n"));
    clear_toast();
    lv_obj_send_event(preview_row, LV_EVENT_CLICKED, NULL);
    CHECK(!shell_notice_visible() && file_equals("/etc/flip/message_preview", "0\n"));

    /* predictive_text side-effect vs textarea focus behavior (shell.c:704 vs shell.c:758). */
    put_text("/etc/flip/predictive_text", "1\n");
    open_input_settings();
    open_row("Predictive text");
    CHECK(file_equals("/etc/flip/predictive_text", "0\n") && strcmp(shell_input_mode(), "Abc") == 0);
    go_home_clean();
}

/* Shortcuts, by its row of Display & Home */
static void open_shortcut_settings(void)
{
    apps_open_display();
    open_row("Shortcuts");
}

/* 3. Display (brightness, screen_timeout, theme), Date & time, Sound/Volume, and Shortcuts. */
static void test_display_time_volume_shortcuts(void)
{
    /* ---- Brightness ---- */
    put_text("/etc/flip/brightness", "120\n");
    go_home_clean();
    apps_open_display();
    page_t *disp = page_top();
    lv_obj_t *bright = lv_group_get_obj_by_index(disp->group, 0);
    CHECK(lv_slider_get_value(bright) == 4 && obj_has_exact_label(disp->root, "50%"));   /* stock step of 120 */

    /* Pre-publication faults revert slider and percentage label. */
    static const struct { int mode; int err; } pre[] = {
        { FW_FAIL_WRITE, ENOSPC },
        { FW_FAIL_FILE_SYNC, EIO },
        { FW_FAIL_RENAME, EACCES },
    };
    for (size_t i = 0; i < sizeof pre / sizeof pre[0]; i++) {
        fw_arm(pre[i].mode, pre[i].err);
        clear_toast();
        lv_slider_set_value(bright, 7, LV_ANIM_OFF);                    /* step 7 = level 196 */
        lv_obj_send_event(bright, LV_EVENT_VALUE_CHANGED, NULL);
        fw_clear();
        CHECK(toast_is("Could not save"));
        CHECK(lv_slider_get_value(bright) == 4 && obj_has_exact_label(disp->root, "50%"));   /* stock step of 120 */
        CHECK(file_equals("/etc/flip/brightness", "120\n") && !has_staging_files("/etc/flip"));
    }

    /* Post-rename directory sync failure keeps new slider value and toasts "Settings sync failed". */
    fw_arm(FW_FAIL_DIR_SYNC, EIO);
    clear_toast();
    lv_slider_set_value(bright, 7, LV_ANIM_OFF);
    lv_obj_send_event(bright, LV_EVENT_VALUE_CHANGED, NULL);
    fw_clear();
    CHECK(toast_is("Settings sync failed") && lv_slider_get_value(bright) == 7);
    CHECK(obj_has_exact_label(disp->root, "80%") && file_equals("/etc/flip/brightness", "196\n") && file_mode("/etc/flip/brightness") == 0600);

    /* Read-back mismatch: corrupt text -> 120 (step 4, 50%); out-of-range 400 -> the nearest step, 9 (100%). */
    put_text("/etc/flip/brightness", "corrupt\n");
    go_home_clean();
    apps_open_display();
    CHECK(lv_slider_get_value(lv_group_get_obj_by_index(page_top()->group, 0)) == 4);
    CHECK(obj_has_exact_label(page_top()->root, "50%"));
    put_text("/etc/flip/brightness", "400\n");
    go_home_clean();
    apps_open_display();
    CHECK(lv_slider_get_value(lv_group_get_obj_by_index(page_top()->group, 0)) == 9);
    put_text("/etc/flip/brightness", "120\n");

    /* ---- Screen timeout ---- */
    put_text("/etc/flip/screen_timeout", "60\n");
    go_home_clean();
    apps_open_display();
    lv_obj_t *timeout = lv_group_get_obj_by_index(page_top()->group, 1);
    CHECK(lv_dropdown_get_selected(timeout) == 2);
    for (size_t i = 0; i < sizeof pre / sizeof pre[0]; i++) {
        fw_arm(pre[i].mode, pre[i].err);
        clear_toast();
        lv_dropdown_set_selected(timeout, 5); /* Never (0) */
        lv_obj_send_event(timeout, LV_EVENT_VALUE_CHANGED, NULL);
        fw_clear();
        CHECK(toast_is("Could not save") && lv_dropdown_get_selected(timeout) == 2);
        CHECK(file_equals("/etc/flip/screen_timeout", "60\n"));
    }
    fw_arm(FW_FAIL_DIR_SYNC, EIO);
    clear_toast();
    lv_dropdown_set_selected(timeout, 5);
    lv_obj_send_event(timeout, LV_EVENT_VALUE_CHANGED, NULL);
    fw_clear();
    CHECK(toast_is("Settings sync failed") && lv_dropdown_get_selected(timeout) == 5 && file_equals("/etc/flip/screen_timeout", "0\n"));

    /* Read-back non-table integer ("45\n"): failed write keeps on-disk "45\n" and toasts "Could not save". */
    put_text("/etc/flip/screen_timeout", "45\n");
    go_home_clean();
    apps_open_display();
    timeout = lv_group_get_obj_by_index(page_top()->group, 1);
    fw_arm(FW_FAIL_WRITE, ENOSPC);
    clear_toast();
    lv_dropdown_set_selected(timeout, 3);
    lv_obj_send_event(timeout, LV_EVENT_VALUE_CHANGED, NULL);
    fw_clear();
    CHECK(toast_is("Could not save") && file_equals("/etc/flip/screen_timeout", "45\n"));
    put_text("/etc/flip/screen_timeout", "60\n");

    /* ---- Appearance (theme) ---- */
    put_text("/etc/flip/theme", "light\n");
    go_home_clean();
    apps_open_display();
    lv_obj_t *appearance = lv_group_get_obj_by_index(page_top()->group, 2);
    CHECK(!shell_dark_mode() && lv_dropdown_get_selected(appearance) == 0);
    for (size_t i = 0; i < sizeof pre / sizeof pre[0]; i++) {
        fw_arm(pre[i].mode, pre[i].err);
        clear_toast();
        lv_dropdown_set_selected(appearance, 1);
        lv_obj_send_event(appearance, LV_EVENT_VALUE_CHANGED, NULL);
        fw_clear();
        CHECK(toast_is("Could not save") && !shell_dark_mode() && lv_dropdown_get_selected(appearance) == 0);
        CHECK(file_equals("/etc/flip/theme", "light\n"));
    }
    fw_arm(FW_FAIL_DIR_SYNC, EIO);
    clear_toast();
    lv_dropdown_set_selected(appearance, 1);
    lv_obj_send_event(appearance, LV_EVENT_VALUE_CHANGED, NULL);
    fw_clear();
    CHECK(toast_is("Settings sync failed") && shell_dark_mode() && lv_dropdown_get_selected(appearance) == 1);
    CHECK(file_equals("/etc/flip/theme", "dark\n") && file_mode("/etc/flip/theme") == 0600);
    /* Restore light mode cleanly. */
    clear_toast();
    lv_dropdown_set_selected(appearance, 0);
    lv_obj_send_event(appearance, LV_EVENT_VALUE_CHANGED, NULL);
    CHECK(toast_hidden() && !shell_dark_mode() && file_equals("/etc/flip/theme", "light\n"));

    /* ---- Time format (Date & time, "Use 24-hour format" switch row) ---- */
    put_text("/etc/flip/time_format", "12\n");
    go_home_clean();
    settings_open_time();
    lv_obj_t *fmt = lv_group_get_obj_by_index(page_top()->group, 5);
    lv_obj_t *fmt_switch = lv_obj_get_child(fmt, -1);
    CHECK(!shell_24_hour_time() && !lv_obj_has_state(fmt_switch, LV_STATE_CHECKED));
    for (size_t i = 0; i < sizeof pre / sizeof pre[0]; i++) {
        fw_arm(pre[i].mode, pre[i].err);
        clear_toast();
        lv_obj_send_event(fmt, LV_EVENT_CLICKED, NULL);
        fw_clear();
        CHECK(toast_is("Could not save") && !shell_24_hour_time() && !lv_obj_has_state(fmt_switch, LV_STATE_CHECKED));
        CHECK(file_equals("/etc/flip/time_format", "12\n"));
    }
    fw_arm(FW_FAIL_DIR_SYNC, EIO);
    clear_toast();
    lv_obj_send_event(fmt, LV_EVENT_CLICKED, NULL);
    fw_clear();
    CHECK(toast_is("Settings sync failed") && shell_24_hour_time() && lv_obj_has_state(fmt_switch, LV_STATE_CHECKED));
    CHECK(file_equals("/etc/flip/time_format", "24\n") && file_mode("/etc/flip/time_format") == 0600);
    clear_toast();
    lv_obj_send_event(fmt, LV_EVENT_CLICKED, NULL);
    CHECK(toast_hidden() && !shell_24_hour_time() && file_equals("/etc/flip/time_format", "12\n"));

    /* ---- Sound & Volume (slider + physical keys + audio daemon rollback) ----
     * The slider moves stock's 15 media steps: position p stores (p*100+7)/15, a stored v shows at (v*15+50)/100. */
    put_text("/etc/flip/volume", "70\n");
    go_home_clean();
    apps_open_sound();
    lv_obj_t *vol = lv_group_get_obj_by_index(page_top()->group, 0);
    CHECK(lv_slider_get_value(vol) == 11 && obj_has_exact_label(page_top()->root, "11 / 15"));   /* 70 */
    for (size_t i = 0; i < sizeof pre / sizeof pre[0]; i++) {
        fw_arm(pre[i].mode, pre[i].err);
        clear_toast();
        lv_slider_set_value(vol, 13, LV_ANIM_OFF);                       /* would store 87 */
        lv_obj_send_event(vol, LV_EVENT_VALUE_CHANGED, NULL);
        fw_clear();
        CHECK(toast_is("Could not save") && lv_slider_get_value(vol) == 11 && obj_has_exact_label(page_top()->root, "11 / 15"));
        CHECK(file_equals("/etc/flip/volume", "70\n") && finish_mock_jobs(0) == 0);
    }
    /* Directory sync failure on Sound slider shows "Settings sync failed". */
    setenv("FLIPUI_MOCK_DELAY_MS", "500", 1);
    fw_arm(FW_FAIL_DIR_SYNC, EIO);
    clear_toast();
    lv_slider_set_value(vol, 12, LV_ANIM_OFF);                           /* stores 80 */
    lv_obj_send_event(vol, LV_EVENT_VALUE_CHANGED, NULL);
    fw_clear();
    unsetenv("FLIPUI_MOCK_DELAY_MS");
    CHECK(toast_is("Settings sync failed") && lv_slider_get_value(vol) == 12 && file_equals("/etc/flip/volume", "80\n"));
    CHECK(finish_mock_jobs(0) == 1);

    /* Physical K_VOLUP on directory sync failure: value is published (never "Could not save"), the writer says
     * "Settings sync failed"; the Sound page in front shows the level itself, so the key opens no panel over it.
     * One step up from 80: 87. */
    setenv("FLIPUI_MOCK_DELAY_MS", "500", 1);
    fw_arm(FW_FAIL_DIR_SYNC, EIO);
    clear_toast();
    apps_volume_key(K_VOLUP);
    fw_clear();
    unsetenv("FLIPUI_MOCK_DELAY_MS");
    CHECK(toast_is("Settings sync failed") && !page_volume_panel_shown() && obj_has_exact_label(page_top()->root, "13 / 15"));
    CHECK(file_equals("/etc/flip/volume", "87\n") && file_mode("/etc/flip/volume") == 0600);
    CHECK(finish_mock_jobs(0) == 1);

    /* Audio service failure rolls back /etc/flip/volume and slider to volume_applied (87, step 13). */
    setenv("FLIPUI_MOCK_DELAY_MS", "500", 1);
    clear_toast();
    lv_slider_set_value(vol, 6, LV_ANIM_OFF);                            /* stores 40 */
    lv_obj_send_event(vol, LV_EVENT_VALUE_CHANGED, NULL);
    unsetenv("FLIPUI_MOCK_DELAY_MS");
    CHECK(file_equals("/etc/flip/volume", "40\n"));
    CHECK(finish_mock_jobs(1) == 1);
    CHECK(toast_is("Audio unavailable") && file_equals("/etc/flip/volume", "87\n") && lv_slider_get_value(vol) == 13);

    /* Double fault: audio service fails AND rollback write fails -> unapplied 40 stays on disk, "Could not save" toast. */
    setenv("FLIPUI_MOCK_DELAY_MS", "500", 1);
    lv_slider_set_value(vol, 6, LV_ANIM_OFF);                            /* stores 40 */
    lv_obj_send_event(vol, LV_EVENT_VALUE_CHANGED, NULL);
    unsetenv("FLIPUI_MOCK_DELAY_MS");
    fw_arm(FW_FAIL_WRITE, ENOSPC);
    clear_toast();
    CHECK(finish_mock_jobs(1) == 1);
    fw_clear();
    CHECK(toast_is("Could not save") && file_equals("/etc/flip/volume", "40\n"));
    put_text("/etc/flip/volume", "70\n");

    /* ---- Shortcuts ---- */
    unlink("/etc/flip/shortcuts");
    go_home_clean();
    open_shortcut_settings();
    CHECK(strcmp(page_top()->title, "Shortcuts") == 0 && obj_has_text(page_top()->root, "No shortcuts"));
    press(K_OK); /* -> Add shortcuts */
    CHECK(strcmp(page_top()->title, "Add shortcuts") == 0);
    for (size_t i = 0; i < sizeof pre / sizeof pre[0]; i++) {
        fw_arm(pre[i].mode, pre[i].err);
        clear_toast();
        press(K_OK); /* try adding Phone */
        fw_clear();
        CHECK(toast_is("Could not save") && strcmp(page_top()->title, "Add shortcuts") == 0);
        CHECK(access("/etc/flip/shortcuts", F_OK) < 0 && !has_staging_files("/etc/flip"));
    }
    fw_arm(FW_FAIL_DIR_SYNC, EIO);
    clear_toast();
    press(K_OK);
    fw_clear();
    CHECK(toast_is("Settings sync failed") && strcmp(page_top()->title, "Shortcuts") == 0);
    CHECK(file_equals("/etc/flip/shortcuts", "Phone\n") && file_mode("/etc/flip/shortcuts") == 0600);
    CHECK(obj_has_text(page_top()->root, "Phone"));

    /* Corrupt/unknown lines in /etc/flip/shortcuts are ignored while valid entries load. */
    put_text("/etc/flip/shortcuts", "BogusApp\nGallery\n\n");
    go_home_clean();
    open_shortcut_settings();
    CHECK(obj_has_text(page_top()->root, "Gallery") && !obj_has_text(page_top()->root, "BogusApp"));
}

/* 4. Wallpaper preset and photo saves under write, sync, rename, and read-back faults. */
static void test_wallpaper_durability(void)
{
    const char *wp = getenv("FLIP_WALLPAPER_STATE");
    CHECK(wp && wp[0]);
    char wp_dir[512];
    snprintf(wp_dir, sizeof wp_dir, "%s", wp);
    char *slash = strrchr(wp_dir, '/');
    if (slash)
        *slash = 0;

    unlink(wp);
    go_home_clean();
    lv_obj_t *home = page_top()->root;

    wallpaper_open(NULL);
    CHECK(strcmp(page_top()->title, "Wallpaper") == 0);
    /* Select Ocean (index 1). */
    focus_index(1);
    clear_toast();
    press(K_OK);
    CHECK(toast_hidden() && file_equals(wp, "1\n") && file_mode(wp) == 0600 && !has_staging_files(wp_dir));
    CHECK(lv_color_to_u32(lv_obj_get_style_bg_color(home, 0)) == 0xff102840);
    CHECK(row_has_symbol(lv_group_get_obj_by_index(page_top()->group, 1), LV_SYMBOL_OK));

    /* Pre-publication faults attempting Forest (index 2) keep Ocean on disk and Home. */
    static const struct { int mode; int err; } pre[] = {
        { FW_FAIL_WRITE, ENOSPC },
        { FW_FAIL_FILE_SYNC, EIO },
        { FW_FAIL_RENAME, EACCES },
    };
    for (size_t i = 0; i < sizeof pre / sizeof pre[0]; i++) {
        focus_index(2);
        fw_arm(pre[i].mode, pre[i].err);
        clear_toast();
        press(K_OK);
        fw_clear();
        CHECK(toast_is("Could not save") && file_equals(wp, "1\n") && !has_staging_files(wp_dir));
        CHECK(lv_color_to_u32(lv_obj_get_style_bg_color(home, 0)) == 0xff102840);
        CHECK(row_has_symbol(lv_group_get_obj_by_index(page_top()->group, 1), LV_SYMBOL_OK));
    }

    /* Post-rename directory sync failure applies Forest ("2\n", 0x173029) and toasts "Settings sync failed". */
    focus_index(2);
    fw_arm(FW_FAIL_DIR_SYNC, EIO);
    clear_toast();
    press(K_OK);
    fw_clear();
    CHECK(toast_is("Settings sync failed") && file_equals(wp, "2\n") && file_mode(wp) == 0600);
    CHECK(lv_color_to_u32(lv_obj_get_style_bg_color(home, 0)) == 0xff173029);
    CHECK(row_has_symbol(lv_group_get_obj_by_index(page_top()->group, 2), LV_SYMBOL_OK));

    /* Photo wallpaper job failure (status=1): previous Forest preset stays intact on disk and Home. */
    go_home_clean();
    setenv("FLIPUI_MOCK_DELAY_MS", "500", 1);
    clear_toast();
    wallpaper_photo((void *)"/tmp/synthetic.png");
    unsetenv("FLIPUI_MOCK_DELAY_MS");
    CHECK(strcmp(page_top()->title, "Wallpaper") == 0);
    CHECK(finish_mock_jobs(1) == 1);
    CHECK(toast_is("Wallpaper unavailable") && file_equals(wp, "2\n"));
    CHECK(lv_color_to_u32(lv_obj_get_style_bg_color(home, 0)) == 0xff173029);
    CHECK(lv_obj_get_style_bg_image_src(home, 0) == NULL);

    /* Photo wallpaper status=0 with read-back mismatch (file still "2\n", not 261120-byte photo): refused! */
    setenv("FLIPUI_MOCK_DELAY_MS", "500", 1);
    clear_toast();
    wallpaper_photo((void *)"/tmp/synthetic.png");
    unsetenv("FLIPUI_MOCK_DELAY_MS");
    CHECK(finish_mock_jobs(0) == 1);
    CHECK(toast_is("Wallpaper unavailable") && file_equals(wp, "2\n"));
    CHECK(lv_obj_get_style_bg_image_src(home, 0) == NULL);

    /* Photo wallpaper status=0 with truncated 100-byte raster on read-back: refused + fallback to Default. */
    char truncated[100];
    memset(truncated, 0x20, sizeof truncated);
    CHECK(write_raw_file(wp, truncated, sizeof truncated, 0600));
    setenv("FLIPUI_MOCK_DELAY_MS", "500", 1);
    clear_toast();
    wallpaper_photo((void *)"/tmp/synthetic.png");
    unsetenv("FLIPUI_MOCK_DELAY_MS");
    CHECK(finish_mock_jobs(0) == 1);
    CHECK(toast_is("Wallpaper unavailable"));
    CHECK(lv_color_to_u32(lv_obj_get_style_bg_color(home, 0)) == 0xff1d2430 && lv_obj_get_style_bg_image_src(home, 0) == NULL);

    /* Photo wallpaper status=0 with valid 261120-byte dimmed raster -> "Wallpaper set" + backdrop active. */
    size_t raster_len = 240 * 272 * 4;
    unsigned char *raster = malloc(raster_len);
    CHECK(raster != NULL);
    memset(raster, 32, raster_len);
    CHECK(write_raw_file(wp, raster, raster_len, 0600));
    setenv("FLIPUI_MOCK_DELAY_MS", "500", 1);
    clear_toast();
    wallpaper_photo((void *)"/tmp/synthetic.png");
    unsetenv("FLIPUI_MOCK_DELAY_MS");
    CHECK(finish_mock_jobs(0) == 1);
    CHECK(toast_is("Wallpaper set") && lv_obj_get_style_bg_image_src(home, 0) != NULL);

    /* Photo wallpaper status=3 (PublicationUnconfirmed) -> "Settings sync failed" + backdrop active. */
    memset(raster, 40, raster_len);
    CHECK(write_raw_file(wp, raster, raster_len, 0600));
    free(raster);
    setenv("FLIPUI_MOCK_DELAY_MS", "500", 1);
    clear_toast();
    wallpaper_photo((void *)"/tmp/synthetic.png");
    unsetenv("FLIPUI_MOCK_DELAY_MS");
    CHECK(finish_mock_jobs(3) == 1);
    CHECK(toast_is("Settings sync failed") && lv_obj_get_style_bg_image_src(home, 0) != NULL);

    /* Corrupt record ("9\n") + recovery by clicking Default ("0\n"). */
    CHECK(put_text(wp, "9\n"));
    wallpaper_attach(page_top());
    CHECK(lv_obj_get_style_bg_image_src(home, 0) == NULL);
    CHECK(lv_color_to_u32(lv_obj_get_style_bg_color(home, 0)) == 0xff1d2430);
    wallpaper_open(NULL);
    focus_index(0); /* Default: record_valid is false, so clicking Default rewrites "0\n" */
    clear_toast();
    press(K_OK);
    CHECK(toast_hidden() && file_equals(wp, "0\n") && file_mode(wp) == 0600);
}

/* 5. Speed dial persistence (contacts_app.c -> fc_save in contacts.c) under sync, rename, and stale-read faults. */
static void test_speed_dial_durability(void)
{
    const char *contacts_path = getenv("FLIP_CONTACTS");
    CHECK(contacts_path && contacts_path[0]);
    char cdir[512];
    snprintf(cdir, sizeof cdir, "%s", contacts_path);
    char *slash = strrchr(cdir, '/');
    if (slash)
        *slash = 0;

    const char *initial = "FLIPCONTACTS 1\nN 3\nC 1\t0\tAlex Rivera\t\t\tm:+15550100100\nC 2\t0\tMorgan Chen\t\t\tm:+15550100101\n";
    CHECK(put_text(contacts_path, initial));

    go_home_clean();
    contacts_speed_settings();
    CHECK(strcmp(page_top()->title, "Speed dial") == 0);
    press(K_OK); /* Slot 2 -> Assign speed dial */
    CHECK(strcmp(page_top()->title, "Assign speed dial") == 0);

    /* Staging fsync failure in fc_save: "Could not save contacts", file untouched, no mkstemp leftover. */
    fc_fault = FC_FAIL_FILE_SYNC;
    clear_toast();
    press(K_OK);
    fc_fault = FC_NONE;
    CHECK(toast_is("Could not save contacts") && strcmp(page_top()->title, "Assign speed dial") == 0);
    CHECK(file_equals(contacts_path, initial) && !has_staging_files(cdir));

    /* Rename failure in fc_save: "Could not save contacts", file untouched, no mkstemp leftover. */
    fc_fault = FC_FAIL_RENAME;
    clear_toast();
    press(K_OK);
    fc_fault = FC_NONE;
    CHECK(toast_is("Could not save contacts") && strcmp(page_top()->title, "Assign speed dial") == 0);
    CHECK(file_equals(contacts_path, initial) && !has_staging_files(cdir));

    /* Directory fsync failure in fc_save: new speed-dial entry is published (never reported as failed). */
    fc_fault = FC_FAIL_DIR_SYNC;
    clear_toast();
    press(K_OK);
    fc_fault = FC_NONE;
    CHECK(!toast_is("Could not save contacts") && strcmp(page_top()->title, "Speed dial") == 0);
    CHECK(file_mode(contacts_path) == 0600 && !has_staging_files(cdir));
    char number[32] = "";
    CHECK(contacts_speed_hold(2, number, sizeof number) && strcmp(number, "+15550100100") == 0);
}

int main(void)
{
    if (!getenv("FLIPUI_MOCK") || !getenv("FLIPUI_FAKEFB")) {
        fputs("settings_store_fixture requires FLIPUI_MOCK and FLIPUI_FAKEFB\n", stderr);
        return 2;
    }
    plat_init();
    shell_init();
    apps_start();
    shell_key(K_LID, 0);
    settle();

    test_plat_write_wrapper();
    test_all_settings_toggles();
    test_display_time_volume_shortcuts();
    test_wallpaper_durability();
    test_speed_dial_durability();

    go_home_clean();
    shell_shutdown();
    plat_shutdown();

    printf("%d/%d checks passed\n", checks - fails, checks);
    return fails != 0 ? 1 : 0;
}
