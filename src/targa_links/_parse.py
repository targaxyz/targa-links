"""Character classes, reading one URL, and the plain-text link shapes.

A line-for-line port of the Rust crate targa-links (``chars.rs``,
``parse.rs``, ``scan.rs``), so findings match across Rust, Python and
JavaScript. Every reader here is a hand-written loop that looks at each
character a bounded number of times: no regular expression runs on the
input.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass

# --- character classes -----------------------------------------------------

_ASCII_ALPHA = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz")
_ASCII_DIGIT = frozenset("0123456789")
_ASCII_ALNUM = _ASCII_ALPHA | _ASCII_DIGIT
_ASCII_HEX = _ASCII_DIGIT | frozenset("abcdefABCDEF")
_NAME = _ASCII_ALNUM | {"_"}

# Unicode White_Space plus the four ASCII separators U+001C to U+001F, as
# Python's str.strip() and \s see whitespace.
_SPACE = frozenset(
    "\t\n\x0b\x0c\r\x1c\x1d\x1e\x1f \x85\xa0        "
    "        　"
)


def is_ascii_alpha(c: str) -> bool:
    return c in _ASCII_ALPHA


def is_ascii_digit(c: str) -> bool:
    return c in _ASCII_DIGIT


def is_ascii_alnum(c: str) -> bool:
    return c in _ASCII_ALNUM


def is_alnum(c: str) -> bool:
    """A letter or a number in any script."""
    if c < "\x80":
        return c in _ASCII_ALNUM
    return unicodedata.category(c)[0] in "LN"


def is_word(c: str) -> bool:
    """A letter, a number or "_". Combining marks do not count."""
    return c == "_" or is_alnum(c)


def is_space(c: str) -> bool:
    return c in _SPACE


def is_alphabetic(c: str) -> bool:
    """Rust's ``char::is_alphabetic`` for the characters that can reach it
    here (letters and numbers): letters and letter numbers."""
    return c.isalpha() or unicodedata.category(c) == "Nl"


def is_numeric(c: str) -> bool:
    """Rust's ``char::is_numeric``: general category Nd, Nl or No."""
    return unicodedata.category(c) in ("Nd", "Nl", "No")


def is_upper(c: str) -> bool:
    return c.isupper()


def is_lower(c: str) -> bool:
    return c.islower()


def utf8_len(s: str) -> int:
    return len(s.encode("utf-8", "surrogatepass"))


def starts_with_ci(text: str, word: str) -> bool:
    """Does ``text`` start with the ASCII ``word``, in either case of ASCII letters only?"""
    if len(text) < len(word):
        return False
    for t, w in zip(text, word):
        if t != w and not (t < "\x80" and t.lower() == w.lower()):
            return False
    return True


def eq_ignore_ascii_case(a: str, b: str) -> bool:
    if len(a) != len(b):
        return False
    for x, y in zip(a, b):
        if x != y and not (x < "\x80" and y < "\x80" and x.lower() == y.lower()):
            return False
    return True


def ascii_lower(s: str) -> str:
    return "".join(c.lower() if c in _ASCII_ALPHA else c for c in s)


def is_username(s: str) -> bool:
    """A Telegram username: a letter, then 3 to 31 letters, digits or "_"."""
    return 4 <= len(s) <= 32 and s[0] in _ASCII_ALPHA and all(c in _NAME for c in s)


def is_digits(s: str) -> bool:
    return bool(s) and all(c in _ASCII_DIGIT for c in s)


def is_invisible(c: str) -> bool:
    """Invisible characters dropped before looking for spaced-out links."""
    o = ord(c)
    return o in (0xAD, 0x34F, 0x180E, 0xFEFF) or 0x200B <= o <= 0x200F or 0x2060 <= o <= 0x2064


_IGNORED_RANGES = (
    (0xAD, 0xAD), (0x34F, 0x34F), (0x115F, 0x1160), (0x17B4, 0x17B5), (0x180B, 0x180F),
    (0x200B, 0x200B), (0x2060, 0x2064), (0x206A, 0x206F), (0x3164, 0x3164), (0xFE00, 0xFE0F),
    (0xFEFF, 0xFEFF), (0xFFA0, 0xFFA0), (0x1BCA0, 0x1BCA3), (0x1D173, 0x1D17A), (0xE0100, 0xE01EF),
)  # fmt: skip


def is_ignored(c: str) -> bool:
    """Code points host parsing drops (UTS #46 "ignored" after NFKC, as
    WHATWG URL parsers apply it): soft hyphen, zero width space, word joiner,
    variation selectors, Hangul fillers and the like."""
    o = ord(c)
    for lo, hi in _IGNORED_RANGES:
        if lo <= o <= hi:
            return True
    return False


def find_any(s: str, marks: str, start: int = 0) -> int:
    """Index of the first character of ``s`` at or after ``start`` that is in
    ``marks``, or -1."""
    best = -1
    for m in marks:
        i = s.find(m, start)
        if i >= 0 and (best < 0 or i < best):
            best = i
    return best


# --- reading one URL -------------------------------------------------------

TELEGRAM_HOSTS = ("t.me", "telegram.me", "telegram.dog")

# Paths on t.me that are not usernames; also never taken as <name>.t.me.
RESERVED = frozenset(
    {
        "addemoji", "addlist", "addstickers", "addstyle", "addtheme", "auction", "auth", "boost",
        "call", "confirmphone", "contact", "giftcode", "invoice", "joinchat", "login", "m", "nft",
        "proxy", "setlanguage", "share", "socks", "web", "a", "k", "z", "c", "s", "iv", "bg", "www",
    }
)  # fmt: skip

# Schemes browsers parse as "special" (WHATWG URL).
SPECIAL = frozenset({"http", "https", "ws", "wss", "ftp"})


@dataclass
class Target:
    """What a URL was read as."""

    kind: str
    host: str
    username: str | None = None
    param: str | None = None


@dataclass
class _Parts:
    scheme: str
    authority: str | None
    path: str
    query: str | None


def _parts(url: str) -> _Parts | None:
    """``scheme:[//authority]path[?query]``, the fragment dropped, nothing decoded."""
    if not url or url[0] not in _ASCII_ALPHA:
        return None
    i = 0
    n = len(url)
    while i < n and (url[i] in _ASCII_ALNUM or url[i] in "+.-"):
        i += 1
    if i == n or url[i] != ":":
        return None
    scheme = url[:i]
    rest = url[i + 1 :]
    authority = None
    if rest.startswith("//"):
        after = rest[2:]
        end = find_any(after, "/?#")
        if end < 0:
            end = len(after)
        authority = after[:end]
        rest = after[end:]
    end = find_any(rest, "?#")
    if end < 0:
        end = len(rest)
    path = rest[:end]
    query = None
    if rest[end:].startswith("?"):
        query = rest[end + 1 :].split("#", 1)[0]
    return _Parts(scheme, authority, path, query)


def _clean(url: str) -> str:
    """``url`` as a browser reads it before parsing: no C0 controls or spaces
    at either end, no tab or newline anywhere."""
    i, j = 0, len(url)
    while i < j and url[i] <= " ":
        i += 1
    while j > i and url[j - 1] <= " ":
        j -= 1
    url = url[i:j]
    if "\t" in url or "\n" in url or "\r" in url:
        url = url.replace("\t", "").replace("\n", "").replace("\r", "")
    return url


def _special(url: str) -> str:
    scheme, sep, rest = url.partition(":")
    if not sep:
        scheme, rest = url, ""
    cut = find_any(rest, "?#")
    if cut < 0:
        cut = len(rest)
    head = rest[:cut].replace("\\", "/")
    return f"{scheme}://{head.lstrip('/')}{rest[cut:]}"


def _percent_decode(s: str) -> str:
    """Each run of ``%XX`` in ``s`` decoded as UTF-8, bad bytes becoming U+FFFD."""
    out: list[str] = []
    run = bytearray()
    i = 0
    n = len(s)
    plain_from = 0
    while i < n:
        if s[i] == "%" and i + 2 < n + 0 and s[i + 1] in _ASCII_HEX and s[i + 2] in _ASCII_HEX:
            if not run:
                out.append(s[plain_from:i])
            run.append(int(s[i + 1 : i + 3], 16))
            i += 3
            plain_from = i
        else:
            if run:
                out.append(run.decode("utf-8", "replace"))
                run.clear()
            i += 1
    out.append(run.decode("utf-8", "replace"))
    out.append(s[plain_from:])
    return "".join(out)


_DOT_FOLD = str.maketrans("。．｡", "...")


def host_of(authority: str) -> str:
    """The host of ``authority`` as a browser opens it: no user or port,
    percent-decoded, fullwidth letters and dots folded, ignored code points dropped."""
    host = authority.rsplit("@", 1)[-1]
    no_digits = host.rstrip("0123456789")
    if no_digits.endswith(":"):
        host = no_digits[:-1]
    if "%" in host:
        host = _percent_decode(host)
    if not host.isascii():
        folded = unicodedata.normalize("NFKC", host).translate(_DOT_FOLD)
        host = "".join(c for c in folded if not is_ignored(c))
    return host.lower().rstrip(".")


class _Query:
    """A query string: keys in lower case, the first value of a repeated key wins."""

    def __init__(self, q: str | None) -> None:
        self.pairs: list[tuple[str, str]] = []
        for pair in (q or "").split("&"):
            if pair:
                key, sep, value = pair.partition("=")
                self.pairs.append((key.lower(), value))

    def get(self, key: str) -> str | None:
        for k, v in self.pairs:
            if k == key:
                return v
        return None

    def has(self, key: str) -> bool:
        return self.get(key) is not None

    def filled(self, key: str) -> str | None:
        v = self.get(key)
        return v if v else None


def _telegram_host(host: str) -> tuple[bool, str | None]:
    if host.startswith("www."):
        host = host[4:]
    if host in TELEGRAM_HOSTS:
        return True, None
    for base in TELEGRAM_HOSTS:
        if host.endswith(base):
            sub = host[: -len(base)]
            if sub.endswith("."):
                sub = sub[:-1]
                if is_username(sub) and sub not in RESERVED:
                    return True, sub
    return False, None


def _username_kind(username: str, rest: str | None, q: _Query) -> tuple[str, str | None]:
    if rest is not None:
        if is_digits(rest) or rest == "s":
            return "message", None
        return "mini_app", q.get("startapp")
    if q.has("startapp"):
        return "mini_app", q.get("startapp")
    for key in ("start", "startgroup", "startchannel"):
        if q.has(key):
            return "bot", q.filled(key)
    if q.has("admin") or q.has("ref"):
        return "bot", None
    if username[-3:].lower() == "bot":
        return "bot", None
    return "username", None


def classify(url: str) -> Target:
    """What ``url`` (with a scheme) points to."""
    url = _clean(url)
    first = _parts(url)
    if first is None:
        return Target("web", "")
    scheme = ascii_lower(first.scheme)
    if scheme in SPECIAL:
        p = _parts(_special(url))
        if p is None:
            return Target("web", "")
    else:
        p = first
    host = host_of(p.authority or "")
    path = p.path
    if scheme == "tg" and not (p.authority or "") and path and "/" not in path:
        host = path.lower()
        path = ""
    q = _Query(p.query)
    if scheme == "tg":
        return _classify_tg(host, q)
    if scheme not in ("http", "https", "ton") or not host:
        return Target("web", host)
    is_tg, sub = _telegram_host(host)
    if not is_tg:
        return Target("web", host)
    seg = ([sub] if sub is not None else []) + [s for s in path.split("/") if s]
    host = "t.me"
    if not seg:
        return Target("telegram", host)
    head = seg[0]
    second = seg[1] if len(seg) > 1 else None
    if head.startswith("+"):
        rest = head[1:]
        if is_digits(rest):
            return Target("phone", host, None, rest)
        return Target("invite", host, None, rest or None)
    low = head.lower()
    if low == "joinchat":
        return Target("invite", host, None, second)
    if low == "addlist":
        return Target("folder", host, None, second)
    if low in ("proxy", "socks"):
        return Target("proxy", host)
    if low == "c":
        return Target("message", host)
    if low == "s" and second is not None and is_username(second):
        return Target("username", host, second)
    if low in RESERVED or head.startswith("$") or not is_username(head):
        return Target("telegram", host)
    kind, param = _username_kind(head, second, q)
    return Target(kind, host, head, param)


def _classify_tg(action: str, q: _Query) -> Target:
    host = "tg"
    if action == "resolve":
        phone = q.get("phone")
        if phone is not None:
            return Target("phone", host, None, phone)
        name = q.get("domain")
        if name is None or not is_username(name):
            return Target("telegram", host)
        if q.has("post") or q.has("story"):
            return Target("message", host, name)
        kind, param = _username_kind(name, q.filled("appname"), q)
        return Target(kind, host, name, param)
    if action == "join":
        return Target("invite", host, None, q.filled("invite"))
    if action == "addlist":
        return Target("folder", host, None, q.filled("slug"))
    if action in ("proxy", "socks"):
        return Target("proxy", host)
    if action == "privatepost":
        return Target("message", host)
    if action in ("user", "openmessage"):
        return Target("user", host)
    return Target("telegram", host)


def strip_space(s: str) -> str:
    i, j = 0, len(s)
    while i < j and s[i] in _SPACE:
        i += 1
    while j > i and s[j - 1] in _SPACE:
        j -= 1
    return s[i:j]


def absolute(url: str) -> str:
    """``url`` without surrounding whitespace, with "https://" in front when it has no scheme."""
    url = strip_space(url)
    if _parts(_clean(url)) is not None:
        return url
    return "https://" + url


@dataclass
class Split:
    """A URL in the parts the app rules match on."""

    scheme: str
    web: bool
    authority: str
    host: str
    path: str
    query: str | None
    fragment: str | None


def split(url: str) -> Split | None:
    url = _clean(url)
    p = _parts(url)
    if p is None:
        return None
    scheme = ascii_lower(p.scheme)
    text = _special(url) if scheme in SPECIAL else url
    fragment = None
    if "#" in text:
        text, fragment = text.split("#", 1)
    p = _parts(text)
    if p is None:
        return None
    authority = p.authority or ""
    return Split(scheme, scheme in ("http", "https"), authority, host_of(authority), p.path, p.query, fragment)


# --- plain-text shapes -----------------------------------------------------

_TRAILING = frozenset(".,;:!?'\"»”’>")


def in_url(c: str) -> bool:
    """May a link go on with ``c``? Not through whitespace, "<", ">" or a quote."""
    return not (c in _SPACE or c in '<>"')


def url_run(text: str, start: int) -> int:
    """Where the run of link characters starting at ``start`` ends."""
    n = len(text)
    i = start
    while i < n and in_url(text[i]):
        i += 1
    return i


def _label(text: str, at: int) -> int | None:
    n = len(text)
    if at >= n or not is_alnum(text[at]):
        return None
    i = at + 1
    count = 0
    while i < n:
        c = text[i]
        if count == 62 or not (is_alnum(c) or c == "-"):
            return i
        count += 1
        i += 1
    return n


def _host(text: str, at: int) -> tuple[int, int] | None:
    dotted = 0
    previous = at
    nxt = at
    n = len(text)
    while True:
        end = _label(text, nxt)
        if end is not None and end < n and text[end] == ".":
            dotted += 1
            previous = nxt
            nxt = end + 1
        elif end is not None and dotted >= 1:
            return nxt, end
        elif end is None and dotted >= 2:
            return previous, nxt - 1
        else:
            return None


def _scheme_url(text: str, at: int) -> int | None:
    rest = text[at : at + 9]
    prefix = None
    for p in ("https://", "http://", "tg://", "ton://"):
        if starts_with_ci(rest, p):
            if at + len(p) < len(text) and in_url(text[at + len(p)]):
                prefix = len(p)
            break
    if prefix is None:
        letter = at + 3 < len(text) and text[at + 3] in _ASCII_ALPHA
        if starts_with_ci(rest, "tg:") and letter:
            prefix = 3
        else:
            return None
    return url_run(text, at + prefix)


def _bare_url(text: str, at: int) -> int | None:
    found = _host(text, at)
    if found is None:
        return None
    end = found[1]
    n = len(text)
    if end < n and text[end] == ":":
        digits = 0
        while digits < 5 and end + 1 + digits < n and text[end + 1 + digits] in _ASCII_DIGIT:
            digits += 1
        if digits:
            end += 1 + digits
    if end < n and text[end] in "/?#":
        end = url_run(text, end + 1)
    return end


def _glued(prev: str | None) -> bool:
    return prev is not None and (is_word(prev) or prev in "@./:-")


def trim(url: str) -> str:
    """``url`` without the punctuation that follows a link in a sentence, and
    without closing brackets that were never opened inside it."""
    rnd, sq = url.count("("), url.count("[")
    rnd_closed, sq_closed = url.count(")"), url.count("]")
    end = len(url)
    while end > 0:
        last = url[end - 1]
        if last == ")" and rnd < rnd_closed:
            rnd_closed -= 1
        elif last == "]" and sq < sq_closed:
            sq_closed -= 1
        elif last not in _TRAILING:
            break
        end -= 1
    return url[:end]


def visible_links(text: str, is_tld) -> list[tuple[str, Target]]:  # type: ignore[no-untyped-def]
    """Links written in ``text``, in order: each URL and what it points to."""
    out: list[tuple[str, Target]] = []
    prev: str | None = None
    at = 0
    n = len(text)
    while at < n:
        c = text[at]
        end = None if _glued(prev) else (_scheme_url(text, at) or _bare_url(text, at))
        if end is None:
            prev = c
            at += 1
            continue
        raw = trim(text[at:end])
        prev = text[end - 1] if end > 0 else None
        at = end
        if "://" not in raw and not starts_with_ci(raw, "tg:"):
            h = _host(raw, 0)
            if h is None or not is_tld(raw[h[0] : h[1]].lower()):
                continue
        url = absolute(raw)
        out.append((url, classify(url)))
    return out


def mentions(text: str) -> list[tuple[int, str]]:
    """Usernames written as @mentions in ``text``, in order: where the name
    starts (after the "@") and the name."""
    out: list[tuple[int, str]] = []
    prev: str | None = None
    at = 0
    n = len(text)
    while at < n:
        c = text[at]
        start = at + 1
        free = not (prev is not None and (is_word(prev) or prev in "@/."))
        if c == "@" and free and start < n and text[start] in _ASCII_ALPHA:
            length = 0
            while length < 33 and start + length < n and text[start + length] in _NAME:
                length += 1
            end = start + length
            ends = not (end < n and is_word(text[end]))
            if 4 <= length <= 32 and ends:
                out.append((start, text[start:end]))
                prev = text[end - 1]
                at = end
                continue
        prev = c
        at += 1
    return out
