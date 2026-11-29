/* Bounded diagnostic for the exact stock audio HAL under Debian.
 * Build: tools/build-stock-radio.sh tools/telephony/audio-stock-probe.c OUT.so
 * Preload OUT.so after libpropshim and frozen VNDK libutils into wmt_loader.
 * FLIP_AUDIO_ACTION: unset = init only; tone = quiet 1kHz speaker test;
 * capture = tone and builtin microphone; capture-room = same route with silence;
 * FLIP_AUDIO_SAMPLE sets the private raw 48 kHz mono PCM16 destination;
 * callroute = open receiver/mic/modem speech PCM for two seconds, then close.
 * Use an external timeout. This probe never places a call or sends an SMS.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <signal.h>
#include <ucontext.h>
#include <sys/stat.h>
#include <fcntl.h>
static void crash(int number,siginfo_t *info,void *context) {
 ucontext_t *u=context; Dl_info d={0},l={0};
 dladdr((void*)u->uc_mcontext.arm_pc,&d);dladdr((void*)u->uc_mcontext.arm_lr,&l);
 printf("FAULT %d address=%p pc=%p %s +%lu lr=%p %s +%lu\n",number,info->si_addr,(void*)u->uc_mcontext.arm_pc,d.dli_sname,(unsigned long)u->uc_mcontext.arm_pc-(unsigned long)d.dli_saddr,(void*)u->uc_mcontext.arm_lr,l.dli_sname,(unsigned long)u->uc_mcontext.arm_lr-(unsigned long)l.dli_saddr);
 _exit(1);
}
static int probe(int argc,char **argv,char **env) {
 (void)argc;(void)argv;(void)env;
 setvbuf(stdout,NULL,_IONBF,0);
 umask(0077);
 int lock=open("/run/flip-audio.sock.lock",O_CREAT|O_RDWR|O_CLOEXEC,0600);
 struct flock owner={.l_type=F_WRLCK,.l_whence=SEEK_SET};
 if(lock<0 || fcntl(lock,F_SETLK,&owner)){puts("audio is owned by another process");return 1;}
 struct sigaction sa={.sa_sigaction=crash,.sa_flags=SA_SIGINFO};sigaction(SIGSEGV,&sa,NULL);sigaction(SIGABRT,&sa,NULL);
 puts("audio HAL dlopen");
 void *lib=dlopen("/vendor/lib/hw/audio.primary.mt6739.so",RTLD_NOW);
 if(!lib){printf("load failed: %s\n",dlerror());return 1;}
 void *(*get)(void)=dlsym(lib,"_ZN7android17AudioALSAHardware11GetInstanceEv");
 int (*check)(void*)=dlsym(lib,"_ZN7android17AudioALSAHardware9initCheckEv");
 if(!get || !check){puts("missing HAL entry");return 2;}
 puts("audio HAL getInstance");
 void *hardware=get();
 printf("audio HAL instance=%p init=%d\n",hardware,hardware?check(hardware):-1);
 const char *action=getenv("FLIP_AUDIO_ACTION");
 if(hardware && action && !strcmp(action,"callroute")) {
  void *(*controller)(void)=dlsym(lib,"_ZN7android34AudioALSASpeechPhoneCallController11getInstanceEv");
  int (*begin)(void*,int,unsigned,unsigned)=dlsym(lib,"_ZN7android34AudioALSASpeechPhoneCallController4openE12audio_mode_tjj");
  int (*end)(void*)=dlsym(lib,"_ZN7android34AudioALSASpeechPhoneCallController5closeEv");
  if(!controller || !begin || !end)return 6;
  void *call=controller();
  puts("opening stock call route: mode2 receiver1 builtin-mic80000004");
  int result=begin(call,2,1,0x80000004u);printf("call route open result=%d\n",result);
  sleep(2); int closed=end(call); printf("call route close result=%d\n",closed);
  if(result || closed)return 7;
 }
 int room=action && !strcmp(action,"capture-room");
 int capturing=room || (action && !strcmp(action,"capture"));
 if(hardware && action && (!strcmp(action,"tone") || capturing)) {
  void *(*open_stream)(void*,unsigned,int*,unsigned*,unsigned*,int*)=dlsym(lib,"_ZN7android17AudioALSAHardware16openOutputStreamEjPiPjS2_S1_");
  int (*write_stream)(void*,const void*,unsigned)=dlsym(lib,"_ZN7android18AudioALSAStreamOut5writeEPKvj");
  void (*close_stream)(void*,void*)=dlsym(lib,"_ZN7android17AudioALSAHardware17closeOutputStreamEP26AudioMTKStreamOutInterface");
  if(!open_stream || !write_stream || !close_stream)return 4;
  int format=1,status=-1;unsigned channels=3,rate=48000;
  void *stream=open_stream(hardware,2,&format,&channels,&rate,&status);
  printf("output stream=%p status=%d format=%d channels=%u rate=%u\n",stream,status,format,channels,rate);
  if(!stream || status)return 5;
  void *input=NULL;FILE *record=NULL;
  int (*read_stream)(void*,void*,int)=dlsym(lib,"_ZN7android17AudioALSAStreamIn4readEPvi");
  void (*close_input)(void*,void*)=dlsym(lib,"_ZN7android17AudioALSAHardware16closeInputStreamEP25AudioMTKStreamInInterface");
  if(capturing) {
   void *(*open_input)(void*,unsigned,int*,unsigned*,unsigned*,int*,int)=dlsym(lib,"_ZN7android17AudioALSAHardware15openInputStreamEjPiPjS2_S1_20audio_in_acoustics_t");
   int in_format=1,in_status=-1;unsigned in_channels=16,in_rate=48000;
   input=open_input(hardware,0x80000004u,&in_format,&in_channels,&in_rate,&in_status,0);
   printf("input=%p status=%d format=%d channels=%u rate=%u\n",input,in_status,in_format,in_channels,in_rate);
   if(input && !in_status && in_format==1 && in_channels==16 && in_rate==48000 && read_stream && close_input) {
    const char *path=getenv("FLIP_AUDIO_SAMPLE");
    int sample=open(path?path:"/tmp/hal-microphone.pcm",O_CREAT|O_EXCL|O_WRONLY|O_CLOEXEC|O_NOFOLLOW,0600);
    if(sample>=0) {
     record=fdopen(sample,"wb");
     if(!record)close(sample);
    }
   }
  }
  short samples[960]; for(int i=0;i<480;i++)samples[i*2]=samples[i*2+1]=room?0:(i%48)<24?1500:-1500;
  int failed=0;
  if(capturing && !record)failed=1;
  for(int i=0;i<100 && !failed;i++){
   int n=write_stream(stream,samples,sizeof samples);if(n!=sizeof samples){printf("write failed %d\n",n);failed=1;break;}
   if(record){short capture[480];int r=read_stream(input,capture,sizeof capture);if(r>0){if(fwrite(capture,1,r,record)!=(unsigned)r)failed=1;}else{printf("read failed %d\n",r);failed=1;}}
  }
  if(record && fclose(record))failed=1;
  if(input && close_input)close_input(hardware,input);
  close_stream(hardware,stream); puts("tone completed and output closed");
  if(failed)return 8;
 }
 return hardware?0:3;
}
void __libc_init(void *raw,void(*exitfn)(void),int(*original)(int,char**,char**),void *structors){
 (void)original;
 void(*real)(void*,void(*)(void),int(*)(int,char**,char**),void*)=dlsym(RTLD_NEXT,"__libc_init");
 if(!real)_exit(1);
 real(raw,exitfn,probe,structors);
}
