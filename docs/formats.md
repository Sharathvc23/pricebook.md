# The five files

A seller publishes three files. A buyer writes a request, and evaluation produces a receipt.
Those five files are everything a quote is made of, and everything needed to check one.

| File | Written by | Where | Size limit | Schema |
|---|---|---|---|---|
| `PRICEBOOK.md` | seller | `<origin>/PRICEBOOK.md` | 1 MiB | none: see below |
| `pricebook.json` | seller | `<origin>/.well-known/pricebook.json` | 1 MiB | [`pricebook-file.schema.json`](../schemas/pricebook-file.schema.json) |
| `pricebook-keys.json` | seller | `<origin>/.well-known/pricebook-keys.json` | 1 MiB | a JWK Set (RFC 7517) |
| `request.json` | buyer | wherever the buyer keeps it | 1 MiB | [`request.schema.json`](../schemas/request.schema.json) |
| `receipt.json` | evaluation | wherever it is needed | 2 MiB | [`receipt.schema.json`](../schemas/receipt.schema.json) |

The JSON Schemas are informative: they describe the shape, and the
[specification](../SPEC.md) has rules they cannot express. Every JSON file is read under a
strict profile: no floating point numbers, no repeated keys, and every number a string of
digits where it is an amount or a quantity. The examples on this page come from a quote of the
sample seller, the one [Get a quote your agent can prove](buy.md) makes.

## PRICEBOOK.md

A Markdown page for people. It starts with a **pin**, which names the signed price list and its
fingerprint. The rest is free Markdown and has no effect on any price.

```text
---
pricebook_spec: "pricebook.md/0.2"
pricebook_url: "https://www.pricebook.md/.well-known/pricebook.json"
pricebook_digest: "sha256:eeb8eb2cf39425acd49ed1b6ef2cfb67df2a52f932d15e66128608870a88db29"
---

# Sample Seller pricebook
...
```

The pin is not YAML. It has the form above, one `name: "value"` per line, in any order; other
names are skipped. The rules are in section [2.1](../SPEC.md#21-pricebookmd). Never take a price from the Markdown.

## pricebook.json

The signed price list: a body, and up to eight signatures over it. The file is in canonical
form, one exact sequence of bytes, so the same body always has the same fingerprint.

```json
{
  "pricebook": {
    "spec": "pricebook.md/0.2",
    "seller": { "origin": "https://www.pricebook.md", "name": "Sample Seller" },
    "profiles": [ "usage" ],
    "serial": 2,
    "previous": "sha256:7f0eb03f...",
    "valid_from": "2026-12-01T00:00:00Z",
    "valid_until": "2028-01-01T00:00:00Z",
    "quote_ttl_seconds": 900,
    "asset": { "code": "USD", "scale": 2 },
    "items": [
      { "id": "api.call", "model": "per_unit", "unit": "call", "per": "10", "amount": "5",
        "description": "One API call." },
      ...
    ],
    "entitlements": [ ... ]
  },
  "signatures": [
    { "alg": "Ed25519", "key_id": "SpWK93RtSUgCNZFepI6cHOB9M8B4jlKWb-25Kquy8vc", "sig": "-9KJN8lW..." }
  ]
}
```

Amounts are whole numbers of the asset's smallest unit. With `scale` 2 that is cents, so
`"amount": "5"` per `"per": "10"` calls is half a cent a call. The members and the four pricing
models are in sections [4](../SPEC.md#4-the-pricebook-body) and
[5](../SPEC.md#5-the-signed-file-and-keys).

## pricebook-keys.json

The seller's public keys, as a JWK Set. A key's id is computed from the key, never declared.

```json
{
  "keys": [
    { "kty": "OKP", "crv": "Ed25519", "x": "r6QYDTSJZG1k_WhtWVQon4yE_cPD4nhB9_ulXI5jKNs" },
    { "kty": "OKP", "crv": "Ed25519", "x": "j4YXr15oZAQvjjePWd8NjcZQUUyxjgEIJ8kTdv9YtYE" }
  ]
}
```

It is trusted because the seller's own origin serves it over HTTPS. The second key here is
the one that signed the previous draft's price list, kept until quotes from it have expired.
A key set can also carry `min_serial`, the lowest serial of each book still in force. See section
[5.3](../SPEC.md#53-the-key-set).

## request.json

The buyer's order: which price list, which items and how many, at what time, and a random
nonce that makes the request unique.

```json
{
  "spec": "pricebook.md/0.2",
  "pricebook_digest": "sha256:eeb8eb2cf39425acd49ed1b6ef2cfb67df2a52f932d15e66128608870a88db29",
  "asset": "USD",
  "evaluated_at": "2026-12-21T22:33:44Z",
  "nonce": "1VXdnVRZbPd9I3DYTZlvlA",
  "mode": "final",
  "lines": [ { "item": "api.call", "quantity": "2500" } ]
}
```

A line can add `prior_quantity` when the price list has the `usage` profile, and the request
can add `entitlements` claims. See section
[7](../SPEC.md#7-the-quote-request).

## receipt.json

The result of evaluating the request against the price list. It repeats what it was computed
from by digest, and every line, band and discount:

```json
{
  "spec": "pricebook.md/0.2",
  "outcome": "quoted",
  "reason": "ok",
  "pricebook_digest": "sha256:eeb8eb2c...",
  "request_digest": "sha256:8e075998...",
  "seller_origin": "https://www.pricebook.md",
  "serial": 2,
  "asset": { "code": "USD", "scale": 2 },
  "mode": "final",
  "evaluated_at": "2026-12-21T22:33:44Z",
  "expires_at": "2026-12-21T22:48:44Z",
  "nonce": "1VXdnVRZbPd9I3DYTZlvlA",
  "lines": [
    { "item": "api.call", "model": "per_unit", "quantity": "2500", "billable_quantity": "2500",
      "per": "10", "gross": "1250", "discount_bps": 0, "discount": "0", "net": "1250" }
  ],
  "total": "1250"
}
```

A receipt is stored in canonical form, the bytes evaluation produces, so it can be compared
byte for byte. A receipt whose order cannot be priced has `outcome` `rejected` and a reason.
See section [9](../SPEC.md#9-the-quote-receipt).

## Next

- [Reason codes](REASONS.md)
- [Specification](../SPEC.md)
