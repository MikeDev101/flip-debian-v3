#!/usr/bin/python3 -B
"""Which cell broadcast channels to enable for the current network: AOSP CellBroadcastReceiver semantics.

    cfg = for_network(table, mcc, mnc)                       # default <- mcc overlay <- mcc+mnc overlay
    ranges = enabled_ranges(cfg, prefs=None, rat="gsm")      # merged [(start, end)] for RIL 90 + activate 91
    cell_broadcast.py MCC MNC                                # -> "start end" lines (flip-rild input)

Category toggles follow the receiver's preferences: presidential always on; extreme/severe/AMBER/public safety/
emergency on by default; state-local test, required monthly / exercise / operator test off unless the country
overrides (`*_enabled_default`) or the user enables them; `always_on=true` ranges can never be disabled.
"""
import json
import sys
from pathlib import Path

TABLE = Path(__file__).with_name("channels.json")

# range array -> (preference key, default-flag name) as in the receiver's CellBroadcastConfigService
CATEGORY = {
    "cmas_presidential_alerts_channels_range_strings": ("enable_cmas_presidential_alerts", None),
    "cmas_alert_extreme_channels_range_strings": ("enable_cmas_extreme_threat_alerts", "extreme_threat_alerts_enabled_default"),
    "cmas_alerts_severe_range_strings": ("enable_cmas_severe_threat_alerts", "severe_threat_alerts_enabled_default"),
    "cmas_amber_alerts_channels_range_strings": ("enable_cmas_amber_alerts", "amber_alerts_enabled_default"),
    "public_safety_messages_channels_range_strings": ("enable_public_safety_messages", "public_safety_messages_enabled_default"),
    "emergency_alerts_channels_range_strings": ("enable_emergency_alerts", "emergency_alerts_enabled_default"),
    "etws_alerts_range_strings": ("enable_emergency_alerts", "emergency_alerts_enabled_default"),
    "etws_test_alerts_range_strings": ("enable_test_alerts", "test_alerts_enabled_default"),
    "required_monthly_test_range_strings": ("enable_test_alerts", "test_alerts_enabled_default"),
    "exercise_alert_range_strings": ("enable_test_alerts", "test_alerts_enabled_default"),
    "operator_defined_alert_range_strings": ("enable_test_alerts", "test_alerts_enabled_default"),
    "state_local_test_alert_range_strings": ("enable_state_local_test_alerts", "state_local_test_alerts_enabled_default"),
    "geo_fencing_trigger_messages_range_strings": (None, None),        # always (WEA 3.0 geofence triggers)
}


def load(path=None):
    return json.loads(Path(path or TABLE).read_text())


def for_network(table, mcc, mnc):
    cfg = dict(table["default"])
    cfg.update(table["by_mcc"].get(str(mcc), {}))
    cfg.update(table["by_mccmnc"].get("%s%s" % (mcc, mnc), {}))
    return cfg


def category_enabled(cfg, array, prefs):
    key, flag = CATEGORY.get(array, (None, None))
    if key is None:
        return True
    if key == "enable_cmas_presidential_alerts":
        return True
    if array == "exercise_alert_range_strings" and cfg.get("always_enable_exercise_alert"):
        return True
    if prefs and key in prefs:
        return bool(prefs[key])
    return cfg.get(flag, True) if flag else True


def enabled_ranges(cfg, prefs=None, rat="gsm"):
    if prefs and prefs.get("enable_alerts_master_toggle") is False:
        on = [e for arr, v in cfg.items() if isinstance(v, list) for e in v          # presidential can never be off
              if e.get("always_on") == "true" or arr == "cmas_presidential_alerts_channels_range_strings"]
    else:
        on = [e for arr, v in cfg.items() if isinstance(v, list) and arr.endswith("_range_strings")
              for e in v if e.get("always_on") == "true" or category_enabled(cfg, arr, prefs)]
    spans = sorted((e["start"], e["end"]) for e in on if e.get("rat", "gsm") == rat)
    merged = []
    for a, b in spans:
        if merged and a <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def parse_channels(text):
    """Channel list as the modem reports it -> merged [(start, end)].

    Accepts the stock MediaTek form (`+ECSCBCFG: "4352-4354,4356,4370-4379","..."`: the RIL writes singles as
    "%d" and ranges as "%d-%d", comma separated) and the 3GPP TS 27.005 `+CSCB: <mode>,"<mids>","<dcss>"[,...]`
    line (mode 0 = the listed identifiers ARE accepted; mode 1 = they are rejected, which this function reports
    as an empty list because it does not describe what is enabled). Raises ValueError on anything else."""
    text = text.strip()
    for prefix in ("+CSCB:", "+ECSCBCFG:"):
        if text.startswith(prefix):
            body = text[len(prefix):].strip()
            if prefix == "+CSCB:":
                mode, _, rest = body.partition(",")
                if mode.strip() not in ("0", "1"):
                    raise ValueError("bad +CSCB mode")
                if mode.strip() == "1":
                    return []
                body = rest.strip()
            if not body.startswith('"') or '"' not in body[1:]:
                raise ValueError("channel list is not quoted")
            text = body[1:body.index('"', 1)]
            break
    spans = []
    for item in text.split(","):
        item = item.strip()
        if not item:
            continue
        first, dash, last = item.partition("-")
        if not first.isdigit() or (dash and not last.isdigit()):
            raise ValueError("bad channel item %r" % item)
        a, b = int(first), int(last) if dash else int(first)
        if a > b or b > 65535:
            raise ValueError("bad channel range %r" % item)
        spans.append((a, b))
    merged = []
    for a, b in sorted(spans):
        if merged and a <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def format_channels(ranges):
    """[(start, end)] -> the stock RIL's string for AT+ECSCBCFG ("4352-4354,4356,...")."""
    return ",".join(str(a) if a == b else "%d-%d" % (a, b) for a, b in ranges)


def missing_channels(wanted, enabled):
    """Parts of `wanted` ranges not covered by `enabled` ranges (both merged lists)."""
    out = []
    for a, b in wanted:
        position = a
        for c, d in enabled:
            if d < position or c > b:
                continue
            if c > position:
                out.append((position, c - 1))
            position = max(position, d + 1)
        if position <= b:
            out.append((position, b))
    return out


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4):
        sys.exit('usage: cell_broadcast.py MCC MNC ["<modem reply to AT+ECSCBCFG? or AT+CSCB?>"]')
    wanted = enabled_ranges(for_network(load(), sys.argv[1], sys.argv[2]))
    if len(sys.argv) == 3:
        for a, b in wanted:
            print(a, b)
    else:                                   # compare with what the modem has: prints what is still missing
        enabled = parse_channels(sys.argv[3])
        print("enabled:", format_channels(enabled) or "-")
        print("missing:", format_channels(missing_channels(wanted, enabled)) or "-")
