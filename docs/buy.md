# Get a quote your agent can prove

A buyer needs only the seller's address. In one step the tool fetches the seller's key set and
signed price list, checks the signature, the address and the fingerprint, and prices the
order. The result is a receipt that anyone can recompute.

**At the end you will have** a quote for 2,500 API calls from a live seller, a folder holding
the five files behind it, and a command that proves it still holds.

This page uses the sample seller at `https://pricebook.stellarminds.ai`. Its prices are real
and signed, and nothing there is for sale, so you can try anything.

## Install

Python 3.11 or later:

```console
pip install "git+https://github.com/Sharathvc23/pricebook.md#subdirectory=python"
```

For JavaScript (Node.js 20 or later), the package is not on npm yet. Use a checkout:

```console
git clone https://github.com/Sharathvc23/pricebook.md
npm install ./pricebook.md/js
```

## 1. Ask for a quote

```sh
pricebook quote https://pricebook.stellarminds.ai api.call=2500 --explain
```

```python
from pricebook.fetch import fetch_quote

quote = fetch_quote("https://pricebook.stellarminds.ai", {"api.call": 2500})
if not quote.ok:
    raise SystemExit(quote.reason)
print(quote.total_text)        # 12.50 USD
print(quote.receipt_digest)    # sha256:...
```

```js
import { fetchQuote } from 'pricebook-md';

const quote = await fetchQuote('https://pricebook.stellarminds.ai', { 'api.call': 2500 });
if (!quote.ok) throw new Error(quote.reason);
console.log(quote.total);          // "1250", in cents
console.log(quote.receiptDigest);  // sha256:...
```

The command prints:

```output
verified https://pricebook.stellarminds.ai: serial 1 (first), matches its PRICEBOOK.md
Sample Seller (https://pricebook.stellarminds.ai), pricebook serial 1, prices in USD
  api.call  2,500 call at 0.005 USD/call  12.50
  Total                                   12.50 USD
Quote (final) good from ... until ...
receipt_digest: sha256:...
```

The first line says what was checked: the signature verified against the key set the seller
serves, the price list names that seller, and it is the one the seller's `PRICEBOOK.md` pins.
The quote is good for 15 minutes, as the seller's price list says.

Without `--explain` you get the receipt itself, as JSON. Its `total` is in the smallest unit of
the currency, as a string of digits: `"1250"` means 12.50 USD. Never parse `total_text` back
into a number.

## 2. If something is wrong, the message says what to do

```console
$ pricebook quote https://pricebook.stellarminds.ai api.cal=1
error: the pricebook has no item `api.cal`
  hint: did you mean `api.call`?
```

A refused price list is not priced at all. Every refusal has a reason code, such as
`digest_mismatch` or `expired`, and `pricebook explain <code>` says what it means. They are all
listed in [Reason codes](REASONS.md).

In code, a price list that cannot be verified or fetched raises an error. A price list that
verifies but cannot price this order, for example because it has expired, does not raise:
`quote.ok` is false and `quote.reason` says why.

## 3. Keep it and prove it

`--save` keeps the five files needed to check the quote later: the signed price list, the key
set, `PRICEBOOK.md`, the request and the receipt.

```sh
pricebook quote https://pricebook.stellarminds.ai api.call=2500 --save order
pricebook check order --origin https://pricebook.stellarminds.ai
```

```output
saved pricebook.json, pricebook-keys.json, request.json, receipt.json and PRICEBOOK.md in order/
holds: 12.50 USD, final
```

`check` recomputes the receipt from the price list and the request, and checks that the price
list is the one `PRICEBOOK.md` pins and that the quote is still live. Anyone holding the
folder gets the same answer, with any implementation. See
[Check a receipt someone hands you](check.md).

## Options

| Option | What it does |
|---|---|
| `--cap` | Ask for a not-to-exceed quote instead of a final one |
| `--claim partner=sha256:...` | Claim a discount you have proved. See [Discounts that need evidence](discounts.md) |
| `--prior tokens=800000` | State your usage so far this period, for prices by band. See [Prices by band and prior usage](tiered-pricing.md) |
| `--state seen.json` | Remember the last price list accepted from each seller and refuse an older one |
| `--save DIR` | Keep the five files in `DIR` |

All options are in the [command line reference](cli.md).

## Next

- [Check a receipt someone hands you](check.md)
- [Give your agent a quote tool](agent-tool.md)
- [Open this quote in the playground](https://pricebook.stellarminds.ai/playground/?site=https://pricebook.stellarminds.ai)
