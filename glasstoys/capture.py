"""Screen capture, monitor geometry and the blur used for glass backdrops."""

import os
import urllib.parse

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
import cairo
from gi.repository import Gdk, GdkPixbuf, Gio

from . import gshell

try:
    from PIL import Image, ImageEnhance, ImageFilter
except ImportError:          # Pillow is optional: fall back to a scale-down blur
    Image = None


def screen_size():
    s = Gdk.Screen.get_default()
    return s.get_width(), s.get_height()


def monitors():
    """List of dicts: x, y, width, height, primary, name, index."""
    d = Gdk.Display.get_default()
    out = []
    for i in range(d.get_n_monitors()):
        m = d.get_monitor(i)
        g = m.get_geometry()
        out.append(dict(index=i, x=g.x, y=g.y, width=g.width, height=g.height, primary=m.is_primary(),
                        name=m.get_model() or f"Display {i + 1}", scale=m.get_scale_factor(),
                        workarea=m.get_workarea()))
    out.sort(key=lambda m: (m["x"], m["y"]))
    for n, m in enumerate(out):
        m["number"] = n + 1
    return out


def pointer_position():
    if gshell.active():             # Xwayland only knows the pointer while it's over an X11 window
        return gshell.Bridge.get().pointer()[:2]
    seat = Gdk.Display.get_default().get_default_seat()
    _, x, y = seat.get_pointer().get_position()
    return x, y


def monitor_at(x, y):
    for m in monitors():
        if m["x"] <= x < m["x"] + m["width"] and m["y"] <= y < m["y"] + m["height"]:
            return m
    return monitors()[0]


def monitor_at_pointer():
    return monitor_at(*pointer_position())


def grab(x=0, y=0, w=None, h=None):
    """Capture a screen rectangle (whole X screen by default) as a GdkPixbuf."""
    if gshell.active():
        if w is None:
            w, h = screen_size()
        return gshell.Bridge.get().screenshot(int(x), int(y), int(w), int(h))
    root = Gdk.get_default_root_window()
    if w is None:
        w, h = root.get_width(), root.get_height()
    return Gdk.pixbuf_get_from_window(root, int(x), int(y), int(w), int(h))


def grab_scaled(scale, rect=None):
    """A smaller capture for thumbnails and blurred backdrops: (pixbuf, actual scale).
    On Wayland the shell renders it at the small size directly, which is far cheaper."""
    if rect is None:
        sw, sh = screen_size()
        rect = (0, 0, sw, sh)
    x, y, w, h = (int(v) for v in rect)
    if gshell.active():
        pb = gshell.Bridge.get().screenshot(x, y, w, h, scale=scale)
        return pb, pb.get_width() / max(1, w)
    pb = grab(x, y, w, h)
    if pb is None or scale >= 0.999:
        return pb, 1.0
    sw, sh = max(1, int(w * scale)), max(1, int(h * scale))
    return pb.scale_simple(sw, sh, GdkPixbuf.InterpType.BILINEAR), sw / max(1, w)


def freeze():
    """A frozen frame held by GNOME Shell (gshell.Frozen) on Wayland, else None."""
    if not gshell.active():
        return None
    sw, sh = screen_size()
    try:
        return gshell.Frozen(gshell.Bridge.get(), sw, sh)
    except Exception as e:
        print("[glasstoys] could not freeze the screen:", e, flush=True)
        return None


def pixbuf_to_surface(pb):
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, pb.get_width(), pb.get_height())
    cr = cairo.Context(surf)
    Gdk.cairo_set_source_pixbuf(cr, pb, 0, 0)
    cr.paint()
    return surf


def pixbuf_to_pil(pb):
    mode = "RGBA" if pb.get_has_alpha() else "RGB"
    return Image.frombuffer(mode, (pb.get_width(), pb.get_height()), pb.get_pixels(), "raw", mode,
                            pb.get_rowstride(), 1)


def pil_to_surface(im):
    im = im.convert("RGBA")
    data = bytearray(im.tobytes("raw", "BGRa"))
    stride = cairo.ImageSurface.format_stride_for_width(cairo.FORMAT_ARGB32, im.width)
    if stride != im.width * 4:
        rows = [data[i * im.width * 4:(i + 1) * im.width * 4] + bytes(stride - im.width * 4)
                for i in range(im.height)]
        data = bytearray(b"".join(rows))
    return cairo.ImageSurface.create_for_data(data, cairo.FORMAT_ARGB32, im.width, im.height, stride)


def pil_to_pixbuf(im):
    im = im.convert("RGBA")
    data = im.tobytes()
    from gi.repository import GLib
    return GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(data), GdkPixbuf.Colorspace.RGB, True, 8,
                                           im.width, im.height, im.width * 4)


class Backdrop:
    """A blurred, down-scaled copy of some screen area, drawn back at screen coordinates."""

    def __init__(self, surface, scale, origin=(0, 0)):
        self.surface = surface
        self.scale = scale
        self.origin = origin       # screen coordinates of the surface's top-left pixel

    def paint(self, cr, screen_x, screen_y):
        """Paint so that the backdrop lines up with the screen, given the screen position
        of the cairo context's (0, 0)."""
        cr.save()
        cr.translate(self.origin[0] - screen_x, self.origin[1] - screen_y)
        cr.scale(1 / self.scale, 1 / self.scale)
        cr.set_source_surface(self.surface, 0, 0)
        cr.get_source().set_filter(cairo.FILTER_BILINEAR)
        cr.get_source().set_extend(cairo.EXTEND_PAD)
        cr.paint()
        cr.restore()


def blur(pb, radius=28, saturation=1.6, brightness=1.0, scale=0.25, origin=(0, 0), src_scale=1.0):
    """Make a Backdrop from a pixbuf: shrink, gaussian blur, boost colour ("vibrancy").
    `src_scale` says how much `pb` is already shrunk compared with the screen."""
    k = scale / src_scale
    w, h = max(1, int(pb.get_width() * k)), max(1, int(pb.get_height() * k))
    if Image is not None:
        im = pixbuf_to_pil(pb).convert("RGB").resize((w, h), Image.BILINEAR)
        im = im.filter(ImageFilter.GaussianBlur(max(1.0, radius * scale)))
        if saturation != 1.0:
            im = ImageEnhance.Color(im).enhance(saturation)
        if brightness != 1.0:
            im = ImageEnhance.Brightness(im).enhance(brightness)
        return Backdrop(pil_to_surface(im), scale, origin)
    # no Pillow: repeated bilinear down/up-scaling approximates a blur well enough
    small = pb.scale_simple(max(1, w // 4), max(1, h // 4), GdkPixbuf.InterpType.BILINEAR)
    small = small.scale_simple(w, h, GdkPixbuf.InterpType.BILINEAR)
    return Backdrop(pixbuf_to_surface(small), scale, origin)


BACKDROP_SCALE = 0.25
# Screen pixels captured around a window's glass rect. The backdrop blur (radius 28 at scale 0.25,
# i.e. sigma 7 small pixels) reaches about 3 sigma = 84 screen pixels, so with this margin the
# pixels under the glass blur exactly as they would in a full-screen capture. It also covers the
# few pixels a window slides while fading in.
BACKDROP_PAD = 96


def backdrop_rect(x, y, w, h, pad=BACKDROP_PAD, scale=BACKDROP_SCALE):
    """The screen rect to capture for a glass panel at (x, y, w, h): padded for the blur, snapped
    outward to the down-scaled pixel grid (so it samples like a full-screen capture) and clipped
    to the screen."""
    sw, sh = screen_size()
    step = max(1, int(round(1 / scale)))
    x0 = max(0, (int(x) - pad) // step * step)
    y0 = max(0, (int(y) - pad) // step * step)
    x1 = min(sw, -(-(int(x + w) + pad) // step) * step)
    y1 = min(sh, -(-(int(y + h) + pad) // step) * step)
    return x0, y0, max(1, x1 - x0), max(1, y1 - y0)


def screen_backdrop(rect=None, **kw):
    """Blurred capture of the screen (or of `rect` = (x, y, w, h)) as it looks right now."""
    if rect is None:
        sw, sh = screen_size()
        rect = (0, 0, sw, sh)
    if gshell.active():
        try:
            pb, k = grab_scaled(kw.get("scale", BACKDROP_SCALE), rect)
        except Exception:
            return None
        return blur(pb, origin=(rect[0], rect[1]), src_scale=k, **kw)
    pb = grab(*rect)
    if pb is None:
        return None
    return blur(pb, origin=(rect[0], rect[1]), **kw)


_warm = False


def warm_up():
    """Run one tiny backdrop capture, so the first real one doesn't also pay for one-time setup
    (gdk-pixbuf loading its PNG module, first use of the Shell Bridge screenshot path)."""
    global _warm
    if not _warm:
        _warm = True
        try:
            screen_backdrop((0, 0, 16, 16))
        except Exception:
            pass


_wallpaper_cache = {}


def wallpaper_path(dark=True):
    try:
        s = Gio.Settings.new("org.gnome.desktop.background")
        uri = s.get_string("picture-uri-dark" if dark else "picture-uri") or s.get_string("picture-uri")
    except Exception:
        return None
    if not uri:
        return None
    path = urllib.parse.unquote(urllib.parse.urlparse(uri).path) if uri.startswith("file:") else uri
    return path if os.path.isfile(path) and not path.endswith(".xml") else None


def wallpaper_backdrop(dark=True):
    """Blurred desktop wallpaper scaled to cover the screen, for long-lived windows."""
    path = wallpaper_path(dark)
    sw, sh = screen_size()
    key = (path, sw, sh)
    if key in _wallpaper_cache:
        return _wallpaper_cache[key]
    bd = None
    if path:
        try:
            pb = GdkPixbuf.Pixbuf.new_from_file(path)
            k = max(sw / pb.get_width(), sh / pb.get_height())
            nw, nh = int(pb.get_width() * k) + 1, int(pb.get_height() * k) + 1
            pb = pb.scale_simple(nw, nh, GdkPixbuf.InterpType.BILINEAR)
            pb = pb.new_subpixbuf((nw - sw) // 2, (nh - sh) // 2, sw, sh)
            bd = blur(pb, radius=60, saturation=1.5, brightness=0.9 if dark else 1.05, scale=0.125)
        except Exception:
            bd = None
    _wallpaper_cache.clear()
    _wallpaper_cache[key] = bd
    return bd


def pixel_at(pb, x, y):
    """(r, g, b) of a pixbuf pixel."""
    n = pb.get_n_channels()
    data = pb.get_pixels()
    off = y * pb.get_rowstride() + x * n
    return data[off], data[off + 1], data[off + 2]
