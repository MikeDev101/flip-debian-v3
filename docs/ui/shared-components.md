# Shared controls, inline media, Share and Search

The component list and the rules are in [STANDARD.md](STANDARD.md#2-components). This page describes how the larger
shared pieces behave.

The shared controls live in `build/gui/ui_components.c`: Options, confirmations, information and Settings rows,
keypad Search, grids and tiles, notification cards and rows. Conversation layout is in `bubble.c`; inline photos,
videos and audio lines, owned by their objects, are in `inline_media.c`. `message_notifications.c` owns the
notification cache, and `outer_card.c` draws calls, alerts and message glances on the outer display. App code supplies
data and actions only; every app file is at zero hand-built widgets and styles.

## Grids

Menu and Gallery use the shared grid and tile. The Menu supplies an app's icon and name; Gallery supplies a placeholder
and fills the tile when its thumbnail is ready. Each grid keeps its own layout, navigation and focus behaviour.

| Menu | Gallery | Gallery scrolled |
| --- | --- | --- |
| !Menu | !Gallery | !Gallery scrolled |

These are phone captures with synthetic data.

## Settings pages

Display, Sound and Date & time share the Settings page layout, slider rows and drop-down rows. Call history and
Notifications share a bounded time label that keeps room for the date without crowding out the caller or sender.
Gallery uses the same centred empty state as other lists; the voice-note recorder uses the shared progress bar.

## Inline media in a conversation

- A photo is shown inside its bubble; a video shows its first frame under a play mark; a voice note is a line that
  plays in place. The centre key opens the focused photo, plays or stops a voice note, or replies to text. Times stay
  visible; Reply, Forward, the remaining Attachments, Details and Delete are in Options.
- Short photo threads shrink the picture only as much as needed to show both messages, with an 8 px gap above the
  softkeys. A message's photos are browsed with Left and Right ([media-navigation.md](media-navigation.md)).
- The photo worker makes 140 px crops in bounded batches (Gallery keeps 70 px). Late results are applied only to live
  objects, and the component owns its buffers. Leaving the thread, Home, the lid, a call, or deleting the objects
  stops playback and cancels preparation and thumbnail jobs. The audio update timer exists only while playing. No
  autoplay and no resident helper.

## Share

Gallery, its viewer, Files, Contacts (a vCard), Note and Music share through one messaging entry point; Forward uses
the same path for text. The saved draft loads before shared content is added. An already-addressed draft asks **Add
to draft?** with Add on the centre key and Cancel on the right; Cancel keeps the recipient, text and attachments.
Sharing a file already attached does not attach it twice. Destinations that do not exist (Bluetooth) are not offered.

## Search

One header, one matching rule, one Erase and Back behaviour and one centred empty state in Contacts, Messages, Call
history, Files, Music and Settings. Contacts keep the native smart-dial matcher. Messages and Call history scan backend
pages until the end or 100 matches; Files filters the directory before paging 40 rows, so a record beyond the first
page can match. File enumeration is bounded at 8192 names and reports a failure rather than a false "No matches" when
the bound is exceeded. Input updates at once and supersedes an older query in flight. An empty result cannot activate
a hidden row that was focused before. Clearing a search brings the selected row back into view. Digits typed on Home
still dial.

## Focused-row actions

Files, Gallery, Conversation, Call history and Wi-Fi use one focused-row control for action labels: a folder opens
with the centre key; files and photos also offer their Options; a withheld caller has no Open action; an empty
conversation keeps Reply.
[Folder](253-row-action-file-folder.png) · [Gallery folder](255-row-action-gallery-folder.png) ·
[Withheld call](257-row-action-withheld-caller.png) · [Empty conversation](259-row-action-empty-thread.png).

## Tests

- ARM fixtures `inline_media_device.c` and `ui_search_device.c` pass under qemu and on the phone with synthetic
  data: cancellation, Home, call interruption, duplicate attachments, keeping an existing draft, Cancel, and records
  beyond the first 50 messages, 100 calls and 40 files.
- Geometry and primary-action fixtures; photo Zoom, Pan and Fit checked on real pixels.
- Phone frames of these screens use isolated mock commands: they prove layout and interaction. Received picture
  messages in a conversation are verified on the phone (journey `picture_bubble`); audible playback of a voice
  note in a conversation has no acceptance of its own.

!Inline photo on the phone
!Inline voice note
!Shared Search control
!Addressed draft confirmation
