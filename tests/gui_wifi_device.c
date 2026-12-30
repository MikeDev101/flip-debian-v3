/* Wi-Fi UI uses private synthetic fixtures and fake jobs: never changes a radio. */
#include "../build/gui/apps.c"
#include <assert.h>
extern int shell_state_roles(const lv_obj_t *objects[7]);
static const char *rendered_middle(void) {const lv_obj_t *roles[7];shell_state_roles(roles);assert(roles[2]);return lv_label_get_text(roles[2]);}
static void settle(void) {for(unsigned i=0;i<10;i++){lv_timer_handler();plat_poll(10);}}
static void press(int key) {shell_key(key,1);shell_key(key,0);settle();}
static void wait_connected(void) {
 long long deadline=plat_now_ms()+4000;
 while(wifi_connecting && plat_now_ms()<deadline){plat_poll(10);lv_timer_handler();}
 assert(!wifi_connecting);settle();
}
static void pick(unsigned index) {lv_group_focus_obj(lv_group_get_obj_by_index(page_top()->group,index));press(K_OK);}
int main(void)
{
 assert(getenv("FLIPUI_FAKEFB") && getenv("FLIPUI_MOCK"));
 assert(net_connected(0,"ssid=Example\nwpa_state=COMPLETED\nid=0\n"));
 assert(!net_connected(0,"ssid=wpa_state=COMPLETED\nwpa_state=SCANNING\n"));
 assert(!net_connected(1,"wpa_state=COMPLETED\n") && !net_connected(0,"wpa_state=COMPLETEDextra\n"));
 struct wifi_network network;
 char literal[]="-65\t6261636b5c783431\tsecured\tsaved\t-\tback\\x41";
 assert(wifi_parse(literal,&network) && !strcmp(network.hex,"6261636b5c783431") && !strcmp(network.name,"back\\x41") && network.saved);
 const char *bad[]={"-50\t1\tsecured\tnew\t-\tBad","x\t41\tsecured\tnew\t-\tBad",
 "-20\t41\tx\tnew\t-\tBad","-20\t41\topen\tx\t-\tBad","-20\t41\topen\tnew\tx\tBad",
 "-20\t41\topen\tnew\t-\tBad\tExtra","-20\tGG\topen\tnew\t-\tBad"};
 for(unsigned i=0;i<sizeof bad/sizeof bad[0];i++){char line[160];strcpy(line,bad[i]);assert(!wifi_parse(line,&network));}
 plat_init();shell_init();apps_start();shell_key(K_LID,0);settle();
 apps_open_wifi();settle();page_t *list=page_top();struct wifi_list *c=list->ctx;
 assert(c->count==5 && !strcmp(rendered_middle(),"Details"));press(K_OK);       /* the preview fixtures' scan: five networks */
 assert(!strcmp(page_top()->title,"HomeNet") && !wifi_connecting);press(K_BACK);
 /* Saved joins and open networks use exact hex identities, without an editor. */
 pick(3);assert(page_top()==list);wait_connected();assert(!strcmp(page_top()->title,"Wi-Fi"));
 pick(2);assert(page_top()==list);wait_connected();
 /* Incomplete/failed responses do not claim a connection or discard the page. */
 pick(1);page_t *editor=page_top();assert(wifi_psk && !strcmp(editor->title,"Cafe Guest"));
 wifi_pending_page=editor;wifi_connecting=true;wifi_close_editor=true;wifi_connected(1,"",NULL);
 assert(page_top()==editor && !wifi_connecting);press(K_BACK);press(K_POWER);
    apps_open_wifi();settle();pick(1);assert(!strcmp(page_top()->sk_mid,"Connect"));
    lv_textarea_set_text(lv_group_get_focused(page_top()->group),"test-only-123");press(K_OK);assert(!strcmp(page_top()->title,"Wi-Fi"));
    press(K_SOFT_LEFT);assert(!strcmp(page_top()->title,"Options"));press(K_BACK);press(K_POWER);
    /* Association completes across Home and must not pop the new foreground app. */
    apps_open_wifi();settle();pick(1);lv_textarea_set_text(wifi_psk,"synthetic-password");
    setenv("FLIPUI_MOCK_DELAY_MS","1500",1);shell_key(K_OK,1);shell_key(K_OK,0);unsetenv("FLIPUI_MOCK_DELAY_MS");
    assert(wifi_connecting);press(K_POWER);apps_open_messages();settle();page_t *messages=page_top();
    long long wifi_deadline=plat_now_ms()+2500;
    while(wifi_connecting && plat_now_ms()<wifi_deadline){plat_poll(20);lv_timer_handler();}
    assert(!wifi_connecting && page_top()==messages);press(K_POWER);
    /* An incoming call remains on top; a completed hidden editor leaves on return. */
    apps_open_wifi();settle();pick(1);lv_textarea_set_text(wifi_psk,"synthetic-password");
    setenv("FLIPUI_MOCK_DELAY_MS","1500",1);shell_key(K_OK,1);shell_key(K_OK,0);unsetenv("FLIPUI_MOCK_DELAY_MS");
    assert(wifi_connecting);update_call(4,"+15550100100", NULL);page_t *ring=call_page;
    wifi_deadline=plat_now_ms()+2500;
    while(wifi_connecting && plat_now_ms()<wifi_deadline){plat_poll(20);lv_timer_handler();}
    assert(!wifi_connecting && page_top()==ring && !strcmp(ring->sk_mid,"Answer"));
    call_finished();settle();assert(!strcmp(page_top()->title,"Wi-Fi"));
    press(K_DOWN);press(K_OK);wifi_pending_page=page_top();wifi_connecting=true;wifi_connected(3,"",NULL);
    assert(!wifi_connecting && !strcmp(page_top()->title,"Wi-Fi"));press(K_POWER);

 /* Leaving a delayed scan cancels only that page's reads; it cannot mutate Messages. */
 setenv("FLIPUI_MOCK_DELAY_MS","1500",1);apps_open_wifi();unsetenv("FLIPUI_MOCK_DELAY_MS");
 assert(page_top()->input_pending);press(K_BACK);apps_open_messages();settle();page_t *messages_after_scan=page_top();
 long long deadline=plat_now_ms()+1700;while(plat_now_ms()<deadline){plat_poll(10);lv_timer_handler();}
 assert(page_top()==messages_after_scan);press(K_POWER);
 /* Switching off under an incoming page stays off when that page closes. */
 apps_open_wifi();settle();list=page_top();wifi_pending_page=list;wifi_connecting=true;
 update_call(4,"+15550100100", NULL);wifi_off_done(0,"",NULL);assert(page_top()==call_page);
 call_finished();settle();
 assert(page_top()==list && !list->input_pending && !((struct wifi_list *)list->ctx)->count);
 press(K_POWER);shell_shutdown();plat_shutdown();puts("Wi-Fi identities, saved/open flows, failures and page lifetimes: OK");return 0;
}
