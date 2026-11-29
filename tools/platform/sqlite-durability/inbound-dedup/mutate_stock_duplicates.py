#!/usr/bin/python3 -B
"""Each part of the stock duplicate rule taken out of a copy of message_store.py must make test_stock_duplicates.py
fail. usage: python3 -B tools/platform/sqlite-durability/inbound-dedup/mutate_stock_duplicates.py"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
LIB = HERE.parents[3] / "build/rootfs-overlay/usr/local/lib/flip"
MUTANTS = (
    ("no duplicate check", "                elif earlier and earlier[1] != \"Receiving\":", "                elif False:"),
    ("a field beyond stock's in the key (it changes every copy)", "    return hashlib.sha256(repr(fields).encode()).hexdigest()",
     "    return hashlib.sha256(repr(fields + (id(decoded),)).encode()).hexdigest()"),
    ("no window", "decoded[\"timestamp\"] >= time.time() - self.DUPLICATE_WINDOW:", "True:"),
    ("a pending multipart folded", "elif earlier and earlier[1] != \"Receiving\":", "elif earlier:"),
    ("no key kept on delete", "                            [(raw,) for raw in keyed])", "                            [])"),
    ("no purge", "AND duplicate_key IS NOT NULL AND received<?\"\"\"", "AND duplicate_key IS NOT NULL AND received<? AND 0\"\"\""),
    ("a discarded copy keeps its text", "UPDATE raw_pdus SET hex=NULL, kind='removed' WHERE id=?\", (identifier,))",
     "UPDATE raw_pdus SET kind=kind WHERE id=?\", (identifier,))"),
)


def main():
    source = (LIB / "message_store.py").read_text()
    survived = []
    for name, old, new in MUTANTS:
        if source.count(old) != 1:
            print(f"STALE    {name}: its text is not in message_store.py once")
            survived.append(name)
            continue
        with tempfile.TemporaryDirectory(prefix="flip-dup-mutant-") as tmp:
            lib = Path(tmp) / "lib"
            shutil.copytree(LIB, lib)
            (lib / "message_store.py").write_text(source.replace(old, new))
            test = Path(tmp) / "test_stock_duplicates.py"
            text = (HERE / "test_stock_duplicates.py").read_text().replace(
                'ROOT / "build/rootfs-overlay/usr/local/lib/flip"', repr(str(lib)))
            test.write_text(text)
            shutil.copy2(HERE / "pdus.py", Path(tmp) / "pdus.py")
            done = subprocess.run([sys.executable, "-B", str(test)], capture_output=True, text=True, timeout=120,
                                  env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        killed = done.returncode != 0
        print(("KILLED   " if killed else "SURVIVED ") + name)
        if not killed:
            survived.append(name)
    print(f"{len(MUTANTS) - len(survived)}/{len(MUTANTS)} mutants killed")
    return 1 if survived else 0


if __name__ == "__main__":
    sys.exit(main())
