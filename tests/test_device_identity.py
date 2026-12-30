"""flip-device-identity: the SIM's own number from EF_MSISDN through the adapter's SIM read, as the About phone page
will ask for it; empty, never a guess, when the SIM holds none, is absent, or changes between two reads."""
import importlib.machinery
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'build/rootfs-overlay/usr/local/lib/flip'))
sys.path.insert(0, str(ROOT / 'tools/telephony/voicemail-dial'))
tool = importlib.machinery.SourceFileLoader(
    'device_identity', str(ROOT / 'build/rootfs-overlay/usr/local/sbin/flip-device-identity')).load_module()


def adn(digits, international=False, label=b'Own number   '):
    """An EF_MSISDN record: an alpha tag, then length, TON/NPI, ten BCD bytes, capability, extension."""
    padded = digits + ('F' if len(digits) % 2 else '')
    bcd = bytes.fromhex(''.join(padded[i + 1] + padded[i] for i in range(0, len(padded), 2)))
    return label + bytes([len(bcd) + 1, 0x91 if international else 0x81]) + bcd.ljust(10, b'\xff') + b'\xff\xff'


EMPTY = b'\xff' * 27


class Sim:
    """The adapter's AT+FLIPSIMREAD over a SIM holding RECORDS in EF_MSISDN (None: the file is absent)."""
    def __init__(self, records, changes_at=None):
        self.records, self.changes_at, self.reads = records, changes_at, []

    def query(self, command):
        self.reads.append(command)
        assert command.startswith('AT+FLIPSIMREAD=6F40,'), command          # nothing but the number's file is read
        operation, *arguments = command.partition('=')[2].split(',')[1:]
        if self.records is None:
            payload, codes = b'', (0x94, 4)
        elif operation == 'meta':
            meta = bytearray(15)
            length = len(self.records[0])
            meta[2:4], meta[6], meta[13], meta[14] = (len(self.records) * length).to_bytes(2, 'big'), 4, 1, length
            payload, codes = bytes(meta), (0x90, 0)
        else:
            payload, codes = self.records[int(arguments[0]) - 1], (0x90, 0)
        session = 5 if self.changes_at is not None and len(self.reads) > self.changes_at else 4
        return json.dumps(dict(session=f'123-{session}', application=2, sw1=codes[0], sw2=codes[1], data=payload.hex())) + '\nOK\n'


class OwnNumber(unittest.TestCase):
    def facts(self, sim, status=lambda: (123, 1)):
        return tool.identity(sim.query, status)

    def test_the_first_record_that_holds_a_number(self):
        self.assertEqual(self.facts(Sim((adn('15550100123'),)))['number'], '15550100123')
        self.assertEqual(self.facts(Sim((adn('15550100123', international=True),)))['number'], '+15550100123')
        self.assertEqual(self.facts(Sim((EMPTY, adn('5550100'), adn('5550199'))))['number'], '5550100')   # the first is blank

    def test_empty_when_the_sim_holds_none_or_there_is_no_file(self):
        self.assertEqual(self.facts(Sim((EMPTY, EMPTY)))['number'], '')
        self.assertEqual(self.facts(Sim(None))['number'], '')

    def test_empty_when_there_is_no_sim_or_no_adapter(self):
        def no_sim():
            raise RuntimeError('SIM or service unavailable')
        sim = Sim((adn('5550100'),))
        self.assertEqual(self.facts(sim, no_sim)['number'], '')
        self.assertEqual(sim.reads, [])                                    # and the SIM is not asked at all

        def gone(command):
            raise OSError('no adapter')
        self.assertEqual(tool.identity(gone, lambda: (123, 1))['number'], '')

    def test_a_sim_changed_between_two_reads_gives_nothing(self):
        self.assertEqual(self.facts(Sim((EMPTY, adn('5550100')), changes_at=2))['number'], '')

    def test_service_is_not_needed_only_a_ready_sim(self):
        """About phone works without registration: the status file's check is asked not to need service."""
        import tempfile
        sys.path.insert(0, str(ROOT / 'build/rootfs-overlay/usr/local/lib/flip'))
        import sim_reader
        with tempfile.TemporaryDirectory() as tmp:
            status = Path(tmp) / 'status'
            status.write_text('123 1 0\n')                                 # a ready SIM, not registered
            self.assertEqual(sim_reader.radio_status(status, need_service=False), (123, 0))
            with self.assertRaises(RuntimeError):
                sim_reader.radio_status(status)
            status.write_text('123 0 1\n')                                 # no SIM
            with self.assertRaises(RuntimeError):
                sim_reader.radio_status(status, need_service=False)


class Status(unittest.TestCase):
    """The Status page's facts from the adapter's answers (fictional identities)."""
    ANSWERS = {'AT+CGSN': '001010123456789\nOK\n', 'AT+ICCID?': '+ICCID: 8901000000000000019F\nOK\n', 'AT+CIREG?': '+CIREG: 2,1,7\nOK\n',
               'AT+CGMR': '+CGMR: MOLY.LR12A.R3.MP.V000.P0, 2024/01/02 03:04\nOK\n'}

    def facts(self, **changed):
        answers = dict(self.ANSWERS, **{'AT+' + key.replace('_Q', '?'): value for key, value in changed.items()})
        asked = []

        def query(command):
            asked.append(command)
            if isinstance(answers[command], Exception):
                raise answers[command]
            return answers[command]
        return tool.status_facts(query), asked

    def test_imei_iccid_and_ims_state(self):
        facts, asked = self.facts()
        self.assertEqual(facts, {'imei': '001010123456789', 'iccid': '8901000000000000019', 'ims': 'Registered',
                                 'baseband': 'MOLY.LR12A.R3.MP.V000.P0'})
        self.assertEqual(sorted(asked), ['AT+CGMR', 'AT+CGSN', 'AT+CIREG?', 'AT+ICCID?'])     # and nothing else is asked (no IMSI)
        self.assertEqual(self.facts(CIREG_Q='+CIREG: 2,0\nOK\n')[0]['ims'], 'Not registered')
        self.assertEqual(self.facts(CGSN='+CGSN: "001010123456789"\nOK\n')[0]['imei'], '001010123456789')

    def test_an_answer_that_fails_leaves_the_others(self):
        facts, _ = self.facts(CGSN='ERROR RIL 2\n')
        self.assertEqual((facts['imei'], facts['iccid'], facts['ims']), ('', '8901000000000000019', 'Registered'))
        facts, _ = self.facts(ICCID_Q=OSError('no adapter'))
        self.assertEqual((facts['imei'], facts['iccid']), ('001010123456789', ''))
        facts, _ = self.facts(CIREG_Q='OK\n', CGSN='12345\nOK\n')             # no state line; a number too short
        self.assertEqual((facts['imei'], facts['ims']), ('', ''))
        self.assertEqual(self.facts(CGMR='ERROR\n')[0]['baseband'], '')


class Label(unittest.TestCase):
    """The E-Label's rows (*#07#, docs/ui/regulatory.md) under a stand-in root: the tracked table of every model, the
    date code and CUREF as flip-model publishes them, the boot serial, the modem's IMEI (fictional identities)."""
    TABLE = ROOT / 'build/rootfs-overlay/usr/share/flip/models/regulatory.tsv'

    def facts(self, device='Gflip6_NA_OM', trace='ro.tct.trace.datahdt=5EJ\nro.tct.curef=4058G-2A9CUS1\n',
              cmdline='console=tty0 androidboot.serialno=SYNTHSERIAL0001 androidboot.bootreason=reboot\n',
              cgsn='001010123456789\nOK\n', proinfo=None):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            paths = {name: Path(tmp) / name for name in ('props', 'trace', 'cmdline', 'proinfo')}
            if proinfo is not None:
                paths['proinfo'].write_bytes(proinfo)
            for name, text in (('props', device and f'ro.product.model=4058X\nro.product.device={device}\n'),
                               ('trace', trace), ('cmdline', cmdline)):
                if text is not None:
                    paths[name].write_text(text)
            asked = []

            def query(command):
                asked.append(command)
                if isinstance(cgsn, Exception):
                    raise cgsn
                return cgsn
            facts = tool.label_facts(query, str(paths['props']), str(paths['trace']), str(self.TABLE), str(paths['cmdline']),
                                     str(paths['proinfo']))
        return facts, asked

    def test_the_rows_in_stock_order(self):
        facts, asked = self.facts()
        self.assertEqual(list(facts.items()), [
            ('model', '4058X'), ('manufactured', '20260105'), ('cu_reference', '4058G-2A9CUS1'), ('bt_declaration', 'D044937'),
            ('fcc_id', '2ACCJN059'), ('serial', 'SYNTHSERIAL0001'), ('imei', '001010123456789'), ('canada_ic', ''),
            ('hac', ''), ('sar_head', ''), ('sar_body', ''), ('part15', '')])
        self.assertEqual(asked, ['AT+CGSN'])                     # the IMEI only: no SIM identity is asked for

    def test_every_model_its_own_label(self):
        self.assertEqual([self.facts(device)[0]['fcc_id'] for device in ('Gflip6_ATT', 'Gflip6_CAN', 'Gflip6_USCC', 'Gflip6_TF')],
                         ['2ACCJN060', '2ACCJN063', '2ACCJN059', '2ACCJN059'])
        self.assertEqual(self.facts('Gflip6_CAN')[0]['canada_ic'], '9238A-0112')
        tracfone = self.facts('Gflip6_TF')[0]
        self.assertEqual(tracfone['serial'], tracfone['imei'])     # stock shows the IMEI as TracFone's serial number

    def test_the_vortex_v3_has_its_own_fcc_filing_and_no_tcl_rows(self):
        facts, asked = self.facts('V3', trace=None, cmdline='console=tty0\n', proinfo=b'SYNTH0000000001' + bytes(49))
        self.assertEqual(list(facts.items()), [
            ('model', '4058X'), ('fcc_id', '2ADLJ-V3'), ('serial', 'SYNTH0000000001'), ('imei', '001010123456789'), ('canada_ic', ''),
            ('hac', 'M4/T3'), ('sar_head', '0.69 W/kg'), ('sar_body', '0.79 W/kg at 1.0 cm'), ('part15', tool.PART15)])
        self.assertEqual(asked, ['AT+CGSN'])
        self.assertLess(max(map(len, facts.values())), 288)       # settings.c's identity_fact.value holds each whole
        for data in (None, b'', bytes(64), b'\xff' * 64, b'A' * 64, b'../etc\0' + bytes(57)):
            self.assertEqual(self.facts('V3', proinfo=data)[0]['serial'], '', data)

    def test_what_cannot_be_read_is_empty(self):
        facts, _ = self.facts(device=None, trace=None, cmdline=None, cgsn=OSError('no adapter'))
        self.assertEqual(set(facts.values()), {''})               # no model is claimed, nothing is guessed
        self.assertEqual(self.facts('Gflip6_TF', cgsn='ERROR\n')[0]['serial'], '')
        self.assertEqual(self.facts(cmdline='androidboot.serialno=../etc\n')[0]['serial'], '')

    def test_the_date_code_as_stock_decodes_it(self):
        # stock's year letters repeat (K..Q twice) and it takes the first: Q is 2007, as on a stock phone
        for code, date in (('5EJ', '20260105'), ('1EK', '20010101'), ('VPQ', '20071231'), ('AGZ', '20160310'),
                           ('WEJ', ''), ('5AJ', ''), ('5E', ''), ('', '')):
            self.assertEqual(tool.manufactured(code), date, code)


if __name__ == '__main__':
    unittest.main()
