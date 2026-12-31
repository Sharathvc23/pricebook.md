# pricebook.md documentation

Read these pages online at <https://www.pricebook.md/docs/>, where the playground also lets you
get a quote and check receipts in your browser. This file is the table of contents: the website builds its
navigation from it, and a test checks that every page in this folder is listed here.

Every command on these pages, apart from install and deploy commands, is run by CI, and the
output shown is compared with what the command prints. Quotes from the sample seller
`https://www.pricebook.md` are answered offline from its files in
[`examples/sample-seller/site`](../examples/sample-seller/site), the same bytes the website
serves. A page that stops working fails the build.

## Get started

- [Publish a signed price list](sell.md): write prices as text, sign them, and publish three files.
- [Get a quote your agent can prove](buy.md): price an order from just the seller's address, in the shell, Python or JavaScript.
- [Check a receipt someone hands you](check.md): recompute a quote and see whether it holds, now or in an audit.

## Guides

- [Host the files](hosting.md): serve the three files from any static host, with the headers browsers need.
- [Accept receipts in your backend](accept.md): verify incoming quotes, stop replays, check entitlements and track prior usage in Python, JavaScript or Go.
- [Change prices safely](change-prices.md): serials, validity windows, and refusing an old price list.
- [Rotate your signing key](rotate-keys.md): add a new key, keep the old one long enough, remove it when a key leaks.
- [Prices by band and prior usage](tiered-pricing.md): graduated and volume prices, and the usage profile, under which a buyer states its usage so far.
- [Discounts that need evidence](discounts.md): offer an entitlement, claim it, and check the claim.
- [Give your agent a quote tool](agent-tool.md): let a model ask for prices without trusting a number it wrote itself.
- [Check receipts in CI](ci.md): fail a build when a saved receipt no longer recomputes.

## Reference

- [Command line](cli.md): every `pricebook` command and option.
- [Libraries](libraries.md): the Python, JavaScript and Go APIs.
- [The five files](formats.md): what each file holds, its size limit and its schema.
- [Reason codes](REASONS.md): every refusal, what it means and what to do.
- [Implementations and conformance](implementations.md): the three implementations, the test vectors, and how to write your own.
- [Specification](../SPEC.md): pricebook.md/0.2, the standard itself.

## Concepts

- [Why signed prices](why.md): the gap between a price list and a payment request.
- [What a receipt proves](receipts.md): what recomputing a receipt shows, and what it cannot.
- [Security model](security.md): what you trust, what is checked, and the known limits.
- [Related work](related-work.md): payment protocols and price list formats, and how pricebook.md fits beside them.
- [Questions](faq.md): short answers to common questions.
