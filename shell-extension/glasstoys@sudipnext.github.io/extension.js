// GlassToys Shell Bridge
//
// GNOME on Wayland only lets the compositor capture the screen, move the pointer, synthesise
// input, place other apps' windows and see global input. This extension runs inside GNOME
// Shell and offers exactly those operations to the GlassToys daemon over the session bus.
//
// Access: method calls are only accepted from processes whose command line names GlassToys,
// and events (window titles, input activity) are sent to that one client only, never
// broadcast. Screenshots are only written inside the user's runtime directory.
// No key codes or text are ever reported: only "a key was pressed" and lone Ctrl taps.

import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Meta from 'gi://Meta';
import Mtk from 'gi://Mtk';
import Shell from 'gi://Shell';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const BUS_NAME = 'io.github.sudipnext.GlassToys.Shell';
const OBJECT_PATH = '/io/github/sudipnext/GlassToys/Shell';
const IFACE_NAME = 'io.github.sudipnext.GlassToys.Shell';
const API_VERSION = 1;

const IFACE_XML = `
<node>
  <interface name="${IFACE_NAME}">
    <method name="Hello"><arg type="s" direction="out" name="info"/></method>
    <method name="Pointer">
      <arg type="i" direction="out" name="x"/><arg type="i" direction="out" name="y"/>
      <arg type="u" direction="out" name="mods"/>
    </method>
    <method name="WarpPointer"><arg type="i" direction="in" name="x"/><arg type="i" direction="in" name="y"/></method>
    <method name="Click"><arg type="u" direction="in" name="button"/></method>
    <method name="Keys"><arg type="au" direction="in" name="keyvals"/></method>
    <method name="SetCursorHidden"><arg type="b" direction="in" name="hidden"/></method>
    <method name="GrabState">
      <arg type="b" direction="out" name="shell_grab"/><arg type="u" direction="out" name="focus_serial"/>
    </method>
    <method name="Screenshot">
      <arg type="i" direction="in" name="x"/><arg type="i" direction="in" name="y"/>
      <arg type="i" direction="in" name="width"/><arg type="i" direction="in" name="height"/>
      <arg type="d" direction="in" name="scale"/><arg type="s" direction="in" name="path"/>
      <arg type="b" direction="out" name="ok"/>
    </method>
    <method name="Freeze"><arg type="u" direction="out" name="handle"/></method>
    <method name="FreezeShow">
      <arg type="u" direction="in" name="handle"/><arg type="u" direction="in" name="xid"/>
      <arg type="b" direction="out" name="ok"/>
    </method>
    <method name="FreezeView">
      <arg type="u" direction="in" name="handle"/><arg type="d" direction="in" name="scale"/>
      <arg type="d" direction="in" name="x"/><arg type="d" direction="in" name="y"/>
      <arg type="b" direction="in" name="smooth"/>
    </method>
    <method name="FreezeExport">
      <arg type="u" direction="in" name="handle"/>
      <arg type="i" direction="in" name="x"/><arg type="i" direction="in" name="y"/>
      <arg type="i" direction="in" name="width"/><arg type="i" direction="in" name="height"/>
      <arg type="s" direction="in" name="path"/><arg type="b" direction="out" name="ok"/>
    </method>
    <method name="FreezeRelease"><arg type="u" direction="in" name="handle"/></method>
    <method name="ListWindows"><arg type="s" direction="out" name="json"/></method>
    <method name="WindowAction">
      <arg type="t" direction="in" name="id"/><arg type="s" direction="in" name="action"/>
      <arg type="s" direction="in" name="args"/><arg type="s" direction="out" name="result"/>
    </method>
    <method name="FocusX11"><arg type="u" direction="in" name="xid"/><arg type="b" direction="out" name="ok"/></method>
    <method name="Watch">
      <arg type="b" direction="in" name="windows"/><arg type="b" direction="in" name="keys"/>
      <arg type="b" direction="in" name="buttons"/><arg type="s" direction="in" name="tap_key"/>
    </method>
    <method name="ScreencastStart">
      <arg type="i" direction="in" name="x"/><arg type="i" direction="in" name="y"/>
      <arg type="i" direction="in" name="width"/><arg type="i" direction="in" name="height"/>
      <arg type="s" direction="in" name="file_template"/><arg type="i" direction="in" name="framerate"/>
      <arg type="b" direction="in" name="cursor"/>
      <arg type="b" direction="out" name="ok"/><arg type="s" direction="out" name="filename"/>
    </method>
    <method name="ScreencastStop"><arg type="b" direction="out" name="ok"/></method>
    <signal name="InputEvent">
      <arg type="s" name="kind"/><arg type="i" name="code"/><arg type="b" name="pressed"/>
    </signal>
    <signal name="WindowEvent">
      <arg type="s" name="kind"/><arg type="t" name="id"/><arg type="s" name="data"/>
    </signal>
  </interface>
</node>`;

// out signature of each method (null: no return value)
const METHODS = {
    Hello: '(s)', Pointer: '(iiu)', WarpPointer: null, Click: null, Keys: null, SetCursorHidden: null, GrabState: '(bu)',
    Screenshot: '(b)', Freeze: '(u)', FreezeShow: '(b)', FreezeView: null, FreezeExport: '(b)',
    FreezeRelease: null, ListWindows: '(s)', WindowAction: '(s)', FocusX11: '(b)', Watch: null,
    ScreencastStart: '(bs)', ScreencastStop: '(b)',
};

const WINDOW_TYPES = ['normal', 'desktop', 'dock', 'dialog', 'modal_dialog', 'toolbar', 'menu', 'utility',
    'splashscreen', 'dropdown_menu', 'popup_menu', 'tooltip', 'notification', 'combo', 'dnd', 'override_other'];
const NOTIFY_PROPS = new Set(['title', 'wm-class', 'above', 'minimized', 'fullscreen', 'maximized-horizontally',
    'maximized-vertically', 'on-all-workspaces', 'skip-taskbar', 'gtk-application-id', 'window-type']);

const M = Clutter.ModifierType;
const BUTTON_MASKS = [[M.BUTTON1_MASK, 1], [M.BUTTON2_MASK, 2], [M.BUTTON3_MASK, 3]];
const ANY_BUTTON = M.BUTTON1_MASK | M.BUTTON2_MASK | M.BUTTON3_MASK | M.BUTTON4_MASK | M.BUTTON5_MASK;
const ANY_MODIFIER = M.SHIFT_MASK | M.LOCK_MASK | M.CONTROL_MASK | M.MOD1_MASK | M.MOD4_MASK |
    M.SUPER_MASK | M.HYPER_MASK | M.META_MASK | M.MOD5_MASK;
// evdev codes for X11-style button numbers
// Mutter's virtual pointer takes Clutter button numbers (1 left, 2 middle, 3 right, 8/9 back/forward)
// and translates them to evdev codes itself.
const CLUTTER_BUTTONS = new Set([1, 2, 3, 8, 9]);

const STATE_FILE = GLib.build_filenamev([GLib.get_user_cache_dir(), 'glasstoys', 'shell-state.json']);

function dbusCall(bus, name, path, iface, method, params, replyType) {
    return new Promise((resolve, reject) => {
        bus.call(name, path, iface, method, params, replyType ? new GLib.VariantType(replyType) : null,
            Gio.DBusCallFlags.NONE, -1, null, (conn, res) => {
                try {
                    resolve(conn.call_finish(res));
                } catch (e) {
                    reject(e);
                }
            });
    });
}

function cursorTracker() {
    if (global.backend?.get_cursor_tracker)
        return global.backend.get_cursor_tracker();
    return Meta.CursorTracker.get_for_display(global.display);
}

function isMaximized(w) {
    if (typeof w.is_maximized === 'function')
        return w.is_maximized();
    return w.get_maximized() === Meta.MaximizeFlags.BOTH;
}

function windowXid(w) {
    if (w.get_client_type() !== Meta.WindowClientType.X11)
        return 0;
    const m = /^0x([0-9a-f]+)/i.exec(w.get_description() || '');
    return m ? parseInt(m[1], 16) : 0;
}

function windowInfo(w) {
    const r = w.get_frame_rect();
    const ws = w.get_workspace();
    const app = Shell.WindowTracker.get_default().get_window_app(w);
    const actor = w.get_compositor_private();
    return {
        id: w.get_id(),
        xid: windowXid(w),
        title: w.get_title() || '',
        wm_class: w.get_wm_class() || '',
        wm_class_instance: w.get_wm_class_instance() || '',
        app_id: app && !app.is_window_backed() ? app.get_id() : '',
        app_name: app ? app.get_name() : '',
        gtk_app_id: w.get_gtk_application_id() || '',
        sandboxed_app_id: w.get_sandboxed_app_id() || '',
        pid: w.get_pid(),
        type: WINDOW_TYPES[w.get_window_type()] || 'normal',
        client: w.get_client_type() === Meta.WindowClientType.X11 ? 'x11' : 'wayland',
        x: r.x, y: r.y, width: r.width, height: r.height,
        minimized: w.minimized,
        maximized: isMaximized(w),
        fullscreen: w.is_fullscreen(),
        above: w.is_above(),
        skip_taskbar: w.is_skip_taskbar(),
        sticky: w.is_on_all_workspaces(),
        workspace: ws ? ws.index() : -1,
        opacity: actor ? actor.opacity / 255 : 1,
        focused: global.display.get_focus_window() === w,
    };
}

function findWindow(id) {
    for (const w of global.display.list_all_windows()) {
        if (w.get_id() === id)
            return w;
    }
    return null;
}

class Bridge {
    constructor(ext) {
        this._ext = ext;
        this._allowed = new Map();           // unique bus name -> bool
        this._client = null;                 // unique bus name that receives events
        this._clientWatch = 0;
        this._tracked = new Map();           // MetaWindow -> [signal ids]
        this._announced = new Set();
        this._lastSent = new Map();
        this._dirty = new Set();
        this._flushId = 0;
        this._displaySigs = [];
        this._workspaceSigs = [];
        this._watchWindows = false;
        this._btnPoll = 0;
        this._lastMods = 0;
        this._keysOn = false;
        this._idleWatch = 0;
        this._keyCheck = 0;
        this._tapCount = 0;
        this._activeWatch = 0;
        this._locateSig = 0;
        this._cursorHidden = false;
        this._keyboard = null;
        this._pointer = null;
        this._screencasting = false;
        this._frozen = new Map();            // handle -> {content, scale, actor, timeout}
        this._frozenSeq = 0;
        this._state = this._loadState();
        this._restoreSettings();

        const service = {};
        for (const [name, outSig] of Object.entries(METHODS))
            service[`${name}Async`] = (params, invocation) => this._dispatch(name, outSig, params, invocation);
        // counts focus changes, so an overlay can tell its Xwayland keyboard grab may be gone
        this._focusSerial = 0;
        this._focusSerialSig = global.display.connect('notify::focus-window', () => this._focusSerial++);
        this._impl = Gio.DBusExportedObject.wrapJSObject(IFACE_XML, service);
        this._impl.export(Gio.DBus.session, OBJECT_PATH);
        this._nameId = Gio.bus_own_name_on_connection(Gio.DBus.session, BUS_NAME,
            Gio.BusNameOwnerFlags.REPLACE, null, null);
    }

    destroy() {
        global.display.disconnect(this._focusSerialSig);
        this._resetClient();
        if (this._screencasting)
            this._mScreencastStop().catch(() => {});
        Gio.bus_unown_name(this._nameId);
        this._impl.unexport();
        this._impl = null;
        this._keyboard = null;
        this._pointer = null;
    }

    // ── access control and dispatch ────────────────────────────────────
    async _authorized(sender) {
        if (this._allowed.has(sender))
            return this._allowed.get(sender);
        let ok = false;
        try {
            const reply = await dbusCall(Gio.DBus.session, 'org.freedesktop.DBus', '/org/freedesktop/DBus',
                'org.freedesktop.DBus', 'GetConnectionUnixProcessID', new GLib.Variant('(s)', [sender]), '(u)');
            const [pid] = reply.deepUnpack();
            const [, bytes] = GLib.file_get_contents(`/proc/${pid}/cmdline`);
            const cmd = new TextDecoder().decode(bytes).split('\0');
            ok = cmd.some(a => /(^|\/)glasstoys(\/|$|\.)|glasstoys\/__main__|^-mglasstoys$/.test(a)) ||
                cmd.join(' ').includes('-m glasstoys');
        } catch (e) {
            ok = false;
        }
        if (this._allowed.size > 64)
            this._allowed.clear();
        this._allowed.set(sender, ok);
        return ok;
    }

    _dispatch(name, outSig, params, invocation) {
        const sender = invocation.get_sender();
        this._authorized(sender).then(ok => {
            if (!ok) {
                invocation.return_dbus_error('org.freedesktop.DBus.Error.AccessDenied',
                    'Only the GlassToys daemon may use this service');
                return null;
            }
            return Promise.resolve(this[`_m${name}`](...params, sender)).then(res => {
                invocation.return_value(outSig ? new GLib.Variant(outSig, res) : null);
            });
        }).catch(e => {
            try {
                invocation.return_dbus_error('io.github.sudipnext.GlassToys.Error.Failed', String(e?.message ?? e));
            } catch (_) {
                // the caller went away
            }
        });
    }

    _setClient(sender) {
        if (this._client === sender)
            return;
        this._resetClient();
        this._client = sender;
        this._clientWatch = Gio.bus_watch_name_on_connection(Gio.DBus.session, sender,
            Gio.BusNameWatcherFlags.NONE, null, () => this._resetClient());
    }

    _resetClient() {
        if (this._clientWatch)
            Gio.bus_unwatch_name(this._clientWatch);
        this._clientWatch = 0;
        this._client = null;
        this._setWindowWatch(false);
        this._setInput(false, false, '');
        this._mSetCursorHidden(false);
        for (const handle of [...this._frozen.keys()])
            this._mFreezeRelease(handle);
    }

    _emit(signal, variant) {
        if (!this._client)
            return;
        try {
            Gio.DBus.session.emit_signal(this._client, OBJECT_PATH, IFACE_NAME, signal, variant);
        } catch (e) {
            // client gone
        }
    }

    // ── methods ────────────────────────────────────────────────────────
    _mHello() {
        return [JSON.stringify({
            api: API_VERSION,
            version: this._ext.metadata.version,
            display: GLib.getenv('DISPLAY') || '',
            stage: [global.stage.width, global.stage.height],
            screen: [global.screen_width, global.screen_height],
        })];
    }

    _mPointer() {
        const [x, y, mods] = global.get_pointer();
        return [x, y, mods];
    }

    _mWarpPointer(x, y) {
        Clutter.get_default_backend().get_default_seat().warp_pointer(x, y);
    }

    _device(kind) {
        const seat = Clutter.get_default_backend().get_default_seat();
        if (kind === 'keyboard') {
            this._keyboard ??= seat.create_virtual_device(Clutter.InputDeviceType.KEYBOARD_DEVICE);
            return this._keyboard;
        }
        this._pointer ??= seat.create_virtual_device(Clutter.InputDeviceType.POINTER_DEVICE);
        return this._pointer;
    }

    _mClick(button) {
        const dev = this._device('pointer');
        const code = CLUTTER_BUTTONS.has(button) ? button : 1;
        const t = GLib.get_monotonic_time();
        dev.notify_button(t, code, Clutter.ButtonState.PRESSED);
        dev.notify_button(t + 2000, code, Clutter.ButtonState.RELEASED);
    }

    _mKeys(keyvals) {
        const dev = this._device('keyboard');
        let t = GLib.get_monotonic_time();
        for (const kv of keyvals)
            dev.notify_keyval(t += 1000, kv, Clutter.KeyState.PRESSED);
        for (const kv of [...keyvals].reverse())
            dev.notify_keyval(t += 1000, kv, Clutter.KeyState.RELEASED);
    }

    // Is GNOME Shell itself holding the input (a menu, the overview)? An Xwayland keyboard grab
    // made meanwhile is lost, and the client has to make it again once this turns false.
    _mGrabState() {
        return [global.stage.get_grab_actor() !== null, this._focusSerial];
    }

    _mSetCursorHidden(hidden) {
        hidden = !!hidden;
        if (hidden === this._cursorHidden)
            return;
        const tracker = cursorTracker();
        if (tracker.inhibit_cursor_visibility)
            hidden ? tracker.inhibit_cursor_visibility() : tracker.uninhibit_cursor_visibility();
        else
            tracker.set_pointer_visible(!hidden);
        this._cursorHidden = hidden;
    }

    _outputStream(path) {
        const runtime = GLib.get_user_runtime_dir();
        const file = Gio.File.new_for_path(path);
        const parent = file.get_parent()?.get_path();
        if (!parent || !GLib.canonicalize_filename(parent, null).startsWith(runtime))
            throw new Error('images may only be written to the runtime directory');
        return file.replace(null, false, Gio.FileCreateFlags.PRIVATE | Gio.FileCreateFlags.REPLACE_DESTINATION, null);
    }

    // PNG-encode part of a texture; x, y, width, height are in texture pixels (-1: everything)
    _encode(texture, x, y, width, height, path) {
        const stream = this._outputStream(path);
        return new Promise((resolve, reject) => {
            Shell.Screenshot.composite_to_stream(texture, x, y, width, height, 1, null, 0, 0, 1, stream,
                (_o, res) => {
                    try {
                        Shell.Screenshot.composite_to_stream_finish(res);
                        stream.close(null);
                        resolve([true]);
                    } catch (e) {
                        try {
                            stream.close(null);
                        } catch (_) {}
                        reject(e);
                    }
                });
        });
    }

    // Capture a screen area (everything when width/height <= 0). A scale below 1 renders the stage
    // straight into a smaller texture, which is much cheaper to encode: ideal for blurred backdrops.
    _mScreenshot(x, y, width, height, scale, path) {
        if (width <= 0 || height <= 0)
            [x, y, width, height] = [0, 0, global.stage.width, global.stage.height];
        if (scale > 0 && scale < 0.999) {
            const rect = new Mtk.Rectangle({x, y, width, height});
            const content = global.stage.paint_to_content(rect, scale, null, Clutter.PaintFlag.NO_CURSORS);
            return this._encode(content.get_texture(), 0, 0, -1, -1, path);
        }
        const stream = this._outputStream(path);
        const shooter = new Shell.Screenshot();
        return new Promise((resolve, reject) => {
            shooter.screenshot_area(x, y, width, height, stream, (obj, res) => {
                try {
                    obj.screenshot_area_finish(res);
                    stream.close(null);
                    resolve([true]);
                } catch (e) {
                    try {
                        stream.close(null);
                    } catch (_) {}
                    reject(e);
                }
            });
        });
    }

    // ── frozen frames ─────────────────────────────────────────────────
    // A frozen frame is the whole stage captured into a texture (a few ms, no encoding). It can
    // be shown underneath one of GlassToys' own transparent overlay windows, panned and zoomed
    // there by the compositor, and exported piece by piece as the overlay needs real pixels.
    async _mFreeze() {
        const shooter = new Shell.Screenshot();
        const [content, scale] = await new Promise((resolve, reject) => {
            shooter.screenshot_stage_to_content((obj, res) => {
                try {
                    resolve(obj.screenshot_stage_to_content_finish(res));
                } catch (e) {
                    reject(e);
                }
            });
        });
        const handle = ++this._frozenSeq;
        // never keep a full-screen texture around for long if the client forgets it
        const timeout = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 600, () => {
            const frame = this._frozen.get(handle);
            if (frame) {
                frame.timeout = 0;
                this._mFreezeRelease(handle);
            }
            return GLib.SOURCE_REMOVE;
        });
        this._frozen.set(handle, {content, scale, actor: null, timeout});
        return [handle];
    }

    _frame(handle) {
        const f = this._frozen.get(handle);
        if (!f)
            throw new Error('no such frozen frame');
        return f;
    }

    _mFreezeShow(handle, xid) {
        const f = this._frame(handle);
        return new Promise(resolve => {
            let tries = 0;
            const attach = () => {
                if (!this._frozen.has(handle))
                    return resolve([false]);
                const w = global.display.list_all_windows().find(win => windowXid(win) === xid);
                const parent = w?.get_compositor_private();
                if (!parent) {
                    if (++tries > 150)
                        return resolve([false]);
                    GLib.timeout_add(GLib.PRIORITY_DEFAULT, 10, () => {
                        attach();
                        return GLib.SOURCE_REMOVE;
                    });
                    return undefined;
                }
                const actor = new Clutter.Actor({
                    content: f.content,
                    x: -parent.x, y: -parent.y,
                    width: global.stage.width, height: global.stage.height,
                    reactive: false,
                });
                actor.connect('destroy', () => {
                    if (f.actor === actor)
                        f.actor = null;
                });
                f.actor?.destroy();
                f.actor = actor;
                f.parent = parent;
                parent.insert_child_below(actor, null);
                return resolve([true]);
            };
            attach();
        });
    }

    _mFreezeView(handle, scale, x, y, smooth) {
        const f = this._frame(handle);
        if (!f.actor)
            return;
        const s = Math.max(1, scale);
        f.actor.set_scale(s, s);
        f.actor.set_position(-f.parent.x - x * s, -f.parent.y - y * s);
        const filter = smooth || s < 1.01 ? Clutter.ScalingFilter.TRILINEAR : Clutter.ScalingFilter.NEAREST;
        f.actor.set_content_scaling_filters(filter, Clutter.ScalingFilter.LINEAR);
    }

    _mFreezeExport(handle, x, y, width, height, path) {
        const f = this._frame(handle);
        const k = f.scale || 1;
        const texture = f.content.get_texture();
        const tw = texture.get_width(), th = texture.get_height();
        const px = Math.max(0, Math.round(x * k)), py = Math.max(0, Math.round(y * k));
        const pw = Math.min(tw - px, Math.round(width * k)), ph = Math.min(th - py, Math.round(height * k));
        if (pw <= 0 || ph <= 0)
            throw new Error('empty area');
        return this._encode(texture, px, py, pw, ph, path);
    }

    _mFreezeRelease(handle) {
        const f = this._frozen.get(handle);
        if (!f)
            return;
        this._frozen.delete(handle);
        if (f.timeout)
            GLib.source_remove(f.timeout);
        f.actor?.destroy();
        f.actor = null;
        f.content = null;
    }

    _mListWindows() {
        const all = global.display.list_all_windows().filter(w => !w.is_override_redirect());
        const stacked = global.display.sort_windows_by_stacking(all);
        const focus = global.display.get_focus_window();
        const wsm = global.workspace_manager;
        return [JSON.stringify({
            windows: stacked.map(windowInfo),
            focus: focus ? focus.get_id() : 0,
            workspace: wsm.get_active_workspace_index(),
            n_workspaces: wsm.get_n_workspaces(),
        })];
    }

    _mWindowAction(id, action, argsJson) {
        const w = findWindow(id);
        if (!w)
            throw new Error('no such window');
        const args = argsJson ? JSON.parse(argsJson) : {};
        const now = global.get_current_time();
        let result = true;
        switch (action) {
        case 'activate':
            Main.activateWindow(w);
            break;
        case 'close':
            w.delete(now);
            break;
        case 'minimize':
            w.minimize();
            break;
        case 'unminimize':
            w.unminimize();
            break;
        case 'maximize':
            if (w.minimized)
                w.unminimize();
            if (Meta.Window.prototype.set_maximize_flags)
                w.maximize();
            else
                w.maximize(Meta.MaximizeFlags.BOTH);
            break;
        case 'unmaximize':
            if (Meta.Window.prototype.set_unmaximize_flags)
                w.unmaximize();
            else
                w.unmaximize(Meta.MaximizeFlags.BOTH);
            break;
        case 'fullscreen':
            if (args.on)
                w.make_fullscreen();
            else
                w.unmake_fullscreen();
            break;
        case 'above':
            if (args.on)
                w.make_above();
            else
                w.unmake_above();
            break;
        case 'move_resize':
            if (w.is_fullscreen())
                w.unmake_fullscreen();
            if (isMaximized(w))
                this._mWindowAction(id, 'unmaximize', '');
            w.move_resize_frame(true, args.x, args.y, args.width, args.height);
            // A Wayland client that can't take the size (below its minimum) answers with another
            // one, and Mutter then keeps the old position: put it where it was asked once more.
            for (const ms of [120, 400]) {
                GLib.timeout_add(GLib.PRIORITY_DEFAULT, ms, () => {
                    if (!w.get_compositor_private())      // closed meanwhile
                        return GLib.SOURCE_REMOVE;
                    const r = w.get_frame_rect();
                    if (!w.is_fullscreen() && !isMaximized(w) && (r.x !== args.x || r.y !== args.y))
                        w.move_frame(true, args.x, args.y);
                    return GLib.SOURCE_REMOVE;
                });
            }
            break;
        case 'workspace':
            if (args.index < 0) {
                w.stick();
            } else {
                if (w.is_on_all_workspaces())
                    w.unstick();
                w.change_workspace_by_index(args.index, false);
            }
            break;
        case 'set_opacity': {
            const actor = w.get_compositor_private();
            if (actor)
                actor.opacity = Math.round(255 * Math.max(0.05, Math.min(1, args.value)));
            result = actor ? actor.opacity / 255 : 1;
            break;
        }
        case 'info':
            result = windowInfo(w);
            break;
        default:
            throw new Error(`unknown window action ${action}`);
        }
        return [JSON.stringify(result)];
    }

    // Focus one of GlassToys' own Xwayland windows (activation from the daemon itself would be
    // refused by focus-stealing prevention). Waits a moment for the window to be mapped.
    _mFocusX11(xid) {
        return new Promise(resolve => {
            let tries = 0;
            const attempt = () => {
                const w = global.display.list_all_windows().find(win => windowXid(win) === xid);
                if (w && !w.is_override_redirect()) {
                    Main.activateWindow(w, global.get_current_time());
                    return resolve([true]);
                }
                if (w || ++tries > 100)
                    return resolve([false]);
                GLib.timeout_add(GLib.PRIORITY_DEFAULT, 10, () => {
                    attempt();
                    return GLib.SOURCE_REMOVE;
                });
                return undefined;
            };
            attempt();
        });
    }

    _mWatch(windows, keys, buttons, tapKey, sender) {
        this._setClient(sender);
        this._setWindowWatch(windows);
        this._setInput(keys, buttons, tapKey);
    }

    async _mScreencastStart(x, y, width, height, template, framerate, cursor) {
        const options = {
            'draw-cursor': new GLib.Variant('b', cursor),
            'framerate': new GLib.Variant('i', framerate),
        };
        let reply;
        if (width > 0 && height > 0) {
            reply = await dbusCall(Gio.DBus.session, 'org.gnome.Shell.Screencast', '/org/gnome/Shell/Screencast',
                'org.gnome.Shell.Screencast', 'ScreencastArea',
                new GLib.Variant('(iiiisa{sv})', [x, y, width, height, template, options]), '(bs)');
        } else {
            reply = await dbusCall(Gio.DBus.session, 'org.gnome.Shell.Screencast', '/org/gnome/Shell/Screencast',
                'org.gnome.Shell.Screencast', 'Screencast', new GLib.Variant('(sa{sv})', [template, options]), '(bs)');
        }
        const [ok, filename] = reply.deepUnpack();
        // GNOME's own recording indicator is left alone: it can only stop recordings it started.
        // GlassToys shows its own red dot in the top bar.
        this._screencasting = ok;
        return [ok, filename];
    }

    async _mScreencastStop() {
        const reply = await dbusCall(Gio.DBus.session, 'org.gnome.Shell.Screencast', '/org/gnome/Shell/Screencast',
            'org.gnome.Shell.Screencast', 'StopScreencast', null, '(b)');
        this._screencasting = false;
        return reply.deepUnpack();
    }

    // ── window events ─────────────────────────────────────────────────
    _setWindowWatch(on) {
        if (on === this._watchWindows)
            return;
        this._watchWindows = on;
        if (on) {
            this._displaySigs = [
                global.display.connect('window-created', (_d, w) => this._track(w, true)),
                global.display.connect('notify::focus-window', () => {
                    const f = global.display.get_focus_window();
                    this._emitWindow('focus', f ? f.get_id() : 0, '');
                }),
            ];
            const wsm = global.workspace_manager;
            this._workspaceSigs = [
                wsm.connect('active-workspace-changed', () => this._emitWorkspace()),
                wsm.connect('notify::n-workspaces', () => this._emitWorkspace()),
            ];
            for (const w of global.display.list_all_windows())
                this._track(w, false);
        } else {
            this._displaySigs.forEach(id => global.display.disconnect(id));
            this._workspaceSigs.forEach(id => global.workspace_manager.disconnect(id));
            this._displaySigs = [];
            this._workspaceSigs = [];
            for (const w of [...this._tracked.keys()])
                this._untrack(w);
            if (this._flushId)
                GLib.source_remove(this._flushId);
            this._flushId = 0;
            this._dirty.clear();
            this._lastSent.clear();
            this._announced.clear();
        }
    }

    _emitWindow(kind, id, data) {
        this._emit('WindowEvent', new GLib.Variant('(sts)', [kind, id, data]));
    }

    _emitWorkspace() {
        const wsm = global.workspace_manager;
        this._emitWindow('workspace', wsm.get_active_workspace_index(),
            JSON.stringify({n_workspaces: wsm.get_n_workspaces()}));
    }

    _track(w, isNew) {
        if (this._tracked.has(w) || w.is_override_redirect())
            return;
        const dirty = () => this._markDirty(w);
        const ids = [
            w.connect('unmanaged', () => {
                const id = w.get_id();
                const wasAnnounced = this._announced.has(w);
                this._untrack(w);
                if (wasAnnounced)
                    this._emitWindow('closed', id, '');
            }),
            w.connect('position-changed', dirty),
            w.connect('size-changed', dirty),
            w.connect('workspace-changed', dirty),
            w.connect('notify', (_o, pspec) => {
                if (NOTIFY_PROPS.has(pspec.name))
                    dirty();
            }),
        ];
        this._tracked.set(w, ids);
        if (!isNew) {
            this._announce(w);
            return;
        }
        // announce once the window is shown, so its class and app id are known
        ids.push(w.connect('shown', () => this._announce(w)));
        GLib.timeout_add(GLib.PRIORITY_DEFAULT, 1500, () => {
            this._announce(w);
            return GLib.SOURCE_REMOVE;
        });
    }

    _announce(w) {
        if (!this._tracked.has(w) || this._announced.has(w))
            return;
        this._announced.add(w);
        const json = JSON.stringify(windowInfo(w));
        this._lastSent.set(w, json);
        this._emitWindow('opened', w.get_id(), json);
    }

    _untrack(w) {
        const ids = this._tracked.get(w);
        if (ids)
            ids.forEach(id => w.disconnect(id));
        this._tracked.delete(w);
        this._announced.delete(w);
        this._lastSent.delete(w);
        this._dirty.delete(w);
    }

    _markDirty(w) {
        this._dirty.add(w);
        if (!this._flushId) {
            this._flushId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 16, () => {
                this._flushId = 0;
                for (const d of this._dirty) {
                    if (!this._announced.has(d))
                        continue;
                    const json = JSON.stringify(windowInfo(d));
                    if (json !== this._lastSent.get(d)) {
                        this._lastSent.set(d, json);
                        this._emitWindow('changed', d.get_id(), json);
                    }
                }
                this._dirty.clear();
                return GLib.SOURCE_REMOVE;
            });
        }
    }

    // ── input events ──────────────────────────────────────────────────
    _emitInput(kind, code, pressed) {
        this._emit('InputEvent', new GLib.Variant('(sib)', [kind, code, pressed]));
    }

    _setInput(keys, buttons, tapKey) {
        if (buttons && !this._btnPoll) {
            this._lastMods = global.get_pointer()[2];
            this._btnPoll = GLib.timeout_add(GLib.PRIORITY_HIGH, 12, () => {
                const mods = global.get_pointer()[2];
                const changed = (mods ^ this._lastMods);
                this._lastMods = mods;
                for (const [mask, n] of BUTTON_MASKS) {
                    if (changed & mask)
                        this._emitInput('button', n, !!(mods & mask));
                }
                return GLib.SOURCE_CONTINUE;
            });
        } else if (!buttons && this._btnPoll) {
            GLib.source_remove(this._btnPoll);
            this._btnPoll = 0;
        }

        if (keys && !this._keysOn) {
            this._keysOn = true;
            this._enableTaps(tapKey);
            this._enableKeyActivity();
        } else if (!keys && this._keysOn) {
            this._keysOn = false;
            this._disableTaps();
            this._disableKeyActivity();
        } else if (keys && tapKey && tapKey !== this._tapKey) {
            this._disableTaps();
            this._enableTaps(tapKey);
        }
    }

    // A lone tap of the locate-pointer key (Ctrl by default). Mutter only reports it when the
    // key was pressed and released on its own, so Ctrl+C and friends never count.
    _enableTaps(tapKey) {
        this._tapKey = tapKey || 'Control_L';
        const iface = new Gio.Settings({schema_id: 'org.gnome.desktop.interface'});
        const mutter = new Gio.Settings({schema_id: 'org.gnome.mutter'});
        if (!iface.get_boolean('locate-pointer')) {
            iface.set_boolean('locate-pointer', true);
            this._state.locate_pointer = false;
            // the user didn't ask for GNOME's own ripple: keep it quiet while we borrow the key
            if (Main.locatePointer)
                Main.locatePointer.show = () => {};
        }
        const key = mutter.get_string('locate-pointer-key');
        if (key !== this._tapKey) {
            this._state.locate_pointer_key ??= key;
            mutter.set_string('locate-pointer-key', this._tapKey);
        }
        this._saveState();
        const keyval = Clutter[`KEY_${this._tapKey}`] ?? Clutter.KEY_Control_L;
        this._locateSig = global.connect('locate-pointer', () => {
            this._tapCount++;
            this._emitInput('key', keyval, true);
            this._emitInput('key', keyval, false);
        });
    }

    _disableTaps() {
        if (this._locateSig)
            global.disconnect(this._locateSig);
        this._locateSig = 0;
        this._restoreSettings();
    }

    _restoreSettings() {
        const state = this._state;
        if (state.locate_pointer === false) {
            new Gio.Settings({schema_id: 'org.gnome.desktop.interface'}).set_boolean('locate-pointer', false);
            if (Main.locatePointer && Object.hasOwn(Main.locatePointer, 'show'))
                delete Main.locatePointer.show;
        }
        if (state.locate_pointer_key !== undefined)
            new Gio.Settings({schema_id: 'org.gnome.mutter'}).set_string('locate-pointer-key', state.locate_pointer_key);
        this._state = {};
        this._saveState();
    }

    // "Some key was pressed": the session became active again but the pointer didn't move,
    // no button changed and no modifier changed. Never reports which key.
    _enableKeyActivity() {
        const monitor = global.backend.get_core_idle_monitor();
        this._idleWatch = monitor.add_idle_watch(40, () => {
            if (this._activeWatch)
                return;
            const [sx, sy, sm] = global.get_pointer();
            this._activeWatch = monitor.add_user_active_watch(() => {
                this._activeWatch = 0;
                // The idle monitor hears about the event before the seat's modifier state is
                // updated, so look a moment later; a tap of the locate key in between was a
                // modifier on its own, not "some other key".
                const taps = this._tapCount;
                this._keyCheck = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 60, () => {
                    this._keyCheck = 0;
                    const [x, y, m] = global.get_pointer();
                    if (x !== sx || y !== sy || ((m ^ sm) & (ANY_BUTTON | ANY_MODIFIER)) || this._tapCount !== taps)
                        return GLib.SOURCE_REMOVE;
                    this._emitInput('key', 0, true);
                    return GLib.SOURCE_REMOVE;
                });
            });
        });
    }

    _disableKeyActivity() {
        const monitor = global.backend.get_core_idle_monitor();
        if (this._idleWatch)
            monitor.remove_watch(this._idleWatch);
        if (this._activeWatch)
            monitor.remove_watch(this._activeWatch);
        if (this._keyCheck)
            GLib.source_remove(this._keyCheck);
        this._idleWatch = this._activeWatch = this._keyCheck = 0;
    }

    // settings borrowed for Ctrl taps are written down, so a crash can't leave them changed
    _loadState() {
        try {
            const [, bytes] = GLib.file_get_contents(STATE_FILE);
            return JSON.parse(new TextDecoder().decode(bytes));
        } catch (e) {
            return {};
        }
    }

    _saveState() {
        try {
            GLib.mkdir_with_parents(GLib.path_get_dirname(STATE_FILE), 0o700);
            GLib.file_set_contents(STATE_FILE, JSON.stringify(this._state));
        } catch (e) {
            // not fatal
        }
    }
}

export default class GlassToysShellBridge extends Extension {
    enable() {
        this._bridge = new Bridge(this);
    }

    disable() {
        this._bridge?.destroy();
        this._bridge = null;
    }
}
