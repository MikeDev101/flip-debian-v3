# Radio

Internet radio, in the Music app's player. Works on the Vortex V3 since 2026-12-21; what was not tried there is in GAPS 94. The FM tuner is not
built (GAPS 94). Shown in the Menu only on a phone that has `flip-ffmpeg-live`.

Screens are `build/gui/radio.c`; the queue, Now playing, the outer card, calls, alarms, the headset and the volume keys
are Music's (`build/gui/music.c`, [music-player.md](music-player.md)): a list of stations is a queue whose entries are
addresses instead of files (`music_path_live`, `tools/ux/music/music_core.c`).

## Screens

- **Radio**: what is playing (also when it is a song), My stations, Popular stations, Find stations, Add station.
- **My stations**: starts with three (FIP, SomaFM Groove Salad, Radio Paradise) and keeps up to 100. Options: Share,
  Rename, Remove. The keypad searches the list.
- **Popular stations, Find stations**: the public directory radio-browser.info, at most 40, most played first; only
  stations the phone can play (MP3). Options: Save, Share. "Stations unavailable" offers Retry.
- **Add station**: an address; `http://` is added when it is missing. It is saved and played, and takes the name the
  station gives itself. An address of a `.m3u` or `.pls` list works too.
- **Now playing**: the station, what it says it plays (two lines), and Live, Connecting or Paused. Left and Right change
  the station in the list's order. There is no seeking and no play mode.

Captures `r01` to `r26` in [docs/ui](README.md), light and dark.

## Rules

- Pause lets the station go: nothing is received while it is paused, and Play joins it as it is then.
- A change of network (Wi-Fi to mobile data, or back) is not heard: the station is joined by the new one while the old
  connection plays what it holds ahead, about 5 s. For up to 6 s both are open.
- A lost connection is made again after 1, 2, 4, 8, 15 and 15 s ("Connecting"), then "Station unavailable". A station
  that does not play at all is said at once. The phone never changes to another station by itself.
- A connection that sends nothing for 20 s counts as lost; once the station was heard, one that has been silent for 5 s.
- After a call or an alarm the station is joined again, as a song resumes.
- The place in the songs is saved before a station takes over, and is there after a restart. The station is not.

## Parts

- `flip-music live URL` (`tools/ux/music/flip-music.c`) runs `flip-ffmpeg-live` (`tools/build-media.sh`: FFmpeg, sound only, any format, HLS) through flip-hookd as the media parser's
  user (flip-parse), passes its sound to the audio service, and passes on the station's name and titles.
- `flip-stations` (`tools/ux/radio/`) asks the directory. It sends the search text and nothing about the phone or its
  user, and reports no plays.
- `/var/lib/flip/music/stations`: address, name and info, one station a line (`tools/ux/radio/stations.c`).

## Measured on the phone, before the app (2026-12-21)

Measured with the earlier receiver, mpg123 (flip-ffmpeg-live: not measured yet), with the limits above, sound discarded: about 5 % of one core and 20 MB for a 128 kbps station, http and https.

## Not built

AAC, Ogg and HLS stations; station pictures; resuming the station after a restart; recording; the FM tuner.
