/* Starts the stock VoLTE daemons in a chroot, as init.volte_*.rc does on stock:  ims-run ROOT DAEMON...
   A DAEMON is a program in /vendor/bin (or an absolute path) with its arguments, as one word separated by spaces,
   optionally led by KEY=VALUE words for its environment (LD_PRELOAD=... is added after the shim). It gets the sockets
   its service lines name (ANDROID_SOCKET_*), stdin from /dev/null and its output, with what it sends to logd, in
   ROOT/bench/log.
   Environment: IMS_SHIM, the shim preloaded into each (default /system/lib/libbench.so, the bench's); IMS_LOG_MAX,
   bytes after which the log moves to log.1 and starts again (default 0: never). The daemons log subscriber identities:
   the log stays in RAM, readable by root only.
   When one daemon ends, the others are ended and this program exits 1: the service manager starts them all again
   (they hold state about each other). A DAEMON led by "-" is optional: its end is logged and the others keep running.
   Name lookups: bionic's getaddrinfo asks netd through ROOT/dev/socket/dnsproxyd (DnsProxyListener) and fails with
   EAI_NODATA when nothing answers there; epdg_wod finds the carrier's Wi-Fi calling gateway that way. A child of this
   program, outside the chroot, answers it with Debian's resolver (dns_proxy below).
   IMS_IPSEC_JOIN set and not 0 (Wi-Fi calling): another child puts SIP's IPsec policies inside the tunnel (ipsec-join.c).
   vortex-ims and scripts/volte-bench/phone/ims-mainline.sh run it. */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <fcntl.h>
#include <netdb.h>
#include <stdbool.h>
#include <poll.h>
#include <signal.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <sys/time.h>
#include <sys/wait.h>
#include <unistd.h>
#include "ipsec-join.h"

#define MAX_DAEMONS 16

/* netd's answer to bionic's android_getaddrinfo_proxy (bionic getaddrinfo.cpp, netd DnsProxyListener.cpp): the code as
   three digits and a NUL; for 222 then each address as big-endian words 1, flags, family, socktype, protocol, the
   address's length and bytes, the canonical name's length (with its NUL) and bytes; a word 0 ends the list. Any other
   code is followed by bionic's EAI_ value, in the reader's byte order: bionic reads the four bytes after the code as
   the error (netd's sendBinaryMsg puts a length there first, which bionic would take for the error). bionic's AI_ and
   EAI_ values are not glibc's. */
static bool put_all(int c, const void *b, size_t n) {
    for (const char *p = b; n;) { ssize_t w = write(c, p, n); if (w <= 0) return false; p += w; n -= (size_t)w; }
    return true;
}
static bool put_be32(int c, uint32_t v) { v = htonl(v); return put_all(c, &v, 4); }
static int bionic_eai(int e) {
    static const int map[][2] = { {EAI_ADDRFAMILY, 1}, {EAI_AGAIN, 2}, {EAI_BADFLAGS, 3}, {EAI_FAIL, 4},
        {EAI_FAMILY, 5}, {EAI_MEMORY, 6}, {EAI_NODATA, 7}, {EAI_NONAME, 8}, {EAI_SERVICE, 9}, {EAI_SOCKTYPE, 10},
        {EAI_SYSTEM, 11} };
    for (unsigned k = 0; k < sizeof map / sizeof *map; k++) if (map[k][0] == e) return map[k][1];
    return 4;
}
static int glibc_ai_flags(int b) {  /* bionic: PASSIVE 1, CANONNAME 2, NUMERICHOST 4, NUMERICSERV 8, ALL 0x100,
                                       V4MAPPED 0x800, ADDRCONFIG 0x400 */
    return (b & 7) | (b & 8 ? AI_NUMERICSERV : 0) | (b & 0x100 ? AI_ALL : 0) | (b & 0x800 ? AI_V4MAPPED : 0) |
           (b & 0x400 ? AI_ADDRCONFIG : 0);
}
static void dns_answer(int c) {
    char req[512], host[256], serv[64];
    int flags, family, socktype, protocol, n = 0;
    unsigned netid;
    struct addrinfo hints = { 0 }, *res = NULL;
    while (n < (int)sizeof req - 1) {  /* one request, NUL-terminated (FrameworkListener) */
        ssize_t r = read(c, req + n, 1);
        if (r <= 0) return;
        if (!req[n]) break;
        n++;
    }
    req[n] = 0;
    if (sscanf(req, "getaddrinfo %255s %63s %d %d %d %d %u", host, serv, &flags, &family, &socktype, &protocol,
               &netid) != 7) {
        int e = 4;
        put_all(c, "500", 4); put_all(c, &e, sizeof e);
        return;
    }
    hints.ai_flags = flags < 0 ? 0 : glibc_ai_flags(flags);
    hints.ai_family = family < 0 ? AF_UNSPEC : family;
    hints.ai_socktype = socktype < 0 ? 0 : socktype;
    hints.ai_protocol = protocol < 0 ? 0 : protocol;
    int e = getaddrinfo(strcmp(host, "^") ? host : NULL, strcmp(serv, "^") ? serv : NULL, &hints, &res);
    if (e) {  /* logged without the name asked */
        fprintf(stderr, "name lookups: failed, family %d: %s%s%s\n", family, gai_strerror(e),
                e == EAI_SYSTEM ? ": " : "", e == EAI_SYSTEM ? strerror(errno) : "");
        e = bionic_eai(e);
        put_all(c, "401", 4); put_all(c, &e, sizeof e);
        return;
    }
    bool ok = put_all(c, "222", 4);
    for (struct addrinfo *a = res; ok && a; a = a->ai_next) {
        uint32_t canon = a->ai_canonname ? (uint32_t)strlen(a->ai_canonname) + 1 : 0;
        ok = put_be32(c, 1) && put_be32(c, flags < 0 ? 0 : (uint32_t)flags) && put_be32(c, (uint32_t)a->ai_family) &&
             put_be32(c, (uint32_t)a->ai_socktype) && put_be32(c, (uint32_t)a->ai_protocol) &&
             put_be32(c, a->ai_addrlen) && put_all(c, a->ai_addr, a->ai_addrlen) && put_be32(c, canon) &&
             (!canon || put_all(c, a->ai_canonname, canon));
    }
    if (ok) put_be32(c, 0);
    freeaddrinfo(res);
}
/* Before the chroot: Debian's resolver and its configuration stay reachable. One request at a time; a client that
   stops sending is dropped after 5 s. Ends with this program. Its pid, 0 if it could not start. */
static pid_t dns_proxy(const char *root) {
    struct sockaddr_un a = { .sun_family = AF_UNIX };
    if (snprintf(a.sun_path, sizeof a.sun_path, "%s/dev/socket/dnsproxyd", root) >= (int)sizeof a.sun_path) return 0;
    unlink(a.sun_path);
    int s = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (s < 0 || bind(s, (struct sockaddr *)&a, sizeof a) || chmod(a.sun_path, 0666) || listen(s, 8)) {
        perror(a.sun_path);  /* name lookups fail as before; the daemons still run */
        if (s >= 0) close(s);
        return 0;
    }
    pid_t p = fork();
    if (p) { if (p < 0) perror("fork"); close(s); return p < 0 ? 0 : p; }
    prctl(PR_SET_PDEATHSIG, SIGKILL);
    signal(SIGPIPE, SIG_IGN);
    struct timeval t = { 5, 0 };
    for (;;) {
        int c = accept4(s, NULL, NULL, SOCK_CLOEXEC);
        if (c < 0) continue;
        setsockopt(c, SOL_SOCKET, SO_RCVTIMEO, &t, sizeof t);
        setsockopt(c, SOL_SOCKET, SO_SNDTIMEO, &t, sizeof t);
        dns_answer(c);
        close(c);
    }
}

static int log_fd = -1;
static long long log_max, log_size;
static char shim[128] = "/system/lib/libbench.so";  /* read before the first daemon's environment replaces ours */

static void check(int bad, const char *what) { if (bad) { perror(what); exit(1); } }

static void log_open(void) {
    struct stat st;
    log_fd = open("/bench/log", O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0600);
    check(log_fd < 0, "/bench/log");
    log_size = fstat(log_fd, &st) ? 0 : st.st_size;
}

static void log_write(const char *b, size_t n) {
    if (log_max && log_size + (long long)n > log_max) {
        close(log_fd);
        rename("/bench/log", "/bench/log.1");
        log_open();
    }
    if (write(log_fd, b, n) == (ssize_t)n) log_size += n;
}

static int listener(const char *name, int type) {
    struct sockaddr_un a = { .sun_family = AF_UNIX };
    snprintf(a.sun_path, sizeof a.sun_path, "/dev/socket/%s", name);
    unlink(a.sun_path);
    int s = socket(AF_UNIX, type | SOCK_CLOEXEC, 0);
    check(s < 0 || bind(s, (struct sockaddr *)&a, sizeof a) || chmod(a.sun_path, 0666), a.sun_path);
    return s;
}

static pid_t start(char *spec, int out) {
    static const char *const sockets[][2] = { {"volte_stack", "volte_stack"}, {"volte_ua", "volte_ua"},
        {"volte_imcb", "volte_imsa1"}, {"volte_imcb", "volte_imsa2"}, {"volte_imcb", "volte_ut"},
        {"mtkfusionrild", "rild-oem"}, {"mtkfusionrild", "volte_imsvt1"}, {"mtkfusionrild", "rild-atci"},
        {"mtkfusionrild", "sap_uim_socket1"}, {"epdg_wod", "wod_action"}, {"epdg_wod", "wod_sim"},
        {"wfca", "wfca"}, {"wfca", "wfca_rds"} };  /* the services' socket lines (Wi-Fi calling: init.wod.rc, init.wfca.rc) */
    int held[8], n = 0, count = 0, first = 0;
    char path[96], key[64], value[16], preload[256], *words[16];

    snprintf(preload, sizeof preload, "%s", shim);
    for (char *w = strtok(spec, " "); w && count < 15; w = strtok(NULL, " ")) words[count++] = w;
    words[count] = NULL;
    clearenv(); setenv("PATH", "/vendor/bin:/system/bin", 1); setenv("ANDROID_ROOT", "/system", 1);
    setenv("LD_LIBRARY_PATH", "/vendor/lib:/system/lib", 1);
    for (char *eq; first < count && (eq = strchr(words[first], '=')); first++) {
        *eq = 0;
        if (!strcmp(words[first], "LD_PRELOAD")) { strncat(preload, ":", sizeof preload - strlen(preload) - 1);
            strncat(preload, eq + 1, sizeof preload - strlen(preload) - 1); }
        else setenv(words[first], eq + 1, 1);
    }
    check(first == count, "no program");
    setenv("LD_PRELOAD", preload, 1);
    const char *name = strrchr(words[first], '/') ? strrchr(words[first], '/') + 1 : words[first];
    for (unsigned k = 0; k < sizeof sockets / sizeof *sockets; k++) if (!strcmp(sockets[k][0], name)) {
        held[n] = listener(sockets[k][1], SOCK_STREAM);
        snprintf(key, sizeof key, "ANDROID_SOCKET_%s", sockets[k][1]); snprintf(value, sizeof value, "%d", held[n++]);
        setenv(key, value, 1);
    }
    pid_t p = fork(); check(p < 0, "fork");
    if (!p) {
        int null = open("/dev/null", O_RDONLY);
        prctl(PR_SET_PDEATHSIG, SIGKILL);
        for (int k = 0; k < n; k++) fcntl(held[k], F_SETFD, 0);
        dup2(null, 0); dup2(out, 1); dup2(out, 2);
        snprintf(path, sizeof path, "%s%s", words[first][0] == '/' ? "" : "/vendor/bin/", words[first]);
        words[first] = path;
        execv(path, words + first); perror(path); _exit(127);
    }
    while (n) close(held[--n]);
    printf("%s pid %d\n", name, p); fflush(stdout);
    return p;
}

int main(int argc, char **argv) {
    pid_t pids[MAX_DAEMONS];
    int pipefd[2], daemons = argc - 2;

    if (argc < 3 || daemons > MAX_DAEMONS) { fputs("ims-run ROOT DAEMON...\n", stderr); return 2; }
    log_max = getenv("IMS_LOG_MAX") ? atoll(getenv("IMS_LOG_MAX")) : 0;
    if (getenv("IMS_SHIM") && *getenv("IMS_SHIM")) snprintf(shim, sizeof shim, "%s", getenv("IMS_SHIM"));
    pid_t dns = dns_proxy(argv[1]), join = 0;
    const char *want_join = getenv("IMS_IPSEC_JOIN");
    if (want_join && *want_join && strcmp(want_join, "0") && (join = fork()) == 0) {
        prctl(PR_SET_PDEATHSIG, SIGKILL);
        ipsec_join();
        _exit(1);
    }
    if (join < 0) { perror("fork"); join = 0; }
    check(chroot(argv[1]) || chdir("/"), argv[1]);
    log_open();
    check(pipe2(pipefd, O_CLOEXEC), "pipe");
    int logd = listener("logdw", SOCK_DGRAM);
    /* "-NAME": optional, its end leaves the others running (Wi-Fi calling's, which the modem lets start once per run) */
    bool optional[MAX_DAEMONS];
    for (int i = 0; i < daemons; i++) {
        optional[i] = argv[i + 2][0] == '-';
        pids[i] = start(argv[i + 2] + optional[i], pipefd[1]);
    }
    close(pipefd[1]);

    for (;;) {
        struct pollfd fds[2] = { { logd, POLLIN, 0 }, { pipefd[0], POLLIN, 0 } };
        char b[8192], line[8300];
        int st;
        pid_t p;

        if (poll(fds, 2, 1000) > 0) {
            if (fds[0].revents & POLLIN) {  /* logd messages: 11 bytes, priority, tag, text */
                ssize_t r = recv(logd, b, sizeof b - 1, MSG_DONTWAIT);
                if (r > 12) { b[r] = 0; size_t tag = strlen(b + 12);
                    int n = snprintf(line, sizeof line, "%s: %s\n", b + 12, 13 + tag < (size_t)r ? b + 13 + tag : "");
                    log_write(line, n > (int)sizeof line - 1 ? sizeof line - 1 : (size_t)n); }
            }
            if (fds[1].revents & POLLIN) {
                ssize_t r = read(pipefd[0], b, sizeof b);
                if (r > 0) log_write(b, r);
            }
        }
        while ((p = waitpid(-1, &st, WNOHANG)) > 0) {
            if (p == dns) { printf("name lookups (pid %d) ended, status 0x%x\n", p, st); fflush(stdout); dns = 0; }
            if (p == join) { printf("SIP's IPsec joins (pid %d) ended, status 0x%x\n", p, st); fflush(stdout); join = 0; }
            for (int i = 0; i < daemons; i++) if (pids[i] == p) {
                if (optional[i]) {
                    printf("pid %d ended, status 0x%x: optional, the others kept\n", p, st); fflush(stdout);
                    pids[i] = 0; break;
                }
                printf("pid %d ended, status 0x%x: ending the others\n", p, st); fflush(stdout);
                for (int k = 0; k < daemons; k++) if (k != i) kill(pids[k], SIGTERM);
                sleep(2);
                for (int k = 0; k < daemons; k++) if (k != i) kill(pids[k], SIGKILL);
                return 1;
            }
        }
    }
}
