/* Shared loader animation/lifetime, plus reproducible pending-state captures. */
#include "../build/gui/camera.c"
#include <assert.h>
static void advance(unsigned duration) {
 long long end=plat_now_ms()+duration;
 while(plat_now_ms()<end){lv_timer_handler();plat_poll(5);}
}
static unsigned ordinary_ticks;
static void ordinary_tick(lv_timer_t *timer) {(void)timer;ordinary_ticks++;}
int main(void)
{
 assert(getenv("FLIPUI_MOCK"));plat_init();shell_init();apps_start();shell_key(K_LID,0);advance(400);
 const char *preview=getenv("FLIPUI_LOADING_PREVIEW");
 if(preview) {
  if(!strcmp(preview,"camera")) {
   assert(getenv("FLIPUI_CAMERA_FRAME"));camera_open();struct camera *c=cameras;assert(c && c->ready);
   stop(c);lv_obj_add_flag(c->picture,LV_OBJ_FLAG_HIDDEN);lv_obj_add_flag(c->error,LV_OBJ_FLAG_HIDDEN);
   c->wanted=true;page_loading_active(c->spinner,true);softkeys(c);
  } else {apps_open_power();page_busy(page_top(),"Loading",NULL);}
  while(plat_exit_code<0){lv_timer_handler();plat_poll(10);}
 } else {
  uint16_t baseline=lv_anim_count_running();lv_obj_t *owner=lv_obj_create(lv_layer_top());
  lv_obj_t *loading=page_loading(owner);lv_obj_update_layout(owner);
  assert(lv_obj_get_width(loading)==28 && lv_obj_get_height(loading)==28);
  assert(lv_obj_get_style_arc_width(loading,LV_PART_INDICATOR)==2);
  assert(!lv_obj_has_flag(loading,LV_OBJ_FLAG_CLICKABLE) && lv_anim_get(loading,NULL));
  unsigned angle=lv_arc_get_rotation(loading);advance(120);assert(angle!=lv_arc_get_rotation(loading));
  /* Main-display power pauses the shared animation scheduler, not alerts,
   * job completions or cover-clock timers. New animations created while off
   * must not silently restart a60 Hz idle wakeup loop. */
  plat_backlight(false);assert(lv_timer_get_paused(lv_anim_get_timer()));
  angle=lv_arc_get_rotation(loading);advance(120);
  assert(angle==lv_arc_get_rotation(loading) && lv_timer_get_paused(lv_anim_get_timer()));
  lv_timer_t *ordinary=lv_timer_create(ordinary_tick,20,NULL);
  lv_obj_t *second=page_loading(owner);unsigned second_angle=lv_arc_get_rotation(second);
  advance(120);assert(ordinary_ticks>=3 && second_angle==lv_arc_get_rotation(second));
  assert(lv_timer_get_paused(lv_anim_get_timer()));lv_timer_delete(ordinary);
  plat_backlight(true);advance(120);assert(!lv_timer_get_paused(lv_anim_get_timer()));
  assert(angle!=lv_arc_get_rotation(loading) && second_angle!=lv_arc_get_rotation(second));
  lv_obj_delete(second);
  page_loading_active(loading,false);angle=lv_arc_get_rotation(loading);advance(120);
  assert(!lv_anim_get(loading,NULL) && lv_obj_has_flag(loading,LV_OBJ_FLAG_HIDDEN) && angle==lv_arc_get_rotation(loading));
  page_loading_active(loading,true);advance(120);assert(lv_anim_get(loading,NULL));
  plat_backlight(false);lv_obj_delete(owner);assert(lv_anim_count_running()==baseline);
  /* Waking an idle display must not turn an empty animation list into a
   * permanent16 ms timer. Clear only this isolated fixture's animations. */
  lv_anim_delete(NULL,NULL);plat_backlight(false);plat_backlight(true);
  assert(!lv_anim_count_running() && lv_timer_get_paused(lv_anim_get_timer()));
  assert(getenv("FLIPUI_CAMERA_FRAME"));camera_open();struct camera *c=cameras;assert(c && c->ready && !lv_anim_get(c->spinner,NULL));
  page_loading_active(c->spinner,true);page_push("Other");assert(!lv_anim_get(c->spinner,NULL));page_pop();
  assert(c->ready && !lv_anim_get(c->spinner,NULL));page_pop();
  puts("Shared loader: rotation, screen-off gating, ordinary timers, lifetime and camera interruption: OK");
 }
 lv_timer_handler();shell_shutdown();plat_shutdown();return 0;
}
