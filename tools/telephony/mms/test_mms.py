"""Offline MMS tests (synthetic fixtures only; no subscriber data, no network).
usage: python3 -I tools/telephony/mms/test_mms.py
"""
import contextlib
import ctypes
import importlib.machinery
import importlib.util
import io
import json
import shutil
import types
import ipaddress
import os
import random
import socket
import sqlite3
import stat
import struct
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[2] / "build/rootfs-overlay/usr/local/lib/flip"), str(HERE.parents[1] / "platform/atomic-file")]
import mms_net    # noqa: E402
import mms_pdu as P    # noqa: E402
import mms_store  # noqa: E402

PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000a49444154789c6300010000050001")
URL = "http://mmsc.example.test/abc?x=1"


def notification(tid="tid-1", subject="Café ☕", size=12345, rel=3600, frm="+15550001111"):
    out = P.header("message_type", bytes([0x80 | P.NOTIFICATION_IND]))
    out += P.header("transaction_id", P.text(tid)) + P.header("mms_version", P.version("1.2"))
    fb = b"\x80" + P.encoded_string(frm + "/TYPE=PLMN")
    out += P.header("from_", P.value_length(len(fb)) + fb)
    out += P.header("subject", P.encoded_string(subject))
    out += P.header("message_class", b"\x80") + P.header("message_size", P.long_integer(size))
    eb = b"\x81" + P.long_integer(rel)
    out += P.header("expiry", P.value_length(len(eb)) + eb)
    return out + P.header("content_location", P.text(URL))


def retrieve_conf(tid="tid-1", text="héllo 👋 wörld", status=None):
    out = P.header("message_type", bytes([0x80 | P.RETRIEVE_CONF]))
    out += P.header("transaction_id", P.text(tid)) + P.header("mms_version", P.version("1.2"))
    out += P.header("message_id", P.text("mid-77")) + P.header("date", P.long_integer(1700000000))
    fb = b"\x80" + P.encoded_string("+15550001111/TYPE=PLMN")
    out += P.header("from_", P.value_length(len(fb)) + fb)
    out += P.header("to", P.address("+15550002222")) + P.header("cc", P.address("+15550003333"))
    if status:
        out += P.header("retrieve_status", bytes([status]))
    out += P.header("content_type", P.media("application/vnd.wap.multipart.related",
                                            {"type": "application/smil", "start": "<smil>"}))
    parts = [dict(content_type="application/smil", content_id="smil", content_location="smil.xml",
                  data=b"<smil/>"),
             dict(content_type="text/plain", params={"charset": P.UTF8}, content_id="t",
                  content_location="t.txt", data=text.encode()),
             dict(content_type="image/png", params={"name": "pic.png"}, content_id="pic",
                  content_location="pic.png", data=PNG)]
    return out + P.multipart(parts)


def send_conf(status=128):
    return (P.header("message_type", bytes([0x80 | P.SEND_CONF])) + P.header("transaction_id", P.text("T1"))
            + P.header("mms_version", P.version("1.2")) + P.header("response_status", bytes([status]))
            + P.header("message_id", P.text("srv-1")))


class Codec(unittest.TestCase):
    def test_notification_via_wap_push(self):
        n = P.parse_notification(P.wap_push(notification()))
        self.assertEqual((n["type"], n["transaction_id"], n["subject"], n["message_size"]),
                         ("m-notification-ind", "tid-1", "Café ☕", 12345))
        self.assertEqual(n["from"], "+15550001111/TYPE=PLMN")
        self.assertEqual(n["expiry"], {"relative": 3600})
        self.assertEqual(n["content_location"], URL)
        self.assertEqual(n["mms_version"], "1.2")

    def test_non_mms_push_rejected(self):
        hdr = bytes([0x80 | 0x44])           # SyncML notification (service traffic)
        push = bytes([1, 6]) + P.uintvar(len(hdr)) + hdr + b"\x00\x01"
        with self.assertRaises(P.PduError):
            P.parse_notification(push)

    def test_retrieve_conf_multipart(self):
        c = P.parse(retrieve_conf())
        self.assertEqual(c["type"], "m-retrieve-conf")
        self.assertEqual([p["content_type"] for p in c["parts"]], ["application/smil", "text/plain", "image/png"])
        self.assertEqual(P.decode_text(c["parts"][1]["data"], c["parts"][1]["params"]["charset"]), "héllo 👋 wörld")
        self.assertEqual(c["parts"][2]["name"], "pic.png")
        self.assertEqual(c["parts"][2]["data"], PNG)
        self.assertEqual(c["to"], ["+15550002222/TYPE=PLMN"])
        self.assertEqual(c["content_type"][1], {"type": "application/smil", "start": "<smil>"})

    def test_send_req_group_roundtrip(self):
        req = P.send_req("T1", ["+1 (555) 000-2222", "5550003333", "a@b.example"], "Hi ✓",
                         [("image/png", "my pic.png", PNG)], subject="Grüße")
        s = P.parse(req)
        self.assertEqual(s["type"], "m-send-req")
        self.assertEqual(s["to"], ["+15550002222/TYPE=PLMN", "5550003333/TYPE=PLMN", "a@b.example"])
        self.assertEqual(s["subject"], "Grüße")
        self.assertIsNone(s["from"])                      # insert-address-token
        cts = [p["content_type"] for p in s["parts"]]
        self.assertEqual(cts, ["application/smil", "text/plain", "image/png"])
        self.assertIn(b'src="my_pic.png"', s["parts"][0]["data"])
        self.assertEqual(s["parts"][1]["data"].decode(), "Hi ✓")
        self.assertEqual(s["parts"][2]["headers"]["content_id"], "my_pic.png")
        self.assertEqual(s["parts"][2]["headers"]["disposition"], "attachment")

    def test_text_file_remains_an_attachment(self):
        req = P.send_req("T2", ["+15550002222"], "Caption", [("text/plain", "notes.txt", b"Private file")])
        parts = P.parse(req)["parts"]
        self.assertNotIn("disposition", parts[1]["headers"])
        self.assertEqual(parts[2]["headers"]["disposition"], "attachment")
        self.assertEqual(parts[2]["headers"]["filename"], "notes.txt")

    def test_reports(self):
        r = P.parse(P.notifyresp_ind("tid-1", P.STATUS_RETRIEVED, "1.2", report_allowed=False))
        self.assertEqual((r["type"], r["transaction_id"], r["status"], r["report_allowed"]),
                         ("m-notifyresp-ind", "tid-1", 129, 129))
        a = P.parse(P.acknowledge_ind("tid-9", "1.3"))
        self.assertEqual((a["type"], a["transaction_id"], a["mms_version"]), ("m-acknowledge-ind", "tid-9", "1.3"))

    def test_send_conf_and_large_uintvar(self):
        self.assertEqual(P.parse(send_conf())["response_status"], 128)
        r = P.Reader(P.uintvar(1234567))
        self.assertEqual(r.uintvar(), 1234567)

    def test_truncation_and_fuzz_are_bounded(self):
        rnd = random.Random(7)
        for blob in (retrieve_conf(), P.wap_push(notification()), P.send_req("T", ["1"], "x")):
            for cut in range(1, len(blob)):
                try:
                    (P.parse_notification if blob[1:2] == b"\x06" else P.parse)(blob[:cut])
                except P.PduError:
                    pass
            for _ in range(400):
                b = bytearray(blob)
                for _ in range(3):
                    b[rnd.randrange(len(b))] = rnd.randrange(256)
                try:
                    (P.parse_notification if blob[1:2] == b"\x06" else P.parse)(bytes(b))
                except P.PduError:
                    pass


def dns_reply(qid, qtype, answers, name=b"\x07example\x04test\x00"):
    hdr = struct.pack(">HHHHHH", qid, 0x8180, 1, len(answers), 0, 0)
    q = name + struct.pack(">HH", qtype, 1)
    an = b"".join(b"\xc0\x0c" + struct.pack(">HHIH", qtype, 1, 60, len(a)) + a for a in answers)
    return hdr + q + an


class Net(unittest.TestCase):
    def sender(self, table):
        def send(server, packet):
            qid, = struct.unpack(">H", packet[:2])
            qtype, = struct.unpack(">H", packet[-4:-2])
            name = packet[12:-4]
            return dns_reply(qid, qtype, table.get((name, qtype), []), name)
        return send

    def test_dns_parse(self):
        s = self.sender({(b"\x07example\x04test\x00", 1): [bytes([10, 0, 0, 7])]})
        self.assertEqual(mms_net.dns_query({"dns": ["10.0.0.1"]}, "example.test", 1, s), ["10.0.0.7"])

    def test_nat64_discovery_and_synthesis(self):
        aaaa = ipaddress.IPv6Address("64:ff9b::c000:aa").packed
        s = self.sender({(b"\x08ipv4only\x04arpa\x00", 28): [aaaa]})
        ctx = {"dns": ["2001:db8::53"], "families": ["ipv6"], "interface": "ccmni2"}
        pref = mms_net.discover_nat64(ctx, s)
        self.assertEqual(pref[0], 96)
        self.assertEqual(mms_net.synthesize(pref, "10.1.2.3"), "64:ff9b::a01:203")
        self.assertEqual(mms_net.resolve(ctx, "10.1.2.3", s), [(socket.AF_INET6, "64:ff9b::a01:203")])

    def test_nat64_non_96_prefix(self):
        prefix = (64, ipaddress.IPv6Address("2001:db8:1:2::").packed[:8])
        embedded = mms_net.synthesize(prefix, "192.0.0.170")
        self.assertEqual(mms_net.nat64_prefix_from([embedded]), prefix)

    def test_ipv6_only_without_dns64_fails_cleanly(self):
        s = self.sender({})
        with self.assertRaises(mms_net.NetError):
            mms_net.resolve({"dns": ["2001:db8::53"], "families": ["ipv6"]}, "10.1.2.3", s)


class FakeConn:
    def __init__(self, responses, fail=None):
        self.responses, self.fail, self.log, self.tunnel = list(responses), fail, [], None

    def set_tunnel(self, host, port):
        self.tunnel = (host, port)

    def request(self, method, target, body=None, headers=None):
        self.log.append((method, target, body, headers))

    def getresponse(self):
        if self.fail:
            raise socket.timeout("timed out")
        status, headers, data = self.responses.pop(0)

        class R:
            def __init__(s):
                s.status, s._d = status, data

            def getheader(s, k):
                return headers.get(k)

            def read(s, n):
                return s._d[:n]
        return R()

    def close(self):
        pass


class Http(unittest.TestCase):
    cfg = {"userAgent": "TestUA/1.0", "uaProfUrl": "http://uap.example/p.xml", "uaProfTagName": "x-wap-profile",
           "maxMessageSize": "1000", "mmsc": "http://mmsc.example.test/mms"}

    def post(self, conn):
        return mms_net.exchange({}, self.cfg, "POST", self.cfg["mmsc"], body=b"x",
                                resolver=lambda h: [(socket.AF_INET, "1.2.3.4")], connection=conn)

    def test_a_journeys_one_shot_refuses_the_next_submission_before_any_byte(self):
        # phone-journey mms_resend: the message must be definitely Failed (a NetError, not Ambiguous), once
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "flip-test"
            folder.mkdir(mode=0o700)
            marker = folder / "mms-refuse-next"
            marker.touch()
            with patch.object(mms_net, "REFUSE_NEXT", str(marker)):
                first = FakeConn([(200, {}, b"ok")])
                with self.assertRaises(mms_net.NetError) as refused:
                    self.post(first)
                self.assertNotIsInstance(refused.exception, mms_net.Ambiguous)
                self.assertEqual(first.log, [])                        # nothing of the request left
                self.assertFalse(marker.exists())                      # consumed
                self.assertEqual(self.post(FakeConn([(200, {}, b"ok")])), b"ok")   # the next one goes

    def test_a_marker_in_a_shared_folder_or_of_another_kind_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            for mode, make in ((0o777, lambda m: m.touch()), (0o700, lambda m: m.mkdir()),
                               (0o700, lambda m: m.symlink_to("/dev/null"))):
                folder = Path(tmp) / f"f{mode}{len(list(Path(tmp).iterdir()))}"
                folder.mkdir()
                folder.chmod(mode)
                marker = folder / "mms-refuse-next"
                make(marker)
                with self.subTest(mode=oct(mode), kind=marker.is_symlink() and "link" or marker.is_dir() and "dir" or "file"), \
                        patch.object(mms_net, "REFUSE_NEXT", str(marker)):
                    self.assertEqual(self.post(FakeConn([(200, {}, b"ok")])), b"ok")

    def test_headers_and_proxy_absolute_form(self):
        c = FakeConn([(200, {}, b"ok")])
        cfg = dict(self.cfg, mmsproxy="10.0.0.9", mmsport="8080")
        out = mms_net.exchange({}, cfg, "GET", URL, resolver=lambda h: [(socket.AF_INET, h)], connection=c)
        self.assertEqual(out, b"ok")
        method, target, _, hdr = c.log[0]
        self.assertEqual((method, target), ("GET", URL))
        self.assertEqual(hdr["User-Agent"], "TestUA/1.0")
        self.assertEqual(hdr["x-wap-profile"], "http://uap.example/p.xml")

    def test_vzw_mdn_header_like_stock(self):
        c = FakeConn([(200, {}, b"ok")])
        cfg = dict(self.cfg, extraHeaders=mms_net.mdn_headers("311480", "+15550001234"))
        mms_net.exchange({}, cfg, "POST", self.cfg["mmsc"], body=b"x",
                         resolver=lambda h: [(socket.AF_INET, "1.2.3.4")], connection=c)
        self.assertEqual(c.log[0][3]["X-VzW-MDN"], "15550001234")
        t = mms_net.load_params()
        # Verizon network (US Mobile and other MVNOs inherit via operator 311480): AOSP adds both headers
        self.assertEqual(mms_net.http_params(t, 2641, "311480", "+15550001234"),
                         {"x-up-calling-line-id": "15550001234", "X-VzW-MDN": "15550001234"})
        self.assertEqual(mms_net.http_params(t, None, "310260", "+15550001234"), {})   # T-Mobile: none
        self.assertEqual(mms_net.http_params(t, None, "310410", "+15550001234"), {})   # AT&T: none
        self.assertEqual(mms_net.http_params(t, None, "311480", ""), {})               # no line 1: omitted
        self.assertEqual(mms_net.http_params(t, 1836, "311230", "5550001234"), {"X-CS3G-MDN": "15550001234"})
        # Sprint/Boost: X-MDN raw line1; Proxy-Authorization only when the NAI is known
        self.assertEqual(mms_net.http_params(t, 1788, "310120", "+15550001234"), {"X-MDN": "+15550001234"})
        self.assertEqual(mms_net.http_params(t, 1788, "310120", "+15550001234", nai="user@nai")["Proxy-Authorization"],
                         "Basic dXNlckBuYWk=")
        self.assertEqual(mms_net.http_params(t, None, "99999", "+15550001234"), {})    # unknown: none

    def test_params_table_sweep(self):
        t = mms_net.load_params()
        self.assertGreaterEqual(len(t["by_carrier_id"]), 21)
        for op, spec in t["by_mccmnc"].items():
            h = mms_net.http_params(t, None, op, "+15550001234", nai="n")
            self.assertTrue(h, op)                                   # every listed operator yields headers
            self.assertTrue(all(v and "##" not in v for v in h.values()), op)

    def test_size_cap(self):
        c = FakeConn([(200, {"Content-Length": "999999"}, b"x")])
        with self.assertRaises(mms_net.NetError):
            mms_net.exchange({}, self.cfg, "GET", URL, resolver=lambda h: [(socket.AF_INET, "1.2.3.4")], connection=c)

    def test_post_timeout_is_ambiguous(self):
        c = FakeConn([], fail=True)
        with self.assertRaises(mms_net.Ambiguous):
            mms_net.exchange({}, self.cfg, "POST", self.cfg["mmsc"], body=b"x",
                         resolver=lambda h: [(socket.AF_INET, "1.2.3.4")], connection=c)
        self.assertEqual(len(c.log), 1)                 # exactly one attempt

    def post(self, conn):
        return mms_net.exchange({}, self.cfg, "POST", self.cfg["mmsc"], body=b"x",
                                resolver=lambda h: [(socket.AF_INET, "1.2.3.4")], connection=conn)

    def test_every_failure_once_the_post_may_have_left_is_ambiguous(self):
        """From the start of the request on, nothing is Failed (Resend would send it twice)."""
        class WrittenThenTimeout(FakeConn):
            def request(self, *args, **kwargs):
                super().request(*args, **kwargs)
                raise socket.timeout("timed out after writing")

        class BrokenRead(FakeConn):
            def getresponse(self):
                raise ConnectionResetError("reset while reading")
        cases = {"timeout after the write": WrittenThenTimeout([]), "read fails": BrokenRead([]),
                 "declared oversize": FakeConn([(200, {"Content-Length": "999999"}, b"")]),
                 "oversize body": FakeConn([(200, {}, b"x" * 70000)]),
                 "garbage length": FakeConn([(200, {"Content-Length": "12abc"}, b"")])}
        for name, conn in cases.items():
            with self.subTest(case=name), self.assertRaises(OSError) as caught:
                self.post(conn)
            self.assertIsInstance(caught.exception, mms_net.Ambiguous, name)

    def test_connect_failure_before_any_byte_is_definite(self):
        class Unreachable(FakeConn):
            sock = None

            def connect(self):
                raise ConnectionRefusedError("refused")

            def request(self, *args, **kwargs):
                raise AssertionError("no request without a connection")
        with self.assertRaises(mms_net.NetError) as caught:
            self.post(Unreachable([]))
        self.assertNotIsInstance(caught.exception, mms_net.Ambiguous)

    def test_a_confirmation_survives_a_failing_close(self):
        class FailingClose(FakeConn):
            def close(self):
                raise OSError("close failed")
        try:
            answer = self.post(FailingClose([(200, {}, send_conf())]))
        except OSError as error:
            self.fail(f"close() replaced the confirmation: {error!r}")
        self.assertEqual(answer, send_conf())

    def test_http_error_after_a_post_is_ambiguous(self):
        # The request was written: the MMSC may have taken it whatever its status says (never Failed, never resent).
        c = FakeConn([(500, {}, b"")])
        with self.assertRaises(OSError) as caught:
            mms_net.exchange({}, self.cfg, "POST", self.cfg["mmsc"], body=b"x",
                         resolver=lambda h: [(socket.AF_INET, "1.2.3.4")], connection=c)
        self.assertIsInstance(caught.exception, mms_net.Ambiguous)
        c = FakeConn([(500, {}, b"")])
        with self.assertRaises(mms_net.NetError) as e:                    # a GET is never ambiguous
            mms_net.exchange({}, self.cfg, "GET", URL, resolver=lambda h: [(socket.AF_INET, "1.2.3.4")], connection=c)
        self.assertNotIsInstance(e.exception, mms_net.Ambiguous)


def make_db(root):
    db = sqlite3.connect(root / "messages.sqlite")
    db.executescript("""
        CREATE TABLE messages (id TEXT PRIMARY KEY, direction TEXT, peer TEXT, created REAL,
            body TEXT, status TEXT, kind TEXT);
        CREATE TABLE raw_pdus (id TEXT PRIMARY KEY, hex TEXT, received REAL, kind TEXT, message TEXT);
        CREATE TABLE parts (message TEXT, sequence INTEGER, total INTEGER, reference INTEGER,
            alphabet TEXT, payload BLOB, received REAL, PRIMARY KEY(message, sequence));
        PRAGMA user_version=1;""")
    push = P.wap_push(notification())
    db.execute("INSERT INTO messages VALUES ('m1','incoming','+15550001111',?,'','New','mms')", (time.time(),))
    half = len(push) // 2
    db.executemany("INSERT INTO parts VALUES ('m1',?,2,9,'8bit',?,?)", [(1, push[:half], 0), (2, push[half:], 0)])
    db.commit()
    db.close()


class Store(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Fresh clone: build the actual tracked native component, no installed or private-release .so.
        import flip_atomic
        from native_test_support import component_environment
        context=component_environment(flip_atomic,directory_fault=True)
        cls.library,_=context.__enter__();cls.addClassCleanup(context.__exit__,None,None,None)
        cls.native=ctypes.CDLL(str(cls.library));cls.native.fixture_fail_directory.argtypes=[ctypes.c_int]
        cls.native.fixture_directory_failures.restype=ctypes.c_int

    def case_store(self, name):
        root=self.root/name;root.mkdir();make_db(root);store=mms_store.MmsStore(root)
        self.addCleanup(store.db.close);return store

    def store_requests(self, store, incoming):
        calls=[]
        def http(ctx,cfg,method,url,body=None,**kwargs):
            calls.append(method)
            return retrieve_conf() if method=='GET' else (b'' if incoming else send_conf())
        if incoming:return calls,lambda:mms_store.download(store,'m1',{},self.cfg,http)
        return calls,lambda:mms_store.send(store,['+15550002222'],'new',[('image/png','new.png',PNG)],{},self.cfg,http)

    def test_parent_directory_confirmation_precedes_files_database_and_report(self):
        for incoming,existing in ((False,False),(True,False),(True,True)):
            with self.subTest(incoming=incoming,existing=existing):
                store=self.case_store('order-'+str(incoming)+str(existing));events=[]
                if existing:(store.files/'m1').mkdir()
                real_sync=mms_store.sqlite_durable.sync_directory;real_writer=mms_store.atomic_write
                def sync(path):
                    if Path(path)==store.files:events.append('parent')
                    return real_sync(path)
                def write(path,data):events.append('file');return real_writer(path,data)
                store.db.set_trace_callback(lambda sql:events.append('commit') if sql.startswith('COMMIT') else None)
                calls,operation=self.store_requests(store,incoming)
                with patch.object(mms_store.sqlite_durable,'sync_directory',sync),patch.object(mms_store,'atomic_write',write):operation()
                store.db.set_trace_callback(None)
                self.assertEqual(calls,['GET','POST'] if incoming else ['POST'])
                self.assertEqual(events.count('parent'),1);self.assertLess(events.index('parent'),events.index('file'))
                self.assertLess(events.index('file'),events.index('commit'))

    def test_parent_directory_refusal_preserves_push_and_stops_before_publish(self):
        for incoming,existing in ((False,False),(True,False),(True,True)):
            with self.subTest(incoming=incoming,existing=existing):
                store=self.case_store('failure-'+str(incoming)+str(existing));d=store.files/'m1'
                if existing:d.mkdir();(d/'retrieve.pdu').write_bytes(b'old incomplete retrieval')
                push=[tuple(row) for row in store.db.execute('SELECT * FROM parts ORDER BY sequence')]
                before=(d/'retrieve.pdu').read_bytes() if existing else None
                real_sync=mms_store.sqlite_durable.sync_directory
                def sync(path):
                    if Path(path)==store.files:raise OSError(5,'parent directory not confirmed')
                    return real_sync(path)
                calls,operation=self.store_requests(store,incoming)
                with patch.object(mms_store.sqlite_durable,'sync_directory',sync),patch.object(mms_store,'atomic_write',wraps=mms_store.atomic_write) as writer:
                    with self.assertRaises(OSError):operation()
                    writer.assert_not_called()
                self.assertEqual(calls,['GET'] if incoming else [])
                self.assertEqual([tuple(row) for row in store.db.execute('SELECT * FROM parts ORDER BY sequence')],push)
                self.assertEqual(store.db.execute('SELECT count(*) FROM mms_parts').fetchone()[0],0)
                self.assertEqual(store.db.execute("SELECT status FROM messages WHERE id='m1'").fetchone()[0],'New')
                if existing:self.assertEqual((d/'retrieve.pdu').read_bytes(),before)

    def test_large_actual_mms_keeps_explicit_native_bound(self):
        incoming=self.case_store('large-in');outgoing=self.case_store('large-out')
        import carrier_rules
        table=carrier_rules.load();values=[entry.get('maxMessageSize',0) for section in ('by_carrier_id','by_mccmnc') for entry in table.get(section,{}).values()]
        maximum=max(map(int,values));target=maximum+65536
        self.assertLessEqual(target,64*1024*1024)
        size=target-len(retrieve_conf(text=''));raw=retrieve_conf(text='x'*size)
        for _ in range(3):
            if len(raw)==target:break
            size+=target-len(raw);raw=retrieve_conf(text='x'*size)
        self.assertEqual(len(raw),target)
        calls=[]
        def http(ctx,cfg,method,url,body=None,**kwargs):calls.append(method);return raw if method=='GET' else send_conf()
        cfg=dict(self.cfg,maxMessageSize=maximum)
        mms_store.send(outgoing,['+15550002222'],'x',[('image/png','large.png',b'x'*1048577)],{},cfg,http)
        self.assertEqual(len(mms_store.download(incoming,'m1',{},cfg,http)),size)
        self.assertEqual(calls,['POST','GET','POST'])

    def cli(self, args, http, *, publication_on_open=False, publication_on_bearer=False):
        """Actual CLI, constructor/store/native writer; only bearer and HTTP are stand-ins."""
        loader=importlib.machinery.SourceFileLoader('mms_cli_test',str(HERE/'flip-mms'))
        spec=importlib.util.spec_from_loader(loader.name,loader);cli=importlib.util.module_from_spec(spec);loader.exec_module(cli)
        config=self.root/'carrier.json';config.write_text(json.dumps(dict(profiles={'mms':{'mmsc':URL}},mms_settings={'maxMessageSize':2097152})))
        actual_store=mms_store.MmsStore;opened=[];bearer=types.ModuleType('data_connection');events=[]
        def publish():
            import flip_atomic
            flip_atomic.write_bytes(self.root/'native-publication',b'published bytes',max_bytes=1024)
        def create():
            store=actual_store();opened.append(store)
            if publication_on_open:publish()
            return store
        def up(role):
            events.append('up')
            if publication_on_bearer:publish()
            return {}
        bearer.up=up;bearer.down=lambda role:events.append('down');stdout=io.StringIO()
        try:
            with patch.dict(os.environ,FLIP_SMS_STORE=str(self.root),FLIP_CARRIER_JSON=str(config),FLIP_LINE1='+15550100100',FLIP_DIAL_GUARD_EXTRA=''),patch.dict(sys.modules,data_connection=bearer),patch.object(cli,'DIAL_GUARD',str(self.root/'not-armed')),patch.object(mms_store,'MmsStore',create),patch.object(mms_net,'exchange',http),contextlib.redirect_stdout(stdout):
                status=cli.main(args)
        finally:
            for store in opened:store.db.close()
        return status,json.loads(stdout.getvalue()),events

    def test_cli_describe_healthy_does_not_publish_files(self):
        self.native.fixture_fail_directory(1)
        status,value,events=self.cli(['describe','m1'],lambda *a,**k:self.fail('describe must not use HTTP'))
        self.assertEqual(status,0);self.assertEqual(value['id'],'m1');self.assertEqual(events,[])
        self.assertEqual(self.native.fixture_directory_failures(),0)

    def test_cli_native_publication_uncertainty_contract(self):
        # Describe normally does not write; its defensive branch is driven by a real native publication in
        # the constructor fixture. Resend likewise uses a native publication in the bearer stand-in.
        for command in ('download','describe','send','resend'):
            with self.subTest(command=command):
                self.native.fixture_fail_directory(0)
                mid=self.failed_send() if command=='resend' else None
                source=self.root/'send.png';source.write_bytes(PNG);calls=[]
                def http(ctx,cfg,method,url,body=None,**kwargs):calls.append(method);return retrieve_conf() if method=='GET' else send_conf()
                args=[command,mid or 'm1'] if command in ('download','describe','resend') else ['send','+15550002222','--attach',str(source)]
                if command in ('describe','resend'):(self.root/'native-publication').write_bytes(b'old probe')
                self.native.fixture_fail_directory(1)
                status,value,events=self.cli(args,http,publication_on_open=command=='describe',publication_on_bearer=command=='resend')
                self.assertEqual(status,3 if command in ('download','describe') else 1)
                self.assertGreater(self.native.fixture_directory_failures(),0)
                self.assertEqual(calls,['GET'] if command=='download' else [])
                if command in ('download','describe'):self.assertEqual(value['status'],'Unconfirmed')
                else:self.assertTrue(value['error'].startswith('not sent:'));self.assertNotEqual(value.get('status'),'Unknown')
                if command=='download':self.assertEqual((self.root/'mms/m1/retrieve.pdu').read_bytes(),retrieve_conf())
                elif command=='send':self.assertTrue(any(path.read_bytes()==PNG for path in (self.root/'mms').glob('*/part-00.png')))
                else:self.assertEqual((self.root/'native-publication').read_bytes(),b'published bytes')
                self.assertEqual(source.read_bytes(),PNG)
                self.assertEqual(self.status_of('m1'),'New')
                if mid:self.assertEqual(self.status_of(mid),'Failed')
                self.native.fixture_fail_directory(0)

    def test_cli_post_http_commit_uncertainty_stays_unknown_and_cannot_resend(self):
        armed=False;calls=[];sync=mms_store.sqlite_durable.sync_directory
        def fail_after_http(path):
            if armed and Path(path)==self.root:raise OSError(5,'post-HTTP database confirmation failed')
            return sync(path)
        def http(ctx,cfg,method,url,body=None,**kwargs):
            nonlocal armed
            calls.append(method);armed=True;return send_conf()
        with patch.object(mms_store.sqlite_durable,'sync_directory',fail_after_http):
            status,value,_=self.cli(['send','+15550002222','--text','uncertain history'],http)
        self.assertEqual(status,3);self.assertEqual(value['status'],'Unknown');self.assertEqual(calls,['POST'])
        mid=self.store.db.execute("SELECT id FROM messages WHERE body='uncertain history'").fetchone()[0]
        status,_,_=self.cli(['resend',mid],lambda *a,**k:self.fail('uncertain outgoing message must not be submitted twice'))
        self.assertEqual(status,1);self.assertEqual(calls,['POST'])

    def setUp(self):
        self.native.fixture_fail_directory(0)
        self.addCleanup(lambda:self.native.fixture_fail_directory(0))
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        make_db(self.root)
        self.store = mms_store.MmsStore(self.root)
        self.cfg = dict(Http.cfg, maxMessageSize="300000")

    def tearDown(self):
        self.store.db.close()
        self.tmp.cleanup()

    def test_describe_hides_location_unless_private(self):
        d = self.store.describe("m1")
        self.assertEqual((d["state"], d["subject"], d["size"]), ("notified", "Café ☕", 12345))
        self.assertNotIn("content_location", d)
        self.assertEqual(self.store.describe("m1", private=True)["content_location"], URL)

    def test_malformed_send_confirmation_is_unknown_and_not_retried(self):
        attempts = []
        def http(*args, **kwargs):
            attempts.append(1)
            return b"not an MMS confirmation"
        with self.assertRaises(mms_net.Ambiguous):
            mms_store.send(self.store, ["+15550002222"], "hello", [], {}, self.cfg, http)
        row = self.store.db.execute("SELECT status FROM messages WHERE direction='outgoing'").fetchone()
        self.assertEqual(row[0], "Unknown")
        self.assertEqual(len(attempts), 1)

    def test_wrong_confirmation_type_is_unknown(self):
        with self.assertRaises(mms_net.Ambiguous):
            mms_store.send(self.store, ["+15550002222"], "hello", [], {}, self.cfg,
                           lambda *args, **kwargs: retrieve_conf())
        self.assertEqual(self.store.db.execute("SELECT status FROM messages WHERE direction='outgoing'").fetchone()[0], "Unknown")

    def test_report_error_does_not_undo_download(self):
        def http(ctx, cfg, method, url, **kwargs):
            if method == "GET": return retrieve_conf()
            raise RuntimeError("late report failure")
        body = mms_store.download(self.store, "m1", {}, self.cfg, http)
        self.assertIn("héllo", body)
        self.assertEqual(self.store.describe('m1')['state'], 'retrieved')

    def test_a_retrieved_message_is_never_fetched_again(self):
        # Download pressed while the automatic retrieval held the operation lock (2026-11-26): the second request
        # returns the stored text; a fetch the MMSC refuses would have overwritten "acknowledged" with an error.
        mms_store.download(self.store, "m1", {}, self.cfg, lambda ctx, cfg, method, url, **kw:
                           retrieve_conf() if method == "GET" else b"")
        def refused(*args, **kwargs):
            raise AssertionError("fetched a retrieved message again")
        self.assertEqual(mms_store.download(self.store, "m1", {}, self.cfg, refused), "héllo 👋 wörld")
        self.assertEqual(self.store.describe("m1")["state"], "acknowledged")

    def test_download_stores_before_reporting(self):
        calls = []

        def http(ctx, cfg, method, url, body=None, max_bytes=None):
            if method == "GET":
                calls.append("get")
                return retrieve_conf()
            files = list((self.root / "mms" / "m1").iterdir())
            calls.append(("post", len(files), P.parse(body)["type"]))
            return b""
        body = mms_store.download(self.store, "m1", {}, self.cfg, http)
        self.assertEqual(body, "héllo 👋 wörld")
        self.assertEqual(calls[1], ("post", 4, "m-notifyresp-ind"))   # raw + 3 parts already durable
        d = self.root / "mms" / "m1"
        self.assertEqual(stat.S_IMODE(d.stat().st_mode), 0o700)
        self.assertTrue(all(stat.S_IMODE(f.stat().st_mode) == 0o600 for f in d.iterdir()))
        db = sqlite3.connect(self.root / "messages.sqlite")
        self.assertEqual(db.execute("SELECT status FROM messages WHERE id='m1'").fetchone()[0], "Received")
        self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)    # untouched
        self.assertEqual(self.store.describe("m1")["state"], "acknowledged")

    def test_deferred_download_acknowledges(self):
        seen = []

        def http(ctx, cfg, method, url, body=None, max_bytes=None):
            if method == "GET":
                return retrieve_conf()
            seen.append(P.parse(body)["type"])
            return b""
        mms_store.download(self.store, "m1", {}, self.cfg, http, deferred=True)
        self.assertEqual(seen, ["m-acknowledge-ind"])

    def test_stock_carrier_retrieval_and_report_urls_reach_transport(self):
        import carrier_rules
        location = "http://mms.example.test/get?id="
        for operator, expected_get, expected_post in (
            ("311480", location + "tid-1", location + "tid-1"),
            ("310260", location, self.cfg["mmsc"]),
        ):
            with self.subTest(operator=operator):
                # each carrier's retrieval of a message not retrieved yet (a retrieved one is never fetched again)
                with self.store.db:
                    self.store.db.execute("DELETE FROM mms_parts WHERE message='m1'")
                    self.store.db.execute("DELETE FROM mms WHERE message='m1'")
                shutil.rmtree(self.root / "mms" / "m1", ignore_errors=True)
                note = P.parse_notification(P.wap_push(notification()))
                note["content_location"] = location
                cfg = dict(self.cfg, carrierRules=carrier_rules.for_carrier(carrier_rules.load(), None, operator))
                calls = []
                def http(ctx, cfg, method, url, **kwargs):
                    calls.append((method, url))
                    if method == "GET": return retrieve_conf()
                    self.assertTrue((self.root / "mms/m1/retrieve.pdu").is_file())
                    return b""
                with patch.object(self.store, "notification", return_value=note):
                    mms_store.download(self.store, "m1", {}, cfg, http)
                self.assertEqual(calls, [("GET", expected_get), ("POST", expected_post)])
                self.assertEqual(self.store.describe("m1")["state"], "acknowledged")

    def test_retrieve_error_keeps_message_untouched(self):
        def http(ctx, cfg, method, url, body=None, max_bytes=None):
            return retrieve_conf(status=0xE0)
        with self.assertRaises(P.PduError):
            mms_store.download(self.store, "m1", {}, self.cfg, http)
        db = sqlite3.connect(self.root / "messages.sqlite")
        self.assertEqual(db.execute("SELECT status FROM messages WHERE id='m1'").fetchone()[0], "New")

    def test_send_ok_and_ambiguous_never_retried(self):
        mid = mms_store.send(self.store, ["+15550002222", "+15550003333"], "hi", [("image/png", "a.png", PNG)],
                             {}, self.cfg, lambda *a, **k: send_conf())
        self.assertEqual(self.store.describe(mid)["status"], "Sent")
        tries = []

        def lost(*a, **k):
            tries.append(1)
            raise mms_net.Ambiguous("timeout after send")
        with self.assertRaises(mms_net.Ambiguous):
            mms_store.send(self.store, ["+15550002222"], "again", [], {}, self.cfg, lost)
        self.assertEqual(len(tries), 1)
        db = sqlite3.connect(self.root / "messages.sqlite")
        self.assertEqual(db.execute("SELECT status FROM messages WHERE body='again'").fetchone()[0], "Unknown")

    def test_contact_card_goes_as_stock_sends_it(self):
        self.assertEqual(mms_store.content_type_for("/x/Alex Rivera.vcf"), "text/x-vcard")
        self.assertEqual(mms_store.content_type_for("/x/A.VCF"), "text/x-vcard")
        self.assertEqual(mms_store.content_type_for("/x/a.png"), "image/png")
        self.assertEqual(mms_store.content_type_for("/x/blob"), "application/octet-stream")
        self.assertEqual(P.CONTENT_TYPE_CODES.get(mms_store.content_type_for("a.vcf")), 0x07)   # well-known

    def test_send_rejected_and_too_large(self):
        with self.assertRaises(P.PduError):
            mms_store.send(self.store, ["1"], "x", [], {}, self.cfg, lambda *a, **k: send_conf(0x82))
        small = dict(self.cfg, maxMessageSize="100")
        with self.assertRaises(P.PduError):
            mms_store.send(self.store, ["1"], "x" * 500, [], {}, small, lambda *a, **k: send_conf())

    def status_of(self, mid):
        return self.store.db.execute("SELECT status FROM messages WHERE id=?", (mid,)).fetchone()[0]

    def failed_send(self, text="hi", attachments=(("image/png", "a.png", PNG),)):
        def down(*a, **k):
            raise OSError("network unreachable")
        with self.assertRaises(OSError):
            mms_store.send(self.store, ["+15550002222"], text, list(attachments), {}, self.cfg, down)
        return self.store.db.execute("SELECT id FROM messages WHERE direction='outgoing' ORDER BY created DESC "
                                     "LIMIT 1").fetchone()[0]

    def test_resend_sends_the_same_message_again_in_its_row(self):
        mid = self.failed_send()
        self.assertEqual(self.status_of(mid), "Failed")
        posted = []
        def ok(ctx, cfg, method, url, body=None, **kwargs):
            posted.append(body); return send_conf()
        self.assertEqual(mms_store.resend(self.store, mid, {}, self.cfg, ok), mid)
        self.assertEqual(self.status_of(mid), "Sent")
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM messages WHERE direction='outgoing'").fetchone()[0], 1)
        sent = P.parse(posted[0])
        self.assertIn(PNG, posted[0]); self.assertIn(b"hi", posted[0])
        self.assertEqual(sent["message_type"], P.SEND_REQ)
        with self.assertRaisesRegex(ValueError, "cannot be resent"):
            mms_store.resend(self.store, mid, {}, self.cfg, ok)          # sent: never twice
        self.assertEqual(len(posted), 1)

    def test_resend_without_text_sends_no_placeholder(self):
        mid = self.failed_send(text=None)
        posted = []
        mms_store.resend(self.store, mid, {}, self.cfg, lambda c, g, m, u, body=None, **k: posted.append(body) or send_conf())
        self.assertNotIn(b"[1 attachment]", posted[0]); self.assertIn(PNG, posted[0])

    def test_a_post_lost_after_writing_is_unknown_and_never_resent(self):
        class WrittenThenTimeout(FakeConn):
            def request(self, *args, **kwargs):
                super().request(*args, **kwargs)
                raise socket.timeout("timed out after writing")
        conn = WrittenThenTimeout([])

        def http(ctx, cfg, method, url, body=None, **kwargs):
            return mms_net.exchange(ctx, cfg, method, url, body=body, connection=conn,
                                    resolver=lambda h: [(socket.AF_INET, "1.2.3.4")])
        with self.assertRaises(OSError) as caught:
            mms_store.send(self.store, ["+15550002222"], "lost", [], {}, self.cfg, http)
        self.assertIsInstance(caught.exception, mms_net.Ambiguous)
        mid = self.store.db.execute("SELECT id FROM messages WHERE body='lost'").fetchone()[0]
        self.assertEqual(self.status_of(mid), "Unknown")
        with self.assertRaises(ValueError):
            mms_store.resend(self.store, mid, {}, self.cfg, http)
        self.assertEqual(len(conn.log), 1)                                 # one request, ever

    def test_resend_refuses_what_may_have_gone_or_cannot_go(self):
        def lost(*a, **k):
            raise mms_net.Ambiguous("timeout after send")
        with self.assertRaises(mms_net.Ambiguous):
            mms_store.send(self.store, ["+15550002222"], "maybe", [], {}, self.cfg, lost)
        unknown = self.store.db.execute("SELECT id FROM messages WHERE body='maybe'").fetchone()[0]
        small = dict(self.cfg, maxMessageSize="100")
        with self.assertRaises(P.PduError):
            mms_store.send(self.store, ["1"], "x" * 500, [], {}, small, lambda *a, **k: send_conf())
        large = self.store.db.execute("SELECT id FROM messages WHERE body=?", ("x" * 500,)).fetchone()[0]
        for mid in (unknown, large, "m1"):                                 # ambiguous, too large, incoming
            with self.assertRaises(ValueError):
                mms_store.resend(self.store, mid, {}, self.cfg, lambda *a, **k: self.fail("must not post"))
        self.assertEqual(self.status_of(unknown), "Unknown")

    def test_resend_with_a_damaged_part_leaves_the_row_failed(self):
        mid = self.failed_send()
        path = self.store.db.execute("SELECT path FROM mms_parts WHERE message=?", (mid,)).fetchone()[0]
        Path(path).write_bytes(b"changed")
        with self.assertRaises(ValueError):
            mms_store.resend(self.store, mid, {}, self.cfg, lambda *a, **k: self.fail("must not post"))
        self.assertEqual(self.status_of(mid), "Failed")


if __name__ == "__main__":
    unittest.main(verbosity=1)
