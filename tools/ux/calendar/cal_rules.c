#include "cal_rules.h"
#include <errno.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int bad(int error) { errno = error; return -1; }
static int month_days(int y,int m)
{
    static const int days[]={31,28,31,30,31,30,31,31,30,31,30,31};
    return days[m-1]+(m==2 && !(y%4) && (y%100 || !(y%400)));
}
bool cal_when_valid(struct cal_when w)
{
    return w.year>=1970 && w.year<=2037 && w.month>=1 && w.month<=12 && w.day>=1
        && w.day<=month_days(w.year,w.month) && w.hour>=0 && w.hour<24 && w.minute>=0 && w.minute<60
        && w.second>=0 && w.second<60;
}
/* Gregorian civil-date conversion, 400-year eras (Howard Hinnant's public-domain algorithm). */
int64_t cal_wall_seconds(struct cal_when w)
{
    if(!cal_when_valid(w))return -1;
    int y=w.year-(w.month<=2),era=y/400,yoe=y-era*400;
    int doy=(153*(w.month+(w.month>2?-3:9))+2)/5+w.day-1;
    return ((int64_t)era*146097+yoe*365+yoe/4-yoe/100+doy-719468)*86400
        +w.hour*3600+w.minute*60+w.second;
}
struct cal_when cal_when_from_wall(int64_t seconds)
{
    if(seconds<0 || seconds>2145916799LL)return (struct cal_when){0};
    int64_t z=seconds/86400+719468,era=z/146097;
    int doe=(int)(z-era*146097),yoe=(doe-doe/1460+doe/36524-doe/146096)/365;
    int y=yoe+(int)era*400,doy=doe-(365*yoe+yoe/4-yoe/100),mp=(5*doy+2)/153;
    int d=doy-(153*mp+2)/5+1,m=mp+(mp<10?3:-9);y+=m<=2;
    return (struct cal_when){y,m,d,(int)(seconds%86400/3600),(int)(seconds%3600/60),(int)(seconds%60)};
}
struct cal_when cal_add_days(struct cal_when w,int days)
{
    int64_t t=cal_wall_seconds(w);return t<0?(struct cal_when){0}:cal_when_from_wall(t+(int64_t)days*86400);
}
int cal_when_compare(struct cal_when a,struct cal_when b)
{
    int64_t x=cal_wall_seconds(a),y=cal_wall_seconds(b);return (x>y)-(x<y);
}
int cal_weekday(struct cal_when w)
{
    int64_t t=cal_wall_seconds(w);return t<0?-1:(int)((t/86400+4)%7);
}
bool cal_series_error_local(int error)
{
    return error==ENOENT||error==ENOTSUP||error==EINVAL||error==ERANGE||error==EDOM||error==E2BIG;
}
static int zone_seconds(const char *zone,int64_t utc,cal_zone_offset callback,void *context,long *offset)
{
    if(!callback)return bad(ENOTSUP);
    errno=0;
    if(!callback(zone,utc,offset,context))return bad(errno?errno:ENOENT);
    if(*offset< -86400||*offset>86400)return bad(EINVAL);
    return 0;
}
int cal_resolve(struct cal_when w,const char *zone,cal_zone_offset offset,void *ctx,int64_t *utc)
{
    int64_t wall=cal_wall_seconds(w),best=INT64_MAX;long off;
    if(wall<0 || !zone || !utc)return bad(EINVAL);
    if(!strcmp(zone,"UTC")){*utc=wall;return 0;}
    if(!offset)return bad(ENOTSUP);
    /* Try both sides of a transition. Repeated local times resolve to the first occurrence;
     * nonexistent wall times fail (RRULE skips them per RFC5545). Never mutate process TZ. */
    for(int day=-1;day<=1;day++){
        if(zone_seconds(zone,wall+(int64_t)day*86400,offset,ctx,&off))return -1;
        int64_t candidate=wall-off;long actual;
        if(zone_seconds(zone,candidate,offset,ctx,&actual))return -1;
        if(candidate+actual==wall && candidate<best)best=candidate;
    }
    if(best==INT64_MAX)return bad(EDOM);
    *utc=best;return 0;
}
static bool text(const char *s,size_t n)
{
    const unsigned char *p=(const unsigned char *)s;
    if(!memchr(s,0,n))return false;
    while(*p){
        if(*p<32 && *p!='\n' && *p!='\t')return false;
        if(*p<128){p++;continue;}
        unsigned need=*p>=0xc2&&*p<=0xdf?1:*p>=0xe0&&*p<=0xef?2:*p>=0xf0&&*p<=0xf4?3:0;
        if(!need)return false;
        unsigned code=*p&((1u<<(6-need))-1);p++;
        for(unsigned i=0;i<need;i++){if((*p&0xc0)!=0x80)return false;code=(code<<6)|(*p++&63);}
        if((need==1&&code<128)||(need==2&&code<2048)||(need==3&&code<65536)||code>0x10ffff||(code>=0xd800&&code<=0xdfff))return false;
    }
    return true;
}
static int event_valid(const struct cal_event *e)
{
    if(!text(e->uid,sizeof e->uid)||!e->uid[0]||!text(e->title,sizeof e->title)||!e->title[0]
       ||!text(e->location,sizeof e->location)||!text(e->note,sizeof e->note)
       ||!text(e->zone,sizeof e->zone)||!text(e->tone,sizeof e->tone)
       ||!cal_when_valid(e->start)||!cal_when_valid(e->end)||cal_when_compare(e->start,e->end)>=0
       ||e->reminder_minutes < -1 || e->reminder_minutes>40320
       ||e->sequence>1000000000u||e->stamp<0||e->modified<0||e->stamp>2145916799LL||e->modified>2145916799LL)return bad(EINVAL);
    if(e->reminder_basis<CAL_REMINDER_AUTO||e->reminder_basis>CAL_REMINDER_NOMINAL
       ||(e->reminder_basis!=CAL_REMINDER_NOMINAL&&e->reminder_days)
       ||(e->reminder_basis==CAL_REMINDER_NOMINAL&&(!e->reminder_days||e->reminder_days>28
          ||e->reminder_minutes<(int)e->reminder_days*1440))
       ||(e->reminder_minutes<0&&e->reminder_basis!=CAL_REMINDER_AUTO))return bad(EINVAL);
    if(e->all_day && (e->start.hour||e->start.minute||e->start.second||e->end.hour||e->end.minute||e->end.second))return bad(EINVAL);
    for(const char *p=e->zone;*p;p++)if(!((*p>='a'&&*p<='z')||(*p>='A'&&*p<='Z')||(*p>='0'&&*p<='9')||strchr("/_+-",*p)))return bad(EINVAL);
    const struct cal_rule *r=&e->rule;
    if(r->frequency<CAL_ONCE||r->frequency>CAL_YEARLY||r->interval>366||r->count>730
       ||r->weekdays>127||r->week_start>6||r->month>12||r->monthday < -31||r->monthday>31
       ||(r->until.year && (!cal_when_valid(r->until)||r->count)))return bad(EINVAL);
    if(r->weekdays && (r->frequency!=CAL_WEEKLY || !(r->weekdays & (1u<<(unsigned)cal_weekday(e->start)))))return bad(ENOTSUP);
    if(r->month && r->month!=(unsigned)e->start.month)return bad(ENOTSUP);
    if(r->monthday && e->start.day!=(r->monthday>0?r->monthday:month_days(e->start.year,e->start.month)+r->monthday+1))return bad(ENOTSUP);
    if((r->monthday || r->month) && r->frequency!=CAL_MONTHLY && r->frequency!=CAL_YEARLY)return bad(ENOTSUP);
    return 0;
}
int cal_validate(const struct cal_series *s)
{
    if(!s || event_valid(&s->event))return bad(EINVAL);
    if(s->nexdates>CAL_EXDATES || s->noverrides>CAL_OVERRIDES)return bad(E2BIG);
    for(unsigned i=0;i<s->nexdates;i++)if(!cal_when_valid(s->exdates[i]))return bad(EINVAL);
    for(unsigned i=0;i<s->noverrides;i++){
        if(!cal_when_valid(s->overrides[i].original)||event_valid(&s->overrides[i].event)
           ||strcmp(s->overrides[i].event.uid,s->event.uid)||s->overrides[i].event.rule.frequency!=CAL_ONCE)return bad(EINVAL);
        for(unsigned j=0;j<i;j++)if(!cal_when_compare(s->overrides[i].original,s->overrides[j].original))return bad(EINVAL);
    }
    return 0;
}
struct occurrences { struct cal_occurrence *items;size_t count,capacity;int64_t from,to;cal_zone_offset offset;void *zone; };
static int occurrence_resolve(const struct cal_event *e,struct cal_when original,struct cal_when start,
                              cal_zone_offset offset,void *zone,struct cal_occurrence *out)
{
    int64_t begin,end;
    if(cal_resolve(start,e->zone,offset,zone,&begin))return -1;
    if(e->all_day){
        int64_t span=cal_wall_seconds(e->end)-cal_wall_seconds(e->start);
        struct cal_when finish=cal_when_from_wall(cal_wall_seconds(start)+span);
        if(!finish.year)return bad(ERANGE);
        if(cal_resolve(finish,e->zone,offset,zone,&end))return -1;
    }else{
        /* Stock EditEventHelper stores timed recurrence duration as UTC seconds.
         * DATE events above retain nominal local days; timed DTEND is exact. */
        int64_t first=begin,last;
        if(cal_when_compare(start,e->start)&&cal_resolve(e->start,e->zone,offset,zone,&first))return -1;
        if(cal_resolve(e->end,e->zone,offset,zone,&last))return -1;
        if(last<=first)return bad(EINVAL);
        end=begin+(last-first);
    }
    *out=(struct cal_occurrence){original,begin,end,e};return 0;
}
static int occurrence_add(struct occurrences *list,const struct cal_event *e,struct cal_when original,struct cal_when start)
{
    struct cal_occurrence value;
    if(occurrence_resolve(e,original,start,list->offset,list->zone,&value))return -1;
    if(value.end<=list->from||value.start>=list->to)return 0;
    if(list->count==10000)return bad(E2BIG);
    if(list->count==list->capacity){
        size_t cap=list->capacity?list->capacity*2:16;if(cap>10000)cap=10000;
        void *p=realloc(list->items,cap*sizeof *list->items);if(!p)return -1;
        list->items=p;list->capacity=cap;
    }
    list->items[list->count++]=value;return 0;
}
static bool excluded(const struct cal_series *s,struct cal_when w)
{
    for(unsigned i=0;i<s->nexdates;i++)if(!cal_when_compare(s->exdates[i],w))return true;
    for(unsigned i=0;i<s->noverrides;i++)if(!cal_when_compare(s->overrides[i].original,w))return true;
    return false;
}
static int order_occurrence(const void *a,const void *b)
{
    const struct cal_occurrence *x=a,*y=b;return (x->start>y->start)-(x->start<y->start);
}
static bool until_passed(const struct cal_rule *r,struct cal_when w,int64_t utc)
{
    if(!r->until.year)return false;
    return r->until_utc?utc>cal_wall_seconds(r->until):cal_when_compare(w,r->until)>0;
}
int cal_occurrences(const struct cal_series *s,int64_t from,int64_t to,cal_zone_offset offset,void *zone,cal_emit emit,void *ctx)
{
    if(cal_validate(s)||from>=to||!emit || from < -2764800LL || to > 2151446400LL)return bad(EINVAL);
    const struct cal_event *e=&s->event;const struct cal_rule *r=&e->rule;
    struct occurrences list={.from=from,.to=to,.offset=offset,.zone=zone};
    unsigned interval=r->interval?r->interval:1,seen=0,step=0;
    int result=0;int64_t base=cal_wall_seconds(e->start),span=cal_wall_seconds(e->end)-base;
    int64_t approximate=from-span-259200;unsigned first=0;
    if(!r->count && approximate>base){
        if(r->frequency==CAL_DAILY)first=(unsigned)((approximate-base)/86400/interval);
        if(r->frequency==CAL_WEEKLY)first=(unsigned)((approximate-base)/86400);
        struct cal_when near=cal_when_from_wall(approximate);
        if(near.year){
            if(r->frequency==CAL_MONTHLY)first=(unsigned)((near.year-e->start.year)*12+near.month-e->start.month)/interval;
            if(r->frequency==CAL_YEARLY)first=(unsigned)(near.year-e->start.year)/interval;
        }
    }
    for(unsigned n=first;step<10000;n++,step++){
        struct cal_when w=e->start;
        if(r->frequency==CAL_ONCE){if(n)break;}
        else if(r->frequency==CAL_DAILY)w=cal_add_days(w,(int)(n*interval));
        else if(r->frequency==CAL_WEEKLY){
            w=cal_add_days(w,(int)n);if(!w.year)break;
            int startday=(cal_weekday(e->start)-(int)(r->week_start_set?r->week_start:1)+7)%7;
            if(((n+(unsigned)startday)/7)%interval)continue;
            unsigned mask=r->weekdays?r->weekdays:(1u<<(unsigned)cal_weekday(e->start));
            if(!(mask&(1u<<(unsigned)cal_weekday(w))))continue;
        }else{
            int months=r->frequency==CAL_MONTHLY?(int)(n*interval):(int)(n*interval*12);
            int index=w.year*12+w.month-1+months;w.year=index/12;w.month=index%12+1;
            if(r->month){
                if(r->frequency==CAL_YEARLY)w.month=(int)r->month;
                else if(w.month!=(int)r->month)continue;
            }
            if(w.year>2037)break;
            if(r->monthday)w.day=r->monthday>0?r->monthday:month_days(w.year,w.month)+r->monthday+1;
            if(!cal_when_valid(w))continue; /* a 31st/29Feb absent in a period is skipped, never clamped */
        }
        if(!w.year)break;
        int64_t utc;
        if(cal_resolve(w,e->zone,offset,zone,&utc)){
            if(errno==EDOM)continue;
            result=-1;break;
        }
        if(until_passed(r,w,utc))break;
        if(r->count && seen>=r->count)break;
        seen++;
        if(utc>=to+172800)break;
        if(!excluded(s,w) && occurrence_add(&list,e,w,w)){result=-1;break;}
    }
    if(step>=10000)result=bad(E2BIG);
    for(unsigned i=0;!result && i<s->noverrides;i++){
        const struct cal_override *o=&s->overrides[i];
        if(occurrence_add(&list,&o->event,o->original,o->event.start))result=-1;
    }
    if(!result){if(list.count>1)qsort(list.items,list.count,sizeof *list.items,order_occurrence);
        for(size_t i=0;i<list.count;i++)if((result=emit(&list.items[i],ctx)))break;
    }
    free(list.items);return result;
}
struct occurrence_find {struct cal_when original;struct cal_occurrence result;bool found;};
static int occurrence_find_exact(const struct cal_occurrence *o,void *context)
{
    struct occurrence_find *find=context;
    if(cal_when_compare(find->original,o->original))return 0;
    find->result=*o;find->found=true;return 1;
}
int cal_occurrence_at(const struct cal_series *s,struct cal_when original,
                      cal_zone_offset offset,void *zone,struct cal_occurrence *out)
{
    if(!out||!cal_when_valid(original)||cal_validate(s))return bad(EINVAL);
    for(unsigned i=0;i<s->noverrides;i++)if(!cal_when_compare(original,s->overrides[i].original)){
        struct cal_occurrence value;
        if(occurrence_resolve(&s->overrides[i].event,original,s->overrides[i].event.start,offset,zone,&value))return -1;
        *out=value;return 1;
    }
    int64_t utc;
    if(cal_resolve(original,s->event.zone,offset,zone,&utc))return errno==EDOM?0:-1;
    struct occurrence_find find={.original=original};
    if(cal_occurrences(s,utc,utc+1,offset,zone,occurrence_find_exact,&find)<0)return -1;
    if(find.found)*out=find.result;
    return find.found;
}
struct first_occurrence {struct cal_occurrence value;bool found;};
static int first_candidate(const struct cal_occurrence *o,void *context)
{
    struct first_occurrence *first=context;
    first->value=*o;first->found=true;return 1; /* shared expansion already sorted the complete window */
}
int cal_first_occurrence(const struct cal_series *s,cal_zone_offset offset,void *zone,struct cal_occurrence *out)
{
    if(!out||cal_validate(s))return bad(EINVAL);
    /* Any callback offset is bounded to24h: these wall-field bounds therefore
     * cover every possible actual start without guessing a timezone or resolving
     * the master DTSTART early (a gap DTSTART may be skipped by recurrence). */
    int64_t lower=cal_wall_seconds(s->event.start)-86400;
    int64_t last=cal_wall_seconds(s->event.start)+86400+1;
    for(unsigned i=0;i<s->noverrides;i++){
        int64_t wall=cal_wall_seconds(s->overrides[i].event.start);
        if(wall-86400<lower)lower=wall-86400;
        if(wall+86400+1>last)last=wall+86400+1;
    }
    if(s->event.rule.frequency!=CAL_ONCE)last=2146003200LL;
    int64_t width=86400,maximum=4096LL*86400;
    for(unsigned window=0;window<16&&lower<last;window++){
        int64_t upper=lower+width;if(upper>last)upper=last;
        struct first_occurrence first={0};
        if(cal_occurrences(s,lower,upper,offset,zone,first_candidate,&first)<0)return -1;
        if(first.found){*out=first.value;return 1;}
        lower=upper;
        if(width<maximum){width*=8;if(width>maximum)width=maximum;}
    }
    return lower>=last?0:bad(E2BIG);
}
int cal_set_reminder_minutes(struct cal_event *event,int lead)
{
    if(!event||lead< -1||lead>40320)return bad(EINVAL);
    event->reminder_minutes=lead;event->reminder_basis=CAL_REMINDER_AUTO;event->reminder_days=0;return 0;
}
unsigned cal_reminder_nominal_days(const struct cal_event *event)
{
    if(event->reminder_basis==CAL_REMINDER_NOMINAL)return event->reminder_days;
    if(event->reminder_basis==CAL_REMINDER_AUTO&&event->all_day&&event->reminder_minutes>0
       &&event->reminder_minutes%1440==0)return (unsigned)event->reminder_minutes/1440;
    return 0;
}
int cal_reminder_deadline(const struct cal_occurrence *o,cal_zone_offset offset,void *zone,int64_t *deadline)
{
    if(!o||!o->event||!deadline||event_valid(o->event)||o->start< -86400||o->start>2146003199LL)return bad(EINVAL);
    const struct cal_event *event=o->event;
    if(event->reminder_minutes<0)return 0;
    unsigned days=cal_reminder_nominal_days(event);
    int64_t at=o->start;
    if(days){
        long seconds=0;
        if(strcmp(event->zone,"UTC")){
            if(zone_seconds(event->zone,o->start,offset,zone,&seconds))return -1;
        }
        struct cal_when local=cal_when_from_wall(o->start+seconds);
        if(!local.year)return bad(ERANGE);
        struct cal_when prior=cal_add_days(local,-(int)days);
        if(!prior.year)return bad(ERANGE);
        if(cal_resolve(prior,event->zone,offset,zone,&at))return -1;
    }
    *deadline=at-((int64_t)event->reminder_minutes-(int64_t)days*1440)*60;return 1;
}
struct reminder_find {int64_t from,to,deadline;struct cal_occurrence *out;bool found;cal_zone_offset offset;void *zone;};
static int reminder_candidate(const struct cal_occurrence *o,void *ctx)
{
    struct reminder_find *f=ctx;int64_t at;
    int result=cal_reminder_deadline(o,f->offset,f->zone,&at);
    if(result<=0)return result;
    if(at>=f->from && at<f->to && (!f->found || at<f->deadline)){
        f->deadline=at;*f->out=*o;f->found=true;
    }return 0;
}
int cal_next_reminder(const struct cal_series *s,int64_t from,int64_t to,cal_zone_offset offset,void *ctx,struct cal_occurrence *out,int64_t *deadline)
{
    if(!out||!deadline||from>=to||from< -2764800LL||to>2151446400LL)return bad(EINVAL);
    struct reminder_find f={.from=from,.to=to,.out=out,.offset=offset,.zone=ctx};
    int64_t lower=from< -2764800LL+172800?-2764800LL:from-172800;
    int64_t upper=to>2151446400LL-CAL_REMINDER_MAX_LEAD?2151446400LL:to+CAL_REMINDER_MAX_LEAD;
    if(cal_occurrences(s,lower,upper,offset,ctx,reminder_candidate,&f))return -1;
    if(f.found)*deadline=f.deadline;
    return f.found;
}
int cal_delete_occurrence(struct cal_series *s,struct cal_when original)
{
    if(!s||!cal_when_valid(original))return bad(EINVAL);
    for(unsigned i=0;i<s->nexdates;i++)if(!cal_when_compare(s->exdates[i],original))return 0;
    if(s->nexdates==CAL_EXDATES)return bad(ENOSPC);
    s->exdates[s->nexdates++]=original;
    for(unsigned i=0;i<s->noverrides;i++)if(!cal_when_compare(s->overrides[i].original,original)){
        memmove(&s->overrides[i],&s->overrides[i+1],(--s->noverrides-i)*sizeof s->overrides[0]);break;
    }return 0;
}
int cal_override_occurrence(struct cal_series *s,struct cal_when original,const struct cal_event *event)
{
    if(!s||!event||!cal_when_valid(original)||event_valid(event)||strcmp(s->event.uid,event->uid)||event->rule.frequency!=CAL_ONCE)return bad(EINVAL);
    unsigned i=0;while(i<s->noverrides && cal_when_compare(s->overrides[i].original,original))i++;
    if(i==CAL_OVERRIDES)return bad(ENOSPC);
    s->overrides[i]=(struct cal_override){.original=original,.event=*event};if(i==s->noverrides)s->noverrides++;
    for(i=0;i<s->nexdates;i++)if(!cal_when_compare(s->exdates[i],original)){
        memmove(&s->exdates[i],&s->exdates[i+1],(--s->nexdates-i)*sizeof s->exdates[0]);break;
    }return 0;
}
int cal_end_before(struct cal_series *s,struct cal_when original)
{
    if(!s||!cal_when_valid(original)||cal_when_compare(original,s->event.start)<=0)return bad(EINVAL);
    s->event.rule.count=0;s->event.rule.until=cal_when_from_wall(cal_wall_seconds(original)-1);
    s->event.rule.until_utc=false;
    for(unsigned i=0;i<s->noverrides;)if(cal_when_compare(s->overrides[i].original,original)>=0){
        memmove(&s->overrides[i],&s->overrides[i+1],(--s->noverrides-i)*sizeof s->overrides[0]);
    }else i++;
    return 0;
}
