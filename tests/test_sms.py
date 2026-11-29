"""SMS wire-format and failure handling, without sending real messages."""
import importlib.machinery
import os
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sms = importlib.machinery.SourceFileLoader(
    "flip_sms", str(ROOT / "build/rootfs-overlay/usr/local/sbin/flip-sms")
).load_module()


def decode(pdu):
    raw = bytes.fromhex(pdu)
    first = raw[1]
    size = raw[3]
    offset = 5 + (size + 1) // 2
    dcs, udl, data = raw[offset + 1], raw[offset + 2], raw[offset + 3:]
    header_size = data[0] + 1 if first & 0x40 else 0
    if dcs == 8:
        return data[:header_size], data[header_size:].decode("utf-16-be"), udl, len(data)
    skip = (header_size * 8 + 6) // 7
    bits = int.from_bytes(data, "little")
    codes = [(bits >> (i * 7)) & 127 for i in range(skip, udl)]
    text, escaped = "", False
    for code in codes:
        if escaped:
            text += next(c for c, v in sms.EXT.items() if v == code)
            escaped = False
        elif code == 27:
            escaped = True
        else:
            text += sms.GSM[code]
    if escaped:
        raise AssertionError("GSM escape was split across SMS segments")
    return data[:header_size], text, udl, len(data)


class SmsEncoding(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="flip-sms-")
        self.addCleanup(directory.cleanup)
        environment = patch.dict(os.environ, FLIP_SMS_STORE=directory.name)
        environment.start()
        self.addCleanup(environment.stop)

    def test_known_gsm_packing_fixture(self):
        self.assertEqual(len(sms.GSM), 128)
        length, pdu = sms.submit_pdus("+1234567890", "hellohello")[0]
        self.assertTrue(pdu.endswith("E8329BFD4697D9EC37"))
        self.assertEqual(length, len(bytes.fromhex(pdu)) - 1)
        self.assertEqual(bytes.fromhex(pdu)[3:10], bytes.fromhex("0A912143658709"))

    def test_gsm_extension_alphabet_and_line_break(self):
        text = "Hello € ^{}\\[~]|\n£"
        self.assertEqual(decode(sms.submit_pdus("12345", text)[0][1])[1], text)

    def test_single_segment_boundary(self):
        pdus = sms.submit_pdus("12345", "A" * 160)
        self.assertEqual(len(pdus), 1)
        self.assertEqual(decode(pdus[0][1])[2:], (160, 140))

    def test_multipart_gsm_fill_bit_and_escape_boundary(self):
        text = "A" * 152 + "€" + "B" * 30
        pdus = sms.submit_pdus("12345", text, reference=71)
        self.assertEqual(len(pdus), 2)
        decoded = [decode(pdu) for length, pdu in pdus]
        self.assertEqual("".join(item[1] for item in decoded), text)
        for index, item in enumerate(decoded, 1):
            self.assertEqual(item[0], bytes([5, 0, 3, 71, 2, index]))
            self.assertLessEqual(item[2], 160)
            self.assertLessEqual(item[3], 140)

    def test_unicode_and_surrogate_pair_boundaries(self):
        text = "漢" * 66 + "🙂" + "文" * 10
        pdus = sms.submit_pdus("12345", text, reference=8)
        self.assertEqual(len(pdus), 2)
        decoded = [decode(pdu) for length, pdu in pdus]
        self.assertEqual("".join(item[1] for item in decoded), text)
        self.assertTrue(all(item[2] <= 140 and item[3] <= 140 for item in decoded))

    def test_invalid_numbers_cannot_inject_commands(self):
        for number in ("+123\rATD999;", "123;", "++123", "", "1" * 21):
            with self.subTest(number=number), self.assertRaises(ValueError):
                sms.submit_pdus(number, "test")

    def test_partial_send_does_not_return_success(self):
        with patch.object(sms, "at", side_effect=["OK\n", "+CMGS: 68\nOK\n",
                                                  RuntimeError("Modem rejected")]):
            with self.assertRaisesRegex(RuntimeError, "Sent 1 of 2 parts"):
                sms.send("12345", "A" * 161)

    def rows(self):
        store = sms.MessageStore()
        try:
            return [dict(r) for r in store.db.execute("SELECT id, direction, status, body FROM messages")]
        finally:
            store.close()

    def test_resend_reuses_the_failed_row_and_only_then(self):
        # a certain refusal (a coded +CMS ERROR): only that may become Failed (tools/platform/sqlite-durability)
        with patch.object(sms, "at", side_effect=["OK\n", sms.Refused("Modem rejected the request: +CMS ERROR: 500")]):
            with self.assertRaises(sms.Refused):
                sms.send("12345", "Running late")
        [row] = self.rows(); self.assertEqual(row["status"], "Failed")
        with patch.object(sms, "at", side_effect=["OK\n", "+CMGS: 9\nOK\n"]) as modem:
            self.assertEqual(sms.send(None, None, resend=row["id"]), "+CMGS: 9\nOK\n")
        [again] = self.rows()                                    # the same row, not a second message
        self.assertEqual((again["id"], again["body"]), (row["id"], "Running late"))
        self.assertEqual(again["status"], "Sent")
        with patch.object(sms, "at", side_effect=AssertionError("must not reach the modem")):
            with self.assertRaisesRegex(ValueError, "cannot be resent"):
                sms.send(None, None, resend=row["id"])              # sent: never twice

    def test_resend_refuses_what_may_have_gone(self):
        with patch.object(sms, "at", return_value="OK\n"):              # no +CMGS: unconfirmed
            with self.assertRaises(RuntimeError):
                sms.send("12345", "Maybe went")
        with patch.object(sms, "at", side_effect=["OK\n", "+CMGS: 68\nOK\n", RuntimeError("Modem rejected")]):
            with self.assertRaises(RuntimeError):
                sms.send("12345", "A" * 161)                         # one of two parts went
        states = {r["body"][:10]: r for r in self.rows()}
        self.assertEqual(states["Maybe went"]["status"], "Unconfirmed")
        self.assertTrue(states["A" * 10]["status"].startswith("Partially sent"))
        for row in states.values():
            with patch.object(sms, "at", side_effect=AssertionError("must not reach the modem")):
                with self.assertRaisesRegex(ValueError, "cannot be resent"):
                    sms.send(None, None, resend=row["id"])
            self.assertEqual({r["id"]: r["status"] for r in self.rows()}[row["id"]], row["status"])   # unchanged
        with self.assertRaises(ValueError):
            sms.send(None, None, resend="f" * 32)                    # gone

    def test_missing_reference_is_not_success(self):
        with patch.object(sms, "at", return_value="OK\n"):
            with self.assertRaisesRegex(RuntimeError, "No SMS confirmation"):
                sms.send("12345", "test")

    def test_fragmented_modem_reply(self):
        with tempfile.TemporaryDirectory() as directory:
            path = directory + "/modem.sock"
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
                server.bind(path)
                server.listen(1)
                received = []
                def reply():
                    connection, _ = server.accept()
                    with connection:
                        received.append(connection.recv(4096))
                        for part in (b"+CM", b"GS: 68\r\n", b"O", b"K\r\n"):
                            connection.sendall(part)
                worker = threading.Thread(target=reply)
                worker.start()
                try:
                    with patch.dict(os.environ, {"FLIP_MODEM_SOCK": path}):
                        result = sms.at('AT+CMGS=1,"00"')
                    self.assertEqual(result, "+CMGS: 68\nOK\n")
                finally:
                    worker.join(timeout=2)
                self.assertEqual(received, [b'AT+CMGS=1,"00"\n'])


if __name__ == "__main__":
    unittest.main()
