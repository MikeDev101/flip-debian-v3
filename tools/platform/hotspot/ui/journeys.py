#!/usr/bin/python3 -B
"""Hotspot screens on a private build of the interface: every journey is run under the shared journey harness
(qemu-arm, bwrap sandbox, synthetic fixtures, mocked `flip-hotspot`), its final state dump is checked against
what the screen must say, and its main display is saved as a PNG (light and dark).

    python3 -I tools/platform/hotspot/ui/journeys.py [--tree CHECKOUT] [--out DIR] [--jobs 6]

--tree: a checkout with build/gui/flip-ui built (default: this one). --out: where the pictures go (default: a new
temporary directory, printed). Exit status: 0 every expectation held, 1 something did not (printed), 2 could not
run. Nothing here touches the phone. The published captures are docs/ui/700-731 (tools/ui-previews-all.sh)."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import sys
import tempfile
import threading

ROUTE = "28,7,28,28,108,108,108,108,28"                # Home, Menu, Settings, Network, down to Hotspot, open
DOWN = ",108"
NETWORK = "28,7,28,28,108,108,108,108"                 # the Network page, focus on its fifth row (Hotspot)
# name: (status variant, keys after ROUTE, title, texts that must be on screen, softkeys (l, m, r), switch on?, toast)
JOURNEYS = {
    "hotspot-off": ("off", "", "Hotspot", ["Hotspot", "Name", "TCL FLIP 2_a9Kx", "Password", "Fw7kQ2pz", "Security",
                                            "WPA2-Personal"], ("", "Change", "Back"), False, None),
    "hotspot-off-end": ("off", DOWN * 5, "Hotspot", ["Connected devices", "Turn off when idle", "5 min"],
                        ("", "Open", "Back"), False, None),
    "hotspot-name": ("off", DOWN + ",28", "Name", [], ("", "Save", "Erase"), None, None),
    "hotspot-password-short": ("off", DOWN * 2 + ",28,48,48,48,48", "Password", [], ("", "", "Erase"), None, None),
    "hotspot-security": ("off", DOWN * 3 + ",28", "Security", ["WPA2-Personal", "None"], ("", "Select", "Back"), None, None),
    "hotspot-open-warning": ("off", DOWN * 3 + ",28,108,28", "No password?", ["Anyone nearby can use your mobile data"],
                             ("", "Continue", "Cancel"), None, None),
    "hotspot-auto-off": ("off", DOWN * 5 + ",28", "Turn off when idle", ["5 min", "10 min", "20 min", "30 min", "60 min"],
                         ("", "Select", "Back"), None, None),
    "hotspot-auto-off-never": ("off", DOWN * 5 + ",28" + DOWN * 5, "Turn off when idle", ["Never"], ("", "Select", "Back"), None, None),
    "hotspot-devices-off": ("off", DOWN * 4 + ",28", "Connected devices", ["Hotspot off"], ("", "", "Back"), None, None),
    "hotspot-on": ("on", DOWN * 4, "Hotspot", ["Connected devices", "2"], ("", "Open", "Back"), True, None),
    "hotspot-devices": ("on", DOWN * 4 + ",28", "Connected devices", ["Laptop", "192.168.43.12", "Unnamed", "192.168.43.13"],
                        ("", "", "Back"), None, None),
    "hotspot-save-confirm": ("on", DOWN + ",28,28", "Save changes?", ["Connected devices will be disconnected"],
                             ("", "Save", "Cancel"), None, None),
    "hotspot-devices-none": ("on-empty", DOWN * 4 + ",28", "Connected devices", ["No devices"], ("", "", "Back"), None, None),
    "hotspot-on-no-devices": ("on-empty", DOWN * 4, "Hotspot", ["Connected devices", "None"], ("", "Open", "Back"), True, None),
    "hotspot-open": ("open", "", "Hotspot", ["Security", "None"], ("", "Change", "Back"), False, None),
    "hotspot-open-down": ("open", DOWN * 2, "Hotspot", ["Security", "None"], ("", "Open", "Back"), False, None),
    "hotspot-refused": ("refused", ",28:900", "Hotspot", ["No mobile data"], ("", "Change", "Back"), False, False),
    "hotspot-turning-off": ("on", ":4500,28", "Hotspot", ["Turning off"], ("", "Change", "Back"), False, None),
    "hotspot-no-internet": ("no-internet", "", "Hotspot", ["Hotspot", "No internet"], ("", "Change", "Back"), False, None),
    "hotspot-airplane": ("off", "", "Hotspot", ["Hotspot", "Airplane mode"], ("", "", "Back"), False, None),
    "hotspot-airplane-pressed": ("off", ",28:900", "Hotspot", ["Airplane mode"], ("", "", "Back"), False, None),
    "settings-network": ("off", None, "Network", ["Available networks", "Mobile network", "Hotspot"], ("", "Open", "Back"), None, None),
    "settings-network-on": ("on", None, "Network", ["Hotspot", "On"], ("", "Open", "Back"), None, None),
}
# Extra sandbox arguments per journey: the stop job still running when the run ends; airplane mode saved on.
AIRPLANE = tempfile.TemporaryDirectory(prefix="hotspot-airplane-")
(Path(AIRPLANE.name) / "flight_mode").write_text("1\n")
ENV = {"hotspot-turning-off": ("--setenv", "FLIPUI_MOCK_DELAY_MS", "4000"),
       "hotspot-airplane": ("--ro-bind", AIRPLANE.name, "/etc/flip"),
       "hotspot-airplane-pressed": ("--ro-bind", AIRPLANE.name, "/etc/flip")}
FOCUSED = {"hotspot-open-down": "Security", "hotspot-off-end": "Turn off when idle", "hotspot-on": "Connected devices",
           "hotspot-auto-off-never": "Never", "hotspot-off": "Hotspot",      # the hidden Password row is skipped
           "settings-network": "Hotspot", "settings-network-on": "Hotspot"}
NEVER = {"hotspot-open": ["Password", "Fw7kQ2pz"], "hotspot-open-down": ["Password", "Fw7kQ2pz"], "hotspot-off": ["Updating"], "hotspot-on": ["Updating"],
         "hotspot-devices": ["No devices", "Hotspot off", "02:00:00:00:00:02"], "hotspot-password-short": ["Save"],
         "hotspot-refused": ["Turning on"], "hotspot-off-end": ["Updating"],
         "hotspot-airplane-pressed": ["Turning on", "No mobile data"], "hotspot-no-internet": ["Updating"]}
# The state dump's truncated() measures a dotted label on one line, so every wrapped dialog text reads as
# truncated (shared state_dump.c heuristic, not this page); dialogs are checked on their picture instead.
DIALOGS = {"hotspot-open-warning", "hotspot-save-confirm"}


def picture(fb0, out):
    from PIL import Image
    raw = Path(fb0).read_bytes()
    image = Image.frombuffer("RGBA", (256, 320), raw[:256 * 320 * 4], "raw", "RGBA", 0, 1).crop((0, 0, 240, 320)).convert("RGB")
    image.resize((480, 640), Image.NEAREST).save(out, optimize=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tree", default=str(Path(__file__).resolve().parents[4]))
    parser.add_argument("--out")
    parser.add_argument("--jobs", type=int, default=6)
    options = parser.parse_args()
    tree = Path(options.tree).resolve()
    sys.path.insert(0, str(tree / "tools/ux/journeys"))
    import harness
    binary = tree / "build/gui/flip-ui"
    if not binary.is_file() or not shutil.which("qemu-arm") or not shutil.which("bwrap"):
        print("a built interface, qemu-arm and bwrap are needed", file=sys.stderr)
        return 2
    out = Path(options.out or tempfile.mkdtemp(prefix="hotspot-journeys-"))
    out.mkdir(parents=True, exist_ok=True)
    # Each run is a copy of the bench fixtures made at the start of trace(); the frame is kept before the harness
    # deletes the run directory. One bench per (theme, status variant) so the copies never race.
    keep = threading.local()
    remove = harness.shutil.rmtree

    def rmtree(path, *args, **kwargs):
        frame = Path(path) / "fb0"
        if getattr(keep, "target", None) and frame.exists():
            picture(frame, keep.target)
        return remove(path, *args, **kwargs)
    harness.shutil.rmtree = rmtree
    base = list(harness.SANDBOX)
    benches = {}
    lock = threading.Lock()

    def bench(theme, variant, env):
        with lock:
            if (theme, variant, env) not in benches:
                made = harness.Bench(str(binary))
                mock = made.fixtures / "mock"
                shutil.copy(mock / ("hotspot." + variant), mock / "flip-hotspot.status")
                info = (mock / "flip-settings-info").read_text()
                if variant.startswith("on"):          # stock: station Wi-Fi is off while the hotspot is on
                    info = info.replace("hotspot_on\t0", "hotspot_on\t1").replace("wifi_enabled\t1", "wifi_enabled\t0")
                    info = info.replace("wifi_ssid\tHomeNet", "wifi_ssid\t")
                    (mock / "wpa_cli").write_text("wpa_state=DISCONNECTED\n")
                (mock / "flip-settings-info").write_text(info)
                benches[(theme, variant, env)] = made
            return benches[(theme, variant, env)]

    runs = [(name, theme) for name in JOURNEYS for theme in ("light", "dark")]
    failures = []

    def one(item):
        name, theme = item
        variant, keys, title, texts, softkeys, switch, toast = JOURNEYS[name]
        route = ROUTE + keys if keys is not None else NETWORK
        made = bench(theme, variant, ENV.get(name))
        keep.target = out / ("%s%s.png" % (name, "-dark" if theme == "dark" else ""))
        status, _, states = made.trace(route)
        keep.target = None
        problems = []
        if status != "ok" or not states:
            return ["%s (%s): %s, %d states" % (name, theme, status, len(states))]
        final = states[-1]
        shown = [item.get("text", "") for item in final["items"] if item.get("cut") != "all" and item.get("text") is not None]
        roles = {item["role"]: item.get("text", "") for item in final["items"] if item.get("role")}
        if final.get("page", {}).get("title") != title:
            problems.append("title %r, expected %r" % (final.get("page", {}).get("title"), title))
        for text in texts:
            if text not in shown:
                problems.append("%r not on screen" % text)
        for text in NEVER.get(name, []):
            if text in shown:
                problems.append("%r on screen" % text)
        if softkeys and (roles.get("soft-left"), roles.get("soft-middle"), roles.get("soft-right")) != softkeys:
            problems.append("softkeys %r, expected %r" % ((roles.get("soft-left"), roles.get("soft-middle"), roles.get("soft-right")), softkeys))
        focused = [item.get("text") for item in final["items"] if item.get("focused") and item.get("text") and item["kind"] == "text"]
        if name in FOCUSED and FOCUSED[name] not in focused:
            problems.append("focus on %r, expected %r" % (focused, FOCUSED[name]))
        switches = [item["on"] for item in final["items"] if item["kind"] == "switch"]
        if switch is not None and switches[:1] != [switch]:
            problems.append("switch %r, expected %r" % (switches[:1], switch))
        if toast is not None and final.get("toast") != toast:
            problems.append("toast %r, expected %r" % (final.get("toast"), toast))
        if name not in DIALOGS and any(item.get("truncated") and item.get("cut") != "all" for item in final["items"]
                                       if item.get("text") in texts):
            problems.append("a checked text is truncated")
        return ["%s (%s): %s" % (name, theme, p) for p in problems]

    # trace() reads the module's SANDBOX when it builds a run: one theme and environment at a time
    for theme in ("light", "dark"):
        for env in sorted({ENV.get(name) for name in JOURNEYS}, key=str):
            harness.SANDBOX = base + (["--setenv", "FLIPUI_THEME", "dark"] if theme == "dark" else []) + \
                (list(env) if env else [])
            with ThreadPoolExecutor(options.jobs) as pool:
                for result in pool.map(one, [run for run in runs if run[1] == theme and ENV.get(run[0]) == env]):
                    failures += result
    for made in benches.values():
        made.tmp.cleanup()
    sizes = sorted((p.stat().st_size, p.name) for p in out.glob("*.png"))
    print("%d journeys x 2 themes = %d runs; %d captures in %s, largest %s (%d bytes)" % (
        len(JOURNEYS), len(runs), len(sizes), out, sizes[-1][1] if sizes else "-", sizes[-1][0] if sizes else 0))
    AIRPLANE.cleanup()
    print("\n".join(failures) if failures else "every expectation held")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
