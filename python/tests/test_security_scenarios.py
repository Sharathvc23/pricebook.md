"""Adversarial security and end-to-end scenario tests for the server SDK (Python)."""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from pricebook import (
    SPEC,
    MemoryReceiptStore,
    PricebookArchive,
    SellerAcceptor,
    build_request,
    canonicalize,
    check_receipt,
    digest,
    evaluate,
    sign_pricebook,
)
from pricebook.keys import b64url_encode

ORIGIN = "https://sec.example"
NOW = "2027-01-05T10:00:00Z"
CHECK_AT = "2027-01-05T10:05:00Z"


def _key():
    seed = os.urandom(32)
    pub = Ed25519PrivateKey.from_private_bytes(seed).public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )
    return seed, {"kty": "OKP", "crv": "Ed25519", "x": b64url_encode(pub)}


def _body(*, items=None, entitlements=None, usage=True, book=None, valid_from="2027-01-01T00:00:00Z", valid_until="2027-02-01T00:00:00Z", ttl=900, serial=1, previous=None):
    body = {
        "spec": SPEC,
        "seller": {"origin": ORIGIN, "name": "Sec"},
        "serial": serial,
        "valid_from": valid_from,
        "valid_until": valid_until,
        "quote_ttl_seconds": ttl,
        "asset": {"code": "USD", "scale": 2},
        "items": items
        or [
            {"id": "api.call", "model": "per_unit", "per": "1", "amount": "10", "minimum_charge": "50"},
            {
                "id": "tokens",
                "model": "graduated",
                "per": "100",
                "minimum_quantity": "100",
                "bands": [{"up_to": "100", "amount": "500"}, {"up_to": None, "amount": "200"}],
            },
        ],
    }
    if entitlements is not None:
        body["entitlements"] = entitlements
    if usage:
        body["profiles"] = ["usage"]
    if book is not None:
        body["book"] = book
    if previous is not None:
        body["previous"] = previous
    return body


def test_cross_buyer_concurrent_replay_race_accepts_only_once():
    seed, jwk = _key()
    body = _body(usage=False)
    archive = PricebookArchive(ORIGIN, {"keys": [jwk]}, [sign_pricebook(body, seed)])
    acceptor = SellerAcceptor(archive, MemoryReceiptStore())

    req = build_request(body, {"api.call": 10}, evaluated_at=NOW)
    rec_digest = digest(evaluate(body, req))

    # 8 distinct buyers race the exact same stateless receipt simultaneously.
    buyers = [f"buyer-{i}" for i in range(8)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda b: acceptor.accept(req, rec_digest, buyer_id=b, now=CHECK_AT), buyers))

    accepted = [r for r in results if r["accepted"]]
    replayed = [r for r in results if not r["accepted"] and r["reason"] == "already_accepted"]
    assert len(accepted) == 1
    assert len(replayed) == 7
    # Only the single winning buyer should have billable usage recorded.
    total_recorded = sum(acceptor.prior_usage(b, now=CHECK_AT).get("api.call", 0) for b in buyers)
    assert total_recorded == 10


def test_forged_expired_and_revoked_receipts_never_invoke_entitlement_callback():
    seed, jwk = _key()
    proof = "sha256:" + "d" * 64
    body = _body(
        usage=False,
        entitlements=[{"id": "partner", "discount_bps": 10000, "items": ["api.call"], "proof": "vc"}],
    )
    signed = sign_pricebook(body, seed)
    archive = PricebookArchive(ORIGIN, {"keys": [jwk]}, [signed])

    calls = 0

    def ent_cb(_cid, _pd, _def):
        nonlocal calls
        calls += 1
        return True

    acceptor = SellerAcceptor(archive, verify_entitlement=ent_cb)
    req = build_request(body, {"api.call": 1}, claims={"partner": proof}, evaluated_at=NOW)
    rec = evaluate(body, req)
    rec_digest = digest(rec)
    # 100% discount still respects minimum_charge=50 (SPEC 8.4).
    assert rec["total"] == "50"

    # Forged digest -> step 3, zero callback invocations.
    forged = acceptor.accept(req, "sha256:" + "0" * 64, now=CHECK_AT)
    assert forged["accepted"] is False and forged["failed_step"] == 3 and calls == 0

    # Expired receipt -> step 4, zero callback invocations.
    expired = acceptor.accept(req, rec_digest, now="2027-01-05T11:00:00Z")
    assert expired["accepted"] is False and expired["failed_step"] == 4 and calls == 0

    # Revoked via min_serial -> step 1, zero callback invocations.
    archive.set_keys({"keys": [jwk], "min_serial": {"default": 2}})
    revoked = acceptor.accept(req, rec_digest, now=CHECK_AT)
    assert revoked["accepted"] is False and revoked["failed_step"] == 1 and calls == 0

    # Restore keys -> now accepted at minimum_charge=50 and callback invoked exactly once.
    archive.set_keys({"keys": [jwk]})
    ok = acceptor.accept(req, rec_digest, now=CHECK_AT)
    assert ok["accepted"] is True and ok["total"] == "50" and calls == 1


def test_minimum_quantity_counts_billable_not_raw_quantity_and_period_rollover():
    seed, jwk = _key()
    body = _body(usage=True)
    archive = PricebookArchive(ORIGIN, {"keys": [jwk]}, [sign_pricebook(body, seed)])
    acceptor = SellerAcceptor(archive)

    # Order 10 tokens; minimum_quantity=100 -> billable_quantity=100 fills band 1 (up_to 100).
    req1 = build_request(body, {"tokens": 10}, evaluated_at=NOW)
    rec1 = evaluate(body, req1)
    assert rec1["lines"][0]["billable_quantity"] == "100"
    assert acceptor.accept(req1, digest(rec1), buyer_id="b1", period="2027-01", now=CHECK_AT)["accepted"] is True
    assert acceptor.prior_usage("b1", period="2027-01") == {"tokens": 100}

    # Next order in the same period assuming prior=10 (raw) must fail at step 6 because recorded is 100 (billable).
    bad_next = build_request(body, {"tokens": 100}, prior={"tokens": 10}, evaluated_at=NOW)
    bad_res = acceptor.accept(bad_next, digest(evaluate(body, bad_next)), buyer_id="b1", period="2027-01", now=CHECK_AT)
    assert bad_res["accepted"] is False and bad_res["failed_step"] == 6

    # Period rollover to 2027-02 resets prior_usage to 0.
    roll_req = build_request(body, {"tokens": 100}, prior={"tokens": 0}, evaluated_at=NOW)
    roll_res = acceptor.accept(roll_req, digest(evaluate(body, roll_req)), buyer_id="b1", period="2027-02", now=CHECK_AT)
    assert roll_res["accepted"] is True
    assert acceptor.prior_usage("b1", period="2027-02") == {"tokens": 100}


def test_key_compromise_removal_and_dual_signed_survival():
    s_old, jwk_old = _key()
    s_new, jwk_new = _key()
    b1 = _body(serial=1, usage=False)
    b2 = _body(serial=2, previous=digest(b1), usage=False)
    single_old = sign_pricebook(b1, s_old)
    dual_rot = sign_pricebook(b2, s_new, s_old)

    archive = PricebookArchive(ORIGIN, {"keys": [jwk_new, jwk_old]}, [single_old, dual_rot])
    acceptor = SellerAcceptor(archive)

    # Compromise of s_old: remove jwk_old from active keys immediately.
    archive.set_keys({"keys": [jwk_new]})

    r1 = build_request(b1, {"api.call": 5}, evaluated_at=NOW)
    res1 = acceptor.accept(r1, digest(evaluate(b1, r1)), now=CHECK_AT)
    assert res1["accepted"] is False and res1["failed_step"] == 1 and res1["reason"] == "no_trusted_signature"

    # Dual-signed b2 still verifies under jwk_new.
    r2 = build_request(b2, {"api.call": 5}, evaluated_at=NOW)
    res2 = acceptor.accept(r2, digest(evaluate(b2, r2)), now=CHECK_AT)
    assert res2["accepted"] is True


def test_year_9999_expires_at_and_strict_json_hostile_request_rejection():
    seed, jwk = _key()
    body = _body(usage=False, valid_from="9998-01-01T00:00:00Z", valid_until="9998-12-31T23:59:59Z", ttl=2_592_000)
    signed = sign_pricebook(body, seed)
    archive = PricebookArchive(ORIGIN, {"keys": [jwk]}, [signed])
    acceptor = SellerAcceptor(archive)

    req = build_request(body, {"api.call": 5}, evaluated_at="9998-12-31T23:59:58Z")
    rec = evaluate(body, req)
    assert rec["expires_at"] == "9999-01-30T23:59:58Z"

    # Live at 9998-12-31T23:59:58Z (and check_receipt handles year-9999 expiry cleanly).
    chk = check_receipt(signed, {"keys": [jwk]}, req, canonicalize(rec), origin=ORIGIN, now="9998-12-31T23:59:58Z")
    assert chk["result"] == "holds" and chk["live"] is True
    assert acceptor.accept(req, digest(rec), now="9998-12-31T23:59:58Z")["accepted"] is True

    # Hostile duplicate-key JSON request is rejected cleanly at step 2.
    dup = b'{"spec":"pricebook.md/0.2","spec":"pricebook.md/0.2"}'
    bad = acceptor.accept(dup, "sha256:" + "0" * 64, now="9998-12-31T23:59:58Z")
    assert bad["accepted"] is False and bad["failed_step"] == 2 and bad["reason"] == "duplicate_key"
