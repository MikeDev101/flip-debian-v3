"""python3 -I tools/test_ui_softkey_lint.py"""
import importlib.util
import sys
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("lint", Path(__file__).with_name("ui-softkey-lint.py"))
lint = importlib.util.module_from_spec(spec); spec.loader.exec_module(lint)


class Rules(unittest.TestCase):
    def test_owner_incoming_call_order(self):
        self.assertTrue(any("Answer" in m for m in lint.check("Decline", "Silence", "Answer")))
        self.assertEqual(lint.check("Decline", "Answer", "Silence"), [])

    def test_primary_on_left_with_empty_centre(self):
        self.assertTrue(lint.check("Connect", "", "Back"))
        self.assertTrue(lint.check("Test", "", None))
        self.assertEqual(lint.check("", "Connect", "Back"), [])
        self.assertEqual(lint.check("Options", "", "Back"), [])

    def test_reply_belongs_on_centre(self):
        self.assertTrue(any("Reply" in m for m in lint.check("Reply", "Open", "Back")))
        self.assertEqual(lint.check("Options", "Reply", "Back"), [])
        self.assertEqual(lint.check("History", "Call", "Back"), [])
        self.assertEqual(lint.check("Options", "Send", "Back"), [])

    def test_right_key_and_duplicates_and_banned_words(self):
        self.assertTrue(any("right key" in m for m in lint.check("New", "Open", "Options")))
        self.assertTrue(any("same thing" in m for m in lint.check("Delete", "Cancel", "Back")))
        self.assertTrue(any("two keys" in m for m in lint.check("Open", "Open", "Back")))
        self.assertTrue(any("Toggle" in m for m in lint.check("", "Toggle", "Back")))
        self.assertTrue(any("Off" in m for m in lint.check("Off", "Connect", "Back")))
        self.assertEqual(lint.check("Delete", "", "Cancel"), [])            # destructive stays off the centre key
        self.assertEqual(lint.check("", "Save", "Erase"), [])                # backspace word on the right in a field

    def test_unknown_fields_are_not_guessed(self):
        self.assertEqual(lint.check(None, "Open", None), [])
        self.assertEqual(lint.check("Clear all", "Open", None), [])

    def test_parsing_both_forms_and_opt_out(self):
        text = ('p->sk_left = "Reply"; p->sk_mid = "Open"; p->sk_right = "Back";\n'
                'page_set_softkeys(p, "Off", "Connect", "Back");\n'
                'p->sk_left = "Test"; p->sk_mid = ""; /* softkey-lint: ok hardware test page */\n'
                'page_set_softkeys(p,"",p->sk_mid,p->sk_right);\n'
                'void page_set_softkeys(page_t *p, const char *l, const char *m, const char *r);\n')
        self.assertEqual(sorted(lint.triples(text), key=lambda t: t[0]),
                         [(1, {"Reply"}, {"Open"}, {"Back"}), (2, {"Off"}, {"Connect"}, {"Back"}),
                          (4, {""}, None, None)])

    def test_multi_line_conditional_call_screen(self):
        text = ('\tpage_set_softkeys(call_page, ringing ? "Decline" : call_speaker ? "Receiver" : "Speaker",\n'
                '\t\t\tringing ? ring_silenced ? "" : "Silence" : call_muted ? "Unmute" : "Mute",\n'
                '\t\t\tcall_state < 0 ? "Back" : ringing ? "Answer" : "End");\n')
        ((number, left, mid, right),) = lint.triples(text)
        self.assertEqual((number, right), (1, {"Back", "Answer", "End"}))
        messages = lint.check(left, mid, right)
        self.assertTrue(any('"Answer" is not on the centre' in m for m in messages))
        self.assertTrue(any('right key is "Answer"' in m for m in messages))
        fixed = lint.check({"Decline", "Mute", "Unmute"}, {"Answer", "Speaker", "Receiver"}, {"Silence", "End", "Back", ""})
        self.assertEqual(fixed, [])

    def test_conditional_field_and_contacts_right_key(self):
        text = ('p->sk_left = c->thread ? "Reply" : "New"; p->sk_mid = "Open"; p->sk_right = "Back";\n'
                'page_set_softkeys(p,"New",shown ? "Open":"", "Options");\n')
        first, second = sorted(lint.triples(text), key=lambda t: t[0])
        self.assertTrue(any("Reply" in m for m in lint.check(*first[1:])))
        self.assertTrue(any('right key is "Options"' in m for m in lint.check(*second[1:])))


class Menus(unittest.TestCase):
    def test_options_menu_centre_key(self):
        text = ('    page_t *p=page_push("Options");if(!p)return;lv_obj_t *list=page_list(p);\n'
                '    list_item(p,list,0,"Play",f,NULL);\n'
                '    page_set_softkeys(p,"","Open","Back");\n}\n'
                'static void b(void){\n'
                '    page_t *p=page_push("Wi-Fi options");\n'
                '    page_set_softkeys(p,"","Select","Back");\n}\n'
                'static void c(void){\n'
                '    page_t *p=page_push("Options");lv_obj_t *list=page_list(p);\n'
                '    list_item(p,list,0,"Edit",f,NULL);\n}\n')
        self.assertEqual([n for n, _ in lint.menus(text)], [1, 10])


if __name__ == "__main__":
    unittest.main()
