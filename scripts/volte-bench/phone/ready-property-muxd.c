extern int strcmp(const char *, const char *);
extern void *memcpy(void *, const void *, unsigned);
extern int open(const char *, int, ...);
extern int read(int, void *, unsigned);
extern int close(int);
extern void *dlsym(void *, const char *);

int property_get(const char *key, char *value, const char *fallback)
{
    if (strcmp(key, "vendor.service.nvram_init") == 0) {
        char ready[6];
        int fd = open("/ready", 0);
        if (fd >= 0) {
            int length = read(fd, ready, sizeof(ready));
            close(fd);
            if (length == sizeof(ready) && ready[5] == '\n') {
                ready[5] = 0;
                if (strcmp(ready, "Ready") == 0) {
                    memcpy(value, ready, sizeof(ready));
                    return 5;
                }
            }
        }
    }
    static const struct { const char *key; const char *value; } stock[] = {
        {"ro.vendor.mtk_md1_support", "9"},
        {"ro.vendor.mtk_ril_mode", "c6m_1rild"},
        {"persist.vendor.md_c2k_cap_dep_check", "0"},
        {"ro.build.type", "user"},
        {"vendor.ril.mtk", "1"},
        {"ro.vendor.mtk_c2k_lte_mode", "0"},
        {"ro.vendor.mtk_eccci_c2k", "1"},
        {"ro.boot.mode", "normal"},
        {"ro.vendor.md_log_memdump_wait", "15"},
        {"ro.boot.hardware", "mt6739"},
        {"ro.vendor.mtk_md_world_mode_support", "1"},
        {"ro.hardware", "mt6739"},
        {"init.svc.vendor.gsm0710muxd", "running"},
    };
    for (unsigned i = 0; i < sizeof(stock) / sizeof(stock[0]); i++) {
        if (strcmp(key, stock[i].key) == 0) {
            unsigned length = 0;
            while (stock[i].value[length])
                length++;
            memcpy(value, stock[i].value, length + 1);
            return (int)length;
        }
    }
    int (*get)(const char *, char *, const char *) = dlsym((void *)-2, "property_get");
    return get ? get(key, value, fallback) : 0;
}
