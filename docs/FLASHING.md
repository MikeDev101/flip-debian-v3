# Flashing

Installing replaces stock Android and erases its data. It has been done on one 4058G only; the stage-1 script below
has been tested on a host, never on a phone. Read this page whole before writing anything to a phone.

## What is written

| Partition | Written with |
|---|---|
| `recovery` | `flip-rescue.img`: the stock kernel, the rescue ramdisk, recovery's stock AVB footer; during stage 1 also `flip-boot-in-recovery.img` (the boot ramdisk with recovery's footer), which boots the bring-up root |
| `boot` | `flip-boot.img`: the stock kernel, this project's ramdisk, boot's stock AVB footer |
| `super` | stage 1: the bring-up root in its last 436 MiB, past the stock data; stage 2: the golden root from offset 0 |
| `userdata` | the main root, grown to the whole partition |
| `cache` | formatted as `/state` |

Nothing else is written. The IMEI and RF calibration (`protect1`, `protect2`, `nvdata`), the boot chain (`lk`,
`preloader`, `seccfg`), modem firmware, TEE and the factory partitions stay as they are
([partition map](audit/H-partitions.md)).

## Host

Debian or Ubuntu with: `debootstrap`, `qemu-user-static` and `binfmt-support` (to run the armhf root),
`gcc-arm-linux-gnueabihf`, `clang`, `lld`, `libc++-21-dev`, `make`, `flex`, `bison`, `bc`, `perl`, `python3`,
`python3-pil`, `e2fsprogs`, `mkbootimg`, `ffmpeg`, `curl`, `xz-utils`, `git`, `rsync`, `adb`, `openssh-client`,
`qemu-user` (host tests), `tesseract-ocr` (on-phone tests); [mtkclient](https://github.com/bkerler/mtkclient) for the
boot ROM (`FLIP_MTKCLIENT`, default `~/mtkclient`). The build uses `sudo -A`: set `SUDO_ASKPASS`.

## Steps

1. Build the images ([USING.md](USING.md#building)), or assemble a release's ([RELEASES.md](RELEASES.md)).
2. **Stage 1**, from stock Android with the bootloader unlocked and root (Magisk) over `adb`:
   `tools/install-stage1-android.sh`. It checks the model and the layout of `super`, writes the rescue system to
   `recovery`, boots it, writes the bring-up root into the free tail of `super`, writes `flip-boot-in-recovery.img`
   to `recovery` and reboots into it. It refuses anything that does not match, and an image not made for recovery.
3. **Stage 2**, from the bring-up root over USB (`172.16.42.1`): `tools/install-stage2.sh`. It formats `cache`, writes
   the golden root to `super` and the main root to `userdata`, the boot and rescue images, and reboots into the main
   root.
4. Check: `tools/flip state`, `tools/flip ssh`. The phone starts in development mode: run `tools/flip commit` within
   10 minutes of each boot, or it falls back (see below).

Later updates go to the running phone with `tools/flip-deploy.sh`, or one partition with `tools/flip flash PART IMG`.

## When something fails

- Boot attempts 1-3 use the main root, 4-6 the golden root, then the rescue shell (red screen; `tools/flip
  rescue-sh 'command'` over USB).
- From the MediaTek boot ROM (USB `0e8d:0003`, at each reboot): `tools/flip mtk-flash PART /absolute/path/IMG`.
- Without development mode and without SSH, the Terminal on the phone itself is a root shell.

## Never

- Never write `protect1`, `protect2`, `seccfg`, `md1img`, `md1dsp`, `mcupmfw`, `tee1`, `tee2`, `gz1`, `gz2`, `lk`,
  `lk2`, `loader_ext1`, `loader_ext2`, `mmcblk0boot0`, `mmcblk0boot1`, `efuse`, `otp` or `frp`; never blow eFuses or
  write RPMB (anti-rollback).
- Never write a raw kernel image to `boot` or `recovery`: the bootloader reads the AVB footer at the end of the
  partition, and a stale one makes it reset before the kernel starts. Use the images the build makes.
- Never write an image made for one partition to the other (for example `flip-boot.img` to `recovery`): the
  bootloader resets in a loop on another partition's AVB footer. Each image has a counterpart made for the other
  partition (`flip-boot-in-recovery.img`, `flip-rescue-in-boot.img`); `tools/flip flash`, `tools/flip mtk-flash` and
  stage 1 refuse a mismatched one (`tools/avb-footer.py --name` names an image's partition).
- Never run plain `mtk reset`: it switches the phone off. `tools/flip-mtk reset` reboots it.
- Root filesystems for the 4.14 kernel need `mkfs.ext4 -O ^orphan_file,^metadata_csum_seed`; the build does this.

## Not tested

- Stage 1 on a phone; a complete first install from stock.
- Models other than the 4058G (4058R/C, 4058E, 4058L, T408DL): the image supports them, no unit has run it.
- A boot-ROM recovery drill with the current images.

## Access

`FLIP_ROOT_AUTHORIZED_KEYS` names a file of OpenSSH public keys: root may log in with them, over USB only
(`172.16.42.0/24` to `172.16.42.1`). The root password is locked and password login is off everywhere.
`FLIP_NO_REMOTE_ACCESS=1` builds an image without SSH access. Source: `build/provision-rootfs-access.py`.
