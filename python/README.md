# pricebook-md (Python)

Reference implementation of [pricebook.md](../README.md), spec `pricebook.md/0.1`, and the
`pricebook` command. Python 3.11 or later.

```sh
pip install -e .
pricebook --help
```

Start with [`../QUICKSTART.md`](../QUICKSTART.md).

| Module | What |
|---|---|
| `pricebook` | `verify_file`, `evaluate`, `build_request`, `check_prior_usage`, `check_succession`, `parse_pin`, canonical JSON. Works on bytes you hold; opens no socket. |
| `pricebook.fetch` | `fetch_pricebook` and `fetch_quote`: fetch from a seller's origin, verify, price. The only network code, and opt-in. |
| `pricebook.source` | `pricebook.toml`, the hand-written source that `pricebook build` compiles. A convenience, not part of the standard. |
| `pricebook.reasons` | What each reason code means and what to do about it. |

Evaluation, parsing and canonicalization use only the standard library. Signing and signature
verification use the `cryptography` package, which is installed with this one.
