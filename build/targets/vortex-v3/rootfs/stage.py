#!/usr/bin/env python3
"""The Vortex V3 root filesystem's manifest and package lock, through the TCL image's own installer.

  stage.py packages                 the Debian packages, comma separated
  stage.py snapshot                 the Debian snapshot every package comes from
  stage.py sources                  its apt source lines
  stage.py stage ROOT BUILT INPUTS MODULES   put the manifest's files into ROOT. CARRIER_SETTINGS=no in the environment:
                                    without the stock firmware's carrier settings (build-rootfs.sh)
  stage.py commands                 the manifest's run lines, for the target
  stage.py lock-check               `dpkg-query -W -f '${Package} ${Version} ${Architecture}\\n'` on stdin: exit 1 naming
                                    every difference from debian-arm64.lock
  stage.py lock                     the same input, printed as a new debian-arm64.lock
"""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
MANIFEST, LOCK = HERE / "manifest.txt", HERE / "debian-arm64.lock"
sys.path.insert(0, str(REPO / "tools/install"))
import install


CARRIERS = "tools/telephony/carrierconfig/stock"


def resolver(built, inputs, modules):
    roots = {"@built": Path(built), "@inputs": Path(inputs), "@modules": Path(modules)}

    def resolve(source):
        if source == CARRIERS and os.environ.get("CARRIER_SETTINGS") == "no":
            return HERE / "no-carrier-settings"
        head, _, rest = source.partition("/")
        return roots[head] / rest if head in roots else REPO / source
    return resolve


def main(argv):
    if argv == ["packages"]:
        print(",".join(install.packages(MANIFEST)))
    elif argv == ["snapshot"]:
        print(install.debian_lock(LOCK)[0][0])
    elif argv == ["sources"]:
        print("\n".join(install.snapshot_sources(install.debian_lock(LOCK)[0])))
    elif len(argv) == 5 and argv[0] == "stage":
        install.stage(argv[1], install.plan(resolve=resolver(*argv[2:]), manifest=MANIFEST))
    elif argv == ["commands"]:
        sys.stdout.write(install.commands(MANIFEST))
    elif argv == ["lock-check"]:
        differences = install.lock_differences(sys.stdin.read(), LOCK)
        if differences:
            sys.exit("the packages differ from debian-arm64.lock:\n  " + "\n  ".join(differences))
    elif argv == ["lock"]:
        header = [line for line in LOCK.read_text().splitlines() if line.startswith(("#", "snapshot "))]
        rows = ["%s %s %s" % (name, *what) for name, what in sorted(install.installed(sys.stdin.read()).items())]
        print("\n".join(header + rows))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except install.ManifestError as error:
        sys.exit("stage.py: %s" % error)
