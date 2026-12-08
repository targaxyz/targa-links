#!/usr/bin/env python3
"""Rebuild src/targa_links/tlds.json from IANA's list of top-level domains.

    python scripts/update_tlds.py

Bare domains in plain text ("example.com") are only taken as links when they
end in a real top-level domain, so "file.txt" or "v1.2" are not. Internationalized
TLDs are stored both as punycode ("xn--p1ai") and in Unicode ("рф").
The JavaScript port builds its copy from this same file.
"""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path

URL = "https://data.iana.org/TLD/tlds-alpha-by-domain.txt"
OUT = Path(__file__).resolve().parent.parent / "src" / "targa_links" / "tlds.json"


def main() -> None:
    req = urllib.request.Request(URL, headers={"User-Agent": "targa-links-update"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        text = resp.read().decode("ascii")
    header = text.splitlines()[0].lstrip("# ").strip()
    tlds = set()
    for line in text.splitlines():
        line = line.strip().lower()
        if not line or line.startswith("#"):
            continue
        tlds.add(line)
        if line.startswith("xn--"):
            tlds.add(line[4:].encode("ascii").decode("punycode"))
    OUT.write_text(json.dumps({"source": header, "tlds": sorted(tlds)}, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {OUT}: {len(tlds)} names ({header})")


if __name__ == "__main__":
    main()
