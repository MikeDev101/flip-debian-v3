#!/usr/bin/python3 -B
"""Build channels.json: cell broadcast (WEA/CMAS, EU-Alert, ETWS, PWS) channel ranges per country.

Default = the stock phone's FPWea arrays (TCL, US). Per MCC / MCC-MNC overrides = AOSP CellBroadcastReceiver
android11-release res/values-mccXXX[-mncYYY]/*.xml (the receiver stock FPWea is based on), same key semantics:
an overlay array replaces the default array of the same name.
usage: gen-channels.py <stock FPWea res dir> <AOSP CellBroadcastReceiver res dir> > channels.json
"""
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def arrays(d):
    out = {}
    for f in sorted(Path(d).glob("*.xml")):
        try:
            root = ET.parse(f).getroot()
        except ET.ParseError:
            continue
        for a in root:
            name = a.get("name") or ""
            if a.tag in ("string-array", "array") and name.endswith("_range_strings"):
                out[name] = [parse(i.text or "") for i in a if i.tag == "item" and (i.text or "").strip()]
            elif a.tag == "bool" and re.search(r"_enabled_default$|^show_.*_settings$|^override_dnd_default$|"
                                                r"^always_enable_exercise_alert$|^enable_alert_handling_during_call$", name):
                out[name] = (a.text or "").strip() == "true"
    return out


def parse(item):
    item = item.strip().strip('"')
    rng, _, opts = item.partition(":")
    lo, _, hi = rng.partition("-")
    e = dict(start=int(lo, 0), end=int(hi or lo, 0))
    for kv in opts.split(","):
        k, _, v = kv.strip().partition("=")
        if k:
            e[k] = v
    return e


stock, aosp = sys.argv[1], sys.argv[2]
out = dict(source="default: stock FPWea (TCL); overlays: AOSP CellBroadcastReceiver android11-release",
           default=arrays(Path(stock) / "values"), by_mcc={}, by_mccmnc={})
for d in sorted(Path(aosp).iterdir()):
    m = re.fullmatch(r"values-mcc(\d{3})(?:-mnc(\d{2,3}))?", d.name)
    if not m:
        continue
    a = arrays(d)
    if not a:
        continue
    if m.group(2):
        out["by_mccmnc"][m.group(1) + m.group(2)] = a
    else:
        out["by_mcc"][m.group(1)] = a
json.dump(out, sys.stdout, indent=1, sort_keys=True)
