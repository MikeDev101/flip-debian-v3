# Vortex V3 shutdown and restart

## Status

Physically validated on Linux 6.18.67, build #12,
December 8, 2026.

## Restart

The MT6739 TOPRGU watchdog driver provides a
Vortex-specific restart implementation.

- Restart handler priority: 192.
- PSCI restart handler priority: 129.
- Set NONRST_REG2 bit 13 to bypass the power key.
- Configure hardware reset and disable DDR retention.
- Trigger TOPRGU software reset.
- Permit PSCI fallback if the reset attempt returns.

Enabled through the vortex,v3-watchdog compatible.

## Poweroff

The MT6739 PMIC wrapper provides an atomic-safe
MT6357 poweroff handler.

- PMIC register: PPCCTL0 (0x0a08).
- Power hold: bit 0.
- WACS2 command offset: 0xc20.
- WACS2 status offset: 0xc24.
- WACS2 valid-clear offset: 0xc28.
- Handler priority: SYS_OFF_PRIO_HIGH.

The handler uses bounded atomic polling and avoids
sleeping regmap operations during final shutdown.

Enabled through the vortex,pmic-poweroff DT property.

## Validation

- Native reboot without physical button intervention.
- Physical shutdown while disconnected from USB.
- Phone remains off until subsequently powered on.
- RTC retention through shutdown.
- Successful native eMMC Debian startup.
- Zero reported ext4 errors and failed systemd units.

## Limitations

The minimal PMIC power-hold release does not reproduce
the complete vendor RTC poweroff preparation sequence.

The exact restart handler responsible for the successful
reset has not been independently confirmed by persistent
shutdown logs.

USB connection while powered off triggers the bootloader
charging boot path, which currently launches normal Debian.

Charging-only boot, shutdown with a charger attached,
and standby current measurements remain unvalidated.

## Recovery

artifacts/vortex-v3/milestones/poweroff-restart-working/
artifacts/vortex-v3/milestones/restart-trial-working/
artifacts/vortex-v3/milestones/rtc-working/
