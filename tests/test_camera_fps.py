"""Preview timing helper measures protocol cadence and closes its child; it never takes a picture."""
from pathlib import Path
import json,os,shutil,subprocess,tempfile,unittest
ROOT=Path(__file__).resolve().parents[1]

@unittest.skipUnless(shutil.which('cc'),'C compiler required')
class CameraFps(unittest.TestCase):
 def test_known_cadence_wrong_packet_and_argument_bounds(self):
  with tempfile.TemporaryDirectory(prefix='camera-fps-') as directory:
   root=Path(directory);binary=root/'fps';owner=root/'owner'
   subprocess.run(['cc','-O2','-Wall','-Wextra','-Werror','-o',str(binary),str(ROOT/'tools/acceptance/camera-fps.c')],check=True)
   owner.write_text('''#!/usr/bin/python3
import os,socket,struct,time
s=socket.socket(fileno=3)
def send(kind,seq=0):s.send(struct.pack('<IIIi256s',0x46434131,kind,seq,0,b''))
try:
 if os.environ.get('BAD_PACKET'):s.send(b'bad')
 else:send(1)
 seq=0
 while True:
  if not os.environ.get('BAD_PACKET'):
   time.sleep(.1);seq+=1;send(2,seq)
  packet=s.recv(272)
  if not packet or len(packet)!=272 or struct.unpack_from('<IIIi',packet)[1]==6:break
except (BrokenPipeError,ConnectionResetError):pass
''');owner.chmod(0o700)
   env=dict(os.environ,CAMERA_FPS_OWNER=str(owner))
   result=subprocess.run([str(binary),'1'],env=env,text=True,capture_output=True,timeout=7)
   self.assertEqual(result.returncode,0,result.stdout+result.stderr);record=json.loads(result.stdout)
   self.assertTrue(record['passed'] and record['child_stopped']);self.assertGreaterEqual(record['frames'],10)
   self.assertGreater(record['fps'],7);self.assertLess(record['fps'],12);self.assertGreater(record['interval_median_ms'],75)
   self.assertFalse(list(root.glob('*.jpg')))
   bad=subprocess.run([str(binary),'1'],env=dict(env,BAD_PACKET='1'),text=True,capture_output=True,timeout=7)
   self.assertNotEqual(bad.returncode,0);self.assertFalse(json.loads(bad.stdout)['passed'])
   for args in (['0'],['21'],['bad'],['1','2']):
    with self.subTest(args=args):self.assertEqual(subprocess.run([str(binary),*args],capture_output=True).returncode,2)

if __name__=='__main__':unittest.main()
