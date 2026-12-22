#!/usr/bin/env python3
"""Differential test: random inputs through the Python, JavaScript and Go implementations.

The conformance vectors are written by hand and cover the cases someone thought of. This
script covers the ones nobody thought of: it generates random pricebooks, requests and byte
strings from a seed, records what the Python implementation does with each, and has the
JavaScript and Go implementations do the same work. Any difference is a bug in one of them
or a gap in the specification. The Go half is skipped, with a notice, when no Go toolchain is
installed; pass --require-go to make that an error.

    python3 tools/fuzz_diff.py --cases 20000 --seed 1

Three comparisons:

* evaluate: the receipt must be byte-identical, or both must refuse with the same reason.
* parse: both must accept or both must refuse. When both accept, the canonical bytes must be
  equal. When both refuse, the reason is compared too, but a difference there is only counted,
  because the specification leaves the reason open when a document has more than one of the
  defects of section 3.1.
* schema: a randomly damaged pricebook must get the same verdict from both.
* verify: a signed file with a few bytes changed must get the same result and the same reason
  from both. The one exception is the same as for parse: two different reading reasons.
"""

from __future__ import annotations

import argparse
import base64
import copy
import json
import random
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python"))

from pricebook import SPEC, PricebookError, canonicalize, digest, evaluate, strict_parse, validate_pricebook, verify_file  # noqa: E402

IDS = ["a", "b.c", "tokens-in", "x_1", "constructor", "tostring", "proto", "hasownproperty", "9", "z.z-z_z"]
STAMPS = ["2026-10-01T00:00:00Z", "2026-10-03T12:00:00Z", "2026-10-07T23:59:59Z", "2026-10-08T00:00:00Z", "2026-09-30T23:59:59Z", "2028-02-29T23:59:59Z"]


def digits(rng: random.Random, limit: int) -> str:
    """A digit string, biased toward small values, round values and the limit."""
    roll = rng.random()
    if roll < 0.10:
        return "0"
    if roll < 0.20:
        return "1"
    if roll < 0.60:
        return str(rng.randint(0, 2000))
    if roll < 0.75:
        return str(10 ** rng.randint(0, limit - 1))
    if roll < 0.85:
        return "9" * rng.randint(1, limit)
    return str(rng.randint(0, 10 ** rng.randint(1, limit) - 1))


def make_item(rng: random.Random, item_id: str) -> dict[str, Any]:
    model = rng.choice(["fixed", "per_unit", "graduated", "volume"])
    item: dict[str, Any] = {"id": item_id, "model": model}
    if rng.random() < 0.2:
        item["unit"] = rng.choice(["token", "call", "second", "gb_hour"])
    if model == "fixed":
        item["amount"] = digits(rng, 30)
        if rng.random() < 0.3:
            item["period"] = rng.choice(["P1M", "P7D", "P1Y", "P2W"])
        return item
    item["per"] = str(max(1, int(digits(rng, 18))))
    if model == "per_unit":
        item["amount"] = digits(rng, 30)
    else:
        bands, upper = [], 0
        for _ in range(rng.randint(1, 5)):
            upper += max(1, int(digits(rng, 8)))
            bands.append({"up_to": str(upper), "amount": digits(rng, 24)})
        if rng.random() < 0.6:
            bands[-1]["up_to"] = None
        item["bands"] = bands
    if rng.random() < 0.3:
        item["minimum_quantity"] = digits(rng, 6)
    low = int(digits(rng, 12)) if rng.random() < 0.25 else None
    high = int(digits(rng, 14)) if rng.random() < 0.25 else None
    if low is not None and high is not None and low > high:
        low, high = high, low
    if low is not None:
        item["minimum_charge"] = str(low)
    if high is not None:
        item["maximum_charge"] = str(high)
    return item


def make_pricebook(rng: random.Random) -> dict[str, Any]:
    ids = rng.sample(IDS, rng.randint(1, 6))
    body: dict[str, Any] = {
        "spec": SPEC,
        "seller": {"origin": "https://seller.example"},
        "serial": 1,
        "valid_from": "2026-10-01T00:00:00Z",
        "valid_until": rng.choice(["2026-10-08T00:00:00Z", "2028-03-01T00:00:00Z"]),
        "quote_ttl_seconds": rng.choice([1, 60, 900, 86400, 2_592_000]),
        "asset": {"code": rng.choice(["USD", "USDC", "EUR", "JPY", "ETH"]), "scale": rng.choice([0, 2, 6, 18, 30])},
        "items": [make_item(rng, item_id) for item_id in ids],
    }
    if rng.random() < 0.6:
        body["profiles"] = ["usage"]
    if rng.random() < 0.2:
        body["book"] = rng.choice(["usdc", "eu", "b2b-2027"])
    if rng.random() < 0.6:
        names = rng.sample(["partner", "edu", "nonprofit", "constructor", "volume-10"], rng.randint(1, 4))
        body["entitlements"] = [
            {"id": name, "discount_bps": rng.choice([1, 50, 333, 1500, 5000, 9999, 10000, rng.randint(1, 10000)]), "items": rng.sample(ids, rng.randint(1, len(ids)))}
            for name in names
        ]
    return body


def make_request(rng: random.Random, body: dict[str, Any], case: int) -> dict[str, Any]:
    ids = [item["id"] for item in body["items"]]
    models = {item["id"]: item["model"] for item in body["items"]}
    lines = []
    pool = ids + (["missing"] if rng.random() < 0.05 else [])
    chosen = rng.sample(pool, rng.randint(1, len(pool)))
    if rng.random() < 0.04:
        chosen.append(rng.choice(chosen))
    for item_id in chosen:
        quantity = "1" if models.get(item_id) == "fixed" and rng.random() < 0.9 else digits(rng, 18 if rng.random() < 0.1 else 9)
        entry = {"item": item_id, "quantity": quantity}
        if (models.get(item_id) == "graduated" and rng.random() < 0.5) or rng.random() < 0.03:
            entry["prior_quantity"] = digits(rng, 9)
        lines.append(entry)
    request: dict[str, Any] = {
        "spec": SPEC,
        "pricebook_digest": digest(body) if rng.random() < 0.97 else "sha256:" + "00" * 32,
        "asset": body["asset"]["code"] if rng.random() < 0.97 else "XTS",
        "evaluated_at": rng.choice(STAMPS) if rng.random() < 0.3 else "2026-10-03T12:00:00Z",
        "nonce": base64.urlsafe_b64encode(case.to_bytes(16, "big")).rstrip(b"=").decode(),
        "mode": rng.choice(["final", "final", "cap"]),
        "lines": lines,
    }
    offered = [e["id"] for e in body.get("entitlements", [])]
    if offered and rng.random() < 0.7:
        claims = rng.sample(offered, rng.randint(1, len(offered)))
        if rng.random() < 0.04:
            claims.append(rng.choice(claims + ["nobody"]))
        request["entitlements"] = [{"id": name, "proof_digest": "sha256:" + "11" * 32} for name in claims]
    return request


JUNK: list[Any] = [None, True, 0, -1, 1, 2**53 - 1, "", "0", "01", "1.0", "-1", "1e3", " 1", [], {}, "x" * 600, "9" * 31, "sha256:xyz"]


def damage(rng: random.Random, value: Any) -> None:
    """Change one thing somewhere inside ``value``, in place."""
    containers: list[Any] = []

    def walk(node: Any) -> None:
        if isinstance(node, (dict, list)):
            containers.append(node)
            for child in node.values() if isinstance(node, dict) else node:
                walk(child)

    walk(value)
    node = rng.choice(containers)
    if isinstance(node, dict):
        roll = rng.random()
        if node and roll < 0.35:
            del node[rng.choice(list(node))]
        elif node and roll < 0.85:
            node[rng.choice(list(node))] = copy.deepcopy(rng.choice(JUNK))
        else:
            node[rng.choice(["extra", "amount", "per", "bands", "period", "previous", "constructor"])] = copy.deepcopy(rng.choice(JUNK))
    elif node and rng.random() < 0.5:
        node[rng.randrange(len(node))] = copy.deepcopy(rng.choice(JUNK))
    elif node and rng.random() < 0.5:
        node.append(copy.deepcopy(node[0]))
    else:
        node.clear()


SPLICES = [b'"a":1,', b"1.0", b"1e2", b"-0", b"9007199254740992", b"\\u0000", b"\\ud800", b"\xff", b"\xc3\xa9", b" ", b"\n", b"{", b"[", b"]", b"}", b",", b'"', b"\\", b"null", b"NaN", b"\xef\xbb\xbf", b"0", b"00", b'"\xc3\xa9":1,']


def mutate_bytes(rng: random.Random, data: bytes) -> bytes:
    out = bytearray(data)
    for _ in range(rng.randint(1, 3)):
        at = rng.randrange(len(out) + 1)
        roll = rng.random()
        if roll < 0.45:
            out[at:at] = rng.choice(SPLICES)
        elif roll < 0.65 and out:
            del out[at % len(out)]
        elif roll < 0.85 and out:
            out[at % len(out)] = rng.randrange(256)
        elif out:
            start = at % len(out)
            out[at:at] = out[start : start + rng.randint(1, 40)]
    return bytes(out)


def outcome(run: Any) -> dict[str, Any]:
    try:
        return {"ok": True, "canonical": canonicalize(run()).decode("utf-8")}
    except PricebookError as exc:
        return {"ok": False, "reason": exc.reason}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cases", type=int, default=5000)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--require-go", action="store_true", help="fail when the Go toolchain is not installed")
    args = parser.parse_args()
    rng = random.Random(args.seed)
    tally = {"quoted": 0, "rejected": 0, "refused": 0}
    signed = (ROOT / "examples" / "acme" / "pricebook.json").read_bytes()
    jwks = json.loads((ROOT / "examples" / "acme" / "pricebook-keys.json").read_text())
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "cases.jsonl"
        with path.open("w", encoding="utf-8") as out:
            for case in range(args.cases):
                body = make_pricebook(rng)
                request = make_request(rng, body, case)
                kind = rng.random()
                if kind < 0.70:
                    if rng.random() < 0.05:
                        damage(rng, request)
                    expect = outcome(lambda: evaluate(body, request))
                    if expect["ok"]:
                        tally[json.loads(expect["canonical"])["outcome"]] += 1
                    else:
                        tally["refused"] += 1
                    record = {"kind": "evaluate", "pricebook": body, "request": request, "expect": expect}
                elif kind < 0.74:
                    data = signed if rng.random() < 0.02 else mutate_bytes(rng, signed)
                    origin = "https://acme.example" if rng.random() < 0.9 else "https://other.example"
                    result = verify_file(data, jwks, None, origin)
                    result.pop("pricebook", None)
                    record = {"kind": "verify", "file_b64": base64.b64encode(data).decode(), "keys": jwks, "origin": origin, "expect": result}
                elif kind < 0.86:
                    damage(rng, body)
                    def check() -> Any:
                        validate_pricebook(body)
                        return digest(body)
                    record = {"kind": "schema", "pricebook": body, "expect": outcome(check)}
                else:
                    data = mutate_bytes(rng, canonicalize(body))
                    record = {"kind": "parse", "input_b64": base64.b64encode(data).decode(), "expect": outcome(lambda: strict_parse(data))}
                out.write(json.dumps(record) + "\n")
        commands = [(["node", str(ROOT / "tools" / "fuzz_check.mjs"), str(path)], ROOT)]
        if shutil.which("go"):
            commands.append((["go", "run", "./cmd/fuzzcheck", str(path)], ROOT / "go"))
        elif args.require_go:
            print("error: --require-go was given and no Go toolchain is installed", file=sys.stderr)
            return 2
        else:
            print("notice: no Go toolchain found; the Go implementation was not compared")
        failed = 0
        for command, cwd in commands:
            done = subprocess.run(command, capture_output=True, text=True, cwd=cwd)
            sys.stdout.write(done.stdout)
            sys.stderr.write(done.stderr)
            failed = failed or done.returncode
    print(f"python side: seed {args.seed}, {args.cases} cases, evaluate outcomes {tally}")
    return failed


if __name__ == "__main__":
    raise SystemExit(main())
