#!/usr/bin/python3 -B
"""Merge this phone's stock Android APN database into flip's carriers.json.

usage: merge-apn-db.py STOCK_apns-conf.xml[=LABEL] [MORE_STOCK.xml[=LABEL] ...] carriers.json OUT.json

Policy, "like the stock Android on this phone": for every network (MCC+MNC) the
stock apns-conf.xml covers, its rows are authoritative (they are what this
phone's Android actually used, incl. MVNO variants and carrier-required modem
APNs such as Verizon's VZWADMIN/fota). Networks the stock file lacks keep the
AOSP rows from carriers.json. The "carriers" (carrier-id rules) section is kept
unchanged. Stock rows get "source": "stock".

All models, one image: further stock files (other Flip 2 models' apns-conf.xml, newest build first) only add the
networks that no earlier stock file, and no stock row already in carriers.json, covers; a network is never mixed
from two builds. LABEL (e.g. "4058R NH7A") is kept on those rows as "stock_build". Re-running on an already merged
carriers.json with the same files changes nothing.
"""
import json
import sys
import xml.etree.ElementTree as ET

# apns-conf attributes copied verbatim (same schema the AOSP rows use)
KEEP = ("carrier", "mcc", "mnc", "apn", "type", "user", "password", "server", "proxy", "port",
        "mmsc", "mmsproxy", "mmsport", "authtype", "protocol", "roaming_protocol",
        "carrier_enabled", "bearer_bitmask", "network_type_bitmask", "mvno_type",
        "mvno_match_data", "profile_id", "modem_cognitive", "max_conns", "max_conns_time",
        "wait_time", "mtu", "user_visible", "user_editable", "apn_set_id")


def bitmask(value):
    """Android ServiceState.getBitmaskFromString: "13|14|20" -> sum(1 << (n - 1)); "" -> None."""
    v = (value or "").strip()
    if not v:
        return None
    mask = 0
    for n in v.split("|"):
        n = n.strip()
        if n.isdigit() and int(n) > 0:
            mask |= 1 << (int(n) - 1)
    return str(mask) if mask else None


def read_stock(stock_xml, label):
    rows = []
    for e in ET.parse(stock_xml).getroot().iter("apn"):
        a = {k: e.get(k) for k in KEEP if e.get(k) is not None}
        if not a.get("mcc") or not a.get("mnc"):
            continue
        if a.get("mvno_type"):
            a["mvno_type"] = a["mvno_type"].lower()        # stock uses "GID"/"spn" casing
        for k in ("bearer_bitmask", "network_type_bitmask"):
            if k in a:
                m = bitmask(a[k])
                if m is None:
                    del a[k]
                else:
                    a[k] = m
        a["source"] = "stock"
        if label:
            a["stock_build"] = label
        rows.append(a)
    return rows


def main(stock_args, db_json, out_json):
    db = json.load(open(db_json, encoding="utf-8"))
    net = lambda a: (a.get("mcc"), a.get("mnc"))
    covered = {net(a) for a in db["apns"] if a.get("source") == "stock"}
    stock = []
    for arg in stock_args:
        path, _, label = arg.partition("=")
        rows = [a for a in read_stock(path, label) if net(a) not in covered]
        covered |= {net(a) for a in rows}
        stock += rows
    new = {net(a) for a in stock}
    kept = [a for a in db["apns"] if net(a) not in new or not a.get("mcc")]   # carrier_id-only rows stay
    out = dict(db)
    out["apns"] = stock + kept
    stock_rows = [a for a in out["apns"] if a.get("source") == "stock"]
    out["merge"] = {"stock_rows": len(stock_rows), "aosp_rows_kept": len(out["apns"]) - len(stock_rows),
                    "stock_networks": len({net(a) for a in stock_rows})}
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")
    print(json.dumps(out["merge"]))


if __name__ == "__main__":
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    main(sys.argv[1:-2], sys.argv[-2], sys.argv[-1])
