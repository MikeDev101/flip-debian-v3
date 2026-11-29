# Who can reboot or power off the phone

Every path that can reboot or power off the phone, read from the tracked sources (rootfs overlay, tools, GUI,
early-boot script, host scripts) and the kernel source tree in `kernel-4.14/`. The running kernel is the stock
binary and the kernel tree is the vendor's generic source, so kernel entries say what that source contains, not
what the phone's binary was proven to do. Every clean request is recorded by the request wrappers
([shutdown-provenance.md](shutdown-provenance.md)).

## Two kinds of shutdown
- **Clean**: someone runs `reboot`, `poweroff`, `halt`, `shutdown` or `telinit 0/6`; sysvinit then runs the
  stop scripts, among them `flip-radio-shutdown` (`Default-Stop: 0 1 6`), which writes
  `/var/log/flip-radio-shutdown.log`. A completed modem shutdown record therefore proves a clean path, and
  nothing else: that record does not say which runlevel was entered or who asked.
- **Direct**: the `reboot` system call without init (`reboot -f`, `reboot2`, kernel `kernel_restart` /
  `kernel_power_off` / `machine_power_off`), a watchdog or a power loss. No stop script runs.

A power-off can look like a reboot afterwards: with a charger or USB host attached the phone starts again by
itself after powering off. "It came back up" does not distinguish runlevel 6 from runlevel 0.

## Clean initiators in the tree
| # | Initiator | Call site | Asks for | Its own record |
|---|---|---|---|---|
| 1 | GUI Power menu "Reboot" | `build/gui`, `reboot` through flip-hookd | reboot | none |
| 2 | GUI Power menu "Power off" | `build/gui`, `poweroff` through flip-hookd | power off | none |
| 3 | Text menu "Reboot" / "Power off" | `build/rootfs-overlay/usr/local/bin/flip-menu` | both | none |
| 4 | Battery guard (low level, low voltage, cold, hot) | `build/tools/flip-battery-guard.c` `execl("/sbin/poweroff")`, from `request_shutdown()` | power off | **yes**: `/var/lib/flip/battery-last-shutdown.json`, written and synced before the request |
| 5 | Dead-man (development mode): boot not committed in 600 s, no host heartbeat for 2700 s, uptime clock unreadable | `build/rootfs-overlay/usr/local/sbin/flip-deadman` `/sbin/reboot &`, then after 90 s the direct `reboot2` | reboot | **yes**: `REBOOT: <reason>` in `/state/logs/deadman.log` and the kernel log, before the request |
| 6 | Host command `flip reboot` (no reason) | `tools/flip`, over SSH, `nohup /sbin/reboot &` | reboot | none on the phone; nothing on the host either |
| 7 | Host script that calls #6 in a loop | `tools/radio-reboot-check.py` (one reboot per cycle) | reboot | its own output file on the host only |
| 8 | Host installer | `tools/install-stage2.sh` `flip reboot` | reboot | host terminal only |

## Clean initiators outside the tree (cannot be excluded from source)
| # | Initiator | How | Its own record |
|---|---|---|---|
| 9 | Any root shell: any SSH session, the serial console (`ttyGS0` getty, `build/configure-rootfs.sh`), the "Terminal" entry of the text menu | typing or scripting `reboot` / `poweroff` / `shutdown` / `telinit` | none (a shell history at best) |
| 10 | Kernel asking user space to power off: `orderly_poweroff()` runs `/sbin/poweroff` as a helper | generic thermal core on a critical trip (`kernel-4.14/drivers/thermal/thermal_core.c`); MediaTek charger when it finds no battery three times (`drivers/power/supply/mediatek/charger/mtk_charger.c`) | a kernel log line only, lost with that boot unless the console was saved |
| 11 | A signal to init: `SIGINT` (the `ctrlaltdel` line of `/etc/inittab`, if the Debian default is still there) or `SIGPWR` (`powerfail` lines) | any root process | none |
| 12 | Anything Debian itself schedules (a package's maintainer script, `shutdown` with a time) | not in the tree | none |

Not initiators: the carrier-pack and radio "reset" paths restart the modem or the adapter, not the phone; the
stock thermal daemons started by `flip-thermal` were not found to call a reboot in anything tracked (their
binaries are stock and were not read).

## Direct (not clean) paths, for completeness
| Initiator | Call site | Trace |
|---|---|---|
| Early boot: ramdisk stuck | `build/initramfs/init` `reboot -f` | kernel log line "watchdog-1" |
| Early boot: Debian not committed and no dead-man | `build/initramfs/init` `reboot -f` | kernel log line "watchdog-2" |
| Rescue idle | `build/initramfs/init` `reboot2 \|\| reboot -f` | `/state/logs/last-initramfs.log` when `/state` is usable |
| `reboot2 [reason]` (direct system call) | `build/tools/reboot2.c`; used by #5's second stage, by `flip reboot recovery\|bootloader` (`tools/flip`) and in rescue (`tools/flip`) | none of its own |
| Kernel thermal coolers bound by the stock policy (`mtktscpu-sysrst` at 117 °C, `mtktsbattery-sysrst` at 60 °C, checked in `build/rootfs-overlay/etc/init.d/flip-thermal`) | kernel | kernel log only |
| Kernel battery/charger/PMIC paths (`kernel_power_off`, `kernel_restart`, e.g. `drivers/power/supply/mediatek/battery/mtk_battery_core.c`, `drivers/misc/mediatek/pmic/*/pmic_throttling_dlpt.c`) | kernel | kernel log only |
| Hardware: long power-key reset, PMIC under-voltage, watchdog, battery removal | none | none |

## Telling them apart afterwards

All clean paths end in the same four commands (`reboot`, `poweroff`, `halt`, `shutdown`) and then in the same stop
sequence, so the record sits there rather than in each initiator ([shutdown-provenance.md](shutdown-provenance.md)):
- the four commands are diverted (`dpkg-divert`, so package upgrades keep it) to a wrapper that appends one synced
  line to the journal (wall time, uptime, boot id, the command and its arguments, and the caller's ancestry from /proc:
  pid and `comm` up to init, the terminal and the SSH address family only, never the address), then runs the real
  command; this identifies the GUI, the text menu, the battery guard, the dead-man, an SSH session, the serial
  console and the kernel's helper (#10: the parent is a kernel thread);
- the stop client in `flip-radio-shutdown` records the runlevel being entered.

At the next boot: request + stop = clean and attributed; stop only = clean, by a signal to init or `telinit` (#11);
neither = not clean (a direct system call, a watchdog, power). Also: a new `REBOOT:` line in `deadman.log` means #5,
`battery-last-shutdown.json` means #4. An unchanged pstore archive says nothing about a clean path. A power-off with a
charger or USB host attached restarts by itself, so "it came back up" does not tell runlevel 6 from 0; the stop record
does.

A root process that calls the `reboot` system call itself (`reboot2` included) leaves no request line: it shows as
"neither".

## Limits
- The kernel entries come from the generic vendor tree; the stock binary may differ. Stock vendor user-space
  binaries (thermal daemons, radio) were not read for reboot calls.
- Host-side scripts are listed when they are tracked; an untracked or interactive host command is #9.
