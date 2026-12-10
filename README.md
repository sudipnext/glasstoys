<div align="center">

<img src="data/glasstoys.svg" width="96" alt="GlassToys icon">

# GlassToys

**PowerToys-style utilities for the Linux desktop, in a Liquid Glass style.**

A launcher, colour picker, OCR, text extractor, advanced paste, emoji picker, screen zoom and annotation,
mouse tools, disk cleaner, window workspaces and more: twelve utilities in one lightweight background
app, each a single shortcut away.

[Install](#install) · [Utilities](#the-utilities) · [Shortcuts](#default-shortcuts) · [Command line](#command-line) · [How it works](#how-it-works)

<img src="docs/screenshots/dashboard.png" alt="The GlassToys dashboard" width="860">

</div>

---

## Highlights

- **Twelve utilities, one app.** Inspired by [Microsoft PowerToys](https://learn.microsoft.com/windows/powertoys/) and rebuilt for GNOME, often going further than the originals.
- **Instant.** A single daemon hosts everything. Global shortcuts talk to it over a Unix socket, so popups appear in a few milliseconds.
- **Liquid Glass design.** Frosted, translucent panels with specular rims, soft depth, continuous-corner geometry and fluid, spring-like motion, consistent across the settings app and every popup.
- **Private by design.** No network access and no telemetry. OCR runs locally with Tesseract.
- **Light on dependencies.** Pure Python with GTK 3, using tools Ubuntu usually has already: Tesseract for OCR, FFmpeg for audio and video, and Pillow for smoother blur. Missing optional tools only disable the features that need them.
- **One place for everything.** A central settings window with a dashboard, per-utility pages, a searchable sidebar, a shortcut recorder that detects conflicts with GNOME's own shortcuts, and backup/restore.

## The utilities

| | Utility | What it does | Default shortcut |
|---|---|---|---|
| 🔍 | [Command Palette](#command-palette) | Spotlight-style launcher: apps, files, windows, maths, units, commands, emoji, time zones | <kbd>Super</kbd>+<kbd>Alt</kbd>+<kbd>Space</kbd> |
| 😀 | [Emoji Picker](#emoji-picker) | Search and type emoji, kaomoji and symbols in any app | <kbd>Super</kbd>+<kbd>Ctrl</kbd>+<kbd>.</kbd> |
| 📋 | [Advanced Paste](#advanced-paste) | Paste as plain text, Markdown, JSON, a file, recognised text, transcoded media and 27 more | <kbd>Super</kbd>+<kbd>Shift</kbd>+<kbd>V</kbd> |
| 🎨 | [Color Picker](#color-picker) | Magnifying loupe, 18 formats, editor, shades, contrast checks, palette export | <kbd>Super</kbd>+<kbd>Shift</kbd>+<kbd>C</kbd> |
| 🔤 | [Text Extractor](#text-extractor) | Select any part of the screen and copy the text in it | <kbd>Super</kbd>+<kbd>Shift</kbd>+<kbd>T</kbd> |
| 📄 | [OCR](#ocr) | A workspace for recognising text in screenshots, photos and scans | <kbd>Super</kbd>+<kbd>Shift</kbd>+<kbd>O</kbd> |
| 📌 | [Always on Top](#always-on-top) | Pin any window above the rest, with a border and adjustable opacity | <kbd>Super</kbd>+<kbd>Ctrl</kbd>+<kbd>T</kbd> |
| ☕ | [Awake](#awake) | Keep the computer awake indefinitely, for a while or until a time | <kbd>Super</kbd>+<kbd>Ctrl</kbd>+<kbd>A</kbd> |
| 🖱️ | [Mouse Utilities](#mouse-utilities) | Find My Mouse, Highlighter, Crosshairs, Mouse Jump, gliding cursor, CursorWrap, auto-hide | double-tap <kbd>Ctrl</kbd>, … |
| 🔎 | [ZoomIt](#zoomit) | Zoom and draw on the screen, live zoom, break timer, snips, screen recording | <kbd>Super</kbd>+<kbd>Alt</kbd>+<kbd>1</kbd>…<kbd>6</kbd> |
| 💽 | [File Cleaner](#file-cleaner) | A visual, ncdu-style disk-usage explorer with safe cleanup | <kbd>Super</kbd>+<kbd>Alt</kbd>+<kbd>F</kbd> |
| 🪟 | [Workspaces](#workspaces) | Save sets of apps with their window layout and launch them together | <kbd>Super</kbd>+<kbd>Ctrl</kbd>+<kbd>`</kbd> |

Every shortcut can be changed or removed in **Settings → Shortcuts**.

---

### Command Palette

<img src="docs/screenshots/palette-home.png" width="49%" alt="Command Palette home"> <img src="docs/screenshots/palette-apps.png" width="49%" alt="Searching apps">

One box for everything, opened with <kbd>Super</kbd>+<kbd>Alt</kbd>+<kbd>Space</kbd>. Results are grouped like Spotlight and ranked by how often and how recently you use them.

- **Apps.** Fuzzy matching on names, keywords and initials (`vsc` finds Visual Studio Code). <kbd>Tab</kbd> shows an app's own actions, such as "New Private Window".
- **Open windows.** Switch to any window, or close it from the actions menu.
- **Files.** Instant file-name search across folders you choose (indexed in the background), plus recent files. Start with `/` or `~` to browse paths.
- **Calculator.** `=sqrt(2)*100`, `2^10`, `15% of 80`, `5!`, `logn(8,2)`, with safe evaluation (no code execution).
- **Units and bases.** `10 km to mi`, `72 f to c`, `5 GiB in MB`, `3 cups in ml`, `255 to hex`, `0b1010`.
- **World clock.** `time in tokyo`, `time london`.
- **Run commands.** `>` runs a shell command; <kbd>Ctrl</kbd>+<kbd>Enter</kbd> runs it in a terminal; history included.
- **Web search** with `??` or as the last result for any query (DuckDuckGo, Google, Bing, Brave, Startpage or Ecosia).
- **GNOME settings** with `$` (`$ display`), **emoji** with `:` (`:tada`), **clipboard history** with `cb`, **processes** with `kill`, **system info** with `sys`.
- **Bookmarks with keywords.** `gh glasstoys` searches GitHub, `yt lofi` searches YouTube; define your own with `{query}`.
- **System commands.** Lock, log out, suspend, restart, shut down, empty or open the Trash, toggle dark mode.
- **Every GlassToys action**, such as "Pick a colour", "Keep awake for 1 hour" or "Launch Morning setup".

Keys: <kbd>↑</kbd><kbd>↓</kbd> move · <kbd>Enter</kbd> open · <kbd>Ctrl</kbd>+<kbd>Enter</kbd> alternate action · <kbd>Tab</kbd> or <kbd>Ctrl</kbd>+<kbd>K</kbd> actions · <kbd>Alt</kbd>+<kbd>1</kbd>–<kbd>9</kbd> run a result · <kbd>Ctrl</kbd>+<kbd>P</kbd> pin to Home · <kbd>Ctrl</kbd>+<kbd>C</kbd> copy.

<img src="docs/screenshots/palette-calc.png" width="49%" alt="Calculator"> <img src="docs/screenshots/palette-time.png" width="49%" alt="World clock">
<img src="docs/screenshots/palette-convert.png" width="49%" alt="Unit conversion"> <img src="docs/screenshots/palette-sysinfo.png" width="49%" alt="System info">

### Emoji Picker

<img src="docs/screenshots/emoji-picker.png" width="45%" alt="Emoji Picker"> <img src="docs/screenshots/emoji-search.png" width="45%" alt="Searching emoji">

Press <kbd>Super</kbd>+<kbd>Ctrl</kbd>+<kbd>.</kbd> anywhere (plain <kbd>Super</kbd>+<kbd>.</kbd> belongs to IBus emoji input), the Linux take on Windows' <kbd>Win</kbd>+<kbd>.</kbd> panel. Type to search more than 1,900 emoji by name **and keyword** ("happy" finds 😀😊🥳), browse by category, or pick from recently used. Press <kbd>Enter</kbd> and the emoji is **typed straight into the app you were using**; your clipboard is put back afterwards.

- Skin tones: choose a default, or right-click any emoji for a one-off tone.
- <kbd>Tab</kbd> switches to **kaomoji** `(◕‿◕)` `¯\_(ツ)_/¯` and **symbols** `→ ✓ ° ± € ™`.
- <kbd>Shift</kbd>+<kbd>Enter</kbd> types the emoji and keeps the picker open for more.
- Open it next to the pointer, over the active window or centred on screen.

### Advanced Paste

<img src="docs/screenshots/advanced-paste.png" width="45%" alt="Advanced Paste with HTML on the clipboard"> <img src="docs/screenshots/advanced-paste-json.png" width="45%" alt="CSV to JSON">

<kbd>Super</kbd>+<kbd>Shift</kbd>+<kbd>V</kbd> opens a menu of ways to paste what you copied, with a preview of the clipboard and **a live preview of the result** before you paste.

- **Paste as plain text**, **Markdown** (web pages become proper Markdown, including headings, links, lists, code blocks and tables), **JSON** (from CSV/TSV, XML, YAML, INI or `key=value` lines).
- **Paste as a file**: `.txt`, `.md` and `.html` for text, `.png` and `.jpg` for images; paste into Files to save.
- **Image to text** reads the text in a copied image or image file.
- **Transcode** copied audio or video to `.mp3` or `.mp4` (H.264/AAC), with progress and cancel.
- **27 more transforms**: code block, quote, bulleted or numbered list, trim, remove empty or duplicate lines, sort, join lines, straighten smart quotes, nine case styles (`camelCase`, `snake_case`, Title Case…), URL, Base64, HTML and JSON encoding.
- **Your own actions**: any shell command becomes a paste action (`Sort JSON keys = jq -S .`).
- **Files on the clipboard**: paste their paths or names, or a text file's contents.
- **Clipboard history** from [clipshelf](https://github.com/sudipnext/clipshelf), if you use it.
- Direct shortcuts: <kbd>Super</kbd>+<kbd>Ctrl</kbd>+<kbd>Alt</kbd>+<kbd>V</kbd> pastes plain text instantly; Markdown, JSON and image-to-text can have their own.
- Optional: work on the **selected text** instead of the clipboard, and **restore the original clipboard** after pasting.
- Keys: <kbd>Enter</kbd> paste · <kbd>Shift</kbd>+<kbd>Enter</kbd> copy only · <kbd>Ctrl</kbd>+<kbd>1</kbd>–<kbd>9</kbd> quick paste. Terminals automatically get <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>V</kbd>.
- Also on the command line: `glasstoys paste markdown`, `cat data.csv | glasstoys paste json --stdin --stdout`.

### Color Picker

<img src="docs/screenshots/color-loupe.png" width="32%" alt="Magnifying loupe"> <img src="docs/screenshots/color-editor.png" width="62%" alt="Colour editor">

<kbd>Super</kbd>+<kbd>Shift</kbd>+<kbd>C</kbd> freezes the screen under a magnifying glass loupe with a pixel grid.

- Click to pick: the colour is copied in your favourite format and added to a history. Middle-click picks and closes; right-click or <kbd>Esc</kbd> cancels.
- Scroll to zoom the loupe (2× to 40×); arrow keys nudge the pointer by a pixel (<kbd>Shift</kbd> for 10).
- **18 formats**: HEX, RGB, HSL, HSV, HSB, HSI, HWB, NCol, CMYK, CIE Lab, CIE LCh, Oklab, CIE XYZ, VEC4, decimal, HEX integer, lower-case hex and nearest **colour name**, plus **custom formats** using PowerToys' syntax (`#%ReX%GrX%BlX`, `UIColor(red: %Ref, …)`).
- **Editor**: fine-tune with HSV and RGB sliders, similar shades, **WCAG contrast** against white and black, and one-click copy of any format.
- **Export** the history as a GIMP/Inkscape palette (`.gpl`), CSS variables, JSON or text.

### Text Extractor

<img src="docs/screenshots/text-extractor.png" width="60%" alt="Selecting text on screen"> <img src="docs/screenshots/text-extractor-copied.png" width="36%" alt="Copied confirmation">

<kbd>Super</kbd>+<kbd>Shift</kbd>+<kbd>T</kbd>, then drag over any text on screen (in an image, a video, a locked dialog) and it's on your clipboard. **Click a window** instead of dragging to grab all of its text.

- Hold <kbd>Shift</kbd> while dragging to move the selection; arrow keys nudge it; <kbd>Enter</kbd> confirms.
- Screenshots are **enhanced before recognition**: small text is enlarged and light-on-dark text inverted, which makes a big difference on dark themes.
- Options: language (any installed Tesseract language, or combinations), layout hints, join into one line, keep spacing for tables and code, and **review before copying** in the OCR window.

### OCR

<img src="docs/screenshots/ocr-window.png" width="860" alt="The OCR window">

A full workspace for text recognition (<kbd>Super</kbd>+<kbd>Shift</kbd>+<kbd>O</kbd>):

- Capture a region, open or **drag and drop** an image, or paste one from the clipboard.
- See every recognised word outlined on the image; low-confidence words are highlighted in orange, and hovering shows each word's confidence.
- Edit the text, then **copy** it, **save** it as `.txt` or **export a searchable PDF**.
- Overall confidence badge, word and character counts, single-line and keep-spacing modes.
- Command line: `glasstoys ocr photo.png --lang eng+deu`.

### Always on Top

<img src="docs/screenshots/always-on-top.png" width="640" alt="A pinned window with its border">

<kbd>Super</kbd>+<kbd>Ctrl</kbd>+<kbd>T</kbd> pins the active window above all others; press it again to unpin.

- A **border** follows the pinned window precisely, ignoring client-side shadows, with rounded corners. Choose the accent colour or a custom one, opacity and thickness. It pulses briefly when you pin.
- **Opacity control**: <kbd>Super</kbd>+<kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>=</kbd> / <kbd>−</kbd> makes the active window more or less transparent.
- Also marks windows pinned from GNOME's own title-bar menu. Optional sound, excluded apps, hidden border on full-screen windows, and **Unpin all**.

### Awake

<img src="docs/screenshots/settings-awake.png" width="760" alt="Awake settings">

Keep the computer from sleeping without touching your power settings.

- **Indefinitely**, **for a while** (hours and minutes), or **until** a time (`18:30`) or date (`2026-12-24 09:00`).
- Optionally **keep the screen on** too.
- **Smart stop**: end automatically when the battery drops below a level, or pause on battery and resume when plugged in.
- A **coffee-cup icon** in the top bar shows the state and has quick durations (15 min to 4 h); timers survive a restart of GlassToys.
- Command line, PowerToys-compatible: `glasstoys awake --time-limit 3600`, `--expire-at 18:00`, `--display-on true`, `--pid 1234` (stay awake until that process exits), `glasstoys awake off`.

### Mouse Utilities

<img src="docs/screenshots/find-my-mouse.png" width="49%" alt="Find My Mouse"> <img src="docs/screenshots/crosshairs.png" width="49%" alt="Mouse pointer crosshairs">
<img src="docs/screenshots/mouse-jump.png" width="49%" alt="Mouse Jump"> <img src="docs/screenshots/settings-mouse.png" width="49%" alt="Mouse Utilities settings">

- **Find My Mouse.** Double-tap <kbd>Ctrl</kbd> (left or right), or shake the mouse, and the screen dims around a spotlight that zooms in on the pointer. It follows the pointer and fades when you click, type or stop moving. Colours, radius, zoom, animation, shake sensitivity and excluded apps are all adjustable.
- **Mouse Highlighter** (<kbd>Super</kbd>+<kbd>Shift</kbd>+<kbd>H</kbd>). Shows clicks for demos and recordings: **ripple**, **circle** or **spotlight** styles, separate left and right button colours, and an optional always-on pointer halo.
- **Crosshairs** (<kbd>Super</kbd>+<kbd>Alt</kbd>+<kbd>P</kbd>). Lines through the pointer across the screen, with colour, opacity, centre gap, thickness, border, orientation and fixed length options.
- **Gliding cursor** (<kbd>Super</kbd>+<kbd>Alt</kbd>+<kbd>.</kbd>). An accessibility aid: a line sweeps across, press again to lock it, again to sweep down, and again to click where they cross.
- **Mouse Jump** (<kbd>Super</kbd>+<kbd>Shift</kbd>+<kbd>D</kbd>). A live miniature of all your displays; click anywhere to teleport the pointer. Keys <kbd>1</kbd>–<kbd>9</kbd>, <kbd>←</kbd><kbd>→</kbd>, <kbd>Home</kbd>/<kbd>End</kbd> and <kbd>P</kbd> jump between displays.
- **CursorWrap**: push past a screen edge to appear at the opposite one (optionally only with <kbd>Ctrl</kbd> or <kbd>Shift</kbd> held).
- **Auto-hide Cursor**: hide the pointer while typing or when idle.

### ZoomIt

<img src="docs/screenshots/zoomit-draw.png" width="860" alt="Zooming in and drawing on the screen">

Presentation tools in the spirit of Sysinternals ZoomIt:

- **Zoom** (<kbd>Super</kbd>+<kbd>Alt</kbd>+<kbd>1</kbd>). Smoothly zooms into the screen around the pointer; move the mouse to pan, scroll to change magnification (1× to 8×). Click to start drawing on the zoomed view.
- **Draw** (<kbd>Super</kbd>+<kbd>Alt</kbd>+<kbd>2</kbd>). Annotate the screen:
  - Pen colours <kbd>R</kbd> <kbd>G</kbd> <kbd>B</kbd> <kbd>O</kbd> <kbd>Y</kbd> <kbd>P</kbd>; <kbd>Shift</kbd>+colour for a highlighter.
  - Shapes: hold <kbd>Shift</kbd> for a line, <kbd>Ctrl</kbd> for a box, <kbd>Tab</kbd> for an ellipse, <kbd>Ctrl</kbd>+<kbd>Shift</kbd> for an arrow.
  - <kbd>X</kbd> **pixelates** a region to hide private details; <kbd>T</kbd> types text (scroll to resize).
  - <kbd>W</kbd>/<kbd>K</kbd> white or black board; <kbd>E</kbd> erases all; <kbd>Ctrl</kbd>+<kbd>Z</kbd> undoes.
  - <kbd>Ctrl</kbd>+<kbd>C</kbd> copies the annotated view; <kbd>Ctrl</kbd>+<kbd>S</kbd> saves it.
- **Live zoom** (<kbd>Super</kbd>+<kbd>Alt</kbd>+<kbd>4</kbd>). A real-time magnifier using GNOME's own compositor zoom, with magnification, tracking and lens-mode options.
- **Break timer** (<kbd>Super</kbd>+<kbd>Alt</kbd>+<kbd>3</kbd>). A glass countdown over a faded desktop, a colour or your own image. <kbd>↑</kbd>/<kbd>↓</kbd> adjust the time. It can keep counting after it ends, play a sound and lock the screen.
- **Snip** (<kbd>Super</kbd>+<kbd>Alt</kbd>+<kbd>6</kbd>) copies a region as an image; "Snip to a file" saves it.
- **Record** (<kbd>Super</kbd>+<kbd>Alt</kbd>+<kbd>5</kbd>) records the screen or a region to MP4 (with system sound or microphone) or GIF. Stop it with the same shortcut or the red dot in the top bar.

<img src="docs/screenshots/break-timer.png" width="600" alt="Break timer">

### File Cleaner

<img src="docs/screenshots/file-cleaner.png" width="860" alt="File Cleaner">

What `ncdu` does, but visual and friendly (<kbd>Super</kbd>+<kbd>Alt</kbd>+<kbd>F</kbd>):

- Pick a drive (with usage bars) or any folder. Scanning is fast and live, counts hard links once and measures real disk usage.
- An **interactive sunburst** shows the whole tree; hover for details and click to drill in. Next to it is a sorted list with size bars, percentages, file counts and ages.
- A **file-type breakdown** for the current folder: videos, images, audio, archives, documents, code and other.
- **Largest files**, **old files** (big and untouched for a year) and **duplicates** (verified by content hash, with "keep newest").
- **Cleanup suggestions**: empty the Trash, clear safe app caches (browsers, package managers, build tools), old downloads, APT's package cache, oversized system logs, old Snap revisions, unused Flatpak runtimes and Docker leftovers. Anything needing administrator rights is offered as a command to copy, never run silently.
- **Developer leftovers** found in the scan, such as `node_modules`, `__pycache__`, virtualenvs and Rust `target` folders.
- Everything you remove goes to the **Trash**; permanent deletion asks first.

### Workspaces

<img src="docs/screenshots/workspaces.png" width="860" alt="The Workspaces editor">

Save the apps you use together, and exactly where their windows go.

- **Capture**: arrange your windows, click Capture, and every app's position, size, state (normal, maximised, minimised, full screen), always-on-top flag and GNOME workspace is recorded.
- **Launch** from the editor, a shortcut, the Command Palette, the top-bar menu, a **desktop launcher** or `glasstoys workspaces launch "Morning setup"`. A glass status card shows each app arriving.
- **Move existing windows** instead of opening new copies, per workspace.
- Edit positions and sizes numerically, add **command-line arguments** per app, remove apps, and see a live layout preview.
- Apps that restore their own geometry (browsers, Electron apps) are nudged back into place after they appear.

### Settings

<img src="docs/screenshots/settings-general.png" width="49%" alt="General settings"> <img src="docs/screenshots/settings-shortcuts.png" width="49%" alt="Shortcuts">

- **Dashboard** with a tile per utility: on/off switch, shortcut, live status and an Open button.
- **General**: theme (follow GNOME, light or dark), accent colour, glass transparency, *reduce transparency* for legibility, animations, start at login, top-bar menu, on-screen confirmations, a system check of optional tools, and settings export/import.
- **Shortcuts**: every shortcut in one place. Click to record a new one (your existing GlassToys shortcuts are paused while recording), <kbd>Backspace</kbd> clears it, and conflicts with GNOME or other apps are flagged.
- **Search** across all settings with <kbd>Ctrl</kbd>+<kbd>F</kbd>.
- The **top-bar menu** gives quick access to every utility.

<img src="docs/screenshots/settings-module.png" width="760" alt="A utility's settings page">

GlassToys follows GNOME's light or dark style (or you can force one), and every surface adapts:

<img src="docs/screenshots/dashboard-light.png" width="60%" alt="Light theme dashboard"> <img src="docs/screenshots/palette-light.png" width="38%" alt="Light theme Command Palette">

---

## Install

Requirements: Ubuntu 22.04+ or another GNOME desktop, on X11 or on Wayland with GNOME Shell 45 or newer, with Python 3.10+, GTK 3 and libwnck (all preinstalled on Ubuntu).

```bash
git clone https://github.com/sudipnext/glasstoys.git
```

```bash
cd glasstoys && ./install.sh
```

The installer copies GlassToys into `~/.local/share/glasstoys/app`, adds the `glasstoys` command to `~/.local/bin`, an app-grid entry and an icon, installs the GlassToys Shell Bridge extension (see [Wayland](#wayland)), sets up the global shortcuts, enables start at login, and opens the dashboard. No root is needed.

Optional extras (OCR languages, transcoding, smoother blur):

```bash
./install.sh --deps
```

That runs `sudo apt install tesseract-ocr ffmpeg python3-pil xclip gir1.2-wnck-3.0`. For more OCR languages, install e.g. `tesseract-ocr-deu` or `tesseract-ocr-hin`. They appear in the language lists automatically.

To update, `git pull` and run `./install.sh` again. To remove GlassToys (add `--purge` to delete settings too):

```bash
./uninstall.sh
```

### Wayland

On Wayland only the compositor may capture the screen, move the pointer, type into other apps, arrange windows or notice clicks. GNOME 49 and later have no X11 session to fall back to. So on GNOME Wayland, GlassToys brings a small GNOME Shell extension, the **GlassToys Shell Bridge** (`shell-extension/glasstoys@sudipnext.github.io`). It offers exactly those abilities over D-Bus, and only to the GlassToys daemon: it checks the caller's process and refuses everyone else.

`./install.sh` installs and enables it. **Log out and back in once afterwards**, because GNOME only loads new extensions at login. Until then GlassToys runs with just Awake and File Cleaner, and switches to all twelve utilities by itself once the bridge appears. *Settings → General → System check* shows which mode is active.

What the bridge does on GlassToys' behalf:

- **Frozen screen.** The frame stays inside GNOME Shell and is shown under GlassToys' overlay. Zoom and pan are done by the compositor; pixels reach GlassToys only for the parts a tool needs, such as the colour picker's loupe or a snip.
- **Recording.** Uses GNOME's own screencaster. FFmpeg then converts it to MP4 or GIF and mixes in sound.
- **Pointer and typing.** Uses GNOME's virtual input devices. Mouse buttons are read from the pointer state, and a lone <kbd>Ctrl</kbd> tap comes from GNOME's "locate pointer" key. GNOME's own ripple is silenced while GlassToys borrows that key, and the setting is restored when it stops.
- **Windows.** Lists, focuses, moves, pins and fades windows for Always on Top, Workspaces and the Command Palette.

GlassToys' own windows still run through Xwayland. The installer adds `glasstoys` to Mutter's `xwayland-grab-access-rules` so its full-screen overlays receive the keyboard. `./uninstall.sh` removes the extension and undoes these settings.

## Command line

```text
glasstoys                          open the settings window
glasstoys run MODULE [ACTION]      trigger any action (this is what global shortcuts call)
glasstoys status                   what's running, as JSON
glasstoys shortcuts list|install|remove|reset
glasstoys awake [--time-limit S] [--expire-at T] [--display-on true|false] [--pid N] | off | status
glasstoys workspaces list|launch NAME|capture [NAME]
glasstoys paste list | ACTION [-i FILE | --stdin] [-o FILE | --stdout]
glasstoys ocr IMAGE [--lang eng+deu]
glasstoys quit
```

Examples: `glasstoys run color_picker pick`, `glasstoys run zoomit break_timer`, `glasstoys run ocr open ~/scan.png`, `glasstoys run file_cleaner open ~/Downloads`.

## How it works

- **One daemon, many utilities.** `glasstoys daemon` is a single GTK 3 process hosting every module. Shortcuts are GNOME custom keybindings that run `glasstoys run …`; that path imports only the standard library and talks to the daemon over a Unix socket, so it is fast.
- **Liquid Glass on X11.** GTK can't blur what's behind a window, so every glass surface paints its own backdrop. Popups capture and blur the screen just before they appear (true frosted glass with a vibrancy boost); long-lived windows use a blurred copy of your wallpaper aligned with their position on screen. On top come a tint, a top sheen, a rim highlight with continuous ("squircle") corners and a layered soft shadow. Motion uses eased, spring-like curves.
- **Input.** On X11, global double-<kbd>Ctrl</kbd>, click highlighting and auto-hide use XInput 2 raw events, selected only while a feature needs them. Typing into apps uses XTest. Both go through `ctypes`, with no extra Python packages. On GNOME Wayland the same features go through the Shell Bridge (see [Wayland](#wayland)).
- **Tray.** The top-bar menus speak StatusNotifierItem and dbusmenu directly over D-Bus, so no AppIndicator library is needed.
- **Privacy.** Nothing leaves your computer. Key events are only used to spot the double-<kbd>Ctrl</kbd> gesture and for auto-hide cursor, and only while those are enabled; no keystrokes are stored.

```text
glasstoys/
├── app.py              daemon: modules, socket server, shortcuts, tray, autostart
├── glass.py            design system: theme, CSS, glass painting, motion, toasts
├── settings_window.py  the central settings app (generated from module schemas)
├── overlay.py          frozen-screen overlays and the region selector
├── x11.py              Xlib / XTest / XInput2 / XFixes via ctypes
├── gshell.py           the same services on GNOME Wayland, through the Shell Bridge extension
├── tray.py             StatusNotifierItem + dbusmenu over Gio
├── calc.py colors.py transforms.py ocr_engine.py emoji_data.py   pure logic (unit-tested)
└── modules/            one file per utility
shell-extension/
└── glasstoys@sudipnext.github.io/   the GlassToys Shell Bridge (GNOME Shell 45+)
```

Files: settings in `~/.config/glasstoys/settings.json`, data (colour history, workspaces, launcher history) in `~/.local/share/glasstoys/`, log in `~/.local/state/glasstoys/glasstoys.log`.

## Development

Run straight from a checkout:

```bash
bin/glasstoys daemon
```

Run the tests:

```bash
python3 -m unittest discover -s tests
```

## Default shortcuts

| Action | Shortcut |
|---|---|
| Command Palette | <kbd>Super</kbd>+<kbd>Alt</kbd>+<kbd>Space</kbd> |
| Emoji Picker | <kbd>Super</kbd>+<kbd>.</kbd> |
| Advanced Paste / paste as plain text | <kbd>Super</kbd>+<kbd>Shift</kbd>+<kbd>V</kbd> / <kbd>Super</kbd>+<kbd>Ctrl</kbd>+<kbd>Alt</kbd>+<kbd>V</kbd> |
| Color Picker | <kbd>Super</kbd>+<kbd>Shift</kbd>+<kbd>C</kbd> |
| Text Extractor | <kbd>Super</kbd>+<kbd>Shift</kbd>+<kbd>T</kbd> |
| OCR | <kbd>Super</kbd>+<kbd>Shift</kbd>+<kbd>O</kbd> |
| Always on Top / opacity | <kbd>Super</kbd>+<kbd>Ctrl</kbd>+<kbd>T</kbd> / <kbd>Super</kbd>+<kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>=</kbd> <kbd>−</kbd> |
| Awake | <kbd>Super</kbd>+<kbd>Ctrl</kbd>+<kbd>A</kbd> |
| Find My Mouse | double-tap left <kbd>Ctrl</kbd> |
| Mouse Highlighter / Crosshairs / Jump / Gliding cursor | <kbd>Super</kbd>+<kbd>Shift</kbd>+<kbd>H</kbd> / <kbd>Super</kbd>+<kbd>Alt</kbd>+<kbd>P</kbd> / <kbd>Super</kbd>+<kbd>Shift</kbd>+<kbd>D</kbd> / <kbd>Super</kbd>+<kbd>Alt</kbd>+<kbd>.</kbd> |
| ZoomIt: zoom / draw / break / live zoom / record / snip | <kbd>Super</kbd>+<kbd>Alt</kbd>+<kbd>1</kbd> … <kbd>6</kbd> |
| File Cleaner | <kbd>Super</kbd>+<kbd>Alt</kbd>+<kbd>F</kbd> |
| Workspaces editor | <kbd>Super</kbd>+<kbd>Ctrl</kbd>+<kbd>`</kbd> |

## Credits

Inspired by [Microsoft PowerToys](https://github.com/microsoft/PowerToys) and Sysinternals ZoomIt, and styled after Apple's Liquid Glass design language. GlassToys is an independent project and is not affiliated with Microsoft or Apple. Emoji data comes from GTK's bundled CLDR annotations; text recognition from [Tesseract](https://github.com/tesseract-ocr/tesseract).

Released under the [MIT licence](LICENSE).
