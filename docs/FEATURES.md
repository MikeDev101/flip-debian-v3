# Features

What each part of the system does and how far it is proven. **Phone** means run on a real TCL Flip 2 (4058G,
US Mobile on Verizon); **host** means built and tested on a PC or under emulation only. Behaviour follows the stock
firmware unless a line says otherwise; the design notes say how stock was traced.

## Phone

| Area | What it does | State |
|---|---|---|
| Calls | VoLTE calls out and in: answer, decline, end, mute, loudspeaker, keypad tones, missed-call notices on both displays, call history with Select and Delete | Phone |
| Hold and two calls | Hold and resume; Add call (the first call is held), Swap call, and a waiting call answered beside the active one, with the waiting tone | Phone (journey two_calls); merging calls not built |
| Call settings | Answer options, speed dial, call forwarding, call waiting and caller ID, as stock's pages ([design](telephony/S-call-settings.md)) | Phone for reading; changing forwarding untested (the test carrier refuses it) |
| Speed dial | Hold 2-9 on Home or in Phone; assign and remove in Settings | Phone |
| Blocked calls | Calls from anyone, anyone except unknown or restricted numbers, or contacts only; blocked numbers ([design](telephony/call-screening-plan.md)) | Phone |
| Voicemail | Hold 1; the waiting icon and its notification from the radio's count ([design](telephony/I-voicemail-mwi.md)) | Phone |
| Visual voicemail | Vortex V3: voicemails listed with caller, time and length; play, call back, delete; needs a carrier that offers it ([design](telephony/visual-voicemail.md)) | Phone, at T-Mobile US |
| Emergency calls | Typed emergency numbers always routed as emergency, also in airplane mode and on a locked phone ([design](telephony/J-emergency-dial-abi.md)) | Host; a real emergency call needs a carrier-arranged test |
| Emergency alerts | Stock channels per carrier, the warning page and outer banner, alert history ([design](telephony/D-emergency-alerts.md)) | Phone for setup and pages; no real alert received |

## Messages and contacts

| Area | What it does | State |
|---|---|---|
| SMS | Send and receive, long and Unicode texts, delivery reports, SIM storage-full handling as stock ([design](messages/sms-memory-recovery.md)) | Phone |
| MMS | Pictures and text sent and received, downloaded automatically (a separate switch when roaming) and resumed after a power cut; video and voice notes as the carrier allows ([design](messages/media.md)) | Phone for pictures; video and audio attachments host-tested |
| Conversations | Threads by participant set, drafts kept through interruptions, search, select and delete, forward, copy text, heads-ups with a privacy switch; the list and a conversation read in about 15 ms ([design](messages/conversations.md)) | Phone |
| Storage | Messages and call history commit through one SQLite barrier; an incoming text is removed from the spool only after its commit; checked by power-cut tests | Phone (kernel resets during each write stage) |
| Contacts | Add and edit up to six numbers, photo, ringtone, route to voicemail, vCard import and export | Phone |

## Connectivity

| Area | What it does | State |
|---|---|---|
| Cellular | Stock RIL and IMS stack as ordinary processes; LTE and IMS register on boot; signal bars per carrier ([design](telephony/debian-stock-ril.md)) | Phone |
| Carriers | Stock APN database plus AOSP's: 1,579 networks configure themselves; stock carrier config and SBP ([design](telephony/carrier-pack-lifecycle.md)) | Phone on one carrier; others from data only |
| Mobile data | The internet context when Wi-Fi has no address, stock linger and retry schedule ([design](telephony/L-mobile-data.md)) | Phone up to the network; the test line refuses data, so no session is proven |
| Wi-Fi | Scan, join, saved networks, the phone's own calibration and MAC, dhcpcd with privilege separation ([design](platform/wifi-saved-networks.md)) | Phone (2.4 GHz) |
| USB file transfer (MTP), networking and tethering | Vortex V3: three switches in Settings > Bluetooth & USB and Network > Hotspot & tethering, beside ADB and the serial console ([USB](platform/vortex-v3/USB.md)) | Phone |
| Hotspot | hostapd and dnsmasq under a small supervisor, stock defaults, undone after a crash or power loss | Host |
| Bluetooth | Pair, disconnect, forget; stock chip setup with the phone's stored address ([design](platform/bluetooth-audio.md)) | Phone; PIN/passkey prompts and headset audio not proven |
| Airplane mode | Radio, Wi-Fi and Bluetooth off and back as they were; emergency numbers still dial (the radio is powered for them) | Phone; the emergency path host-tested |
| Location | GNSS with stock mnld and orbit data over Wi-Fi ([design](telephony/E-gnss-e911.md)) | Phone starts it; no satellite fix yet |

## Media

| Area | What it does | State |
|---|---|---|
| Links | Links in messages chosen with the keys, a part of a message copied, received links, web pages and PDFs opened in the Browser or Radio ([design](ui/links.md)) | Phone, verified by the owner |
| Outer camera | The camera on the outer display with the lid closed, photo with the ringer key ([design](ui/outer-display.md)) | Phone (Vortex V3), verified by the owner |
| Camera and Gallery | Keypad preview, 2 MP photos saved atomically, Gallery grid, Zoom/Fit, Share, Details, Delete ([design](platform/camera.md)) | Phone; dim-light quality, zoom while shooting and video recording not done |
| Music | Songs, artists, albums, folders, playlists, album art, search, Now playing on both displays, with the picture on the outer one and the side keys working it while the lid is closed ([design](ui/outer-display.md)) | Phone |
| Radio | Internet radio (MP3 stations) in the Music player: saved stations, a public directory, typed addresses, titles, reconnecting ([design](ui/radio.md)); no FM tuner | Phone (Vortex V3), partly: STATUS December 21 |
| Minimal mode | Leaves out radio, hotspot, USB networking, Terminal and Bluetooth files except contact cards, in the interface and in the services under it ([design](ui/minimal-mode.md)) | Phone (Vortex V3); a running hotspot or station ended by it and a transfer from another phone not tried there |
| Recorder | Record, keep, discard, play, rename, share, delete | Phone |
| Sounds | Stock ringtones and message tones, Silent and Vibrate from the volume keys, stock's volume panel, sound test | Phone |
| Own sounds, system sounds | Any sound file as a ringtone, message tone or alarm; call ended, lock, start up, power off and key sounds with switches ([ui/sounds.md](ui/sounds.md)) | Phone, in part |
| Wired headset | Media and calls move to the headset, ring on both, the headset button ([design](platform/headset.md)) | Phone with simulated plug events; no physical headset yet |

## Apps

| Area | What it does | State |
|---|---|---|
| Clock and alarm | Alarms with repeat, sound, vibrate, snooze; timer; stopwatch; an alarm wakes a phone that is off with the charger in | Phone; wake from suspend not proven |
| Calculator | Stock's calculator | Phone |
| Note | Stock's note app; notes are text files | Phone |
| Files | Browse, open, search, share, delete | Phone |
| Terminal | Shells in the interface, with a key row for Tab, Esc, Ctrl and the rest | Phone |
| Menu | 3 x 3 pages; move, hide, list or grid view | Phone |
| Calendar | Recurrence, time zones and reminders in the storage layer | Host; no Calendar app yet |

## System

| Area | What it does | State |
|---|---|---|
| Interface | Shared components for every screen: pages, lists, Options, confirmations, search, Share, empty states; light and dark ([standard](ui/STANDARD.md)) | Phone |
| Settings | Sound, display, brightness, appearance, date and time (network, SNTP, manual), call settings, messaging, About phone | Phone |
| Copy and paste | Copy and paste in text fields; Copy text on a message. Not in stock | Phone |
| Phone lock | PIN or password, salted PBKDF2, stock's lockout waits | Phone |
| SIM PIN and PUK | Unlock and change screens ([design](ui/sim-pin.md)) | Host (simulated SIM) |
| First boot | Stock's setup pages, only those that apply | Host |
| Battery | Stock fuel gauge, low-battery warnings, power-off charging with stock's pictures ([design](platform/power-off-charging.md)) | Phone |
| Thermal | Stock thermal policy and the modem temperature bridge ([design](platform/thermal-charging.md)) | Phone under 20 minutes of full load |
| Standby | Suspend by default, one RTC timer for alarms ([wakeups](platform/wakeups.md)) | Host; suspend and drain not measured on the phone |
| Boot and recovery | Debian from `userdata`, a golden fallback root, a rescue system in `recovery`; Home in about 13 s ([flashing](FLASHING.md)) | Phone |
| Privileges | Every stock vendor daemon runs with stock's user, groups and capabilities ([design](platform/privileges.md)) | Phone |
| Remote access | SSH with a key over USB only; locked root password; inbound firewall ([security](SECURITY.md)) | Phone |
| Logs | Every log bounded and private ([design](platform/logs-and-exposure.md)) | Phone; rotation host-tested |
| Models | One image for 4058G, 4058R/C, 4058E, 4058L and T408DL, each with its own stock data | 4058G only |
| Build | A fresh clone and the phone's stock firmware build the whole image; one install manifest for image and deploy; Debian packages pinned ([using](USING.md)) | Phone |
| Releases | The redistributable parts of the images; assembled with the phone's own firmware into the same images a build makes ([releases](RELEASES.md)) | Phone (v0.1.2 installed by stage 2 from the bring-up root, as stage 1 leaves the phone: drift 0, silent checks and journeys pass); stage 1 on stock Android not run |

## Budgets

Idle memory under 160 MiB (109 MiB measured), boot to Home under 25 s (13 s), key to screen under 50 ms (22 ms),
fewer than 5 wakeups per second with the screen off (not yet met: kernel timers), standby drain under 1 % per hour
(not yet measured).
