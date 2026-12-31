# Discounts that need evidence

An entitlement is a discount for buyers who can prove something about themselves: that they
are a partner, a student, a member. The price list says what the discount is. The proof is
checked outside the price list, by whoever relies on the quote.

## Offer one

```toml
[[entitlement]]
id = "partner"
description = "Verified partners."
discount = "15%"
items = ["api.call", "tokens"]
proof = "vc"
```

`discount` is a percentage with up to two decimal places. `items` lists the items it applies
to. `proof` is a name for the kind of evidence you accept, for buyers to read; `vc` here means a
verifiable credential. The standard does not define proof kinds or check them.

When several of a buyer's claims cover one item, the largest discount applies. Discounts do not
stack.

## Claim one

A claim names the entitlement and the fingerprint of the evidence. This page uses a small file
as the evidence, and `sha256:` followed by the SHA-256 of its bytes as the fingerprint; the
seller says what evidence it accepts.

```sh
printf '{"partner":"example-co"}' > evidence.json
EVIDENCE="sha256:$(shasum -a 256 evidence.json | cut -d' ' -f1)"
pricebook quote https://www.pricebook.md api.call=2500 --claim "partner=$EVIDENCE" --explain
```

```output
  api.call  2,500 call at 0.005 USD/call  12.50
      partner: -15.00%                    -1.88
  Total                                   10.62 USD
```

Claim only what you can prove. Evaluation trusts every claim in the request, so a claim
without evidence gives a price the seller will not honor.

## Check one

Recomputing a receipt shows the discount was applied correctly. It cannot show the buyer is a
partner, so `check` lists the claim under `outstanding` and the result is `incomplete`, exit
status 3:

```sh
pricebook quote https://www.pricebook.md api.call=2500 --claim "partner=$EVIDENCE" --save claimed
```

```console
$ pricebook check claimed --origin https://www.pricebook.md
{...,"outstanding":[{"check":"entitlement_evidence","entitlement":"partner","proof_digest":"sha256:..."}],...,"result":"incomplete",...}
incomplete: 10.62 USD, final
```

The party relying on the quote then gets the evidence from the buyer, checks that its
fingerprint is the claim's `proof_digest`, and checks that it proves the entitlement. Section
8.4 of the [specification](../SPEC.md#84-discounts) has the rules.

## Next

- [Accept receipts in your backend](accept.md)
- [Prices by band and prior usage](tiered-pricing.md)
- [What a receipt proves](receipts.md)
