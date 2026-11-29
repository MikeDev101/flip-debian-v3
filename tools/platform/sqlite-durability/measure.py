#!/usr/bin/python3 -B
"""Peak memory of the largest real store transactions with cache_spill OFF (the helper) against ON.

Each case is a fresh process holding a MessageStore: N incoming SMS ingested in ONE transaction (ingest), then every
message deleted in ONE transaction (delete_snapshot, the "delete every conversation" case). For each transaction:
the growth of peak RSS during it (VmHWM, reset before it through /proc/self/clear_refs), and whether the database
file grew before its COMMIT (a spill). Synthetic data, host or phone.

    python3 -B tools/platform/sqlite-durability/measure.py [N ...]      (default: 2000 20000)
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
LIB = HERE.parents[2] / "build/rootfs-overlay/usr/local/lib/flip"
DELIVER = "00040A9121436587090000621151320300000AE8329BFD4697D9EC37"
CASE = r"""
import json, os, sqlite3, sys
sys.path.insert(0, sys.argv[1])
import message_store
root, count, spill, pdu = sys.argv[2], int(sys.argv[3]), sys.argv[4], sys.argv[5]
def status(key):
    for line in open("/proc/self/status"):
        if line.startswith(key + ":"):
            return int(line.split()[1])
def reset():
    with open("/proc/self/clear_refs", "w") as f:
        f.write("5")                                     # VmHWM := VmRSS
    return status("VmRSS")
store = message_store.MessageStore(root)
store.INGEST_BATCH = count                               # ONE transaction, as above (ingest batches by default)
if spill == "on":
    sqlite3.Connection.execute(store.db, "PRAGMA cache_spill=ON")
spool = os.path.join(root, "messages"); os.makedirs(spool)
for n in range(count):                                   # each spool name is its own message
    with open(os.path.join(spool, f"{n:08d}.pdu"), "w") as f:
        f.write(pdu)
result = {}
start = reset()
store.ingest()
result["ingest_peak_growth_kib"] = status("VmHWM") - start
result["db_kib"] = os.path.getsize(store.path) // 1024
size = os.path.getsize(store.path)
spilled = []
def everything(db):
    rows = [r[0] for r in db.execute("SELECT id FROM messages")]
    for identifier in rows:
        store._delete_rows(identifier)
    spilled.append(os.stat(store.path).st_size != size or os.stat(store.path).st_mtime_ns != mtime)
    return None, []
mtime = os.stat(store.path).st_mtime_ns
start = reset()
store.delete_snapshot(everything, wait=None)
result["delete_peak_growth_kib"] = status("VmHWM") - start
result["delete_wrote_before_commit"] = spilled[0]
result["left"] = store.db.execute("SELECT count(*) FROM messages").fetchone()[0]
print(json.dumps(result))
"""


def main(counts):
    for count in counts:
        for spill in ("off", "on"):
            with tempfile.TemporaryDirectory(prefix="flip-durable-measure-") as root:
                out = subprocess.run([sys.executable, "-I", "-c", CASE, str(LIB), root, str(count), spill, DELIVER],
                                     capture_output=True, text=True, check=True).stdout
                print(json.dumps(dict(messages=count, cache_spill=spill, **json.loads(out))), flush=True)


if __name__ == "__main__":
    main([int(n) for n in sys.argv[1:]] or [2000, 20000])
