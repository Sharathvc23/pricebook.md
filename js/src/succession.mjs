// Supersession of one pricebook by another (SPEC.md §10).

import { PricebookError, digest } from './canonical.mjs';
import { validatePricebook } from './schema.mjs';

/**
 * Compare a verified candidate body with the last accepted one from the same origin.
 * `known` is {serial, digest} or null on first contact. Returns "first", "unchanged" or
 * "advanced". Throws PricebookError serial_rollback, serial_conflict or previous_mismatch.
 */
export function checkSuccession(known, candidate) {
  validatePricebook(candidate);
  if (known === null) return 'first';
  const serial = candidate.serial;
  if (serial < known.serial) throw new PricebookError('serial_rollback');
  if (serial === known.serial) {
    if (digest(candidate) !== known.digest) throw new PricebookError('serial_conflict');
    return 'unchanged';
  }
  if (serial === known.serial + 1 && candidate.previous !== known.digest) throw new PricebookError('previous_mismatch');
  return 'advanced';
}
