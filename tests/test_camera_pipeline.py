"""Production producer loop under an asynchronous simulated HAL, without firmware/hardware."""
from pathlib import Path
import os,shutil,subprocess,tempfile,unittest
ROOT=Path(__file__).resolve().parents[1]
@unittest.skipUnless(shutil.which('c++') and shutil.which('cc'),'C/C++ compiler required')
class CameraPipeline(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.tmp=tempfile.TemporaryDirectory(prefix='camera-pipeline-');cls.binary=Path(cls.tmp.name)/'pipeline'
  objects=[]
  for name in ('pixels','store'):
   obj=Path(cls.tmp.name)/(name+'.o');objects.append(str(obj))
   subprocess.run(['cc','-O1','-g','-fsanitize=address,undefined','-c',str(ROOT/f'build/tools/flip-camera-{name}.c'),'-o',str(obj)],check=True)
  subprocess.run(['c++','-std=c++14','-O1','-g','-Wall','-Wextra','-Werror','-Wno-misleading-indentation','-fsanitize=address,undefined','-rdynamic','-pthread',str(ROOT/'tests/camera_pipeline_host.cpp'),*objects,'-ldl','-o',str(cls.binary)],check=True)
 @classmethod
 def tearDownClass(cls):cls.tmp.cleanup()
 def test_queue_ack_buffer_fence_faults_and_interruptions(self):
  for mode in ('normal','single','reverse','fence','submit-error','result-error','invalid-depth','hal-limit','disconnect','terminate','no-ack','shutter','shutter-close','shutter-terminate','shutter-disconnect','shutter-unconfirmed','shutter-write-failure','shutter-unlock-failure','shutter-fence-error','preview-fence-dup-failure','shutter-fence-dup-failure','fence-dup-interrupted','allocation-unlock-fence','allocation-unlock-timeout','probe-unlock-fence','probe-unlock-timeout','fence-wait-interrupted','fence-poll-error','isolated-error','error-burst','unknown-result-status','shutter-drain-error','shutter-drain-error-close','shutter-drain-error-terminate'):
   with self.subTest(mode=mode):
    directory=Path(self.tmp.name)/mode;directory.mkdir()
    result=subprocess.run([str(self.binary),mode],capture_output=True,text=True,timeout=12,env=dict(os.environ,ASAN_OPTIONS='detect_leaks=1',FLIP_CAMERA_PHOTO_DIR=str(directory)))
    self.assertEqual(result.returncode,0,result.stdout+result.stderr)
    self.assertIn('OK',result.stdout)
if __name__=='__main__':unittest.main()
