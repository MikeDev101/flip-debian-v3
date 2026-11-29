#define _GNU_SOURCE
#include "cal_rules.h"
#include "cal_store.h"
#include "test_tmpdir.h"
#include <assert.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static unsigned checks;
#define CHECK(x) do { checks++; if(!(x)){fprintf(stderr,"FAIL %s:%d: %s (errno%d)\n",__FILE__,__LINE__,#x,errno);exit(1);} } while(0)
static struct cal_when when(int y,int m,int d,int h,int min){return (struct cal_when){y,m,d,h,min,0};}
static struct cal_series *example(void)
{
    struct cal_series *s=calloc(1,sizeof *s);CHECK(s);
    strcpy(s->event.uid,"synthetic@flip");strcpy(s->event.title,"Dentist");strcpy(s->event.zone,"UTC");
    s->event.start=when(2026,11,24,9,0);s->event.end=when(2026,11,24,10,0);s->event.reminder_minutes=30;return s;
}
struct collected {unsigned count;struct cal_occurrence items[800];};
static int collect(const struct cal_occurrence *o,void *ctx)
{
    struct collected *c=ctx;CHECK(c->count<800);c->items[c->count++]=*o;return 0;
}
static void dates(void)
{
    for(int year=1970;year<=2037;year++)for(int month=1;month<=12;month++)for(int day=1;day<=31;day++){
        struct cal_when w=when(year,month,day,23,59);w.second=59;
        if(!cal_when_valid(w))continue;
        struct cal_when back=cal_when_from_wall(cal_wall_seconds(w));CHECK(!memcmp(&w,&back,sizeof w));
    }
    CHECK(cal_weekday(when(1970,1,1,0,0))==4);
    CHECK(!cal_when_valid(when(2026,2,29,0,0)));CHECK(cal_when_valid(when(2028,2,29,0,0)));
    CHECK(cal_add_days(when(2026,12,31,9,1),1).year==2027);
    CHECK(!cal_when_from_wall(-1).year);
}
static bool ny_offset(const char *zone,int64_t utc,long *out,void *ctx)
{
    (void)ctx;if(zone[0]&&strcmp(zone,"America/New_York"))return false;
    int64_t spring=cal_wall_seconds(when(2026,3,8,7,0)),fall=cal_wall_seconds(when(2026,11,1,6,0));
    int64_t spring_next=cal_wall_seconds(when(2027,3,14,7,0)),fall_next=cal_wall_seconds(when(2027,11,7,6,0));
    *out=(utc>=spring&&utc<fall)||(utc>=spring_next&&utc<fall_next)?-4*3600:-5*3600;return true;
}
static void recurrence(void)
{
    struct cal_series *s=example();struct collected c={0};
    int64_t lo=cal_wall_seconds(when(2026,1,1,0,0)),hi=cal_wall_seconds(when(2030,1,1,0,0));
    CHECK(!cal_occurrences(s,lo,hi,NULL,NULL,collect,&c));CHECK(c.count==1);
    CHECK(c.items[0].end-c.items[0].start==3600);
    s->event.rule=(struct cal_rule){.frequency=CAL_WEEKLY,.count=3};c.count=0;
    CHECK(!cal_occurrences(s,lo,hi,NULL,NULL,collect,&c));CHECK(c.count==3);
    CHECK(c.items[1].start-c.items[0].start==7*86400);
    CHECK(!cal_delete_occurrence(s,cal_add_days(s->event.start,7)));c.count=0;
    CHECK(!cal_occurrences(s,lo,hi,NULL,NULL,collect,&c));CHECK(c.count==2);
    struct cal_event changed=s->event;changed.rule=(struct cal_rule){0};changed.start=cal_add_days(changed.start,8);changed.end=cal_add_days(changed.end,8);strcpy(changed.title,"Moved");
    CHECK(!cal_override_occurrence(s,cal_add_days(s->event.start,7),&changed));CHECK(s->nexdates==0);c.count=0;
    CHECK(!cal_occurrences(s,lo,hi,NULL,NULL,collect,&c));CHECK(c.count==3);
    CHECK(!strcmp(c.items[1].event->title,"Moved"));CHECK(c.items[1].original.day==1&&c.items[1].original.month==12);
    CHECK(!cal_end_before(s,cal_add_days(s->event.start,14)));c.count=0;
    CHECK(!cal_occurrences(s,lo,hi,NULL,NULL,collect,&c));CHECK(c.count==2);
    free(s);s=example();s->event.start=when(2026,1,31,9,0);s->event.end=when(2026,1,31,10,0);
    s->event.rule=(struct cal_rule){.frequency=CAL_MONTHLY,.count=4};c.count=0;
    CHECK(!cal_occurrences(s,lo,hi,NULL,NULL,collect,&c));CHECK(c.count==4);
    CHECK(c.items[1].original.month==3&&c.items[2].original.month==5&&c.items[3].original.month==7);
    s->event.start=when(2024,2,29,9,0);s->event.end=when(2024,2,29,10,0);s->event.rule=(struct cal_rule){.frequency=CAL_YEARLY,.count=3};c.count=0;
    CHECK(!cal_occurrences(s,0,cal_wall_seconds(when(2037,1,1,0,0)),NULL,NULL,collect,&c));CHECK(c.count==3);
    CHECK(c.items[1].original.year==2028&&c.items[2].original.year==2032);
    s->event.start=when(1970,1,1,9,0);s->event.end=when(1970,1,1,10,0);s->event.rule=(struct cal_rule){.frequency=CAL_DAILY};c.count=0;
    CHECK(!cal_occurrences(s,cal_wall_seconds(when(2036,1,1,0,0)),cal_wall_seconds(when(2036,1,4,0,0)),NULL,NULL,collect,&c));CHECK(c.count==3);
    CHECK(cal_occurrences(s,INT64_MIN,INT64_MAX,NULL,NULL,collect,&c)<0);
    free(s);
}
static void dst(void)
{
    struct cal_series *s=example();strcpy(s->event.zone,"America/New_York");
    s->event.start=when(2026,3,1,9,0);s->event.end=when(2026,3,1,10,0);s->event.rule=(struct cal_rule){.frequency=CAL_WEEKLY,.count=3};
    struct collected c={0};CHECK(!cal_occurrences(s,cal_wall_seconds(when(2026,3,1,0,0)),cal_wall_seconds(when(2026,4,1,0,0)),ny_offset,NULL,collect,&c));
    CHECK(c.count==3);CHECK(c.items[1].start-c.items[0].start==7*86400-3600);
    int64_t utc;CHECK(!cal_resolve(when(2026,11,1,1,30),s->event.zone,ny_offset,NULL,&utc));CHECK(utc==cal_wall_seconds(when(2026,11,1,5,30)));
    CHECK(cal_resolve(when(2026,3,8,2,30),s->event.zone,ny_offset,NULL,&utc)<0);
    free(s);
}
static void timed_recurrence_duration(void)
{
    const struct {struct cal_when start,end,next_start,next_end;int seconds;} cases[]={
        {{2026,11,1,0,30,0},{2026,11,1,2,30,0},{2026,11,8,5,30,0},{2026,11,8,8,30,0},10800},
        {{2026,3,8,1,30,0},{2026,3,8,3,30,0},{2026,3,15,5,30,0},{2026,3,15,6,30,0},3600},
    };
    for(unsigned i=0;i<2;i++){
        struct cal_series *s=example();strcpy(s->event.zone,"America/New_York");
        s->event.start=cases[i].start;s->event.end=cases[i].end;s->event.rule=(struct cal_rule){.frequency=CAL_WEEKLY,.count=2};
        struct collected got={0};
        CHECK(!cal_occurrences(s,cal_wall_seconds(cal_add_days(cases[i].start,-1)),cal_wall_seconds(cal_add_days(cases[i].start,9)),ny_offset,NULL,collect,&got));
        CHECK(got.count==2);CHECK(got.items[0].end-got.items[0].start==cases[i].seconds);
        CHECK(got.items[1].end-got.items[1].start==cases[i].seconds);
        CHECK(got.items[1].start==cal_wall_seconds(cases[i].next_start));CHECK(got.items[1].end==cal_wall_seconds(cases[i].next_end));
        struct cal_occurrence exact;CHECK(cal_occurrence_at(s,cal_add_days(s->event.start,7),ny_offset,NULL,&exact)==1);
        CHECK(exact.end==got.items[1].end);
        /* All-day instances retain local calendar days instead of the master's exact25/23h. */
        s->event.all_day=true;s->event.start.hour=s->event.start.minute=0;s->event.end=cal_add_days(s->event.start,1);got.count=0;
        CHECK(!cal_occurrences(s,cal_wall_seconds(cal_add_days(s->event.start,-1)),cal_wall_seconds(cal_add_days(s->event.start,9)),ny_offset,NULL,collect,&got));
        CHECK(got.count==2);CHECK(got.items[0].end-got.items[0].start==(i?23:25)*3600);CHECK(got.items[1].end-got.items[1].start==86400);
        free(s);
    }
}
struct offset_error {int error,calls;};
static bool failing_offset(const char *zone,int64_t utc,long *offset,void *context)
{
    (void)zone;(void)utc;(void)offset;struct offset_error *failure=context;
    failure->calls++;errno=failure->error;return false;
}
static void error_classification(void)
{
    for(unsigned i=0;i<6;i++){
        const int semantic[]={ENOENT,ENOTSUP,EINVAL,ERANGE,EDOM,E2BIG};CHECK(cal_series_error_local(semantic[i]));
    }
    const int errors[]={ENOMEM,EIO,EACCES,EMFILE,ENFILE,ENOSPC};
    struct cal_series *s=example();s->event.all_day=true;s->event.start=when(2026,11,2,0,0);s->event.end=cal_add_days(s->event.start,1);strcpy(s->event.zone,"America/New_York");
    CHECK(!cal_set_reminder_minutes(&s->event,1440));struct cal_occurrence occurrence;
    CHECK(cal_occurrence_at(s,s->event.start,ny_offset,NULL,&occurrence)==1);
    for(unsigned i=0;i<sizeof errors/sizeof errors[0];i++){
        struct offset_error failure={errors[i],0};int64_t out=123;
        CHECK(!cal_series_error_local(errors[i]));
        CHECK(cal_resolve(s->event.start,s->event.zone,failing_offset,&failure,&out)<0);
        CHECK(errno==errors[i]);CHECK(out==123);CHECK(failure.calls==1);
        CHECK(cal_reminder_deadline(&occurrence,failing_offset,&failure,&out)<0);CHECK(errno==errors[i]);CHECK(out==123);
    }
    struct offset_error unknown={0,0};int64_t out=123;errno=ENOMEM;
    CHECK(cal_resolve(s->event.start,s->event.zone,failing_offset,&unknown,&out)<0);CHECK(errno==ENOENT);CHECK(out==123);
    free(s);
}
static void exact_lookup(void)
{
    struct cal_series *s=example();s->event.rule=(struct cal_rule){.frequency=CAL_WEEKLY,.count=3};
    struct cal_when second=cal_add_days(s->event.start,7),third=cal_add_days(s->event.start,14);
    struct cal_occurrence out={.start=-777,.end=-888},before=out;
    CHECK(cal_occurrence_at(s,s->event.start,NULL,NULL,&out)==1);
    CHECK(out.event==&s->event);CHECK(out.start==cal_wall_seconds(s->event.start));
    CHECK(!cal_when_compare(out.original,s->event.start));before=out;
    CHECK(cal_occurrence_at(s,cal_add_days(s->event.start,1),NULL,NULL,&out)==0);CHECK(!memcmp(&out,&before,sizeof out));
    CHECK(cal_occurrence_at(s,cal_add_days(s->event.start,21),NULL,NULL,&out)==0);CHECK(!memcmp(&out,&before,sizeof out));
    CHECK(cal_occurrence_at(s,second,NULL,NULL,&out)==1);CHECK(!cal_when_compare(out.original,second));before=out;
    CHECK(!cal_delete_occurrence(s,second));CHECK(cal_occurrence_at(s,second,NULL,NULL,&out)==0);CHECK(!memcmp(&out,&before,sizeof out));
    struct cal_event moved=s->event;moved.rule=(struct cal_rule){0};moved.start=when(2030,7,4,13,0);moved.end=when(2030,7,4,14,0);strcpy(moved.title,"Far moved");
    CHECK(!cal_override_occurrence(s,second,&moved));CHECK(cal_occurrence_at(s,second,NULL,NULL,&out)==1);
    CHECK(out.event==&s->overrides[0].event);CHECK(!strcmp(out.event->title,"Far moved"));
    CHECK(!cal_when_compare(out.original,second));CHECK(out.start==cal_wall_seconds(moved.start));CHECK(out.end-out.start==3600);
    CHECK(cal_occurrence_at(s,moved.start,NULL,NULL,&out)==0);
    CHECK(!cal_end_before(s,third));CHECK(cal_occurrence_at(s,third,NULL,NULL,&out)==0);
    before=out;CHECK(cal_occurrence_at(s,(struct cal_when){0},NULL,NULL,&out)<0);CHECK(!memcmp(&out,&before,sizeof out));
    strcpy(s->event.zone,"Unknown/Zone");CHECK(cal_occurrence_at(s,s->event.start,ny_offset,NULL,&out)<0);CHECK(!memcmp(&out,&before,sizeof out));
    free(s);
}
static void first_occurrence(void)
{
    struct cal_series *s=example();struct cal_occurrence out={.start=123,.end=456},before=out;
    CHECK(cal_first_occurrence(s,NULL,NULL,&out)==1);CHECK(out.start==cal_wall_seconds(s->event.start));
    CHECK(!cal_delete_occurrence(s,s->event.start));before=out;
    CHECK(cal_first_occurrence(s,NULL,NULL,&out)==0);CHECK(!memcmp(&out,&before,sizeof out));
    struct cal_event once_moved=s->event;once_moved.start=when(2030,1,4,9,0);once_moved.end=when(2030,1,4,10,0);
    CHECK(!cal_override_occurrence(s,s->event.start,&once_moved));CHECK(cal_first_occurrence(s,NULL,NULL,&out)==1);
    CHECK(out.start==cal_wall_seconds(once_moved.start));
    s->noverrides=0;s->nexdates=0;s->event.rule=(struct cal_rule){.frequency=CAL_WEEKLY,.count=3};
    CHECK(!cal_delete_occurrence(s,s->event.start));CHECK(cal_first_occurrence(s,NULL,NULL,&out)==1);
    CHECK(!cal_when_compare(out.original,cal_add_days(s->event.start,7)));CHECK(out.start==cal_wall_seconds(cal_add_days(s->event.start,7)));
    struct cal_event early=s->event;early.rule=(struct cal_rule){0};early.start=when(2020,1,3,9,0);early.end=when(2020,1,3,10,0);strcpy(early.title,"Early override");
    CHECK(!cal_override_occurrence(s,cal_add_days(s->event.start,14),&early));CHECK(cal_first_occurrence(s,NULL,NULL,&out)==1);
    CHECK(out.start==cal_wall_seconds(early.start));CHECK(!cal_when_compare(out.original,cal_add_days(s->event.start,14)));
    CHECK(out.event==&s->overrides[0].event);
    /* Equal starts follow the shared recurrence sort, rather than an API-specific ordering. */
    CHECK(!cal_override_occurrence(s,cal_add_days(s->event.start,7),&early));CHECK(cal_first_occurrence(s,NULL,NULL,&out)==1);
    struct collected tie={0};CHECK(!cal_occurrences(s,cal_wall_seconds(early.start),cal_wall_seconds(early.start)+1,NULL,NULL,collect,&tie));
    CHECK(tie.count==2);CHECK(!cal_when_compare(out.original,tie.items[0].original));
    free(s);s=example();s->event.rule=(struct cal_rule){.frequency=CAL_DAILY,.count=100};
    struct cal_event moved=s->event;moved.rule=(struct cal_rule){0};moved.start=when(2030,1,1,9,0);moved.end=when(2030,1,1,10,0);
    for(unsigned i=0;i<16;i++)CHECK(!cal_override_occurrence(s,cal_add_days(s->event.start,(int)i),&moved));
    for(unsigned i=16;i<80;i++)CHECK(!cal_delete_occurrence(s,cal_add_days(s->event.start,(int)i)));
    CHECK(cal_first_occurrence(s,NULL,NULL,&out)==1);CHECK(!cal_when_compare(out.original,cal_add_days(s->event.start,80)));
    free(s);s=example();s->event.rule=(struct cal_rule){.frequency=CAL_DAILY,.until=s->event.start};
    CHECK(!cal_delete_occurrence(s,s->event.start));before=out;CHECK(cal_first_occurrence(s,NULL,NULL,&out)==0);CHECK(!memcmp(&out,&before,sizeof out));
    free(s);s=example();s->event.start=when(1970,1,1,9,0);s->event.end=when(1970,1,1,10,0);
    s->event.rule=(struct cal_rule){.frequency=CAL_DAILY,.count=1};
    CHECK(!cal_delete_occurrence(s,s->event.start));before=out;
    CHECK(cal_first_occurrence(s,NULL,NULL,&out)==0);CHECK(!memcmp(&out,&before,sizeof out));
    s->nexdates=0;s->event.rule=(struct cal_rule){.frequency=CAL_WEEKLY,.interval=366,.count=730};
    for(unsigned i=0;i<4;i++)CHECK(!cal_delete_occurrence(s,cal_add_days(s->event.start,(int)i*366*7)));
    before=out;CHECK(cal_first_occurrence(s,NULL,NULL,&out)<0);CHECK(errno==E2BIG);CHECK(!memcmp(&out,&before,sizeof out));
    free(s);s=example();strcpy(s->event.zone,"America/New_York");struct offset_error failure={ENOMEM,0};before=out;
    CHECK(cal_first_occurrence(s,failing_offset,&failure,&out)<0);CHECK(errno==ENOMEM);CHECK(!memcmp(&out,&before,sizeof out));
    free(s);
}
static bool zero_offset(const char *zone,int64_t utc,long *out,void *context)
{
    (void)zone;(void)utc;(void)context;*out=0;return true;
}
static void until_types(void)
{
    struct cal_series *s=example(),*read=calloc(1,sizeof *read);CHECK(read);
    s->event.all_day=true;s->event.zone[0]=0;s->event.start=when(2026,11,24,0,0);s->event.end=when(2026,11,25,0,0);
    s->event.rule=(struct cal_rule){.frequency=CAL_DAILY,.until={2026,11,26,23,59,59}};
    int n=cal_format(s,NULL,0);CHECK(n>0);char *bytes=malloc((size_t)n+40);CHECK(bytes);CHECK(cal_format(s,bytes,(size_t)n+1)==n);
    CHECK(strstr(bytes,"RRULE:FREQ=DAILY;UNTIL=20261126\r\n"));CHECK(!strstr(bytes,"UNTIL=20261126T"));
    CHECK(!cal_parse(read,bytes,(size_t)n));CHECK(read->event.all_day);CHECK(read->event.rule.until.hour==23);CHECK(read->event.rule.until.minute==59);CHECK(read->event.rule.until.second==59);
    struct collected c={0};CHECK(!cal_occurrences(read,cal_wall_seconds(when(2026,11,20,0,0)),cal_wall_seconds(when(2026,11,30,0,0)),zero_offset,NULL,collect,&c));CHECK(c.count==3);CHECK(c.items[2].original.day==26);
    char *again=malloc((size_t)n+1);CHECK(again);CHECK(cal_format(read,again,(size_t)n+1)==n);CHECK(!strcmp(bytes,again));
    /* Mismatched UNTIL value types are refused without changing the previous result. */
    struct cal_series *before=malloc(sizeof *before);CHECK(before);*before=*read;
    char *at=strstr(bytes,"UNTIL=20261126");CHECK(at);size_t tail=strlen(at+14);
    memmove(at+21,at+14,tail+1);memcpy(at+14,"T235959",7);
    CHECK(cal_parse(read,bytes,(size_t)n+7)<0);CHECK(!memcmp(read,before,sizeof *read));
    const char *timed_date="BEGIN:VCALENDAR\nVERSION:2.0\nBEGIN:VEVENT\nUID:x\nSUMMARY:x\nDTSTART:20261124T090000Z\nDTEND:20261124T100000Z\nRRULE:FREQ=DAILY;UNTIL=20261126\nEND:VEVENT\nEND:VCALENDAR\n";
    CHECK(cal_parse(read,timed_date,strlen(timed_date))<0);CHECK(!memcmp(read,before,sizeof *read));
    s->event.all_day=false;strcpy(s->event.zone,"UTC");s->event.start.hour=9;s->event.end=s->event.start;s->event.end.hour=10;s->event.rule.until_utc=true;
    int timed_size=cal_format(s,NULL,0);char *timed=malloc((size_t)timed_size+1);CHECK(timed);CHECK(cal_format(s,timed,(size_t)timed_size+1)==timed_size);
    CHECK(strstr(timed,"UNTIL=20261126T235959Z"));CHECK(!cal_parse(read,timed,(size_t)timed_size));CHECK(!read->event.all_day&&read->event.rule.until_utc);
    free(timed);free(before);free(again);free(bytes);free(read);free(s);
}
static void reminder_dst(void)
{
    struct cal_series *s=example();s->event.all_day=true;strcpy(s->event.zone,"America/New_York");
    struct cal_occurrence occurrence;int64_t deadline=0;
    const struct {struct cal_when start,prior;int utc_hour;} cases[]={
        {{2026,11,2,0,0,0},{2026,11,1,0,0,0},4},
        {{2027,3,15,0,0,0},{2027,3,14,0,0,0},5},
        {{2026,11,24,0,0,0},{2026,11,23,0,0,0},5},
    };
    for(unsigned i=0;i<sizeof cases/sizeof cases[0];i++){
        s->event.start=cases[i].start;s->event.end=cal_add_days(s->event.start,1);
        CHECK(!cal_set_reminder_minutes(&s->event,1440));
        CHECK(cal_occurrence_at(s,s->event.start,ny_offset,NULL,&occurrence)==1);
        struct cal_when expected=cases[i].prior;expected.hour=cases[i].utc_hour;
        CHECK(cal_reminder_deadline(&occurrence,ny_offset,NULL,&deadline)==1);
        CHECK(deadline==cal_wall_seconds(expected));
        struct cal_occurrence next;int64_t found=0;
        CHECK(cal_next_reminder(s,deadline,deadline+1,ny_offset,NULL,&next,&found)==1);CHECK(found==deadline);
        s->event.reminder_basis=CAL_REMINDER_ELAPSED;
        CHECK(cal_reminder_deadline(&occurrence,ny_offset,NULL,&deadline)==1);CHECK(deadline==occurrence.start-86400);
        if(i<2)CHECK(deadline!=cal_wall_seconds(expected));
    }
    /* The lead window includes the offset change too:28 nominal days crosses the fall fold. */
    s->event.start=when(2026,11,2,0,0);s->event.end=cal_add_days(s->event.start,1);
    CHECK(!cal_set_reminder_minutes(&s->event,40320));
    int64_t target=cal_wall_seconds(when(2026,10,5,4,0));
    CHECK(cal_next_reminder(s,target,target+1,ny_offset,NULL,&occurrence,&deadline)==1);CHECK(deadline==target);
    CHECK(CAL_REMINDER_MAX_LEAD>=40320LL*60+3600);
    /* Imported PT24H is elapsed; P1D and P1DT25H retain separate nominal components. */
    const char *triggers[]={"-P1D","-PT24H","-P1DT25H"};
    for(unsigned i=0;i<3;i++){
        char input[500];int n=snprintf(input,sizeof input,
            "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:dst@flip\r\nSUMMARY:Test\r\n"
            "DTSTART;VALUE=DATE:%s\r\nDTEND;VALUE=DATE:%s\r\nBEGIN:VALARM\r\nACTION:DISPLAY\r\n"
            "DESCRIPTION:Reminder\r\nTRIGGER:%s\r\nEND:VALARM\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n",i==2?"20261103":"20261102",i==2?"20261104":"20261103",triggers[i]);
        CHECK(n>0&&(size_t)n<sizeof input);CHECK(!cal_parse(s,input,(size_t)n));
        CHECK(s->event.reminder_basis==(i==1?CAL_REMINDER_ELAPSED:CAL_REMINDER_NOMINAL));
        CHECK(s->event.reminder_days==(i==1?0:1));CHECK(s->event.reminder_minutes==(i==2?2940:1440));
        CHECK(cal_occurrence_at(s,s->event.start,ny_offset,NULL,&occurrence)==1);
        CHECK(cal_reminder_deadline(&occurrence,ny_offset,NULL,&deadline)==1);
        int64_t expected=cal_wall_seconds(when(2026,11,1,i==1?5:4,0));
        CHECK(deadline==expected);
        /* UTC is the no-transition control for the same explicitly typed duration. */
        strcpy(s->event.zone,"UTC");CHECK(cal_occurrence_at(s,s->event.start,NULL,NULL,&occurrence)==1);
        CHECK(cal_reminder_deadline(&occurrence,NULL,NULL,&deadline)==1);
        CHECK(deadline==occurrence.start-(int64_t)s->event.reminder_minutes*60);
        s->event.zone[0]=0;
        int bytes=cal_format(s,NULL,0);CHECK(bytes>0);char *formatted=malloc((size_t)bytes+1);CHECK(formatted);
        CHECK(cal_format(s,formatted,(size_t)bytes+1)==bytes);
        CHECK(strstr(formatted,i==0?"TRIGGER:-P1D\r\n":i==1?"TRIGGER:-PT1440M\r\n":"TRIGGER:-P1DT1500M\r\n"));
        struct cal_series *again=calloc(1,sizeof *again);CHECK(again);CHECK(!cal_parse(again,formatted,(size_t)bytes));
        CHECK(again->event.reminder_basis==s->event.reminder_basis);CHECK(again->event.reminder_days==s->event.reminder_days);
        CHECK(cal_occurrence_at(again,again->event.start,ny_offset,NULL,&occurrence)==1);
        CHECK(cal_reminder_deadline(&occurrence,ny_offset,NULL,&deadline)==1);CHECK(deadline==expected);
        if(i==1){
            CHECK(!cal_set_reminder_minutes(&again->event,1440));
            CHECK(again->event.reminder_basis==CAL_REMINDER_AUTO&&again->event.reminder_days==0);
            CHECK(cal_occurrence_at(again,again->event.start,ny_offset,NULL,&occurrence)==1);
            CHECK(cal_reminder_deadline(&occurrence,ny_offset,NULL,&deadline)==1);
            CHECK(deadline==cal_wall_seconds(when(2026,11,1,4,0)));
        }
        free(again);free(formatted);
    }
    s->event.all_day=false;s->event.start=when(2026,11,1,2,30);s->event.end=when(2026,11,1,3,30);strcpy(s->event.zone,"America/New_York");
    for(int lead=5;lead<=120;lead=lead==5?15:lead==15?120:121){
        CHECK(!cal_set_reminder_minutes(&s->event,lead));CHECK(cal_occurrence_at(s,s->event.start,ny_offset,NULL,&occurrence)==1);
        CHECK(cal_reminder_deadline(&occurrence,ny_offset,NULL,&deadline)==1);CHECK(deadline==occurrence.start-(int64_t)lead*60);
    }
    CHECK(!cal_set_reminder_minutes(&s->event,-1));deadline=123;
    CHECK(cal_reminder_deadline(&occurrence,ny_offset,NULL,&deadline)==0);CHECK(deadline==123);
    CHECK(cal_set_reminder_minutes(&s->event,40321)<0);CHECK(s->event.reminder_minutes==-1);
    s->event.reminder_days=1;CHECK(cal_validate(s)<0);CHECK(cal_reminder_deadline(&occurrence,ny_offset,NULL,&deadline)<0);CHECK(deadline==123);
    s->event.reminder_basis=CAL_REMINDER_ELAPSED;s->event.reminder_minutes=1440;CHECK(cal_validate(s)<0);
    s->event.reminder_basis=CAL_REMINDER_NOMINAL;s->event.reminder_days=2;CHECK(cal_validate(s)<0);
    CHECK(!cal_set_reminder_minutes(&s->event,1440));CHECK(s->event.reminder_basis==CAL_REMINDER_AUTO&&s->event.reminder_days==0);
    free(s);
}
static void reminder(void)
{
    struct cal_series *s=example();struct cal_occurrence o;int64_t at=0;
    int64_t start=cal_wall_seconds(s->event.start);
    CHECK(cal_next_reminder(s,start-3600,start,NULL,NULL,&o,&at)==1);CHECK(at==start-1800);
    CHECK(cal_next_reminder(s,start-1700,start,NULL,NULL,&o,&at)==0);
    s->event.reminder_minutes=-1;CHECK(cal_next_reminder(s,start-3600,start,NULL,NULL,&o,&at)==0);free(s);
}
static void duration_import_refusals(void)
{
    struct cal_series *s=example(),*before=malloc(sizeof *before);CHECK(before);*before=*s;
    const char *rejected[]={
        "DTSTART;TZID=America/New_York:20261101T003000\nDURATION:PT24H\n",
        "DURATION:PT24H\nDTSTART;TZID=America/New_York:20261101T003000\n",
        "DTSTART;TZID=America/New_York:20261101T003000\nDURATION:P1D\n",
        "DTSTART:20261101T003000\nDURATION:PT30M\n",
        "DTSTART;VALUE=DATE:20261101\nDURATION:PT24H\n",
        "DTSTART:20261102T003000\nDTEND:20261102T013000\nAALARM:20261101T013000\n",
        "DTSTART;TZID=America/New_York:20261102T003000\nDTEND;TZID=America/New_York:20261102T013000\nDALARM:20261101T013000\n",
    };
    for(unsigned i=0;i<sizeof rejected/sizeof rejected[0];i++){
        char input[600];int n=snprintf(input,sizeof input,"BEGIN:VCALENDAR\nVERSION:2.0\nBEGIN:VEVENT\nUID:refusal@flip\nSUMMARY:Test\n%sEND:VEVENT\nEND:VCALENDAR\n",rejected[i]);
        CHECK(n>0&&(size_t)n<sizeof input);CHECK(cal_parse(s,input,(size_t)n)<0);CHECK(!memcmp(s,before,sizeof *s));
    }
    const char *utc="BEGIN:VCALENDAR\nVERSION:2.0\nBEGIN:VEVENT\nUID:safe@flip\nSUMMARY:Test\nDTSTART:20261101T003000Z\nDURATION:PT24H\nDALARM:20261031T003000Z\nEND:VEVENT\nEND:VCALENDAR\n";
    CHECK(!cal_parse(s,utc,strlen(utc)));CHECK(s->event.end.day==2&&s->event.end.hour==0&&s->event.end.minute==30);
    CHECK(s->event.reminder_basis==CAL_REMINDER_ELAPSED&&s->event.reminder_minutes==1440);
    struct cal_occurrence occurrence;int64_t deadline;
    CHECK(cal_occurrence_at(s,s->event.start,NULL,NULL,&occurrence)==1);CHECK(occurrence.end-occurrence.start==86400);
    CHECK(cal_reminder_deadline(&occurrence,NULL,NULL,&deadline)==1);CHECK(deadline==cal_wall_seconds(when(2026,10,31,0,30)));
    const char *date="BEGIN:VCALENDAR\nVERSION:2.0\nBEGIN:VEVENT\nUID:day@flip\nSUMMARY:Test\nDURATION:P2D\nDTSTART;VALUE=DATE:20261101\nEND:VEVENT\nEND:VCALENDAR\n";
    CHECK(!cal_parse(s,date,strlen(date)));CHECK(s->event.all_day&&s->event.end.day==3);
    CHECK(cal_occurrence_at(s,s->event.start,ny_offset,NULL,&occurrence)==1);CHECK(occurrence.end-occurrence.start==49*3600);
    free(before);free(s);
}
static void ics(void)
{
    struct cal_series *s=example(),*read=calloc(1,sizeof *read);CHECK(read);
    strcpy(s->event.title,"Meal, tea; \\ and a line\nאוכל");strcpy(s->event.location,"Main St");
    memset(s->event.note,'x',8000);s->event.note[8000]=0;s->event.rule=(struct cal_rule){.frequency=CAL_WEEKLY,.interval=2,.count=3};
    int n=cal_format(s,NULL,0);CHECK(n>8000);char *out=malloc((size_t)n+1);CHECK(out);CHECK(cal_format(s,out,(size_t)n+1)==n);
    size_t col=0;for(int i=0;i<n;i++){if(out[i]=='\n')col=0;else if(out[i]!='\r'){col++;CHECK(col<=75);}}
    CHECK(!cal_parse(read,out,(size_t)n));CHECK(!strcmp(read->event.title,s->event.title));CHECK(!strcmp(read->event.note,s->event.note));CHECK(read->event.rule.interval==2);
    char *again=malloc((size_t)n+1);CHECK(again);CHECK(cal_format(read,again,(size_t)n+1)==n);CHECK(!strcmp(out,again));
    struct cal_series *before=malloc(sizeof *before);CHECK(before);*before=*read;
    CHECK(cal_parse(read,"garbage",7)<0);CHECK(!memcmp(read,before,sizeof *read));
    const char *unsupported="BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:x\r\nSUMMARY:Test\r\nDTSTART:20261124T090000Z\r\nDTEND:20261124T100000Z\r\nRRULE:FREQ=MONTHLY;BYDAY=2TU\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n";
    CHECK(cal_parse(read,unsupported,strlen(unsupported))<0);CHECK(!memcmp(read,before,sizeof *read));
    const char *all="BEGIN:VCALENDAR\nVERSION:2.0\nBEGIN:VEVENT\nUID:all\nSUMMARY:Day\nDTSTART;VALUE=DATE:20261124\nEND:VEVENT\nEND:VCALENDAR\n";
    CHECK(!cal_parse(read,all,strlen(all)));CHECK(read->event.all_day);CHECK(read->event.end.day==25);
    CHECK(cal_format(read,again,(size_t)n+1)>0);CHECK(strstr(again,"DTSTART;VALUE=DATE:20261124"));
    const char *qp="BEGIN:VCALENDAR\nVERSION:1.0\nBEGIN:VEVENT\nUID:qp\nSUMMARY;ENCODING=QUOTED-PRINTABLE;CHARSET=UTF-8:Ca=66=C3=A9\nDTSTART:20261124T090000Z\nDTEND:20261124T100000Z\nEND:VEVENT\nEND:VCALENDAR\n";
    CHECK(!cal_parse(read,qp,strlen(qp)));CHECK(!strcmp(read->event.title,"Café"));
    const char *legacy_alarm="BEGIN:VCALENDAR\nVERSION:1.0\nBEGIN:VEVENT\nUID:legacy\nSUMMARY:Test\nDTEND:20261124T100000Z\nDTSTART:20261124T090000Z\nDALARM:20261124T083000Z\nEND:VEVENT\nEND:VCALENDAR\n";
    CHECK(!cal_parse(read,legacy_alarm,strlen(legacy_alarm)));CHECK(read->event.reminder_minutes==30);
    CHECK(cal_format(s,again,2)<0);CHECK(again[1]==0);
    /* Malformed inputs never alter a previous valid result, including NUL and truncated records. */
    *before=*read;
    unsigned rng=0x7312u;char noise[160];
    for(unsigned i=0;i<2000;i++){
        size_t size=i%sizeof noise+1;
        for(size_t j=0;j<size;j++){rng=rng*1664525u+1013904223u;noise[j]=(char)(rng>>24);}
        CHECK(cal_parse(read,noise,size)<0);CHECK(!memcmp(read,before,sizeof *read));
    }
    const char *bad_duration="BEGIN:VCALENDAR\nVERSION:2.0\nBEGIN:VEVENT\nUID:x\nSUMMARY:x\nDTSTART:20261124T090000Z\nDURATION:PT2\nEND:VEVENT\nEND:VCALENDAR\n";
    CHECK(cal_parse(read,bad_duration,strlen(bad_duration))<0);
    free(before);free(out);free(again);free(read);free(s);
}
static int visit(const struct cal_series *s,void *ctx){(*(unsigned *)ctx)++;CHECK(s->event.uid[0]);return 0;}
static void store(void)
{
    char root[CAL_TEST_DIRECTORY_CAP];CHECK(calendar_test_directory(root,"calendar-store-test"));struct cal_series *s=example(),*read=calloc(1,sizeof *read);CHECK(read);
    strcpy(s->event.uid,"../unsafe/../../uid: @example");CHECK(!cal_store_save(root,s,-1));CHECK(s->event.sequence==0);
    CHECK(!cal_store_read(root,s->event.uid,read));CHECK(!strcmp(read->event.title,s->event.title));
    struct stat st;CHECK(!stat(root,&st));CHECK((st.st_mode&0777)==0700);
    DIR *opened=opendir(root);CHECK(opened);struct dirent *entry;char saved[512]={0};
    while((entry=readdir(opened))){size_t n=strlen(entry->d_name);if(n>=4&&!strcmp(entry->d_name+n-4,".ics")){snprintf(saved,sizeof saved,"%s/%s",root,entry->d_name);}}
    closedir(opened);CHECK(saved[0]);CHECK(!stat(saved,&st));CHECK((st.st_mode&0777)==0600);
    CHECK(!chmod(saved,0644));CHECK(cal_store_read(root,s->event.uid,read)<0);CHECK(cal_store_save(root,s,0)<0);CHECK(!chmod(saved,0600));
    char target[512];snprintf(target,sizeof target,"%s/target",root);CHECK(!rename(saved,target));CHECK(!symlink(target,saved));
    CHECK(cal_store_read(root,s->event.uid,read)<0);CHECK(cal_store_save(root,s,0)<0);CHECK(!unlink(saved));CHECK(!rename(target,saved));
    CHECK(cal_store_save(root,s,-1)<0&&errno==EEXIST);strcpy(s->event.title,"Changed");CHECK(!cal_store_save(root,s,0));CHECK(s->event.sequence==1);
    CHECK(cal_store_save(root,read,0)<0&&errno==ESTALE);CHECK(cal_store_delete(root,s->event.uid,0)<0&&errno==ESTALE);
    unsigned count=0,skipped=0;CHECK(!cal_store_scan(root,visit,&count,&skipped));CHECK(count==1&&skipped==0);
    char corrupt[512];snprintf(corrupt,sizeof corrupt,"%s/corrupt.ics",root);FILE *f=fopen(corrupt,"w");CHECK(f);CHECK(fputs("broken",f)>=0);CHECK(!fclose(f));CHECK(!chmod(corrupt,0600));
    count=0;CHECK(!cal_store_scan(root,visit,&count,&skipped));CHECK(count==1&&skipped==1);CHECK(!access(corrupt,F_OK));
    CHECK(!cal_store_delete(root,s->event.uid,1));CHECK(cal_store_read(root,s->event.uid,read)<0&&errno==ENOENT);
    CHECK(!unlink(corrupt));
    for(unsigned i=0;i<CAL_MAX_SERIES;i++){
        snprintf(corrupt,sizeof corrupt,"%s/broken-%u.ics",root,i);int fd=open(corrupt,O_WRONLY|O_CREAT|O_EXCL,0600);CHECK(fd>=0);CHECK(!close(fd));
    }
    CHECK(cal_store_save(root,s,-1)<0&&errno==ENOSPC);
    count=0;CHECK(!cal_store_scan(root,visit,&count,&skipped));CHECK(count==0&&skipped==CAL_MAX_SERIES);
    snprintf(corrupt,sizeof corrupt,"%s/broken-extra.ics",root);int fd=open(corrupt,O_WRONLY|O_CREAT|O_EXCL,0600);CHECK(fd>=0);CHECK(!close(fd));
    CHECK(cal_store_scan(root,visit,&count,&skipped)<0&&errno==E2BIG);CHECK(!unlink(corrupt));
    for(unsigned i=0;i<CAL_MAX_SERIES;i++){snprintf(corrupt,sizeof corrupt,"%s/broken-%u.ics",root,i);CHECK(!unlink(corrupt));}
    snprintf(corrupt,sizeof corrupt,"%s/.calendar.lock",root);CHECK(!unlink(corrupt));CHECK(!rmdir(root));free(s);free(read);
}
int main(void){dates();recurrence();dst();timed_recurrence_duration();error_classification();exact_lookup();first_occurrence();until_types();reminder_dst();reminder();duration_import_refusals();ics();store();printf("%u checks PASS\n",checks);return 0;}
