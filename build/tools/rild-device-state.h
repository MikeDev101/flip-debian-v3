/* Stock DeviceStateMonitor policy without a framework process or periodic poll.
 * The GUI and existing battery guard publish only actual state transitions. */
#include <sys/inotify.h>
#include "flip-device-state.h"

struct device_policy {int desired,applied,inflight,failures,unsupported;long long due,deadline;};
static struct device_policy device_policies[8];
static int device_watch=-1,device_screen=1,device_charging=1,device_tether,device_saver,device_car,device_always;
static int device_initialized;
static int signal_watch_id=-1;
static int device_watch_id=-1;
static int cb_watch_id=-1;
#include "rild-sms-memory.h"

static int device_property(const char *key,int fallback)
{
#ifdef FLIP_RILD_HOST_TEST
    const char *value=getenv(key);
#else
    extern int __system_property_get(const char *,char *);
    char buffer[92];
    const char *value=__system_property_get(key,buffer)>0 ? buffer:NULL;
#endif
    return value && (!strcmp(value,"0") || !strcmp(value,"1")) ? value[0]-'0':fallback;
}
static int device_sysfs_charging(void)
{
    const char *path=getenv("FLIP_DEVICE_BATTERY");if (!path) path="/sys/class/power_supply/battery/status";
    FILE *f=fopen(path,"re");char status[32]="";
    if (f) {if (!fgets(status,sizeof status,f)) status[0]=0;fclose(f);}
    if (!strcmp(status,"Charging\n") || !strcmp(status,"Full\n")) return 1;
    if (!strcmp(status,"Discharging\n") || !strcmp(status,"Not charging\n")) return 0;
    /* Unknown telemetry keeps reporting enabled and is visible once. */
    static int warned;
    if (!warned) {event("+FLIPDEVICE: battery status unavailable; full reporting retained");warned=1;}
    return 1;
}
static int device_sysfs_screen(void)
{
    const char *path=getenv("FLIP_DEVICE_DISPLAY");if (!path) path="/sys/class/leds/lcd-backlight/brightness";
    FILE *f=fopen(path,"re");int brightness=1;
    if (f) {if (fscanf(f,"%d",&brightness)!=1) brightness=1;fclose(f);}
    return brightness>0;
}
static void device_inputs(void)
{
    /* A malformed/transient input must not fabricate an on/off transition. */
    int real_screen=device_sysfs_screen(),real_charging=device_sysfs_charging();
    int screen=flip_device_read("display",real_screen,device_initialized ? device_screen:real_screen);
    int charging=flip_device_read("charge",real_charging,device_initialized ? device_charging:real_charging);
    int tether=flip_device_read("tether",0,device_tether),saver=flip_device_read("saver",0,device_saver),car=flip_device_read("car",0,device_car);
    int always=flip_device_read("always-signal",0,device_always);
    int high=screen || charging || tether || car;
    /* Stock starts at0x20: registration failures remain visible even asleep.
     * NR tracking overrides do not apply to this LTE-only device. */
    int mask=0x20 | (high ? 0x5e:0) |
        ((screen || charging || always) ? 1:0);
    int fd=device_property("ro.vendor.mtk_fd_support",0) && device_property("vendor.ril.fd.mode",0);
    int low=fd && (!device_property("persist.vendor.fd.screen.off.only",0) || !screen) &&
        (!charging || device_property("persist.vendor.fd.on.charge",0)) && !tether;
    int desired[]={mask,saver,charging,low};
    int waking=screen && !device_screen;
    pthread_mutex_lock(&mutex);
    device_screen=screen;device_charging=charging;device_tether=tether;device_saver=saver;device_car=car;
    device_always=always;
    for (unsigned i=0;i<4;i++) if (device_policies[i].desired!=desired[i]) {
        device_policies[i].desired=desired[i];device_policies[i].failures=0;device_policies[i].due=0;
    }
    sar_earpiece=flip_device_read("earpiece",sar_offhook,sar_earpiece);
    sar_gnss=flip_device_read("gnss",0,sar_gnss);
    int real_wifi=access("/sys/class/net/wlan0",F_OK)==0;
#ifdef FLIP_RILD_HOST_TEST
    real_wifi=0;
#endif
    sar_wifi=flip_device_read("wifi",real_wifi,sar_wifi);
    int head=sar_offhook && sar_earpiece;
    int sar_desired[]={head | (sar_gnss ? 4:0),wifi_sar_decide(sar_wifi ? 1:4,head,sar_bearer)};
    for (unsigned i=5;i<7;i++) if (device_policies[i].desired!=sar_desired[i-5]) {
        device_policies[i].desired=sar_desired[i-5];device_policies[i].failures=0;device_policies[i].due=0;
    }
    pthread_mutex_unlock(&mutex);
    if (waking && signal_config.boost && signal_config.range_count) request_refresh(512);
}
static void device_response(struct request *r,int error)
{
    /* Caller holds mutex. One in-flight token per policy slot bounds memory. */
    unsigned slot=(unsigned)r->call_approval[0];
    if (slot>=8) return;
    struct device_policy *p=&device_policies[slot];p->inflight=0;
    if (!error) {p->applied=slot==6 && r->call_approval[2]!=sar_wifi_epoch ? -1:r->call_approval[1];p->failures=0;p->due=0;}
    else if (error==6) {p->unsupported=1;p->due=LLONG_MAX;}
    else {p->failures++;p->due=p->failures<4 ? milliseconds()+(250LL<<p->failures):LLONG_MAX;}
    char message[128];snprintf(message,sizeof message,"+FLIPDEVICE: slot=%u value=%d error=%d",slot,r->call_approval[1],error);
    event(message);
    if (slot==7 && !error && r->call_approval[1]==0) {
        memory_full_pending=0;memory_probe_due=memory_probe_inflight ? LLONG_MAX:milliseconds();
    }
    if (slot==7 && !error && r->call_approval[1]==1 && p->desired==1) {
        memory_blocked=memory_full_pending=0;memory_probe_due=milliseconds()+memory_check_ms();
    }
}
static void device_pump(void)
{
    if (__atomic_load_n(&shutting_down,__ATOMIC_RELAXED)) return;
    memory_probe();
    long long now=milliseconds();
    for (unsigned i=0;i<8;i++) {
        pthread_mutex_lock(&mutex);
        struct device_policy *p=&device_policies[i];
        if (p->inflight && now>=p->deadline) {
            pthread_mutex_unlock(&mutex);event("ERROR device-state request timeout; backend restart required");_exit(1);
        }
        if (p->unsupported || p->inflight || p->desired==p->applied || now<p->due || (i==6 && p->desired<0)) {pthread_mutex_unlock(&mutex);continue;}
        struct request *r=calloc(1,sizeof *r);
        if (!r) {p->due=now+1000;pthread_mutex_unlock(&mutex);continue;}
        r->kind=i==4 ? DATA_REGISTRATION:DEVICE_POLICY;r->fd=-1;r->serial=(int)__atomic_fetch_add(&next_serial,1,__ATOMIC_RELAXED);
        r->call_approval[0]=(int)i;r->call_approval[1]=p->desired;
        if (i==4) r->generation=bm_stamp_data_registration_locked();
        if (i==6) r->call_approval[2]=sar_wifi_epoch;
        if (i==7) r->integers[0]=p->desired;
        else if (i) {r->integers[0]=(int)i-1;r->integers[1]=p->desired;}
        else r->integers[0]=p->desired;
        p->inflight=1;p->deadline=now+10000;
        pthread_mutex_unlock(&mutex);
        if (i==6) {
            pthread_t worker;
            if (!pthread_create(&worker,NULL,sar_wifi_work,r)) pthread_detach(worker);
            else response(r,2,NULL,0);
        } else if (i==5) {
            snprintf(r->command,sizeof r->command,"AT+ERFIDX=1,%d",r->call_approval[1]);
            snprintf(r->prefix,sizeof r->prefix,"+ERFIDX:");
            r->arguments[0]=r->command;r->arguments[1]=r->prefix;
            ril->request(60,r->arguments,sizeof r->arguments,r,0);
        } else ril->request(i==7 ? 102:i==4 ? 21:i ? 138:139,i==4 ? NULL:r->integers,i==4 ? 0:(i && i!=7 ? 2:1)*sizeof(int),r,0);
    }
}
static int device_timeout(int other)
{
    if (__atomic_load_n(&shutting_down,__ATOMIC_RELAXED)) return other;
    long long now=milliseconds(),next=LLONG_MAX;
    pthread_mutex_lock(&mutex);
    for (unsigned i=0;i<8;i++) {
        struct device_policy *p=&device_policies[i];
        long long due=p->unsupported || (i==6 && p->desired<0 && !p->inflight) ? LLONG_MAX:p->inflight ? p->deadline:p->desired!=p->applied ? p->due:LLONG_MAX;
        if (due<next) next=due;
    }
    if (memory_probe_due<next) next=memory_probe_due;
    pthread_mutex_unlock(&mutex);
    if (next==LLONG_MAX) return other;
    int delay=next<=now ? 0:next-now>INT_MAX ? INT_MAX:(int)(next-now);
    return other<0 || delay<other ? delay:other;
}
static int device_setup(void)
{
    mkdir(flip_device_directory(),0700);
    device_watch=inotify_init1(IN_NONBLOCK|IN_CLOEXEC);if (device_watch<0) return -1;
    device_watch_id=inotify_add_watch(device_watch,flip_device_directory(),IN_CLOSE_WRITE|IN_MOVED_TO|IN_DELETE|IN_DELETE_SELF|IN_MOVE_SELF);
    if (device_watch_id<0) return -1;
    char directory[512];snprintf(directory,sizeof directory,"%s",signal_config_path());
    char *slash=strrchr(directory,'/');if (slash) {if (slash==directory) slash[1]=0;else *slash=0;}else strcpy(directory,".");
    mkdir(directory,0700);
    signal_watch_id=inotify_add_watch(device_watch,directory,IN_CLOSE_WRITE|IN_MOVED_TO|IN_DELETE|IN_DELETE_SELF|IN_MOVE_SELF);
    if (signal_watch_id<0) return -1;
    snprintf(directory,sizeof directory,"%s",cb_channel_path());
    slash=strrchr(directory,'/');if (slash) {if (slash==directory) slash[1]=0;else *slash=0;}else strcpy(directory,".");
    mkdir(directory,0700);
    cb_watch_id=inotify_add_watch(device_watch,directory,IN_CLOSE_WRITE|IN_MOVED_TO|IN_DELETE|IN_DELETE_SELF|IN_MOVE_SELF);
    if (cb_watch_id<0) return -1;
    for (unsigned i=0;i<8;i++) device_policies[i]=(struct device_policy){.desired=-1,.applied=-1};
    device_policies[4]=(struct device_policy){0};
    memory_initialize();
    device_inputs();device_initialized=1;device_pump();return 0;
}
static void device_events(void)
{
    union {char bytes[4096];struct inotify_event alignment;} events;ssize_t n;int changed=0,signal_changed=0;
    while ((n=read(device_watch,events.bytes,sizeof events.bytes))>0) {
        for (size_t at=0;at<(size_t)n;) {
            struct inotify_event *e=(void *)(events.bytes+at);at+=sizeof *e+e->len;
            if (e->mask&(IN_DELETE_SELF|IN_MOVE_SELF|IN_IGNORED|IN_Q_OVERFLOW)) {
                event("ERROR device-state watch lost; backend restart required");_exit(1);
            }
            if (e->wd==signal_watch_id) {
                const char *name=strrchr(signal_config_path(),'/');name=name ? name+1:signal_config_path();
                if (e->len && !strcmp(e->name,name)) signal_changed=1;
            }
            if (e->wd==cb_watch_id) {
                const char *name=strrchr(cb_channel_path(),'/');name=name?name+1:cb_channel_path();
                if (e->len && !strcmp(e->name,name)) cb_config_changed();
            }
            if (e->wd==device_watch_id && e->len && (!strcmp(e->name,"display") || !strcmp(e->name,"charge") ||
                !strcmp(e->name,"tether") || !strcmp(e->name,"saver") || !strcmp(e->name,"car") ||
                !strcmp(e->name,"always-signal") || !strcmp(e->name,"earpiece") ||
                !strcmp(e->name,"gnss") || !strcmp(e->name,"wifi"))) changed=1;
            if (e->wd==device_watch_id && e->len && !strcmp(e->name,"storage")) {
                pthread_mutex_lock(&mutex);if (!memory_probe_inflight) memory_probe_due=milliseconds();pthread_mutex_unlock(&mutex);
            }
            if (e->wd==device_watch_id && e->len && !strcmp(e->name,"wifi")) {
                /* A driver power-on clears its profile even if the value is
                 * still1. Replay after every Wi-Fi startup notification. */
                pthread_mutex_lock(&mutex);sar_wifi_epoch++;device_policies[6].applied=-1;
                device_policies[6].failures=0;device_policies[6].due=0;pthread_mutex_unlock(&mutex);
            }
        }
    }
    if (changed) device_inputs();
    if (signal_changed) {
        sig_cfg fresh;sig_load(&fresh,signal_config_path());
        pthread_mutex_lock(&mutex);signal_config=fresh;publish();pthread_mutex_unlock(&mutex);
        if (fresh.boost && fresh.range_count) request_refresh(512);
    }
}
static int sar_query(int fd)
{
    char line[512];pthread_mutex_lock(&mutex);
    int n=snprintf(line,sizeof line,"{\"offhook\":%d,\"earpiece\":%d,\"gnss\":%d,\"wifi\":%d,\"bearer\":%d,"
        "\"cell_desired\":%d,\"cell_applied\":%d,\"wifi_desired\":%d,\"wifi_applied\":%d,\"inflight\":%d,\"cell_errors\":%d,\"wifi_errors\":%d}\nOK\n",
        sar_offhook,sar_earpiece,sar_gnss,sar_wifi,sar_bearer,
        device_policies[5].desired,device_policies[5].applied,
        device_policies[6].desired,device_policies[6].applied,
        device_policies[5].inflight+device_policies[6].inflight,
        device_policies[5].failures,device_policies[6].failures);
    pthread_mutex_unlock(&mutex);return fd<0 || flip_write_all(fd,line,(size_t)n);
}
static int device_query(int fd)
{
    char line[512];
    pthread_mutex_lock(&mutex);
    int n=snprintf(line,sizeof line,"{\"ready\":%s,\"screen\":%d,\"charging\":%d,\"tethering\":%d,\"saver\":%d,\"car\":%d,"
        "\"desired\":[%d,%d,%d,%d],\"applied\":[%d,%d,%d,%d],\"unsupported_mask\":%d,\"pending\":%d,\"inflight\":%d}\nOK\n",
        device_initialized ? "true":"false",device_screen,device_charging,device_tether,device_saver,device_car,
        device_policies[0].desired,device_policies[1].desired,device_policies[2].desired,device_policies[3].desired,
        device_policies[0].applied,device_policies[1].applied,device_policies[2].applied,device_policies[3].applied,
        device_policies[0].unsupported|(device_policies[1].unsupported<<1)|(device_policies[2].unsupported<<2)|(device_policies[3].unsupported<<3),
        (!device_policies[0].unsupported && device_policies[0].desired!=device_policies[0].applied)+
        (!device_policies[1].unsupported && device_policies[1].desired!=device_policies[1].applied)+
        (!device_policies[2].unsupported && device_policies[2].desired!=device_policies[2].applied)+
        (!device_policies[3].unsupported && device_policies[3].desired!=device_policies[3].applied),
        device_policies[0].inflight+device_policies[1].inflight+device_policies[2].inflight+device_policies[3].inflight);
    pthread_mutex_unlock(&mutex);
    return fd<0 || flip_write_all(fd,line,(size_t)n);
}
