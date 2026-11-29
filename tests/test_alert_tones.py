"""A partial stock-tone extraction must never become an accepted cache."""
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock
import wave
import zipfile

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('extract_alert_tones',ROOT/'tools/extract-alert-tones.py')
tones=importlib.util.module_from_spec(spec);spec.loader.exec_module(tones)


class AlertTones(unittest.TestCase):
    def test_failed_decode_preserves_all_cached_files(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);out=root/'tones';out.mkdir()
            for name in tones.NAMES:(out/(name+'.wav')).write_bytes(b'old')
            apk=root/'tones.apk'
            with zipfile.ZipFile(apk,'w') as archive:
                for name in tones.NAMES:archive.writestr('res/raw/'+name+'.ogg',b'fixture')
            def decode(args,**kwargs):
                if 'etws_earthquake' in args[-1]:raise subprocess.CalledProcessError(1,args)
                Path(args[-1]).write_bytes(b'staged')
            with mock.patch.object(tones.subprocess,'run',side_effect=decode):
                with self.assertRaises(subprocess.CalledProcessError):tones.extract(apk,out)
            self.assertEqual([p.read_bytes() for p in sorted(out.glob('*.wav'))],[b'old']*7)
            self.assertEqual(sorted(p.name for p in root.iterdir()),['tones','tones.apk'])

    def test_first_file_alone_and_truncated_cache_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            for name in tones.NAMES:
                seconds=10.5 if name=='default_tone' else .6 if name in ('info','area') else 10
                with wave.open(str(root/(name+'.wav')),'wb') as output:
                    output.setnchannels(1);output.setsampwidth(2);output.setframerate(48000)
                    output.writeframes(b'\0\0'*int(48000*seconds))
                if name=='default_tone':
                    with self.assertRaises(FileNotFoundError):tones.check(root)
            tones.check(root)
            (root/'etws_default.wav').write_bytes(b'broken')
            with self.assertRaises((wave.Error,EOFError)):tones.check(root)
