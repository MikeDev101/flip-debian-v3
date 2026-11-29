/* Native handset-only: actual Camera widgets, owner and vendor HAL. Private
 * framebuffers/photos; no image or subscriber content appears in the result. */
#define _GNU_SOURCE
#include "../build/gui/flipui.h"
static void frame_invalidated(lv_obj_t *object);
static void capture_toast(const char *text);
#define lv_obj_invalidate frame_invalidated
#define shell_toast capture_toast
#define shell_toast_outcome capture_toast
#include "../build/gui/camera.c"
#undef lv_obj_invalidate
#undef shell_toast
#undef shell_toast_outcome
#include <assert.h>
#include <dirent.h>
#include <sys/stat.h>
static long long frames[256];static unsigned count,toasts;static char last_toast[64];
static void frame_invalidated(lv_obj_t *object)
{
    if(cameras && cameras->ready && object==cameras->picture && count<256)frames[count++]=plat_now_ms();
    lv_obj_invalidate(object);
}
static void capture_toast(const char *text){toasts++;snprintf(last_toast,sizeof last_toast,"%s",text);}
static void pump(unsigned ms)
{
    long long end=plat_now_ms()+ms;
    do {lv_timer_handler();plat_poll(5);}while(plat_now_ms()<end);
}
#define WAIT(condition,ms) do {long long end=plat_now_ms()+ms;while(!(condition) && plat_now_ms()<end)pump(5);assert(condition);}while(0)
int main(void)
{
    assert(getenv("FLIPUI_FAKEFB") && getenv("FLIPUI_MOCK") && !getenv("FLIPUI_CAMERA_FRAME"));
    const char *directory=getenv("FLIP_CAMERA_PHOTO_DIR");assert(directory && strstr(directory,"/run/flip-camera-live-")==directory);
    plat_init();shell_init();apps_start();pump(200);page_t *home=page_top();
    unsigned descriptors=0;DIR *fds=opendir("/proc/self/fd");assert(fds);while(readdir(fds))descriptors++;closedir(fds);
    long long opened=plat_now_ms();camera_open();struct camera *c=cameras;assert(c);
    WAIT(c->ready && count,6000);long long startup=frames[0]-opened;
    pump(4000);assert(count>=10 && c->page->fullscreen);
    lv_obj_update_layout(c->page->root);lv_area_t bounds;lv_obj_get_coords(c->picture,&bounds);
    assert(bounds.x1==0 && bounds.y1==0 && lv_obj_get_width(c->picture)==240 && lv_obj_get_height(c->picture)==320);
    unsigned preview_count=count;long long span=frames[count-1]-frames[0];
    long long began=plat_now_ms();assert(camera_key(c->page,K_OK));long long feedback=plat_now_ms()-began;
    assert(c->saving && feedback<=50 && lv_obj_has_flag(c->picture,LV_OBJ_FLAG_HIDDEN));
    page_pop();assert(page_top()==home);WAIT(!cameras,15000);
    assert(toasts==1 && !strcmp(last_toast,"Saved"));
    unsigned photos=0;DIR *dir=opendir(directory);assert(dir);struct dirent *entry;
    while((entry=readdir(dir)))if(strstr(entry->d_name,".jpg")){
        char path[512];snprintf(path,sizeof path,"%s/%s",directory,entry->d_name);struct stat info;
        assert(!stat(path,&info) && S_ISREG(info.st_mode) && (info.st_mode&0777)==0600 && info.st_size>4);photos++;
    }
    closedir(dir);assert(photos==1);
    unsigned after=0;fds=opendir("/proc/self/fd");assert(fds);while(readdir(fds))after++;closedir(fds);assert(after<=descriptors);
    printf("{\"native_widgets_and_hal\":true,\"first_frame_ms\":%lld,\"frames\":%u,\"fps\":%.3f,\"feedback_ms\":%lld,\"back_during_shot_saved\":true,\"private_photos\":%u,\"descriptor_cleanup\":true}\n",startup,preview_count,span?(preview_count-1)*1000.0/span:0,feedback,photos);
    shell_shutdown();plat_shutdown();return 0;
}
