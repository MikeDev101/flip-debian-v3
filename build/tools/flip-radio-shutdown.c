/* Bounded one-shot shutdown client; no resident interpreter at power-off. */
#define _GNU_SOURCE
#include <errno.h>
#include "flip-run-file.h"
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#ifndef FLIP_SHUTDOWN_CLIENT_MS
#define FLIP_SHUTDOWN_CLIENT_MS 12500
#endif
#ifndef FLIP_SHUTDOWN_AUDIO_HELPER
#define FLIP_SHUTDOWN_AUDIO_HELPER "/usr/local/sbin/flip-audio-native"
#endif
#ifndef FLIP_SHUTDOWN_AUDIO_MS
#define FLIP_SHUTDOWN_AUDIO_MS 8000
#endif
#ifndef FLIP_SHUTDOWN_POWER_HELPER
#define FLIP_SHUTDOWN_POWER_HELPER "/usr/lib/flip/flip-power-record"
#endif
#ifndef FLIP_SHUTDOWN_POWER_MS
#define FLIP_SHUTDOWN_POWER_MS 1000
#endif
static long long now_ms(void){struct timespec t;clock_gettime(CLOCK_MONOTONIC,&t);return t.tv_sec*1000LL+t.tv_nsec/1000000;}

static void bounded_helper(const char *path,const char *first,const char *second,int limit,const char *label)
{
    if (access(path, X_OK)) return;
    pid_t child = fork();
    if (!child) {
        setpgid(0, 0);
        int null = open("/dev/null", O_RDWR);
        if (null >= 0) {
            dup2(null, STDIN_FILENO); dup2(null, STDOUT_FILENO); dup2(null, STDERR_FILENO);
            if (null > STDERR_FILENO) close(null);
        }
        execl(path,path,first,second,(char *)NULL);
        _exit(127);
    }
    if (child < 0) return;
    setpgid(child, child);
    long long deadline = now_ms() + limit;
    int status;
    while (now_ms() < deadline) {
        pid_t done = waitpid(child, &status, WNOHANG);
        if (done == child) {
            printf("%s %s\n",label,WIFEXITED(status) && !WEXITSTATUS(status) ? "ready":"unavailable");
            return;
        }
        if (done < 0 && errno != EINTR) return;
        poll(NULL, 0, 20);
    }
    kill(-child, SIGKILL);
    // An optional helper must never prevent the bounded radio fallback.
    deadline = now_ms() + 100;
    while (now_ms() < deadline) {
        pid_t done = waitpid(child, NULL, WNOHANG);
        if (done == child || (done < 0 && errno != EINTR)) break;
        poll(NULL, 0, 10);
    }
    printf("%s timed out\n",label);
}
static void record_stop(void)
{
    /* rc exports the actual target as 'runlevel'; init supplies RUNLEVEL.
     * A diagnostic/manual modem stop must not look like an OS shutdown. */
    const char *level=getenv("runlevel");
    if(!level || !*level)level=getenv("RUNLEVEL");
    if(!level || strlen(level)!=1 || !strchr("016",level[0]))return;
    bounded_helper(FLIP_SHUTDOWN_POWER_HELPER,"--stop",level,FLIP_SHUTDOWN_POWER_MS,"shutdown provenance");
}
static int command(const char *path,const char *text,long long end)
{
    int fd=socket(AF_UNIX,SOCK_STREAM|SOCK_CLOEXEC|SOCK_NONBLOCK,0);if(fd<0)return 1;
    struct sockaddr_un address={.sun_family=AF_UNIX};
    if(strlen(path)>=sizeof address.sun_path){close(fd);return 1;}
    strcpy(address.sun_path,path);
    if(connect(fd,(void*)&address,sizeof address)&&errno!=EINPROGRESS){close(fd);return 1;}
    char input[256];size_t used=0,sent=0,length=strlen(text);
    while(now_ms()<end){
        struct pollfd p={fd,sent<length?POLLOUT:POLLIN,0};
        int remaining=(int)(end-now_ms());if(remaining<0)break;
        if(poll(&p,1,remaining)<0){if(errno==EINTR)continue;break;}
        if(sent<length&&(p.revents&POLLOUT)){
            ssize_t n=send(fd,text+sent,length-sent,MSG_NOSIGNAL);
            if(n>0)sent+=(size_t)n;
            else if(n<0&&errno!=EAGAIN)break;
            if(sent==length)shutdown(fd,SHUT_WR);
        }else if(p.revents&(POLLIN|POLLHUP)){
            ssize_t n=read(fd,input+used,sizeof input-1-used);
            if(n>0){
                used+=(size_t)n;input[used]=0;
                if(!strncmp(input,"ERROR ",6)||strstr(input,"\nERROR "))break;
                if(!strcmp(input,"OK\n")||(used>=4&&!strcmp(input+used-4,"\nOK\n"))){close(fd);return 0;}
            }
            else if(!n||(n<0&&errno!=EAGAIN))break;
            if(used==sizeof input-1)break;
        }
        if(p.revents&(POLLERR|POLLNVAL))break;
    }
    close(fd);return 1;
}
int main(int argc,char **argv)
{
    if(argc!=1) {
        const char *usage="usage: flip-radio-shutdown\n";
        int help=argc==2 && !strcmp(argv[1],"--help");
        fputs(usage,help?stdout:stderr);return help?0:2;
    }
    const char *path=getenv("FLIP_MODEM_SOCK");if(!path)path="/run/flip-modem.sock";
    const char *marker=getenv("FLIP_RADIO_SHUTDOWN_MARKER");if(!marker)marker="/run/flip-radio-shutdown";
    int flag=flip_run_open(marker,O_WRONLY,0600);if(flag>=0)close(flag);   /* root's, never through a link */
    /* Mark the planned stop before optional work, so the owner cannot mistake
     * a concurrent modem exit for a crash. Existing init dependencies keep
     * this service ahead of sendsigs, vendor services and filesystem teardown. */
    record_stop();
    if(access(path,F_OK)&&errno==ENOENT){puts("radio already stopped");return 0;}
    // The modem needs SpeechDriverNormal's0x2f78 EPOF acknowledgement.
    bounded_helper(FLIP_SHUTDOWN_AUDIO_HELPER,"idle",NULL,FLIP_SHUTDOWN_AUDIO_MS,"audio shutdown peer");
    int result=command(path,"AT+FLIPSHUTDOWN\n",now_ms()+FLIP_SHUTDOWN_CLIENT_MS);
    puts(result?"radio shutdown incomplete":"radio shutdown complete");return result;
}
