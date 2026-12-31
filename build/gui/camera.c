/* Keypad Camera: native IPC frames, exclusive shutter and bounded lifecycle.
 * A shutter that was sent is finished whatever happens to the page (Back, End, lid, call, destruction): the
 * route to the owner stays open, nothing new is started over it, and its outcome is shown exactly once.
 * Two places to look at it, one session each: the Camera page, and with the lid closed the outer display
 * (camera_outer_*), which has a small view and no menu. */
#define _GNU_SOURCE
#include "../tools/flip-ui-hook.h"
#include "flipui.h"
#include "../tools/flip-camera-protocol.h"
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <unistd.h>

#ifndef CAMERA_OWNER
#define CAMERA_OWNER "/usr/local/sbin/flip-camera"
#endif
#ifndef CAMERA_FINISH_MS
#define CAMERA_FINISH_MS 12000   /* the owner settles a shot within 10 s; this only covers an owner that cannot */
#endif
#ifndef CAMERA_BLINK_MS
#define CAMERA_BLINK_MS 120      /* the view goes dark at the key press: the one sign that needs no reading */
#endif
#ifndef CAMERA_IDLE_MS
#define CAMERA_IDLE_MS 120000    /* without a key press the camera is released and the previous page returns */
#endif
#ifndef CAMERA_OUTER_MS
#define CAMERA_OUTER_MS 30000    /* the same on the outer display, where a bump may have opened it */
#endif
#define CAMERA_SAID_MS 1500      /* "Saved" over the outer view */
#define OUTER_VIEW_H 128u
#define OUTER_VIEW_W (OUTER_VIEW_H*3/4)
struct camera {
    struct camera *next;page_t *page;int fd,memory,pid;
    bool outer;lv_obj_t *stage;       /* what it is drawn in: the page's root, or the outer display's view; NULL: gone */
    bool ready,saving,finishing,wanted,closing,open_gallery;unsigned shot;
    bool carried,leave;               /* its page: goes on on the outer display; was put away there, so it closes when it is next in front */
    lv_timer_t *finish,*idle,*blink,*said;
    char last[256];                   /* the photo this session saved last: one key away */
    void *shared;uint8_t *pixels;lv_image_dsc_t image;
    lv_obj_t *picture,*spinner,*error;
};
static struct camera *cameras;
static void start(struct camera *c);
static void start_waiting(void);
static struct camera *camera_outer(void);
/* It is in front, on a display that is lit for it. */
static bool seen(const struct camera *c) {return c->stage && (c->outer?plat_lid_closed():page_top()==c->page && !plat_lid_closed());}
static void cancel(lv_timer_t **timer) {if(*timer){lv_timer_delete(*timer);*timer=NULL;}}
static void free_camera(struct camera *c)
{
    struct camera **link=&cameras;while(*link && *link!=c)link=&(*link)->next;
    if(*link)*link=c->next;
    cancel(&c->finish);cancel(&c->idle);cancel(&c->blink);cancel(&c->said);
    free(c->pixels);free(c);
}
/* The outcome of a shot: said once, and only where it can be seen (an open lid). */
enum {SHOT_SAVED=1,SHOT_FAILED,SHOT_UNKNOWN,SHOT_FULL};
static int unseen;
static const char *shot_text(int shot) {return shot==SHOT_SAVED?"Saved":shot==SHOT_FAILED?"Photo not saved":shot==SHOT_FULL?"Storage full":"Photo not confirmed";}
static void present(void)
{
    if(!unseen || plat_lid_closed())return;
    int shot=unseen;unseen=0;
    shell_toast_outcome(shot_text(shot));
}
static int shot_of(int status)
{
    /* The owner reports a shot whose producer ended or never answered with these two: the photo may exist. */
    return !status?SHOT_SAVED:status==ETIMEDOUT || status==ECHILD || status==EINPROGRESS?SHOT_UNKNOWN:status==ENOSPC?SHOT_FULL:SHOT_FAILED;
}
static void announce(int status) {unseen=shot_of(status);present();}
static void said_over(lv_timer_t *timer) {struct camera *c=lv_timer_get_user_data(timer);c->said=NULL;if(c->stage)outer_view_say("");}
static void outcome(struct camera *c,int status)
{
    if(!c->saving)return;
    c->saving=false;
    if(!c->outer || !c->stage){announce(status);return;}
    outer_view_say(shot_text(shot_of(status)));timer_once(&c->said,CAMERA_SAID_MS,said_over,c);
}
/* "Camera unavailable", or no longer. */
static void failed(struct camera *c,bool now)
{
    if(c->outer){if(now){cancel(&c->said);outer_view_say("Camera unavailable");}return;}
    if(now)lv_obj_remove_flag(c->error,LV_OBJ_FLAG_HIDDEN);else lv_obj_add_flag(c->error,LV_OBJ_FLAG_HIDDEN);
}
/* A shot that outlived an earlier GUI left its outcome with the owner: shown once by the next one. */
void camera_recover(void);
void camera_recover(void)
{
    const char *path=getenv("FLIPUI_CAMERA_RESULT");if(!path)path="/run/flip-camera.result";
    int fd=open(path,O_RDONLY|O_NOFOLLOW|O_NONBLOCK|O_CLOEXEC);if(fd<0)return;
    char text[16]={0},*end=text;ssize_t size=read(fd,text,sizeof text-1);close(fd);
    if(unlink(path))return;                            /* it must not be shown again by the GUI after this one */
    long status=size>0?strtol(text,&end,10):0;
    if(size>0 && end!=text && *end=='\n' && status>=0 && status<4096)announce((int)status);
}
static void softkeys(struct camera *c)
{
    if(c->page)page_set_softkeys(c->page,"Gallery",c->saving?"":c->ready?"Capture":c->wanted?"":"Retry","Back");
}
static void release(struct camera *c)
{
    cancel(&c->finish);cancel(&c->idle);cancel(&c->blink);c->finishing=false;
    outcome(c,ECHILD);                                 /* still unsettled here: nobody is left to tell us */
    if(c->stage)page_loading_active(c->spinner,false);
    c->ready=false;c->open_gallery=false;c->closing=c->pid>0;
    if(c->fd>=0) {
        struct fcam_message message={.magic=FCAM_MAGIC,.type=FCAM_CLOSE};
        ssize_t n=send(c->fd,&message,sizeof message,MSG_NOSIGNAL|MSG_DONTWAIT);(void)n;
        plat_unwatch_fd(c->fd);close(c->fd);c->fd=-1;
    }
    if(c->shared && c->shared!=MAP_FAILED){munmap(c->shared,FCAM_BYTES);c->shared=NULL;}
    if(c->memory>=0){close(c->memory);c->memory=-1;}
    softkeys(c);
}
static void finish_expired(lv_timer_t *timer)
{
    struct camera *c=lv_timer_get_user_data(timer);c->finish=NULL;   /* one-shot: LVGL deletes it after this */
    outcome(c,ETIMEDOUT);release(c);
}
/* The page is going away or covered. A shot in progress is finished first: preview stops, the route stays. */
static void stop(struct camera *c)
{
    cancel(&c->idle);cancel(&c->blink);
    if(!c->saving || c->fd<0){release(c);return;}
    if(c->stage)page_loading_active(c->spinner,false);
    c->ready=false;c->open_gallery=false;
    if(!c->finishing) {
        c->finishing=true;
        if(!timer_once(&c->finish,CAMERA_FINISH_MS,finish_expired,c)){outcome(c,ETIMEDOUT);release(c);return;}
    }
    softkeys(c);
}
static void blink_expired(lv_timer_t *timer)
{
    struct camera *c=lv_timer_get_user_data(timer);c->blink=NULL;
    if(c->stage && c->saving && !c->finishing)lv_obj_remove_flag(c->picture,LV_OBJ_FLAG_HIDDEN);   /* the captured view, held */
}
static void idle_expired(lv_timer_t *timer);
static void outer_put_away(struct camera *c);
static void idle_arm(struct camera *c,unsigned wait)
{
    timer_once(&c->idle,wait,idle_expired,c);
}
static void idle_expired(lv_timer_t *timer)
{
    struct camera *c=lv_timer_get_user_data(timer);c->idle=NULL;
    if(c->saving){idle_arm(c,1000);return;}            /* the save completes first */
    if(c->outer)outer_put_away(c);
    else if(c->page && page_top()==c->page)page_pop();  /* releases the camera through the page's own ending */
}
static void unavailable(struct camera *c)
{
    c->wanted=false;outcome(c,ECHILD);release(c);
    if(c->stage){page_loading_active(c->spinner,false);lv_obj_add_flag(c->picture,LV_OBJ_FLAG_HIDDEN);failed(c,true);}
    if(c->outer && c->stage)idle_arm(c,2*CAMERA_SAID_MS);         /* read, then the clock again */
}
/* Left: the photo just taken, in the viewer (previous and next from there); the collection before any shot or
 * when that photo is gone. */
static void view(struct camera *c)
{
    if(c->last[0] && access(c->last,R_OK))c->last[0]=0;
    if(c->last[0])media_view_gallery(c->last);else gallery_open();
}
static void camera_events(int fd,short events,void *user);
static void exited(int status,void *user)
{
    struct camera *c=user;c->pid=0;c->closing=false;
    if(c->fd>=0)camera_events(c->fd,0,c);              /* what it said before it ended, before it is judged */
    if(c->fd>=0) {if(c->saving || c->wanted || !WIFEXITED(status) || WEXITSTATUS(status))unavailable(c);else release(c);}
    if(!c->stage)free_camera(c);
    start_waiting();
}
static bool send_command(struct camera *c,unsigned type,unsigned sequence)
{
    struct fcam_message message={.magic=FCAM_MAGIC,.type=type,.sequence=sequence,.status=type==FCAM_SHUTTER && c->outer?FCAM_TURNED:0};
    return c->fd>=0 && send(c->fd,&message,sizeof message,MSG_NOSIGNAL|MSG_DONTWAIT)==sizeof message;
}
/* The frame as the outer display shows it: small; turned over, since a closed lid holds
 * the lens upside down, and mirrored, since the person is in front of it. Both together: top and bottom change places. */
static void outer_frame(uint32_t *to,const uint32_t *source)
{
    for(unsigned y=0;y<OUTER_VIEW_H;y++) {
        const uint32_t *one=source+(OUTER_VIEW_H-1-y)*FCAM_HEIGHT/OUTER_VIEW_H*FCAM_WIDTH,*two=one+FCAM_WIDTH;
        for(unsigned x=0;x<OUTER_VIEW_W;x++) {
            unsigned at=x*FCAM_WIDTH/OUTER_VIEW_W;uint32_t odd=0,even=0;
            const uint32_t four[4]={one[at],one[at+1],two[at],two[at+1]};
            for(unsigned i=0;i<4;i++){even+=four[i]&0xff00ffu;odd+=four[i]>>8&0xffu;}
            to[y*OUTER_VIEW_W+x]=(even>>2&0xff00ffu)|(odd>>2&0xffu)<<8;
        }
    }
}
static void frame_ready(struct camera *c,const void *frame)
{
    if(c->outer)outer_frame((uint32_t *)c->pixels,frame);else memcpy(c->pixels,frame,FCAM_BYTES);
    c->ready=true;page_loading_active(c->spinner,false);failed(c,false);
    lv_obj_remove_flag(c->picture,LV_OBJ_FLAG_HIDDEN);lv_image_set_src(c->picture,&c->image);
    if(!c->outer) {
        lv_obj_update_layout(c->stage);
        int height=lv_obj_get_content_height(c->stage),width=lv_obj_get_content_width(c->stage);
        if(height>width*4/3)height=width*4/3;
        lv_obj_set_size(c->picture,height*3/4,height);lv_image_set_inner_align(c->picture,LV_IMAGE_ALIGN_STRETCH);lv_obj_center(c->picture);
    }
    lv_obj_invalidate(c->picture);softkeys(c);
}
static void camera_events(int fd,short events,void *user)
{
    struct camera *c=user;
    if(!c->finishing && !seen(c)){c->wanted=false;stop(c);if(!c->finishing)return;}
    bool broken=false;
    for(unsigned i=0;i<8;i++) {
        struct fcam_message message;ssize_t n=recv(fd,&message,sizeof message,MSG_DONTWAIT|MSG_TRUNC);
        if(n<0 && (errno==EAGAIN || errno==EWOULDBLOCK))break;
        if(n!=sizeof message || message.magic!=FCAM_MAGIC){unavailable(c);return;}
        if(message.type==FCAM_READY)continue;
        if(message.type==FCAM_FRAME) {
            if(c->finishing)continue;                  /* nobody is looking: no ACK, the producer waits; the shot does not */
            if(!c->saving)frame_ready(c,c->shared);   /* the captured view stays while it is saved */
            /* The other end may already be gone with an outcome still queued behind this frame: read on. */
            if(!send_command(c,FCAM_ACK,message.sequence))broken=true;
        } else if(message.type==FCAM_SAVED && c->saving && message.sequence==c->shot) {
            bool finishing=c->finishing,then_gallery=c->open_gallery;
            if(!message.status && message.path[0]=='/' && memchr(message.path,0,sizeof message.path))memcpy(c->last,message.path,sizeof c->last);
            outcome(c,message.status);
            if(finishing){release(c);return;}
            page_loading_active(c->spinner,false);c->open_gallery=false;softkeys(c);   /* the next frame shows the view again */
            if(then_gallery){view(c);return;}
        } else {unavailable(c);return;}
    }
    if(broken || (events&(POLLERR|POLLHUP|POLLNVAL)))unavailable(c);
}
static void start(struct camera *c)
{
    if(!c->wanted || c->pid || apps_call_in_progress() || !seen(c))return;
    for(struct camera *other=cameras;other;other=other->next)if(other->pid)return;
    failed(c,false);lv_obj_add_flag(c->picture,LV_OBJ_FLAG_HIDDEN);
    page_loading_active(c->spinner,true);softkeys(c);
    const char *fixture=getenv("FLIPUI_CAMERA_FRAME");
    if(fixture) {
        FILE *f=fopen(fixture,"rb");void *frame=malloc(FCAM_BYTES);bool loaded=f && frame && fread(frame,1,FCAM_BYTES,f)==FCAM_BYTES;
        if(f)fclose(f);
        if(loaded)frame_ready(c,frame);else unavailable(c);
        free(frame);return;
    }
    char *const owner[]={"flip-camera","3","4",NULL};
    int pid=plat_owner_start(CAMERA_OWNER,owner,!strcmp(CAMERA_OWNER,"/usr/local/sbin/flip-camera"),FCAM_BYTES,&c->fd,&c->memory,&c->shared);   /* a test's own owner runs itself */
    if(pid<0){unavailable(c);return;}
    c->pid=pid;c->closing=false;
    if(!plat_watch_child(pid,exited,c)) {kill(pid,SIGKILL);waitpid(pid,NULL,0);c->pid=0;unavailable(c);return;}
    if(!plat_watch_fd(c->fd,camera_events,c))unavailable(c);
}
static void start_waiting(void)
{
    for(struct camera *c=cameras;c;c=c->next)if(c->wanted && !c->pid && seen(c)){start(c);return;}
}
static void look(struct camera *c)
{
    c->wanted=true;idle_arm(c,c->outer?CAMERA_OUTER_MS:CAMERA_IDLE_MS);
    if(!c->ready){failed(c,false);page_loading_active(c->spinner,true);softkeys(c);}
    start(c);
}
static void shown(page_t *p) {struct camera *c=p->ctx;present();c->carried=false;if(c->leave)page_pop();else look(c);}
static void hidden(page_t *p) {struct camera *c=p->ctx;c->wanted=false;stop(c);}
static void gone(struct camera *c) {lv_image_set_src(c->picture,NULL);c->page=NULL;c->stage=NULL;c->wanted=false;stop(c);if(!c->pid)free_camera(c);}
static void destroyed(page_t *p) {gone(p->ctx);}
static void gallery(page_t *p) {struct camera *c=p->ctx;if(c->saving)c->open_gallery=true;else view(c);}
static void shoot(struct camera *c)
{
    if(c->saving)return;
    if(!c->ready){if(!c->wanted)look(c);return;}
    if(getenv("FLIPUI_CAMERA_FRAME")){c->saving=true;outcome(c,0);return;}
    c->shot++;if(!c->shot)c->shot++;
    if(!send_command(c,FCAM_SHUTTER,c->shot)){unavailable(c);return;}
    /* At once: the view goes dark for a moment, then holds what was captured under the shared loader until the
     * outcome. Nothing here waits for the camera. */
    c->saving=true;page_loading_active(c->spinner,true);softkeys(c);
    lv_obj_add_flag(c->picture,LV_OBJ_FLAG_HIDDEN);
    if(!timer_once(&c->blink,CAMERA_BLINK_MS,blink_expired,c))lv_obj_remove_flag(c->picture,LV_OBJ_FLAG_HIDDEN);
}
static bool camera_key(page_t *p,int code)
{
    struct camera *c=p->ctx;
    if(c->idle)idle_arm(c,CAMERA_IDLE_MS);             /* any key is the user being there */
    if(code!=K_OK && code!=K_CAMERA)return false;
    shoot(c);return true;
}
static struct camera *camera_new(void)
{
    struct camera *c=calloc(1,sizeof *c);
    if(c && !(c->pixels=malloc(FCAM_BYTES))){free(c);c=NULL;}
    if(!c){shell_toast("Memory unavailable");return NULL;}
    c->fd=c->memory=-1;c->next=cameras;cameras=c;
    return c;
}
/* A picture of frames of W x H, shown SHOWN_W x SHOWN_H, and what stands there until the first one. */
static void camera_dress(struct camera *c,unsigned w,unsigned h,int shown_w,int shown_h)
{
    c->image.header.magic=LV_IMAGE_HEADER_MAGIC;c->image.header.cf=LV_COLOR_FORMAT_XRGB8888;
    c->image.header.w=w;c->image.header.h=h;c->image.header.stride=w*4;
    c->image.data=c->pixels;c->image.data_size=w*h*4;
    c->picture=page_picture(c->stage,shown_w,shown_h,NULL,false);lv_obj_center(c->picture);lv_obj_add_flag(c->picture,LV_OBJ_FLAG_HIDDEN);
    c->spinner=page_loading(c->stage);lv_obj_center(c->spinner);
}
/* ---- on the outer display: the lid is closed, and the side keys are all there is */
static struct camera *camera_outer(void) {for(struct camera *c=cameras;c;c=c->next)if(c->outer && c->stage)return c;return NULL;}
static void outer_close(struct camera *c)
{
    lv_obj_t *stage=c->stage;
    outer_view_say("");gone(c);lv_obj_clean(stage);
    shell_outer_wake();                                /* the clock again, for its own time */
}
/* Put away by the person, or unused for too long: the Camera app it was carried over from goes too (owner, 2026-12-31), at
 * once or, under the lock screen, once it would be seen. A call, an alarm or the lid (outer_close) leaves it. */
static void outer_put_away(struct camera *c)
{
    outer_close(c);
    for(c=cameras;c;c=c->next)if(c->page) {
        if(page_top()==c->page)page_pop();else c->leave=c->carried;
        return;
    }
}
bool camera_outer_open(void) {return camera_outer();}
void camera_outer_toggle(void)
{
    if(camera_outer()){outer_put_away(camera_outer());return;}
    if(!plat_lid_closed() || !plat_outer_display() || apps_call_in_progress() || alerts_foreground())return;
    media_interrupt();
    struct camera *c=camera_new();if(!c)return;
    c->outer=true;c->stage=outer_view();
    if(!c->stage){free_camera(c);return;}
    camera_dress(c,OUTER_VIEW_W,OUTER_VIEW_H,OUTER_VIEW_W,OUTER_VIEW_H);
    look(c);
}
void camera_outer_shoot(void) {struct camera *c=camera_outer();if(!c)return;idle_arm(c,CAMERA_OUTER_MS);shoot(c);}
bool camera_outer_draw(void) {return camera_outer() && outer_view();}
bool camera_foreground(void)
{
    for(struct camera *c=cameras;c;c=c->next)if(c->page && page_top()==c->page && (c->wanted||c->ready||c->saving))return true;
    return false;
}
void camera_interrupt(void)
{
    for(struct camera *c=cameras;c;c=c->next){c->wanted=false;stop(c);}
    if(camera_outer())outer_close(camera_outer());
}
/* The camera in use goes on where it can be seen: the Camera page on the outer display once the lid is closed, and the
 * outer view in the Camera app once it is opened (owner, 2026-12-31). The next session waits for the one before to let
 * the camera go (start_waiting). True: opened with the outer view on, and camera_carry_on() is due. */
bool camera_lid(bool closed)
{
    bool page=camera_foreground(),outer=camera_outer();
    camera_interrupt();
    if(closed) {
        if(!page)return false;
        for(struct camera *c=cameras;c;c=c->next)if(c->page && page_top()==c->page)c->carried=true;
        camera_outer_toggle();return false;
    }
    present();
    for(struct camera *c=cameras;c;c=c->next)if(c->page && page_top()==c->page){shown(c->page);return false;}
    return outer;
}
/* Never over a ringing alarm or an alert, nor in its place: a Camera app under it is shown again when that closes. */
static void carry_on(bool open,unsigned tag) {(void)tag;if(open && !page_top()->urgent)camera_open();}
void camera_carry_on(void) {if(sim_lock_restricted())sim_lock_after_unlock(carry_on,0);else carry_on(true,0);}
void camera_open(void)
{
    if(apps_call_in_progress()){shell_toast("Call in progress");return;}
    camera_recover();
    for(struct camera *c=cameras;c;c=c->next)if(c->page){c->leave=false;page_reveal(c->page);shown(c->page);return;}
    media_interrupt();struct camera *c=camera_new();if(!c)return;
    c->page=page_push("Camera");if(!c->page){free_camera(c);return;}
    page_set_fullscreen(c->page,true);
    c->stage=c->page->root;c->page->ctx=c;c->page->on_key=camera_key;c->page->on_destroy=destroyed;
    c->page->on_show=shown;c->page->on_hide=hidden;c->page->on_left=gallery;
    lv_obj_set_layout(c->stage,LV_LAYOUT_NONE);lv_obj_remove_flag(c->stage,LV_OBJ_FLAG_SCROLLABLE);
    page_flush(c->page);page_picture_surface(c->page,true);
    lv_obj_update_layout(c->stage);int height=lv_obj_get_content_height(c->stage),width=lv_obj_get_content_width(c->stage);
    if(height>width*4/3)height=width*4/3;
    camera_dress(c,FCAM_WIDTH,FCAM_HEIGHT,height*3/4,height);
    c->error=page_label(c->stage,"Camera unavailable",NULL);lv_obj_center(c->error);lv_obj_add_flag(c->error,LV_OBJ_FLAG_HIDDEN);
    page_text_role(c->error,PAGE_TEXT_CENTRED);
    shown(c->page);
}
