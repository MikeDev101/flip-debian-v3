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
static bool want_announce,mutating,initialized,failed,unseen;
static char last_announced[65],active_thread[65],active_message[65],active_peer[1024];
static void requested(void);
static bool previews(void){return settings_read_int("message_preview",1)!=0 && !lock_hides_content();}
unsigned message_notifications_count(void){return count;}
int message_notifications_state(void){return failed?-1:initialized?1:0;}
const char *message_notifications_sender(void){return count?(previews()?contacts_name(notices[0].field[4]):"Messages"):"";}
const char *message_notifications_preview(void){return count?(previews()?notices[0].field[5]:"New message"):"";}
static void dismissed(int status,const char *output,void *user)
{
 (void)output;(void)user;mutating=false;
 if(status)shell_toast_outcome(store_outcome_text(status,NULL,"Could not dismiss"));
 message_notifications_refresh(false);
}
static void dismiss(const char *message)
{
 if(mutating)return;
 mutating=true;const char *argv[]={"flip-message","notifications-dismiss",message,NULL};
 job_run_argv(argv,dismissed,NULL,true);
}
void message_notifications_clear(void){shell_notice_hide();dismiss(NULL);}
static void chosen(bool open)
{
 if(open){char thread[65],peer[1024];snprintf(thread,sizeof thread,"%s",active_thread);snprintf(peer,sizeof peer,"%s",active_peer);apps_open_conversation(thread,peer);}
 else dismiss(active_message);
}
time_t message_notifications_time(void)
{
 return count?notices[0].received:0;
}
bool message_notifications_unseen(void){return unseen && count && !strcmp(notices[0].field[1],active_message);}
void message_notifications_reveal(bool show)
{
 if(show && message_notifications_unseen())shell_notice_show(message_notifications_sender(),message_notifications_preview(),chosen);
 unseen=false;
}
static void clicked(lv_event_t *event)
{
 struct message_notice *n=lv_event_get_user_data(event);
 apps_open_conversation(n->field[0],n->field[4]);
}
static void all_messages(lv_event_t *event){(void)event;apps_open_messages();}
void message_notifications_rows(page_t *page,lv_obj_t *list)
{
 bool visible=previews();
 for(unsigned i=0;i<count;i++)page_message_row(page,list,visible?contacts_name(notices[i].field[4]):"Messages",
     visible?notices[i].field[5]:"New message",notices[i].field[3],false,NULL,clicked,&notices[i]);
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
   if(want_announce && count && strcmp(last_announced,notices[0].field[1])){
    snprintf(active_thread,sizeof active_thread,"%s",notices[0].field[0]);snprintf(active_message,sizeof active_message,"%s",notices[0].field[1]);snprintf(active_peer,sizeof active_peer,"%s",notices[0].field[4]);
    /* With the lid closed the notice waits for the lid to open (D25); the outer display shows the message now. */
    unseen=false;
    if(!apps_call_in_progress() && !alerts_foreground() && !apps_conversation_visible(notices[0].field[0])){
     if(plat_lid_closed())unseen=true;else shell_notice_show(message_notifications_sender(),message_notifications_preview(),chosen);
    }
   }
   if(count && (!initialized || want_announce))snprintf(last_announced,sizeof last_announced,"%s",notices[0].field[1]);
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
