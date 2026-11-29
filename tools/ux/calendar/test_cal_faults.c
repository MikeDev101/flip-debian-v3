#define _GNU_SOURCE
#include "cal_store.h"
#include "test_tmpdir.h"
#include <errno.h>
#include <dirent.h>
#include <fcntl.h>
#include <stdarg.h>
#include <sys/stat.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <unistd.h>

static int fault,admitted,fsyncs,writes,opens;
static char active_root[512],moved_root[512],decoy[512];
static unsigned checks;
static size_t fault_read_bytes;
#define CHECK(x) do {checks++;if(!(x)){fprintf(stderr,"FAIL line%d %s errno%d\n",__LINE__,#x,errno);exit(1);}}while(0)
void *__real_malloc(size_t);
ssize_t __real_read(int,void *,size_t);
ssize_t __real___read_chk(int,void *,size_t,size_t);
void *__wrap_malloc(size_t size)
{
    if(fault==11&&size==fault_read_bytes){admitted++;errno=ENOMEM;return NULL;}
    return __real_malloc(size);
}
static bool read_error(void)
{
    if(fault!=12&&fault!=15)return false;
    admitted++;errno=fault==12?EIO:EACCES;return true;
}
ssize_t __wrap_read(int fd,void *data,size_t size)
{
    if(read_error())return -1;
    return __real_read(fd,data,size);
}
ssize_t __wrap___read_chk(int fd,void *data,size_t size,size_t available)
{
    if(read_error())return -1;
    return __real___read_chk(fd,data,size,available);
}
ssize_t __real_write(int,const void *,size_t);
int __real_fsync(int);
int __real_flock(int,int);
int __real_renameat(int,const char *,int,const char *);
int __real_open(const char *,int,...);
int __real_open64(const char *,int,...);
struct dirent64 *__real_readdir64(DIR *);
struct dirent *__real_readdir(DIR *);
static void swap_root(void)
{
    CHECK(!rename(active_root,moved_root));CHECK(!symlink(decoy,active_root));admitted++;
}
int __wrap_open(const char *path,int flags,...)
{
    mode_t mode=0;if(flags&O_CREAT){va_list args;va_start(args,flags);mode=(mode_t)va_arg(args,int);va_end(args);}
    if(fault==8&&(flags&O_DIRECTORY)&&++opens==2)swap_root();
    return __real_open(path,flags,mode);
}
int __wrap_open64(const char *path,int flags,...)
{
    mode_t mode=0;if(flags&O_CREAT){va_list args;va_start(args,flags);mode=(mode_t)va_arg(args,int);va_end(args);}
    if(fault==8&&(flags&O_DIRECTORY)&&++opens==2)swap_root();
    return __real_open64(path,flags,mode);
}
struct dirent64 *__wrap_readdir64(DIR *dir)
{
    if(fault==10||fault==13){admitted++;errno=EIO;return NULL;}
    return __real_readdir64(dir);
}
struct dirent *__wrap_readdir(DIR *dir)
{
    if(fault==10||fault==13){admitted++;errno=EIO;return NULL;}
    return __real_readdir(dir);
}
ssize_t __wrap_write(int fd,const void *p,size_t n)
{
    if(fault==1){admitted++;errno=ENOSPC;return -1;}
    if(fault==2&&!writes++){admitted++;return __real_write(fd,p,n>3?3:n);}
    if(fault==3){admitted++;return 0;}
    return __real_write(fd,p,n);
}
int __wrap_fsync(int fd)
{
    if((fault==4&&++fsyncs==1)||(fault==5&&++fsyncs==2)){admitted++;errno=EIO;return -1;}
    return __real_fsync(fd);
}
int __wrap_flock(int fd,int op)
{
    if(fault==6){admitted++;errno=EIO;return -1;}
    if(fault==9 && !admitted)swap_root();
    return __real_flock(fd,op);
}
int __wrap_renameat(int a,const char *b,int c,const char *d)
{
    if(fault==7){admitted++;errno=ENOSPC;return -1;}
    return __real_renameat(a,b,c,d);
}
int main(void)
{
    char root[CAL_TEST_DIRECTORY_CAP];CHECK(calendar_test_directory(root,"calendar-fault-test"));
    struct cal_series *s=calloc(1,sizeof *s),*read=calloc(1,sizeof *read);CHECK(s&&read);
    strcpy(s->event.uid,"fault@flip");strcpy(s->event.title,"Original");strcpy(s->event.zone,"UTC");
    s->event.start=(struct cal_when){2026,11,23,9,0,0};s->event.end=(struct cal_when){2026,11,23,10,0,0};s->event.reminder_minutes=-1;
    CHECK(!cal_store_save(root,s,-1));
    for(int mode=1;mode<=7;mode++){
        CHECK(!cal_store_read(root,s->event.uid,read));*s=*read;
        strcpy(s->event.title,"Replacement");unsigned seq=s->event.sequence;
        fault=mode;admitted=fsyncs=writes=0;int result=cal_store_save(root,s,seq);fault=0;
        CHECK(admitted);CHECK(!cal_store_read(root,s->event.uid,read));
        if(mode==2){CHECK(!result);CHECK(read->event.sequence==seq+1);CHECK(!strcmp(read->event.title,"Replacement"));}
        else if(mode==5){CHECK(result==1);CHECK(read->event.sequence==seq+1);CHECK(s->event.sequence==seq+1);}
        else {CHECK(result<0);CHECK(read->event.sequence==seq);CHECK(!strcmp(read->event.title,mode<3?"Original":"Replacement"));}
    }
    /* Replace the configured root between its validation and the shared writer opening
     * its directory. The write must remain anchored to the verified inode, never decoy. */
    snprintf(active_root,sizeof active_root,"%s",root);snprintf(moved_root,sizeof moved_root,"%s-moved",root);
    snprintf(decoy,sizeof decoy,"%s-decoy",root);CHECK(!mkdir(decoy,0700));
    char decoy_file[1024];snprintf(decoy_file,sizeof decoy_file,"%s/6661756c7440666c6970.ics",decoy);
    FILE *sentinel=fopen(decoy_file,"w");CHECK(sentinel);CHECK(fputs("unrelated sentinel",sentinel)>=0);CHECK(!fclose(sentinel));CHECK(!chmod(decoy_file,0600));
    for(int mode=8;mode<=9;mode++){
        CHECK(!cal_store_read(root,s->event.uid,read));*s=*read;strcpy(s->event.title,"Root swap");unsigned seq=s->event.sequence;
        fault=mode;admitted=opens=0;int result=cal_store_save(root,s,seq);fault=0;CHECK(admitted);
        CHECK(mode==8?result==1:result<0);
        sentinel=fopen(decoy_file,"r");CHECK(sentinel);char content[40]={0};CHECK(fread(content,1,sizeof content-1,sentinel)==18);CHECK(!fclose(sentinel));CHECK(!strcmp(content,"unrelated sentinel"));
        CHECK(!unlink(root));CHECK(!rename(moved_root,root));CHECK(!cal_store_read(root,s->event.uid,read));
        CHECK(read->event.sequence==seq+(mode==8));
    }
    *s=*read;strcpy(s->event.uid,"new-count@flip");fault=10;admitted=0;int count_result=cal_store_save(root,s,-1);fault=0;
    CHECK(admitted);CHECK(count_result<0);CHECK(cal_store_read(root,s->event.uid,s)<0&&errno==ENOENT);
    CHECK(!unlink(decoy_file));CHECK(!rmdir(decoy));
    char existing[1024];snprintf(existing,sizeof existing,"%s/6661756c7440666c6970.ics",root);
    struct stat st;CHECK(!stat(existing,&st));fault_read_bytes=(size_t)st.st_size;
    for(int mode=11;mode<=15;mode++){
        if(mode==14)continue;
        unsigned skipped=99;fault=mode;admitted=0;int scan=cal_store_scan(root,NULL,NULL,&skipped);int error=errno;fault=0;
        if(!admitted)fprintf(stderr,"missing scan fault mode=%d bytes=%zu scan=%d skipped=%u error=%d\n",mode,fault_read_bytes,scan,skipped,error);
        CHECK(admitted);CHECK(!access(existing,F_OK));
        if(mode==15){CHECK(scan==0);CHECK(skipped==1);} /* one unreadable entry is preserved */
        else{CHECK(scan<0);CHECK(error==(mode==11?ENOMEM:EIO));CHECK(skipped==0);}
    }
    CHECK(!cal_store_read(root,read->event.uid,s));CHECK(s->event.sequence==read->event.sequence);
    CHECK(!cal_store_delete(root,read->event.uid,read->event.sequence));
    char lock[512];snprintf(lock,sizeof lock,"%s/.calendar.lock",root);CHECK(!unlink(lock));CHECK(!rmdir(root));
    free(s);free(read);printf("%u fault checks PASS\n",checks);return 0;
}
