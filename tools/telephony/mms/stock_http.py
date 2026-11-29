"""Stock FPMessaging MMS HTTP identity of whichever TCL Flip 2 this is, ALL SIMs.

Source: FPMessaging smali (HttpUtils.httpConnection, MmsConfig.getUserAgent/getUaProfUrl/getUaProfTagName,
BuildProperties SIM lists and its model -> assets/<carrier>.properties table) + res/values-mccXXX-mncYYY bools; the
same branches in every family's own build (4058G UPEJ, 4058R NH7A, 4058E QK6V, 4058L PJEP, T408DL KEFS, read
2026-11-23; tools/platform/multi-model). Applies to GET (retrieve) and POST (send) alike.

    h = stock_headers(sim_operator, line1)   # ordered list of (name, value); add Host/Content-Type yourself
    h = stock_headers(op, line1, Device("4058R", "4058C", "", "NH7A"))   # another phone (tests)
Then append AOSP/carrier httpParams (mms_net.http_params) as stock does after these.
"""
from collections import namedtuple
import re

# family (flip-model), model (the SKU), ro.boot.opset (from the stock lk), ro.build.version.incremental
Device = namedtuple("Device", "family model opset incremental")
UA_DEFAULT = "4058G-MMS/2.0"
UA_VZW = "tcl4058g"
UAPROF_DEFAULT = "http://www-ccpp.tcl-ta.com/files/4058g.rdf"
UAPROF = {  # BuildProperties list -> MmsConfig.getUaProfUrl (NAOM branch)
    "VZW": "http://uaprof.vtext.com/tcl/tcl4058g/tcl4058g.xml",
    "CELLCOM": "http://mms.cellcom.com/uaprofs/4058g.rdf",
    "CWW": "http://mms.cwwmms.com/uaprofs/4058g.rdf",
    "PTCI": "http://mmsc.ptci.mobi/uaprof/4058g.rdf",
}
ACCEPT = "*/*, application/vnd.wap.mms-message, application/vnd.wap.sic"

# BuildProperties static SIM operator lists (exact, from <clinit>)
SIM = {
    "ATT": "31030 31070 31090 310030 310070 310150 310170 310280 310380 310410 310560 310680 310950 310980 "
           "311180 312670 313100 313110 313120 313130 313140",
    "CSPIRE": "311230 311630 20404",
    "CELLCOM": "311840",
    "CWW": "310130",
    "BELL": "302610 302630 302640 302690 302780",
    "PTCI": "311450",
    "TMO": "31026 31031 310160 310200 310210 310220 310230 310240 310250 310260 310270 310310 310490 310660 "
           "310800 00101",
    "SPRINT": "310120 316010 312530",
    "VZW": "310590 310012 310890 311280 311281 311282 311283 311284 311285 311286 311287 311288 311289 311480 "
           "311481 311482 311483 311484 311485 311486 311487 311488 311489 311270 312770",
    "USCC": "311580 311581 311582 311583 311584 311585 311586 311587 311588 311589 311220 311221 311222 311223 "
            "311224 311225 311226 311227 311228 311229",
    "EASTLINK": "302270",
}
SIM = {k: set(v.split()) for k, v in SIM.items()}

# res/values-mccM-mncN/bools.xml (Android resource MCC/MNC qualifiers: leading zeros of MNC dropped)
X_MDN = set("310130 310580 310600 310630 310920 311240 311340 31140 311480 31150 311530 311560 311650 311670 "
            "311830 311840 311850 312130 312280 312290 312380 312420 31310 313380 313930".split())
X_MSISDN = set("312720 313590 31490".split())
X_READER = set("312480".split())
ADD_VZW_MDN = True   # values/bools.xml default; gated by isVZWSim


def _res_key(op):
    """mcc+mnc as Android resource qualifiers see them: mnc integer without leading zeros."""
    op = str(op or "")
    if not re.fullmatch(r"\d{5,6}", op):
        return ""
    return op[:3] + str(int(op[3:]))


def sim_class(op):
    return {k for k, v in SIM.items() if str(op or "") in v}


def mdn(line1):
    """HttpUtils.getSimMdn: ^(\\+?)(1?)(\\d{10})$ -> '1' + 10 digits, else '' (header omitted)."""
    m = re.fullmatch(r"(\+?)(1?)(\d{10})", (line1 or "").strip())
    return "1" + m.group(3) if m else ""


def device(run="/run/flip-device", models="/usr/share/flip/models", cmdline="/proc/cmdline"):
    """This phone as flip-model published it; the base family (4058G) when it says nothing (stock's NAOM)."""
    def read(path):
        try:
            with open(path) as f:
                return f.read()
        except OSError:
            return ""
    env = dict(l.split("=", 1) for l in read(f"{run}/model.env").split() if "=" in l)
    family = env.get("FAMILY", "4058G")
    family = family if family in ("4058G", "4058R", "4058E", "4058L", "T408DL") else "4058G"
    props = dict(l.split("=", 1) for l in read(f"{models}/{family}.props").splitlines() if "=" in l and l[:1] != "#")
    opset = next((w.split("=", 1)[1] for w in read(cmdline).split() if w.startswith("androidboot.opset=")), None)
    if opset is None:                                     # stock reads ro.boot.opset from the lk; the 4058R SKU is AT&T's
        opset = "opa" if env.get("MODEL") == "4058R" else ""
    return Device(family, env.get("MODEL", family), opset, props.get("ro.build.version.incremental", ""))


def identity(dev, cls):
    """(User-Agent, UAProf URL): MmsConfig.getUserAgent / getUaProfUrl, branch by branch."""
    vzw = "VZW" in cls
    if dev.family == "T408DL":                            # isTF (model contains 408DL)
        return ("wst408dl", "http://uaprof.vtext.com/alcatel/wst408dl/wst408dl.xml") if vzw else \
               ("T408DL-MMS/2.0", "http://www-ccpp.tcl-ta.com/files/t408dl.xml")
    if dev.family == "4058R":                             # isATT (4058R, 4058C): ro.boot.opset opa is the 4058R
        if dev.opset == "opa":
            return "TCL_4058R-MMS/2.0/" + dev.incremental, "http://www-ccpp.tcl-ta.com/files/4058r.xml"
        return "TCL_4058C-MMS/2.0/" + dev.incremental, "http://www-ccpp.tcl-ta.com/files/4058c.xml"
    if dev.family == "4058L":                             # isUSCC (4058L, 4058L1)
        return "TCL-4058L/Android", "http://www-ccpp.tcl-ta.com/files/4058l.xml"
    if dev.family == "4058E":                             # isCAN
        return "4058E-MMS/2.0", "http://www-ccpp.tcl-ta.com/files/4058e.xml"
    prof = next((UAPROF[k] for k in ("VZW", "CELLCOM", "CWW", "PTCI") if k in cls), UAPROF_DEFAULT)   # isNAOM: 4058G
    return (UA_VZW if vzw else UA_DEFAULT), prof


def stock_headers(op, line1, device_now=None):
    cls, rk, n = sim_class(op), _res_key(op), mdn(line1)
    ua, prof = identity(device_now or device(), cls)
    h = []
    if n:
        if ADD_VZW_MDN and "VZW" in cls:
            h.append(("X-VzW-MDN", n))
        if "CSPIRE" in cls:
            h.append(("X-CS3G-MDN", n))
        if rk in X_MDN:
            h.append(("X-MDN", n))
        if "PTCI" in cls:
            h.append(("x-mdn", n))
        if rk in X_READER:
            h.append(("X-Reader", n))
        if rk in X_MSISDN:
            h.append(("X-MSISDN", n))
    h.append(("Accept", ACCEPT))
    if "CELLCOM" in cls:
        h += [("Accept-Encoding", "gzip"), ("Connection", "close")]
    tag = "Profile" if "VZW" in cls else "x-wap-profile"
    h.append((tag, prof))
    h.append(("User-Agent", ua))
    h.append(("Accept-Language", "en-US"))
    return h
