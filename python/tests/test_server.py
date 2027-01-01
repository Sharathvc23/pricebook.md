"""Tests for seller-side receipt acceptance (SPEC.md 9.3, 9.6, 11, 12)."""

from __future__ import annotations

import json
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
    digest,
    evaluate,
    sign_pricebook,
)
from pricebook.keys import b64url_encode

ORIGIN = "https://seller.example"
VALID_FROM = "2027-01-01T00:00:00Z"
VALID_UNTIL = "2027-02-01T00:00:00Z"
NOW = "2027-01-05T10:00:00Z"
CHECK_AT = "2027-01-05T10:05:00Z"


def _make_key():
    seed = os.urandom(32)
    pub = Ed25519PrivateKey.from_private_bytes(seed).public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )
    return seed, {"kty": "OKP", "crv": "Ed25519", "x": b64url_encode(pub)}


def _body(*, serial=1, previous=None, book=None, usage=True, asset_code="USD", scale=2):
    body = {
        "spec": SPEC,
        "seller": {"origin": ORIGIN, "name": "Seller"},
        "serial": serial,
        "valid_from": VALID_FROM,
        "valid_until": VALID_UNTIL,
        "quote_ttl_seconds": 900,
        "asset": {"code": asset_code, "scale": scale},
        "items": [
            {"id": "api.call", "model": "per_unit", "per": "10", "amount": "5", "unit": "call"},
            {
                "id": "tokens",
                "model": "graduated",
                "per": "1000",
                "unit": "token",
                "bands": [
                    {"up_to": "1000", "amount": "500"},
                    {"up_to": None, "amount": "200"},
                ],
            },
            {"id": "priority.tx", "model": "fixed", "amount": "25"},
        ],
        "entitlements": [
            {"id": "partner", "discount_bps": 1000, "items": ["api.call", "tokens"], "proof": "vc"},
        ],
    }
    if previous is not None:
        body["previous"] = previous
    if book is not None:
        body["book"] = book
    if usage:
        body["profiles"] = ["usage"]
    return body


def test_accept_stateless_and_stop_replay():
    seed, jwk = _make_key()
    body = _body(usage=False)
    signed = sign_pricebook(body, seed)
    archive = PricebookArchive(ORIGIN, {"keys": [jwk]}, [signed])
    acceptor = SellerAcceptor(archive)

    req = build_request(body, {"api.call": 20, "priority.tx": 1}, evaluated_at=NOW)
    rec = evaluate(body, req)
    rec_digest = digest(rec)

    first = acceptor.accept(req, rec_digest, now=CHECK_AT)
    assert first["accepted"] is True
    assert first["total"] == "35"
    assert first["receipt_digest"] == rec_digest
    assert first["accepted_at"] == CHECK_AT

    replay = acceptor.accept(req, rec_digest, now=CHECK_AT)
    assert replay["accepted"] is False and replay["reason"] == "already_accepted"


def test_accept_archived_pricebook_and_live_min_serial_revocation():
    seed1, jwk1 = _make_key()
    seed2, jwk2 = _make_key()
    body1 = _body(serial=1, usage=False)
    body2 = _body(serial=2, previous=digest(body1), usage=False)
    signed1 = sign_pricebook(body1, seed1)
    signed2 = sign_pricebook(body2, seed2, seed1)  # dual-signed rotation

    keys = {"keys": [jwk2, jwk1]}
    archive = PricebookArchive(ORIGIN, keys, [signed1, signed2])
    acceptor = SellerAcceptor(archive)

    req1 = build_request(body1, {"api.call": 10}, evaluated_at=NOW)
    rec1 = evaluate(body1, req1)
    assert acceptor.accept(req1, digest(rec1), now=CHECK_AT)["accepted"] is True

    # Raise min_serial to withdraw serial 1 immediately.
    archive.set_keys({"keys": [jwk2, jwk1], "min_serial": {"default": 2}})
    req1_again = build_request(body1, {"api.call": 10}, evaluated_at=NOW)
    rec1_again = evaluate(body1, req1_again)
    revoked = acceptor.accept(req1_again, digest(rec1_again), now=CHECK_AT)
    assert revoked["accepted"] is False and revoked["failed_step"] == 1 and revoked["reason"] == "serial_revoked"

    # Serial 2 still succeeds.
    req2 = build_request(body2, {"api.call": 10}, evaluated_at=NOW)
    rec2 = evaluate(body2, req2)
    assert acceptor.accept(req2, digest(rec2), now=CHECK_AT)["accepted"] is True


def test_usage_profile_prior_tracking_cap_and_multi_book_shared_usage():
    seed, jwk = _make_key()
    usd = _body(usage=True, asset_code="USD", scale=2)
    usdc = _body(usage=True, book="usdc", asset_code="USDC", scale=2)
    archive = PricebookArchive(ORIGIN, {"keys": [jwk]}, [sign_pricebook(usd, seed), sign_pricebook(usdc, seed)])
    acceptor = SellerAcceptor(archive)

    # Missing buyer_id is refused for a usage receipt.
    req_no_buyer = build_request(usd, {"tokens": 600}, evaluated_at=NOW)
    res_no_buyer = acceptor.accept(req_no_buyer, digest(evaluate(usd, req_no_buyer)), now=CHECK_AT)
    assert res_no_buyer["accepted"] is False and res_no_buyer["reason"] == "buyer_required"

    # A cap receipt is accepted without adding to prior usage (SPEC.md 8.3, 9.6).
    cap_req = build_request(usd, {"tokens": 600}, mode="cap", evaluated_at=NOW)
    cap_rec = evaluate(usd, cap_req)
    assert acceptor.accept(cap_req, canonicalize(cap_rec), buyer_id="buyer-1", now=CHECK_AT)["accepted"] is True
    assert acceptor.prior_usage("buyer-1", now=CHECK_AT) == {}

    # Accept a final receipt for 600 tokens in USD book -> usage becomes 600.
    req1 = build_request(usd, {"tokens": 600}, evaluated_at=NOW)
    rec1 = evaluate(usd, req1)
    assert acceptor.accept(req1, digest(rec1), buyer_id="buyer-1", now=CHECK_AT)["accepted"] is True
    assert acceptor.prior_usage("buyer-1", now=CHECK_AT) == {"tokens": 600}

    # Replaying the exact same usage receipt returns already_accepted (not step 6) and does not double-count.
    replay1 = acceptor.accept(req1, digest(rec1), buyer_id="buyer-1", now=CHECK_AT)
    assert replay1["accepted"] is False and replay1["reason"] == "already_accepted"
    assert acceptor.prior_usage("buyer-1", now=CHECK_AT) == {"tokens": 600}

    # Stale quote assuming 0 prior usage in the USDC book fails (SPEC.md 4.8 & 9.6: shared across books of one origin).
    stale_usdc = build_request(usdc, {"tokens": 600}, evaluated_at=NOW)
    stale_res = acceptor.accept(stale_usdc, digest(evaluate(usdc, stale_usdc)), buyer_id="buyer-1", now=CHECK_AT)
    assert stale_res["accepted"] is False and stale_res["failed_step"] == 6

    # Quoting with the recorded prior_usage (600) in the USDC book succeeds and advances usage to 1200.
    good_usdc = build_request(usdc, {"tokens": 600}, prior={"tokens": 600}, evaluated_at=NOW)
    good_res = acceptor.accept(good_usdc, digest(evaluate(usdc, good_usdc)), buyer_id="buyer-1", now=CHECK_AT)
    assert good_res["accepted"] is True and good_res["book"] == "usdc"
    assert acceptor.prior_usage("buyer-1", now=CHECK_AT) == {"tokens": 1200}


def test_entitlement_verification_callback():
    seed, jwk = _make_key()
    body = _body(usage=False)
    archive = PricebookArchive(ORIGIN, {"keys": [jwk]}, [sign_pricebook(body, seed)])
    proof = "sha256:" + "a" * 64
    req = build_request(body, {"api.call": 20}, claims={"partner": proof}, evaluated_at=NOW)
    rec = evaluate(body, req)

    # Without callback, claimed entitlement cannot be accepted.
    no_cb = SellerAcceptor(archive).accept(req, digest(rec), now=CHECK_AT)
    assert no_cb["accepted"] is False and no_cb["reason"] == "entitlement_unverified"

    # With failing callback -> step 5 failure.
    fail_cb = SellerAcceptor(archive, verify_entitlement=lambda *_: False).accept(req, digest(rec), now=CHECK_AT)
    assert fail_cb["accepted"] is False and fail_cb["failed_step"] == 5

    # With passing callback -> accepted.
    ok_cb = SellerAcceptor(archive, verify_entitlement=lambda cid, pd, _d: cid == "partner" and pd == proof)
    assert ok_cb.accept(req, digest(rec), now=CHECK_AT)["accepted"] is True


def test_concurrent_split_orders_only_one_accepted():
    seed, jwk = _make_key()
    body = _body(usage=True)
    archive = PricebookArchive(ORIGIN, {"keys": [jwk]}, [sign_pricebook(body, seed)])
    acceptor = SellerAcceptor(archive, MemoryReceiptStore())

    # Two distinct receipts each assuming prior_quantity=0 for 600 tokens (crossing the 1000-token band together).
    orders = []
    for _ in range(2):
        req = build_request(body, {"tokens": 600}, evaluated_at=NOW)
        rec = evaluate(body, req)
        orders.append((req, digest(rec)))

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda pair: acceptor.accept(pair[0], pair[1], buyer_id="race", now=CHECK_AT), orders))

    accepted = [r for r in results if r["accepted"]]
    rejected = [r for r in results if not r["accepted"]]
    assert len(accepted) == 1 and len(rejected) == 1
    assert rejected[0]["failed_step"] == 6
    assert acceptor.prior_usage("race", now=CHECK_AT) == {"tokens": 600}


def test_from_directory_loads_default_and_named_books(tmp_path):
    seed, jwk = _make_key()
    site = tmp_path / "site"
    (site / ".well-known" / "pricebook").mkdir(parents=True)
    (site / ".well-known" / "pricebook-keys.json").write_text(json.dumps({"keys": [jwk]}))
    default_body = _body(usage=False)
    usdc_body = _body(usage=False, book="usdc", asset_code="USDC")
    (site / ".well-known" / "pricebook.json").write_bytes(sign_pricebook(default_body, seed))
    (site / ".well-known" / "pricebook" / "usdc.json").write_bytes(sign_pricebook(usdc_body, seed))

    archive = PricebookArchive.from_directory(ORIGIN, site)
    assert set(archive.digests()) == {digest(default_body), digest(usdc_body)}
    acceptor = SellerAcceptor(archive)
    req = build_request(usdc_body, {"api.call": 10}, evaluated_at=NOW)
    res = acceptor.accept(req, digest(evaluate(usdc_body, req)), now=CHECK_AT)
    assert res["accepted"] is True and res["book"] == "usdc"


def test_rejected_receipt_and_unknown_pricebook_refused():
    seed, jwk = _make_key()
    body = _body(usage=False)
    archive = PricebookArchive(ORIGIN, {"keys": [jwk]}, [sign_pricebook(body, seed)])
    acceptor = SellerAcceptor(archive)

    expired_req = build_request(body, {"api.call": 10}, evaluated_at="2027-03-01T00:00:00Z")
    expired_rec = evaluate(body, expired_req)
    assert expired_rec["outcome"] == "rejected"
    res = acceptor.accept(expired_req, digest(expired_rec), now=CHECK_AT)
    assert res["accepted"] is False and res["reason"] == "receipt_rejected"

    other_body = _body(usage=False, asset_code="EUR")
    other_req = build_request(other_body, {"api.call": 10}, evaluated_at=NOW)
    unknown = acceptor.accept(other_req, digest(evaluate(other_body, other_req)), now=CHECK_AT)
    assert unknown["accepted"] is False and unknown["reason"] == "unknown_pricebook"
