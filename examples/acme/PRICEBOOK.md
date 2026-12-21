---
pricebook_spec: "pricebook.md/0.1"
pricebook_url: "https://acme.example/.well-known/pricebook.json"
pricebook_digest: "sha256:8a4f96977241d28a5085821b1a0235520b583673f006baec160d473ec1c5f7c3"
---

# Acme Agent Services pricebook

This page is a summary for readers. It is not the price list. The price list is the signed
file named in the front matter above, and a quote is whatever a conforming evaluator computes
from that file. If this page and that file disagree, the file is right.

- Seller: `https://acme.example`
- Serial: 1
- Valid from 2027-01-04T00:00:00Z until 2027-01-11T00:00:00Z (exclusive)
- Asset: USD, amounts in units of 10^-2
- A quote stays good for 900 seconds

## Items

| Item | Model | Price | Notes |
|---|---|---|---|
| `attest.call` | graduated | 1 to 1,000: 5.00 USD per 1,000 call<br>1,001 to 10,000: 3.50 USD per 1,000 call<br>10,001+: 2.00 USD per 1,000 call | each band prices only the units inside it |
| `sandbox.second` | per_unit | 0.25 USD per 100,000 second | billed for at least 60 |
| `priority.tx` | fixed | 0.25 USD |  |

## Entitlements

| Entitlement | Discount | Applies to |
|---|---|---|
| `partner` | 15.00% | `attest.call`, `sandbox.second` |

One entitlement applies per line: the largest discount the buyer has proved.
