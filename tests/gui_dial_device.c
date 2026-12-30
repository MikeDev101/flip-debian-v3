/* Real Dialer -> Service stack on ARM; only local transport and toast recording
 * are replaced. flip-call remains the ordinary mock-command fixture: no radio
 * command, PIN, call or audio action reaches hardware. */
#define job_run_argv_input dial_test_job
#define job_run_argv dial_test_argv
#define job_cancel_user dial_test_cancel
#define shell_toast dial_test_toast
#define shell_toast_outcome dial_test_toast
#include "../build/gui/apps.c"
#include "../build/gui/service.c"
#undef shell_toast
#undef shell_toast_outcome
#undef job_run_argv
#include <assert.h>
#include "../tools/ux/contacts/contacts.h"
void shell_toast(const char *text);
struct pending {job_cb cb;void *user;bool active;char command[220];};
static struct pending requests[120];static unsigned request_count,ussd_sends,cancels;
static char toast[64];static bool preview,hold_calls;
void job_run_argv(const char *const argv[],job_cb cb,void *user,bool home);
void dial_test_argv(const char *const argv[],job_cb cb,void *user,bool home)
{
 if(hold_calls && !strcmp(argv[0],"flip-call")) {   /* the radio's side kept pending: answered by reply() */
  assert(home && request_count<120);
  struct pending *p=&requests[request_count++];p->cb=cb;p->user=user;p->active=true;p->command[0]=0;
  for(unsigned i=0;argv[i];i++){if(i)strcat(p->command," ");strncat(p->command,argv[i],60);}
  return;
 }
 if(strcmp(argv[0],"flip-voicemail-number")){job_run_argv(argv,cb,user,home);return;}
 /* the call screen's own read of the number (call_name, no owner): this SIM has none; only the dialler's are recorded */
 if(!user){cb(2,"",NULL);return;}
 assert(!argv[1] && !home && request_count<120);
 struct pending *p=&requests[request_count++];p->cb=cb;p->user=user;p->active=true;
 strcpy(p->command,argv[0]);
}
void dial_test_toast(const char *text) {snprintf(toast,sizeof toast,"%s",text);if(preview)shell_toast(text);}
void dial_test_job(const char *const argv[],const void *input,size_t size,job_cb cb,void *user,bool home)
{
 assert(argv && !strcmp(argv[0],"flip-modemd") && !strcmp(argv[1],"-c-") && !argv[2]);
 assert(size && size<sizeof requests[0].command && !memchr(input,0,size));
 const char *text=input;
 if(size==strlen("AT+FLIPUSSD?\n") && !memcmp(text,"AT+FLIPUSSD?\n",size)) {cb(0,"+FLIPUSSD: 0\nOK\n",user);return;}
 if(size==strlen("AT+FLIPUSSD=\n") && !memcmp(text,"AT+FLIPUSSD=\n",size)) {assert(home);cancels++;cb(0,"OK\n",user);return;}
 assert(!home && request_count<120);
 struct pending *p=&requests[request_count++];p->cb=cb;p->user=user;p->active=true;
 memcpy(p->command,input,size);p->command[size]=0;
 if(!strncmp(p->command,"AT+FLIPUSSD=",12))ussd_sends++;
 else assert(!strncmp(p->command,"AT+FLIPECC=",11));
}
void dial_test_cancel(void *user)
{
 for(unsigned i=0;i<request_count;i++)if(requests[i].active && requests[i].user==user) {
  requests[i].active=false;requests[i].cb(130,"",user);
 }
}
static void advance(unsigned ms) {long long end=plat_now_ms()+ms;while(plat_now_ms()<end){lv_timer_handler();plat_poll(5);}}
static void key(int code) {shell_key(code,1);shell_key(code,0);advance(35);}
static void hold(int code) {shell_key(code,1);advance(DIAL_HOLD_MS+25);shell_key(code,0);advance(35);}
static void home(void) {if(call_active)call_finished();key(K_POWER);assert(!dialers && !service.page);}
static struct dial_context *number(const char *text)
{
 apps_open_dialer(-1);assert(page_top()->on_key==dial_key);
 struct dial_context *c=page_top()->ctx;lv_textarea_set_text(c->input,text);return c;
}
static void reply(unsigned index,int status,const char *text)
{assert(index<request_count && requests[index].active);requests[index].active=false;requests[index].cb(status,text,requests[index].user);}
static void checked(bool emergency)
{reply(request_count-1,0,emergency ? "{\"candidate\":true,\"category\":0}\nOK\n":"{\"candidate\":false,\"category\":0}\nOK\n");}
static unsigned voicemail_checked(void)
{
 assert(request_count && !strcmp(requests[request_count-1].command,"AT+FLIPECC=1\n"));
 checked(false);
 assert(!strcmp(requests[request_count-1].command,"flip-voicemail-number"));
 return request_count-1;
}
static void voicemail_flow(void)
{
 unsigned before=request_count;
 key(K_1);assert(request_count==before);home();
 hold(K_1);unsigned job=voicemail_checked();
 reply(job,0,"+15550100105\n");
 assert(call_active && !strcmp(call_number,"+15550100105"));home();
 number("1");key(K_CALL);job=voicemail_checked();reply(job,2,"");
 assert(!call_active && !strcmp(toast,"Voicemail number not set"));home();
 hold(K_1);job=voicemail_checked();reply(job,0,"123\n456\n");
 assert(!call_active && !strcmp(toast,"Voicemail unavailable"));home();
 hold(K_1);job=voicemail_checked();key(K_BACK);
 assert(!requests[job].active && page_top()==dialers->page && !call_active);home();
 hold(K_1);job=voicemail_checked();shell_key(K_LID,1);shell_key(K_LID,0);
 assert(!requests[job].active && !call_active);home();
 hold(K_1);job=voicemail_checked();page_push("Cover");assert(!requests[job].active);home();
 hold(K_1);job=voicemail_checked();update_call(4,"+15550100107", NULL);
 assert(!requests[job].active && call_active && call_state==4);home();
 hold(K_1);job=voicemail_checked();home();assert(!requests[job].active);
 hold(K_1);job=request_count-1;shell_key(K_LID,1);shell_key(K_LID,0);
 assert(!requests[job].active && !call_active);home();
 hold(K_1);job=request_count-1;page_push("Cover");page_pop();
 assert(!requests[job].active && !call_active);home();
 before=request_count;number("1");key(K_CALL);checked(true);
 assert(call_active && !strcmp(call_number,"1") && request_count==before+1);home();
}
static void policy(const char *two,const char *fac)
{
 FILE *f=fopen(getenv("FLIP_DIAL_POLICY"),"w");assert(f);
 assert(fprintf(f,"flip-dial-policy 1\ntwo %s\nfac %s\nend\n",two,fac)>0);assert(!fclose(f));
}
static void voice(const char *text,bool emergency)
{
 unsigned before=ussd_sends;number(text);key(K_CALL);checked(emergency);
 assert(call_active && call_state==2 && !strcmp(call_number,text) && ussd_sends==before && !service.page);home();
}
static void service_code(const char *text,const char *sent)
{
 unsigned before=ussd_sends;number(text);key(K_CALL);
 if(strlen(text)<=16)checked(false);
 assert(!call_active && service.page && page_top()==service.page && service.state==SERVICE_SENDING && ussd_sends==before+1);
 char command[220];snprintf(command,sizeof command,"AT+FLIPUSSD=%s\n",sent);
 assert(!strcmp(requests[request_count-1].command,command));
 reply(request_count-1,0,"OK\n");home();
}
static void speed_dial(void)
{
 unsigned before=request_count;
 key(K_1+1);advance(DIAL_HOLD_MS+25);
 assert(dialers && !strcmp(lv_textarea_get_text(dialers->input),"2") && request_count==before);home();
 hold(K_1+1);assert(!strcmp(page_top()->title,"Assign speed dial") && request_count==before);
 key(K_CALL);assert(!strcmp(page_top()->title,"Assign speed dial") && request_count==before);
 key(K_OK);assert(!strcmp(page_top()->title,"Phone") && request_count==before);home();
 hold(K_1+1);assert(request_count==before+1 && !strcmp(requests[before].command,"AT+FLIPECC=+15550100100\n"));
 checked(false);assert(call_active && !strcmp(call_number,"+15550100100"));home();
 before=request_count;
 number("1");hold(K_1+1);assert(!strcmp(lv_textarea_get_text(dialers->input),"12") && request_count==before);home();
 shell_key(K_1+1,1);key(K_1+2);advance(DIAL_HOLD_MS+25);shell_key(K_1+1,0);
 assert(!strcmp(lv_textarea_get_text(dialers->input),"23") && request_count==before);home();
 shell_key(K_1+1,1);page_push("Cover");page_pop();advance(DIAL_HOLD_MS+25);shell_key(K_1+1,0);
 assert(request_count==before);home();
 shell_key(K_1+1,1);shell_key(K_LID,1);shell_key(K_LID,0);advance(DIAL_HOLD_MS+25);shell_key(K_1+1,0);
 assert(request_count==before);home();
 shell_key(K_1+1,1);advance(DIAL_HOLD_MS+25);shell_key(K_POWER,1);shell_key(K_1+1,0);
 assert(request_count==before);shell_key(K_POWER,0);home();
 contacts_speed_settings();assert(!strcmp(page_top()->title,"Speed dial"));key(K_OK);
 assert(!strcmp(page_top()->title,"Options"));key(K_DOWN);key(K_OK);
 assert(!strcmp(page_top()->title,"Remove speed dial?"));
 key(K_OK);assert(!strcmp(page_top()->title,"Remove speed dial?"));
 key(K_BACK);assert(!strcmp(page_top()->title,"Speed dial"));key(K_OK);key(K_DOWN);key(K_OK);
 key(K_SOFT_LEFT);assert(!strcmp(page_top()->title,"Speed dial"));key(K_OK);
 assert(!strcmp(page_top()->title,"Assign speed dial") && request_count==before);home();

 fc_book *book=fc_open(getenv("FLIP_CONTACTS"));assert(book);
 fc_contact contact=*fc_at(book,0);assert(!strcmp(contact.name,"Alex Rivera"));
 contact.n_numbers=2;contact.numbers[1].type=FC_HOME;
 snprintf(contact.numbers[1].number,sizeof contact.numbers[1].number,"+15550100199");
 assert(!fc_update(book,&contact) && !fc_save(book));fc_close(book);
 hold(K_1+8);key(K_OK);assert(!strcmp(page_top()->title,"Select number"));
 key(K_DOWN);key(K_OK);assert(!strcmp(page_top()->title,"Phone") && request_count==before);home();
 hold(K_1+8);assert(request_count==before+1 && !strcmp(requests[before].command,"AT+FLIPECC=+15550100199\n"));
 key(K_BACK);assert(!requests[before].active);home();
 book=fc_open(getenv("FLIP_CONTACTS"));assert(book && !fc_delete(book,contact.id) && !fc_save(book));fc_close(book);
 hold(K_1+8);assert(!strcmp(page_top()->title,"Assign speed dial") && request_count==before+1);home();
}
int main(void)
{
 assert(getenv("FLIPUI_FAKEFB") && getenv("FLIPUI_MOCK") && getenv("FLIP_DIAL_POLICY"));
 plat_init();shell_init();apps_start();shell_key(K_LID,0);advance(250);policy("0","0");
 const char *pose=getenv("DIAL_PREVIEW");preview=pose!=NULL;
 if(preview) {
  if(!strncmp(pose,"voicemail-",10)) {
   number("1");key(K_CALL);unsigned job=voicemail_checked();
   if(!strcmp(pose,"voicemail-empty"))reply(job,2,"");
   else if(!strcmp(pose,"voicemail-unavailable"))reply(job,1,"");
  } else {
   if(!strcmp(pose,"unknown-policy")) {assert(!unlink(getenv("FLIP_DIAL_POLICY")));number("22");}
   else {assert(!strcmp(pose,"unsupported"));number("*#21#");}
   key(K_CALL);checked(false);
  }
  while(plat_exit_code<0){lv_timer_handler();plat_poll(10);}
  lv_timer_handler();shell_shutdown();plat_shutdown();return 0;
 }
 voicemail_flow();
 /* Home symbols only edit the dialler. Tapping 0 and holding 0 take the
  * same path until the hold matures. Closing or covering cancels it. */
 unsigned typed_requests=request_count;
 key(K_STAR);assert(dialers && !strcmp(lv_textarea_get_text(dialers->input),"*"));home();
 key(K_POUND);assert(dialers && !strcmp(lv_textarea_get_text(dialers->input),"#"));home();
 key(K_0);advance(DIAL_HOLD_MS+25);
 assert(dialers && !strcmp(lv_textarea_get_text(dialers->input),"0"));home();
 shell_key(K_0,1);assert(dialers && !strcmp(lv_textarea_get_text(dialers->input),"0"));
 shell_key(K_0,2);advance(DIAL_HOLD_MS+25);shell_key(K_0,0);
 assert(!strcmp(lv_textarea_get_text(dialers->input),"+"));home();
 struct dial_context *editing=number("123");lv_textarea_set_cursor_pos(editing->input,0);
 shell_key(K_0,1);advance(DIAL_HOLD_MS+25);shell_key(K_0,0);
 assert(!strcmp(lv_textarea_get_text(editing->input),"+123"));home();
 editing=number("1");shell_key(K_0,1);key(K_1+1);
 advance(DIAL_HOLD_MS+25);shell_key(K_0,0);
 assert(!strcmp(lv_textarea_get_text(editing->input),"102"));home();
 editing=number("");shell_key(K_0,1);shell_key(K_LID,1);shell_key(K_LID,0);
 advance(DIAL_HOLD_MS+25);shell_key(K_0,0);
 assert(!strcmp(lv_textarea_get_text(editing->input),"0"));home();
 editing=number("");shell_key(K_0,1);page_push("Cover");page_pop();
 advance(DIAL_HOLD_MS+25);shell_key(K_0,0);
 assert(!strcmp(lv_textarea_get_text(editing->input),"0"));home();
 assert(request_count==typed_requests && !call_active);
 speed_dial();
 /* End while the dial is still on its way and no call is listed (the call audio or the radio not answering, field
  * test 2026-12-23): the dial is stopped, the screen ends at once with nothing reported failed, and the radio is
  * told to end whatever it was placing. Home meanwhile never drops the dial unanswered (it would refuse every later
  * call action). */
 {hold_calls=true;
  number("+15550100100");key(K_CALL);checked(false);unsigned dial=request_count-1;
  assert(!strcmp(requests[dial].command,"flip-call dial +15550100100") && call_active && call_pending==1);
  job_cancel_all();assert(requests[dial].active && call_pending==1);
  toast[0]=0;key(K_SOFT_RIGHT);
  assert(!requests[dial].active && !call_active && call_state==-1 && !call_pending && !toast[0]);
  unsigned end=request_count-1;assert(end==dial+1 && !strcmp(requests[end].command,"flip-call hangup"));
  reply(end,0,"OK\n");assert(!call_active && !toast[0]);home();
  /* the same with End (the red key), and a hang-up the radio refuses: still no failure shown, the screen gone */
  number("+15550100100");key(K_CALL);checked(false);dial=request_count-1;
  shell_key(K_POWER,1);shell_key(K_POWER,0);advance(35);
  assert(!requests[dial].active && !call_active && !toast[0]);
  reply(request_count-1,1,"");assert(!call_active && !toast[0]);home();
  /* a call the radio lists already is ended by its own identity, as before */
  number("+15550100100");key(K_CALL);checked(false);dial=request_count-1;
  snprintf(call_origin,sizeof call_origin,"1.7");call_count=1;key(K_SOFT_RIGHT);
  assert(requests[dial].active && call_ending && !strcmp(requests[request_count-1].command,"flip-call hangup --call 1.7"));
  reply(request_count-1,0,"OK\n");reply(dial,0,"OK\n");call_finished();home();
  hold_calls=false;}
 /* Ordinary calls and ALL emergency decisions stay on the real voice route. */
 voice("+15550100100",false);voice("12",false);voice("08",true);voice("911",true);voice("*911",true);voice("#911",true);
 /* Actual shared Service page: first-send state preflight, then the exact code. */
 service_code("*123#","*123#");service_code("22","22");service_code("*123#456","*123#");
 policy("1\n22","1\n21");voice("22",false);voice("*21*5550100#",false);policy("0","0");
 /* A supplementary-service, CLIR or local device code must never fall through
  * to voice or generic USSD while its typed/local screen is still absent. */
 /* *#06# as typed (stock SpecialCharSequenceMgr): the digits cleared, the device id page, nothing toward a network */
 {unsigned before=request_count,sends=ussd_sends;struct dial_context *typed=number("*#06#");
  assert(!strcmp(lv_textarea_get_text(typed->input),"") && page_top()->on_key!=dial_key &&
         !strcmp(page_top()->title,"IMEI") && request_count==before && ussd_sends==sends);home();}
 /* *#07# as typed (stock handleRegulatoryInfoDisplay: TctSettings' E-Label): the digits cleared, the E-Label page,
  * nothing toward a network */
 {unsigned before=request_count,sends=ussd_sends;struct dial_context *typed=number("*#07#");
  assert(!strcmp(lv_textarea_get_text(typed->input),"") && page_top()->on_key!=dial_key &&
         !strcmp(page_top()->title,"E-Label") && request_count==before && ussd_sends==sends);home();}
 const char *unsupported[]={"*#21#","#31#5550100","**04*1234*4321*4321#","**05*12345678*4321*4321#"};
 for(unsigned i=0;i<sizeof unsupported/sizeof unsupported[0];i++) {
  unsigned before=ussd_sends;number(unsupported[i]);key(K_CALL);if(strlen(unsupported[i])<=16)checked(false);
  assert(!call_active && !service.page && ussd_sends==before && !strcmp(toast,"Not supported"));home();
 }
 /* Unknown policy is neither an empty policy nor a reason to block an
  * unambiguous ordinary/emergency call. */
 assert(!unlink(getenv("FLIP_DIAL_POLICY")));voice("+15550100100",false);voice("08",true);
 number("22");key(K_CALL);checked(false);assert(!call_active && !service.page && !strcmp(toast,"Unavailable"));home();policy("0","0");
 /* No action after a failed or malformed native emergency decision. */
 number("*123#");key(K_CALL);reply(request_count-1,1,"");assert(!service.page && !call_active && !strcmp(toast,"Could not call"));home();
 number("08");key(K_CALL);reply(request_count-1,0,"unexpected\nOK\n");assert(!service.page && !call_active);home();
 /* One pending check, cancellable before any call/service action. */
 struct dial_context *c=number("*123#");unsigned before=request_count;key(K_CALL);key(K_CALL);assert(request_count==before+1 && c->checking);
 unsigned pending=request_count-1;key(K_BACK);assert(!dialers && !requests[pending].active && !service.page && !call_active);
 c=number("*123#");key(K_CALL);pending=request_count-1;home();assert(!requests[pending].active);
 /* Edits or another page invalidate the original intent. */
 c=number("*123#");key(K_CALL);lv_textarea_set_text(c->input,"*124#");checked(false);assert(!service.page && !call_active);home();
 c=number("*123#");key(K_CALL);page_t *cover=page_push("Contacts");checked(false);assert(page_top()==cover && !service.page && !call_active);home();
 /* An incoming call cannot be displaced by a delayed outgoing decision. */
 number("*123#");key(K_CALL);update_call(4,"+15550100100", NULL);checked(false);assert(call_active && call_state==4 && !service.page);home();
 /* Multiple dialer pages retain their own field; no global stale textarea. */
 c=number("*123#");page_t *first=c->page;page_push("Contacts");number("*456#");key(K_BACK);page_pop();assert(page_top()==first && !strcmp(lv_textarea_get_text(c->input),"*123#"));
 key(K_CALL);checked(false);assert(service.page && !strcmp(requests[request_count-1].command,"AT+FLIPUSSD=*123#\n"));home();
 /* Maximum USSD length is carried intact; invalid numbers never start a job. */
 char longest[MMI_DIAL_MAX+1];memset(longest,'7',sizeof longest-1);longest[0]='*';longest[MMI_DIAL_MAX-1]='#';longest[MMI_DIAL_MAX]=0;service_code(longest,longest);
 const char *invalid[]={"","+","12a4"};
 for(unsigned i=0;i<3;i++){number(invalid[i]);before=request_count;key(K_CALL);assert(request_count==before && !call_active && !service.page);home();}
 for(unsigned i=0;i<request_count;i++)assert(!requests[i].active);
 /* The number in the size it fits in: 12 characters large, 17 middle, more small, and large again when it is
  * short again; the field keeps its height. Typing still enters digits (the field's own data, its input mode, is
  * not what the fit uses). */
 {struct dial_context *fit=number("155501001234");lv_obj_update_layout(fit->input);int tall=lv_obj_get_height(fit->input);
  assert(lv_obj_get_style_text_font(fit->input,0)==&lv_font_montserrat_28);
  lv_textarea_set_text(fit->input,"1555010012345");lv_obj_update_layout(fit->input);
  assert(lv_obj_get_style_text_font(fit->input,0)==&lv_font_montserrat_20 && lv_obj_get_height(fit->input)==tall);
  lv_textarea_set_text(fit->input,"011441555010012345");lv_obj_update_layout(fit->input);
  assert(lv_obj_get_style_text_font(fit->input,0)==&lv_font_montserrat_16 && lv_obj_get_height(fit->input)==tall);
  lv_textarea_set_text(fit->input,"5550100");lv_obj_update_layout(fit->input);
  assert(lv_obj_get_style_text_font(fit->input,0)==&lv_font_montserrat_28 && lv_obj_get_height(fit->input)==tall);
  key(K_1+1);assert(!strcmp(lv_textarea_get_text(fit->input),"55501002"));home();}
 printf("dialer: %u private requests, %u service sends, %u cancels; all checks passed\n",request_count,ussd_sends,cancels);
 shell_shutdown();plat_shutdown();return 0;
}
