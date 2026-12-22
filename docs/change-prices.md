# Change prices safely

Every build of a price list gets a serial number one higher than the last, and names the one it
replaces by fingerprint. `build` finds the last one in `site/`, or wherever `--previous` points;
with neither, it starts again at serial 1. Buyers that remember what they accepted can then refuse an older price
list, whether it comes from a stale cache or from someone replaying it.

## 1. Edit and build again

Start a price list, build it, and keep a copy of the first build to compare with:

```sh
pricebook init --seller https://shop.example --name "Shop"
pricebook build
cp -r site first
```

Now change a price and build again:

```sh
sed -i.bak 's/price = "0.005"/price = "0.004"/' pricebook.toml
pricebook build
```

```output
replacing the pricebook in site/.well-known/pricebook.json (pass --previous or --first to say otherwise)
built Shop pricebook, serial 2
```

`build` found the price list already in `site/`, gave the new one serial 2, and put the old
one's fingerprint in its `previous` member. If you build in a fresh checkout without `site/`,
tell it what it replaces: `--previous https://shop.example` reads the live one, and
`--previous path/to/pricebook.json` reads a file.

Upload `pricebook.json` and `PRICEBOOK.md` together. Between the two uploads a buyer can see a
mismatched pair and be refused with `digest_mismatch`; a buyer that retries a moment later
succeeds.

## 2. Buyers refuse an older price list

`--state` remembers the serial and fingerprint of the last price list accepted from each
seller:

```sh
pricebook quote https://shop.example api.call=1000 --from-dir site --state seen.json --explain
```

```output
verified https://shop.example: serial 2 (first), matches its PRICEBOOK.md
```

Offered the first build after that, the buyer refuses it:

```console
$ pricebook quote https://shop.example api.call=1000 --from-dir first --state seen.json
refused: serial_rollback
  This pricebook is older than one already accepted from the same seller.
```

In code, pass what `fetch_pricebook` returned as `known` the next time:
`fetch_quote(origin, lines, known=last.fetched.known)` in Python, or `{ known }` in JavaScript.
The rules are in section 10 of the [specification](../SPEC.md#10-replacing-a-pricebook).

## 3. Keep validity windows short

A buyer who has never seen serial 2 can still be quoted from serial 1 until serial 1's
`valid_until`. A wrong price can be withdrawn with `min_serial`
([Withdraw a price list](rotate-keys.md#withdraw-a-price-list)), but only for parties that fetch
your key set again. So the window is still how long an old price can live:

```toml
valid_for = "30d"          # how long these prices stand, counted from each build
quote_ttl = "15m"          # how long a quote made from them stays good
```

Choose `valid_for` to match how quickly you might need a price change to take effect, and
rebuild before it runs out: an expired price list prices nothing (`expired`). A short window
with a scheduled rebuild, for example a daily CI job that runs `pricebook build` and deploys,
gives you both. `build` reads the last serial and the key set from `site/`, so keep `site/` in the
repository the job checks out. Otherwise, before building, copy the published
`/.well-known/pricebook-keys.json` into `site/.well-known/` and build with
`--previous https://shop.example`; a build from an empty folder starts again at serial 1 with
only the current key.

## Next

- [Rotate your signing key](rotate-keys.md)
- [Host the files](hosting.md)
