#!/usr/bin/env python3
"""Build the conformance vectors in ``vectors/`` and the worked example in ``examples/acme/``.

Rule for this file: every expected AMOUNT, OUTCOME and REASON below is written by hand. The
reference implementation is run only to (a) check that it agrees with those hand-written
expectations, and (b) fill in the derived parts of each receipt (digests, traces). If the
implementation and a hand-written expectation disagree, this script stops; fix whichever is
wrong, never the assertion alone.

The output is deterministic. CI rebuilds it and fails on any difference.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python"))

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

from pricebook import (  # noqa: E402
    SPEC,
    PricebookError,
    canonicalize,
    check_succession,
    digest,
    evaluate,
    parse_pin,
    sign_pricebook,
    strict_parse,
    validate_pricebook,
    verify_file,
)
from pricebook import curve  # noqa: E402
from pricebook.keys import b64url_encode, key_id  # noqa: E402
from pricebook.render import render_markdown  # noqa: E402
from pricebook.verify import signing_input  # noqa: E402

NINES_30 = "9" * 30
NINES_18 = "9" * 18


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def test_key(label: str) -> dict[str, Any]:
    """A deterministic TEST key. The seed is public, so these keys protect nothing."""
    seed = hashlib.sha256(f"pricebook.md test key: {label}".encode()).digest()
    private = Ed25519PrivateKey.from_private_bytes(seed)
    public = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    x = b64url_encode(public)
    return {"seed": seed, "private": private, "jwk": {"kty": "OKP", "crv": "Ed25519", "x": x}, "key_id": key_id(x)}


KEY_1 = test_key("one")
KEY_2 = test_key("two")
JWKS_1 = {"keys": [KEY_1["jwk"]]}

# --------------------------------------------------------------------------------------------
# Pricebooks used by the evaluation vectors. Asset: US dollars in cents (scale 2).
# --------------------------------------------------------------------------------------------

BASE: dict[str, Any] = {
    "spec": SPEC,
    "seller": {"origin": "https://api.example.com", "name": "Example Vendor"},
    "profiles": ["usage"],
    "serial": 3,
    "previous": "sha256:" + "ab" * 32,
    "valid_from": "2026-10-01T00:00:00Z",
    "valid_until": "2026-10-08T00:00:00Z",
    "quote_ttl_seconds": 900,
    "asset": {"code": "USD", "scale": 2},
    "items": [
        {
            "id": "attest.call",
            "model": "graduated",
            "unit": "call",
            "per": "1000",
            "bands": [
                {"up_to": "1000", "amount": "500"},
                {"up_to": "10000", "amount": "350"},
                {"up_to": None, "amount": "200"},
            ],
        },
        {"id": "sandbox.second", "model": "per_unit", "unit": "second", "per": "100000", "amount": "25", "minimum_quantity": "60"},
        {"id": "priority.tx", "model": "fixed", "amount": "25"},
        {
            "id": "bulk.export",
            "model": "volume",
            "unit": "record",
            "per": "1",
            "bands": [{"up_to": "100", "amount": "10"}, {"up_to": "1000", "amount": "8"}, {"up_to": None, "amount": "5"}],
        },
        {"id": "free.ping", "model": "per_unit", "per": "1", "amount": "0"},
        {"id": "retainer.month", "model": "fixed", "amount": "200000", "period": "P1M"},
        {"id": "sns.request", "model": "per_unit", "unit": "request", "per": "1000000", "amount": "50"},
        {"id": "scan.page", "model": "per_unit", "unit": "page", "per": "1", "amount": "3", "minimum_charge": "50", "maximum_charge": "5000"},
        {"id": "trial.call", "model": "graduated", "per": "1", "bands": [{"up_to": "100", "amount": "0"}]},
        {"id": "tiny.volume", "model": "volume", "per": "3", "bands": [{"up_to": "10", "amount": "1"}]},
    ],
    "entitlements": [
        {"id": "partner", "discount_bps": 1500, "items": ["attest.call", "sandbox.second"], "proof": "vc"},
        {"id": "edu", "discount_bps": 2500, "items": ["attest.call", "bulk.export"]},
        {"id": "launch", "discount_bps": 1500, "items": ["attest.call"]},
    ],
}

LIMITS: dict[str, Any] = {
    "spec": SPEC,
    "seller": {"origin": "https://limits.example.com"},
    "serial": 1,
    "valid_from": "2026-10-01T00:00:00Z",
    "valid_until": "2026-10-08T00:00:00Z",
    "quote_ttl_seconds": 60,
    "asset": {"code": "DAI", "scale": 18, "ref": "eip155:1/erc20:0x6b175474e89094c44da98b954eedeac495271d0f"},
    "items": [
        {"id": "whale", "model": "per_unit", "per": "1", "amount": NINES_30},
        {"id": "mega.a", "model": "fixed", "amount": NINES_30},
        {"id": "mega.b", "model": "fixed", "amount": NINES_30},
        {"id": "exact", "model": "per_unit", "per": NINES_18, "amount": NINES_30},
        {"id": "capped", "model": "per_unit", "per": "1", "amount": NINES_30, "maximum_charge": "100"},
        {"id": "one.dai", "model": "per_unit", "per": "1", "amount": "1000000000000000000"},
    ],
}

LEAP = {**copy.deepcopy(BASE), "serial": 1, "valid_from": "2028-02-01T00:00:00Z", "valid_until": "2028-03-01T00:00:00Z"}
del LEAP["previous"]
YEAR_END = {
    **copy.deepcopy(LEAP),
    "valid_from": "2026-12-01T00:00:00Z",
    "valid_until": "2027-02-01T00:00:00Z",
    "quote_ttl_seconds": 2_592_000,
}

EXTRAS: dict[str, Any] = {
    "spec": SPEC,
    "seller": {"origin": "https://extras.example.com"},
    "profiles": ["usage"],
    "serial": 1,
    "valid_from": "2026-10-01T00:00:00Z",
    "valid_until": "2026-10-08T00:00:00Z",
    "quote_ttl_seconds": 300,
    "asset": {"code": "USD", "scale": 2},
    "items": [
        {"id": "grad.min", "model": "graduated", "per": "1", "bands": [{"up_to": "10", "amount": "100"}, {"up_to": None, "amount": "50"}],
         "minimum_quantity": "5", "minimum_charge": "300", "maximum_charge": "2000"},
        {"id": "vol.min", "model": "volume", "per": "1", "bands": [{"up_to": "10", "amount": "100"}, {"up_to": None, "amount": "50"}],
         "minimum_quantity": "20", "maximum_charge": "1500"},
        {"id": "vol.floor", "model": "volume", "per": "1", "bands": [{"up_to": None, "amount": "7"}], "minimum_charge": "100"},
        {"id": "setup.fee", "model": "fixed", "amount": "1000"},
    ],
    "entitlements": [
        {"id": "launch", "discount_bps": 2500, "items": ["setup.fee", "grad.min"]},
        {"id": "comp", "discount_bps": 10000, "items": ["setup.fee"]},
    ],
}

# A second book of the same origin, priced per order: no usage profile, so graduated bands
# count from zero in every request and prior_quantity is refused (SPEC.md 4.8, 4.9).
PER_ORDER: dict[str, Any] = {
    "spec": SPEC,
    "seller": {"origin": "https://api.example.com", "name": "Example Vendor"},
    "book": "per-order",
    "serial": 1,
    "valid_from": "2026-10-01T00:00:00Z",
    "valid_until": "2026-10-08T00:00:00Z",
    "quote_ttl_seconds": 900,
    "asset": {"code": "USD", "scale": 2},
    "items": [
        {
            "id": "attest.call",
            "model": "graduated",
            "unit": "call",
            "per": "1000",
            "bands": [{"up_to": "1000", "amount": "500"}, {"up_to": None, "amount": "350"}],
        },
        {"id": "scan.page", "model": "per_unit", "unit": "page", "per": "1", "amount": "3", "minimum_charge": "50"},
    ],
    "entitlements": [{"id": "half", "discount_bps": 5000, "items": ["attest.call", "scan.page"]}],
}

# Two bodies that are not valid, for the cases where evaluation must fail without a receipt.
MALFORMED = {**copy.deepcopy(BASE), "surcharge": "5"}
FUTURE = {**copy.deepcopy(BASE), "spec": "pricebook.md/1.0"}

# The latest window this version allows, with the longest time to live: expires_at reaches 9999.
LAST_WINDOW = {**copy.deepcopy(LEAP), "valid_from": "9998-12-01T00:00:00Z", "valid_until": "9998-12-31T23:59:59Z", "quote_ttl_seconds": 2_592_000}

PRICEBOOKS = {
    "base": BASE, "limits": LIMITS, "leap": LEAP, "year_end": YEAR_END, "last_window": LAST_WINDOW,
    "extras": EXTRAS, "per_order": PER_ORDER, "malformed": MALFORMED, "future": FUTURE,
}


def nonce_for(case_id: str) -> str:
    return b64url_encode(hashlib.sha256(case_id.encode()).digest()[:16])


def request(case_id: str, book: str, lines: list[dict[str, Any]], **over: Any) -> dict[str, Any]:
    body = PRICEBOOKS[book]
    out: dict[str, Any] = {
        "spec": SPEC,
        "pricebook_digest": digest(body),
        "asset": body["asset"]["code"],
        "evaluated_at": {"base": "2026-10-03T12:00:00Z", "limits": "2026-10-03T12:00:00Z"}.get(book, body["valid_from"]),
        "nonce": nonce_for(case_id),
        "mode": "final",
        "lines": lines,
    }
    out.update(over)
    return out


def line(item: str, quantity: str, prior: str | None = None) -> dict[str, Any]:
    out = {"item": item, "quantity": quantity}
    if prior is not None:
        out["prior_quantity"] = prior
    return out


def claim(*ids: str) -> list[dict[str, Any]]:
    return [{"id": i, "proof_digest": "sha256:" + hashlib.sha256(i.encode()).hexdigest()} for i in ids]


EVALUATE: list[dict[str, Any]] = []


def quoted(case_id: str, description: str, book: str, lines: list[dict[str, Any]], expect_lines: list[tuple[str, str, str]], total: str, check: Callable[[dict[str, Any]], bool] | None = None, **over: Any) -> None:
    """``expect_lines`` is hand-written: one (gross, discount, net) per line, in atomic units."""
    req = request(case_id, book, lines, **over)
    receipt = evaluate(copy.deepcopy(PRICEBOOKS[book]), copy.deepcopy(req))
    assert receipt["outcome"] == "quoted", (case_id, receipt)
    got = [(l["gross"], l["discount"], l["net"]) for l in receipt["lines"]]
    assert got == expect_lines, (case_id, got, expect_lines)
    assert receipt["total"] == total, (case_id, receipt["total"], total)
    assert check is None or check(receipt), (case_id, receipt)
    EVALUATE.append({"id": case_id, "description": description, "pricebook": book, "request": req, "expect": {"receipt": receipt, "receipt_digest": digest(receipt)}})


def rejected(case_id: str, description: str, book: str, lines: list[dict[str, Any]], reason: str, **over: Any) -> None:
    req = request(case_id, book, lines, **over)
    receipt = evaluate(copy.deepcopy(PRICEBOOKS[book]), copy.deepcopy(req))
    assert (receipt["outcome"], receipt["reason"]) == ("rejected", reason), (case_id, receipt)
    assert "total" not in receipt and "lines" not in receipt
    EVALUATE.append({"id": case_id, "description": description, "pricebook": book, "request": req, "expect": {"receipt": receipt, "receipt_digest": digest(receipt)}})


def invalid(case_id: str, description: str, book: str, mutate: Callable[[dict[str, Any]], Any] | None, reason: str = "request_invalid") -> None:
    req = request(case_id, book, [line("priority.tx", "1")])
    if mutate:
        mutate(req)
    try:
        evaluate(copy.deepcopy(PRICEBOOKS[book]), copy.deepcopy(req))
    except PricebookError as exc:
        assert exc.reason == reason, (case_id, exc.reason)
    else:
        raise AssertionError(f"{case_id}: evaluation produced a receipt")
    EVALUATE.append({"id": case_id, "description": description, "pricebook": book, "request": req, "expect": {"error": reason}})


def build_evaluate() -> None:
    Q, R = quoted, rejected
    # ---- graduated ----
    Q("graduated-two-bands", "2,500 calls: 1,000 at 500 per 1,000 plus 1,500 at 350 per 1,000 = 1,025,000 / 1,000 = 1,025 cents, exact.",
      "base", [line("attest.call", "2500")], [("1025", "0", "1025")], "1025")
    Q("graduated-tie-rounds-up", "1 call = 500 / 1,000 = 0.5 cents. A tie rounds up to 1.",
      "base", [line("attest.call", "1")], [("1", "0", "1")], "1")
    Q("graduated-tie-one-and-a-half", "3 calls = 1,500 / 1,000 = 1.5 cents. A tie rounds up to 2.",
      "base", [line("attest.call", "3")], [("2", "0", "2")], "2")
    Q("graduated-prior-usage-spans-bands", "900 calls of prior usage this period, 200 more: 100 at 500 plus 100 at 350 = 85,000 / 1,000 = 85.",
      "base", [line("attest.call", "200", "900")], [("85", "0", "85")], "85",
      check=lambda r: r["lines"][0]["prior_quantity"] == "900" and [b["band"] for b in r["lines"][0]["bands"]] == [1, 2])
    Q("graduated-prior-usage-at-boundary", "1,000 of prior usage, 1 more falls wholly in band 2: 350 / 1,000 = 0.35, rounds to 0.",
      "base", [line("attest.call", "1", "1000")], [("0", "0", "0")], "0",
      check=lambda r: [b["band"] for b in r["lines"][0]["bands"]] == [2])
    Q("graduated-prior-usage-three-bands", "500 of prior usage, 12,000 more: 500 at 500, 9,000 at 350, 2,500 at 200 = 3,900,000 / 1,000 = 3,900.",
      "base", [line("attest.call", "12000", "500")], [("3900", "0", "3900")], "3900")
    Q("graduated-prior-zero-stated", "An explicit prior_quantity of 0 prices the same as leaving it out; only the request digest differs.",
      "base", [line("attest.call", "2500", "0")], [("1025", "0", "1025")], "1025")
    Q("graduated-prior-left-out-states-zero", "The 200 calls of graduated-prior-usage-spans-bands with prior_quantity left out: priced from band 1, "
      "200 at 500 = 100,000 / 1,000 = 100. The receipt states 0, so a relying party can check that assumption (9.6).",
      "base", [line("attest.call", "200")], [("100", "0", "100")], "100",
      check=lambda r: r["lines"][0]["prior_quantity"] == "0" and [b["band"] for b in r["lines"][0]["bands"]] == [1])
    Q("graduated-prior-inside-first-band-same-price", "100 already used and 200 more stay inside band 1: 200 at 500 = 100, the same "
      "net as graduated-prior-left-out-states-zero. A stated prior that differs from the seller's but gives the same price passes 9.6.",
      "base", [line("attest.call", "200", "100")], [("100", "0", "100")], "100",
      check=lambda r: r["lines"][0]["prior_quantity"] == "100" and [b["band"] for b in r["lines"][0]["bands"]] == [1])
    Q("graduated-prior-overstated-lowers-price", "Bands here fall in price, so claiming 10,000 calls of prior usage moves 200 more into band 3: "
      "200 at 200 = 40,000 / 1,000 = 40, against 85 with 900 stated. Evaluation cannot tell; only the check of 9.6 catches it.",
      "base", [line("attest.call", "200", "10000")], [("40", "0", "40")], "40",
      check=lambda r: r["lines"][0]["prior_quantity"] == "10000" and [b["band"] for b in r["lines"][0]["bands"]] == [3])
    Q("graduated-finite-top-band-exactly-full", "A free tier of 100 calls with no band above it. Exactly 100 is in range and free.",
      "base", [line("trial.call", "100")], [("0", "0", "0")], "0")
    Q("graduated-finite-top-band-with-prior", "50 already used and 50 more fills the 100-call tier exactly.",
      "base", [line("trial.call", "50", "50")], [("0", "0", "0")], "0")
    R("graduated-finite-top-band-exceeded", "101 calls against a 100-call tier with no band above it. Refused, never priced at a guessed rate.",
      "base", [line("trial.call", "101")], "quantity_out_of_range")
    R("graduated-finite-top-band-exceeded-by-prior", "50 already used and 51 more passes the top of the last band.",
      "base", [line("trial.call", "51", "50")], "quantity_out_of_range")
    # ---- per_unit ----
    Q("per-unit-minimum-quantity-floor", "40 seconds is billed as the 60-second minimum: 60 x 25 / 100,000 = 0.015 cents, rounds to 0.",
      "base", [line("sandbox.second", "40")], [("0", "0", "0")], "0", check=lambda r: r["lines"][0]["billable_quantity"] == "60")
    Q("per-unit-exact-tie-rounds-up", "2,000 seconds x 25 / 100,000 = 0.5 cents. A tie rounds up to 1.",
      "base", [line("sandbox.second", "2000")], [("1", "0", "1")], "1")
    Q("per-unit-just-below-tie", "1,999 seconds x 25 / 100,000 = 0.49975 cents, rounds down to 0.",
      "base", [line("sandbox.second", "1999")], [("0", "0", "0")], "0")
    Q("per-unit-tie-one-and-a-half", "6,000 seconds x 25 / 100,000 = 1.5 cents. A tie rounds up to 2.",
      "base", [line("sandbox.second", "6000")], [("2", "0", "2")], "2")
    Q("per-unit-sub-atomic-rate-one-request", "50 cents per million requests is half a micro-dollar each. One request is 0.00005 cents, rounds to 0.",
      "base", [line("sns.request", "1")], [("0", "0", "0")], "0")
    Q("per-unit-sub-atomic-rate-tie", "10,000 requests x 50 / 1,000,000 = 0.5 cents. A tie rounds up to 1.",
      "base", [line("sns.request", "10000")], [("1", "0", "1")], "1")
    Q("per-unit-sub-atomic-rate-below-tie", "9,999 requests x 50 / 1,000,000 = 0.49995 cents, rounds down to 0.",
      "base", [line("sns.request", "9999")], [("0", "0", "0")], "0")
    Q("per-unit-sub-atomic-rate-three-million", "3,000,000 requests x 50 / 1,000,000 = 150 cents, exact.",
      "base", [line("sns.request", "3000000")], [("150", "0", "150")], "150")
    Q("per-unit-zero-quantity", "Zero requests cost zero. Zero is a quantity, not an error.",
      "base", [line("sns.request", "0")], [("0", "0", "0")], "0")
    Q("per-unit-minimum-charge-applies", "10 pages x 3 = 30 cents, below the 50-cent minimum charge. Gross is 50.",
      "base", [line("scan.page", "10")], [("50", "0", "50")], "50")
    Q("per-unit-minimum-charge-at-zero-quantity", "The minimum charge applies to a line even when the quantity is 0.",
      "base", [line("scan.page", "0")], [("50", "0", "50")], "50")
    Q("per-unit-between-minimum-and-maximum", "100 pages x 3 = 300 cents, inside the 50 to 5,000 range.",
      "base", [line("scan.page", "100")], [("300", "0", "300")], "300")
    Q("per-unit-maximum-charge-applies", "5,000 pages x 3 = 15,000 cents, above the 5,000-cent maximum charge. Gross is 5,000.",
      "base", [line("scan.page", "5000")], [("5000", "0", "5000")], "5000")
    # ---- fixed and free ----
    Q("fixed-fee", "A fixed fee of 25 cents.", "base", [line("priority.tx", "1")], [("25", "0", "25")], "25")
    Q("fixed-fee-with-period", "A fixed fee that names its billing period. The period is carried into the receipt line.",
      "base", [line("retainer.month", "1")], [("200000", "0", "200000")], "200000", check=lambda r: r["lines"][0]["period"] == "P1M")
    R("fixed-quantity-two", "A fixed item is not a per-unit item. A quantity other than 1 is refused, never multiplied and never charged once.",
      "base", [line("priority.tx", "2")], "invalid_quantity")
    R("fixed-quantity-zero", "A fixed item with quantity 0 is refused.", "base", [line("priority.tx", "0")], "invalid_quantity")
    Q("free-item-is-quoted", "A price of 0 is a price. The quote succeeds with total 0.",
      "base", [line("free.ping", "5")], [("0", "0", "0")], "0")
    # ---- volume ----
    Q("volume-top-of-first-band", "100 records, all at the first band's 10 cents = 1,000.",
      "base", [line("bulk.export", "100")], [("1000", "0", "1000")], "1000")
    Q("volume-cliff", "101 records, all at the second band's 8 cents = 808. Less than 100 records cost.",
      "base", [line("bulk.export", "101")], [("808", "0", "808")], "808")
    Q("volume-open-band", "1,001 records, all at the open band's 5 cents = 5,005.",
      "base", [line("bulk.export", "1001")], [("5005", "0", "5005")], "5005")
    Q("volume-zero-quantity", "Zero records reach no band and cost zero.",
      "base", [line("bulk.export", "0")], [("0", "0", "0")], "0", check=lambda r: r["lines"][0]["bands"] == [])
    Q("volume-rounds-down", "10 units at 1 per 3 units = 3.33, rounds down to 3.",
      "base", [line("tiny.volume", "10")], [("3", "0", "3")], "3")
    Q("volume-rounds-up", "5 units at 1 per 3 units = 1.67, rounds up to 2.",
      "base", [line("tiny.volume", "5")], [("2", "0", "2")], "2")
    R("volume-finite-top-band-exceeded", "11 units against a volume table that stops at 10.",
      "base", [line("tiny.volume", "11")], "quantity_out_of_range")
    # ---- entitlements ----
    Q("discount-rounds-half-up", "Gross 1,025 at 15% = 153.75, rounds to 154. Net 871.",
      "base", [line("attest.call", "2500")], [("1025", "154", "871")], "871", entitlements=claim("partner"),
      check=lambda r: r["lines"][0]["entitlement"] == "partner" and r["lines"][0]["discount_bps"] == 1500)
    Q("discount-exact-tie-rounds-up", "Gross 2 at 25% = 0.5. A tie rounds up to 1. Net 1.",
      "base", [line("attest.call", "3")], [("2", "1", "1")], "1", entitlements=claim("edu"))
    Q("discount-largest-wins", "Two proved entitlements cover the line. Only the larger one applies: 1,025 at 25% = 256.25, rounds to 256.",
      "base", [line("attest.call", "2500")], [("1025", "256", "769")], "769", entitlements=claim("partner", "edu"),
      check=lambda r: r["lines"][0]["entitlement"] == "edu")
    Q("discount-tie-picks-smallest-id", "Two proved entitlements have the same 15%. The one whose id sorts first is recorded.",
      "base", [line("attest.call", "2500")], [("1025", "154", "871")], "871", entitlements=claim("partner", "launch"),
      check=lambda r: r["lines"][0]["entitlement"] == "launch")
    Q("discount-not-applicable-to-item", "A proved entitlement that does not cover the item changes nothing on that line.",
      "base", [line("sandbox.second", "6000")], [("2", "0", "2")], "2", entitlements=claim("edu"),
      check=lambda r: "entitlement" not in r["lines"][0] and r["lines"][0]["discount_bps"] == 0)
    Q("three-lines-with-discount", "871 (graduated with 15%) + 2 (15% of 2 is 0.3, rounds to 0) + 25 (fixed, not covered) = 898.",
      "base", [line("attest.call", "2500"), line("sandbox.second", "6000"), line("priority.tx", "1")],
      [("1025", "154", "871"), ("2", "0", "2"), ("25", "0", "25")], "898", entitlements=claim("partner"))
    R("entitlement-unknown", "The request claims an entitlement the pricebook does not offer.",
      "base", [line("priority.tx", "1")], "unknown_entitlement", entitlements=claim("vip"))
    R("entitlement-claimed-twice", "The same entitlement appears twice in the request.",
      "base", [line("priority.tx", "1")], "duplicate_entitlement", entitlements=claim("partner", "partner"))
    # ---- cap mode ----
    Q("cap-mode-per-unit", "A cap for at most 6,000 seconds. Same arithmetic, and the receipt records that it is a cap.",
      "base", [line("sandbox.second", "6000")], [("2", "0", "2")], "2", mode="cap", check=lambda r: r["mode"] == "cap")
    Q("cap-mode-graduated", "A cap for at most 2,500 calls.", "base", [line("attest.call", "2500")], [("1025", "0", "1025")], "1025", mode="cap")
    R("cap-mode-volume-refused", "Volume pricing can cost less for more units, so a quantity ceiling is not a price ceiling. Refused.",
      "base", [line("bulk.export", "101")], "cap_unavailable", mode="cap")
    # ---- validity window ----
    Q("valid-at-first-instant", "The window is closed at the start: evaluating exactly at valid_from is in range.",
      "base", [line("priority.tx", "1")], [("25", "0", "25")], "25", evaluated_at="2026-10-01T00:00:00Z",
      check=lambda r: r["expires_at"] == "2026-10-01T00:15:00Z")
    R("not-yet-valid", "One second before valid_from. This is not the same as expired.",
      "base", [line("priority.tx", "1")], "not_yet_valid", evaluated_at="2026-09-30T23:59:59Z")
    Q("valid-at-last-instant", "One second before valid_until is in range. The quote then outlives the pricebook by its time to live.",
      "base", [line("priority.tx", "1")], [("25", "0", "25")], "25", evaluated_at="2026-10-07T23:59:59Z",
      check=lambda r: r["expires_at"] == "2026-10-08T00:14:59Z")
    R("expired-at-valid-until", "The window is open at the end: evaluating exactly at valid_until is expired.",
      "base", [line("priority.tx", "1")], "expired", evaluated_at="2026-10-08T00:00:00Z")
    Q("expiry-crosses-leap-day", "900 seconds after 23:59:30 on 28 February 2028 is 00:14:30 on 29 February.",
      "leap", [line("priority.tx", "1")], [("25", "0", "25")], "25", evaluated_at="2028-02-28T23:59:30Z",
      check=lambda r: r["expires_at"] == "2028-02-29T00:14:30Z")
    Q("expiry-crosses-year-end", "30 days after the last second of 2026 is 30 January 2027.",
      "year_end", [line("priority.tx", "1")], [("25", "0", "25")], "25", evaluated_at="2026-12-31T23:59:59Z",
      check=lambda r: r["expires_at"] == "2027-01-30T23:59:59Z")
    Q("expiry-in-year-9999", "The last second a quote can be made, with the longest time to live. expires_at falls in 9999, the one place a year of 9999 is allowed (section 4).",
      "last_window", [line("priority.tx", "1")], [("25", "0", "25")], "25", evaluated_at="9998-12-31T23:59:58Z",
      check=lambda r: r["expires_at"] == "9999-01-30T23:59:58Z")
    R("expired-at-latest-valid-until", "The latest valid_until this version allows is still exclusive.",
      "last_window", [line("priority.tx", "1")], "expired", evaluated_at="9998-12-31T23:59:59Z")
    # ---- binding the request to the pricebook ----
    R("pricebook-mismatch", "The request names a different pricebook digest from the one being evaluated.",
      "base", [line("priority.tx", "1")], "pricebook_mismatch", pricebook_digest="sha256:" + "cd" * 32)
    R("asset-mismatch", "The buyer expects to pay in USDC; the pricebook is in USD. The number is never reused across assets.",
      "base", [line("priority.tx", "1")], "asset_mismatch", asset="USDC")
    # ---- lines ----
    R("item-unknown", "The pricebook has no such item.", "base", [line("no.such.item", "1")], "unknown_item")
    R("item-twice", "The same item on two lines would make graduated bands ambiguous.",
      "base", [line("attest.call", "10"), line("attest.call", "20")], "duplicate_item")
    R("prior-quantity-on-per-unit", "prior_quantity only means something for graduated items. Stating it elsewhere is refused, even as 0.",
      "base", [line("sandbox.second", "100", "0")], "prior_quantity_not_applicable")
    R("prior-quantity-on-volume", "prior_quantity on a volume item is refused.", "base", [line("bulk.export", "10", "5")], "prior_quantity_not_applicable")
    # ---- order of checks ----
    R("order-pricebook-before-asset", "Wrong digest and wrong asset: the digest is checked first.",
      "base", [line("priority.tx", "1")], "pricebook_mismatch", pricebook_digest="sha256:" + "cd" * 32, asset="USDC")
    R("order-asset-before-validity", "Wrong asset and expired: the asset is checked first.",
      "base", [line("priority.tx", "1")], "asset_mismatch", asset="USDC", evaluated_at="2026-11-01T00:00:00Z")
    R("order-validity-before-lines", "Expired and an unknown item: validity is checked first.",
      "base", [line("no.such.item", "1")], "expired", evaluated_at="2026-11-01T00:00:00Z")
    R("order-entitlements-before-lines", "An unknown entitlement and an unknown item: entitlements are checked first.",
      "base", [line("no.such.item", "1")], "unknown_entitlement", entitlements=claim("vip"))
    R("order-lines-in-sequence", "Line 1 has a bad quantity and line 2 an unknown item: the first line's reason is reported.",
      "base", [line("priority.tx", "2"), line("no.such.item", "1")], "invalid_quantity")
    R("order-unknown-before-duplicate", "Line 2 is unknown and line 3 repeats line 1: lines are checked in order.",
      "base", [line("priority.tx", "1"), line("no.such.item", "1"), line("priority.tx", "1")], "unknown_item")
    R("order-prior-before-fixed-quantity", "A fixed item with both a prior_quantity and quantity 2: prior_quantity is checked first.",
      "base", [line("priority.tx", "2", "0")], "prior_quantity_not_applicable")
    # ---- limits ----
    Q("limit-largest-amount", "One unit at the largest amount the format can carry (10^30 - 1).",
      "limits", [line("whale", "1")], [(NINES_30, "0", NINES_30)], NINES_30)
    R("limit-line-overflow", "Two units at the largest amount passes the limit. Refused, never wrapped or truncated.",
      "limits", [line("whale", "2")], "amount_overflow")
    R("limit-total-overflow", "Each line is within the limit and their sum is not.",
      "limits", [line("mega.a", "1"), line("mega.b", "1")], "amount_overflow")
    Q("limit-large-operands-exact", "(10^18 - 1) units at (10^30 - 1) per (10^18 - 1) units is exactly 10^30 - 1. A 48-digit intermediate must not lose precision.",
      "limits", [line("exact", NINES_18)], [(NINES_30, "0", NINES_30)], NINES_30)
    Q("limit-maximum-charge-before-overflow", "The maximum charge is applied before the limit check, so a capped line is quoted.",
      "limits", [line("capped", "5")], [("100", "0", "100")], "100")
    Q("limit-eighteen-decimal-token", "Seven units at 1 DAI each, in 18-decimal atomic units. Above 2^53; exact only as digit strings.",
      "limits", [line("one.dai", "7")], [("7000000000000000000", "0", "7000000000000000000")], "7000000000000000000")
    # ---- requests that are not well formed: no receipt exists ----
    I = invalid
    I("request-quantity-is-a-number", "Quantities are digit strings. A JSON number is refused.", "base", lambda r: r["lines"][0].update(quantity=1))
    I("request-quantity-leading-zero", "A leading zero is refused.", "base", lambda r: r["lines"][0].update(quantity="01"))
    I("request-quantity-decimal", "A decimal point is refused.", "base", lambda r: r["lines"][0].update(quantity="1.0"))
    I("request-quantity-negative", "A sign is refused.", "base", lambda r: r["lines"][0].update(quantity="-1"))
    I("request-quantity-too-long", "A quantity of more than 18 digits is refused.", "base", lambda r: r["lines"][0].update(quantity="1" + "0" * 18))
    I("request-missing-nonce", "The nonce is required.", "base", lambda r: r.pop("nonce"))
    I("request-short-nonce", "A nonce under 22 characters carries less than 128 bits.", "base", lambda r: r.update(nonce="AAAAAAAAAAAAAAAAAAAAA"))
    I("request-unknown-member", "Unknown members are refused, not ignored.", "base", lambda r: r.update(tip="5"))
    I("request-no-lines", "At least one line is required.", "base", lambda r: r.update(lines=[]))
    I("request-impossible-date", "30 February does not exist.", "base", lambda r: r.update(evaluated_at="2026-02-30T00:00:00Z"))
    I("request-lowercase-z", "The timestamp format is exact: an upper-case Z.", "base", lambda r: r.update(evaluated_at="2026-10-03T12:00:00z"))
    I("request-offset-timestamp", "Offsets other than Z are refused.", "base", lambda r: r.update(evaluated_at="2026-10-03T12:00:00+00:00"))
    I("request-fractional-seconds", "Fractional seconds are refused.", "base", lambda r: r.update(evaluated_at="2026-10-03T12:00:00.000Z"))
    I("request-leap-second", "Second 60 is refused.", "base", lambda r: r.update(evaluated_at="2026-12-31T23:59:60Z"))
    I("request-unknown-mode", "The mode is final or cap.", "base", lambda r: r.update(mode="estimate"))
    I("request-wrong-spec", "A request for another spec version is refused.", "base", lambda r: r.update(spec="pricebook.md/9.9"))
    I("request-claim-without-proof-digest", "An entitlement claim must name the digest of its proof.", "base", lambda r: r.update(entitlements=[{"id": "partner"}]))
    I("request-asset-lower-case", "The request's asset is an asset code. A string that is not one makes the request invalid; it is not an asset mismatch.", "base", lambda r: r.update(asset="usd"))
    I("request-claim-unknown-member", "A claim has id and proof_digest and nothing else.", "base", lambda r: r.update(entitlements=[{**claim("partner")[0], "note": "x"}]))
    I("request-257-lines", "At most 256 lines.", "base", lambda r: r.update(lines=[line("priority.tx", "1")] * 257))
    I("request-65-claims", "At most 64 claims.", "base", lambda r: r.update(entitlements=claim("partner") * 65))
    I("request-line-unknown-member", "A line has item, quantity and prior_quantity and nothing else.", "base", lambda r: r["lines"][0].update(note="rush"))
    I("request-nonce-too-long", "A nonce of 87 characters is one too many.", "base", lambda r: r.update(nonce="A" * 87))
    I("request-hour-24", "Hour 24 is refused.", "base", lambda r: r.update(evaluated_at="2026-10-03T24:00:00Z"))
    I("request-year-1999", "Years before 2000 are refused.", "base", lambda r: r.update(evaluated_at="1999-12-31T23:59:59Z"))
    I("request-year-9999", "Year 9999 is refused, so that adding a quote's time to live can never pass year 9999.", "base", lambda r: r.update(evaluated_at="9999-01-01T00:00:00Z"))
    Q("request-nonce-longest", "A nonce of 86 characters is the longest allowed.", "base", [line("priority.tx", "1")], [("25", "0", "25")], "25", nonce="A" * 86)
    # ---- the pricebook body is checked before the request ----
    I("body-unknown-member", "The body has a member this version does not define. Evaluation fails and there is no receipt.", "malformed", None, "schema_invalid")
    I("body-unsupported-spec", "The body is for a later version.", "future", None, "unsupported_spec")
    I("request-spec-is-a-number", "A request's spec is the version string.", "base", lambda r: r.update(spec=1))
    I("body-and-request-both-invalid", "Both inputs are invalid. The body is checked first, so the reason is the body's.", "malformed", lambda r: r["lines"][0].update(quantity=1), "schema_invalid")
    # ---- limits on graduated and volume items; discounts on fixed items ----
    Q("graduated-zero-quantity", "Zero units of a graduated item cost zero. No band priced anything, so the band list is empty.",
      "base", [line("attest.call", "0")], [("0", "0", "0")], "0", check=lambda r: r["lines"][0]["bands"] == [])
    Q("graduated-minimum-quantity", "2 units against a minimum of 5: billed for 5, all in the first band. 5 x 100 = 500.",
      "extras", [line("grad.min", "2")], [("500", "0", "500")], "500", check=lambda r: r["lines"][0]["billable_quantity"] == "5")
    Q("graduated-minimum-quantity-with-prior", "8 already used, 2 requested, billed for 5: units 9 and 10 at 100, units 11 to 13 at 50. 200 + 150 = 350.",
      "extras", [line("grad.min", "2", "8")], [("350", "0", "350")], "350")
    Q("graduated-minimum-charge", "20 already used, 5 more at 50 = 250, below the minimum charge of 300.",
      "extras", [line("grad.min", "5", "20")], [("300", "0", "300")], "300")
    Q("graduated-maximum-charge", "100 units: 10 x 100 + 90 x 50 = 5,500, above the maximum charge of 2,000.",
      "extras", [line("grad.min", "100")], [("2000", "0", "2000")], "2000")
    Q("volume-minimum-quantity", "3 units against a minimum of 20. The billable 20 picks the band, not the requested 3: 20 x 50 = 1,000.",
      "extras", [line("vol.min", "3")], [("1000", "0", "1000")], "1000", check=lambda r: r["lines"][0]["bands"] == [{"band": 2, "quantity": "20", "amount": "50"}])
    Q("volume-maximum-charge", "40 x 50 = 2,000, above the maximum charge of 1,500.",
      "extras", [line("vol.min", "40")], [("1500", "0", "1500")], "1500")
    Q("volume-zero-quantity-minimum-charge", "Zero units reach no band, and the minimum charge of 100 still applies. The band list is empty.",
      "extras", [line("vol.floor", "0")], [("100", "0", "100")], "100", check=lambda r: r["lines"][0]["bands"] == [])
    Q("discount-on-fixed-item", "A 25% entitlement on a fixed fee of 1,000.",
      "extras", [line("setup.fee", "1")], [("1000", "250", "750")], "750", entitlements=claim("launch"))
    Q("discount-stops-at-minimum-charge", "250 is raised to the minimum charge of 300; 25% off would net 225, below the minimum, "
      "so the net is held at 300 and the discount becomes 0. A line never nets below its minimum charge.",
      "extras", [line("grad.min", "5", "20")], [("300", "0", "300")], "300", entitlements=claim("launch"))
    Q("discount-partly-held-by-minimum-charge", "1,000 units: 10 x 100 + 990 x 50 = 50,500, capped at 2,000; 25% off would net 1,500, "
      "above the minimum of 300, so the discount stands.",
      "extras", [line("grad.min", "1000")], [("2000", "500", "1500")], "1500", entitlements=claim("launch"))
    # ---- books and profiles (SPEC.md 4.8, 4.9) ----
    Q("per-order-graduated", "Without the usage profile, bands count from zero in each request: 1,500 calls = 1,000 at 500 + 500 at 350 "
      "= 675,000 / 1,000 = 675. The receipt line has no prior_quantity.",
      "per_order", [line("attest.call", "1500")], [("675", "0", "675")], "675", check=lambda r: "prior_quantity" not in r["lines"][0])
    R("per-order-prior-quantity-refused", "prior_quantity on a graduated line of a pricebook without the usage profile is refused, even as 0.",
      "per_order", [line("attest.call", "1500", "0")], "prior_quantity_not_applicable")
    Q("per-order-discount-held-at-minimum-charge", "10 pages at 3 = 30, raised to the minimum charge of 50; 50% off would net 25, "
      "so the net is held at 50 and the discount is 0. Two half-size orders cannot each net below the minimum.",
      "per_order", [line("scan.page", "10")], [("50", "0", "50")], "50", entitlements=claim("half"))
    Q("per-order-discount-down-to-minimum-charge", "40 pages at 3 = 120; 50% off would net 60, above the minimum charge of 50: "
      "the discount of 60 stands.",
      "per_order", [line("scan.page", "40")], [("120", "60", "60")], "60", entitlements=claim("half"))
    Q("per-order-discount-clipped-at-minimum-charge", "20 pages at 3 = 60; 50% off would net 30, so the net is raised to 50 and the "
      "discount is 60 - 50 = 10.",
      "per_order", [line("scan.page", "20")], [("60", "10", "50")], "50", entitlements=claim("half"))
    Q("discount-of-everything", "10,000 basis points is the whole price. Net 0, and the quote succeeds.",
      "extras", [line("setup.fee", "1")], [("1000", "1000", "0")], "0", entitlements=claim("comp", "launch"), check=lambda r: r["lines"][0]["entitlement"] == "comp")


# --------------------------------------------------------------------------------------------
# Schema vectors: a pricebook body is valid or it is refused. Missing is never read as zero.
# --------------------------------------------------------------------------------------------

SCHEMA: list[dict[str, Any]] = []


def schema_case(case_id: str, description: str, mutate: Callable[[dict[str, Any]], Any] | None, reason: str | None) -> None:
    body = copy.deepcopy(BASE)
    if mutate:
        mutate(body)
    try:
        validate_pricebook(copy.deepcopy(body))
        got = None
    except PricebookError as exc:
        got = exc.reason
    assert got == reason, (case_id, got, reason)
    SCHEMA.append({"id": case_id, "description": description, "pricebook": body, "expect": {"ok": True, "pricebook_digest": digest(body)} if reason is None else {"ok": False, "reason": reason}})


def item(body: dict[str, Any], item_id: str) -> dict[str, Any]:
    return next(i for i in body["items"] if i["id"] == item_id)


def build_schema() -> None:
    S = schema_case
    bad = "schema_invalid"
    S("valid-base", "The pricebook used by the evaluation vectors.", None, None)
    S("valid-first-serial", "Serial 1 has no previous digest.", lambda b: (b.update(serial=1), b.pop("previous")), None)
    S("valid-extensions", "The extensions object is signed and otherwise ignored.", lambda b: b.update(extensions={"com.example": {"note": "anything", "n": 1}}), None)
    S("valid-no-entitlements", "Entitlements are optional.", lambda b: b.pop("entitlements"), None)
    S("valid-no-profiles", "profiles is optional. Without it the pricebook prices each request on its own.", lambda b: b.pop("profiles"), None)
    S("valid-book", "A named book.", lambda b: b.update(book="usdc"), None)
    S("valid-book-longest", "A book name of 32 characters.", lambda b: b.update(book="a" + "-0" * 15 + "z"), None)
    S("book-named-default", "The default book is written by leaving book out, so one book has one spelling.", lambda b: b.update(book="default"), bad)
    S("book-too-long", "A book name of 33 characters.", lambda b: b.update(book="a" * 33), bad)
    S("book-upper-case", "Book names are lower case.", lambda b: b.update(book="USDC"), bad)
    S("book-leading-hyphen", "A book name starts with a letter or digit.", lambda b: b.update(book="-usdc"), bad)
    S("book-empty", "An empty book name.", lambda b: b.update(book=""), bad)
    S("book-with-slash", "A book name is one path segment.", lambda b: b.update(book="a/b"), bad)
    S("book-not-a-string", "book is a string.", lambda b: b.update(book=1), bad)
    S("profiles-empty", "An empty profiles list is refused; leave it out instead.", lambda b: b.update(profiles=[]), bad)
    S("profiles-unknown", "A profile this version does not define is refused: a pricebook is never half understood.", lambda b: b.update(profiles=["usage", "metered"]), bad)
    S("profiles-repeated", "A profile named twice.", lambda b: b.update(profiles=["usage", "usage"]), bad)
    S("profiles-not-a-list", "profiles is an array.", lambda b: b.update(profiles="usage"), bad)
    S("unsupported-spec", "A pricebook for another spec version is refused as unsupported, whatever else it contains.", lambda b: (b.update(spec="pricebook.md/1.0"), b.update(new_thing=True)), "unsupported_spec")
    S("missing-amount", "A missing price is an error. It is never read as zero and never filled from another field.", lambda b: item(b, "priority.tx").pop("amount"), bad)
    S("amount-is-a-number", "Money is a digit string. A JSON number is refused, integer or not.", lambda b: item(b, "priority.tx").update(amount=25), bad)
    S("amount-decimal-string", "A decimal point in an amount is refused.", lambda b: item(b, "priority.tx").update(amount="0.25"), bad)
    S("amount-negative", "A sign in an amount is refused.", lambda b: item(b, "priority.tx").update(amount="-25"), bad)
    S("amount-leading-zero", "A leading zero in an amount is refused.", lambda b: item(b, "priority.tx").update(amount="025"), bad)
    S("amount-empty", "An empty amount is refused.", lambda b: item(b, "priority.tx").update(amount=""), bad)
    S("amount-too-long", "An amount of more than 30 digits is refused.", lambda b: item(b, "priority.tx").update(amount="1" + "0" * 30), bad)
    S("unknown-item-member", "A platform fee has no place in a seller's price list. Unknown members are refused, not ignored.", lambda b: item(b, "priority.tx").update(platform_fee_bps=250), bad)
    S("unknown-top-level-member", "Unknown top-level members are refused.", lambda b: b.update(take_rate="0.05"), bad)
    S("unknown-model", "The bare word 'tiered' means different things to different vendors and is not a model.", lambda b: item(b, "attest.call").update(model="tiered"), bad)
    S("fixed-with-per", "A fixed item has no 'per'.", lambda b: item(b, "priority.tx").update(per="1"), bad)
    S("per-zero", "'per' is at least 1.", lambda b: item(b, "sandbox.second").update(per="0"), bad)
    S("per-unit-with-bands", "A per_unit item has no bands.", lambda b: item(b, "sandbox.second").update(bands=[{"up_to": None, "amount": "1"}]), bad)
    S("bands-empty", "A banded item needs at least one band.", lambda b: item(b, "attest.call").update(bands=[]), bad)
    S("bands-not-increasing", "Band limits must strictly increase.", lambda b: item(b, "attest.call")["bands"][1].update(up_to="1000"), bad)
    S("bands-open-band-not-last", "Only the last band may be open.", lambda b: item(b, "attest.call")["bands"][0].update(up_to=None), bad)
    S("band-up-to-zero", "A band limit is at least 1.", lambda b: item(b, "trial.call")["bands"][0].update(up_to="0"), bad)
    S("band-up-to-is-a-number", "A band limit is a digit string or null.", lambda b: item(b, "trial.call")["bands"][0].update(up_to=100), bad)
    S("band-unknown-member", "A band has exactly up_to and amount.", lambda b: item(b, "trial.call")["bands"][0].update(flat_fee="5"), bad)
    S("minimum-above-maximum", "minimum_charge may not exceed maximum_charge.", lambda b: item(b, "scan.page").update(minimum_charge="6000"), bad)
    S("duplicate-item-id", "Item ids are unique.", lambda b: item(b, "free.ping").update(id="priority.tx"), bad)
    S("item-id-upper-case", "Item ids are lower case.", lambda b: item(b, "free.ping").update(id="Free.Ping"), bad)
    S("no-items", "A pricebook has at least one item.", lambda b: (b.update(items=[]), b.pop("entitlements")), bad)
    S("entitlement-unknown-item", "An entitlement may only name items in this pricebook.", lambda b: b["entitlements"][0].update(items=["no.such.item"]), bad)
    S("entitlement-zero-discount", "A discount is between 1 and 10,000 basis points.", lambda b: b["entitlements"][0].update(discount_bps=0), bad)
    S("entitlement-discount-above-100-percent", "A discount above 10,000 basis points is refused.", lambda b: b["entitlements"][0].update(discount_bps=10001), bad)
    S("entitlement-discount-is-a-string", "Basis points are a JSON integer.", lambda b: b["entitlements"][0].update(discount_bps="1500"), bad)
    S("entitlement-discount-is-true", "A boolean is not an integer.", lambda b: b["entitlements"][0].update(discount_bps=True), bad)
    S("duplicate-entitlement-id", "Entitlement ids are unique.", lambda b: b["entitlements"][1].update(id="partner"), bad)
    S("serial-one-with-previous", "Serial 1 must not name a previous pricebook.", lambda b: b.update(serial=1), bad)
    S("serial-above-one-without-previous", "Every serial after 1 names the digest it replaces.", lambda b: b.pop("previous"), bad)
    S("serial-zero", "Serials start at 1.", lambda b: (b.update(serial=0), b.pop("previous")), bad)
    S("window-empty", "valid_from must be before valid_until.", lambda b: b.update(valid_until=b["valid_from"]), bad)
    S("window-offset-timestamp", "Timestamps are UTC with a literal Z.", lambda b: b.update(valid_from="2026-10-01T00:00:00+00:00"), bad)
    S("ttl-zero", "A quote lives for at least one second.", lambda b: b.update(quote_ttl_seconds=0), bad)
    S("ttl-too-long", "A quote lives for at most 30 days.", lambda b: b.update(quote_ttl_seconds=2_592_001), bad)
    S("origin-http", "The seller origin is https.", lambda b: b["seller"].update(origin="http://api.example.com"), bad)
    S("origin-with-path", "The seller origin has no path.", lambda b: b["seller"].update(origin="https://api.example.com/pricing"), bad)
    S("origin-upper-case", "The seller origin is lower case.", lambda b: b["seller"].update(origin="https://API.example.com"), bad)
    S("asset-scale-too-large", "The asset scale is between 0 and 30.", lambda b: b["asset"].update(scale=31), bad)
    S("asset-code-lower-case", "The asset code is upper case.", lambda b: b["asset"].update(code="usd"), bad)
    S("asset-missing-scale", "The scale is stated, never assumed from the code.", lambda b: b["asset"].pop("scale"), bad)


# --------------------------------------------------------------------------------------------
# Parse vectors: the strict JSON profile, byte in, canonical bytes or a reason out.
# --------------------------------------------------------------------------------------------

PARSE: list[dict[str, Any]] = []


def parse_case(case_id: str, description: str, data: bytes, reason: str | None, canonical: bytes | None = None) -> None:
    try:
        value = strict_parse(data)
        got, out = None, canonicalize(value)
    except PricebookError as exc:
        got, out = exc.reason, None
    assert got == reason, (case_id, got, reason)
    case: dict[str, Any] = {"id": case_id, "description": description, "input_b64": b64(data)}
    try:
        case["input_text"] = data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    if reason is None:
        assert canonical is not None and out == canonical, (case_id, out, canonical)
        case["expect"] = {"ok": True, "canonical_b64": b64(out), "digest": "sha256:" + hashlib.sha256(out).hexdigest(), "is_canonical": out == data}
    else:
        case["expect"] = {"ok": False, "reason": reason}
    PARSE.append(case)


def build_schema_more() -> None:
    S = schema_case
    bad = "schema_invalid"
    origin = lambda value: (lambda b: b["seller"].update(origin=value))  # noqa: E731
    S("period-on-per-unit", "period belongs to fixed items only. An item has the members of its own model and no others.", lambda b: item(b, "sandbox.second").update(period="P1M"), bad)
    S("amount-on-graduated", "A graduated item prices by bands. An item-level amount is refused.", lambda b: item(b, "attest.call").update(amount="5"), bad)
    S("extensions-not-an-object", "extensions is an object.", lambda b: b.update(extensions=[]), bad)
    S("entitlement-item-repeated", "An entitlement lists an item once.", lambda b: b["entitlements"][0]["items"].append("attest.call"), bad)
    S("entitlement-item-not-a-string", "An entitlement's items are item ids.", lambda b: b["entitlements"][0].update(items=[5]), bad)
    S("window-year-1999", "Years before 2000 are refused.", lambda b: b.update(valid_from="1999-12-31T23:59:59Z"), bad)
    S("window-year-9999", "Year 9999 is refused.", lambda b: b.update(valid_until="9999-01-01T00:00:00Z"), bad)
    S("window-latest-valid-until", "The last second of year 9998 is the latest valid_until.", lambda b: b.update(valid_until="9998-12-31T23:59:59Z"), None)
    S("valid-origin-with-port", "An origin with a port other than 443.", origin("https://api.example.com:8443"), None)
    S("origin-default-port", "Port 443 is the default and must be left out, so that one origin has one spelling.", origin("https://api.example.com:443"), bad)
    S("origin-port-above-65535", "There is no port 65536.", origin("https://api.example.com:65536"), bad)
    S("origin-empty-label", "Two dots in a row leave an empty host label.", origin("https://api..example.com"), bad)
    S("origin-label-starts-with-hyphen", "A host label starts and ends with a letter or digit.", origin("https://-api.example.com"), bad)
    S("origin-trailing-dot", "A trailing dot is refused.", origin("https://api.example.com."), bad)
    S("valid-name-200-characters", "Text limits count Unicode code points. 200 characters outside the Basic Multilingual Plane are 200 characters, 400 UTF-16 units and 800 bytes.", lambda b: b["seller"].update(name="\U0001F4B6" * 200), None)
    S("name-201-characters", "201 characters is one too many.", lambda b: b["seller"].update(name="\U0001F4B6" * 201), bad)
    S("spec-is-a-number", "spec is the version string. A value of another type is not a later version; it is an invalid body. Found by differential testing: two implementations by one author both accepted this, and a third written from the text did not.", lambda b: b.update(spec=1), bad)
    S("spec-is-null", "A null spec is refused.", lambda b: b.update(spec=None), bad)
    S("spec-is-an-array", "An array holding the version string is not the version string.", lambda b: b.update(spec=[SPEC]), bad)
    S("unit-upper-case", "unit is lower-case letters, digits and underscores.", lambda b: item(b, "attest.call").update(unit="Call"), bad)
    S("period-lower-case", "A period is written P, a count, and one of D, W, M, Y.", lambda b: item(b, "retainer.month").update(period="p1m"), bad)
    S("period-zero", "A period of zero length is refused.", lambda b: item(b, "retainer.month").update(period="P0M"), bad)
    S("entitlement-proof-not-an-identifier", "proof is an identifier.", lambda b: b["entitlements"][0].update(proof="VC"), bad)
    S("minimum-charge-on-fixed", "A fixed item has no limits: its amount is its price.", lambda b: item(b, "priority.tx").update(minimum_charge="5"), bad)
    S("valid-origin-host-253-characters", "A host of exactly 253 characters.", origin("https://" + ".".join(["a" * 63] * 3 + ["a" * 61])), None)
    S("origin-host-254-characters", "A host of 254 characters is one too many.", origin("https://" + ".".join(["a" * 63] * 3 + ["a" * 62])), bad)
    S("origin-label-64-characters", "A host label is at most 63 characters.", origin("https://" + "a" * 64 + ".example"), bad)
    S("origin-port-leading-zero", "A port has no leading zero.", origin("https://api.example.com:08443"), bad)
    S("bands-65", "At most 64 bands.", lambda b: item(b, "attest.call").update(bands=[{"up_to": str(n), "amount": "1"} for n in range(1, 66)]), bad)
    S("entitlements-65", "At most 64 entitlements.", lambda b: b.update(entitlements=[{"id": f"e{n}", "discount_bps": 100, "items": ["attest.call"]} for n in range(65)]), bad)
    S("items-1025", "At most 1,024 items.", lambda b: (b.pop("entitlements"), b.update(items=[{"id": f"i{n}", "model": "fixed", "amount": "1"} for n in range(1025)])), bad)


def build_parse() -> None:
    P = parse_case
    P("canonical-object", "Already canonical: sorted keys, no white space.", b'{"a":1,"b":[true,false,null],"c":"x"}', None, b'{"a":1,"b":[true,false,null],"c":"x"}')
    P("whitespace-and-key-order", "White space and key order are legal to parse and are removed by canonicalization.", b' {\n  "b" : 2,\n  "a" : 1\n}\n', None, b'{"a":1,"b":2}')
    P("key-order-is-by-code-unit", "Upper case sorts before lower case, digits before both.", b'{"b":0,"B":0,"1":0,"a":0,"_":0}', None, b'{"1":0,"B":0,"_":0,"a":0,"b":0}')
    P("nested-key-order", "Keys are sorted at every level.", b'{"z":{"y":1,"x":2},"a":[{"d":1,"c":2}]}', None, b'{"a":[{"c":2,"d":1}],"z":{"x":2,"y":1}}')
    P("largest-safe-integer", "2^53 - 1 is the largest integer allowed.", b"[9007199254740991,-9007199254740991]", None, b"[9007199254740991,-9007199254740991]")
    P("integer-above-safe-range", "2^53 is refused: it is where JSON numbers stop being exact everywhere.", b"[9007199254740992]", "integer_out_of_range")
    P("integer-far-above-safe-range", "A 40-digit integer is refused, not rounded.", b"[1234567890123456789012345678901234567890]", "integer_out_of_range")
    P("negative-zero", "-0 parses as the integer 0.", b"[-0]", None, b"[0]")
    P("decimal-number", "A decimal number is refused.", b'{"price":0.005}', "non_integer_number")
    P("decimal-number-that-looks-whole", "1.0 is refused. Some schema validators call it an integer; this profile does not.", b'{"price":1.0}', "non_integer_number")
    P("exponent-number", "An exponent is refused even when the value is whole.", b'{"price":1e3}', "non_integer_number")
    P("duplicate-key", "A repeated key is refused. Parsers disagree on which value wins.", b'{"amount":"1","amount":"100"}', "duplicate_key")
    P("duplicate-key-nested", "A repeated key is refused at any depth.", b'{"a":[{"k":1,"k":2}]}', "duplicate_key")
    P("duplicate-key-by-escape", "A key spelled with an escape is the same key.", b'{"a":1,"\\u0061":2}', "duplicate_key")
    P("proto-key", "__proto__ is an ordinary key and must survive as one.", b'{"__proto__":{"x":1},"a":1}', None, b'{"__proto__":{"x":1},"a":1}')
    P("non-ascii-key", "Object keys are ASCII, so key order never depends on UTF-16 against code point order.", '{"prix_€":1}'.encode(), "non_ascii_key")
    P("non-ascii-key-by-escape", "A key is judged after its escapes are decoded. This one is ASCII on the wire and not ASCII as a name.", b'{"\\u00e9":1}', "non_ascii_key")
    P("non-ascii-value", "String values may hold any Unicode text and are written as literal UTF-8.", '{"name":"Zoë 価格 💶"}'.encode(), None, '{"name":"Zoë 価格 💶"}'.encode())
    P("escapes-normalized", "Escapes that are not required are written literally; upper-case hex becomes the character.", b'{"s":"\\u00E9\\/\\u0041"}', None, '{"s":"é/A"}'.encode())
    P("control-characters", "Control characters use the short escapes where they exist and lower-case \\u00xx otherwise.", b'{"s":"\\u0008\\u0009\\u000A\\u000C\\u000D\\u001F\\u0000\\"\\\\"}', None, b'{"s":"\\b\\t\\n\\f\\r\\u001f\\u0000\\"\\\\"}')
    P("delete-and-line-separator", "U+007F and U+2028 are not escaped.", b'{"s":"\\u007f\\u2028"}', None, '{"s":"\x7f\u2028"}'.encode())
    P("surrogate-pair-escape", "An escaped surrogate pair becomes one character in UTF-8.", b'{"s":"\\ud83d\\udcb6"}', None, '{"s":"💶"}'.encode())
    P("lone-surrogate-in-key", "A member name with an unpaired surrogate is not text. It is reported as an invalid string, not as a non-ASCII key.", b'{"\\ud800":1}', "invalid_string")
    P("lone-surrogate-escape", "A lone surrogate is not text and is refused.", b'{"s":"\\ud83d"}', "invalid_string")
    P("invalid-utf8", "Bytes that are not UTF-8 are refused.", b'{"s":"\xff"}', "invalid_utf8")
    P("byte-order-mark", "A byte order mark is refused.", b'\xef\xbb\xbf{"a":1}', "malformed_json")
    P("trailing-comma", "A trailing comma is refused.", b'{"a":1,}', "malformed_json")
    P("not-a-number", "NaN is not JSON.", b'{"a":NaN}', "malformed_json")
    P("leading-zero", "A leading zero is not JSON.", b'{"a":01}', "malformed_json")
    P("single-quotes", "Single-quoted strings are not JSON.", b"{'a':1}", "malformed_json")
    P("raw-control-character", "A raw tab inside a string is not JSON.", b'{"a":"x\ty"}', "malformed_json")
    P("trailing-data", "Anything after the value is refused.", b'{"a":1}{"b":2}', "malformed_json")
    P("empty-input", "Empty input is refused.", b"", "malformed_json")
    P("depth-at-limit", "32 nested containers are allowed.", b"[" * 32 + b"]" * 32, None, b"[" * 32 + b"]" * 32)
    P("depth-over-limit", "33 nested containers are refused.", b"[" * 33 + b"]" * 33, "too_deep")


# --------------------------------------------------------------------------------------------
# Verify vectors: a signed file, a key set, an optional pinned digest.
# --------------------------------------------------------------------------------------------

VERIFY: list[dict[str, Any]] = []


def envelope(body: Any, signatures: list[dict[str, Any]]) -> bytes:
    return canonicalize({"pricebook": body, "signatures": signatures})


def sig_entry(key: dict[str, Any], message: bytes, **over: Any) -> dict[str, Any]:
    out = {"alg": "Ed25519", "key_id": key["key_id"], "sig": b64url_encode(key["private"].sign(message))}
    out.update(over)
    return out


def verify_case(case_id: str, description: str, data: bytes, expect: str, jwks: Any = None, pin: str | None = None, origin: str | None = None, key_id_is: str | None = None, book: str | None = None) -> None:
    jwks = JWKS_1 if jwks is None else jwks
    result = verify_file(data, jwks, pin, origin, book)
    assert key_id_is is None or result.get("key_id") == key_id_is, (case_id, result)
    body = result.pop("pricebook", None)
    if expect == "verified":
        assert result["result"] == "verified", (case_id, result)
        assert body is not None and result["pricebook_digest"] == digest(body)
    else:
        assert result == {"result": "failed", "reason": expect}, (case_id, result)
    case: dict[str, Any] = {"id": case_id, "description": description, "file_b64": b64(data)}
    if isinstance(jwks, bytes):
        case["keys_b64"] = b64(jwks)
    else:
        case["keys"] = jwks
    if pin is not None:
        case["pin"] = pin
    if origin is not None:
        case["origin"] = origin
    if book is not None:
        case["book"] = book
    case["expect"] = result
    VERIFY.append(case)


def build_verify() -> None:
    V = verify_case
    good = sign_pricebook(copy.deepcopy(BASE), KEY_1["seed"])
    base_digest = digest(BASE)
    message = signing_input(BASE)
    V("signed-file", "A canonical file with one valid Ed25519 signature from a key in the seller's key set.", good, "verified")
    V("signed-file-with-matching-pin", "The same file, and the digest pinned by PRICEBOOK.md matches.", good, "verified", pin=base_digest)
    V("pin-mismatch", "The file is validly signed but is not the one PRICEBOOK.md pins.", good, "digest_mismatch", pin="sha256:" + "00" * 32)
    V("origin-matches", "The key set was fetched from the origin the pricebook names as its seller.", good, "verified", origin="https://api.example.com")
    V("origin-mismatch", "The file is validly signed by the keys given, but those keys were served by a different origin than the one the pricebook claims to speak for.",
      good, "origin_mismatch", origin="https://prices.example.net")
    V("origin-mismatch-by-port", "An origin includes its port. A different port is a different origin.", good, "origin_mismatch", origin="https://api.example.com:8443")
    V("pretty-printed-file", "The same content, indented. The published bytes must be the canonical bytes.",
      json.dumps(json.loads(good), indent=2).encode(), "non_canonical")
    V("trailing-newline", "One newline after the canonical bytes is still not canonical.", good + b"\n", "non_canonical")
    tampered = copy.deepcopy(BASE)
    item(tampered, "priority.tx")["amount"] = "1"
    V("price-changed-after-signing", "One amount was edited after signing. The file is canonical and well formed; the signature no longer covers it.",
      envelope(tampered, json.loads(good)["signatures"]), "signature_invalid")
    V("signed-by-unknown-key", "A valid signature from a key that is not in the seller's key set.", sign_pricebook(copy.deepcopy(BASE), KEY_2["seed"]), "no_trusted_signature")
    V("key-id-of-another-key", "The signature is from an untrusted key but claims the trusted key's id.",
      envelope(BASE, [sig_entry(KEY_2, message, key_id=KEY_1["key_id"])]), "signature_invalid")
    V("signature-without-context", "The signature covers the canonical body alone, without the context line. Refused.",
      envelope(BASE, [sig_entry(KEY_1, canonicalize(BASE))]), "signature_invalid")
    good_sig = KEY_1["private"].sign(message)
    V("signature-truncated", "A 63-byte signature. An Ed25519 signature is exactly 64 bytes.",
      envelope(BASE, [{"alg": "Ed25519", "key_id": KEY_1["key_id"], "sig": b64url_encode(good_sig[:63])}]), "signature_invalid")
    V("signature-with-extra-byte", "A valid signature followed by one more byte.",
      envelope(BASE, [{"alg": "Ed25519", "key_id": KEY_1["key_id"], "sig": b64url_encode(good_sig + b"\x00")}]), "signature_invalid")
    group_order = 2**252 + 27742317777372353535851937790883648493
    malleable = good_sig[:32] + (int.from_bytes(good_sig[32:], "little") + group_order).to_bytes(32, "little")
    V("signature-malleable-scalar", "The scalar S has the group order added to it. The equation still balances, and RFC 8032 requires S below the order, so this is refused. Accepting it would give one pricebook two valid signatures from one signing.",
      envelope(BASE, [{"alg": "Ed25519", "key_id": KEY_1["key_id"], "sig": b64url_encode(malleable)}]), "signature_invalid")
    spelled = b64url_encode(good_sig)
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    respelled = spelled[:-1] + alphabet[alphabet.index(spelled[-1]) | 1]
    assert respelled != spelled and len(spelled) == 86
    V("signature-base64-not-canonical", "The last base64url character has unused low bits set. A lenient decoder gives the same 64 bytes; the spelling is still refused, so one signature has one spelling.",
      envelope(BASE, [{"alg": "Ed25519", "key_id": KEY_1["key_id"], "sig": respelled}]), "signature_invalid")
    V("unknown-algorithm-only", "The only signature uses an algorithm this version does not know.",
      envelope(BASE, [sig_entry(KEY_1, message, alg="ML-DSA-65")]), "no_trusted_signature")
    V("unknown-algorithm-beside-valid", "An unknown algorithm is skipped when a valid Ed25519 signature is also present.",
      envelope(BASE, [{"alg": "ML-DSA-65", "key_id": KEY_1["key_id"], "sig": "AAAA"}, sig_entry(KEY_1, message)]), "verified")
    V("second-signature-valid", "The first Ed25519 signature is wrong and the second is right. One valid signature is enough.",
      envelope(BASE, [sig_entry(KEY_1, b"something else"), sig_entry(KEY_1, message)]), "verified")
    V("two-keys-in-set", "The key set holds two keys, as during rotation. A signature from either verifies.",
      sign_pricebook(copy.deepcopy(BASE), KEY_2["seed"]), "verified", jwks={"keys": [KEY_1["jwk"], KEY_2["jwk"]]})
    V("no-signatures", "An empty signature list is refused.", envelope(BASE, []), "schema_invalid")
    V("unknown-file-member", "A file has exactly two members: pricebook and signatures.",
      canonicalize({**json.loads(good), "note": "unsigned extra"}), "schema_invalid")
    V("bare-body", "A pricebook body published without its signature envelope.", canonicalize(BASE), "schema_invalid")
    future = {**copy.deepcopy(BASE), "spec": "pricebook.md/1.0"}
    V("unsupported-spec", "A file for a later spec version. Its signature is otherwise in order.", envelope(future, [sig_entry(KEY_1, signing_input(future))]), "unsupported_spec")
    V("duplicate-key-in-file", "A repeated member. One parser would see 25, another 1.",
      good.replace(b'"amount":"25","id":"priority.tx"', b'"amount":"25","amount":"1","id":"priority.tx"'), "duplicate_key")
    V("decimal-number-in-file", "A decimal number anywhere in the file.", good.replace(b'"scale":2', b'"scale":2.0'), "non_integer_number")
    V("key-set-not-a-jwk-set", "The key set is not a JWK Set.", good, "keys_invalid", jwks={"key": KEY_1["jwk"]})
    V("key-set-bad-key", "An Ed25519 key whose x member is not 32 bytes.", good, "keys_invalid", jwks={"keys": [{"kty": "OKP", "crv": "Ed25519", "x": "AAAA"}]})
    V("key-set-other-key-types-ignored", "Keys of other types in the set are skipped.", good, "verified",
      jwks={"keys": [{"kty": "EC", "crv": "P-256", "x": "AA", "y": "AA"}, KEY_1["jwk"]]})
    build_verify_books(good)


def build_verify_books(good: bytes) -> None:
    """Books (SPEC.md 4.8) and min_serial (SPEC.md 5.3). BASE is the default book, serial 3."""
    V = verify_case
    keys = [KEY_1["jwk"]]
    named = sign_pricebook(copy.deepcopy(PER_ORDER), KEY_1["seed"])
    V("book-default-asked", "The default book, fetched from the default path.", good, "verified", book="default", origin="https://api.example.com")
    V("book-named-asked", "A named book, fetched from its own path.", named, "verified", book="per-order", origin="https://api.example.com")
    V("book-mismatch-named-for-default", "A named book served at the default path. Both are signed by the seller; the consumer asked for the other one.",
      named, "book_mismatch", book="default")
    V("book-mismatch-default-for-named", "The default book served at a named book's path.", good, "book_mismatch", book="per-order")
    V("book-mismatch-other-name", "One named book served at another's path.", named, "book_mismatch", book="usdc")
    V("book-not-checked", "Without a book to compare, a named book verifies; a consumer that fetched it from a path gives the book.", named, "verified")
    V("min-serial-below", "The key set raises the default book's min_serial to 4. Serial 3 is withdrawn, though its signature is valid.",
      good, "serial_revoked", jwks={"keys": keys, "min_serial": {"default": 4}})
    V("min-serial-equal", "min_serial 3 and serial 3: still in force.", good, "verified", jwks={"keys": keys, "min_serial": {"default": 3}})
    V("min-serial-other-book", "A min_serial for another book does not touch this one.", good, "verified", jwks={"keys": keys, "min_serial": {"per-order": 9}})
    V("min-serial-named-book", "A named book at serial 1 under min_serial 2 for that book.", named, "serial_revoked",
      jwks={"keys": keys, "min_serial": {"per-order": 2}}, book="per-order")
    V("min-serial-after-signature", "A wrong signature on a withdrawn serial reports the signature: min_serial is checked last.",
      envelope(BASE, [sig_entry(KEY_1, b"something else")]), "signature_invalid", jwks={"keys": keys, "min_serial": {"default": 4}})
    V("min-serial-highest", "The largest min_serial allowed, 2^53 - 1.", good, "serial_revoked", jwks={"keys": keys, "min_serial": {"default": 9007199254740991}})
    V("min-serial-zero", "A min_serial of 0 is malformed; serials start at 1.", good, "keys_invalid", jwks={"keys": keys, "min_serial": {"default": 0}})
    V("min-serial-too-large", "A min_serial of 2^53 is outside the integers strict JSON allows, so the key set is refused while it is read. "
      "Given as bytes, since not every JSON parser reads 2^53 exactly.",
      good, "integer_out_of_range", jwks=json.dumps({"keys": keys, "min_serial": {"default": 2**53}}, separators=(",", ":")).encode())
    V("min-serial-string", "A min_serial value is an integer, not a string.", good, "keys_invalid", jwks={"keys": keys, "min_serial": {"default": "4"}})
    V("min-serial-bad-book", "A min_serial key that is not a book name.", good, "keys_invalid", jwks={"keys": keys, "min_serial": {"Default": 4}})
    V("min-serial-not-an-object", "min_serial is an object.", good, "keys_invalid", jwks={"keys": keys, "min_serial": [4]})
    V("min-serial-too-many", "At most 64 books in min_serial.", good, "keys_invalid",
      jwks={"keys": keys, "min_serial": {f"b{n}": 1 for n in range(65)}})
    V("min-serial-sixty-four", "64 books in min_serial is allowed.", good, "verified",
      jwks={"keys": keys, "min_serial": {f"b{n}": 9 for n in range(64)}})
    unsupported = {**copy.deepcopy(BASE), "spec": "pricebook.md/0.1"}
    V("previous-draft", "A file for the previous draft, pricebook.md/0.1. Drafts are not mixed.",
      envelope(unsupported, [sig_entry(KEY_1, b"pricebook.md/0.1/pricebook\n" + canonicalize(unsupported))]), "unsupported_spec")


def jwk_for(raw: bytes) -> dict[str, str]:
    return {"kty": "OKP", "crv": "Ed25519", "x": b64url_encode(raw)}


def build_verify_more() -> None:
    V = verify_case
    good = sign_pricebook(copy.deepcopy(BASE), KEY_1["seed"])
    message = signing_input(BASE)
    both = {"keys": [KEY_1["jwk"], KEY_2["jwk"]]}
    entry = sig_entry(KEY_1, message)

    # ---- the signature list ----
    V("two-valid-signatures", "Two valid signatures from two trusted keys. The key reported is that of the first valid entry in the list.",
      envelope(BASE, [sig_entry(KEY_2, message), entry]), "verified", jwks=both, key_id_is=KEY_2["key_id"])
    V("unknown-algorithm-long-signature", "A later algorithm with a 10,480-character signature, beside a valid Ed25519 one. The entry is well formed, so it is skipped.",
      envelope(BASE, [{"alg": "SLH-DSA-SHA2-128s", "key_id": KEY_1["key_id"], "sig": "A" * 10480}, entry]), "verified")
    V("rotation-old-key-removed-new-key-second", "During rotation the file is signed by the old key and then the new one, and the seller has already removed the old key. The untrusted entry is passed over: the key reported is the new key, though its entry is second.",
      envelope(BASE, [sig_entry(KEY_1, message), sig_entry(KEY_2, message)]), "verified", jwks={"keys": [KEY_2["jwk"]]}, key_id_is=KEY_2["key_id"])
    V("rotation-old-key-removed-too-early", "The file is signed only by the old key, which the seller has removed. It can no longer be verified against the origin, which is why section 5.3 says how long a key must stay.",
      good, "no_trusted_signature", jwks={"keys": [KEY_2["jwk"]]})
    V("nine-signatures", "At most 8 signature entries.", envelope(BASE, [entry] * 9), "schema_invalid")
    V("nine-signatures-and-later-spec", "The file is judged before its body (section 6, step 3): too many signature entries is schema_invalid even when the body is for a later version.", envelope({**copy.deepcopy(BASE), "spec": "pricebook.md/1.0"}, [entry] * 9), "schema_invalid")
    V("signature-entry-unknown-member", "A signature entry has alg, key_id and sig and nothing else.", envelope(BASE, [{**entry, "note": "x"}]), "schema_invalid")

    V("signature-alg-bad-characters", "alg is letters, digits and hyphens. An entry that breaks the entry rules makes the file invalid, whatever its algorithm.",
      envelope(BASE, [{**entry, "alg": "Ed_25519"}, entry]), "schema_invalid")
    V("signature-key-id-too-short", "A key id is 43 characters.", envelope(BASE, [{**entry, "key_id": entry["key_id"][:42]}, entry]), "schema_invalid")
    V("key-set-kty-not-a-string", "A key whose kty is not the string OKP is skipped, whatever else it holds.", good, "verified",
      jwks={"keys": [{"kty": 1, "crv": "Ed25519", "x": "AAAA"}, KEY_1["jwk"]]})
    # ---- the key set as a file ----
    pretty = json.dumps(JWKS_1, indent=2).encode()
    V("key-set-as-bytes", "The key set as fetched. Unlike the pricebook file it need not be canonical.", good, "verified", jwks=pretty)
    V("key-set-duplicate-member", "The key set is read under the strict profile. A repeated member is refused: one parser would trust the first list of keys and another the second.",
      good, "duplicate_key", jwks=b'{"keys":[],"keys":[' + json.dumps(KEY_1["jwk"]).encode() + b"]}")
    V("key-set-entry-not-an-object", "Every entry of keys is an object.", good, "keys_invalid", jwks={"keys": [1]})
    V("key-set-ed25519-key-without-x", "An Ed25519 key with no x member.", good, "keys_invalid", jwks={"keys": [{"kty": "OKP", "crv": "Ed25519"}]})
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    x = KEY_1["jwk"]["x"]
    respelled = x[:-1] + alphabet[alphabet.index(x[-1]) | 1]
    assert respelled != x
    V("key-set-x-not-canonical-base64", "The last character of x has unused low bits set. Its key id would differ from the real key's, so the spelling is refused.",
      good, "keys_invalid", jwks={"keys": [{**KEY_1["jwk"], "x": respelled}]})

    # ---- public keys that libraries disagree about ----
    base_point = curve.decode(bytes.fromhex("58" + "66" * 31))
    assert base_point is not None
    torsion = None
    for y in range(2, 200):
        candidate = curve.decode(y.to_bytes(32, "little"))
        if candidate is not None:
            torsion = curve.multiply(curve.ORDER, candidate)
            if curve.multiply(4, torsion) != curve.IDENTITY:
                break
    assert torsion is not None and curve.multiply(8, torsion) == curve.IDENTITY and curve.multiply(4, torsion) != curve.IDENTITY
    small = [curve.encode(curve.multiply(k, torsion)) for k in range(8)]
    assert len(set(small)) == 8
    assert small[0] == bytes([1]) + bytes(31)  # the identity
    assert small[4] == (curve.P - 1).to_bytes(32, "little")  # the point of order 2
    assert bytes(32) in (small[2], small[6])  # a point of order 4 has y = 0
    names = {0: "identity", 4: "order-2", 2: "order-4-a", 6: "order-4-b", 1: "order-8-a", 3: "order-8-b", 5: "order-8-c", 7: "order-8-d"}
    for k in (0, 4, 2, 6, 1, 3, 5, 7):
        V(f"key-small-order-{names[k]}", "A public key of small order. For such a key a fixed signature verifies every message, so the key is refused, and the key set with it, even though a good key and a good signature are also present.",
          good, "keys_invalid", jwks={"keys": [KEY_1["jwk"], jwk_for(small[k])]})
    identity_jwk = jwk_for(small[0])
    forged_body = copy.deepcopy(BASE)
    item(forged_body, "priority.tx")["amount"] = "0"
    V("forgery-with-identity-key", "Why small-order keys are refused. The key is the identity point and the signature is the identity point with S = 0. Verifiers that do not refuse the key accept this signature for any pricebook at all.",
      envelope(forged_body, [{"alg": "Ed25519", "key_id": key_id(identity_jwk["x"]), "sig": b64url_encode(small[0] + bytes(32))}]), "keys_invalid", jwks={"keys": [identity_jwk]})
    V("key-y-not-below-prime", "The y coordinate is p + 1, a second spelling of y = 1. A key has one encoding.",
      good, "keys_invalid", jwks={"keys": [KEY_1["jwk"], jwk_for((curve.P + 1).to_bytes(32, "little"))]})
    V("key-zero-x-with-sign-bit", "y = 1 with the sign bit set. x is 0, which has no negative.",
      good, "keys_invalid", jwks={"keys": [KEY_1["jwk"], jwk_for(bytes([1]) + bytes(30) + bytes([0x80]))]})
    off_curve = next(y for y in range(2, 200) if curve.decode(y.to_bytes(32, "little")) is None)
    V("key-not-on-curve", f"y = {off_curve} has no matching x. These bytes are not a point.",
      good, "keys_invalid", jwks={"keys": [KEY_1["jwk"], jwk_for(off_curve.to_bytes(32, "little"))]})

    # ---- a signature only the cofactored equation accepts ----
    seed_hash = hashlib.sha512(KEY_1["seed"]).digest()
    a = (int.from_bytes(seed_hash[:32], "little") & ((1 << 254) - 8)) | (1 << 254)
    public = curve.multiply(a, base_point)
    assert b64url_encode(curve.encode(public)) == KEY_1["jwk"]["x"]
    r = int.from_bytes(hashlib.sha512(b"pricebook.md vector: torsion in R").digest(), "little") % curve.ORDER
    big_r = curve.add(curve.multiply(r, base_point), torsion)
    k = int.from_bytes(hashlib.sha512(curve.encode(big_r) + curve.encode(public) + message).digest(), "little") % curve.ORDER
    big_s = (r + k * a) % curve.ORDER
    left = curve.multiply(big_s, base_point)
    right = curve.add(big_r, curve.multiply(k, public))
    assert left != right and curve.multiply(8, left) == curve.multiply(8, right)
    V("signature-torsion-in-r", "R carries a component of order 8. [8][S]B = [8]R + [8][k]A holds and [S]B = R + [k]A does not. Only the second equation is accepted, so this is refused. A verifier using the first would accept a file that others reject.",
      envelope(BASE, [{"alg": "Ed25519", "key_id": KEY_1["key_id"], "sig": b64url_encode(curve.encode(big_r) + big_s.to_bytes(32, "little"))}]), "signature_invalid")
    k0 = int.from_bytes(hashlib.sha512(small[0] + curve.encode(public) + message).digest(), "little") % curve.ORDER
    assert curve.multiply(k0 * a % curve.ORDER, base_point) == curve.add(curve.IDENTITY, curve.multiply(k0, public))
    V("signature-r-is-identity", "R is the identity point and S = k x a, which satisfies the equation. Only the key holder can make this, by signing with a nonce of zero. R of small order is refused, as stricter libraries already do.",
      envelope(BASE, [{"alg": "Ed25519", "key_id": KEY_1["key_id"], "sig": b64url_encode(small[0] + (k0 * a % curve.ORDER).to_bytes(32, "little"))}]), "signature_invalid")
    plain_r = curve.multiply(r, base_point)
    k2 = int.from_bytes(hashlib.sha512(curve.encode(plain_r) + curve.encode(public) + message).digest(), "little") % curve.ORDER
    V("signature-from-another-signer", "A signature made by different software with a different nonce. Ed25519 signing need not be deterministic; any signature that satisfies the equation verifies.",
      envelope(BASE, [{"alg": "Ed25519", "key_id": KEY_1["key_id"], "sig": b64url_encode(curve.encode(plain_r) + ((r + k2 * a) % curve.ORDER).to_bytes(32, "little"))}]), "verified")


# --------------------------------------------------------------------------------------------
# Pin vectors: the front matter of PRICEBOOK.md.
# --------------------------------------------------------------------------------------------

PIN: list[dict[str, Any]] = []


def pin_case(case_id: str, description: str, markdown: str | bytes, reason: str | None) -> None:
    try:
        got, pin = None, parse_pin(markdown)
    except PricebookError as exc:
        got, pin = exc.reason, None
    assert got == reason, (case_id, got, reason)
    if isinstance(markdown, str):
        assert parse_pin(markdown.encode("utf-8")) == pin if reason is None else True
    source = {"markdown": markdown} if isinstance(markdown, str) else {"markdown_b64": b64(markdown)}
    PIN.append({"id": case_id, "description": description, **source, "expect": {"ok": True, "pin": pin} if reason is None else {"ok": False, "reason": reason}})


def build_pin() -> None:
    url = "https://api.example.com/.well-known/pricebook.json"
    d = digest(BASE)
    head = f'---\npricebook_spec: "{SPEC}"\npricebook_url: "{url}"\npricebook_digest: "{d}"\n---\n'
    K = pin_case
    K("front-matter", "The three required fields, then Markdown.", head + "\n# Prices\n\nSee the signed file.\n", None)
    K("front-matter-crlf", "CRLF line endings are accepted.", (head + "\n# Prices\n").replace("\n", "\r\n"), None)
    K("front-matter-extra-field", "Other well-formed fields are skipped.", head.replace("---\n", '---\ntitle: "Example Vendor"\n', 1), None)
    K("prices-in-the-body-are-ignored", "Whatever the Markdown body says about prices, only the pin is read.", head + "\n| item | price |\n|---|---|\n| priority.tx | FREE!! |\n", None)
    K("no-front-matter", "A file without front matter pins nothing.", "# Prices\n\npriority.tx costs 0.25 USD\n", "pin_invalid")
    K("front-matter-not-closed", "The front matter never ends.", head.rsplit("---\n", 1)[0], "pin_invalid")
    K("unquoted-value", "Every value is a double-quoted string, so nothing is left to YAML type guessing.", head.replace(f'"{d}"', d), "pin_invalid")
    K("missing-digest", "The digest is required.", head.replace(f'pricebook_digest: "{d}"\n', ""), "pin_invalid")
    K("upper-case-digest", "The digest is lower-case hex.", head.replace(d, d.upper().replace("SHA256", "sha256")), "pin_invalid")
    K("http-url", "The pricebook URL is https.", head.replace("https://", "http://"), "pin_invalid")
    K("repeated-field", "A field given twice is refused.", head.replace("---\n", f'---\npricebook_digest: "{d}"\n', 1), "pin_invalid")
    K("unsupported-spec", "A pin for a later spec version.", head.replace(SPEC, "pricebook.md/1.0"), "unsupported_spec")
    K("unsupported-spec-and-nothing-else", "The spec field is judged before the others, so a later version may change them.", '---\npricebook_spec: "pricebook.md/1.0"\nlocation: "elsewhere"\n---\n', "unsupported_spec")
    K("missing-url", "The URL is required.", head.replace(f'pricebook_url: "{url}"\n', ""), "pin_invalid")
    K("repeated-unknown-field", "A repeated field is refused even when it is one this version skips.", head.replace("---\n", '---\ntitle: "a"\ntitle: "b"\n', 1), "pin_invalid")
    K("non-ascii-value", "Skipped fields may hold any text.", head.replace("---\n", '---\ntitle: "Zo\u00eb \u4fa1\u683c"\n', 1), None)
    K("value-2048-characters", "A value of 2,048 characters, counted as Unicode code points.", head.replace("---\n", '---\ntitle: "' + "\U0001F4B6" * 2048 + '"\n', 1), None)
    K("value-2049-characters", "A value of 2,049 characters is one too many.", head.replace("---\n", '---\ntitle: "' + "\U0001F4B6" * 2049 + '"\n', 1), "pin_invalid")
    K("escaped-quote-in-value", "There are no escapes. A backslash in a value is refused.", head.replace("---\n", '---\ntitle: "a\\"b"\n', 1), "pin_invalid")
    K("mixed-line-endings", "LF and CRLF may be mixed.", head.replace("---\n", "---\r\n", 1), None)
    K("lone-carriage-return", "A carriage return that is not followed by a line feed is a control character inside the line.", head.replace('"\npricebook_url', '"\rpricebook_url'), "pin_invalid")
    K("space-after-closing-quote", "Nothing follows the closing quote.", head.replace(f'"{d}"', f'"{d}" '), "pin_invalid")
    K("invalid-utf8", "The file is UTF-8, all of it, including the part after the pin.", head.encode() + b"\n# Prices \xff\n", "invalid_utf8")
    K("unsupported-spec-with-unreadable-line", "A later version with a line this version cannot read. The line rules come first, so this is an invalid pin, not an unsupported one.",
      '---\npricebook_spec: "pricebook.md/1.0"\npricebook_keys: [a, b]\n---\n', "pin_invalid")
    K("closing-line-without-newline", "The file ends at the closing line with no line ending.", head.rstrip("\n"), None)
    K("closing-line-with-lone-carriage-return", "The file ends with a carriage return and no line feed. The carriage return is part of the line, which is then not the closing line.", head.rstrip("\n") + "\r", "pin_invalid")
    K("url-longest", "A URL of https:// and 2,040 more characters.", head.replace(url, "https://" + "a" * 2040), None)
    K("url-too-long", "One character more.", head.replace(url, "https://" + "a" * 2041), "pin_invalid")
    K("byte-order-mark", "A byte order mark means the first line is not ---.", b"\xef\xbb\xbf" + head.encode(), "pin_invalid")


# --------------------------------------------------------------------------------------------
# Succession vectors: what a consumer that remembers the last accepted pricebook must refuse.
# --------------------------------------------------------------------------------------------

SUCCESSION: list[dict[str, Any]] = []


def succession_case(case_id: str, description: str, known: dict[str, Any] | None, candidate: dict[str, Any], expect: str) -> None:
    try:
        got = check_succession(known, candidate)
    except PricebookError as exc:
        got = exc.reason
    assert got == expect, (case_id, got, expect)
    ok = expect in ("first", "unchanged", "advanced")
    SUCCESSION.append({"id": case_id, "description": description, "known": known, "candidate": candidate, "expect": {"ok": True, "result": expect} if ok else {"ok": False, "reason": expect}})


def build_succession() -> None:
    S = succession_case
    known = {"serial": 3, "digest": digest(BASE)}
    four = {**copy.deepcopy(BASE), "serial": 4, "previous": digest(BASE), "valid_from": "2026-10-08T00:00:00Z", "valid_until": "2026-10-15T00:00:00Z"}
    S("first-contact", "Nothing is remembered for this origin yet.", None, copy.deepcopy(BASE), "first")
    S("same-pricebook", "The same serial and the same digest.", known, copy.deepcopy(BASE), "unchanged")
    S("next-serial", "Serial 4 names serial 3's digest as its predecessor.", known, four, "advanced")
    S("next-serial-wrong-predecessor", "Serial 4 does not descend from the serial 3 this consumer accepted.", known, {**four, "previous": "sha256:" + "cd" * 32}, "previous_mismatch")
    S("serial-gap", "Serial 9 after serial 3. The consumer missed the ones between and cannot check the chain; it accepts.", known, {**four, "serial": 9, "previous": "sha256:" + "cd" * 32}, "advanced")
    older = {**copy.deepcopy(BASE), "serial": 2}
    S("rollback", "A validly signed older pricebook is offered after a newer one was accepted. Old prices do not come back.", known, older, "serial_rollback")
    changed = copy.deepcopy(BASE)
    item(changed, "priority.tx")["amount"] = "1"
    S("two-pricebooks-one-serial", "A different pricebook under a serial already accepted.", known, changed, "serial_conflict")
    first = {k: v for k, v in copy.deepcopy(BASE).items() if k != "previous"}
    first["serial"] = 1
    S("rollback-to-first", "Serial 1 after serial 3.", known, first, "serial_rollback")


# --------------------------------------------------------------------------------------------


def build_large() -> dict[str, Any]:
    """One pricebook under the reading limit whose receipt is over it (section 9.4).

    The file is written without indentation, and the expected receipt is given by digest and
    length rather than in full, to keep it near the size of the pricebook itself.
    """
    step = 10**15
    bands = [{"up_to": str(step * (i + 1)), "amount": "9" * 27} for i in range(63)] + [{"up_to": None, "amount": "9" * 27}]
    body = {
        "spec": SPEC,
        "seller": {"origin": "https://large.example"},
        "serial": 1,
        "valid_from": "2026-10-01T00:00:00Z",
        "valid_until": "2026-10-08T00:00:00Z",
        "quote_ttl_seconds": 60,
        "asset": {"code": "USD", "scale": 2},
        "items": [{"id": f"item.{n:03d}." + "x" * 55, "model": "graduated", "per": NINES_18, "bands": bands} for n in range(215)],
    }
    signed = sign_pricebook(copy.deepcopy(body), KEY_1["seed"])
    req = {
        "spec": SPEC,
        "pricebook_digest": digest(body),
        "asset": "USD",
        "evaluated_at": "2026-10-03T12:00:00Z",
        "nonce": nonce_for("large-receipt"),
        "mode": "final",
        "lines": [line(entry["id"], str(65 * step - 1)) for entry in body["items"]],
    }
    receipt = evaluate(copy.deepcopy(body), copy.deepcopy(req))
    size = len(canonicalize(receipt))
    assert receipt["outcome"] == "quoted" and all(len(l["bands"]) == 64 for l in receipt["lines"])
    assert len(signed) <= 1_048_576 < size < 2_097_152, (len(signed), size)
    case = {
        "id": "receipt-larger-than-its-pricebook",
        "description": f"A pricebook whose signed file is {len(signed):,} bytes, under the 1,048,576-byte reading limit. Every line uses all 64 bands, so the receipt is {size:,} bytes, over that limit and under the 2,097,152 bytes of section 9.4. An evaluator produces it.",
        "pricebook": "large",
        "request": req,
        "expect": {"receipt_digest": digest(receipt), "receipt_length": size},
    }
    return {"suite": "large", "spec": SPEC, "pricebooks": {"large": body}, "cases": [case]}


def write(name: str, content: Any) -> None:
    path = ROOT / name
    path.parent.mkdir(parents=True, exist_ok=True)
    text = content if isinstance(content, str) else json.dumps(content, indent=2, ensure_ascii=False) + "\n"
    path.write_text(text, encoding="utf-8")


def build_example() -> None:
    key = test_key("examples/acme")
    body = {
        "spec": SPEC,
        "seller": {"origin": "https://acme.example", "name": "Acme Agent Services"},
        "profiles": ["usage"],
        "serial": 1,
        "valid_from": "2027-01-04T00:00:00Z",
        "valid_until": "2027-01-11T00:00:00Z",
        "quote_ttl_seconds": 900,
        "asset": {"code": "USD", "scale": 2},
        "items": [
            {
                "id": "attest.call",
                "model": "graduated",
                "unit": "call",
                "description": "Attestation check. Bands count calls in the current billing month.",
                "per": "1000",
                "bands": [{"up_to": "1000", "amount": "500"}, {"up_to": "10000", "amount": "350"}, {"up_to": None, "amount": "200"}],
            },
            {"id": "sandbox.second", "model": "per_unit", "unit": "second", "description": "Sandboxed compute.", "per": "100000", "amount": "25", "minimum_quantity": "60"},
            {"id": "priority.tx", "model": "fixed", "description": "Priority settlement, per transaction.", "amount": "25"},
        ],
        "entitlements": [{"id": "partner", "discount_bps": 1500, "items": ["attest.call", "sandbox.second"], "proof": "vc", "description": "Verified partners."}],
    }
    signed = sign_pricebook(body, key["seed"])
    url = "https://acme.example/.well-known/pricebook.json"
    req = {
        "spec": SPEC,
        "pricebook_digest": digest(body),
        "asset": "USD",
        "evaluated_at": "2027-01-05T18:10:00Z",
        "nonce": nonce_for("examples/acme"),
        "mode": "final",
        "lines": [line("attest.call", "2500"), line("sandbox.second", "6000"), line("priority.tx", "1")],
        "entitlements": claim("partner"),
    }
    receipt = evaluate(body, req)
    assert receipt["total"] == "898"  # 871 + 2 + 25, as in the three-lines-with-discount vector
    assert verify_file(signed, {"keys": [key["jwk"]]}, digest(body), "https://acme.example")["result"] == "verified"
    (ROOT / "examples/acme").mkdir(parents=True, exist_ok=True)
    (ROOT / "examples/acme/pricebook.json").write_bytes(signed)
    write("examples/acme/pricebook-keys.json", {"keys": [key["jwk"]]})
    write("examples/acme/PRICEBOOK.md", render_markdown(body, url))
    write("examples/acme/request.json", req)
    write("examples/acme/receipt.json", receipt)
    write("examples/acme/receipt.digest", digest(receipt) + "\n")


def main() -> None:
    build_evaluate()
    build_schema()
    build_schema_more()
    build_parse()
    build_verify()
    build_verify_more()
    build_pin()
    build_succession()
    suites = (EVALUATE, SCHEMA, PARSE, VERIFY, PIN, SUCCESSION)
    ids = [c["id"] for suite in suites for c in suite]
    for suite in suites:
        suite_ids = [c["id"] for c in suite]
        assert len(suite_ids) == len(set(suite_ids)), "duplicate case id in a suite"
    write("vectors/evaluate.json", {"suite": "evaluate", "spec": SPEC, "pricebooks": PRICEBOOKS, "cases": EVALUATE})
    write("vectors/schema.json", {"suite": "schema", "spec": SPEC, "cases": SCHEMA})
    write("vectors/parse.json", {"suite": "parse", "spec": SPEC, "cases": PARSE})
    write("vectors/verify.json", {"suite": "verify", "spec": SPEC, "cases": VERIFY})
    write("vectors/pin.json", {"suite": "pin", "spec": SPEC, "cases": PIN})
    write("vectors/succession.json", {"suite": "succession", "spec": SPEC, "cases": SUCCESSION})
    write("vectors/test-keys.json", {
        "warning": "TEST KEYS ONLY. These private keys are public. Never use them to sign a real pricebook.",
        "keys": [{"label": label, **k["jwk"], "d": b64url_encode(k["seed"]), "key_id": k["key_id"]} for label, k in (("one", KEY_1), ("two", KEY_2))],
    })
    large = build_large()
    (ROOT / "vectors/large.json").write_text(json.dumps(large, separators=(",", ":"), ensure_ascii=False) + "\n", encoding="utf-8")
    build_example()
    counts = {"large": len(large["cases"]), "evaluate": len(EVALUATE), "schema": len(SCHEMA), "parse": len(PARSE), "verify": len(VERIFY), "pin": len(PIN), "succession": len(SUCCESSION)}
    print(json.dumps({**counts, "total": len(ids) + len(large["cases"])}))


if __name__ == "__main__":
    main()
