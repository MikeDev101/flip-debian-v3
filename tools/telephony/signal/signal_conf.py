#!/usr/bin/python3 -B
"""Write the per-SIM signal threshold file flip-rild reads (signal_level.h) from the stock carrier config.

    signal_conf.py IMSI MCC MNC SPECIFIC CARRIER MCCMNC [GID1 GID2 SPN] > /run/flip/signal.conf
Call at SIM change (flip-carrier), right after the carrier identity is known.
"""
import sys
import re
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "carrierconfig"))
import carrier_config as C  # noqa: E402

KEYS = (("lte_rsrp", "lte_rsrp_thresholds_int_array"), ("lte_rsrq", "lte_rsrq_thresholds_int_array"),
        ("lte_rssnr", "lte_rssnr_thresholds_int_array"))


def render(cfg):
    out = []
    for name, key in KEYS:
        v = cfg.get(key)
        if isinstance(v, list) and len(v) == 4 and v == sorted(v):
            out.append("%s %d %d %d %d" % (name, *v))
    p = cfg.get("parameters_used_for_lte_signal_bar_int")
    if isinstance(p, int) and 0 < p < 8:
        out.append("lte_params %d" % p)
    if isinstance(cfg.get('use_only_rsrp_for_lte_signal_bar_bool'),bool):
        out.append('lte_rsrp_only %d' % cfg['use_only_rsrp_for_lte_signal_bar_bool'])
    boost=cfg.get('lte_earfcns_rsrp_boost_int',0)
    if type(boost) is int and 0<=boost<=30:
        out.append('lte_boost %d' % boost)
    ranges=cfg.get('boosted_lte_earfcns_string_array') or []
    for value in ranges[:32]:
        match=re.fullmatch(r'(\d+)-(\d+)',str(value))
        if match and 0<=int(match[1])<=int(match[2])<=262143:
            out.append('lte_range %s %s' % match.groups())
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) < 6:
        sys.exit(__doc__)
    keys = ("imsi", "mcc", "mnc", "specific_carrier_id", "carrier_id", "mccmnc_carrier_id", "gid1", "gid2", "spn")
    ident = dict(zip(keys, a))
    for k in ("specific_carrier_id", "carrier_id", "mccmnc_carrier_id"):
        ident[k] = int(ident[k])
    sys.stdout.write(render(C.get_config(ident)))
