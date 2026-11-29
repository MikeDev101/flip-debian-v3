#define _GNU_SOURCE
#include <unistd.h>
#include <sys/syscall.h>
#include <sys/stat.h>
#include <fcntl.h>
#include <errno.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include <dlfcn.h>
#include <stdbool.h>

static unsigned db_syncs,journal_syncs,native_directory_syncs;
static void note(const char *operation,const char *path,int failed)
{
    const char *log=getenv("SQLITE_AUDIT_LOG");if(!log)return;
    int fd=(int)syscall(SYS_openat,AT_FDCWD,log,O_WRONLY|O_CREAT|O_APPEND|O_CLOEXEC,0600);if(fd<0)return;
    char text[1600];int n=snprintf(text,sizeof text,"%s %d %s\n",operation,failed,path);
    if(n>0 && n<(int)sizeof text)(void)syscall(SYS_write,fd,text,(size_t)n);
    (void)syscall(SYS_close,fd);
}
/* No target, no fault. The caller must use a canonical absolute DB in its
 * private fixture directory, never a production store. */
static int target_kind(const char *path)
{
 const char *db=getenv("SQLITE_AUDIT_DB");if(!db||db[0]!='/'||strlen(db)>1000)return 0;
 const char *slash=strrchr(db,'/');if(!slash||slash==db||!slash[1])return 0;
 if(!strcmp(path,db))return 1;
 size_t n=strlen(db);if(!strncmp(path,db,n)&&!strcmp(path+n,"-journal"))return 2;
 size_t d=(size_t)(slash-db);if(strlen(path)==d&&!memcmp(path,db,d))return 3;
 return 0;
}
static int do_sync(int fd,int data,void *caller)
{
    char link[64],path[1200];(void)snprintf(link,sizeof link,"/proc/self/fd/%d",fd);
    ssize_t n=readlink(link,path,sizeof path-1);if(n<0)path[0]=0;else path[n]=0;
    const char *arm=getenv("SQLITE_AUDIT_FAULT");int target=target_kind(path);
    bool db=target==1,journal=target==2;
    if(!arm || !strcmp(arm,"off"))db_syncs=journal_syncs=native_directory_syncs=0;
    unsigned count=db?++db_syncs:journal?++journal_syncs:0;
    Dl_info info={0};(void)dladdr(caller,&info);struct stat st;bool dir=target==3&&!fstat(fd,&st)&&S_ISDIR(st.st_mode);
    bool native=info.dli_fname && strstr(info.dli_fname,"sqlite3");
    if(native&&dir)native_directory_syncs++;
    bool fail=arm && (((!strcmp(arm,"native-directory")||!strcmp(arm,"native-directory-once"))&&native&&dir&&(!strcmp(arm,"native-directory")||native_directory_syncs==1)) || (!strcmp(arm,"db-all")&&db) || (!strcmp(arm,"journal-all")&&journal)
        || (!strcmp(arm,"db-once")&&db&&count==1) || (!strcmp(arm,"journal-once")&&journal&&count==1));
    note(data?"fdatasync":"fsync",path,fail);
    if(fail){errno=EIO;return -1;}
    return (int)syscall(data?SYS_fdatasync:SYS_fsync,fd);
}
int fsync(int fd){return do_sync(fd,0,__builtin_return_address(0));}
int fdatasync(int fd){return do_sync(fd,1,__builtin_return_address(0));}

#ifndef SQLITE_AUDIT_NO_WRITE_TRACE
static void db_write_note(int fd)
{
 char link[64],path[1200];snprintf(link,sizeof link,"/proc/self/fd/%d",fd);ssize_t n=readlink(link,path,sizeof path-1);if(n<0)return;path[n]=0;
 if(target_kind(path)==1)note("db-write",path,0);
}
ssize_t pwrite(int fd,const void *p,size_t n,off_t off){db_write_note(fd);return syscall(SYS_pwrite64,fd,p,n,off);}
ssize_t pwrite64(int fd,const void *p,size_t n,off64_t off){db_write_note(fd);return syscall(SYS_pwrite64,fd,p,n,off);}
ssize_t write(int fd,const void *p,size_t n){db_write_note(fd);return syscall(SYS_write,fd,p,n);}

#endif
