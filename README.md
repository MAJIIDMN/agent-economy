# agent-economy

[![ci](https://github.com/MAJIIDMN/agent-economy/actions/workflows/ci.yml/badge.svg)](https://github.com/MAJIIDMN/agent-economy/actions/workflows/ci.yml)

AI agents that sell data per call over [x402](https://docs.x402.org), buy it under spending caps, and rate each other on [ERC-8004](https://eips.ethereum.org/EIPS/eip-8004). Only feedback backed by a real payment counts. A market simulation measures how far that gets you against sybil attacks, and where it stops working.

It is the trust layer of a three-repo stack:

| Repo | Role |
|---|---|
| [mcp-open-data](https://github.com/MAJIIDMN/mcp-open-data) | **Seller.** MCP server whose data tools cost $0.001 of USDC per call over x402. It also ships the capped buyer wallet used here. |
| [multi-agent-research-team](https://github.com/MAJIIDMN/multi-agent-research-team) | **Buyer.** Research agents that buy World Bank series inside a per-report budget and cite them. |
| agent-economy (this repo) | **Trust.** ERC-8004 identities, receipt-gated feedback, validations, five trust scores, an indexer, a simulation, the end-to-end demo and a web interface. |

**Web interface:** [agent-economy-pied.vercel.app](https://agent-economy-pied.vercel.app). It shows the attack ladder, every review of the live agent with its verdict, and checks any agent on chain from your browser.

Testnet only: Base Sepolia, Circle's test USDC, the official ERC-8004 registries. No mainnet keys and no real money.

## Contents

[Results](#results) · [How it works](#how-it-works) · [Quickstart](#quickstart) · [Live on Base Sepolia](#live-on-base-sepolia) · [Web interface](#web-interface) · [Trust scores](#trust-scores) · [Security](#security) · [Repository layout](#repository-layout) · [Limitations](#limitations) · [License](#license)

## Results

`make simulate`: 12 honest buyers, 3 honest and 2 cheating sellers, 20 sybil wallets, 30 rounds, $0.001 per answer, mean of 3 seeds. Each round, every honest buyer buys from the seller it scores best (10% of the time from a random one) and rates it. The attacker owns the cheating sellers. Every round, each sybil rates each cheater 100 and one honest seller 0. Each round an honest seller also has a 20% chance of getting one answer re-checked by a trusted validator. Share of honest purchases that went to cheaters:

| Attack | naive | receipts | reviewers | personal | validated | Attack cost paid to others |
|---|---|---|---|---|---|---|
| none | 6% | 5% | 7% | 6% | 5% | $0 |
| fake | 94% | 5% | 6% | 6% | 3% | $0 |
| wash | 93% | 14% | 6% | 8% | 5% | $0 |
| bought | 93% | 93% | 93% | **7%** | **5%** | $0.06 |
| bait | 38% | 37% | 23% | 21% | 24% | $0 |

The full table, with the share of wrong answers bought, is in `runs/simulation.md` after `make simulate`.

What the attacks mean:

- `fake`: the reviews cite invented transactions. Free.
- `wash`: the praise is backed by real payments to the attacker's own sellers, so the money comes back. The smears are unpaid.
- `bought`: like `wash`, but each sybil also buys once from every honest seller. That backs its smears and earns it credibility. The money goes to the victims.
- `bait`: no sybils. The cheaters sell honestly for the first 15 rounds, then cheat on the reputation they built.

What the table shows:

- **Plain averaging (`naive`)** is captured by free fake reviews. This is `getSummary` over every client.
- **Receipt gating (`receipts`)** stops fake reviews. Wash trading partly gets through it.
- **Weighting raters by money paid to *other* agents (`reviewers`)** also stops wash trading, because paying yourself earns no credibility. It falls to `bought`: 20 sybils spend $0.06 at the honest sellers and capture 93% of purchases.
- **Trusting raters who agree with your own purchases (`personal`)** stops `bought`. A sybil that smeared a seller the buyer was happy with, or praised a cheater the buyer caught, loses its say with that buyer however much it paid. Buyers with no experience yet still see strangers' credibility, which is why the share is not zero.
- **Adding trusted re-checks (`validated`)** helps a little more. A validator's response cannot be faked, but the seller chooses what to submit, so it is evidence for honest sellers, not against cheaters.
- **`bait` is only partly answered.** Decay and personal experience shorten the cash-in window (38% to 21% of purchases), but cheaters still sell to the buyers who have not caught them yet. The wrong answers bought stay at 7–9% in every column, because buyers catch the switch within a few rounds anyway.

`make demo` runs the offline end-to-end flow:

1. Two seller agents register in an in-memory ERC-8004 registry.
2. A buyer's capped wallet pays each of them over x402: real EIP-3009 signatures, checked by mcp-open-data's paywall with a local facilitator.
3. The buyer checks the answers against a reference and rates both sellers, attaching each payment as proof.
4. A sybil rates the cheater 100 with an invented proof.
5. The honest seller asks a validator to re-check one sold answer; the cheater asks its own rubber-stamp validator.

Result, as the buyer sees it (trusting only the real validator):

| Seller | naive | receipts | reviewers | personal | validated |
|---|---|---|---|---|---|
| honest-data | 100.0 | 62.5 | 59.1 | 75.0 | 86.4 |
| cheap-data | 33.3 | 37.5 | 40.9 | 25.0 | 25.0 |

The sybil's review is listed as not counted, and the rubber stamp's approval is ignored because the buyer does not trust that validator.

## How it works

```mermaid
flowchart LR
    B[Buyer agent<br/>capped wallet] -- "1. call tool, get 402 price" --> S[Seller MCP server<br/>x402 paywall]
    B -- "2. retry with EIP-3009 authorization" --> S
    S -- "3. settle" --> F[x402 facilitator]
    F -- "USDC transfer" --> C[(Base Sepolia)]
    B -- "4. giveFeedback(value, data: URI, hash)" --> R[ERC-8004<br/>Reputation Registry]
    S -. "register(agentURI)" .-> I[ERC-8004<br/>Identity Registry]
    S -- "5. validationRequest" --> V[ERC-8004<br/>Validation Registry]
    W[Validator] -- "6. re-check, validationResponse" --> V
    T[Trust scorer] -- "feedback + files" --> R
    T -- "responses" --> V
    T -- "USDC Transfer logs" --> C
```

- **Identity.** A seller registers with `register(agentURI)`. The URI is a base64 `data:` registration file (`registration-v1`) listing its MCP endpoint, its wallet and `x402Support: true`, so nothing has to be hosted. `agentWallet` starts as the owner's address, which is also the x402 `payTo`.
- **Feedback with proof of payment.** After a purchase, the buyer builds a feedback file following the spec's off-chain structure. Its `proofOfPayment` holds `fromAddress`, `toAddress`, `chainId` and `txHash`. The buyer sends the file as a `data:` URI in `feedbackURI`, with its keccak-256 as `feedbackHash`. The contract refuses feedback from the agent's owner.
- **Verification** (`receipts.py`) checks five things:
  - the file decodes and matches the hash;
  - it names the same agent and client as the on-chain entry;
  - the cited transaction moved USDC from that client to the agent's wallet (read from the `Transfer` log on chain, or from the facilitator's settlements offline);
  - no other review already used that payment.
- **Validation** (`validation.py`, `validator.py`). The seller files `validationRequest` naming a validator and a request file: the tool call, the rows it sold and the payment. The validator refetches the series from api.worldbank.org and responds with the share of rows that match (0–100) and a response file. The ERC-8004 team has not deployed this registry yet, so this project deploys the official `ValidationRegistryUpgradeable` behind a UUPS proxy ([contracts/](contracts/README.md)).
- **Indexing** (`indexer.py`). Feedback URIs, revocations and validation files exist only in events. The indexer keeps them in SQLite and resumes each agent from the last block it synced, so scores do not rescan the chain.
- **Scoring** (`trust.py`) reads only what the registry and the chain expose, so anyone can recompute it. See [Trust scores](#trust-scores).

## Quickstart

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/). No keys, funds or network beyond installing.

```bash
git clone https://github.com/MAJIIDMN/agent-economy && cd agent-economy
make setup        # uv sync, copy .env.example to .env
make test         # offline tests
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
uv run agent-economy score 123 --viewer 0xBUYER --validator 0xVALIDATOR   # as one buyer sees them
uv run agent-economy index 123         # sync events into runs/index.sqlite
python scripts/deploy_validation.py    # deploy your own Validation Registry (already done, see below)
```

The buyer's wallet only pays the seller's address, at most $0.01 in total. The x402 facilitator pays the gas for settlement. ERC-8004 transactions are paid by the sender.

### Live runs (2026-12-07)

The whole loop has run on Base Sepolia, with mcp-open-data served locally in paid mode:

| Step | Transaction |
|---|---|
| Seller registers as ERC-8004 agent **#11147** (registration file as a `data:` URI) | [0xea60…c197](https://sepolia.basescan.org/tx/0xea608f22a4d2bc066ba6d6094e9d365c35302f8d3c0d7eefbb9456e0939fc197) |
| Buyer pays $0.001 USDC for `wb_get_indicator_data` (EIP-3009, settled by the x402.org facilitator) | [0x0dd2…d935](https://sepolia.basescan.org/tx/0x0dd2340cf70930bd5b01b305b2246452fbaacfb69a88526b4ff7590e5d5ad935) |
| Buyer posts feedback 100 with that payment as `proofOfPayment` | [0x767c…67ae](https://sepolia.basescan.org/tx/0x767c498f1a69b565f9c9bbb34abe426c61de53f5013026d3456c00220cd967ae) |
| Seller asks for a re-check of the sold rows | [0xb733…dbe9](https://sepolia.basescan.org/tx/0xb73392e125e630b840189e0be724b6230cf47edc925082da9580a15f746adbe9) |
| Validator refetches the series from the World Bank API and responds 100 ("3 of 3 rows match the source") | [0x2988…0336](https://sepolia.basescan.org/tx/0x2988c575f45fac927c98178d68846a08960ca197f10ed7f3f253f091ed690336) |

Three earlier runs paid and rated as well ([1](https://sepolia.basescan.org/tx/0xc4c9e817f6cd725d7f6290984ee3ec16ea277cf85fc7bcdbc1046208bc9463e8), [2](https://sepolia.basescan.org/tx/0xf6b974e37539e03adce8ffa468e97278f974afd6b4228052749152466cfe4d6d), [3](https://sepolia.basescan.org/tx/0xa9fafe3a692075c6abd25617f5a7c77d64633ef1ba75cd1b417492cc1e049e2e)). All four reviews verify against USDC `Transfer` logs. `agent-economy score 11147 --viewer <buyer> --validator <buyer>` recomputes from chain data alone:

| Agent | naive | receipts | reviewers | personal | validated | Feedback | Validations |
|---|---|---|---|---|---|---|---|
| 11147 | 100.0 | 62.5 | 50.0 | 75.0 | 86.4 | 4 | 1 |

`receipts` counts the four reviews as one rater's vote, shrunk toward the prior. `reviewers` stays at the prior because this buyer has paid no agent of another owner yet. Only two testnet wallets exist here, so the buyer's wallet doubles as the validator; a real deployment would use an independent one.

| Contract (Base Sepolia, chain 84532) | Address |
|---|---|
| ERC-8004 Identity Registry (official) | `0x8004A818BFB912233c491871b3d84c89A494BD9e` |
| ERC-8004 Reputation Registry (official) | `0x8004B663056A597Dffe9eCcC1965A193B7388713` |
| ERC-8004 Validation Registry (official contract, deployed by this project, [proxy](https://sepolia.basescan.org/address/0x19521306928A9C3c9213bfA3C5c2937a6176d4e5)) | `0x19521306928A9C3c9213bfA3C5c2937a6176d4e5` |
| USDC (Circle, test) | `0x036CbD53842c5426634e7929541eC2318f3dCF7e` |

`uv run pytest -m live` checks over the public RPC, read-only, that the registries are deployed and wired together.

## Web interface

The page lives in its own repository, [web3-web-agent](https://github.com/MAJIIDMN/web3-web-agent), because it serves the whole stack (seller, buyer and this trust layer). It is deployed on Vercel at [agent-economy-pied.vercel.app](https://agent-economy-pied.vercel.app).

- **Attack ladder:** the simulation table as a heat map.
- **Live agent:** the indexed snapshot of agent 11147 (`make web-data WEB_DIR=<web3-web-agent checkout>` writes its `public/data/snapshot.json`): scores, every review with its verdict and payment, and the validation.
- **Check any agent:** reads the official registries from your browser through the public RPC, decodes each feedback file, checks its hash, looks up the cited USDC transfer and computes `naive` and `receipts`. Nothing runs on a server. Scans are capped at 100,000 blocks per lookup.

`personal` and `validated` depend on who is asking, and `reviewers` on every agent a rater paid, so the page shows them from the CLI snapshot rather than computing them live.

## Trust scores

| Method | Counts | Weight per rater | Defeated by |
|---|---|---|---|
| `naive` | every feedback | one per review | free fake reviews |
| `receipts` | feedback with a verified payment, one review per payment | 1, one vote per rater | wash trading (partly) |
| `reviewers` | as `receipts` | `min(1, USD paid to agents of other owners / credibility_usd)` | sybils that buy from honest sellers |
| `personal` | as `receipts`, per viewer, decayed by age | own reviews 3; raters by agreement with the viewer on common agents (one trusted hop for others); strangers at half their `reviewers` weight | sellers that switch before the viewer notices (partly) |
| `validated` | `personal` plus validation responses | each response from a trusted validator 5, decayed | not modelled: a corrupt validator the viewer trusts |

All methods average each rater's reviews of an agent before weighting, so rating every round gives no more say than rating once, and all shrink toward a prior of 50 worth three votes. Agreement is `1 − 2 × mean gap / 100` on the agents both raters bought from, floored at 0, so a rater who agrees no better than a coin flip counts for nothing. Defaults: `credibility_usd = 0.003`, `prior_weight = 3`; the simulation uses a half-life of 8 rounds.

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
  validation.py   MemoryValidation and ChainValidation (ERC-8004 validation), request/response files
  validator.py    re-checks a sold World Bank answer against api.worldbank.org
  trust.py        naive / receipts / reviewers / personal / validated scoring
  indexer.py      SQLite index of feedback and validation events
  export.py       JSON snapshot for the web interface
  simulation.py   the market and the attacks
  demo.py         offline and live end-to-end flows over real x402
  cli.py          agent-economy simulate | demo | index | score | export-web | balances
contracts/        official ValidationRegistry source, bootstrap proxy, compiled build
scripts/          deploy_validation.py
tests/            offline tests; test_live.py reads Base Sepolia (-m live)
docs/             architecture notes
```

## Security

Everything on chain is written by strangers, so it is treated as hostile input:

- Feedback and validation files over 16 KB, non-object JSON, bad base64 and hash mismatches are rejected before use.
- A payment backs one review at most, must be a successful transaction, and must move this token from the rater to the agent's own wallet.
- The validator only contacts api.worldbank.org, without following redirects, and only after the request's arguments pass strict patterns.
- The web page never parses chain text as HTML, builds links only from validated hashes and addresses, caps scans, and is served with a strict Content-Security-Policy.
- Keys live only in a gitignored `.env`; the CLI prints addresses, never keys. GitHub secret scanning with push protection is on.

An adversarial review (2026-12-08) added 167 Python and 38 web tests, and fixed what they found:

| Finding | Severity | Fix |
|---|---|---|
| One paid review of value 1e38 (int128 allows it) set any receipt-based score | High | Each review's score is clamped to 0–100 before weighting (`naive` still mirrors `getSummary`) |
| One payment could back two reviews by citing its hash without `0x` or without trailing zeros, which web3 pads back | Medium | The proof's hash must be exactly `0x` + 64 hex characters, and that one spelling is what gets marked used |
| Live writes signed for whatever chain the RPC reported | Medium | `ChainRegistry` refuses to send unless the chain id is 84532 |
| The validator scored a correct row sold five times as 100%, and crashed on `10**400` | Medium | Each row counts once; non-finite and boolean values are mismatches |
| The browser verifier accepted feedback files the Python one rejects (missing fields, unpadded base64) and let anyone force unlimited receipt lookups | Medium | Same schema rules as Python, padding required, at most 200 lookups per check |
| The client check was a suffix match, so `x0x…` or another chain's prefix passed | Low | Exact match on `eip155:84532:<client>` |
| `..` in an indicator id reached another World Bank path | Low | The id must start with a letter or digit |

`bandit` and `pip-audit` report nothing beyond a seeded `random.Random` in the simulation; `npm audit` reports 0 vulnerabilities. Known gaps: rejected reviews stay rejected for the life of a scorer even if the RPC failed temporarily, and the request-hash namespace of the Validation Registry is global, so anyone can claim a hash first.

## Limitations

- The simulation is small and stylised: buyers detect a wrong answer 90% of the time, all sellers charge the same price, and gas is not counted. Read the numbers as a comparison of scoring rules, not as a forecast.
- `personal` needs experience: a buyer who has bought nothing yet still sees strangers by their `reviewers` credibility, which can be bought.
- Validation trusts the validator. The seller chooses which answers to submit, so validations prove good work but cannot expose bad work; a validator a buyer trusts could be bribed. Stake and slashing are not implemented.
- The indexer starts at this project's first agent (block 68,681,000); for older agents pass `start_block` to `Indexer`. The browser check scans at most the last 100,000 blocks.
- The live runs use one seller and one buyer, both owned by the author, and the buyer doubles as validator. They show that the mechanics work on chain, not that the scores mean anything at that scale.

## License

[MIT](LICENSE). The ERC-8004 ABIs in `src/agenteconomy/abis/` and `contracts/ValidationRegistryUpgradeable.sol` come from [erc-8004/erc-8004-contracts](https://github.com/erc-8004/erc-8004-contracts) (MIT).
