/* Shared heads-up keys and message cache, using actual app/shell widgets. */
#include "../build/gui/apps.c"
static bool fixture_previews=true;
static int fixture_setting(const char *name,int fallback){return !strcmp(name,"message_preview")?fixture_previews:settings_read_int(name,fallback);}
#define settings_read_int fixture_setting
#include "../build/gui/message_notifications.c"
#undef settings_read_int
#include <assert.h>
static void advance(unsigned ms){long long end=plat_now_ms()+ms;while(plat_now_ms()<end){lv_timer_handler();plat_poll(5);}}
static void press(int code){shell_key(code,1);shell_key(code,0);advance(40);}
static void feed(unsigned version){
 char path[768];snprintf(path,sizeof path,"%s/flip-message.notifications-ui",getenv("FLIPUI_MOCK"));FILE *f=fopen(path,"w");assert(f);
 time_t now=time(NULL);struct tm at;localtime_r(&now,&at);at.tm_hour=10;at.tm_min=24;at.tm_sec=0;at.tm_isdst=-1;   /* raw: the shown 10:24 AM */
 if(version)fprintf(f,"%064x\t%0*x\t1\t10:24 AM\t+15550100100\tI'll be there in ten minutes.\t%lld\n",10,version%2?32:64,version,(long long)mktime(&at));
 assert(!fclose(f));
}
/* COUNT conversations with one message each, the newest first, as the store lists them */
static void feed_stack(unsigned count_wanted){
 static const char *const said[]={"I'll be there in ten minutes.","Lunch tomorrow?","The keys are on the table.","Call me when you can.","Good night!","See you there."};
 char path[768];snprintf(path,sizeof path,"%s/flip-message.notifications-ui",getenv("FLIPUI_MOCK"));FILE *f=fopen(path,"w");assert(f);
 time_t after=LV_MAX(time(NULL),announced_at)+100;      /* feed() says 10:24 AM, which is still to come before that hour */
 for(unsigned i=count_wanted;i-->0;)fprintf(f,"%064x\t%064x\t1\t10:24 AM\t+155501001%02u\t%s\t%lld\n",100+i,200+i,i,said[i%6],(long long)after+i);
 assert(!fclose(f));message_notifications_refresh(true);advance(400);assert(!load.running);
}
static const char *front(void){const lv_obj_t *card=notice_front();return card?lv_label_get_text(lv_obj_get_child(card,1)):"";}
static unsigned cards_there(void){return lv_obj_get_child_count(lv_layer_top());}
static void broken_feed(void){char path[768];snprintf(path,sizeof path,"%s/flip-message.notifications-ui",getenv("FLIPUI_MOCK"));FILE *f=fopen(path,"w");assert(f);fputs("invalid\n",f);assert(!fclose(f));}
static void refreshed(unsigned version,bool announce){feed(version);message_notifications_refresh(announce);advance(250);assert(!load.running);}
static void loop(void){while(plat_exit_code<0){lv_timer_handler();plat_poll(10);}}
int main(void){
 assert(getenv("FLIPUI_MOCK"));const char *preview=getenv("FLIPUI_NOTICE_PREVIEW");
 const char *wire=getenv("FLIPUI_NOTICE_BACKEND_ROW");
 feed(wire?0:1);if(preview && !strcmp(preview,"unavailable"))broken_feed();
 plat_init();shell_init();apps_start();shell_key(K_LID,0);advance(400);
 assert(!shell_notice_visible());
 if(wire){
  assert(!count && !failed);
  char row[1024],path[768];FILE *in=fopen(wire,"r");assert(in && fgets(row,sizeof row,in) && fgetc(in)==EOF && !fclose(in));
  snprintf(path,sizeof path,"%s/flip-message.notifications-ui",getenv("FLIPUI_MOCK"));FILE *out=fopen(path,"w");
  assert(out && fputs(row,out)>=0 && !fclose(out));
  FILE *events=fopen(getenv("FLIPUI_EVENTS"),"a");assert(events && fputs("1 +FLIPSMS: received\n",events)>=0 && !fclose(events));
  modem_events();advance(300);
  assert(!failed && count==1 && strlen(notices[0].field[1])==64 && shell_notice_visible());
  assert(!strcmp(message_notifications_preview(),"hellohello") && message_notifications_sender()[0]);
  puts("Fresh SMS PDU through the real notification CLI, event and ARM heads-up: OK");
  shell_shutdown();plat_shutdown();return 0;
 }
 if(!preview || strcmp(preview,"unavailable"))assert(count==1);
 if(preview){
  if(getenv("FLIPUI_NOTICE_PRIVATE"))fixture_previews=false;
  if(!strcmp(preview,"clock") || !strcmp(preview,"clock-outer")){
   refreshed(0,false);new_messages=missed_calls=0;outer_draw();if(!strcmp(preview,"clock-outer"))shell_key(K_LID,1);
  }else if(!strcmp(preview,"call-outer")){update_call(4,"+15550100100", NULL);shell_key(K_LID,1);outer_draw();}
  else if(!strcmp(preview,"alert-outer")){shell_key(K_LID,1);outer_card(LV_SYMBOL_WARNING,"Extreme alert","","12:58 AM");}
  else if(!strcmp(preview,"list") || !strcmp(preview,"unavailable")){if(!strcmp(preview,"unavailable"))missed_calls=new_messages=0;open_notifications(page_top());}
  else if(!strcmp(preview,"empty")){refreshed(0,false);missed_calls=new_messages=0;open_notifications(page_top());}
  else if(!strcmp(preview,"outer")){refreshed(2,true);shell_key(K_LID,1);outer_draw();}
  else if(!strcmp(preview,"stack"))feed_stack(4);
  else refreshed(2,true);
  loop();
 }else{
  sms_compose(page_top());advance(150);struct sms_compose_context *composer=composers;assert(composer);
  lv_textarea_set_text(composer->body,"Keep this draft");lv_group_focus_obj(composer->body);page_t *draft=page_top();
  refreshed(2,true);assert(shell_notice_visible() && page_top()==draft);
  feed(0);press(K_SOFT_RIGHT);advance(150);assert(!shell_notice_visible() && !strcmp(lv_textarea_get_text(composer->body),"Keep this draft") && page_top()==draft && !count);
  refreshed(3,true);assert(shell_notice_visible());press(K_DOWN);assert(!shell_notice_visible() && page_top()==draft);
  refreshed(4,true);assert(shell_notice_visible());press(K_OK);advance(150);assert(!shell_notice_visible() && page_top()!=draft && apps_conversation_visible(cards[(announced-1)%ANNOUNCED].thread));
  press(K_BACK);assert(page_top()==draft && !strcmp(lv_textarea_get_text(composer->body),"Keep this draft"));
  refreshed(5,true);assert(shell_notice_visible());update_call(4,"+15550100101", NULL);assert(!shell_notice_visible());refreshed(6,true);assert(!shell_notice_visible());call_finished();page_pop();
  refreshed(7,true);assert(shell_notice_visible());shell_key(K_LID,1);assert(!shell_notice_visible());shell_key(K_LID,0);
  refreshed(8,true);assert(shell_notice_visible());refreshed(8,true); /* duplicate event does not rebuild the card */
  advance(8200);shell_tick();assert(!shell_notice_visible());
  /* Several messages: each has its card, the newest in front; the one behind comes forward when it goes. */
  feed(0);message_notifications_refresh(false);advance(250);unsigned bare=cards_there();
  feed_stack(3);assert(!strcmp(front(),"The keys are on the table.") && cards_there()==bare+3);
  const lv_obj_t *newest=notice_front();assert(lv_obj_get_y(newest)==24 && lv_obj_get_width(newest)==SCR_W-16);
  assert(lv_obj_get_y(lv_obj_get_child(lv_layer_top(),(int)bare))==24+14 && lv_obj_has_flag(lv_obj_get_child(lv_obj_get_child(lv_layer_top(),(int)bare),0),LV_OBJ_FLAG_HIDDEN));
  shell_key(K_SOFT_RIGHT,1);shell_key(K_SOFT_RIGHT,0);                       /* dismissed: fades, the next is in front at once */
  assert(!strcmp(front(),"Lunch tomorrow?") && cards_there()==bare+3);advance(60);
  shell_key(K_SOFT_RIGHT,1);shell_key(K_SOFT_RIGHT,0);                       /* a second one while the store is still busy */
  assert(mutating && !strcmp(front(),"I'll be there in ten minutes."));advance(500);assert(cards_there()==bare+1 && !mutating && !waiting);
  assert(lv_obj_get_y(notice_front())==24 && !lv_obj_has_flag(lv_obj_get_child(notice_front(),0),LV_OBJ_FLAG_HIDDEN));
  press(K_DOWN);assert(!shell_notice_visible());advance(300);assert(cards_there()==bare);
  feed_stack(6);assert(!strcmp(front(),"See you there."));advance(300);assert(cards_there()==bare+3);     /* only the new ones */
  feed_stack(6);assert(cards_there()==bare+3);
  shell_key(K_LID,1);assert(!shell_notice_visible() && cards_there()==bare);                      /* nothing left fading under the lid */
  feed_stack(9);assert(!shell_notice_visible());shell_key(K_LID,0);advance(400);assert(!strcmp(front(),"The keys are on the table.") && cards_there()==bare+3);
  feed_stack(12);advance(300);assert(cards_there()==bare+4);press(K_OK);advance(200);assert(!shell_notice_visible() && apps_conversation_visible(cards[(announced-1)%ANNOUNCED].thread));
  press(K_BACK);assert(page_top()==draft);announced_at=0;feed(0);message_notifications_refresh(false);advance(250);
  /* A foreground read cannot steal the later received hint's announcement. */
  refreshed(9,false);assert(!shell_notice_visible());refreshed(9,true);assert(shell_notice_visible());shell_notice_hide();
  fixture_previews=false;refreshed(10,true);assert(!strcmp(message_notifications_sender(),"Messages") && !strcmp(message_notifications_preview(),"New message"));fixture_previews=true;
  page_busy(page_top(),"Saving",NULL);assert(!shell_notice_visible());refreshed(11,true);assert(!shell_notice_visible());page_busy(page_top(),NULL,NULL);
  refreshed(12,true);press(K_POWER);assert(!shell_notice_visible() && !page_top()->title[0]);
  setenv("FLIPUI_MOCK_DELAY_MS","150",1);refreshed(13,false);feed(14);message_notifications_refresh(true);feed(15);message_notifications_refresh(true);advance(600);assert(count==1 && !load.running && !load.again && strtoul(notices[0].field[1],NULL,16)==15);unsetenv("FLIPUI_MOCK_DELAY_MS");shell_notice_hide();
  broken_feed();message_notifications_refresh(false);advance(250);assert(failed && count==1);refreshed(16,false);assert(!failed);
  /* The event reader retains partial lines, reads a rotated file from its start,
   * and never interprets an oversized record's tail as a new call. */
  modem_events();FILE *events=fopen(getenv("FLIPUI_EVENTS"),"a");assert(events);fputs("1 +FLIPCALL: 4,1,1,\"+15550100101",events);fclose(events);modem_events();assert(!call_active);
  events=fopen(getenv("FLIPUI_EVENTS"),"a");fputs("\"\n",events);fclose(events);modem_events();assert(call_active && !strcmp(call_number,"+15550100101"));call_finished();page_pop();
  events=fopen(getenv("FLIPUI_EVENTS"),"w");fputs("2 +FLIPCALL: 4,1,1,\"+15550100100\"\n",events);fclose(events);modem_events();assert(call_active && !strcmp(call_number,"+15550100100"));call_finished();page_pop();
  events=fopen(getenv("FLIPUI_EVENTS"),"a");for(unsigned i=0;i<511;i++)fputc('x',events);fputs("3 +FLIPCALL: 4,1,1,\"+15550100100\"\n4 +FLIPCALL: 4,1,1,\"+15550100101\"\n",events);fclose(events);modem_events();assert(call_active && !strcmp(call_number,"+15550100101"));call_finished();page_pop();
  /* A NUL inside a record (corrupt or foreign write) never stalls the reader and never becomes a call:
   * a complete one is dropped once; an unfinished one is dropped through its newline, across ticks; the same after a rewrite. */
  #define EVENT_BYTES(mode,bytes) do {events=fopen(getenv("FLIPUI_EVENTS"),mode);assert(events && fwrite(bytes,1,sizeof(bytes)-1,events)==sizeof(bytes)-1);fclose(events);modem_events();} while(0)
  EVENT_BYTES("a","5 +FLIPCALL: 4,1,1,\"+1555010019\0" "9\"\n");assert(!call_active);
  EVENT_BYTES("a","6 +FLIPCALL: 4,1,1,\"+15550100102\"\n");assert(call_active && !strcmp(call_number,"+15550100102"));call_finished();page_pop();
  EVENT_BYTES("a","7 abc\0def");assert(!call_active);modem_events();assert(!call_active);
  EVENT_BYTES("a"," 8 +FLIPCALL: 4,1,1,\"+15550100103\"\n");assert(!call_active);       /* still that record's tail */
  EVENT_BYTES("a","9 +FLIPCALL: 4,1,1,\"+15550100104\"\n");assert(call_active && !strcmp(call_number,"+15550100104"));call_finished();page_pop();
  EVENT_BYTES("w","\0junk\n10 +FLIPCALL: 4,1,1,\"+15550100105\"\n");assert(call_active && !strcmp(call_number,"+15550100105"));call_finished();page_pop();
  EVENT_BYTES("a","11 ok\n12 x\0");assert(!call_active);
  EVENT_BYTES("a","y\n13 +FLIPCALL: 4,1,1,\"+15550100106\"\n");assert(call_active && !strcmp(call_number,"+15550100106"));call_finished();page_pop();
  puts("Message notifications: startup, sender/preview, draft-safe Dismiss/Open, navigation, call/lid/Home priority, expiry and coalescing: OK");
 }
 shell_shutdown();plat_shutdown();return 0;
}
