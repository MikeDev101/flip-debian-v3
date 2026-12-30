# Vortex V3 arm64 image

`build/targets/vortex-v3/build-image.sh` builds what the phone runs, from this checkout and the private inputs:

| File in `artifacts/vortex-v3/image/` | What | Goes to |
|---|---|---|
| `vortex-v3-boot.img` | arm64 kernel, device tree, recovery | `boot_a` |
| `vortex-v3-rootfs.ext4` | arm64 Debian 13 (systemd) with flip-debian, 1.5 GiB | `userdata` (`mmcblk0p45`) |
| `vortex-v3-rootfs.ext4.zst` | the same, compressed, for SSH | |
| `SHA256SUMS`, `packages.txt` | checksums; every Debian package | |

**State, 2026-12-17:** the boot image of Kernel #154 runs on the phone: charging and its safety cutoff pass, and Wi-Fi
scans with this build's modules. The root filesystem is **not installed and has not run on the phone**; it is only
booted in an emulator. Use a kernel's own modules with it: every kernel has the same version string, so older ones load,
and the December 15 ones on the phone crash the Wi-Fi firmware.

## Build

Needs Docker, `aarch64-linux-gnu-gcc`, `dtc`, `zstd`, qemu-user binfmt for aarch64, the inputs in [BUILD.md](BUILD.md),
and `inputs/adbd-recovery/` (the adbd bundle). Nothing is installed on the computer and nothing touches a phone.

    build/targets/vortex-v3/build-image.sh
    build/targets/vortex-v3/tests/test-rootfs-boot.sh      # boots the result in QEMU
    build/targets/vortex-v3/tests/test-flash-rootfs.sh     # what the writer must refuse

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
- Keypad light heartbeat: `modprobe vortex-keypad-heartbeat`; off until then.
- Modem: `vortex_ccci` is installed but never loads by itself and, once loaded, powers nothing on until told to. It has
  never run on the phone.
- The modem starts by itself on a normal boot when its stock file services are in the image: `VORTEX_MODEM_SERVICES=DIR`,
  written by `scripts/vortex-ccci-stock/services.sh pack DIR`. **Never share an image with them.** Not run on the phone yet
  ([MODEM-KERNEL-INTEGRATION.md](MODEM-KERNEL-INTEGRATION.md)).
- Further modules: `VORTEX_EXTRA_MODULES="DIR ..."`. No out-of-tree module loads without being named.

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

## Not working in this image, or not known

- Installed on the phone on December 17 (#155 image): boots in 17 s with no failed service, the interface runs, ADB works, the file system grew to the
  partition, Wi-Fi scans (not joined to a network yet), Bluetooth is up and finds devices, charging starts by itself. Not checked: keys, sound, the outer display.
- The clock is right only once the phone's clock chip was set, or Wi-Fi is there (`systemd-timesyncd`). After the install it held January 2070 and the phone
  showed April 13. `timedatectl set-time` sets both; it then survived a restart. The time zone starts as UTC.
- The interface's brightness control still writes the TCL phone's sysfs paths, so it has no effect here.
- No calls, SMS, mobile data, camera or audio service: on the TCL phones these need the stock Android runtime,
  which is not used here. The interface's Wi-Fi and Bluetooth pages need `flip-wifi` and `flip-bt` (TCL only);
  `nmtui` and `bluetoothctl` are there.
- Pictures and videos in messages and the gallery need `flip-ffmpeg`, which is not built for arm64 yet.
- Suspend is masked until it is verified ([SUSPEND.md](SUSPEND.md)).
