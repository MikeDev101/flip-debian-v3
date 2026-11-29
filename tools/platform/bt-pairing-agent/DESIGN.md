# Bluetooth Keypad Pairing Agent — Trace & Design

## 1. Local Dependency & Rootfs Audit

Inspected locally without network or package installation:

| Component | Host (`/`) | Phone rootfs (`build/rootfs/var/lib/dpkg/status`) |
|---|---|---|
| BlueZ daemon | `/usr/libexec/bluetooth/bluetoothd` (`5.85`) | `/usr/libexec/bluetooth/bluetoothd` (`5.82-1.1`) |
| D-Bus daemon & policy | `/usr/bin/dbus-daemon`, `/usr/share/dbus-1/system.d/bluetooth.conf` | `dbus`, `dbus-bin`, `systemd` (`busctl`) |
| Python bindings | `python3-dbus`, `python3-gi` (host test bus only) | **Not installed** (`python3-minimal` only; no `python3-dbus`, no `python3-gi`) |
| C build toolchain | `cc`, `arm-linux-gnueabihf-gcc` (`-static`) | Static ARMv7 binaries installed via `build/build-all.sh` and `build/configure-rootfs.sh` |
| D-Bus `-dev` headers | **Not installed** (`libdbus-1-dev` / `libglib2.0-dev` absent) | **Not installed** |

Consequence:
- The runtime helper (`flip-bt-pair`) must be a zero-dependency C11 binary speaking the D-Bus v1 wire protocol directly over `/run/dbus/system_bus_socket` (or `DBUS_SYSTEM_BUS_ADDRESS` / `FLIP_BT_BUS_ADDRESS` in host tests), matching existing static helpers in `build/build-all.sh:11-23`.
- No runtime packages are added to `build/rootfs`.

## 2. Traced BlueZ `AgentManager1`, `Agent1`, and `Device1` Lifecycle

Traced from `/usr/share/man/man1/bluetoothctl.1.gz`, `/usr/share/dbus-1/system.d/bluetooth.conf:10-25`, `/usr/bin/bluetoothctl`, `/usr/libexec/bluetooth/bluetoothd` (`5.85`), and `build/rootfs/usr/libexec/bluetooth/bluetoothd` (`5.82`):

### 2.1 Caller-Scoped Agent Association (No Global Default Change)
- `org.bluez.AgentManager1` at `/org/bluez`:
  - `RegisterAgent(o agent, s capability) -> ()` (`capability` in `DisplayOnly`, `DisplayYesNo`, `KeyboardOnly`, `NoInputNoOutput`, `KeyboardDisplay`; empty string defaults to `KeyboardDisplay`).
  - `UnregisterAgent(o agent) -> ()`.
  - `RequestDefaultAgent(o agent) -> ()` — **never called by `flip-bt-pair`**.
- In `bluetoothd` `pair_device` (`0xd9210`, specifically `0xd9358..0xd9394`):
  1. Reads `sender = dbus_message_get_sender(msg)` on the incoming `org.bluez.Device1.Pair()` call.
  2. Looks up `g_hash_table_lookup(agent_table, sender)` **first**.
  3. Falls back to `default_agent` (`0x198da8`) **only** when the `Pair()` caller has no registered agent on that D-Bus connection.
- Therefore, opening one dedicated D-Bus connection per local pairing operation, calling `RegisterAgent(agent_path, "KeyboardDisplay")`, and calling `Device1.Pair()` on **that same connection** binds all `Agent1` prompts for that bonding attempt to our process without touching the system-wide default agent.
- `bluetoothd` watches the caller's unique bus name via `g_dbus_add_disconnect_watch` (`0xaf8c0`), automatically destroying the agent entry if the helper crashes; on normal or cancelled exit, `flip-bt-pair` explicitly calls `UnregisterAgent(agent_path)` before closing its D-Bus socket and exiting.

### 2.2 `org.bluez.Agent1` Methods, Signatures, Replies, and Timeouts

| Method | Signature | Wire Mode & Timeout in `bluetoothd` | Keypad Prompt & Reply Rule |
|---|---|---|---|
| `Release` | `() -> ()` | `NO_REPLY` (`0xaf340`) | Marks agent unregistered, cancels any active modal (`BT_CANCEL_REMOTE`), replies `()` if reply expected. |
| `Cancel` | `() -> ()` | `NO_REPLY` (`0xaeac0`) | Dismisses active modal (`BT_CANCEL_REMOTE`) without hanging `Pair()`, replies `()` if reply expected. |
| `RequestConfirmation` | `(o device, u passkey) -> ()` | `with_reply`, `60000 ms` (`0xc4910`, `0xea60`) | Selected peer only. Formats `%06u`; sends `BT_PROMPT_CONFIRM_PASSKEY`. `Pair` -> `()`; `Cancel` -> `org.bluez.Error.Rejected`. |
| `RequestAuthorization` | `(o device) -> ()` | `with_reply`, `60000 ms` (`0xc47c0`, `0xea60`) | Selected peer only. Never auto-approved; sends `BT_PROMPT_AUTHORIZE_PAIRING`. `Pair` -> `()`; `Cancel` -> `org.bluez.Error.Rejected`. |
| `AuthorizeService` | `(o device, s uuid) -> ()` | `with_reply`, `60000 ms` (`0xbdb70`, `0xea60`) | Selected peer only, valid UTF-8 UUID. Never auto-approved; sends `BT_PROMPT_AUTHORIZE_PAIRING`. `Pair` -> `()`; `Cancel` -> `org.bluez.Error.Rejected`. |
| `RequestPasskey` | `(o device) -> (u passkey)` | `with_reply`, `60000 ms` (`0xc4e60`, `0xea60`) | Selected peer only. Sends `BT_PROMPT_ENTER_PASSKEY` (6 ASCII digits `000000`–`999999`). `Pair` -> `(u)`; `Cancel` -> `org.bluez.Error.Rejected`; navigation cancel -> `org.bluez.Error.Canceled`. |
| `RequestPinCode` | `(o device) -> (s pincode)` | `with_reply`, `60000 ms` (`0xc3f70`, `0xea60`) | Selected peer only. Sends `BT_PROMPT_ENTER_PIN` (1–16 printable ASCII `0x21..0x7e`). `Pair` -> `(s)`; `Cancel` -> `org.bluez.Error.Rejected`; navigation cancel -> `org.bluez.Error.Canceled`. |
| `DisplayPasskey` | `(o device, u passkey, q entered)` | `NO_REPLY` (`0xbddb0`) | Selected peer only. Replies `()` if expected; sends `BT_PROMPT_DISPLAY_PASSKEY` (`entered` `0..6` updates progress bar in place on same `req_id`). Local `Cancel` calls `Device1.CancelPairing()`. |
| `DisplayPinCode` | `(o device, s pincode) -> ()` | `with_reply`, `60000 ms` (`0xc4130` -> `0xdbf60` -> `0xc3c90`) | Selected peer only. **Subtlety:** `bluetoothd` waits for `DisplayPinCode`'s empty `METHOD_RETURN` before sending `MGMT_OP_PIN_CODE_REPLY` to the kernel while the user types on the remote peer, and `display_pincode_reply` (`0xdbf60`) ignores D-Bus error replies unless `Device1.CancelPairing()` (`0xd9900`) clears `auth->agent`. Therefore `flip-bt-pair` replies `()` immediately when a live UI socket is attached, shows `BT_PROMPT_DISPLAY_PIN`, and invokes `Device1.CancelPairing()` on local cancel/reject. |

### 2.3 Selected-Peer & Sender Isolation
1. **Verified `org.bluez` bus owner:** Before registering the agent, `flip-bt-pair` subscribes to `NameOwnerChanged(arg0='org.bluez')` and resolves `GetNameOwner("org.bluez")` into `ctx.bluez_owner`. Any `Agent1` call where `m->sender != ctx.bluez_owner` is rejected immediately with `org.bluez.Error.Rejected` without touching the UI.
2. **Selected peer only:** `ctx.device_path` is canonicalized from the validated MAC address (`/org/bluez/hci0/dev_XX_XX_XX_XX_XX_XX`). Any `Agent1` method whose `device` object path differs from `ctx.device_path` is rejected immediately with `org.bluez.Error.Rejected` without disturbing an active prompt for the selected peer.
3. **Single-operation lock & zero idle process:** `flip-bt-pair` acquires `/run/lock/flip-bt-operation.lock` (`LOCK_EX | LOCK_NB`), runs only for the duration of one `Pair` attempt, restores `Adapter1.Pairable` and `PairableTimeout` if it enabled them temporarily (`30 s` ceiling), unregisters its agent, scrubs stack/context buffers via `bt_scrub`, and exits. No daemon or background process remains when idle.

## 3. Private Bounded GUI IPC (`bt_pair_proto.h`)

- **Transport:** Anonymous `AF_UNIX` `SOCK_SEQPACKET` `socketpair()` created in `flip-ui` (`apps.c:bt_pair_open_transport`) and inherited across `fork()`/`execvp()` via `FLIP_BT_PAIR_FD` (with `SO_PEERCRED` same-UID verification and `0700`/`0600` check when `--ui-sock` is used in host tests). No filesystem socket is exposed in production, and child `stdin`/`stdout`/`stderr` are bound to `/dev/null`.
- **Framing:** Fixed `256`-byte `struct bt_pair_msg` (`magic = 0x42545031 "BTP1"`, `version = 1`), read with `recv(..., MSG_DONTWAIT | MSG_TRUNC)`. Any datagram with `n != 256` or failing `bt_msg_validate()` (NUL termination, MAC syntax, enum bounds, printable UTF-8/secret rules) is discarded and scrubbed immediately.
- **Operation & request correlation:**
  - Every pairing run gets a monotonic 64-bit `op_id` (`BT_MSG_START`).
  - Every prompt gets a per-operation `req_id` (`BT_MSG_PROMPT` / `BT_MSG_PROMPT_CANCEL`).
  - Every explicit local user action (`BT_ACTION_ACCEPT`, `BT_ACTION_SUBMIT_PASSKEY`, `BT_ACTION_SUBMIT_PIN`, `BT_ACTION_REJECT`, `BT_ACTION_CANCEL_OP`) carries `(op_id, req_id, action_seq, address)` and receives an explicit `BT_MSG_ACK` (`BT_ACK_APPLIED`, `BT_ACK_STALE`, or `BT_ACK_INVALID`) with the matching `(op_id, req_id, action_seq)`.
  - Wrong-`op_id`, wrong-`address`, and stale-`req_id` messages are discarded on both sides without forwarding stale credentials or approvals to BlueZ.

## 4. Shared Keypad UI, Interruptions, Secret Hygiene, and Typed Results

- **Shared UI components (`build/gui/ui_components.c`, `build/gui/shell.c`):**
  - `BT_PROMPT_AUTHORIZE_PAIRING`: existing shared `page_confirm("Pair with device?", peer_name, "Pair", ...)` (`Pair` / `Cancel`).
  - `BT_PROMPT_CONFIRM_PASSKEY` & `BT_PROMPT_DISPLAY_PASSKEY` / `BT_PROMPT_DISPLAY_PIN`: new shared `page_code_dialog(title, subtitle, code, progress_max, &bar)` + `page_progress_set()` (`Pair with device?` with `Pair` / `Cancel`, or `Pairing code` with `Cancel` and optional `0..6` progress bar; zero instructional prose).
  - `BT_PROMPT_ENTER_PASSKEY` & `BT_PROMPT_ENTER_PIN`: new shared `page_code_input(p, placeholder, max_len, numeric_only)` built on `page_input(..., password=true)` with `LV_OBJ_FLAG_USER_1` so entry starts in `123` digit mode (`#` is locked on 6-digit passkeys and cycles `123 <-> abc` on alphanumeric legacy PINs; `Pair` center softkey appears only when length/character constraints are satisfied; right softkey switches `Cancel` <-> `Erase` via `shell.c`).
- **Secret non-exposure:**
  - `flip-bt-pair` never logs or prints PINs/passkeys on `stdout`, `stderr`, `--print-props`, or `--report-fd`, and wipes transient buffers with `bt_scrub()`.
  - Because `page_code_input` sets `password = true`, `state_dump.c:130` emits `"secret":true` and omits field text and length even when `FLIPUI_STATE_DUMP` text mode is active in host tests.
- **Cancellation paths:**
  - `Cancel` right softkey on empty prompt -> `BT_ACTION_REJECT` (`org.bluez.Error.Rejected` or `Device1.CancelPairing()`).
  - `Back` (`K_BACK`) -> pops prompt / cancels busy state -> `BT_ACTION_CANCEL_OP` (`BT_CANCEL_BACK` -> `org.bluez.Error.Canceled` + `Device1.CancelPairing()`), stays on `Bluetooth`.
  - `End` (`K_POWER`) -> `shell_returning_home()` -> `BT_CANCEL_END`, cancels pairing and returns to Home.
  - Incoming call (`apps.c:update_call`) -> `bt_pair_interrupt(BT_CANCEL_INCOMING_CALL)` before `show_call()` pushes the call screen; if a prompt was covered underneath another modal, `pc->dismissed = true` pops it cleanly in `bt_prompt_shown` when revealed.
  - Lid shut (`apps.c:apps_lid_changed(true)`) -> `bt_pair_interrupt(BT_CANCEL_LID_CLOSED)`, dismisses the pairing prompt and cancels pairing over `Bluetooth`.
  - Daemon restart (`NameOwnerChanged` on `org.bluez` or EOF on D-Bus socket) -> dismisses prompt, reports `available:b=false`, `outcome:s=unavailable`, `cancel_reason:s=daemon_restart`.
- **Typed result properties (not command exit status):**
  - Both binary `BT_MSG_RESULT` and `--print-props` / `--report-fd` expose typed properties re-read from `org.bluez.Device1` (`GetAll`) after `Pair()` settles:
    `op_id:t`, `address:s`, `available:b`, `paired:b`, `bonded:b`, `connected:b`, `trusted:b`, `outcome:s`, `cancel_reason:s`, `bluez_error:s`.
  - `"Paired"` / `"Connected"` is reported **only** when typed `bonded:b=true` (and `"Paired, trust unavailable"` if `Trusted=true` could not be persisted). `Paired=true` with `Bonded=false` reports `outcome:s=not_saved` (`"Pairing not saved"`).

## 5. A Peer BlueZ Has Dropped

- **BlueZ:** an unpaired `Device1` is temporary. `bluetoothd` removes it (`InterfacesRemoved`) `TemporaryTimeout`
  seconds (main.conf default 30) after it was last seen, i.e. about 30 s after discovery stops, unless it is
  connected. `Device1.Pair()` on the removed path cannot reach the peer.
- **Stock (TctSettings, AOSP SettingsLib):** found devices stay in the list and pairable while the page is open
  (`CachedBluetoothDevice`, `createBond()` pages any address). `BluetoothPairingDetail.onDevicePreferenceClick`
  stops scanning before pairing; `onDeviceBondStateChanged(BOND_NONE)` for the selected device calls
  `enableScanning()` (clears unbonded devices, scans again). `BluetoothEventManager$BondStateChangedHandler`
  `showUnbondMessage`: reason 1 -> `bluetooth_pairing_pin_error_message`, 2 -> `..._rejected_error_message`,
  3 (cancelled) -> nothing, 4 `UNBOND_REASON_REMOTE_DEVICE_DOWN` -> `bluetooth_pairing_device_down_error_message`
  = "Can't communicate with %1$s.", 5..8 -> "Couldn't pair with %1$s.".
- **flip-bt-pair:** a match on `ObjectManager.InterfacesAdded` (`sender='org.bluez'`, `path='/'`,
  `arg0path=<device path>`) is added with the `NameOwnerChanged` match. When `GetAll(Device1)` says the object is
  absent: `Adapter1.SetDiscoveryFilter({Transport: "auto", Pattern: <address>})` (best effort; `Pattern` is a
  prefix of address or name, so only that peer is created), `StartDiscovery`, then the same poll loop as pairing
  waits for `InterfacesAdded` with `Device1` for exactly that path from the verified owner, at most
  `FLIP_BT_DISCOVERY_TIMEOUT_MS` (12000; stock's inquiry is about 12 s), ending early on GUI cancel, GUI socket
  loss, SIGINT/SIGTERM/SIGHUP or daemon loss. `StopDiscovery` is always sent (also on timeout and cancel); if the
  helper is killed, BlueZ's discovery disconnect watch stops it. Discovery runs before `RegisterAgent` and the
  `Pairable` window, so a peer that never comes back leaves no agent and no adapter change.
- **Vanish at the page:** if `Pair()` fails before any prompt and the object is gone afterwards (TemporaryTimeout
  hit between the look and the connection), the peer is looked for once more and `Pair()` repeated on the same
  connection and agent. Search plus pairing share one bound: 12 s + 65 s (`flip-bt-peers` waits 80 s).
- **Outcome `unreachable` (11):** the peer did not come back in time, or `Pair()` failed with
  `org.bluez.Error.ConnectionAttemptFailed` (`MGMT_STATUS_CONNECT_FAILED`, "Page Timeout"; Android's
  `REMOTE_DEVICE_DOWN`). The GUI shows stock's sentence without the name, as for the other outcomes:
  "Can't communicate with device".
- **GUI:** after an unbonded end the Bluetooth list scans again (stock `enableScanning`), except after a local
  interruption (Back, End, call, lid), when stock's page has stopped scanning; there the list is read again.
