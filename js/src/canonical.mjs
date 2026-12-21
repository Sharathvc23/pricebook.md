// Strict JSON profile and canonical serialization (SPEC.md §3).
//
// JSON.parse cannot be used here: it accepts duplicate keys (last one wins), cannot tell 1 from
// 1.0, and silently rounds integers above 2^53. This parser refuses all three.

import { createHash } from 'node:crypto';

export class PricebookError extends Error {
  constructor(reason, detail = '') {
    super(detail ? `${reason}: ${detail}` : reason);
    this.name = 'PricebookError';
    this.reason = reason;
    this.detail = detail;
  }
}

export const MAX_BYTES = 1_048_576;
// A receipt can be larger than its pricebook; this is its limit (SPEC.md section 9.4).
export const MAX_RECEIPT_BYTES = 2_097_152;
export const MAX_DEPTH = 32;

const NUMBER = /-?(?:0|[1-9][0-9]*)(\.[0-9]+)?([eE][-+]?[0-9]+)?/y;
const ASCII = /^[\x00-\x7f]*$/;
const HEX4 = /^[0-9a-fA-F]{4}$/;
const SIMPLE_ESCAPES = { '"': '"', '\\': '\\', '/': '/', b: '\b', f: '\f', n: '\n', r: '\r', t: '\t' };

class Parser {
  constructor(text) {
    this.text = text;
    this.at = 0;
  }

  fail(detail) {
    throw new PricebookError('malformed_json', `${detail} at ${this.at}`);
  }

  space() {
    for (;;) {
      const c = this.text[this.at];
      if (c === ' ' || c === '\t' || c === '\n' || c === '\r') this.at += 1;
      else return;
    }
  }

  value(depth) {
    this.space();
    const c = this.text[this.at];
    if (c === '{') return this.object(depth);
    if (c === '[') return this.array(depth);
    if (c === '"') return this.string();
    if (c === 't') return this.literal('true', true);
    if (c === 'f') return this.literal('false', false);
    if (c === 'n') return this.literal('null', null);
    if (c === '-' || (c >= '0' && c <= '9')) return this.number();
    return this.fail('unexpected input');
  }

  literal(word, value) {
    if (!this.text.startsWith(word, this.at)) this.fail('bad literal');
    this.at += word.length;
    return value;
  }

  number() {
    NUMBER.lastIndex = this.at;
    const match = NUMBER.exec(this.text);
    if (match === null) this.fail('bad number');
    this.at = NUMBER.lastIndex;
    const token = match[0];
    if (match[1] !== undefined || match[2] !== undefined) throw new PricebookError('non_integer_number', token.slice(0, 32));
    const digits = token.startsWith('-') ? token.length - 1 : token.length;
    const number = Number(token);
    if (digits > 16 || !Number.isSafeInteger(number)) throw new PricebookError('integer_out_of_range', token.slice(0, 32));
    return number === 0 ? 0 : number;
  }

  string() {
    this.at += 1;
    let out = '';
    for (;;) {
      const c = this.text[this.at];
      if (c === undefined) this.fail('unterminated string');
      if (c === '"') {
        this.at += 1;
        break;
      }
      if (c < ' ') this.fail('control character in string');
      if (c !== '\\') {
        out += c;
        this.at += 1;
        continue;
      }
      const e = this.text[this.at + 1];
      if (e === 'u') {
        const hex = this.text.slice(this.at + 2, this.at + 6);
        if (!HEX4.test(hex)) this.fail('bad unicode escape');
        out += String.fromCharCode(parseInt(hex, 16));
        this.at += 6;
      } else if (e !== undefined && Object.hasOwn(SIMPLE_ESCAPES, e)) {
        out += SIMPLE_ESCAPES[e];
        this.at += 2;
      } else {
        this.fail('bad escape');
      }
    }
    if (!out.isWellFormed()) throw new PricebookError('invalid_string');
    return out;
  }

  array(depth) {
    if (depth >= MAX_DEPTH) throw new PricebookError('too_deep');
    this.at += 1;
    const out = [];
    this.space();
    if (this.text[this.at] === ']') {
      this.at += 1;
      return out;
    }
    for (;;) {
      out.push(this.value(depth + 1));
      this.space();
      const c = this.text[this.at];
      this.at += 1;
      if (c === ']') return out;
      if (c !== ',') {
        this.at -= 1;
        this.fail('expected , or ]');
      }
    }
  }

  object(depth) {
    if (depth >= MAX_DEPTH) throw new PricebookError('too_deep');
    this.at += 1;
    // A null prototype makes "__proto__" and "constructor" ordinary keys.
    const out = Object.create(null);
    this.space();
    if (this.text[this.at] === '}') {
      this.at += 1;
      return out;
    }
    for (;;) {
      this.space();
      if (this.text[this.at] !== '"') this.fail('expected a key');
      const key = this.string();
      if (!ASCII.test(key)) throw new PricebookError('non_ascii_key', key.slice(0, 32));
      if (Object.hasOwn(out, key)) throw new PricebookError('duplicate_key', key.slice(0, 32));
      this.space();
      if (this.text[this.at] !== ':') this.fail('expected :');
      this.at += 1;
      out[key] = this.value(depth + 1);
      this.space();
      const c = this.text[this.at];
      this.at += 1;
      if (c === '}') return out;
      if (c !== ',') {
        this.at -= 1;
        this.fail('expected , or }');
      }
    }
  }
}

/**
 * Parse bytes under the strict profile. Throws PricebookError otherwise. `maxBytes` is 1 MiB for
 * every document except a receipt, which is read with MAX_RECEIPT_BYTES (SPEC.md section 9.4).
 */
export function strictParse(bytes, { maxBytes = MAX_BYTES } = {}) {
  if (bytes.length > maxBytes) throw new PricebookError('too_large');
  let text;
  try {
    text = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes);
  } catch {
    throw new PricebookError('invalid_utf8');
  }
  const parser = new Parser(text);
  const value = parser.value(0);
  parser.space();
  if (parser.at !== text.length) parser.fail('trailing data');
  return value;
}

function emit(value, out, depth) {
  if (value === null) out.push('null');
  else if (value === true) out.push('true');
  else if (value === false) out.push('false');
  else if (typeof value === 'number') {
    if (!Number.isInteger(value)) throw new PricebookError('non_integer_number');
    if (!Number.isSafeInteger(value)) throw new PricebookError('integer_out_of_range');
    out.push(String(value === 0 ? 0 : value));
  } else if (typeof value === 'string') {
    if (!value.isWellFormed()) throw new PricebookError('invalid_string');
    out.push(JSON.stringify(value));
  } else if (Array.isArray(value)) {
    if (depth >= MAX_DEPTH) throw new PricebookError('too_deep');
    out.push('[');
    value.forEach((child, index) => {
      if (index) out.push(',');
      emit(child, out, depth + 1);
    });
    out.push(']');
  } else if (typeof value === 'object') {
    if (depth >= MAX_DEPTH) throw new PricebookError('too_deep');
    out.push('{');
    Object.keys(value)
      .sort()
      .forEach((key, index) => {
        if (!ASCII.test(key)) throw new PricebookError('non_ascii_key', key.slice(0, 32));
        if (index) out.push(',');
        out.push(JSON.stringify(key), ':');
        emit(value[key], out, depth + 1);
      });
    out.push('}');
  } else {
    throw new PricebookError('non_integer_number', typeof value);
  }
}

/** Canonical bytes of a value (RFC 8785 restricted to the strict profile). */
export function canonicalize(value) {
  const out = [];
  emit(value, out, 0);
  return Buffer.from(out.join(''), 'utf-8');
}

/** "sha256:<hex>" over the canonical bytes of a value. */
export function digest(value) {
  return `sha256:${createHash('sha256').update(canonicalize(value)).digest('hex')}`;
}
