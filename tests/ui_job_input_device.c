/* Real child stdin pipes, fake displays; only private test paths are written. */
#include "../build/gui/platform.c"
#include <assert.h>
#include <sys/resource.h>
static int called,status;
static char output[8192];
static void done(int code,const char *out,void *user)
{(void)user;called++;status=code;snprintf(output,sizeof output,"%s",out);}
static void ready(void)
{
    long long until=plat_now_ms()+4000;
    while(!called && plat_now_ms()<until)plat_poll(20);
    assert(called && !job_running());
}
static unsigned descriptors(void)
{
    DIR *d=opendir("/proc/self/fd");assert(d);unsigned n=0;struct dirent *p;
    while((p=readdir(d)))if(p->d_name[0]!='.')n++;
    closedir(d);return n;
}
static void closed_stdio(unsigned count)
{
    int saved[3];for(unsigned i=0;i<count;i++){saved[i]=fcntl(i,F_DUPFD_CLOEXEC,3);assert(saved[i]>=0);close(i);}
    const char *args[]={"/bin/cat",NULL};
    job_run_argv_input(args,"stdio",5,done,NULL,false);ready();bool correct=!status && !strcmp(output,"stdio");
    for(unsigned i=0;i<count;i++){assert(dup2(saved[i],i)>=0);close(saved[i]);}
    assert(correct);called=0;
}
static struct rlimit limit;
static void recover(int code,const char *out,void *user)
{
    (void)out;(void)user;assert(code==-1);assert(!setrlimit(RLIMIT_NOFILE,&limit));
    const char *args[]={"/bin/cat",NULL};job_run_argv_input(args,"recovered",9,done,NULL,false);
}
int main(void)
{
    const char *root=getenv("FLIP_JOB_TEST_DIR");assert(root && getenv("FLIPUI_FAKEFB") && !getenv("FLIPUI_MOCK"));
    plat_init();unsigned baseline=descriptors();const char *cat[]={"/bin/cat",NULL};
    char bytes[4096];memset(bytes,'x',sizeof bytes);
    job_run_argv_input(cat,bytes,sizeof bytes,done,NULL,false);memset(bytes,'y',sizeof bytes);ready();
    assert(!status && strlen(output)==4096 && output[0]=='x' && output[4095]=='x');called=0;
    job_run_argv_input(cat,"",0,done,NULL,false);ready();assert(!status && !output[0]);called=0;
    const char *count[]={"/usr/bin/wc","-c",NULL};
    job_run_argv_input(count,"ab\0cd",5,done,NULL,false);ready();assert(!status && atoi(output)==5);called=0;
    job_run_argv_input(cat,bytes,4097,done,NULL,false);assert(called && status==-1 && !job_running());called=0;
    job_run_argv_input(NULL,NULL,0,done,NULL,false);assert(called && status==-1 && !job_running());called=0;
    /* Pipe ends can reuse standard descriptor numbers; they must survive exec. */
    closed_stdio(2);closed_stdio(3);
    /* A pipe failure callback can immediately reuse the same job slot. */
    assert(!getrlimit(RLIMIT_NOFILE,&limit));struct rlimit low=limit;low.rlim_cur=3;assert(!setrlimit(RLIMIT_NOFILE,&low));
    job_run_argv_input(cat,"fail",4,recover,NULL,false);ready();assert(!status && !strcmp(output,"recovered"));called=0;
    const char *slow[]={"/bin/sh","-c","sleep 10; cat",NULL};
    job_run_argv_input(slow,"private test",12,done,NULL,false);assert(job_running());job_cancel_all();assert(!called && !job_running());
    assert(descriptors()==baseline);
    char mock[600],trace[600];snprintf(mock,sizeof mock,"%s/mock",root);assert(!mkdir(mock,0700));
    snprintf(trace,sizeof trace,"%s/log",root);setenv("FLIPUI_JOB_LOG",trace,1);mock_dir=mock;
    const char *args[]={"flip-wifi","connect","Synthetic network","--stdin",NULL};
    job_run_argv_input(args,"synthetic-password\n",19,done,NULL,false);ready();
    FILE *f=fopen(trace,"r");assert(f && fgets(output,sizeof output,f));fclose(f);
    assert(strstr(output,"--stdin") && !strstr(output,"synthetic-password"));
    plat_shutdown();puts("Job stdin: exact bytes/EOF, copied input, limits, reentrant failure, cancellation, fd cleanup, redacted trace: OK");
    return 0;
}
