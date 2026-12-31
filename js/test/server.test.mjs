import assert from 'node:assert/strict';
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import {
  MemoryReceiptStore,
  PricebookArchive,
  SPEC,
  SellerAcceptor,
  buildRequest,
  canonicalize,
  digest,
  evaluate,
  generateKeyPair,
  signPricebook,
} from '../src/index.mjs';

const ORIGIN = 'https://seller.example';
const NOW = '2027-01-05T10:00:00Z';
const CHECK_AT = '2027-01-05T10:05:00Z';

function makeBody({ serial = 1, previous = null, book = null, usage = true, assetCode = 'USD', scale = 2 } = {}) {
  const body = {
    spec: SPEC,
    seller: { origin: ORIGIN, name: 'Seller' },
    serial,
    valid_from: '2027-01-01T00:00:00Z',
    valid_until: '2027-02-01T00:00:00Z',
    quote_ttl_seconds: 900,
    asset: { code: assetCode, scale },
    items: [
      { id: 'api.call', model: 'per_unit', per: '10', amount: '5', unit: 'call' },
      {
        id: 'tokens',
        model: 'graduated',
        per: '1000',
        unit: 'token',
        bands: [
          { up_to: '1000', amount: '500' },
          { up_to: null, amount: '200' },
        ],
      },
      { id: 'priority.tx', model: 'fixed', amount: '25' },
    ],
    entitlements: [{ id: 'partner', discount_bps: 1000, items: ['api.call', 'tokens'], proof: 'vc' }],
  };
  if (previous !== null) body.previous = previous;
  if (book !== null) body.book = book;
  if (usage) body.profiles = ['usage'];
  return body;
}

test('SellerAcceptor accepts stateless quotes and blocks replay', async () => {
  const k = generateKeyPair();
  const body = makeBody({ usage: false });
  const archive = new PricebookArchive(ORIGIN, { keys: [k.publicJwk] }, [signPricebook(body, k.privateJwk)]);
  const acceptor = new SellerAcceptor(archive);

  const req = buildRequest(body, { 'api.call': 20, 'priority.tx': 1 }, { evaluatedAt: NOW });
  const rec = evaluate(body, req);
  const recDigest = digest(rec);

  const first = await acceptor.accept(req, recDigest, { now: CHECK_AT });
  assert.equal(first.accepted, true);
  assert.equal(first.total, '35');
  assert.equal(first.accepted_at, CHECK_AT);

  const replay = await acceptor.accept(req, recDigest, { now: CHECK_AT });
  assert.equal(replay.accepted, false);
  assert.equal(replay.reason, 'already_accepted');
});

test('SellerAcceptor supports archived pricebooks and live min_serial withdrawal', async () => {
  const k1 = generateKeyPair();
  const k2 = generateKeyPair();
  const body1 = makeBody({ serial: 1, usage: false });
  const body2 = makeBody({ serial: 2, previous: digest(body1), usage: false });
  const signed1 = signPricebook(body1, k1.privateJwk);
  const signed2 = signPricebook(body2, k2.privateJwk, k1.privateJwk);

  const archive = new PricebookArchive(ORIGIN, { keys: [k2.publicJwk, k1.publicJwk] }, [signed1, signed2]);
  const acceptor = new SellerAcceptor(archive);

  const req1 = buildRequest(body1, { 'api.call': 10 }, { evaluatedAt: NOW });
  assert.equal((await acceptor.accept(req1, digest(evaluate(body1, req1)), { now: CHECK_AT })).accepted, true);

  archive.setKeys({ keys: [k2.publicJwk, k1.publicJwk], min_serial: { default: 2 } });
  const req1Again = buildRequest(body1, { 'api.call': 10 }, { evaluatedAt: NOW });
  const revoked = await acceptor.accept(req1Again, digest(evaluate(body1, req1Again)), { now: CHECK_AT });
  assert.equal(revoked.accepted, false);
  assert.equal(revoked.failed_step, 1);
  assert.equal(revoked.reason, 'serial_revoked');

  const req2 = buildRequest(body2, { 'api.call': 10 }, { evaluatedAt: NOW });
  assert.equal((await acceptor.accept(req2, digest(evaluate(body2, req2)), { now: CHECK_AT })).accepted, true);
});

test('SellerAcceptor enforces usage profile, cap vs final, multi-book shared usage, and concurrency', async () => {
  const k = generateKeyPair();
  const usd = makeBody({ usage: true, assetCode: 'USD' });
  const usdc = makeBody({ usage: true, book: 'usdc', assetCode: 'USDC' });
  const archive = new PricebookArchive(ORIGIN, { keys: [k.publicJwk] }, [
    signPricebook(usd, k.privateJwk),
    signPricebook(usdc, k.privateJwk),
  ]);
  const acceptor = new SellerAcceptor(archive, new MemoryReceiptStore());

  // Missing buyerId refused for usage receipt.
  const noBuyerReq = buildRequest(usd, { tokens: 600 }, { evaluatedAt: NOW });
  const noBuyer = await acceptor.accept(noBuyerReq, digest(evaluate(usd, noBuyerReq)), { now: CHECK_AT });
  assert.equal(noBuyer.accepted, false);
  assert.equal(noBuyer.reason, 'buyer_required');

  // Cap adds 0 usage.
  const capReq = buildRequest(usd, { tokens: 600 }, { mode: 'cap', evaluatedAt: NOW });
  const capRes = await acceptor.accept(capReq, canonicalize(evaluate(usd, capReq)), { buyerId: 'b1', now: CHECK_AT });
  assert.equal(capRes.accepted, true);
  assert.deepEqual(await acceptor.priorUsage('b1', { now: CHECK_AT }), {});

  // Concurrent split orders against prior=0: strictly one succeeds.
  const r1 = buildRequest(usd, { tokens: 600 }, { evaluatedAt: NOW });
  const r2 = buildRequest(usdc, { tokens: 600 }, { evaluatedAt: NOW });
  const [a1, a2] = await Promise.all([
    acceptor.accept(r1, digest(evaluate(usd, r1)), { buyerId: 'b1', now: CHECK_AT }),
    acceptor.accept(r2, digest(evaluate(usdc, r2)), { buyerId: 'b1', now: CHECK_AT }),
  ]);
  assert.equal([a1, a2].filter((x) => x.accepted).length, 1);
  assert.equal([a1, a2].filter((x) => !x.accepted && x.failed_step === 6).length, 1);
  assert.deepEqual(await acceptor.priorUsage('b1', { now: CHECK_AT }), { tokens: '600' });

  // Quoting in the other book with prior=600 succeeds and advances to 1200.
  const r3 = buildRequest(usdc, { tokens: 600 }, { prior: { tokens: 600 }, evaluatedAt: NOW });
  const r3Digest = digest(evaluate(usdc, r3));
  const a3 = await acceptor.accept(r3, r3Digest, { buyerId: 'b1', now: CHECK_AT });
  assert.equal(a3.accepted, true);
  assert.equal(a3.book, 'usdc');
  assert.deepEqual(await acceptor.priorUsage('b1', { now: CHECK_AT }), { tokens: '1200' });

  // Replaying r3 returns already_accepted (even though prior usage is now 1200) and does not double-count.
  const replay3 = await acceptor.accept(r3, r3Digest, { buyerId: 'b1', now: CHECK_AT });
  assert.equal(replay3.accepted, false);
  assert.equal(replay3.reason, 'already_accepted');
  assert.deepEqual(await acceptor.priorUsage('b1', { now: CHECK_AT }), { tokens: '1200' });
});

test('SellerAcceptor supports async entitlement verifier and PricebookArchive.fromDirectory', async () => {
  const k = generateKeyPair();
  const body = makeBody({ usage: false });
  const proof = `sha256:${'b'.repeat(64)}`;
  const dir = await mkdtemp(join(tmpdir(), 'pb-server-'));
  try {
    await mkdir(join(dir, '.well-known'), { recursive: true });
    await writeFile(join(dir, '.well-known', 'pricebook-keys.json'), JSON.stringify({ keys: [k.publicJwk] }));
    await writeFile(join(dir, '.well-known', 'pricebook.json'), signPricebook(body, k.privateJwk));

    const archive = await PricebookArchive.fromDirectory(ORIGIN, dir);
    const req = buildRequest(body, { 'api.call': 20 }, { claims: { partner: proof }, evaluatedAt: NOW });
    const recDigest = digest(evaluate(body, req));

    const unverified = await new SellerAcceptor(archive).accept(req, recDigest, { now: CHECK_AT });
    assert.equal(unverified.accepted, false);
    assert.equal(unverified.reason, 'entitlement_unverified');

    const ok = await new SellerAcceptor(archive, new MemoryReceiptStore(), {
      verifyEntitlement: async (id, pd) => id === 'partner' && pd === proof,
    }).accept(req, recDigest, { now: CHECK_AT });
    assert.equal(ok.accepted, true);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});
