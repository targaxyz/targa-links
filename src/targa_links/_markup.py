"""Links in Markdown and HTML, where the words shown and the link they lead to
are written side by side: ``[words](url)`` and ``<a href="url">words</a>``.

A port of ``markup.rs`` from the Rust crate targa-links. It reads the UTF-8
bytes as the Rust crate does, so the limits below are the same, and looks
ahead a bounded distance from each place a link may start.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from dataclasses import dataclass

# Longest link target, title and HTML tag read, in bytes.
TARGET = 2048
TITLE = 512
# Longest run of words between <a> and </a> read, in bytes.
WORDS = 4096


@dataclass
class Marked:
    """A link with its own words. ``start`` and ``end`` are UTF-8 byte offsets."""

    start: int
    end: int
    label: str | None
    target: str


def _dec(b: bytes) -> str:
    return b.decode("utf-8", "surrogatepass")


# One byte from a fixed set: a character class, which cannot backtrack.
_BLANK = re.compile(rb"[ \t\n\r]")


def _first(b: bytes, marks: bytes, start: int, limit: int) -> int | None:
    """The first place in ``b[start:limit]`` holding one of ``marks``."""
    best = None
    for m in marks:
        i = b.find(bytes([m]), start, limit)
        if i >= 0 and (best is None or i < best):
            best = i
    return best


def _skip_blank(b: bytes, at: int) -> int:
    limit = at + 16
    while at < limit and at < len(b) and b[at] in (0x20, 0x09):
        at += 1
    return at


def _closers(b: bytes) -> list[int]:
    """For each place ``i``, the first ``")"`` after it that closes more
    brackets than were opened from ``i`` on (``len(b)`` when there is none).

    Computed once per text with a stack, so finding where each Markdown
    target ends does not reread the brackets inside it.
    """
    n = len(b)
    balance = [0] * (n + 1)
    depth = 0
    for i, c in enumerate(b):
        if c == 0x28:
            depth += 1
        elif c == 0x29:
            depth -= 1
        balance[i + 1] = depth
    closer = [n] * (n + 1)
    stack: list[int] = []
    for i in range(n + 1):
        while stack and balance[i] < balance[stack[-1]]:
            # The first drop below the depth at stack[-1] is a ")" at i - 1.
            closer[stack.pop()] = i - 1
        stack.append(i)
    return closer


def _markdown_target(b: bytes, at: int, closer: list[int]) -> tuple[int, int, int] | None:
    start = _skip_blank(b, at)
    limit = min(start + TARGET, len(b))
    if start < len(b) and b[start] == 0x3C:  # "<"
        close = _first(b, b">\n", start + 1, limit)
        if close is None:
            return None
        frm, to, nxt = start + 1, close, close + 1
    else:
        # Up to whitespace or the ")" that closes the link; "(" and ")"
        # inside the target pair up.
        m = _BLANK.search(b, start, limit)
        end = min(m.start() if m else limit, closer[start], limit)
        frm, to, nxt = start, end, end
    nxt = _skip_blank(b, nxt)
    if nxt < len(b) and b[nxt] in (0x22, 0x27):
        quote = b[nxt]
        limit = min(nxt + 1 + TITLE, len(b))
        close = _first(b, bytes([quote]) + b"\n", nxt + 1, limit)
        if close is None:
            return None
        nxt = _skip_blank(b, close + 1)
    if nxt < len(b) and b[nxt] == 0x29 and to > frm:
        return frm, to, nxt + 1
    return None


def markdown(b: bytes) -> list[Marked]:
    """``[words](target)`` and ``![words](target)``, in order."""
    out: list[Marked] = []
    closer = _closers(b) if b.find(b"](") >= 0 else []
    open_at: int | None = None
    at = 0
    n = len(b)
    while at < n:
        c = b[at]
        if c == 0x5C:  # "\\"
            at += 1
        elif c == 0x5B:  # "["
            open_at = at
        elif c == 0x5D:  # "]"
            start, open_at = open_at, None
            if start is not None and at + 1 < n and b[at + 1] == 0x28:
                got = _markdown_target(b, at + 2, closer)
                if got is not None:
                    frm, to, end = got
                    image = start > 0 and b[start - 1] == 0x21
                    out.append(Marked(start - int(image), end, _dec(b[start + 1 : at]), _dec(b[frm:to])))
                    at = end
                    continue
        at += 1
    return out


_NAMED = {"amp": 0x26, "lt": 0x3C, "gt": 0x3E, "quot": 0x22, "apos": 0x27, "nbsp": 0xA0, "period": 0x2E, "sol": 0x2F, "colon": 0x3A}


def _parse_u32(s: str, base: int) -> int | None:
    digits = s[1:] if s.startswith("+") else s
    allowed = "0123456789abcdefABCDEF" if base == 16 else "0123456789"
    if not digits or any(c not in allowed for c in digits):
        return None
    value = int(digits, base)
    return value if value <= 0xFFFFFFFF else None


def unescape(text: str) -> str:
    """``text`` with the character references HTML allows read out."""
    out: list[str] = []
    rest = text
    while True:
        amp = rest.find("&")
        if amp < 0:
            break
        out.append(rest[:amp])
        rest = rest[amp:]
        head = rest[:12].encode("utf-8", "surrogatepass")[:12]
        semi = head.find(b";")
        decoded = None
        if semi >= 0:
            name = _dec(head[1:semi])
            if name.startswith("#"):
                number = name[1:]
                if number[:1] in ("x", "X"):
                    code = _parse_u32(number[1:], 16)
                else:
                    code = _parse_u32(number, 10)
            else:
                code = _NAMED.get(name)
            if code is not None and code <= 0x10FFFF and not 0xD800 <= code <= 0xDFFF:
                decoded = (chr(code), len(_dec(head[: semi + 1])))
        if decoded is not None:
            out.append(decoded[0])
            rest = rest[decoded[1] :]
        else:
            out.append("&")
            rest = rest[1:]
    out.append(rest)
    return "".join(out)


def _trim(s: str) -> str:
    """Rust's ``str::trim``: Unicode White_Space at both ends."""
    i, j = 0, len(s)
    while i < j and s[i].isspace() and s[i] not in "\x1c\x1d\x1e\x1f":
        i += 1
    while j > i and s[j - 1].isspace() and s[j - 1] not in "\x1c\x1d\x1e\x1f":
        j -= 1
    return s[i:j]


def _is_ws(c: int) -> bool:
    return c in (0x20, 0x09, 0x0A, 0x0C, 0x0D)


def _href(a: bytes) -> bytes | None:
    n = len(a)

    def blank(c: int) -> bool:
        return _is_ws(c) or c == 0x2F

    at = 0
    while at < n:
        while at < n and blank(a[at]):
            at += 1
        name_start = at
        while at < n and not blank(a[at]) and a[at] != 0x3D:
            at += 1
        name = a[name_start:at]
        while at < n and _is_ws(a[at]):
            at += 1
        if at >= n or a[at] != 0x3D:
            if at == name_start:
                at += 1
            continue
        at += 1
        while at < n and _is_ws(a[at]):
            at += 1
        if at < n and a[at] in (0x22, 0x27):
            close = a.find(bytes([a[at]]), at + 1)
            frm, to = at + 1, (n if close < 0 else close)
        else:
            to = at
            while to < n and not _is_ws(a[to]):
                to += 1
            frm = at
        at = to + 1
        if name.lower() == b"href":
            return a[frm:to]
    return None


def _tag_end(b: bytes, at: int) -> int | None:
    limit = min(at + TARGET, len(b))
    quote = None
    for i in range(at, limit):
        c = b[i]
        if quote is None:
            if c == 0x3E:
                return i
            if c in (0x22, 0x27):
                quote = c
        elif quote == c:
            quote = None
    return None


def _words(html: str) -> str:
    out: list[str] = []
    in_tag = False
    for c in html:
        if c == "<":
            in_tag = True
        elif c == ">" and in_tag:
            in_tag = False
        elif not in_tag:
            out.append(c)
    return unescape("".join(out))


def _is_at(b: bytes, at: int, word: bytes) -> bool:
    return b[at : at + len(word)].lower() == word


def html(b: bytes) -> list[Marked]:
    """``<a href="target">words</a>``, in order."""
    n = len(b)
    closes: list[int] = []
    i = b.find(b"<")
    while i >= 0:
        if _is_at(b, i, b"</a"):
            closes.append(i)
        i = b.find(b"<", i + 1)
    out: list[Marked] = []
    gt = 0
    at = 0
    while at < n:
        opens = b[at] == 0x3C and _is_at(b, at, b"<a") and at + 2 < n and _is_ws(b[at + 2])
        if not opens:
            nxt = b.find(b"<", at + 1)
            at = n if nxt < 0 else nxt
            continue
        gt = max(gt, at)
        while gt < n and b[gt] != 0x3E:
            gt += 1
        end = _tag_end(b, at) if gt < at + TARGET else None
        if end is None:
            at += 1
            continue
        tag_close = end
        value = _href(b[at + 2 : tag_close])
        target = unescape(_trim(_dec(value))) if value is not None else None
        if not target:
            at = tag_close + 1
            continue
        k = bisect_right(closes, tag_close)
        close = closes[k] if k < len(closes) else None
        if close is not None and close - tag_close <= WORDS:
            after = None
            for j in range(close + 3, min(close + 19, n)):
                if b[j] == 0x3E:
                    after = j
                    break
            label: str | None = _words(_dec(b[tag_close + 1 : close]))
            end = close + 3 if after is None else after + 1
        else:
            label, end = None, tag_close + 1
        out.append(Marked(at, end, label, target))
        at = end
    return out
