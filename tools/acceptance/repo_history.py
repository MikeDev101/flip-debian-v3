"""Checks that compare with an earlier commit of this repository ("the unmodified version must fail") need that commit.
A clone with a fresh history (the public repository) does not hold it: there such a check is skipped, saying which
commit it needs, instead of failing on a missing object."""
import subprocess
import unittest


def has_commit(repo, commit):
    """Whether REPO holds COMMIT (a commit or a tree id, full or abbreviated)."""
    return subprocess.run(["git", "-C", str(repo), "cat-file", "-e", f"{commit}^{{tree}}"],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def needs_commit(repo, commit):
    """A unittest decorator (a test or a class): skipped when REPO does not hold COMMIT."""
    return unittest.skipUnless(has_commit(repo, commit),
                               f"compares with commit {commit} of this repository's history, which this clone does not hold")
