#!/usr/bin/env python3
"""flip-ut on the host: the real program against a SIM, a modem socket and a carrier played by fake_network.py.
Nothing leaves this machine. Run: python3 -B test_flip_ut.py"""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
PROGRAM = next(p for p in (HERE.parent / "flip-ut", HERE / "flip-ut") if p.exists())
sys.path[:0] = [str(HERE), str(PROGRAM.parent / "lib")]
import fake_network as fake                                                                   # noqa: E402
import ut_gba                                                                                 # noqa: E402
import ut_simservs as simservs                                                                # noqa: E402

VOICEMAIL = "+15555550199"
# The shape of a carrier whose voicemail is a rule: unanswered calls go to the mailbox; one rule with conditions of its own
DIVERSION = f'''<?xml version="1.0" encoding="UTF-8"?>
<ss:communication-diversion xmlns:ss="{simservs.SS}" xmlns:cp="{simservs.CP}" xmlns:x="urn:carrier" active="true"><ss:NoReplyTimer>25</ss:NoReplyTimer>
<cp:ruleset>
 <cp:rule id="vm-1"><cp:conditions><ss:no-answer/></cp:conditions><cp:actions><ss:forward-to><ss:target>tel:{VOICEMAIL}</ss:target><ss:notify-caller>false</ss:notify-caller></ss:forward-to></cp:actions></cp:rule>
 <cp:rule id="own" x:mark="keep"><cp:conditions><ss:not-registered/><ss:busy/></cp:conditions><cp:actions><ss:forward-to><ss:target>sip:mailbox@ims.example.net</ss:target></ss:forward-to></cp:actions></cp:rule>
 <cp:rule id="u"><cp:conditions><ss:rule-deactivated/></cp:conditions><cp:actions><ss:forward-to><ss:target>tel:5555550123;phone-context=ims.example.net</ss:target></ss:forward-to></cp:actions></cp:rule>
</cp:ruleset></ss:communication-diversion>'''.encode()
WAITING = f'<communication-waiting xmlns="{simservs.SS}" active="true"/>'.encode()


class Formulas(unittest.TestCase):
    def test_fake_sim_is_the_standards(self):                                     # TS 35.208 4.3, test set 1
        rand = bytes.fromhex("23553cbe9637a89d218ae64dae47bf35")
        got = fake.milenage(rand, bytes.fromhex("ff9bb4d0b607"), bytes.fromhex("b9b9"))
        self.assertEqual([x.hex() for x in got], ["4a9ffac354dfafb3", "a54211d5e3ba50bf", "b40ba9a3c58b2a05bbf0d987b21bf8cb",
                                                  "f769bcd751044604127672711c6d3441", "aa689c648370", "451e8beca43b", "01cfaf9ec4e871e9"])

    def test_digest_is_the_standards(self):                                       # RFC 2617 3.5
        asked = ut_gba.challenge('Digest realm="testrealm@host.com", qop="auth", nonce="dcd98b7102dd2f0e8b11d0f600bfb0c093", '
                                 'opaque="5ccc069c403ebaf9f0171e9517f40e41"')
        header, _ = ut_gba.digest(asked, "Mufasa", "Circle Of Life", "GET", "/dir/index.html", cnonce="0a4f113b")
        self.assertIn('response="6629fae49393a05397450978507c4ef1"', header)

    def test_names(self):
        self.assertEqual(ut_gba.public("ims.mnc001.mcc001.3gppnetwork.org"), "ims.mnc001.mcc001.pub.3gppnetwork.org")
        self.assertEqual(ut_gba.public("msg.example.com"), "msg.example.com")
        card = SimpleNamespace(imsi=fake.IMSI, mnc="001", domain="ims.mnc001.mcc001.3gppnetwork.org")
        self.assertEqual(ut_gba.bsf_name(card), "bsf.mnc001.mcc001.pub.3gppnetwork.org")
        self.assertEqual(ut_gba.bsf_name(SimpleNamespace(mnc=None, domain="msg.example.com")), "bsf.msg.example.com")
        for uri, number in {"tel:+15555550123": "+15555550123", "tel:5555550123;phone-context=x": "5555550123",
                            "sip:+1-555-555-0123@a;user=phone": "+15555550123", "sip:mailbox@a": "", "5550123": "5550123",
                            "sip:12ab@x": ""}.items():
            self.assertEqual(simservs.number_of(uri), number, uri)


# T-Mobile US's, 2026-12-29: no name declared, three rules that are off and have no number. The outline read on the phone, written
# the one way that has its length; nothing in it is private
TMOBILE = {1: ("cfb", "busy"), 2: ("cfnry", "no-answer"), 3: ("cfnrc", "not-reachable")}


def tmobile_rule(reason, on=False, number=""):
    name, condition = TMOBILE.get(reason, ("CFU", ""))
    off, condition = "" if on else "<rule-deactivated/>", f"<{condition}/>" if condition else ""
    conditions = f"<cp:conditions>{off}{condition}</cp:conditions>" if off or condition else "<cp:conditions/>"
    target = f"<target>{number}</target>" if number else "<target/>"
    return f'<cp:rule id="{name}">{conditions}<cp:actions><forward-to>{target}</forward-to></cp:actions></cp:rule>'


def tmobile(*changed, **settings):
    rules = {reason: tmobile_rule(reason) for reason in TMOBILE}
    rules.update({reason: tmobile_rule(reason, **settings) for reason in changed})
    return f'<communication-diversion active="true"><cp:ruleset>{"".join(rules.values())}</cp:ruleset></communication-diversion>'.encode()


BARE = tmobile()


class Documents(unittest.TestCase):
    def test_names_the_carrier_did_not_declare(self):
        self.assertEqual(len(BARE), 540)
        settings = self.diversion(BARE)
        self.assertEqual(settings.xml(), BARE)
        self.assertEqual([settings.reason(r) for r in settings.rules()], [1, 2, 3])
        self.assertEqual([settings.status(r) for r in range(4)], [(False, "", 0)] * 4)
        self.assertTrue(settings.change(3, 2, "+15555550166", 20))
        written = settings.xml()
        self.assertEqual(self.diversion(written).status(2), (True, "+15555550166", 0))    # it keeps no time to ring: none is sent
        self.assertEqual([self.diversion(written).status(r) for r in (0, 1, 3)], [(False, "", 0)] * 3)
        self.assertEqual(written, tmobile(2, on=True, number="tel:+15555550166"))
        waiting = simservs.Service(b'<communication-waiting active="false"></communication-waiting>', "communication-waiting")
        self.assertFalse(waiting.active)
        for whole in (DIVERSION, WAITING):
            self.assertEqual(simservs.named(whole), (whole, []))    # one with its names stays as it came
        with self.assertRaises(simservs.DocumentError):
            self.diversion(BARE.replace(b"cp:", b"other:"))

    def diversion(self, data=DIVERSION):
        return simservs.Diversion(data, "ims.example.net")

    def test_read(self):
        d = self.diversion()
        self.assertEqual([d.status(r) for r in range(4)],
                         [(False, "5555550123", 0), (False, "", 0), (True, VOICEMAIL, 25), (False, "", 0)])

    def test_change_leaves_the_rest_as_it_was(self):
        d = self.diversion()
        self.assertTrue(d.change(3, 0, "+15555550177"))
        after = d.xml().decode()
        whole = DIVERSION.decode()
        for rule in ("vm-1", "own"):
            text = whole[whole.index(f'<cp:rule id="{rule}"'):]
            self.assertIn(text[:text.index("</cp:rule>") + 10], after)
        self.assertEqual(self.diversion(d.xml()).status(0), (True, "+15555550177", 0))
        self.assertIn('<cp:rule id="u">', after)

    def test_every_setting_from_nothing(self):
        for empty in (f'<communication-diversion xmlns="{simservs.SS}"/>', f'<s:communication-diversion xmlns:s="{simservs.SS}" active="false"/>',
                      f'<communication-diversion xmlns="{simservs.SS}" active="true"><ruleset xmlns="{simservs.CP}"/></communication-diversion>'):
            for reason in range(4):
                d = self.diversion(empty.encode())
                self.assertTrue(d.change(3, reason, "+15555550177", 20 if reason == 2 else 0))
                again = self.diversion(d.xml())
                self.assertEqual([again.status(r) for r in range(4)],
                                 [(True, "+15555550177", 0) if r == reason else (False, "", 0) for r in range(4)], empty)
                self.assertFalse(again.change(3, reason, "+15555550177", 20 if reason == 2 else 0))
                self.assertTrue(again.change(0, reason))
                off = self.diversion(again.xml())
                self.assertEqual(off.status(reason)[:2], (False, "+15555550177"))
                self.assertTrue(off.change(1, reason))
                self.assertTrue(self.diversion(off.xml()).status(reason)[0])
                self.assertTrue(off.change(4, reason))
                self.assertEqual(self.diversion(off.xml()).status(reason), (False, "", 0))

    def test_new_elements_have_their_namespaces(self):
        d = self.diversion(f'<communication-diversion xmlns="{simservs.SS}"/>'.encode())
        d.change(3, 1, "+15555550177")
        found = {(n.localName, n.namespaceURI) for n in simservs.Diversion(d.xml()).element.getElementsByTagName("*")}
        self.assertEqual(found, {(n, simservs.CP) for n in ("ruleset", "rule", "conditions", "actions")} |
                         {(n, simservs.SS) for n in ("busy", "forward-to", "target")})

    def test_turning_the_service_on_wakes_no_other_rule(self):
        d = self.diversion(DIVERSION.replace(b'active="true"', b'active="false"'))
        self.assertFalse(d.status(2)[0])
        d.change(3, 0, "+15555550177")
        again = self.diversion(d.xml())
        self.assertTrue(again.status(0)[0])
        self.assertFalse(again.status(2)[0])
        self.assertTrue(all(again.deactivated(r) for r in again.rules() if r.getAttribute("id") != "u"))

    def test_groups_and_refusals(self):
        d = self.diversion()
        d.change(3, 5, "+15555550177", 0)
        self.assertEqual([d.status(r)[0] for r in range(4)], [False, True, True, True])
        d.change(0, 4)
        self.assertEqual([d.status(r)[0] for r in range(4)], [False] * 4)
        with self.assertRaises(simservs.DocumentError):
            self.diversion(f'<communication-diversion xmlns="{simservs.SS}"/>'.encode()).change(1, 1)
        for bad in (b"", b"<a", b"<other/>", b'<!DOCTYPE a [<!ENTITY b "c">]><a>&b;</a>'):
            with self.assertRaises(simservs.DocumentError):
                self.diversion(bad)


# The program with a server of this machine in the place of the only one that is told the IMEI
IMEI_TO_LOCALHOST = """import importlib.machinery, importlib.util, sys
loader = importlib.machinery.SourceFileLoader("flip_ut", sys.argv[1])
program = importlib.util.module_from_spec(importlib.util.spec_from_loader("flip_ut", loader))
loader.exec_module(program)
assert program.IMEI_SERVER == "bsf.msg.pc.t-mobile.com"
program.IMEI_SERVER = "localhost"
sys.exit(program.main(sys.argv[2:]))"""


class Program(unittest.TestCase):
    isim = True
    before = ()

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.top = Path(folder.name)
        self.card, self.carrier = fake.Card(self.isim), fake.Carrier()
        self.carrier.elements = {"communication-diversion": DIVERSION, "communication-waiting": WAITING}
        fake.certificate(self.top)
        servers = [fake.Modem(str(self.top / "modem"), self.card), fake.start(self.carrier, fake.KeyServer),
                   fake.start(self.carrier, fake.SettingsServer, self.top)]
        fake.threading.Thread(target=servers[0].serve_forever, daemon=True).start()
        for s in servers:
            self.addCleanup(s.server_close)
            self.addCleanup(s.shutdown)
        self.config = {"root": f"https://localhost:{servers[2].server_port}/", "bsf": f"localhost:{servers[1].server_port}",
                       "ca": str(self.top / "cert")}
        (self.top / "carrier").write_text('{"carrier_supports_ss_over_ut_bool": true}')
        self.env = {**os.environ, "FLIP_MODEM_SOCK": str(self.top / "modem"), "FLIP_UT_RUN": str(self.top / "run"),
                    "FLIP_UT_STATE": str(self.top / "state"), "FLIP_UT_CONFIG": str(self.top / "config"),
                    "FLIP_CARRIER_CONFIG": str(self.top / "carrier")}

    def run_program(self, *arguments, line=None):
        (self.top / "config").write_text(self.config if isinstance(self.config, str) else json.dumps(self.config))
        done = subprocess.run([sys.executable, "-B", *self.before, str(PROGRAM), *arguments], input=line, text=True, capture_output=True,
                              env=self.env, timeout=60)
        self.assertNotIn("Traceback", done.stderr)
        self.told = done.stdout + done.stderr
        self.assertFalse(self.card.open, "a SIM channel was left open")
        return done

    def ask(self, command):
        done = self.run_program("-c-", line=f"AT+FLIPSS={command}\n")
        self.assertEqual(done.returncode, 0 if done.stdout.endswith("OK\n") else 1)
        return done.stdout

    def puts(self):
        return [e for e in self.carrier.log if e[0] == "PUT"]

    def test_key_server_over_https(self):
        server = fake.start(self.carrier, fake.KeyServer, self.top)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        plain = self.config["bsf"]
        self.config["bsf"] = f"https://localhost:{server.server_port}"
        self.assertEqual(self.run_program("probe").returncode, 0, self.told)
        self.assertRegex(self.told, r"key server: connected, TLSv1")
        self.config["bsf"] = "https://" + plain                 # no encryption there: never sent without it when asked for
        (self.top / "run/session.json").unlink()
        self.assertEqual(self.run_program("probe").returncode, 1)
        self.assertIn("key server: no HTTPS", self.told)
        self.assertNotIn("not encrypted", self.told)

    def test_the_imei_goes_to_t_mobile_us_alone_and_encrypted(self):
        if not self.isim:
            return                                              # the made-up SIM's names there come from its IMSI
        server = fake.start(self.carrier, fake.KeyServer, self.top)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        plain, secure = self.config["bsf"], f"https://localhost:{server.server_port}"
        there = ("-c", IMEI_TO_LOCALHOST)
        for imsi, bsf, before, sent in ((fake.IMSI, secure, there, None), ("310260000000000", plain, there, None),
                                        ("310260000000000", secure, there, fake.IMEI), ("310260000000000", secure, (), None),
                                        ("311480000000000", secure, there, None)):
            with self.subTest(imsi=imsi[:6], bsf=bsf[:5], theirs=bool(before)):
                self.card.imsi, self.config["bsf"], self.before = imsi, bsf, before
                self.carrier.log.clear()
                (self.top / "run/session.json").unlink(missing_ok=True)
                self.assertEqual(self.run_program("probe").returncode, 0, self.told)
                self.assertEqual({e[4] for e in self.carrier.log if e[0] == "bsf"}, {sent})
                self.assertEqual("AT+CGSN" in self.card.commands, bool(sent))
                self.assertNotIn(fake.IMEI, self.told + (self.top / "run/session.json").read_text())
                self.card.commands.clear()

    def test_key_servers_refusal_in_its_own_words_without_ours(self):
        long = "QUJDREVGR0hJSktMTU5PUFFSU1Q="
        self.carrier.key_refusal = (f"<h1>Device not\n allowed</h1> {fake.IMSI}@IMS.example.net sip:+15555550100@ims.example.net "
                                    f"{fake.IMEI} 555-555-0100 {long} code 17").encode()
        self.assertEqual(self.run_program("probe").returncode, 1)
        self.assertIn("X-Reason", self.told)
        self.assertRegex(self.told, r"its words: <h1>Device not allowed</h1> #.* code 17\n")
        for private in (fake.IMSI, fake.IMEI, "5550100", "555-0100", long, *(["+#", "#@"] if self.isim else [])):
            self.assertNotIn(private, self.told)
        self.assertNotIn(": 42", self.told)                     # names of the headers, not what they say
        self.assertEqual(self.card.authentications, 0)
        self.assertEqual(self.ask("cf?0"), "ERROR ss 502\n")
        self.assertNotIn("Device", self.told)                   # the journal gets the step alone

    def test_key_server_without_a_port_is_tried_both_ways(self):
        self.config["bsf"] = "bsf.invalid"                      # RFC 2606: resolves nowhere
        self.assertEqual(self.run_program("probe").returncode, 1)
        self.assertLess(self.told.index("key server: no HTTPS"), self.told.index("key server: no HTTP ("))
        self.assertIn("Failed: no connection", self.told)
        self.assertEqual(self.card.authentications, 0)

    def test_the_menus_questions(self):
        self.assertEqual(self.ask("cf?0"), "+FLIPSS: cf,0,0,1,0,5555550123\nOK\n")
        self.assertEqual(self.ask("cf?1"), "+FLIPSS: cf,1,0,1,0,\nOK\n")
        self.assertEqual(self.ask("cf?2"), f"+FLIPSS: cf,2,1,1,25,{VOICEMAIL}\nOK\n")
        self.assertEqual(self.ask("cf?3"), "+FLIPSS: cf,3,0,1,0,\nOK\n")
        self.assertEqual(self.ask("cw?"), "+FLIPSS: cw,1\nOK\n")
        self.assertEqual(sum(e[0] == "GET" for e in self.carrier.log), 2)          # one read serves the four rows
        self.assertEqual(self.card.authentications, 1)                             # and one key all of them
        self.assertEqual(self.puts(), [])
        get = next(e for e in self.carrier.log if e[0] == "GET")
        self.assertIn("/simservs.ngn.etsi.org/users/sip:", get[1])
        self.assertIn("3gpp-gba", get[4]["User-Agent"])
        if self.isim:
            self.assertIn("sip:%2B15555550100@", get[1])

    def test_changes(self):
        self.assertEqual(self.ask("cf,3,1,5555550166"), "OK\n")
        self.assertEqual(self.ask("cf?1"), "+FLIPSS: cf,1,1,1,0,5555550166\nOK\n")
        self.assertIn(b"tel:5555550166;phone-context=ims.", self.carrier.elements["communication-diversion"])
        self.assertEqual(self.ask("cf,3,2,+15555550177,20"), "OK\n")
        self.assertEqual(self.ask("cf?2"), "+FLIPSS: cf,2,1,1,20,+15555550177\nOK\n")
        self.assertEqual(self.ask("cf,0,1"), "OK\n")
        self.assertEqual(self.ask("cf?1"), "+FLIPSS: cf,1,0,1,0,5555550166\nOK\n")
        self.assertIn(b"mailbox@", self.carrier.elements["communication-diversion"])
        self.assertEqual(len(self.puts()), 3)
        self.assertEqual(self.ask("cf,0,1"), "OK\n")                               # already so: nothing is sent
        self.assertEqual(len(self.puts()), 3)
        self.assertEqual(self.ask("cw,0"), "OK\n")
        self.assertEqual(self.ask("cw?"), "+FLIPSS: cw,0\nOK\n")

    def test_restore(self):
        self.assertEqual(self.run_program("restore").returncode, 1)
        self.ask("cf,3,2,+15555550177,20")
        self.ask("cf,4,2")
        self.assertEqual(self.ask("cf?2"), "+FLIPSS: cf,2,0,1,20,\nOK\n")            # as stock: the rule stays, without a number
        self.assertEqual(self.run_program("restore").returncode, 0)
        self.assertEqual(self.ask("cf?2"), f"+FLIPSS: cf,2,1,1,25,{VOICEMAIL}\nOK\n")

    def test_someone_else_changed_it_meanwhile(self):
        self.carrier.conflict = DIVERSION.replace(b"5555550123", b"5555550188")
        self.assertEqual(self.ask("cf,3,1,+15555550166"), "OK\n")
        self.assertIn(b"5555550188", self.carrier.elements["communication-diversion"])
        self.assertIn(b"5555550166", self.carrier.elements["communication-diversion"])

    def test_resynchronised_sim(self):
        self.card.sqn = 1 << 20
        self.assertIn("OK", self.ask("cw?"))
        self.assertEqual(self.card.authentications, 2)

    def test_key_forgotten_by_the_server(self):
        self.ask("cw?")
        self.carrier.forget_keys = True
        self.assertIn("OK", self.ask("cf?0"))
        self.assertEqual(self.card.authentications, 2)

    def test_key_run_out(self):
        self.carrier.lifetime = "2020-01-01T00:00:00Z"
        self.ask("cw?")
        self.ask("cf?0")
        self.assertEqual(self.card.authentications, 2)

    def test_other_ways_in(self):
        for login, authentications in (("none", 0), ("aka", 1)):
            self.carrier.login = login
            before = self.card.authentications
            self.assertEqual(self.ask("cw?" if login == "none" else "cf?1").splitlines()[-1], "OK")
            self.assertEqual(self.card.authentications - before, authentications)
        self.carrier.login, self.carrier.suite, self.carrier.close_each = "gba", b"\x00\x2f", True
        self.assertIn("OK", self.ask("cf,3,1,+15555550166"))                       # the key with stock's fixed suite

    def test_refusals(self):
        for status, code in ((403, 502), (404, 504), (415, 524), (500, 523), (503, 522), (400, 38)):
            self.carrier.status = status
            self.assertEqual(self.ask("cf?0"), f"ERROR ss {code}\n")
        self.carrier.status = None
        self.assertEqual(self.ask("cf?1"), "+FLIPSS: cf,1,0,1,0,\nOK\n")            # a refusal is not remembered

    def test_packed_answers(self):
        for coding in ((None), ("gzip", "gzip"), ("GZip", "gzip"), ("x-gzip", "x-gzip"), ("deflate", "deflate"), ("deflate", "bare")):
            with self.subTest(coding=coding):
                self.carrier.coding = coding
                shutil.rmtree(self.top / "run", ignore_errors=True)
                self.assertEqual(self.ask("cf?2"), f"+FLIPSS: cf,2,1,1,25,{VOICEMAIL}\nOK\n")
        self.carrier.coding = ("gzip", "gzip")
        self.assertIn("OK", self.ask("cf,3,1,+15555550166"))     # the ETag of a packed answer goes back as it came
        _put, _user, _node, body, headers = self.puts()[-1]
        self.assertEqual(headers["If-Match"], '"1"')
        self.assertNotIn("Content-Encoding", headers)            # ours is plain: its hash in the login is over what is sent
        self.assertIn(b"5550166", body)

    def test_answers_that_cannot_be_unpacked(self):
        good, large = fake.pack(DIVERSION, "gzip"), DIVERSION + b" " * (1 << 18)
        for coding, why in ((("br", DIVERSION), "encoding not known"), (("gzip, gzip", good), "encoding not known"),
                            (("gzip", good[:-9]), "damaged"), (("gzip", good + b"more"), "damaged"), (("gzip", DIVERSION), "damaged"),
                            (("gzip", b""), "damaged"), (("deflate", b""), "damaged"),
                            (("gzip", fake.pack(large, "gzip")), "too large"), (("identity", large), "too large")):
            with self.subTest(coding=coding[0], why=why):
                self.carrier.coding = coding
                self.assertEqual(self.ask("cf?2"), "ERROR ss 38\n")
                self.assertIn(why, self.told)
                self.assertEqual(self.ask("cf,3,1,+15555550166"), "ERROR ss 38\n")
        self.assertEqual(self.puts(), [])                        # nothing is changed on settings that were not read

    def test_settings_servers_refusal_in_its_own_words(self):
        self.carrier.status = 406
        self.assertEqual(self.run_program("probe").returncode, 1)
        self.assertIn("settings server: its words: <xcap-error/>", self.told)
        self.assertEqual(self.ask("cf?0"), "ERROR ss 38\n")
        self.assertNotIn("words", self.told)

    def test_key_server_that_cannot_prove_itself(self):
        self.carrier.lie = True
        self.assertEqual(self.ask("cf?0"), "ERROR ss 502\n")
        self.assertIn("not proved", self.told)

    def test_login_for_another_server(self):
        self.carrier.realm = "3GPP-bootstrapping@other.example.net"
        self.assertEqual(self.ask("cf?0"), "ERROR ss 38\n")
        self.assertEqual(self.card.authentications, 0)

    def test_certificate_not_trusted(self):
        del self.config["ca"]
        self.assertEqual(self.ask("cf,3,1,+15555550166"), "ERROR ss 503\n")
        self.assertIn("certificate", self.told)
        self.assertEqual(self.carrier.log, [])

    def test_no_network_and_no_modem(self):
        self.config["root"] = "https://localhost:9/"
        self.assertEqual(self.ask("cf?0"), "ERROR ss 503\n")
        self.env["FLIP_MODEM_SOCK"] = str(self.top / "none")
        self.assertEqual(self.ask("cf?0"), "ERROR ss 60\n")

    def test_read_only(self):
        self.config["read_only"] = True
        for change in ("cf,3,1,+15555550166", "cw,0"):
            self.assertEqual(self.ask(change), "ERROR ss 6\n")
        self.assertEqual(self.run_program("restore").returncode, 1)
        self.assertIn("read_only", self.told)
        self.assertEqual((self.carrier.log, self.card.commands), ([], []))         # neither the network nor the SIM hears of it
        self.assertFalse((self.top / "state").exists())

    def test_settings_file_that_cannot_be_read(self):
        for broken in ('{"read_only": true', "[]", "\0", ""):
            self.config = broken
            self.assertEqual(self.ask("cf,3,1,+15555550166"), "ERROR ss 6\n")
        self.assertEqual((self.carrier.log, self.card.commands), ([], []))

    def be_tmobile(self):
        self.carrier.elements = {"communication-diversion": BARE,
                                 "communication-waiting": b'<communication-waiting active="true"></communication-waiting>'}

    def put(self, count):
        """The last change sent: (its place, its body, its headers) after so many in all."""
        self.assertEqual(len(self.puts()), count, self.told)
        _put, _user, node, body, headers = self.puts()[-1]
        self.assertEqual(headers["Accept-Encoding"], "*")
        self.assertRegex(headers["X-3GPP-Intended-Identity"], r'^"sip:.*"$')
        return node, body, headers

    def test_every_change_of_the_menu_at_tmobile(self):
        """Each change is T-Mobile's own document with one rule in another state: byte for byte, sent and kept."""
        for reason in range(4):
            self.be_tmobile()
            self.carrier.log.clear()
            ring = ",20" if reason == 2 else ""                 # as build/gui/call_settings.c asks
            steps = ((f"cf,3,{reason},+15555550166{ring}", dict(on=True, number="tel:+15555550166")),
                     (f"cf,3,{reason},+15555550177{ring}", dict(on=True, number="tel:+15555550177")),
                     (f"cf,0,{reason}", dict(on=False, number="tel:+15555550177")),
                     (f"cf,3,{reason},+15555550177{ring}", dict(on=True, number="tel:+15555550177")),
                     (f"cf,4,{reason}", dict(on=False, number="")))
            for count, (command, state) in enumerate(steps, 1):
                with self.subTest(command=command):
                    tag = self.carrier.tag % self.carrier.etag
                    self.assertEqual(self.ask(command), "OK\n", self.told)
                    node, body, headers = self.put(count)
                    self.assertEqual((node, headers["Content-Type"], headers["If-Match"]),
                                     ("communication-diversion", "application/xcap-el+xml", tag))
                    self.assertEqual(body, tmobile(reason, **state))
                    self.assertEqual(self.carrier.elements["communication-diversion"], body)
        self.assertEqual(self.ask("cf?2"), "+FLIPSS: cf,2,0,1,0,\nOK\n")
        self.assertEqual(self.ask("cf,3,1,5555550166"), "OK\n")     # without its country: the home network's to read, as stock
        self.assertRegex(self.puts()[-1][3], rb"<target>tel:5555550166;phone-context=ims\.[a-z0-9.]+</target>")

    def test_call_waiting_at_tmobile(self):
        self.be_tmobile()
        for count, on in enumerate((b"false", b"true"), 1):
            self.assertEqual(self.ask(f"cw,{int(on == b'true')}"), "OK\n")
            node, body, headers = self.put(count)
            self.assertEqual((node, body, headers["Content-Type"]), ("communication-waiting/@active", on, "application/xcap-att+xml"))
            self.assertEqual(self.ask("cw?"), f"+FLIPSS: cw,{int(on == b'true')}\nOK\n")
        self.assertEqual(self.carrier.elements["communication-diversion"], BARE)
        self.assertEqual(self.carrier.elements["communication-waiting"], b'<communication-waiting active="true"></communication-waiting>')

    def test_restore_at_tmobile(self):
        self.be_tmobile()
        for reason in (0, 1, 2, 3):                             # "always" has no rule in the original: it goes again
            self.assertEqual(self.ask(f"cf,3,{reason},+15555550166"), "OK\n")
        self.assertIn(b'"CFU"', self.carrier.elements["communication-diversion"])
        self.assertEqual(self.run_program("restore").returncode, 0, self.told)
        self.assertEqual(self.carrier.elements["communication-diversion"], BARE)
        self.assertEqual(self.put(5)[2]["If-Match"], '"5"')

    def test_tags_that_do_not_match(self):
        for tag, unmatched, sent in (('W/"%d"', False, [None]), ('"%d"', True, ['"1"', None])):
            with self.subTest(tag=tag):
                self.be_tmobile()
                self.carrier.log.clear()
                self.carrier.tag, self.carrier.unmatched, self.carrier.etag = tag, unmatched, 1
                self.assertEqual(self.ask("cf,3,1,+15555550166"), "OK\n", self.told)
                self.assertEqual([p[4].get("If-Match") for p in self.puts()], sent)
                self.assertEqual(self.carrier.elements["communication-diversion"], tmobile(1, on=True, number="tel:+15555550166"))
                nodes = [e[0] for e in self.carrier.log if e[0] in ("GET", "PUT")]
                self.assertEqual(nodes, ["GET", "PUT"] * len(sent) + ["GET"])      # read just before each, and after

    def test_a_change_the_network_did_not_keep(self):
        self.be_tmobile()
        self.carrier.deaf = True
        for change in ("cf,3,1,+15555550166", "cw,0"):
            self.assertEqual(self.ask(change), "ERROR ss 38\n")
            self.assertIn("did not keep", self.told)

    def test_lines_that_ask_for_nothing_valid(self):
        for bad in ("cf?4", "cf?", "cf,3,1", "cf,2,1,5", "cf,3,1,12a", "cf,3,1,+1,20", "cf,3,2,1,99", "cf,3,6,1", "cw,2", "cf,3,1,1,,", "x"):
            self.assertEqual(self.ask(bad), "ERROR invalid call setting request\n", bad)
        self.assertEqual(self.ask("clir?"), "ERROR ss 6\n")
        self.assertEqual(self.carrier.log, [])

    def test_carrier_without_it_goes_to_the_modem(self):
        (self.top / "carrier").write_text("{}")
        self.assertEqual(self.ask("cw?"), "ERROR\n")
        self.assertEqual(self.card.commands, ["AT+FLIPSS=cw?"])

    def test_probe_and_show_tell_no_one(self):
        self.assertEqual(self.run_program("probe").returncode, 0)
        told = self.told
        self.assertEqual(self.run_program("show").returncode, 0)
        for private in (fake.IMSI, "5550100", "5550123", "5550199", "mailbox", *self.carrier.sessions):
            self.assertNotIn(private, told + self.told)
        self.assertIn("own", told)
        self.assertEqual(self.puts(), [])
        for path in [*(self.top / "run").iterdir(), self.top / "run"]:
            self.assertEqual(stat.S_IMODE(path.stat().st_mode) & 0o077, 0, path)


    def test_through_the_menus_client(self):
        """The interface's own way: flip-modemd -c- hands the line over; every other command still goes to the modem."""
        source = HERE.parents[2] / "build/tools/flip-modemd.c"
        if not source.exists():
            self.skipTest("outside the repository")
        for name, program in (("with", PROGRAM), ("without", self.top / "none")):
            subprocess.run(["gcc", "-std=gnu11", "-Wall", "-Wextra", "-Werror", f'-DFLIP_UT="{program}"', "-o", str(self.top / name),
                            str(source)], check=True)
        (self.top / "config").write_text(json.dumps(self.config))
        client = lambda name, line: subprocess.run([str(self.top / name), "-c-"], input=line, text=True, capture_output=True,
                                                   env=self.env, timeout=60)
        done = client("with", "AT+FLIPSS=cf,3,1,+15555550166\n")
        self.assertEqual((done.returncode, done.stdout), (0, "OK\n"))
        done = client("with", "AT+FLIPSS=cf?1\n")
        self.assertEqual((done.returncode, done.stdout), (0, "+FLIPSS: cf,1,1,1,0,+15555550166\nOK\n"))
        done = client("with", "AT+FLIPSS=cf?7\n")
        self.assertEqual((done.returncode, done.stdout), (1, "ERROR invalid call setting request\n"))
        self.card.commands.clear()
        self.assertEqual(client("with", "AT+CIMI\n").stdout, fake.IMSI + "\nOK\n")
        self.assertEqual(client("without", "AT+FLIPSS=cw?\n").stdout, "ERROR\n")
        self.assertEqual(self.card.commands, ["AT+CIMI", "AT+FLIPSS=cw?"])


class ProgramWithoutIsim(Program):
    isim = False


if __name__ == "__main__":
    unittest.main()
