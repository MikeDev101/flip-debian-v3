/* Stock-style three-column photo grid; bounded, lazy thumbnail batches. */
#define _GNU_SOURCE
#include "flipui.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/inotify.h>
#include <sys/stat.h>
#include <unistd.h>

#define GALLERY_COUNT 48u
#define THUMB_SIDE 70u
#define CELL_SIDE 74
#define ROW_STEP 77
struct gallery;
struct gallery_item {
    struct gallery *owner;unsigned index,state;bool folder;
    char *path,*name;unsigned char *pixels;
    lv_obj_t *tile,*picture;lv_image_dsc_t image;
};
struct gallery {
    page_t *page;lv_obj_t *grid,*caption;
    unsigned refs,count,selected,top,offset,requested,total,anchor;size_t parsed;
    bool loading,busy,paused,switching,more,dirty,favourites;   /* favourites: the favourites view, not a folder */
    bool selecting;struct page_picks picks;    /* stock Gallery Select: photos ticked by path, across pages and reloads */
    char directory[512],root[512],preserve[512],token[33],cache[640];
    struct gallery_item items[GALLERY_COUNT];
    int watch;lv_timer_t *refresh;
    int way;                    /* the next pictures: 1 a deeper folder, -1 the one above, 0 the same */
};
static struct gallery *active_gallery;
static void load(struct gallery *g);
static void thumbnails_start(struct gallery *g);
static void gallery_options(void *user);
static void select_softkeys(struct gallery *g);
static const struct page_row_keys photo_keys={.options=gallery_options};   /* a folder tile has no Options */

static void release(struct gallery *g) {if(!--g->refs){media_cache_clean(g->cache,true);free(g);}}
static void clear_items(struct gallery *g)
{
    for(unsigned i=0;i<g->count;i++)if(g->items[i].picture)lv_image_set_src(g->items[i].picture,NULL);
    lv_obj_clean(g->grid);
    for(unsigned i=0;i<g->count;i++) {
        struct gallery_item *item=&g->items[i];lv_image_cache_drop(&item->image);
        free(item->pixels);free(item->path);free(item->name);
    }
    memset(g->items,0,sizeof g->items);g->count=0;
}
static void selection(struct gallery *g,unsigned index)
{
    if(index>=g->count)return;
    g->selected=index;unsigned row=index/3;
    if(row<g->top)g->top=row;else if(row>=g->top+3)g->top=row-2;
    lv_obj_scroll_to_y(g->grid,(int)g->top*ROW_STEP,LV_ANIM_OFF);   /* whole rows, at once: see direction_step */
    char display[256],caption[300];media_display_name(g->items[index].name,display,sizeof display);
    char *date=strchr(display,'\n');
    snprintf(caption,sizeof caption,"%s  %u/%u",date?date+1:display,g->offset+index+1,g->total?g->total:g->offset+g->count);
    if(g->more && !g->total)strncat(caption,"+",sizeof caption-strlen(caption)-1);
    lv_label_set_text(g->caption,caption);
    if(!g->loading)thumbnails_start(g);
}
static void focused(lv_event_t *event)
{
    struct gallery_item *item=lv_event_get_user_data(event);struct gallery *g=item->owner;
    if(g->page && !g->switching){selection(g,item->index);if(g->selecting)select_softkeys(g);}
}
static void select_softkeys(struct gallery *g)
{
    const struct gallery_item *item=g->count && g->selected<g->count ? &g->items[g->selected] : NULL;
    page_set_softkeys(g->page,"Options",!item || item->folder ? "" : page_is_selected(item->tile) ? "Deselect" : "Select","Back");
}
static void open_selected(page_t *page)
{
    struct gallery *g=page->ctx;if(g->loading || !g->count)return;
    struct gallery_item *item=&g->items[g->selected];
    if(item->folder) {
        if(strlen(item->path)>=sizeof g->directory){shell_toast("Folder unavailable");return;}
        snprintf(g->directory,sizeof g->directory,"%s",item->path);g->offset=g->requested=g->top=0;g->preserve[0]=0;g->way=1;load(g);
    } else if(g->favourites) media_view_collection(item->path,"Photo","favourites");
    else media_view_gallery(item->path);
}
static void clicked(lv_event_t *event) {struct gallery_item *item=lv_event_get_user_data(event);item->owner->selected=item->index;open_selected(item->owner->page);}
static bool load_pixels(struct gallery *g,struct gallery_item *item,const char *path)
{
    item->pixels=media_thumb_read(g->cache,path,THUMB_SIDE,&item->image);
    if(!item->pixels)return false;
    page_grid_picture(item->picture,&item->image);return true;
}
static void thumbnail_progress(int status,const char *output,void *user)
{
    (void)status;struct gallery *g=user;if(!g->page || g->switching)return;
    size_t length=strlen(output);if(g->parsed>length)return;
    const char *cursor=output+g->parsed,*end;
    while((end=strchr(cursor,'\n'))) {
        char *row=strndup(cursor,(size_t)(end-cursor));cursor=end+1;g->parsed=(size_t)(cursor-output);
        char *fields[6];if(!row)continue;
        if(page_fields(row,fields,false))for(unsigned i=0;i<g->count;i++) {
            struct gallery_item *item=&g->items[i];
            if(item->state==1 && !strcmp(item->path,fields[0])) {item->state=!strcmp(fields[2],"0") && load_pixels(g,item,fields[1])?2:3;break;}
        }
        free(row);
    }
}
static void thumbnail_done(int status,const char *output,void *user)
{
    struct gallery *g=user;
    if(g->page && !g->switching)thumbnail_progress(status,output,g);
    g->busy=false;
    for(unsigned i=0;i<g->count;i++)if(g->items[i].state==1)g->items[i].state=(status==130 || g->paused || g->switching)?0:3;
    if(g->page && !g->paused && !g->switching)thumbnails_start(g);
    release(g);
}
static void thumbnails_start(struct gallery *g)
{
    if(!g->page || g->paused || g->switching || g->loading || g->busy)return;
    const char *argv[16]={"flip-media","thumbnails",g->token};unsigned count=3;
    unsigned first=g->top*3,last=first+12;if(last>g->count)last=g->count;
    for(unsigned i=first;i<last;i++)if(!g->items[i].folder && !g->items[i].state){g->items[i].state=1;argv[count++]=g->items[i].path;}
    if(count==3)return;
    argv[count]=NULL;g->busy=true;g->parsed=0;g->refs++;
    job_run_argv_progress(argv,thumbnail_done,thumbnail_progress,g,true);
}
static void refresh_due(lv_timer_t *timer)
{
    struct gallery *g=lv_timer_get_user_data(timer);g->refresh=NULL;
    if(g->page && !g->paused){g->dirty=false;if(g->count)snprintf(g->preserve,sizeof g->preserve,"%s",g->items[g->selected].path);load(g);}
}
static void directory_changed(int fd,short events,void *user)
{
    (void)events;struct gallery *g=user;union {char bytes[4096];struct inotify_event align;} buffer;ssize_t n;bool changed=false;
    while((n=read(fd,buffer.bytes,sizeof buffer.bytes))>0)for(size_t i=0;i<(size_t)n;) {
        struct inotify_event *event=(void*)(buffer.bytes+i);
        if(!event->len || event->name[0]!='.')changed=true;
        i+=sizeof *event+event->len;
    }
    if(!changed)return;
    g->dirty=true;
    if(!g->paused && !g->refresh)timer_once(&g->refresh,150,refresh_due,g);
}
static void watch_directory(struct gallery *g)
{
    if(g->watch>=0){plat_unwatch_fd(g->watch);close(g->watch);g->watch=-1;}
    int fd=inotify_init1(IN_NONBLOCK|IN_CLOEXEC);if(fd<0)return;
    if(inotify_add_watch(fd,g->directory,IN_CREATE|IN_DELETE|IN_MOVED_TO|IN_MOVED_FROM|IN_CLOSE_WRITE|IN_ATTRIB|IN_DELETE_SELF|IN_MOVE_SELF)<0 ||
       !plat_watch_fd(fd,directory_changed,g)){close(fd);return;}g->watch=fd;
}
static void list_done(int status,const char *output,void *user)
{
    struct gallery *g=user;if(!g->page){release(g);return;}
    if(status==130){g->loading=false;g->switching=false;g->dirty=true;page_set_pending(g->page,false);release(g);return;}
    page_way_shown(g->grid,&g->way);clear_items(g);g->more=false;g->total=0;
    while(!status && *output && g->count<GALLERY_COUNT) {
        const char *end=strchr(output,'\n');if(!end)break;
        char *row=strndup(output,(size_t)(end-output));output=end+1;char *fields[6];
        if(!row)break;
        if(!page_fields(row,fields,false)){free(row);continue;}
        if(!strcmp(fields[1],"meta")){
            g->more=!strcmp(fields[2],"1");char *end;unsigned long total=strtoul(fields[4],&end,10);
            if(!*end && total<=1000000)g->total=(unsigned)total;
            free(row);continue;
        }
        if(strcmp(fields[1],"directory") && strncmp(fields[1],"image/",6)){free(row);continue;}
        struct gallery_item *item=&g->items[g->count];item->path=strdup(fields[0]);item->name=strdup(fields[3]);
        item->owner=g;item->index=g->count;item->folder=!strcmp(fields[1],"directory");free(row);
        if(!item->path || !item->name){free(item->path);free(item->name);memset(item,0,sizeof *item);break;}
        g->count++;
        item->tile=page_grid_tile(g->page,g->grid,CELL_SIDE,item->folder?LV_SYMBOL_DIRECTORY:LV_SYMBOL_IMAGE,NULL,&item->picture);
        lv_obj_remove_flag(item->tile,LV_OBJ_FLAG_SCROLL_ON_FOCUS|LV_OBJ_FLAG_SCROLLABLE);   /* the grid scrolls by whole rows */
        lv_obj_add_event_cb(item->tile,focused,LV_EVENT_FOCUSED,item);lv_obj_add_event_cb(item->tile,clicked,LV_EVENT_CLICKED,item);
        if(!item->folder)page_row_keys(item->tile,&photo_keys,item);else page_select_exclude(item->tile);
        if(g->selecting && !item->folder && page_picks_has(&g->picks,item->path))page_select_toggle(item->tile);
    }
    g->loading=false;g->switching=false;page_set_pending(g->page,false);watch_directory(g);
    if(g->count) {
        unsigned target=g->requested<g->count?g->requested:g->count-1;bool preserved=false;
        for(unsigned i=0;i<g->count;i++)if(g->preserve[0] && !strcmp(g->preserve,g->items[i].path)){target=i;preserved=true;break;}
        g->preserve[0]=0;g->top=preserved && target/3>g->anchor?target/3-g->anchor:0;
        unsigned max_top=(g->count+2)/3>3?(g->count+2)/3-3:0;if(g->top>max_top)g->top=max_top;
        lv_obj_update_layout(g->grid);lv_group_focus_obj(g->items[target].tile);selection(g,target);
    } else {
        page_empty(g->grid,status?"Photos unavailable":g->favourites?"No favourites":"No photos");
        lv_label_set_text(g->caption,"");
    }
    if(g->selecting)select_softkeys(g);else page_set_softkeys(g->page,"",g->count?"Open":"","Back");
    release(g);
}
static void load(struct gallery *g)
{
    g->anchor=g->selected/3>=g->top?g->selected/3-g->top:0;
    g->switching=true;job_cancel_user(g);g->switching=true;g->loading=true;g->dirty=false;page_set_pending(g->page,true);
    char offset[24];snprintf(offset,sizeof offset,"%u",g->offset);
    const char *folder[]={"flip-media","list","images",g->directory,offset,"--newest","--limit","48",NULL};
    const char *favourites[]={"flip-media","favourites",offset,"--limit","48",NULL};
    snprintf(g->page->title,sizeof g->page->title,"%s",g->favourites?"Favourites":"Gallery");page_refresh_softkeys();
    g->refs++;job_run_argv(g->favourites?favourites:folder,list_done,g,true);
}
static void hidden(page_t *page)
{
    struct gallery *g=page->ctx;g->paused=true;
    if(g->refresh){lv_timer_delete(g->refresh);g->refresh=NULL;}
    job_cancel_user(g);
}
static void shown(page_t *page)
{
    struct gallery *g=page->ctx;g->paused=false;
    if(g->dirty){if(g->count)snprintf(g->preserve,sizeof g->preserve,"%s",g->items[g->selected].path);load(g);}
    else thumbnails_start(g);
}
static void destroyed(page_t *page)
{
    struct gallery *g=page->ctx;g->page=NULL;g->paused=g->switching=true;if(active_gallery==g)active_gallery=NULL;
    if(g->watch>=0){plat_unwatch_fd(g->watch);close(g->watch);}
    if(g->refresh)lv_timer_delete(g->refresh);
    job_cancel_user(g);clear_items(g);release(g);
}
void gallery_lid(bool closed)
{
    struct gallery *g=active_gallery;if(!g || !g->page)return;
    if(closed)hidden(g->page);else if(page_top()==g->page)shown(g->page);
}
/* Options of a photo tile (a folder tile has none): the shared menu and the shared file actions. */
static void gallery_share(void *user) { apps_share_file(user); }
static void gallery_details(void *user) { file_details(user); }
static void gallery_delete(void *user)
{
    /* The dialog names the photo by its file name, as Files and Details do: a date is not what is deleted. */
    if(active_gallery)active_gallery->requested=active_gallery->selected;
    file_delete(user,"Delete photo?",NULL);
}
/* View favourites / View all photos (stock timeline menu): the same grid over the favourites, or back to the folder. */
static void gallery_view(bool favourites)
{
    struct gallery *g=active_gallery;if(!g || !g->page || g->favourites==favourites)return;
    g->favourites=favourites;g->way=favourites?1:-1;g->offset=g->requested=g->top=g->selected=0;g->preserve[0]=0;load(g);
}
static void gallery_view_favourites(void *user) {(void)user;gallery_view(true);}
static void gallery_view_all(void *user) {(void)user;gallery_view(false);}
void gallery_favourites_changed(void)
{
    struct gallery *g=active_gallery;if(!g || !g->page || !g->favourites)return;
    if(page_top()==g->page){g->requested=g->selected;load(g);}else g->dirty=true;   /* a removed one leaves the view */
}
/* ---- Select (stock Gallery multi-select) on the shared multi-select: photos only, kept by path across pages ---- */
static void select_end(struct gallery *g)
{
    g->selecting=false;g->picks.n=0;g->page->on_left=NULL;
    page_select_mode(g->grid,false,"");
    page_set_softkeys(g->page,"",g->count?"Open":"","Back");
}
static void select_deleted(void)
{
    struct gallery *g=active_gallery;if(!g || !g->page)return;
    select_end(g);g->requested=g->selected;load(g);
}
/* The ticked photos' paths (at most PAGE_PICKS); none is said. */
static unsigned selected_paths(const char **paths)
{
    struct gallery *g=active_gallery;if(!g || !g->page)return 0;
    for(unsigned i=0;i<g->picks.n;i++)paths[i]=g->picks.id[i];
    if(!g->picks.n)shell_toast("No photo selected");
    return g->picks.n;
}
static void select_delete(void *user) {(void)user;file_selection_delete(selected_paths,"Delete photos?","photo","photos",select_deleted);}
/* Select all: every photo of the folder (or every favourite), not only the page shown: flip-media paths lists
 * them, newest first, up to what a selection holds; more than that is said. Deselect all empties the selection. */
static void select_share(void *user) {(void)user;file_selection_share(selected_paths);}
static void select_all_listed(int status,const char *output,void *user)
{
    struct gallery *g=user;if(!g->page){release(g);return;}
    page_set_pending(g->page,false);
    if(status==130 || !g->selecting){release(g);return;}
    bool more=false,kept=true;
    while(!status && *output) {
        const char *end=strchr(output,'\n');if(!end)break;
        char *row=strndup(output,(size_t)(end-output)),*fields[6];output=end+1;
        if(row && page_fields(row,fields,false)) {
            if(!strcmp(fields[1],"meta"))more=!strcmp(fields[2],"1");
            else if(!strncmp(fields[1],"image/",6) && !page_picks_set(&g->picks,fields[0],true))kept=false;
        }
        free(row);
    }
    if(status)shell_toast("Photos unavailable");
    else if(more || !kept)shell_toast("Selection full");
    for(unsigned i=0;i<g->count;i++)
        if(!g->items[i].folder && page_picks_has(&g->picks,g->items[i].path) && !page_is_selected(g->items[i].tile))
            page_select_toggle(g->items[i].tile);
    select_softkeys(g);release(g);
}
static void select_all(void *user)
{
    (void)user;struct gallery *g=active_gallery;if(!g || !g->page || g->loading)return;
    if(!page_select_any_unselected(g->grid)) {             /* Deselect all: the whole selection, other pages too */
        g->picks.n=0;page_select_all(g->grid,false);select_softkeys(g);return;
    }
    char limit[8];snprintf(limit,sizeof limit,"%u",(unsigned)PAGE_PICKS);
    const char *folder[]={"flip-media","paths","--limit",limit,g->directory,NULL};
    const char *favourites[]={"flip-media","paths","--favourites","--limit",limit,NULL};
    page_set_pending(g->page,true);g->refs++;
    job_run_argv(g->favourites?favourites:folder,select_all_listed,g,true);
}
static void select_options(page_t *page)
{
    static const struct page_option share={LV_SYMBOL_UPLOAD,"Share",select_share};
    struct gallery *g=page->ctx;page_select_options(g->grid,select_all,&share,select_delete,NULL);
}
static void gallery_select(void *user)
{
    (void)user;struct gallery *g=active_gallery;if(!g || !g->page)return;
    g->selecting=true;g->picks.n=0;g->page->on_left=select_options;   /* the mode's Options from a folder too */
    page_select_mode(g->grid,true,"");select_softkeys(g);
}
static void gallery_options(void *user)
{
    const struct gallery_item *item=user;struct gallery *g=item->owner;
    if(g->selecting){select_options(g->page);return;}
    const struct page_option items[]={{LV_SYMBOL_UPLOAD,"Share",gallery_share},{LV_SYMBOL_LIST,"Details",gallery_details},
        {LV_SYMBOL_IMAGE,"Set wallpaper",wallpaper_photo},{LV_SYMBOL_IMAGE,"Set as contact photo",contacts_photo_choose},
        media_favourite_option(item->path),
        g->favourites?(struct page_option){LV_SYMBOL_EYE_OPEN,"View all photos",gallery_view_all}:
                      (struct page_option){LV_SYMBOL_EYE_OPEN,"View favourites",gallery_view_favourites},
        {LV_SYMBOL_OK,"Select",gallery_select},{LV_SYMBOL_TRASH,"Delete",gallery_delete}};
    page_options_file(items,sizeof items/sizeof items[0],item->path);
}
static bool key(page_t *page,int code)
{
    struct gallery *g=page->ctx;
    if(g->selecting && (code==K_BACK || code==K_SOFT_RIGHT)){select_end(g);return true;}
    if(g->selecting && code==K_OK) {
        if(!g->loading && g->selected<g->count && !g->items[g->selected].folder)
            page_pick_toggle(&g->picks,g->items[g->selected].tile,g->items[g->selected].path);
        select_softkeys(g);return true;
    }
    if(code==K_BACK || code==K_SOFT_RIGHT) {
        if(g->favourites){gallery_view(false);return true;}            /* Back from the favourites: all photos */
        if(!strcmp(g->directory,g->root))return false;
        snprintf(g->preserve,sizeof g->preserve,"%s",g->directory);char *slash=strrchr(g->directory,'/');if(slash)*slash=0;
        g->offset=g->requested=0;g->way=-1;load(g);return true;
    }
    if(code==K_OK){open_selected(page);return true;}
    if(code!=K_UP && code!=K_DOWN && code!=K_LEFT && code!=K_RIGHT)return false;
    if(g->loading || !g->count)return true;
    unsigned index=g->selected,target=index;
    if(code==K_LEFT && index%3)target--;
    if(code==K_RIGHT && index%3<2 && index+1<g->count)target++;
    if(code==K_UP) {
        if(index>=3)target-=3;
        else if(g->offset){g->offset-=GALLERY_COUNT;g->requested=GALLERY_COUNT-3+index;g->preserve[0]=0;load(g);return true;}
    }
    if(code==K_DOWN) {
        if(index/3<(g->count-1)/3){target=index+3;if(target>=g->count)target=g->count-1;}
        else if(g->more){g->offset+=GALLERY_COUNT;g->requested=index%3;g->preserve[0]=0;load(g);return true;}
    }
    if(target!=index){lv_group_focus_obj(g->items[target].tile);selection(g,target);}return true;
}
void gallery_open(void)
{
    if(active_gallery && active_gallery->page){page_reveal(active_gallery->page);shown(active_gallery->page);return;}
    struct gallery *g=calloc(1,sizeof *g);if(!g){shell_toast("Memory unavailable");return;}g->refs=1;g->watch=-1;
    const char *root=getenv("FLIP_CAMERA_PHOTO_DIR");
    if(!root)root="/var/lib/flip/media/DCIM/Camera";
    if(strlen(root)>=sizeof g->directory || !media_cache_open(g->token,g->cache,sizeof g->cache)){free(g);return;}
    snprintf(g->directory,sizeof g->directory,"%s",root);snprintf(g->root,sizeof g->root,"%s",root);
    g->page=page_push("Gallery");if(!g->page){free(g);return;}active_gallery=g;g->page->ctx=g;
    g->page->on_key=key;g->page->on_hide=hidden;g->page->on_show=shown;g->page->on_destroy=destroyed;
    page_flush(g->page);
    page_picture_surface(g->page,true);
    lv_obj_remove_flag(g->page->root,LV_OBJ_FLAG_SCROLLABLE);
    g->grid=page_grid(g->page,234,3);
    g->caption=page_label(g->page->root,"",&lv_font_montserrat_12);lv_obj_set_height(g->caption,16);
    lv_label_set_long_mode(g->caption,LV_LABEL_LONG_DOT);
    page_text_role(g->caption,PAGE_TEXT_CENTRED|PAGE_TEXT_MUTED|PAGE_TEXT_ON_BLACK);
    page_set_softkeys(g->page,"","","Back");load(g);
}
