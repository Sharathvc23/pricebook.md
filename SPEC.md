# pricebook.md specification

**Version:** `pricebook.md/0.2` (draft)
**Status:** Working draft. Anything may change before 1.0. Each published draft has its own
version string, and an implementation refuses versions it does not know.

## 1. What this is

A seller publishes a price list. A buyer, often a software agent acting without a person
watching, needs to know what an order will cost before it commits to pay, and needs to be able
to show afterwards that the price it paid was the price the seller published.

pricebook.md defines four things that make that possible:

1. A **signed pricebook**: a JSON file, signed by the seller, that states prices in exact
   integers.
2. A **discovery file**, `PRICEBOOK.md`, that people and agents can read and that points at
   the signed pricebook by hash.
3. A **quote request**: the buyer's order, stated precisely enough to price.
4. A **quote receipt**: the result of pricing a request against a pricebook. Any party that
   holds the same pricebook and the same request computes the same receipt, byte for byte.

The fourth point is the purpose of the other three. A quote receipt is not trusted because
someone signed it. It is trusted because anyone can recompute it. Two of its inputs are
assertions that recomputing cannot check: a claimed entitlement (8.4) and, in a pricebook
with the usage profile (4.9), the buyer's prior usage (8.3). Sections 9.3 and 9.6 say how a relying party checks
them.

### 1.1 Design rules

These rules decide every question the rest of this document answers.

* **Fail closed.** An input that is not understood is refused. In a pricebook, a request
  or a receipt, unknown members, unknown pricing models and unknown versions are errors,
  never ignored. The pin and the key set skip what they do not name (2.1, 5.3).
* **Integers only.** No floating point value appears anywhere, in the format or in the
  arithmetic. Money is a count of atomic units carried as a string of digits.
* **One way to round.** Rounding happens at two named points and always in the same
  direction.
* **Verification and evaluation are separate.** Verification decides whether a file is the
  seller's. Evaluation computes a price from a file already verified. Evaluation reads no
  clock, opens no connection and keeps no state.
* **Every refusal has a name.** Reading, verifying, replacing and evaluating refuse with one
  reason code from a closed list (14). A relying party that refuses a receipt (9.3) names
  the step that failed.
* **The Markdown is never the price.** Only the signed JSON is evaluated.

### 1.2 What this is not

pricebook.md does not move money, meter usage, or decide who is entitled to a discount. It is
not tied to a payment protocol, a currency, a ledger or a transport. Section 13 lists what is
deliberately left out of this version.

### 1.3 Terms

The words MUST, MUST NOT, SHOULD, SHOULD NOT and MAY are used as described in RFC 2119 and
RFC 8174 when they appear in capitals.

* **Seller**: the party that publishes and signs a pricebook.
* **Buyer**: the party that asks for a price.
* **Consumer**: any party that reads a pin, verifies a pricebook or evaluates a request.
* **Relying party**: any party that checks a receipt. It may be the buyer, the seller, a
  payment facilitator or an auditor.
* **Accepting a receipt**: the seller agreeing to honor a receipt for a buyer. It is done
  once, for the whole receipt (9.6).
* **Usage receipt**: a `quoted` receipt from a pricebook with the usage profile (4.9) that
  has a `graduated` line. Every other receipt can be checked by anyone, offline, on its own.
* **Time of reliance**: the moment a receipt is relied on. For the seller, and for a usage
  receipt, it is the moment the seller accepts the receipt (9.6). For any other party and
  any other receipt, it is the moment that party checks it.
* **Atomic unit**: the smallest amount of an asset that this pricebook can express. For US
  dollars with `scale` 2 it is one cent.
* **Digit string**: a JSON string holding a non-negative integer in decimal with no sign, no
  leading zero (except the single digit `0`), no separator and no decimal point.
* **Character**: a Unicode code point. Every length limit on text in this document counts
  code points, not bytes and not UTF-16 units.

## 2. Publishing and discovery

A seller is identified by an **origin**: `https://` followed by a host name and, if it is not
443, a port. Example: `https://acme.example`.

| What | Where | Required |
|---|---|---|
| Signed pricebook, default book | `<origin>/.well-known/pricebook.json` | yes |
| Signed pricebook, book `<book>` | `<origin>/.well-known/pricebook/<book>.json` | no |
| Key set | `<origin>/.well-known/pricebook-keys.json` | yes |
| Discovery file | `<origin>/PRICEBOOK.md` | no |

An origin can publish several pricebooks, called **books**, for example one per asset
(4.8). Every book of an origin is verified against the origin's one key set.

All of these are fetched over HTTPS. A consumer MUST NOT use a key set that was served by any
origin other than the seller's, and MUST NOT follow a redirect to another origin when fetching
the key set. The signed pricebook itself can be served from anywhere, because its signature
and its `seller.origin` member tie it to the key set.

A consumer MUST refuse any of these files if it is larger than 1,048,576 bytes.

### 2.1 PRICEBOOK.md

`PRICEBOOK.md` is a Markdown file for readers. It begins with a **pin**: a front matter block
that names the signed pricebook of the default book (4.8) and its digest. A consumer that
fetches another book does not use the pin. Everything after the pin is free Markdown and
has no effect on any price.

```text
---
pricebook_spec: "pricebook.md/0.2"
pricebook_url: "https://acme.example/.well-known/pricebook.json"
pricebook_digest: "sha256:b983a1608849f509ce2e78a97d9d750303a4f1458c585e4fda77550a1a9c416a"
---

# Acme Agent Services pricebook
...
```

The pin is deliberately not YAML. It is parsed by these rules and no others:

1. The file MUST be at most 1,048,576 bytes (`too_large`) and MUST be valid UTF-8 throughout
   (`invalid_utf8`). A byte order mark is not skipped.
2. A line ends with LF or with CRLF. The two may be mixed. The last line of the file need
   not end with either. A CR that is not followed by LF is part of its line. The first line
   MUST be exactly `---`.
3. Each following line up to the next line that is exactly `---` MUST match
   `name: "value"`, where `name` matches `[a-z][a-z0-9_]{0,63}` and `value` is 0 to 2,048
   characters, none of which is `"`, `\` or a code point below U+0020. There is exactly one
   space after the colon and nothing after the closing quote. There are no escapes.
4. A name MUST NOT appear twice. This applies to every name, including names this version
   skips. Names other than the three below are skipped.
5. Rules 1 to 4 are applied first, and a failure there keeps its own reason whatever
   `pricebook_spec` says. Then `pricebook_spec` MUST be present, and if its value is not
   `pricebook.md/0.2` the pin is refused with `unsupported_spec`, whatever rule 6 would
   find.
6. `pricebook_url` and `pricebook_digest` MUST both be present. `pricebook_url` MUST match
   `https://[!-~]{1,2040}`. `pricebook_digest` MUST be a digest (section 3.3).

Any failure not given its own reason above is `pin_invalid`.

A consumer that reads a pin MUST pass its digest to verification (section 6), which refuses
a pricebook whose digest differs. A consumer MUST NOT take a price, a quantity or a discount
from the Markdown body.

A seller SHOULD generate `PRICEBOOK.md` from the signed pricebook and SHOULD NOT edit prices
in it by hand.

The pin adds no authority of its own. Authenticity comes from the signature. The pin lets a
reader of the Markdown know exactly which signed file the page describes.

## 3. Strict JSON and canonical form

Every JSON document in this specification is read under a **strict profile** of RFC 8259. The
profile exists so that two parsers can never disagree about what a document says. A receipt
is checked by recomputing it (9.3) and need not be parsed at all; when it is, its size limit
is larger (9.4).

### 3.1 The strict profile

A document MUST be refused if any of the following holds. The reason code is in parentheses.
A reader MUST check each limit before doing work proportional to the input, and the size
limit before parsing at all.

* It is longer than 1,048,576 bytes, or 2,097,152 bytes for a receipt (9.4) (`too_large`).
* It is not valid UTF-8 (`invalid_utf8`).
* It is not a single JSON value by the grammar of RFC 8259, with nothing but white space
  before or after it. A byte order mark is not white space (`malformed_json`).
* An object has two members with the same name, after escapes are decoded
  (`duplicate_key`).
* A number has a fraction part or an exponent part, even if its value is whole. `1.0` and
  `1e3` are refused (`non_integer_number`).
* A number is outside the range −(2^53 − 1) to 2^53 − 1 (`integer_out_of_range`).
* A string, after escapes are decoded, contains a surrogate code point that is not part of a
  pair (`invalid_string`).
* An object member name, after escapes are decoded, contains a character outside ASCII
  (`non_ascii_key`). A member name that holds an unpaired surrogate is `invalid_string`,
  not `non_ascii_key`.
* Arrays and objects are nested more than 32 deep. The outermost array or object is depth 1
  (`too_deep`).

`-0` is accepted and is the integer 0.

When a document has more than one of these defects, which reason is reported is up to the
implementation. The conformance vectors each have exactly one defect.

Numbers are rare in this format: `serial`, `quote_ttl_seconds`, `asset.scale`,
`discount_bps` and the `band` index in a receipt. Amounts and quantities are digit strings
and are never JSON numbers.

### 3.2 Canonical form

The canonical form of a value is the JSON Canonicalization Scheme of RFC 8785 applied to a
value that meets the strict profile. Under the profile that reduces to:

* No white space anywhere.
* `null`, `true`, `false` as written.
* An integer in decimal, with a leading `-` if negative, and no leading zero. Zero is `0`.
* A string between double quotes. `"` is written `\"` and `\` is written `\\`. U+0008,
  U+0009, U+000A, U+000C and U+000D are written `\b`, `\t`, `\n`, `\f` and `\r`. Any other
  code point below U+0020 is written `\u00xx` with lower-case hex digits. Every other code
  point is written as itself in UTF-8. `/`, U+007F, U+2028 and U+2029 are not escaped.
* An array as `[`, its elements separated by `,`, then `]`.
* An object as `{`, its members separated by `,`, then `}`. Each member is its name as a
  string, `:`, then its value. Members are ordered by name, comparing byte values. Names are
  ASCII, so this order is the same as RFC 8785's.

The result is encoded as UTF-8.

### 3.3 Digests

The digest of a value is the string `sha256:` followed by the SHA-256 hash of the value's
canonical form as 64 lower-case hex digits.

Three digests are used:

* `pricebook_digest`: the digest of a pricebook body (section 4). It does not cover the
  signatures.
* `request_digest`: the digest of a quote request (section 7).
* The receipt digest: the digest of a quote receipt (section 9). Two receipts are the same
  receipt exactly when their digests are equal.

## 4. The pricebook body

The body is a JSON object. Members not listed here MUST NOT appear, at any level, except
inside `extensions`.

| Member | Type | Required | Meaning |
|---|---|---|---|
| `spec` | string | yes | `pricebook.md/0.2` |
| `seller` | object | yes | Who is selling (4.1) |
| `serial` | integer | yes | 1 to 2^53 − 1. Higher replaces lower (section 10) |
| `previous` | digest | see 4.2 | The digest of the pricebook this one replaces |
| `valid_from` | timestamp | yes | First instant the pricebook may be evaluated at |
| `valid_until` | timestamp | yes | First instant it may no longer be evaluated at |
| `quote_ttl_seconds` | integer | yes | 1 to 2,592,000. How long a quote stays good |
| `asset` | object | yes | What amounts are counted in (4.3) |
| `items` | array | yes | 1 to 1,024 items (4.4) |
| `entitlements` | array | no | 0 to 64 entitlements (4.6) |
| `extensions` | object | no | Anything. Signed, and never read by evaluation (4.7) |
| `book` | string | no | Which of the origin's books this is (4.8). Absent: the default book |
| `profiles` | array | no | The profiles the pricebook uses (4.9) |

`spec` is checked first. If it is a string other than `pricebook.md/0.2`, the body is refused
with `unsupported_spec` whatever else it contains, and no other rule of this section is
applied. Every other failure in this section is `schema_invalid`, including a `spec` that is
missing or is not a string.

**Timestamps** have exactly the form `YYYY-MM-DDTHH:MM:SSZ`: UTC, upper-case `T` and `Z`, no
fraction, no offset. The date and time MUST exist in the proleptic Gregorian calendar with
seconds 00 to 59. In a pricebook or a request the year MUST be 2000 to 9998. `valid_from`
MUST be earlier than `valid_until`.

A receipt's `expires_at` is computed (9.2), not read from a pricebook or a request, and can
fall in year 9999: the latest possible is `9999-01-30T23:59:58Z`, one second before the
latest `valid_until` plus the longest `quote_ttl_seconds`. That is why the limit stops at
9998. A party that reads `expires_at` MUST allow a year of 9999 there. Every other
timestamp is held to the limit above.

**Identifiers** match `[a-z0-9][a-z0-9._-]{0,63}`.

**Amounts** are digit strings of at most 30 digits. **Quantities** are digit strings of at
most 18 digits.

### 4.1 `seller`

| Member | Type | Required | Meaning |
|---|---|---|---|
| `origin` | string | yes | The seller's origin |
| `name` | string | no | A display name, 1 to 200 characters |

`origin` is `https://`, a host, and optionally `:` and a port.

* The host is one or more labels joined by single dots, at most 253 characters in all. A
  label matches `[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?`. There is no trailing dot.
  Internationalized host names are written in their ASCII (A-label) form.
* The port, if present, matches `[1-9][0-9]{0,4}`, is at most 65535 and is not 443. Port 443
  is always written by leaving the port out.

There is no path and no trailing slash. An origin that breaks any of these rules makes the
body invalid. Each origin therefore has exactly one spelling, and origins are compared as
strings.

### 4.2 `serial` and `previous`

A pricebook with `serial` 1 MUST NOT have `previous`. A pricebook with `serial` above 1 MUST
have `previous`, which is the `pricebook_digest` of the pricebook it replaces.

### 4.3 `asset`

| Member | Type | Required | Meaning |
|---|---|---|---|
| `code` | string | yes | Matches `[A-Z0-9]{2,12}`. For example `USD`, `USDC`, `JPY` |
| `scale` | integer | yes | 0 to 30. One atomic unit is 10^−scale of the asset |
| `ref` | string | no | 1 to 200 characters that identify the asset exactly |

Every amount in the pricebook and in every receipt computed from it is a count of atomic
units of this one asset. A pricebook has one asset. A seller that prices in two assets
publishes two books of one origin (4.8), one per asset.

`code` is what a buyer's request is matched against. Codes are not globally unique: two
tokens on two ledgers can share a code. Where that matters the seller SHOULD give `ref`, for
example a CAIP-19 identifier, and the buyer SHOULD compare it. Evaluation does not read
`ref`.

### 4.4 Items

An item is something that can appear on a line of a request. Each item has a pricing
**model** from a closed set of four. An item with any other `model` is refused. An item has
the members listed below for its own model and no others: `period` on a `per_unit` item, or
`amount` on a `graduated` item, makes the body invalid.

Members every item may have:

| Member | Type | Required | Meaning |
|---|---|---|---|
| `id` | identifier | yes | Unique among the items of this pricebook |
| `model` | string | yes | `fixed`, `per_unit`, `graduated` or `volume` |
| `description` | string | no | 1 to 500 characters, for readers |
| `unit` | string | no | Matches `[a-z0-9_]{1,32}`. What a quantity of 1 means, for readers |

**`fixed`**: one stated amount.

| Member | Type | Required | Meaning |
|---|---|---|---|
| `amount` | amount | yes | The price |
| `period` | string | no | Matches `P[1-9][0-9]{0,3}[DWMY]`, for example `P1M` |

`period` tells readers that the fee recurs. It is copied into the receipt and does not
change the arithmetic: a quote for a fixed item is a quote for one period.

**`per_unit`**: a rate.

| Member | Type | Required | Meaning |
|---|---|---|---|
| `per` | quantity | yes | At least 1. The number of units the amount buys |
| `amount` | amount | yes | The price of `per` units |

The rate is the fraction `amount / per`. A price of half a cent per call is written as
`amount` `"1"` with `per` `"2"`, or `amount` `"500"` with `per` `"1000"`. This is how a
price smaller than one atomic unit is stated without a decimal point.

**`graduated`** and **`volume`**: a table of bands.

| Member | Type | Required | Meaning |
|---|---|---|---|
| `per` | quantity | yes | At least 1. Applies to every band |
| `bands` | array | yes | 1 to 64 bands |

Each band is an object with exactly two members:

| Member | Type | Meaning |
|---|---|---|
| `up_to` | quantity or `null` | The last unit this band covers, counting from 1 |
| `amount` | amount | The price of `per` units in this band |

`up_to` values MUST be at least 1 and strictly increasing. Only the last band may have
`up_to` `null`, which means the band has no upper end. If the last band has a number, the
item cannot be bought beyond that quantity (for `graduated`, counting prior usage, 8.3).

Under `graduated`, each unit is priced by the band it falls in. Under `volume`, the band the
total quantity falls in prices every unit.

### 4.5 Limits on a metered item

`per_unit`, `graduated` and `volume` items may also have:

| Member | Type | Meaning |
|---|---|---|
| `minimum_quantity` | quantity | A line is billed for at least this many units |
| `minimum_charge` | amount | A line's gross amount, and its net amount after any discount, are at least this (8.3, 8.4) |
| `maximum_charge` | amount | A line's gross amount is at most this |

If both charges are present, `minimum_charge` MUST NOT exceed `maximum_charge`. A `fixed`
item MUST NOT have any of the three, nor `per`, nor `bands`.

### 4.6 Entitlements

An entitlement is a discount for buyers who can prove something about themselves.

| Member | Type | Required | Meaning |
|---|---|---|---|
| `id` | identifier | yes | Unique among the entitlements of this pricebook |
| `discount_bps` | integer | yes | 1 to 10,000. Hundredths of a percent |
| `items` | array | yes | 1 or more item ids the discount applies to, none repeated, all present in `items` |
| `proof` | identifier | no | Names the kind of proof the seller accepts |
| `description` | string | no | 1 to 500 characters, for readers |

This specification does not define how a buyer proves an entitlement. See section 8.4.

### 4.7 Extensions

`extensions` is an object whose content this specification does not define. It is covered by
the digest and the signature. Evaluation MUST NOT read it, so nothing in it can change a
receipt. To avoid collisions, a member name SHOULD be a domain name the publisher controls,
then a dot and a field name, such as `example.com.sla`.

### 4.8 `book`

`book` names one of an origin's pricebooks. It matches `[a-z0-9][a-z0-9-]{0,31}` and MUST NOT
be `default`. A body without `book` belongs to the origin's **default book**, which is called
`default` wherever a book has to be named (5.3, 6, 10). So every book has exactly one
spelling.

The default book is served at `/.well-known/pricebook.json`, and book `b` at
`/.well-known/pricebook/b.json`. All of an origin's books are verified against its one key set
(5.3), so a seller that prices in several assets keeps one origin, one certificate and one set
of keys.

Books are independent price lists. Each has its own asset, items, validity window, serials
and `previous` chain (10). A receipt names its pricebook by digest, and the digest covers
`book`, so a receipt never mixes books. Prior usage is counted per origin, across all of its
books (9.6).

### 4.9 `profiles`

`profiles` is an array of 1 to 8 strings, none repeated, each naming a profile that this
version defines. A body that names any other profile is refused (`schema_invalid`): a consumer
that does not implement a profile cannot price a pricebook that relies on it.

This version defines one profile, `usage`. With it, a graduated line may state the buyer's
prior usage (8.3), and a usage receipt is honored only after the seller accepts it (9.6).

Without the usage profile a pricebook is **stateless**: a graduated item is tiered within one
line of one order, every receipt can be checked by anyone, offline and in parallel, and no
receipt waits on the seller's records. A seller that bills tiers by usage over a period, such
as the first million calls in a month at one price and the rest at another, uses the profile.

## 5. The signed file and keys

### 5.1 The file

The signed file, served at its book's path (4.8), is a JSON object with exactly two members:

```text
{"pricebook": <body>, "signatures": [<signature>, ...]}
```

`signatures` has 1 to 8 entries. Each is an object with exactly three members:

| Member | Type | Meaning |
|---|---|---|
| `alg` | string | Matches `[A-Za-z0-9-]{1,32}`. `Ed25519` in this version |
| `key_id` | string | 43 base64url characters. Which key signed (5.3) |
| `sig` | string | Matches `[A-Za-z0-9_-]{1,131072}`. The signature, base64url without padding |

These rules apply to every entry, whatever its `alg`. An entry that breaks them makes the
file invalid (`schema_invalid`).

The bytes of the published file MUST be exactly the canonical form of that object. A file
that parses to the right value but is indented, reordered or followed by a newline is refused
(`non_canonical`). There is one valid sequence of bytes for a given body and set of
signatures, and so nothing for two implementations to normalize differently.

### 5.2 What is signed

An `Ed25519` signature is a pure Ed25519 signature (RFC 8032, section 5.1) over these bytes:

```text
"pricebook.md/0.2/pricebook" LF canonical(body)
```

That is the 26 ASCII bytes of the context string, one byte 0x0A, then the canonical form of
the body. The context line makes a signature made for a pricebook useless as a signature for
anything else.

Ed25519 libraries do not all accept the same signatures. So that every verifier gives the
same answer, an `Ed25519` entry is valid only if all of these hold:

1. `sig` is the canonical base64url spelling of exactly 64 bytes: the unused low bits of the
   last character are zero. The bytes are `R` (32 bytes) then `S` (32 bytes, little-endian).
2. `S` is less than the group order L.
3. With `A` the public key and `k = SHA-512(R ‖ A ‖ M)` read as a little-endian integer and
   reduced modulo L, the 32-byte encoding of the point `[S]B − [k]A` is equal, byte for
   byte, to `R`.
4. `R` is not one of the eight points of small order: `[8]R` is not the identity.

Rule 3 is the equation `[S]B = R + [k]A` without multiplication by the cofactor, and it
also rejects an `R` that is not canonically encoded. RFC 8032 section 5.1.7 allows a
verifier to check the equation multiplied by 8 instead. A verifier for this specification
MUST NOT: that form accepts signatures that rule 3 rejects.

These four rules, with the key rules of section 5.3, are the strictest behavior found among
widely used libraries, so that a file accepted here is accepted everywhere. No single
library is assumed to apply all of them. A library built on OpenSSL or on Go's
`crypto/ed25519` applies rules 2 and 3 and needs rule 4 and the key rules added. A library
that follows ZIP 215 applies the cofactored equation and cannot be used for rule 3.

Signing need not be deterministic. Any signature that satisfies the rules is valid.

An entry that fails these rules is not valid. It does not make the file invalid: another
entry may still verify.

A well-formed entry whose `alg` is not `Ed25519` is skipped. It does not make the file
invalid and it does not count toward validity. This lets a seller add a signature under a
later algorithm without breaking today's consumers.

### 5.3 The key set

The file at `/.well-known/pricebook-keys.json` is a JWK Set (RFC 7517): an object with a
`keys` array of objects. It is read under the strict profile of section 3.1, and a failure
there has the reason given there. It need not be in canonical form. Members this section
does not name are ignored, in the set and in each key.

A key is used if its `kty` is the string `OKP` and its `crv` is the string `Ed25519`. Every
other key is skipped. For a key that is used, all of these MUST hold:

1. `x` is a string of 43 base64url characters and is the canonical spelling of 32 bytes.
2. The 32 bytes decode to a point by RFC 8032 section 5.1.3. In particular the y coordinate
   is less than 2^255 − 19, the point is on the curve, and the encoding of x = 0 with the
   sign bit set is refused.
3. The point is not one of the eight points of small order: `[8]A` is not the identity.

A key set that is not an object with a `keys` array of objects, or that holds an Ed25519 key
that breaks one of these rules, is refused as a whole (`keys_invalid`). One bad key spoils
the set.

Rule 3 matters. For a key of small order there are signatures that verify for every message,
so a pricebook "signed" by such a key proves nothing, and a seller could later disown it.
Most libraries accept these keys, so the check has to be made here.

A key's **key id** is its RFC 7638 thumbprint: the SHA-256 hash, as base64url without
padding, of the ASCII string

```text
{"crv":"Ed25519","kty":"OKP","x":"<x>"}
```

Any `kid` member in the JWK is ignored. The id of a key is computed, never declared.

The set MAY have a member `min_serial`: an object with at most 64 members, whose names are
book names (4.8, `default` for the default book) and whose values are integers from 1 to
2^53 − 1. A `min_serial` that is not such an object makes the set invalid (`keys_invalid`). A
pricebook of book `b` whose `serial` is below `min_serial.b` is **withdrawn**: verification
refuses it (`serial_revoked`, section 6 step 10). A book without a member has nothing
withdrawn.

A consumer treats the key set as authoritative because it was served over HTTPS by the
seller's origin. The key set is not itself signed. Section 12 discusses what follows from
that.

To rotate a key, a seller adds the new key to the set and signs new pricebooks with it. For
each pricebook it has published, replaced ones included, a seller MUST keep in its key set at
least one key whose Ed25519 signature on that pricebook is valid by 5.2, until that
pricebook's `valid_until` plus its `quote_ttl_seconds` has passed. It SHOULD keep that key at
least a day longer, to cover the clock allowance of 9.3 step 4 and checks that arrive late.
A receipt is checked by verifying its pricebook against the key set the origin serves at the
time (9.3), so a key removed sooner makes live quotes impossible to check. A pricebook signed
by both the old and the new key (5.1 allows up to eight signatures) is covered by either.

When it rotates, a seller SHOULD publish at least one pricebook signed by both the outgoing
and the incoming key. That file is evidence, which anyone can check, that whoever held the old
key endorsed the new one. A chain of such files links every later key to an earlier one, so a
party that trusts one of the seller's keys can follow the chain to the key that signed a
receipt's pricebook (9.5).

To withdraw a pricebook before its `valid_until`, for example one published with a wrong
price, a seller publishes a replacement and raises `min_serial` for that book above the
serial of the bad one. Its keys stay in the set, so the book's later pricebooks and the
origin's other books are unaffected. Every pricebook of that book with a lower serial is
withdrawn at once, including correct ones whose quotes are still live. A seller MUST NOT
lower a book's `min_serial`, and MUST NOT remove a book from `min_serial` once it is there.

A seller whose key is compromised MUST remove it from the set at once, whatever this rule
would otherwise require. Quotes from pricebooks that no remaining key signed then fail step 1
of 9.3, and that is the intended effect. This version has no other way to signal a
compromise: `min_serial` withdraws prices, not keys, and a thief who holds a key can sign a
pricebook with any serial.

Removing a key or raising `min_serial` does not reach back into what others already hold. A party that will need to
check a receipt after its quote has expired keeps the key set it verified with (9.5).

## 6. Verification

Verification takes the bytes of a signed file, a key set, optionally the origin the key set
was fetched from, optionally the book the file was fetched as (4.8), and optionally a pinned
digest. It answers `verified` or `failed` with one
reason. A consumer MUST NOT evaluate a pricebook that has not been verified.

A file is verified when all of these hold. They are checked in this order, and the first
that fails gives the reason:

1. The bytes parse under the strict profile (reasons in 3.1).
2. The bytes are the canonical form of the parsed value (`non_canonical`).
3. The value is a file as in 5.1 (`schema_invalid`). Then its body is valid as in section 4,
   whose own order decides between `unsupported_spec` and `schema_invalid`.
4. If an origin was given, `seller.origin` equals it (`origin_mismatch`).
5. If a book was given, the body's book (4.8: `book`, or `default` if it has none) equals it
   (`book_mismatch`).
6. If a pinned digest was given, the body's digest equals it (`digest_mismatch`).
7. The key set is acceptable by section 5.3 (the reasons in 3.1, or `keys_invalid`).
8. At least one signature entry has `alg` `Ed25519` and a `key_id` that is the id of a key in
   the set (`no_trusted_signature`).
9. At least one of those entries is valid by section 5.2 (`signature_invalid`).
10. If the key set's `min_serial` has a member for the body's book, `serial` is not below it
    (`serial_revoked`).

One valid signature from one key in the set is enough. Other entries may be wrong or
unknown. The key reported is that of the first valid entry in the order of `signatures`.

A consumer that fetched the key set from the network MUST give its origin in step 4. Without
that check, anyone can publish a correctly signed pricebook that claims to be someone else's.
A consumer that fetched the file from a book's path MUST give that book in step 5. Without
that check, a file of another book of the same origin, signed by the same key, could be
passed off as this one.

On success verification yields the body, its `pricebook_digest` and the id of the key that
verified.

The order of the ten steps is normative. Only inside step 1, and inside the strict reading
of the key set in step 7, is the reason left open when one document has several of the
defects of section 3.1.

Verification does not look at `valid_from` or `valid_until`. Whether a pricebook is in force
at a given time is a question for evaluation, where the time is an explicit input.

## 7. The quote request

A request is a JSON object. Members not listed MUST NOT appear.

| Member | Type | Required | Meaning |
|---|---|---|---|
| `spec` | string | yes | `pricebook.md/0.2` |
| `pricebook_digest` | digest | yes | The pricebook the buyer means |
| `asset` | asset code (4.3) | yes | The asset the buyer expects to pay in |
| `evaluated_at` | timestamp | yes | The instant the price is computed for |
| `nonce` | string | yes | 22 to 86 base64url characters chosen by the buyer |
| `mode` | string | yes | `final` or `cap` (8.5) |
| `lines` | array | yes | 1 to 256 lines |
| `entitlements` | array | no | 0 to 64 claims (8.4) |

Each line is an object with these members and no others:

| Member | Type | Required | Meaning |
|---|---|---|---|
| `item` | identifier | yes | An item id |
| `quantity` | quantity | yes | How many units |
| `prior_quantity` | quantity | no | The buyer's prior usage of the item (8.3). Valid on any line; evaluation rejects it unless the pricebook has the usage profile (4.9) and the line's item is graduated (8.3 step 1, `prior_quantity_not_applicable`). On a graduated line of such a pricebook, leaving it out states 0 |

Each claim is an object with exactly `id` (an identifier) and `proof_digest` (a digest).

A request that does not meet this section is refused with `request_invalid`. No receipt is
produced for it. That includes a request whose `spec` is some other string, and a request
whose `asset` is not an asset code: neither is `unsupported_spec` or `asset_mismatch`.

A request need not be in canonical form when it is read. Its digest is always taken over its
canonical form.

`nonce` SHOULD be at least 128 bits from a cryptographic random source. It makes two
otherwise identical requests distinct, so that a receipt cannot be presented as the answer
to a different order.

## 8. Evaluation

Evaluation takes a verified pricebook body and a request and returns a receipt. It is a pure
function. An implementation MUST NOT let anything else influence the result: not the clock,
not the locale, not configuration, not an earlier call.

The body is checked first. If it is not valid by section 4, evaluation fails with
`schema_invalid` or `unsupported_spec`, whatever the request holds. Then, if the request is
not valid by section 7, evaluation fails with `request_invalid`. In both cases there is no
receipt. Otherwise the result is always a receipt, either `quoted` or `rejected`.

### 8.1 Arithmetic

All values are non-negative integers of unlimited size. An implementation MUST NOT use
floating point or fixed-width integers that can overflow. Intermediate products reach 48
decimal digits.

Rounding is half up:

```text
round_half_up(n, d) = floor((2n + d) / (2d))        for integers n ≥ 0, d ≥ 1
```

`AMOUNT_LIMIT` is 10^30 − 1.

### 8.2 Order of evaluation

The steps are performed in this order, and evaluation stops at the first one that rejects.
The order is normative: two implementations MUST report the same reason for the same
inputs.

1. If the request's `pricebook_digest` differs from the body's digest: `pricebook_mismatch`.
2. If the request's `asset` differs from `asset.code`: `asset_mismatch`.
3. If `evaluated_at` is earlier than `valid_from`: `not_yet_valid`.
4. If `evaluated_at` is equal to or later than `valid_until`: `expired`.
5. For each claim, in request order:
   1. if the pricebook has no entitlement with that id: `unknown_entitlement`;
   2. if an earlier claim had the same id: `duplicate_entitlement`.
6. For each line, in request order:
   1. if the pricebook has no item with that id: `unknown_item`;
   2. if an earlier line named the same item: `duplicate_item`;
   3. compute the line's gross amount (8.3), which may reject;
   4. compute the line's discount and net amount (8.4).
7. Add the net amounts. If the sum exceeds `AMOUNT_LIMIT`: `amount_overflow`.

### 8.3 The gross amount of a line

Let `q` be the line's `quantity` and `m` the item's `minimum_quantity`, or 0 if it has none.

1. If the line has `prior_quantity`, and either the pricebook does not have the usage
   profile (4.9) or the item's model is not `graduated`: `prior_quantity_not_applicable`.
2. **`fixed`**: if `q` is not 1: `invalid_quantity`. Otherwise the gross amount is `amount`
   and the remaining steps are skipped.
3. If the model is `volume` and the request's `mode` is `cap`: `cap_unavailable`.
4. The billable quantity is `b = max(q, m)`.
5. Compute a numerator `N`:
   * **`per_unit`**: `N = b × amount`.
   * **`graduated`**: let `s` be the line's `prior_quantity`, or 0, and `e = s + b`. If the
     last band's `up_to` is a number and `e` exceeds it: `quantity_out_of_range`. Take the
     bands in order. Band `i` has lower edge `L` (0 for the first band, otherwise the
     previous band's `up_to`) and upper edge `U` (its `up_to`, or `e` if `up_to` is
     `null`). The units in the band are `u = min(e, U) − max(s, L)`. If `u` is positive, add
     `u × amount_i` to `N`.
   * **`volume`**: if `b` is 0, `N` is 0. Otherwise, if the last band's `up_to` is a number
     and `b` exceeds it: `quantity_out_of_range`. Otherwise take the first band whose
     `up_to` is `null` or at least `b`, and `N = b × amount_i`.
6. `gross = round_half_up(N, per)`.
7. If the item has `minimum_charge` and `gross` is below it, `gross` becomes
   `minimum_charge`.
8. If the item has `maximum_charge` and `gross` is above it, `gross` becomes
   `maximum_charge`.
9. If `gross` exceeds `AMOUNT_LIMIT`: `amount_overflow`.

Rounding happens once, in step 6, after every band has been added. Bands are never rounded
one at a time.

Without the usage profile, `s` is always 0: a graduated item is tiered within the line, and
the rest of this section does not apply.

With the usage profile, `prior_quantity` exists because a graduated price depends on how much
the buyer has already used in the billing period. That number is the buyer's **prior usage** of the item: the sum
of the billable quantities `b` of the lines for that item in the `final` receipts the seller
has already accepted from the buyer in the period, under any pricebook of any book of the
same origin.
It counts `b`, not `q`: a line billed for the item's `minimum_quantity` was charged for that
many units of the bands, and they count in full. A line with no billable quantity (`fixed`)
adds nothing, and neither does a `cap` receipt: the usage a cap covers counts when a `final`
receipt charges it. Prior usage is counted per origin (9.6). The request makes the number
an explicit, digested input, so that a receipt states the prior usage it assumed; a
graduated line that leaves it out states 0. Evaluation cannot tell a true number from a
false one. Section 9.6 says how a receipt is checked against it.

### 8.4 Discounts

A claim in a request says that the buyer holds an entitlement, and that the evidence for it
has the given `proof_digest`. Checking the evidence happens before evaluation, by whatever
means the seller's `proof` kind implies. **The party that calls evaluation MUST include a
claim only if it has verified it, or if it is recomputing a receipt and will hold the other
party to the claim.** Evaluation itself treats every claim in the request as proved, and never
drops one. A buyer that cannot prove a claim leaves it out, and the lines it would have
covered are priced without that discount.

For each line, the candidates are the claimed entitlements whose `items` contain the line's
item. If there are none, `discount_bps` is 0. Otherwise the entitlement with the largest
`discount_bps` applies. If several share the largest value, the one whose `id` is smallest
in byte order applies. Discounts do not stack.

```text
discount = round_half_up(gross × discount_bps, 10000)
net      = gross − discount
```

If the item has `minimum_charge` and `net` is below it, `net` becomes `minimum_charge` and
`discount` becomes `gross − minimum_charge`. Since `gross` is already at least
`minimum_charge` (8.3 step 7), `discount` is never negative. So a line of an item with
`minimum_charge` never nets less than it, whatever discount applies, and many small receipts
cannot each round down to nothing (12).

### 8.5 `final` and `cap`

`mode` says what the buyer intends the quote to be.

* `final`: the price of exactly the quantities stated.
* `cap`: the most the buyer will owe for *up to* the quantities stated. The buyer does not
  yet know how much it will use.

The arithmetic is the same. The difference is a guarantee: for `per_unit` and `graduated`
items, the price never falls as the quantity rises, so the price of the largest quantity
bounds the price of every smaller one, given the same `prior_quantity` and claims. For
`volume` items that is false, because reaching a cheaper band can lower the whole line. A
`cap` request with a `volume` item is therefore rejected (`cap_unavailable`) instead of being
given a number that is not a ceiling.

A cap is only a ceiling, and for a graduated item only at the prior usage it states.
Accepting a cap adds nothing to prior usage. What is finally charged for the usage that
happened is a `final` quote for that usage, checked against the prior usage when the seller
accepts it (9.6); if the seller has accepted another receipt for the item in between, that
quote can exceed the cap.

## 9. The quote receipt

A receipt is a JSON object. Its `outcome` is `quoted` or `rejected`.

### 9.1 A rejected receipt

| Member | Meaning |
|---|---|
| `spec` | `pricebook.md/0.2` |
| `outcome` | `rejected` |
| `reason` | A reason code from section 8 |
| `pricebook_digest` | The digest of the body that was evaluated |
| `request_digest` | The digest of the request |
| `evaluated_at` | Copied from the request |
| `nonce` | Copied from the request |

It has no `lines` and no `total`. A rejection never carries a partial price.

### 9.2 A quoted receipt

| Member | Meaning |
|---|---|
| `spec` | `pricebook.md/0.2` |
| `outcome` | `quoted` |
| `reason` | `ok` |
| `pricebook_digest` | The digest of the body that was evaluated |
| `request_digest` | The digest of the request |
| `seller_origin` | Copied from the body |
| `serial` | Copied from the body |
| `asset` | The body's `asset` object, copied whole |
| `mode` | Copied from the request |
| `evaluated_at` | Copied from the request |
| `expires_at` | `evaluated_at` plus `quote_ttl_seconds`, as a timestamp, whose year can be 9999 (4) |
| `nonce` | Copied from the request |
| `lines` | One entry per request line, in request order |
| `total` | The sum of the lines' `net`, as an amount |

Each entry of `lines`:

| Member | Present | Meaning |
|---|---|---|
| `item` | always | The item id |
| `model` | always | The item's model |
| `quantity` | always | Copied from the request line |
| `period` | `fixed` items that have one | Copied from the item |
| `billable_quantity` | all but `fixed` | `b` from 8.3 |
| `per` | all but `fixed` | Copied from the item |
| `prior_quantity` | `graduated`, in a pricebook with the usage profile | `s` from 8.3, `"0"` if the line gave none |
| `bands` | `graduated`, `volume` | The bands that contributed, in order |
| `entitlement` | when the line had a candidate (8.4) | The id of the entitlement that applied, even if `discount` rounds to 0 |
| `gross` | always | From 8.3 |
| `discount_bps` | always | From 8.4, 0 if none |
| `discount` | always | From 8.4 |
| `net` | always | From 8.4: `gross − discount` |

Each entry of a line's `bands` has `band` (the band's position in the item, counting from
1), `quantity` (the units priced in it) and `amount` (the band's `amount`). Bands that
priced no units are left out. A `volume` line with billable quantity 0 has an empty list.

A receipt has exactly these members. Amounts and quantities are digit strings.

### 9.3 Relying on a receipt

A receipt carries no signature. A relying party that is shown a `quoted` receipt MUST take
the steps below. For a `rejected` receipt, steps 1 to 3 apply.

1. Hold the pricebook file named by `pricebook_digest` and verify it (section 6) against
   the key set the seller's origin serves at the time of the check.
2. Hold the request named by `request_digest`.
3. Evaluate the request against the body and check that the result's digest equals the
   receipt's digest. A party holding the receipt's bytes can instead compare them with the
   canonical bytes of the result, without parsing them; bytes that differ, even only in
   layout, do not match. A party that does parse a receipt reads it under the strict
   profile, whose size limit for a receipt is that of 9.4.
4. Check that the time of reliance (1.3) is not before `evaluated_at` and is before
   `expires_at`. A party takes that time from its own clock, except a party other than the
   seller checking a usage receipt, which takes the time of acceptance the
   seller reports (9.6). A relying party MAY allow a small clock difference; 60 seconds is
   suggested.
5. If the request carries claims, hold the evidence for each, check that its digest is the
   claim's `proof_digest`, and check that it proves the entitlement, by whatever means the
   seller's `proof` kind implies (8.4).
6. If the receipt is a usage receipt (1.3), check its prior usage as 9.6 describes. This
   applies when the request left the number out: the receipt then states `"0"`, and that is
   checked like any other value. Any other receipt skips this step.

A party that only needs to *transmit* a quote can send the request and the receipt digest.
The receipt itself can always be recomputed. Relying on it still needs the evidence for any
claim (step 5) and, for a usage receipt, the seller's figure for prior usage (step 6).

A seller that publishes a pricebook is offering to honor any `quoted` receipt computed from
it whose `evaluated_at` lies in the validity window, until that receipt's `expires_at`,
provided that its claims pass step 5, that a usage receipt passes step 6 when the seller
checks it (9.6), and that the seller has not withdrawn its pricebook with `min_serial` (5.3)
before the check; step 1 then fails with `serial_revoked`. For a `cap` the offer is the ceiling of 8.5, with the limit stated there. A
receipt that fails step 6 is outside the offer, whichever way its price differs. The
seller's exposure is bounded by `valid_until` plus `quote_ttl_seconds`. The legal force of
that offer is outside this specification.

### 9.4 Size of a receipt

A receipt repeats, for every line, each band that line used, so it can be larger than the
pricebook it was computed from. With the limits of this version the canonical form of a
receipt is always smaller than 2,097,152 bytes; an indented one can be larger. So:

* An evaluator MUST produce a receipt of any size this version allows.
* A party that parses a receipt MUST read input of up to 2,097,152 bytes and MUST refuse
  longer input (`too_large`), before parsing it. The 1,048,576-byte limit applies to every
  other document: pricebook files, key sets and requests (3.1), and `PRICEBOOK.md` (2.1).
* Receipts SHOULD be stored and sent in canonical form, which is the form evaluation
  produces. One that is not can exceed the limit and be refused.

### 9.5 Checking a receipt later

Steps 1, 2, 3 and 5 of 9.3 can be repeated at any later time, for an audit or a dispute,
by a party that still holds what they need. Steps 4 and 6 ask about the time of reliance
(1.3), so a later check does not apply them to the current time. A later check that knows
the time of reliance SHOULD apply step 4 with that time in its place:
otherwise a receipt with a backdated `evaluated_at` (12, "Old prices") goes unnoticed. It
SHOULD also repeat step 6 with the prior usage just before the receipt was accepted, not
counting the receipt itself.

The seller may have rotated its key by then (5.3). A party that expects to check a receipt
after its quote has expired SHOULD keep these together: the signed pricebook file, the key set
it verified the file with and the origin that served that key set, the request, the receipt,
the evidence for each claim, and, for a usage receipt, the time of reliance and the prior
usage step 6 used. Step 1 is then repeated with the kept key set and origin in place
of the origin's current key set.

A later check cannot see a compromise announced after the key set was kept, because this
version has no way to announce one (5.3). And a key set is not signed: the party that fetched
it adds no trust by keeping it, but a third party given a kept key set is trusting whoever
kept it. A third party that already trusts one of the seller's keys can do better where the
seller signed a pricebook with both keys at each rotation (5.3): those files, which anyone can
verify, link the key it trusts to the key that signed the receipt's pricebook, and need no
trust in the keeper.

### 9.6 Prior usage (usage profile)

This section applies only to pricebooks with the usage profile (4.9). There a graduated
price depends on the buyer's prior usage of the item (8.3), and the buyer states that number
itself. Step 6 of 9.3 checks it against the seller's record, as follows.

**Whose number, and when.** The seller's record counts: prior usage is the number 8.3
defines, summed over the `final` receipts the seller has accepted from the buyer in the
period, and a buyer or item with none has 0. It is taken at the time of reliance, the
moment the seller accepts the receipt being checked, and not at `evaluated_at`. The buyer
chooses `evaluated_at`, and step 4 lets it lie up to `quote_ttl_seconds` in the past, so a
check at `evaluated_at` would let a buyer date a quote before its recent usage.

**The check.** Evaluate the request again with the `prior_quantity` of each graduated line
set to the seller's figure for that line's item. The step passes when that evaluation quotes
every graduated line at the same `net` as the receipt does. A stated number that differs but
gives the same price passes. One that changes the price fails, whether the price would rise
or fall. So does a figure under which the evaluation is rejected, or one too large to be a
quantity (4), and either fails the receipt as a whole. So a buyer whose prior usage of an
item reaches the last finite `up_to`, or needs more than 18 digits, cannot have another
receipt that bills that item for one or more units accepted until the period ends.

**One receipt at a time.** A seller MUST check and accept a buyer's receipts one at a time:
it checks every graduated line of a receipt against the prior usage that includes every
receipt it has accepted from that buyer, and accepts or refuses the receipt as a whole
before it checks the next. Two `final` receipts quoted against the same prior usage
therefore cannot both be accepted when the first changes the price of the second. A `cap`
adds nothing when accepted (8.3); the `final` receipt that later charges its usage is
checked like any other.

**Who may rely, and when.** A seller MUST NOT accept a usage receipt unless
step 6 passes when it checks the receipt for acceptance. A relying party other than the
seller MUST NOT pay or settle on such a receipt until the seller has accepted it. Only that
acceptance is a time of reliance. A payment facilitator or other relying party learns from
the seller whether, and when, it accepted the receipt, by means outside this specification.
For that party, step 6 is the seller's report that it accepted the receipt, and step 4 is
applied with the reported time of acceptance in place of the current time.

**What is agreed elsewhere.** This version does not say how the buyer is identified or
where a billing period begins; the seller and buyer agree those outside the pricebook. A
receipt counts in the period in which the seller accepts it, and is checked against that
period's prior usage: a receipt quoted at the end of one period and accepted in the next
has to state the new period's prior usage, so the buyer quotes it again. Prior usage counts by
item id, whichever pricebook of whichever book of the origin priced the receipt, including
two whose validity windows overlap; a seller that changes what an item's unit counts SHOULD
give the item a new id. It is counted per origin. A seller that prices the same item in USD
and in USDC does so as two books of one origin (4.8), and keeps one count for both. A seller
that sells it from two origins keeps two counts, and a buyer can divide its usage between
them (12).

**What the seller controls.** The seller decides when, and in what order, it accepts a
buyer's receipts, and so the prior usage each is checked against. A buyer that quotes a
second receipt before the first is accepted may find that one of them fails; it SHOULD wait
for each acceptance before quoting the next. A buyer can always show that a receipt is the
seller's published price for the prior usage the receipt states. Whether that was its true
prior usage rests on the seller's record, which this version gives the buyer no way to
check (13). A seller with graduated items SHOULD let each buyer learn its current prior
usage, so that the buyer can state it.

## 10. Replacing a pricebook

A seller replaces a pricebook by publishing one with a higher `serial`. There is no
revocation list. A seller limits how long an old price can be used by keeping validity
windows short, and withdraws a bad one at once with `min_serial` (5.3).

Each book has its own serials (4.8). A consumer that remembers the last pricebook it accepted
from a book of an origin, as a serial and a digest, MUST apply these rules to each newly
verified pricebook of that book:

| Candidate serial | Condition | Result |
|---|---|---|
| nothing remembered | | accept: `first` |
| lower than remembered | | refuse: `serial_rollback` |
| equal | digest equal | accept: `unchanged` |
| equal | digest differs | refuse: `serial_conflict` |
| remembered + 1 | `previous` equals remembered digest | accept: `advanced` |
| remembered + 1 | `previous` differs | refuse: `previous_mismatch` |
| higher than remembered + 1 | | accept: `advanced` |

`serial_conflict` means the seller has signed two different pricebooks under one serial. A
consumer SHOULD keep both files: together they are proof of it.

A consumer that skips serials cannot check the chain between them and accepts. This version
defines no way to fetch earlier pricebooks.

## 11. Conformance

The directory `vectors/` holds the conformance vectors. They are part of this specification.
Where this text and a vector disagree, that is a defect in the specification; report it as an
issue against this specification. Until it is resolved, an implementation that gives the
vector's result conforms.

An implementation can claim one or more of these roles:

* **Evaluator**: implements sections 3, 4, 7, 8 and 9. It MUST pass every case in
  `parse.json`, `schema.json`, `evaluate.json` and `large.json`. For `evaluate.json` it MUST
  produce receipts whose canonical bytes equal the expected ones. For `large.json` it MUST
  produce receipts with the expected digest and length, and read them back under the receipt
  limit of 9.4.
* **Verifier**: implements sections 2.1, 3, 4, 5, 6 and 10. It MUST pass every case in
  `parse.json`, `schema.json`, `verify.json`, `pin.json` and `succession.json`.
* **Publisher**: produces signed files, key sets and `PRICEBOOK.md` files that a conforming
  verifier accepts, and keeps keys in its key set for as long as 5.3 requires.
* **Accepting seller** (usage profile): accepts usage receipts for a seller whose pricebooks
  have the usage profile. It keeps the record of prior usage that 8.3 defines, accepts a
  buyer's receipts one at a time, and accepts none that fails step 6 of 9.3 (9.6). It MUST
  also be an Evaluator, since step 6 is an evaluation. No vector covers the record itself.

Evaluating a request with `prior_quantity` is part of the Evaluator role, since it is pure.
Only accepting usage receipts needs state, and only a seller that uses the profile needs it.

`vectors/README.md` describes the file formats.

## 12. Security considerations

**The key set is trusted because of TLS.** A party that can serve content from the seller's
origin can publish its own keys and its own prices. This is the same trust that a JWK Set
endpoint or a `.well-known` file has anywhere else. A consumer that needs more can pin key
ids it learned out of band; the key id is a hash of the key, so a pinned id cannot be
satisfied by a different key.

**The origin check is not optional.** Without step 4 of section 6, a signature proves only
that someone signed.

**Old prices.** A validly signed pricebook stays valid until `valid_until` even after the
seller has published a replacement. A buyer that has not seen the replacement can still be
quoted from the old one. Sellers control this with short windows; consumers that keep state
control it with section 10. A relying party MUST apply step 4 of section 9.3, which stops a
buyer from choosing an `evaluated_at` in the past to revive an expired price. A seller that
published a wrong price withdraws it with `min_serial` (5.3). That reaches every party that
verifies after the key set changed, but not a party that relied on a receipt before.

**`min_serial` rides on the unsigned key set.** A party that can serve the seller's origin
can raise it and withdraw the seller's prices, but such a party can already remove the keys,
so it gains nothing. Lowering it again revives what was withdrawn, which is why a seller
MUST NOT lower it (5.3).

**The buyer picks `evaluated_at`.** It is an input, so that evaluation is reproducible. A
relying party checks it against its own clock.

**Receipts are not secret and not proof of payment.** A receipt says what an order costs. It
does not say that anyone agreed to it or paid it. Binding a receipt to a payment is the job
of the payment protocol, which can carry the receipt digest.

**Replay.** The nonce makes a request unique. Refusing to settle the same receipt digest
twice is the job of whoever settles.

**Entitlement claims are assertions.** Evaluation prices what it is told was proved. A
relying party that does not check the evidence behind a claim has not checked the discount.

**`prior_quantity` is an assertion** (usage profile). A buyer that understates prior usage under bands
whose prices rise, or overstates it under bands whose prices fall, gets a lower price.
Leaving the number out states 0. Splitting one order into several quotes against the same
prior usage, or dating a quote before recent usage, lowers the price the same way. Section
9.6 closes these for the choice of band: the number is the seller's, it is taken when the
seller accepts the receipt, and each accepted receipt counts against the next. It does not
close rounding. Each line is rounded once per receipt (8.3 step 6), so many small receipts
can cost less than one large one, down to nothing when each rounds to 0, in any pricebook. A
seller that minds sets `minimum_quantity`, which bills every line of the item for at least
that many units, or `minimum_charge`, which no line of the item nets below, discount or not
(8.4). A split across the books of one origin gains nothing, since prior usage is counted per
origin (4.8). A split across origins does: each origin keeps its own count, so a buyer of the
same item from two origins can stay in the low bands of both. The seller's control of the order of acceptance and the
buyer's inability to check the seller's count are also limits of this version (9.6).

**Resource limits.** The size, depth and count limits in sections 2, 2.1, 3, 4, 5.1, 7 and
9.4 bound the work a hostile file can cause. Section 3.1 requires them to be enforced before
doing work proportional to the input.

**Signature strictness.** Ed25519 implementations differ on which keys and signatures they
accept. A verifier that accepts what another rejects lets a seller publish a file that
verifies for one buyer and not for another. Sections 5.2 and 5.3 close the known gaps, and
`verify.json` has a case for each. An implementation built on a library that uses the
cofactored equation, or that does not check `S`, cannot conform by calling that library
alone.

**The Markdown can lie.** `PRICEBOOK.md` is unsigned prose. A person or a language model
that reads a price from it has read a claim, not the price. Consumers MUST price from the
signed file.

## 13. Not in this version

Left out on purpose, so that what is here could be made exact:

* Platform fees, commissions and splitting a payment between parties.
* Metering: how usage is counted, and any way for a buyer to check the seller's count of
  its prior usage (9.6 makes the seller's record the one that counts).
* Prior usage shared across origins (9.6 counts it per origin).
* Naming the buyer or the billing period in a request.
* Tax.
* Proration, trials, seats and committed-use contracts.
* Multiple assets in one pricebook, and currency conversion. An origin prices in several
  assets with several books (4.8).
* Negative amounts, refunds and credits.
* Stacking discounts, coupons and negotiated prices.
* Revoking one pricebook without its predecessors, and revocation lists. `min_serial`
  (5.3) withdraws every pricebook of a book below a serial.
* Profiles other than `usage` (4.9).
* Signature algorithms other than Ed25519.
* Signed receipts and signed requests.
* Bindings to particular payment protocols.
* A quote endpoint. This version defines the computation, not an API to call it.

## 14. Reason codes

The list is closed for this version. It names refusals by readers, verifiers, consumers of a
replacement and evaluators. The checks of 9.3 have no codes: a relying party that refuses a
receipt names the step that failed.

**Reading a document (3.1):** `too_large`, `invalid_utf8`, `malformed_json`,
`duplicate_key`, `non_integer_number`, `integer_out_of_range`, `invalid_string`,
`non_ascii_key`, `too_deep`.

**Reading a pin (2.1):** `too_large`, `invalid_utf8`, `pin_invalid`, `unsupported_spec`.

**Verification (6):** the reading codes, for the file and for the key set, and
`non_canonical`, `schema_invalid`, `unsupported_spec`, `origin_mismatch`, `book_mismatch`,
`digest_mismatch`, `keys_invalid`, `no_trusted_signature`, `signature_invalid`,
`serial_revoked`.

**Replacement (10):** `serial_rollback`, `serial_conflict`, `previous_mismatch`.

**Evaluation that produces no receipt (8):** `schema_invalid`, `unsupported_spec`,
`request_invalid`.

**Receipts (8, 9):** `ok`, `pricebook_mismatch`, `asset_mismatch`, `not_yet_valid`,
`expired`, `unknown_entitlement`, `duplicate_entitlement`, `unknown_item`,
`duplicate_item`, `prior_quantity_not_applicable`, `invalid_quantity`, `cap_unavailable`,
`quantity_out_of_range`, `amount_overflow`.

## 15. Worked example

The files are in `examples/acme/`. The pricebook uses the `usage` profile, and its prices are
in US cents:

* `attest.call`, graduated, per 1,000 calls: 500 for calls 1 to 1,000; 350 for calls 1,001
  to 10,000; 200 beyond.
* `sandbox.second`, per unit: 25 per 100,000 seconds, billed for at least 60 seconds.
* `priority.tx`, fixed: 25.
* Entitlement `partner`: 15% off `attest.call` and `sandbox.second`.

The request asks for 2,500 calls, 6,000 seconds and one priority transaction, and claims
`partner`. It states no prior usage, so the `attest.call` bands count from the first call,
and the receipt line says `"prior_quantity": "0"`.

| Line | Numerator | Divided by | Gross | Discount | Net |
|---|---|---|---|---|---|
| `attest.call` | 1,000 × 500 + 1,500 × 350 = 1,025,000 | 1,000 | 1,025 | 1,025 × 1,500 / 10,000 = 153.75 → 154 | 871 |
| `sandbox.second` | 6,000 × 25 = 150,000 | 100,000 | 1.5 → 2 | 2 × 1,500 / 10,000 = 0.3 → 0 | 2 |
| `priority.tx` | | | 25 | not covered | 25 |

Total: 898 cents. The receipt is `examples/acme/receipt.json`, indented there for reading;
its canonical form has the digest in `examples/acme/receipt.digest`. All three
implementations in this repository reproduce it.

## 16. References

* RFC 2119, RFC 8174: requirement key words.
* RFC 6454: the web origin concept.
* RFC 7517: JSON Web Key. RFC 7638: JWK thumbprint. RFC 8037: Ed25519 keys in JOSE.
* RFC 8032: Ed25519. ZIP 215: Ed25519 validation rules (informative).
* RFC 8259: JSON. RFC 8785: JSON Canonicalization Scheme.
* RFC 8615: well-known URIs.
* CAIP-19: asset identifiers (informative).
