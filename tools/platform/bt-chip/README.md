# Bluetooth controller init (2026-11-17)

Scope: stock chip init, descriptor hand-off and symmetric bounded shutdown. Files: `build/tools/flip-bt-chip.c` (new,
bionic), `build/tools/h4.h` (new, shared H4 framing), `build/tools/stpbt-vhci.c`,
`build/rootfs-overlay/usr/local/sbin/flip-bt`.

## What it does
- **Setup, as the stock Bluetooth HAL:** `libbt-vendor.so` `init(callbacks, 00:00:00:00:00:00)`, then
  `POWER_CTRL on`, then `USERIAL_OPEN` (the library's `/dev/stpbt` descriptor, non-blocking), then `FW_CFG`. The library then
  sends the NVRAM/BT_FW.cfg commands through `xmit_cb` from its own thread. The helper is the controller's only
  reader during setup: it matches Command Complete to the pending command, gives the library an 8-byte-header
  event buffer, and ends a Command Status without a callback, as AOSP does.
- **Hand-off:** after `fwcfg_cb(success)` and return from `FW_CFG`, the reader thread stops, and `stpbt-vhci fd:3 /dev/vhci` is started with
  the controller as fd 3. The helper keeps its own copy only so that `USERIAL_CLOSE` can close it later. It never
  reads it again.
- **Stop (SIGTERM from `flip-bt down`):** the bridge gets SIGTERM and 2 s, then SIGKILL. After its exit the
  helper resumes controller reads for `EPILOG`. It stops the reader before `cleanup`, `USERIAL_CLOSE` and
  `POWER_CTRL off`.
- **Failures** are reported on stderr and `/dev/kmsg`, with exit codes `flip-bt up` turns into words:

  | Code | Meaning |
  |---|---|
  | 2 | library or ABI |
  | 3 | init, power or open refused |
  | 4 | configuration failed |
  | 5 | timeout (20 s) |
  | 6 | bridge failed |
  | 7 | stopped during setup |

  The controller is always released: in the stock order when the library returned, otherwise by exiting, since
  the stock `FW_CFG` waits for properties without a bound and the kernel closes the descriptor.
- **Bridge:** endpoints may be paths or `fd:N`; a write waits on POLLOUT (2 s) instead of spinning on EAGAIN. H4
  reassembly is shared with the helper (`h4.h`).
- **`flip-bt`:**
  - `up` starts the helper, waits for `hci0`, then checks BlueZ actually powered the controller. On a refusal,
    it releases the controller and reports the failure.
  - `down` is bounded at 8 s before SIGKILL, and only signals a process whose comm is `flip-bt-chip`.
  - `up` and `down` share an operation lock.
  - `status` shows `chip: configured`.

## Host tests
`test_bt_chip.py` (run it in the background, about a minute):
- **Setup:** the real helper and real bridge run under qemu against `fake_bt_vendor.c`, which mimics the traced
  library and puts a fake controller behind the descriptor.
- **Service path:** configuration, hand-off, then HCI through the bridge in both directions, and the stop order.
- **Controller streams:** split, noisy and garbage streams, and three start/stop cycles.
- **Failures:** configuration failures (callback fail, silent controller, Command Status, error status, op
  refused), timeout with and without the library returning, init/power/open refusals, and a missing or wrong
  library.
- **Interruptions:** SIGTERM during setup, bridge killed, missing bridge, and a bridge that ignores SIGTERM with
  epilog unanswered.
- **Bridge on its own:** bad endpoints, and 200 KB written host-to-controller while the controller doesn't read.
- **`flip-bt` in a sandbox:** each failure reported, up/status/down, a helper that ignores SIGTERM, a stale or
  foreign pid file.
- **Integration checks:** the bridge waits for both the configuration callback and operation return. An HCI
  completion required by EPILOG reaches the library after bridge exit. A BlueZ power refusal releases the controller.

## Not covered
- PIN and passkey prompts, headset audio and coexistence throughput have separate hardware checks.
- After SIGKILL of the helper, `flip-bt down` kills a leftover `stpbt-vhci`, and the kernel closes the controller.
  No EPILOG is sent then.

## On-phone acceptance
1. `flip-bt up`: the log has `controller configured` and `bridge N started`; `hciconfig -a` shows the NVRAM address,
   not a chip default; `btmon` during `up` shows no command failing.
2. `flip-bt down` returns within 8 s; `pgrep stpbt-vhci` is empty; `/dev/stpbt` can be opened again; `up` again
   works. Repeat 5 times.
3. With `vendor.service.nvram_init` withheld, `flip-bt up` fails within about 25 s with "timed out", and the
   controller is released (a following `up` works once the property is back).
4. Wi-Fi throughput with Bluetooth scanning, before and after (coexistence values now applied).

## Pairing and saved devices

`flip-bt-peers` reads BlueZ's typed `Paired`, `Bonded` and `Connected` properties.
BlueZ sets `Paired` once it exchanges material for an encrypted connection.
`Bonded` means it retained the key. Connect and Forget act on that saved bond.

On this kernel, `hci_io_capa_request_evt()` in `net/bluetooth/hci_event.c`
clears the bonding bits while the adapter is non-bondable. The handset test
saw `No Bonding` in both IO capability replies and `Store hint: No` after
authentication. `Paired` then went false at Disconnect. The helper opens a
30-second pairable window for an explicit local Pair when needed, restores
the previous settings afterward and leaves discovery visibility alone. It
uses the same operation lock as `flip-bt up` and `down`.

The corrected handset replay proved the saved key survives Disconnect and
controller restart. The native keypad replay used the production command
path, a synthetic display and one controlled host.
