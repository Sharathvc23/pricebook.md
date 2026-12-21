---
pricebook_spec: "pricebook.md/0.1"
pricebook_url: "https://pricebook.stellarminds.ai/.well-known/pricebook.json"
pricebook_digest: "sha256:c640c0e4b7595e95717ba431f00254406c20451ba0e53d11c6ed05ca0a405423"
---

# Sample Seller pricebook

This page is a summary for readers. It is not the price list. The price list is the signed
file named in the front matter above, and a quote is whatever a conforming evaluator computes
from that file. If this page and that file disagree, the file is right.

- Seller: `https://pricebook.stellarminds.ai`
- Serial: 1
- Valid from 2026-12-01T00:00:00Z until 2028-01-01T00:00:00Z (exclusive)
- Asset: USD, amounts in units of 10^-2
- A quote stays good for 900 seconds

## Items

| Item | Model | Price | Notes |
|---|---|---|---|
| `api.call` | per_unit | 0.05 USD per 10 call |  |
| `tokens` | graduated | 1 to 1,000,000: 0.50 USD per 1,000 token<br>1,000,001 to 10,000,000: 0.35 USD per 1,000 token<br>10,000,001+: 0.20 USD per 1,000 token | each band prices only the units inside it |
| `support.priority` | fixed | 25.00 USD per P1M |  |

## Entitlements

| Entitlement | Discount | Applies to |
|---|---|---|
| `partner` | 15.00% | `api.call`, `tokens` |

One entitlement applies per line: the largest discount the buyer has proved.

## About this seller

This is the sample seller of the pricebook.md documentation, at
<https://pricebook.stellarminds.ai/docs/>. Nothing here is for sale. Quotes against it are
real and can be checked by anyone, but there is no checkout and no payment.
