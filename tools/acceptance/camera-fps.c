/* Bounded preview timing only: no shutter, image read, file or audible output. */
#define _GNU_SOURCE
#include "../../build/tools/flip-camera-protocol.h"
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
static long long ms(void){struct timespec t;clock_gettime(CLOCK_MONOTONIC,&t);return t.tv_sec*1000LL+t.tv_nsec/1000000;}
static int send_message(int fd,unsigned type,unsigned sequence){struct fcam_message m={.magic=FCAM_MAGIC,.type=type,.sequence=sequence};return send(fd,&m,sizeof m,MSG_NOSIGNAL|MSG_DONTWAIT)==sizeof m?0:-1;}
static int compare(const void *a,const void *b){long long x=*(const long long *)a,y=*(const long long *)b;return(x>y)-(x<y);}
int main(int argc,char **argv){
 char *end;long seconds=argc==2?strtol(argv[1],&end,10):6;
 if(argc>2 || (argc==2 && (!argv[1][0] || *end)) || seconds<1 || seconds>20)return 2;
 int pair[2],memory=memfd_create("camera-fps",MFD_CLOEXEC|MFD_ALLOW_SEALING);
 if(memory<0 || socketpair(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC,0,pair) || ftruncate(memory,FCAM_BYTES) || fcntl(memory,F_ADD_SEALS,F_SEAL_GROW|F_SEAL_SHRINK|F_SEAL_SEAL))return 2;
 long long started=ms();pid_t child=fork();if(child<0)return 2;
 if(!child){
  prctl(PR_SET_PDEATHSIG,SIGTERM);if(getppid()==1)_exit(2);
  int control=fcntl(pair[1],F_DUPFD_CLOEXEC,20),pixels=fcntl(memory,F_DUPFD_CLOEXEC,20);
  if(control<0 || pixels<0)_exit(2);
  close(pair[0]);close(pair[1]);close(memory);
  if(dup2(control,3)<0 || dup2(pixels,4)<0)_exit(2);
  close(control);close(pixels);
  int null=open("/dev/null",O_RDWR);if(null>=0){dup2(null,0);dup2(null,1);dup2(null,2);if(null>4)close(null);}
  const char *owner=getenv("CAMERA_FPS_OWNER");if(!owner)owner="/usr/local/sbin/flip-camera";
  execl(owner,"flip-camera","3","4",(char *)NULL);_exit(127);
 }
 close(pair[1]);close(memory);unsigned frames=0,used=0;long long first=0,last=0,intervals[2048];int failed=0;
 while(ms()-started<20000+seconds*1000){
  struct pollfd p={pair[0],POLLIN,0};int ready=poll(&p,1,1000);if(ready<0 && errno==EINTR)continue;
  if(ready<0 || (p.revents&(POLLERR|POLLHUP|POLLNVAL))){failed=1;break;}if(!ready)continue;
  struct fcam_message m;ssize_t n=recv(pair[0],&m,sizeof m,MSG_TRUNC);
  if(n!=sizeof m || m.magic!=FCAM_MAGIC || (m.type!=FCAM_READY && m.type!=FCAM_FRAME)){failed=1;break;}
  if(m.type==FCAM_READY)continue;
  long long now=ms();if(!first)first=now;else if(used<2048)intervals[used++]=now-last;last=now;frames++;
  if(send_message(pair[0],FCAM_ACK,m.sequence)){failed=1;break;}
  if(now-first>=seconds*1000)break;
 }
 if(send_message(pair[0],FCAM_CLOSE,0))failed=1;
 close(pair[0]);
 int status=0,stopped=0;long long until=ms()+9000;
 while(ms()<until){if(waitpid(child,&status,WNOHANG)==child){stopped=1;break;}usleep(10000);}
 if(!stopped){kill(child,SIGKILL);until=ms()+2000;while(ms()<until){if(waitpid(child,&status,WNOHANG)==child){stopped=1;break;}usleep(10000);}failed=1;}
 if(!stopped || !WIFEXITED(status) || WEXITSTATUS(status) || frames<2 || !used)failed=1;
 qsort(intervals,used,sizeof *intervals,compare);
 printf("{\"frames\":%u,\"first_frame_ms\":%lld,\"interval_median_ms\":%lld,\"interval_p95_ms\":%lld,\"fps\":%.3f,\"child_stopped\":%s,\"passed\":%s}\n",frames,first?first-started:-1,used?intervals[used/2]:0,used?intervals[(used-1)*95/100]:0,last>first?(frames-1)*1000.0/(last-first):0,stopped?"true":"false",failed?"false":"true");
 return failed?1:0;
}
