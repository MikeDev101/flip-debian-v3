/* Lazy camera lifecycle owner. No boot daemon, interpreter or polling timer. */
#define _GNU_SOURCE
#include "flip-person.h"
#include "flip-camera-protocol.h"
#include "flip-run-file.h"
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/prctl.h>
#include <sys/signalfd.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

/* An admitted shutter (relayed to the producer) always gets exactly one outcome: the producer's own SAVED, or
 * one made here when it dies or exceeds SHOT_MS. While one is outstanding, CLOSE, the GUI going away and a
 * termination request only mark the session as closing; it ends when the outcome is known. An outcome the GUI
 * can no longer be told is kept as one private record for the next GUI (camera.c reads and removes it). */
#define SHOT_MS 10000      /* the stock capture waits 5 s for its buffer, then the photo is written and synced */
#ifdef FLIP_CAMERA_TEST    /* host tests only: private paths, a stand-in producer, short deadlines */
static const char *test_path(const char *name){static char path[4][256];static unsigned next;char *out=path[next++%4];snprintf(out,256,"%s/%s",getenv("FLIP_CAMERA_TEST_RUN"),name);return out;}
static long test_ms(const char *name,long normal){const char *text=getenv(name);return text?atol(text):normal;}
#define LOCK_PATH test_path("lock")
#define RESULT_PATH test_path("result")
#define PRODUCER getenv("FLIP_CAMERA_TEST_PRODUCER")
#define SHOT_WAIT test_ms("FLIP_CAMERA_TEST_SHOT_MS",SHOT_MS)
#define STOP_WAIT test_ms("FLIP_CAMERA_TEST_STOP_MS",7000)
static unsigned supports_wanted(void){return 0;}
#define SUPPORTS supports_wanted()
#define PRIVILEGED 1
#define PRODUCER_NAME "wmt_loader"
#define ANDROID_ENVIRONMENT(preload) do{setenv("LD_PRELOAD",preload,1); \
 setenv("LD_LIBRARY_PATH","/vendor/lib:/apex/com.android.vndk.current/lib:/system/lib",1);}while(0)
#else
#define LOCK_PATH "/run/flip-camera.lock"
#define RESULT_PATH "/run/flip-camera.result"
#define SHOT_WAIT SHOT_MS
#define STOP_WAIT 7000
#define PRIVILEGED (getuid()==0)
#ifdef FLIP_CAMERA_V4L2    /* a Linux camera (V4L2, Vortex V3): its own producer, no Android services */
#define PRODUCER "/usr/local/sbin/flip-camera-v4l2"
static unsigned supports_wanted(void){return 0;}   /* a function, as in the tests: no "always false" loop */
#define SUPPORTS supports_wanted()
#else
#define PRODUCER "/vendor/bin/wmt_loader"
#define SUPPORTS 2u
#endif
#endif
#ifdef FLIP_CAMERA_V4L2
#define PRODUCER_NAME "flip-camera-v4l2"
#define ANDROID_ENVIRONMENT(preload)
#else
#define PRODUCER_NAME "wmt_loader"
#define ANDROID_ENVIRONMENT(preload) do{setenv("LD_PRELOAD",preload,1); \
 setenv("LD_LIBRARY_PATH","/vendor/lib:/apex/com.android.vndk.current/lib:/system/lib",1);}while(0)
#endif
static const char *support_paths[]={
 "/vendor/bin/hw/android.hardware.graphics.allocator@4.0-service-mediatek",
 "/vendor/bin/hw/vendor.mediatek.hardware.mtkpower@1.0-service"};
static long long now_ms(void) {struct timespec t;clock_gettime(CLOCK_MONOTONIC,&t);return t.tv_sec*1000LL+t.tv_nsec/1000000;}
static int descriptor(const char *text) {char *end;long n=strtol(text,&end,10);return *text && !*end && n>=3 && n<=1024?(int)n:-1;}
static void report(int fd,int error) {
 struct fcam_message m={.magic=FCAM_MAGIC,.type=FCAM_ERROR,.status=error};
 (void)send(fd,&m,sizeof m,MSG_NOSIGNAL|MSG_DONTWAIT);
}
static void record(int status)
{
 char temporary[272];snprintf(temporary,sizeof temporary,"%s.tmp",RESULT_PATH);
 int fd=flip_run_open(temporary,O_WRONLY|O_TRUNC,0600);if(fd<0)return;   /* root's own (privileges.md, /run) */
 char line[16];int size=snprintf(line,sizeof line,"%d\n",status);
 int written=write(fd,line,(size_t)size)==size;
 if(close(fd)||!written||rename(temporary,RESULT_PATH))unlink(temporary);
}
static int existing_service(const char *path)
{
 DIR *proc=opendir("/proc");if(!proc)return -1;struct dirent *entry;int found=0;
 while((entry=readdir(proc))) {
  if(strspn(entry->d_name,"0123456789")!=strlen(entry->d_name))continue;
  char name[320],command[256];snprintf(name,sizeof name,"/proc/%s/cmdline",entry->d_name);
  int fd=open(name,O_RDONLY|O_CLOEXEC);if(fd<0)continue;
  struct stat owner;int trusted=!fstat(fd,&owner)&&(owner.st_uid==0||owner.st_uid==1000||owner.st_uid==1047);
  ssize_t size=read(fd,command,sizeof command-1);close(fd);if(size<=0)continue;command[size]=0;
  if(trusted&&!strcmp(command,path)){found=1;break;}
 }
 closedir(proc);return found;
}
static void child_environment(const sigset_t *mask)
{
 sigprocmask(SIG_SETMASK,mask,NULL);prctl(PR_SET_PDEATHSIG,SIGTERM);
 if(getppid()==1)_exit(1);
 int fd=open("/dev/null",O_RDWR|O_CLOEXEC);
 if(fd>=0){dup2(fd,0);dup2(fd,1);dup2(fd,2);if(fd>2)close(fd);}
 ANDROID_ENVIRONMENT("libpropshim.so:/apex/com.android.vndk.current/lib/libutils.so");
}
static void camera_timezone(void)
{
 if(getenv("TZ"))return;
 char zone[160]={0};FILE *file=fopen("/etc/timezone","r");
 if(file){if(!fgets(zone,sizeof zone,file))zone[0]=0;fclose(file);zone[strcspn(zone,"\r\n")]=0;}
 if(!zone[0]) {
  char path[256];ssize_t n=readlink("/etc/localtime",path,sizeof path-1);
  if(n>0){path[n]=0;const char *key=strstr(path,"/zoneinfo/");if(key)snprintf(zone,sizeof zone,"%s",key+10);}
 }
 if(zone[0]&&zone[0]!='/'&&!strstr(zone,"..")&&strspn(zone,"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789/_+-")==strlen(zone))setenv("TZ",zone,1);
}
static int photo_directories(void)
{
 const char *paths[]={"/var/lib/flip","/var/lib/flip/media","/var/lib/flip/media/DCIM","/var/lib/flip/media/DCIM/Camera"};
 /* root's or the person's own (flip-ui's, privileges.md, The GUI) directories only, never a link; one made here (not
  * /var/lib/flip itself, which flip-person-data keeps) is the person's */
 for(unsigned i=0;i<sizeof paths/sizeof paths[0];i++) {
  if(mkdir(paths[i],0700)) {if(errno!=EEXIST)return -1;}
  else if(i&&chown(paths[i],FLIP_PERSON_UID,FLIP_PERSON_GID))return -1;
  struct stat s;if(lstat(paths[i],&s)||!S_ISDIR(s.st_mode)||(s.st_uid!=0&&s.st_uid!=FLIP_PERSON_UID)){errno=EACCES;return -1;}
 }
 return 0;
}
int main(int argc,char **argv)
{
 if(argc!=3)return 2;
 int gui=descriptor(argv[1]),memory=descriptor(argv[2]);
 if(gui<0||memory<0||gui==memory||!PRIVILEGED)return 2;
 signal(SIGPIPE,SIG_IGN);
 int type=0;socklen_t type_size=sizeof type;struct stat pixels;
 int seals=fcntl(memory,F_GET_SEALS),access=fcntl(memory,F_GETFL);
 if(getsockopt(gui,SOL_SOCKET,SO_TYPE,&type,&type_size)||type!=SOCK_SEQPACKET||
    fstat(memory,&pixels)||!S_ISREG(pixels.st_mode)||pixels.st_size!=FCAM_BYTES||
    seals<0||(seals&(F_SEAL_GROW|F_SEAL_SHRINK))!=(F_SEAL_GROW|F_SEAL_SHRINK)||
    (seals&F_SEAL_WRITE)||access<0||(access&O_ACCMODE)!=O_RDWR){report(gui,EINVAL);return 1;}
 int lock=flip_run_open(LOCK_PATH,O_RDWR,0600);                  /* root's own (privileges.md, /run) */
 if(lock<0||flock(lock,LOCK_EX|LOCK_NB)){report(gui,EBUSY);return 1;}
 if(!getenv("FLIP_CAMERA_PHOTO_DIR")&&photo_directories()){report(gui,errno);return 1;}
 camera_timezone();
 sigset_t mask,previous;sigemptyset(&mask);sigaddset(&mask,SIGCHLD);sigaddset(&mask,SIGTERM);sigaddset(&mask,SIGHUP);sigaddset(&mask,SIGINT);
 if(sigprocmask(SIG_BLOCK,&mask,&previous))return 1;
 prctl(PR_SET_PDEATHSIG,SIGTERM);if(getppid()==1)return 1;
 int signals=signalfd(-1,&mask,SFD_NONBLOCK|SFD_CLOEXEC),pair[2];
 if(signals<0||socketpair(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC,0,pair)){report(gui,errno);return 1;}
 pid_t supports[2]={0,0},camera=0;int failed=0,stage=0;long long deadline=now_ms()+20000;
 for(unsigned i=0;i<SUPPORTS;i++) {
  int exists=existing_service(support_paths[i]);if(exists<0){failed=1;break;}if(exists)continue;
  supports[i]=fork();if(supports[i]<0){supports[i]=0;failed=1;break;}
  if(!supports[i]) {
   close(gui);close(memory);child_environment(&previous);
   execl(support_paths[i],support_paths[i],(char*)NULL);_exit(127);
  }
 }
 if(!failed) {
  camera=fork();if(camera<0){camera=0;failed=1;}
  if(!camera&&!failed) {
   close(gui);close(pair[0]);child_environment(&previous);
   char control[16],pixels[16];snprintf(control,sizeof control,"%d",pair[1]);snprintf(pixels,sizeof pixels,"%d",memory);
   fcntl(pair[1],F_SETFD,0);fcntl(memory,F_SETFD,0);
   setenv("FLIP_CAMERA_CONTROL_FD",control,1);setenv("FLIP_CAMERA_PIXELS_FD",pixels,1);
   setenv("FLIP_CAMERA_SESSION","1",1);setenv("FLIP_CAMERA_CONFIG","1",1);setenv("FLIP_CAMERA_BUFFERS","1",1);
   ANDROID_ENVIRONMENT("libpropshim.so:/apex/com.android.vndk.current/lib/libutils.so:/usr/local/lib/flip/libflip-camera-probe.so");
   execl(PRODUCER,PRODUCER_NAME,(char*)NULL);_exit(127);
  }
 }
 close(pair[1]);close(memory);
 if(failed){report(gui,EIO);stage=1;deadline=now_ms()+2000;for(unsigned i=0;i<2;i++)if(supports[i])kill(supports[i],SIGTERM);}
 unsigned pending=0;long long shot_deadline=0;int closing=0,gone=0;
 for(;;) {
  if(!camera&&!supports[0]&&!supports[1])break;
  struct pollfd ready[3]={{stage||gone?-1:gui,POLLIN,0},{stage?-1:pair[0],POLLIN,0},{signals,POLLIN,0}};
  long long wake=deadline;if(!stage&&pending&&(!wake||shot_deadline<wake))wake=shot_deadline;
  int timeout=wake?(int)(wake-now_ms()):-1;if(wake&&timeout<0)timeout=0;
  int n=poll(ready,3,timeout);if(n<0&&errno==EINTR)continue;
  int stop=n<0,drain=0;
  if(n<0)ready[0].revents=ready[1].revents=ready[2].revents=0;
  if(deadline&&now_ms()>=deadline) {
   if(!stage){report(gui,ETIMEDOUT);failed=1;stop=1;}
   else {if(camera)kill(camera,SIGKILL);for(unsigned i=0;i<2;i++)if(supports[i])kill(supports[i],SIGKILL);deadline=now_ms()+2000;}
  }
  if(ready[2].revents&POLLIN) {
   struct signalfd_siginfo info;
   while(read(signals,&info,sizeof info)==sizeof info) {
    if(info.ssi_signo==SIGCHLD)drain=1;        /* what the producer sent before it ended is read before it is judged */
    else if(pending)closing=1;else stop=1;
   }
  }
  /* The GUI: one command per turn. End of file, or an error with nothing left to read, means it is gone. */
  if(!stage&&!gone&&ready[0].revents) {
   struct fcam_message message;ssize_t size=ready[0].revents&POLLIN?recv(gui,&message,sizeof message,MSG_TRUNC|MSG_DONTWAIT):0;
   if(size<=0){if(size==0||(errno!=EAGAIN&&errno!=EWOULDBLOCK&&errno!=EINTR)){gone=1;if(pending)closing=1;else stop=1;}}
   else if(size!=sizeof message||message.magic!=FCAM_MAGIC){report(gui,EPROTO);failed=1;stop=1;}
   else if(message.type==FCAM_CLOSE&&pending)closing=1;       /* told to the producer when the shot is settled */
   else if(send(pair[0],&message,sizeof message,MSG_NOSIGNAL|MSG_DONTWAIT)!=sizeof message)stop=1;
   else if(message.type==FCAM_CLOSE)stop=1;
   else if(message.type==FCAM_SHUTTER){pending=message.sequence;shot_deadline=now_ms()+SHOT_WAIT;}
  }
  /* The producer: one message per turn, everything it left when it has ended. The GUI's queue holds at most a
   * frame, an outcome and an error at a time (frames wait for their ACK), so a failed send means it is gone. */
  while(!stage&&(drain||(ready[1].revents&POLLIN))) {
   struct fcam_message message;ssize_t size=recv(pair[0],&message,sizeof message,MSG_TRUNC|MSG_DONTWAIT);
   if(size<=0)break;
   if(size!=sizeof message||message.magic!=FCAM_MAGIC){report(gui,EPROTO);failed=1;stop=1;break;}
   int told=!gone&&send(gui,&message,sizeof message,MSG_NOSIGNAL|MSG_DONTWAIT)==sizeof message;
   if(message.type==FCAM_READY)deadline=0;
   if(message.type==FCAM_SAVED&&pending&&message.sequence==pending){pending=0;if(!told)record(message.status);if(closing)stop=1;}
   if(!told&&!gone){gone=1;if(pending)closing=1;else stop=1;}
   if(!drain)break;
  }
  if(!stage&&!drain&&(ready[1].revents&(POLLERR|POLLHUP|POLLNVAL))&&!(ready[1].revents&POLLIN))stop=1;
  int status;pid_t child;
  while((child=waitpid(-1,&status,WNOHANG))>0) {
   if(child==camera){
    camera=0;
    int cancelled=stage&&WIFSIGNALED(status)&&WTERMSIG(status)==SIGTERM;
    if(!cancelled&&(!WIFEXITED(status)||WEXITSTATUS(status))){failed=1;report(gui,EIO);}stop=1;
   }
   for(unsigned i=0;i<2;i++)if(child==supports[i]){supports[i]=0;if(!stage&&camera){failed=1;report(gui,EIO);stop=1;}}
  }
  if(!stage&&pending&&!stop&&now_ms()>=shot_deadline){failed=1;stop=1;}
  if(stop&&!stage) {
   if(pending) {                                 /* no outcome came from the producer: it ended, hung or broke off */
    struct fcam_message message={.magic=FCAM_MAGIC,.type=FCAM_SAVED,.sequence=pending,.status=camera?ETIMEDOUT:ECHILD};
    if(gone||send(gui,&message,sizeof message,MSG_NOSIGNAL|MSG_DONTWAIT)!=sizeof message)record(message.status);
    pending=0;
   }
   stage=1;deadline=now_ms()+STOP_WAIT;if(camera)kill(camera,SIGTERM);
  }
  if(stage&&!camera){for(unsigned i=0;i<2;i++)if(supports[i])kill(supports[i],SIGTERM);if(stage==1){stage=2;deadline=now_ms()+2000;}}
 }
 close(gui);close(pair[0]);close(signals);close(lock);return failed?1:0;
}
