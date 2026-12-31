import assert from 'node:assert/strict';
import { randomBytes } from 'node:crypto';
import test from 'node:test';
import { SPEC, digest, generateKeyPair, parsePin, renderPin, signPricebook, verifyFile } from '../src/index.mjs';

const ORIGIN = 'https://seller.example';

function makeBody(extra = {}) {
  return {
    spec: SPEC,
    seller: { origin: ORIGIN, name: 'Seller' },
    serial: 1,
    valid_from: '2027-01-01T00:00:00Z',
    valid_until: '2027-02-01T00:00:00Z',
    quote_ttl_seconds: 900,
    asset: { code: 'USD', scale: 2 },
    items: [{ id: 'api.call', model: 'per_unit', per: '10', amount: '5', unit: 'call' }],
    ...extra,
  };
}

test('generateKeyPair and signPricebook produce a canonical file that verifies', () => {
  const k1 = generateKeyPair();
  const body = makeBody();
  const signed = signPricebook(body, k1.privateJwk);
  const pin = parsePin(renderPin(body, `${ORIGIN}/.well-known/pricebook.json`));
  const res = verifyFile(signed, { keys: [k1.publicJwk] }, pin.digest, ORIGIN, 'default');
  assert.equal(res.result, 'verified');
  assert.equal(res.key_id, k1.keyId);
  assert.equal(res.pricebook_digest, digest(body));
});

test('signPricebook supports dual-signed rotation and raw 32-byte seeds', () => {
  const k1 = generateKeyPair();
  const k2 = generateKeyPair();
  const body = makeBody();
  const dual = signPricebook(body, k2.privateJwk, k1.privateJwk);
  assert.equal(verifyFile(dual, { keys: [k1.publicJwk] }, null, ORIGIN).key_id, k1.keyId);
  assert.equal(verifyFile(dual, { keys: [k2.publicJwk] }, null, ORIGIN).key_id, k2.keyId);

  const seed = randomBytes(32);
  const signedFromSeed = signPricebook(body, seed);
  // Extract pubkey by passing private JWK? Instead verify signature structure & canonicality.
  const parsed = JSON.parse(signedFromSeed.toString('utf8'));
  assert.equal(parsed.signatures.length, 1);
  assert.equal(parsed.signatures[0].alg, 'Ed25519');
});
