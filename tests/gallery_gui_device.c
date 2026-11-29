#include <dirent.h> /* private harness repair: do not rely on gallery.c transitive includes */
/* Real ARM widgets: thumbnail pixels, keypad geometry, paging and lifecycle. */
#include "../build/gui/gallery.c"
#include <assert.h>
static void tick(void) {lv_timer_handler();plat_poll(20);}
static void settle(void) {for(unsigned i=0;i<12;i++)tick();}
static void ready(void)
{
    for(unsigned i=0;i<150 && active_gallery && (active_gallery->loading || active_gallery->busy);i++)tick();
    assert(active_gallery && !active_gallery->loading && !active_gallery->busy);
    settle();
}
static void press(int code) {shell_key(code,1);shell_key(code,0);settle();}
static unsigned descriptors(void)
{
    DIR *dir=opendir("/proc/self/fd");assert(dir);unsigned n=0;struct dirent *entry;
    while((entry=readdir(dir)))if(entry->d_name[0]!='.')n++;
    closedir(dir);return n;
}
static void mock_page(const char *name)
{
    char path[768],target[768];snprintf(path,sizeof path,"%s/%s",getenv("FLIPUI_MOCK"),name);
    snprintf(target,sizeof target,"%s/flip-media.list.gallery",getenv("FLIPUI_MOCK"));
    FILE *input=fopen(path,"rb"),*output=fopen(target,"wb");assert(input && output);
    char bytes[4096];size_t n;while((n=fread(bytes,1,sizeof bytes,input)))assert(fwrite(bytes,1,n,output)==n);
    fclose(input);assert(!fclose(output));
}
int main(void)
{
    assert(getenv("FLIPUI_FAKEFB") && getenv("FLIPUI_MOCK"));
    plat_init();shell_init();apps_start();shell_key(K_LID,0);settle();unsigned baseline=descriptors();
    gallery_open();ready();struct gallery *g=active_gallery;
    assert(g->count==12 && g->total==12 && g->selected==0 && g->items[0].state==2);
    lv_area_t grid,tile,last;lv_obj_get_coords(g->grid,&grid);lv_obj_get_coords(g->items[0].tile,&tile);lv_obj_get_coords(g->items[8].tile,&last);
    assert(last.y2<=grid.y2 && lv_obj_get_height(lv_obj_get_parent(g->grid))==234 && lv_obj_get_height(g->grid)==228);
    lv_draw_buf_t *image=lv_snapshot_take(g->grid,LV_COLOR_FORMAT_XRGB8888);assert(image);
    uint32_t displayed,expected;
    memcpy(&displayed,image->data+(tile.y1-grid.y1+37)*image->header.stride+(tile.x1-grid.x1+37)*4,4);
    memcpy(&expected,g->items[0].pixels+(35*70+35)*4,4);
    assert((displayed&0xffffff)==(expected&0xffffff));lv_draw_buf_destroy(image);
    press(K_RIGHT);assert(g->selected==1);press(K_DOWN);assert(g->selected==4);
    press(K_DOWN);assert(g->selected==7);press(K_DOWN);ready();assert(g->selected==10 && g->top==1);
    assert(lv_obj_get_scroll_y(g->grid)==ROW_STEP);
    press(K_RIGHT);assert(g->selected==11);press(K_RIGHT);assert(g->selected==11);press(K_DOWN);assert(g->selected==11);
    press(K_LEFT);assert(g->selected==10);press(K_OK);assert(page_top()!=g->page && g->paused);
    press(K_BACK);ready();assert(page_top()==g->page && g->selected==10 && g->top==1);
    mock_page("flip-media.gallery-page-0");
    char changed[768];snprintf(changed,sizeof changed,"%s/Directory-change-test.jpg",g->directory);
    FILE *event=fopen(changed,"wb");assert(event);fputs("fixture",event);fclose(event);
    for(unsigned i=0;i<150 && (g->count!=48 || g->loading || g->busy);i++)tick();
    ready();assert(g->count==48 && g->selected==10 && g->top==1 && g->total==60);
    while(g->selected/3<15)press(K_DOWN);
    assert(g->selected==46);
    mock_page("flip-media.gallery-page-48");press(K_DOWN);ready();assert(g->offset==48 && g->selected==1 && g->count==12);
    mock_page("flip-media.gallery-page-0");press(K_UP);ready();assert(g->offset==0 && g->selected==46 && g->top==13);
    char cache[640],original[768];snprintf(cache,sizeof cache,"%s",g->cache);snprintf(original,sizeof original,"%s",g->items[0].path);
    shell_key(K_LID,1);settle();assert(g->paused);
    shell_key(K_LID,0);ready();assert(!g->paused && g->selected==46);
    press(K_POWER);assert(!active_gallery);settle();assert(access(cache,F_OK)<0);assert(!access(original,F_OK));
    assert(descriptors()==baseline);
    gallery_open();press(K_POWER);assert(!active_gallery);settle();assert(descriptors()==baseline);
    shell_shutdown();plat_shutdown();unlink(changed);
    puts("Gallery pixels, full rows, D-pad edges, viewer return, refresh, paging, lid and cleanup: OK");return 0;
}
