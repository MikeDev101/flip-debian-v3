/* Keypad Camera: native IPC frames, exclusive shutter and bounded lifecycle.
 * A shutter that was sent is finished whatever happens to the page (Back, End, lid, call, destruction): the
 * route to the owner stays open, nothing new is started over it, and its outcome is shown exactly once. */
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
struct camera {
    struct camera *next;page_t *page;int fd,memory,pid;
    bool ready,saving,finishing,wanted,closing,open_gallery;unsigned shot;
    lv_timer_t *finish,*idle,*blink;
    char last[256];                   /* the photo this session saved last: one key away */
    void *shared;uint8_t *pixels;lv_image_dsc_t image;
    lv_obj_t *picture,*spinner,*error;
};
static struct camera *cameras;
static void start(struct camera *c);
static void start_waiting(void);
static void cancel(lv_timer_t **timer) {if(*timer){lv_timer_delete(*timer);*timer=NULL;}}
static void free_camera(struct camera *c)
{
    struct camera **link=&cameras;while(*link && *link!=c)link=&(*link)->next;
    if(*link)*link=c->next;
    cancel(&c->finish);cancel(&c->idle);cancel(&c->blink);
    free(c->pixels);free(c);
}
/* The outcome of a shot: said once, and only where it can be seen (an open lid). */
enum {SHOT_SAVED=1,SHOT_FAILED,SHOT_UNKNOWN,SHOT_FULL};
static int unseen;
static void present(void)
{
    if(!unseen || plat_lid_closed())return;
    int shot=unseen;unseen=0;
    shell_toast_outcome(shot==SHOT_SAVED?"Saved":shot==SHOT_FAILED?"Photo not saved":shot==SHOT_FULL?"Storage full":"Photo not confirmed");
}
static void announce(int status)
{
    /* The owner reports a shot whose producer ended or never answered with these two: the photo may exist. */
    unseen=!status?SHOT_SAVED:status==ETIMEDOUT || status==ECHILD || status==EINPROGRESS?SHOT_UNKNOWN:status==ENOSPC?SHOT_FULL:SHOT_FAILED;present();
}
static void outcome(struct camera *c,int status) {if(c->saving){c->saving=false;announce(status);}}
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
    if(c->page)page_loading_active(c->spinner,false);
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
    if(c->page)page_loading_active(c->spinner,false);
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
    if(c->page && c->saving && !c->finishing)lv_obj_remove_flag(c->picture,LV_OBJ_FLAG_HIDDEN);   /* the captured view, held */
}
static void idle_expired(lv_timer_t *timer);
static void idle_arm(struct camera *c,unsigned wait)
{
    timer_once(&c->idle,wait,idle_expired,c);
}
static void idle_expired(lv_timer_t *timer)
{
    struct camera *c=lv_timer_get_user_data(timer);c->idle=NULL;
    if(c->saving){idle_arm(c,1000);return;}            /* the save completes first */
    if(c->page && page_top()==c->page)page_pop();       /* releases the camera through the page's own ending */
}
static void unavailable(struct camera *c)
{
    c->wanted=false;outcome(c,ECHILD);release(c);
    if(c->page){page_loading_active(c->spinner,false);lv_obj_add_flag(c->picture,LV_OBJ_FLAG_HIDDEN);lv_obj_remove_flag(c->error,LV_OBJ_FLAG_HIDDEN);}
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
    if(!c->page)free_camera(c);
    start_waiting();
}
static bool send_command(struct camera *c,unsigned type,unsigned sequence)
{
    struct fcam_message message={.magic=FCAM_MAGIC,.type=type,.sequence=sequence};
    return c->fd>=0 && send(c->fd,&message,sizeof message,MSG_NOSIGNAL|MSG_DONTWAIT)==sizeof message;
}
static void frame_ready(struct camera *c)
{
    c->ready=true;page_loading_active(c->spinner,false);lv_obj_add_flag(c->error,LV_OBJ_FLAG_HIDDEN);
    lv_obj_remove_flag(c->picture,LV_OBJ_FLAG_HIDDEN);lv_image_set_src(c->picture,&c->image);
    lv_obj_update_layout(c->page->root);
    int height=lv_obj_get_content_height(c->page->root),width=lv_obj_get_content_width(c->page->root);
    if(height>width*4/3)height=width*4/3;
    lv_obj_set_size(c->picture,height*3/4,height);lv_image_set_inner_align(c->picture,LV_IMAGE_ALIGN_STRETCH);lv_obj_center(c->picture);
    lv_obj_invalidate(c->picture);softkeys(c);
}
static void camera_events(int fd,short events,void *user)
{
    struct camera *c=user;
    if(!c->finishing && (!c->page || page_top()!=c->page || plat_lid_closed())){c->wanted=false;stop(c);if(!c->finishing)return;}
    bool broken=false;
    for(unsigned i=0;i<8;i++) {
        struct fcam_message message;ssize_t n=recv(fd,&message,sizeof message,MSG_DONTWAIT|MSG_TRUNC);
        if(n<0 && (errno==EAGAIN || errno==EWOULDBLOCK))break;
        if(n!=sizeof message || message.magic!=FCAM_MAGIC){unavailable(c);return;}
        if(message.type==FCAM_READY)continue;
        if(message.type==FCAM_FRAME) {
            if(c->finishing)continue;                  /* nobody is looking: no ACK, the producer waits; the shot does not */
            if(!c->saving){memcpy(c->pixels,c->shared,FCAM_BYTES);frame_ready(c);}   /* the captured view stays while it is saved */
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
    if(!c->page || !c->wanted || c->pid || plat_lid_closed() || apps_call_in_progress() || page_top()!=c->page)return;
    for(struct camera *other=cameras;other;other=other->next)if(other->pid)return;
    lv_obj_add_flag(c->error,LV_OBJ_FLAG_HIDDEN);lv_obj_add_flag(c->picture,LV_OBJ_FLAG_HIDDEN);
    page_loading_active(c->spinner,true);softkeys(c);
    const char *fixture=getenv("FLIPUI_CAMERA_FRAME");
    if(fixture) {
        FILE *f=fopen(fixture,"rb");bool loaded=f && fread(c->pixels,1,FCAM_BYTES,f)==FCAM_BYTES;
        if(f)fclose(f);
        if(loaded)frame_ready(c);else unavailable(c);return;
    }
    int pair[2];
    if(socketpair(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC|SOCK_NONBLOCK,0,pair)){unavailable(c);return;}
    c->memory=memfd_create("flip-camera-frame",MFD_CLOEXEC|MFD_ALLOW_SEALING);
    if(c->memory<0 || ftruncate(c->memory,FCAM_BYTES) || fcntl(c->memory,F_ADD_SEALS,F_SEAL_GROW|F_SEAL_SHRINK|F_SEAL_SEAL)) {
        close(pair[0]);close(pair[1]);unavailable(c);return;
    }
    c->shared=mmap(NULL,FCAM_BYTES,PROT_READ,MAP_SHARED,c->memory,0);
    if(c->shared==MAP_FAILED){close(pair[0]);close(pair[1]);unavailable(c);return;}
    int pid=fork();
    if(!pid) {
        /* Duplicate away from target descriptors first, so3/4 can never
         * clobber the socket or memfd that has yet to be duplicated. */
        int control=fcntl(pair[1],F_DUPFD_CLOEXEC,20),pixels=fcntl(c->memory,F_DUPFD_CLOEXEC,20);
        if(control<0 || pixels<0 || dup2(control,3)<0 || dup2(pixels,4)<0)_exit(127);
        /* not root (the GUI as flip-ui): the owner runs as root in flip-hookd with these two (privileges.md, The GUI) */
        if(geteuid() && !strcmp(CAMERA_OWNER,"/usr/local/sbin/flip-camera")){   /* a test's own owner runs itself */
            char *const owner[]={"flip-camera","3","4",NULL};const int passed[2]={3,4};
            _exit(ui_hook_exit_code(ui_hook_run(owner,passed,2)));}
        execl(CAMERA_OWNER,"flip-camera","3","4",(char*)NULL);_exit(127);
    }
    close(pair[1]);c->fd=pair[0];
    if(pid<0){unavailable(c);return;}
    c->pid=pid;c->closing=false;
    if(!plat_watch_child(pid,exited,c)) {kill(pid,SIGKILL);waitpid(pid,NULL,0);c->pid=0;unavailable(c);return;}
    if(!plat_watch_fd(c->fd,camera_events,c))unavailable(c);
}
static void start_waiting(void)
{
    for(struct camera *c=cameras;c;c=c->next)if(c->page && c->wanted && !c->pid && page_top()==c->page){start(c);return;}
}
static void shown(page_t *p) {
    struct camera *c=p->ctx;c->wanted=true;idle_arm(c,CAMERA_IDLE_MS);present();
    if(!c->ready){lv_obj_add_flag(c->error,LV_OBJ_FLAG_HIDDEN);page_loading_active(c->spinner,true);softkeys(c);}
    start(c);
}
static void hidden(page_t *p) {struct camera *c=p->ctx;c->wanted=false;stop(c);}
static void destroyed(page_t *p) {struct camera *c=p->ctx;lv_image_set_src(c->picture,NULL);c->page=NULL;c->wanted=false;stop(c);if(!c->pid)free_camera(c);}
static void gallery(page_t *p) {struct camera *c=p->ctx;if(c->saving)c->open_gallery=true;else view(c);}
static bool camera_key(page_t *p,int code)
{
    struct camera *c=p->ctx;
    if(c->idle)idle_arm(c,CAMERA_IDLE_MS);             /* any key is the user being there */
    if(code!=K_OK && code!=K_CAMERA)return false;
    if(c->saving)return true;
    if(!c->ready){if(!c->wanted)shown(p);return true;}
    if(getenv("FLIPUI_CAMERA_FRAME")){shell_toast_outcome("Saved");return true;}
    c->shot++;if(!c->shot)c->shot++;
    if(!send_command(c,FCAM_SHUTTER,c->shot)){unavailable(c);return true;}
    /* At once: the view goes dark for a moment, then holds what was captured under the shared loader until the
     * outcome. Nothing here waits for the camera. */
    c->saving=true;page_loading_active(c->spinner,true);softkeys(c);
    lv_obj_add_flag(c->picture,LV_OBJ_FLAG_HIDDEN);
    if(!timer_once(&c->blink,CAMERA_BLINK_MS,blink_expired,c))lv_obj_remove_flag(c->picture,LV_OBJ_FLAG_HIDDEN);
    return true;
}
bool camera_foreground(void)
{
    for(struct camera *c=cameras;c;c=c->next)if(c->page && page_top()==c->page && (c->wanted||c->ready||c->saving))return true;
    return false;
}
void camera_interrupt(void)
{
    for(struct camera *c=cameras;c;c=c->next){c->wanted=false;stop(c);}
}
void camera_lid(bool closed)
{
    if(closed){camera_interrupt();return;}
    present();
    for(struct camera *c=cameras;c;c=c->next)if(c->page && page_top()==c->page)shown(c->page);
}
void camera_open(void)
{
    if(apps_call_in_progress()){shell_toast("Call in progress");return;}
    camera_recover();
    for(struct camera *c=cameras;c;c=c->next)if(c->page){page_reveal(c->page);shown(c->page);return;}
    media_interrupt();struct camera *c=calloc(1,sizeof *c);
    if(!c)return;
    c->fd=c->memory=-1;c->pixels=malloc(FCAM_BYTES);
    if(!c->pixels){free(c);shell_toast("Memory unavailable");return;}
    c->page=page_push("Camera");if(!c->page){free(c->pixels);free(c);return;}
    page_set_fullscreen(c->page,true);
    c->next=cameras;cameras=c;c->page->ctx=c;c->page->on_key=camera_key;c->page->on_destroy=destroyed;
    c->page->on_show=shown;c->page->on_hide=hidden;c->page->on_left=gallery;
    lv_obj_set_layout(c->page->root,LV_LAYOUT_NONE);lv_obj_remove_flag(c->page->root,LV_OBJ_FLAG_SCROLLABLE);
    page_flush(c->page);page_picture_surface(c->page,true);
    c->image.header.magic=LV_IMAGE_HEADER_MAGIC;c->image.header.cf=LV_COLOR_FORMAT_XRGB8888;
    c->image.header.w=FCAM_WIDTH;c->image.header.h=FCAM_HEIGHT;c->image.header.stride=FCAM_WIDTH*4;
    c->image.data=c->pixels;c->image.data_size=FCAM_BYTES;
    lv_obj_update_layout(c->page->root);int height=lv_obj_get_content_height(c->page->root),width=lv_obj_get_content_width(c->page->root);
    if(height>width*4/3)height=width*4/3;
    width=height*3/4;
    c->picture=page_picture(c->page->root,width,height,NULL,false);lv_obj_center(c->picture);lv_obj_add_flag(c->picture,LV_OBJ_FLAG_HIDDEN);
    c->spinner=page_loading(c->page->root);lv_obj_center(c->spinner);
    c->error=page_label(c->page->root,"Camera unavailable",NULL);lv_obj_center(c->error);lv_obj_add_flag(c->error,LV_OBJ_FLAG_HIDDEN);
    page_text_role(c->error,PAGE_TEXT_CENTRED);
    shown(c->page);
}
