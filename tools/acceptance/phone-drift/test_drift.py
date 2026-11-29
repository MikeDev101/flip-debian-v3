#!/usr/bin/env python3
"""Host tests for drift.py against fake phone listings (no phone): every class, the package closure, the
phone-side script and the exit status."""
import hashlib, io, json, os, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "install"))
sys.path.insert(0, str(HERE))
import drift  # noqa: E402
import install  # noqa: E402
from test_install import fixture_repo  # noqa: E402


def sha(data):
    return hashlib.sha256(data).hexdigest()


def listing(files=(), links=(), owned=(), verify=(), packages=(), python="cpython-313"):
    """The phone's answer in drift.phone_script's format. files: (mode, content, path)."""
    out = ["@python " + python, "@modes"] + ["%o\t%s" % (m, p) for m, _, p in files]
    out += ["@sha"] + ["%s  %s" % (sha(c), p) for _, c, p in files]
    out += ["@links"] + ["%s\t%s" % link for link in links]
    out += ["@owned"] + ["%s\t%s" % (pkg, p) for pkg, p in owned]
    out += ["@verify"] + list(verify)
    out += ["@packages"] + ["ii \t%s\t%s\t%s\t%s\t%s" % row for row in packages]
    return "\n".join(out) + "\n"


# name, essential, priority, "Pre-Depends, Depends", provides
BASE = [("alpha", "no", "optional", ", libx (>= 1) | liby", ""), ("beta", "no", "optional", ", ", ""),
        ("gamma", "no", "optional", "mail-transport-agent, ", ""), ("libx", "no", "optional", ", ", ""),
        ("postfix", "no", "optional", ", ", "mail-transport-agent"), ("base-files", "yes", "required", ", ", ""),
        ("dpkg", "no", "required", ", tar:any", ""), ("tar", "no", "optional", ", ", "")]


class DriftTests(unittest.TestCase):
    def setUp(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        repo = fixture_repo(tmp / "repo")
        manifest = repo / "manifest.txt"
        self.items = install.plan(repo, manifest=manifest)
        self.states = install.state_patterns(manifest)
        self.requested = install.packages(manifest)
        self.good = [(i.mode, i.data if i.data is not None else i.src.read_bytes(), d)
                     for d, i in sorted(self.items.items()) if i.kind == "file"]
        self.links = [(d, i.target) for d, i in sorted(self.items.items()) if i.kind == "link"]

    def classify(self, **kw):
        kw.setdefault("files", self.good)
        kw.setdefault("links", self.links)
        kw.setdefault("packages", BASE)
        phone = drift.parse(listing(**kw))
        result = drift.classify(self.items, self.states, self.requested, phone)
        return {k: [p for p, _ in v] for k, v in result.items() if v}

    def test_phone_equal_to_the_plan_has_no_drift(self):
        result = self.classify()
        self.assertEqual(set(result), {"match"})
        self.assertEqual(len(result["match"]), len(self.good) + len(self.links))

    def test_first_setup_marker_has_an_exact_tracked_writer(self):
        states = install.state_patterns()
        self.states = states
        paths = ["/etc/flip/setup_pending", "/etc/flip/setup_pending.old",
                 "/etc/flip/setup_pending/extra", "/etc/flip/untracked_setup"]
        result = self.classify(files=self.good + [(0o644, b"0\n", p) for p in paths])
        self.assertEqual(result["state"], paths[:1])
        self.assertEqual(result["unknown"], sorted(paths[1:]))
        writer = next(w for rx, w in states if rx.match(paths[0]))
        self.assertIn("flip-firstboot", writer)
        self.assertIn("first_boot.c", writer)

    def test_call_answer_preferences_have_tracked_writers(self):
        self.states = install.state_patterns()
        names = ["flip_open_to_answer_call", "any_key_to_answer_call", "auto_answer_with_handsfree"]
        paths = ["/etc/flip/" + name for name in names]
        result = self.classify(files=self.good + [(0o644, b"1\n", p) for p in paths])
        self.assertEqual(result["state"], sorted(paths))
        self.assertNotIn("unknown", result)

    def test_each_drift_class(self):
        files = [f for f in self.good if f[2] != "/etc/a"]
        files = [(0o600, c, p) if p == "/usr/sbin/s" else (m, b"edited", p) if p == "/usr/share/gen" else (m, c, p)
                 for m, c, p in files]
        files += [(0o755, b"probe", "/usr/local/lib/flip/camera-live-device"),
                  (0o644, b"x", "/usr/local/sbin/__pycache__/flip-callcpython-314.pyc"),
                  (0o644, b"x", "/usr/local/lib/flip/__pycache__/m.cpython-313.pyc"),
                  (0o644, b"1\n", "/etc/flip/x"),
                  (0o755, b"pkg", "/etc/init.d/ssh"), (0o755, b"pkg", "/etc/init.d/hostapd")]
        links = [(p, "elsewhere" if p == "/rtbin" else t) for p, t in self.links] + [("/usr/local/bin/l", "x"), ("/etc/flip/y", "x")]
        result = self.classify(files=files, links=links,
                               owned=[("openssh-server", "/etc/init.d/ssh"), ("hostapd:armhf", "/etc/init.d/hostapd")],
                               verify=["??5?????? c /etc/init.d/hostapd", "missing     /x (Permission denied)"],
                               packages=[r for r in BASE if r[0] != "gamma"] + [("htop", "no", "optional", ", ", "")])
        self.assertEqual(result["missing"], ["/etc/a"])
        self.assertEqual(result["mode"], ["/usr/sbin/s"])
        self.assertEqual(result["differs"], ["/usr/share/gen"])
        self.assertEqual(result["link"], ["/rtbin"])
        self.assertEqual(result["unknown"], ["/usr/local/bin/l", "/usr/local/lib/flip/camera-live-device"])
        self.assertEqual(result["bytecode"], ["/usr/local/sbin/__pycache__/flip-callcpython-314.pyc"])
        self.assertEqual(result["cache"], ["/usr/local/lib/flip/__pycache__/m.cpython-313.pyc"])
        self.assertEqual(result["state"], ["/etc/flip/x", "/etc/flip/y"])           # a file and a link
        self.assertEqual(result["package"], ["/etc/init.d/ssh"])
        self.assertEqual(result["modified"], ["/etc/init.d/hostapd"])
        self.assertEqual(result["package-missing"], ["gamma"])
        # postfix was only needed through gamma's virtual dependency; htop by nobody
        self.assertEqual(result["package-extra"], ["htop", "postfix"])

    def test_file_and_link_swapped(self):
        files = [f for f in self.good if f[2] != "/etc/a"]
        links = [l for l in self.links if l[0] != "/rtbin"] + [("/etc/a", "x")]
        result = self.classify(files=files + [(0o755, b"x", "/rtbin")], links=links)
        self.assertEqual(sorted(result["differs"]), ["/etc/a", "/rtbin"])
        self.assertNotIn("missing", result)

    def test_package_closure(self):
        rows = {name: rest for name, *rest in BASE}
        need = drift.closure(["alpha", "gamma"], rows)
        # alternatives (libx | liby): the installed one; virtual (mail-transport-agent): its provider;
        # Essential and required packages and theirs (dpkg -> tar:any)
        self.assertEqual(need, {"alpha", "gamma", "libx", "postfix", "base-files", "dpkg", "tar"})
        self.assertEqual(drift.closure([], rows), {"base-files", "dpkg", "tar"})

    def test_phone_script_is_read_only_and_valid_shell(self):
        script = drift.phone_script(["/etc/ld.so.preload", "/path with space"])
        self.assertEqual(subprocess.run(["sh", "-n"], input=script, text=True).returncode, 0)
        for word in (" rm ", "mv ", "> /", "chmod", "touch", "tee", "dpkg -i", "apt"):
            self.assertNotIn(word, script)
        self.assertIn("'/path with space'", script)

    def test_phone_script_listing_parses_on_this_host(self):
        """The real script on a fixture tree (as /usr/local would be) produces what parse() reads."""
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        (tmp / "d").mkdir()
        (tmp / "d/f").write_bytes(b"content")
        (tmp / "d/f").chmod(0o640)
        (tmp / "d/l").symlink_to("f")
        roots = drift.ROOTS[:]
        self.addCleanup(lambda: drift.ROOTS.__setitem__(slice(None), roots))
        drift.ROOTS[:] = [str(tmp / "d")]
        out = subprocess.run(["sh"], input=drift.phone_script([str(tmp / "absent")]), capture_output=True,
                             text=True, timeout=300)
        phone = drift.parse(out.stdout)
        self.assertEqual(phone["files"], {str(tmp / "d/f"): (0o640, sha(b"content"))})
        self.assertEqual(phone["links"], {str(tmp / "d/l"): "f"})
        if shutil.which("dpkg-query"):
            self.assertIn("dpkg", phone["packages"])

    def test_exit_status_and_json(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        clean, dirty = tmp / "clean", tmp / "dirty"
        clean.write_text(listing(files=self.good, links=self.links, packages=BASE))
        dirty.write_text(listing(files=self.good + [(0o755, b"x", "/usr/local/lib/flip/rename-probe")],
                                 links=self.links, packages=BASE))
        real = drift.install.plan
        self.addCleanup(setattr, drift.install, "plan", real)
        drift.install.plan = lambda: self.items
        states, packages = drift.install.state_patterns, drift.install.packages
        self.addCleanup(setattr, drift.install, "state_patterns", states)
        self.addCleanup(setattr, drift.install, "packages", packages)
        drift.install.state_patterns = lambda: self.states
        drift.install.packages = lambda: self.requested
        printed = io.StringIO()
        stdout, sys.stdout = sys.stdout, printed
        try:
            self.assertEqual(drift.main(["--listing", str(clean)]), 0)
            self.assertEqual(drift.main(["--listing", str(dirty), "--json", str(tmp / "r.json")]), 1)
            mark = printed.tell()
            self.assertEqual(drift.main(["--print-script"]), 0)
        finally:
            sys.stdout = stdout
        self.assertIn("== drift: 0", printed.getvalue())
        script = printed.getvalue()[mark:]
        self.assertTrue(script.startswith("set -u") and "@packages" in script and " /usr/bin/x " in script)
        result = json.loads((tmp / "r.json").read_text())
        self.assertEqual(result["unknown"], [["/usr/local/lib/flip/rename-probe", ""]])


if __name__ == "__main__":
    unittest.main()
