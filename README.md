# pricebook.md

**A price list an AI agent can check.** A seller publishes a signed pricebook. A buyer states
an order. Anyone holding both computes the same quote, byte for byte, and can prove later
what the price was.

> Status: draft `pricebook.md/0.2`. Not yet stable. The format will change before 1.0.

**Documentation:** <https://www.pricebook.md/docs/>, with a
[playground](https://www.pricebook.md/playground/) that checks price lists and receipts
in your browser. The same pages are in [`docs/`](docs/).

## The problem

Software agents are starting to buy things from other software: API calls, compute, data,
work from other agents. Payment protocols for this exist and are improving quickly. What they
carry is an amount. None of them says where the amount came from.

So an agent is shown "pay 8.98" and has no way to check it against a published price. When
two billing systems compute the same order they often differ by a cent, because one rounded
per tier and the other rounded the total, or one used a float. When there is a dispute, there
is nothing to recompute.

pricebook.md is the missing piece between "here is a price list" and "here is a payment
request": a price list that is signed, exact, and evaluated the same way everywhere.

## How it works

```
seller                                             buyer / relying party
------                                             ---------------------
/.well-known/pricebook.json       ── fetch ──▶     verify   (signature, origin, digest)
/.well-known/pricebook-keys.json                       │
/PRICEBOOK.md  (readable, pins the JSON by hash)       ▼
                                   request  ──▶    evaluate (pure, integer-only)
                                                       │
                                                       ▼
                                                   receipt  (recomputable by anyone)
```

1. **Verify.** The pricebook is canonical JSON signed with Ed25519. The key set is served by
   the seller's origin. A file that is unsigned, altered, signed by someone else, or not the
   one `PRICEBOOK.md` pins is refused.
2. **Evaluate.** `evaluate(pricebook, request)` is a pure function over integers. No floats,
   no clock, no network. Rounding is half up, at two defined points.
3. **Receipt.** The result lists every line, band and discount, and names the pricebook and
   the request by hash. Run the function again and you get the same bytes, so a receipt is
   checked by recomputing it. Two inputs are the buyer's word and are checked separately:
   the evidence behind a claimed discount, and, for prices by band, how much the buyer had
   already used, which the seller's own count settles (spec section 9.6).

## What is in this repository

| Path | What |
|---|---|
| [`QUICKSTART.md`](QUICKSTART.md) | Publish, buy and check a receipt in ten minutes |
| [`docs/`](docs/) | The documentation: guides, reference and concepts. Every example in it runs in CI, apart from install and deploy commands |
| [`SPEC.md`](SPEC.md) | The specification |
| [`vectors/`](vectors/) | 369 conformance vectors; 244 of them are things that must be refused |
| [`conformance/`](conformance/) | Runs the vectors against your own implementation, in any language, through a small adapter |
| [`python/`](python/) | Reference implementation and the `pricebook` command line tool |
| [`js/`](js/) | A second implementation for Node.js that shares no code with the first |
| [`go/`](go/) | A third, independent implementation, written from `SPEC.md` |
| [`examples/acme/`](examples/acme/) | A complete worked example with a real signature |
| [`examples/sample-seller/`](examples/sample-seller/) | The live sample seller at `https://www.pricebook.md` |
| [`examples/seller-server/`](examples/seller-server/) | A minimal seller server serving static files, accepting receipts, and reporting prior usage |
| [`docs/REASONS.md`](docs/REASONS.md) | Every reason code, what it means and what to do |
| [`CHANGELOG.md`](CHANGELOG.md) | What changed in each version |
| [`schemas/`](schemas/) | JSON Schemas (informative) |
| [`tools/`](tools/) | The vector builder, the cross-implementation fuzzer and the command line reference generator |

All three implementations pass every vector and produce byte-identical receipts. CI also
feeds them random pricebooks, requests and damaged files and fails on any difference in a
receipt or a verdict. (A damaged file with several faults may be refused for a different one
of them.)

The Go implementation, written independently from `SPEC.md` and the conformance vectors, is the
check on the specification itself: where the text could be read two ways, the implementations
would disagree, and the vectors or the fuzzer would show it.

## Try it

[`QUICKSTART.md`](QUICKSTART.md) takes about ten minutes: publish a price list, buy against
it, keep a receipt and check it. CI runs every command in it, so it does not go stale.

The short version, from a checkout of this repository (Python 3.11+):

```sh
pip install ./python

# Sell: write prices the way you say them, then sign and build the files to publish.
pricebook init --seller https://you.example --name "You"
pricebook build                          # writes site/ ; upload it to https://you.example

# Buy: fetch, verify and price an order in one step.
pricebook quote https://you.example api.call=2500 --from-dir site --explain
```

`pricebook.toml` takes prices such as `"0.005"` and compiles them exactly to the standard's
integer form; there is no floating point anywhere. `pricebook lint` checks any file and says
what to change, and `pricebook explain <reason>` explains any refusal
([`docs/REASONS.md`](docs/REASONS.md) lists them all).

Check that the worked example is really Acme's, price an order against it, and check a receipt
someone hands you:

```sh
pricebook quote examples/acme/pricebook.json examples/acme/request.json \
    --keys examples/acme/pricebook-keys.json \
    --pin examples/acme/PRICEBOOK.md \
    --origin https://acme.example --pretty

pricebook check examples/acme/pricebook.json examples/acme/request.json examples/acme/receipt.json \
    --keys examples/acme/pricebook-keys.json --pin examples/acme/PRICEBOOK.md \
    --origin https://acme.example \
    --now 2027-01-05T18:20:00Z
```

The check ends `incomplete`, with exit status 3: the receipt recomputes and is live, but the
example claims a discount and prices a graduated item by usage over a billing period, so the
evidence for the claim and the buyer's prior usage are listed under `outstanding` for you to
check (SPEC.md 9.3, 9.6).

In code, one call fetches the seller's key set and signed file from its origin, verifies them,
and prices the order:

```python
from pricebook.fetch import fetch_quote

quote = fetch_quote("https://www.pricebook.md", {"api.call": 2500})
if not quote.ok:
    raise SystemExit(quote.reason)
print(quote.total_text, quote.receipt_digest)
```

```js
import { fetchQuote } from 'pricebook-md';

const quote = await fetchQuote('https://www.pricebook.md', { 'api.call': 2500 });
if (!quote.ok) throw new Error(quote.reason);
console.log(quote.total, quote.receiptDigest);
```

That is the only part of either library that touches the network, and redirects are not
followed. Everything else (`verify_file`, `evaluate`, `build_request`, and their JavaScript
twins) works on bytes you already hold.

## What a price looks like

Amounts are whole numbers of the asset's smallest unit, written as strings of digits. A rate
is an amount per some number of units, so a price below one cent needs no decimal point:

```json
{"id": "sandbox.second", "model": "per_unit", "per": "100000", "amount": "25"}
```

That is 25 cents per 100,000 seconds. There are four pricing models: `fixed`, `per_unit`,
`graduated` (each unit priced by its band) and `volume` (the band reached prices every unit).
The set is closed. An item with a model the evaluator does not know is refused, not guessed
at.

## Things it refuses

Each of these is a conformance vector. Most came from real pricing bugs.

* A price of `0` is a price. A free item is quoted at 0, not treated as "no price set".
* A fixed fee with quantity 2 is refused. It is not multiplied and not charged once.
* A request in USDC against a pricebook in USD is refused. A number is never reused across
  assets.
* A quantity past the end of the last band is refused, not priced at a guessed rate.
* `1.0`, `1e3` and `0.005` are refused anywhere in a file. So is a repeated key.
* A pretty-printed pricebook is refused. There is one valid sequence of bytes.
* A pricebook signed by keys from a different origin than it claims is refused.
* An older pricebook offered after a newer one was accepted is refused.
* A seller key of small order is refused. For such a key one fixed signature verifies every
  pricebook, and most signature libraries accept it.
* A "not to exceed" quote on volume-priced items is refused, because more units can cost
  less and a quantity ceiling is then not a price ceiling.

## What it does not do

It does not move money, count usage, compute tax or take a platform fee, and it is not tied
to any payment protocol. A payment protocol can carry a receipt digest; that binding is not
defined here yet. Section 13 of the spec has the full list.

## Tests

```sh
pip install -e "python[test]"
python -m pytest python/tests -q          # including QUICKSTART.md and every page in docs/, run as written
(cd js && npm test)                       # the same vectors, in Node.js 20+
(cd go && go test ./... && go run ./cmd/vectors)   # and in Go 1.24+
python tools/fuzz_diff.py --cases 50000   # all three against each other on random inputs
python tools/build_vectors.py             # rebuild the vectors; the output must not change
```

## Implementing it yourself

Read `SPEC.md`, then write a small adapter for your implementation and run the vectors
through it:

```sh
python3 conformance/run.py -- ./your-adapter
```

The adapter reads one JSON request per line and writes one reply per line;
[`conformance/README.md`](conformance/README.md) defines the seven requests, and three
working adapters (Python, Node.js, Go) are there to copy. The runner reports each suite,
each failure with what was expected, and which of the two roles of section 11 that the vectors
test you meet.
`vectors/README.md` describes the files themselves. If your implementation and a vector
disagree and you think the vector is wrong, open an issue: that is the most useful report
this project can get.

## Versioning

The version is the `spec` string. An implementation refuses any version it does not
implement, so a new version cannot be half-understood. Drafts before 1.0 may break
compatibility; each will get a new version string and its own vectors.

## Contributing

Issues and pull requests are welcome. [`CONTRIBUTING.md`](CONTRIBUTING.md) says what helps most,
and [`SECURITY.md`](SECURITY.md) how to report a vulnerability privately.

## License

MIT license. Copyright (c) 2026 StellarMinds.ai. See [`LICENSE`](LICENSE).
