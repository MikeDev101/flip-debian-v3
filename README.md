<!-- VORTEX-V3-BEGIN -->

## Vortex V3 development branch

This branch extends flip-debian to the MediaTek MT6739-based
Vortex V3 flip phone using Linux 6.18.67 and native Debian 13.

The goal is to provide a complete Linux feature-phone
experience using flip-debian's existing LVGL interface,
applications and service infrastructure.

### Vortex V3 progress

- [x] Native Debian boot from internal eMMC (8-bit DDR52 retained; #158 HS400 recovery trial failed strobe tuning before eMMC enumeration)
- [x] AArch64 kernel with ARM32 application compatibility
- [x] All four CPU cores and full 2 GiB RAM
- [x] USB serial and authenticated ADB
- [x] Independent internal and external DRM/KMS displays
- [x] Hardware DMA display transfers at about 58 FPS (kernel #188, verified on the phone 2026-12-29; 29 before)
- [x] Physical keypad and hall-effect lid detection
- [x] Independent LCD backlight control
- [x] Graphics chip (PowerVR GE8100): OpenGL ES 3.1 for programs started with `vortex-gpu-run` (verified on the phone with test programs, 2026-12-29; no program uses it yet; wrong results with eight or more at once)
- [ ] flip-debian graphical interface integration (Debian splash installed on the phone 2026-12-17 and shown on a reboot; power-off cold boot not yet checked; settings save and the star key confirmed by the owner; helpers below work from the phone's shell, through the interface's menus only partly checked)
- [ ] Battery, charging and system suspend (Kernel #153, the baseline, charges automatically with kernel safety checks and ended a charge at full by itself; since #172 current flows about 1 s after the kernel starts, the level is kept over restarts, and a notice shows after a crash, checked on the phone 2026-12-21; unsupervised charging is approved; a 4-minute run on a battery pack worked on #152; on #154 it stopped for a night because the computer slept, fixed in #155 and checked with the USB connection taken away; a really sleeping computer, recharge after full, a wall charger and suspend are unverified; processor sleep states run on the phone since 2026-12-24, at every boot, with a watchdog for a processor that does not wake: 121 mA idle became 104 mA; frequency scaling works on #183 but saves nothing measurable, so it stays off)
- [ ] Audio and vibration (the interface's audio service runs on ALSA: playback, pause/resume/stop, 8/16/44.1 kHz files and a voice note recorded, saved and played back verified on the phone by script, 2026-12-17; vibration motor and keypad light verified on the phone with kernel #156, 2026-12-17; ringtones through a real call and Bluetooth audio pending)
- [ ] Wi-Fi and Bluetooth (helpers on NetworkManager and BlueZ, 2026-12-17: scan, on/off, airplane mode (Wi-Fi that is on stays on through it unless it was last turned off while airplane mode was on, as Android 13; verified on the phone 2026-12-24), connecting with a password from the interface and reconnecting after a reboot, and pairing a phone from the interface verified on the phone; BlueALSA and OBEX installed; #163 BNEP/RFCOMM sockets, PAN bridge and OBEX interfaces checked; headset streaming, peer file transfer and PAN traffic still unverified)
- [ ] LTE, SMS, MMS, VoLTE and VoWiFi (native CCCI boots and registers on LTE on #163 with a valid LK handoff; charging-origin LK boot exposed missing modem tags, documented in HANDOFF-CLAUDE-20261218.md; LTE/CONSYS IPC exchanged with no drops in the targeted check; on #172 the modem starts by itself at boot and IPv4 packet data over LTE connects through NetworkManager with our ModemManager plugin, and airplane mode and the Mobile data and Roaming switches control it, with the APN chosen from the SIM; the status bar shows LTE and signal; texts are received and sent through Messages (verified on the phone with real texts, delivery reports included); SIM PIN entry, change and lock are connected, only read-only checks on the phone so far; on #177 VoLTE registers at boot by itself (the stock IMS programs from the phone's own partitions, our ModemManager plugin doing the stock RIL's IMS steps), verified on the phone; a VoLTE switch in Settings > Mobile network turns it on and off while the phone runs (on by default) and shows the state under it (Registered, Activating, Not registered, Problem, Turning off, Airplane mode, No service), and the status bar shows VoLTE while IMS is registered (both verified on the phone); outgoing VoLTE calls connect and show their state; on #179 the audio daemon opens the modem's speech and the AFE voice route for a call, the call stays up, and far-end audio is heard on the loudspeaker and earpiece and the microphone reaches the far end (both heard by the owner on the phone, 2026-12-23); outgoing calls are placed from the Phone app's dial pad and show on its call screen (verified on the phone); keypad tones in a call reach the far end (stock AT+EVTS, checked in the owner's call) and the caller hears them on the phone (host-tested); incoming calls ring with caller ID (the contact, or the network's caller name when it sends one: host-tested) and are answered from the call screen (verified on the phone with a call from the owner); VoWiFi: the stock tunnel programs start with VoLTE when /etc/flip/wifi_calling holds 1 and reach ready with the modem (verified on the phone), a Wi-Fi calling row under VoLTE in Settings > Mobile network opens the calling preference (Automatic, Cellular only by default, Wi-Fi calling while roaming, Wi-Fi calling only), which gives the modem Wi-Fi's bearer and its Wi-Fi calling mode (stock AT+EWFCP, at every modem start and on each change) and starts them (each choice verified on the phone by keys; roaming itself not tried) and shows the state like VoLTE's (Registered, Using mobile network, Not registered, No Wi-Fi, VoLTE off, Problem, Turning off; the status bar shows VoWiFi while IMS is over Wi-Fi), from the modem's own handover and error reports (host-tested: the modem has not moved IMS to Wi-Fi yet), after a boot in airplane mode the SIM starts with the radio off and IMS runs there too, and VoLTE registers by itself once airplane mode is off (verified on the phone); the modem is given its IWLAN operation mode at every start (stock AT+EIWLPLEN=1; at 0 it refuses IMS on LTE too), verified on the phone after a reboot; in airplane mode with Wi-Fi the modem sets up the tunnel to the carrier over Wi-Fi and IMS registers through it, 3 s after Wi-Fi connects, and the status bar shows VoWiFi with the Wi-Fi link's signal as its bars (verified on the phone, 2026-12-23/24; it took 16 to 20 s, sometimes never, before the fixes of 2026-12-24); at airplane off IMS moves back to LTE and registers there in 3.5 to 6 s (verified on the phone); the Phone app lets calls through in airplane mode while Wi-Fi calling is registered; an outgoing call over Wi-Fi in airplane mode had audio both ways (verified on the phone by the owner, 2026-12-24; incoming calls too; a call moved from Wi-Fi to LTE loses its audio and is dropped, open, likely as stock); with Wi-Fi calling only the modem refuses new mobile data connections, and Cellular only now gives it cellular preferred so data comes back (verified on the phone); the modem is told when the Wi-Fi signal crosses the thresholds it asks for (stock AT+EWIFISIGLVL on +EWIFIRSSITHRCFG; verified on the phone that it is told), and with Automatic and the radio on it moved IMS to Wi-Fi by itself (seen on the phone, 2026-12-24; weak-signal moves not tried on purpose yet); for development the modem's own trace log can be read (stock emdlogger1 over the driver's CCB log devices, scripts/vortex-mdlog-stock.sh and scripts/vortex-mdlog-decode.py; verified on the phone); the system's process ids are kept at or below 32768 as stock's, which the stock 32-bit IMS programs need (verified on the phone); service codes (USSD, such as a balance code) go over IMS when it is registered, on LTE and over Wi-Fi, typed on the dial pad, and the network's answer shows on the Service screen, an unknown code shows Not supported (verified on the phone, 2026-12-24; menus that want an answer and USSD without IMS host-tested only); voicemail on "1" finds the SIM's mailbox number (verified on the phone, 2026-12-25, without dialing); HD Calling in Settings > Mobile network now holds both switches and the choices (Enable, Roaming Preference, Automatic Connection, Connection Preference; On, Off, Connecting, Switching or Problem under it), and the status bar has the older signal bars again, a Bluetooth icon (on, connected, busy) and a Wi-Fi icon that follows the signal (installed 2026-12-28; Wi-Fi and Wi-Fi calling seen on the phone, the rest host-tested); Call forwarding and call waiting are sent as stock sends them to the modem, which refuses them on an LTE-only carrier (stock does them over IMS with an XCAP client, not built yet); IPv6 data not verified; from #181 the modem driver is a module, replaced without a flash by scripts/vortex-ccci-module.sh install and a reboot, verified on the phone)
- [ ] Camera and GPU acceleration (the rear camera works from the Camera app: live preview, photos saved and shown in Gallery, verified on the phone 2026-12-23, drivers as modules loaded at boot; no video recording or libcamera yet; no GPU acceleration)

See the [Vortex V3 platform documentation](docs/platform/vortex-v3/README.md)
for current hardware support, development notes and limitations.

Kernel changes are maintained under
`kernel-patches/vortex-v3/`.

Target-specific configuration is maintained under
[`build/targets/vortex-v3/`](build/targets/vortex-v3/).

**Development status:** experimental. Existing TCL Flip 2
installation instructions and validation results do not
establish compatibility with the Vortex V3.

---

<!-- VORTEX-V3-END -->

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
| Calls | Verified on the phone | VoLTE calls in and out, missed calls, call history, speed dial, voicemail key; End stops a dial that hangs (host-tested) |
| Messages | Verified on the phone | Texts and picture messages, sent and received (downloaded automatically), search, select and delete |
| Contacts | Verified on the phone | Add, edit, photo, ringtone per contact, vCard import and export |
| Notifications | Verified on the phone | Heads-ups, the notification centre, the outer display, how many there are, new texts and voicemails behind one key |
| Wi-Fi | Verified on the phone | Scan, connect, saved networks |
| Mobile data | Partly | Comes up; the test line refuses internet, so it is not proven end to end |
| USB file transfer, networking and tethering | Partly | Vortex V3 only: works with a Linux desktop, switched in Settings; Windows and macOS not tried |
| Hotspot | Host-tested only; works on the Vortex V3 | TCL: built, not yet tried on the phone. Vortex V3: two devices at once over LTE, off when idle and in airplane mode; long use and battery not tested |
| Bluetooth | Partly | Calls on a headset or in a car, switching between them and the phone, the headset's battery, and tethering are installed on the Vortex V3 (2026-12-30) but not yet tried with a headset, a call, a car or another device. Tried on the phone: pair, disconnect, forget; headset audio on the Vortex V3 only (one soundbar); receiving files on the Vortex V3 only (one photo from one phone); other devices find the phone while its Bluetooth page scans; saved devices, auto-connect and visibility in Settings; Share by Bluetooth (a photo and a contact sent; contacts are vCard 3.0, which one old phone could not read) |
| Camera / Gallery | Partly | Photos, gallery, share, delete; sharper photos and a full-rate preview since 2026-12-29, not judged by eye yet |
| Music / Recorder | Verified on the phone | Library, playback, recordings |
| Internet radio | Works on the Vortex V3; calls during it not tried | MP3 stations in the Music player, search, saved stations; the FM tuner is not built |
| Clock / Alarm | Verified on the phone | Alarms, timer, stopwatch |
| Calculator / Note | Verified on the phone | As stock |
| Files | Verified on the phone | Browse, search, share, delete |
| Copy and paste | Verified on the phone | In text fields |
| Terminal | Verified on the phone | A shell |
| Call forwarding and call waiting over LTE or Wi-Fi | Partly | Vortex V3 with T-Mobile US only: both read, call waiting turned off and on at the carrier (2026-12-29) by the menu's requests; the screens show what was read; changing a forwarding and other carriers not tried |
| Own ringtones, system sounds | PC only | Add and remove sounds from files; tones for a call's end, the lid, start up and power off ([docs/ui/sounds.md](docs/ui/sounds.md)) |
| Settings | Verified on the phone; the search on the PC only | Nine pages, looked through on the Vortex V3, and a search over every page's rows, tested on the PC only (2026-12-30, [the map](docs/ui/settings-map.md)). Verified on the phone in the earlier arrangement: sound, ringtones, Silent and Vibrate, display, date and time, call settings, About phone (with the Vortex V3's own numbers and E-Label) |
| Web browser | On the phone | Firefox inside the interface, with a pointer on the arrow keys, bookmarks, tabs, zoom and extensions with their pop-ups (uBlock Origin and Bitwarden tried); Minimize and Close on End, sound with Now playing controls, website notifications. Mozilla account with Send to device: its sign-in page opens, a real account not tried. Video plays, 960x540 with about a fifth of its pictures dropped; the Browser key below SOS opens it (PC only); a call during browsing not tried |
| Links and received files | Verified on the phone | Received web pages, PDFs and links, and links in messages, open in the Browser or Radio; part of a message can be copied |
| Lid closed | On the phone | Side keys change nothing by accident, work the player while it plays; cover art and camera on the outer display |
| Minimal mode | On the phone, accepted by the owner | Hides and blocks internet radio, the web browser, hotspot, USB networking, the Terminal and Bluetooth files other than contact cards; asked at first setup. To turn off minimal mode, go to Settings > System > Minimal mode |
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
