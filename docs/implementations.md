# Implementations and conformance

pricebook.md is defined by its [specification](../SPEC.md) and by 329 conformance vectors: an
input, and the exact output or refusal it must produce. Any implementation that passes them
computes the same receipts as every other, byte for byte.

## The three implementations

| Implementation | Language | Vectors | Notes |
|---|---|---|---|
| [`python/`](../python/) | Python 3.11+ | 329 / 329 | The reference implementation, and the `pricebook` command |
| [`js/`](../js/) | JavaScript, Node.js 20+ | 329 / 329 | Shares no code with the Python one |
| [`go/`](../go/) | Go 1.24+ | 329 / 329 | An independent implementation, written from the specification |

CI runs every vector against all three on every change, and also feeds them random price lists,
requests and damaged files and fails on any difference between them.

The Go implementation is the check on the text. Its author was given only the specification
and the vector inputs, so where the text left a choice open, it showed. Each of those places is
now settled in the text and pinned by a vector. [`go/README.md`](../go/README.md) tells the
story.

## Run the vectors against your own

Write a small adapter: a program that reads one JSON request per line on standard input and
writes one reply per line. Then run:

```console
python3 conformance/run.py -- ./your-adapter
```

This is the JavaScript implementation's run, through its adapter:

```text
pricebook.md conformance for pricebook-md (JavaScript reference) (pricebook.md/0.1)

  parse.json         35/35   section 3
  schema.json        78/78   section 4
  verify.json        59/59   sections 5 and 6
  pin.json           29/29   section 2.1
  succession.json     8/8    section 10
  evaluate.json     119/119  sections 7 to 9
  large.json          1/1    section 9.4

Roles (SPEC.md section 11):
  Evaluator  pass         needs parse, schema, evaluate, large
  Verifier   pass         needs parse, schema, verify, pin, succession

329/329 cases passed
```

The runner needs only Python 3.9 and uses no pricebook.md code, so it judges yours by the
vectors alone. [`conformance/README.md`](../conformance/README.md) defines the seven requests,
and three working adapters, one per implementation, are there to copy. Each is under 150
lines. [`vectors/README.md`](../vectors/README.md) describes the vector files themselves.

## Roles

An implementation need not do everything. Section [11](../SPEC.md#11-conformance) defines two
roles, and the runner reports which you meet:

- An **evaluator** prices requests and produces receipts.
- A **verifier** checks signed price lists, pins and serials.

## Found a disagreement?

If your implementation and a vector disagree and you think the vector is wrong, open an issue
on [GitHub](https://github.com/Sharathvc23/pricebook.md/issues) with the input. A case where a
careful reading of the text allows two answers is a defect in the specification, and the most
useful report this project can get.

## Listing yours

Open an issue titled "Implementation: <name>" with a link and your runner report, and it will
be added to this page and to the [showcase](https://pricebook.stellarminds.ai/showcase/).

## Next

- [Libraries](libraries.md)
- [Specification](../SPEC.md)
