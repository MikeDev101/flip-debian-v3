"""Exercise the UI adapter as a process with real SQLite and isolated send stubs."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
import time

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / 'build/rootfs-overlay/usr/local/sbin/flip-message'


class MessageCLI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.env = dict(os.environ, FLIP_SMS_STORE=str(self.root), FLIP_REGION='US')

    def run_cli(self, *args, code=0):
        p = subprocess.run([str(CLI), *args], env=self.env, capture_output=True, text=True, timeout=10)
        self.assertEqual(p.returncode, code, p.stderr)
        return p.stdout

    def stub(self, name, result=0):
        directory = self.root / 'bin'; directory.mkdir(exist_ok=True)
        self.env['PATH'] = str(directory) + ':' + os.environ['PATH']
        self.env['FLIP_TEST_ARGS'] = str(self.root / 'args.json')
        path = directory / name
        path.write_text('#!/usr/bin/python3\nimport json,os,sys\n'
                        'open(os.environ["FLIP_TEST_ARGS"],"w").write(json.dumps(sys.argv))\n'
                        f'sys.exit({result})\n')
        path.chmod(0o755)

    def test_draft_escaping_and_attachments_round_trip(self):
        text = 'Hello\tthere\n✓ \\ next'
        path = str(self.root / 'voice note.m4a')
        self.run_cli('draft-save', 'new', '+12125550100', text, path)
        out = self.run_cli('draft-ui', 'new')
        self.assertEqual(len(out.splitlines()), 2)
        self.assertIn('Hello\\tthere\\n✓ \\\\ next', out)
        self.assertIn('attachment\t' + path, out)

    def test_sms_success_removes_draft(self):
        self.stub('flip-sms')
        self.assertEqual(self.run_cli('send', 'new', '+12125550100', 'Hello'), 'SENT\n')
        self.assertEqual(self.run_cli('draft-ui', 'new'), '')
        self.assertEqual(json.loads((self.root/'args.json').read_text())[1:], ['send', '+12125550100', 'Hello'])

    def test_attachment_and_group_use_mms_without_a_shell(self):
        self.stub('flip-mms')
        path = str(self.root / 'photo $(never-run).jpg')
        self.run_cli('send', 'new', '+12125550100,+12125550101', 'Caption', path)
        self.assertEqual(json.loads((self.root/'args.json').read_text())[1:],
                         ['send', '+12125550100,+12125550101', '--text', 'Caption', '--attach', path])

    def test_unknown_submission_keeps_draft_and_is_not_retried(self):
        self.stub('flip-mms', 3)
        self.assertEqual(self.run_cli('send', 'new', '+12125550100', '', '/voice.m4a', code=3), 'UNKNOWN\n')
        self.assertIn('/voice.m4a', self.run_cli('draft-ui', 'new'))

    def test_failed_submission_keeps_body(self):
        self.stub('flip-sms', 1)
        self.assertEqual(self.run_cli('send', 'new', '+12125550100', 'Unsent', code=1), 'FAILED\n')
        self.assertIn('Unsent', self.run_cli('draft-ui', 'new'))

    def stub_failing_after_storing(self, name):
        """A sender that took the message, stored it as Failed (as flip-sms and flip-mms do), and failed."""
        directory = self.root / 'bin'; directory.mkdir(exist_ok=True)
        self.env['PATH'] = str(directory) + ':' + os.environ['PATH']
        path = directory / name
        path.write_text('#!/usr/bin/python3\nimport os,sqlite3,sys\n'
                        'db=sqlite3.connect(os.path.join(os.environ["FLIP_SMS_STORE"],"messages.sqlite"))\n'
                        'db.execute("INSERT INTO messages VALUES(?,?,?,?,?,?,?)",("f"*32,"outgoing","+12125550100",'
                        '1,"Unsent","Failed","message"))\ndb.commit()\nsys.exit(1)\n')
        path.chmod(0o755)

    def test_a_failure_the_store_kept_says_so_and_leaves_no_draft_copy(self):
        # The conversation holds it as Failed (Resend there), as stock; the composer may close
        self.stub_failing_after_storing('flip-sms')
        self.assertEqual(self.run_cli('send', 'new', '+12125550100', 'Unsent', code=1), 'FAILED\nSTORED\n')
        self.assertEqual(self.run_cli('draft-ui', 'new'), '')

    def test_a_refusal_before_the_store_keeps_the_draft(self):
        self.stub('flip-mms', 1)                                    # e.g. audio the carrier does not allow
        self.assertEqual(self.run_cli('send', 'new', '+12125550100', '', '/note.amr', code=1), 'FAILED\n')
        self.assertIn('/note.amr', self.run_cli('draft-ui', 'new'))

    def test_blank_message_does_not_start_a_sender(self):
        self.stub('flip-sms')
        self.run_cli('send', 'new', '+12125550100', '', code=1)
        self.assertFalse((self.root/'args.json').exists())

    def test_delayed_autosave_cannot_replace_a_newer_draft(self):
        self.run_cli('draft-save', '--revision', '200', 'new', '+12125550100', 'Newer')
        self.run_cli('draft-save', '--revision', '100', 'new', '+12125550100', 'Older')
        self.assertIn('Newer', self.run_cli('draft-ui', 'new'))
        self.assertNotIn('Older', self.run_cli('draft-ui', 'new'))

    def test_delayed_autosave_cannot_resurrect_a_sent_draft(self):
        self.stub('flip-sms')
        self.run_cli('send', '--revision', '200', 'new', '+12125550100', 'Sent')
        self.run_cli('draft-save', '--revision', '100', 'new', '+12125550100', 'Old autosave')
        self.assertEqual(self.run_cli('draft-ui', 'new'), '')

    def test_old_send_completion_preserves_a_new_composition(self):
        self.stub('flip-sms')
        self.run_cli('draft-save', '--revision', '300', 'new', '+12125550100', 'New draft')
        self.run_cli('send', '--revision', '200', 'new', '+12125550100', 'Earlier message')
        self.assertIn('New draft', self.run_cli('draft-ui', 'new'))

    def draft_rows(self):
        """Every stored draft row and draft head, exactly as stored (bytes of each column)."""
        with sqlite3.connect(self.root/'messages.sqlite') as db:
            return (db.execute('SELECT * FROM message_drafts ORDER BY key').fetchall(),
                    db.execute('SELECT * FROM message_draft_heads ORDER BY key').fetchall())

    def test_editing_sessions_never_touch_the_saved_draft(self):
        # D24: what is typed before the draft is read is saved in a session KEY~id; listed after the draft, newest
        # first; saving, sending and clearing a session leave the draft row and its head byte-for-byte as they were.
        session, other = 'new~' + 'a'*32, 'new~' + 'b'*32
        self.run_cli('draft-save', '--revision', '5', 'new', '+15550100100', 'See you soon.', '/tmp/sample.png')
        with sqlite3.connect(self.root/'messages.sqlite') as db:
            draft = db.execute("SELECT * FROM message_drafts WHERE key='new'").fetchone()
            head = db.execute("SELECT * FROM message_draft_heads WHERE key='new'").fetchone()
        self.run_cli('draft-save', '--revision', '6', session, '15550100105', 'Hi', '/tmp/a.png')
        time.sleep(0.02)
        self.run_cli('draft-save', '--revision', '7', other, '15550100106', 'Hey')
        self.assertEqual(self.run_cli('draft-ui', 'new').splitlines(), [
            'new\t+15550100100\tSee you soon.\t\t\t', 'attachment\t/tmp/sample.png\t\t\t\t',
            f'session\t{other}\t15550100106\tHey\t\t',
            f'session\t{session}\t15550100105\tHi\t\t', f'session-attachment\t{session}\t/tmp/a.png\t\t\t'])
        self.stub('flip-mms')
        self.assertEqual(self.run_cli('send', '--revision', '8', session, '15550100105', 'Hi', '/tmp/a.png'), 'SENT\n')
        self.run_cli('draft-clear', '--revision', '9', other)
        self.assertEqual(self.run_cli('draft-ui', 'new').splitlines(), [
            'new\t+15550100100\tSee you soon.\t\t\t', 'attachment\t/tmp/sample.png\t\t\t\t'])
        with sqlite3.connect(self.root/'messages.sqlite') as db:
            self.assertEqual(db.execute("SELECT * FROM message_drafts WHERE key='new'").fetchone(), draft)
            self.assertEqual(db.execute("SELECT * FROM message_draft_heads WHERE key='new'").fetchone(), head)
        # a delayed autosave of a cleared session cannot bring it back
        self.run_cli('draft-save', '--revision', '8', other, '15550100106', 'late')
        self.assertNotIn('late', self.run_cli('draft-ui', 'new'))
        # a session belongs to one draft: KEY~ and 32 hex, nothing else
        for bad in ('new~' + 'a'*31, 'new~' + 'A'*32, 'other~' + 'a'*32, 'new~' + 'a'*32 + '~' + 'b'*32):
            self.run_cli('draft-save', bad, '1', 'x', code=2)
        self.run_cli('draft-ui', session, code=2)

    def test_promote_cannot_replace_a_draft_that_appeared_after_an_empty_read(self):
        peer = '+15550100105'
        session = 'new~' + 'a' * 32
        self.assertEqual(self.run_cli('draft-ui', 'new'), '')
        self.run_cli('draft-save', '--revision', '9', 'new', peer, 'Competing draft')
        self.run_cli('draft-save', '--revision', '10', session, peer, 'Private edit')
        before = self.draft_rows()
        self.assertEqual(self.run_cli('draft-promote', '--revision', '10',
                                      session, peer, 'Private edit', code=4), 'REFUSED\n')
        self.assertEqual(self.draft_rows(), before)

    def test_resend_reports_like_send_and_passes_only_the_identifier(self):
        message = 'a' * 32
        self.run_cli('threads-ui')
        with sqlite3.connect(self.root / 'messages.sqlite') as db:
            db.execute('INSERT INTO messages VALUES(?,?,?,?,?,?,?)',
                       (message, 'outgoing', '+15550100105', 1000, 'Hello', 'Failed', 'message'))
        for result, word in ((0, 'SENT'), (1, 'FAILED'), (3, 'UNKNOWN')):
            self.stub('flip-sms', result)
            self.assertEqual(self.run_cli('resend', message, code=result).strip(), word)
            self.assertEqual(json.loads((self.root / 'args.json').read_text())[1:], ['resend', message])
        self.run_cli('resend', 'not-an-id', code=2)

    def test_resend_clears_only_the_drafts_that_hold_exactly_the_resent_text(self):
        self.run_cli('threads-ui')
        peer, message = '+15550100105', 'a' * 32
        with sqlite3.connect(self.root / 'messages.sqlite') as db:
            db.execute('INSERT INTO messages VALUES(?,?,?,?,?,?,?)',
                       (message, 'outgoing', peer, 1000, 'Running late', 'Failed', 'message'))
        thread = self.run_cli('thread-for', peer).strip()
        def drafts():
            with sqlite3.connect(self.root / 'messages.sqlite') as db:
                return dict(db.execute('SELECT key, body FROM message_drafts'))
        self.run_cli('draft-save', '--revision', '1', thread, peer, 'Running late')
        self.run_cli('draft-save', '--revision', '1', 'new', peer, 'Running late')
        self.stub('flip-sms', 1)
        self.assertEqual(self.run_cli('resend', message, code=1).strip(), 'FAILED')
        self.assertEqual(drafts(), {thread: 'Running late', 'new': 'Running late'})   # not sent: both kept
        self.run_cli('draft-save', '--revision', '2', 'new', '+15550100999', 'Running late')   # another recipient
        self.stub('flip-sms')
        self.assertEqual(self.run_cli('resend', message).strip(), 'SENT')
        self.assertEqual(drafts(), {'new': 'Running late'})                     # the thread's copy went
        now = str(time.monotonic_ns())                     # the interface's clock (CLOCK_MONOTONIC), after the clear
        self.run_cli('draft-save', '--revision', now, thread, peer, 'Running late, sorry')   # edited: kept
        self.run_cli('resend', message)
        self.assertEqual(drafts()[thread], 'Running late, sorry')

    def test_resend_of_a_picture_message_goes_to_flip_mms_and_clears_its_copy(self):
        self.run_cli('threads-ui')
        peer, message = '+15550100105', 'b' * 32
        with sqlite3.connect(self.root / 'messages.sqlite') as db:
            db.execute('INSERT INTO messages VALUES(?,?,?,?,?,?,?)', (message, 'outgoing', peer, 1000, '[1 attachment]', 'Failed', 'mms'))
            db.execute('CREATE TABLE IF NOT EXISTS mms_parts (message TEXT, sequence INTEGER, content_type TEXT, name TEXT, '
                       'content_id TEXT, charset INTEGER, path TEXT, size INTEGER, sha256 TEXT, PRIMARY KEY(message, sequence))')
            db.execute('INSERT INTO mms_parts VALUES(?,?,?,?,?,?,?,?,?)', (message, 0, 'image/png', 'walk.png', None, None, '/x', 1, 'h'))
        thread = self.run_cli('thread-for', peer).strip()
        self.run_cli('draft-save', '--revision', '1', thread, peer, '', '/home/me/Pictures/walk.png')     # the kept copy
        self.run_cli('draft-save', '--revision', '1', 'new', peer, '', '/home/me/Pictures/other.png')     # another picture
        self.stub('flip-mms')
        self.assertEqual(self.run_cli('resend', message).strip(), 'SENT')
        self.assertEqual(json.loads((self.root / 'args.json').read_text())[1:], ['resend', message])
        with sqlite3.connect(self.root / 'messages.sqlite') as db:
            kept = dict(db.execute('SELECT key, paths FROM message_drafts'))
        self.assertNotIn(thread, kept)                                          # the same picture, no text: cleared
        self.assertIn('other.png', kept['new'])                                 # a different picture: kept

    def test_threads_list_marks_a_conversation_with_unsent_work(self):
        """Stock ConversationListItem: ", Draft" on a conversation that has a draft (text or attachments)."""
        self.run_cli('threads-ui')
        peer = '+15550100105'
        with sqlite3.connect(self.root / 'messages.sqlite') as db:
            db.execute('INSERT INTO messages VALUES(?,?,?,?,?,?,?)',
                       ('a' * 32, 'incoming', peer, 1000, 'Hello', 'Unread', 'message'))
        def state():
            rows = [line.split('\t') for line in self.run_cli('threads-ui').splitlines()]
            self.assertEqual(len(rows), 1); return rows[0][2]
        thread = self.run_cli('threads-ui').split('\t', 1)[0]
        self.assertEqual(state(), 'Unread')
        self.run_cli('draft-save', '--revision', '1', thread, peer, '')        # the recipient alone is not work
        self.assertEqual(state(), 'Unread')
        self.run_cli('draft-save', '--revision', '2', thread, peer, 'On my way')
        self.assertEqual(state(), 'Unread Draft')
        self.run_cli('read', thread)
        self.assertEqual(state(), 'Draft')
        self.run_cli('draft-clear', '--revision', '3', thread)
        self.assertNotIn('Draft', state())
        self.run_cli('draft-save', '--revision', '4', thread + '~' + 'b' * 32, peer, '', '/tmp/a.png')   # a session
        self.assertEqual(state(), 'Draft')

    def test_delete_thread_blocks_delayed_first_save_of_its_editing_sessions(self):
        self.run_cli('threads-ui')
        message = 'a' * 32
        peer = '+15550100105'
        with sqlite3.connect(self.root / 'messages.sqlite') as db:
            db.execute('INSERT INTO messages VALUES(?,?,?,?,?,?,?)',
                       (message, 'incoming', peer, 1000, 'Hello', 'Unread', 'message'))
        thread = self.run_cli('threads-ui').split('\t', 1)[0]
        session = thread + '~' + 'b' * 32
        other_session = 'new~' + 'c' * 32
        self.assertIn('DELETED', self.run_cli('delete-thread', '--revision', '20', thread, message))

        # The editing session had no database row when Delete was confirmed.
        self.run_cli('draft-save', '--revision', '19', session, peer, 'Delayed pre-delete save')
        self.assertEqual(self.run_cli('draft-ui', thread), '')
        self.assertEqual(self.run_cli('threads-ui'), '')

        self.run_cli('draft-save', '--revision', '19', other_session, peer, 'Different draft')
        self.assertIn('Different draft', self.run_cli('draft-ui', 'new'))
        self.run_cli('draft-save', '--revision', '21', session, peer, 'Edit after Delete')
        self.assertIn('Edit after Delete', self.run_cli('draft-ui', thread))

    def test_incoming_text_only_mms_does_not_offer_duplicate_download(self):
        self.run_cli('threads-ui')
        mid = 'a'*32
        with sqlite3.connect(self.root/'messages.sqlite') as db:
            db.execute('INSERT INTO messages VALUES(?,?,?,?,?,?,?)', (mid,'incoming','+12125550100',1000,'Hello','Received','mms'))
            db.execute('CREATE TABLE mms(message TEXT,state TEXT)')
            db.execute('INSERT INTO mms VALUES(?,?)', (mid,'acknowledged'))
        out = self.run_cli('show-ui', mid).splitlines()
        self.assertEqual(out[1].split('\t')[4], '0')

    def test_thread_for_a_number_is_its_conversations_id_before_and_after_a_message(self):
        before = self.run_cli('thread-for', '2125550100').strip()          # no message yet: the future id
        self.run_cli('threads-ui')
        with sqlite3.connect(self.root / 'messages.sqlite') as db:
            db.execute('INSERT INTO messages VALUES(?,?,?,?,?,?,?)',
                       ('a' * 32, 'incoming', '+12125550100', 1000, 'Hi', 'Unread', 'message'))
        thread = self.run_cli('threads-ui').split('\t', 1)[0]
        self.assertEqual(before, thread)                                      # national and international forms
        self.assertEqual(self.run_cli('thread-for', '+12125550100').strip(), thread)
        self.assertNotEqual(self.run_cli('thread-for', '2125550101').strip(), thread)
        self.run_cli('thread-for', '../x', code=1)
        self.run_cli('thread-for', '', code=1)

    def test_thread_list_uses_short_dates_and_preserves_unread_state(self):
        self.env.update(TZ="UTC", LC_ALL="C")
        created = datetime(2020, 11, 16, tzinfo=timezone.utc).timestamp()
        mid = 'a' * 32
        self.run_cli('threads-ui')
        with sqlite3.connect(self.root / 'messages.sqlite') as db:
            db.execute('INSERT INTO messages VALUES(?,?,?,?,?,?,?)',
                       (mid, 'incoming', '+12125550100', created, 'Older text', 'Unread', 'message'))
        fields = self.run_cli('threads-ui').splitlines()[0].split('\t')
        self.assertEqual(fields[1:4], [mid, 'Unread', '11/16/20'])            # field 2: the last arrival (delete-thread)
        self.assertEqual(fields[-1], 'Older text')
        self.run_cli('read', fields[0])
        fields = self.run_cli('threads-ui').splitlines()[0].split('\t')
        self.assertEqual(fields[2:4], ['Read', '11/16/20'])
        self.assertIn('Nov 16,', self.run_cli('thread-ui', fields[0]))

    def test_conversation_shows_long_messages_whole(self):
        # A tester's "long texts are cut off": thread-ui cut every body to 240 (query) then 90 characters.
        self.run_cli('threads-ui');mid='c'*32
        body='First line of a long text.\n'+'word '*80+'the end.'
        with sqlite3.connect(self.root/'messages.sqlite') as db:
            db.execute('INSERT INTO messages VALUES(?,?,?,?,?,?,?)',(mid,'incoming','+12125550100',time.time(),body,'Read','message'))
        thread=self.run_cli('threads-ui').split('\t')[0]
        fields=self.run_cli('thread-ui',thread).splitlines()[0].split('\t')
        self.assertEqual(fields[5],body.replace('\n','\\n'))                  # whole, the line break kept (escaped)
        self.assertNotIn(',', fields[3])                                       # the bubble keeps its compact time
        self.assertLessEqual(len(self.run_cli('threads-ui').splitlines()[0].split('\t')[-1]),90)   # the list previews

    def test_optional_thread_attachment_indicator_keeps_status_and_body_separate(self):
        self.run_cli('threads-ui');mid='b'*32
        with sqlite3.connect(self.root/'messages.sqlite') as db:
            db.execute('INSERT INTO messages VALUES(?,?,?,?,?,?,?)',(mid,'incoming','+12125550100',time.time(),'A photo','Read','message'))
        thread=self.run_cli('threads-ui').split('\t')[0]
        plain=self.run_cli('thread-ui',thread)
        self.assertEqual(len(plain.splitlines()),1)
        self.assertEqual(self.run_cli('thread-ui',thread,'--parts'),plain)
        with sqlite3.connect(self.root/'messages.sqlite') as db:
            db.execute('CREATE TABLE mms_parts(message TEXT,sequence INTEGER,content_type TEXT)')
            db.executemany('INSERT INTO mms_parts VALUES(?,?,?)',[(mid,0,'application/smil'),(mid,1,'text/plain'),(mid,2,'image/jpeg')])
        marked=self.run_cli('thread-ui',thread,'--parts').splitlines()
        self.assertEqual(len(marked),2)
        self.assertEqual(marked[0],plain.strip())
        self.assertEqual(marked[1].split('\t'),[mid,'part','image/jpeg','','',''])
        with sqlite3.connect(self.root/'messages.sqlite') as db:
            db.execute('DROP TABLE mms_parts')
            db.execute('CREATE TABLE mms_parts(message TEXT,sequence INTEGER,content_type TEXT,name TEXT,content_id TEXT,charset INTEGER,path TEXT,size INTEGER,sha256 TEXT)')
            db.executemany('INSERT INTO mms_parts VALUES(?,?,?,?,?,?,?,?,?)',[(mid,0,'application/smil',None,None,None,'/x/s.smil',1,''),
                (mid,1,'image/jpeg','Photo.jpg',None,None,'/var/lib/flip/mms/x/part-01.jpg',10,'')])
        located=self.run_cli('thread-ui',thread,'--parts').splitlines()
        self.assertEqual(located[1].split('\t'),[mid,'part','image/jpeg','Photo.jpg','/var/lib/flip/mms/x/part-01.jpg',''])
        self.assertNotIn(time.strftime('%b %d'),marked[0].split('\t')[3])
        self.assertIn(time.strftime('%b %d'),self.run_cli('show-ui',mid))

    def test_thread_lists_every_attachment_and_drops_stand_in_text(self):
        # The bubble shows a picture message's first attachment and says how many it holds (stock MessageListItem): it
        # needs every one, in order, as the message's Attachments lists them; "[2 attachments]" and "[MMS]" are only
        # stand-ins for a list's preview, never a bubble's text. A text of its own, or an SMS, is kept as it is.
        self.run_cli('threads-ui'); peer = '+15550100105'
        sent, got, typed, sms = 'a' * 32, 'b' * 32, 'c' * 32, 'd' * 32
        with sqlite3.connect(self.root / 'messages.sqlite') as db:
            db.executemany('INSERT INTO messages VALUES(?,?,?,?,?,?,?)', [
                (sent, 'outgoing', peer, 1000, '[2 attachments]', 'Delivered', 'mms'),
                (got, 'incoming', peer, 1001, '[MMS]', 'Read', 'mms'),
                (typed, 'incoming', peer, 1002, 'Our walk', 'Read', 'mms'),
                (sms, 'incoming', peer, 1003, '[MMS]', 'Read', 'message')])
            db.execute('CREATE TABLE IF NOT EXISTS mms_parts (message TEXT, sequence INTEGER, content_type TEXT, name TEXT, '
                       'content_id TEXT, charset INTEGER, path TEXT, size INTEGER, sha256 TEXT, PRIMARY KEY(message, sequence))')
            db.execute('CREATE TABLE IF NOT EXISTS mms_part_roles (message TEXT, sequence INTEGER, role TEXT, PRIMARY KEY(message,sequence))')
            db.executemany('INSERT INTO mms_parts VALUES(?,?,?,?,?,?,?,?,?)', [
                (sent, 0, 'image/jpeg', 'one.jpg', None, None, '/m/a/part-00.jpg', 1, 'h'),
                (sent, 1, 'image/jpeg', 'two.jpg', None, None, '/m/a/part-01.jpg', 1, 'h'),
                (got, 0, 'application/smil', None, None, None, '/m/b/part-00.smil', 1, 'h'),
                (got, 1, 'video/3gpp', 'clip.3gp', None, None, '/m/b/part-01.3gp', 1, 'h'),
                (typed, 0, 'text/plain', None, None, None, '/m/c/part-00.txt', 1, 'h'),
                (typed, 1, 'image/png', 'a.png', None, None, '/m/c/part-01.png', 1, 'h'),
                (typed, 2, 'audio/amr', None, None, None, '/m/c/part-02.amr', 1, 'h'),
                (typed, 3, 'image/png', 'b.png', None, None, '/m/c/part-03.png', 1, 'h')])
            db.executemany('INSERT INTO mms_part_roles VALUES(?,?,?)', [(sent, 0, 'attachment'), (sent, 1, 'attachment'),
                (typed, 0, 'inline'), (typed, 1, 'attachment'), (typed, 2, 'attachment'), (typed, 3, 'attachment')])
        thread = self.run_cli('thread-for', peer).strip()
        rows = [r.split('\t') for r in self.run_cli('thread-ui', thread, '--parts').splitlines()]
        self.assertEqual([r[:2] + r[5:] for r in rows], [[sent, 'outgoing', ''], [sent, 'part', ''], [sent, 'part', ''],
            [got, 'incoming', ''], [got, 'part', ''], [typed, 'incoming', 'Our walk'], [typed, 'part', ''], [typed, 'part', ''],
            [typed, 'part', ''], [sms, 'incoming', '[MMS]']])
        self.assertEqual([r[2:5] for r in rows if r[1] == 'part'], [['image/jpeg', 'one.jpg', '/m/a/part-00.jpg'],
            ['image/jpeg', 'two.jpg', '/m/a/part-01.jpg'], ['video/3gpp', 'clip.3gp', '/m/b/part-01.3gp'],
            ['image/png', 'a.png', '/m/c/part-01.png'], ['audio/amr', '', '/m/c/part-02.amr'], ['image/png', 'b.png', '/m/c/part-03.png']])
        parts = [r.split('\t')[4] for r in self.run_cli('parts-ui', typed).splitlines()]
        self.assertEqual(parts, [r[4] for r in rows if r[:2] == [typed, 'part']])     # the same as its Attachments
        plain = [r.split('\t') for r in self.run_cli('thread-ui', thread).splitlines()]
        self.assertEqual([r[5] for r in plain], ['[2 attachments]', '[MMS]', 'Our walk', '[MMS]'])   # without --parts

    def test_draft_promote_is_atomic_revalidates_revisions_and_preserves_tombstones(self):
        session = 'new~' + 'c'*32
        self.run_cli('draft-save', '--revision', '100', session, '+15550100105', 'Early')
        self.run_cli('draft-save', '--revision', '200', 'new', '+15550100109', 'Newer primary')
        before = self.draft_rows()
        self.assertEqual(
            self.run_cli('draft-promote', '--revision', '100', '--stored', session, '+15550100105', 'Early', code=4),
            'REFUSED\n',
        )
        self.assertEqual(self.draft_rows(), before)
        self.run_cli('draft-clear', '--revision', '210', 'new')
        self.assertEqual(
            self.run_cli('draft-promote', '--revision', '100', '--stored', session, '+15550100105', 'Early', code=4),
            'REFUSED\n',
        )
        self.run_cli('draft-save', '--revision', '300', session, '+15550100105', 'Updated')
        self.assertEqual(
            self.run_cli('draft-promote', '--revision', '250', session, '+15550100105', 'Stale', code=4),
            'REFUSED\n',
        )
        out = self.run_cli('draft-promote', '--revision', '300', '--stored', session, '+15550100105', 'Updated')
        self.assertEqual(out.splitlines(), ['PROMOTED', '300'])
        self.run_cli('draft-save', '--revision', '300', session, '+15550100105', 'Late retry')
        self.assertEqual(self.run_cli('draft-ui', 'new').splitlines(), ['new\t+15550100105\tUpdated\t\t\t'])


class EmptyStorePath(unittest.TestCase):
    def test_empty_store_variable_never_writes_into_the_working_directory(self):
        # An empty FLIP_SMS_STORE once became Path("") and left messages.sqlite in the repository root.
        with tempfile.TemporaryDirectory() as cwd:
            code = ("import sys; sys.path.insert(0, sys.argv[1]); import message_store\n"
                    "try: message_store.MessageStore().list()\n"
                    "except Exception: pass\n")
            env = dict(os.environ, FLIP_SMS_STORE="")
            subprocess.run(['python3', '-I', '-c', code, str(ROOT / 'build/rootfs-overlay/usr/local/lib/flip')],
                           cwd=cwd, env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(sorted(os.listdir(cwd)), [])
