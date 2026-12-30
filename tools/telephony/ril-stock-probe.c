/* Diagnostic harness for the stock ARM32 MediaTek RIL under Debian.
 * Build with the stock bionic libc/libdl and preload into mtkfusionrild.
 * It powers SIM1, allows data, queries registration, then exits. No calls or
 * messages are sent. RIL_PROBE_HOLD=SECONDS keeps the RIL running that long
 * afterwards, asking AT+CIREG? every 30 s (the V3's IMS study,
 * scripts/volte-bench/phone/ims-mainline.sh ril). RIL_PROBE_INTS=ID=V[:V...],ID=... also sends those requests, each with
 * its ints (as the IMS service would, e.g. the V3's SET_IMS_ENABLE), after the first registration query, or before the
 * radio power request when RIL_PROBE_EARLY is set (the IMS service is up before the radio). RIL_PROBE_AT=FILE sends the
 * AT commands in FILE (one a line) through the RIL's own OEM request (60) after the data request, before the ints (the V3's APN table,
 * which the framework would sync). A coordinator MUST stop the custom frontend first and
 * restore it afterwards; gsm0710muxd remains the sole raw-CCCI owner.
 *
 * ARM32 bionic RTLD_NEXT is -2. MTK request tokens point to an integer serial;
 * small integer values cast to pointers crash its dispatcher.
 */
typedef unsigned int size_t;
typedef unsigned long pthread_t;
extern void *dlopen(const char*,int), *dlsym(void*,const char*);
extern char *dlerror(void);
extern char *getenv(const char*); extern int atoi(const char*);
extern int fflush(void*);
extern int open(const char*,int,...), read(int,void*,size_t), close(int);
extern int printf(const char*,...), sleep(unsigned int), usleep(unsigned int);
extern void *malloc(size_t); extern void free(void*);
extern int pthread_create(pthread_t*,void*,void*(*)(void*),void*), pthread_detach(pthread_t);
struct timeval { long sec, usec; };
struct timer { void (*fn)(void*); void *arg; struct timeval delay; };
static void *run_timer(void *v) { struct timer *t=v; sleep(t->delay.sec); usleep(t->delay.usec); t->fn(t->arg); free(t); return 0; }
static void later(void(*fn)(void*),void*arg,const struct timeval*delay) { struct timer *t=malloc(sizeof *t);t->fn=fn;t->arg=arg;t->delay=delay?*delay:(struct timeval){0,0};pthread_t p;if(!pthread_create(&p,0,run_timer,t))pthread_detach(p);else free(t); }
static int oem_token=60;
static void complete(void*t,int error,void*data,size_t len) {
 if(t==&oem_token && error==0 && data){char **v=data;for(unsigned int i=0;i<len/sizeof(char*);i++)if(v[i])printf("OEM_REPLY %s\n",v[i]);}
 printf("COMPLETE token=%p error=%d bytes=%u\n",t,error,len);fflush(0); }
static void unsolicited(int code,const void*data,size_t len,int slot) { printf("UNSOL code=%d bytes=%u slot=%d\n",code,len,slot);fflush(0); }
static void ack(void*t) { printf("ACK token=%p\n",t); }
struct env { void(*complete)(void*,int,void*,size_t); void(*unsol)(int,const void*,size_t,int); void(*timer)(void(*)(void*),void*,const struct timeval*);void(*ack)(void*); };
struct functions { int version; void(*request)(int,void*,size_t,void*,int); int(*state)(void); int(*supports)(int); void(*cancel)(void*); const char*(*versionString)(void); };
static void send_ints(const struct functions *f) {
 for(const char *p=getenv("RIL_PROBE_INTS");p&&*p;){
  while(*p==',')p++; if(!*p)break;
  int id=atoi(p); while(*p&&*p!='=')p++; if(!*p)break;
  int *v=malloc(9*sizeof(int)), n=0; /* v[0..n-1] the ints, v[8] the token (its serial) */
  do { v[n++]=atoi(++p); while(*p&&*p!=':'&&*p!=',')p++; } while(*p==':'&&n<8);
  v[8]=id;
  sleep(2);printf("INT request %d with %d ints, first %d\n",id,n,v[0]);fflush(0);f->request(id,v,n*sizeof(int),&v[8],0);
 }
}
static void send_at(const struct functions *f) {
 const char *path=getenv("RIL_PROBE_AT"); if(!path||!*path)return;
 int fd=open(path,0); if(fd<0){printf("AT file %s missing\n",path);fflush(0);return;}
 static char buf[8192]; int n=read(fd,buf,sizeof buf-1); close(fd); if(n<=0)return; buf[n]=0;
 for(char *p=buf;*p;){
  char *e=p; while(*e&&*e!='\n')e++;
  char end=*e; *e=0;
  if(*p){ char **pair=malloc(2*sizeof(char*)); pair[0]=p; pair[1]="+NONE:";
   printf("AT request %s\n",p);fflush(0);f->request(60,pair,2*sizeof(char*),&oem_token,0);sleep(2); }
  p=end?e+1:e;
 }
}
static int harness_main(int argc,char**argv,char**envp) {
 printf("HARNESS entered argc=%d\n",argc);fflush(0);
 void *lib=dlopen("/vendor/lib/libmtk-ril.so",2);if(!lib){printf("DLOPEN %s\n",dlerror());return 2;}
 const struct functions*(*init)(const struct env*,int,char**)=dlsym(lib,"RIL_Init");
 static struct env callbacks={complete,unsolicited,later,ack};
 char *ril_argv[]={"rild","-d","/dev/ttyC0",0};
 printf("RIL_Init start\n");fflush(0);
 const struct functions *f=init(&callbacks,3,ril_argv);printf("RIL version %d\n",f->version);fflush(0);
 sleep(12);if(getenv("RIL_PROBE_EARLY"))send_ints(f);
 printf("POWER ON request\n");fflush(0);static int on=1, power_token=23;f->request(23,&on,sizeof on,&power_token,0);
 sleep(5);static int allow_token=123;printf("ALLOW DATA request\n");fflush(0);f->request(123,&on,sizeof on,&allow_token,0);
 sleep(20);printf("VOICE REG request\n");fflush(0);static int voice_token=20,data_token=21;f->request(20,0,0,&voice_token,0);f->request(21,0,0,&data_token,0);
 sleep(3);static char *oem[]={"AT+CIREG?","+CIREG:"};printf("OEM AT request\n");fflush(0);f->request(60,oem,sizeof oem,&oem_token,0);sleep(4);
 send_at(f);
 if(!getenv("RIL_PROBE_EARLY"))send_ints(f);
 const char *hold=getenv("RIL_PROBE_HOLD");
 for(int left=hold?atoi(hold):0;left>0;left-=30){sleep(30);printf("OEM AT request\n");fflush(0);f->request(60,oem,sizeof oem,&oem_token,0);}
 return 0;
}
void __libc_init(void *raw,void(*exitfn)(void),int(*original)(int,char**,char**),void*structors) {
 void(*real)(void*,void(*)(void),int(*)(int,char**,char**),void*)=dlsym((void*)-2,"__libc_init");
 real(raw,exitfn,harness_main,structors);
}
