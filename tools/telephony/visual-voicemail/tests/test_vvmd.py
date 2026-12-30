#!/usr/bin/env python3
"""vvmd as this phone has it, against a real mail server (Dovecot, TLS) and message bus. Run by ../test.sh, as root in its
container. Every number, name and password here is made up."""
import base64
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest

VVMD = sys.argv.pop(1)
SIM, OTHER = "ab" * 32, "cd" * 32
STATUS = "//VVM:STATUS:st={st};rc=0;srv=vvm.test;ipt={port};u=box;pw={pw};lang=en;g_len=180;vs_len=10;pw_len=4-9"
SYNC = "//VVM:SYNC:ev=NM;id=77;c=1;t=v;s=2025550110;dt=29/12/2026 13:16 -0500;l=3"
SOUND = b"#!AMR\n" + (b"\x3c" + bytes(31)) * 150        # 3 s of AMR 12.2


def run(*command, **more):
    return subprocess.run(command, check=True, capture_output=True, text=True, **more).stdout


def mail(sender="VOICE=+12025550110@vvm.test", date="Mon, 21 Dec 2026 13:16:58 +0000", sound=SOUND, name="voicemail.amr",
         kind="audio/amr", boundary="_Part_9_1"):
    text = base64.encodebytes(sound).decode()
    head = (f"From: {sender}\n" if sender else "") + "To: VOICE=+12025550199@vvm.test\n" + (f"Date: {date}\n" if date else "")
    return (head + f'MIME-Version: 1.0\nContent-Type: multipart/mixed; boundary="{boundary}"\nMessage-Context: voice-message\n\n'
            f"--{boundary}\nContent-Transfer-Encoding: 7bit\nContent-Type: text/plain; charset=ISO-8859-1\n\nA voicemail.\n"
            f"--{boundary}\nContent-Transfer-Encoding: base64\nContent-Type: {kind}\n"
            f'Content-Disposition: attachment; size={len(sound)};filename="{name}"\n\n{text}--{boundary}--\n').replace("\n", "\r\n").encode()


class Server:
    """Dovecot with one mailbox, whose files are the test's to look at and change (Maildir: new/, cur/, flags in names)."""
    def __init__(self, root):
        self.root = Path(root)
        self.box = self.root / "mail/box"
        self.password = "4711"
        run("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=vvm.test", "-addext",
            "subjectAltName=DNS:vvm.test", "-keyout", str(self.root / "key.pem"), "-out", str(self.root / "cert.pem"))
        with open("/etc/ssl/certs/ca-certificates.crt", "a") as trusted:
            trusted.write((self.root / "cert.pem").read_text())
        self.write_users()
        (self.root / "dovecot.conf").write_text(f"""
dovecot_config_version = 2.4.0
dovecot_storage_version = 2.4.0
base_dir = {self.root}/run
log_path = {self.root}/log
protocols = imap
mail_driver = maildir
mail_path = {self.root}/mail/%{{user}}
mail_inbox_path = {self.root}/mail/%{{user}}
mail_uid = mail
mail_gid = mail
first_valid_uid = 1
auth_mechanisms = plain login
auth_failure_delay = 0
ssl = required
ssl_server_cert_file = {self.root}/cert.pem
ssl_server_key_file = {self.root}/key.pem
passdb passwd-file {{
  passwd_file_path = {self.root}/users
}}
userdb static {{
  fields {{
    uid = mail
    gid = mail
    home = {self.root}/mail/%{{user}}
  }}
}}
""")
        self.process = None

    def write_users(self):
        (self.root / "users").write_text(f"box:{{PLAIN}}{self.password}\n")

    def start(self):
        (self.root / "mail").mkdir(exist_ok=True)
        shutil.chown(self.root / "mail", "mail", "mail")
        self.process = subprocess.Popen(["dovecot", "-F", "-c", str(self.root / "dovecot.conf")], stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", 143), 1).close()
                return
            except OSError:
                time.sleep(0.05)
        raise RuntimeError((self.root / "log").read_text())

    def stop(self):
        if self.process:
            self.process.terminate()
            self.process.wait()
        self.process = None

    def empty(self):
        shutil.rmtree(self.box, ignore_errors=True)

    def leave(self, content, name, heard=False):
        for folder in ("new", "cur", "tmp"):
            (self.box / folder).mkdir(parents=True, exist_ok=True)
        (self.box / ("cur" if heard else "new") / (name + (":2,S" if heard else ""))).write_bytes(content)
        run("chown", "-R", "mail:mail", str(self.box))

    def names(self):
        """{name: heard} of what is in the mailbox."""
        files = [p.name for folder in ("new", "cur") for p in (self.box / folder).glob("*")]
        return {name.split(",")[0].split(":")[0]: "S" in name.partition(":2,")[2] for name in files}

    def remove(self, name):
        for path in self.box.glob(f"*/{name}*"):
            path.unlink()


class VoicemailTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        root = Path(cls.folder.name)
        root.chmod(0o755)
        cls.server = Server(root)
        cls.server.start()
        cls.bus = subprocess.Popen(["dbus-daemon", "--session", "--print-address", "--nofork"], stdout=subprocess.PIPE, text=True)
        cls.address = cls.bus.stdout.readline().strip()

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()
        cls.bus.terminate()
        cls.bus.wait()
        cls.folder.cleanup()

    def setUp(self):
        self.home = Path(tempfile.mkdtemp(dir=self.folder.name))
        self.server.empty()
        self.server.password = "4711"
        self.server.write_users()
        if not self.server.process:
            self.server.start()
        self.daemon = None
        self.begin()

    def tearDown(self):
        self.end()

    def begin(self):
        self.log = open(self.home / "log", "a")
        self.daemon = subprocess.Popen([VVMD], env={**os.environ, "HOME": str(self.home), "TZ": "UTC",
                                                    "DBUS_SESSION_BUS_ADDRESS": self.address,
                                                    # vvmd leaks a little at each start and message; it ends when idle
                                                    "ASAN_OPTIONS": "detect_leaks=0"}, stdout=self.log, stderr=self.log)
        self.until(lambda: "org.kop316.vvm" in run("busctl", "--address=" + self.address, "list", "--acquired"))

    def end(self):
        if self.daemon and self.daemon.poll() is None:
            self.daemon.terminate()
        status = self.daemon.wait(10)
        self.log.close()
        text = (self.home / "log").read_text()
        self.assertEqual(status, 0, text)               # a sanitizer's report ends it with another
        self.assertNotIn("runtime error", text)
        self.assertNotIn("CRITICAL", text)
        self.assertNotIn(self.server.password, text)    # never the mailbox password

    def until(self, true, seconds=15):
        end = time.monotonic() + seconds
        while not true():
            if time.monotonic() > end:
                self.fail("not in time; vvmd says:\n" + (self.home / "log").read_text())
            time.sleep(0.05)

    def call(self, method, *arguments, path="/org/kop316/vvm/flip", interface="org.flip.VisualVoicemail"):
        signature = ("s" * len(arguments),) if arguments else ()
        out = run("busctl", "--address=" + self.address, "--json=short", "call", "org.kop316.vvm", path, interface, method,
                  *signature, *arguments)
        return json.loads(out)["data"] if out.strip() else None

    def on(self, kind="cvvm", sim=SIM):
        self.call("TurnOn", sim, kind, "//VVM", "310")

    def state(self):
        path = self.home / "state"
        return path.read_text().strip() if path.exists() else None

    def rows(self):
        path = self.home / "list"
        return [dict(zip(("id", "time", "heard", "seconds", "caller", "sound"), line.split("\t")))
                for line in path.read_text().splitlines()] if path.exists() else None

    def ready(self, **more):
        """On, the carrier's status text there, the first sync done."""
        self.on()
        self.call("Text", STATUS.format(**{"st": "R", "port": 143, "pw": self.server.password, **more}))
        self.until(lambda: "UIDValidity" in (self.home / ".vvm" / SIM / "vvm").read_text())
        self.synced()

    def synced(self):
        """Wait for the sync asked for to end: calls are answered in order, and a sync holds them."""
        self.call("Sync")
        time.sleep(0.1)
        self.call("Compose", "status")

    def message(self, method, identifier):
        self.call(method, path=f"/org/kop316/vvm/{SIM}/{identifier}", interface="org.kop316.vvm.Message")

    def test_turning_on_waits_for_the_carrier(self):
        self.assertIsNone(self.state())
        self.on()
        self.assertEqual((self.state(), self.rows()), ("waiting", []))
        self.assertEqual(self.call("Compose", "activate"), ["Activate:dt=6"])
        self.assertEqual(self.call("Compose", "deactivate"), ["Deactivate:dt=6"])
        self.end()
        self.begin()
        self.assertEqual(self.call("Open", SIM, "cvvm", "//VVM", "310"), [True])
        self.assertEqual(self.state(), "waiting")

    def test_protocols_have_their_own_texts(self):
        for kind, text in (("vvm3", "STATUS"), ("ios", "STATE")):
            self.on(kind)
            self.assertEqual(self.call("Compose", "status"), [text])

    def test_voicemails_come_and_stay_with_the_carrier(self):
        self.server.leave(mail(), "1.first")
        self.server.leave(mail("VOICE=+12025550111@vvm.test", "Tue, 22 Dec 2026 08:00:00 -0500"), "2.second", heard=True)
        self.ready()
        rows = self.rows()
        self.assertEqual([(r["time"], r["heard"], r["seconds"], r["caller"]) for r in rows],
                         [("1797944400", "1", "3", "+12025550111"), ("1797859018", "0", "3", "+12025550110")])
        for row in rows:
            self.assertEqual(Path(row["sound"]).read_bytes(), SOUND)
            self.assertEqual(os.stat(row["sound"]).st_mode & 0o077, 0)
        self.assertEqual(self.state(), "ready")
        # both still there, and the download did not mark the first as heard
        self.assertEqual(self.server.names(), {"1.first": False, "2.second": True})
        ids = [r["id"] for r in rows]
        self.synced()
        self.assertEqual([r["id"] for r in self.rows()], ids)       # none downloaded twice

    def test_a_new_one_is_told_by_text(self):
        self.ready()
        self.assertEqual(self.rows(), [])
        self.server.leave(mail(), "1.first")
        self.call("Text", SYNC)
        self.until(lambda: self.rows())

    def test_hearing_and_deleting_reach_the_carrier(self):
        self.server.leave(mail(), "1.first")
        self.server.leave(mail(date="Tue, 22 Dec 2026 13:16:58 +0000"), "2.second")
        self.ready()
        newest, oldest = self.rows()
        self.message("MarkRead", newest["id"])
        self.assertEqual([r["heard"] for r in self.rows()], ["1", "0"])
        self.until(lambda: self.server.names() == {"1.first": False, "2.second": True})
        self.message("Delete", oldest["id"])
        self.assertEqual([r["id"] for r in self.rows()], [newest["id"]])
        self.assertFalse(Path(oldest["sound"]).exists())
        self.until(lambda: self.server.names() == {"2.second": True})
        self.synced()
        self.assertEqual(len(self.rows()), 1)

    def test_what_calling_voicemail_does_shows_here(self):
        self.server.leave(mail(), "1.first")
        self.server.leave(mail(date="Tue, 22 Dec 2026 13:16:58 +0000"), "2.second")
        self.ready()
        self.server.remove("1.first")
        path = next(self.server.box.glob("*/2.second*"))
        path.rename(self.server.box / "cur" / "2.second:2,S")
        self.synced()
        self.assertEqual([r["heard"] for r in self.rows()], ["1"])

    def test_without_service_it_is_told_later(self):
        self.server.leave(mail(), "1.first")
        self.server.leave(mail(date="Tue, 22 Dec 2026 13:16:58 +0000"), "2.second")
        self.ready()
        newest, oldest = self.rows()
        self.server.stop()
        self.message("Delete", newest["id"])
        self.message("MarkRead", oldest["id"])
        self.until(lambda: self.state() == "offline")
        self.call("Text", SYNC)                         # a new one is told of all the same
        self.until(lambda: self.state() == "offline new")
        self.end()                                      # and the phone is switched off
        self.begin()
        self.server.start()
        self.assertEqual(self.call("Open", SIM, "cvvm", "//VVM", "310"), [True])
        self.assertEqual([(r["id"], r["heard"]) for r in self.rows()], [(oldest["id"], "1")])
        self.synced()
        self.assertEqual(self.server.names(), {"1.first": True})
        self.assertEqual((self.state(), len(self.rows())), ("ready", 1))

    def test_a_renumbered_mailbox_never_loses_another_voicemail(self):
        self.server.leave(mail(), "1.first")
        self.ready()
        self.server.stop()
        self.message("Delete", self.rows()[0]["id"])    # UID 1, not told yet
        self.until(lambda: self.state() == "offline")
        self.server.empty()                             # the carrier moves the mailbox: UID 1 is now another voicemail
        time.sleep(1.1)                                 # (its UIDVALIDITY is a time in seconds)
        self.server.leave(mail("VOICE=+12025550122@vvm.test"), "9.other")
        self.server.start()
        self.synced()
        self.assertEqual(self.server.names(), {"9.other": False})
        self.assertEqual([r["caller"] for r in self.rows()], ["+12025550122"])

    def test_a_refused_login_waits_for_the_carrier(self):
        self.on()
        self.call("Text", STATUS.format(st="R", port=143, pw="0000"))
        self.until(lambda: self.state() == "refused")
        self.synced()
        self.assertEqual(self.state(), "refused")
        self.call("Text", STATUS.format(st="R", port=143, pw="4711"))
        self.until(lambda: self.state() == "ready")

    def test_the_phones_own_path(self):
        """From the carrier's text as the modem gives it to the list and back, with flip-vvm and the message store."""
        repo, root = Path("/repo"), self.home / "root"
        sys.path[:0] = [str(repo / "build/rootfs-overlay/usr/local/lib/flip"), str(repo / "tools/platform/sqlite-durability/inbound-dedup")]
        import pdus
        from message_store import MessageStore
        for name in ("run/flip", "etc/flip", "var/lib/flip", "store/messages"):
            (root / name).mkdir(parents=True)
        (root / "var/lib/flip/vvm").symlink_to(self.home)
        (root / "run/flip/voicemail-config.json").write_text(json.dumps({"identity": SIM}))
        (root / "etc/flip/carrier.json").write_text(json.dumps({"sim_fingerprint": SIM, "operator": "310260", "carrier": "Mint Mobile"}))
        (root / "sms").write_text(f'#!/bin/sh\necho "$*" >> {root}/sent\n')
        (root / "sms").chmod(0o755)
        environment = dict(FLIP_VVM_ROOT=str(root), FLIP_VVM_SMS=str(root / "sms"), FLIP_VVM_CARRIERS="/src/carriers.json", PYTHONPATH="/src",
                           FLIP_SMS_STORE=str(root / "store"), FLIP_SMS_INBOX=str(root / "store/messages"), DBUS_SYSTEM_BUS_ADDRESS=self.address)
        os.environ.update(environment)
        store = MessageStore()
        self.addCleanup(store.close)

        def vvm(*arguments):
            return run("python3", "-B", str(repo / "build/rootfs-overlay/usr/local/sbin/flip-vvm"), *arguments)

        def receive(text, first):
            parts = [text[i:i + 60] for i in range(0, len(text), 60)]
            for number, part in enumerate(parts, 1):
                pdu = pdus.deliver(part, sender="127", concat=(first, len(parts), number) if parts[1:] else None)
                (root / f"store/messages/{first}-{number}-n1.r{'0' * 16}.pdu").write_text(pdu + "\n")
            store.ingest()
            vvm("texts")

        self.assertEqual(vvm("open"), "off\n")
        vvm("on")
        self.assertEqual((root / "sent").read_text(), "control 127 Activate:dt=6\n")
        self.assertEqual(self.state(), "waiting")
        self.server.leave(mail(), "1.first")
        receive(STATUS.format(st="R", port=143, pw="4711"), 7)
        self.until(lambda: self.state() == "ready" and self.rows())
        self.server.leave(mail(date="Tue, 22 Dec 2026 13:16:58 +0000"), "2.second")
        receive(SYNC, 8)
        self.until(lambda: len(self.rows()) == 2)
        self.assertEqual((store.list(), store.voicemail_texts()), ([], []))
        newest, oldest = self.rows()
        vvm("heard", newest["id"])
        vvm("delete", oldest["id"])
        self.until(lambda: self.server.names() == {"2.second": True})
        self.assertEqual(vvm("open"), "on\n")
        vvm("off")
        self.assertEqual((root / "sent").read_text().splitlines()[-1], "control 127 Deactivate:dt=6")
        self.assertEqual((self.state(), vvm("open")), (None, "off\n"))

    def test_asking_again_waits_again(self):
        self.on()
        self.call("Text", STATUS.format(st="U", port=143, pw="0000"))
        self.until(lambda: self.state() == "unavailable")
        self.on()
        self.assertEqual(self.state(), "waiting")

    def test_a_line_without_it(self):
        for status in "UBP":
            self.on()
            self.call("Text", f"//VVM:STATUS:st={status};rc=4")
            self.until(lambda: self.state() == "unavailable")

    def test_odd_voicemails_do_not_stop_the_others(self):
        self.server.leave(mail(sender=None, date="Wed, 23 Dec 2026 13:16:58 +0000"), "1.hidden")
        self.server.leave(b"Subject: x\r\n\r\nno voicemail\r\n", "2.nothing")
        self.server.leave(mail(name="../../../../escaped.amr"), "3.path")
        self.server.leave(mail(date=None), "4.undated")
        wav = b"RIFF" + bytes(4) + b"WAVEfmt " + bytes(12) + (16000).to_bytes(4, "little") + bytes(12) + bytes(32000)
        self.server.leave(mail(date="Mon, 14 Dec 2026 13:16:58 +0000", sound=wav, name="a.wav", kind="audio/wav"), "5.wav")
        self.ready()
        rows = self.rows()
        self.assertEqual(len(rows), 4)
        self.assertLess(abs(int(rows[0]["time"]) - time.time()), 120)       # the undated one: when it came
        self.assertEqual([r["caller"] for r in rows[1:]], ["", "+12025550110", "+12025550110"])
        self.assertEqual(rows[3]["seconds"], "2")
        store = self.home / ".vvm" / SIM
        for row in rows:
            self.assertEqual(Path(row["sound"]).resolve().parent, store.resolve())
        self.assertFalse(list(Path(self.folder.name).glob("**/escaped.amr")))
        self.synced()
        self.assertEqual(len(self.rows()), 4)
        self.assertEqual(len(self.server.names()), 5)                       # and nothing is removed for it

    def test_turning_off_forgets_the_phone_only(self):
        self.server.leave(mail(), "1.first")
        self.ready()
        self.call("TurnOff")
        self.assertEqual(sorted(p.name for p in self.home.iterdir()), [".vvm", "log"])
        self.assertEqual(list((self.home / ".vvm").iterdir()), [])
        self.assertEqual(self.server.names(), {"1.first": False})
        self.assertEqual(self.call("Open", SIM, "cvvm", "//VVM", "310"), [False])

    def test_another_sim_shows_nothing_of_the_first(self):
        self.server.leave(mail(), "1.first")
        self.ready()
        self.assertEqual(self.call("Open", OTHER, "cvvm", "//VVM", "310"), [False])
        self.assertEqual((self.state(), self.rows()), (None, None))
        self.assertEqual(self.call("Open", SIM, "cvvm", "//VVM", "310"), [True])
        self.assertEqual(len(self.rows()), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
