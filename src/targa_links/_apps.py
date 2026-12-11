"""Which app a link leads to, and what it does there.

A port of ``apps.rs`` from the Rust crate targa-links. The rules are data:
``apps.json`` lists, per app, the link shapes and the form each one has;
``hosts.json`` lists link shorteners and the top-level domains the
plain-text scanner treats with more or less caution.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from functools import lru_cache
from importlib import resources

from targa_finding import Confidence, Finding, Kind, Reason, Span

from . import _parse as P

# The longest host name the domain name system allows, in bytes. Longer ones
# are not looked up, so the work per link stays bounded.
MAX_HOST = 253

FORMS = ("invite", "profile", "message", "bot", "web")
"""What a link does in the app it leads to."""


@dataclass(frozen=True)
class AppLink:
    """One link, with the app it leads to and what it does there.

    ``app`` is the app as ``apps.json`` names it ("whatsapp", "telegram",
    "discord", ...) or "web"; ``form`` is one of :data:`FORMS`; ``url`` the
    link as a normal absolute URL; ``host`` the host as a browser opens it
    (for a link with an app's own scheme, the scheme); ``handle_or_code``
    the account, phone number, invite code or meeting number the link names;
    ``telegram`` the kind of a Telegram link (see :func:`classify`);
    ``span`` where it sits in the text (``None`` from :func:`app_link`);
    ``confidence`` how sure the scanner is that this is a link; ``reasons``
    how the link was written and what stands out about it.
    """

    app: str
    form: str
    url: str
    host: str
    handle_or_code: str | None = None
    telegram: str | None = None
    span: Span | None = None
    confidence: Confidence = Confidence.HIGH
    reasons: tuple[Reason, ...] = field(default_factory=tuple)

    @property
    def label(self) -> str:
        """The app and the form joined by "_" ("whatsapp_invite"), or "web"."""
        return "web" if self.app == "web" else f"{self.app}_{self.form}"

    def has_reason(self, code: str) -> bool:
        return any(r.code == code for r in self.reasons)

    def to_finding(self) -> Finding:
        """The link as the :class:`~targa_finding.Finding` the Targa tools share."""
        return Finding(
            kind=Kind.LINK,
            label=self.label,
            value=self.url,
            span=self.span,
            confidence=self.confidence,
            reasons=self.reasons,
        )


def reason(code: str, detail: str) -> Reason:
    return Reason(code, detail)


# Path segments of a rule: ("lit", word) | ("cap",) | ("any",) | ("rest",)
_Seg = tuple


def _segments(text: str) -> list[_Seg] | None:
    segs: list[_Seg] = []
    for part in text.split("/"):
        if not part:
            continue
        if part == "**":
            segs.append(("rest",))
        elif part == "*":
            segs.append(("any",))
        elif part.startswith("{") and part.endswith("}"):
            segs.append(("cap",))
        else:
            segs.append(("lit", P.ascii_lower(part)))
    rests = sum(1 for s in segs if s[0] == "rest")
    last_is_rest = bool(segs) and segs[-1][0] == "rest"
    return segs if rests == 0 or (rests == 1 and last_is_rest) else None


def _is_scheme(name: str) -> bool:
    return bool(name) and name[0] in P._ASCII_ALPHA and all(c in P._ASCII_ALNUM or c in "+-" for c in name)


@dataclass
class _Rule:
    app: int
    form: str
    wild: bool
    path: list[_Seg]
    query: list[tuple[str, str | None, bool]]  # ("whole", None, True) | ("key", key, capture)
    fragment: list[_Seg] | None
    not_: list[str]


def _compile(pattern: str, app: int, form: str, not_: list[str]):  # type: ignore[no-untyped-def]
    fragment = None
    if "#" in pattern:
        pattern, frag = pattern.split("#", 1)
        fragment = _segments(frag)
        if fragment is None:
            return None
    pattern, _, query = pattern.partition("?")
    query_rules: list[tuple[str, str | None, bool]] = []

    def capture(value: str) -> bool:
        return value.startswith("{") and value.endswith("}")

    for part in query.split("&"):
        if not part:
            continue
        if "=" not in part:
            if capture(part):
                query_rules.append(("whole", None, True))
            else:
                query_rules.append(("key", P.ascii_lower(part), False))
        else:
            key, value = part.split("=", 1)
            if capture(value):
                query_rules.append(("key", P.ascii_lower(key), True))
            else:
                return None
    if "://" in pattern:
        scheme, rest = pattern.split("://", 1)
        target = ("scheme", P.ascii_lower(scheme), False)
        wild, path = False, rest
    elif ":" in pattern and _is_scheme(pattern.split(":", 1)[0]):
        scheme, rest = pattern.split(":", 1)
        target = ("scheme", P.ascii_lower(scheme), True)
        wild, path = False, rest
    else:
        slash = pattern.find("/")
        host, path = (pattern, "") if slash < 0 else (pattern[:slash], pattern[slash:])
        wild = host.startswith("*.")
        if wild:
            host = host[2:]
        if not host or any(c in host for c in "*{:"):
            return None
        target = ("host", P.ascii_lower(host), False)
    segs = _segments(path)
    if segs is None:
        return None
    return target, _Rule(app, form, wild, segs, query_rules, fragment, not_)


def _fit(rule: list[_Seg], parts: list[str], last_takes_rest: bool):  # type: ignore[no-untyped-def]
    """Do ``parts`` fit ``rule``? Returns (True, kept) or None."""
    kept = None
    for i, seg in enumerate(rule):
        if seg[0] == "rest":
            return (True, kept)
        if i >= len(parts):
            return None
        part = parts[i]
        if seg[0] == "lit":
            if not P.eq_ignore_ascii_case(part, seg[1]):
                return None
        elif seg[0] == "cap":
            if last_takes_rest and i + 1 == len(rule):
                return (True, "/".join(parts[i:]))
            kept = part
    return (True, kept) if len(parts) == len(rule) else None


def _matches(rule: _Rule, path: list[str], query: str | None, fragment: str | None):  # type: ignore[no-untyped-def]
    got = _fit(rule.path, path, False)
    if got is None:
        return None
    kept = got[1]
    for kind, key, cap in rule.query:
        if not query:
            return None
        if kind == "whole":
            kept = query
        else:
            value = None
            for pair in query.split("&"):
                name, sep, v = pair.partition("=")
                if P.eq_ignore_ascii_case(name, key or ""):
                    value = v
                    break
            if value is None:
                return None
            if cap:
                if not value:
                    return None
                kept = value
    if rule.fragment is not None:
        if fragment is None:
            return None
        parts = [p for p in fragment.split("/") if p]
        got = _fit(rule.fragment, parts, True)
        if got is None:
            return None
        if got[1] is not None:
            kept = got[1]
    if kept is not None and kept.lower() in rule.not_:
        return None
    return (True, kept)


class Rules:
    """The data files, read once."""

    def __init__(self) -> None:
        self.apps: list[str] = []
        self.by_host: dict[str, list[_Rule]] = {}
        self.by_scheme: dict[str, list[_Rule]] = {}
        self.schemes: set[str] = set()
        self.opaque: set[str] = set()
        self.known: set[str] = set()
        self.shorteners: set[str] = set()
        self.common_tlds: set[str] = set()
        self.word_tlds: set[str] = set()
        self.code_tlds: set[str] = set()
        self.sentence_words: set[str] = set()
        self.code_names: set[str] = set()
        self.product_names: set[str] = set()
        self.dot_word_stoplist: set[str] = set()

    @classmethod
    def load(cls, apps_json: str, hosts_json: str) -> Rules:
        rules = cls()
        apps = json.loads(apps_json)
        for entry in apps["apps"]:
            name = entry["app"]
            if not name or name == "web" or not all(c in "abcdefghijklmnopqrstuvwxyz0123456789" for c in name):
                raise ValueError(f"bad app name {name!r}")
            app = len(rules.apps)
            rules.apps.append(name)
            rules.known.update(h.lower() for h in entry.get("hosts", []))
            for link in entry.get("links", []):
                form = link["form"]
                if form not in FORMS:
                    raise ValueError(f"bad form {form!r}")
                not_ = [w.lower() for w in link.get("not", [])]
                compiled = _compile(link["match"], app, form, not_)
                if compiled is None:
                    raise ValueError(f"bad pattern {link['match']!r}")
                target, rule = compiled
                if target[0] == "host":
                    rules.known.add(target[1])
                    rules.by_host.setdefault(target[1], []).append(rule)
                else:
                    (rules.opaque if target[2] else rules.schemes).add(target[1])
                    rules.by_scheme.setdefault(target[1], []).append(rule)
        hosts = json.loads(hosts_json)

        def lowered(key: str) -> set[str]:
            return {s.lower() for s in hosts.get(key, [])}

        rules.shorteners = lowered("shorteners")
        rules.known |= rules.shorteners
        rules.common_tlds = lowered("common_tlds")
        rules.word_tlds = lowered("word_tlds")
        rules.code_tlds = lowered("code_tlds")
        rules.sentence_words = lowered("sentence_words")
        rules.code_names = lowered("code_names")
        rules.product_names = lowered("product_names")
        rules.dot_word_stoplist = lowered("dot_word_stoplist")
        return rules

    @staticmethod
    def _within(names: set[str], host: str) -> bool:
        if P.utf8_len(host) > MAX_HOST:
            return False
        rest = host
        while True:
            if rest in names:
                return True
            if "." not in rest:
                return False
            rest = rest.split(".", 1)[1]

    def known_host(self, host: str) -> bool:
        return self._within(self.known, host)

    def shortener(self, host: str) -> bool:
        return (host[4:] if host.startswith("www.") else host) in self.shorteners

    def read(self, url: P.Split):  # type: ignore[no-untyped-def]
        """The app, form and handle of a link that is not Telegram's."""
        query, fragment = url.query, url.fragment
        if not url.web:
            parts = [p for p in [url.authority, *url.path.split("/")] if p]
            for rule in self.by_scheme.get(url.scheme, []):
                got = _matches(rule, parts, query, fragment)
                if got is not None:
                    return self.apps[rule.app], rule.form, got[1]
            return None
        host = url.host[4:] if url.host.startswith("www.") else url.host
        if P.utf8_len(host) > MAX_HOST:
            return None
        parts = [p for p in url.path.split("/") if p]
        domain = host
        while True:
            for rule in self.by_host.get(domain, []):
                if len(domain) == len(host) or rule.wild:
                    got = _matches(rule, parts, query, fragment)
                    if got is not None:
                        return self.apps[rule.app], rule.form, got[1]
            if "." not in domain:
                return None
            domain = domain.split(".", 1)[1]


@lru_cache(maxsize=None)
def rules() -> Rules:
    files = resources.files("targa_links")
    return Rules.load(
        files.joinpath("apps.json").read_text(encoding="utf-8"),
        files.joinpath("hosts.json").read_text(encoding="utf-8"),
    )


@lru_cache(maxsize=None)
def _tlds() -> frozenset[str]:
    text = resources.files("targa_links").joinpath("tlds.json").read_text(encoding="utf-8")
    return frozenset(json.loads(text)["tlds"])


def is_tld(name: str) -> bool:
    return name in _tlds()


def _form_of(kind: str) -> str:
    if kind in ("invite", "folder"):
        return "invite"
    if kind in ("bot", "mini_app"):
        return "bot"
    if kind in ("username", "user"):
        return "profile"
    if kind == "phone":
        return "message"
    return "web"


def _is_ip(host: str) -> bool:
    def number(part: str) -> bool:
        if part.startswith("0x"):
            digits = part[2:]
            if digits and all(c in P._ASCII_HEX for c in digits):
                return True
        return bool(part) and all(c in P._ASCII_DIGIT for c in part)

    return host.startswith("[") or (bool(host) and all(number(p) for p in host.split(".")))


def app_link(url: str) -> AppLink:
    """What ``url`` leads to: the app, what the link does there, and the
    account or code it names. A URL without a scheme is read as https://."""
    r = rules()
    url = P.absolute(url)
    target = P.classify(url)
    sp = P.split(url)
    app, form, handle, telegram = "web", "web", None, None
    host = target.host
    if target.kind != "web":
        app = "telegram"
        form = _form_of(target.kind)
        telegram = target.kind
        handle = target.param if target.kind in ("invite", "folder", "phone") else target.username
    elif sp is not None:
        got = r.read(sp)
        if got is not None:
            app, form, handle = got
        if not sp.web:
            host = sp.scheme
    reasons: list[Reason] = []
    if sp is not None and sp.web:
        if "@" in sp.authority:
            reasons.append(
                reason(
                    "credentials_in_url",
                    "The link has a user name before the host, which can hide where it really leads.",
                )
            )
        if _is_ip(sp.host):
            reasons.append(reason("ip_host", "The link leads to a numeric address instead of a domain name."))
        if any(label.startswith("xn--") for label in sp.host.split(".")):
            reasons.append(
                reason(
                    "punycode_host",
                    "The host is an encoded international name (punycode), which can imitate another name.",
                )
            )
        if r.shortener(sp.host):
            reasons.append(
                reason(
                    "shortener",
                    "The link goes through a link shortener, so its destination is not visible.",
                )
            )
    return AppLink(app, form, url, host, handle, telegram, None, Confidence.HIGH, tuple(reasons))


def with_found(link: AppLink, span: Span, confidence: Confidence, reasons: tuple[Reason, ...]) -> AppLink:
    return replace(link, span=span, confidence=confidence, reasons=reasons)
