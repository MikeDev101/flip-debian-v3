"""Small, on-demand address normalization using libphonenumber numbering data."""
from functools import lru_cache
import json
import os
from pathlib import Path
import re


@lru_cache(maxsize=1)
def regions_path():
    """The region tables (FLIP_PHONE_REGIONS for a test): /usr/share/flip/phone-regions.json on the phone."""
    return Path(os.environ.get("FLIP_PHONE_REGIONS") or Path(__file__).resolve().parents[3] / "share/flip/phone-regions.json")


def metadata():
    path = regions_path()
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {"regions": {}, "mcc": {}}


def region():
    if os.environ.get("FLIP_REGION"):
        return os.environ["FLIP_REGION"].upper()
    try:
        carrier = json.loads(Path(os.environ.get("FLIP_CARRIER_JSON", "/etc/flip/carrier.json")).read_text())
        return metadata()["mcc"].get(str(carrier.get("operator", ""))[:3], "")
    except (OSError, ValueError):
        return ""


def address_key(value, country=None):
    value = value.split("/TYPE=", 1)[0].strip()
    if "@" in value:
        return value.casefold()
    if not re.fullmatch(r"[+0-9().\s-]+", value):
        return value.casefold()
    digits = "".join(c for c in value if c in "0123456789")
    if not digits:
        return ""
    if value.startswith("+"):
        return "+" + digits
    data = metadata()["regions"].get(country if country is not None else region())
    if not data:
        return digits
    idd = re.match(data["idd"], digits) if data["idd"] else None
    if idd and idd.end() and len(digits) - idd.end() >= 7:
        return "+" + digits[idd.end():]
    prefix = re.match(data["prefix"], digits) if data["prefix"] else None
    if prefix:
        if data["transform"] and prefix.groups() and prefix.groups()[-1] is not None:
            stripped = re.sub(data["prefix"], data["transform"], digits, count=1)
        else:
            stripped = digits[prefix.end():]
        # Keep a significant leading zero (Italy), short codes and any number
        # for which removing a prefix would destroy a viable national number.
        viable = lambda n: len(n) in data["lengths"] and bool(re.fullmatch(data["pattern"], n))
        if viable(stripped) or (not viable(digits) and len(stripped) in data["lengths"]):
            digits = stripped
    if len(digits) in data["lengths"]:
        return "+" + data["code"] + digits
    return digits
