// Checks on Ed25519 public keys that signature libraries do not agree on (SPEC.md §5.3).
// Verification itself is left to node:crypto. What libraries differ on is which public keys
// they accept: non-canonical encodings, and keys of small order, for which one fixed signature
// verifies every message. Those keys are refused here so that every implementation agrees.
// Nothing here handles a secret, so nothing here needs to run in constant time.

const P = 2n ** 255n - 19n;
const mod = (value) => ((value % P) + P) % P;

function power(base, exponent) {
  let result = 1n;
  let b = mod(base);
  let e = exponent;
  while (e > 0n) {
    if (e & 1n) result = (result * b) % P;
    b = (b * b) % P;
    e >>= 1n;
  }
  return result;
}

const invert = (value) => power(value, P - 2n);
const D = mod(-121665n * invert(121666n));
const SQRT_MINUS_ONE = power(2n, (P - 1n) / 4n);

/** Decode a 32-byte point as RFC 8032 section 5.1.3 does, or return null. */
export function decode(bytes) {
  if (bytes.length !== 32) return null;
  let y = 0n;
  for (let i = 31; i >= 0; i -= 1) y = (y << 8n) | BigInt(bytes[i]);
  const sign = y >> 255n;
  y &= (1n << 255n) - 1n;
  if (y >= P) return null;
  const u = mod(y * y - 1n);
  const v = mod(D * y * y + 1n);
  let x = mod(u * power(v, 3n) * power(u * power(v, 7n), (P - 5n) / 8n));
  if (mod(v * x * x - u) !== 0n) {
    if (mod(v * x * x + u) !== 0n) return null;
    x = mod(x * SQRT_MINUS_ONE);
  }
  if (x === 0n && sign === 1n) return null;
  if ((x & 1n) !== sign) x = P - x;
  return [x, y];
}

function add([x1, y1], [x2, y2]) {
  const t = mod(D * x1 * x2 * y1 * y2);
  return [mod((x1 * y2 + x2 * y1) * invert(1n + t)), mod((y1 * y2 + x1 * x2) * invert(1n - t))];
}

/** True for the eight points whose order divides 8. */
export function hasSmallOrder(point) {
  let p = point;
  for (let i = 0; i < 3; i += 1) p = add(p, p);
  return p[0] === 0n && p[1] === 1n;
}

/** True when the bytes are the canonical encoding of a point that is not of small order. */
export function usablePublicKey(bytes) {
  const point = decode(bytes);
  return point !== null && !hasSmallOrder(point);
}
