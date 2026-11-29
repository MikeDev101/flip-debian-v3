"""python3 -I tools/test_ui_clip_lint.py  (synthetic 480x640 pages; needs Pillow)"""
import importlib.util
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

spec = importlib.util.spec_from_file_location("clip", Path(__file__).with_name("ui-clip-lint.py"))
clip = importlib.util.module_from_spec(spec); spec.loader.exec_module(clip)


def page(draw_rows, background=255):
    im = Image.new("L", (760, 640), background)
    d = ImageDraw.Draw(im)
    d.rectangle((0, 580, 479, 639), fill=14)                       # softkey bar
    draw_rows(d)
    f = tempfile.NamedTemporaryFile(suffix=".png", delete=False); im.save(f.name); return f.name


class Clip(unittest.TestCase):
    def test_complete_rows_are_clean(self):
        self.assertFalse(clip.clipped(page(lambda d: [d.text((20, y), "Complete row", fill=0) for y in (100, 200, 300, 520)])))

    def test_row_cut_by_the_bar_is_reported_in_light_and_dark(self):
        self.assertTrue(clip.clipped(page(lambda d: d.text((20, 562), "Morgan Chen cut", fill=0))))
        self.assertTrue(clip.clipped(page(lambda d: d.text((20, 562), "Morgan Chen cut", fill=240), background=17)))

    def test_photo_reaching_the_bar_is_not_a_list(self):
        def photo(d):
            for x in range(0, 480, 4): d.line((x, 80, x, 579), fill=(x * 7) % 255)
        self.assertFalse(clip.clipped(page(photo, background=0)))

    def test_divider_line_alone_is_not_text(self):
        self.assertFalse(clip.clipped(page(lambda d: d.line((8, 568, 470, 568), fill=200))))


if __name__ == "__main__":
    unittest.main()
