// Receipt-gated scoring in the browser, mirroring agenteconomy.feedback, receipts and trust.
// Everything here is pure so it can be tested without a chain.
import { keccak256, type Hex } from "viem";

export const DATA_URI = "data:application/json;base64,";
export const MAX_FILE_BYTES = 16_384;
/** Most receipts one verifyAll call fetches, since anyone can post feedback for any agent. */
export const MAX_LOOKUPS = 200;
export const TRANSFER_TOPIC =
  "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef";

export interface FeedbackRow {
  agentId: bigint;
  client: string; // lowercase
  index: bigint;
  value: bigint;
  decimals: number;
  tag1: string;
  feedbackURI: string;
  feedbackHash: Hex;
  block: bigint;
  tx: Hex;
  revoked: boolean;
}

export interface Payment {
  txHash: string;
  usd: number;
}

export type Verdict = { ok: true; payment: Payment } | { ok: false; reason: string };

export interface ReceiptLog {
  address: string;
  topics: readonly string[];
  data: string;
}

const HEX32 = /^0x[0-9a-fA-F]{64}$/;
const ADDRESS = /^0x[0-9a-fA-F]{40}$/;

export function isTxHash(value: unknown): value is Hex {
  return typeof value === "string" && HEX32.test(value);
}

export function isAddress(value: unknown): value is Hex {
  return typeof value === "string" && ADDRESS.test(value);
}

/** The JSON object behind a base64 data: URI, or null if malformed, too big or not matching. */
export function decodeDataUri(uri: string, expectedHash?: Hex): Record<string, unknown> | null {
  if (typeof uri !== "string" || !uri.startsWith(DATA_URI)) return null;
  const b64 = uri.slice(DATA_URI.length);
  // Python's b64decode(validate=True) refuses unpadded input that atob would accept.
  if (b64.length > MAX_FILE_BYTES * 2 || b64.length % 4 !== 0 || !/^[A-Za-z0-9+/]*={0,2}$/.test(b64)) {
    return null;
  }
  let bytes: Uint8Array;
  try {
    const bin = atob(b64);
    bytes = Uint8Array.from(bin, (c) => c.charCodeAt(0));
  } catch {
    return null;
  }
  if (bytes.length > MAX_FILE_BYTES) return null;
  if (expectedHash !== undefined && keccak256(bytes).toLowerCase() !== expectedHash.toLowerCase()) {
    return null;
  }
  try {
    const body: unknown = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes));
    return body !== null && typeof body === "object" && !Array.isArray(body)
      ? (body as Record<string, unknown>)
      : null;
  } catch {
    return null;
  }
}

const ADDRESS_TOPIC = /^0x0{24}[0-9a-f]{40}$/;
const topicAddress = (topic: string) => {
  const t = topic.toLowerCase();
  return ADDRESS_TOPIC.test(t) ? "0x" + t.slice(-40) : null;
};

/** USD moved from payer to payee by USDC Transfer logs in one receipt (0 if none). */
export function usdcPaid(
  logs: readonly ReceiptLog[],
  token: string,
  payer: string,
  payee: string,
  decimals = 6,
): number {
  let units = 0n;
  for (const log of logs) {
    if (log.address.toLowerCase() !== token.toLowerCase() || log.topics.length !== 3) continue;
    if (log.topics[0].toLowerCase() !== TRANSFER_TOPIC) continue;
    if (topicAddress(log.topics[1]) !== payer.toLowerCase()) continue;
    if (topicAddress(log.topics[2]) !== payee.toLowerCase()) continue;
    try {
      units += BigInt(log.data === "0x" ? 0 : log.data);
    } catch {
      continue;
    }
  }
  return Number(units) / 10 ** decimals;
}

const isString = (v: unknown): v is string => typeof v === "string";
// Python's pydantic also coerces "7", 7.0 and true to int; refusing those here is only stricter.
const isInt = (v: unknown): v is number => typeof v === "number" && Number.isSafeInteger(v);
const isObject = (v: unknown): v is Record<string, unknown> =>
  v !== null && typeof v === "object" && !Array.isArray(v);
const has = (o: Record<string, unknown>, k: string) => Object.hasOwn(o, k);
const optional = (o: Record<string, unknown>, k: string, ok: (v: unknown) => boolean) =>
  !has(o, k) || ok(o[k]);

/** Whether a decoded file has the shape agenteconomy.feedback.FeedbackFile requires. */
export function isFeedbackFile(file: Record<string, unknown>): boolean {
  const proof = file.proofOfPayment;
  return (
    has(file, "agentRegistry") && isString(file.agentRegistry) &&
    has(file, "agentId") && isInt(file.agentId) &&
    has(file, "clientAddress") && isString(file.clientAddress) &&
    has(file, "createdAt") && isString(file.createdAt) &&
    has(file, "value") && isInt(file.value) &&
    optional(file, "valueDecimals", isInt) &&
    optional(file, "tag1", isString) &&
    optional(file, "tag2", isString) &&
    optional(file, "endpoint", isString) &&
    optional(file, "mcp", (m) => m === null || (isObject(m) && Object.values(m).every(isString))) &&
    optional(file, "proofOfPayment", () =>
      proof === null ||
      (isObject(proof) &&
        ["fromAddress", "toAddress", "chainId", "txHash"].every((k) => has(proof, k) && isString(proof[k]))))
  );
}

export type PaymentLookup = (txHash: Hex, payer: string, payee: string) => Promise<Payment | null>;

/** Split one agent's feedback into paid-for and not, one review per payment. */
export async function verifyAll(
  rows: FeedbackRow[],
  wallet: string,
  lookup: PaymentLookup,
  maxLookups = MAX_LOOKUPS,
): Promise<Map<FeedbackRow, Verdict>> {
  const used = new Set<string>();
  const budget = { left: maxLookups };
  const out = new Map<FeedbackRow, Verdict>();
  const ordered = [...rows].sort((a, b) =>
    a.client === b.client ? Number(a.index - b.index) : a.client < b.client ? -1 : 1,
  );
  for (const f of ordered) out.set(f, await verifyOne(f, wallet, lookup, used, budget));
  return out;
}

async function verifyOne(
  f: FeedbackRow,
  wallet: string,
  lookup: PaymentLookup,
  used: Set<string>,
  budget: { left: number },
): Promise<Verdict> {
  if (f.revoked) return { ok: false, reason: "revoked" };
  const file = decodeDataUri(f.feedbackURI, f.feedbackHash);
  if (!file || !isFeedbackFile(file)) {
    return { ok: false, reason: "no feedback file, or it does not match feedbackHash" };
  }
  const client = (file.clientAddress as string).toLowerCase();
  const sameAgent = BigInt(file.agentId as number) === f.agentId;
  if (!sameAgent || !isAddress(f.client) || client !== `eip155:84532:${f.client}`) {
    return { ok: false, reason: "file names another agent or client" };
  }
  const tx = isObject(file.proofOfPayment) ? file.proofOfPayment.txHash : undefined;
  if (!isTxHash(tx)) return { ok: false, reason: "no proofOfPayment" };
  if (used.has(tx.toLowerCase())) return { ok: false, reason: "payment already backs another review" };
  if (budget.left <= 0) return { ok: false, reason: "not checked: receipt lookup limit reached" };
  budget.left -= 1;
  const payment = await lookup(tx, f.client, wallet);
  if (!payment || payment.usd <= 0) {
    return { ok: false, reason: "no payment from this client to the agent's wallet in that transaction" };
  }
  used.add(tx.toLowerCase());
  return { ok: true, payment };
}

export const score = (f: Pick<FeedbackRow, "value" | "decimals">) =>
  Number(f.value) / 10 ** f.decimals;

/** Mean of every non-revoked review, or the prior with none. */
export function naive(rows: FeedbackRow[], prior = 50): number {
  const live = rows.filter((r) => !r.revoked);
  return live.length ? live.reduce((s, r) => s + score(r), 0) / live.length : prior;
}

/** Paid reviews only, one vote per rater, shrunk toward the prior. */
/** On-chain values reach ±1e38; one paid review must not push a score outside 0-100. */
const bounded = (x: number) => (Number.isFinite(x) ? Math.min(100, Math.max(0, x)) : 0);

export function receipts(paid: FeedbackRow[], prior = 50, priorWeight = 3): number {
  const byClient = new Map<string, number[]>();
  for (const r of paid) {
    byClient.set(r.client, [...(byClient.get(r.client) ?? []), bounded(score(r))]);
  }
  let total = 0;
  for (const s of byClient.values()) total += s.reduce((a, b) => a + b, 0) / s.length;
  return (total + prior * priorWeight) / (byClient.size + priorWeight);
}
