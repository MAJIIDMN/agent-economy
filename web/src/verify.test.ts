import { describe, expect, it } from "vitest";
import { keccak256, type Hex } from "viem";
import {
  DATA_URI, MAX_FILE_BYTES, TRANSFER_TOPIC, decodeDataUri, isAddress, isFeedbackFile, isTxHash, naive,
  receipts, usdcPaid, verifyAll, type FeedbackRow, type Payment, type PaymentLookup, type ReceiptLog,
} from "./verify";

const USDC = "0x036cbd53842c5426634e7929541ec2318f3dcf7e";
const CLIENT = "0xb0e0b220e31eb701b358026be8559953d39151d8";
const WALLET = "0x7502c3ac346916c2a7a7403d41b9dd1c47f3f9a7";
const OTHER = "0x1111111111111111111111111111111111111111";
const PAY_TX = `0x${"ab".repeat(32)}` as Hex;
const PAY_TX2 = `0x${"cd".repeat(32)}` as Hex;

const base64 = (raw: Uint8Array) => btoa(Array.from(raw, (b) => String.fromCharCode(b)).join(""));
const enc = (raw: Uint8Array) => DATA_URI + base64(raw);
const bytes = (s: string) => new TextEncoder().encode(s);

function file(over: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    agentRegistry: "eip155:84532:0x8004A818BFB912233c491871b3d84c89A494BD9e",
    agentId: 11147,
    clientAddress: `eip155:84532:${CLIENT}`,
    createdAt: "2026-12-07T00:00:00Z",
    value: 100,
    proofOfPayment: { fromAddress: CLIENT, toAddress: WALLET, chainId: "84532", txHash: PAY_TX },
    ...over,
  };
}

function row(body: unknown, over: Partial<FeedbackRow> = {}): FeedbackRow {
  const raw = bytes(typeof body === "string" ? body : JSON.stringify(body));
  return {
    agentId: 11147n, client: CLIENT, index: 1n, value: 100n, decimals: 0, tag1: "accuracy",
    feedbackURI: enc(raw), feedbackHash: keccak256(raw), block: 1n, tx: `0x${"01".repeat(32)}`,
    revoked: false, ...over,
  };
}

/** A lookup that pays $0.001 for the given txs from CLIENT to WALLET, and counts its calls. */
function ledger(paid: string[] = [PAY_TX, PAY_TX2]) {
  const calls: string[] = [];
  const lookup: PaymentLookup = async (tx, payer, payee): Promise<Payment | null> => {
    calls.push(tx);
    return paid.includes(tx.toLowerCase()) && payer === CLIENT && payee === WALLET
      ? { txHash: tx.toLowerCase(), usd: 0.001 }
      : null;
  };
  return { lookup, calls };
}

async function verdict(r: FeedbackRow, lookup = ledger().lookup) {
  return (await verifyAll([r], WALLET, lookup)).get(r)!;
}

describe("verifyAll accepts", () => {
  it("a well-formed paid review", async () => {
    expect(await verdict(row(file()))).toEqual({ ok: true, payment: { txHash: PAY_TX, usd: 0.001 } });
  });

  it("a client address in another case", async () => {
    const upper = `EIP155:84532:${CLIENT.toUpperCase().replace("0X", "0x")}`;
    expect((await verdict(row(file({ clientAddress: upper })))).ok).toBe(true);
  });

  it("but not a bare or differently prefixed client address", async () => {
    for (const clientAddress of [CLIENT, `x${CLIENT}`, `eip155:1:${CLIENT}`]) {
      expect((await verdict(row(file({ clientAddress })))).ok).toBe(false);
    }
  });
});

describe("verifyAll rejects", () => {
  const rejects = async (r: FeedbackRow, reason: RegExp, lookup = ledger().lookup) => {
    const v = await verdict(r, lookup);
    expect(v.ok).toBe(false);
    if (!v.ok) expect(v.reason).toMatch(reason);
  };

  it("revoked reviews, before any lookup", async () => {
    const l = ledger();
    await rejects(row(file(), { revoked: true }), /revoked/, l.lookup);
    expect(l.calls).toEqual([]);
  });

  it("a file whose bytes do not match feedbackHash", async () => {
    const r = row(file());
    await rejects({ ...r, feedbackHash: keccak256(bytes("other")) }, /feedbackHash/);
    const tampered = enc(bytes(JSON.stringify(file({ value: 0 }))));
    await rejects({ ...r, feedbackURI: tampered }, /feedbackHash/);
  });

  it("files missing fields the Python model requires", async () => {
    for (const k of ["agentRegistry", "agentId", "clientAddress", "createdAt", "value"]) {
      const f = file();
      delete f[k];
      await rejects(row(f), /feedbackHash/);
    }
  });

  it("files with field types the Python model refuses", async () => {
    for (const over of [
      { agentRegistry: 1 }, { createdAt: null }, { value: 1.5 }, { value: null }, { valueDecimals: null },
      { tag1: null }, { tag2: 5 }, { endpoint: [] }, { mcp: { tool: 1 } }, { mcp: "x" },
      { proofOfPayment: { txHash: PAY_TX } },
      { proofOfPayment: { fromAddress: CLIENT, toAddress: WALLET, chainId: 84532, txHash: PAY_TX } },
      { proofOfPayment: [PAY_TX] },
    ]) {
      await rejects(row(file(over)), /feedbackHash/);
    }
  });

  it("agentId type confusion", async () => {
    for (const agentId of ["11147", true, 11147.5, 1e400, -11147, 11148]) {
      await rejects(row(file({ agentId })), /feedbackHash|another agent/);
    }
    // 1e400 parses to Infinity; above 2^53 precision is lost, so both are refused.
    await rejects(row('{"agentRegistry":"r","agentId":1e400,"clientAddress":"' + CLIENT + '","createdAt":"t","value":1}'),
      /feedbackHash/);
    await rejects(row(file({ agentId: 2 ** 53 + 2 }), { agentId: 2n ** 53n + 2n }), /feedbackHash/);
  });

  it("a file naming another client, or a client that only shares a prefix", async () => {
    await rejects(row(file({ clientAddress: `eip155:84532:${OTHER}` })), /another agent or client/);
    await rejects(row(file({ clientAddress: `${CLIENT}00` })), /another agent or client/);
    await rejects(row(file({ clientAddress: CLIENT.slice(0, 41) })), /another agent or client/);
    await rejects(row(file(), { client: "" }), /another agent or client/);
  });

  it("missing or malformed proofOfPayment", async () => {
    await rejects(row(file({ proofOfPayment: null })), /no proofOfPayment/);
    const f = file();
    delete f.proofOfPayment;
    await rejects(row(f), /no proofOfPayment/);
    await rejects(row(file({ proofOfPayment: { fromAddress: "a", toAddress: "b", chainId: "1", txHash: "0x12" } })),
      /no proofOfPayment/);
  });

  it("a payment the lookup does not confirm (wrong payer, payee or tx)", async () => {
    const proof = { fromAddress: CLIENT, toAddress: WALLET, chainId: "84532", txHash: `0x${"ee".repeat(32)}` };
    await rejects(row(file({ proofOfPayment: proof })), /no payment/);
    const r = row(file());
    const v = (await verifyAll([r], OTHER, ledger().lookup)).get(r)!;
    expect(v.ok).toBe(false);
  });

  it("zero or negative amounts", async () => {
    await rejects(row(file()), /no payment/, async (tx) => ({ txHash: tx, usd: 0 }));
    await rejects(row(file()), /no payment/, async (tx) => ({ txHash: tx, usd: -1 }));
  });

  it("one payment backing two reviews, whatever the hash case", async () => {
    const a = row(file(), { index: 1n });
    const upper = { fromAddress: CLIENT, toAddress: WALLET, chainId: "84532", txHash: `0x${"AB".repeat(32)}` };
    const b = row(file({ proofOfPayment: upper }), { index: 2n });
    const out = await verifyAll([b, a], WALLET, ledger().lookup);
    expect(out.get(a)!.ok).toBe(true);
    expect(out.get(b)).toEqual({ ok: false, reason: "payment already backs another review" });
  });

  it("anything past the receipt lookup budget", async () => {
    const l = ledger();
    const rows = [PAY_TX, PAY_TX2].map((tx, i) =>
      row(file({ proofOfPayment: { fromAddress: CLIENT, toAddress: WALLET, chainId: "1", txHash: tx } }),
        { index: BigInt(i) }));
    const out = await verifyAll(rows, WALLET, l.lookup, 1);
    expect(out.get(rows[0])!.ok).toBe(true);
    expect(out.get(rows[1])).toEqual({ ok: false, reason: "not checked: receipt lookup limit reached" });
    expect(l.calls).toHaveLength(1);
  });
});

describe("decodeDataUri", () => {
  const ok = enc(bytes('{"a":1}'));

  it("decodes an object and checks the hash", () => {
    expect(decodeDataUri(ok)).toEqual({ a: 1 });
    expect(decodeDataUri(ok, keccak256(bytes('{"a":1}')))).toEqual({ a: 1 });
    expect(decodeDataUri(ok, keccak256(bytes('{"a":2}')))).toBeNull();
  });

  it("refuses other schemes and non-object JSON", () => {
    for (const body of ["[1]", "null", "1", '"s"', "true", "{", ""]) expect(decodeDataUri(enc(bytes(body)))).toBeNull();
    expect(decodeDataUri("data:text/html;base64,PHNjcmlwdD4=")).toBeNull();
    expect(decodeDataUri("https://evil.example/x.json")).toBeNull();
    expect(decodeDataUri(undefined as unknown as string)).toBeNull();
  });

  it("refuses base64 Python's b64decode(validate=True) refuses", () => {
    const b64 = base64(bytes('{"a":1}')); // "eyJhIjoxfQ=="
    expect(decodeDataUri(DATA_URI + b64.replace(/=+$/, ""))).toBeNull(); // unpadded
    expect(decodeDataUri(DATA_URI + b64.slice(0, -1))).toBeNull();
    expect(decodeDataUri(DATA_URI + " " + b64)).toBeNull();
    expect(decodeDataUri(DATA_URI + b64 + b64)).toBeNull(); // data after padding
    expect(decodeDataUri(DATA_URI + b64.replace("e", "-"))).toBeNull(); // urlsafe alphabet
  });

  it("refuses invalid UTF-8 and oversized files", () => {
    expect(decodeDataUri(enc(new Uint8Array([0x7b, 0xff, 0x7d])))).toBeNull();
    const big = `{"pad":"${"x".repeat(MAX_FILE_BYTES)}"}`;
    expect(decodeDataUri(enc(bytes(big)))).toBeNull();
    expect(decodeDataUri(DATA_URI + "A".repeat(MAX_FILE_BYTES * 2 + 4))).toBeNull();
  });

  it("keeps __proto__ as plain data instead of a prototype", () => {
    const body = decodeDataUri(enc(bytes('{"__proto__":{"agentId":11147},"x":1}')))!;
    expect(Object.getPrototypeOf(body)).toBe(Object.prototype);
    expect((body as { agentId?: unknown }).agentId).toBeUndefined();
    expect(({} as { agentId?: unknown }).agentId).toBeUndefined();
    expect(isFeedbackFile(body)).toBe(false);
  });
});

describe("usdcPaid", () => {
  const pad = (a: string) => "0x" + "0".repeat(24) + a.slice(2);
  const log = (over: Partial<ReceiptLog> = {}): ReceiptLog => ({
    address: USDC, topics: [TRANSFER_TOPIC, pad(CLIENT), pad(WALLET)], data: "0x3e8", ...over,
  });

  it("sums matching transfers in USDC units", () => {
    expect(usdcPaid([log(), log()], USDC, CLIENT, WALLET)).toBeCloseTo(0.002);
    expect(usdcPaid([log({ address: USDC.toUpperCase().replace("0X", "0x") })], USDC, CLIENT.toUpperCase(), WALLET))
      .toBeCloseTo(0.001);
  });

  it("ignores another token, event, payer, payee or topic count", () => {
    const none = [
      log({ address: OTHER }),
      log({ topics: [`0x${"00".repeat(32)}`, pad(CLIENT), pad(WALLET)] }),
      log({ topics: [TRANSFER_TOPIC, pad(OTHER), pad(WALLET)] }),
      log({ topics: [TRANSFER_TOPIC, pad(CLIENT), pad(OTHER)] }),
      log({ topics: [TRANSFER_TOPIC, pad(WALLET), pad(CLIENT)] }),
      log({ topics: [TRANSFER_TOPIC, pad(CLIENT), pad(WALLET), pad(OTHER)] }),
      log({ topics: [TRANSFER_TOPIC, pad(CLIENT)] }),
    ];
    expect(usdcPaid(none, USDC, CLIENT, WALLET)).toBe(0);
  });

  it("ignores topics that only end in the address", () => {
    const dirty = "0x" + "f".repeat(24) + CLIENT.slice(2);
    expect(usdcPaid([log({ topics: [TRANSFER_TOPIC, dirty, pad(WALLET)] })], USDC, CLIENT, WALLET)).toBe(0);
    expect(usdcPaid([log({ topics: [TRANSFER_TOPIC, CLIENT, pad(WALLET)] })], USDC, CLIENT, WALLET)).toBe(0);
  });

  it("survives empty or malformed data", () => {
    expect(usdcPaid([log({ data: "0x" }), log({ data: "nope" }), log({ data: "-0x5" })], USDC, CLIENT, WALLET)).toBe(0);
  });
});

describe("scores and validators", () => {
  it("isTxHash and isAddress are anchored", () => {
    expect(isTxHash(PAY_TX)).toBe(true);
    expect(isTxHash(PAY_TX + "\n")).toBe(false);
    expect(isTxHash(`javascript:${PAY_TX}`)).toBe(false);
    expect(isAddress(CLIENT)).toBe(true);
    expect(isAddress(`${CLIENT}/../x`)).toBe(false);
    expect(isAddress(42)).toBe(false);
  });

  it("naive skips revoked rows; receipts gives one vote per rater, shrunk to the prior", () => {
    const r = (client: string, value: bigint, revoked = false) => row(file(), { client, value, revoked });
    expect(naive([])).toBe(50);
    expect(naive([r(CLIENT, 100n), r(CLIENT, 0n, true)])).toBe(100);
    expect(receipts([])).toBe(50);
    expect(receipts([r(CLIENT, 10n ** 38n)])).toBeCloseTo((100 + 150) / 4); // clamped
    expect(receipts([r(CLIENT, -(10n ** 38n))])).toBeCloseTo(150 / 4);
    expect(receipts([r(CLIENT, 100n), r(CLIENT, 100n), r(CLIENT, 100n)])).toBeCloseTo((100 + 150) / 4);
    expect(receipts([r(CLIENT, 100n), r(OTHER, 0n)])).toBeCloseTo((100 + 0 + 150) / 5);
  });
});
