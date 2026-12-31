# Check a receipt someone hands you

A receipt has no signature of its own. You check it by computing it again: if the price list
is the seller's and the request produces the same receipt, the receipt is right.
This works with any implementation, today or years later.

**At the end you will have** checked a receipt, seen what a forged one and a stale one look
like, and know which exit status to act on.

## The five files

A receipt is checked with the four files it was computed from, and it is one of the five:

| File | Who wrote it |
|---|---|
| `pricebook.json` | The seller: the signed price list |
| `pricebook-keys.json` | The seller: its public key set, as its website serves it |
| `PRICEBOOK.md` | The seller: a summary that pins the price list by fingerprint |
| `request.json` | The buyer: the order, with a time and a random nonce |
| `receipt.json` | Anyone: the result of pricing the request |

`pricebook quote --save` writes them into a folder: all five when the seller publishes a
`PRICEBOOK.md`, the other four when it does not. So does the
[playground](https://www.pricebook.md/playground/).

## 1. Check a folder

Get a quote from the sample seller and keep it:

```sh
pricebook quote https://www.pricebook.md api.call=2500 --save order
pricebook check order --origin https://www.pricebook.md
```

```output
holds: 12.50 USD, final
```

`check` takes these steps, which are steps 1 to 4 of section 9.3 of the
[specification](../SPEC.md#93-relying-on-a-receipt):

1. The price list is the one `PRICEBOOK.md` pins, it names the seller given with `--origin`,
   and its signature verifies against the key set in the folder.
2. The request is valid.
3. Pricing the request gives the receipt: the same bytes, or the same JSON written another way.
4. The quote is live now: the time is before the receipt's `expires_at`, and no more than 60
   seconds before its `evaluated_at`, to allow for clocks that differ.

The key set and `PRICEBOOK.md` in the folder came with the folder. For a folder you saved
yourself, that is enough. `--origin` only checks that the price list names that address; it
does not fetch anything. So for a folder someone hands you, check it against the seller's own
key set and pin, which a quote of your own fetches:

```sh
pricebook quote https://www.pricebook.md api.call=1 --save seller
pricebook check order --origin https://www.pricebook.md --keys seller/pricebook-keys.json --pin seller/PRICEBOOK.md
```

```output
holds: 12.50 USD, final
```

The seller's `PRICEBOOK.md` pins its current price list, so for a receipt made from an older one
give only `--keys`. A seller keeps a key in its key set until every price list it signed has
expired ([Rotate your signing key](rotate-keys.md)); after that, use the key set you kept.

## 2. What a forged receipt looks like

Change the total in the receipt and check again:

```sh
cp -r order forged
sed -i.bak 's/"total":"1250"/"total":"1150"/' forged/receipt.json
```

```console
$ pricebook check forged --origin https://www.pricebook.md
{"asset":{"code":"USD","scale":2},...,"failed_step":3,...,"problem":"the receipt is not what this pricebook and request produce",...,"result":"failed",...}
```

Change one digit of the fingerprint in `PRICEBOOK.md` instead, and the price list is refused
before anything is priced:

```sh
cp -r order repinned
sed -i.bak 's/sha256:./sha256:0/' repinned/PRICEBOOK.md
```

```console
$ pricebook check repinned --origin https://www.pricebook.md
{"reason":"digest_mismatch","result":"failed"}
refused: digest_mismatch
  The pricebook is not the one that PRICEBOOK.md pins.
```

## 3. Expired quotes, and audits

A quote is live for the time the seller's price list says, 15 minutes for the sample seller.
After that, `check` fails at step 4. An audit asks a different question: was this the right
price when it was quoted? `--historical` answers only that, and gives the same answer forever.

```console
$ pricebook check order --origin https://www.pricebook.md --now 2030-01-01T00:00:00Z
{...,"failed_step":4,...,"problem":"the quote is not live at the time checked: it has expired, or it is dated in the future",...}
```

```sh
pricebook check order --origin https://www.pricebook.md --historical
```

```output
holds: 12.50 USD, final
```

For an audit, keep the key set you checked with: the seller may rotate its key later. The
saved folder already holds it.

## 4. Act on the result

| `result` | Exit status | Meaning |
|---|---|---|
| `holds` | 0 | Every check passed. `origin_checked` and `pin_checked` say whether an origin and a pin were among them |
| `incomplete` | 3 | Every check that could be made passed, and something is listed under `outstanding` for you to check |
| `failed` | 1 | A check failed. A price list refused at step 1 gives a `reason` code; a failure at step 3 or 4, or at step 6 with `--prior`, gives `failed_step` and `problem` |

`incomplete` happens when the request claims a discount, whose evidence you check yourself
([Discounts that need evidence](discounts.md)), or prices an item by band, whose prior usage
the seller's records settle ([Prices by band and prior usage](tiered-pricing.md)). A request
that is not valid (step 2) is refused with `request_invalid`, exit status 1, and no result is
printed. Exit status 2 means the command itself could not run, for example a missing file.

## Next

- [Accept receipts in your backend](accept.md)
- [What a receipt proves](receipts.md)
- [Check receipts in CI](ci.md)
- [Check a receipt in the playground](https://www.pricebook.md/playground/)
