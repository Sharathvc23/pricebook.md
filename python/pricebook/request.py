"""Build a quote request without writing JSON by hand (SPEC.md section 7).

A request is small, but it has four things that are easy to get wrong: the digest of the
pricebook it is for, a timestamp in exactly one format, a nonce, and quantities written as
strings. ``build_request`` fills those in from a verified pricebook body.
"""

from __future__ import annotations

import secrets
import time
from collections.abc import Iterable, Mapping
from typing import Any

from .canonical import digest
from .errors import ToolError
from .reasons import closest
from .schema import SPEC, format_time, validate_pricebook, validate_request

Lines = Mapping[str, "int | str"] | Iterable[tuple[str, "int | str"]]


def _quantity(value: Any, what: str) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ToolError(f"{what}: a quantity is a whole number", "pass an int, or a string of digits for very large values")
    text = str(value)
    if not text.isascii() or not text.isdigit() or (len(text) > 1 and text[0] == "0") or len(text) > 18:
        raise ToolError(f"{what}: `{text}` is not a quantity", "quantities are whole, not negative, and at most 18 digits")
    return text


def build_request(
    pricebook: dict[str, Any],
    lines: Lines,
    *,
    mode: str = "final",
    claims: Mapping[str, str] | None = None,
    prior: Mapping[str, int | str] | None = None,
    evaluated_at: int | str | None = None,
    nonce: str | None = None,
) -> dict[str, Any]:
    """Return a quote request for ``lines`` against a verified pricebook body.

    ``lines`` maps item id to quantity, for example ``{"api.call": 2500}``. ``prior`` maps item
    id to the buyer's prior usage this period (SPEC.md 8.3), for graduated items. ``claims`` maps
    entitlement id to the digest of the evidence for it: include a claim only if you have
    checked that evidence (SPEC.md section 8.4). ``evaluated_at`` defaults to the current time
    and ``nonce`` to a fresh random value.

    An item or entitlement the pricebook does not have raises :class:`ToolError` here, with a
    suggestion, instead of becoming a rejected receipt later.
    """
    validate_pricebook(pricebook)
    items = {item["id"] for item in pricebook["items"]}
    offered = {entitlement["id"] for entitlement in pricebook.get("entitlements", [])}
    pairs = list(lines.items()) if isinstance(lines, Mapping) else list(lines)
    if not pairs:
        raise ToolError("a request needs at least one line", "pass the items to buy, for example {'api.call': 1000}")
    prior = dict(prior or {})
    out_lines = []
    for item, quantity in pairs:
        if item not in items:
            guess = closest(str(item), items)
            raise ToolError(f"the pricebook has no item `{item}`", f"did you mean `{guess}`?" if guess else "it has: " + ", ".join(sorted(items)))
        line = {"item": item, "quantity": _quantity(quantity, f"item `{item}`")}
        if item in prior:
            if "usage" not in pricebook.get("profiles", []):
                raise ToolError(
                    f"prior usage was given for `{item}`, but this pricebook does not count usage",
                    "its tiers apply within one order; prior usage needs a pricebook with the usage profile (SPEC.md 4.9)",
                )
            line["prior_quantity"] = _quantity(prior.pop(item), f"prior quantity of `{item}`")
        out_lines.append(line)
    if prior:
        raise ToolError(f"prior usage was given for `{next(iter(prior))}`, which is not on the order")
    if evaluated_at is None:
        evaluated_at = int(time.time())
    request: dict[str, Any] = {
        "spec": SPEC,
        "pricebook_digest": digest(pricebook),
        "asset": pricebook["asset"]["code"],
        "evaluated_at": format_time(evaluated_at) if isinstance(evaluated_at, int) else evaluated_at,
        "nonce": secrets.token_urlsafe(16) if nonce is None else nonce,
        "mode": mode,
        "lines": out_lines,
    }
    if claims:
        for claim in claims:
            if claim not in offered:
                guess = closest(str(claim), offered)
                raise ToolError(f"the pricebook offers no entitlement `{claim}`", f"did you mean `{guess}`?" if guess else "")
        request["entitlements"] = [{"id": claim, "proof_digest": proof} for claim, proof in claims.items()]
    validate_request(request)
    return request
