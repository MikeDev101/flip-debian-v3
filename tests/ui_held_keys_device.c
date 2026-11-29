/* Key timing and page transitions through the real ARM shell and LVGL. */
#include "../build/gui/shell.c"
#include <assert.h>

static uint32_t clock_ms;
static unsigned backlight_calls;
void __real_plat_backlight(bool on);
void __wrap_plat_backlight(bool on)
{
 ++backlight_calls;
 __real_plat_backlight(on);
}
static uint32_t fixture_time(void) { return clock_ms; }
static void advance(unsigned ms)
{
 clock_ms += ms;
 lv_timer_handler();
}
static void press_key(int key)
{
 shell_key(key,1);
 shell_key(key,0);
}
static lv_obj_t *focused(page_t *page)
{
 return lv_group_get_focused(page->group);
}
static void focus_is(page_t *page,unsigned index)
{
 assert(focused(page)==lv_group_get_obj_by_index(page->group,index));
}
static page_t *rows(void)
{
 page_t *page=page_push("Hold");
 lv_obj_t *list=page_list(page);
 for(unsigned i=0;i<9;i++)list_item(page,list,NULL,"A row",NULL,NULL);
 return page;
}

#include "ui_fixture_rows.h"
static void row_down(void) {press_key(K_DOWN);}
int main(void)
{
 assert(getenv("FLIPUI_MOCK"));
 plat_init();
 shell_init();
 apps_start();
 bool boot_closed = getenv("FLIP_TEST_BOOT_CLOSED") != NULL;
 shell_key(K_LID, boot_closed);
 assert(backlight_calls == 1 && plat_screen_on() == !boot_closed);
 if (boot_closed) {
  shell_key(K_LID, 0);
  assert(backlight_calls == 2 && plat_screen_on());
 }
 clock_ms=lv_tick_get();
 lv_tick_set_cb(fixture_time);

 page_t *start=page_top();
 page_t *settings=page_push("A screen");
 shell_key(K_POWER,1);
 advance(799);
 assert(page_top()==settings);
 shell_key(K_POWER,2);
 advance(1);
 page_t *power=page_top();
 assert(!strcmp(power->title,"Power"));
 advance(2000);
 shell_key(K_POWER,0);
 assert(page_top()==power);
 page_pop();
 shell_key(K_POWER,1);
 advance(200);
 shell_key(K_LID,1);
 shell_key(K_LID,0);
 advance(800);
 shell_key(K_POWER,0);
 assert(page_top()==settings);
 press_key(K_POWER);
 assert(page_top()==start && plat_screen_on());

 page_t *page=rows();
 focus_is(page,0);
 shell_key(K_DOWN,1);
 focus_is(page,1);
 for(unsigned i=0;i<40;i++)shell_key(K_DOWN,2);
 advance(349);
 focus_is(page,1);
 advance(1);
 focus_is(page,2);
 advance(139);
 focus_is(page,2);
 advance(1);
 focus_is(page,3);
 /* A stalled renderer applies one move when it returns. */
 advance(900);
 focus_is(page,4);
 shell_key(K_DOWN,0);
 advance(500);
 focus_is(page,4);

 shell_key(K_DOWN,1);
 advance(350);
 for(unsigned i=0;i<8;i++)advance(140);
 focus_is(page,8);
 assert(!held_page && lv_timer_get_paused(hold_timer));
 shell_key(K_DOWN,0);
 press_key(K_DOWN);
 focus_is(page,8);
 shell_key(K_UP,1);
 advance(350);
 focus_is(page,6);
 shell_key(K_UP,0);

 /* Covers, modal work, lid and pending collection changes invalidate the
  * old press. Repeats that arrive later cannot affect either page. */
 shell_key(K_UP,1);
 page_t *cover=rows();
 advance(500);
 focus_is(cover,0);
 page_pop();
 focus_is(page,5);
 shell_key(K_UP,2);
 advance(500);
 focus_is(page,5);
 shell_key(K_UP,0);
 shell_key(K_DOWN,1);
 page_busy(page,"Saving",NULL);
 page_busy(page,NULL,NULL);
 advance(500);
 focus_is(page,6);
 shell_key(K_DOWN,0);
 shell_key(K_DOWN,1);
 page_set_pending(page,true);
 page_set_pending(page,false);
 advance(500);
 focus_is(page,7);
 shell_key(K_DOWN,0);

 shell_key(K_UP,1);
 shell_key(K_LID,1);
 shell_key(K_LID,0);
 advance(500);
 focus_is(page,6);
 shell_key(K_UP,0);
 page_pop();

 page_t *edit=page_push("Edit");
 lv_obj_t *field=page_textarea(edit,edit->root,"",true,false,true);
 lv_textarea_set_text(field,"1234");
 shell_key(K_SOFT_RIGHT,1);
 for(unsigned i=0;i<4;i++)advance(400);
 assert(!lv_textarea_get_text(field)[0] && page_top()==edit);
 shell_key(K_SOFT_RIGHT,0);
 press_key(K_SOFT_RIGHT);
 assert(page_top()!=edit);

 page_t *phone=page_push("Number");
 lv_obj_t *recipient=page_textarea(phone,phone->root,"",true,false,true);
 page_phone_input(recipient);
 lv_obj_t *pin=page_textarea(phone,phone->root,"",true,true,true);
 lv_group_focus_obj(recipient);
 shell_key(K_0,1);
 advance(499);
 assert(!strcmp(lv_textarea_get_text(recipient),"0"));
 advance(1);
 assert(!strcmp(lv_textarea_get_text(recipient),"+"));
 shell_key(K_0,0);
 press_key(K_1);
 assert(!strcmp(lv_textarea_get_text(recipient),"+1"));
 lv_textarea_set_text(recipient,"");
 press_key(K_0);
 advance(510);
 assert(!strcmp(lv_textarea_get_text(recipient),"0"));
 lv_textarea_set_text(recipient,"");
 shell_key(K_0,1);
 press_key(K_DOWN);
 advance(510);
 assert(!strcmp(lv_textarea_get_text(recipient),"0") && focused(phone)==pin);
 shell_key(K_0,0);
 shell_key(K_0,1);
 advance(510);
 shell_key(K_0,0);
 assert(!strcmp(lv_textarea_get_text(pin),"0"));
 page_pop();

 page_t *detail=page_push("Details");
 for(unsigned i=0;i<30;i++)page_label(detail->root,"A line of detail",NULL);
 /* Quick presses, each before the scroll of the one before has ended: every press is a full step of 36. Then one
  * Up: one step back; and at the top Up stays there. */
 for(unsigned i=0;i<4;i++){press_key(K_DOWN);advance(40);}
 advance(1500);
 assert(lv_obj_get_scroll_y(detail->root)==4*36);
 press_key(K_UP);advance(1500);
 assert(lv_obj_get_scroll_y(detail->root)==3*36);
 for(unsigned i=0;i<6;i++){press_key(K_UP);advance(40);}
 advance(1500);
 assert(lv_obj_get_scroll_y(detail->root)==0);
 shell_key(K_DOWN,1);
 advance(350);
 for(unsigned i=0;i<280;i++)advance(10);
 assert(lv_obj_get_scroll_y(detail->root)>0 && !lv_obj_get_scroll_bottom(detail->root));
 shell_key(K_DOWN,0);
 page_pop();

 page_t *home=page_top();
 press_key(K_CONTACTS);
 page_t *contacts=page_top();
 assert(!strcmp(contacts->title,"Contacts"));
 press_key(K_DOWN);
 lv_obj_t *selected=focused(contacts);
 assert(selected && selected==lv_group_get_obj_by_index(contacts->group,1));
 press_key(K_CONTACTS);
 press_key(K_CONTACTS);
 assert(page_top()==contacts && focused(contacts)==selected);
 press_key(K_OK);
 for(unsigned i=0;i<6;i++)advance(40);
 page_t *contact=page_top();
 assert(!strcmp(contact->title,"Contact"));
 press_key(K_CONTACTS);
 assert(page_top()==contact);
 press_key(K_SOFT_LEFT);
 assert(fixture_focus_row("Edit",row_down));        /* by name: Send message and Share stand above it */
 press_key(K_OK);
 for(unsigned i=0;i<6;i++)advance(40);
 page_t *contact_editor=page_top();
 assert(!strcmp(contact_editor->title,"Edit contact"));
 lv_obj_t *name=focused(contact_editor);
 assert(lv_obj_check_type(name,&lv_textarea_class));
 lv_textarea_set_text(name,"Unsaved change");
 press_key(K_CONTACTS);
 assert(page_top()==contact_editor && !strcmp(lv_textarea_get_text(name),"Unsaved change"));
 press_key(K_BACK);
 assert(page_top()==contact);
 press_key(K_BACK);
 assert(page_top()==contacts);
 press_key(K_BACK);
 assert(page_top()==home);

 page_t *search=page_push("Search list");
 search->searchable=true;
 lv_obj_t *list=page_list(search),*last=NULL;
 for(unsigned i=0;i<16;i++)last=list_item(search,list,NULL,"A row",NULL,NULL);
 lv_group_focus_obj(last);
 lv_obj_update_layout(list);
 lv_obj_scroll_to_view(last,LV_ANIM_OFF);
 press_key(K_1);
 assert(!search->search_has_matches && lv_obj_has_flag(last,LV_OBJ_FLAG_HIDDEN));
 press_key(K_SOFT_RIGHT);
 assert(search->search_has_matches && focused(search)==last);
 lv_obj_update_layout(list);
 lv_area_t viewport,row;
 lv_obj_get_content_coords(list,&viewport);
 lv_obj_get_coords(last,&row);
 assert(row.y1>=viewport.y1 && row.y2<=viewport.y2);
 shell_shutdown();
 plat_shutdown();
 puts("Held keys and shortcuts: End deadline, cadence, phone prefix, initial lid state, clamping, covers, safe erase, scrolling and Contacts re-entry: OK");
 return 0;
}
