# Publish a signed price list

You write your prices in a text file, sign them, and upload three files. Any agent can then
fetch them, check that they are yours, and price an order exactly as you would. This takes
about ten minutes.

**At the end you will have** a signed price list, built and checked locally, and the three
files to upload to your website.

## Install

You need Python 3.11 or later. The package is not on PyPI yet, so install it from GitHub:

```console
pip install "git+https://github.com/Sharathvc23/pricebook.md#subdirectory=python"
```

This installs the `pricebook` command. Check it works with `pricebook --help`.

## 1. Start a price list

Make a folder and start a price list in it. Use the address you will publish from. The
commands on this page all run in that folder:

```sh
mkdir shop && cd shop
pricebook init --seller https://shop.example --name "Shop"
```

```output
wrote pricebook.toml         your prices: edit this
wrote pricebook.private.json  your signing key: keep it secret, never commit it (it is in .gitignore)
```

`pricebook.toml` holds your prices, with comments that explain each line.
`pricebook.private.json` is your signing key. Anyone who has it can publish prices in your
name, so never commit it or share it.

## 2. Write your prices

Prices are written the way you would say them. Replace the contents of `pricebook.toml` with
this, or edit the example `init` wrote:

```toml file=pricebook.toml
seller = "https://shop.example"
name = "Shop"

asset = "USD"
scale = 2                  # two decimal places: amounts are in cents

valid_for = "30d"          # how long these prices stand, counted from each build
quote_ttl = "15m"          # how long a quote made from them stays good

[[item]]
id = "api.call"
description = "One API call."
unit = "call"
price = "0.005"            # half a cent per call

[[item]]
id = "support.priority"
description = "Priority support for one month."
fee = "25.00"              # charged once per order
period = "P1M"
```

`"0.005"` is read digit by digit and stored exactly, as 5 cents per 10 calls. There is no
floating point anywhere. An item has one of four prices:

| Key | Model | Charges |
|---|---|---|
| `price` | per unit | the same rate for every unit |
| `fee` | fixed | once per order, for a quantity of 1 |
| `graduated` | by band | each unit at the rate of the band it falls in |
| `volume` | by band | every unit at the rate of the band the total reaches |

Bands are explained in [Prices by band and prior usage](tiered-pricing.md), and discounts in
[Discounts that need evidence](discounts.md).

## 3. Check and build

```sh
pricebook lint
pricebook build
```

```output
pricebook.toml: ok
built Shop pricebook, serial 1
...
  items   2, prices in USD
...
upload the contents of site/ so that these addresses answer:
  https://shop.example/.well-known/pricebook.json
  https://shop.example/.well-known/pricebook-keys.json
  https://shop.example/PRICEBOOK.md
```

`lint` says what to change if anything is wrong. `build` compiles the prices, signs them,
checks the result the way a buyer will, and writes three files into `site/`:

| File | What it is |
|---|---|
| `site/.well-known/pricebook.json` | The signed price list. This is the one agents price from. |
| `site/.well-known/pricebook-keys.json` | Your public key, so anyone can check the signature. |
| `site/PRICEBOOK.md` | A readable summary that pins the signed file by its fingerprint. |

## 4. Try it before you upload

A buyer needs only your address. `--from-dir` answers for that address from your local files,
through exactly the checks a buyer makes over the network:

```sh
pricebook quote https://shop.example api.call=2500 --from-dir site --explain
```

```output
verified https://shop.example: serial 1 (first), matches its PRICEBOOK.md
Shop (https://shop.example), pricebook serial 1, prices in USD
  api.call  2,500 call at 0.005 USD/call  12.50
  Total                                   12.50 USD
```

## 5. Publish

Upload the contents of `site/`, including the hidden `.well-known` folder, to the root of
`https://shop.example`. Any static host works. [Host the files](hosting.md) has the details
for common hosts, and the headers to set: one lets agents in browsers read the files, the other
labels them.

Then check the live files from anywhere:

```console
pricebook quote https://shop.example api.call=1 --explain
```

To change a price later, edit `pricebook.toml` and run `pricebook build` again. Each build
gets the next serial number, so buyers can tell new prices from old; `build` reads the last one
from `site/`, so keep that folder. See
[Change prices safely](change-prices.md).

## Next

- [Host the files](hosting.md)
- [Get a quote your agent can prove](buy.md), the buyer's side
- [Try a price list in the playground](https://www.pricebook.md/playground/)
