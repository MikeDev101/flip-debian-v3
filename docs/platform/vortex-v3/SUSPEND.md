# Vortex V3 system suspend

## Kernel baseline

- Linux 6.18.67, AArch64
- Hardware: MediaTek MT6739
- CONFIG_SUSPEND=y
- CONFIG_PM_SLEEP=y
- CONFIG_PM_SLEEP_DEBUG=y
- CONFIG_CPU_IDLE=n
- Native Debian root filesystem on internal eMMC

## Embedded FDT mapping regression

Enabling suspend initially caused PID 1 to crash before
executing the initramfs initialization script.

The failure was reproducible even with the internal display
driver disabled.

BusyBox crashed while parsing DWARF unwind metadata:

- PC: 0x402b10
- LR: 0x4c0380
- Fault address: 0xffffffffff736f59
- Expected CIE displacement: 0x000069b8
- Observed implied displacement: 0x00e80000

Memory diagnostics identified corruption consistent with
ARM64 page-table descriptors overwriting embedded initramfs
data.

The affected FDE was located at physical address 0x40c00008
in the diagnostic kernel image.

The suspected mechanism was map_fdt() descending through an
existing block mapping as though it were a page-table
descriptor when remapping the embedded device tree.

## Fix

arch/arm64/kernel/pi/map_kernel.c now recognizes a valid
embedded FDT residing entirely within the already-mapped
kernel initdata region and avoids redundant mapping.

The normal external-FDT mapping path is retained.

## Hardware validation

Kernel #20:
- Suspend-enabled boot successful.
- Both display drivers registered.
- Repeated native reboot successful.
- 100 consecutive AArch64 BusyBox executions successful.
- All three existing eMMC test files passed integrity checks.

Kernel #21:
- Temporary exception-handler diagnostics removed.
- Canonical platform patch reconstructed and verified.
- Native eMMC boot successful.
- Both display devices and backlights registered.
- Hardware RTC initialization successful.
- All three eMMC integrity checksums matched.
- Zero ext4 errors.
- Zero failed systemd services.
- No reported kernel faults.

Canonical kernel import tree:
7c32e7e5e659e2ecdf065fb38482185f94ff0703

Recovery image:
artifacts/vortex-v3/milestones/suspend-clean-working/vortex-v3-suspend-clean.img

## Suspend testing

Available states:
- freeze
- mem

Available memory sleep modes:
- s2idle
- deep (default)

Available PM diagnostic levels:
- freezer
- devices
- platform
- processors
- core

Actual suspend/resume remains untested.

The embedded FDT fix does not attempt to handle malformed
embedded device trees or arbitrary overlapping mappings.

The earlier RTC NVMEM boot regression may have shared the
same underlying mechanism, but this has not been verified.

## Processor sleep states and frequency (2026-12-24, kernels #182 and #183 on the phone)

Up to #181 the kernel has no cpuidle and no cpufreq: an idle processor only stops its clock (WFI), all four stay
powered, and they run at a fixed 949 MHz and 1.15 V (VPROC) from the boot loader. Read on the phone with
`modules/vortex-pmprobe` (read-only):

- The power controller's firmware (MCUPM) runs: the stock kernel's status question to the secure firmware answers 0xff.
  Stock's idle states need it. The boot loader starts it; the kernel loads nothing.
- Dynamic clock gating is on in every register stock's kernel sets for the processor, bus and infrastructure
  (`dcm_v1/mt6739`), so there is nothing to gain there.
- System sleep has never run (`suspend_stats` all zero, systemd's sleep targets are masked).

| Part | From stock | On #182 |
|---|---|---|
| cpu-off | mcdi-cpu, PSCI 0x00010001, 300 us exit, 4.5 ms minimum | Present, disabled at boot |
| cluster-off | mcdi-cluster, PSCI 0x01010001 | Present, disabled at boot |
| Timer that wakes a powered-off processor | APXGPT, SPI 166 | GPT1 through timer-mediatek; the architected timer stays the clock |
| Frequency | 16 points to 1.274 or 1.495 GHz by speed grade | The nine points from 299 to 962 MHz, same for every grade; a module, not loaded by itself |
| Voltage | VPROC 0.95 to 1.156 V for these, VSRAM_PROC 0.1 to 0.2 V above, 1.2 V while switching | The same steps |

Nothing changes at boot: the states start disabled (`cpuidle_psci.start_disabled=1`) and the frequency driver has no
module alias. The points above 962 MHz wait for a temperature sensor driver (`CONFIG_THERMAL` is off). An orderly
restart or power-off is meant to set 962 MHz first, so the boot chain does not start at a low voltage; after a crash it
relies on the PMIC reset of charging/0002. Both are test 6.

### Results on the phone, 2026-12-24 (#182)

Current by the battery gauge's charge counter over 240 s: display off, LTE, Wi-Fi and Bluetooth on, USB connected,
charging paused. (`current_now` is no measure here: read right after other work it shows that work, 200 mA for 128.)

| | Average | Processors off |
|---|---|---|
| All off | 121 mA | 0 % |
| cpu-off | 106 mA | 83 to 96 % |
| cpu-off and cluster-off | 104 mA | 77 to 96 % in cluster-off |

- With both on: Wi-Fi, a load on all processors, eMMC reads, camera preview, 5 s of silent playback and a Bluetooth scan
  as with them off; no kernel error; a restart came back with LTE and Wi-Fi up. About 1.4 % of cpu-off entries were
  refused by the firmware, which only means the processor stays on that time. Calls in and out over
  LTE and over Wi-Fi passed (the owner, on #183). Not yet: hours of use, hotspot.
- **Watchdog.** The kernel feeds the hardware watchdog from boot, which covers a phone that stops as a whole, not one
  processor that stays asleep. `vortex-cpu-watchdog` moves itself onto every processor before each feed (every 10 s, 30 s
  limit); `vortex-power-states.sh` turns nothing on without it. Checked by keeping one processor busy for good: the
  phone reset by itself and was back 69 s after the hang.
- **Frequency scaling is not to be used on #182.** All nine points gave their clock and VPROC, 440 changes in a row, but
  VSRAM_PROC never left 1.25 V: the mainline regulator driver wrote the selector to the wrong bits (power/0002). At
  0.95 V that is 0.3 V between the two, stock allows 0.2 V; it ran so for some minutes. #183 has the fix, and the driver
  now reads each supply back and stops if it did not follow.

### Frequency scaling on the phone, 2026-12-24 (#183)

- The selector fix holds: over 440 changes every point had its clock and VPROC, with VSRAM_PROC 0.1 to 0.2 V above.
- It saves nothing measurable, with both sleep states on: idle 103 mA against 104 at a fixed 962 MHz (240 s each); a
  light load (short bursts, 70 s each, twice) 135 and 139 mA against 133 and 133. Work done sooner lets the processors
  power off sooner, and schedutil brings 1300 timer interrupts a second instead of 290. **So it stays off.** Its use
  would be the points above 962 MHz, which need the temperature sensor first.
- Open fault: twice (701 s and 1013 s after boot) the read-back at 962 MHz failed with -5 after the clock had changed,
  probably VPROC still on its way down from the 1.2 V of the switch (not proven). The supply then stays too high, which
  is the harmless side. To settle before any use of scaling.
- Test 6 at 299 MHz was not run: nothing uses that point.
- Key to screen with the display on, 20 presses: median 169 ms (slowest 299) with the sleep states, 195 (306) without.
  The sleep states cost nothing there; the 50 ms budget is missed either way, which is the interface's own.

### On at every boot (2026-12-24, the owner's yes)

`vortex-cpu-watchdog.service` starts at boot and turns the states on (`vortex-cpu-sleep on`) once the watchdog runs; when
it stops they go off. The kernel still starts with them disabled, so removing the service is the way back. After a hang,
a panic or a loss of power (`vortex_reset/reason`) they stay off until the next orderly restart: a fault of theirs cannot
restart the phone again and again. Checked on the phone: stop and start, the program killed, a processor hung on purpose
(reset, and off afterwards), then a normal restart (on, everything else up). Host test: `tests/test-cpu-sleep.sh`.

### Tests, in this order

`scripts/vortex-power-states.sh` does each step; a restart undoes all of them. Charging is paused
(`echo 0 > charge_auto`) for each current reading, display off, same radios on.

1. Boot of #182 with everything off: modem, VoLTE, Wi-Fi, Bluetooth, camera, sound, charging as on #181.
   `sample 300`: the baseline current.
2. `idle cpu-off on`, 30 min with the display off and on; `failed` stays 0. `sample 300`.
3. `idle cluster-off on`, the same.
4. `freq on`: every point set by hand first, then schedutil; key response against the 50 ms budget. `sample 300`.
5. A call over LTE and one over Wi-Fi (the owner's), Internet radio, hotspot, camera preview and photo with all on.
6. A restart, a power-off, a held power key and a forced crash with the frequency at 299 MHz.
7. Only then: enabled at boot from the root filesystem (done for the sleep states).

### After that: system sleep

Budget: 1 %/h, about 10 mA. Processor states alone leave memory, the main PLL and the 26 MHz clock on. s2idle comes
first (no firmware involved, the states above do the work), then stock's suspend state (PSCI 0x01010005) with its power
controller settings (`spm_v4/mtk_spm_sleep_mt6739.c`). Before either, each of these needs its suspend and wake path:

- vortex_ccci has none: the modem must wake the phone for calls and texts while the link sleeps.
- The Wi-Fi/Bluetooth driver holds the `MT662x` wake lock from boot: a read of `/sys/power/wakeup_count`, which
  flip-suspendd starts with, never returns today (seen on the phone, on USB power).
- Bluetooth stays able to wake the phone while it is on (owner, 2026-12-24): a file sent by a paired device now, tethering
  later. With it off, its wake source is off too. Found so far: the radio has its own line for it (`BTIF_WAKEUP_IRQ`, SPI
  201), the same event stock lets wake its power controller (`R12_CONN2AP_SPM_WAKEUP_B`), and the interrupt chip here
  accepts `enable_irq_wake`. The phone listens for connections with the display off (`PSCAN`), and vortex_btstp already
  holds the phone awake for a moment on each arrival. Missing: the radio's own power saving never runs (that line has
  fired 0 times since boot, which is also why `MT662x` stays held), and the line is not marked as a wake source. The
  hold must last until flip-bt-receive has its answer: a request waits for the person.
  Processor sleep states need none of this: every interrupt ends them.
- Work under way must hold off system sleep (owner's question, 2026-12-24): music, radio, recording, calls; Bluetooth and
  USB file transfers, downloads; hotspot and tethering; an update. Nothing does today: this kernel has no
  `/sys/power/wake_lock`, flip-audiod's ALSA build leaves its lock out, flip-ui's and the alarm's writes go nowhere, and
  flip-bt-receive and flip-usb never had one. One shared way for all of them comes before the first automatic suspend.
- Keypad, lid, power key, RTC alarm and charger as wake sources; the charger monitor stops in suspend (it re-arms the
  hardware cutoff), so no suspend while charging at first.
- flip-suspendd (the TCL's) can then drive it; it is not on the Vortex.
