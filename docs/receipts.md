# What a receipt proves

A receipt is checked by computing it again. If it recomputes, that is a fact about two files and
will stay true. Several other questions need more than the files, and it matters which is which.

## What recomputing shows

When `pricebook check` reports that a receipt recomputes, with the seller's origin, key set
and `PRICEBOOK.md` given, it has shown:

- **The price list is the seller's.** Its signature verifies against that key set, it names that
  origin, and it is the one that `PRICEBOOK.md` pins. This ties it to the seller when the key set
  and `PRICEBOOK.md` are the ones the seller serves, not only the ones that came with the receipt
  ([Check a receipt someone hands you](check.md#1-check-a-folder)).
- **The price is the published price.** Pricing the request against that price list gives the
  receipt, with every line, band and discount.
- **The request is the one priced.** The receipt names the request by fingerprint, and the
  request's random nonce means it was made for this order.

None of that depends on who did the computing, or when. A receipt that recomputes today
recomputes in ten years, with any conforming implementation.

## What it does not show, and who checks it

| Question | Why recomputing cannot answer it | Who checks it |
|---|---|---|
| Is the quote still good? | It depends on the time. A quote lasts as long as the price list says | Whoever relies on it, with their own clock; `check` does this unless `--historical` |
| Does the buyer hold the claimed discount? | The evidence is outside the files | Whoever relies on it, from the buyer's evidence; listed under `outstanding` |
| Was the buyer's usage so far stated correctly? | Only the seller counts usage | The seller, when it accepts the receipt; listed under `outstanding` |
| Did anyone agree to it, or pay it? | A receipt is a price, not a contract or a payment | The payment protocol, which can carry the receipt's fingerprint |
| Has it been paid once already? | Receipts are not secret and can be shown twice | Whoever settles: refuse the same receipt fingerprint twice |

These are steps 4 to 6 of section [9.3](../SPEC.md#93-relying-on-a-receipt) of the
specification, and section [12](../SPEC.md#12-security-considerations) explains the rest.

## Keeping a receipt for later

To check a receipt after its quote has expired, for an audit or a dispute, keep the five files
together: the signed price list, the key set you checked it with, `PRICEBOOK.md`, the request
and the receipt. `pricebook quote --save` writes that folder, with `PRICEBOOK.md` when the
seller publishes one. The seller may rotate its
key later, and the kept key set is what lets the check be repeated. Keep the evidence for any
discount claim beside it.

## Next

- [Check a receipt someone hands you](check.md)
- [Security model](security.md)
