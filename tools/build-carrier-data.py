#!/usr/bin/env python3
"""Compile AOSP APN, carrier-identity and MMS configuration data for the phone.

Usage: build-carrier-data.py APNS_XML CARRIER_LIST_TEXTPB CARRIER_CONFIG_ASSETS
All source inputs come from Android's Apache-2.0 licensed repositories.
"""
import json
import pathlib
import re
import sys
import xml.etree.ElementTree as ET


def textproto(text):
    # Carrier-list textproto uses nested messages and repeated scalar fields.
    # Tokenize quoted strings before comments so names may contain '#' safely.
    tokens = re.findall(r'"(?:\\.|[^"\\])*"|#[^\n]*|[A-Za-z_]\w*|-?\d+|[{}:]', text)
    tokens = [t for t in tokens if not t.startswith("#")]
    pos = 0

    def message(nested=False):
        nonlocal pos
        obj = {}
        while pos < len(tokens):
            name = tokens[pos]; pos += 1
            if name == "}":
                if not nested:
                    raise ValueError("unexpected closing message")
                return obj
            op = tokens[pos]; pos += 1
            if op == "{":
                value = message(True)
            elif op == ":":
                value = tokens[pos]; pos += 1
                value = json.loads(value) if value.startswith('"') else int(value)
            else:
                raise ValueError(f"unexpected token {op}")
            obj.setdefault(name, []).append(value)
        if nested:
            raise ValueError("unterminated message")
        return obj
    return message()


def build(apns, identity, assets, output):
    rows = [dict(x.attrib) for x in ET.parse(apns).getroot() if x.tag == "apn"]
    ids = []
    for raw in textproto(identity.read_text()).get("carrier_id", []):
        ids.append({"id": raw["canonical_id"][0], "name": raw["carrier_name"][0],
                    "parent_id": raw.get("parent_canonical_id", [None])[0],
                    "rules": raw.get("carrier_attribute", [])})
    configs = []
    for path in sorted(assets.glob("carrier_config_*.xml")):
        match = re.match(r"carrier_config_(carrierid_(\d+)_.*|mccmnc_(\d+))\.xml", path.name)
        if not match:
            continue
        for block in ET.parse(path).getroot().iter("carrier_config"):
            values = {}
            for item in block:
                name = item.get("name", "")
                if not any(k in name.lower() for k in ("mms", "uaprof", "useragent", "recipientlimit", "maxmessagesize", "maximage")):
                    continue
                if item.tag.endswith("-array"):
                    value = [x.get("value", x.text or "") for x in item]
                else:
                    value = item.get("value", item.text or "")
                values[name] = value
            if values:
                configs.append({"carrier_id": int(match[2]) if match[2] else None,
                                "operator": match[3], "conditions": dict(block.attrib), "values": values})
    data = {"license": "Apache-2.0", "apns": rows, "carriers": ids, "mms_configs": configs}
    output.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n")
    print(f"{len(rows)} APNs, {len(ids)} carrier identities, {len(configs)} MMS configurations -> {output}")


if __name__ == "__main__":
    root = pathlib.Path(__file__).resolve().parents[1]
    build(*(pathlib.Path(x) for x in sys.argv[1:4]),
          root / "build/rootfs-overlay/usr/share/flip/carriers.json")
