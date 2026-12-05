#!/usr/bin/env bash
# Install GlassToys for the current user (no root needed).
#   ./install.sh            install or update, then start GlassToys
#   ./install.sh --deps     also install the optional system packages with apt (asks for your password)
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/glasstoys/app"
BIN_DIR="$HOME/.local/bin"
APPS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICON_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps"
EXT_UUID="glasstoys@sudipnext.github.io"
EXT_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/gnome-shell/extensions/$EXT_UUID"

bold() { printf '\033[1m%s\033[0m\n' "$*"; }
dim() { printf '\033[2m%s\033[0m\n' "$*"; }

if [[ "${1:-}" == "--deps" ]]; then
    bold "Installing optional packages…"
    sudo apt-get install -y python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-wnck-3.0 \
        python3-pil tesseract-ocr ffmpeg xclip
fi

bold "Checking requirements"
python3 - <<'EOF'
import sys
missing = []
try:
    import gi
    gi.require_version("Gtk", "3.0"); gi.require_version("Wnck", "3.0")
    from gi.repository import Gtk, Wnck  # noqa
except Exception as e:
    missing.append(f"GTK 3 / libwnck for Python ({e})")
try:
    import cairo  # noqa
except Exception:
    missing.append("python3-gi-cairo")
if missing:
    print("  ✗ Missing: " + ", ".join(missing))
    print("    Install with: sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-wnck-3.0")
    sys.exit(1)
print("  ✓ Python, GTK 3 and libwnck")
EOF
for tool in tesseract ffmpeg; do
    if command -v "$tool" >/dev/null; then echo "  ✓ $tool"; else dim "  · $tool not found (optional; ./install.sh --deps installs it)"; fi
done
python3 -c "import PIL" 2>/dev/null && echo "  ✓ Pillow" || dim "  · Pillow not found (optional: smoother glass blur, better OCR)"
HAVE_SHELL=0
if command -v gnome-shell >/dev/null; then
    HAVE_SHELL=1
    shell_major="$(gnome-shell --version 2>/dev/null | grep -o '[0-9]\+' | head -1 || true)"
    if [[ -n "$shell_major" && "$shell_major" -lt 45 ]]; then
        dim "  ! GNOME Shell $shell_major is too old for the GlassToys Shell Bridge (needs 45 or newer):"
        dim "    on Wayland only Awake and File Cleaner will work. Log in to an X11 session for the rest."
        HAVE_SHELL=0
    else
        echo "  ✓ GNOME Shell ${shell_major:-?}"
    fi
elif [[ "${XDG_SESSION_TYPE:-x11}" == "wayland" ]]; then
    dim "  ! This Wayland desktop isn't GNOME: most utilities need an X11 session."
fi

bold "Installing to $APP_DIR"
"$BIN_DIR/glasstoys" quit >/dev/null 2>&1 || true
mkdir -p "$APP_DIR" "$BIN_DIR" "$APPS_DIR" "$ICON_DIR"
rm -rf "$APP_DIR/glasstoys"
cp -r "$SRC/glasstoys" "$APP_DIR/"
find "$APP_DIR" -name "__pycache__" -prune -exec rm -rf {} +
cat > "$BIN_DIR/glasstoys" <<EOF
#!/usr/bin/env python3
import sys
sys.path.insert(0, "$APP_DIR")
from glasstoys.__main__ import main
sys.exit(main())
EOF
chmod +x "$BIN_DIR/glasstoys"
cp "$SRC/data/glasstoys.svg" "$ICON_DIR/glasstoys.svg"
sed "s|^Exec=.*|Exec=$BIN_DIR/glasstoys settings|" "$SRC/data/glasstoys.desktop" > "$APPS_DIR/glasstoys.desktop"
gtk-update-icon-cache -q "${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor" 2>/dev/null || true
update-desktop-database -q "$APPS_DIR" 2>/dev/null || true

BRIDGE_WAS_RUNNING=0
if [[ "$HAVE_SHELL" == 1 ]]; then
    bold "Installing the GlassToys Shell Bridge (GNOME Shell extension)"
    # On Wayland only GNOME Shell may capture the screen, move the pointer, type or arrange
    # windows; this small extension offers exactly that to the GlassToys daemon and nobody else.
    if gdbus call --session --dest org.freedesktop.DBus --object-path /org/freedesktop/DBus \
            --method org.freedesktop.DBus.NameHasOwner io.github.sudipnext.GlassToys.Shell 2>/dev/null | grep -q true; then
        BRIDGE_WAS_RUNNING=1
    fi
    mkdir -p "$(dirname "$EXT_DIR")"
    rm -rf "$EXT_DIR"
    cp -r "$SRC/shell-extension/$EXT_UUID" "$EXT_DIR"
    python3 - "$EXT_UUID" "${XDG_DATA_HOME:-$HOME/.local/share}/glasstoys" <<'EOF'
import os, sys
from gi.repository import Gio
uuid, data = sys.argv[1], sys.argv[2]
shell = Gio.Settings.new("org.gnome.shell")
enabled = list(shell.get_strv("enabled-extensions"))
if uuid not in enabled:
    shell.set_strv("enabled-extensions", enabled + [uuid])
disabled = list(shell.get_strv("disabled-extensions"))
if uuid in disabled:
    shell.set_strv("disabled-extensions", [u for u in disabled if u != uuid])
if shell.get_boolean("disable-user-extensions"):
    print("  ! Extensions are switched off in the Extensions app: switch them on to use GlassToys on Wayland.")
# Let GlassToys' full-screen overlays take the keyboard under Xwayland (only GlassToys' windows).
try:
    w = Gio.Settings.new("org.gnome.mutter.wayland")
    rules = list(w.get_strv("xwayland-grab-access-rules"))
    if "glasstoys" not in rules:
        w.set_strv("xwayland-grab-access-rules", rules + ["glasstoys"])
    if not w.get_boolean("xwayland-allow-grabs"):
        os.makedirs(data, exist_ok=True)
        open(os.path.join(data, "xwayland-grabs-were-off"), "w").close()
        w.set_boolean("xwayland-allow-grabs", True)
except Exception:
    pass
Gio.Settings.sync()
print("  ✓ Installed and enabled")
EOF
fi

bold "Starting GlassToys"
"$BIN_DIR/glasstoys" shortcuts install >/dev/null
"$BIN_DIR/glasstoys" settings >/dev/null 2>&1 || true
echo
bold "Done. GlassToys is running and starts at login."
echo "  Open settings:   glasstoys    (or find “GlassToys” in your apps)"
echo "  Shortcuts:       glasstoys shortcuts list"
case ":$PATH:" in *":$BIN_DIR:"*) ;; *) dim "  Note: $BIN_DIR isn't on your PATH yet; log out and back in.";; esac
if [[ "$HAVE_SHELL" == 1 && "${XDG_SESSION_TYPE:-}" == "wayland" ]]; then
    echo
    if [[ "$BRIDGE_WAS_RUNNING" == 1 ]]; then
        bold "Log out and back in to load the updated Shell Bridge."
    else
        bold "One more step: log out and back in once."
        echo "  GNOME loads new Shell extensions at login. Until then GlassToys runs with only"
        echo "  Awake and File Cleaner, and switches to all twelve utilities by itself afterwards."
    fi
fi
