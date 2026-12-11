"""The findings API for any platform: findings, app_links, app_link, the
options, and the Markdown and HTML readers. Examples from the Rust crate's
documentation; the corpora it replays; inputs built to be slow."""

import json
import time
from pathlib import Path

import pytest

import targa_links as tl
from targa_links import Confidence, FindingKind, FindOptions

HERE = Path(__file__).parent
DATA = HERE / "data"  # synced from targa-testdata (tools/sync.py)


def seen(text, found):
    return [(f.label, f.value, f.span.slice(text)) for f in found]


def test_findings_doc_example():
    text = "Écrivez-nous: wa . me/15555550123 ou hxxps://discord[.]gg/AbCd, сайт ｅｘａｍｐｌｅ．ｃｏｍ"
    found = tl.findings(text)
    assert [(f.label, f.value) for f in found] == [
        ("whatsapp_message", "https://wa.me/15555550123"),
        ("discord_invite", "https://discord.gg/AbCd"),
        ("web", "https://example.com"),
    ]
    assert found[0].kind is FindingKind.LINK
    assert found[0].span.slice(text) == "wa . me/15555550123"
    assert found[1].span.slice(text) == "hxxps://discord[.]gg/AbCd"
    assert found[2].span.slice(text) == "ｅｘａｍｐｌｅ．ｃｏｍ"
    assert found[0].has_reason("spaced") and found[1].has_reason("defanged") and found[2].has_reason("fullwidth")
    assert found[0].confidence is Confidence.HIGH
    assert tl.findings("Fixed in main.rs, see report.pdf (v1.2.3), e.g. at 3.14. Mail me: anna@example.com") == []


def test_spans_in_three_units():
    text = "Привет 😀 пиши: t . me / +AbC-dEf, или ｗａ．ｍｅ/15555550123 — «exa​mple.com/ü» 加群discord.gg/AbC进群"
    found = tl.findings(text)
    assert seen(text, found) == [
        ("telegram_invite", "https://t.me/+AbC-dEf", "t . me / +AbC-dEf"),
        ("whatsapp_message", "https://wa.me/15555550123", "ｗａ．ｍｅ/15555550123"),
        ("web", "https://example.com/ü", "exa​mple.com/ü"),
        ("discord_invite", "https://discord.gg/AbC", "discord.gg/AbC"),
    ]
    data = text.encode()
    for f in found:
        assert data[f.span.byte_start : f.span.byte_end].decode() == f.span.slice(text)
        units = text.encode("utf-16-le")
        assert units[f.span.utf16_start * 2 : f.span.utf16_end * 2].decode("utf-16-le") == f.span.slice(text)


def test_options():
    options = FindOptions().allow("example.com").min_confidence(Confidence.MEDIUM)
    found = tl.findings_with("see docs.example.com/start and evil.example.net", options)
    assert [f.value for f in found] == ["https://evil.example.net"]

    options = FindOptions().allow("myapp.example")
    assert tl.findings_with("https://help.myapp.example/faq", options) == []
    assert len(tl.findings_with("https://myapp.example.evil.example", options)) == 1
    assert len(tl.findings_with("https://myapp.example@evil.example", options)) == 1

    assert tl.findings_with("https://example.com", FindOptions().plain(False)) == []
    found = tl.findings_with("example.com or https://example.org", FindOptions().schemeless(False))
    assert [f.value for f in found] == ["https://example.org"]
    assert tl.findings_with("hxxp://example[.]com", FindOptions().disguised(False)) == []

    found = tl.findings_with("write to @some_bot", FindOptions().mentions(True))
    assert (found[0].label, found[0].value) == ("telegram_bot", "https://t.me/some_bot")
    assert found[0].has_reason("mention")
    assert tl.findings("write to @some_bot") == []

    assert tl.findings_with("yes.no", FindOptions())[0].confidence is Confidence.LOW
    assert tl.findings_with("yes.no", FindOptions().min_confidence(Confidence.MEDIUM)) == []

    options = FindOptions().allow("myforum.example").mentions(True)
    found = tl.findings_with("myforum.example/t/42, t[.]me/+AbCdEf and @some_channel", options)
    assert [f.label for f in found] == ["telegram_invite", "telegram_profile"]
    # Options are frozen; the methods return new ones.
    base = FindOptions()
    base.allow("x.example")
    assert base == FindOptions()


def test_app_links():
    text = "new group: chat . whatsapp . com / AbCdEf123"
    links = tl.app_links(text)
    assert links[0].url == "https://chat.whatsapp.com/AbCdEf123"
    assert (links[0].app, links[0].form) == ("whatsapp", "invite")
    assert links[0].handle_or_code == "AbCdEf123"
    assert links[0].span.slice(text) == "chat . whatsapp . com / AbCdEf123"
    assert links[0].has_reason("spaced")

    links = tl.app_links_with("discord.com/invite/abc and discord.gg/xyz", FindOptions().allow("discord.com"))
    assert len(links) == 1 and links[0].label == "discord_invite" and links[0].confidence is Confidence.HIGH


@pytest.mark.parametrize(
    "url, label, handle",
    [
        ("https://chat.whatsapp.com/AbCdEf123", "whatsapp_invite", "AbCdEf123"),
        ("https://wa.me/15555550123", "whatsapp_message", "15555550123"),
        ("discord.gg/AbCdEf", "discord_invite", "AbCdEf"),
        ("https://api.whatsapp.com/send?phone=15555550123&text=hi", "whatsapp_message", "15555550123"),
        ("t.me/+AbCdEf", "telegram_invite", "AbCdEf"),
        ("https://signal.me/#p/+15555550123", "signal_message", "+15555550123"),
        ("viber://pa?chatURI=shopbot", "viber_bot", "shopbot"),
        ("https://www.instagram.com/some.user/", "instagram_profile", "some.user"),
        ("https://www.instagram.com/p/Cabc/", "instagram_web", None),
        ("https://discord.com/channels/1/2", "discord_web", None),
        ("https://example.com", "web", None),
        ("https://meet.google.com/new", "meet_web", None),
        ("https://meet.google.com/abc-defg-hij", "meet_invite", "abc-defg-hij"),
        ("skype:echo123?call", "skype_message", "echo123"),
        ("https://us02web.zoom.us/j/81234567890?pwd=abc", "zoom_invite", "81234567890"),
    ],
)
def test_app_link(url, label, handle):
    link = tl.app_link(url)
    assert link.label == label
    assert link.handle_or_code == handle


def test_app_link_reasons():
    link = tl.app_link("http://user:pw@192.168.0.1/login")
    assert link.label == "web" and link.has_reason("ip_host") and link.has_reason("credentials_in_url")
    assert tl.app_link("https://bit.ly/3xYz").has_reason("shortener")
    assert tl.app_link("https://xn--80ak6aa92e.com").reasons[0].code == "punycode_host"
    assert tl.app_link("t.me/+AbCdEf").telegram == "invite"
    assert tl.app_link("whatsapp://send?phone=1").host == "whatsapp"
    f = tl.app_link("https://wa.me/15555550123").to_finding()
    assert (f.kind, f.label, f.value, f.confidence) == (FindingKind.LINK, "whatsapp_message", "https://wa.me/15555550123", Confidence.HIGH)
    assert {"whatsapp", "telegram", "discord"} <= set(tl.apps())
    assert tl.FORMS == ("invite", "profile", "message", "bot", "web")


def test_markdown_and_html():
    text = "Log in at [paypal.com](https://paypa1.example/login) or [our group](https://chat.whatsapp.com/AbC), see also example.org"
    found = tl.findings_markdown(text)
    assert len(found) == 3
    assert found[0].value == "https://paypa1.example/login"
    assert found[0].has_reason("behind_text") and found[0].has_reason("label_mismatch")
    assert found[0].span.slice(text) == "[paypal.com](https://paypa1.example/login)"
    assert found[1].label == "whatsapp_invite" and not found[1].has_reason("label_mismatch")
    assert found[2].value == "https://example.org"

    text = '<p>Visit <a href="https://t.me/+AbCdEf">telegram.org</a> or <a href=\'/help\'>help</a></p>'
    found = tl.findings_html(text, FindOptions())
    assert [(f.label, f.value) for f in found] == [("telegram_invite", "https://t.me/+AbCdEf")]
    assert found[0].has_reason("label_mismatch")
    assert found[0].span.slice(text) == '<a href="https://t.me/+AbCdEf">telegram.org</a>'

    found = tl.findings_markdown("é [é](x.com) é")
    assert found[0].span.slice("é [é](x.com) é") == "[é](x.com)"


def test_is_deceptive():
    assert tl.is_deceptive("paypal.com", "https://paypa1.example/login")
    assert tl.is_deceptive("Log in at https://bank.example", "http://203.0.113.7/")
    assert tl.is_deceptive("t.me/durov", "https://t.me/durov_support")
    assert not tl.is_deceptive("www.example.com/help", "https://example.com/")
    assert not tl.is_deceptive("click here", "https://anything.example")


def test_innocent_corpus_gives_no_medium_or_high_finding():
    lines = json.loads((DATA / "innocent.json").read_text(encoding="utf-8"))["lines"]
    assert len(lines) >= 300
    alarms = [(line, f.value) for line in lines for f in tl.findings(line) if f.confidence >= Confidence.MEDIUM]
    assert alarms == []


def test_disguised_corpus_rate():
    cases = json.loads((DATA / "disguised.json").read_text(encoding="utf-8"))["cases"]
    found = sure = 0
    for case in cases:
        hits = [f for f in tl.findings(case["text"]) if f.value == case["value"] and f.label == case["label"]]
        if hits:
            found += 1
            sure += hits[0].confidence >= Confidence.MEDIUM
    # What the Rust crate measures on this corpus: 321 found (96.1%), 314 at
    # medium or high (94.0%). A change that lowers them is a regression.
    assert found >= 321 and sure >= 314, (found, sure, len(cases))


SIZE = 20_000  # 400 million steps if anything went quadratic


def fill(piece):
    return piece * (SIZE // len(piece) + 1)


def slow_inputs():
    pieces = [
        ".", " ", "-", "/", ":", "@", "(", ")", "[", "]", "t", "t,", "t·me/x ", "http://", "https://",
        "https://a", "https:// ", "tg:", "tg:a", "tg://", "tg:/", "ton://", "http", "@a", "@abcd", "@abcd@",
        "@abcd ", "a@b.c", "%2", "%2E", "%ff", "%C2", "&a=b", "?a", "a=&", "a" * 63 + ".", "a" * 64 + ".",
        "a" * 63 + "." + "a" * 64 + " ", "@" + "a" * 32 + " ", "x [.] ", "x . y . ", "a dot ", "ｅ。",
        "​.", "[a](", "[a](b", "<a href=", "<a href='x'>", "</a", "&#", "&amp;", "`*",
    ]  # fmt: skip
    inputs = [fill(p) for p in pieces]
    for head, run, tail in [
        ("t", " ", "x"), ("t . me", " ", "x"), ("t . me/a", " ", "/"), ("https://x.com/", ")", ""),
        ("https://x.com/", "(", ")"), ("x.com/", "]", ""), ("x.com/", ".", ""), ("x.com:", "1", ""),
        ("a", ".a", "-"), ("https://", "@", "t.me"), ("https://", "%2E", ""), ("https:", "/", "t.me/x"),
        ("https://t.me/x?", "a=b&", "start=1"), ("https://", "­", ".t.me"), ("https://", "ｔ。", "me/x"),
        ("[x](", "(", ")"), ("<a href=\"", "x", "\">y</a>"), ("x.com", "`", ""),
    ]:  # fmt: skip
        inputs.append(head + fill(run) + tail)
    return inputs


@pytest.mark.parametrize("fn", [tl.findings, lambda t: tl.findings_with(t, FindOptions().mentions(True)), tl.findings_markdown, tl.findings_html])
def test_pathological_inputs_stay_fast(fn):
    for text in slow_inputs():
        start = time.perf_counter()
        fn(text)
        took = time.perf_counter() - start
        assert took < 5, (text[:24], took)
