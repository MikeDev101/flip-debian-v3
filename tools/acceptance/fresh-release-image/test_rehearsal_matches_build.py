#!/usr/bin/python3 -B
"""The release rehearsal builds the native tools the way the phone gets them: it reads each tool's sources and
flags from build/build-native.sh (rehearse.arm_targets) instead of repeating them. Checked here: every tool the
rehearsal names has a compile line there, every source of it is in the rehearsal's tracked-source list, and a
recipe that loses a line is refused. (2026-11-20: a copied recipe had lost sntp.c of flip-nitz and -pedantic of
flip-contacts.)

    python3 -B tools/acceptance/fresh-release-image/test_rehearsal_matches_build.py"""
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
import rehearse


class OneRecipe(unittest.TestCase):
    def test_every_rehearsed_tool_comes_from_the_native_build_script(self):
        targets = {name: (kind, flags, sources) for name, kind, flags, sources in rehearse.arm_targets(ROOT)}
        self.assertEqual(tuple(targets), rehearse.ARM_TOOLS)
        script = (ROOT / rehearse.NATIVE_BUILD).read_text()
        for name, (kind, flags, sources) in targets.items():
            with self.subTest(tool=name):
                self.assertIn(kind, ("static", "shared")); self.assertTrue(sources)
                for source in sources:
                    self.assertTrue((ROOT / source).is_file(), source)
                self.assertIn(f"-o tools/{name} ", script)
        self.assertEqual(targets["flip-nitz"][2], ["tools/telephony/nitz/flip-nitz.c", "tools/telephony/nitz/nitz.c", "tools/telephony/nitz/sntp.c"])
        self.assertIn("-pedantic", targets["flip-contacts"][1])
        self.assertEqual(targets["libflip-atomic.so"][0], "shared")
        self.assertNotIn("-static", targets["fbkeys"][1]); self.assertNotIn("-fPIC", targets["libflip-atomic.so"][1])

    def test_every_source_is_in_the_tracked_list(self):
        lists = [value for value in vars(rehearse).values() if isinstance(value, tuple) and value and
                 all(isinstance(item, str) for item in value) and "tools/telephony/nitz/nitz.c" in value]
        self.assertEqual(len(lists), 1, "the rehearsal's source list was not found")
        for name, _, _, sources in rehearse.arm_targets(ROOT):
            for source in sources:
                self.assertIn(source, lists[0], f"{name}: {source} is compiled but not in the source list")

    def test_a_script_without_a_tool_is_refused(self):
        with tempfile.TemporaryDirectory(prefix="flip-recipe-") as tmp:
            tree = Path(tmp); (tree / "build").mkdir()
            script = (ROOT / rehearse.NATIVE_BUILD).read_text().splitlines()
            (tree / rehearse.NATIVE_BUILD).write_text("\n".join(line for line in script if "-o tools/flip-nitz " not in line))
            with self.assertRaisesRegex(rehearse.RehearsalError, "flip-nitz"):
                rehearse.arm_targets(tree)


if __name__ == "__main__":
    unittest.main()
