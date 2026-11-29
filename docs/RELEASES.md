# Releases

A release holds the parts of the images that this project may redistribute. The rest belongs to TCL and MediaTek and
comes from your own phone:

| In the release | From your phone's stock firmware |
|---|---|
| the main Debian root, without `/opt/android` (`flipian-VERSION-root.tar.zst`) | the vendor runtime: radio, IMS, Wi-Fi, audio, camera, sounds, pictures (`/opt/android`, from `super` and `logo`) |
| stage 1's bring-up root (`flipian-VERSION-bringup.tar.zst`) | the kernel and device tree (from `boot` and `recovery`) |
| the boot and rescue ramdisks (`ramdisk-{boot,rescue}.cpio.gz`), `libpropshim.so` (ours, placed in `/opt/android`) | |
| `release.env` (the commit and time the images are made with), `SHA256SUMS` | |
| `flipian-VERSION-sources.tar`: the source of every binary the release ships (each Debian package's source, TCL's kernel tree for the Bluetooth modules, FFmpeg); this project's own source is the tagged commit | |

No release holds an SSH key: you add your own when you assemble.

## Assembling a release

1. Read the phone's stock partitions `super`, `logo`, `boot` and `recovery` into `dump/super.img`, `dump/logo.img`,
   `stock/boot.img` and `stock/recovery.img` (for example with mtkclient: `tools/flip-mtk r super dump/super.img`).
2. Check out the release's commit (`git checkout vX.Y.Z`) and download its files into a directory.
3. `FLIP_ROOT_AUTHORIZED_KEYS=<your ssh public key> build/assemble.sh DIRECTORY`

`build/assemble.sh` extracts the vendor runtime from your `super` as a full build does, installs it into the root with
the same installer, adds your key, and writes `build/out/`: `rootfs-1g.ext4`, `rootfs-432m.ext4`, `flip-boot.img`,
`flip-rescue.img`, and the same two boot images made for the other partition, `flip-boot-in-recovery.img` and
`flip-rescue-in-boot.img` (stage 1 boots the bring-up root from recovery). Then flash as [FLASHING.md](FLASHING.md) says. Host packages: [FLASHING.md](FLASHING.md#host); the
compilers are not needed.

## Making a release

On a clean checkout: `FLIP_NO_REMOTE_ACCESS=1 build/build-all.sh`, then `build/release.sh vX.Y.Z`; publish
`build/out/release/vX.Y.Z/` with the commit tagged. `release.sh` refuses a build with SSH keys, a bring-up root
holding stock files, a changed checkout or images older than it.

Assembling a release with `FLIP_NO_REMOTE_ACCESS=1` gives the same bytes as the build it was made from: the images are
made by one script (`build/make-images.sh`) from the same trees, commit and time.
