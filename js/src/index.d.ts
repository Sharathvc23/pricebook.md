import type { KeyObject } from 'node:crypto';

export const SPEC: 'pricebook.md/0.2';
export const MAX_BYTES: number;
export const MAX_RECEIPT_BYTES: number;
export const MAX_DEPTH: number;
export const AMOUNT_LIMIT: bigint;
export const CLOCK_ALLOWANCE_SECONDS: number;

export class PricebookError extends Error {
  readonly reason: string;
  constructor(reason: string, detail?: string);
}

export class ToolError extends Error {
  readonly hint: string;
  constructor(message: string, hint?: string);
}

export class FetchError extends Error {
  constructor(message: string);
}

export interface Asset {
  code: string;
  scale: number;
  ref?: string;
}

export interface Band {
  up_to: string | null;
  amount: string;
}

export interface PricebookItem {
  id: string;
  model: 'fixed' | 'per_unit' | 'graduated' | 'volume';
  description?: string;
  unit?: string;
  amount?: string;
  period?: string;
  per?: string;
  bands?: Band[];
  minimum_quantity?: string;
  minimum_charge?: string;
  maximum_charge?: string;
}

export interface Entitlement {
  id: string;
  discount_bps: number;
  items: string[];
  proof?: string;
  description?: string;
}

export interface PricebookBody {
  spec: string;
  seller: { origin: string; name?: string };
  serial: number;
  previous?: string;
  valid_from: string;
  valid_until: string;
  quote_ttl_seconds: number;
  asset: Asset;
  items: PricebookItem[];
  entitlements?: Entitlement[];
  extensions?: Record<string, unknown>;
  book?: string;
  profiles?: string[];
}

export interface RequestLine {
  item: string;
  quantity: string;
  prior_quantity?: string;
}

export interface EntitlementClaim {
  id: string;
  proof_digest: string;
}

export interface QuoteRequest {
  spec: string;
  pricebook_digest: string;
  asset: string;
  evaluated_at: string;
  nonce: string;
  mode: 'final' | 'cap';
  lines: RequestLine[];
  entitlements?: EntitlementClaim[];
}

export interface ReceiptLine {
  item: string;
  model: 'fixed' | 'per_unit' | 'graduated' | 'volume';
  quantity: string;
  period?: string;
  billable_quantity?: string;
  per?: string;
  prior_quantity?: string;
  bands?: Array<{ band: number; quantity: string; amount: string }>;
  entitlement?: string;
  gross: string;
  discount_bps: number;
  discount: string;
  net: string;
}

export interface QuotedReceipt {
  spec: string;
  outcome: 'quoted';
  reason: 'ok';
  pricebook_digest: string;
  request_digest: string;
  seller_origin: string;
  serial: number;
  asset: Asset;
  mode: 'final' | 'cap';
  evaluated_at: string;
  expires_at: string;
  nonce: string;
  lines: ReceiptLine[];
  total: string;
}

export interface RejectedReceipt {
  spec: string;
  outcome: 'rejected';
  reason: string;
  pricebook_digest: string;
  request_digest: string;
  evaluated_at: string;
  nonce: string;
}

export type QuoteReceipt = QuotedReceipt | RejectedReceipt;

export interface PublicJwk {
  kty: 'OKP';
  crv: 'Ed25519';
  x: string;
}

export interface PrivateJwk extends PublicJwk {
  d: string;
}

export interface JwkSet {
  keys: Array<Record<string, unknown>>;
  min_serial?: Record<string, number>;
  [key: string]: unknown;
}

export type SigningKeyInput = Uint8Array | PrivateJwk | KeyObject;

export type VerifyResult =
  | { result: 'verified'; pricebook_digest: string; key_id: string; pricebook: PricebookBody }
  | { result: 'failed'; reason: string };

export interface PriorUsageCheckEntry {
  item: string;
  stated: string;
  recorded: string;
  net: string;
  net_at_recorded: string | null;
  passes: boolean;
  rejected?: string;
}

export interface OutstandingCheck {
  check: 'entitlement_evidence' | 'prior_usage';
  entitlement?: string;
  proof_digest?: string;
  item?: string;
  prior_quantity?: string;
  stated?: boolean;
}

export interface CheckReceiptOptions {
  origin?: string | null;
  book?: string | null;
  pin?: string | null;
  now?: number | string | null;
  historical?: boolean;
  clockAllowance?: number;
  prior?:
    | Record<string, number | bigint | string>
    | Map<string, number | bigint | string>
    | ((items: string[]) => Record<string, number | bigint | string> | Map<string, number | bigint | string>)
    | null;
  verifyEntitlement?: ((entitlementId: string, proofDigest: string, entitlement: Entitlement) => boolean) | null;
}

export interface CheckReceiptResult {
  result: 'holds' | 'incomplete' | 'failed';
  failed_step?: number;
  reason?: string;
  problem?: string;
  recomputes?: boolean;
  receipt_digest?: string;
  pricebook_digest?: string;
  request_digest?: string;
  outcome?: 'quoted' | 'rejected';
  origin_checked?: boolean;
  pin_checked?: boolean;
  seller_origin?: string;
  serial?: number;
  asset?: Asset;
  mode?: 'final' | 'cap';
  total?: string;
  evaluated_at?: string;
  expires_at?: string;
  checked_at?: string;
  live?: boolean | null;
  outstanding?: OutstandingCheck[];
  entitlements?: Array<{ id: string; proof_digest: string; passes: boolean }>;
  prior_usage?: PriorUsageCheckEntry[];
  receipt?: QuoteReceipt;
}

export interface ReceiptStore {
  runForBuyer<T>(buyerId: string | null, fn: () => Promise<T> | T): Promise<T>;
  hasAccepted(receiptDigest: string): Promise<boolean> | boolean;
  getUsage(buyerId: string, period: string, items?: string[] | null): Promise<Record<string, string>> | Record<string, string>;
  recordAcceptance(entry: {
    receiptDigest: string;
    buyerId: string | null;
    period: string | null;
    acceptedAt: string;
    billable: Record<string, string>;
  }): Promise<boolean> | boolean;
}

export type AsyncEntitlementVerifier = (
  entitlementId: string,
  proofDigest: string,
  entitlement: Entitlement,
) => boolean | Promise<boolean>;

export interface SellerAcceptorOptions {
  verifyEntitlement?: AsyncEntitlementVerifier | null;
  clockAllowance?: number;
  defaultPeriod?: (nowSeconds: number) => string;
}

export interface AcceptOptions {
  buyerId?: string | null;
  period?: string | null;
  now?: number | string | null;
  verifyEntitlement?: AsyncEntitlementVerifier | null;
}

export interface AcceptanceResult {
  accepted: boolean;
  failed_step?: number;
  reason?: string;
  problem?: string;
  receipt_digest?: string;
  pricebook_digest?: string;
  request_digest?: string;
  accepted_at?: string;
  book?: string;
  serial?: number;
  asset?: Asset;
  mode?: 'final' | 'cap';
  total?: string;
  buyer_id?: string | null;
  period?: string | null;
  receipt?: QuoteReceipt;
  check?: CheckReceiptResult;
}

export function strictParse(bytes: Uint8Array | Buffer | string, maxBytes?: number): unknown;
export function canonicalize(value: unknown): Buffer;
export function digest(value: unknown): string;
export function roundHalfUp(numerator: bigint, denominator: bigint): bigint;
export function evaluate(pricebook: PricebookBody, request: QuoteRequest): QuoteReceipt;
export function parsePin(markdown: Uint8Array | Buffer | string): { spec: string; url: string; digest: string };
export function checkPriorUsage(
  pricebook: PricebookBody,
  request: QuoteRequest,
  receipt: QuoteReceipt,
  recorded: Record<string, number | bigint | string> | Map<string, number | bigint | string>,
): PriorUsageCheckEntry[];
export function checkReceipt(
  file: Uint8Array | Buffer,
  keys: Uint8Array | Buffer | JwkSet,
  request: Uint8Array | Buffer | QuoteRequest,
  receipt: Uint8Array | Buffer | QuoteReceipt | string,
  options?: CheckReceiptOptions,
): CheckReceiptResult;
export function buildRequest(
  pricebook: PricebookBody,
  lines: Record<string, number | bigint | string> | Array<[string, number | bigint | string]>,
  options?: {
    mode?: 'final' | 'cap';
    claims?: Record<string, string> | null;
    prior?: Record<string, number | bigint | string> | null;
    evaluatedAt?: number | string | null;
    nonce?: string | null;
  },
): QuoteRequest;
export function bookOf(body: PricebookBody): string;
export function hasProfile(body: PricebookBody, profile: string): boolean;
export function isOrigin(value: unknown): boolean;
export function parseTime(timestamp: string): number;
export function formatTime(seconds: number): string;
export function validatePricebook(value: unknown): void;
export function validateFile(document: unknown): void;
export function validateRequest(request: unknown): void;
export function checkSuccession(known: { serial: number; digest: string } | null, candidate: PricebookBody): 'first' | 'unchanged' | 'advanced';
export function keyId(x: string): string;
export function trustedKeys(jwks: JwkSet): Map<string, KeyObject>;
export function minSerials(jwks: JwkSet): Map<string, number>;
export function signingInput(body: PricebookBody): Buffer;
export function verifyFile(
  bytes: Uint8Array | Buffer,
  jwks: Uint8Array | Buffer | JwkSet,
  pin?: string | null,
  origin?: string | null,
  book?: string | null,
): VerifyResult;
export function generateKeyPair(): { privateJwk: PrivateJwk; publicJwk: PublicJwk; keyId: string };
export function signPricebook(body: PricebookBody, privateKey: SigningKeyInput, ...moreKeys: SigningKeyInput[]): Buffer;
export function renderPin(body: PricebookBody, url: string): string;
export function bookPath(book?: string): string;
export function checkOrigin(origin: string): string;
export function directoryFetch(origin: string, directory: string): (url: string) => Promise<Response>;
export function fetchPricebook(
  origin: string,
  options?: {
    book?: string;
    known?: { serial: number; digest: string } | null;
    usePin?: boolean;
    timeout?: number;
    fetch?: (url: string, init?: RequestInit) => Promise<Response>;
  },
): Promise<{
  origin: string;
  book: string;
  pricebook: PricebookBody;
  pricebookDigest: string;
  keyId: string;
  succession: 'first' | 'unchanged' | 'advanced';
  pinned: boolean;
  known: { serial: number; digest: string };
  file: Buffer;
  keys: Buffer;
  page: Buffer | null;
}>;
export function fetchQuote(
  origin: string,
  lines: Record<string, number | bigint | string> | Array<[string, number | bigint | string]>,
  options?: {
    mode?: 'final' | 'cap';
    claims?: Record<string, string> | null;
    prior?: Record<string, number | bigint | string> | null;
    evaluatedAt?: number | string | null;
    nonce?: string | null;
    book?: string;
    known?: { serial: number; digest: string } | null;
    usePin?: boolean;
    timeout?: number;
    fetch?: (url: string, init?: RequestInit) => Promise<Response>;
  },
): Promise<{
  ok: boolean;
  reason: string;
  total: string | null;
  receiptDigest: string;
  fetched: Awaited<ReturnType<typeof fetchPricebook>>;
  request: QuoteRequest;
  receipt: QuoteReceipt;
}>;

export class PricebookArchive {
  readonly origin: string;
  constructor(origin: string, keys: Uint8Array | Buffer | JwkSet, files?: Array<Uint8Array | Buffer>);
  setKeys(keys: Uint8Array | Buffer | JwkSet): void;
  currentKeys(): Buffer | JwkSet;
  addFile(data: Uint8Array | Buffer, options?: { verify?: boolean }): string;
  get(pricebookDigest: string): { bytes: Buffer; book: string; body: PricebookBody } | null;
  digests(): string[];
  static fromDirectory(
    origin: string,
    siteDir: string,
    options?: { archiveDir?: string | null; verify?: boolean },
  ): Promise<PricebookArchive>;
}

export class MemoryReceiptStore implements ReceiptStore {
  runForBuyer<T>(buyerId: string | null, fn: () => Promise<T> | T): Promise<T>;
  hasAccepted(receiptDigest: string): Promise<boolean>;
  acceptedRecord(receiptDigest: string): {
    receipt_digest: string;
    buyer_id: string | null;
    period: string | null;
    accepted_at: string;
    billable: Record<string, string>;
  } | null;
  getUsage(buyerId: string, period: string, items?: string[] | null): Promise<Record<string, string>>;
  recordAcceptance(entry: {
    receiptDigest: string;
    buyerId: string | null;
    period: string | null;
    acceptedAt: string;
    billable: Record<string, string>;
  }): Promise<boolean>;
}

export class SellerAcceptor {
  readonly archive: PricebookArchive;
  readonly store: ReceiptStore;
  constructor(archive: PricebookArchive, store?: ReceiptStore, options?: SellerAcceptorOptions);
  priorUsage(
    buyerId: string,
    options?: { period?: string | null; items?: string[] | null; now?: number | string | null },
  ): Promise<Record<string, string>>;
  accept(
    request: Uint8Array | Buffer | QuoteRequest,
    receipt: Uint8Array | Buffer | QuoteReceipt | string,
    options?: AcceptOptions,
  ): Promise<AcceptanceResult>;
}

export const MAX_ACCEPT_BODY_BYTES: number;

export interface HttpHandlerOptions {
  acceptPath?: string;
  usagePath?: string;
  getBuyerId?: ((request: Request) => string | null | Promise<string | null>) | null;
  allowUnauthenticatedBuyer?: boolean;
  corsOrigin?: string | null;
  verifyEntitlement?: AsyncEntitlementVerifier | null;
  now?: number | string | (() => number | string) | null;
}

export function createStaticHandler(siteDir: string): (request: Request) => Promise<Response | null>;
export function createAcceptHandler(acceptor: SellerAcceptor, options?: HttpHandlerOptions): (request: Request) => Promise<Response>;
export function createUsageHandler(acceptor: SellerAcceptor, options?: HttpHandlerOptions): (request: Request) => Promise<Response>;
export function createSellerHandler(siteDir: string, acceptor: SellerAcceptor, options?: HttpHandlerOptions): (request: Request) => Promise<Response>;
export function createNodeHandler(
  webHandler: (request: Request) => Promise<Response>,
  options?: { maxBodyBytes?: number },
): (req: import('node:http').IncomingMessage, res: import('node:http').ServerResponse) => Promise<void>;
