#define _GNU_SOURCE
/* Bounded private benchmark of the real Calendar API, not a GUI latency claim. */
#include "cal_rules.h"
#include "cal_store.h"
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <sys/statfs.h>
#include <time.h>

#define SERIES 2000
#define REPEATS 7
struct row {char uid[CAL_UID],title[CAL_TITLE];struct cal_when original;int64_t start,end;bool all_day;};
struct query {unsigned series,occurrences,rows;uint64_t check;bool collect;int64_t from,to;struct row *output;};
static void check(int condition,const char *action)
{
    if(!condition){fprintf(stderr,"benchmark failed: %s errno=%d\n",action,errno);exit(1);}
}
static double milliseconds(void)
{
    struct timespec t;check(clock_gettime(CLOCK_MONOTONIC,&t)==0,"monotonic clock");return (double)t.tv_sec*1000+t.tv_nsec/1000000.0;
}
static int emitted(const struct cal_occurrence *o,void *context)
{
    struct query *q=context;q->occurrences++;q->check+=(uint64_t)o->start+(uint64_t)o->end+strlen(o->event->uid);
    if(q->collect){
        if(q->rows>=SERIES){errno=E2BIG;return -1;}
        struct row *r=&q->output[q->rows++];snprintf(r->uid,sizeof r->uid,"%s",o->event->uid);snprintf(r->title,sizeof r->title,"%s",o->event->title);
        r->original=o->original;r->start=o->start;r->end=o->end;r->all_day=o->event->all_day;
    }
    return 0;
}
static bool utc_offset(const char *zone,int64_t utc,long *offset,void *context)
{
    (void)utc;(void)context;if(zone[0]&&strcmp(zone,"UTC"))return false;*offset=0;return true;
}
static int scanned(const struct cal_series *series,void *context)
{
    struct query *q=context;q->series++;
    if(!q->to){q->check+=series->event.sequence+strlen(series->event.uid)+strlen(series->event.title);return 0;}
    return cal_occurrences(series,q->from,q->to,utc_offset,NULL,emitted,q);
}
static void prepare(const char *root)
{
    struct cal_series *s=calloc(1,sizeof *s);check(s!=NULL,"series allocation");
    double start=milliseconds();
    for(unsigned i=0;i<SERIES;i++){
        memset(s,0,sizeof *s);snprintf(s->event.uid,sizeof s->event.uid,"perf-%04u@flip",i);snprintf(s->event.title,sizeof s->event.title,"Performance %04u",i);
        strcpy(s->event.zone,"UTC");s->event.start=(struct cal_when){2026,11,2,9+(int)(i%8),(int)(i%60),0};s->event.end=s->event.start;s->event.end.hour++;
        s->event.rule=(struct cal_rule){.frequency=CAL_WEEKLY,.count=4};s->event.reminder_minutes=5;
        if(i%10==0){s->event.all_day=true;s->event.start.hour=s->event.start.minute=0;s->event.end=cal_add_days(s->event.start,1);s->event.reminder_minutes=1440;}
        check(cal_store_save(root,s,-1)==0,"durable dataset creation");
    }
    free(s);printf("{\"prepared\":%u,\"elapsed_ms\":%.3f}\n",SERIES,milliseconds()-start);
}
static long image_peak_rss(void)
{
    FILE *file=fopen("/proc/self/status","r");check(file!=NULL,"process image memory facts");
    char line[200];long peak=-1;
    while(fgets(line,sizeof line,file))if(sscanf(line,"VmHWM: %ld kB",&peak)==1)break;
    check(fclose(file)==0&&peak>0,"process image VmHWM");return peak;
}
static int compare_double(const void *a,const void *b){double x=*(const double *)a,y=*(const double *)b;return (x>y)-(x<y);}
int main(int argc,char **argv)
{
    check(argc==3,"arguments: prepare|measure root");
    if(!strcmp(argv[1],"prepare")){prepare(argv[2]);return 0;}
    check(!strcmp(argv[1],"measure"),"mode");
    struct row *rows=calloc(SERIES,sizeof *rows);check(rows!=NULL,"collection buffer allocation");
    struct rusage usage;check(!getrusage(RUSAGE_SELF,&usage),"initial RSS");long initial=usage.ru_maxrss,initial_image=image_peak_rss();
    const char *modes[]={"scan","month_expansion","day_collection"};
    struct statfs fs;check(!statfs(argv[2],&fs),"filesystem facts");
    printf("{\"series\":%d,\"repeats\":%d,\"series_bytes\":%zu,\"result_row_bytes\":%zu,\"result_buffer_bytes\":%zu,\"filesystem_type\":%llu,\"initial_process_peak_rss_kib\":%ld,\"initial_exec_image_hwm_kib\":%ld,\"measurements\":{",SERIES,REPEATS,sizeof(struct cal_series),sizeof *rows,SERIES*sizeof *rows,(unsigned long long)fs.f_type,initial,initial_image);
    for(unsigned mode=0;mode<3;mode++){
        double times[REPEATS];uint64_t sum=0;
        for(unsigned sample=0;sample<REPEATS;sample++){
            struct query q={.collect=mode==2,.output=rows};
            if(mode){q.from=cal_wall_seconds((struct cal_when){2026,11,mode==1?1:2,0,0,0});q.to=cal_wall_seconds((struct cal_when){2026,mode==1?12:11,mode==1?1:3,0,0,0});}
            unsigned skipped=99;double start=milliseconds();int result=cal_store_scan(argv[2],scanned,&q,&skipped);times[sample]=milliseconds()-start;
            check(result==0&&skipped==0&&q.series==SERIES,"complete valid scan");
            if(mode)check(q.occurrences==SERIES*(mode==1?4:1),"all expected occurrences reached");
            if(mode==2)check(q.rows==SERIES,"complete collection");
            sum+=q.check;
        }
        qsort(times,REPEATS,sizeof times[0],compare_double);
        printf("%s\"%s\":{\"min_ms\":%.3f,\"median_ms\":%.3f,\"max_ms\":%.3f,\"checksum\":%llu}",mode?",":"",modes[mode],times[0],times[REPEATS/2],times[REPEATS-1],(unsigned long long)sum);
    }
    check(!getrusage(RUSAGE_SELF,&usage),"final RSS");printf("},\"process_peak_rss_kib\":%ld,\"exec_image_peak_rss_kib\":%ld}\n",usage.ru_maxrss,image_peak_rss());
    free(rows);return 0;
}
