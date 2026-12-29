# Libraries

There are three implementations of pricebook.md, in Python, JavaScript and Go. They share no
code and agree byte for byte on all 369 conformance vectors. Pick the one that fits your
program; [Implementations and conformance](implementations.md) says how they are tested.

| | Python | JavaScript | Go |
|---|---|---|---|
| Needs | Python 3.11+, `cryptography` | Node.js 20+, nothing else (`.d.ts` included) | Go 1.24+, standard library |
| Source | [`python/`](../python/) | [`js/`](../js/) | [`go/`](../go/) |
| Fetches from a seller | yes | yes | no: works on bytes you hold |
| Signs price lists | yes, and the `pricebook` command | yes | yes |
| Checks & accepts receipts | yes (`check_receipt`, `SellerAcceptor`, WSGI) | yes (`checkReceipt`, `SellerAcceptor`, Web/Node HTTP) | yes (`CheckReceipt`, `Acceptor`, `net/http`) |

## Install

```console
pip install "git+https://github.com/Sharathvc23/pricebook.md#subdirectory=python"
go get github.com/Sharathvc23/pricebook.md/go
```

For JavaScript, use a checkout until the package is on npm:
`git clone https://github.com/Sharathvc23/pricebook.md && npm install ./pricebook.md/js`.

## Fetch, verify and price in one call

`fetch_quote` and `fetchQuote` fetch the seller's key set, signed file and `PRICEBOOK.md`,
verify them, and price the order. [Get a quote your agent can prove](buy.md) shows both. They
are the only functions that touch the network, and they never follow a redirect. They connect
to whatever origin they are given, private addresses included:
[restrict it](security.md#what-your-program-must-do) if strangers can choose it.

| Python | JavaScript | Returns |
|---|---|---|
| `fetch_pricebook(origin, *, book=, known=None)` | `fetchPricebook(origin, { book, known, timeout })` | the verified price list, its digest and key id, and `known` to pass next time |
| `fetch_quote(origin, lines, mode=, claims=, prior=, book=, known=)` | `fetchQuote(origin, lines, { mode, claims, prior, book, known, timeout })` | `ok`, the `request`, the `receipt`, its digest, and what was fetched |

Each file must arrive whole within 10 seconds, or the call raises `FetchError`. To change that,
pass `transport=https_transport(timeout=30)` in Python (from `pricebook.fetch`, in seconds) or
`{ timeout: 30_000 }` in JavaScript (in milliseconds).

A price list that is refused or cannot be fetched raises `PricebookError` or `FetchError`. An
order that names an item or discount the price list does not have, or a quantity that is not a
whole number, raises `ToolError` before anything is priced. An order the price list refuses to
price, for example because it has expired, is not an error: `ok` is false and the receipt says
why.

## Work on bytes you hold

Everything else works offline, on files you already have. This recomputes a saved quote by
hand, which is what `pricebook check` does. First save one:

```sh
pricebook quote https://www.pricebook.md api.call=2500 --save order
```

Then, in the folder that holds `order/`:

```python
from pathlib import Path

from pricebook import canonicalize, evaluate, parse_pin, strict_parse, verify_file

folder = Path("order")
pin = parse_pin((folder / "PRICEBOOK.md").read_bytes())["digest"]
result = verify_file(
    (folder / "pricebook.json").read_bytes(),
    (folder / "pricebook-keys.json").read_bytes(),
    pin,
    "https://www.pricebook.md",
)
if result["result"] != "verified":
    raise SystemExit(result["reason"])
receipt = evaluate(result["pricebook"], strict_parse((folder / "request.json").read_bytes()))
if canonicalize(receipt) != (folder / "receipt.json").read_bytes().rstrip(b"\r\n"):
    raise SystemExit("the receipt does not recompute")
print("recomputes, total", receipt["total"])   # recomputes, total 1250
```

```js
import { readFile } from 'node:fs/promises';
import { canonicalize, evaluate, parsePin, strictParse, verifyFile } from 'pricebook-md';

const read = (name) => readFile(`order/${name}`);
const pin = parsePin(await read('PRICEBOOK.md')).digest;
const result = verifyFile(await read('pricebook.json'), await read('pricebook-keys.json'), pin, 'https://www.pricebook.md');
if (result.result !== 'verified') throw new Error(result.reason);
const receipt = evaluate(result.pricebook, strictParse(await read('request.json')));
const saved = (await read('receipt.json')).toString('utf8').replace(/[\r\n]+$/, '');
if (Buffer.from(canonicalize(receipt)).toString('utf8') !== saved) throw new Error('the receipt does not recompute');
console.log('recomputes, total', receipt.total);   // recomputes, total 1250
```

```go
package main

import (
	"bytes"
	"fmt"
	"os"

	pricebook "github.com/Sharathvc23/pricebook.md/go"
)

func main() {
	read := func(name string) []byte {
		data, err := os.ReadFile("order/" + name)
		if err != nil {
			panic(err)
		}
		return data
	}
	file, keys := read("pricebook.json"), read("pricebook-keys.json")

	pin, refusal := pricebook.ParsePin(read("PRICEBOOK.md"))
	if refusal != nil {
		panic(refusal)
	}
	origin := "https://www.pricebook.md"
	book := pricebook.DefaultBook
	if _, refusal := pricebook.Verify(file, keys, &origin, &book, &pin.Digest); refusal != nil {
		fmt.Println("refused:", refusal.Reason)
		os.Exit(1)
	}
	document, _ := pricebook.Parse(file)
	request, refusal := pricebook.Parse(read("request.json"))
	if refusal != nil {
		panic(refusal)
	}
	receipt, refusal := pricebook.Evaluate(document.Get("pricebook"), request)
	if refusal != nil {
		panic(refusal)
	}
	if !bytes.Equal(pricebook.Canonical(receipt), bytes.TrimRight(read("receipt.json"), "\r\n")) {
		fmt.Println("the receipt does not recompute")
		os.Exit(1)
	}
	fmt.Println("recomputes, total", receipt.Get("total").S) // recomputes, total 1250
}
```

## The functions

Python names are shown; JavaScript uses the same names in camelCase (`verifyFile`,
`buildRequest`, `checkReceipt`, `signPricebook`). Go has `ParsePin`, `Verify`, `Parse`,
`BuildRequest`, `Evaluate`, `CheckPriorUsage`, `CheckReceipt`, `SignPricebook`, `Canonical`,
`Digest`, `Succeed`, `Archive`, `Acceptor`, and `SellerMux`; `go doc github.com/Sharathvc23/pricebook.md/go` lists them all.

| Function | What it does | Spec |
|---|---|---|
| `strict_parse(bytes)` | Read JSON under the strict profile: no floats, no repeated keys, size and depth limits | [3.1](../SPEC.md#31-the-strict-profile) |
| `canonicalize(value)`, `digest(value)` | The canonical bytes of a value, and its `sha256:` digest | [3.2](../SPEC.md#32-canonical-form) |
| `parse_pin(bytes)` | The URL and digest a `PRICEBOOK.md` pins | [2.1](../SPEC.md#21-pricebookmd) |
| `verify_file(file, keys, pin, origin, book)` | Verify a signed price list; returns the body or a reason | [6](../SPEC.md#6-verification) |
| `build_request(pricebook, lines, ...)` | A quote request, with the time and a random nonce | [7](../SPEC.md#7-the-quote-request) |
| `evaluate(pricebook, request)` | Price a request: pure, integer-only, no clock, no network | [8](../SPEC.md#8-evaluation) |
| `check_receipt(file, keys, request, receipt, ...)` | Run all six relying-party steps against a receipt or `sha256:` digest | [9.3](../SPEC.md#93-relying-on-a-receipt) |
| `check_prior_usage(...)` | The seller's check of a graduated line's prior usage | [9.6](../SPEC.md#96-prior-usage-usage-profile) |
| `PricebookArchive`, `SellerAcceptor` | Seller backend acceptance: archive lookup, live `min_serial`, replay protection and serialized per-buyer usage | [9.6](../SPEC.md#96-prior-usage-usage-profile), [11](../SPEC.md#11-conformance) |
| `check_succession(known, pricebook)` | Refuse an older price list than one already accepted | [10](../SPEC.md#10-replacing-a-pricebook) |
| `sign_pricebook(body, seed, ...)` | Sign a price list body with one to eight Ed25519 keys (Python, JS, Go) | [5.2](../SPEC.md#52-what-is-signed) |

A function that refuses raises `PricebookError` (in Go, returns a `*Refusal`) whose `reason`
is one of the [reason codes](REASONS.md). Two return their refusal instead: `verify_file`
returns `{"result": "failed", "reason": ...}`, and `evaluate` returns a rejected receipt.

## Next

- [Accept receipts in your backend](accept.md)
- [Command line](cli.md)
- [Implementations and conformance](implementations.md)
