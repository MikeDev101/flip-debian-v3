# Automatic operator pack

When the SIM's operator needs a different stock operator pack (the modem's SBP and the pack's properties), the phone
selects it, publishes it durably, and resets the modem once through stock's own recovery path. Existing service is
never warm-restarted and the phone is never rebooted for it.

## Selection

The APN selector resolves the canonical five- or six-digit operator (EF_AD and the stock fallback) and gives a SIM
fingerprint; the pack logic reuses that result rather than reading raw IMSI digits a second time.
`flip-carrier-pack select` picks the pack from the shipped stock data (never another carrier's pack). All six shipped
packs define the same 15 property keys, so selecting another pack also clears the previous pack's values; the
coordinator validates the complete 17-key pack. The selector must produce no diagnostics: missing data fails, it never
quietly chooses open market. Unrelated UTF-8 operator-name properties are ignored.

## The transaction (`carrier_pack.Coordinator.prepare`)

Under a bounded private lock, with the expected backend owner:
1. Validate the live SBP and the current backend.
2. Write the one-time factory backup before CXP changes.
3. Publish the pack: a prepared marker first (so a crash after the last acknowledged value still requires a fresh
   backend), then the changed properties through the acknowledged broker (never appended to android-props directly).
4. Replace `CXP_SBP` only when different, keeping uid, gid and mode, ASCII digits without a newline.
5. If a new modem boot is needed, record one reset intent per SIM and profile in /run before requesting it (at most 3
   per boot; accepted, failed and ambiguous outcomes never produce another reset for the same profile; an explicit busy
   refusal does not consume an attempt), then request `reconfigure` from the native service owner and return at once
   without holding the restore lock.
6. The fresh backend's restore verifies the SBP and runtime properties before recording the profile applied and
   removing the marker.

State is private and bounded in `/run/flip/carrier-pack.json`. Verifying the same profile writes and resets nothing.
An unconfirmed publication stops that invocation as a terminal error, distinct from an unchanged failure; neither
causes a blind reset or retry. No RF calibration, other NVRAM or subscriber identity is logged or changed. RF and
emergency availability are never gated on reading a SIM.

**Units without `CXP_SBP`.** The stock factory state has no `CXP_SBP` (a 4058G UPCI nvdata dump; a 4058W reported the
same); the stock RIL creates it on the first pack switch as radio:radio 0644, digits only
([A-registration-sbp.md](A-registration-sbp.md)). A missing file means "no override": if the live SBP already matches
the pack nothing is written; otherwise the backup records the absence (`/etc/flip/CXP_SBP.orig` = `absent`; rollback
deletes CXP_SBP) and the file is created atomically with the stock owner and mode before the single reset. A present
but empty or corrupt file, or a damaged backup, is a terminal error. Host-tested only: no unit without the file has been
tried.

## The reset: `reconfigure`

`android-shim --service reconfigure vendor.ril-daemon-mtk` answers 0 for an accepted request, 3 for busy or unknown
state, 1 for other errors. Only this backend may be reconfigured. A complete regular, unlinked call snapshot must name
the currently owned pid and contain only idle; the owner also checks process birth, shutdown, recovery and the reset
bounds, and refuses a second request while one is pending. TERM has a 3 s KILL backstop. The exit takes the
muxreport/ready-trigger path ([radio-recovery.md](radio-recovery.md)) and enables the per-backend restore. Normal stop
or shutdown cancels it. The snapshot check is local, not an atomic reservation against a new incoming call.

## Startup and deferred restore

`flip-carrier auto` captures the backend owner before reading the SIM records and calls the coordinator before the APN
commands. Exit 75 means a call or reset is pending; exit 78 a terminal pack or publication failure. `flip-radio-restore`
releases its lock at once for either, keeping its retries for ordinary APN failures only, and hands pending work to the
adapter's event loop with a local `AT+FLIPRESTORE`.

The adapter owns one restore child. A busy result waits for the next idle-call transition (an idle transition racing
with completion is not lost); unrelated socket or device events cannot restart a deferred child; there is no timer or
idle polling; shutdown and active calls inhibit it. A fresh backend's restore hook enters the same path.

During the bootstrap order (`flip-modem`), the bootstrap frontend writes no call snapshot and may not own a reset, so
the pack transaction is not run there: the step waits, bounded, for readable SIM records (`flip-carrier domain`) and
runs the shared restore for the native backend once it starts, as the stock-first order does. Exit 75 there is logged as
pending, not fatal.

## Kernel IPv6 policy

The stock `vendor.img:/etc/init/netdagent.rc` sets `/proc/sys/net/optr=12` for both `OP12` and `OP17`. The MediaTek
kernel treats the integer as a feature selector: `net/ipv6/addrconf.c` and `net/ipv6/ndisc.c` use 12 for parts of IPv6
address configuration and router solicitation, so another operator number must not be copied in. The value is applied
from the effective pack after `flip-android` loads persisted properties, and again by the coordinator after publication
and read-back, before APN programming or a requested reset. A different pack restores `0`. An unchanged value is
skipped, each write verified; kernels without the control skip it; an access failure is logged and configuration
continues. The silent regression checks the kernel value against the effective operator property.

## Tests

`tests/test_carrier_pack_lifecycle.py` and the coordinator tests use the real stock selector and native atomic writer:
every pack, fallback, no-op, calls and ownership, unrelated UTF-8 values, crashes between property and intent,
publication uncertainty, reset refusal, per-boot bounds, the handset's extended `+ESBP: sbp,sbp,capabilities,features`
answer. The native owner tests cover missing, partial, stale, linked, FIFO and active snapshots, the control client's
exit codes, a stuck backend, exactly one reset, and no restart until ready. Deliberate mutations of the transaction,
the owner's guard and the deferred event are caught. The install test runs the real overlay copy in a private root and
rejects a live switcher call or a hard-coded SIM in install or deploy steps.

## Verified on the phone

- Current SIM, no change needed: all 17 values and CXP matched; the first run wrote only its private runtime state
  (0600), the second nothing; pack, CXP, properties and backend owner unchanged (337 ms for both).
- `reconfigure` while idle: LTE and IMS back in 23 to 28 s without a phone reboot; the fresh backend's restore
  completes; SMS ready, 6 emergency numbers and alert channels pass the read-only checker.
- `reconfigure` during a call: refused as busy, the RIL unchanged; accepted after hang-up.
- Recovery of an interrupted publication: a prepared marker for the already-applied profile and an incomplete restore
  cache ran the whole path (one intent, stock reset, fresh-backend verification, marker removed, LTE and IMS back in
  24 s, same boot); later calls write nothing and keep exactly one attempt.
- The kernel's `optr` went from 0 to 12 on the OP12 line during a same-SIM restore, with pack, modem process and LTE
  intact.

Not proven: latching a different SBP, another carrier's SIM, a unit without `CXP_SBP`. The real SIM is never put on a
deliberately wrong SBP to imitate that test.
