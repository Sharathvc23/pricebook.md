#!/usr/bin/env python3
"""Conformance adapter for the Python implementation in ../../python.

Run it with: python3 conformance/run.py -- python3 conformance/adapters/python_adapter.py

It is also a template. Each op below is a few lines: decode the inputs, call the
implementation, and turn its result or its refusal into a reply. conformance/README.md
defines every op.
"""

import base64
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "python"))

from pricebook import (  # noqa: E402
    MAX_BYTES,
    MAX_RECEIPT_BYTES,
    SPEC,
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


def b64(data):
    return base64.b64encode(data).decode("ascii")


def unb64(text):
    return base64.b64decode(text, validate=True)


def handle(req):
    op = req["op"]
    if op == "hello":
        return {"name": "pricebook (Python reference)", "spec": SPEC}
    if op == "parse":
        limit = MAX_RECEIPT_BYTES if req["limit"] == "receipt" else MAX_BYTES
        value = strict_parse(unb64(req["bytes_b64"]), max_bytes=limit)
        return {"ok": True, "canonical_b64": b64(canonicalize(value)), "digest": digest(value)}
    if op == "validate":
        validate_pricebook(req["pricebook"])
        return {"ok": True, "pricebook_digest": digest(req["pricebook"])}
    if op == "verify":
        keys = unb64(req["keys_b64"]) if "keys_b64" in req else req["keys"]
        result = verify_file(unb64(req["file_b64"]), keys, req.get("pin"), req.get("origin"), req.get("book"))
        if result["result"] != "verified":
            return {"ok": False, "reason": result["reason"]}
        return {"ok": True, "pricebook_digest": result["pricebook_digest"], "key_id": result["key_id"]}
    if op == "pin":
        pin = parse_pin(unb64(req["markdown_b64"]))
        return {"ok": True, "url": pin["url"], "digest": pin["digest"]}
    if op == "succession":
        return {"ok": True, "result": check_succession(req["known"], req["candidate"])}
    if op == "evaluate":
        return {"ok": True, "receipt_b64": b64(canonicalize(evaluate(req["pricebook"], req["request"])))}
    return {"unsupported": True}


def main():
    for line in sys.stdin:
        try:
            reply = handle(json.loads(line))
        except PricebookError as exc:
            reply = {"ok": False, "reason": exc.reason, "detail": exc.detail}
        sys.stdout.write(json.dumps(reply) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
