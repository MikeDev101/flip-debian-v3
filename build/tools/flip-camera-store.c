#define _GNU_SOURCE
#include "flip-person.h"
#include "flip-camera-store.h"
#include "../../tools/platform/atomic-file/flip_sweep.h"
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/random.h>
#include <sys/syscall.h>
#include <unistd.h>

/* A save cut short (a power cut, a crash) leaves its hidden ".camera-PID-NONCE.tmp", a whole photo never shown
 *: the next photo saved sweeps those over a minute old (flip_sweep.h). */
static bool camera_leftover(const char *name,void *unused)
{
    (void)unused;size_t n=strlen(name);
    return !strncmp(name,".camera-",8) && n>12 && !strcmp(name+n-4,".tmp");
}

int fcam_store_jpeg(const char *path,const void *bytes,size_t size)
{
    const uint8_t *data=bytes;
    if (!path || path[0]!='/' || strlen(path)>4095 || !data || size<4 || size>16*1024*1024 ||
        data[0]!=255 || data[1]!=216 || data[size-2]!=255 || data[size-1]!=217) {errno=EINVAL;return -1;}
    char *parent=strdup(path);if (!parent) return -1;
    char *slash=strrchr(parent,'/');char *name=slash+1;
    if (!*name || strlen(name)>128 || strspn(name,"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.- ")!=strlen(name) ||
        name[0]=='.') {free(parent);errno=EINVAL;return -1;}
    /* Keep basename separately when the directory is '/'. */
    char filename[129];snprintf(filename,sizeof filename,"%s",name);
    if (slash==parent) slash[1]=0;else *slash=0;
    int directory=open(parent,O_RDONLY|O_DIRECTORY|O_CLOEXEC|O_NOFOLLOW);free(parent);
    if (directory<0) return -1;
    uint64_t nonce;ssize_t random_bytes;
    do {random_bytes=getrandom(&nonce,sizeof nonce,0);} while (random_bytes<0 && errno==EINTR);
    if (random_bytes!=sizeof nonce) {int error=random_bytes<0?errno:EIO;close(directory);errno=error;return -1;}
    char temporary[80];snprintf(temporary,sizeof temporary,".camera-%ld-%016llx.tmp",(long)getpid(),(unsigned long long)nonce);
    int fd=openat(directory,temporary,O_CREAT|O_EXCL|O_WRONLY|O_CLOEXEC|O_NOFOLLOW,0600);
    if (fd<0) {int error=errno;close(directory);errno=error;return -1;}
    int result=-1,error=0;size_t written=0;
    /* the photo is the person's (privileges.md, The GUI): flip-ui's whenever the camera runs as root */
    if (geteuid()==0 && fchown(fd,FLIP_PERSON_UID,FLIP_PERSON_GID)) {error=errno;goto finished;}
    while (written<size) {
        ssize_t n=write(fd,data+written,size-written);
        if (n<0 && errno==EINTR) continue;
        if (n<=0) {error=n<0?errno:EIO;goto finished;}
        written+=(size_t)n;
    }
    if (fsync(fd)) {error=errno;goto finished;}
    if (close(fd)) {fd=-1;error=errno;goto finished;}fd=-1;
    if (syscall(SYS_renameat2,directory,temporary,directory,filename,1u)) {error=errno;goto finished;}
    result=0;
    flip_sweep_stale(directory,camera_leftover,NULL,60);
    if (fsync(directory)) {error=errno;result=1;}
finished:
    if (fd>=0) close(fd);
    if (result<0) unlinkat(directory,temporary,0);
    close(directory);if (error) errno=error;return result;
}
