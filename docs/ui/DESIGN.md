# Design direction for the flip UI

Goal: **nicer and more pleasurable than Android**. Calm, consistent, fast, keypad-first.
Screen: 240×320 inner, 128×128 outer. All values below are device pixels.

This is the design direction the interface is built towards. [STANDARD.md](STANDARD.md) is the standard every
screen is held to, and the per-app documents describe what is built.

Blue is the one accent on both displays: `FLIP_ACCENT_HEX` (#88B4FF on dark) and `FLIP_ACCENT_LIGHT_HEX` (#0057B8 on
light) in `build/gui/flipui.h`, for focus, input badges, switches and outer-display accents.

## Rules

1. **No instructional text. Ever.** No "press X to Y", no how-to lines, no explanations.
   Meaning comes from softkey labels, focus, icons and the input-mode badge.
2. One shared blue accent for focus and badges. All three softkeys are white, including Home icons.
3. Every common task ≤ 3 key presses. Nothing blocks input; no spinners for local work.
4. Names, not numbers, wherever a contact exists.
5. Empty states: one short noun phrase ("No messages") or nothing.

## Tokens (dark appearance)

| Token | Value | Use |
|---|---|---|
| `bg` | `#0E1116` | ground everywhere (home gets a soft top glow `#1D2430` → `bg`) |
| `surface` | `#161B23` | list rows, cards |
| `surface-focus` | `#1B212B` + 1 px `accent` border | focused row/card |
| `bar` | `#0B0E12` | softkey bar |
| `text` | `#F2F4F7` | primary text |
| `text-2` | `#AEB6C2` | secondary (≥ 7:1 on `bg`) |
| `text-3` | `#8C95A3` | tertiary, timestamps (≥ 5:1 on `bg`) |
| `accent` | `#88B4FF` (blue) | focus ring, unread dot, badges |
| `info` | `#8FC1F0` | message icon tint only |
| `danger` | `#F07A6A` | end call, delete confirm |
| `ok` | `#6FD39B` | answer call |

Radius: rows/cards 10, chips 6, avatars full circle. Spacing grid 4 (paddings 8/9, row gap 6).

## Type

Fonts: LVGL's built-in Montserrat (12 to 48), Roboto 14, a symbols font, Roboto 28 for the calculator's display, and
Terminus in the Terminal. Sizes by role, as a direction (the built screens use the nearest available size):

| Role | Size / weight |
|---|---|
| Home clock | 58 / 600, tracking −2 |
| Call name | 22 / 600 |
| Title bar | 13 / 600 |
| List primary | 11–12 / 600 |
| List secondary, timestamps | 9–10 / 400–500 |
| Softkeys | 11 / 600 |

## Chrome

- **Status bar** (18 px): the time left; right, white and dark grey (`#555555`) only: what carries calls (a handset with
  `HD`: VoLTE; with Wi-Fi waves, the dot and two waves lit by the Wi-Fi link's quality: VoWiFi; none: no calls over IMS), the network
  in words (`LTE`/`3G`/`2G` while Mobile data is on, `R` while roaming; `No SIM`, `Searching` and the like without
  service), the cellular signal (four bars, lit white; `!` over the tallest one while mobile data is on but refused; an `x`
  without service), then airplane mode, voicemail, ringer, hotspot, headset, playing media, Bluetooth (grey: on; white: a device
  connected; both in turn every half second: a scan, a pairing or a file under way), Wi-Fi (its dot and arcs lit by the signal), charging,
  battery and its percentage. When they do not fit beside the time, the network's words go first, then `R`, then the media note.
  Pictures: `build/gui/status_icons.c`; Bluetooth: `build/gui/bt_status.c`.
  Captures: [VoLTE](1096-home-volte.png), [VoWiFi](1120-home-vowifi.png), [VoWiFi in airplane
  mode](1144-home-vowifi-airplane.png), [roaming](1146-home-roaming.png), [data refused](1148-home-data-refused.png),
  [data off](1152-home-data-off.png),
  [every mark at once](1150-home-status-crowded.png).
- **Title bar** (22 px): screen name centered; input-mode badge at the right on text screens
  (`Abc` `abc` `ABC` `123` `T9`), accent on `#2A3240`.
- **Softkey bar** (30 px, `bar`): left / center / right labels are all white, including Home icons. Labels are verbs or nouns, never sentences.

## Screens

**Home.** Big clock, date, next alarm (icon + time). Below, up to two cards: missed calls
(focused by default, OK calls back) and unread messages (sender + first line). Softkeys:
`Contacts` · `Menu` · `Messages`. D-pad directions open user-chosen apps. Typing a digit
switches straight to Smart dial.

**Menu.** 3×3 grid of line icons (24 px stroke 2) with 10/500 labels; focused tile =
`surface-focus` with an accent ring; number keys 1–9 jump to tiles.

**Messages.** Threads, newest first. Row: initials avatar (28 px, tinted per contact), name
(or formatted number), last line (1 line, ellipsis), time at right, accent unread dot.
Softkeys: `New` · `Open` · `Options`.

**Conversation.** Bubbles: incoming `surface` left, outgoing `#2A3240` right, 10 px radius,
time under a group, not every bubble. Composer pinned at bottom with the mode badge. T9:
a candidate strip above the composer (current word highlighted in accent; `*` cycles);
learned words and contact names rank first. Softkeys: `Send` · `Abc` · `Delete`.

**Smart dial.** Digits typed on Home appear large at top (formatted as you type); below,
contacts whose number or T9 name matches, matched part in accent. OK/Call dials the focused
match or the raw number. Softkeys: `Save` · `Call` · `Delete`. No helper text.

**Incoming call.** Initials avatar (64 px) with a slow blue pulse ring, name 22/600,
number and label (`Mobile`) below. Open flip = answer, close = decline (hall sensor);
softkeys `Decline` · `Silence` · `Answer`, all white. The outer display shows the name and
the same pulse.

**In call.** Name, timer, compact action row (Speaker, Mute, Keypad, Hold) as icon chips;
`End` in white on the right softkey. Call-state indicators may use semantic colors.

**Outer display (128×128, lid closed).**
- Idle: time 28/600, date, then one indicator row: missed calls (count), unread messages (count),
  signal, battery. Nothing else.
- Incoming call: name 16/600 (number if unknown), blue pulse ring; open lid = answer, a volume key
  silences, the side key declines.
- New message: sender + 2-line preview for 10 s, then back to idle with the unread indicator. A
  privacy setting shows "New message" without the preview.
- Alarm: time + label; volume key = snooze.
- Charging: battery level ring around the clock.

## Main menu

Apps only: Phone, Contacts, Messages, Camera, Gallery, Clock, Calendar, Music, Notes,
Calculator, Recorder, Files, Terminal, Settings. **Wi-Fi, Bluetooth and Power move into Settings.**
(Power stays on long-press End as well.)

## Files and opening files

**Files app.** Roots: Phone storage and microSD (appears when inserted). Folders first, then files: name, with
size · date as secondary text. Softkeys `Open` · `Menu` · `Back`; Menu: Copy, Move, Rename, Delete, Details.

**Open = the file's default app**, like Android's "open with". One static table in the GUI (no daemon, no
background cost), matched by extension and confirmed by content sniffing (never trust the name alone; files are
never executed):

| Files | Opens in | What happens |
|---|---|---|
| `.vcf` (text/x-vcard, text/vcard) | Contacts | **Import dialog** below |
| jpg, png, gif, bmp, webp | Gallery | viewer |
| mp3, m4a, ogg, opus, wav, amr | Music | player |
| txt | Notes | read-only view, `Copy to Notes` |
| ics | Calendar | import dialog (when Calendar exists) |
| anything else | – | Details sheet |

**vCard import dialog** (Contacts): title `Import contacts`; body `120 contacts · 8 already saved`
(`fc_vcard_preview`, nothing changes until confirmed); softkeys `Import` · `Cancel`. Result toast `112 added`.
A file with no contacts: `No contacts in this file`. Saved contacts merge (missing numbers added), never duplicate.
The same handler opens a vCard received as an MMS attachment or over Bluetooth later, as on Android.

## Settings, Android-style

A list of categories, each row = line icon + title + one-line **summary of the current state**
(`Wi-Fi` · `Home-2G`, `Bluetooth` · `Off`), like Android. OK opens; Back returns; the summary updates live.
Toggles show a switch at the right and flip in place with OK.

| Category (summary) | Inside |
|---|---|
| Network & internet (`Wi-Fi · LTE`) | Wi-Fi, Mobile network (carrier, mobile data, roaming, VoLTE, preferred network, APNs), Hotspot, Airplane mode |
| Connected devices (`Bluetooth off`) | Bluetooth (on/off, pair new, paired list), USB |
| Notifications (`Quiet hours off`) | Per kind (calls, messages, alarms): sound, vibration, light; quiet hours + exceptions; outer-screen previews |
| Sound & vibration (`Ring 70%`) | Ring/media/alarm volumes, ringtone, message tone, vibrate, key tones |
| Display (`Dark · 60%`) | Brightness, theme + accent, screen timeout, text size, outer display face |
| Battery (`84%`) | Level, saver, usage |
| Speed dial (`3 set`) | Slots 2–9 + voicemail (1) |
| Home & keys | D-pad shortcuts, softkeys, menu order/hide |
| Language & input (`English · T9`) | T9 language, learned words, text shortcuts |
| Security (`PIN off`) | Screen lock PIN, SIM PIN, message previews |
| Storage (`3.1 GB free`) | Usage, clear caches |
| System | Date & time, backup, restart, power off, reset, developer (terminal, SSH) |
| About phone | Model, Debian/kernel/baseband versions, status (signal, IP, IMEI on demand) |

## Speed dial

- Home or dialer: **long-press 2–9** calls that slot; **long-press 1** calls voicemail (number from the SIM's
  mailbox file EF_MBDN, else the carrier's voicemail number, e.g. Verizon `*86`).
- Long-press an empty slot → contact picker to assign it.
- Settings › Speed dial: 3×3 grid of slots (contact initials/name), OK to change, right softkey to clear.
- Stored in the contacts library (`speed_dial_get/set/clear`), so names stay in sync with contacts.

## Motion and feedback

- Focus text and fill switch together; only the focus border eases out, over 90 ms. List scrolling uses 140 ms.
  Key actions start immediately. Rendering refreshes at most every 16 ms while something changed; LVGL pauses its
  refresh timer at rest.
- Key clicks and short haptics on, both toggleable; ringtone fade-in over 2 s.
- Notification LED (aw2027): soft blue breathe for missed calls/unread.
