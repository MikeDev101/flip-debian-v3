from pathlib import Path
import sys
import tempfile
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'build/rootfs-overlay/usr/local/lib/flip'))
from call_store import CallStore

class CallHistory(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.events=self.root/'events';self.events.touch();self.store=CallStore(self.root,boot='test-boot')
    def tearDown(self):
        self.store.close();self.temp.cleanup()
    def events_add(self,text):
        with self.events.open('a') as file:file.write(text)
        self.store.sync(self.events)
    def test_unanswered_is_one_durable_missed_call(self):
        self.events_add('100 +FLIPCALL: 4,1,1,"123"\n102 +FLIPCALL: 5,1,1,"123"\n130 +FLIPCALL: idle\n')
        self.assertEqual(len(self.store.list()),1);self.assertEqual(self.store.unread(),1)
        row=self.store.list()[0];self.assertEqual((row['peer'],row['status'],row['started'],row['ended']),('123','Missed',100,130))
        self.store.sync(self.events);self.assertEqual(len(self.store.list()),1)
        self.store.mark_seen();self.assertEqual(self.store.unread(),0)
    def test_answered_call_is_not_missed(self):
        self.events_add('100 +FLIPCALL: 4,1,1,"123"\n103 +FLIPCALL: 0,1,1,"123"\n130 +FLIPCALL: idle\n')
        row=self.store.list()[0];self.assertEqual(row['status'],'Received');self.assertEqual(row['connected'],103)
        self.assertEqual(self.store.unread(),0)
    def test_network_caller_name_line_is_recorded(self):
        self.events_add('100 +FLIPCALL: 4,1,1,"123","EXAMPLE NAME"\n130 +FLIPCALL: idle\n')
        row=self.store.list()[0];self.assertEqual((row['peer'],row['status']),('123','Missed'))
    def test_a_blocked_call_is_neither_missed_nor_told(self):
        ident='0123456789abcdef.7'
        ring=f'+FLIPCALLID: 1,{ident}\n100 +FLIPCALL: 4,1,1,""\n'
        self.events_add('100 '+ring);self.store.block(ident,self.events)
        self.events_add('101 +FLIPCALL: idle\n')
        self.assertEqual((self.store.list()[0]['status'],self.store.unread()),('Blocked',0))
        self.store.sync(self.events);self.assertEqual(self.store.list()[0]['status'],'Blocked')
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM declines').fetchone()[0],0)
        self.events_add('200 '+ring.replace('.7','.8')+'201 +FLIPCALL: idle\n')          # the caller gave up first
        self.assertEqual(self.store.unread(),1);self.store.block(ident.replace('.7','.8'),self.events)
        self.assertEqual(([r['status'] for r in self.store.list()],self.store.unread()),(['Blocked','Blocked'],0))
        self.events_add('300 '+ring.replace('.7','.9')+'301 +FLIPCALL: 0,1,1,""\n330 +FLIPCALL: idle\n')   # answered: as it was
        self.store.block(ident.replace('.7','.9'),self.events);self.assertEqual(self.store.list()[0]['status'],'Received')
    def test_partial_lines_are_not_consumed(self):
        self.events_add('100 +FLIPCALL: 4,1,1,"12')
        self.assertEqual(self.store.list(),[])
        self.events_add('3"\n130 +FLIPCALL: idle\n');self.assertEqual(len(self.store.list()),1)
    def test_new_session_reuses_channel_without_overwriting_history(self):
        self.events_add('100 +FLIPCALL: 2,0,1,"123"\n103 +FLIPCALL: 0,0,1,"123"\n130 +FLIPCALL: idle\n200 +FLIPCALL: 4,1,1,"456"\n210 +FLIPCALL: idle\n')
        self.assertEqual(len(self.store.list()),2);self.assertEqual(self.store.list()[0]['peer'],'456')
        self.assertEqual(self.store.list()[1]['status'],'Outgoing')
    def test_an_emergency_call_stays_out_of_the_log_unless_the_carrier_allows_it(self):
        """Stock CallLogManager: allow_emergency_numbers_in_call_log_bool (false by default) decides; a call beside it
        is logged as ever, and the mark belongs to its index only while that call is listed."""
        ecc = ('100 +FLIPCALLECC: 1\n100 +FLIPCALL: 2,0,1,"911"\n103 +FLIPCALLECC: 1\n103 +FLIPCALL: 0,0,1,"911"\n'
               '104 +FLIPCALLECC: 1\n104 +FLIPCALL: 0,0,1,"911"\n104 +FLIPCALL: 4,1,2,"456"\n130 +FLIPCALL: idle\n')
        self.events_add(ecc)
        self.assertEqual([row['peer'] for row in self.store.list()], ['456'])
        self.events_add('200 +FLIPCALL: 2,0,1,"789"\n210 +FLIPCALL: idle\n')    # the next call on index 1: logged
        self.assertEqual([row['peer'] for row in self.store.list()], ['789', '456'])
        allowed = CallStore(self.root/'allowed', boot='test-boot'); allowed.emergency_logged = True
        try:
            (self.root/'allowed-events').write_text(ecc); allowed.sync(self.root/'allowed-events')
            self.assertEqual(sorted(row['peer'] for row in allowed.list()), ['456', '911'])
        finally:
            allowed.close()
    def test_the_carrier_value_is_read_from_the_resolved_config(self):
        from call_store import emergency_calls_logged
        config = self.root/'carrier-config.json'
        for text, expected in (('{"allow_emergency_numbers_in_call_log_bool": true}', True),
                               ('{"allow_emergency_numbers_in_call_log_bool": false}', False), ('{}', False),
                               ('{"allow_emergency_numbers_in_call_log_bool": "true"}', False), ('not json', False)):
            config.write_text(text); self.assertEqual(emergency_calls_logged(config), expected, text)
        self.assertFalse(emergency_calls_logged(self.root/'missing.json'))
    def test_radio_restart_finishes_an_interrupted_call(self):
        self.events_add('100 +FLIPCALL: 0,0,1,"123"\n110 +FLIPRADIO: stock backend ready\n')
        self.assertEqual(self.store.list()[0]['status'],'Interrupted')

    def test_paging_preserves_order_and_reaches_history_beyond_first_page(self):
        for i in range(12):self.events_add(f'{100+i*10} +FLIPCALL: 4,1,1,"{i}"\n{105+i*10} +FLIPCALL: idle\n')
        pages=self.store.list(limit=5)+self.store.list(limit=5,offset=5)+self.store.list(limit=5,offset=10)
        self.assertEqual([r['id'] for r in pages],[r['id'] for r in self.store.list()])
        self.assertEqual(len({r['id'] for r in pages}),12)

    def test_delete_several_in_one_commit_never_a_call_in_progress(self):
        self.events_add('100 +FLIPCALL: 4,1,1,"1"\n105 +FLIPCALL: idle\n'
                        '200 +FLIPCALL: 4,1,1,"2"\n205 +FLIPCALL: idle\n'
                        '300 +FLIPCALL: 4,1,1,"3"\n')                      # still ringing
        ids = {r['peer']: r['id'] for r in self.store.list()}
        commits = []
        self.store.db.set_trace_callback(lambda sql: commits.append(sql) if sql.strip().upper() == 'COMMIT' else None)
        self.assertEqual(self.store.delete_ids([ids['1'], ids['2'], ids['1'], ids['3'], 'no-such-call']), 2)
        self.store.db.set_trace_callback(None)
        self.assertEqual(len(commits), 1)                                 # one commit for the selection
        self.assertEqual([r['peer'] for r in self.store.list()], ['3'])  # the call in progress kept

    def test_delete_one_all_and_missed_never_a_call_in_progress(self):
        self.events_add('100 +FLIPCALL: 4,1,1,"1"\n105 +FLIPCALL: idle\n'
                        '200 +FLIPCALL: 2,0,1,"2"\n203 +FLIPCALL: 0,0,1,"2"\n230 +FLIPCALL: idle\n'
                        '300 +FLIPCALL: 4,1,1,"3"\n')                      # still ringing
        first, = [r['id'] for r in self.store.list() if r['peer'] == '1']
        live, = [r['id'] for r in self.store.list() if r['peer'] == '3']
        self.assertEqual(self.store.delete(live), 0)                      # in progress: kept
        self.assertEqual(self.store.delete('no-such-call'), 0)
        self.assertEqual(self.store.delete(first), 1)
        self.store.sync(self.events)                                      # never ingested again
        self.assertEqual(sorted(r['peer'] for r in self.store.list()), ['2', '3'])
        self.events_add('310 +FLIPCALL: idle\n')                          # now the third ended as missed
        self.assertEqual(self.store.delete(missed=True), 1)
        self.assertEqual([r['peer'] for r in self.store.list()], ['2'])
        self.assertEqual(self.store.delete(), 1)
        self.assertEqual(self.store.list(), [])

