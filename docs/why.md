# Why signed prices

Software agents are starting to buy from other software: API calls, compute, data, work from
other agents. Payment protocols for this exist and are improving quickly. What they carry is an
amount. None of them says where the amount came from.

## The gap

An agent is shown "pay 8.98" and has no way to check it against a published price. A price on a
web page is prose: a model that reads it has read a claim, and the page can change between the
reading and the paying. When two billing systems compute the same order they often differ by a
cent, because one rounded per band and the other rounded the total, or one used floating point.
When there is a dispute, there is nothing to recompute.

pricebook.md is the piece between "here is a price list" and "here is a payment request": a
price list that is signed, exact, and evaluated the same way everywhere.

## Three properties

**Signed.** The price list is signed with the seller's key, and the key set is served by the
seller's own website. An agent can tell the seller's prices from anyone else's, and, if it
remembers the last serial it accepted, an old price list from a newer one.

**Exact.** Every amount is a whole number of the currency's smallest unit, written as a string
of digits. There is no floating point anywhere, and rounding happens at two named points, half
up. Half a cent a call is 5 cents per 10 calls.

**Recomputable.** Pricing an order is a pure function of the price list and the request. The
result, the receipt, lists every line, band and discount and names its inputs by fingerprint.
Anyone holding the inputs gets the same bytes, so a receipt needs no signature of its own: you
check it by computing it again.

## What it deliberately leaves out

It does not move money, count usage, compute tax or take a platform fee, and it is not tied to
a payment protocol, a currency or a ledger. A payment protocol can carry a receipt's
fingerprint; that binding is not defined yet. Section [13](../SPEC.md#13-not-in-this-version)
of the specification lists everything left out of this version, so that what is in it could be
made exact.

## Next

- [What a receipt proves](receipts.md)
- [Get a quote your agent can prove](buy.md)
- [Related work](related-work.md)
