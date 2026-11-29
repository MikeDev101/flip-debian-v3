#!/usr/bin/python3 -B
"""Stock CarrierConfig resolution on Debian (MtkCarrierConfig DefaultCarrierConfigService.onLoadConfig, exact).

Data: the phone's own /system/system_ext/priv-app/MtkCarrierConfig assets (532 carrier_config_*.xml) + res/xml
vendor.xml and product.xml, copied to `stock/`. Same order as stock:

  1. scan assets once; the FIRST non-empty of
       carrier_config_carrierid_<specific>_*.xml  >  _<carrier>_*  >  _<mccmnc carrier>_*
     (one file wins; files are not merged)
  2. only if that gave nothing: carrier_config_mccmnc_<mcc><mnc>.xml
  3. vendor.xml then product.xml, each putAll (they OVERRIDE the carrier values)
  no SIM: vendor_no_sim.xml only.
Inside every file each <carrier_config ...> block applies when all its filters match (later blocks override):
  mcc/mnc equals · gid1/gid2/device equalsIgnoreCase · cid == carrier or specific id ·
  imsi regex (case-insensitive) · spn regex (case-insensitive; "null" = SIM has no SPN) · name ignored.

Lean: reads only the 1–3 small XML files needed, once per SIM change; nothing stays resident.

    ident = identity(sim, chosen, mno)       # from flip-carrier's select(): matched carrier + mccmnc carrier
    cfg = get_config(ident)                  # defaults + carrier values (= CarrierConfigManager.getConfig)
    raw = load(ident)                        # carrier values only (= onLoadConfig)
    carrier_config.py IMSI MCC MNC SPECIFIC CARRIER MCCMNC [GID1 GID2 SPN]  -> JSON of get_config() on stdout
"""
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA_DIRS = [Path(os.environ.get("FLIP_CC_DIR", "")), HERE / "stock", Path("/usr/share/flip/carrierconfig")]
sys.path.insert(0, "/usr/local/lib/flip")
sys.path.insert(1, str(Path(__file__).resolve().parents[3] / "build/rootfs-overlay/usr/local/lib/flip"))   # the source tree
import flip_device                 # noqa: E402

def device():
    """This phone's stock Build.DEVICE (FLIP_DEVICE overrides it: tests)."""
    return os.environ.get("FLIP_DEVICE") or flip_device.device()
UNKNOWN = -1


def data_dir():
    for d in DATA_DIRS:
        if str(d) and (d / "assets").is_dir():
            return d
    raise FileNotFoundError("stock carrier config data not found")


# ------------------------------------------------------------------ PersistableBundle XML (XmlUtils)
def _value(el):
    t = el.tag
    v = el.get("value")
    if t == "boolean":
        return v == "true"
    if t in ("int", "long"):
        return int(v)
    if t == "double":
        return float(v)
    if t == "string":
        return el.text or ""
    if t in ("int-array", "long-array"):
        return [int(i.get("value")) for i in el if i.tag == "item"]
    if t == "double-array":
        return [float(i.get("value")) for i in el if i.tag == "item"]
    if t == "boolean-array":
        return [i.get("value") == "true" for i in el if i.tag == "item"]
    if t == "string-array":
        return [i.get("value") if i.get("value") is not None else (i.text or "") for i in el if i.tag == "item"]
    if t in ("pbundle_as_map", "map"):
        return {c.get("name"): _value(c) for c in el if c.get("name")}
    if t == "null":
        return None
    raise ValueError("unknown bundle type " + t)


def _regex_match(pattern, value):
    try:
        return re.fullmatch(pattern, value or "", re.I) is not None
    except re.error:
        return False


def check_filters(attrs, ident):
    for k, v in attrs.items():
        if k == "name":
            continue
        if ident is None:
            return False
        if k == "mcc" and v != ident.get("mcc"):
            return False
        if k == "mnc" and v != ident.get("mnc"):
            return False
        if k in ("gid1", "gid2") and v.lower() != (ident.get(k) or "").lower():
            return False
        if k == "device" and v.lower() != device().lower():
            return False
        if k == "cid":
            try:
                c = int(v)
            except ValueError:
                return False
            if c not in (ident.get("carrier_id"), ident.get("specific_carrier_id")):
                return False
        if k == "imsi" and not _regex_match(v, ident.get("imsi")):
            return False
        if k == "spn":
            spn = ident.get("spn") or ""
            if v.lower() == "null":
                if spn:
                    return False
            elif not _regex_match(v, spn):
                return False
        if k not in ("mcc", "mnc", "gid1", "gid2", "device", "cid", "imsi", "spn"):
            return False          # stock: unknown attribute -> block does not apply
    return True


def read_config(path, ident):
    out = {}
    root = ET.parse(path).getroot()
    blocks = [root] if root.tag == "carrier_config" else [b for b in root if b.tag == "carrier_config"]
    for b in blocks:
        if not check_filters(dict(b.attrib), ident):
            continue
        for el in b:
            name = el.get("name")
            if name:
                out[name] = _value(el)
    return out


# ------------------------------------------------------------------ resolution (onLoadConfig)
def identity(sim, chosen, mno, database=None):
    """sim: dict(imsi, gid1, gid2, spn, mcc, mnc). chosen/mno: carrier dicts from flip-carrier select()."""
    specific = chosen.get("id") if chosen else None
    parent = chosen.get("parent_id") if chosen else None
    return dict(mcc=sim.get("mcc"), mnc=sim.get("mnc"), imsi=sim.get("imsi"), gid1=sim.get("gid1"),
                gid2=sim.get("gid2"), spn=sim.get("spn"),
                specific_carrier_id=specific if specific is not None else UNKNOWN,
                carrier_id=parent or (specific if specific is not None else UNKNOWN),
                mccmnc_carrier_id=(mno or {}).get("id") or UNKNOWN)


def defaults(d=None):
    d = Path(d) if d else data_dir()
    try:
        return json.loads((d / "defaults.json").read_text())["defaults"]
    except (OSError, ValueError, KeyError):
        return {}


def get_config(ident, d=None):
    """What CarrierConfigManager.getConfig() returns: stock defaults (AOSP, then MTK) + resolved carrier config."""
    cfg = defaults(d)
    cfg.update(load(ident, d))
    return cfg


def load(ident, d=None):
    """Carrier-supplied values only (DefaultCarrierConfigService.onLoadConfig)."""
    d = Path(d) if d else data_dir()
    assets = d / "assets"
    if ident is None:
        return read_config(d / "xml/vendor_no_sim.xml", None)
    cfg = {}
    if ident.get("carrier_id", UNKNOWN) != UNKNOWN:
        names = sorted(os.listdir(assets))
        found = {"s": None, "c": None, "m": None}
        pre = {"s": "carrier_config_carrierid_%s_" % ident.get("specific_carrier_id"),
               "c": "carrier_config_carrierid_%s_" % ident.get("carrier_id"),
               "m": "carrier_config_carrierid_%s_" % ident.get("mccmnc_carrier_id")}
        for n in names:                       # stock: one pass; specific match ends the scan
            if n.startswith(pre["s"]):
                found["s"] = read_config(assets / n, ident)
                break
            if n.startswith(pre["c"]):
                found["c"] = read_config(assets / n, ident)
            elif n.startswith(pre["m"]):
                found["m"] = read_config(assets / n, ident)
        for k in ("s", "c", "m"):
            if found[k]:
                cfg = found[k]
                break
    if not cfg:
        p = assets / ("carrier_config_mccmnc_%s%s.xml" % (ident.get("mcc"), ident.get("mnc")))
        if p.exists():
            cfg = read_config(p, ident)
    for overlay in ("vendor.xml", "product.xml"):     # stock order: vendor, then product
        p = d / "xml" / overlay
        if p.exists():
            cfg.update(read_config(p, ident))
    return cfg


def main(argv):
    """flip-carrier-config IMSI MCC MNC SPECIFIC_ID CARRIER_ID MCCMNC_ID [GID1] [GID2] [SPN]"""
    if len(argv) < 7:
        sys.exit(main.__doc__)
    keys = ("imsi", "mcc", "mnc", "specific_carrier_id", "carrier_id", "mccmnc_carrier_id", "gid1", "gid2", "spn")
    ident = dict(zip(keys, argv[1:]))
    for k in ("specific_carrier_id", "carrier_id", "mccmnc_carrier_id"):
        ident[k] = int(ident[k])
    print(json.dumps(get_config(ident), indent=1, sort_keys=True))


if __name__ == "__main__":
    main(sys.argv)
