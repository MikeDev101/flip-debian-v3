"""Actual ARM/LVGL pixels: Zoom changes scale, pan moves it, Fit restores it."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from PIL import Image

ROOT=Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which('qemu-arm'),'ARM emulator required')
class PhotoZoom(unittest.TestCase):
    def test_zoom_pan_and_fit_are_real_pixel_changes(self):
        subprocess.run(['make','-s','-C',str(ROOT/'build/gui'),'-j4'],check=True)
        with tempfile.TemporaryDirectory(prefix='flip-photo-test-') as temp:
            root=Path(temp)
            subprocess.run(['python3',str(ROOT/'tools/ui-preview-fixtures.py'),str(root)],check=True)
            binary=root/'flip-ui';shutil.copy2(ROOT/'build/gui/flip-ui',binary)
            base='30:300,28:300,28:500'
            def render(name,keys):
                fb=root/name
                env=dict(os.environ,FLIPUI_FAKEFB=str(fb),FLIPUI_FAKEFB1=str(root/(name+'-outer')),
                    FLIPUI_MOCK=str(root/'mock'),FLIP_CONTACTS=str(root/'contacts'),
                    FLIPUI_EVENTS=str(root/'events'),FLIPUI_KEYSCRIPT=keys,
                    FLIPUI_THEME='light',FLIPUI_EXIT_AFTER='4')
                subprocess.run(['qemu-arm',str(binary)],env=env,
                    stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,check=True,timeout=9)
                out=fb.with_suffix('.png')
                subprocess.run(['python3',str(ROOT/'tools/fb2png.py'),str(fb),str(out),
                    'xres=240 yres=320 xvirt=256 yvirt=960 xoff=0 yoff=0 bpp=32 line=1024 r=0/8 g=8/8 b=16/8 a=24/8'],check=True)
                return Image.open(out).convert('RGB').crop((4,42,236,288))
            fitted=render('fit',base)
            zoomed=render('zoom',base+',28:350')
            panned=render('pan',base+',28:350,106:350')
            restored=render('restored',base+',28:350,106:350,28:350')
            def blue_count(im):
                pixels=im.load()
                return sum(pixels[x,y]==(136,180,255) for y in range(im.height) for x in range(im.width))
            self.assertGreater(blue_count(fitted),1000)
            self.assertGreater(blue_count(zoomed),blue_count(fitted)*1.5)
            self.assertNotEqual(zoomed.tobytes(),panned.tobytes())
            self.assertEqual(fitted.tobytes(),restored.tobytes())
