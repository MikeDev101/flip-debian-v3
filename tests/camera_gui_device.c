/* Test the real Camera widget pixels and page lifecycle, not a renderer mock. */
#include "../build/gui/camera.c"
#include <assert.h>
static uint32_t centre_pixel(page_t *p)
{
    lv_obj_update_layout(p->root);
    lv_draw_buf_t *image=lv_snapshot_take(p->root,LV_COLOR_FORMAT_XRGB8888);assert(image);
    unsigned x=image->header.w/2,y=image->header.h/2;
    uint32_t pixel;memcpy(&pixel,image->data+y*image->header.stride+x*4,4);
    lv_draw_buf_destroy(image);return pixel&0x00ffffffu;
}
int main(void)
{
    assert(getenv("FLIPUI_FAKEFB") && getenv("FLIPUI_CAMERA_FRAME"));
    plat_init();shell_init();apps_start();camera_open();
    struct camera *c=cameras;assert(c && c->page && c->ready && !c->pid);
    assert(lv_obj_get_width(c->picture)>100 && lv_obj_get_height(c->picture)>150);
    uint32_t *pixels=(uint32_t*)c->pixels;
    for(unsigned i=0;i<FCAM_WIDTH*FCAM_HEIGHT;i++)pixels[i]=0xffff0000u;
    frame_ready(c);assert(centre_pixel(c->page)==0x00ff0000u);
    for(unsigned i=0;i<FCAM_WIDTH*FCAM_HEIGHT;i++)pixels[i]=0xff00ff00u;
    frame_ready(c);assert(centre_pixel(c->page)==0x0000ff00u);
    unavailable(c);assert(!camera_foreground() && !lv_obj_has_flag(c->error,LV_OBJ_FLAG_HIDDEN));
    shown(c->page);assert(c->ready && camera_foreground());
    page_t *other=page_push("Other");assert(other && !c->ready && !c->wanted);
    page_pop();assert(page_top()==c->page && c->ready && c->wanted);
    camera_lid(true);assert(!c->ready && !c->wanted);
    camera_lid(false);assert(c->ready && c->wanted);
    page_pop();assert(!cameras && !camera_foreground());
    shell_shutdown();plat_shutdown();
    puts("Camera real pixels update, page hiding/resume, lid stop/resume and destruction: OK");return 0;
}
