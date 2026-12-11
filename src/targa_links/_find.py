"""Finding links in plain text, with their positions, for any platform.

A port of ``find.rs`` from the Rust crate targa-links. One pass over the
text. Invisible characters are set aside and compatibility characters
(fullwidth letters, ideographic full stops) are folded first, each visible
character keeping its place in the original text. At every place a link may
start, a scheme or a host is read ahead; a failed read skips what it
consumed or looked at a bounded distance, so the work grows in step with the
length of the text. Positions are code points.
"""

from __future__ import annotations

import unicodedata
from bisect import bisect_left
from dataclasses import dataclass

from targa_finding import Confidence

from . import _parse as P
from ._apps import Rules, is_tld

SCHEME = 1
DEFANGED = 1 << 1
SPACED = 1 << 2
DOT_WORD = 1 << 3
DOT_LOOKALIKE = 1 << 4
FULLWIDTH = 1 << 5
INVISIBLE = 1 << 6
UNCOMMON_TLD = 1 << 7
PRODUCT_NAME = 1 << 8
MISSING_SPACE = 1 << 9
CODE_NAME = 1 << 10
DISGUISES = DEFANGED | SPACED | DOT_WORD | DOT_LOOKALIKE | FULLWIDTH | INVISIBLE


@dataclass
class Hit:
    url: str
    start: int
    end: int
    confidence: Confidence
    flags: int


LOOKALIKE_DOTS = (",", "·", "‧", "•", "∙")
DOT_WORDS = ("dot", "точка", "punto", "ponto", "punkt", "点")
BARE_DOT_WORDS = 2
_CLOSING = {"[": "]", "(": ")", "{": "}", "<": ">"}
GAP = 3
LOOSE = 5
FOLDED = 1
AFTER_INVISIBLE = 2
_URL_MARKS = frozenset("./:-_@?=&#%+[](){}")


def fold(c: str) -> str | None:
    """The plain form of a compatibility character that can stand in a host."""
    if c in ("。", "．", "｡"):
        return "."
    folded = unicodedata.normalize("NFKC", c)
    if len(folded) != 1:
        return None
    first = folded
    plain = first in P._ASCII_ALNUM or first in _URL_MARKS
    return first if first != c and plain else None


def is_wide(c: str) -> bool:
    o = ord(c)
    return (
        0x0E00 <= o <= 0x0E7F
        or 0x2E80 <= o <= 0x9FFF
        or 0xAC00 <= o <= 0xD7AF
        or 0xF900 <= o <= 0xFAFF
        or 0x20000 <= o <= 0x3FFFF
    )


def _stops(c: str) -> bool:
    o = ord(c)
    return is_wide(c) or 0x3000 <= o <= 0x303F or 0xFF00 <= o <= 0xFFEF


def link_run(text: str, start: int) -> int:
    end = P.url_run(text, start)
    for i in range(start, end):
        if _stops(text[i]):
            return i
    return end


def tidy(url: str) -> str:
    """``url`` without closing punctuation, a Markdown "](", and a closing "`" or "*"."""
    cut = url.find("](")
    if cut >= 0:
        url = url[:cut]
    while True:
        shorter = P.trim(url).rstrip("`*")
        if len(shorter) == len(url):
            return url
        url = shorter


# Separator kinds
DOT, DEFANG, SPACED_SEP, WORD, LOOKALIKE = range(5)


@dataclass
class Sep:
    kind: int
    spaced: bool
    folded: bool

    def weak(self) -> bool:
        return self.kind in (SPACED_SEP, WORD, LOOKALIKE)


@dataclass
class Host:
    labels: list[tuple[int, int]]
    seps: list[Sep]
    name: str
    ends: list[int]

    def upto(self, k: int) -> str:
        return self.name[: self.ends[k]]

    def label(self, k: int) -> str:
        start = 0 if k == 0 else self.ends[k - 1] + 1
        return self.name[start : self.ends[k]]

    def first_group(self) -> int:
        for i, sep in enumerate(self.seps):
            if sep.weak():
                return i
        return len(self.seps)


@dataclass
class Scheme:
    name: str
    web: bool
    opaque: bool
    after: int
    flags: int


def _lower_eq(c: str, w: str) -> bool:
    return c == w or c.lower() == w


class Scanner:
    def __init__(self, text: str, rules: Rules) -> None:
        self.text = text
        self.rules = rules
        cs: list[str] = []
        pos: list[int] = []
        flags: list[int] = []
        hidden = False
        for i, c in enumerate(text):
            if P.is_invisible(c) or P.is_ignored(c):
                hidden = True
                continue
            f = 0
            if c >= "\x80":
                plain = fold(c)
                if plain is not None:
                    c, f = plain, FOLDED
            if hidden:
                f |= AFTER_INVISIBLE
                hidden = False
            cs.append(c)
            pos.append(i)
            flags.append(f)
        self.cs = cs
        self.pos = pos
        self.flags = flags
        self.n = len(cs)

    # Each visible character is one code point: it ends one after it starts.
    def end_of(self, i: int) -> int:
        return self.pos[i] + 1

    def c(self, at: int) -> str | None:
        return self.cs[at] if 0 <= at < self.n else None

    def index_at(self, pos: int) -> int:
        return bisect_left(self.pos, pos)

    def end_byte(self, at: int) -> int:
        return self.pos[at - 1] + 1 if 0 < at <= self.n else 0

    def glued(self, at: int) -> bool:
        if at == 0:
            return False
        prev = self.cs[at - 1]
        here = self.cs[at]
        if prev == ".":
            return self.flags[at - 1] & FOLDED == 0
        if prev in "@/-\\$":
            return True
        if prev in "_'’":
            return at >= 2 and P.is_alnum(self.cs[at - 2])
        return P.is_alnum(prev) and is_wide(prev) == is_wide(here)

    def skip_space(self, at: int, most: int) -> int:
        limit = at + most
        while at < limit and at < self.n and P.is_space(self.cs[at]):
            at += 1
        return at

    def dot_word(self, at: int, words: int) -> int | None:
        for word in DOT_WORDS[:words]:
            end = at
            ok = True
            for w in word:
                c = self.c(end)
                if c is None or not _lower_eq(c, w):
                    ok = False
                    break
                end += 1
            if ok:
                return end
        return None

    def label(self, at: int) -> int | None:
        first = self.c(at)
        if first is None or not P.is_alnum(first):
            return None
        wide = is_wide(first)
        end = at + 1
        while end - at < 63 and end < self.n:
            c = self.cs[end]
            if (P.is_alnum(c) and is_wide(c) == wide) or c == "-":
                end += 1
            else:
                break
        return end

    def bracket_dot(self, at: int) -> int | None:
        c = self.c(at)
        if c is None or c not in _CLOSING:
            return None
        close = _CLOSING[c]
        inner = self.skip_space(at + 1, 2)
        if self.c(inner) == ".":
            after = inner + 1
        else:
            got = self.dot_word(inner, len(DOT_WORDS))
            if got is None:
                return None
            after = got
        end = self.skip_space(after, 2)
        return end + 1 if self.c(end) == close else None

    def tight_sep(self, at: int) -> tuple[int, Sep] | None:
        if at >= self.n:
            return None
        if self.cs[at] == ".":
            return at + 1, Sep(DOT, False, self.flags[at] & FOLDED != 0)
        end = self.bracket_dot(at)
        return (end, Sep(DEFANG, False, False)) if end is not None else None

    def loose_sep(self, at: int) -> tuple[int, Sep] | None:
        start = self.skip_space(at, GAP)
        before = start > at
        if start >= self.n:
            return None
        ch = self.cs[start]
        folded = self.flags[start] & FOLDED != 0
        if ch == ".":
            nxt = self.skip_space(start + 1, GAP)
            return (nxt, Sep(SPACED_SEP, True, folded)) if before or nxt > start + 1 else None
        if ch in "[({<":
            end = self.bracket_dot(start)
            if end is None:
                return None
            return self.skip_space(end, GAP), Sep(DEFANG, True, folded)
        if ch in LOOKALIKE_DOTS:
            nxt = self.skip_space(start + 1, GAP)
            return nxt, Sep(LOOKALIKE, before or nxt > start + 1, folded)
        if before:
            end = self.dot_word(start, BARE_DOT_WORDS)
            if end is None:
                return None
            nxt = self.skip_space(end, GAP)
            return (nxt, Sep(WORD, True, folded)) if nxt > end else None
        return None

    def read_host(self, at: int) -> Host | None:
        first = self.label(at)
        if first is None:
            return None
        labels = [(at, first)]
        seps: list[Sep] = []
        loose = 0
        while True:
            end = labels[-1][1]
            found = None
            got = self.tight_sep(end)
            if got is not None:
                lab = self.label(got[0])
                if lab is not None:
                    found = (got[0], lab, got[1])
            if found is None and loose < LOOSE:
                got = self.loose_sep(end)
                if got is not None:
                    lab = self.label(got[0])
                    if lab is not None:
                        found = (got[0], lab, got[1])
            if found is None:
                parts: list[str] = []
                ends: list[int] = []
                length = 0
                for i, (s, e) in enumerate(labels):
                    piece = "".join(c.lower() for c in self.cs[s:e])
                    if i > 0:
                        parts.append(".")
                        length += 1
                    parts.append(piece)
                    length += len(piece)
                    ends.append(length)
                return Host(labels, seps, "".join(parts), ends)
            start, label_end, sep = found
            if sep.spaced or sep.weak():
                loose += 1
            labels.append((start, label_end))
            seps.append(sep)

    def ends_well(self, host: Host, k: int) -> bool:
        return self.is_ip(host, k) or is_tld(host.label(k))

    def is_ip(self, host: Host, k: int) -> bool:
        if k != 3 or not all(sep.kind == DOT for sep in host.seps[:3]):
            return False
        for i in range(4):
            t = host.label(i)
            if not (len(t) <= 3 and P.is_digits(t) and int(t) < 256):
                return False
        return True

    def loose_path(self, at: int) -> tuple[str, int] | None:
        slash = self.skip_space(at, GAP)
        if self.c(slash) != "/":
            return None
        first = self.skip_space(slash + 1, GAP)
        if slash == at and first == slash + 1:
            return None

        def name(start: int) -> int | None:
            lead = 1 if self.c(start) in ("+", "~") else 0
            i = min(start + lead, self.n)
            length = 0
            while length < 64 and i + length < self.n:
                c = self.cs[i + length]
                if c in P._ASCII_ALNUM or c in "_-":
                    length += 1
                else:
                    break
            end = start + lead + length
            nxt = self.c(end + 1)
            host = self.c(end) == "." and nxt is not None and P.is_alnum(nxt)
            return end if length > 0 and not host and self.c(end) != "@" else None

        end = name(first)
        if end is None:
            return None
        path = "".join(self.cs[first:end])
        for _ in range(3):
            slash = self.skip_space(end, GAP)
            nxt = self.skip_space(slash + 1, GAP)
            next_end = name(nxt) if self.c(slash) == "/" else None
            if next_end is None:
                break
            path += "/" + "".join(self.cs[nxt:next_end])
            end = next_end
        return path, end

    def tail(self, at: int) -> tuple[str, int]:
        host_end = self.end_byte(at)
        nxt = at
        if self.c(nxt) == ":":
            digits = 0
            while digits < 5 and nxt + 1 + digits < self.n and self.cs[nxt + 1 + digits] in P._ASCII_DIGIT:
                digits += 1
            if digits:
                nxt += 1 + digits
        if nxt < self.n and self.cs[nxt] in "/?#":
            run = P.url_run if self.flags[nxt] & FOLDED else link_run
            nxt = self.index_at(run(self.text, self.pos[nxt]))
        if nxt == at:
            return "", host_end
        start = self.pos[at]
        raw = tidy(self.text[start : self.end_byte(nxt)])
        end = self.index_at(start + len(raw))
        if any(self.flags[i] & FOLDED and self.cs[i] in "/:?#" for i in range(at, end)):
            return "".join(self.cs[at:end]), start + len(raw)
        return raw, start + len(raw)

    def judge(self, host: Host, k: int, scheme: Scheme | None) -> Hit | None:
        labels = host.labels[: k + 1]
        seps = host.seps[:k]
        first, last = labels[0], labels[k]
        ip = self.is_ip(host, k)
        tld = host.label(k)
        if not ip and not is_tld(tld):
            return None
        nxt = self.c(last[1])
        if nxt is not None:
            same_script = is_wide(nxt) == is_wide(self.cs[last[0]])
            after = self.c(last[1] + 1)
            closes = nxt == "_" and not (after is not None and P.is_word(after))
            if nxt == "@" or (P.is_word(nxt) and same_script and not closes):
                return None
        weak_at = next((i for i, sep in enumerate(seps) if sep.weak()), None)
        if weak_at is not None and any(not sep.weak() for sep in seps[weak_at:]):
            return None
        if not tld.isascii() and any(sep.folded for sep in seps):
            return None
        name = host.upto(k)
        before_tld_end = labels[k - 1][1] if k >= 1 else labels[0][1]
        letters = any(P.is_alphabetic(c) for c in self.cs[first[0] : before_tld_end])
        if not ip and (k == 0 or not letters):
            return None

        flags = 0
        for sep in seps:
            flags |= {DOT: 0, DEFANG: DEFANGED, SPACED_SEP: SPACED, WORD: DOT_WORD, LOOKALIKE: DOT_LOOKALIKE}[sep.kind]
            if sep.spaced and sep.kind != WORD:
                flags |= SPACED
        for i in range(first[0], last[1]):
            if self.flags[i] & FOLDED:
                flags |= FULLWIDTH
            if i > first[0] and self.flags[i] & AFTER_INVISIBLE:
                flags |= INVISIBLE

        rules = self.rules
        known = rules.known_host(name)
        loose = self.loose_path(last[1]) if known or scheme is not None else None
        if loose is not None:
            flags |= SPACED
            tail, end = "/" + loose[0], self.end_byte(loose[1])
        else:
            tail, end = self.tail(last[1])

        def after_mark(mark: str) -> bool:
            i = tail.find(mark)
            return i >= 0 and i + 1 < len(tail)

        path = after_mark("/")
        www = k >= 2 and host.label(0) == "www"
        weak = sum(1 for sep in seps if sep.weak())
        second_level = k >= 2 and len(tld) == 2 and host.label(k - 1) in ("com", "co", "net", "org", "gov", "edu", "ac")
        common = tld in rules.common_tlds or second_level
        made_up = False
        if tld not in rules.word_tlds:
            fr, to = labels[k - 1] if k >= 1 else labels[0]
            seg = self.cs[fr:to]
            made_up = any(P.is_alphabetic(c) for c in seg) and any(c in P._ASCII_DIGIT or c == "-" for c in seg)
        raw_tld = self.cs[last[0] : last[1]]
        capital = P.is_upper(raw_tld[0]) and any(P.is_lower(c) for c in raw_tld[1:])
        constant = (
            len(raw_tld) > 1
            and all(P.is_upper(c) for c in raw_tld)
            and any(P.is_lower(c) for c in self.cs[first[0] : before_tld_end])
        )
        after_tld = self.c(last[1] + 1)
        runs_on = (
            self.c(last[1]) == "."
            and after_tld is not None
            and not (P.is_space(after_tld) or after_tld in ")]}>\"'»”’")
        )

        if scheme is not None:
            confidence = Confidence.HIGH
        elif ip:
            port = tail.startswith(":")
            slash = tail.find("/")
            named = slash >= 0 and any(P.is_alphabetic(c) for c in tail[slash + 1 :])
            if weak > 0 or not (port or named):
                return None
            confidence = Confidence.MEDIUM
        elif flags & DOT_LOOKALIKE:
            only = all(sep.kind == LOOKALIKE for sep in seps)
            if not (only and path and name in rules.known):
                return None
            confidence = Confidence.HIGH
        elif weak > 0:
            stopped = False
            for i, sep in enumerate(seps):
                word = host.label(i)
                if sep.kind == WORD and (word in rules.dot_word_stoplist or len(word) == 1):
                    stopped = True
                    break
            if known and path:
                confidence = Confidence.HIGH
            elif www or (path and common) or (weak >= 2 and common and not stopped):
                confidence = Confidence.MEDIUM
            elif path:
                confidence = Confidence.LOW
            elif capital or stopped or weak > 1:
                return None
            elif flags & DOT_WORD and (tld == "com" or (made_up and common)):
                confidence = Confidence.MEDIUM
            elif tld in ("com", "net", "org") or (flags & DOT_WORD and common):
                confidence = Confidence.LOW
            else:
                return None
        elif flags & DEFANGED and any(sep.spaced for sep in seps) and not (common or path or known or www):
            return None
        elif flags & DEFANGED or (known and (path or tld not in rules.code_tlds)):
            confidence = Confidence.HIGH
        elif www:
            confidence = Confidence.MEDIUM
        elif path:
            if tld in rules.code_tlds:
                flags |= UNCOMMON_TLD
                confidence = Confidence.LOW
            else:
                confidence = Confidence.MEDIUM
        else:
            initials = k >= 2 and all(e - s == 1 for s, e in labels[:k])
            if capital or constant or runs_on or initials or tld in rules.code_tlds:
                return None
            receiver = host.label(0)
            if name in rules.product_names:
                flags |= PRODUCT_NAME
                confidence = Confidence.LOW
            elif receiver in rules.code_names or (
                k == 1 and P.utf8_len(receiver) == 1 and not any(P.is_numeric(c) for c in receiver)
            ):
                flags |= CODE_NAME
                confidence = Confidence.LOW
            elif k == 1 and receiver in rules.sentence_words:
                flags |= MISSING_SPACE
                confidence = Confidence.LOW
            elif common or made_up or after_mark("?"):
                confidence = Confidence.MEDIUM
            else:
                flags |= UNCOMMON_TLD
                confidence = Confidence.LOW

        if scheme is not None:
            scheme_name, start = scheme.name, 0
        else:
            scheme_name, start = "https", self.pos[first[0]]
        return Hit(
            f"{scheme_name}://{name}{tail}",
            start,
            end,
            confidence,
            flags | ((scheme.flags | SCHEME) if scheme is not None else 0),
        )

    def judge_loose(self, host: Host, scheme: Scheme | None) -> Hit | None:
        first = host.first_group()
        last = len(host.labels) - 1
        for k in range(last, first, -1):
            if k == last or host.seps[k].weak():
                hit = self.judge(host, k, scheme)
                if hit is not None:
                    return hit
        return None

    def scheme_at(self, at: int) -> Scheme | None:
        length = 0
        while length < 24 and at + length < self.n:
            c = self.cs[at + length]
            if c in P._ASCII_ALNUM or c in "-+":
                length += 1
            else:
                break
        word = "".join(self.cs[at : at + length]).lower()
        flags = FULLWIDTH if any(self.flags[i] & FOLDED for i in range(at, at + length)) else 0
        rules = self.rules
        if word in ("http", "https"):
            name, web = word, True
        elif word in ("hxxp", "hxxps"):
            flags |= DEFANGED
            name, web = ("http" if length == 4 else "https"), True
        elif word in ("tg", "ton"):
            name, web = word, False
        elif word in rules.schemes or word in rules.opaque:
            name, web = word, False
        else:
            return None
        end = at + length

        def is_(start: int, marks: str) -> bool:
            return all(self.c(start + i) == m for i, m in enumerate(marks))

        slashed = web or name in ("tg", "ton") or name in rules.schemes
        if slashed:
            if is_(end, "://"):
                return Scheme(name, web, False, end + 3, flags)
            for marks in ("[:]//", "[://]", "(:)//", "[:]\\\\"):
                if is_(end, marks):
                    return Scheme(name, web, False, end + len(marks), flags | DEFANGED)
            colon = self.skip_space(end, GAP)
            if self.c(colon) == ":":
                first = self.skip_space(colon + 1, GAP)
                second = self.skip_space(first + 1, 2)
                after = self.skip_space(second + 1, GAP)
                spaces = after - end - 3
                if self.c(first) == "/" and self.c(second) == "/" and spaces > 0:
                    return Scheme(name, web, False, after, flags | SPACED)
        opaque = name == "tg" or name in rules.opaque
        nxt = self.c(end + 1)
        letter = nxt is not None and nxt in P._ASCII_ALPHA
        if opaque and self.c(end) == ":" and letter:
            return Scheme(name, web, True, end + 1, flags)
        return None

    @staticmethod
    def authority(raw: str) -> tuple[str, int]:
        out: list[str] = []
        flags = 0
        i = 0
        n = len(raw)
        while i < n:
            c = raw[i]
            close = _CLOSING.get(c)
            if close is not None:
                matched = None
                for word in (".", "。", "．", *DOT_WORDS):
                    length = len(word)
                    found = raw[i + 1 : i + 1 + length]
                    if (
                        len(found) == length
                        and all(f.lower() == w for f, w in zip(found, word))
                        and i + 1 + length < n
                        and raw[i + 1 + length] == close
                    ):
                        matched = length
                        break
                if matched is not None:
                    out.append(".")
                    flags |= DEFANGED
                    i += matched + 2
                    continue
            i += 1
            if P.is_invisible(c) or P.is_ignored(c):
                flags |= INVISIBLE
                continue
            plain = fold(c) if c >= "\x80" else None
            if plain is not None:
                out.append(plain)
                flags |= FULLWIDTH
            else:
                out.append(c)
        s = "".join(out)
        if "@" not in s:
            s = s.lower()
        return s, flags

    def after_scheme(self, at: int, scheme: Scheme) -> Hit | None:
        start = self.pos[at]
        if scheme.after >= self.n:
            return None
        start_rest = self.pos[scheme.after]
        if scheme.web:
            host = self.read_host(scheme.after)
            if host is not None:
                first = host.first_group()
                if not (first >= 1 and self.ends_well(host, first)):
                    found = self.judge_loose(host, scheme)
                    if found is not None:
                        found.start = start
                        return found
        text = self.text
        whole = P.url_run(text, start_rest)
        if scheme.web:
            n = P.find_any(text[start_rest:whole], "/?#")
            host_end = start_rest + n if n >= 0 else whole
        else:
            host_end = start_rest
        folded = self.flags[scheme.after] & FOLDED != 0
        run = whole if folded else min(link_run(text, host_end), whole)
        rest = tidy(text[start_rest:run])
        j = len(rest)
        while j > 0 and (P.is_invisible(rest[j - 1]) or P.is_ignored(rest[j - 1])):
            j -= 1
        rest = rest[:j]
        if not rest:
            return None
        end = start_rest + len(rest)
        flags_all = scheme.flags | SCHEME
        if not scheme.web:
            slashes = "" if scheme.opaque else "//"
            return Hit(f"{scheme.name}:{slashes}{rest}", start, end, Confidence.HIGH, flags_all)
        cut = P.find_any(rest, "/?#")
        if cut < 0:
            cut = len(rest)
        authority, flags = Scanner.authority(rest[:cut])
        return Hit(f"{scheme.name}://{authority}{rest[cut:]}", start, end, Confidence.HIGH, flags | flags_all)

    def bare(self, at: int) -> tuple[str, object]:
        host = self.read_host(at)
        if host is None or len(host.labels) < 2:
            return "none", None
        first = host.first_group()
        loose = self.judge_loose(host, None)
        found: Hit | None
        if loose is not None and loose.confidence == Confidence.HIGH:
            found = loose
        elif first >= 1 and self.ends_well(host, first):
            found = self.judge(host, first, None)
        else:
            found = loose
        if found is not None:
            return "hit", found
        return "skip", host.labels[first][1]

    def link_at(self, at: int) -> tuple[str, object]:
        scheme = self.scheme_at(at)
        if scheme is not None:
            hit = self.after_scheme(at, scheme)
            if hit is not None:
                return "hit", hit
        return self.bare(at)


def scan(text: str, rules: Rules) -> list[Hit]:
    """Every link written in ``text``, in order."""
    sc = Scanner(text, rules)
    out: list[Hit] = []
    at = 0
    while at < sc.n:
        if sc.glued(at):
            at += 1
            continue
        what, value = sc.link_at(at)
        if what == "hit":
            assert isinstance(value, Hit)
            nxt = sc.index_at(value.end)
            out.append(value)
            at = max(nxt, at + 1)
        elif what == "skip":
            assert isinstance(value, int)
            at = max(value, at + 1)
        else:
            at += 1
    return out
