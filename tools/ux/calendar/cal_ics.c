#include "cal_rules.h"
#include <ctype.h>
#include <errno.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>

static int invalid(int error){errno=error;return -1;}
static int number(const char *s,unsigned *out,unsigned maximum)
{
    if(!*s)return -1;
    unsigned n=0;for(;*s;s++){if(*s<'0'||*s>'9'||(unsigned)(*s-'0')>maximum||n>(maximum-(unsigned)(*s-'0'))/10)return -1;n=n*10+(unsigned)(*s-'0');}
    *out=n;return 0;
}
static int date_read(const char *s,struct cal_when *out,bool *utc,bool *date)
{
    size_t n=strlen(s);*utc=n==16 && s[15]=='Z';*date=n==8;
    if(n!=8&&n!=15&&!*utc)return invalid(EINVAL);
    int values[6]={0};const unsigned starts[]={0,4,6,9,11,13},lengths[]={4,2,2,2,2,2};
    for(unsigned i=0;i<(*date?3u:6u);i++)for(unsigned j=0;j<lengths[i];j++){
        char c=s[starts[i]+j];if(c<'0'||c>'9')return invalid(EINVAL);values[i]=values[i]*10+c-'0';
    }
    if(!*date && s[8]!='T')return invalid(EINVAL);
    *out=(struct cal_when){values[0],values[1],values[2],values[3],values[4],values[5]};
    return cal_when_valid(*out)?0:invalid(EINVAL);
}
static void date_write(struct cal_when w,bool date,bool utc,char out[20])
{
    if(date)snprintf(out,20,"%04d%02d%02d",w.year,w.month,w.day);
    else snprintf(out,20,"%04d%02d%02dT%02d%02d%02d%s",w.year,w.month,w.day,w.hour,w.minute,w.second,utc?"Z":"");
}
static int unescape(char *out,size_t cap,const char *in,bool quoted)
{
    size_t n=0;
    for(size_t i=0;in[i];i++){
        unsigned char c=(unsigned char)in[i];
        if(quoted && c=='='){
            if(!isxdigit((unsigned char)in[i+1]) || !in[i+2] || !isxdigit((unsigned char)in[i+2]))return invalid(EINVAL);
            char hex[3]={in[i+1],in[i+2],0};c=(unsigned char)strtoul(hex,NULL,16);i+=2;
        }else if(!quoted && c=='\\'){
            c=(unsigned char)in[++i];if(c=='n'||c=='N')c='\n';
            else if(c!='\\'&&c!=';'&&c!=',')return invalid(EINVAL);
        }
        if(c==0 || (c<32 && c!='\n' && c!='\t'))return invalid(EINVAL);
        if(n+1>=cap)return invalid(E2BIG);
        out[n++]=(char)c;
    }
    out[n]=0;return 0;
}
static int duration(const char *value,int64_t *seconds,bool allow_negative,unsigned *nominal_days)
{
    bool neg=*value=='-';if(neg){if(!allow_negative)return invalid(EINVAL);value++;}
    if(*value++!='P')return invalid(ENOTSUP);
    int64_t total=0;bool time=false,any=false;unsigned days=0;int previous=6;
    while(*value){
        if(*value=='T'){if(time||!value[1])return invalid(EINVAL);time=true;value++;continue;}
        unsigned n=0;const char *start=value;while(isdigit((unsigned char)*value))value++;
        if(start==value || value-start>8)return invalid(EINVAL);
        char num[10];memcpy(num,start,(size_t)(value-start));num[value-start]=0;
        if(number(num,&n,40320*60))return invalid(EINVAL);
        if(!*value)return invalid(EINVAL);
        char unit=*value++;int multiplier=0,rank=0;
        if(!time && unit=='D'){multiplier=86400;rank=4;}
        if(!time && unit=='W'){multiplier=604800;rank=5;if(any||*value)return invalid(EINVAL);}
        if(time && unit=='H'){multiplier=3600;rank=3;}
        if(time && unit=='M'){multiplier=60;rank=2;}
        if(time && unit=='S'){multiplier=1;rank=1;}
        if(!multiplier||rank>=previous)return invalid(EINVAL);
        previous=rank;
        if((int64_t)n*multiplier>40320*60 || total+(int64_t)n*multiplier>40320*60)return invalid(ENOTSUP);
        if(unit=='D')days+=n;
        else if(unit=='W')days+=n*7;
        total+=(int64_t)n*multiplier;any=true;
    }
    if(!any)return invalid(EINVAL);
    *seconds=neg?-total:total;if(nominal_days)*nominal_days=days;return 0;
}

static int rule_read(char *value,struct cal_rule *r,bool *until_date)
{
    memset(r,0,sizeof *r);r->interval=1;unsigned seen=0;
    for(char *save=NULL,*part=strtok_r(value,";",&save);part;part=strtok_r(NULL,";",&save)){
        char *eq=strchr(part,'=');if(!eq)return invalid(EINVAL);*eq++=0;unsigned bit=0,n;
        if(!strcmp(part,"FREQ")){
            bit=1;const char *freq[]={"","DAILY","WEEKLY","MONTHLY","YEARLY"};
            for(unsigned i=1;i<5;i++)if(!strcmp(eq,freq[i]))r->frequency=(enum cal_frequency)i;
            if(!r->frequency)return invalid(ENOTSUP);
        }else if(!strcmp(part,"INTERVAL")){bit=2;if(number(eq,&r->interval,366)||!r->interval)return invalid(EINVAL);}
        else if(!strcmp(part,"COUNT")){bit=4;if(number(eq,&r->count,730)||!r->count)return invalid(EINVAL);}
        else if(!strcmp(part,"UNTIL")){bool date;bit=8;if(date_read(eq,&r->until,&r->until_utc,&date))return -1;*until_date=date;if(date){r->until.hour=23;r->until.minute=59;r->until.second=59;}}
        else if(!strcmp(part,"BYDAY")){
            bit=16;const char *days[]={"SU","MO","TU","WE","TH","FR","SA"};
            for(char *p=eq;*p;){unsigned day=7;for(unsigned i=0;i<7;i++)if(!strncmp(p,days[i],2))day=i;
                if(day==7)return invalid(ENOTSUP);
                r->weekdays|=1u<<day;p+=2;if(!*p)break;if(*p++!=','||!*p)return invalid(EINVAL);
            }
        }else if(!strcmp(part,"BYMONTHDAY")){bit=32;bool neg=*eq=='-';if(neg)eq++;if(number(eq,&n,31)||!n)return invalid(EINVAL);r->monthday=neg?-(int)n:(int)n;}
        else if(!strcmp(part,"BYMONTH")){bit=64;if(number(eq,&r->month,12)||!r->month)return invalid(EINVAL);}
        else if(!strcmp(part,"WKST")){
            bit=128;const char *days[]={"SU","MO","TU","WE","TH","FR","SA"};bool found=false;
            for(unsigned i=0;i<7;i++)if(!strcmp(eq,days[i])){r->week_start=i;r->week_start_set=true;found=true;}
            if(!found)return invalid(EINVAL);
        }
        else return invalid(ENOTSUP);
        if(seen&bit)return invalid(EINVAL);
        seen|=bit;
    }
    if(!(seen&1))return invalid(EINVAL);
    return 0;
}
static int datetime_property(char *params,const char *value,struct cal_when *when,char zone[CAL_ZONE],bool *date)
{
    bool utc;if(date_read(value,when,&utc,date))return -1;zone[0]=0;
    for(char *save=NULL,*p=strtok_r(params,";",&save);p;p=strtok_r(NULL,";",&save)){
        if(!strncmp(p,"TZID=",5)){
            if(utc||*date||strlen(p+5)>=CAL_ZONE||zone[0])return invalid(EINVAL);
            strcpy(zone,p+5);
        }else if(strcmp(p,*date?"VALUE=DATE":"VALUE=DATE-TIME"))return invalid(ENOTSUP);
    }
    if(utc)strcpy(zone,"UTC");
    return 0;
}
struct parsing {struct cal_series *s;struct cal_event current;struct cal_when original;char original_zone[CAL_ZONE],end_zone[CAL_ZONE];bool original_date,end_date,override,all_day,alarm,duration_set,until_date;int64_t duration;unsigned seen;bool saw_alarm;int level;unsigned events,duration_days;};
static int event_property(struct parsing *p,char *name,char *params,char *value)
{
    struct cal_event *e=&p->current;bool quoted=strstr(params,"ENCODING=QUOTED-PRINTABLE")!=NULL;
    unsigned bit=0;
    if(!strcmp(name,"UID")){bit=1;if(unescape(e->uid,sizeof e->uid,value,quoted))return -1;}
    else if(!strcmp(name,"SUMMARY")){bit=2;if(unescape(e->title,sizeof e->title,value,quoted))return -1;}
    else if(!strcmp(name,"LOCATION")){bit=4;if(unescape(e->location,sizeof e->location,value,quoted))return -1;}
    else if(!strcmp(name,"DESCRIPTION")){bit=8;if(unescape(e->note,sizeof e->note,value,quoted))return -1;}
    else if(!strcmp(name,"DTSTART")||!strcmp(name,"DTEND")||!strcmp(name,"RECURRENCE-ID")){
        char zone[CAL_ZONE];bool date;struct cal_when w;
        if(datetime_property(params,value,&w,zone,&date))return -1;
        if(!strcmp(name,"DTSTART")){bit=16;e->start=w;e->all_day=date;strcpy(e->zone,zone);}
        else if(!strcmp(name,"DTEND")){
            bit=32;e->end=w;p->end_date=date;strcpy(p->end_zone,zone);
        }else{bit=64;p->original=w;p->override=true;p->original_date=date;strcpy(p->original_zone,zone);}
    }else if(!strcmp(name,"RRULE")){bit=128;if(rule_read(value,&e->rule,&p->until_date))return -1;}
    else if(!strcmp(name,"SEQUENCE")){bit=256;if(number(value,&e->sequence,1000000000))return invalid(EINVAL);}
    else if(!strcmp(name,"X-FLIP-TONE")){bit=512;if(unescape(e->tone,sizeof e->tone,value,false))return -1;}
    else if(!strcmp(name,"DURATION")){
        bit=32;if(duration(value,&p->duration,false,&p->duration_days)||!p->duration)return invalid(EINVAL);
        p->duration_set=true;
    }else if(!strcmp(name,"AALARM")||!strcmp(name,"DALARM")){
        struct cal_when alarm;bool utc,date;
        if(p->saw_alarm||!(p->seen&16)||date_read(value,&alarm,&utc,&date)||date
           ||!utc||strcmp(e->zone,"UTC"))return invalid(ENOTSUP);
        int64_t lead=cal_wall_seconds(e->start)-cal_wall_seconds(alarm);
        if(lead<0||lead>40320*60||lead%60)return invalid(ENOTSUP);
        e->reminder_minutes=(int)(lead/60);e->reminder_basis=CAL_REMINDER_ELAPSED;e->reminder_days=0;p->saw_alarm=true;
    }else if(!strcmp(name,"EXDATE")){
        if(p->override)return invalid(ENOTSUP);
        for(char *save=NULL,*v=strtok_r(value,",",&save);v;v=strtok_r(NULL,",",&save)){
            if(p->s->nexdates==CAL_EXDATES)return invalid(E2BIG);
            char zone[CAL_ZONE],copy[256];bool date;if(strlen(params)>=sizeof copy)return invalid(E2BIG);strcpy(copy,params);
            if(datetime_property(copy,v,&p->s->exdates[p->s->nexdates++],zone,&date))return -1;
            if(!(p->seen&16)||date!=e->all_day||strcmp(zone,e->zone))return invalid(ENOTSUP);
        }
    }else if(!strcmp(name,"DTSTAMP")||!strcmp(name,"LAST-MODIFIED")||!strcmp(name,"CREATED")){
        struct cal_when w;bool utc,date;if(date_read(value,&w,&utc,&date)||date||!utc)return invalid(EINVAL);
        if(!strcmp(name,"DTSTAMP"))e->stamp=cal_wall_seconds(w);
        else if(!strcmp(name,"LAST-MODIFIED"))e->modified=cal_wall_seconds(w);
    }else if(!strcmp(name,"TRANSP")){if(strcmp(value,"OPAQUE")&&strcmp(value,"TRANSPARENT"))return invalid(ENOTSUP);}
    else if(!strcmp(name,"STATUS")){if(strcmp(value,"CONFIRMED")&&strcmp(value,"TENTATIVE"))return invalid(ENOTSUP);}
    else if(strncmp(name,"X-",2))return invalid(ENOTSUP);
    if(bit && p->seen&bit)return invalid(EINVAL);
    p->seen|=bit;return 0;
}
static int parse_line(struct parsing *p,char *line)
{
    char *colon=strchr(line,':');if(!colon)return invalid(EINVAL);*colon++=0;
    char *params=strchr(line,';');if(params)*params++=0;else params=line+strlen(line);
    if(!strcmp(line,"BEGIN")){
        if(!strcmp(colon,"VCALENDAR") && !p->level){p->level=1;return 0;}
        if(!strcmp(colon,"VEVENT") && p->level==1){
            p->level=2;p->seen=0;p->override=false;p->saw_alarm=false;p->duration_set=false;p->until_date=false;
            memset(&p->current,0,sizeof p->current);p->current.reminder_minutes=-1;return 0;
        }
        if(!strcmp(colon,"VALARM") && p->level==2 && !p->saw_alarm){p->level=3;p->alarm=false;p->saw_alarm=true;return 0;}
        return invalid(ENOTSUP);
    }
    if(!strcmp(line,"END")){
        if(!strcmp(colon,"VALARM")&&p->level==3){if(!p->alarm)return invalid(EINVAL);p->level=2;return 0;}
        if(!strcmp(colon,"VEVENT")&&p->level==2){
            if((p->seen&19)!=19)return invalid(EINVAL);
            if(p->current.rule.until.year && p->until_date!=p->current.all_day)return invalid(EINVAL);
            if(p->duration_set){
                bool nominal_date=p->current.all_day&&p->duration_days&&p->duration==(int64_t)p->duration_days*86400;
                bool exact_utc=!p->current.all_day&&!strcmp(p->current.zone,"UTC");
                if(!nominal_date&&!exact_utc)return invalid(ENOTSUP);
                p->current.end=cal_when_from_wall(cal_wall_seconds(p->current.start)+p->duration);
            }
            else if((p->seen&32) && (p->end_date!=p->current.all_day||strcmp(p->end_zone,p->current.zone)))return invalid(ENOTSUP);
            if(!(p->seen&32)){
                if(!p->current.all_day)return invalid(ENOTSUP);
                p->current.end=cal_add_days(p->current.start,1);
            }
            if(p->override){
                if(!p->events||strcmp(p->current.uid,p->s->event.uid)||p->s->noverrides==CAL_OVERRIDES
                   ||p->original_date!=p->s->event.all_day||strcmp(p->original_zone,p->s->event.zone))return invalid(ENOTSUP);
                p->s->overrides[p->s->noverrides++]=(struct cal_override){p->original,p->current};
            }else{if(p->events)return invalid(ENOTSUP);p->s->event=p->current;}
            p->events++;p->level=1;return 0;
        }
        if(!strcmp(colon,"VCALENDAR")&&p->level==1&&p->events){p->level=4;return 0;}
        return invalid(EINVAL);
    }
    if(p->level==1){
        if(!strcmp(line,"VERSION")){if(strcmp(colon,"2.0")&&strcmp(colon,"1.0"))return invalid(ENOTSUP);return 0;}
        if(!strcmp(line,"PRODID")||!strcmp(line,"CALSCALE")||!strcmp(line,"X-WR-CALNAME"))return 0;
        if(!strcmp(line,"METHOD")&&!strcmp(colon,"PUBLISH"))return 0;
        return !strncmp(line,"X-",2)?0:invalid(ENOTSUP);
    }
    if(p->level==3){
        if(!strcmp(line,"ACTION"))return !strcmp(colon,"DISPLAY")?0:invalid(ENOTSUP);
        if(!strcmp(line,"DESCRIPTION"))return 0;
        if(!strcmp(line,"TRIGGER")){
            if(p->alarm||(*params&&strcmp(params,"RELATED=START")))return invalid(ENOTSUP);
            int64_t seconds;unsigned days;
            if(duration(colon,&seconds,true,&days)||seconds>0||seconds%60)return invalid(ENOTSUP);
            p->current.reminder_minutes=(int)(-seconds/60);
            p->current.reminder_basis=days?CAL_REMINDER_NOMINAL:CAL_REMINDER_ELAPSED;
            p->current.reminder_days=days;p->alarm=true;return 0;
        }
        return invalid(ENOTSUP);
    }
    if(p->level==2)return event_property(p,line,params,colon);
    return invalid(EINVAL);
}
int cal_parse(struct cal_series *out,const char *bytes,size_t length)
{
    if(!out||!bytes||!length||length>CAL_ICS_MAX||memchr(bytes,0,length))return invalid(EINVAL);
    struct cal_series *s=calloc(1,sizeof *s);char *line=malloc(20000);if(!s||!line){free(s);free(line);return -1;}
    struct parsing p={.s=s};size_t used=0;int result=0;
    for(size_t pos=0;pos<length;){
        size_t start=pos;while(pos<length&&bytes[pos]!='\n')pos++;
        size_t n=pos-start;if(n&&bytes[start+n-1]=='\r')n--;if(pos<length)pos++;
        bool continuation=n&&(bytes[start]==' '||bytes[start]=='\t');
        bool soft=used && line[used-1]=='=' && strstr(line,"ENCODING=QUOTED-PRINTABLE");
        if(used&&!continuation&&!soft){line[used]=0;if(parse_line(&p,line)){result=-1;break;}used=0;}
        if(soft)used--;
        if(continuation){start++;n--;}
        if(used+n>=20000){result=invalid(E2BIG);break;}
        memcpy(line+used,bytes+start,n);used+=n;line[used]=0;
    }
    if(!result&&used){line[used]=0;result=parse_line(&p,line);}
    if(!result && (p.level!=4 || cal_validate(s)))result=invalid(EINVAL);
    if(!result)*out=*s;
    free(s);free(line);return result;
}
struct output {char *bytes;size_t capacity,used;};
static void add(struct output *o,const char *s,size_t n)
{
    if(o->capacity && o->used<o->capacity-1){size_t copy=n;if(copy>o->capacity-1-o->used)copy=o->capacity-1-o->used;memcpy(o->bytes+o->used,s,copy);}
    o->used+=n;
}
static void logical_line(struct output *o,const char *name,const char *value,bool escape)
{
    size_t col=0;for(unsigned part=0;part<2;part++){
        const unsigned char *s=(const unsigned char *)(part?value:name);
        for(size_t i=0;s[i];i++){
            char encoded[2];size_t n=1;encoded[0]=(char)s[i];
            if(part&&escape){if(s[i]=='\n'){encoded[0]='\\';encoded[1]='n';n=2;}else if(s[i]=='\\'||s[i]==';'||s[i]==','){encoded[0]='\\';encoded[1]=(char)s[i];n=2;}}
            /* Fold before a complete UTF-8 scalar, never between its continuation bytes. */
            unsigned utf=1;if(s[i]>=0xc0&&s[i]<0xe0)utf=2;else if(s[i]>=0xe0&&s[i]<0xf0)utf=3;else if(s[i]>=0xf0)utf=4;
            if(col+(n==1?utf:(unsigned)n)>75){add(o,"\r\n ",3);col=1;}
            add(o,encoded,n);col+=n;
        }
    }add(o,"\r\n",2);
}
static void date_line(struct output *o,const char *name,struct cal_when when,const struct cal_event *e)
{
    char key[160],value[20];bool utc=!strcmp(e->zone,"UTC");date_write(when,e->all_day,utc,value);
    snprintf(key,sizeof key,"%s%s%s:",name,e->all_day?";VALUE=DATE":(!utc&&e->zone[0]?";TZID=":""),!e->all_day&&!utc?e->zone:"");
    logical_line(o,key,value,false);
}
static void event_format(struct output *o,const struct cal_event *e,const struct cal_when *original,const struct cal_series *s)
{
    logical_line(o,"BEGIN:","VEVENT",false);logical_line(o,"UID:",e->uid,true);
    char num[20];
    if(e->stamp){date_write(cal_when_from_wall(e->stamp),false,true,num);logical_line(o,"DTSTAMP:",num,false);}
    if(e->modified){date_write(cal_when_from_wall(e->modified),false,true,num);logical_line(o,"LAST-MODIFIED:",num,false);}
    snprintf(num,sizeof num,"%u",e->sequence);logical_line(o,"SEQUENCE:",num,false);
    logical_line(o,"SUMMARY:",e->title,true);
    date_line(o,"DTSTART",e->start,e);date_line(o,"DTEND",e->end,e);
    if(original)date_line(o,"RECURRENCE-ID",*original,&s->event);
    if(e->location[0])logical_line(o,"LOCATION:",e->location,true);
    if(e->note[0])logical_line(o,"DESCRIPTION:",e->note,true);
    if(e->tone[0])logical_line(o,"X-FLIP-TONE:",e->tone,true);
    if(e->rule.frequency){
        const struct cal_rule *r=&e->rule;const char *freq[]={"","DAILY","WEEKLY","MONTHLY","YEARLY"};
        char rule[300],part[90];snprintf(rule,sizeof rule,"FREQ=%s",freq[r->frequency]);
        if(r->interval>1){snprintf(part,sizeof part,";INTERVAL=%u",r->interval);strcat(rule,part);}
        if(r->count){snprintf(part,sizeof part,";COUNT=%u",r->count);strcat(rule,part);}
        if(r->until.year){char when[20];date_write(r->until,e->all_day,r->until_utc,when);strcat(rule,";UNTIL=");strcat(rule,when);}
        if(r->weekdays){const char *days[]={"SU","MO","TU","WE","TH","FR","SA"};strcat(rule,";BYDAY=");bool comma=false;for(unsigned i=0;i<7;i++)if(r->weekdays&(1u<<i)){if(comma)strcat(rule,",");strcat(rule,days[i]);comma=true;}}
        if(r->week_start_set){const char *days[]={"SU","MO","TU","WE","TH","FR","SA"};strcat(rule,";WKST=");strcat(rule,days[r->week_start]);}
        if(r->monthday){snprintf(part,sizeof part,";BYMONTHDAY=%d",r->monthday);strcat(rule,part);}
        if(r->month){snprintf(part,sizeof part,";BYMONTH=%u",r->month);strcat(rule,part);}
        logical_line(o,"RRULE:",rule,false);
    }
    if(!original)for(unsigned i=0;i<s->nexdates;i++)date_line(o,"EXDATE",s->exdates[i],e);
    if(e->reminder_minutes>=0){
        logical_line(o,"BEGIN:","VALARM",false);logical_line(o,"ACTION:","DISPLAY",false);
        logical_line(o,"DESCRIPTION:","Reminder",true);char trigger[64];
        unsigned days=cal_reminder_nominal_days(e);int rest=e->reminder_minutes-(int)days*1440;
        if(days&&rest)snprintf(trigger,sizeof trigger,"-P%uDT%dM",days,rest);
        else if(days)snprintf(trigger,sizeof trigger,"-P%uD",days);
        else snprintf(trigger,sizeof trigger,"%sPT%dM",rest?"-":"",rest);
        logical_line(o,"TRIGGER:",trigger,false);logical_line(o,"END:","VALARM",false);
    }logical_line(o,"END:","VEVENT",false);
}
int cal_format(const struct cal_series *s,char *out,size_t capacity)
{
    if(!s||(!out&&capacity)||cal_validate(s))return invalid(EINVAL);
    struct output o={out,capacity,0};logical_line(&o,"BEGIN:","VCALENDAR",false);
    logical_line(&o,"VERSION:","2.0",false);logical_line(&o,"PRODID:","-//flip//Calendar//EN",false);
    event_format(&o,&s->event,NULL,s);
    for(unsigned i=0;i<s->noverrides;i++)event_format(&o,&s->overrides[i].event,&s->overrides[i].original,s);
    logical_line(&o,"END:","VCALENDAR",false);
    if(capacity)out[o.used<capacity?o.used:capacity-1]=0;
    if(o.used>CAL_ICS_MAX)return invalid(E2BIG);
    if(o.used>=capacity && capacity){errno=ENOSPC;return -1;}
    return (int)o.used;
}
