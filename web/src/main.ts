import "./style.css";
import { IDENTITY, MAX_SCAN_BLOCKS, REPUTATION, USDC, VALIDATION, client, feedback, identity, paymentLookup } from "./chain";
import { explorerLink, h, pct, short } from "./dom";
import { decodeDataUri, naive, receipts, score, verifyAll } from "./verify";

interface Review {
  client: string; index: number; score: number; tag: string; block: number; tx: string;
  counted: boolean; reason: string; paymentTx: string; usd: number;
}
interface Check {
  requestHash: string; validator: string; trusted: boolean; response: number | null;
  tag: string; block: number; tool: string; paymentTx: string; note: string;
}
interface Agent {
  id: number; owner: string; wallet: string; name: string; description: string;
  reviews: Review[]; validations: Check[]; scores: Record<string, number>;
}
interface Row { method: string; attack: string; cheater_share: number; wrong_share: number; attacker_cost_usd: number }
interface Snapshot {
  generatedAt: string; syncedBlock: number; viewer: string | null; validators: string[];
  methods: string[]; agents: Agent[]; simulation: { summary: string; rows: Row[] };
}

const METHOD_NOTES: Record<string, string> = {
  naive: "Mean of every review. What getSummary returns.",
  receipts: "Only reviews that cite a real USDC payment to the agent; one vote per rater.",
  reviewers: "Receipts, weighted by what the rater paid to agents of other owners.",
  personal: "Per buyer: raters count by how well they agreed with the buyer's own purchases; old reviews decay.",
  validated: "Personal, plus re-checks from validators the buyer trusts.",
};
const ATTACK_NOTES: Record<string, string> = {
  none: "No attack: the baseline.",
  fake: "20 sybils post praise and smears citing invented payments. Free.",
  wash: "The praise cites real payments to the attacker's own sellers, so the money comes back.",
  bought: "Sybils also buy from honest sellers to earn credibility. Costs $0.06 in total.",
  bait: "Cheaters sell honestly for half the rounds, then cash in on the reputation.",
};

/** A note by snapshot key; own keys only, so "__proto__" or "constructor" find nothing. */
const note = (notes: Record<string, string>, key: string) => (Object.hasOwn(notes, key) ? notes[key] : "");

const app = document.querySelector<HTMLDivElement>("#app")!;

function ladder(snap: Snapshot): HTMLElement {
  const { methods, simulation } = snap;
  const attacks = [...new Set(simulation.rows.map((r) => r.attack))];
  const cell = (attack: string, method: string) =>
    simulation.rows.find((r) => r.attack === attack && r.method === method);
  const table = h("table", { class: "ladder" },
    h("thead", {}, h("tr", {}, h("th", { scope: "col" }, "Attack"),
      ...methods.map((m) => h("th", { scope: "col", title: note(METHOD_NOTES, m) }, m)))),
    h("tbody", {}, ...attacks.map((a) => h("tr", {},
      h("th", { scope: "row" }, h("span", { class: "attack" }, a), h("small", {}, note(ATTACK_NOTES, a))),
      ...methods.map((m) => {
        const share = Number(cell(a, m)?.cheater_share);
        if (!Number.isFinite(share)) return h("td", {}, "—");
        const td = h("td", { class: share > 0.5 ? "bad" : share > 0.15 ? "warn" : "good" }, pct(share));
        td.style.setProperty("--heat", String(Math.max(0, Math.min(1, share))));
        return td;
      })))));
  return h("section", { id: "ladder" },
    h("h2", {}, "The attack ladder"),
    h("p", { class: "lede" }, "Share of honest buyers' purchases that went to cheating sellers, by scoring rule (columns) and attack (rows). Each rule closes the hole the one before it left open."),
    h("div", { class: "scroll" }, table),
    h("p", { class: "fine" }, simulation.summary),
    h("dl", { class: "methods" }, ...methods.flatMap((m) => [h("dt", {}, m), h("dd", {}, note(METHOD_NOTES, m))])));
}

function scoreBars(scores: Record<string, number>, methods: string[]): HTMLElement {
  return h("div", { class: "bars" }, ...methods.map((m) => {
    const value = Object.hasOwn(scores, m) ? Number(scores[m]) : NaN;
    const fill = h("span", { class: "fill" });
    fill.style.width = `${Number.isFinite(value) ? Math.max(0, Math.min(100, value)) : 0}%`;
    return h("div", { class: "bar" }, h("span", { class: "label" }, m), h("span", { class: "track" }, fill),
      h("span", { class: "value mono" }, Number.isFinite(value) ? value.toFixed(1) : "—"));
  }));
}

function agentCard(agent: Agent, snap: Snapshot): HTMLElement {
  const reviews = h("table", { class: "rows" },
    h("thead", {}, h("tr", {}, ...["Rater", "Score", "Feedback tx", "Payment", "Verdict"].map((t) => h("th", { scope: "col" }, t)))),
    h("tbody", {}, ...agent.reviews.map((r) => h("tr", {},
      h("td", {}, explorerLink("address", r.client)),
      h("td", { class: "mono" }, r.score),
      h("td", {}, explorerLink("tx", r.tx)),
      h("td", {}, r.counted ? explorerLink("tx", r.paymentTx, `$${r.usd.toFixed(3)}`) : "—"),
      h("td", { class: r.counted ? "ok" : "no" }, r.counted ? "counted" : r.reason)))));
  const checks = agent.validations.length
    ? h("table", { class: "rows" },
        h("thead", {}, h("tr", {}, ...["Validator", "Response", "Checked", "Paid answer", "Note"].map((t) => h("th", { scope: "col" }, t)))),
        h("tbody", {}, ...agent.validations.map((v) => h("tr", {},
          h("td", {}, explorerLink("address", v.validator), v.trusted ? h("small", { class: "ok" }, " trusted") : null),
          h("td", { class: "mono" }, v.response ?? "pending"),
          h("td", {}, v.tool || "—"),
          h("td", {}, explorerLink("tx", v.paymentTx)),
          h("td", {}, v.note || "—")))))
    : h("p", {}, "No validations yet.");
  return h("article", { class: "agent" },
    h("header", {},
      h("h3", {}, agent.name || `Agent ${agent.id}`, " ", h("span", { class: "tag mono" }, `#${agent.id}`)),
      h("p", {}, agent.description),
      h("p", { class: "fine" }, "Owner ", explorerLink("address", agent.owner), " · paid at ", explorerLink("address", agent.wallet))),
    h("h4", {}, snap.viewer ? `Scores as buyer ${short(snap.viewer)} sees them` : "Scores"),
    scoreBars(agent.scores, snap.methods),
    h("h4", {}, `Reviews (${agent.reviews.length})`), h("div", { class: "scroll" }, reviews),
    h("h4", {}, "Validations"), h("div", { class: "scroll" }, checks));
}

function liveSection(snap: Snapshot | null): HTMLElement {
  const out = h("div", { class: "result", "aria-live": "polite" });
  const idInput = h("input", { type: "number", min: "0", step: "1", required: "", value: String(snap?.agents[0]?.id ?? 11147), id: "agent-id" });
  const blocksInput = h("input", { type: "number", min: "1000", max: String(MAX_SCAN_BLOCKS), step: "1000", value: "100000", id: "blocks" });
  const button = h("button", { type: "submit" }, "Check on chain");
  const form = h("form", {},
    h("label", { for: "agent-id" }, "Agent id"), idInput,
    h("label", { for: "blocks" }, "Blocks back"), blocksInput, button);
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const raw = idInput.value.trim();
    if (!/^\d{1,12}$/.test(raw)) { out.replaceChildren(h("p", { class: "no" }, "Enter a whole agent id.")); return; }
    const span = BigInt(Math.min(Number(MAX_SCAN_BLOCKS), Math.max(1000, Math.floor(Number(blocksInput.value) || 100000))));
    button.disabled = true;
    const status = h("p", {}, "Reading identity…");
    out.replaceChildren(status);
    try {
      const agentId = BigInt(raw);
      const who = await identity(agentId);
      const head = await client.getBlockNumber();
      const from = head > span ? head - span : 0n;
      const rows = await feedback(agentId, from, head, (b) => {
        status.textContent = `Scanning feedback… block ${b} of ${head}`;
      });
      status.textContent = `Checking ${rows.length} payment receipts…`;
      const verdicts = await verifyAll(rows, who.wallet, paymentLookup);
      const paid = rows.filter((r) => verdicts.get(r)?.ok);
      const reg = decodeDataUri(who.uri);
      const name = typeof reg?.name === "string" ? reg.name.slice(0, 80) : `Agent ${agentId}`;
      out.replaceChildren(
        h("h3", {}, name, " ", h("span", { class: "tag mono" }, `#${agentId}`)),
        h("p", { class: "fine" }, "Owner ", explorerLink("address", who.owner), " · paid at ", explorerLink("address", who.wallet),
          ` · blocks ${from}–${head}`),
        scoreBars({ naive: naive(rows), receipts: receipts(paid) }, ["naive", "receipts"]),
        h("p", { class: "fine" }, "personal and validated depend on who is asking, and reviewers on every agent a rater paid, so they come from the CLI snapshot above."),
        rows.length
          ? h("div", { class: "scroll" }, h("table", { class: "rows" },
              h("thead", {}, h("tr", {}, ...["Rater", "Score", "Feedback tx", "Verdict"].map((t) => h("th", { scope: "col" }, t)))),
              h("tbody", {}, ...rows.map((r) => {
                const v = verdicts.get(r)!;
                return h("tr", {}, h("td", {}, explorerLink("address", r.client)), h("td", { class: "mono" }, score(r)),
                  h("td", {}, explorerLink("tx", r.tx)),
                  h("td", { class: v.ok ? "ok" : "no" }, v.ok ? `paid $${v.payment.usd.toFixed(3)}` : v.reason));
              }))))
          : h("p", {}, "No feedback in that range."));
    } catch (e) {
      const msg = e instanceof Error ? e.message.split("\n")[0].slice(0, 200) : "unknown error";
      out.replaceChildren(h("p", { class: "no" }, `Could not read that agent: ${msg}`));
    } finally {
      button.disabled = false;
    }
  });
  return h("section", { id: "check" },
    h("h2", {}, "Check any agent"),
    h("p", { class: "lede" }, "Reads the official ERC-8004 registries on Base Sepolia from your browser, decodes each review's file, checks its hash, and looks up the USDC transfer it cites. No server in between."),
    form, out);
}

function howItWorks(): HTMLElement {
  const steps = [
    ["Register", "The seller gets an ERC-8004 identity whose file names its MCP endpoint and wallet."],
    ["Pay", "The buyer's capped wallet pays $0.001 USDC per call over x402 (EIP-3009, settled by a facilitator)."],
    ["Rate", "The buyer posts feedback whose file carries proofOfPayment; the contract emits its hash."],
    ["Validate", "The seller asks a validator to re-check a sold answer; the validator refetches the source and responds 0–100."],
    ["Score", "Anyone recomputes the scores from events, files and USDC Transfer logs."],
  ];
  const contracts: [string, string][] = [
    ["Identity Registry (official)", IDENTITY], ["Reputation Registry (official)", REPUTATION],
    ["Validation Registry (official contract, this project's deployment)", VALIDATION], ["USDC (Circle, testnet)", USDC],
  ];
  return h("section", { id: "how" },
    h("h2", {}, "How it works"),
    h("ol", { class: "steps" }, ...steps.map(([t, d]) => h("li", {}, h("strong", {}, t), " ", d))),
    h("h3", {}, "Contracts on Base Sepolia"),
    h("ul", { class: "contracts" }, ...contracts.map(([n, a]) => h("li", {}, n, ": ", explorerLink("address", a, a)))),
    h("p", { class: "fine" }, "Testnet only. Test USDC has no value. Source and limitations: ",
      (() => { const a = document.createElement("a"); a.href = "https://github.com/MAJIIDMN/agent-economy"; a.rel = "noopener noreferrer"; a.textContent = "github.com/MAJIIDMN/agent-economy"; return a; })(), "."));
}

async function main() {
  let snap: Snapshot | null = null;
  try {
    const r = await fetch("/data/snapshot.json", { cache: "no-cache" });
    if (r.ok) snap = (await r.json()) as Snapshot;
  } catch { /* the live check still works without a snapshot */ }
  const sections: Node[] = [];
  if (snap) {
    sections.push(ladder(snap));
    sections.push(h("section", { id: "live" },
      h("h2", {}, "Live on Base Sepolia"),
      h("p", { class: "lede" }, `Snapshot from the CLI indexer, ${snap.generatedAt.replace("T", " ").replace("Z", " UTC")}, through block ${snap.syncedBlock}. Every row links to its transaction.`),
      ...snap.agents.map((a) => agentCard(a, snap!))));
  }
  sections.push(liveSection(snap), howItWorks());
  app.replaceChildren(...sections);
}

void main();
