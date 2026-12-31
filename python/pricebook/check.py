"""Check a quote receipt against a signed pricebook and request (SPEC.md §9.3).

A receipt has no signature of its own; it is checked by verifying the pricebook, recomputing
the receipt from the request, checking the quote's lifetime, verifying any claimed
entitlements, and (for usage receipts) checking prior usage against the seller's record.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from typing import Any

from .canonical import MAX_RECEIPT_BYTES, canonicalize, digest, strict_parse
from .errors import PricebookError, ToolError
from .evaluate import evaluate
from .prior import check_prior_usage
from .schema import format_time, parse_time
from .verify import verify_file

CLOCK_ALLOWANCE_SECONDS = 60

EntitlementVerifier = Callable[[str, str, dict[str, Any]], bool]
PriorLookup = Callable[[list[str]], Mapping[str, int | str]]


def _parse_now(value: int | str | None) -> int:
    if value is None:
        return int(time.time())
    if isinstance(value, bool):
        raise ToolError("`now` must be an epoch integer or a UTC timestamp (YYYY-MM-DDTHH:MM:SSZ)")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return parse_time(value)
        except ValueError as exc:
            raise ToolError(f"`{value}` is not a UTC timestamp", "use YYYY-MM-DDTHH:MM:SSZ") from exc
    raise ToolError("`now` must be an epoch integer or a UTC timestamp (YYYY-MM-DDTHH:MM:SSZ)")


def _matches_receipt(claimed: bytes | bytearray | Mapping[str, Any] | str, expected_bytes: bytes, expected_digest: str) -> bool:
    """SPEC.md 9.3 step 3: compare canonical bytes, a parsed receipt, or a receipt digest."""
    if isinstance(claimed, str):
        return claimed == expected_digest
    if isinstance(claimed, (bytes, bytearray)):
        raw = bytes(claimed)
        if raw.rstrip(b"\r\n") == expected_bytes:
            return True
        try:
            return canonicalize(strict_parse(raw, max_bytes=MAX_RECEIPT_BYTES)) == expected_bytes
        except PricebookError:
            return False
    if isinstance(claimed, Mapping):
        try:
            return canonicalize(dict(claimed)) == expected_bytes
        except PricebookError:
            return False
    raise ToolError("receipt must be bytes, a mapping, or a sha256 digest string")


def check_receipt(
    file: bytes | bytearray,
    keys: Any,
    request: bytes | bytearray | Mapping[str, Any],
    receipt: bytes | bytearray | Mapping[str, Any] | str,
    *,
    origin: str | None = None,
    book: str | None = None,
    pin: str | None = None,
    now: int | str | None = None,
    historical: bool = False,
    clock_allowance: int = CLOCK_ALLOWANCE_SECONDS,
    prior: Mapping[str, int | str] | PriorLookup | None = None,
    verify_entitlement: EntitlementVerifier | None = None,
) -> dict[str, Any]:
    """Run SPEC.md section 9.3 steps 1 to 6 on a receipt.

    ``file`` is the signed pricebook file bytes. ``keys`` is the seller's JWK Set (bytes or
    parsed dict). ``request`` is the quote request (bytes or parsed mapping). ``receipt`` is
    the claimed receipt as canonical/JSON bytes, a parsed mapping, or its ``sha256:...``
    digest string.

    Step 1 failures return ``{"result": "failed", "failed_step": 1, "reason": ...}``.
    Step 2 failures (malformed or invalid ``request``) raise :class:`PricebookError`.
    Steps 3 to 6 return a dict whose ``result`` is ``"holds"``, ``"incomplete"`` or
    ``"failed"`` (with ``failed_step`` and ``problem`` on failure, and ``receipt`` holding the
    recomputed receipt object).
    """
    verified = verify_file(bytes(file), keys, pin, origin, book)
    if verified["result"] != "verified":
        return {"result": "failed", "failed_step": 1, "reason": verified["reason"]}

    body = verified["pricebook"]
    req_obj: dict[str, Any] = strict_parse(bytes(request)) if isinstance(request, (bytes, bytearray)) else dict(request)
    computed = evaluate(body, req_obj)
    expected = canonicalize(computed)
    receipt_digest = digest(computed)
    recomputes = _matches_receipt(receipt, expected, receipt_digest)

    out: dict[str, Any] = {
        "recomputes": recomputes,
        "receipt_digest": receipt_digest,
        "pricebook_digest": computed["pricebook_digest"],
        "request_digest": computed["request_digest"],
        "outcome": computed["outcome"],
        "reason": computed["reason"],
        "origin_checked": origin is not None,
        "pin_checked": pin is not None,
    }
    outstanding: list[dict[str, Any]] = []
    live: bool | None = None
    entitlement_checks: list[dict[str, Any]] = []

    if computed["outcome"] == "quoted":
        out.update(
            seller_origin=computed["seller_origin"],
            serial=computed["serial"],
            asset=computed["asset"],
            mode=computed["mode"],
            total=computed["total"],
            evaluated_at=computed["evaluated_at"],
            expires_at=computed["expires_at"],
        )
        if not historical:
            checked_ts = _parse_now(now)
            starts = parse_time(computed["evaluated_at"])
            ends = starts + body["quote_ttl_seconds"]  # not read back from expires_at, which can fall in year 9999
            live = starts - clock_allowance <= checked_ts < ends
            out["checked_at"] = format_time(checked_ts)

        if recomputes and (historical or bool(live)):
            offered = {ent["id"]: ent for ent in body.get("entitlements", [])}
            for claim in req_obj.get("entitlements", []):
                if verify_entitlement is None:
                    outstanding.append(
                        {"check": "entitlement_evidence", "entitlement": claim["id"], "proof_digest": claim["proof_digest"]}
                    )
                else:
                    ok = bool(verify_entitlement(claim["id"], claim["proof_digest"], offered[claim["id"]]))
                    entitlement_checks.append({"id": claim["id"], "proof_digest": claim["proof_digest"], "passes": ok})
            if entitlement_checks:
                out["entitlements"] = entitlement_checks

            graduated_items = [line["item"] for line in computed["lines"] if "prior_quantity" in line]
            recorded: Mapping[str, int | str] = {}
            if callable(prior):
                if graduated_items:
                    recorded = prior(graduated_items)
            elif prior is not None:
                recorded = prior

            if recorded:
                out["prior_usage"] = check_prior_usage(body, req_obj, computed, recorded)
            for asked, priced in zip(req_obj["lines"], computed["lines"]):
                if "prior_quantity" in priced and priced["item"] not in recorded:
                    outstanding.append(
                        {
                            "check": "prior_usage",
                            "item": priced["item"],
                            "prior_quantity": priced["prior_quantity"],
                            "stated": "prior_quantity" in asked,
                        }
                    )
    elif prior is not None and not callable(prior) and len(prior) > 0:
        raise ToolError("--prior checks the prices of a quoted receipt; this one was rejected")

    out["live"] = live
    out["outstanding"] = outstanding
    failed_entitlements = [entry for entry in entitlement_checks if not entry["passes"]]
    wrong_prior = [entry for entry in out.get("prior_usage", []) if not entry["passes"]]

    passes = (
        recomputes
        and (historical or computed["outcome"] != "quoted" or bool(live))
        and not failed_entitlements
        and not wrong_prior
    )
    verdict = "failed" if not passes else "incomplete" if outstanding else "holds"
    result_dict: dict[str, Any] = {"result": verdict, **out, "receipt": computed}

    if not recomputes:
        result_dict["failed_step"] = 3
        result_dict["problem"] = "the receipt is not what this pricebook and request produce"
    elif live is False:
        result_dict["failed_step"] = 4
        result_dict["problem"] = "the quote is not live at the time checked: it has expired, or it is dated in the future"
    elif failed_entitlements:
        result_dict["failed_step"] = 5
        result_dict["problem"] = f"entitlement `{failed_entitlements[0]['id']}` was not proved (SPEC.md 9.3 step 5)"
    elif wrong_prior:
        result_dict["failed_step"] = 6
        entry = wrong_prior[0]
        if "rejected" in entry:
            result_dict["problem"] = f"with the seller's figures for prior usage the order cannot be priced: {entry['rejected']} (SPEC.md 9.6)"
        else:
            result_dict["problem"] = (
                f"prior usage of {entry['item']}: the receipt states {entry['stated']}, the seller's figure is {entry['recorded']}, "
                f"which prices the line at {entry['net_at_recorded']}, not {entry['net']} (SPEC.md 9.6)"
            )
    return result_dict
