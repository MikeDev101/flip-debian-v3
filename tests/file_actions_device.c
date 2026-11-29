/* File actions in Files: Details, Rename and Delete act only on the regular file the user chose, inside a storage
 * root; Cancel changes nothing; a file replaced or changed after the menu opened is left alone; a failed write
 * is reported. Run by tools/ui-file-actions-test.sh in a temporary FLIP_FILE_ROOT (synthetic files only). */
#define _GNU_SOURCE
#include "flipui.h"
#include <assert.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
static char root[512];
static void settle(void) {long long start=plat_now_ms();do{lv_timer_handler();plat_poll(20);}while(plat_now_ms()-start<240 || (job_running() && plat_now_ms()-start<4000));}
static void press(int key) {shell_key(key,1);shell_key(key,0);settle();}
static bool text(lv_obj_t *o,const char *needle)
{
 if(lv_obj_check_type(o,&lv_label_class) && strstr(lv_label_get_text(o),needle))return true;
 for(unsigned i=0;i<lv_obj_get_child_count(o);i++)if(text(lv_obj_get_child(o,i),needle))return true;
 return false;
}
static const char *at(const char *name) {static char path[4][640];static unsigned turn;char *out=path[turn++%4];snprintf(out,640,"%s/%s",root,name);return out;}
static void put(const char *name,const char *content) {FILE *f=fopen(at(name),"w");assert(f);fputs(content,f);fclose(f);}
static bool exists(const char *name) {struct stat st;return !lstat(at(name),&st);}
static const char *focused(void) {lv_obj_t *o=lv_group_get_focused(page_top()->group);return o && lv_obj_get_child_count(o)>1?lv_label_get_text(lv_obj_get_child(o,1)):"";}
/* Phone storage is open; move to the row with this name and open its Options menu. */
static void options_for(const char *name)
{
 for(unsigned i=0;i<12 && strcmp(focused(),name);i++)press(K_DOWN);
 assert(!strcmp(focused(),name));press(K_SOFT_LEFT);assert(!strcmp(page_top()->title,"Options"));
}
enum { DELETE = 4, PHOTO_DELETE = 5 };                    /* a file's Options: Share, Rename, Details, Select, Delete */
static void choose(unsigned row) {for(unsigned i=0;i<row;i++)press(K_DOWN);press(K_OK);}
int main(void)
{
 snprintf(root,sizeof root,"%s",getenv("FLIP_FILE_ROOT"));assert(root[0]);
 put("Alpha.txt","alpha");put("Beta.txt","beta");put("Gamma.txt","gamma");put("Delta.txt","delta");mkdir(at("Folder"),0700);
 char outside[640];snprintf(outside,sizeof outside,"%s/../outside.txt",root);FILE *o=fopen(outside,"w");assert(o);fputs("private",o);fclose(o);
 plat_init();shell_init();apps_start();files_open();settle();press(K_OK);assert(!strcmp(page_top()->title,"Phone storage"));

 /* Options: Share, Rename, Details, Select, Delete; a folder has none. */
 assert(!strcmp(focused(),"Folder") && !text(lv_screen_active(),"Options"));
 press(K_SOFT_LEFT);assert(!strcmp(page_top()->title,"Phone storage"));
 options_for("Alpha.txt");assert(lv_obj_get_child_count(page_top()->list)==5);
 assert(text(page_top()->list,"Share") && text(page_top()->list,"Rename") && text(page_top()->list,"Details") &&
        text(page_top()->list,"Select") && text(page_top()->list,"Delete"));

 /* Details */
 choose(2);assert(!strcmp(page_top()->title,"Details") && text(page_top()->root,"Alpha.txt") && text(page_top()->root,"TXT") && text(page_top()->root,"5 B"));
 press(K_BACK);assert(!strcmp(page_top()->title,"Phone storage") && !strcmp(focused(),"Alpha.txt"));

 /* Delete: OK does nothing, Cancel keeps the file, the left key deletes and the neighbour takes the focus. */
 options_for("Alpha.txt");choose(DELETE);assert(!strcmp(page_top()->title,"Delete file?") && text(page_top()->root,"Alpha.txt"));
 press(K_OK);assert(!strcmp(page_top()->title,"Delete file?") && exists("Alpha.txt"));
 press(K_SOFT_RIGHT);assert(!strcmp(page_top()->title,"Phone storage") && exists("Alpha.txt"));
 options_for("Alpha.txt");choose(DELETE);press(K_BACK);assert(exists("Alpha.txt"));
 options_for("Alpha.txt");choose(DELETE);press(K_SOFT_LEFT);
 assert(!exists("Alpha.txt") && !strcmp(page_top()->title,"Phone storage") && !text(page_top()->list,"Alpha.txt") && !strcmp(focused(),"Beta.txt"));
 assert(exists("Beta.txt") && exists("Gamma.txt") && exists("Delta.txt") && exists("Folder"));

 /* Replaced while the dialog is open: the new file is not the one the user chose. */
 options_for("Beta.txt");choose(DELETE);unlink(at("Beta.txt"));put("Beta.txt","someone else's newer file");
 press(K_SOFT_LEFT);assert(exists("Beta.txt"));
 /* Changed in place (same inode, new size): also left alone. */
 options_for("Beta.txt");choose(DELETE);put("Beta.txt","grown after the menu opened");press(K_SOFT_LEFT);assert(exists("Beta.txt"));
 /* Same inode and same timestamp, different size: the size alone must stop it. */
 {struct stat was;assert(!stat(at("Beta.txt"),&was));options_for("Beta.txt");choose(DELETE);put("Beta.txt","x");
  struct timespec times[2]={was.st_atim,was.st_mtim};assert(!utimensat(AT_FDCWD,at("Beta.txt"),times,0));
  press(K_SOFT_LEFT);assert(exists("Beta.txt"));}
 /* A different file with the same size and the same timestamp: the inode alone must stop it. */
 {struct stat was;assert(!stat(at("Beta.txt"),&was));options_for("Beta.txt");choose(DELETE);
  put("Beta.new","y");struct timespec times[2]={was.st_atim,was.st_mtim};assert(!utimensat(AT_FDCWD,at("Beta.new"),times,0));
  assert(!rename(at("Beta.new"),at("Beta.txt")));press(K_SOFT_LEFT);assert(exists("Beta.txt"));}
 /* Same inode and same size, newer timestamp: the time alone must stop it. */
 {options_for("Beta.txt");choose(DELETE);struct timespec times[2]={{.tv_sec=2000000000},{.tv_sec=2000000000}};
  assert(!utimensat(AT_FDCWD,at("Beta.txt"),times,0));press(K_SOFT_LEFT);assert(exists("Beta.txt"));}
 /* Subsecond timestamp changes in the same second must also invalidate a selection. */
 {struct stat was;assert(!stat(at("Beta.txt"),&was));options_for("Beta.txt");choose(DELETE);
  struct timespec times[2]={was.st_atim,was.st_mtim};times[1].tv_nsec=was.st_mtim.tv_nsec==123456789?123456790:123456789;
  assert(!utimensat(AT_FDCWD,at("Beta.txt"),times,0));press(K_SOFT_LEFT);assert(exists("Beta.txt"));}
 /* Swapped for a link that points outside the storage root. */
 options_for("Gamma.txt");choose(DELETE);unlink(at("Gamma.txt"));assert(!symlink(outside,at("Gamma.txt")));
 press(K_SOFT_LEFT);assert(exists("Gamma.txt") && !access(outside,F_OK));unlink(at("Gamma.txt"));put("Gamma.txt","gamma");
 /* Direct calls with paths outside the roots, a folder or a missing file do nothing. */
 page_t *before=page_top();file_delete(outside,"Delete file?",NULL);settle();
 if(page_top()!=before){press(K_SOFT_LEFT);}
 assert(!access(outside,F_OK));
 file_delete(at("Folder"),"Delete file?",NULL);file_delete(at("Missing.txt"),"Delete file?",NULL);file_details(at("Folder"));settle();
 assert(page_top()==before && exists("Folder"));
 /* Failed write: the folder is read-only (skipped when running as root, who is not stopped by it). */
 if(geteuid()){
  press(K_BACK);press(K_OK);options_for("Delta.txt");choose(DELETE);chmod(root,0500);press(K_SOFT_LEFT);chmod(root,0700);
  assert(exists("Delta.txt") && !strcmp(page_top()->title,"Phone storage"));
 }

 /* Rename: keeps the extension, refuses bad names and never replaces another file. */
 press(K_BACK);press(K_OK);options_for("Delta.txt");choose(1);assert(!strcmp(page_top()->title,"Rename"));
 lv_obj_t *field=lv_group_get_focused(page_top()->group);assert(!strcmp(lv_textarea_get_text(field),"Delta"));
 lv_textarea_set_text(field,"Gamma");press(K_OK);assert(!strcmp(page_top()->title,"Rename") && exists("Delta.txt"));     /* name taken */
 FILE *g=fopen(at("Gamma.txt"),"r");char kept[16]="";assert(g && fgets(kept,sizeof kept,g));fclose(g);assert(!strcmp(kept,"gamma"));
 lv_textarea_set_text(field,"../up");press(K_OK);assert(!strcmp(page_top()->title,"Rename"));
 lv_textarea_set_text(field,".hidden");press(K_OK);assert(!strcmp(page_top()->title,"Rename"));
 lv_textarea_set_text(field,"   ");press(K_OK);assert(!strcmp(page_top()->title,"Rename") && exists("Delta.txt"));
 lv_textarea_set_text(field," Walk ");press(K_OK);
 assert(!strcmp(page_top()->title,"Phone storage") && exists("Walk.txt") && !exists("Delta.txt") && !strcmp(focused(),"Walk.txt"));
 /* Leaving Rename without saving changes nothing. */
 options_for("Walk.txt");choose(1);field=lv_group_get_focused(page_top()->group);lv_textarea_set_text(field,"");press(K_BACK);
 assert(!strcmp(page_top()->title,"Phone storage") && exists("Walk.txt"));
 /* Replaced while Rename is open. */
 options_for("Walk.txt");choose(1);field=lv_group_get_focused(page_top()->group);unlink(at("Walk.txt"));put("Walk.txt","other");
 lv_textarea_set_text(field,"Stolen");press(K_OK);assert(exists("Walk.txt") && !exists("Stolen.txt"));
 /* A filesystem lacking NOREPLACE must never use a racy overwrite fallback. */
 setenv("FLIPUI_RENAME_PLAIN","1",1);put("Card.txt","card");
 press(K_BACK);press(K_OK);options_for("Card.txt");choose(1);field=lv_group_get_focused(page_top()->group);
 lv_textarea_set_text(field,"Gamma");press(K_OK);assert(!strcmp(page_top()->title,"Rename") && exists("Card.txt"));
 g=fopen(at("Gamma.txt"),"r");kept[0]=0;assert(g && fgets(kept,sizeof kept,g));fclose(g);assert(!strcmp(kept,"gamma"));
 lv_textarea_set_text(field,"Trip");press(K_OK);assert(!strcmp(page_top()->title,"Rename") && !exists("Trip.txt") && exists("Card.txt"));
 assert(text(lv_display_get_layer_top(plat_main_display()),"Rename unavailable"));press(K_BACK);unsetenv("FLIPUI_RENAME_PLAIN");
 /* A completed mutation whose sync fails is shown as changed, with a visible failure, never retried. */
 put("Sync.txt","sync");press(K_BACK);press(K_OK);options_for("Sync.txt");choose(1);
 field=lv_group_get_focused(page_top()->group);lv_textarea_set_text(field,"Synced");setenv("FLIPUI_FILE_SYNC_FAIL","1",1);press(K_OK);
 assert(exists("Synced.txt") && !exists("Sync.txt") && text(lv_display_get_layer_top(plat_main_display()),"Storage sync failed"));
 options_for("Synced.txt");choose(DELETE);press(K_SOFT_LEFT);
 assert(!exists("Synced.txt") && text(lv_display_get_layer_top(plat_main_display()),"Storage sync failed"));unsetenv("FLIPUI_FILE_SYNC_FAIL");
 /* The photo viewer uses the same actions and closes only after actual deletion. */
 put("Photo.jpg","synthetic");media_view_gallery(at("Photo.jpg"));settle();assert(!strcmp(page_top()->title,"Photo"));
 press(K_SOFT_LEFT);assert(lv_obj_get_child_count(page_top()->list)==6 && text(page_top()->list,"Set wallpaper") &&
        text(page_top()->list,"Set as contact photo") && text(page_top()->list,"Mark as favourite"));   /* Share, Details, those three, Delete */
 choose(1);assert(!strcmp(page_top()->title,"Details"));press(K_BACK);
 press(K_SOFT_LEFT);choose(PHOTO_DELETE);press(K_SOFT_RIGHT);assert(exists("Photo.jpg") && !strcmp(page_top()->title,"Photo"));
 press(K_SOFT_LEFT);choose(PHOTO_DELETE);put("Photo.jpg","changed after confirmation");press(K_SOFT_LEFT);
 assert(exists("Photo.jpg") && !strcmp(page_top()->title,"Photo"));
 press(K_SOFT_LEFT);choose(PHOTO_DELETE);press(K_SOFT_LEFT);assert(!exists("Photo.jpg") && strcmp(page_top()->title,"Photo"));
 press(K_POWER);shell_shutdown();plat_shutdown();unlink(outside);
 puts("File actions: details, cancel, delete, rename, changed/replaced files and storage boundary: OK");return 0;
}
