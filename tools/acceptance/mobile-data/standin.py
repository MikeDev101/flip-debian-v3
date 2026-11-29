#!/usr/bin/python3 -B
"""On-phone acceptance of the mobile-data path on a line whose internet APN the network refuses.

    tools/acceptance/mobile-data/standin.py          (the phone connected over USB; about 3 minutes)

The US Mobile test line is refused the internet APN by the network (ESM #33, no data plan), so the supervisor
never gets a bearer and its route, resolver and hand-over code had only run on the host. The line's MMS APN does
connect. This test lets the supervisor bring up its "internet" role on that APN for a few minutes: it rewrites
the internet profile in /etc/flip/carrier.json to the MMS APN with type mms added, as a carrier that uses one APN
for both lists it (the modem's own tables are not touched), runs the
checks, and puts the file and the kept refusal back byte for byte, whatever happens. A reboot also restores the
file (flip-carrier writes it at boot).

What it proves on the phone: bring-up when Wi-Fi goes away, the main-table default route on the bearer's own
interface, the bearer's DNS in the resolver, real traffic through that route (the carrier's MMS host: name
lookup and an HTTP answer), one connection shared by the internet and MMS roles (issue #5), the Mobile data
switch, airplane mode, and the hand-back to Wi-Fi with the 30 s linger. What it cannot prove: the open internet
(the MMS APN is a walled garden) and the internet APN itself: those need a line with a data plan.

Prints steps and timings; never an address, a number or an identity.
"""
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[2]
FLIP = TOOLS / "flip"
CARRIER, VERDICT, STATE = "/etc/flip/carrier.json", "/var/lib/flip/data-verdict.json", "/run/flip-mobile-data"
KEEP = "/var/lib/flip/standin-keep"              # the originals while the test runs (survives a reboot)
results = []


class Failed(Exception):
    pass


def ssh(command, check=True, timeout=120):
    result = subprocess.run([str(FLIP), "ssh", command], capture_output=True, text=True, timeout=timeout)
    if check and result.returncode:
        raise Failed(f"the phone refused: {command.split()[0]}")
    return result.stdout


def state():
    return ssh(f"cat {STATE} 2>/dev/null", check=False).strip()


def wait(what, test, seconds):
    """Poll TEST until it is true; the step and how long it took are recorded."""
    start = time.monotonic()
    while True:
        value = test()
        if value:
            took = time.monotonic() - start
            results.append((True, what, f"{took:.0f} s"))
            print(f"  ok    {what} ({took:.0f} s)", flush=True)
            return value
        if time.monotonic() - start > seconds:
            results.append((False, what, f"not within {seconds} s"))
            raise Failed(f"{what}: not within {seconds} s (state: {state()})")
        time.sleep(1)


def check(what, condition, detail=""):
    results.append((bool(condition), what, detail))
    print(f"  {'ok  ' if condition else 'FAIL'}  {what}" + (f" ({detail})" if detail else ""), flush=True)
    if not condition:
        raise Failed(what)


def lease(role):
    text = ssh(f"cat /run/flip-data-{role}.json 2>/dev/null", check=False)
    return json.loads(text) if text.strip() else None


def main_route():
    """The interface of the main table's metric-600 default route, or ''."""
    for line in ssh("ip route show default", check=False).splitlines():
        words = line.split()
        if "metric" in words and words[words.index("metric") + 1] == "600" and "dev" in words:
            return words[words.index("dev") + 1]
    return ""


def setting(name, value):
    ssh(f"python3 - <<'PY'\nimport os\np='/etc/flip/{name}'; t=p+'.standin'\nopen(t,'w').write('{value}\\n'); os.replace(t,p)\nPY")


def restore():
    """Put the originals back, byte for byte, and Wi-Fi and the switches as they were."""
    ssh(f"""if [ -d {KEEP} ]; then
        [ -f {KEEP}/carrier.json ] && cp -p {KEEP}/carrier.json {CARRIER}.standin && mv {CARRIER}.standin {CARRIER}
        if [ -f {KEEP}/verdict.json ]; then cp -p {KEEP}/verdict.json {VERDICT}.standin && mv {VERDICT}.standin {VERDICT}; else rm -f {VERDICT}; fi
        fi""", check=False)
    setting("mobile_data", "1")
    ssh("flip-flight off >/dev/null 2>&1; flip-wifi reconnect >/dev/null 2>&1", check=False, timeout=180)
    same = ssh(f"[ -d {KEEP} ] && cmp -s {KEEP}/carrier.json {CARRIER} && echo same", check=False).strip() == "same"
    if same:
        ssh(f"rm -rf {KEEP}", check=False)
    return same


def run():
    carrier = json.loads(ssh(f"cat {CARRIER}"))
    profiles = carrier.get("profiles", {})
    default, mms = profiles.get("default") or {}, profiles.get("mms") or {}
    if not default.get("apn") or not mms.get("apn") or default["apn"].lower() == mms["apn"].lower():
        raise Failed("this test needs a line with separate internet and MMS APNs")
    if ssh(f"[ -d {KEEP} ] && echo left", check=False).strip():
        raise Failed(f"an earlier run left {KEEP} on the phone: run with --restore first")
    if state() != "wifi" or ssh("cat /etc/flip/mobile_data").strip() != "1":
        raise Failed("start with Wi-Fi connected and Mobile data on")
    before = hashlib.sha256(ssh(f"cat {CARRIER}").encode()).hexdigest()
    wait("no internet bearer is left from before (a lingering one keeps its old profile)",
         lambda: lease("default") is None and not main_route(), 60)

    print("stand-in: the internet role on the line's MMS APN", flush=True)
    ssh(f"mkdir -m 700 {KEEP} && cp -p {CARRIER} {KEEP}/carrier.json && {{ [ ! -f {VERDICT} ] || cp -p {VERDICT} {KEEP}/verdict.json; }}")
    ssh(f"""python3 - <<'PY'
import json, os
p='{CARRIER}'; c=json.load(open(p)); d=c['profiles']['default']; d['apn']=c['profiles']['mms']['apn']
types=[t for t in d.get('type','default').split(',') if t]; d['type']=','.join(types+['mms'] if 'mms' not in types else types)
t=p+'.standin'; fd=os.open(t, os.O_WRONLY|os.O_CREAT|os.O_TRUNC, 0o600)
with os.fdopen(fd,'w') as f: json.dump(c, f, ensure_ascii=False, indent=2); f.write('\\n')
os.replace(t,p)
PY""")

    print("Wi-Fi goes away", flush=True)
    ssh("flip-wifi down >/dev/null 2>&1")
    wait("mobile data connects by itself", lambda: state() == "connected", 30)
    internet = lease("default")
    check("the internet role has an interface, an address and name servers",
          internet and internet.get("interface", "").startswith("ccmni") and internet.get("addresses") and internet.get("dns"),
          internet.get("interface", "") if internet else "")
    check("the main table's default route (metric 600) is on that interface", main_route() == internet["interface"], main_route())
    check("the resolver is the bearer's", ssh("head -1 /etc/resolv.conf").startswith("# flip-data default"))
    host = (carrier.get("mms_settings", {}).get("mmsc") or mms.get("mmsc") or "").split("//")[-1].split("/")[0].split(":")[0]
    check("the carrier names an MMS host to reach", bool(host))
    looked = ssh(f"getent ahosts {host} | wc -l", check=False).strip()
    check("a name is looked up through the bearer's DNS", looked.isdigit() and int(looked) > 0)
    got = ssh(f"""python3 - <<'PY'
import socket
try:
    s=socket.create_connection(('{host}',80),timeout=15); s.sendall(b'HEAD / HTTP/1.0\\r\\nHost: {host}\\r\\n\\r\\n')
    print(s.recv(12).decode('latin1')[:8]); s.close()
except Exception as e: print('error', type(e).__name__)
PY""", check=False).strip()
    check("real traffic through the main route: the host answers HTTP", got.startswith("HTTP/"), got[:14])
    check("that traffic leaves by the bearer", internet["interface"] in ssh("ip route get 198.51.100.1", check=False))

    print("the MMS role on the same APN (issue #5)", flush=True)
    said = ssh("flip-data up mms 2>&1 | tail -1 | cut -c1-60", check=False, timeout=180).strip()
    shared = lease("mms")
    if not shared:
        print(f"        flip-data up mms said: {said if 'unavailable' in said else '(a result)'}", flush=True)
    check("the MMS role is served by the same connection", shared and shared.get("interface") == internet["interface"],
          f"{shared.get('interface') if shared else 'no lease'}")
    ssh("flip-data down mms >/dev/null 2>&1", check=False, timeout=120)
    check("giving the MMS role back leaves the internet up", state() == "connected" and main_route() == internet["interface"])

    print("the Mobile data switch", flush=True)
    setting("mobile_data", "0")
    wait("off: released", lambda: state() == "off" and not main_route() and lease("default") is None, 20)
    # withdrawn: the marker line may stay, the bearer's name servers may not
    resolver = ssh("cat /etc/resolv.conf", check=False).splitlines()
    ours = bool(resolver) and resolver[0].startswith("# flip-data default")
    left = sum(1 for text in resolver if text.startswith("nameserver")) if ours else 0
    check("off: the bearer's name servers are taken back", left == 0, f"{left} left")
    setting("mobile_data", "1")
    wait("on: connected again", lambda: state() == "connected" and main_route(), 40)

    print("airplane mode", flush=True)
    ssh("flip-flight on >/dev/null 2>&1", check=False, timeout=180)
    wait("on: released", lambda: state() == "airplane" and not main_route(), 30)
    ssh("flip-flight off >/dev/null 2>&1", check=False, timeout=180)
    wait("off: connected again with no action", lambda: state() == "connected" and main_route(), 90)

    print("Wi-Fi comes back", flush=True)
    ssh("flip-wifi reconnect >/dev/null 2>&1", check=False, timeout=120)
    back = time.monotonic()
    wait("traffic is on Wi-Fi at once", lambda: state() == "wifi" and "wlan0" in ssh("ip route get 198.51.100.1", check=False), 40)
    check("the bearer lingers", bool(main_route()) or lease("default") is not None)
    wait("the bearer is released after the linger", lambda: not main_route() and lease("default") is None, 60)
    lingered = time.monotonic() - back
    check("the linger is about 30 s", 20 <= lingered <= 60, f"{lingered:.0f} s after Wi-Fi was asked back")
    return before


def main(argv):
    if argv == ["--restore"]:
        print("restored" if restore() else "nothing to restore, or the file differs: look at the phone")
        return 0
    error, before = None, None
    try:
        before = run()
    except (Failed, subprocess.SubprocessError, json.JSONDecodeError) as problem:
        error = problem
    finally:
        restored = restore()
        after = hashlib.sha256(ssh(f"cat {CARRIER}", check=False).encode()).hexdigest()
        ok = restored and (before is None or after == before)
        print(f"  {'ok  ' if ok else 'FAIL'}  the carrier file and the kept refusal are back as they were", flush=True)
        if not ok:
            error = error or Failed("the carrier file was not restored: reboot the phone (flip-carrier rewrites it)")
    passed = sum(1 for good, _, _ in results if good)
    print(f"{'FAIL' if error else 'PASS'}  mobile-data stand-in  ({passed} of {len(results)} checks, on the phone "
          f"{time.strftime('%H:%M')})" + (f": {error}" if error else ""))
    return 1 if error else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
