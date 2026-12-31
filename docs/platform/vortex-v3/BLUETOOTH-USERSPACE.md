# Vortex V3 Bluetooth userspace: audio, file transfer, tethering

Audit of 2026-12-21 against branch `claude/project-thread-rp46tc` (the #163 integration) and its handoff. The older
[bluetooth-audio.md](../bluetooth-audio.md) is about the TCL phones' stock HAL and HFP; this page is about the V3's
Debian image.

## What is already in the image (rootfs lock and manifest)

| Piece | Package / file | State |
|---|---|---|
| BlueZ 5.82 | `bluez` | installed, `bluetooth.service` |
| A2DP media | `bluez-alsa-utils` 4.3.1, `libasound2-plugin-bluez`, `libsbc1`, `libldacbt-enc2` | installed; `bluealsa.service` enabled (Debian defaults: A2DP source and sink, SBC; LDAC encoder present) |
| Local player for a phone streaming to the V3 | `bluealsa-aplay.service` | disabled (its packaged unit failed with status 217) |
| File transfer | `bluez-obexd`, `obexftp` | installed; obexd is a session-bus daemon and nothing starts it |
| Tethering | kernel BNEP + bridge; BlueZ `NetworkServer1`; NetworkManager | joining another phone's tethering is possible with NM; offering it needs DHCP (`dnsmasq-base`, not installed) |
| Test player | `mpg123` | installed |
| Headset calls (HFP) | `flip-hfp` | installed 2026-12-30, not tried with a headset yet: [BT-CALL-AUDIO.md](BT-CALL-AUDIO.md) |

What was proven on the phone on 2026-12-18 (`docs/validation/vortex-v3-k163-native-modem-bluetooth.json`):
RFCOMM and BNEP sockets open, a bridge can be made and removed, BlueALSA registered SBC source and sink endpoints and
its ALSA PCM type loads, `NetworkServer1` exists, obexd's `Client1` and `AgentManager1` answer on a private session
bus. **Nothing has carried audio, a file or a packet to a real peer.** The earlier OBEX/PAN work stopped at these
API checks; there was no transfer tooling, PAN configuration or GUI routing.

## Added here

- `/etc/asound.conf` gains `flip_bt`: BlueALSA's A2DP PCM of the device connected last, converted to whatever it
  takes. `aplay -D flip_bt`, `mpg123 -a flip_bt`.
- `flip-audiod` (the interface's audio): a loudspeaker stream (music, video, sounds, ringtones) opens `flip_bt`
  first and plays on the headset while one is connected; with none, the open fails at once and it plays on the phone
  as before. 200 ms buffer on Bluetooth. BlueALSA's "no device" errors are
  filtered by the daemon, and its plugin's debug lines (straight to stderr) by the unit's `LogFilterPatterns`. The earpiece, microphone and calls are unchanged. Limits: ringtones go to the
  headset alone; when the headset drops mid-song the stream ends rather than pausing; no volume sync with AVRCP.
- Pairing a headset in the interface connects its audio too, and one whose audio is not connected shows as Paired.
- `vortex-bt-test`: `status` (read only), `play`, `send ADDR FILE` (OPP through a private obexd), `pan ADDR` (NM PANU).

## Receiving files (on the phone; one photo from a Motorola received)

`vortex-bt-receive.service` runs `flip-bt-receive` (`tools/platform/bt-receive`) as the interface's user. It starts BlueZ's
obexd on the system bus with Object Push only (no file browsing, messages or contacts are served) and is its agent.
For each file it connects to the interface (`/run/flip-ui/bt-receive`), which shows a notice, then "Receive file?" with
name, size and sender. Nothing is written before Accept; the file then grows hidden in Downloads and gets its name when
whole (`flip-media received`), never over another. No answer in obexd's 60 s, no interface, or less than 32 MiB left:
refused. One file at a time. A sender that has to search finds the phone only while its Bluetooth page scans (10 s,
`flip-bt-peers scan`). Progress and Stop are in Notifications.

## Sending files (on the phone; a photo and a contact sent)

Share > Bluetooth runs `flip-bt-receive send ADDRESS FILE...` as the interface's user. It asks the service's obexd for an
Object Push session (`Client1`) and sends the files one after another, telling the interface over the same socket. The
interface closing that connection, or 90 s without a word from obexd, ends it. Only paired devices that announce Object
Push are listed (`flip-bt-peers targets`). Host tests: `test_bt_send.py`, `ui/test_bt_receive_ui.py`.

Host tests of receiving: `test_bt_receive.py` (the real obexd, a made-up bluetoothd and sender), `ui/test_bt_receive_ui.py` (the real
interface under qemu). Not covered there: the radio, the bus policy, the unit's confinement, the lock screen.
On the phone: send a photo from a paired phone and accept; decline one; let one time out; stop a large one halfway;
switch the sender's Bluetooth off halfway; one with the lid closed; then `systemctl status vortex-bt-receive` and its memory.

## Tethering (installed 2026-12-30; confirmed by the owner with an Android phone)

Settings > Network > Hotspot & tethering > Bluetooth tethering runs `flip-bt-tether set on|off`: a NetworkManager connection of type
`bluetooth`, `nap`, in `/run`. NetworkManager makes the bridge `btnap0` and gives it to BlueZ (`NetworkServer1`); the sharing
and the firewall are those of [SHARING.md](SHARING.md). Off after a restart, and when Bluetooth or airplane mode turns it off,
as Android's. Minimal mode refuses it. The bridge has the phone's Bluetooth address: with one of its own, an Android phone
got its lease and nothing more (2026-12-30). "Off" ends the devices' connections, which BlueZ would leave open. `tests/test-vortex-bt-tether.sh` runs Debian's NetworkManager, dnsmasq and nft
with real packets and a made-up BlueZ. On the phone still: its speed, music and calls meanwhile.

## SIM sharing (SIM Access Profile): studied, not built

Some older built-in car phones use the phone's SIM with their own radio; the phone has no service meanwhile.

- Stock has it: its `libmtk-ril.so` sends `AT+EBTSAP=0` (connect), `=1` (disconnect), `=2,N` (power), `=3` (reset), `=4,N`
  (protocol) and `=5,0,"HEX"` (a command to the SIM), and refuses while a call is on.
- BlueZ's own SAP server (`profiles/sap`) has only a made-up SIM behind it in Debian's build; the phone needs a server of its own. The phone offered that made-up SIM until 2026-12-30: its plugin is off now
  (`bluetooth.service.d/vortex.conf`).
- Not known: whether this modem answers these commands under our driver, and whether it finds its network again after
  `=1`. That needs a test on the phone which takes its service away for a moment, so nothing is written before it.
- It hands the whole SIM to the other side: a question on the phone for each connection, and a 16-digit pairing.

## Test plan once the phone is free (battery above 30%, no other thread on it)

Nothing here needs a reflash: the userspace pieces deploy as files plus a `flip-audiod` rebuild. Mike approves the
deploy.

1. `vortex-bt-test status`: controller powered, bluealsa active, A2DP UUIDs listed.
2. Pair a headset or speaker (`bluetoothctl`: `scan on`, `pair`, `trust`, `connect`), then `status` lists an A2DP
   sink PCM. `vortex-bt-test play` (tone), then `play /path/test.mp3`.
3. Music in the interface: plays on the headset; disconnect it, next song plays on the loudspeaker.
4. `vortex-bt-test send ADDR FILE` to a paired phone or PC; accept on the peer.
5. Turn on Bluetooth tethering on another phone, `vortex-bt-test pan ADDR`, then `ping -I bnep0 1.1.1.1`;
   `pan-off ADDR`.
6. Watch Wi-Fi throughput during 2 and 5 (shared radio).

## Not done yet

- Receiving files (above): declining, a time-out, a stop halfway, the lid closed.
- Offering tethering on the phone (built, below).
- SIM sharing (below).
- On the phone: Share > Bluetooth: several files; the other phone declining; Stop halfway; out of range.
- On the phone: visibility running out after its 2 minutes; reconnection by the stored choices (`/etc/flip/bt-autoconnect`)
  with two headsets.
- Contacts as vCard 2.1 for old phones (exported as 3.0 today).
- Reconnect the last headset after a restart too (`flip-bt-peers reconnect`, today run by `flip-bt up` and `resume`).
- systemd stalled once with the USB cable out, cause unknown (STATUS.md).
- Pause when the headset disconnects.
- A phone streaming to the V3 (A2DP sink): `bluealsa-aplay.service` fails with status 217. Its unit runs as root with
  `PrivateUsers=true`, and the kernel (#173 too) has no `CONFIG_USER_NS`: the likely cause, not yet tried. A drop-in
  with `PrivateUsers=false` would avoid a kernel change.
