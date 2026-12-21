# Give your agent a quote tool

A language model should never be the source of a price. Give it a tool that fetches the
seller's signed price list, prices the order, and hands back the result together with the
receipt that proves it. The model then repeats a number it can point to, and a person or
another program can check it.

## The tool

Any framework that takes a function and a JSON Schema for its input can use this. The function:

```python
from pathlib import Path

from pricebook import PricebookError, ToolError, canonicalize
from pricebook.fetch import fetch_quote


def get_quote(seller: str, items: dict[str, int], keep_in: str = "quotes") -> dict:
    """Price an order from a seller's signed price list. Returns what to tell the user."""
    try:
        quote = fetch_quote(seller, items)
    except (PricebookError, ToolError) as error:  # refused, unreachable, or not an origin
        return {"ok": False, "error": str(error)}
    if not quote.ok:
        return {"ok": False, "refused": quote.reason}
    # Keep the five files, so that anyone can check this quote later.
    folder = Path(keep_in) / quote.receipt_digest.removeprefix("sha256:")[:16]
    folder.mkdir(parents=True, exist_ok=True)
    files = {
        "pricebook.json": quote.fetched.file,
        "pricebook-keys.json": quote.fetched.keys,
        "request.json": canonicalize(quote.request),
        "receipt.json": canonicalize(quote.receipt),
    }
    if quote.fetched.page is not None:
        files["PRICEBOOK.md"] = quote.fetched.page
    for name, data in files.items():
        (folder / name).write_bytes(data)
    return {
        "ok": True,
        "total": quote.total_text,
        "mode": quote.receipt["mode"],
        "good_until": quote.receipt["expires_at"],
        "receipt_digest": quote.receipt_digest,
        "saved_in": str(folder),
    }


print(get_quote("https://pricebook.stellarminds.ai", {"api.call": 2500}))
```

The input schema to give the model:

```json
{
  "name": "get_quote",
  "description": "Get a checked price for an order from a seller that publishes a signed price list (pricebook.md). Use the returned total; never compute or guess a price yourself.",
  "input_schema": {
    "type": "object",
    "properties": {
      "seller": { "type": "string", "description": "The seller's origin, such as https://pricebook.stellarminds.ai" },
      "items": {
        "type": "object",
        "description": "Item id to quantity, such as {\"api.call\": 2500}",
        "additionalProperties": { "type": "integer", "minimum": 1 }
      }
    },
    "required": ["seller", "items"]
  }
}
```

The folder holds the same five files as `pricebook quote --save`, so `pricebook check` reads
it. Receipts are written in canonical form, the exact bytes evaluation produces.

## Rules worth giving the model

- Quote before you commit to anything, and quote again if the quote has expired.
- Tell the user the `total` and the `good_until` time exactly as the tool returned them.
- If the tool refuses, say why and stop. Do not fall back to a price from a web page, from
  `PRICEBOOK.md` or from memory: the Markdown is a summary, not the price.
- Ask before paying. A quote is a price, not an agreement and not a payment.

## Check it later

Each quote is saved in its own folder, named by the start of its receipt fingerprint. Check one
with the folder's path:

```console
pricebook check quotes/<folder> --origin https://pricebook.stellarminds.ai
```

Send `receipt_digest` with the payment or the order, so the other side can find and check the
same receipt.

## In JavaScript

The same call is `fetchQuote(seller, items)`, and the result has `ok`, `total`, `receipt`,
`request`, `receiptDigest` and `fetched.file` and `fetched.keys`. See [Libraries](libraries.md).

## Next

- [Check a receipt someone hands you](check.md)
- [Libraries](libraries.md)
