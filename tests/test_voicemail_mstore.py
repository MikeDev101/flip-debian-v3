"""T-Mobile US's voicemail service (tools/telephony/visual-voicemail/voicemail_mstore.py) through flip-vvm, on the host. The
service is a stand-in that answers as the real one did (2026-12-30); its login is checked. Numbers and sounds are made up."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_visual_voicemail as phone                    # noqa: E402
from test_visual_voicemail import ROOT, SBIN, SIM, SYNC   # noqa: E402

# flip-ut's part: a connection and keys. The server's state is server.json; its log, asked
FLIP_UT = '''
import base64, json, os, sys, types, urllib.parse
from pathlib import Path
sys.path.insert(0, %r)
import ut_gba
HERE = Path(__file__).parent
KS, RAND, IMPI = bytes(range(32)), bytes(16), "someone@example.org"
class Refused(Exception): pass
def settings(): return {}
def guarded(work):
    try: return work()
    except OSError as e: raise Refused("no connection") from e
class Network:
    def __init__(self, config):
        assert config["root"] == "https://wsg.t-mobile.com/"
        self.identity, self.key = types.SimpleNamespace(impi=IMPI), "old"
    def keys(self, anew=False):
        self.key = "new" if anew else self.key
        return {"ks": KS.hex(), "rand": RAND.hex(), "btid": self.key}
    def once(self, method, path, body, headers):
        server = json.loads((HERE / "server.json").read_text())
        if server.get("down"): raise ConnectionError
        assert headers["User-Agent"] == "3gpp-gba"
        realm = "3GPP-bootstrapping@inner.example.org"
        asked = {"WWW-Authenticate": f'Digest realm="{realm}", nonce="n", qop="auth", algorithm=MD5'}
        given = ut_gba.challenge(headers.get("Authorization"))
        key = base64.b64encode(ut_gba.ks_naf(KS, RAND, IMPI, "wsg.t-mobile.com", bytes.fromhex("010001002F")))
        uri = urllib.parse.unquote(path)
        good = given and ut_gba.challenge(ut_gba.digest(ut_gba.challenge(asked["WWW-Authenticate"]), "new", key, method, uri,
                                                        cnonce=given["cnonce"])[0])
        if not good or given["response"] != good["response"] or given["uri"] != uri or given["username"] != "new" or server.get("refuse"):
            return 401, asked, b""
        base = "/phone20/mStoreRelay/oemclient/nms/v1/ums/tel%%3A%%2B12025550199"
        assert path.startswith(base); what = path[len(base):]; document = json.loads(body) if body else None
        with open(HERE / "asked", "a") as log: print(f"{method} {what}", file=log)
        def reply(answer, status=200, **more):
            (HERE / "server.json").write_text(json.dumps(server))
            return status, more, answer if isinstance(answer, bytes) else json.dumps(answer).encode()
        if what == "/vvmserviceProfile":
            if method == "PUT":
                server["on"] = document["vvmserviceProfile"]["attributes"]["attribute"] == [{"name": "vvmon", "value": ["true"]}] and not server.get("never")
                return reply(b"")
            return reply({"vvmserviceProfile": {"attributes": {"attribute": [{"name": "vvmon", "value": [str(server["on"]).lower()]}]}}})
        if not server["on"]: return reply({"error": "MSTORE"}, 403)
        if what == "/objects/operations/search":
            at = int(document["selectionCriteria"].get("fromCursor", 0)); page = server["objects"][at:at + 2]
            if not page: return reply(b"", 204)
            return reply({"objectList": {"object": page, **({"cursor": str(at + 2)} if server["objects"][at + 2:] else {})}})
        if what.startswith("/objects/operations/"):
            document = document["bulkDelete" if method == "DELETE" else "bulkUpdate"]
            paths = [o["resourceURL"].partition("/objects/")[2] for o in document["objects"]["objectReference"]]
            mine = lambda o: o["resourceURL"].partition("/objects/")[2] in paths
            if method == "DELETE": server["objects"] = [o for o in server["objects"] if not mine(o)]
            else:
                assert (document["operation"], document["flags"]) == ("AddFlag", {"flag": ["\\\\Seen"]})
                for o in filter(mine, server["objects"]): o["flags"]["flag"] = ["\\\\Seen"]
            return reply({"bulkResponseList": {"response": []}})
        if what.startswith("/objects/sound/"):
            if what.endswith(str(server.get("broken"))): return reply({"error": "MSTORE"}, 504)
            data = b"#!AMR\\n" + bytes([4] + [0] * 12) * 50
            return reply(base64.encodebytes(data), **{"Content-Transfer-Encoding": "base64"})
        raise AssertionError(what)
''' % str(ROOT / "tools/telephony/ut/lib")
INNER = "https://wsg.t-mobile.com:443/phone20/mStoreRelay?path=http://inner.example.org:8082/oemclient/nms/v1/ums/tel%3a%2b12025550199/objects/"


def voicemail(number, caller="12025550110@tmo.com", heard=False, kind="audio/amr"):
    about = {"content-duration": "11", "date": f"2026-12-30T05:0{number}:02Z", "from": caller, "message-context": "voice-message"}
    return {"attributes": {"attribute": [{"name": k, "value": [v]} for k, v in about.items()]},
            "flags": {"flag": ["\\Seen" if heard else "\\Recent"]}, "resourceURL": f"{INNER}folder%3a{number}",
            "payloadPart": [{"contentType": kind, "href": f"{INNER}sound/{number}"}]}


class Mstore(unittest.TestCase):
    sim, receive, open_store = (getattr(phone.VisualVoicemail, name) for name in ("sim", "receive", "open_store"))

    def setUp(self):
        phone.VisualVoicemail.setUp(self)
        self.sim(vvm_type_string="vvm_type_cvvm", vvm_destination_number_string="122")
        (self.top / "ut.py").write_text(FLIP_UT)
        (self.top / "mmcli").write_text("#!/bin/sh\necho 'modem.generic.own-numbers.value[1]              : 12025550199'\n")
        (self.top / "systemctl").write_text('#!/bin/sh\necho "$(basename "$0") $*" >> "$(dirname "$0")/timers"\n')
        (self.top / "systemd-run").write_text((self.top / "systemctl").read_text())
        for name in ("mmcli", "systemctl", "systemd-run"):
            (self.top / name).chmod(0o755)
        self.env.update(FLIP_UT=str(self.top / "ut.py"), FLIP_VVM_MMCLI=str(self.top / "mmcli"), PATH=f"{self.top}:{os.environ['PATH']}")
        self.shown = self.top / "var/lib/flip/vvm"
        self.server(on=False, objects=[])

    def server(self, **changes):
        path = self.top / "server.json"
        path.write_text(json.dumps({**(json.loads(path.read_text()) if path.exists() else {}), **changes}))

    def there(self):
        return json.loads((self.top / "server.json").read_text())["objects"]

    def vvm(self, *arguments, status=0, said=""):
        done = subprocess.run([str(SBIN / "flip-vvm"), *arguments], env=self.env, capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stderr), (status, said))
        return done.stdout

    def sync(self):
        """As vortex-voicemail-sync does it: only when wanted."""
        wanted = self.top / "run/flip-vvm/wanted"
        self.assertTrue(wanted.exists())
        wanted.unlink()
        return self.vvm("sync")

    def state(self):
        return (self.shown / "state").read_text().strip()

    def rows(self):
        return [line.split("\t") for line in (self.shown / "list").read_text().splitlines()]

    def turn_on(self, *objects):
        self.server(objects=list(objects))
        self.assertEqual(self.vvm("open"), "off\n")
        self.vvm("on")
        self.assertEqual(self.state(), "waiting busy")
        self.sync()
        self.assertEqual(self.state(), "ready")

    def test_on_list_and_sounds(self):
        self.turn_on(voicemail(3), voicemail(2, "Anonymous", True), voicemail(1, kind="image/tiff"), voicemail(0, "442079460000@tmo.com"))
        rows = self.rows()
        first = 1798607102                              # 2026-12-30T05:05:02Z is 1798607102: five minutes after voicemail(0)
        self.assertEqual([row[1:5] for row in rows], [[str(first - 120), "0", "11", "+12025550110"], [str(first - 180), "1", "11", ""],
                                                      [str(first - 300), "0", "11", "442079460000"]])
        for row in rows:
            self.assertRegex(row[0], r"^[0-9a-f]{40}$")
            self.assertTrue(Path(row[5]).read_bytes().startswith(b"#!AMR\n"))
            self.assertEqual(Path(row[5]).stat().st_mode & 0o777, 0o600)
        asked = (self.top / "asked").read_text()
        self.assertEqual(asked.count("GET /objects/sound/"), 3)
        self.assertEqual(self.vvm("open"), "on\n")
        self.sync()
        self.assertEqual((self.top / "asked").read_text().count("GET /objects/sound/"), 3)      # each fetched once

    def test_an_empty_mailbox(self):
        self.turn_on()
        self.assertEqual(self.rows(), [])

    def test_heard_and_delete_reach_the_service(self):
        self.turn_on(voicemail(2), voicemail(1))
        newest, oldest = self.rows()
        self.server(down=True)
        self.vvm("heard", newest[0])
        self.vvm("delete", oldest[0])
        self.assertEqual([(row[0], row[2]) for row in self.rows()], [(newest[0], "1")])         # here at once
        self.assertFalse(Path(oldest[5]).exists())
        self.sync()
        self.assertEqual(self.state(), "offline")
        self.assertEqual(len(self.there()), 2)
        self.server(down=False)
        self.vvm("open")
        self.sync()
        self.assertEqual([o["flags"]["flag"] for o in self.there()], [["\\Seen"]])
        self.assertEqual([(row[0], row[2]) for row in self.rows()], [(newest[0], "1")])
        kept = json.loads(next(self.shown.glob("mstore/*/mailbox.json")).read_text())
        self.assertEqual((kept["heard"], kept["deleted"]), ([], []))
        self.vvm("delete", "0" * 40, status=1, said="No such voicemail\n")

    def test_changes_made_by_calling_voicemail(self):
        self.turn_on(voicemail(2), voicemail(1))
        self.server(objects=[voicemail(2, heard=True)])
        gone = Path(self.rows()[1][5])
        self.vvm("open")
        self.sync()
        self.assertEqual([row[2] for row in self.rows()], ["1"])
        self.assertFalse(gone.exists())

    def test_the_carriers_indication_brings_it(self):
        self.turn_on()
        self.server(objects=[voicemail(1)])
        store = self.receive(SYNC, port=1808)
        store._voicemail({"waiting": True, "count": -1})
        self.assertTrue(store.voicemail_indicated)
        self.vvm("texts")
        self.assertEqual(self.state(), "ready new busy")            # no alert before the exchange is over
        self.assertEqual(self.open_store().voicemail_texts(), [])
        self.server(down=True)
        self.sync()
        self.assertEqual(self.state(), "offline new")
        self.server(down=False)
        self.vvm("open")
        self.sync()
        self.assertEqual((self.state(), len(self.rows())), ("ready", 1))

    def test_without_connection_it_tries_again_a_few_times(self):
        self.turn_on()
        self.server(down=True)
        self.vvm("open")
        self.sync()
        for _ in range(5):
            self.vvm("sync")
        timers = re.findall(r"--on-active=(\d+)", (self.top / "timers").read_text())
        self.assertEqual(timers, ["60", "300", "900", "3600"])

    def test_one_sound_that_fails_loses_nothing(self):
        self.server(broken=2)
        self.server(objects=[voicemail(3), voicemail(2), voicemail(1)])
        self.vvm("on")
        self.sync()
        self.assertEqual((self.state(), [bool(row[5]) for row in self.rows()]), ("ready", [True, False, True]))
        self.assertIn("--on-active=60", (self.top / "timers").read_text())
        self.vvm("heard", self.rows()[1][0])
        self.server(broken=None)
        self.vvm("open")
        self.sync()
        self.assertEqual((self.state(), len(self.rows())), ("ready", 3))
        self.assertEqual([(row[2], bool(row[5])) for row in self.rows()], [("0", True), ("1", True), ("0", True)])

    def test_refusals(self):
        self.server(down=True)
        self.vvm("on", status=1, said="Carrier not reached. Check connection\n")
        self.server(down=False, never=True)
        self.vvm("on", status=1, said="Carrier refused\n")
        self.assertFalse((self.shown / "state").exists())
        self.server(never=False)
        self.turn_on(voicemail(1))
        self.server(on=False)
        self.vvm("open")
        self.sync()
        self.assertEqual(self.state(), "unavailable")
        self.vvm("again")
        self.sync()
        self.assertEqual((self.state(), len(self.rows())), ("ready", 1))
        self.server(refuse=True)
        self.vvm("open")
        self.sync()
        self.assertEqual(self.state(), "refused")

    def test_off_forgets_here_and_leaves_the_carriers(self):
        self.turn_on(voicemail(1))
        self.vvm("off")
        self.assertEqual([p.name for p in self.shown.rglob("*") if p.is_file()], [])
        self.assertEqual(len(self.there()), 1)
        self.assertEqual(self.vvm("open"), "off\n")
        self.receive(SYNC, port=1808)
        self.vvm("texts")
        self.assertFalse((self.top / "run/flip-vvm/wanted").exists())
        self.assertFalse((self.shown / "state").exists())

    def test_another_sims_voicemails_are_not_shown(self):
        self.turn_on(voicemail(1))
        other = "cd" * 32
        self.sim(vvm_type_string="vvm_type_cvvm", vvm_destination_number_string="122", identity=other)
        carrier = self.top / "etc/flip/carrier.json"
        carrier.write_text(carrier.read_text().replace(SIM, other))
        self.assertEqual(self.vvm("open"), "off\n")
        self.assertFalse((self.shown / "list").exists())
        self.sim(operator="26201", name="Telekom")
        self.vvm("open")
        self.sim(vvm_type_string="vvm_type_cvvm", vvm_destination_number_string="122")
        self.assertEqual(self.vvm("open"), "on\n")
        self.sync()
        self.assertEqual(len(self.rows()), 1)

    def test_a_damaged_record_is_made_again(self):
        self.turn_on(voicemail(1))
        next(self.shown.glob("mstore/*/mailbox.json")).write_text("{")
        self.vvm("open")
        self.sync()
        self.assertEqual((self.state(), len(self.rows())), ("ready", 1))


if __name__ == "__main__":
    unittest.main()
