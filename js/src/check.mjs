// Check a quote receipt against a signed pricebook and request (SPEC.md §9.3).
// Mirrors python/pricebook/check.py: works on bytes/objects/digests in hand with no network I/O.

import { MAX_RECEIPT_BYTES, PricebookError, canonicalize, digest, strictParse } from './canonical.mjs';
import { evaluate } from './evaluate.mjs';
import { checkPriorUsage } from './prior.mjs';
import { ToolError } from './request.mjs';
import { formatTime, parseTime } from './schema.mjs';
import { verifyFile } from './verify.mjs';

export const CLOCK_ALLOWANCE_SECONDS = 60;

function parseNow(value) {
  if (value === null || value === undefined) return Math.floor(Date.now() / 1000);
  if (typeof value === 'number' && Number.isSafeInteger(value)) return value;
  if (typeof value === 'string') {
    try {
      return parseTime(value);
    } catch {
      throw new ToolError(`\`${value}\` is not a UTC timestamp`, 'use YYYY-MM-DDTHH:MM:SSZ');
    }
  }
  throw new ToolError('`now` must be an epoch integer or a UTC timestamp (YYYY-MM-DDTHH:MM:SSZ)');
}

function stripTrailingNewlines(bytes) {
  let end = bytes.length;
  while (end > 0 && (bytes[end - 1] === 0x0a || bytes[end - 1] === 0x0d)) end -= 1;
  return bytes.subarray(0, end);
}

function matchesReceipt(claimed, expectedBytes, expectedDigest) {
  if (typeof claimed === 'string') return claimed === expectedDigest;
  if (claimed instanceof Uint8Array) {
    const raw = Buffer.from(claimed);
    if (Buffer.compare(stripTrailingNewlines(raw), expectedBytes) === 0) return true;
    try {
      return Buffer.compare(canonicalize(strictParse(raw, MAX_RECEIPT_BYTES)), expectedBytes) === 0;
    } catch (error) {
      if (error instanceof PricebookError) return false;
      throw error;
    }
  }
  if (claimed !== null && typeof claimed === 'object' && !Array.isArray(claimed)) {
    try {
      return Buffer.compare(canonicalize(claimed), expectedBytes) === 0;
    } catch (error) {
      if (error instanceof PricebookError) return false;
      throw error;
    }
  }
  throw new ToolError('receipt must be bytes, an object, or a sha256 digest string');
}

/**
 * Run SPEC.md section 9.3 steps 1 to 6 on a receipt.
 *
 * `file` is the signed pricebook file bytes. `keys` is the seller's JWK Set (bytes or object).
 * `request` is the quote request (bytes or object). `receipt` is the claimed receipt as
 * canonical/JSON bytes, an object, or its `sha256:...` digest string.
 *
 * Step 1 failures return `{ result: 'failed', failed_step: 1, reason }`.
 * Step 2 failures (malformed or invalid request) throw `PricebookError`.
 */
export function checkReceipt(
  file,
  keys,
  request,
  receipt,
  {
    origin = null,
    book = null,
    pin = null,
    now = null,
    historical = false,
    clockAllowance = CLOCK_ALLOWANCE_SECONDS,
    prior = null,
    verifyEntitlement = null,
  } = {},
) {
  const verified = verifyFile(file, keys, pin, origin, book);
  if (verified.result !== 'verified') {
    return { result: 'failed', failed_step: 1, reason: verified.reason };
  }

  const body = verified.pricebook;
  const reqObj = request instanceof Uint8Array ? strictParse(request) : request;
  const computed = evaluate(body, reqObj);
  const expected = canonicalize(computed);
  const receiptDigest = digest(computed);
  const recomputes = matchesReceipt(receipt, expected, receiptDigest);

  const out = {
    recomputes,
    receipt_digest: receiptDigest,
    pricebook_digest: computed.pricebook_digest,
    request_digest: computed.request_digest,
    outcome: computed.outcome,
    reason: computed.reason,
    origin_checked: origin !== null,
    pin_checked: pin !== null,
  };
  const outstanding = [];
  let live = null;
  const entitlementChecks = [];

  if (computed.outcome === 'quoted') {
    Object.assign(out, {
      seller_origin: computed.seller_origin,
      serial: computed.serial,
      asset: computed.asset,
      mode: computed.mode,
      total: computed.total,
      evaluated_at: computed.evaluated_at,
      expires_at: computed.expires_at,
    });
    if (!historical) {
      const checkedTs = parseNow(now);
      const starts = parseTime(computed.evaluated_at);
      const ends = starts + body.quote_ttl_seconds;
      live = checkedTs >= starts - clockAllowance && checkedTs < ends;
      out.checked_at = formatTime(checkedTs);
    }

    if (recomputes && (historical || Boolean(live))) {
      const offered = new Map((body.entitlements ?? []).map((ent) => [ent.id, ent]));
      for (const claim of reqObj.entitlements ?? []) {
        if (verifyEntitlement === null) {
          outstanding.push({
            check: 'entitlement_evidence',
            entitlement: claim.id,
            proof_digest: claim.proof_digest,
          });
        } else {
          const ok = Boolean(verifyEntitlement(claim.id, claim.proof_digest, offered.get(claim.id)));
          entitlementChecks.push({ id: claim.id, proof_digest: claim.proof_digest, passes: ok });
        }
      }
      if (entitlementChecks.length > 0) out.entitlements = entitlementChecks;

      const graduatedItems = computed.lines.filter((line) => Object.hasOwn(line, 'prior_quantity')).map((line) => line.item);
      let recorded = null;
      if (typeof prior === 'function') {
        if (graduatedItems.length > 0) recorded = prior(graduatedItems);
      } else if (prior !== null) {
        recorded = prior;
      }
      const recordedMap =
        recorded instanceof Map ? recorded : recorded !== null && recorded !== undefined ? new Map(Object.entries(recorded)) : new Map();

      if (recordedMap.size > 0) {
        out.prior_usage = checkPriorUsage(body, reqObj, computed, recordedMap);
      }
      for (let i = 0; i < reqObj.lines.length; i += 1) {
        const asked = reqObj.lines[i];
        const priced = computed.lines[i];
        if (Object.hasOwn(priced, 'prior_quantity') && !recordedMap.has(priced.item)) {
          outstanding.push({
            check: 'prior_usage',
            item: priced.item,
            prior_quantity: priced.prior_quantity,
            stated: Object.hasOwn(asked, 'prior_quantity'),
          });
        }
      }
    }
  } else if (prior !== null && typeof prior !== 'function') {
    const size = prior instanceof Map ? prior.size : Object.keys(prior).length;
    if (size > 0) throw new ToolError('--prior checks the prices of a quoted receipt; this one was rejected');
  }

  out.live = live;
  out.outstanding = outstanding;
  const failedEntitlements = entitlementChecks.filter((entry) => !entry.passes);
  const wrongPrior = (out.prior_usage ?? []).filter((entry) => !entry.passes);

  const passes =
    recomputes &&
    (historical || computed.outcome !== 'quoted' || Boolean(live)) &&
    failedEntitlements.length === 0 &&
    wrongPrior.length === 0;
  const verdict = !passes ? 'failed' : outstanding.length > 0 ? 'incomplete' : 'holds';
  const result = { result: verdict, ...out, receipt: computed };

  if (!recomputes) {
    result.failed_step = 3;
    result.problem = 'the receipt is not what this pricebook and request produce';
  } else if (live === false) {
    result.failed_step = 4;
    result.problem = 'the quote is not live at the time checked: it has expired, or it is dated in the future';
  } else if (failedEntitlements.length > 0) {
    result.failed_step = 5;
    result.problem = `entitlement \`${failedEntitlements[0].id}\` was not proved (SPEC.md 9.3 step 5)`;
  } else if (wrongPrior.length > 0) {
    result.failed_step = 6;
    const entry = wrongPrior[0];
    if (Object.hasOwn(entry, 'rejected')) {
      result.problem = `with the seller's figures for prior usage the order cannot be priced: ${entry.rejected} (SPEC.md 9.6)`;
    } else {
      result.problem = `prior usage of ${entry.item}: the receipt states ${entry.stated}, the seller's figure is ${entry.recorded}, which prices the line at ${entry.net_at_recorded}, not ${entry.net} (SPEC.md 9.6)`;
    }
  }
  return result;
}
