# Vortex V3 hardware RTC

## Status

Verified on physical hardware with Linux 6.18.67,
kernel build #10, December 8, 2026.

## Hardware

- PMIC: MediaTek MT6357
- Driver: upstream rtc-mt6397
- Device: /dev/rtc0
- Hardware interrupt: PMIC hwirq 64
- Clock convention: UTC

## Verified functionality

- Hardware clock registration.
- Reading and writing calendar time.
- Hardware clock progression and retention across restart.
- One-shot alarm programming and interrupt delivery.
- Automatic kernel wall-clock initialization.
- System and RTC clocks within one second after boot.
- Zero ext4 errors and failed systemd units.

## Kernel configuration

CONFIG_RTC_CLASS=y
CONFIG_RTC_DRV_MT6397=y
CONFIG_RTC_HCTOSYS=y
CONFIG_RTC_HCTOSYS_DEVICE="rtc0"
CONFIG_RTC_SYSTOHC=y
CONFIG_RTC_SYSTOHC_DEVICE="rtc0"

Keep RTC_NVMEM and NVMEM disabled for now.

Earlier RTC-enabled builds with NVMEM enabled failed
during boot. Disabling NVMEM resolved the observed
failure, but its underlying cause remains unconfirmed.

## Userspace

Disable and mask fake-hwclock services and timer.
Otherwise, fake-hwclock can overwrite the correct
RTC-derived wall clock with a stale saved timestamp.

Use userspace/configure-rtc.sh during rootfs provisioning.

Since the arm64 image (December 2026) there is no fake-hwclock in the root filesystem, and `systemd-timesyncd` is on. The chip was found at
2070-01-01 on December 17, 17 and a half hours after it had started from there; what reset it is not known (a removed battery or the 4.14 kernel of that
night are possible). systemd replaces such a date by its own build date. Setting the time once (`timedatectl set-time`) corrects the chip as well.

## Remaining validation

- NTP-driven periodic RTC synchronization.
- RTC alarm wakeup from suspend.
- RTC retention across confirmed hardware poweroff.
- NVMEM boot regression investigation.

## Recovery

The RTC-less migration-working milestone remains available.

The verified RTC-enabled milestone is archived under:
artifacts/vortex-v3/milestones/rtc-working/
