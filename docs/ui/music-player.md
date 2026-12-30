# Music

The Music app, modelled on stock TclMusic (`com.android.music`) on this phone. Verified on the phone (see the README's
"What works now"). Screens are `build/gui/music.c`; playback is `flip-music` (`build/tools/flip-music`), a decoder
that streams PCM into the audio service `flip-audiod`; the library is `flip-music-index`, one published file the
interface reads and keeps current through inotify.

## Screens

- **Music**: Songs, Artists, Albums, Playlists (stock's fourth tab), Folders, and a row for what is playing. Lists
  page 40 rows at a time with Previous and More, as Files; the keypad searches them (the shared type-to-search).
- **Artists, Albums, Folders**: a group opens its songs; Play and Add to playlist on the group (stock
  `AlbumBrowserActivity` / `ArtistAlbumBrowserActivity`). An album's row shows its picture.
- **Playlists**: Shuffle all, Recently added, Most played, Recently played (stock's merged list), then the playlist
  files by name. A playlist is `Music/<name>.m3u` on phone storage (stock keeps playlists in Music); New playlist
  takes stock's name "New playlist N". Add to playlist ("Added to NAME") and Remove from playlist ("Removed") act on
  that entry of the file. Most and Recently played are counted as stock counts them, written at most every 5 s.
  Podcasts (stock, only with podcasts) is not built.
- **Now playing**: title, artist, the song's picture (else its album's, else a note; 120 px, stock 130 dp), elapsed
  and total time, the play mode. Centre plays or pauses; Left and Right go to the previous and next song, held they
  seek (shown at once, applied on release). Options (Stop, then stock `MediaPlaybackActivity`'s): Play mode (Repeat all songs,
  Repeat one song, Shuffle: stock `repeat_mode.xml`), Add to playlist, Share, Details, Delete.

Captures `m01` to `m39` in [docs/ui](README.md) (the Menu tile, each list, search, Now playing and its Options, play
mode, Details, Delete, held seek, Home and the outer display while playing, empty, loading and unavailable states,
long lists, playlists; light and dark).

## Everywhere

- Music keeps playing when the app is left and with the lid closed; Home and the outer display show what plays;
  with the lid closed the volume keys, held, and the ringer key work the player ([outer-display.md](outer-display.md)).
- The headset button, with no call and no viewer on top, plays or pauses the queue (TclMusic's media button);
  unplugging a headset pauses.
- While music plays the volume keys set the media volume and never reach Vibrate or Silent
  ([volume.md](volume.md)).
- A call, a ringing call or an emergency alert stops the stream (flip-music reports each outcome: played, stopped,
  broken file, refused by a call or ring, refused by an alert, decoder or output failure, service ended).
- **A pause lets the sound output go** after 0.3 s, so that key sounds and message tones are heard; playing again starts from the same place.
- **Stop** (Options, first; stations too) ends it: Now playing closes, the queue and the place are forgotten. **End** does the same to what the
  person paused, never to what plays or what a call paused; a song only put back at the start waits on.
- The queue and position are kept across a restart of the interface, unless stopped.
- Before acting on a song (Delete, Share), the file must still be the regular file with the inode, size and time the
  library read.
- While the main display is dark the Now playing clock pauses: no periodic wakeup of its own.

## Not built

Bluetooth audio output (no Bluetooth audio profile yet), podcasts, an equaliser, and a sleep timer.
