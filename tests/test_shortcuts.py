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

    def test_ibus_clash_is_bound_anyway(self):
        kept, skipped = shortcuts.drop_default_clashes(self.wanted, {"emoji_picker.open", "awake.toggle"},
                                                       self.system, allowed={"<Super>period"})
        self.assertEqual(set(kept), {"emoji_picker.open", "ocr.open"})
        self.assertEqual(skipped, [("awake.toggle", "<Super>v", "Custom: clipshelf")])


class FreeFromIbusTests(unittest.TestCase):
    stock = {"hotkey": ["<Super>period", "<Super>semicolon"], "unicode-hotkey": ["<Control><Shift>u"]}

    def test_removes_only_the_colliding_accel(self):
        self.assertEqual(shortcuts.without_accel(self.stock["hotkey"], "<Super>period"), ["<Super>semicolon"])

    def test_matches_aliases(self):
        self.assertEqual(shortcuts.without_accel(["<Mod4>period", "<Super>semicolon"], "<Super>period"),
                         ["<Super>semicolon"])

    def test_unrelated_accel_leaves_list_alone(self):
        self.assertEqual(shortcuts.without_accel(self.stock["hotkey"], "<Super>e"), self.stock["hotkey"])

    def test_keys_holding(self):
        get = fake_ibus(self.stock)
        self.assertEqual(shortcuts.ibus_keys_holding("<Super>period", get), ["hotkey"])
        self.assertEqual(shortcuts.ibus_keys_holding("<Shift><Control>u", get), ["unicode-hotkey"])
        self.assertEqual(shortcuts.ibus_keys_holding("<Super>e", get), [])
        self.assertEqual(shortcuts.ibus_keys_holding("", get), [])

    def test_already_freed(self):
        get = fake_ibus({"hotkey": ["<Super>semicolon"]})
        self.assertEqual(shortcuts.ibus_keys_holding("<Super>period", get), [])

    @unittest.skipUnless(shortcuts.have_schema(shortcuts.IBUS_EMOJI), "IBus not installed")
    def test_free_from_ibus_on_memory_backend(self):
        # A child process with GSETTINGS_BACKEND=memory starts from the schema defaults and
        # never writes the real dconf database.
        import subprocess
        code = ("from glasstoys import shortcuts as s; from gi.repository import Gio; "
                "g = Gio.Settings.new(s.IBUS_EMOJI); g.set_strv('hotkey', ['<Super>period', '<Super>semicolon']); "
                "print(s.free_from_ibus('<Super>period'), g.get_strv('hotkey'), s.free_from_ibus('<Super>period'))")
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        out = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True,
                             env={**os.environ, "GSETTINGS_BACKEND": "memory"}, check=True).stdout
        self.assertEqual(out.strip(), "['hotkey'] ['<Super>semicolon'] []")


class EmojiDefaultTests(unittest.TestCase):
    def test_default_is_super_period(self):
        (action,) = EmojiPicker.actions
        self.assertEqual(shortcuts.normalize(action.default), "<Super>period")

    def test_default_is_not_another_glasstoys_key(self):
        (action,) = EmojiPicker.actions
        accel = shortcuts.normalize(action.default)
        from glasstoys.modules import load_all
        others = [shortcuts.normalize(a.default) for m in load_all() for a in m.actions
                  if a.default and m is not EmojiPicker]
        self.assertNotIn(accel, others)


if __name__ == "__main__":
    unittest.main()
