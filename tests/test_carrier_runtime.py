"""Per-SIM stock bundle selection, safe fallback and private runtime publication."""
import importlib.machinery
import json
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
runtime=importlib.machinery.SourceFileLoader('carrier_runtime',str(ROOT/'build/rootfs-overlay/usr/local/lib/flip/carrier_runtime.py')).load_module()
carrier=importlib.machinery.SourceFileLoader('runtime_carrier',str(ROOT/'build/rootfs-overlay/usr/local/sbin/flip-carrier')).load_module()


class CarrierRuntime(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db=json.loads((ROOT/'build/rootfs-overlay/usr/share/flip/carriers.json').read_text())
        cls.overrides=json.loads((ROOT/'build/rootfs-overlay/usr/share/flip/carrier-overrides.json').read_text())

    def selected(self,operator='311480',gid='BA01500000000000FFFF'):
        sim=dict(imsi=operator+'0'*(15-len(operator)),mnc_digits=len(operator)-3,gid1=gid,gid2='',spn='',iccid='')
        return sim,carrier.select(sim,self.db,self.overrides)

    def test_mvno_inherits_parent_stock_thresholds_and_mms_settings(self):
        sim,config=self.selected();settings=runtime.resolve(sim,config,self.db)
        self.assertEqual(settings['lte_rsrp_thresholds_int_array'],[-115,-105,-95,-85])
        self.assertEqual(settings['uaProfTagName'],'Profile')
        self.assertTrue(settings['mmsCloseConnection'])
        self.assertEqual(settings['lte_earfcns_rsrp_boost_int'],6)

    def test_unknown_operator_gets_stock_defaults(self):
        sim,config=self.selected('99999','');settings=runtime.resolve(sim,config,self.db)
        self.assertEqual(settings['lte_rsrp_thresholds_int_array'],[-128,-118,-108,-98])
        self.assertFalse(settings['enableMMSDeliveryReports'])

    def test_publish_is_private_and_does_not_include_subscriber_identity(self):
        sim,config=self.selected()
        with tempfile.TemporaryDirectory() as temp:
            runtime.write(sim,config,self.db,temp)
            for path in Path(temp).iterdir():
                # what the RIL's bridge reads is group-readable (radio; docs/platform/privileges.md); the stock carrier
                # values the interface reads are readable by all (flip-ui: Call settings rows, the composer's audio);
                # the rest private
                want={'signal.conf':0o640,'cb-channels':0o640,'carrier-config.json':0o644}.get(path.name,0o600)
                self.assertEqual(stat.S_IMODE(path.stat().st_mode),want,path.name)
                self.assertNotIn(sim['imsi'],path.read_text())
            text=(Path(temp)/'signal.conf').read_text()
            self.assertIn('lte_rsrp -115 -105 -95 -85',text)
            self.assertIn('lte_range 600 1199',text)

    def test_voicemail_policy_is_bound_to_the_sim_and_replaced_on_change(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/'voicemail-config.json'
            sim, config = self.selected()
            runtime.write(sim, config, self.db, temp)
            first = json.loads(path.read_text())
            self.assertEqual(first['identity'], config['sim_fingerprint'])
            self.assertEqual(first['policy']['default_vm_number_string'], '*86')
            self.assertNotIn(sim['imsi'], path.read_text())
            sim, config = self.selected('99999', '')
            runtime.write(sim, config, self.db, temp)
            second = json.loads(path.read_text())
            self.assertEqual(second['identity'], config['sim_fingerprint'])
            self.assertNotEqual(first['identity'], second['identity'])
            self.assertFalse(second['policy'].get('default_vm_number_string'))

    def test_missing_bundle_clears_previous_sim_overrides(self):
        sim,config=self.selected()
        with tempfile.TemporaryDirectory() as temp:
            runtime.write(sim,config,self.db,temp)
            with patch.object(runtime,'resolve',side_effect=FileNotFoundError):runtime.write(sim,config,self.db,temp)
            self.assertEqual(json.loads((Path(temp)/'carrier-config.json').read_text()),{})
            self.assertNotIn('-115 -105 -95 -85',(Path(temp)/'signal.conf').read_text())

    EMPTY_POLICY='flip-dial-policy 1\ntwo 0\nfac 0\nend\n'

    def test_dial_policy_is_the_two_stock_lists_as_exact_strings(self):
        policy=runtime.dial_policy({'mmi_two_digit_number_pattern_string_array':['*2','#9','0'],'feature_access_codes_string_array':['23','230']})
        self.assertEqual(policy,'flip-dial-policy 1\ntwo 3\n*2\n#9\n0\nfac 2\n23\n230\nend\n')
        # Framework defaults: an empty list, and null for the feature codes.
        self.assertEqual(runtime.dial_policy({}),self.EMPTY_POLICY)
        self.assertEqual(runtime.dial_policy({'mmi_two_digit_number_pattern_string_array':[],'feature_access_codes_string_array':None}),self.EMPTY_POLICY)
        # Entries that can never equal what stock compares them with are left out; repeats once.
        policy=runtime.dial_policy({'mmi_two_digit_number_pattern_string_array':['92','921','','9a','92','\u0669\u0662','+1'],
                                    'feature_access_codes_string_array':['2','2300','*67','45','45']})
        self.assertEqual(policy,'flip-dial-policy 1\ntwo 2\n92\n+1\nfac 1\n45\nend\n')
        # Never a partial policy.
        for bad in ({'mmi_two_digit_number_pattern_string_array':'92'},{'mmi_two_digit_number_pattern_string_array':['92',7]},
                    {'feature_access_codes_string_array':{'23':1}},
                    {'mmi_two_digit_number_pattern_string_array':['%02d'%i for i in range(33)]},
                    {'feature_access_codes_string_array':['%03d'%i for i in range(17)]}):
            with self.assertRaises(ValueError):runtime.dial_policy(bad)
        self.assertEqual(runtime.dial_policy({'mmi_two_digit_number_pattern_string_array':['%02d'%i for i in range(32)]}).count('\n'),36)

    def test_dial_policy_is_published_per_sim_and_replaced_on_a_swap(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'dial-policy'
            sim,config=self.selected('310410','')                     # AT&T: the stock two-digit list
            settings=runtime.write(sim,config,self.db,temp)
            self.assertEqual(settings['mmi_two_digit_number_pattern_string_array'][:3],['0','00','*0'])
            text=path.read_text()
            self.assertTrue(text.startswith('flip-dial-policy 1\ntwo 22\n0\n00\n*0\n') and text.endswith('#9\nfac 0\nend\n'),text)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode),0o600)
            self.assertLessEqual(len(text),256)
            sim,config=self.selected('99999','')                      # swapped to a SIM with stock defaults
            runtime.write(sim,config,self.db,temp)
            self.assertEqual(path.read_text(),self.EMPTY_POLICY)
            # The bundle cannot be resolved: stock defaults, explicitly, not the old rules.
            sim,config=self.selected('310410','');runtime.write(sim,config,self.db,temp)
            with patch.object(runtime,'resolve',side_effect=FileNotFoundError):runtime.write(sim,config,self.db,temp)
            self.assertEqual(path.read_text(),self.EMPTY_POLICY)

    def test_an_unpublishable_dial_policy_is_removed_and_blocks_nothing(self):
        sim,config=self.selected('310410','')
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'dial-policy'
            runtime.write(sim,config,self.db,temp);self.assertTrue(path.exists())
            with patch.object(runtime,'resolve',return_value={'mmi_two_digit_number_pattern_string_array':'not a list'}):
                settings=runtime.write(sim,config,self.db,temp)             # does not raise
            self.assertFalse(path.exists())                                  # the reader will say "not known"
            self.assertTrue((Path(temp)/'signal.conf').exists())
            self.assertEqual(settings,{'mmi_two_digit_number_pattern_string_array':'not a list'})
            runtime.write(sim,config,self.db,temp);self.assertTrue(path.exists())
            real=runtime.atomic
            def failing(target,text,*mode):
                if target.name=='dial-policy':raise OSError('no space')
                real(target,text,*mode)
            with patch.object(runtime,'atomic',side_effect=failing):runtime.write(sim,config,self.db,temp)
            self.assertFalse(path.exists())
            self.assertFalse([p.name for p in Path(temp).iterdir() if p.name.startswith('.dial-policy')])

    def test_optional_module_failure_cannot_block_service_or_keep_old_settings(self):
        sim,config=self.selected()
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);(root/'signal.conf').write_text('lte_rsrp -115 -105 -95 -85\n')
            (root/'carrier-config.json').write_text('{"old":true}\n')
            (root/'dial-policy').write_text('flip-dial-policy 1\ntwo 1\n92\nfac 0\nend\n')
            with patch.dict(carrier.os.environ,FLIP_CARRIER_RUN_DIR=temp),patch.object(runtime,'write',side_effect=RuntimeError):
                carrier.runtime_settings(sim,config,self.db)
            self.assertEqual((root/'signal.conf').read_text(),'\n')
            self.assertEqual(json.loads((root/'carrier-config.json').read_text()),{})
            self.assertFalse((root/'dial-policy').exists())
