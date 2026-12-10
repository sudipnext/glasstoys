"""Unit tests for the pure-Python parts of GlassToys. Run with: python3 -m unittest discover -s tests"""

import datetime
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from glasstoys import calc, colors, transforms  # noqa: E402


class CalcTests(unittest.TestCase):
    def ev(self, expr):
        return calc.format_number(calc.evaluate(expr))

    def test_arithmetic(self):
        self.assertEqual(self.ev("2+2*3"), "8")
        self.assertEqual(self.ev("2^10"), "1024")
        self.assertEqual(self.ev("(1+2)(3+4)"), "21")
        self.assertEqual(self.ev("1,000,000/4"), "250,000")

    def test_functions_and_constants(self):
        self.assertEqual(self.ev("sqrt(256)"), "16")
        self.assertEqual(self.ev("logn(8,2)"), "3")
        self.assertEqual(self.ev("root(27,3)"), "3")
        self.assertEqual(self.ev("5!"), "120")
        self.assertEqual(self.ev("sin(pi/2)"), "1")
        self.assertEqual(self.ev("15% of 80"), "12")

    def test_rejects_unsafe_code(self):
        for bad in ("__import__('os')", "open('x')", "().__class__", "9**99999", "firefox"):
            with self.assertRaises(calc.CalcError):
                calc.evaluate(bad)

    def test_division_by_zero(self):
        with self.assertRaises(calc.CalcError):
            calc.evaluate("1/0")

    def test_units(self):
        v, unit = calc.convert("10 km to mi")
        self.assertAlmostEqual(v, 6.2137, places=3)
        v, _ = calc.convert("100 f to c")
        self.assertAlmostEqual(v, 37.7778, places=3)
        v, _ = calc.convert("1 GiB in MB")
        self.assertAlmostEqual(v, 1073.741824)
        self.assertIsNone(calc.convert("10 km to kg"))

    def test_bases(self):
        self.assertEqual(calc.base_convert("255 to hex"), [("Hex", "0xff")])
        self.assertIn(("Decimal", "255"), calc.base_convert("0xff"))
        self.assertIsNone(calc.base_convert("255"))


class ColorTests(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(colors.format_color("HEX", 10, 132, 255), "#0A84FF")
        self.assertEqual(colors.format_color("RGB", 10, 132, 255), "rgb(10, 132, 255)")
        self.assertEqual(colors.format_color("HSL", 255, 0, 0), "hsl(0, 100%, 50%)")
        self.assertEqual(colors.format_color("CMYK", 0, 0, 0), "cmyk(0%, 0%, 0%, 100%)")
        self.assertEqual(colors.format_color("DECIMAL", 1, 0, 0), "65536")

    def test_custom_format(self):
        self.assertEqual(colors.custom_format("#%ReX%GrX%BlX", 255, 128, 0), "#FF8000")
        self.assertEqual(colors.custom_format("rgb(%Re, %Gr, %Bl)", 1, 2, 3), "rgb(1, 2, 3)")
        self.assertEqual(colors.custom_format("%Ref", 255, 0, 0), "1.00")

    def test_names_and_contrast(self):
        self.assertEqual(colors.color_name(255, 0, 0), "Red")
        self.assertEqual(colors.color_name(30, 144, 255), "Dodger Blue")
        self.assertAlmostEqual(colors.contrast((0, 0, 0), (255, 255, 255)), 21.0, places=1)
        self.assertEqual(colors.wcag_grade(4.6), "AA")

    def test_lab(self):
        l, a, b = colors.rgb_to_lab(255, 255, 255)
        self.assertAlmostEqual(l, 100, places=1)
        self.assertAlmostEqual(a, 0, places=1)

    def test_parse_hex(self):
        self.assertEqual(colors.parse_hex("#fff"), (255, 255, 255))
        self.assertEqual(colors.parse_hex("0A84FF"), (10, 132, 255))
        self.assertIsNone(colors.parse_hex("nope"))


class TransformTests(unittest.TestCase):
    def test_html_to_markdown(self):
        md = transforms.html_to_markdown('<h2>Hi</h2><p>A <b>bold</b> <a href="https://x.y">link</a>.</p>'
                                         '<ul><li>one</li><li>two</li></ul>')
        self.assertIn("## Hi", md)
        self.assertIn("**bold**", md)
        self.assertIn("[link](https://x.y)", md)
        self.assertIn("- one\n- two", md)

    def test_html_table(self):
        md = transforms.html_to_markdown("<table><tr><th>A</th><th>B</th></tr><tr><td>1</td><td>2</td></tr></table>")
        self.assertIn("| A   | B   |", md)
        self.assertIn("| 1   | 2   |", md)

    def test_to_json(self):
        self.assertEqual(json.loads(transforms.to_json("name,age\nAnn,31")), [{"name": "Ann", "age": 31}])
        self.assertEqual(json.loads(transforms.to_json("[db]\nport=5432")), {"db": {"port": 5432}})
        self.assertEqual(json.loads(transforms.to_json("a: 1\nb:\n  - x\n  - y")), {"a": 1, "b": ["x", "y"]})
        self.assertEqual(json.loads(transforms.to_json('<r k="v"><i>1</i><i>2</i></r>')),
                         {"r": {"@k": "v", "i": [1, 2]}})

    def test_cases(self):
        self.assertEqual(transforms.camel_case("hello big World"), "helloBigWorld")
        self.assertEqual(transforms.snake_case("HelloWorldFoo"), "hello_world_foo")
        self.assertEqual(transforms.kebab_case("Hello World"), "hello-world")
        self.assertEqual(transforms.title_case("the lord of the rings"), "The Lord of the Rings")

    def test_lines_and_encoding(self):
        self.assertEqual(transforms.unique_lines("a\nb\na"), "a\nb")
        self.assertEqual(transforms.sort_lines("b\nA\nc"), "A\nb\nc")
        self.assertEqual(transforms.b64_decode(transforms.b64_encode("héllo")), "héllo")
        self.assertEqual(transforms.url_decode(transforms.url_encode("a b&c")), "a b&c")
        self.assertEqual(transforms.json_minify('{ "a": [1, 2] }'), '{"a":[1,2]}')

    def test_html_to_text(self):
        self.assertEqual(transforms.html_to_text("<p>Hi <b>there</b></p><p>Bye</p>"), "Hi there\n\nBye")


class AwakeTests(unittest.TestCase):
    def test_parse_when(self):
        from glasstoys.modules.awake import parse_when
        now = datetime.datetime(2026, 11, 29, 12, 0)
        self.assertEqual(parse_when("18:30", now), datetime.datetime(2026, 11, 29, 18, 30))
        self.assertEqual(parse_when("09:00", now), datetime.datetime(2026, 11, 30, 9, 0))
        self.assertEqual(parse_when("2026-12-24 09:15", now), datetime.datetime(2026, 12, 24, 9, 15))
        self.assertIsNone(parse_when("whenever", now))


class EmojiTests(unittest.TestCase):
    def test_search(self):
        from glasstoys import emoji_data
        self.assertGreater(len(emoji_data.catalogue()), 1000)
        names = [e.name for e in emoji_data.search("rocket")]
        self.assertEqual(names[0], "rocket")
        self.assertTrue(emoji_data.search("happy"))      # matches keywords, not just names

    def test_fast_parse_matches_unpack(self):
        import gi
        gi.require_version("Gtk", "3.0")
        from gi.repository import Gio, GLib, Gtk  # noqa: F401  (Gtk registers the resource)
        from glasstoys import emoji_data
        data = Gio.resources_lookup_data("/org/gtk/libgtk/emoji/en.data", 0)
        v = GLib.Variant.new_from_bytes(GLib.VariantType("a(ausasu)"), data, False)
        want = [(list(c), n, list(k), g) for c, n, k, g in v.unpack() if g != 2]
        got = [(e.base, e.name, e.keywords, e.group) for e in emoji_data._parse_gtk_data(v)]
        self.assertEqual(got, want)


class BackdropTests(unittest.TestCase):
    def test_backdrop_rect(self):
        from unittest import mock
        from glasstoys import capture
        with mock.patch.object(capture, "screen_size", return_value=(1920, 1080)):
            # padded by the blur's reach and snapped outward to the 1/4-scale pixel grid
            self.assertEqual(capture.backdrop_rect(701, 302, 416, 470, pad=96), (604, 204, 612, 664))
            # clipped to the screen
            self.assertEqual(capture.backdrop_rect(5, 5, 400, 300, pad=96), (0, 0, 504, 404))
            self.assertEqual(capture.backdrop_rect(1510, 770, 410, 310, pad=96), (1412, 672, 508, 408))


class PaletteTests(unittest.TestCase):
    def test_fuzzy(self):
        from glasstoys.modules.command_palette import fuzzy
        self.assertGreater(fuzzy("fire", "Firefox"), fuzzy("fire", "Bonfire tools"))
        self.assertGreater(fuzzy("vsc", "Visual Studio Code"), 0)
        self.assertEqual(fuzzy("zzz", "Firefox"), 0)


class ShortcutTests(unittest.TestCase):
    def test_normalize(self):
        from glasstoys.shortcuts import normalize
        self.assertEqual(normalize("<Super><Shift>C"), "<Shift><Super>c")
        self.assertEqual(normalize("<Primary><Alt>v"), "<Control><Alt>v")
        self.assertEqual(normalize(""), "")


if __name__ == "__main__":
    unittest.main()
