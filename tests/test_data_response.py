"""Actual fragmented Unix replies preserve modem retry semantics without leaking fields."""
from pathlib import Path
import json,socket,sys,tempfile,threading,unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'build/rootfs-overlay/usr/local/lib/flip'))
import data_connection as data


class DataReplies(unittest.TestCase):
    def reply(self,raw):
        with tempfile.TemporaryDirectory(prefix='flip-data-reply-') as root:
            path=str(Path(root)/'socket')
            with socket.socket(socket.AF_UNIX) as server:
                server.bind(path);server.listen(1);server.settimeout(2)
                errors=[]
                def serve():
                    try:
                        with server.accept()[0] as peer:
                            peer.settimeout(2)
                            command=b''
                            while not command.endswith(b'\n') and len(command)<256:
                                part=peer.recv(256)
                                if not part:break
                                command+=part
                            self.assertEqual(command,b'AT+FLIPDATA=default\n')
                            for offset in range(0,len(raw),7):peer.sendall(raw[offset:offset+7])
                    except BaseException as error:errors.append(error)
                worker=threading.Thread(target=serve);worker.start()
                try:
                    with patch.object(data,'MODEM_SOCKET',path):return data.request('AT+FLIPDATA=default',timeout=2)
                finally:
                    worker.join(timeout=3);self.assertFalse(worker.is_alive())
                    if errors:raise errors[0]

    def failure(self,cause=33,retry=2147483647,error=33,**extra):
        return (json.dumps([dict(status=cause,retry=retry,**extra)])+f'\nERROR data connection {error}\n').encode()

    def test_permanent_modem_reply_retains_do_not_retry(self):
        with self.assertRaises(data.DataCallFailure) as result:
            self.reply(self.failure(password='not-for-errors',apn='private-apn'))
        error=result.exception
        self.assertEqual((error.cause,error.retry_ms,error.ril_error),(33,2147483647,33))
        self.assertTrue(error.never_retry)
        self.assertNotIn('not-for-errors',str(error));self.assertNotIn('private-apn',str(error))

    def test_suggested_delay_and_unspecified_delay_are_distinct(self):
        for delay in (0,2000,-1):
            with self.subTest(delay=delay),self.assertRaises(data.DataCallFailure) as result:self.reply(self.failure(26,delay,26))
            self.assertEqual(result.exception.retry_ms,delay);self.assertFalse(result.exception.never_retry)

    def test_ril_failure_without_modem_payload_is_not_a_fake_modem_cause(self):
        with self.assertRaises(data.DataCallFailure) as result:self.reply(b'ERROR data connection 2\n')
        self.assertIsNone(result.exception.cause);self.assertIsNone(result.exception.retry_ms)
        self.assertEqual(result.exception.ril_error,2)

    def test_success_and_plain_at_responses_remain_compatible(self):
        row=dict(status=0,active=2,cid=3)
        self.assertEqual(self.reply((json.dumps([row])+'\nOK\n').encode()),[row])
        self.assertEqual(self.reply(b'[]\nOK\n'),[])
        self.assertIsNone(self.reply(b'OK\n'))

    def test_malformed_or_inconsistent_failures_cannot_schedule_a_retry(self):
        for raw in (self.failure(cause=0),self.failure(retry=True),self.failure(retry=-2),
                    self.failure(retry=2147483648),self.failure(cause='33'),self.failure(error=26),
                    b'[null]\nERROR data connection 33\n',b'[]\nERROR data connection 33\n',
                    b'[broken\nERROR data connection 33\n',b'ERROR data connection 9999999999\n'):
            with self.subTest(raw=raw),self.assertRaises(RuntimeError) as result:self.reply(raw)
            self.assertNotIsInstance(result.exception,data.DataCallFailure)

    def test_unknown_peer_error_text_is_never_echoed(self):
        with self.assertRaisesRegex(RuntimeError,'^Mobile network request failed$'):
            self.reply(b'ERROR password=do-not-display\n')

    def test_empty_reply_is_a_failure(self):
        with self.assertRaisesRegex(RuntimeError,'no response'):self.reply(b'')

    def test_internal_negative_causes_are_preserved_without_becoming_permanent(self):
        for cause in (-1,-3,-5):
            with self.subTest(cause=cause),self.assertRaises(data.DataCallFailure) as result:self.reply(self.failure(cause,-1,cause))
            self.assertEqual(result.exception.cause,cause);self.assertFalse(result.exception.never_retry)
