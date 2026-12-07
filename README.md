# agent-economy

[![ci](https://github.com/MAJIIDMN/agent-economy/actions/workflows/ci.yml/badge.svg)](https://github.com/MAJIIDMN/agent-economy/actions/workflows/ci.yml)

AI agents that sell data per call over [x402](https://docs.x402.org), buy it under spending caps, and rate each other on [ERC-8004](https://eips.ethereum.org/EIPS/eip-8004). Only feedback backed by a real payment counts. A market simulation measures how far that gets you against sybil attacks, and where it stops working.

It is the trust layer of a three-repo stack:

| Repo | Role |
|---|---|
| [mcp-open-data](https://github.com/MAJIIDMN/mcp-open-data) | **Seller.** MCP server whose data tools cost $0.001 of USDC per call over x402. It also ships the capped buyer wallet used here. |
| [multi-agent-research-team](https://github.com/MAJIIDMN/multi-agent-research-team) | **Buyer.** Research agents that buy World Bank series inside a per-report budget and cite them. |
| agent-economy (this repo) | **Trust.** ERC-8004 identities, receipt-gated feedback, trust scores, simulation and the end-to-end demo. |

Testnet only: Base Sepolia, Circle's test USDC, the official ERC-8004 registries. No mainnet keys and no real money.

## Contents

[Results](#results) · [How it works](#how-it-works) · [Quickstart](#quickstart) · [Live on Base Sepolia](#live-on-base-sepolia) · [Trust scores](#trust-scores) · [Repository layout](#repository-layout) · [Limitations](#limitations) · [License](#license)

## Results

`make simulate`: 12 honest buyers, 3 honest and 2 cheating sellers, 20 sybil wallets, 30 rounds, $0.001 per answer, mean of 3 seeds. Each round, every honest buyer buys from the best-scored seller (10% of the time from a random one) and rates it. The attacker owns the cheating sellers. Every round, each sybil rates each cheater 100 and one honest seller 0.

| Attack | Scoring | Purchases from cheaters | Wrong answers bought | Attack cost paid to others (USD) |
|---|---|---|---|---|
| none | naive | 6% | 9% | 0.000 |
| none | receipts | 6% | 9% | 0.000 |
| none | reviewers | 6% | 9% | 0.000 |
| fake | naive | 92% | 75% | 0.000 |
| fake | receipts | 5% | 8% | 0.000 |
| fake | reviewers | 7% | 9% | 0.000 |
| wash | naive | 92% | 73% | 0.000 |
| wash | receipts | 12% | 13% | 0.000 |
| wash | reviewers | 5% | 9% | 0.000 |
| bought | naive | 90% | 72% | 0.060 |
| bought | receipts | 90% | 72% | 0.060 |
| bought | reviewers | 90% | 72% | 0.060 |

What the attacks mean:

- `fake`: the reviews cite invented transactions. Free.
- `wash`: the praise is backed by real payments to the attacker's own sellers, so the money comes back. The smears are unpaid.
- `bought`: like `wash`, but each sybil also buys once from every honest seller. That backs its smears and earns it credibility. The money goes to the victims.

What the table shows:

- **Plain averaging (`naive`)** is captured by free fake reviews. This is `getSummary` over every client.
- **Receipt gating (`receipts`)** stops fake reviews. Wash trading partly gets through it (12% of purchases).
- **Weighting raters by money paid to *other* agents (`reviewers`)** also stops wash trading, because paying yourself earns no credibility.
- **None of the three survives the `bought` attack.** Here 20 sybils spend $0.06 at the honest sellers. The defense turns a free attack into a paid one, but the price of the attack is set by the price of the goods: with $0.001 answers it is cheap. Raising `credibility_usd`, decaying old reviews, or letting buyers trust their own experience first would raise that price; none of these is modelled yet.

`make demo` runs the offline end-to-end flow:

1. Two seller agents register in an in-memory ERC-8004 registry.
2. A buyer's capped wallet pays each of them over x402: real EIP-3009 signatures, checked by mcp-open-data's paywall with a local facilitator.
3. The buyer checks the answers against a reference and rates both sellers, attaching each payment as proof.
4. A sybil rates the cheater 100 with an invented proof.

Result:

| Seller | naive | receipts | reviewers |
|---|---|---|---|
| honest-data | 100.0 | 62.5 | 59.1 |
| cheap-data | 33.3 | 37.5 | 40.9 |

The sybil's review is listed as not counted. Scores sit near 50 because two paid reviews from one buyer are weighed against a neutral prior worth three.

## How it works

```mermaid
flowchart LR
    B[Buyer agent<br/>capped wallet] -- "1. call tool, get 402 price" --> S[Seller MCP server<br/>x402 paywall]
    B -- "2. retry with EIP-3009 authorization" --> S
    S -- "3. settle" --> F[x402 facilitator]
    F -- "USDC transfer" --> C[(Base Sepolia)]
    B -- "4. giveFeedback(value, data: URI, hash)" --> R[ERC-8004<br/>Reputation Registry]
    S -. "register(agentURI)" .-> I[ERC-8004<br/>Identity Registry]
    T[Trust scorer] -- "feedback + files" --> R
    T -- "USDC Transfer logs" --> C
```

- **Identity.** A seller registers with `register(agentURI)`. The URI is a base64 `data:` registration file (`registration-v1`) listing its MCP endpoint, its wallet and `x402Support: true`, so nothing has to be hosted. `agentWallet` starts as the owner's address, which is also the x402 `payTo`.
- **Feedback with proof of payment.** After a purchase, the buyer builds a feedback file following the spec's off-chain structure. Its `proofOfPayment` holds `fromAddress`, `toAddress`, `chainId` and `txHash`. The buyer sends the file as a `data:` URI in `feedbackURI`, with its keccak-256 as `feedbackHash`. The contract refuses feedback from the agent's owner.
- **Verification** (`receipts.py`) checks five things:
  - the file decodes and matches the hash;
  - it names the same agent and client as the on-chain entry;
  - the cited transaction moved USDC from that client to the agent's wallet (read from the `Transfer` log on chain, or from the facilitator's settlements offline);
  - no other review already used that payment.
- **Scoring** (`trust.py`) reads only what the registry and the chain expose, so anyone can recompute it. See [Trust scores](#trust-scores).

## Quickstart

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/). No keys, funds or network beyond installing.

```bash
git clone https://github.com/MAJIIDMN/agent-economy && cd agent-economy
make setup        # uv sync, copy .env.example to .env
make test         # 22 offline tests
make simulate     # the table above, also written to runs/simulation.md
make demo         # offline end to end, runs/demo.md
```

`uv run agent-economy simulate --sybils 40 --price 0.01` reruns the market with other parameters.

## Live on Base Sepolia

You need two testnet wallets in `.env` (`SELLER_KEY`, `BUYER_KEY`). Fund them first:

- **Buyer:** test USDC from [faucet.circle.com](https://faucet.circle.com) (choose Base Sepolia), and a little Base Sepolia ETH for the feedback transaction.
- **Seller:** a little Base Sepolia ETH for the registration transaction.

`make balances` shows what each wallet holds; it prints addresses, never keys.

```bash
# terminal 1, in mcp-open-data, with MCPKIT_PAY_TO set to the seller's address
make serve-paid
# terminal 2, here
make demo-live                         # registers the seller, buys once, rates it, scores it
uv run agent-economy demo --live --agent-id 123   # reuse an existing registration
uv run agent-economy score 123 456     # trust scores of any agents, from on-chain data
```

The buyer's wallet only pays the seller's address, at most $0.01 in total. The x402 facilitator pays the gas for settlement. ERC-8004 transactions are paid by the sender.

### Live run (2026-12-07)

The whole loop has run once on Base Sepolia, with mcp-open-data served locally in paid mode:

| Step | Transaction |
|---|---|
| Seller registers as ERC-8004 agent **#11147** (registration file as a `data:` URI) | [0xea60…c197](https://sepolia.basescan.org/tx/0xea608f22a4d2bc066ba6d6094e9d365c35302f8d3c0d7eefbb9456e0939fc197) |
| Buyer pays $0.001 USDC for `wb_get_indicator_data` (EIP-3009, settled by the x402.org facilitator) | [0xe025…f5a4](https://sepolia.basescan.org/tx/0xe025a2aa7cb721d83caeb5a4e17b50419e6f77dd00f7350fadef2a124f82f5a4) |
| Buyer posts feedback 100 with that payment as `proofOfPayment` | [0xa9fa…9e2e](https://sepolia.basescan.org/tx/0xa9fafe3a692075c6abd25617f5a7c77d64633ef1ba75cd1b417492cc1e049e2e) |

Two earlier attempts paid and rated as well ([feedback 1](https://sepolia.basescan.org/tx/0xc4c9e817f6cd725d7f6290984ee3ec16ea277cf85fc7bcdbc1046208bc9463e8), [feedback 2](https://sepolia.basescan.org/tx/0xf6b974e37539e03adce8ffa468e97278f974afd6b4228052749152466cfe4d6d)). They then crashed while reading the feedback back, because `sepolia.base.org` refuses `eth_getLogs`; that is fixed. `uv run agent-economy score 11147` recomputes the scores from chain data alone. All three reviews verify against USDC `Transfer` logs:

| Agent | naive | receipts | reviewers | Feedback |
|---|---|---|---|---|
| 11147 | 100.0 | 62.5 | 50.0 | 3 |

`receipts` counts the three reviews as one rater's vote, shrunk toward the prior. `reviewers` stays at the prior because this buyer has paid no agent of another owner yet.

| Contract (Base Sepolia, chain 84532) | Address |
|---|---|
| ERC-8004 Identity Registry | `0x8004A818BFB912233c491871b3d84c89A494BD9e` |
| ERC-8004 Reputation Registry | `0x8004B663056A597Dffe9eCcC1965A193B7388713` |
| USDC (Circle, test) | `0x036CbD53842c5426634e7929541eC2318f3dCF7e` |

`uv run pytest -m live` checks over the public RPC, read-only, that the registries are deployed and wired together.

## Trust scores

| Method | Counts | Weight per rater | Defeated by |
|---|---|---|---|
| `naive` | every feedback | one per review | free fake reviews |
| `receipts` | feedback with a verified payment, one review per payment | 1, one vote per rater | wash trading (partly) |
| `reviewers` | as `receipts` | `min(1, USD paid to agents of other owners / credibility_usd)` | sybils that buy from honest sellers |

`receipts` and `reviewers` average each rater's reviews of an agent before weighting, so rating every round gives no more say than rating once. Both shrink toward a prior of 50 worth three votes. Defaults: `credibility_usd = 0.003`, `prior_weight = 3`.

`MemoryRegistry` follows the official contracts where it matters:

- agent ids count from 0;
- the owner cannot rate its own agent;
- `valueDecimals` is at most 18;
- `getSummary` needs a client list and averages in WAD at the most common precision.

It also keeps the fields the contract only emits (endpoint, URI, hash), as an indexer would. `ChainRegistry` has the same methods and calls the real contracts with the official ABIs. It reads feedback URIs from `NewFeedback` events.

## Repository layout

```
src/agenteconomy/
  chain.py        Base Sepolia addresses, official ABIs (abis/)
  registry.py     MemoryRegistry and ChainRegistry (ERC-8004 identity + reputation)
  feedback.py     feedback and registration files as data: URIs, keccak hashes
  receipts.py     proof-of-payment checks: Ledger (offline), ChainLookup (USDC Transfer logs)
  trust.py        naive / receipts / reviewers scoring
  simulation.py   the market and the attacks
  demo.py         offline and live end-to-end flows over real x402
  cli.py          agent-economy simulate | demo | score | balances
tests/            offline tests; test_live.py reads Base Sepolia (-m live)
docs/             architecture notes
```

## Limitations

- The simulation is small and stylised: buyers detect a wrong answer 90% of the time, all sellers charge the same price, gas is not counted, and nobody's ratings decay. Read the numbers as a comparison of scoring rules, not as a forecast.
- `reviewers` credibility can be bought, as the `bought` row shows. Stronger defenses (decay, stake, buyers' own experience, transitive trust like EigenTrust) are not implemented.
- `ChainRegistry.feedback` scans events for the last 200,000 blocks by default (about 4.6 days on Base Sepolia), in windows it halves when the RPC refuses. Older feedback needs `from_block` or an indexer. The default RPC is publicnode, because `sepolia.base.org` refuses `eth_getLogs`.
- The live run below is a single seller and buyer, both owned by the author. It shows that the mechanics work on chain, not that the trust scores mean anything at that scale.
- No ERC-8004 Validation Registry yet.

## License

[MIT](LICENSE). The ERC-8004 ABIs in `src/agenteconomy/abis/` come from [erc-8004/erc-8004-contracts](https://github.com/erc-8004/erc-8004-contracts) (MIT).
