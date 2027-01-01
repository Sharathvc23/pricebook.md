// Fetch a seller's pricebook and check it, in one call (SPEC.md sections 2, 6 and 10).
//
// Everything else in this package works on bytes already in hand. This module is the one that
// touches the network, through the standard fetch (or one you pass in). It does what a careful
// buyer would otherwise write by hand:
//
//   1. Read the key set from <origin>/.well-known/pricebook-keys.json. Redirects are refused,
//      so the keys can only come from the origin that was asked.
//   2. Read the signed file from <origin>/.well-known/pricebook.json, or for a book other than
//      the default from <origin>/.well-known/pricebook/<book>.json.
//   3. For the default book, read <origin>/PRICEBOOK.md if there is one and take the digest it
//      pins. A missing file is fine. A file that is present and malformed is a refusal, not a skip.
//   4. Verify: canonical bytes, schema, origin, book, pinned digest, signature, min_serial.
//   5. Compare with the last pricebook accepted from this origin, if you remember one.
//
// Nothing is read from a URL that fetched content supplies: the pin's pricebook_url is not
// followed. Its digest is checked against the file at the well-known address.

import { MAX_BYTES, PricebookError, digest } from './canonical.mjs';
import { evaluate } from './evaluate.mjs';
import { parsePin } from './pin.mjs';
import { ToolError, buildRequest } from './request.mjs';
import { DEFAULT_BOOK, isBookName, isOrigin } from './schema.mjs';
import { checkSuccession } from './succession.mjs';
import { verifyFile } from './verify.mjs';

export const PRICEBOOK_PATH = '/.well-known/pricebook.json';
export const KEYS_PATH = '/.well-known/pricebook-keys.json';
export const PIN_PATH = '/PRICEBOOK.md';

/** Where a book's signed file is served, under its origin (SPEC.md 4.8). */
export function bookPath(book = DEFAULT_BOOK) {
  if (!isBookName(book)) throw new ToolError(`\`${book}\` is not a book name`, 'a book is lower-case letters, digits and hyphens, at most 32');
  return book === DEFAULT_BOOK ? PRICEBOOK_PATH : `/.well-known/pricebook/${book}.json`;
}

/** The network, not the pricebook, is the problem: no answer, a redirect, an error status. */
export class FetchError extends ToolError {
  constructor(message, hint = '') {
    super(message, hint);
    this.name = 'FetchError';
  }
}

/** The longest a file may take, in milliseconds, unless the caller says otherwise. */
const DEFAULT_TIMEOUT = 10_000;

async function readCapped(response, signal) {
  if (response.body && typeof response.body.getReader === 'function') {
    const reader = response.body.getReader();
    // A cancelled reader ends, so a body that ignores the signal is not read past the timeout.
    signal.addEventListener('abort', () => { reader.cancel().catch(() => {}); }, { once: true });
    const chunks = [];
    let size = 0;
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      chunks.push(value);
      size += value.length;
      if (size > MAX_BYTES) {
        await reader.cancel();
        break;
      }
    }
    const out = new Uint8Array(size);
    let offset = 0;
    for (const chunk of chunks) {
      out.set(chunk, offset);
      offset += chunk.length;
    }
    return out;
  }
  return new Uint8Array(await response.arrayBuffer());
}

/** One file within `timeout` milliseconds, from connecting to its last byte. */
async function get(fetchImpl, url, { optional = false, timeout }) {
  const controller = new AbortController();
  let timer;
  const late = new Promise((_, reject) => {
    timer = setTimeout(() => reject(new FetchError(`could not fetch ${url}: no complete answer in ${timeout} ms`, 'check the origin and your connection, or give a longer timeout')), timeout);
  });
  try {
    return await Promise.race([read(fetchImpl, url, optional, controller.signal), late]);
  } finally {
    clearTimeout(timer);
    controller.abort();
  }
}

async function read(fetchImpl, url, optional, signal) {
  let response;
  try {
    response = await fetchImpl(url, { redirect: 'error', signal, headers: { accept: 'application/json, text/markdown;q=0.9, */*;q=0.1' } });
  } catch (error) {
    throw new FetchError(`could not fetch ${url}: ${error?.cause?.message ?? error.message}`, 'redirects are refused; check the origin and your connection');
  }
  if (response.status >= 300 && response.status < 400) {
    throw new FetchError(`${url} answered with a redirect (${response.status})`, "a seller's files are served by the seller's own origin");
  }
  if (response.status === 404 && optional) return null;
  if (response.status !== 200) {
    throw new FetchError(`${url} answered ${response.status}`, response.status === 404 ? 'the seller does not publish a pricebook at this origin' : '');
  }
  let bytes;
  try {
    bytes = await readCapped(response, signal);
  } catch (error) {
    throw new FetchError(`could not fetch ${url}: ${error?.cause?.message ?? error.message}`, 'the connection was lost before the end of the file');
  }
  if (bytes.length > MAX_BYTES) throw new PricebookError('too_large', url);
  return bytes;
}

/**
 * Throw ToolError unless `origin` is a seller origin, suggesting the fix for the usual slips.
 *
 * This is about its form only. https://localhost and private addresses are origins, and a public
 * name can lead to one. A service that fetches from origins strangers give it must restrict where
 * they may lead itself: see docs/security.md.
 */
export function checkOrigin(origin) {
  if (isOrigin(origin)) return origin;
  let hint = 'an origin is https:// and a lower-case host name, with no path: https://seller.example';
  if (typeof origin === 'string') {
    const tidy = origin.trim().replace(/\/+$/, '').toLowerCase();
    if (isOrigin(tidy)) hint = `did you mean ${tidy} ?`;
  }
  throw new ToolError(`\`${origin}\` is not a seller origin`, hint);
}

/**
 * Fetch the pricebook that `origin` publishes, verify it, and return
 * {origin, book, pricebook, pricebookDigest, keyId, succession, pinned, known, file, keys}.
 *
 * `book` names one of the origin's books (SPEC.md 4.8); the default, 'default', is served at
 * /.well-known/pricebook.json. `known` is the `known` value an earlier call returned for this
 * origin and book; pass it back to refuse
 * a pricebook older than one already accepted. `timeout` is the milliseconds each file may take,
 * from connecting to its last byte (default 10000); up to three files are read. A `fetch` you
 * pass in is given a `signal` that aborts then. Throws PricebookError (with a reason code) when
 * the pricebook is refused, FetchError when it could not be fetched.
 */
export async function fetchPricebook(origin, { book = DEFAULT_BOOK, known = null, usePin = true, timeout = DEFAULT_TIMEOUT, fetch: fetchImpl = globalThis.fetch } = {}) {
  checkOrigin(origin);
  if (typeof timeout !== 'number' || !(timeout > 0 && timeout < 2 ** 31)) {
    throw new ToolError(`\`${timeout}\` is not a timeout`, 'give a number of milliseconds, less than 2^31');
  }
  const path = bookPath(book);
  const keys = await get(fetchImpl, origin + KEYS_PATH, { timeout });
  const file = await get(fetchImpl, origin + path, { timeout });
  let pinned = null;
  if (usePin && book === DEFAULT_BOOK) {
    const page = await get(fetchImpl, origin + PIN_PATH, { optional: true, timeout });
    if (page !== null) pinned = parsePin(page).digest;
  }
  const result = verifyFile(file, keys, pinned, origin, book);
  if (result.result !== 'verified') throw new PricebookError(result.reason, `the pricebook from ${origin} was refused`);
  const succession = checkSuccession(known, result.pricebook);
  return {
    origin,
    book,
    pricebook: result.pricebook,
    pricebookDigest: result.pricebook_digest,
    keyId: result.key_id,
    succession,
    pinned: pinned !== null,
    known: { serial: result.pricebook.serial, digest: result.pricebook_digest },
    file,
    keys,
  };
}

/**
 * Fetch and verify a seller's pricebook, then price `lines` against it. Returns
 * {fetched, request, receipt, ok, reason, total, receiptDigest}. A refusal to price is not an
 * exception: it is a receipt whose outcome is 'rejected', and `ok` is false.
 */
export async function fetchQuote(origin, lines, { book = DEFAULT_BOOK, known = null, usePin = true, timeout, fetch: fetchImpl = globalThis.fetch, ...requestOptions } = {}) {
  const fetched = await fetchPricebook(origin, { book, known, usePin, timeout, fetch: fetchImpl });
  const request = buildRequest(fetched.pricebook, lines, requestOptions);
  const receipt = evaluate(fetched.pricebook, request);
  return {
    fetched,
    request,
    receipt,
    ok: receipt.outcome === 'quoted',
    reason: receipt.reason,
    total: receipt.total ?? null,
    receiptDigest: digest(receipt),
  };
}

/**
 * A fetch that answers for `origin` from files under `directory`, for trying a pricebook
 * before uploading it, and for tests. No network is used.
 */
export function directoryFetch(origin, directory) {
  return async (url) => {
    const { readFile } = await import('node:fs/promises');
    const { join } = await import('node:path');
    if (!url.startsWith(`${origin}/`)) throw new Error(`${url} is not under ${origin}`);
    const relative = url.slice(origin.length);
    const named = /^\/\.well-known\/pricebook\/([a-z0-9][a-z0-9-]{0,31})\.json$/.exec(relative);
    const isBook = named !== null && named[1] !== DEFAULT_BOOK;
    if (![PRICEBOOK_PATH, KEYS_PATH, PIN_PATH].includes(relative) && !isBook) return new Response(null, { status: 404 });
    try {
      return new Response(await readFile(join(directory, relative)), { status: 200 });
    } catch (error) {
      if (error.code === 'ENOENT') return new Response(null, { status: 404 });
      throw error;
    }
  };
}
