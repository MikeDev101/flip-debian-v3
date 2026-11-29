"""Per-carrier MMS transport rules (stock FPMessaging + AOSP CarrierConfig), for ALL carriers.

Fixes the incoming-MMS 404 on Verizon-family SIMs: stock PushReceiver appends the notification's
X-Mms-Transaction-ID to an X-Mms-Content-Location that ends with '=' when the carrier sets
`enabledTransID` (Verizon 1839, US Cellular 1952, XFINITY 2032, 311012 …). Stock NotificationTransaction /
RetrieveTransaction send M-NotifyResp.ind / M-Acknowledge.ind to the content-location URL instead of the
MMSC when `enabledNotifyWapMMSC` is set (same carriers).

API (pure functions, no I/O except loading the JSON table):
    rules = load()                                     # mms_carrier_rules.json next to this file
    r = for_carrier(rules, carrier_id, operator)       # dict: carrier → operator (MNO inheritance) → default
    url = retrieval_url(content_location, transaction_id, r)
    url = report_url(mmsc, content_location, r)
    r["maxMessageSize"], r["enableMMSDeliveryReports"], r["enableMMSReadReports"], r["recipientLimit"]
"""
import json
from pathlib import Path

TABLE = Path(__file__).with_name("mms_carrier_rules.json")


def load(path=None):
    for p in [path, TABLE, Path("/usr/local/lib/flip/mms/mms_carrier_rules.json")]:
        if p:
            try:
                return json.loads(Path(p).read_text())
            except (OSError, ValueError):
                continue
    return {"default": {}, "by_carrier_id": {}, "by_mccmnc": {}}


def for_carrier(table, carrier_id, operator):
    r = dict(table.get("default", {}))
    entry = (table.get("by_carrier_id", {}).get(str(carrier_id or "")) or
             table.get("by_mccmnc", {}).get(str(operator or "")) or {})
    r.update(entry)
    return r


def retrieval_url(content_location, transaction_id, rules):
    """PushReceiver: if enabledTransID and the location ends with '=', append the transaction id bytes."""
    loc = content_location or ""
    if rules.get("enabledTransID") and loc.endswith("=") and transaction_id:
        return loc + transaction_id
    return loc


def report_url(mmsc, content_location, rules):
    """NotificationTransaction/RetrieveTransaction: NotifyResp/Acknowledge go to the content location when
    enabledNotifyWapMMSC, else to the MMSC."""
    if rules.get("enabledNotifyWapMMSC") and content_location:
        return content_location
    return mmsc
