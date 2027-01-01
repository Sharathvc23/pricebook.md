#!/usr/bin/env python3
"""Minimal zero-dependency seller server for pricebook.md.

Serves static pricebook files (``/.well-known/pricebook.json``,
``/.well-known/pricebook-keys.json``, ``/PRICEBOOK.md``) alongside ``POST /orders``
(receipt verification, replay protection, and usage-profile tracking) and ``GET /usage``.

Usage:
    python3 examples/seller-server/server.py --origin https://www.pricebook.md \
        --site examples/sample-seller/site --port 8080

Pass ``--self-test`` to run an offline buyer-to-seller loop against the sample seller and exit.
"""

from __future__ import annotations

import argparse
import io
import json
import sys
from pathlib import Path
from wsgiref.simple_server import make_server

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "python") not in sys.path:
    sys.path.insert(0, str(ROOT / "python"))

from pricebook import PricebookArchive, SellerAcceptor  # noqa: E402
from pricebook.fetch import directory_transport, fetch_quote  # noqa: E402
from pricebook.http import make_wsgi_app  # noqa: E402


def build_app(origin: str, site_dir: Path, *, archive_dir: Path | None = None):
    archive = PricebookArchive.from_directory(origin, site_dir, archive_dir=archive_dir)
    acceptor = SellerAcceptor(archive)
    # In production, authenticate the caller and derive buyer_id from your auth middleware
    # instead of trusting a request header.
    return make_wsgi_app(
        site_dir,
        acceptor,
        buyer_from_environ=lambda env: env.get("HTTP_X_BUYER_ID"),
    )


def run_self_test(origin: str, site_dir: Path) -> int:
    app = build_app(origin, site_dir)
    quote = fetch_quote(origin, {"tokens": 600_000}, transport=directory_transport(origin, site_dir))
    assert quote.ok, quote.reason

    def call(method: str, path: str, body: bytes = b"") -> tuple[int, bytes]:
        captured: dict[str, str] = {}

        def start_response(status: str, _headers):
            captured["status"] = status

        env = {
            "REQUEST_METHOD": method,
            "PATH_INFO": path,
            "QUERY_STRING": "",
            "CONTENT_LENGTH": str(len(body)),
            "wsgi.input": io.BytesIO(body),
            "HTTP_X_BUYER_ID": "demo-buyer",
        }
        raw = b"".join(app(env, start_response))
        return int(captured["status"].split()[0]), raw

    payload = json.dumps({"request": quote.request, "receipt_digest": quote.receipt_digest}).encode("utf-8")
    status, first = call("POST", "/orders", payload)
    assert status == 200, (status, first)
    replay_status, replay = call("POST", "/orders", payload)
    assert replay_status == 409, (replay_status, replay)
    usage_status, usage = call("GET", "/usage")
    assert usage_status == 200, (usage_status, usage)
    print(f"accepted: {json.loads(first)['total']} (digest {quote.receipt_digest})")
    print(f"replay:   HTTP {replay_status} ({json.loads(replay)['reason']})")
    print(f"usage:    {usage.decode('utf-8').strip()}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Run a minimal pricebook.md seller server.")
    parser.add_argument("--origin", default="https://www.pricebook.md", help="seller origin named in pricebook.json")
    parser.add_argument("--site", type=Path, default=ROOT / "examples" / "sample-seller" / "site", help="folder built by pricebook build")
    parser.add_argument("--archive", type=Path, default=None, help="optional folder of older signed pricebooks")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--self-test", action="store_true", help="run an in-process buyer-to-seller check and exit")
    args = parser.parse_args()

    if args.self_test:
        return run_self_test(args.origin, args.site)

    app = build_app(args.origin, args.site, archive_dir=args.archive)
    print(f"Serving {args.site} for {args.origin} on http://{args.host}:{args.port}")
    with make_server(args.host, args.port, app) as httpd:
        httpd.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
