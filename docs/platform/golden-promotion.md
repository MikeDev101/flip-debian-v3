# Promoting the golden root

The phone boots main (userdata, attempts 1-3), then golden (attempts 4-6), then rescue, as `build/initramfs/init` and
`tools/install-stage2.sh` arrange it. **Golden is the full image `build/out/rootfs-1g.ext4` written at offset 0 of
`super`** (an ext4 labelled "flip-golden"; stage 2 overwrites the stock LP data with it); the stage-1 bring-up root
("legacy", the third try) stays in the last 436 MiB of `super`. Golden is updated only after a build has proven good
boots on main.

## Procedure (`tools/flip-promote-golden.py`)

1. Preconditions, read-only: main runs and is committed; `build/out/rootfs-1g.ext4` is built from the tree main runs
   (build/out/SHA256SUMS.local) and from the current commit (its ext4 UUID, which build-all.sh derives from the commit;
   an image built before uncommitted files were committed is refused); this build's boots are good (10 cycles of the
   radio reboot check, the silent regression); the image is rehearsed in qemu
   (tools/acceptance/stage1-bringup/rehearse.sh); the image ends before the legacy slot (super size - 436 MiB).
2. Back up the current golden (the first 1 GiB of super) to the host, privately.
3. `tools/flip flash super build/out/rootfs-1g.ext4` from main: only the image's bytes from offset 0, read back and
   compared.
4. Boot golden once on purpose (attempt count set past main's limit), check that it reaches Home and the radio, commit,
   set the attempt count back to 0, reboot into main, commit.
5. Record the build and the image hash.

Main is never touched. A failed write leaves golden broken until it is written again (from the backup); legacy and
rescue remain behind it. The recovery partition is flashed from the same build and rescue booted once.

A root built without a table the boot image needs (for example the /run group table, [privileges.md](privileges.md))
loses radio and audio on golden's first boot; the tool stops ("not ready within 240 s") and main is untouched. Golden's
first boot also performs a new root's first-boot provisioning, so its LTE+IMS time is longer than main's.

Verified on the phone: promotion with the tool, golden booted and back on main, recovery flashed, rescue booted once,
drift 0 against the build.
