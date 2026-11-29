"""The cellular links' router advertisements route only sockets bound to them (stock netd: accept_ra=2,
accept_ra_rt_table=-1000, use_oif_addrs_only=1, rule "oif LINK lookup ifindex+1000"), set at boot, asserted again by
flip-ims before the IMS daemons start. Real scripts; fake /proc/sys, /sys/class/net, `ip` and vendor daemons.
python3 -I tests/test_cellular_ipv6.py"""
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "build/rootfs-overlay/usr/local/sbin/flip-cellular-ipv6"
IMS = ROOT / "build/rootfs-overlay/usr/local/sbin/flip-ims"
BOOT = ROOT / "build/rootfs-overlay/etc/init.d/flip-android"

# `ip` as the kernel answers it: rules and routes kept in two files, every call logged.
FAKE_IP = r'''#!/usr/bin/python3
import os, sys
d = os.environ["FAKE_NET"]; a = sys.argv[1:]
open(d + "/ip.log", "a").write(" ".join(a) + "\n")
def lines(name):
    try: return open(d + "/" + name).read().splitlines()
    except FileNotFoundError: return []
if a[:4] == ["-6", "rule", "show", "pref"]:
    for line in lines("rules"):
        if line.startswith(a[4] + ":"): print(line)
elif a[:3] == ["-6", "rule", "add"]:
    if os.path.exists(d + "/rule-fails"): sys.exit(2)
    open(d + "/rules", "a").write("%s:\tfrom all oif %s lookup %s\n" % (a[4], a[6], a[8]))
elif a[:4] == ["-6", "route", "show", "table"]:
    for line in lines("routes"):
        table, rest = line.split(" ", 1)
        if table == a[4] and rest.startswith("default ") and " dev %s " % a[7] in rest + " ": print(rest)
'''


def links(root, **indexes):
    for name, index in indexes.items():
        conf = root / "conf" / name
        conf.mkdir(parents=True)
        for key, value in (("accept_ra", "1"), ("accept_ra_rt_table", "0"), ("use_oif_addrs_only", "0"),
                           ("autoconf", "1")):
            (conf / key).write_text(value + "\n")
        (root / "net" / name).mkdir(parents=True)
        (root / "net" / name / "ifindex").write_text("%d\n" % index)


class Helper(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="flip-cellular-ipv6-"); self.addCleanup(self.tmp.cleanup)
        self.root = root = Path(self.tmp.name)
        (root / "bin").mkdir(); (root / "bin/ip").write_text(FAKE_IP); (root / "bin/ip").chmod(0o755)
        # the 4058G's links: ccmni0..ccmni10 (IMS on ccmni0), the modem LAN link, Wi-Fi, and the kernel's templates
        links(root, ccmni0=5, ccmni1=6, ccmni10=15, **{"ccmni-lan": 16, "wlan0": 20, "default": 0, "all": 0})
        self.env = dict(os.environ, PATH="%s:%s" % (root / "bin", os.environ["PATH"]), FAKE_NET=str(root),
                        FLIP_IPV6_CONF=str(root / "conf"), FLIP_NET_SYS=str(root / "net"))

    def run_helper(self, *links):
        return subprocess.run(["sh", HELPER, *links], env=self.env, capture_output=True, text=True, timeout=10)

    def value(self, link, key):
        return (self.root / "conf" / link / key).read_text().strip()

    def ip_log(self):
        path = self.root / "ip.log"
        return path.read_text().splitlines() if path.exists() else []

    def test_boot_sets_stock_netd_values_and_the_bound_socket_rule_on_every_cellular_link_only(self):
        result = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stderr)
        for link in ("ccmni0", "ccmni1", "ccmni10"):
            self.assertEqual([self.value(link, k) for k in ("accept_ra", "accept_ra_rt_table", "use_oif_addrs_only")],
                             ["2", "-1000", "1"], link)
            self.assertEqual(self.value(link, "autoconf"), "1")            # IMS keeps its SLAAC address
        for link in ("ccmni-lan", "wlan0", "default", "all"):              # Wi-Fi keeps main-table routing
            self.assertEqual([self.value(link, k) for k in ("accept_ra", "accept_ra_rt_table", "use_oif_addrs_only")],
                             ["1", "0", "0"], link)
        self.assertEqual(sorted((self.root / "rules").read_text().splitlines()),
                         ["21005:\tfrom all oif ccmni0 lookup 1005", "21006:\tfrom all oif ccmni1 lookup 1006",
                          "21015:\tfrom all oif ccmni10 lookup 1015"])
        self.assertFalse([c for c in self.ip_log() if "flush" in c])     # nothing learned yet: main untouched

    def test_a_second_run_changes_nothing(self):
        self.run_helper()
        stamps = {p: p.stat().st_mtime_ns for p in (self.root / "conf").glob("ccmni*/*")}
        time.sleep(0.02)
        result = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual({p: p.stat().st_mtime_ns for p in stamps}, stamps)
        self.assertEqual(len((self.root / "rules").read_text().splitlines()), 3)
        self.assertEqual(len([c for c in self.ip_log() if c.startswith("-6 rule add ")]), 3)

    def test_routes_learned_into_main_before_go_only_once_the_link_table_has_its_own_default(self):
        self.run_helper("ccmni0")                                           # a running phone: RA default still in main
        self.assertNotIn("-6 route flush table main dev ccmni0 proto ra", self.ip_log())
        (self.root / "routes").write_text("1005 default via fe80::1 dev ccmni0 proto ra metric 1024\n")
        self.run_helper("ccmni0")                                           # the next RA landed in table 1005
        self.assertIn("-6 route flush table main dev ccmni0 proto ra", self.ip_log())

    def test_a_link_that_cannot_be_set_fails_without_stopping_the_others(self):
        target = self.root / "conf/ccmni1/accept_ra_rt_table"
        target.unlink(); target.symlink_to("/dev/null")                    # takes the write, never holds the value
        result = self.run_helper()
        self.assertEqual(result.returncode, 1)
        self.assertIn("ccmni1: accept_ra_rt_table not set", result.stderr)
        self.assertEqual(self.value("ccmni0", "accept_ra_rt_table"), "-1000")
        self.assertEqual(self.value("ccmni10", "accept_ra_rt_table"), "-1000")
        self.assertNotIn("ccmni1 ", (self.root / "rules").read_text())

    def test_a_refused_rule_fails(self):
        (self.root / "rule-fails").touch()
        result = self.run_helper("ccmni0")
        self.assertEqual(result.returncode, 1)
        self.assertIn("ccmni0: rule not added", result.stderr)

    def test_only_cellular_links_are_accepted(self):
        for link in ("wlan0", "ccmni-lan", "ccmni", "ccmni2x", "default"):
            with self.subTest(link=link):
                result = self.run_helper(link)
                self.assertEqual(result.returncode, 1)
                self.assertIn("not a cellular link", result.stderr)
        self.assertEqual(self.value("wlan0", "accept_ra_rt_table"), "0")
        self.assertEqual(self.ip_log(), [])
        result = self.run_helper("ccmni7")                                  # not registered by the kernel
        self.assertEqual((result.returncode, result.stderr.strip()), (1, "flip-cellular-ipv6: ccmni7: no such link"))


class Boot(unittest.TestCase):
    def test_boot_applies_it_before_any_vendor_service(self):
        start = BOOT.read_text().split("\nstart)", 1)[1].split("\n\t;;", 1)[0]
        self.assertIn("\n\tflip-cellular-ipv6 ||", start)
        self.assertLess(start.index("flip-cellular-ipv6"), start.index("start-stop-daemon"))   # android-shim


class ImsReady(unittest.TestCase):
    """flip-ims on vendor.volte_md_status=ready (every modem start): the policy first, then the IMS daemons,
    and a failing policy never holds IMS back."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="flip-ims-ipv6-"); self.addCleanup(self.tmp.cleanup)
        root = self.root = Path(self.tmp.name)
        for name in ("vbin", "sock", "radio", "state"):
            (root / name).mkdir()
        self.events = root / "events"
        for name in ("volte_md_status", "volte_imsm_93", "volte_stack", "volte_ua", "volte_imcb"):
            daemon = root / "vbin" / name
            daemon.write_text('#!/bin/sh\necho %s >> "%s"\nexec sleep 30 >/dev/null 2>&1\n' % (name, self.events))
            daemon.chmod(0o755)
        script = {"sockrun": '#!/bin/sh\nwhile [ "$1" != -- ]; do shift; done; shift; exec "$@"\n',
                  "at": '#!/bin/sh\ncase "$1" in \'AT+CEREG?\') echo "+CEREG: 2,1"; echo OK ;; *) echo OK ;; esac\n',
                  "policy": '#!/bin/sh\necho policy >> "%s"\nexit "${FAKE_POLICY_EXIT:-0}"\n' % self.events}
        for name, text in script.items():
            (root / name).write_text(text); (root / name).chmod(0o755)
        (root / "props").write_text("vendor.volte_md_status=ready\n")
        self.env = dict(os.environ, FLIP_IMS_VBIN=str(root / "vbin"), FLIP_IMS_RUN="", FLIP_IMS_AS="",
                        FLIP_IMS_SOCKRUN=str(root / "sockrun"), FLIP_IMS_SOCKDIR=str(root / "sock"),
                        FLIP_IMS_RADIODIR=str(root / "radio"), FLIP_ANDROID_PROPS=str(root / "props"),
                        FLIP_IMS_STATE=str(root / "state"), FLIP_AT=str(root / "at"),
                        FLIP_IMS_AUTOCFG="1,0,0,0,1,1", FLIP_CELLULAR_IPV6=str(root / "policy"),
                        FLIP_MODEM_SOCK=str(root / "modem.sock"))
        self.addCleanup(self.stop_daemons)

    def stop_daemons(self):
        for pid in (self.root / "state").glob("*.pid"):
            try:
                os.kill(int(pid.read_text()), signal.SIGKILL)
            except (ValueError, ProcessLookupError):
                pass

    def react(self, policy_exit):
        result = subprocess.run(["sh", IMS, "_react"], env=dict(self.env, FAKE_POLICY_EXIT=str(policy_exit)),
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        end = time.monotonic() + 5
        while len(self.events.read_text().split()) < 6:                    # policy + five daemons
            self.assertLess(time.monotonic(), end, self.events.read_text()); time.sleep(0.05)
        return self.events.read_text().split(), result.stderr

    def test_the_policy_precedes_the_ims_daemons(self):
        events, _ = self.react(0)
        self.assertLess(events.index("policy"), events.index("volte_imsm_93"))
        self.assertTrue((self.root / "state/configured").exists())

    def test_a_failing_policy_never_holds_ims_back(self):
        events, stderr = self.react(1)
        self.assertIn("cellular IPv6 policy incomplete", stderr)
        self.assertLessEqual({"volte_imsm_93", "volte_stack", "volte_ua", "volte_imcb"}, set(events))
        self.assertTrue((self.root / "state/configured").exists())


if __name__ == "__main__":
    unittest.main()
