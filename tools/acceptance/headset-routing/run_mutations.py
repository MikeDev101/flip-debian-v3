#!/usr/bin/python3 -B
"""Mutation pass for wired headset routing: each mutation breaks one stock rule in the production code; the named check must fail.
The file is restored after each run (also on error or Ctrl-C). Run alone: it edits the tree it is in.

    python3 -B tools/acceptance/headset-routing/run_mutations.py [NAME...]
"""
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SUITE = ["python3", "-B", str(HERE / "test_headset_routing.py")]
UI = [str(HERE / "run-ui-headset.sh")]
AUDIOD = "build/tools/flip-audiod.c"
MUTATIONS = [
    ("A1 headphones taken for a headset", "build/tools/flip-jack.h",
     "case 1u << SW_HEADPHONE_INSERT: return FLIP_JACK_HEADPHONE;", "case 1u << SW_HEADPHONE_INSERT: return FLIP_JACK_HEADSET;",
     SUITE + ["-k", "test_stock_switch"]),
    ("A2 line-out mixture counted as a headset", "build/tools/flip-jack.h",
     "    default: return FLIP_JACK_NONE;", "    default: return switches & (1u << SW_MICROPHONE_INSERT) ? FLIP_JACK_HEADSET : FLIP_JACK_NONE;",
     SUITE + ["-k", "test_stock_switch"]),
    ("A3 switches applied before the report ends", AUDIOD,
     "switches = e->value ? switches | 1u << e->code : switches & ~(1u << e->code);",
     "{ switches = e->value ? switches | 1u << e->code : switches & ~(1u << e->code); jack_switches = switches; jack_set(flip_jack_device(switches)); }",
     SUITE + ["-k", "test_a_report_counts"]),
    ("A4 no pause on unplug", AUDIOD,
     "if (media && !paused) { paused = 1;", "if (0) { paused = 1;", SUITE + ["-k", "Media"]),
    ("A5 rerouted while paused", AUDIOD,
     "            if (hold) continue;\n", "", SUITE + ["-k", "test_media_plays_on_the_headset"]),
    ("A6 ring only on the headset", AUDIOD,
     ": wired ? 2 | wired : sound == SOUND_PREVIEW", ": wired ? wired : sound == SOUND_PREVIEW", SUITE + ["-k", "Sonification"]),
    ("A7 media on the loudspeaker with a headset in", AUDIOD,
     "int device = sound == SOUND_MEDIA ? (wired ? wired : route)", "int device = sound == SOUND_MEDIA ? route",
     SUITE + ["-k", "Media"]),
    ("A8 notification not attenuated", AUDIOD,
     "(p->sound == SOUND_NOTIFICATION && (device & 12) ? 501 : 1000)", "1000", SUITE + ["-k", "test_a_notification"]),
    ("A9 quiet mode ignored with a headset", AUDIOD,
     "if ((device & 2) && quiet()) device = wired ? wired : 1;", "if ((device & 2) && quiet()) device = wired ? 2 | wired : 1;",
     SUITE + ["-k", "test_quiet_mode_keeps"]),
    ("A10 recording ignores the headset microphone", AUDIOD,
     "== 4 ? 0x80000010u : 0x80000004u;", "== 4 ? 0x80000004u : 0x80000004u;", SUITE + ["-k", "Recording"]),
    ("A11 unplugged call always to the earpiece", AUDIOD,
     "call_route_to(next ? next : call_was_speaker && !quiet() ? 2 : call_baseline(true))", "call_route_to(next ? next : 1)",
     SUITE + ["-k", "test_a_loudspeaker_call"]),
    ("A12 loudspeaker call stays put on plug-in", AUDIOD,
     "if (call_device && (next || !sco_device(call_device)))", "if (call_device && call_device != 2 && (next || !sco_device(call_device)))",
     SUITE + ["-k", "test_a_loudspeaker_call"]),
    ("A13 a new call keeps the last call's loudspeaker memory", AUDIOD,
     "        if (!result || !speaker) call_was_speaker = speaker;", "        if (!result && speaker) call_was_speaker = 1;",
     SUITE + ["-k", "test_leaving"]),
    ("A14 quiet mode unplugs onto the loudspeaker", AUDIOD,
     "call_was_speaker && !quiet() ? 2 : call_baseline(true)", "call_was_speaker ? 2 : call_baseline(true)", SUITE + ["-k", "test_quiet_mode_never"]),
    ("A15 receiver ignores the headset", AUDIOD,
     "int result = call_route_to(speaker ? 2 : call_baseline(true));", "int result = call_route_to(speaker ? 2 : 1);",
     SUITE + ["-k", "Calls"]),
    ("E1 call hook re-routes a headset call", "build/rootfs-overlay/usr/local/sbin/flip-call-event",
     r'in_call = not status.returncode and re.search(r"\bcall=[1-9][0-9]*\b"', r'in_call = not status.returncode and re.search(r"\bcall=[12]\b"',
     ["python3", "-B", "-m", "unittest", "tests.test_call_audio_event"]),
    ("G1 lid ends a headset call", "build/gui/apps.c",
     "(call_ringing() || !shell_headset() || call_speaker)", "(true)", UI),
    ("G2 long and short presses swapped", "build/gui/apps.c",
     "if (long_press) call_hangup(call_page); else call_answer(call_page);",
     "if (!long_press) call_hangup(call_page); else call_answer(call_page);", UI),
    ("G3 no Headset softkey", "build/gui/apps.c", '(shell_headset()?"Headset":"Earpiece")', '"Earpiece"', UI),
    ("G4 call screen never asks the owner", "build/gui/apps.c",
     "\tcall_softkeys();\n\tcall_route_refresh();\n}", "\tcall_softkeys();\n}", UI),
    ("G5 viewer keeps playing after an unplug", "build/gui/media.c",
     "    if (jack) return;\n    media_inline_stop();", "    return;\n    media_inline_stop();", UI),
    ("G6 status bar ignores 4-pole headsets", "build/gui/shell.c",
     "int next = flip_jack_device(switch_bits);", "int next = switch_bits & (1u << SW_HEADPHONE_INSERT) ? 8 : 0;", UI),
    ("G7 wrong stock icon", "build/gui/shell.c",
     "jack == FLIP_JACK_HEADSET ? &stock_headset_mic_icon : &stock_headset_icon",
     "&stock_headset_icon", UI),
    ("G8 button not cancelled by an unplug", "build/gui/shell.c",
     "\tif (!jack) hook_cancel();", "\t;", UI),
    ("G9 long press acted on release only", "build/gui/shell.c",
     "if (hook_down && !hook_long) { hook_long = true; apps_hook_key(true); }", "(void)0;", UI),
]


def run(name, path, old, new, command):
    target = ROOT / path
    original = target.read_text()
    if original.count(old) != 1:
        return f"{name}: SETUP ({old!r} found {original.count(old)} times)"
    target.write_text(original.replace(old, new))
    try:
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=900)
    finally:
        target.write_text(original)
    return f"{name}: {'caught' if result.returncode else 'SURVIVED'}"


def main():
    wanted = sys.argv[1:]
    lines = [run(*m) for m in MUTATIONS if not wanted or m[0].split()[0] in wanted]
    print("\n".join(lines))
    survived = [line for line in lines if not line.endswith("caught")]
    print(f"{len(lines) - len(survived)}/{len(lines)} mutations caught")
    return 1 if survived else 0


if __name__ == "__main__":
    sys.exit(main())
