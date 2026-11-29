/* Diagnostic harness for the stock ARM32 MediaTek RIL under Debian.
 * Build with the stock bionic libc/libdl and preload into mtkfusionrild.
 * It powers SIM1, allows data, queries registration, then exits. No calls or
 * messages are sent. A coordinator MUST stop the custom frontend first and
 * restore it afterwards; gsm0710muxd remains the sole raw-CCCI owner.
 *
 * ARM32 bionic RTLD_NEXT is -2. MTK request tokens point to an integer serial;
 * small integer values cast to pointers crash its dispatcher.
 */
typedef unsigned int size_t;
typedef unsigned long pthread_t;
extern void *dlopen(const char*,int), *dlsym(void*,const char*);
extern char *dlerror(void);
extern int fflush(void*);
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
static int harness_main(int argc,char**argv,char**envp) {
 printf("HARNESS entered argc=%d\n",argc);fflush(0);
 void *lib=dlopen("/vendor/lib/libmtk-ril.so",2);if(!lib){printf("DLOPEN %s\n",dlerror());return 2;}
 const struct functions*(*init)(const struct env*,int,char**)=dlsym(lib,"RIL_Init");
 static struct env callbacks={complete,unsolicited,later,ack};
 char *ril_argv[]={"rild","-d","/dev/ttyC0",0};
 printf("RIL_Init start\n");fflush(0);
 const struct functions *f=init(&callbacks,3,ril_argv);printf("RIL version %d\n",f->version);fflush(0);
 sleep(12);printf("POWER ON request\n");fflush(0);static int on=1, power_token=23;f->request(23,&on,sizeof on,&power_token,0);
 sleep(5);static int allow_token=123;printf("ALLOW DATA request\n");fflush(0);f->request(123,&on,sizeof on,&allow_token,0);
 sleep(20);printf("VOICE REG request\n");fflush(0);static int voice_token=20,data_token=21;f->request(20,0,0,&voice_token,0);f->request(21,0,0,&data_token,0);
 sleep(3);static char *oem[]={"AT+CIREG?","+CIREG:"};printf("OEM AT request\n");fflush(0);f->request(60,oem,sizeof oem,&oem_token,0);sleep(4);return 0;
}
void __libc_init(void *raw,void(*exitfn)(void),int(*original)(int,char**,char**),void*structors) {
 void(*real)(void*,void(*)(void),int(*)(int,char**,char**),void*)=dlsym((void*)-2,"__libc_init");
 real(raw,exitfn,harness_main,structors);
}
