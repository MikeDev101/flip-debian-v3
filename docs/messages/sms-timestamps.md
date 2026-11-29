# Incoming SMS time

A design; not built.

## Now
`message_store.py` stamps an incoming message with the spool file's mtime: the phone's clock when the PDU was saved.
If the clock was not set yet, the message is filed under 2010 for good and sorts below everything. The service-centre
timestamp in the PDU (network time) is decoded for delivery reports but not kept for inbox rows.

## Stock (this phone's framework, `InboundSmsHandler.smali` in telephony-common)
Stock stores **both**: `date_sent` = `SmsMessage.getTimestampMillis()` (the service-centre timestamp, lines
1774–1782) and `date` = `System.currentTimeMillis()` at reception (lines 1787–1795). The stock Messaging app orders
and displays by `date`, the local receive time. Android's reason: a message held by the network for hours (phone off)
would otherwise appear in the past, above messages the user already read, and a service centre with a wrong clock or
zone would misplace messages. So "use the network time" is not stock behaviour, and is not automatically better.

## The defect
Not which clock, but that the receive time is taken from a clock that may be unset. Stock avoids this in practice
because its clock is restored from the RTC before the radio is up, as this system's is too; the risk remains for a
phone whose RTC was lost.

## Design
1. Keep both values per message: `received` (local) and `sent` (service centre, with its zone applied).
2. When the message is stored while the system clock is implausible (before 2025-01-01), also store the boot id and
   the boot-time stamp. When the clock becomes valid in the same boot, correct `received` once:
   `received = now - (boot-time now - boot-time at reception)`. Exact, and independent of the service centre.
3. If the boot ended before the clock was ever set, fall back to `sent` for that message only, flagged so the thread
   can be ordered by arrival sequence (the spool order) rather than by a guessed time.
4. Order threads by `received`, with arrival sequence as the tie-break; never reorder messages the user has already
   seen because a later one carries an earlier service-centre time.
5. Spool file names: put the boot-time value before the calendar seconds so `sorted()` is arrival order even across a
   clock change (a backward change now makes later messages sort first).

## To check before building
- What Google Messages shows for a delayed message (received versus sent) on a reference phone.
- That the service-centre zone field is decoded as stock does (quarter hours, sign bit) for networks that send local
  time with a zone.
- Multipart: stock uses the first part's timestamp for the assembled message.
