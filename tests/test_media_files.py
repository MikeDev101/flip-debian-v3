"""Private media selection and atomic Save, independent of installed codecs."""
from contextlib import redirect_stdout
import importlib.machinery
import io
import os
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
M = importlib.machinery.SourceFileLoader('media_file_tests', str(ROOT/'build/rootfs-overlay/usr/local/sbin/flip-media')).load_module()
sys.path.insert(0, str(ROOT/'tools/platform/atomic-file'))
import flip_atomic


class MediaFiles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name); M.ROOT = self.root/'Phone'; M.ROOT.mkdir(mode=0o700)

    def output(self, operation, *args):
        out = io.StringIO()
        with redirect_stdout(out): operation(*args)
        return out.getvalue()

    def test_images_filter_files_and_preserve_folders(self):
        (M.ROOT/'Pictures').mkdir(); (M.ROOT/'photo.png').write_bytes(b'png')
        (M.ROOT/'clip.mp4').write_bytes(b'mp4')
        out = self.output(M.listing, 'images', str(M.ROOT), 0)
        self.assertIn('photo.png', out); self.assertIn('Pictures', out)
        self.assertNotIn('clip.mp4', out)

    def test_selection_cannot_escape_through_a_symlink(self):
        (M.ROOT/'escape').symlink_to(self.root)
        out = self.output(M.listing, 'files', str(M.ROOT), 0)
        self.assertNotIn('escape', out)
        with self.assertRaises(ValueError): M.listing('files', str(self.root), 0)

    def test_gallery_newest_order_and_default_file_order(self):
        old=M.ROOT/'a.jpg';new=M.ROOT/'z.jpg';old.write_bytes(b'old');new.write_bytes(b'new')
        os.utime(old,ns=(1_000_000_000,1_000_000_000));os.utime(new,ns=(2_000_000_000,2_000_000_000))
        default=self.output(M.listing,'images',str(M.ROOT),0)
        latest=self.output(M.listing,'images',str(M.ROOT),0,True)
        self.assertLess(default.index('a.jpg'),default.index('z.jpg'))
        self.assertLess(latest.index('z.jpg'),latest.index('a.jpg'))

    def test_first_gallery_open_creates_private_empty_camera_folder(self):
        path=M.ROOT/'DCIM'/'Camera'
        out=self.output(M.listing,'images',str(path),0,True)
        self.assertTrue(path.is_dir());self.assertEqual(path.stat().st_mode&0o777,0o700)
        self.assertIn('meta',out);self.assertNotIn('image/',out)

    def test_neighbors_crosses_gallery_pages_in_the_same_newest_order(self):
        photos=[]
        for i in range(65):
            photo=M.ROOT/f'photo-{i:02d}.jpg';photo.write_bytes(b'image')
            os.utime(photo,ns=((i+1)*1_000_000_000,)*2);photos.append(photo)
        (M.ROOT/'folder').mkdir();(M.ROOT/'note.txt').write_text('not an image')
        row=self.output(M.neighbors,str(photos[17]),'gallery').rstrip('\n').split('\t')
        self.assertEqual(row[1:4],['neighbors','48','65'])
        self.assertEqual(row[4:],[str(photos[18]),str(photos[16])])
        first=self.output(M.neighbors,str(photos[-1]),'gallery').rstrip('\n').split('\t')
        last=self.output(M.neighbors,str(photos[0]),'gallery').rstrip('\n').split('\t')
        self.assertEqual(first[4],'');self.assertEqual(last[5],'')

    def test_neighbors_matches_files_bytewise_case_order(self):
        paths=[]
        for name in ('z.jpg','a.jpg','A.jpg','É.jpg','é.jpg'):
            path=M.ROOT/name;path.write_bytes(b'image');paths.append(path)
        names=sorted(paths,key=lambda path:(os.fsencode(path.name).lower(),os.fsencode(path.name)))
        for i,path in enumerate(names):
            row=self.output(M.neighbors,str(path),'files').rstrip('\n').split('\t')
            self.assertEqual(row[2:4],[str(i+1),'5'])
            self.assertEqual(row[4],str(names[i-1]) if i else '')
            self.assertEqual(row[5],str(names[i+1]) if i+1<len(names) else '')

    def test_neighbors_handles_escaped_names_and_refuses_outside_missing_or_nonimages(self):
        path=M.ROOT/'photo\tback\\name.jpg';path.write_bytes(b'image')
        other=M.ROOT/'second.jpg';other.write_bytes(b'image')
        row=self.output(M.neighbors,str(path),'files')
        self.assertIn('photo\\tback\\\\name.jpg',row)
        outside=self.root/'outside.jpg';outside.write_bytes(b'private')
        (M.ROOT/'escape.jpg').symlink_to(outside)
        with self.assertRaises(ValueError):M.neighbors(str(M.ROOT/'escape.jpg'),'gallery')
        with self.assertRaises(OSError):M.neighbors(str(M.ROOT/'missing.jpg'),'gallery')
        text=M.ROOT/'note.txt';text.write_text('note')
        with self.assertRaises(ValueError):M.neighbors(str(text),'files')
        with self.assertRaises(ValueError):M.neighbors(str(path),'other')

    def test_neighbors_keeps_the_selected_internal_alias_in_its_collection(self):
        target=M.ROOT/'target.jpg';target.write_bytes(b'image')
        alias=M.ROOT/'alias.jpg';alias.symlink_to(target)
        row=self.output(M.neighbors,str(alias),'files').rstrip('\n').split('\t')
        self.assertEqual(row[0],str(alias))
        self.assertEqual(row[2:4],['1','2'])
        self.assertEqual(row[4:6],['',str(target)])

    def test_save_is_private_and_does_not_overwrite(self):
        source = self.root/'source.bin'; source.write_bytes(b'first')
        self.output(M.save, str(source), 'note.bin')
        source.write_bytes(b'second'); self.output(M.save, str(source), 'note.bin')
        target = M.ROOT/'Downloads'
        self.assertEqual((target/'note.bin').read_bytes(), b'first')
        self.assertEqual((target/'note (1).bin').read_bytes(), b'second')
        self.assertEqual((target/'note.bin').stat().st_mode & 0o777, 0o600)
        self.assertEqual(list(target.glob('.flip-save-*')), [])

    def test_save_can_finish_after_original_is_deleted(self):
        source = self.root/'original.png'; source.write_bytes(b'attachment bytes')
        fd = os.open(source, os.O_RDONLY); source.unlink()
        self.output(M.save, str(source), 'saved.png', fd)
        self.assertEqual((M.ROOT/'Downloads/saved.png').read_bytes(), b'attachment bytes')

    def test_interrupted_copy_never_publishes_a_partial_file(self):
        source = self.root/'source'; source.write_bytes(b'original')
        def broken(src, dst, length):
            dst.write(b'partial'); raise OSError('storage error')
        with patch.object(M.shutil, 'copyfileobj', broken), self.assertRaises(OSError):
            M.save(str(source), 'saved.bin')
        self.assertEqual(list((M.ROOT/'Downloads').iterdir()), [])
        self.assertEqual(source.read_bytes(), b'original')

    def test_filename_is_bounded_by_bytes_and_stays_in_downloads(self):
        source = self.root/'source'; source.write_bytes(b'payload')
        self.output(M.save, str(source), '../' + '語'*200 + '.png')
        files = list((M.ROOT/'Downloads').iterdir())
        self.assertEqual(len(files), 1)
        self.assertLessEqual(len(files[0].name.encode()), 200)
        self.assertEqual(files[0].suffix, '.png')

    def test_select_all_lists_every_photo_of_the_folder_and_no_folder(self):
        album = M.ROOT/'DCIM'; album.mkdir(); (album/'Sub').mkdir(); (album/'clip.mp4').write_bytes(b'v')
        for i in range(60):
            photo = album/f'p{i:02d}.jpg'; photo.write_bytes(b'j'); os.utime(photo, ns=(i*10**9, i*10**9))
        rows = [line.split('\t') for line in self.output(M.selection, str(album), 100).splitlines()]
        self.assertEqual(rows[0][1:5], ['meta', '0', '0', '60'])                     # all of them, none left out
        self.assertEqual(len(rows), 61); self.assertEqual(rows[1][3], 'p59.jpg')       # newest first, as the grid
        self.assertTrue(all(row[1] == 'image/jpeg' for row in rows[1:]))               # no folder, no video
        rows = [line.split('\t') for line in self.output(M.selection, str(album), 48).splitlines()]
        self.assertEqual(rows[0][1:5], ['meta', '1', '0', '60']); self.assertEqual(len(rows), 49)   # more: said
        for bad in (0, 101):
            with self.assertRaises(ValueError): M.selection(str(album), bad)
        with self.assertRaises(ValueError): M.selection(str(self.root), 100)           # outside the media roots
        (M.ROOT/'.favourites').write_text(str(album/'p03.jpg') + '\n')          # the store: one path a line
        rows = [line.split('\t') for line in self.output(M.selection, '', 100, True).splitlines()]
        self.assertEqual(rows[0][1:5], ['meta', '0', '0', '1']); self.assertEqual(rows[1][3], 'p03.jpg')


class Favourites(unittest.TestCase):
    """Mark/Remove as favourite and the favourites view (stock JrdGallery)."""
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix='flip-favourites-build-')
        cls.lib = Path(cls.build.name)/'atomic.so'
        subprocess.run(['cc', '-shared', '-fPIC', '-Wall', '-Wextra', '-Werror', '-o', str(cls.lib),
                        str(ROOT/'tools/platform/atomic-file/flip_atomic.c')], check=True)
        cls.saved = (flip_atomic._native, os.environ.get('FLIP_ATOMIC_LIBRARY'))
        os.environ['FLIP_ATOMIC_LIBRARY'] = str(cls.lib); flip_atomic._native = None

    @classmethod
    def tearDownClass(cls):
        flip_atomic._native = cls.saved[0]
        if cls.saved[1] is None: os.environ.pop('FLIP_ATOMIC_LIBRARY', None)
        else: os.environ['FLIP_ATOMIC_LIBRARY'] = cls.saved[1]
        cls.build.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name); M.ROOT = self.root/'Phone'; M.ROOT.mkdir(mode=0o700)
        self.photos = []
        for i, name in enumerate(('old.jpg', 'mid.png', 'new.jpg')):
            path = M.ROOT/name; path.write_bytes(name.encode()); os.utime(path, ns=((i+1)*10**9,)*2)
            self.photos.append(path)

    def run_quiet(self, operation, *args):
        out = io.StringIO()
        with redirect_stdout(out): result = operation(*args)
        return result, out.getvalue()

    def listed(self):
        return [line.split('\t')[3] for line in self.run_quiet(M.favourites_listing, 0)[1].splitlines()[1:]]

    def test_mark_list_newest_first_and_remove(self):
        self.assertEqual(self.listed(), [])                                   # none yet: no file needed
        for path in self.photos[:1] + self.photos[2:]:
            result, out = self.run_quiet(M.favourite, str(path), 'on')
            self.assertEqual(result, 0); self.assertEqual(out.split('\t')[1:3], ['favourite', '1'])
        self.run_quiet(M.favourite, str(self.photos[0]), 'on')               # twice: still once
        self.assertEqual(self.listed(), ['new.jpg', 'old.jpg'])
        self.assertEqual(M.favourites_file().stat().st_mode & 0o777, 0o600)
        self.run_quiet(M.favourite, str(self.photos[2]), 'off')
        self.assertEqual(self.listed(), ['old.jpg'])
        meta = self.run_quiet(M.favourites_listing, 0)[1].splitlines()[0].split('\t')
        self.assertEqual(meta[1:5], ['meta', '0', '0', '1'])

    def test_deleted_photo_leaves_the_view_and_the_file(self):
        for path in self.photos: self.run_quiet(M.favourite, str(path), 'on')
        self.photos[1].unlink()
        self.assertEqual(self.listed(), ['new.jpg', 'old.jpg'])               # gone from the view at once
        self.run_quiet(M.favourite, str(self.photos[0]), 'off')
        self.assertEqual(M.favourites_file().read_text(), str(self.photos[2]) + '\n')   # and from the file

    def test_absent_card_keeps_its_favourites(self):
        card = '/media/card-not-inserted/photo.jpg'
        M.favourites_file().write_text(card + '\n')
        self.run_quiet(M.favourite, str(self.photos[0]), 'on')
        self.assertIn(card, M.favourites_file().read_text().splitlines())
        self.assertEqual(self.listed(), ['old.jpg'])

    def test_refuses_what_is_not_a_photo_in_media_and_keeps_the_file(self):
        (M.ROOT/'song.mp3').write_bytes(b'mp3'); outside = self.root/'outside.jpg'; outside.write_bytes(b'jpg')
        self.run_quiet(M.favourite, str(self.photos[0]), 'on')
        before = M.favourites_file().read_bytes()
        for path in (M.ROOT/'song.mp3', outside, M.ROOT/'missing.jpg'):
            with self.assertRaises((ValueError, OSError)): M.favourite(str(path), 'on')
        with patch.object(flip_atomic, 'write_bytes', side_effect=OSError(28, 'full')):
            with self.assertRaises(OSError): self.run_quiet(M.favourite, str(self.photos[2]), 'on')
        self.assertEqual(M.favourites_file().read_bytes(), before)

    def test_favourites_order_for_the_viewer(self):
        for path in self.photos[:1] + self.photos[2:]: self.run_quiet(M.favourite, str(path), 'on')
        out = self.run_quiet(M.neighbors, str(self.photos[0]), 'favourites')[1].rstrip('\n').split('\t')
        self.assertEqual(out[1:], ['neighbors', '2', '2', str(self.photos[2]), ''])
        with self.assertRaises(ValueError): M.neighbors(str(self.photos[1]), 'favourites')   # not a favourite


if __name__ == '__main__':
    unittest.main()
