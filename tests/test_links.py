import time
from enum import Enum
from types import SimpleNamespace as NS

import pytest

import targa_links as tl


@pytest.mark.parametrize(
    "url, kind",
    [
        ("t.me/+AbCdEf123", "invite"),
        ("https://t.me/joinchat/XyZ", "invite"),
        ("tg://join?invite=abc", "invite"),
        ("t.me/addlist/abc", "folder"),
        ("tg://addlist?slug=abc", "folder"),
        ("t.me/some_bot?start=ref1", "bot"),
        ("t.me/somebot", "bot"),
        ("t.me/my_bot?startgroup&admin=delete_messages", "bot"),
        ("tg://resolve?domain=x_bot&start=1", "bot"),
        ("t.me/wallet/start?startapp=x", "mini_app"),
        ("t.me/app_bot?startapp", "mini_app"),
        ("tg://resolve?domain=app_bot&appname=game", "mini_app"),
        ("t.me/durov", "username"),
        ("telegram.me/durov", "username"),
        ("telegram.dog/durov", "username"),
        ("durov.t.me", "username"),
        ("https://www.t.me/durov", "username"),
        ("t.me/s/durov", "username"),
        ("tg:resolve?domain=durov", "username"),
        ("tg://user?id=42", "user"),
        ("t.me/durov/123", "message"),
        ("t.me/durov/s/5", "message"),
        ("t.me/c/123/45", "message"),
        ("tg://privatepost?channel=1&post=2", "message"),
        ("t.me/+15555550123", "phone"),
        ("tg://resolve?phone=15555550123", "phone"),
        ("t.me/proxy?server=1.2.3.4&port=443", "proxy"),
        ("t.me/socks?server=1.2.3.4", "proxy"),
        ("t.me/addstickers/pack", "telegram"),
        ("t.me/$invoice", "telegram"),
        ("t.me", "telegram"),
        ("https://telegram.org", "web"),
        ("https://example.com/t.me/durov", "web"),
        ("https://t.me.example.com/durov", "web"),
        ("mailto:anna@example.com", "web"),
    ],
)
def test_classify(url, kind):
    assert tl.classify(url) == kind


def test_find_links_in_plain_text():
    links = tl.find_links("Visit example.com/a, then t.me/durov (or https://x.com/p).")
    assert [link.url for link in links] == ["https://example.com/a", "https://t.me/durov", "https://x.com/p"]
    assert all(link.source == "text" for link in links)


@pytest.mark.parametrize("text", ["file.txt", "v1.2.3", "e.g. this", "anna@example.com", "user@example.com", "3.14"])
def test_not_links(text):
    assert [link for link in tl.find_links(text) if link.source == "text"] == []


def test_unicode_domain():
    assert [link.host for link in tl.find_links("сайт пример.рф")] == ["пример.рф"]


@pytest.mark.parametrize(
    "text",
    ["t . me/scam_demo_bot", "t[.]me/scam_demo_bot", "t(.)me/scam_demo_bot", "t dot me/scam_demo_bot", "t​.me/scam_demo_bot", "t․me / scam_demo_bot", "TELEGRAM . ME/scam_demo_bot"],
)
def test_spaced_telegram_links(text):
    links = tl.find_links(text)
    assert [(link.url, link.source, link.kind) for link in links] == [("https://t.me/scam_demo_bot", "spaced", "bot")]


def test_spaced_invite():
    (link,) = tl.find_links("join t . me/+AbCdEf")
    assert (link.kind, link.param, link.source) == ("invite", "AbCdEf", "spaced")


def test_mentions():
    links = tl.find_links("DM @helpdesk_bot or @durov, not anna@example.com or @abc")
    assert [(link.username, link.kind) for link in links] == [("helpdesk_bot", "bot"), ("durov", "username")]
    assert tl.find_links("DM @durov", mentions=False) == []


def test_extract_every_source():
    text = "Free gift t . me/+Secret, details here, write @gift_demo_bot or visit example.org"
    message = {
        "text": text,
        "entities": [
            {"type": "text_link", "offset": text.index("details"), "length": 7, "url": "https://evil.example/p"},
            {"type": "mention", "offset": text.index("@gift_demo_bot"), "length": 14},
            {"type": "url", "offset": text.index("example.org"), "length": 11},
        ],
        "reply_markup": {
            "inline_keyboard": [
                [{"text": "Claim", "url": "https://t.me/claim_demo_bot?start=x"}],
                [{"text": "Open", "web_app": {"url": "https://app.example"}}, {"text": "Log in", "login_url": {"url": "https://login.example"}}],
                [{"text": "Callback", "callback_data": "x"}],
            ]
        },
    }
    got = [(link.source, link.kind, link.url, link.label) for link in tl.extract(message)]
    assert got == [
        ("text", "web", "https://example.org", None),
        ("spaced", "invite", "https://t.me/+Secret", None),
        ("hidden", "web", "https://evil.example/p", "details"),
        ("mention", "bot", "https://t.me/gift_demo_bot", None),
        ("button", "bot", "https://t.me/claim_demo_bot?start=x", "Claim"),
        ("button", "mini_app", "https://app.example", "Open"),
        ("button", "web", "https://login.example", "Log in"),
    ]


def test_caption():
    links = tl.extract({"caption": "see t.me/durov", "caption_entities": [{"type": "url", "offset": 4, "length": 10}]})
    assert [(link.url, link.source) for link in links] == [("https://t.me/durov", "text")]


def test_deceptive_hidden_link():
    message = {"text": "Log in at telegram.org", "entities": [{"type": "text_link", "offset": 10, "length": 12, "url": "https://telegrarn.org/login"}]}
    (link,) = tl.extract(message)
    assert link.deceptive and link.label == "telegram.org" and link.source == "hidden"


def test_honest_hidden_link():
    message = {"text": "Our site telegram.org", "entities": [{"type": "text_link", "offset": 9, "length": 12, "url": "https://www.telegram.org/"}]}
    assert not tl.extract(message)[0].deceptive
    message = {"text": "click here", "entities": [{"type": "text_link", "offset": 0, "length": 10, "url": "https://example.com"}]}
    assert not tl.extract(message)[0].deceptive


def test_offsets_count_utf16_units():
    text = "😀😀 go t.me/durov"
    message = {"text": text, "entities": [{"type": "text_link", "offset": 5, "length": 2, "url": "https://example.com"}]}
    hidden = [link for link in tl.extract(message) if link.source == "hidden"]
    assert hidden[0].label == "go"


def test_text_mention_without_username():
    message = {"text": "ask Anna", "entities": [{"type": "text_mention", "offset": 4, "length": 4, "user": {"id": 42}}]}
    (link,) = tl.extract(message)
    assert (link.url, link.kind, link.source, link.label) == ("tg://user?id=42", "user", "mention", "Anna")


class EntityType(str, Enum):  # how some libraries type entity kinds
    TEXT_LINK = "text_link"


def test_objects_with_attributes():
    entity = NS(type=EntityType.TEXT_LINK, offset=0, length=4, url="https://t.me/+abc", user=None)
    button = NS(text="Go", url="https://t.me/durov", login_url=None, web_app=None)
    message = NS(text="here", entities=[entity], caption=None, caption_entities=None, reply_markup=NS(inline_keyboard=[[button]]))
    got = [(link.source, link.kind) for link in tl.extract(message)]
    assert got == [("hidden", "invite"), ("button", "username")]


def test_each_link_once_per_source():
    message = {"text": "t.me/durov t.me/durov", "entities": [{"type": "url", "offset": 0, "length": 10}, {"type": "url", "offset": 11, "length": 10}]}
    assert len(tl.extract(message)) == 1


def test_empty_message():
    assert tl.extract({}) == []
    assert tl.extract({"text": ""}) == []
    assert tl.find_links("") == []


# --- add_to_group_link ---------------------------------------------------------


def test_add_to_group_link():
    assert (
        tl.add_to_group_link("@my_bot", rights=["delete_messages", "restrict_members"], source="site")
        == "https://t.me/my_bot?startgroup=site&admin=delete_messages+restrict_members"
    )
    assert tl.add_to_group_link("my_bot") == "https://t.me/my_bot?startgroup"
    assert tl.add_to_group_link("my_bot", source="x-1_y") == "https://t.me/my_bot?startgroup=x-1_y"
    assert tl.add_to_group_link("my_bot", rights=["pin_messages"]) == "https://t.me/my_bot?startgroup&admin=pin_messages"


def test_add_to_channel_link():
    assert tl.add_to_group_link("my_bot", rights=["post_messages"], channel=True) == "https://t.me/my_bot?startchannel&admin=post_messages"
    with pytest.raises(ValueError):
        tl.add_to_group_link("my_bot", channel=True)
    with pytest.raises(ValueError):
        tl.add_to_group_link("my_bot", rights=["post_messages"], source="x", channel=True)


@pytest.mark.parametrize(
    "kwargs",
    [{"rights": ["ban_users"]}, {"source": "has space"}, {"source": "x" * 65}, {"source": ""}],
)
def test_add_to_group_link_rejects(kwargs):
    with pytest.raises(ValueError):
        tl.add_to_group_link("my_bot", **kwargs)


def test_add_to_group_link_bad_username():
    with pytest.raises(ValueError):
        tl.add_to_group_link("not a bot")


def test_built_link_reads_back_as_a_bot():
    url = tl.add_to_group_link("my_bot", rights=["delete_messages"], source="site")
    assert tl.classify(url) == "bot"


def test_admin_rights_are_unique():
    assert len(set(tl.ADMIN_RIGHTS)) == len(tl.ADMIN_RIGHTS) == 17


@pytest.mark.parametrize(
    "url, kind, host",
    [
        # Browsers read "\" as "/" in http(s) URLs: this opens evil.example.
        ("https://evil.example\\@t.me/durov", "web", "evil.example"),
        ("https://evil.example\\t.me/durov", "web", "evil.example"),
        # Hosts as a browser opens them: percent-decoded, fullwidth folded.
        ("https://t%2Eme/+AbCdEf", "invite", "t.me"),
        ("https://ｔ.ｍｅ/+AbCdEf", "invite", "t.me"),
        ("https://t。me/+AbCdEf", "invite", "t.me"),
        ("https://t.me。/durov", "username", "t.me"),
        # Missing or extra slashes after a special scheme still lead to the host.
        ("https:t.me/+AbCdEf", "invite", "t.me"),
        ("https:/t.me/+AbCdEf", "invite", "t.me"),
        ("https:\\\\t.me/+AbCdEf", "invite", "t.me"),
        # A backslash in the query is not a separator.
        ("https://evil.example/?x=\\@t.me", "web", "evil.example"),
        # Code points host parsing ignores, raw or percent-encoded.
        ("https://t\u00ad.me/+AbCdEf", "invite", "t.me"),
        ("https://t\u200b.me/durov", "username", "t.me"),
        ("https://t\u2060.me/durov", "username", "t.me"),
        ("https://t\ufe0f.me/durov", "username", "t.me"),
        ("https://t%C2%AD.me/+AbCdEf", "invite", "t.me"),
        ("https://t%E2%80%8B.me/durov", "username", "t.me"),
        # Tab and newlines are removed anywhere in the URL.
        ("https://\tt.me/durov", "username", "t.me"),
        ("https://t.\nme/+AbCdEf", "invite", "t.me"),
        ("ht\rtps://t.me/durov", "username", "t.me"),
        ("https://t.me/+Ab\tCdEf", "invite", "t.me"),
        # A zero width joiner is not ignored: browsers refuse this host.
        ("https://t\u200d.me/durov", "web", "t\u200d.me"),
    ],
)
def test_hosts_read_as_a_browser_does(url, kind, host):
    message = {"text": "Join", "reply_markup": {"inline_keyboard": [[{"text": "t.me/durov", "url": url}]]}}
    (link,) = tl.extract(message)
    assert (link.kind, link.host) == (kind, host)
    assert tl.classify(url) == kind


def test_backslash_link_with_telegram_label_is_deceptive():
    message = {"text": "hi", "reply_markup": {"inline_keyboard": [[{"text": "t.me/durov", "url": "https://evil.example\\@t.me/durov"}]]}}
    (link,) = tl.extract(message)
    assert link.deceptive


@pytest.mark.parametrize("text", ["tg:ıx", "tg:İx", "httpſ://t.me/durov_x"])
def test_only_ascii_letters_count_as_ascii(text):
    # re.IGNORECASE would let [A-Za-z] match these; the JavaScript port does not.
    assert [link for link in tl.find_links(text) if link.source != "spaced"] == []


def test_spaced_links_any_case():
    urls = [link.url for link in tl.find_links("T DOT ME/scam_demo_bot and Telegram . Dog/other_bot")]
    assert urls == ["https://t.me/scam_demo_bot", "https://t.me/other_bot"]


@pytest.mark.parametrize(
    "text",
    [
        "t" + " " * 1000 + "dot" + " " * 3000 + "x",
        "t" + " " * 4000 + "x",
        "telegram" + " " * 2000 + "[" + " " * 2000,
        "t . me" + " " * 4000 + "x",
    ],
)
def test_long_whitespace_runs_stay_fast(text):
    start = time.perf_counter()
    tl.find_links(text)
    assert time.perf_counter() - start < 0.5
