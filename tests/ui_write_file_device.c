/* The real platform wrapper, injected sync failures, private files only. */
#define _GNU_SOURCE
#include <unistd.h>
#include <sys/stat.h>
static int fault;
static int test_sync(int fd);
#define fsync test_sync
#include "../build/gui/platform.c"
#undef fsync
#include <assert.h>
static int test_sync(int fd)
{
    struct stat info;assert(!fstat(fd,&info));
    if((fault==1 && S_ISREG(info.st_mode)) || (fault==2 && S_ISDIR(info.st_mode))){fault=0;errno=EIO;return -1;}
    return fsync(fd);
}
static void contents(const char *path,const char *expected)
{
    FILE *f=fopen(path,"r");char value[128]="";assert(f);size_t n=fread(value,1,sizeof value-1,f);assert(!ferror(f));fclose(f);
    assert(n==strlen(expected) && !strcmp(value,expected));
}
static bool text(lv_obj_t *o,const char *needle)
{
    if(lv_obj_check_type(o,&lv_label_class) && strstr(lv_label_get_text(o),needle))return true;
    for(unsigned i=0;i<lv_obj_get_child_count(o);i++)if(text(lv_obj_get_child(o,i),needle))return true;
    return false;
}
int main(void)
{
    const char *dir=getenv("FLIP_WRITE_TEST_DIR");assert(dir && getenv("FLIPUI_FAKEFB"));
    char path[600],link[600],stage[600];snprintf(path,sizeof path,"%s/value",dir);snprintf(link,sizeof link,"%s/link",dir);
    snprintf(stage,sizeof stage,"%s/.value.flipw",dir);
    plat_init();shell_init();assert(plat_write_file(path,"old\n"));contents(path,"old\n");
    struct stat info;assert(!stat(path,&info) && (info.st_mode&0777)==0600);
    fault=1;assert(!plat_write_file(path,"not published\n"));contents(path,"old\n");assert(access(stage,F_OK)<0);
    assert(text(lv_display_get_layer_top(plat_main_display()),"Could not save"));
    fault=2;assert(plat_write_file(path,"published\n"));contents(path,"published\n");assert(access(stage,F_OK)<0);
    assert(text(lv_display_get_layer_top(plat_main_display()),"Settings sync failed"));
    assert(!symlink(path,link));assert(!plat_write_file(link,"wrong\n"));contents(path,"published\n");
    int dfd=open(dir,O_RDONLY|O_DIRECTORY);assert(dfd>=0 && !flock(dfd,LOCK_EX|LOCK_NB));
    long long start=plat_now_ms();assert(!plat_write_file(path,"busy\n"));long long wait=plat_now_ms()-start;
    assert(wait<150);close(dfd);contents(path,"published\n");
    long long slowest=0;
    for(unsigned i=0;i<20;i++) {start=plat_now_ms();assert(plat_write_file(path,"complete value\n"));long long n=plat_now_ms()-start;if(n>slowest)slowest=n;}
    contents(path,"complete value\n");assert(access(stage,F_OK)<0);
    printf("Settings wrapper: pre-publication failure, published/sync-failed, privacy, symlink, bounded lock, repeated writes: OK; max-write-ms=%lld busy-ms=%lld\n",slowest,wait);
    unlink(link);unlink(path);shell_shutdown();plat_shutdown();return 0;
}
