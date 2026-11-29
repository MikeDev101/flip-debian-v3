# Dial-string classifier (service codes, USSD, calls) — library, not yet used by the dialer

`mmi.h` / `mmi.c`: what a dialled string is, as the stock dialer decides it. Read from this phone's own
`telephony-common` (`GsmMmiCode.newFromDialString`, `isShortCode`, `isShortCodeUSSD`, `isTemporaryModeCLIR`,
`isFacToDial`, `processCode`) and `mediatek-telephony-common` (`MtkGsmMmiCode`: codes 76, 77, 300, and a
pre-check that changes no result). No operator's code list is built in.

| Result | Examples | What the dialer does with it |
|---|---|---|
| `MMI_CALL` | `5550100`, `911`, `*67`, `12`, a carrier two-digit number, a feature access code | dial `text` |
| `MMI_CALL_CLIR` | `#31#5550100` (hide), `*31#5550100` (show) | dial `text` with that caller-ID choice for this call |
| `MMI_SERVICE` | `*#21#`, `**21*number#`, `*43#`, `**04*old*new*new#` | supplementary-service request: `action`, `service`, fields `a`..`d` ([H](../../../docs/telephony/H-supplementary-services.md)) |
| `MMI_USSD` | `*123#`, `#646#`, `*400#digits#`, `5`, `22` | send `text` to the network (`AT+FLIPUSSD=`, [callcontrol](../../telephony/callcontrol/README.md)) |

Stock quirks kept on purpose: a code the tables do not know is sent **without** what follows its `#`
(`*123#456` sends `*123#`); a one- or two-character string is a network code, except `1x` outside a call, an
emergency number and the carrier's two-digit numbers; with more than four `*` fields the string is not a
service code and goes to the network whole.

Not decided here (callers must do these first, as stock does): local codes handled by the dialer itself before
anything is sent (`*#06#` shows the device identity in stock; here it would come back as `MMI_USSD`);
in-call key sequences (0, 1, 1x, 2, 2x, 3, 4 followed by Send: hold, swap, conference); long-press digits (speed
dial, voicemail); which service requests the radio adapter can carry out.

## What the stock dialer handles itself, before any of the above (read from GcsDialer, 2026-11-17)

`com.android.dialer.app.SpecialCharSequenceMgr.handleChars`, checked on every keystroke in this order
(names and literals only; read-only trace of `/system/priv-app/GcsDialer`):

| Typed | Stock action | For us |
|---|---|---|
| `*#06#` | device identity screen (IMEI, software version number) | wanted: a carrier may ask a user for it |
| `*#07#` | regulatory information: TctSettings' E-Label on this phone | built: opens the E-Label as typed (docs/ui/regulatory.md) |
| `**04…#`, `**05…#` (PIN/PUK change and unblock) | handed to Telecom as soon as the final `#` is typed | `MMI_SERVICE` PIN/PUK from the classifier; needs the SIM PIN adapter patch |
| 1 to 3 digits then `#` (2 to 4 characters), not on the lock screen | loads the SIM phone-book entry with that number into the dial field | decide: without it `5#` goes to the network as a code, as the classifier says |
| `*#*#<digits>#*#*` | "secret code" broadcast to whichever app registered it | none registered on our system: ignore or treat as not supported |
| `*#0000#` | PRL version (CDMA) | not applicable |
| `##782#`, `*#2886#`, `*#2887#*`, `*#2467#*`, `*#66746#*`, `##66266#`, `*#731#*`, `*#886#*`, `*#467#*`, `*#*#8281234#*#*`, `###2324#`, `#83782887#` `#83865625#` `#835625#` | manufacturer service screens: Wi-Fi firmware/NV display, factory test mode, robustness test, warranty time, hide-MMS and hide-IMS-APN switches, OMA-DM, hotspot check, visual voicemail switch, storage wear, diagnostics lock, SIM-lock status | not to be copied as they are; the SIM-lock status one is worth an equivalent (see audit G1) |

So the order for our dialer is: these local codes (the few we keep), then `mmi_classify`.

Tests: `test_mmi.c` (38 checks: every kind, the lists, limits and refusals) and `test_mmi_regex.py`, a
differential test of the hand-written matcher against the stock regular expression itself over every string
of `*#12+` up to seven characters, every service code with 0-5 fields and tails, and 40 000 random strings
(groups compared, not only match / no match). Ten mutations fail them. `tools/test-all.sh mmi`.

# Per-SIM dial policy (`dial_policy.[ch]`) — host-tested only, not wired into the GUI

The classifier takes two per-carrier lists in its context. They are the stock carrier-configuration keys
`mmi_two_digit_number_pattern_string_array` and `feature_access_codes_string_array`, and this is how they
reach a native program without an interpreter or a JSON parser.

**Stock semantics (read from this phone's `GsmMmiCode`):** both are lists of exact strings compared with
`String.equals`; nothing in them is a pattern despite the first key's name.
- `isTwoDigitShortCode`: only a dialled string of at most two characters is compared, against each entry.
  A match makes it an ordinary number to dial instead of a short code sent to the network.
- `isFacToDial`: the two- or three-digit service code of a parsed code is compared against each entry.
  A match makes the whole string a number to dial instead of a supplementary-service request.
- Framework defaults: an empty list, and null for the feature codes.

**Every value shipped in the stock carrier files** (30 carrier files set the first key, 4 the second):

| Key | Value sets found |
|---|---|
| two-digit | `0 00 *0…*9 #0…#9` (22 entries; AT&T family) · `92 93 94 95 96` · `*2` · `#9` · `*1 *5 *9` · `*1 *5` |
| feature codes | `23 230` · `153 132 45` |

All entries are 1–2 characters of `0-9 * #` and 2–3 digits respectively; the longest lists have 22 and 3
entries.

**Publication** (`carrier_runtime.dial_policy`, written by `carrier_runtime.write` next to `signal.conf`, once
per SIM): `/run/flip/dial-policy`, private (0600), replaced atomically, format in `dial_policy.h`. Entries
that can never equal what stock compares them with (wrong length, characters that cannot be dialled) and
repeats are left out, which changes nothing. Limits 32 and 16 entries, 256 bytes.

| Situation | File |
|---|---|
| carrier with lists | the lists |
| carrier without, or the carrier bundle cannot be resolved (stock defaults apply) | an explicit empty policy |
| the lists are not lists of strings, exceed the limits, or the file cannot be written | **removed** |
| the whole runtime module fails (`flip-carrier runtime_settings` fallback) | **removed** |

A removed file means "not known", never "no exceptions", and never the previous SIM's rules. None of these
cases raises: carrier setup continues.

**Reader** (`dial_policy_load(path, &policy)`): 0 with both NULL-terminated lists pointing into the caller's
struct (assign them to `mmi_context.two_digit_numbers` / `.feature_access_codes`); −1 with both lists empty
for a missing file, a symbolic link, anything that is not a regular file, a wrong size, a NUL or any byte
outside the format, a count that does not match, more entries than the lists hold, or anything after `end`.
No allocation, no partial policy.

What the caller must decide for −1 (not decided here): the dialer cannot know whether a two-character string
is this carrier's ordinary number. Not in the policy, by design: emergency numbers (asked from the radio
backend before any of this) and any list of carrier codes.

Tests: `test_dial_policy.c` (103 checks, with the classifier, under the sanitizers; `tools/test-all.sh`
suite `dial-policy`), `test_dial_policy_publish.py` (every shipped value through the real publisher and the
real reader, defaults, limits agreeing on both sides), `tests/test_carrier_runtime.py` (3 new: format and
omissions, per-SIM publication and swap, unpublishable policy removed without blocking; the fallback test now
also checks the removal). 24 deliberate breakages: 21 caught; two are not distinguishable (the regular-file
requirement and the size comparison: what they refuse is refused by the read or the parser anyway) and one
exposed a redundant loop bound that was removed. Strict ARM object build to scratch.
Not covered: the GUI wiring, a real SIM swap on the phone, the ordering between publication and the first
dial after boot.
