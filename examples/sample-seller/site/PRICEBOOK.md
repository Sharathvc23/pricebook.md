---
pricebook_spec: "pricebook.md/0.1"
pricebook_url: "https://www.pricebook.md/.well-known/pricebook.json"
pricebook_digest: "sha256:7f0eb03f20b7a6bfaa5c99a363417cfb16913c22834aeae3fec4bf46f291e26b"
---

# Sample Seller pricebook

This page is a summary for readers. It is not the price list. The price list is the signed
file named in the front matter above, and a quote is whatever a conforming evaluator computes
from that file. If this page and that file disagree, the file is right.

- Seller: `https://www.pricebook.md`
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
