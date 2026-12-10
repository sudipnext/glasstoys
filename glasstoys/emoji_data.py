"""Emoji catalogue: GTK's bundled CLDR emoji data (names, keywords, groups), plus kaomoji and symbols."""

import array
import functools
import unicodedata

GROUPS = ["Smileys & Emotion", "People & Body", None, "Animals & Nature", "Food & Drink", "Travel & Places",
          "Activities", "Objects", "Symbols", "Flags"]
GROUP_ICONS = ["😀", "👋", None, "🐻", "🍔", "🌍", "⚽", "💡", "❤️", "🏳️"]
SKIN_TONES = [None, 0x1F3FB, 0x1F3FC, 0x1F3FD, 0x1F3FE, 0x1F3FF]

KAOMOJI = ["(◕‿◕)", "(｡◕‿◕｡)", "ヽ(•‿•)ノ", "(＾▽＾)", "(≧▽≦)", "(*^▽^*)", "(✿◠‿◠)", "( ˘ ³˘)♥", "(♥ω♥*)",
           "(づ｡◕‿‿◕｡)づ", "(っ˘ω˘ς )", "(•̀ᴗ•́)و ̑̑", "ᕦ(ò_óˇ)ᕤ", "(ง •̀_•́)ง", "¯\\_(ツ)_/¯", "(¬‿¬)", "(¬_¬)",
           "(ಠ_ಠ)", "(ಥ﹏ಥ)", "(╥﹏╥)", "(；一_一)", "(・_・;)", "(°ロ°) !", "(⊙_⊙)", "(╯°□°）╯︵ ┻━┻",
           "┬─┬ノ( º _ ºノ)", "(ノ°▽°)ノ", "\\(^o^)/", "(￣▽￣)ノ", "(｡•́︿•̀｡)", "(｡-ω-)zzz", "(=^･ω･^=)",
           "ʕ•ᴥ•ʔ", "(◔_◔)", "(⌐■_■)", "( •_•)>⌐■-■", "(☞ﾟヮﾟ)☞", "☜(ﾟヮﾟ☜)", "(っ◔◡◔)っ ♥", "(ᵔᴥᵔ)",
           "(✧ω✧)", "٩(◕‿◕)۶", "( ͡° ͜ʖ ͡°)", "(•_•)", "(^_−)☆", "(*≧ω≦*)", "(´｡• ᵕ •｡`)", "( ˙▿˙ )"]

SYMBOLS = "→ ← ↑ ↓ ↔ ⇒ ⇐ ⇔ ↵ ⌘ ⌥ ⇧ ⌃ ⎋ ⌫ ✓ ✔ ✗ ✘ • · … — – ° ± × ÷ ≈ ≠ ≤ ≥ ∞ √ ∑ ∏ ∆ π µ Ω " \
          "α β γ λ σ θ ½ ¼ ¾ ² ³ ‰ € £ ¥ ₹ ₨ ¢ © ® ™ § ¶ † ‡ ★ ☆ ♥ ♦ ♣ ♠ ♪ ♫ ☀ ☁ ☂ ☎ ✉ ✂ ✏ " \
          "☐ ☑ ☒ ○ ● ◆ ◇ ■ □ ▲ △ ▼ ▽ ‹ › « » „ “ ” ‘ ’ ¡ ¿".split()


class Emoji:
    __slots__ = ("chars", "name", "keywords", "group", "tone_slots", "base")

    def __init__(self, cps, name, keywords, group):
        self.base = cps
        self.tone_slots = 0 in cps
        self.chars = self.render(None)
        self.name, self.keywords, self.group = name, keywords, group

    def render(self, tone):
        out = []
        for cp in self.base:
            if cp == 0:
                if tone:
                    out.append(chr(tone))
            else:
                out.append(chr(cp))
        return "".join(out)


def _parse_gtk_data(v):
    """Rows of GTK's a(ausasu) emoji table. Reading the children with typed getters is about 2.5x
    faster than Variant.unpack(), which walks every value in Python."""
    out = []
    for i in range(v.n_children()):
        row = v.get_child_value(i)
        group = row.get_child_value(3).get_uint32()
        if group == 2:              # "Component" (bare skin tones, hair styles)
            continue
        cps = array.array("I", row.get_child_value(0).get_data_as_bytes().get_data()).tolist()
        out.append(Emoji(cps, row.get_child_value(1).get_string(), row.get_child_value(2).get_strv(), group))
    return out


@functools.lru_cache(maxsize=1)
def catalogue():
    """List of Emoji (GTK data when available, Unicode names as a fallback)."""
    try:
        import gi
        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gio, GLib, Gtk  # noqa: F401  (Gtk registers the resource)
        data = Gio.resources_lookup_data("/org/gtk/libgtk/emoji/en.data", 0)
        out = _parse_gtk_data(GLib.Variant.new_from_bytes(GLib.VariantType("a(ausasu)"), data, False))
        if out:
            return out
    except Exception:
        pass
    out = []
    for a, b, g in ((0x1F600, 0x1F64F, 0), (0x1F910, 0x1F92F, 0), (0x1F440, 0x1F4AF, 1), (0x1F400, 0x1F43F, 3),
                    (0x1F330, 0x1F37F, 4), (0x1F680, 0x1F6FF, 5), (0x1F3A0, 0x1F3FA, 6), (0x1F4B0, 0x1F4FF, 7),
                    (0x2600, 0x27BF, 8)):
        for cp in range(a, b + 1):
            n = unicodedata.name(chr(cp), "")
            if n:
                out.append(Emoji([cp], n.lower(), [], g))
    return out


def search(query, limit=None):
    q = query.strip().lower()
    if not q:
        return []
    words = q.split()
    scored = []
    for e in catalogue():
        hay_name = e.name.lower()
        if all(w in hay_name or any(k.startswith(w) for k in e.keywords) for w in words):
            score = 0 if hay_name == q else 1 if hay_name.startswith(q) else 2 if any(k == q for k in e.keywords) else 3
            scored.append((score, len(hay_name), e))
    scored.sort(key=lambda t: (t[0], t[1]))
    res = [e for _s, _l, e in scored]
    return res[:limit] if limit else res
