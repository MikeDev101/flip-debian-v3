#!/usr/bin/python3 -B
"""Build mms_carrier_params.json: per-carrier MMS HTTP headers for ALL carriers.

Sources (union; same precedence Android uses):
  1. AOSP CarrierConfig (android11-release) assets: <string name="httpParams"> per carrier id / mccmnc
     (MmsHttpClient expands ##LINE1## ##LINE1NOCOUNTRYCODE## ##NAI##; "|" separates headers).
  2. This phone's stock FPMessaging (HttpUtils/BuildProperties) operator lists → MDN headers.
Operator fallback: a carrier id whose carriers.json rule is a plain MCC/MNC tuple (an MNO) also maps its
operators, so MVNOs without their own entry inherit the network operator's headers (as Android does
via the MNO carrier id).

usage: gen-mms-carrier-params.py AOSP_CarrierConfig/assets carriers.json OUT.json
"""
import json
import re
import sys
from pathlib import Path

STOCK = {   # stock FPMessaging BuildProperties operator lists (this device's own MMS app)
    "X-VzW-MDN: 1##LINE1NOCOUNTRYCODE##": ["310590", "310012", "310890", "311270", "312770"] +
        ["3112%02d" % n for n in range(80, 90)] + ["3114%02d" % n for n in range(80, 90)],
    "X-CS3G-MDN: 1##LINE1NOCOUNTRYCODE##": ["311230", "311630", "20404"],
    "x-mdn: 1##LINE1NOCOUNTRYCODE##": ["311450"],
}


def main(assets, carriers_json, out):
    by_id, by_mccmnc = {}, {}
    for f in sorted(Path(assets).glob("carrier_config_*.xml")):
        m = re.search(r'<string name="httpParams">([^<]*)</string>', f.read_text(errors="replace"))
        if not m:
            continue
        params = m.group(1).strip()
        mid = re.match(r"carrier_config_carrierid_(\d+)_", f.name)
        mmc = re.match(r"carrier_config_mccmnc_(\d+)\.xml", f.name)
        if mid:
            by_id[mid.group(1)] = params
        elif mmc:
            by_mccmnc[mmc.group(1)] = params
    db = json.load(open(carriers_json))
    for c in db.get("carriers", []):
        params = by_id.get(str(c["id"]))
        if not params:
            continue
        for r in c.get("rules", []):
            if set(r) == {"mccmnc_tuple"}:
                for op in r["mccmnc_tuple"]:
                    by_mccmnc.setdefault(op, params)
    for params, ops in STOCK.items():
        for op in ops:
            by_mccmnc.setdefault(op, params)
    json.dump({"source": "AOSP CarrierConfig android11-release + stock FPMessaging",
               "by_carrier_id": by_id, "by_mccmnc": dict(sorted(by_mccmnc.items()))},
              open(out, "w"), indent=1)
    print("carrier ids %d, operators %d" % (len(by_id), len(by_mccmnc)))


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    main(*sys.argv[1:])
