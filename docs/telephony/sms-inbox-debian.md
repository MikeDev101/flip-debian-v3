# Durable SMS inbox under Debian

## Receiving

- **Modem settings.** The stock RIL's literals are `AT+CSMS=1` and `AT+CNMI=1,2,2,1,1` with `AT+CMGF=0` (PDU mode),
  applied after SIM ready; with the modem's leftover `CNMI 2,1,0,0,0` texts would be stored on the SIM instead of
  delivered.
- **The SMS framework gate.** The RIL holds every incoming text ("SMS framework isn't ready yet", then rejects later
  ones because one is already pending) until the framework says it is ready.
  `RtcGsmSmsController::handleRequest` at 0x22d5e0 recognises internal request 57556
  (RFX_MSG_REQUEST_SET_SMS_FWK_READY) and sets its readiness byte (offset 112) at 0x22d614;
  `RfxDispatchThread::enqueueRequestMessage` at 0x1615be passes ids above 50000 through unchanged. The bridge sends
  this void notification after radio power and data allowance, with a permanent token since no completion is needed.
- **Durability.** The bridge persists incoming PDUs and delivery reports with file and directory fsync before
  acknowledging them ([debian-stock-ril](debian-stock-ril.md)), then starts indexing independently of the GUI.
- **Decoding** (`sms_pdu`): bounded SMS DELIVER and STATUS-REPORT PDUs, GSM 7-bit extension characters, UCS2,
  concatenation fill bits and WAP ports. The message store commits the raw PDU and the decoded message to a private
  SQLite database before removing the spool file; a failed transaction keeps the spool for a retry, and unknown PDUs
  are kept rather than discarded. Multipart messages reassemble in order, including senders that split UTF-16
  surrogates; one completed message gives one notification.
- **WAP push.** Port 2948 alone does not identify MMS: the WSP content type separates
  `application/vnd.wap.mms-message` (0x3e) from carrier SyncML and service traffic (0x44 among others), which stays in
  private raw storage without a message entry or notification.

## Sending

Outgoing texts are stored in history before transmission, keep per-part modem references and request TP-SRR delivery
reports. Sent means the modem accepted it; Delivered requires a TP-ST 0 report for every part, and a forwarded but
unconfirmed report is not shown as Delivered. The text goes as an exact argument list (no shell quoting, no
truncation); sending continues if the user presses Home, and Back while sending does not claim a cancel.

## Tests and proof

Host: independent DELIVER fixtures, truncation, Unicode, out-of-order multipart messages, split surrogates, database
failures, report matching, partial delivery, deletion and injection into UI rows. On the phone: a real text received
through the RIL, stored and acknowledged; a text typed with T9 sent and later shown Delivered from a real TP-ST 0
report. The conversation interface is described in [docs/messages](../messages/conversations.md).

| T9 entry | Delivered | Delete confirmation |
| --- | --- | --- |
| !T9 entry on the keypad | !Network delivery confirmation | !Delete confirmation |
