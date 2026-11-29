import importlib.machinery
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'build/rootfs-overlay/usr/local/lib/flip'))
sys.path.insert(0, str(ROOT/'tools/telephony/voicemail-dial'))
vm = importlib.machinery.SourceFileLoader('voicemail_cli', str(ROOT/'build/rootfs-overlay/usr/local/sbin/flip-voicemail-number')).load_module()


def adn(digits):
    padded = digits + ('F' if len(digits) % 2 else '')
    bcd = bytes.fromhex(''.join(padded[i+1]+padded[i] for i in range(0, len(padded), 2)))
    return bytes([len(bcd)+1, 0x81]) + bcd.ljust(10, b'\xff') + b'\xff\xff'


class Radio:
    def __init__(self):
        self.imsi = '001010000000001'
        self.files = {'6F38': b'\0' * 13}
        self.generation = 4
        self.reg = 1
        self.ims = 1
        self.ecc = False
        self.commands = []

    def identity(self):
        return vm.fingerprint(self.imsi, '9812')

    def query(self, cmd):
        self.commands.append(cmd)
        if cmd == 'AT+CPIN?': return '+CPIN: READY\nOK\n'
        if cmd == 'AT+CIMI': return self.imsi+'\nOK\n'
        if cmd == 'AT+CRSM=176,12258,0,0,10': return '+CRSM: 144,0,"8921FFFFFFFFFFFFFFFF"\nOK\n'
        if cmd == 'AT+CIREG?': return f'+CIREG: 2,{self.ims}\nOK\n'
        if cmd.startswith('AT+FLIPECC='): return json.dumps({'candidate': self.ecc})+'\nOK\n'
        assert cmd.startswith('AT+FLIPSIMREAD='), cmd
        ef, op, *args = cmd.partition('=')[2].split(',')
        data = self.files.get(ef)
        if data is None:
            payload, codes = b'', (0x94, 4)
        elif op == 'meta':
            records = isinstance(data, tuple)
            length = len(data[0]) if records else len(data)
            size = len(data)*length if records else length
            meta = bytearray(15)
            meta[2:4], meta[6], meta[13], meta[14] = size.to_bytes(2,'big'), 4, int(records), length
            payload, codes = meta, (0x90, 0)
        elif op == 'record':
            payload, codes = data[int(args[0])-1], (0x90, 0)
            assert len(payload) == int(args[1])
        else:
            assert op == 'data' and len(data) == int(args[0])
            payload, codes = data, (0x90, 0)
        return json.dumps(dict(session=f'123-{self.generation}', application=2,
                               sw1=codes[0], sw2=codes[1], data=payload.hex()))+'\nOK\n'

    def lookup(self, policy, query=None, identity=None):
        return vm.lookup(query or self.query, lambda:(123,self.reg),
                         dict(identity=identity or self.identity(), policy=policy))


class VoicemailShortcut(unittest.TestCase):
    def setUp(self):
        self.radio = Radio()

    def test_carrier_fallback_and_empty_without_sim_writes(self):
        self.assertEqual(self.radio.lookup(dict(default_vm_number_string='*86')), '*86')
        self.assertEqual(self.radio.lookup({}), '')
        self.assertTrue(all(command.startswith(('AT+CPIN?', 'AT+CIMI', 'AT+CRSM=176,', 'AT+FLIPSIMREAD=', 'AT+FLIPECC='))
                            for command in self.radio.commands))

    def test_mailbox_index_is_one_based_and_precedes_carrier(self):
        self.radio.files.update({'6F38':b'\0'*5+b'\x40', '6FC9':(b'\x02',),
                                 '6FC7':(adn('5550101'), adn('5550102'))})
        self.assertEqual(self.radio.lookup(dict(default_vm_number_string='*86')), '5550102')
        self.assertIn('AT+FLIPSIMREAD=6FC7,record,2,14',self.radio.commands)
        self.assertNotIn('AT+FLIPSIMREAD=6F16,meta',self.radio.commands)

    def test_cphs_and_missing_mbdn_reset_to_stock_fallback(self):
        self.radio.files.update({'6F16':b'\0\x30', '6F17':(adn('5550103'),)})
        self.assertEqual(self.radio.lookup({}), '5550103')
        self.radio.files['6F16'] = b'\0\x10'
        self.assertEqual(self.radio.lookup({}), '')
        self.radio.files.update({'6F38':b'\0'*5+b'\x40', '6FC9':(b'\x03',)})
        self.assertEqual(self.radio.lookup({}), '5550103')

    def test_roaming_preferences_and_same_sim_own_number(self):
        rules = dict(default_vm_number_string='121', default_vm_number_roaming_string='11200',
                     default_vm_number_roaming_and_ims_unregistered_string='11300')
        self.assertEqual(self.radio.lookup(rules), '121')
        self.radio.reg = 5
        self.assertEqual(self.radio.lookup(rules), '11200')
        self.radio.ims = 0
        self.assertEqual(self.radio.lookup(rules), '11300')
        self.radio.files['6F40'] = (adn('5550132'),)
        self.assertEqual(self.radio.lookup(dict(config_telephony_use_own_number_for_voicemail_bool=True)), '5550132')
        self.assertEqual(self.radio.lookup(dict(default_vm_number_string='*86',dial_string_replace_string_array=['*86:+1MDN'])), '+15550132')

    def test_stale_bundle_or_session_refuses_even_when_carrier_has_number(self):
        policy = dict(default_vm_number_string='*86')
        with self.assertRaisesRegex(RuntimeError,'different SIM'):
            self.radio.lookup(policy, identity='a'*64)
        self.assertFalse(any('FLIPSIMREAD' in cmd for cmd in self.radio.commands))
        def change(command):
            if command == 'AT+FLIPSIMREAD=6F16,meta': self.radio.generation += 1
            return self.radio.query(command)
        with self.assertRaisesRegex(RuntimeError,'SIM changed'):
            self.radio.lookup(policy, query=change)

    def test_emergency_or_corrupt_target_is_refused(self):
        self.radio.ecc = True
        with self.assertRaisesRegex(RuntimeError,'destination unavailable'):
            self.radio.lookup(dict(default_vm_number_string='911'))
        with self.assertRaisesRegex(RuntimeError,'number is unsupported'):
            self.radio.lookup(dict(default_vm_number_string='121,33'))


if __name__ == '__main__':
    unittest.main()
