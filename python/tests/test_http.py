"""Tests for zero-dependency HTTP/WSGI helpers in pricebook.http."""

from __future__ import annotations

import io
import json
import os

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from pricebook import (
    SPEC,
    PricebookArchive,
    SellerAcceptor,
    build_request,
    digest,
    evaluate,
    sign_pricebook,
)
from pricebook.http import MAX_ACCEPT_BODY_BYTES, make_wsgi_app, static_response
from pricebook.keys import b64url_encode
from pricebook.render import render_markdown
from pricebook.schema import parse_time

ORIGIN = "https://shop.example"
NOW = "2027-01-05T10:00:00Z"
CHECK_AT = parse_time("2027-01-05T10:05:00Z")


def _call_wsgi(app, method: str, path: str, *, body: bytes = b"", query: str = "", extra: dict | None = None):
    captured = {}

    def start_response(status, headers):
        captured["status"] = status
        captured["headers"] = dict((k.lower(), v) for k, v in headers)

    environ = {
        "REQUEST_METHOD": method,
        "PATH_INFO": path,
        "QUERY_STRING": query,
        "CONTENT_LENGTH": str(len(body)),
        "wsgi.input": io.BytesIO(body),
        **(extra or {}),
    }
    raw = b"".join(app(environ, start_response))
    return int(captured["status"].split()[0]), captured["headers"], raw


def _setup_site(tmp_path):
    seed = os.urandom(32)
    pub = Ed25519PrivateKey.from_private_bytes(seed).public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )
    jwk = {"kty": "OKP", "crv": "Ed25519", "x": b64url_encode(pub)}
    body = {
        "spec": SPEC,
        "seller": {"origin": ORIGIN, "name": "Shop"},
        "serial": 1,
        "valid_from": "2027-01-01T00:00:00Z",
        "valid_until": "2027-02-01T00:00:00Z",
        "quote_ttl_seconds": 900,
        "asset": {"code": "USD", "scale": 2},
        "profiles": ["usage"],
        "items": [
            {"id": "api.call", "model": "per_unit", "per": "10", "amount": "5", "unit": "call"},
            {"id": "tokens", "model": "graduated", "per": "1000", "bands": [{"up_to": "1000", "amount": "500"}, {"up_to": None, "amount": "200"}]},
        ],
    }
    signed = sign_pricebook(body, seed)
    page = render_markdown(body, f"{ORIGIN}/.well-known/pricebook.json").encode("utf-8")
    keys = json.dumps({"keys": [jwk]}).encode("utf-8")

    site = tmp_path / "site"
    (site / ".well-known").mkdir(parents=True)
    (site / ".well-known" / "pricebook.json").write_bytes(signed)
    (site / ".well-known" / "pricebook-keys.json").write_bytes(keys)
    (site / "PRICEBOOK.md").write_bytes(page)
    return site, body, signed, keys, page


def test_static_serving_preserves_exact_bytes_and_headers(tmp_path):
    site, _, signed, keys, page = _setup_site(tmp_path)
    archive = PricebookArchive.from_directory(ORIGIN, site)
    app = make_wsgi_app(site, SellerAcceptor(archive), now_fn=lambda: CHECK_AT)

    code, hdrs, raw = _call_wsgi(app, "GET", "/.well-known/pricebook.json")
    assert code == 200 and raw == signed
    assert hdrs["access-control-allow-origin"] == "*"
    assert hdrs["content-type"] == "application/json"
    assert hdrs["cache-control"] == "no-transform"

    code, hdrs, raw = _call_wsgi(app, "GET", "/.well-known/pricebook-keys.json")
    assert code == 200 and raw == keys

    code, hdrs, raw = _call_wsgi(app, "GET", "/PRICEBOOK.md")
    assert code == 200 and raw == page
    assert hdrs["content-type"] == "text/markdown; charset=utf-8"

    # Path traversal and default-named book path are refused (404).
    assert static_response(site, "/.well-known/pricebook/default.json") is None
    assert static_response(site, "/.well-known/pricebook/../pricebook.json") is None
    code, _, _ = _call_wsgi(app, "GET", "/.well-known/pricebook/default.json")
    assert code == 404


def test_wsgi_accept_replay_and_usage_endpoints(tmp_path):
    site, body, _, _, _ = _setup_site(tmp_path)
    archive = PricebookArchive.from_directory(ORIGIN, site)
    acceptor = SellerAcceptor(archive)
    app = make_wsgi_app(
        site,
        acceptor,
        buyer_from_environ=lambda env: env.get("HTTP_X_BUYER_ID"),
        now_fn=lambda: CHECK_AT,
    )

    req = build_request(body, {"tokens": 600}, evaluated_at=NOW)
    rec = evaluate(body, req)
    payload = json.dumps({"request": req, "receipt_digest": digest(rec)}).encode("utf-8")

    # Accepted with authenticated buyer header.
    code, _, raw = _call_wsgi(app, "POST", "/orders", body=payload, extra={"HTTP_X_BUYER_ID": "alice"})
    assert code == 200
    data = json.loads(raw)
    assert data["accepted"] is True and data["total"] == "300"

    # Replay returns 409 Conflict.
    code, _, raw = _call_wsgi(app, "POST", "/orders", body=payload, extra={"HTTP_X_BUYER_ID": "alice"})
    assert code == 409 and json.loads(raw)["reason"] == "already_accepted"

    # Usage endpoint reports updated prior usage.
    code, _, raw = _call_wsgi(app, "GET", "/usage", extra={"HTTP_X_BUYER_ID": "alice"})
    assert code == 200
    assert json.loads(raw) == {"buyer_id": "alice", "usage": {"tokens": 600}}

    # Forged receipt digest returns 422.
    bad = json.dumps({"request": req, "receipt_digest": "sha256:" + "0" * 64}).encode("utf-8")
    code, _, raw = _call_wsgi(app, "POST", "/orders", body=bad, extra={"HTTP_X_BUYER_ID": "alice"})
    assert code == 422 and json.loads(raw)["failed_step"] == 3


def test_http_security_hardening(tmp_path):
    site, body, _, _, _ = _setup_site(tmp_path)
    (site / "pricebook.private.json").write_text('{"secret":true}', encoding="utf-8")
    archive = PricebookArchive.from_directory(ORIGIN, site)
    acceptor = SellerAcceptor(archive)

    # Default config: no buyer_from_environ, no cors_origin.
    app = make_wsgi_app(site, acceptor, now_fn=lambda: CHECK_AT)

    # 1. Static files have wildcard CORS; API routes omit CORS by default.
    code, hdrs, _ = _call_wsgi(app, "GET", "/.well-known/pricebook.json")
    assert code == 200 and hdrs["access-control-allow-origin"] == "*"

    # 2. Fail-closed buyer auth: query buyer_id -> 401; untrusted body buyer_id ignored -> 422 buyer_required.
    code, hdrs, _ = _call_wsgi(app, "GET", "/usage", query="buyer_id=alice")
    assert code == 401 and "access-control-allow-origin" not in hdrs

    req = build_request(body, {"tokens": 600}, evaluated_at=NOW)
    rec = evaluate(body, req)
    unauth_payload = json.dumps({"request": req, "receipt_digest": digest(rec), "buyer_id": "alice"}).encode("utf-8")
    code, hdrs, raw = _call_wsgi(app, "POST", "/orders", body=unauth_payload)
    assert code == 422 and json.loads(raw)["reason"] == "buyer_required"
    assert "access-control-allow-origin" not in hdrs

    # Explicit opt-in cors_origin and allow_unauthenticated_buyer work when enabled.
    opt_in = make_wsgi_app(
        site,
        acceptor,
        now_fn=lambda: CHECK_AT,
        cors_origin="https://buyer.example",
        allow_unauthenticated_buyer=True,
    )
    code, hdrs, _ = _call_wsgi(opt_in, "GET", "/usage", query="buyer_id=alice")
    assert code == 200 and hdrs["access-control-allow-origin"] == "https://buyer.example"

    # 3. Strict outer JSON rejects duplicate keys, floats, and null receipt -> 400.
    for raw_body in (
        b'{"request":{},"receipt_digest":"a","receipt_digest":"b"}',
        b'{"request":{"x":1.5},"receipt_digest":"sha256:0000"}',
        b'{"request":{},"receipt":null}',
    ):
        code, _, _ = _call_wsgi(app, "POST", "/orders", body=raw_body)
        assert code == 400

    # 4. Path traversal and non-public files -> 404.
    for path in (
        "/.well-known/pricebook/default.json",
        "/.well-known/pricebook/..%2fpricebook-keys.json",
        "/pricebook.private.json",
        "/.git/HEAD",
    ):
        code, _, _ = _call_wsgi(app, "GET", path)
        assert code == 404

    # 5. Oversized request bodies (declared Content-Length and streaming without Content-Length) -> 413.
    big = b"a" * (MAX_ACCEPT_BODY_BYTES + 1)
    code, _, raw = _call_wsgi(app, "POST", "/orders", body=big)
    assert code == 413 and json.loads(raw)["reason"] == "too_large"

    code, _, raw = _call_wsgi(app, "POST", "/orders", body=big, extra={"CONTENT_LENGTH": ""})
    assert code == 413 and json.loads(raw)["reason"] == "too_large"
