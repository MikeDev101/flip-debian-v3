/* Event-driven first-ready boot milestone (LTE data + IMS registration).
 *
 * Stock firmware trace (build/android-rt/vendor/lib/libmtk-ril.so, librilfusion.so):
 * - IMS registration: RmcImsControlUrcHandler::handleImsRegistrationInfo (@0x1ec980)
 *   parses "+CIREGU: <reg_info>[,<ext_info>]" -> RFX 53572 / external URC 3041 with
 *   int[3] = {reg_info, ext_info, slot_id} (mtkRadioEx::imsRegistrationInfoInd @0x70c40).
 *   Void URC 1037 is ignored (0 RIL 112 polls); URC 3136 carries SIP URI PII and is ignored.
 * - IMS loss: URC 3041(0), URC 3043 / RFX 53570 (@0x1ec8a8), URC 3052 / RFX 53574 (@0x1ecb48).
 * - LTE data registration: typed RIL 21 (dr_parse: reg_state in {1,5}, DR_TYPE_LTE,
 *   rat in {14,19}), triggered by +CEREG and URC 3002 / RFX 51580 (@0x2157c8).
 * - Radio state: RIL_Init (@0x2a2d48) sets s_state_mutex[0..3] (0x303618) and
 *   sState[0..3] = 1 (0x303628); setRadioState (@0x2a2c9c) locks s_state_mutex[slot],
 *   stores sState[slot], unlocks, and emits URC 1000 on the RFX thread; onStateRequest
 *   (@0x2a2ee0) reads sState[slot] unlocked and calls mtkLogI. Sampled only on flip-rild's
 *   main thread outside mutex and vendor callbacks; absent/unavailable state is never ON.
 */

enum {
    BM_PS_STATE_URC = 3002, BM_PS_STATE_RFX = 51580,
    BM_IMS_REG_URC = 3041, BM_IMS_REG_RFX = 53572,
    BM_IMS_DISABLE_URC = 3043, BM_IMS_DISABLE_RFX = 53570,
    BM_SIM_PLUG_OUT_URC = 3064, BM_SIM_PLUG_OUT_RFX = 51060,
    BM_REFRESH_RADIO = 2048, BM_REFRESH_RECEIPT = 4096,
};
enum { BM_RECEIPT_ERROR = -1, BM_RECEIPT_MISSING = 0, BM_RECEIPT_VALID = 1 };

#ifndef BM_LOCK_TRIES
#define BM_LOCK_TRIES 200
#endif

#ifdef FLIP_RILD_HOST_TEST
static long long bm_test_boottime_ms = -1;
#endif

static const char *bm_receipt_path(void)
{
    const char *path = getenv("FLIP_RADIO_FIRST_READY");
    return path && *path ? path : "/run/flip-radio-first-ready";
}

static bool bm_boottime_ms(long long *out)
{
#ifdef FLIP_RILD_HOST_TEST
    long long simulated = __atomic_load_n(&bm_test_boottime_ms, __ATOMIC_RELAXED);
    if (simulated >= 0) { *out = simulated; return true; }
#endif
    struct timespec boot;
    if (clock_gettime(CLOCK_BOOTTIME, &boot)) return false;
    long long ms = boot.tv_sec * 1000LL + boot.tv_nsec / 1000000;
    if (ms < 0) return false;
    *out = ms;
    return true;
}

/* Same per-boot /run marker format as /run/flip-ui/home-first-frame: "<pid> <boottime_ms>\n". */
static bool bm_parse_receipt(const char *buf, size_t len, long *pid_out, long long *ms_out)
{
    if (!buf || len < 4 || len > 48 || buf[len - 1] != '\n') return false;
    if (memchr(buf, 0, len) || memchr(buf, '\n', len - 1) || buf[0] < '1' || buf[0] > '9') return false;
    char copy[49];
    memcpy(copy, buf, len);
    copy[len] = 0;
    errno = 0;
    char *end = NULL;
    long pid = strtol(copy, &end, 10);
    if (errno || end == copy || pid <= 0 || *end != ' ') return false;
    const char *p = end + 1;
    if (*p < '0' || *p > '9' || (*p == '0' && p[1] != '\n')) return false;
    errno = 0;
    long long ms = strtoll(p, &end, 10);
    if (errno || end == p || ms < 0 || end != copy + len - 1) return false;
    *pid_out = pid;
    *ms_out = ms;
    return true;
}

static bool bm_split_path(const char *path, char dir_out[PATH_MAX], const char **name_out)
{
    if (!path) return false;
    size_t len = strlen(path);
    if (!len || len >= PATH_MAX) return false;
    const char *slash = strrchr(path, '/');
    if (slash) {
        size_t n = (size_t)(slash - path);
        memcpy(dir_out, path, n ? n : 1);
        dir_out[n ? n : 1] = 0;
        *name_out = slash + 1;
    } else {
        memcpy(dir_out, ".", 2);
        *name_out = path;
    }
    size_t name_len = strlen(*name_out);
    return name_len > 0 && name_len <= 240 && strcmp(*name_out, ".") != 0 && strcmp(*name_out, "..") != 0;
}

static void bm_close_keep_errno(int fd)
{
    int saved = errno;
    if (fd >= 0) (void)close(fd);
    errno = saved;
}

static int bm_inspect_at(int dfd, const char *name, long long ceiling_ms, long long *existing_ms)
{
    struct stat st = {0};
    if (fstatat(dfd, name, &st, AT_SYMLINK_NOFOLLOW) != 0)
        return errno == ENOENT ? BM_RECEIPT_MISSING : BM_RECEIPT_ERROR;
    if (!S_ISREG(st.st_mode)) {
        errno = S_ISLNK(st.st_mode) ? ELOOP : S_ISDIR(st.st_mode) ? EISDIR : EINVAL;
        return BM_RECEIPT_ERROR;
    }
    int fd = openat(dfd, name, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0) return errno == ENOENT ? BM_RECEIPT_MISSING : BM_RECEIPT_ERROR;
    if (fstat(fd, &st) != 0) { bm_close_keep_errno(fd); return BM_RECEIPT_ERROR; }
    if (!S_ISREG(st.st_mode)) { close(fd); errno = EINVAL; return BM_RECEIPT_ERROR; }
    char buf[64];
    size_t used = 0;
    while (used < sizeof buf) {
        ssize_t n = read(fd, buf + used, sizeof buf - used);
        if (n < 0) {
            if (errno == EINTR) continue;
            bm_close_keep_errno(fd);
            return BM_RECEIPT_ERROR;
        }
        if (n == 0) break;
        used += (size_t)n;
    }
    close(fd);
    long pid = 0;
    long long ms = -1;
    if (used == sizeof buf || !bm_parse_receipt(buf, used, &pid, &ms)) {
        errno = EPROTO;
        return BM_RECEIPT_ERROR;
    }
    long long upper = ceiling_ms, live_ms = -1;
    if (bm_boottime_ms(&live_ms) && live_ms > upper) upper = live_ms;
    if (upper >= 0 && ms > upper + 10) { errno = ESTALE; return BM_RECEIPT_ERROR; }
    *existing_ms = ms;
    return BM_RECEIPT_VALID;
}

static int bm_inspect_existing_receipt(const char *path, long long *existing_ms)
{
    char dir[PATH_MAX];
    const char *name = NULL;
    if (!bm_split_path(path, dir, &name)) { errno = EINVAL; return BM_RECEIPT_ERROR; }
    int dfd = open(dir, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (dfd < 0) return BM_RECEIPT_ERROR;
    long long ceiling_ms = -1;
    (void)bm_boottime_ms(&ceiling_ms);
    int rc = bm_inspect_at(dfd, name, ceiling_ms, existing_ms);
    bm_close_keep_errno(dfd);
    return rc;
}

/* Write-once per-boot publication under directory flock + ".<name>.flipw" staging
 * + atomic linkat(..., 0). Never unlinks or overwrites an existing target.
 * Returns: 1 published now, 0 valid receipt already existed, -1 error (errno set). */
static int bm_publish_receipt(const char *path, long pin_pid, long long now_ms, long long *recorded_ms)
{
    char dir[PATH_MAX], staging[260], line[64];
    const char *name = NULL;
    if (!bm_split_path(path, dir, &name) || pin_pid <= 0 || now_ms < 0) { errno = EINVAL; return -1; }
    int len = snprintf(line, sizeof line, "%ld %lld\n", pin_pid, now_ms);
    if (len <= 0 || (size_t)len >= sizeof line) { errno = EOVERFLOW; return -1; }
    snprintf(staging, sizeof staging, ".%s.flipw", name);

    int dfd = open(dir, O_RDONLY | O_DIRECTORY | O_CLOEXEC), fd = -1;
    if (dfd < 0) return -1;
    for (int tries = 0; flock(dfd, LOCK_EX | LOCK_NB) != 0; tries++) {
        if ((errno != EWOULDBLOCK && errno != EINTR) || tries >= BM_LOCK_TRIES) {
            if (errno == EWOULDBLOCK || errno == EINTR) errno = EBUSY;
            bm_close_keep_errno(dfd);
            return -1;
        }
        struct timespec pause = {0, 10 * 1000 * 1000};
        (void)nanosleep(&pause, NULL);
    }

    long long existing_ms = -1;
    int state = bm_inspect_at(dfd, name, now_ms, &existing_ms);
    if (state == BM_RECEIPT_VALID) {
        (void)unlinkat(dfd, staging, 0);
        close(dfd);
        *recorded_ms = existing_ms;
        return 0;
    }
    if (state != BM_RECEIPT_MISSING) { bm_close_keep_errno(dfd); return -1; }

    if (unlinkat(dfd, staging, 0) != 0 && errno != ENOENT) { bm_close_keep_errno(dfd); return -1; }
    fd = openat(dfd, staging, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC | O_NOFOLLOW, 0644);
    if (fd < 0) { bm_close_keep_errno(dfd); return -1; }

    for (size_t done = 0; done < (size_t)len;) {
        ssize_t n = write(fd, line + done, (size_t)len - done);
        if (n < 0) { if (errno == EINTR) continue; goto staged_fail; }
        if (n == 0) { errno = EIO; goto staged_fail; }
        done += (size_t)n;
    }
    if (fchmod(fd, 0644) != 0) goto staged_fail;
    if (close(fd) != 0) { fd = -1; goto staged_fail; }
    fd = -1;

    if (linkat(dfd, staging, dfd, name, 0) == 0) {
        (void)unlinkat(dfd, staging, 0);
        close(dfd);
        *recorded_ms = now_ms;
        return 1;
    }
    if (errno == EEXIST && bm_inspect_at(dfd, name, now_ms, &existing_ms) == BM_RECEIPT_VALID) {
        (void)unlinkat(dfd, staging, 0);
        close(dfd);
        *recorded_ms = existing_ms;
        return 0;
    }

staged_fail:
    {
        int saved = errno;
        if (fd >= 0) (void)close(fd);
        (void)unlinkat(dfd, staging, 0);
        (void)close(dfd);
        errno = saved;
        return -1;
    }
}

#ifndef BM_RECEIPT_IO_ONLY

static bool bm_lte_confirmed, bm_ims_confirmed, bm_radio_on_cached, bm_radio_sampled, bm_recorded;
static bool bm_publish_inflight, bm_publish_pending, bm_r21_requested;
static unsigned long long bm_reg_generation = 1, bm_inflight_generation, bm_radio_seq;
static long long bm_pending_ms = -1, bm_recorded_ms = -1;

static bool bm_radio_on_locked(void)
{
    return !__atomic_load_n(&shutting_down, __ATOMIC_RELAXED) && bm_radio_on_cached;
}

static void bm_clear_lte_locked(void)
{
    bm_lte_confirmed = bm_r21_requested = false;
    bm_inflight_generation = 0;
    if (++bm_reg_generation == 0) bm_reg_generation = 1;
}

static void bm_clear_ims_locked(void)
{
    bm_ims_confirmed = false;
}

static void bm_clear_all_locked(void) { bm_clear_lte_locked(); bm_clear_ims_locked(); }

static void bm_invalidate_radio_state_locked(void)
{
    bm_radio_seq++;
    bm_radio_on_cached = bm_radio_sampled = false;
    bm_clear_all_locked();
}

static bool bm_ready_locked(void)
{
    return bm_lte_confirmed && bm_ims_confirmed && sim == 1 && bm_radio_on_locked();
}

static void bm_maybe_arm_locked(void)
{
    if (bm_recorded || bm_publish_inflight || bm_publish_pending || !bm_ready_locked()) return;
    /* Once witnessed, a later disconnect cannot change the first-ready time. */
    if (bm_pending_ms < 0 && !bm_boottime_ms(&bm_pending_ms)) return;
    bm_publish_pending = true;
    refresh |= BM_REFRESH_RECEIPT;
    wake_backend();
}

static void *bm_write_receipt(void *unused)
{
    (void)unused;
    pthread_mutex_lock(&mutex);
    long long target_ms = bm_pending_ms;
    pthread_mutex_unlock(&mutex);

    long long final_ms = -1;
    int rc = bm_publish_receipt(bm_receipt_path(), (long)getpid(), target_ms, &final_ms);

    pthread_mutex_lock(&mutex);
    bm_publish_inflight = false;
    if (rc >= 0) { bm_recorded = true; bm_recorded_ms = final_ms; }
    pthread_mutex_unlock(&mutex);

    if (rc == 1) {
        char note[96];
        snprintf(note, sizeof note, "+FLIPRADIO: first-ready milestone recorded ms=%lld", final_ms);
        event(note);
    } else if (rc < 0) {
        event("ERROR boot milestone receipt publication failed");
    }
    return NULL;
}

/* A contended filesystem must leave both the RFX thread and the control loop responsive. */
static void bm_start_receipt_writer(void)
{
    pthread_mutex_lock(&mutex);
    bool start = bm_publish_pending && !bm_publish_inflight && !bm_recorded;
    if (start) {
        bm_publish_pending = false;
        bm_publish_inflight = true;
    }
    pthread_mutex_unlock(&mutex);
    if (!start) return;

    pthread_t writer;
    if (pthread_create(&writer, NULL, bm_write_receipt, NULL) == 0) {
        pthread_detach(writer);
        return;
    }
    pthread_mutex_lock(&mutex);
    bm_publish_inflight = false;
    pthread_mutex_unlock(&mutex);
    event("ERROR boot milestone receipt writer could not start");
}

static void bm_init(void)
{
    long long existing_ms = -1;
    if (bm_inspect_existing_receipt(bm_receipt_path(), &existing_ms) == BM_RECEIPT_VALID) {
        pthread_mutex_lock(&mutex);
        bm_recorded = true;
        bm_recorded_ms = existing_ms;
        pthread_mutex_unlock(&mutex);
    }
}

static void bm_refresh_radio_state(void)
{
    pthread_mutex_lock(&mutex);
    unsigned long long seq = bm_radio_seq;
    pthread_mutex_unlock(&mutex);

    int st = (!__atomic_load_n(&shutting_down, __ATOMIC_RELAXED) && ril && ril->state) ? ril->state(0) : -1;

    pthread_mutex_lock(&mutex);
    if (seq == bm_radio_seq) {
        bm_radio_sampled = true;
        bm_radio_on_cached = (st == 10);
        if (st != 10) bm_clear_all_locked();
        else bm_maybe_arm_locked();
    }
    pthread_mutex_unlock(&mutex);
}

static unsigned long long bm_stamp_data_registration_locked(void)
{
    bm_r21_requested = false;
    bm_inflight_generation = bm_reg_generation;
    return bm_reg_generation;
}

static void bm_on_sim_state_locked(int prev_sim, int new_sim)
{
    if (new_sim == 1) bm_maybe_arm_locked();
    else if (prev_sim == 1 || new_sim == 0 || new_sim == 2) bm_clear_all_locked();
}

static void bm_on_cereg_locked(int state, int parsed_rat)
{
    if ((state != 1 && state != 5) || (parsed_rat >= 0 && parsed_rat != 7 && parsed_rat != 9))
        bm_clear_lte_locked();
}

static bool bm_on_ps_network_urc(const void *data, size_t size)
{
    if (!data || size < 3 * sizeof(int) || size % sizeof(int) != 0) {
        event("ERROR malformed PS network state indication");
        return false;
    }
    int state = -1, rat = -1;
    memcpy(&state, data, sizeof state);
    memcpy(&rat, (const char *)data + 2 * sizeof(int), sizeof rat);
    bool is_lte = (state == 1 || state == 5) && (rat == 14 || rat == 19), need_r21 = false;
    pthread_mutex_lock(&mutex);
    if (!is_lte) bm_clear_lte_locked();
    else if (!bm_recorded && !bm_lte_confirmed && sim != 0 && sim != 2 &&
             bm_radio_on_locked() && !bm_r21_requested && bm_inflight_generation != bm_reg_generation) {
        bm_r21_requested = need_r21 = true;
    }
    pthread_mutex_unlock(&mutex);
    return need_r21;
}

static void bm_on_data_registration_locked(int error, const dr_info *info, unsigned long long request_generation)
{
    bm_r21_requested = false;
    bm_inflight_generation = 0;
    if (request_generation != bm_reg_generation) {
        if (!error && !bm_recorded && sim == 1 && (network_registration[0] == 1 || network_registration[0] == 5))
            __atomic_store_n(&signal_request_dirty, 1, __ATOMIC_RELAXED);
        return;
    }
    if (!error && info && sim != 0 && sim != 2 && bm_radio_on_locked() &&
        info->cell_type == DR_TYPE_LTE && (info->reg_state == 1 || info->reg_state == 5) &&
        (info->rat == 14 || info->rat == 19)) {
        bm_lte_confirmed = true;
        bm_maybe_arm_locked();
    } else {
        bm_clear_lte_locked();
    }
}

static void bm_on_ims_reg_info(const void *data, size_t size)
{
    if (!data || size < 2 * sizeof(int) || size % sizeof(int) != 0) {
        event("ERROR malformed IMS registration indication");
        return;
    }
    int reg_info = -1, ext_info = 0, msg_slot = 0;
    memcpy(&reg_info, data, sizeof reg_info);
    memcpy(&ext_info, (const char *)data + sizeof(int), sizeof ext_info);
    if (size >= 3 * sizeof(int)) memcpy(&msg_slot, (const char *)data + 2 * sizeof(int), sizeof msg_slot);
    if (msg_slot != 0 || (reg_info != 0 && reg_info != 1) || ext_info < 0) {
        event("ERROR malformed IMS registration indication");
        return;
    }
    pthread_mutex_lock(&mutex);
    if (reg_info == 1) {
        if (sim != 0 && sim != 2 && !__atomic_load_n(&shutting_down, __ATOMIC_RELAXED) &&
            (!bm_radio_sampled || bm_radio_on_locked())) {
            bm_ims_confirmed = true;
            bm_maybe_arm_locked();
        }
    } else {
        bm_clear_ims_locked();
    }
    pthread_mutex_unlock(&mutex);
}

#ifdef FLIP_RILD_HOST_TEST
static void bm_test_format_state(char *buf, size_t cap, unsigned reentrant_calls)
{
    pthread_mutex_lock(&mutex);
    snprintf(buf, cap,
        "{\"lte_confirmed\":%s,\"ims_confirmed\":%s,\"sim\":%d,\"radio_on\":%s,"
        "\"reg_generation\":%llu,\"recorded\":%s,\"recorded_ms\":%lld,"
        "\"reentrant_state_calls\":%u}",
        bm_lte_confirmed ? "true" : "false", bm_ims_confirmed ? "true" : "false",
        sim, bm_radio_on_locked() ? "true" : "false", bm_reg_generation,
        bm_recorded ? "true" : "false", bm_recorded_ms, reentrant_calls);
    pthread_mutex_unlock(&mutex);
}
#endif

#endif /* BM_RECEIPT_IO_ONLY */
