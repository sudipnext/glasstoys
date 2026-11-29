"""Safe calculator, unit and base conversion for the Command Palette (pure Python)."""

import ast
import math
import operator
import random
import re

_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow,
        ast.BitXor: operator.pow, ast.LShift: operator.lshift, ast.RShift: operator.rshift,
        ast.BitAnd: operator.and_, ast.BitOr: operator.or_}
_UN = {ast.UAdd: operator.pos, ast.USub: operator.neg, ast.Invert: operator.invert}


def _logn(x, base=math.e):
    return math.log(x, base)


def _root(x, n=2):
    return math.copysign(abs(x) ** (1 / n), x) if n % 2 else x ** (1 / n)


FUNCS = {
    "sqrt": math.sqrt, "cbrt": lambda x: _root(x, 3), "root": _root, "abs": abs, "round": round,
    "floor": math.floor, "ceil": math.ceil, "trunc": math.trunc, "exp": math.exp,
    "ln": math.log, "log": lambda x, b=10: math.log(x, b), "log10": math.log10, "log2": math.log2, "logn": _logn,
    "sin": math.sin, "cos": math.cos, "tan": math.tan, "asin": math.asin, "acos": math.acos, "atan": math.atan,
    "atan2": math.atan2, "sinh": math.sinh, "cosh": math.cosh, "tanh": math.tanh,
    "deg": math.degrees, "rad": math.radians, "factorial": math.factorial, "fact": math.factorial,
    "gcd": math.gcd, "lcm": math.lcm, "hypot": math.hypot, "min": min, "max": max, "sum": lambda *a: sum(a),
    "avg": lambda *a: sum(a) / len(a), "sign": lambda x: (x > 0) - (x < 0), "sgn": lambda x: (x > 0) - (x < 0),
    "rand": random.random, "randi": lambda a, b=None: random.randint(0, a) if b is None else random.randint(a, b),
    "pow": pow, "mod": operator.mod, "ncr": math.comb, "npr": math.perm,
}
CONSTS = {"pi": math.pi, "e": math.e, "tau": math.tau, "phi": (1 + 5 ** 0.5) / 2, "inf": math.inf}


class CalcError(ValueError):
    pass


def _eval(node):
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float, complex)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
        a, b = _eval(node.left), _eval(node.right)
        if isinstance(node.op, (ast.Pow, ast.BitXor)) and abs(b) > 10000:
            raise CalcError("exponent too large")
        if isinstance(node.op, (ast.LShift, ast.BitAnd, ast.BitOr, ast.RShift)):
            a, b = int(a), int(b)
        return _BIN[type(node.op)](a, b)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UN:
        return _UN[type(node.op)](_eval(node.operand))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id.lower() in FUNCS:
        args = [_eval(a) for a in node.args]
        if node.func.id.lower() in ("factorial", "fact") and args and args[0] > 5000:
            raise CalcError("too large")
        return FUNCS[node.func.id.lower()](*args)
    if isinstance(node, ast.Name) and node.id.lower() in CONSTS:
        return CONSTS[node.id.lower()]
    raise CalcError("unsupported expression")


def _prepare(expr):
    s = expr.strip().lstrip("=").strip()
    s = s.replace("×", "*").replace("÷", "/").replace("−", "-").replace("π", "pi")
    s = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", s)                          # 1,000,000
    s = re.sub(r"(\d+(?:\.\d+)?)\s*%\s*of\s*", r"(\1/100)*", s)          # 15% of 80
    s = re.sub(r"(\d+(?:\.\d+)?)%", r"(\1/100)", s)                         # 50% -> 0.5
    s = re.sub(r"(\d+(?:\.\d+)?)!", r"factorial(\1)", s)
    s = re.sub(r"(\d)\s*(\()", r"\1*\2", s)                                  # 2(3+4)
    s = re.sub(r"(\))\s*(\d|\()", r"\1*\2", s)
    s = re.sub(r"(\d)(pi|e|tau|phi)\b", r"\1*\2", s)                         # 2pi
    s = s.replace("^", "**")
    return s


LOOKS_MATHY = re.compile(r"^\s*=|^[\s\d.()+\-*/^%!×÷−,a-z]*[\d)]\s*[+\-*/^%!×÷−]|^\s*[a-z]+\(|^\s*-?[\d.]+\s*%|\bpi\b|"
                         r"^\s*(0x|0b|0o)[\da-f]+\s*$", re.I)


def evaluate(expr):
    """Returns a number, or raises CalcError."""
    s = _prepare(expr)
    if not s or len(s) > 300:
        raise CalcError("empty")
    try:
        tree = ast.parse(s, mode="eval")
    except SyntaxError as e:
        raise CalcError("syntax") from e
    try:
        val = _eval(tree)
    except (ZeroDivisionError, OverflowError, ValueError, TypeError) as e:
        raise CalcError(str(e)) from e
    if isinstance(val, complex):
        raise CalcError("complex result")
    return val


def format_number(v):
    if isinstance(v, bool):
        v = int(v)
    if isinstance(v, int):
        return f"{v:,}" if abs(v) >= 10000 else str(v)
    if math.isinf(v) or math.isnan(v):
        return str(v)
    if v == int(v) and abs(v) < 1e15:
        iv = int(v)
        return f"{iv:,}" if abs(iv) >= 10000 else str(iv)
    s = f"{v:.12g}"
    if "e" in s:
        return s
    if abs(v) >= 10000:
        whole, _, frac = s.partition(".")
        return f"{int(whole):,}" + ("." + frac if frac else "")
    return s


# ── unit conversion ──
UNITS = {
    # length (metres)
    "length": {"mm": 0.001, "cm": 0.01, "m": 1, "km": 1000, "in": 0.0254, "inch": 0.0254, "inches": 0.0254,
               "ft": 0.3048, "foot": 0.3048, "feet": 0.3048, "yd": 0.9144, "yard": 0.9144, "mi": 1609.344,
               "mile": 1609.344, "miles": 1609.344, "nmi": 1852, "um": 1e-6, "nm": 1e-9, "ly": 9.4607e15, "au": 1.495978707e11},
    "mass": {"mg": 1e-6, "g": 0.001, "kg": 1, "t": 1000, "tonne": 1000, "lb": 0.45359237, "lbs": 0.45359237,
             "pound": 0.45359237, "oz": 0.028349523125, "ounce": 0.028349523125, "st": 6.35029318, "stone": 6.35029318},
    "data": {"b": 1, "byte": 1, "bytes": 1, "kb": 1e3, "mb": 1e6, "gb": 1e9, "tb": 1e12, "pb": 1e15,
             "kib": 1024, "mib": 1024 ** 2, "gib": 1024 ** 3, "tib": 1024 ** 4, "bit": 1 / 8, "bits": 1 / 8,
             "kbit": 125, "mbit": 125e3, "gbit": 125e6},
    "time": {"ms": 0.001, "s": 1, "sec": 1, "second": 1, "seconds": 1, "min": 60, "minute": 60, "minutes": 60,
             "h": 3600, "hr": 3600, "hour": 3600, "hours": 3600, "d": 86400, "day": 86400, "days": 86400,
             "wk": 604800, "week": 604800, "weeks": 604800, "yr": 31557600, "year": 31557600, "years": 31557600},
    "speed": {"m/s": 1, "mps": 1, "km/h": 1 / 3.6, "kmh": 1 / 3.6, "kph": 1 / 3.6, "mph": 0.44704,
              "knot": 0.514444, "knots": 0.514444, "kn": 0.514444, "ft/s": 0.3048},
    "volume": {"ml": 0.001, "l": 1, "litre": 1, "liter": 1, "liters": 1, "litres": 1, "cl": 0.01, "dl": 0.1,
               "m3": 1000, "gal": 3.785411784, "gallon": 3.785411784, "qt": 0.946352946, "pt": 0.473176473,
               "cup": 0.2365882365, "cups": 0.2365882365, "floz": 0.0295735295625, "tbsp": 0.01478676478125,
               "tsp": 0.00492892159375},
    "area": {"m2": 1, "sqm": 1, "km2": 1e6, "cm2": 1e-4, "ft2": 0.09290304, "sqft": 0.09290304, "in2": 0.00064516,
             "acre": 4046.8564224, "acres": 4046.8564224, "ha": 10000, "hectare": 10000, "mi2": 2589988.110336},
    "energy": {"j": 1, "kj": 1000, "cal": 4.184, "kcal": 4184, "wh": 3600, "kwh": 3.6e6, "ev": 1.602176634e-19},
    "angle": {"deg": math.pi / 180, "degree": math.pi / 180, "degrees": math.pi / 180, "rad": 1, "radian": 1,
              "radians": 1, "grad": math.pi / 200, "turn": 2 * math.pi},
}
TEMPS = {"c": "c", "°c": "c", "celsius": "c", "f": "f", "°f": "f", "fahrenheit": "f", "k": "k", "kelvin": "k"}
_CONV = re.compile(r"^\s*(-?[\d.,]+(?:e-?\d+)?)\s*([a-z°/0-9]+)\s+(?:to|in|as|->|=)\s+([a-z°/0-9]+)\s*$", re.I)


def _temp(v, a, b):
    c = v if a == "c" else (v - 32) * 5 / 9 if a == "f" else v - 273.15
    return c if b == "c" else c * 9 / 5 + 32 if b == "f" else c + 273.15


def convert(query):
    """'10 km to mi' -> (value, unit_label) or None."""
    m = _CONV.match(query)
    if not m:
        return None
    v = float(m.group(1).replace(",", ""))
    a, b = m.group(2).lower(), m.group(3).lower()
    if a in TEMPS and b in TEMPS:
        return _temp(v, TEMPS[a], TEMPS[b]), m.group(3)
    for table in UNITS.values():
        if a in table and b in table:
            return v * table[a] / table[b], m.group(3)
    return None


_BASE_IN = re.compile(r"^\s*(0x[\da-f]+|0b[01]+|0o[0-7]+|\d+)\s*(?:(?:to|in|as)\s+(hex|bin|binary|oct|octal|dec|decimal))?\s*$", re.I)


def base_convert(query):
    """'255 to hex', '0xff', '0b1010' -> list of (label, text) or None."""
    m = _BASE_IN.match(query)
    if not m:
        return None
    raw = m.group(1).lower()
    target = (m.group(2) or "").lower()
    if raw.isdigit() and not target:
        return None
    n = int(raw, 0)
    rows = {"dec": ("Decimal", str(n)), "hex": ("Hex", hex(n)), "bin": ("Binary", bin(n)), "oct": ("Octal", oct(n))}
    key = {"binary": "bin", "octal": "oct", "decimal": "dec"}.get(target, target)
    if key:
        return [rows[key]]
    return [rows[k] for k in ("dec", "hex", "bin", "oct") if not raw.startswith({"hex": "0x", "bin": "0b", "oct": "0o"}.get(k, "~"))]
