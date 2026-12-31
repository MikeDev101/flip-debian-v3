/* Music: library (Songs, Artists, Albums, Playlists, Folders), Now playing, background playback, outer-display card.
 * The same player, Now playing and card play stations (internet radio); their lists are radio.c's.
 * Rules live in music_core.c (host-tested); this file is screens and effects only. Stock reference: TclMusic
 * (com.android.music) on this phone. Playback: flip-music (a decoder streaming PCM into
 * flip-audiod); library: flip-music-index (one published file, read here, kept current by inotify). */
#define _GNU_SOURCE
#include "flipui.h"
#include "web.h"
#include "music_core.h"
#include "music_volume.h"
#include <limits.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/inotify.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#define MUSIC_ROWS 40                     /* a page of rows, as Files: Previous / More beyond it */
#define MUSIC_WATCHES 4096
#define ROW_PICTURE 40u                   /* an album's picture in its row */
#define NOW_PICTURE 120u                  /* the song's picture on Now playing (stock 130 dp) */

static struct music_library library;
static enum { LIBRARY_NONE, LIBRARY_READY, LIBRARY_UNAVAILABLE } library_state;
static bool index_running, index_dirty, restored;
static unsigned index_waiting;            /* files the last update could not read: no decoder */
static struct music_player player;
static bool player_ready;
static enum music_view queue_view; static char queue_key[PATH_MAX];   /* where the queue came from (resume after restart) */
static int notify_fd = -1, mounts_fd = -1;
static lv_timer_t *index_due, *release_timer, *retry_timer, *clock_timer, *mock_timer;
static long long index_first_event;
static bool heard;                             /* the queue has played; false: only put back at the start */
static char saved_state[4 * PATH_MAX + 512];   /* a playlist key and a path, each escaped (at most twice as long) */

static const char *mock_dir(void) { return getenv("FLIPUI_MOCK"); }
const char *music_data_path(char *out, size_t size, const char *mock_name, const char *variable, const char *fallback)
{
    if (mock_dir()) snprintf(out, size, "%s/%s", mock_dir(), mock_name);
    else snprintf(out, size, "%s", getenv(variable) ? getenv(variable) : fallback);
    return out;
}
static void job_log(const char *line)
{
    const char *path = getenv("FLIPUI_JOB_LOG"); FILE *f = path && mock_dir() ? fopen(path, "a") : NULL;
    if (f) { fprintf(f, "%s\n", line); fclose(f); }
}

/* ------------------------------------------------------------------ screens: registry */
/* A row: its song (or a group's representative song) and its place in the list (a playlist may hold a song twice). */
struct music_row { struct music_list *list; unsigned item, position; };
struct music_list {
    page_t *page; enum music_view view; bool groups, unavailable; char key[PATH_MAX];
    unsigned *items, *entries, count, *shown, shown_count, offset;     /* entries: a playlist's entry of each item */
    struct music_row rows[MUSIC_ROWS];
    struct music_list *next;
};
static struct music_list *lists;
static page_t *home_page, *now_page;
static lv_obj_t *now_title, *now_artist, *now_progress, *now_time, *now_mode, *now_art;
static char now_art_path[PATH_MAX];
/* What a web page plays (web.c) is in Now playing, and has the keys, from when it begins until music does. */
static bool web_shown;
static const struct web_media *now_web(void) { return web_shown ? web_media() : NULL; }
static void lists_refresh(bool library_changed);
static void home_render(void);
static void now_refresh(void);
static void now_open(void);
static void music_rows_refresh(void);

/* ------------------------------------------------------------------ playback effects */
/* One stream at a time, owned by a token minted for this start and never reused (the audio service's stream protocol): every
 * stream-pause / stream-resume / stream-stop carries it, so an answer or a late Stop can only ever reach this
 * stream. `generation` (ours, not the daemon's) drops what an old helper process still reports. */
static struct { pid_t pid; int fd; uintptr_t generation; char token[33], buffer[512]; size_t used; } stream = {0, -1, 0, "", "", 0};
static char station_title[256];           /* what the station says it plays now; "" when nothing plays, or it says nothing */
static char control_owner;                /* the job owner of the pause/resume in flight: cancelled with the stream */
static void station_says(const char *title)
{
    snprintf(station_title, sizeof station_title, "%.*s", (int)sizeof station_title - 1, title);
    now_refresh(); music_rows_refresh();
    if (plat_lid_closed()) outer_draw();
    bt_player_changed();
}
static void stream_lines(void)
{
    char *newline;
    while ((newline = memchr(stream.buffer, '\n', stream.used))) {
        *newline = 0;
        if (!strncmp(stream.buffer, "PLAYING ", 8)) music_stream_playing(&player, atoll(stream.buffer + 8));
        else if (!strncmp(stream.buffer, "STATION ", 8)) radio_heard(music_current(&player), stream.buffer + 8);
        else if (!strncmp(stream.buffer, "TITLE ", 6)) station_says(stream.buffer + 6);
        size_t rest = stream.used - (size_t)(newline + 1 - stream.buffer);
        memmove(stream.buffer, newline + 1, rest); stream.used = rest;
    }
}
static void stream_close(void)
{
    if (stream.fd >= 0) { plat_unwatch_fd(stream.fd); close(stream.fd); stream.fd = -1; }
    stream.used = 0;
}
static void stream_drain(void)
{
    char chunk[128]; ssize_t n;
    while (stream.fd >= 0 && (n = read(stream.fd, chunk, sizeof chunk)) > 0) {
        if (stream.used + (size_t)n > sizeof stream.buffer) stream.used = 0;   /* a line longer than any it sends */
        memcpy(stream.buffer + stream.used, chunk, (size_t)n); stream.used += (size_t)n; stream_lines();
    }
}
static void stream_readable(int fd, short events, void *user)
{
    (void)fd;
    if ((uintptr_t)user != stream.generation) return;
    stream_drain();
    if (events & (POLLHUP | POLLERR)) stream_close();     /* the exit status says how it ended */
}
static void stream_exited(int status, void *user)
{
    if ((uintptr_t)user != stream.generation) return;     /* a stream already given up: reaped, nothing else */
    stream_drain(); stream_close(); stream.pid = 0; station_title[0] = 0;
    job_cancel_user(&control_owner);                    /* its pause or resume answer no longer matters */
    /* flip-music's status is the outcome, one each: played, stopped, broken file, refused by a call or ring, decoder
     * failed after part of it, output failed, service ended (restart), refused by an alert. */
    int how = WIFEXITED(status) ? WEXITSTATUS(status) : MUSIC_END_INTERRUPTED;
    music_stream_ended(&player, how >= 0 && how <= MUSIC_END_ALERT ? (enum music_end)how : MUSIC_END_UNAVAILABLE);
}
/* A preview's "playing". For a station, FLIPUI_MOCK/flip-music.live is what the helper says: its lines, or "#exit N". */
static void mock_playing(lv_timer_t *timer)
{
    mock_timer = NULL;
    if ((uintptr_t)lv_timer_get_user_data(timer) != stream.generation) return;
    char path[600]; FILE *f = music_live(&player) ? fopen(music_data_path(path, sizeof path, "flip-music.live", "FLIPUI_MOCK", ""), "re") : NULL;
    stream.used = f ? fread(stream.buffer, 1, sizeof stream.buffer - 1, f) : 0; stream.buffer[stream.used] = 0;
    if (f) fclose(f);
    int how;
    if (sscanf(stream.buffer, "#exit %d", &how) == 1) { stream.used = 0; music_stream_ended(&player, (enum music_end)how); return; }
    music_stream_playing(&player, plat_now_ms()); stream_lines();
}
static const struct music_song *song_of(const char *path);
static void fx_start(void *context, const char *path, unsigned offset)
{
    (void)context;
    web_shown = false; heard = true;
    if (web_media() && web_media()->state == FWEB_MEDIA_PLAYS) web_media_do(FWEB_MEDIA_PAUSE);     /* one at a time */
    char seek[16], identity[80] = ""; snprintf(seek, sizeof seek, "%u", offset);
    const struct music_song *s = song_of(path);
    if (s) snprintf(identity, sizeof identity, "%llu:%llu:%llu", s->ino, s->size, s->mtime_ns);
    bool live = music_path_live(path);
    station_title[0] = 0; stream.generation++; job_cancel_user(&control_owner);
    if (!plat_random_token(stream.token)) { music_stream_ended(&player, MUSIC_END_UNAVAILABLE); return; }
    /* Host previews have no audio service: the start is logged and "playing" follows. With FLIP_AUDIO_SOCK the
     * real daemon (fake HAL) and the real helper (FLIP_MUSIC_HELPER) are used, as on the phone. */
    bool simulated = mock_dir() && !getenv("FLIP_AUDIO_SOCK");
    if (simulated) {
        char line[800]; snprintf(line, sizeof line, "flip-music %s --session %s %s%s%s", live ? "live" : "play", stream.token, live ? "" : seek, live ? "" : " ", path); job_log(line);
        timer_once(&mock_timer, 60, mock_playing, (void *)stream.generation);
        return;
    }
    const char *helper = mock_dir() && getenv("FLIP_MUSIC_HELPER") ? getenv("FLIP_MUSIC_HELPER") : "flip-music";
    int out[2];
    if (pipe2(out, O_CLOEXEC)) { music_stream_ended(&player, MUSIC_END_UNAVAILABLE); return; }
    pid_t pid = fork();
    if (pid == 0) {
        int null = open("/dev/null", O_RDWR);
        if (null < 0 || dup2(null, 0) < 0 || dup2(out[1], 1) < 0 || dup2(null, 2) < 0) _exit(127);
        setsid();
        if (!mock_dir()) setenv("PATH", "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", 1);
        if (live) execlp(helper, "flip-music", "live", "--session", stream.token, path, (char *)NULL);
        else if (identity[0]) execlp(helper, "flip-music", "play", "--session", stream.token, "--identity", identity, seek, path, (char *)NULL);
        else execlp(helper, "flip-music", "play", "--session", stream.token, seek, path, (char *)NULL);
        _exit(127);
    }
    close(out[1]);
    if (pid < 0) { close(out[0]); music_stream_ended(&player, MUSIC_END_UNAVAILABLE); return; }
    fcntl(out[0], F_SETFL, O_NONBLOCK);
    stream.pid = pid; stream.fd = out[0]; stream.used = 0;
    if (!plat_watch_child(pid, stream_exited, (void *)stream.generation)) {
        kill(-pid, SIGKILL); kill(pid, SIGKILL); waitpid(pid, NULL, 0); stream.pid = 0; stream_close();
        music_stream_ended(&player, MUSIC_END_UNAVAILABLE); return;
    }
    if (!plat_watch_fd(stream.fd, stream_readable, (void *)stream.generation)) stream_close();   /* the exit still reports */
}
static void fx_stop(void *context)
{
    (void)context;
    station_title[0] = 0; stream.generation++;   /* whatever the old stream still says is not heard */
    job_cancel_user(&control_owner);
    /* Scoped: it can only stop the stream this token started, never a newer one (or a voice note, or an alert). */
    plat_audio_control_session(stream.token, "stream-stop\n", NULL, NULL);
    if (stream.pid > 0) { kill(-stream.pid, SIGTERM); kill(stream.pid, SIGTERM); }
    stream.pid = 0; stream_close();
}
static void control_done(int status, const char *output, void *user)
{
    (void)user;
    if (status == 130) return;            /* cancelled: the stream it was for was stopped or replaced */
    enum plat_audio_reply reply = plat_audio_reply(status, output);
    music_control_done(&player, reply == PLAT_AUDIO_OK ? MUSIC_ACK_OK : reply == PLAT_AUDIO_STALE ? MUSIC_ACK_STALE : MUSIC_ACK_FAILED);
}
static void fx_pause(void *context) { (void)context; plat_audio_control_session(stream.token, "stream-pause\n", control_done, &control_owner); }
static void fx_resume(void *context) { (void)context; plat_audio_control_session(stream.token, "stream-resume\n", control_done, &control_owner); }
static void release_due(lv_timer_t *timer) { (void)timer; release_timer = NULL; music_release(&player); }
static void fx_release_timer(void *context, bool armed) { (void)context; timer_once(&release_timer, armed ? MUSIC_RELEASE_MS : 0, release_due, NULL); }
static void retry_due(lv_timer_t *timer) { (void)timer; retry_timer = NULL; music_retry(&player); }
static void fx_retry_timer(void *context, unsigned ms) { (void)context; timer_once(&retry_timer, ms, retry_due, NULL); }
static void fx_notice(void *context, const char *text) { (void)context; shell_toast(text); }
static long long fx_now(void *context) { (void)context; return plat_now_ms(); }
static const struct music_song *song_of(const char *path)
{
    int found = path ? music_library_find(&library, path) : -1;
    return found >= 0 ? &library.songs[found] : NULL;
}
/* What plays, and by whom: a song and its artist, or a station and what it says it plays. */
static const char *current_title(char *buffer, size_t size)
{
    if (now_web()) return now_web()->title;
    const char *current = music_current(&player); const struct music_song *s = song_of(current);
    if (!current || music_live(&player)) return current ? radio_name(current) : "";
    if (s) return music_song_title(s, buffer, size);
    const char *base = strrchr(current, '/'); return base ? base + 1 : current;
}
static const char *current_by(void)
{
    if (now_web()) return now_web()->by;
    const struct music_song *s = song_of(music_current(&player));
    return s ? music_song_artist(s) : station_title;
}
/* The song's picture, else its album's (stock MediaPlaybackActivity AlbumArtHandler); NULL: none. */
static const char *current_picture(void)
{
    static char song[PATH_MAX]; static const char *text; static const char *picture;        /* looked up once per song */
    const char *current = now_web() ? NULL : music_current(&player);
    if (strcmp(song, current ? current : "") || text != library.text) {
        int index = current ? music_library_find(&library, current) : -1;
        picture = index >= 0 ? music_album_picture(&library, (unsigned)index) : NULL;
        snprintf(song, sizeof song, "%s", current ? current : ""); text = library.text;
    }
    return picture;
}
static unsigned fx_duration(void *context, const char *path) { (void)context; const struct music_song *s = song_of(path); return s ? s->duration_ms : 0; }
static const char *phone_root(void) { const char *v = getenv("FLIP_FILE_ROOT"); return v ? v : "/var/lib/flip/media"; }
static const char *mounts_path(void) { return getenv("FLIP_FILE_MOUNTS"); }

/* ---- file identity: what the library read is what is acted on ---- */
static unsigned long long mtime_ns(const struct stat *info) { return (unsigned long long)info->st_mtim.tv_sec * 1000000000ULL + (unsigned long long)info->st_mtim.tv_nsec; }
/* The file a song stands for, now: a regular file with the inode, size and time the library read, on the same
 * volume (a card swapped at the same mount point is another volume). */
static bool song_current(const struct music_song *s, struct stat *seen)
{
    struct stat info; char volume[160];
    if (!s || lstat(s->path, &info) || !S_ISREG(info.st_mode) || (unsigned long long)info.st_ino != s->ino ||
        (unsigned long long)info.st_size != s->size || mtime_ns(&info) != s->mtime_ns) return false;
    if (!music_volume_of(s->path, phone_root(), mounts_path(), volume, sizeof volume) || strcmp(volume, s->volume)) return false;
    if (seen) *seen = info;
    return true;
}
static void index_soon(void);
static void file_unavailable(void) { shell_toast("File unavailable"); index_soon(); }
static bool fx_playable(void *context, const char *path)
{
    (void)context;
    if (music_path_live(path)) return true;           /* a station: only joining it can tell */
    bool current = song_current(song_of(path), NULL);
    if (!current) index_soon();                       /* the library is behind the storage: bring it up to date */
    return current;
}
/* The song an action was opened for: path, title, volume and the full stat taken when the menu opened. Every
 * action checks it again before it acts, and Delete hands it to the shared confirmation as the expected file. */
struct music_pick { char path[PATH_MAX], title[256], volume[160], playlist[PATH_MAX]; unsigned entry; struct stat seen; };
static struct music_pick *pick_new(const struct music_song *s, bool quiet)
{
    struct music_pick *k = calloc(1, sizeof *k); char buffer[256];
    if (!k || !s || strlen(s->path) >= sizeof k->path || !song_current(s, &k->seen)) { free(k); if (!quiet) file_unavailable(); else index_soon(); return NULL; }
    snprintf(k->path, sizeof k->path, "%s", s->path); snprintf(k->volume, sizeof k->volume, "%s", s->volume);
    snprintf(k->title, sizeof k->title, "%s", music_song_title(s, buffer, sizeof buffer));
    return k;
}
static bool pick_valid(const struct music_pick *k)
{
    struct stat now; char volume[160];
    bool same = !lstat(k->path, &now) && S_ISREG(now.st_mode) && now.st_dev == k->seen.st_dev && now.st_ino == k->seen.st_ino &&
                now.st_size == k->seen.st_size && mtime_ns(&now) == mtime_ns(&k->seen) &&
                now.st_ctim.tv_sec == k->seen.st_ctim.tv_sec && now.st_ctim.tv_nsec == k->seen.st_ctim.tv_nsec &&
                music_volume_of(k->path, phone_root(), mounts_path(), volume, sizeof volume) && !strcmp(volume, k->volume);
    if (!same) file_unavailable();
    return same;
}

/* ---- resume where stopped: one line, written only when it changes (a song starts, a pause, a mode change) and
 * when the interface stops; never per second. It names the file's identity, so a card that is not there yet is
 * waited for (the restore is tried again whenever the library changes), and another card's file is never taken. */
static void field_put(char **out, char *end, const char *text)
{
    music_field_escape(out, end, text); *(*out)++ = '\t'; **out = 0;
}
static void state_save(void)
{
    const char *current = music_current(&player); if (!current || !restored) return;
    const struct music_song *s = song_of(current);
    if (!s) return;                                   /* not in the library now: the last saved place stands */
    char line[sizeof saved_state], *o = line, *end = line + sizeof line - 96, number[96];
    o += snprintf(o, 32, "3\t%d\t%d\t", (int)player.mode, (int)queue_view);
    field_put(&o, end, queue_key); field_put(&o, end, current);
    snprintf(number, sizeof number, "%u", music_position(&player)); field_put(&o, end, number);   /* where it is, not where it began */
    field_put(&o, end, s->volume);
    snprintf(o, (size_t)(line + sizeof line - o), "%llu\t%llu\t%llu\n", s->ino, s->size, s->mtime_ns);
    if (!strcmp(line, saved_state)) return;
    char path[600]; music_data_path(path, sizeof path, "music-state", "FLIP_MUSIC_STATE", "/var/lib/flip/music/state");
    if (plat_write_file(path, line)) snprintf(saved_state, sizeof saved_state, "%s", line);
}
/* Stop: nothing plays or waits, now or after a restart of the interface; only the play mode is kept. */
static void music_end(void)
{
    char path[600]; music_data_path(path, sizeof path, "music-state", "FLIP_MUSIC_STATE", "/var/lib/flip/music/state");
    music_stop(&player); heard = false;
    char line[64]; snprintf(line, sizeof line, "3\t%d\t0\t\t\t0\t\t0\t0\t0\n", (int)player.mode);
    if (plat_write_file(path, line)) snprintf(saved_state, sizeof saved_state, "%s", line);
}
/* End, going Home: a song or station the person paused is over. One only put back at the start waits on. */
void music_end_key(void) { if (player_ready && heard && music_paused(&player)) music_end(); }
static void now_changed(void)
{
    shell_set_media_mark(music_playing());
    if (plat_lid_closed()) outer_draw();
    now_refresh(); music_rows_refresh(); lists_refresh(false);
    bt_player_changed();
}
static void fx_changed(void *context)
{
    (void)context;
    now_changed();
    if (player.state != MUSIC_STARTING) state_save();
}
void music_web_changed(void)
{
    const struct web_media *w = web_media(); bool plays = w && w->state == FWEB_MEDIA_PLAYS;
    if (plays && music_active(&player)) music_pause(&player);
    if (plays) web_shown = true; else if (!w) web_shown = false;
    now_changed();
}
/* ---- plays (Most played, Recently played): counted as stock counts them, written at most every 5 s and when the
 * interface stops, through the platform's durable write; never per second. */
static struct music_stats stats; static bool stats_read; static lv_timer_t *stats_due;
static const char *stats_path(char *out, size_t size) { return music_data_path(out, size, "music-plays", "FLIP_MUSIC_PLAYS", "/var/lib/flip/music/plays"); }
static void stats_load(void)
{
    if (stats_read) return;
    stats_read = true;
    char path[600]; FILE *f = fopen(stats_path(path, sizeof path), "re");
    char *text = f ? malloc(MUSIC_PLAYLIST_MAX + 1) : NULL; size_t n = text ? fread(text, 1, MUSIC_PLAYLIST_MAX, f) : 0;
    if (f) fclose(f);
    if (!text || !music_stats_parse(&stats, text, n)) memset(&stats, 0, sizeof stats);   /* none yet, or unreadable: none */
    free(text);
}
static void stats_write(lv_timer_t *timer)
{
    (void)timer; stats_due = NULL;
    music_stats_bound(&stats, MUSIC_PLAYLIST_MAX);      /* the durable write takes at most 1 MiB: the oldest plays go */
    char path[600], *text = music_stats_text(&stats);
    if (text) plat_write_file(stats_path(path, sizeof path), text);
    free(text);
}
static void fx_played(void *context, const char *path)
{
    (void)context; const struct music_song *s = song_of(path);
    stats_load();
    if (!s || !music_stats_played(&stats, path, s->volume, (long long)time(NULL)) || stats_due) return;
    timer_once(&stats_due, 5000, stats_write, NULL);
}
static void player_init(void)
{
    if (player_ready) return;
    struct music_effects fx = {fx_start, fx_stop, fx_pause, fx_resume, fx_changed, fx_release_timer, fx_retry_timer,
                               fx_notice, fx_now, fx_duration, fx_playable, fx_played, NULL};
    music_player_init(&player, &fx, (unsigned)plat_now_ms() | 1u);
    player_ready = true;
}
void music_shutdown(void)
{
    if (player_ready) state_save();
    if (stats_due) { lv_timer_delete(stats_due); stats_write(NULL); }
}

/* ---- playlist files: read when shown or changed, written whole through the platform's durable write ---- */
static bool playlist_read(const char *file, struct music_playlist *playlist)
{
    int fd = open(file, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK); struct stat info; char *text = NULL; size_t used = 0;
    bool ok = fd >= 0 && !fstat(fd, &info) && S_ISREG(info.st_mode) && info.st_size <= MUSIC_PLAYLIST_MAX &&
              (text = malloc((size_t)info.st_size + 1));
    for (ssize_t n = 1; ok && used < (size_t)info.st_size && n > 0; used += n > 0 ? (size_t)n : 0) n = read(fd, text + used, (size_t)info.st_size - used);
    if (fd >= 0) close(fd);
    ok = ok && used == (size_t)info.st_size && music_playlist_parse(playlist, &library, file, text, used);   /* all of it, or not at all */
    free(text);
    return ok;
}
/* The songs a list shows, in order; for a playlist also each one's entry in the file. */
static unsigned *view_songs(enum music_view view, const char *key, unsigned *count, unsigned **entries, bool *unavailable)
{
    *count = 0; if (entries) *entries = NULL; if (unavailable) *unavailable = false;
    if (view <= MUSIC_FOLDER) return music_view_songs(&library, view, key, count);
    if (view != MUSIC_PLAYLIST) { stats_load(); return music_view_plays(&library, &stats, view, (long long)time(NULL), count); }
    struct music_playlist playlist; unsigned *which = NULL;
    if (!playlist_read(key, &playlist)) { if (unavailable) *unavailable = true; return NULL; }
    unsigned *songs = music_playlist_songs(&library, &playlist, &which, count);
    music_playlist_free(&playlist);
    if (entries) *entries = which; else free(which);
    return songs;
}

/* ------------------------------------------------------------------ library */
static struct { bool read, pending; int mode, view; char key[PATH_MAX], path[PATH_MAX], volume[160];
                unsigned position; unsigned long long ino, size, mtime; } saved;
static void state_read(void)
{
    char path[600], text[sizeof saved_state]; music_data_path(path, sizeof path, "music-state", "FLIP_MUSIC_STATE", "/var/lib/flip/music/state");
    FILE *f = fopen(path, "re"); size_t n = f ? fread(text, 1, sizeof text - 1, f) : 0; if (f) fclose(f);
    text[n] = 0; text[strcspn(text, "\n")] = 0;
    char *field[10]; unsigned count = 0;
    for (char *cursor = text; count < 10; ) {
        field[count++] = cursor;
        char *tab = strchr(cursor, '\t'); if (!tab) break;
        *tab = 0; cursor = tab + 1;
    }
    if (count != 10 || strcmp(field[0], "3")) return;   /* an older line: another meaning of its album key; not restored */
    for (unsigned i = 0; i < 10; i++) {
        char *out = field[i];
        for (char *in = field[i]; *in; in++) {
            if (*in == '\\' && in[1]) { in++; *out++ = *in == 'n' ? '\n' : *in == 'r' ? '\r' : *in == 't' ? '\t' : *in; }
            else *out++ = *in;
        }
        *out = 0;
    }
    char *end; unsigned long values[3]; unsigned long long identity[3];
    for (unsigned i = 0; i < 3; i++) { values[i] = strtoul(field[i == 2 ? 5 : i + 1], &end, 10); if (*end || !field[i == 2 ? 5 : i + 1][0]) return; }
    for (unsigned i = 0; i < 3; i++) { identity[i] = strtoull(field[7 + i], &end, 10); if (*end || !field[7 + i][0]) return; }
    if (values[0] <= MUSIC_SHUFFLE && !field[4][0]) { music_set_mode(&player, (enum music_mode)values[0]); return; }   /* stopped */
    if (values[0] > MUSIC_SHUFFLE || values[1] > MUSIC_RECENTLY_PLAYED || field[4][0] != '/' || !field[6][0]) return;
    saved.mode = (int)values[0]; saved.view = (int)values[1]; saved.position = (unsigned)values[2];
    snprintf(saved.key, sizeof saved.key, "%s", field[3]); snprintf(saved.path, sizeof saved.path, "%s", field[4]);
    snprintf(saved.volume, sizeof saved.volume, "%s", field[6]);
    saved.ino = identity[0]; saved.size = identity[1]; saved.mtime = identity[2]; saved.pending = true;
}
static void state_restore(void)
{
    if (!saved.read) { saved.read = true; state_read(); }
    if (!saved.pending || music_current(&player)) { saved.pending = false; restored = true; return; }
    if (library_state != LIBRARY_READY) return;
    const struct music_song *s = song_of(saved.path);
    if (s && !strcmp(s->volume, saved.volume) && s->ino == saved.ino && s->size == saved.size && s->mtime_ns == saved.mtime && song_current(s, NULL)) {
        unsigned count, *items = view_songs((enum music_view)saved.view, saved.key, &count, NULL, NULL);
        const char **paths = items ? malloc((count ? count : 1) * sizeof *paths) : NULL;
        int current = -1;
        for (unsigned i = 0; paths && i < count; i++) { paths[i] = library.songs[items[i]].path; if (!strcmp(paths[i], saved.path)) current = (int)i; }
        if (current >= 0) {
            player.mode = (enum music_mode)saved.mode; queue_view = (enum music_view)saved.view;
            snprintf(queue_key, sizeof queue_key, "%s", saved.key);
            music_restore(&player, paths, count, (unsigned)current, saved.position);
        }
        free(paths); free(items);
        saved.pending = false; restored = true; return;
    }
    /* Its volume is here and the file is not that file: forget it. Its volume is away: wait for it. */
    char volume[160];
    if (music_volume_of(saved.path, phone_root(), mounts_path(), volume, sizeof volume) && !strcmp(volume, saved.volume)) {
        saved.pending = false; restored = true;
    }
}
static void library_load(void)
{
    char path[600]; music_data_path(path, sizeof path, "music-library.tsv", "FLIP_MUSIC_LIBRARY", "/var/lib/flip/music/library.tsv");
    int fd = open(path, O_RDONLY | O_CLOEXEC); struct stat info; char *text = NULL; ssize_t got = -1;
    if (fd >= 0 && !fstat(fd, &info) && S_ISREG(info.st_mode) && info.st_size <= 16 * 1024 * 1024 && (text = malloc((size_t)info.st_size + 1))) {
        size_t used = 0; ssize_t n;
        while (used < (size_t)info.st_size && (n = read(fd, text + used, (size_t)info.st_size - used)) > 0) used += (size_t)n;
        got = (ssize_t)used;
    }
    if (fd >= 0) close(fd);
    struct music_library fresh;
    if (got >= 0 && music_library_parse(&fresh, text, (size_t)got)) {
        music_library_free(&library); library = fresh; library_state = LIBRARY_READY;
        if (player_ready) music_library_changed(&player, &library);
        state_restore();
    } else if (library_state != LIBRARY_READY && !index_running) library_state = LIBRARY_UNAVAILABLE;
    free(text);
    home_render(); lists_refresh(true); now_refresh();
}
static void index_run(void);
/* Watches: every directory the index walks (including folders holding .nomedia, so that removing it is seen) and the
 * decoder's directory (installing or replacing the decoder reads the files that waited for it). Watch lines arrive
 * while the update still reads files; a run that added any new watch is followed by one more update, because a
 * file may have appeared in that directory after the walk and before its watch. That converges: a run that finds
 * no new directory starts nothing. */
static int watched[MUSIC_WATCHES]; static unsigned watched_count; static bool watch_added;
static int decoder_watch = -1; static char decoder_name[256];
static size_t index_seen; static bool index_published;
static void line_unescape(char *text)
{
    char *out = text;
    for (char *in = text; *in; in++) {
        if (*in == '\\' && in[1]) { in++; *out++ = *in == 't' ? '\t' : *in == 'n' ? '\n' : *in == 'r' ? '\r' : *in; }
        else *out++ = *in;
    }
    *out = 0;
}
static void index_line(char *row)
{
    if (!strncmp(row, "D\t", 2) && notify_fd >= 0 && watched_count < MUSIC_WATCHES) {
        line_unescape(row + 2);
        int wd = inotify_add_watch(notify_fd, row + 2, IN_CREATE | IN_DELETE | IN_MOVED_FROM | IN_MOVED_TO | IN_CLOSE_WRITE |
                                   IN_DELETE_SELF | IN_MOVE_SELF | IN_ONLYDIR);
        bool known = wd < 0;
        for (unsigned i = 0; i < watched_count && !known; i++) known = watched[i] == wd;
        if (!known) { watched[watched_count++] = wd; watch_added = true; }
    } else if (!strncmp(row, "F\t", 2) && notify_fd >= 0) {
        line_unescape(row + 2);
        char *slash = strrchr(row + 2, '/');
        if (slash && slash[1] && strlen(slash + 1) < sizeof decoder_name) {
            snprintf(decoder_name, sizeof decoder_name, "%s", slash + 1);
            *slash = 0;
            decoder_watch = inotify_add_watch(notify_fd, slash == row + 2 ? "/" : row + 2, IN_CREATE | IN_MOVED_TO | IN_CLOSE_WRITE | IN_ATTRIB | IN_ONLYDIR);
        }
    } else if (!strncmp(row, "OK\t", 3)) {
        unsigned songs, read, published, waiting;
        if (sscanf(row + 3, "%u\t%u\t%u\t%u", &songs, &read, &published, &waiting) == 4) { index_waiting = waiting; index_published = published; }
    }
}
static void index_lines(const char *output)
{
    size_t length = strlen(output);
    if (index_seen > length) index_seen = 0;
    while (index_seen < length) {
        const char *line = output + index_seen, *end = strchr(line, '\n');
        if (!end) break;
        size_t size = (size_t)(end - line); index_seen += size + 1;
        if (size >= 4096) continue;
        char row[4096]; memcpy(row, line, size); row[size] = 0;
        index_line(row);
    }
}
static void index_progress(int status, const char *output, void *user) { (void)status; (void)user; index_lines(output); }
static void index_done(int status, const char *output, void *user)
{
    (void)user; index_running = false;
    if (!status) index_lines(output);
    if ((!status && index_published) || library_state != LIBRARY_READY) library_load();
    if (status && library_state != LIBRARY_READY) { library_state = LIBRARY_UNAVAILABLE; home_render(); lists_refresh(true); }
    if (watch_added) { watch_added = false; index_dirty = true; }
    if (index_dirty) { index_dirty = false; index_run(); }
}
static void index_run(void)
{
    if (index_running) { index_dirty = true; return; }
    index_running = true; index_seen = 0; index_published = false;
    const char *argv[] = {"flip-music-index", "update", NULL};
    job_run_argv_progress(argv, index_done, index_progress, NULL, true);   /* not cancelled by Home: it publishes atomically */
}
/* A burst of changes (a card being copied to) is one update: 2 s after the last change, at most 10 s after the first. */
static void index_timer(lv_timer_t *timer) { (void)timer; index_due = NULL; index_first_event = 0; index_run(); }
static void index_soon(void)
{
    long long now = plat_now_ms();
    if (!index_first_event) index_first_event = now;
    long long wait = index_first_event + 10000 - now; if (wait > 2000) wait = 2000; if (wait < 1) wait = 1;
    timer_once(&index_due, (uint32_t)wait, index_timer, NULL);
}
static void notify_events(int fd, short events, void *user)
{
    (void)events; (void)user;
    union { char bytes[4096]; struct inotify_event align; } buffer; ssize_t n; bool changed = false;
    while ((n = read(fd, buffer.bytes, sizeof buffer.bytes)) > 0)
        for (char *p = buffer.bytes; p < buffer.bytes + n; ) {
            struct inotify_event *event = (void *)p;
            if (event->wd == decoder_watch && decoder_watch >= 0) changed |= event->len && !strcmp(event->name, decoder_name);
            else changed |= (event->mask & (IN_Q_OVERFLOW | IN_DELETE_SELF | IN_MOVE_SELF | IN_IGNORED | IN_ISDIR)) || !event->len ||
                            event->name[0] != '.' || !strcmp(event->name, ".nomedia");     /* hidden files only are not news */
            p += sizeof *event + event->len;
        }
    if (changed) index_soon();
}
static void mounts_changed(int fd, short events, void *user) { (void)fd; (void)events; (void)user; index_soon(); }
static void library_start(void)
{
    if (notify_fd < 0) {
        notify_fd = inotify_init1(IN_NONBLOCK | IN_CLOEXEC);
        if (notify_fd >= 0 && !plat_watch_fd(notify_fd, notify_events, NULL)) { close(notify_fd); notify_fd = -1; }
    }
    if (mounts_fd < 0 && !mock_dir()) {
        /* A card inserted or removed changes the mount table: POLLPRI on mountinfo, no polling. */
        mounts_fd = open("/proc/self/mountinfo", O_RDONLY | O_CLOEXEC);
        if (mounts_fd >= 0 && !plat_watch_fd_events(mounts_fd, POLLPRI, mounts_changed, NULL)) { close(mounts_fd); mounts_fd = -1; }
    }
    static bool checked;                    /* once per start of the interface: changes made while it was not running */
    if (!checked) { checked = true; index_run(); }
    if (library_state != LIBRARY_READY) library_load();   /* the last published library, at once; "Loading" if none yet */
}

static bool search_hit(struct music_list *c, unsigned item, const char *digits)
{
    const struct music_song *s = &library.songs[item]; char buffer[1100];
    if (c->groups && c->view == MUSIC_ALBUM) return page_search_matches(music_song_album(s), digits) || page_search_matches(music_song_album_artist(s), digits);
    if (c->groups) {
        const char *key = music_group_key(&library, c->view, item, buffer, sizeof buffer);
        if (c->view == MUSIC_FOLDER) { const char *slash = strrchr(key, '/'); key = slash ? slash + 1 : key; }
        return page_search_matches(key, digits);
    }
    return page_search_matches(music_song_title(s, buffer, sizeof buffer), digits) || page_search_matches(music_song_artist(s), digits) ||
           page_search_matches(music_song_album(s), digits);
}
/* Plays `count` songs (library indices) from `first`, as the queue of view/key (resume after a restart). */
static void queue_play(const unsigned *items, unsigned count, unsigned first, enum music_view view, const char *key)
{
    if (!count) return;
    if (!song_current(&library.songs[items[first]], NULL)) { file_unavailable(); return; }   /* the row is behind the storage */
    const char **paths = malloc(count * sizeof *paths);
    if (!paths) { shell_toast("Memory unavailable"); return; }
    for (unsigned i = 0; i < count; i++) paths[i] = library.songs[items[i]].path;
    player_init();
    queue_view = view; snprintf(queue_key, sizeof queue_key, "%s", key); restored = true; saved.pending = false;
    bool started = music_play(&player, paths, count, first);
    free(paths);
    if (started) now_open(); else shell_toast("Playback unavailable");
}
/* Stations take the player over from the songs: where those were is saved first, as when the interface stops. */
bool music_play_stations(const char *const *urls, unsigned count, unsigned first)
{
    player_init(); state_save();
    if (!music_play(&player, urls, count, first)) { shell_toast("Playback unavailable"); return false; }
    now_open();
    return true;
}
const char *music_station(void) { return music_live(&player) ? music_current(&player) : NULL; }
void music_station_end(void) { if (player_ready) music_stations_removed(&player); }
void music_station_renamed(void) { now_refresh(); music_rows_refresh(); }
static void song_play(struct music_list *c, unsigned position) { queue_play(c->items, c->count, position, c->view, c->key); }
static void list_open(enum music_view view, bool groups, const char *key, const char *title);
static void list_shown(page_t *p);
/* A group's (artist, album, folder) title and key, from its representative song. */
static const char *group_name(enum music_view view, unsigned item, char *key, size_t size)
{
    const char *k = music_group_key(&library, view, item, key, size);
    if (k != key) snprintf(key, size, "%s", k);
    if (view == MUSIC_ALBUM) return music_song_album(&library.songs[item]);
    return view == MUSIC_FOLDER && strrchr(key, '/') ? strrchr(key, '/') + 1 : key;
}
static void row_clicked(lv_event_t *event)
{
    struct music_row *row = lv_event_get_user_data(event); struct music_list *c = row->list;
    if (!c->groups) { song_play(c, row->position); return; }
    char key[PATH_MAX], title[48];
    snprintf(title, sizeof title, "%s", group_name(c->view, row->item, key, sizeof key));
    list_open(c->view, false, key, title);
}
static void list_render(struct music_list *c, bool keep_place);
static void page_more(lv_event_t *event) { struct music_list *c = lv_event_get_user_data(event); c->offset += MUSIC_ROWS; list_render(c, false); }
static void page_previous(lv_event_t *event) { struct music_list *c = lv_event_get_user_data(event); c->offset = c->offset >= MUSIC_ROWS ? c->offset - MUSIC_ROWS : 0; list_render(c, false); }

/* ---- Add to playlist (stock AddPlaylistActivity: "New playlist", then the playlists): one song from its Options
 * or Now playing, or a whole artist, album or folder. The songs are copied when the page opens. */
struct adding { char **songs; unsigned count; char **targets; unsigned target_count; };
static void adding_free(void *user)
{
    struct adding *a = user; if (!a) return;
    for (unsigned i = 0; i < a->count; i++) free(a->songs[i]);
    for (unsigned i = 0; i < a->target_count; i++) free(a->targets[i]);
    free(a->songs); free(a->targets); free(a);
}
static struct adding *adding_new(const char *const *songs, unsigned count)
{
    struct adding *a = calloc(1, sizeof *a);
    if (!a || !(a->songs = calloc(count ? count : 1, sizeof *a->songs))) { free(a); return NULL; }
    for (; a->count < count; a->count++) if (!(a->songs[a->count] = strdup(songs[a->count]))) { adding_free(a); return NULL; }
    return a;
}
static void playlists_render(void);
/* Appends the songs to a playlist file, keeping every line it had; false: nothing was changed (said). */
static bool playlist_append(const char *file, const char *const *songs, unsigned count)
{
    struct music_playlist playlist;
    if (!playlist_read(file, &playlist)) { shell_toast("File unavailable"); index_soon(); return false; }
    char *text = music_playlist_add(&playlist, file, songs, count);
    music_playlist_free(&playlist);
    bool saved_now = text && plat_write_file(file, text);    /* the platform says "Could not save" when it fails */
    if (!text) shell_toast("Could not save");
    free(text);
    return saved_now;
}
static void added_to(const char *file)
{
    char name[256], text[300];
    snprintf(text, sizeof text, "Added to %s", music_playlist_name(file, name, sizeof name));   /* stock MusicUtils.addToPlaylist */
    shell_toast(text);
}
static void add_chosen(lv_event_t *event)
{
    page_t *p = page_top(); struct adding *a = p ? p->ctx : NULL; unsigned index = (unsigned)(uintptr_t)lv_event_get_user_data(event);
    if (!a || index >= a->target_count) return;
    char file[PATH_MAX]; snprintf(file, sizeof file, "%s", a->targets[index]);
    if (!playlist_append(file, (const char *const *)a->songs, a->count)) return;
    page_pop(); added_to(file); lists_refresh(true);
}
/* New playlist: Music/<name>.m3u on phone storage (stock MediaProvider keeps playlists in Music). The name is taken
 * with an exclusive create, then the content is written durably; a failed write removes the empty file again. */
static void playlist_create(void *user, const char *name)
{
    struct adding *a = user; char folder[PATH_MAX], file[PATH_MAX];
    if (music_playlist_name_used(&library, name)) { shell_toast("Name already used"); return; }
    snprintf(folder, sizeof folder, "%s/Music", phone_root());
    if (snprintf(file, sizeof file, "%s/%s.m3u", folder, name) >= (int)sizeof file) { shell_toast("Invalid name"); return; }
    if (mkdir(folder, 0700) && errno != EEXIST) { shell_toast("Could not save"); return; }
    int fd = open(file, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC | O_NOFOLLOW, 0600);
    if (fd < 0) { shell_toast(errno == EEXIST ? "Name already used" : "Could not save"); return; }
    close(fd);
    struct music_playlist empty = {0};
    char *text = a && a->count ? music_playlist_add(&empty, file, (const char *const *)a->songs, a->count) : strdup("#EXTM3U\n");
    if (!text || !plat_write_file(file, text)) { if (!text) shell_toast("Could not save"); unlink(file); free(text); return; }
    free(text);
    music_library_playlist_add(&library, file); index_soon();
    page_pop();                                         /* the name page */
    if (a) { page_pop(); added_to(file); }              /* and the Add to playlist page (it owned the songs) */
    playlists_render(); lists_refresh(true);
}
static void playlist_new(struct adding *a)
{
    char name[64]; music_playlist_new_name(&library, name, sizeof name);   /* stock "New playlist N" */
    page_name_entry("New playlist", name, playlist_create, a, NULL);
}
static void add_new(lv_event_t *event) { (void)event; page_t *p = page_top(); if (p) playlist_new(p->ctx); }
static void adding_destroy(page_t *p) { adding_free(p->ctx); }
static void add_open(struct adding *a)
{
    if (!a) { shell_toast("Memory unavailable"); return; }
    a->targets = calloc(library.playlist_count ? library.playlist_count : 1, sizeof *a->targets);
    page_t *p = a->targets ? page_push("Add to playlist") : NULL;
    if (!p) { adding_free(a); return; }
    p->ctx = a; p->on_destroy = adding_destroy;
    lv_obj_t *list = page_list(p);
    list_item(p, list, LV_SYMBOL_PLUS, "New playlist", add_new, NULL);
    for (unsigned i = 0; i < library.playlist_count; i++) {
        char name[256];
        if (!(a->targets[a->target_count] = strdup(library.playlists[i]))) break;
        list_item(p, list, LV_SYMBOL_BARS, music_playlist_name(library.playlists[i], name, sizeof name), add_chosen, (void *)(uintptr_t)a->target_count++);
    }
    page_set_softkeys(p, "", "Select", "Back");
}

/* Song actions: the shared Options menu, Share entry point, Details page and file deletion, each on the file the
 * menu was opened for (struct music_pick), checked again before it acts. */
static char pending_delete[PATH_MAX];
/* The deleted file leaves the queue at once: if it was the current song its stream and helper end now and Now
 * playing goes on with the next song in the same state, or closes when none is left. */
static void song_deleted(void)
{
    music_song_removed(&player, pending_delete);
    index_soon();
}
static void option_add(void *user) { struct music_pick *k = user; const char *song = k->path; add_open(adding_new(&song, 1)); }
static void option_share(void *user) { struct music_pick *k = user; if (pick_valid(k)) apps_share_file(k->path); }
static void option_details(void *user)
{
    struct music_pick *k = user; if (!pick_valid(k)) return;
    const struct music_song *s = song_of(k->path); char title[256], length[16] = "";
    bool same = s && !strcmp(s->volume, k->volume) && s->ino == (unsigned long long)k->seen.st_ino &&
                s->size == (unsigned long long)k->seen.st_size && s->mtime_ns == mtime_ns(&k->seen);
    if (!same) { file_details(k->path); return; }      /* the file, without tags the library holds for another */
    if (s->duration_ms) music_format_time(length, sizeof length, s->duration_ms);
    const char *rows[] = {"Title", music_song_title(s, title, sizeof title), "Artist", music_song_artist(s),
                          "Album", music_song_album(s), "Length", length};
    file_details_with(k->path, rows, 4);
}
static void option_delete(void *user)
{
    struct music_pick *k = user; if (!pick_valid(k)) return;
    snprintf(pending_delete, sizeof pending_delete, "%s", k->path);
    file_delete_after(k->path, "Delete song?", k->title, song_deleted);   /* checked just now; the shared check runs again at Delete */
}
/* Remove from playlist (stock TrackBrowserActivity, "Removed"): that entry of the file, re-read now; it must still be
 * the line the list showed. The song itself is untouched. */
static void option_remove(void *user)
{
    struct music_pick *k = user; struct music_playlist playlist;
    if (!playlist_read(k->playlist, &playlist)) { shell_toast("File unavailable"); index_soon(); return; }
    char *text = k->entry < playlist.count && playlist.entries[k->entry].path && !strcmp(playlist.entries[k->entry].path, k->path)
                 ? music_playlist_remove(&playlist, k->entry) : NULL;
    bool same = k->entry < playlist.count && playlist.entries[k->entry].path && !strcmp(playlist.entries[k->entry].path, k->path);
    music_playlist_free(&playlist);
    if (!same) { shell_toast("File changed"); lists_refresh(true); return; }
    if (text && plat_write_file(k->playlist, text)) shell_toast("Removed");
    else if (!text) shell_toast("Could not save");
    free(text);
    lists_refresh(true);
}
static const struct page_option SONG_OPTIONS[] = {
    {LV_SYMBOL_PLUS, "Add to playlist", option_add}, {LV_SYMBOL_UPLOAD, "Share", option_share},
    {LV_SYMBOL_FILE, "Details", option_details}, {LV_SYMBOL_TRASH, "Delete", option_delete}};
static const struct page_option PLAYLIST_SONG_OPTIONS[] = {
    {LV_SYMBOL_PLUS, "Add to playlist", option_add}, {LV_SYMBOL_UPLOAD, "Share", option_share},
    {LV_SYMBOL_MINUS, "Remove from playlist", option_remove}, {LV_SYMBOL_FILE, "Details", option_details},
    {LV_SYMBOL_TRASH, "Delete", option_delete}};
static void song_options(void *user)
{
    struct music_row *row = user; struct music_list *c = row->list;
    struct music_pick *k = pick_new(&library.songs[row->item], false);
    if (!k) return;
    if (c->view == MUSIC_PLAYLIST && c->entries) {
        snprintf(k->playlist, sizeof k->playlist, "%s", c->key); k->entry = c->entries[row->position];
        page_options_owned(PLAYLIST_SONG_OPTIONS, 5, k, free);
    } else page_options_owned(SONG_OPTIONS, 4, k, free);
}
static const char *song_centre(void *user) { (void)user; return "Play"; }
static const struct page_row_keys song_keys = {song_options, song_centre};
/* An artist, album or folder (stock AlbumBrowserActivity / ArtistAlbumBrowserActivity: Play, Add to playlist). */
struct group_pick { enum music_view view; char key[PATH_MAX]; };
static unsigned *group_songs(const struct group_pick *g, unsigned *count) { return music_view_songs(&library, g->view, g->key, count); }
static void group_play(void *user)
{
    unsigned count, *items = group_songs(user, &count);
    if (items && count) queue_play(items, count, 0, ((struct group_pick *)user)->view, ((struct group_pick *)user)->key);
    free(items);
}
static void group_add(void *user)
{
    unsigned count, *items = group_songs(user, &count);
    const char **songs = items ? malloc((count ? count : 1) * sizeof *songs) : NULL;
    for (unsigned i = 0; songs && i < count; i++) songs[i] = library.songs[items[i]].path;
    if (songs && count) add_open(adding_new(songs, count));
    free(songs); free(items);
}
static const struct page_option GROUP_OPTIONS[] = {{LV_SYMBOL_PLAY, "Play", group_play}, {LV_SYMBOL_PLUS, "Add to playlist", group_add}};
static void group_options(void *user)
{
    struct music_row *row = user; struct group_pick *g = calloc(1, sizeof *g);
    if (!g) return;
    g->view = row->list->view; group_name(g->view, row->item, g->key, sizeof g->key);
    page_options_owned(GROUP_OPTIONS, 2, g, free);
}
static const char *group_centre(void *user) { (void)user; return "Open"; }
static const struct page_row_keys group_keys = {group_options, group_centre};

static void list_render(struct music_list *c, bool keep_place)
{
    if (!c->page) return;
    struct page_place place = keep_place ? page_place_note(c->page) : (struct page_place){-1, 0};
    lv_obj_t *list = c->page->list; lv_obj_clean(list); c->page->search_empty = NULL;
    if (c->offset >= c->shown_count && c->offset) c->offset = c->shown_count ? (c->shown_count - 1) / MUSIC_ROWS * MUSIC_ROWS : 0;
    if (c->offset) list_item(c->page, list, LV_SYMBOL_UP, "Previous", page_previous, c);
    const char *current = music_current(&player); unsigned rows = 0;
    for (unsigned i = c->offset; i < c->shown_count && rows < MUSIC_ROWS; i++, rows++) {
        unsigned position = c->shown[i], item = c->items[position]; const struct music_song *s = &library.songs[item];
        struct music_row *row = &c->rows[rows]; row->list = c; row->item = item; row->position = position;
        char buffer[512], time[16]; lv_obj_t *button, *text, *summary;
        if (!c->groups) {
            bool playing = current && !strcmp(current, s->path);
            button = page_setting_row(c->page, list, playing ? LV_SYMBOL_PLAY : LV_SYMBOL_AUDIO, music_song_title(s, buffer, sizeof buffer), false, &text, &summary, NULL);
            lv_label_set_text(summary, music_song_artist(s));
            if (s->duration_ms) { music_format_time(time, sizeof time, s->duration_ms); page_row_time(button, time, 64); }
            page_row_keys(button, &song_keys, row);
        } else if (c->view == MUSIC_ARTIST) {
            button = list_item(c->page, list, LV_SYMBOL_LIST, music_song_artist(s), NULL, NULL);
        } else if (c->view == MUSIC_ALBUM) {        /* the album's picture (or the note), its name, its album artist */
            button = page_setting_row(c->page, list, LV_SYMBOL_IMAGE, music_song_album(s), false, &text, &summary, NULL);
            lv_label_set_text(summary, music_song_album_artist(s));
            page_row_picture(button, music_song_picture(s), ROW_PICTURE, LV_SYMBOL_AUDIO);
        } else {
            const char *folder = music_group_key(&library, MUSIC_FOLDER, item, buffer, sizeof buffer);
            const char *name = strrchr(folder, '/') ? strrchr(folder, '/') + 1 : folder;
            size_t root = strlen(phone_root());
            bool phone = !strncmp(folder, phone_root(), root) && (folder[root] == '/' || !folder[root]);
            button = page_setting_row(c->page, list, LV_SYMBOL_DIRECTORY, name[0] ? name : folder, false, &text, &summary, NULL);
            lv_label_set_text(summary, phone ? "Phone storage" : "microSD");
        }
        if (c->groups) page_row_keys(button, &group_keys, row);
        if (!lv_obj_get_group(button)) page_add_focusable(c->page, button);    /* list_item already did */
        lv_obj_add_event_cb(button, row_clicked, LV_EVENT_CLICKED, row);
    }
    if (c->offset + rows < c->shown_count) list_item(c->page, list, LV_SYMBOL_DOWN, "More", page_more, c);
    if (!c->shown_count && !c->page->search[0]) {
        const char *empty = library_state == LIBRARY_UNAVAILABLE || (index_waiting && !library.count) ? "Music unavailable" : library_state == LIBRARY_NONE ? "Loading" :
            c->unavailable ? "Playlist unavailable" :
            !c->groups ? "No songs" : c->view == MUSIC_ARTIST ? "No artists" : c->view == MUSIC_ALBUM ? "No albums" : "No folders";
        page_empty(list, empty);
    }
    page_set_softkeys(c->page, "", c->shown_count ? (c->groups ? "Open" : "Play") : "", "Back");
    page_search_refresh(c->page);
    if (keep_place) page_place_restore(c->page, place, NULL);
    if (c->groups && c->view == MUSIC_ALBUM) inline_photos_load(list);     /* the visible albums' pictures */
}
static void list_filter(struct music_list *c)
{
    free(c->shown); c->shown = malloc((c->count ? c->count : 1) * sizeof *c->shown); c->shown_count = 0;
    if (!c->shown) return;
    for (unsigned i = 0; i < c->count; i++) if (!c->page->search[0] || search_hit(c, c->items[i], c->page->search)) c->shown[c->shown_count++] = i;
}
static void list_load(struct music_list *c)
{
    free(c->items); free(c->entries); c->items = c->entries = NULL; c->count = 0; c->unavailable = false;
    if (library_state == LIBRARY_READY)
        c->items = c->groups ? music_view_groups(&library, c->view, &c->count) : view_songs(c->view, c->key, &c->count, &c->entries, &c->unavailable);
    list_filter(c);
}
static void list_search(page_t *p) { struct music_list *c = p->ctx; c->offset = 0; list_filter(c); list_render(c, false); }
static void list_destroy(page_t *p)
{
    struct music_list *c = p->ctx;
    for (struct music_list **link = &lists; *link; link = &(*link)->next) if (*link == c) { *link = c->next; break; }
    free(c->items); free(c->entries); free(c->shown); free(c);
}
static void list_open(enum music_view view, bool groups, const char *key, const char *title)
{
    struct music_list *c = calloc(1, sizeof *c); if (!c) { shell_toast("Memory unavailable"); return; }
    page_t *p = page_push(title); if (!p) { free(c); return; }
    c->page = p; c->view = view; c->groups = groups; snprintf(c->key, sizeof c->key, "%s", key ? key : "");
    p->ctx = c; p->on_destroy = list_destroy; p->on_show = list_shown; p->searchable = true; p->on_search = list_search;
    page_list(p);
    c->next = lists; lists = c;
    list_load(c); list_render(c, false);
}
/* The library changed (or a playlist was edited): the list on top is rebuilt where the reader is; lists underneath
 * are rebuilt when they are shown again. A song starting or pausing changes only song lists (their playing mark):
 * the albums and their pictures stay as they are. */
static void lists_refresh(bool library_changed)
{
    for (struct music_list *c = lists; c; c = c->next)
        if (c->page == page_top() && (library_changed || !c->groups)) { list_load(c); list_render(c, true); }
    if (library_changed) playlists_render();
}
static void list_shown(page_t *p) { struct music_list *c = p->ctx; list_load(c); list_render(c, true); }

/* ------------------------------------------------------------------ Playlists (stock PlaylistBrowserActivity) */
/* Shuffle all, Recently added, Most played, Recently played (stock mergedCursor .line 804-823), then the playlist
 * files by name. Podcasts (stock, only with podcasts) is not built. */
static page_t *playlists_page;
static char **playlist_rows; static unsigned playlist_row_count;
static char pending_playlist[PATH_MAX];
enum { ROW_SHUFFLE = 1000000, ROW_ADDED, ROW_MOST, ROW_RECENT };
static const char *const AUTO_NAMES[] = {"Shuffle all", "Recently added", "Most played", "Recently played"};
static const enum music_view AUTO_VIEWS[] = {MUSIC_SONGS, MUSIC_RECENTLY_ADDED, MUSIC_MOST_PLAYED, MUSIC_RECENTLY_PLAYED};
static void shuffle_all(void)
{
    unsigned count, *items = music_view_songs(&library, MUSIC_SONGS, NULL, &count);
    if (items && count) {
        player_init(); music_set_mode(&player, MUSIC_SHUFFLE);              /* stock playShuffleAll: shuffle on */
        queue_play(items, count, (unsigned)(plat_now_ms() % count), MUSIC_SONGS, "");
    } else shell_toast("No songs");
    free(items);
}
static void playlist_open_row(uintptr_t row)
{
    if (row == ROW_SHUFFLE) { shuffle_all(); return; }
    if (row >= ROW_SHUFFLE) { list_open(AUTO_VIEWS[row - ROW_SHUFFLE], false, "", AUTO_NAMES[row - ROW_SHUFFLE]); return; }
    if (row >= playlist_row_count) return;
    char name[256], file[PATH_MAX]; snprintf(file, sizeof file, "%s", playlist_rows[row]);
    list_open(MUSIC_PLAYLIST, false, file, music_playlist_name(file, name, sizeof name));
}
static void playlist_clicked(lv_event_t *event) { playlist_open_row((uintptr_t)lv_event_get_user_data(event)); }
/* What a playlist row's Options act on, copied when the menu opens: the rows are rebuilt when the library changes
 * (a playlist added or removed elsewhere), and an action must never land on another playlist. */
struct playlist_pick { uintptr_t row; char file[PATH_MAX]; };
static void playlist_play(void *user)
{
    struct playlist_pick *k = user;
    if (k->row == ROW_SHUFFLE) { shuffle_all(); return; }
    enum music_view view = k->row >= ROW_SHUFFLE ? AUTO_VIEWS[k->row - ROW_SHUFFLE] : MUSIC_PLAYLIST;
    unsigned count, *items = view_songs(view, k->file, &count, NULL, NULL);
    if (items && count) queue_play(items, count, 0, view, k->file); else shell_toast("No songs");
    free(items);
}
static void playlist_new_option(void *user) { (void)user; playlist_new(NULL); }
static void playlist_deleted(void) { music_library_playlist_remove(&library, pending_playlist); index_soon(); playlists_render(); }
static void playlist_renamed(const char *file)
{
    music_library_playlist_remove(&library, pending_playlist); music_library_playlist_add(&library, file);
    index_soon(); playlists_render();
}
static void playlist_rename(void *user)
{
    struct playlist_pick *k = user;
    snprintf(pending_playlist, sizeof pending_playlist, "%s", k->file);
    file_rename_after(pending_playlist, playlist_renamed);              /* the shared Rename page; the extension stays */
}
static void playlist_delete(void *user)
{
    struct playlist_pick *k = user; char name[256];
    snprintf(pending_playlist, sizeof pending_playlist, "%s", k->file);
    file_delete_after(pending_playlist, "Delete playlist?", music_playlist_name(pending_playlist, name, sizeof name), playlist_deleted);
}
static const struct page_option PLAYLIST_OPTIONS[] = {
    {LV_SYMBOL_PLAY, "Play", playlist_play}, {LV_SYMBOL_PLUS, "New playlist", playlist_new_option},
    {LV_SYMBOL_EDIT, "Rename", playlist_rename}, {LV_SYMBOL_TRASH, "Delete", playlist_delete}};
static void playlist_options(void *user)
{
    uintptr_t row = (uintptr_t)user; struct playlist_pick *k = calloc(1, sizeof *k);
    if (!k || (row < ROW_SHUFFLE && row >= playlist_row_count)) { free(k); return; }
    k->row = row; if (row < ROW_SHUFFLE) snprintf(k->file, sizeof k->file, "%s", playlist_rows[row]);
    page_options_owned(PLAYLIST_OPTIONS, row >= ROW_SHUFFLE ? 2 : 4, k, free);   /* the made lists: Play, New playlist */
}
static const char *playlist_centre(void *user) { return (uintptr_t)user == ROW_SHUFFLE ? "Play" : "Open"; }
static const struct page_row_keys playlist_keys = {playlist_options, playlist_centre};
static void playlists_render(void)
{
    if (!playlists_page) return;
    struct page_place place = page_place_note(playlists_page);
    lv_obj_t *list = playlists_page->list; lv_obj_clean(list);
    for (unsigned i = 0; i < playlist_row_count; i++) free(playlist_rows[i]);
    free(playlist_rows); playlist_row_count = 0;
    playlist_rows = calloc(library.playlist_count ? library.playlist_count : 1, sizeof *playlist_rows);
    static const char *const icons[] = {LV_SYMBOL_SHUFFLE, LV_SYMBOL_DOWNLOAD, LV_SYMBOL_PLAY, LV_SYMBOL_REFRESH};
    for (uintptr_t i = 0; i < 4; i++) {
        lv_obj_t *row = list_item(playlists_page, list, icons[i], AUTO_NAMES[i], playlist_clicked, (void *)(ROW_SHUFFLE + i));
        page_row_keys(row, &playlist_keys, (void *)(ROW_SHUFFLE + i));
    }
    for (unsigned i = 0; playlist_rows && i < library.playlist_count; i++) {
        char name[256];
        if (!(playlist_rows[i] = strdup(library.playlists[i]))) break;
        playlist_row_count++;
        lv_obj_t *row = list_item(playlists_page, list, LV_SYMBOL_BARS, music_playlist_name(library.playlists[i], name, sizeof name),
                                  playlist_clicked, (void *)(uintptr_t)i);
        page_row_keys(row, &playlist_keys, (void *)(uintptr_t)i);
    }
    page_set_softkeys(playlists_page, "", "Open", "Back");
    page_place_restore(playlists_page, place, NULL);
}
static void playlists_destroy(page_t *p)
{
    (void)p; playlists_page = NULL;
    for (unsigned i = 0; i < playlist_row_count; i++) free(playlist_rows[i]);
    free(playlist_rows); playlist_rows = NULL; playlist_row_count = 0;
}
static void playlists_shown(page_t *p) { (void)p; playlists_render(); }
static void playlists_open(void)
{
    page_t *p = page_push("Playlists"); if (!p) return;
    playlists_page = p; p->on_destroy = playlists_destroy; p->on_show = playlists_shown;
    page_list(p);
    playlists_render();
}

/* ------------------------------------------------------------------ Now playing */
static void mode_selected(lv_event_t *event)
{
    enum music_mode mode = (enum music_mode)(uintptr_t)lv_event_get_user_data(event);
    page_pop(); music_set_mode(&player, mode);
}
static void option_mode(void *user)
{
    (void)user;
    page_t *p = page_push("Play mode"); if (!p) return;
    lv_obj_t *list = page_list(p);
    static const char *const names[] = {"Repeat all songs", "Repeat one song", "Shuffle"};   /* stock repeat_mode.xml */
    static const enum music_mode order[] = {MUSIC_SHUFFLE, MUSIC_REPEAT_ONE, MUSIC_REPEAT_ALL};
    lv_obj_t *focus = NULL;
    for (unsigned i = 0; i < 3; i++) {
        lv_obj_t *row = list_item(p, list, player.mode == order[i] ? LV_SYMBOL_OK : "", names[order[i]], mode_selected, (void *)(uintptr_t)order[i]);
        if (player.mode == order[i]) focus = row;
    }
    if (focus) lv_group_focus_obj(focus);
    page_set_softkeys(p, "", "Select", "Back");
}
static void option_stop(void *user) { (void)user; music_end(); }
static void option_web(void *user) { (void)user; web_view(NULL); }
static void now_options(page_t *p)
{
    (void)p;
    if (now_web()) {
        static const struct page_option page[] = {{LV_SYMBOL_EYE_OPEN, "Open page", option_web}};
        page_options(page, 1, NULL); return;
    }
    const char *current = music_current(&player); if (!current) return;
    if (music_live(&player)) { radio_options(current, option_stop); return; }
    static const struct page_option items[] = {        /* Stop, then stock MediaPlaybackActivity .line 234-239 */
        {LV_SYMBOL_STOP, "Stop", option_stop},
        {LV_SYMBOL_SHUFFLE, "Play mode", option_mode}, {LV_SYMBOL_PLUS, "Add to playlist", option_add},
        {LV_SYMBOL_UPLOAD, "Share", option_share}, {LV_SYMBOL_FILE, "Details", option_details}, {LV_SYMBOL_TRASH, "Delete", option_delete}};
    struct music_pick *k = pick_new(song_of(current), true);
    if (k) page_options_owned(items, 6, k, free);
    else page_options(items, 2, NULL);              /* the file is not the one played: only Stop and the play mode */
}
static struct { int code; long long since; unsigned from, target; bool scanning; } scan;
static bool now_any(void) { return now_web() || music_current(&player); }
static bool now_active(void) { return now_web() ? now_web()->state == FWEB_MEDIA_PLAYS : music_active(&player); }
/* Nothing left to play (the last song was deleted or vanished): Now playing closes, once it is on top. */
static void now_close(void *user) { (void)user; if (now_page && now_page == page_top() && !now_any()) page_pop(); }
static bool clock_runs(void) { return !now_web() && ((music_active(&player) && !music_live(&player)) || scan.scanning); }   /* a page or a station shows no time */
static void label_text(lv_obj_t *label, const char *text) { if (strcmp(lv_label_get_text(label), text)) lv_label_set_text(label, text); }
static void now_refresh(void)
{
    if (!now_page) return;
    const struct web_media *w = now_web(); const char *current = w ? NULL : music_current(&player);
    if (!w && !current && now_page == page_top()) lv_async_call(now_close, NULL);
    bool live = w || music_live(&player);
    char title[256], time[40], at[16], total[16];
    if (lv_obj_has_flag(now_progress, LV_OBJ_FLAG_HIDDEN) != live) {     /* a station: no length, no play mode; its long titles have room */
        lv_obj_t *songs_only[] = {now_progress, now_mode};
        for (unsigned i = 0; i < 2; i++) { if (live) lv_obj_add_flag(songs_only[i], LV_OBJ_FLAG_HIDDEN); else lv_obj_remove_flag(songs_only[i], LV_OBJ_FLAG_HIDDEN); }
        lv_obj_set_height(now_artist, lv_font_get_line_height(lv_obj_get_style_text_font(now_artist, LV_PART_MAIN)) * (live ? 2 : 1));
        lv_obj_update_layout(now_page->root);           /* a dotted label measures the height it already has */
    }
    label_text(now_title, current_title(title, sizeof title));
    label_text(now_artist, current_by());
    const char *art = current_picture();
    if (strcmp(now_art_path, art ? art : "") || !now_art) {
        lv_obj_t *fresh = inline_picture(now_page->root, art, NOW_PICTURE, LV_SYMBOL_AUDIO, &lv_font_montserrat_48);
        if (fresh) {
            lv_obj_move_to_index(fresh, 0);
            if (now_art) lv_obj_delete(now_art);
            now_art = fresh; snprintf(now_art_path, sizeof now_art_path, "%s", art ? art : "");
            if (art) { lv_obj_update_layout(now_page->root); inline_photos_load(NULL); }   /* laid out: it is visible */
        }
    }
    unsigned position = scan.scanning ? scan.target : music_position(&player), duration = w ? 0 : player.duration_ms;
    music_format_time(at, sizeof at, position);
    if (duration) { music_format_time(total, sizeof total, duration); snprintf(time, sizeof time, "%s / %s", at, total); }
    else snprintf(time, sizeof time, "%s", w ? now_active() ? "Playing" : "Paused" : live ? player.state == MUSIC_PLAYING ? "Live" : music_active(&player) ? "Connecting" : "Paused" : at);
    label_text(now_time, time);
    lv_bar_set_value(now_progress, duration ? (int32_t)((unsigned long long)position * 1000 / duration) : 0, LV_ANIM_OFF);
    const char *mode = player.mode == MUSIC_SHUFFLE ? LV_SYMBOL_SHUFFLE : player.mode == MUSIC_REPEAT_ONE ? LV_SYMBOL_LOOP " 1" : LV_SYMBOL_LOOP;
    label_text(now_mode, mode);
    page_set_softkeys(now_page, now_any() ? "Options" : "", !now_any() ? "" : now_active() ? "Pause" : "Play", "Back");
    if (clock_timer) { if (clock_runs()) lv_timer_resume(clock_timer); else lv_timer_pause(clock_timer); }
}
static void now_tick(lv_timer_t *timer)
{
    (void)timer;
    if (!plat_screen_on()) { lv_timer_pause(clock_timer); return; }   /* dark: no periodic wakeup; music_tick() resumes it */
    if (scan.scanning) scan.target = music_scan_target(scan.from, (unsigned)(plat_now_ms() - scan.since), scan.code == K_RIGHT, player.duration_ms);
    if (plat_screen_on()) now_refresh();
}
static bool closed_pause;                 /* paused with the lid closed: its side keys can go on with it, until it is opened */
static void now_toggle(void)
{
    closed_pause = plat_lid_closed() && now_active();
    if (now_web()) web_media_do(now_active() ? FWEB_MEDIA_PAUSE : FWEB_MEDIA_PLAY); else music_toggle(&player);
}
bool music_now(struct music_now *now)
{
    *now = (struct music_now){.plays = now_active()};
    if (!now_any()) return false;
    char title[256];
    snprintf(now->title, sizeof now->title, "%s", current_title(title, sizeof title));
    snprintf(now->by, sizeof now->by, "%s", current_by());
    if (!now_web() && !music_live(&player)) { now->length_ms = player.duration_ms; now->position_ms = music_position(&player); }
    return true;
}
void music_step_to(bool plays) { if (now_any() && now_active() != plays) now_toggle(); }
void music_step(bool next)
{
    if (now_web()) { if (next ? now_web()->next : now_web()->previous) web_media_do(next ? FWEB_MEDIA_NEXT : FWEB_MEDIA_PREVIOUS); }
    else if (next) music_next(&player);
    else music_previous(&player);
    now_refresh();
}
static bool now_key(page_t *p, int code)
{
    (void)p;
    if (code == K_OK) { now_toggle(); return true; }
    if (code != K_LEFT && code != K_RIGHT) return false;
    if (now_web()) { scan.code = code; scan.scanning = false; return true; }
    if (scan.code != code) { scan.code = code; scan.since = plat_now_ms(); scan.from = music_position(&player); scan.scanning = false; return true; }
    if (music_live(&player)) return true;             /* no seeking in a station */
    /* the shell repeats a held left/right: the stock seek while held, shown at once, applied on release */
    if (!scan.scanning) { scan.scanning = true; if (clock_timer) lv_timer_resume(clock_timer); }
    scan.target = music_scan_target(scan.from, (unsigned)(plat_now_ms() - scan.since), code == K_RIGHT, player.duration_ms);
    now_refresh();
    return true;
}
static void now_key_release(page_t *p, int code)
{
    (void)p;
    if ((code != K_LEFT && code != K_RIGHT) || code != scan.code) return;   /* only the release of the press it saw */
    bool scanned = scan.scanning; unsigned target = scan.target;
    scan.code = 0; scan.scanning = false;
    if (scanned) { music_seek(&player, target); now_refresh(); }
    else music_step(code == K_RIGHT);
}
static void now_destroy(page_t *p)
{
    (void)p;
    if (clock_timer) { lv_timer_delete(clock_timer); clock_timer = NULL; }
    now_page = NULL; now_art = NULL; now_art_path[0] = 0; scan.code = 0; scan.scanning = false;
}
static void now_hidden(page_t *p) { (void)p; if (clock_timer) lv_timer_pause(clock_timer); scan.code = 0; scan.scanning = false; }
static void now_shown(page_t *p) { (void)p; now_refresh(); }
static void now_open(void)
{
    if (now_page) { page_reveal(now_page); now_refresh(); return; }
    page_t *p = page_push("Now playing"); if (!p) return;
    now_page = p; p->on_key = now_key; p->on_key_release = now_key_release; p->on_destroy = now_destroy;
    p->on_hide = now_hidden; p->on_show = now_shown; p->on_left = now_options;
    page_inset(p);
    lv_obj_set_flex_align(p->root, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    now_title = page_text_role(page_label(p->root, "", &lv_font_montserrat_20), PAGE_TEXT_CENTRED);
    now_artist = page_text_role(page_label(p->root, "", NULL), PAGE_TEXT_CENTRED | PAGE_TEXT_MUTED);
    for (unsigned i = 0; i < 2; i++) {                    /* one line each, ended with dots */
        lv_obj_t *label = i ? now_artist : now_title;
        lv_label_set_long_mode(label, LV_LABEL_LONG_DOT);
        lv_obj_set_height(label, lv_font_get_line_height(i ? &lv_font_montserrat_14 : &lv_font_montserrat_20));
    }
    now_progress = page_progress(p->root, 1000);
    now_time = page_text_role(page_label(p->root, "", NULL), PAGE_TEXT_CENTRED | PAGE_TEXT_MUTED);
    now_mode = page_text_role(page_label(p->root, "", NULL), PAGE_TEXT_CENTRED | PAGE_TEXT_MUTED);
    clock_timer = lv_timer_create(now_tick, 500, NULL); lv_timer_pause(clock_timer);
    now_refresh();
}

/* ------------------------------------------------------------------ Music (first screen) */
static void open_now(lv_event_t *event) { (void)event; now_open(); }
static void open_songs(lv_event_t *event) { (void)event; list_open(MUSIC_SONGS, false, "", "Songs"); }
static void open_artists(lv_event_t *event) { (void)event; list_open(MUSIC_ARTIST, true, "", "Artists"); }
static void open_albums(lv_event_t *event) { (void)event; list_open(MUSIC_ALBUM, true, "", "Albums"); }
static void open_playlists(lv_event_t *event) { (void)event; playlists_open(); }
static void open_folders(lv_event_t *event) { (void)event; list_open(MUSIC_FOLDER, true, "", "Folders"); }
/* What is in Now playing, as the first row of Music and of Radio. */
void music_now_row(page_t *page)
{
    if (!now_any()) return;
    lv_obj_t *text, *summary; char title[256];
    lv_obj_t *row = page_setting_row(page, page->list, now_active() ? LV_SYMBOL_PLAY : LV_SYMBOL_PAUSE,
                                     current_title(title, sizeof title), false, &text, &summary, NULL);
    lv_label_set_text(summary, current_by());
    page_add_focusable(page, row); lv_obj_add_event_cb(row, open_now, LV_EVENT_CLICKED, NULL);
}
static void music_rows_refresh(void) { home_render(); radio_changed(); }
static void home_render(void)
{
    if (!home_page) return;
    struct page_place place = page_place_note(home_page);
    lv_obj_t *list = home_page->list; lv_obj_clean(list);
    music_now_row(home_page);
    list_item(home_page, list, LV_SYMBOL_AUDIO, "Songs", open_songs, NULL);
    list_item(home_page, list, LV_SYMBOL_LIST, "Artists", open_artists, NULL);
    list_item(home_page, list, LV_SYMBOL_IMAGE, "Albums", open_albums, NULL);
    list_item(home_page, list, LV_SYMBOL_BARS, "Playlists", open_playlists, NULL);   /* stock: the fourth tab */
    list_item(home_page, list, LV_SYMBOL_DIRECTORY, "Folders", open_folders, NULL);
    page_set_softkeys(home_page, "", "Open", "Back");
    page_place_restore(home_page, place, NULL);
}
static void home_destroy(page_t *p) { (void)p; home_page = NULL; }
bool music_playing_own(void) { return music_active(&player); }
bool music_playing(void) { return music_active(&player) || (web_media() && web_media()->state == FWEB_MEDIA_PLAYS); }
void music_open(void)
{
    if (!page_home_open(&home_page, "Music", home_destroy)) return;
    player_init(); library_start();
    home_render();
}
/* ------------------------------------------------------------------ the rest of the OS */
/* From apps_tick: once a second while the main display is lit, and after events while it is dark. The Now-playing
 * clock runs only while that page is on a lit main display and something moves. */
void music_tick(void)
{
    if (!plat_lid_closed()) closed_pause = false;
    if (!clock_timer || !now_page || page_top() != now_page || !plat_screen_on()) return;
    if (clock_runs()) { lv_timer_resume(clock_timer); now_refresh(); }
}
bool music_outer_controls(void) { return now_any() && (now_active() || closed_pause); }
bool music_outer_draw(const char *time, const char *battery, const char *marks)
{
    if (!music_outer_controls()) return false;
    char title[256];
    outer_playing(current_title(title, sizeof title), now_active() ? current_by() : "Paused", current_picture(), time, battery, marks);
    return true;
}
static bool calling; static unsigned sounding;
void music_call_changed(bool active) { calling = active; web_media_silence(calling || sounding); if (player_ready) music_call(&player, active); }
/* An alarm or an emergency alert sounding (each says when it starts and stops): music resumes when none does. */
void music_interruption(unsigned source, bool active)
{
    sounding = active ? sounding | source : sounding & ~source;
    web_media_silence(calling || sounding);
    if (player_ready && player.in_transient != (sounding != 0)) music_transient(&player, sounding != 0);
}
void music_headset_changed(bool plugged)
{
    if (!plugged && web_media() && web_media()->state == FWEB_MEDIA_PLAYS) web_media_do(FWEB_MEDIA_PAUSE);
    if (player_ready) music_headset(&player, plugged);
}
/* The headset button with no call and no viewer on top: Music plays or pauses its queue (TclMusic
 * MediaButtonIntentReceiver: KEYCODE_HEADSETHOOK / MEDIA_PLAY_PAUSE). Nothing to play: false. */
bool music_media_button(void)
{
    if (!now_web() && (!player_ready || !player.count)) return false;
    now_toggle();
    return true;
}
