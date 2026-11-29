#!/usr/bin/python3 -B
"""Regenerate the per-carrier tables our daemons use from the STOCK carrier config (not AOSP's).

  tools/telephony/signal_thresholds.json      LTE bar thresholds + measure selection
  tools/telephony/mms/mms_carrier_rules.json  MMS transport keys
For every carrier in carriers.json: identity as stock would build it (specific id, parent, mccmnc carrier) and
get_config(); only values that differ from the stock defaults are stored (defaults stored once).
usage: python3 -I tools/telephony/carrierconfig/gen-tables.py
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import carrier_config as C  # noqa: E402

DB = json.loads((ROOT / "build/rootfs-overlay/usr/share/flip/carriers.json").read_text())["carriers"]
SIGNAL = ("lte_rsrp_thresholds_int_array", "lte_rsrq_thresholds_int_array", "lte_rssnr_thresholds_int_array",
          "parameters_used_for_lte_signal_bar_int", "gsm_rssi_thresholds_int_array",
          "wcdma_rscp_thresholds_int_array", "5g_nr_ssrsrp_thresholds_int_array")
MMS = ("enabledTransID", "enabledNotifyWapMMSC", "aliasEnabled", "supportHttpCharsetHeader",
       "enableMMSDeliveryReports", "enableMMSReadReports", "enableGroupMms", "supportMmsContentDisposition",
       "maxMessageSize", "recipientLimit", "httpSocketTimeout", "maxImageHeight", "maxImageWidth",
       "smsToMmsTextThreshold", "userAgent", "uaProfUrl", "uaProfTagName", "naiSuffix", "httpParams",
       "mmsCloseConnection", "enableMultipartSMS", "sendMultipartSmsAsSeparateMessages", "allowAttachAudio")

mccmnc_id = {}
for c in DB:
    for r in c["rules"]:
        if set(r) == {"mccmnc_tuple"}:
            for op in r["mccmnc_tuple"]:
                mccmnc_id.setdefault(op, c["id"])          # lowest id wins, like flip-carrier's mno
parent = {c["id"]: c.get("parent_id") for c in DB}


def ident(cid, op):
    return dict(mcc=op[:3], mnc=op[3:], imsi=op + "0" * (15 - len(op)), gid1="", gid2="", spn="",
                specific_carrier_id=cid if cid else C.UNKNOWN,
                carrier_id=(parent.get(cid) or cid) if cid else C.UNKNOWN,
                mccmnc_carrier_id=mccmnc_id.get(op, C.UNKNOWN))


DEF = C.defaults()


def table(keys):
    by_id, by_mm = {}, {}
    for c in DB:
        ops = [op for r in c["rules"] for op in r.get("mccmnc_tuple", [])]
        if not ops:
            continue
        raw = C.get_config(ident(c["id"], ops[0]))
        e = {k: raw[k] for k in keys if k in raw and raw[k] != DEF.get(k)}
        if e:
            by_id[str(c["id"])] = e
    ops = dict(mccmnc_id)
    for n in (C.data_dir() / "assets").iterdir():          # operators only stock's mccmnc files know
        if n.name.startswith("carrier_config_mccmnc_") and n.name[22:-4] not in ops:
            ops[n.name[22:-4]] = None
    for op, cid in sorted(ops.items()):
        raw = C.get_config(ident(cid, op))
        e = {k: raw[k] for k in keys if k in raw and raw[k] != DEF.get(k)}
        if e:
            by_mm[op] = e
    return dict(source="stock MtkCarrierConfig assets + stock defaults (tools/telephony/carrierconfig)",
                default={k: DEF[k] for k in keys if k in DEF}, by_carrier_id=by_id, by_mccmnc=by_mm)


sig = table(SIGNAL)
(ROOT / "tools/telephony/signal_thresholds.json").write_text(json.dumps(sig, indent=1, sort_keys=True))
mms = table(MMS)
mms["default"].setdefault("maxMessageSize", 307200)
(ROOT / "tools/telephony/mms/mms_carrier_rules.json").write_text(json.dumps(mms, indent=1, sort_keys=True))
print("signal: %d carriers %d operators; mms: %d carriers %d operators" % (
    len(sig["by_carrier_id"]), len(sig["by_mccmnc"]), len(mms["by_carrier_id"]), len(mms["by_mccmnc"])))
