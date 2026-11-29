"""flip-contacts speed: the speed-dial keys in use, "KEY<TAB>ID<TAB>INDEX" a line, and never a name or a number (a
journey reads it to leave the person's keys alone). A book is made through the library itself (fc_add_contact,
fc_speed_set, fc_save) and the tool built for the host."""
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "tools/ux/contacts"
MAKER = r"""
#include "contacts.h"
#include <stdio.h>
int main(int argc, char **argv) {
    (void)argc; fc_book *b = fc_open(argv[1]); if (!b) return 1;
    fc_contact a = {0}, z = {0};
    snprintf(a.name, sizeof a.name, "Alex Test"); a.n_numbers = 2;
    snprintf(a.numbers[0].number, sizeof a.numbers[0].number, "5550100"); a.numbers[0].type = 'M';
    snprintf(a.numbers[1].number, sizeof a.numbers[1].number, "5550101"); a.numbers[1].type = 'W';
    snprintf(z.name, sizeof z.name, "Zed Test"); z.n_numbers = 1;
    snprintf(z.numbers[0].number, sizeof z.numbers[0].number, "5550199"); z.numbers[0].type = 'M';
    uint32_t ia = fc_add(b, &a), iz = fc_add(b, &z);
    if (!ia || !iz || fc_speed_set(b, 2, iz, 0) || fc_speed_set(b, 9, ia, 1)) return 2;
    printf("%u %u\n", ia, iz);
    return fc_save(b) ? 3 : 0;
}
"""


class Speed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        out = Path(cls.tmp.name)
        (out / "maker.c").write_text(MAKER)
        for name, sources in (("maker", [out / "maker.c", SRC / "contacts.c"]),
                              ("flip-contacts", [SRC / "flip-contacts.c", SRC / "contacts.c"])):
            subprocess.run(["gcc", "-O2", "-Wall", "-Wextra", "-Werror", "-I", str(SRC), "-o", str(out / name),
                            *map(str, sources)], check=True)
        cls.book = out / "contacts"
        made = subprocess.run([str(out / "maker"), str(cls.book)], capture_output=True, text=True)
        assert made.returncode == 0, made
        cls.ids = made.stdout.split()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_tool(self, *args, book=None):
        return subprocess.run([str(Path(self.tmp.name) / "flip-contacts"), *args], capture_output=True, text=True,
                              env={"FLIP_CONTACTS": str(book or self.book)})

    def test_lists_the_keys_in_use_only(self):
        done = self.run_tool("speed")
        self.assertEqual(done.returncode, 0, done.stderr)
        ia, iz = self.ids
        self.assertEqual(done.stdout, f"2\t{iz}\t0\n9\t{ia}\t1\n")

    def test_never_a_name_or_a_number(self):
        out = self.run_tool("speed").stdout
        for private in ("Alex", "Zed", "555"):
            self.assertNotIn(private, out)

    def test_an_empty_book_lists_nothing(self):
        done = self.run_tool("speed", book=Path(self.tmp.name) / "empty")
        self.assertEqual((done.returncode, done.stdout), (0, ""))


if __name__ == "__main__":
    unittest.main()
