# pricebook-md (JavaScript)

A second implementation of [pricebook.md](../README.md), spec `pricebook.md/0.2`, sharing no
code with the Python reference. Its purpose is to show that two implementations of the
specification agree on every byte. Node.js 20 or later, no dependencies.

```js
import { verifyFile, evaluate, strictParse, digest, parsePin, checkSuccession } from 'pricebook-md';
```

`npm test` runs the conformance vectors in `../vectors`.
