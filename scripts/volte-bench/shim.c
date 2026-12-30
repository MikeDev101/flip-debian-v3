// LD_PRELOAD shim for running the stock Vortex V3 VoLTE daemons off the phone.
// It sends Android log output to stderr, serves properties from files in /bench/prop, replaces
// /dev/ccci_* with Unix sockets in /bench/ccci, /sys/kernel/ccci with /bench/sys-ccci, and records socket and port traffic in /bench/trace.
// With -DPHONE it runs on the phone's 4.14 kernel: the ports, /sys, IPsec and SO_MARK are then the real ones.
// With -DPHONE -DMAINLINE on the phone's mainline kernel (vortex_ccci): the same, but that driver has no /sys/kernel/ccci and no
// CCCI ioctls, so those two are answered here as on the computer, and a port read smaller than its message is served here.
// With -DQUIET (vortex-ims, the phone's own IMS service) nothing is recorded: no /bench/trace.
// Built freestanding; every libc symbol comes from the stock bionic at run time.
#include <stdarg.h>
#include <stddef.h>
#include <stdint.h>

int vsnprintf(char *, size_t, const char *, va_list);
int snprintf(char *, size_t, const char *, ...);
long syscall(long, ...);
size_t strlen(const char *);
void *memcpy(void *, const void *, size_t);
int strncmp(const char *, const char *, size_t);
int *__errno(void);
extern char **environ;

enum { SYS_read = 3, SYS_write = 4, SYS_close = 6, SYS_unlink = 10, SYS_execve = 11, SYS_rename = 38, SYS_ioctl = 54, SYS_getpid = 20, SYS_readv = 145, SYS_openat = 322,
       SYS_socket = 281, SYS_bind = 282, SYS_connect = 283, SYS_accept = 285, SYS_getsockname = 286,
       SYS_send = 289, SYS_sendto = 290, SYS_recv = 291, SYS_recvfrom = 292, SYS_setsockopt = 294, SYS_sendmsg = 296 };
#ifdef PHONE
enum { REAL = 1 };
#else
enum { REAL = 0 };
#endif
#ifdef QUIET
enum { TRACE = 0 };
#else
enum { TRACE = 1 };
#endif
#ifdef MAINLINE
enum { VENDOR_CCCI = 0 };
#else
enum { VENDOR_CCCI = REAL };
#endif
enum { AT_FDCWD_ = -100, O_WRONLY_ = 1, O_CREAT_ = 0100, O_TRUNC_ = 01000, O_APPEND_ = 02000, AF_UNIX_ = 1,
       AF_INET_ = 2, AF_INET6_ = 10, SOCK_SEQPACKET_ = 5, AF_NETLINK_ = 16, NETLINK_XFRM_ = 6, PROP_MAX = 92, MAXFD = 256 };

struct sa { unsigned short family; char data[126]; };
static char names[MAXFD][96];

static void emit(const char *path, const char *buf, size_t len) {
    int fd = path ? syscall(SYS_openat, AT_FDCWD_, path, O_WRONLY_ | O_CREAT_ | O_APPEND_, 0600) : 2;
    if (fd < 0) return;
    syscall(SYS_write, fd, buf, len);
    if (path) syscall(SYS_close, fd);
}

static void describe(const struct sa *a, unsigned len, char *out, size_t size) {
    const unsigned char *b = (const unsigned char *)a->data;
    if (a->family == AF_UNIX_) {
        unsigned n = len > 2 ? len - 2 : 0;
        if (n && !b[0]) snprintf(out, size, "@%.*s", (int)(n - 1 < 90 ? n - 1 : 90), a->data + 1);
        else snprintf(out, size, "%.*s", (int)(n < 90 ? n : 90), a->data);
    } else if (a->family == AF_INET_)
        snprintf(out, size, "inet:%u.%u.%u.%u:%u", b[2], b[3], b[4], b[5], b[0] << 8 | b[1]);
    else if (a->family == AF_INET6_) snprintf(out, size, "inet6:port %u", b[0] << 8 | b[1]);
    else snprintf(out, size, "family %u", a->family);
}

static const char *name_of(int fd) {
    if (fd < 0 || fd >= MAXFD) return 0;
    if (!names[fd][0]) {
        struct sa a; unsigned len = sizeof a; int saved = *__errno();
        if (syscall(SYS_getsockname, fd, &a, &len) == 0 && len > 2) describe(&a, len, names[fd], sizeof names[fd]);
        *__errno() = saved;
    }
    return names[fd][0] ? names[fd] : 0;
}

static void trace(const char *op, const char *name, int fd, const void *data, long len) {
    if (!TRACE) return;
    char line[8448]; int saved = *__errno();
    const unsigned char *p = data;
    long shown = len > 4000 ? 4000 : len;
    int n = snprintf(line, 320, "%ld %s fd=%d %s len=%ld ", syscall(SYS_getpid), op, fd, name ? name : "?", len);
    for (long i = 0; p && i < shown; i++) {
        line[n++] = "0123456789abcdef"[p[i] >> 4]; line[n++] = "0123456789abcdef"[p[i] & 15];
    }
    line[n++] = '\n';
    emit("/bench/trace", line, n);
    *__errno() = saved;
}

static long traced(const char *op, int fd, const void *buf, long r) {
    const char *name = r >= 0 ? name_of(fd) : 0;
    if (name) trace(op, name, fd, buf, r);
    return r;
}

static int vlog(const char *tag, const char *fmt, va_list ap) {
    char b[2048]; int saved = *__errno();
    int n = snprintf(b, 128, "[%ld %s] ", syscall(SYS_getpid), tag ? tag : "");
    int m = vsnprintf(b + n, sizeof b - n - 1, fmt, ap);
    if (m > (int)sizeof b - n - 2) m = sizeof b - n - 2;
    if (m > 0) n += m;
    if (b[n - 1] != '\n') b[n++] = '\n';
    emit(0, b, n);
    *__errno() = saved;
    return n;
}
int __android_log_print(int prio, const char *tag, const char *fmt, ...) {
    va_list ap; va_start(ap, fmt); int r = vlog(tag, fmt, ap); va_end(ap); return r;
}

static int prop_read(const char *key, char *value) {
    char path[160]; long n = -1; int saved = *__errno();
    snprintf(path, sizeof path, "/bench/prop/%s", key);
    int fd = syscall(SYS_openat, AT_FDCWD_, path, 0, 0);
    if (fd >= 0) { n = syscall(SYS_read, fd, value, PROP_MAX - 1); syscall(SYS_close, fd); }
    value[n > 0 ? n : 0] = 0;
    if (n < 0) trace("prop-missing", key, -1, 0, 0);
    *__errno() = saved;
    return n;
}
int __system_property_get(const char *key, char *value) { int n = prop_read(key, value); return n < 0 ? 0 : n; }
int property_get(const char *key, char *value, const char *def) {
    int n = prop_read(key, value);
    return n > 0 ? n : snprintf(value, PROP_MAX, "%s", def ? def : "");
}
int __system_property_set(const char *key, const char *value) {
    char path[160], tmp[176];
    snprintf(path, sizeof path, "/bench/prop/%s", key);
    snprintf(tmp, sizeof tmp, "/bench/prop/.%ld.%s", syscall(SYS_getpid), key);
    int fd = syscall(SYS_openat, AT_FDCWD_, tmp, O_WRONLY_ | O_CREAT_ | O_TRUNC_, 0600);
    if (fd < 0) return -1;
    size_t len = strlen(value);
    long w = syscall(SYS_write, fd, value, len);
    syscall(SYS_close, fd);
    trace("prop-set", key, -1, value, len);
    return w == (long)len && syscall(SYS_rename, tmp, path) == 0 ? 0 : -1;
}
int property_set(const char *key, const char *value) { return __system_property_set(key, value); }

int open(const char *path, int flags, ...) {
    va_list ap; va_start(ap, flags); int mode = va_arg(ap, int); va_end(ap);
    long fd;
    char alt[160];
    if (!VENDOR_CCCI && path && !strncmp(path, "/sys/kernel/ccci/", 17)) {
        snprintf(alt, sizeof alt, "/bench/sys-ccci/%s", path + 17);
        fd = syscall(SYS_openat, AT_FDCWD_, alt, flags, mode);
    } else if (REAL || !path || strncmp(path, "/dev/ccci", 9)) fd = syscall(SYS_openat, AT_FDCWD_, path, flags, mode);
    else {
        struct sa a = { AF_UNIX_, "" };
        int n = snprintf(a.data, 108, "/bench/ccci/%s", path + 5);
        fd = syscall(SYS_socket, AF_UNIX_, SOCK_SEQPACKET_, 0);
        if (fd >= 0 && syscall(SYS_connect, fd, &a, n + 3) < 0) {
            int e = *__errno(); syscall(SYS_close, fd); *__errno() = e; fd = -1;
        }
    }
    trace(fd < 0 ? "open-failed" : "open", path, fd, 0, 0);
    if (fd >= 0 && fd < MAXFD && path && !strncmp(path, "/dev/", 5)) snprintf(names[fd], sizeof names[fd], "%s", path);
    return fd;
}
int execv(const char *path, char *const argv[]) {
    char line[2048]; int n = 0;
    for (int i = 0; argv[i] && n < (int)sizeof line - 1; i++) n += snprintf(line + n, sizeof line - n, "%s%s", i ? " " : "", argv[i]);
    if (n > (int)sizeof line - 1) n = sizeof line - 1;
    trace("exec", path, -1, line, n);
    int r = syscall(SYS_execve, path, argv, environ);  // returns only on failure
    trace("exec-failed", path, -1, line, n);
    return r;
}
// The modem state is all the ports need to answer: epdg_wod and wfca wait for it before they use theirs.
int ioctl(int fd, int req, ...) {
    va_list ap; va_start(ap, req); void *arg = va_arg(ap, void *); va_end(ap);
    if (!VENDOR_CCCI && req == (int)0x80044301 && fd >= 0 && fd < MAXFD && !strncmp(names[fd], "/dev/ccci", 9)) {  // CCCI_IOC_GET_MD_STATE
        *(unsigned *)arg = 2;  // MD_STATE_READY
        return 0;
    }
    return syscall(SYS_ioctl, fd, req, arg);
}
int unlink(const char *path) {  // epdg_wod deletes its tunnel configuration as soon as an attempt ends
    static char text[4000]; long n = 0;
    int fd = syscall(SYS_openat, AT_FDCWD_, path, 0, 0);
    if (fd >= 0) { n = syscall(SYS_read, fd, text, sizeof text); syscall(SYS_close, fd); }
    int r = syscall(SYS_unlink, path);
    trace(r ? "unlink-failed" : "unlink", path, -1, text, n > 0 ? n : 0);
    return r;
}
// qemu-arm has no XFRM netlink family, which IPsec needs. volte-bench.py relays these messages to the kernel of the sandbox;
// ARM and x86 lay them out the same way. Event groups are not relayed.
static int is_xfrm(int fd) { return fd >= 0 && fd < MAXFD && !strncmp(names[fd], "xfrm", 5); }
int socket(int domain, int type, int protocol) {
    int fd;
    if (REAL || domain != AF_NETLINK_ || protocol != NETLINK_XFRM_) {
        fd = syscall(SYS_socket, domain, type, protocol);
        if (fd >= 0 && fd < MAXFD) names[fd][0] = 0;  // bionic closes some sockets without the close() below
        return fd;
    }
    struct sa a = { AF_UNIX_, "/bench/ccci/xfrm" };
    fd = syscall(SYS_socket, AF_UNIX_, SOCK_SEQPACKET_ | (type & ~15), 0);
    if (fd >= 0 && syscall(SYS_connect, fd, &a, 19) < 0) { syscall(SYS_close, fd); fd = -1; }
    if (fd >= 0 && fd < MAXFD) snprintf(names[fd], sizeof names[fd], "xfrm");
    trace(fd < 0 ? "open-failed" : "open", "xfrm", fd, 0, 0);
    return fd;
}
// qemu-arm has no SO_MARK, which steers the SIP and IPsec sockets to the routing table of their interface. volte-bench.py
// gets the socket itself and sets the mark on it.
static int set_mark(int fd, const void *mark) {
    struct sa a = { AF_UNIX_, "/bench/ccci/mark" };
    struct { size_t len; int level, type, fd; } rights = { 16, 1, 1, fd };  // SOL_SOCKET, SCM_RIGHTS
    struct { const void *p; size_t n; } v = { mark, 4 };
    struct { void *name; unsigned name_len; void *iov; size_t iov_len; void *control; size_t control_len; int flags; }
        m = { 0, 0, &v, 1, &rights, sizeof rights, 0 };
    char done = 0;
    int s = syscall(SYS_socket, AF_UNIX_, SOCK_SEQPACKET_, 0);
    if (s < 0) return -1;
    if (syscall(SYS_connect, s, &a, 19) < 0 || syscall(SYS_sendmsg, s, &m, 0) != 4 || syscall(SYS_recv, s, &done, 1, 0) != 1) done = 0;
    syscall(SYS_close, s);
    trace(done ? "mark" : "mark-failed", name_of(fd), fd, mark, 4);
    if (!done) *__errno() = 1;  // EPERM
    return done ? 0 : -1;
}
int setsockopt(int fd, int level, int option, const void *value, unsigned len) {
    if (!REAL && level == 1 && option == 36 && len == 4) return set_mark(fd, value);
    return syscall(SYS_setsockopt, fd, level, option, value, len);
}
int close(int fd) { if (fd >= 0 && fd < MAXFD) names[fd][0] = 0; return syscall(SYS_close, fd); }
int bind(int fd, const struct sa *a, unsigned len) {
    if (is_xfrm(fd)) return 0;
    char n[96]; describe(a, len, n, sizeof n);
    int r = syscall(SYS_bind, fd, a, len);
    trace(r ? "bind-failed" : "bind", n, fd, 0, 0);
    return r;
}
int connect(int fd, const struct sa *a, unsigned len) {
    char n[96]; describe(a, len, n, sizeof n);
    int r = syscall(SYS_connect, fd, a, len);
    trace(r ? "connect-failed" : "connect", n, fd, 0, 0);
    if (!r && fd >= 0 && fd < MAXFD) snprintf(names[fd], sizeof names[fd], "%s", n);
    return r;
}
int accept(int fd, struct sa *a, unsigned *len) {
    int r = syscall(SYS_accept, fd, a, len);
    const char *n = name_of(fd);
    if (r >= 0 && r < MAXFD) { snprintf(names[r], sizeof names[r], "%s", n ? n : "?"); trace("accept", n, r, 0, 0); }
    return r;
}
// A modem port read returns at most one message, and keeps the rest of a message that did not fit for the next read
// (eccci port_char.c). A SEQPACKET socket drops that rest, and vortex_ccci before #175 refused such a read, so it is kept here. Assumes one reader thread per port and
// no select/poll on ports, which holds for volte_imcb and volte_imsm_93 (neither imports them).
static long port_read(int fd, void *out, size_t n) {
    static struct { int fd; size_t pos, len; char buf[8192]; } ports[8];
    int i = 0;
    while (i < 8 && ports[i].fd != fd && ports[i].fd) i++;
    if (i == 8) { *__errno() = 24; return -1; }  // EMFILE
    ports[i].fd = fd;
    if (ports[i].pos == ports[i].len) {
        long r = REAL ? syscall(SYS_read, fd, ports[i].buf, sizeof ports[i].buf) : syscall(SYS_recv, fd, ports[i].buf, sizeof ports[i].buf, 0);
        ports[i].pos = 0; ports[i].len = r > 0 ? r : 0;
        if (r <= 0) return r;
    }
    size_t left = ports[i].len - ports[i].pos;
    if (n > left) n = left;
    memcpy(out, ports[i].buf + ports[i].pos, n);
    ports[i].pos += n;
    return n;
}
long read(int fd, void *b, size_t n) {
    int port = !VENDOR_CCCI && fd >= 0 && fd < MAXFD && !strncmp(names[fd], "/dev/ccci", 9);
    return traced("read", fd, b, port ? port_read(fd, b, n) : syscall(SYS_read, fd, b, n));
}
long write(int fd, const void *b, size_t n) { return traced("write", fd, b, syscall(SYS_write, fd, b, n)); }
long send(int fd, const void *b, size_t n, int f) { return traced("send", fd, b, syscall(SYS_send, fd, b, n, f)); }
// qemu-arm rejects netlink replies it has no translation for (routing rules: EINVAL). ARM and x86 lay these messages out
// the same way, and qemu passes readv through untranslated, so netlink sockets are read with it.
long recv(int fd, void *b, size_t n, int f) {
    const char *name = name_of(fd);
    struct { void *p; size_t n; } v = { b, n };
    int netlink = !f && name && !strncmp(name, "family 16", 9);
    return traced("recv", fd, b, netlink ? syscall(SYS_readv, fd, &v, 1) : syscall(SYS_recv, fd, b, n, f));
}
long sendto(int fd, const void *b, size_t n, int f, const void *a, unsigned l) {
    if (is_xfrm(fd)) a = 0, l = 0;
    return traced("sendto", fd, b, syscall(SYS_sendto, fd, b, n, f, a, l));
}
long recvfrom(int fd, void *b, size_t n, int f, void *a, unsigned *l) {
    if (is_xfrm(fd)) {  // from the kernel: address family 16, port 0
        if (a && l && *l >= 12) { memcpy(a, "\x10\0\0\0\0\0\0\0\0\0\0", 12); *l = 12; }
        a = 0; l = 0;
    }
    return traced("recvfrom", fd, b, syscall(SYS_recvfrom, fd, b, n, f, a, l));
}
