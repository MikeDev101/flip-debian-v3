#define _GNU_SOURCE
#ifndef APPS_SOURCE
#define APPS_SOURCE "../build/gui/apps.c"
#endif
#ifndef NOTICES_SOURCE
#define NOTICES_SOURCE "../build/gui/message_notifications.c"
#endif
#include APPS_SOURCE
#include NOTICES_SOURCE
static unsigned fx_checks,fx_requests,fx_active,fx_max_active,fx_mutations;
#define CHECK(v) do{fx_checks++;if(!(v)){fprintf(stderr,"FAIL:%d %s\n",__LINE__,#v);exit(1);}}while(0)
struct fx_query {job_cb cb;void *user;bool active;};
static struct fx_query fx_queries[128];
static job_cb fx_mutation;static void *fx_mutation_user;
void __real_job_run_argv(const char *const [],job_cb,void *,bool);
static void hold_count(job_cb cb,void *user)
{
 CHECK(fx_requests<128);fx_queries[fx_requests++]=(struct fx_query){cb,user,true};fx_active++;
 if(fx_active>fx_max_active)fx_max_active=fx_active;
}
void __wrap_job_run_argv_global_read(const char *const argv[],job_cb cb,void *user)
{
 CHECK(!strcmp(argv[0],"flip-message") && argv[1] && !strcmp(argv[1],"unread-count") && !argv[2]);hold_count(cb,user);
}
void __wrap_job_run_argv(const char *const argv[],job_cb cb,void *user,bool finish)
{
 if(!strcmp(argv[0],"flip-message") && argv[1]){
  if(!strcmp(argv[1],"unread-count")){
#ifndef LEGACY_PROBE
   CHECK(false); /* Canonical owner must use explicit global entry. */
#endif
   hold_count(cb,user);return;
  }
  if(!strcmp(argv[1],"read-all")){CHECK(finish && !fx_mutation);fx_mutation=cb;fx_mutation_user=user;fx_mutations++;return;}
#ifndef LEGACY_PROBE
  if(!strcmp(argv[1],"read") || !strcmp(argv[1],"show-ui"))CHECK(finish);
#endif
 }
 __real_job_run_argv(argv,cb,user,finish);
}
static void fx_advance(unsigned ms){long long until=plat_now_ms()+ms;while(plat_now_ms()<until){lv_timer_handler();shell_tick();plat_poll(5);}}
static void fx_answer(unsigned at,int status,const char *text)
{
 CHECK(at<fx_requests && fx_queries[at].active);fx_queries[at].active=false;fx_active--;
 fx_queries[at].cb(status,text,fx_queries[at].user);
}
static void fx_drain(unsigned value)
{
 unsigned loops=0;
 while(fx_active){CHECK(++loops<=4);unsigned i=0;while(i<fx_requests && !fx_queries[i].active)i++;CHECK(i<fx_requests);char line[40];snprintf(line,sizeof line,"%u\n",value);fx_answer(i,0,line);}
 fx_advance(100);
}
static void fx_mock(const char *name,const char *text)
{
 char path[PATH_MAX];snprintf(path,sizeof path,"%s/%s",getenv("FLIPUI_MOCK"),name);FILE *f=fopen(path,"w");CHECK(f);CHECK(fputs(text,f)>=0 && !fclose(f));
}
static void fx_capture(const char *label)
{
 const char *folder=getenv("OUTCOME_CAPTURES");if(!folder)return;
 fx_advance(100);const char *paths[]={getenv("FLIPUI_FAKEFB"),getenv("FLIPUI_FAKEFB1")};
 for(unsigned i=0;i<2;i++){
  char target[PATH_MAX];snprintf(target,sizeof target,"%s/%s-%s%s.raw",folder,label,shell_dark_mode()?"dark":"light",i?".outer":"");
  FILE *in=fopen(paths[i],"rb"),*out=fopen(target,"wb");CHECK(in && out);char bytes[4096];size_t n;
  while((n=fread(bytes,1,sizeof bytes,in)))CHECK(fwrite(bytes,1,n,out)==n);
  CHECK(!ferror(in) && !fclose(in) && !fclose(out));
 }
}
#ifndef LEGACY_PROBE
static void fx_received(void)
{
 static unsigned serial;FILE *f=fopen(getenv("FLIPUI_EVENTS"),"a");CHECK(f);fprintf(f,"%u +FLIPSMS: received\n",++serial);CHECK(!fclose(f));modem_events();
}
static bool fx_text(const lv_obj_t *o,const char *text)
{
 if(lv_obj_check_type(o,&lv_label_class) && !strcmp(lv_label_get_text(o),text))return true;
 for(unsigned i=0;i<lv_obj_get_child_count(o);i++)if(fx_text(lv_obj_get_child(o,(int)i),text))return true;
 return false;
}
extern int shell_state_roles(const lv_obj_t *objects[7]);
static void fx_outcome(const char *text){const lv_obj_t *roles[7];shell_state_roles(roles);CHECK(roles[4] && fx_text(roles[4],text));}
#endif
int main(void)
{
 fx_mock("flip-message.notifications-ui","");fx_mock("flip-call-log.missed-newest","0\t\t0\t\n");
 plat_init();shell_init();apps_start();fx_advance(150);CHECK(fx_requests==1);fx_answer(0,0,"4\n");fx_advance(150);CHECK(new_messages==4 && message_notifications_count()==0);
 /* DB-8: backend total changed externally to zero; opening Notifications reconciles the cover. */
 fx_capture("before-reconcile");open_notifications(page_top());fx_advance(150);fx_drain(0);
 CHECK(new_messages==0 && message_notifications_count()==0);fx_capture("after-reconcile");
#ifdef LEGACY_PROBE
 printf("legacy DB-8 probe unexpectedly passed: %u checks\n",fx_checks);shell_shutdown();plat_shutdown();return 0;
#else
 CHECK(fx_max_active==1);shell_key(K_POWER,1);shell_key(K_POWER,0);fx_advance(100);modem_events();
 sms_unread_refresh();unsigned old=fx_requests-1;for(unsigned i=0;i<4;i++)fx_received();
 CHECK(!new_messages && fx_active==1 && fx_requests==old+1);fx_answer(old,0,"99\n");CHECK(!new_messages && fx_active==1 && fx_requests==old+2);
 unsigned live=fx_requests-1;fx_queries[old].cb(0,"99\n",fx_queries[old].user);CHECK(sms_unread_job.running && fx_active==1 && !new_messages);fx_answer(live,0,"3\n");CHECK(new_messages==3);
 /* A mutation's count predates a later arrival: only the subsequent authoritative read wins. */
 sms_unread_refresh();old=fx_requests-1;sms_mark_read_done(0,"0\n",NULL);CHECK(new_messages==3 && fx_requests==old+1);fx_received();fx_answer(old,0,"0\n");CHECK(new_messages==3 && fx_active==1);fx_drain(2);CHECK(new_messages==2);
 const char *invalid[]={"","1","01\n"," 0\n","0\nextra","0\n\n","-1\n","99999999999999999999\n"};
 for(unsigned i=0;i<sizeof invalid/sizeof *invalid;i++){sms_unread_refresh();unsigned n=fx_requests;fx_answer(n-1,0,invalid[i]);CHECK(new_messages==2 && fx_requests==n && !fx_active);}
 const int errors[]={1,3,-1,130};for(unsigned i=0;i<sizeof errors/sizeof *errors;i++){sms_unread_refresh();unsigned n=fx_requests;fx_answer(n-1,errors[i],"0\n");CHECK(new_messages==2 && fx_requests==n && !fx_active);}
 sms_unread_refresh();old=fx_requests-1;sms_read_all(NULL);CHECK(fx_mutations==1 && fx_mutation);job_cb cb=fx_mutation;fx_mutation=NULL;cb(3,"0\n",fx_mutation_user);fx_outcome("Unconfirmed");CHECK(new_messages==2 && fx_requests==old+1);fx_answer(old,0,"0\n");CHECK(new_messages==2 && fx_active==1);fx_drain(1);CHECK(new_messages==1 && fx_mutations==1);
 /* The global owner survives Home; a read response arriving after its view vanished still reconciles. */
 sms_unread_refresh();old=fx_requests-1;shell_key(K_POWER,1);shell_key(K_POWER,0);fx_answer(old,0,"4\n");CHECK(new_messages==4);sms_loaded(0,"",(void *)(uintptr_t)0x12345);CHECK(fx_active==1);fx_drain(3);CHECK(new_messages==3);
 /* Actual completion paths, including vanished views, all outcomes and no replay of a mutation. */
 const int outcomes[]={0,1,3};
 for(unsigned i=0;i<sizeof outcomes/sizeof *outcomes;i++){
  unsigned n=fx_requests;sms_mark_read_done(outcomes[i],"0\n",NULL);CHECK(fx_requests==n+1 && fx_active==1);fx_drain(2);CHECK(new_messages==2);
  n=fx_requests;sms_loaded(outcomes[i],"",(void *)(uintptr_t)0x12345);CHECK(fx_requests==n+1 && fx_active==1);fx_drain(1);CHECK(new_messages==1);
  n=fx_requests;sms_deleted(outcomes[i],"",(void *)(uintptr_t)0x12345);CHECK(fx_requests==n+1 && fx_active==1);fx_drain(0);CHECK(!new_messages);
  n=fx_requests;sms_download_done(outcomes[i],"",(void *)(uintptr_t)0x12345);CHECK(fx_requests==n+1 && fx_active==1);fx_drain(3);CHECK(new_messages==3);
  struct sms_thread_action *action=calloc(1,sizeof *action);CHECK(action);n=fx_requests;sms_thread_deleted(outcomes[i],"DELETED\n",action);CHECK(fx_requests==n+1 && fx_active==1);fx_drain(2);CHECK(new_messages==2);
  struct sms_multi_delete *batch=calloc(1,sizeof *batch);CHECK(batch);batch->turn.n=1;batch->turn.ok=outcomes[i]==0;batch->turn.unconfirmed=outcomes[i]==3;n=fx_requests;sms_multi_done(&batch->turn);CHECK(fx_requests==n+1 && fx_active==1);fx_drain(1);CHECK(new_messages==1 && fx_mutations==1);
 }
 /* Dismissing notices does not mark unread messages read or manufacture a zero total. */
 open_notifications(page_top());fx_drain(4);CHECK(new_messages==4);notifications_clear(page_top());CHECK(new_messages==4);fx_drain(4);CHECK(new_messages==4 && message_notifications_count()==0);fx_capture("dismissed-still-unread");
 unsigned stable=fx_requests;fx_advance(200);CHECK(fx_requests==stable);
 CHECK(fx_max_active==1 && !sms_unread_job.running && !fx_active);
 printf("actual apps.c unread owner: %u checks PASS, %u queries, max live %u; mutation replay %u\n",fx_checks,fx_requests,fx_max_active,fx_mutations);
 shell_shutdown();plat_shutdown();return 0;
#endif
}
