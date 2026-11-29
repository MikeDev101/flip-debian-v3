/* The real Camera page (build/gui/camera.c, real LVGL and platform loop) with the real owner process
 * (flip-camera built with its test seam) and a delayed stand-in producer: real fork, socket, shared frame,
 * child exit and timers. Proves: immediate shutter feedback; a shot that was sent is finished and its outcome
 * shown exactly once after Back, a covering page, lid, call and page destruction; nothing new is started over
 * it; a dead or silent producer and a stopped owner are bounded; the idle close; recovery of an earlier GUI's
 * outcome; no descriptor, timer or process left.   tools/ui-camera-save-test.sh builds and runs it. */
#define _GNU_SOURCE
#include <stdlib.h>
#define CAMERA_OWNER getenv("CAMERA_TEST_OWNER")
#define CAMERA_FINISH_MS 2500
#define CAMERA_IDLE_MS 1500
#define shell_toast camera_test_toast
#define shell_toast_outcome camera_test_toast
#define media_view_gallery camera_test_view
#define gallery_open camera_test_grid
#include "../build/gui/camera.c"
#include <assert.h>
#include <dirent.h>
#include <sys/stat.h>

static char toasts[16][32];static unsigned toast_count;static bool toast_on_camera;
void camera_test_toast(const char *text)
{
    assert(toast_count<16);snprintf(toasts[toast_count++],sizeof toasts[0],"%s",text);
    toast_on_camera=cameras && cameras->page && page_top()==cameras->page;
}
static char viewed[256];static unsigned views,grids;
void camera_test_view(const char *path) {views++;snprintf(viewed,sizeof viewed,"%s",path);}
void camera_test_grid(void) {grids++;}
static void pump(unsigned milliseconds)
{
    long long end=plat_now_ms()+milliseconds;
    do {uint32_t next=lv_timer_handler();plat_poll(next>10?10:(int)next);} while(plat_now_ms()<end);
}
#define UNTIL(condition,limit) do {long long end_=plat_now_ms()+(limit);while(!(condition) && plat_now_ms()<end_)pump(10);\
    if(!(condition)){fprintf(stderr,"%s:%d: not reached: %s\n",__FILE__,__LINE__,#condition);abort();}} while(0)
static unsigned count_dir(const char *path) {
    DIR *d=opendir(path);assert(d);unsigned n=0;struct dirent *e;
    while((e=readdir(d)))if(e->d_name[0]!='.')n++;
    closedir(d);return n;
}
static unsigned timers(void) {unsigned n=0;for(lv_timer_t *t=lv_timer_get_next(NULL);t;t=lv_timer_get_next(t))n++;return n;}
static char log_text[8192];
static const char *producer_log(void)
{
    FILE *f=fopen(getenv("STUB_LOG"),"r");size_t n=f?fread(log_text,1,sizeof log_text-1,f):0;if(f)fclose(f);log_text[n]=0;return log_text;
}
static unsigned occurrences(const char *text,const char *word) {unsigned n=0;for(const char *p=text;(p=strstr(p,word));p+=strlen(word))n++;return n;}
static void expect_toasts(unsigned count,const char *last)
{
    if(toast_count!=count || (count && strcmp(toasts[count-1],last))) {
        fprintf(stderr,"toasts: %u (last \"%s\"), expected %u \"%s\"\n",toast_count,toast_count?toasts[toast_count-1]:"",count,last);abort();
    }
}
static struct camera *open_ready(const char *mode,const char *delay)
{
    setenv("STUB_MODE",mode,1);setenv("STUB_DELAY",delay,1);unlink(getenv("STUB_LOG"));toast_count=0;
    assert(!cameras);camera_open();struct camera *c=cameras;assert(c && c->page && c->pid>0);
    UNTIL(c->ready,5000);
    lv_obj_update_layout(c->page->root);lv_area_t bounds;lv_obj_get_coords(c->picture,&bounds);
    assert(c->page->fullscreen && bounds.x1==0 && bounds.y1==0 && lv_obj_get_width(c->picture)==SCR_W && lv_obj_get_height(c->picture)==SCR_H);
    return c;
}
static void shutter(struct camera *c)
{
    uint32_t before[4];memcpy(before,c->pixels,sizeof before);
    long long started=plat_now_ms();assert(camera_key(c->page,K_OK));long long took=plat_now_ms()-started;
    /* Feedback belongs to the key press itself, not to anything that arrives later. */
    assert(took<=50 && c->saving && !lv_obj_has_flag(c->spinner,LV_OBJ_FLAG_HIDDEN));
    assert(lv_obj_has_flag(c->picture,LV_OBJ_FLAG_HIDDEN) && c->blink);   /* the view goes dark at the press */
    assert(toast_count==0);                              /* nothing is claimed yet */
    assert(camera_key(c->page,K_OK) && c->shot==1);      /* a second press while saving does nothing */
    (void)before;
}
static void gone(void) {UNTIL(!cameras,6000);}          /* owner exited, structure freed */

int main(void)
{
    assert(getenv("FLIPUI_FAKEFB") && getenv("CAMERA_TEST_OWNER") && getenv("STUB_LOG") && getenv("FLIP_CAMERA_PHOTO_DIR"));
    plat_init();shell_init();apps_start();pump(50);
    const char *photos=getenv("FLIP_CAMERA_PHOTO_DIR");
    unsigned descriptors=count_dir("/proc/self/fd"),timers_before=timers();
    page_t *home=page_top();

    /* Publication uncertainty is never described as absence; storage-full is distinct. */
    announce(EINPROGRESS);expect_toasts(1,"Photo not confirmed");toast_count=0;
    announce(ENOSPC);expect_toasts(1,"Storage full");toast_count=0;
    /* 1. On the page: frozen view and loader at once, "Saved" only when the owner says so, preview resumes. */
    struct camera *c=open_ready("save","0.6");
    uint32_t shown_pixel;memcpy(&shown_pixel,c->pixels,4);
    struct pollfd next_frame={c->fd,POLLIN,0};assert(poll(&next_frame,1,3000)==1);   /* a newer frame is already waiting */
    shutter(c);pump(250);
    uint32_t held;memcpy(&held,c->pixels,4);
    assert(c->saving && held==shown_pixel && toast_count==0);   /* a frame that arrives meanwhile is not drawn */
    assert(!lv_obj_has_flag(c->picture,LV_OBJ_FLAG_HIDDEN) && !c->blink && !lv_obj_has_flag(c->spinner,LV_OBJ_FLAG_HIDDEN));   /* dark is over: held view + loader */
    UNTIL(toast_count,3000);expect_toasts(1,"Saved");
    assert(!c->saving && lv_obj_has_flag(c->spinner,LV_OBJ_FLAG_HIDDEN) && count_dir(photos)==1);
    memcpy(&held,c->pixels,4);UNTIL((memcpy(&held,c->pixels,4),held!=shown_pixel),3000);   /* live again: that frame was acknowledged, the stream went on */
    /* 1b. Left: the collection before any shot, the photo itself after one, the collection again if it is gone. */
    assert(strstr(c->last,photos)==c->last && !access(c->last,R_OK) && !views && !grids);
    gallery(c->page);assert(views==1 && !grids && !strcmp(viewed,c->last));
    char first[256];snprintf(first,sizeof first,"%s",c->last);
    assert(!unlink(c->last));gallery(c->page);assert(views==1 && grids==1 && !c->last[0]);
    page_pop();gone();assert(page_top()==home);expect_toasts(1,"Saved");
    assert(occurrences(producer_log(),"pid ")==1);
    c=open_ready("save","0.5");gallery(c->page);assert(grids==2 && views==1);       /* a new session: nothing taken yet */
    shutter(c);gallery(c->page);assert(grids==2 && views==1 && c->open_gallery);     /* Left during the save: waits for it */
    UNTIL(views==2,3000);assert(grids==2 && strcmp(viewed,first) && !access(viewed,R_OK));expect_toasts(1,"Saved");
    page_pop();gone();
    c=open_ready("fail","0.2");shutter(c);gallery(c->page);UNTIL(toast_count,3000);  /* a failed shot: the collection */
    assert(grids==3 && views==2 && !c->last[0]);page_pop();gone();

    /* 2. Back right after the shutter: the page is destroyed, the shot is not. */
    c=open_ready("save","0.8");shutter(c);page_pop();
    assert(page_top()==home && cameras==c && !c->page && c->finishing && c->saving && c->pid>0 && c->fd>=0 && toast_count==0);
    pump(300);assert(!strstr(producer_log(),"close") && toast_count==0);   /* not interrupted, nothing claimed */
    UNTIL(toast_count,3000);expect_toasts(1,"Saved");gone();expect_toasts(1,"Saved");
    assert(count_dir(photos)==2);
    assert(strstr(producer_log(),"stored") && occurrences(producer_log(),"shutter")==1);
    assert(!strstr(strstr(producer_log(),"shutter"),"ack"));    /* frames nobody looked at were not acknowledged */

    /* 3. Covered by another page and uncovered while it finishes: no second camera over the first; it restarts after. */
    c=open_ready("save","0.8");shutter(c);
    page_t *other=page_push("Other");assert(other && c->finishing && !c->wanted && !c->idle);
    page_pop();assert(page_top()==c->page && c->wanted && c->finishing);
    pump(200);assert(occurrences(producer_log(),"pid ")==1 && toast_count==0);
    UNTIL(toast_count,3000);expect_toasts(1,"Saved");
    UNTIL(occurrences(producer_log(),"pid ")==2,6000);UNTIL(c->ready,5000);  /* its own, fresh session */
    expect_toasts(1,"Saved");assert(count_dir(photos)==3);
    page_pop();gone();

    /* 4. Lid closed during the save: finished, and said when the lid is open again (not to a closed phone). */
    c=open_ready("save","0.5");shutter(c);
    plat_set_lid(true);camera_lid(true);assert(c->finishing);
    UNTIL(!c->saving,3000);assert(toast_count==0 && count_dir(photos)==4);
    pump(300);plat_set_lid(false);camera_lid(false);expect_toasts(1,"Saved");
    UNTIL(c->ready,8000);page_pop();gone();expect_toasts(1,"Saved");

    /* 5. A call arrives (the shell interrupts the camera). */
    c=open_ready("save","0.5");shutter(c);camera_interrupt();assert(c->finishing);
    UNTIL(toast_count,3000);expect_toasts(1,"Saved");assert(count_dir(photos)==5);
    page_pop();gone();expect_toasts(1,"Saved");

    /* 5b. A save quicker than the dark moment: the view comes back with the next frame, not left dark. */
    c=open_ready("save","0");shutter(c);UNTIL(toast_count,3000);expect_toasts(1,"Saved");
    UNTIL(!c->blink && !lv_obj_has_flag(c->picture,LV_OBJ_FLAG_HIDDEN),1000);assert(count_dir(photos)==6);
    page_pop();gone();

    /* 6. The save fails: said as failed, once. */
    c=open_ready("fail","0.3");shutter(c);UNTIL(toast_count,3000);expect_toasts(1,"Photo not saved");
    assert(!c->saving && count_dir(photos)==6);page_pop();gone();expect_toasts(1,"Photo not saved");

    /* 7. The producer dies during the shot, on the page and after leaving it: one outcome, not "saved", not "failed". */
    c=open_ready("die","0");shutter(c);UNTIL(toast_count,4000);expect_toasts(1,"Photo not confirmed");
    UNTIL(!lv_obj_has_flag(c->error,LV_OBJ_FLAG_HIDDEN),3000);assert(!c->saving && !c->ready);
    page_pop();gone();expect_toasts(1,"Photo not confirmed");
    c=open_ready("die","0");shutter(c);page_pop();UNTIL(toast_count,4000);gone();expect_toasts(1,"Photo not confirmed");

    /* 8. The owner itself stops answering: bounded here, said once; its late answer changes nothing. */
    /* the shutter must have reached the producer before the owner is stopped (else, under load, no capture and no
     * photo: the final count's "it did exist" would be false; seen failing only in the full suite) */
    c=open_ready("save","0.3");unsigned shutters=occurrences(producer_log(),"shutter ");
    shutter(c);long long started=plat_now_ms();
    UNTIL(occurrences(producer_log(),"shutter ")==shutters+1,3000);
    int owner=c->pid;assert(!kill(owner,SIGSTOP));page_pop();
    UNTIL(toast_count,5000);
    assert(plat_now_ms()-started>=2000 && plat_now_ms()-started<4000);expect_toasts(1,"Photo not confirmed");
    assert(cameras==c && c->fd<0 && !c->finish && !c->saving);
    assert(!kill(owner,SIGCONT));gone();pump(300);expect_toasts(1,"Photo not confirmed");

    /* 8b. The screen was busy while the outcome arrived and the camera ended: what was said first still counts. */
    c=open_ready("save-exit","0.1");shutter(c);usleep(1200000);
    UNTIL(toast_count,3000);expect_toasts(1,"Saved");pump(300);expect_toasts(1,"Saved");
    assert(!c->saving);page_pop();gone();

    /* 9. Idle: released and back to the previous page; a key keeps it; a hidden camera has no timer; a save completes first. */
    c=open_ready("save","0");assert(c->idle);
    for(unsigned i=0;i<3;i++){pump(900);assert(page_top()==c->page);camera_key(c->page,K_UP);}
    started=plat_now_ms();UNTIL(page_top()==home,3000);assert(plat_now_ms()-started>=1200);gone();expect_toasts(0,"");
    c=open_ready("save","0");other=page_push("Other");assert(!c->idle && !c->finish);pump(2000);assert(page_top()==other);
    page_pop();assert(c->idle);page_pop();gone();
    c=open_ready("save","2.2");pump(600);shutter(c);     /* idle would fire 1.5 s after this key, mid-save */
    UNTIL(toast_count,4000);expect_toasts(1,"Saved");assert(toast_on_camera);   /* still on the page when it was said */
    UNTIL(page_top()==home,3000);gone();expect_toasts(1,"Saved");

    c=open_ready("full","0.1");unsigned existing=count_dir(photos);shutter(c);
    UNTIL(toast_count,3000);expect_toasts(1,"Storage full");assert(!c->last[0] && count_dir(photos)==existing);
    page_pop();gone();
    c=open_ready("unconfirmed","0.1");existing=count_dir(photos);shutter(c);
    UNTIL(toast_count,3000);expect_toasts(1,"Photo not confirmed");assert(!c->last[0] && count_dir(photos)==existing+1);
    assert(occurrences(producer_log(),"shutter ")==1);page_pop();gone();

    /* 10. The record an owner leaves when the GUI died: shown once by the next GUI, then gone. */
    const char *result=getenv("FLIPUI_CAMERA_RESULT");
    static const struct {const char *text,*toast;} records[]={{"0\n","Saved"},{"13\n","Photo not saved"},{"110\n","Photo not confirmed"},{"10\n","Photo not confirmed"},{"115\n","Photo not confirmed"},{"28\n","Storage full"}};
    for(unsigned i=0;i<sizeof records/sizeof records[0];i++) {
        toast_count=0;FILE *f=fopen(result,"w");assert(f);fputs(records[i].text,f);fclose(f);
        camera_recover();expect_toasts(1,records[i].toast);assert(access(result,F_OK));
        camera_recover();expect_toasts(1,records[i].toast);
    }
    static const char *junk[]={"","abc\n","12","-4\n","99999999999\n","0 extra\n"};
    for(unsigned i=0;i<6;i++) {
        toast_count=0;FILE *f=fopen(result,"w");assert(f);fputs(junk[i],f);fclose(f);
        camera_recover();expect_toasts(0,"");assert(access(result,F_OK));
    }
    toast_count=0;FILE *f=fopen(result,"w");assert(f);fputs("0\n",f);fclose(f);
    plat_set_lid(true);camera_recover();expect_toasts(0,"");plat_set_lid(false);camera_lid(false);expect_toasts(1,"Saved");
    f=fopen(result,"w");assert(f);fputs("0\n",f);fclose(f);toast_count=0;
    c=open_ready("save","0");expect_toasts(1,"Saved");page_pop();gone();   /* opening Camera also picks it up */

    pump(100);
    if(count_dir("/proc/self/fd")!=descriptors || timers()!=timers_before) {
        fprintf(stderr,"left behind: descriptors %u -> %u, timers %u -> %u\n",descriptors,count_dir("/proc/self/fd"),timers_before,timers());abort();
    }
    assert(count_dir(photos)==10);     /* 6 told as saved in 1-5b, the unconfirmed one of 8 (it did exist: hence the wording), 8b, 9 */
    shell_shutdown();plat_shutdown();
    puts("Camera shot safety (page, Back, cover, lid, call, failure, producer death, silent owner), idle close and recovery: OK");return 0;
}
