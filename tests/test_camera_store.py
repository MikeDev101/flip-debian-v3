"""Atomic private photo publication, collisions and real write/sync failures."""
from pathlib import Path
import ctypes as C
from concurrent.futures import ThreadPoolExecutor
import errno
import os
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
PHOTO=b'\xff\xd8'+b'test camera data'*100+b'\xff\xd9'
class CameraStore(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory(prefix='flip-camera-store-');cls.root=Path(cls.temp.name)
        source=ROOT/'build/tools/flip-camera-store.c';target=cls.root/'store.so'
        subprocess.run(['cc','-shared','-fPIC','-O2','-Wall','-Wextra','-Werror',str(source),'-o',str(target)],check=True)
        cls.lib=C.CDLL(str(target),use_errno=True);cls.save=cls.lib.fcam_store_jpeg
        cls.save.argtypes=[C.c_char_p,C.c_void_p,C.c_size_t]
        harness=cls.root/'fault.c'
        harness.write_text('''#define _GNU_SOURCE
#include <errno.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#include "flip-camera-store.h"
static const char *mode; static unsigned writes;
extern ssize_t __real_write(int,const void*,size_t);extern int __real_fsync(int);
ssize_t __wrap_write(int fd,const void *p,size_t n){
 if(!strcmp(mode,"full")&&writes++>0){errno=ENOSPC;return -1;}
 if(!strcmp(mode,"interrupt")&&writes++==0){errno=EINTR;return -1;}
 return __real_write(fd,p,n>2?2:n);}
int __wrap_fsync(int fd){struct stat s;if(fstat(fd,&s))return -1;
 if((!strcmp(mode,"file-sync")&&S_ISREG(s.st_mode))||(!strcmp(mode,"dir-sync")&&S_ISDIR(s.st_mode))){errno=EIO;return -1;}
 return __real_fsync(fd);}
int main(int argc,char **argv){if(argc!=3)return 9;mode=argv[1];const unsigned char p[]={255,216,1,2,3,255,217};
 int r=fcam_store_jpeg(argv[2],p,sizeof p);return r<0?2:r;}
''')
        cls.fault=cls.root/'fault'
        subprocess.run(['cc','-O2','-Wall','-Wextra','-Werror','-I'+str(source.parent),str(harness),str(source),
                        '-Wl,--wrap=write','-Wl,--wrap=fsync','-o',str(cls.fault)],check=True)
    @classmethod
    def tearDownClass(cls):cls.temp.cleanup()
    def setUp(self):self.work=tempfile.TemporaryDirectory(dir=self.root);self.directory=Path(self.work.name)
    def tearDown(self):self.work.cleanup()
    def store(self,path,data=PHOTO):return self.save(os.fsencode(path),data,len(data))
    def test_private_complete_file_and_no_temporary_leftover(self):
        path=self.directory/'Photo.jpg';self.assertEqual(self.store(path),0)
        self.assertEqual(path.read_bytes(),PHOTO);self.assertEqual(path.stat().st_mode&0o777,0o600)
        self.assertEqual(list(self.directory.iterdir()),[path])
    def test_a_cut_short_saves_hidden_copy_is_swept_by_the_next_photo(self):
        # A reset before the rename leaves ".camera-PID-NONCE.tmp", a whole photo never shown
        old=self.directory/'.camera-123-0123456789abcdef.tmp';old.write_bytes(PHOTO)
        young=self.directory/'.camera-124-fedcba9876543210.tmp';young.write_bytes(PHOTO)    # a save at work
        other=self.directory/'.camera-notes';other.write_bytes(b'x')
        for f in (old,other):os.utime(f,(1,1))
        self.assertEqual(self.store(self.directory/'Photo.jpg'),0)
        self.assertFalse(old.exists());self.assertTrue(young.exists());self.assertTrue(other.exists())
    def test_existing_file_symlink_and_directory_are_never_replaced(self):
        target=self.directory/'existing';target.write_bytes(b'preserve')
        link=self.directory/'link.jpg';link.symlink_to(target)
        folder=self.directory/'folder.jpg';folder.mkdir()
        for path in (target,link,folder):
            self.assertEqual(self.store(path),-1);self.assertEqual(C.get_errno(),errno.EEXIST)
        self.assertEqual(target.read_bytes(),b'preserve');self.assertTrue(link.is_symlink());self.assertTrue(folder.is_dir())
        self.assertFalse(list(self.directory.glob('.camera-*')))
    def test_simultaneous_same_name_publishes_one_complete_photo(self):
        path=self.directory/'race.jpg'
        with ThreadPoolExecutor(max_workers=8) as writers:
            results=list(writers.map(lambda _:self.store(path),range(24)))
        self.assertEqual(results.count(0),1);self.assertEqual(results.count(-1),23)
        self.assertEqual(path.read_bytes(),PHOTO);self.assertEqual(list(self.directory.iterdir()),[path])
    def test_symlink_parent_and_invalid_names_or_jpeg_are_rejected(self):
        link=self.directory/'parent';link.symlink_to(self.directory,target_is_directory=True)
        self.assertEqual(self.store(link/'Photo.jpg'),-1)
        for path in (self.directory/'.hidden.jpg',self.directory/'',Path('relative.jpg')):self.assertEqual(self.store(path),-1)
        for data in (b'',b'bad',b'\xff\xd8no-end',b'bad\xff\xd9'):
            self.assertEqual(self.store(self.directory/'Photo.jpg',data),-1)
    def test_short_writes_and_eintr_complete_the_photo(self):
        for mode in ('short','interrupt'):
            path=self.directory/(mode+'.jpg');result=subprocess.run([self.fault,mode,str(path)])
            self.assertEqual(result.returncode,0);self.assertEqual(path.read_bytes(),bytes([255,216,1,2,3,255,217]))
    def test_disk_full_and_file_sync_failure_never_publish(self):
        for mode in ('full','file-sync'):
            path=self.directory/(mode+'.jpg');result=subprocess.run([self.fault,mode,str(path)])
            self.assertEqual(result.returncode,2);self.assertFalse(path.exists())
        self.assertEqual(list(self.directory.iterdir()),[])
    def test_directory_sync_failure_preserves_published_file_and_reports_uncertain(self):
        path=self.directory/'uncertain.jpg';result=subprocess.run([self.fault,'dir-sync',str(path)])
        self.assertEqual(result.returncode,1);self.assertEqual(path.read_bytes(),bytes([255,216,1,2,3,255,217]))
        self.assertEqual(self.store(path),-1);self.assertEqual(C.get_errno(),errno.EEXIST)
