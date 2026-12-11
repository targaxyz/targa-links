"""Find every link in a Telegram message, including the hidden ones.

Links hide in many places: in the text, behind words (``text_link``
entities), on inline buttons, as @mentions, and broken up with spaces
("t . me/name") so Telegram does not turn them into links. :func:`extract`
finds them all in a Bot API message and says what each one is: an invite, a
bot, a mini app, a username, a website. :func:`add_to_group_link` builds the
link that adds your own bot to a group with the admin rights it needs.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, replace
from functools import lru_cache
from importlib import resources
from typing import Any

from targa_finding import Confidence, Finding, Reason, Span
from targa_finding import Kind as FindingKind

from . import _apps, _find, _markup
from . import _parse as _p
from ._apps import FORMS, AppLink, app_link

__all__ = [
    "AppLink",
    "Confidence",
    "FindOptions",
    "Finding",
    "FindingKind",
    "FORMS",
    "Reason",
    "Span",
    "app_link",
    "app_links",
    "app_links_with",
    "apps",
    "findings",
    "findings_html",
    "findings_markdown",
    "findings_with",
    "is_deceptive",
    "Link",
    "KINDS",
    "SOURCES",
    "ADMIN_RIGHTS",
    "extract",
    "find_links",
    "classify",
    "add_to_group_link",
]

__version__ = "0.2.0"

KINDS = ("invite", "folder", "bot", "mini_app", "username", "user", "message", "phone", "proxy", "telegram", "web")
"""What a link points to. See :func:`classify`."""

SOURCES = ("text", "spaced", "hidden", "mention", "button")
"""Where a link was found. See :class:`Link`."""

ADMIN_RIGHTS = (
    "change_info", "post_messages", "edit_messages", "delete_messages", "restrict_members",
    "invite_users", "pin_messages", "manage_topics", "promote_members", "manage_video_chats",
    "anonymous", "manage_chat", "post_stories", "edit_stories", "delete_stories",
    "manage_direct_messages", "manage_tags",
)  # fmt: skip
"""Admin rights an add-to-group link can ask for, as Telegram names them."""


@dataclass(frozen=True)
class Link:
    """One link found in a message.

    ``url`` is the link as it would be opened ("https://" added when the text
    left it out). ``kind`` is one of :data:`KINDS`, ``source`` one of
    :data:`SOURCES`: "text" (a link shown in the text), "spaced" (a Telegram
    link broken up so it is not clickable, "t . me/name"), "hidden" (behind
    other words), "mention" (an @username or a mention of a user without
    one) or "button" (an inline button). ``username`` and ``param`` are set
    for Telegram links: the account, and the invite hash, folder slug or
    start parameter. ``label`` is the text shown instead of the link, for
    hidden links and buttons. ``deceptive`` is True when that label itself
    reads as a different link, such as words "telegram.org" leading to
    another site.
    """

    url: str
    kind: str
    source: str
    host: str
    username: str | None = None
    param: str | None = None
    label: str | None = None
    deceptive: bool = False


# --- URL parsing ---------------------------------------------------------------

_TELEGRAM_HOSTS = frozenset({"t.me", "telegram.me", "telegram.dog"})

# Paths on t.me that are not usernames; also never taken as <name>.t.me.
_RESERVED = frozenset(
    {
        "addemoji", "addlist", "addstickers", "addstyle", "addtheme", "auction", "auth", "boost",
        "call", "confirmphone", "contact", "giftcode", "invoice", "joinchat", "login", "m", "nft",
        "proxy", "setlanguage", "share", "socks", "web", "a", "k", "z", "c", "s", "iv", "bg", "www",
    }
)  # fmt: skip

_USERNAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{3,31}")
_DIGITS = re.compile(r"[0-9]+")
_PARTS = re.compile(r"^([A-Za-z][A-Za-z0-9+.\-]*):(?://([^/?#]*))?([^?#]*)(?:\?([^#]*))?")

# Schemes browsers parse as "special" (WHATWG URL): "\\" counts as "/", and
# any run of slashes after "scheme:" leads to the host ("https:t.me/x").
_SPECIAL = frozenset({"http", "https", "ws", "wss", "ftp"})
# Label separators that host parsing (UTS #46) reads as ".".
_DOTS = str.maketrans("\u3002\uff0e\uff61", "...")
_PERCENT = re.compile(r"(?:%[0-9A-Fa-f]{2})+")
# Code points host parsing drops (UTS #46 "ignored" after NFKC, as WHATWG URL
# parsers apply it): soft hyphen, zero width space, word joiner, variation
# selectors, Hangul fillers and the like. "t\u00ad.me" opens t.me.
_IGNORED = re.compile(
    "[\u00ad\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b\u2060-\u2064\u206a-\u206f"
    "\u3164\ufe00-\ufe0f\ufeff\uffa0\U0001bca0-\U0001bca3\U0001d173-\U0001d17a\U000e0100-\U000e01ef]"
)
# Browsers remove ASCII tab and newlines anywhere in a URL, and C0 controls
# and spaces at either end, before parsing it.
_TAB_NEWLINE = dict.fromkeys(map(ord, "\t\n\r"))
_C0_SPACE = "".join(map(chr, range(0x21)))


def _ci(word: str) -> str:
    """``word`` matching either case of ASCII letters only (re.IGNORECASE also
    lets [a-z] match "ı", "İ", "ſ" and the Kelvin sign, which the JavaScript port
    does not)."""
    return "".join(f"[{c.upper()}{c.lower()}]" if c.isalpha() else re.escape(c) for c in word)


def _special(url: str) -> str:
    """``url`` as a browser reads it when its scheme is special: backslashes before
    the query are slashes, and "https:t.me" or "https:/t.me" mean "https://t.me"."""
    scheme, _, rest = url.partition(":")
    cut = min((i for i in (rest.find("?"), rest.find("#")) if i >= 0), default=len(rest))
    head = rest[:cut].replace("\\", "/").lstrip("/")
    return f"{scheme}://{head}{rest[cut:]}"


def _host(authority: str) -> str:
    """The host of ``authority`` as a browser opens it: no user or port,
    percent-decoded, fullwidth letters and dots folded (NFKC, UTS #46 dots),
    ignored code points such as a soft hyphen dropped."""
    host = authority.rpartition("@")[2]
    host = re.sub(r":[0-9]*$", "", host)
    if "%" in host:
        host = _PERCENT.sub(lambda m: bytes.fromhex(m.group().replace("%", "")).decode("utf-8", "replace"), host)
    if not host.isascii():
        host = _IGNORED.sub("", unicodedata.normalize("NFKC", host).translate(_DOTS))
    return host.lower().rstrip(".")


def _query(q: str | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for pair in (q or "").split("&"):
        if pair:
            key, _, value = pair.partition("=")
            out.setdefault(key.lower(), value)
    return out


def _clean(url: str) -> str:
    """``url`` as a browser reads it before parsing: no C0 controls or spaces
    at either end, no tab or newline anywhere."""
    return url.strip(_C0_SPACE).translate(_TAB_NEWLINE)


def _parse(url: str) -> tuple[str, str, list[str], dict[str, str]]:
    """(scheme, host, path segments, query) without decoding anything."""
    url = _clean(url)
    m = _PARTS.match(url)
    if not m:
        return "", "", [], {}
    scheme = m.group(1).lower()
    if scheme in _SPECIAL:
        m = _PARTS.match(_special(url))
        if not m:
            return "", "", [], {}
    host = _host(m.group(2) or "")
    path = m.group(3)
    if scheme == "tg" and not m.group(2) and path and "/" not in path:
        host, path = path.lower(), ""  # tg:resolve?domain=...
    segments = [s for s in path.split("/") if s]
    return scheme, host, segments, _query(m.group(4))


def _telegram_host(host: str) -> tuple[bool, str | None]:
    """Is ``host`` Telegram's, and the username of a <username>.t.me host."""
    host = host[4:] if host.startswith("www.") else host
    if host in _TELEGRAM_HOSTS:
        return True, None
    for base in _TELEGRAM_HOSTS:
        if host.endswith("." + base):
            sub = host[: -len(base) - 1]
            if _USERNAME.fullmatch(sub) and sub not in _RESERVED:
                return True, sub
    return False, None


def _username_kind(username: str, rest: list[str], q: dict[str, str]) -> tuple[str, str | None]:
    if rest:
        if _DIGITS.fullmatch(rest[0]) or rest[0] == "s":
            return "message", None
        return "mini_app", q.get("startapp")  # t.me/<bot>/<app>
    if "startapp" in q:
        return "mini_app", q["startapp"]
    for key in ("start", "startgroup", "startchannel"):
        if key in q:
            return "bot", q[key] or None
    if "admin" in q or "ref" in q:
        return "bot", None
    if username.lower().endswith("bot"):
        return "bot", None
    return "username", None


def _classify(url: str) -> tuple[str, str, str | None, str | None]:
    """(kind, host, username, param)."""
    scheme, host, seg, q = _parse(url)
    if scheme == "tg":
        return _classify_tg(host, q)
    if scheme not in ("http", "https", "ton") or not host:
        return "web", host, None, None
    is_tg, sub = _telegram_host(host)
    if not is_tg:
        return "web", host, None, None
    host = "t.me"
    if sub:
        seg = [sub, *seg]
    if not seg:
        return "telegram", host, None, None
    first = seg[0]
    if first.startswith("+"):
        rest = first[1:]
        if _DIGITS.fullmatch(rest):
            return "phone", host, None, rest
        return "invite", host, None, rest or None
    low = first.lower()
    if low == "joinchat":
        return "invite", host, None, seg[1] if len(seg) > 1 else None
    if low == "addlist":
        return "folder", host, None, seg[1] if len(seg) > 1 else None
    if low in ("proxy", "socks"):
        return "proxy", host, None, None
    if low == "c":
        return "message", host, None, None
    if low == "s" and len(seg) > 1 and _USERNAME.fullmatch(seg[1]):
        return "username", host, seg[1], None
    if low in _RESERVED or first.startswith("$") or not _USERNAME.fullmatch(first):
        return "telegram", host, None, None
    kind, param = _username_kind(first, seg[1:], q)
    return kind, host, first, param


def _classify_tg(action: str, q: dict[str, str]) -> tuple[str, str, str | None, str | None]:
    host = "tg"
    if action == "resolve":
        if "phone" in q:
            return "phone", host, None, q["phone"]
        name = q.get("domain")
        if not name or not _USERNAME.fullmatch(name):
            return "telegram", host, None, None
        if "post" in q or "story" in q:
            return "message", host, name, None
        rest = [q["appname"]] if q.get("appname") else []
        kind, param = _username_kind(name, rest, q)
        return kind, host, name, param
    if action == "join":
        return "invite", host, None, q.get("invite") or None
    if action == "addlist":
        return "folder", host, None, q.get("slug") or None
    if action in ("proxy", "socks"):
        return "proxy", host, None, None
    if action == "privatepost":
        return "message", host, None, None
    if action in ("user", "openmessage"):
        return "user", host, None, None
    return "telegram", host, None, None


def classify(url: str) -> str:
    """What ``url`` points to, one of :data:`KINDS`.

    - "invite": a private group or channel invite (``t.me/+AbC…``, ``t.me/joinchat/…``).
    - "folder": a chat folder that adds several chats at once (``t.me/addlist/…``).
    - "bot": a bot, from a start parameter (``?start=``, ``?startgroup``) or a
      username ending in "bot", which Telegram requires of bot usernames.
    - "mini_app": a mini app (``?startapp``, ``t.me/<bot>/<app>``).
    - "username": a public user, group or channel (``t.me/name``).
    - "user": a user by numeric id (``tg://user?id=…``).
    - "message": a message or story (``t.me/name/123``, ``t.me/c/…``).
    - "phone": a phone number link (``t.me/+15555550123``).
    - "proxy": a proxy server setting (``t.me/proxy?…``, ``t.me/socks?…``).
    - "telegram": any other Telegram link (stickers, themes, boosts, ...).
    - "web": everything else.

    Covers ``t.me``, ``telegram.me``, ``telegram.dog``, ``<name>.t.me`` and
    ``tg:`` links. A URL without a scheme is read as ``https://``.
    """
    return _classify(_absolute(url))[0]


def _absolute(url: str) -> str:
    url = url.strip()
    return url if _PARTS.match(_clean(url)) else "https://" + url


def _make(url: str, source: str, label: str | None = None, kind: str | None = None) -> Link:
    k, host, username, param = _classify(url)
    deceptive = False
    if label is not None:
        shown = _visible_links(label)
        target = (host.removeprefix("www."), (username or "").lower())
        if shown and all((h.removeprefix("www."), (u or "").lower()) != target for _, h, u, _ in shown):
            deceptive = True
    return Link(url, kind or k, source, host, username, param, label, deceptive)


# --- links in text -------------------------------------------------------------


@lru_cache(maxsize=None)
def _tlds() -> frozenset[str]:
    text = resources.files("targa_links").joinpath("tlds.json").read_text(encoding="utf-8")
    return frozenset(json.loads(text)["tlds"])


_LABEL = r"[^\W_](?:[^\W_]|-){0,62}"
_URL = re.compile(
    r"(?<![\w@./:\-])"
    rf"(?:(?:{_ci('https')}?|{_ci('tg')}|{_ci('ton')})://|{_ci('tg')}:(?=[A-Za-z]))[^\s<>\"]+"
    rf"|(?<![\w@./:\-])(?:{_LABEL}\.)+{_LABEL}(?::[0-9]{{1,5}})?(?:[/?#][^\s<>\"]*)?"
)
_HOST = re.compile(rf"^(?:{_LABEL}\.)+({_LABEL})")
_TRAILING = ".,;:!?'\"»”’>"
_MENTION = re.compile(r"(?<![\w@/.])@([A-Za-z][A-Za-z0-9_]{3,31})(?!\w)")

# Telegram links broken up so the app does not make them clickable:
# "t . me/name", "t[.]me/name", "t(.)me/name", "telegram dot me/name". No two
# whitespace runs touch, so a long run of spaces cannot make matching slow.
_SPACED = re.compile(
    rf"(?<![\w.])({_ci('t')}|{_ci('telegram')})"
    rf"(?:\s*(?:[.,·‧•∙․。．]|\[\s*\.\s*\]|\(\s*\.\s*\))\s*|\s+{_ci('dot')}\s+)"
    rf"({_ci('me')}|{_ci('dog')})\b\s*/\s*"
    r"(\+?[A-Za-z0-9_]{1,64}(?:\s*/\s*[A-Za-z0-9_]{1,64})?)"
)
# Invisible characters dropped before looking for spaced links.
_INVISIBLE = dict.fromkeys(map(ord, "­͏᠎​‌‍‎‏⁠⁡⁢⁣⁤﻿"))


def _trim(url: str) -> str:
    while url:
        last = url[-1]
        if last in _TRAILING:
            url = url[:-1]
        elif last == ")" and url.count("(") < url.count(")"):
            url = url[:-1]
        elif last == "]" and url.count("[") < url.count("]"):
            url = url[:-1]
        else:
            break
    return url


def _visible_links(text: str) -> list[tuple[str, str, str | None, str | None]]:
    """Links written in ``text``: (url, host, username, param), in order."""
    out = []
    for m in _URL.finditer(text):
        raw = _trim(m.group())
        if "://" not in raw and not raw.lower().startswith("tg:"):
            host = _HOST.match(raw)
            if not host or host.group(1).lower() not in _tlds():
                continue
        url = _absolute(raw)
        _, host_name, username, param = _classify(url)
        out.append((url, host_name, username, param))
    return out


def _spaced_links(text: str) -> list[str]:
    clean = text.translate(_INVISIBLE)
    out = []
    for m in _SPACED.finditer(clean):
        path = re.sub(r"\s+", "", m.group(3))
        out.append(f"https://t.me/{path}")
    return out


def find_links(text: str, *, mentions: bool = True) -> list[Link]:
    """Links written in plain ``text``: shown links, spaced-out Telegram links and @mentions.

    Use :func:`extract` for a whole Telegram message: it also reads hidden
    links and buttons. A bare domain counts only when it ends in a real
    top-level domain, so "file.txt" is not a link but "example.com" is.
    """
    found: list[Link] = []
    seen: set[tuple[str, str]] = set()

    def add(link: Link) -> None:
        key = (link.url, link.source)
        if key not in seen and not (link.source == "spaced" and (link.url, "text") in seen):
            seen.add(key)
            found.append(link)

    for url, *_ in _visible_links(text):
        add(_make(url, "text"))
    for url in _spaced_links(text):
        add(_make(url, "spaced"))
    if mentions:
        for m in _MENTION.finditer(text):
            add(_make(f"https://t.me/{m.group(1)}", "mention"))
    return found


# --- links in a message --------------------------------------------------------


def _get(obj: Any, name: str) -> Any:
    if obj is None:
        return None
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)


def _utf16_slice(text: str, offset: int, length: int) -> str:
    """Bot API entity offsets count UTF-16 code units."""
    data = text.encode("utf-16-le")
    return data[offset * 2 : (offset + length) * 2].decode("utf-16-le", errors="replace")


def _entity_type(e: Any) -> str:
    # Some libraries hand over enum members that print as "Type.TEXT_LINK".
    return str(_get(e, "type") or "").rpartition(".")[2].lower()


def _mask_labels(text: str, entities: Iterable[Any] | None) -> str:
    """``text`` with the words of hidden links blanked out, so a label that reads
    like a link ("telegram.org" leading elsewhere) is not reported as shown."""
    spans = [
        (_get(e, "offset") or 0, (_get(e, "offset") or 0) + (_get(e, "length") or 0))
        for e in entities or ()
        if _entity_type(e) in ("text_link", "text_mention")
    ]
    if not spans:
        return text
    out = []
    pos = 0  # in UTF-16 code units
    for ch in text:
        width = 2 if ord(ch) > 0xFFFF else 1
        out.append(" " if any(lo <= pos < hi for lo, hi in spans) else ch)
        pos += width
    return "".join(out)


def _entity_links(text: str, entities: Iterable[Any] | None) -> list[Link]:
    out = []
    for e in entities or ():
        kind = _entity_type(e)
        offset, length = _get(e, "offset") or 0, _get(e, "length") or 0
        shown = _utf16_slice(text, offset, length)
        if kind == "url":
            out.append(_make(_absolute(shown), "text"))
        elif kind == "text_link" and _get(e, "url"):
            out.append(_make(_get(e, "url"), "hidden", label=shown))
        elif kind == "mention" and shown.startswith("@"):
            out.append(_make(f"https://t.me/{shown[1:]}", "mention"))
        elif kind == "text_mention" and _get(_get(e, "user"), "id") is not None:
            out.append(_make(f"tg://user?id={_get(_get(e, 'user'), 'id')}", "mention", label=shown))
    return out


def _button_links(markup: Any) -> list[Link]:
    out = []
    for row in _get(markup, "inline_keyboard") or ():
        for button in row or ():
            label = _get(button, "text")
            if _get(button, "url"):
                out.append(_make(_get(button, "url"), "button", label=label))
            login = _get(_get(button, "login_url"), "url")
            if login:
                out.append(_make(login, "button", label=label))
            app = _get(_get(button, "web_app"), "url")
            if app:
                out.append(_make(app, "button", label=label, kind="mini_app"))
    return out


_ORDER = {s: i for i, s in enumerate(SOURCES)}


def extract(message: Any, *, mentions: bool = True) -> list[Link]:
    """Every link in a Telegram message, each with its kind and where it was found.

    ``message`` is a Bot API Message: a dict (the JSON from Telegram, or
    grammY's ``ctx.message``) or an object with the same attribute names
    (aiogram, python-telegram-bot). Reads the text or caption, its entities
    (links shown, links hidden behind words, mentions), spaced-out Telegram
    links and the inline keyboard (URL, login and web app buttons). Each
    link appears once per source, grouped in the order of :data:`SOURCES`.
    Pass ``mentions=False`` to leave @mentions out.
    """
    found: list[Link] = []
    for text_field, entities_field in (("text", "entities"), ("caption", "caption_entities")):
        text = _get(message, text_field)
        if not text:
            continue
        entities = _get(message, entities_field)
        found += find_links(_mask_labels(text, entities), mentions=mentions)
        found += _entity_links(text, entities)
    found += _button_links(_get(message, "reply_markup"))
    if not mentions:
        found = [link for link in found if link.source != "mention"]
    unique: dict[tuple[str, str, str | None], Link] = {}
    for link in found:
        key = (link.url, link.source, link.label)
        if link.source == "spaced" and any(k[0] == link.url and k[1] == "text" for k in unique):
            continue
        unique.setdefault(key, link)
    return sorted(unique.values(), key=lambda link: _ORDER[link.source])


# --- add-to-group links --------------------------------------------------------

_PARAM = re.compile(r"[A-Za-z0-9_-]{1,64}")


def add_to_group_link(
    bot: str,
    *,
    rights: Iterable[str] = (),
    source: str | None = None,
    channel: bool = False,
) -> str:
    """The link that adds ``bot`` to a group (or channel) with the admin rights it needs.

    ``rights`` are names from :data:`ADMIN_RIGHTS`; Telegram asks the person
    adding the bot to grant them. ``source`` is a start parameter (up to 64
    letters, digits, "_" or "-") that Telegram passes to the bot once it is
    added, so you can tell which page or campaign the add came from. For a
    channel (``channel=True``) at least one right is required and ``source``
    is not allowed, as Telegram defines it.

    >>> add_to_group_link("my_bot", rights=["delete_messages", "restrict_members"], source="site")
    'https://t.me/my_bot?startgroup=site&admin=delete_messages+restrict_members'
    """
    name = bot.strip().removeprefix("@")
    if not _USERNAME.fullmatch(name):
        raise ValueError(f"not a bot username: {bot!r}")
    wanted = list(dict.fromkeys(rights))
    unknown = [r for r in wanted if r not in ADMIN_RIGHTS]
    if unknown:
        raise ValueError(f"unknown admin rights: {', '.join(unknown)}")
    if source is not None and not _PARAM.fullmatch(source):
        raise ValueError("source must be 1 to 64 letters, digits, '_' or '-'")
    if channel:
        if source is not None:
            raise ValueError("a channel link takes no source parameter")
        if not wanted:
            raise ValueError("a channel link needs at least one admin right")
        query = "startchannel"
    else:
        query = "startgroup" if source is None else f"startgroup={source}"
    if wanted:
        query += "&admin=" + "+".join(wanted)
    return f"https://t.me/{name}?{query}"


# --- findings: links on any platform --------------------------------------------


def apps() -> list[str]:
    """The apps whose links are labelled, as their names appear in labels."""
    return list(_apps.rules().apps)


def is_deceptive(label_text: str, url: str) -> bool:
    """Do the words shown for a link read as a different link than the one they lead to?

    True when ``label_text`` itself shows one or more links and none of them
    has the host of ``url`` (and, for Telegram links, the account). Words that
    show no link are never deceptive.
    """
    target = _p.classify(_p.absolute(url))
    shown = _p.visible_links(label_text, _apps.is_tld)

    def key(t: _p.Target) -> tuple[str, str]:
        host = t.host[4:] if t.host.startswith("www.") else t.host
        return host, _p.ascii_lower(t.username or "")

    wanted = key(target)
    return bool(shown) and all(key(t) != wanted for _, t in shown)


@dataclass(frozen=True)
class FindOptions:
    """How :func:`findings_with`, :func:`app_links_with`,
    :func:`findings_markdown` and :func:`findings_html` read a text.

    ``allow``: hosts that are the platform's own and are never reported; an
    entry covers the host and every subdomain ("t.me" also covers
    "telegram.me" and "telegram.dog"). ``plain``: report links written in
    full, with a scheme. ``schemeless``: report links written without one.
    ``disguised``: report defanged, spaced-out, "dot", dot look-alike,
    fullwidth and invisible-character links. ``mentions``: report @usernames
    as links to Telegram accounts (off by default: on other platforms an
    @name is not a Telegram link). ``min_confidence``: leave out links below it.

    The methods return a new FindOptions, as the Rust builder does:
    ``FindOptions().allow("example.com").min_confidence(Confidence.MEDIUM)``.
    """

    allow_hosts: tuple[str, ...] = ()
    plain_links: bool = True
    schemeless_links: bool = True
    disguised_links: bool = True
    mention_links: bool = False
    lowest: Confidence = Confidence.LOW

    def allow(self, host: str) -> FindOptions:
        """Adds a host to the allow list. Case and a leading "*." or "." do not matter."""
        return replace(self, allow_hosts=self.allow_hosts + (host,))

    def plain(self, on: bool) -> FindOptions:
        """Turns links written in full, with a scheme, on or off."""
        return replace(self, plain_links=on)

    def schemeless(self, on: bool) -> FindOptions:
        """Turns links written without a scheme on or off."""
        return replace(self, schemeless_links=on)

    def disguised(self, on: bool) -> FindOptions:
        """Turns disguised links on or off."""
        return replace(self, disguised_links=on)

    def mentions(self, on: bool) -> FindOptions:
        """Turns @mentions, read as Telegram links, on or off."""
        return replace(self, mention_links=on)

    def min_confidence(self, lowest: Confidence) -> FindOptions:
        """Sets the lowest confidence reported."""
        return replace(self, lowest=Confidence(lowest))

    def _allows(self, host: str) -> bool:
        for entry in self.allow_hosts:
            entry = _p.strip_space(entry)
            while entry.startswith("*."):
                entry = entry[2:]
            entry = entry.strip(".")
            if not entry or len(host) < len(entry):
                continue
            tail = host[len(host) - len(entry) :]
            if _p.eq_ignore_ascii_case(tail, entry) and (
                len(host) == len(entry) or host[: len(host) - len(entry)].endswith(".")
            ):
                return True
        return False

    def _wants(self, flags: int) -> bool:
        if flags & _find.DISGUISES:
            return self.disguised_links
        if flags & _find.SCHEME:
            return self.plain_links
        return self.schemeless_links


_WRITTEN = (
    (_find.DEFANGED, "defanged",
     'The link is written with brackets around a dot or with "hxxp", so apps do not make it clickable.'),
    (_find.SPACED, "spaced", "The link is broken up with spaces, so apps do not make it clickable."),
    (_find.DOT_WORD, "dot_as_word", 'The dot of the link is written as the word "dot".'),
    (_find.DOT_LOOKALIKE, "dot_lookalike", "A character that looks like a dot stands in for the dot of the link."),
    (_find.FULLWIDTH, "fullwidth", "The link is written with fullwidth or other compatibility characters."),
    (_find.INVISIBLE, "invisible_characters", "Invisible characters are placed inside the link."),
    (_find.UNCOMMON_TLD, "uncommon_tld",
     "The name ends like a domain, but the ending is also an ordinary word or file type, so this may not be a link."),
    (_find.MISSING_SPACE, "missing_space",
     "This reads like two sentences with the space after the full stop left out, so it may not be a link."),
    (_find.CODE_NAME, "code_name",
     'The name starts the way a property is read in code ("self.", "s."), so it may not be a link.'),
    (_find.PRODUCT_NAME, "product_name",
     "The name is also the name of a well-known product, so this may not be a link."),
)  # fmt: skip


def _written(flags: int) -> list[Reason]:
    reasons = []
    if not flags & _find.SCHEME:
        reasons.append(Reason("no_scheme", 'The link is written without "http://" or "https://".'))
    elif not flags & _find.DISGUISES:
        reasons.append(Reason("plain", "The link is written in full, with its scheme."))
    for flag, code, detail in _WRITTEN:
        if flags & flag:
            reasons.append(Reason(code, detail))
    return reasons


def _opened_host(link: AppLink) -> str:
    sp = _p.split(link.url)
    return sp.host if sp is not None else ""


def _found_link(text: str, hit: _find.Hit, options: FindOptions) -> AppLink | None:
    if not options._wants(hit.flags) or hit.confidence < options.lowest:
        return None
    link = app_link(hit.url)
    if options._allows(_opened_host(link)) or options._allows(link.host):
        return None
    reasons = tuple(_written(hit.flags)) + link.reasons
    return replace(link, span=Span.of(text, hit.start, hit.end), confidence=hit.confidence, reasons=reasons)


_DEFAULT = FindOptions()


def app_links(text: str) -> list[AppLink]:
    """Every link in ``text``, each with the app it leads to, where it sits
    and how it was written. :func:`app_links_with` with the default options."""
    return app_links_with(text, _DEFAULT)


def app_links_with(text: str, options: FindOptions) -> list[AppLink]:
    """Every link in ``text`` as an :class:`AppLink`, read as ``options`` say,
    in the order they stand in the text."""
    links = [
        link
        for link in (_found_link(text, hit, options) for hit in _find.scan(text, _apps.rules()))
        if link is not None
    ]
    if options.mention_links and options.lowest <= Confidence.MEDIUM and not options._allows("t.me"):
        taken = [link.span for link in links if link.span is not None]
        t = 0
        extra = []
        for start, name in _p.mentions(text):
            s, e = start - 1, start + len(name)
            while t < len(taken) and taken[t].end <= s:
                t += 1
            if t < len(taken) and taken[t].start < e:
                continue  # Inside a link already found.
            link = app_link(f"https://t.me/{name}")
            extra.append(
                replace(
                    link,
                    span=Span.of(text, s, e),
                    confidence=Confidence.MEDIUM,
                    reasons=(Reason("mention", "An @username, which Telegram opens as a link."),),
                )
            )
        links.extend(extra)
        links.sort(key=lambda link: link.span.start if link.span is not None else -1)
    return links


def findings(text: str) -> list[Finding]:
    """Every link in ``text``, as the :class:`~targa_finding.Finding` the
    Targa tools share. :func:`findings_with` with the default options.

    One finding per link, in order: ``kind`` is ``FindingKind.LINK``;
    ``label`` says which app the link leads to and what it does there
    ("whatsapp_invite", "telegram_bot", ...) or "web"; ``value`` is the link
    as a normal absolute URL; ``span`` is where it sits (code points);
    ``confidence`` says how sure the scanner is that this is a link;
    ``reasons`` say how it was written and what stands out about it.
    """
    return findings_with(text, _DEFAULT)


def findings_with(text: str, options: FindOptions) -> list[Finding]:
    """Every link in ``text`` as a Finding, read as ``options`` say."""
    return [link.to_finding() for link in app_links_with(text, options)]


def _marked_findings(text: str, marked: list[_markup.Marked], options: FindOptions) -> list[Finding]:
    rules = _apps.rules()
    # Code point index of each byte offset that starts a character.
    to_char: dict[int, int] = {}
    if marked:
        b = 0
        for i, c in enumerate(text):
            to_char[b] = i
            b += _p.utf8_len(c)
        to_char[b] = len(text)
    rest: list[str] = []
    copied = 0
    found: list[Finding] = []
    for link in marked:
        start, end = to_char[link.start], to_char[link.end]
        rest.append(text[copied:start])
        rest.append(" " * (end - start))
        copied = end
        hits = _find.scan(link.target, rules)
        if not hits or hits[0].start != 0:
            continue
        target = _found_link(link.target, hits[0], options)
        if target is None:
            continue
        reasons = list(target.reasons)
        if link.label is not None:
            reasons.append(Reason("behind_text", "The link is behind other words or an image."))
            if is_deceptive(link.label, target.url):
                reasons.append(
                    Reason(
                        "label_mismatch",
                        "The words shown read as a different link than the one they lead to.",
                    )
                )
        target = replace(
            target, span=Span.of(text, start, end), confidence=Confidence.HIGH, reasons=tuple(reasons)
        )
        found.append(target.to_finding())
    rest.append(text[copied:])
    found.extend(findings_with("".join(rest), options))
    found.sort(key=lambda f: f.span.start if f.span is not None else -1)
    return found


def findings_markdown(text: str, options: FindOptions = _DEFAULT) -> list[Finding]:
    """Every link in Markdown ``text``: the targets of ``[words](url)`` and
    ``![alt](url)``, and the links written in the rest of the text.

    A link behind words spans the whole ``[words](url)``, has high confidence
    and the reason ``behind_text``; when the words read as a different link
    it also has ``label_mismatch``.
    """
    return _marked_findings(text, _markup.markdown(text.encode("utf-8", "surrogatepass")), options)


def findings_html(text: str, options: FindOptions = _DEFAULT) -> list[Finding]:
    """Every link in HTML ``text``: the ``href`` of each ``<a>``, and the links
    written in the rest of the text. Character references are read. A reader
    for message markup, not an HTML parser."""
    return _marked_findings(text, _markup.html(text.encode("utf-8", "surrogatepass")), options)
