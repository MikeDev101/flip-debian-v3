"""Conversation identity, group recipients, unread state, paging and deletion."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'build/rootfs-overlay/usr/local/lib/flip'))
sys.path.insert(0, str(ROOT / 'tools/telephony/mms'))
ATOMIC = ROOT / 'tools/platform/atomic-file'
sys.path.insert(0, str(ATOMIC))
import flip_atomic
from native_test_support import component_environment
from message_store import MessageStore
import conversations as C
from phone_numbers import address_key, metadata
from mms_store import MmsStore


def setUpModule():
    component = component_environment(flip_atomic, ATOMIC)
    component.__enter__()
    unittest.addModuleCleanup(component.__exit__, None, None, None)


class Numbers(unittest.TestCase):
    def test_international_national_and_significant_zero(self):
        for region, local, international in (
            ('US', '(212) 555-0100', '+12125550100'),
            ('GB', '020 7946 0018', '+442079460018'),
            ('IT', '06 1234 5678', '+390612345678'),
            ('DE', '030 123456', '+4930123456'),
            ('IL', '050-123-4567', '+972501234567'),
            ('AU', '02 5550 0100', '+61255500100'),
            ('JP', '03-1234-5678', '+81312345678'),
            ('BR', '021 11 98765-4321', '+5511987654321'),
        ):
            with self.subTest(region=region):
                self.assertEqual(address_key(local, region), international)

    def test_shortcodes_email_unknown_region(self):
        self.assertEqual(address_key('123', 'US'), '123')
        self.assertEqual(address_key('933', 'US'), '933')
        self.assertEqual(address_key('A@EXAMPLE.TEST'), 'a@example.test')
        self.assertEqual(address_key('+44 (20) 7946 0018', ''), '+442079460018')
        self.assertEqual(address_key('020 7946 0018', ''), '02079460018')
        self.assertEqual(address_key('00442079460018', 'DE'), '+442079460018')

    def test_all_regions_and_stock_mcc_coverage(self):
        data = metadata()
        self.assertGreater(len(data['regions']), 240)
        self.assertGreater(len(data['mcc']), 200)
        for mcc in range(310, 317):
            self.assertEqual(data['mcc'].get(str(mcc)), 'US')
        for region in data['regions']:
            with self.subTest(region=region):
                self.assertEqual(address_key('+123456789', region), '+123456789')
                self.assertEqual(address_key('933', region), '933')


class Conversations(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = patch.dict(os.environ, FLIP_REGION='US', FLIP_LINE1='+12125550099')
        self.env.start(); self.addCleanup(self.env.stop)
        self.store = MessageStore(self.tmp.name)
        self.addCleanup(self.store.close)

    def add(self, peer, direction='incoming', kind='message', status='Unread', created=10):
        mid = '%032x' % (self.store.db.execute('SELECT count(*) FROM messages').fetchone()[0] + 1)
        with self.store.db:
            self.store.db.execute('INSERT INTO messages VALUES(?,?,?,?,?,?,?)',
                (mid, direction, peer, created, 'Body ' + mid[-2:], status, kind))
        return mid

    def test_a_full_store_still_lists_every_message(self):
        # Storage exhausted: the index cannot be written. The list does not fail ("Messages unavailable"):
        # it is brought up to date in memory, and stored by the first sync that can write again.
        self.add('+12125550100')
        C.threads(self.store)
        for n in range(300):                                   # enough that indexing them needs new pages
            self.add('+1212555%04d' % (1000 + n), created=20 + n)
        db = self.store.db
        pages = db.execute('PRAGMA page_count').fetchone()[0]
        db.execute(f'PRAGMA max_page_count={pages}')          # no page more: SQLITE_FULL, as a full disk
        stored = db.execute('SELECT count(*) FROM main.message_conversations').fetchone()[0]
        rows = C.threads(self.store, limit=100)               # the newest first: none of them was indexed
        self.assertEqual(len(rows), 100)
        self.assertEqual(rows[0]['participants'], '["+12125551299"]')
        self.assertEqual(db.execute('SELECT count(*) FROM main.message_conversations').fetchone()[0], stored)
        self.assertEqual([r['id'] for r in C.messages(self.store, rows[0]['thread'])], ['%032x' % 301])
        self.assertEqual(C.notifications(self.store, limit=1)[0]['id'], '%032x' % 301)   # Home's notices too
        db.execute('PRAGMA max_page_count=1073741823')
        reopened = MessageStore(self.tmp.name); self.addCleanup(reopened.close)
        self.assertEqual(len(C.threads(reopened, limit=100)), 100)
        self.assertEqual(reopened.db.execute('SELECT count(*) FROM main.message_conversations').fetchone()[0], 301)

    def test_reply_sms_and_mms_share_one_thread(self):
        a = self.add('+12125550100')
        b = self.add('(212) 555-0100', 'outgoing', status='Delivered', created=20)
        c = self.add('+12125550100', kind='mms', status='Received', created=30)
        rows = C.threads(self.store)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]['count'], rows[0]['unread']), (3, 2))
        self.assertEqual([r['id'] for r in C.messages(self.store, rows[0]['thread'])], [a, b, c])
        C.mark_read(self.store, rows[0]['thread'])
        self.assertEqual(C.threads(self.store)[0]['unread'], 0)
        self.assertEqual(self.store.get(b)['status'], 'Delivered')
        self.assertEqual(self.store.get(c)['status'], 'Received')

    def test_group_is_order_independent_excludes_self_and_differs_from_individual(self):
        mms = MmsStore(self.tmp.name)
        self.add('+12125550100')
        a = self.add('+12125550100,+12125550101', 'outgoing', 'mms', 'Sent', 20)
        b = self.add('+12125550101', kind='mms', created=30)
        with mms.db:
            for mid, sender, recipients in (
                (a, None, ['+12125550101', '+12125550100']),
                (b, '+12125550101/TYPE=PLMN', ['+12125550099/TYPE=PLMN', '+12125550100/TYPE=PLMN'])):
                mms.db.execute('INSERT INTO mms(message,sender,recipients,updated) VALUES(?,?,?,?)',
                    (mid, sender, json.dumps(recipients), 100))
        rows = C.threads(self.store)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]['count'], 2)
        self.assertEqual(set(json.loads(rows[0]['participants'])), {'+12125550100', '+12125550101'})
        mms.db.close()

    def test_a_picture_to_this_phone_alone_is_the_senders_conversation_even_without_its_own_number(self):
        # the phone may not know its number (no line1); To holds one address: this phone's, left out (AOSP)
        os.environ.pop('FLIP_LINE1')
        mms = MmsStore(self.tmp.name)
        self.add('+12125550101')                                       # an earlier text from the same sender
        b = self.add('+12125550101', kind='mms', created=30)
        with mms.db:
            mms.db.execute('INSERT INTO mms(message,sender,recipients,updated) VALUES(?,?,?,?)',
                           (b, '+12125550101/TYPE=PLMN', json.dumps(['+12125550098/TYPE=PLMN']), 100))
        rows = C.threads(self.store)
        self.assertEqual(len(rows), 1)                                 # one conversation: the sender's
        self.assertEqual(json.loads(rows[0]['participants']), ['+12125550101'])
        mms.db.close()

    def test_a_picture_to_this_phone_and_another_is_still_a_group(self):
        mms = MmsStore(self.tmp.name)
        b = self.add('+12125550101', kind='mms', created=30)
        with mms.db:
            mms.db.execute('INSERT INTO mms(message,sender,recipients,updated) VALUES(?,?,?,?)',
                           (b, '+12125550101', json.dumps(['+12125550099', '+12125550100']), 100))
        self.assertEqual(set(json.loads(C.threads(self.store)[0]['participants'])), {'+12125550100', '+12125550101'})
        mms.db.close()

    def test_different_unknown_senders_do_not_merge(self):
        self.add('Unknown sender', kind='mms')
        self.add('Unknown sender', kind='mms', created=20)
        self.assertEqual(len(C.threads(self.store)), 2)

    def test_self_messages_are_one_thread(self):
        self.add('+12125550099')
        self.add('2125550099', 'outgoing', status='Sent')
        self.assertEqual(len(C.threads(self.store)), 1)

    def test_page_boundaries_with_identical_timestamps(self):
        ids = [self.add('+12125550100') for _ in range(61)]
        thread = C.threads(self.store)[0]['thread']
        latest = C.messages(self.store, thread)
        older = C.messages(self.store, thread, before=latest[0]['id'])
        self.assertEqual([r['id'] for r in older + latest], ids)
        self.assertEqual(C.messages(self.store, thread, before=older[0]['id']), [])

    def test_region_changes_do_not_reinterpret_old_national_numbers(self):
        self.add('02079460018')
        with patch.dict(os.environ, FLIP_REGION='GB'):
            original = C.threads(self.store)[0]['thread']
        with patch.dict(os.environ, FLIP_REGION='DE'):
            self.assertEqual(C.threads(self.store)[0]['thread'], original)

    def test_notifications_use_latest_incoming_arrival_and_ignore_outgoing_signaling_and_read(self):
        first=self.add('+12125550100',created=1000)
        latest=self.add('+12125550100',created=100)  # clock corrected backwards
        self.add('+12125550100','outgoing',status='Delivered',created=2000)
        self.add('+12125550101',kind='service')
        self.add('+12125550102',kind='wap')
        rows=C.notifications(self.store)
        self.assertEqual([(r['id'],r['unread']) for r in rows],[(latest,2)])
        self.assertEqual(rows[0]['peer'],'+12125550100')
        C.mark_read(self.store,rows[0]['thread']);self.assertEqual(C.notifications(self.store),[])

    def test_notification_dismiss_is_snapshot_scoped_durable_and_does_not_mark_read(self):
        old=self.add('+12125550100',created=500)
        snapshot=self.add('+12125550100',created=1000)
        newer=self.add('+12125550100',created=100)
        other=self.add('+12125550101',created=150)
        C.dismiss_notifications(self.store,snapshot)
        self.assertEqual({r['id'] for r in C.notifications(self.store)},{newer,other})
        self.assertEqual(self.store.get(old)['status'],'Unread')
        self.assertEqual(self.store.db.execute('SELECT sum(seen) FROM message_read_state').fetchone()[0],0)
        reopened=MessageStore(self.tmp.name)
        try:self.assertEqual({r['id'] for r in C.notifications(reopened)},{newer,other})
        finally:reopened.close()
        C.dismiss_notifications(self.store)
        self.assertEqual(C.notifications(self.store),[])
        fresh=self.add('+12125550100',created=50)
        self.assertEqual([r['id'] for r in C.notifications(self.store)],[fresh])
        self.store.delete(snapshot);C.notifications(self.store)
        self.assertIsNone(self.store.db.execute('SELECT message FROM message_notification_dismissed WHERE message=?',(snapshot,)).fetchone())
        with self.assertRaises(ValueError):C.dismiss_notifications(self.store,'f'*32)
        self.assertEqual([r['id'] for r in C.notifications(self.store)],[fresh])

    def test_notification_cli_is_seven_escaped_fields_with_attachment_fallback_and_exact_dismiss(self):
        import subprocess
        mid=self.add('+12125550100',kind='mms')
        with self.store.db:self.store.db.execute('UPDATE messages SET body=? WHERE id=?',('  ',mid))
        command=[sys.executable,str(ROOT/'build/rootfs-overlay/usr/local/sbin/flip-message')]
        env=dict(os.environ,FLIP_SMS_STORE=self.tmp.name)
        rows=subprocess.check_output(command+['notifications-ui'],env=env,text=True).splitlines()
        self.assertEqual(len(rows),1);fields=rows[0].split('\t')
        self.assertEqual(len(fields),7);self.assertEqual(fields[1],mid);self.assertEqual(fields[5],'Picture message')
        self.assertEqual(fields[6],str(int(self.store.get(mid)['created'])))   # no raw PDU: its own time
        subprocess.run(command+['notifications-dismiss',mid],env=env,check=True)
        self.assertEqual(subprocess.check_output(command+['notifications-ui'],env=env,text=True),'')
        self.assertEqual(self.store.get(mid)['status'],'Unread')

    def test_delete_removes_attachment_files_and_all_additive_rows(self):
        mid = self.add('+12125550100', kind='mms')
        mms = MmsStore(self.tmp.name)
        directory = mms.files / mid; directory.mkdir()
        path = directory / 'part-0.jpg'; path.write_bytes(b'private attachment')
        with mms.db:
            mms.db.execute('INSERT INTO mms(message,updated) VALUES(?,?)', (mid, 100))
            mms.db.execute('INSERT INTO mms_parts(message,sequence,path) VALUES(?,?,?)', (mid, 0, str(path)))
        C.threads(self.store)
        self.store.delete(mid)
        self.assertFalse(directory.exists())
        self.assertEqual(C.threads(self.store), [])
        self.assertEqual(mms.db.execute('SELECT count(*) FROM mms_parts').fetchone()[0], 0)
        self.assertEqual(mms.db.execute('SELECT count(*) FROM mms').fetchone()[0], 0)
        mms.db.close()
