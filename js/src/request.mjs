// Build a quote request without writing JSON by hand (SPEC.md section 7).

import { randomBytes } from 'node:crypto';
import { digest } from './canonical.mjs';
import { SPEC, formatTime, validatePricebook, validateRequest } from './schema.mjs';

/** A problem in what the tooling was given, outside the reason codes of the standard. `hint` says what to change. */
export class ToolError extends Error {
  constructor(message, hint = '') {
    super(hint ? `${message} (${hint})` : message);
    this.name = 'ToolError';
    this.hint = hint;
  }
}

/** The entry of `known` most like `word`, for a "did you mean" hint, or null. */
export function closest(word, known) {
  const distance = (a, b) => {
    const row = Array.from({ length: b.length + 1 }, (_, i) => i);
    for (let i = 1; i <= a.length; i += 1) {
      let previous = row[0];
      row[0] = i;
      for (let j = 1; j <= b.length; j += 1) {
        const current = row[j];
        row[j] = Math.min(row[j] + 1, row[j - 1] + 1, previous + (a[i - 1] === b[j - 1] ? 0 : 1));
        previous = current;
      }
    }
    return row[b.length];
  };
  let best = null;
  let bestDistance = Infinity;
  for (const candidate of known) {
    const d = distance(word, candidate);
    if (d < bestDistance) [best, bestDistance] = [candidate, d];
  }
  return best !== null && bestDistance <= Math.max(2, Math.floor(word.length / 3)) ? best : null;
}

const QUANTITY = /^(?:0|[1-9][0-9]{0,17})$/;

function quantity(value, what) {
  let text;
  if (typeof value === 'bigint') text = value.toString();
  else if (typeof value === 'number' && Number.isSafeInteger(value)) text = String(value);
  else if (typeof value === 'string') text = value;
  else throw new ToolError(`${what}: a quantity is a whole number`, 'pass an integer, a bigint, or a string of digits');
  if (!QUANTITY.test(text)) throw new ToolError(`${what}: \`${text}\` is not a quantity`, 'quantities are whole, not negative, and at most 18 digits');
  return text;
}

/**
 * Return a quote request for `lines` against a verified pricebook body.
 *
 * `lines` maps item id to quantity ({'api.call': 2500}), or is an array of [item, quantity]
 * pairs. Options: `mode` ('final' or 'cap'), `prior` (item id to the buyer's prior usage this
 * period, SPEC.md 8.3, for graduated items), `claims` (entitlement id to the digest of evidence you have
 * checked; SPEC.md section 8.4), `evaluatedAt` (seconds or a timestamp; default now), `nonce`.
 * An item or entitlement the pricebook does not have throws ToolError with a suggestion.
 */
export function buildRequest(pricebook, lines, { mode = 'final', claims = null, prior = null, evaluatedAt = null, nonce = null } = {}) {
  validatePricebook(pricebook);
  const items = pricebook.items.map((item) => item.id);
  const offered = (pricebook.entitlements ?? []).map((entitlement) => entitlement.id);
  const pairs = Array.isArray(lines) ? lines : Object.entries(lines);
  if (pairs.length === 0) throw new ToolError('a request needs at least one line', "pass the items to buy, for example {'api.call': 1000}");
  const remaining = new Map(Object.entries(prior ?? {}));
  const outLines = pairs.map(([item, count]) => {
    if (!items.includes(item)) {
      const guess = closest(String(item), items);
      throw new ToolError(`the pricebook has no item \`${item}\``, guess ? `did you mean \`${guess}\`?` : `it has: ${[...items].sort().join(', ')}`);
    }
    const line = { item, quantity: quantity(count, `item \`${item}\``) };
    if (remaining.has(item)) {
      if (!(pricebook.profiles ?? []).includes('usage')) {
        throw new ToolError(
          `prior usage was given for \`${item}\`, but this pricebook does not count usage`,
          'its tiers apply within one order; prior usage needs a pricebook with the usage profile (SPEC.md 4.9)',
        );
      }
      line.prior_quantity = quantity(remaining.get(item), `prior quantity of \`${item}\``);
      remaining.delete(item);
    }
    return line;
  });
  if (remaining.size > 0) throw new ToolError(`prior usage was given for \`${[...remaining.keys()][0]}\`, which is not on the order`);
  const at = evaluatedAt ?? Math.floor(Date.now() / 1000);
  const request = {
    spec: SPEC,
    pricebook_digest: digest(pricebook),
    asset: pricebook.asset.code,
    evaluated_at: typeof at === 'number' ? formatTime(at) : at,
    nonce: nonce ?? randomBytes(16).toString('base64url'),
    mode,
    lines: outLines,
  };
  const claimed = Object.entries(claims ?? {});
  if (claimed.length > 0) {
    for (const [id] of claimed) {
      if (!offered.includes(id)) {
        const guess = closest(id, offered);
        throw new ToolError(`the pricebook offers no entitlement \`${id}\``, guess ? `did you mean \`${guess}\`?` : '');
      }
    }
    request.entitlements = claimed.map(([id, proofDigest]) => ({ id, proof_digest: proofDigest }));
  }
  validateRequest(request);
  return request;
}
