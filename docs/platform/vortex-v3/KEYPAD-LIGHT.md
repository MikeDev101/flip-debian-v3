# Vortex V3 keypad light

**State:** working on the phone through a temporary module on Kernel #147 (owner saw it blink, 2026-12-15). There is
no permanent driver yet.

## Hardware

- The stock device tree drives it as `mediatek,keyboard-backlight`, `led_mode = 3` (PMIC), `data = 2`: MT6357 current
  sink ISINK1.
- The stock driver (`mtk_leds.c`, `mt_brightness_set_pmic()`) sets step 3, full duty and 500 Hz. The vendor header calls
  step 3 16 mA; the MT6357 data sheet's register table agrees, but its electrical table says 8 mA. Not measured.
- Registers: clocks `0x1e10` bits 1 and 4 (1 = off), frequency `0x1e88`, step and duty `0x1e8a`, enable `0x1e96`
  (bit 1 light, bits 5 and 11 clocks), mode `0x1e98`.

## Heartbeat

    scripts/vortex-keypad-heartbeat.sh on
    scripts/vortex-keypad-heartbeat.sh off

`on` builds `build/targets/vortex-v3/modules/keypad-heartbeat/` against the current kernel build and loads it from
`/run`. It gives two 70 ms flashes every 1.5 s. The kernel times each flash, so the light stops changing if the kernel
hangs. It does not show that Debian's services are healthy. After a reboot it has to be started again.

## Not done

- `off` (module unload) has not been run on the phone.
- Suspend behaviour and the light's battery drain are untested.
- Kernel #147 has no LED class. The permanent version is an ISINK1 LED driver with the standard `heartbeat` trigger in
  a later kernel; mainline `leds-mt6323` has no MT6357 entry. The module must not be loaded together with that driver.
