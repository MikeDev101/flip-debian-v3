# Recorder

Stock: `system/priv-app/TctSoundRecorder` (package com.android.soundrecorder, label "Recorder"). Its strings that
apply here: "Recorder", "Recordings", "Discard recording?", "Discard", "File has been saved", "Delete this
recording?", "No Recordings". Stock records AMR/3GPP/AAC by a setting; ours records what the voice-note recorder
records (AAC in .m4a, `flip-media record`), the one format every part of the OS already plays and shares.

## What it is

The same recorder Messages uses for a voice note (`media.c`, one opener `recorder_open`), with one difference: a
recording is **kept** when it stops instead of being attached. No second recorder, no second list:

| Screen | Keys | Notes |
| --- | --- | --- |
| Recorder ([490](490-recorder.png)) | left **Recordings**, centre **Record** / **Stop**, right **Back** | the microphone, the time, the level bar |
| Recording | centre **Stop** (kept: "File has been saved"; ready for the next) | Back asks "Discard recording?": **Discard** (left) leaves no file, **Cancel** goes on recording |
| Recordings ([492](492-recorder-recordings.png)) | Files on phone storage's `Recordings` folder | play, Rename, Details, Share, Delete: the shared file Options |

Files are named as voice notes are (`Voice note YYYY-MM-DD HH.MM.SS.m4a`) in `/var/lib/flip/media/Recordings`, so
Files, Gallery's player and Share treat both alike. Leaving the app (Home, a call, the lid) stops and keeps a
recording, as `media_interrupt` does for a voice note.

## Not carried over

Stock's FM-radio and call-recording sources (there is no FM radio, and call recording is not built), its format
setting (one format), and
its own list screen (Files' list is the shared one, with search and Select).

## Tests

- Host: `tools/ux/recorder/test_recorder_ui.py` (the real GUI under qemu: Record keeps one recording in Recordings;
  Recordings opens the folder; Back while recording asks, Discard leaves the recorder, Cancel keeps recording).
- Phone: journey `recorder` (record about 4 s with the real microphone, the kept file is not empty; Discard leaves
  no file; Recordings in Files; Cancel, then Delete removes exactly the new one).
