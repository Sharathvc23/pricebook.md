"""Zero-dependency HTTP helpers for serving pricebooks and accepting receipts.

Provides:
- :func:`static_response`: exact raw-byte responses for ``/.well-known/pricebook.json``,
  ``/.well-known/pricebook/<book>.json``, ``/.well-known/pricebook-keys.json`` and
  ``/PRICEBOOK.md`` with ``Access-Control-Allow-Origin: *`` and ``Cache-Control: no-transform``.
- :func:`parse_accept_payload`: parses a bounded JSON request body carrying a quote ``request``
  and either ``receipt`` or ``receipt_digest``.
- :func:`make_wsgi_app`: a PEP 3333 WSGI application mounting the static pricebook files, an
  order-acceptance endpoint (``POST /orders``) and a prior-usage endpoint (``GET /usage``).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

from .canonical import MAX_BYTES, MAX_RECEIPT_BYTES, PricebookError, canonicalize, strict_parse
from .check import EntitlementVerifier
from .errors import ToolError
from .schema import DEFAULT_BOOK, is_book_name
from .server import SellerAcceptor

MAX_ACCEPT_BODY_BYTES = MAX_BYTES + MAX_RECEIPT_BYTES + 65_536

_STATIC_CORS_HEADERS: list[tuple[str, str]] = [
    ("Access-Control-Allow-Origin", "*"),
    ("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS"),
]


def _api_cors_headers(cors_origin: str | None) -> list[tuple[str, str]]:
    if not cors_origin:
        return []
    return [
        ("Access-Control-Allow-Origin", cors_origin),
        ("Access-Control-Allow-Methods", "GET, POST, OPTIONS"),
        ("Access-Control-Allow-Headers", "Content-Type, Authorization"),
    ]


def _json_response(
    status: str,
    payload: dict[str, Any],
    *,
    cors_headers: list[tuple[str, str]] = (),
) -> tuple[str, list[tuple[str, str]], bytes]:
    body = (json.dumps(payload, separators=(",", ":"), sort_keys=True) + "\n").encode("utf-8")
    headers = [
        ("Content-Type", "application/json; charset=utf-8"),
        ("Content-Length", str(len(body))),
        ("Cache-Control", "no-store"),
        *cors_headers,
    ]
    return status, headers, body


def static_response(site_dir: str | Path, path: str, *, method: str = "GET") -> tuple[str, list[tuple[str, str]], bytes] | None:
    """Return ``(status, headers, body)`` if ``path`` is a pricebook.md static path, else ``None``.

    Serves exact bytes on disk with ``Access-Control-Allow-Origin: *``, the required
    ``Content-Type`` and ``Cache-Control: no-transform`` (no redirects, no JSON re-encoding).
    """
    content_type: str | None = None
    relative: str | None = None
    if path == "/.well-known/pricebook.json":
        relative, content_type = ".well-known/pricebook.json", "application/json"
    elif path == "/.well-known/pricebook-keys.json":
        relative, content_type = ".well-known/pricebook-keys.json", "application/json"
    elif path == "/PRICEBOOK.md":
        relative, content_type = "PRICEBOOK.md", "text/markdown; charset=utf-8"
    elif path.startswith("/.well-known/pricebook/") and path.endswith(".json"):
        book = path[len("/.well-known/pricebook/") : -len(".json")]
        if "/" not in book and is_book_name(book) and book != DEFAULT_BOOK:
            relative, content_type = f".well-known/pricebook/{book}.json", "application/json"
    if relative is None or content_type is None:
        return None
    if method == "OPTIONS":
        return "204 No Content", [("Content-Length", "0"), *_STATIC_CORS_HEADERS], b""
    if method not in ("GET", "HEAD"):
        return _json_response("405 Method Not Allowed", {"error": "method_not_allowed"}, cors_headers=_STATIC_CORS_HEADERS)

    target = Path(site_dir) / relative
    if not target.is_file():
        return _json_response("404 Not Found", {"error": "not_found"}, cors_headers=_STATIC_CORS_HEADERS)
    data = target.read_bytes()
    headers = [
        ("Content-Type", content_type),
        ("Content-Length", str(len(data))),
        ("Cache-Control", "no-transform"),
        *_STATIC_CORS_HEADERS,
    ]
    return "200 OK", headers, b"" if method == "HEAD" else data


def parse_accept_payload(raw_body: bytes) -> dict[str, Any]:
    """Parse a JSON acceptance payload: ``{"request": ..., "receipt_digest" | "receipt": ...}``."""
    if len(raw_body) > MAX_ACCEPT_BODY_BYTES:
        raise PricebookError("too_large", "request body exceeds maximum size")
    parsed = strict_parse(raw_body, max_bytes=MAX_ACCEPT_BODY_BYTES)
    if not isinstance(parsed, dict):
        raise ToolError("acceptance payload must be a JSON object")
    if "request" not in parsed or not isinstance(parsed["request"], dict):
        raise ToolError("acceptance payload must include a `request` object")
    has_digest = isinstance(parsed.get("receipt_digest"), str)
    has_receipt = isinstance(parsed.get("receipt"), dict)
    if not has_digest and not has_receipt:
        raise ToolError("acceptance payload must include `receipt_digest` or `receipt`")
    receipt: Any = parsed["receipt_digest"] if has_digest else parsed["receipt"]
    buyer_id = parsed.get("buyer_id")
    if buyer_id is not None and not isinstance(buyer_id, str):
        raise ToolError("`buyer_id` must be a string")
    period = parsed.get("period")
    if period is not None and not isinstance(period, str):
        raise ToolError("`period` must be a string")
    return {"request": parsed["request"], "receipt": receipt, "buyer_id": buyer_id, "period": period}


def _read_wsgi_body(environ: dict[str, Any], limit: int) -> bytes:
    stream = environ.get("wsgi.input")
    if stream is None:
        return b""
    length_raw = environ.get("CONTENT_LENGTH", "")
    if length_raw:
        try:
            length = int(length_raw)
        except ValueError as exc:
            raise ToolError("invalid Content-Length header") from exc
        if length < 0:
            raise ToolError("invalid Content-Length header")
        if length > limit:
            raise PricebookError("too_large", "request body exceeds maximum size")
        return stream.read(length)
    chunk = stream.read(limit + 1)
    if len(chunk) > limit:
        raise PricebookError("too_large", "request body exceeds maximum size")
    return chunk


def make_wsgi_app(
    site_dir: str | Path,
    acceptor: SellerAcceptor,
    *,
    accept_path: str = "/orders",
    usage_path: str = "/usage",
    buyer_from_environ: Callable[[dict[str, Any]], str | None] | None = None,
    allow_unauthenticated_buyer: bool = False,
    cors_origin: str | None = None,
    verify_entitlement: EntitlementVerifier | None = None,
    now_fn: Callable[[], int] | None = None,
) -> Callable[[dict[str, Any], Callable[..., Any]], Iterable[bytes]]:
    """Build a zero-dependency WSGI app serving pricebooks, receipt acceptance and prior usage.

    Buyer identity fails closed by default: pass ``buyer_from_environ`` so ``buyer_id`` comes
    from your authentication layer. Untrusted ``buyer_id`` values in the request body or query
    string are ignored unless ``allow_unauthenticated_buyer=True`` is explicitly set for local
    testing. Static pricebook files always send ``Access-Control-Allow-Origin: *``; API routes
    emit CORS headers only when ``cors_origin`` is configured.
    """
    site = Path(site_dir)
    api_cors = _api_cors_headers(cors_origin)

    def app(environ: dict[str, Any], start_response: Callable[..., Any]) -> Iterable[bytes]:
        path = environ.get("PATH_INFO", "/")
        method = environ.get("REQUEST_METHOD", "GET").upper()

        static = static_response(site, path, method=method)
        if static is not None:
            status, headers, body = static
            start_response(status, headers)
            return [body]

        if method == "OPTIONS" and path in (accept_path, usage_path) and api_cors:
            start_response("204 No Content", [("Content-Length", "0"), *api_cors])
            return [b""]

        now_val = now_fn() if now_fn is not None else None

        if path == accept_path:
            if method != "POST":
                status, headers, body = _json_response("405 Method Not Allowed", {"error": "method_not_allowed"}, cors_headers=api_cors)
                start_response(status, headers)
                return [body]
            try:
                raw = _read_wsgi_body(environ, MAX_ACCEPT_BODY_BYTES)
                payload = parse_accept_payload(raw)
            except PricebookError as exc:
                code = "413 Payload Too Large" if exc.reason == "too_large" else "400 Bad Request"
                status, headers, body = _json_response(code, {"accepted": False, "reason": exc.reason, "problem": str(exc)}, cors_headers=api_cors)
                start_response(status, headers)
                return [body]
            except ToolError as exc:
                status, headers, body = _json_response("400 Bad Request", {"accepted": False, "reason": "bad_request", "problem": str(exc)}, cors_headers=api_cors)
                start_response(status, headers)
                return [body]

            if buyer_from_environ is not None:
                buyer_id = buyer_from_environ(environ)
            elif allow_unauthenticated_buyer:
                buyer_id = payload["buyer_id"]
            else:
                buyer_id = None

            res = acceptor.accept(
                canonicalize(payload["request"]),
                payload["receipt"],
                buyer_id=buyer_id,
                period=payload["period"],
                now=now_val,
                verify_entitlement=verify_entitlement,
            )
            res_out = {k: v for k, v in res.items() if k != "check"}
            if res["accepted"]:
                http_status = "200 OK"
            elif res.get("reason") == "already_accepted":
                http_status = "409 Conflict"
            elif res.get("failed_step") == 2:
                http_status = "400 Bad Request"
            else:
                http_status = "422 Unprocessable Entity"
            status, headers, body = _json_response(http_status, res_out, cors_headers=api_cors)
            start_response(status, headers)
            return [body]

        if path == usage_path:
            if method != "GET":
                status, headers, body = _json_response("405 Method Not Allowed", {"error": "method_not_allowed"}, cors_headers=api_cors)
                start_response(status, headers)
                return [body]
            qs = parse_qs(environ.get("QUERY_STRING", ""))
            if buyer_from_environ is not None:
                buyer_id = buyer_from_environ(environ)
            elif allow_unauthenticated_buyer:
                buyer_id = (qs.get("buyer_id") or [None])[0]
            else:
                buyer_id = None
            if not buyer_id:
                status, headers, body = _json_response("401 Unauthorized", {"error": "unauthorized"}, cors_headers=api_cors)
                start_response(status, headers)
                return [body]
            period = (qs.get("period") or [None])[0]
            items = qs.get("item") or None
            usage = acceptor.prior_usage(buyer_id, period=period, items=items, now=now_val)
            status, headers, body = _json_response("200 OK", {"buyer_id": buyer_id, "usage": usage}, cors_headers=api_cors)
            start_response(status, headers)
            return [body]

        status, headers, body = _json_response("404 Not Found", {"error": "not_found"}, cors_headers=api_cors)
        start_response(status, headers)
        return [body]

    return app


__all__ = [
    "MAX_ACCEPT_BODY_BYTES",
    "make_wsgi_app",
    "parse_accept_payload",
    "static_response",
]
