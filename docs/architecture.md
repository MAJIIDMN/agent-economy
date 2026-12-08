# Architecture

The registries, receipt checks, scoring, validation clients and indexer described here live in [agent-trust-kit](https://github.com/MAJIIDMN/agent-trust-kit) (`agenttrust`); this repo adds the simulation, the World Bank validator, the demos and the export.

## Flow of one purchase

1. The buyer's `Wallet` (from [mcpkit](https://github.com/MAJIIDMN/mcpkit)'s `mcpkit.payments.wallet`) calls a priced MCP tool without payment. The seller's paywall answers with an `isError` result carrying x402 `PaymentRequired` (scheme `exact`, network `eip155:84532`, USDC, `payTo` = the seller's `agentWallet`).
2. The wallet checks the offer against its `SpendPolicy`: network, asset, allow-listed payee, per-call cap, total cap and daily cap. It reserves the amount and signs an EIP-3009 `TransferWithAuthorization`, then retries with the payload in `_meta["x402/payment"]`.
3. The paywall verifies the payment, runs the tool and settles through the facilitator. The settlement transaction comes back in `_meta["x402/payment-response"]`. A failing tool is never settled.
4. The buyer rates the seller with `giveFeedback`. `feedbackURI` is a `data:` URI of a feedback file whose `proofOfPayment.txHash` is that settlement, and `feedbackHash` is the keccak-256 of the file bytes.

## Verifying a review

`ReceiptChecker.check(feedback, agentWallet)` decodes the file and checks it against the hash and against the on-chain agent and client. It then asks a `PaymentLookup` what the cited transaction moved:

- `Ledger`: settlements recorded locally. The simulation and the offline demo use it, because the local facilitator settles nothing.
- `ChainLookup`: the USDC `Transfer(from, to, value)` logs in the transaction receipt on Base Sepolia.

A payment backs at most one review. Verdicts are cached per `(agentId, client, index)`, so rescoring every round of a simulation stays linear in new feedback.

## Scoring

`TrustScorer.scores(agent_ids, viewer=None, now=None)` computes all agents at once, because `reviewers` needs each rater's verified spend at agents of *other owners*. That information is visible only across agents. Owners come from the Identity Registry. An attacker who owns several sellers earns no credibility by paying any of them.

The scorer keeps one shared state per set of feedback (verified reviews, each rater's decayed mean per agent, credibility, and pairwise rater agreement) and rebuilds it only when the feedback count or revocations change. `personal` and `validated` then score per viewer from that state in O(raters²): direct trust is the viewer's agreement with each rater on common agents, one-hop trust is the best `trust(viewer, t) × agreement(t, r) × hop_discount` over directly trusted raters, and everyone else is a stranger weighted by half their `reviewers` credibility. Decay is `0.5 ** (age / half_life)` with age in blocks (rounds offline).

## Validation

1. The seller (owner of the agent) builds a request file with the tool, its arguments, the rows sold and the payment transaction, and calls `validationRequest(validator, agentId, requestURI, keccak(file))`.
2. The validator decodes the file, checks the arguments against strict patterns (indicator id, ISO3 codes, 1–50 years), refetches the series from api.worldbank.org without following redirects, and compares rows exactly.
3. It calls `validationResponse(requestHash, share of matching rows, responseURI, keccak(response file), "recheck")`.

`validated` counts only responses from validators the viewer lists. The official contract lets a validator answer again (latest wins) and lets the owner pick the validator, so a seller can always get approval from a validator it controls; that approval is worthless to viewers who do not trust that validator.

The ERC-8004 team has not deployed the Validation Registry on public networks. agent-trust-kit's `scripts/deploy_validation.py` deploys the unchanged official contract behind an ERC1967 proxy: a bootstrap UUPS implementation sets the deployer as owner, then `upgradeToAndCall` installs `ValidationRegistryUpgradeable` and runs its `initialize(identityRegistry)`.

## Indexing and the web snapshot

`Indexer.sync(agent_ids)` scans `NewFeedback`, `FeedbackRevoked`, `ValidationRequest` and `ValidationResponse` for each agent from its last synced block to `head − confirmations`, in windows that halve when the RPC refuses, and stores rows in SQLite. `IndexedRegistry` and `IndexedValidation` serve reads from it. `export-web` turns the index into the `public/data/snapshot.json` of [web3-web-agent](https://github.com/MAJIIDMN/web3-web-agent); chain strings are truncated there and rendered as text only by the page.

## Registries

`MemoryRegistry` and `ChainRegistry` have the same methods (`register`, `owner_of`, `agent_wallet`, `agent_uri`, `give_feedback`, `clients`, `feedback`, `summary`). Scorers and the demo take either one. On chain, the sender of a transaction is the owner or client, so `ChainRegistry` refuses calls whose `owner`/`client` argument is not its own account. It does not let the contract revert them.
