/* Opening the call log clears the missed-call notice, whichever list is opened (stock GcsDialer
 * CallLogActivity.onResume -> CallLogNotificationsService.cancelAllMissedCalls). Synthetic fixtures only. */
#include "../build/gui/apps.c"
#include <assert.h>
static void settle(void) {for(unsigned i=0;i<20;i++){lv_timer_handler();plat_poll(10);}}
static bool job_seen(const char *path) {
 FILE *f=fopen(path,"r");if(!f)return false;char line[512];bool seen=false;
 while(fgets(line,sizeof line,f))if(strstr(line,"flip-call-log seen"))seen=true;
 fclose(f);return seen;
}
int main(void)
{
 const char *log=getenv("FLIPUI_JOB_LOG");assert(log);
 plat_init();shell_init();apps_start();shell_key(K_LID,0);settle();
 assert(!job_seen(log));
 call_history_open(false);settle();
 assert(!strcmp(page_top()->title,"Call history"));
 assert(job_seen(log));
 return 0;
}
