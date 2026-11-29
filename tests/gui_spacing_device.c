/* Shared focus must never move or resize a control's existing contents.
 * Text-only conversation fixture: tools/ui-spacing-test.sh. Inline media has
 * separate layout/lifetime coverage in inline_media_device.c. */
#include "flipui.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
struct geometry {int x,y,width,height;};
static void settle(void) {for(unsigned i=0;i<10;i++){lv_timer_handler();plat_poll(20);}}
static void press(int key) {shell_key(key,1);shell_key(key,0);settle();}
static bool has_label(lv_obj_t *parent,const char *text)
{
    if(lv_obj_check_type(parent,&lv_label_class) && !strcmp(lv_label_get_text(parent),text))return true;
    for(unsigned i=0;i<lv_obj_get_child_count(parent);i++)
        if(has_label(lv_obj_get_child(parent,i),text))return true;
    return false;
}
static void flat_rows(page_t *page,bool settings)
{
    settle();lv_obj_t *list=page->list;lv_area_t previous={0},bounds;lv_obj_get_coords(list,&bounds);int label_x=-1;
    for(unsigned i=0;i<lv_obj_get_child_count(list);i++) {
        lv_obj_t *row=lv_obj_get_child(list,i);if(!lv_obj_check_type(row,&lv_button_class) && !lv_obj_check_type(row,&lv_list_button_class))continue;
        lv_obj_update_layout(row);lv_area_t area;lv_obj_get_coords(row,&area);
        assert(lv_obj_get_style_radius(row,0)==0 && lv_obj_get_style_shadow_width(row,0)==0);
        assert(lv_obj_get_height(row)==44 || lv_obj_get_height(row)==56);
        if(i)assert(area.y1>previous.y2);
        assert(!(area.y1<=bounds.y2 && area.y2>bounds.y2));
        previous=area;
        if(lv_obj_get_child_count(row)<2 || (!settings && !lv_obj_check_type(lv_obj_get_child(row,0),&lv_image_class)))continue;
        lv_obj_t *icon=lv_obj_get_child(row,0),*text=lv_obj_get_child(row,1);lv_area_t glyph,content;
        lv_obj_get_coords(icon,&glyph);lv_obj_get_coords(text,&content);
        assert(abs((glyph.y1+glyph.y2)-(content.y1+content.y2))<=2);
        if(label_x>=0)assert(content.x1==label_x);
        label_x=content.x1;
        if(settings && lv_obj_get_height(row)==44)assert(lv_obj_get_height(text)<30);
    }
}
static void stable(page_t *page,const char *name)
{
    settle();lv_obj_t *control=lv_group_get_focused(page->group);assert(control);
    lv_group_focus_obj(control);settle();lv_obj_update_layout(control);
    unsigned count=lv_obj_get_child_count(control);assert(count && count<=16);
    struct geometry before[16];lv_area_t parent,child;lv_obj_get_coords(control,&parent);
    for(unsigned i=0;i<count;i++) {
        lv_obj_t *item=lv_obj_get_child(control,i);lv_obj_get_coords(item,&child);
        before[i]=(struct geometry){child.x1-parent.x1,child.y1-parent.y1,lv_obj_get_width(item),lv_obj_get_height(item)};
    }
    lv_group_remove_obj(control);settle();lv_obj_update_layout(control);lv_obj_get_coords(control,&parent);
    for(unsigned i=0;i<count;i++) {
        lv_obj_t *item=lv_obj_get_child(control,i);lv_obj_get_coords(item,&child);
        assert(before[i].x==child.x1-parent.x1 && before[i].y==child.y1-parent.y1);
        assert(before[i].width==lv_obj_get_width(item) && before[i].height==lv_obj_get_height(item));
    }
    lv_group_add_obj(page->group,control);printf("%s focus padding stable\n",name);
}
#include "ui_fixture_rows.h"
static void row_down(void) {press(K_DOWN);}
int main(void)
{
    plat_init();shell_init();apps_start();settings_open();flat_rows(page_top(),true);stable(page_top(),"Settings");
    shell_key(K_POWER,1);shell_key(K_POWER,0);shell_key(K_OK,1);shell_key(K_OK,0);stable(page_top(),"Menu");
    shell_key(K_POWER,1);shell_key(K_POWER,0);apps_open_messages();flat_rows(page_top(),false);stable(page_top(),"Messages");
    shell_key(K_POWER,1);shell_key(K_POWER,0);contacts_open();flat_rows(page_top(),false);stable(page_top(),"Contacts");
    shell_key(K_POWER,1);shell_key(K_POWER,0);files_open();flat_rows(page_top(),false);stable(page_top(),"Files");
    press(K_POWER);settings_open();press(K_DOWN);press(K_OK);flat_rows(page_top(),true);
    press(K_POWER);apps_open_display();settle();page_t *display=page_top();
    lv_obj_t *slider=lv_group_get_focused(display->group);assert(lv_obj_check_type(slider,&lv_slider_class));
    assert(lv_obj_get_style_outline_width(slider,LV_PART_KNOB)==3);
    press(K_DOWN);lv_obj_t *dropdown=lv_group_get_focused(display->group);assert(lv_obj_check_type(dropdown,&lv_dropdown_class));
    assert(lv_obj_get_style_outline_width(slider,LV_PART_KNOB)==0);
    lv_dropdown_open(dropdown);settle();assert(lv_dropdown_is_open(dropdown));press(K_BACK);
    assert(page_top()==display && !lv_dropdown_is_open(dropdown));press(K_DOWN);
    dropdown=lv_group_get_focused(display->group);lv_dropdown_open(dropdown);settle();
    lv_area_t popup;lv_obj_get_coords(lv_dropdown_get_list(dropdown),&popup);assert(popup.y1>=40 && popup.y2<290);
    press(K_BACK);press(K_BACK);assert(page_top()!=display);
    press(K_POWER);apps_open_messages();settle();press(K_OK);page_t *thread=page_top();
    lv_obj_t *messages=thread->list;                       /* the conversation's own list, wherever it stands on the page */
    assert(messages && lv_obj_get_style_pad_row(messages,0)==8);
    assert(lv_obj_get_child_count(messages)==2);lv_area_t first,last;
    lv_obj_get_coords(lv_obj_get_child(messages,0),&first);lv_obj_get_coords(lv_obj_get_child(messages,1),&last);
    assert(last.y1-first.y2>=8 && first.x1>last.x1);
    lv_area_t viewport;lv_obj_get_coords(messages,&viewport);assert(last.x1>=viewport.x1 && last.x2<=viewport.x2);
    assert(viewport.x1>=8 && viewport.x2<=231);
    assert(first.y1>=viewport.y1 && last.y1>=viewport.y1 && last.y2<=viewport.y2);
    for(unsigned i=0;i<2;i++) {
        lv_obj_t *bubble=lv_obj_get_child(messages,i);assert(lv_obj_get_child_count(bubble)==2);
        const char *text=lv_label_get_text(lv_obj_get_child(bubble,0));
        assert(!strstr(text,"Delivered") && !strstr(text,"Read") && !strstr(text,"AM"));
        const char *time=lv_label_get_text(lv_obj_get_child(bubble,1));assert(strstr(time,"AM"));
    }
    press(K_SOFT_LEFT);assert(!strcmp(page_top()->title,"Options"));
    assert(fixture_focus_row("Details",row_down));press(K_OK);assert(!strcmp(page_top()->title,"Details"));   /* by name */
    lv_obj_t *details=page_top()->root;
    assert(has_label(details,"Status") && has_label(details,"Read"));
    assert(has_label(details,"Time") && has_label(details,"Nov 16, 10:24 AM"));
    press(K_BACK);assert(fixture_focus_row("Delete",row_down));press(K_OK);page_t *confirm=page_top();assert(!strcmp(confirm->title,"Delete message?"));
    assert(!strcmp(confirm->sk_left,"Delete") && !confirm->sk_mid[0]);press(K_OK);assert(page_top()==confirm);press(K_SOFT_RIGHT);
    press(K_POWER);char mock_path[1024],original[8192];snprintf(mock_path,sizeof mock_path,"%s/flip-message.thread-ui",getenv("FLIPUI_MOCK"));
    FILE *mock=fopen(mock_path,"rb");assert(mock);size_t original_size=fread(original,1,sizeof original,mock);assert(!ferror(mock));fclose(mock);
    mock=fopen(mock_path,"wb");assert(mock);for(unsigned i=0;i<30;i++)fprintf(mock,"%032x\tincoming\tRead\t10:24 AM\t+15550100100\tLong thread message %02u\n",i+1,i);assert(!fclose(mock));
    apps_open_messages();settle();press(K_OK);messages=page_top()->list;assert(messages && lv_obj_get_child_count(messages)==30);
    lv_obj_t *newest=lv_obj_get_child(messages,29);assert(lv_group_get_focused(page_top()->group)==newest);
    lv_obj_get_coords(messages,&viewport);lv_obj_get_coords(newest,&last);assert(last.y1>=viewport.y1 && last.y2<=viewport.y2);
    press(K_POWER);mock=fopen(mock_path,"wb");assert(mock);assert(fwrite(original,1,original_size,mock)==original_size);assert(!fclose(mock));
    apps_open_dialer(-1);settle();lv_obj_t *number=lv_group_get_focused(page_top()->group);assert(!lv_textarea_get_text(number)[0] && !lv_textarea_get_placeholder_text(number)[0]);
    press(K_SOFT_RIGHT);assert(!page_top()->title[0]);
    contacts_open();settle();for(unsigned i=0;i<6;i++)press(K_DOWN);press(K_1+8);
    lv_obj_t *empty=page_top()->list;assert(lv_obj_get_child_count(empty)==1);
    lv_area_t empty_box,line;lv_obj_get_coords(empty,&empty_box);lv_obj_get_coords(lv_obj_get_child(empty,0),&line);
    assert(abs(line.y1+line.y2-empty_box.y1-empty_box.y2)<=2 && lv_obj_get_scroll_y(empty)==0);
    press(K_BACK);flat_rows(page_top(),false);assert(lv_obj_get_style_min_height(empty,0)==0);press(K_POWER);
    settings_open();for(unsigned i=0;i<5;i++)press(K_DOWN);press(K_OK);
    lv_obj_t *facts=page_top()->list,*row=lv_obj_get_child(facts,0);assert(lv_obj_get_height(row)==44);
    assert(lv_obj_get_child_count(row)==2);
    lv_obj_t *value=lv_obj_get_child(row,1);
    lv_label_set_text(value,"Example Mobile");settle();lv_draw_buf_t *rendered=lv_snapshot_take(value,LV_COLOR_FORMAT_XRGB8888);assert(rendered);
    uint32_t background;memcpy(&background,rendered->data,4);unsigned ink=0;
    for(unsigned x=0;x<rendered->header.w;x++)for(unsigned y=0;y<rendered->header.h;y++) {
        uint32_t pixel;memcpy(&pixel,rendered->data+y*rendered->header.stride+x*4,4);if(pixel!=background){ink++;break;}
    }
    assert(ink>30);lv_draw_buf_destroy(rendered);
    lv_label_set_text(value,"A very long information value that must stay inside the phone display");settle();
    lv_obj_get_coords(row,&empty_box);lv_obj_get_coords(value,&line);assert(line.x2<empty_box.x2 && line.y2<=empty_box.y2);
    page_refresh_softkeys();
    press(K_DOWN);press(K_DOWN);assert(lv_obj_get_scroll_y(facts)==0);
    press(K_POWER);apps_open_wifi();settle();
    /* every network of the preview fixtures' scan (tools/ui-preview-fixtures.py): the joined one first, alone "Connected" */
    lv_obj_t *networks=lv_obj_get_child(page_top()->root,0);unsigned listed=lv_obj_get_child_count(networks);assert(listed==5);
    assert(has_label(lv_obj_get_child(networks,0),"Connected"));
    for(unsigned i=1;i<listed;i++)assert(!has_label(lv_obj_get_child(networks,i),"Connected"));
    shell_shutdown();plat_shutdown();puts("Shared focus geometry: OK");return 0;
}
