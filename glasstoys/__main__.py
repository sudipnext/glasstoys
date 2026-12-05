"""Command line entry point.

    glasstoys                         open the settings window (starts the daemon)
    glasstoys daemon                  run the background daemon
    glasstoys settings [PAGE]         open settings at a page (module id, 'shortcuts', ...)
    glasstoys run MODULE [ACTION]     trigger a module action (what global shortcuts call)
    glasstoys awake [...]             keep the computer awake (see --help)
    glasstoys workspaces list|launch NAME
    glasstoys paste ACTION [...]      run an Advanced Paste transform on stdin/clipboard/file
    glasstoys ocr IMAGE [--lang L]    print the text in an image
    glasstoys status | quit | shortcuts list|install|remove|reset
"""

import argparse
import json
import sys

from . import APP_NAME, __version__, client


def _print_result(resp, as_json=False):
    if as_json:
        print(json.dumps(resp, indent=2, default=str))
    elif not resp.get("ok"):
        print(f"glasstoys: {resp.get('error', 'failed')}", file=sys.stderr)
    elif isinstance(resp.get("result"), (dict, list)):
        print(json.dumps(resp["result"], indent=2, default=str))
    elif resp.get("result") not in (None, True):
        print(resp["result"])
    return 0 if resp.get("ok") else 1


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)

    # fast path for global shortcuts: stdlib only, no argparse
    if len(argv) >= 2 and argv[0] == "run" and not any(a.startswith("-") for a in argv[1:]):
        req = {"cmd": "run", "module": argv[1], "action": argv[2] if len(argv) > 2 else None,
               "startup_id": __import__("os").environ.get("DESKTOP_STARTUP_ID")}
        if len(argv) > 3:
            req["args"] = {"value": " ".join(argv[3:])}
        resp = client.request(req)
        return 0 if resp.get("ok") else _print_result(resp)

    p = argparse.ArgumentParser(prog="glasstoys", description=f"{APP_NAME} {__version__}: "
                                "Liquid Glass utilities for the Linux desktop.")
    p.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("daemon", help="run the background daemon")
    sp = sub.add_parser("settings", help="open the settings window")
    sp.add_argument("page", nargs="?")
    rp = sub.add_parser("run", help="trigger a module action")
    rp.add_argument("module")
    rp.add_argument("action", nargs="?")
    rp.add_argument("--force", action="store_true", help="run even if the module is turned off")
    sub.add_parser("status", help="show what is running")
    sub.add_parser("quit", help="stop the daemon")
    sh = sub.add_parser("shortcuts", help="install or remove the global shortcuts")
    sh.add_argument("what", choices=["install", "remove", "list", "reset"])

    ap = sub.add_parser("awake", help="keep the computer awake")
    ap.add_argument("mode", nargs="?", choices=["on", "off", "status"], default="on")
    ap.add_argument("--time-limit", type=int, metavar="SECONDS", help="stay awake this long")
    ap.add_argument("--expire-at", metavar="TIME", help="stay awake until 'HH:MM' or 'YYYY-MM-DD HH:MM'")
    ap.add_argument("--display-on", choices=["true", "false"], help="keep the screen on too")
    ap.add_argument("--pid", type=int, help="stop when this process exits")

    wp = sub.add_parser("workspaces", help="list or launch saved workspaces")
    wp.add_argument("what", choices=["list", "launch", "capture"])
    wp.add_argument("name", nargs="?")
    wp.add_argument("--json", action="store_true")

    pp = sub.add_parser("paste", help="Advanced Paste transforms")
    pp.add_argument("action", nargs="?", help="transform id (see 'glasstoys paste list')")
    pp.add_argument("-i", "--input", help="read from this file")
    pp.add_argument("--stdin", action="store_true", help="read from standard input")
    pp.add_argument("-o", "--output", help="write to this file")
    pp.add_argument("--stdout", action="store_true", help="print the result")
    pp.add_argument("--json", action="store_true", help="machine-readable output for 'list'")

    op = sub.add_parser("ocr", help="print the text found in an image")
    op.add_argument("image")
    op.add_argument("--lang", default=None, help="tesseract language(s), e.g. eng or eng+deu")

    args = p.parse_args(argv)

    if args.cmd in (None, "settings"):
        return _print_result(client.request({"cmd": "settings", "page": getattr(args, "page", None)}))
    if args.cmd == "daemon":
        # GlassToys' windows go through Xwayland on Wayland (overlays must be placed exactly).
        # This must be decided before GTK is imported: PyGObject initialises GTK on import.
        import os
        if os.environ.get("WAYLAND_DISPLAY") and os.environ.get("DISPLAY") and not os.environ.get("GDK_BACKEND"):
            os.environ["GDK_BACKEND"] = "x11"
            os.environ["GLASSTOYS_RESET_GDK_BACKEND"] = "1"
        from .app import run_daemon
        return run_daemon()
    if args.cmd == "run":
        return _print_result(client.request({"cmd": "run", "module": args.module, "action": args.action,
                                             "force": args.force}))
    if args.cmd == "status":
        return _print_result(client.request({"cmd": "status"}, start=False), as_json=True)
    if args.cmd == "quit":
        return _print_result(client.request({"cmd": "quit"}, start=False))
    if args.cmd == "shortcuts":
        if args.what == "remove":
            from .shortcuts import ShortcutManager
            ShortcutManager(["glasstoys"]).remove_all()
            print("Removed all GlassToys shortcuts.")
            return 0
        resp = client.request({"cmd": "reset-shortcuts" if args.what == "reset" else "sync-shortcuts"})
        if resp.get("ok"):
            for path, (binding, cmd) in sorted(resp.get("installed", {}).items()):
                print(f"{binding:<28} {cmd.split(' run ', 1)[-1]}")
        return _print_result({"ok": resp.get("ok"), "error": resp.get("error")})
    if args.cmd == "awake":
        a = {"mode": args.mode, "time_limit": args.time_limit, "expire_at": args.expire_at,
             "display_on": None if args.display_on is None else args.display_on == "true", "pid": args.pid}
        return _print_result(client.request({"cmd": "run", "module": "awake", "action": "cli",
                                             "args": a, "force": True}))
    if args.cmd == "workspaces":
        if args.what == "list":
            resp = client.request({"cmd": "run", "module": "workspaces", "action": "list", "force": True})
            if args.json or not resp.get("ok"):
                return _print_result(resp, as_json=args.json)
            for ws in resp["result"]:
                print(f"{ws['name']:<30} {len(ws['apps'])} apps")
            return 0
        if not args.name and args.what == "launch":
            print("glasstoys: give the workspace name", file=sys.stderr)
            return 2
        return _print_result(client.request({"cmd": "run", "module": "workspaces", "action": args.what,
                                             "args": {"name": args.name} if args.name else {},
                                             "force": True}, timeout=180))
    if args.cmd == "paste":
        from .modules.advanced_paste_cli import cli
        return cli(args)
    if args.cmd == "ocr":
        from . import ocr_engine
        try:
            print(ocr_engine.ocr_file(args.image, lang=args.lang).text)
        except ocr_engine.OcrError as e:
            print(f"glasstoys: {e}", file=sys.stderr)
            return 1
        return 0
    p.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
