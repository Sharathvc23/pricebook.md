# pricebook-md (JavaScript)

A second implementation of [pricebook.md](../README.md), spec `pricebook.md/0.2`, sharing no
code with the Python reference. Node.js 20 or later, zero dependencies, with TypeScript
declarations (`src/index.d.ts`).

```js
import {
  verifyFile, evaluate, strictParse, digest, parsePin, checkSuccession,
  generateKeyPair, signPricebook, checkReceipt, PricebookArchive, SellerAcceptor,
  createSellerHandler, createNodeHandler,
} from 'pricebook-md';
```

`npm test` runs the conformance vectors in `../vectors` and the unit/server/HTTP tests.
