/* Assisted GNSS probe (tools/telephony/gnss-fix): the GNSS HAL probe plus, only with
 * FLIP_GNSS_ASSIST=1, what the Android framework feeds the engine on stock: UTC at start, and the AGPS-RIL
 * extension's network availability and network state through the verified slots (docs/telephony/E-gnss-e911.md,
 * "Verified AGPS-RIL interface": 0x14 update_network_state(uint64 handle, bool connected, uint16 capabilities,
 * const char *apn), 0x18 update_network_availability(int available, const char *apn)). Without FLIP_GNSS_ASSIST it
 * behaves exactly as the standalone probe (the first outdoor session). Output: counts only, no coordinates.
 * Inputs (set by the caller from the data connection): FLIP_GNSS_IFACE (network handle = its ifindex),
 * FLIP_GNSS_APN, FLIP_GNSS_CONNECTED (1/0), FLIP_GNSS_ROAMING (1/0), FLIP_GNSS_UNMETERED (1/0). */
#include <dlfcn.h>
#include <stdio.h>
#include <stdint.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include <pthread.h>
#include <time.h>
#include <signal.h>
#include <fcntl.h>
#include <stdatomic.h>
#include <net/if.h>
#include <stdbool.h>
#include <sys/prctl.h>
#include <unistd.h>
struct hw_module;
struct hw_device {uint32_t tag,version;struct hw_module *module;uint32_t reserved[12];int (*close)(struct hw_device *);};
struct hw_methods {int (*open)(const struct hw_module *,const char *,struct hw_device **);};
struct hw_module {uint32_t tag;uint16_t api,hal;const char *id,*name,*author;struct hw_methods *methods;void *dso;uint32_t reserved[25];};
struct gps_device {struct hw_device common;const void *(*interface)(struct gps_device *);};
_Static_assert(sizeof(struct hw_module)==128,"stock HMI size");
_Static_assert(offsetof(struct hw_module,methods)==20,"stock module methods");
_Static_assert(offsetof(struct gps_device,interface)==64,"stock device interface");
struct gps_interface {
 size_t size;int (*init)(const void *);int (*start)(void);int (*stop)(void);void (*cleanup)(void);
 int (*inject_time)(int64_t,int64_t,int);int (*inject_location)(double,double,float);void (*delete_aiding)(uint16_t);
 int (*mode)(int,int,uint32_t,uint32_t,uint32_t,int);const void *(*extension)(const char *);void *inject_best;
};
static const struct gps_interface *gps_interface;
/* AGnssRil capability bits as the stock 2.x HAL passes them (IAGnssRil 2.0 NetworkCapability). */
enum { NETWORK_NOT_METERED = 1, NETWORK_NOT_ROAMING = 2 };
/* Stock sAGnssRilCb is 12 bytes. The vendor worker calls offsets 0 and 4. */
struct agps_ril_callbacks {
 void (*request_setid)(uint32_t);
 void (*request_refloc)(uint32_t);
 pthread_t (*thread)(const char *, void (*)(void *), void *);
};
_Static_assert(sizeof(struct agps_ril_callbacks) == 12, "stock RIL callback size");
struct agps_ril_interface {
 size_t size; void (*init)(const struct agps_ril_callbacks *); void *set_ref_location; void *set_set_id; void *ni_message;
 void (*update_network_state)(uint64_t handle, bool connected, uint16_t capabilities, const char *apn);   /* 0x14 */
 void (*update_network_availability)(int available, const char *apn);                                    /* 0x18 */
};
_Static_assert(offsetof(struct agps_ril_interface, update_network_state) == 0x14, "verified slot 0x14");
_Static_assert(offsetof(struct agps_ril_interface, update_network_availability) == 0x18, "verified slot 0x18");
static atomic_uint setid_requests, refloc_requests;
static void request_setid(uint32_t flags) { (void)flags; atomic_fetch_add(&setid_requests, 1); }
static void request_refloc(uint32_t flags) { (void)flags; atomic_fetch_add(&refloc_requests, 1); }
static atomic_uint fixes,nmea,satellites,capabilities,status_updates,sv_callbacks,gsv_seen,sats_used,rmc_valid,wake_errors,snr_max,snr_heard;
static volatile sig_atomic_t stopping;
static void signal_stop(int signal_number) {(void)signal_number;stopping=1;}
static void location(const void *value) {const unsigned char *p=value;uint32_t size;memcpy(&size,p,4);if(size<6)return;uint16_t flags;memcpy(&flags,p+4,sizeof flags);if(flags&1)atomic_fetch_add(&fixes,1);}
static void status_update(const void *value) {(void)value;atomic_fetch_add(&status_updates,1);}
static void sv_update(const void *value) {atomic_fetch_add(&sv_callbacks,1);const uint32_t *words=value;if(words[1]<=256)atomic_store(&satellites,words[1]);}
static void nmea_update(int64_t timestamp,const char *line,int size) {
 (void)timestamp;atomic_fetch_add(&nmea,1);if(size<10 || size>=192)return;
 char data[192];memcpy(data,line,(size_t)size);data[size]=0;char *fields[24]={data};unsigned count=1;
 for(char *p=data;*p && count<24;p++)if(*p==','){*p=0;fields[count++]=p+1;}
 if(strlen(fields[0])!=6 || fields[0][0]!='$')return;
 if(!strcmp(fields[0]+3,"GSV") && count>3){unsigned seen=(unsigned)atoi(fields[3]);if(seen<=256 && seen>atomic_load(&gsv_seen))atomic_store(&gsv_seen,seen);
  /* "in view" can come from orbit data alone (EPO); a signal is a satellite with an SNR (fields 7, 11, 15, 19) */
  for(unsigned k=7;k<count && k<=19;k+=4) if(fields[k][0]){unsigned snr=(unsigned)atoi(fields[k]);if(snr>0 && snr<100){atomic_fetch_add(&snr_heard,1);if(snr>atomic_load(&snr_max))atomic_store(&snr_max,snr);}}}
 if(!strcmp(fields[0]+3,"GGA") && count>7){unsigned used=(unsigned)atoi(fields[7]);if(used<=256 && used>atomic_load(&sats_used))atomic_store(&sats_used,used);}
 if(!strcmp(fields[0]+3,"RMC") && count>2 && fields[2][0]=='A')atomic_fetch_add(&rmc_valid,1);
}
static void capability_update(uint32_t bits) {atomic_store(&capabilities,bits);}
static void wake_write(const char *path) {int fd=open(path,O_WRONLY|O_CLOEXEC);if(fd>=0){const char name[]="flip-gnss-probe";if(write(fd,name,sizeof name-1)!=(ssize_t)(sizeof name-1)){atomic_fetch_add(&wake_errors,1);perror("wake write");}close(fd);}else perror("wake open");}
static void acquire_wake(void) {wake_write("/sys/power/wake_lock");}
static void release_wake(void) {wake_write("/sys/power/wake_unlock");}
struct thread_start {void (*start)(void *);void *argument;};
static void *thread_main(void *opaque) {struct thread_start *thread=opaque;void(*run)(void *)=thread->start;void *arg=thread->argument;free(thread);run(arg);return NULL;}
static pthread_t create_thread(const char *name,void (*start)(void *),void *arg) {
 (void)name;struct thread_start *thread=malloc(sizeof *thread);if(!thread)return (pthread_t)0;
 *thread=(struct thread_start){start,arg};pthread_t id;if(pthread_create(&id,NULL,thread_main,thread)){free(thread);return (pthread_t)0;}return id;
}
static void utc_time(void) {struct timespec utc,boot;clock_gettime(CLOCK_REALTIME,&utc);clock_gettime(CLOCK_BOOTTIME,&boot);gps_interface->inject_time(utc.tv_sec*1000LL+utc.tv_nsec/1000000,boot.tv_sec*1000LL+boot.tv_nsec/1000000,2000);}
static void system_info(const void *value) {(void)value;}
static void receiver_name(const char *name,int length) {(void)name;(void)length;}
static void request_location(int independent,int emergency) {(void)independent;(void)emergency;}
struct gps_callbacks {
 size_t size;void (*location)(const void *);void (*status)(const void *);void (*old_sv)(const void *);
 void (*nmea)(int64_t,const char *,int);void (*capabilities)(uint32_t);void (*acquire)(void);void (*release)(void);
 pthread_t (*thread)(const char *,void (*)(void *),void *);void (*utc)(void);void (*info)(const void *);void (*sv)(const void *);
 void (*name)(const char *,int);void (*location_request)(int,int);
};
_Static_assert(sizeof(struct gps_callbacks)==56,"stock callback layout");
_Static_assert(sizeof(struct gps_interface)==44,"stock interface layout");
static const struct gps_callbacks callbacks={56,location,status_update,sv_update,nmea_update,capability_update,acquire_wake,release_wake,create_thread,utc_time,system_info,sv_update,receiver_name,request_location};
/* Lives for the whole session: init stores the pointer (state offset 0x3a8). */
static const struct agps_ril_callbacks ril_callbacks={request_setid,request_refloc,create_thread};
static int env_flag(const char *name) { const char *v=getenv(name); return v && v[0]=='1' && !v[1]; }
/* Returns 1 when assistance was published, 0 when not requested, <0 on a missing piece (reported, never fatal). */
static int assist(void)
{
 if(!env_flag("FLIP_GNSS_ASSIST"))return 0;
 utc_time();                                                     /* at start, not only when the engine asks */
 const struct agps_ril_interface *ril=gps_interface->extension ? gps_interface->extension("agps_ril") : NULL;
 if(!ril){printf("assist=no_agps_ril\n");return -1;}
 if(ril->size!=28){printf("assist=agps_ril_size_%u\n",(unsigned)ril->size);return -2;}
 if (!ril->init || !ril->update_network_availability || !ril->update_network_state) {
  puts("assist=agps_ril_incomplete");
  return -3;
 }
 ril->init(&ril_callbacks);
 const char *apn=getenv("FLIP_GNSS_APN"); if(!apn)apn="";
 const char *iface=getenv("FLIP_GNSS_IFACE"); unsigned index=iface ? if_nametoindex(iface) : 0;
 bool connected=env_flag("FLIP_GNSS_CONNECTED") && index;
 uint16_t caps=(uint16_t)((env_flag("FLIP_GNSS_UNMETERED") ? NETWORK_NOT_METERED : 0) | (env_flag("FLIP_GNSS_ROAMING") ? 0 : NETWORK_NOT_ROAMING));
 ril->update_network_availability(connected, apn);
 ril->update_network_state((uint64_t)index, connected, caps, apn);
 printf("assist=sent connected=%d capabilities=%u handle_present=%d apn_present=%d\n",connected,caps,index!=0,apn[0]!=0);fflush(stdout);
 return 1;
}

static unsigned duration_seconds(void)
{
 const char *text=getenv("FLIP_GNSS_DURATION");
 if (!text) return 60;
 if (!*text || text[strspn(text, "0123456789")]) return 0;
 unsigned long seconds=strtoul(text, NULL, 10);
 return seconds && seconds<=900 ? (unsigned)seconds : 0;
}

static int probe_main(int argc,char **argv,char **environment)
{
 (void)argc;(void)argv;(void)environment;prctl(PR_SET_NAME,"flip-gnss-probe",0,0,0);
 const bool active=env_flag("FLIP_GNSS_ACTIVE");
 const unsigned seconds=active ? duration_seconds() : 0;
 if (active && !seconds) {
  fputs("FLIP_GNSS_DURATION must be 1 through 900 seconds\n", stderr);
  return 7;
 }
 const char *module="/vendor/lib/hw/gps.default.so";
#ifdef FLIP_GNSS_HOST_TEST
 const char *fixture=getenv("FLIP_GNSS_MODULE_TEST");
 if (fixture) module=fixture;
#endif
 void *lib=dlopen(module,RTLD_NOW|RTLD_LOCAL);
 if(!lib){fprintf(stderr,"module load: %s\n",dlerror());return 1;}
 struct hw_module *hmi=dlsym(lib,"HMI");if(!hmi || !hmi->methods || !hmi->methods->open)return 2;
 struct hw_device *device=0;int result=hmi->methods->open(hmi,"gps",&device);
 printf("module_api=%u module_hal=%u device_open=%d\n",hmi->api,hmi->hal,result);
 if(result || !device)return 3;
 struct gps_device *gps=(struct gps_device *)device;
 const uint32_t *interface=gps->interface(gps);if(!interface)return 4;gps_interface=(const struct gps_interface *)interface;
 printf("interface_size=%u callback_size_from_stock=56 init_present=%d start_present=%d stop_present=%d\n",interface[0],interface[1]!=0,interface[2]!=0,interface[3]!=0);
 if(active) {
  signal(SIGTERM,signal_stop);signal(SIGINT,signal_stop);
  if(gps_interface->size!=44)return 5;
  int init=gps_interface->init(&callbacks);printf("init=%d\n",init);fflush(stdout);if(init)return 6;
  assist();
  int mode=gps_interface->mode(0,0,1000,50,0,0);int start=mode?mode:gps_interface->start();
  printf("standalone_mode=%d start=%d\n",mode,start);fflush(stdout);
  struct timespec begin;clock_gettime(CLOCK_BOOTTIME,&begin);
  while(!stopping && !atomic_load(&fixes) && !start) {
   sleep(1);struct timespec now;clock_gettime(CLOCK_BOOTTIME,&now);if(now.tv_sec-begin.tv_sec>=(time_t)seconds)break;
  }
  printf("fix_callbacks=%u nmea_callbacks=%u satellites=%u status_callbacks=%u capabilities=%u\n",atomic_load(&fixes),atomic_load(&nmea),atomic_load(&satellites),atomic_load(&status_updates),atomic_load(&capabilities));fflush(stdout);
  printf("sv_callbacks=%u gsv_seen=%u satellites_used=%u rmc_valid=%u wake_errors=%u\n",atomic_load(&sv_callbacks),atomic_load(&gsv_seen),atomic_load(&sats_used),atomic_load(&rmc_valid),atomic_load(&wake_errors));
  printf("signals_heard=%u snr_max=%u\n",atomic_load(&snr_heard),atomic_load(&snr_max));fflush(stdout);
  printf("setid_requests=%u refloc_requests=%u\n",atomic_load(&setid_requests),atomic_load(&refloc_requests));fflush(stdout);
  printf("stop=%d\n",gps_interface->stop());fflush(stdout);gps_interface->cleanup();release_wake();
 }
 if(device->close)device->close(device);
 return 0;
}
#ifdef FLIP_GNSS_HOST_TEST
int main(int argc,char **argv) { return probe_main(argc,argv,NULL); }
#else
void __libc_init(void *raw,void (*exit_fn)(void),int (*original)(int,char **,char **),void *structors)
{
 (void)original;
 void (*real)(void *,void (*)(void),int (*)(int,char **,char **),void *)=dlsym(RTLD_NEXT,"__libc_init");
 if(!real)_exit(1);
 real(raw,exit_fn,probe_main,structors);
}
#endif
