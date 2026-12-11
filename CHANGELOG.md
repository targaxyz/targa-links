# Changelog

All notable changes to this package. Versions follow [semantic versioning](https://semver.org).

## 0.2.0 (2026-12-11)

- findings(text) and findings_with(text, options): every link in plain text from any platform as a targa_finding.Finding, including defanged, spaced-out, "dot", dot look-alike, fullwidth and invisible-character links, labelled with the app and form (whatsapp_invite, telegram_bot, discord_invite, ...), with confidence and reasons; the same output as the Rust crate targa-links 0.2.0
- FindOptions: allow list, plain, schemeless, disguised, mentions, min_confidence
- app_link(url), app_links(text), app_links_with(text, options), AppLink, FORMS, apps()
- findings_markdown and findings_html: links behind words, with label_mismatch
- is_deceptive(label_text, url)
- Depends on targa-finding; extract, find_links, classify and add_to_group_link are unchanged

## 0.1.2 (2026-12-10)

- Drop code points that host parsing ignores, and tabs and newlines
- Linear spaced-link matching
- Hosts read as a browser reads them

## 0.1.1 (2026-12-08)

- ASCII digits for phone numbers, message ids and ports
- README bot example

## 0.1.0 (2026-12-08)

- targa-links 0.1.0: every link in a Telegram message, link kinds, add-to-group links
