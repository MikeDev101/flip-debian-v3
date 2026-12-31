/* Search must cover a collection beyond its first rendered page; absent results must never activate stale focus. */
#include "flipui.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
static void settle(void) {long long start=plat_now_ms();do{lv_timer_handler();plat_poll(20);}while(plat_now_ms()-start<240 || (job_running() && plat_now_ms()-start<4000));}
static void press(int key) {shell_key(key,1);shell_key(key,0);settle();}
static bool text(lv_obj_t *o,const char *needle)
{
 if(lv_obj_check_type(o,&lv_label_class) && strstr(lv_label_get_text(o),needle))return true;
 for(unsigned i=0;i<lv_obj_get_child_count(o);i++)if(text(lv_obj_get_child(o,i),needle))return true;
 return false;
}
static char source_path[128],selected_path[128];
static void path_chosen(void *user) {snprintf(selected_path,sizeof selected_path,"%s",(const char *)user);}
static void path_changed(page_t *p) {(void)p;strcpy(source_path,"changed-on-parent-refresh");}
int main(void)
{
 plat_init();shell_init();apps_start();apps_open_messages();settle();
 assert(lv_obj_get_child_count(page_top()->list)==50);
 press(K_1+1);assert(!strcmp(page_top()->search,"2"));assert(lv_obj_get_child_count(page_top()->list)==1);
 assert(text(page_top()->list,"Alex Rivera"));
 press(K_SOFT_RIGHT);assert(!page_top()->search[0] && lv_obj_get_child_count(page_top()->list)==50);
 press(K_1+8);assert(!page_top()->search_has_matches && text(page_top()->list,"No matches"));
 page_t *p=page_top();press(K_OK);press(K_CALL);assert(page_top()==p);
 press(K_BACK);assert(!p->search[0]);
 shell_key(K_1+1,1);shell_key(K_1+1,0);shell_key(K_1+4,1);shell_key(K_1+4,0);
 assert(!strcmp(p->search,"25") && text(p->search_label,"25"));settle();
 assert(lv_obj_get_child_count(p->list)==1 && text(p->list,"Alex Rivera"));press(K_POWER);
 apps_open_dialer(-1);press(K_SOFT_LEFT);assert(!strcmp(page_top()->title,"Call history"));
 press(K_1+1);assert(lv_obj_get_child_count(page_top()->list)==1 && text(page_top()->list,"Alex Rivera"));
 press(K_BACK);assert(!page_top()->search[0]);press(K_POWER);
 files_open();settle();press(K_OK);assert(lv_obj_get_child_count(page_top()->list)==41);
 press(K_1+8);assert(text(page_top()->list,"Zebra.txt") && lv_obj_get_child_count(page_top()->list)==1);
 press(K_SOFT_LEFT);assert(!strcmp(page_top()->title,"Options"));press(K_BACK);press(K_BACK);
 assert(!page_top()->search[0] && lv_obj_get_child_count(page_top()->list)==41);press(K_POWER);
 settings_open();settle();press(K_1+2);press(K_1+3);assert(text(page_top()->list,"Display"));
 lv_obj_t *focused=lv_group_get_focused(page_top()->group);assert(focused && !lv_obj_has_flag(focused,LV_OBJ_FLAG_HIDDEN));
 assert(text(focused,"Display"));press(K_OK);assert(!strcmp(page_top()->title,"Display & Home"));press(K_POWER);
 /* Settings: rows of other pages are found too, each with its page. A page opens; a switch is shown, not switched. */
 settings_open();settle();
 press(K_1+7);press(K_1+3);press(K_1+1);                        /* "vib": Sound & vibration, then the rows of its page */
 p=page_top();assert(text(p->list,"Call vibration") && text(p->list,"Emergency alerts") && !text(p->list,"Network"));
 press(K_DOWN);focused=lv_group_get_focused(p->group);assert(text(focused,"Call vibration") && text(focused,"Sound & vibration"));
 int vibration=settings_read_int("call_vibration",1);
 press(K_OK);assert(!strcmp(page_top()->title,"Sound & vibration") && text(lv_group_get_focused(page_top()->group),"Call vibration"));
 assert(settings_read_int("call_vibration",1)==vibration);
 press(K_BACK);assert(page_top()==p && !strcmp(p->search,"842") && text(lv_group_get_focused(p->group),"Call vibration"));
 for(int i=0;i<3;i++)press(K_BACK);                              /* erased: the nine rows of the main list again */
 assert(page_top()==p && !p->search[0] && lv_obj_get_child_count(p->list)==9 && text(p->list,"Network"));
 press(K_1+8);press(K_1+8);press(K_1+8);assert(!p->search_has_matches && text(p->list,"No matches"));press(K_OK);assert(page_top()==p);press(K_POWER);
 settings_open();settle();press(K_1+6);press(K_1+1);press(K_1+6);press(K_1+2);         /* "scre": Screen timeout, a choice under its title */
 p=page_top();while(!text(lv_group_get_focused(p->group),"Screen timeout"))press(K_DOWN);
 press(K_OK);assert(lv_group_get_focused(page_top()->group)==lv_group_get_obj_by_index(page_top()->group,1));press(K_POWER);
 contacts_open();settle();press(K_1+1);assert(text(page_top()->list,"Alex Rivera"));
 press(K_BACK);assert(!page_top()->search[0]);press(K_POWER);
 /* Menus retain the selected file even if the parent refreshes its storage while closing. */
 page_t *owner=page_push("Owner");owner->on_show=path_changed;
 static const struct page_option options[]={{LV_SYMBOL_UPLOAD,"Share",path_chosen}};
 strcpy(source_path,"/synthetic/original.jpg");page_options_file(options,1,source_path);
 strcpy(source_path,"changed-while-menu-open");press(K_OK);
 assert(!strcmp(source_path,"changed-on-parent-refresh"));assert(!strcmp(selected_path,"/synthetic/original.jpg"));
 selected_path[0]=0;page_options_file(options,1,"/synthetic/cancel.jpg");press(K_BACK);assert(!selected_path[0]);press(K_POWER);
 shell_shutdown();plat_shutdown();puts("Complete-collection search, shared controls and safe empty focus: OK");return 0;
}
