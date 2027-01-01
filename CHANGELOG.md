# Changelog

Each version of the format is a `spec` string. Implementations refuse a version they do not
know, so a new version is never half understood. Drafts before 1.0 may break compatibility.

## Unreleased

Fixes to the Python and JavaScript packages. The format does not change: no schema, signed byte,
reason code or vector does, and every price list that was valid still is. The Go package has none
of the code concerned.

- **A slow or broken server is a `FetchError`, in bounded time.** The Python `timeout` was the wait
  for the next byte, so a server sending one byte at a time could hold a buyer without end, and
  JavaScript set no limit of its own. Now each file has 10 seconds to arrive whole, from connecting to its
  last byte: `https_transport(timeout=)` in Python, and a new `timeout` option, in milliseconds, of
  `fetchPricebook` and `fetchQuote`. If you fetch over a link slower than that, raise it. A
  JavaScript `fetch` you pass in is now given a `signal`. An answer that is not HTTP, or is cut
  short, was an `http.client` exception, a `TypeError`, or a refusal of the part that arrived; it
  is a `FetchError` too.
- **A seller's name cannot forge what is printed.** `quote --explain`, `build`, `render_receipt`
  and the rendered `PRICEBOOK.md` wrote the name as it was signed, so a line break or a terminal
  escape in it could add a false total or hide the real one. Control and format characters and
  line separators in it are now shown as U+FFFD, the replacement character, as they are in the
  details of a refusal. This is a change to rendering only: the schema still accepts such a name,
  its signature and digest verify as before, and the libraries return it unchanged.
- **`pricebook keygen` refuses a `--public` file that exists.** It replaced it, which in a published
  key set removed the keys current quotes depend on. Nothing is written when it refuses. To
  add a key to a published set, use `pricebook build`.
- `pricebook lint` reports deeply nested JSON as `too_deep`, a time in `pricebook.toml` that falls
  outside the years 1 to 9999 in UTC is a source error, and a damaged `--state` entry is named.
  Each was a traceback, except a `null` state entry, which was taken for a first visit.
- The documentation says that private and loopback addresses are not blocked, and what a program
  that lets strangers choose the origin must do.

## pricebook.md/0.2 (draft)

Five changes from review of 0.1. A 0.1 pricebook is refused as `unsupported_spec`.

- **Withdrawing a pricebook.** A key set may carry `min_serial`, the lowest serial of each book
  still in force. A validly signed pricebook below it is refused with the new code
  `serial_revoked`. A seller withdraws a wrong price by publishing a replacement and raising
  the number, which reaches every party that fetches the key set (section 5.3).
- **Prior usage is a profile.** Graduated bands count from zero in each request unless the
  pricebook lists the `usage` profile. Only then may a request state `prior_quantity`, and only
  then does a receipt carry it and does section 9.6 apply. A request that states it to a
  pricebook without the profile is rejected with `prior_quantity_not_applicable` (sections 4.9,
  8.3 and 9.6).
- **Books.** One origin can publish several pricebooks, for example one per asset. A body may
  name its `book`; the default book stays at `/.well-known/pricebook.json` and book `b` is at
  `/.well-known/pricebook/b.json`. Serials are counted per book, one key set serves them all,
  and a pricebook fetched as one book that names another is refused with the new code
  `book_mismatch` (sections 2, 4.8 and 6).
- **The minimum charge holds after the discount.** A discount never takes a line below its
  item's `minimum_charge`, so splitting an order cannot net less than the minimum on each part
  (section 8.4). Rounding is unchanged.
- **Key rotation.** A seller rotating keys should publish one pricebook signed by both the old
  and the new key. `pricebook build --also-key` does this (section 5.3).

Also: 369 conformance vectors, 244 of them inputs that must be refused; the packages are
0.2.0; the sample seller is re-signed as serial 2 with a new key.

## pricebook.md/0.1 (draft)

The first public draft.

- The specification: signed price lists, their key set and `PRICEBOOK.md` pin, quote requests,
  evaluation with integers only, and receipts that anyone can recompute.
- 329 conformance vectors, 218 of them inputs that must be refused, and a conformance runner
  for implementations in any language.
- Three implementations that agree byte for byte: Python with the `pricebook` command,
  JavaScript for Node.js, and an independent implementation in Go.
- The Python package, `pricebook-md` 0.1.0, for Python 3.11 to 3.13.
- Documentation in `docs/`, whose examples CI runs as written, and a sample seller at
  `https://www.pricebook.md`.
