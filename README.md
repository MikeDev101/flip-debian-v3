# Debian on the TCL Flip 2

Debian 13 for the TCL Flip 2 flip phone (4058G family and T408DL, MediaTek MT6739). It handles calls, messages,
contacts, the camera, music and alarms through its own keypad interface. The phone's vendor drivers run as ordinary
Linux processes; there is no Android framework.

**Experimental.** Installing it erases Android and everything on the phone, needs an unlocked bootloader and root, and
has been done on one 4058G only. Read [docs/FLASHING.md](docs/FLASHING.md) before you start.

<table>
<tr>
<td><img src="screenshots/20261124-010133-post-calculator-home-main.png" width="240" alt="Home"></td>
<td><img src="screenshots/20261125-102204-journey-alarm-ring-ringing-main.png" width="240" alt="Alarm"></td>
<td><img src="screenshots/20261124-005624-calculator-light-sum-main.png" width="240" alt="Calculator"></td>
</tr>
<tr>
<td><img src="screenshots/20261123-154616-journey-call-settings-readonly-categories-main.png" width="240" alt="Call settings"></td>
<td><img src="screenshots/20261123-032033-journey-gallery-details-main.png" width="240" alt="Photo details"></td>
<td><img src="screenshots/20261126-005604-journey-legal-legal-info-main.png" width="240" alt="Legal info"></td>
</tr>
</table>

## What works now

| Area | State | Covers |
|---|---|---|
| Calls | Verified on the phone | VoLTE calls in and out, missed calls, call history, speed dial, voicemail key |
| Messages | Verified on the phone | Texts and picture messages, sent and received (downloaded automatically), search, select and delete |
| Contacts | Verified on the phone | Add, edit, photo, ringtone per contact, vCard import and export |
| Notifications | Verified on the phone | Heads-ups, the notification centre, the outer display |
| Wi-Fi | Verified on the phone | Scan, connect, saved networks |
| Mobile data | Partly | Comes up; the test line refuses internet, so it is not proven end to end |
| Hotspot | Host-tested only | Built, not yet tried on the phone |
| Bluetooth | Partly | Pair, disconnect, forget; headset audio not yet |
| Camera / Gallery | Partly | Photos, gallery, share, delete; pictures in dim light need work |
| Music / Recorder | Verified on the phone | Library, playback, recordings |
| Clock / Alarm | Verified on the phone | Alarms, timer, stopwatch |
| Calculator / Note | Verified on the phone | As stock |
| Files | Verified on the phone | Browse, search, share, delete |
| Copy and paste | Verified on the phone | In text fields |
| Terminal | Verified on the phone | A shell |
| Settings | Verified on the phone | Sound, ringtones, Silent and Vibrate, display, date and time, call settings, About phone |
| Airplane mode | Verified on the phone | Radio, Wi-Fi and Bluetooth off, and back as they were |
| Phone lock | Verified on the phone | PIN or password |
| SIM PIN / PUK | Host-tested only | Unlock and change screens |
| Emergency alerts | Partly | Set up as stock; no real alert received yet |
| Battery | Verified on the phone | Low-battery warnings, charging while off, stock thermal policy |
| Location | Partly | GPS starts; no satellite fix yet |
| Wired headset | Host-tested only | Calls and media move to it, as stock |
| First boot | Host-tested only | Setup pages on a new phone |
| Boot and recovery | Verified on the phone | Home in about 13 s; a backup system and a rescue partition |
| Build | Verified on the phone | Rebuilt from a fresh clone and the stock firmware |
| Releases | Verified on the phone | v0.1.2: images assembled from the release and the phone's own firmware, installed by stage 2 from the bring-up root; stage 1 on stock Android not run |
| Models and carriers | Partly | One image for every Flip 2 model; tested on one model and one carrier |

What each area does and how far it is proven: [docs/FEATURES.md](docs/FEATURES.md).

Not done yet: a mobile data session on a line that allows data, a GPS fix, a real emergency call (needs a carrier
test), Bluetooth headset audio, the hotspot and standby drain on the phone, and any model but the 4058G.

## How it is built

- Debian 13 on the phone's stock Linux kernel.
- Where the hardware needs MediaTek's closed userspace (radio, IMS, audio, camera), the stock binary runs as a plain
  process under Debian; everything around it is ours. No Android framework, Java or zygote.
- Its own interface in C ([LVGL](https://lvgl.io)), daemons in C, event-driven.
- Budgets: idle memory under 160 MiB (115 MiB measured), boot under 25 s (13 s), a key press on screen within 50 ms
  (5 ms).

## Try it

You need the phone's stock firmware, read from the same phone. A release ([docs/RELEASES.md](docs/RELEASES.md)) turns it
into flashable images in one command; [docs/USING.md](docs/USING.md) covers building from source, flashing
([docs/FLASHING.md](docs/FLASHING.md)), using and recovering it.

## More

- [docs/FEATURES.md](docs/FEATURES.md): every area in a line or two
- [docs/USING.md](docs/USING.md), [docs/FLASHING.md](docs/FLASHING.md): building, flashing, recovery
- [docs/ui/STANDARD.md](docs/ui/STANDARD.md): the interface's components and rules; [docs/ui/](docs/ui/) every screen
- [docs/audit/](docs/audit/): the map of the stock firmware this is modelled on
- [docs/telephony/](docs/telephony/), [docs/platform/](docs/platform/): how the radio, audio, camera and the rest work
- [docs/SECURITY.md](docs/SECURITY.md): the security model
