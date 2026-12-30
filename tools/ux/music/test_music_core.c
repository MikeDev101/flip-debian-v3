/* Host tests of the music library model and player rules (music_core.c). Build and run:
 *   cc -std=gnu11 -O1 -g -fsanitize=address,undefined -Wall -Wextra -Werror test_music_core.c music_core.c && ./a.out
 * Each check prints nothing when it holds; the summary line is the count. Exit status = failures. */
#define _GNU_SOURCE
#include "music_core.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>

static int checks, failures;
#define CHECK(condition) do { checks++; if (!(condition)) { failures++; printf("FAIL %s:%d %s\n", __FILE__, __LINE__, #condition); } } while (0)

/* ---- a fake world: the effects the player asks for are recorded here ---- */
static long long clock_ms = 1000;
static char log_text[8192];
static unsigned release_armed, retry_ms, starts, stops, pauses, resumes, notices;
static char started_path[256]; static unsigned started_offset;
static void note(const char *line) { strncat(log_text, line, sizeof log_text - strlen(log_text) - 2); strcat(log_text, "\n"); }
static void fx_start(void *c, const char *path, unsigned offset) { (void)c; starts++; snprintf(started_path, sizeof started_path, "%s", path); started_offset = offset; char l[300]; snprintf(l, sizeof l, "start %s %u", path, offset); note(l); }
static void fx_stop(void *c) { (void)c; stops++; note("stop"); }
static void fx_pause(void *c) { (void)c; pauses++; note("pause"); }
static void fx_resume(void *c) { (void)c; resumes++; note("resume"); }
static void fx_changed(void *c) { (void)c; }
static void fx_release(void *c, bool armed) { (void)c; release_armed = armed; }
static void fx_retry(void *c, unsigned ms) { (void)c; retry_ms = ms; }
static void fx_notice(void *c, const char *text) { (void)c; notices++; note(text); }
static long long fx_now(void *c) { (void)c; return clock_ms; }
static unsigned fx_duration(void *c, const char *path) { (void)c; return strstr(path, "short") ? 3000 : 200000; }
static const char *unplayable[8];      /* files the library no longer matches */
static bool fx_playable(void *c, const char *path) { (void)c; for (unsigned i = 0; i < 8; i++) if (unplayable[i] && !strcmp(unplayable[i], path)) return false; return true; }
static unsigned plays; static char played_path[256];
static void fx_played(void *c, const char *path) { (void)c; plays++; snprintf(played_path, sizeof played_path, "%s", path); }
static const struct music_effects FX = {fx_start, fx_stop, fx_pause, fx_resume, fx_changed, fx_release, fx_retry, fx_notice, fx_now, fx_duration, fx_playable, fx_played, NULL};
static void reset_world(void) { log_text[0] = 0; release_armed = retry_ms = starts = stops = pauses = resumes = notices = plays = 0; started_path[0] = played_path[0] = 0; }

static const char INDEX[] =
    "#flip-music 3\n"
    "#decoder\tdec:1\n"
    "#volume\tphone\t/m\n"
    "/m/b/2.mp3\tBeta\tZed\tAlbum Two\t\t2\t180000\t\t5\tphone\t1\t2\t3\tok\n"
    "/m/a/1.mp3\tAlpha\tYan\tAlbum One\t\t1\t200500\t\t5\tphone\t1\t2\t3\tok\n"
    "/m/a/0.mp3\t\t\t\t\t0\t1000\t\t5\tphone\t1\t2\t3\tok\n"
    "/m/a/3.ogg\tGamma\\tTab\tYan\tAlbum One\t\t0\t1000\t\t5\tphone\t1\t2\t3\tok\n"         /* an escaped tab in a title */
    "/m/a/bad.mp3\t\t\t\t\t0\t0\t\t5\tphone\t1\t2\t3\tbad\n"
    "/card/x.mp3\tAway\tA\tB\t\t0\t0\t\t5\tphone\t1\t2\t3\taway\n"
    "/m/c/9.mp3\tTooFew\tfields\n"
    "relative.mp3\tR\tA\tB\t\t0\t0\t\t5\tphone\t1\t2\t3\tok\n"
    "/m/a/1b.mp3\tDelta\tYan\tAlbum One\t\t1\t5000\t\t5\tphone\t1\t2\t3\tok\n"
    "/m/odd\\tdir/new\\nline.mp3\tOdd\tYan\tAlbum One\t\t9\t5000\t\t5\tphone\t1\t2\t3\tok\n"   /* tab and newline in the path */
    "/m/a/noid.mp3\tNoId\tYan\tX\t\t1\t5\t\t5\t\t1\t2\t3\tok\n";                  /* no volume: not trusted, skipped */

static void test_library(void)
{
    struct music_library l;
    CHECK(!music_library_parse(&l, "nope\n", 5));
    CHECK(!music_library_parse(&l, "#flip-music 1\n", 14));                 /* format 1: rebuilt, never misread */
    CHECK(!music_library_parse(&l, "#flip-music 2\n", 14));                 /* format 2 (no album artist, picture): rebuilt */
    CHECK(music_library_parse(&l, INDEX, sizeof INDEX - 1));
    CHECK(l.count == 6);
    CHECK(music_library_find(&l, "/m/odd\tdir/new\nline.mp3") >= 0);       /* the path is exact, not tidied for display */
    for (unsigned i = 1; i < l.count; i++) CHECK(strcmp(l.songs[i - 1].path, l.songs[i].path) < 0);
    int gamma = music_library_find(&l, "/m/a/3.ogg");
    CHECK(gamma >= 0 && !strcmp(l.songs[gamma].title, "Gamma Tab"));        /* control characters never reach a row */
    CHECK(music_library_find(&l, "/m/a/bad.mp3") < 0 && music_library_find(&l, "/card/x.mp3") < 0);
    char b[64]; int untagged = music_library_find(&l, "/m/a/0.mp3");
    CHECK(!strcmp(music_song_title(&l.songs[untagged], b, sizeof b), "0"));
    CHECK(!strcmp(music_song_artist(&l.songs[untagged]), "Unknown artist") && !strcmp(music_song_album(&l.songs[untagged]), "Unknown album"));
    unsigned n, *v = music_view_songs(&l, MUSIC_SONGS, NULL, &n);
    CHECK(n == 6);
    const char *expect[] = {"/m/a/0.mp3", "/m/a/1.mp3", "/m/b/2.mp3", "/m/a/1b.mp3", "/m/a/3.ogg", "/m/odd\tdir/new\nline.mp3"};   /* 0, Alpha, Beta, Delta, Gamma, Odd */
    for (unsigned i = 0; i < n && i < 6; i++) CHECK(!strcmp(l.songs[v[i]].path, expect[i]));
    free(v);
    v = music_view_songs(&l, MUSIC_ALBUM, "Album One" MUSIC_KEY_SEPARATOR "Yan", &n);                  /* numbered tracks first, then titles */
    CHECK(n == 4 && !strcmp(l.songs[v[0]].path, "/m/a/1.mp3") && !strcmp(l.songs[v[1]].path, "/m/a/1b.mp3") && !strcmp(l.songs[v[3]].path, "/m/a/3.ogg"));
    free(v);
    v = music_view_songs(&l, MUSIC_ARTIST, "Unknown artist", &n); CHECK(n == 1); free(v);
    v = music_view_songs(&l, MUSIC_FOLDER, "/m/a", &n); CHECK(n == 4); free(v);
    v = music_view_songs(&l, MUSIC_FOLDER, "/m", &n); CHECK(n == 0); free(v);   /* a folder is not its parent */
    v = music_view_groups(&l, MUSIC_ARTIST, &n);
    CHECK(n == 3);                                       /* Unknown artist, Yan, Zed */
    if (n == 3) { CHECK(!strcmp(music_group_key(&l, MUSIC_ARTIST, v[0], b, sizeof b), "Unknown artist")); CHECK(!strcmp(music_group_key(&l, MUSIC_ARTIST, v[2], b, sizeof b), "Zed")); }
    free(v);
    v = music_view_groups(&l, MUSIC_ALBUM, &n); CHECK(n == 3); free(v);
    v = music_view_groups(&l, MUSIC_FOLDER, &n);
    CHECK(n == 3 && !strcmp(music_group_key(&l, MUSIC_FOLDER, v[0], b, sizeof b), "/m/a"));
    free(v);
    char t[16];
    struct music_song odd = {.path = "/m/caf\xe9 \xff\xc3\xa9.mp3", .title = "", .artist = "", .album = "", .album_artist = "", .picture = "", .volume = "phone"};   /* not UTF-8 */
    CHECK(!strcmp(music_song_title(&odd, b, sizeof b), "caf\xef\xbf\xbd \xef\xbf\xbd\xc3\xa9"));
    music_format_time(t, sizeof t, 187000); CHECK(!strcmp(t, "3:07"));
    music_format_time(t, sizeof t, 3723000); CHECK(!strcmp(t, "1:02:03"));
    music_format_time(t, sizeof t, 999); CHECK(!strcmp(t, "0:00"));
    music_library_free(&l);
    /* a library with nothing in it, and one cut in the middle of a line */
    CHECK(music_library_parse(&l, "#flip-music 3\n", 14) && l.count == 0); music_library_free(&l);
    static const char cut[] = "#flip-music 3\n/m/a.mp3\tA\tB\tC\t\t1\t100\t\t5\tphone\t1\t2\t3\to";
    CHECK(music_library_parse(&l, cut, sizeof cut - 1) && l.count == 0); music_library_free(&l);
}

static const char *Q[] = {"/m/one.mp3", "/m/two.mp3", "/m/three.mp3", "/m/short.mp3"};

static void test_play_pause_release(void)
{
    struct music_player p; reset_world(); music_player_init(&p, &FX, 7);
    CHECK(!music_play(&p, Q, 0, 0) && !music_play(&p, Q, 4, 4));
    CHECK(music_play(&p, Q, 4, 1));
    CHECK(p.state == MUSIC_STARTING && starts == 1 && !strcmp(started_path, "/m/two.mp3") && started_offset == 0);
    CHECK(music_active(&p));
    music_stream_playing(&p, 2000); clock_ms = 12000;
    CHECK(p.state == MUSIC_PLAYING && music_position(&p) == 10000);
    music_toggle(&p);                                     /* pause asked: nothing changes before the answer */
    CHECK(p.state == MUSIC_PLAYING && pauses == 1 && p.control == MUSIC_CONTROL_PAUSE && !release_armed);
    music_toggle(&p); music_pause(&p); CHECK(pauses == 1);  /* keys while waiting are taken, never queued */
    music_control_done(&p, MUSIC_ACK_OK);                 /* paused: the stream stays, a release timer */
    CHECK(p.state == MUSIC_PAUSED && pauses == 1 && release_armed && p.stream_alive && music_position(&p) == 10000);
    clock_ms = 50000; CHECK(music_position(&p) == 10000);  /* a paused clock stands still */
    music_toggle(&p); CHECK(p.state == MUSIC_PAUSED && resumes == 1);   /* resume asked */
    clock_ms += 0; music_control_done(&p, MUSIC_ACK_OK);  /* resume in place: no new stream */
    CHECK(p.state == MUSIC_PLAYING && resumes == 1 && starts == 1 && !release_armed);
    clock_ms = 51000; CHECK(music_position(&p) == 11000);
    music_pause(&p); music_control_done(&p, MUSIC_ACK_OK); music_release(&p);   /* then the stream ends, the place is kept */
    CHECK(!p.stream_alive && stops == 1 && music_position(&p) == 11000);
    music_toggle(&p);                                     /* resume = a new stream from the place */
    CHECK(starts == 2 && started_offset == 11000 && p.state == MUSIC_STARTING);
    music_pause(&p);                                      /* pause before anything was heard */
    CHECK(p.state == MUSIC_PAUSED && stops == 2 && music_position(&p) == 11000);
    music_stream_ended(&p, MUSIC_END_INTERRUPTED);        /* the given-up stream's end changes nothing */
    CHECK(p.state == MUSIC_PAUSED && notices == 0);
    music_player_free(&p);
}

static void test_next_previous_modes(void)
{
    struct music_player p; reset_world(); music_player_init(&p, &FX, 3);
    music_play(&p, Q, 4, 0); music_stream_playing(&p, clock_ms);
    music_next(&p); CHECK(!strcmp(started_path, "/m/two.mp3"));
    music_stream_playing(&p, clock_ms); clock_ms += 4999;
    music_previous(&p); CHECK(!strcmp(started_path, "/m/one.mp3"));     /* under 5 s: the previous song */
    music_stream_playing(&p, clock_ms); clock_ms += 5000;
    music_previous(&p); CHECK(!strcmp(started_path, "/m/one.mp3") && started_offset == 0 && starts == 4);   /* restart */
    music_previous(&p); CHECK(!strcmp(started_path, "/m/short.mp3"));  /* wraps */
    music_stream_playing(&p, clock_ms);
    music_stream_ended(&p, MUSIC_END_FINISHED); CHECK(!strcmp(started_path, "/m/one.mp3"));   /* Repeat all wraps */
    music_set_mode(&p, MUSIC_REPEAT_ONE);
    music_stream_playing(&p, clock_ms);
    music_stream_ended(&p, MUSIC_END_FINISHED); CHECK(!strcmp(started_path, "/m/one.mp3"));   /* same song again */
    music_next(&p); CHECK(!strcmp(started_path, "/m/two.mp3"));         /* the key still moves on */
    music_set_mode(&p, MUSIC_SHUFFLE);
    unsigned seen[4] = {0};
    for (unsigned round = 0; round < 3; round++) {
        memset(seen, 0, sizeof seen);
        for (unsigned i = 0; i < 4; i++) {
            const char *now = music_current(&p);
            for (unsigned k = 0; k < 4; k++) if (!strcmp(now, Q[k])) seen[k]++;
            const char *before = music_current(&p);
            music_stream_playing(&p, clock_ms); music_stream_ended(&p, MUSIC_END_FINISHED);
            CHECK(strcmp(before, music_current(&p)) != 0);   /* never the same song twice in a row */
        }
        for (unsigned k = 0; k < 4; k++) CHECK(seen[k] == 1); /* each song once per round */
    }
    /* seeking: a held key's target, past the end = next */
    CHECK(music_scan_target(10000, 1000, true, 200000) == 20000);
    CHECK(music_scan_target(10000, 6000, true, 200000) == 100000);
    CHECK(music_scan_target(10000, 2000, false, 200000) == 0);
    CHECK(music_scan_target(190000, 3000, true, 200000) == 200000);
    music_set_mode(&p, MUSIC_REPEAT_ALL);
    music_stream_playing(&p, clock_ms);
    const char *at = music_current(&p);
    unsigned half = p.duration_ms / 2; music_seek(&p, half); CHECK(half && started_offset == half && !strcmp(started_path, at));
    music_stream_playing(&p, clock_ms);
    music_seek(&p, p.duration_ms); CHECK(strcmp(started_path, at) != 0 && started_offset == 0);
    music_stream_playing(&p, clock_ms); music_pause(&p); music_control_done(&p, MUSIC_ACK_OK);
    unsigned before = starts; music_seek(&p, 2000);               /* paused: moves, stays paused */
    CHECK(starts == before && p.state == MUSIC_PAUSED && music_position(&p) == 2000 && !p.stream_alive);
    music_player_free(&p);
}

static void test_failures(void)
{
    struct music_player p; reset_world(); music_player_init(&p, &FX, 1);
    music_set_mode(&p, MUSIC_REPEAT_ONE);
    music_play(&p, Q, 4, 0);
    music_stream_ended(&p, MUSIC_END_UNDECODABLE);         /* skipped, even in Repeat one */
    CHECK(notices == 1 && !strcmp(started_path, "/m/two.mp3"));
    music_stream_ended(&p, MUSIC_END_UNDECODABLE); music_stream_ended(&p, MUSIC_END_UNDECODABLE);
    music_stream_ended(&p, MUSIC_END_UNDECODABLE);         /* every song failed: stop, never loop */
    CHECK(p.state == MUSIC_STOPPED && starts == 4 && notices == 4);
    music_toggle(&p); CHECK(starts == 5);                  /* the user may try again */
    music_stream_ended(&p, MUSIC_END_UNAVAILABLE);
    CHECK(p.state == MUSIC_PAUSED && notices == 5);
    music_player_free(&p);
}

static void test_interruptions(void)
{
    struct music_player p; reset_world(); music_player_init(&p, &FX, 1);
    /* 1. The interface hears of the call first: music stops its stream and resumes after, where it was. */
    music_play(&p, Q, 4, 0); music_stream_playing(&p, clock_ms); clock_ms += 30000;
    music_call(&p, true);
    CHECK(p.state == MUSIC_PAUSED && !p.stream_alive && stops == 1 && p.resume_after_call && music_position(&p) == 30000);
    clock_ms += 60000; music_call(&p, false);
    CHECK(p.retry_armed && retry_ms == 800 && starts == 1);
    music_retry(&p); CHECK(starts == 2 && started_offset == 30000 && !strcmp(started_path, "/m/one.mp3"));
    /* 2. The ring reaches the audio service first (the stream is cut), then the interface hears of the call. */
    music_stream_playing(&p, clock_ms); clock_ms += 5000;
    music_stream_ended(&p, MUSIC_END_INTERRUPTED);
    CHECK(p.state == MUSIC_PAUSED && music_position(&p) == 35000 && !p.resume_after_call);
    clock_ms += 2000; music_call(&p, true); CHECK(p.resume_after_call);
    music_call(&p, false); music_retry(&p); CHECK(started_offset == 35000);
    /* 3. A voice note (or anything else) takes the speaker with no call: paused, and stays paused. */
    music_stream_playing(&p, clock_ms); clock_ms += 1000;
    music_stream_ended(&p, MUSIC_END_INTERRUPTED); clock_ms += 6000;
    music_call(&p, true); CHECK(!p.resume_after_call);      /* a call 6 s later did not cause it */
    music_call(&p, false); CHECK(!p.retry_armed && p.state == MUSIC_PAUSED);
    /* 4. Paused by the user before the call: not resumed after it. */
    music_toggle(&p); music_stream_playing(&p, clock_ms); music_pause(&p); music_control_done(&p, MUSIC_ACK_OK);
    music_call(&p, true); music_call(&p, false); CHECK(!p.retry_armed && p.state == MUSIC_PAUSED);
    /* 5. Resumed after the call while the speech route is still closing: refused, tried again, then given up. */
    music_toggle(&p); music_stream_playing(&p, clock_ms); music_call(&p, true); music_call(&p, false); music_retry(&p);
    unsigned before = notices;
    for (unsigned i = 0; i < 5; i++) { music_stream_ended(&p, MUSIC_END_REFUSED); CHECK(p.retry_armed && retry_ms == 1000); music_retry(&p); }
    music_stream_ended(&p, MUSIC_END_REFUSED);
    CHECK(!p.retry_armed && notices == before + 1 && p.state == MUSIC_PAUSED);
    /* 6. A refusal by a ring the interface has not heard of yet, then the call: resumed after it. */
    music_toggle(&p); music_stream_ended(&p, MUSIC_END_REFUSED); music_call(&p, true);
    CHECK(!p.retry_armed && p.resume_after_call);
    music_call(&p, false); CHECK(p.retry_armed);
    /* 7. Pressing pause while a resume is pending cancels it. */
    music_pause(&p); CHECK(!p.retry_armed); music_retry(&p); CHECK(p.state == MUSIC_PAUSED);
    /* 8. Headset unplugged: pause (the stream stays for a quick resume), never resumed by itself. */
    music_toggle(&p); music_stream_playing(&p, clock_ms);
    unsigned paused_before = pauses; music_headset(&p, false); music_control_done(&p, MUSIC_ACK_OK);
    CHECK(p.state == MUSIC_PAUSED && pauses == paused_before + 1 && release_armed);
    music_headset(&p, true); CHECK(p.state == MUSIC_PAUSED);
    music_player_free(&p);
}

static void test_restore_and_library_change(void)
{
    struct music_player p; reset_world(); music_player_init(&p, &FX, 1);
    CHECK(music_restore(&p, Q, 4, 2, 42000));
    CHECK(p.state == MUSIC_PAUSED && starts == 0 && music_position(&p) == 42000 && !strcmp(music_current(&p), "/m/three.mp3"));
    music_toggle(&p); CHECK(starts == 1 && started_offset == 42000);
    struct music_library l;
    static const char text[] = "#flip-music 3\n/m/one.mp3\tA\tB\tC\t\t1\t100\t\t5\tphone\t1\t2\t3\tok\n"
                               "/m/three.mp3\tA\tB\tC\t\t1\t100\t\t5\tphone\t1\t2\t3\tok\n";
    music_library_parse(&l, text, sizeof text - 1);
    music_library_changed(&p, &l);                        /* two and short are gone; three plays on */
    CHECK(p.count == 2 && !strcmp(music_current(&p), "/m/three.mp3") && !strcmp(p.queue[0], "/m/one.mp3"));
    music_stream_playing(&p, clock_ms); music_stream_ended(&p, MUSIC_END_FINISHED);
    CHECK(!strcmp(started_path, "/m/one.mp3"));
    music_library_free(&l); music_player_free(&p);
}

/* An allocation that fails at a shuffle round boundary must not be dereferenced. */
static unsigned allocations_left;
static void *failing_allocate(size_t size) { if (!allocations_left) return NULL; allocations_left--; return malloc(size); }
static void test_shuffle_without_memory_at_a_round_boundary(void)
{
    struct music_player p; reset_world(); music_player_init(&p, &FX, 9);
    music_set_mode(&p, MUSIC_SHUFFLE); music_play(&p, Q, 4, 0);
    music_core_allocate = failing_allocate; allocations_left = 0;     /* every new round fails to allocate */
    for (unsigned i = 0; i < 9; i++) { music_stream_playing(&p, clock_ms); music_stream_ended(&p, MUSIC_END_FINISHED); }
    CHECK(p.state == MUSIC_STARTING && music_current(&p) != NULL);   /* still playing, in order */
    music_next(&p); music_previous(&p); CHECK(music_current(&p) != NULL);
    music_core_allocate = malloc;
    music_set_mode(&p, MUSIC_REPEAT_ALL); music_set_mode(&p, MUSIC_SHUFFLE); CHECK(p.order != NULL);
    music_core_allocate = failing_allocate; allocations_left = 0;
    CHECK(!music_play(&p, Q, 4, 1));                                   /* no queue without memory: refused, not broken */
    music_core_allocate = malloc;
    music_player_free(&p);
}
/* A song whose file was replaced or is on another card is never started; the queue moves on. */
static void test_unplayable_files_are_skipped(void)
{
    struct music_player p; reset_world(); music_player_init(&p, &FX, 1);
    unplayable[0] = "/m/two.mp3";
    music_play(&p, Q, 4, 1);
    CHECK(!strcmp(started_path, "/m/three.mp3") && notices == 1 && starts == 1);
    music_stream_playing(&p, clock_ms); music_previous(&p);            /* back: two is skipped again, forward */
    CHECK(strcmp(started_path, "/m/two.mp3") != 0);
    for (unsigned i = 0; i < 4; i++) unplayable[i] = Q[i];
    unsigned before = starts; music_next(&p);
    CHECK(p.state == MUSIC_STOPPED && starts == before);               /* none left: stops, never loops */
    for (unsigned i = 0; i < 4; i++) unplayable[i] = NULL;
    music_player_free(&p);
}

/* The screen follows only the service's answer; a stale answer means the stream had ended. */
static void test_acknowledged_controls(void)
{
    struct music_player p; reset_world(); music_player_init(&p, &FX, 1);
    music_play(&p, Q, 4, 0); music_stream_playing(&p, clock_ms); clock_ms += 3000;
    music_pause(&p); music_control_done(&p, MUSIC_ACK_FAILED);
    CHECK(p.state == MUSIC_PLAYING && notices == 1 && p.control == MUSIC_CONTROL_NONE);   /* kept, and said */
    music_pause(&p); clock_ms += 500; music_control_done(&p, MUSIC_ACK_STALE);
    CHECK(p.state == MUSIC_PAUSED && !p.stream_alive && music_position(&p) == 3500 && !release_armed);   /* it had ended */
    music_toggle(&p); CHECK(starts == 2 && started_offset == 3500);            /* gone: a new stream from there */
    music_stream_playing(&p, clock_ms); music_pause(&p); music_control_done(&p, MUSIC_ACK_OK);
    music_toggle(&p); music_control_done(&p, MUSIC_ACK_STALE);
    CHECK(starts == 3 && p.state == MUSIC_STARTING);                           /* resume of a dead stream: from there */
    music_stream_playing(&p, clock_ms); music_pause(&p);
    music_next(&p); music_control_done(&p, MUSIC_ACK_OK);                       /* the answer for a replaced stream */
    CHECK(p.state == MUSIC_STARTING);                                          /* changes nothing */
    music_stream_playing(&p, clock_ms); music_pause(&p);
    music_stream_ended(&p, MUSIC_END_INTERRUPTED); music_control_done(&p, MUSIC_ACK_OK);
    CHECK(p.state == MUSIC_PAUSED && p.control == MUSIC_CONTROL_NONE);
    music_player_free(&p);
}
/* Outcomes kept apart. */
static void test_outcomes(void)
{
    struct music_player p; reset_world(); music_player_init(&p, &FX, 1);
    music_play(&p, Q, 4, 0); music_stream_playing(&p, clock_ms);
    music_stream_ended(&p, MUSIC_END_DECODER_FAILED);                          /* part played: said, next song */
    CHECK(notices == 1 && !strcmp(started_path, "/m/two.mp3") && p.failures == 0);
    music_stream_playing(&p, clock_ms);
    unsigned before = starts; music_stream_ended(&p, MUSIC_END_ALERT);
    CHECK(p.state == MUSIC_PAUSED && !p.retry_armed && starts == before && notices == 1);   /* quiet, no retry */
    music_toggle(&p); music_stream_ended(&p, MUSIC_END_OUTPUT_FAILED);
    CHECK(p.state == MUSIC_PAUSED && notices == 2);
    music_toggle(&p); music_stream_ended(&p, MUSIC_END_SERVICE_ENDED);
    CHECK(p.state == MUSIC_PAUSED && notices == 3 && !p.retry_armed);          /* a daemon restart: nothing resumes */
    music_player_free(&p);
}

/* Found on the phone: deleting the current song while it is paused left Now playing on it, the daemon's
 * paused stream and the helper alive. The current song that is deleted (or vanishes) ends its stream at once; the
 * queue goes on in the same state; nothing left: empty. */
static void test_removed_current_song(void)
{
    struct music_player p; reset_world(); music_player_init(&p, &FX, 1);
    music_play(&p, Q, 4, 0); music_stream_playing(&p, clock_ms); clock_ms += 4000;
    music_pause(&p); music_control_done(&p, MUSIC_ACK_OK);
    CHECK(p.state == MUSIC_PAUSED && p.stream_alive && release_armed);
    unsigned before = starts;
    music_song_removed(&p, "/m/one.mp3");                                     /* paused: released, next, still paused */
    CHECK(stops == 1 && !p.stream_alive && !release_armed && starts == before);
    CHECK(p.state == MUSIC_PAUSED && p.count == 3 && !strcmp(music_current(&p), "/m/two.mp3") && music_position(&p) == 0);
    music_song_removed(&p, "/m/three.mp3");                                   /* not the current one: nothing stops */
    CHECK(stops == 1 && !strcmp(music_current(&p), "/m/two.mp3") && p.count == 2);
    music_toggle(&p); music_stream_playing(&p, clock_ms);                     /* playing: the next one plays */
    music_song_removed(&p, "/m/two.mp3");
    CHECK(stops == 2 && p.state == MUSIC_STARTING && !strcmp(started_path, "/m/short.mp3") && started_offset == 0);
    music_stream_playing(&p, clock_ms);
    music_song_removed(&p, "/m/short.mp3");                                   /* the last one: none left */
    CHECK(stops == 3 && p.state == MUSIC_STOPPED && !music_current(&p) && !music_active(&p) && p.count == 0);
    music_stations_removed(&p); CHECK(stops == 3);                            /* no station in it */
    music_song_removed(&p, "/m/short.mp3"); CHECK(stops == 3);                /* nothing more to do */
    /* the end of the queue wraps to its first song */
    music_play(&p, Q, 4, 3); music_stream_playing(&p, clock_ms);
    music_song_removed(&p, "/m/short.mp3"); CHECK(!strcmp(started_path, "/m/one.mp3"));
    /* the file vanishing underneath: the library no longer has the current (paused) song */
    music_stream_playing(&p, clock_ms); music_pause(&p); music_control_done(&p, MUSIC_ACK_OK);
    struct music_library l; before = stops;
    static const char text[] = "#flip-music 3\n/m/two.mp3\tA\tB\tC\t\t1\t100\t\t5\tphone\t1\t2\t3\tok\n";
    music_library_parse(&l, text, sizeof text - 1);
    music_library_changed(&p, &l);
    CHECK(stops == before + 1 && p.state == MUSIC_PAUSED && p.count == 1 && !strcmp(music_current(&p), "/m/two.mp3"));
    music_library_free(&l); music_player_free(&p);
}

static bool same(const char *text, const char *expected) { return text && !strcmp(text, expected); }
static void test_album_artist_and_pictures(void)
{
    static const char text[] =
        "#flip-music 3\n"
        "/m/h1/1.mp3\tOne\tA\tHits\t\t1\t100\t\t5\tphone\t1\t2\t3\tok\n"                     /* Hits by A */
        "/m/h2/1.mp3\tUno\tB\tHits\t\t1\t100\t=\t5\tphone\t1\t2\t3\tok\n"                     /* Hits by B: another album */
        "/m/c/1.mp3\tFirst\tX\tMix\tVarious\t2\t100\t\t5\tphone\t1\t2\t3\tok\n"               /* a compilation: one album */
        "/m/c/2.mp3\tSecond\tY\tMix\tVarious\t1\t100\t\t5\tphone\t1\t2\t3\tok\n"
        "/m/c/3.mp3\tThird\tZ\tMix\tVarious\t3\t100\t/m/c/cover.jpg\t5\tphone\t1\t2\t3\tok\n"
        "/m/c/4.mp3\tFourth\tZ\tMix\tVarious\t4\t100\t=\t5\tphone\t1\t2\t3\tok\n"
        "/m/n/1.mp3\tOdd\t\t\tSolo\t0\t100\tjunk\t5\tphone\t1\t2\t3\tok\n";                  /* no artist: album artist */
    struct music_library l; CHECK(music_library_parse(&l, text, sizeof text - 1) && l.count == 7);
    unsigned n, *v = music_view_groups(&l, MUSIC_ALBUM, &n); char b[1100];
    CHECK(n == 4);                                   /* Hits/A, Hits/B, Mix/Various, Unknown album/Solo */
    if (n == 4) {
        CHECK(!strcmp(music_group_key(&l, MUSIC_ALBUM, v[0], b, sizeof b), "Hits" MUSIC_KEY_SEPARATOR "A"));
        CHECK(!strcmp(music_group_key(&l, MUSIC_ALBUM, v[1], b, sizeof b), "Hits" MUSIC_KEY_SEPARATOR "B"));
        CHECK(!strcmp(l.songs[v[2]].path, "/m/c/3.mp3"));   /* the album's first song with a picture represents it */
        CHECK(same(music_song_picture(&l.songs[v[2]]), "/m/c/cover.jpg"));
        CHECK(!strcmp(music_song_album_artist(&l.songs[v[2]]), "Various"));
        CHECK(!music_song_picture(&l.songs[v[0]]) && same(music_song_picture(&l.songs[v[1]]), "/m/h2/1.mp3"));   /* "=" */
    }
    free(v);
    v = music_view_songs(&l, MUSIC_ALBUM, "Hits" MUSIC_KEY_SEPARATOR "A", &n); CHECK(n == 1); free(v);
    v = music_view_songs(&l, MUSIC_ALBUM, "Mix" MUSIC_KEY_SEPARATOR "Various", &n);
    CHECK(n == 4 && !strcmp(l.songs[v[0]].path, "/m/c/2.mp3"));            /* in track order */
    free(v);
    int second = music_library_find(&l, "/m/c/2.mp3"), odd = music_library_find(&l, "/m/n/1.mp3"), first = music_library_find(&l, "/m/c/1.mp3");
    CHECK(!music_song_picture(&l.songs[second]));
    CHECK(same(music_album_picture(&l, (unsigned)second), "/m/c/cover.jpg"));   /* the album's: track 3 before 4 */
    CHECK(same(music_album_picture(&l, (unsigned)first), "/m/c/cover.jpg"));
    CHECK(!music_album_picture(&l, (unsigned)odd) && !music_song_picture(&l.songs[odd]));   /* "junk" is no picture */
    CHECK(!strcmp(music_song_album_artist(&l.songs[odd]), "Solo") && !strcmp(music_song_artist(&l.songs[odd]), "Unknown artist"));
    v = music_view_groups(&l, MUSIC_ARTIST, &n); CHECK(n == 6); free(v);   /* A B X Y Z Unknown: artists stay artists */
    music_library_free(&l);
}

static void test_plays(void)
{
    struct music_stats st;
    CHECK(!music_stats_parse(&st, "nope\n", 5));
    static const char text[] = "#flip-music-plays 1\n3\t100\tphone\t/m/b.mp3\n1\t300\tphone\t/m/a.mp3\nx\t1\tphone\t/m/c.mp3\n"
                               "2\t50\tphone\trelative.mp3\n4\t10\tphone\t/m/b.mp3\n0\t10\tphone\t/m/z.mp3\n1\t20\tphone\t/m/t\\tab.mp3\n";
    CHECK(music_stats_parse(&st, text, sizeof text - 1) && st.count == 3);   /* bad, relative, duplicate, zero skipped */
    CHECK(music_stats_played(&st, "/m/a.mp3", "phone", 400) && music_stats_played(&st, "/m/new.mp3", "phone", 500));
    CHECK(!music_stats_played(&st, "rel", "phone", 1) && !music_stats_played(&st, "/m/x", "", 1));
    char *out = music_stats_text(&st); struct music_stats again;
    CHECK(out && music_stats_parse(&again, out, strlen(out)) && again.count == 4);
    CHECK(out && strstr(out, "2\t400\tphone\t/m/a.mp3\n") && strstr(out, "/m/t\\tab.mp3"));
    free(out); music_stats_free(&again);
    static const char lib[] =
        "#flip-music 3\n"
        "/m/a.mp3\tAlpha\tA\tX\t\t1\t100\t\t1000\tphone\t1\t2\t3\tok\n"
        "/m/b.mp3\tBeta\tA\tX\t\t1\t100\t\t1000000\tphone\t1\t2\t3\tok\n"
        "/m/new.mp3\tNew\tA\tX\t\t1\t100\t\t1000001\tphone\t1\t2\t3\tok\n"
        "/m/q.mp3\tQuiet\tA\tX\t\t1\t100\t\t5\tphone\t1\t2\t3\tok\n";
    struct music_library l; music_library_parse(&l, lib, sizeof lib - 1);
    unsigned n, *v = music_view_plays(&l, &st, MUSIC_MOST_PLAYED, 1000100, &n);
    CHECK(n == 3 && !strcmp(l.songs[v[0]].path, "/m/b.mp3") && !strcmp(l.songs[v[1]].path, "/m/a.mp3") && !strcmp(l.songs[v[2]].path, "/m/new.mp3"));
    free(v);
    v = music_view_plays(&l, &st, MUSIC_RECENTLY_PLAYED, 1000100, &n);
    CHECK(n == 3 && !strcmp(l.songs[v[0]].path, "/m/new.mp3") && !strcmp(l.songs[v[1]].path, "/m/a.mp3"));
    free(v);
    long long now = 1000100 + 14 * 86400 - 200;              /* 14 days less 200 s after b was added */
    v = music_view_plays(&l, &st, MUSIC_RECENTLY_ADDED, now, &n);
    CHECK(n == 2 && !strcmp(l.songs[v[0]].path, "/m/b.mp3") && !strcmp(l.songs[v[1]].path, "/m/new.mp3"));   /* by title */
    free(v);
    v = music_view_plays(&l, NULL, MUSIC_MOST_PLAYED, now, &n); CHECK(n == 0); free(v);
    music_library_free(&l);
    for (unsigned i = 0; i < MUSIC_STATS_MAX + 5; i++) { char path[32]; snprintf(path, sizeof path, "/m/%04u.mp3", i); music_stats_played(&st, path, "phone", 2000 + i); }
    CHECK(st.count == MUSIC_STATS_MAX);                     /* bounded: the oldest plays went first */
    struct music_stat key = {"/m/a.mp3", "phone", 0, 0}; bool found = false;
    for (unsigned i = 0; i < st.count; i++) found |= !strcmp(st.items[i].path, key.path);
    CHECK(!found);
    char *big = music_stats_text(&st); size_t whole = big ? strlen(big) : 0; free(big);
    music_stats_bound(&st, whole / 2);                      /* the durable write's limit: the oldest plays go */
    big = music_stats_text(&st); CHECK(big && strlen(big) <= whole / 2 && st.count > 0 && st.count < MUSIC_STATS_MAX);
    bool newest = false; for (unsigned i = 0; i < st.count; i++) newest |= !strcmp(st.items[i].path, "/m/1004.mp3");
    CHECK(newest); free(big);
    music_stats_free(&st);
}

static void test_playlists(void)
{
    static const char lib[] =
        "#flip-music 3\n#volume\tphone\t/p\n#volume\tvfat:abcd1234\t/card\n"
        "#playlist\t/p/Music/Road.m3u\n#playlist\t/p/Music/alpha.m3u8\n#playlist\t/p/Music/notes.txt\n#playlist\trel.m3u\n"
        "/p/Music/a.mp3\tA\tX\tY\t\t1\t100\t\t5\tphone\t1\t2\t3\tok\n"
        "/p/Music/sub/b.mp3\tB\tX\tY\t\t1\t100\t\t5\tphone\t1\t2\t3\tok\n"
        "/p/Other/c.mp3\tC\tX\tY\t\t1\t100\t\t5\tphone\t1\t2\t3\tok\n"
        "/card/d.mp3\tD\tX\tY\t\t1\t100\t\t5\tvfat:abcd1234\t1\t2\t3\tok\n"
        "/p/Music/#1.mp3\tHash\tX\tY\t\t1\t100\t\t5\tphone\t1\t2\t3\tok\n";
    struct music_library l; CHECK(music_library_parse(&l, lib, sizeof lib - 1));
    CHECK(l.playlist_count == 2 && !strcmp(l.playlists[0], "/p/Music/alpha.m3u8") && !strcmp(l.playlists[1], "/p/Music/Road.m3u"));
    CHECK(l.volume_count == 2 && !strcmp(l.volumes[1].root, "/card"));
    static const char m3u[] = "\xef\xbb\xbf#EXTM3U\r\n#EXTINF:12,A\r\na.mp3\r\n\r\nsub\\b.mp3\r\n../Other/./c.mp3\r\n"
                              "/storage/ABCD-1234/d.mp3\r\n/storage/emulated/0/Music/a.mp3\r\nhttp://radio.example/x\r\nmissing.mp3\r\n"
                              "file:///p/Music/sub/b%2Emp3\r\n/sdcard/Music/../Music/sub/b.mp3";
    struct music_playlist pl;
    CHECK(music_playlist_parse(&pl, &l, "/p/Music/Road.m3u", m3u, sizeof m3u - 1) && pl.count == 9);
    unsigned *entries, n, *v = music_playlist_songs(&l, &pl, &entries, &n);
    const char *want[] = {"/p/Music/a.mp3", "/p/Music/sub/b.mp3", "/p/Other/c.mp3", "/card/d.mp3", "/p/Music/a.mp3", "/p/Music/sub/b.mp3", "/p/Music/sub/b.mp3"};
    CHECK(n == 7);
    for (unsigned i = 0; i < n && i < 7; i++) CHECK(!strcmp(l.songs[v[i]].path, want[i]));
    CHECK(n == 7 && entries[0] == 0 && entries[4] == 4 && entries[5] == 7);   /* the stream and the missing file are not songs */
    free(v); free(entries);
    char *added = music_playlist_add(&pl, "/p/Music/Road.m3u", (const char *const[]){"/p/Music/sub/b.mp3", "/card/d.mp3", "/p/Music/#1.mp3"}, 3);
    CHECK(added && strlen(added) == sizeof m3u - 1 + strlen("\r\nsub/b.mp3\r\n/card/d.mp3\r\n./#1.mp3\r\n"));
    CHECK(added && !strcmp(added + sizeof m3u - 1, "\r\nsub/b.mp3\r\n/card/d.mp3\r\n./#1.mp3\r\n"));   /* the file's own line ends */
    struct music_playlist again;
    CHECK(added && music_playlist_parse(&again, &l, "/p/Music/Road.m3u", added, strlen(added)) && again.count == 12);
    CHECK(added && again.count == 12 && !strcmp(again.entries[11].path, "/p/Music/#1.mp3"));      /* never read as a comment */
    music_playlist_free(&again); free(added);
    char *removed = music_playlist_remove(&pl, 0);                     /* a.mp3 and its #EXTINF line */
    CHECK(removed && !strcmp(removed, "\xef\xbb\xbf#EXTM3U\r\n\r\nsub\\b.mp3\r\n../Other/./c.mp3\r\n/storage/ABCD-1234/d.mp3\r\n"
                                      "/storage/emulated/0/Music/a.mp3\r\nhttp://radio.example/x\r\nmissing.mp3\r\nfile:///p/Music/sub/b%2Emp3\r\n"
                                      "/sdcard/Music/../Music/sub/b.mp3"));
    free(removed);
    removed = music_playlist_remove(&pl, 8);                           /* the last line, no newline after it */
    CHECK(removed && strlen(removed) == sizeof m3u - 1 - strlen("/sdcard/Music/../Music/sub/b.mp3"));
    free(removed);
    CHECK(!music_playlist_remove(&pl, 9) && errno == EINVAL);
    CHECK(!music_playlist_add(&pl, "/p/Music/Road.m3u", (const char *const[]){"/p/x\ny.mp3"}, 1) && errno == EINVAL);
    CHECK(!music_playlist_add(&pl, "/p/Music/Road.m3u", (const char *const[]){"/p/x\\y.mp3"}, 1) && errno == EINVAL);
    music_playlist_free(&pl);
    CHECK(music_playlist_parse(&pl, &l, "/p/Music/New.m3u", "", 0) && pl.count == 0);   /* a new playlist */
    added = music_playlist_add(&pl, "/p/Music/New.m3u", (const char *const[]){"/p/Other/c.mp3"}, 1);
    CHECK(added && !strcmp(added, "#EXTM3U\n/p/Other/c.mp3\n"));
    free(added); music_playlist_free(&pl);
    CHECK(!music_playlist_parse(&pl, &l, "/p/x.m3u", "a\0b", 3));      /* not text */
    char *big = malloc(MUSIC_PLAYLIST_MAX + 2); memset(big, 'a', MUSIC_PLAYLIST_MAX + 1);
    CHECK(!music_playlist_parse(&pl, &l, "/p/x.m3u", big, MUSIC_PLAYLIST_MAX + 1)); free(big);
    char name[64];
    CHECK(!strcmp(music_playlist_name("/p/Music/Road trip.M3U8", name, sizeof name), "Road trip"));
    CHECK(music_playlist_file("x.M3u") && !music_playlist_file("x.m3ux") && !music_playlist_file("/p/.m3u") && !music_playlist_file(NULL));
    CHECK(music_playlist_name_used(&l, "ROAD") && !music_playlist_name_used(&l, "Roads"));
    music_playlist_new_name(&l, name, sizeof name); CHECK(!strcmp(name, "New playlist 1"));
    CHECK(music_library_playlist_add(&l, "/p/Music/New playlist 1.m3u") && music_library_playlist_add(&l, "/p/Music/New playlist 1.m3u"));
    CHECK(l.playlist_count == 3 && !strcmp(l.playlists[1], "/p/Music/New playlist 1.m3u"));
    music_playlist_new_name(&l, name, sizeof name); CHECK(!strcmp(name, "New playlist 2"));
    music_library_playlist_remove(&l, "/p/Music/alpha.m3u8"); CHECK(l.playlist_count == 2 && !strcmp(l.playlists[0], "/p/Music/New playlist 1.m3u"));
    music_library_free(&l);
}

/* Stock: an alarm (DeskClock) and an emergency alert take AUDIOFOCUS_GAIN_TRANSIENT; music paused by it resumes when
 * it is over (MediaPlaybackService$1 .line 267-277). */
static void test_alarm_and_alert_resume(void)
{
    struct music_player p; reset_world(); music_player_init(&p, &FX, 1);
    music_play(&p, Q, 4, 0); music_stream_playing(&p, clock_ms); clock_ms += 20000;
    music_transient(&p, true);
    CHECK(p.state == MUSIC_PAUSED && stops == 1 && p.resume_after_call && music_position(&p) == 20000);
    music_retry(&p); CHECK(starts == 1);                                       /* nothing while it sounds */
    music_transient(&p, false); CHECK(p.retry_armed && retry_ms == 800);
    music_retry(&p); CHECK(starts == 2 && started_offset == 20000 && !strcmp(started_path, "/m/one.mp3"));
    /* paused by the user while the alarm sounds: stays paused */
    music_stream_playing(&p, clock_ms); music_transient(&p, true); music_pause(&p); music_transient(&p, false);
    CHECK(!p.retry_armed && p.state == MUSIC_PAUSED);
    /* a call during the alarm (the alarm is snoozed): resumed only when both are over */
    music_toggle(&p); music_stream_playing(&p, clock_ms);
    music_transient(&p, true); music_call(&p, true); music_transient(&p, false); CHECK(!p.retry_armed);
    music_call(&p, false); CHECK(p.retry_armed);
    music_retry(&p); music_stream_playing(&p, clock_ms);
    /* the daemon cut the stream for the alert just before the interface said so */
    clock_ms += 1000; music_stream_ended(&p, MUSIC_END_INTERRUPTED); clock_ms += 500;
    music_transient(&p, true); CHECK(p.resume_after_call);
    /* Play pressed during it: refused by the alert, then resumed when it is over */
    music_toggle(&p); music_stream_ended(&p, MUSIC_END_ALERT); CHECK(p.resume_after_call && !p.retry_armed);
    music_transient(&p, false); CHECK(p.retry_armed);
    /* a pause well before the alarm: not resumed */
    music_retry(&p); music_stream_playing(&p, clock_ms); music_pause(&p); music_control_done(&p, MUSIC_ACK_OK);
    clock_ms += 60000; music_transient(&p, true); music_transient(&p, false); CHECK(!p.retry_armed);
    music_player_free(&p);
}

/* A play is counted when a song starts or resumes (stock MediaPlaybackService.play .line 1314), not on a seek. */
static void test_plays_are_counted(void)
{
    struct music_player p; reset_world(); music_player_init(&p, &FX, 1);
    music_play(&p, Q, 4, 1); CHECK(plays == 0);
    music_stream_playing(&p, clock_ms); CHECK(plays == 1 && !strcmp(played_path, "/m/two.mp3"));
    music_seek(&p, 5000); music_stream_playing(&p, clock_ms); CHECK(plays == 1);
    music_pause(&p); music_control_done(&p, MUSIC_ACK_OK); music_toggle(&p); music_control_done(&p, MUSIC_ACK_OK); CHECK(plays == 2);
    music_next(&p); music_stream_playing(&p, clock_ms); CHECK(plays == 3 && !strcmp(played_path, "/m/three.mp3"));
    music_stream_ended(&p, MUSIC_END_ALERT); music_toggle(&p); music_stream_ended(&p, MUSIC_END_ALERT); CHECK(plays == 3);   /* refused: not a play */
    music_player_free(&p);
}

/* Stations (internet radio): addresses in the queue. */
static const char *const LIVE[] = {"http://one.example/a", "https://two.example/b.m3u", "http://three.example/c"};
static void test_live(void)
{
    struct music_player p; reset_world(); music_player_init(&p, &FX, 1);
    CHECK(!music_path_live(NULL) && !music_path_live("") && !music_path_live("/m/one.mp3") && music_path_live(LIVE[0]));
    CHECK(!music_live(&p));
    p.mode = MUSIC_SHUFFLE;
    CHECK(music_play(&p, LIVE, 3, 0) && music_live(&p) && started_offset == 0);
    music_stream_playing(&p, clock_ms); clock_ms += 60000;
    /* a pause lets the station go at once (no paused stream in the service), playing joins it as it is now */
    music_toggle(&p); CHECK(p.state == MUSIC_PAUSED && stops == 1 && pauses == 0 && !p.stream_alive && !p.control);
    music_toggle(&p); CHECK(starts == 2 && started_offset == 0 && resumes == 0 && p.state == MUSIC_STARTING);
    music_stream_playing(&p, clock_ms); clock_ms += 60000;
    /* no seeking, no "restart after 5 s"; the list's order also with Shuffle on */
    music_seek(&p, 1000); CHECK(starts == 2);
    music_next(&p); CHECK(!strcmp(started_path, LIVE[1]));
    music_next(&p); CHECK(!strcmp(started_path, LIVE[2]));
    music_next(&p); CHECK(!strcmp(started_path, LIVE[0]));
    music_stream_playing(&p, clock_ms); clock_ms += 60000;
    music_previous(&p); CHECK(!strcmp(started_path, LIVE[2]));
    /* a library that changes does not take the stations away */
    struct music_library l; CHECK(music_library_parse(&l, INDEX, sizeof INDEX - 1));
    music_library_changed(&p, &l); CHECK(p.count == 3 && music_live(&p) && p.stream_alive); music_library_free(&l);
    music_player_free(&p);
}
static void test_live_lost(void)
{
    static const unsigned wait[] = {1000, 2000, 4000, 8000, 15000, 15000};
    struct music_player p; reset_world(); music_player_init(&p, &FX, 1);
    /* never played: said at once, paused, not another station */
    music_play(&p, LIVE, 3, 1); music_stream_ended(&p, MUSIC_END_UNDECODABLE);
    CHECK(p.state == MUSIC_PAUSED && notices == 1 && starts == 1 && !p.retry_armed && strstr(log_text, "Station unavailable") && p.current == 1);
    /* lost while it plays: the same station again, longer waits, then given up */
    music_toggle(&p); music_stream_playing(&p, clock_ms); clock_ms += 60000; notices = 0;
    for (unsigned i = 0; i < 6; i++) {
        music_stream_ended(&p, i ? MUSIC_END_UNDECODABLE : MUSIC_END_DECODER_FAILED);
        CHECK(p.state == MUSIC_STARTING && music_active(&p) && !p.stream_alive && p.retry_armed && retry_ms == wait[i] && notices == 0);
        music_retry(&p); CHECK(p.stream_alive && !strcmp(started_path, LIVE[1]));
    }
    music_stream_ended(&p, MUSIC_END_UNDECODABLE);
    CHECK(p.state == MUSIC_PAUSED && !p.retry_armed && notices == 1);
    /* a station that plays a second and ends, over and over, is given up too; one that played on starts anew */
    music_toggle(&p); music_stream_playing(&p, clock_ms); clock_ms += 60000; music_stream_ended(&p, MUSIC_END_FINISHED);
    for (unsigned i = 1; i < 6; i++) { music_retry(&p); music_stream_playing(&p, clock_ms); clock_ms += 1000; music_stream_ended(&p, MUSIC_END_FINISHED); CHECK(retry_ms == wait[i]); }
    music_retry(&p); music_stream_playing(&p, clock_ms); clock_ms += 30000; music_stream_ended(&p, MUSIC_END_FINISHED);
    CHECK(p.state == MUSIC_STARTING && retry_ms == 1000);
    /* paused while it waits: stays so; played again: at once */
    unsigned before = starts, stopped = stops;
    music_toggle(&p); CHECK(p.state == MUSIC_PAUSED && !p.retry_armed && stops == stopped);
    music_retry(&p); CHECK(starts == before);
    music_toggle(&p); CHECK(starts == before + 1);
    /* a call while it waits: joined again when the call is over */
    music_stream_playing(&p, clock_ms); clock_ms += 60000; music_stream_ended(&p, MUSIC_END_DECODER_FAILED);
    music_call(&p, true); before = starts; if (p.retry_armed) music_retry(&p);
    CHECK(starts == before && !p.stream_alive);
    music_call(&p, false); CHECK(p.retry_armed); music_retry(&p); CHECK(starts == before + 1);
    /* a call while it plays: let go, joined after */
    music_stream_playing(&p, clock_ms); music_call(&p, true); CHECK(p.state == MUSIC_PAUSED);
    music_call(&p, false); music_retry(&p); CHECK(p.state == MUSIC_STARTING || p.control == MUSIC_CONTROL_RESUME);
    music_player_free(&p);
}

static void test_stop_and_what_end_may_stop(void)
{
    struct music_player p; reset_world(); music_player_init(&p, &FX, 7);
    CHECK(!music_paused(&p));                             /* nothing there */
    music_play(&p, Q, 4, 1); music_stream_playing(&p, clock_ms); CHECK(!music_paused(&p));
    music_pause(&p); CHECK(!music_paused(&p));            /* asked, not answered */
    music_control_done(&p, MUSIC_ACK_OK); CHECK(music_paused(&p));
    music_call(&p, true); CHECK(!music_paused(&p)); music_call(&p, false); CHECK(music_paused(&p));
    music_stop(&p);
    CHECK(p.state == MUSIC_STOPPED && !music_current(&p) && !p.stream_alive && !release_armed && !music_paused(&p));
    music_toggle(&p); music_stop(&p); CHECK(p.state == MUSIC_STOPPED);      /* nothing to play: nothing happens */
    music_play(&p, Q, 4, 0); music_stream_playing(&p, clock_ms);
    music_call(&p, true); CHECK(p.state == MUSIC_PAUSED && !music_paused(&p));   /* the call's pause: it goes on after it */
    music_call(&p, false); CHECK(p.retry_armed && !music_paused(&p));
    music_stop(&p); music_retry(&p); CHECK(p.state == MUSIC_STOPPED);
    music_player_free(&p);
}
int main(void)
{
    test_library(); test_play_pause_release(); test_next_previous_modes(); test_failures(); test_interruptions();
    test_restore_and_library_change();
    test_shuffle_without_memory_at_a_round_boundary(); test_unplayable_files_are_skipped();
    test_acknowledged_controls(); test_outcomes();
    test_removed_current_song(); test_album_artist_and_pictures(); test_plays(); test_playlists();
    test_alarm_and_alert_resume(); test_plays_are_counted();
    test_live(); test_live_lost(); test_stop_and_what_end_may_stop();
    printf("music_core: %d checks, %d failed\n", checks, failures);
    return failures != 0;
}
