// Zero-dependency HTTP helpers for serving pricebooks and accepting receipts (Node.js 20+).
// Uses Web-standard Request/Response plus a thin adapter for node:http.

import { readFile } from 'node:fs/promises';
import { join } from 'node:path';
import { MAX_BYTES, MAX_RECEIPT_BYTES, PricebookError, canonicalize, strictParse } from './canonical.mjs';
import { ToolError } from './request.mjs';
import { DEFAULT_BOOK, isBookName } from './schema.mjs';

export const MAX_ACCEPT_BODY_BYTES = MAX_BYTES + MAX_RECEIPT_BYTES + 65_536;

const STATIC_CORS_HEADERS = {
  'access-control-allow-origin': '*',
  'access-control-allow-methods': 'GET, HEAD, OPTIONS',
};

function apiCorsHeaders(corsOrigin) {
  if (!corsOrigin) return {};
  return {
    'access-control-allow-origin': corsOrigin,
    'access-control-allow-methods': 'GET, POST, OPTIONS',
    'access-control-allow-headers': 'Content-Type, Authorization',
  };
}

function jsonResponse(status, payload, corsHeaders = {}) {
  return new Response(`${JSON.stringify(payload)}\n`, {
    status,
    headers: {
      'content-type': 'application/json; charset=utf-8',
      'cache-control': 'no-store',
      ...corsHeaders,
    },
  });
}

async function readBoundedBytes(request, limit) {
  const lenHeader = request.headers.get('content-length');
  if (lenHeader !== null) {
    const n = Number(lenHeader);
    if (!Number.isInteger(n) || n < 0) throw new ToolError('invalid Content-Length header');
    if (n > limit) throw new PricebookError('too_large', 'request body exceeds maximum size');
  }
  const chunks = [];
  let total = 0;
  if (request.body) {
    for await (const chunk of request.body) {
      total += chunk.length;
      if (total > limit) throw new PricebookError('too_large', 'request body exceeds maximum size');
      chunks.push(Buffer.from(chunk));
    }
  }
  return Buffer.concat(chunks);
}

/**
 * Create a Web-standard handler serving `/.well-known/pricebook.json`,
 * `/.well-known/pricebook/<book>.json`, `/.well-known/pricebook-keys.json`, and `/PRICEBOOK.md`
 * from `siteDir` with exact raw bytes, CORS (`*`) and `Cache-Control: no-transform`.
 * Returns `null` when the request path is not one of the pricebook static paths.
 */
export function createStaticHandler(siteDir) {
  return async function handleStatic(request) {
    const url = new URL(request.url, 'http://localhost');
    const path = url.pathname;
    let relative = null;
    let contentType = null;
    if (path === '/.well-known/pricebook.json') {
      relative = '.well-known/pricebook.json';
      contentType = 'application/json';
    } else if (path === '/.well-known/pricebook-keys.json') {
      relative = '.well-known/pricebook-keys.json';
      contentType = 'application/json';
    } else if (path === '/PRICEBOOK.md') {
      relative = 'PRICEBOOK.md';
      contentType = 'text/markdown; charset=utf-8';
    } else if (path.startsWith('/.well-known/pricebook/') && path.endsWith('.json')) {
      const book = path.slice('/.well-known/pricebook/'.length, -'.json'.length);
      if (!book.includes('/') && isBookName(book) && book !== DEFAULT_BOOK) {
        relative = `.well-known/pricebook/${book}.json`;
        contentType = 'application/json';
      }
    }
    if (relative === null) return null;
    const method = request.method.toUpperCase();
    if (method === 'OPTIONS') return new Response(null, { status: 204, headers: STATIC_CORS_HEADERS });
    if (method !== 'GET' && method !== 'HEAD') return jsonResponse(405, { error: 'method_not_allowed' }, STATIC_CORS_HEADERS);

    let data;
    try {
      data = await readFile(join(siteDir, relative));
    } catch (error) {
      if (error?.code === 'ENOENT') return jsonResponse(404, { error: 'not_found' }, STATIC_CORS_HEADERS);
      throw error;
    }
    return new Response(method === 'HEAD' ? null : data, {
      status: 200,
      headers: {
        'content-type': contentType,
        'content-length': String(data.length),
        'cache-control': 'no-transform',
        ...STATIC_CORS_HEADERS,
      },
    });
  };
}

/**
 * Create a Web-standard handler for `POST` receipt acceptance against `acceptor`.
 * Expects JSON body `{ request, receipt_digest | receipt, buyer_id?, period? }`.
 * Buyer identity fails closed by default: pass `getBuyerId(request)` so buyer identity comes
 * from your auth layer (or explicitly pass `allowUnauthenticatedBuyer: true` for local demos).
 */
export function createAcceptHandler(
  acceptor,
  { getBuyerId = null, allowUnauthenticatedBuyer = false, corsOrigin = null, verifyEntitlement = null, now = null } = {},
) {
  const apiCors = apiCorsHeaders(corsOrigin);
  return async function handleAccept(request) {
    const method = request.method.toUpperCase();
    if (method === 'OPTIONS' && corsOrigin) return new Response(null, { status: 204, headers: apiCors });
    if (method !== 'POST') return jsonResponse(405, { error: 'method_not_allowed' }, apiCors);

    let payload;
    try {
      const raw = await readBoundedBytes(request, MAX_ACCEPT_BODY_BYTES);
      const parsed = strictParse(raw, MAX_ACCEPT_BODY_BYTES);
      if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
        throw new ToolError('acceptance payload must be a JSON object');
      }
      if (parsed.request === null || typeof parsed.request !== 'object' || Array.isArray(parsed.request)) {
        throw new ToolError('acceptance payload must include a `request` object');
      }
      const hasDigest = typeof parsed.receipt_digest === 'string';
      const hasReceipt = parsed.receipt !== null && typeof parsed.receipt === 'object' && !Array.isArray(parsed.receipt);
      if (!hasDigest && !hasReceipt) {
        throw new ToolError('acceptance payload must include `receipt_digest` or `receipt`');
      }
      if (parsed.buyer_id !== undefined && parsed.buyer_id !== null && typeof parsed.buyer_id !== 'string') {
        throw new ToolError('`buyer_id` must be a string');
      }
      if (parsed.period !== undefined && parsed.period !== null && typeof parsed.period !== 'string') {
        throw new ToolError('`period` must be a string');
      }
      payload = {
        request: parsed.request,
        receipt: hasDigest ? parsed.receipt_digest : parsed.receipt,
        buyerId: parsed.buyer_id ?? null,
        period: parsed.period ?? null,
      };
    } catch (error) {
      if (error instanceof PricebookError) {
        const status = error.reason === 'too_large' ? 413 : 400;
        return jsonResponse(status, { accepted: false, reason: error.reason, problem: error.message }, apiCors);
      }
      if (error instanceof ToolError) {
        return jsonResponse(400, { accepted: false, reason: 'bad_request', problem: error.message }, apiCors);
      }
      throw error;
    }

    const buyerId = getBuyerId !== null ? await getBuyerId(request) : allowUnauthenticatedBuyer ? payload.buyerId : null;
    const nowVal = typeof now === 'function' ? now() : now;
    const res = await acceptor.accept(canonicalize(payload.request), payload.receipt, {
      buyerId,
      period: payload.period,
      now: nowVal,
      verifyEntitlement,
    });
    const out = { ...res };
    delete out.check;
    const status = res.accepted ? 200 : res.reason === 'already_accepted' ? 409 : res.failed_step === 2 ? 400 : 422;
    return jsonResponse(status, out, apiCors);
  };
}

/** Create a Web-standard handler for `GET` prior-usage lookup (SPEC.md 9.6). */
export function createUsageHandler(acceptor, { getBuyerId = null, allowUnauthenticatedBuyer = false, corsOrigin = null, now = null } = {}) {
  const apiCors = apiCorsHeaders(corsOrigin);
  return async function handleUsage(request) {
    const method = request.method.toUpperCase();
    if (method === 'OPTIONS' && corsOrigin) return new Response(null, { status: 204, headers: apiCors });
    if (method !== 'GET') return jsonResponse(405, { error: 'method_not_allowed' }, apiCors);

    const url = new URL(request.url, 'http://localhost');
    const buyerId = getBuyerId !== null ? await getBuyerId(request) : allowUnauthenticatedBuyer ? url.searchParams.get('buyer_id') : null;
    if (!buyerId) return jsonResponse(401, { error: 'unauthorized' }, apiCors);
    const period = url.searchParams.get('period');
    const items = url.searchParams.getAll('item');
    const nowVal = typeof now === 'function' ? now() : now;
    const usage = await acceptor.priorUsage(buyerId, {
      period,
      items: items.length > 0 ? items : null,
      now: nowVal,
    });
    return jsonResponse(200, { buyer_id: buyerId, usage }, apiCors);
  };
}

/**
 * Mount static pricebook files, receipt acceptance (`POST /orders`), and prior usage
 * (`GET /usage`) as one Web-standard `(Request) => Promise<Response>` handler.
 */
export function createSellerHandler(
  siteDir,
  acceptor,
  {
    acceptPath = '/orders',
    usagePath = '/usage',
    getBuyerId = null,
    allowUnauthenticatedBuyer = false,
    corsOrigin = null,
    verifyEntitlement = null,
    now = null,
  } = {},
) {
  const staticHandler = createStaticHandler(siteDir);
  const acceptHandler = createAcceptHandler(acceptor, { getBuyerId, allowUnauthenticatedBuyer, corsOrigin, verifyEntitlement, now });
  const usageHandler = createUsageHandler(acceptor, { getBuyerId, allowUnauthenticatedBuyer, corsOrigin, now });
  const apiCors = apiCorsHeaders(corsOrigin);

  return async function handle(request) {
    const staticRes = await staticHandler(request);
    if (staticRes !== null) return staticRes;
    const path = new URL(request.url, 'http://localhost').pathname;
    if (path === acceptPath) return acceptHandler(request);
    if (path === usagePath) return usageHandler(request);
    return jsonResponse(404, { error: 'not_found' }, apiCors);
  };
}

/**
 * Adapt a Web-standard `(Request) => Promise<Response>` handler for Node's `http.createServer`.
 * Enforces `maxBodyBytes` (default `MAX_ACCEPT_BODY_BYTES`) while streaming so oversized bodies
 * are rejected with HTTP 413 without exhausting memory.
 */
export function createNodeHandler(webHandler, { maxBodyBytes = MAX_ACCEPT_BODY_BYTES } = {}) {
  return async function nodeListener(req, res) {
    try {
      const origin = `http://${req.headers.host ?? 'localhost'}`;
      const method = (req.method ?? 'GET').toUpperCase();
      const hasBody = method !== 'GET' && method !== 'HEAD' && method !== 'OPTIONS';
      let bodyBuf;
      if (hasBody) {
        const declared = req.headers['content-length'];
        if (declared !== undefined) {
          const n = Number(declared);
          if (!Number.isInteger(n) || n < 0) {
            res.writeHead(400, { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' });
            res.end(`${JSON.stringify({ accepted: false, reason: 'bad_request', problem: 'invalid Content-Length header' })}\n`);
            return;
          }
          if (n > maxBodyBytes) {
            res.writeHead(413, { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' });
            res.end(`${JSON.stringify({ accepted: false, reason: 'too_large', problem: 'request body exceeds maximum size' })}\n`);
            req.resume();
            return;
          }
        }
        const chunks = [];
        let total = 0;
        for await (const chunk of req) {
          total += chunk.length;
          if (total > maxBodyBytes) {
            res.writeHead(413, {
              'content-type': 'application/json; charset=utf-8',
              'cache-control': 'no-store',
              connection: 'close',
            });
            res.end(`${JSON.stringify({ accepted: false, reason: 'too_large', problem: 'request body exceeds maximum size' })}\n`, () => {
              req.destroy();
            });
            return;
          }
          chunks.push(chunk);
        }
        bodyBuf = Buffer.concat(chunks);
      }
      const headers = new Headers();
      for (const [k, v] of Object.entries(req.headers)) {
        if (Array.isArray(v)) {
          for (const item of v) headers.append(k, item);
        } else if (v !== undefined) {
          headers.set(k, v);
        }
      }
      const request = new Request(`${origin}${req.url ?? '/'}`, {
        method,
        headers,
        body: hasBody ? bodyBuf : undefined,
      });
      const response = await webHandler(request);
      const outHeaders = {};
      response.headers.forEach((value, key) => {
        outHeaders[key] = value;
      });
      res.writeHead(response.status, outHeaders);
      const buf = Buffer.from(await response.arrayBuffer());
      res.end(buf);
    } catch (error) {
      if (!res.headersSent) {
        res.writeHead(500, { 'content-type': 'application/json; charset=utf-8' });
        res.end(`${JSON.stringify({ error: 'internal_error', message: error?.message ?? 'unknown error' })}\n`);
      }
    }
  };
}
