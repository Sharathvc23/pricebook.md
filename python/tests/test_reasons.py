"""The reason catalog covers exactly the codes SPEC.md registers, and docs/REASONS.md is current."""

import re

from conftest import ROOT

from pricebook.reasons import REASONS, render_reasons_markdown


def registered_codes() -> set[str]:
    spec = (ROOT / "SPEC.md").read_text(encoding="utf-8")
    section = spec.split("## 14. Reason codes", 1)[1].split("\n## ", 1)[0]
    return set(re.findall(r"`([a-z0-9_]+)`", section))


def test_every_registered_code_is_explained_and_nothing_else():
    assert set(REASONS) == registered_codes()


def test_every_code_the_vectors_use_is_explained():
    used = set()
    for path in (ROOT / "vectors").glob("*.json"):
        used |= set(re.findall(r'"reason": "([a-z0-9_]+)"', path.read_text(encoding="utf-8")))
    assert used and used <= set(REASONS)


def test_docs_reasons_md_is_generated_from_the_catalogue():
    assert (ROOT / "docs" / "REASONS.md").read_text(encoding="utf-8") == render_reasons_markdown(), "run: pricebook explain --markdown > docs/REASONS.md"
