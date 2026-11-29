"""Run the actual ARM GUI: import requires confirmation and respects Back/Home."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which('qemu-arm') and shutil.which('arm-linux-gnueabihf-gcc'), 'ARM tools required')
class ContactsUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        subprocess.run(['make', '-s', '-C', str(ROOT/'build/gui'), '-j4'], check=True)
        snapshot=tempfile.TemporaryDirectory(prefix='flip-contacts-binary-');cls.addClassCleanup(snapshot.cleanup)
        cls.binary=Path(snapshot.name)/'flip-ui';shutil.copy2(ROOT/'build/gui/flip-ui',cls.binary)

    def render(self, keys, filename='Contacts.vcf', content=b'BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Example\r\nTEL:+15550100001\r\nEND:VCARD\r\n', saved=False):
        with tempfile.TemporaryDirectory(prefix='flip-contacts-ui-') as temp:
            root=Path(temp); files=root/'files';files.mkdir();(files/filename).write_bytes(content)
            mock=root/'mock';mock.mkdir();(mock/'flip-contacts.preview').write_text('2 cards: 1 new, 1 already saved\n')
            (mock/'flip-contacts.import').write_text('1 imported, 2 contacts\n')
            # the dial policy asks flip-modemd whether a number is an emergency candidate before dialling
            (mock/'flip-modemd').write_text('{"candidate":false,"ecc":false}\n')
            contacts=root/'contacts';contacts.write_text('FLIPCONTACTS 1\nN 2\nC 1\t0\tExample\t\t\tm:+15550100001\n' if saved else 'FLIPCONTACTS 1\nN 1\n')
            mountinfo=root/'mounts';mountinfo.touch()
            env=dict(os.environ,FLIPUI_FAKEFB=str(root/'fb'),FLIPUI_FAKEFB1=str(root/'outer'),
                FLIP_CONTACTS=str(contacts),FLIP_FILE_ROOT=str(files),FLIP_FILE_MOUNTS=str(mountinfo),
                FLIPUI_MOCK=str(mock),FLIPUI_JOB_LOG=str(root/'jobs'),FLIPUI_EVENTS=str(root/'events'),
                FLIPUI_MOCK_DELAY_MS='100',FLIPUI_KEYSCRIPT=keys,FLIPUI_EXIT_AFTER='4')
            result=subprocess.run(['qemu-arm',str(self.binary)],env=env,capture_output=True,timeout=7)
            self.assertEqual(result.returncode,0,result.stderr.decode())
            return (root/'jobs').read_text() if (root/'jobs').exists() else '',contacts.read_text()

    def test_contacts_import_preview_then_cancel_never_imports(self):
        trace,book=self.render('138:150,139:150,108:150,28:150,28:150,28:400,48:150')
        self.assertIn('flip-contacts preview ',trace)
        self.assertNotIn('flip-contacts import ',trace)
        self.assertEqual(book,'FLIPCONTACTS 1\nN 1\n')

    def test_import_requires_ok_and_ignores_duplicate_confirmation(self):
        trace,_=self.render('138:150,139:150,108:150,28:150,28:150,28:400,28:0,28:0,28:150')
        self.assertEqual(trace.count('flip-contacts import '),1)

    def test_home_during_preview_does_not_import_or_access_destroyed_page(self):
        trace,_=self.render('138:150,139:150,108:150,28:150,28:150,28:0,116:150')
        self.assertIn('flip-contacts preview ',trace)
        self.assertNotIn('flip-contacts import ',trace)

    def test_files_vcard_opens_same_preview(self):
        trace,_=self.render('28:150,6:150,28:150,28:150,28:400')
        self.assertIn('flip-contacts preview ',trace)
        self.assertNotIn('flip-contacts import ',trace)

    def test_vcard_extension_alone_does_not_trigger_import(self):
        trace,_=self.render('28:150,6:150,28:150,28:150,28:400',content=b'not a vCard\n')
        self.assertNotIn('flip-contacts preview ',trace)
        self.assertNotIn('flip-contacts import ',trace)

    def test_unknown_file_shows_details_without_running_any_handler(self):
        trace,_=self.render('28:150,6:150,28:150,28:150,28:400',filename='unknown.bin',content=b'\x00\xffbinary')
        self.assertNotIn('flip-media prepare ',trace)
        self.assertNotIn('flip-contacts ',trace)

    def test_recognized_image_dispatches_to_media_viewer(self):
        trace,_=self.render('28:150,6:150,28:150,28:150,28:400',filename='image.png',content=b'\x89PNG\r\n\x1a\nsynthetic')
        self.assertIn('flip-media prepare ',trace)

    def test_misnamed_image_does_not_start_decoder(self):
        trace,_=self.render('28:150,6:150,28:150,28:150,28:400',filename='image.png',content=b'plain text')
        self.assertNotIn('flip-media prepare ',trace)

    def test_edit_then_call_uses_saved_number_after_book_refresh(self):
        trace,book=self.render('138:150,28:150,139:150,108:150,108:150,28:150,108:150,48:150,11:150,28:150,231:150',saved=True)   # Options: Send message, Share, Edit
        self.assertIn('m:+15550100000',book)
        self.assertIn("flip-call dial +15550100000",trace)   # an argument list: no quoting

    def test_delete_then_new_does_not_pop_contacts_page(self):
        trace,book=self.render('138:150,28:150,139:150,108:150,108:150,108:150,108:150,108:150,28:150,139:150,139:150,28:150',saved=True)   # ..., Set ringtone, Route to voicemail, Delete
        self.assertNotIn('C 1\t',book)
        self.assertNotIn('flip-call dial ',trace)

    def test_set_ringtone_is_stored_and_back_to_default(self):
        # Options: Send message, Share, Edit, Set ringtone (stock menu_set_ring_tone); the picker: Default, tones, None
        ringtone='138:150,28:150,139:150,108:150,108:150,108:150,28:400'
        trace,book=self.render(ringtone+',108:150,108:150,28:400',saved=True)        # the second tone
        self.assertIn('R 1\t2\n',book)
        self.assertIn('C 1\t0\tExample',book)                                     # the contact itself unchanged
        trace,book=self.render(ringtone+',108:150,108:150,108:150,108:150,28:400',saved=True)   # None: silent
        self.assertIn('R 1\t255\n',book)
        trace,book=self.render(ringtone+',28:400',saved=True)                          # Default: no R line at all
        self.assertNotIn('R 1',book)

    def test_delete_default_ok_never_deletes_and_preserves_contact(self):
        trace,book=self.render('138:150,28:150,139:150,108:150,108:150,108:150,108:150,108:150,28:150,28:150,48:150',saved=True)
        self.assertIn('C 1\t0\tExample',book)
        self.assertNotIn('flip-call dial ',trace)
