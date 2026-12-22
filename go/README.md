# pricebook.md (Go)

A third implementation of [pricebook.md](../README.md), spec `pricebook.md/0.2`. Go 1.24 or
later, standard library only.

## Why it exists

A format is only as exact as its text. This implementation was written independently, from
`SPEC.md` and the conformance vectors, so that it tests the specification rather than another
implementation. It passes every vector, and on random inputs it computes the same results as
the Python and JavaScript implementations, byte for byte.

## Use

```go
import pricebook "github.com/Sharathvc23/pricebook.md/go"
```

```sh
go test ./...
go run ./cmd/vectors            # runs ../vectors, exits 1 on any failure
```

Go's `crypto/ed25519` checks the signature equation and the range of `S`. The rules of
sections 5.2 and 5.3 that it does not enforce (small-order `R`, and public keys that are
non-canonical or of small order) are added in `edwards.go` and `verify.go`, which also refuse a
key that is off the curve when the key set is read, rather than when a signature is checked.
