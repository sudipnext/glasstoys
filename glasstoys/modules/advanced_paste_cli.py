"""`glasstoys paste`: Advanced Paste transforms from the command line (no daemon needed)."""

import json
import shutil
import subprocess
import sys

from .. import transforms


def _read_clipboard():
    for cmd in (["xclip", "-selection", "clipboard", "-o"], ["xsel", "-b", "-o"], ["wl-paste", "-n"]):
        if shutil.which(cmd[0]):
            p = subprocess.run(cmd, capture_output=True, text=True)
            if p.returncode == 0:
                return p.stdout
    raise OSError("no clipboard tool found (install xclip)")


def _read_clipboard_html():
    if shutil.which("xclip"):
        p = subprocess.run(["xclip", "-selection", "clipboard", "-o", "-t", "text/html"], capture_output=True, text=True)
        if p.returncode == 0 and p.stdout.strip():
            return p.stdout
    return None


def _write_clipboard(text):
    for cmd in (["xclip", "-selection", "clipboard", "-i"], ["xsel", "-b", "-i"], ["wl-copy"]):
        if shutil.which(cmd[0]):
            subprocess.run(cmd, input=text, text=True, check=True)
            return
    raise OSError("no clipboard tool found (install xclip)")


def cli(args):
    if not args.action or args.action == "list":
        rows = [{"id": k, "label": v[0], "group": v[2]} for k, v in transforms.TEXT_TRANSFORMS.items()]
        if args.json:
            print(json.dumps(rows, indent=2))
        else:
            for r in rows:
                print(f"{r['id']:<22} {r['label']}")
        return 0
    if args.action not in transforms.TEXT_TRANSFORMS:
        print(f"glasstoys: unknown transform '{args.action}' (see 'glasstoys paste list')", file=sys.stderr)
        return 2
    html_src = None
    try:
        if args.input:
            with open(args.input) as f:
                text = f.read()
        elif args.stdin:
            text = sys.stdin.read()
        else:
            text = _read_clipboard()
            if args.action == "markdown":
                html_src = _read_clipboard_html()
        result = transforms.apply_text(args.action, text, html_src)
    except (OSError, ValueError) as e:
        print(f"glasstoys: {e}", file=sys.stderr)
        return 1
    if args.output:
        with open(args.output, "w") as f:
            f.write(result)
    elif args.stdout:
        sys.stdout.write(result if result.endswith("\n") else result + "\n")
    else:
        _write_clipboard(result)
    return 0
