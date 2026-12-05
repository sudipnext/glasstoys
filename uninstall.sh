#!/usr/bin/env bash
# Remove GlassToys. Your settings and saved data are kept unless you pass --purge.
set -uo pipefail

DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
GT="$HOME/.local/bin/glasstoys"

if [[ -x "$GT" ]]; then
    "$GT" shortcuts remove >/dev/null 2>&1
    "$GT" quit >/dev/null 2>&1
else
    python3 -c "import sys; sys.path.insert(0, '$(dirname "$0")'); from glasstoys.shortcuts import ShortcutManager; ShortcutManager([]).remove_all()" 2>/dev/null
fi
gsettings set org.gnome.desktop.a11y.applications screen-magnifier-enabled false 2>/dev/null

# The GlassToys Shell Bridge (GNOME Shell extension used on Wayland)
EXT_UUID="glasstoys@sudipnext.github.io"
gnome-extensions disable "$EXT_UUID" >/dev/null 2>&1
rm -rf "$DATA/gnome-shell/extensions/$EXT_UUID"
python3 - "$EXT_UUID" "$DATA/glasstoys" "${XDG_CACHE_HOME:-$HOME/.cache}/glasstoys/shell-state.json" <<'EOF' 2>/dev/null
import json, os, sys
from gi.repository import Gio
uuid, data, state_file = sys.argv[1:4]
shell = Gio.Settings.new("org.gnome.shell")
shell.set_strv("enabled-extensions", [u for u in shell.get_strv("enabled-extensions") if u != uuid])
# settings the bridge borrowed for Ctrl taps, if it couldn't give them back itself
try:
    state = json.load(open(state_file))
except (OSError, ValueError):
    state = {}
if state.get("locate_pointer") is False:
    Gio.Settings.new("org.gnome.desktop.interface").set_boolean("locate-pointer", False)
if "locate_pointer_key" in state:
    Gio.Settings.new("org.gnome.mutter").set_string("locate-pointer-key", state["locate_pointer_key"])
try:
    w = Gio.Settings.new("org.gnome.mutter.wayland")
    w.set_strv("xwayland-grab-access-rules", [r for r in w.get_strv("xwayland-grab-access-rules") if r != "glasstoys"])
    marker = os.path.join(data, "xwayland-grabs-were-off")
    if os.path.exists(marker):
        w.set_boolean("xwayland-allow-grabs", False)
        os.remove(marker)
except Exception:
    pass
Gio.Settings.sync()
EOF

rm -rf "$DATA/glasstoys/app"
rm -f "$GT" "$DATA/applications/glasstoys.desktop" "$DATA/icons/hicolor/scalable/apps/glasstoys.svg" \
      "$HOME/.config/autostart/glasstoys.desktop" "$DATA"/applications/glasstoys-workspace-*.desktop

if [[ "${1:-}" == "--purge" ]]; then
    rm -rf "$DATA/glasstoys" "${XDG_CONFIG_HOME:-$HOME/.config}/glasstoys" "${XDG_CACHE_HOME:-$HOME/.cache}/glasstoys" \
           "$HOME/.local/state/glasstoys"
    echo "GlassToys and all of its settings and data were removed."
else
    echo "GlassToys was removed. Settings are still in ~/.config/glasstoys (run with --purge to delete them)."
fi
