// The one-call buying path: buildRequest, fetchPricebook and fetchQuote, against fake origins.

import assert from 'node:assert/strict';
import { mkdtempSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import {
  FetchError,
  PricebookError,
  ToolError,
  bookPath,
  buildRequest,
  canonicalize,
  checkOrigin,
  directoryFetch,
  fetchPricebook,
  fetchQuote,
  strictParse,
} from '../src/index.mjs';

const example = (name) => readFileSync(new URL(`../../examples/acme/${name}`, import.meta.url));
const ORIGIN = 'https://acme.example';
const FILES = {
  '/.well-known/pricebook.json': example('pricebook.json'),
  '/.well-known/pricebook-keys.json': example('pricebook-keys.json'),
  '/PRICEBOOK.md': example('PRICEBOOK.md'),
};
const body = strictParse(example('pricebook.json')).pricebook;
const exampleRequest = strictParse(example('request.json'));

/** A fetch that serves `files` for `origin` and records every URL it was asked for. */
function fakeFetch(files = FILES, origin = ORIGIN, overrides = {}) {
  const asked = [];
  const impl = async (url, init) => {
    asked.push(url);
    assert.equal(init.redirect, 'error');
    if (url in overrides) return overrides[url]();
    const path = url.startsWith(origin) ? url.slice(origin.length) : null;
    if (path === null || !(path in files)) return new Response(null, { status: 404 });
    return new Response(files[path], { status: 200 });
  };
  impl.asked = asked;
  return impl;
}

const reasonOf = async (promise) => {
  try {
    await promise;
  } catch (error) {
    if (error instanceof PricebookError) return error.reason;
    throw error;
  }
  return null;
};

test('a request with a typo in an item id is refused before it is sent, with a suggestion', () => {
  assert.throws(() => buildRequest(body, { 'attest.cal': 1 }), (error) => error instanceof ToolError && error.hint.includes('attest.call'));
});

test('quantities that are not whole and non-negative are refused', () => {
  for (const bad of [-1, 1.5, '01', '1e3', 2 ** 53, '1000000000000000000', null]) {
    assert.throws(() => buildRequest(body, { 'attest.call': bad }), ToolError, String(bad));
  }
  assert.equal(buildRequest(body, { 'attest.call': 10n ** 17n }).lines[0].quantity, '100000000000000000');
});

test('an unknown entitlement claim and prior usage for an item not ordered are refused', () => {
  assert.throws(() => buildRequest(body, { 'attest.call': 1 }, { claims: { partnr: 'sha256:'.padEnd(71, '0') } }), (e) => e.hint.includes('partner'));
  assert.throws(() => buildRequest(body, { 'attest.call': 1 }, { prior: { 'sandbox.second': 5 } }), ToolError);
});

test('a built request matches the example request when given the same time and nonce', () => {
  const request = buildRequest(
    body,
    { 'attest.call': 2500, 'sandbox.second': 6000, 'priority.tx': 1 },
    { claims: { partner: exampleRequest.entitlements[0].proof_digest }, evaluatedAt: exampleRequest.evaluated_at, nonce: exampleRequest.nonce },
  );
  assert.deepEqual(canonicalize(request), canonicalize(exampleRequest));
  assert.match(buildRequest(body, { 'attest.call': 1 }).nonce, /^[A-Za-z0-9_-]{22}$/);
});

test('fetchQuote reproduces the worked example receipt byte for byte', async () => {
  const fetch = fakeFetch();
  const quote = await fetchQuote(ORIGIN, { 'attest.call': 2500, 'sandbox.second': 6000, 'priority.tx': 1 }, {
    fetch,
    claims: { partner: exampleRequest.entitlements[0].proof_digest },
    evaluatedAt: exampleRequest.evaluated_at,
    nonce: exampleRequest.nonce,
  });
  assert.equal(quote.ok, true);
  assert.equal(quote.total, '898');
  assert.deepEqual(canonicalize(quote.receipt), canonicalize(strictParse(example('receipt.json'))));
  assert.equal(quote.receiptDigest, example('receipt.digest').toString().trim());
  assert.equal(quote.fetched.pinned, true);
  assert.deepEqual(fetch.asked, [`${ORIGIN}/.well-known/pricebook-keys.json`, `${ORIGIN}/.well-known/pricebook.json`, `${ORIGIN}/PRICEBOOK.md`]);
});

test('a refusal to price is a receipt, not an exception', async () => {
  const quote = await fetchQuote(ORIGIN, { 'priority.tx': 1 }, { fetch: fakeFetch(), evaluatedAt: '2027-02-01T00:00:00Z' });
  assert.equal(quote.ok, false);
  assert.equal(quote.reason, 'expired');
  assert.equal(quote.total, null);
});

test('a missing PRICEBOOK.md is skipped, a malformed one is refused', async () => {
  const { '/PRICEBOOK.md': _, ...withoutPin } = FILES;
  assert.equal((await fetchPricebook(ORIGIN, { fetch: fakeFetch(withoutPin) })).pinned, false);
  const broken = { ...FILES, '/PRICEBOOK.md': Buffer.from('# no front matter\n') };
  assert.equal(await reasonOf(fetchPricebook(ORIGIN, { fetch: fakeFetch(broken) })), 'pin_invalid');
});

test('a PRICEBOOK.md that pins another pricebook is refused', async () => {
  const stale = { ...FILES, '/PRICEBOOK.md': Buffer.from(FILES['/PRICEBOOK.md'].toString().replace(/sha256:[0-9a-f]{64}/, `sha256:${'0'.repeat(64)}`)) };
  assert.equal(await reasonOf(fetchPricebook(ORIGIN, { fetch: fakeFetch(stale) })), 'digest_mismatch');
});

test("another origin serving the seller's files is refused", async () => {
  assert.equal(await reasonOf(fetchPricebook('https://other.example', { fetch: fakeFetch(FILES, 'https://other.example') })), 'origin_mismatch');
});

test('an older pricebook than one already accepted is refused', async () => {
  const fetched = await fetchPricebook(ORIGIN, { fetch: fakeFetch() });
  assert.deepEqual(fetched.known, { serial: 1, digest: fetched.pricebookDigest });
  assert.equal((await fetchPricebook(ORIGIN, { fetch: fakeFetch(), known: fetched.known })).succession, 'unchanged');
  assert.equal(await reasonOf(fetchPricebook(ORIGIN, { fetch: fakeFetch(), known: { serial: 2, digest: fetched.pricebookDigest } })), 'serial_rollback');
});

test('redirects, error statuses and unreachable hosts are fetch errors, not pricebook refusals', async () => {
  const keys = `${ORIGIN}/.well-known/pricebook-keys.json`;
  const redirect = fakeFetch(FILES, ORIGIN, { [keys]: () => new Response(null, { status: 302, headers: { location: 'https://evil.example/' } }) });
  await assert.rejects(fetchPricebook(ORIGIN, { fetch: redirect }), FetchError);
  await assert.rejects(fetchPricebook(ORIGIN, { fetch: fakeFetch({}) }), FetchError);
  const offline = async () => {
    throw new TypeError('fetch failed');
  };
  await assert.rejects(fetchPricebook(ORIGIN, { fetch: offline }), FetchError);
});

test('a file over the size limit is refused without being read to the end', async () => {
  let pulled = 0;
  const endless = new ReadableStream({
    pull(controller) {
      pulled += 65536;
      controller.enqueue(new Uint8Array(65536));
    },
  });
  const huge = fakeFetch(FILES, ORIGIN, { [`${ORIGIN}/.well-known/pricebook-keys.json`]: () => new Response(endless, { status: 200 }) });
  assert.equal(await reasonOf(fetchPricebook(ORIGIN, { fetch: huge })), 'too_large');
  assert.ok(pulled < 2 * 1_048_576 + 65536 * 4);
});

test('a connection lost in the middle of a file is a fetch error', async () => {
  const cut = async () => new Response(new ReadableStream({
    start(controller) {
      controller.enqueue(new Uint8Array(3));
      setTimeout(() => controller.error(new TypeError('terminated')), 5);
    },
  }), { status: 200 });
  await assert.rejects(fetchPricebook(ORIGIN, { fetch: cut }), (error) => error instanceof FetchError && /terminated/.test(error.message));
  const buffered = async () => ({ status: 200, body: null, arrayBuffer: async () => { throw new TypeError('terminated'); } });
  await assert.rejects(fetchPricebook(ORIGIN, { fetch: buffered }), FetchError);
});

/** Settles as `promise` does, or with 'still waiting' after two seconds. */
const within = (promise) => {
  let timer;
  const waiting = new Promise((resolve) => { timer = setTimeout(resolve, 2000, 'still waiting'); });
  return Promise.race([promise.then(() => 'fetched', (error) => error), waiting]).finally(() => clearTimeout(timer));
};

test('timeout is for the whole file, not for each byte', async () => {
  let aborted = 0;
  let pulled = 0;
  const drip = async (_url, { signal }) => {
    signal.addEventListener('abort', () => { aborted += 1; });
    return new Response(new ReadableStream({
      async pull(controller) {
        await new Promise((resolve) => { setTimeout(resolve, 10); });
        pulled += 1;
        controller.enqueue(new Uint8Array(1));
      },
    }), { status: 200 });
  };
  const silent = () => new Promise(() => {}); // a fetch that never answers and ignores its signal
  const stalled = async () => new Response(new ReadableStream({}), { status: 200 });
  for (const fetch of [drip, silent, stalled]) {
    const error = await within(fetchQuote(ORIGIN, { 'attest.call': 1 }, { fetch, timeout: 100 }));
    assert.ok(error instanceof FetchError && /100 ms/.test(error.message), String(error));
  }
  assert.equal(aborted, 1);
  const seen = pulled;
  await new Promise((resolve) => { setTimeout(resolve, 100); });
  assert.ok(pulled <= seen + 1, 'the body is not read after the timeout');
});

test('a timeout is a number of milliseconds setTimeout can wait', async () => {
  for (const timeout of [0, -1, NaN, Infinity, 2 ** 31, '100', null]) {
    await assert.rejects(fetchPricebook(ORIGIN, { fetch: fakeFetch(), timeout }), ToolError, String(timeout));
  }
  assert.equal((await fetchPricebook(ORIGIN, { fetch: fakeFetch(), timeout: 5000 })).pinned, true);
});

test('an origin is checked for its form, not for where it leads', () => {
  // Refusing private addresses is the caller's job (docs/security.md).
  for (const origin of ['https://localhost', 'https://127.0.0.1', 'https://10.0.0.1:8443']) assert.equal(checkOrigin(origin), origin);
});

test('an origin with a slip in it is refused with the fix', () => {
  assert.throws(() => checkOrigin('https://Acme.example/'), (error) => error.hint.includes('https://acme.example'));
  assert.throws(() => checkOrigin('http://acme.example'), ToolError);
});

test('directoryFetch serves a site folder laid out as it will be uploaded', async () => {
  const site = mkdtempSync(join(tmpdir(), 'pricebook-site-'));
  mkdirSync(join(site, '.well-known'));
  for (const [path, bytes] of Object.entries(FILES)) writeFileSync(join(site, path), bytes);
  const fetched = await fetchPricebook(ORIGIN, { fetch: directoryFetch(ORIGIN, site) });
  assert.equal(fetched.pinned, true);
  assert.equal(fetched.pricebook.serial, 1);
});

test('each book is fetched from its own path, and a book served at another book\'s path is refused', async () => {
  const files = { ...FILES, '/.well-known/pricebook/usdc.json': FILES['/.well-known/pricebook.json'] };
  const fetched = await fetchPricebook(ORIGIN, { fetch: fakeFetch(files) });
  assert.equal(fetched.book, 'default');
  const asked = fakeFetch(files);
  assert.equal(await reasonOf(fetchPricebook(ORIGIN, { book: 'usdc', fetch: asked })), 'book_mismatch');
  assert.ok(asked.asked.includes(`${ORIGIN}/.well-known/pricebook/usdc.json`));
  assert.ok(!asked.asked.includes(`${ORIGIN}/PRICEBOOK.md`), 'the pin covers the default book only');
  assert.throws(() => bookPath('USDC'), ToolError);
  assert.equal(bookPath(), '/.well-known/pricebook.json');
});

test('min_serial in the key set withdraws the default book, and a malformed one is keys_invalid', async () => {
  const keys = JSON.parse(FILES['/.well-known/pricebook-keys.json'].toString());
  const serve = (minSerial) => fakeFetch({ ...FILES, '/.well-known/pricebook-keys.json': Buffer.from(JSON.stringify({ ...keys, min_serial: minSerial })) });
  assert.equal(await reasonOf(fetchPricebook(ORIGIN, { fetch: serve({ default: 2 }) })), 'serial_revoked');
  assert.equal((await fetchPricebook(ORIGIN, { fetch: serve({ default: 1, usdc: 9 }) })).pricebook.serial, 1);
  assert.equal(await reasonOf(fetchPricebook(ORIGIN, { fetch: serve({ default: '2' }) })), 'keys_invalid');
});

test('prior usage needs a pricebook with the usage profile', () => {
  const { profiles, ...perOrder } = body;
  assert.deepEqual(profiles, ['usage']);
  assert.throws(() => buildRequest(perOrder, { 'attest.call': 5 }, { prior: { 'attest.call': 1 } }), ToolError);
  assert.equal(buildRequest(body, { 'attest.call': 5 }, { prior: { 'attest.call': 1 } }).lines[0].prior_quantity, '1');
});
