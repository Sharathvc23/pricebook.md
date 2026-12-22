# Changelog

Each version of the format is a `spec` string. Implementations refuse a version they do not
know, so a new version is never half understood. Drafts before 1.0 may break compatibility.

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
