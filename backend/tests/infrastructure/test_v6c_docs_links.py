"""Relative links in the V6C documents must resolve to files that exist (offline; http(s) links are not followed)."""

import re
from pathlib import Path
from urllib.parse import unquote

import pytest

ROOT = Path(__file__).resolve().parents[3]
DOCS = [
    "README.md", "CHANGELOG.md",
    "backend/docs/KNOWN_LIMITATIONS.md", "backend/docs/RELEASE_HYGIENE.md",
    "backend/docs/WEBSITE_IDENTITY_BENCHMARK.md", "backend/docs/OPS_MEASUREMENTS.md", "backend/discovery_eval/README.md",
]
LINK = re.compile(r"(?<!\!)\[[^\]]*\]\(([^)\s]+)\)")


@pytest.mark.parametrize("doc", DOCS)
def test_relative_links_resolve(doc):
    path = ROOT / doc
    assert path.is_file(), f"{doc} is missing"
    bad = []
    for target in LINK.findall(path.read_text(encoding="utf-8")):
        if target.startswith(("http://", "https://", "mailto:", "#")):
            continue
        file_part = unquote(target.split("#", 1)[0])
        if file_part and not (path.parent / file_part).exists():
            bad.append(target)
    assert not bad, f"{doc}: broken relative links {bad}"
