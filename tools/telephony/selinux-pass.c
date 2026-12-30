/* Preloaded into the stock Android service managers (hwservicemanager, servicemanager, vndservicemanager) when they
 * run under Debian for the Vortex V3's IMS study (scripts/volte-bench/phone/ims-mainline.sh ril). Debian has no SELinux
 * policy for them: they stop at once when getcon() fails. This answers the few SELinux calls they make as a permissive
 * system would: every context is the caller's own and every access is allowed.
 * Build with the stock bionic libc, as tools/telephony/ril-stock-probe.c. Diagnostic only; nothing ships with it. */
typedef unsigned int size_t;
typedef int pid_t;
extern char *strdup(const char *);
extern void free(void *);

static const char ctx[] = "u:r:hal_bench:s0";

int getcon(char **c) { *c = strdup(ctx); return *c ? 0 : -1; }
int getpidcon(pid_t pid, char **c) { (void)pid; return getcon(c); }
int getpeercon(int fd, char **c) { (void)fd; return getcon(c); }
void freecon(char *c) { free(c); }
int selinux_check_access(const char *s, const char *t, const char *cls, const char *perm, void *data)
{ (void)s; (void)t; (void)cls; (void)perm; (void)data; return 0; }
int selabel_lookup(void *h, char **c, const char *key, int type) { (void)h; (void)key; (void)type; return getcon(c); }
static int handle;
void *selinux_android_hw_service_context_handle(void) { return &handle; }
void *selinux_android_service_context_handle(void) { return &handle; }
void *selinux_android_vendor_service_context_handle(void) { return &handle; }
int selinux_status_open(int fallback) { (void)fallback; return 0; }
int selinux_status_updated(void) { return 0; }
int is_selinux_enabled(void) { return 1; }
