// @vitest-environment jsdom
// Feeds a hostile snapshot and hostile chain data through the real page, with the chain mocked.
import { beforeAll, describe, expect, it, vi } from "vitest";
import { keccak256, type Hex } from "viem";
import type { FeedbackRow } from "./verify";

const mocks = vi.hoisted(() => ({
  identity: vi.fn(),
  feedback: vi.fn(),
  paymentLookup: vi.fn(),
  getBlockNumber: vi.fn(),
}));

vi.mock("./chain", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./chain")>();
  return {
    ...actual,
    identity: mocks.identity,
    feedback: mocks.feedback,
    paymentLookup: mocks.paymentLookup,
    client: { getBlockNumber: mocks.getBlockNumber },
  };
});

const XSS = `<img src=x onerror="alert(1)"><script>alert(2)</script>`;
const ADDR = "0xb0e0b220e31eb701b358026be8559953d39151d8";
const WALLET = "0x7502c3ac346916c2a7a7403d41b9dd1c47f3f9a7";
const TX = `0x${"ab".repeat(32)}`;
const base64 = (raw: Uint8Array) => btoa(Array.from(raw, (b) => String.fromCharCode(b)).join(""));
const b64 = (s: string) => base64(new TextEncoder().encode(s));

const snapshot = {
  generatedAt: `2026-12-07T00:00:00Z${XSS}`,
  syncedBlock: XSS,
  viewer: `javascript:alert(1)${XSS}`,
  validators: [XSS],
  methods: ["naive", "receipts", "__proto__", "constructor", XSS],
  agents: [{
    id: `1" onfocus="alert(1)`,
    owner: "javascript:alert(1)",
    wallet: `//evil.example/${ADDR}`,
    name: XSS,
    description: XSS,
    reviews: [
      { client: `data:text/html,${XSS}`, index: 1, score: XSS, tag: XSS, block: 1, tx: `${TX}"><script>`,
        counted: true, reason: XSS, paymentTx: "javascript:alert(1)", usd: 1 },
      { client: ADDR, index: 2, score: 100, tag: "accuracy", block: 2, tx: TX, counted: false, reason: XSS,
        paymentTx: TX, usd: 0 },
    ],
    validations: [{ requestHash: XSS, validator: XSS, trusted: true, response: XSS, tag: XSS, block: 1,
      tool: XSS, paymentTx: XSS, note: XSS }],
    scores: { naive: "url(https://evil.example/x)", receipts: 1e400, __proto__: 5, [XSS]: "0;background:red" },
  }],
  simulation: {
    summary: XSS,
    rows: [
      { method: "naive", attack: XSS, cheater_share: "1;background:url(//evil.example)", wrong_share: 0, attacker_cost_usd: 0 },
      { method: "receipts", attack: XSS, cheater_share: 0.2, wrong_share: 0, attacker_cost_usd: 0 },
      { method: "constructor", attack: "__proto__", cheater_share: -3, wrong_share: 0, attacker_cost_usd: 0 },
    ],
  },
};

let app: HTMLElement;

/** Nothing executable, no handlers, and links only to the explorer or the repo. */
function expectInert(root: HTMLElement) {
  expect(root.querySelector("script, img, iframe, object, embed, svg, style, link, meta, base, form[action]")).toBeNull();
  for (const el of root.querySelectorAll("*")) {
    for (const { name, value } of el.attributes) {
      expect(name.startsWith("on"), `${el.tagName} ${name}`).toBe(false);
      if (name === "style") expect(value).toMatch(/^(--heat: [0-9.e-]+|width: [0-9.e-]+%);$/);
    }
  }
  for (const a of root.querySelectorAll("a")) {
    expect(a.getAttribute("href")).toMatch(
      /^(https:\/\/sepolia\.basescan\.org\/(tx\/0x[0-9a-fA-F]{64}|address\/0x[0-9a-fA-F]{40})|https:\/\/github\.com\/MAJIIDMN\/agent-economy)$/,
    );
  }
}

beforeAll(async () => {
  document.body.innerHTML = `<main id="app"></main>`; // fixed test markup, not data
  app = document.querySelector("#app")!;
  vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, json: async () => snapshot })));
  await import("./main");
  await vi.waitFor(() => expect(app.querySelector("#how")).not.toBeNull());
});

describe("snapshot rendering", () => {
  it("renders every hostile string as text", () => {
    expect(app.querySelector("#ladder")).not.toBeNull();
    expect(app.querySelector("#live")).not.toBeNull();
    expect(app.textContent).toContain(XSS);
    expectInert(app);
  });

  it("does not resolve notes through the prototype", () => {
    expect(app.textContent).not.toContain("[native code]");
    expect(app.textContent).not.toContain("[object Object]");
  });

  it("shows a dash for missing or non-finite scores instead of crashing", () => {
    const values = [...app.querySelectorAll("#live .bar .value")].map((n) => n.textContent);
    expect(values).toContain("—");
  });

  it("keeps the agent id an attribute value", () => {
    const input = app.querySelector<HTMLInputElement>("#agent-id")!;
    expect(input.getAttribute("value")).toBe(snapshot.agents[0].id);
    expect(input.getAttribute("onfocus")).toBeNull();
  });
});

describe("live check", () => {
  const form = () => app.querySelector<HTMLFormElement>("#check form")!;
  const result = () => app.querySelector<HTMLElement>("#check .result")!;

  async function submit(id: string, blocks = "100000") {
    result().replaceChildren();
    app.querySelector<HTMLInputElement>("#agent-id")!.value = id;
    app.querySelector<HTMLInputElement>("#blocks")!.value = blocks;
    // Dispatch directly: the browser's min/max/step validation is easy to bypass, so test the handler's own checks.
    form().dispatchEvent(new Event("submit", { cancelable: true }));
    await vi.waitFor(() => expect(app.querySelector<HTMLButtonElement>("#check button")!.disabled).toBe(false));
  }

  function feedbackRow(i: number): FeedbackRow {
    const tx = `0x${i.toString(16).padStart(64, "0")}` as Hex;
    const raw = new TextEncoder().encode(JSON.stringify({
      agentRegistry: "r", agentId: 7, clientAddress: `eip155:84532:${ADDR}`, createdAt: "t", value: 100, tag1: XSS,
      proofOfPayment: { fromAddress: ADDR, toAddress: WALLET, chainId: "84532", txHash: tx },
    }));
    return {
      agentId: 7n, client: ADDR, index: BigInt(i), value: 100n, decimals: 0, tag1: XSS,
      feedbackURI: "data:application/json;base64," + base64(raw),
      feedbackHash: keccak256(raw), block: 1n, tx, revoked: false,
    };
  }

  it("refuses ids that are not whole numbers without touching the chain", async () => {
    for (const id of ["1e3", "-1", "0x10", "1.5", "１２", "1".repeat(13)]) {
      await submit(id);
      expect(result().textContent).toBe("Enter a whole agent id.");
    }
    expect(mocks.identity).not.toHaveBeenCalled();
  });

  it("clamps the block span whatever is typed", async () => {
    mocks.identity.mockResolvedValue({ owner: ADDR, wallet: WALLET, uri: "" });
    mocks.getBlockNumber.mockResolvedValue(10_000_000n);
    mocks.feedback.mockResolvedValue([]);
    for (const [typed, span] of [["1e400", 100_000n], ["999999999", 100_000n], ["-5", 1000n], ["abc", 100_000n],
      ["1500.7", 1500n]] as const) {
      mocks.feedback.mockClear();
      await submit("7", typed);
      expect(mocks.feedback.mock.calls[0][1], typed).toBe(10_000_000n - span);
      expect(mocks.feedback.mock.calls[0][2]).toBe(10_000_000n);
    }
  });

  it("renders a hostile registration name and review as text, and caps receipt lookups", async () => {
    mocks.identity.mockResolvedValue({
      owner: "javascript:alert(1)", wallet: WALLET,
      uri: "data:application/json;base64," + b64(JSON.stringify({ name: XSS + "x".repeat(200) })),
    });
    mocks.feedback.mockResolvedValue(Array.from({ length: 250 }, (_, i) => feedbackRow(i + 1)));
    mocks.paymentLookup.mockReset();
    mocks.paymentLookup.mockImplementation(async (tx: string) => ({ txHash: tx, usd: 0.001 }));
    await submit("7");
    expect(mocks.paymentLookup).toHaveBeenCalledTimes(200);
    expect(result().querySelector("h3")!.textContent).toContain(XSS);
    expect(result().querySelector("h3")!.firstChild!.textContent).toHaveLength(80);
    expect(result().textContent).toContain("not checked: receipt lookup limit reached");
    expectInert(app);
  });

  it("shows RPC errors as text", async () => {
    mocks.identity.mockRejectedValue(new Error(`${XSS}\nsecond line`));
    await submit("7");
    expect(result().textContent).toBe(`Could not read that agent: ${XSS}`);
    expectInert(app);
  });
});
