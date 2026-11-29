#!/usr/bin/python3 -B
"""Host tests of the on-phone journey runner's judge: the reader (on a drawn screen with every kind of text the
phone shows), whole-word matching, key parsing, the "only my newest files" guard, and that a failure never
prints what was on the screen."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
import journey

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


def screen(big="-58", toast="Photos deleted", focused="Share", secret="Zebra Quartz"):
    """A 240x320 screen as the phone draws one: dark title, a focused (dark) row among rows, a large number at the
    right, a toast, the softkey bar."""
    image = Image.new("RGB", (240, 320), "white")
    draw = ImageDraw.Draw(image)
    small, large = ImageFont.truetype(FONT, 15), ImageFont.truetype(FONT, 28)
    draw.rectangle((0, 0, 240, 40), fill=(17, 24, 39)); draw.text((80, 20), "Options", font=small, fill="white")
    draw.rectangle((4, 44, 236, 86), fill=(27, 36, 51)); draw.text((42, 56), focused, font=small, fill="white")
    draw.text((42, 100), "Details", font=small, fill=(20, 24, 32))
    draw.text((42, 140), secret, font=small, fill=(20, 24, 32))
    draw.text((236 - draw.textlength(big, font=large), 180), big, font=large, fill=(30, 90, 200))
    draw.rounded_rectangle((10, 256, 230, 284), 6, fill=(70, 76, 86)); draw.text((16, 261), toast, font=small, fill="white")
    draw.rectangle((0, 290, 240, 320), fill=(17, 24, 39))
    draw.text((6, 297), "Clear All", font=small, fill="white"); draw.text((200, 297), "Back", font=small, fill="white")
    return image


@unittest.skipUnless(shutil.which("tesseract") and Path(FONT).is_file(), "needs tesseract and DejaVu Sans")
class Reader(unittest.TestCase):
    def test_outline_focus_reads_only_its_bubble_in_both_appearances(self):
        for dark in (False, True):
            image = Image.new("RGB", (240, 320), (14, 18, 23) if dark else "white")
            draw = ImageDraw.Draw(image)
            font = ImageFont.truetype(FONT, 14)
            draw.rounded_rectangle((8, 50, 210, 100), 8, fill=(24, 27, 34) if dark else (232, 238, 246),
                                   outline=(136, 180, 255), width=1)
            draw.text((18, 62), "Cedar message", font=font, fill="white" if dark else "black")
            draw.text((18, 130), "Older message", font=font, fill="white" if dark else "black")
            text = journey.read_focused(image)
            self.assertTrue(journey.shows(text, "Cedar message"))
            self.assertFalse(journey.shows(text, "Older message"))

    def test_actual_dark_menu_focus_excludes_the_dark_blue_fill(self):
        root = Path(__file__).resolve().parents[3]
        path = root / "tools/acceptance/phone-journey/fixtures/focused-calculator-dark.png"
        with Image.open(path) as image:
            self.assertIsNotNone(journey.outlined_choice(image))
            text = journey.read_focused(image)
        self.assertTrue(journey.shows(text, "Calculator"))
        for other in ("Music", "Note", "Recorder"):
            self.assertFalse(journey.shows(text, other), other)

    def test_actual_dark_settings_focus_reads_only_its_row(self):
        root = Path(__file__).resolve().parents[3]
        path = root / "tools/acceptance/phone-journey/fixtures/focused-settings-dark.png"
        with Image.open(path) as image:
            self.assertEqual(len(journey.filled_focus_rows(image)), 1)
            text = journey.read_focused(image)
        self.assertTrue(journey.shows(text, "About phone"))
        for other in ("Security", "Storage", "System", "Call settings"):
            self.assertFalse(journey.shows(text, other), other)

    def test_fill_reader_requires_one_wide_focus_band(self):
        for kind in ("none", "two", "short", "narrow", "159 pixels", "wrong colour"):
            image = Image.new("RGB", (240, 320), (14, 17, 22))
            draw = ImageDraw.Draw(image)
            if kind != "none":
                draw.rectangle((4, 60, 80 if kind == "narrow" else 162 if kind == "159 pixels" else 235,
                                70 if kind == "short" else 100),
                               fill=(39, 54, 80) if kind == "wrong colour" else (38, 53, 79))
            if kind == "two":
                draw.rectangle((4, 150, 235, 194), fill=(38, 53, 79))
            if kind == "two":
                self.assertEqual(len(journey.filled_focus_rows(image)), 2)
                self.assertEqual(journey.read_focused(image), "")
            else:
                self.assertEqual(journey.filled_focus_rows(image), [], kind)
        for fill in ((38, 53, 79), (27, 33, 43)):
            image = Image.new("RGB", (240, 320), "white")
            ImageDraw.Draw(image).rectangle((4, 60, 235, 104), fill=fill)
            self.assertEqual(journey.filled_focus_rows(image), [(0, 60, 240, 105)])

    def test_real_preview_bubble_outline_in_both_appearances(self):
        root = Path(__file__).resolve().parents[3]
        for name in ("14-conversation.png", "54-conversation-dark.png"):
            # Tracked previews combine a doubled main display and the cover. Read only the main at hardware size.
            image = Image.open(root / "docs/ui" / name).crop((0, 0, 480, 640)).resize((240, 320), Image.Resampling.NEAREST)
            self.assertIsNotNone(journey.outlined_choice(image), name)
            text = journey.read_focused(image)
            self.assertTrue(journey.shows(text, "Photo from our walk"), name)
            self.assertFalse(journey.shows(text, "See you at the park"), name)

    def test_outline_reader_refuses_ambiguous_filled_open_and_clipped_shapes(self):
        for kind in ("two", "filled", "underline", "open", "clipped"):
            image = Image.new("RGB", (240, 320), "white")
            draw = ImageDraw.Draw(image)
            blue = (136, 180, 255)
            if kind == "underline":
                draw.line((8, 90, 210, 90), fill=blue)
            else:
                draw.rounded_rectangle((0 if kind == "clipped" else 8, 50, 210, 100), 8,
                                       fill=blue if kind == "filled" else "white", outline=blue)
                if kind == "two":
                    draw.rounded_rectangle((8, 120, 210, 170), 8, fill="white", outline=blue)
                if kind == "open":
                    draw.rectangle((8, 67, 10, 85), fill="white")
            self.assertIsNone(journey.outlined_choice(image), kind)

    def test_reads_every_kind_of_text(self):
        text = journey.read(screen())
        self.assertEqual(journey.seen(text, ["Options", "Share", "Details", "-58", "Photos deleted", "Clear All", "Back"]), [])
        self.assertEqual(journey.seen(text, ["Rename", "42", "Erase"]), ["Rename", "42", "Erase"])   # and not what is not there

    def test_a_short_count_on_a_real_phone_screen(self):
        """The confirmation "Delete calls?" / "1 call" as the phone drew it (no private data on it): whole-page
        passes read "lcall" or "tcall"; the line read alone gives "1 call"."""
        screen = Image.open(Path(__file__).resolve().parent / "testdata/confirm-1-call.png")
        text = journey.read(screen)
        for words in ("Delete calls?", "1 call", "Delete", "Cancel"):
            self.assertTrue(journey.shows(text, words), words)
        self.assertFalse(journey.shows(text, "2 calls"))

    def test_test_words_are_read_back_as_written(self):
        self.assertTrue(all(len(word) <= 5 for word in journey.WORDS)); self.assertEqual(len(set(journey.WORDS)), 24)
        for _ in range(4):
            text = journey.words()
            self.assertEqual(len(text.split()), 2)
            self.assertTrue(journey.shows(journey.read_focused(screen(focused=f"silent {text}")), f"silent {text}"), text)

    def test_the_focused_row_alone(self):
        focused = journey.read_focused(screen(focused="Use 24-hour format"))
        self.assertTrue(journey.shows(focused, "Use 24-hour format"))
        for elsewhere in ("Options", "Details", "Clear All", "Photos deleted"):   # title, a plain row, the bar, a toast
            self.assertFalse(journey.shows(focused, elsewhere), elsewhere)
        self.assertTrue(journey.shows(journey.read_focused(screen(focused="PIN")), "PIN"))   # a short label alone
        choice = Image.new("RGB", (240, 320), "white")                              # an open drop-down: accent blue
        draw = ImageDraw.Draw(choice); small = ImageFont.truetype(FONT, 15)
        draw.text((30, 226), "Light", font=small, fill=(20, 24, 32))
        draw.rectangle((18, 248, 222, 284), fill=(10, 88, 202)); draw.text((30, 258), "Dark", font=small, fill="white")
        focused = journey.read_focused(choice)
        self.assertTrue(journey.shows(focused, "Dark")); self.assertFalse(journey.shows(focused, "Light"))

    def test_expect_waits_fails_and_never_prints_the_screen(self):
        phone = journey.Phone.__new__(journey.Phone)
        phone.steps = []
        phone.screen = lambda: screen()
        phone.expect("Options", "Share", absent=("Rename",), timeout=0)
        self.assertEqual(phone.steps, ["saw 'Options', 'Share'"])
        with self.assertRaises(journey.JourneyError) as failure:
            phone.expect("Delete photos?", absent=("Details",), timeout=0)
        message = str(failure.exception)
        self.assertIn("not seen: 'Delete photos?'", message); self.assertIn("still shown: 'Details'", message)
        self.assertNotIn("Zebra", message); self.assertNotIn("Quartz", message)


class Shows(unittest.TestCase):
    def test_a_lone_one_read_as_l(self):
        self.assertTrue(journey.shows("message / lattachment / options", "1 attachment"))
        self.assertTrue(journey.shows("1 attachment", "1 attachment"))
        self.assertFalse(journey.shows("11attachment", "1 attachment"))       # still not inside a longer number
        self.assertFalse(journey.shows("2 attachments", "1 attachment"))
        self.assertFalse(journey.shows("halt", "1"))                           # nor inside a word
        self.assertTrue(journey.shows("x = 142", "= 142"))                     # other numbers as before
        self.assertFalse(journey.shows("x = 142", "42"))


class Files(unittest.TestCase):
    def phone(self):
        phone = journey.Phone.__new__(journey.Phone)

        def ssh(command, **_):                      # the phone's shell, here; a failing command refuses as on the phone
            r = subprocess.run(["sh", "-c", command], capture_output=True, text=True)
            if r.returncode:
                raise journey.JourneyError(f"the phone refused: {command.split()[0]}")
            return r.stdout
        phone.ssh = ssh
        return phone

    def test_a_folder_not_made_yet_is_empty_and_a_listing_that_fails_still_stops(self):
        # Found on a fresh install: Phone storage exists only once an app saves, and every journey that listed it
        # stopped with "the phone refused: ls".
        with tempfile.TemporaryDirectory() as d:
            phone = self.phone()
            self.assertEqual(phone.files(f"{d}/Note"), [])
            os.mkdir(f"{d}/Note")
            for name in ("b.txt", "a.txt"):
                open(f"{d}/Note/{name}", "w").close()
            self.assertEqual(sorted(phone.files(f"{d}/Note")), ["a.txt", "b.txt"])
            os.chmod(f"{d}/Note", 0)                    # there but unreadable: not "empty"
            try:
                if os.geteuid():
                    with self.assertRaises(journey.JourneyError):
                        phone.files(f"{d}/Note")
            finally:
                os.chmod(f"{d}/Note", 0o700)


class PhotosLeft(unittest.TestCase):
    def phone(self, folder):
        phone = journey.Phone.__new__(journey.Phone)
        phone.photos_taken, phone.commands = ["Photo_1.jpg", "Photo_2.jpg", "bad name;rm"], []
        phone.files = lambda path: list(folder)
        phone.ssh = lambda command, **_: phone.commands.append(command) or ""
        return phone

    def test_only_the_journeys_own_photos_still_there_are_removed(self):
        phone = self.phone(["Photo_0.jpg", "Photo_2.jpg", "bad name;rm"])
        self.assertEqual(phone.photos_left(), 1)
        self.assertEqual(phone.commands, [f"cd {journey.Phone.CAMERA} && rm -f -- Photo_2.jpg"])

    def test_nothing_left_nothing_run(self):
        phone = self.phone(["Photo_0.jpg"])
        self.assertEqual(phone.photos_left(), 0)
        self.assertEqual(phone.commands, [])


class Judge(unittest.TestCase):
    def test_whole_words_only(self):
        text = journey.normal("= 42\n142\n4.25\n1,234,567,890\n−58")
        self.assertTrue(journey.shows("= 42", "42")); self.assertTrue(journey.shows("=42", "= 42"))
        self.assertFalse(journey.shows("142", "42")); self.assertFalse(journey.shows("4.25", "4.2"))
        self.assertFalse(journey.shows("42.5", "42")); self.assertFalse(journey.shows("3.42", "42"))
        self.assertTrue(journey.shows(text, "1,234,567,890")); self.assertFalse(journey.shows(text, "234,567"))
        self.assertTrue(journey.shows(journey.normal("−58"), "-58"))
        self.assertTrue(journey.shows("delete photos? 2 photos", "2 photos")); self.assertFalse(journey.shows("12 photos", "2 photos"))

    def test_keys(self):
        self.assertEqual(journey.parse_keys("28:900,6 108"), [(28, 0.9), (6, 0.35), (108, 0.35)])
        for bad in ("x", "28:", "28:fast", "9999", "-1"):
            with self.assertRaises(ValueError):
                journey.parse_keys(bad)
        self.assertEqual([journey.digit(c) for c in "1590"], [2, 6, 10, 11])

    def test_page_shade_tells_light_from_dark(self):
        self.assertGreater(journey.page_shade(screen()), 200)
        self.assertLess(journey.page_shade(Image.new("RGB", (240, 320), (17, 24, 39))), 60)

    def test_gallery_day_text(self):
        block = journey.gallery_section("2026-11-20", "10:00", "10:02", "note", [("The list", "list", "a-main.png")])
        self.assertIn("| The list | ![list](a-main.png) |", block)
        day = journey.gallery_insert("", block)                                        # an empty day: its introduction
        self.assertTrue(day.startswith(journey.DAY_INTRO)); self.assertIn("journey `note`", day)
        again = journey.gallery_insert(day, block.replace("note", "alarm"))
        self.assertEqual(again.count(journey.DAY_INTRO), 1)
        self.assertLess(again.index("synthetic data"), again.index("journey `alarm`"))     # under the introduction
        self.assertLess(again.index("journey `alarm`"), again.index("journey `note`"))     # newest first
        written = "Hand-written.\n\n### 19:07 · long texts\n\n| a | b |\n"
        mixed = journey.gallery_insert(written, block)
        self.assertTrue(mixed.startswith("Hand-written.\n\n### 10:00–10:02 · on-phone journey `note`"))
        self.assertTrue(mixed.endswith("### 19:07 · long texts\n\n| a | b |\n"))       # nothing older is touched
        gone = journey.gallery_remove(again, "alarm")
        self.assertNotIn("journey `alarm`", gone); self.assertIn("journey `note`", gone)
        self.assertEqual(journey.gallery_remove(day, "note"), "")                       # only the introduction left: no day
        self.assertEqual(journey.gallery_remove(mixed, "note"), written)                # hand-written text as it was

    def test_publish_puts_marked_screens_and_their_section_in_the_gallery(self):
        import json, shutil as sh, tempfile
        with tempfile.TemporaryDirectory(prefix="journey-gallery-") as tmp:
            repo = Path(tmp)
            (repo / "tools").mkdir(); (repo / "screenshots").mkdir(); (repo / "docs").mkdir()
            sh.copy(journey.TOOLS / "screenshots-index.py", repo / "tools/screenshots-index.py")
            (repo / "README.md").write_text(""); (repo / "STATUS.md").write_text("")
            (repo / "screenshots/curated.json").write_text(json.dumps({"2026-11-18": "By hand.\n"}))
            phone = journey.Phone.__new__(journey.Phone)
            phone.folder, phone.publishing, phone.published = repo, True, []
            phone.last = repo / "shot.png"; screen().save(phone.last)
            phone.publish("the-list", "The list"); phone.publish("the-list", "again"); phone.publish("empty", "Empty")
            self.assertEqual([label for _, label, _, _ in phone.published], ["the-list", "empty"])   # a label once
            tools, gallery = journey.TOOLS, journey.GALLERY
            journey.TOOLS, journey.GALLERY = repo / "tools", repo / "screenshots"
            try:
                self.assertEqual(journey.publish(phone, "screen_lock", "10:00:00", "10:02:00"), 2)
            finally:
                journey.TOOLS, journey.GALLERY = tools, gallery
            pictures = sorted(p.name for p in (repo / "screenshots").glob("*.png"))
            self.assertEqual(len(pictures), 2)
            self.assertTrue(all("-journey-screen-lock-" in name and name.endswith("-main.png") for name in pictures))
            readme = (repo / "screenshots/README.md").read_text()
            self.assertIn("on-phone journey `screen_lock`: PASS", readme); self.assertIn("| The list | ![the-list](", readme)
            self.assertEqual(sum(readme.count(name) for name in pictures), 2)              # each shown once, no auto block
            self.assertIn("## 2026-11-18\n\nBy hand.", readme)                              # the older day untouched

    def test_publish_refuses_bad_labels_and_keeps_nothing_unless_asked(self):
        phone = journey.Phone.__new__(journey.Phone)
        phone.publishing, phone.published, phone.last = False, [], None
        phone.publish("the-list", "The list")
        self.assertEqual(phone.published, [])
        for label, caption in (("The List", "x"), ("a_b", "x"), ("ok", "a | b"), ("ok", "two\nlines")):
            with self.assertRaises(ValueError):
                phone.publish(label, caption)

    def test_only_my_newest_files(self):
        old = ["Photo_20261116_1.jpg", "Photo_20261117_2.jpg"]
        new = ["Photo_20261120_3.jpg", "Photo_20261120_4.jpg"]
        self.assertEqual(journey.only_newest(old, old + new, 2), new)
        with self.assertRaises(journey.JourneyError):          # one fewer than made
            journey.only_newest(old, old + new[:1], 2)
        with self.assertRaises(journey.JourneyError):          # an old file went missing meanwhile
            journey.only_newest(old, old[:1] + new, 2)
        with self.assertRaises(journey.JourneyError):          # a new file that is not the newest: not ours to tick
            journey.only_newest(old, old + ["Photo_20261115_0.jpg", new[0]], 2)
        self.assertEqual(journey.only_newest([], new, 2), new)


if __name__ == "__main__":
    unittest.main()
