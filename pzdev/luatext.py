"""Lua as text: writing values that the game reads, and reading plain values out of a test file."""
import re

from pzserver import Problem

SAFE = frozenset(b"0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz _.,:;/-+=()[]{}<>!?#%&*|~^@$'")
TOKEN = re.compile(r"""
    (?P<skip>\s+ | --\[(?P<c>=*)\[.*?\](?P=c)\] | --[^\n]*)
  | (?P<string>"(?:\\.|[^"\\\n])*" | '(?:\\.|[^'\\\n])*' | \[(?P<s>=*)\[.*?\](?P=s)\])
  | (?P<number>(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)
  | (?P<name>[A-Za-z_]\w*)
  | (?P<symbol>.)
""", re.VERBOSE | re.DOTALL)
OPEN, CLOSE = "{([", "})]"
ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"', "'": "'"}


def quote(text):
    """The game damages other characters than ASCII in Lua that it loads, so they are written as bytes."""
    return '"' + "".join(chr(byte) if byte in SAFE else f"\\{byte:03d}" for byte in text.encode("utf-8")) + '"'


def ascii_source(text):
    """A test file in which every other character than ASCII is written as its bytes."""
    return "".join(char if char.isascii() else "".join(f"\\{byte:03d}" for byte in char.encode("utf-8"))
                   for char in text)


def literal(value):
    if value is None:
        return "nil"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return quote(value)
    if isinstance(value, (list, tuple)):
        return "{" + ", ".join(literal(item) for item in value) + "}"
    # An entry that is nil does not exist in Lua.
    return "{" + ", ".join(f"[{quote(key)}] = {literal(item)}" for key, item in value.items()
                           if item is not None) + "}"


def _tokens(text):
    return [(match.lastgroup if match.lastgroup not in ("c", "s") else "string", match[0])
            for match in TOKEN.finditer(text.removeprefix("\ufeff")) if match["skip"] is None]


def _closing(tokens, start):
    """The index of the bracket that closes the one at start, or None."""
    depth = 0
    for index in range(start, len(tokens)):
        kind, text = tokens[index]
        if kind == "symbol":
            depth += (text in OPEN) - (text in CLOSE)
            if depth == 0:
                return index
    return None


def _string(text):
    if text.startswith("["):
        return re.fullmatch(r"\[(=*)\[\n?(.*)\]\1\]", text, re.DOTALL)[2]
    try:
        return re.sub(r"\\(.)", lambda match: ESCAPES[match[1]], text[1:-1], flags=re.DOTALL)
    except KeyError as error:
        raise Problem(f"The escape \\{error.args[0]} cannot be used here.") from None


def read_entries(text, names):
    """{name: value} of the outermost table that the file returns. Only numbers and lists of strings can be read."""
    tokens = _tokens(text)
    for start, token in enumerate(tokens[:-1]):
        if token != ("name", "return") or tokens[start + 1] != ("symbol", "{"):
            continue
        end = _closing(tokens, start + 1)
        if end is not None and all(rest == ("symbol", ";") for rest in tokens[end + 1:]):
            return _entries(tokens[start + 1:end], names)
    raise Problem("It does not end with a table: return { ... }")


def _entries(tokens, names):
    found, depth = {}, 0
    for index, (kind, text) in enumerate(tokens):
        if (depth == 1 and kind == "name" and text in names and tokens[index - 1][1] in ("{", ",", ";")
                and tokens[index + 1:index + 2] == [("symbol", "=")]):
            found[text] = _value(tokens[index + 2:], text)
        if kind == "symbol":
            depth += (text in OPEN) - (text in CLOSE)
    return found


def _value(tokens, name):
    problem = Problem(f"{name} has to be a plain value, because pz-dev reads it before the game runs.")
    kind, text = tokens[0] if tokens else (None, "")
    # The tokens end where the table does, so no next token is fine.
    if kind == "number" and text.isdecimal() and (len(tokens) == 1 or tokens[1][1] in (",", ";")):
        return int(text)
    if (kind, text) != ("symbol", "{"):
        raise problem
    end = _closing(tokens, 0)
    if end is None or (len(tokens) > end + 1 and tokens[end + 1][1] not in (",", ";")):
        raise problem
    values, inside = [], tokens[1:end]
    for index, (kind, text) in enumerate(inside):
        if kind != ("string" if index % 2 == 0 else "symbol") or (index % 2 and text not in (",", ";")):
            raise problem
        if index % 2 == 0:
            values.append(_string(text))
    return values
