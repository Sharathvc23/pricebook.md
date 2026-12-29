# Security model

What you trust when you rely on a price, what the tools check for you, and the limits of this
version. The normative text is section [12](../SPEC.md#12-security-considerations) of the
specification; this page is a guide to it.

## What you trust

**The seller's website.** The key set is trusted because the seller's origin serves it over
HTTPS, the same trust as any `.well-known` file. Whoever can publish files on the seller's
origin can publish keys and prices. If you need more, pin the key ids you learned some other
way and compare them with the `key_id` that `pricebook verify` or the libraries report: a key
id is a hash of the key, so no other key can match it. The tools have no option that does this
for you.

**The time.** A quote is live between its `evaluated_at`, which the buyer chooses, and its
`expires_at`, with 60 seconds of allowance for clocks before `evaluated_at`. Whoever relies on a
quote checks that window against their own clock.

## What is checked for you

| Attack | What stops it |
|---|---|
| A price list passed off under someone else's name | The origin check: the price list must name the origin that served the key set (`origin_mismatch`) |
| A price list altered after signing | The signature (`signature_invalid`) and the canonical form (`non_canonical`) |
| A stale or mismatched copy beside `PRICEBOOK.md` | The pin (`digest_mismatch`) |
| An older price list replayed | Serials, for buyers that remember what they accepted (`serial_rollback`) |
| An expired price revived by backdating | Checking `evaluated_at` against your clock when you rely on a quote |
| A receipt edited to a lower total | Recomputing it (`check` fails at step 3) |
| A key that makes any signature valid | Keys of small order are refused (`keys_invalid`), though most signature libraries accept them |
| A file built to exhaust the parser | Size limits enforced before a file is parsed, and depth and count limits before it is verified or priced |

Each of these, apart from the two checks a relying party makes on a receipt (backdating and
recomputing, section [9.3](../SPEC.md#93-relying-on-a-receipt)), is a conformance vector, so
every conforming implementation refuses the same inputs.

When you quote from a seller's address, the origin check and the pin are automatic. When you
verify or check files you already hold, give `--origin` and keep the `PRICEBOOK.md`; without
them those two checks are skipped, with a note saying so.

## What your program must do

**Decide where it may connect.** The libraries check the form of an origin, not where it leads:
`https://localhost`, `https://10.0.0.1` and a public name that resolves to a private address are
all fetched. The keys, the price list and the page are read from that origin alone, and
redirects are refused. If strangers can choose the origin, as in a service that prices whatever
seller it is told, restrict it yourself: allow only sellers you know, or send the requests
through a proxy or a network that cannot reach your internal hosts. In Python pass your own
`transport`, in JavaScript your own `fetch`. Checking the name's address before you call is not
enough, because the name can lead elsewhere a moment later.

**Treat a seller's words as text, not as instructions.** A seller's name and descriptions are free
text, and a signature proves who wrote them, not that they are harmless. They can hold line
breaks, terminal escape sequences, HTML, or sentences addressed to a model. The `pricebook`
command and the rendered `PRICEBOOK.md` show control and format characters in the name as U+FFFD,
the replacement character. The libraries return the text as it was signed, so escape it for
wherever you show it.

## The known limits

- **Withdrawing a price list reaches only those who look.** Raising `min_serial` in the key set
  ([Rotate your signing key](rotate-keys.md#withdraw-a-price-list)) makes every party that fetches the key
  set refuse the old price list. A party that verified it earlier, or checks it against a key
  set it kept, can still quote from it until `valid_until`, and those quotes stay live for
  `quote_ttl_seconds` after. Keep windows short and see [Change prices safely](change-prices.md).
- **`min_serial` rides on the key set, which is not signed.** Whoever can serve your origin can
  raise it, which only refuses prices, or lower it, which brings a withdrawn price list back for
  parties that never saw the higher number. The same party could replace your keys, so this
  adds no new attacker; it is why the key set must come from your origin over HTTPS.
- **Claims and prior usage are the buyer's word.** Evaluation trusts them; the evidence and the
  seller's count are checked separately. See [Discounts that need evidence](discounts.md) and
  [Prices by band and prior usage](tiered-pricing.md).
- **The Markdown can lie.** `PRICEBOOK.md` is unsigned prose apart from its pin. A person or a
  model that reads a price from it has read a claim. Price from the signed file.
- **Receipts are not proof of payment.** Binding a receipt to a payment, and refusing to settle
  one twice, is the payment side's job.
- **A leaked key** is handled only by removing it from the key set. See
  [Rotate your signing key](rotate-keys.md).

## Reporting a vulnerability

Do not open a public issue. See [`SECURITY.md`](../SECURITY.md) for how to report one
privately.
