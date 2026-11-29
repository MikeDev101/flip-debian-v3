/* Small native owner for IMS children. Inotify + SIGCHLD; no idle polling. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/inotify.h>
#include <sys/prctl.h>
#include <sys/signalfd.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

static long long now_ms(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC,&t);return t.tv_sec*1000LL+t.tv_nsec/1000000; }
/* What a reaction depends on in the property file: the carrier's five IMS switches and the modem's VoLTE status.
 * The vendor RIL writes other things there, the signal strength for one, every few seconds while reporting is on;
 * a helper for each of those ran a shell script around the clock on a charger (8 in 40 s). */
enum { CONFIG_KEYS=5, WATCHED=6 };
static const char *const keys[WATCHED]={"persist.vendor.mtk.volte.enable","persist.vendor.mtk.vilte.enable",
    "persist.vendor.mtk.wfc.enable","persist.vendor.mtk.viwifi.enable","persist.vendor.ims_support",
    "vendor.volte_md_status"};
struct relevant { char value[WATCHED][64]; };
/* The last value of each watched key, as the property shim reads the file (a later line wins). 0: unreadable. */
static int relevant_read(const char *path, struct relevant *seen)
{
    memset(seen,0,sizeof *seen);
    FILE *f=fopen(path,"r");if(!f)return 0;
    char line[512];
    while(fgets(line,sizeof line,f))for(unsigned i=0;i<WATCHED;i++){
        size_t n=strlen(keys[i]);
        if(strncmp(line,keys[i],n)||line[n]!='=')continue;
        line[strcspn(line,"\r\n")]=0;
        snprintf(seen->value[i],sizeof seen->value[i],"%s",line+n+1);
    }
    int failed=ferror(f);fclose(f);
    return !failed;
}
static void config_file(const char *path, int *flags)
{
    FILE *f=fopen(path,"r");if(!f)return;
    char line[512];
    while(fgets(line,sizeof line,f))for(unsigned i=0;i<CONFIG_KEYS;i++){
        size_t n=strlen(keys[i]);
        if(!strncmp(line,keys[i],n)&&line[n]=='='){
            char *value=line+n+1;char *end;long bits=strtol(value,&end,10);
            if(end!=value)flags[i]=(bits&1)!=0;
            else if(!strncmp(value,"true",4))flags[i]=1;
            else if(!strncmp(value,"false",5))flags[i]=0;
        }
    }
    fclose(f);
}
static void configure_child(const char *properties)
{
    int flags[]={1,0,0,0,1};
    config_file("/etc/android-props.defaults",flags);
    config_file("/etc/flip/carrier-pack.props",flags);
    config_file(properties,flags);
    // Advertise only implemented capabilities; retain the carrier values for
    // VoLTE/SMS/emergency IMS. Video and WFC need their actual peers first.
    if(access("/etc/flip/enable-vilte",F_OK))flags[1]=0;
    if(access("/etc/flip/enable-wfc",F_OK))flags[2]=0;
    if(access("/etc/flip/enable-viwifi",F_OK))flags[3]=0;
    char value[32];snprintf(value,sizeof value,"%d,%d,%d,%d,%d,%d",flags[0],flags[1],flags[2],flags[3],flags[4],flags[4]);
    setenv("FLIP_IMS_AUTOCFG",value,1);
}
static pid_t react(const char *script, const char *properties, int fallback, const sigset_t *signals)
{
    pid_t pid=fork();
    if (pid==0) {
        setpgid(0,0); sigprocmask(SIG_UNBLOCK,signals,NULL);
        configure_child(properties);
        setenv("FLIP_IMS_FALLBACK_EXPIRED",fallback?"1":"0",1);
        execl(script,script,"_react",(char*)NULL);_exit(127);
    }
    return pid;
}
static int tracked_child(const char *state, pid_t pid)
{
    static const char *names[]={"volte_md_status","volte_imsm_93","volte_stack","volte_ua","volte_imcb"};
    char path[PATH_MAX];
    for(unsigned i=0;i<5;i++){
        if(snprintf(path,sizeof path,"%s/%s.pid",state,names[i])>=(int)sizeof path)continue;
        FILE *f=fopen(path,"r");if(!f)continue;
        long recorded=0;int ok=fscanf(f,"%ld",&recorded)==1;fclose(f);
        if(ok&&recorded==pid)return 1;
    }
    return 0;
}
int main(int argc,char **argv)
{
    if(argc!=4){fprintf(stderr,"usage: flip-ims-watch PROPS STATE SCRIPT\n");return 2;}
    char directory[PATH_MAX],name[NAME_MAX+1],path[PATH_MAX];
    if(strlen(argv[1])>=sizeof directory)return 2;
    strcpy(directory,argv[1]);char *slash=strrchr(directory,'/');
    if(!slash||strlen(slash+1)>NAME_MAX)return 2;
    strcpy(name,slash+1);if(slash==directory)slash[1]=0;else *slash=0;
    if(snprintf(path,sizeof path,"%s/supervisor.lock",argv[2])>=(int)sizeof path)return 2;
    int lock=open(path,O_CREAT|O_RDWR|O_CLOEXEC,0600);
    if(lock<0||flock(lock,LOCK_EX|LOCK_NB))return 1;
    if(prctl(PR_SET_CHILD_SUBREAPER,1))return 1;
    prctl(PR_SET_NAME,"flip-ims-watch",0,0,0);
    sigset_t signals;sigemptyset(&signals);sigaddset(&signals,SIGCHLD);
    sigaddset(&signals,SIGTERM);sigaddset(&signals,SIGINT);sigaddset(&signals,SIGHUP);
    if(sigprocmask(SIG_BLOCK,&signals,NULL))return 1;
    int notifications=inotify_init1(IN_NONBLOCK|IN_CLOEXEC);
    int signal_fd=signalfd(-1,&signals,SFD_NONBLOCK|SFD_CLOEXEC);
    if(notifications<0||signal_fd<0)return 1;
    uint32_t file_mask=IN_CLOSE_WRITE|IN_ATTRIB|IN_DELETE_SELF|IN_MOVE_SELF;
    int property_watch=inotify_add_watch(notifications,argv[1],file_mask),directory_watch=-1;
    if(property_watch<0)directory_watch=inotify_add_watch(notifications,directory,IN_CLOSE_WRITE|IN_MOVED_TO|IN_CREATE);
    if(property_watch<0&&directory_watch<0)return 1;
    if(snprintf(path,sizeof path,"%s/supervisor.pid",argv[2])>=(int)sizeof path)return 2;
    FILE *pidfile=fopen(path,"w");if(!pidfile)return 1;
    fprintf(pidfile,"%ld\n",(long)getpid());fclose(pidfile);
    const char *setting=getenv("FLIP_IMS_READY_FALLBACK");int seconds=setting?atoi(setting):15;
    if(seconds<1)seconds=1;
    if(seconds>120)seconds=120;
    long long fallback_at=now_ms()+seconds*1000LL,retry_at=0,last_crash=0;
    int fallback=0,pending=1,backoff=1000,crash_backoff=1000,stopping=0,reload=0;
    struct relevant reacted;int reacted_known=0;          /* what the last helper was started for */
    pid_t helper=0;
    while(!stopping){
        if(reload&&!helper){execv(argv[0],argv);perror("IMS supervisor reload");reload=0;}
        long long now=now_ms();
        if(!fallback&&now>=fallback_at){fallback=1;pending=1;}
        if(pending&&!helper&&now>=retry_at){
            reacted_known=relevant_read(argv[1],&reacted);
            helper=react(argv[3],argv[1],fallback,&signals);pending=0;
            if(helper<0){helper=0;pending=1;retry_at=now+backoff;}
        }
        int timeout=-1;
        if(!fallback)timeout=(int)(fallback_at-now);
        if(pending&&!helper){int delay=retry_at>now?(int)(retry_at-now):0;if(timeout<0||delay<timeout)timeout=delay;}
        if(timeout<0&&timeout!=-1)timeout=0;
        struct pollfd fds[]={{notifications,POLLIN,0},{signal_fd,POLLIN,0}};
        int result=poll(fds,2,timeout);
        if(result<0){if(errno==EINTR)continue;break;}
        if(fds[0].revents&POLLIN){
            union {char bytes[8192];struct inotify_event alignment;} buffer;
            ssize_t n;
            while((n=read(notifications,buffer.bytes,sizeof buffer.bytes))>0){
                for(size_t offset=0;offset<(size_t)n;){
                    struct inotify_event *event=(void*)(buffer.bytes+offset);
                    if(event->mask&IN_Q_OVERFLOW)pending=1;
                    if(event->wd==property_watch || (event->wd==directory_watch&&event->len&&!strcmp(event->name,name))){
                        struct relevant seen;             /* only a change of what a reaction depends on starts one */
                        if(!reacted_known||!relevant_read(argv[1],&seen)||memcmp(&seen,&reacted,sizeof seen))pending=1;
                        if(event->mask&(IN_ATTRIB|IN_DELETE_SELF|IN_MOVE_SELF|IN_IGNORED|IN_CREATE|IN_MOVED_TO)){
                            int next=inotify_add_watch(notifications,argv[1],file_mask);
                            if(next>=0){
                                if(property_watch>=0&&property_watch!=next)inotify_rm_watch(notifications,property_watch);
                                property_watch=next;
                                if(directory_watch>=0){inotify_rm_watch(notifications,directory_watch);directory_watch=-1;}
                            }else{
                                property_watch=-1;
                                if(directory_watch<0)directory_watch=inotify_add_watch(notifications,directory,IN_CLOSE_WRITE|IN_MOVED_TO|IN_CREATE);
                            }
                        }
                    }
                    offset+=sizeof *event+event->len;
                }
            }
        }
        if(fds[1].revents&POLLIN){
            struct signalfd_siginfo event;
            while(read(signal_fd,&event,sizeof event)==sizeof event){
                if(event.ssi_signo==SIGTERM||event.ssi_signo==SIGINT)stopping=1;
                if(event.ssi_signo==SIGHUP)reload=1;
            }
            int status;pid_t child;
            while((child=waitpid(-1,&status,WNOHANG))>0){
                if(child==helper){
                    helper=0;
                    if(!WIFEXITED(status)||WEXITSTATUS(status)){pending=1;retry_at=now_ms()+backoff;if(backoff<60000)backoff*=2;if(backoff>60000)backoff=60000;}
                    else backoff=1000;
                }else if(tracked_child(argv[2],child)&&!(WIFSIGNALED(status)&&WTERMSIG(status)==SIGTERM)){
                    long long crash=now_ms();
                    if(crash-last_crash>60000)crash_backoff=1000;
                    pending=1;retry_at=crash+crash_backoff;last_crash=crash;
                    if(crash_backoff<60000)crash_backoff*=2;
                    if(crash_backoff>60000)crash_backoff=60000;
                }
            }
        }
    }
    if(helper>1){kill(-helper,SIGTERM);kill(helper,SIGTERM);}
    unlink(path);close(notifications);close(signal_fd);close(lock);return 0;
}
