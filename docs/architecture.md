# Architecture

## Flow of one purchase

1. The buyer's `Wallet` (from mcp-open-data's `mcpkit.payments.wallet`) calls a priced MCP tool without payment. The seller's paywall answers with an `isError` result carrying x402 `PaymentRequired` (scheme `exact`, network `eip155:84532`, USDC, `payTo` = the seller's `agentWallet`).
2. The wallet checks the offer against its `SpendPolicy`: network, asset, allow-listed payee, per-call cap, total cap and daily cap. It reserves the amount and signs an EIP-3009 `TransferWithAuthorization`, then retries with the payload in `_meta["x402/payment"]`.
3. The paywall verifies the payment, runs the tool and settles through the facilitator. The settlement transaction comes back in `_meta["x402/payment-response"]`. A failing tool is never settled.
4. The buyer rates the seller with `giveFeedback`. `feedbackURI` is a `data:` URI of a feedback file whose `proofOfPayment.txHash` is that settlement, and `feedbackHash` is the keccak-256 of the file bytes.

## Verifying a review

`ReceiptChecker.check(feedback, agentWallet)` decodes the file and checks it against the hash and against the on-chain agent and client. It then asks a `PaymentLookup` what the cited transaction moved:

- `Ledger`: settlements recorded locally. The simulation and the offline demo use it, because the local facilitator settles nothing.
- `ChainLookup`: the USDC `Transfer(from, to, value)` logs in the transaction receipt on Base Sepolia.

A payment backs at most one review. Verdicts are cached per `(agentId, client, index)`, so rescoring every round of a simulation stays linear in new feedback.

## Scoring

`TrustScorer.scores(agent_ids)` computes all agents at once, because `reviewers` needs each rater's verified spend at agents of *other owners*. That information is visible only across agents. Owners come from the Identity Registry. An attacker who owns several sellers earns no credibility by paying any of them.

## Registries

`MemoryRegistry` and `ChainRegistry` have the same methods (`register`, `owner_of`, `agent_wallet`, `agent_uri`, `give_feedback`, `clients`, `feedback`, `summary`). Scorers and the demo take either one. On chain, the sender of a transaction is the owner or client, so `ChainRegistry` refuses calls whose `owner`/`client` argument is not its own account. It does not let the contract revert them.
