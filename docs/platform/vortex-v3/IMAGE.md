# Vortex V3 arm64 image

`build/targets/vortex-v3/build-image.sh` builds the two images of a clean install, from this
checkout, the pinned kernel ([linux_vortex_v3](https://github.com/MikeDev101/linux_vortex_v3), commit in `build.env`) and files of your own
phone. The phone's other partitions stay as they are.

| File in `artifacts/vortex-v3/image/` | What | Goes to |
|---|---|---|
| `vortex-v3-boot.img` | arm64 kernel, device tree, recovery | `boot_a` |
| `vortex-v3-rootfs.ext4` | arm64 Debian 13 (systemd) with flip-debian, 1.5 GiB | `userdata` (`mmcblk0p45`) |
| `vortex-v3-rootfs.ext4.zst` | the same, compressed, for SSH | |
| `SHA256SUMS`, `packages.txt` | checksums; every Debian package | |

**State, 2026-12-30:** the phone runs this system with Kernel #190. It was installed from an image on 2026-12-17 and has
been updated in place since (`build/targets/vortex-v3/deploy-userspace.py`); an image of the current state has not been
installed on a phone. Use a kernel's own modules with it: every kernel has the same version string, so older ones load,
and the December 15 ones crash the Wi-Fi firmware.

## Inputs

Fetched by the build, all public and pinned: the kernel, the base source of the Wi-Fi modules, and from Debian the static
`busybox` and `e2fsck` of the recovery and the 32-bit `adbd` with its libraries (`fetch-inputs.sh`,
`debian-inputs.lock`); Dropbear, for the recovery's SSH, as source.

**From your own phone**, all optional. None of these are in this repository, and an image with them is for that phone only:

| What | Where it goes | Without it |
|---|---|---|
| the outer screen's start-up commands, `vortex,v3-outer-lcd.bin`, 185 bytes | `VORTEX_OUTER_LCD=FILE` | the outer screen stays dark |
| the carriers' settings: `defaults.json`, `assets/`, `xml/`, from the assets and `res/xml` of the stock MtkCarrierConfig app and `tools/telephony/carrierconfig/tools/extract-defaults.py` | `tools/telephony/carrierconfig/stock/` in the checkout | `VORTEX_CARRIER_SETTINGS=none`: the same built in rules for every carrier |
| Wi-Fi firmware, calibration, the modem's file services | named under Build | no Wi-Fi, no Bluetooth, no mobile network |

There is no script yet that reads the outer screen's commands from a phone.

`VORTEX_ARTIFACTS` is another place than `artifacts/vortex-v3/`.

## What the boot loader wants

No partition of a phone is needed for the boot image. `pack-boot.py` makes what the boot loader (MediaTek's LK) wants
around the kernel:

- **The header**: Android's version 2, with this phone's addresses and `bootopt=64S3,32S1,64S1`, which starts a 64-bit kernel.
- **A device tree** ([`boot-loader.dts`](../../../build/targets/vortex-v3/boot-loader.dts)). It is for the boot loader, not for
  Linux: LK lays the overlay of the phone's `dtbo` partition over it, and stops when a label the overlay names is missing.
  So it has those 31 labels, on empty nodes, and the nodes LK writes to.
- **A signature block** (AVB) with the image's hash and no signature. The phone has to be unlocked, as for any image that is
  not stock.

Checked on 2026-12-31 by running the phone's own LK program in an emulator (its header, overlay and AVB steps, with
the `dtbo` and `vbmeta` partitions of one phone): it takes the image, merges the tree, and its AVB check ends with the same
result as for the images that start on the phone today. With one label left out it refuses, as expected. **No phone has started
such an image yet.** If one refuses it, `VORTEX_STOCK_BOOT=FILE`, that phone's stock `boot_a`, takes the tree and the
signature block from there, as every image so far did.

## Releases

A release is a tag on a commit: `v` and a number.

    git tag v1.2.0
    git push origin v1.2.0

That starts the pipeline. The image has the tag's name in `/etc/vortex-image`, and Settings > About phone > Software information shows it
as *Release*. A build of any other commit, or with local changes, reads *Unreleased* with the commit
(`tools/install/release.py`). `deploy-userspace.py` brings the name to a phone too.

## Build

Needs Docker, `zstd`, Python 3 and qemu-user binfmt for aarch64. Nothing is installed on the computer and nothing touches
a phone.

    build/targets/vortex-v3/build-image.sh
    build/targets/vortex-v3/tests/test-rootfs-boot.sh      # a clean install of the result in QEMU
    build/targets/vortex-v3/tests/test-flash-rootfs.sh     # what the writer must refuse

- `build-boot.sh` makes the boot image and the modules alone, `build-image.sh --keep-kernel` the root filesystem alone.
- Files and services: `rootfs/manifest.txt` and `rootfs/overlay/`. Packages: exactly `rootfs/debian-arm64.lock`, from
  snapshot.debian.org; `build-rootfs.sh --update-lock` writes a new one.
- `VORTEX_ARTIFACTS=DIR` builds in a separate directory, beside a kernel tree in use.
- The web browser: Firefox and its decoder come with the packages. Its prepared profile (`tools/ux/web/profile.sh`) is made by the build with the lock's own
  Firefox, about ten minutes, and kept in `$VORTEX_ARTIFACTS/web-profile` until something it is made from changes; a build stops when a given
  profile is another Firefox's, which the browser would refuse. `VORTEX_WEB_PROFILE=none` leaves it out.
- Access: your SSH and ADB **public** keys go into the image (`~/.ssh/id_ed25519.pub`, `~/.android/adbkey.pub`; other
  files with `VORTEX_SSH_KEYS`, `VORTEX_ADB_KEYS`). There is no password, so the USB serial console shows a login nobody
  can use; `VORTEX_SERIAL_AUTOLOGIN=1` makes it a root shell. The boot image holds your SSH public key too.
- Wi-Fi and Bluetooth: the modules, launcher and BlueZ are installed. `vortex-radios.service` starts both at boot, data by
  DMA, when the firmware and calibration are there, and does nothing otherwise. MediaTek's firmware is not in Git:
  `VORTEX_WIFI_FIRMWARE=DIR` adds the four files from your own phone's backup. The calibration and addresses are that
  phone's alone: `scripts/vortex-nvram.py --output DIR` reads them from its backup and `VORTEX_PHONE_NVRAM=DIR` adds them
  (or run the script without `--output` after the first boot). **An image with either is for that phone: never share it.**
- Background Bluetooth LE scans listen 0.5 s of every 5 s (`/etc/bluetooth/main.conf`), since BlueZ's own setting stops
  Wi-Fi. A scan somebody starts still listens all the time and slows Wi-Fi while it runs.
- Charging is automatic, under the kernel's safety loop and kill switch ([AUTOMATIC-CHARGING.md](AUTOMATIC-CHARGING.md); approved
  by the owner for unsupervised use). The temporary charging logger and alarm are not in the image.
- The modem starts by itself on a normal boot when its stock file services are in the image: `VORTEX_MODEM_SERVICES=DIR`,
  written by `scripts/vortex-ccci-stock/services.sh pack DIR`. **Never share an image with them**
  ([MODEM-KERNEL-INTEGRATION.md](MODEM-KERNEL-INTEGRATION.md)).
- No out-of-tree module loads without being named.

## The pipeline

[`.github/workflows/vortex-v3.yml`](../../../.github/workflows/vortex-v3.yml) does this on GitHub when a version is tagged for
release, or when started by hand on the Actions page:

1. Builds the boot image and the root filesystem from nothing, as above, but without anything of a phone.
2. Takes the finished boot image apart (`tests/check-boot-image.py`): size, header, addresses, the boot loader's
   device tree, the signature block and its hash, the kernel, its device tree with the ramdisk's place, and every program of the recovery.
3. Starts a clean install in an emulator (`tests/test-rootfs-boot.sh`), on a disk with the phone's userdata size as partition
   45. The boot image's own ramdisks do the start: without Debian it has to end in the recovery with nothing written;
   with the root filesystem, Debian has to come up, grow to the whole partition and keep its data over a restart.
4. Tests what the writer must refuse, and USB with ADB in the emulator.

**It does not prove** that the kernel starts on the phone, or anything about screens, radios, charging or the boot loader.
The phone's kernel has the phone's device tree inside and starts on nothing else, so the emulator uses Debian's own. A
new boot image still has to be tried on a phone.

The images are not offered for download: neither has been on a phone, and many files of the Wi-Fi driver's source carry no
license notice.

## Install from the recovery

**This replaces the Debian system on the phone and everything in it** (settings, saved Wi-Fi, messages). The boot image
and the root filesystem are independent: the recovery already on the phone is enough for this.

1. On the phone, hold Volume Up or D-pad Up while it starts. Choose *USB recovery tools*, *Export target*: Internal
   storage, then turn *Mass storage* on (read-only). On the computer find the new 11.5 GiB disk (`lsblk`) and back it up:

       sudo e2image -ra -p /dev/sdX vortex-userdata-backup.img

2. Turn *Mass storage* off, *Write protection* to Disabled (RW), *Mass storage* on again. Then:

       build/targets/vortex-v3/flash-rootfs.sh artifacts/vortex-v3/image/vortex-v3-rootfs.ext4
       sudo build/targets/vortex-v3/flash-rootfs.sh artifacts/vortex-v3/image/vortex-v3-rootfs.ext4 --write

   The first checks and writes nothing. Both accept only this phone's recovery disk, of the partition's exact size, so
   never the microSD or a disk of the computer. The second reads the image back from the phone and compares it.
3. Turn *Mass storage* off and choose *Reboot into Debian*. The first boot grows the file system to the whole partition
   and makes the phone's own SSH host keys and machine id.

The boot image is flashed as before, with `scripts/vortex-flash-boot.sh IMAGE`; it keeps its battery check.
If Debian does not start, the boot image falls back to the recovery; write the backup back the same way with `dd`.

## Not known

- An image built from this repository has not been installed on a phone, only started in the emulator (2026-12-30).
- `adbd` is Debian's own build now. The phone runs another build of the same version; Debian's has passed the emulator's
  USB test only.
- The clock is right only once the phone's clock chip was set, or Wi-Fi is there (`systemd-timesyncd`).
- System suspend is masked until it is verified ([SUSPEND.md](SUSPEND.md)).

## Later: updates over the air

Not built. It would need, in this order:

1. A public image that works on every Vortex V3, with what belongs to one phone kept on that phone and put back after
   an update; and the license question of the Wi-Fi modules settled.
2. Releases signed with a key that is not on GitHub, and a phone that checks the signature.
3. A way back when an update does not start. The phone has two boot partitions but one userdata; the
   recovery is what remains if Debian fails.
