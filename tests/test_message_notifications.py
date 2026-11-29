"""Durable notification hint survives a competing ingester and an unavailable event file."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'build/rootfs-overlay/usr/local/lib/flip'))
from message_store import MessageStore
HELLO='00040A9121436587090000621151320300000AE8329BFD4697D9EC37'

class NotificationDelivery(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
  (self.root/'messages').mkdir();(self.root/'messages'/'independent.pdu').write_text(HELLO+'\n')
  self.store=MessageStore(self.root);self.addCleanup(self.store.close);self.events=self.root/'events'
 def pending(self):return self.store.db.execute('SELECT count(*) FROM message_notification_outbox').fetchone()[0]
 def test_a_competing_ingester_cannot_consume_the_notification(self):
  self.assertEqual(self.store.ingest().messages,1);self.assertEqual(self.pending(),1)
  other=MessageStore(self.root)
  try:
   self.assertEqual(other.ingest().messages,0);self.assertTrue(other.notify_pending(self.events))
  finally:other.close()
  self.assertEqual(self.events.read_text().count('+FLIPSMS: received'),1);self.assertEqual(self.pending(),0)
  self.assertFalse(self.store.notify_pending(self.events))
 def test_failed_short_or_interrupted_append_retains_the_outbox_and_retry_has_one_hint(self):
  self.store.ingest()
  with self.assertRaises(OSError):self.store.notify_pending(self.root/'missing'/'events')
  self.assertEqual(self.pending(),1)
  write=os.write;first=True
  def short(fd,data):
   nonlocal first
   if first:first=False;raise InterruptedError()
   return write(fd,data[:2])
  with patch('message_store.os.write',side_effect=short):self.assertTrue(self.store.notify_pending(self.events))
  self.assertEqual(self.pending(),0);self.assertEqual(self.events.read_text().splitlines()[-1].split(' ',1)[1],'+FLIPSMS: received')
 def test_failed_write_retains_pending_and_non_regular_destination_is_refused(self):
  self.store.ingest()
  with patch('message_store.os.write',return_value=0),self.assertRaises(OSError):self.store.notify_pending(self.events)
  self.assertEqual(self.pending(),1)
  fifo=self.root/'fifo';os.mkfifo(fifo)
  with self.assertRaises(OSError):self.store.notify_pending(fifo)
  self.assertEqual(self.pending(),1)
  self.store.delete(self.store.list()[0]['id']);self.assertEqual(self.pending(),0)
 def test_cli_drains_a_previously_indexed_sms_and_private_store_is_isolated(self):
  self.store.ingest();self.assertFalse(self.store.notify_pending());self.assertEqual(self.pending(),1)
  env=dict(os.environ,FLIP_SMS_STORE=str(self.root),FLIP_SMS_EVENTS=str(self.events))
  command=[sys.executable,str(ROOT/'build/rootfs-overlay/usr/local/sbin/flip-message'),'notifications-ui']
  result=subprocess.run(command,env=env,check=True,text=True,capture_output=True)
  self.assertEqual(len(result.stdout.splitlines()),1);self.assertEqual(self.pending(),0)
  self.assertIn('+FLIPSMS: received',self.events.read_text())
  self.assertEqual(self.store.db.execute('SELECT status FROM messages').fetchone()[0],'Unread')

if __name__=='__main__':unittest.main()
