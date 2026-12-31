import assert from 'node:assert/strict';
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import {
  PricebookArchive,
  SPEC,
  SellerAcceptor,
  buildRequest,
  createNodeHandler,
  createSellerHandler,
  digest,
  evaluate,
  generateKeyPair,
  renderPin,
  signPricebook,
} from '../src/index.mjs';

const ORIGIN = 'https://shop.example';
const NOW = '2027-01-05T10:00:00Z';
const CHECK_AT = '2027-01-05T10:05:00Z';

test('createSellerHandler and createNodeHandler serve static files, accept receipts, stop replays, and report usage', async () => {
  const k = generateKeyPair();
  const body = {
    spec: SPEC,
    seller: { origin: ORIGIN, name: 'Shop' },
    serial: 1,
    valid_from: '2027-01-01T00:00:00Z',
    valid_until: '2027-02-01T00:00:00Z',
    quote_ttl_seconds: 900,
    asset: { code: 'USD', scale: 2 },
    profiles: ['usage'],
    items: [
      { id: 'tokens', model: 'graduated', per: '1000', bands: [{ up_to: '1000', amount: '500' }, { up_to: null, amount: '200' }] },
    ],
  };
  const signed = signPricebook(body, k.privateJwk);
  const keys = Buffer.from(JSON.stringify({ keys: [k.publicJwk] }));
  const pin = Buffer.from(renderPin(body, `${ORIGIN}/.well-known/pricebook.json`));

  const dir = await mkdtemp(join(tmpdir(), 'pb-http-'));
  let server;
  try {
    await mkdir(join(dir, '.well-known'), { recursive: true });
    await writeFile(join(dir, '.well-known', 'pricebook.json'), signed);
    await writeFile(join(dir, '.well-known', 'pricebook-keys.json'), keys);
    await writeFile(join(dir, 'PRICEBOOK.md'), pin);

    const archive = await PricebookArchive.fromDirectory(ORIGIN, dir);
    const acceptor = new SellerAcceptor(archive);
    const handler = createSellerHandler(dir, acceptor, {
      getBuyerId: (req) => req.headers.get('x-buyer-id'),
      now: CHECK_AT,
    });

    server = createServer(createNodeHandler(handler));
    await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
    const { port } = server.address();
    const base = `http://127.0.0.1:${port}`;

    // Static bytes & headers match exactly.
    const pbRes = await fetch(`${base}/.well-known/pricebook.json`);
    assert.equal(pbRes.status, 200);
    assert.equal(pbRes.headers.get('access-control-allow-origin'), '*');
    assert.equal(pbRes.headers.get('cache-control'), 'no-transform');
    assert.equal(Buffer.compare(Buffer.from(await pbRes.arrayBuffer()), signed), 0);

    const mdRes = await fetch(`${base}/PRICEBOOK.md`);
    assert.equal(mdRes.status, 200);
    assert.equal(mdRes.headers.get('content-type'), 'text/markdown; charset=utf-8');

    // Invalid default book path refused.
    assert.equal((await fetch(`${base}/.well-known/pricebook/default.json`)).status, 404);

    // Accept order -> 200.
    const req = buildRequest(body, { tokens: 600 }, { evaluatedAt: NOW });
    const recDigest = digest(evaluate(body, req));
    const payload = JSON.stringify({ request: req, receipt_digest: recDigest });
    const okRes = await fetch(`${base}/orders`, {
      method: 'POST',
      headers: { 'content-type': 'application/json', 'x-buyer-id': 'alice' },
      body: payload,
    });
    assert.equal(okRes.status, 200);
    const okJson = await okRes.json();
    assert.equal(okJson.accepted, true);
    assert.equal(okJson.total, '300');

    // Replay -> 409.
    const replayRes = await fetch(`${base}/orders`, {
      method: 'POST',
      headers: { 'content-type': 'application/json', 'x-buyer-id': 'alice' },
      body: payload,
    });
    assert.equal(replayRes.status, 409);
    assert.equal((await replayRes.json()).reason, 'already_accepted');

    // Usage -> 600.
    const usageRes = await fetch(`${base}/usage`, { headers: { 'x-buyer-id': 'alice' } });
    assert.equal(usageRes.status, 200);
    assert.deepEqual(await usageRes.json(), { buyer_id: 'alice', usage: { tokens: '600' } });
  } finally {
    if (server) await new Promise((resolve) => server.close(resolve));
    await rm(dir, { recursive: true, force: true });
  }
});

test('HTTP security: fail-closed buyer auth, static-only CORS, strict JSON, path traversal, and streaming 413', async () => {
  const k = generateKeyPair();
  const body = {
    spec: SPEC,
    seller: { origin: ORIGIN, name: 'Shop' },
    serial: 1,
    valid_from: '2027-01-01T00:00:00Z',
    valid_until: '2027-02-01T00:00:00Z',
    quote_ttl_seconds: 900,
    asset: { code: 'USD', scale: 2 },
    profiles: ['usage'],
    items: [
      { id: 'tokens', model: 'graduated', per: '1000', bands: [{ up_to: '1000', amount: '500' }, { up_to: null, amount: '200' }] },
    ],
  };
  const signed = signPricebook(body, k.privateJwk);
  const keys = Buffer.from(JSON.stringify({ keys: [k.publicJwk] }));
  const dir = await mkdtemp(join(tmpdir(), 'pb-http-sec-'));
  let server;
  let smallServer;
  try {
    await mkdir(join(dir, '.well-known'), { recursive: true });
    await writeFile(join(dir, '.well-known', 'pricebook.json'), signed);
    await writeFile(join(dir, '.well-known', 'pricebook-keys.json'), keys);
    await writeFile(join(dir, 'pricebook.private.json'), '{"secret":true}');

    const archive = await PricebookArchive.fromDirectory(ORIGIN, dir);
    const acceptor = new SellerAcceptor(archive);

    // Default config: no getBuyerId, no corsOrigin.
    const defaultHandler = createSellerHandler(dir, acceptor, { now: CHECK_AT });
    server = createServer(createNodeHandler(defaultHandler));
    await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
    const base = `http://127.0.0.1:${server.address().port}`;

    // 1. Static files include wildcard CORS; API routes omit CORS by default.
    const staticRes = await fetch(`${base}/.well-known/pricebook.json`);
    assert.equal(staticRes.status, 200);
    assert.equal(staticRes.headers.get('access-control-allow-origin'), '*');

    // 2. Fail-closed buyer auth: query buyer_id is ignored -> 401; body buyer_id is ignored -> 422 buyer_required.
    const unauthUsage = await fetch(`${base}/usage?buyer_id=alice`);
    assert.equal(unauthUsage.status, 401);
    assert.equal(unauthUsage.headers.get('access-control-allow-origin'), null);

    const req = buildRequest(body, { tokens: 600 }, { evaluatedAt: NOW });
    const recDigest = digest(evaluate(body, req));
    const unauthOrder = await fetch(`${base}/orders`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ request: req, receipt_digest: recDigest, buyer_id: 'alice' }),
    });
    assert.equal(unauthOrder.status, 422);
    assert.equal(unauthOrder.headers.get('access-control-allow-origin'), null);
    assert.equal((await unauthOrder.json()).reason, 'buyer_required');

    // Explicit opt-in corsOrigin and allowUnauthenticatedBuyer work when requested.
    const optInHandler = createSellerHandler(dir, acceptor, {
      now: CHECK_AT,
      corsOrigin: 'https://buyer.example',
      allowUnauthenticatedBuyer: true,
    });
    const optInRes = await optInHandler(
      new Request('http://localhost/usage?buyer_id=alice', { method: 'GET' }),
    );
    assert.equal(optInRes.status, 200);
    assert.equal(optInRes.headers.get('access-control-allow-origin'), 'https://buyer.example');

    // 3. Strict outer JSON rejection: duplicate keys, floats, null receipt -> 400.
    for (const raw of [
      '{"request":{},"receipt_digest":"a","receipt_digest":"b"}',
      '{"request":{"x":1.5},"receipt_digest":"sha256:0000"}',
      '{"request":{},"receipt":null}',
    ]) {
      const badRes = await fetch(`${base}/orders`, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: raw,
      });
      assert.equal(badRes.status, 400, `expected 400 for ${raw}`);
    }

    // 4. Path traversal and non-public files -> 404.
    for (const path of [
      '/.well-known/pricebook/default.json',
      '/.well-known/pricebook/..%2fpricebook-keys.json',
      '/pricebook.private.json',
      '/.git/HEAD',
    ]) {
      const res = await fetch(`${base}${path}`);
      assert.equal(res.status, 404, `expected 404 for ${path}`);
    }

    // 5. Oversized bodies rejected with 413 (both Content-Length and chunked streaming).
    smallServer = createServer(createNodeHandler(defaultHandler, { maxBodyBytes: 64 }));
    await new Promise((resolve) => smallServer.listen(0, '127.0.0.1', resolve));
    const smallBase = `http://127.0.0.1:${smallServer.address().port}`;

    // 5a. Declared Content-Length > maxBodyBytes.
    const cl413 = await fetch(`${smallBase}/orders`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: 'x'.repeat(128),
    });
    assert.equal(cl413.status, 413);
    assert.equal((await cl413.json()).reason, 'too_large');

    // 5b. Chunked/streaming body without Content-Length exceeding maxBodyBytes.
    const stream = new ReadableStream({
      start(controller) {
        controller.enqueue(new TextEncoder().encode('a'.repeat(40)));
        controller.enqueue(new TextEncoder().encode('b'.repeat(40)));
        controller.close();
      },
    });
    const stream413 = await fetch(`${smallBase}/orders`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: stream,
      duplex: 'half',
    });
    assert.equal(stream413.status, 413);
    assert.equal((await stream413.json()).reason, 'too_large');
  } finally {
    if (smallServer) await new Promise((resolve) => smallServer.close(resolve));
    if (server) await new Promise((resolve) => server.close(resolve));
    await rm(dir, { recursive: true, force: true });
  }
});
