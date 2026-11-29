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
