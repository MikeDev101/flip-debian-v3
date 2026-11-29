/* Inline media and Share lifetime: nothing outlives its screen, and Share respects an existing draft.
 * Runs under qemu-arm with the preview fixtures (FLIPUI_MOCK, FLIPUI_MOCK_DELAY_MS=400). */
#include "flipui.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static void settle(void) {for(unsigned i=0;i<10;i++){lv_timer_handler();plat_poll(20);}}
static void wait_jobs(void) {for(unsigned i=0;i<60;i++){lv_timer_handler();plat_poll(20);}}
static void press(int key) {shell_key(key,1);shell_key(key,0);settle();}
static bool has_text(lv_obj_t *obj,const char *needle)
{
    if(lv_obj_check_type(obj,&lv_label_class) && strstr(lv_label_get_text(obj),needle))return true;
    for(uint32_t i=0;i<lv_obj_get_child_count(obj);i++)if(has_text(lv_obj_get_child(obj,i),needle))return true;
    return false;
}
static void open_thread(void)
{
    apps_open_messages();wait_jobs();press(K_OK);wait_jobs();
    assert(inline_media_live()==2);                       /* one photo, one voice-note line */
}
int main(void)
{
    plat_init();shell_init();apps_start();
    /* 1. leaving the thread while a clip is being prepared stops it and frees every inline object */
    open_thread();press(K_UP);assert(!strcmp(page_top()->sk_mid,"Play"));
    press(K_OK);assert(media_inline_path()[0]);assert(!strcmp(page_top()->sk_mid,"Stop"));
    press(K_BACK);assert(!media_inline_path()[0]);assert(inline_media_live()==0);
    wait_jobs();assert(!media_inline_path()[0]);          /* the late prepare result is ignored */
    /* 2. pressing OK again on the playing clip stops it; the key label follows */
    press(K_OK);wait_jobs();assert(inline_media_live()==2);press(K_UP);
    press(K_OK);assert(media_inline_path()[0]);press(K_OK);assert(!media_inline_path()[0]);
    assert(!strcmp(page_top()->sk_mid,"Play"));
    /* 3. Home (and so lid close, which goes Home) leaves nothing playing and nothing alive */
    press(K_OK);assert(media_inline_path()[0]);press(K_POWER);settle();
    assert(!media_inline_path()[0]);assert(inline_media_live()==0);wait_jobs();
    /* 4. an incoming call interrupts inline playback */
    open_thread();press(K_UP);press(K_OK);assert(media_inline_path()[0]);
    media_interrupt();assert(!media_inline_path()[0]);assert(!strcmp(page_top()->sk_mid,"Play"));
    press(K_POWER);settle();assert(inline_media_live()==0);
    /* 5. photos: focusing the photo bubble offers Open; a refresh of the list does not leak objects */
    open_thread();press(K_UP);press(K_UP);assert(!strcmp(page_top()->sk_mid,"Open"));
    press(K_OK);wait_jobs();press(K_BACK);wait_jobs();assert(inline_media_live()==2);
    press(K_POWER);settle();assert(inline_media_live()==0);
    /* 6. Share with a draft already saved: the draft is kept and the shared file is added, never duplicated */
    char shared[640],draft[640];snprintf(shared,sizeof shared,"%s/Shared.jpg",getenv("FLIP_FILE_ROOT"));snprintf(draft,sizeof draft,"%s/Draft.jpg",getenv("FLIP_FILE_ROOT"));
    apps_share_file(shared);wait_jobs();
    assert(!strcmp(page_top()->title,"Add to draft?"));press(K_OK);
    page_t *compose=page_top();assert(!strcmp(compose->title,"New message"));
    assert(has_text(compose->root,"2 attachments"));
    press(K_POWER);settle();apps_share_file(draft);wait_jobs();assert(!strcmp(page_top()->title,"Add to draft?"));press(K_OK);
    assert(has_text(page_top()->root,"1 attachment"));      /* same file as the draft's: once */
    press(K_POWER);settle();
    /* Cancel leaves the saved draft and recipient intact and adds nothing. */
    press(K_POWER);apps_share_file(shared);wait_jobs();assert(!strcmp(page_top()->title,"Add to draft?"));press(K_SOFT_RIGHT);
    assert(has_text(page_top()->root,"1 attachment"));press(K_POWER);
    /* 7. refused inputs do not open anything */
    page_t *before=page_top();apps_share_file("relative.jpg");apps_share_file("");apps_share_text("");settle();assert(page_top()==before);
    /* A short photo thread fits fully; the first message is never cut through its text. */
    page_t *short_thread=page_push("Thread");lv_obj_t *list=page_list(short_thread);
    lv_obj_t *first=bubble_add(short_thread,list,true,"See you at the park.","10:20 AM",NULL,NULL);
    lv_obj_t *last=bubble_add(short_thread,list,false,"Photo from our walk","10:24 AM",NULL,NULL);
    char photo_path[640];snprintf(photo_path,sizeof photo_path,"%s/Photo.png",getenv("FLIP_FILE_ROOT"));
    lv_obj_t *photo=inline_photo(last,photo_path);assert(photo);bubble_set_content(last,photo,INLINE_PHOTO_SIDE);
    /* The thread is laid out while another page is in front (a late load): the fit is the thread's, not the
     * front page's. */
    page_t *front=page_push("Front");page_refresh_softkeys();settle();inline_photos_load(list);settle();
    assert(page_top()==front);page_pop();settle();
    lv_area_t viewport,top,bottom;lv_obj_get_coords(list,&viewport);lv_obj_get_coords(first,&top);lv_obj_get_coords(last,&bottom);
    assert(top.y1>=viewport.y1 && bottom.y2<=viewport.y2);press(K_POWER);assert(inline_media_live()==0);
    shell_shutdown();plat_shutdown();puts("Inline media and Share lifetime: OK");return 0;
}
