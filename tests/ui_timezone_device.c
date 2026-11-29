/* Process-local TZ changes and private files only; never changes a real clock. */
#include "../build/gui/platform.c"
#include <assert.h>
#include <sys/stat.h>

static void replace_zone(const char *zone)
{
    char path[600],staged[600];const char *dir=getenv("FLIPUI_TIMEZONE_DIR");assert(dir);
    snprintf(path,sizeof path,"%s/localtime",dir);snprintf(staged,sizeof staged,"%s/next",dir);
    unlink(staged);assert(!symlink(zone,staged));assert(!rename(staged,path));
}
static void check_hour(int hour)
{
    time_t instant=1704110400;struct tm value;
    assert(localtime_r(&instant,&value));
    if(value.tm_hour!=hour)fprintf(stderr,"Expected hour%d, got%d, TZ=%s\n",hour,value.tm_hour,getenv("TZ"));
    assert(value.tm_hour==hour);
}
static void pump(void) {for(unsigned i=0;i<3;i++)plat_poll(20);}
static void copy_zone(const char *source,const char *target)
{
    FILE *from=fopen(source,"rb"),*to=fopen(target,"wb");assert(from && to);
    char bytes[1024];size_t n;
    while((n=fread(bytes,1,sizeof bytes,from)))assert(fwrite(bytes,1,n,to)==n);
    assert(!ferror(from));assert(!fclose(from));assert(!fclose(to));
}
int main(void)
{
    assert(getenv("FLIPUI_FAKEFB") && getenv("FLIPUI_TIMEZONE_DIR"));
    replace_zone("/usr/share/zoneinfo/Etc/UTC");
    plat_init();assert(timezone_fd>=0);check_hour(12);
    replace_zone("/usr/share/zoneinfo/America/New_York");pump();check_hour(7);
    replace_zone("/usr/share/zoneinfo/Asia/Jerusalem");pump();check_hour(14);
    replace_zone("/usr/share/zoneinfo/Etc/UTC");pump();check_hour(12);
    /* A stale descriptive name must not override the authoritative localtime. */
    char name[600];snprintf(name,sizeof name,"%s/timezone",getenv("FLIPUI_TIMEZONE_DIR"));
    FILE *f=fopen(name,"w");assert(f);assert(fputs("America/New_York\n",f)>=0);assert(!fclose(f));
    pump();check_hour(12);
    replace_zone("/usr/share/zoneinfo/America/New_York");pump();check_hour(7);
    /* A malformed replacement retains the already loaded valid zone. */
    snprintf(name,sizeof name,"%s/next",getenv("FLIPUI_TIMEZONE_DIR"));
    f=fopen(name,"w");assert(f);assert(fputs("broken",f)>=0);assert(!fclose(f));
    char target[600];snprintf(target,sizeof target,"%s/localtime",getenv("FLIPUI_TIMEZONE_DIR"));
    assert(!rename(name,target));pump();check_hour(7);
    /* Regular-file replacement, then writing that same name in place. */
    copy_zone("/usr/share/zoneinfo/America/New_York",name);assert(!rename(name,target));pump();check_hour(7);
    struct stat before;assert(!stat(target,&before));
    copy_zone("/usr/share/zoneinfo/Asia/Jerusalem",target);
    struct timespec stamps[2]={before.st_atim,before.st_mtim};assert(!utimensat(AT_FDCWD,target,stamps,0));
    pump();check_hour(14);
    plat_shutdown();assert(timezone_fd==-1);
    unsetenv("FLIPUI_TIMEZONE_DIR");setenv("TZ","UTC0",1);tzset();timezone_init();
    assert(timezone_fd==-1);check_hour(12);
    puts("Live timezone reload: three zones, offset changes, stale metadata, malformed file, cleanup, explicit TZ: OK");
    return 0;
}
