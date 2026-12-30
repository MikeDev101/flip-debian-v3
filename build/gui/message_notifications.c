/* Event-driven message notifications; widgets and key routing belong to shared controls. */
#include "flipui.h"
#include "store_outcome.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define NOTICE_LIMIT 50u
struct message_notice {char *row,*field[7];time_t received;};   /* field[6]: received, raw Unix seconds */
static struct message_notice notices[NOTICE_LIMIT];
static unsigned count;
static struct job_once load;              /* notifications-ui, one at a time */
static bool want_announce,mutating,initialized,failed;
/* The messages announced: a card's tag is its place in the count of them, tag%ANNOUNCED its place here. */
#define ANNOUNCED 16u
static struct {char thread[65],message[65],peer[1024];bool quiet;} cards[ANNOUNCED];
static unsigned announced,seen;          /* how many, and how many of those have been on the main display */
static time_t announced_at;
static char dismissing[ANNOUNCED][65];static unsigned waiting;   /* dismissed while the store was busy */
static void requested(void);
static bool previews(void){return settings_read_int("message_preview",1)!=0 && !lock_hides_content();}
unsigned message_notifications_count(void){return count;}
int message_notifications_state(void){return failed?-1:initialized?1:0;}
static const char *sender(const struct message_notice *n){return previews()?contacts_name(n->field[4]):"Messages";}
static const char *preview(const struct message_notice *n){return previews()?n->field[5]:"New message";}
const char *message_notifications_sender(void){return count?sender(&notices[0]):"";}
const char *message_notifications_preview(void){return count?preview(&notices[0]):"";}
static void dismiss(const char *message);
static void dismissed(int status,const char *output,void *user)
{
 (void)output;(void)user;mutating=false;
 if(status)shell_toast_outcome(store_outcome_text(status,NULL,"Could not dismiss"));
 if(waiting){char next[65];snprintf(next,sizeof next,"%s",dismissing[--waiting]);dismiss(next);}
 else message_notifications_refresh(false);
}
static void dismiss(const char *message)
{
 if(mutating){if(message && waiting<ANNOUNCED)snprintf(dismissing[waiting++],sizeof *dismissing,"%s",message);return;}
 mutating=true;const char *argv[]={"flip-message","notifications-dismiss",message,NULL};
 job_run_argv(argv,dismissed,NULL,true);
}
void message_notifications_clear(void){shell_notice_hide();waiting=0;dismiss(NULL);}
static void chosen(bool open,unsigned tag)
{
 if(open)apps_open_conversation(cards[tag%ANNOUNCED].thread,cards[tag%ANNOUNCED].peer);
 else dismiss(cards[tag%ANNOUNCED].message);
}
time_t message_notifications_time(void)
{
 return count?notices[0].received:0;
}
bool message_notifications_unseen(void){return seen<announced && count && !cards[(announced-1)%ANNOUNCED].quiet && !strcmp(notices[0].field[1],cards[(announced-1)%ANNOUNCED].message);}
void message_notifications_reveal(bool show)
{
 if(announced-seen>ANNOUNCED)seen=announced-ANNOUNCED;
 for(;seen<announced;seen++)for(unsigned i=0;show && !cards[seen%ANNOUNCED].quiet && i<count;i++)
  if(!strcmp(notices[i].field[1],cards[seen%ANNOUNCED].message))shell_notice_show(sender(&notices[i]),preview(&notices[i]),chosen,seen);
}
static void clicked(lv_event_t *event)
{
 struct message_notice *n=lv_event_get_user_data(event);
 apps_open_conversation(n->field[0],n->field[4]);
}
/* The rows not announced yet, the oldest first (they come newest first, one a conversation). */
static void announce(bool show)
{
 unsigned fresh=0;
 for(;fresh<count && notices[fresh].received>=announced_at;fresh++){
  bool known=false;
  for(unsigned k=0;k<ANNOUNCED && !known;k++)known=!strcmp(cards[k].message,notices[fresh].field[1]);
  if(known || (fresh && !announced))break;          /* the first time: the newest alone */
 }
 show=show && !apps_call_in_progress() && !alerts_foreground();
 while(fresh--){
  const struct message_notice *n=&notices[fresh];unsigned at=announced%ANNOUNCED;
  snprintf(cards[at].thread,sizeof cards[at].thread,"%s",n->field[0]);snprintf(cards[at].message,sizeof cards[at].message,"%s",n->field[1]);
  snprintf(cards[at].peer,sizeof cards[at].peer,"%s",n->field[4]);announced_at=n->received;announced++;
  /* With the lid closed the notices wait for the lid to open (D25); the outer display shows the message now. */
  cards[at].quiet=!show || apps_conversation_visible(n->field[0]);
 }
 if(!plat_lid_closed())message_notifications_reveal(true);
}
static void all_messages(lv_event_t *event){(void)event;apps_open_messages();}
void message_notifications_rows(page_t *page,lv_obj_t *list)
{
 for(unsigned i=0;i<count;i++)page_message_row(page,list,sender(&notices[i]),preview(&notices[i]),notices[i].field[3],false,NULL,clicked,&notices[i]);
 if(count==NOTICE_LIMIT)list_item(page,list,LV_SYMBOL_ENVELOPE,"All messages",all_messages,NULL);
}
static void loaded(int status,const char *output,void *user)
{
 (void)user;bool again=job_once_done(&load);
 if(mutating){load.again=true;return;}
 if(!status){
  struct message_notice next[NOTICE_LIMIT]={0};unsigned used=0;bool valid=true;
  while(*output && used<NOTICE_LIMIT){
   const char *end=strchr(output,'\n');if(!end){valid=false;break;}
   struct message_notice *n=&next[used];n->row=strndup(output,(size_t)(end-output));output=end+1;
   if(!n->row || !page_fields_n(n->row,n->field,7,true) || strlen(n->field[0])!=64 || !page_id_valid(n->field[1]) || strlen(n->field[4])>=1024){valid=false;break;}
   char *tail;unsigned long unread=strtoul(n->field[2],&tail,10);if(!unread || *tail || unread>100000){valid=false;break;}
   long long received=strtoll(n->field[6],&tail,10);if(tail==n->field[6] || *tail || received<0){valid=false;break;}
   n->received=(time_t)received;
   used++;
  }
  if(valid){
   for(unsigned i=0;i<count;i++)free(notices[i].row);
   memcpy(notices,next,sizeof notices);count=used;
   if(want_announce || !initialized)announce(want_announce);     /* what was there at the start is not news */
   initialized=true;
   failed=false;want_announce=false;apps_notifications_changed();outer_draw();
  }else{
   for(unsigned i=0;i<NOTICE_LIMIT;i++)free(next[i].row);
   status=1;
  }
 }
 if(status){failed=true;if(want_announce || count)shell_toast("Notifications unavailable");want_announce=false;apps_notifications_changed();}
 if(again)requested();
}
static void requested(void)
{
 if(mutating){load.again=true;return;}
 if(!job_once_start(&load))return;
 const char *argv[]={"flip-message","notifications-ui",NULL};job_run_argv(argv,loaded,NULL,true);
}
void message_notifications_refresh(bool announce)
{
 want_announce=want_announce || announce;requested();
}
