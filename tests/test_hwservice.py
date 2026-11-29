"""Real LD_PRELOAD calls: authenticated Binder UID policy and delegation."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]


class HardwareServicePolicy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory(prefix='flip-hwservice-')
        cls.root=Path(cls.temp.name)
        cls.module=cls.root/'policy.so'
        subprocess.run(['cc','-DFLIP_HWSERVICE_HOST_TEST','-shared','-fPIC','-O2','-Wall','-Wextra','-Werror',
            '-o',str(cls.module),str(ROOT/'build/tools/flip-hwservice.c'),'-ldl','-pthread'],check=True)
        cls.production=cls.root/'production.so'
        subprocess.run(['cc','-shared','-fPIC','-O2','-Wall','-Wextra','-Werror','-o',str(cls.production),
            str(ROOT/'build/tools/flip-hwservice.c'),'-ldl','-pthread'],check=True)
        (cls.root/'original.c').write_text('''#include <errno.h>
int selinux_check_access(const char*a,const char*b,const char*c,const char*d,void*e){
(void)a;(void)b;(void)c;(void)d;(void)e;errno=EOPNOTSUPP;return 42;}
''')
        subprocess.run(['cc','-shared','-fPIC','-o',str(cls.root/'original.so'),str(cls.root/'original.c')],check=True)
        (cls.root/'caller.c').write_text('''#include <stdio.h>
#include <stdlib.h>
#include <errno.h>
static unsigned caller;
void *self(void) __asm__("_ZN7android8hardware14IPCThreadState4selfEv");
unsigned uid(const void*) __asm__("_ZNK7android8hardware14IPCThreadState13getCallingUidEv");
void *self(void){return &caller;} unsigned uid(const void*p){(void)p;return caller;}
extern int selinux_check_access(const char*,const char*,const char*,const char*,void*);
int main(int argc,char**argv){if(argc!=4)return 2;caller=(unsigned)strtoul(argv[1],0,10);
int result=selinux_check_access("u:r:kernel:s0","ignored",argv[2],argv[3],0);
printf("%d %d\\n",result,errno);return 0;}
''')
        cls.binary=cls.root/'caller'
        subprocess.run(['cc','-rdynamic','-o',str(cls.binary),str(cls.root/'caller.c'),
                        str(cls.root/'original.so')],check=True)
        cls.hidden=cls.root/'hidden'
        subprocess.run(['cc','-o',str(cls.hidden),str(cls.root/'caller.c'),str(cls.root/'original.so')],check=True)

    @classmethod
    def tearDownClass(cls):cls.temp.cleanup()

    def request(self,uid,object_class='hwservice_manager',permission='find'):
        result=subprocess.run([self.binary,str(uid),object_class,permission],check=True,capture_output=True,text=True,
            env=dict(os.environ,LD_PRELOAD=str(self.module)))
        return tuple(map(int,result.stdout.split()))

    def test_only_trusted_system_uids_can_add_find_and_list(self):
        for uid in (0,1000,1001,1013,1041,1047):
            for permission in ('add','find','list'):
                with self.subTest(uid=uid,permission=permission):self.assertEqual(self.request(uid,permission=permission)[0],0)
        for uid in (1,1002,1021,2000,65534,10000,4294967295):
            for permission in ('add','find','list'):
                with self.subTest(uid=uid,permission=permission):self.assertEqual(self.request(uid,permission=permission),(-1,13))

    def test_other_classes_delegate_to_original_policy(self):
        self.assertEqual(self.request(0,'file','read')[0],42)
        self.assertEqual(self.request(10000,'service_manager','find')[0],42)

    def test_unrecognised_permission_is_denied_even_for_root(self):
        for permission in ('get','addanything','','transfer'):
            self.assertEqual(self.request(0,permission=permission),(-1,13))

    def test_missing_binder_identity_fails_closed(self):
        result=subprocess.run([self.hidden,'0','hwservice_manager','add'],check=True,capture_output=True,text=True,
            env=dict(os.environ,LD_PRELOAD=str(self.module)))
        self.assertEqual(result.stdout.strip(),'-1 13')

    def test_production_module_does_not_override_other_processes(self):
        result=subprocess.run([self.binary,'0','hwservice_manager','add'],check=True,capture_output=True,text=True,
            env=dict(os.environ,LD_PRELOAD=str(self.production)))
        self.assertEqual(int(result.stdout.split()[0]),42)
