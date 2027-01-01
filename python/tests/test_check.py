"""Unit tests for pricebook.check_receipt (SPEC.md section 9.3)."""

from __future__ import annotations

import json

import pytest
from conftest import ROOT

from pricebook import (
    PricebookError,
    ToolError,
    build_request,
    canonicalize,
    check_receipt,
    digest,
    evaluate,
    parse_pin,
    strict_parse,
)

ACME = ROOT / "examples" / "acme"
ORIGIN = "https://acme.example"
LIVE_AT = "2027-01-05T18:20:00Z"


def _acme():
    pb = (ACME / "pricebook.json").read_bytes()
    keys = (ACME / "pricebook-keys.json").read_bytes()
    req = (ACME / "request.json").read_bytes()
    rec = (ACME / "receipt.json").read_bytes()
    rec_digest = (ACME / "receipt.digest").read_text().strip()
    pin = parse_pin((ACME / "PRICEBOOK.md").read_bytes())["digest"]
    return pb, keys, req, rec, rec_digest, pin


def test_check_receipt_accepts_bytes_dict_or_digest():
    pb, keys, req, rec, rec_digest, pin = _acme()
    for claimed in (rec, json.loads(rec), rec_digest):
        out = check_receipt(pb, keys, req, claimed, origin=ORIGIN, pin=pin, now=LIVE_AT)
        assert out["result"] == "incomplete"
        assert out["recomputes"] is True and out["live"] is True
        assert out["receipt_digest"] == rec_digest
        assert out["total"] == "898"
        assert [entry["check"] for entry in out["outstanding"]] == ["entitlement_evidence", "prior_usage"]


def test_check_receipt_holds_when_entitlement_and_prior_verified():
    pb, keys, req, _, rec_digest, pin = _acme()
    seen = []

    def verify_ent(ent_id, proof_digest, definition):
        seen.append((ent_id, proof_digest, definition["discount_bps"]))
        return ent_id == "partner" and proof_digest.startswith("sha256:")

    out = check_receipt(
        pb,
        keys,
        req,
        rec_digest,
        origin=ORIGIN,
        pin=pin,
        now=LIVE_AT,
        prior={"attest.call": 0},
        verify_entitlement=verify_ent,
    )
    assert out["result"] == "holds"
    assert out["outstanding"] == []
    assert out["entitlements"] == [{"id": "partner", "proof_digest": seen[0][1], "passes": True}]
    assert seen[0][0] == "partner" and seen[0][2] == 1500
    assert out["prior_usage"][0]["passes"] is True


def test_check_receipt_fails_step_1_on_bad_origin_or_revoked_serial():
    pb, keys, req, rec, _, pin = _acme()
    wrong_origin = check_receipt(pb, keys, req, rec, origin="https://other.example", pin=pin, now=LIVE_AT)
    assert wrong_origin == {"result": "failed", "failed_step": 1, "reason": "origin_mismatch"}

    revoked_keys = json.loads(keys)
    revoked_keys["min_serial"] = {"default": 2}
    revoked = check_receipt(pb, revoked_keys, req, rec, origin=ORIGIN, pin=pin, now=LIVE_AT)
    assert revoked == {"result": "failed", "failed_step": 1, "reason": "serial_revoked"}


def test_check_receipt_fails_step_3_on_digest_or_receipt_mismatch():
    pb, keys, req, _, _, pin = _acme()
    out = check_receipt(pb, keys, req, "sha256:" + "0" * 64, origin=ORIGIN, pin=pin, now=LIVE_AT)
    assert out["result"] == "failed" and out["failed_step"] == 3 and out["recomputes"] is False


def test_check_receipt_fails_step_4_when_expired_or_future_and_passes_historical():
    pb, keys, req, rec, _, pin = _acme()
    expired = check_receipt(pb, keys, req, rec, origin=ORIGIN, pin=pin, now="2027-01-05T18:25:00Z")
    assert expired["result"] == "failed" and expired["failed_step"] == 4 and expired["live"] is False

    future = check_receipt(pb, keys, req, rec, origin=ORIGIN, pin=pin, now="2027-01-05T18:08:59Z")
    assert future["result"] == "failed" and future["failed_step"] == 4 and future["live"] is False

    historical = check_receipt(pb, keys, req, rec, origin=ORIGIN, pin=pin, historical=True)
    assert historical["result"] == "incomplete" and historical["live"] is None and "checked_at" not in historical


def test_check_receipt_fails_step_5_when_entitlement_rejected():
    pb, keys, req, _, rec_digest, pin = _acme()
    out = check_receipt(
        pb,
        keys,
        req,
        rec_digest,
        origin=ORIGIN,
        pin=pin,
        now=LIVE_AT,
        prior={"attest.call": 0},
        verify_entitlement=lambda _id, _proof, _def: False,
    )
    assert out["result"] == "failed" and out["failed_step"] == 5
    assert "partner" in out["problem"]


def test_check_receipt_fails_step_6_when_prior_usage_changes_price():
    pb, keys, req, _, rec_digest, pin = _acme()
    out = check_receipt(
        pb,
        keys,
        req,
        rec_digest,
        origin=ORIGIN,
        pin=pin,
        now=LIVE_AT,
        prior={"attest.call": 5000},
        verify_entitlement=lambda _id, _proof, _def: True,
    )
    assert out["result"] == "failed" and out["failed_step"] == 6
    assert out["prior_usage"][0]["passes"] is False


def test_check_receipt_raises_on_invalid_request_or_prior_on_rejected():
    pb, keys, _, rec, _, _ = _acme()
    with pytest.raises(PricebookError) as exc:
        check_receipt(pb, keys, {"spec": "pricebook.md/0.2"}, rec, origin=ORIGIN, now=LIVE_AT)
    assert exc.value.reason == "request_invalid"

    body = strict_parse(pb)["pricebook"]
    bad_req = build_request(body, {"priority.tx": 1}, evaluated_at="2027-02-01T00:00:00Z")
    rejected_rec = evaluate(body, bad_req)
    assert rejected_rec["outcome"] == "rejected"
    ok = check_receipt(pb, keys, bad_req, canonicalize(rejected_rec), origin=ORIGIN)
    assert ok["result"] == "holds" and ok["outcome"] == "rejected" and ok["reason"] == "expired"
    with pytest.raises(ToolError):
        check_receipt(pb, keys, bad_req, rejected_rec, origin=ORIGIN, prior={"attest.call": 0})
