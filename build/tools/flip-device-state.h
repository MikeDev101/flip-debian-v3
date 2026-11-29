/* Small event inputs shared by the GUI, battery guard and native RIL. */
#ifndef FLIP_DEVICE_STATE_H
#define FLIP_DEVICE_STATE_H
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static inline const char *flip_device_directory(void)
{
    const char *path=getenv("FLIP_DEVICE_DIR");return path ? path : "/run/flip-device";
}
/* KEY holds one decimal number and a newline: 0/1 for a flag, or a value (a callback mode's end, in seconds). */
static inline int flip_device_publish_number(const char *key,long long value)
{
    char path[512],temporary[512];const char *directory=flip_device_directory();
    if (snprintf(path,sizeof path,"%s/%s",directory,key)>=(int)sizeof path ||
        snprintf(temporary,sizeof temporary,"%s/.state-XXXXXX",directory)>=(int)sizeof temporary) return -1;
    mkdir(directory,0700);
    int fd=mkostemp(temporary,O_CLOEXEC);
    if (fd<0) return -1;
    (void)fchmod(fd,0640);          /* group system (setgid directory): the RIL's bridge (radio) and the audio HAL's
                                     * user both have it (docs/platform/privileges.md) */
    char text[24];int length=snprintf(text,sizeof text,"%lld\n",value);
    int result=write(fd,text,(size_t)length)==length ? 0:-1;
    if (close(fd)) result=-1;
    if (!result) result=rename(temporary,path);
    if (result) unlink(temporary);
    return result;
}
static inline int flip_device_publish(const char *key,int enabled) {return flip_device_publish_number(key,enabled ? 1:0);}
/* A number KEY holds (flip_device_publish_number), or MISSING when it is absent or not one. */
static inline long long flip_device_read_number(const char *key,long long missing)
{
    char path[512],text[24];
    if (snprintf(path,sizeof path,"%s/%s",flip_device_directory(),key)>=(int)sizeof path) return missing;
    int fd=open(path,O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
    if (fd<0) return missing;
    struct stat st;ssize_t n=-1;
    if (!fstat(fd,&st) && S_ISREG(st.st_mode)) n=read(fd,text,sizeof text-1);
    close(fd);
    if (n<2 || text[n-1]!='\n') return missing;
    text[n-1]=0;char *end;errno=0;long long value=strtoll(text,&end,10);
    return errno || *end || end==text ? missing:value;
}
static inline int flip_device_read(const char *key,int missing,int invalid)
{
    char path[512],text[4];
    if (snprintf(path,sizeof path,"%s/%s",flip_device_directory(),key)>=(int)sizeof path) return invalid;
    int fd=open(path,O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
    if (fd<0) return errno==ENOENT ? missing:invalid;
    struct stat st;ssize_t n=-1;
    if (!fstat(fd,&st) && S_ISREG(st.st_mode)) n=read(fd,text,sizeof text);
    close(fd);
    return n==2 && (text[0]=='0' || text[0]=='1') && text[1]=='\n' ? text[0]-'0':invalid;
}
#endif
