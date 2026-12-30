# Privileges: who runs as which user

Every stock daemon runs with the user, groups and capabilities stock's own init files give it; our daemons run with
the identity of the stock component they replace, or with a row of their own; the GUI runs as its own user; root is
left to the few programs whose job is to set identities or run privileged requests.

## Mechanism

- **Stock identities.** `tools/platform/privileges/stock-identities.py` reads the init files a normal stock boot reads
  (every `/vendor/etc/init/*.rc`, `hw/init.mt6739.rc` and its imports; never the META/factory files) and writes
  `build/rootfs-overlay/usr/share/flip/stock-identities` (112 services: uid, gid, supplementary groups, capabilities,
  rc file, executable). Its test regenerates the table and compares it with the image.
- **Our identities.** `usr/share/flip/our-identities` (hand-written, same columns) holds daemons whose stock
  counterpart has no init file (stock's Bluetooth stack is an app). A name in both tables is refused.
- **`android-as SERVICE CMD`** starts CMD with that service's identity through `setpriv` and refuses a service neither
  table has. A root service with all capabilities still gets stock's primary and supplementary groups (nvram_daemon:
  root, group system, plus radio, wifi, audio, bluetooth, media).
- **Android's ids in Debian.** Debian services resolve a client's uid to a name and groups; the D-Bus system bus gives
  no answer at all to an unknown uid. `flip-android-ids` (run by the install) makes each of Android's 95 ids
  (`usr/share/flip/android-ids`, from `stock-identities.py --ids`; root stays Debian's) a group and a system user of
  the same number named `aid_NAME`: no home, nologin, password locked, no ageing date, so the files are the same on
  every build. An id or name already taken stops it with nothing written. After adding entries it asks the bus to
  reload, since a policy naming such a user may have been read before the user existed.
- **Device nodes.** `build/rootfs-overlay/etc/mdev.conf` is generated from stock's system and vendor `ueventd.rc` by
  `tools/platform/privileges/stock-devices.py` (72 rules; ueventd's last match is mdev's first, so the order is
  reversed; subdirectory rules are listed, not applied). mdev matches a rule against the node's path under /dev
  (`snd/.*`, `input/.*`). Examples: `/dev/ccci*` radio:radio 0660, `/dev/snd/*` system:audio 0660, `/dev/input/*`
  root:input. `/dev/vhci` has no stock rule (stock's HAL feeds its own stack) and is root:bluetooth 0660 from an
  "ours" rule of `stock-devices.py`. See also [device-permissions.md](device-permissions.md).
- **Binder nodes.** Stock init makes /dev/binderfs 0755 and binder, hwbinder, vndbinder 0666. binderfs nodes come from
  no uevent, so mdev never sees them; flip-binder applies the table's /dev/binderfs rows right after mounting
  (`flip-stock-owners /dev/binderfs`). Without them a system-run vndservicemanager aborts ("Binder driver could not be
  opened").
- **Kernel file owners.** Stock init's 842 boot-stage `chown`/`chmod` lines for /sys and /proc become a table
  (`usr/share/flip/stock-owners`, 670 paths, from `tools/platform/privileges/stock-owners.py`, reading the system and
  vendor files a normal boot reads; property-triggered lines are listed, not applied). `flip-stock-owners`
  (build/tools/flip-stock-owners.c; C because the stage-1 bring-up root has no Python) applies it from flip-hw before
  any vendor daemon starts. On the phone: 157 applied, 316 absent on this kernel, 1 refused by the kernel
  (/sys/kernel/tracing, as on stock), 0 failed. Example: /sys/power/wake_lock is radio:wakelock 0660, so a radio
  daemon can hold a wake lock.
- **The access check.** `tools/acceptance/regress/checks/42-access.silent` holds every running stock daemon to the
  stock table (item `stock-identities`), every running daemon of ours to its row (`our-identities`), the kernel file
  owners (`stock-owners`) and /run (`run-dir`).

## Stock daemons (verified on the phone)

All run as stock:

| Daemon | Stock identity |
|---|---|
| mtkfusionrild (RIL) | radio:radio + 11 groups (net_admin net_raw cache inet misc audio log readproc wakelock sdcard_r sdcard_rw system); BLOCK_SUSPEND NET_ADMIN NET_RAW WAKE_ALARM |
| ccci_fsd | radio:radio system |
| ccci_rpcd | radio:radio system |
| ccci_mdinit | system:radio system |
| fuelgauged | system:system |
| gsm0710muxd | radio:radio cache inet misc |
| volte_imsm_93 | system:radio cache inet misc log system wifi net_raw; NET_RAW NET_ADMIN |
| volte_stack | system:system log inet radio; NET_ADMIN |
| volte_ua | radio:system log inet radio net_admin |
| volte_imcb | system:system log inet radio; WAKE_ALARM |
| volte_md_status | system:radio log system |
| wmt_loader (oneshot), wmt_launcher | system:system |
| wlan_assistant | wifi:system gps inet |
| vndservicemanager, hwservicemanager | system:system readproc |
| nvram_daemon | root, group system + radio wifi audio bluetooth media, full capabilities |
| GNSS daemons (during a session) | gps (`tools/telephony/gnss/gnss-session.sh`) |

Notes:
- ccci_fsd's NVRAM files are radio:radio, as stock's daemon creates them.
- The permission adapter (build/tools/flip-hwservice.c) acts for a hwservicemanager running as uid 1000.
- Acceptance run after a reboot: IMS registered 30 s after boot; journeys `far_end_delete` (incoming call and text),
  `share_photos` (outgoing picture message over mobile data, received by the far end) and `smart_dial` (outgoing
  call, answered) PASS; services, network and access checks PASS. Not run under the radio identity: USSD and a modem
  restart (both disturb the line). Seen once at SIM ready: "ERROR SMS indication configuration pending" (the restore
  then sets the same three commands and succeeds; texts arrive); whether it also happens with a root RIL is not known.

## The RIL and our bridge

Our bridge inside the stock RIL (libflip-rild.so, build/tools/flip-rild.c) runs under the RIL's radio identity, so it
never writes the person's stores or runs programs itself:

- **Hooks run in `flip-hookd`.** Every program the bridge needs (flip-call-event, flip-sms-event, flip-alert-event,
  flip-radio-restore, `flip-data reconcile`, `flip-flight apply`, `flip-nitz --apply ...`) is requested over
  /run/flip-hookd.sock (root:radio 0660) from build/tools/flip-hookd.c, supervised by android-shim and started before
  the RIL. Callers are uid 0 or radio only (SO_PEERCRED); only those programs, each with its argument rule (flip-nitz
  never gets `--root`, `--set-time` or an option as its text); a fixed environment (including
  FLIP_RADIO_RESTORE_OWNER, set from the caller's kernel-reported process id); the wait status goes back to the
  bridge's callback. A missing runner gives "ERROR hook runner unavailable". flip-hookd runs at most 24 root handlers
  at a time on each socket; past that the socket queues, so the radio's hooks keep theirs.
- **The bridge's own files:**
  - /run: the socket family (/run/flip-modem.sock, .status, .calls, .lock, .data-retry-reset) and
    /run/flip-radio-first-ready are created by the bridge; flip-stock-radio removes leftovers before starting it. The
    events journal (/run/flip-modem.events and .1) has root writers too; every creator hands a new journal file to
    radio (0600 radio:radio), so a rotation by root never locks the bridge out.
  - /run/flip is root:radio 2775 (the bridge writes ussd, stk-menu, the network's country there); files it only reads
    (signal.conf, cb-channels) are 0640 root:radio.
  - /run/flip-device is root:system 2775: the bridge (radio) and the audio HAL's user both have group system; the
    audio HAL publishes `earpiece` (the SAR head profile the bridge reads) there.
  - /var/lib/flip is passable (its personal databases stay private); the SMS spool (messages/) and alert inbox
    (alerts/) are radio's; the voicemail count is radio/voicemail, written by the bridge and by message_store, both
    handing it to radio; flip-stock-radio sets this up before the RIL.
  - /etc/flip/flight_mode is a setting: the bridge's emergency "radio on" clears it through flip-hookd
    (`flip-flight emergency-off`), never by writing /etc.
- The RIL starts through `android-as vendor.ril-daemon-mtk` (flip-stock-radio). The data-call and profile arguments it
  reads are written 0640 group radio (data_connection.py, flip-carrier).

## Our daemons

Rule: a daemon of ours that replaces a stock component runs with that component's stock identity (flip-suspendd is
stock's `system_suspend`, flip-audiod hosts `vendor.audio-hal`).

| Daemon | Runs as | Proven |
|---|---|---|
| flip-suspendd | stock's system_suspend: system, group wakelock, BLOCK_SUSPEND | On the phone: identity exact; system may write /sys/power/state and wakeup_count, others may not |
| flip-bt-chip and its stpbt-vhci bridge | stock's Bluetooth HAL (bluetooth-1-0): bluetooth:bluetooth, SYS_NICE | On the phone: controller configured with the NVRAM address, powered, discovery, stop and start, up after a reboot. The chip helper cannot write /dev/kmsg |
| bluetoothd (BlueZ) | ours: bluetooth, groups net_bt_admin net_bt uhid, NET_ADMIN NET_BIND_SERVICE | On the phone: on the bus as aid_bluetooth (etc/dbus-1/system.d/flip-bluetooth.conf), store /var/lib/bluetooth 0700, journey `bluetooth_scan`. The kernel's Android network check needs net_bt_admin and net_bt for Bluetooth sockets |
| flip-mobiled | ours: radio, groups wakelock system, no capabilities (stock's DcTracker runs in the phone process) | On the phone: identity, the connect step through flip-hookd answered "no-plan" (the test line has no data plan), Wi-Fi handover. Not run: a connected context, the Roaming switch's settings step (host-tested) |
| flip-audiod | stock's audio HAL: audioserver, group audio + 11, BLOCK_SUSPEND SYS_NICE | On the phone: voice notes recorded, files played, calls with the earpiece state published, the headset switch, each sound stream measured by the phone's microphone, digits decoded by the far end (journey `call_audio`). Not proven by machine: the far end's audio on the phone, the Music stream, a real headset plug |
| flip-hookd | root | By design: it runs the radio's hooks and the GUI's privileged requests |
| android-shim | root | Starts the stock daemons with their identities |
| flip-ims-watch | root | Restarts the stock IMS daemons with their identities (init's job) |
| wpa_supplicant | root | As stock: its service has no user line (SELinux confines it there) |
| flip-battery-guard | root | Needs a privileged power-off request (stock: system_server asks init); not moved |

Our code inside a borrowed binary: flip-audiod, the camera producer and the Bluetooth chip helper run our libraries
inside stock's `wmt_loader` (LD_PRELOAD from /usr/local/lib/flip). The access check holds the Bluetooth chip helper to
the Bluetooth HAL's identity; the other two get theirs as above.

### flip-audiod as the audio HAL

`flip-audio-native` starts it through `android-as vendor.audio-hal`. What it would otherwise reach as root:
- **Files it plays and records.** Every request that names a file comes from `flip-audio-native` (the GUI's direct
  socket requests are stop, pause, resume and status only), which opens the file as the caller and passes the
  descriptor with the request (SCM_RIGHTS), as stock's apps hand audioserver descriptors. The daemon never opens a
  path; a request without a file gets what an unreadable file gets. For `record` the client creates the destination
  (never over an existing file), turns the GUI's stop marker into `record-stop` and removes a recording the daemon
  reports failed. The request's file name is the rest of the line, so names with spaces work.
- **The headset switch.** Stock's audioserver has no input group (system_server reads the switch), and the input group
  would also let it read the keypad. The launcher finds the switch device (/proc/bus/input/devices: the one reporting
  SW_HEADPHONE_INSERT or SW_MICROPHONE_INSERT), opens it and passes it (FLIP_AUDIO_JACK_FD); the daemon checks that it
  reports the switches.
- /etc/flip/volume and the /run markers are only read; /sys/power/wake_lock through the wakelock group;
  /data/vendor/audiohal is given to the HAL user at each start; a socket or lock left by a root daemon is removed before
  a start (only when none runs).

## The GUI

flip-ui runs as its own user, `flip-ui` (10100, `usr/share/flip/our-ids`), started by flip-session through
`android-as`, with groups input, graphics, system, audio, wakelock, camera, radio and the microSD groups (radio because
the GUI is also the dialer, as stock's phone process is radio: it reads the RIL's call snapshot and journal and writes
the settings flip-mobiled reads) and capabilities WAKE_ALARM and BLOCK_SUSPEND (CapEff 0x1800000000; they permit wake
alarms and suspend holds). Verified on the phone with every journey that could run.

- **Devices.** /dev/fb* root:graphics 0660 (stock's /dev/graphics rule); the vibrator files 0664 system (stock's HAL
  writes them as system; our own row in stock-owners).
- **The person's data.** /var/lib/flip is root:flip-ui 3771 (the GUI may add files, never remove root's). One shared
  helper (`/usr/local/lib/flip/person.py`, flip-person.h, flip-person-data) gives every file or directory a root writer
  creates in the person's stores to flip-ui: the radio's hooks (texts, calls, alerts) and the broker's flip-message
  send/download keep running as root and their new files are the GUI's; SQLite gives a journal the database's owner. A
  boot step hands the existing stores over (idempotent): calls, contacts and their photos, the lock, media, messages
  and MMS parts, music, wallpaper, voicemail. Not handed over: the radio's spool and records (messages/, radio/),
  deploy, regress, the address and data verdicts. The alert history is shared (alerts/ setgid radio 2770, files 0660).
  /etc/flip is root:flip-ui 3775 with the person's settings theirs; flip-flight gives flight_mode back to the person
  when it writes it as root.
- **Privileged actions through flip-hookd.** Every helper the GUI starts goes through `job_spawn` (build/gui/platform.c),
  which takes argument lists only (a number never passes through a shell). In the forked child, a program that needs
  root is not executed but handed to flip-hookd's GUI socket (/run/flip-ui-hook.sock, root:flip-ui 0660) with the
  child's standard input, output and error (SCM_RIGHTS); the broker checks it against the GUI's allowlist
  (`build/tools/flip-ui-hook.h`), runs it on those descriptors with HOME=/root, PATH and LANG only, and returns its exit
  status, which the child exits with. The GUI's timeouts and cancels still kill the child; the broker sees the
  connection close and ends the program (a signalfd for SIGCHLD: this kernel has no pidfd). flip-bt-pair gets its
  pairing socket as descriptor 3 (`FLIP_BT_PAIR_FD=3`).
  - Through the broker (system state): flip-wifi, flip-hotspot, flip-bt, flip-bt-peers, flip-bt-pair,
    wpa_cli (`-i wlan0`), flip-flight apply, flip-nitz --apply, flip-alarm, flip-modemd, flip-call (dial,
    answer, hangup, receiver, speaker, hold), flip-sms delete (the SIM's copy), flip-device-identity, flip-voicemail-number,
    flip-settings-info, reboot, poweroff, and flip-message send, resend and download (they reach the modem).
  - As the GUI's user (the person's data): the rest of flip-message, flip-media, flip-call-log, flip-contacts,
    flip-alert, flip-lock, flip-music, flip-music-index, flip-camera-frame, flip-audio-native (flip-audiod starts at
    boot).
  - Rules: our helpers parse and refuse their own arguments, and each takes only the verbs the GUI starts it with (its
    first argument: flip-sms delete, not ingest; flip-flight apply, not emergency-off); wpa_cli only the
    GUI's one use; reboot, poweroff, flip-bt-pair, flip-voicemail-number and flip-settings-info no arguments. The request
    carries its argument count, so an empty argument (a picture message without text) is passed through.
    `tests/test_hookd.py` scans build/gui for every literal helper and verb and fails when one is not in the table.
- **The Terminal's shells are root** (a decision: the phone is its user's own machine). A root session service hands
  the GUI a pseudo-terminal for a request from the GUI's user; the broker's child makes it its controlling terminal in
  a session of its own, passing only TERM, FLIPTERM, FLIP_MENU_RAN, COLUMNS and LINES. The shell never runs inside the
  GUI.
- **Hardening (host-tested).** The broker serves root entries on the GUI's socket only to the GUI itself (a non-root
  caller must have /proc/PID/exe /usr/local/bin/flip-ui), and the GUI is not dumpable (prctl), so another process of
  its user can neither hand requests over nor ptrace it (this kernel has no Yama). Remaining by design: whoever
  controls the GUI process itself can open a root shell.

### The media parser

flip-ffmpeg reads what strangers send (pictures, videos and sound in messages) and what the person copies on (songs).
It runs as its own user, flip-parse (our-ids 10101): no groups, no capabilities, no new privileges, 256 MiB of address
space, 30 CPU minutes, 64 MiB of output, 32 descriptors, no core, 64 tasks. flip-hookd starts it from an entry with a
`uid` (build/tools/flip-ui-hook.h) and drops to that user before exec, or does not start it. The caller opens the one
file it parses and the one it writes and hands only those over (`-fd 3 -i fd:`, `-fd 4 fd:` or standard output:
ffmpeg's fd protocol, with the JPEG, PNG and BMP probes a file without its name needs). Callers: the viewer's video
(build/gui/media.c), flip-media (tiles, viewer, wallpaper, contact photos, voice notes), Music (flip-music) and the
music index, through one C helper (`ui_hook_parse`) and one Python module (`media_parser.py`). An unprivileged entry
may be requested by any process of the person's user.

flip-ffmpeg-live (internet radio, `flip-music live`) receives and decodes what a station's server sends, as the same user with the
same limits; it is given no file. Its 30 CPU minutes are about 10 hours of radio, after which the station is joined
again. Checked on the Vortex V3: user, groups, capabilities, no-new-privileges, limits.

Verified on the phone: the Gallery journey records every parser that runs (uid, groups, no-new-privileges,
capabilities, limit), and the access check holds any running flip-ffmpeg to flip-parse. Not covered: parsers share
one user, so one taken over could trace another running at the same time (a user per run would close it); the music
index's decoder is not niced (it reads headers only).

## /run

/run is mounted **root:flip-run 1775** (build/initramfs/init): only root and the group flip-run create names there,
and the sticky bit keeps anyone from removing another's. Verified on the phone on main, golden, legacy and rescue.

- **flip-run** is gid 2900, the first of Android's ids for an OEM's own use (AID_OEM_RESERVED_START; stock's
  vendor/etc/group defines none), in `usr/share/flip/our-ids` marked `group` (a group, no user). The ramdisk names it
  by number (it mounts /run before the root is there); a host test holds the two equal.
- **Who gets it.** `usr/share/flip/extra-groups` (service, gid, reason) lists the services that create names directly
  in /run: the RIL with our bridge (vendor.ril-daemon-mtk), flip-mobiled (/run/flip-mobile-data) and the audio HAL
  hosting flip-audiod (vendor.audio-hal). Everything else that writes top-level /run names runs as root; the GUI's
  files live in /run/flip-ui and /run/flip-media, made by flip-session as root and given to flip-ui. `android-as` adds
  the table's groups after the row's own, for the service found by name or by executable (a host test holds each
  listed service to a single executable). A group that is not a number, or a table that exists but cannot be read,
  refuses the service; with no table no service gets one.
- **The access check** expects each running service's row plus exactly its extra groups, and `run-dir` fails unless
  /run is 1775 root:flip-run.
- **Failing safe.** With the table missing, the three services run without flip-run: the bridge and flip-audiod cannot
  create their locks and exit (no radio, no audio daemon), flip-mobiled cannot publish its state, and the access check
  names all three; nothing gains a right. A root image without the table (for example a golden root built before it)
  therefore loses radio and audio after a fall-back, so golden is promoted from a build that has it. With the old
  ramdisk (/run 1777) and a new root, everything works and `run-dir` fails. Deploy order: root, then boot image, then a
  cold boot (a tmpfs is never re-moded).
- **Cost.** fs.protected_symlinks covers only world-writable sticky folders, so it no longer covers /run; the rules
  below make root's fixed names link-proof without it. The end state is /run 0755 with the radio's and the audio
  service's files in folders of their own.

### Root's names in /run

A fixed name root uses in a folder others can create names in may already be someone else's link, FIFO or file. One
helper per language (build/tools/flip-run-file.h, usr/local/lib/flip/flip-run.sh, flip_run.py; the boot ramdisk
carries the shell one) applies two rules:
- **Root never writes through anything at its names.** A whole file is written to a private temporary file in the same
  folder and renamed over the name (run_write, flip_run.write, flip_write_file), so a link or another user's entry is
  replaced, never followed. A lock or marker opened in place (flip_run_open, run_mark) is opened O_NOFOLLOW, without
  waiting on a FIFO, and kept only when it is root's own regular file; otherwise it is removed and made anew. Either
  way one line "flip-run: PATH: replaced|removed: ..." goes to the kernel log. A folder (run_dir, flip_run.directory)
  is made by root and refused unless it is root's; a link there is refused. Replacing rather than refusing is
  deliberate: a refusal would turn another user's file at /run/flip-committed or /run/flip-thermal.lock into a reboot
  or an unloaded thermal policy.
- **Root trusts a marker only as its own regular file** (run_marker, flip_run_marker, flip_run.marker; lstat, so a
  link counts as absent): the dead-man's commit and heartbeat and the ramdisk's stage-2 watchdog,
  /run/flip-radio-shutdown, /run/flip-quiet-test, flip-suspendd's /run/flip-nosuspend and /run/flip-root, the thermal
  policy's ready marker, the GUI's ready marker and pid file, /run/flip-radio-configured and /run/flip/stock-owners.
- start-stop-daemon's pid files: the phone's dpkg 1.22.22 creates them O_NOFOLLOW (a planted link is refused).
- Tests: `tests/test_run_file.py` and each site's suite plant a link, a FIFO and another user's file and check none is
  written through and that a foreign marker does not count. Its lint fails on a raw check or write of a literal /run
  path in the overlay, the ramdisk or build/tools. Not covered: paths built from variables (the lint sees literals
  only); the GUI's own reads of /run/flip-quiet-test (it is not root: a false marker only silences its sounds); the
  folders /run/flip (group radio) and /run/flip-device (group system, the GUI included) are not sticky, so those groups
  can replace root's files inside them; their root writers rename or check, but what is in them is only as
  trustworthy as those groups.
