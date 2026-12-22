# Quickstart

Ten minutes, two sides: publish a price list as a seller, then buy against it as an agent
would, and keep a receipt that anyone can check.

<!-- Every `sh`, `python` and `js` block in this file is run by python/tests/test_quickstart.py,
     in order, in an empty folder. Blocks marked `shell` or `toml` are shown, not run. -->

You need Python 3.11 or later. From a checkout of this repository:

```shell
pip install ./python
```

This installs the `pricebook` command and the `pricebook` Python package. The JavaScript
package is in [`js/`](js/) and needs Node.js 20 or later.

## 1. Sell: publish a price list

Make a folder and start a pricebook in it:

```sh
mkdir acme && cd acme
pricebook init --seller https://acme.example --name "Acme"
```

That writes two files:

* `pricebook.toml`: your prices, with comments. Edit this.
* `pricebook.private.json`: your signing key. It is readable only by you and is added to
  `.gitignore`. Never commit or share it.

Prices in `pricebook.toml` are written the way you would say them:

```toml
[[item]]
id = "api.call"
unit = "call"
price = "0.005"            # half a cent per call

[[item]]
id = "tokens"
unit = "token"
per = 1000                 # prices below are per 1,000 tokens
graduated = [
  { up_to = 1000000, price = "0.50" },
  { up_to = 10000000, price = "0.35" },
  { price = "0.20" },      # everything above
]
```

There is no floating point anywhere. `"0.005"` is read digit by digit and stored exactly, as
5 cents per 10 calls. The four ways to write a price are `price` (per unit), `fee` (once per order),
`graduated` (each unit priced by its band) and `volume` (the band reached prices every unit).

Check it, then build it:

```sh
pricebook lint
pricebook build
```

`build` compiles the source, signs it, checks the result the way a buyer will, and writes the
three files to publish:

```shell
site/.well-known/pricebook.json        the signed price list
site/.well-known/pricebook-keys.json   your public key
site/PRICEBOOK.md                      a readable summary that pins the signed file
```

Upload the contents of `site/` to `https://acme.example`, so that
`https://acme.example/.well-known/pricebook.json` answers. To change a price, edit
`pricebook.toml` and run `pricebook build` again. Each build gets the next serial number, so
buyers can tell new prices from old ones and refuse a stale copy. `build` finds the last serial
in `site/`; in a fresh checkout, name the published price list with
`--previous https://acme.example`, or it starts again at serial 1.

## 2. Buy: get a quote

A buyer needs only the seller's origin. `pricebook quote` fetches the key set and the signed
file from the origin, checks the signature, the origin and the pin, and prices the order:

```shell
pricebook quote https://acme.example api.call=2500 tokens=1500000 --explain
```

`acme.example` is not a real seller, so try it against your `site/` folder before uploading.
`--from-dir` answers for the origin from local files through the same checks:

```sh
pricebook quote https://acme.example api.call=2500 tokens=1500000 --from-dir site --explain
```

```shell
verified https://acme.example: serial 1 (first), matches its PRICEBOOK.md
Acme (https://acme.example), pricebook serial 1, prices in USD
  api.call  2,500 call at 0.005 USD/call       12.50
  tokens  1,500,000 token, graduated
      band 1: 1,000,000 at 0.0005 USD/token   500.00
      band 2: 500,000 at 0.00035 USD/token    175.00
      line, rounded to the smallest unit      675.00
  Total                                       687.50 USD
Quote (final) good from ... until ...
note: tokens is priced by band and no prior usage was given, so this quote assumes none this billing period;
  it holds only if the seller's record agrees (SPEC.md 9.6). If you have used some, give it with --prior tokens=N
```

Without `--explain` you get the receipt itself: JSON that names the pricebook and the request
by hash and lists every line, band and discount. Its `total` is in the smallest unit of the
asset, as a string of digits: `"68750"` here means 687.50 USD.

A few options:

* `--cap` asks for a not-to-exceed quote instead of a final one.
* `--claim partner=sha256:...` claims a discount you have proved. Claim it only if you have
  checked the evidence; the evaluator takes claims as proved.
* `--prior tokens=250000` gives your prior usage this billing period, for graduated prices of
  a price list that counts usage (the `usage` profile; the sample seller's does):
  the billable units in `final` receipts the seller has already accepted. Leaving it out
  says none. Either way the quote holds only if the seller's own count gives the same price,
  so ask the seller for its count first.
* `--state seen.json` remembers the last pricebook accepted from each seller and refuses an
  older one, so a stale cache or a replay cannot roll prices back.

If something is wrong, the message says what to do:

```shell
$ pricebook quote https://acme.example api.cal=1 --from-dir site
error: the pricebook has no item `api.cal`
  hint: did you mean `api.call`?
```

That is a mistake in the order, exit status 2. A price list that is refused has a reason code
instead: `pricebook explain <code>` says what it means and how to fix it, and [`docs/REASONS.md`](docs/REASONS.md) lists them all.

## 3. Prove it: keep a receipt and check it

`--save` keeps everything needed to check the quote later: the signed pricebook, the key set,
the request, the receipt and, when the seller publishes one, its `PRICEBOOK.md`.

```sh
pricebook quote https://acme.example api.call=2500 --from-dir site --save order
pricebook check order --origin https://acme.example
```

`check` recomputes the receipt from the pricebook and the request. Given a folder, it first checks
the pricebook against the digest in the folder's `PRICEBOOK.md`, so the receipt is tied to the
pricebook the seller vouches for (`pin_checked` in the output; `--pin` or `--digest` replace the
folder's file). It reports two things
separately: whether the receipt recomputes (if it does, it always will), and whether the quote
is still live. `--historical` asks only the first, for audits. Anything a recomputation cannot
see, such as the evidence behind a claimed discount or the prior usage a graduated price
assumed (stated or left out), is listed under `outstanding`; then the result is
`incomplete` and the exit status 3, not `holds` and 0. A seller checking a receipt
before accepting it gives its own count of the buyer's prior usage, and `check` prices the
order again with it (SPEC.md 9.6):

```sh
pricebook quote https://acme.example tokens=1500000 --from-dir site --save usage
pricebook check usage --origin https://acme.example --prior tokens=0
```

## 4. In code

Python, one call:

```python
from pricebook.fetch import fetch_quote

quote = fetch_quote("https://acme.example", {"api.call": 2500})
if not quote.ok:
    raise SystemExit(quote.reason)
print(quote.total_text)        # 12.50 USD
print(quote.receipt_digest)    # send this with the payment
```

JavaScript, the same:

```js
import { fetchQuote } from 'pricebook-md';

const quote = await fetchQuote('https://acme.example', { 'api.call': 2500 });
if (!quote.ok) throw new Error(quote.reason);
console.log(quote.total);           // "1250", in cents
console.log(quote.receiptDigest);
```

Both refuse to price an order unless the pricebook verified against the seller's own key set.
A price list that is refused, or cannot be fetched, raises `PricebookError` or `FetchError`, and
an unknown item raises `ToolError`. A price list that verifies but cannot price the order, such
as an expired one, is not an exception: `quote.ok` is false and `quote.reason` says why.

Without the network, the libraries work on bytes you already hold: `verify_file`, `evaluate`
and `build_request` in Python; `verifyFile`, `evaluate` and `buildRequest` in JavaScript.

## Next

* [`SPEC.md`](SPEC.md): the standard itself.
* [`docs/REASONS.md`](docs/REASONS.md): every reason code and what to do about it.
* [`vectors/`](vectors/): the conformance vectors, for writing your own implementation.
