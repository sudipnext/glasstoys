"""Stdlib-only client for the GlassToys daemon.

Global shortcuts run `glasstoys run <module> <action>`. That path imports nothing but the
standard library so the popup appears as fast as Python can start.
"""

import json
import os
import socket
import subprocess
import sys
import time

PKG_PARENT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def runtime_dir():
    base = os.environ.get("XDG_RUNTIME_DIR")
    if not base or not os.path.isdir(base):
        base = f"/tmp/glasstoys-{os.getuid()}"
        os.makedirs(base, mode=0o700, exist_ok=True)
    return base


def socket_path():
    return os.path.join(runtime_dir(), "glasstoys.sock")


def log_path():
    d = os.path.join(os.path.expanduser("~/.local/state"), "glasstoys")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "glasstoys.log")


def send(req, timeout=10.0):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(socket_path())
        s.sendall((json.dumps(req) + "\n").encode())
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
        return json.loads(buf.decode() or "{}")
    finally:
        s.close()


def alive():
    try:
        return bool(send({"cmd": "ping"}, 1.0).get("ok"))
    except (OSError, ValueError):
        return False


def spawn_daemon(wait=6.0):
    env = dict(os.environ)
    env["PYTHONPATH"] = PKG_PARENT + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    with open(log_path(), "ab") as logf:
        subprocess.Popen([sys.executable, "-m", "glasstoys", "daemon"], env=env, cwd=PKG_PARENT,
                         stdin=subprocess.DEVNULL, stdout=logf, stderr=logf, start_new_session=True)
    end = time.monotonic() + wait
    while time.monotonic() < end:
        if alive():
            return True
        time.sleep(0.05)
    return False


def request(req, start=True, timeout=10.0):
    """Send a request, starting the daemon first if it isn't running."""
    try:
        return send(req, timeout)
    except (FileNotFoundError, ConnectionRefusedError):
        if not start:
            return {"ok": False, "error": "GlassToys is not running"}
    if not spawn_daemon():
        return {"ok": False, "error": f"could not start the GlassToys daemon (see {log_path()})"}
    return send(req, timeout)
