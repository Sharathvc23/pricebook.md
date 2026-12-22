"""Check the prior usage a receipt assumed against the seller's figure (SPEC.md 9.6).

A graduated price depends on how much the buyer has already used, and the buyer states that
number itself. Recomputing a receipt cannot tell whether it was true. This takes the
seller's figure for each graduated item and prices the request again with it: a line passes
when its net comes out the same, whichever number the buyer wrote.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any

from .errors import PricebookError, ToolError
from .evaluate import evaluate


def check_prior_usage(pricebook: dict[str, Any], request: dict[str, Any], receipt: dict[str, Any], recorded: Mapping[str, int | str]) -> list[dict[str, Any]]:
    """Step 6 of SPEC.md 9.3 for the graduated items in ``recorded``.

    ``recorded`` maps an item id to the seller's figure for the buyer's prior usage of it: the
    usage just before the seller accepts this receipt, not counting the receipt itself (the
    seller's record holds 0 for an item it has no receipts for, and the caller passes that 0).
    ``receipt`` is the receipt of ``request``, already recomputed.

    Returns one entry per graduated line whose item is in ``recorded``, in receipt order, with
    ``passes`` true when the line's net is unchanged. If the figures make the request
    unpriceable, every entry fails and carries the reason under ``rejected``: step 6 fails
    the receipt as a whole. Graduated lines whose item the caller gave no figure for are not
    in the result; their check is still to do.
    """
    if receipt.get("outcome") != "quoted":
        raise ToolError("only a quoted receipt has prices to check")
    if "usage" not in pricebook.get("profiles", []):
        raise ToolError("this pricebook does not count usage, so there is no prior usage to check", "its tiers apply within one order (SPEC.md 4.9)")
    graduated = {line["item"] for line in receipt["lines"] if line["model"] == "graduated"}
    for item in recorded:
        if item not in graduated:
            raise ToolError(f"`{item}` is not a graduated line of this receipt", "prior usage only matters for graduated items")
    figures = {item: _figure(value, item) for item, value in recorded.items()}
    again = copy.deepcopy(request)
    for line in again["lines"]:
        if line["item"] in figures:
            line["prior_quantity"] = figures[line["item"]]
    try:
        repriced = evaluate(pricebook, again)
    except PricebookError as exc:  # a figure too large to be a quantity (SPEC.md 9.6)
        repriced = {"outcome": "rejected", "reason": exc.reason, "lines": []}
    nets = {line["item"]: line["net"] for line in repriced["lines"]} if repriced["outcome"] == "quoted" else {}
    out = []
    for line in receipt["lines"]:
        if line["item"] not in figures:
            continue
        entry = {
            "item": line["item"],
            "stated": line["prior_quantity"],
            "recorded": figures[line["item"]],
            "net": line["net"],
            "net_at_recorded": nets.get(line["item"]),
            "passes": nets.get(line["item"]) == line["net"],
        }
        if repriced["outcome"] != "quoted":
            entry["rejected"] = repriced["reason"]
        out.append(entry)
    return out


def _figure(value: int | str, item: str) -> str:
    """A whole number of units, of any size: one too large for a request fails the check, not the call."""
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ToolError(f"prior usage of `{item}`: a whole number is needed", "pass an int or a string of digits")
    text = str(value)
    if not text.isascii() or not text.isdigit() or (len(text) > 1 and text[0] == "0"):
        raise ToolError(f"prior usage of `{item}`: `{text}` is not a whole number of units", "prior usage is whole and not negative")
    return text
