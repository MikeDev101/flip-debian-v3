/* Bounded on-device native IPC acceptance; all images stay private in /run. */
#define _GNU_SOURCE
#define _FILE_OFFSET_BITS 64
#include "../build/tools/flip-camera-protocol.h"
#include <errno.h>
#include <dirent.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

static int send_command(int fd,unsigned type,unsigned sequence)
{
    struct fcam_message m={.magic=FCAM_MAGIC,.type=type,.sequence=sequence};
    return send(fd,&m,sizeof m,MSG_NOSIGNAL)==sizeof m?0:-1;
}
/* Signal the real producer under its real owner, retaining the support services
 * the HAL needs to open. The normal owner stop deferral must not mask this test. */
static int terminate_producer(pid_t owner)
{
    struct stat wanted;if(stat("/vendor/bin/wmt_loader",&wanted)){perror("camera IPC stat producer");return -1;}
    DIR *processes=opendir("/proc");if(!processes)return -1;
    struct dirent *entry;int result=-1;
    while((entry=readdir(processes))){
        if(!entry->d_name[0] || strspn(entry->d_name,"0123456789")!=strlen(entry->d_name))continue;
        char path[320],line[512],state;long parent=0;struct stat image;
        snprintf(path,sizeof path,"/proc/%s/exe",entry->d_name);
        if(stat(path,&image) || image.st_dev!=wanted.st_dev || image.st_ino!=wanted.st_ino)continue;
        snprintf(path,sizeof path,"/proc/%s/stat",entry->d_name);FILE *status=fopen(path,"r");
        if(!status)continue;
        char *read=fgets(line,sizeof line,status);fclose(status);
        char *end=read?strrchr(line,')'):NULL;
        if(end && sscanf(end+1," %c %ld",&state,&parent)==2 && parent==owner){
            result=kill((pid_t)strtol(entry->d_name,NULL,10),SIGTERM);break;
        }
    }
    closedir(processes);if(result)fprintf(stderr,"camera IPC could not signal owner's producer\n");return result;
}
int main(int argc,char **argv)
{
    const char *mode=argc>1?argv[1]:"capture";int pair[2],memory,result=1,status=0;
    if (socketpair(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC,0,pair)) return 2;
    memory=memfd_create("flip-camera-test",MFD_ALLOW_SEALING|MFD_CLOEXEC);
    if (memory<0 || ftruncate(memory,!strcmp(mode,"bad-memory")?FCAM_BYTES-4:FCAM_BYTES) ||
        fcntl(memory,F_ADD_SEALS,F_SEAL_GROW|F_SEAL_SHRINK|F_SEAL_SEAL|(!strcmp(mode,"readonly-memory")?F_SEAL_WRITE:0))) {perror("camera fixture memory");return 2;}
    /* Invalid buffers are tested before any mapping: this kernel also rejects
     * shared read mappings after F_SEAL_WRITE. No frame is valid in these cases. */
    int invalid_memory=!strcmp(mode,"bad-memory")||!strcmp(mode,"readonly-memory");
    unsigned char *pixels=invalid_memory?NULL:mmap(NULL,FCAM_BYTES,PROT_READ,MAP_SHARED,memory,0);
    unsigned char *copy=malloc(FCAM_BYTES);if (pixels==MAP_FAILED || !copy) {perror("camera fixture mapping");return 2;}
    mkdir("/run/flip-camera-ipc-test",0700);
    pid_t child=fork();if (child<0) return 2;
    if (!child) {
        prctl(PR_SET_PDEATHSIG,SIGKILL);if (getppid()==1) _exit(3);
        if (dup2(pair[1],20)<0 || dup2(memory,21)<0) _exit(3);
        close(pair[0]);close(pair[1]);close(memory);
        int log=open("/run/flip-camera-ipc-native.log",O_WRONLY|O_CREAT|O_TRUNC|O_CLOEXEC,0600);
        if (log>=0) {dup2(log,1);dup2(log,2);close(log);}
        setenv("FLIP_CAMERA_CONTROL_FD","20",1);setenv("FLIP_CAMERA_PIXELS_FD","21",1);
        setenv("FLIP_CAMERA_PHOTO_DIR","/run/flip-camera-ipc-test",1);
        setenv("FLIP_CAMERA_SESSION","1",1);setenv("FLIP_CAMERA_CONFIG","1",1);setenv("FLIP_CAMERA_BUFFERS","1",1);
        setenv("LD_PRELOAD","libpropshim.so:/apex/com.android.vndk.current/lib/libutils.so:/usr/local/lib/flip/libflip-camera-probe.so",1);
        setenv("LD_LIBRARY_PATH","/vendor/lib:/apex/com.android.vndk.current/lib:/system/lib",1);
        /* FLIP_CAMERA_USE_OWNER=PATH: the session owner under test (a build of flip-camera.c), run from tools/flip run's
         * temporary directory; nothing is installed for a test. */
        const char *owner=getenv("FLIP_CAMERA_USE_OWNER");
        if (owner) {execl(owner,"flip-camera","20","21",(char*)NULL);_exit(3);}
        execl("/vendor/bin/wmt_loader","wmt_loader",(char*)NULL);_exit(3);
    }
    close(pair[1]);close(memory);unsigned frames=0,preview=0,shots=0;int saved=0;
    for (;;) {
        if (!strcmp(mode,"cancel-start")) {result=send_command(pair[0],FCAM_CLOSE,0)?1:0;break;}
        struct pollfd descriptor={pair[0],POLLIN,0};
        int ready=poll(&descriptor,1,20000);if (ready<=0 || !(descriptor.revents&POLLIN)){fprintf(stderr,"camera IPC poll end ready=%d events=%d errno=%d\n",ready,descriptor.revents,errno);break;}
        struct fcam_message message;ssize_t n=recv(pair[0],&message,sizeof message,MSG_TRUNC);
        if (n!=sizeof message || message.magic!=FCAM_MAGIC){fprintf(stderr,"camera IPC bad/closed packet bytes=%ld\n",(long)n);break;}
        printf("camera IPC type %u sequence %u status %d\n",message.type,message.sequence,message.status);fflush(stdout);
        if (message.type==FCAM_READY) continue;
        if (message.type==FCAM_ERROR) {
            if (!strcmp(mode,"malformed") || (!strcmp(mode,"busy") && message.status==EBUSY) ||
                ((!strcmp(mode,"bad-memory") || !strcmp(mode,"readonly-memory")) && message.status==EINVAL)) result=0;
            break;
        }
        if (message.type==FCAM_SAVED) {
            if (message.status || !memchr(message.path,0,sizeof message.path)) break;
            struct stat photo;
            if (stat(message.path,&photo) || !S_ISREG(photo.st_mode) || photo.st_size<4 || (photo.st_mode&0777)!=0600) break;
            printf("camera IPC photo bytes %ld mode0600\n",(long)photo.st_size);saved++;
            if(!strcmp(mode,"pending-close") || !strcmp(mode,"pending-terminate") || !strcmp(mode,"producer-terminate")){result=0;break;}
            if (send_command(pair[0],FCAM_ACK,preview)) break;
            continue;
        }
        if (message.type!=FCAM_FRAME) break;
        if (!pixels) break;
        frames++;preview=message.sequence;
        if (frames==1) {
            memcpy(copy,pixels,FCAM_BYTES);struct timespec hold={0,200000000};nanosleep(&hold,NULL);
            if (memcmp(copy,pixels,FCAM_BYTES)) {puts("camera IPC rewrote an unacknowledged frame");break;}
            puts("camera IPC held frame stable before ACK");
            if (!strcmp(mode,"orphan")) {fflush(stdout);_exit(0);}
            if (!strcmp(mode,"concurrent")) {
                pid_t second=fork();if (second<0) break;
                if (!second) {execl("/proc/self/exe","verify-camera-ipc","busy",(char*)NULL);_exit(3);}
                int second_status;alarm(5);int waited=waitpid(second,&second_status,0);alarm(0);
                if (waited!=second || !WIFEXITED(second_status) || WEXITSTATUS(second_status)) break;
                result=send_command(pair[0],FCAM_CLOSE,0)?1:0;break;
            }
            if (!strcmp(mode,"disconnect")) {result=0;break;}
            if (!strcmp(mode,"terminate")) {kill(child,SIGTERM);result=0;break;}
            if (!strcmp(mode,"malformed")) {
                struct fcam_message bad={.magic=0};send(pair[0],&bad,sizeof bad,MSG_NOSIGNAL);continue;
            }
        }
        if (frames>=3 && saved==(int)shots && shots<(!strcmp(mode,"repeat")?3u:1u)) {
            fprintf(stderr,"camera IPC shutter mode=%s\n",mode);
            if(send_command(pair[0],FCAM_SHUTTER,++shots)){perror("camera IPC shutter send");break;}
            if(!strcmp(mode,"pending-close") && send_command(pair[0],FCAM_CLOSE,0))break;
            if(!strcmp(mode,"pending-terminate") || !strcmp(mode,"producer-terminate")){
                struct timespec delay={0,100000000};nanosleep(&delay,NULL);
                if(!strcmp(mode,"producer-terminate")){if(terminate_producer(child))break;}else kill(child,SIGTERM);
            }
            continue;
        }
        if (frames>=4 && saved==(!strcmp(mode,"repeat")?3:1)) {result=send_command(pair[0],FCAM_CLOSE,0)?1:0;break;}
        if (send_command(pair[0],FCAM_ACK,preview)) break;
    }
    close(pair[0]);if(pixels)munmap(pixels,FCAM_BYTES);free(copy);
    if (result) kill(child,SIGTERM);
    alarm(12);if (waitpid(child,&status,0)<0) result=1;alarm(0);
    printf("camera IPC child exit %d signal %d frames %u saved %d\n",WIFEXITED(status)?WEXITSTATUS(status):-1,WIFSIGNALED(status)?WTERMSIG(status):0,frames,saved);
    if (WIFEXITED(status) && WEXITSTATUS(status)==0 && !result) return 0;
    if (!strcmp(mode,"malformed") && WIFEXITED(status) &&
        WEXITSTATUS(status)==(getenv("FLIP_CAMERA_USE_OWNER")?1:10) && !result) return 0;
    if (!strcmp(mode,"busy") && WIFEXITED(status) && WEXITSTATUS(status)==1 && !result) return 0;
    if ((!strcmp(mode,"bad-memory") || !strcmp(mode,"readonly-memory")) && WIFEXITED(status) && WEXITSTATUS(status)==1 && !result) return 0;
    return 1;
}
