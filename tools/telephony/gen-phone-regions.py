#!/usr/bin/env python3
"""Build-time only: reduce libphonenumber metadata and stock MCC regions to JSON."""
import argparse
import json
from pathlib import Path
import re
import phonenumbers
from phonenumbers import PhoneMetadata

p = argparse.ArgumentParser()
p.add_argument("mcc_smali", type=Path)
p.add_argument("output", type=Path)
a = p.parse_args()
registers, mcc = {}, {}
for line in a.mcc_smali.read_text().splitlines():
    # Country strings are reused across entries (e.g. MCC310 through316).
    # Read the constructor arguments, not adjacent const-string pairs.
    match = re.search(r'const(?:/4|/16)? (v\d+), (0x[0-9a-f]+)', line)
    if match: registers[match[1]] = int(match[2], 16)
    match = re.search(r'const-string (v\d+), "([a-z]{2})"', line)
    if match: registers[match[1]] = match[2]
    match = re.search(r'invoke-direct \{([^}]+)\}, .*MccEntry;-><init>\(ILjava/lang/String;I\)', line)
    if match:
        args = [r.strip() for r in match[1].split(',')]
        code, country = registers.get(args[1]), registers.get(args[2])
        if isinstance(code, int) and isinstance(country, str): mcc[str(code)] = country.upper()
if len(mcc) < 200:
    raise ValueError("Incomplete stock MCC extraction")
regions = {}
for region in phonenumbers.SUPPORTED_REGIONS:
    info = PhoneMetadata.metadata_for_region(region)
    regions[region] = dict(code=str(info.country_code), prefix=info.national_prefix_for_parsing or "",
        transform=info.national_prefix_transform_rule or "", idd=info.international_prefix or "",
        lengths=list(info.general_desc.possible_length), pattern=info.general_desc.national_number_pattern)
a.output.write_text(json.dumps(dict(mcc=mcc, regions=regions,
    source="Google libphonenumber / Python phonenumbers " + phonenumbers.__version__ + "; MCC regions from stock MccTable"),
    sort_keys=True, separators=(",", ":")) + "\n")
