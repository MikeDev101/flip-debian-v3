/* Music: library model and player logic, without any toolkit, so every rule is tested on the host.
 * The interface (music.c) supplies the effects through struct music_effects and forwards what happens to the
 * stream (music_stream_playing / music_stream_ended), to calls, the headset and its timers. */
#ifndef MUSIC_CORE_H
#define MUSIC_CORE_H
#include <stdbool.h>
#include <stddef.h>

/* ---- library (the published index, tools/ux/music/flip-music-index) ---- */
/* A song and the identity of the file it was read from: the volume (flip-music-index: "phone", "vfat:…") and the
 * file's inode, size and modification time. Anything acted on is checked against this first. picture: "" none, "="
 * a picture inside the file itself (ID3 APIC, MP4 covr, FLAC/Vorbis picture), else the folder's image file (stock
 * ThumbnailUtils.createAudioThumbnail order). added: when the index first saw the file (seconds since 1970). */
struct music_song { const char *path, *title, *artist, *album, *album_artist, *picture, *volume; unsigned track, duration_ms;
                    unsigned long long added, ino, size, mtime_ns; };
struct music_volume_root { const char *id, *root; };          /* "#volume" lines: what is mounted where */
struct music_library { struct music_song *songs; unsigned count; char *text;   /* songs sorted by path */
                       struct music_volume_root *volumes; unsigned volume_count;
                       char **playlists; unsigned playlist_count; };              /* playlist files, by name */
/* Parses an index text, format 3 (takes no ownership of `text`); only rows in state "ok" are songs. false: not an
 * index of this format (an older library is rebuilt by the next update). */
bool music_library_parse(struct music_library *library, const char *text, size_t length);
void music_library_free(struct music_library *library);
int music_library_find(const struct music_library *library, const char *path);   /* index or -1 */
/* What the screens show for a song: the tag, or the stock fallbacks (file name without extension, "Unknown artist",
 * "Unknown album"). The title buffer is filled only when the tag is empty. The album artist is the album artist tag,
 * else the artist. */
const char *music_song_title(const struct music_song *song, char *buffer, size_t size);
const char *music_song_artist(const struct music_song *song);
const char *music_song_album(const struct music_song *song);
const char *music_song_album_artist(const struct music_song *song);
void music_field_escape(char **out, const char *end, const char *text);   /* tab-separated field escape, bounded */
void music_format_time(char *out, size_t size, unsigned ms);    /* 3:07, 1:02:03 */
/* The picture to show for a song: its own (the file, or its folder's image), NULL if none; for an album, the first
 * song of the album (in album order) that has one. */
const char *music_song_picture(const struct music_song *song);
const char *music_album_picture(const struct music_library *library, unsigned song);

/* Views: indices into library->songs, in the order a screen lists them. Caller frees. An album is an album name
 * and its album artist: the key is "album" MUSIC_KEY_SEPARATOR "album artist" (two albums of one name by two
 * artists are two albums). The playlists and the lists made from plays are views too (music_playlist_songs,
 * music_view_plays). */
#define MUSIC_KEY_SEPARATOR "\x1f"
enum music_view { MUSIC_SONGS, MUSIC_ARTIST, MUSIC_ALBUM, MUSIC_FOLDER, MUSIC_PLAYLIST, MUSIC_RECENTLY_ADDED,
                  MUSIC_MOST_PLAYED, MUSIC_RECENTLY_PLAYED };
unsigned *music_view_songs(const struct music_library *library, enum music_view kind, const char *key, unsigned *count);
/* Distinct artists / albums / folders, sorted, as one representative song index each (its artist, album, folder);
 * an album's representative is its first song (album order) with a picture, else its first song. */
unsigned *music_view_groups(const struct music_library *library, enum music_view kind, unsigned *count);
const char *music_group_key(const struct music_library *library, enum music_view kind, unsigned song, char *buffer, size_t size);

/* ---- plays (stock MusicUtils.updatePlayRecord: a play counted each time a song starts or resumes) ---- */
#define MUSIC_STATS_MAX 1000                 /* songs remembered; the one played longest ago goes first */
#define MUSIC_RECENT_WEEKS 2                 /* stock "numweeks" default: Recently added */
struct music_stat { char *path, *volume; unsigned count; long long last; };
struct music_stats { struct music_stat *items; unsigned count; };          /* sorted by path, then volume */
bool music_stats_parse(struct music_stats *stats, const char *text, size_t length);   /* false: not this format */
void music_stats_free(struct music_stats *stats);
bool music_stats_played(struct music_stats *stats, const char *path, const char *volume, long long now_s);
char *music_stats_text(const struct music_stats *stats);                   /* caller frees; NULL: no memory */
void music_stats_bound(struct music_stats *stats, size_t bytes);           /* the oldest plays go until the text fits */
/* Recently added (added in the last MUSIC_RECENT_WEEKS, by title), Most played (by count), Recently played (by the
 * last play), as stock PlaylistBrowserActivity/TrackBrowserActivity list them. Caller frees. */
unsigned *music_view_plays(const struct music_library *library, const struct music_stats *stats, enum music_view kind,
                           long long now_s, unsigned *count);

/* ---- playlists: M3U files, as stock MediaProvider keeps them (playlist/M3uPlaylistPersister: lines that are not
 * empty and do not start with "#" are paths, "\\" read as "/", relative to the playlist's folder; written back as
 * "#EXTM3U" and one path per line). Paths of the stock phone (/storage/emulated/0, /sdcard, /storage/XXXX-XXXX for a
 * card) are read as the same places here. Editing keeps every other line of the file as it was. */
struct music_entry { char *path; size_t start, end; };       /* a member, resolved, and its line in text */
struct music_playlist { char *text; size_t length; struct music_entry *entries; unsigned count; };
#define MUSIC_PLAYLIST_MAX (1024 * 1024)
bool music_playlist_parse(struct music_playlist *playlist, const struct music_library *library, const char *file,
                          const char *text, size_t length);                 /* false: not a text playlist, or too big */
void music_playlist_free(struct music_playlist *playlist);
/* The members that are songs of the library, in order (a song may be there twice); entries[i]: its entry. */
unsigned *music_playlist_songs(const struct music_library *library, const struct music_playlist *playlist,
                               unsigned **entries, unsigned *count);
/* The file's new text with `songs` appended, or without entry `entry` (and the #EXTINF line just before it). NULL:
 * no memory, or a path that a playlist line cannot hold (a newline, a backslash; errno EINVAL), or too big. */
char *music_playlist_add(const struct music_playlist *playlist, const char *file, const char *const *songs, unsigned count);
char *music_playlist_remove(const struct music_playlist *playlist, unsigned entry);
const char *music_playlist_name(const char *file, char *buffer, size_t size);   /* "Mix" for ".../Mix.m3u" */
bool music_playlist_file(const char *name);                                      /* .m3u or .m3u8 */
bool music_playlist_name_used(const struct music_library *library, const char *name);   /* any case */
void music_playlist_new_name(const struct music_library *library, char *out, size_t size);   /* "New playlist N" */
/* The interface's own changes, shown before the next index publishes them. */
bool music_library_playlist_add(struct music_library *library, const char *file);
void music_library_playlist_remove(struct music_library *library, const char *file);

/* ---- player ---- */
enum music_mode { MUSIC_REPEAT_ALL, MUSIC_REPEAT_ONE, MUSIC_SHUFFLE };         /* stock "Play mode": one of three */
enum music_state { MUSIC_STOPPED, MUSIC_STARTING, MUSIC_PLAYING, MUSIC_PAUSED };
/* How a stream ended (flip-music's exit status): each outcome its own, never folded into "played". */
enum music_end { MUSIC_END_FINISHED = 0, MUSIC_END_UNAVAILABLE = 1, MUSIC_END_INTERRUPTED = 2,
                 MUSIC_END_UNDECODABLE = 3, MUSIC_END_REFUSED = 4, MUSIC_END_DECODER_FAILED = 5,
                 MUSIC_END_OUTPUT_FAILED = 6, MUSIC_END_SERVICE_ENDED = 7, MUSIC_END_ALERT = 8 };
/* The audio service's answer to a pause or resume (OK applied, SKIPPED stale, anything else failed). */
enum music_ack { MUSIC_ACK_OK, MUSIC_ACK_STALE, MUSIC_ACK_FAILED };

struct music_effects {
    void (*start)(void *context, const char *path, unsigned offset_ms);   /* a new stream; any old one is gone */
    void (*stop)(void *context);                                         /* end the stream now (stream-stop) */
    void (*pause)(void *context);                                        /* stream-pause; answer: music_control_done */
    void (*resume)(void *context);                                       /* stream-resume; answer: music_control_done */
    void (*changed)(void *context);                                      /* state or song changed: redraw */
    void (*release_timer)(void *context, bool armed);                    /* MUSIC_RELEASE_MS after a pause: music_release() */
    void (*retry_timer)(void *context, unsigned ms);                     /* 0 cancels; then music_retry() */
    void (*notice)(void *context, const char *text);                     /* one toast */
    long long (*now)(void *context);                                     /* CLOCK_MONOTONIC ms */
    unsigned (*duration)(void *context, const char *path);               /* from the library; 0: unknown */
    bool (*playable)(void *context, const char *path);                   /* still the file the library read */
    void (*played)(void *context, const char *path);                     /* a song started or resumed (a play) */
    void *context;
};

#define MUSIC_QUEUE_MAX 20000
/* How long a paused song keeps its stream, and with it the phone's one sound output: time enough for a second press,
 * no more, as key sounds and message tones are silent meanwhile. Later it starts again from its place. */
#define MUSIC_RELEASE_MS 300
/* Every allocation of the player goes through this (tests make it fail; the player must survive that). */
extern void *(*music_core_allocate)(size_t size);
struct music_player {
    struct music_effects fx;
    char **queue; unsigned count, current;    /* the queue owns copies of the paths */
    unsigned *order; unsigned order_at;       /* shuffle: a permutation of the queue, walked in order */
    enum music_mode mode;
    enum music_state state;
    bool stream_alive;                        /* a stream exists (playing or paused in the daemon) */
    unsigned base_ms;                         /* position when the clock last started or stopped */
    long long clock_from;                     /* PLAYING: monotonic ms the position counts from */
    unsigned duration_ms;                     /* of the current song, from the library (0: unknown) */
    unsigned failures;                        /* songs in a row that could not be played */
    bool resume_after_call, in_call;          /* resume when the call (and any alarm or alert) is over */
    bool in_transient;                        /* an alarm or an emergency alert has the loudspeaker */
    bool count_play;                          /* the stream starting is a play (not a seek within the song) */
    long long interrupted_at;                 /* an outside stop (ring, voice note, alert): a call may explain it */
    unsigned retries; bool retry_armed;
    enum { MUSIC_CONTROL_NONE, MUSIC_CONTROL_PAUSE, MUSIC_CONTROL_RESUME } control;   /* one at a time, unanswered */
    unsigned seed;
};

void music_player_init(struct music_player *player, const struct music_effects *effects, unsigned seed);
void music_player_free(struct music_player *player);
/* Plays `paths` from `first` (the queue takes copies). false: nothing to play (or out of memory). */
bool music_play(struct music_player *player, const char *const *paths, unsigned count, unsigned first);
/* Restores a queue without playing: Now playing shows it paused at `position_ms` (resume where stopped). */
bool music_restore(struct music_player *player, const char *const *paths, unsigned count, unsigned current,
                   unsigned position_ms);
const char *music_current(const struct music_player *player);     /* path or NULL */
unsigned music_position(const struct music_player *player);
bool music_active(const struct music_player *player);              /* playing or about to (the status-bar mark) */
/* A queue may hold stations (http:// or https:// addresses, internet radio) instead of songs (absolute paths). */
bool music_path_live(const char *path);
bool music_live(const struct music_player *player);                /* the current one is a station */

void music_toggle(struct music_player *player);                     /* centre key */
void music_pause(struct music_player *player);
void music_next(struct music_player *player);                       /* right key / end of a song */
void music_previous(struct music_player *player);                   /* left key: restart after 5 s, else previous */
void music_seek(struct music_player *player, unsigned position_ms); /* held left/right released */
void music_stop(struct music_player *player);                       /* over: the stream, the queue and the place in it */
/* Paused by the person and by nothing else: not by a call, an alarm or a lost connection, after which it goes on. */
bool music_paused(const struct music_player *player);
void music_set_mode(struct music_player *player, enum music_mode mode);
/* The stock seek while left/right is held (MediaPlaybackActivity.scanForward/scanBackward): the position moves
 * 10x real time for the first 5 s of the hold, then 40x. Returns the target for a hold of `held_ms`. */
unsigned music_scan_target(unsigned from_ms, unsigned held_ms, bool forward, unsigned duration_ms);

/* What happened. */
void music_stream_playing(struct music_player *player, long long started_ms);
void music_stream_ended(struct music_player *player, enum music_end how);
/* The answer to the pause or resume in flight. Nothing on screen changes before it: OK applies it, STALE means the
 * stream had already ended (paused there; a resume starts it again from there), FAILED keeps the state and says so. */
void music_control_done(struct music_player *player, enum music_ack ack);
void music_call(struct music_player *player, bool active);           /* a call started (ring or dial) / ended */
/* An alarm or an emergency alert starts or stops sounding (stock: AUDIOFOCUS_GAIN_TRANSIENT, DeskClock
 * AsyncRingtonePlayer, CellBroadcastAlertAudio): music pauses and resumes when it is over, where it was. */
void music_transient(struct music_player *player, bool active);
void music_headset(struct music_player *player, bool plugged);      /* unplug pauses (AUDIO_BECOMING_NOISY) */
void music_release(struct music_player *player);                     /* the pause timer fired */
void music_retry(struct music_player *player);                       /* the retry timer fired */
/* The library was rebuilt: songs no longer in it leave the queue, the current one too (see music_song_removed). */
void music_library_changed(struct music_player *player, const struct music_library *library);
/* A file was deleted: it leaves the queue. If it was the current song its stream ends now and the queue goes on with
 * the next song in the same state (playing plays, paused stays paused); none left: the queue is empty. */
void music_song_removed(struct music_player *player, const char *path);
void music_stations_removed(struct music_player *player);          /* every station leaves the queue, the same way */
#endif
