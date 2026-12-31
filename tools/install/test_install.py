#!/usr/bin/env python3
"""Host tests for the one install manifest (install.py + manifest.txt). Fixture repositories only; the real
manifest is planned with placeholders for build outputs, never staged anywhere but a temporary directory."""
import os, re, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
import install  # noqa: E402

FIXTURE_MANIFEST = """# fixture
package alpha beta
package gamma
tree overlay /
build-tree rt /opt/rt
link opt/rt/bin /rtbin
file 0644 data/OP*.txt /usr/share/d/
file 0755 tools/s.py /usr/sbin/s
gen 0644 /usr/share/gen tools/gen.py "a b" c
dir 0700 /data/secret
run update-rc.d svc defaults
run sh -c 'echo "quoted"'
run /usr/sbin/s --step
state /etc/flip/(x|y) the writer program
"""


def fixture_repo(root, manifest=FIXTURE_MANIFEST):
    """A git repository with tracked overlay/tools/data, an untracked generated tree rt/ and a manifest."""
    root = Path(root)
    def write(rel, text, mode=0o644):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(mode)
    write("overlay/etc/a", "a\n")
    write("overlay/usr/bin/x", "#!/bin/sh\n", 0o775)
    write("tools/s.py", "print('s')\n", 0o664)
    write("tools/gen.py", "import sys\nprint(' '.join(sys.argv[1:]))\n")
    write("data/OP1.txt", "1\n")
    write("data/OP2.txt", "2\n")
    write("manifest.txt", manifest)
    os.symlink("../etc/a", root / "overlay/usr/a-link")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "add", "."], check=True)
    write("overlay/etc/untracked", "not in a fresh clone\n")
    write("overlay/usr/bin/__pycache__/x.cpython-314.pyc", "bytecode\n")
    write("rt/bin/y", "y\n", 0o775)
    write("rt/lib/z", "z\n", 0o664)
    (root / "rt/empty").mkdir()
    os.symlink("y", root / "rt/bin/y-link")
    return root


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.repo = fixture_repo(self.tmp / "repo")
        self.manifest = self.repo / "manifest.txt"

    def plan(self, **kw):
        return install.plan(self.repo, manifest=self.manifest, **kw)


class PlanTests(Fixture):
    def test_every_kind(self):
        items = self.plan()
        files = {d: (i.mode, i.kind) for d, i in items.items() if i.kind != "dir"}
        self.assertEqual(files, {
            "/etc/a": (0o644, "file"), "/usr/bin/x": (0o755, "file"), "/usr/a-link": (0o755, "link"),
            "/opt/rt/bin/y": (0o755, "file"), "/opt/rt/lib/z": (0o644, "file"), "/opt/rt/bin/y-link": (0o755, "link"),
            "/rtbin": (0o755, "link"), "/usr/share/d/OP1.txt": (0o644, "file"), "/usr/share/d/OP2.txt": (0o644, "file"),
            "/usr/sbin/s": (0o755, "file"), "/usr/share/gen": (0o644, "file"),
            "/usr/share/flip/installed.list": (0o644, "file")})                  # what this plan installs
        self.assertEqual(items["/usr/share/gen"].data, b"a b c\n")
        self.assertEqual(items["/opt/rt/bin/y-link"].target, "y")
        self.assertTrue(items["/opt/rt"].replace)
        self.assertEqual(items["/data/secret"].mode, 0o700)
        self.assertIn("/opt/rt/empty", items)                        # empty generated directories survive

    def test_untracked_files_and_bytecode_never_ship(self):
        self.assertNotIn("/etc/untracked", self.plan())
        self.assertFalse([d for d in self.plan() if "__pycache__" in d])

    def test_every_missing_source_is_named_before_anything_happens(self):
        (self.repo / "tools/s.py").unlink()
        shutil.rmtree(self.repo / "rt")
        for rel in ("data/OP1.txt", "data/OP2.txt"):
            (self.repo / rel).unlink()
        with self.assertRaises(install.ManifestError) as caught:
            self.plan()
        for name in ("tools/s.py", "rt", "data/OP*.txt (matches nothing)"):
            self.assertIn(name, str(caught.exception))

    def test_want_limits_the_plan_and_its_missing_sources(self):
        shutil.rmtree(self.repo / "rt")                       # absent, but not wanted
        items = self.plan(want=lambda dest: dest.startswith("/usr/share/d/"))
        self.assertEqual(sorted(items), ["/usr/share/d/OP1.txt", "/usr/share/d/OP2.txt"])
        with self.assertRaisesRegex(install.ManifestError, "rt \\(empty or absent\\)"):
            self.plan(want=lambda dest: dest.startswith("/opt/rt"))

    def test_one_destination_has_one_source(self):
        self.manifest.write_text(FIXTURE_MANIFEST + "file 0644 tools/gen.py /etc/a\n")
        with self.assertRaisesRegex(install.ManifestError, "/etc/a installed twice"):
            self.plan()

    def test_unreadable_lines_are_refused_with_their_number(self):
        for bad in ("file 0644 /only-dest", "frobnicate x", "dir 0700", "link /a 'unclosed"):
            self.manifest.write_text(FIXTURE_MANIFEST + bad + "\n")
            with self.assertRaisesRegex(install.ManifestError, "manifest.txt:15"):
                self.plan()

    def test_relative_destination_is_refused(self):
        self.manifest.write_text(FIXTURE_MANIFEST + "file 0644 tools/gen.py usr/x\n")
        with self.assertRaisesRegex(install.ManifestError, "absolute"):
            self.plan()

    def test_failing_generator_is_refused(self):
        (self.repo / "tools/gen.py").write_text("import sys\nsys.exit(3)\n")
        with self.assertRaisesRegex(install.ManifestError, "tools/gen.py failed"):
            self.plan()

    def test_resolver_substitutes_sources(self):
        other = self.tmp / "other.py"
        other.write_text("other\n")
        items = self.plan(resolve=lambda rel: other if rel == "tools/s.py" else self.repo / rel)
        self.assertEqual(items["/usr/sbin/s"].src, other)

    def test_lines_commands_packages_states(self):
        self.assertEqual(install.packages(self.manifest), ["alpha", "beta", "gamma"])
        script = install.commands(self.manifest)
        # the service's links go first: insserv would keep old runlevels over the header's
        self.assertEqual(script, "set -e\nupdate-rc.d -f svc remove >/dev/null\nupdate-rc.d svc defaults >/dev/null\n"
                                 "sh -c 'echo \"quoted\"' >/dev/null\n/usr/sbin/s --step >/dev/null\n")
        self.assertEqual(subprocess.run(["sh", "-n"], input=script, text=True).returncode, 0)
        (rx, writer), = install.state_patterns(self.manifest)
        self.assertTrue(rx.match("/etc/flip/x") and not rx.match("/etc/flip/xx") and not rx.match("/a/etc/flip/x"))
        self.assertEqual(writer, "the writer program")


class StageTests(Fixture):
    def mode(self, path):
        return os.lstat(path).st_mode & 0o7777

    def test_stage_is_exact(self):
        root = self.tmp / "root"
        root.mkdir(mode=0o700)
        install.stage(root, self.plan())
        self.assertEqual(self.mode(root), 0o755)
        self.assertEqual((root / "usr/share/gen").read_text(), "a b c\n")
        self.assertEqual(self.mode(root / "usr/sbin/s"), 0o755)
        self.assertEqual(self.mode(root / "opt/rt/lib/z"), 0o644)
        self.assertEqual(os.readlink(root / "rtbin"), "opt/rt/bin")
        self.assertEqual(os.readlink(root / "usr/a-link"), "../etc/a")
        self.assertEqual(self.mode(root / "data/secret"), 0o700)
        for d in ("data", "opt/rt", "opt/rt/empty", "usr/share/d", "etc"):
            self.assertEqual(self.mode(root / d), 0o755, d)
        self.assertEqual((root / "etc/a").stat().st_mtime_ns, (self.repo / "overlay/etc/a").stat().st_mtime_ns)
        self.assertFalse(list(root.rglob("*.flip-install")))

    def test_restage_replaces_generated_tree_and_files(self):
        root = self.tmp / "root"
        install.stage(root, self.plan())
        (root / "opt/rt/stale").write_text("old build\n")
        (root / "etc/a").unlink()
        (root / "etc/a").symlink_to("/elsewhere")
        (root / "usr/sbin/s").chmod(0o600)
        (root / "data/secret").chmod(0o755)
        (root / "etc/other").write_text("not ours\n")
        install.stage(root, self.plan())
        self.assertFalse((root / "opt/rt/stale").exists())
        self.assertEqual((root / "etc/a").read_text(), "a\n")
        self.assertFalse((root / "etc/a").is_symlink())
        self.assertEqual(self.mode(root / "usr/sbin/s"), 0o755)
        self.assertEqual(self.mode(root / "data/secret"), 0o700)
        self.assertTrue((root / "etc/other").exists())              # not ours: left alone

    def test_symlinked_directory_leaving_the_root_is_refused(self):
        root, outside = self.tmp / "root", self.tmp / "outside"
        root.mkdir()
        outside.mkdir()
        (root / "usr").symlink_to(outside)
        with self.assertRaisesRegex(install.ManifestError, "leaves"):
            install.stage(root, self.plan())
        self.assertEqual(list(outside.iterdir()), [])

    def test_symlinked_directory_inside_the_root_is_followed(self):
        root = self.tmp / "root"
        (root / "usr/lib").mkdir(parents=True)
        (root / "lib").symlink_to("usr/lib")                         # merged /usr
        self.manifest.write_text(FIXTURE_MANIFEST + "file 0644 tools/gen.py /lib/m/gen.py\n")
        install.stage(root, self.plan())
        self.assertTrue((root / "usr/lib/m/gen.py").is_file())
        self.assertTrue((root / "lib").is_symlink())


STATUS = """Package: alpha
Status: install ok installed
Depends: libx (>= 1), vpkg | gamma

Package: libx
Status: install ok installed
Depends: liby:any

Package: liby
Status: install ok installed

Package: prov
Status: install ok installed
Provides: vpkg (= 1)

Package: gamma
Status: install ok installed

Package: ess
Status: install ok installed
Essential: yes
Pre-Depends: libz [armhf]

Package: libz
Status: install ok installed

Package: req
Status: install ok installed
Priority: required
Description: two lines
 Depends: beta

Package: beta
Status: install ok installed
Depends: libx

Package: gone
Status: deinstall ok config-files

Package: never
Status: purge ok not-installed
"""


class BringupTests(Fixture):
    """The stage-1 bring-up root: the image cut down by the manifest's base and bringup lines."""
    PROFILE = "base alpha\nbringup /usr/bin/x /etc/a /usr/a-link\n"

    def setUp(self):
        super().setUp()
        self.manifest.write_text(FIXTURE_MANIFEST + self.PROFILE)

    def test_base_packages_are_image_packages(self):
        self.assertEqual(install.base_packages(self.manifest), ["alpha"])
        self.assertEqual(install.packages(self.manifest), ["alpha", "alpha", "beta", "gamma"])

    def test_purge_keeps_base_required_and_their_dependency_closure(self):
        # alpha -> libx -> liby, vpkg via prov (first alternative wins, gamma goes); ess (Essential) -> libz;
        # req (Priority required) keeps nothing named only inside its description; config files are purged too.
        self.assertEqual(install.bringup_purge(STATUS, self.manifest), ["beta", "gamma", "gone"])

    def test_purge_refuses_a_root_without_the_base_packages(self):
        self.manifest.write_text(FIXTURE_MANIFEST + "base alpha missing\n")
        with self.assertRaisesRegex(install.ManifestError, "not installed in this root: missing"):
            install.bringup_purge(STATUS, self.manifest)

    def test_split_keeps_only_matching_destinations(self):
        kept, dropped = install.bringup_split(self.plan(), self.manifest)
        self.assertEqual(sorted(kept), ["/etc/a", "/usr/a-link", "/usr/bin/x"])
        self.assertIn("/opt/rt", dropped)
        self.assertIn("/usr/sbin/s", dropped)

    def test_pattern_matching_nothing_is_refused(self):
        self.manifest.write_text(FIXTURE_MANIFEST + self.PROFILE + "bringup /usr/bin/renamed\n")
        with self.assertRaisesRegex(install.ManifestError, "match no installed file: /usr/bin/renamed"):
            install.bringup_split(self.plan(), self.manifest)

    def test_kept_script_or_link_naming_a_dropped_file_is_refused(self):
        (self.repo / "overlay/usr/bin/x").write_text("#!/bin/sh\nexec /usr/sbin/s \"$@\"\n")
        self.manifest.write_text(FIXTURE_MANIFEST + "base alpha\nbringup /usr/bin/x /usr/a-link\n")
        items = self.plan()
        kept, dropped = install.bringup_split(items, self.manifest)
        self.assertEqual(install.bringup_dangling(items, kept, dropped),
                         [("/usr/a-link", "/etc/a"), ("/usr/bin/x", "/usr/sbin/s")])
        root = self.image_root(items)
        with self.assertRaisesRegex(install.ManifestError, "/usr/bin/x -> /usr/sbin/s"):
            install.bringup(root, items, self.manifest)
        self.assertTrue((root / "usr/sbin/s").exists())               # refused before anything was removed

    def image_root(self, items):
        root = self.tmp / "root"
        install.stage(root, items)
        (root / "var/lib/dpkg/info").mkdir(parents=True)
        (root / "var/lib/dpkg/status").write_text(STATUS)
        (root / "var/lib/dpkg/info/alpha.list").write_text("/.\n/usr\n/usr/share\n/sbin\n/sbin/getty\n")
        (root / "sbin").mkdir(exist_ok=True)
        (root / "sbin/getty").write_text("")
        (root / "etc/inittab").write_text("# comment /usr/sbin/s\nid:2:initdefault:\n"
                                          "GS0:2345:respawn:/sbin/getty -L ttyGS0\nS:2345:respawn:/usr/sbin/s -x\n")
        return root

    def test_bringup_cuts_the_tree_and_returns_its_script(self):
        items = self.plan()
        root = self.image_root(items)
        script = install.bringup(root, items, self.manifest)
        left = sorted(str(p.relative_to(root)) for p in root.rglob("*") if not p.is_dir())
        self.assertEqual(left, ["etc/a", "etc/inittab", "sbin/getty", "usr/a-link", "usr/bin/x",
                                "var/lib/dpkg/info/alpha.list", "var/lib/dpkg/status"])
        self.assertFalse((root / "opt/rt").exists())                     # a generated tree goes whole
        self.assertTrue((root / "usr/share/d").is_dir())                 # other directories stay, empty
        self.assertEqual((root / "etc/inittab").read_text(), "# comment /usr/sbin/s\nid:2:initdefault:\n"
                         "GS0:2345:respawn:/sbin/getty -L ttyGS0\n#S:2345:respawn:/usr/sbin/s -x\n")
        self.assertIn("\napt-get purge -y -qq beta gamma gone >/dev/null\n", script)
        self.assertIn("\nif [ -e /etc/init.d/svc ]; then update-rc.d svc defaults >/dev/null; "
                      "else update-rc.d svc remove >/dev/null; fi\n", script)
        self.assertIn("\nsh -c 'echo \"quoted\"' >/dev/null\n", script)
        self.assertNotIn("/usr/sbin/s --step", script)                   # its program is dropped: it ran in the image
        self.assertLess(script.index("policy-rc.d\n"), script.index("apt-get purge"))
        self.assertTrue(script.endswith("\nldconfig\napt-get clean\nrm -f /var/cache/ldconfig/aux-cache\n"))
        self.assertEqual(subprocess.run(["sh", "-n"], input=script, text=True).returncode, 0)

    def test_policy_stops_package_scripts_touching_services_and_goes_away(self):
        items = self.plan()
        root = self.image_root(items)
        script = install.bringup(root, items, self.manifest).replace("/usr/sbin/policy-rc.d", str(root / "policy"))
        script = script.replace("apt-get purge", "%s || echo $? > %s; true" % (root / "policy", root / "denied"))
        cut = script.index("\nif [ -e /etc/init.d/svc ]")        # this host is not the target: stop before services
        subprocess.run(["sh", "-c", script[:cut]], check=True)
        self.assertEqual((root / "denied").read_text(), "101\n")
        self.assertFalse((root / "policy").exists())

    def test_package_file_replaced_by_a_dropped_destination_is_refused(self):
        items = self.plan()
        root = self.image_root(items)
        with (root / "var/lib/dpkg/info/alpha.list").open("a") as listing:
            listing.write("/usr/sbin/s\n")
        with self.assertRaisesRegex(install.ManifestError, "lose package files the image replaces: /usr/sbin/s"):
            install.bringup(root, items, self.manifest)


class RealManifestTests(unittest.TestCase):
    """The tracked manifest: readable, one source per destination, every non-build source tracked."""

    def placeholder_plan(self):
        """The real manifest's plan with placeholders for build outputs, and the untracked sources it used."""
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        fake_rt = tmp / "android-rt"
        (fake_rt / "system/bin").mkdir(parents=True)
        (fake_rt / "system/bin/linker").write_text("x")
        (fake_rt / "android-props.defaults").write_text("x")
        tracked = install.git_files(REPO, ".")
        untracked = []

        def resolve(rel):
            if rel == "build/android-rt" or rel.startswith("build/android-rt/"):
                return fake_rt / rel[len("build/android-rt"):].lstrip("/")
            if rel in tracked or any(name.startswith(rel.rstrip("/") + "/") for name in tracked):
                return REPO / rel
            untracked.append(rel)
            placeholder = tmp / "out" / rel
            file = placeholder / "x" if rel == "tools/telephony/carrierconfig/stock" else placeholder   # a folder, by hand
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("built\n")
            return placeholder

        return install.plan(REPO, resolve), untracked, tmp

    def test_plans_with_build_outputs_as_placeholders(self):
        items, untracked, tmp = self.placeholder_plan()
        self.assertFalse([r for r in untracked if not r.startswith(("build/", "kbuild-bt/", "tools/telephony/carrierconfig/stock"))],
                         "only build outputs may be untracked sources")
        for dest in ("/usr/local/bin/flip-ui", "/usr/local/sbin/busybox", "/usr/local/sbin/flip-contacts",
                     "/usr/share/flip/cb-default-channels", "/usr/local/lib/flip/carrierconfig/carrier_config.py",
                     "/etc/ld.so.preload", "/etc/flip/autostart-modem", "/system",
                     "/usr/lib/modules/4.14.186-gf745a32-dirty/extra/hci_vhci.ko"):
            self.assertIn(dest, items)
        self.assertTrue(any(d.startswith("/usr/share/flip/carrierconfig/") for d in items))
        stage = tmp / "stage"
        install.stage(stage, items)
        self.assertEqual((stage / "etc/flip/autostart-modem").read_bytes(), b"")

    def test_debian_lock_holds_every_manifest_package_and_no_retired_one(self):
        snapshots, pinned = install.debian_lock()
        self.assertEqual(snapshots, sorted(snapshots))
        self.assertEqual(set(install.packages()) - set(pinned), set())
        self.assertEqual(set(install.retired_packages()) & set(pinned), set())
        self.assertEqual({arch for _, arch in pinned.values()}, {"armhf", "all"})
        sources = install.snapshot_sources(snapshots)
        self.assertEqual(len(sources), 3 * len(snapshots))
        self.assertTrue(all(s.startswith("deb [check-valid-until=no] https://snapshot.debian.org/archive/debian")
                            for s in sources))

    def test_lock_install_and_check_name_each_difference(self):
        lock = Path(self.enterContext(tempfile.TemporaryDirectory())) / "debian.lock"
        lock.write_text("# comment\nsnapshot 20261121T000000Z\nlibc6 2.41-1 armhf\nzlib1g 1:1.3 armhf\ntzdata 2026c all\n")
        query = "libc6 2.41-1 armhf\nzlib1g 1:1.2 armhf\nextra 1 armhf\n"
        self.assertEqual(install.lock_install(query, lock), ["tzdata=2026c", "zlib1g=1:1.3"])
        self.assertEqual(install.lock_differences(query, lock),
                         ["zlib1g 1:1.2, the lock has 1:1.3", "tzdata missing (the lock has 2026c)",
                          "extra 1 installed, not in the lock"])
        exact = "libc6 2.41-1 armhf\nzlib1g 1:1.3 armhf\ntzdata 2026c all\n"
        self.assertEqual((install.lock_install(exact, lock), install.lock_differences(exact, lock)), ([], []))
        for bad in ("snapshot 2026-11-21\n", "libc6 2.41\n", "snapshot 20261121T000000Z\nlibc6 1 armhf\nlibc6 2 armhf\n",
                    "libc6 1 armhf\n"):
            lock.write_text(bad)
            with self.assertRaises(install.ManifestError):
                install.debian_lock(lock)

    def test_an_install_removes_what_the_manifest_no_longer_installs(self):
        items, _, _ = self.placeholder_plan()
        self.assertIn(install.INSTALLED, items)
        listed = items[install.INSTALLED].data.decode().splitlines()
        self.assertEqual(listed, sorted(listed))
        self.assertIn("/usr/local/bin/flip-ui", listed)
        self.assertNotIn("/opt/android", listed)                            # directories are not listed
        previous = "/usr/local/bin/flip-ui\n/usr/share/flip/dropped\n../escape\n/a/../b\n"
        gone = install.retire_paths(previous, items)
        self.assertIn("/usr/share/flip/dropped", gone)
        self.assertIn("/usr/share/doc/flip2/copyright", gone)               # a gone line
        self.assertNotIn("/usr/local/bin/flip-ui", gone)                    # still installed
        self.assertFalse([p for p in gone if ".." in p])
        self.assertNotIn("/opt/android/system/x", install.retire_paths("/opt/android/system/x\n", items))  # a replaced tree
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "usr/share/flip").mkdir(parents=True); (root / "usr/share/doc/flip2").mkdir(parents=True)
        (root / "usr/share/flip/installed.list").write_text("/usr/share/flip/dropped\n/usr/share/flip/a-dir\n")
        (root / "usr/share/flip/dropped").write_text("x"); (root / "usr/share/flip/a-dir").mkdir()
        (root / "usr/share/doc/flip2/copyright").write_text("old")
        self.assertEqual(install.retire(root, items), ["/usr/share/doc/flip2/copyright", "/usr/share/flip/dropped"])
        self.assertFalse((root / "usr/share/doc/flip2").exists())            # its emptied folder too
        self.assertTrue((root / "usr/share/flip/a-dir").is_dir())            # never a directory

    def test_stock_roots_are_what_a_release_leaves_out(self):
        self.assertEqual(install.stock_roots(), ["/etc/android-props.defaults", "/opt/android"])
        manifest = Path(self.enterContext(tempfile.TemporaryDirectory())) / "manifest.txt"
        manifest.write_text("build-tree build/android-rt /opt/android\n"
                            "file 0644 build/android-rt/a.defaults build/tools/ours /etc/x/\n"
                            "file 0644 build/android-rt/vendor/b /opt/android/vendor/b\n"
                            "tree build/rootfs-overlay /\n")
        self.assertEqual(install.stock_roots(manifest), ["/etc/x/a.defaults", "/opt/android"])
        self.assertTrue(install.under("/opt/android/vendor/b", ["/opt/android"]))
        self.assertFalse(install.under("/opt/android-other", ["/opt/android"]))
        self.assertEqual(install.outermost(["/a/b", "/a", "/ab", "/c/d"]), ["/a", "/ab", "/c/d"])

    def test_bootstrap_and_configure_use_the_lock(self):
        bootstrap = (REPO / "build/bootstrap-rootfs.sh").read_text()
        for needle in ('"$M" base', '"$M" snapshot', "snapshot.debian.org/archive/debian/$snapshot"):
            self.assertIn(needle, bootstrap)
        configure = (REPO / "build/configure-rootfs.sh").read_text()
        for needle in ('"$M" lock-install', '"$M" sources', '"$M" lock-check', "Dir::Etc::SourceList"):
            self.assertIn(needle, configure)
        self.assertIn("./bootstrap-rootfs.sh rootfs", (REPO / "build/build-all.sh").read_text())

    def test_bringup_root_keeps_what_stage_2_needs_and_nothing_it_does_not(self):
        items, _, _ = self.placeholder_plan()
        kept, dropped = install.bringup_split(items)
        self.assertEqual(install.bringup_dangling(items, kept, dropped), [])
        # USB network, /dev and /state (flip-hw), host keys (flip-firstboot), the boot commit (flip-bootok,
        # flip-commit), the dead-man and reboot2 for a supervised install.
        for dest in ("/etc/init.d/flip-hw", "/etc/init.d/flip-firstboot", "/etc/init.d/flip-bootok",
                     "/usr/local/sbin/flip-commit", "/usr/local/sbin/flip-deadman", "/usr/local/sbin/busybox",
                     "/usr/local/sbin/reboot2", "/etc/mdev.conf"):
            self.assertIn(dest, kept)
        for dest in ("/opt/android", "/system", "/usr/local/bin/flip-ui", "/etc/init.d/flip-radio",
                     "/etc/init.d/flip-android", "/etc/ld.so.preload", "/usr/local/lib/libalsa-time-compat.so"):
            self.assertIn(dest, dropped)
        self.assertLess(len(kept), 20)

    def test_build_and_deploy_carry_no_second_install_list(self):
        configure = (REPO / "build/configure-rootfs.sh").read_text()
        deploy = (REPO / "tools/flip-deploy.sh").read_text()
        for text, name in ((configure, "configure-rootfs.sh"), (deploy, "flip-deploy.sh")):
            self.assertRegex(text, r'("\$M"|install/install\.py") stage ', name)
            self.assertNotRegex(text, r"(?m)^\s*(install -m|install -d|cp -a|\"\$\{RS\[@\]\}\")", name)
        self.assertEqual(len(re.findall(r"(?m)^rsync ", deploy)), 1)

    def test_post_install_restores_person_permissions_after_ids(self):
        # stage() and rsync -p reset implicit directory modes. Reapply the same
        # ownership component used at boot before any restarted GUI may write.
        commands = list(install.lines("run"))
        ids = ["/usr/local/sbin/flip-android-ids"]
        handover = ["/usr/local/sbin/flip-person-data"]
        self.assertEqual(commands.count(ids), 1)
        self.assertEqual(commands.count(handover), 1)
        self.assertEqual(commands.index(handover), commands.index(ids) + 1)
        script = install.commands()
        self.assertIn("set -e\n", script)
        self.assertLess(script.index("flip-android-ids >/dev/null"),
                        script.index("flip-person-data >/dev/null"))

    def test_state_patterns_compile_and_match_known_writers(self):
        states = install.state_patterns()
        for path in ("/etc/flip/flight_mode", "/etc/flip/autostart-wifi", "/etc/flip/alert_amber",
                     "/etc/init.d/.depend.boot", "/etc/flip/audio_dev", "/etc/flip/alarm_snooze"):
            self.assertTrue(any(rx.match(path) for rx, _ in states), path)
        for path in ("/etc/flip/autostart-modem", "/etc/flip/address-baseline.json", "/etc/flip/no-gui",
                     "/etc/flip/radio-ril-first"):
            self.assertFalse(any(rx.match(path) for rx, _ in states), path)


if __name__ == "__main__":
    unittest.main()
