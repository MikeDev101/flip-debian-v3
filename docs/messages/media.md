# Media and voice notes

## Voice capture

Voice capture uses this phone's stock `AudioALSAHardware::openInputStream` and `AudioALSAStreamIn::read` through the
native audio owner. There is one microphone and playback owner, a 120-second recording cap, no overwrite, private
files, WAV headers finalised and fsynced, and interruption by a call, Stop or a disconnect. Pause uses a condition
variable; playback can resume from a millisecond offset.

The composer's record, review and attach steps, draft restore, removal and playback are verified on the phone (a
two-second quiet capture became a 6368-byte AAC/M4A file that decodes to 39 936 frames of 16 kHz mono). Recordings
show friendly dates with 12-hour time by default. Back asks before discarding a recording that is in progress, saving
or ready to attach; Cancel keeps it. End returns Home and releases media. An incoming call interrupts media and clears
the message's busy overlay. The same recorder serves the Recorder app ([Recorder](../ui/recorder.md)). Whether the
carrier accepts audio decides whether a new message offers Voice note (stock `allowAttachAudio`; journey
`composer_audio`).

!Recorder
!Review
!Voice playback

## Decoding

`tools/build-media.sh` builds a 3.9 MiB static ARM FFmpeg with a codec whitelist: no network, no desktop toolkit, no
resident service. FFmpeg 7.1.5 and Debian's security-updated ARM zlib archive are checksum-pinned. Decode and
transcode children are limited to one thread, 128 MiB of address space, 35 CPU seconds and 32 MiB of output; the
command-line operations have wall-time limits. Headers, media paths and contents never appear in interface errors.
The FFmpeg and zlib notices ship in `/usr/share/doc/flip-media`.

`flip-media` provides one-shot prepare, list, save and record operations on the private media folders Pictures,
Videos, Music, Recordings and Downloads. Only regular files are decoded, and only inside phone storage or a mounted
microSD card. Cached previews have bounded dimensions and live under `/run`.

## Attachments

Image, file and video pickers and the MMS/SMS routing are connected to the composer. Sent and received images open,
zoom and save; voice notes attach and reopen from a durable draft. Other files can be attached and saved, never
executed. Saves inherit an open descriptor of the source and publish atomically, so closing the viewer or deleting the
original cannot corrupt a requested copy.

- Video: selection, decoding, pause and resume verified on the phone with a three-second synthetic clip. Audio start
  reports real hardware readiness, so the video clock waits for a cold audio HAL instead of running ahead. Pause puts
  the stock output stream in standby and releases the audio wake lock (on the phone: paused, PCM closed, no wake
  lock).
- Images in the viewer are centred on black. Zoom starts at the image centre, the D-pad pans, and Fit restores the
  exact fitted view; an ARM pixel test and phone captures check these controls.
- Sending and receiving picture messages is verified on the phone ([mms-receive-validation.md](mms-receive-validation.md));
  video and audio attachments over the network are host-tested only.

!Draft attachments
!Video selection
!Video playing
!Paused video
!Image viewer

These are phone frames with synthetic content (the colour-bar clip, a synthetic image).

## Input and idle

Key delivery uses LVGL's event mode: local loads keep key order; Back and calls clear deferred actions. Job pipes wake
the event loop directly; job output is capped and allocation failures are handled. Leaving the interface releases
media and saves drafts while native calls continue. Thread lists fetch short SQL previews, not whole MMS bodies; a
download returns a compact result. A spinner exists only while visible, so a hidden one cannot keep the animation timer
running (measured awake on the phone: 5 interface context switches in 5 s; interface PSS 4696 KiB; no media helper or
decoder left after Home).

## Tests

14 native audio tests, 10 process-level draft and send tests, six atomic file-save tests, delayed-input regressions,
27 MMS tests, the idle-overlay regression after a completed send.
