#!/usr/bin/env python3
"""Mutation pass for mobile data as internet: every mutant must be caught by the suites.

    python3 -B tools/platform/mobile-data/mutate.py [--jobs N]

C mutants run tools/platform/mobile-data/test_mobiled.py against a mutated copy of flip-mobiled.c (MOBILED_SOURCE);
Python mutants run tests/test_mobile_data.py and tests/test_carrier.py on a mutated copy of the tree's file.
The tree is never modified. Exit 0 only when the control passes and every mutant is killed.
"""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
DAEMON = "tools/platform/mobile-data/flip-mobiled.c"
DATA = "build/rootfs-overlay/usr/local/lib/flip/data_connection.py"
CARRIER = "build/rootfs-overlay/usr/local/sbin/flip-carrier"
TOOL = "build/rootfs-overlay/usr/local/sbin/flip-data"
HOTSPOT = "tools/platform/hotspot/flip_hotspot.py"
WIFI_EVENT = "tools/platform/wifi/flip-wifi-event"
RILD = "build/tools/flip-rild.c"
RETRY = "build/tools/rild-data-retry.h"
CELLULAR = "build/rootfs-overlay/usr/local/sbin/flip-cellular-ipv6"
IMS = "build/rootfs-overlay/usr/local/sbin/flip-ims"
BOOT = "build/rootfs-overlay/etc/init.d/flip-android"
WATCH = "build/tools/flip-file-watch.h"

C = [
    ("linger ignored", "else if (now >= S.linger_at) { S.linger_at = 0; run_step(DOWN); }",
     "else { S.linger_at = 0; run_step(DOWN); }"),
    ("no roaming gate", "(S.reg == 5 && !S.roaming_on)", "(false)"),
    ("airplane mode ignored", 'S.airplane = setting("flight_mode", 0) == 1;', "S.airplane = false;"),
    ("Mobile data off by default", 'setting("mobile_data", 1) == 1', 'setting("mobile_data", 0) == 1'),
    ("hotspot's context touched", "if (S.tether) {", "if (false) {"),
    ("answered delay ignored", "S.retry_at = now_ms() + ms / TIME_SCALE;", "S.retry_at = now_ms();"),
    ("block ignored", "S.blocked = true; S.retry_at = 0;", "S.blocked = false; S.retry_at = 0;"),
    ("no reset on a registration or carrier change", "if (strcmp(key, S.key) || (allowed && !S.was_allowed)) {",
     "if (!S.key[0]) {"),
    ("drop retried at once", "if (!S.retry_at) S.retry_at = now + S.after_drop_ms;", "(void)0;"),
    ("stall threshold too high", "tx >= S.tx + STALL_SENT", "tx >= S.tx + 1000"),
    ("stall step 1 skipped", "if (S.stall_step == 1) run_step(RECONCILE);", "if (false) run_step(RECONCILE);"),
    ("received packets do not end a stall", "else if (rx != S.rx) S.stall_step = 0;", "else if (false) S.stall_step = 0;"),
    ("hung step not stopped", "kill(S.child, SIGKILL);", "(void)0;"),
    ("no service releases", "bool allowed = !hard_off && registered;",
     "bool allowed = !hard_off && registered; hard_off = hard_off || !registered;"),
    (WATCH, "created directories not watched", "if (errno != ENOENT || slash == directory) return false;", "return false;"),
    ("Wi-Fi gone during the linger keeps old servers", "S.retry_at = 0; S.stall_at = 0; S.stall_armed = false; S.promoted = false;",
     "S.retry_at = 0; S.stall_at = 0; S.stall_armed = false;"),
    ("SIM removal keeps the context", "S.sim != 1 ||", ""),
    ("terminate leaves the step", "else { S.stop = true; if (S.child) kill(S.child, SIGTERM); }",
     "else { S.stop = true; }"),
    ("roaming change not handed over", "if (S.roaming_seen >= 0 && S.roaming_seen != S.roaming_on && S.pid && !S.airplane)",
     "if (false)"),
    ("modem retry reset ignored", "if (S.blocked || S.retry_at) { note(\"modem retry count reset: trying again\");",
     "if (false) { note(\"modem retry count reset: trying again\");"),
    ("modem retry reset during an attempt lost", "if (strcmp(id, S.reset_id) && id[0] && S.reset_id[0]) S.reset_pending = true;",
     "if (strcmp(id, S.reset_id) && id[0] && S.reset_id[0] && !S.step) S.reset_pending = true;"),
    ("no-plan not told", 'return S.cause == NOT_SUBSCRIBED ? "no-plan"', 'return false ? "no-plan"'),
    ("state not published", "evaluate(); publish_state(); arm_timer();\n\twhile", "evaluate(); arm_timer();\n\twhile"),
    ("the step's lines lost", "dup2(log >= 0 ? log : null, 2);", "dup2(null, 2);"),
    ("the state file's directory watched while it is absent", "paths[i], i == STATE_WATCH);", "paths[i], false);"),
    ("the state file not watched once made", "S.watches[STATE_WATCH].file < 0 && !flip_file_watch_arm", "false && !flip_file_watch_arm"),
    (WATCH, "a replaced input not followed", "if (!failed && moved && !flip_file_watch_arm(w))", "if (false)"),
    (WATCH, "a created input not seen", "else if (event->len && !strcmp(event->name, w->name)) moved = true;", ";"),
    ("wakes while Wi-Fi carries traffic", "if (!S.state_exists) { S.linger_at = 0; return; }",
     "if (!S.state_exists) { S.linger_at = 0; S.retry_at = now + 50; return; }"),
]
PY = [
    # the network's last refusal, kept by flip-data for every caller (was flip-mobiled's own copy)
    (DATA, "a local refusal replaces the network's verdict",
     'return isinstance(entry, dict) and entry.get("cause") == NOT_SUBSCRIBED and entry.get("selection") == _selection()',
     "return False"),
    (DATA, "the verdict outlives another SIM", ' and entry.get("selection") == _selection()', ""),
    (DATA, "a local cause taken as the network's", "elif type(cause) is int and 0 < cause < 256:\n            kept[role]",
     "elif cause:\n            kept[role]"),
    (DATA, "a success keeps the old verdict", "if kept.pop(role, None) is None:", "if True:"),
    (DATA, "connect hands the raw cause", 'cause = NOT_SUBSCRIBED if refused_for_plan("default", failure) else failure.cause',
     "cause = failure.cause"),
    (DATA, "an attempt does not note the refusal", "            note_refusal(role, failure.cause)\n            raise",
     "            raise"),
    (CARRIER, "override keeps its own spelling", 'if baseline.get("apn"):\n                merged["apn"] = baseline["apn"]',
     'if False:\n                merged["apn"] = baseline["apn"]'),
    (DATA, "no main-table route", "if main:\n            run_ip(*route[:4]", "if False:\n            run_ip(*route[:4]"),
    (DATA, "servers taken while Wi-Fi is the route", "if other_default_route():\n        return False",
     "if False:\n        return False"),
    (DATA, "someone else's servers withdrawn", "    if _resolv_is_ours():\n        temporary", "    if True:\n        temporary"),
    (DATA, "main route left behind",
     'run_ip(prefix, "route", "del", "default", "dev", result["interface"], "metric", result["main_metric"], check=False)', "pass"),
    (DATA, "servers left behind", "        withdraw_dns()\n", "        pass\n"),
    (DATA, "modem suggestion ignored", "return failure.retry_ms                      # setModemSuggestedDelay",
     "pass"),
    (DATA, "modem never-retry ignored", "if failure.retry_ms == NEVER_RETRY:\n            return None",
     "if False:\n            return None"),
    (DATA, "carrier permanent list ignored", "return {FAIL_CAUSES[name] for name in names if name in FAIL_CAUSES}",
     "return BUILTIN_PERMANENT"),
    (DATA, "built-in permanent set ignored", "    if not isinstance(names, list):\n        return BUILTIN_PERMANENT",
     "    if not isinstance(names, list):\n        return set()"),
    (DATA, "maximum retries not enforced", "(not forever and retries + 1 > maximum)", "(False)"),
    (DATA, "randomization dropped", "return delay + (randomize(spread) if spread > 0 else 0)", "return delay"),
    (DATA, "no profile retried", "    except NoProfile:\n        delay = None", "    except NoProfile:\n        delay = 5000"),
    (DATA, "reconcile keeps old servers", 'if role == "default" and current.get("dns"):', "if False:"),
    (DATA, "resolver failure drops the context", "        if role == \"default\":\n            publish_dns(result)          # after",
     "        if False:\n            publish_dns(result)          # after"),
    (DATA, "cause not handed to the supervisor", 'return answer + (" %d" % cause if cause is not None else "")',
     "return answer"),
    (TOOL, "no data plan not told apart", "        sys.exit(3)", "        sys.exit(1)"),
    (HOTSPOT, "hotspot says no-data for a line without data",
     'raise Failed("no-plan" if self.sys.bearer_unsubscribed() else "no-data")', 'raise Failed("no-data")'),
    (WIFI_EVENT, "a disconnect keeps the address", ' rm -f "$RUN/network"\n release_address || klog', ' rm -f "$RUN/network"\n true || klog',
     ["tests.test_wifi_event"]),
    (DATA, "roaming switch not sent", 'request(f"AT+FLIPDATASETTINGS=1,{roaming},0")', 'request("AT+FLIPDATASETTINGS=1,0,0")'),
    (DATA, "modem retry count never reset", "        if fresh:\n            reset_modem_retry", "        if False:\n            reset_modem_retry"),
    (DATA, "modem retry count reset on every retry", 'up("default", fresh=retries == 0)', 'up("default", fresh=True)'),
    (DATA, "modem retry reset not told", '        print(f"flip-data: modem retry count reset for {apn}", file=sys.stderr)\n', ""),
    (DATA, "modem retry reset refusal not told", '        print(f"flip-data: modem retry count reset for {apn} refused: {error}", file=sys.stderr)\n', ""),
    (DATA, "modem retry reset sent as raw AT", "request(f'AT+FLIPDATARESET=\"{apn}\"')", "request(f'AT+EDRETRY=1,\"{apn}\"')"),
    (RETRY, "retry reset sent as the wrong request", "ril->request(53015,", "ril->request(53014,", ["tests.test_rild"]),
    (RILD, "modem retry reset indication not published", "if (code == 3059 && slot == 0) { data_retry_count_reset(); return; }",
     "", ["tests.test_rild"]),
    (RETRY, "an APN with a quote reaches the modem", "quoted[i] == '\"' || ", "", ["tests.test_rild"]),
    (DATA, "MMS gets the main route", 'dict(configure(active, role == "default"), owner=owner, role=role, **setting)',
     'dict(configure(active, True), owner=owner, role=role, **setting)'),
    # the stock shared-APN rule (DcTracker.checkForCompatibleDataConnection) and reference counting
    (DATA, "an active APN activated a second time", "    live = _live() if candidates else {}", "    live = {}"),
    (DATA, "any connection serves any role", 'else v["types"] & wanted == wanted', "else True"),
    (DATA, "tethering shares by types", 'if role == "dun" else v["types"]', 'if False else v["types"]'),
    (DATA, "a failed join leaves the main route", "                release_main(result)                    # nothing",
     "                pass                    # nothing"),
    (DATA, "a dropped connection is shared", 'if active and active.get("interface") == value.get("interface"):',
     "if value.get(\"interface\"):"),
    (DATA, "a shared connection released", "        if _sharing(role, result):", "        if False:"),
    (DATA, "the internet role's part kept on a shared release", "            release_main(result)\n            state.unlink(); return",
     "            state.unlink(); return"),
    (DATA, "a failed join clears the other role's table", 'configure(active, role == "default", shared=True)',
     'configure(active, role == "default")'),
    (DATA, "a shared drop flushed twice", 'clear_routes(previous, shared=previous.get("cid") in cleared)',
     "clear_routes(previous)"),
    (DATA, "a refresh forgets what the connection serves",
     'role == "default", bool(_sharing(role, previous))),\n                                  owner=owner, role=role, **kept)',
     'role == "default", bool(_sharing(role, previous))),\n                                  owner=owner, role=role)'),
    (DATA, "reconcile forgets what the connection serves", 'shared), owner=owner, role=role, **kept)',
     "shared), owner=owner, role=role)"),
    (DATA, "a stale address chosen as source", '        if source is not None:\n            route += ["src", str(source)]\n', ""),
    # The cellular links' router advertisements never route the phone
    (DATA, "the context's link keeps main-table router advertisements", "    cellular_ipv6(interface)            #",
     "    pass            #"),
    (DATA, "a policy failure ignored", "capture_output=True, text=True, check=True)", "capture_output=True, text=True)"),
    (DATA, "link-local IPv6 of the internet context not routed", "    if main and link_local:", "    if False:"),
    (DATA, "MMS routes link-local IPv6", "    if main and link_local:", "    if link_local:"),
    (DATA, "the last role keeps the other family's table",
     '    if not shared:\n        for prefix in FAMILIES:', '    if not shared:\n        for prefix in ("-4",):'),
    (CELLULAR, "the modem LAN link taken for cellular", "\"$1\"|''|*[!0-9]*) return 1", "\"$1\"|'') return 1",
     ["tests.test_cellular_ipv6"]),
    (CELLULAR, "router advertisements still route main", "accept_ra_rt_table=-$OFFSET", "accept_ra_rt_table=0",
     ["tests.test_cellular_ipv6"]),
    (CELLULAR, "source from another link", "use_oif_addrs_only=1; do", "use_oif_addrs_only=0; do",
     ["tests.test_cellular_ipv6"]),
    (CELLULAR, "a value not read back", '\t[ "$(cat "$1" 2>/dev/null)" = "$2" ]\n}', "\ttrue\n}",
     ["tests.test_cellular_ipv6"]),
    (CELLULAR, "the rule added on every run", '\tif ! ip -6 rule show', '\tif true || ip -6 rule show',
     ["tests.test_cellular_ipv6"]),
    (CELLULAR, "main flushed before the link has its own default", 'if [ -n "$(ip -6 route show', 'if [ -z "$(ip -6 route show',
     ["tests.test_cellular_ipv6"]),
    (CELLULAR, "a refused rule ignored", '|| { say "$link: rule not added"; return 1; }', "",
     ["tests.test_cellular_ipv6"]),
    (IMS, "IMS starts before the policy", '\t"$CELLULAR_IPV6" || log "cellular IPv6 policy incomplete"\n', "",
     ["tests.test_cellular_ipv6"]),
    (IMS, "a policy failure holds IMS back", '|| log "cellular IPv6 policy incomplete"', "|| return 1",
     ["tests.test_cellular_ipv6"]),
    (BOOT, "not applied at boot", "\tflip-cellular-ipv6 || echo", "\ttrue || echo", ["tests.test_cellular_ipv6"]),
]


def run(command, env=None, cwd=None):
    done = subprocess.run(command, capture_output=True, text=True, env=env, cwd=cwd, timeout=900)
    return done.returncode == 0


def daemon_suite(source):
    env = dict(os.environ, MOBILED_SOURCE=str(source))
    return run([sys.executable, "-B", str(ROOT / "tools/platform/mobile-data/test_mobiled.py")], env=env)


def python_suites(tree, modules=None):
    if modules:
        return run([sys.executable, "-B", "-m", "unittest", *modules], cwd=tree)
    return (run([sys.executable, "-B", "-m", "unittest", "tests.test_mobile_data", "tests.test_carrier",
                 "tests.test_data_profile"], cwd=tree) and
            run([sys.executable, "-B", str(Path(tree) / "tools/platform/hotspot/test_flip_hotspot.py")], cwd=tree) and
            run([sys.executable, "-B", str(Path(tree) / "tools/platform/mobile-data/test_data_verdict.py")], cwd=tree))


def c_mutant(entry):
    path, name, old, new = entry if len(entry) == 4 else (DAEMON, *entry)
    text = (ROOT / path).read_text()
    if text.count(old) != 1:
        return name, "not applied"
    with tempfile.TemporaryDirectory() as d:
        # the mutated copy keeps its relative includes resolvable: the original's layout, in miniature
        tree = Path(d)
        (tree / "tools/platform/mobile-data").mkdir(parents=True)
        (tree / "tools/platform/settings").mkdir(parents=True)
        (tree / "build/tools").mkdir(parents=True)
        (tree / "tools/platform/atomic-file").mkdir(parents=True)
        shutil.copy(ROOT / "tools/platform/settings/flip_read_setting.h", tree / "tools/platform/settings/")
        shutil.copy(ROOT / "tools/platform/atomic-file/flip_write_file.h", tree / "tools/platform/atomic-file/")
        shutil.copy(ROOT / "build/tools/flip-device-state.h", tree / "build/tools/")
        shutil.copy(ROOT / WATCH, tree / "build/tools/")
        shutil.copy(ROOT / DAEMON, tree / DAEMON)
        (tree / path).write_text(text.replace(old, new))
        return name, "survived" if daemon_suite(tree / DAEMON) else "killed"


def py_mutant(entry):
    path, name, old, new, *modules = entry
    text = (ROOT / path).read_text()
    if text.count(old) != 1:
        return name, "not applied"
    with tempfile.TemporaryDirectory() as d:
        tree = Path(d)
        for part in ("tests", "build/rootfs-overlay", "tools/platform/atomic-file", "tools/telephony",
                     "tools/platform/hotspot", "tools/platform/wifi", "build/tools"):
            shutil.copytree(ROOT / part, tree / part, symlinks=True,
                            ignore=shutil.ignore_patterns("__pycache__", "*.png", "captures"))
        (tree / path).write_text(text.replace(old, new))
        return name, "survived" if python_suites(tree, modules[0] if modules else None) else "killed"


def main():
    jobs = int(sys.argv[sys.argv.index("--jobs") + 1]) if "--jobs" in sys.argv else 2
    if not daemon_suite(ROOT / DAEMON) or not python_suites(ROOT):
        print("control FAILED"); return 1
    print("control passes")
    with ThreadPoolExecutor(jobs) as pool:
        results = list(pool.map(c_mutant, C)) + list(pool.map(py_mutant, PY))
    for name, verdict in results:
        print(f"{verdict:12s} {name}")
    killed = sum(v == "killed" for _, v in results)
    print(f"{len(results)} mutants ({len(C)} C, {len(PY)} Python), {killed} killed, "
          f"{sum(v == 'survived' for _, v in results)} survived, {sum(v == 'not applied' for _, v in results)} not applied")
    return 0 if killed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
