# Prices by band and prior usage

Two pricing models use bands: ranges of quantity with a rate each. They differ in which rate a
unit gets, and one of them can depend on how much the buyer has already used.

| Model | Each unit is priced at | Depends on usage so far |
|---|---|---|
| `graduated` | the rate of the band that unit falls in | only with `usage = true` |
| `volume` | the rate of the band the whole quantity reaches | no |

## Graduated: each unit by its band

The sample seller prices tokens in three bands, per 1,000 tokens:

```toml
[[item]]
id = "tokens"
unit = "token"
per = 1000
graduated = [
  { up_to = 1000000, price = "0.50" },
  { up_to = 10000000, price = "0.35" },
  { price = "0.20" },      # no up_to: everything above
]
```

The sample seller also sets `usage = true`, which puts the `usage` profile in its price list.
With it, the first million tokens of a billing period cost 0.50 per thousand, the next nine
million 0.35, and the rest 0.20. So the price of an order depends on how many tokens the buyer
has used this period already: its **prior usage**.

Leave `usage` out and the bands count from zero in every order: the first million tokens of
each order cost 0.50 per thousand. That is simpler, since neither side has to agree on a count,
and a request that states prior usage is refused with `prior_quantity_not_applicable`. Choose
it unless you bill by the period.

```sh
pricebook quote https://www.pricebook.md tokens=1500000 --prior tokens=800000 --explain
```

```output
  tokens  1,500,000 token, after 800,000 already used, graduated
      band 1: 200,000 at 0.0005 USD/token   100.00
      band 2: 1,300,000 at 0.00035 USD/token   455.00
      line, rounded to the smallest unit   555.00
  Total   555.00 USD
```

Leaving out `--prior` states 0, and the quote says so.

## Prior usage is the seller's number

The buyer states its prior usage, but the seller's record decides it. Prior usage is the
billable units of the `final` receipts the seller has already accepted from that buyer in the
period. A quote holds only if the seller's count gives the same price. Ask the seller for its
count before you quote.

So `check` lists a graduated line under `outstanding` until the seller's figure is given. The
seller checks a receipt before accepting it by giving its own count with `--prior`:

```sh
pricebook quote https://www.pricebook.md tokens=1500000 --prior tokens=800000 --save usage
pricebook check usage --origin https://www.pricebook.md --prior tokens=800000
```

```output
holds: 555.00 USD, final
```

With a different count, the price differs and the receipt fails:

```console
$ pricebook check usage --origin https://www.pricebook.md --prior tokens=900000
{...,"failed_step":6,...,"problem":"prior usage of tokens: the receipt states 800000, the seller's figure is 900000, which prices the line at 54000, not 55500 (SPEC.md 9.6)",...}
```

A seller accepts one receipt at a time, each against the count that includes every receipt
accepted before it ([Accept receipts in your backend](accept.md)). A buyer that quotes a second order before the first is accepted may find
that one of them fails, so wait for each acceptance. The rules are in section 9.6 of the
[specification](../SPEC.md#96-prior-usage-usage-profile).

## Volume: every unit at the rate reached

Volume prices do not depend on prior usage. Here 500 GB reaches the second band, so every GB is
priced at 0.08:

```toml file=storage.toml
seller = "https://shop.example"
name = "Shop"
asset = "USD"
scale = 2
valid_for = "30d"
quote_ttl = "15m"

[[item]]
id = "storage.gb"
unit = "gb_month"
volume = [
  { up_to = 100, price = "0.10" },
  { up_to = 1000, price = "0.08" },
  { price = "0.05" },
]
```

```sh
pricebook init --seller https://shop.example --name "Shop" --dir storage
pricebook build --source storage.toml --key storage/pricebook.private.json --out storage/site
pricebook quote https://shop.example storage.gb=500 --from-dir storage/site --explain
```

```output
  storage.gb  500 gb_month, volume
      band 2: 500 at 0.08 USD/gb_month    40.00
      line, rounded to the smallest unit    40.00
  Total                                   40.00 USD
```

Under volume prices more units can cost less in total, so a not-to-exceed quote (`--cap`) is
refused for them:

```console
$ pricebook quote https://shop.example storage.gb=500 --from-dir storage/site --cap
refused: cap_unavailable (`storage.gb` is volume-priced)
```

## Next

- [Discounts that need evidence](discounts.md)
- [What a receipt proves](receipts.md)
