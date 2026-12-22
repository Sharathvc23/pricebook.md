# Related work

pricebook.md sits next to three kinds of work: payment protocols for agents, machine-readable
price lists, and signed commerce objects. It is designed to work alongside them, not to replace
them. These projects change quickly, so follow the links for their current state.

## The problem, and how pricebook.md answers it

| Problem | How pricebook.md answers it |
| --- | --- |
| A payment request carries an amount, not where the amount came from. | The amount is computed from a published price list, and the receipt names that list by its fingerprint. |
| A price on a web page is prose that a model reads and can misread, and the page can change. | Prices are signed JSON at a fixed address. `PRICEBOOK.md` is only a readable summary that pins the signed file. |
| Anyone can publish a price list and say it is a seller's. | The list is signed with a key the seller serves from its own website, and it names that website. |
| Two systems pricing the same order can differ by a cent. | Amounts are whole numbers of the smallest unit, evaluation is one integer procedure, and rounding is half up at two named points. |
| A total returned by a seller's server has to be trusted. | The receipt is a pure function of the price list and the request, so anyone can compute it again and compare. |
| An old price list can be replayed as if it were current. | Each list has a serial and a validity window, and names the list it replaces. |

## Payment protocols

These move money, or record that an agent may spend it. pricebook.md does neither; it says what
the amount should be. A receipt's fingerprint can travel with a payment as the reason for the
amount. That binding is not defined in this version.

| Project | What it does | How pricebook.md relates |
| --- | --- | --- |
| [x402](https://github.com/x402-foundation/x402) | Payments over HTTP 402. Amounts are digit strings in atomic units, as in pricebook.md. An extension adds signed offers and receipts for one payment. | x402 states the amount due for a request; pricebook.md publishes the list it is computed from. Complementary. |
| [AP2, Agent Payments Protocol](https://github.com/google-agentic-commerce/AP2) | Signed mandates that record what a user allowed an agent to buy. | Answers whether the agent may spend; pricebook.md answers what the price is. Complementary. |
| [Agentic Commerce Protocol](https://github.com/agentic-commerce-protocol/agentic-commerce-protocol) and [Universal Commerce Protocol](https://github.com/Universal-Commerce-Protocol/ucp) | Checkout between an agent and a merchant, with integer amounts in minor units. | The merchant's server computes the total. pricebook.md lets the agent compute it from a published list. |
| [Machine Payments Protocol](https://github.com/tempoxyz/mpp-specs) | An HTTP authentication scheme for payments, with discovery. | A payment rail, related to pricebook.md the way x402 is. |

## Price lists and pricing formats

| Project | What it does | How pricebook.md differs |
| --- | --- | --- |
| [The Value Project: pricing-models](https://github.com/the-value-project/pricing-models) | Deterministic price calculation with conformance vectors, and pricing pages that embed the model as JSON in Markdown front matter. | pricebook.md signs the list and binds it to the seller's website, uses integers only, and defines a receipt. Its Markdown only summarizes and pins the signed list; no price is read from it. Both publish conformance vectors. |
| [AGTP-Commerce](https://datatracker.ietf.org/doc/html/draft-hood-agtp-commerce-01) (IETF individual draft) | A signed pricing manifest within a larger agent transfer protocol. | pricebook.md is independent of transport and covers only the price list, its evaluation and the receipt, with conformance vectors for the evaluation. |
| [Lago agent storefront and `BILLING.md`](https://getlago.com/docs/guide/ai-agents/agent-storefront.md) | Plans described to agents in a Markdown file at a known path. | Prose for a model to read. pricebook.md prices only from the signed JSON. |
| [pricing.md](https://pricing.md/) | Pricing published as a Markdown file for language models. | No schema, evaluation rules or signature. |
| [UBL Catalogue Pricing Update](https://docs.oasis-open.org/ubl/os-UBL-2.4/mod/summary/reports/UBL-CataloguePricingUpdate-2.4.html) | XML price list exchange between businesses, with optional XML signatures. | Built for procurement between known partners. It does not define a calculation that gives identical results across implementations. |
| [API Commons Plans](https://github.com/api-commons/plans), Pricing2Yaml, OpenMeter and billing products' price objects | Formats for API plans and usage pricing, each evaluated by its own system. | pricebook.md defines the same four common models (flat, per unit, graduated and volume) with an evaluation exact enough that unrelated implementations agree to the last unit, and signs the list. |

## Standards it builds on

- **RFC 8785, JSON Canonicalization Scheme**, used on a restricted subset of JSON (integers
  only, ASCII keys) where its number and ordering rules have no hard cases.
- **RFC 8032, Ed25519** for signatures, and **RFC 7517, RFC 7638 and RFC 8037** for keys and
  key ids.
- **RFC 8615, well-known URIs** for the file addresses.
- **Signing with a context prefix**, as in TLS 1.3 and the SSH signature format.
- **A serial and a hash link to the predecessor**, a much simplified form of the pattern used
  by software update frameworks and transparency logs.

## Next

- [Why signed prices](why.md)
- [Specification](../SPEC.md)
