// The PRICEBOOK.md discovery file (SPEC.md §2): a front matter pin, then free Markdown.

import { MAX_BYTES, PricebookError } from './canonical.mjs';
import { SPEC } from './schema.mjs';

const LINE = /^([a-z][a-z0-9_]{0,63}): "([^"\\\x00-\x1f]{0,2048})"$/u;
const URL_PATTERN = /^https:\/\/[!-~]{1,2040}$/;
const DIGEST = /^sha256:[0-9a-f]{64}$/;

/**
 * Return {url, digest} from the front matter of a PRICEBOOK.md, or throw. Give the bytes that
 * were fetched; a string is accepted from callers that have already decoded the file.
 */
export function parsePin(input) {
  let markdown = input;
  if (typeof input !== 'string') {
    if (input.length > MAX_BYTES) throw new PricebookError('too_large');
    try {
      markdown = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(input);
    } catch {
      throw new PricebookError('invalid_utf8');
    }
  }
  const lines = markdown.replaceAll('\r\n', '\n').split('\n');
  if (lines[0] !== '---') throw new PricebookError('pin_invalid', 'no front matter');
  const fields = new Map();
  let closed = false;
  for (const line of lines.slice(1)) {
    if (line === '---') {
      closed = true;
      break;
    }
    const m = LINE.exec(line);
    if (m === null || fields.has(m[1])) throw new PricebookError('pin_invalid', 'bad front matter line');
    fields.set(m[1], m[2]);
  }
  if (!closed) throw new PricebookError('pin_invalid', 'front matter is not closed');
  if (!fields.has('pricebook_spec')) throw new PricebookError('pin_invalid', 'missing pricebook_spec');
  if (fields.get('pricebook_spec') !== SPEC) throw new PricebookError('unsupported_spec', fields.get('pricebook_spec').slice(0, 64));
  const url = fields.get('pricebook_url') ?? '';
  const pinned = fields.get('pricebook_digest') ?? '';
  if (!URL_PATTERN.test(url) || !DIGEST.test(pinned)) throw new PricebookError('pin_invalid', 'bad pricebook_url or pricebook_digest');
  return { url, digest: pinned };
}
