"""Independent zlib vectors against the real shared native/ARM CRC header."""
from pathlib import Path
import random
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib

HERE = Path(__file__).resolve().parent


def vector_file(path):
    randomizer = random.Random(0x43524332)
    buffers = [b"", b"123456789", bytes(range(256)), b"\0" * 4096, b"\xff" * 4096]
    buffers += [randomizer.randbytes(n) for n in
                (1, 2, 3, 7, 31, 128, 255, 256, 257, 1024, 4096, 65535, 262144, 1048576)]
    vectors = [(seed, data, zlib.crc32(data, seed)) for data in buffers
               for seed in (0, 0x12345678, 0xffffffff)]
    with path.open("wb") as output:
        output.write(b"FCRC32\1\0" + struct.pack("<I", len(vectors)))
        for seed, data, expected in vectors:
            output.write(struct.pack("<III", seed, len(data), expected) + data)
    return len(vectors)


class SharedCRC32(unittest.TestCase):
    def exercise(self, compiler, flags, runner=(), mutation=None):
        with tempfile.TemporaryDirectory(prefix="flip-crc32-") as directory:
            work = Path(directory)
            source = (HERE / "flip_crc32.h").read_text()
            if mutation:
                before, after = mutation
                self.assertEqual(source.count(before), 1)
                source = source.replace(before, after, 1)
            (work / "flip_crc32.h").write_text(source)
            shutil.copy2(HERE / "test_crc32.c", work)
            vectors = work / "vectors"
            count = vector_file(vectors)
            binary = work / "test"
            build = subprocess.run([compiler, "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror",
                                    *flags, str(work / "test_crc32.c"), "-o", str(binary)],
                                   text=True, capture_output=True, timeout=30)
            self.assertEqual(build.returncode, 0, build.stderr)
            result = subprocess.run([*runner, str(binary), str(vectors)], text=True, capture_output=True, timeout=30)
            if mutation:
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("CRC CHECK failed", result.stderr)
                self.assertNotIn("Sanitizer", result.stderr)
            else:
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertRegex(result.stdout, rf"^crc32: {count} independent vectors, [1-9][0-9]* checks, 0 failed\n$")
                print(result.stdout.strip())

    def test_native_sanitizers(self):
        self.exercise("cc", ["-fsanitize=address,undefined", "-fno-sanitize-recover=all"])

    @unittest.skipUnless(shutil.which("arm-linux-gnueabihf-gcc") and shutil.which("qemu-arm"), "ARM tools required")
    def test_static_arm(self):
        self.exercise("arm-linux-gnueabihf-gcc", ["-static"], ["qemu-arm"])

    def test_bad_algorithms_are_rejected(self):
        mutations = (("crc=seed^UINT32_MAX", "crc=(seed&0u)^UINT32_MAX"),
                     ("return crc^UINT32_MAX", "return crc"),
                     ("0xedb88320", "0xedb88321"))
        for mutation in mutations:
            with self.subTest(mutation=mutation[0]):
                self.exercise("cc", ["-fsanitize=address,undefined", "-fno-sanitize-recover=all"], mutation=mutation)


if __name__ == "__main__":
    unittest.main()
