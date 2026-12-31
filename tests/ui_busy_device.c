/* Real shell/pages/apps on ARM. Transport alone is held/completed explicitly;
 * no host or handset command, credential, message or power action is executed. */
#include "../build/gui/flipui.h"
static int test_cancel_all(void);
#define job_cancel_all test_cancel_all
#include "../build/gui/shell.c"
#undef job_cancel_all
static void test_job(const char *const argv[],job_cb cb,void *user,bool finish);
static void test_input(const char *const argv[],const void *input,size_t size,job_cb cb,void *user,bool finish);
static void test_cancel(void *user);
static void test_toast(const char *text);
#define job_run_argv test_job
#define job_run_argv_input test_input
#define job_cancel_user test_cancel
#define shell_toast test_toast
#define shell_toast_outcome test_toast
static int test_battery(const char *address) {return !strcmp(address,"02:00:00:00:00:01")?80:-1;}
#define bt_battery test_battery
#include "../build/gui/apps.c"
#undef bt_battery
#undef shell_toast
#undef shell_toast_outcome
#include <assert.h>
struct pending {job_cb cb;void *user;bool active,finish;char command[600];};
static struct pending pending[160];static unsigned count,cancel_all_count,cancel_count;
static char last_toast[80];static bool preview;
static void test_toast(const char *text){snprintf(last_toast,sizeof last_toast,"%s",text);if(preview)shell_toast(text);}
static void test_job(const char *const argv[],job_cb cb,void *user,bool finish)
{
 assert(count<160 && argv && argv[0]);struct pending *j=&pending[count++];
 j->cb=cb;j->user=user;j->active=true;j->finish=finish;
 for(unsigned i=0;argv[i];i++){size_t used=strlen(j->command);snprintf(j->command+used,sizeof j->command-used,"%s%s",i?" ":"",argv[i]);}
}
static void test_input(const char *const argv[],const void *input,size_t size,job_cb cb,void *user,bool finish)
{(void)input;(void)size;test_job(argv,cb,user,finish);}
static void complete(unsigned i,int status,const char *output)
{assert(i<count && pending[i].active);struct pending old=pending[i];pending[i].active=false;if(old.cb)old.cb(status,output,old.user);}
static void test_cancel(void *user)
{for(unsigned i=0;i<count;i++)if(pending[i].active && pending[i].user==user){assert(!pending[i].finish);cancel_count++;complete(i,130,"");}}
static int test_cancel_all(void)
{cancel_all_count++;int left=0;for(unsigned i=0;i<count;i++)if(pending[i].active){if(pending[i].finish)left++;else pending[i].active=false;}return left;}
static void key(int code){shell_key(code,1);shell_key(code,0);}
static void home(void){key(K_POWER);assert(!page_top()->title[0]);}
static bool shown(lv_obj_t *obj){return !lv_obj_has_flag(obj,LV_OBJ_FLAG_HIDDEN);}
static void choose_power(bool reboot)
{
 lv_obj_t *row=lv_group_get_obj_by_index(page_top()->group,reboot?1:2);     /* the Power menu: Screen off, Restart, Power off */
 lv_group_focus_obj(row);
 lv_obj_send_event(row,LV_EVENT_CLICKED,NULL);
}
static void assert_bar(const char *right)
{assert(shown(busy_box) && !strcmp(lv_label_get_text(sk_l),"") && !strcmp(lv_label_get_text(sk_m),"") && !strcmp(lv_label_get_text(sk_r),right) && !shown(sk_l_icon) && !shown(sk_r_icon));}
static void fixture_send(void)
{
 sms_compose(NULL);struct sms_compose_context *c=page_top()->ctx;assert(c->draft_loading);complete(count-1,0,"");
 lv_textarea_set_text(c->to,"+15550100100");lv_textarea_set_text(c->body,"See you soon");lv_group_focus_obj(c->body);sms_send(c->page);
 assert(pending[count-1].finish && c->sending);assert_bar("");
}
static const char peers_fixture[]=
 "02:00:00:00:00:01\tconnected manual\tTravel headphones\n"
 "02:00:00:00:00:02\tpaired auto\tPocket speaker\n"
 "02:00:00:00:00:03\tavailable\tCar stereo\n";
static const char saved_fixture[]=
 "02:00:00:00:00:01\tconnected auto\tTravel headphones\n"
 "02:00:00:00:00:04\tpaired\tOffice phone\n"
 "02:00:00:00:00:02\tpaired manual\tPocket speaker\n";
static void fixture_saved(int status,const char *rows)
{
 apps_open_saved_bt();assert(!strcmp(pending[count-1].command,"flip-bt-peers saved"));   /* never turned on, never searched */
 complete(count-1,status,rows);
}
static const char *option(unsigned i) {return lv_label_get_text(lv_obj_get_child(lv_group_get_obj_by_index(page_top()->group,i),1));}
static void fixture_bluetooth(int status,const char *rows)
{
 app_bt();complete(count-1,0,"");complete(count-1,0,"");
 assert(!strcmp(pending[count-1].command,"flip-bt-peers list"));
 complete(count-1,status,rows);
}
/* Pair the one listed peer with a fixture outcome (flip-bt-pair's names). An unbonded end scans
 * again, as stock does, unless the user interrupted it; then the list is just read again. */
static void fixture_pair_outcome(const char *outcome,const char *toast,bool rescan)
{
 fixture_bluetooth(0,"02:00:00:00:00:03\tavailable\tCar stereo\n");
 struct bt_context *context=page_top()->ctx;assert(context->count==1);
 char wanted[PATH_MAX];snprintf(wanted,sizeof wanted,"%s/flip-bt-pair",getenv("FLIPUI_MOCK"));
 FILE *f=fopen(wanted,"w");assert(f);fprintf(f,"%s\n",outcome);fclose(f);
 last_toast[0]=0;lv_obj_send_event(context->rows[0].object,LV_EVENT_CLICKED,NULL);
 for(int i=0;i<50 && bt_pair.op_id;i++){lv_timer_handler();plat_poll(20);}
 unlink(wanted);assert(!bt_pair.op_id && !strcmp(last_toast,toast?toast:""));
 assert(!strcmp(pending[count-1].command,rescan?"flip-bt-peers scan":"flip-bt-peers list"));
 assert(!strcmp(lv_label_get_text(sk_r),rescan?"Cancel":""));
}
int main(void)
{
 plat_init();shell_init();apps_start();shell_key(K_LID,0);
 const char *scene=getenv("FLIPUI_BUSY_PREVIEW");
 if(scene){preview=true;
  if(!strcmp(scene,"scan")){app_bt();complete(count-1,0,"");}
  else if(!strcmp(scene,"bt-on"))app_bt();
  else if(!strcmp(scene,"scan-stopped")){app_bt();complete(count-1,0,"");key(K_SOFT_RIGHT);}
  else if(!strcmp(scene,"bt-list"))fixture_bluetooth(0,peers_fixture);
  else if(!strcmp(scene,"bt-saved"))fixture_saved(0,saved_fixture);
  else if(!strcmp(scene,"bt-saved-options")){fixture_saved(0,saved_fixture);key(K_SOFT_LEFT);}
  else if(!strcmp(scene,"bt-saved-changed")){fixture_saved(0,saved_fixture);key(K_SOFT_LEFT);key(K_DOWN);key(K_DOWN);key(K_OK);complete(count-1,0,"auto-connect-off\n");
   complete(count-1,0,"02:00:00:00:00:01\tconnected manual\tTravel headphones\n02:00:00:00:00:04\tpaired\tOffice phone\n02:00:00:00:00:02\tpaired manual\tPocket speaker\n");}
  else if(!strcmp(scene,"bt-saved-empty"))fixture_saved(0,"");
  else if(!strcmp(scene,"bt-share") || !strncmp(scene,"bt-send-to",10)){
   char path[PATH_MAX];snprintf(path,sizeof path,"%s/flip-bt-receive",getenv("FLIPUI_MOCK"));   /* the driver's, in this scene's own mocks */
   apps_share_file(path);
   if(strcmp(scene,"bt-share")){key(K_DOWN);key(K_OK);complete(count-1,0,"");complete(count-1,0,strcmp(scene,"bt-send-to")?"":"02:00:00:00:00:04\tpaired\tOffice phone\n02:00:00:00:00:05\tpaired\tSam's laptop\n");}
  }
  else if(!strcmp(scene,"bt-empty"))fixture_bluetooth(0,"");
  else if(!strcmp(scene,"bt-unavailable"))fixture_bluetooth(3,"");
  else if(!strcmp(scene,"bt-not-saved"))fixture_pair_outcome("not-saved","Pairing not saved",true);
  else if(!strcmp(scene,"bt-unreachable"))fixture_pair_outcome("unreachable","Can't communicate with device",true);
  else if(!strcmp(scene,"bt-options") || !strcmp(scene,"bt-forget")){
   fixture_bluetooth(0,peers_fixture);key(K_SOFT_LEFT);
   if(!strcmp(scene,"bt-forget")){key(K_DOWN);key(K_OK);}
  }
  else if(!strcmp(scene,"composer"))fixture_send();
  else if(!strcmp(scene,"power-failed")){app_power();lv_group_focus_obj(lv_group_get_obj_by_index(page_top()->group,3));power_start(false);complete(count-1,127,"");}
  else {app_power();power_start(false);}
  while(plat_exit_code<0){lv_timer_handler();plat_poll(10);}
 } else {
  /* Non-cancellable work cannot cancel unrelated jobs or erase a field. */
  fixture_send();page_t *composer=page_top();unsigned send=count-1,all=cancel_all_count;
  const char *other[]={"unrelated-search",NULL};test_job(other,NULL,(void *)7,false);unsigned unrelated=count-1;
  key(K_BACK);key(K_SOFT_RIGHT);assert(!strcmp(lv_label_get_text(toast_lbl),"In progress") && cancel_all_count==all && pending[send].active && pending[unrelated].active);assert_bar("");
  key(K_1+1);key(K_SOFT_LEFT);key(K_OK);assert(page_top()==composer && !strcmp(lv_textarea_get_text(((struct sms_compose_context *)composer->ctx)->body),"See you soon"));
  /* A call covers the page; its completion cannot lose that page's progress. */
  call_state=4;show_call();assert(page_top()!=composer && !shown(busy_box));page_pop();assert(page_top()==composer);assert_bar("");
  key(K_CALL);assert(page_top()!=composer && !shown(busy_box));page_pop();assert_bar("");
  key(K_MESSAGES);assert(page_top()!=composer && !shown(busy_box));page_pop();assert_bar("");
  complete(send,1,"");assert(!shown(busy_box) && !composer->busy_text[0] && pending[unrelated].active);home();
  /* Completing a covered scan must not hide a send; only the send owns it. */
  app_bt();page_t *bluetooth=page_top();unsigned up=count-1;assert_bar("");assert(pending[up].finish);complete(up,0,"");assert_bar("Cancel");unsigned scan=count-1;
  fixture_send();send=count-1;complete(scan,0,"");unsigned listing=count-1;complete(listing,0,"01:23:45:67:89:AB\tavailable\tHeadphones\n");assert_bar("");
  assert(((struct bt_context *)bluetooth->ctx)->count==1);
  complete(send,1,"");page_pop();assert(page_top()==bluetooth && !shown(busy_box));home();
  /* Scan cancellation is callback-driven, bounded to that owner, no false
   * Cancelled toast and no dependency on unrelated must-finish activity. */
  app_bt();complete(count-1,0,"");up=count-1;unsigned cancelled=cancel_count;test_job(other,NULL,(void *)8,true);unrelated=count-1;
  key(K_BACK);assert(!pending[up].active && pending[unrelated].active && cancel_count==cancelled+1 && !shown(busy_box));
  assert(!strcmp(lv_label_get_text(sk_m),"Scan"));unsigned retry=count;key(K_OK);assert(count==retry+1 && pending[count-1].finish);home();complete(count-1,0,"");
  app_bt();up=count-1;home();assert(pending[up].active); /* Startup finishes, but must not start scanning after Home. */
  unsigned before_scan=count;complete(up,0,"");assert(count==before_scan);
  app_bt();complete(count-1,0,"");up=count-1;home();assert(!pending[up].active);
  /* Saved devices: the choice to connect by itself only for a headset; an empty list offers nothing. */
  fixture_saved(0,saved_fixture);struct bt_context *kept=page_top()->ctx;assert(kept->count==3);
  assert(kept->rows[0].autoconnect==BT_AUTO_ON && kept->rows[1].autoconnect==BT_AUTO_NONE && kept->rows[2].autoconnect==BT_AUTO_OFF && kept->rows[2].state==BT_PAIRED);
  key(K_SOFT_LEFT);assert(lv_group_get_obj_count(page_top()->group)==3 && !strcmp(option(2),"Turn off auto-connect"));
  key(K_DOWN);key(K_DOWN);key(K_OK);assert(!strcmp(pending[count-1].command,"flip-bt-peers autoconnect 02:00:00:00:00:01 off") && pending[count-1].finish);
  complete(count-1,1,"");assert(!strcmp(last_toast,"Could not change") && !strcmp(pending[count-1].command,"flip-bt-peers saved"));complete(count-1,0,saved_fixture);
  key(K_DOWN);key(K_SOFT_LEFT);assert(lv_group_get_obj_count(page_top()->group)==1 && !strcmp(option(0),"Forget"));key(K_BACK);
  key(K_DOWN);key(K_SOFT_LEFT);assert(lv_group_get_obj_count(page_top()->group)==2 && !strcmp(option(1),"Turn on auto-connect"));key(K_DOWN);key(K_OK);
  assert(!strcmp(pending[count-1].command,"flip-bt-peers autoconnect 02:00:00:00:00:02 on"));complete(count-1,0,"auto-connect-on\n");assert(!strcmp(last_toast,"Auto-connect on"));complete(count-1,0,"");
  page_t *empty=page_top();unsigned idle=count;key(K_SOFT_LEFT);key(K_OK);assert(page_top()==empty && count==idle);home();
  /* Share: a phone without Bluetooth sending (no program) goes to a message; else it asks, and lists who takes files. */
  char shared[2][PATH_MAX],program[PATH_MAX];
  for(unsigned i=0;i<2;i++){snprintf(shared[i],sizeof shared[i],"%s/share-%u.txt",getenv("FLIPUI_MOCK"),i);FILE *f=fopen(shared[i],"w");assert(f);fputs("x",f);fclose(f);}
  const char *both[]={shared[0],shared[1]};snprintf(program,sizeof program,"%s/flip-bt-receive",getenv("FLIPUI_MOCK"));
  apps_share_files(both,2);assert(!strcmp(page_top()->title,"New message"));complete(count-1,0,"");home();
  FILE *mock=fopen(program,"w");assert(mock);fclose(mock);
  apps_share_file("/nowhere/x");assert(!page_top()->title[0]);
  apps_share_files(both,2);assert(!strcmp(page_top()->title,"Share") && !strcmp(option(0),"Message") && !strcmp(option(1),"Bluetooth"));
  key(K_OK);assert(!strcmp(page_top()->title,"New message"));complete(count-1,0,"");home();
  apps_share_files(both,2);key(K_DOWN);key(K_OK);assert(!strcmp(page_top()->title,"Send to") && !strcmp(pending[count-1].command,"flip-bt up"));
  complete(count-1,0,"");assert(!strcmp(pending[count-1].command,"flip-bt-peers targets"));complete(count-1,0,"");   /* nobody yet: pair one */
  assert(!strcmp(lv_label_get_text(sk_m),"Pair"));key(K_OK);assert(!strcmp(page_top()->title,"Bluetooth"));complete(count-1,0,"");key(K_BACK);
  if(!strcmp(page_top()->title,"Bluetooth"))key(K_BACK);
  assert(!strcmp(page_top()->title,"Send to") && !strcmp(pending[count-1].command,"flip-bt up"));
  complete(count-1,0,"");complete(count-1,0,"02:00:00:00:00:04\tpaired\tOffice phone\n");assert(!strcmp(lv_label_get_text(sk_m),"Send"));
  key(K_OK);static char expected[2*PATH_MAX+64];snprintf(expected,sizeof expected,"flip-bt-receive send 02:00:00:00:00:04 %s %s",shared[0],shared[1]);
  assert(!strcmp(pending[count-1].command,expected) && pending[count-1].finish && !page_top()->title[0]);
  complete(count-1,1,"");assert(!strcmp(last_toast,"File not sent"));unlink(program);home();
  /* A submitted delete continues across Home. Its late callback cannot use a
   * dead view or hide another owner's progress, even with reused page memory. */
  for(unsigned leave=0;leave<2;leave++){
   struct sms_view_context *v=calloc(1,sizeof *v);assert(v);
   page_t *view=page_push("Message");v->page=view;v->generation=++sms_generation;strcpy(v->id,"42");
   v->next=message_views;message_views=v;view->ctx=v;view->on_destroy=sms_view_destroy;view->on_show=sms_view_shown;
   sms_delete_confirmed((void *)v->generation);unsigned deletion=count-1;
   assert(pending[deletion].finish);assert_bar("");key(K_BACK);assert(pending[deletion].active);
   if(leave)home();
   app_power();power_start(false);unsigned power=count-1;complete(deletion,0,"");assert_bar("");
   complete(power,1,"");assert(!shown(busy_box));page_pop();
   assert(!page_top()->title[0]);
  }
  unsigned power;
  /* Selecting a destructive row only opens the dialog. OK cannot confirm,
   * and Cancel, Back and End each leave without a command. */
  for(unsigned reboot=0;reboot<2;reboot++){
   const char *label=reboot?"Restart":"Power off";
   for(unsigned dismiss=0;dismiss<3;dismiss++){
    app_power();page_t *parent=page_top();unsigned before=count;
    choose_power(reboot);page_t *dialog=page_top();
    assert(dialog!=parent && count==before && !shown(busy_box));
    assert(!strcmp(lv_label_get_text(sk_l),label) && !lv_label_get_text(sk_m)[0] && !strcmp(lv_label_get_text(sk_r),"Cancel"));
    key(K_OK);assert(page_top()==dialog && count==before);
    key(dismiss==0?K_BACK:dismiss==1?K_SOFT_RIGHT:K_POWER);
    assert((dismiss<2?page_top()==parent:!page_top()->title[0]) && count==before);
    home();
   }
   app_power();page_t *parent=page_top();unsigned before=count;
   choose_power(reboot);key(K_SOFT_LEFT);
   assert(page_top()==parent && count==before+1 && pending[before].finish);
   assert(!strcmp(pending[before].command,reboot?"reboot":"poweroff"));
   key(K_SOFT_LEFT);assert(count==before+1);assert_bar("");
   complete(before,1,"");home();
  }
  /* Power launch failure, executable absence, deadline, success and page loss. */
  const int errors[]={1,127,124};for(unsigned i=0;i<3;i++){app_power();power_start(i%2);power=count-1;assert(pending[power].finish);assert_bar("");key(K_BACK);assert(pending[power].active);complete(power,errors[i],"");assert(!shown(busy_box) && !strcmp(last_toast,i%2?"Could not reboot":"Could not power off"));home();}
  app_power();power_start(true);power=count-1;home();app_bt();complete(count-1,0,"");complete(power,127,"");assert_bar("Cancel");home();
  /* Connect survives Home. Reopening cannot start a race with that request. */
  fixture_bluetooth(0,"01:23:45:67:89:AB\tpaired\tHeadphones\n");
  key(K_OK);unsigned connecting=count-1;
  assert(pending[connecting].finish && !strcmp(pending[connecting].command,"flip-bt-peers connect 01:23:45:67:89:AB"));
  key(K_BACK);assert(pending[connecting].active);home();app_bt();assert(count==connecting+1);home();
  app_power();power_start(false);power=count-1;complete(connecting,0,"connected\n");
  assert(count==power+1);assert_bar("");complete(power,1,"");home();

  fixture_bluetooth(0,peers_fixture);bluetooth=page_top();
  assert(!strcmp(lv_label_get_text(sk_m),""));key(K_DOWN);assert(!strcmp(lv_label_get_text(sk_m),"Connect"));
  key(K_DOWN);assert(!strcmp(lv_label_get_text(sk_m),"Pair"));key(K_OK);
  assert(!bt_pair.op_id && !strcmp(last_toast,"Paired"));
  complete(count-1,0,"02:00:00:00:00:03\tpaired\tCar stereo\n02:00:00:00:00:02\tpaired\tPocket speaker\n");
  assert(!strcmp(bt_focused(bluetooth->ctx)->address,"02:00:00:00:00:03"));
  key(K_OK);assert(!strcmp(pending[count-1].command,"flip-bt-peers connect 02:00:00:00:00:03"));
  complete(count-1,3,"");assert(!strcmp(last_toast,"Bluetooth state unavailable"));
  complete(count-1,0,"02:00:00:00:00:03\tconnected\tCar stereo\n");
  key(K_SOFT_LEFT);key(K_OK);
  assert(!strcmp(pending[count-1].command,"flip-bt-peers disconnect 02:00:00:00:00:03"));
  complete(count-1,0,"disconnected\n");complete(count-1,0,"02:00:00:00:00:03\tpaired\tCar stereo\n");
  key(K_SOFT_LEFT);key(K_OK);assert(!strcmp(page_top()->title,"Forget device?"));
  unsigned before_forget=count;key(K_OK);key(K_SOFT_RIGHT);assert(page_top()==bluetooth && count==before_forget);
  key(K_SOFT_LEFT);key(K_OK);key(K_SOFT_LEFT);
  assert(!strcmp(pending[count-1].command,"flip-bt-peers forget 02:00:00:00:00:03"));
  complete(count-1,0,"forgotten\n");complete(count-1,0,"");
  assert(!strcmp(lv_label_get_text(sk_m),"Scan"));home();
  fixture_bluetooth(0,"Device $(reboot) Bad\n");assert(((struct bt_context *)page_top()->ctx)->count==0);home();
  /* An unbonded end scans again (stock); Cancel keeps the list, a finished scan lists anew. */
  fixture_pair_outcome("unreachable","Can't communicate with device",true);
  key(K_SOFT_RIGHT);assert(!shown(busy_box) && ((struct bt_context *)page_top()->ctx)->count==1);home();
  fixture_pair_outcome("not-saved","Pairing not saved",true);
  complete(count-1,0,"");assert(!strcmp(pending[count-1].command,"flip-bt-peers list"));
  complete(count-1,0,"");assert(!strcmp(lv_label_get_text(sk_m),"Scan"));home();
  fixture_pair_outcome("rejected","Pairing rejected",true);complete(count-1,130,"");home();
  /* No scan after the user or the phone interrupted the pairing (lid, call, Back). */
  fixture_pair_outcome("cancelled lid-closed",NULL,false);complete(count-1,0,"");home();
  fixture_pair_outcome("cancelled incoming-call",NULL,false);complete(count-1,0,"");home();
  /* Long End covers a scan without cancelling it; returning restores Cancel. */
  app_bt();complete(count-1,0,"");up=count-1;all=cancel_all_count;
  shell_key(K_POWER,1);end_pressed_at=plat_now_ms()-END_HOLD_MS;shell_key(K_POWER,0);
  assert(!strcmp(page_top()->title,"Power") && pending[up].active && cancel_all_count==all);page_pop();assert_bar("Cancel");home();
  /* Successful init admission is not cancellable or submitted twice after
   * Home. Reopening Power shows the very same outstanding request. */
  app_power();power_start(false);power=count-1;complete(power,0,"");assert_bar("");home();unsigned before=count;app_power();power_start(true);assert_bar("");assert(count==before);home();
  puts("Busy operations: owner isolation, truthful softkeys/cancel, call/shortcut cover, late callbacks, delete/pair/Home and all power outcomes: OK");
 }
 shell_shutdown();plat_shutdown();return 0;
}
