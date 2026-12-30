/* Keypad file picker, bounded media viewer and voice-note review. */
#define _GNU_SOURCE
#include "flipui.h"
#include "../tools/flip-ui-hook.h"
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

enum media_mode { PICKER, VIEWER, RECORDER };
struct media;
struct media_entry { char *row, *f[6]; struct media *owner; };
struct media {
    struct media *next;
    page_t *page;
    enum media_mode mode;
    unsigned refs, count, offset, side;
    bool loading, ready, playing, paused, recording, saving, delivered, zoom, more, audio_pending, audio_started, capture_started, video_eof, audio_waiting, gallery_source, pictures, pause_wanted;
    bool picture_viewer;          /* opened to show pictures (Gallery, a photo): its page is black whatever it holds, loading and failure included */
    bool keeper;                  /* the Recorder app: a recording is kept when it stops (stock SoundRecorder), not attached */
    int way;       /* the picker's next rows: 1 a deeper folder, -1 the one above, 0 the same */
    int control;   /* the pause (1) or resume (2) sent for control_session and not yet answered */
    char path[512], name[512], kind[80], title_kind[8], filter[16], token[33], audio_session[33], control_session[33], audio[512], image_path[512], record_path[512];
    char root[512];
    lv_obj_t *list, *label, *clock, *progress, *viewport, *picture, *loader;
    char order[12], previous[512], following[512];
    char **photos, **photo_names; unsigned photo_count, photo_index, collection_index, collection_total;
    bool navigation_pending, navigation_ready; int queued_step;
    lv_timer_t *timer, *frames;
    struct media_entry *entries;
    media_pick_cb selected; void *user;
    lv_image_dsc_t image;
    unsigned char *pixels, *back;
    int video_fd;
    pid_t video_pid;
    size_t used;
    long long started, elapsed, due, until_next;
    unsigned duration, frames_shown;
};
static struct media *all_media;
static void picker_load(struct media *c);
static void media_toggle(page_t *p);
static void recorder_options(page_t *p);
static struct media *viewer_open(const char *path, const char *name, bool pictures);
static void viewer_prepare(struct media *c);
static void viewer_step(struct media *c, int direction);
static void viewer_queue(struct media *c);
static void control_send(struct media *c, bool pause);

void media_display_name(const char *name, char *out, unsigned size)
{
    const char *base = strrchr(name, '/'); base = base ? base + 1 : name;
    int year, month, day, hour, minute, second;
    if(sscanf(base,"Photo_%4d%2d%2d_%2d%2d%2d",&year,&month,&day,&hour,&minute,&second)==6 &&
       year>=1970 && year<=2200 && month>=1 && month<=12 && day>=1 && day<=31 && hour>=0 && hour<24 && minute>=0 && minute<60) {
        struct tm local={.tm_year=year-1900,.tm_mon=month-1,.tm_mday=day,.tm_hour=hour,.tm_min=minute};
        if(base[21]=='Z'){time_t utc=timegm(&local);localtime_r(&utc,&local);}
        char date[64];strftime(date,sizeof date,shell_24_hour_time()?"%b %d, %H:%M":"%b %d, %I:%M %p",&local);
        snprintf(out,size,"Photo\n%s",date);return;
    }
    if (sscanf(base, "Voice note %d-%d-%d %d.%d.%d", &year, &month, &day, &hour, &minute, &second) == 6 ||
        sscanf(base, "Voice_note_%d-%d-%d_%d.%d.%d", &year, &month, &day, &hour, &minute, &second) == 6) {
        if (year >= 1970 && year <= 2200 && month >= 1 && month <= 12 && day >= 1 && day <= 31 && hour >= 0 && hour < 24 && minute >= 0 && minute < 60) {
            struct tm local = {.tm_year = year-1900, .tm_mon = month-1, .tm_mday = day, .tm_hour = hour, .tm_min = minute};
            char date[64]; strftime(date, sizeof date, shell_24_hour_time() ? "%b %d, %H:%M" : "%b %d, %I:%M %p", &local);
            snprintf(out, size, "Voice note\n%s", date); return;
        }
    }
    snprintf(out, size, "%s", base);
}

static void record_stop(struct media *c)
{
    const char *name = strrchr(c->record_path, '/');
    if (name) {
        char marker[600], stem[192]; snprintf(stem, sizeof stem, "%s", name + 1);
        char *dot = strrchr(stem, '.'); if (dot) *dot = 0;
        mkdir("/var/lib/flip/media", 0700); mkdir("/var/lib/flip/media/Recordings", 0700);
        snprintf(marker, sizeof marker, "/var/lib/flip/media/Recordings/.%s.wav.stop", stem);
        int fd = open(marker, O_CREAT | O_WRONLY | O_CLOEXEC, 0600); if (fd >= 0) close(fd);
    }
    if (c->audio_session[0]) plat_audio_control_session(c->audio_session, "record-stop\n", NULL, NULL);
    c->audio_session[0] = 0;
}

static void video_stop(struct media *c)
{
    if (c->frames) lv_timer_pause(c->frames);
    if (c->video_fd >= 0) { close(c->video_fd); c->video_fd = -1; }
    if (c->video_pid > 0) { kill(-c->video_pid, SIGKILL); kill(c->video_pid, SIGKILL); waitpid(c->video_pid, NULL, 0); c->video_pid = 0; }
    c->used = 0; c->video_eof = false;
}

static void entries_free(struct media *c)
{
    for (unsigned i = 0; i < c->count; i++) free(c->entries[i].row);
    free(c->entries); c->entries = NULL; c->count = 0;
}

static void release(struct media *c)
{
    if (--c->refs) return;
    LIST_UNLINK(all_media, c);
    if (c->token[0]) {
        char path[128];
        const char *files[] = {"image.bgra", "audio.wav", "text.txt"};
        for (unsigned i = 0; i < 3; i++) { snprintf(path, sizeof path, "/run/flip-media/%s/%s", c->token, files[i]); unlink(path); }
        snprintf(path, sizeof path, "/run/flip-media/%s", c->token); rmdir(path);
    }
    if (c->record_path[0] && !c->delivered) {
        unlink(c->record_path);
        const char *name = strrchr(c->record_path, '/');
        if (name) {
            char raw[600], encoded[600], stem[192];
            snprintf(stem, sizeof stem, "%s", name + 1); char *dot = strrchr(stem, '.'); if (dot) *dot = 0;
            snprintf(raw, sizeof raw, "/var/lib/flip/media/Recordings/.%s.wav", stem);
            snprintf(encoded, sizeof encoded, "/var/lib/flip/media/Recordings/.%s.m4a", stem);
            unlink(raw); unlink(encoded);
            strncat(raw, ".stop", sizeof raw - strlen(raw) - 1); unlink(raw);
        }
    }
    lv_image_cache_drop(&c->image);
    free(c->pixels); free(c->back); entries_free(c);
    for(unsigned i=0;i<c->photo_count;i++){free(c->photos[i]);free(c->photo_names[i]);}
    free(c->photos);free(c->photo_names);free(c);
}

static void run(struct media *c, const char *const argv[], job_cb callback)
{
    c->refs++;
    /* Page destruction cancels these explicitly and receives completion, so
     * every callback reference is released even during Home/Back. */
    job_run_argv(argv, callback, c, true);
}

static void destroy(page_t *p)
{
    struct media *c = p->ctx;
    c->page = NULL;
    if (c->timer) { lv_timer_delete(c->timer); c->timer = NULL; }
    if (c->frames) { lv_timer_delete(c->frames); c->frames = NULL; }
    video_stop(c);
    bool was_playing = c->playing || c->audio_pending;
    bool was_recording = c->recording;
    char session[33]; memcpy(session, c->audio_session, sizeof session);
    c->audio_session[0] = 0;
    job_cancel_user(c);
    if (session[0] && (was_playing || was_recording))
        plat_audio_control_session(session, was_playing ? "media-stop\n" : "record-stop\n", NULL, NULL);
    release(c);
}

static struct media *create(enum media_mode mode, const char *title)
{
    struct media *c = calloc(1, sizeof *c);
    if (!c) { shell_toast("Memory unavailable"); return NULL; }
    c->page = page_push(title);
    if (!c->page) { free(c); return NULL; }
    c->mode = mode; c->refs = 1; c->video_fd = -1;
    c->next = all_media; all_media = c;
    c->page->ctx = c; c->page->on_destroy = destroy;
    return c;
}

static void picker_selected(lv_event_t *e)
{
    struct media_entry *entry = lv_event_get_user_data(e);
    struct media *c = entry->owner;
    if (c->loading) return;
    if (!strcmp(entry->f[1], "directory")) {
        if (!c->path[0]) snprintf(c->root, sizeof c->root, "%s", entry->f[0]);
        snprintf(c->path, sizeof c->path, "%s", entry->f[0]); c->offset = 0; c->way = 1;
        picker_load(c); return;
    }
    if (c->selected) c->selected(entry->f[0], c->user);
    if (page_top() == c->page) page_pop();
}

static void picker_earlier(lv_event_t *e)
{
    struct media *c = lv_event_get_user_data(e);
    if (c->loading) return;
    c->offset = c->offset >= 50 ? c->offset - 50 : 0; picker_load(c);
}
static void picker_more(lv_event_t *e)
{
    struct media *c = lv_event_get_user_data(e);
    if (c->loading) return;
    c->offset += 50; picker_load(c);
}

static void picker_loaded(int status, const char *output, void *user)
{
    struct media *c = user;
    if (!c->page) { release(c); return; }
    c->loading = false; c->more = false; page_set_pending(c->page, false);
    page_way_shown(c->list, &c->way);
    lv_obj_clean(c->list); entries_free(c);
    c->entries = calloc(52, sizeof *c->entries);
    if (c->offset) list_item(c->page, c->list, LV_SYMBOL_UP, "Previous", picker_earlier, c);
    while (!status && c->entries && *output && c->count < 52) {
        const char *end = strchr(output, '\n'); if (!end) break;
        char *row = strndup(output, (size_t)(end - output)); output = end + 1;
        struct media_entry *entry = &c->entries[c->count];
        if (!row || !page_fields(row, entry->f, false)) { free(row); continue; }
        if (!strcmp(entry->f[1], "meta")) { c->more = !strcmp(entry->f[2], "1"); free(row); continue; }
        entry->row = row; entry->owner = c; c->count++;
        const char *icon = !strcmp(entry->f[1], "directory") ? LV_SYMBOL_DIRECTORY :
            !strncmp(entry->f[1], "image/", 6) ? LV_SYMBOL_IMAGE : !strncmp(entry->f[1], "video/", 6) ? LV_SYMBOL_VIDEO :
            !strncmp(entry->f[1], "audio/", 6) ? LV_SYMBOL_AUDIO : LV_SYMBOL_FILE;
        char name[256]; media_display_name(entry->f[3], name, sizeof name);
        list_item(c->page, c->list, icon, name, picker_selected, entry);
    }
    if (c->more) list_item(c->page, c->list, LV_SYMBOL_DOWN, "More", picker_more, c);
    if (!c->count) page_empty(c->list, status ? "Files unavailable" : "No files");
    page_set_softkeys(c->page, "", c->count || c->offset || c->more ? "Open" : "", "Back");
    release(c);
}

static void picker_load(struct media *c)
{
    if (c->loading) return;
    c->loading = true; page_set_pending(c->page, true);
    char offset[24]; snprintf(offset, sizeof offset, "%u", c->offset);
    const char *argv[] = {"flip-media", "list", c->filter, c->path, offset, NULL};
    run(c, argv, picker_loaded);
}

static bool picker_key(page_t *p, int code)
{
    struct media *c = p->ctx;
    if (c->loading) return false;
    if (code != K_BACK && code != K_SOFT_RIGHT) return false;
    if (!c->path[0]) return false;
    if (!strcmp(c->path, c->root)) c->path[0] = c->root[0] = 0;
    else { char *slash = strrchr(c->path, '/'); if (slash) *slash = 0; }
    c->offset = 0; c->way = -1; picker_load(c); return true;
}

void media_pick(const char *kind, media_pick_cb selected, void *user)
{
    struct media *c = create(PICKER, !strcmp(kind, "images") ? "Images" : !strcmp(kind, "videos") ? "Videos" : !strcmp(kind, "audio") ? "Audio" : "Files");
    if (!c) return;
    snprintf(c->filter, sizeof c->filter, "%s", kind);
    c->selected = selected; c->user = user;
    c->page->on_key = picker_key;
    c->list = page_list(c->page);
    picker_load(c);
}

bool media_favourite(const char *path)
{
    const char *root=getenv("FLIP_MEDIA_ROOT");char file[PATH_MAX],real[PATH_MAX],line[PATH_MAX+2];
    if(!path || !realpath(path,real) || snprintf(file,sizeof file,"%s/.favourites",root?root:"/var/lib/flip/media")>=(int)sizeof file)return false;
    FILE *f=fopen(file,"r");if(!f)return false;
    bool found=false;
    for(unsigned n=0;!found && n<2000 && fgets(line,sizeof line,f);n++){line[strcspn(line,"\n")]=0;found=!strcmp(line,real);}
    fclose(f);return found;
}
static void favourite_done(int status,const char *output,void *user)
{
    (void)output;(void)user;
    if(status)shell_toast("Could not save");
    gallery_favourites_changed();
}
static void favourite_set(const char *path,bool on)
{
    const char *argv[]={"flip-media","favourite",path,on?"on":"off",NULL};job_run_argv(argv,favourite_done,NULL,true);
}
static void favourite_on(void *user) {favourite_set(user,true);}
static void favourite_off(void *user) {favourite_set(user,false);}
struct page_option media_favourite_option(const char *path)
{
    return media_favourite(path)?(struct page_option){LV_SYMBOL_MINUS,"Remove as favourite",favourite_off}:
                                 (struct page_option){LV_SYMBOL_PLUS,"Mark as favourite",favourite_on};
}
/* Options of a photo opened from the Gallery: the shared menu; Share first. */
static void viewer_share(void *user) { apps_share_file(user); }
static void viewer_details(void *user) {file_details(user);}
static void viewer_deleted(void)
{
    for(struct media *c=all_media;c;c=c->next)
        if(c->page==page_top() && c->mode==VIEWER && c->gallery_source){page_pop();return;}
}
static const char *viewer_delete_question = "Delete photo?";   /* set as the (modal) Options menu opens */
static void viewer_delete(void *user)          /* the item as it is shown (a voice note's date), not its file name */
{
    const char *base=strrchr(user,'/');char shown[160];media_display_name(base?base+1:user,shown,sizeof shown);
    const char *line=strchr(shown,'\n');
    file_delete_after(user,viewer_delete_question,line?line+1:shown,viewer_deleted);
}
/* A stored item's Options (Gallery, Files): Share, Details, Set wallpaper and Set as contact photo for a picture only,
 * Delete. */
static void viewer_options(page_t *p)
{
    struct media *c = p->ctx; if (!c || !c->path[0] || c->loading) return;
    bool picture = !strncmp(c->kind, "image/", 6);
    viewer_delete_question = picture ? "Delete photo?" : !strcmp(c->title_kind, "voice") ? "Delete voice note?" : "Delete file?";
    struct page_option items[6]; unsigned n = 0;
    items[n++] = (struct page_option){LV_SYMBOL_UPLOAD,"Share",viewer_share};
    items[n++] = (struct page_option){LV_SYMBOL_LIST,"Details",viewer_details};
    if (picture) items[n++] = (struct page_option){LV_SYMBOL_IMAGE,"Set wallpaper",wallpaper_photo};
    if (picture) items[n++] = (struct page_option){LV_SYMBOL_IMAGE,"Set as contact photo",contacts_photo_choose};
    if (picture && (!strcmp(c->order,"gallery") || !strcmp(c->order,"favourites"))) items[n++] = media_favourite_option(c->path);
    items[n++] = (struct page_option){LV_SYMBOL_TRASH,"Delete",viewer_delete};
    page_options_file(items, n, c->path);
}
/* The viewer's keys follow from its state alone, so a label is shown exactly when its key acts: Save and the
 * centre action only for content that loaded; Options (a collection's file actions) whenever nothing is loading. */
static void viewer_softkeys(struct media *c)
{
    bool playable = !strncmp(c->kind, "audio/", 6) || !strncmp(c->kind, "video/", 6) || !strcmp(c->kind, "image/gif");
    bool still = !strncmp(c->kind, "image/", 6) && !playable;
    const char *middle = !c->ready ? "" : playable ? (!c->playing ? "Play" : c->paused ? "Resume" : "Pause") : still ? (c->zoom ? "Fit" : "Zoom") : "";
    page_set_softkeys(c->page, c->loading ? "" : c->gallery_source ? "Options" : c->ready ? "Save" : "", middle, "Back");
}
static void viewer_title(struct media *c)
{
    if(c->collection_total) snprintf(c->page->title,sizeof c->page->title,"Photo %u/%u",c->collection_index,c->collection_total);
    else snprintf(c->page->title,sizeof c->page->title,"Photo");
    viewer_softkeys(c);
}
static void neighbors_loaded(int status,const char *output,void *user)
{
    struct media *c=user;
    if(!c->page){release(c);return;}
    c->navigation_pending=false;c->navigation_ready=false;
    char *row=strdup(output),*f[6],*end=NULL;
    if(row)row[strcspn(row,"\r\n")]=0;
    if(!status && row && page_fields(row, f, false) && !strcmp(f[0],c->path) && !strcmp(f[1],"neighbors")) {
        unsigned long index=strtoul(f[2],&end,10);bool valid=f[2][0] && !*end;
        unsigned long total=strtoul(f[3],&end,10);valid=valid && f[3][0] && !*end && index && index<=total && total<=8192;
        for(unsigned i=4;i<6;i++)valid=valid && (!f[i][0] || (f[i][0]=='/' && strlen(f[i])<sizeof c->path && strcmp(f[i],c->path)));
        valid=valid && (index==1?!f[4][0]:!!f[4][0]) && (index==total?!f[5][0]:!!f[5][0]);
        if(valid){
            c->collection_index=index;c->collection_total=total;
            snprintf(c->previous,sizeof c->previous,"%s",f[4]);snprintf(c->following,sizeof c->following,"%s",f[5]);
            c->navigation_ready=true;viewer_title(c);
        }
    }
    free(row);viewer_queue(c);release(c);
}
void media_view_collection(const char *path,const char *name,const char *order)
{
    if(strcmp(order,"gallery") && strcmp(order,"files") && strcmp(order,"favourites"))return;
    struct media *c=viewer_open(path,name,true);if(!c)return;
    snprintf(c->order,sizeof c->order,"%s",order);c->gallery_source=true;c->page->on_left=viewer_options;
    c->navigation_pending=true;viewer_title(c);
    const char *argv[]={"flip-media","neighbors",c->path,c->order,NULL};run(c,argv,neighbors_loaded);
}
void media_view_gallery(const char *path){media_view_collection(path,"Photo","gallery");}

static void save_done(int status, const char *output, void *user)
{
    (void)output; (void)user;
    shell_toast_outcome(status ? "Not saved" : "Saved");
}
static void save_file(page_t *p)
{
    struct media *c = p->ctx;
    if (!c->ready) return;
    int opened = open(c->path, O_RDONLY | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
    struct stat info;
    int source = opened >= 0 && !fstat(opened, &info) && S_ISREG(info.st_mode) && info.st_size <= 512LL*1024*1024 ? fcntl(opened, F_DUPFD, 3) : -1;
    if (opened >= 0) close(opened);
    if (source < 0) { shell_toast("Not saved"); return; }
    char descriptor[24]; snprintf(descriptor, sizeof descriptor, "%d", source);
    const char *argv[] = {"flip-media", "save", "--fd", descriptor, c->path, c->name, NULL};
    /* The child owns an inherited source FD: Save can finish after Back, a
     * UI restart or deletion of the original MMS. It publishes atomically. */
    job_run_argv(argv, save_done, NULL, true);
    close(source);
}

static void clock_update(struct media *c)
{
    if (c->audio_waiting && c->playing) { lv_label_set_text(c->clock, c->paused ? "0:00" : "Starting"); return; }
    long long ms = c->elapsed + (c->playing && !c->paused ? plat_now_ms() - c->started : 0);
    if (ms < 0) ms = 0;
    if (c->duration) lv_label_set_text_fmt(c->clock, "%u:%02u / %u:%02u", (unsigned)(ms/60000), (unsigned)(ms/1000%60), c->duration/60000, c->duration/1000%60);
    else lv_label_set_text_fmt(c->clock, "%u:%02u", (unsigned)(ms/60000), (unsigned)(ms/1000%60));
}
static void player_clock(lv_timer_t *timer) { clock_update(lv_timer_get_user_data(timer)); }

static void audio_done(int status, const char *output, void *user)
{
    struct media *c = user;
    c->audio_pending = c->pause_wanted = false;
    if (c->page && c->audio_waiting) {
        c->audio_waiting = false; c->started = plat_now_ms(); c->due = c->started + 100;
        if (c->frames && c->playing && !c->paused) lv_timer_resume(c->frames);
    }
    bool pause_expired = c->page && c->playing && c->paused && strstr(output, "ERROR pause timeout") != NULL;
    if (pause_expired) {
        c->audio_started = false;
        c->audio_session[0] = 0;
    } else if (c->page && c->playing && c->video_fd < 0) {
        bool was_paused = c->paused;
        if (!was_paused) c->elapsed += plat_now_ms() - c->started;
        c->playing = c->paused = false;
        c->audio_session[0] = 0;
        if (c->timer) lv_timer_pause(c->timer);
        viewer_softkeys(c);
        if (status && !was_paused) shell_toast("Playback unavailable");
        clock_update(c);
    } else if (c->page && c->playing) {
        c->audio_session[0] = 0;
        if (c->paused && status) {
            video_stop(c); c->playing = c->paused = false;
            if (c->timer) lv_timer_pause(c->timer);
            viewer_softkeys(c); clock_update(c);
        } else if (!c->paused && status) shell_toast("Audio unavailable");
    }
    release(c);
}

static void audio_progress(int status, const char *output, void *user)
{
    (void)status; struct media *c = user;
    if (!c->page || !c->audio_waiting) return;
    const char *started = strstr(output, "PLAYING "); if (!started) return;
    c->audio_waiting = false; c->started = strtoll(started+8, NULL, 10); c->due = c->started+100;
    if (c->frames && c->playing) lv_timer_resume(c->frames);
    clock_update(c);
    if (c->pause_wanted && c->playing && !c->control) control_send(c, true);   /* Pause pressed while it started */
    c->pause_wanted = false;
}

static void audio_start(struct media *c)
{
    if (!c->audio[0] || c->audio_pending) return;
    if (!plat_random_token(c->audio_session)) { shell_toast("Audio unavailable"); return; }
    c->audio_started = true;
    char offset[24]; snprintf(offset, sizeof offset, "%u", (unsigned)c->elapsed);
    const char *argv[] = {"flip-audio-native", "--session", c->audio_session, "playat", offset, c->audio, NULL};
    c->audio_pending = true; c->audio_waiting = true; c->pause_wanted = false;
    if (c->frames) lv_timer_pause(c->frames);
    c->refs++; job_run_argv_progress(argv, audio_done, audio_progress, c, true);
}

static void video_tick(lv_timer_t *timer)
{
    struct media *c = lv_timer_get_user_data(timer);
    if (!c->page || !c->playing || c->paused || c->video_fd < 0) return;
    size_t size = 208 * 208 * 4;
    if (c->video_eof && plat_now_ms() < c->due) return;
    if (c->used == size && plat_now_ms() < c->due) return;
    while (c->used < size) {
        ssize_t n = c->video_eof ? 0 : read(c->video_fd, c->back + c->used, size - c->used);
        if (n < 0 && (errno == EAGAIN || errno == EINTR)) return;
        if (n <= 0) {
            if (c->frames_shown && !c->used && plat_now_ms() < c->due) { c->video_eof = true; return; }
            if (!c->frames_shown || c->used) shell_toast("Video unavailable");
            c->elapsed += plat_now_ms() - c->started; c->playing = c->paused = false;
            video_stop(c);
            if (c->audio_session[0]) plat_audio_control_session(c->audio_session, "media-stop\n", NULL, NULL);
            c->audio_session[0] = 0;
            if (c->timer) lv_timer_pause(c->timer);
            viewer_softkeys(c); clock_update(c); return;
        }
        c->used += (size_t)n;
    }
    if (plat_now_ms() < c->due) return;
    lv_image_cache_drop(&c->image);
    unsigned char *old = c->pixels; c->pixels = c->back; c->back = old;
    c->image.data = c->pixels; c->used = 0;
    if (!c->frames_shown) { c->started = plat_now_ms(); c->elapsed = 0; c->due = c->started; }
    c->due += 100; /* Keep the original10fps grid; timer jitter must not accumulate. */
    lv_image_set_src(c->picture, &c->image); lv_obj_invalidate(c->picture);
    c->frames_shown++;
    if (!c->audio_started && c->audio[0]) audio_start(c);
}

static bool video_start(struct media *c)
{
    int fds[2]; if (pipe2(fds, O_CLOEXEC)) return false;
    pid_t child = fork();
    if (!child) {
        setsid(); dup2(fds[1], 1); close(fds[0]); close(fds[1]);
        int null = open("/dev/null", O_RDWR); if (null < 0 || dup2(null, 0) < 0 || dup2(null, 2) < 0) _exit(127);
        /* the parser, as its own user, gets the file opened here and writes the frames into the pipe */
        int file = open(c->path, O_RDONLY | O_NOCTTY | O_NONBLOCK | O_CLOEXEC); if (file < 0) _exit(127);
        char *argv[] = {"flip-ffmpeg", "-v", "error", "-nostdin", "-threads", "1", "-filter_threads", "1", "-max_alloc", "33554432",
            "-protocol_whitelist", "fd", "-fd", "3", "-i", "fd:", "-map", "0:v:0", "-an", "-sn", "-t", "600", "-vf",
            "scale=208:208:force_original_aspect_ratio=decrease:flags=bilinear,pad=208:208:(ow-iw)/2:(oh-ih)/2:color=black,fps=10",
            "-pix_fmt", "bgra", "-c:v", "rawvideo", "-threads", "1", "-f", "rawvideo", "pipe:1", NULL};
        ui_hook_parse(argv, file, null);
    }
    close(fds[1]);
    if (child < 0) { close(fds[0]); return false; }
    c->video_pid = child; c->video_fd = fds[0]; fcntl(fds[0], F_SETFL, O_NONBLOCK);
    c->used = 0; c->due = plat_now_ms(); c->frames_shown = 0;
    if (!c->frames) c->frames = lv_timer_create(video_tick, 16, c);
    else lv_timer_resume(c->frames);
    return true;
}

static void pause_applied(struct media *c)
{
    c->paused = true;
    c->until_next = c->due > plat_now_ms() ? c->due - plat_now_ms() : 0;
    if (!c->audio_waiting) c->elapsed += plat_now_ms() - c->started;
    if (c->frames) lv_timer_pause(c->frames);
    if (c->timer) lv_timer_pause(c->timer);
    viewer_softkeys(c); clock_update(c);
}
static void resume_applied(struct media *c)
{
    c->paused = false;
    c->started = plat_now_ms(); c->due = c->started + c->until_next;
    if (c->frames && !c->audio_waiting) lv_timer_resume(c->frames);
    if (c->timer) lv_timer_resume(c->timer);
    viewer_softkeys(c);
}
static void playback_ended(struct media *c)
{
    video_stop(c); c->playing = c->paused = false; c->audio_session[0] = 0;
    if (c->timer) lv_timer_pause(c->timer);
    viewer_softkeys(c); clock_update(c);
}
/* The paused session ended in the daemon (pause bound, replaced): Resume starts it again where it stopped. */
static void audio_restart(struct media *c)
{
    c->paused = false; c->started = plat_now_ms(); c->due = c->started + c->until_next;
    audio_start(c);
    if (c->audio_pending) { if (c->timer) lv_timer_resume(c->timer); } else c->paused = true;
    viewer_softkeys(c);
}
static void control_done(int status, const char *output, void *user)
{
    struct media *c = user;
    int control = c->control; c->control = 0;
    /* Only the answer for the session still shown moves the screen. Every path that ends, replaces or cancels a
     * session (destroy, viewer_step, media_interrupt, audio_done, video_tick, playback_ended) clears audio_session
     * first. */
    if (control && !strcmp(c->control_session, c->audio_session)) {
        enum plat_audio_reply reply = plat_audio_reply(status, output);
        if (reply == PLAT_AUDIO_ERR) shell_toast("Audio unavailable");
        else if (control == 1) { if (reply == PLAT_AUDIO_OK) pause_applied(c); else playback_ended(c); }
        else if (reply == PLAT_AUDIO_OK) resume_applied(c);
        else if (c->video_fd >= 0) playback_ended(c);
        else { c->audio_started = false; c->audio_session[0] = 0; if (!c->audio_pending) audio_restart(c); }
    }
    release(c);
}
static void control_send(struct media *c, bool pause)
{
    c->control = pause ? 1 : 2; c->refs++;
    memcpy(c->control_session, c->audio_session, sizeof c->control_session);
    plat_audio_control_session(c->audio_session, pause ? "pause\n" : "resume\n", control_done, c);
}

static void media_toggle(page_t *p)
{
    struct media *c = p->ctx;
    if (!c->ready) return;
    bool video = !strncmp(c->kind, "video/", 6) || !strcmp(c->kind, "image/gif");
    if (!strncmp(c->kind, "image/", 6) && !video) {
        c->zoom = !c->zoom;
        lv_obj_set_size(c->picture, c->zoom ? 640 : 208, c->zoom ? 640 : 208);
        /* LVGL updates STRETCH scale on source/alignment changes, not size
         * changes. Refresh after layout, then zoom into the image's centre. */
        lv_obj_update_layout(c->picture);
        lv_image_set_src(c->picture,&c->image);
        lv_obj_scroll_to(c->viewport,c->zoom ? 216:0,c->zoom ? 216:0,LV_ANIM_OFF);
        viewer_softkeys(c); return;
    }
    if (!video && strncmp(c->kind, "audio/", 6)) return;
    if (c->playing) {
        /* The screen follows the daemon: it changes in control_done, on the acknowledged reply. One control is
         * in flight at a time and keys meanwhile are taken, not queued; nothing here waits for the reply. */
        if (c->control) return;
        if (!c->paused) {
            if (c->audio_started && c->audio_waiting) c->pause_wanted = true;   /* sent once it plays */
            else if (c->audio_started) control_send(c, true);
            else pause_applied(c);
        } else if (c->audio[0] && !c->audio_started && !video) {
            if (!c->audio_pending) audio_restart(c);
        } else if (c->audio_started && !c->audio_waiting) control_send(c, false);
        else resume_applied(c);
        return;
    }
    if (c->audio_pending) return;
    c->elapsed = 0; c->started = plat_now_ms(); c->paused = false; c->audio_started = false;
    if (video && !video_start(c)) { shell_toast("Video unavailable"); return; }
    c->playing = true;
    if (!video) {
        audio_start(c);
        if (!c->audio_pending) { c->playing = false; return; }
    }
    if (c->playing) lv_timer_resume(c->timer);
    viewer_softkeys(c);
}

static bool viewer_key(page_t *p, int code)
{
    struct media *c = p->ctx;
    if (code == K_OK) { media_toggle(p); return true; }
    if (!c->zoom && (code==K_LEFT || code==K_RIGHT) && (c->order[0] || c->photo_count || c->navigation_pending)) {viewer_step(c,code==K_LEFT?-1:1);return true;}
    if (c->zoom && (code == K_LEFT || code == K_RIGHT || code == K_UP || code == K_DOWN)) {
        lv_obj_scroll_by(c->viewport, code == K_LEFT ? 48 : code == K_RIGHT ? -48 : 0,
                         code == K_UP ? 48 : code == K_DOWN ? -48 : 0, LV_ANIM_ON); return true;
    }
    if ((!strncmp(c->kind, "text/", 5) || !strcmp(c->kind, "application/json") || !strcmp(c->kind, "application/xml")) && (code == K_UP || code == K_DOWN)) {
        page_text_file_scroll(c->label, code == K_UP ? -48 : 48); return true;       /* a text file: all of it */
    }
    return false;
}

/* A viewer owns just the decoded current image and a bounded neighbor window.
 * Decode jobs finish before a move; repeat keys retain at most one latest move. */
static void viewer_content_clear(struct media *c)
{
    video_stop(c);
    if(c->timer){lv_timer_delete(c->timer);c->timer=NULL;}
    if(c->frames){lv_timer_delete(c->frames);c->frames=NULL;}
    lv_obj_clean(c->page->root);c->label=c->clock=c->viewport=c->picture=c->loader=NULL;
    lv_image_cache_drop(&c->image);memset(&c->image,0,sizeof c->image);
    free(c->pixels);free(c->back);c->pixels=c->back=NULL;
    c->ready=c->zoom=c->playing=c->paused=c->pictures=false;
    page_picture_surface(c->page,c->picture_viewer);
}
static void viewer_step(struct media *c,int direction)
{
    if(c->loading || c->navigation_pending){c->queued_step=direction;return;}
    if(!c->navigation_ready){shell_toast("Navigation unavailable");return;}
    char path[512],name[512];
    if(c->photo_count){
        int next=(int)c->photo_index+direction;if(next<0 || (unsigned)next>=c->photo_count)return;
        c->photo_index=next;c->collection_index=next+1;
        snprintf(path,sizeof path,"%s",c->photos[next]);snprintf(name,sizeof name,"%s",c->photo_names[next]);
    }else{
        snprintf(path,sizeof path,"%s",direction<0?c->previous:c->following);if(!path[0])return;
        const char *base=strrchr(path,'/');snprintf(name,sizeof name,"%s",base?base+1:path);
    }
    if(c->playing || c->audio_pending){
        char session[33]; memcpy(session, c->audio_session, sizeof session); c->audio_session[0] = 0;
        video_stop(c);
        if (session[0]) plat_audio_control_session(session, "media-stop\n", NULL, NULL);
        page_t *page=c->page;c->page=NULL;job_cancel_user(c);c->page=page;
        c->playing=c->paused=false;if(c->timer)lv_timer_pause(c->timer);
    }
    snprintf(c->path,sizeof c->path,"%s",path);snprintf(c->name,sizeof c->name,"%s",name);
    viewer_prepare(c);
    if(c->order[0]){
        c->navigation_pending=true;c->navigation_ready=false;c->collection_index=c->collection_total=0;viewer_title(c);
        const char *argv[]={"flip-media","neighbors",c->path,c->order,NULL};run(c,argv,neighbors_loaded);
    }else viewer_title(c);
}
static void viewer_queue(struct media *c)
{
    if(c->loading || c->navigation_pending || !c->queued_step)return;
    int step=c->queued_step;c->queued_step=0;viewer_step(c,step);
}
static void prepared(int status, const char *output, void *user)
{
    struct media *c = user;
    if (!c->page) { release(c); return; }
    c->loading = false; viewer_content_clear(c);
    char *row = strdup(output), *f[6];
    if (row) row[strcspn(row, "\r\n")] = 0;
    if (status || !row || !page_fields(row, f, false)) {
        page_empty(c->page->root,"Media unavailable"); viewer_softkeys(c); free(row); viewer_queue(c);release(c); return;
    }
    snprintf(c->kind, sizeof c->kind, "%s", f[0]);
    snprintf(c->image_path, sizeof c->image_path, "%s", f[1]);
    snprintf(c->audio, sizeof c->audio, "%s", f[2]); c->duration = (unsigned)strtoul(f[3], NULL, 10);
    bool visual = !strncmp(c->kind, "image/", 6) || !strncmp(c->kind, "video/", 6);
    c->pictures=visual;
    page_picture_surface(c->page,visual);
    if (visual) {
        lv_obj_set_flex_align(c->page->root,LV_FLEX_ALIGN_CENTER,LV_FLEX_ALIGN_CENTER,LV_FLEX_ALIGN_CENTER);
        c->side = !strncmp(c->kind, "image/", 6) && strcmp(c->kind, "image/gif") ? 640 : 208;
        size_t size = c->side * c->side * 4;
        c->pixels = malloc(size); c->back = c->side == 208 ? malloc(size) : NULL;
        FILE *file = fopen(c->image_path, "rb");
        bool valid = file && c->pixels && (c->side != 208 || c->back) && fread(c->pixels, 1, size, file) == size;
        if (file) fclose(file);
        if (!valid) { viewer_content_clear(c);page_empty(c->page->root, "Image unavailable");viewer_softkeys(c);free(row);viewer_queue(c);release(c);return; }
        c->image.header.magic = LV_IMAGE_HEADER_MAGIC; c->image.header.cf = LV_COLOR_FORMAT_ARGB8888;
        c->image.header.w = c->image.header.h = c->side; c->image.header.stride = c->side * 4;
        c->image.data_size = size; c->image.data = c->pixels;
        c->picture = page_picture(c->page->root, 208, 208, &c->image, true); c->viewport = lv_obj_get_parent(c->picture);
    } else if (!strncmp(c->kind, "text/", 5) || !strcmp(c->kind, "application/json") || !strcmp(c->kind, "application/xml")) {
        c->label = page_text_file(c->page->root, c->image_path);
    } else {
        lv_obj_set_flex_align(c->page->root, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
        if (!strncmp(c->name, "Voice note", 10) || !strncmp(c->name, "Voice_note_", 11)) microphone_icon(c->page->root);
        else {
            page_text_role(page_label(c->page->root, !strncmp(c->kind, "audio/", 6) ? LV_SYMBOL_AUDIO : LV_SYMBOL_FILE, &lv_font_montserrat_48), PAGE_TEXT_CENTRED);
        }
        char friendly[256]; media_display_name(c->name, friendly, sizeof friendly);
        const char *shown=friendly;
        if(!strncmp(c->name,"Voice note",10) || !strncmp(c->name,"Voice_note_",11)) {
            char *date=strchr(friendly,'\n');shown=date?date+1:"";
        }
        page_text_role(page_label(c->page->root, shown, NULL), PAGE_TEXT_CENTRED);
    }
    bool playable = !strncmp(c->kind, "audio/", 6) || !strncmp(c->kind, "video/", 6) || !strcmp(c->kind, "image/gif");
    if (playable) {
        c->clock = page_text_role(page_label(c->page->root, "0:00", NULL), PAGE_TEXT_CENTRED);
        c->timer = lv_timer_create(player_clock, 250, c); lv_timer_pause(c->timer); clock_update(c);
    }
    c->ready = true;
    viewer_softkeys(c);
    free(row); viewer_queue(c);release(c);
}

/* ------------------------------------------------------------ inline audio (shared by every screen) */
static struct {
    char path[512], token[33], audio[512];
    unsigned duration, generation; int state; long long started;
    media_inline_cb changed; void *user; lv_timer_t *timer;
} inline_audio;
static void inline_report(void)
{
    unsigned elapsed = inline_audio.state == 2 ? (unsigned)(plat_now_ms() - inline_audio.started) : 0;
    if (inline_audio.duration && elapsed > inline_audio.duration) elapsed = inline_audio.duration;
    if (inline_audio.changed) inline_audio.changed(inline_audio.user, inline_audio.state, elapsed, inline_audio.duration);
}
static void inline_tick(lv_timer_t *timer) { (void)timer; if (inline_audio.state == 2) inline_report(); }
static void inline_cleanup(void)
{
    if (!inline_audio.token[0]) return;
    const char *cache=getenv("FLIP_MEDIA_CACHE");if(!cache)cache="/run/flip-media";
    char path[1024]; snprintf(path, sizeof path, "%s/%s/audio.wav",cache,inline_audio.token); unlink(path);
    snprintf(path, sizeof path, "%s/%s",cache,inline_audio.token); rmdir(path);
    inline_audio.token[0] = 0;
}
const char *media_inline_path(void) { return inline_audio.path; }   /* still set while the final "stopped" report runs */
void media_inline_stop(void)
{
    if (!inline_audio.state) return;
    char session[33]; memcpy(session, inline_audio.token, sizeof session);
    inline_audio.state = 0; inline_audio.generation++;
    job_cancel_user(&inline_audio);
    if (session[0]) plat_audio_control_session(session, "media-stop\n", NULL, NULL);
    if (inline_audio.timer) {lv_timer_delete(inline_audio.timer);inline_audio.timer=NULL;}
    inline_report(); inline_cleanup(); inline_audio.changed = NULL; inline_audio.path[0] = 0;
}
static void inline_finished(int status, const char *output, void *user)
{
    (void)output; if (user != &inline_audio || !inline_audio.state) return;
    if (status) shell_toast("Playback unavailable");
    inline_audio.state = 0; if (inline_audio.timer) {lv_timer_delete(inline_audio.timer);inline_audio.timer=NULL;}
    inline_report(); inline_cleanup(); inline_audio.changed = NULL; inline_audio.path[0] = 0;
}
static void inline_playing(int status, const char *output, void *user)
{
    (void)status; if (user != &inline_audio || inline_audio.state != 1) return;
    const char *started = strstr(output, "PLAYING "); if (!started) return;
    inline_audio.state = 2; inline_audio.started = strtoll(started + 8, NULL, 10);
    if (!inline_audio.timer) inline_audio.timer = lv_timer_create(inline_tick, 500, NULL);
    lv_timer_resume(inline_audio.timer); inline_report();
}
static void inline_prepared(int status, const char *output, void *user)
{
    if (user != &inline_audio || inline_audio.state != 1) return;
    char *row = strdup(output), *f[6]; if (row) row[strcspn(row, "\r\n")] = 0;
    if (status || !row || !page_fields(row, f, false) || !f[2][0] || strlen(f[2]) >= sizeof inline_audio.audio) {
        free(row); shell_toast("Playback unavailable"); inline_audio.state = 0; inline_report(); inline_cleanup();
        inline_audio.changed = NULL; inline_audio.path[0] = 0; return;
    }
    snprintf(inline_audio.audio, sizeof inline_audio.audio, "%s", f[2]);
    inline_audio.duration = (unsigned)strtoul(f[3], NULL, 10); free(row);
    const char *argv[] = {"flip-audio-native", "--session", inline_audio.token, "playat", "0", inline_audio.audio, NULL};
    job_run_argv_progress(argv, inline_finished, inline_playing, &inline_audio, true);
}
void media_inline_toggle(const char *path, media_inline_cb changed, void *user)
{
    if(!path || !path[0])return;
    bool same = inline_audio.state && !strcmp(inline_audio.path, path);
    media_interrupt();
    if (same || strlen(path) >= sizeof inline_audio.path) return;
    if (!plat_random_token(inline_audio.token)) { shell_toast("Playback unavailable"); return; }
    snprintf(inline_audio.path, sizeof inline_audio.path, "%s", path);
    inline_audio.changed = changed; inline_audio.user = user; inline_audio.state = 1; inline_audio.duration = 0;
    inline_audio.generation++; inline_report();
    const char *argv[] = {"flip-media", "prepare", inline_audio.path, inline_audio.token, NULL};
    job_run_argv(argv, inline_prepared, &inline_audio, true);
}

static void viewer_prepare(struct media *c)
{
    c->loading=true;c->ready=false;c->zoom=false;
    viewer_softkeys(c);
    c->loader=page_loading(c->page->root);lv_obj_add_flag(c->loader,LV_OBJ_FLAG_FLOATING);lv_obj_center(c->loader);
    const char *argv[]={"flip-media","prepare",c->path,c->token,NULL};run(c,argv,prepared);
}
static struct media *viewer_open(const char *path,const char *name,bool pictures)
{
    if(!path || path[0]!='/' || strlen(path)>=512){shell_toast("Media unavailable");return NULL;}
    bool voice = name && (!strncmp(name, "Voice note", 10) || !strncmp(name, "Voice_note_", 11));
    struct media *c = create(VIEWER, voice ? "Voice note" : name && name[0] ? name : "Attachment");
    if (!c) return NULL;
    snprintf(c->title_kind, sizeof c->title_kind, "%s", voice ? "voice" : "");
    snprintf(c->path, sizeof c->path, "%s", path);
    snprintf(c->name, sizeof c->name, "%s", name && name[0] ? name : strrchr(path, '/') ? strrchr(path, '/') + 1 : path);
    if (!plat_random_token(c->token)) { page_pop(); shell_toast("Media unavailable"); return NULL; }
    c->page->on_key = viewer_key; c->page->on_left = save_file;
    c->pictures = c->picture_viewer = pictures; page_picture_surface(c->page,pictures);
    viewer_prepare(c);return c;
}
void media_view(const char *path,const char *name){(void)viewer_open(path,name,false);}
/* A file in storage (Files): its Options (Share, Details, Delete), not Save, which is for attachments. */
void media_view_stored(const char *path,const char *name)
{
    struct media *c=viewer_open(path,name,false);if(!c)return;
    c->gallery_source=true;c->page->on_left=viewer_options;
}
static bool viewer_photos_attach(struct media *c,const struct media_photo *photos,unsigned count,unsigned selected)
{
    if(!photos || !count || count>100 || selected>=count)return false;
    char **paths=calloc(count,sizeof *paths),**names=calloc(count,sizeof *names);unsigned done=0;
    for(;paths && names && done<count;done++){
        const char *path=photos[done].path,*name=photos[done].name;
        if(!path || path[0]!='/' || strlen(path)>=512)break;
        paths[done]=strdup(path);names[done]=strdup(name?name:strrchr(path,'/')+1);
        if(!paths[done] || !names[done])break;
    }
    if(done==count){c->photos=paths;c->photo_names=names;c->photo_count=count;c->photo_index=selected;
        c->collection_index=selected+1;c->collection_total=count;c->navigation_ready=true;viewer_title(c);return true;}
    for(unsigned i=0;i<count;i++){if(paths)free(paths[i]);if(names)free(names[i]);}free(paths);free(names);
    return false;
}
void media_view_photos(const struct media_photo *photos,unsigned count,unsigned selected)
{
    if(!photos || !count || count>100 || selected>=count)return;
    struct media *c=viewer_open(photos[selected].path,photos[selected].name,true);if(!c)return;
    if(!viewer_photos_attach(c,photos,count,selected)){page_pop();shell_toast("Media unavailable");}
}
static void message_photos_loaded(int status,const char *output,void *user)
{
    struct media *c=user;if(!c->page){release(c);return;}
    c->navigation_pending=false;char *rows=strdup(output),*cursor=rows;struct media_photo photos[100];unsigned count=0,selected=100;
    while(!status && cursor && *cursor && count<100){
        char *line=strsep(&cursor,"\n"),*f[6];if(!page_fields(line, f, false) || strncmp(f[1],"image/",6) || f[4][0]!='/')continue;
        if(!strcmp(f[4],c->path))selected=count;
        photos[count++]=(struct media_photo){f[4],f[3]};
    }
    if(selected<count && !viewer_photos_attach(c,photos,count,selected))shell_toast("Navigation unavailable");
    free(rows);viewer_queue(c);release(c);
}
void media_view_message(const char *path,const char *name,const char *id)
{
    if(!id || !id[0] || strlen(id)>64)return;
    struct media *c=viewer_open(path,name,true);if(!c)return;
    c->navigation_pending=true;
    const char *argv[]={"flip-message","parts-ui",id,NULL};run(c,argv,message_photos_loaded);
}

static void recorder_tick(lv_timer_t *timer)
{
    struct media *c = lv_timer_get_user_data(timer);
    if (!c->recording) return;
    c->elapsed = plat_now_ms() - c->started;
    lv_label_set_text_fmt(c->clock, "%u:%02u", (unsigned)(c->elapsed/60000), (unsigned)(c->elapsed/1000%60));
    lv_bar_set_value(c->progress, (int)(c->elapsed/1000), LV_ANIM_ON);
}

static void recorded(int status, const char *output, void *user)
{
    struct media *c = user;
    c->recording = c->saving = false;
    c->audio_session[0] = 0;
    if (c->timer) lv_timer_pause(c->timer);
    if (c->page) {
        const char *cursor = output;
        while (!status && *cursor) {
            const char *end = strchr(cursor, '\n'); if (!end) break;
            char *row = strndup(cursor, (size_t)(end-cursor)), *f[6]; cursor = end+1;
            if (row && page_fields(row, f, false) && !strcmp(f[1], "audio/mp4")) c->elapsed = strtoll(f[5], NULL, 10);
            free(row);
        }
        lv_label_set_text_fmt(c->clock, "%u:%02u", (unsigned)(c->elapsed/60000), (unsigned)(c->elapsed/1000%60));
        c->ready = status == 0;
        lv_label_set_text(c->label,status?"Recording unavailable":"");
        page_set_softkeys(c->page,status?"":"Options",status?"Record":"Attach","Back");
        if (c->keeper) {                      /* kept where it is (Recordings): ready for the next one */
            if (!status) shell_toast_outcome("File has been saved");
            c->ready = false; c->record_path[0] = 0;
            page_set_softkeys(c->page, "Recordings", "Record", "Back");
        }
    }
    release(c);
}

static void recording_progress(int status, const char *output, void *user)
{
    (void)status; struct media *c = user;
    if (!c->page || c->saving || c->capture_started) return;
    const char *started = strstr(output, "STARTED ");
    if (!started) return;
    c->started = strtoll(started + 8, NULL, 10); c->capture_started = true;
    lv_label_set_text(c->label, "Recording"); lv_timer_resume(c->timer);
}

static void recorder_start(struct media *c)
{
    if (c->saving) return;
    if (c->record_path[0]) unlink(c->record_path);
    char stamp[64]; time_t now = time(NULL); struct tm local; localtime_r(&now, &local);
    strftime(stamp, sizeof stamp, "Voice note %Y-%m-%d %H.%M.%S", &local);
    snprintf(c->record_path, sizeof c->record_path, "/var/lib/flip/media/Recordings/%s.m4a", stamp);
    for (unsigned i = 2; i < 1000 && access(c->record_path, F_OK) == 0; i++)
        snprintf(c->record_path, sizeof c->record_path, "/var/lib/flip/media/Recordings/%s (%u).m4a", stamp, i);
    if (!plat_random_token(c->audio_session)) { lv_label_set_text(c->label, "Recording unavailable"); return; }
    c->recording = true; c->ready = false; c->elapsed = 0; c->capture_started = false;
    lv_label_set_text(c->clock, "0:00"); lv_label_set_text(c->label, "Starting"); lv_bar_set_value(c->progress, 0, LV_ANIM_OFF);
    page_set_softkeys(c->page, "", "Stop", "Back");
    const char *argv[] = {"flip-media", "record", "--session", c->audio_session, c->record_path, NULL};
    c->refs++; job_run_argv_progress(argv, recorded, recording_progress, c, true);
}

static void recorder_redo(page_t *p) { struct media *c = p->ctx; if (c->ready && !c->saving && !c->recording) recorder_start(c); }
static void recorder_attach(page_t *p)
{
    struct media *c = p->ctx;
    if (!c->ready) { page_pop(); return; }
    c->delivered = true;
    if (c->selected) c->selected(c->record_path, c->user);
    if (page_top() == p) page_pop();
}
static void recorder_play_selected(lv_event_t *event)
{
    (void)event;page_pop();struct media *c=page_top()->ctx;media_view(c->record_path,"Voice note");
}
static void recorder_redo_selected(lv_event_t *event) {(void)event;page_pop();recorder_redo(page_top());}
static void recorder_options(page_t *page)
{
    struct media *c=page->ctx;if(!c->ready || c->saving)return;
    page_t *p=page_push("Options");if(!p)return;lv_obj_t *list=page_list(p);
    list_item(p,list,LV_SYMBOL_PLAY,"Play",recorder_play_selected,NULL);
    list_item(p,list,LV_SYMBOL_REFRESH,"Redo",recorder_redo_selected,NULL);
    page_set_softkeys(p,"","Select","Back");
}
static void recorder_discard(void *owner)
{
    if (page_top() == owner) page_pop();
}

static bool recorder_key(page_t *p, int code)
{
    struct media *c = p->ctx;
    if (code == K_BACK || code == K_SOFT_RIGHT) {
        if (!c->recording && !c->saving && !c->ready) return false;
        page_confirm(p->title, "Discard recording?", "Discard", recorder_discard, p);
        return true;
    }
    if (code != K_OK) return false;
    if (c->recording) {
        record_stop(c); c->recording = false; c->saving = true;
        lv_timer_pause(c->timer); lv_label_set_text(c->label, "Saving"); page_set_softkeys(p, "", "", "Back");
    } else if (c->ready) recorder_attach(p);
    else if (!c->saving) recorder_start(c);
    return true;
}

static struct media *recorder_open(const char *title, media_pick_cb selected, void *user)
{
    struct media *c = create(RECORDER, title);
    if (!c) return NULL;
    c->selected = selected; c->user = user;
    c->page->on_key=recorder_key;c->page->on_left=recorder_options;
    lv_obj_set_flex_align(c->page->root, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    microphone_icon(c->page->root);
    c->label = page_text_role(page_label(c->page->root, "", NULL), PAGE_TEXT_CENTRED);
    c->clock = page_text_role(page_label(c->page->root, "0:00", NULL), PAGE_TEXT_LARGE | PAGE_TEXT_CENTRED);
    c->progress = page_progress(c->page->root, 120);
    c->timer = lv_timer_create(recorder_tick, 100, c); lv_timer_pause(c->timer);
    page_set_softkeys(c->page, "", "Record", "Back");
    return c;
}
void media_voice(media_pick_cb selected, void *user) { (void)recorder_open("Voice note", selected, user); }

/* The Recorder app (stock TctSoundRecorder "Recorder"): the same recorder, each recording kept in Recordings when it
 * stops ("File has been saved"); the left key lists them in Files (play, rename, share, delete there); Back while
 * recording asks "Discard recording?". */
static void recorder_list(page_t *p) { struct media *c = p->ctx; if (!c->recording && !c->saving) files_open_folder("Recordings"); }
void media_recorder(void)
{
    struct media *c = recorder_open("Recorder", NULL, NULL);
    if (!c) return;
    c->keeper = true;
    c->page->on_left = recorder_list;
    page_set_softkeys(c->page, "Recordings", "Record", "Back");
}

void media_interrupt(void)
{
    camera_interrupt();
    inline_media_suspend();
    for (struct media *c = all_media; c; c = c->next) {
        if (!c->page) continue;
        if (c->playing || c->audio_pending) {
            char session[33]; memcpy(session, c->audio_session, sizeof session); c->audio_session[0] = 0;
            c->playing = c->paused = false; c->elapsed = 0;
            video_stop(c);
            if (session[0]) plat_audio_control_session(session, "media-stop\n", NULL, NULL);
            job_cancel_user(c);
            if (c->timer) lv_timer_pause(c->timer);
            viewer_softkeys(c); clock_update(c);
        }
        if (c->recording) {
            record_stop(c); c->recording = false; c->saving = true;
            lv_timer_pause(c->timer); lv_label_set_text(c->label, "Saving");
            page_set_softkeys(c->page, "", "", "Back");
        }
    }
}

/* Headset unplugged (stock AUDIO_BECOMING_NOISY). The audio owner has paused the sound already (flip-audiod
 * jack_set); a playing viewer shows it paused through its usual acknowledged pause, so Play resumes it, on the
 * loudspeaker. An inline clip has no paused state: it stops. A plug-in changes nothing here. */
void media_headset_changed(int jack)
{
    if (jack) return;
    media_inline_stop();
    for (struct media *c = all_media; c; c = c->next)
        if (c->page && c->playing && !c->paused && !c->control && c->audio_started) media_toggle(c->page);
}

/* The headset button with no call: plays or pauses the audio or video shown on top, as its OK key does. */
bool media_playing(void)
{
    if (inline_audio.state == 2) return true;
    for (struct media *c = all_media; c; c = c->next) if (c->playing && !c->paused) return true;
    return false;
}
bool media_button(void)
{
    page_t *top = page_top();
    for (struct media *c = all_media; c; c = c->next) {
        if (c->page != top || !c->ready) continue;
        if (strncmp(c->kind, "audio/", 6) && strncmp(c->kind, "video/", 6)) return false;
        media_toggle(c->page);
        return true;
    }
    return false;
}
