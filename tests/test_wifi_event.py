"""flip-wifi-event: a saved network joined at any time gets an address (commands mocked, private directories).
python3 -I -m unittest discover -s tests -p test_wifi_event.py"""
import json
import os
import shutil
import socket
import threading
import time
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools/platform/wifi/flip-wifi-event"
STUB = r'''#!/usr/bin/python3 -IB
import json, os, sys, time
from pathlib import Path
root = Path(os.environ["WIFI_TEST_ROOT"]); name = os.path.basename(sys.argv[0])
with (root / "calls").open("a") as log: log.write(json.dumps([name] + sys.argv[1:]) + "\n")
if name == "wpa_cli":
    if "get_network" in sys.argv:
        print((root / "ssid").read_text() if (root / "ssid").exists() else "486f6d654e6574")
    else:
        print((root / "status").read_text() if (root / "status").exists() else "wpa_state=DISCONNECTED")
if name == "ip" and "show" in sys.argv and (root / "has-address").exists(): print("3: wlan0    inet 192.0.2.7/24 brd 192.0.2.255 scope global wlan0")
if name == "ip" and "flush" in sys.argv: (root / "has-address").unlink(missing_ok=True)
def renewers():
    import subprocess
    return subprocess.run(["pgrep", "-f", str(root / "bin/dhcpcd") + " --renewer"], capture_output=True, text=True).stdout.split()
if name == "dhcpcd" and "--renewer" in sys.argv:          # as dhcpcd after a lease: stays to renew it, with a helper
    if os.fork() == 0:                                     # that names the address only, as "[BOOTP proxy] ADDRESS"
        os.execv(sys.argv[0], [sys.argv[0], "--helper", "192.0.2.7"])
    time.sleep(3600)
if name == "dhcpcd" and "--helper" in sys.argv:          # leaves with its parent, as dhcpcd's do (seen on the phone)
    parent = os.getppid()
    while os.getppid() == parent: time.sleep(0.05)
if name == "dhcpcd" and "-w" in sys.argv:                 # acquire: wait for an address, then go to the background
    if (root / "dhcp-hangs").exists(): time.sleep(30)
    if (root / "dhcp-fails").exists(): sys.exit(1)
    if not (root / "no-address").exists(): (root / "has-address").touch()
    if (root / "after-dhcp-status").exists(): (root / "status").write_text((root / "after-dhcp-status").read_text())
    if os.fork() == 0:
        os.setsid(); os.execv(sys.argv[0], [sys.argv[0], "--renewer", sys.argv[-1]])
if name == "dhcpcd" and ("-k" in sys.argv or "-x" in sys.argv):   # release (tells the server) or exit
    if "-k" in sys.argv and (root / "release-hangs").exists(): time.sleep(30)
    for pid in renewers(): os.kill(int(pid), 15)
    if "-k" in sys.argv: (root / "has-address").unlink(missing_ok=True)
'''


class WifiEvent(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="flip-wifi-event-"); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name); (self.root / "bin").mkdir()
        for name in ("ip", "dhcpcd", "wpa_cli"):
            stub = self.root / "bin" / name; stub.write_text(STUB); stub.chmod(0o755)
        self.env = dict(PATH=f"{self.root}/bin:/usr/bin:/bin", WIFI_TEST_ROOT=str(self.root), FLIP_WIFI_RUN=str(self.root / "run"),
                        FLIP_WIFI_KMSG=str(self.root / "kmsg"), FLIP_WIFI_DHCP_WAIT="2", FLIP_WIFI_RELEASE_WAIT="1",
                        FLIP_WIFI_CLIENT_SCOPE=str(self.root) + "/")
        self.addCleanup(lambda: subprocess.run(["pkill", "-f", str(self.root / "bin/dhcpcd")]))   # a renewer left

    def event(self, name, network=None, iface="wlan0"):
        if name in ('CONNECTED','ACQUIRE'):
            (self.root/'status').write_text('wpa_state=COMPLETED\nid='+str(network if network is not None else 0)+'\n')
        elif name=='DISCONNECTED': (self.root/'status').write_text('wpa_state=DISCONNECTED\n')
        env = dict(self.env, **({"WPA_ID": str(network)} if network is not None else {}))
        return subprocess.run(["sh", str(SCRIPT), iface, name], env=env, capture_output=True, timeout=30).returncode

    def calls(self):
        path = self.root / "calls"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def requests(self):
        return [c for c in self.calls() if c[0] == "dhcpcd" and "-w" in c]

    def lease_calls(self):
        """The lease client's calls in order: acquire, release (-k), exit (-x)."""
        return ["acquire" if "-w" in c else "release" if "-k" in c else "exit" if "-x" in c else "?"
                for c in self.calls() if c[0] == "dhcpcd" and "--renewer" not in c and "--helper" not in c]

    def test_joining_later_or_another_network_asks_for_an_address(self):
        self.assertEqual(self.event("CONNECTED", 0), 0)                        # came into range after boot
        self.assertEqual(self.requests(), [["dhcpcd", "-f", "/usr/share/flip/dhcpcd.conf", "-4", "-w", "-t", "40", "-m", "0", "wlan0"]])
        self.assertEqual((self.root / "run/network").read_text(), "0:486f6d654e6574\n")
        self.assertEqual(self.event("CONNECTED", 0), 0)                        # another access point, same network
        self.assertEqual(len(self.requests()), 1)                              # address still good: nothing asked
        self.assertEqual(self.event("CONNECTED", 2), 0)                        # moved to a different saved network
        self.assertEqual(len(self.requests()), 2)
        # old address released before the new request; an orderly exit may follow the release when the client is
        # still there (release_address), as it is under load: release, then at most exits, then the request
        calls = self.lease_calls(); earlier = len(calls) - 2 - calls[-2::-1].index("acquire")
        between = calls[earlier + 1:-1]
        self.assertEqual(calls[-1], "acquire")
        self.assertTrue(between and between[0] == "release" and set(between[1:]) <= {"exit"}, calls)
        self.assertEqual((self.root / "run/network").read_text(), "2:486f6d654e6574\n")

    def test_after_a_disconnect_the_next_association_always_asks_again(self):
        self.assertEqual(self.event("CONNECTED", 1), 0)
        self.assertEqual(self.event("DISCONNECTED"), 0)
        self.assertFalse((self.root / "run/network").exists())
        self.assertEqual(self.event("CONNECTED", 1), 0)                        # same network, but the lease may be gone
        self.assertEqual(len(self.requests()), 2)

    def helpers(self):
        return subprocess.run(["pgrep", "-f", str(self.root / "bin/dhcpcd") + " --helper"], capture_output=True, text=True).stdout.split()

    def test_a_helper_naming_only_the_address_is_stopped_with_its_client(self):
        """dhcpcd's helpers may name the address, not the interface (on the phone: "[BOOTP proxy] 192.168.8.102"):
        they are the client's descendants, and none is left after a release."""
        self.assertEqual(self.event("CONNECTED", 1), 0)
        deadline = time.monotonic() + 3
        while not self.helpers() and time.monotonic() < deadline: time.sleep(.05)
        self.assertTrue(self.helpers())
        self.assertEqual(self.event("DISCONNECTED"), 0)
        self.assertEqual(self.helpers(), [])

    def test_a_disconnect_gives_the_address_up_so_mobile_data_can_take_over(self):
        self.assertEqual(self.event("CONNECTED", 1), 0)
        self.assertTrue((self.root / "has-address").exists())
        self.assertEqual(self.event("DISCONNECTED"), 0)
        self.assertFalse((self.root / "has-address").exists())                # no stale default route via wlan0
        self.assertIn("release", self.lease_calls())
        self.assertFalse((self.root / "run/network").exists())

    def test_same_network_without_an_address_asks_again(self):
        self.assertEqual(self.event("CONNECTED", 1), 0)
        (self.root / "has-address").unlink()                                   # lease lost meanwhile
        self.assertEqual(self.event("CONNECTED", 1), 0)
        self.assertEqual(len(self.requests()), 2)

    def test_no_address_is_reported_bounded_and_leaves_no_claim(self):
        (self.root / "dhcp-fails").touch()
        self.assertEqual(self.event("CONNECTED", 3), 1)
        self.assertFalse((self.root / "run/network").exists())
        self.assertIn("ERROR: no address obtained", (self.root / "kmsg").read_text())
        (self.root / "dhcp-fails").unlink(); (self.root / "dhcp-hangs").touch()
        import time
        started = time.monotonic()
        self.assertEqual(self.event("CONNECTED", 3), 1)                        # a server that never answers
        self.assertLess(time.monotonic() - started, 10)
        self.assertFalse((self.root / "run/network").exists())
        (self.root / "dhcp-hangs").unlink()
        self.assertEqual(self.event("CONNECTED", 3), 0)                        # and the next event works

    def test_a_failed_request_on_a_new_network_does_not_keep_the_old_network_as_current(self):
        self.assertEqual(self.event("CONNECTED", 1), 0)
        (self.root / "dhcp-fails").touch()
        self.assertEqual(self.event("CONNECTED", 2), 1)                        # moved; the new network gives no address
        self.assertFalse((self.root / "run/network").exists())                 # network 1 is not "current" any more
        (self.root / "dhcp-fails").unlink()
        self.assertEqual(self.event("CONNECTED", 1), 0)                        # back on network 1: must ask again
        self.assertEqual(len(self.requests()), 3)

    def test_unknown_network_id_other_interfaces_and_other_events(self):
        self.assertEqual(self.event("CONNECTED"), 0); self.assertEqual(self.event("CONNECTED"), 0)   # current control status remains authoritative
        self.assertEqual(len(self.requests()), 1)
        before = len(self.calls())
        self.assertEqual(self.event("CONNECTED", 0, iface="p2p0"), 0)
        self.assertEqual(self.event("WPS-SUCCESS", 0), 0)
        self.assertEqual(subprocess.run(["sh", str(SCRIPT)], env=self.env).returncode, 0)
        self.assertEqual(len(self.calls()), before)

    def test_events_are_handled_one_at_a_time(self):
        import fcntl, time
        (self.root / "run").mkdir()
        with open(self.root / "run/event.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            (self.root/'status').write_text('wpa_state=COMPLETED\nid=4\n')
            process = subprocess.Popen(["sh", str(SCRIPT), "wlan0", "CONNECTED"], env=dict(self.env, WPA_ID="4"))
            time.sleep(.5)
            self.assertEqual(self.requests(), [])                              # waits its turn
        self.assertEqual(process.wait(timeout=20), 0)
        self.assertEqual(len(self.requests()), 1)

    def test_same_id_with_a_different_network_is_not_treated_as_the_old_lease(self):
        self.assertEqual(self.event('CONNECTED',0),0)
        (self.root/'ssid').write_text('43616665')
        self.assertEqual(self.event('CONNECTED',0),0)
        self.assertEqual(len(self.requests()),2)
        self.assertEqual((self.root/'run/network').read_text(),'0:43616665\n')

    def test_stale_event_does_not_change_current_connection(self):
        self.assertEqual(self.event('CONNECTED',2),0)
        env=dict(self.env,WPA_ID='0')
        self.assertEqual(subprocess.run(['sh',str(SCRIPT),'wlan0','CONNECTED'],env=env).returncode,0)
        self.assertEqual(subprocess.run(['sh',str(SCRIPT),'wlan0','DISCONNECTED'],env=env).returncode,0)
        self.assertEqual(len(self.requests()),1)
        self.assertTrue((self.root/'run/network').exists())
        (self.root/'status').write_text('wpa_state=DISCONNECTED\n')
        self.assertEqual(subprocess.run(['sh',str(SCRIPT),'wlan0','CONNECTED'],env=env).returncode,0)
        self.assertEqual(subprocess.run(['sh',str(SCRIPT),'wlan0','ACQUIRE'],env=env).returncode,2)
        self.assertEqual(len(self.requests()),1)

    def test_roaming_during_dhcp_and_success_without_an_address_cannot_claim_readiness(self):
        (self.root/'after-dhcp-status').write_text('wpa_state=COMPLETED\nid=2\n')
        self.assertEqual(self.event('ACQUIRE',1),2)
        self.assertFalse((self.root/'run/network').exists())
        self.assertFalse((self.root/'has-address').exists())
        (self.root/'after-dhcp-status').unlink();(self.root/'no-address').touch()
        self.assertEqual(self.event('ACQUIRE',1),2)
        self.assertFalse((self.root/'run/network').exists())

    def test_current_lease_record_is_private(self):
        """Nobody but root and the radio group (flip-mobiled, stock's radio user) reads it; radio may list the
        directory (inotify needs read on it: a passable-only 0710 left flip-mobiled unable to watch, on the phone)."""
        self.assertEqual(self.event('ACQUIRE',0),0)
        self.assertEqual((self.root/'run').stat().st_mode&0o777,0o750)
        self.assertEqual((self.root/'run/network').stat().st_mode&0o777,0o640)

    def test_releasing_a_previous_lease_is_bounded(self):
        # Telling the server is best effort: what must hold is that the hung release and the old client are gone and
        # the old address dropped before the new request (not a failure of the whole connection).
        self.assertEqual(self.event('ACQUIRE',1),0)                            # a lease, and its renewer
        (self.root/'release-hangs').touch()
        started=time.monotonic()
        self.assertEqual(self.event('ACQUIRE',0),0)                            # another network
        self.assertLess(time.monotonic()-started,10)
        self.assertEqual(self.lease_calls(),['acquire','release','exit','acquire'])
        self.assertIn('address release not sent',(self.root/'kmsg').read_text())
        hung=subprocess.run(['pgrep','-f',f'{self.root}/bin/dhcpcd -4 -k'],capture_output=True).stdout.split()
        self.assertEqual(hung,[])

    def test_an_address_that_cannot_be_dropped_stops_the_request(self):
        (self.root/'has-address').touch(); (self.root/'release-hangs').touch(); (self.root/'bin/ip').write_text(
            STUB.replace('if name == "ip" and "flush" in sys.argv: (root / "has-address").unlink(missing_ok=True)','')); 
        self.assertEqual(self.event('ACQUIRE',0),1)
        self.assertFalse(self.requests())
        self.assertFalse((self.root/'run/network').exists())


@unittest.skipUnless(shutil.which('wpa_cli'),'real wpa_cli required for control-protocol check')
class WifiActionProtocol(unittest.TestCase):
    def test_real_client_dispatches_control_events_without_a_wireless_interface(self):
        # Genuine host client, synthetic UNIX control socket; no Wi-Fi or DHCP commands.
        with tempfile.TemporaryDirectory(prefix='flip-wpa-action-') as d:
            root=Path(d);control=socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM)
            control.bind(d+'/wlan0');control.settimeout(.1)
            action=root/'action'
            action.write_text('#!/usr/bin/python3\nimport os,sys,json\nfrom pathlib import Path\nwith Path('+repr(d+'/events')+').open("a") as f:f.write(json.dumps({"args":sys.argv[1:],"id":os.getenv("WPA_ID")})+"\\n")\n')
            action.chmod(0o755);stopping=threading.Event();peers=[]
            def serve():
                while not stopping.is_set():
                    try:message,peer=control.recvfrom(4096)
                    except socket.timeout:continue
                    control.sendto(b'PONG\n' if message==b'PING' else b'OK\n',peer)
                    if message==b'ATTACH':peers.append(peer)
            worker=threading.Thread(target=serve);worker.start()
            process=subprocess.Popen(['wpa_cli','-i','wlan0','-p',d,'-G','60','-a',str(action)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            try:
                deadline=time.monotonic()+3
                while not peers and time.monotonic()<deadline:time.sleep(.01)
                self.assertTrue(peers,'client did not attach')
                control.sendto(b'<3>CTRL-EVENT-CONNECTED - Connection to 00:11:22:33:44:55 completed [id=3 id_str=]',peers[0])
                deadline=time.monotonic()+3
                while not (root/'events').exists() and time.monotonic()<deadline:time.sleep(.01)
                events=[json.loads(line) for line in (root/'events').read_text().splitlines()]
                self.assertEqual(events,[{'args':['wlan0','CONNECTED'],'id':'3'}])
            finally:
                process.terminate();process.wait(timeout=3);stopping.set();worker.join(timeout=2);control.close()


if __name__ == "__main__":
    unittest.main()
