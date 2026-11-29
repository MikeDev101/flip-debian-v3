"""Recovery planning with file-only MTK/phone substitutes; never contacts USB."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tests'))
from test_avb_partition import stock_dump  # noqa: E402


class DebianOnlyRecovery(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='flip-catcher-test-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.tools = self.root / 'tools'
        self.tools.mkdir()
        self.out = self.root / 'build/out'
        self.out.mkdir(parents=True)
        # each image carries the AVB footer of the partition it is written to (tests/test_avb_partition.py)
        for name, part in (('flip-boot.img', 'boot'), ('flip-rescue.img', 'recovery'),
                           ('flip-rescue-in-boot.img', 'boot')):
            (self.out / name).write_bytes(stock_dump(part))
        for name in ('brom-catcher.sh', 'flip-lib.sh', 'avb-footer.py'):
            shutil.copyfile(ROOT / 'tools' / name, self.tools / name)
        self.executable('flip-mtk', '''#!/usr/bin/python3
import json,os,pathlib,shutil,sys
root=pathlib.Path(os.environ['CATCHER_FIXTURE'])
if sys.argv[1]=='w':
 paths=sys.argv[3].split(',')
 with (root/'writes').open('a') as f: f.write(json.dumps(paths)+'\\n')
 for n,path in enumerate(paths): shutil.copyfile(path,root/('slot'+str(n)))
elif sys.argv[1]=='r':
 for n,path in enumerate(sys.argv[3].split(',')): shutil.copyfile(root/('slot'+str(n)),path)
elif sys.argv[1]!='reset': raise SystemExit(90)
''')
        self.executable('flip', '''#!/usr/bin/python3
import os,pathlib,sys
root=pathlib.Path(os.environ['CATCHER_FIXTURE']); mode=os.environ['CATCHER_MODE']
count=root/'waits'; n=int(count.read_text()) if count.exists() else 0
if sys.argv[1]=='wait':
 n+=1; count.write_text(str(n))
 raise SystemExit(0 if mode in ('debian','rescue') or (mode=='fallback' and n>=2) else 1)
if sys.argv[1]=='state': print('debian' if mode=='debian' else 'rescue' if mode=='rescue' or (mode=='fallback' and n>=2) else 'absent')
elif sys.argv[1]=='ssh': print('modern')
elif sys.argv[1]=='commit':
 if os.environ.get('CATCHER_COMMIT_FAIL'): raise SystemExit(1)
 (root/'committed').touch()
''')
        self.executable('verify-phone.sh', '#!/bin/sh\necho verified\n')
        self.executable('install-stage2.sh', '#!/bin/sh\nexit 90\n')

    def executable(self, name, text):
        path = self.tools / name
        path.write_text(text)
        path.chmod(0o755)

    def run_catcher(self, mode, **environment):
        result = subprocess.run(['bash', self.tools / 'brom-catcher.sh'], timeout=5,
                                env=dict(os.environ, CATCHER_FIXTURE=str(self.root),
                                         CATCHER_MODE=mode, A_WAIT='1', **environment))
        writes = self.root / 'writes'
        rows = [json.loads(line) for line in writes.read_text().splitlines()] if writes.exists() else []
        log = (self.root / 'build/logs/brom-catcher.log').read_text()
        return result.returncode, [[Path(p).name for p in row] for row in rows], log

    def test_normal_boot_uses_debian_pair_only(self):
        code, writes, log = self.run_catcher('debian')
        self.assertEqual(code, 0)
        self.assertEqual(writes, [['flip-boot.img', 'flip-rescue.img']])
        self.assertTrue((self.root / 'committed').exists())
        self.assertIn('CATCHER FINISHED state=debian', log)

    def test_phase_a_rescue_does_not_attempt_debian_ssh_or_commit(self):
        code, writes, log = self.run_catcher('rescue')
        self.assertEqual(code, 0)
        self.assertEqual(len(writes), 1)
        self.assertFalse((self.root / 'committed').exists())
        self.assertIn('CATCHER RESCUE (phase A)', log)

    def test_failed_normal_boot_puts_debian_rescue_in_both_slots_each_with_its_footer(self):
        code, writes, log = self.run_catcher('fallback')
        self.assertEqual(code, 0)
        self.assertEqual(writes, [['flip-boot.img', 'flip-rescue.img'],
                                  ['flip-rescue-in-boot.img', 'flip-rescue.img']])
        self.assertIn('CATCHER RESCUE state=rescue', log)

    def test_failed_rescue_never_restores_android(self):
        code, writes, log = self.run_catcher('fail')
        self.assertEqual(code, 1)
        self.assertEqual(writes[-1], ['flip-rescue-in-boot.img', 'flip-rescue.img'])
        self.assertEqual(len(writes), 2)
        self.assertIn('CATCHER FAILED state=absent; Debian rescue retained', log)

    def test_missing_debian_image_stops_before_any_flash(self):
        (self.out / 'flip-rescue.img').unlink()
        code, writes, log = self.run_catcher('fallback')
        self.assertEqual(code, 2)
        self.assertEqual(writes, [])
        self.assertIn('Missing Debian image:', log)

    def test_an_image_made_for_the_other_partition_stops_before_any_flash(self):
        (self.out / 'flip-rescue-in-boot.img').write_bytes((self.out / 'flip-rescue.img').read_bytes())
        code, writes, log = self.run_catcher('fallback')
        self.assertEqual(code, 2)
        self.assertEqual(writes, [])
        self.assertIn('is made for recovery, not boot', log)

    def test_commit_failure_is_reported_without_another_flash(self):
        code, writes, log = self.run_catcher('debian', CATCHER_COMMIT_FAIL='1')
        self.assertEqual(code, 1)
        self.assertEqual(len(writes), 1)
        self.assertIn('CATCHER FAILED to commit Debian boot', log)
        self.assertNotIn('CATCHER FINISHED', log)

    def test_verifier_failure_is_not_hidden_by_tail(self):
        self.executable('verify-phone.sh', '#!/bin/sh\necho failed\nexit 7\n')
        code, writes, log = self.run_catcher('debian')
        self.assertEqual(code, 1)
        self.assertEqual(len(writes), 1)
        self.assertIn('CATCHER FAILED Debian verification', log)
        self.assertNotIn('CATCHER FINISHED', log)
