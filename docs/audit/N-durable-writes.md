# Settings and data that a power cut can damage

A phone loses power without warning (battery pulled or drained, watchdog). Anything kept across reboots must be
written so that after a cut the file is either the old version or the new one, never empty or half. **Rule:** write a
temporary file in the same directory, flush, `fsync` the file, `rename` over the target, `fsync` the directory
(SQLite: `synchronous=FULL`), through one shared helper per language.

Scope read: every write to `/etc/flip`, `/var/lib/flip` and `/etc/wpa_supplicant` from `build/gui/*.c`, `build/tools`,
`build/rootfs-overlay` and the installed `tools/` libraries.

## How each store is written

| Data | How it is written |
|---|---|
| GUI settings, appearance, time format, shortcuts | one platform writer around `tools/platform/atomic-file/flip_write_file.h` ([durable-settings](../platform/durable-settings.md)) |
| Saved Wi-Fi networks | `flip-wifi-config`: a candidate file, published only after the network worked; a list of up to 64 networks; the password on stdin ([wifi-saved-networks](../platform/wifi-saved-networks.md)) |
| Contacts (`tools/ux/contacts/contacts.c`, vCard export) | temporary file, fsync, rename, directory fsync |
| Messages and drafts (`message_store.py`), call log (`call_store.py`) | SQLite `synchronous=FULL`; attachments: temporary file, fsync, `os.replace`, directory fsync |
| Emergency alerts (`alerts.py`) | temporary file, complete-write loop, fsync, replace, directory fsync; history before state before page removal |
| Saved `persist.*` properties (`android-shim.c`) | lock, temporary file, fsync, rename, directory fsync |
| Voicemail count (`rild-mwi.h`), carrier state (`flip-carrier`, `carrier_runtime.py`), data-connection state | temporary file, fsync, rename (the voicemail count without a directory fsync: the network sends it again) |
| Time zone (`flip-nitz`) | serialised, verified, directory synced |
| Camera photos and saved attachments (`flip-media save`, `flip-camera-store`) | temporary file, fsync, a hard-link publish that never overwrites |
| Runtime state under `/run` | tmpfs, rebuilt every boot |
| `/etc/flip/audio_dev` (`flip-audio`'s cached playback device) | a plain `echo >`: an empty file after a cut makes the device be probed again (self-healing) |

Power-cut journeys on the phone (kernel resets during each write stage) cover the message and call stores and the
settings writer ([FEATURES.md](../FEATURES.md)).

## Private content on command lines

A process's arguments are readable by other processes of the same user and by root (`/proc/<pid>/cmdline`) for as long
as it runs, and are what any command logging records; stock Android passes this data over binder. The Wi-Fi password,
PINs and USSD replies go on stdin ([gui-job-input](../platform/gui-job-input.md),
[private-command-client](../telephony/private-command-client.md)). Still on a command line: `flip-message send` (the
recipient and the message text) and draft saves, and `flip-call dial` (the number called). Their readers are the GUI's
own user and root ([privileges](../platform/privileges.md)).
