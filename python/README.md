# pricebook-md

The reference implementation of [pricebook.md](https://www.pricebook.md), spec
`pricebook.md/0.2`. A seller publishes a signed price list at a fixed address; anyone can get a
quote from it and later recompute that quote to check it. This package is the Python library
and the `pricebook` command. Python 3.11 or later.

```sh
pip install pricebook-md
pricebook --help
```

`pip install pricebook.md` installs the same package.

## Get a quote

From the command line, from the sample seller:

```sh
pricebook quote https://www.pricebook.md api.call=2500 --save order
pricebook check order --origin https://www.pricebook.md
```

From Python:

```python
from pricebook.fetch import fetch_quote

quote = fetch_quote("https://www.pricebook.md", {"api.call": 2500})
if not quote.ok:
    raise SystemExit(quote.reason)
print(quote.total_text, quote.receipt_digest)
```

## Sell

`pricebook init` writes a `pricebook.toml` to fill in, and `pricebook build` signs it into the
three files you publish. See [Publish a price list](https://www.pricebook.md/docs/sell/).

## What is in the package

| Module | What |
|---|---|
| `pricebook` | `verify_file`, `evaluate`, `build_request`, `check_receipt`, `check_prior_usage`, `check_succession`, `parse_pin`, `PricebookArchive`, `SellerAcceptor`, `MemoryReceiptStore`, canonical JSON. Works on bytes you hold; opens no socket. |
| `pricebook.fetch` | `fetch_pricebook` and `fetch_quote`: fetch from a seller's origin, verify, price. The only outbound network code, and opt-in. |
| `pricebook.http` | Zero-dependency WSGI and static-file helpers (`static_response`, `make_wsgi_app`) for serving pricebooks and accepting receipts. |
| `pricebook.source` | `pricebook.toml`, the hand-written source that `pricebook build` compiles. A convenience, not part of the standard. |
| `pricebook.reasons` | What each reason code means and what to do about it. |

Evaluation, parsing and canonicalization use only the standard library. Signing and signature
verification use the `cryptography` package, which is installed with this one.

## More

- [Documentation](https://www.pricebook.md/docs/): [buy](https://www.pricebook.md/docs/buy/),
  [check a receipt](https://www.pricebook.md/docs/check/),
  [the library](https://www.pricebook.md/docs/libraries/),
  [every command](https://www.pricebook.md/docs/cli/),
  [reason codes](https://www.pricebook.md/docs/reasons/)
- [The specification](https://www.pricebook.md/spec/)
- [Source, the JavaScript and Go implementations, and the conformance vectors](https://github.com/Sharathvc23/pricebook.md)
- [Changelog](https://github.com/Sharathvc23/pricebook.md/blob/main/CHANGELOG.md)

MIT license. Copyright (c) 2026 StellarMinds.ai.
