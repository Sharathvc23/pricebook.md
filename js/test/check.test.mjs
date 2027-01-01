import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import {
  PricebookError,
  ToolError,
  buildRequest,
  canonicalize,
  checkPriorUsage,
  checkReceipt,
  evaluate,
  parsePin,
  strictParse,
} from '../src/index.mjs';

const ACME = join(dirname(fileURLToPath(import.meta.url)), '..', '..', 'examples', 'acme');
const ORIGIN = 'https://acme.example';
const LIVE_AT = '2027-01-05T18:20:00Z';

function loadAcme() {
  return {
    pb: readFileSync(join(ACME, 'pricebook.json')),
    keys: readFileSync(join(ACME, 'pricebook-keys.json')),
    req: readFileSync(join(ACME, 'request.json')),
    rec: readFileSync(join(ACME, 'receipt.json')),
    recDigest: readFileSync(join(ACME, 'receipt.digest'), 'utf8').trim(),
    pin: parsePin(readFileSync(join(ACME, 'PRICEBOOK.md'))).digest,
  };
}

test('checkReceipt accepts bytes, parsed object, or sha256 digest string', () => {
  const { pb, keys, req, rec, recDigest, pin } = loadAcme();
  for (const claimed of [rec, JSON.parse(rec.toString('utf8')), recDigest]) {
    const out = checkReceipt(pb, keys, req, claimed, { origin: ORIGIN, pin, now: LIVE_AT });
    assert.equal(out.result, 'incomplete');
    assert.equal(out.recomputes, true);
    assert.equal(out.live, true);
    assert.equal(out.receipt_digest, recDigest);
    assert.equal(out.total, '898');
    assert.deepEqual(
      out.outstanding.map((e) => e.check),
      ['entitlement_evidence', 'prior_usage'],
    );
  }
});

test('checkReceipt holds when entitlement and prior usage both pass', () => {
  const { pb, keys, req, recDigest, pin } = loadAcme();
  const out = checkReceipt(pb, keys, req, recDigest, {
    origin: ORIGIN,
    pin,
    now: LIVE_AT,
    prior: { 'attest.call': 0 },
    verifyEntitlement: (id, proof, def) => id === 'partner' && proof.startsWith('sha256:') && def.discount_bps === 1500,
  });
  assert.equal(out.result, 'holds');
  assert.deepEqual(out.outstanding, []);
  assert.equal(out.entitlements[0].passes, true);
  assert.equal(out.prior_usage[0].passes, true);
});

test('checkReceipt reports failed steps 1, 3, 4, 5, 6 accurately', () => {
  const { pb, keys, req, rec, recDigest, pin } = loadAcme();

  const s1 = checkReceipt(pb, keys, req, rec, { origin: 'https://other.example', pin, now: LIVE_AT });
  assert.deepEqual(s1, { result: 'failed', failed_step: 1, reason: 'origin_mismatch' });

  const revokedKeys = { ...JSON.parse(keys.toString('utf8')), min_serial: { default: 2 } };
  const s1Rev = checkReceipt(pb, revokedKeys, req, rec, { origin: ORIGIN, pin, now: LIVE_AT });
  assert.deepEqual(s1Rev, { result: 'failed', failed_step: 1, reason: 'serial_revoked' });

  const s3 = checkReceipt(pb, keys, req, `sha256:${'0'.repeat(64)}`, { origin: ORIGIN, pin, now: LIVE_AT });
  assert.equal(s3.result, 'failed');
  assert.equal(s3.failed_step, 3);

  const s4 = checkReceipt(pb, keys, req, rec, { origin: ORIGIN, pin, now: '2027-01-05T18:25:00Z' });
  assert.equal(s4.result, 'failed');
  assert.equal(s4.failed_step, 4);

  const hist = checkReceipt(pb, keys, req, rec, { origin: ORIGIN, pin, historical: true });
  assert.equal(hist.result, 'incomplete');
  assert.equal(hist.live, null);

  const s5 = checkReceipt(pb, keys, req, recDigest, {
    origin: ORIGIN,
    pin,
    now: LIVE_AT,
    prior: { 'attest.call': 0 },
    verifyEntitlement: () => false,
  });
  assert.equal(s5.result, 'failed');
  assert.equal(s5.failed_step, 5);

  const s6 = checkReceipt(pb, keys, req, recDigest, {
    origin: ORIGIN,
    pin,
    now: LIVE_AT,
    prior: { 'attest.call': 5000 },
    verifyEntitlement: () => true,
  });
  assert.equal(s6.result, 'failed');
  assert.equal(s6.failed_step, 6);
  assert.equal(s6.prior_usage[0].passes, false);
});

test('checkPriorUsage validates inputs and handles rejected receipts', () => {
  const { pb, keys, req, rec } = loadAcme();
  const body = strictParse(pb).pricebook;
  const reqObj = strictParse(req);
  const recObj = strictParse(rec);
  assert.throws(() => checkPriorUsage(body, reqObj, recObj, { 'sandbox.second': 0 }), ToolError);
  assert.throws(() => checkPriorUsage(body, reqObj, recObj, { 'attest.call': '-1' }), ToolError);
  assert.throws(() => checkReceipt(pb, keys, { spec: 'pricebook.md/0.2' }, rec, { origin: ORIGIN }), PricebookError);

  const expiredReq = buildRequest(body, { 'priority.tx': 1 }, { evaluatedAt: '2027-02-01T00:00:00Z' });
  const expiredRec = evaluate(body, expiredReq);
  const ok = checkReceipt(pb, keys, expiredReq, canonicalize(expiredRec), { origin: ORIGIN });
  assert.equal(ok.result, 'holds');
  assert.equal(ok.outcome, 'rejected');
  assert.throws(() => checkReceipt(pb, keys, expiredReq, expiredRec, { origin: ORIGIN, prior: { 'attest.call': 0 } }), ToolError);
});
