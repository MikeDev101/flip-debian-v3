/* A short conversation laid out while another page is in front (a late thread load) is fitted itself; the page
 * in front is left alone. Before: the fit acted on page_top() (inline_media.c fit_short_thread), so the thread
 * kept a thumbnail too tall to show both bubbles. Build with tools/build-ui-fixture.sh; OLD_API=1 calls the old
 * signature. Runs under qemu-arm with the preview fixtures. */
#include "flipui.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
static void settle(void) {for(unsigned i=0;i<10;i++){lv_timer_handler();plat_poll(20);}}
int main(void)
{
    plat_init();shell_init();apps_start();settle();
    page_t *thread=page_push("Thread");lv_obj_t *list=page_list(thread);
    lv_obj_t *first=bubble_add(thread,list,true,"See you at the park.","10:20 AM",NULL,NULL);
    lv_obj_t *last=bubble_add(thread,list,false,"Photo from our walk","10:24 AM",NULL,NULL);
    char path[640];snprintf(path,sizeof path,"%s/Photo.png",getenv("FLIP_FILE_ROOT"));
    lv_obj_t *photo=inline_photo(last,path);assert(photo);bubble_set_content(last,photo,INLINE_PHOTO_SIDE);
    page_t *front=page_push("Front");lv_obj_t *other=page_list(front);
    for(int i=0;i<6;i++)list_item(front,other,LV_SYMBOL_FILE,"Row",NULL,NULL);
    page_refresh_softkeys();settle();
    lv_obj_scroll_to_y(other,40,LV_ANIM_OFF);int scrolled=lv_obj_get_scroll_y(other);
#ifdef OLD_API
    inline_photos_load();
#else
    inline_photos_load(list);
#endif
    settle();
    assert(page_top()==front && lv_obj_get_scroll_y(other)==scrolled);     /* the page in front is untouched */
    page_pop();settle();
    lv_area_t view,top,bottom;lv_obj_get_coords(list,&view);lv_obj_get_coords(first,&top);lv_obj_get_coords(last,&bottom);
    if(!(top.y1>=view.y1 && bottom.y2<=view.y2)){fprintf(stderr,"thread not fitted: view %d..%d, bubbles %d..%d\n",(int)view.y1,(int)view.y2,(int)top.y1,(int)bottom.y2);return 1;}
    shell_shutdown();plat_shutdown();puts("fit owner: OK");return 0;
}
