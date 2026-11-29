"""Check the stock16-string ABI and carrier metadata before network access."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import subprocess
import json
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "build/rootfs-overlay/usr/local/lib/flip"))
from data_connection import profile_arguments
import data_connection as data


class NativeDataProfile(unittest.TestCase):
    def test_mms_retains_cbs_profile_and_modem_cognitive_flag(self):
        values = profile_arguments(dict(apn="VZWAPP", protocol="IPV4V6",
                                        profile_id="4", modem_cognitive="true",type="cbs,mms"), "mms")
        self.assertEqual(len(values), 16)
        self.assertEqual(values[:3], ["16", "4", "VZWAPP"])
        self.assertEqual(values[8], "130")
        self.assertEqual(values[10], "1")
        self.assertEqual(values[14], "0")  # data roaming off unless explicitly enabled
        self.assertEqual(values[15], "1")

    def test_nonpersistent_setup_does_not_select_stored_modem_profile(self):
        # Stock DcTracker.setupData starts at -1 and only reads profile_id for
        # persistent APNs. Bulk SET_DATA_PROFILE has a different ID rule.
        for stored in (None,'0','3'):
            p=dict(apn='fixture.invalid',type='default,supl',modem_cognitive='false')
            if stored is not None:p['profile_id']=stored
            values=profile_arguments(p,'default')
            self.assertEqual(values[1],'-1')
            self.assertEqual(values[8],'21')
            self.assertEqual(values[10],'0')

    def test_persistent_setup_uses_mtk_role_id_only_for_zero_profile(self):
        for role,expected in (('default','0'),('mms','1001')):
            values=profile_arguments(dict(apn='fixture.invalid',profile_id='0',modem_cognitive='true'),role)
            self.assertEqual(values[1],expected);self.assertEqual(values[10],'1')
        self.assertEqual(profile_arguments(dict(apn='fixture.invalid',profile_id='4',modem_cognitive='1'),'mms')[1],'4')

    def test_unknown_authentication_uses_stock_username_rule(self):
        for user,expected in (('','0'),('test-user','3')):
            self.assertEqual(profile_arguments(dict(apn='fixture.invalid',authtype='-1',user=user),'default')[5],expected)

    def test_shared_profile_fields_reject_invalid_roaming_and_controls(self):
        for fields in (dict(roaming_protocol='PPP'),dict(password='a\tb'),dict(user='a\x7fb'),dict(apn='é'*128)):
            with self.subTest(fields=fields),self.assertRaises(ValueError):
                data.profile_fields(dict(apn='fixture.invalid',**fields) if 'apn' not in fields else fields)
        self.assertEqual(data.profile_fields(dict(apn='',protocol='IP',roaming_protocol='IPV6')),['','IP','IPV6','0','',''])

    def test_native_data_settings_failure_does_not_fall_back(self):
        with patch.object(data,'request',side_effect=[[{'version':1}],RuntimeError('rejected')]) as request:
            with self.assertRaises(RuntimeError):data.sync_data_settings()
        self.assertEqual([c.args[0] for c in request.call_args_list],['AT+FLIPDATASETTINGS=?','AT+FLIPDATASETTINGS=1,0,0'])
        with patch.object(data,'request',side_effect=[RuntimeError('unsupported'),None,None,None]) as request:
            data.sync_data_settings()
        self.assertEqual([c.args[0] for c in request.call_args_list],['AT+FLIPDATASETTINGS=?','AT+EDALLOW=2,1','AT+ECNCFG=1,0,,0','AT+EDALLOW=1'])

    def context(self):
        return dict(status=0, active=2, interface="ccmni10", cid=1210, mtu=1428,
                    addresses="10.9.8.7 2001:db8::123/64", gateways="10.9.8.7 ::",
                    dns="192.0.2.53 2001:db8::53 0.0.0.0 ::")

    def test_raw_ip_self_gateway_and_mms_context_contract(self):
        calls = []
        with patch.object(data.socket, "if_nametoindex", return_value=12), \
             patch.object(data, "cellular_ipv6", create=True), \
             patch.object(data, "run_ip", side_effect=lambda *a, **kw: calls.append(a)), \
             patch.object(data.Path, "exists", return_value=False):
            result = data.configure(self.context())
        routes = [a for a in calls if "route" in a and "replace" in a]
        self.assertEqual(len(routes), 2)
        self.assertTrue(all("via" not in r for r in routes))
        self.assertTrue(all("30012" in r for r in routes))
        self.assertEqual(result["families"], ["ipv4", "ipv6"])
        self.assertEqual(result["dns"], ["192.0.2.53", "2001:db8::53"])
        self.assertEqual(result["addresses"], ["10.9.8.7/32", "2001:db8::123/64"])
        rules = [a for a in calls if "rule" in a and "add" in a]
        self.assertTrue(all("oif" in r and "ccmni10" in r for r in rules))

    def test_route_failure_removes_owned_rules_for_both_families(self):
        calls = []
        def ip(*args, **kwargs):
            calls.append(args)
            if "replace" in args and "route" in args:
                raise subprocess.CalledProcessError(2, ["ip", *args])
        with patch.object(data.socket, "if_nametoindex", return_value=12), \
             patch.object(data, "cellular_ipv6", create=True), \
             patch.object(data, "run_ip", side_effect=ip), \
             patch.object(data.Path, "exists", return_value=False), \
             self.assertRaises(subprocess.CalledProcessError):
            data.configure(self.context())
        self.assertEqual(len([a for a in calls if "flush" in a]), 2)
        self.assertTrue(all(30012 in a for a in calls if "flush" in a))

    def test_profile_control_characters_cannot_change_argument_positions(self):
        for value in ("bad\nAPN", "bad\0APN", "x" * 256):
            with self.subTest(value=value[:10]), self.assertRaises(ValueError):
                profile_arguments(dict(apn=value), "mms")

    def test_release_does_not_lower_vendor_owned_interface(self):
        # The native IMS stack owns IPv6 state on ccmni0 even while the AP data
        # list is empty. Releasing an MMS CID must not lower that whole link.
        for shared in (False,True):
            with self.subTest(shared=shared),tempfile.TemporaryDirectory() as directory:
                root=Path(directory);lease=dict(owner='123:44',cid=1200,interface='ccmni0',
                    families=['ipv4'],priority=20001,table=30001)
                state=root/'flip-data-mms.json';state.write_text(json.dumps(lease))
                other=root/'flip-data-default.json'
                if shared:other.write_text(json.dumps(lease))
                commands=[];real_open=open
                with patch.object(data,'Path',side_effect=lambda p:root/Path(p).name), \
                     patch('builtins.open',side_effect=lambda p,*a,**kw:real_open(root/Path(p).name,*a,**kw)), \
                     patch.object(data,'identity',return_value='123:44'), \
                     patch.object(data,'request') as request, \
                     patch.object(data,'run_ip',side_effect=lambda *a,**kw:commands.append(a)):
                    data.down('mms')
                self.assertFalse(state.exists())
                self.assertFalse(any('link' in cmd for cmd in commands))
                if shared:
                    request.assert_not_called();self.assertFalse(commands);self.assertTrue(other.exists())
                else:
                    request.assert_called_once_with('AT+FLIPDATAOFF=1200')
                    self.assertIn(('-4','route','flush','table',30001),commands)


class TetheringContextAndDrops(unittest.TestCase):
    """The hotspot's "dun" context and what happens to every state file when the modem's context list changes."""
    OWNER = "123:44"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name); self.commands = []; self.requests = []; self.listing = []
        real_open = open
        for patcher in (patch.object(data, 'Path', side_effect=lambda p: self.root / Path(p).name),
                        patch('builtins.open', side_effect=lambda p, *a, **kw: real_open(self.root / Path(p).name, *a, **kw)),
                        patch.object(data, 'identity', side_effect=lambda: self.OWNER),
                        patch.object(data, 'request', side_effect=self.answer),
                        patch.object(data, 'run_ip', side_effect=self.ip),
                        patch.object(data.socket, 'if_nametoindex', return_value=12),
                        patch.object(data, 'cellular_ipv6', create=True)):
            patcher.start(); self.addCleanup(patcher.stop)

    routes = ''                                     # what `ip route show default` lists

    def ip(self, *a, **kw):
        self.commands.append(a)
        return subprocess.CompletedProcess(a, 0, self.routes if 'show' in a else '', '')

    def answer(self, command, timeout=150):
        self.requests.append(command)
        return self.listing if command == 'AT+FLIPDATALIST' else None

    def lease(self, role, cid=1210, owner=OWNER, **values):
        value = dict(dict(interface='ccmni0', table=30012, priority=20012, families=['ipv4'], addresses=['10.9.8.7/32'],
                          dns=['192.0.2.53'], cid=cid, owner=owner, role=role,
                          **({'main_metric': data.MAIN_METRIC} if role == 'default' else {})), **values)
        (self.root / f'flip-data-{role}.json').write_text(json.dumps(value))
        return value

    def context(self, cid=1210, **values):
        return dict(dict(status=0, active=2, interface='ccmni0', cid=cid, addresses='10.9.8.7', gateways='', dns='192.0.2.53'), **values)

    def test_persistent_tethering_profile_uses_the_stock_tethered_id(self):
        values = profile_arguments(dict(apn='fixture.invalid', profile_id='0', modem_cognitive='true', type='dun'), 'dun')
        self.assertEqual((values[1], values[8]), ('1', '8'))       # DATA_PROFILE_TETHERED, ApnSetting TYPE_DUN

    def test_only_the_tethering_context_takes_a_profile_from_its_caller(self):
        for role, profile in (('dun', None), ('default', {'apn': 'x'}), ('mms', {'apn': 'x'}), ('ims', None)):
            with self.subTest(role=role), self.assertRaises(ValueError):
                data.up(role, profile)
        self.assertEqual(self.requests, [])

    def test_releasing_a_context_another_role_shares_keeps_it(self):
        self.lease('default'); self.lease('dun')
        data.down('dun')
        self.assertFalse((self.root / 'flip-data-dun.json').exists())
        self.assertEqual(self.requests, []); self.assertEqual(self.commands, [])
        data.down('default')
        self.assertEqual(self.requests, ['AT+FLIPDATAOFF=1210'])

    def test_the_internet_role_leaves_a_shared_context_without_its_route_and_servers(self):
        # reference counting: the tethering role still uses the context, so only the internet role's part goes
        self.lease('default'); self.lease('dun')
        with patch.object(data, 'withdraw_dns') as withdraw:
            data.down('default')
        self.assertEqual(self.requests, [])
        self.assertEqual(self.commands, [('-4', 'route', 'del', 'default', 'dev', 'ccmni0', 'metric', data.MAIN_METRIC),
                                         ('-6', 'route', 'del', 'default', 'dev', 'ccmni0', 'metric', data.MAIN_METRIC)])
        withdraw.assert_called_once_with()
        self.assertTrue((self.root / 'flip-data-dun.json').exists())

    def test_nothing_published_nothing_asked(self):
        self.assertEqual(data.reconcile(), []); self.assertEqual(self.requests, [])

    def test_a_context_the_modem_dropped_loses_its_file_and_routes(self):
        self.lease('default'); self.lease('dun', cid=1211, interface='ccmni1', table=30013, priority=20013)
        self.listing = [self.context()]                            # 1211 is gone
        self.assertEqual(data.reconcile(), ['dun'])
        self.assertFalse((self.root / 'flip-data-dun.json').exists())
        self.assertTrue((self.root / 'flip-data-default.json').exists())
        self.assertIn(('-4', 'route', 'flush', 'table', 30013), self.commands)
        self.assertNotIn(('-4', 'route', 'flush', 'table', 30012), self.commands)

    def test_a_shared_context_that_dropped_is_cleared_once_for_both_roles(self):
        self.lease('default'); self.lease('dun')
        self.listing = [self.context(cid=1300)]
        self.assertEqual(sorted(data.reconcile()), ['default', 'dun'])
        self.assertEqual([c for c in self.commands if 'flush' in c], [('-4', 'route', 'flush', 'table', 30012),
                                                                      ('-6', 'route', 'flush', 'table', 30012)])

    def test_an_unchanged_context_is_not_rewritten(self):
        state = self.root / 'flip-data-default.json'
        self.lease('default'); self.listing = [self.context()]
        before = (state.stat().st_ino, state.read_text())
        self.assertEqual(data.reconcile(), [])
        self.assertEqual((state.stat().st_ino, state.read_text()), before)

    def test_new_addresses_are_configured_and_published(self):
        self.lease('default'); self.listing = [self.context(addresses='10.9.8.99', dns='192.0.2.54')]
        self.assertEqual(data.reconcile(), ['default'])
        published = json.loads((self.root / 'flip-data-default.json').read_text())
        self.assertEqual((published['addresses'], published['dns'], published['owner']), (['10.9.8.99/32'], ['192.0.2.54'], self.OWNER))
        self.assertIn(('-4', 'addr', 'replace', '10.9.8.99/32', 'dev', 'ccmni0'), self.commands)

    def test_inactive_and_failed_entries_count_as_dropped(self):
        for entry in (self.context(active=0), self.context(status=33)):
            with self.subTest(entry=entry):
                self.lease('default'); self.listing = [entry]
                self.assertEqual(data.reconcile(), ['default'])
                self.assertFalse((self.root / 'flip-data-default.json').exists())

    def test_a_live_context_without_an_address_keeps_only_its_identity(self):
        self.lease('dun', cid=1211); self.listing = [self.context(cid=1211, addresses='0.0.0.0')]
        self.assertEqual(data.reconcile(), ['dun'])
        kept = json.loads((self.root / 'flip-data-dun.json').read_text())
        self.assertEqual(kept, dict(cid=1211, owner=self.OWNER, role='dun'))   # readers: no upstream; down can release it
        data.down('dun')
        self.assertEqual(self.requests[-1], 'AT+FLIPDATAOFF=1211')

    def test_unreadable_files_are_removed(self):
        for text in ('[]', '{', ''):
            with self.subTest(text=text):
                (self.root / 'flip-data-mms.json').write_text(text)
                self.assertEqual(data.reconcile(), ['mms'])
                self.assertFalse((self.root / 'flip-data-mms.json').exists())

    def test_a_file_of_an_earlier_radio_adapter_is_removed_without_touching_routes(self):
        self.lease('mms', owner='99:1'); self.listing = [self.context()]
        self.assertEqual(data.reconcile(), ['mms'])
        self.assertFalse((self.root / 'flip-data-mms.json').exists()); self.assertEqual(self.commands, [])


if __name__ == "__main__":
    unittest.main()
