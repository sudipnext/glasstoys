"""All GlassToys modules, in the order the settings window lists them."""

import importlib

MODULES = [
    ("advanced_paste", "AdvancedPaste"),
    ("always_on_top", "AlwaysOnTop"),
    ("awake", "Awake"),
    ("color_picker", "ColorPicker"),
    ("command_palette", "CommandPalette"),
    ("emoji_picker", "EmojiPicker"),
    ("file_cleaner", "FileCleaner"),
    ("mouse", "MouseUtilities"),
    ("ocr", "Ocr"),
    ("text_extractor", "TextExtractor"),
    ("workspaces", "Workspaces"),
    ("zoomit", "ZoomIt"),
]


def load_all():
    classes = []
    for mod, cls in MODULES:
        try:
            m = importlib.import_module(f"{__name__}.{mod}")
        except ModuleNotFoundError as e:
            if e.name and e.name.endswith(mod):
                continue           # not written yet (during development)
            raise
        classes.append(getattr(m, cls))
    return classes
