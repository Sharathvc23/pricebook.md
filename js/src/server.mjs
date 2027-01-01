// Seller-side receipt acceptance, archive lookup, replay protection and usage tracking
// (SPEC.md sections 9.3, 9.6, 11 "Accepting seller" and 12). Zero external dependencies.

import { readdir, readFile } from 'node:fs/promises';
import { join } from 'node:path';
import { PricebookError, digest, strictParse } from './canonical.mjs';
import { CLOCK_ALLOWANCE_SECONDS, checkReceipt } from './check.mjs';
import { checkOrigin } from './fetch.mjs';
import { ToolError } from './request.mjs';
import { bookOf, formatTime, hasProfile, parseTime, validateRequest } from './schema.mjs';
import { trustedKeys, verifyFile } from './verify.mjs';

function defaultPeriod(nowTs) {
  const d = new Date(nowTs * 1000);
  return `${String(d.getUTCFullYear()).padStart(4, '0')}-${String(d.getUTCMonth() + 1).padStart(2, '0')}`;
}

function resolveNow(value) {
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

/**
 * In-memory archive of a seller's signed pricebook files (current and recently replaced)
 * paired with the live key set. Calling `setKeys` immediately applies `min_serial` withdrawals
 * or key removals to subsequent acceptances.
 */
export class PricebookArchive {
  constructor(origin, keys, files = []) {
    checkOrigin(origin);
    this.origin = origin;
    this._keys = null;
    this._entries = new Map();
    this.setKeys(keys);
    for (const file of files) this.addFile(file);
  }

  setKeys(keys) {
    const parsed = keys instanceof Uint8Array ? strictParse(keys) : keys;
    trustedKeys(parsed);
    this._keys = keys instanceof Uint8Array ? Buffer.from(keys) : structuredClone(parsed);
  }

  currentKeys() {
    return this._keys;
  }

  addFile(data, { verify = true } = {}) {
    const raw = Buffer.from(data);
    let body;
    let pbDigest;
    if (verify) {
      const checked = verifyFile(raw, this._keys, null, this.origin);
      if (checked.result !== 'verified') {
        throw new PricebookError(checked.reason, `pricebook file for ${this.origin} was refused`);
      }
      body = checked.pricebook;
      pbDigest = checked.pricebook_digest;
    } else {
      const doc = strictParse(raw);
      if (doc === null || typeof doc !== 'object' || doc.pricebook === null || typeof doc.pricebook !== 'object') {
        throw new PricebookError('schema_invalid', 'file is not a signed pricebook');
      }
      body = doc.pricebook;
      if (body.seller?.origin !== this.origin) throw new PricebookError('origin_mismatch');
      pbDigest = digest(body);
    }
    const book = bookOf(body);
    this._entries.set(pbDigest, { bytes: raw, book, body });
    return pbDigest;
  }

  get(pricebookDigest) {
    return this._entries.get(pricebookDigest) ?? null;
  }

  digests() {
    return [...this._entries.keys()];
  }

  static async fromDirectory(origin, siteDir, { archiveDir = null, verify = true } = {}) {
    const keysPath = join(siteDir, '.well-known', 'pricebook-keys.json');
    let keysBytes;
    try {
      keysBytes = await readFile(keysPath);
    } catch {
      throw new ToolError(`cannot find ${keysPath}`, 'point siteDir at the folder written by pricebook build');
    }
    const archive = new PricebookArchive(origin, keysBytes);
    try {
      archive.addFile(await readFile(join(siteDir, '.well-known', 'pricebook.json')), { verify });
    } catch (error) {
      if (error?.code !== 'ENOENT') throw error;
    }
    for (const dir of [join(siteDir, '.well-known', 'pricebook'), archiveDir].filter(Boolean)) {
      let names;
      try {
        names = (await readdir(dir)).filter((n) => n.endsWith('.json')).sort();
      } catch (error) {
        if (error?.code === 'ENOENT') continue;
        throw error;
      }
      for (const name of names) {
        archive.addFile(await readFile(join(dir, name)), { verify });
      }
    }
    return archive;
  }
}

/**
 * In-memory receipt store with per-buyer async serialization (SPEC.md 9.6 "One receipt at a
 * time"), replay tracking (SPEC.md 12), and BigInt cumulative billable usage per (buyer, period, item).
 */
export class MemoryReceiptStore {
  constructor() {
    this._queues = new Map();
    this._accepted = new Map();
    this._usage = new Map();
  }

  async runForBuyer(buyerId, fn) {
    const key = buyerId ?? '__global__';
    const prev = this._queues.get(key) ?? Promise.resolve();
    let release;
    const next = new Promise((resolve) => {
      release = resolve;
    });
    const tail = prev.then(() => next);
    this._queues.set(key, tail);
    await prev;
    try {
      return await fn();
    } finally {
      release();
      if (this._queues.get(key) === tail) this._queues.delete(key);
    }
  }

  async hasAccepted(receiptDigest) {
    return this._accepted.has(receiptDigest);
  }

  acceptedRecord(receiptDigest) {
    const rec = this._accepted.get(receiptDigest);
    return rec ? { ...rec, billable: { ...rec.billable } } : null;
  }

  async getUsage(buyerId, period, items = null) {
    const bucket = this._usage.get(`${buyerId}\0${period}`) ?? new Map();
    const out = Object.create(null);
    if (items === null) {
      for (const [item, count] of bucket.entries()) out[item] = count.toString();
      return Object.assign({}, out);
    }
    for (const item of items) out[item] = (bucket.get(item) ?? 0n).toString();
    return Object.assign({}, out);
  }

  async recordAcceptance({ receiptDigest, buyerId, period, acceptedAt, billable }) {
    if (this._accepted.has(receiptDigest)) return false;
    const savedBillable = Object.create(null);
    for (const [item, count] of Object.entries(billable ?? {})) savedBillable[item] = String(count);
    this._accepted.set(receiptDigest, {
      receipt_digest: receiptDigest,
      buyer_id: buyerId,
      period,
      accepted_at: acceptedAt,
      billable: Object.assign({}, savedBillable),
    });
    if (buyerId !== null && period !== null) {
      const entries = Object.entries(savedBillable);
      if (entries.length > 0) {
        const key = `${buyerId}\0${period}`;
        let bucket = this._usage.get(key);
        if (!bucket) {
          bucket = new Map();
          this._usage.set(key, bucket);
        }
        for (const [item, count] of entries) {
          bucket.set(item, (bucket.get(item) ?? 0n) + BigInt(count));
        }
      }
    }
    return true;
  }
}

/** Verify and accept buyer receipts for a seller origin (SPEC.md 9.3, 9.6, 11, 12). */
export class SellerAcceptor {
  constructor(
    archive,
    store = new MemoryReceiptStore(),
    { verifyEntitlement = null, clockAllowance = CLOCK_ALLOWANCE_SECONDS, defaultPeriod: periodFn = defaultPeriod } = {},
  ) {
    this.archive = archive;
    this.store = store;
    this.verifyEntitlement = verifyEntitlement;
    this.clockAllowance = clockAllowance;
    this.defaultPeriod = periodFn;
  }

  async priorUsage(buyerId, { period = null, items = null, now = null } = {}) {
    const activePeriod = period ?? this.defaultPeriod(resolveNow(now));
    return this.store.getUsage(buyerId, activePeriod, items);
  }

  async accept(request, receipt, { buyerId = null, period = null, now = null, verifyEntitlement = null } = {}) {
    const nowTs = resolveNow(now);
    const activePeriod = period ?? this.defaultPeriod(nowTs);
    const entChecker = verifyEntitlement ?? this.verifyEntitlement;

    let reqObj;
    try {
      reqObj = request instanceof Uint8Array ? strictParse(request) : request;
      validateRequest(reqObj);
    } catch (error) {
      if (error instanceof PricebookError) {
        return { accepted: false, failed_step: 2, reason: error.reason, problem: error.message };
      }
      throw error;
    }

    const entry = this.archive.get(reqObj.pricebook_digest);
    if (entry === null) {
      return {
        accepted: false,
        failed_step: 1,
        reason: 'unknown_pricebook',
        problem: `pricebook ${reqObj.pricebook_digest} is not in this seller's archive`,
      };
    }

    const graduatedIds = new Set(entry.body.items.filter((i) => i.model === 'graduated').map((i) => i.id));
    const needsUsage = hasProfile(entry.body, 'usage') && reqObj.lines.some((line) => graduatedIds.has(line.item));
    if (needsUsage && !buyerId) {
      return {
        accepted: false,
        failed_step: 6,
        reason: 'buyer_required',
        problem: 'this receipt has a graduated line under the usage profile and requires buyerId (SPEC.md 9.6)',
      };
    }

    return this.store.runForBuyer(buyerId, async () => {
      // Cheap pre-check of steps 1, 3, replay, and 4 before invoking async entitlement or usage store lookups.
      const keys = this.archive.currentKeys();
      const pre = checkReceipt(entry.bytes, keys, reqObj, receipt, {
        origin: this.archive.origin,
        book: entry.book,
        now: nowTs,
        clockAllowance: this.clockAllowance,
      });

      if (pre.result === 'failed' && pre.failed_step === 1) {
        return {
          accepted: false,
          failed_step: 1,
          reason: pre.reason,
          problem: `pricebook failed verification: ${pre.reason}`,
          check: pre,
        };
      }
      if (pre.outcome !== 'quoted') {
        return {
          accepted: false,
          failed_step: 3,
          reason: 'receipt_rejected',
          problem: `only a quoted receipt can be accepted (evaluator returned rejected: ${pre.reason})`,
          check: pre,
        };
      }
      if (!pre.recomputes) {
        return {
          accepted: false,
          failed_step: 3,
          reason: 'step_3_failed',
          problem: pre.problem ?? 'the receipt is not what this pricebook and request produce',
          check: pre,
        };
      }

      const receiptDigest = pre.receipt_digest;
      if (await this.store.hasAccepted(receiptDigest)) {
        return {
          accepted: false,
          reason: 'already_accepted',
          problem: 'this receipt has already been accepted (SPEC.md 12)',
          receipt_digest: receiptDigest,
          check: pre,
        };
      }
      if (pre.live === false) {
        return {
          accepted: false,
          failed_step: 4,
          reason: 'step_4_failed',
          problem: pre.problem ?? 'the quote is not live at the time checked',
          check: pre,
        };
      }

      // Now run async step 5 (entitlements) and step 6 (prior usage) only for live, verified, non-replayed receipts.
      let syncEnt = null;
      if (entChecker !== null) {
        const offered = new Map((entry.body.entitlements ?? []).map((e) => [e.id, e]));
        const decisions = new Map();
        for (const claim of reqObj.entitlements ?? []) {
          if (offered.has(claim.id)) {
            decisions.set(
              `${claim.id}\0${claim.proof_digest}`,
              Boolean(await entChecker(claim.id, claim.proof_digest, offered.get(claim.id))),
            );
          }
        }
        syncEnt = (id, proofDigest) => Boolean(decisions.get(`${id}\0${proofDigest}`));
      }

      let priorSnapshot = null;
      if (needsUsage && buyerId !== null) {
        const orderedGraduated = reqObj.lines.filter((line) => graduatedIds.has(line.item)).map((line) => line.item);
        const usage = await this.store.getUsage(buyerId, activePeriod, orderedGraduated);
        priorSnapshot = (items) => {
          const out = new Map();
          for (const item of items) out.set(item, Object.hasOwn(usage, item) ? usage[item] : '0');
          return out;
        };
      }

      const checked =
        syncEnt !== null || priorSnapshot !== null
          ? checkReceipt(entry.bytes, keys, reqObj, receipt, {
              origin: this.archive.origin,
              book: entry.book,
              now: nowTs,
              clockAllowance: this.clockAllowance,
              prior: priorSnapshot,
              verifyEntitlement: syncEnt,
            })
          : pre;

      if (checked.result === 'incomplete') {
        return {
          accepted: false,
          failed_step: 5,
          reason: 'entitlement_unverified',
          problem: 'request claims an entitlement, but no verifyEntitlement callback was provided (SPEC.md 9.3 step 5)',
          check: checked,
        };
      }
      if (checked.result !== 'holds') {
        return {
          accepted: false,
          failed_step: checked.failed_step,
          reason: `step_${checked.failed_step}_failed`,
          problem: checked.problem ?? 'receipt failed verification',
          check: checked,
        };
      }

      const billableMap = new Map();
      if (checked.mode === 'final' && buyerId !== null) {
        for (const line of checked.receipt.lines) {
          if (Object.hasOwn(line, 'billable_quantity')) {
            billableMap.set(line.item, (billableMap.get(line.item) ?? 0n) + BigInt(line.billable_quantity));
          }
        }
      }
      const billable = Object.create(null);
      for (const [item, total] of billableMap.entries()) billable[item] = total.toString();

      const acceptedAt = formatTime(nowTs);
      const recordedNew = await this.store.recordAcceptance({
        receiptDigest,
        buyerId,
        period: buyerId !== null ? activePeriod : null,
        acceptedAt,
        billable: Object.assign({}, billable),
      });
      if (!recordedNew) {
        return {
          accepted: false,
          reason: 'already_accepted',
          problem: 'this receipt has already been accepted (SPEC.md 12)',
          receipt_digest: receiptDigest,
          check: checked,
        };
      }

      return {
        accepted: true,
        receipt_digest: receiptDigest,
        pricebook_digest: checked.pricebook_digest,
        request_digest: checked.request_digest,
        accepted_at: acceptedAt,
        book: entry.book,
        serial: checked.serial,
        asset: checked.asset,
        mode: checked.mode,
        total: checked.total,
        buyer_id: buyerId,
        period: buyerId !== null ? activePeriod : null,
        receipt: checked.receipt,
        check: checked,
      };
    });
  }
}
