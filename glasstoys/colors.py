"""Colour maths and formats for the Color Picker (pure Python, unit-tested)."""

import colorsys
import math
import re

CSS_NAMES = {
    "AliceBlue": "F0F8FF", "AntiqueWhite": "FAEBD7", "Aqua": "00FFFF", "Aquamarine": "7FFFD4", "Azure": "F0FFFF",
    "Beige": "F5F5DC", "Bisque": "FFE4C4", "Black": "000000", "BlanchedAlmond": "FFEBCD", "Blue": "0000FF",
    "BlueViolet": "8A2BE2", "Brown": "A52A2A", "BurlyWood": "DEB887", "CadetBlue": "5F9EA0", "Chartreuse": "7FFF00",
    "Chocolate": "D2691E", "Coral": "FF7F50", "CornflowerBlue": "6495ED", "Cornsilk": "FFF8DC", "Crimson": "DC143C",
    "DarkBlue": "00008B", "DarkCyan": "008B8B", "DarkGoldenRod": "B8860B", "DarkGray": "A9A9A9",
    "DarkGreen": "006400", "DarkKhaki": "BDB76B", "DarkMagenta": "8B008B", "DarkOliveGreen": "556B2F",
    "DarkOrange": "FF8C00", "DarkOrchid": "9932CC", "DarkRed": "8B0000", "DarkSalmon": "E9967A",
    "DarkSeaGreen": "8FBC8F", "DarkSlateBlue": "483D8B", "DarkSlateGray": "2F4F4F", "DarkTurquoise": "00CED1",
    "DarkViolet": "9400D3", "DeepPink": "FF1493", "DeepSkyBlue": "00BFFF", "DimGray": "696969",
    "DodgerBlue": "1E90FF", "FireBrick": "B22222", "FloralWhite": "FFFAF0", "ForestGreen": "228B22",
    "Fuchsia": "FF00FF", "Gainsboro": "DCDCDC", "GhostWhite": "F8F8FF", "Gold": "FFD700", "GoldenRod": "DAA520",
    "Gray": "808080", "Green": "008000", "GreenYellow": "ADFF2F", "HoneyDew": "F0FFF0", "HotPink": "FF69B4",
    "IndianRed": "CD5C5C", "Indigo": "4B0082", "Ivory": "FFFFF0", "Khaki": "F0E68C", "Lavender": "E6E6FA",
    "LavenderBlush": "FFF0F5", "LawnGreen": "7CFC00", "LemonChiffon": "FFFACD", "LightBlue": "ADD8E6",
    "LightCoral": "F08080", "LightCyan": "E0FFFF", "LightGoldenRodYellow": "FAFAD2", "LightGray": "D3D3D3",
    "LightGreen": "90EE90", "LightPink": "FFB6C1", "LightSalmon": "FFA07A", "LightSeaGreen": "20B2AA",
    "LightSkyBlue": "87CEFA", "LightSlateGray": "778899", "LightSteelBlue": "B0C4DE", "LightYellow": "FFFFE0",
    "Lime": "00FF00", "LimeGreen": "32CD32", "Linen": "FAF0E6", "Maroon": "800000", "MediumAquaMarine": "66CDAA",
    "MediumBlue": "0000CD", "MediumOrchid": "BA55D3", "MediumPurple": "9370DB", "MediumSeaGreen": "3CB371",
    "MediumSlateBlue": "7B68EE", "MediumSpringGreen": "00FA9A", "MediumTurquoise": "48D1CC",
    "MediumVioletRed": "C71585", "MidnightBlue": "191970", "MintCream": "F5FFFA", "MistyRose": "FFE4E1",
    "Moccasin": "FFE4B5", "NavajoWhite": "FFDEAD", "Navy": "000080", "OldLace": "FDF5E6", "Olive": "808000",
    "OliveDrab": "6B8E23", "Orange": "FFA500", "OrangeRed": "FF4500", "Orchid": "DA70D6", "PaleGoldenRod": "EEE8AA",
    "PaleGreen": "98FB98", "PaleTurquoise": "AFEEEE", "PaleVioletRed": "DB7093", "PapayaWhip": "FFEFD5",
    "PeachPuff": "FFDAB9", "Peru": "CD853F", "Pink": "FFC0CB", "Plum": "DDA0DD", "PowderBlue": "B0E0E6",
    "Purple": "800080", "RebeccaPurple": "663399", "Red": "FF0000", "RosyBrown": "BC8F8F", "RoyalBlue": "4169E1",
    "SaddleBrown": "8B4513", "Salmon": "FA8072", "SandyBrown": "F4A460", "SeaGreen": "2E8B57",
    "SeaShell": "FFF5EE", "Sienna": "A0522D", "Silver": "C0C0C0", "SkyBlue": "87CEEB", "SlateBlue": "6A5ACD",
    "SlateGray": "708090", "Snow": "FFFAFA", "SpringGreen": "00FF7F", "SteelBlue": "4682B4", "Tan": "D2B48C",
    "Teal": "008080", "Thistle": "D8BFD8", "Tomato": "FF6347", "Turquoise": "40E0D0", "Violet": "EE82EE",
    "Wheat": "F5DEB3", "White": "FFFFFF", "WhiteSmoke": "F5F5F5", "Yellow": "FFFF00", "YellowGreen": "9ACD32",
}


def split_camel(name):
    return re.sub(r"(?<!^)(?=[A-Z])", " ", name)


def srgb_to_linear(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def rgb_to_xyz(r, g, b):
    """r, g, b in 0..255 -> CIE XYZ (D65), each 0..100."""
    rl, gl, bl = (srgb_to_linear(v / 255) for v in (r, g, b))
    x = rl * 0.4124564 + gl * 0.3575761 + bl * 0.1804375
    y = rl * 0.2126729 + gl * 0.7151522 + bl * 0.0721750
    z = rl * 0.0193339 + gl * 0.1191920 + bl * 0.9503041
    return x * 100, y * 100, z * 100


def xyz_to_lab(x, y, z):
    ref = (95.047, 100.0, 108.883)

    def f(t):
        return t ** (1 / 3) if t > 216 / 24389 else (24389 / 27 * t + 16) / 116
    fx, fy, fz = (f(v / r) for v, r in zip((x, y, z), ref))
    return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)


def rgb_to_lab(r, g, b):
    return xyz_to_lab(*rgb_to_xyz(r, g, b))


def lab_to_lch(l, a, b):
    c = math.hypot(a, b)
    h = math.degrees(math.atan2(b, a)) % 360
    return l, c, h


def rgb_to_oklab(r, g, b):
    rl, gl, bl = (srgb_to_linear(v / 255) for v in (r, g, b))
    l = 0.4122214708 * rl + 0.5363325363 * gl + 0.0514459929 * bl
    m = 0.2119034982 * rl + 0.6806995451 * gl + 0.1073969566 * bl
    s = 0.0883024619 * rl + 0.2817188376 * gl + 0.6299787005 * bl
    l_, m_, s_ = (v ** (1 / 3) if v >= 0 else -((-v) ** (1 / 3)) for v in (l, m, s))
    return (0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_,
            1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_,
            0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_)


def delta_e(lab1, lab2):
    return math.dist(lab1, lab2)


_NAME_LABS = None


def color_name(r, g, b):
    """Nearest CSS colour name, e.g. 'Dodger Blue'."""
    global _NAME_LABS
    if _NAME_LABS is None:
        _NAME_LABS = [(n, rgb_to_lab(*(int(h[i:i + 2], 16) for i in (0, 2, 4)))) for n, h in CSS_NAMES.items()]
    lab = rgb_to_lab(r, g, b)
    name = min(_NAME_LABS, key=lambda nl: delta_e(nl[1], lab))[0]
    return split_camel(name)


def to_hsl(r, g, b):
    h, l, s = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
    return h * 360, s * 100, l * 100


def to_hsv(r, g, b):
    h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
    return h * 360, s * 100, v * 100


def to_hwb(r, g, b):
    h, s, v = to_hsv(r, g, b)
    w = (1 - s / 100) * v
    bl = 100 - v
    return h, w, bl


def to_cmyk(r, g, b):
    if (r, g, b) == (0, 0, 0):
        return 0, 0, 0, 100
    rp, gp, bp = r / 255, g / 255, b / 255
    k = 1 - max(rp, gp, bp)
    return tuple(round((1 - c - k) / (1 - k) * 100) for c in (rp, gp, bp)) + (round(k * 100),)


def to_hsi(r, g, b):
    rp, gp, bp = r / 255, g / 255, b / 255
    i = (rp + gp + bp) / 3
    s = 0 if i == 0 else 1 - min(rp, gp, bp) / i
    num = 0.5 * ((rp - gp) + (rp - bp))
    den = math.sqrt((rp - gp) ** 2 + (rp - bp) * (gp - bp))
    h = 0 if den == 0 else math.degrees(math.acos(max(-1, min(1, num / den))))
    if bp > gp:
        h = 360 - h
    return h, s * 100, i * 100


def ncol(r, g, b):
    h, w, bl = to_hwb(r, g, b)
    letters = "RYGCBM"
    seg = int(h // 60) % 6
    return f"{letters[seg]}{round((h % 60) / 60 * 100)}, {round(w)}%, {round(bl)}%"


def relative_luminance(r, g, b):
    rl, gl, bl = (srgb_to_linear(v / 255) for v in (r, g, b))
    return 0.2126 * rl + 0.7152 * gl + 0.0722 * bl


def contrast(c1, c2):
    l1, l2 = sorted((relative_luminance(*c1), relative_luminance(*c2)), reverse=True)
    return (l1 + 0.05) / (l2 + 0.05)


def wcag_grade(ratio):
    return "AAA" if ratio >= 7 else "AA" if ratio >= 4.5 else "AA large" if ratio >= 3 else "Fail"


# Built-in formats: id -> (label, function)
def _fmt(v, d=0):
    return f"{v:.{d}f}" if d else f"{round(v)}"


FORMATS = {
    "HEX": ("HEX", lambda r, g, b: f"#{r:02X}{g:02X}{b:02X}"),
    "HEX_LOWER": ("hex (lower case)", lambda r, g, b: f"#{r:02x}{g:02x}{b:02x}"),
    "RGB": ("RGB", lambda r, g, b: f"rgb({r}, {g}, {b})"),
    "HSL": ("HSL", lambda r, g, b: "hsl({}, {}%, {}%)".format(*(_fmt(v) for v in to_hsl(r, g, b)))),
    "HSV": ("HSV", lambda r, g, b: "hsv({}, {}%, {}%)".format(*(_fmt(v) for v in to_hsv(r, g, b)))),
    "HSB": ("HSB", lambda r, g, b: "hsb({}, {}%, {}%)".format(*(_fmt(v) for v in to_hsv(r, g, b)))),
    "HSI": ("HSI", lambda r, g, b: "hsi({}, {}%, {}%)".format(*(_fmt(v) for v in to_hsi(r, g, b)))),
    "HWB": ("HWB", lambda r, g, b: "hwb({}, {}%, {}%)".format(*(_fmt(v) for v in to_hwb(r, g, b)))),
    "NCOL": ("NCol", lambda r, g, b: ncol(r, g, b)),
    "CMYK": ("CMYK", lambda r, g, b: "cmyk({}%, {}%, {}%, {}%)".format(*to_cmyk(r, g, b))),
    "CIELAB": ("CIE LAB", lambda r, g, b: "CIELab({}, {}, {})".format(*(_fmt(v, 2) for v in rgb_to_lab(r, g, b)))),
    "CIELCH": ("CIE LCh", lambda r, g, b: "lch({}% {} {})".format(*(_fmt(v, 2) for v in lab_to_lch(*rgb_to_lab(r, g, b))))),
    "OKLAB": ("Oklab", lambda r, g, b: "oklab({} {} {})".format(*(f"{v:.4f}" for v in rgb_to_oklab(r, g, b)))),
    "CIEXYZ": ("CIE XYZ", lambda r, g, b: "XYZ({}, {}, {})".format(*(_fmt(v, 2) for v in rgb_to_xyz(r, g, b)))),
    "VEC4": ("VEC4", lambda r, g, b: f"({r / 255:.3f}f, {g / 255:.3f}f, {b / 255:.3f}f, 1f)"),
    "DECIMAL": ("Decimal", lambda r, g, b: str(r * 65536 + g * 256 + b)),
    "HEX_INT": ("HEX integer", lambda r, g, b: f"0xFF{r:02X}{g:02X}{b:02X}"),
    "NAME": ("Name", lambda r, g, b: color_name(r, g, b)),
}
DEFAULT_ENABLED = ["HEX", "RGB", "HSL", "HSV", "CMYK", "CIELAB", "OKLAB", "NAME"]

_PARAM_RE = re.compile(r"%(Re|Gr|Bl|Al|Cy|Ma|Ye|Bk|Hu|Si|Sl|Sb|Va|Wh|Lc|Lv|Lb|Xv|Yv|Zv|Dv|Na|Hn|Ll|Lu|Lt)([bhHxXfF]?)")


def custom_format(template, r, g, b, a=255):
    """PowerToys-compatible custom format, e.g. 'new Color(%Re, %Gr, %Bl)' or '#%ReX%GrX%BlX'."""
    hs = to_hsl(r, g, b)
    hv = to_hsv(r, g, b)
    hw = to_hwb(r, g, b)
    c, m, y, k = to_cmyk(r, g, b)
    lab = rgb_to_lab(r, g, b)
    xyz = rgb_to_xyz(r, g, b)
    vals = {"Re": r, "Gr": g, "Bl": b, "Al": a, "Cy": c, "Ma": m, "Ye": y, "Bk": k, "Hu": hs[0],
            "Si": hs[1], "Sl": hs[1], "Sb": hv[1], "Va": hv[2], "Lv": hs[2], "Wh": hw[1], "Lc": lab[0],
            "Ll": lab[0], "Lu": lab[1], "Lb": lab[2], "Lt": hs[2], "Xv": xyz[0], "Yv": xyz[1], "Zv": xyz[2],
            "Dv": r * 65536 + g * 256 + b}

    def rep(mo):
        key, fmt = mo.group(1), mo.group(2)
        if key == "Na":
            return color_name(r, g, b)
        if key == "Hn":
            return f"{round(hs[0])}"
        v = vals[key]
        byte_like = key in ("Re", "Gr", "Bl", "Al")
        if fmt in ("x", "X"):
            s = f"{int(round(v)) & 0xFF:02x}"
            return s.upper() if fmt == "X" else s
        if fmt in ("h", "H"):
            s = f"{(int(round(v)) & 0xFF) >> 4:x}"
            return s.upper() if fmt == "H" else s
        if fmt in ("f", "F"):
            fv = v / 255 if byte_like else v / 100
            s = f"{fv:.2f}"
            return s.lstrip("0") if fmt == "f" and s.startswith("0.") else s
        return str(int(round(v)))
    return _PARAM_RE.sub(rep, template)


def format_color(fmt_id, r, g, b, customs=None):
    if fmt_id in FORMATS:
        return FORMATS[fmt_id][1](r, g, b)
    for cf in customs or []:
        if cf.get("id") == fmt_id or cf.get("name") == fmt_id:
            return custom_format(cf.get("format", ""), r, g, b)
    return FORMATS["HEX"][1](r, g, b)


def parse_hex(text):
    t = text.strip().lstrip("#")
    if re.fullmatch(r"[0-9a-fA-F]{3}", t):
        t = "".join(c * 2 for c in t)
    if re.fullmatch(r"[0-9a-fA-F]{6}([0-9a-fA-F]{2})?", t):
        return tuple(int(t[i:i + 2], 16) for i in (0, 2, 4))
    return None


def shades(r, g, b, n=2, step=0.18):
    """Lighter and darker variants (by HSL lightness), darkest first."""
    h, l, s = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
    out = []
    for i in range(-n, n + 1):
        nl = max(0.0, min(1.0, l + i * step * (1 - l if i > 0 else l)))
        rr, gg, bb = colorsys.hls_to_rgb(h, nl, s)
        out.append((round(rr * 255), round(gg * 255), round(bb * 255)))
    return out
