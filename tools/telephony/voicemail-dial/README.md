# Voicemail number for "hold 1"

Held-1 lookup is deployed. `flip-voicemail-number` reads the active SIM on demand using the native read-only
adapter and a private, SIM-bound carrier bundle. It checks the SIM session before returning a number and applies
the stock own-number replacement when the card provides that record. The handset resolved its live SIM without
placing a call. Stock trace: [TRACE.md](TRACE.md).

## Files
- `voicemail_number.py`: the decision as pure functions, no I/O:
  `sim_mailbox()` (EF_MBI -> EF_MBDN, else the CPHS mailbox), `decode_adn()` (SIM record format),
  `resolve()` (SIM, user number for this SIM, carrier config with roaming and IMS, own number),
  `dial_string()` (the carrier's dial-string replacement, for every dialled string).
- `test_voicemail_number.py`: 25 tests, synthetic numbers only (555-01xx, test IMSI 00101...).
  Mutation pass, 2026-11-17: 15 deliberate breakages, 15 caught (the user number applied only when the SIM is empty;
  IMSI check dropped; roaming ignoring IMS; roaming applied at home; carrier overriding the SIM; own number without
  its flag; MDN prefix kept for '+' numbers; prefix instead of exact match; 3-character rule dropped; Java split
  emulation dropped; MBI 0xFF valid; CPHS bits; extension record truncated; international TON ignored; BCD D/E).
  Run: `python3 -I -B tools/telephony/voicemail-dial/test_voicemail_number.py` (also found by `tools/test-all.sh`).

## Original design and remaining integration

### Published file, per SIM: `/run/flip/voicemail-number`
Written by the carrier runtime (`carrier_runtime.write()`, beside `carrier-config.json` and `dial-policy`), atomic,
mode 0600, on every SIM change, carrier-config change, roaming change, IMS registration change and user change:

    number=<0-40 of 0-9 + * # , ; N>      (empty when none)
    source=sim|user|carrier|carrier-roaming|carrier-roaming-ims-unregistered|own-number|own-number-national|none

Strict reader (like `tools/ux/mmi/dial_policy.c`): exactly these two lines, known source, allowed characters,
otherwise treated as `none`. The file holds the number the person will dial, nothing else: no IMSI, no
voicemail-waiting state (TRACE section 6).

### The user's own number for this SIM
Settings > Call > Voicemail number (stock offers it: `editable_voicemail_number_setting_bool` defaults to true).
Stored in `/var/lib/flip/voicemail-user` (0600, atomic): the number and a SHA-256 of the IMSI it was saved with,
so that a different SIM ignores it (stock compares the IMSI, TRACE 2.2), without keeping the IMSI itself on disk.
Saving an empty number for the same SIM means "none", as in stock.

### The screen
- Hold 1 on Home or in the dialler with nothing typed (or only "1"), and Call with exactly "1" typed: read the file;
  a number -> dial it through the normal dial path (the replacement below applies there).
- No number: stock shows "To set up voicemail, go to Menu > Settings." Our UI rule forbids instructional text
  on screen, so instead: a short notice "Voicemail number not set" with the left key opening the Voicemail number
  setting directly (shared confirmation component). Airplane mode on: stock's case; ours is the existing
  airplane-mode notice for any call. Stock's wording would be a separate decision.

### Dial-string replacement belongs to every call, not to voicemail
Stock applies `dial_string_replace_string_array` to every dialled string (Verizon/Xfinity `*86` -> own number,
`*611` -> care line). So it goes into the one dial path for all calls (the adapter's dial, or the dial policy the
carrier runtime already publishes), not into hold-1. It needs the own number (EF_MSISDN, below).

## 3. What the adapter needs (read-only)
The native RIL adapter exposes GET RESPONSE (`0xC0`), READ BINARY (`0xB0`) and READ RECORD (`0xB2`) for the
whitelisted voicemail files with the active application's AID:

| File | Id | Path (USIM / 2G SIM) | Records |
|---|---|---|---|
| EF_MBI | 6FC9 | 3F007FFF | 1 (only if the service table offers MBDN) |
| EF_MBDN | 6FC7 | 3F007FFF / 3F007F20 | the index from EF_MBI |
| EF_CPHS_INFO | 6F16 | 3F007F20 / 3F007F20 (MediaTek override, TRACE 3.5) | transparent, 2+ bytes |
| CPHS mailbox | 6F17 | 3F007F20 / 3F007F20 (MediaTek override, TRACE 3.5) | 1 |
| EF_MSISDN | 6F40 | 3F007FFF | 1 (own number, for `MDN` and own-number carriers) |
| EF_UST | 6F38 | 3F007FFF | transparent (MBDN service bit) |

Published raw to the carrier runtime (root-only), never logged: the records contain the subscriber's numbers.

## Not covered
- Extension records (EF_EXT6/EXT1, numbers longer than 20 digits): `decode_adn` returns "" rather than a truncated
  number; such a mailbox shows as "not set". Stock follows them.
- The national-format own number (TCL key): needs libphonenumber; no carrier in the stock data sets it; `resolve`
  reports `unsupported-national-own-number` instead of guessing.
- '+' placement for international numbers starting with `*` or `#`.
- Not traced: the launcher's path for a held hardware 1 on the idle screen; MediaTek's MBDN-done handler (TRACE 3).
- Roaming and IMS-registration state as inputs: the adapter knows both; how they reach the carrier runtime is
  an integration choice (the dial policy already republishes on change).

The voicemail-number setting and ordinary call dial-string replacement remain open.
