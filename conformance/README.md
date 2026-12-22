# Conformance runner

`run.py` runs the conformance vectors in [`../vectors`](../vectors) against any
implementation of pricebook.md, in any language, and says which roles of SPEC.md section 11
it meets. You write a small adapter; the runner does the rest.

```sh
python3 conformance/run.py -- ./my-adapter
```

```
pricebook.md conformance for my-impl 0.3 (pricebook.md/0.2)

  parse.json         35/35   section 3
  schema.json        92/92   section 4
  verify.json        79/79   sections 5 and 6
  pin.json           29/29   section 2.1
  succession.json     8/8    section 10
  evaluate.json     123/125  sections 7 to 9, 2 failed
  large.json          1/1    section 9.4

Failures (2):

  evaluate/graduated-tie-rounds-up
    1 call = 500 / 1,000 = 0.5 cents. A tie rounds up to 1.
    the receipt differs: .lines[0].gross is "0", expected "1"
  ...

Roles (SPEC.md section 11):
  Evaluator  fail         needs parse, schema, evaluate, large
  Verifier   pass         needs parse, schema, verify, pin, succession

367/369 cases passed
```

The runner needs Python 3.9 or later and nothing else. It does not use any pricebook.md
implementation, so it judges yours by the vectors alone.

## Options

| Option | Meaning |
|---|---|
| `--role evaluator`, `--role verifier` | Run only the suites that role needs, and fail if the adapter leaves any of them unsupported |
| `--suite NAME` | Run one suite: `parse`, `schema`, `verify`, `pin`, `succession`, `evaluate`, `large` |
| `--case PATTERN` | Run only cases whose id contains `PATTERN` (or matches it, if it has `*`, `?` or `[`) |
| `--timeout SECONDS` | How long to wait for each reply; 30 by default |
| `--show N` | How many failures to print; 20 by default |
| `--json` | Print the whole report as JSON, every case with its status and message |
| `--vectors DIR` | Use another copy of the vectors |

`--suite`, `--role` and `--case` can be repeated; `--suite` and `--role` cannot be given
together. Exit status: 0 when no case failed and, with `--role`, the role is fully supported (a
case the adapter answers `unsupported` is not a failure); 1 when anything failed; 2 when the run
could not happen: a bad command line, vector files that could not be read, an adapter that would
not start or answered `hello` wrongly, or one that had to be restarted more than 20 times.

## Writing an adapter

An adapter is a program that reads one JSON object per line on standard input and writes
one JSON object per line on standard output, one reply for each request, in order. It
should flush after each reply. It runs for the whole session; the runner restarts it if it
exits or stops answering, and counts the case that was running as failed. Standard error is
free for logging; the runner shows its last lines when the adapter dies.

Three working adapters are in this repository and are the quickest way to start:
[`adapters/python_adapter.py`](adapters/python_adapter.py),
[`adapters/node_adapter.mjs`](adapters/node_adapter.mjs) and
[`../go/cmd/adapter`](../go/cmd/adapter/main.go). Each is under 150 lines.

### Reading requests

Every request has `op`, and all but `hello` have `id`, the vector's id, for your logs. Byte
inputs are base64 (standard alphabet, with padding) in members ending `_b64`. Every other
value is plain JSON that any JSON parser reads exactly: the vectors hold no fractions, no
integers beyond 2^53 - 1 and no repeated keys, and the runner refuses vector files that do.
Requests are written in ASCII, with `\u` escapes for anything else. One request can be a few
megabytes long (`large.json`), so read lines without a length limit.

Read requests with an ordinary JSON parser, not your implementation's strict one: the
request is the runner's message to you, not a pricebook.md document. Where the bytes are
the thing being tested, they arrive in base64 and you hand them to your implementation as
bytes.

### Replying

Most ops either succeed or refuse:

* Success: `{"ok": true, ...}` with the members the op lists.
* Refusal: `{"ok": false, "reason": "<code>"}`, where the code is from SPEC.md section 14.
  You may add `"detail"`; it is shown when the case fails.
* `{"unsupported": true}` for an op your implementation does not do. The cases that need it
  are counted as unsupported, not failed, and no role that needs them is claimed.

### The ops

| `op` | Request members | Reply on success | Spec |
|---|---|---|---|
| `hello` | `spec` | `{"name", "spec"}`, with `spec` the version you implement; `name` is shown in the report | |
| `parse` | `bytes_b64`, `limit` | `canonical_b64`, the canonical form (RFC 8785), and `digest` | 3 |
| `validate` | `pricebook`, a body | `pricebook_digest` | 4 |
| `verify` | `file_b64`; `keys` (a JWK Set as JSON) or `keys_b64` (its bytes); optional `pin`, `origin` and `book` | `pricebook_digest`, `key_id` | 5, 6 |
| `pin` | `markdown_b64`, the bytes of a `PRICEBOOK.md` | `url`, `digest` | 2.1 |
| `succession` | `known` (`null` or `{"serial", "digest"}`), `candidate` (a body) | `result`: `first`, `unchanged` or `advanced` | 10 |
| `evaluate` | `pricebook` (a body), `request` | `receipt_b64`, the receipt in canonical form | 7 to 9 |

Notes:

* `parse`: `limit` is `document` (the 1,048,576-byte limit of section 3.1) or `receipt`
  (the 2,097,152-byte limit of section 9.4).
* `evaluate`: a receipt whose `outcome` is `rejected` is a success, so reply `ok: true` with
  it. Reply `ok: false` only when evaluation produces no receipt at all (section 7, and the
  `error` cases in `evaluate.json`). The receipt is compared byte for byte by its digest, so
  it must be canonical; a receipt with the right content in another layout fails with a
  message saying so.
* `succession`: the candidate is a body that has not been validated. Validate it first, as
  a verifier would, and refuse with that reason if it fails.
* `large.json` sends `evaluate`, then `parse` of the receipt you returned with
  `limit: "receipt"` (it must be accepted), then with `limit: "document"` (it must be refused
  with `too_large`).

## What passing means

Passing every suite a role needs is what SPEC.md section 11 requires of that role, and the
report says so. It is not a certificate: the vectors cover the cases someone thought of.
The repository also runs `tools/fuzz_diff.py`, which compares implementations on random
inputs. If you find an input where a conforming implementation and the specification
disagree, that is a defect in the specification; please report it with the input.
