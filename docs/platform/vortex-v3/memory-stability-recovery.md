# Vortex V3 Memory Stability and Storage Recovery

Checkpoint: 2026-12-09
Working kernel: Linux 6.18.67-vortex-v3-debian #27
Branch: port/vortex-v3

## Summary

Persistent native Debian operation has been restored after
investigating early boot memory corruption, runtime data
corruption, and historical ext4 errors.

No restoration of the Debian filesystem was necessary.

## Root causes and fixes

### Embedded ARM64 FDT mapping

The embedded FDT mapping path attempted to map a region
overlapping existing block mappings during early ARM64 boot.

This resulted in page-table entries overwriting initramfs
contents, including the static BusyBox executable.

The embedded FDT is now validated and reused from its existing
mapping when contained within the kernel initdata region.

Commit: 0a893b55

### Missing firmware memory reservations

Standalone recovery reproduced raw eMMC read corruption without
Debian userspace, ext4, or either display controller active.

A corrupted read contained data matching the stock modem image,
including its MOLY signature.

Six reservations recovered from the stock runtime device tree
were missing from the mainline-derived platform DTS.

| Region | Base | Size |
| --- | --- | --- |
| Modem memory | 0x66000000 | 256 MiB |
| Cacheable modem shared memory | 0x76000000 | 12 MiB |
| Noncacheable modem shared memory | 0x62000000 | 1 MiB |
| CCCI tag memory | 0x9fff0000 | 64 KiB |
| Bootloader log | 0x7ffbf000 | 256 KiB |
| EMI reserved memory | 0x7ffff000 | 4 KiB |

Total additional reserved memory: 269.31640625 MiB.

All six regions are conservatively marked no-map.

Commit: 3cee454a

Repeated raw reads, file reads, and subsequent persistent write
tests passed after introducing these reservations.

The exact hardware mechanism behind the corruption remains
unconfirmed. Firmware ownership and EMI protection require
further investigation before reclaiming any reserved memory.

## USB performance

Verbose MUSB FIFO debugging caused substantial USB overhead.

RAM-backed USB mass storage measurements:

- Original debugging configuration: 0.419 MB/s
- Reduced console logging: 7.9 MB/s
- MUSB dynamic debugging disabled: 11.04 MB/s

The resulting improvement was approximately 26.4 times.

USB operates in high-speed PIO mode. USB DMA was not enabled.

Kernel #27 retains initial MUSB dynamic debugging during USB
initialization but disables it before the Debian handoff.
Console loglevel is 4.

Cold boot with all MUSB debugging disabled remains untested.

## Standalone recovery and backup

Kernel #25 provides standalone BusyBox recovery, USB ACM,
and read-only USB mass storage.

The recovery environment does not start Debian or mount
the eMMC filesystem automatically.

All eMMC block devices are software write-protected.

A complete backup of the Debian partition was acquired:

- Device: /dev/mmcblk0p45
- Size: 12394135552 bytes
- Transfer rate: approximately 6.0 MB/s
- SHA256:
  13304180602457d2494804604ec84fb6b851bf8bf1ffb903782b1917debd9401

Backup location:
artifacts/vortex-v3/recovery/filesystem/debian-original.img

Offline e2fsck -fn completed all five stages with exit status 0.

The superblock retains three historical errors from
2026-12-08 19:48:16 EST (Unix timestamp 1796777296).

Journal start was zero. No structural repair was necessary.

The backup was deleted on 2026-12-21 on the owner's word; the later one of 17 December is in `~/vortex-backups/`.

## Protected Debian validation

Kernel #26 booted Debian through a volatile OverlayFS root,
with a read-only ext4 lower layer and 256 MiB tmpfs upper layer.

Both the physical eMMC disk and Debian partition remained
read-only throughout testing.

Results:

- 42 successful file checksum tests.
- 4.375 GiB of verified file reads.
- Zero DMA API errors.
- No failed systemd services or reported userspace crashes.
- Both LCD controllers physically operational.
- 60 internal modeset iterations completed.
- 38 external modeset iterations completed.

Continuous simultaneous frame rendering remains unverified.

Package verification completed with five discrepancies.
The discrepancies are consistent with Armbian customization
and a deliberately installed start-stop-daemon shell stub.

The protected boot took 123.831 seconds due primarily to
journal flushing and OverlayFS log file copy-up overhead.

## Persistent Debian validation

Kernel #27 restores the normal persistent ext4 root while
retaining the firmware reservations and USB logging changes.

Root filesystem:
  /dev/mmcblk0p45
  ext4 rw,noatime,errors=remount-ro

All other numbered eMMC partitions and boot partitions
remain software write-protected.

The parent disk is writable, so this is not hardware-level
protection against arbitrary privileged block writes.

Results:

- Boot time: 31.354 seconds.
- Available system RAM: approximately 1641 MiB after testing.
- Zero failed systemd services during health checks.
- Zero DMA API errors during validation.
- Historical ext4 error count remained 3.
- Native restart verified with changed boot ID.
- All four existing test files passed post-reboot verification.

### Initial persistent write test

File: /var/lib/vortex/persistent-write-test.bin
Size: 268435456 bytes
ADB transfer rate: approximately 4.2 MB/s

SHA256:
fea510ce34692a4ff261280c8cbeebe96a5fab6d70cf1c8be931805a203a051d

Six uncached readbacks passed, followed by successful
post-reboot verification.

### Sustained write test

File: /var/lib/vortex/sustained-write-test.bin
Size: 1073741824 bytes

Four 256 MiB direct-output writes with fsync completed.

Chunk durations:
- 45.8833 seconds
- 45.8390 seconds
- 45.8634 seconds
- 45.8223 seconds

Aggregate duration: 183.408 seconds.
Aggregate throughput: approximately 5.85 MB/s.

SHA256:
a0f1c244502bbb6a26f6f93df8b3644a68af99252591afb5f8ff0648ac7e5286

Three uncached 1 GiB readbacks matched the externally
calculated reference checksum.

No new ext4 errors or DMA API errors were detected.

The workload repeats the same 256 MiB data pattern and
therefore does not detect every possible addressing fault.

## Recovery milestones

Local artifacts under artifacts/vortex-v3/milestones:

- migration-working
- rtc-working
- poweroff-restart-working
- suspend-driver-only-working
- suspend-clean-working
- reservations-working
- usb-recovery-working
- protected-debian-working
- persistent-debian-working

The suspend-clean-working image predates the firmware memory
reservation correction and must not be used for writable
Debian operation.

Use persistent-debian-working as the current development
baseline and usb-recovery-working for standalone recovery.

## Outstanding work

1. Verify the sustained-write file after another reboot.
2. Perform a final offline filesystem inspection after writes.
3. Clear historical ext4 error flags only through a controlled
   offline maintenance procedure, if needed.
4. Integrate standalone recovery as a selectable build target.
5. Resume actual system suspend and wakeup testing.
6. Investigate USB resume and automatic re-enumeration.
7. Reduce ADB watchdog wakeups and unnecessary service logging.
8. Implement CPU idle states and CPU frequency scaling.
9. Investigate battery monitoring and charger support.
10. Continue modem, Wi-Fi, Bluetooth, audio and peripheral
    bring-up.

Suspend support is compiled in, and earlier PM diagnostic
stages passed. Actual low-power suspend has not been validated
with the corrected memory reservations.

No additional suspend tests were performed during this
storage recovery session.

## Final post-write validation (2026-12-09)

Kernel #27 successfully completed cold-boot verification of all
five storage test files, including the 1 GiB sustained-write file.

Final offline inspection using standalone recovery kernel #25
and read-only USB mass storage completed successfully.

- e2fsck -fn exit status: 0
- All five structural inspection stages passed.
- Historical filesystem error count remains 3.
- Historical error timestamps remain unchanged.
- Journal start: 0
- Allocated blocks: 1254653/3025912
- Lifetime writes: 7050 MB

The superblock contains unexpected last-mount and last-write
timestamps in December 2069 and April 2026 respectively.

RTC initialization, retention, and system clock synchronization
require further investigation before suspend wakeup testing.

Storage recovery validation is complete. No filesystem repair
was performed or is currently indicated.
