"""Replays the expected output of the Rust crate targa-links 0.2.0, recorded
for the lines of its tests, its corpora, its vectors and the targa-profile
corpora, and compares key for key (span offsets as UTF-8 bytes)."""

import gzip
import json
from pathlib import Path

import pytest

import targa_links as tl
from targa_finding import Confidence

CASES = json.loads(gzip.decompress((Path(__file__).parent / "parity.json.gz").read_bytes()).decode("utf-8"))["cases"]
MENTIONS = tl.FindOptions().mentions(True)
STRICT = tl.FindOptions().allow("example.com").allow("t.me").min_confidence(Confidence.MEDIUM)


def dicts(found):
    return [f.to_dict() for f in found]


@pytest.mark.parametrize("group", sorted({c["group"] for c in CASES}))
def test_same_output_as_rust(group):
    mismatches = []
    cases = [c for c in CASES if c["group"] == group]
    for case in cases:
        text = case["text"]
        got = {"findings": dicts(tl.findings(text))}
        for key, value in (
            ("mentions", dicts(tl.findings_with(text, MENTIONS))),
            ("strict", dicts(tl.findings_with(text, STRICT))),
            ("markdown", dicts(tl.findings_markdown(text))),
            ("html", dicts(tl.findings_html(text))),
        ):
            if case.get(key, case["findings"]) != value:
                mismatches.append((key, text))
        if case["findings"] != got["findings"]:
            mismatches.append(("findings", text))
        link = tl.app_link(text)
        shape = {
            "label": link.label, "url": link.url, "host": link.host, "handle_or_code": link.handle_or_code,
            "telegram": link.telegram, "reasons": [r.code for r in link.reasons],
        }  # fmt: skip
        if shape != case["app_link"]:
            mismatches.append(("app_link", text))
    assert len(cases) > 300 or group in ("innocent", "disguised")
    assert mismatches == []
