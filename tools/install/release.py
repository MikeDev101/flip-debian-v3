#!/usr/bin/env python3
"""The release this checkout is, for Settings > About phone > Software information and /etc/vortex-image: release.py

The tag (v1.2.0) when the checkout is exactly a tagged version. Anything else, also a tagged one with local changes,
is "Unreleased" with its commit, so that nothing can be taken for a release that is not one."""
import subprocess
import sys
from pathlib import Path


def describe(root, *options):
    done = subprocess.run(["git", "-C", str(root), "describe", "--tags", "--match", "v[0-9]*", *options],
                          capture_output=True, text=True, check=False)
    return done.stdout.strip() if done.returncode == 0 else ""


def release(root):
    tag = describe(root, "--exact-match", "--dirty=+")
    if tag and not tag.endswith("+"):
        return tag
    commit = describe(root, "--always", "--exclude", "*", "--abbrev=7", "--dirty=+")
    if not commit:
        sys.exit("release: %s is not a Git checkout" % root)
    return "Unreleased (%s)" % commit


if __name__ == "__main__":
    print(release(Path(__file__).resolve().parents[2]))
