# Sample seller

The price list served at <https://www.pricebook.md>, so that anyone can try
pricebook.md against a live seller. Most quote commands in [`docs/`](../../docs/) use it; the
others quote a price list the page has just built.
Nothing here is for sale: quotes are real and can be checked, but there is no checkout.

| File | What |
|---|---|
| [`pricebook.toml`](pricebook.toml) | The source the files were built from |
| [`site/.well-known/pricebook.json`](site/.well-known/pricebook.json) | The signed price list |
| [`site/.well-known/pricebook-keys.json`](site/.well-known/pricebook-keys.json) | Its public key |
| [`site/PRICEBOOK.md`](site/PRICEBOOK.md) | The readable summary and its pin |

The files in `site/` are exactly what the website serves. The tests answer for the sample
seller's address from this folder, so the docs are checked offline against the same bytes.

Its prices stand until 2028-01-01. The signing key is not kept in any repository: to change
the prices, follow [Rotate your signing key](../../docs/rotate-keys.md) and keep the current
public key in the key set until 2028-01-01 plus 15 minutes, the last moment a quote from this
price list can be live, and as section 5.3 of the specification recommends, a day longer.
