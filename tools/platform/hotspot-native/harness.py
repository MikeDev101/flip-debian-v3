"""Host harness for flip-hotspotd: a scratch tree holding the hotspot tool as it is in the repository,
the daemon built from source, fake hostapd/dnsmasq processes on PATH, and the fake machine of
test_flip_hotspot.py kept in a file, so the CLI, the daemon and every one-shot step run as real, separate processes
against one machine state. Unprivileged; everything lives in one temporary directory (TMPDIR)."""
import ast
import contextlib
import fcntl
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
SOURCE = HERE / "flip-hotspotd.c"
FAKES = HERE / "fakes"
STATE = ("chains", "jumps", "rules", "wifi_on", "reconnects", "radio", "addr", "ip_forward", "signals", "log",
         "http", "http_calls", "faults", "modem_status", "carrier_json", "dev", "bearer_results", "tether", "procs",
         "airplane_on")


def make_tree(destination):
    """tools/platform/hotspot as in the repository; build/ and the shared tools it reads are links to the repository
    (read only)."""
    destination = Path(destination)
    (destination / "tools/platform").mkdir(parents=True)
    (destination / "build").symlink_to(REPO / "build")
    (destination / "tools/telephony").symlink_to(REPO / "tools/telephony")
    (destination / "tools/platform/atomic-file").symlink_to(REPO / "tools/platform/atomic-file")
    hotspot = destination / "tools/platform/hotspot"
    hotspot.mkdir()
    for name in ("flip_hotspot.py", "test_flip_hotspot.py", "mutate.py", "DESIGN.md"):
        shutil.copy(REPO / "tools/platform/hotspot" / name, hotspot / name)
    return hotspot


def build_daemon(output, source=SOURCE, scale=1):
    subprocess.run(["cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-DTIME_SCALE=%d" % scale, str(source),
                    "-o", str(output)], check=True)
    return output


def build_atomic(output):
    subprocess.run(["cc", "-shared", "-fPIC", "-O2", str(REPO / "tools/platform/atomic-file/flip_atomic.c"), "-o",
                    str(output)], check=True)
    return output


# ------------------------------------------------------------------------------------------ the machine in a file
def file_machine(hs, fake_system, directory):
    """A FakeSystem whose state lives in <directory>/machine.state (every operation: lock, load, act, save), whose
    run directory, configuration, pids and signals are the real LinuxSystem ones, and whose data contexts are real
    files in <directory>/data (what flip-hotspotd watches)."""
    directory = Path(directory)

    class FileMachine(fake_system):
        def __init__(self):                              # state comes from the file, not from FakeSystem's init
            self.dir, self.run_dir, self.etc = directory, directory / "run", directory / "etc"
            self.files, self.active, self._depth, self._handle = {}, {}, 0, None
            self.run_dir.mkdir(mode=0o700, exist_ok=True)

        @contextlib.contextmanager
        def state(self):
            if self._depth == 0:
                self._handle = open(self.dir / "machine.lock", "a")
                fcntl.flock(self._handle, fcntl.LOCK_EX)
                for name, value in ast.literal_eval((self.dir / "machine.state").read_text()).items():
                    setattr(self, name, value)
            self._depth += 1
            try:
                yield
            finally:
                self._depth -= 1
                if self._depth == 0:
                    text = repr({name: getattr(self, name) for name in STATE if hasattr(self, name)})
                    (self.dir / "machine.state.new").write_text(text)
                    os.replace(self.dir / "machine.state.new", self.dir / "machine.state")
                    self._handle.close()

        # data contexts: real files, as flip-data writes them
        def bearer_path(self, role):
            return str(self.dir / "data" / ("flip-data-%s.json" % role))

        def bearer_state(self, role):
            try:
                value = json.loads(Path(self.bearer_path(role)).read_text())
                return value if value.get("interface") else None
            except (OSError, ValueError):
                return None

        def bearer_active(self, role):
            return self.bearer_state(role) is not None

        def bearer_up(self, role, profile):
            with self.state():
                self.log.append(("bearer", role, (profile or {}).get("apn")))
                if "bearer-" + role in self.faults:
                    return None
                value = self.bearer_results[role]
            put_json(self.bearer_path(role), value)
            return value

        def bearer_down(self, role):
            with self.state():
                self.log.append(("bearer-down", role))
                if "bearer-down" in self.faults:
                    return False
            with contextlib.suppress(FileNotFoundError):
                os.unlink(self.bearer_path(role))
            return True

    def locked(function):
        def wrapper(self, *args, **kwargs):
            with self.state():
                return function(self, *args, **kwargs)
        return wrapper

    real = ("path", "read", "write", "remove", "_pid", "signal", "stop", "spawn", "_ctrl", "reload_access_point",
            "reset_control", "device_state", "supervise", "load_config", "save_config", "reclaim_steps")
    for name in real:
        if hasattr(hs.LinuxSystem, name):
            setattr(FileMachine, name, getattr(hs.LinuxSystem, name))
    for name in ("read_proc", "write_proc", "run", "modem", "carrier", "device", "country", "wifi_station",
                 "radio_ap", "radio_off", "iface_exists", "http_status", "airplane"):
        if hasattr(fake_system, name):                   # "airplane": not in the Python-only design's fake
            setattr(FileMachine, name, locked(getattr(fake_system, name)))
    return FileMachine


def put_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name("." + path.name + ".new")
    temporary.write_text(json.dumps(value))
    os.replace(temporary, path)


DRIVER = r'''#!/usr/bin/python3 -B
"""flip-hotspot on the fake machine (harness.py): the CLI and every "stage" step the daemon runs."""
import importlib.util, os, sys
sys.dont_write_bytecode = True
os.environ["FLIP_HOTSPOT_MODULE"] = os.environ["HS_MODULE"]
def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
tests = load("hotspot_tests", os.environ["HS_TESTS"])
harness = load("hotspot_harness", os.environ["HS_HARNESS"])
hs = tests.hs
for name in ("MINUTE_MS", "NO_UPSTREAM_MS", "ENTITLEMENT_RECHECK_S", "STOP_WAIT_S"):
    if os.environ.get("HS_" + name):
        setattr(hs, name, int(os.environ["HS_" + name]))
step = sys.argv[2] if sys.argv[1:2] == ["stage"] and len(sys.argv) == 3 else None
if step and step == os.environ.get("HS_STAGE_HANG"):     # a step stuck in a command (its own child process)
    import signal, subprocess
    deaf = os.environ.get("HS_STAGE_HANG_MODE") == "ignore-term"
    command = subprocess.Popen(["sleep", "3600"], preexec_fn=(lambda: signal.signal(signal.SIGTERM, signal.SIG_IGN))
                               if deaf else None)
    with open(os.path.join(os.environ["FAKE_DIR"], "hung"), "a") as hung:
        hung.write("%d\n" % command.pid)
    command.wait()
if step == "services" and os.environ.get("HS_EVIL_SERVICES"):      # a step whose output names another program
    print("arg\t/bin/touch\narg\t" + os.environ["HS_EVIL_SERVICES"])
    sys.exit(0)
machine = harness.file_machine(hs, tests.FakeSystem, os.environ["HS_DIR"])()
code = hs.main(sys.argv[1:], machine)
if step == "prepare" and code == 0 and os.environ.get("HS_MOVE_AFTER_PREPARE"):   # a change before the watch
    import json
    harness.put_json(machine.bearer_path(json.loads(machine.read("plan.json"))["role"]),
                     json.loads(os.environ["HS_MOVE_AFTER_PREPARE"]))
sys.exit(code)
'''


class Rig:
    """One hotspot on the fake machine in its own directory: run/, etc/, data/ (contexts), fake/ (registry and
    controls of the fake processes), power/ (wake_lock, wake_unlock), device/ (shared device state)."""

    def __init__(self, tree, daemon, atomic, directory, carrier, time_ms=None, **machine):
        self.tree, self.dir = Path(tree), Path(directory)
        for name in ("run", "etc", "data", "fake", "power", "device"):
            (self.dir / name).mkdir(mode=0o700, parents=True, exist_ok=True)
        for name in ("wake_lock", "wake_unlock"):
            (self.dir / "power" / name).write_text("")
        (self.dir / "fake" / "procs").write_text("")
        self.driver = self.dir / "hotspot-driver"
        self.driver.write_text(DRIVER)
        self.driver.chmod(0o755)
        tests = load_tests(self.tree)
        active = machine.pop("active", ())
        fake = tests.FakeSystem(carrier, **machine)
        state = {name: getattr(fake, name) for name in STATE if hasattr(fake, name)}
        (self.dir / "machine.state").write_text(repr(state))
        self.initially_active = set(active)
        for role in active:
            put_json(self.dir / "data" / ("flip-data-%s.json" % role), fake.bearer_results[role])
        hotspot = self.tree / "tools/platform/hotspot"
        self.env = dict(os.environ, HS_MODULE=str(hotspot / "flip_hotspot.py"), HS_TESTS=str(hotspot / "test_flip_hotspot.py"),
                        HS_HARNESS=str(HERE / "harness.py"), HS_DIR=str(self.dir), FLIP_REPO=str(self.tree),
                        FLIP_HOTSPOT_RUN=str(self.dir / "run"), FLIP_HOTSPOT_ETC=str(self.dir / "etc"),
                        FLIP_HOTSPOTD=str(daemon), FLIP_HOTSPOT_HELPER=str(self.driver),
                        FLIP_HOTSPOT_POWER=str(self.dir / "power"), FLIP_DEVICE_DIR=str(self.dir / "device"),
                        FLIP_ATOMIC_LIBRARY=str(atomic), FAKE_DIR=str(self.dir / "fake"),
                        PATH=str(FAKES) + os.pathsep + os.environ.get("PATH", ""), PYTHONDONTWRITEBYTECODE="1")
        for key, value in (time_ms or {}).items():
            self.env["HS_" + key] = str(value)

    # driving ------------------------------------------------------------------------------------------------
    def cli(self, *argv, stdin="", timeout=60):
        done = subprocess.run([sys.executable, "-B", str(self.driver), *argv], env=self.env, input=stdin,
                              capture_output=True, text=True, timeout=timeout)
        return done.returncode, done.stdout

    def status(self):
        return dict(line.split("\t", 1) for line in self.cli("status")[1].splitlines() if not line.startswith("device\t"))

    def hostapd(self, command):
        import socket
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.sendto(command.encode(), str(self.dir / "fake" / "hostapd.cmd"))

    def mode(self, program, mode):
        (self.dir / "fake" / (program + ".mode")).write_text(mode + "\n")

    def bearer(self, role, value):
        path = self.dir / "data" / ("flip-data-%s.json" % role)
        if value is None:
            with contextlib.suppress(FileNotFoundError):
                path.unlink()
        else:
            put_json(path, value)

    def machine(self):
        return ast.literal_eval((self.dir / "machine.state").read_text())

    def edit(self, **values):
        with open(self.dir / "machine.lock", "a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            state = self.machine()
            state.update(values)
            (self.dir / "machine.state").write_text(repr(state))

    def read(self, name):
        try:
            return (self.dir / "run" / name).read_text()
        except OSError:
            return ""

    def fake_file(self, name):
        try:
            return (self.dir / "fake" / name).read_text()
        except OSError:
            return ""

    def daemon_pid(self):
        try:
            return int(self.read("supervisor.pid"))
        except ValueError:
            return None

    def alive(self):
        """The supervisor lock is held (what flip-hotspot itself checks)."""
        with open(self.dir / "run" / "supervisor.lock", "a") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return False
            except OSError:
                return True

    def fake_pids(self, program=None):
        """Fake hostapd/dnsmasq processes of this rig that are still running (zombies count as gone)."""
        alive = []
        for line in self.fake_file("procs").splitlines():
            name, pid = line.split()
            if program and name != program:
                continue
            try:
                state = Path("/proc/%s/stat" % pid).read_text().rsplit(")", 1)[1].split()[0]
                comm = Path("/proc/%s/comm" % pid).read_text().strip()
            except OSError:
                continue
            if state != "Z" and comm == name:
                alive.append(int(pid))
        return alive

    def step_commands(self):
        """The hung-step commands (HS_STAGE_HANG) of this rig still running: sleep 3600 with this rig's HS_DIR."""
        alive = []
        for pid in self.fake_file("hung").split():
            try:
                state = Path("/proc/%s/stat" % pid).read_text().rsplit(")", 1)[1].split()[0]
                ours = (Path("/proc/%s/cmdline" % pid).read_bytes().split(b"\0")[:2] == [b"sleep", b"3600"] and
                        os.fsencode("HS_DIR=%s" % self.dir) in Path("/proc/%s/environ" % pid).read_bytes().split(b"\0"))
            except OSError:
                continue
            if state != "Z" and ours:
                alive.append(int(pid))
        return alive

    def leftovers(self):
        """What a stopped hotspot must not leave: firewall, rules, radio, address, ip_forward, tethering state,
        run files (step records too), fake processes, a step's commands, and contexts the hotspot brought up."""
        state, left = self.machine(), []
        if state["chains"] or state["jumps"]:
            left.append(("firewall", sorted(state["chains"]), state["jumps"]))
        if state["rules"]:
            left.append(("rules", state["rules"]))
        if state["radio"] != "off" or state["addr"]:
            left.append(("radio", state["radio"], state["addr"]))
        if state["ip_forward"] != "0":
            left.append(("ip_forward", state["ip_forward"]))
        if state.get("tether"):
            left.append(("tether",))
        for name in ("journal", "plan.json", "status.json", "hostapd.conf", "servers", "devices", "hostapd.pid",
                     "dnsmasq.pid"):
            if (self.dir / "run" / name).exists():
                left.append(("file", name))
        left += [("file", path.name) for path in sorted((self.dir / "run").glob("step-*.sid"))]
        if self.fake_pids():
            left.append(("processes", self.fake_pids()))
        if self.step_commands():
            left.append(("step commands", self.step_commands()))
        for role in ("default", "dun"):
            if role not in self.initially_active and (self.dir / "data" / ("flip-data-%s.json" % role)).exists():
                left.append(("context", role))
        return left

    def kill_everything(self):
        """Test cleanup: nothing of this rig outlives the test, whatever happened."""
        pids = self.fake_pids() + self.step_commands()
        pid = self.daemon_pid()
        if pid and self.alive():
            pids.append(pid)
        for pid in pids:
            with contextlib.suppress(OSError):
                os.kill(pid, signal.SIGKILL)


def load_tests(tree):
    import importlib.util
    hotspot = Path(tree) / "tools/platform/hotspot"
    os.environ.setdefault("FLIP_REPO", str(tree))
    previous = os.environ.get("FLIP_HOTSPOT_MODULE")
    os.environ["FLIP_HOTSPOT_MODULE"] = str(hotspot / "flip_hotspot.py")
    try:
        spec = importlib.util.spec_from_file_location("hotspot_tests_%d" % id(tree), hotspot / "test_flip_hotspot.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        if previous is None:
            os.environ.pop("FLIP_HOTSPOT_MODULE")
        else:
            os.environ["FLIP_HOTSPOT_MODULE"] = previous
    return module


def wait(predicate, timeout=5.0, step=0.02):
    """The predicate's first true value, or its last value after timeout (tests poll observable effects)."""
    end = time.monotonic() + timeout
    while True:
        value = predicate()
        if value or time.monotonic() >= end:
            return value
        time.sleep(step)


def scratch(prefix):
    base = Path(os.environ.get("TMPDIR") or tempfile.gettempdir())
    base.mkdir(parents=True, exist_ok=True)
    return tempfile.TemporaryDirectory(prefix=prefix, dir=base)
