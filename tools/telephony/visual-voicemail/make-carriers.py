#!/usr/bin/env python3
"""Writes carriers.json: the visual voicemail settings of mobile-broadband-provider-info (public domain), by network code.

  make-carriers.py /usr/share/mobile-broadband-provider-info/serviceproviders.xml

The stock carrier settings name few carriers (their voicemail comes from the carriers' own apps); vvmd's own source of
the others is this list. Run again when the package has more."""
import json
from pathlib import Path
import sys
import xml.etree.ElementTree as tree

carriers = {}
for provider in tree.parse(sys.argv[1]).getroot().iter("provider"):
    for gsm in provider.iter("gsm"):
        visual = gsm.find("visual-voicemail")
        if visual is None:
            continue
        value = {"name": provider.findtext("name").strip(), "type": visual.find("standard").get("type"),
                 "number": visual.findtext("destination-number").strip(), "prefix": visual.findtext("carrier-prefix").strip()}
        for network in gsm.iter("network-id"):
            # the network's own carrier comes first in the list, those that share it (Mint Mobile) after it
            carriers.setdefault(network.get("mcc") + network.get("mnc"), []).append(value)
Path(__file__).with_name("carriers.json").write_text(
    "{\n" + ",\n".join(f"{json.dumps(k)}: {json.dumps(v)}" for k, v in sorted(carriers.items())) + "\n}\n")
