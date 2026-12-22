// Verification of a signed pricebook file and seller key sets (SPEC.md §5 and §6).
// Works on bytes already in hand. Fetching from the seller's origin is the caller's job.

import { createHash, createPublicKey, verify as cryptoVerify } from 'node:crypto';
import { PricebookError, canonicalize, digest, strictParse } from './canonical.mjs';
import { decode as decodePoint, hasSmallOrder, usablePublicKey } from './curve.mjs';
import { SPEC, bookOf, isBookName, validateFile } from './schema.mjs';

const X = /^[A-Za-z0-9_-]{43}$/;
const MAX_MIN_SERIALS = 64;
const SIGNING_CONTEXT = Buffer.from(`${SPEC}/pricebook\n`, 'ascii');
const isObject = (value) => value !== null && typeof value === 'object' && !Array.isArray(value);

/** RFC 7638 thumbprint of an Ed25519 public JWK whose x member is `x`. */
export function keyId(x) {
  return createHash('sha256').update(`{"crv":"Ed25519","kty":"OKP","x":"${x}"}`, 'ascii').digest('base64url');
}

/** Map key id to public key object for every Ed25519 key in a JWK Set. Other keys are ignored. */
export function trustedKeys(jwks) {
  if (!isObject(jwks) || !Array.isArray(jwks.keys)) throw new PricebookError('keys_invalid');
  minSerials(jwks);
  const out = new Map();
  for (const jwk of jwks.keys) {
    if (!isObject(jwk)) throw new PricebookError('keys_invalid');
    if (jwk.kty !== 'OKP' || jwk.crv !== 'Ed25519') continue;
    const x = jwk.x;
    if (typeof x !== 'string' || !X.test(x)) throw new PricebookError('keys_invalid');
    const raw = Buffer.from(x, 'base64url');
    if (raw.toString('base64url') !== x || !usablePublicKey(raw)) throw new PricebookError('keys_invalid');
    let key;
    try {
      key = createPublicKey({ key: { kty: 'OKP', crv: 'Ed25519', x }, format: 'jwk' });
    } catch {
      throw new PricebookError('keys_invalid');
    }
    out.set(keyId(x), key);
  }
  return out;
}

/**
 * The key set's `min_serial` (SPEC.md 5.3) as a Map of book name to the lowest serial still in
 * force; empty when there is none. A malformed one throws keys_invalid.
 */
export function minSerials(jwks) {
  if (!isObject(jwks)) throw new PricebookError('keys_invalid');
  const out = new Map();
  if (!Object.hasOwn(jwks, 'min_serial')) return out;
  const value = jwks.min_serial;
  if (!isObject(value) || Object.keys(value).length > MAX_MIN_SERIALS) throw new PricebookError('keys_invalid');
  for (const [book, serial] of Object.entries(value)) {
    if (!isBookName(book) || !Number.isSafeInteger(serial) || serial < 1) throw new PricebookError('keys_invalid');
    out.set(book, serial);
  }
  return out;
}

/** The bytes an Ed25519 signature covers: a fixed context line, then the canonical body. */
export function signingInput(body) {
  return Buffer.concat([SIGNING_CONTEXT, canonicalize(body)]);
}

/**
 * Verify a signed pricebook file against a seller key set, given as the bytes that were
 * fetched (read under the strict profile) or as a parsed value. `origin` is the origin the key set
 * was fetched from: give it whenever the keys came from the network, because a key set only
 * speaks for the origin that served it. `book` is the book the file was fetched as (SPEC.md
 * 4.8): give it whenever the file came from a book's path, so another book of the same origin
 * cannot stand in for it. `pin` is the digest pinned by a PRICEBOOK.md, if read.
 * Returns {result: "verified", pricebook_digest, key_id, pricebook} or {result: "failed", reason}.
 */
export function verifyFile(bytes, jwks, pin = null, origin = null, book = null) {
  try {
    const document = strictParse(bytes);
    if (Buffer.compare(canonicalize(document), Buffer.from(bytes)) !== 0) throw new PricebookError('non_canonical');
    validateFile(document);
    const body = document.pricebook;
    if (origin !== null && body.seller.origin !== origin) throw new PricebookError('origin_mismatch');
    if (book !== null && bookOf(body) !== book) throw new PricebookError('book_mismatch');
    const pricebookDigest = digest(body);
    if (pin !== null && pin !== pricebookDigest) throw new PricebookError('digest_mismatch');
    const keySet = jwks instanceof Uint8Array ? strictParse(jwks) : jwks;
    const keys = trustedKeys(keySet);
    const candidates = document.signatures.filter((s) => s.alg === 'Ed25519' && keys.has(s.key_id));
    if (candidates.length === 0) throw new PricebookError('no_trusted_signature');
    const message = signingInput(body);
    for (const signature of candidates) {
      const raw = Buffer.from(signature.sig, 'base64url');
      if (raw.toString('base64url') !== signature.sig || raw.length !== 64) continue;
      // SPEC.md section 5.2 rule 4. node:crypto checks S and the equation; R of small order is refused here.
      const commitment = decodePoint(raw.subarray(0, 32));
      if (commitment === null || hasSmallOrder(commitment)) continue;
      let valid = false;
      try {
        valid = cryptoVerify(null, message, keys.get(signature.key_id), raw);
      } catch {
        valid = false;
      }
      if (valid) {
        const floor = minSerials(keySet).get(bookOf(body));
        if (floor !== undefined && body.serial < floor) throw new PricebookError('serial_revoked');
        return { result: 'verified', pricebook_digest: pricebookDigest, key_id: signature.key_id, pricebook: body };
      }
    }
    throw new PricebookError('signature_invalid');
  } catch (error) {
    if (error instanceof PricebookError) return { result: 'failed', reason: error.reason };
    throw error;
  }
}
