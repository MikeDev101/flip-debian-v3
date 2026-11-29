/* One private wallpaper record. The decoder writes a panel-sized raster,
 * so drawing Home does not launch a process or decode the source photo. */
#include "flipui.h"
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/stat.h>
#include <unistd.h>

#define WALLPAPER_HEIGHT 272
#define WALLPAPER_BYTES (SCR_W * WALLPAPER_HEIGHT * 4)
#define STOCK_BYTES (SCR_W * WALLPAPER_HEIGHT * 2)
enum { THUMB_W=36, THUMB_H=42 };
static const struct preset {const char *name;uint32_t color;const char *asset;} presets[]={
    {"Default",0x1d2430,NULL},{"Ocean",0x102840,NULL},{"Forest",0x173029,NULL},{"Plum",0x30243c,NULL},
    {"Earthrise",0x1d2430,"earthrise"},{"Alpenglow",0x1d2430,"alpenglow"},{"Desert Night",0x1d2430,"desert"}
};
enum { PRESETS=sizeof presets/sizeof presets[0], PHOTO=PRESETS };
_Static_assert(PRESETS<=10,"wallpaper setting stores a single digit");

static lv_obj_t *home;
static lv_image_dsc_t backdrop;
static unsigned char *pixels;
static unsigned selected;
static bool record_valid;
static page_t *progress;
static bool installing;

static const char *state_path(void)
{
    const char *override=getenv("FLIP_WALLPAPER_STATE");
    if (override && override[0]) return override;
    return getenv("FLIPUI_MOCK")?NULL:"/var/lib/flip/wallpaper";
}

static bool read_all(int fd,void *data,size_t length)
{
    unsigned char *out=data;
    while (length) {
        ssize_t used=read(fd,out,length);
        if (used<0 && errno==EINTR) continue;
        if (used<=0) return false;
        out+=used;
        length-=(size_t)used;
    }
    return true;
}

static int stock_open(unsigned choice)
{
    const char *root=getenv("FLIP_STOCK_MEDIA");
    char path[512];
    int n=snprintf(path,sizeof path,"%s/wallpapers/%s.rgb565",
        root?root:"/usr/share/flip",presets[choice].asset);
    if (n<0 || (size_t)n>=sizeof path) return -1;
    int fd=open(path,O_RDONLY|O_CLOEXEC|O_NONBLOCK|O_NOFOLLOW);
    if (fd<0) return -1;
    struct stat info;
    if (!fstat(fd,&info) && S_ISREG(info.st_mode) && info.st_size==STOCK_BYTES) return fd;
    close(fd);
    return -1;
}

static unsigned char *stock_wallpaper(unsigned choice)
{
    int fd=stock_open(choice);
    if(fd<0)return NULL;
    unsigned char *photo=malloc(STOCK_BYTES);
    if(photo && !read_all(fd,photo,STOCK_BYTES)){free(photo);photo=NULL;}
    close(fd);
    return photo;
}

static bool stock_thumbnail(unsigned choice,uint16_t small[THUMB_W*THUMB_H])
{
    int fd=stock_open(choice);
    if(fd<0)return false;
    uint16_t line[SCR_W];
    bool valid=true;
    for(int y=0;y<THUMB_H && valid;y++) {
        off_t offset=(off_t)(y*WALLPAPER_HEIGHT/THUMB_H)*sizeof line;
        valid=lseek(fd,offset,SEEK_SET)==offset && read_all(fd,line,sizeof line);
        if(valid)for(int x=0;x<THUMB_W;x++)small[y*THUMB_W+x]=line[x*SCR_W/THUMB_W];
    }
    close(fd);
    return valid;
}

static void personal_thumbnail(uint16_t small[THUMB_W*THUMB_H])
{
    for(int y=0;y<THUMB_H;y++)for(int x=0;x<THUMB_W;x++) {
        const uint8_t *p=pixels+((y*WALLPAPER_HEIGHT/THUMB_H)*SCR_W+x*SCR_W/THUMB_W)*4;
        small[y*THUMB_W+x]=(uint16_t)((p[2]>>3)<<11 | (p[1]>>2)<<5 | p[0]>>3);
    }
}

static void show_wallpaper(unsigned choice,unsigned char *photo,bool valid)
{
    uint32_t color=presets[choice==PHOTO?0:choice].color;
    page_backdrop(home,color,NULL);
    if (pixels) lv_image_cache_drop(&backdrop);
    free(pixels);
    pixels=photo;
    selected=choice;
    record_valid=valid;
    if (photo) {
        bool user=choice==PHOTO;
        backdrop=(lv_image_dsc_t){
            .header={.magic=LV_IMAGE_HEADER_MAGIC,.cf=user?LV_COLOR_FORMAT_XRGB8888:LV_COLOR_FORMAT_RGB565,
                .w=SCR_W,.h=WALLPAPER_HEIGHT,.stride=SCR_W*(user?4:2)},
            .data_size=user?WALLPAPER_BYTES:STOCK_BYTES,.data=photo
        };
        page_backdrop(home,color,&backdrop);
    }
}

static bool reload_wallpaper(void)
{
    unsigned choice=0;
    unsigned char *photo=NULL;
    bool valid=true;
    const char *path=state_path();
    if (path) {
        int fd=open(path,O_RDONLY|O_CLOEXEC|O_NONBLOCK|O_NOFOLLOW);
        if (fd>=0) {
            struct stat info;
            valid=false;
            if (!fstat(fd,&info) && S_ISREG(info.st_mode)) {
                if (info.st_size==2) {
                    char index[2];
                    if (read_all(fd,index,sizeof index) && index[0]>='0' &&
                        index[0]<'0'+PRESETS && index[1]=='\n') {
                        choice=(unsigned)(index[0]-'0');
                        valid=true;
                    }
                } else if (info.st_size==WALLPAPER_BYTES) {
                    photo=malloc(WALLPAPER_BYTES);
                    if (photo && read_all(fd,photo,WALLPAPER_BYTES)) {choice=PHOTO;valid=true;}
                    else {free(photo);photo=NULL;}
                }
            }
            close(fd);
        } else if (errno!=ENOENT) valid=false;
    }
    if (choice<PRESETS && presets[choice].asset) {
        photo=stock_wallpaper(choice);
        if (!photo) {choice=0;valid=false;}
    }
    show_wallpaper(choice,photo,valid);
    return valid;
}

void wallpaper_attach(page_t *page)
{
    home=page->root;
    reload_wallpaper();
}

static void progress_destroyed(page_t *page)
{
    if (progress==page) progress=NULL;
}

static void progress_shown(page_t *page)
{
    if (progress==page && !installing) page_pop();
}

static void photo_done(int status,const char *output,void *user)
{
    (void)output;(void)user;
    installing=false;
    bool saved=(status==0 || status==3) && reload_wallpaper() && selected==PHOTO;
    page_t *page=progress;
    page_busy(page,NULL,NULL);
    if (page && page_top()==page) page_pop();
    if (!saved) {shell_toast_outcome("Wallpaper unavailable");return;}
    shell_toast_outcome(status==3?"Settings sync failed":"Wallpaper set");
}

void wallpaper_photo(void *path)
{
    if (installing) {shell_toast("In progress");return;}
    page_t *page=page_push("Wallpaper");
    if (!page) return;
    progress=page;
    page->on_destroy=progress_destroyed;
    page->on_show=progress_shown;
    installing=true;
    page_busy(page,"Setting wallpaper...",NULL);
    const char *argv[]={"flip-media","wallpaper",path,NULL};
    job_run_argv(argv,photo_done,NULL,true);
}

static void picked(const char *path,void *user)
{
    (void)user;
    wallpaper_photo((void *)path);
}

static void choices(page_t *page);
static void preset_clicked(lv_event_t *event)
{
    page_t *page=page_top();
    unsigned choice=(unsigned)(uintptr_t)lv_event_get_user_data(event);
    const char *path=state_path();
    if (!path || installing) {shell_toast("Unavailable");return;}
    if (choice==selected && record_valid) return;
    unsigned char *photo=presets[choice].asset?stock_wallpaper(choice):NULL;
    if (presets[choice].asset && !photo) {shell_toast("Wallpaper unavailable");return;}
    char record[]={(char)('0'+choice),'\n',0};
    if (!plat_write_file(path,record)) {free(photo);return;}
    show_wallpaper(choice,photo,true);
    choices(page);
    lv_obj_t *focus=lv_group_get_obj_by_index(page->group,choice);
    if (focus) lv_group_focus_obj(focus);
}

static void choose_photo(lv_event_t *event)
{
    (void)event;
    media_pick("images",picked,NULL);
}

static void choices(page_t *page)
{
    page->ctx=(void *)(uintptr_t)(selected+1);
    lv_obj_clean(page->root);
    lv_obj_t *list=page_list(page);
    uint16_t thumb[THUMB_W*THUMB_H];
    for (unsigned i=0;i<PRESETS;i++) {
        lv_obj_t *row=list_item(page,list,i==selected?LV_SYMBOL_OK:"",presets[i].name,preset_clicked,(void *)(uintptr_t)i);
        bool ready=presets[i].asset && stock_thumbnail(i,thumb);
        page_row_thumbnail(row,THUMB_W,THUMB_H,presets[i].color,ready?thumb:NULL);
    }
    lv_obj_t *photo=list_item(page,list,selected==PHOTO?LV_SYMBOL_OK:LV_SYMBOL_IMAGE,
        selected==PHOTO?"Change photo":"Choose photo",choose_photo,NULL);
    if (selected==PHOTO && pixels) {
        personal_thumbnail(thumb);
        page_row_thumbnail(photo,THUMB_W,THUMB_H,presets[0].color,thumb);
    }
    page_set_softkeys(page,"","Select","Back");
}

static void choices_shown(page_t *page)
{
    if ((uintptr_t)page->ctx==selected+1) return;
    choices(page);
    lv_obj_t *focus=lv_group_get_obj_by_index(page->group,selected);
    if (focus) lv_group_focus_obj(focus);
}

void wallpaper_open(lv_event_t *event)
{
    (void)event;
    page_t *page=page_push("Wallpaper");
    if (!page) return;
    choices(page);
    lv_obj_t *focus=lv_group_get_obj_by_index(page->group,selected);
    if(focus)lv_group_focus_obj(focus);
    page->on_show=choices_shown;
}
