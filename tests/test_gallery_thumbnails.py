"""Real codec thumbnail geometry plus private, bounded and invalidated caches."""
from contextlib import redirect_stdout
import re
import importlib.machinery
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PIL import Image

ROOT=Path(__file__).resolve().parents[1]
M=importlib.machinery.SourceFileLoader('gallery_thumbnails_tests',os.environ.get('FLIP_MEDIA_SOURCE',str(ROOT/'build/rootfs-overlay/usr/local/sbin/flip-media'))).load_module()
TOKEN='a'*32

class GalleryThumbnails(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);M.CACHE=self.root/'cache';M.ROOT=self.root/'Phone';M.ROOT.mkdir()
        # the tests' decoder, run directly (media_parser's FLIP_FFMPEG); on the phone flip-hookd runs the parser
        self.env=patch.dict(os.environ,FLIP_FFMPEG='/usr/bin/ffmpeg');self.env.start();self.addCleanup(self.env.stop)
    def run_batch(self,*paths,side=70):
        output=io.StringIO()
        with redirect_stdout(output):M.thumbnails(TOKEN,[str(p) for p in paths],side)
        return [row.split('\t') for row in output.getvalue().splitlines()]
    def source(self,name='photo.png',size=(140,70),rotation=None):
        image=Image.new('RGB',size,'red')
        if size[0]>size[1]:image.paste('blue',(size[0]//2,0,size[0],size[1]))
        else:image.paste('blue',(0,size[1]//2,size[0],size[1]))
        path=self.root/name
        if rotation:
            exif=Image.Exif();exif[274]=rotation;image.save(path,exif=exif)
        else:image.save(path)
        return path
    def pixels(self,row):
        self.assertEqual(row[2],'0');path=Path(row[1]);self.assertEqual(path.stat().st_size,70*70*4)
        self.assertEqual(path.stat().st_mode&0o777,0o600)
        return Image.frombytes('RGBA',(70,70),path.read_bytes(),'raw','BGRA')
    def test_landscape_is_centre_cropped_without_letterboxing(self):
        image=self.pixels(self.run_batch(self.source())[0])
        self.assertEqual(image.getpixel((5,35)),(255,0,0,255))
        self.assertEqual(image.getpixel((65,35)),(0,0,255,255))
        self.assertEqual((M.CACHE/TOKEN).stat().st_mode&0o777,0o700)
    def test_portrait_is_centre_cropped(self):
        image=self.pixels(self.run_batch(self.source(size=(70,140)))[0])
        self.assertEqual(image.getpixel((35,5)),(255,0,0,255))
        self.assertEqual(image.getpixel((35,65)),(0,0,255,255))
    def test_jpeg_exif_rotation_is_applied_before_crop(self):
        image=self.pixels(self.run_batch(self.source('rotated.jpg',rotation=6))[0])
        top=image.getpixel((35,5));bottom=image.getpixel((35,65))
        self.assertGreater(top[0],220);self.assertLess(top[2],40)
        self.assertGreater(bottom[2],220);self.assertLess(bottom[0],40)
    def test_cache_hit_does_not_run_another_decoder(self):
        source=self.source();first=self.run_batch(source)
        with patch.object(M,'convert',side_effect=AssertionError('cached image decoded again')):
            self.assertEqual(self.run_batch(source),first)
    def test_source_change_invalidates_even_when_mtime_is_preserved(self):
        source=self.source();first=self.run_batch(source);original=source.stat()
        Image.new('RGB',(140,70),'green').save(source)
        os.utime(source,ns=(original.st_atime_ns,original.st_mtime_ns))
        second=self.run_batch(source);self.assertNotEqual(first[0][1],second[0][1]);self.pixels(second[0])
    def test_partial_cache_is_regenerated_and_failed_image_does_not_stop_batch(self):
        source=self.source();first=self.run_batch(source);Path(first[0][1]).write_bytes(b'partial')
        bad=self.root/'broken.jpg';bad.write_bytes(b'not an image')
        rows=self.run_batch(bad,source);self.assertEqual(rows[0][2],'1');self.pixels(rows[1])
        self.assertFalse(list((M.CACHE/TOKEN).glob('*.tmp')))
    def test_cache_symlink_is_replaced_without_writing_its_target(self):
        source=self.source();row=self.run_batch(source)[0];output=Path(row[1]);output.unlink()
        target=self.root/'preserve';target.write_bytes(b'preserve');output.symlink_to(target)
        self.pixels(self.run_batch(source)[0]);self.assertEqual(target.read_bytes(),b'preserve')
    def test_token_batch_and_page_limits(self):
        with self.assertRaises(ValueError):M.thumbnails('../outside',['anything'])
        with self.assertRaises(ValueError):M.thumbnails(TOKEN,['anything']*13)
        with self.assertRaises(ValueError):M.listing('images',str(self.root),0,True,51)
        with self.assertRaises(ValueError):M.listing('images',str(self.root),-1)
    def test_thumbnail_cache_is_bounded(self):
        source=self.source();row=self.run_batch(source)[0];directory=Path(row[1]).parent
        for i in range(70):
            file=directory/f'thumb-{i:032x}.bgra';file.write_bytes(bytes(70*70*4));os.utime(file,ns=(1,1))
        self.pixels(self.run_batch(source)[0]);self.assertLessEqual(len(list(directory.glob('thumb-*.bgra'))),64)
    def test_grid_pages_preserve_three_column_rows_and_total(self):
        for i in range(60):(M.ROOT/f'{i:03d}.jpg').write_bytes(b'fixture')
        def listing(offset):
            output=io.StringIO()
            with redirect_stdout(output):M.listing('images',str(M.ROOT),offset,True,48)
            return [row.split('\t') for row in output.getvalue().splitlines()]
        first=listing(0);second=listing(48)
        self.assertEqual(len(first),49);self.assertEqual(first[0][2],'1');self.assertEqual(first[0][4],'60')
        self.assertEqual(len(second),13);self.assertEqual(second[0][2],'0');self.assertEqual(second[0][4],'60')

    def test_inline_size_has_distinct_private_cache_and_bounded_storage(self):
        source=self.source();small=self.run_batch(source)[0];large=self.run_batch(source,side=140)[0]
        self.assertEqual(large[2],'0');self.assertNotEqual(small[1],large[1])
        self.assertEqual(Path(large[1]).stat().st_size,140*140*4)
        self.assertEqual(Path(large[1]).stat().st_mode&0o777,0o600)
        self.assertEqual(Path(small[1]).stat().st_size,70*70*4)
        directory=Path(large[1]).parent
        for i in range(20):
            file=directory/f'thumb-{i:032x}.bgra';file.write_bytes(bytes(140*140*4));os.utime(file,ns=(1,1))
        self.run_batch(source,side=140)
        self.assertLessEqual(len(list(directory.glob('thumb-*.bgra'))),16)
        with self.assertRaises(ValueError):M.thumbnails(TOKEN,[str(source)],side=4096)


class SongPictures(unittest.TestCase):
    """The picture a song holds (ID3 APIC, MP4 covr, Vorbis picture block) through the same worker and cache, with
    the host decoder and, when built, the phone's own (build/tools/flip-ffmpeg under qemu-user)."""
    DECODERS=[d for d in ('/usr/bin/ffmpeg',str(ROOT/'build/tools/flip-ffmpeg')) if os.path.exists(d)]
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);M.CACHE=self.root/'cache';M.ROOT=self.root/'Phone';M.ROOT.mkdir()
        self.env=patch.dict(os.environ,FLIP_FFMPEG='/usr/bin/ffmpeg');self.env.start();self.addCleanup(self.env.stop)
        import subprocess,base64,struct
        run=lambda *a:subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-y',*a],check=True)
        Image.new('RGB',(300,300),'red').save(self.root/'cover.jpg');Image.new('RGB',(64,64),'blue').save(self.root/'cover.png')
        run('-f','lavfi','-i','sine=d=1','-c:a','libmp3lame',str(self.root/'plain.mp3'))
        run('-i',str(self.root/'plain.mp3'),'-i',str(self.root/'cover.jpg'),'-map','0','-map','1','-c','copy','-disposition:v','attached_pic','-id3v2_version','3',str(self.root/'song.mp3'))
        run('-f','lavfi','-i','sine=d=1','-c:a','aac','-f','mp4',str(self.root/'plain.m4a'))
        run('-i',str(self.root/'plain.m4a'),'-i',str(self.root/'cover.png'),'-map','0','-map','1','-c','copy','-disposition:v','attached_pic',str(self.root/'song.m4a'))
        data=(self.root/'cover.jpg').read_bytes()
        block=struct.pack('>II',3,10)+b'image/jpeg'+struct.pack('>I',0)+struct.pack('>IIIII',0,0,24,0,len(data))+data
        run('-f','lavfi','-i','sine=d=1','-c:a','libvorbis','-metadata','METADATA_BLOCK_PICTURE='+base64.b64encode(block).decode(),str(self.root/'song.ogg'))
        damaged=(self.root/'cover.jpg').read_bytes()[:30]+os.urandom(4000)
        body=b'\x00image/jpeg\x00\x03\x00'+damaged;frame=b'APIC'+struct.pack('>I',len(body))+b'\x00\x00'+body;n=len(frame)
        (self.root/'damaged.mp3').write_bytes(b'ID3\x03\x00\x00'+bytes([(n>>21)&127,(n>>14)&127,(n>>7)&127,n&127])+frame+(self.root/'plain.mp3').read_bytes())
        Image.new('RGB',(5000,5000),'green').save(self.root/'huge.jpg',quality=10)
        run('-i',str(self.root/'plain.mp3'),'-i',str(self.root/'huge.jpg'),'-map','0','-map','1','-c','copy','-disposition:v','attached_pic','-id3v2_version','3',str(self.root/'huge.mp3'))
    def batch(self,side,*names):
        output=io.StringIO()
        with redirect_stdout(output):M.thumbnails(TOKEN,[str(self.root/n) for n in names],side)
        return [row.split('\t') for row in output.getvalue().splitlines()]
    def test_each_container_gives_its_picture_at_row_and_now_playing_sizes(self):
        for decoder in self.DECODERS:
            os.environ['FLIP_FFMPEG']=decoder
            for side in (40,120):
                rows=self.batch(side,'song.mp3','song.m4a','song.ogg','plain.mp3')
                colours={'song.mp3':(255,0,0),'song.m4a':(0,0,255),'song.ogg':(255,0,0)}
                for row in rows[:3]:
                    self.assertEqual(row[2],'0',(decoder,side,row));self.assertEqual(Path(row[1]).stat().st_size,side*side*4)
                    pixel=Image.frombytes('RGBA',(side,side),Path(row[1]).read_bytes(),'raw','BGRA').getpixel((side//2,side//2))
                    want=colours[Path(row[0]).name]
                    self.assertTrue(all(abs(a-b)<40 for a,b in zip(pixel,want)),(decoder,row[0],pixel))
                self.assertEqual(rows[3][2],'1',decoder)                # no picture: the designed fallback
    def test_damaged_and_huge_pictures_are_bounded_and_alone(self):
        import time
        for decoder in self.DECODERS:
            os.environ['FLIP_FFMPEG']=decoder;started=time.monotonic()
            rows=self.batch(40,'damaged.mp3','huge.mp3','song.mp3')
            self.assertLess(time.monotonic()-started,30,decoder)
            for row in rows[:2]:                                         # whatever decodes within the bounds, never a stall
                self.assertIn(row[2],('0','1'),decoder)
                if row[2]=='0':self.assertEqual(Path(row[1]).stat().st_size,40*40*4)
            self.assertEqual(rows[2][2],'0',decoder)                      # the others are unaffected
            self.assertFalse(list((M.CACHE/TOKEN).glob('*.tmp')))
    def test_other_files_and_sizes_are_refused(self):
        os.environ['FLIP_FFMPEG']='/usr/bin/ffmpeg';(self.root/'notes.txt').write_text('x')
        self.assertEqual(self.batch(40,'notes.txt')[0][2],'1')
        for side in (39,100,4096):
            with self.assertRaises(ValueError):M.thumbnails(TOKEN,[str(self.root/'song.mp3')],side)
    def test_the_sizes_music_asks_for_are_made(self):
        """The interface's tests stand in for flip-media: a size it refuses would show only on the phone."""
        for name,define in (('music.c','NOW_PICTURE'),('outer_card.c','COVER')):
            side=re.search(rf'#define {define} (\d+)',(ROOT/'build/gui'/name).read_text())
            self.assertIn(int(side[1]),M.THUMB_SIDES,define)
    def test_mixed_sizes_share_one_byte_budget(self):
        os.environ['FLIP_FFMPEG']='/usr/bin/ffmpeg';row=self.batch(40,'song.mp3')[0];directory=Path(row[1]).parent
        for i in range(40):
            file=directory/f'thumb-{i:032x}.bgra';file.write_bytes(bytes(120*120*4));os.utime(file,ns=(1+i,1+i))
        self.batch(120,'song.m4a')
        total=sum(p.stat().st_size for p in directory.glob('thumb-*.bgra'))
        self.assertLessEqual(total,M.THUMB_BYTES)
        self.assertTrue(Path(row[1]).exists())                          # the newest stay


class VideoPosters(unittest.TestCase):
    """A video's first frame (a chat bubble's poster) through the same worker and cache, and a 3GPP file (an MMS video,
    part-NN.3gp) called a video by prepare until no picture is found in it; host decoder and, when built, the phone's."""
    DECODERS=SongPictures.DECODERS
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);M.CACHE=self.root/'cache';M.ROOT=self.root/'Phone';M.ROOT.mkdir()
        self.env=patch.dict(os.environ,FLIP_FFMPEG='/usr/bin/ffmpeg');self.env.start();self.addCleanup(self.env.stop)
        import subprocess
        run=lambda *a:subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-y',*a],check=True)
        # red first, then blue: the poster is the first frame, not a later one
        inputs=['-f','lavfi','-i','color=red:s=176x144:r=10:d=0.5','-f','lavfi','-i','color=blue:s=176x144:r=10:d=1']
        frames=['-filter_complex','[0:v][1:v]concat=n=2:v=1[v]','-map','[v]']
        run(*inputs,'-f','lavfi','-i','sine=d=1.5',*frames,'-map','2:a','-c:v','h263','-c:a','aac','-shortest',str(self.root/'part-01.3gp'))
        run(*inputs,*frames,'-c:v','mpeg4',str(self.root/'clip.mp4'))
        run('-f','lavfi','-i','sine=d=1','-c:a','aac','-f','3gp',str(self.root/'sound.3gp'))
    def batch(self,*names):
        output=io.StringIO()
        with redirect_stdout(output):M.thumbnails(TOKEN,[str(self.root/n) for n in names],140)
        return [row.split('\t') for row in output.getvalue().splitlines()]
    def prepare(self,name):
        output=io.StringIO()
        with redirect_stdout(output):M.prepare(str(self.root/name),TOKEN)
        return output.getvalue().rstrip('\n').split('\t')
    def test_a_video_gives_its_first_frame_and_sound_alone_gives_none(self):
        for decoder in self.DECODERS:
            os.environ['FLIP_FFMPEG']=decoder
            rows=self.batch('part-01.3gp','clip.mp4','sound.3gp')
            for row in rows[:2]:
                self.assertEqual(row[2],'0',(decoder,row));self.assertEqual(Path(row[1]).stat().st_size,140*140*4)
                pixel=Image.frombytes('RGBA',(140,140),Path(row[1]).read_bytes(),'raw','BGRA').getpixel((70,70))
                self.assertTrue(pixel[0]>200 and pixel[2]<60,(decoder,row[0],pixel))      # red: the first frame
            self.assertEqual(rows[2][2],'1',decoder)                       # no picture: the play mark stays alone
            self.assertFalse(list((M.CACHE/TOKEN).glob('*.tmp')))
    def test_a_3gpp_video_is_prepared_as_a_video_and_sound_alone_as_sound(self):
        for decoder in self.DECODERS:
            os.environ['FLIP_FFMPEG']=decoder
            kind,image,audio,duration=self.prepare('part-01.3gp')[:4]
            self.assertEqual(kind,'video/3gpp',decoder);self.assertEqual(Path(image).stat().st_size,208*208*4)
            self.assertTrue(audio and int(duration)>0,decoder)
            kind,image,audio,duration=self.prepare('sound.3gp')[:4]
            self.assertEqual((kind,image),('audio/3gpp',''),decoder);self.assertTrue(audio and int(duration)>0,decoder)
            self.assertFalse((M.CACHE/TOKEN/'image.bgra').exists(),decoder)  # the failed frame is not left behind
