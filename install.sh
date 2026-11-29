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
if [[ "${XDG_SESSION_TYPE:-x11}" == "wayland" ]]; then
    dim "  ! You're on Wayland: most utilities need an X11 session (“Ubuntu on Xorg” on the login screen)."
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

bold "Starting GlassToys"
"$BIN_DIR/glasstoys" shortcuts install >/dev/null
"$BIN_DIR/glasstoys" settings >/dev/null 2>&1 || true
echo
bold "Done. GlassToys is running and starts at login."
echo "  Open settings:   glasstoys    (or find “GlassToys” in your apps)"
echo "  Shortcuts:       glasstoys shortcuts list"
case ":$PATH:" in *":$BIN_DIR:"*) ;; *) dim "  Note: $BIN_DIR isn't on your PATH yet; log out and back in.";; esac
