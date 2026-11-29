#define _GNU_SOURCE
#include "cal_rules.h"
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
struct zone_point {int64_t at;long offset;};
struct oracle_zone {const char *name;const struct zone_point *points;unsigned count;int64_t end;};
struct resolution {const char *name,*zone;struct cal_when local;int valid;int64_t wall;int error;int64_t utc;};
struct expected {struct cal_when original;int64_t start,end;};
struct event_input {const char *name,*zone;struct cal_when start,end;bool all_day;struct cal_rule rule;int lead;enum cal_reminder_basis basis;unsigned days;};
struct series_case {struct event_input input;int64_t from,to;unsigned nexdates;struct cal_when exdates[4];unsigned ngaps;struct cal_when gaps[4];int error;const struct expected *rows;unsigned count;};
struct reminder_case {struct event_input input;int64_t start,deadline;int result,error;};
#include "data.h"
static unsigned checks,callbacks;
static const char *current="setup";
#define C(x) do{checks++;if(!(x)){fprintf(stderr,"FAIL ORACLE %s line%d %s errno%d\n",current,__LINE__,#x,errno);exit(1);}}while(0)
static bool offsets(const char *name,int64_t utc,long *out,void *context)
{
    (void)context;
    for(unsigned i=0;i<sizeof zones/sizeof zones[0];i++)if(!strcmp(name,zones[i].name)){
        const struct oracle_zone *z=&zones[i];
        if(utc<z->points[0].at||utc>=z->end){errno=ERANGE;return false;}
        unsigned a=0,b=z->count;
        while(a+1<b){unsigned m=a+(b-a)/2;if(z->points[m].at<=utc)a=m;else b=m;}
        *out=z->points[a].offset;return true;
    }
    errno=ENOENT;return false;
}
static void build_event(struct cal_series *s,const struct event_input *in)
{
    memset(s,0,sizeof *s);strcpy(s->event.uid,"oracle-synthetic@flip");strcpy(s->event.title,"Synthetic");strcpy(s->event.zone,in->zone);
    s->event.start=in->start;s->event.end=in->end;s->event.all_day=in->all_day;s->event.rule=in->rule;
    s->event.reminder_minutes=in->lead;s->event.reminder_basis=in->basis;s->event.reminder_days=in->days;
}
static void resolutions(void)
{
    for(unsigned i=0;i<sizeof resolve_cases/sizeof resolve_cases[0];i++){
        const struct resolution *in=&resolve_cases[i];current=in->name;C(cal_when_valid(in->local)==in->valid);
        C(cal_wall_seconds(in->local)==in->wall);
        if(in->valid){struct cal_when back=cal_when_from_wall(in->wall);C(!memcmp(&back,&in->local,sizeof back));}
        int64_t got=INT64_MIN+17;errno=0;int r=cal_resolve(in->local,in->zone,offsets,NULL,&got);
        if(in->error){C(r==-1);C(errno==in->error);C(got==INT64_MIN+17);}
        else{C(!r);C(got==in->utc);}
    }
    current="unknown zone refusal";int64_t out=123;C(cal_resolve((struct cal_when){2026,11,23,0,0,0},"Unknown/Zone",offsets,NULL,&out)==-1);C(errno==ENOENT);C(out==123);
}
struct collected {const struct series_case *spec;unsigned count;};
static int collect(const struct cal_occurrence *o,void *context)
{
    struct collected *got=context;C(got->count<got->spec->count);const struct expected *want=&got->spec->rows[got->count++];
    C(!memcmp(&o->original,&want->original,sizeof want->original));C(o->start==want->start);C(o->end==want->end);callbacks++;return 0;
}
static void series(struct cal_series *s)
{
    for(unsigned i=0;i<sizeof series_cases/sizeof series_cases[0];i++){
        const struct series_case *in=&series_cases[i];current=in->input.name;build_event(s,&in->input);
        s->nexdates=in->nexdates;memcpy(s->exdates,in->exdates,sizeof in->exdates);
        struct collected got={in,0};errno=0;int r=cal_occurrences(s,in->from,in->to,offsets,NULL,collect,&got);
        if(in->error){C(r==-1);C(errno==in->error);C(got.count==0);continue;}
        C(!r);C(got.count==in->count);
        struct cal_occurrence first={.start=123,.end=456},before=first;
        r=cal_first_occurrence(s,offsets,NULL,&first);C(r==(in->count?1:0));
        if(!in->count)C(!memcmp(&first,&before,sizeof first));
        else{C(first.start==in->rows[0].start);C(first.end==in->rows[0].end);C(!memcmp(&first.original,&in->rows[0].original,sizeof first.original));}
        for(unsigned j=0;j<in->count;j++){
            struct cal_occurrence exact={0};C(cal_occurrence_at(s,in->rows[j].original,offsets,NULL,&exact)==1);
            C(exact.start==in->rows[j].start);C(exact.end==in->rows[j].end);
        }
        for(unsigned j=0;j<in->nexdates+in->ngaps;j++){
            struct cal_when identity=j<in->nexdates?in->exdates[j]:in->gaps[j-in->nexdates];
            struct cal_occurrence absent={.start=123,.end=456},saved=absent;
            C(cal_occurrence_at(s,identity,offsets,NULL,&absent)==0);C(!memcmp(&absent,&saved,sizeof saved));
        }
    }
}
static void reminders(struct cal_series *s)
{
    for(unsigned i=0;i<sizeof reminder_cases/sizeof reminder_cases[0];i++){
        const struct reminder_case *in=&reminder_cases[i];current=in->input.name;build_event(s,&in->input);
        struct cal_occurrence o={.original=s->event.start,.start=in->start,.end=in->start+3600,.event=&s->event};
        int64_t got=INT64_MIN+17;errno=0;int r=cal_reminder_deadline(&o,offsets,NULL,&got);C(r==in->result);
        if(in->error){
            C(errno==in->error);C(got==INT64_MIN+17);
            int64_t next=INT64_MIN+17;struct cal_occurrence next_o={.start=123,.end=456},before=next_o;
            C(cal_next_reminder(s,in->start-172800,in->start+1,offsets,NULL,&next_o,&next)==-1);C(errno==in->error);
            C(next==INT64_MIN+17);C(!memcmp(&next_o,&before,sizeof before));
        }
        else if(!r)C(got==INT64_MIN+17);
        else{
            C(got==in->deadline);int64_t next=INT64_MIN+17;struct cal_occurrence next_o={0};
            C(cal_next_reminder(s,got,got+1,offsets,NULL,&next_o,&next)==1);C(next==in->deadline);C(next_o.start==in->start);
        }
    }
}
int main(void)
{
    const char *env=getenv("TZ");char *before=env?strdup(env):NULL;C(!env||before);
    struct cal_series *s=calloc(1,sizeof *s);C(s);resolutions();series(s);reminders(s);free(s);
    current="process timezone unchanged";env=getenv("TZ");C(before?(env&&!strcmp(before,env)):!env);free(before);
    printf("PASS ORACLE %u assertions; %zu resolve; %zu series; %u occurrences; %zu reminders\n",checks,
      sizeof resolve_cases/sizeof resolve_cases[0],sizeof series_cases/sizeof series_cases[0],callbacks,sizeof reminder_cases/sizeof reminder_cases[0]);return 0;
}
