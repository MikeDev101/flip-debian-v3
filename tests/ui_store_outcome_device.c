#define _GNU_SOURCE
#ifndef APPS_SOURCE
#define APPS_SOURCE "../build/gui/apps.c"
#endif
#ifndef NOTICES_SOURCE
#define NOTICES_SOURCE "../build/gui/message_notifications.c"
#endif
#include APPS_SOURCE
#include NOTICES_SOURCE
#include "store_outcome.h"
static unsigned fx_checks,fx_mutations,fx_reads,fx_unread_reads,fx_notice_reads;
#define CHECK(v) do{fx_checks++;if(!(v)){fprintf(stderr,"FAIL:%d %s\n",__LINE__,#v);exit(1);}}while(0)
struct fx_reply {job_cb cb;void *user;int status;char output[128];};
static struct fx_reply fx_pending[128];static unsigned fx_first,fx_last,fx_mode;
static char fx_verbs[128][40],fx_ids[128][80];
void __real_job_run_argv(const char *const [],job_cb,void *,bool);
static bool fx_store_command(const char *const argv[])
{
 if(!argv[1])return false;
 if(!strcmp(argv[0],"flip-call-log"))return !strcmp(argv[1],"delete") || !strcmp(argv[1],"delete-all") || !strcmp(argv[1],"seen");
 if(!strcmp(argv[0],"flip-sms"))return !strcmp(argv[1],"delete");
 return !strcmp(argv[0],"flip-message") && (!strcmp(argv[1],"delete-thread") || !strcmp(argv[1],"read") || !strcmp(argv[1],"read-all") || !strcmp(argv[1],"notifications-dismiss"));
}
void __real_job_run_argv_global_read(const char *const [],job_cb,void *);
void __wrap_job_run_argv_global_read(const char *const argv[],job_cb cb,void *user)
{
 CHECK(!strcmp(argv[0],"flip-message") && argv[1] && !strcmp(argv[1],"unread-count") && !argv[2]);
 fx_unread_reads++;fx_reads++;__real_job_run_argv_global_read(argv,cb,user);
}
void __wrap_job_run_argv(const char *const argv[],job_cb cb,void *user,bool finish)
{
 if(!fx_store_command(argv)){
  if(!strcmp(argv[0],"flip-message") && argv[1]){if(!strcmp(argv[1],"unread-count"))fx_unread_reads++;if(!strcmp(argv[1],"notifications-ui"))fx_notice_reads++;}
  fx_reads++;__real_job_run_argv(argv,cb,user,finish);return;
 }
 CHECK(fx_last<128 && fx_mutations<128);unsigned at=fx_mutations++;
 snprintf(fx_verbs[at],sizeof fx_verbs[at],"%s",argv[1]);snprintf(fx_ids[at],sizeof fx_ids[at],"%s",argv[2]?argv[2]:"");
 int status=fx_mode==9?(at%3==0?0:at%3==1?3:1):(int)fx_mode;
 fx_pending[fx_last]=(struct fx_reply){cb,user,status,{0}};snprintf(fx_pending[fx_last].output,sizeof fx_pending[fx_last].output,"%s",!strcmp(argv[1],"delete-thread")?"DELETED\n":!strcmp(argv[1],"read") || !strcmp(argv[1],"read-all")?"0\n":"");fx_last++;
}
static void fx_flush(void){while(fx_first<fx_last){struct fx_reply r=fx_pending[fx_first++];if(r.cb)r.cb(r.status,r.output,r.user);}}
static void fx_advance(unsigned ms){long long until=plat_now_ms()+ms;while(plat_now_ms()<until){lv_timer_handler();shell_tick();plat_poll(5);}}
static void fx_wait_read(const struct job_once *job,const unsigned *requests,unsigned previous)
{
 long long until=plat_now_ms()+500;
 while((*requests<=previous || job->running) && plat_now_ms()<until){fx_advance(5);fx_flush();}
 CHECK(*requests>previous && !job->running);
}
static void fx_wait_unread(unsigned previous){fx_wait_read(&sms_unread_job,&fx_unread_reads,previous);}
static bool fx_text(const lv_obj_t *object,const char *text)
{
 if(lv_obj_check_type(object,&lv_label_class) && !strcmp(lv_label_get_text(object),text))return true;
 for(unsigned i=0;i<lv_obj_get_child_count(object);i++)if(fx_text(lv_obj_get_child(object,(int)i),text))return true;
 return false;
}
extern int shell_state_roles(const lv_obj_t *objects[7]);
static void fx_toast(const char *text){const lv_obj_t *roles[7];shell_state_roles(roles);CHECK(roles[4] && !lv_obj_has_flag(roles[4],LV_OBJ_FLAG_HIDDEN) && fx_text(roles[4],text));}
static void fx_capture(const char *name)
{
 const char *directory=getenv("OUTCOME_CAPTURES");if(!directory)return;
 fx_advance(90);char path[PATH_MAX];snprintf(path,sizeof path,"%s/%s-%s.raw",directory,name,shell_dark_mode()?"dark":"light");
 FILE *in=fopen(getenv("FLIPUI_FAKEFB"),"rb"),*out=fopen(path,"wb");CHECK(in && out);char bytes[4096];size_t got;
 while((got=fread(bytes,1,sizeof bytes,in)))CHECK(fwrite(bytes,1,got,out)==got);
 CHECK(!ferror(in) && !fclose(in) && !fclose(out));
 snprintf(path,sizeof path,"%s/%s-%s.outer.raw",directory,name,shell_dark_mode()?"dark":"light");
 in=fopen(getenv("FLIPUI_FAKEFB1"),"rb");out=fopen(path,"wb");CHECK(in && out);while((got=fread(bytes,1,sizeof bytes,in)))CHECK(fwrite(bytes,1,got,out)==got);CHECK(!ferror(in) && !fclose(in) && !fclose(out));
}
static void fx_home(void){shell_key(K_POWER,1);shell_key(K_POWER,0);fx_advance(150);fx_flush();}
static unsigned fx_ok,fx_unknown;
static void fx_batch_done(struct jobs_in_turn *turn){fx_ok=turn->ok;fx_unknown=turn->unconfirmed;}
static void fx_batch_argv(struct jobs_in_turn *turn,unsigned i,const char **argv){(void)turn;static const char *ids[]={"a","b","c"};argv[0]="flip-call-log";argv[1]="delete";argv[2]=ids[i];}
int main(void)
{
 plat_init();shell_init();apps_start();fx_flush();fx_advance(250);CHECK(shell_dark_mode()==!strcmp(getenv("FLIPUI_THEME"),"dark"));
 CHECK(store_outcome_of(0)==STORE_CONFIRMED && store_outcome_of(3)==STORE_UNCONFIRMED);CHECK(!job_completion_not_dispatched());
 CHECK(store_outcome_of(1)==STORE_FAILED && store_outcome_of(2)==STORE_FAILED);
 /* Raw abnormal status cannot prove non-dispatch: committed-child controls separately prove this boundary. */
 const int abnormal[]={-1,75,124,125,126,127,130,143};
 for(unsigned i=0;i<sizeof abnormal/sizeof abnormal[0];i++)CHECK(store_outcome_of(abnormal[i])==STORE_UNCONFIRMED);
 CHECK(!strcmp(store_outcome_text(3,"Saved","Not saved"),"Unconfirmed"));CHECK(!strcmp(store_outcome_text(0,"Saved","Not saved"),"Saved"));
 bool gone=true;CHECK(!strcmp(sms_delete_outcome(3,"DELETED\nDRAFT KEPT\n",&gone),"Unconfirmed") && !gone);CHECK(!strcmp(sms_delete_outcome(0,"DELETED\n",&gone),"Conversation deleted") && gone);CHECK(!strcmp(sms_delete_outcome(1,"DELETED\n",&gone),"Could not delete conversation") && !gone);
 /* Shared batch sequencing records uncertainty separately; one invocation per id, no replay. */
 fx_mode=9;unsigned before=fx_mutations;struct jobs_in_turn turn={.n=3,.argv_of=fx_batch_argv,.each=history_multi_each,.done=fx_batch_done};turn_next(&turn);fx_flush();CHECK(fx_mutations==before+3 && fx_ok==1 && fx_unknown==1);CHECK(!strcmp(fx_ids[before],"a") && !strcmp(fx_ids[before+1],"b") && !strcmp(fx_ids[before+2],"c"));
 fx_mode=3;call_history_open(false);fx_flush();fx_advance(250);page_t *history_page=page_top();struct call_history_context *history=history_page->ctx;CHECK(history->count);uintptr_t hg=history->generation;
 shell_toast_outcome("Earlier outcome");history_deleted(3,"",(void *)hg);fx_toast("Unconfirmed");fx_capture("history-delete");fx_advance(150);
 /* Synthetic timeout completion, outside any proved pre-dispatch context; no mutation is replayed. */
 before=fx_mutations;shell_toast_outcome("Earlier outcome");history_deleted(124,"",(void*)hg);CHECK(fx_mutations==before&&!job_completion_not_dispatched());fx_toast("Unconfirmed");fx_capture("history-delete-timeout");
 struct history_multi *hm=history_multi_new(hg);CHECK(hm);hm->turn.n=3;strcpy(hm->id[0],"a");strcpy(hm->id[1],"b");strcpy(hm->id[2],"c");fx_mode=9;before=fx_mutations;shell_toast_outcome("Earlier outcome");turn_next(&hm->turn);fx_flush();CHECK(fx_mutations==before+3);fx_mode=3;fx_toast("Unconfirmed");fx_capture("history-batch");fx_home();
 /* Single-message delete is never inferred from an unknown commit. There is no pure detail-get protocol. */
 struct sms_item item={0};item.field[0]="00000000000000000000000000000001";item.field[4]="+15550100100";sms_item_open(&item);fx_advance(200);struct sms_view_context *view=page_top()->ctx;CHECK(view->details_loaded);page_t *message_page=page_top();unsigned reads=fx_reads;before=fx_mutations;shell_toast_outcome("Earlier outcome");sms_deleted(3,"",(void *)view->generation);CHECK(page_top()==message_page);CHECK(!view->deleted && fx_mutations==before);fx_toast("Unconfirmed");fx_capture("message-delete");fx_advance(150);CHECK(!view->deleted && page_top()==view->page);uintptr_t vg=view->generation;fx_home();sms_deleted(3,"",(void *)vg);fx_toast("Unconfirmed");
 apps_open_messages();fx_advance(200);struct sms_thread_action *action=calloc(1,sizeof *action);CHECK(action);strcpy(action->thread,"test");shell_toast_outcome("Earlier outcome");sms_thread_deleted(3,"DELETED\n",action);fx_toast("Unconfirmed");fx_capture("conversation-delete");
 struct sms_multi_delete *sm=calloc(1,sizeof *sm);CHECK(sm);sm->turn=(struct jobs_in_turn){.n=3,.argv_of=sms_multi_argv,.each=sms_multi_each,.done=sms_multi_done};strcpy(sm->a[0].thread,"a");strcpy(sm->a[1].thread,"b");strcpy(sm->a[2].thread,"c");fx_mode=9;before=fx_mutations;shell_toast_outcome("Earlier outcome");turn_next(&sm->turn);fx_flush();CHECK(fx_mutations==before+3);fx_mode=3;fx_toast("Unconfirmed");fx_capture("conversation-batch");
 before=fx_mutations;reads=fx_unread_reads;shell_toast_outcome("Earlier outcome");sms_read_all(NULL);fx_flush();fx_wait_unread(reads);CHECK(fx_mutations==before+1 && fx_unread_reads>reads);fx_toast("Unconfirmed");fx_capture("mark-all-read");
 fx_home();before=fx_mutations;apps_open_conversation("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","+15550100100");fx_advance(250);CHECK(fx_mutations==before+1 && !strcmp(fx_verbs[before],"read"));reads=fx_unread_reads;shell_toast_outcome("Earlier outcome");fx_flush();fx_wait_unread(reads);CHECK(fx_mutations==before+1 && fx_unread_reads>reads);fx_toast("Unconfirmed");fx_capture("mark-read");
 new_messages=7;reads=fx_unread_reads;sms_mark_read_done(0,"0\n",NULL);fx_wait_unread(reads);CHECK(new_messages==1);sms_mark_read_done(1,"",NULL);fx_toast("Messages unavailable");fx_home();
 open_notifications(page_top());fx_advance(100);before=fx_mutations;reads=fx_notice_reads;shell_toast_outcome("Earlier outcome");message_notifications_clear();CHECK(mutating);fx_flush();CHECK(!mutating && fx_mutations==before+1 && fx_notice_reads>reads);fx_toast("Unconfirmed");fx_capture("notification-dismiss");
 /* Submitted cancellation is uncertain, unlike a synchronous admission refusal. */
 fx_mode=130;before=fx_mutations;reads=fx_notice_reads;shell_toast_outcome("Earlier outcome");message_notifications_clear();CHECK(mutating);fx_flush();fx_wait_read(&load,&fx_notice_reads,reads);CHECK(!mutating&&fx_mutations==before+1&&fx_notice_reads>reads&&!job_completion_not_dispatched());fx_toast("Unconfirmed");fx_capture("notification-dismiss-abnormal");
 /* A callback after leaving a page owns no freed pointer. Failure and success retain their prior roles. */
 history_deleted(1,"",(void *)hg);fx_toast("Could not delete");sms_deleted(1,"",(void *)vg);fx_toast("Could not delete message");
 CHECK(!strcmp(bt_outcome(0,3,""),"Bluetooth state unavailable"));
 printf("durable-store GUI outcomes: %u checks PASS\n",fx_checks);shell_shutdown();plat_shutdown();return 0;
}
