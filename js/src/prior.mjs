// Check the prior usage a receipt assumed against the seller's figure (SPEC.md 9.6).
//
// A graduated price depends on how much the buyer has already used, and the buyer states that
// number itself. Recomputing a receipt cannot tell whether it was true. This takes the
// seller's figure for each graduated item and prices the request again with it: a line passes
// when its net comes out the same, whichever number the buyer wrote.

import { PricebookError } from './canonical.mjs';
import { evaluate } from './evaluate.mjs';
import { ToolError } from './request.mjs';
import { hasProfile } from './schema.mjs';

const WHOLE = /^(?:0|[1-9][0-9]*)$/;

function figure(value, item) {
  let text;
  if (typeof value === 'bigint') text = value.toString();
  else if (typeof value === 'number' && Number.isSafeInteger(value)) text = String(value);
  else if (typeof value === 'string') text = value;
  else throw new ToolError(`prior usage of \`${item}\`: a whole number is needed`, 'pass an integer, a bigint, or a string of digits');
  if (!WHOLE.test(text)) {
    throw new ToolError(`prior usage of \`${item}\`: \`${text}\` is not a whole number of units`, 'prior usage is whole and not negative');
  }
  return text;
}

/**
 * Step 6 of SPEC.md 9.3 for the graduated items in `recorded`.
 *
 * `recorded` maps an item id to the seller's figure for the buyer's prior usage of it just
 * before the seller accepts this receipt (not counting the receipt itself). Returns one entry
 * per graduated line whose item is in `recorded`, in receipt order.
 */
export function checkPriorUsage(pricebook, request, receipt, recorded) {
  if (receipt?.outcome !== 'quoted') throw new ToolError('only a quoted receipt has prices to check');
  if (!hasProfile(pricebook, 'usage')) {
    throw new ToolError(
      'this pricebook does not count usage, so there is no prior usage to check',
      'its tiers apply within one order (SPEC.md 4.9)',
    );
  }
  const graduated = new Set(receipt.lines.filter((line) => line.model === 'graduated').map((line) => line.item));
  const entries = recorded instanceof Map ? [...recorded.entries()] : Object.entries(recorded ?? {});
  const figures = new Map();
  for (const [item, value] of entries) {
    if (!graduated.has(item)) {
      throw new ToolError(`\`${item}\` is not a graduated line of this receipt`, 'prior usage only matters for graduated items');
    }
    figures.set(item, figure(value, item));
  }
  const again = structuredClone(request);
  for (const line of again.lines) {
    if (figures.has(line.item)) line.prior_quantity = figures.get(line.item);
  }
  let repriced;
  try {
    repriced = evaluate(pricebook, again);
  } catch (error) {
    if (error instanceof PricebookError) {
      repriced = { outcome: 'rejected', reason: error.reason, lines: [] };
    } else {
      throw error;
    }
  }
  const nets = new Map(repriced.outcome === 'quoted' ? repriced.lines.map((line) => [line.item, line.net]) : []);
  const out = [];
  for (const line of receipt.lines) {
    if (!figures.has(line.item)) continue;
    const netAtRecorded = nets.get(line.item) ?? null;
    const entry = {
      item: line.item,
      stated: line.prior_quantity,
      recorded: figures.get(line.item),
      net: line.net,
      net_at_recorded: netAtRecorded,
      passes: netAtRecorded === line.net,
    };
    if (repriced.outcome !== 'quoted') entry.rejected = repriced.reason;
    out.push(entry);
  }
  return out;
}
