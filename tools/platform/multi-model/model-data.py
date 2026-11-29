#!/usr/bin/python3 -B
"""Every TCL Flip 2 family's own stock data for the one image (docs/audit/variants/frankenstein.md §3), read from
that family's own stock super. Nothing is typed in by hand and nothing comes from a dump tool's summary.

    model-data.py RUNTIME [--base SUPER] [--dumps DIR] [--props DIR] [--check-only]

RUNTIME is build/android-rt as extract-android-rt.sh leaves it (extracted from our phone's super, the base family).
sources.tsv (next to this file) names each family's newest stock super, relative to DIR (default FLIP_MODEL_DUMPS,
else ~/flip2-variants/dumps); the base family's is dump/super.img (or --base: the super RUNTIME was extracted from, which must be that build). For
each family:
  1. its properties the vendor stack and the modem read (KEYS; README §3), in Android 11 load order (system,
     system_ext, vendor, odm, product; later wins), into DIR/<family>.props (--props: the tracked copies);
  2. every vendor file RUNTIME ships whose stock content differs on that family, into
     RUNTIME/models/<family>/vendor/<same path>. flip-model mounts it over /opt/android/vendor at boot. Not overlaid:
     lib/modules and firmware (they pair with our one kernel, not with the model) and the tables merged below;
  3. the emergency number list (vendor/etc/ecc_list.xml): RUNTIME's becomes the union of every family's, since each
     entry names its networks (4058L's U.S. Cellular *272911 then works in every model).
Then everything made is compared with overlays.sha256 (tracked): any difference stops the build, so a fresh clone with
the same stock inputs makes the same files. --check-only reads and compares without writing anything.
Exit 0 done; 1 a stock input missing or unreadable, or a difference from overlays.sha256 (nothing half written:
the runtime is changed only after every family was read).
"""
import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
LPSUPER = ROOT / "tools/lpsuper.py"
KEYS = ("ro.product.model", "ro.product.device", "ro.build.version.incremental", "ro.vendor.tct.svn",
        "persist.vendor.disab2G", "ro.vendor.mtk_log_hide_gps", "ro.vendor.tct.custom.testsim.sbpid",
        "ro.product.publicname")   # the stock Bluetooth stack's name; our hotspot's default name (flip_device)
BUILD_PROPS = (("system", "/system/build.prop"), ("system", "/system/system_ext/build.prop"), ("vendor", "/build.prop"),
               ("vendor", "/odm/etc/build.prop"), ("product", "/build.prop"))
NOT_OVERLAID = ("lib/modules/", "firmware/", "etc/ecc_list.xml", "etc/vendor-apns-conf.xml")
ECC = "etc/ecc_list.xml"
ENTRY = re.compile(r'<EccEntry\b[^>]*/>')


def sources():
    """(family, build, role, super): base first, then each family's newest, then the older builds."""
    rows = []
    for line in (HERE / "sources.tsv").read_text().splitlines():
        if line and not line.startswith("#"):
            family, build, role, path = line.split("\t")
            rows.append((family, build, role, path))
    order = {"base": 0, "family": 1, "build": 2}
    return sorted(rows, key=lambda r: order[r[2]])


def debugfs(image, request, out=None):
    command = ["debugfs", "-R", request, str(image)]
    done = subprocess.run(command, capture_output=True)
    return done.stdout


class Super:
    """One stock super's vendor, system and product filesystems, extracted to a private temporary directory."""
    def __init__(self, path, work):
        self.images = {}
        for part in ("vendor", "system", "product"):
            image = work / f"{part}.img"
            subprocess.run([sys.executable, "-I", str(LPSUPER), "extract", str(path), part, str(image)], check=True,
                           capture_output=True)
            self.images[part] = image

    def read(self, part, path):
        return debugfs(self.images[part], f"cat {path}")

    def properties(self):
        values = {}
        for part, path in BUILD_PROPS:
            for line in self.read(part, path).decode("utf-8", "replace").splitlines():
                if "=" in line and not line.lstrip().startswith("#"):
                    key, value = line.split("=", 1)
                    values[key.strip()] = value.strip()
        if "ro.build.version.incremental" not in values:     # a dump whose system build.prop is unreadable (T408DL
            for part in ("vendor", "product"):              # KEE7: its inode is zeroed): the partitions' own id
                if values.get(f"ro.{part}.build.version.incremental"):
                    values["ro.build.version.incremental"] = values[f"ro.{part}.build.version.incremental"]; break
        for name in ("model", "device"):            # Android 11: ro.product.<partition>.<name>, the first set wins in
            for part in ("product", "odm", "vendor", "system_ext", "system"):   # ro.product.property_source_order
                if values.get(f"ro.product.{part}.{name}"):
                    values.setdefault(f"ro.product.{name}", values[f"ro.product.{part}.{name}"]); break
        return values


def props_text(family, build, values, base):
    date = values.get("ro.build.date.utc", "")
    when = datetime.fromtimestamp(int(date), timezone.utc).strftime("%Y-%m-%d") if date.isdigit() else "date unknown"
    lines = [f"# Stock properties the vendor stack and modem read, as the {family} ({values.get('ro.product.device', '?')}) "
             "stock firmware sets them",
             f"# (Android 11 load order: system, system_ext, vendor, odm, product; later wins). Source: build.prop files in "
             f"super, build {build} ({when}{', our development phone' if base else ''}), by tools/platform/multi-model/model-data.py.",
             "# Evidence for each key: tools/platform/multi-model/README.md section 3. Non-identifying build properties only."]
    lines += [f"{key}={values[key]}" for key in KEYS if key in values]
    return "\n".join(lines) + "\n"


def shipped(runtime):
    vendor = runtime / "vendor"
    for directory, _, files in os.walk(vendor):
        for name in sorted(files):
            path = Path(directory) / name
            if not path.is_symlink():
                yield path.relative_to(vendor).as_posix()


def ecc_union(texts):
    """The first list with every entry of the others added before its closing tag, each entry once."""
    base = texts[0]
    seen = {re.sub(r"\s+", " ", e) for e in ENTRY.findall(base)}
    added = []
    for text in texts[1:]:
        for entry in ENTRY.findall(text):
            key = re.sub(r"\s+", " ", entry)
            if key not in seen:
                seen.add(key); added.append(entry)
    if not added:
        return base
    close = base.rindex("</")
    return base[:close] + "".join(f"    {e}\n" for e in added) + base[close:]


def digest(data):
    return hashlib.sha256(data).hexdigest()


def main(arguments):
    parser = argparse.ArgumentParser()
    parser.add_argument("runtime")
    parser.add_argument("--dumps", default=os.environ.get("FLIP_MODEL_DUMPS", str(Path.home() / "flip2-variants/dumps")))
    parser.add_argument("--props")
    parser.add_argument("--base")
    parser.add_argument("--check-only", action="store_true")
    options = parser.parse_args(arguments)
    runtime = Path(options.runtime)
    files = list(shipped(runtime))
    made = {}                  # relative path under RUNTIME (or props/<family>.props) -> bytes
    ecc_texts = []
    props_of = {}              # family -> its newest build's KEYS values (what <family>.props serves)
    def current(family, rel):  # what a unit of FAMILY sees at REL before its own build's delta
        return made.get(f"models/{family}/vendor/{rel}") or (runtime / "vendor" / rel).read_bytes()
    with tempfile.TemporaryDirectory(prefix="model-data-") as tmp:
        for family, build, role, path in sources():
            source = Path(options.base or ROOT / path) if role == "base" else Path(options.dumps) / path
            if not source.is_file():
                print(f"model-data: {family} {build}: stock super {source} is missing (FLIP_MODEL_DUMPS); nothing changed",
                      file=sys.stderr)
                return 1
            work = Path(tmp) / f"{family}-{build}"; work.mkdir()
            stock = Super(source, work)
            values = stock.properties()
            if values.get("ro.build.version.incremental") != build:
                print(f"model-data: {source} is build {values.get('ro.build.version.incremental')}, not {build}; nothing changed",
                      file=sys.stderr)
                return 1
            ecc_texts.append(stock.read("vendor", "/" + ECC).decode())
            if role != "build":
                made[f"props/{family}.props"] = props_text(family, build, values, role == "base").encode()
                made[f"models/{family}/reference"] = (build + "\n").encode()
                props_of[family] = {k: values.get(k) for k in KEYS}
            else:                  # the keys this build serves otherwise (the modem reads the incremental and svn)
                delta = [f"{k}={values[k]}" for k in KEYS if k in values and values[k] != props_of[family].get(k)]
                made[f"models/{family}/builds/{build}/props"] = ("\n".join(delta) + "\n").encode() if delta else b""
            if role != "base":
                where = f"models/{family}/vendor/" if role == "family" else f"models/{family}/builds/{build}/vendor/"
                for rel in files:
                    if rel.startswith(NOT_OVERLAID):
                        continue
                    theirs = stock.read("vendor", "/" + rel)
                    if theirs and theirs != current(family, rel):
                        made[where + rel] = theirs
            shutil.rmtree(work)
    made[f"vendor/{ECC}"] = ecc_union(ecc_texts).encode()
    made["models/base"] = (sources()[0][0] + "\n").encode()     # flip-model: this family needs no overlay
    made = {k: v for k, v in made.items() if v or not k.endswith("/props")}      # a build that serves the same keys
    listing = "".join(f"{digest(data)}  {name}\n" for name, data in sorted(made.items()))
    expected = HERE / "overlays.sha256"
    if expected.exists() and expected.read_text() != listing:
        old = set(expected.read_text().splitlines()); new = set(listing.splitlines())
        for line in sorted(old ^ new)[:20]:
            print(("  expected " if line in old else "  made     ") + line, file=sys.stderr)
        print("model-data: the per-model data differs from tools/platform/multi-model/overlays.sha256; nothing changed",
              file=sys.stderr)
        return 1
    if options.check_only:
        print(f"model-data: {len(made)} files as overlays.sha256 says")
        return 0
    shutil.rmtree(runtime / "models", ignore_errors=True)
    first = {}                 # content -> where it was written first: a later copy is a symlink to it (85 of 211 MB)
    for name, data in sorted(made.items(), key=lambda item: ("/builds/" in item[0], item[0])):   # a family's own first
        if name.startswith("props/"):
            if options.props:
                Path(options.props, name[6:]).write_bytes(data)
            continue
        target = runtime / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if name.startswith("models/") and "/vendor/" in name and len(data) > 4096:
            key = digest(data)
            if key in first:   # absolute: under /opt/android/models, which the overlay over /opt/android/vendor never hides
                target.symlink_to("/opt/android/" + first[key]); continue
            first[key] = name
        inner = name.split("/vendor/", 1) if "/vendor/" in name else [name]
        mode = (runtime / "vendor" / inner[1]).stat().st_mode & 0o777 if name.startswith("models/") and len(inner) == 2 else 0o644
        target.write_bytes(data); target.chmod(mode)
    if not expected.exists():
        expected.write_text(listing)
        print("model-data: wrote overlays.sha256 (first run); commit it", file=sys.stderr)
    counts = {}
    for name in made:
        if name.startswith("models/") and "/vendor/" in name:
            key = name.split("/vendor/")[0][len("models/"):].replace("/builds/", " ")
            counts[key] = counts.get(key, 0) + 1
    print("model-data: " + ", ".join(f"{f} {n}" for f, n in sorted(counts.items())) + " files; emergency list: the union")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
