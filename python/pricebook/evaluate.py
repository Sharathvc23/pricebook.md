"""Pure quote evaluation (SPEC.md §8).

``evaluate(pricebook, request)`` reads no clock, opens no socket and keeps no state. The same
two inputs give the same receipt, byte for byte, in every conforming implementation. All
arithmetic is over non-negative integers; the only rounding is half-up, once per line gross and
once per line discount. A line never nets below its item's ``minimum_charge``.
"""

from __future__ import annotations

from typing import Any

from .canonical import digest
from .schema import SPEC, format_time, has_profile, parse_time, validate_pricebook, validate_request

AMOUNT_LIMIT = 10**30 - 1


class _Reject(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def round_half_up(numerator: int, denominator: int) -> int:
    """Round the non-negative rational ``numerator / denominator`` to the nearest integer, ties up."""
    return (2 * numerator + denominator) // (2 * denominator)


def _gross(item: dict[str, Any], line: dict[str, Any], mode: str, usage: bool, out: dict[str, Any]) -> int:
    model = item["model"]
    quantity = int(line["quantity"])
    if "prior_quantity" in line and (not usage or model != "graduated"):
        raise _Reject("prior_quantity_not_applicable")
    if model == "fixed":
        if quantity != 1:
            raise _Reject("invalid_quantity")
        if "period" in item:
            out["period"] = item["period"]
        return int(item["amount"])
    if model == "volume" and mode == "cap":
        raise _Reject("cap_unavailable")

    billable = max(quantity, int(item.get("minimum_quantity", "0")))
    per = int(item["per"])
    out["billable_quantity"] = str(billable)
    out["per"] = item["per"]
    numerator = 0
    if model == "per_unit":
        numerator = billable * int(item["amount"])
    else:
        bands = item["bands"]
        trace: list[dict[str, Any]] = []
        last = bands[-1]["up_to"]
        if model == "graduated":
            start = int(line.get("prior_quantity", "0"))
            end = start + billable
            if usage:
                out["prior_quantity"] = str(start)
            if last is not None and end > int(last):
                raise _Reject("quantity_out_of_range")
            lower = 0
            for index, band in enumerate(bands):
                upper = end if band["up_to"] is None else int(band["up_to"])
                units = min(end, upper) - max(start, lower)
                if units > 0:
                    numerator += units * int(band["amount"])
                    trace.append({"band": index + 1, "quantity": str(units), "amount": band["amount"]})
                lower = upper
        elif billable > 0:
            if last is not None and billable > int(last):
                raise _Reject("quantity_out_of_range")
            for index, band in enumerate(bands):
                if band["up_to"] is None or billable <= int(band["up_to"]):
                    numerator = billable * int(band["amount"])
                    trace.append({"band": index + 1, "quantity": str(billable), "amount": band["amount"]})
                    break
        out["bands"] = trace

    gross = round_half_up(numerator, per)
    if "minimum_charge" in item:
        gross = max(gross, int(item["minimum_charge"]))
    if "maximum_charge" in item:
        gross = min(gross, int(item["maximum_charge"]))
    if gross > AMOUNT_LIMIT:
        raise _Reject("amount_overflow")
    return gross


def evaluate(pricebook: dict[str, Any], request: dict[str, Any]) -> dict[str, Any]:
    """Evaluate ``request`` against a pricebook body and return the quote receipt.

    Raises :class:`~pricebook.errors.PricebookError` (``schema_invalid``, ``unsupported_spec`` or
    ``request_invalid``) when an input is not well formed; no receipt exists in that case. Every
    other outcome, including refusal, is a receipt.
    """
    validate_pricebook(pricebook)
    validate_request(request)
    pricebook_digest = digest(pricebook)
    request_digest = digest(request)

    def rejected(reason: str) -> dict[str, Any]:
        return {
            "spec": SPEC,
            "outcome": "rejected",
            "reason": reason,
            "pricebook_digest": pricebook_digest,
            "request_digest": request_digest,
            "evaluated_at": request["evaluated_at"],
            "nonce": request["nonce"],
        }

    if request["pricebook_digest"] != pricebook_digest:
        return rejected("pricebook_mismatch")
    if request["asset"] != pricebook["asset"]["code"]:
        return rejected("asset_mismatch")
    now = parse_time(request["evaluated_at"])
    if now < parse_time(pricebook["valid_from"]):
        return rejected("not_yet_valid")
    if now >= parse_time(pricebook["valid_until"]):
        return rejected("expired")

    offered = {entitlement["id"]: entitlement for entitlement in pricebook.get("entitlements", [])}
    claimed: dict[str, dict[str, Any]] = {}
    for claim in request.get("entitlements", []):
        if claim["id"] not in offered:
            return rejected("unknown_entitlement")
        if claim["id"] in claimed:
            return rejected("duplicate_entitlement")
        claimed[claim["id"]] = offered[claim["id"]]

    items = {item["id"]: item for item in pricebook["items"]}
    usage = has_profile(pricebook, "usage")
    seen: set[str] = set()
    lines: list[dict[str, Any]] = []
    total = 0
    for line in request["lines"]:
        item = items.get(line["item"])
        if item is None:
            return rejected("unknown_item")
        if line["item"] in seen:
            return rejected("duplicate_item")
        seen.add(line["item"])
        out: dict[str, Any] = {"item": item["id"], "model": item["model"], "quantity": line["quantity"]}
        try:
            gross = _gross(item, line, request["mode"], usage, out)
        except _Reject as exc:
            return rejected(exc.reason)
        best: dict[str, Any] | None = None
        for entitlement_id in sorted(claimed):
            entitlement = claimed[entitlement_id]
            if item["id"] in entitlement["items"] and (best is None or entitlement["discount_bps"] > best["discount_bps"]):
                best = entitlement
        discount_bps = best["discount_bps"] if best else 0
        discount = round_half_up(gross * discount_bps, 10000)
        if "minimum_charge" in item and gross - discount < int(item["minimum_charge"]):
            # SPEC.md 8.4: no line nets below its minimum charge. gross >= minimum_charge, so discount >= 0.
            discount = gross - int(item["minimum_charge"])
        if best:
            out["entitlement"] = best["id"]
        out["gross"] = str(gross)
        out["discount_bps"] = discount_bps
        out["discount"] = str(discount)
        out["net"] = str(gross - discount)
        total += gross - discount
        lines.append(out)
    if total > AMOUNT_LIMIT:
        return rejected("amount_overflow")

    return {
        "spec": SPEC,
        "outcome": "quoted",
        "reason": "ok",
        "pricebook_digest": pricebook_digest,
        "request_digest": request_digest,
        "seller_origin": pricebook["seller"]["origin"],
        "serial": pricebook["serial"],
        "asset": dict(pricebook["asset"]),
        "mode": request["mode"],
        "evaluated_at": request["evaluated_at"],
        "expires_at": format_time(now + pricebook["quote_ttl_seconds"]),
        "nonce": request["nonce"],
        "lines": lines,
        "total": str(total),
    }
