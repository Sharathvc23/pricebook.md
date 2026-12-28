"""What each reason code means and what to do about it.

The codes themselves are defined by SPEC.md section 14 and are the only thing another program
should compare against. The sentences here are help text for people and may be reworded.
``docs/REASONS.md`` is generated from this module.
"""

from __future__ import annotations

import difflib
from typing import Any

# stage, code, what it means, what to do
_ROWS: tuple[tuple[str, str, str, str], ...] = (
    (
        "Reading a document",
        "too_large",
        "The file is larger than 1,048,576 bytes. (A receipt is the exception: its limit is 2,097,152 bytes, because it can be larger than its pricebook.)",
        "Publish a smaller file. A pricebook has at most 1,024 items; split a larger catalog across books, sellers or origins.",
    ),
    (
        "Reading a document",
        "invalid_utf8",
        "The bytes are not valid UTF-8.",
        "Save the file as UTF-8. Do not re-encode a file after signing it.",
    ),
    (
        "Reading a document",
        "malformed_json",
        "The text is not JSON.",
        "Check for a truncated download, an HTML error page served in place of the file, a byte order mark at the start, trailing commas or comments.",
    ),
    (
        "Reading a document",
        "duplicate_key",
        "An object names the same member twice.",
        "Remove the repeat. Parsers disagree about which copy wins, so the format refuses both.",
    ),
    (
        "Reading a document",
        "non_integer_number",
        "A number has a fraction or an exponent, such as 1.0, 0.005 or 1e3.",
        'Amounts and quantities are strings of digits ("500"), counted in the asset\'s smallest unit. Write `pricebook.toml` and let `pricebook build` do the conversion.',
    ),
    (
        "Reading a document",
        "integer_out_of_range",
        "A JSON number is outside plus or minus 2^53 - 1.",
        "Large values are written as strings of digits, not as JSON numbers.",
    ),
    (
        "Reading a document",
        "invalid_string",
        "A string holds a surrogate code point that is not half of a pair.",
        "Fix the text at its source; it is usually a string that was cut in the middle of a character.",
    ),
    (
        "Reading a document",
        "non_ascii_key",
        "A member name has a character outside ASCII.",
        "Member names are ASCII. Text for people goes in values such as `description`.",
    ),
    (
        "Reading a document",
        "too_deep",
        "Arrays and objects are nested more than 32 deep.",
        "Flatten the structure. Only `extensions` can nest freely, and it stops at this depth too.",
    ),
    (
        "Reading a pin",
        "pin_invalid",
        "The front matter of PRICEBOOK.md does not follow the pin rules.",
        'The file must start with a line `---`, then lines of the form `name: "value"`, then `---`. It is not YAML: no comments, no single quotes, no repeated names. Regenerate it with `pricebook build`.',
    ),
    (
        "Reading a pin",
        "unsupported_spec",
        "The pin or the pricebook is for a version of the format this software does not implement. A request for another version is `request_invalid`.",
        "Upgrade the software, or ask the seller for a pricebook in a version you support. A version is never half-understood.",
    ),
    (
        "Verification",
        "non_canonical",
        "The signed file parses, but its bytes are not the canonical form.",
        "Serve the file exactly as `pricebook build` or `pricebook sign` wrote it. Pretty-printing, reformatting on save, or a server that rewrites JSON all cause this.",
    ),
    (
        "Verification",
        "schema_invalid",
        "The pricebook has a missing member, an unknown member, or a value outside its allowed form.",
        "Run `pricebook lint` on it; the detail names the member. Unknown members are refused, not ignored, so a typo cannot quietly change a price.",
    ),
    (
        "Verification",
        "origin_mismatch",
        "The pricebook names a different seller origin than the one its keys were fetched from.",
        "As a seller, set `seller` to the exact origin you serve from. As a buyer, treat this as a pricebook being passed off under someone else's keys.",
    ),
    (
        "Verification",
        "book_mismatch",
        "The pricebook belongs to a different book of the seller than the one it was fetched as: a pricebook without `book` served at a book's path, or the other way round.",
        "As a seller, upload each book's file to its own path: the default book to `/.well-known/pricebook.json`, book `b` to `/.well-known/pricebook/b.json`. As a buyer, refuse; quoting from it would use another price list.",
    ),
    (
        "Verification",
        "digest_mismatch",
        "The pricebook is not the one that PRICEBOOK.md pins.",
        "As a seller, upload the signed file and PRICEBOOK.md together; one of them is stale. As a buyer, retry once in case a publish was in progress, then refuse.",
    ),
    (
        "Verification",
        "keys_invalid",
        "The key set is not a usable JWK Set: it is not an object with a `keys` array of objects, or an Ed25519 key in it is not the canonical encoding of a valid point, or has small order, or its `min_serial` is not an object of at most 64 book names, each mapped to an integer from 1 to 2^53 - 1. A key set that is not strict JSON gets a reading code instead.",
        "Publish the `pricebook-keys.json` that `pricebook build` wrote. One bad Ed25519 key makes the whole set unusable, on purpose.",
    ),
    (
        "Verification",
        "no_trusted_signature",
        "No Ed25519 signature on the file names a key in the seller's key set.",
        "As a seller, publish the key set that matches the signing key; after a key change, keep the old key listed for as long as SPEC.md 5.3 requires: until every pricebook signed only by it is past `valid_until` plus `quote_ttl_seconds`, and ideally a day longer. As a buyer, refuse.",
    ),
    (
        "Verification",
        "signature_invalid",
        "A signature names a trusted key but does not verify.",
        "The body changed after signing, or the signature is damaged. Rebuild and upload again. As a buyer, refuse.",
    ),
    (
        "Verification",
        "serial_revoked",
        "The pricebook is validly signed, but its serial is below the `min_serial` the seller's key set gives for its book: the seller has withdrawn it.",
        "As a buyer, refuse and fetch the current pricebook. As a seller, publish a pricebook at or above `min_serial` before raising it, or the book has none in force.",
    ),
    (
        "Replacement",
        "serial_rollback",
        "This pricebook is older than one already accepted from the same seller.",
        "A stale cache or mirror, or someone replaying old prices. Fetch again from the origin; do not use the older file.",
    ),
    (
        "Replacement",
        "serial_conflict",
        "The seller has signed two different pricebooks under one serial.",
        "As a seller, never reuse a serial: every change gets the next one, which `pricebook build` does for you. As a buyer, keep both files; together they prove it.",
    ),
    (
        "Replacement",
        "previous_mismatch",
        "The pricebook claims to replace a different file than the one accepted before it.",
        "As a seller, build each pricebook from the one actually published, not from a draft. As a buyer, refuse until the seller explains.",
    ),
    (
        "Evaluation",
        "request_invalid",
        "The quote request has a missing member, an unknown member, or a value outside its allowed form.",
        'Build requests with `build_request` or `pricebook quote`. Quantities are strings of digits, times look like 2027-01-05T18:10:00Z, and the nonce is 22 to 86 URL-safe characters.',
    ),
    (
        "Receipts",
        "ok",
        "The request was priced. The receipt's `total` is the amount, in the asset's smallest unit.",
        "Nothing to fix.",
    ),
    (
        "Receipts",
        "pricebook_mismatch",
        "The request names a different pricebook than the one it was evaluated against.",
        "The seller published a new pricebook since the request was made. Fetch the current one and build the request again.",
    ),
    (
        "Receipts",
        "asset_mismatch",
        "The request asks for a quote in an asset the pricebook does not price in.",
        "Use the pricebook's asset code. Amounts are never converted or reused across assets.",
    ),
    (
        "Receipts",
        "not_yet_valid",
        "The request is dated before the pricebook's `valid_from`.",
        "Wait until the window opens, or check the clock that set `evaluated_at`.",
    ),
    (
        "Receipts",
        "expired",
        "The request is dated at or after the pricebook's `valid_until`.",
        "Fetch the seller's current pricebook. A seller keeps prices alive by rebuilding before the window ends.",
    ),
    (
        "Receipts",
        "unknown_entitlement",
        "The request claims an entitlement the pricebook does not offer.",
        "Claim only ids listed under the pricebook's entitlements, or leave the claim out.",
    ),
    (
        "Receipts",
        "duplicate_entitlement",
        "The request claims the same entitlement twice.",
        "Claim each entitlement once.",
    ),
    (
        "Receipts",
        "unknown_item",
        "The request orders an item the pricebook does not list.",
        "Use an item id from the pricebook. Ids are exact: lower case, no spaces.",
    ),
    (
        "Receipts",
        "duplicate_item",
        "The request has two lines for the same item.",
        "Put the whole quantity for an item on one line. Two lines would be priced differently under tiers, so the format refuses to guess.",
    ),
    (
        "Receipts",
        "prior_quantity_not_applicable",
        "A line gives `prior_quantity` for an item that is not graduated.",
        "Earlier usage matters only for graduated tiers. Remove it from this line.",
    ),
    (
        "Receipts",
        "invalid_quantity",
        "A fixed fee was ordered with a quantity other than 1.",
        "A fee is charged once per order. Order quantity 1, or ask the seller for a per-unit item.",
    ),
    (
        "Receipts",
        "cap_unavailable",
        "A not-to-exceed quote was asked for on a volume-priced item.",
        "Under volume pricing more units can cost less in total, so a quantity ceiling is not a price ceiling. Ask for a `final` quote for the exact quantity.",
    ),
    (
        "Receipts",
        "quantity_out_of_range",
        "The billable quantity (the quantity, or the item's `minimum_quantity` if that is larger), with prior usage for a graduated item, goes past the end of the item's last band.",
        "The seller has set no price up there. Order less, or ask the seller to set the last band's `up_to` to `null`.",
    ),
    (
        "Receipts",
        "amount_overflow",
        "A line or the total is larger than 10^30 - 1 smallest units.",
        "Order less, or price in an asset with a smaller scale.",
    ),
)

REASONS: dict[str, dict[str, str]] = {code: {"stage": stage, "meaning": meaning, "fix": fix} for stage, code, meaning, fix in _ROWS}


def explain(reason: str) -> dict[str, str] | None:
    """``{"stage", "meaning", "fix"}`` for a reason code, or ``None`` if there is no such code."""
    return REASONS.get(reason)


def closest(word: str, known: Any) -> str | None:
    """The entry of ``known`` most like ``word``, for a "did you mean" hint."""
    match = difflib.get_close_matches(word, list(known), n=1, cutoff=0.5)
    return match[0] if match else None


def _line_problem(body: dict[str, Any], request: dict[str, Any], reason: str) -> str:
    items = {item["id"]: item for item in body["items"]}
    seen: set[str] = set()
    for line in request["lines"]:
        name = line["item"]
        item = items.get(name)
        if item is None:
            if reason == "unknown_item":
                guess = closest(name, items)
                return f"there is no item `{name}`" + (f"; did you mean `{guess}`?" if guess else "; the pricebook has: " + ", ".join(sorted(items)))
            continue
        if name in seen and reason == "duplicate_item":
            return f"`{name}` appears on two lines"
        seen.add(name)
        model = item["model"]
        if reason == "prior_quantity_not_applicable" and "prior_quantity" in line and model != "graduated":
            return f"`{name}` is priced as {model}, so earlier usage does not affect it"
        if reason == "invalid_quantity" and model == "fixed" and line["quantity"] != "1":
            return f"`{name}` is a fixed fee and was ordered with quantity {line['quantity']}"
        if reason == "cap_unavailable" and model == "volume":
            return f"`{name}` is volume-priced"
        if reason == "quantity_out_of_range" and model in ("graduated", "volume") and item["bands"][-1]["up_to"] is not None:
            top = int(item["bands"][-1]["up_to"])
            wanted = max(int(line["quantity"]), int(item.get("minimum_quantity", "0")))
            if model == "graduated":
                wanted += int(line.get("prior_quantity", "0"))
            if wanted > top:
                return f"`{name}` is priced up to {top:,} and this order reaches {wanted:,}"
    return ""


def diagnose(body: dict[str, Any], request: dict[str, Any], receipt: dict[str, Any]) -> str:
    """Say which part of a request a rejected receipt is about. Help text only.

    A rejected receipt carries a reason and nothing else, so that it stays small and exact.
    This looks at the same inputs and points at the line or value responsible.
    """
    reason = receipt.get("reason", "")
    if receipt.get("outcome") != "rejected":
        return ""
    if reason == "pricebook_mismatch":
        return f"the request names {request['pricebook_digest']} and this pricebook is {receipt['pricebook_digest']}"
    if reason == "asset_mismatch":
        return f"the request asks for {request['asset']} and the pricebook prices in {body['asset']['code']}"
    if reason == "not_yet_valid":
        return f"the request is dated {request['evaluated_at']} and prices start at {body['valid_from']}"
    if reason == "expired":
        return f"the request is dated {request['evaluated_at']} and prices ended at {body['valid_until']}"
    if reason in ("unknown_entitlement", "duplicate_entitlement"):
        offered = [entitlement["id"] for entitlement in body.get("entitlements", [])]
        claimed: set[str] = set()
        for claim in request.get("entitlements", []):
            if claim["id"] not in offered and reason == "unknown_entitlement":
                guess = closest(claim["id"], offered)
                return f"there is no entitlement `{claim['id']}`" + (f"; did you mean `{guess}`?" if guess else "")
            if claim["id"] in claimed and reason == "duplicate_entitlement":
                return f"`{claim['id']}` is claimed twice"
            claimed.add(claim["id"])
        return ""
    return _line_problem(body, request, reason)


def render_reasons_markdown() -> str:
    """The text of ``docs/REASONS.md``."""
    out = [
        "# Reason codes",
        "",
        "Every refusal by a reader, verifier, replacement check or evaluator carries one of these",
        "codes. A relying party's checks of a receipt (SPEC.md 9.3) name the step that failed",
        "instead, and a tool's own errors, such as a mistyped item, have none. The codes are defined by",
        "[`SPEC.md`](../SPEC.md) section 14 and the list is closed for this version. The explanations",
        "are help text: compare against the code, not the sentence.",
        "",
        "The same text is available offline: `pricebook explain <code>`.",
        "",
        "This file is generated from `python/pricebook/reasons.py`. Edit that, then run",
        "`pricebook explain --markdown > docs/REASONS.md`.",
    ]
    stage = None
    for row_stage, code, meaning, fix in _ROWS:
        if row_stage != stage:
            stage = row_stage
            out += ["", f"## {stage}", ""]
        out += [f"### `{code}`", "", meaning, "", f"**What to do.** {fix}", ""]
    return "\n".join(out).rstrip("\n") + "\n"
