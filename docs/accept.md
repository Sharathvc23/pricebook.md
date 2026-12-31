# Accept receipts in your backend

A buyer that gets a quote only needs to send you its `request.json` and the receipt's
`sha256:...` fingerprint (or the full receipt). Your backend verifies that the receipt came
from one of your live pricebooks, has not expired, has not already been accepted, and—for
entitlements and the `usage` profile—matches your records.

**At the end you will have** a seller archive and receipt acceptor running in Python,
JavaScript or Go, stopping replayed digests and tracking per-buyer prior usage.

## Build a price list and a sample order

First publish a local price list and quote an order against it, so the code below has real
files to verify:

```sh
pricebook init --seller https://shop.example --name "Shop"
pricebook build
pricebook quote https://shop.example tokens=600000 --from-dir site --save order
```

## 1. Accept a receipt in code

`PricebookArchive` loads your current key set and signed pricebooks (default, named books, and
any older pricebooks still in their grace window). `SellerAcceptor` (Go: `Acceptor`) runs all
six steps of section [9.3](../SPEC.md#93-relying-on-a-receipt), refuses replayed receipt
digests (section [12](../SPEC.md#12-security-considerations)), serializes receipts from the
same buyer one at a time, and adds each accepted `final` receipt's `billable_quantity` to the
buyer's prior usage (section [9.6](../SPEC.md#96-prior-usage-usage-profile)).

### Python

```python
from pathlib import Path

from pricebook import PricebookArchive, SellerAcceptor, digest, strict_parse

archive = PricebookArchive.from_directory("https://shop.example", "site")
acceptor = SellerAcceptor(archive)

request_bytes = Path("order/request.json").read_bytes()
receipt_digest = digest(strict_parse(Path("order/receipt.json").read_bytes()))

first = acceptor.accept(request_bytes, receipt_digest, buyer_id="buyer-1")
assert first["accepted"] is True
print("accepted", first["total"], "usage:", acceptor.prior_usage("buyer-1"))

replay = acceptor.accept(request_bytes, receipt_digest, buyer_id="buyer-1")
assert replay["accepted"] is False and replay["reason"] == "already_accepted"
```

### JavaScript

```js
import { readFile } from 'node:fs/promises';
import { PricebookArchive, SellerAcceptor, digest, strictParse } from 'pricebook-md';

const archive = await PricebookArchive.fromDirectory('https://shop.example', 'site');
const acceptor = new SellerAcceptor(archive);

const requestBytes = await readFile('order/request.json');
const receiptDigest = digest(strictParse(await readFile('order/receipt.json')));

const first = await acceptor.accept(requestBytes, receiptDigest, { buyerId: 'buyer-1' });
if (!first.accepted) throw new Error(first.reason);
console.log('accepted', first.total, 'usage:', await acceptor.priorUsage('buyer-1'));

const replay = await acceptor.accept(requestBytes, receiptDigest, { buyerId: 'buyer-1' });
if (replay.accepted || replay.reason !== 'already_accepted') throw new Error('expected replay refusal');
```

### Go

```go
package main

import (
	"fmt"
	"os"
	"time"

	pricebook "github.com/Sharathvc23/pricebook.md/go"
)

func main() {
	archive, err := pricebook.LoadArchiveDir("https://shop.example", "site", "")
	if err != nil {
		panic(err)
	}
	acc := pricebook.NewAcceptor(archive, nil, pricebook.AcceptorOptions{})

	reqBytes, err := os.ReadFile("order/request.json")
	if err != nil {
		panic(err)
	}
	recBytes, err := os.ReadFile("order/receipt.json")
	if err != nil {
		panic(err)
	}
	recVal, ref := pricebook.ParseReceipt(recBytes)
	if ref != nil {
		panic(ref)
	}
	recDigest := pricebook.Digest(recVal)

	first, err := acc.AcceptDigest(reqBytes, recDigest, pricebook.AcceptOptions{BuyerID: "buyer-1"})
	if err != nil || !first.Accepted {
		panic(fmt.Sprintf("accept failed: %+v err=%v", first, err))
	}
	usage, _ := acc.PriorUsage("buyer-1", "", nil, time.Now().UTC())
	fmt.Println("accepted", first.Total, "usage:", usage)

	replay, err := acc.AcceptDigest(reqBytes, recDigest, pricebook.AcceptOptions{BuyerID: "buyer-1"})
	if err != nil || replay.Accepted || replay.Reason != "already_accepted" {
		panic("expected replay refusal")
	}
}
```

## 2. What `accept` enforces

- **Live key set and `min_serial`.** Call `archive.set_keys(...)` (JS: `archive.setKeys`, Go:
  `archive.SetKeys`) when you rotate keys or withdraw a pricebook with `min_serial`. Every
  subsequent `accept` checks against the current key set, so a withdrawn serial is refused
  immediately with `serial_revoked`.
- **Replay protection.** Every accepted `receipt_digest` is recorded in the store. Replaying
  the same receipt returns `already_accepted` instead of charging or counting usage twice.
- **Entitlements.** If a request claims an entitlement, pass `verify_entitlement` (JS:
  `verifyEntitlement`, Go: `VerifyEntitlement`) to check the buyer's evidence against
  `proof_digest`. Without one, `accept` refuses claimed discounts (`entitlement_unverified`).
- **Usage profile.** For pricebooks with `profiles: ["usage"]`, `accept` serializes receipts
  per buyer, checks graduated lines against the buyer's recorded usage, and adds
  `billable_quantity` on accepted `final` receipts across all books of the origin. `cap`
  receipts add nothing.
- **Persistent storage.** The default `MemoryReceiptStore` (Go: `MemoryStore`) is for tests
  and single-process servers. In production, implement the 4-method `ReceiptStore` / `Store`
  contract against your database (with a per-buyer row lock or transaction).

## 3. Serve HTTP endpoints

Each language ships zero-dependency HTTP helpers that serve `site/` as exact raw bytes (with
`Access-Control-Allow-Origin: *` and `Cache-Control: no-transform`) alongside `POST /orders`
and `GET /usage`:

| Language | Helper |
|---|---|
| Python | `pricebook.http.make_wsgi_app(site_dir, acceptor, buyer_from_environ=...)` |
| JavaScript | `createSellerHandler(siteDir, acceptor, { getBuyerId })` + `createNodeHandler(...)` |
| Go | `pricebook.SellerMux(siteDir, acceptor, pricebook.HTTPHandlerOptions{BuyerFromRequest: ...})` |

Buyer identity fails closed by default: pass `buyer_from_environ` (JS: `getBuyerId`, Go:
`BuyerFromRequest`) so `buyer_id` comes from your authentication layer. Untrusted `buyer_id`
values in request bodies or query strings are ignored unless you explicitly opt in for local
testing. Static pricebook files always send `Access-Control-Allow-Origin: *`, while `/orders`
and `/usage` omit CORS headers unless you configure `cors_origin` (`corsOrigin` / `CORSOrigin`).
See the runnable example in [`examples/seller-server/`](../examples/seller-server/README.md).

## Next

- [Libraries](libraries.md)
- [Host the files](hosting.md)
- [Discounts that need evidence](discounts.md)
- [Prices by band and prior usage](tiered-pricing.md)
