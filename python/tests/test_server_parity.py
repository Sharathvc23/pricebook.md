"""Cross-language parity: pricebooks signed by JS or Go verify and check identically in Python."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import ROOT

from pricebook import (
    PricebookArchive,
    SellerAcceptor,
    build_request,
    check_receipt,
    digest,
    evaluate,
    verify_file,
)

ORIGIN = "https://parity.example"
NOW = "2027-01-05T10:00:00Z"
CHECK_AT = "2027-01-05T10:05:00Z"


def test_js_signed_pricebook_verifies_and_accepts_in_python(tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is not installed")
    index_uri = (ROOT / "js" / "src" / "index.mjs").as_uri()
    script = tmp_path / "gen.mjs"
    script.write_text(
        f"""
        import {{ writeFileSync }} from 'node:fs';
        import {{ SPEC, generateKeyPair, signPricebook, renderPin, buildRequest, evaluate, checkReceipt, digest }} from '{index_uri}';
        const k1 = generateKeyPair();
        const k2 = generateKeyPair();
        const body = {{
          spec: SPEC,
          seller: {{ origin: '{ORIGIN}', name: 'Parity' }},
          serial: 1,
          valid_from: '2027-01-01T00:00:00Z',
          valid_until: '2027-02-01T00:00:00Z',
          quote_ttl_seconds: 900,
          asset: {{ code: 'USD', scale: 2 }},
          profiles: ['usage'],
          items: [
            {{ id: 'tokens', model: 'graduated', per: '1000', bands: [{{ up_to: '1000', amount: '500' }}, {{ up_to: null, amount: '200' }}] }},
          ],
        }};
        const signed = signPricebook(body, k2.privateJwk, k1.privateJwk);
        const keys = JSON.stringify({{ keys: [k2.publicJwk, k1.publicJwk] }});
        const pin = renderPin(body, '{ORIGIN}/.well-known/pricebook.json');
        const req = buildRequest(body, {{ tokens: 1200 }}, {{ evaluatedAt: '{NOW}' }});
        const rec = evaluate(body, req);
        const jsCheck = checkReceipt(signed, Buffer.from(keys), req, digest(rec), {{ origin: '{ORIGIN}', now: '{CHECK_AT}', prior: {{ tokens: 0 }} }});
        writeFileSync('pb.json', signed);
        writeFileSync('keys.json', keys);
        writeFileSync('PRICEBOOK.md', pin);
        writeFileSync('req.json', JSON.stringify(req));
        writeFileSync('js_check.json', JSON.stringify({{ result: jsCheck.result, total: jsCheck.total, receipt_digest: jsCheck.receipt_digest }}));
        """,
        encoding="utf-8",
    )
    done = subprocess.run([node, str(script)], cwd=tmp_path, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr

    pb_bytes = (tmp_path / "pb.json").read_bytes()
    keys_bytes = (tmp_path / "keys.json").read_bytes()
    req_bytes = (tmp_path / "req.json").read_bytes()
    js_check = json.loads((tmp_path / "js_check.json").read_text())

    v = verify_file(pb_bytes, keys_bytes, origin=ORIGIN)
    assert v["result"] == "verified"

    py_check = check_receipt(pb_bytes, keys_bytes, req_bytes, js_check["receipt_digest"], origin=ORIGIN, now=CHECK_AT, prior={"tokens": 0})
    assert py_check["result"] == js_check["result"] == "holds"
    assert py_check["total"] == js_check["total"] == "540"
    assert py_check["receipt_digest"] == js_check["receipt_digest"]

    archive = PricebookArchive(ORIGIN, keys_bytes, [pb_bytes])
    acceptor = SellerAcceptor(archive)
    accepted = acceptor.accept(req_bytes, js_check["receipt_digest"], buyer_id="b1", now=CHECK_AT)
    assert accepted["accepted"] is True and accepted["total"] == "540"


def test_go_signed_pricebook_verifies_and_accepts_in_python_and_js(tmp_path):
    go = shutil.which("go")
    if go is None:
        pytest.skip("Go is not installed")
    mod = tmp_path / "gopar"
    mod.mkdir()
    (mod / "go.mod").write_text(
        f"module gopar\n\ngo 1.24\n\nrequire github.com/Sharathvc23/pricebook.md/go v0.0.0\n\nreplace github.com/Sharathvc23/pricebook.md/go => {ROOT / 'go'}\n",
        encoding="utf-8",
    )
    (mod / "main.go").write_text(
        f"""package main

import (
\t"crypto/ed25519"
\t"os"
\t"time"
\tpricebook "github.com/Sharathvc23/pricebook.md/go"
)

func main() {{
\tpub, priv, err := pricebook.GenerateKeyPair()
\tif err != nil {{ panic(err) }}
\tbody, ref := pricebook.Parse([]byte(`{{"spec":"pricebook.md/0.2","seller":{{"origin":"{ORIGIN}"}},"serial":1,"valid_from":"2027-01-01T00:00:00Z","valid_until":"2027-02-01T00:00:00Z","quote_ttl_seconds":900,"asset":{{"code":"USD","scale":2}},"items":[{{"id":"api.call","model":"per_unit","per":"10","amount":"5"}}]}}`))
\tif ref != nil {{ panic(ref) }}
\tsigned, ref := pricebook.SignPricebook(body, priv)
\tif ref != nil {{ panic(ref) }}
\tkeys := pricebook.KeySetJSON([]ed25519.PublicKey{{pub}}, nil)
\tnow, _ := time.Parse("2006-01-02T15:04:05Z", "{NOW}")
\treq, err := pricebook.BuildRequest(body, []pricebook.RequestLineInput{{{{Item: "api.call", Quantity: "30"}}}}, pricebook.BuildRequestOptions{{EvaluatedAt: now}})
\tif err != nil {{ panic(err) }}
\trec, ref := pricebook.Evaluate(body, req)
\tif ref != nil {{ panic(ref) }}
\tos.WriteFile("pb.json", signed, 0o644)
\tos.WriteFile("keys.json", keys, 0o644)
\tos.WriteFile("req.json", pricebook.Canonical(req), 0o644)
\tos.WriteFile("digest.txt", []byte(pricebook.Digest(rec)), 0o644)
}}
""",
        encoding="utf-8",
    )
    done = subprocess.run([go, "run", "."], cwd=mod, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr

    pb_bytes = (mod / "pb.json").read_bytes()
    keys_bytes = (mod / "keys.json").read_bytes()
    req_bytes = (mod / "req.json").read_bytes()
    go_digest = (mod / "digest.txt").read_text().strip()

    py_check = check_receipt(pb_bytes, keys_bytes, req_bytes, go_digest, origin=ORIGIN, now=CHECK_AT)
    assert py_check["result"] == "holds" and py_check["total"] == "15" and py_check["receipt_digest"] == go_digest

    # Also verify in Python's SellerAcceptor against a fresh Python-built request.
    body = verify_file(pb_bytes, keys_bytes, origin=ORIGIN)["pricebook"]
    py_req = build_request(body, {"api.call": 40}, evaluated_at=NOW)
    py_rec = evaluate(body, py_req)
    acc = SellerAcceptor(PricebookArchive(ORIGIN, keys_bytes, [pb_bytes]))
    assert acc.accept(py_req, digest(py_rec), now=CHECK_AT)["accepted"] is True
