"""Unit tests for shortcut conflict detection. Run with: python3 -m unittest discover -s tests

These only use the pure helpers (fake gsettings readers), so they need no display and never
read or write the real gsettings.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from glasstoys import shortcuts  # noqa: E402
from glasstoys.modules.emoji_picker import EmojiPicker  # noqa: E402


def fake_ibus(values):
    return lambda key: values.get(key)


class IbusBindingTests(unittest.TestCase):
    def test_stock_ibus_hotkeys(self):
        got = shortcuts.ibus_bindings(fake_ibus({"hotkey": ["<Super>period", "<Super>semicolon"],
                                                 "unicode-hotkey": ["<Control><Shift>u"]}))
        self.assertEqual(got, {"<Super>period": "IBus: emoji input",
                               "<Super>semicolon": "IBus: emoji input",
                               "<Shift><Control>u": "IBus: Unicode input"})

    def test_normalises_aliases_and_skips_blanks(self):
        got = shortcuts.ibus_bindings(fake_ibus({"hotkey": ["<Mod4>period", "", "<Primary><Super>e"],
                                                 "unicode-hotkey": None}))
        self.assertEqual(set(got), {"<Super>period", "<Control><Super>e"})

    def test_missing_keys(self):
        self.assertEqual(shortcuts.ibus_bindings(fake_ibus({})), {})

    def test_accels_accepts_a_single_string(self):
        self.assertEqual(shortcuts.accels("<Super>period"), ["<Super>period"])
        self.assertEqual(shortcuts.accels(["<Super>period", "<Mod4>period"]), ["<Super>period"])
        self.assertEqual(shortcuts.accels(None), [])


class DefaultClashTests(unittest.TestCase):
    wanted = {"emoji_picker.open": ("Emoji", "<Super>period", "emoji_picker", "open"),
              "ocr.open": ("OCR", "<Shift><Super>o", "ocr", "open"),
              "awake.toggle": ("Awake", "<Super>v", "awake", "toggle")}
    system = {"<Super>period": "IBus: emoji input", "<Super>v": "Custom: clipshelf"}

    def test_default_that_clashes_is_skipped(self):
        kept, skipped = shortcuts.drop_default_clashes(self.wanted, {"emoji_picker.open", "ocr.open"},
                                                       self.system)
        self.assertEqual(set(kept), {"ocr.open", "awake.toggle"})
        self.assertEqual(skipped, [("emoji_picker.open", "<Super>period", "IBus: emoji input")])

    def test_user_chosen_accel_is_kept(self):
        kept, skipped = shortcuts.drop_default_clashes(self.wanted, set(), self.system)
        self.assertEqual(kept, self.wanted)
        self.assertEqual(skipped, [])


class EmojiDefaultTests(unittest.TestCase):
    def test_default_is_not_an_ibus_or_glasstoys_key(self):
        (action,) = EmojiPicker.actions
        accel = shortcuts.normalize(action.default)
        stock_ibus = shortcuts.ibus_bindings(fake_ibus({"hotkey": ["<Super>period", "<Super>semicolon"],
                                                        "unicode-hotkey": ["<Control><Shift>u"]}))
        self.assertNotIn(accel, stock_ibus)
        from glasstoys.modules import load_all
        others = [shortcuts.normalize(a.default) for m in load_all() for a in m.actions
                  if a.default and m is not EmojiPicker]
        self.assertNotIn(accel, others)


if __name__ == "__main__":
    unittest.main()
