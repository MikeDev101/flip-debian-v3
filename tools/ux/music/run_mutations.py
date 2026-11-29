#!/usr/bin/python3 -B
"""Mutation pass: each mutation breaks one rule in a private copy of the code; the test that guards the rule must
then fail. Controls (no mutation) must pass. Nothing in the repository is changed.

    python3 -B tools/ux/music/run_mutations.py [--only PREFIX] [--gui-tree DIR]
Groups: D daemon (flip-audiod.c), H helper (flip-music.c), I index (flip-music-index), C player rules
(music_core.c), V volume identity (music_volume.c), M thumbnail worker (flip-media), G interface (music.c and its
hooks; rebuilds a private copy of the interface, slow). Mutations marked (04a7418) put back a defect of that release;
 the defect found on the phone on 2026-11-18. The P group: pictures, playlists, plays, alarms."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import music_test_support as support

PY = [sys.executable, "-B"]
STREAM = PY + [str(HERE / "test_stream.py")]
INDEX = PY + [str(HERE / "test_index.py")]
GUI = PY + [str(HERE / "test_gui.py")]
MEDIA = PY + ["-m", "unittest"]                               # tests/test_gallery_thumbnails.py, run from the tree root

# (name, file, old, new, test command)
MUTATIONS = [
    ("D1 stop does not wake a worker waiting for PCM", "daemon", "    if (stream_socket >= 0) shutdown(stream_socket, SHUT_RD);\n    pthread_mutex_unlock(&playback_mutex);\n    wake_worker();\n    pthread_join(player, NULL);",
     "    pthread_mutex_unlock(&playback_mutex);\n    pthread_join(player, NULL);", STREAM + ["DaemonStream.test_a_client_that_sends_nothing_cannot_hold_the_speaker"]),
    ("D2 a voice-note pause freezes music", "daemon", "player_owner != (stream_control ? PLAYBACK_STREAM : PLAYBACK_MEDIA)",
     "(player_owner != PLAYBACK_STREAM && player_owner != PLAYBACK_MEDIA)", STREAM + ["DaemonStream.test_stream_controls_are_its_own"]),
    ("D3 media-stop ends music", "daemon", "            : stop_stream ? PLAYBACK_STREAM : stop_record ? PLAYBACK_RECORD : PLAYBACK_MEDIA;",
     "            : stop_stream ? PLAYBACK_STREAM : stop_record ? PLAYBACK_RECORD : stop_media && player_owner == PLAYBACK_STREAM ? PLAYBACK_STREAM : PLAYBACK_MEDIA;",
     STREAM + ["DaemonStream.test_stream_controls_are_its_own"]),
    ("D4 a torn last frame played as if whole", "daemon", "            if (stream_ended && got % (channels * 2)) { write_failed = true; break; }\n", "",
     STREAM + ["DaemonStream.test_a_torn_last_frame_is_an_error_not_a_shift"]),
    ("D5 music starts over an alert", "daemon", "        if (alerting && !ring && !alert) { reply(fd, \"ERROR alert in progress\\n\"); return 0; }\n", "",
     STREAM + ["StreamOwnership.test_an_alert_keeps_the_speaker_from_music"]),
    ("D6 a failed last write reported as played", "daemon", "    else if (!write_failed && (p->stream ? stream_ended : !remaining)) result = \"OK\\n\";",
     "    else if ((p->stream ? stream_ended : !remaining)) result = \"OK\\n\";", STREAM + ["StreamOwnership.test_a_failed_last_write_is_not_reported_played"]),
    ("D7 stream format bounds not checked", "daemon", "stream_rate < 8000 || stream_rate > 48000 || ", "",
     STREAM + ["DaemonStream.test_invalid_formats_open_nothing"]),
    ("H1 seek offset ignored", "helper", "    if (offset_ms) { argv[n++] = \"-ss\"; argv[n++] = seek; }\n", "",
     STREAM + ["Helper.test_seek_lands_where_asked"]),
    ("H2 an interruption reported as the end of the song", "helper", "    if (!strcmp(final, \"ERROR playback cancelled\") || !strcmp(final, \"ERROR pause timeout\")) { say(out); return 2; }",
     "    if (!strcmp(final, \"ERROR playback cancelled\") || !strcmp(final, \"ERROR pause timeout\")) { say(\"OK\\n\"); return 0; }", STREAM + ["Helper.test_a_ring_interrupts_and_the_decoder_goes"]),
    ("H3 a seek past the end is a broken file", "helper", "        if (!played && !offset) { say(\"ERROR cannot decode\\n\"); return 3; }", "        if (!played) { say(\"ERROR cannot decode\\n\"); return 3; }",
     STREAM + ["Helper.test_seek_past_the_end_is_the_end"]),
    ("H4 no address-space limit on the decoder", "helper", "    if (setrlimit(RLIMIT_AS, &memory)) _exit(127);\n", "",
     STREAM + ["ProductionLimits"]),
    ("H5 a refusal (call) reported as unavailable", "helper", "        return alert ? 8 : refused ? 4 : 1;", "        return alert ? 8 : 1;",
     STREAM + ["Helper.test_refused_during_a_call_without_decoding"]),
    ("H6 a broken file reported as played", "helper", "            say(\"ERROR cannot decode\\n\"); return 3;\n        }", "            say(\"OK\\n\"); return 0;\n        }",
     STREAM + ["Helper.test_a_file_that_cannot_be_decoded"]),
    ("H7 a decoder that failed after some audio reported as played (04a7418)", "helper", "        if (!decoder_ok) {\n            if (played) { say(\"ERROR decoder failed\\n\"); return 5; }\n            say(\"ERROR cannot decode\\n\"); return 3;\n        }\n", "",
     STREAM + ["StreamHelper.test_a_decoder_that_fails_after_some_audio"]),
    ("H8 an alert's refusal reported as a call's", "helper", "        return alert ? 8 : refused ? 4 : 1;", "        (void)alert; return refused ? 4 : 1;",
     STREAM + ["StreamHelper.test_an_alert_refuses_and_says_so"]),
    ("H9 a daemon restart reported as unavailable", "helper", "    if (!finished) { say(\"ERROR audio service ended\\n\"); return 7; }", "    if (!finished) { say(\"ERROR audio unavailable\\n\"); return 1; }",
     STREAM + ["StreamHelper.test_a_daemon_restart_ends_the_song_and_its_controls_are_stale"]),
    ("H10 a failed output reported as stopped", "helper", "    if (!strcmp(final, \"ERROR playback failed\")) { say(out); return 6; }", "    if (!strcmp(final, \"ERROR playback failed\")) { say(out); return 2; }",
     STREAM + ["StreamHelper.test_a_failed_output_is_not_the_end_of_the_song"]),
    ("H11 the file's identity not checked", "helper", "    if (identity && ((unsigned long long)info.st_ino", "    if (false && identity && ((unsigned long long)info.st_ino",
     STREAM + ["StreamHelper.test_the_file_must_still_be_the_one_read"]),
    ("H12 the start not owned by the caller's token (04a7418)", "helper", "audio_session_format_stream_open(command, sizeof command, token, 48000, 2)", "audio_session_format_stream_open(command, sizeof command, NULL, 48000, 2)",
     STREAM + ["StreamHelper.test_the_session_is_the_callers_token"]),
    ("I1 a renamed file is read again", "index", "                    candidate = by_identity.get(key)", "                    candidate = None",
     INDEX + ["Index.test_only_changes_are_read"]),
    ("I2 voice recordings indexed as music", "index", 'SKIPPED = {"recordings", "ringtones", "notifications", "alarms"}', 'SKIPPED = {"ringtones", "notifications", "alarms"}',
     INDEX + ["Index.test_what_is_not_music"]),
    ("I3 the library rewritten when nothing changed", "index", "        if LIBRARY.read_bytes() == data:\n            return 0\n", "",
     INDEX + ["Index.test_only_changes_are_read"]),
    ("I4 a removed card's songs forgotten", "index", "            if volume not in present and not volume.startswith(\"unknown:\") and away < MAX_AWAY:", "            if False:",
     INDEX + ["Index.test_microsd_unmounted_and_mounted_again"]),
    ("I5 one unreadable file condemns the rest of its run", "index", "        alone = batch[len(described)]\n        one = run_decoder([alone], 22)                   # a timeout or a crash alone: the decoder's verdict\n        out[alone] = one[0] if one else None\n        pending = pending[len(described) + 1:]",
     "        for alone in batch[len(described):]:\n            out[alone] = None\n        pending = pending[len(batch):]", INDEX + ["Index.test_unreadable_files_never_stop_the_others"]),
    ("I6 a tab in a name splits the row", "index", '.replace(b"\\t", b"\\\\t")', '',
     INDEX + ["Index.test_names_with_tabs_and_newlines_keep_one_row_each"]),
    ("I7 .nomedia ignored", "index", '        if any(entry.name == ".nomedia" for entry in entries):\n            continue\n', "",
     INDEX + ["Index.test_what_is_not_music"]),
    ("I8 a long first index published only at its end", "index", "            read += len(chunk)\n            changed |= publish(",
     "            read += len(chunk)\n            if start + PROGRESS >= len(todo): changed |= publish(", INDEX + ["Index.test_a_long_first_index_cut_short_keeps_what_it_read"]),
    ("I9 no decoder judges every file bad (04a7418)", "index", "        raise DecoderUnavailable() from error             # not started: nothing is known about any file",
     "        return []", INDEX + ["Index.test_no_decoder_judges_nothing_and_installing_one_reads_the_waiting_files"]),
    ("I10 a bad verdict outlives its decoder (04a7418)", "index", '(candidate["state"] != "bad" or (judge and judge == old_judge))', '(True)',
     INDEX + ["Index.test_a_new_decoder_reads_again_what_the_old_one_could_not"]),
    ("I11 names written as UTF-8 text (04a7418: byte FF aborts)", "index", "        lines.append(b\"\\t\".join([escape(os.fsencode(path))]",
     "        lines.append(b\"\\t\".join([escape(path.encode(\"utf-8\"))]", INDEX + ["Index.test_names_that_are_not_utf8_keep_their_bytes"]),
    ("I12 watch lines only after every file is read (04a7418)", "index", [
        ("        for directory in walked:\n            say(b\"D\", escape(os.fsencode(str(directory))))\n", ""),
        ("    say(b\"OK\",", "    [say(b\"D\", escape(os.fsencode(str(d)))) for d in walked]\n    say(b\"OK\",")],
     INDEX + ["Index.test_watch_lines_come_before_any_file_is_read"]),
    ("I13 a .nomedia folder not watched (04a7418)", "index", [
        ("        directories.append(directory)                     # watched even when excluded, to see .nomedia go\n", ""),
        ("            continue\n        art = depth > 0", "            continue\n        directories.append(directory)\n        art = depth > 0")],
     INDEX + ["Index.test_what_is_not_music"]),
    ("I14 the mount point instead of the volume (04a7418)", "index", '            return "vfat:%08x" % int.from_bytes(head[0x27:0x2b], "little")', '            return "vfat:card"',
     INDEX + ["Index.test_the_volume_decides_not_the_mount_point"]),
    ("V1 the C rule reads FAT32's serial at the FAT16 place", "volume", "head[0x42] == 0x29 ? 0x43 : head[0x26] == 0x29 ? 0x27 : 0", "head[0x26] == 0x29 ? 0x27 : 0",
     PY + [str(HERE / "test_volume.py")]),
    ("V2 the C rule takes the first mount, not the closest", "volume", "strlen(mount) >= best", "!found", PY + [str(HERE / "test_volume.py")]),
    ("C1 left restarts after 1 s instead of 5 s", "core", "if (music_position(p) >= 5000)", "if (music_position(p) >= 1000)", "core"),
    ("C2 no resume after a call", "core", "if (music_active(p)) { hold(p); stream_drop(p); p->resume_after_call = true; changed(p); }",
     "if (music_active(p)) { hold(p); stream_drop(p); changed(p); }", "core"),
    ("C3 any old interruption blamed on a call", "core", "now(p) - p->interrupted_at <= 5000", "now(p) - p->interrupted_at <= 60000", "core"),
    ("C4 a broken queue loops forever", "core", "if (++p->failures >= p->count)", "if (++p->failures >= p->count + 1000)", "core"),
    ("C5 refusals retried without end", "core", "else if (p->retries < 5)", "else if (p->retries < 500)", "core"),
    ("C6 headset unplug ignored", "core", "if (!plugged && (music_active(p)", "if (plugged && (music_active(p)", "core"),
    ("C7 a new shuffle round starts with the song just played", "core", "            shuffle(p, false);\n", "            shuffle(p, true);\n", "core"),
    ("C8 a seek past the end stays on the song", "core", "if (p->duration_ms && position >= p->duration_ms) { music_next(p); return; }", "", "core"),
    ("C9 a path tidied like a title (a tab or newline in it is lost)", "core", "unescape(field[i], i > 0 && i < 5);", "unescape(field[i], true);", "core"),
    ("C10 a failed allocation at a shuffle round boundary is dereferenced (04a7418)", "core", "            if (!p->order) return (p->current + 1) % p->count;   /* no memory for a new round: in order */\n", "", "core"),
    ("C11 a song is started without checking its file", "core", "p->fx.playable && !p->fx.playable(p->fx.context, p->queue[p->current])", "false", "core"),
    ("C12 a name that is not UTF-8 shown as it is", "core", "        else { memcpy(buffer + used, \"\\xef\\xbf\\xbd\", 3); used += 3; c++; }", "        else { buffer[used++] = (char)*c++; }", "core"),
    ("C13 Pause shown before the answer (04a7418)", "core", "        p->control = MUSIC_CONTROL_PAUSE; p->fx.pause(p->fx.context);   /* paused when the service says so */\n        return;",
     "        hold(p); p->fx.pause(p->fx.context); p->fx.release_timer(p->fx.context, true); changed(p); return;", "core"),
    ("C14 keys while an answer is awaited send again", "core", "void music_toggle(struct music_player *p)\n{\n    if (p->control) return;\n", "void music_toggle(struct music_player *p)\n{\n    p->control = MUSIC_CONTROL_NONE;\n", "core"),
    ("C15 a stale answer to Resume leaves it silent", "core", "    if (ack == MUSIC_ACK_STALE) { p->stream_alive = false; start(p, p->base_ms); return; }", "    if (ack == MUSIC_ACK_STALE) { p->stream_alive = false; return; }", "core"),
    ("C16 a decoder failure after some audio taken as the end (04a7418)", "core", "        p->fx.notice(p->fx.context, \"Playback unavailable\"); p->failures = 0;\n        p->current = step(p, 1); start(p, 0); return;\n    case MUSIC_END_ALERT:",
     "        p->failures = 0;\n        p->current = step(p, 1); start(p, 0); return;\n    case MUSIC_END_ALERT:", "core"),
    ("C17 an alert's refusal retried", "core", "    case MUSIC_END_ALERT:                              /* an alert has the loudspeaker: wait, quietly, never retry */\n",
     "    case MUSIC_END_ALERT: p->retries = 0; retry_arm(p, 1000); /* fallthrough */\n", "core"),
    ("G15 any answer taken as applied", "gui:music.c", "    music_control_done(&player, reply == PLAT_AUDIO_OK ? MUSIC_ACK_OK : reply == PLAT_AUDIO_STALE ? MUSIC_ACK_STALE : MUSIC_ACK_FAILED);",
     "    (void)reply; music_control_done(&player, MUSIC_ACK_OK);", GUI + ["Gui.test_a_failed_answer_keeps_the_screen_and_says_so"]),
    ("G16 an unscoped stop (04a7418)", "gui:music.c", "    plat_audio_control_session(stream.token, \"stream-stop\\n\", NULL, NULL);", "    plat_audio_control(\"stream-stop\\n\");",
     GUI + ["Gui.test_journey_play_pause_next_back_lid"]),
    ("G17 the Now-playing clock runs with the display dark (04a7418)", "gui:music.c", "    if (!plat_screen_on()) { lv_timer_pause(clock_timer); return; }   /* dark: no periodic wakeup; music_tick() resumes it */\n", "",
     GUI + ["Gui.test_the_now_playing_clock_stops_with_the_display_dark"]),
    ("G18 outcomes above 4 folded into unavailable (04a7418)", "gui:music.c", "how >= 0 && how <= MUSIC_END_ALERT ?", "how >= 0 && how <= 4 ?",
     GUI + ["Gui.test_real_an_alert_keeps_the_speaker_and_music_waits"]),
    ("G5 no update after new watches (late watch, 04a7418)", "gui:music.c", "    if (watch_added) { watch_added = false; index_dirty = true; }\n", "",
     GUI + ["Gui.test_new_watches_are_followed_by_one_more_update_then_none"]),
    ("G6 removing .nomedia is not news (04a7418)", "gui:music.c", ' || !strcmp(event->name, ".nomedia");', ';',
     GUI + ["Gui.test_hidden_files_are_not_news_but_nomedia_is"]),
    ("G7 the decoder's arrival unwatched", "gui:music.c", "            decoder_watch = inotify_add_watch(", "            decoder_watch = -1; if (0) (void)inotify_add_watch(",
     GUI + ["Gui.test_installing_the_decoder_reads_the_waiting_files"]),
    ("G8 a restore not retried when its card comes (04a7418)", "gui:music.c", "    /* Its volume is here and the file is not that file: forget it. Its volume is away: wait for it. */\n",
     "    saved.pending = false; restored = true; return;\n", GUI + ["Gui.test_a_restore_waits_for_its_card"]),
    ("G9 Options open on a path, not the file shown (04a7418)", "gui:music.c", "    if (!k || !s || strlen(s->path) >= sizeof k->path || !song_current(s, &k->seen))",
     "    if ((k && s && !lstat(s->path, &k->seen) && false) || !k || !s || strlen(s->path) >= sizeof k->path || lstat(s->path, &k->seen))",
     GUI + ["Gui.test_options_refused_for_a_file_replaced_since_the_list"]),
    ("G10 Delete opened on whatever the path holds now (04a7418)", "gui:music.c", "    struct music_pick *k = user; if (!pick_valid(k)) return;\n    snprintf(pending_delete",
     "    struct music_pick *k = user;\n    snprintf(pending_delete", GUI + ["Gui.test_delete_never_reaches_a_replacement"]),
    ("G11 the place saved is where the stream began (04a7418)", "gui:music.c", '    snprintf(number, sizeof number, "%u", music_position(&player));',
     '    snprintf(number, sizeof number, "%u", player.state == MUSIC_PLAYING ? player.base_ms : music_position(&player));', GUI + ["Gui.test_an_interface_restart_saves_where_music_is"]),
    ("G12 any file is playable", "gui:music.c", "    bool current = song_current(song_of(path), NULL);", "    bool current = true;",
     GUI + ["Gui.test_a_replaced_file_is_not_played"]),
    ("G13 the volume is not compared", "gui:music.c", "    if (!music_volume_of(s->path, phone_root(), mounts_path(), volume, sizeof volume) || strcmp(volume, s->volume)) return false;\n", "",
     GUI + ["Gui.test_options_refused_after_a_card_swap"]),
    ("G14 Share skips the check", "gui:music.c", "if (pick_valid(k)) apps_share_file(k->path);", "apps_share_file(k->path);", GUI + ["Gui.test_share_and_details_check_the_same_file"]),
    ("G1 a call does not pause music", "gui:apps.c", "\t\tmusic_call_changed(true);", "", GUI + ["Gui.test_incoming_call_pauses_and_the_end_resumes_where_it_was"]),
    ("G2 a held key skips instead of seeking", "gui:music.c", "    if (scanned) music_seek(&player, target);\n    else if", "    if (false) music_seek(&player, target);\n    else if",
     GUI + ["Gui.test_hold_right_seeks_and_release_plays_from_there"]),
    ("G3 no outer card", "gui:apps.c", " if(music_outer_draw(full))return;\n", "", GUI + ["Gui.test_outer_card_follows_pause"]),
    ("G4 the place is not saved", "gui:music.c", "    if (plat_write_file(path, line))", "    if (false && plat_write_file(path, line))",
     GUI + ["Gui.test_resume_where_stopped_after_a_restart"]),
    # ---- A deleted paused song; pictures, playlists, plays, alarms
    ("P1 a deleted paused current song keeps its stream", "core", "    if (current_gone) {\n        stream_drop(p);",
     "    if (current_gone && was_active) {\n        stream_drop(p);", "core"),
    ("P2 a deleted playing current song does not go on", "core", "        if (was_active) { start(p, 0); return; }", "        if (false) { start(p, 0); return; }", "core"),
    ("P3 albums grouped by name only", "core", '    snprintf(buffer, size, "%s" MUSIC_KEY_SEPARATOR "%s", music_song_album(song), music_song_album_artist(song));',
     '    snprintf(buffer, size, "%s" MUSIC_KEY_SEPARATOR "%s", music_song_album(song), "");', "core"),
    ("P4 an album's representative ignores pictures", "core", "        if (px != py) return px ? -1 : 1;\n", "", "core"),
    ("P5 no album picture for a song without its own", "core", "    if (own) return own;", "    return own;", "core"),
    ("P6 a seek counted as a play", "core", "    if (music_active(p)) { start(p, position); p->count_play = false; return; }", "    if (music_active(p)) { start(p, position); return; }", "core"),
    ("P7 plays never forgotten (unbounded)", "core", "    while (stats->count > MUSIC_STATS_MAX) {", "    while (false && stats->count > MUSIC_STATS_MAX) {", "core"),
    ("P8 a Windows separator in a playlist not read", "core", "    for (char *c = text; *c; c++) if (*c == '\\\\') *c = '/';", "", "core"),
    ("P9 a song named #... written as a comment", "core", '        if (inside && (line[0] == \'#\' || line[0] == \' \')) o += sprintf(o, "./");', "", "core"),
    ("P10 its #EXTINF line left behind", "core", '        if (!strncmp(pl->text + previous, "#EXTINF", 7)) start = previous;', "", "core"),
    ("P11 resumed in the middle of a call", "core", "    if (p->resume_after_call && !p->in_call && !p->in_transient) {", "    if (p->resume_after_call && !p->in_transient) {", "core"),
    ("P12 an alarm's end never resumes", "core", "void music_transient(struct music_player *p, bool active) { p->in_transient = active; interruption(p, active); }",
     "void music_transient(struct music_player *p, bool active) { p->in_transient = active; if (active) interruption(p, active); }", "core"),
    ("P13 a stock card path not found", "core", '    if (!root && sscanf(path, "/storage/%4x-%4x/%n", &hi, &lo, &used) == 2 && used == 19) {',
     '    if (false) {', "core"),
    ("P14 Recently added holds everything", "core", "    bool in = kind == MUSIC_RECENTLY_ADDED ? (long long)s->added > now_s - MUSIC_RECENT_WEEKS * 7LL * 86400",
     "    bool in = kind == MUSIC_RECENTLY_ADDED ? true", "core"),
    ("P15 a picture's own title taken for the song's", "index", '            section = "tags" if indent == 2 else "stream" if indent == 6 and current["in_audio"] and not current["stream"] else None',
     '            section = "tags" if indent == 2 else "stream" if indent == 6 and current["audio"] and not current["stream"] else None',
     INDEX + ["Index.test_embedded_pictures_and_album_artist"]),
    ("P16 no bound on a picture's size", "index", "all(1 <= int(side) <= MAX_PICTURE_SIDE for side in picture.groups()[1:])", "True",
     INDEX + ["Index.test_embedded_pictures_and_album_artist"]),
    ("P17 folder pictures not ranked as stock", "index", '    return 1 if lower.endswith(".jpg") else 0\n', '    return 0\n',
     INDEX + ["Index.test_folder_pictures_as_stock_chooses_them"]),
    ("P18 a Download folder's pictures taken", "index", 'NO_FOLDER_ART = {"download", "downloads"}', "NO_FOLDER_ART = set()",
     INDEX + ["Index.test_folder_pictures_as_stock_chooses_them"]),
    ("P19 a top folder's pictures taken", "index", "        art = depth > 0 and os.path.basename", "        art = depth >= 0 and os.path.basename",
     INDEX + ["Index.test_folder_pictures_as_stock_chooses_them"]),
    ("P20 a renamed song looks newly added", "index", '                    rows[(volume, path)] = dict(candidate, state="ok" if candidate["state"] != "bad" else "bad")',
     '                    rows[(volume, path)] = dict(candidate, added=now, state="ok" if candidate["state"] != "bad" else "bad")',
     INDEX + ["Index.test_added_is_kept_through_a_rename"]),
    ("P21 playlist files not listed", "index", '    lines += [b"#playlist\\t" + escape(os.fsencode(path)) for path in sorted(playlists, key=os.fsencode)]\n', "",
     INDEX + ["Index.test_playlist_files_are_listed"]),
    ("P22 album artist not kept", "index", '"album_artist": clean(tags.get("album_artist", "")),', '"album_artist": "",',
     INDEX + ["Index.test_embedded_pictures_and_album_artist"]),
    ("P23 a song's picture refused by the worker", "media", "and path.suffix.lower() not in AUDIO_PICTURES:", ":",
     MEDIA + ["tests.test_gallery_thumbnails.SongPictures.test_each_container_gives_its_picture_at_row_and_now_playing_sizes"]),
    ("P24 the cache budget ignores sizes", "media", "        if used > budget:", "        if False:",
     MEDIA + ["tests.test_gallery_thumbnails.SongPictures.test_mixed_sizes_share_one_byte_budget"]),
    ("P25 deleting the paused song: old song_deleted", "gui:music.c", "    music_song_removed(&player, pending_delete);\n    index_soon();",
     "    const char *current = music_current(&player);\n    if (current && !strcmp(current, pending_delete) && music_active(&player)) music_next(&player);\n    index_soon();",
     GUI + ["Gui.test_delete_the_paused_current_song_releases_it_and_stays_paused"]),
    ("P26 Now playing stays open with nothing left", "gui:music.c", "    if (!current && now_page == page_top()) lv_async_call(now_close, NULL);\n", "",
     GUI + ["Gui.test_delete_the_last_song_closes_now_playing_and_the_music_row"]),
    ("P27 album rows without pictures", "gui:music.c", "            page_row_picture(button, music_song_picture(s), ROW_PICTURE, LV_SYMBOL_AUDIO);\n", "",
     GUI + ["Gui.test_albums_show_their_pictures_and_the_designed_fallback"]),
    ("P28 Now playing never asks for its picture", "gui:music.c", "            if (art) { lv_obj_update_layout(now_page->root); inline_photos_load(NULL); }", "",
     GUI + ["Gui.test_now_playing_shows_the_songs_picture_else_the_note"]),
    ("P29 Remove takes the list position for the file's entry", "gui:music.c", "k->entry = c->entries[row->position];", "k->entry = row->position;",
     GUI + ["Gui.test_remove_from_playlist"]),
    ("P30 a new playlist may replace a file", "gui:music.c", "O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC | O_NOFOLLOW", "O_WRONLY | O_CREAT | O_CLOEXEC | O_NOFOLLOW",
     GUI + ["Gui.test_a_new_playlist_never_replaces_a_file"]),
    ("P31 an alarm does not pause music", "gui:clock.c", "\tmusic_interruption(MUSIC_BY_ALARM, true);", "",
     GUI + ["Gui.test_an_alarm_pauses_music_and_it_resumes_after"]),
    ("P32 music not told the alarm is over", "gui:clock.c", [("\tmusic_interruption(MUSIC_BY_ALARM, false);           /* stock: the alarm abandons its transient audio focus */", ""),
     ("\tmusic_interruption(MUSIC_BY_ALARM, false);           /* the alarm's sound ended (or was refused) */", "")], None,
     GUI + ["Gui.test_an_alarm_pauses_music_and_it_resumes_after"]),
    ("P33 plays not kept", "gui:music.c", "    if (!s || !music_stats_played(&stats, path, s->volume, (long long)time(NULL)) || stats_due) return;", "    return;",
     GUI + ["Gui.test_plays_are_counted_and_kept"]),
    ("P34 a playlist queue not restored", "gui:music.c", "values[1] > MUSIC_RECENTLY_PLAYED", "values[1] > MUSIC_FOLDER",
     GUI + ["Gui.test_a_playlist_queue_is_restored_after_a_restart"]),
    ("P35 a failed playlist write reported as added", "gui:music.c", "    bool saved_now = text && plat_write_file(file, text);", "    bool saved_now = text && (plat_write_file(file, text) || true);",
     GUI + ["Gui.test_a_failed_write_changes_nothing_and_says_so"]),
]


def mutate(path, old, new=None):
    """One replacement, or a list of (old, new) pairs for a mutation that moves code."""
    text = path.read_text()
    for o, n in (old if isinstance(old, list) else [(old, new)]):
        if text.count(o) != 1:
            raise SystemExit("mutation text not found exactly once in %s: %r" % (path, o[:60]))
        text = text.replace(o, n)
    path.write_text(text)


def run(command, env):
    done = subprocess.run(command, env=env, capture_output=True, text=True, timeout=3600)
    return done.returncode


def core_test(directory, core):
    binary = Path(directory) / "core-test"
    built = subprocess.run(["cc", "-std=gnu11", "-O1", "-Wall", "-Wextra", "-I", str(HERE), "-o", str(binary),
                            str(HERE / "test_music_core.c"), str(core)], capture_output=True)
    if built.returncode:
        return 99
    return subprocess.run([binary], capture_output=True, timeout=60).returncode


def gui_tree(source_tree, scratch):
    """A private copy of build/gui with the rest of the tree linked, for one mutated interface build."""
    root = Path(scratch) / "tree"
    (root / "build").mkdir(parents=True)
    shutil.copytree(Path(source_tree) / "build/gui", root / "build/gui", symlinks=True)
    for linked in ("build/input", "build/tools", "build/rootfs-overlay", "tools"):
        os.symlink(Path(source_tree) / linked, root / linked)
    return root


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default="")
    parser.add_argument("--gui-tree", required=True)
    options = parser.parse_args()
    caught = missed = 0
    lines = []
    base_env = dict(os.environ)
    with tempfile.TemporaryDirectory(prefix="music-mutations-", dir=os.environ.get("TMPDIR")) as scratch:
        scratch = Path(scratch)
        # controls
        control = {"core": core_test(scratch, HERE / "music_core.c")}
        lines.append("control core: %s" % ("pass" if control["core"] == 0 else "FAIL"))
        daemon_source = support.daemon_source(scratch / "control")
        for entry in MUTATIONS:
            name, file, old, new, test = entry if len(entry) == 5 else (entry[0], entry[1], entry[2], None, entry[3])
            if not name.startswith(options.only):
                continue
            work = scratch / name.split()[0]
            work.mkdir()
            env = dict(base_env)
            if file == "daemon":
                target = work / "flip-audiod.c"; shutil.copy(daemon_source, target); mutate(target, old, new)
                env["MUSIC_AUDIOD"] = str(target)       # the tests build it beside the headers it includes
                status = run(test, env)
            elif file == "helper":
                target = work / "flip-music.c"; shutil.copy(HERE / "flip-music.c", target); mutate(target, old, new)
                env["MUSIC_HELPER_SOURCE"] = str(target)
                status = run(test, env)
            elif file == "index":
                target = work / "flip-music-index"; shutil.copy(HERE / "flip-music-index", target); mutate(target, old, new)
                env["MUSIC_INDEX"] = str(target)
                status = run(test, env)
            elif file == "volume":
                target = work / "music_volume.c"; shutil.copy(HERE / "music_volume.c", target); mutate(target, old, new)
                env["MUSIC_VOLUME_SOURCE"] = str(target)
                status = run(test, env)
            elif file == "media":
                target = work / "flip-media"; shutil.copy(HERE.parents[2] / "build/rootfs-overlay/usr/local/sbin/flip-media", target)
                mutate(target, old, new)
                env["FLIP_MEDIA_SOURCE"] = str(target)
                done = subprocess.run(test, env=env, cwd=HERE.parents[2], capture_output=True, text=True, timeout=3600)
                status = done.returncode
            elif file == "core":
                target = work / "music_core.c"; shutil.copy(HERE / "music_core.c", target); mutate(target, old, new)
                shutil.copy(HERE / "music_core.h", work / "music_core.h")
                status = core_test(work, target)
            else:
                tree = gui_tree(options.gui_tree, work)
                target = tree / "build/gui" / file.split(":")[1]
                target.unlink() if target.is_symlink() else None
                mutate(target, old, new)
                built = subprocess.run(["make", "-s", "-j8", "-C", str(tree / "build/gui")], capture_output=True)
                env["MUSIC_GUI_BINARY"] = str(tree / "build/gui/flip-ui")
                status = 99 if built.returncode else run(test, env)
                shutil.rmtree(tree, ignore_errors=True)
            ok = status != 0 and status != 99
            caught += ok; missed += not ok
            lines.append("%s %s (test exit %d)" % ("caught" if ok else "MISSED", name, status))
            print(lines[-1], flush=True)
    lines.append("%d caught, %d missed" % (caught, missed))
    print(lines[-1])
    return 1 if missed or control["core"] else 0


if __name__ == "__main__":
    sys.exit(main())
