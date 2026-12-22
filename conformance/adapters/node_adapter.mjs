// Conformance adapter for the JavaScript implementation in ../../js.
//
// Run it with: python3 conformance/run.py -- node conformance/adapters/node_adapter.mjs
//
// It is also a template: each op decodes its inputs, calls the implementation, and turns
// the result or the refusal into one line of JSON. conformance/README.md defines every op.

import { createInterface } from 'node:readline';
import {
  MAX_BYTES, MAX_RECEIPT_BYTES, PricebookError, SPEC, canonicalize, checkSuccession, digest,
  evaluate, parsePin, strictParse, validatePricebook, verifyFile,
} from '../../js/src/index.mjs';

const unb64 = (text) => Buffer.from(text, 'base64');
const b64 = (bytes) => Buffer.from(bytes).toString('base64');

function handle(req) {
  switch (req.op) {
    case 'hello':
      return { name: 'pricebook-md (JavaScript)', spec: SPEC };
    case 'parse': {
      const value = strictParse(unb64(req.bytes_b64), { maxBytes: req.limit === 'receipt' ? MAX_RECEIPT_BYTES : MAX_BYTES });
      return { ok: true, canonical_b64: b64(canonicalize(value)), digest: digest(value) };
    }
    case 'validate':
      validatePricebook(req.pricebook);
      return { ok: true, pricebook_digest: digest(req.pricebook) };
    case 'verify': {
      const keys = req.keys_b64 === undefined ? req.keys : unb64(req.keys_b64);
      const result = verifyFile(unb64(req.file_b64), keys, req.pin ?? null, req.origin ?? null, req.book ?? null);
      if (result.result !== 'verified') return { ok: false, reason: result.reason };
      return { ok: true, pricebook_digest: result.pricebook_digest, key_id: result.key_id };
    }
    case 'pin': {
      const pin = parsePin(unb64(req.markdown_b64));
      return { ok: true, url: pin.url, digest: pin.digest };
    }
    case 'succession':
      return { ok: true, result: checkSuccession(req.known, req.candidate) };
    case 'evaluate':
      return { ok: true, receipt_b64: b64(canonicalize(evaluate(req.pricebook, req.request))) };
    default:
      return { unsupported: true };
  }
}

for await (const line of createInterface({ input: process.stdin, crlfDelay: Infinity })) {
  let reply;
  try {
    reply = handle(JSON.parse(line));
  } catch (error) {
    if (!(error instanceof PricebookError)) throw error;
    reply = { ok: false, reason: error.reason, detail: error.detail };
  }
  process.stdout.write(JSON.stringify(reply) + '\n');
}
