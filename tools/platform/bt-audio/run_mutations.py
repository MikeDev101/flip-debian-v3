#!/usr/bin/python3 -B
"""Mutation pass for the Bluetooth SCO route (test_sco_route.py): each mutation breaks one stock rule in
build/tools/flip-audiod.c; the named checks must fail. It edits the tree it is in and restores the file after each
run: run it in a copy of the tree, never while that tree may be built or deployed.

    python3 -B tools/platform/bt-audio/run_mutations.py [NAME...]
"""
from pathlib import Path
import runpy
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
run = runpy.run_path(str(ROOT / "tools/acceptance/headset-routing/run_mutations.py"), run_name="mutations")["run"]
SUITE = ["python3", "-B", str(HERE / "test_sco_route.py")]
AUDIOD = "build/tools/flip-audiod.c"
MUTATIONS = [
    ("B1 BT_SCO announced before the codec", AUDIOD,
     '        result = hal_parameters(pairs);\n        snprintf(pairs, sizeof pairs, "%s%s%sbt_headset_nrec',
     '        result = hal_parameters("BT_SCO=on") || hal_parameters(pairs);\n'
     '        snprintf(pairs, sizeof pairs, "%s%s%sbt_headset_nrec', SUITE + ["-k", "test_the_link_is_announced"]),
    ("B2 no BT_SCO=on", AUDIOD, '        if (!result) result = hal_parameters("BT_SCO=on");\n', "",
     SUITE + ["-k", "test_the_link_is_announced"]),
    ("B3 wide band never told", AUDIOD, 'band[0] == \'w\' ? "on" : "off"', '"off"', SUITE + ["-k", "test_the_headset_class"]),
    ("B4 NREC inverted", AUDIOD, 'strcmp(nrec, "nrec") ? "off" : "on"', 'strcmp(nrec, "nrec") ? "on" : "off"',
     SUITE + ["-k", "Link"]),
    ("B5 every headset taken as a car kit", AUDIOD, "{0x10, 0x20, 0x40}", "{0x40, 0x40, 0x40}", SUITE + ["-k", "Link"]),
    ("B6 baseline ignores the link", AUDIOD, "return bluetooth && sco ? sco : jack ? jack : 1;",
     "return jack ? jack : 1;", SUITE + ["-k", "test_idle_keeps"]),
    ("B7 a link does not take a running call", AUDIOD, "if (call_device && call_route_to(sco)) result = -1;",
     "(void)0;", SUITE + ["-k", "CallFollows"]),
    ("B8 the end of the link leaves the call on the headset", AUDIOD,
     "if (in_call && (!call_device || sco_device(call_device)) && call_route_to(call_baseline(false))) result = -1;", "(void)0;",
     SUITE + ["-k", "test_a_link_during"]),
    ("B9 the end of the link goes to the loudspeaker memory", AUDIOD, "call_route_to(call_baseline(false))",
     "call_route_to(call_was_speaker ? 2 : call_baseline(false))", SUITE + ["-k", "test_a_link_takes_a_loudspeaker"]),
    ("B10 a wired unplug moves a Bluetooth call", AUDIOD, "if (call_device && (next || !sco_device(call_device)))",
     "if (call_device)", SUITE + ["-k", "WiredAndBluetooth"]),
    ("B11 a wired unplug ignores the link", AUDIOD, "call_was_speaker && !quiet() ? 2 : call_baseline(true)",
     "call_was_speaker && !quiet() ? 2 : 1", SUITE + ["-k", "test_a_wired_plug_takes"]),
    ("B12 voice stream on the headset", AUDIOD, "return sco_device(device) ? 6 : 0;", "return 0;",
     SUITE + ["-k", "Volume"]),
    ("B13 seven steps on the headset", AUDIOD, "int levels = sco_device(device) ? SCO_LEVELS : CALL_LEVELS;",
     "int levels = CALL_LEVELS;", SUITE + ["-k", "test_every_stored_value"]),
    ("B14 voice default on the headset", AUDIOD, "(sco_device(device) ? SCO_LEVEL_DEFAULT : CALL_LEVEL_DEFAULT)",
     "CALL_LEVEL_DEFAULT", SUITE + ["-k", "test_the_bluetooth_call_level"]),
    ("B15 modem not told of a stream change", AUDIOD, "if (level == modem_level && stream == modem_stream) return 0;",
     "if (level == modem_level) return 0;", SUITE + ["-k", "test_the_modem_is_told_again"]),
    ("B16 a refused parameter still uses the link", AUDIOD, "    if (device && !result) {", "    if (device) {",
     SUITE + ["-k", "Refusals"]),
    ("B17 names with a separator passed through", AUDIOD, '!strpbrk(name, ";=")', "1",
     SUITE + ["-k", "test_malformed"]),
    ("B18 loose spacing accepted", AUDIOD, "!strncmp(arguments, canonical, (size_t)used) &&", "",
     SUITE + ["-k", "test_malformed"]),
    ("B19 headset name dropped", AUDIOD, '*name ? "bt_headset_name=" : ""', '""', SUITE + ["-k", "test_the_headset_name"]),
]


def main():
    wanted = sys.argv[1:]
    lines = [run(*m) for m in MUTATIONS if not wanted or m[0].split()[0] in wanted]
    print("\n".join(lines))
    survived = [line for line in lines if not line.endswith("caught")]
    print(f"{len(lines) - len(survived)}/{len(lines)} mutations caught")
    return 1 if survived else 0


if __name__ == "__main__":
    sys.exit(main())
