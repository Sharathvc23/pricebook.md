# Reason codes

Every refusal by a reader, verifier, replacement check or evaluator carries one of these
codes. A relying party's checks of a receipt (SPEC.md 9.3) name the step that failed
instead, and a tool's own errors, such as a mistyped item, have none. The codes are defined by
[`SPEC.md`](../SPEC.md) section 14 and the list is closed for this version. The explanations
are help text: compare against the code, not the sentence.

The same text is available offline: `pricebook explain <code>`.

This file is generated from `python/pricebook/reasons.py`. Edit that, then run
`pricebook explain --markdown > docs/REASONS.md`.

## Reading a document

### `too_large`

The file is larger than 1,048,576 bytes. (A receipt is the exception: its limit is 2,097,152 bytes, because it can be larger than its pricebook.)

**What to do.** Publish a smaller file. A pricebook has at most 1,024 items; split a larger catalog across books, sellers or origins.

### `invalid_utf8`

The bytes are not valid UTF-8.

**What to do.** Save the file as UTF-8. Do not re-encode a file after signing it.

### `malformed_json`

The text is not JSON.

**What to do.** Check for a truncated download, an HTML error page served in place of the file, a byte order mark at the start, trailing commas or comments.

### `duplicate_key`

An object names the same member twice.

**What to do.** Remove the repeat. Parsers disagree about which copy wins, so the format refuses both.

### `non_integer_number`

A number has a fraction or an exponent, such as 1.0, 0.005 or 1e3.

**What to do.** Amounts and quantities are strings of digits ("500"), counted in the asset's smallest unit. Write `pricebook.toml` and let `pricebook build` do the conversion.

### `integer_out_of_range`

A JSON number is outside plus or minus 2^53 - 1.

**What to do.** Large values are written as strings of digits, not as JSON numbers.

### `invalid_string`

A string holds a surrogate code point that is not half of a pair.

**What to do.** Fix the text at its source; it is usually a string that was cut in the middle of a character.

### `non_ascii_key`

A member name has a character outside ASCII.

**What to do.** Member names are ASCII. Text for people goes in values such as `description`.

### `too_deep`

Arrays and objects are nested more than 32 deep.

**What to do.** Flatten the structure. Only `extensions` can nest freely, and it stops at this depth too.


## Reading a pin

### `pin_invalid`

The front matter of PRICEBOOK.md does not follow the pin rules.

**What to do.** The file must start with a line `---`, then lines of the form `name: "value"`, then `---`. It is not YAML: no comments, no single quotes, no repeated names. Regenerate it with `pricebook build`.

### `unsupported_spec`

The pin or the pricebook is for a version of the format this software does not implement. A request for another version is `request_invalid`.

**What to do.** Upgrade the software, or ask the seller for a pricebook in a version you support. A version is never half-understood.


## Verification

### `non_canonical`

The signed file parses, but its bytes are not the canonical form.

**What to do.** Serve the file exactly as `pricebook build` or `pricebook sign` wrote it. Pretty-printing, reformatting on save, or a server that rewrites JSON all cause this.

### `schema_invalid`

The pricebook has a missing member, an unknown member, or a value outside its allowed form.

**What to do.** Run `pricebook lint` on it; the detail names the member. Unknown members are refused, not ignored, so a typo cannot quietly change a price.

### `origin_mismatch`

The pricebook names a different seller origin than the one its keys were fetched from.

**What to do.** As a seller, set `seller` to the exact origin you serve from. As a buyer, treat this as a pricebook being passed off under someone else's keys.

### `book_mismatch`

The pricebook belongs to a different book of the seller than the one it was fetched as: a pricebook without `book` served at a book's path, or the other way round.

**What to do.** As a seller, upload each book's file to its own path: the default book to `/.well-known/pricebook.json`, book `b` to `/.well-known/pricebook/b.json`. As a buyer, refuse; quoting from it would use another price list.

### `digest_mismatch`

The pricebook is not the one that PRICEBOOK.md pins.

**What to do.** As a seller, upload the signed file and PRICEBOOK.md together; one of them is stale. As a buyer, retry once in case a publish was in progress, then refuse.

### `keys_invalid`

The key set is not a usable JWK Set: it is not an object with a `keys` array of objects, or an Ed25519 key in it is not the canonical encoding of a valid point, or has small order, or its `min_serial` is not an object of at most 64 book names, each mapped to an integer from 1 to 2^53 - 1. A key set that is not strict JSON gets a reading code instead.

**What to do.** Publish the `pricebook-keys.json` that `pricebook build` wrote. One bad Ed25519 key makes the whole set unusable, on purpose.

### `no_trusted_signature`

No Ed25519 signature on the file names a key in the seller's key set.

**What to do.** As a seller, publish the key set that matches the signing key; after a key change, keep the old key listed for as long as SPEC.md 5.3 requires: until every pricebook signed only by it is past `valid_until` plus `quote_ttl_seconds`, and ideally a day longer. As a buyer, refuse.

### `signature_invalid`

A signature names a trusted key but does not verify.

**What to do.** The body changed after signing, or the signature is damaged. Rebuild and upload again. As a buyer, refuse.

### `serial_revoked`

The pricebook is validly signed, but its serial is below the `min_serial` the seller's key set gives for its book: the seller has withdrawn it.

**What to do.** As a buyer, refuse and fetch the current pricebook. As a seller, publish a pricebook at or above `min_serial` before raising it, or the book has none in force.


## Replacement

### `serial_rollback`

This pricebook is older than one already accepted from the same seller.

**What to do.** A stale cache or mirror, or someone replaying old prices. Fetch again from the origin; do not use the older file.

### `serial_conflict`

The seller has signed two different pricebooks under one serial.

**What to do.** As a seller, never reuse a serial: every change gets the next one, which `pricebook build` does for you. As a buyer, keep both files; together they prove it.

### `previous_mismatch`

The pricebook claims to replace a different file than the one accepted before it.

**What to do.** As a seller, build each pricebook from the one actually published, not from a draft. As a buyer, refuse until the seller explains.


## Evaluation

### `request_invalid`

The quote request has a missing member, an unknown member, or a value outside its allowed form.

**What to do.** Build requests with `build_request` or `pricebook quote`. Quantities are strings of digits, times look like 2027-01-05T18:10:00Z, and the nonce is 22 to 86 URL-safe characters.


## Receipts

### `ok`

The request was priced. The receipt's `total` is the amount, in the asset's smallest unit.

**What to do.** Nothing to fix.

### `pricebook_mismatch`

The request names a different pricebook than the one it was evaluated against.

**What to do.** The seller published a new pricebook since the request was made. Fetch the current one and build the request again.

### `asset_mismatch`

The request asks for a quote in an asset the pricebook does not price in.

**What to do.** Use the pricebook's asset code. Amounts are never converted or reused across assets.

### `not_yet_valid`

The request is dated before the pricebook's `valid_from`.

**What to do.** Wait until the window opens, or check the clock that set `evaluated_at`.

### `expired`

The request is dated at or after the pricebook's `valid_until`.

**What to do.** Fetch the seller's current pricebook. A seller keeps prices alive by rebuilding before the window ends.

### `unknown_entitlement`

The request claims an entitlement the pricebook does not offer.

**What to do.** Claim only ids listed under the pricebook's entitlements, or leave the claim out.

### `duplicate_entitlement`

The request claims the same entitlement twice.

**What to do.** Claim each entitlement once.

### `unknown_item`

The request orders an item the pricebook does not list.

**What to do.** Use an item id from the pricebook. Ids are exact: lower case, no spaces.

### `duplicate_item`

The request has two lines for the same item.

**What to do.** Put the whole quantity for an item on one line. Two lines would be priced differently under tiers, so the format refuses to guess.

### `prior_quantity_not_applicable`

A line gives `prior_quantity` for an item that is not graduated.

**What to do.** Earlier usage matters only for graduated tiers. Remove it from this line.

### `invalid_quantity`

A fixed fee was ordered with a quantity other than 1.

**What to do.** A fee is charged once per order. Order quantity 1, or ask the seller for a per-unit item.

### `cap_unavailable`

A not-to-exceed quote was asked for on a volume-priced item.

**What to do.** Under volume pricing more units can cost less in total, so a quantity ceiling is not a price ceiling. Ask for a `final` quote for the exact quantity.

### `quantity_out_of_range`

The billable quantity (the quantity, or the item's `minimum_quantity` if that is larger), with prior usage for a graduated item, goes past the end of the item's last band.

**What to do.** The seller has set no price up there. Order less, or ask the seller to set the last band's `up_to` to `null`.

### `amount_overflow`

A line or the total is larger than 10^30 - 1 smallest units.

**What to do.** Order less, or price in an asset with a smaller scale.
