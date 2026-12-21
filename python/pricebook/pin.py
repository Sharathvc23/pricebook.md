"""The PRICEBOOK.md discovery file (SPEC.md §2): a front matter pin, then free Markdown."""

from __future__ import annotations

import re

from .canonical import MAX_BYTES
from .errors import PricebookError
from .schema import SPEC

_LINE = re.compile(r'([a-z][a-z0-9_]{0,63}): "([^"\\\x00-\x1f]{0,2048})"')
_URL = re.compile(r"https://[!-~]{1,2040}")
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")


def parse_pin(markdown: str | bytes) -> dict[str, str]:
    """Return ``{"url", "digest"}`` from the front matter of a PRICEBOOK.md, or raise.

    Give the bytes that were fetched. Text is accepted for callers that have already decoded
    the file and checked its size.
    """
    if isinstance(markdown, (bytes, bytearray)):
        if len(markdown) > MAX_BYTES:
            raise PricebookError("too_large")
        try:
            markdown = bytes(markdown).decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            raise PricebookError("invalid_utf8") from None
    lines = markdown.replace("\r\n", "\n").split("\n")
    if not lines or lines[0] != "---":
        raise PricebookError("pin_invalid", "no front matter")
    fields: dict[str, str] = {}
    for line in lines[1:]:
        if line == "---":
            break
        match = _LINE.fullmatch(line)
        if match is None or match.group(1) in fields:
            raise PricebookError("pin_invalid", "bad front matter line")
        fields[match.group(1)] = match.group(2)
    else:
        raise PricebookError("pin_invalid", "front matter is not closed")
    if "pricebook_spec" not in fields:
        raise PricebookError("pin_invalid", "missing pricebook_spec")
    if fields["pricebook_spec"] != SPEC:
        raise PricebookError("unsupported_spec", fields["pricebook_spec"][:64])
    url = fields.get("pricebook_url", "")
    pinned = fields.get("pricebook_digest", "")
    if _URL.fullmatch(url) is None or _DIGEST.fullmatch(pinned) is None:
        raise PricebookError("pin_invalid", "bad pricebook_url or pricebook_digest")
    return {"url": url, "digest": pinned}
