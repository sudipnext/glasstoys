"""Text recognition with Tesseract, shared by OCR, Text Extractor and Advanced Paste.

Screenshots of dark UIs trip Tesseract up, so images are prepared first: greyscale,
inverted when the background is dark, and enlarged when the text is small.
"""

import functools
import locale
import os
import shutil
import subprocess
import tempfile

try:
    from PIL import Image, ImageFilter, ImageOps
except ImportError:
    Image = None

LANG_NAMES = {
    "eng": "English", "deu": "German", "fra": "French", "spa": "Spanish", "ita": "Italian", "por": "Portuguese",
    "nld": "Dutch", "pol": "Polish", "rus": "Russian", "ukr": "Ukrainian", "tur": "Turkish", "ara": "Arabic",
    "heb": "Hebrew", "hin": "Hindi", "nep": "Nepali", "ben": "Bengali", "jpn": "Japanese", "kor": "Korean",
    "chi_sim": "Chinese (Simplified)", "chi_tra": "Chinese (Traditional)", "vie": "Vietnamese", "tha": "Thai",
    "ces": "Czech", "swe": "Swedish", "nor": "Norwegian", "dan": "Danish", "fin": "Finnish", "ell": "Greek",
    "hun": "Hungarian", "ron": "Romanian", "ind": "Indonesian", "msa": "Malay", "fas": "Persian", "urd": "Urdu",
    "tam": "Tamil", "tel": "Telugu", "mar": "Marathi", "guj": "Gujarati", "kan": "Kannada", "mal": "Malayalam",
    "pan": "Punjabi", "san": "Sanskrit", "bul": "Bulgarian", "hrv": "Croatian", "srp": "Serbian", "slk": "Slovak",
    "slv": "Slovenian", "lit": "Lithuanian", "lav": "Latvian", "est": "Estonian", "cat": "Catalan", "equ": "Math",
}
LOCALE_TO_TESS = {"en": "eng", "de": "deu", "fr": "fra", "es": "spa", "it": "ita", "pt": "por", "nl": "nld",
                  "pl": "pol", "ru": "rus", "uk": "ukr", "tr": "tur", "ar": "ara", "he": "heb", "hi": "hin",
                  "ne": "nep", "bn": "ben", "ja": "jpn", "ko": "kor", "zh": "chi_sim", "vi": "vie", "th": "tha"}

PSM = {"auto": 3, "block": 6, "column": 4, "line": 7, "sparse": 11, "word": 8}


class OcrError(Exception):
    pass


def available():
    return shutil.which("tesseract") is not None


@functools.lru_cache(maxsize=1)
def languages():
    if not available():
        return []
    try:
        out = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    langs = [ln.strip() for ln in out.splitlines()[1:] if ln.strip() and ln.strip() != "osd"]
    return sorted(langs, key=lambda l: (l != "eng", LANG_NAMES.get(l, l)))


def language_name(code):
    return " + ".join(LANG_NAMES.get(c, c) for c in code.split("+"))


def default_language():
    langs = languages()
    try:
        loc = (locale.getlocale()[0] or os.environ.get("LANG", "en")).split("_")[0]
    except ValueError:
        loc = "en"
    guess = LOCALE_TO_TESS.get(loc, "eng")
    if guess in langs:
        return guess
    return "eng" if "eng" in langs else (langs[0] if langs else "eng")


def resolve_language(lang):
    if not lang or lang == "auto":
        return default_language()
    have = set(languages())
    parts = [p for p in lang.split("+") if p in have]
    return "+".join(parts) if parts else default_language()


class Word:
    __slots__ = ("text", "conf", "x", "y", "w", "h", "block", "par", "line")

    def __init__(self, text, conf, x, y, w, h, block, par, line):
        self.text, self.conf = text, conf
        self.x, self.y, self.w, self.h = x, y, w, h
        self.block, self.par, self.line = block, par, line


class OcrResult:
    def __init__(self, words, lang):
        self.words = words
        self.lang = lang

    @property
    def confidence(self):
        confs = [w.conf for w in self.words if w.conf >= 0]
        return sum(confs) / len(confs) if confs else 0.0

    def lines(self):
        """List of (block, par, line, [words]) in reading order."""
        out, key = [], None
        for w in self.words:
            k = (w.block, w.par, w.line)
            if k != key:
                out.append((w.block, w.par, w.line, []))
                key = k
            out[-1][3].append(w)
        return out

    def text_layout(self, single_line=False, keep_layout=False):
        if single_line:
            return " ".join(w.text for w in self.words).strip()
        parts, prev = [], None
        for block, par, _line, words in self.lines():
            if prev is not None and (block, par) != prev:
                parts.append("")
            prev = (block, par)
            if keep_layout and words:
                # rebuild horizontal spacing from word positions
                avg = max(1.0, sum(w.w / max(1, len(w.text)) for w in words) / len(words))
                s, cursor = "", words[0].x
                for w in words:
                    gap = max(1, round((w.x - cursor) / avg)) if s else 0
                    s += " " * gap + w.text
                    cursor = w.x + w.w
                parts.append(s)
            else:
                parts.append(" ".join(w.text for w in words))
        return "\n".join(parts).strip()

    @property
    def text(self):
        return self.text_layout()


def _prepare(path_in, path_out, upscale=True, invert="auto"):
    """Returns the scale factor applied."""
    if Image is None:
        shutil.copyfile(path_in, path_out)
        return 1.0
    im = Image.open(path_in)
    im = im.convert("L") if im.mode != "RGBA" else _flatten(im).convert("L")
    if invert == "auto":
        hist = im.histogram()
        total = sum(hist) or 1
        mean = sum(i * c for i, c in enumerate(hist)) / total
        do_invert = mean < 118
    else:
        do_invert = bool(invert)
    if do_invert:
        im = ImageOps.invert(im)
    scale = 1.0
    if upscale:
        # Tesseract likes ~30px tall capitals; UI text is usually 10-14px
        if im.height < 400 or im.width < 1200:
            scale = 3.0 if im.height < 120 else 2.0
        elif im.width < 2400:
            scale = 1.5
    if scale != 1.0:
        im = im.resize((int(im.width * scale), int(im.height * scale)), Image.LANCZOS)
        im = im.filter(ImageFilter.UnsharpMask(radius=1.5, percent=60, threshold=2))
    im = ImageOps.autocontrast(im, cutoff=1)
    im.save(path_out)
    return scale


def _flatten(im):
    bg = Image.new("RGB", im.size, (255, 255, 255))
    bg.paste(im, mask=im.split()[3])
    return bg


def ocr_file(path, lang=None, psm="auto", preprocess=True, invert="auto", timeout=60):
    if not available():
        raise OcrError("Tesseract isn't installed. Install it with: sudo apt install tesseract-ocr")
    if not os.path.isfile(path):
        raise OcrError(f"No such image: {path}")
    lang = resolve_language(lang)
    with tempfile.TemporaryDirectory(prefix="glasstoys-ocr-") as tmp:
        src = os.path.join(tmp, "in.png")
        scale = 1.0
        try:
            scale = _prepare(path, src, upscale=preprocess, invert=invert if preprocess else False)
        except Exception:
            shutil.copyfile(path, src)
        cmd = ["tesseract", src, "stdout", "-l", lang, "--psm", str(PSM.get(psm, 3)),
               "-c", "preserve_interword_spaces=1", "tsv"]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise OcrError("Text recognition took too long")
        if proc.returncode != 0:
            raise OcrError(proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else "Tesseract failed")
    words = []
    for ln in proc.stdout.splitlines()[1:]:
        cols = ln.split("\t")
        if len(cols) < 12 or cols[0] != "5":
            continue
        text = cols[11].strip()
        if not text:
            continue
        try:
            conf = float(cols[10])
            x, y, w, h = (int(int(c) / scale) for c in cols[6:10])
            words.append(Word(text, conf, x, y, w, h, int(cols[2]), int(cols[3]), int(cols[4])))
        except ValueError:
            continue
    return OcrResult(words, lang)


def ocr_pixbuf(pb, **kw):
    with tempfile.TemporaryDirectory(prefix="glasstoys-ocr-") as tmp:
        p = os.path.join(tmp, "capture.png")
        pb.savev(p, "png", [], [])
        return ocr_file(p, **kw)


def searchable_pdf(image_path, out_pdf, lang=None):
    """Write a PDF with the image and an invisible text layer."""
    if not available():
        raise OcrError("Tesseract isn't installed")
    base = out_pdf[:-4] if out_pdf.lower().endswith(".pdf") else out_pdf
    proc = subprocess.run(["tesseract", image_path, base, "-l", resolve_language(lang), "pdf"],
                          capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        raise OcrError(proc.stderr.strip() or "Tesseract failed")
    return base + ".pdf"
