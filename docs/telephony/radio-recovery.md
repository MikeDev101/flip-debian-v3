# Modem recovery

The modem, CMUX and the RIL recover from crashes, resets and hangs without a phone reboot, using stock's own recovery
path (`muxreport`, `ccci_mdinit`'s handshake and the ready trigger) driven by android-shim's native init.

## Native init controls

`android-shim --init-services` implements fixed start/stop/restart controls for the stock filesystem helper
(ccci_fsd), RPC helper, modem initializer (ccci_mdinit), CMUX (gsm0710muxd), RIL and muxreport services:
- Property values cannot select executable paths or shell commands; controls require a kernel-reported
  root/system/radio peer uid. Unsupported service starts fail; absent optional loggers acknowledge "stopped" without
  starting anything. Control properties are commands, not last-value entries in the property file.
- The owner forks the original helpers, tracks child exit with signalfd and waitpid, publishes real `init.svc.*`
  states, bounds TERM/KILL stops, and applies capped crash backoff to CMUX and the RIL (up to 60 s); the CCCI helpers
  keep stock's oneshot behaviour. Stop and restart are asynchronous so they never block the property endpoint. Pid
  birth times protect stops against pid reuse. No extra resident process: measured 392 to 400 KiB PSS.
- Stock ccci_mdinit stops the upper services with `ctl.stop` (vendor.gsm0710muxd, emdlogger1) and waits for their
  `init.svc.*=stopped`, then restarts ccci_fsd with `ctl.start=vendor.ccci_fsd`; the owner executes both, which a
  modem reset needs to complete (without them the modem stops at boot stages 1/3).
- Modem reset/stop properties invalidate the status and call snapshots at once (the Home screen shows No service
  during the fault, never a stale LTE); the call-event reconciler re-reads under its lock before updating call history
  and audio. The stock muxreport property trigger starts the real firmware oneshot.
- `flip-modem` starts CCCI and CMUX through these controls; `flip-stock-radio` starts the RIL through the same owner
  (its `_run` mode supplies the Bionic environment, then execs the vendor process). During shutdown a marker blocks new
  radio starts and the typed shutdown hook still runs ([radio-shutdown.md](radio-shutdown.md)).

## Stock ready trigger and replay

ccci_mdinit sets `vendor.ril.mtk=1` to start the RIL once the modem is ready (mapped from the phone's own mtkrild.rc);
the trigger is honoured only after the initial bootstrap has handed off its PTYs, so two frontends never compete.

A restarted RIL alone searches without registering: the SIM's APN/IA table, the carrier-derived IMS settings, stock
data preferences and SMS indication settings must be applied again. `flip-radio-restore` does that automatically once
a fresh backend's control socket is ready: a bounded one-shot with exclusive ownership, a matching backend-pid check
before each phase, private bounded logs and an atomic per-pid completion marker. It never sends a message or call or
cycles RF; failed or stale work cannot publish success.

## Stock crash recovery (traced from the firmware)

Disassembled from the phone's `/vendor/bin/muxreport`, `/vendor/bin/hw/mtkfusionrild`, `/vendor/bin/gsm0710muxd`,
`/vendor/bin/ccci_mdinit` and their rc files (addresses in the stock images).

**The radio daemon is never restarted onto a live modem.** `vendor.ril-daemon-mtk` is `oneshot` and `disabled`: init
does not respawn it. It is started only by `on property:vendor.ril.mtk=1`.

| Step | Who | What (stock) |
|---|---|---|
| 1 | `mtkfusionrild` fatal-signal handler (@0x1f6c; SIGILL, SIGABRT, SIGBUS, SIGFPE, SIGSEGV, SIGPIPE), once | `vendor.ril.mux.report.case=2`, `vendor.ril.muxreport=1` |
| 1' | `mtkfusionrild` main (@0x22c2): `vendor.ril.mux.start` reads `0` = "RILD is not started by muxd, TRM" | `vendor.ril.disable.eboot=1`, case `2`, `vendor.ril.muxreport=1`, `exit(0)` |
| 2 | init: `on property:vendor.ril.muxreport=1` | starts the oneshot `muxreport` |
| 3 | `muxreport` main (@0x5bb4): case from argv[1] or `vendor.ril.mux.report.case` | cases 1, 2, 5, 6 first check `vendor.ril.muxreport.run`: `1` = "TRM is still running", exit; else set it to `1` |
| 4 | `muxreport` (@0x58ac) | opens the MD1 control node chosen by `/sys/kernel/ccci/version` (`/dev/ccci_ioctl0`, or `/dev/ccci_uem_tx` for versions 1 and 4) `O_RDWR\|O_NONBLOCK` and issues one ioctl |
| 5 | kernel + `ccci_mdinit` | the modem resets; mdinit stops the upper services by `ctl.stop` and waits for `init.svc.*=stopped` |
| 6 | `gsm0710muxd` main (@0xef5a) on its restart | `vendor.ril.muxreport.run=0`, `vendor.ril.mux.ee.md1=0` |
| 7 | `gsm0710muxd` (@0xcd24) once CMUX serves | `vendor.ril.mux.start=1`, `vendor.ril.mtk=1`: init starts the radio daemon, listening before the SIM powers up |

`muxreport` cases (jump table @0x5d36): **1** `_IO('C',4)` force modem assert; **2** `_IO('C',0)` modem reset;
**3, 7** `_IO('C',10)` stop modem; **4, 8** `_IO('C',11)` start modem; **5** assert (MD2/MD5 only); **6** sets the
case property to `6`, then modem reset. The ioctl argument is a pointer to an int holding -1. The restarted RIL reads
the case in `enableSilentReboot` and sends `AT+EBOOT=1`, so the reset does not ask for the SIM PIN again
([R](R-sim-pin-abi.md)).

On a reset `ccci_mdinit` ("stop all up layer service", @0x126fe-0x127cc) issues `ctl.stop` for the radio daemon, CMUX
and the logger by the names it copied at start (@0x10852: `vendor.gsm0710muxd`, `vendor.ril-daemon-mtk`,
`emdlogger1`). Its strings ("start_service %s, current state:%s", "Current muxd: %s, rild:%s", "All up layer ready,
begin to reset", "modem boot ready and deamon begin to run!") fit mdinit starting CMUX itself once the modem is ready;
the flow is not traced.

### The native owner's recovery (`build/tools/android-init-services.h`)

A RIL respawned onto a powered SIM never sees the SIM's one-time signals (4 emergency numbers instead of 6, SMS-domain
requests parked, no alert channels: [P](P-ril-takeover-order.md)). So on an **unexpected** backend exit (not a
requested stop or restart, not shutdown):
1. If the modem is already down or resetting (a `reset`/`stop`/`exception` status property and no ready trigger since,
   or `/sys/kernel/ccci/boot` not showing `md1:4`): no reset; wait for the ready trigger.
2. Otherwise write `vendor.ril.mux.report.case=2` and start the stock `muxreport` oneshot (steps 3-4).
3. The backend starts **only** on `vendor.ril.mtk=1` (step 7); an explicit start request in between is held.
4. The wait for the ready trigger is bounded at 90 s; then the reset is given up for this crash, the stale
   `vendor.ril.muxreport.run` is cleared and the backend restarted plainly with the backoff. At most 3 resets in a row
   (5 s, then 10 s before the 2nd and 3rd); a backend up 5 minutes clears the count. Past the limit the state is
   `degraded`: plain restarts, modem left alone; once that RIL has been up 5 minutes and no call is up (checked every
   30 s), the modem is reset once through the same path so alert channels and the full emergency list come back.
5. A reset pending in its backoff is dropped at shutdown.

`flip.radio.recovery` shows the last step: `reset`, `waiting`, `backoff`, `ready`, `timeout`, `degraded`. No new
process, timer thread or polling: two integers and a deadline in the existing poll loop. `vendor.ril.disable.eboot`
(step 1') is not set: the crash case follows the signal-handler path (step 1), which does not set it.

An unexpected exit of `gsm0710muxd` is still handled as a warm restart: the owner stops the backend deliberately and
both respawn. Stock reaches a reset through the RIL ("Closed, trigger TRM"); doing the same needs one observed
mdinit/CMUX restart sequence on the phone first.

**`reconfigure`** (a native control) uses the same reset and ready path to apply a new carrier pack, guarded by the
current pid and birth time and a complete, owned idle-call snapshot, with a 3 s kill backstop. An active call, a
missing or stale snapshot, shutdown, an outstanding recovery or the reset bound refuse it (busy, 0x0040, exit 3).
`restart` is unchanged.

Host tests (`tests/test_init_services.py`; real processes, sockets and signals; the modem modelled by the status
property, the kernel boot file and the ready trigger): crash → one reset, held start, restart on ready with restore;
modem already resetting → no reset; a reset that never completes → timeout and plain restart; a crash loop → three
resets, then degraded, then one reset once healthy and idle; planned stop, restart and shutdown → no reset; shutdown
during backoff → dropped; the reconfigure guards. Single-rule mutations of the code fail the tests.

## Verified on the phone

`tools/radio-recovery-check.py` (host) requires explicit fault and cycle arguments and a valid idle, quiet, protected
starting state, and records numeric transitions. A pass needs a new frontend generation, a live IMS response and a
matching replay marker, never a cached LTE snapshot. Host tests: `tests/test_recovery_acceptance.py`.

| Fault | Cycles | LTE+IMS back | Phone reboot |
| --- | --- | --- | --- |
| CCCI modem reset | 5 | 21.4-26.2 s | none |
| CMUX SIGKILL | 5 | 21.6-36.2 s | none |
| RIL SIGKILL | 5 | 12.6-42.5 s | none |
| Idle RIL crash through muxreport | 1 | 24.1 s (SMS ready, 6 of 6 emergency numbers, alert channels) | none |
| RIL hung (SIGSTOP) for 90 s, then continued | 1 | 6 s after continuing, same RIL | none |
| Forced modem assert (`ccci-reset assert`, muxreport case 1) | 1 | 62.6 s, md1 4 → 5 → 1 → 2 → 4, ccci_fsd, CMUX and RIL replaced | none |
| `reconfigure` while idle | 1 | 21-24 s | none |
| `reconfigure` during a call | 1 | refused as busy; the RIL unchanged | none |
| RIL crash loop to `degraded` | 1 | modem reset by itself 5 min later: 6 of 6 emergency numbers, alerts applied, IMS | none |

Every cycle needed a new frontend, a matching replay marker and live IMS registration; the GUI, screen and safety
guards stayed up. The later RIL-kill timings include the growing crash backoff. After 15 faults: 102.8 MiB unavailable
RAM, both message and call databases passed `quick_check`, and a text sent afterwards was delivered.

**Hang.** Stock has no recovery for a hung RIL: `RIL.java` releases its wake lock after `DEFAULT_WAKE_LOCK_TIMEOUT_MS`
(60 s) and `RadioBugDetector` files an anomaly only after 10 such timeouts
(`radio_bug_wakelock_timeout_count_threshold`); nothing restarts rild. The check therefore requires the GUI up, no new
wake lock held 60 s into the hold (locks held before the stop are the baseline), and the radio ready again afterwards
without a reboot. The stop and continue are done by one detached process on the phone with its own timer, so a host
that dies cannot leave the RIL stopped. After a deliberate assert the silent regression reports the ccci_fsd exit as
INFO until the next boot.

Not covered: a fault during a call or a data session (beyond the reconfigure guard), a hang longer than 300 s, every
firmware exception, standby efficiency after recovery.

!Home during modem recovery

## Fault test procedure

Never during a call or an emergency session.
1. Registered with IMS up; `tools/flip run tools/telephony/boot-order/check-radio-start.sh -- './check-radio-start.sh
   --expect-emergency N'` passes (N is the SIM's own cold-boot count). `kill -9 $(pgrep -x flip-rild)`.
2. Expect `flip.radio.recovery=reset`, `muxreport` run once, `/sys/kernel/ccci/boot` leaving `md1:4` and returning; the
   backend started only after `vendor.ril.mtk=1`; then `ready`.
3. The same check passes again (same emergency count, `vendor.sms.md.ready=1`, alert channels); LTE and IMS back; no
   SIM PIN prompt; one registration; no phone reboot.
4. A modem reset from the other side (`ccci-reset reset`) with the backend alive: exactly one reset, `waiting`, then
   `ready`.
5. Stopping and restarting the backend through the owner, and powering off: no `flip.radio.recovery` change.
