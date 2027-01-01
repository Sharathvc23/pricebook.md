# Seller server example

A minimal, zero-dependency seller backend built on `PricebookArchive`, `SellerAcceptor`, and
`pricebook.http.make_wsgi_app`. It serves the static files from a `pricebook build` folder
alongside two endpoints:

- `POST /orders` — verifies and accepts a buyer's quote request + `receipt_digest` (or full
  receipt), stops replayed digests (`409 Conflict`), and tracks per-buyer `billable_quantity`
  for the `usage` profile.
- `GET /usage` — returns the buyer's recorded prior usage for the current billing period.

## Try it

Run the in-process buyer-to-seller check against [`examples/sample-seller/site`](../sample-seller/site):

```console
python3 examples/seller-server/server.py --self-test
```

Or start the HTTP server locally:

```console
python3 examples/seller-server/server.py --origin https://www.pricebook.md --site examples/sample-seller/site --port 8080
```

See [Accept receipts in your backend](../../docs/accept.md) for the full Python, JavaScript
and Go server guide.
