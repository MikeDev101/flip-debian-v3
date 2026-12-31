#!/usr/bin/env python3
"""The phone's own licence text, /usr/share/doc/flipian/copyright (tools/install/manifest.txt, a gen line): the first
entry of Settings > About phone > Legal info, where Debian's packages follow with their own copyright files.

It is NOTICE as it stands, then the project's LICENSE, then every licence file of this repository NOTICE names (a file
whose name says LICENSE, LICENCE, NOTICE or copyright; for a directory NOTICE names, such files in it), each once,
in the order NOTICE first names them, under the path NOTICE names it by. A named licence file that is not there
stops it: the phone never gets a text that points at something it does not hold.

    python3 tools/open-source/phone-notice.py > copyright
"""
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
LICENCE = re.compile(r"LICEN[CS]E|NOTICE|copyright")
PATH = re.compile(r"(?<![\w/.-])(?:[\w.-]+/)+[\w.-]*")


def tracked(root):
    """The repository's own files: never an untracked one (the stock firmware's directory is beside them)."""
    out = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, check=True)
    return set(out.stdout.decode().split("\0")) - {""}


def named(notice, root=ROOT):
    """The licence files NOTICE names, as (the path NOTICE gives, the file), in order of first mention."""
    found, missing, files = {}, [], tracked(root)
    for token in PATH.findall(notice):
        token = token.rstrip(".,;:")
        if token.endswith("/"):
            for name in sorted(f for f in files if f.startswith(token) and "/" not in f[len(token):]):
                if LICENCE.search(Path(name).name):
                    found.setdefault(name, root / name)
        elif LICENCE.search(Path(token).name):
            if token in files:
                found.setdefault(token, root / token)
            else:
                missing.append(token)
    if missing:
        raise SystemExit("phone-notice: NOTICE names licence files that are not here: " + ", ".join(missing))
    return list(found.items())


def section(title, text):
    return "\n\n%s\n%s\n%s" % (title, "-" * len(title), text.rstrip("\n") + "\n")


def build(root=ROOT, here=ROOT):
    notice = (here / "NOTICE").read_text(encoding="utf-8")
    out = notice.rstrip("\n") + "\n" + section("LICENSE", (here / "LICENSE").read_text(encoding="utf-8"))
    for title, path in named(notice, root):
        out += section(title, path.read_text(encoding="utf-8"))
    return out


if __name__ == "__main__":
    sys.stdout.write(build())
