"""python3 -I tools/test_ui_text_lint.py"""
import importlib.util
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("lint", Path(__file__).with_name("ui-text-lint.py"))
lint = importlib.util.module_from_spec(spec); spec.loader.exec_module(lint)


class Wording(unittest.TestCase):
    def messages(self, text):
        return [(n, literal) for n, literal, _ in lint.findings(text)]

    def test_flags(self):
        text = ('shell_toast("WiFi off");\n'
                'page_t *p = page_push("Wi-Fi options");\n'
                'page_set_softkeys(p, "", "Toggle", "Back");\n'
                'lv_label_set_text_fmt(l, "%s  (%d dBm)", name, level);\n'
                'page_label(row, "On", NULL);\n'
                'lv_label_set_text(l, "From: +15550100100");\n'
                'shell_toast("Too many screens");\n'
                'shell_toast_outcome("WiFi off");\n')
        self.assertEqual([n for n, _ in self.messages(text)], [1, 2, 3, 4, 5, 6, 7, 8])

    def test_clean_text_commands_and_opt_out_pass(self):
        text = ('shell_toast("Wi-Fi off");\n'
                'page_push("Options");\n'
                'job_run("flip-wifi down", NULL, NULL);\n'
                'page_label(p->root, "Online", NULL);\n'
                'shell_toast("WiFi off"); /* text-lint: ok quoted vendor name */\n'
                'snprintf(path, sizeof path, "/run/wifi options");\n')
        self.assertEqual(self.messages(text), [])


if __name__ == "__main__":
    unittest.main()
