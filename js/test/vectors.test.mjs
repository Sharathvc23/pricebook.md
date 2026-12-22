// Runs every conformance vector in ../vectors against the JavaScript implementation.

import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { MAX_RECEIPT_BYTES, PricebookError, canonicalize, checkSuccession, digest, evaluate, parsePin, strictParse, validatePricebook, verifyFile } from '../src/index.mjs';

const load = (name) => JSON.parse(readFileSync(new URL(`../../vectors/${name}.json`, import.meta.url), 'utf-8'));
const reasonOf = (run) => {
  try {
    run();
  } catch (error) {
    if (error instanceof PricebookError) return error.reason;
    throw error;
  }
  return null;
};

test('parse vectors', () => {
  for (const c of load('parse').cases) {
    const input = Buffer.from(c.input_b64, 'base64');
    if (c.expect.ok) {
      const out = canonicalize(strictParse(input));
      assert.equal(out.toString('base64'), c.expect.canonical_b64, c.id);
      assert.equal(digest(strictParse(input)), c.expect.digest, c.id);
      assert.equal(Buffer.compare(out, input) === 0, c.expect.is_canonical, c.id);
    } else {
      assert.equal(reasonOf(() => strictParse(input)), c.expect.reason, c.id);
    }
  }
});

test('schema vectors', () => {
  for (const c of load('schema').cases) {
    const reason = reasonOf(() => validatePricebook(c.pricebook));
    if (c.expect.ok) {
      assert.equal(reason, null, c.id);
      assert.equal(digest(c.pricebook), c.expect.pricebook_digest, c.id);
    } else {
      assert.equal(reason, c.expect.reason, c.id);
    }
  }
});

test('verify vectors', () => {
  for (const c of load('verify').cases) {
    const keys = c.keys_b64 === undefined ? c.keys : Buffer.from(c.keys_b64, 'base64');
    const result = verifyFile(Buffer.from(c.file_b64, 'base64'), keys, c.pin ?? null, c.origin ?? null, c.book ?? null);
    delete result.pricebook;
    assert.deepEqual(result, c.expect, c.id);
  }
});

test('pin vectors', () => {
  for (const c of load('pin').cases) {
    // A case gives the file as text or, where the bytes matter, as base64. Text is tried both ways.
    const inputs = c.markdown_b64 === undefined ? [c.markdown, Buffer.from(c.markdown, 'utf-8')] : [Buffer.from(c.markdown_b64, 'base64')];
    for (const input of inputs) {
      if (c.expect.ok) assert.deepEqual(parsePin(input), c.expect.pin, c.id);
      else assert.equal(reasonOf(() => parsePin(input)), c.expect.reason, c.id);
    }
  }
});

test('succession vectors', () => {
  for (const c of load('succession').cases) {
    if (c.expect.ok) assert.equal(checkSuccession(c.known, c.candidate), c.expect.result, c.id);
    else assert.equal(reasonOf(() => checkSuccession(c.known, c.candidate)), c.expect.reason, c.id);
  }
});

test('evaluate vectors', () => {
  const suite = load('evaluate');
  for (const c of suite.cases) {
    const pricebook = suite.pricebooks[c.pricebook];
    if (c.expect.error) {
      assert.equal(reasonOf(() => evaluate(pricebook, c.request)), c.expect.error, c.id);
      continue;
    }
    const receipt = evaluate(pricebook, c.request);
    assert.equal(canonicalize(receipt).toString('utf-8'), canonicalize(c.expect.receipt).toString('utf-8'), c.id);
    assert.equal(digest(receipt), c.expect.receipt_digest, c.id);
  }
});

test('large vectors: a receipt larger than the reading limit', () => {
  const large = load('large');
  for (const c of large.cases) {
    const receipt = canonicalize(evaluate(large.pricebooks[c.pricebook], c.request));
    assert.equal(receipt.length, c.expect.receipt_length, c.id);
    assert.equal(digest(strictParse(receipt, { maxBytes: MAX_RECEIPT_BYTES })), c.expect.receipt_digest, c.id);
    assert.equal(reasonOf(() => strictParse(receipt)), 'too_large', c.id);
  }
});

test('the worked example recomputes', () => {
  const read = (name) => readFileSync(new URL(`../../examples/acme/${name}`, import.meta.url));
  const pin = parsePin(read('PRICEBOOK.md'));
  const verified = verifyFile(read('pricebook.json'), read('pricebook-keys.json'), pin.digest, 'https://acme.example');
  assert.equal(verified.result, 'verified');
  const receipt = evaluate(verified.pricebook, strictParse(read('request.json')));
  assert.equal(receipt.total, '898');
  assert.equal(digest(receipt), read('receipt.digest').toString('utf-8').trim());
});

test('a discovery file larger than the size limit is refused', () => {
  assert.equal(reasonOf(() => parsePin(Buffer.alloc(1_048_577, 0x20))), 'too_large');
});

test('input larger than the size limit is refused', () => {
  assert.equal(reasonOf(() => strictParse(Buffer.alloc(1_048_577, 0x20))), 'too_large');
});
