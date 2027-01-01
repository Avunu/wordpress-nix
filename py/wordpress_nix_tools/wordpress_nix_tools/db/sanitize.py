"""``wordpress-nix db sanitize``: take the people and the secrets out of a copy of a
production database, in place, so that the copy can go to someone who may not see the
original. The counterpart of frappe-nix's ``bench sanitize``, on the same principles.

It denies by default. Text is blanked unless a rule (sanitize.toml beside this file, then
the site's own) keeps or replaces it, in every table there is, so a table or an option
nobody has thought about loses its contents rather than leaking them.

WordPress keeps much of its data as serialized PHP or JSON inside a text column. Those
are taken apart and put together again, entry by entry: serialized strings carry their
lengths, so replacing text in them breaks them. No PHP runs and no plugin is loaded.

It reads the database three times. First the real names, addresses, emails, phone numbers
and credentials are collected. Then each value is rewritten, and what the rules keep is
searched for the collected ones, which are replaced there too. Last, every text column is
searched again, as it is stored. It is one transaction: if a real value is still there,
or a statement fails, nothing has changed. What is found is reported by place and never
by value: the report ends up in logs.
"""

from __future__ import annotations

import collections
import contextlib
import functools
import hashlib
import html
import json
import os
import re
import secrets
import sys
import tomllib
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from itertools import pairwise
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from wordpress_nix_tools.common import phpserial

BUILTIN_RULES = Path(__file__).with_name("sanitize.toml")
#: The site's own rules, in the directory the command runs in.
SITE_RULES = "sanitize.toml"

FAKES = ("first", "last", "name", "email", "login", "phone", "street", "city", "zip", "company", "code")
LISTS = ("keep", "settings", "token", "drop", "clear")

TEXT_TYPES = {"char", "json", "longtext", "mediumtext", "text", "tinytext", "varchar"}
BYTE_TYPES = {"binary", "blob", "longblob", "mediumblob", "tinyblob", "varbinary"}
#: Tables of keys and values: the columns they can have them in.
KEYS = (("option_name", "option_value"), ("meta_key", "meta_value"), ("meta_key", "value"))
CORE = ("options", "postmeta", "posts", "usermeta", "users")
#: table -> (its column, the table it belongs to, that one's column)
OWNERS = {
    "usermeta": ("user_id", "users", "ID"),
    "postmeta": ("post_id", "posts", "ID"),
    "termmeta": ("term_id", "terms", "term_id"),
    "commentmeta": ("comment_id", "comments", "comment_ID"),
    "wc_orders_meta": ("order_id", "wc_orders", "id"),
    "wc_order_addresses": ("order_id", "wc_orders", "id"),
    "wc_order_operational_data": ("order_id", "wc_orders", "id"),
    "woocommerce_order_itemmeta": ("order_item_id", "woocommerce_order_items", "order_item_id"),
}
#: Posts that are history, or requests about a person: their rows go.
GONE_POSTS = ("revision", "customize_changeset", "oembed_cache", "scheduled-action", "user_request")


class SanitizeError(Exception):
    """The database was not sanitized. The text never holds its data."""


# --- Rules ---------------------------------------------------------------------------


@dataclass
class Rules:
    """One sanitize.toml."""

    source: str
    empty: list[str] = field(default_factory=list)
    content: list[str] = field(default_factory=list)
    allow: list[str] = field(default_factory=list)
    #: pattern -> one of LISTS or FAKES
    patterns: dict[str, str] = field(default_factory=dict)
    names: dict[str, str] = field(default_factory=dict)

    @classmethod
    def parse(cls, text: str, source: str) -> Rules:
        try:
            data = tomllib.loads(text)
        except tomllib.TOMLDecodeError as e:
            raise SanitizeError(f"{source}: {e}") from None
        lists, tables = ("empty", "content", "allow", *LISTS), ("fake", "names")
        if unknown := sorted(set(data) - {*lists, *tables}):
            raise SanitizeError(f"{source}: unknown key {', '.join(unknown)}")
        for key in lists:
            value = data.get(key, [])
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                raise SanitizeError(f"{source}: {key} must be a list of strings")
        for key in tables:
            value = data.get(key, {})
            if not isinstance(value, dict) or not set(map(str, value.values())) <= {*FAKES, "clear"}:
                raise SanitizeError(f"{source}: {key} takes {', '.join(FAKES)} or clear")
        patterns: dict[str, str] = {}
        said = [(p, kind) for kind in LISTS for p in data.get(kind, [])] + list(data.get("fake", {}).items())
        for pattern, kind in said:
            if pattern.count(".") not in (1, 2):
                raise SanitizeError(f'{source}: "{pattern}" is not "table.column"')
            if patterns.setdefault(pattern, kind) != kind:
                raise SanitizeError(f'{source}: "{pattern}" is both {patterns[pattern]} and {kind}')
        for pattern in [*data.get("keep", []), *data.get("settings", []), *data.get("content", [])]:
            # Would turn deny-by-default off for the whole site.
            if not pattern.replace("*", "").replace("?", "").strip("."):
                raise SanitizeError(f'{source}: "{pattern}" keeps everything')
        return cls(
            source,
            data.get("empty", []),
            data.get("content", []),
            data.get("allow", []),
            patterns,
            data.get("names", {}),
        )

    def match(self, path: str) -> tuple[str, bool] | None:
        """What this file says of PATH, and whether it names it outright."""
        found = [p for p in self.patterns if p.count(".") == path.count(".") and fnmatchcase(path, p)]
        if not found:
            return None

        def says(pattern: str) -> tuple[bool, int, bool, str]:
            wild = "*" in pattern or "?" in pattern
            careful = self.patterns[pattern] not in ("keep", "settings", "token")
            return not wild, len(re.sub(r"[*?]", "", pattern)), careful, pattern

        best = max(found, key=says)
        return self.patterns[best], "*" not in best and "?" not in best


def snake(name: str) -> str:
    """sendTo, _send-to and Send To: send_to."""
    name = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name.rsplit("\0", 1)[-1])
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


#: A word in a name that says its value is a credential.
_SECRET = {
    "apikey", "auth", "authorization", "bearer", "credential", "credentials", "cvc", "cvv", "dsn",
    "hash", "key", "keys", "licence", "license", "nonce", "pass", "passcode", "passphrase", "passwd",
    "password", "pin", "private", "pwd", "salt", "secret", "secrets", "signature", "ssn", "token",
    "tokens", "webhook", "webhooks",
}  # fmt: skip


class Policy:
    """The rules of all the files together, the later ones first."""

    def __init__(self, files: Iterable[Rules]) -> None:
        self.files = list(files)
        self.rule = functools.cache(self._rule)
        self.named = functools.cache(self._named)
        self.column = functools.cache(self._column)
        self.leaf = functools.cache(self._leaf)

    def _any(self, attr: str, name: str) -> bool:
        return any(fnmatchcase(name, p) for f in self.files for p in getattr(f, attr))

    def is_empty(self, table: str) -> bool:
        return self._any("empty", table)

    def is_content(self, post_type: str) -> bool:
        return self._any("content", post_type)

    def _rule(self, path: str) -> tuple[str, bool] | None:
        return next((m for f in reversed(self.files) if (m := f.match(path))), None)

    def _named(self, name: str) -> str | None:
        """What a name alone says of a value."""
        name = snake(name)
        for f in reversed(self.files):
            for pattern, kind in f.names.items():
                if fnmatchcase(name, pattern):
                    return kind
        return "secret" if _SECRET.intersection(name.split("_")) else None

    def _column(self, table: str, name: str) -> str:
        """What happens to a column, or to the value of a key."""
        rule = self.rule(f"{table}.{name.replace('.', '_')}")
        if rule and (rule[0] != "settings" or rule[1]):
            return rule[0]
        # `woocommerce_*` is settings, but woocommerce_email_from_address is an address.
        return self.named(name) or (rule[0] if rule else "deny")

    def _leaf(self, table: str, key: str, name: str, kind: str) -> str:
        """What happens to the entry NAME inside a value that gets KIND."""
        if rule := self.rule(".".join(part.replace(".", "_") for part in (table, key, name))):
            return rule[0]
        return self.named(name) or kind if kind in ("deny", "settings") else kind


# --- What a value looks like ---------------------------------------------------------

_AT = r"(?:@|%40|&#0*64;)"
# The lengths are bounded: a text can be a megabyte of letters or of digits.
_EMAIL = re.compile(rf"[\w.+'-]{{0,64}}[\w+-]{_AT}(?:[\w-]{{1,63}}\.){{1,8}}[a-zA-Z](?:[\w-]{{0,30}}[a-zA-Z])")
#: logo@2x.png is not one.
_FILES = {"avif", "css", "gif", "ico", "jpeg", "jpg", "js", "json", "mjs", "php", "png", "scss", "svg", "webp"}
_PHONE = re.compile(r"(?<![\w.#/-])\+?\(?\d[\d\s().\-/]{5,20}\d(?![\w-])")
#: A phone number by its shape alone, wherever it stands in a page's text.
_DIALLED = re.compile(
    r"(?<![\w.#/-])(?:\+\d[\d\s().-]{7,17}\d|(?:1[\s.-]?)?(?:\([2-9]\d\d\)\s?|[2-9]\d\d[\s.-])\d{3}[\s.-]\d{4}"
    r"|[2-9]\d{9})(?![\w-])"
)
_TEL = re.compile(r"(?<=tel:)\+?[\d().%-]{7,}")
_AUTHOR = re.compile(r"(?<=/author/)[\w%.-]+")
#: A comment ends at the next one's start too, so that many which are never closed do not
#: each read the rest of the text.
_MARKUP = re.compile(r"<!--(?:(?!<!--|-->).)*+-->|<[^<>]*>|\[[^\[\]]*\]", re.S)
_WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)*")  # noqa: RUF001
_TAG = re.compile(r"</?[a-zA-Z][^<>]*>")
#: What can stand between two words of one name: "Ada Birch", ada-birch, Ada&nbsp;Birch.
#: A tag is a run of \1 (Known.spans).
_GAP = re.compile(r"(?:[\s\-_.+,]|%20|&nbsp;|&#160;|\x01+){1,4}")
_KEY = re.compile(r"[\w+/=.-]{16,}")
_TOKEN = re.compile(r"[A-Za-z0-9][\w.:/+-]{0,39}")
#: What a field for a first or a last name is called, without what says which:
#: billing_first_name and billing_last_name are both "billing".
_PART = re.compile(r"first|last|given|family|sur|name|[\W_]+")
_IMPORTANT = 6  # words of a name or address that are compared

#: What an unknown place may keep: it says nothing of anybody.
_HARMLESS = re.compile(
    r"""
    yes|no|on|off|true|false|null|none|default|auto|enabled|disabled|left|right|center|top|bottom|open|closed
    |publish|inherit|[A-Z]{2}|[a-z]{2,3}_[A-Z]{2}
    |-?\d{1,6}(?:\.\d+)?|-?\d+\.\d{1,8}               # an amount, an ID
    |1\d{9}(?:\d{3})?                                 # a time; no phone number starts so
    |\d{4}-\d\d-\d\d(?:[T\ ]\d\d:\d\d(?::\d\d(?:\.\d+)?)?(?:Z|[+-]\d\d:?\d\d)?)?
    |\d+(?:\.\d+)?(?:px|em|rem|vh|vw|ms|s|%)|\#[0-9a-fA-F]{3,8}
    |\d{1,3}\.\d{1,3}\.\d{1,3}                        # a version
    |field_[0-9a-f]{13}                               # ACF's own
    """,
    re.X,
)
_SWITCH = {"", "0", "1", "yes", "no", "on", "off", "true", "false"}


def _digits(text: str) -> str:
    # The last ten: with or without a country code is the same number.
    return re.sub(r"\D", "", text)[-10:]


def _looks_secret(text: str) -> bool:
    """One long word of letters and digits, and not an address of something."""
    return (
        bool(_KEY.fullmatch(text))
        and "/" not in text.strip("/")
        and bool(re.search(r"\d", text))
        and bool(re.search(r"[A-Za-z]", text))
        # A file, a class or a slug.
        and not re.search(r"\.\w{2,5}$|^[a-z0-9]{1,15}(?:[-_][a-z0-9]{1,15})+$", text)
    )


def _has_at(text: str) -> bool:
    return "@" in text or "%40" in text or "64;" in text


def _is_address(text: str) -> bool:
    """Whether an _EMAIL match is one, and not one of ours."""
    domain = re.split(_AT, text)[-1].lower()
    return domain.rsplit(".", 1)[-1] not in _FILES and domain != "example.invalid"


def _plain_email(text: str) -> str:
    return re.sub(_AT, "@", text).lower().strip("'")


# --- What replaces a value -----------------------------------------------------------

# fmt: off
#: Invented on purpose: a real surname in this list would be somebody's.
_FIRST = [
    "Ada", "Alba", "Arlo", "Bea", "Boyd", "Cato", "Cleo", "Cora", "Dax", "Dora", "Edda", "Enzo", "Esme",
    "Ezra", "Faye", "Finn", "Gia", "Hugo", "Ida", "Ines", "Ivo", "Jada", "Jude", "Kai", "Lena", "Levi",
    "Lola", "Luca", "Mara", "Milo", "Nell", "Nico", "Noor", "Odin", "Opal", "Otto", "Pia", "Remy", "Rhea",
    "Saul", "Skye", "Theo", "Uma", "Vera", "Wade", "Wren", "Yara", "Zane", "Zeke", "Zora",
]
_LAST_A = [
    "Amber", "Ash", "Birch", "Bram", "Cinder", "Clover", "Copper", "Dusk", "Elder", "Ember", "Fable",
    "Fern", "Flint", "Frost", "Hazel", "Hollow", "Juniper", "Lark", "Linden", "Maple", "Marsh", "Mock",
    "Moss", "Nettle", "Onyx", "Pebble", "Quill", "Raven", "Reed", "Rowan", "Rune", "Sable", "Sample",
    "Sorrel", "Tansy", "Test", "Thistle", "Umber", "Willow", "Wisp",
]
_LAST_B = [
    "bell", "bottom", "bury", "combe", "croft", "dale", "fold", "garth", "hurst", "ley", "mere", "mont",
    "ridge", "stead", "thwaite", "wick",
]
_TRADES = ["Bakery", "Books", "Crafts", "Foods", "Garage", "Goods", "Supply", "Tools", "Trading", "Works"]
_CITIES = ["Sampleton", "Testbury", "Mockford", "Dummerville", "Fakenham", "Port Fixture", "New Example"]
# fmt: on


class Faker:
    """A made-up value for a real one. It is picked by a hash of the value with a salt
    that is random, used once and kept nowhere: the same value gets the same one in every
    place, and another in the next run."""

    def __init__(self, salt: str, real: Callable[[str], bool] = lambda _text: False) -> None:
        self.salt = salt
        #: Whether a made-up value happens to be somebody's.
        self.real = real
        self.value = functools.lru_cache(200_000)(self._value)

    def _value(self, kind: str, value: str) -> str:
        made = ""
        for attempt in range(20):
            made = self._make(kind, value, attempt)
            if not self.real(made):
                break
        return made

    def _make(self, kind: str, value: str, attempt: int) -> str:
        if kind == "name":
            words = value.split()
            if len(words) < 2:
                return self._make("first", value, attempt)
            return f"{self._make('first', words[0], attempt)} {self._make('last', words[-1], attempt)}"
        if kind == "phone":
            normal = _digits(value)
        elif kind in ("login", "first", "last"):
            # A login and the slug WordPress makes of it are the same person.
            normal = re.sub(r"[\W_]+", "", value.lower())
        else:
            normal = " ".join(value.lower().split())
        h = hashlib.sha256(f"{self.salt}{attempt or ''}{normal}".encode()).hexdigest()
        n = [int(h[i : i + 7], 16) for i in range(0, 28, 7)]
        last = _LAST_A[n[1] % len(_LAST_A)] + _LAST_B[n[2] % len(_LAST_B)]
        return {
            "first": _FIRST[n[0] % len(_FIRST)],
            "last": last,
            "email": f"user-{h[30:42]}@example.invalid",
            "login": f"user-{h[30:42]}",
            "phone": f"+1 555 {n[0] % 1000:03d} {n[1] % 10000:04d}",
            "street": f"{1 + n[0] % 9998} {_LAST_A[n[1] % len(_LAST_A)]} Street",
            "city": _CITIES[n[0] % len(_CITIES)],
            "zip": f"{n[0] % 100000:05d}",
            "company": f"{last} {_TRADES[n[3] % len(_TRADES)]}",
            "code": h[30:46],
        }[kind]


# --- What must not be left -----------------------------------------------------------


class Known:
    """The real values, in the forms a text can repeat them in."""

    def __init__(self, allow: Iterable[str] = ()) -> None:
        allow = [a.lower() for a in allow]
        self.allow = {tuple(_WORD.findall(a)) for a in allow}
        self.allow_emails = {a for a in allow if "@" in a}
        self.emails: set[str] = set()
        self.numbers: set[str] = set()
        #: names and addresses of two words or more, and their kind
        self.phrases: dict[tuple[str, ...], str] = {}
        #: how each of them starts, and how long those that start so are
        self.starts: dict[tuple[str, ...], set[int]] = {}
        #: Words with a digit in them, as a login has: nobody's ordinary word.
        self.odd: dict[str, str] = {}
        #: The other single words of names. A page says "Amazing Grace" as often as it
        #: means Grace, so these are only counted.
        self.words: set[str] = set()
        self.keys: set[str] = set()

    def add(self, kind: str, value: str) -> None:
        value = html.unescape(value)
        for email in _EMAIL.findall(value) if _has_at(value) else ():
            if _is_address(email) and _plain_email(email) not in self.allow_emails:
                self.emails.add(_plain_email(email))
        if kind == "phone":
            if len(number := _digits(value)) >= 7:
                self.numbers.add(number)
        elif kind in ("secret", "code"):
            if _looks_secret(value):
                self.keys.add(value)
        elif kind in ("first", "last", "name", "login", "street", "company") and "@" not in value:
            words = tuple(_WORD.findall(value.lower()))[:_IMPORTANT]
            if words in self.allow:
                return
            if kind != "login" and len(words) >= (3 if kind == "street" else 2):
                self.phrases.setdefault(words, kind)
                self.starts.setdefault(words[:2], set()).add(len(words))
            if kind in ("street", "company"):
                return
            for word in words:
                if len(word) >= 5 and re.search(r"\d", word) and re.search(r"[^\W\d]", word):
                    self.odd.setdefault(word, kind)
                elif len(word) >= 4 and not re.search(r"\d", word) and kind != "login":
                    self.words.add(word)

    def is_real(self, text: str) -> bool:
        return self.find(text) is not None

    def spans(self, text: str) -> Iterator[tuple[int, int, str]]:
        """Where a name, an address or a login of somebody's stands in TEXT, in order.

        First as it is written, which finds one inside a tag; where there is none, with
        the tags taken out, which finds <b>Ada</b> Birch."""
        found = False
        for span in self._spans(text):
            found = True
            yield span
        if not found and "<" in text:
            yield from self._spans(_TAG.sub(lambda m: "\x01" * len(m[0]), text))

    def _spans(self, text: str) -> Iterator[tuple[int, int, str]]:
        if not self.phrases and not self.odd:
            return
        words = [(m[0].lower(), m.start(), m.end()) for m in _WORD.finditer(text)]
        i = 0
        while i < len(words):
            word, start, end = words[i]
            length = 1
            if i + 1 < len(words) and (lengths := self.starts.get((word, words[i + 1][0]))):
                for n in sorted(lengths, reverse=True):
                    run = words[i : i + n]
                    kind = self.phrases.get(tuple(w[0] for w in run))
                    if kind and all(_GAP.fullmatch(text, a[2], b[1]) for a, b in pairwise(run)):
                        length = n
                        yield start, run[-1][2], kind
                        break
            if length == 1 and word in self.odd:
                yield start, end, self.odd[word]
            i += length

    def find(self, text: str) -> str | None:
        """What kind of real value TEXT repeats."""
        if self.emails and _has_at(text):
            if any(_plain_email(m) in self.emails for m in _EMAIL.findall(text)):
                return "email"
        if self.numbers and any(_digits(m) in self.numbers for m in _PHONE.findall(text)):
            return "phone number"
        if self.keys and any(m in self.keys for m in _KEY.findall(text)):
            return "credential"
        for _start, _end, kind in self.spans(text):
            return "address" if kind == "street" else "name"
        return None


# --- Rewriting one value -------------------------------------------------------------


def _php(text: str) -> phpserial.Node | None:
    if text[0] not in "aOCs" or not re.match(r"(?:[aOC]:\d+:|s:\d+:\")", text) or text[-1] not in ";}":
        return None
    try:
        return phpserial.parse(text.encode("utf-8", "surrogateescape"))
    except phpserial.PhpSerialError:
        return None


def _json(text: str) -> Any:
    if text[0] + text[-1] not in ("{}", "[]"):
        return None
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, (dict, list)) else None


class Cleaner:
    """Rewrites one value at a time. With COLLECT it also adds what it replaces to KNOWN."""

    def __init__(self, policy: Policy, known: Known, faker: Faker, *, collect: bool = False) -> None:
        self.policy, self.known, self.faker, self.collect = policy, known, faker, collect
        #: table.key -> the kept values with a single word of somebody's name in them
        self.words: collections.Counter[str] = collections.Counter()
        #: The made-up phone numbers, by their digits.
        self.numbers: set[str] = set()
        #: The first and last names of the record that is being read, by _PART.
        self.parts: dict[str, dict[str, str]] = {}

    def value(self, text: str, kind: str, table: str, key: str, name: str = "", depth: int = 0) -> str:
        """TEXT as it may be: the whole of a column, or an entry inside one."""
        if not text or kind == "keep" and len(text) < 3:
            return text
        if kind == "cron":
            return self._cron(text)
        if kind not in ("blank", "clear", "secret") and depth < 20:
            if node := _php(text):
                self._walk(node, kind, table, key, name, depth)
                return phpserial.unparse(node).decode("utf-8", "surrogateescape")
            if (data := _json(text)) is not None:
                made = self._json(data, kind, table, key, name, depth)
                if made == data:
                    return text
                out = json.dumps(made, ensure_ascii="\\u" in text, separators=(",", ":"))
                return out.replace("/", "\\/") if "\\/" in text else out
        return self._text(text, kind, table, key, name)

    def _child(self, kind: str, table: str, key: str, name: str) -> str:
        return self.policy.leaf(table, key, name, kind)

    def _walk(self, node: phpserial.Node, kind: str, table: str, key: str, name: str, depth: int) -> None:
        """Rewrite NODE in place. Nothing is taken out: a later R: counts what is before it."""
        if node.kind == "s":
            text = node.data.decode("utf-8", "surrogateescape")
            made = self.value(text, kind, table, key, name, depth + 1)
            node.data = made.encode("utf-8", "surrogateescape")
        elif node.kind in "id":
            made = self._number(node.data[2:-1].decode("latin-1"), kind)
            node.data = f"{node.kind}:{made or 0};".encode()
        elif node.kind == "C" and kind != "keep":
            # An object that wrote itself, in a form only its class knows.
            node.kind, node.data = "N", b"N;"
        elif node.pairs is not None:
            if depth > 60:
                raise SanitizeError(f"{table}.{key}: nested too deeply")
            with self.together():
                for k, v in node.pairs:
                    at, inner = name, kind
                    if k.kind == "s":
                        at = k.data.decode("utf-8", "surrogateescape")
                        k.data = self._name(at, kind).encode("utf-8", "surrogateescape")
                        inner = self._child(kind, table, key, at)
                    self._walk(v, inner, table, key, at, depth + 1)

    def _json(self, data: Any, kind: str, table: str, key: str, name: str, depth: int) -> Any:
        if isinstance(data, dict):
            with self.together():
                return {
                    self._name(k, kind): self._json(v, self._child(kind, table, key, k), table, key, k, depth + 1)
                    for k, v in data.items()
                }
        if isinstance(data, list):
            return [self._json(v, kind, table, key, name, depth + 1) for v in data]
        if isinstance(data, str):
            return self.value(data, kind, table, key, name, depth + 1)
        if isinstance(data, (int, float)) and not isinstance(data, bool):
            return data if self._number(str(data), kind) else 0
        return data

    def _number(self, text: str, kind: str) -> str:
        """A number, or nothing when it can be somebody's."""
        if kind in ("clear", "secret") and text not in _SWITCH:
            self._learn("secret", text)
            return ""
        if kind == "phone" and len(_digits(text)) >= 7:
            self._learn("phone", text)
            return ""
        if _digits(text) in self.known.numbers:
            return ""
        if kind in ("keep", "settings", "token"):
            return text
        return text if kind != "zip" and _HARMLESS.fullmatch(text) else ""

    def _name(self, name: str, kind: str) -> str:
        """The key of an entry: an identifier, or a list of people's addresses."""
        if kind == "keep" or re.fullmatch(r"[\w\s.:/\\\0*|-]{0,80}", name):
            return self.scrub(name)
        if _has_at(name) and _EMAIL.search(name):
            return self._emails(name)
        return self.scrub(name) if kind == "settings" else self.faker.value("code", name)

    def _learn(self, kind: str, value: str) -> None:
        if self.collect:
            self.known.add(kind, value)

    def _emails(self, text: str, *, everything: bool = True) -> str:
        """TEXT with each address in it replaced."""

        def swap(m: re.Match) -> str:
            plain = _plain_email(m[0])
            if not _is_address(m[0]) or plain in self.known.allow_emails:
                return m[0]
            if not everything and plain not in self.known.emails:
                return m[0]
            self._learn("email", plain)
            made = self.faker.value("email", plain)
            return made if "@" in m[0] else made.replace("@", re.search(_AT, m[0])[0])  # type: ignore[index]

        return _EMAIL.sub(swap, text)

    def _text(self, text: str, kind: str, table: str, key: str, name: str) -> str:
        """A text that holds nothing else."""
        if kind in FAKES:
            return self._fake(text, kind, table, key, name)
        if kind == "token":
            return self.scrub(text) if _TOKEN.fullmatch(text) and not _PHONE.search(text) else ""
        if kind in ("blank", "clear", "secret"):
            if kind == "secret" and text in _SWITCH:
                return text
            self._learn("secret", text)
            return ""
        if kind == "settings" and _looks_secret(text):
            self._learn("secret", text)
            return ""
        if kind in ("keep", "settings"):
            return self.scrub(text, f"{table}.{key}")
        # Nobody has said what this is.
        if _HARMLESS.fullmatch(text):
            return self.scrub(text)
        self._learn("secret", text)
        if not _has_at(text):
            return ""
        made = self._emails(text)
        return made if re.fullmatch(r"(?:user-\w+@example\.invalid[\s,;]*)+", made) else ""

    def _fake(self, text: str, kind: str, table: str, key: str, name: str) -> str:
        bare = text.strip()
        if not bare or bare.lower() in _SWITCH:
            return text
        if _has_at(bare) and kind != "street" and _EMAIL.search(bare):
            made = self._emails(bare)
            beside = _EMAIL.sub(" ", bare)
            if not re.search(r"[^\W_]", beside):
                return made
            # "Ada Birch <ada@shop.example>", "Birch, ada@shop.example": the addresses alone.
            if kind in ("first", "last", "name"):
                self._learn(kind, beside)
            return ", ".join(_EMAIL.findall(made))
        # `checkout_phone_field` = "optional" is a setting, and nobody's number. Any other
        # words in a field for one, such as "ask for Ada", are somebody's.
        if kind == "phone" and bare in ("optional", "required", "hidden"):
            return text
        nobody = (
            kind == "email"
            or (kind == "phone" and len(_digits(bare)) < 7)
            or (kind == "zip" and not re.search(r"\d", bare))
            or (kind in ("first", "last", "name", "company", "street", "city") and not re.search(r"[^\W\d_]", bare))
        )
        if nobody:
            return "" if kind == "zip" else self._text(text, "deny", table, key, "")
        self._learn(kind, bare)
        if self.collect and kind in ("first", "last"):
            self._pair(kind, bare, name or key)
        return self.faker.value(kind, bare)

    def _pair(self, kind: str, value: str, name: str) -> None:
        """Ada in one field and Birch in the next are Ada Birch."""
        parts = self.parts.setdefault(_PART.sub("", snake(name)), {})
        parts[kind] = value
        if len(parts) == 2 and len(parts["first"]) > 1:
            self._learn("name", f"{parts['first']} {parts['last']}")

    @contextlib.contextmanager
    def together(self, parts: dict[str, dict[str, str]] | None = None) -> Iterator[None]:
        """What is read now belongs to one record: a row, its metadata, an array in it."""
        before, self.parts = self.parts, {} if parts is None else parts
        try:
            yield
        finally:
            self.parts = before

    def scrub(self, text: str, place: str = "") -> str:
        """A text that is kept, with the real values in it replaced."""
        if len(text) < 4:
            return text
        if _has_at(text):
            text = self._emails(text)
        if re.search(r"\d{4}", text):
            text = self._phones(text)
        if "/author/" in text:
            text = _AUTHOR.sub(lambda m: self.faker.value("login", m[0]), text)
        if self.collect:
            return text  # Nothing is known yet.
        if self.known.keys:
            text = _KEY.sub(lambda m: self.faker.value("code", m[0]) if m[0] in self.known.keys else m[0], text)
        for _ in range(2):  # As it is written, then across tags.
            out, at = [], 0
            for start, end, kind in self.known.spans(text):
                out += [text[at:start], self._like(text[start:end], kind)]
                at = end
            if not out:
                break
            text = "".join(out) + text[at:]
        if place and self.known.words and any(w.lower() in self.known.words for w in _WORD.findall(text)):
            self.words[place] += 1
        return text

    def _like(self, real: str, kind: str) -> str:
        """A made-up value written as REAL is: ada-birch becomes cora-mossley."""
        words = [(m[0], m.start(), m.end()) for m in _WORD.finditer(_TAG.sub(lambda m: "\x01" * len(m[0]), real))]
        made = self.faker.value(kind, " ".join(w[0] for w in words))
        if len(words) > 1:
            made = made.replace(" ", real[words[0][2] : words[1][1]])
        return made.lower() if real.islower() else made

    def _phones(self, text: str) -> str:
        def made(m: re.Match) -> str:
            fake = self.faker.value("phone", m[0])
            self.numbers.add(_digits(fake))
            return fake

        def known(m: re.Match) -> str:
            return made(m) if _digits(m[0]) in self.known.numbers else m[0]

        def dialled(m: re.Match) -> str:
            if _digits(m[0]) in self.numbers:
                return m[0]  # One of ours.
            self._learn("phone", m[0])
            return made(m)

        text = _TEL.sub(lambda m: dialled(m).replace(" ", "-"), text)
        # Numbers in tags and shortcodes are sizes and IDs; in the text they are not.
        out, at = [], 0
        for m in _MARKUP.finditer(text):
            out += [_DIALLED.sub(dialled, text[at : m.start()]), m[0]]
            at = m.end()
        return _PHONE.sub(known, "".join(out) + _DIALLED.sub(dialled, text[at:]))

    def _cron(self, text: str) -> str:
        """The scheduled events that are about nothing in particular. One with arguments
        goes whole: it is filed under a hash of them."""
        node = _php(text)
        if node is None or node.pairs is None:
            return ""

        def plain(event: phpserial.Node) -> bool:
            args = [v for k, v in event.pairs or [] if k.data == b"args"]
            return all(a.pairs == [] for a in args) and bool(args)

        times = []
        for when, hooks in node.pairs:
            if hooks.pairs is None:  # version
                times.append((when, hooks))
                continue
            for _hook, events in hooks.pairs:
                events.pairs = [e for e in events.pairs or [] if plain(e[1])]
            hooks.pairs = [h for h in hooks.pairs if h[1].pairs]
            if hooks.pairs:
                times.append((when, hooks))
        node.pairs = times
        return phpserial.unparse(node).decode("utf-8", "surrogateescape")


# --- The database --------------------------------------------------------------------


def quote(name: str) -> str:
    return "`" + name.replace("`", "``") + "`"


@dataclass(frozen=True)
class Column:
    name: str
    nullable: bool
    limit: int | None
    unique: bool
    binary: bool
    json: bool


@dataclass
class Table:
    full: str
    #: The name rules use: without the prefix, and without a network's site number.
    name: str
    #: What its blog's tables start with ("" for a table that is not WordPress's).
    blog: str
    key: list[str]
    text: list[Column]
    #: Columns of other types that go, and what each gets.
    clear: dict[str, str]
    #: The key and value columns of a table of those.
    keyed: tuple[str, str] | None
    empty: bool = False
    #: The columns that say whose row it is, in a table of keys and values.
    owner: list[str] = field(default_factory=list)


def _query(cur, statement: str, args: Any = None) -> list[tuple]:
    cur.execute(statement, args)
    return list(cur.fetchall())


def find_prefix(names: Iterable[str]) -> str:
    """The table prefix: every other one has to start with it (a network's wp_2_)."""
    names = set(names)
    found = sorted(
        (p for n in names if n.endswith("options") and {(p := n[:-7]) + t for t in CORE[:3]} <= names), key=len
    )
    found = [p for p in found if p + "users" in names]
    if not found:
        raise SanitizeError("no WordPress tables here (give --prefix if they are only incomplete)")
    if len(found) > 1:
        raise SanitizeError(f"more than one WordPress here ({', '.join(found)}): choose one with --prefix")
    return found[0]


def read_schema(cur, policy: Policy, prefix: str | None = None) -> tuple[str, list[Table]]:
    rows = _query(
        cur,
        "SELECT c.table_name, c.column_name, c.data_type, c.is_nullable, c.character_maximum_length, c.column_key, "
        "coalesce(c.generation_expression, '') FROM information_schema.columns c "
        "JOIN information_schema.tables t USING (table_schema, table_name) "
        "WHERE c.table_schema = DATABASE() AND t.table_type = 'BASE TABLE' ORDER BY c.table_name, c.ordinal_position",
    )
    by_table: dict[str, list[tuple]] = collections.defaultdict(list)
    for table, *rest in rows:
        by_table[table].append(tuple(rest))
    if prefix is None:
        prefix = find_prefix(by_table)
    elif f"{prefix}options" not in by_table:
        raise SanitizeError(f"no table {prefix}options")
    is_json = {
        (table, m[1])
        for table, clause in _query(
            cur,
            "SELECT table_name, check_clause FROM information_schema.check_constraints "
            "WHERE constraint_schema = DATABASE()",
        )
        if (m := re.fullmatch(r"json_valid\(`(.+)`\)", clause))
    }
    # A key of several columns makes none of them unique by itself, but a blank in
    # each could still meet another.
    shared = {
        (t, c)
        for t, c in _query(
            cur,
            "SELECT table_name, column_name FROM information_schema.statistics "
            "WHERE table_schema = DATABASE() AND non_unique = 0",
        )
    }
    tables = []
    for full, columns in by_table.items():
        blog, name = "", full
        if full.startswith(prefix):
            m = re.fullmatch(r"(\d+_)?(.+)", full[len(prefix) :])
            assert m
            # wp_2_posts is site 2's; wp_2_things without a wp_2_options is a plugin's.
            number = m[1] if m[1] and f"{prefix}{m[1]}options" in by_table else ""
            blog = prefix + (number or "")
            name = full[len(blog) :]
        names = {c[0] for c in columns}
        keyed = next((k for k in KEYS if set(k) <= names), None)
        table = Table(full, name, blog, [c[0] for c in columns if c[4] == "PRI"], [], {}, keyed)
        if keyed:
            table.owner = [c[0] for c in columns if c[0].endswith("_id") and c[4] != "PRI" and c[1] not in TEXT_TYPES]
        for column, kind, nullable, limit, _key, generated in columns:
            if generated:
                continue
            if kind in TEXT_TYPES | BYTE_TYPES:
                table.text.append(
                    Column(
                        column,
                        nullable == "YES",
                        limit,
                        (full, column) in shared,
                        kind in BYTE_TYPES,
                        (full, column) in is_json,
                    )
                )
            elif kind not in ("enum", "set") and policy.column(name, column) in ("clear", "phone"):
                number = kind.endswith("int") or kind in ("decimal", "double", "float")
                table.clear[column] = "NULL" if nullable == "YES" else "0" if number else f"DEFAULT({quote(column)})"
        changing = [c.name for c in table.text if not (keyed and c.name == keyed[0]) and not _stays(policy, name, c)]
        table.empty = (
            policy.is_empty(name)
            # Without a key there is no saying which row is which; and a key that is
            # itself text that has to go names a row after what it must not say.
            or (bool(changing) and (not table.key or bool(set(changing) & set(table.key))))
        )
        if table.empty and blog and name in CORE:
            raise SanitizeError(f"{full} has lost its primary key: put it back first (restore-core-keys)")
        tables.append(table)
    return prefix, tables


def _stays(policy: Policy, table: str, column: Column) -> bool:
    return policy.column(table, column.name) in ("keep", "token")


def strip_key(key: str, prefix: str, blog: str) -> str:
    """wp_capabilities and wp_2_capabilities: capabilities."""
    for p in (blog, prefix):
        if p and key.startswith(p):
            rest = key[len(p) :]
            return re.sub(r"^\d+_", "", rest) if p == prefix else rest
    return key


class Work:
    """The passes over the database. READ sees it as it was, and WRITE changes it."""

    def __init__(self, read, write, policy: Policy, prefix: str, tables: list[Table], say) -> None:
        self.read, self.write, self.policy, self.prefix, self.tables, self.say = (
            read,
            write,
            policy,
            prefix,
            tables,
            say,
        )
        self.cur = write.cursor()
        self.by_name = {(t.blog, t.name): t for t in tables}
        #: blog -> the posts whose text stays, and their titles
        self.kept: dict[str, set[int]] = {}
        self.titles: dict[str, set[str]] = {}
        self._kept_posts()

    def _kept_posts(self) -> None:
        for t in self.tables:
            if t.name != "posts" or not t.blog:
                continue
            kept, titles = self.kept.setdefault(t.blog, set()), self.titles.setdefault(t.blog, set())
            for post, kind, status, password, title in self.stream(
                f"SELECT ID, post_type, post_status, post_password, post_title FROM {quote(t.full)}"
            ):
                live = status == "publish" or (kind == "attachment" and status == "inherit")
                if live and not password and self.policy.is_content(kind):
                    kept.add(post)
                    if kind in ("product", "product_variation"):
                        titles.add(title)

    def stream(self, statement: str, conn=None) -> Iterator[tuple]:
        import pymysql.cursors

        with (conn or self.read).cursor(pymysql.cursors.SSCursor) as cur:
            cur.execute(statement)
            while rows := cur.fetchmany(2000):
                yield from rows

    # -- one row

    def row(self, t: Table, cleaner: Cleaner, row: dict[str, Any]) -> dict[str, Any] | None:
        """ROW's new text, or None when the row goes."""
        if t.keyed:
            return self._keyed(t, cleaner, row)
        if t.name == "posts" and t.blog:
            return self._post(t, cleaner, row)
        out = {}
        for c in t.text:
            kind = self.policy.column(t.name, c.name)
            if t.name == "woocommerce_order_items" and c.name == "order_item_name":
                product = row[c.name] in self.titles.get(t.blog, ())
                out[c.name] = cleaner.scrub(row[c.name]) if product else f"Item {row[t.key[0]]}"
                continue
            out[c.name] = self._cell(c, cleaner, row[c.name], kind, t.name)
        return out

    def _cell(self, c: Column, cleaner: Cleaner, value: Any, kind: str, table: str, key: str = "") -> Any:
        if value is None or value in ("", b""):
            return value
        if c.binary:
            try:
                text = value.decode()
            except UnicodeDecodeError:
                return b""
            return cleaner.value(text, kind, table, key or c.name, key or c.name).encode()
        made = cleaner.value(value, kind, table, key or c.name, key or c.name)
        if c.limit and len(made) > c.limit:
            made = cleaner.faker.value("code", value)[: c.limit] if c.unique else made[: c.limit]
        if not made:
            if c.json:
                return "{}"
            if c.unique:
                return cleaner.faker.value("code", value)[: c.limit]
        return made

    def _keyed(self, t: Table, cleaner: Cleaner, row: dict[str, Any]) -> dict[str, Any] | None:
        assert t.keyed
        key, value = t.keyed
        name = strip_key(row[key] or "", self.prefix, t.blog)
        kind = self.key_kind(t, name)
        if kind == "drop":
            return None
        if t.name == "postmeta" and kind in ("keep", "settings") and row["post_id"] not in self.kept[t.blog]:
            kind = "deny"  # What a draft or an order says is not the site's.
        out = {}
        for c in t.text:
            if c.name == key:
                out[key] = cleaner.scrub(row[key]) if row[key] else row[key]
            elif c.name == value:
                out[value] = self._cell(c, cleaner, row[value], kind, t.name, name)
            else:
                out[c.name] = self._cell(c, cleaner, row[c.name], self.policy.column(t.name, c.name), t.name)
        return out

    def key_kind(self, t: Table, name: str) -> str:
        return "cron" if t.name == "options" and name == "cron" else self.policy.column(t.name, name)

    def _post(self, t: Table, cleaner: Cleaner, row: dict[str, Any]) -> dict[str, Any]:
        kept = row["ID"] in self.kept[t.blog]
        out = {}
        for c in t.text:
            value = row[c.name]
            if kept or c.name in ("post_type", "post_status", "post_mime_type", "comment_status", "ping_status"):
                out[c.name] = self._cell(c, cleaner, value, self.policy.column("posts", c.name), "posts")
                continue
            if value and cleaner.collect:
                cleaner.value(value, "deny", "posts", c.name)
            label = f"{row['post_type']} {row['ID']}"
            made = {"post_title": label, "post_name": label.replace(" ", "-"), "guid": f"urn:wordpress:{row['ID']}"}
            out[c.name] = made.get(c.name, "") if value else value
        return out

    # -- the passes

    def rows(self, t: Table) -> Iterator[dict[str, Any]]:
        columns = [*t.key, *(c.name for c in t.text if c.name not in t.key)]
        extra = [c for c in t.owner if c not in columns]
        for values in self.stream(f"SELECT {', '.join(map(quote, columns + extra))} FROM {quote(t.full)}"):
            yield dict(zip(columns + extra, values, strict=True))

    def collect(self, known: Known) -> None:
        # Nothing is replaced yet, so what it makes of a value does not matter.
        cleaner = Cleaner(self.policy, known, Faker(""), collect=True)
        for t in self.tables:
            owners: dict[tuple, dict[str, dict[str, str]]] = {}
            for row in self.rows(t) if t.text else ():
                # A customer's metadata is a row for each name, in any order.
                owner = tuple(row[c] for c in t.owner)
                with cleaner.together(owners.get(owner) if owner else None):
                    self.row(t, cleaner, row)
                    if owner and cleaner.parts:
                        owners[owner] = cleaner.parts

    def prepare(self) -> None:
        """The rows that go: history, and what belongs to nothing any more."""
        for t in self.tables:
            if t.empty:
                # Not TRUNCATE, which commits.
                self.execute(t, f"DELETE FROM {quote(t.full)}")
            elif t.name == "posts" and t.blog:
                gone = ", ".join(f"'{p}'" for p in GONE_POSTS)
                self.execute(
                    t, f"DELETE FROM {quote(t.full)} WHERE post_type IN ({gone}) OR post_status = 'auto-draft'"
                )
        for (blog, name), t in self.by_name.items():
            if name in OWNERS and blog and not t.empty:
                column, owner, owner_key = OWNERS[name]
                parent = self.by_name.get((blog, owner)) or self.by_name.get((self.prefix, owner))
                if parent:
                    self.execute(
                        t,
                        f"DELETE m FROM {quote(t.full)} m LEFT JOIN {quote(parent.full)} o "
                        f"ON o.{quote(owner_key)} = m.{quote(column)} WHERE o.{quote(owner_key)} IS NULL",
                    )

    def execute(self, t: Table, statement: str, rows: list | None = None) -> None:
        try:
            self.cur.executemany(statement, rows) if rows is not None else self.cur.execute(statement)
        except Exception as e:
            # Not str(e): it quotes the row.
            code = e.args[0] if e.args else type(e).__name__
            raise SanitizeError(
                f"{t.full}: MariaDB refused the change (error {code}). "
                f'Give the column a rule in {SITE_RULES}, or list the table in "empty".'
            ) from None

    def rewrite(self, cleaner: Cleaner) -> None:
        for number, t in enumerate(self.tables):
            if t.empty:
                continue
            for column, blank in t.clear.items():
                self.execute(t, f"UPDATE {quote(t.full)} SET {quote(column)} = {blank}")
            if t.text and t.key:
                self._rewrite(t, cleaner, f"_sanitize_{number}")

    def _rewrite(self, t: Table, cleaner: Cleaner, temporary: str) -> None:
        columns = [c.name for c in t.text if c.name not in t.key]
        if not columns:
            return
        names = ", ".join(map(quote, [*t.key, *columns]))
        key = ", ".join(map(quote, t.key))
        changed: list[tuple] = []
        gone: list[tuple] = []
        started = False

        def flush() -> None:
            nonlocal started
            if not started:
                self.execute(
                    t,
                    f"CREATE TEMPORARY TABLE {temporary} (PRIMARY KEY ({key})) ENGINE=InnoDB "
                    f"AS SELECT {names} FROM {quote(t.full)} WHERE FALSE",
                )
                started = True
            marks = ", ".join(["%s"] * (len(t.key) + len(columns)))
            self.execute(t, f"INSERT INTO {temporary} ({names}) VALUES ({marks})", changed)
            changed.clear()

        for row in self.rows(t):
            new = self.row(t, cleaner, row)
            if new is None:
                gone.append(tuple(row[k] for k in t.key))
            elif any(new[c] != row[c] for c in columns):
                changed.append(tuple(row[k] for k in t.key) + tuple(new[c] for c in columns))
                if len(changed) >= 2000:
                    flush()
        if changed:
            flush()
        if started:
            on = " AND ".join(f"t.{quote(k)} = n.{quote(k)}" for k in t.key)
            sets = ", ".join(f"t.{quote(c)} = n.{quote(c)}" for c in columns)
            self.execute(t, f"UPDATE {quote(t.full)} t JOIN {temporary} n ON {on} SET {sets}")
            self.execute(t, f"DROP TEMPORARY TABLE {temporary}")
        if gone:
            marks = " AND ".join(f"{quote(k)} = %s" for k in t.key)
            self.execute(t, f"DELETE FROM {quote(t.full)} WHERE {marks}", gone)

    def leaks(self, known: Known) -> list[tuple[str, str, int]]:
        """Where a real value still is, in any text column of any table, as it is stored."""
        found: collections.Counter[tuple[str, str]] = collections.Counter()
        for t in self.tables:
            if not t.text:
                continue
            names = [c.name for c in t.text]
            for values in self.stream(f"SELECT {', '.join(map(quote, names))} FROM {quote(t.full)}", self.write):
                for name, value in zip(names, values, strict=True):
                    if not value:
                        continue
                    text = value.decode("utf-8", "replace") if isinstance(value, bytes) else value
                    if kind := known.find(_unescaped(text)):
                        found[f"{t.full}.{name}", kind] += 1
        return [(place, kind, n) for (place, kind), n in sorted(found.items())]


def _unescaped(text: str) -> str:
    """TEXT without JSON's escapes, which could hide a value from the search."""
    if "\\" not in text:
        return text
    text = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m[1], 16)), text)
    return re.sub(r"\\+([nrt/\"])", lambda m: " " if m[1] in "nrt" else m[1], text)


# --- The command ---------------------------------------------------------------------


def _host(url: str) -> str:
    host = (urlparse(url if "//" in url else f"//{url}").hostname or "").lower()
    return host.removeprefix("www.")


def _is_local(host: str) -> bool:
    return (
        host in ("localhost", "::1", "example.com", "example.org", "example.net")
        or host.startswith("127.")
        or host.rsplit(".", 1)[-1] in ("localhost", "test", "invalid", "example", "local")
    )


def check_copy(home: str, copy_of: str | None, env: str) -> None:
    """Refuse what may be production: this destroys data, and has to be meant."""
    host = _host(home)
    if env == "production":
        raise SanitizeError("WP_ENV is production. Sanitizing destroys data: do it on a copy.")
    if copy_of is not None:
        if _host(copy_of) != host:
            raise SanitizeError(f"this database's home is {host or 'not set'}, not {_host(copy_of)}")
    elif not _is_local(host):
        raise SanitizeError(
            f"this database still says it is {host or 'nowhere'}, so it may be production. Sanitizing destroys "
            f"data: do it on a copy (`wp restore` makes one). If this is a copy, say so: --copy-of {host or 'HOST'}"
        )


def _convert(cur, tables: Iterable[Table], say) -> None:
    """Old tables can be MyISAM, which cannot undo a change."""
    names = {t.full for t in tables}
    for (name,) in _query(
        cur,
        "SELECT table_name FROM information_schema.tables WHERE table_schema = DATABASE() "
        "AND table_type = 'BASE TABLE' AND engine <> 'InnoDB'",
    ):
        if name in names:
            say(f"{name}: converting to InnoDB, so that a failure can be undone")
            cur.execute(f"ALTER TABLE {quote(name)} ENGINE=InnoDB")


def sanitize(
    connect: Callable[[], Any],
    files: Iterable[Rules],
    *,
    prefix: str | None = None,
    copy_of: str | None = None,
    env: str = "",
    strict: bool = False,
    say: Callable[[str], None] = lambda _message: None,
) -> dict[str, int]:
    """Sanitize the database CONNECT connects to, or leave its data as it was.

    Returns where one word of somebody's name is in what was kept: too often a
    coincidence to refuse for, unless STRICT.
    """
    policy = Policy(files)
    write, read = connect(), connect()
    try:
        cur = write.cursor()
        prefix, tables = read_schema(cur, policy, prefix)
        options = quote(f"{prefix}options")
        site = dict(
            _query(
                cur,
                f"SELECT option_name, option_value FROM {options} WHERE option_name IN ('home', 'siteurl', 'blogname')",
            )
        )
        check_copy(site.get("home") or site.get("siteurl") or "", copy_of, env)
        _convert(cur, tables, say)
        cur.execute("SET SESSION sql_mode = 'STRICT_ALL_TABLES', foreign_key_checks = 0")
        write.begin()
        with read.cursor() as c:
            # The server waits for the work between two rows of a long read.
            c.execute("SET SESSION net_write_timeout = 3600")
            c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            c.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
        cur.execute("SET SESSION net_write_timeout = 3600")
        known = Known([a for f in policy.files for a in f.allow] + [html.unescape(site.get("blogname") or "")])
        work = Work(read, write, policy, prefix, tables, say)
        say(f"reading the values to replace, from {len(tables)} tables")
        work.collect(known)
        cleaner = Cleaner(policy, known, Faker(secrets.token_hex(16), known.is_real))
        say(f"emptying {sum(t.empty for t in tables)} tables, and rewriting the others")
        work.prepare()
        work.rewrite(cleaner)
        say("searching everything for the real values")
        found = [f"{place}: {kind} ({n} value(s))" for place, kind, n in work.leaks(known)]
        if strict:
            found += [f"{place}: one word of a name ({n} value(s))" for place, n in sorted(cleaner.words.items())]
        if found:
            raise SanitizeError("real values are still there. Nothing was changed.\n  " + "\n  ".join(found))
        write.commit()
        return dict(sorted(cleaner.words.items()))
    except BaseException:
        write.rollback()
        raise
    finally:
        read.close()
        write.close()


def describe(conn, files: Iterable[Rules], prefix: str | None = None) -> Iterator[str]:
    """What each column and key gets, for ``--plan``. Never a value."""
    policy = Policy(files)
    cur = conn.cursor()
    prefix, tables = read_schema(cur, policy, prefix)
    says = {
        "deny": "blanked",
        "secret": "blanked",
        "clear": "blanked",
        "drop": "the row goes",
        "cron": "events without arguments stay",
    }
    for t in tables:
        if t.empty:
            yield f"{t.full}: every row goes"
            continue
        for column in t.clear:
            yield f"{t.full}.{column}: blanked"
        for c in t.text:
            if not (t.keyed and c.name in t.keyed):
                kind = policy.column(t.name, c.name)
                yield f"{t.full}.{c.name}: {says.get(kind, kind)}"
        if t.keyed:
            kinds = {}
            for (key,) in _query(cur, f"SELECT DISTINCT {quote(t.keyed[0])} FROM {quote(t.full)}"):
                name = strip_key(key or "", prefix, t.blog)
                kind = "cron" if t.name == "options" and name == "cron" else policy.column(t.name, name)
                # A key can be made of somebody's address or number.
                shown = re.sub(r"\d{2,}", "#", name) if re.fullmatch(r"[\w.: -]{1,80}", name) else "(not shown)"
                kinds[shown] = says.get(kind, kind)
            for name, kind in sorted(kinds.items()):
                yield f"{t.full} {name}: {kind}"
    for t in tables:
        if t.name == "posts" and t.blog:
            for (kind,) in _query(cur, f"SELECT DISTINCT post_type FROM {quote(t.full)} ORDER BY 1"):
                what = "the rows go" if kind in GONE_POSTS else "text blanked"
                yield f"{t.full} of type {kind}: {'published text stays' if policy.is_content(kind) else what}"


def connector(environ) -> Callable[[], Any]:
    """Connections to the site's database, named as WordPress names it (DB_*)."""
    try:
        import pymysql
    except ImportError:
        raise SanitizeError(
            'this needs PyMySQL: install "wordpress-nix-tools[sanitize]", or use the Nix package'
        ) from None
    if not environ.get("DB_NAME"):
        raise SanitizeError("no database: set DB_NAME, DB_USER, DB_PASSWORD and DB_HOST (the dev shell does)")
    host, _, rest = (environ.get("DB_HOST") or "localhost").partition(":")
    where: dict[str, Any] = {"host": host}
    if rest.startswith("/"):
        where = {"unix_socket": rest}
    elif rest:
        where["port"] = int(rest)
    return lambda: pymysql.connect(
        user=environ.get("DB_USER") or "",
        password=environ.get("DB_PASSWORD") or "",
        database=environ["DB_NAME"],
        charset="utf8mb4",
        **where,
    )


def load_rules(paths: Iterable[str]) -> list[Rules]:
    """wordpress-nix's rules, the site's, then any that were named."""
    files = [Rules.parse(BUILTIN_RULES.read_text(), "wordpress-nix")]
    named = [Path(p) for p in paths]
    for path in [*([Path(SITE_RULES)] if Path(SITE_RULES).is_file() else []), *named]:
        try:
            files.append(Rules.parse(path.read_text(), str(path)))
        except OSError as e:
            raise SanitizeError(f"{path}: {e.strerror}") from None
    return files


def cmd(args) -> int:
    try:
        connect = connector(os.environ)
        files = load_rules(args.rules or ())
        try:
            conn = connect()
        except Exception as e:
            code = e.args[0] if e.args else type(e).__name__
            print(f"db sanitize: cannot connect to the database (error {code})", file=sys.stderr)
            return 3
        if args.plan:
            for line in describe(conn, files, args.prefix):
                print(line)
            return 0
        conn.close()
        words = sanitize(
            connect,
            files,
            prefix=args.prefix,
            copy_of=args.copy_of,
            env=os.environ.get("WP_ENV") or os.environ.get("WP_ENVIRONMENT_TYPE") or "",
            strict=args.strict,
            say=lambda m: print(f"  {m}", flush=True),
        )
    except SanitizeError as e:
        print(f"db sanitize: {e}", file=sys.stderr)
        return 1
    if words:
        print("\nWhat was kept has a word in it that is also in somebody's name. Look at these:")
        for place, n in words.items():
            print(f"  {place} ({n})")
    print("\nSanitized. Nobody can sign in with their old password: `wp-admin-user` makes an administrator.")
    print("Hand on a new dump of this database, and nothing else: the older dumps, the uploads and")
    print("MariaDB's own files still hold real data.")
    return 0
