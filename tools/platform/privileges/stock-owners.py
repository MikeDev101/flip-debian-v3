#!/usr/bin/env python3
"""Stock init's owners and modes for kernel files (/sys and /proc), as a table Debian applies at boot
(docs/platform/privileges.md). Stock's init runs `chown USER GROUP PATH` and `chmod MODE PATH` in its boot stages
(early-init .. boot) from the system and vendor files a normal boot reads (stock-identities.py's file set); a non-root daemon needs them as stock gives them (e.g. /sys/power/wake_lock radio:wakelock 0660). Each path's
final owner and mode after the stages, in stock's order (stage, then file order), is written; lines under a property
trigger are left out (listed in the header). /dev is mdev's (stock-devices.py) except binderfs, whose nodes no uevent
creates (applied by flip-binder after it mounts binderfs); /data and /mnt are made by our mount scripts.

  stock-owners.py > build/rootfs-overlay/usr/share/flip/stock-owners

Output, tab separated, sorted by path: path, uid (or -), gid (or -), mode (or -), stage, stock file. Applied by
usr/local/sbin/flip-stock-owners; test_stock_identities.py holds the table to the images."""
import argparse
import importlib.util
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
spec = importlib.util.spec_from_file_location("stock_identities", HERE / "stock-identities.py")
identities = importlib.util.module_from_spec(spec); spec.loader.exec_module(identities)
AID, Stock = identities.AID, identities.Stock
STAGES = ("early-init", "init", "late-init", "early-fs", "fs", "post-fs", "late-fs", "post-fs-data", "early-boot", "boot")
AREAS = ("/sys/", "/proc/", "/dev/binderfs")      # binderfs nodes come from no uevent: mdev never sees them


def system_init(image):
    text = subprocess.run(["debugfs", "-R", "cat /system/etc/init/hw/init.rc", str(image)], capture_output=True, text=True).stdout
    if not text:
        raise Stock(f"init.rc could not be read from {image}")
    return text


def operations(files):
    """[(stage index, file order, line order, op, args, file)] for the boot-stage chown/chmod lines; and the
    property-triggered ones as text."""
    ops, conditional = [], []
    for order, (name, text) in enumerate(files):
        trigger = None
        for number, raw in enumerate(text.splitlines()):
            line = raw.split("#", 1)[0].rstrip()
            if not line.strip():
                continue
            words = line.split()
            if not raw[:1].isspace():
                trigger = " ".join(words[1:]) if words[0] == "on" else None
                continue
            if trigger is None or words[0] not in ("chown", "chmod") or not words[-1].startswith(AREAS):
                continue
            if trigger in STAGES:
                ops.append((STAGES.index(trigger), order, number, words[0], words[1:], name))
            else:
                conditional.append(f"{name}: on {trigger}: {' '.join(words)}")
    return sorted(ops), conditional


def final(ops):
    """{path: [uid, gid, mode, stage, file]}: the last chown and the last chmod of each path."""
    paths = {}
    for stage, _, _, op, args, name in ops:
        entry = paths.setdefault(args[-1], ["-", "-", "-", STAGES[stage], name])
        if op == "chown":
            if len(args) not in (2, 3):
                raise Stock(f"{name}: chown {' '.join(args)}: unexpected form")
            owner = args[0]; group = args[1] if len(args) == 3 else None
            for word in (owner, group):
                if word is not None and word not in AID:
                    raise Stock(f"{name}: chown {' '.join(args)}: unknown Android id {word!r}")
            entry[0] = str(AID[owner])
            if group is not None:
                entry[1] = str(AID[group])
        else:
            if len(args) != 2 or not re.fullmatch(r"0?[0-7]{3,4}", args[0]):
                raise Stock(f"{name}: chmod {' '.join(args)}: unexpected form")
            entry[2] = args[0][-4:].rjust(4, "0")
        entry[3], entry[4] = STAGES[stage], name
    return paths


# our own modes over stock's (path: mode, why): stock's vibrator HAL writes these as their owner, system; our GUI writes
# them itself as a member of group system (docs/platform/privileges.md, "The GUI"), so the group may write too
OURS = {f"/sys/class/leds/vibrator/{name}": ("0664", "ours: the GUI (group system) drives the vibrator, as stock's "
                                               "vibrator HAL (system) does")
        for name in ("activate", "brightness", "duration", "state", "trigger")}


def with_ours(paths):
    for path, (mode, why) in OURS.items():
        entry = paths.setdefault(path, ["-", "-", "-", "boot", ""])
        entry[2], entry[4] = mode, why
    return paths


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--system", default=str(ROOT / "stock/system/system.img"))
    parser.add_argument("--vendor", default=str(ROOT / "stock/vendor/vendor.img"))
    args = parser.parse_args()
    try:
        files = sorted(identities.rc_files(Path(args.system), system=True).items())
        files += sorted(identities.rc_files(Path(args.vendor)).items())
        ops, conditional = operations(files)
        paths = with_ours(final(ops))
        print("# GENERATED by tools/platform/privileges/stock-owners.py from the stock system and vendor images.")
        print("# path\tuid\tgid\tmode\tstage\tstock file   (- = stock does not set it)")
        print(f"# Not applied: {len(conditional)} lines under a property trigger:")
        for line in conditional:
            print("#   " + line)
        for path in sorted(paths):
            print("\t".join([path] + paths[path]))
    except Stock as error:
        print(f"stock-owners: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
