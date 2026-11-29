# MMS retrieval and reports: stock FPMessaging (offline trace)

Source: FPMessaging.apk smali (PushReceiver, NotificationTransaction, RetrieveTransaction, Transaction, HttpUtils,
MmsConfig, BuildProperties, DefaultRetryScheme) + decoded resources (`values-mccM-mncN/bools.xml`,
`xml/mms_config.xml`, `arrays.xml`); device identity from stock super.img: `ro.product.vendor.device=Gflip6_NA_OM`
(`BuildProperties.isNAOM()` true). AOSP CarrierConfig for carrier keys.

## 1. Retrieval rules

These carrier rules decide whether a retrieval succeeds; without the first, the carrier's MMSC answers 404. They are
applied for every carrier from `mms_carrier_rules.json` ([mms-receive-validation.md](mms-receive-validation.md)).

1. **Transaction ID appended.** Stock PushReceiver: when `enabledTransID` is set and the last byte of
   X-Mms-Content-Location is `=`, location := location + X-Mms-Transaction-ID. `enabledTransID` is true for Verizon
   (1839), US Cellular (1952), XFINITY (2032), 311012 and every operator that inherits from them.
   API: `carrier_rules.retrieval_url(location, transaction_id, rules)`.
2. **Stock identity headers on the GET.** Stock adds the same headers to GET (retrieve) and POST (send).
   For this phone on a Verizon SIM: `X-VzW-MDN: 1NNNNNNNNNN`, **`X-MDN: 1NNNNNNNNNN`** (res mcc311-mnc480),
   **`Profile: http://uaprof.vtext.com/tcl/tcl4058g/tcl4058g.xml`** (tag is `Profile`, not `x-wap-profile`, on VZW),
   **`User-Agent: tcl4058g`**, `Accept: */*, application/vnd.wap.mms-message, application/vnd.wap.sic`,
   `Accept-Language`. Verizon's MMSC identifies the handset by UA/UAProf. API: `stock_http.stock_headers(op, line1)`,
   then the AOSP httpParams. Other SIMs: `4058G-MMS/2.0` + `x-wap-profile: http://www-ccpp.tcl-ta.com/files/4058g.rdf`,
   Cellcom/CWW/PTCI profiles, `X-CS3G-MDN` (C Spire), `X-MDN` (25 regional operators), `X-MSISDN`, `X-Reader`.
3. **Report destination.** With `enabledNotifyWapMMSC` (same carriers) NotifyResp and Acknowledge go to the
   content-location URL, not the MMSC. API: `carrier_rules.report_url(mmsc, location, rules)`.
4. Proxy: stock uses the APN's MMS proxy if set, for GET and POST both (Transaction.getPdu/sendPdu).

Expired notifications (X-Mms-Expiry passed) legitimately 404/410: show "expired", send NotifyResp status
`expired` only after a real attempt.

## 2. Retry / expiry (stock)

`DefaultRetryScheme` `retry_scheme` = 0, 60 s, 5 min, 10 min, 30 min (`def_retry_times` −1 → 5 attempts);
then the message is marked failed with a manual "Download" action. Never retry on cellular data when mobile data
is off unless the carrier exempts MMS (stock: MMS APN is allowed while data is off).

## 3. Delivery and read reports (`tools/telephony/mms/reports.py`)

Stock dispatch: 0x82 notification → download; 0x86 M-Delivery.ind and 0x88 M-Read-Orig.ind → find the
OUTGOING message by Message-ID; **not found → dropped silently**; any other type → dropped. Never a new thread.

```python
import reports as R
asm = R.Reassembler()                                  # per process
payload = asm.add(sender, udh, body, now)              # None until all WAP segments arrive (8/16-bit concat, dupes, TTL, bounded)
ev = R.classify(payload)                               # kind: notification | delivery | read | ignore
m = R.match(ev, outgoing)                              # outgoing: [dict(id, message_id, recipients)] -> dict(message, recipient, state, date) | None
new_state = R.recipient_state(old_state, m["state"])  # monotonic per recipient (group sends)
```

Stock requests delivery and read reports per carrier (`enableMMSDeliveryReports` / `enableMMSReadReports`; AOSP
default: delivery on). This system's sends request none, so a report that arrives is kept hidden; a report never
creates a thread.

## 4. Tests

`test_carrier_rules.py` (4), `test_stock_http.py` (5), `test_reports.py` (10), plus existing `test_mms.py` (23).
Synthetic numbers/URLs only.
