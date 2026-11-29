"""Text transforms for Advanced Paste. Pure Python, no GTK, so they're testable and usable from
the command line."""

import base64
import configparser
import csv
import html
import io
import json
import re
import subprocess
import textwrap
import urllib.parse
import xml.etree.ElementTree as ET
from html.parser import HTMLParser

# ───────────────────────────────────────────────────── HTML → Markdown ──


class _MdParser(HTMLParser):
    BLOCK = {"p", "div", "section", "article", "header", "footer", "main", "aside", "figure", "figcaption", "form"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out = []
        self.lists = []          # stack of ["ul"|"ol", counter]
        self.href = []
        self.pre = 0
        self.quote = 0
        self.table = None        # list of rows (list of cells)
        self.cell = None
        self.skip = 0

    def _emit(self, s):
        if self.cell is not None:
            self.cell.append(s)
        else:
            self.out.append(s)

    def _block_break(self, n=2):
        text = "".join(self.out)
        stripped = text.rstrip(" ")
        have = len(stripped) - len(stripped.rstrip("\n"))
        if stripped and have < n:
            self.out.append("\n" * (n - have))
        if self.quote:
            self.out.append("> " * self.quote)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("script", "style", "head", "title", "meta"):
            self.skip += 1
        elif self.skip:
            return
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._block_break()
            self._emit("#" * int(tag[1]) + " ")
        elif tag in self.BLOCK:
            self._block_break()
        elif tag == "br":
            self._emit("  \n" + ("> " * self.quote))
        elif tag == "hr":
            self._block_break()
            self._emit("---")
            self._block_break()
        elif tag in ("strong", "b"):
            self._emit("**")
        elif tag in ("em", "i"):
            self._emit("*")
        elif tag in ("del", "s", "strike"):
            self._emit("~~")
        elif tag == "code" and not self.pre:
            self._emit("`")
        elif tag == "pre":
            self._block_break()
            lang = ""
            cls = a.get("class") or ""
            m = re.search(r"(?:language|lang)-(\w+)", cls)
            if m:
                lang = m.group(1)
            self._emit(f"```{lang}\n")
            self.pre += 1
        elif tag == "a":
            self.href.append(a.get("href") or "")
            self._emit("[")
        elif tag == "img":
            alt = (a.get("alt") or "").replace("]", "")
            self._emit(f"![{alt}]({a.get('src') or ''})")
        elif tag in ("ul", "ol"):
            if not self.lists:
                self._block_break()
            self.lists.append([tag, 0])
        elif tag == "li":
            self._block_break(1)
            depth = len(self.lists) - 1
            kind = self.lists[-1] if self.lists else ["ul", 0]
            kind[1] += 1
            bullet = f"{kind[1]}." if kind[0] == "ol" else "-"
            self._emit("  " * max(0, depth) + bullet + " ")
        elif tag == "blockquote":
            self.quote += 1
            self._block_break()
        elif tag == "table":
            self._block_break()
            self.table = []
        elif tag == "tr" and self.table is not None:
            self.table.append([])
        elif tag in ("td", "th") and self.table is not None:
            self.cell = []

    def handle_endtag(self, tag):
        if tag in ("script", "style", "head", "title", "meta"):
            self.skip = max(0, self.skip - 1)
            return
        if self.skip:
            return
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6") or tag in self.BLOCK:
            self._block_break()
        elif tag in ("strong", "b"):
            self._emit("**")
        elif tag in ("em", "i"):
            self._emit("*")
        elif tag in ("del", "s", "strike"):
            self._emit("~~")
        elif tag == "code" and not self.pre:
            self._emit("`")
        elif tag == "pre":
            self.pre = max(0, self.pre - 1)
            text = "".join(self.out)
            if not text.endswith("\n"):
                self.out.append("\n")
            self._emit("```")
            self._block_break()
        elif tag == "a":
            href = self.href.pop() if self.href else ""
            self._emit(f"]({href})" if href else "]")
        elif tag in ("ul", "ol"):
            if self.lists:
                self.lists.pop()
            if not self.lists:
                self._block_break()
        elif tag == "blockquote":
            self.quote = max(0, self.quote - 1)
            self._block_break()
        elif tag in ("td", "th") and self.table is not None and self.cell is not None:
            if self.table:
                self.table[-1].append(" ".join("".join(self.cell).split()).replace("|", "\\|"))
            self.cell = None
        elif tag == "table" and self.table is not None:
            rows = [r for r in self.table if r]
            self.table = None
            if rows:
                self.out.append(markdown_table(rows))
                self._block_break()

    def handle_data(self, data):
        if self.skip:
            return
        if self.pre:
            self._emit(data)
            return
        data = re.sub(r"\s+", " ", data)
        if not data.strip() and (not self.out or self.out[-1].endswith(("\n", " "))):
            return
        self._emit(data)

    def result(self):
        text = "".join(self.out)
        text = re.sub(r"[ \t]+\n", lambda m: "  \n" if m.group(0).startswith("  ") else "\n", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip() + "\n"


def html_to_markdown(src):
    p = _MdParser()
    p.feed(src)
    p.close()
    return p.result()


class _TextParser(HTMLParser):
    BLOCKS = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "pre", "blockquote", "section",
              "article", "table", "ul", "ol"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "head"):
            self.skip += 1
        elif tag in self.BLOCKS:
            self.parts.append("\n")
        elif tag in ("td", "th"):
            self.parts.append("\t")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "head"):
            self.skip = max(0, self.skip - 1)
        elif tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(re.sub(r"[ \t\r\n]+", " ", data))


def html_to_text(src):
    p = _TextParser()
    p.feed(src)
    p.close()
    text = "".join(p.parts)
    text = re.sub(r"[ \t]*\n[ \t]*", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def markdown_table(rows):
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    cols = [max(3, *(len(r[i]) for r in rows)) for i in range(width)]
    fmt = lambda r: "| " + " | ".join(c.ljust(cols[i]) for i, c in enumerate(r)) + " |"   # noqa: E731
    return "\n".join([fmt(rows[0]), "| " + " | ".join("-" * c for c in cols) + " |"] + [fmt(r) for r in rows[1:]])


def text_to_markdown(text):
    """Plain text -> Markdown: CSV/TSV becomes a table, URLs become links, the rest is escaped lightly."""
    rows = _try_csv(text)
    if rows and len(rows) > 1 and len(rows[0]) > 1:
        return markdown_table([[c.replace("|", "\\|") for c in r] for r in rows]) + "\n"
    return re.sub(r"(?<![(<\[])(https?://[^\s)>\]]+)", r"<\1>", text)


# ───────────────────────────────────────────────────────── → JSON ──


def _try_csv(text):
    sample = text.strip()
    if "\n" not in sample:
        return None
    try:
        dialect = csv.Sniffer().sniff(sample[:4096], delimiters=",\t;|")
    except csv.Error:
        return None
    rows = list(csv.reader(io.StringIO(sample), dialect))
    if len(rows) < 2 or len({len(r) for r in rows}) != 1 or len(rows[0]) < 2:
        return None
    return rows


def _num(v):
    if re.fullmatch(r"-?\d+", v.strip()):
        try:
            return int(v)
        except ValueError:
            return v
    if re.fullmatch(r"-?\d*\.\d+(e-?\d+)?", v.strip(), re.I):
        return float(v)
    if v.strip().lower() in ("true", "false"):
        return v.strip().lower() == "true"
    if v.strip().lower() in ("null", "none", "~"):
        return None
    return v


def _xml_to_obj(el):
    obj = {f"@{k}": v for k, v in el.attrib.items()}
    for ch in el:
        val = _xml_to_obj(ch)
        tag = ch.tag.split("}", 1)[-1]
        if tag in obj:
            if not isinstance(obj[tag], list):
                obj[tag] = [obj[tag]]
            obj[tag].append(val)
        else:
            obj[tag] = val
    text = (el.text or "").strip()
    if text:
        if obj:
            obj["#text"] = _num(text)
        else:
            return _num(text)
    return obj if obj else None


def _simple_yaml(text):
    """A forgiving subset of YAML: nested mappings by indentation, '- ' lists and scalars."""
    lines = [ln.rstrip() for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    if not lines or not any(re.match(r"^\s*(- |[\w\"'. -]+:\s|[\w\"'. -]+:$)", ln) for ln in lines):
        return None

    def parse(i, indent):
        if lines[i].lstrip().startswith("- "):
            out = []
            while i < len(lines):
                ind = len(lines[i]) - len(lines[i].lstrip())
                if ind < indent or not lines[i].lstrip().startswith("- "):
                    break
                item = lines[i].lstrip()[2:]
                if re.match(r"^[\w\"'. -]+:\s", item) or item.endswith(":"):
                    lines[i] = " " * (ind + 2) + item
                    val, i = parse(i, ind + 2)
                    out.append(val)
                else:
                    out.append(_num(item.strip().strip("\"'")))
                    i += 1
            return out, i
        out = {}
        while i < len(lines):
            ind = len(lines[i]) - len(lines[i].lstrip())
            if ind < indent:
                break
            m = re.match(r"^\s*([^:]+):\s*(.*)$", lines[i])
            if not m:
                raise ValueError("not yaml")
            key, val = m.group(1).strip().strip("\"'"), m.group(2).strip()
            i += 1
            if val == "" and i < len(lines) and len(lines[i]) - len(lines[i].lstrip()) > ind:
                child_indent = len(lines[i]) - len(lines[i].lstrip())
                out[key], i = parse(i, child_indent)
            elif val.startswith("[") and val.endswith("]"):
                out[key] = [_num(v.strip().strip("\"'")) for v in val[1:-1].split(",") if v.strip()]
            else:
                out[key] = _num(val.strip("\"'"))
        return out, i
    try:
        val, end = parse(0, len(lines[0]) - len(lines[0].lstrip()))
        return val if end == len(lines) else None
    except (ValueError, IndexError):
        return None


def to_json(text):
    """Best-effort conversion of text (JSON, CSV/TSV, XML, YAML, INI, key=value, lines) to pretty JSON."""
    s = text.strip()
    try:
        return json.dumps(json.loads(s), indent=2, ensure_ascii=False)
    except ValueError:
        pass
    if s.startswith("<"):
        try:
            root = ET.fromstring(s)
            return json.dumps({root.tag.split("}", 1)[-1]: _xml_to_obj(root)}, indent=2, ensure_ascii=False)
        except ET.ParseError:
            pass
    rows = _try_csv(s)
    if rows:
        head = [h.strip() for h in rows[0]]
        return json.dumps([{h: _num(v) for h, v in zip(head, r)} for r in rows[1:]], indent=2, ensure_ascii=False)
    if re.search(r"^\s*\[[^\]]+\]\s*$", s, re.M):
        cp = configparser.ConfigParser()
        try:
            cp.read_string(s)
            return json.dumps({sec: {k: _num(v) for k, v in cp[sec].items()} for sec in cp.sections()},
                              indent=2, ensure_ascii=False)
        except configparser.Error:
            pass
    kv = [ln for ln in s.splitlines() if ln.strip()]
    if kv and all(re.match(r"^\s*[\w.\-]+\s*=", ln) for ln in kv):
        return json.dumps({ln.split("=", 1)[0].strip(): _num(ln.split("=", 1)[1].strip().strip("\"'")) for ln in kv},
                          indent=2, ensure_ascii=False)
    y = _simple_yaml(s)
    if isinstance(y, (dict, list)) and y:
        return json.dumps(y, indent=2, ensure_ascii=False)
    lines = s.splitlines()
    return json.dumps(lines if len(lines) > 1 else s, indent=2, ensure_ascii=False)


# ──────────────────────────────────────────────────────── small ones ──


def _words(text):
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    return [w for w in re.split(r"[^A-Za-z0-9]+", text) if w]


def plain(text):
    return text


def trim_whitespace(text):
    lines = [ln.rstrip() for ln in text.splitlines()]
    return textwrap.dedent("\n".join(lines)).strip("\n")


def remove_empty_lines(text):
    return "\n".join(ln for ln in text.splitlines() if ln.strip())


def join_lines(text):
    return " ".join(ln.strip() for ln in text.splitlines() if ln.strip())


def sort_lines(text):
    return "\n".join(sorted(text.splitlines(), key=str.casefold))


def unique_lines(text):
    seen, out = set(), []
    for ln in text.splitlines():
        if ln not in seen:
            seen.add(ln)
            out.append(ln)
    return "\n".join(out)


def sentence_case(text):
    return re.sub(r"(^\s*\w|[.!?]\s+\w)", lambda m: m.group(0).upper(), text.lower())


def title_case(text):
    small = {"a", "an", "and", "as", "at", "but", "by", "for", "in", "of", "on", "or", "the", "to", "vs", "via"}
    words = text.split(" ")
    return " ".join(w.capitalize() if i == 0 or w.lower() not in small else w.lower() for i, w in enumerate(words))


def camel_case(text):
    w = _words(text)
    return (w[0].lower() + "".join(x.capitalize() for x in w[1:])) if w else text


def pascal_case(text):
    return "".join(x.capitalize() for x in _words(text))


def snake_case(text):
    return "_".join(x.lower() for x in _words(text))


def kebab_case(text):
    return "-".join(x.lower() for x in _words(text))


def constant_case(text):
    return "_".join(x.upper() for x in _words(text))


def url_encode(text):
    return urllib.parse.quote(text, safe="")


def url_decode(text):
    return urllib.parse.unquote_plus(text)


def b64_encode(text):
    return base64.b64encode(text.encode()).decode()


def b64_decode(text):
    raw = re.sub(r"\s+", "", text)
    raw += "=" * (-len(raw) % 4)
    try:
        return base64.b64decode(raw, altchars=b"-_" if ("-" in raw or "_" in raw) else None).decode()
    except (ValueError, UnicodeDecodeError) as e:
        raise ValueError("That isn't valid Base64 text") from e


def html_escape(text):
    return html.escape(text)


def html_unescape(text):
    return html.unescape(text)


def json_minify(text):
    try:
        return json.dumps(json.loads(text), separators=(",", ":"), ensure_ascii=False)
    except ValueError as e:
        raise ValueError("The clipboard isn't valid JSON") from e


def json_escape(text):
    return json.dumps(text, ensure_ascii=False)[1:-1]


def code_block(text):
    fence = "````" if "```" in text else "```"
    return f"{fence}\n{text.rstrip()}\n{fence}"


def quote(text):
    return "\n".join("> " + ln if ln.strip() else ">" for ln in text.splitlines())


def numbered(text):
    return "\n".join(f"{i}. {ln}" for i, ln in enumerate((l for l in text.splitlines() if l.strip()), 1))


def bulleted(text):
    return "\n".join(f"- {ln.strip()}" for ln in text.splitlines() if ln.strip())


def smart_quotes_off(text):
    return (text.replace("“", '"').replace("”", '"').replace("‘", "'").replace("’", "'")
            .replace("–", "-").replace("—", "--").replace("…", "...").replace(" ", " "))


def run_command(command, text, timeout=20):
    """Custom action: pipe the clipboard through a shell command."""
    p = subprocess.run(command, shell=True, input=text, capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        raise ValueError((p.stderr or f"command exited with {p.returncode}").strip().splitlines()[-1])
    return p.stdout.rstrip("\n")


# id -> (label, icon, group, fn). Order = how they're listed.
TEXT_TRANSFORMS = {
    "plain-text": ("Paste as plain text", "edit-paste-symbolic", "Paste", plain),
    "markdown": ("Paste as Markdown", "text-x-generic-symbolic", "Paste", None),     # html-aware, see below
    "json": ("Paste as JSON", "text-x-script-symbolic", "Paste", to_json),
    "code-block": ("Paste as code block", "utilities-terminal-symbolic", "Format", code_block),
    "quote": ("Paste as quote", "format-text-italic-symbolic", "Format", quote),
    "bulleted": ("Paste as bulleted list", "view-list-bullet-symbolic", "Format", bulleted),
    "numbered": ("Paste as numbered list", "view-list-ordered-symbolic", "Format", numbered),
    "trim": ("Trim whitespace", "format-justify-left-symbolic", "Clean up", trim_whitespace),
    "remove-empty-lines": ("Remove empty lines", "format-justify-fill-symbolic", "Clean up", remove_empty_lines),
    "join-lines": ("Join into one line", "format-text-strikethrough-symbolic", "Clean up", join_lines),
    "sort-lines": ("Sort lines", "view-sort-ascending-symbolic", "Clean up", sort_lines),
    "unique-lines": ("Remove duplicate lines", "edit-clear-all-symbolic", "Clean up", unique_lines),
    "straight-quotes": ("Straighten smart quotes", "format-text-plaintext-symbolic", "Clean up", smart_quotes_off),
    "upper": ("UPPERCASE", "format-text-larger-symbolic", "Case", str.upper),
    "lower": ("lowercase", "format-text-smaller-symbolic", "Case", str.lower),
    "title": ("Title Case", "format-text-bold-symbolic", "Case", title_case),
    "sentence": ("Sentence case", "format-text-bold-symbolic", "Case", sentence_case),
    "camel": ("camelCase", "format-text-bold-symbolic", "Case", camel_case),
    "pascal": ("PascalCase", "format-text-bold-symbolic", "Case", pascal_case),
    "snake": ("snake_case", "format-text-bold-symbolic", "Case", snake_case),
    "kebab": ("kebab-case", "format-text-bold-symbolic", "Case", kebab_case),
    "constant": ("CONSTANT_CASE", "format-text-bold-symbolic", "Case", constant_case),
    "json-minify": ("Minify JSON", "text-x-script-symbolic", "Encode", json_minify),
    "json-escape": ("Escape for a JSON string", "text-x-script-symbolic", "Encode", json_escape),
    "url-encode": ("URL-encode", "web-browser-symbolic", "Encode", url_encode),
    "url-decode": ("URL-decode", "web-browser-symbolic", "Encode", url_decode),
    "base64-encode": ("Base64-encode", "dialog-password-symbolic", "Encode", b64_encode),
    "base64-decode": ("Base64-decode", "dialog-password-symbolic", "Encode", b64_decode),
    "html-escape": ("Escape HTML", "text-html-symbolic", "Encode", html_escape),
    "html-unescape": ("Unescape HTML", "text-html-symbolic", "Encode", html_unescape),
}


def apply_text(action_id, text, html_src=None):
    if action_id == "markdown":
        return html_to_markdown(html_src) if html_src else text_to_markdown(text)
    if action_id not in TEXT_TRANSFORMS:
        raise KeyError(action_id)
    return TEXT_TRANSFORMS[action_id][3](text)
