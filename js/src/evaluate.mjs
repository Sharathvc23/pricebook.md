// Pure quote evaluation (SPEC.md §8). No clock, no network, no state. All arithmetic is BigInt
// over non-negative integers; the only rounding is half-up, once per line gross and once per
// line discount.

import { digest } from './canonical.mjs';
import { SPEC, formatTime, hasProfile, parseTime, validatePricebook, validateRequest } from './schema.mjs';

export const AMOUNT_LIMIT = 10n ** 30n - 1n;

class Reject extends Error {
  constructor(reason) {
    super(reason);
    this.reason = reason;
  }
}

const has = (object, key) => Object.hasOwn(object, key);
const max = (a, b) => (a > b ? a : b);
const min = (a, b) => (a < b ? a : b);

/** Round the non-negative rational numerator / denominator to the nearest integer, ties up. */
export function roundHalfUp(numerator, denominator) {
  return (2n * numerator + denominator) / (2n * denominator);
}

function gross(item, line, mode, usage, out) {
  const model = item.model;
  const quantity = BigInt(line.quantity);
  if (has(line, 'prior_quantity') && (!usage || model !== 'graduated')) throw new Reject('prior_quantity_not_applicable');
  if (model === 'fixed') {
    if (quantity !== 1n) throw new Reject('invalid_quantity');
    if (has(item, 'period')) out.period = item.period;
    return BigInt(item.amount);
  }
  if (model === 'volume' && mode === 'cap') throw new Reject('cap_unavailable');

  const billable = max(quantity, BigInt(has(item, 'minimum_quantity') ? item.minimum_quantity : '0'));
  const per = BigInt(item.per);
  out.billable_quantity = billable.toString();
  out.per = item.per;
  let numerator = 0n;
  if (model === 'per_unit') {
    numerator = billable * BigInt(item.amount);
  } else {
    const bands = item.bands;
    const trace = [];
    const last = bands[bands.length - 1].up_to;
    if (model === 'graduated') {
      const start = BigInt(has(line, 'prior_quantity') ? line.prior_quantity : '0');
      const end = start + billable;
      if (usage) out.prior_quantity = start.toString();
      if (last !== null && end > BigInt(last)) throw new Reject('quantity_out_of_range');
      let lower = 0n;
      bands.forEach((band, index) => {
        const upper = band.up_to === null ? end : BigInt(band.up_to);
        const units = min(end, upper) - max(start, lower);
        if (units > 0n) {
          numerator += units * BigInt(band.amount);
          trace.push({ band: index + 1, quantity: units.toString(), amount: band.amount });
        }
        lower = upper;
      });
    } else if (billable > 0n) {
      if (last !== null && billable > BigInt(last)) throw new Reject('quantity_out_of_range');
      for (let index = 0; index < bands.length; index += 1) {
        const band = bands[index];
        if (band.up_to === null || billable <= BigInt(band.up_to)) {
          numerator = billable * BigInt(band.amount);
          trace.push({ band: index + 1, quantity: billable.toString(), amount: band.amount });
          break;
        }
      }
    }
    out.bands = trace;
  }

  let amount = roundHalfUp(numerator, per);
  if (has(item, 'minimum_charge')) amount = max(amount, BigInt(item.minimum_charge));
  if (has(item, 'maximum_charge')) amount = min(amount, BigInt(item.maximum_charge));
  if (amount > AMOUNT_LIMIT) throw new Reject('amount_overflow');
  return amount;
}

/**
 * Evaluate a quote request against a pricebook body and return the quote receipt.
 * Throws PricebookError (schema_invalid, unsupported_spec, request_invalid) when an input is
 * not well formed. Every other outcome, including refusal, is a receipt.
 */
export function evaluate(pricebook, request) {
  validatePricebook(pricebook);
  validateRequest(request);
  const pricebookDigest = digest(pricebook);
  const usage = hasProfile(pricebook, 'usage');
  const requestDigest = digest(request);
  const rejected = (reason) => ({
    spec: SPEC,
    outcome: 'rejected',
    reason,
    pricebook_digest: pricebookDigest,
    request_digest: requestDigest,
    evaluated_at: request.evaluated_at,
    nonce: request.nonce,
  });

  if (request.pricebook_digest !== pricebookDigest) return rejected('pricebook_mismatch');
  if (request.asset !== pricebook.asset.code) return rejected('asset_mismatch');
  const now = parseTime(request.evaluated_at);
  if (now < parseTime(pricebook.valid_from)) return rejected('not_yet_valid');
  if (now >= parseTime(pricebook.valid_until)) return rejected('expired');

  const offered = new Map((has(pricebook, 'entitlements') ? pricebook.entitlements : []).map((e) => [e.id, e]));
  const claimed = new Map();
  for (const claim of has(request, 'entitlements') ? request.entitlements : []) {
    if (!offered.has(claim.id)) return rejected('unknown_entitlement');
    if (claimed.has(claim.id)) return rejected('duplicate_entitlement');
    claimed.set(claim.id, offered.get(claim.id));
  }
  const claimedIds = [...claimed.keys()].sort();

  const items = new Map(pricebook.items.map((item) => [item.id, item]));
  const seen = new Set();
  const lines = [];
  let total = 0n;
  for (const line of request.lines) {
    const item = items.get(line.item);
    if (item === undefined) return rejected('unknown_item');
    if (seen.has(line.item)) return rejected('duplicate_item');
    seen.add(line.item);
    const out = { item: item.id, model: item.model, quantity: line.quantity };
    let amount;
    try {
      amount = gross(item, line, request.mode, usage, out);
    } catch (error) {
      if (error instanceof Reject) return rejected(error.reason);
      throw error;
    }
    let best = null;
    for (const id of claimedIds) {
      const entitlement = claimed.get(id);
      if (entitlement.items.includes(item.id) && (best === null || entitlement.discount_bps > best.discount_bps)) best = entitlement;
    }
    const discountBps = best === null ? 0 : best.discount_bps;
    let discount = roundHalfUp(amount * BigInt(discountBps), 10000n);
    // SPEC.md 8.4: no line nets below its minimum charge. amount >= minimum_charge, so discount >= 0.
    if (has(item, 'minimum_charge') && amount - discount < BigInt(item.minimum_charge)) discount = amount - BigInt(item.minimum_charge);
    if (best !== null) out.entitlement = best.id;
    out.gross = amount.toString();
    out.discount_bps = discountBps;
    out.discount = discount.toString();
    out.net = (amount - discount).toString();
    total += amount - discount;
    lines.push(out);
  }
  if (total > AMOUNT_LIMIT) return rejected('amount_overflow');

  return {
    spec: SPEC,
    outcome: 'quoted',
    reason: 'ok',
    pricebook_digest: pricebookDigest,
    request_digest: requestDigest,
    seller_origin: pricebook.seller.origin,
    serial: pricebook.serial,
    asset: { ...pricebook.asset },
    mode: request.mode,
    evaluated_at: request.evaluated_at,
    expires_at: formatTime(now + pricebook.quote_ttl_seconds),
    nonce: request.nonce,
    lines,
    total: total.toString(),
  };
}
