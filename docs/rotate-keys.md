# Rotate your signing key

Your key set can hold several public keys. To change keys you add the new one, sign with it,
and keep the old one in the set until every quote it covers has expired. If a key leaks, you
remove it at once.

## 1. Make a new key and sign with it

Start with a price list signed by the first key:

```sh
pricebook init --seller https://shop.example --name "Shop"
pricebook build
```

Move the old key aside, make a new one where `build` looks for it, and build again:

```sh
mv pricebook.private.json old.private.json
pricebook keygen --private pricebook.private.json --public new-key.json
pricebook build
grep -c '"kty"' site/.well-known/pricebook-keys.json
```

```output
built Shop pricebook, serial 2
2
```

`build` signed serial 2 with the new key and added the new public key to
`site/.well-known/pricebook-keys.json`, next to the old one. It never removes a key; that is
your decision. It reads keys only from that file, so in a fresh checkout copy the published key
set there before building, or the old key is dropped. (`new-key.json` is the new key on its own; `build` does not need it.)

Upload the key set before or together with the new price list, never after: a buyer that sees
the new price list with the old key set is refused with `no_trusted_signature`.

## 2. Remove the old key later

Buyers check a quote against the key set your site serves at the time. So the old public key
must stay in the set until the last price list it signed has expired and its last quote has run
out: that price list's `valid_until` plus its quote lifetime. Keep it a day longer, for clocks
and late checks.

Then delete its entry from `site/.well-known/pricebook-keys.json` and upload the file. Keep
`old.private.json` offline until then, or destroy it now: it is not needed to check anything.

The rule is in section 5.3 of the [specification](../SPEC.md#53-the-key-set).

## If a key leaks

Remove it from the key set at once, sign a new price list with a new key, and upload both.
Quotes from price lists that only the leaked key signed then fail to verify. That is the
intended effect: you cannot tell those quotes from forgeries any more.

A party that has to check an old receipt after a rotation keeps the key set it checked with.
`pricebook quote --save` keeps it in the folder; the seller's origin is not saved, so give it to
`pricebook check --origin` again.

## Next

- [Security model](security.md)
- [Change prices safely](change-prices.md)
