#!/usr/bin/python3 -B
"""Mutation pass: each mutant is flip_hotspot.py with one deliberate defect; the suite must fail on it. The
resident supervisor is native (tools/platform/hotspot-native): its mutants, and those of the "stage" glue the
native suite exercises, are in tools/platform/hotspot-native/mutate_native.py.

    python3 -B tools/platform/hotspot/mutate.py [--jobs N]
Prints one line per mutant (KILLED / SURVIVED) and the totals. Exit 0 after a valid pass (survivors are reported, not hidden); 1 when the unmodified control fails.
Mutants run in a temporary directory (TMPDIR) and are deleted afterwards."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
SOURCE = (HERE / "flip_hotspot.py").read_text()

MUTANTS = [
    ("name limit 33 bytes", 'not 1 <= len(name.encode("utf-8")) <= 32', 'not 1 <= len(name.encode("utf-8")) <= 33'),
    ("password limit 64", "not 8 <= len(password) <= 63", "not 8 <= len(password) <= 64"),
    ("password allows tab", "not 32 <= ord(c) <= 126 for c in password", "not 9 <= ord(c) <= 126 for c in password"),
    ("default auto-off 10", "DEFAULT_AUTO_OFF = 5 ", "DEFAULT_AUTO_OFF = 10 "),
    ("default password 7", 'choice(ALNUM) for _ in range(8)', 'choice(ALNUM) for _ in range(7)'),
    ("empty APN type is no type", "    if text is None or not text.strip():\n        return ALL_TYPES",
     "    if text is None or not text.strip():\n        return 0"),
    ("MVNO rows not exclusive", '        rows = [r for r in rows if r.get("mvno_type")]\n', "        pass\n"),
    ("same-APN DUN row not shared", 'if default.get("apn") and any(', 'if False and any('),
    ("no bitmask means nothing", "if not mask or network_type is None:", "if network_type is None:"),
    ("bitmask forms swapped", "    if stock_row:\n        return int(value)", "    if not stock_row:\n        return int(value)"),
    ("LLA server for everyone else", 'ENTITLEMENT_URL_LLA if mccmnc == "313790"', 'ENTITLEMENT_URL_LLA if mccmnc != "313790"'),
    ("403 passes entitlement", "None if http_status == 200 else", "None if http_status in (200, 403) else"),
    ("channel ties to highest", "key=lambda c: (load(c), c))", "key=lambda c: (load(c), -c))"),
    ("channel overlap too narrow", "abs(other - channel) < 5", "abs(other - channel) < 3"),
    ("subnet overlap ignored", "if not any(net.overlaps(t) for t in taken):", "if True:"),
    ("no device limit", '"max_num_sta=%d" % config["max_devices"]]', ']'),
    ("established rule reversed", '-o %s -m state --state ESTABLISHED,RELATED -j ACCEPT" % (fwd, up, down)',
     '-o %s -m state --state ESTABLISHED,RELATED -j ACCEPT" % (fwd, down, up)'),
    ("INPUT jump not removed", '    jumps.append(["iptables-legacy", "-t", "filter", "-D", "INPUT", "-i", down, "-j", INPUT_CHAIN])\n', ""),
    ("duplicated jumps removed once", "            for _ in range(16):\n                if not self.sys.run(argv):",
     "            for _ in range(1):\n                if not self.sys.run(argv):"),
    ("dnsmasq left running", '        self.sys.stop("dnsmasq")\n        self.sys.stop("hostapd")', '        self.sys.stop("hostapd")'),
    ("Wi-Fi restored wrongly", 'if wifi and journal.get("wifi_was_on"):', 'if wifi and not journal.get("wifi_was_on"):'),
    ("shared context released", 'if journal.get("bearer_" + role) == "ours":', 'if journal.get("bearer_" + role):'),
    ("radio not journalled", '        self._note(radio="ours")\n', ""),
    ("IPv6-only accepted", '            raise Failed("ipv6-only")', "            pass"),
    ("entitlement skipped", "        if url:\n            problem", "        if False:\n            problem"),
    ("recheck hourly", "ENTITLEMENT_RECHECK_S = 86400", "ENTITLEMENT_RECHECK_S = 3600"),
    ("unnamed lease shown as *", 'name = fields[3] if fields[3] != "*" else ""', "name = fields[3]"),
    ("unspecified DNS passed", "if not (address.is_unspecified or address.is_loopback):", "if True:"),
    ("DNS id not checked", "if got != ident or not flags & 0x8000", "if not flags & 0x8000"),
    ("HTTP status 2 digits", rb'HTTP/1\.[01] ([0-9]{3}) '.decode(), rb'HTTP/1\.[01] ([0-9]{2})'.decode()),
    ("devices listed while off", 'rows = devices(macs, leases) if state == "on" else []', "rows = devices(macs, leases)"),
    ("password accepted as argument", 'secret = argv[1] in ("name", "password")', 'secret = argv[1] == "name"'),
    ("forwarding not enabled", '              and self.sys.write_proc(IP_FORWARD, "1"))', "              and True)"),
    ("rule deleted by wrong pref", '"del", "pref", str(RULE_PREF)', '"del", "pref", str(RULE_PREF + 1)'),
    ("ip_forward re-read after a reroute", 'ip_forward=journal["ip_forward"] if journal.get("ip_forward") in ("0", "1")',
     'ip_forward=journal["ip_forward"] if False'),
    ("failed reroute keeps its rules", "            except Failed:\n                self.unforward()\n                raise",
     "            except Failed:\n                raise"),
    ("unchanged upstream rebuilt", 'if usable and status.get("upstream") and all(', "if False and all("),
    ("lost upstream keeps forwarding", '        self.unforward()\n        status["upstream"] = ""', '        status["upstream"] = ""'),
    ("steps run for anyone", 'if not _daemon_alive(system) or os.getppid() != system._pid("supervisor"):', "if False:"),
    ("tethering state left on", '        self.sys.device_state("tether", False)\n', ""),
    ("settings change moves the channel", "int(channel.group(1)),", "1,"),
    ("re-check armed without entitlement", 'ENTITLEMENT_RECHECK_S * 1000 if plan["entitlement"] else 0', "ENTITLEMENT_RECHECK_S * 1000"),
    ("auto-off unit not a minute", "MINUTE_MS = 60000 ", "MINUTE_MS = 6000 "),
    ("no-internet deadline not stock's 300 s", "NO_UPSTREAM_MS = 300000 ", "NO_UPSTREAM_MS = 30000 "),
    ("airplane mode ignored", 'if self.sys.airplane():\n            raise Failed("airplane")', 'if False:\n            raise Failed("airplane")'),
    ("empty airplane choice read as on", '.read_text().strip() == "1"', '.read_text().strip() != "0"'),
    ("tethering APN not handed to flip-data", 'if role == "dun":\n            argv, given', 'if False:\n            argv, given'),
    ("ip_forward not restored", 'and not self.sys.write_proc(IP_FORWARD, journal["ip_forward"]):', "and not True:"),
    ("refused release forgotten", '                    owed["bearer_" + role] = "ours"', "                    pass"),
    ("failed ip_forward restore forgotten", '            owed["ip_forward"] = journal["ip_forward"]', "            pass"),
    ("incomplete cleanup reported done", "        return reclaimed and not owed", "        return True"),
    ("a start replaces an unresolved journal", "        if not self.recover():\n            raise Failed(\"busy\")",
     "        if not self.recover() and False:\n            raise Failed(\"busy\")"),
    ("a step command that would not end ignored", "        if not reclaimed:\n            owed = dict(", "        if False:\n            owed = dict("),
    ("Wi-Fi reconnect repeated by a retry", '            owed.pop("wifi_was_on", None)', "            pass"),
    ("recover and stop say done when not", '    if controller.recover():\n        return 0\n    print("busy")', '    controller.recover()\n    return 0\n    print("busy")'),
    ("another session's group signalled", "and int(fields[3]) == session", ""),
    ("our own group signalled", "            if group == os.getpgrp():\n                continue", "            if False:\n                continue"),
    ("reclaimed record kept", "                continue\n            self.remove([record.name])", "                continue"),
    # not a mutant: "an unverifiable record (group 0) signalled" would be killpg(0), the mutation runner's own group
]


def run(mutant, workdir):
    name, old, new = mutant
    if SOURCE.count(old) != 1:
        return name, "NOT APPLIED (pattern found %d times)" % SOURCE.count(old)
    path = Path(workdir) / ("mutant_%d.py" % (MUTANTS.index(mutant) if mutant in MUTANTS else 999))
    path.write_text(SOURCE.replace(old, new))
    env = dict(os.environ, FLIP_HOTSPOT_MODULE=str(path), FLIP_REPO=str(HERE.parents[2]), PYTHONDONTWRITEBYTECODE="1")
    done = subprocess.run([sys.executable, "-B", str(HERE / "test_flip_hotspot.py")], env=env, capture_output=True, timeout=600)
    return name, "KILLED" if done.returncode else "SURVIVED"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--jobs", type=int, default=6)
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="hotspot-mutants-") as workdir:
        # control: the unmodified source, run from the same place and the same way, must pass; otherwise every
        # "kill" below could be an import or path failure rather than a test noticing the defect
        path = Path(workdir) / "control.py"
        path.write_text(SOURCE)
        env = dict(os.environ, FLIP_HOTSPOT_MODULE=str(path), FLIP_REPO=str(HERE.parents[2]), PYTHONDONTWRITEBYTECODE="1")
        control = subprocess.run([sys.executable, "-B", str(HERE / "test_flip_hotspot.py")], env=env, capture_output=True, timeout=600)
        if control.returncode:
            print("CONTROL FAILED: the unmodified copy does not pass; no mutant result would mean anything")
            print(control.stderr.decode()[-2000:])
            return 1
        print("control: unmodified copy passes")
        with ThreadPoolExecutor(options.jobs) as pool:
            results = list(pool.map(lambda m: run(m, workdir), MUTANTS))
    for name, verdict in results:
        print("%-10s %s" % (verdict.split()[0], name) if verdict in ("KILLED", "SURVIVED") else "%s: %s" % (name, verdict))
    killed = sum(v == "KILLED" for _, v in results)
    survived = [n for n, v in results if v == "SURVIVED"]
    print("\n%d mutants: %d killed, %d survived%s, %d not applied" % (
        len(results), killed, len(survived), (" (" + "; ".join(survived) + ")") if survived else "",
        len(results) - killed - len(survived)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
