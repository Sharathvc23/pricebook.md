// Structural validation of pricebook bodies, signed files and quote requests (SPEC.md §4, §7).
// Mirrors python/pricebook/schema.py rule for rule.

import { PricebookError } from './canonical.mjs';

export const SPEC = 'pricebook.md/0.2';

const ID = /^[a-z0-9][a-z0-9._-]{0,63}$/;
const AMOUNT = /^(?:0|[1-9][0-9]{0,29})$/;
const QUANTITY = /^(?:0|[1-9][0-9]{0,17})$/;
const DIGEST = /^sha256:[0-9a-f]{64}$/;
const TIME = /^([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})Z$/;
const LABEL = '[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?';
const ORIGIN = new RegExp(`^https://(${LABEL}(?:\\.${LABEL})*)(?::([1-9][0-9]{0,4}))?$`);
const ASSET_CODE = /^[A-Z0-9]{2,12}$/;
const UNIT = /^[a-z0-9_]{1,32}$/;
const PERIOD = /^P[1-9][0-9]{0,3}[DWMY]$/;
const NONCE = /^[A-Za-z0-9_-]{22,86}$/;
const KEY_ID = /^[A-Za-z0-9_-]{43}$/;
const ALG = /^[A-Za-z0-9-]{1,32}$/;
const SIG = /^[A-Za-z0-9_-]{1,131072}$/;
const BOOK = /^[a-z0-9][a-z0-9-]{0,31}$/;

const MODELS = ['fixed', 'per_unit', 'graduated', 'volume'];
const MAX_ITEMS = 1024;
const MAX_BANDS = 64;
const MAX_ENTITLEMENTS = 64;
const MAX_LINES = 256;
const MAX_SIGNATURES = 8;
const MAX_TTL_SECONDS = 2_592_000;
const MAX_PROFILES = 8;
const PROFILES = ['usage'];
export const DEFAULT_BOOK = 'default';

class Fail extends Error {}

const fail = (detail) => {
  throw new Fail(detail);
};
const isObject = (value) => value !== null && typeof value === 'object' && !Array.isArray(value);
const has = (object, key) => Object.hasOwn(object, key);

function obj(value, where, required, optional = []) {
  if (!isObject(value)) fail(`${where}: not an object`);
  for (const key of Object.keys(value)) {
    if (!required.includes(key) && !optional.includes(key)) fail(`${where}: unknown member ${key}`);
  }
  for (const key of required) {
    if (!has(value, key)) fail(`${where}: missing member ${key}`);
  }
  return value;
}

function match(value, pattern, where) {
  if (typeof value !== 'string' || !pattern.test(value)) fail(`${where}: bad value`);
  return value;
}

function text(value, where, limit) {
  if (typeof value !== 'string') fail(`${where}: bad text`);
  const length = [...value].length;
  if (length < 1 || length > limit) fail(`${where}: bad text`);
  return value;
}

function int(value, where, low, high) {
  if (typeof value !== 'number' || !Number.isSafeInteger(value) || value < low || value > high) fail(`${where}: bad integer`);
  return value;
}

function list(value, where, low, high) {
  if (!Array.isArray(value) || value.length < low || value.length > high) fail(`${where}: bad array`);
  return value;
}

/** https:// host, then a port only when it is not 443. Lower case, no path. */
function origin(value) {
  const m = typeof value === 'string' ? ORIGIN.exec(value) : null;
  if (m === null || m[1].length > 253) fail('seller.origin: bad value');
  if (m[2] !== undefined && (m[2] === '443' || Number(m[2]) > 65535)) fail('seller.origin: bad port');
}

/** Whether `value` is a seller origin: https://, a lower-case host name, and a port only when it is not 443. */
export function isOrigin(value) {
  try {
    origin(value);
    return true;
  } catch (error) {
    if (error instanceof Fail) return false;
    throw error;
  }
}

/** Seconds since the Unix epoch for a YYYY-MM-DDTHH:MM:SSZ timestamp, or throw. */
export function parseTime(value) {
  const m = typeof value === 'string' ? TIME.exec(value) : null;
  if (m === null) fail('bad timestamp');
  const [year, month, day, hour, minute, second] = m.slice(1).map(Number);
  if (year < 2000 || year > 9998) fail('timestamp year out of range');
  const ms = Date.UTC(year, month - 1, day, hour, minute, second);
  if (formatTime(ms / 1000) !== value) fail('bad timestamp');
  return ms / 1000;
}

export function formatTime(epochSeconds) {
  return `${new Date(epochSeconds * 1000).toISOString().slice(0, 19)}Z`;
}

function item(value, where) {
  if (!isObject(value)) fail(`${where}: not an object`);
  const model = has(value, 'model') ? value.model : undefined;
  if (!MODELS.includes(model)) fail(`${where}: unknown model`);
  const common = ['description', 'unit'];
  const metered = ['minimum_quantity', 'minimum_charge', 'maximum_charge'];
  if (model === 'fixed') {
    obj(value, where, ['id', 'model', 'amount'], [...common, 'period']);
    match(value.amount, AMOUNT, `${where}.amount`);
    if (has(value, 'period')) match(value.period, PERIOD, `${where}.period`);
  } else if (model === 'per_unit') {
    obj(value, where, ['id', 'model', 'per', 'amount'], [...common, ...metered]);
    match(value.amount, AMOUNT, `${where}.amount`);
  } else {
    obj(value, where, ['id', 'model', 'per', 'bands'], [...common, ...metered]);
    let previous = 0n;
    const bands = list(value.bands, `${where}.bands`, 1, MAX_BANDS);
    bands.forEach((band, index) => {
      obj(band, `${where}.bands[${index}]`, ['up_to', 'amount']);
      match(band.amount, AMOUNT, `${where}.bands[${index}].amount`);
      if (band.up_to === null) {
        if (index !== bands.length - 1) fail(`${where}.bands[${index}]: open band is not last`);
      } else {
        const upTo = BigInt(match(band.up_to, QUANTITY, `${where}.bands[${index}].up_to`));
        if (upTo <= previous) fail(`${where}.bands[${index}]: up_to does not increase`);
        previous = upTo;
      }
    });
  }
  match(value.id, ID, `${where}.id`);
  if (has(value, 'description')) text(value.description, `${where}.description`, 500);
  if (has(value, 'unit')) match(value.unit, UNIT, `${where}.unit`);
  if (model !== 'fixed') {
    if (BigInt(match(value.per, QUANTITY, `${where}.per`)) < 1n) fail(`${where}.per: zero`);
    if (has(value, 'minimum_quantity')) match(value.minimum_quantity, QUANTITY, `${where}.minimum_quantity`);
    for (const key of ['minimum_charge', 'maximum_charge']) {
      if (has(value, key)) match(value[key], AMOUNT, `${where}.${key}`);
    }
    if (has(value, 'minimum_charge') && has(value, 'maximum_charge')) {
      if (BigInt(value.minimum_charge) > BigInt(value.maximum_charge)) fail(`${where}: minimum_charge exceeds maximum_charge`);
    }
  }
  return value.id;
}

function body(value) {
  obj(
    value,
    'pricebook',
    ['spec', 'seller', 'serial', 'valid_from', 'valid_until', 'quote_ttl_seconds', 'asset', 'items'],
    ['previous', 'entitlements', 'extensions', 'book', 'profiles'],
  );
  if (value.spec !== SPEC) fail('spec: not the version string');
  const seller = obj(value.seller, 'seller', ['origin'], ['name']);
  origin(seller.origin);
  if (has(seller, 'name')) text(seller.name, 'seller.name', 200);
  const serial = int(value.serial, 'serial', 1, Number.MAX_SAFE_INTEGER);
  if (serial === 1) {
    if (has(value, 'previous')) fail('previous: present on serial 1');
  } else {
    if (!has(value, 'previous')) fail('previous: missing on serial above 1');
    match(value.previous, DIGEST, 'previous');
  }
  if (parseTime(value.valid_from) >= parseTime(value.valid_until)) fail('valid_from is not before valid_until');
  int(value.quote_ttl_seconds, 'quote_ttl_seconds', 1, MAX_TTL_SECONDS);
  const asset = obj(value.asset, 'asset', ['code', 'scale'], ['ref']);
  match(asset.code, ASSET_CODE, 'asset.code');
  int(asset.scale, 'asset.scale', 0, 30);
  if (has(asset, 'ref')) text(asset.ref, 'asset.ref', 200);
  const itemIds = new Set();
  list(value.items, 'items', 1, MAX_ITEMS).forEach((entry, index) => {
    const id = item(entry, `items[${index}]`);
    if (itemIds.has(id)) fail(`items[${index}]: duplicate id`);
    itemIds.add(id);
  });
  const entitlementIds = new Set();
  list(has(value, 'entitlements') ? value.entitlements : [], 'entitlements', 0, MAX_ENTITLEMENTS).forEach((entitlement, index) => {
    const where = `entitlements[${index}]`;
    obj(entitlement, where, ['id', 'discount_bps', 'items'], ['proof', 'description']);
    const id = match(entitlement.id, ID, `${where}.id`);
    if (entitlementIds.has(id)) fail(`${where}: duplicate id`);
    entitlementIds.add(id);
    int(entitlement.discount_bps, `${where}.discount_bps`, 1, 10000);
    const covered = new Set();
    for (const itemId of list(entitlement.items, `${where}.items`, 1, MAX_ITEMS)) {
      if (typeof itemId !== 'string' || !itemIds.has(itemId) || covered.has(itemId)) fail(`${where}.items: unknown or repeated item`);
      covered.add(itemId);
    }
    if (has(entitlement, 'proof')) match(entitlement.proof, ID, `${where}.proof`);
    if (has(entitlement, 'description')) text(entitlement.description, `${where}.description`, 500);
  });
  if (has(value, 'extensions') && !isObject(value.extensions)) fail('extensions: not an object');
  if (has(value, 'book') && match(value.book, BOOK, 'book') === DEFAULT_BOOK) fail('book: the default book is written by leaving book out');
  if (has(value, 'profiles')) {
    const named = new Set();
    for (const profile of list(value.profiles, 'profiles', 1, MAX_PROFILES)) {
      if (!PROFILES.includes(profile) || named.has(profile)) fail('profiles: unknown or repeated profile');
      named.add(profile);
    }
  }
}

/** The book a valid body belongs to (SPEC.md 4.8): its `book`, or 'default'. */
export function bookOf(body) {
  return has(body, 'book') ? body.book : DEFAULT_BOOK;
}

/** Whether a valid body uses `profile` (SPEC.md 4.9). */
export function hasProfile(body, profile) {
  return has(body, 'profiles') && body.profiles.includes(profile);
}

/** Whether `value` names a book: 'default', or a `book` a body may carry (SPEC.md 4.8). */
export function isBookName(value) {
  return typeof value === 'string' && BOOK.test(value);
}

function guarded(reason, check) {
  try {
    check();
  } catch (error) {
    if (error instanceof Fail) throw new PricebookError(reason, error.message);
    throw error;
  }
}

/** Throw unsupported_spec or schema_invalid unless the value is a valid pricebook body of this version. */
export function validatePricebook(value) {
  if (isObject(value) && has(value, 'spec') && typeof value.spec === 'string' && value.spec !== SPEC) {
    throw new PricebookError('unsupported_spec', value.spec.slice(0, 64));
  }
  guarded('schema_invalid', () => body(value));
}

/** Validate a signed pricebook file: {"pricebook": body, "signatures": [...]}. */
export function validateFile(document) {
  guarded('schema_invalid', () => {
    obj(document, 'file', ['pricebook', 'signatures']);
    list(document.signatures, 'signatures', 1, MAX_SIGNATURES).forEach((signature, index) => {
      const where = `signatures[${index}]`;
      obj(signature, where, ['alg', 'key_id', 'sig']);
      match(signature.alg, ALG, `${where}.alg`);
      match(signature.key_id, KEY_ID, `${where}.key_id`);
      match(signature.sig, SIG, `${where}.sig`);
    });
  });
  validatePricebook(document.pricebook);
}

/** Throw request_invalid unless the value is a valid quote request of this version. */
export function validateRequest(request) {
  guarded('request_invalid', () => {
    obj(request, 'request', ['spec', 'pricebook_digest', 'asset', 'evaluated_at', 'nonce', 'mode', 'lines'], ['entitlements']);
    if (request.spec !== SPEC) fail('spec: unsupported');
    match(request.pricebook_digest, DIGEST, 'pricebook_digest');
    match(request.asset, ASSET_CODE, 'asset');
    parseTime(request.evaluated_at);
    match(request.nonce, NONCE, 'nonce');
    if (request.mode !== 'final' && request.mode !== 'cap') fail('mode: unknown');
    list(request.lines, 'lines', 1, MAX_LINES).forEach((line, index) => {
      const where = `lines[${index}]`;
      obj(line, where, ['item', 'quantity'], ['prior_quantity']);
      match(line.item, ID, `${where}.item`);
      match(line.quantity, QUANTITY, `${where}.quantity`);
      if (has(line, 'prior_quantity')) match(line.prior_quantity, QUANTITY, `${where}.prior_quantity`);
    });
    list(has(request, 'entitlements') ? request.entitlements : [], 'entitlements', 0, MAX_ENTITLEMENTS).forEach((claim, index) => {
      const where = `entitlements[${index}]`;
      obj(claim, where, ['id', 'proof_digest']);
      match(claim.id, ID, `${where}.id`);
      match(claim.proof_digest, DIGEST, `${where}.proof_digest`);
    });
  });
}
