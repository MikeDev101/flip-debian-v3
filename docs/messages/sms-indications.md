# SMS indications and language tables

How incoming SMS indications and national language tables are handled, from stock's own rules:

- Type 0 silent pings take precedence over port/WAP and voicemail processing,
  including unsupported alphabets. They cannot create texts or clear voicemail.
- Non-WAP port-addressed data and discard-type voicemail indications create no
  inbox row or notification. All raw PDUs remain durable.
- The SMS voicemail count persists atomically in a 0600 file, with file and directory
  fsync; unknown is -1, none is 0. The waiting icon and its notification are described in
  [I-voicemail-mwi.md](../telephony/I-voicemail-mwi.md).
- Received GSM7 texts use all 13 national-language tables from the phone's stock
  `GsmAlphabet`. Regenerating from extracted smali matches the installed data
  byte-for-byte. Multipart segments retain their own table, including changes
  between tables or back to the default. UCS2 surrogate reassembly is preserved.

Not covered: sending uses the default GSM7/UCS2 selection (no national tables);
the interface's fonts are Latin only, so correctly stored non-Latin text may not
display; the classification applies to new traffic and leaves older history as it
is; flash (class 0) presentation, replacement SMS and CPHS indications are not built;
application-port consumers are not built.

## Tests

70 tests (message store and CLI 29, conversations 10, SMS 9, indications 13,
national tables 9). On the phone, an isolated temporary store ingested 6 synthetic
PDUs: exactly 2 visible messages and notifications, all 6 raw PDUs kept, a voicemail
count of 3 persisted across reopen, a mixed-table multipart text correct, 0600 state,
database quick_check OK; no synthetic record reached the real history. No network
MWI was simulated.

Incoming PDUs are saved before they are acknowledged; a save that fails is
answered memory-full and later recovered with request 102
([storage-full recovery](sms-memory-recovery.md)).
