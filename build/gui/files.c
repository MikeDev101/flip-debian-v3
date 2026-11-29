/* Default file dispatch and bounded keypad browsing. Files are never executed. */
#define _GNU_SOURCE
#include <ctype.h>
#include "flipui.h"
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#define FILE_ROWS 40
struct file_row { char path[PATH_MAX]; char name[256]; bool directory; };
struct file_name { char name[256]; bool directory; };
struct browser {
    char path[PATH_MAX], root[PATH_MAX];
    bool imports;
    unsigned offset, count, total;
    struct file_row rows[FILE_ROWS];
    lv_obj_t *row_obj[FILE_ROWS];
    bool selecting;                 /* stock FileManager "Select file(s)": the shared multi-select, files only */
};
static void browse(const char *path, const char *root, bool imports, unsigned offset);
static void browse_query(const char *path,const char *root,bool imports,unsigned offset,const char *query);
static void roots(bool imports);
static void select_focused(lv_event_t *e);
static void file_search(page_t *p);
static const char *phone_root(void)
{
    const char *value=getenv("FLIP_FILE_ROOT");return value ? value : "/var/lib/flip/media";
}
static bool extension(const char *path, const char *ext)
{
    const char *dot = strrchr(path, '.'); return dot && !strcasecmp(dot + 1, ext);
}
static void destroy(page_t *p) { free(p->ctx); }
/* What a row shows: a photo as itself (the shared thumbnail worker, visible rows only), audio and video as their
 * kind, anything else as a file. By name only: the list never opens a file to draw itself. */
static bool any_extension(const char *name, const char *const *list)
{
    for (; *list; list++) if (extension(name, *list)) return true;
    return false;
}
static const char *const picture_extensions[] = {"jpg", "jpeg", "png", "gif", "bmp", "webp", NULL};
bool files_is_audio(const char *name)          /* by its name, as a row's icon says */
{
    static const char *const audio[] = {"mp3", "m4a", "aac", "ogg", "oga", "opus", "amr", "wav", "flac", NULL};
    return any_extension(name, audio);
}
static const char *row_icon(const struct file_row *row)
{
    static const char *const video[] = {"mp4", "3gp", "webm", "mkv", "ogv", NULL};
    return row->directory ? LV_SYMBOL_DIRECTORY : any_extension(row->name, picture_extensions) ? LV_SYMBOL_IMAGE :
           files_is_audio(row->name) ? LV_SYMBOL_AUDIO : any_extension(row->name, video) ? LV_SYMBOL_VIDEO : LV_SYMBOL_FILE;
}
/* Storage roots: the phone's media folder first, then every microSD mount. */
#define STORAGE_ROOTS 4
static unsigned storage_roots(char roots[STORAGE_ROOTS][PATH_MAX])
{
    unsigned count=0;snprintf(roots[count++],PATH_MAX,"%s",phone_root());
    const char *mount_file=getenv("FLIP_FILE_MOUNTS");
    FILE *mounts=fopen(mount_file ? mount_file : "/proc/self/mountinfo","re");char *line=NULL;size_t capacity=0;
    while (mounts && count<STORAGE_ROOTS && getline(&line,&capacity,mounts)>=0) {
        char *separator=strstr(line," - ");char source[PATH_MAX],filesystem[64],mount[PATH_MAX];
        if (!separator || sscanf(separator+3,"%63s %4095s",filesystem,source)!=2 || strncmp(source,"/dev/mmcblk1",12) ||
            sscanf(line,"%*s %*s %*s %*s %4095s",mount)!=1) continue;
        char *w=mount;                                   /* mountinfo escapes spaces and backslashes as \ooo */
        for (char *r=mount;*r;r++) {
            if (*r=='\\' && r[1]>='0' && r[1]<='7' && r[2]>='0' && r[2]<='7' && r[3]>='0' && r[3]<='7') {
                *w++=(r[1]-'0')*64+(r[2]-'0')*8+r[3]-'0';r+=3;
            } else *w++=*r;
        }
        *w=0;snprintf(roots[count++],PATH_MAX,"%s",mount);
    }
    free(line);if (mounts) fclose(mounts);
    return count;
}
/* File actions shared by Files and Gallery. A file is acted on only if it is still the regular file the user
 * chose (same inode, size and time), named directly inside a storage root; never a folder or a link. */
struct file_action { char path[PATH_MAX]; struct stat seen; void (*deleted)(void); void (*renamed)(const char *path); };
static bool in_storage(const char *directory)
{
    char roots[STORAGE_ROOTS][PATH_MAX],real[PATH_MAX];unsigned count=storage_roots(roots);
    const char *photos=getenv("FLIP_CAMERA_PHOTO_DIR");
    for (unsigned i=0;i<=count;i++) {
        const char *root=i<count ? roots[i] : photos;if (!root || !realpath(root,real)) continue;
        size_t n=strlen(real);
        if (!strncmp(directory,real,n) && (!directory[n] || directory[n]=='/')) return true;
    }
    return false;
}
static struct file_action *action_new(const char *path)
{
    struct file_action *a=calloc(1,sizeof *a);
    if (!a || !path || strlen(path)>=sizeof a->path || !strrchr(path,'/') || lstat(path,&a->seen) || !S_ISREG(a->seen.st_mode)) {
        free(a);shell_toast("File unavailable");return NULL;
    }
    strcpy(a->path,path);return a;
}
/* Directory handle and plain name of the chosen file, or -1 with the reason shown. */
static int action_directory(struct file_action *a,const char **name)
{
    char parent[PATH_MAX],real[PATH_MAX];strcpy(parent,a->path);char *slash=strrchr(parent,'/');*slash=0;
    *name=strrchr(a->path,'/')+1;
    int fd=realpath(parent,real) && in_storage(real) ? open(real,O_RDONLY|O_DIRECTORY|O_CLOEXEC) : -1;struct stat now;
    if (fd<0) {shell_toast_outcome("File unavailable");return -1;}
    if (fstatat(fd,*name,&now,AT_SYMLINK_NOFOLLOW) || !S_ISREG(now.st_mode) || now.st_dev!=a->seen.st_dev ||
        now.st_ino!=a->seen.st_ino || now.st_size!=a->seen.st_size ||
        now.st_mtim.tv_sec!=a->seen.st_mtim.tv_sec || now.st_mtim.tv_nsec!=a->seen.st_mtim.tv_nsec ||
        now.st_ctim.tv_sec!=a->seen.st_ctim.tv_sec || now.st_ctim.tv_nsec!=a->seen.st_ctim.tv_nsec) {
        close(fd);shell_toast_outcome("File changed");return -1;
    }
    return fd;
}
static void action_free(void *user) {free(user);}
static void browser_reload(unsigned focus,const char *name);
static unsigned browser_focus(void);
static void action_sync(int fd)
{
    bool fail=getenv("FLIPUI_MOCK") && getenv("FLIPUI_FILE_SYNC_FAIL");
    if(fail || fsync(fd))shell_toast_outcome("Storage sync failed");
}
static void delete_confirmed(void *user)
{
    struct file_action *a=user;const char *name;int fd=action_directory(a,&name);
    if (fd>=0) {
        unsigned focus=browser_focus();
        if (unlinkat(fd,name,0)) shell_toast_outcome("Could not delete");
        else {action_sync(fd);browser_reload(focus,NULL);if(a->deleted)a->deleted();}
        close(fd);
    }
    free(a);
}
void file_delete(const char *path,const char *question,const char *what)
{file_delete_after(path,question,what,NULL);}
void file_delete_after(const char *path,const char *question,const char *what,void (*deleted)(void))
{
    struct file_action *a=action_new(path);if (!a) return;
    a->deleted=deleted;
    page_confirm_choice(question,what ? what : strrchr(a->path,'/')+1,"Delete",delete_confirmed,action_free,a,true);
}
/* Several files at once (a select mode's Delete): one question naming how many, then each removed as a single delete
 * is (refused if it changed since it was chosen); the outcome says how it went; deleted() runs after. */
struct delete_many { unsigned n; const char *one,*many; void (*deleted)(void); struct file_action *a[]; };
static void delete_many_free(void *user)
{
    struct delete_many *d=user;for (unsigned i=0;i<d->n;i++) free(d->a[i]);free(d);
}
static void delete_many_confirmed(void *user)
{
    struct delete_many *d=user;unsigned gone=0,focus=browser_focus();
    for (unsigned i=0;i<d->n;i++) {
        const char *name;int fd=action_directory(d->a[i],&name);
        if (fd<0) continue;
        if (!unlinkat(fd,name,0)) {gone++;action_sync(fd);}
        close(fd);
    }
    char outcome[48];
    if (gone==d->n) snprintf(outcome,sizeof outcome,"%c%s deleted",toupper((unsigned char)(gone==1 ? d->one : d->many)[0]),(gone==1 ? d->one : d->many)+1);
    else if (gone) snprintf(outcome,sizeof outcome,"Some %s kept",d->many);
    else snprintf(outcome,sizeof outcome,"Could not delete");
    shell_toast_outcome(outcome);
    void (*deleted)(void)=d->deleted;delete_many_free(d);
    browser_reload(focus,NULL);
    if (gone && deleted) deleted();
}
void file_delete_many(const char *const *paths,unsigned n,const char *question,const char *one,const char *many,void (*deleted)(void))
{
    struct delete_many *d=calloc(1,sizeof *d+n*sizeof d->a[0]);if (!d) {shell_toast("Memory unavailable");return;}
    d->one=one;d->many=many;d->deleted=deleted;
    for (unsigned i=0;i<n;i++) if ((d->a[d->n]=action_new(paths[i]))) d->n++;    /* a vanished one is said and left out */
    if (!d->n) {free(d);return;}
    char what[48];snprintf(what,sizeof what,"%u %s",d->n,d->n==1 ? one : many);
    page_confirm_choice(question,what,"Delete",delete_many_confirmed,delete_many_free,d,true);
}
/* A select mode's Delete and Share (Files, Gallery): CHOSEN fills the ticked paths (it says so when there are none). */
void file_selection_delete(unsigned (*chosen)(const char **paths),const char *question,const char *one,const char *many,void (*deleted)(void))
{
    const char *paths[PAGE_PICKS];unsigned n=chosen(paths);
    if (n) file_delete_many(paths,n,question,one,many,deleted);
}
void file_selection_share(unsigned (*chosen)(const char **paths))
{
    const char *paths[PAGE_PICKS];unsigned n=chosen(paths);
    if (n) apps_share_files(paths,n);
}
static void rename_release(void *user) {free(user);}
static void rename_save(void *user,const char *typed)
{
    struct file_action *a=user;const char *old;char name[256],path[PATH_MAX];
    const char *extension_part=strrchr(strrchr(a->path,'/')+1,'.');
    snprintf(name,sizeof name,"%s%s",typed,extension_part && extension_part[1] ? extension_part : "");
    int fd=action_directory(a,&old);if (fd<0) {page_pop();return;}
    bool plain=getenv("FLIPUI_MOCK") && getenv("FLIPUI_RENAME_PLAIN");      /* test hook: unsupported no-replace */
    int result=!strcmp(old,name) ? 0 : plain ? -1 : renameat2(fd,old,fd,name,RENAME_NOREPLACE),error=plain ? EINVAL : errno;
    /* The shipped VFAT driver supports NOREPLACE. exFAT rejects it; plain
     * check-then-rename could overwrite a concurrent creator, so never fall back. */
    if (!result) action_sync(fd);
    close(fd);
    if (result) {shell_toast(error==EEXIST ? "Name already used" : error==EINVAL || error==ENOSYS || error==EOPNOTSUPP ? "Rename unavailable" : "Could not rename");return;}
    void (*renamed)(const char *)=a->renamed;
    snprintf(path,sizeof path,"%.*s/%s",(int)(strrchr(a->path,'/')-a->path),a->path,name);
    page_pop();browser_reload(0,name);
    if (renamed) renamed(path);
}
void file_rename_after(const char *path,void (*renamed)(const char *path))
{
    struct file_action *a=action_new(path);if (!a) return;
    a->renamed=renamed;
    const char *name=strrchr(a->path,'/')+1,*dot=strrchr(name,'.');char stem[256];
    snprintf(stem,sizeof stem,"%.*s",dot && dot!=name ? (int)(dot-name) : (int)strlen(name),name);
    page_name_entry("Rename",stem,rename_save,a,rename_release);
}
static void file_rename(const char *path) {file_rename_after(path,NULL);}
/* Width x height from a PNG or JPEG header; false when the file is neither or is damaged. */
static bool image_size(const char *path,unsigned *width,unsigned *height)
{
    unsigned char head[4096];int fd=open(path,O_RDONLY|O_CLOEXEC|O_NONBLOCK|O_NOFOLLOW);if (fd<0) return false;
    ssize_t n=read(fd,head,sizeof head);close(fd);
    if (n>=24 && !memcmp(head,"\x89PNG\r\n\x1a\n",8)) {
        *width=(unsigned)head[16]<<24|head[17]<<16|head[18]<<8|head[19];*height=(unsigned)head[20]<<24|head[21]<<16|head[22]<<8|head[23];
        return true;
    }
    if (n<4 || head[0]!=0xff || head[1]!=0xd8) return false;
    for (ssize_t i=2;i+9<n && head[i]==0xff;) {
        unsigned marker=head[i+1],length=(unsigned)head[i+2]<<8|head[i+3];
        if (marker>=0xc0 && marker<=0xcf && marker!=0xc4 && marker!=0xc8 && marker!=0xcc) {
            *height=(unsigned)head[i+5]<<8|head[i+6];*width=(unsigned)head[i+7]<<8|head[i+8];return true;
        }
        i+=2+length;
    }
    return false;
}
void file_details(const char *path) { file_details_with(path, NULL, 0); }
void file_details_with(const char *path, const char *const *rows, unsigned pairs)
{
    struct stat st;
    if (lstat(path, &st) || !S_ISREG(st.st_mode)) { shell_toast("File unavailable"); return; }
    page_t *p = page_push("Details"); if (!p) return;
    for (unsigned i = 0; i < pairs; i++) if (rows[2 * i + 1] && rows[2 * i + 1][0]) page_info(p, rows[2 * i], rows[2 * i + 1]);
    const char *name = strrchr(path, '/'), *dot; char size[32], date[32], type[12] = ""; struct tm tm, today; time_t now = time(NULL);
    unsigned width, height;
    name = name ? name + 1 : path; dot = strrchr(name, '.');
    localtime_r(&st.st_mtime, &tm); localtime_r(&now, &today);           /* this year: day and time; older: day and year */
    strftime(date, sizeof date, tm.tm_year == today.tm_year ? "%b %e, %l:%M %p" : "%b %e, %Y", &tm);
    for (char *c = date; *c; c++) if (c[0] == ' ' && c[1] == ' ') memmove(c, c + 1, strlen(c));   /* %e and %l pad with a space */
    if (st.st_size < 1024) snprintf(size, sizeof size, "%lld B", (long long)st.st_size);
    else if (st.st_size < 1024 * 1024) snprintf(size, sizeof size, "%.1f KB", st.st_size / 1024.0);
    else snprintf(size, sizeof size, "%.1f MB", st.st_size / (1024.0 * 1024.0));
    if (dot && dot != name) for (unsigned i = 0; dot[i + 1] && i < sizeof type - 1; i++) type[i] = (dot[i + 1] >= 'a' && dot[i + 1] <= 'z') ? dot[i + 1] - 32 : dot[i + 1];
    page_info(p, "Name", name);
    if (type[0]) page_info(p, "Type", type);
    page_info(p, "Size", size);
    if (image_size(path, &width, &height)) { char pixels[32]; snprintf(pixels, sizeof pixels, "%u x %u", width, height); page_info(p, "Pixels", pixels); }
    page_info(p, "Date", date);
    page_set_softkeys(p, "", "", "Back");
}
void file_open_named(const char *path, const char *name)
{
    /* The extension selects an app; a header must agree before media decoding.
     * O_NONBLOCK/regular-file checks prevent pipes and devices from holding UI. */
    int fd = open(path, O_RDONLY | O_CLOEXEC | O_NONBLOCK);
    struct stat st; unsigned char head[1025]; ssize_t used = -1;
    if (fd >= 0 && !fstat(fd, &st) && S_ISREG(st.st_mode)) used = read(fd, head, sizeof head - 1);
    if (fd >= 0) close(fd);
    if (used < 0) { shell_toast("File unavailable"); return; }
    head[used] = 0;
    const char *type_name=name && name[0] ? name : path;
    if (extension(type_name, "vcf")) {
        const char *text = (const char *)head;
        if (used >= 3 && !memcmp(head, "\xef\xbb\xbf", 3)) text += 3;
        while (*text == '\r' || *text == '\n' || *text == ' ' || *text == '\t') text++;
        if (!strncasecmp(text, "BEGIN:VCARD", 11)) contacts_import(path);
        else shell_toast("No contacts in this file");
        return;
    }
    bool image = (used >= 3 && head[0] == 0xff && head[1] == 0xd8 && head[2] == 0xff &&
                  (extension(type_name,"jpg") || extension(type_name,"jpeg"))) ||
        (used >= 8 && !memcmp(head,"\x89PNG\r\n\x1a\n",8) && extension(type_name,"png")) ||
        (used >= 6 && (!memcmp(head,"GIF87a",6) || !memcmp(head,"GIF89a",6)) && extension(type_name,"gif")) ||
        (used >= 2 && !memcmp(head,"BM",2) && extension(type_name,"bmp")) ||
        (used >= 12 && !memcmp(head,"RIFF",4) && !memcmp(head+8,"WEBP",4) && extension(type_name,"webp"));
    bool media = (used >= 12 && !memcmp(head+4,"ftyp",4) &&
                  (extension(path,"mp4") || extension(path,"3gp") || extension(path,"m4a") || extension(path,"mov"))) ||
        (used >= 12 && !memcmp(head,"RIFF",4) && !memcmp(head+8,"WAVE",4) && extension(path,"wav")) ||
        (used >= 4 && !memcmp(head,"OggS",4) &&
         (extension(path,"ogg") || extension(path,"opus") || extension(path,"oga") || extension(path,"ogv"))) ||
        (used >= 6 && !memcmp(head,"#!AMR",5) && extension(path,"amr")) ||
        (used >= 4 && !memcmp(head,"fLaC",4) && extension(path,"flac")) ||
        (used >= 3 && (!memcmp(head,"ID3",3) || (head[0]==0xff && (head[1]&0xe0)==0xe0)) &&
         (extension(path,"mp3") || extension(path,"aac"))) ||
        (used >= 4 && !memcmp(head,"\x1a\x45\xdf\xa3",4) &&
         (extension(path,"webm") || extension(path,"mkv")));
    bool text = extension(path,"txt") && !memchr(head, 0, (size_t)used);
    if (image || media || text) {
        const char *base = strrchr(path, '/');const char *shown=name && name[0]?name:base?base+1:path;
        char parent[PATH_MAX],real[PATH_MAX];snprintf(parent,sizeof parent,"%s",path);char *slash=strrchr(parent,'/');if(slash)*slash=0;
        bool stored=realpath(parent,real) && in_storage(real);
        if(stored && image)media_view_collection(path,shown,"files");
        else if(stored)media_view_stored(path,shown);
        else media_view(path,shown);
    } else file_details(path);
}
void file_open(const char *path) {file_open_named(path,NULL);}

static int row_compare(const void *left, const void *right)
{
    const struct file_name *a=left, *b=right;
    if (a->directory != b->directory) return a->directory ? -1 : 1;
    int result = strcasecmp(a->name,b->name); return result ? result : strcmp(a->name,b->name);
}
/* Options of a file row (a folder, More and Previous have none): the same menu component as everywhere else. */
static void option_share(void *user) { apps_share_file(user); }
static void option_details(void *user) { file_details(user); }
static void option_rename(void *user) { file_rename(user); }
static void option_delete(void *user) { file_delete(user, "Delete file?", NULL); }
/* ---- stock FileManager "Select file(s)" on the shared multi-select (files; folders are left alone) ---- */
static struct browser *browser_shown(void)
{
    page_t *p=page_top();return p && p->on_search==file_search ? p->ctx : NULL;
}
static void select_softkeys(void)
{
    page_t *p=page_top();struct browser *c=browser_shown();if (!c || !c->selecting) return;
    page_set_softkeys(p,"Options",page_is_selected(lv_group_get_focused(p->group)) ? "Deselect" : "Select","Back");
}
static void select_focused(lv_event_t *e) {(void)e;select_softkeys();}
static void select_end(page_t *p) {(void)p;browser_reload(browser_focus(),NULL);}   /* rebuilt: the rows as they were */
static bool select_key(page_t *p,int code)
{
    if (code==K_BACK) {select_end(p);return true;}
    if (code!=K_OK) return false;
    lv_obj_t *row=lv_group_get_focused(p->group);
    if (row && lv_obj_get_parent(row)==p->list) page_select_toggle(row);
    select_softkeys();return true;
}
static void select_options(page_t *p);
static void option_select(void *user)
{
    (void)user;page_t *p=page_top();struct browser *c=browser_shown();if (!c) return;
    c->selecting=true;p->on_key=select_key;p->on_right=select_end;p->on_left=select_options;   /* also on a folder */
    page_select_mode(p->list,true,"");select_softkeys();
}
/* The ticked files' paths (at most FILE_ROWS); none is said. */
static unsigned selected_paths(const char **paths)
{
    struct browser *c=browser_shown();unsigned n=0;
    for (unsigned i=0;c && i<c->count;i++) if (c->row_obj[i] && page_is_selected(c->row_obj[i])) paths[n++]=c->rows[i].path;
    if (c && !n) shell_toast("No file selected");
    return n;
}
static void select_delete(void *user) {(void)user;file_selection_delete(selected_paths,"Delete files?","file","files",NULL);}
static void select_all(void *user)
{
    (void)user;page_t *p=page_top();if (!browser_shown()) return;
    page_select_all(p->list,page_select_any_unselected(p->list));select_softkeys();
}
static void select_share(void *user) {(void)user;file_selection_share(selected_paths);}
static void select_options(page_t *p)
{
    static const struct page_option share={LV_SYMBOL_UPLOAD,"Share",select_share};
    page_select_options(p->list,select_all,&share,select_delete,NULL);
}
static void file_options(void *user)
{
    const struct file_row *row = user;
    struct browser *shown=browser_shown();
    if (shown && shown->selecting) {select_options(page_top());return;}
    static const struct page_option items[] = {{LV_SYMBOL_UPLOAD, "Share", option_share}, {LV_SYMBOL_EDIT, "Rename", option_rename},
        {LV_SYMBOL_LIST, "Details", option_details}, {LV_SYMBOL_OK, "Select", option_select}, {LV_SYMBOL_TRASH, "Delete", option_delete}};
    page_options_file(items, 5, row->path);
}
static const struct page_row_keys file_keys = {.options = file_options};
static void selected(lv_event_t *e)
{
    const struct file_row *row = lv_event_get_user_data(e);
    page_t *p = page_top(); struct browser *c = p->ctx;
    if (row->directory) browse(row->path,c->root,c->imports,0);
    else file_open(row->path);
}
/* After a file action: rebuild the folder the user is looking at and put the focus where they expect it
 * (the renamed file, or the neighbour of a deleted one). Other pages (Gallery) refresh themselves. */
static unsigned restore_index=UINT_MAX;static char restore_name[256];
static void file_search(page_t *p);
static unsigned browser_focus(void)
{
    page_t *p=page_top();lv_obj_t *focus=p && p->on_search==file_search ? lv_group_get_focused(p->group) : NULL;
    return focus && lv_obj_get_parent(focus)==p->list ? (unsigned)lv_obj_get_index(focus) : 0;
}
static void browser_reload(unsigned focus,const char *name)
{
    page_t *p=page_top();if (!p || p->on_search!=file_search) return;
    struct browser *c=p->ctx;char path[PATH_MAX],root[PATH_MAX],query[25];
    strcpy(path,c->path);strcpy(root,c->root);strcpy(query,p->search);unsigned offset=c->offset;
    if (offset && c->count==1 && !name) offset-=FILE_ROWS;      /* the last row of a later page was deleted */
    restore_index=focus;snprintf(restore_name,sizeof restore_name,"%s",name ? name : "");
    page_pop();browse_query(path,root,false,offset,query);
    restore_index=UINT_MAX;restore_name[0]=0;
}
static void file_search(page_t *p)
{
 struct browser *c=p->ctx;char path[PATH_MAX],root[PATH_MAX],query[25];
 strcpy(path,c->path);strcpy(root,c->root);strcpy(query,p->search);bool imports=c->imports;
 page_pop();browse_query(path,root,imports,0,query);
}
/* More / Previous: the same folder and query, one page of rows later or earlier. */
static void turn(lv_event_t *e)
{
    page_t *p=page_top();struct browser *c=p->ctx;bool later=lv_event_get_user_data(e)!=NULL;
    char path[PATH_MAX],root[PATH_MAX],query[25];strcpy(path,c->path);strcpy(root,c->root);strcpy(query,p->search);
    bool imports=c->imports;unsigned offset=later ? c->offset+FILE_ROWS : c->offset>=FILE_ROWS ? c->offset-FILE_ROWS : 0;
    page_pop();browse_query(path,root,imports,offset,query);
}
static void browse(const char *path,const char *root,bool imports,unsigned offset) {browse_query(path,root,imports,offset,"");}
static void browse_query(const char *path,const char *root,bool imports,unsigned offset,const char *query)
{
    struct browser *c=calloc(1,sizeof *c);
    if (!c) { shell_toast("Memory unavailable");return; }
    snprintf(c->path,sizeof c->path,"%s",path);snprintf(c->root,sizeof c->root,"%s",root);
    c->imports=imports;c->offset=offset;
    /* Bound transient names to2 MiB; full paths exist only for visible rows. */
    struct file_name *entries=NULL; unsigned count=0,cap=0;
    DIR *dir=opendir(path);struct dirent *entry;
    if (!dir) {free(c);shell_toast("Storage unavailable");return;}
    while ((entry=readdir(dir))) {
        if (entry->d_name[0]=='.') continue;
        struct file_name row={0};struct stat info;char full[PATH_MAX];
        if (snprintf(full,sizeof full,"%s/%s",path,entry->d_name)>=(int)sizeof full) continue;
        /* No symlink traversal out of a storage root. */
        if (lstat(full,&info) || (!S_ISDIR(info.st_mode) && !S_ISREG(info.st_mode))) continue;
        row.directory=S_ISDIR(info.st_mode);
        if (imports && !row.directory && !extension(full,"vcf")) continue;
        snprintf(row.name,sizeof row.name,"%s",entry->d_name);
        if (count==cap) {
            unsigned n=cap ? cap*2 : 64;
            if (n>8192) {closedir(dir);free(entries);free(c);shell_toast("Folder too large");return;}
            void *grown=realloc(entries,n*sizeof *entries);
            if (!grown) {closedir(dir);free(entries);free(c);shell_toast("Memory unavailable");return;}
            entries=grown;cap=n;
        }
        entries[count++]=row;
    }
    closedir(dir);
    unsigned matched=0;
    for(unsigned i=0;i<count;i++)if(!query[0] || page_search_matches(entries[i].name,query))entries[matched++]=entries[i];
    count=matched;qsort(entries,count,sizeof *entries,row_compare);
    c->total=count;
    for (unsigned i=offset;i<count && c->count<FILE_ROWS;i++) {
        struct file_row *row=&c->rows[c->count++];row->directory=entries[i].directory;
        strcpy(row->name,entries[i].name);snprintf(row->path,sizeof row->path,"%s/%s",path,entries[i].name);
    }
    free(entries);
    const char *base=strrchr(path,'/');
    page_t *p=page_push(imports ? "Import contacts" : !strcmp(path,root) ?
                       !strcmp(root,phone_root()) ? "Phone storage" : "microSD" : base ? base+1:path);
    if (!p) {free(c);return;}
    p->ctx=c;p->on_destroy=destroy;p->searchable=!imports;p->on_search=file_search;strcpy(p->search,query);
    lv_obj_t *list=page_list(p);
    if (offset) page_select_exclude(list_item(p,list,LV_SYMBOL_UP,"Previous",turn,NULL));
    lv_obj_t *restore=NULL;
    for (unsigned i=0;i<c->count;i++) {
        lv_obj_t *row=list_item(p,list,row_icon(&c->rows[i]),c->rows[i].name,selected,&c->rows[i]);
        if (!c->rows[i].directory && any_extension(c->rows[i].name,picture_extensions)) page_row_picture(row,c->rows[i].path,40,LV_SYMBOL_IMAGE);
        if (!imports && !c->rows[i].directory) page_row_keys(row,&file_keys,&c->rows[i]);
        c->row_obj[i]=row;
        if (c->rows[i].directory || imports) page_select_exclude(row);
        else lv_obj_add_event_cb(row,select_focused,LV_EVENT_FOCUSED,NULL);
        if (restore_name[0] ? !strcmp(restore_name,c->rows[i].name) : restore_index!=UINT_MAX && i+(offset?1:0)<=restore_index) restore=row;
    }
    if (offset+c->count<count) page_select_exclude(list_item(p,list,LV_SYMBOL_DOWN,"More",turn,(void *)1));
    if (!c->count && !query[0]) page_empty(list, imports ? "No contact files" : "No files");
    page_set_softkeys(p,"",c->count || offset ? "Open" : "","Back");
    page_search_refresh(p);
    lv_obj_update_layout(p->root);inline_photos_load(list);             /* the visible photos' pictures */
    if (restore) lv_group_focus_obj(restore);
}
static void storage_selected(lv_event_t *e)
{
    struct file_row *row=lv_event_get_user_data(e);struct browser *c=page_top()->ctx;
    browse(row->path,row->path,c->imports,0);
}
static void roots(bool imports)
{
    struct browser *c=calloc(1,sizeof *c);if (!c) return;
    page_t *p=page_push(imports ? "Import contacts" : "Files");if (!p) {free(c);return;}
    p->ctx=c;p->on_destroy=destroy;c->imports=imports;
    lv_obj_t *list=page_list(p);
    char found[STORAGE_ROOTS][PATH_MAX];unsigned count=storage_roots(found);
    if (!getenv("FLIP_FILE_ROOT")) {mkdir("/var/lib/flip",0700);mkdir(found[0],0700);}
    for (unsigned i=0;i<count;i++) {
        struct file_row *row=&c->rows[c->count++];strcpy(row->path,found[i]);
        list_item(p,list,i ? LV_SYMBOL_SD_CARD : LV_SYMBOL_DIRECTORY,i ? "microSD" : "Phone storage",storage_selected,row);
    }
    page_set_softkeys(p,"","Open","Back");
}
void files_open(void) {roots(false);}
/* One folder of phone storage (NAME under it, made if missing), as Files shows it: the Recorder's list. */
void files_open_folder(const char *name)
{
    char path[PATH_MAX];snprintf(path,sizeof path,"%s/%s",phone_root(),name);
    mkdir(phone_root(),0700);mkdir(path,0700);
    browse(path,phone_root(),false,0);
}
void files_pick_contacts(void) {roots(true);}
