# Native modem and Bluetooth integration — 2026-12-18

## Latest charging-origin boot observation (2026-12-18)

After the owner left the phone off, LK charging-origin boot exposed
`bootreason=usb`, `force_normal_boot=1`, and no bootmode token. The native modem
probe failed with `LK smem_layout tag missing (-2)`; it is **not bound on this
boot**. Reported capacity0% enforced the development cutoff; native charging
remained active. No new flash/reboot/test was performed. The earlier LTE and
coexistence result below is a historical normal-boot checkpoint. Full current
handoff: `HANDOFF-CLAUDE-20261218.md`; boot evidence: `LK-CHARGING-BOOT.md`.

## Checkpoint

Implementation: `74f8afa7`; interrupted userspace merge: `93cb3889`.
Branch: `claude/project-thread-rp46tc` (local only). Safe acceptance record:
`docs/validation/vortex-v3-k163-native-modem-bluetooth.json`.

Kernel #163 is the running integration checkpoint; targeted handset acceptance
is recorded below. #156 DDR52 remains preserved for rollback. Camera
work stays paused. No modem firmware, calibration, NV partition or EMI MPU
permissions were changed.

The tested CCCI sources now build in-tree with `CONFIG_VORTEX_CCCI=y`, or as a
module with `=m`. `prepare-kernel.sh`/`build-kernel.sh` copy the canonical
`modules/vortex-ccci` sources into the patched kernel; do not maintain another
copy. WWAN is built in. Autostart remains off. `build-modules.sh` stages the
matching native, CONSYS, Wi-Fi, Bluetooth and keypad modules without a rootfs
rebuild. `vortex-kernel-modules-install.sh` retains a complete old modules tree
and executable rollback in `/var/backups/vortex-kernel-modules-*`.

## Starting the modem

From the development checkout on the PC:

```sh
scripts/vortex-modem.sh start
scripts/vortex-modem.sh status
scripts/vortex-modem.sh stop
```

`start` checks battery and exclusive AT ownership, loads the LKM only on kernels
without the native driver, stages the private stock service payload and copies
of calibration into **RAM**, arms filesystem/RPC services, starts the modem
under the existing hardware-watchdog guard, then runs the bounded, approved
AT radio/registration check. The private inputs are still required; see
`scripts/vortex-ccci-stock/services.sh`. Simply writing `start` to sysfs does
not stage these dependencies. One modem start is permitted per handset boot;
after stopping or crashing it, reboot to let LK restage the image. The phone can
also start it by itself, see `vortex-modem.service` below. Registration is not proof of working packet data,
SMS, IMS or call audio.

## ModemManager limitation

ModemManager 1.24.0-1+deb13u1 was installed **before** the first flash. A udev
rule scoped to `wwan*at*` beneath `10014000.modem` makes it discover the AT port.
It initially reported registered/home/LTE when attached to the already-running
modem. The full JSON contains subscriber identities and stays outside Git.

Cold initialization reproducibly crashes the firmware 21-22 seconds after ModemManager starts (#160 native, #156 LKM).
Cause, read from the saved trace, the #160 memory dump and the firmware's own symbols and code (2026-12-21, no new run):

- ModemManager starts with the radio off (`+CFUN: 0`). The SIM answers `+CME ERROR: 14` eight times, which is the 21 s.
  ModemManager calls the modem failed, but still asks for the facility locks: `AT+CLCK=?`, `"SC",2`, `"FD",2`, `"PF",2`.
  `"PF",2` is the last command in both the #156 trace and the #160 shared memory.
- The exception record has PC 0, address 0, cause code 29 and LR `sml_Status+0x34`. `l4csmu_sml_status_req_handler`
  calls through the SIM's lock table, whose functions only `sml_init_sml_obj()` fills in, when the SIM service starts.
  `MPU_NOT_ALLOW` is the refused fetch at address 0; nothing found points to EMI protection, our driver or the file services.
- `PN`, `PU`, `PP`, `PC` and `PF` all go through that handler, so each should crash it in that state.
- **Inferred, not tested:** that `AT+CFUN=1` with a ready SIM fills the table. ModemManager worked when it attached to a
  modem that was already registered. Without a SIM or with a locked one it is unknown.

So ModemManager must not see the port before the SIM is ready: `78-vortex-modemmanager.rules` ignores the device until
`/run/vortex-modem/ready` exists. **Passed on the phone (#172, 2026-12-21), so ModemManager is enabled:** three starts on a
ready modem and two boots; every `AT+CLCK` query answered, `md1:4` throughout (observed 140 s on the first), registered on LTE. At boot it runs
from 11 s and touches the modem only at 32 s. Once the SIM was ready, radio off is harmless: the table stays filled
(`AT+CLCK="PF",2` answered with the radio off, and ModemManager started with the radio off ran, 2026-12-21). The rule stays,
for the time before the SIM is ready.
Not tested: no SIM, a PIN-locked SIM.

## Starting at boot: `vortex-modem.service`

**Works on the phone (#172, 2026-12-21, four boots):** modem ready 28 s and SIM ready 27-30 s after the kernel starts, LTE registered,
no mark left, all seven partitions unchanged, a restart in 27 s. Idle RAM 132 MiB with it, Bluetooth
included, in the 160 MiB budget (183 MiB until the RAM copies were made sparse). Enabled in the image. On every normal boot, whatever the battery
charge (owner, 2026-12-21), `/usr/local/sbin/vortex-modem` copies the calibration partitions to RAM, starts the stock file
services (`phone-services.sh`), starts the modem under the hardware watchdog, turns the radio on (`AT+CFUN=1`), waits for
the SIM and then opens the port to ModemManager. It does not start ModemManager.

- **Boot mode:** `vortex-boot-mode` prints `normal`, `charging` or `recovery` and is the only place that decides. It
  reads `/run/vortex-boot-class` from the initramfs as data: `BOOT_CLASS=recovery` is recovery, `LK_CHARGING=1` is charging.
  Without a complete file: `androidboot.mode=charger` and `vortex.lk_bootmode` or `androidboot.bootmode` of 8 or 9 mean
  charging. `vortex.boot_mode=charging` is a manual override. USB power is not a mode. The initramfs side is the
  charging-only boot's work and is not in this branch; a real charging boot there never starts Debian.
- **Skipped, not failed:** another boot mode; no modem from the bootloader (driver not bound, as on the December 18
  charging boot, which reads as normal: it had neither the file nor a mode word); stock services not installed; already started in this boot.
- **No boot loop:** `/var/lib/vortex-modem/starting` is written before power-on and removed when the start has ended. If the
  phone went down in between, the next boot leaves the modem off and the one after tries again.
- **Carrier profile:** always 0 at boot. Profile 8 made the modem assert in its RF check during its start (2026-12-22).
- **A start that fails** turns the modem off, stops the services and compares the partitions' checksums. A new start needs
  a reboot. `journalctl -u vortex-modem` says why.
- **Airplane mode:** `flip-flight` switches this modem with `vortex-modem radio on|off`, which goes through NetworkManager and
  ModemManager to the plugin and ends when the radio is there. Saved as on, the modem starts at boot and the radio stays off;
  the first radio-on then goes the way of a boot. On the phone: off 1.3 s, on 1.3 s, on after a boot in airplane mode 7.4 s
  (all of `flip-flight`, with Wi-Fi and Bluetooth). Open: a reboot within a second or two of turning airplane mode on
  loses the Bluetooth block (systemd-rfkill saves it a little later), so Bluetooth is on after that boot.
- The RAM copies take about 18 MiB (69 MiB of partitions, mostly empty blocks). What the modem writes to them is lost at power-off.

The stock file services are private and never in Git. For an image: `scripts/vortex-ccci-stock/services.sh pack DIR`, then
`VORTEX_MODEM_SERVICES=DIR` for `build-rootfs.sh`; **that image must not be shared**. On a phone that runs already:
`services.sh install`.

Host test: `build/targets/vortex-v3/tests/test-vortex-modem.sh`. On the phone, still to do: no SIM and a PIN-locked one; a
charging-origin boot skips it with no failed unit; a start that fails.

## Packet data

**Works on the phone over LTE (#172, 2026-12-21), IPv4.** The bearer commands and the link mapping are
those that carried traffic on this phone's modem under the vendor kernel (2026-12-17); the register use follows the
vendor 4.14 driver (files named in `vortex_ccci_cldma.c` and `vortex_ccci_net.c`).

- **Driver.** Link 0 (`wwan0`, stock `ccmni0`) exists from the start; more with `ip link add wwan0-N parentdev wwan0 type
  wwan linkid N`. Raw IP, MTU 1500, IPv4 and IPv6. Carrier means that the modem runs, not that a bearer is up. TX rings of
  256 packets; the queue stops when one is full. An exception or stop drops what is in flight. No NAPI (stock has none
  either), no checksum offload, no use of the TCP ACK queue: a large packet there can crash the modem.
- **Kernel options** in `kernel-modem-net.config`, added to `kernel.config` by the build: IPv6, policy routing, nftables with
  NAT (modules), TUN (module). Not PPP: nothing shows that stock uses it.
- **All modules must be rebuilt and installed with this kernel.** IPv6 and netfilter change the kernel's structures, the
  release string stays the same and there is no `MODVERSIONS`, so old Wi-Fi or Bluetooth modules would load and corrupt memory.
  Use `make modules`, `build-wireless.sh`, `build-modules.sh`, then `scripts/vortex-kernel-modules-install.sh` before the flash.
- **ModemManager's plugin** (`build/targets/vortex-v3/modemmanager/`, loaded by Debian's own ModemManager): a connection in
  NetworkManager or `mmcli --simple-connect` is up in about 0.2 s. `AT+EDALLOW=1`, `AT+ECNCFG=1,<roaming>,,0`,
  `AT+EAPNACT=1,"<apn>","default",0`; `AT+CGCONTRDP` for the context, DNS and MTU; `AT+EPDN=<cid>,"ifst",0` for the
  interface (its number modulo 100 is the link) and address. `AT+EAPNACT=0,<cid>,0` ends it. Radio off and on: `AT+EFUN=0|1`.
- **Every interface change must be acknowledged**, as stock does (`NetAgentService::confirmInterfaceState`):
  `+EIF: <id>, ifup, <type>, ...` with `AT+EIF=<id>, "ifst", "up", <type>` and `+EIF: <id>, ifdown, 0` with
  `AT+EIF=<id>, "ifst", "down", 0`. Without it the modem takes a new link each time and after 18 connections refuses every
  one with `+CME ERROR: 5841`; radio off and on does not help, late acknowledgements neither, only a restart of the phone.
  Acknowledged, 45 connections by hand and 32 through NetworkManager all worked, on links 0 and 1 in turn.
- **Links:** `vortex-modem` makes `wwan0-1` to `wwan0-3`. ModemManager takes extra links only while its modem object exists,
  so the plugin announces the one it needs (writes `add` to its `uevent`) and waits for it.
- **Inbound is blocked** on all four links, IPv4 and IPv6, before ModemManager gets the modem: routing rules drop TCP and UDP to
  ports below 32768, because sshd listens on every address and the phone has no `nft` program. Checked on Wi-Fi (SSH
  refused, outgoing HTTPS fine) and by route lookup on the cellular link (port 22 dropped, 40000 not); not probed from the internet.
- **IPv4 only.** The plugin offers no IPv6. Wi-Fi gets IPv6 with this kernel.
- Not tested: a connection that the network ends, roaming, 3G and 2G, IPv6-only networks.
- An APN with user name and password is chosen, but the plugin does not pass these on.

## The interface and the modem

The interface was made for phones with `flip-rild` or `flip-modemd`: it reads the radio's state from
`/run/flip-modem.sock.status`, only while the process named there is one it knows, and sends commands with `flip-modemd -c-`.
Neither runs here, so it said "No service" whatever ModemManager had. On this phone:

- **State:** `flip-mm-status` (`tools/platform/modem-status`, `vortex-modem-status.service`, 1 MB) follows ModemManager's signals and
  writes that file: SIM, registration, technology, signal. The bars use the interface's raw-signal steps (as for `flip-modemd`),
  not stock's LTE level, which needs RSRP and SNR. Without a SIM (`+CME ERROR: 10` at the start) `vortex-modem` leaves
  `/run/vortex-modem/no-sim`; a SIM that wants its PIN or PUK, `/run/vortex-modem/sim-locked` (status 2: the unlock screen).
- **Airplane mode:** `md1:4` and the port only say that the modem's processor runs. Its radio is off until `AT+CFUN=1`, which a start in
  airplane mode does not send: `vortex-modem` asks `AT+CFUN?` instead (0 or 4 is off), sends `AT+EFUN=0` if it is on, and stops
  the modem if it does not say "off". The plane in the status bar is the saved choice.
- **Start:** the modem is switched on at `nvram_daemon`'s "Ready" (`vendor.service.nvram_init`), as stock's `ccci_mdinit` does, about 9 s after
  systemd starts; the daemon ends by itself 10 s later. Until the outcome `/run/vortex-modem/starting` makes the interface say
  "Searching". `+CME ERROR: 10` three times in a row is "no SIM"; a SIM that is there says READY or 14 (busy).
- **Mobile data and Roaming switches, APN:** `vortex-mobile-data` keeps one NetworkManager connection, "Mobile data". The carrier and
  APN come from `flip-carrier`'s selection for all operators, saved in `/etc/flip/carrier.json`; About phone and Settings show the carrier from it.
  Wi-Fi stays the default route (metric 600, cellular 700). `flip-mm-status` watches the switches and makes
  `/run/vortex-modem/data-changed`, on which systemd starts it (systemd's own `PathChanged` missed files replaced by a rename).
- **Commands:** our ModemManager plugin serves `/run/flip-modem.sock` (`modemmanager/vortex-service.c`): one line in, the modem's
  lines out, as `flip-modemd` does, through ModemManager's own queue. Root only: the interface's requests come through `flip-hookd`. It refuses the
  network search (`AT+COPS=?`, which stops this modem until a restart) and, while a dial guard is there, every call and text.
  ModemManager's own `Command` needs its debug mode, which writes texts and PINs to the journal.
- **Texts, sent:** `flip-message` and `flip-sms` are the TCL phones' own, unchanged, on that socket.
- **Texts, received:** `AT+CSMS=1;+CNMI=1,2,2,1,1`, as stock: the modem hands each text over, the plugin puts it on flash with `flip-rild`'s
  code (`flip-sms-spool.h`) and only then acknowledges it (`AT+CNMA=1, 2, "0000"`; not saved: `AT+CNMA=2, 3, "00D300"`, and the network sends
  it again). `flip-sms-event` then takes it into the message store. ModemManager's usual way keeps them on the SIM, which has room for **two**.
  Texts that wait unread on the SIM or in the modem (class 2, or come before the phone was ready) are read when the modem is enabled and at
  `+CMTI`; only those not meant for the SIM are deleted there. ModemManager's own list of texts stays empty.
- **SIM PIN:** the interface's commands (`AT+FLIPPIN=`, `AT+FLIPPUK=`, `AT+FLIPPINCHANGE=`, `AT+FLIPPINLOCK`, as `flip-rild` takes them,
  `build/tools/rild-simpin.h`) become the modem's (`AT+CPIN="…"`, `AT+EPIN1="…","…"`, `AT+CPWD="SC",…`, `AT+CLCK="SC",…`). What cannot
  be a PIN (4 to 8 digits) or PUK (8) never reaches the SIM. After a wrong code (`+CME ERROR: 16`, or 11/12 at the last try) the answer
  says how many tries are left (`AT+EPINC`). A SIM locked at the start: ModemManager may not have the modem (its questions crash the
  firmware), so `vortex-sim-lock` (`vortex-sim-lock.service`, which `vortex-modem` starts) serves the socket until the SIM is open, passing on
  only the PIN commands and `AT+CPIN?`, then hands the modem to ModemManager. The port is shared with the airplane switch through
  `vortex-modem`'s lock. Codes are sent once and never written anywhere.
- **Service codes, call settings:** `AT+ECUSD=1,1,"*#43#"` (call waiting) and `"*#61#"` (forwarding) are answered `+CME ERROR: 30`
  (no network service) and `AT+CLIR?` with `ERROR` on T-Mobile LTE (2026-12-21): the modem is registered for texts only (`+CREG: 0,6`),
  and the carrier offers these over voice over LTE, which does not register yet (`+CIREG: 0,0,0`). Not connected.
- **Not connected yet:** calls and their key tones, voicemail number, picture messages (`flip-mms`), emergency alerts.

**Tones.** The modem knows `AT+VTS` and `AT+EVTS` for `0-9 * #`, and refuses both without a call (`+CME ERROR: 100`, 2026-12-21). It cannot be
heard either: the phone's sound driver has only the application processor's own playback and capture, no path from the
modem's speech unit to the speaker or the microphone. Calls need that path. Stock's dial pad does not use the modem: the phone makes
the tones (`ToneGenerator`), and so does `flip-audiod` now (`key`, `build/tools/flip-audiod-keytone.h`).

Host tests: `tests/test-ccci-boot.sh` runs the driver's data path against a model of the engine; `tests/test-vortex-modem.sh`
runs the script against a made-up modem. On the phone (docs/validation/vortex-v3-k172-modem-autostart-data.json): ping, DNS and
HTTPS over `wwan0`; the same with Wi-Fi off, and 400 kB at 592 kB/s; 1866 packets of 1 kB each way; no engine or DMA API
errors; the modem stopped with traffic running, nothing left in flight. Found there and fixed: the modem names the link as
`"update"` instead of `"new"` the second time, and the stock services ignore SIGTERM, which made every shutdown wait 90 s.
Still to do: large and long transfers, two links at once, data and Bluetooth audio together, standby drain, suspend.

## LTE coexistence

Static coexistence tables alone did not connect LTE to CONSYS. The new bridge
carries CCCI IPC RX34/TX36 through queue1, with a separate ordered RX workqueue,
bounded queue length, and a blocking notifier that drains callbacks before WMT
teardown. The native pointer representation is separate from the modem's six
32-bit ILM words. Firmware pointer words are never dereferenced.

Stock references: MT6739 `eccci/mt6739/ccci_config.h` uses an L4C range of
`0x40`, so EL1 IDs begin at `0x80000040`, not the generic `0x80000080` fallback.
`ccci_ipc_task_ID.h` and `port/port_ipc.c` register **both EL1 (5) and GMMGR
(13)** for WMT; the first real IPC was GMMGR message `0x8000005f` to
`0x80000003`. #160 rejected it because the first bridge incorrectly allowed
EL1 only; #162 fixed that, delivered messages, and registered on LTE.

#162 then exposed another too-small bound: message `0x80000046` has **1114
local bytes** (1154 bytes including CCCI + ILM), exceeding the initial 1024
bound. #163 accepts up to the vendor command handler's 1200-byte payload plus
4-byte local header. The CONSYS-to-LTE receive buffer remains 1024; these are
different directions and limits. Host tests include both captured fixed-header
shapes with synthetic payloads, truncation, oversize, unsupported source,
message range, peer-pointer rejection, payload copying, batching and send errors.
They compile the actual parsers with ASan/UBSan.

The WMT patch also repairs a dropped last payload byte, error-path allocations,
ACK validation, command-buffer serialization and callback teardown ordering.
Protocol reference: [MediaTek GPL WMT IDC implementation](https://android.googlesource.com/kernel/mediatek/+/android-mtk-3.18/drivers/misc/mediatek/connectivity/common/combo/linux/wmt_idc.c).
Counters: `/sys/kernel/debug/vortex-ccci/coexistence`. Delivery counters prove
transport/firmware acknowledgements, not RF interference performance. Sustained
simultaneous LTE/Wi-Fi/BT qualification remains open.

## Bluetooth userspace and kernel support

Installed and added to the pinned rootfs manifest:
`bluez-obexd`, `obexftp`, `bluez-alsa-utils`, `libasound2-plugin-bluez`, `mpg123`.
BlueALSA provides SBC A2DP source/sink endpoints and an ALSA `bluealsa` PCM.
It starts with BlueZ. The optional automatic sink-to-local-speaker player is
disabled; it is not required to send music to a headset. GUI audio still opens
its existing ALSA output; automatic Bluetooth output routing is separate work.
The owner chose to defer audible Bluetooth testing.

Kernel options: existing BR/EDR, LE, RFCOMM and HIDP; added RFCOMM TTY, BNEP
with multicast/protocol filters, BT SCO codec, and bridge/LLC/STP for NAP
prerequisites. OBEX uses existing RFCOMM/L2CAP; there is no OBEX kernel option.
No PAN connection, IP forwarding, DHCP server or automatic file acceptance is
enabled. `scripts/vortex-bluetooth-check.sh` checks actual sockets, a temporary
unnumbered bridge, BlueALSA/ALSA registration, BlueZ NetworkServer1 and OBEX
Client1/AgentManager1 on a private session bus as the GUI user. Real peer file
transfers, PAN traffic, headset streaming and GUI transfer consent remain open.

Removed unsupported `ScanIntervalAdvMonitor`/`ScanWindowAdvMonitor` keys from
BlueZ 5.82 configuration; supported AutoConnect scan interval/window remain.

## Build and recovery evidence

Ignored artifacts are under `artifacts/vortex-v3-modem-integration/` in the main
checkout. They include build/install/flash logs, archived #160/#162 trials,
checksums and private traces (mode0600). Never commit raw MM JSON, journal
responses, NV files, modem memory dumps or stock binaries.

#156 rollback image: `artifacts/vortex-v3-hs400/baseline-k156.img`, SHA256
`250595d73ffd76d79b38fe56cc78095b387924180bacd71ecc48746648d4dc6f`.
Restore its modules with the saved rollback script before flashing it. DDR52,
charging safeguards, all old checkpoints and unrelated dirty work are retained.
Only boot_a was flashed. All seven protected partition hashes were unchanged
at the service teardown checks. Rootfs package lock is regenerated through the
existing pinned Debian snapshot, without replacing userdata.

## Historical pre-power-off handset acceptance

- Kernel #163 boots; native CCCI bound with autostart off. `vortex-modem.sh start`
  completed, md1:4, CFUN1, SIM READY, CEREG0,1 and LTE operator access technology7.
- Coexistence RX11/TX4, dropped0, delivery_errors0, no_consumer0 after registration.
  This exercises both directions, including the larger default-parameter IPC.
- Wi-Fi remained connected; fresh NetworkManager scan returned9 entries.
- RFCOMM and BNEP sockets opened; temporary PAN bridge created/deleted; BlueZ
  NetworkServer1, OBEX Client1/AgentManager1 available. BlueALSA SBC source/sink
  endpoints and ALSA plugin registered. No real peer audio/file/PAN test claimed.
- ModemManager disabled/inactive. No failed systemd units at the targeted check.
  Optional bluealsa-aplay is disabled; its packaged service failed with status217
  during the initial boot and is not needed for headset playback through the ALSA plugin.
- Battery90% immediately after reboot,97% at final check; automatic charger enabled, kill clear. Protected
  partition hashes unchanged. Watchdog guard released after modem READY.
- Host: native kernel/modules/wireless build, CCCI module configuration and W=1
  external build, ASan/UBSan parser checks, shell syntax, patch source validation
  and duplicate-code gate passed. Long-run power/RF and suspend remain open.

Kernel #163 image SHA256:
`3c572554aab659c7c5eeb4c6a37a2ee888c15725f3dfdfaacf133a4c4e95c43a`.
The archived image is `artifacts/vortex-v3-modem-integration/k163.img`;
matching modules and sources are in its `build/` directory.
