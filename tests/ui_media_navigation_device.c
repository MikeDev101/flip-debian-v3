/* Actual viewer lifecycle and pixels, with isolated collection/decoder fixtures. */
#include "../build/gui/media.c"
#include <assert.h>
static void advance(unsigned ms){long long end=plat_now_ms()+ms;while(plat_now_ms()<end){lv_timer_handler();plat_poll(5);}}
static void wait_ready(struct media *c){for(unsigned i=0;i<400 && (c->loading || c->navigation_pending);i++)advance(5);assert(!c->loading && !c->navigation_pending);advance(30);}
static void press(int key){shell_key(key,1);shell_key(key,0);}
static FILE *mock(const char *command,const char *base){char path[1024];snprintf(path,sizeof path,"%s/%s%s%s",getenv("FLIPUI_MOCK"),command,base?".":"",base?base:"");FILE *f=fopen(path,"w");assert(f);return f;}
static char paths[3][512],images[3][512];
static void fixtures(void){
 for(unsigned i=0;i<3;i++){
  snprintf(paths[i],sizeof paths[i],"%s/Photo-%u.jpg",getenv("FLIP_FILE_ROOT"),i+1);
  snprintf(images[i],sizeof images[i],"%s/image-%u.bgra",getenv("FLIP_FILE_ROOT"),i+1);
  FILE *f=fopen(images[i],"wb");assert(f);uint32_t pixel=0xff000000|(i==0?0x4d90ba:i==1?0xb18055:0x557d49);
  for(unsigned n=0;n<640*640;n++){assert(fwrite(&pixel,4,1,f)==1);}
  assert(!fclose(f));
  const char *base=strrchr(paths[i],'/')+1;f=mock("flip-media.prepare",base);fprintf(f,"image/jpeg\t%s\t\t0\t\t\n",images[i]);assert(!fclose(f));
  f=mock("flip-media.neighbors",base);fprintf(f,"%s\tneighbors\t%u\t3\t%s\t%s\n",paths[i],i+1,i?paths[i-1]:"","");assert(!fclose(f));
 }
 for(unsigned i=0;i<3;i++){FILE *f=mock("flip-media.neighbors",strrchr(paths[i],'/')+1);fprintf(f,"%s\tneighbors\t%u\t3\t%s\t%s\n",paths[i],i+1,i?paths[i-1]:"",i<2?paths[i+1]:"");assert(!fclose(f));}
}
static void verify(struct media *c,unsigned i){wait_ready(c);assert(c->ready && !strcmp(c->path,paths[i]) && c->collection_index==i+1 && c->collection_total==3);uint32_t pixel;memcpy(&pixel,c->pixels,4);assert((pixel&0xffffff)==(i==0?0x4d90ba:i==1?0xb18055:0x557d49));}
int main(void){
 assert(getenv("FLIPUI_MOCK") && getenv("FLIP_FILE_ROOT"));fixtures();plat_init();shell_init();apps_start();shell_key(K_LID,0);advance(350);
 const char *preview=getenv("FLIPUI_NAV_PREVIEW");
 media_view_gallery(paths[0]);struct media *c=all_media;verify(c,0);
 if(preview){
  if(!strcmp(preview,"next")){press(K_RIGHT);verify(c,1);}
  else if(!strcmp(preview,"last")){press(K_RIGHT);verify(c,1);press(K_RIGHT);verify(c,2);}
  else if(!strcmp(preview,"error")){FILE *f=mock("flip-media.prepare",strrchr(paths[1],'/')+1);fputs("invalid\n",f);fclose(f);press(K_RIGHT);wait_ready(c);assert(!c->ready);}
  while(plat_exit_code<0){lv_timer_handler();plat_poll(10);}
 }else{
  press(K_LEFT);verify(c,0);press(K_RIGHT);verify(c,1);
  press(K_OK);advance(30);assert(c->zoom);press(K_RIGHT);advance(160);assert(c->zoom && !strcmp(c->path,paths[1]) && lv_obj_get_scroll_x(c->viewport)>216);
  press(K_OK);assert(!c->zoom);press(K_RIGHT);verify(c,2);press(K_RIGHT);verify(c,2);press(K_LEFT);verify(c,1);
  /* A delayed decoder coalesces all pending repeats to one step, not a key FIFO. */
  setenv("FLIPUI_MOCK_DELAY_MS","100",1);press(K_LEFT);for(unsigned i=0;i<30;i++)press(K_RIGHT);advance(800);verify(c,1);unsetenv("FLIPUI_MOCK_DELAY_MS");
  FILE *f=mock("flip-media.prepare",strrchr(paths[2],'/')+1);fputs("invalid\n",f);fclose(f);press(K_RIGHT);wait_ready(c);assert(!c->ready && !c->picture && !c->pixels);assert(lv_obj_get_style_bg_opa(c->page->root,0)==LV_OPA_COVER);   /* a photo viewer stays black when a photo cannot be shown (review A7, 2026-11-20) */press(K_LEFT);verify(c,1);
  f=mock("flip-media.prepare",strrchr(paths[2],'/')+1);fputs("image/jpeg\t/no/decoded-image\t\t0\t\t\n",f);fclose(f);
  press(K_RIGHT);wait_ready(c);assert(!c->ready && !c->pixels && lv_obj_get_style_bg_opa(c->page->root,0)==LV_OPA_COVER);press(K_LEFT);verify(c,1);
  press(K_BACK);assert(!all_media);
  struct media_photo photos[]={{paths[2],"Third"},{paths[0],"First"}};media_view_photos(photos,2,0);c=all_media;wait_ready(c);assert(c->photo_count==2 && !strcmp(c->path,paths[2]));press(K_RIGHT);wait_ready(c);assert(!strcmp(c->path,paths[0]) && !strcmp(c->name,"First"));press(K_RIGHT);assert(!strcmp(c->path,paths[0]));
  press(K_POWER);advance(100);assert(!all_media);
  /* Home during decoding releases both metadata/decoder references and animations. */
  setenv("FLIPUI_MOCK_DELAY_MS","200",1);media_view_collection(paths[0],"Photo","files");press(K_POWER);advance(350);assert(!all_media);unsetenv("FLIPUI_MOCK_DELAY_MS");
  /* Parts order stays inside one message, and survives destruction of the source list. */
  f=mock("flip-message.parts-ui","987");fprintf(f,"0\timage/jpeg\t12\tFirst\t%s\t\n1\taudio/amr\t12\tClip\t/no/clip\t\n2\timage/jpeg\t12\tSecond\t%s\t\n",paths[0],paths[1]);fclose(f);
  media_view_message(paths[0],"First","987");c=all_media;wait_ready(c);assert(c->photo_count==2);press(K_RIGHT);wait_ready(c);assert(!strcmp(c->path,paths[1]));press(K_BACK);assert(!all_media);
  puts("Image navigation: order, endpoint, decoded pixels, zoom, repeat coalescing, error recovery, owned MMS photos and cancellation: OK");
 }
 shell_shutdown();plat_shutdown();return 0;
}
