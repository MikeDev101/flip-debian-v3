"""Python uses the native writer, including publication uncertainty and owner/mode retention."""
import ctypes
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))

from native_test_support import build_component

def legacy_result_library(directory):
 """The existing two-export result stub: also proves optional ABI lookup stays lazy."""
 directory=Path(directory);source=directory/'fault.c';library=directory/'fault.so'
 source.write_text('''#include <errno.h>
#include <stddef.h>
static int calls;
int flip_atomic_write_file(const char*p,const void*b,size_t n,unsigned m){(void)p;(void)b;(void)n;(void)m;calls++;errno=EIO;return 1;}
int flip_atomic_rewrite_file(const char*p,const void*b,size_t n){(void)p;(void)b;(void)n;calls++;errno=EACCES;return -1;}
int count(void){return calls;}
''')
 subprocess.run(['cc','-shared','-fPIC','-Wall','-Wextra','-Werror',str(source),'-o',str(library)],check=True)
 return library


@unittest.skipUnless(shutil.which('cc'),'C compiler required')
class Binding(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.tmp=tempfile.TemporaryDirectory(prefix='atomic-binding-');cls.root=Path(cls.tmp.name);cls.lib,_=build_component(cls.root)
  spec=importlib.util.spec_from_file_location('atomic_binding_test',ROOT/'flip_atomic.py');cls.atomic=importlib.util.module_from_spec(spec);spec.loader.exec_module(cls.atomic)
 @classmethod
 def tearDownClass(cls):cls.tmp.cleanup()
 def setUp(self):
  self.dir=tempfile.TemporaryDirectory(prefix='atomic-values-');self.addCleanup(self.dir.cleanup);self.path=Path(self.dir.name)/'value'
  self.env=patch.dict(os.environ,FLIP_ATOMIC_LIBRARY=str(self.lib));self.env.start();self.addCleanup(self.env.stop);self.atomic._native=None
 def test_binary_empty_and_metadata_preserving_replacement(self):
  self.atomic.write_bytes(self.path,b'08\0x');self.assertEqual(self.path.read_bytes(),b'08\0x')
  self.path.chmod(0o640);old=self.path.stat();self.atomic.write_bytes(self.path,b'12',preserve=True);new=self.path.stat()
  self.assertEqual(self.path.read_bytes(),b'12');self.assertEqual((old.st_uid,old.st_gid,old.st_mode),(new.st_uid,new.st_gid,new.st_mode))
  self.atomic.write_bytes(self.path,b'');self.assertEqual(self.path.read_bytes(),b'');self.assertEqual(self.path.stat().st_mode&0o777,0o600)
 def test_owned_creation_sets_owner_and_mode_before_publication(self):
  self.atomic.write_bytes(self.path,b'08',0o644,owner=(os.getuid(),os.getgid()))
  st=self.path.stat();self.assertEqual((self.path.read_bytes(),st.st_uid,st.st_gid,st.st_mode&0o7777),(b'08',os.getuid(),os.getgid(),0o644))
  for owner,preserve in (((0,),False),((0,0,0),False),((-1,0),False),(('0',0),False),((os.getuid(),os.getgid()),True)):
   with self.assertRaises(ValueError):self.atomic.write_bytes(self.path,b'12',owner=owner,preserve=preserve)
  self.assertEqual(self.path.read_bytes(),b'08')
  if os.geteuid() and os.getuid()!=1001:
   other=self.path.with_name('radio')
   with self.assertRaises(PermissionError):self.atomic.write_bytes(other,b'12',0o644,owner=(1001,1001))
   self.assertEqual(sorted(p.name for p in self.path.parent.iterdir()),['value'])
 def test_missing_link_and_invalid_input_do_not_publish(self):
  with self.assertRaises(FileNotFoundError):self.atomic.write_bytes(self.path,b'new',preserve=True)
  self.assertFalse(self.path.exists());other=self.path.with_name('other');other.write_bytes(b'keep');self.path.symlink_to(other)
  with self.assertRaises(OSError):self.atomic.write_bytes(self.path,b'replace')
  self.assertEqual(other.read_bytes(),b'keep')
  for path,data,exception in ((str(other)+'\0suffix',b'bad',ValueError),(other,'not bytes',TypeError)):
   with self.assertRaises(exception):self.atomic.write_bytes(path,data)
  self.assertEqual(other.read_bytes(),b'keep')
 def test_native_publication_result_and_errno_are_not_retried_or_hidden(self):
  library=legacy_result_library(self.dir.name)
  with patch.dict(os.environ,FLIP_ATOMIC_LIBRARY=str(library)):
   self.atomic._native=None
   with self.assertRaises(self.atomic.PublicationUnconfirmed) as raised:self.atomic.write_bytes(self.path,b'new')
   self.assertEqual(raised.exception.errno,5);self.assertTrue(raised.exception.published)
   with self.assertRaises(PermissionError):self.atomic.write_bytes(self.path,b'new',preserve=True)
   self.assertEqual(self.atomic._native.count(),2)
 def test_image_installs_the_matching_native_library_and_binding(self):
  # The image and a deploy both install tools/install/manifest.txt: stage its two atomic-file entries.
  repo=ROOT.parents[2];spec=importlib.util.spec_from_file_location('flip_install',repo/'tools/install/install.py')
  install=importlib.util.module_from_spec(spec);spec.loader.exec_module(install)
  items=install.plan(repo,lambda rel:self.lib if rel=='build/tools/libflip-atomic.so' else repo/rel,want=lambda d:'atomic' in d)
  self.assertEqual(sorted(items),['/usr/local/lib/flip/flip_atomic.py','/usr/local/lib/flip/libflip-atomic.so'])
  image=Path(self.dir.name)/'image';destination=image/'usr/local/lib/flip';install.stage(image,items)
  spec=importlib.util.spec_from_file_location('installed_atomic',destination/'flip_atomic.py');module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
  with patch.dict(os.environ,FLIP_ATOMIC_LIBRARY=str(destination/'libflip-atomic.so')):
   module.write_bytes(self.path,b'installed')
  self.assertEqual(self.path.read_bytes(),b'installed')
 def test_missing_native_library_has_no_python_write_fallback(self):
  self.path.write_bytes(b'keep')
  with patch.dict(os.environ,FLIP_ATOMIC_LIBRARY=str(self.root/'absent.so')):
   with self.assertRaises(OSError):self.atomic.write_bytes(self.path,b'new')
  self.assertEqual(self.path.read_bytes(),b'keep')

 def test_explicit_limit_does_not_lift_default_or_touch_invalid_target(self):
  self.path.write_bytes(b'keep');data=b'x'*(1048576+1)
  with self.assertRaises(OSError) as failed:self.atomic.write_bytes(self.path,data)
  self.assertEqual(failed.exception.errno,27);self.assertEqual(self.path.read_bytes(),b'keep')
  self.atomic.write_bytes(self.path,data,max_bytes=2097152);self.assertEqual(self.path.read_bytes(),data)
  for limit in (0,-1,True,'1',67108865):
   with self.assertRaises(ValueError):self.atomic.write_bytes(self.path,b'bad',max_bytes=limit)
  self.assertEqual(self.path.read_bytes(),data)
 def test_explicit_limit_missing_export_is_lazy_and_fails_closed(self):
  library=legacy_result_library(self.dir.name);self.path.write_bytes(b'keep')
  with patch.dict(os.environ,FLIP_ATOMIC_LIBRARY=str(library)):
   self.atomic._native=None
   # The default path uses only the legacy export even when the new one is absent.
   with self.assertRaises(self.atomic.PublicationUnconfirmed):self.atomic.write_bytes(self.path,b'ordinary')
   self.assertEqual(self.atomic._native.count(),1)
   with self.assertRaises(OSError) as absent:self.atomic.write_bytes(self.path,b'opt-in',max_bytes=1024)
   self.assertEqual(absent.exception.errno,38);self.assertEqual(self.atomic._native.count(),1)
  self.assertEqual(self.path.read_bytes(),b'keep')

if __name__=='__main__':unittest.main()
