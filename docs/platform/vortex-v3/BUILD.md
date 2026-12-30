# Vortex V3 kernel build

The Vortex V3 target uses a mainline-derived Linux 6.18.67
AArch64 kernel with ARMHF userspace compatibility.

Unlike the TCL Flip 2 target, it builds its own kernel,
embedded device tree and embedded initramfs.

## Layout

- build/targets/vortex-v3/: target configuration and build scripts.
- kernel-patches/vortex-v3/: changes relative to upstream Linux.
- artifacts/vortex-v3/: local sources, private inputs and build outputs.

The upstream source revision is recorded in kernel-source.env.
The imported kernel tree identity is recorded in
kernel-import-tree.txt.

## Host dependencies

- AArch64 GNU cross compiler
- GNU make and standard Linux kernel build dependencies
- Device tree compiler
- Python 3
- gzip

Builds use up to nproc - 2 parallel jobs (BUILD_JOBS in kernel-source.env).

## Private inputs

Place the following in artifacts/vortex-v3/inputs/:

- busybox-aarch64: validated static AArch64 BusyBox.
- stock-boot.img: original boot_a image from the Vortex V3.
- SHA256SUMS: checksums for both files.

Do not use TCL firmware or another device's boot image.

Original Android backups, authentication keys, proprietary
runtime binaries and subscriber information must remain outside Git.

## Kernel build

Prepare the Linux source at the pinned upstream revision,
apply the Vortex V3 kernel patch, and place the resulting source
tree at artifacts/vortex-v3/linux-6.18.67/.

From the repository root:

    build/targets/vortex-v3/build-kernel.sh

The resulting image is located at:

    artifacts/vortex-v3/images/vortex-v3-6.18.67.img

The generated kernel configuration and build objects are stored
under artifacts/vortex-v3/kernel-out/.

## Boot architecture

The boot image preserves the observed Vortex stock DT table
for Little Kernel compatibility.

The AArch64 kernel embeds its own DTB and uses that DTB instead
of the bootloader-provided device tree.

The embedded initramfs validates and mounts the existing native
Debian root filesystem on mmcblk0p45.

The other eMMC partitions remain protected read-only.

## Validation

The consolidated kernel patch has been verified to reconstruct
the expected imported Git tree exactly.

The original bring-up workspace produced a physically validated
Linux 6.18.67 boot image with dual displays, keypad, lid detection,
authenticated ADB and independent backlight controls.

The migrated build pipeline requires independent compilation
and physical hardware validation before promotion.

build-kernel.sh makes the boot image only. The complete image, with the arm64
Debian root filesystem, is built by build-image.sh: see [IMAGE.md](IMAGE.md).

Never run the TCL Flip 2 flashing or installation scripts
unchanged on the Vortex V3.

## Migration milestone — 2026-12-08

The migrated kernel successfully built and booted on
physical Vortex V3 hardware.

Validated:

- Native Debian from internal eMMC.
- Authenticated ADB connectivity.
- Both DRM/KMS display devices registered.
- Both backlight interfaces registered.
- Matrix keypad, PMIC keys and lid switch registered.
- All non-root eMMC partitions remain read-only.
- Zero failed systemd services.
- Zero ext4 filesystem errors.
- Embedded DTB identical to the original development build.

The primary development workspace is now flip-debian.

Retain VORTEXV3_LINUX as a historical development and
recovery archive. Original Android backups must be preserved.

Kernel source preparation:

    build/targets/vortex-v3/prepare-kernel.sh

After a change in the kernel source tree, export the whole difference from the pinned upstream revision, staged
changes included (plain `git diff` leaves those out), and record the new tree in kernel-import-tree.txt:

    git -C artifacts/vortex-v3/linux-6.18.67 diff --binary --full-index HEAD \
        > kernel-patches/vortex-v3/0001-vortex-v3-bringup.patch

Then check it: `prepare-kernel.sh` with an empty VORTEX_ARTIFACTS directory must reconstruct that tree.

Kernel compilation and boot image packaging:

    build/targets/vortex-v3/build-kernel.sh

The local migration milestone is stored under:

    artifacts/vortex-v3/milestones/migration-working/

Physical display rendering, brightness changes and input
events should continue to be tested following kernel changes.
