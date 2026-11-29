# Log growth, log privacy and network exposure

Read from `build/configure-rootfs.sh`, the init scripts and the daemons' sources. No logrotate, cron or syslog daemon
is installed, so every log is bounded by its own writer.

## Logs

| Log | Writer | Bound (host-tested: tools/acceptance/log-bounds) |
|---|---|---|
| `/var/log/android-shim.log` (+`.1`) | android-shim's collector: vendor logs (warnings and errors) and the stdout/stderr of every resident service (`flip-modemd`, the IMS supervisor and vendor IMS daemons, `bluetoothd`, the chip helper, boot radio starts) | 2 x 2 MiB, 0600, rotated by its owner; a staging file left by a power cut is swept at start |
| `/var/log/flip-radio-shutdown.log` (+`.1`) | init script, once per shutdown | rewritten each shutdown, the previous kept as `.1` |
| `/var/log/flip-radio-restore.log` (+`.1`) | flip-radio-restore, once per run | rewritten each run |
| `/var/log/flip-flight.log`, `flip-bt-chip.log` (before exec only) | one-shot runs | `bounded_log` (bounded-log.sh) rotates before appending |
| `/state/logs/deadman.log`, `battery.log` | flip-deadman (development mode) | `bounded_log`, 128 KiB + `.1` each |
| `/run/flip-modem.events` (+`.1`, tmpfs) | flip-rild, flip-modemd, the message store | 256 KiB + `.1`, rotated under a shared lock (flip-journal.h / flip_journal.py); readers finish the retired journal; 0600; a failed write never costs the next record (its prefix is ended as a damaged line readers drop); SMS PDUs are never journaled |
| `<socket>.calls` | flip-rild | one snapshot, 0600 (it names the callers) |

A full `/var` also blocks SMS storage; the modem memory-status path handles that
([storage recovery](../messages/sms-memory-recovery.md)).

## Log privacy

- Vendor daemon output goes through android-shim's log with a priority threshold (`vendor_log_level = 5`: warnings
  and errors only) into a 0600 file. The stock RIL prints dialled numbers, emergency routing and SIM data at debug and
  info priority (for example `isTesting=..., number=%s` in `RtcCallController::onHandleRequest`), so they are dropped
  at the default level. Lowering `flip.debug.log_level` is restricted to trusted callers.
- flip-rild's own events carry no numbers, message text or identities (an emergency dial is logged as
  `+FLIPCALL: emergency dial`; alert pages are stored, not logged).
- flip-carrier publishes a SHA-256 fingerprint instead of the IMSI or ICCID; runtime carrier files are private.
- flip-radio-restore runs with `umask 077`.
- Emergency calls are left out of the call log unless the carrier allows them
  (`allow_emergency_numbers_in_call_log_bool`, as stock's CallLogManager).
- Location daemons (mnld, agpsd) log positions at low priorities; the default threshold drops them.

Not checkable offline: what the vendor daemons print at warning level and above. The check on the phone is a read of
a day's `android-shim.log` for anything that looks like the subscriber's number or the IMS identity (IMPU).

## Network exposure

- **SSH.** Root logs in with a key only, over USB only: the Match is `Address 172.16.42.0/24 LocalAddress
  172.16.42.1`, so a spoofed USB source address arriving over Wi-Fi does not qualify (matching the source alone would
  let a Wi-Fi gateway in if `usb0` were absent and 172.16.42.0/24 unrouted). The root password is locked and password
  login is off everywhere (`build/provision-rootfs-access.py`). `FLIP_NO_REMOTE_ACCESS=1` builds an image without SSH.
- A deploy does not re-provision access and the drift audit does not read /etc/ssh, so
  `tools/acceptance/regress/checks/42-access.silent` asks sshd for its effective policy (USB, another network, a
  spoofed USB source) and checks that root's password is locked. `tools/platform/ssh-access/provision-phone.sh` brings
  an older phone to the build's policy with the build's own code; a guard on the phone restores the old files unless a
  new key login confirms.
- The USB ACM serial console requires physical or USB-host access (an untrusted charger with data lines counts as
  such a host). See [SECURITY.md](../SECURITY.md) and [firewall.md](firewall.md).
