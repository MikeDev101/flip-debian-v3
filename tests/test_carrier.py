import importlib.machinery
import json
import pathlib
import unittest
from unittest.mock import patch, call
import contextlib
import io
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
carrier = importlib.machinery.SourceFileLoader(
    "flipcarrier", str(ROOT / "build/rootfs-overlay/usr/local/sbin/flip-carrier")
).load_module()


class CarrierSelection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = json.loads((ROOT / "build/rootfs-overlay/usr/share/flip/carriers.json").read_text())
        cls.overrides = json.loads((ROOT / "build/rootfs-overlay/usr/share/flip/carrier-overrides.json").read_text())
        cls.atomic = importlib.machinery.SourceFileLoader(
            'flip_atomic',str(ROOT/'tools/platform/atomic-file/flip_atomic.py')).load_module()

    def sim(self, gid=""):
        return dict(imsi="311480000000000", mnc_digits=3, gid1=gid, gid2="", spn="", iccid="")

    def test_pack_failure_or_busy_never_reaches_apn_apply(self):
        import carrier_pack
        for error,code in ((carrier_pack.Pending('busy'),75),(RuntimeError('failure'),78),(OSError(5,'unconfirmed publication'),78)):
            with self.subTest(code=code), patch('sys.argv',['flip-carrier','auto']), \
                 patch.object(carrier,'pack_coordinator') as coordinator, \
                 patch('builtins.open',unittest.mock.mock_open(read_data='{}')), \
                 patch.object(carrier.os.path,'exists',return_value=False), \
                 patch.object(carrier,'read_sim',return_value=self.sim()), \
                 patch.object(carrier,'select',return_value={}), \
                 patch.object(carrier,'apply') as apply,contextlib.redirect_stderr(io.StringIO()):
                coordinator.return_value.prepare.side_effect=error
                with self.assertRaises(SystemExit) as result:carrier.main()
                self.assertEqual(result.exception.code,code);apply.assert_not_called()

    def test_us_mobile_uses_its_case_sensitive_profiles(self):
        result = carrier.select(self.sim("BA01500000000000FFFF"), self.db, self.overrides)
        self.assertEqual(result["carrier_id"], 2641)
        # The override names the database's internet APN in lower case; the database (stock product
        # apns-conf.xml, gid BA01500000000000) spells it VZWINTERNET, and stock sends those bytes.
        self.assertEqual(result["profiles"]["default"]["apn"], "VZWINTERNET")
        self.assertEqual(result["profiles"]["ims"]["apn"], "VZWIMS")
        self.assertEqual(result["profiles"]["mms"]["mmsc"], "http://mms.vtext.com/servlets/mms")
        self.assertNotIn(self.sim()["imsi"], json.dumps(result))

    # Stock MtkDcTracker for this SIM: the database row VZWINTERNET (default,supl, IPV4V6), nonpersistent, so
    # DcTracker.setupData profile -1; librilfusion setupDataCall v15 order (flip-rild.c setup_data). The roaming
    # protocol is the override's (stock row: IP), the one value the override still changes here.
    STOCK_DEFAULT_SETUP = ["16", "-1", "VZWINTERNET", "", "", "0", "IPV4V6", "IPV4V6", "21", "0", "0", "0",
                           "", "", "0", "1"]

    def test_us_mobile_internet_request_is_stocks_byte_for_byte(self):
        import data_connection
        result = carrier.select(self.sim("BA01500000000000FFFF"), self.db, self.overrides)
        self.assertEqual(data_connection.profile_arguments(result["profiles"]["default"], "default"),
                         self.STOCK_DEFAULT_SETUP)
        commands = carrier.apn_table_commands(result)
        self.assertIn('AT+EAPNSET="VZWINTERNET",1,"",""', commands)
        self.assertTrue(any(c.startswith('AT+EAPNSET="VZWINTERNET",2,"type=default,supl;protocol=IPV4V6;')
                            for c in commands))
        self.assertFalse(any("vzwinternet" in c for c in commands))      # the spelling the network refused (#33)
        # MMS and IMS, which work on the handset, are unchanged
        self.assertEqual(data_connection.profile_arguments(result["profiles"]["mms"], "mms")[:3], ["16", "4", "VZWAPP"])
        self.assertEqual(result["profiles"]["ims"]["apn"], "VZWIMS")

    def test_an_override_keeps_the_database_spelling_of_an_apn_it_names(self):
        rows = [dict(mcc="311", mnc="480", apn="Net.Example", type="default,supl", protocol="IP"),
                dict(mcc="311", mnc="480", apn="MMS.Example", type="mms", protocol="IP")]
        db = {**self.db, "apns": rows}
        overrides = {"2641": {"apns": [dict(apn="net.example", type="default", protocol="IPV4V6"),
                                       dict(apn="other.example", type="mms", protocol="IPV4V6")]}}
        result = carrier.select(self.sim("BA01500000000000"), db, overrides)
        self.assertEqual(result["profiles"]["default"]["apn"], "Net.Example")      # database bytes
        self.assertEqual(result["profiles"]["default"]["protocol"], "IPV4V6")      # the override's other values
        self.assertEqual(result["profiles"]["mms"]["apn"], "other.example")        # no database row: its own

    def test_tracfone_does_not_select_us_mobile(self):
        result = carrier.select(self.sim("BA01270000000000"), self.db, self.overrides)
        self.assertEqual(result["carrier_id"], 10008)

    def test_mvno_override_preserves_native_mms_profile_identity(self):
        result = carrier.select(self.sim("BA01500000000000FFFF"), self.db, self.overrides)
        self.assertEqual(result["profiles"]["mms"]["profile_id"], "4")
        self.assertEqual(result["profiles"]["mms"]["modem_cognitive"], "true")
        self.assertEqual(result["profiles"]["default"].get("profile_id", "0"), "0")

    def test_mvno_override_preserves_required_modem_administration_apn(self):
        result = carrier.select(self.sim("BA01500000000000FFFF"), self.db, self.overrides)
        administration = [p for p in result["modem_apns"] if "fota" in carrier.types_of(p)]
        self.assertTrue(any(p["apn"] == "VZWADMIN" for p in administration))
        commands = carrier.apn_table_commands(result)
        self.assertIn('AT+EAPNSET="VZWADMIN",1,"",""', commands)
        self.assertTrue(any(c.startswith('AT+EAPNSET="VZWADMIN",2,') and "type=fota;" in c
                            for c in commands))
        self.assertEqual(commands[0], "AT+EAPNLOCK=1")
        self.assertEqual(commands[-1], "AT+EAPNLOCK=0")

    def test_nonmatching_mvno_auxiliary_apn_is_not_synced(self):
        other = dict(carrier="Other MVNO", mcc="311", mnc="480", apn="other-private-admin",
                     type="fota", mvno_type="gid", mvno_match_data="DEAD")
        db = {**self.db, "apns": self.db["apns"] + [other]}
        result = carrier.select(self.sim("BA01500000000000FFFF"), db, self.overrides)
        self.assertNotIn("other-private-admin", "\n".join(carrier.apn_table_commands(result)))

    def test_unspecified_bearers_use_stock_all_bearers_mask(self):
        # Android's zero means unspecified. The stock RIL translates it before
        # sending EAPNSET; literal zero leaves no eligible radio bearers.
        profile = dict(apn="unrestricted", type="default", bearer_bitmask="0")
        commands = carrier.apn_table_commands({"profiles": {"default": profile}})
        parameters = [c for c in commands if ",2," in c]
        self.assertTrue(parameters)
        self.assertTrue(all("bearer_bitmask=2147352575;" in c for c in parameters))

    def typed_rows(self,config):
        lines=carrier.native_profile_table(config).decode().splitlines()
        count=int(lines.pop(0));self.assertEqual(len(lines),18*count)
        return [lines[i:i+18] for i in range(0,len(lines),18)]

    def test_native_profiles_preserve_stock_fields_without_class_substitution(self):
        p=dict(apn='example.invalid',type='default,supl',profile_id='0',**{'class':'3'},
               protocol='IPV4V6',roaming_protocol='IP',user='test',password='private-test',
               authtype='-1',max_conns_time='31',max_conns='7',wait_time='9',mtu='1428',bearer_bitmask='8192')
        rows=self.typed_rows({'profiles':{'default':p},'modem_apns':[p]})
        self.assertEqual(rows,[['0','example.invalid','IPV4V6','IP','3','test','private-test',
                               '1','31','7','9','1','21','16384','1428','','','0']])

    def test_native_profile_types_and_network_bearer_precedence(self):
        for types,mask in [('ims,ia',320),('mms,cbs',130),('emergency',512),('mcx,xcap',3072)]:
            p=dict(apn='fixture.invalid',type=types,bearer_bitmask='1',network_type_bitmask='4096')
            row=self.typed_rows({'profiles':{'default':p}})[0]
            self.assertEqual((row[12],row[13],row[7]),(str(mask),'16384','1'))
        p=dict(apn='',type='default,ia,supl')
        self.assertEqual(self.typed_rows({'profiles':{'default':p}})[0][1],'')
        p.update(apn='cdma',bearer_bitmask='8')
        self.assertEqual(self.typed_rows({'profiles':{'default':p}})[0][7:8],['2'])
        self.assertEqual(self.typed_rows({'profiles':{'default':p}})[0][13],'48')

    def test_typed_profile_sync_does_not_fall_back_after_failure(self):
        config={'profiles':{'default':dict(apn='fixture.invalid',type='default')}}
        flip_atomic=self.atomic
        lock=patch('carrier_pack._lock',side_effect=lambda path:contextlib.nullcontext())
        guard=lock.start();self.addCleanup(lock.stop)
        cleanup=patch.object(carrier.Path,'unlink',autospec=True)
        unlink=cleanup.start();self.addCleanup(cleanup.stop)
        caps=['+FLIPPROFILES: 1\nOK\n','+FLIPIA: 1\nOK\n']
        for replies in (['OK\n','OK\n'],['ERROR RIL 2\n'],['OK\n','ERROR RIL 2\n']):
            with self.subTest(replies=replies),patch.object(carrier,'at',side_effect=caps+replies) as modem, \
                 patch.object(flip_atomic,'write_bytes') as writer:
                if replies==['OK\n','OK\n']:self.assertTrue(carrier.sync_native_profiles(config))
                else:
                    with self.assertRaises(RuntimeError):carrier.sync_native_profiles(config)
                # read by the RIL's bridge as stock's radio user: group radio, 0640 (docs/platform/privileges.md)
                self.assertEqual(writer.call_args_list,[call('/run/flip-data-profiles.args',carrier.native_profile_table(config),0o640,owner=(0,1001)),
                                                       call('/run/flip-initial-attach.args',b'fixture.invalid\nIP\nIP\n0\n\n\n',0o640,owner=(0,1001))])
                self.assertEqual([x.args[0] for x in modem.call_args_list],['AT+FLIPPROFILES=?','AT+FLIPIA=?','AT+FLIPPROFILES']+(['AT+FLIPIA'] if len(replies)==2 else []))
        with patch.object(carrier,'at',return_value='ERROR unsupported\n') as modem,patch.object(flip_atomic,'write_bytes') as writer:
            self.assertFalse(carrier.sync_native_profiles(config));writer.assert_not_called();self.assertEqual(modem.call_count,1)
        with patch.object(carrier,'at',side_effect=caps) as modem,patch.object(flip_atomic,'write_bytes',side_effect=OSError(5,'write failed')):
            with self.assertRaises(OSError):carrier.sync_native_profiles(config)
            self.assertEqual(modem.call_count,2)
        with patch.object(carrier,'at',side_effect=caps) as modem,patch.object(flip_atomic,'write_bytes',side_effect=[None,OSError(5,'IA write failed')]) as writer:
            with self.assertRaises(OSError):carrier.sync_native_profiles(config)
            self.assertEqual(modem.call_count,2);self.assertEqual(writer.call_count,2)
        # An older adapter with128 but no111 is rejected BEFORE either update.
        with patch.object(carrier,'at',side_effect=[caps[0],'ERROR unsupported\n']) as modem,patch.object(flip_atomic,'write_bytes') as writer:
            self.assertFalse(carrier.sync_native_profiles(config));writer.assert_not_called()
            self.assertEqual(modem.call_count,2)
        self.assertEqual(guard.call_count,5)
        self.assertTrue(all(call.args==('/run/lock/flip-data.lock',) for call in guard.call_args_list))
        self.assertEqual(unlink.call_args_list,[call(pathlib.Path('/run/flip-data-profiles.args'),missing_ok=True),
                                               call(pathlib.Path('/run/flip-initial-attach.args'),missing_ok=True)]*5)

    def test_payload_cleanup_attempts_both_files_and_reports_failure(self):
        config={'profiles':{'default':dict(apn='fixture.invalid',type='default')}}
        caps=['+FLIPPROFILES: 1\nOK\n','+FLIPIA: 1\nOK\n']
        with patch.object(carrier,'at',side_effect=caps+['OK\n','OK\n']) as modem, \
             patch.object(self.atomic,'write_bytes'), \
             patch('carrier_pack._lock',side_effect=lambda path:contextlib.nullcontext()), \
             patch.object(carrier.Path,'unlink',autospec=True,side_effect=[OSError(5,'cleanup failed'),None]) as unlink:
            with self.assertRaises(OSError):carrier.sync_native_profiles(config)
            self.assertEqual(modem.call_count,4);self.assertEqual(unlink.call_count,2)

    def test_private_payloads_are_removed_after_success_or_either_ril_failure(self):
        config={'profiles':{'default':dict(apn='fixture.invalid',type='default',password='fixture-private')}}
        caps=['+FLIPPROFILES: 1\nOK\n','+FLIPIA: 1\nOK\n']
        for replies in (['OK\n','OK\n'],['ERROR RIL 2\n'],['OK\n','ERROR RIL 2\n']):
            with self.subTest(replies=replies),tempfile.TemporaryDirectory() as directory:
                root=pathlib.Path(directory)
                def publish(path,data,mode,owner=None):
                    # Durable publication has its own native fault suite. Here
                    # real private files prove the lifetime across RIL failures.
                    target=root/pathlib.Path(path).name
                    target.write_bytes(data);target.chmod(mode)
                with patch.object(carrier,'at',side_effect=caps+replies), \
                     patch('carrier_pack._lock',side_effect=lambda path:contextlib.nullcontext()), \
                     patch.object(carrier,'Path',side_effect=lambda path:root/pathlib.Path(path).name), \
                     patch.object(self.atomic,'write_bytes',side_effect=publish):
                    if replies==['OK\n','OK\n']:self.assertTrue(carrier.sync_native_profiles(config))
                    else:
                        with self.assertRaises(RuntimeError):carrier.sync_native_profiles(config)
                self.assertFalse((root/'flip-data-profiles.args').exists())
                self.assertFalse((root/'flip-initial-attach.args').exists())

    def test_typed_handoff_never_mixes_raw_context_or_attach_commands(self):
        config={'profiles':{'default':dict(apn='fixture.invalid',type='default')}}
        with patch.dict(carrier.os.environ,{'FLIP_CARRIER_TYPED_PROFILES':'1','FLIP_CARRIER_APN_TABLE':'1'}):
            for error in (None,RuntimeError('native failed')):
                with self.subTest(error=error),patch.object(carrier,'sync_native_profiles',return_value=True,side_effect=error),patch.object(carrier,'at') as modem:
                    if error:
                        with self.assertRaises(RuntimeError):carrier.apply(config)
                    else:carrier.apply(config)
                    modem.assert_not_called()

    def test_bad_initial_attach_stops_before_profile_publication(self):
        flip_atomic=self.atomic
        config={'profiles':{'default':dict(apn='fixture.invalid',type='default'),
                            'ims':dict(apn='ims.invalid',type='ims,ia',roaming_protocol='PPP')}}
        with patch.object(carrier,'at',side_effect=['+FLIPPROFILES: 1\nOK\n','+FLIPIA: 1\nOK\n']) as modem,patch.object(flip_atomic,'write_bytes') as writer:
            with self.assertRaises(ValueError):carrier.sync_native_profiles(config)
            writer.assert_not_called();self.assertEqual(modem.call_count,2)

    def test_raw_and_typed_authentication_share_stock_username_rule(self):
        p=dict(apn='fixture.invalid',type='default,ia',authtype='-1',user='fixture-user')
        config={'profiles':{'default':p}}
        row=self.typed_rows(config)[0]
        self.assertEqual(row[4],'3')
        self.assertTrue(any('authtype=3;' in command for command in carrier.apn_table_commands(config)))
        with patch.object(carrier,'at',return_value='OK\n') as modem:
            carrier.apply(config)
        self.assertIn('"IP","IP",3,"fixture-user",""',modem.call_args_list[-1].args[0])

    def test_every_database_network_serializes_with_synthetic_identity(self):
        from data_connection import profile_fields
        networks={(p['mcc'],p['mnc']) for p in self.db['apns'] if p.get('mcc') and p.get('mnc')}
        for mcc,mnc in networks:
            with self.subTest(network=mcc+mnc):
                sim=dict(imsi=(mcc+mnc).ljust(15,'0'),mnc_digits=len(mnc),gid1='',gid2='',spn='',iccid='')
                config=carrier.select(sim,self.db,self.overrides)
                rows=self.typed_rows(config)
                self.assertTrue(rows);self.assertLessEqual(len(rows),1024)
                self.assertEqual(len(profile_fields(carrier.ia_profile(config))),6)

    def test_typed_profiles_do_not_activate_without_explicit_opt_in(self):
        config={'profiles':{'default':dict(apn='fixture.invalid',type='default')}}
        with patch.dict(carrier.os.environ,{'FLIP_CARRIER_TYPED_PROFILES':'0'}), \
             patch.object(carrier,'sync_native_profiles',side_effect=AssertionError('unaccepted path activated')), \
             patch.object(carrier,'at',return_value='OK\n') as modem:
            carrier.apply(config)
        self.assertTrue(any(call.args[0]=='AT+EAPNSET' for call in modem.call_args_list))

    def test_explicit_bearer_restriction_is_preserved(self):
        profile = dict(apn="restricted", type="default", bearer_bitmask="8192")
        result = {"profiles": {"default": profile}}
        commands = "\n".join(carrier.apn_table_commands(result))
        self.assertIn("bearer_bitmask=8192;", commands)
        self.assertIn('AT+EAPNSET="ims",2,"type=ims;', commands)
        self.assertIn("bearer_bitmask=2147352575;", commands)

    def test_stock_technology_list_bearers_are_normalized(self):
        profile = dict(apn="restricted", type="default", bearer_bitmask="13|14|20")
        commands = "\n".join(carrier.apn_table_commands({"profiles": {"default": profile}}))
        self.assertIn("bearer_bitmask=536576;", commands)

    def test_unknown_gid_falls_back_to_network_operator(self):
        result = carrier.select(self.sim("AA"), self.db, self.overrides)
        self.assertEqual(result["carrier_id"], 1839)

    def test_carrier_id_only_apn_records_are_supported(self):
        db = {**self.db, "apns": [{"carrier_id": "2641", "apn": "mvno", "type": "default"}]}
        result = carrier.select(self.sim("BA01500000000000"), db, {})
        self.assertEqual(result["profiles"]["default"]["apn"], "mvno")

    def test_unknown_rules_do_not_match_by_accident(self):
        self.assertEqual(carrier.rule_score({"unknown_constraint": ["yes"]}, self.sim(), "311480"), -1)

    def test_spn_matching_is_case_insensitive(self):
        sim = {**self.sim(), "spn": "Example"}
        self.assertGreater(carrier.rule_score({"spn": ["example"]}, sim, "311480"), 0)

    def test_modem_values_cannot_inject_commands(self):
        with self.assertRaises(ValueError):
            carrier.quoted('apn"\rATD123;')

    def test_radio_power_follows_apn_setup_and_can_be_deferred_for_ims(self):
        # Exercise the real main/apply path without touching the host's /etc.
        config = carrier.select(self.sim("BA01500000000000"), self.db, self.overrides)
        for defer in (False, True):
            commands = []
            def modem(command):
                commands.append(command)
                return "OK\n"
            with tempfile.TemporaryDirectory() as directory:
                database = pathlib.Path(directory) / "db.json"
                database.write_text("{}")
                real_os_open = carrier.os.open
                real_replace = carrier.os.replace
                def remap(path):
                    return str(pathlib.Path(directory) / pathlib.Path(path).name)
                with patch.object(carrier, "DATA", str(database)), \
                     patch.object(carrier, "OVERRIDES", str(database)), \
                     patch.object(carrier, "read_sim", return_value=self.sim()), \
                     patch.object(carrier, "pack_coordinator"), \
                     patch.object(carrier, "prepare_pack"), \
                     patch.object(carrier, "select", return_value=config), \
                     patch.object(carrier, "at", side_effect=modem), \
                     patch('carrier_runtime.write'), \
                     patch.object(carrier, "publish_line1"), \
                     patch.object(carrier.os, "makedirs"), \
                     patch.object(carrier.os, "open", side_effect=lambda p, *a: real_os_open(remap(p), *a)), \
                     patch.object(carrier.os, "replace", side_effect=lambda a,b: real_replace(remap(a), remap(b))), \
                     patch("sys.argv", ["flip-carrier", "auto"]), \
                     patch.dict(carrier.os.environ, {"FLIP_CARRIER_CONFIG_ONLY": str(int(defer))}), \
                     contextlib.redirect_stdout(io.StringIO()):
                    carrier.main()
            self.assertFalse(any("CFUN=" in c for c in commands))
            if defer:
                self.assertFalse(any(c.startswith("AT+EFUN=") for c in commands))
                self.assertFalse(any(c.startswith("AT+EGTYPE=") for c in commands))
            else:
                self.assertEqual(commands[-2:], ["AT+EGTYPE=1", "AT+EFUN=1"])
                self.assertTrue(any(c.startswith("AT+EIAAPN=") for c in commands[:-2]))

    def test_matching_context_is_preserved_during_stock_ril_attach(self):
        profile={"apn":"Example.NET","protocol":"IPV4V6","type":"default,ia"}
        commands=[]
        def modem(command):
            commands.append(command)
            if command=="AT+CGDCONT?":return '+CGDCONT: 1,"IPV4V6","example.net","",0,0\nOK\n'
            return "OK\n"
        with patch.object(carrier,"at",side_effect=modem),patch.dict(carrier.os.environ,{"FLIP_CARRIER_APN_TABLE":"0"}):
            carrier.apply({"profiles":{"default":profile}})
        self.assertFalse(any(c.startswith('AT+CGDCONT=') for c in commands))
        self.assertTrue(any(c.startswith('AT+EIAAPN=') for c in commands))

    def test_rejected_context_is_read_back_and_retry_is_bounded(self):
        profile={"apn":"example.net","protocol":"IPV4V6","type":"default,ia"}
        for settles in (False,True):
            commands=[];writes=0
            def modem(command):
                nonlocal writes
                commands.append(command)
                if command.startswith('AT+CGDCONT='):writes+=1;return 'ERROR\n'
                if command=='AT+CGDCONT?':
                    proto='IPV4V6' if settles and writes>=2 else 'IPV6'
                    return f'+CGDCONT: 1,"{proto}","example.net"\nOK\n'
                return 'OK\n'
            with patch.object(carrier,'at',side_effect=modem),patch.object(carrier.time,'sleep') as pause,patch.dict(carrier.os.environ,{'FLIP_CARRIER_APN_TABLE':'0'}):
                if settles:carrier.apply({'profiles':{'default':profile}})
                else:
                    with self.assertRaisesRegex(RuntimeError,'Could not set default context'):carrier.apply({'profiles':{'default':profile}})
            self.assertEqual(writes,2 if settles else 3)
            self.assertEqual(pause.call_count,1 if settles else 2)
            self.assertEqual(any(c.startswith('AT+EIAAPN=') for c in commands),settles)

    def test_context_query_failure_or_malformed_rows_never_prove_a_match(self):
        for reply in ('ERROR\n','+CGDCONT: fish,"IP","apn"\nOK\n','+CGDCONT: 1,"IP","apn"\nERROR\n'):
            self.assertEqual(carrier.context_definitions(reply),{})


if __name__ == "__main__":
    unittest.main()
