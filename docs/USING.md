# Building and using

## How it works

Debian 13 (armhf) runs on the phone's stock Linux 4.14 kernel. Hardware that needs MediaTek's closed userspace
(radio, IMS, Wi-Fi and Bluetooth loaders, audio, camera, fuel gauge, thermal) is driven by the stock vendor binaries,
run as ordinary processes: `android-run` starts them with the bionic linker and `libpropshim.so`, which answers
property reads from the stock build; `android-shim` stands in for logd, the property service and netd's name lookups.
There is no Android framework, Java, zygote or Android init. The interface (`build/gui`, C and LVGL) and the daemons
around the vendor binaries are this project's.

The stock kernel has no Bluetooth stack: `bluetooth.ko` and `hci_vhci.ko` are built from TCL's published kernel tree
with the stock symbol versions, and `stpbt-vhci` bridges MediaTek's `/dev/stpbt` to BlueZ.

## Building

A release needs no build: [RELEASES.md](RELEASES.md) assembles its images with your phone's own stock firmware in one
command. To build everything from source instead, you need the phone's stock firmware, read from the same phone (for example with mtkclient: `tools/flip-mtk r
super dump/super.img`):

| File | Partition |
|---|---|
| `dump/super.img` | `super` |
| `dump/logo.img` | `logo` (the power-off charging pictures) |
| `stock/boot.img`, `stock/recovery.img` | `boot`, `recovery` |

Host packages are listed in [FLASHING.md](FLASHING.md#host). Then:

```
FLIP_ROOT_AUTHORIZED_KEYS=<your ssh public key> build/build-all.sh     # or FLIP_NO_REMOTE_ACCESS=1
```

From nothing, this:

1. bootstraps Debian trixie into `build/rootfs` from snapshot.debian.org (`build/bootstrap-rootfs.sh`);
2. installs exactly the package versions of [tools/install/debian.lock](../tools/install/debian.lock) and stops if
   the root differs from it;
3. fetches the pinned BusyBox, LVGL, FFmpeg and TCL kernel sources, each checked by SHA-256, and builds the
   interface, the tools and the Bluetooth modules;
4. extracts the vendor runtime from `dump/super.img` into `build/android-rt`;
5. installs [tools/install/manifest.txt](../tools/install/manifest.txt) into the root: the one list of what goes onto
   the phone, also used by `tools/flip-deploy.sh` for a running phone;
6. writes `build/out/rootfs-1g.ext4` (the main root), `rootfs-432m.ext4` (the stage-1 root), `flip-boot.img` and
   `flip-rescue.img`, each also made for the other partition (`flip-boot-in-recovery.img`, `flip-rescue-in-boot.img`),
   with `SHA256SUMS.local`.

The same commit and stock inputs give the same files. `tools/acceptance/fresh-clone-build/check.py` builds a fresh
clone and compares it file by file; `tools/acceptance/phone-drift/drift.py` compares a phone with the manifest.

## Flashing

See [FLASHING.md](FLASHING.md). It replaces Android and erases its data.

## Partitions

| Partition | Holds |
|---|---|
| `boot` | the stock kernel with this project's ramdisk |
| `recovery` | the same kernel with the rescue ramdisk |
| `userdata` | the main Debian root |
| `super` | the golden (fallback) Debian root |
| `cache` | `/state`: boot attempts, logs, the development flag |

## On the phone

The interface starts at boot. The keys:

| Key | In a text field |
|---|---|
| 0-9 | letters by repeated presses, or digits; 0 is a space |
| `#` | input mode (abc, Abc, ABC, 123) |
| `*` | symbols |
| OK | Enter |
| Back (Clear) | delete |
| left soft key | Options |
| right soft key | Back |

In the Terminal, CALL is Esc, the volume keys scroll, and Options has Tab, Ctrl, Alt, function keys and the rest. If
the interface fails three times in a row, or `/etc/flip/no-gui` exists, the session falls back to a recovery console.

Commands on the phone include `flip-wifi`, `flip-bt`, `flip-modem`, `flip-audio`, `flip-message`, `flip-contacts`
and `android-run` (run a stock vendor binary).

## Recovery

- The ramdisk brings up USB networking (the phone at `172.16.42.1`) before anything else. Boot attempts 1-3 use the
  main root, 4-6 the golden root, then the rescue shell.
- Development mode (`/state/devmode`): the host must run `tools/flip commit` within 10 minutes of each boot and
  `tools/flip keepalive` afterwards, or the phone reboots. This lets a phone nobody can touch recover by itself.
- The rescue system (red screen) offers a shell over USB (`tools/flip rescue-sh`) and reboots after 20 minutes
  without a host.
- From the MediaTek boot ROM, `tools/flip mtk-flash PART /absolute/path/IMG` writes a partition.
- Never run plain `mtk reset`: it powers the phone off and nobody can switch it back on remotely.
  `tools/flip-mtk reset` reboots instead.

## Host tools

| Tool | Does |
|---|---|
| `tools/flip` | state, wait, ssh, commit, keepalive, flash, mtk-flash, reboot, logs, shot |
| `tools/flip-deploy.sh` | build and install the manifest on a running phone |
| `tools/test-all.sh` | the host test suite (`FLIP_TEST_JOBS=16` runs it in parallel) |
| `tools/acceptance/phone-journey/journey.py NAME` | an on-phone test: presses keys, reads the screen, checks the stores |
| `tools/ui-preview.sh`, `tools/ui-previews-all.sh` | render screens on the host into `docs/ui/` |
| `tools/ui-checks.sh`, `tools/dup-lint.py` | interface and duplicate-code checks |
