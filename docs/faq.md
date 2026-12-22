# Questions

## Is this a payment protocol?

No. It says what an order costs and lets anyone check that. Moving the money is the payment
protocol's job, and a payment can carry the receipt's fingerprint so the two can be matched.

## Do I need to run a server?

No. A seller publishes three static files. Pricing happens on the buyer's side, with any
implementation, and needs nothing from the seller beyond those files. This version defines no
quote endpoint.

## How does an agent find a seller's prices?

From the seller's address alone: the files are at fixed paths under `/.well-known/` and
`/PRICEBOOK.md`. See [The five files](formats.md).

## Why not read the price from the Markdown?

Because it is not signed. `PRICEBOOK.md` is a summary for people, and its pin says which signed
file it describes. A model that reads a price from prose has read a claim. The tools never
price from the Markdown.

## Why are amounts strings of digits?

So that no number is ever floating point. `0.1 + 0.2` is not `0.3` in floating point, and two
billing systems that disagree by a cent cannot settle a dispute. Every amount is a whole number
of the smallest unit, and every implementation computes with integers.

## Can I price in a stablecoin, or in yen?

Yes. The asset is any code from 2 to 12 capital letters or digits, with up to 30 decimal places:
`USD` with scale 2, `JPY` with scale 0, `USDC` with scale 6. A price list has one asset; a seller
pricing in two publishes two price lists, from two origins.

## What about tax, trials, seats or refunds?

Not in this version. Section [13](../SPEC.md#13-not-in-this-version) lists everything left
out, so that what is in could be made exact.

## Is the format stable?

Not yet. This is draft `pricebook.md/0.2`. Drafts before 1.0 may change, and each will get a
new version string and its own vectors. An implementation refuses any version it does not
know, so a new version is never half understood.

## Can I use it commercially?

Yes. The specification, the implementations and the vectors are under the MIT license.

## Where do I report a problem?

Open an issue on [GitHub](https://github.com/Sharathvc23/pricebook.md/issues). For a security
problem, follow [`SECURITY.md`](../SECURITY.md) instead.
