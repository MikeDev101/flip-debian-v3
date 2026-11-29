/* A conversation's picture messages, as stock MessageListItem shows them, on the real GUI objects (qemu-arm, preview
 * fixtures): a message of two or three photos shows its first and says how many it holds, OK opens all of them in the
 * viewer; a video shows its first frame under a play mark and opens the player; a photo that cannot be made keeps its
 * symbol; a photo with a voice note opens its Attachments. A long thread of photos keeps a bounded number of pictures,
 * and leaving it frees every one. FLIP_BUBBLE_PREVIEW=several|video|missing stays on the screen for a capture. */
#include "../build/gui/inline_media.c"
#include <assert.h>
static void settle(void) {for(unsigned i=0;i<10;i++){lv_timer_handler();plat_poll(20);}}
static void wait_jobs(void) {for(unsigned i=0;i<60;i++){lv_timer_handler();plat_poll(20);}}
static void press(int key) {shell_key(key,1);shell_key(key,0);settle();}
static bool has_text(lv_obj_t *obj,const char *needle)
{
    if(lv_obj_check_type(obj,&lv_label_class) && !lv_obj_has_flag(obj,LV_OBJ_FLAG_HIDDEN) && strstr(lv_label_get_text(obj),needle))return true;
    for(uint32_t i=0;i<lv_obj_get_child_count(obj);i++)if(has_text(lv_obj_get_child(obj,i),needle))return true;
    return false;
}
/* A softkey as drawn: a label of exactly that text in the bar at the bottom of the panel */
static bool key_shown(lv_obj_t *obj,const char *text)
{
    if(lv_obj_check_type(obj,&lv_label_class) && !strcmp(lv_label_get_text(obj),text) && lv_obj_is_visible(obj)){
        lv_area_t a;lv_obj_get_coords(obj,&a);if(a.y1>=SCR_H-40)return true;
    }
    for(uint32_t i=0;i<lv_obj_get_child_count(obj);i++)if(key_shown(lv_obj_get_child(obj,i),text))return true;
    return false;
}
static bool centre_key(const char *text){lv_refr_now(NULL);return key_shown(lv_screen_active(),text) || key_shown(lv_layer_top(),text);}
static FILE *mock(const char *leaf){char path[1024];snprintf(path,sizeof path,"%s/%s",getenv("FLIPUI_MOCK"),leaf);FILE *f=fopen(path,"w");assert(f);return f;}
static char root[512],thumbs_dir[700];
/* A synthetic photo's thumbnail, side 140, of one colour; its row in the worker's answer. */
static void thumb(FILE *rows,const char *path,unsigned n,uint32_t colour)
{
    char file[800];snprintf(file,sizeof file,"%s/thumb-%032x.bgra",thumbs_dir,0xb00000u+n);
    FILE *f=fopen(file,"wb");assert(f);uint32_t pixel=0xff000000u|colour;
    for(unsigned i=0;i<INLINE_PHOTO_SIDE*INLINE_PHOTO_SIDE;i++)assert(fwrite(&pixel,4,1,f)==1);
    assert(!fclose(f));fprintf(rows,"%s\t%s\t0\t\t\t\n",path,file);
}
static const char *id(unsigned n){static char ids[8][33];static unsigned next;char *s=ids[next++%8];snprintf(s,33,"%032u",n);return s;}
static void part(FILE *f,unsigned n,const char *type,const char *name,const char *file)
{fprintf(f,"%s\tpart\t%s\t%s\t%s/%s\t\n",id(n),type,name,root,file);}
/* 1: two photos sent; 2: three photos with a text; 3: a video; 4: a photo whose file is gone; 5: a photo and a voice note */
static void conversation(void)
{
    FILE *f=mock("flip-message.thread-ui"),*thumbs=mock("flip-media.thumbnails");
    fprintf(f,"%s\toutgoing\tDelivered\t10:20 AM\t+15550100100\t\n",id(1));
    part(f,1,"image/jpeg","one.jpg","one.jpg");part(f,1,"image/jpeg","two.jpg","two.jpg");
    fprintf(f,"%s\tincoming\tRead\t10:22 AM\t+15550100100\tThree from the walk\n",id(2));
    part(f,2,"image/jpeg","a.jpg","a.jpg");part(f,2,"image/jpeg","b.jpg","b.jpg");part(f,2,"image/jpeg","c.jpg","c.jpg");
    fprintf(f,"%s\tincoming\tRead\t10:24 AM\t+15550100100\t\n",id(3));part(f,3,"video/3gpp","clip.3gp","part-01.3gp");
    fprintf(f,"%s\tincoming\tRead\t10:26 AM\t+15550100100\tGone\n",id(4));part(f,4,"image/jpeg","gone.jpg","gone.jpg");
    fprintf(f,"%s\tincoming\tRead\t10:28 AM\t+15550100100\tListen\n",id(5));
    part(f,5,"image/png","walk.png","walk.png");part(f,5,"audio/amr","","part-02.amr");
    assert(!fclose(f));
    const char *names[]={"one.jpg","two.jpg","a.jpg","b.jpg","c.jpg","part-01.3gp","walk.png"};
    const uint32_t colours[]={0x4d90ba,0xb18055,0x557d49,0x8a5fb0,0xc9a227,0xd03030,0x3e597c};
    for(unsigned i=0;i<7;i++){char path[800];snprintf(path,sizeof path,"%s/%s",root,names[i]);thumb(thumbs,path,i,colours[i]);}
    fprintf(thumbs,"%s/gone.jpg\t\t1\t\t\t\n",root);                     /* the worker cannot make it */
    assert(!fclose(thumbs));
    /* the files themselves: a video the player accepts (an MP4/3GPP header), the parts lists OK opens */
    char path[800];snprintf(path,sizeof path,"%s/part-01.3gp",root);f=fopen(path,"wb");assert(f);
    fwrite("\0\0\0\x18" "ftyp3gp4\0\0\0\0",1,16,f);assert(!fclose(f));
    char leaf[100];snprintf(leaf,sizeof leaf,"flip-message.parts-ui.%s",id(1));f=mock(leaf);
    fprintf(f,"0\timage/jpeg\t9\tone.jpg\t%s/one.jpg\t\n1\timage/jpeg\t9\ttwo.jpg\t%s/two.jpg\t\n",root,root);assert(!fclose(f));
    snprintf(leaf,sizeof leaf,"flip-message.parts-ui.%s",id(2));f=mock(leaf);
    for(unsigned i=0;i<3;i++)fprintf(f,"%u\timage/jpeg\t9\t%c.jpg\t%s/%c.jpg\t\n",i,'a'+i,root,'a'+i);
    assert(!fclose(f));
    snprintf(leaf,sizeof leaf,"flip-message.parts-ui.%s",id(5));f=mock(leaf);
    fprintf(f,"0\timage/png\t9\twalk.png\t%s/walk.png\t\n1\taudio/amr\t9\tVoice note\t%s/part-02.amr\t\n",root,root);assert(!fclose(f));
}
static lv_obj_t *thread_list(void){lv_obj_t *focused=lv_group_get_focused(page_top()->group);assert(focused);return lv_obj_get_parent(focused);}
static int focused_index(void){return (int)lv_obj_get_index(lv_group_get_focused(page_top()->group))+1;}
/* Up or Down until the next message has the focus (a tall bubble is read through first), as a person reads */
/* the thumbnail worker idle again (its mocked answers come at once): a few turns, not a fixed second */
static void wait_pictures(void){for(unsigned i=0;i<200;i++){lv_timer_handler();plat_poll(5);if(i>4 && !busy)break;}assert(!busy);}
static void step(int key){int from=focused_index();for(unsigned i=0;i<6 && focused_index()==from;i++)press(key);assert(focused_index()!=from);wait_pictures();}
static void focus(unsigned n){while(focused_index()>(int)n)step(K_UP);while(focused_index()<(int)n)step(K_DOWN);}
static lv_obj_t *bubble(unsigned n){lv_obj_t *list=thread_list();assert(lv_obj_get_child_count(list)>=n);return lv_obj_get_child(list,(int32_t)n-1);}
static struct photo *picture_of(lv_obj_t *b){for(struct photo *p=photos;p;p=p->next)if(lv_obj_get_parent(p->object)==b)return p;return NULL;}
static void open_conversation(void){apps_open_messages();wait_jobs();press(K_OK);wait_jobs();}
int main(void)
{
    snprintf(root,sizeof root,"%s/../mms",getenv("FLIP_FILE_ROOT"));mkdir(root,0700);   /* the store's, not storage */
    snprintf(thumbs_dir,sizeof thumbs_dir,"%s/%s",getenv("FLIP_MEDIA_CACHE"),getenv("FLIPUI_GALLERY_TOKEN"));
    conversation();plat_init();shell_init();apps_start();shell_key(K_LID,0);settle();
    open_conversation();
    const char *preview=getenv("FLIP_BUBBLE_PREVIEW");
    if(preview){
        focus(!strcmp(preview,"several")?2:!strcmp(preview,"video")?3:4);
        while(plat_exit_code<0){lv_timer_handler();plat_poll(10);}
        shell_shutdown();plat_shutdown();return 0;
    }
    /* every message's first attachment is drawn: four photos and a video's frame */
    assert(inline_media_live()==5);
    assert(has_text(bubble(1),"2 attachments") && has_text(bubble(2),"3 attachments") && has_text(bubble(5),"2 attachments"));
    assert(!has_text(bubble(3),"attachments") && !has_text(bubble(4),"attachments"));
    assert(has_text(bubble(2),"Three from the walk"));
    /* the photo first, the count under it, then the text and the time */
    assert(lv_obj_get_child(bubble(2),0)==picture_of(bubble(2))->object && has_text(lv_obj_get_child(bubble(2),1),"3 attachments"));
    for(unsigned n=1;n<=5;n++){
        focus(n);struct photo *p=picture_of(bubble(n));assert(p);
        if(n==4){assert(!p->pixels && !lv_obj_has_flag(p->mark,LV_OBJ_FLAG_HIDDEN));}   /* its symbol: the designed state */
        else{
            assert(p->pixels);uint32_t pixel;memcpy(&pixel,p->pixels,4);
            assert((pixel&0xffffff)==(n==1?0x4d90ba:n==2?0x557d49:n==3?0xd03030:0x3e597c));   /* the first attachment's */
            assert(lv_obj_has_flag(p->mark,LV_OBJ_FLAG_HIDDEN)==(n!=3));              /* a video keeps its play mark */
        }
        assert(centre_key("Open"));
    }
    assert(picture_of(bubble(3))->keep_mark && !picture_of(bubble(1))->keep_mark);
    /* OK on two photos: the viewer, one after another */
    page_t *thread=page_top();focus(1);press(K_OK);wait_jobs();
    assert(page_top()!=thread && !strcmp(page_top()->title,"Photo 1/2"));
    press(K_RIGHT);wait_jobs();assert(!strcmp(page_top()->title,"Photo 2/2"));
    press(K_BACK);wait_jobs();assert(page_top()==thread);
    focus(2);press(K_OK);wait_jobs();assert(!strcmp(page_top()->title,"Photo 1/3"));
    press(K_RIGHT);wait_jobs();press(K_RIGHT);wait_jobs();assert(!strcmp(page_top()->title,"Photo 3/3"));
    press(K_BACK);wait_jobs();assert(page_top()==thread);
    /* OK on the video: the player */
    focus(3);press(K_OK);wait_jobs();assert(page_top()!=thread && !strcmp(page_top()->title,"clip.3gp"));
    press(K_BACK);wait_jobs();assert(page_top()==thread);
    /* OK on a photo and a voice note: every attachment, listed */
    focus(5);press(K_OK);wait_jobs();assert(!strcmp(page_top()->title,"Attachments"));
    assert(has_text(page_top()->root,"walk") && has_text(page_top()->root,"Voice note"));
    press(K_BACK);wait_jobs();assert(page_top()==thread);
    press(K_POWER);settle();assert(inline_media_live()==0 && inline_media_kept()==0);

    /* A long thread: 30 photo messages, read from the newest up and back; never more than the bound plus what is in
     * sight, and what comes back into sight is drawn again. */
    FILE *f=mock("flip-message.thread-ui"),*thumbs=mock("flip-media.thumbnails");
    for(unsigned i=0;i<30;i++){
        char name[32],path[800];snprintf(name,sizeof name,"long-%02u.jpg",i);snprintf(path,sizeof path,"%s/%s",root,name);
        fprintf(f,"%s\tincoming\tRead\t9:%02u AM\t+15550100100\t\n",id(100+i),i);part(f,100+i,"image/jpeg",name,name);
        thumb(thumbs,path,100+i,0x101010u*(i%15+1));
    }
    assert(!fclose(f));assert(!fclose(thumbs));
    open_conversation();assert(inline_media_live()==30);
    size_t bound=INLINE_KEPT+4u*INLINE_PHOTO_SIDE*INLINE_PHOTO_SIDE*4u, most=0;
    assert(focused_index()==30 && picture_of(bubble(30))->pixels);
    for(unsigned n=29;n>=1;n--){step(K_UP);assert(focused_index()==(int)n);if(inline_media_kept()>most)most=inline_media_kept();assert(inline_media_kept()<=bound);assert(picture_of(bubble(n))->pixels);}
    assert(most>INLINE_KEPT-2u*INLINE_PHOTO_SIDE*INLINE_PHOTO_SIDE*4u);          /* the bound was reached, not avoided */
    assert(!picture_of(bubble(30))->pixels);                                    /* far out of sight: given back */
    for(unsigned n=2;n<=30;n++){step(K_DOWN);assert(focused_index()==(int)n);assert(inline_media_kept()<=bound);assert(picture_of(bubble(n))->pixels);}
    press(K_POWER);settle();assert(inline_media_live()==0 && inline_media_kept()==0);
    puts("Picture messages: first attachment drawn, count, video poster with its play mark, missing picture, OK to all of them, bounded long thread: OK");
    shell_shutdown();plat_shutdown();return 0;
}
