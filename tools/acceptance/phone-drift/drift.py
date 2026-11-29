#!/usr/bin/env python3
"""Phone drift audit: does the phone hold exactly what a from-scratch build of this checkout installs?

Expected = tools/install/manifest.txt, through the same plan build/configure-rootfs.sh and tools/flip-deploy.sh
install from (so the build outputs must exist), and its Debian packages with their dependency closure.
Actual = one read-only ssh call: mode and sha256 of every regular file and symbolic link under ROOTS and of every
planned path outside them, which package owns each file under ROOTS, dpkg --verify of those packages, the
installed packages, and the bytecode tag of the phone's Python.

Drift (exit status 1; every path is listed):
  differs   same path, other content          mode      same content, other permissions
  link      symbolic link to another target   missing   planned, absent on the phone
  unknown   under ROOTS, produced by nothing tracked (hand-placed, test leftover)
  modified  a package file changed on the phone (dpkg --verify)
  bytecode  .pyc for another Python than the phone's (deployed from a host)
  package-missing   a manifest package is not installed
  package-extra     installed, but neither a manifest package nor needed by one (installed by hand)
Not drift (counted): match, package (owned by a package, unmodified), state (written by the phone itself: the
manifest's state lines name the writer), cache (bytecode the phone's own Python wrote).

Usage: drift.py [--json OUT] [--save-listing FILE | --listing FILE]   (the phone over USB; never writes to it)
       drift.py --print-script     the read-only listing script; run it anywhere, e.g. in a built image:
                                   drift.py --print-script | sudo chroot build/rootfs /bin/sh > L; drift.py --listing L
"""
import argparse, hashlib, json, re, shlex, subprocess, sys
from pathlib import Path

R = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(R / "tools/install"))
import install  # noqa: E402

# The log directories are scanned too: every file there needs a writer (a state line), so a hand experiment's
# leftover log is drift like any other hand-placed file.
ROOTS = ["/usr/local", "/opt/android", "/usr/share/flip", "/usr/share/doc", "/etc/init.d", "/etc/flip", "/etc/runit",
         "/etc/sv", "/var/log", "/state/logs"]
DRIFT = ("differs", "mode", "link", "missing", "unknown", "modified", "bytecode", "package-missing",
         "package-extra", "partition")
FINE = ("match", "package", "state", "cache")
VERIFY = re.compile(r"^\S+\s+(?:c\s+)?(/.*?)(?: \(.*\))?$")


def under_roots(path):
    return any(path == r or path.startswith(r + "/") for r in ROOTS)


def phone_script(extra):
    """Read-only shell for the phone: sections @python @modes @sha @links @owned @verify @packages."""
    roots = " ".join(shlex.quote(r) for r in ROOTS)
    files = " ".join(shlex.quote(p) for p in extra)
    pattern = "|".join(re.escape(r) for r in ROOTS)
    return f"""set -u
echo "@python $(python3 -c 'import sys; print(sys.implementation.cache_tag)' 2>/dev/null)"
list() {{ for r in {roots}; do [ -d "$r" ] && find "$r" -xdev "$@"; done
         for p in {files}; do [ -e "$p" ] || [ -L "$p" ] && find "$p" -maxdepth 0 "$@"; done; }}
echo @modes; list -type f -printf '%m\\t%p\\n'
echo @sha; list -type f -print0 | xargs -0 -r sha256sum
echo @links; list -type l -printf '%p\\t%l\\n'
echo @owned; owned=$(cd /var/lib/dpkg/info && for f in *.list; do grep -E '^({pattern})/' "$f" | sed "s|^|${{f%.list}}\\t|"; done)
printf '%s\\n' "$owned"
echo @verify; owners=$(printf '%s\\n' "$owned" | cut -f1 | sort -u); [ -z "$owners" ] || dpkg --verify $owners 2>/dev/null
echo @packages; dpkg-query -W -f '${{db:Status-Abbrev}}\\t${{Package}}\\t${{Essential}}\\t${{Priority}}\\t${{Pre-Depends}}, ${{Depends}}\\t${{Provides}}\\n'
"""


def parse(listing):
    """The phone's answer -> dict of sections."""
    out = {"python": "", "files": {}, "links": {}, "owned": {}, "verify": set(), "packages": {}}
    modes = {}
    section = None
    for line in listing.splitlines():
        if line.startswith("@"):
            section, _, value = line[1:].partition(" ")
            if section == "python":
                out["python"] = value.strip()
            continue
        if not line.strip():
            continue
        fields = line.split("\t")
        if section == "modes" and len(fields) == 2:
            modes[fields[1]] = int(fields[0], 8)
        elif section == "sha" and "  " in line:
            digest, _, path = line.partition("  ")
            out["files"][path] = (modes.get(path, -1), digest)
        elif section == "links" and len(fields) == 2:
            out["links"][fields[0]] = fields[1]
        elif section == "owned" and len(fields) == 2:
            out["owned"][fields[1]] = fields[0].split(":")[0]
        elif section == "verify" and VERIFY.match(line):
            out["verify"].add(VERIFY.match(line).group(1))   # "??5?????? c /etc/init.d/x", "missing     /x (why)"
        elif section == "packages" and len(fields) == 6 and fields[0].startswith("ii"):
            out["packages"][fields[1]] = fields[2:]       # essential, priority, depends, provides
    return out


def closure(requested, packages):
    """Installed packages the build needs: the requested ones, Essential/required, and their dependencies."""
    providers = {}
    for name, (_, _, _, provides) in packages.items():
        for virtual in filter(None, (p.strip().split(" ")[0] for p in provides.split(","))):
            providers.setdefault(virtual, []).append(name)
    todo = [n for n in requested if n in packages]
    todo += [n for n, (essential, priority, _, _) in packages.items() if essential == "yes" or priority == "required"]
    needed = set()
    while todo:
        name = todo.pop()
        if name in needed:
            continue
        needed.add(name)
        for group in packages[name][2].split(","):
            for alternative in group.split("|"):
                dep = alternative.strip().split(" ")[0].split(":")[0]
                todo += [n for n in ([dep] if dep in packages else []) + providers.get(dep, [])]
    return needed


def classify(items, states, requested, phone):
    result = {k: [] for k in DRIFT + FINE}
    for path, (mode, digest) in sorted(phone["files"].items()):
        item = items.get(path)
        if item and item.kind == "link":
            result["differs"].append((path, "a file here, planned a link (%s)" % item.origin))
        elif item and item.kind == "file":
            if install.digest(item) != digest:
                result["differs"].append((path, item.origin))
            elif item.mode != mode:
                result["mode"].append((path, "%04o here, %04o planned (%s)" % (mode, item.mode, item.origin)))
            else:
                result["match"].append((path, ""))
        elif path.endswith(".pyc"):
            ok = phone["python"] and path.endswith(phone["python"] + ".pyc")
            result["cache" if ok else "bytecode"].append((path, ""))
        elif any(rx.match(path) for rx, _ in states):
            result["state"].append((path, next(w for rx, w in states if rx.match(path))))
        elif path in phone["owned"]:
            kind = "modified" if path in phone["verify"] else "package"
            result[kind].append((path, phone["owned"][path]))
        else:
            result["unknown"].append((path, ""))
    for path, target in sorted(phone["links"].items()):
        item = items.get(path)
        if item and item.kind == "link":
            result["match" if item.target == target else "link"].append((path, "-> %s, planned %s" % (target, item.target)))
        elif item and item.kind == "file":
            result["differs"].append((path, "a link here (-> %s), planned a file (%s)" % (target, item.origin)))
        elif any(rx.match(path) for rx, _ in states):
            result["state"].append((path, next(w for rx, w in states if rx.match(path))))
        elif path not in phone["owned"]:
            result["unknown"].append((path, "-> " + target))
    for path, item in sorted(items.items()):
        if item.kind != "dir" and path not in phone["files"] and path not in phone["links"]:
            result["missing"].append((path, item.origin))
    installed = phone["packages"]
    result["package-missing"] = [(n, "") for n in requested if n not in installed]
    needed = closure(requested, installed)
    result["package-extra"] = [(n, "") for n in sorted(installed) if n not in needed]
    return {kind: sorted(found) for kind, found in result.items()}


# the boot images built from this tree (build/mkboot.sh), byte for byte on the phone's partitions
PARTITIONS = (("boot", R / "build/out/flip-boot.img"), ("recovery", R / "build/out/flip-rescue.img"))


def partitions():
    """[(partition, note)] for each of PARTITIONS whose first len(image) bytes on the phone are not the image."""
    found = []
    for name, image in PARTITIONS:
        if not image.exists():
            found.append((name, "no build/out image to compare (build/build-all.sh)"))
            continue
        size = image.stat().st_size
        want = hashlib.sha256(image.read_bytes()).hexdigest()
        out = subprocess.run([str(R / "tools/flip"), "ssh",
                              f"for u in /sys/class/block/*/uevent; do grep -q '^PARTNAME={name}$' $u && "
                              f"head -c {size} /dev/$(basename $(dirname $u)) | sha256sum; done; true"],
                             capture_output=True, text=True, timeout=600).stdout.split()
        if not out:
            found.append((name, "partition not read"))
        elif out[0] != want:
            found.append((name, "differs from " + str(image.relative_to(R))))
    return found


def report(result):
    for kind in DRIFT:
        if result[kind]:
            print("== %s: %d" % (kind, len(result[kind])))
            for path, note in result[kind]:
                print("   %s%s" % (path, "   " + note if note else ""))
    print("== fine: " + ", ".join("%s %d" % (k, len(result[k])) for k in FINE))
    total = sum(len(result[k]) for k in DRIFT)
    print("== drift: %d" % total)
    return 1 if total else 0


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--json")
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--listing", help="read the phone's answer from this file instead of the phone")
    group.add_argument("--save-listing", help="also keep the phone's answer in this file")
    group.add_argument("--print-script", action="store_true", help="print the read-only listing script and stop")
    args = ap.parse_args(argv)
    try:
        items = install.plan()
    except install.ManifestError as error:
        sys.exit("drift.py: %s" % error)
    extra = sorted(p for p, item in items.items() if item.kind != "dir" and not under_roots(p))
    if args.print_script:
        sys.stdout.write(phone_script(extra))
        return 0
    if args.listing:
        listing = Path(args.listing).read_text()
    else:
        out = subprocess.run([str(R / "tools/flip"), "ssh", phone_script(extra)], capture_output=True, text=True,
                             timeout=900)
        if "@packages" not in out.stdout:
            sys.exit("phone unreachable or listing incomplete: " + out.stderr.strip())
        listing = out.stdout
        if args.save_listing:
            Path(args.save_listing).write_text(listing)
    result = classify(items, install.state_patterns(), install.packages(), parse(listing))
    result["partition"] = [] if args.listing else partitions()
    if args.json:
        Path(args.json).write_text(json.dumps(result, indent=1))
    return report(result)


if __name__ == "__main__":
    sys.exit(main())
