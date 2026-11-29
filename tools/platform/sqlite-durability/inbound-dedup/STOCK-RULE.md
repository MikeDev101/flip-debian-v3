# Stock's duplicate rule for incoming SMS (traced 2026-11-24)

Found because the 2026-11-24 `sms_power_cut` run stored one far-end text twice: the kernel reset came after the PDU
was spooled but before it was acknowledged; the store took the spooled copy at boot, and about two minutes later the
network delivered the text again. The two raw PDUs are byte-identical except bytes 6-7, which fall inside the
service-centre (SMSC) address (redelivered through another centre); the SC timestamp, originator, and user data are
equal. Stock Android would have shown one message.

## The rule (stock telephony-common and MtkTelephonyProvider, read in smali; no code copied)

- `InboundSmsHandler.checkAndHandleDuplicate(tracker)` runs before a PDU is added to the raw table.
- Exact match, `InboundSmsTracker.getExactMatchDupDetectQuery()`: when the tracker has a message body,
  `address=? AND reference_number=? AND count=? AND sequence=? AND date=? AND message_body=?` (plus its destination-port
  clause); only when the body is null does it compare `pdu=?` instead. `date` is the tracker's timestamp: the PDU's
  service-centre timestamp. The SMSC address and the SIM are not part of the key.
  - a matching row already marked `deleted=1` (delivered to the inbox): "Discarding duplicate message/segment"; the
    new PDU is acknowledged and dropped;
  - a matching row with `deleted=0` (still pending): "Replacing duplicate message": the old raw row is replaced.
- Inexact match (multipart only), `getInexactMatchDupDetectQuery()`:
  `address=? AND reference_number=? AND count=? AND sequence=? AND deleted=0`: a different segment with the same
  position in a pending multipart replaces the old one.
- Window: delivered rows stay in `raw` marked `deleted=1`; `SmsProvider.purgeDeletedMessagesInRawTable` deletes
  `deleted = 1 AND date < now - 0x36ee80` (3,600,000 ms: one hour by SC timestamp) on raw inserts. So a redelivery is
  discarded while its first copy's SC timestamp is less than an hour old.

## What this means for us

Stock never tries to prove which SIM a PDU was for: its key has no SIM in it. So, before storing an incoming
single-part text, look for an incoming message from the same address with the same SC timestamp and body, received
within the last hour (by SC timestamp), and if found, record the raw PDU against that message instead of creating a
second message; multipart: the same key per segment (reference, count, sequence).

## In `build/rootfs-overlay/usr/local/lib/flip/message_store.py`

- `duplicate_key(decoded)`: a digest of originator, SC timestamp, concatenation (reference, total, sequence), ports,
  alphabet and user data, for texts and WAP pushes with an SC timestamp; stored in `raw_pdus.duplicate_key` (additive
  column, partial index `raw_duplicate`). The service centre's address and the spool name are not in it.
- On ingest, a PDU whose SC timestamp is within `MessageStore.DUPLICATE_WINDOW` (3600 s) of now and whose key a raw row
  already has is recorded against that row's message and stored no further (no message, no notice), unless that
  message is still "Receiving" (a pending multipart: the old path, where an equal part is the same part).
- On delete, a raw row whose SC timestamp is still inside the window keeps only its key (`kind='removed'`, no PDU, no
  message); a discarded copy of a deleted text keeps only its key too. Such tombstones are purged by the first ingest
  batch two windows after their receipt.
- Tests: `test_stock_duplicates.py` (9: the phone case, the window, what differs, after a delete, an old text, a late
  segment of a complete multipart, a segment again while receiving, off, the migration);
  `mutate_stock_duplicates.py` 7/7. The spool-safety suite turns the rule off (`DUPLICATE_WINDOW = 0`): it writes the
  same bytes under many names on purpose.
