"""A contacts save cut short (power cut, crash) leaves its temporary "contacts.XXXXXX": a copy of the book as it was,
perhaps holding a contact deleted since (found on the phone by contacts_power_cut). The next save sweeps
every such regular file older than a minute, under its publication lock; a fresh one (a live writer's), a link and
any other name are left. The library built for the host; a book saved through it."""
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "tools/ux/contacts"
SAVER = r"""
#include "contacts.h"
#include <stdio.h>
int main(int argc, char **argv) {
    (void)argc; fc_book *b = fc_open(argv[1]); if (!b) return 1;
    fc_contact c = {0}; snprintf(c.name, sizeof c.name, "Sam Test"); c.n_numbers = 1;
    snprintf(c.numbers[0].number, sizeof c.numbers[0].number, "5550100"); c.numbers[0].type = 'M';
    if (!fc_add(b, &c)) return 2;
    return fc_save(b) ? 3 : 0;
}
"""


class StaleTemporary(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        (self.dir / "saver.c").write_text(SAVER)
        subprocess.run(["gcc", "-O2", "-Wall", "-Werror", "-I", str(SRC), "-o", str(self.dir / "saver"),
                        str(self.dir / "saver.c"), str(SRC / "contacts.c")], check=True)
        self.book = self.dir / "contacts"

    def leftover(self, name, age):
        path = self.dir / name
        path.write_text("FLIPCONTACTS 1\nN 1\n")
        then = time.time() - age
        os.utime(path, (then, then))
        return path

    def test_the_next_save_sweeps_an_old_leftover_and_nothing_else(self):
        stale = self.leftover("contacts.Ab3dE9", 3600)                # an hour old: a cut-short save's
        fresh = self.leftover("contacts.Zz9yX8", 5)                   # seconds old: a writer at work
        other = self.leftover("contacts.bak", 3600)                   # not mkstemp's shape (six letters or digits)
        short = self.leftover("contacts.Ab3dE", 3600)                 # five, not six
        foreign = self.leftover("notes.Ab3dE9", 3600)                 # another file's
        (self.dir / "contacts.Ln4kQ2").symlink_to(stale)               # a link: never followed or removed
        done = subprocess.run([str(self.dir / "saver"), str(self.book)])
        self.assertEqual(done.returncode, 0)
        self.assertFalse(stale.exists())
        for kept in (fresh, other, short, foreign):
            self.assertTrue(kept.exists(), kept.name)
        self.assertTrue((self.dir / "contacts.Ln4kQ2").is_symlink())
        self.assertIn("Sam Test", self.book.read_text())


if __name__ == "__main__":
    unittest.main()
