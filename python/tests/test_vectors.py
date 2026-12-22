"""Run every conformance vector in ../vectors against the Python implementation."""

import base64
import subprocess
import sys

import pytest
from conftest import ROOT, cases, load_suite

from pricebook import (
    MAX_RECEIPT_BYTES,
    PricebookError,
    canonicalize,
    check_succession,
    digest,
    evaluate,
    parse_pin,
    strict_parse,
    validate_pricebook,
    verify_file,
)

PRICEBOOKS = load_suite("evaluate")["pricebooks"]


@pytest.mark.parametrize("case", cases("parse"))
def test_parse(case):
    data = base64.b64decode(case["input_b64"])
    expect = case["expect"]
    if not expect["ok"]:
        with pytest.raises(PricebookError) as caught:
            strict_parse(data)
        assert caught.value.reason == expect["reason"]
        return
    value = strict_parse(data)
    assert base64.b64encode(canonicalize(value)).decode() == expect["canonical_b64"]
    assert digest(value) == expect["digest"]
    assert (canonicalize(value) == data) is expect["is_canonical"]


@pytest.mark.parametrize("case", cases("schema"))
def test_schema(case):
    expect = case["expect"]
    if not expect["ok"]:
        with pytest.raises(PricebookError) as caught:
            validate_pricebook(case["pricebook"])
        assert caught.value.reason == expect["reason"]
        return
    validate_pricebook(case["pricebook"])
    assert digest(case["pricebook"]) == expect["pricebook_digest"]


@pytest.mark.parametrize("case", cases("verify"))
def test_verify(case):
    keys = base64.b64decode(case["keys_b64"]) if "keys_b64" in case else case["keys"]
    result = verify_file(base64.b64decode(case["file_b64"]), keys, case.get("pin"), case.get("origin"), case.get("book"))
    body = result.pop("pricebook", None)
    assert result == case["expect"]
    assert (body is None) is (result["result"] == "failed")


@pytest.mark.parametrize("case", cases("pin"))
def test_pin(case):
    """A case gives the file as text or, where the bytes matter, as base64. Text is tried both ways."""
    expect = case["expect"]
    inputs = [base64.b64decode(case["markdown_b64"])] if "markdown_b64" in case else [case["markdown"], case["markdown"].encode("utf-8")]
    for markdown in inputs:
        if not expect["ok"]:
            with pytest.raises(PricebookError) as caught:
                parse_pin(markdown)
            assert caught.value.reason == expect["reason"]
        else:
            assert parse_pin(markdown) == expect["pin"]


@pytest.mark.parametrize("case", cases("succession"))
def test_succession(case):
    expect = case["expect"]
    if not expect["ok"]:
        with pytest.raises(PricebookError) as caught:
            check_succession(case["known"], case["candidate"])
        assert caught.value.reason == expect["reason"]
        return
    assert check_succession(case["known"], case["candidate"]) == expect["result"]


@pytest.mark.parametrize("case", cases("evaluate"))
def test_evaluate(case):
    pricebook = PRICEBOOKS[case["pricebook"]]
    expect = case["expect"]
    if "error" in expect:
        with pytest.raises(PricebookError) as caught:
            evaluate(pricebook, case["request"])
        assert caught.value.reason == expect["error"]
        return
    receipt = evaluate(pricebook, case["request"])
    assert canonicalize(receipt) == canonicalize(expect["receipt"])
    assert digest(receipt) == expect["receipt_digest"]


LARGE = load_suite("large")


@pytest.mark.parametrize("case", [pytest.param(c, id=c["id"]) for c in LARGE["cases"]])
def test_large(case):
    receipt = canonicalize(evaluate(LARGE["pricebooks"][case["pricebook"]], case["request"]))
    assert len(receipt) == case["expect"]["receipt_length"]
    assert digest(strict_parse(receipt, max_bytes=MAX_RECEIPT_BYTES)) == case["expect"]["receipt_digest"]
    with pytest.raises(PricebookError, match="too_large"):
        strict_parse(receipt)  # over the limit for every other document


def test_no_receipt_can_reach_the_receipt_limit():
    """SPEC.md 9.4 says a receipt is always under 2,097,152 bytes. Every member at its longest at once.

    No real receipt can be longer than this one: canonical JSON only grows when a value does,
    and each value here is the longest the limits of the version allow.
    """
    escaped = "\u0001"  # the canonical form writes it as \u0001: six bytes, the most for one code point
    band = {"band": 64, "quantity": "9" * 18, "amount": "9" * 30}
    line = {
        "item": "a" * 64, "model": "graduated", "quantity": "9" * 18, "billable_quantity": "9" * 18,
        "per": "9" * 18, "prior_quantity": "9" * 18, "bands": [band] * 64, "entitlement": "e" * 64,
        "gross": "9" * 30, "discount_bps": 10000, "discount": "9" * 30, "net": "9" * 30,
    }
    fixed = {"item": "a" * 64, "model": "fixed", "quantity": "1", "period": "P9999Y", "entitlement": "e" * 64,
             "gross": "9" * 30, "discount_bps": 10000, "discount": "9" * 30, "net": "9" * 30}
    assert len(canonicalize(fixed)) < len(canonicalize(line))
    receipt = {
        "spec": "pricebook.md/0.2", "outcome": "quoted", "reason": "ok", "pricebook_digest": "sha256:" + "0" * 64,
        "request_digest": "sha256:" + "0" * 64, "seller_origin": "https://" + "a" * 253 + ":65535",
        "serial": 2**53 - 1, "asset": {"code": "A" * 12, "scale": 30, "ref": escaped * 200}, "mode": "final",
        "evaluated_at": "9998-12-31T23:59:58Z", "expires_at": "9999-01-30T23:59:58Z", "nonce": "a" * 86,
        "lines": [line] * 256, "total": "9" * 30,
    }
    assert len(canonicalize(receipt)) < MAX_RECEIPT_BYTES == 2_097_152


def test_vectors_are_what_the_builder_writes(tmp_path):
    """The committed vectors and example must be exactly what tools/build_vectors.py produces."""
    tracked = sorted((ROOT / "vectors").glob("*.json")) + sorted(p for p in (ROOT / "examples" / "acme").iterdir() if p.is_file())
    before = {path: path.read_bytes() for path in tracked}
    subprocess.run([sys.executable, str(ROOT / "tools" / "build_vectors.py")], check=True, capture_output=True)
    after = {path: path.read_bytes() for path in tracked}
    assert [str(p) for p in before if before[p] != after[p]] == []
