# targa-links

[![Tests](https://github.com/targaxyz/targa-links-py/actions/workflows/test.yml/badge.svg)](https://github.com/targaxyz/targa-links-py/actions/workflows/test.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)](https://github.com/targaxyz/targa-links-py)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

Find every link in a Telegram message, including the hidden ones, in Python.
Since 0.2, also every link in a message on any platform, disguised or not,
with the app it leads to.

Spam rarely shows its link plainly. It sits behind innocent words, on an
inline button, in an @mention, or broken up as "t . me/+AbC" so Telegram does
not make it clickable and a link filter does not see it. This library reads a
Bot API message and returns every link with what it is and where it was:

- **Every place a link hides**: links in the text, links behind words
  (`text_link` entities), inline buttons (URL, login and web app buttons),
  @mentions, and spaced-out Telegram links ("t . me/x", "t[.]me/x", "t dot me/x").
- **What each link is**: `invite`, `folder`, `bot`, `mini_app`, `username`,
  `user`, `message`, `phone`, `proxy`, `telegram` or `web`, for `t.me`,
  `telegram.me`, `telegram.dog`, `<name>.t.me` and `tg://` links.
- **Deceptive labels**: words that read as one link but lead to another
  ("telegram.org" pointing at "telegrarn.org").
- **Add-to-group links**: build the link that adds your bot to a group with
  the admin rights it needs and a tag that tells you where the add came from.

One dependency ([targa-finding](https://github.com/targaxyz/targa-finding-py),
the result type the Targa tools share), Python 3.10 and up, fully typed. Works with the JSON from
the Bot API and with aiogram and python-telegram-bot message objects. A
JavaScript port with the same behaviour: [targa-links-js](https://github.com/targaxyz/targa-links-js).

## Install

```sh
pip install targa-links
```

## Example

```python
import targa_links as tl

message = {  # a Bot API Message; aiogram and python-telegram-bot objects work too
    "text": "Free gift: t . me/+Secret, details here",
    "entities": [{"type": "text_link", "offset": 27, "length": 7, "url": "https://evil.example"}],
    "reply_markup": {"inline_keyboard": [[{"text": "Claim", "url": "https://t.me/claim_bot?start=x"}]]},
}
for link in tl.extract(message):
    print(link.source, link.kind, link.url)
# spaced invite https://t.me/+Secret
# hidden web https://evil.example
# button bot https://t.me/claim_bot?start=x

tl.classify("t.me/addlist/abc")   # 'folder'
tl.add_to_group_link("my_bot", rights=["delete_messages", "restrict_members"], source="site")
# 'https://t.me/my_bot?startgroup=site&admin=delete_messages+restrict_members'
```

## API

| Function | What it returns |
|---|---|
| `extract(message, *, mentions=True)` | Every `Link` in a Bot API message (dict or object): text or caption, entities, spaced-out links, inline buttons. |
| `find_links(text, *, mentions=True)` | Links in plain text: shown links, spaced-out Telegram links, @mentions. |
| `classify(url)` | What a URL points to, one of `KINDS`. |
| `add_to_group_link(bot, *, rights=(), source=None, channel=False)` | The `t.me/<bot>?startgroup=…&admin=…` link. Raises `ValueError` on an unknown right or a bad source tag. |
| `Link` | `url`, `kind`, `source`, `host`, `username`, `param` (invite hash, folder slug or start parameter), `label` (the words shown instead), `deceptive`. |
| `KINDS`, `SOURCES`, `ADMIN_RIGHTS` | The possible kinds, sources and admin right names. |

`source` is `"text"` (shown in the text), `"spaced"` (a Telegram link broken
up so it is not clickable), `"hidden"` (behind other words), `"mention"` or
`"button"`.

## Any platform: findings

`findings(text)` reads plain text from any chat app, dating app, job board or
marketplace and returns one `Finding` per link, in order: the same results as
the Rust crate [targa-links](https://github.com/targaxyz/targa-links-rs),
field for field.

```python
import targa_links as tl

text = "Écrivez-nous: wa . me/15551234567 ou hxxps://discord[.]gg/AbCd, сайт ｅｘａｍｐｌｅ．ｃｏｍ"
for f in tl.findings(text):
    print(f.label, f.value, f.confidence, text[f.span.start:f.span.end])
# whatsapp_message https://wa.me/15551234567 high wa . me/15551234567
# discord_invite https://discord.gg/AbCd high hxxps://discord[.]gg/AbCd
# web https://example.com medium ｅｘａｍｐｌｅ．ｃｏｍ

tl.app_link("https://chat.whatsapp.com/AbC").handle_or_code   # 'AbC'
tl.findings("Fixed in main.rs, see report.pdf (v1.2.3), e.g. at 3.14")  # []
```

| Field | What it holds |
|---|---|
| `kind` | Always `FindingKind.LINK`. |
| `label` | The app and what the link does there, such as `whatsapp_invite`, `telegram_bot`, `discord_invite`, `signal_message`; `web` for any other website. Forms: `invite`, `profile`, `message`, `bot`, `web`. |
| `value` | The link as a normal absolute URL, however it was written. |
| `span` | Where it sits: `span.start`/`span.end` in code points (`text[span.start:span.end]`), plus UTF-8 and UTF-16 offsets. |
| `confidence` | How sure the scanner is that this is a link: `HIGH`, `MEDIUM` or `LOW`. |
| `reasons` | How it was written: `plain`, `no_scheme`, `defanged` (`hxxp`, `[.]`), `spaced`, `dot_as_word`, `dot_lookalike`, `fullwidth`, `invisible_characters`; what stands out: `shortener`, `punycode_host`, `ip_host`, `credentials_in_url`; why it may not be a link: `uncommon_tld`, `product_name`, `code_name`, `missing_space`; `mention`, `behind_text`, `label_mismatch`. |

Apps: WhatsApp, Telegram, Discord, Signal, LINE, Messenger, Instagram,
WeChat, Snapchat, Viber, Skype, Zoom, Google Meet, Microsoft Teams, Slack,
KakaoTalk, Threema, QQ and VK (`tl.apps()`).

| Function | What it returns |
|---|---|
| `findings(text)` | Every link as a `Finding`, default options. |
| `findings_with(text, options)` | The same, read as `FindOptions` say. |
| `findings_markdown(text, options=FindOptions())` | Also the targets of `[words](url)` and `![alt](url)`, spanning the whole construct, with `behind_text` and, when the words read as another link, `label_mismatch`. |
| `findings_html(text, options=FindOptions())` | Also the `href` of each `<a>`, the same way. A reader for message markup, not an HTML parser. |
| `app_links(text)`, `app_links_with(text, options)` | The same links as `AppLink`: `app`, `form`, `url`, `host`, `handle_or_code`, `telegram`, `span`, `confidence`, `reasons`, `label`. |
| `app_link(url)` | What one URL leads to, as an `AppLink`. |
| `is_deceptive(label_text, url)` | True when the words shown read as a different link than the target. |

### Options

`FindOptions` is frozen; each method returns a new one:

```python
options = (
    tl.FindOptions()
    .allow("myapp.example")              # your own hosts and their subdomains; "t.me" covers telegram.me too
    .min_confidence(tl.Confidence.MEDIUM)  # default LOW reports everything
    .mentions(True)                      # @usernames as Telegram links (off by default)
)
tl.findings_with("see help.myapp.example/faq", options)   # []
```

`.plain(False)`, `.schemeless(False)` and `.disguised(False)` leave out links
written in full, without a scheme, or disguised.

### Limits of findings

- Plain text: the work grows in step with the length of the text, whatever
  it holds (no regular expression runs on it). Markdown targets and HTML
  tags are read up to 2,048 bytes, titles up to 512, the words of an `<a>`
  up to 4,096; a host name longer than 253 bytes is not looked up.
- A bare name counts when it ends in a real top-level domain and the rules in
  "What counts as a link" of the Rust crate's README hold; honest text that
  ends like a domain ("yes.no", "main.rs") is reported at `LOW` or not at all.
- Letters are compared with Python's own Unicode tables (`unicodedata`), so
  a character newer than your Python's Unicode version may be read
  differently from the Rust crate.

## In a Telegram bot

Delete messages that carry an invite, a folder, a proxy or a deceptive link.
With [aiogram](https://aiogram.dev):

```python
import targa_links as tl
from aiogram import Router

router = Router()
RISKY = {"invite", "folder", "proxy"}

@router.message()
async def screen(message):
    if any(link.kind in RISKY or link.deceptive for link in tl.extract(message)):
        await message.delete()
```

To add your bot to groups with the rights it needs, put the built link
behind your "Add to group" button. Once the bot is added, the group receives
a message `/start@my_bot site`, so the bot learns where the add came from.

## Limits

- It finds and labels links; it does not know whether a site or account is
  safe. You decide what to allow.
- `kind` is read from the link alone. "bot" from a username ending in "bot"
  is a strong hint (Telegram requires it of bot usernames), but only the Bot
  API can tell whether an account really is a bot.
- A bare domain in plain text counts as a link when it ends in a real
  top-level domain (IANA list, bundled). File names whose extension is also a
  country domain, such as "readme.md", count too, as Telegram does.
- Spaced-out detection covers Telegram links only ("t . me", "telegram . me"),
  with dots, brackets, "dot" and common dot look-alikes. Words split across
  messages, links inside images or QR codes, and links written out in other
  scripts are out of scope; for disguised letters see
  [targa-unmask](https://github.com/targaxyz/targa-unmask).
- Message objects are read by attribute or key name. Other shapes (TDLib,
  Telethon/Pyrogram MTProto objects) are not supported.
- `add_to_group_link` checks names and formats only; Telegram decides what
  the person adding the bot may grant.

## Alternatives

- [URLExtract](https://pypi.org/project/urlextract/): finds URLs in any text
  by locating top-level domains. Choose it for general text that is not a
  Telegram message.
- python-telegram-bot's
  [`Message.parse_entities`](https://docs.python-telegram-bot.org/en/stable/telegram.message.html#telegram.Message.parse_entities)
  and aiogram's `MessageEntity.extract_from`: return the text of each entity
  with the correct UTF-16 offsets. Enough when you only need the links
  Telegram itself marked.
- This library: adds buttons, spaced-out links, link kinds, deceptive
  labels and the add-to-group builder, with no dependencies.

## Data files

`src/targa_links/tlds.json` is IANA's list of top-level domains
(`python scripts/update_tlds.py` refreshes it). `apps.json` (link shapes per
app) and `hosts.json` (link shorteners and the top-level domains read with
more or less caution) are the Rust crate's data files, copied unchanged. Link formats follow
Telegram's [deep link documentation](https://core.telegram.org/api/links).

## Development

```sh
python -m venv .venv
.venv/bin/pip install -e '.[test]'
.venv/bin/pytest
```

## License

MIT, see [LICENSE](LICENSE).

Made by [Targa](https://targa.dev), the Telegram anti-spam bot that protects whole groups.
