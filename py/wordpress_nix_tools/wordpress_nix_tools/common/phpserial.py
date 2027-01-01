"""PHP's ``unserialize`` for the values WordPress keeps in options: strings, numbers,
booleans, null and arrays (``active_plugins``, ``template``, capabilities).

Objects are refused (``O:``/``C:``): an option never needs one to be read here, and a
dump is untrusted input. Lengths count bytes, so the input is bytes or UTF-8 text.

``parse`` and ``unparse`` are for rewriting a value instead: they keep everything,
objects of any class and references included, and run none of it.
"""

from dataclasses import dataclass


class PhpSerialError(ValueError):
    pass


def loads(data: bytes | str):
    raw = data.encode() if isinstance(data, str) else data
    value, end = _value(raw, 0)
    if end != len(raw):
        raise PhpSerialError(f"trailing data at {end}")
    return value


def _until(raw: bytes, i: int, ch: bytes) -> tuple[bytes, int]:
    j = raw.find(ch, i)
    if j < 0:
        raise PhpSerialError(f"expected {ch!r} after {i}")
    return raw[i:j], j + 1


def _value(raw: bytes, i: int):
    if i + 1 >= len(raw) + 1 or i >= len(raw):
        raise PhpSerialError("truncated")
    kind = raw[i : i + 1]
    if kind == b"N":
        if raw[i : i + 2] != b"N;":
            raise PhpSerialError(f"bad null at {i}")
        return None, i + 2
    if raw[i + 1 : i + 2] != b":":
        raise PhpSerialError(f"bad value at {i}")
    i += 2
    if kind == b"b":
        text, i = _until(raw, i, b";")
        return text == b"1", i
    if kind == b"i":
        text, i = _until(raw, i, b";")
        return int(text), i
    if kind == b"d":
        text, i = _until(raw, i, b";")
        return float(text), i
    if kind == b"s":
        text, i = _until(raw, i, b":")
        n = int(text)
        if raw[i : i + 1] != b'"' or raw[i + 1 + n : i + 3 + n] != b'";':
            raise PhpSerialError(f"bad string at {i}")
        return raw[i + 1 : i + 1 + n].decode("utf-8", errors="replace"), i + 3 + n
    if kind == b"a":
        text, i = _until(raw, i, b":")
        n = int(text)
        if raw[i : i + 1] != b"{":
            raise PhpSerialError(f"bad array at {i}")
        i += 1
        out: dict = {}
        for _ in range(n):
            key, i = _value(raw, i)
            if not isinstance(key, (int, str)):
                raise PhpSerialError("array key is not an int or a string")
            out[key], i = _value(raw, i)
        if raw[i : i + 1] != b"}":
            raise PhpSerialError(f"unterminated array at {i}")
        return out, i + 1
    raise PhpSerialError(f"unsupported type {kind!r} at {i - 2}")


#: Deeper than anything a plugin stores, and well inside Python's own limit.
_DEPTH = 200


@dataclass
class Node:
    """One serialized value. KIND is PHP's letter; an array's or an object's PAIRS are
    its keys and values in order, a string's or a custom object's DATA is its bytes, and
    any other's is its text as it stood (``i:5;``)."""

    kind: str
    data: bytes = b""
    pairs: "list[tuple[Node, Node]] | None" = None
    cls: bytes = b""


def parse(raw: bytes) -> Node:
    """A whole serialized value, such that ``unparse(parse(raw)) == raw``."""
    node, end = _node(raw, 0, 0)
    if end != len(raw):
        raise PhpSerialError(f"trailing data at {end}")
    return node


def _count(raw: bytes, i: int) -> tuple[int, int]:
    text, i = _until(raw, i, b":")
    if not text.isdigit() or (len(text) > 1 and text.startswith(b"0")):
        raise PhpSerialError(f"bad length before {i}")
    return int(text), i


def _sized(raw: bytes, i: int, end: bytes) -> tuple[bytes, int]:
    """``<length>:"<bytes>"`` and END after it."""
    n, i = _count(raw, i)
    stop = i + 1 + n
    if raw[i : i + 1] != b'"' or raw[stop : stop + 1 + len(end)] != b'"' + end:
        raise PhpSerialError(f"bad string at {i}")
    return raw[i + 1 : stop], stop + 1 + len(end)


def _node(raw: bytes, i: int, depth: int) -> tuple[Node, int]:
    if depth > _DEPTH:
        raise PhpSerialError("nested too deeply")
    kind = raw[i : i + 1].decode("latin-1")
    if kind == "N" and raw[i : i + 2] == b"N;":
        return Node("N", b"N;"), i + 2
    if raw[i + 1 : i + 2] != b":":
        raise PhpSerialError(f"bad value at {i}")
    if kind and kind in "bidrR":
        text, end = _until(raw, i, b";")
        if b'"' in text or b"{" in text:
            raise PhpSerialError(f"bad value at {i}")
        return Node(kind, raw[i:end]), end
    if kind == "s":
        data, end = _sized(raw, i + 2, b";")
        return Node("s", data), end
    if kind == "E":
        _name, end = _sized(raw, i + 2, b";")
        return Node("E", raw[i:end]), end
    if kind == "C":
        cls, j = _sized(raw, i + 2, b":")
        n, j = _count(raw, j)
        if raw[j : j + 1] != b"{" or raw[j + 1 + n : j + 2 + n] != b"}":
            raise PhpSerialError(f"bad object at {i}")
        return Node("C", raw[j + 1 : j + 1 + n], cls=cls), j + 2 + n
    if kind in ("a", "O"):
        cls, j = _sized(raw, i + 2, b":") if kind == "O" else (b"", i + 2)
        n, j = _count(raw, j)
        if raw[j : j + 1] != b"{":
            raise PhpSerialError(f"bad array at {i}")
        j += 1
        pairs = []
        for _ in range(n):
            key, j = _node(raw, j, depth + 1)
            if key.kind not in "is":
                raise PhpSerialError("array key is not an int or a string")
            value, j = _node(raw, j, depth + 1)
            pairs.append((key, value))
        if raw[j : j + 1] != b"}":
            raise PhpSerialError(f"unterminated array at {j}")
        return Node(kind, pairs=pairs, cls=cls), j + 1
    raise PhpSerialError(f"unsupported type {kind!r} at {i}")


def unparse(node: Node) -> bytes:
    """NODE as PHP serializes it, with the lengths its strings have now."""
    if node.kind == "s":
        return b's:%d:"%s";' % (len(node.data), node.data)
    if node.kind == "C":
        return b'C:%d:"%s":%d:{%s}' % (len(node.cls), node.cls, len(node.data), node.data)
    if node.pairs is None:
        return node.data
    head = b'O:%d:"%s"' % (len(node.cls), node.cls) if node.kind == "O" else b"a"
    body = b"".join(unparse(part) for pair in node.pairs for part in pair)
    return b"%s:%d:{%s}" % (head, len(node.pairs), body)


def as_list(value) -> list:
    """An unserialized PHP list (``a:2:{i:0;…}``) as a Python list of its values."""
    if isinstance(value, dict):
        return [value[k] for k in sorted(value, key=lambda k: (isinstance(k, str), k))]
    if isinstance(value, list):
        return value
    return []


def mysql_unescape(text: str) -> str:
    """A value as mysqldump quotes it (backslash escapes) back to its text."""
    out = []
    i = 0
    table = {"0": "\0", "n": "\n", "r": "\r", "t": "\t", "Z": "\x1a", "b": "\b"}
    while i < len(text):
        c = text[i]
        if c == "\\" and i + 1 < len(text):
            n = text[i + 1]
            out.append(table.get(n, n))
            i += 2
            continue
        out.append(c)
        i += 1
    return "".join(out)
