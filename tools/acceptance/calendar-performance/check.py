#!/usr/bin/env python3
"""Bounded valid-series benchmark; --phone explicitly measures the connected handset."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT=Path(__file__).resolve().parents[3]
HERE=Path(__file__).resolve().parent
CORE=ROOT/"tools/ux/calendar"
CORE_FILES=("cal_rules.c","cal_rules.h","cal_ics.c","cal_store.c","cal_store.h")
ATOMIC="tools/platform/atomic-file/flip_write_file.h"


def freeze_sources(work, revision):
    """Build only the named committed core, never another worker's in-flight edits."""
    revision=subprocess.check_output(["git","rev-parse","--verify","--end-of-options",revision+"^{commit}"],cwd=ROOT,text=True).strip()
    inputs={"tools/ux/calendar/"+name:subprocess.check_output(["git","show",revision+":tools/ux/calendar/"+name],cwd=ROOT)
            for name in CORE_FILES}
    inputs[ATOMIC]=subprocess.check_output(["git","show",revision+":"+ATOMIC],cwd=ROOT)
    inputs["measure.c"]=(HERE/"measure.c").read_bytes()
    for name,data in inputs.items():
        path=work/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
    return revision,{name:hashlib.sha256(data).hexdigest() for name,data in inputs.items()}

def execute(command):
    run=subprocess.run(list(map(str,command)),capture_output=True,text=True,timeout=180)
    if run.returncode:
        raise RuntimeError(f"command failed ({run.returncode}): {command}\n{run.stdout}{run.stderr}")
    return json.loads(run.stdout)

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--output",type=Path,required=True);p.add_argument("--work-root",type=Path,help="existing host directory for the private temporary dataset");p.add_argument("--revision",default="HEAD",help="committed Calendar source revision; working-tree edits are never compiled");p.add_argument("--phone",action="store_true",help="explicitly run static ARM fixtures on private persistent handset files as flip-ui");args=p.parse_args()
    if not shutil.which("arm-linux-gnueabihf-gcc") or (not args.phone and not shutil.which("qemu-arm")):
        raise SystemExit("ARM compiler and qemu-arm required; no partial performance claim")
    with tempfile.TemporaryDirectory(prefix="calendar-performance-",dir=args.work_root) as folder:
        work=Path(folder);root=work/"events";root.mkdir(mode=0o700)
        revision,hashes=freeze_sources(work/"inputs",args.revision)
        core=work/"inputs/tools/ux/calendar"
        binaries={}
        builds=(("handset","arm-linux-gnueabihf-gcc"),) if args.phone else (("native","cc"),("arm_qemu","arm-linux-gnueabihf-gcc"))
        for label,compiler in builds:
            binary=work/("calendar-benchmark" if label=="handset" else label)
            subprocess.run([compiler,"-static","-std=gnu11","-O2","-Wall","-Wextra","-Werror","-I",str(core),
                            str(work/"inputs/measure.c"),*[str(core/name) for name in ("cal_rules.c","cal_ics.c","cal_store.c")],"-o",str(binary)],check=True)
            binaries[label]=binary
        if args.phone:
            wrapper=ROOT/"tools/ux/calendar/run-phone-fixtures.sh"
            # Freeze the tracked fixture wrapper as well as the compiled inputs.
            frozen_wrapper=work/wrapper.name;frozen_wrapper.write_bytes(wrapper.read_bytes())
            hashes["phone_fixture_wrapper"]=hashlib.sha256(frozen_wrapper.read_bytes()).hexdigest()
            run=subprocess.run([str(ROOT/"tools/flip"),"run",str(binaries["handset"]),str(frozen_wrapper),"--",
                                "sh ./run-phone-fixtures.sh --performance"],capture_output=True,text=True,timeout=300)
            if run.returncode or not all(line in run.stdout.splitlines() for line in (
                    "fixture filesystem=ext4","fixture uid=10100","private persistent fixture directory empty")):
                raise RuntimeError("handset fixture failed: "+run.stdout+run.stderr)
            records=[json.loads(line) for line in run.stdout.splitlines() if line.startswith("{")]
            if len(records)!=2 or records[0].get("prepared")!=2000 or records[1].get("series")!=2000:
                raise RuntimeError("incomplete handset performance report")
            report={"status":"HANDSET_API_ONLY","source_revision":revision,"sources_sha256":hashes,
                    "runner_sha256":hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                    "uid":10100,"filesystem":"ext4","preparation":records[0],"handset":records[1],
                    "private_fixture_cleaned":True,
                    "limits":["Warm-cache Calendar store/recurrence/collection API, not LVGL, worker IPC or key-to-screen latency.",
                              "Executed-image VmHWM is measured separately; ru_maxrss may include launcher high-water.",
                              "USB-connected handset; this is not standby, cold-storage, suspend-wake or whole-OS idle memory proof.",
                              "Only disposable synthetic files; no personal calendar data, radio or sound is touched."]}
            args.output.parent.mkdir(parents=True,exist_ok=True);args.output.write_text(json.dumps(report,indent=2)+"\n")
            print(json.dumps(report,indent=2))
            return 0
        preparation=execute([binaries["native"],"prepare",root])
        native=execute([binaries["native"],"measure",root])
        arm=execute(["qemu-arm",binaries["arm_qemu"],"measure",root])
        for mode in native["measurements"]:
            if native["measurements"][mode]["checksum"]!=arm["measurements"][mode]["checksum"]:
                raise RuntimeError("architecture result mismatch: "+mode)
        report={"status":"HOST_AND_QEMU_ONLY","source_revision":revision,"sources_sha256":hashes,"runner_sha256":hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),"preparation":preparation,"native":native,"arm_qemu":arm,
                "limits":["Warm filesystem cache, synthetic UTC/default-UTC DATE events, no actual handset or cold-storage proof. Dataset filesystem magic is recorded.",
                          "QEMU VmHWM/RSS includes the emulator; it is not native ARM application RSS.",
                          "getrusage ru_maxrss can include the pre-exec launcher high-water; /proc/self/status VmHWM is reported separately for the executed process image.",
                          "Store/recurrence/collection API measurement only, not LVGL, rendering, worker IPC or key-to-screen latency.",
                          "Result row shape is representative, not claimed to be a compiled GUI component.",
                          "No user data, radio, calendar reminders or sound is touched."]}
        args.output.parent.mkdir(parents=True,exist_ok=True);args.output.write_text(json.dumps(report,indent=2)+"\n")
        print(json.dumps(report,indent=2))
    return 0

if __name__=="__main__":raise SystemExit(main())
