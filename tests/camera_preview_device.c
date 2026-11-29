/* Reproducible captures of the Camera page's shot states (tools/ui-previews-camera.sh). The real page, shell
 * and toast; the state is posed directly, with the synthetic frame of FLIPUI_CAMERA_FRAME. No camera, no owner. */
#include "../build/gui/camera.c"
#include <assert.h>
int main(void)
{
    const char *state=getenv("CAMERA_PREVIEW");
    assert(state && getenv("FLIPUI_MOCK") && getenv("FLIPUI_CAMERA_FRAME"));
    plat_init();shell_init();apps_start();shell_key(K_LID,0);
    for(long long end=plat_now_ms()+400;plat_now_ms()<end;){lv_timer_handler();plat_poll(5);}
    camera_open();struct camera *c=cameras;assert(c && c->ready);
    if(!strcmp(state,"saving") || !strcmp(state,"shutter")) {
        /* The synthetic frame's centre is exactly the loader's colour; swap red and blue so the loader can be seen. */
        for(unsigned i=0;i<FCAM_BYTES;i+=4){uint8_t blue=c->pixels[i];c->pixels[i]=c->pixels[i+2];c->pixels[i+2]=blue;}
        lv_obj_invalidate(c->picture);
        c->saving=true;page_loading_active(c->spinner,true);softkeys(c);
        if(!strcmp(state,"shutter"))lv_obj_add_flag(c->picture,LV_OBJ_FLAG_HIDDEN);   /* the dark moment at the key press */
    }
    else if(!strcmp(state,"saved"))announce(0);
    else if(!strcmp(state,"failed"))announce(13);
    else if(!strcmp(state,"unknown"))announce(EINPROGRESS);
    else if(!strcmp(state,"full"))announce(ENOSPC);
    else if(!strcmp(state,"unavailable"))unavailable(c);
    else if(strcmp(state,"ready"))assert(!"state");
    while(plat_exit_code<0){lv_timer_handler();plat_poll(10);}
    c->saving=false;lv_timer_handler();shell_shutdown();plat_shutdown();return 0;
}
