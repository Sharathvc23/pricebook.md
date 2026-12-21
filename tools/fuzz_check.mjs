// JavaScript half of tools/fuzz_diff.py. Reads the cases the Python side wrote, does the same
// work with the JavaScript implementation, and reports every difference.

import { readFileSync } from 'node:fs';
import { PricebookError, canonicalize, digest, evaluate, strictParse, validatePricebook, verifyFile } from '../js/src/index.mjs';

const outcome = (run) => {
  try {
    return { ok: true, canonical: canonicalize(run()).toString('utf-8') };
  } catch (error) {
    if (error instanceof PricebookError) return { ok: false, reason: error.reason };
    return { ok: false, reason: `CRASH ${error?.constructor?.name}: ${error?.message}` };
  }
};

// The reasons of SPEC.md section 3.1. Which one is reported for a document with several defects is open.
const READING = new Set(['too_large', 'invalid_utf8', 'malformed_json', 'duplicate_key', 'non_integer_number', 'integer_out_of_range', 'invalid_string', 'non_ascii_key', 'too_deep']);
const counts = { evaluate: 0, schema: 0, parse: 0, verify: 0 };
let differences = 0;
let reasonOnly = 0;
const shown = [];
const lines = readFileSync(process.argv[2], 'utf-8').split('\n').filter(Boolean);
for (const [index, text] of lines.entries()) {
  const record = JSON.parse(text);
  counts[record.kind] += 1;
  let got;
  if (record.kind === 'verify') {
    const want = record.expect;
    let result;
    try {
      result = verifyFile(Buffer.from(record.file_b64, 'base64'), record.keys, null, record.origin);
    } catch (error) {
      result = { result: `CRASH ${error?.message}` };
    }
    delete result.pricebook;
    const sameResult = result.result === want.result && result.pricebook_digest === want.pricebook_digest && result.key_id === want.key_id;
    if (sameResult && result.reason === want.reason) continue;
    if (sameResult && READING.has(result.reason) && READING.has(want.reason)) {
      reasonOnly += 1;
      continue;
    }
    differences += 1;
    if (shown.length < 5) shown.push({ case: index, kind: record.kind, python: want, javascript: result });
    continue;
  }
  if (record.kind === 'evaluate') got = outcome(() => evaluate(record.pricebook, record.request));
  else if (record.kind === 'schema') got = outcome(() => (validatePricebook(record.pricebook), digest(record.pricebook)));
  else got = outcome(() => strictParse(Buffer.from(record.input_b64, 'base64')));
  const want = record.expect;
  if (got.ok === want.ok && got.canonical === want.canonical && got.reason === want.reason) continue;
  const crashed = !got.ok && got.reason.startsWith('CRASH');
  if (record.kind === 'parse' && !got.ok && !want.ok && !crashed) {
    reasonOnly += 1;
    continue;
  }
  differences += 1;
  if (shown.length < 5) shown.push({ case: index, kind: record.kind, python: want, javascript: got, record });
}
console.log(`javascript side: ${lines.length} cases ${JSON.stringify(counts)}; differences ${differences}; documents refused by both for different section 3.1 reasons (allowed) ${reasonOnly}`);
for (const entry of shown) console.log(JSON.stringify(entry).slice(0, 3000));
process.exit(differences === 0 ? 0 : 1);
