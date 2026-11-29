/* Host test double for gps.default.so (ARM, loaded by gnss-assisted under qemu): records every call it gets. */
#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stddef.h>
static void logf_(const char *fmt, ...) __attribute__((format(printf,1,2)));
#include <stdarg.h>
static void logf_(const char *fmt, ...) { FILE *f=fopen(getenv("FAKE_GPS_LOG"),"a"); if(!f)return; va_list a; va_start(a,fmt); vfprintf(f,fmt,a); va_end(a); fputc('\n',f); fclose(f); }
struct hw_module; struct hw_device {uint32_t tag,version;struct hw_module *module;uint32_t reserved[12];int (*close)(struct hw_device *);};
struct hw_methods {int (*open)(const struct hw_module *,const char *,struct hw_device **);};
struct hw_module {uint32_t tag;uint16_t api,hal;const char *id,*name,*author;struct hw_methods *methods;void *dso;uint32_t reserved[25];};
struct gps_device {struct hw_device common;const void *(*interface)(struct gps_device *);};
struct cbs { size_t size; void (*location)(const void *); };
struct ril_cbs { void (*setid)(uint32_t); void (*refloc)(uint32_t); void *thread; };
_Static_assert(sizeof(struct ril_cbs) == 12, "stock sAGnssRilCb size");
static const struct cbs *gps_callbacks;
static const struct ril_cbs *ril_callbacks;
static int init(const void *c)
{
    gps_callbacks = c;
    logf_("gps_init cb_size=%u", (unsigned)gps_callbacks->size);
    return 0;
}
static int start(void)
{
    logf_("start");
    if (ril_callbacks) {
        ril_callbacks->setid(1);
        ril_callbacks->refloc(1);
    }
    if (getenv("FAKE_GPS_FIX")) {
        const struct { uint32_t size; uint16_t flags; } location = {8, 1};
        gps_callbacks->location(&location);
    }
    return 0;
}
static int stop(void) { logf_("stop"); return 0; }
static void cleanup(void) { logf_("cleanup"); }
static int inject_time(int64_t t, int64_t ref, int unc) { logf_("inject_time sane=%d unc=%d", t > 1600000000000LL && ref >= 0, unc); return 0; }
static int inject_location(double a, double b, float c) { (void)a; (void)b; (void)c; logf_("inject_location"); return 0; }
static void delete_aiding(uint16_t f) { (void)f; }
static int mode(int m, int r, uint32_t i, uint32_t a, uint32_t t, int x) { (void)r;(void)i;(void)a;(void)t;(void)x; logf_("mode %d", m); return 0; }
static void ril_init(const struct ril_cbs *c)
{
    ril_callbacks = c;
    logf_("ril_init fns=%d", c->setid && c->refloc && c->thread);
}
static void ref_location(void) { logf_("WRONG set_ref_location"); }
static void set_id(void) { logf_("WRONG set_set_id"); }
static void ni_message(void) { logf_("WRONG ni_message"); }
static void network_state(uint64_t handle, bool connected, uint16_t caps, const char *apn) { logf_("network_state handle=%llu connected=%d caps=%u apn=%s", (unsigned long long)handle, connected, caps, apn ? apn : "(null)"); }
static void network_availability(int available, const char *apn) { logf_("network_availability available=%d apn=%s", available, apn ? apn : "(null)"); }
static struct { size_t size; void *f[6]; } ril = { 28, { (void *)ril_init, (void *)ref_location, (void *)set_id, (void *)ni_message, (void *)network_state, (void *)network_availability } };
static const void *extension(const char *name) {
    logf_("extension %s", name);
    const char *mode_ = getenv("FAKE_GPS_RIL");
    if (mode_ && !strcmp(mode_, "missing")) return NULL;
    if (mode_ && !strcmp(mode_, "badsize")) { static struct { size_t size; void *f[6]; } bad = { 24, {0} }; return &bad; }
    if (mode_ && !strcmp(mode_, "missing-state")) ril.f[4] = NULL;
    return !strcmp(name, "agps_ril") ? &ril : NULL;
}
static struct { size_t size; void *f[10]; } iface = { 44, { (void *)init, (void *)start, (void *)stop, (void *)cleanup, (void *)inject_time, (void *)inject_location, (void *)delete_aiding, (void *)mode, (void *)extension, NULL } };
static const void *get_interface(struct gps_device *d) { (void)d; return &iface; }
static int dev_close(struct hw_device *d) { free(d); return 0; }
static int open_(const struct hw_module *m, const char *id, struct hw_device **out) {
    (void)id; struct gps_device *d = calloc(1, sizeof *d); d->common.module = (struct hw_module *)m; d->common.close = dev_close; d->interface = get_interface;
    *out = &d->common; return 0;
}
static struct hw_methods methods = { open_ };
struct hw_module HMI = { 0x48574d54, 1, 0, "gps", "fake", "test", &methods, NULL, {0} };
