#define _GNU_SOURCE
#include "cal_store.h"
#include "../../platform/atomic-file/flip_write_file.h"
#include <dirent.h>
#include <stdlib.h>

static int fail(int error){errno=error;return -1;}
static int path_for(const char *root,const char *uid,char path[PATH_MAX])
{
    if(!root||!uid||!*uid||strlen(uid)>=CAL_UID)return fail(EINVAL);
    size_t n=strlen(root);if(n+1+strlen(uid)*2+5>=PATH_MAX)return fail(ENAMETOOLONG);
    strcpy(path,root);path[n++]='/';static const char hex[]="0123456789abcdef";
    for(const unsigned char *p=(const unsigned char *)uid;*p;p++){path[n++]=hex[*p>>4];path[n++]=hex[*p&15];}
    strcpy(path+n,".ics");return 0;
}
static bool root_named(int fd,const char *root)
{
    struct stat opened,named;
    if(fstat(fd,&opened)||lstat(root,&named))return false;
    if(!S_ISDIR(named.st_mode)||opened.st_dev!=named.st_dev||opened.st_ino!=named.st_ino){errno=ESTALE;return false;}
    return true;
}
static int root_open(const char *root,bool create)
{
    if(!root||!*root||root[strlen(root)-1]=='/')return fail(EINVAL);
    if(create && mkdir(root,0700) && errno!=EEXIST)return -1;
    int fd=open(root,O_RDONLY|O_DIRECTORY|O_CLOEXEC|O_NOFOLLOW);
    if(fd<0)return -1;
    struct stat st;
    if(fstat(fd,&st)||!root_named(fd,root)){int error=errno;close(fd);return fail(error);}
    if(st.st_uid!=geteuid()||(st.st_mode&0777)!=0700){close(fd);return fail(EACCES);}
    return fd;
}
static int read_file(int dfd,const char *name,struct cal_series *out)
{
    int fd=openat(dfd,name,O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);if(fd<0)return -1;
    struct stat st;int result=-1;char *bytes=NULL;
    if(fstat(fd,&st))goto done;
    if(!S_ISREG(st.st_mode)||st.st_uid!=geteuid()||(st.st_mode&0777)!=0600||st.st_size<=0||st.st_size>CAL_ICS_MAX){errno=EINVAL;goto done;}
    bytes=malloc((size_t)st.st_size);if(!bytes)goto done;
    size_t got=0;while(got<(size_t)st.st_size){
        ssize_t n=read(fd,bytes+got,(size_t)st.st_size-got);
        if(n<0){if(errno==EINTR)continue;goto done;}
        if(!n){errno=EIO;goto done;}got+=(size_t)n;
    }
    result=cal_parse(out,bytes,got);
done:{int error=errno;free(bytes);close(fd);errno=error;return result;}
}
static int owner_lock(int dfd)
{
    int fd=openat(dfd,".calendar.lock",O_RDWR|O_CREAT|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK,0600);
    if(fd<0)return -1;
    struct stat st;
    if(fstat(fd,&st)||!S_ISREG(st.st_mode)||st.st_uid!=geteuid()){close(fd);return fail(EACCES);}
    for(unsigned tries=0;flock(fd,LOCK_EX|LOCK_NB);tries++){
        if((errno!=EINTR&&errno!=EWOULDBLOCK)||tries>=200){int e=errno;close(fd);return fail(e==EWOULDBLOCK?EBUSY:e);}
        struct timespec pause={0,10000000};nanosleep(&pause,NULL);
    }return fd;
}
int cal_store_read(const char *root,const char *uid,struct cal_series *out)
{
    if(!out)return fail(EINVAL);
    char path[PATH_MAX];if(path_for(root,uid,path))return -1;
    int dfd=root_open(root,false);if(dfd<0)return -1;
    struct cal_series *s=malloc(sizeof *s);if(!s){close(dfd);return -1;}
    int result=read_file(dfd,strrchr(path,'/')+1,s);
    if(!result && strcmp(uid,s->event.uid))result=fail(EINVAL);
    if(!result)*out=*s;
    int error=errno;free(s);close(dfd);errno=error;return result;
}
static int scan_files(int dfd,cal_store_visit visit,void *context,unsigned *skipped)
{
    int copy=openat(dfd,".",O_RDONLY|O_DIRECTORY|O_CLOEXEC);if(copy<0)return -1;DIR *dir=fdopendir(copy);if(!dir){close(copy);return -1;}
    struct cal_series *s=malloc(sizeof *s);if(!s){closedir(dir);return -1;}
    unsigned count=0,broken=0;int result=0;struct dirent *entry;
    errno=0;
    while((entry=readdir(dir))){
        const char *name=entry->d_name;size_t n=strlen(name);if(n<5||strcmp(name+n-4,".ics"))continue;
        if(++count>CAL_MAX_SERIES){result=fail(E2BIG);break;}
        if(read_file(dfd,name,s)){
            int error=errno;
            /* One invalid/unreadable entry is kept and counted. Allocation, descriptor
             * exhaustion and real I/O errors must fail the whole scan, never hide data. */
            if(!cal_series_error_local(error)&&error!=EACCES&&error!=EPERM&&error!=ELOOP&&error!=ENXIO){result=-1;break;}
            broken++;errno=0;continue;
        }
        char expected[PATH_MAX];
        if(path_for(".",s->event.uid,expected)||strcmp(expected+2,name)){broken++;errno=0;continue;}
        if(visit && (result=visit(s,context)))break;
        errno=0;
    }
    if(!result && errno)result=-1;
    int error=errno;free(s);closedir(dir);if(skipped)*skipped=broken;errno=error;return result;
}
int cal_store_scan(const char *root,cal_store_visit visit,void *context,unsigned *skipped)
{
    if(skipped)*skipped=0;
    int fd=root_open(root,false);
    if(fd<0)return errno==ENOENT?0:-1;
    int result=scan_files(fd,visit,context,skipped),error=errno;close(fd);errno=error;return result;
}
int cal_store_save(const char *root,struct cal_series *s,int64_t expected)
{
    if(cal_validate(s)||expected < -1 || expected>1000000000)return fail(EINVAL);
    if(expected==1000000000)return fail(EOVERFLOW);
    char path[PATH_MAX];if(path_for(root,s->event.uid,path))return -1;
    int dfd=root_open(root,true);if(dfd<0)return -1;
    int lock=owner_lock(dfd);if(lock<0){close(dfd);return -1;}
    struct cal_series *old=malloc(sizeof *old);int result=-1;char *bytes=NULL;
    if(!old)goto done;
    if(!read_file(dfd,strrchr(path,'/')+1,old)){
        if(expected<0){errno=EEXIST;goto done;}
        if(old->event.sequence!=(unsigned)expected){errno=ESTALE;goto done;}
    }else if(errno!=ENOENT || expected>=0){if(errno==ENOENT)errno=ESTALE;goto done;}
    else{
        /* A successful scan enforces max existing count but leaves exactly2000 inadmissible for one more. */
        int copy=openat(dfd,".",O_RDONLY|O_DIRECTORY|O_CLOEXEC);if(copy<0)goto done;DIR *dir=fdopendir(copy);if(!dir){close(copy);goto done;}
        unsigned count=0;struct dirent *entry;errno=0;
        while((entry=readdir(dir))){size_t n=strlen(entry->d_name);if(n>=4&&!strcmp(entry->d_name+n-4,".ics"))count++;}
        int scan_error=errno;closedir(dir);if(scan_error){errno=scan_error;goto done;}
        if(count>=CAL_MAX_SERIES){errno=ENOSPC;goto done;}
    }
    *old=*s;old->event.sequence=expected<0?0:(unsigned)expected+1;
    old->event.modified=(int64_t)time(NULL);
    if(!old->event.stamp)old->event.stamp=old->event.modified;
    for(unsigned i=0;i<old->noverrides;i++)old->overrides[i].event.sequence=old->event.sequence;
    int size=cal_format(old,NULL,0);if(size<0)goto done;
    bytes=malloc((size_t)size+1);if(!bytes)goto done;
    if(cal_format(old,bytes,(size_t)size+1)<0)goto done;
    if(!root_named(dfd,root))goto done;
    char anchored[PATH_MAX];
    if(snprintf(anchored,sizeof anchored,"/proc/self/fd/%d/%s",dfd,strrchr(path,'/')+1)>=(int)sizeof anchored){errno=ENAMETOOLONG;goto done;}
    result=flip_write_file(anchored,bytes,(size_t)size,0600);
    if(result>=0){
        *s=*old;
        if(!root_named(dfd,root))result=1;
    }
done:{int error=errno;free(bytes);free(old);close(lock);close(dfd);errno=error;return result;}
}
int cal_store_delete(const char *root,const char *uid,unsigned expected)
{
    char path[PATH_MAX];if(path_for(root,uid,path))return -1;
    int dfd=root_open(root,false);if(dfd<0)return -1;
    int lock=owner_lock(dfd);if(lock<0){close(dfd);return -1;}
    struct cal_series *s=malloc(sizeof *s);int result=-1;
    if(!s)goto done;
    if(read_file(dfd,strrchr(path,'/')+1,s))goto done;
    if(strcmp(s->event.uid,uid)||s->event.sequence!=expected){errno=ESTALE;goto done;}
    if(!root_named(dfd,root))goto done;
    if(unlinkat(dfd,strrchr(path,'/')+1,0))goto done;
    result=0;while(fsync(dfd))if(errno!=EINTR){result=1;break;}
    if(!root_named(dfd,root))result=1;
done:{int error=errno;free(s);close(lock);close(dfd);errno=error;return result;}
}
