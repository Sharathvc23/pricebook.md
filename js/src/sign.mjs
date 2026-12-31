// Publisher signing helpers for Node.js (SPEC.md §5.1, §5.2, §5.3 and §2.1).
// Uses Node's built-in Ed25519 support; zero external dependencies.

import { KeyObject, createPrivateKey, createPublicKey, generateKeyPairSync, sign as cryptoSign } from 'node:crypto';
import { canonicalize, digest } from './canonical.mjs';
import { parsePin } from './pin.mjs';
import { ToolError } from './request.mjs';
import { SPEC, validatePricebook } from './schema.mjs';
import { keyId, signingInput } from './verify.mjs';

// PKCS#8 DER prefix for a raw 32-byte Ed25519 private seed (RFC 8410).
const ED25519_PKCS8_PREFIX = Buffer.from('302e020100300506032b657004220420', 'hex');

function toPrivateKey(input) {
  if (input instanceof KeyObject) {
    if (input.type !== 'private' || input.asymmetricKeyType !== 'ed25519') {
      throw new ToolError('signing key must be an Ed25519 private key');
    }
    return input;
  }
  if (input instanceof Uint8Array) {
    if (input.length !== 32) throw new ToolError('raw Ed25519 private seed must be exactly 32 bytes');
    return createPrivateKey({
      key: Buffer.concat([ED25519_PKCS8_PREFIX, Buffer.from(input)]),
      format: 'der',
      type: 'pkcs8',
    });
  }
  if (input !== null && typeof input === 'object' && input.kty === 'OKP' && input.crv === 'Ed25519' && typeof input.d === 'string') {
    const jwk = { kty: 'OKP', crv: 'Ed25519', d: input.d };
    if (typeof input.x === 'string') jwk.x = input.x;
    else {
      // Derive x by loading the raw 32-byte seed from `d`.
      const seed = Buffer.from(input.d, 'base64url');
      if (seed.length !== 32) throw new ToolError('private JWK `d` must decode to 32 bytes');
      return toPrivateKey(seed);
    }
    return createPrivateKey({ key: jwk, format: 'jwk' });
  }
  throw new ToolError('signing key must be a 32-byte seed, an Ed25519 private JWK, or a Node KeyObject');
}

/**
 * Generate a new Ed25519 key pair for signing pricebooks.
 * Returns `{ privateJwk, publicJwk, keyId }`.
 */
export function generateKeyPair() {
  const { privateKey, publicKey } = generateKeyPairSync('ed25519');
  const priv = privateKey.export({ format: 'jwk' });
  const pub = publicKey.export({ format: 'jwk' });
  const privateJwk = { kty: 'OKP', crv: 'Ed25519', x: priv.x, d: priv.d };
  const publicJwk = { kty: 'OKP', crv: 'Ed25519', x: pub.x };
  return { privateJwk, publicJwk, keyId: keyId(pub.x) };
}

/**
 * Sign a pricebook body with one to eight Ed25519 private keys (for dual-signed rotation,
 * pass the outgoing key as a second argument). Returns the canonical UTF-8 bytes of the
 * signed pricebook file.
 */
export function signPricebook(body, privateKey, ...moreKeys) {
  validatePricebook(body);
  const all = [privateKey, ...moreKeys];
  if (all.length > 8) throw new ToolError('a pricebook file holds at most eight signatures');
  const message = signingInput(body);
  const signatures = all.map((entry) => {
    const key = toPrivateKey(entry);
    const pubJwk = createPublicKey(key).export({ format: 'jwk' });
    const sig = cryptoSign(null, message, key).toString('base64url');
    return { alg: 'Ed25519', key_id: keyId(pubJwk.x), sig };
  });
  return canonicalize({ pricebook: body, signatures });
}

/**
 * Render a minimal `PRICEBOOK.md` front-matter pin block for `body` hosted at `url` (SPEC.md 2.1).
 * Validates the resulting pin with `parsePin` before returning it.
 */
export function renderPin(body, url) {
  validatePricebook(body);
  const md = `---\npricebook_spec: "${SPEC}"\npricebook_url: "${url}"\npricebook_digest: "${digest(body)}"\n---\n`;
  parsePin(md);
  return md;
}
