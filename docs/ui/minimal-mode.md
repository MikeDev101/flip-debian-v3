# Minimal mode

A phone without its advanced and internet features, for people who want less of a phone (owner, 2026-12-23). A choice in
the first-boot setup ([first-boot.md](first-boot.md)) and in Settings > System > Minimal mode, off unless taken. Stored as
`/etc/flip/minimal_mode` (1: on).

**To turn off minimal mode, go to Settings > System > Minimal mode.**

| Left out | Shown | Refused underneath |
|---|---|---|
| Web browser | no Browser in the Menu, Hidden apps or Shortcuts | `flip-hookd` does not start `flip-browser` |
| Internet radio | no Radio in the Menu, Hidden apps or Shortcuts | `flip-hookd` does not start `flip-ffmpeg-live` |
| Terminal (a root shell, so a way around all of this) | not in the Menu, Hidden apps or Shortcuts | `flip-hookd` does not start the login |
| Hotspot | no row in Network > Hotspot & tethering, and none found by the search | `flip-hookd` refuses `flip-hotspot start` |
| USB networking and USB tethering | no rows in Network > Hotspot & tethering | `flip-hookd` refuses `flip-usb set ... on` for both |
| Files over Bluetooth, except contact cards | Share offers Bluetooth for `.vcf` files only | `flip-bt-receive` refuses every other file unasked, in both directions, and does not keep a `.vcf` that is no card inside |

What stays: calls, texts and picture messages, Bluetooth headsets, contact cards over Bluetooth, music, camera, USB file
transfer. **Wi-Fi and mobile data stay too**: Wi-Fi calling and picture messages need them, and with the features above
gone nothing on the phone uses them for anything else.

Turning it on asks first, in setup and in Settings (the same question, `minimal_ask()`), then closes the terminals, lets a station go, and turns the hotspot and the USB network off. From
Settings it then asks "Restart phone?" (`apps_ask_restart()`); Cancel leaves the mode on without a restart. The same is done
when the interface starts with the mode on. A file on its way over Bluetooth is judged at its end. Turning it
off brings everything back; the Menu's order, its hidden apps and the shortcuts keep the names of the apps that were away.

It is a choice, not a lock: whoever holds the phone can turn it off, and ADB and SSH over Wi-Fi are not touched. The gate is one
function per side: `minimal_mode()` (`build/gui/minimal.c`), `minimal_refuses()` (`build/tools/flip-hookd.c`), `may_pass()`
(`tools/platform/bt-receive/flip_bt_receive.c`). An app that needs the internet is marked `advanced` in `apps.c`'s table.

Tests: `tests/test_minimal_mode.py`, `tests/test_hookd.py`, `tools/platform/bt-receive/test_bt_*.py`,
`tools/ux/first-boot/test_first_boot_ui.py`. Captures 1130-1143.
