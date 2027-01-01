import assert from 'node:assert/strict';
import test from 'node:test';
import {
  MemoryReceiptStore,
  PricebookArchive,
  SPEC,
  SellerAcceptor,
  buildRequest,
  canonicalize,
  checkReceipt,
  digest,
  evaluate,
  generateKeyPair,
  signPricebook,
} from '../src/index.mjs';

const ORIGIN = 'https://sec.example';
const NOW = '2027-01-05T10:00:00Z';
const CHECK_AT = '2027-01-05T10:05:00Z';

test('prototype-key item and entitlement IDs (constructor, tostring, hasownproperty) work safely', async () => {
  const k = generateKeyPair();
  const proof = `sha256:${'e'.repeat(64)}`;
  const body = {
    spec: SPEC,
    seller: { origin: ORIGIN, name: 'Proto' },
    serial: 1,
    valid_from: '2027-01-01T00:00:00Z',
    valid_until: '2027-02-01T00:00:00Z',
    quote_ttl_seconds: 900,
    asset: { code: 'USD', scale: 2 },
    profiles: ['usage'],
    items: [
      { id: 'constructor', model: 'graduated', per: '100', minimum_quantity: '100', bands: [{ up_to: '100', amount: '500' }, { up_to: null, amount: '200' }] },
      { id: 'hasownproperty', model: 'per_unit', per: '1', amount: '10', minimum_charge: '50' },
    ],
    entitlements: [{ id: 'tostring', discount_bps: 10000, items: ['hasownproperty'], proof: 'vc' }],
  };
  const signed = signPricebook(body, k.privateJwk);
  const archive = new PricebookArchive(ORIGIN, { keys: [k.publicJwk] }, [signed]);
  const acceptor = new SellerAcceptor(archive, new MemoryReceiptStore(), {
    verifyEntitlement: async (id, pd) => id === 'tostring' && pd === proof,
  });

  // quantity=10 on constructor -> billable_quantity=100; 100% discount on hasownproperty still nets minimum_charge=50.
  const req = buildRequest(body, { constructor: 10, hasownproperty: 1 }, { claims: { tostring: proof }, evaluatedAt: NOW });
  const rec = evaluate(body, req);
  assert.equal(rec.total, '550');

  const res = await acceptor.accept(req, digest(rec), { buyerId: 'b1', period: '2027-01', now: CHECK_AT });
  assert.equal(res.accepted, true);
  assert.equal(res.total, '550');
  const usage = await acceptor.priorUsage('b1', { period: '2027-01' });
  assert.equal(usage.constructor, '100');
  assert.equal(usage.hasownproperty, '1');

  // Next quote with prior=100 succeeds.
  const req2 = buildRequest(body, { constructor: 100 }, { prior: { constructor: 100 }, evaluatedAt: NOW });
  const res2 = await acceptor.accept(req2, digest(evaluate(body, req2)), { buyerId: 'b1', period: '2027-01', now: CHECK_AT });
  assert.equal(res2.accepted, true);
  assert.equal((await acceptor.priorUsage('b1', { period: '2027-01' })).constructor, '200');
});

test('cross-buyer concurrent replay race accepts strictly once', async () => {
  const k = generateKeyPair();
  const body = {
    spec: SPEC,
    seller: { origin: ORIGIN },
    serial: 1,
    valid_from: '2027-01-01T00:00:00Z',
    valid_until: '2027-02-01T00:00:00Z',
    quote_ttl_seconds: 900,
    asset: { code: 'USD', scale: 2 },
    items: [{ id: 'api.call', model: 'per_unit', per: '1', amount: '10' }],
  };
  const archive = new PricebookArchive(ORIGIN, { keys: [k.publicJwk] }, [signPricebook(body, k.privateJwk)]);
  const acceptor = new SellerAcceptor(archive, new MemoryReceiptStore());

  const req = buildRequest(body, { 'api.call': 10 }, { evaluatedAt: NOW });
  const recDigest = digest(evaluate(body, req));
  const buyers = Array.from({ length: 8 }, (_, i) => `buyer-${i}`);

  const results = await Promise.all(buyers.map((buyerId) => acceptor.accept(req, recDigest, { buyerId, now: CHECK_AT })));
  assert.equal(results.filter((r) => r.accepted).length, 1);
  assert.equal(results.filter((r) => !r.accepted && r.reason === 'already_accepted').length, 7);
});

test('forged, expired, and revoked receipts never invoke async entitlement callback', async () => {
  const k = generateKeyPair();
  const proof = `sha256:${'f'.repeat(64)}`;
  const body = {
    spec: SPEC,
    seller: { origin: ORIGIN },
    serial: 1,
    valid_from: '2027-01-01T00:00:00Z',
    valid_until: '2027-02-01T00:00:00Z',
    quote_ttl_seconds: 900,
    asset: { code: 'USD', scale: 2 },
    items: [{ id: 'api.call', model: 'per_unit', per: '1', amount: '10' }],
    entitlements: [{ id: 'partner', discount_bps: 1000, items: ['api.call'], proof: 'vc' }],
  };
  const archive = new PricebookArchive(ORIGIN, { keys: [k.publicJwk] }, [signPricebook(body, k.privateJwk)]);
  let calls = 0;
  const acceptor = new SellerAcceptor(archive, new MemoryReceiptStore(), {
    verifyEntitlement: async () => {
      calls += 1;
      return true;
    },
  });

  const req = buildRequest(body, { 'api.call': 10 }, { claims: { partner: proof }, evaluatedAt: NOW });
  const recDigest = digest(evaluate(body, req));

  const forged = await acceptor.accept(req, `sha256:${'0'.repeat(64)}`, { now: CHECK_AT });
  assert.equal(forged.failed_step, 3);
  assert.equal(calls, 0);

  const expired = await acceptor.accept(req, recDigest, { now: '2027-01-05T11:00:00Z' });
  assert.equal(expired.failed_step, 4);
  assert.equal(calls, 0);

  archive.setKeys({ keys: [k.publicJwk], min_serial: { default: 2 } });
  const revoked = await acceptor.accept(req, recDigest, { now: CHECK_AT });
  assert.equal(revoked.failed_step, 1);
  assert.equal(calls, 0);

  archive.setKeys({ keys: [k.publicJwk] });
  const ok = await acceptor.accept(req, recDigest, { now: CHECK_AT });
  assert.equal(ok.accepted, true);
  assert.equal(calls, 1);
});

test('key compromise removal and year-9999 expires_at work cleanly', async () => {
  const kOld = generateKeyPair();
  const kNew = generateKeyPair();
  const b1 = {
    spec: SPEC,
    seller: { origin: ORIGIN },
    serial: 1,
    valid_from: '9998-01-01T00:00:00Z',
    valid_until: '9998-12-31T23:59:59Z',
    quote_ttl_seconds: 2_592_000,
    asset: { code: 'USD', scale: 2 },
    items: [{ id: 'api.call', model: 'per_unit', per: '1', amount: '10' }],
  };
  const b2 = { ...b1, serial: 2, previous: digest(b1) };
  const s1 = signPricebook(b1, kOld.privateJwk);
  const s2 = signPricebook(b2, kNew.privateJwk, kOld.privateJwk);

  const archive = new PricebookArchive(ORIGIN, { keys: [kNew.publicJwk, kOld.publicJwk] }, [s1, s2]);
  const acceptor = new SellerAcceptor(archive);

  // Remove compromised kOld.
  archive.setKeys({ keys: [kNew.publicJwk] });
  const r1 = buildRequest(b1, { 'api.call': 1 }, { evaluatedAt: '9998-12-31T23:59:58Z' });
  const res1 = await acceptor.accept(r1, digest(evaluate(b1, r1)), { now: '9998-12-31T23:59:58Z' });
  assert.equal(res1.accepted, false);
  assert.equal(res1.reason, 'no_trusted_signature');

  // Dual-signed b2 survives and year-9999 expires_at holds when live.
  const r2 = buildRequest(b2, { 'api.call': 1 }, { evaluatedAt: '9998-12-31T23:59:58Z' });
  const rec2 = evaluate(b2, r2);
  assert.equal(rec2.expires_at, '9999-01-30T23:59:58Z');
  const chk = checkReceipt(s2, { keys: [kNew.publicJwk] }, r2, canonicalize(rec2), { origin: ORIGIN, now: '9998-12-31T23:59:58Z' });
  assert.equal(chk.result, 'holds');
  assert.equal((await acceptor.accept(r2, digest(rec2), { now: '9998-12-31T23:59:58Z' })).accepted, true);

  // Duplicate-key hostile JSON request fails at step 2.
  const dup = Buffer.from('{"spec":"pricebook.md/0.2","spec":"pricebook.md/0.2"}');
  const bad = await acceptor.accept(dup, `sha256:${'0'.repeat(64)}`, { now: '9998-12-31T23:59:58Z' });
  assert.equal(bad.accepted, false);
  assert.equal(bad.failed_step, 2);
  assert.equal(bad.reason, 'duplicate_key');
});
