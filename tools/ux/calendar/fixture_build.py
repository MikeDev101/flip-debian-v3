"""One compile recipe for the host, ARM emulator and actual handset fixtures."""
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
FIXTURES = ("test_cal_rules.c", "test_cal_faults.c")


def build_fixture(compiler, output, fixture, *, sanitize=False):
    if fixture not in FIXTURES:
        raise ValueError("unknown Calendar fixture")
    flags = ["-std=gnu11", "-Wall", "-Wextra", "-Werror"]
    flags += ["-O1", "-g", "-fsanitize=address,undefined", "-fno-sanitize-recover=all"] if sanitize else ["-static", "-O2"]
    if fixture == "test_cal_faults.c":
        flags += ["-Wl,--wrap=write,--wrap=fsync,--wrap=flock,--wrap=renameat,--wrap=open,--wrap=readdir,--wrap=open64,--wrap=readdir64,--wrap=malloc,--wrap=read,--wrap=__read_chk"]
    subprocess.run([compiler, *flags,
                    *(str(HERE / name) for name in ("cal_rules.c", "cal_ics.c", "cal_store.c", fixture)),
                    "-o", str(output)], check=True)
