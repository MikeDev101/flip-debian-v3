/* Use normal Display and Home pages. A private file stands in for flash. */
#include "../build/gui/wallpaper.c"
#include <assert.h>
#include <string.h>

static void key(int code)
{
    shell_key(code,1);
    shell_key(code,0);
    lv_timer_handler();
}

static void set_record(const void *bytes,size_t size)
{
    FILE *file=fopen(state_path(),"wb");
    assert(file && fwrite(bytes,1,size,file)==size && !fclose(file));
}

int main(void)
{
    assert(getenv("FLIPUI_MOCK") && state_path());
    plat_init();shell_init();apps_start();shell_key(K_LID,0);
    assert(selected==0 && !pixels);
    apps_open_display();
    for(int n=0;n<3;n++)key(K_DOWN);
    assert(!strcmp(page_top()->sk_mid,"Open"));
    key(K_OK);
    assert(!strcmp(page_top()->title,"Wallpaper"));
    lv_obj_t *earth_row=lv_group_get_obj_by_index(page_top()->group,4);
    lv_obj_t *earth_thumbnail=lv_obj_get_child(lv_obj_get_child(earth_row,0),0);
    assert(lv_obj_check_type(earth_thumbnail,&lv_image_class));
    const lv_image_dsc_t *preview=lv_image_get_src(earth_thumbnail);
    assert(preview && preview->header.w==THUMB_W && preview->header.h==THUMB_H);
    uint16_t expected[THUMB_W*THUMB_H];
    assert(stock_thumbnail(4,expected) && !memcmp(preview->data,expected,sizeof expected));
    key(K_DOWN);
    assert(selected==0 && !pixels && access(state_path(),F_OK)!=0);
    key(K_OK);
    assert(selected==1 && !pixels && record_valid);
    assert(lv_color_to_u32(lv_obj_get_style_bg_color(home,0))==0xff102840);
    setenv("FLIPUI_WRITE_FAIL","1",1);
    key(K_DOWN);key(K_OK);
    assert(selected==1);
    unsetenv("FLIPUI_WRITE_FAIL");
    key(K_POWER);
    assert(page_top()->root==home);

    /* The handset decoder publishes this exact-size, already-dimmed raster.
     * A failed conversion leaves the previous preset intact. */
    photo_done(1,"",NULL);
    assert(selected==1 && !pixels);
    unsigned char *sample=malloc(WALLPAPER_BYTES);
    assert(sample);
    memset(sample,48,WALLPAPER_BYTES);
    set_record(sample,WALLPAPER_BYTES);
    free(sample);
    photo_done(0,"",NULL);
    assert(selected==PHOTO && pixels && lv_obj_get_style_bg_image_src(home,0)==&backdrop);
    assert(backdrop.header.h==272 && backdrop.header.w==240);
    set_record("invalid",7);
    assert(!reload_wallpaper() && selected==0 && !pixels && !lv_obj_get_style_bg_image_src(home,0));
    wallpaper_open(NULL);
    key(K_OK); /* Explicit Default replaces the invalid record. */
    assert(record_valid && selected==0);
    set_record("2\n",2);
    assert(reload_wallpaper() && selected==2);
    wallpaper_open(NULL);
    key(K_DOWN);key(K_DOWN);key(K_OK);
    assert(selected==4 && pixels && record_valid && backdrop.header.cf==LV_COLOR_FORMAT_RGB565);
    assert(backdrop.data_size==STOCK_BYTES && lv_obj_get_style_bg_image_src(home,0)==&backdrop);
    assert(reload_wallpaper() && selected==4);
    assert(!setenv("FLIP_STOCK_MEDIA","/missing-stock-wallpaper-fixture",1));
    key(K_DOWN);key(K_OK);
    assert(selected==4 && record_valid);
    assert(!reload_wallpaper() && selected==0 && !pixels);

    shell_shutdown();plat_shutdown();
    puts("Wallpaper: real settings keys, durable preset, failed write/conversion, prepared photo and corrupt fallback: OK");
    return 0;
}
