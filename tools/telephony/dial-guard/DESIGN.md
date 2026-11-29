# Dial guard — design

Purpose: an unattended run (journey replays, random keys) on the real phone must never place a call to an
emergency service or to any number the tester did not list, and must not send texts or service codes outside
that list. Trace and citations: [THREATS.md](THREATS.md).

## Enforcement point

1. **`flip-rild`: in front of the vendor RIL's request entry.** `dial_guard_install()` copies the vendor function
   table and replaces only `request` with `dial_guard_vendor_request` (`build/tools/rild-dial-guard.h`), right
   after `ril` is set on both the phone and host branches and before the first request. Every request of every
   path, typed or raw, present or added later, crosses it; nothing else holds the vendor's `request` pointer.
   It sees the exact payload the modem would get, after all of the adapter's own parsing, so there is no gap
   between "what was checked" and "what was sent".
2. **`flip-modemd`: in `start_command`, before the line is written to the modem port.** It is the second owner
   of the same socket (bootstrap order, failed native start), with no RIL in between.

The UI and `flip-call` only report the refusal. A UI-side guard would miss scripts, the bootstrap frontend,
the SIM toolkit and anything added later, and would vanish with a UI restart.

## Policy file and lifecycle

`/etc/flip/dial-guard` (persistent: `/run` is lost on reboot and a reboot during a run must not disarm it;
`/etc/flip` exists on every build and nothing deletes it). Read **at every guarded request** (one `open()` that
fails with ENOENT when not armed): arming and disarming need no restart, and no adapter restart, crash, recovery,
UI restart or reboot can disarm, because nothing is remembered in memory. Disarm = the tester deletes the file.

```
flip-dial-guard 1
call +15550100123
sms +15550100123
end
```

Strict, like `tools/ux/mmi/dial_policy.c`: `O_NOFOLLOW|O_NONBLOCK`, regular file, owner root (uid 0) and not
group/other-writable, 1..1024 bytes, read in full, no NUL, LF line ends only, exact header, `call `/`sms ` +
`'+'? 7..20 digits`, no duplicates, at most 16 per kind, `end` as the last line (detects truncation). An empty
list is valid and refuses everything.

| File state | Meaning |
|---|---|
| absent (ENOENT only) | not armed: every request handed on unchanged |
| valid | armed: listed calls/texts pass, see below |
| anything else (unreadable, symlink, directory, FIFO, wrong owner/mode, too big, any grammar error, other `open` errors such as ENOTDIR/ELOOP) | armed and **no call, text or service code passes** |

## Decisions while armed

- **Calls**: only raw `ATD<number>;` (the form `flip-call` sends) or a `DIAL` request, where `<number>` is exactly
  `'+'? digits` and **byte-equal** to a `call` entry. No normalisation at all except the one trailing `;`:
  separators, pauses and post-dial digits (`,` `p` `w`), modifiers (`I G T P`), `L`/`>` dialling, `*`/`#`
  service strings, lower case, spaces, chaining are refused, never "judged on the dialled part". No equivalence
  between `+1…` and `1…` or national forms: each form the run will dial is listed explicitly. Exact equality
  is the narrowest rule and the only one that does not depend on carrier numbering plans.
- **Emergency**: request 151 is always refused. A listed number is still refused if any emergency source knows
  it: the universal set (112 911 000 08 110 118 119 999), the radio list (URC 1052), and the RIL property read at
  that moment even when a radio list exists, all as if no SIM were present (the widest set). Because entries
  need 7+ digits, no short code or known emergency number can ever be listed; the lookups cover the rest,
  including a SIM change during the run.
- **Texts** (request 25, and `AT+CMGS=` inline in `flip-modemd`): the destination is decoded from the SMS-SUBMIT
  TPDU (TP-MTI 01, type 0x91 or 0x81, BCD with F filler) and must equal an `sms` entry; a service-centre
  override, another message type or an alphanumeric address is refused.
- **Service codes (USSD, request 29)**: always refused. They can buy bundles or change the plan and the guard
  cannot tell which; journeys that need them run unarmed with a person present. Cancel (30) passes.
- **SIM toolkit**: request 71 passes only with 0 (decline), which is all the adapter sends today.
- **Raw AT** (request 60 and `flip-modemd`): besides the dial form, only `AT`, `ATA`, `ATH`, `ATE0Q0V1` and
  `AT+<NAME>` with `NAME` from a fixed list of what the system sends (status, registration, radio power, IMS/APN
  configuration, SIM record reads, call hold/hang-up) and parameters of digits `,` `-` outside quotes. Anything
  else, including every unknown vendor command, is refused.
- **Other request codes**: a fixed list of codes the adapter uses that cannot originate anything passes;
  **every other code is refused** (MTK IMS dial, conference/redial/SIP dial, OEM raw, other SMS sends, envelopes,
  forwarding...). A new request added to the adapter later is refused while armed until it is classified; a
  source test fails if a `ril->request` code in the adapter is not classified.
- **Calls already in progress**: not the guard's job; hang-up, hold, swap, DTMF and the call list keep working
  (also with an unusable policy), so a run can always end a call.

## What the client sees, and logging

A refused request never reaches the vendor library. Its client gets exactly `ERROR not allowed` (also for USSD,
where the adapter used to print `ERROR service code <n>`); `flip-call` turns that into the message
`Not allowed` (exit 1). The event stream gets `+FLIPGUARD: refused <reason> request=<code> total=<n>`
(`flip-modemd`: `+FLIPGUARD: refused <reason>`); never the number or the code text. Reasons: `invalid-policy`,
`emergency`, `not-listed`, `malformed`, `service-code`, `toolkit-call`, `raw-command`, `unknown-request`.

The dialler still shows its generic "Call failed" (`apps.c:132`): showing "Not allowed" there needs a GUI change
with captures (AGENTS.md), left to the UI owner; the refusal is visible in the event stream and in `flip-call`.

## Testing against the same adapters without the guard

The host tests compare every path with and without the guard ("a" and "b" in `guard_fixture.py`). "a" is the
**current** sources built with `-DFLIP_DIAL_GUARD_TEST_UNGUARDED`, which does exactly two things: `dial_guard_install()`
prepares the shim but does not put it in front of the vendor table (`rild-dial-guard.h`), and `flip-modemd` skips its
policy check (`start_command`). Everything else, including the adapters' own refusals (a client's `AT+CHLD`, the
call-identity checks of `rild-callctl.h`), is the same code on both sides, so a difference can only come from the
guard, and the comparison cannot rot when the adapters change.

- Production cannot get the switch: `dial_guard.h` stops the build with `#error` unless it is one of the adapters'
  host test builds (`FLIP_RILD_HOST_TEST` / `FLIP_MODEMD_HOST_TEST`), which no production build defines; a source
  test preprocesses both adapters with the switch alone and expects that error, and fails if any tracked file
  outside this directory, other than the three guard sources, names the switch (Markdown and stored diffs
  excepted: they build nothing), so no build script can pass it. The phone builds are
  byte-identical with and without this switch in the sources (checked when it was added).
- "a" is proven to be unguarded, not assumed: a policy that refuses everything changes nothing on side "a"
  (`ComparisonBuild` in the adapter test, `test_comparison_build_has_no_guard` in the frontend test).
- Rejected: a stored diff applied in reverse (the old fixture; it stopped applying as soon as the adapters
  changed, and every suite errored); an older revision from git history (differs from the current adapters by far
  more than the guard, e.g. call control by identity, so equal behaviour proves nothing); a policy path that
  never exists (the guard code would still run on both sides, so a defect in its "absent" path would be on both).

## Not chosen

- Guard in the UI or in `flip-call`: bypassed by scripts, `flip-modemd`, the toolkit, future paths.
- Policy under `/run`: disarms on reboot.
- Reading the policy once at start: a restart or a forgotten re-read would change the armed state.
- A deny-list of dangerous AT commands: unprovable against vendor commands; the safe list is closed.
