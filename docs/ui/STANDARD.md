# UI standard

The standard every screen of the interface is held to: the concepts that apply everywhere, the shared components
screens are built from, what each app offers, and the rules a change must pass. Where [DESIGN.md](DESIGN.md)
differs, this document applies.

## 1. Concepts

Each concept applies to every screen, not only the one where it was first needed.

| # | Concept | Means, on every screen |
|---|---|---|
| C1 | **One row, one look** | lists are flat full-width rows with a 1 px divider; no boxes touching, no shadows; 8 px between separate items (bubbles, tiles) |
| C2 | **Say it once, say it short** | nothing on screen that an icon, a switch, the title or the status bar already says; one line per row unless the second line is what the user came to read |
| C3 | **Time is content, status is detail** | times and dates stay visible (short); Delivered/Read, sizes, numbers behind a contact, technical values live under Options › Details |
| C4 | **Centre key = the obvious thing** | centre = primary action of the focused item; left = Options (or the one secondary action); right = Back/Cancel, or Erase while a field has text; destructive actions never on the centre key |
| C5 | **Options is the same everywhere** | title "Options", centre "Select", same order: act on it (Reply/Call/Open), Share, Edit/Rename, Details, Delete; in a text field the page's own entries, then Copy (the whole text, never a password's) and Paste (only while the clipboard holds text); a message's Copy text beside Forward |
| C6 | **Content shows itself** | a photo is shown as a photo, a voice note plays in place, a contact shows a name not a number, an attachment is not a file name; previews wherever content exists (chat, files, notifications, share picker) |
| C7 | **Everything that is content can be shared** | photo, video, voice note, file, contact, message text: Share › Message or, for files, Bluetooth, from every place the item appears |
| C8 | **Every long list can be searched** | type-to-search with the keypad in Contacts, Messages, Call history, Files, Settings; same field, same "No matches" |
| C9 | **Every state is designed** | empty, loading, failed, no permission, offline: one centred short line (and the useful action on the centre key), never a blank page, never developer wording |
| C10 | **Focus is never in doubt** | the focused item is obvious in light and dark; nothing is cut off; moving focus never moves or resizes content |
| C11 | **Same thing, same word, same place** | one vocabulary (Open / Select / Change / Reply / Share / Delete / Erase / Back / Cancel), one spelling (Wi-Fi), one place for each softkey role |
| C12 | **Both appearances, both displays** | every screen is captured in light and dark; every event that matters with the lid closed has an outer-display state |

### Geometry

- Rows: 44 px for one line, 56 px for two, chosen by content; fixed-width icon column; icon and text vertically
  centred; a 1 px bottom divider. Information rows (label and value) are 44 px with no icon and the value
  right-aligned.
- The focus border is reserved before focus, so a focused row keeps its position and size; only the border's
  opacity changes.
- Conversation bubbles: 8 px apart and 8 px from the sides, 8 px corners, at most 82 % of the width, received on the
  left and sent on the right; the time small and muted at the bottom right.
- Settings forms (sliders, drop-downs) have 16 px outer insets; a slider shows its value beside its label.
- Confirmations put the destructive action on the left softkey and Cancel on the right, with nothing on the centre.
- Lists show whole rows; text that does not fit ends in "...".

## 2. Components

App code composes shared components; it does not call `lv_*_create` or `lv_obj_set_style_*` itself. A new need
becomes a new component (or a parameter of one) used by every screen that has that need. The components are in
`build/gui/shell.c`, `ui_components.c`, `bubble.c`, `inline_media.c` and `outer_card.c`; their interface is
`build/gui/flipui.h`.

| Component | Functions | Used by |
|---|---|---|
| Page, title, softkeys | `page_push`, `page_set_title`, `page_set_softkeys`, `page_set_fullscreen` | every screen; Camera is full screen with the softkeys over the picture |
| List and rows | `page_list`, `list_item`, `page_row_style`, `page_row_time`, `page_row_photo`, `page_row_thumbnail`, `page_message_row`, `page_notice_row` | every list; call history and notification times use the bounded time label |
| Setting rows | `page_setting_row`, `page_summary_whole`, `page_slider_row`, `page_choice_row`, `page_wifi_row` | Settings and any app with a switch, slider or choice; `page_summary_whole` where the summary is a sentence or number the person needs whole (Call forwarding, Call waiting) |
| Information rows | `page_info_row`, `page_info` | About phone, Settings facts, Details of files, photos, calls and messages |
| Empty state | `page_empty` | every list and page that can be empty or unavailable |
| Confirmation | `page_confirm`, `page_confirm_choice` | every delete, Restart and Power off, sharing into an addressed draft |
| Options menu | `page_options`, `page_options_each`, `page_options_file`, `page_options_owned` | Contacts, Gallery and the viewer, Files, the composer, Menu, Clock, Alerts, Music, Note, Terminal |
| Text field | `page_textarea`, `page_field_options`, `page_clipboard_copy` | every text field; Erase/Back logic is in the shell |
| Search | `page_search_*` | Contacts, Messages, Call history, Files (full-collection adapters), Music, Settings, Legal info |
| Select mode | `page_select_mode`, `page_select_toggle`, `page_select_all`, `page_selected`, `page_select_options`, `page_picks_*` | Note, Messages, Call history, Files, Gallery |
| Grids | `page_grid`, `page_grid_paged`, `page_grid_tile`, `page_grid_picture` | Menu (pages of nine with dots), Gallery, Speed dial, Shortcuts |
| Bubble and inline media | `bubble_add`, `bubble_set_line`, `inline_photo`, `inline_video`, `inline_audio_line` | conversations: a photo, a video's first frame under a play mark, the voice-note line |
| Picture surfaces | `page_picture`, `page_photo`, `page_mark` | the viewer, Camera, the E-Label pictograms |
| Toast, busy, loading | `shell_toast`, `shell_toast_outcome`, `page_busy`, `page_loading`, `page_progress` | outcomes of saves and sends; operations a page owns ([busy-operations.md](busy-operations.md)); the shared loader ([shared-loading.md](shared-loading.md)) |
| Share | `apps_share_file`, `apps_share_files`, `apps_share_text` | Gallery and the viewer, Files (recordings included), Forward, Contacts (vCard), Note, Music |
| Outer-display card | `outer_card`, `outer_clock`, `outer_playing`, `outer_view` | calls, alerts, messages, alarms; what plays with its picture; the camera ([outer-display.md](outer-display.md)) |
| Tabs | `page_tabs_strip`, `page_tabs_key` | Clock (Alarm, Timer, Stopwatch) |
| Running time | `page_time_face`, `page_time_face_set` | Clock's Timer and Stopwatch: 48 px while it fits, 28 px beyond |
| Page of text | `page_text_file`, `page_text_file_scroll` | Files' text viewer, Legal info: one 16 KB window in memory, cut at a line's end |
| Volume panel | `page_volume_panel` | every volume key ([volume.md](volume.md)) |
| Links and parts of a text | `page_text_links`, `link_choose`, `text_select_open` | conversations, received files ([links.md](links.md)); a new text with links uses these |
| Symbols | `page_symbols` | `*` in any field and in the Terminal: stock's symbol table |

`page_field_options` gives a field's Copy and Paste to its page's own Options; where the page's left key is free the
shell shows "Options" with only those entries. One in-memory clipboard holds text only; a number field takes the first number's dial characters; a paste past the
field's limit is refused whole.

### Enforcement

`tools/ui-component-lint.py` (part of `tools/ui-checks.sh`) counts, per app file, widgets created and styles set
directly instead of through a shared component, against `tools/ui-component-baseline.txt`. The allowance only goes
down; every app file is at zero widgets and zero styles. A change that adds hand-built UI to an app file fails the
check.

### Not yet shared

- A message's own Options (filled as the message loads) and the voice-note recorder's Options are pages of list
  rows, not `page_options`.
- Text (a note, a forwarded message) is shared into a message only; Bluetooth takes files.
- No single player strip yet for the voice-note viewer, the bubble and the recorder review.
- Not built on screen: the SIM services (toolkit) menu, and a Settings "could not be saved" state for the
  `flip.persist.unsaved` counter.

## 3. Feature matrix

What every app offers. yes: present; –: not applicable or not in stock; ~: partial. Numbers in brackets are
captures in [docs/ui](README.md).

| | Options | Share | Search | Details | Delete confirm | Empty state | Inline preview | Dark capture |
|---|---|---|---|---|---|---|---|---|
| Messages (list) | yes (New, Call, Add to contacts, Mark all read, Delete) | – (stock's list has none) | yes | – | yes (Delete conversation?) | yes | – | yes (952, 101) |
| Conversation | yes | yes (Forward: text and every attachment, as stock) | yes (messages whose text matches, with their photos) | yes | yes | – | ~ first photo, video frame and voice note | yes |
| Contacts | yes (Send message, Share, Edit, Set ringtone, Route to voicemail, Remove photo, Delete) | yes (vCard into a new message) | yes | yes | yes | yes ("No contacts", New on the centre key) | – | yes |
| Call history | yes (Call, Send message, Add to contacts, Details, Delete, Delete all) | – | yes | yes (a group: each call) | yes (a group: "Delete calls?" with its count) | yes | – | yes (957) |
| Phone / in call | yes (Mute, Hold / Resume call, Add call, a waiting call, Swap call; no Merge or conference) | – | – | – | – | – | – | yes (932, 941-945, 947; two calls 460-467) |
| Gallery / photo | yes (Share, Details, Set wallpaper, Set as contact photo, Mark/Remove as favourite, View favourites, Delete) | yes | – (stock's timeline has none) | yes | yes | yes | yes | n/a |
| Camera | – | ~ (the Gallery key opens the photo just taken; its Options have Share) | – | – | – | yes | yes | n/a |
| Files | yes (Share, Rename, Details, Select, Delete) | yes | yes | yes | yes | yes | yes (photo rows show the photo; audio and video rows their kind) | yes |
| Voice notes | yes (from Files: Share, Details, Delete) | yes | – | yes | yes | – | yes | yes |
| Notifications | ~ | – | – | – | yes (Clear all) | yes ("No notifications") | yes (who, what, when; missed calls too) | yes |
| Settings | – | – | yes | – | – | – | – | yes (930, 936, 938-940, 948-950) |
| Alerts | yes (history: Delete, Delete all) | – (stock FPWea has no Share) | – | yes | yes | yes ("No alerts", no Options) | – | yes |
| Terminal | yes (the terminals, Keys, New terminal, Close terminal, Zoom in, Zoom out) | – | – | – | yes (Close terminal?) | n/a | – | n/a (always dark: 960-966) |
| Recorder | – (its list is Files' Recordings: Share, Rename, Details, Delete there) | yes (in Files) | yes (in Files) | yes (in Files) | yes (Discard recording? while recording) | yes (Files' empty folder) | – | yes (491, 493) |
| Browser | yes (Address, Reload, Forward, bookmark, Bookmarks, tabs, Extensions, Mozilla account, Send to device, Zoom, Share, Minimize, Close browser) | yes (the address) | yes (Search or address) | – | – (a bookmark goes at once, and can be added again) | yes (start page without bookmarks; Browser stopped) | – | yes (1159-1199) |
| Call settings | – (stock has none) | – | – | – | – | yes (the network's error in place of the rows: 504-511) | – | yes (495-511) |

Compared with a mainstream phone, beyond the matrix:

- Present: forward a message with its attachments; save a number from Call history or a message to Contacts;
  call or message from every place a number appears; contact photo on the contact page and on an incoming call;
  ringtone per contact and Route to voicemail; multi-select delete; "Sending...", "Not sent" and Resend; "Name,
  Draft" in the Messages list, as stock; the newest missed call or message on the outer display.
- Copy and paste in every text field's Options, and Copy text in a message's (not in stock, below); not in the
  dialler, whose left key is History.
- Volume keys in a call show stock's volume panel ([volume.md](volume.md)); mute is in Options and "· Muted" on the
  status line ([in-call-actions.md](in-call-actions.md)).
- As stock, not built: contact photos in list rows (none of stock's three lists shows one:
  [contacts-and-files.md](contacts-and-files.md)); date separators in a thread (FPMessaging shows each message's own
  date, `MessageListItem` `mDateView`, as ours does).

### Copy and paste: not in stock

Stock offers no Select, Copy, Cut or Paste anywhere a keypad user can reach:

- Keyboard (KikaIME_TF, `com.iqqijni.dvt912key`): `HDKeyboardService` has no clipboard code (no `ClipboardManager`,
  `getPrimaryClip`, `performContextMenuAction` or `android.R.id.copy/paste`); its strings have no Copy, Paste, Cut or
  Select; its long presses (`onKeyLongPress`) go to its own presenter for keys and candidates.
- Softkey bar (framework `android.widget.MenuBar`): its input-method menu lists only the modes
  (`mInputMethodArray`: `kika.ime.change.to.Kt9`, `abc`, `Abc`, `ABC`, `123`, `Symbols`).
- Framework text views: `android.widget.Editor` and `TextView` carry no TCL change. AOSP's selection toolbar is
  built for touch; its key paths are Ctrl+C/X/V, which this keypad cannot type. Whether a long OK on a field reaches
  `Editor.performLongClick` cannot be proven offline; nothing in stock offers it.
- Apps' Options on edit screens: Messages compose (`ComposeMessageActivity`): Clear all, Cancel edit, Add
  attachment, Add/Remove subject, Send, Call, RTT call; a message's Options: Delete, Forward, Message report, Save
  attachment, View/Play, Resend, Call. Contact editor: field types only. Note: Select / Select all / Deselect select
  notes, not text.
- Where stock copies, it never pastes: `QuickContactActivity` "Copy to clipboard" (`copy_text`), call details "Copy
  number" (`CallDetailsFooterViewHolder`), Messages `showUrlOptions` "Copy url %s" (no caller),
  `MessageListView.onKeyShortcut` Ctrl+C on an SMS. No app reads the clipboard (`getPrimaryClip` appears in none of
  FPMessaging, FPContacts, GcsDialer, Note).

Ours is a product choice: Copy and Paste in the shared Options of a text field (`page_field_options`), one clipboard
held by the shell (text only, in memory, gone at reboot), Paste offered only while it holds text, and a paste into
the dialler's field filtered to dial characters. Verified on the phone (journeys `copy_paste` and `copy_text`).

## 4. Rules for a change

1. A screen ships only with light and dark captures, its empty and error states captured, and `tools/ui-checks.sh`
   at zero (softkeys, wording, clipping, component allowance).
2. Before a UI change is called done, the twelve concepts above are checked against every screen the change's
   concept touches, not only the one edited.
3. New UI code in an app file that creates or styles widgets directly fails `tools/ui-component-lint.py`; the
   component is added to the shell instead.
4. Each capture run is compared screen by screen with the previous one; every difference is explained
   (`tools/ui-captures-changed.py`).
5. Each app has a reference (Google Messages for chat, the stock flip phone for calls and settings) and is compared
   with it feature by feature.
