"""Real C conversion: orientation, planar/interleaved strides and rejection."""
from pathlib import Path
import ctypes as C
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
class Plane(C.Structure):
    _fields_=[('data',C.POINTER(C.c_uint8)),('size',C.c_size_t),('row',C.c_size_t),('pixel',C.c_size_t)]

class CameraPixels(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory(prefix='flip-camera-pixels-')
        target=Path(cls.temp.name)/'pixels.so'
        subprocess.run(['cc','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',
                        str(ROOT/'build/tools/flip-camera-pixels.c'),'-o',str(target)],check=True)
        cls.lib=C.CDLL(str(target));cls.convert=cls.lib.fcam_yuv420_rotate90
        cls.convert.argtypes=[C.POINTER(Plane),C.c_uint,C.c_uint,C.POINTER(C.c_uint32),C.c_size_t]
    @classmethod
    def tearDownClass(cls):cls.temp.cleanup()
    def planes(self,values=(0,40,80,120,160,180,220,255),chroma=(128,128)):
        y=(C.c_uint8*12)(*values[:4],99,99,*values[4:],99,99)
        cb=(C.c_uint8*4)(chroma[0],99,chroma[0],99)
        cr=(C.c_uint8*4)(chroma[1],99,chroma[1],99)
        self.storage=(y,cb,cr)
        return (Plane*3)(Plane(y,12,6,1),Plane(cb,4,4,2),Plane(cr,4,4,2))
    def test_clockwise_rotation_preserves_every_pixel_and_padding(self):
        planes=self.planes();output=(C.c_uint32*10)(*[0xdeadbeef]*10)
        self.assertEqual(self.convert(planes,4,2,output,8),0)
        self.assertEqual([x&255 for x in output[:8]],[160,0,180,40,220,80,255,120])
        self.assertEqual(list(output[8:]),[0xdeadbeef]*2)
    def test_bt601_red_and_chroma_plane_order(self):
        planes=self.planes((76,)*8,(85,255));output=(C.c_uint32*8)()
        self.assertEqual(self.convert(planes,4,2,output,8),0)
        for pixel in output:self.assertGreaterEqual((pixel>>16)&255,253);self.assertLessEqual(pixel&65535,0x0202)
    def test_invalid_input_is_rejected_without_writing(self):
        for field,value in [('size',0),('row',0),('row',65537),('pixel',0),('pixel',17)]:
            for index in range(3):
                with self.subTest(field=field,index=index):
                    planes=self.planes();setattr(planes[index],field,value)
                    output=(C.c_uint32*8)(*[0xdeadbeef]*8)
                    self.assertEqual(self.convert(planes,4,2,output,8),-1)
                    self.assertEqual(list(output),[0xdeadbeef]*8)
    def test_dimension_capacity_and_null_checks(self):
        planes=self.planes();output=(C.c_uint32*8)()
        for w,h,n in [(0,2,8),(3,2,8),(4,1,8),(4,2,7),(4098,2,8)]:self.assertEqual(self.convert(planes,w,h,output,n),-1)
        self.assertEqual(self.convert(None,4,2,output,8),-1)
        self.assertEqual(self.convert(planes,4,2,None,8),-1)
    def test_shared_interleaved_chroma_has_the_same_result(self):
        planes=self.planes((128,)*8,(10,240));expected=(C.c_uint32*8)();actual=(C.c_uint32*8)()
        self.assertEqual(self.convert(planes,4,2,expected,8),0)
        chroma=(C.c_uint8*4)(10,240,10,240)
        planes[1]=Plane(chroma,4,4,2)
        planes[2]=Plane(C.cast(C.byref(chroma,1),C.POINTER(C.c_uint8)),3,4,2)
        self.assertEqual(self.convert(planes,4,2,actual,8),0)
        self.assertEqual(list(actual),list(expected))
