"""Text Extractor: select any part of the screen and copy the text in it."""

from .. import ocr_engine, util
from ..overlay import RegionSelector
from .base import Action, Choice, Group, Info, Module, Switch


def language_options():
    langs = ocr_engine.languages()
    opts = [("auto", f"Automatic ({ocr_engine.language_name(ocr_engine.default_language())})")]
    opts += [(l, ocr_engine.language_name(l)) for l in langs]
    if len(langs) > 1 and "eng" in langs:
        opts += [(f"eng+{l}", f"English + {ocr_engine.language_name(l)}") for l in langs if l != "eng"]
    return opts


class TextExtractor(Module):
    id = "text_extractor"
    name = "Text Extractor"
    icon = "insert-text-symbolic"
    gradient = "teal"
    summary = "Copy text from anywhere on screen: images, videos, locked dialogs."
    description = ("Press the shortcut, drag over any text on screen, and it's on your clipboard. "
                   "Click a window to grab all of its text. Recognition runs locally with Tesseract.")
    actions = [Action("capture", "Extract text", "<Shift><Super>t", "Select a region and copy its text")]

    def schema(self):
        return [
            Group("Recognition", [
                Choice("language", "Language", "auto", "Install more with sudo apt install tesseract-ocr-<lang>.",
                       options=language_options()),
                Choice("mode", "Text layout", "auto", "Help recognition by saying what kind of text it is.",
                       options=[("auto", "Automatic"), ("block", "Single block"), ("column", "Single column"),
                                ("line", "Single line"), ("sparse", "Scattered text")]),
                Switch("enhance", "Enhance image", True, "Enlarge small text and invert light-on-dark text "
                       "before recognising it. Greatly improves results on screenshots."),
            ]),
            Group("Result", [
                Switch("single_line", "Join into a single line", False, "Remove line breaks from the result."),
                Switch("keep_layout", "Keep spacing", False, "Preserve the horizontal spacing of tables and code."),
                Switch("notify", "Show a confirmation", True, "Show the copied text in a small toast."),
                Switch("review", "Review before copying", False, "Open the result in the OCR window so you "
                       "can correct it before copying."),
            ]),
            Group("Tips", [Info("Hold Shift while dragging to move the selection. Arrow keys nudge it, Enter "
                                "confirms, Esc or right-click cancels.")]),
        ]

    def check(self):
        if not ocr_engine.available():
            return ["Tesseract isn't installed, so text can't be recognised. Install it with: "
                    "sudo apt install tesseract-ocr"]
        return []

    def status(self):
        return None

    def do_capture(self, **_):
        if not ocr_engine.available():
            self.osd("Tesseract isn't installed", "sudo apt install tesseract-ocr", icon="dialog-warning-symbolic",
                     gradient="orange")
            return False
        RegionSelector(self.app, self._recognise, hint="Drag over the text to copy").open()
        return True

    def _recognise(self, rect, pixbuf):
        kw = dict(lang=self.s("language"), psm=self.s("mode"), preprocess=self.s("enhance"))
        self.osd("Reading text…", f"{rect[2]} × {rect[3]} region", icon="content-loading-symbolic", timeout=8000)
        util.run_async(ocr_engine.ocr_pixbuf, lambda res, err: self._done(res, err, pixbuf), pixbuf, **kw)

    def _done(self, res, err, pixbuf):
        if err is not None:
            self.osd("Couldn't read text", str(err), icon="dialog-warning-symbolic", gradient="orange")
            return
        text = res.text_layout(single_line=self.s("single_line"), keep_layout=self.s("keep_layout"))
        if self.s("review"):
            ocr = self.app.by_id.get("ocr")
            if ocr is not None:
                ocr.open_with(pixbuf, res)
                self.app.osd.win and self.app.osd._hide(self.app.osd.win)
                return
        if not text:
            self.osd("No text found", "Try a larger area or another language", icon="dialog-information-symbolic",
                     gradient="graphite")
            return
        util.set_clipboard_text(text)
        words = len(text.split())
        preview = " ".join(text.split())[:90]
        if self.s("notify"):
            self.osd(f"Copied {words} word{'s' if words != 1 else ''}", preview)
        else:
            self.app.osd.win and self.app.osd._hide(self.app.osd.win)
