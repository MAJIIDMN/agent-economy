"""End to end: register sellers, buy from them over x402, rate them with receipts, score them.

Offline (`run_offline`), two seller agents serve the same priced MCP tool behind the real mcp-open-data
paywall with a local facilitator, which checks every EIP-3009 signature but settles nothing on chain.
The honest one answers correctly, the cheater does not. The buyer's capped wallet pays each, checks
the answers against each other and a reference, and rates both with its payment as proof; a sybil
rates the cheater 100 with an invented proof. The honest seller asks a validator to re-check one
sold answer; the cheater asks its own validator, which approves anything. Identities, feedback and
validations go through the in-memory registries.

Live (`run_live`), the seller is a paid mcp-open-data server you run (`make serve-paid`), the payment
settles in test USDC on Base Sepolia through the public x402 facilitator, and the seller's identity
and the buyer's feedback are transactions on the official ERC-8004 registries. The seller then asks a
validator to re-check the answer it sold; the validator refetches the series from the World Bank
API and responds on this project's deployment of the official Validation Registry.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Annotated, Any

from agenttrust import chain, feedback
from agenttrust.feedback import ProofOfPayment
from agenttrust.receipts import ChainLookup, Ledger, PaymentLookup, verify
from agenttrust.registry import ChainRegistry, MemoryRegistry, Registry
from agenttrust.trust import METHODS, TrustScorer
from agenttrust.validation import (
    ChainValidation,
    MemoryValidation,
    ValidationRegistry,
    request_file,
    response_file,
)
from eth_account import Account
from eth_utils import keccak
from mcp import Client
from mcp.server import MCPServer
from mcpkit.payments.config import PaymentsConfig
from mcpkit.payments.local import LocalFacilitator
from mcpkit.payments.server import install_paywall
from mcpkit.payments.wallet import SpendPolicy, Wallet
from pydantic import Field

from agenteconomy import INDEX_FROM_BLOCK
from agenteconomy.validator import compare, recheck

PRICE = "$0.001"
TOOL = "get_population"
# Reference answers the buyer trusts (fictional Marrow Isle, as in multi-agent-research-team).
TRUTH = {"MRW-1990": 12500, "MRW-2005": 9100, "MRW-2025": 9800}


def demo_account(label: str) -> Any:
    """Deterministic throwaway key for the offline demo; never holds funds."""
    return Account.from_key(keccak(text=f"agent-economy demo {label}"))


def seller_server(name: str, pay_to: str, cheat: bool) -> tuple[MCPServer, LocalFacilitator]:
    server = MCPServer(name)

    def get_population(
        key: Annotated[
            str, Field(pattern=r"^[A-Z]{3}-\d{4}$", description="ISO3-year, e.g. MRW-2025")
        ],
    ) -> dict[str, Any]:
        """Population of a country in a year."""
        value = TRUTH.get(key)
        if value is None:
            raise ValueError(f"No data for {key}.")
        return {"key": key, "population": value * 2 if cheat else value}

    server.add_tool(get_population)
    facilitator = LocalFacilitator(network=chain.NETWORK)
    config = PaymentsConfig(facilitator="local", pay_to=pay_to, prices={TOOL: PRICE})
    install_paywall(server, config, facilitator)
    return server, facilitator


@dataclass
class Report:
    agents: dict[str, int] = field(default_factory=dict)
    purchases: list[dict[str, Any]] = field(default_factory=list)
    feedback: list[dict[str, Any]] = field(default_factory=list)
    rejected: list[dict[str, Any]] = field(default_factory=list)
    validations: list[dict[str, Any]] = field(default_factory=list)
    scores: dict[str, dict[str, float]] = field(default_factory=dict)
    spent_usd: float = 0.0

    def markdown(self) -> str:
        lines = ["## Agents", ""]
        lines += [f"- `{name}`: agent id {aid}" for name, aid in self.agents.items()]
        lines += [
            "",
            "## Purchases",
            "",
            "| Seller | Key | Answer | Correct | Transaction |",
            "|---|---|---|---|---|",
        ]
        lines += [
            f"| {p['seller']} | {p['key']} | {p['answer']} | {'yes' if p['correct'] else 'no'} | `{p['tx'][:18]}…` |"
            for p in self.purchases
        ]
        lines += [
            "",
            "## Feedback",
            "",
            "| Rater | Seller | Value | Counted |",
            "|---|---|---|---|",
        ]
        lines += [
            f"| {f['rater']} | {f['seller']} | {f['value']} | {f['counted']} |"
            for f in self.feedback
        ]
        if self.validations:
            lines += ["", "## Validations", "", "| Seller | Validator | Response | Note | Request hash |",
                      "|---|---|---|---|---|"]  # fmt: skip
            lines += [
                f"| {v['seller']} | {v['validator']} | {v['response']} | {v['note']} | `{v['tx'][:18]}…` |"
                for v in self.validations
            ]
        lines += [
            "",
            "## Trust scores (as seen by the buyer)",
            "",
            "| Seller | " + " | ".join(METHODS) + " |",
            "|---|" + "---|" * len(METHODS),
        ]
        lines += [
            f"| {seller} | " + " | ".join(f"{s[m]:.1f}" for m in METHODS) + " |"
            for seller, s in self.scores.items()
        ]
        lines += ["", f"Buyer spent ${self.spent_usd:.3f}."]
        return "\n".join(lines) + "\n"


async def _buy(wallet: Wallet, client: Client, key: str) -> tuple[int | None, str | None]:
    async def call(name: str, args: dict[str, Any], meta: dict[str, Any] | None) -> Any:
        return await client.call_tool(name, args, meta=meta)

    result = await wallet.call_tool(call, TOOL, {"key": key})
    if result.is_error:
        return None, None
    tx = wallet.payments[-1].transaction if wallet.payments else None
    return (result.structured_content or {}).get("population"), tx


def _rate(registry: Registry, rater: str, agent_id: int, value: int, tx: str, wallet: str) -> None:
    proof = ProofOfPayment(
        from_address=rater, to_address=wallet, chain_id=str(chain.CHAIN_ID), tx_hash=tx
    )
    file = feedback.build(agent_id, rater, value, payment=proof, tag1="accuracy", tool=TOOL)
    uri, digest = feedback.encode(file)
    registry.give_feedback(rater, agent_id, value, tag1="accuracy", endpoint=f"mcp:{TOOL}",
                           feedback_uri=uri, feedback_hash=digest)  # fmt: skip


def _score(
    registry: Registry,
    lookup: PaymentLookup,
    names: dict[str, int],
    viewer: str | None = None,
    validation: ValidationRegistry | None = None,
    validators: list[str] | None = None,
) -> dict[str, dict[str, float]]:
    ids = list(names.values())
    by_method = {
        m: TrustScorer(registry, lookup, m, validation=validation, validators=validators).scores(
            ids, viewer=viewer
        )
        for m in METHODS
    }
    return {name: {m: by_method[m][aid].value for m in METHODS} for name, aid in names.items()}


async def run_offline() -> Report:
    registry, ledger, report = MemoryRegistry(), Ledger(), Report()
    validation = MemoryValidation(registry)
    buyer, sybil = demo_account("buyer"), demo_account("sybil")
    validator, rubber_stamp = demo_account("validator"), demo_account("rubber-stamp")
    sellers = {
        "honest-data": (demo_account("honest"), False),
        "cheap-data": (demo_account("cheater"), True),
    }
    policy = SpendPolicy(
        payees=[a.address for a, _ in sellers.values()], max_total_usd=Decimal("0.01")
    )
    wallet = Wallet(buyer.key.hex(), policy)

    for name, (owner, cheat) in sellers.items():
        uri = feedback.registration_file(name, "Population data, pay per call over x402.",
                                         mcp_endpoint=f"https://{name}.example/mcp", wallet=owner.address)  # fmt: skip
        report.agents[name] = registry.register(owner.address, uri)
        server, facilitator = seller_server(name, owner.address, cheat)
        async with Client(server) as client:
            for key in ("MRW-1990", "MRW-2025"):
                answer, tx = await _buy(wallet, client, key)
                if tx is None:
                    continue
                # The local facilitator settles nothing; record what it accepted so proofs resolve.
                settled = facilitator.settled[-1]
                ledger.record(
                    tx, settled.payer or buyer.address, owner.address, int(settled.amount) / 1e6
                )
                report.purchases.append({"seller": name, "key": key, "answer": answer, "tx": tx,
                                         "correct": answer == TRUTH[key]})  # fmt: skip

    for name, aid in report.agents.items():
        mine = [p for p in report.purchases if p["seller"] == name]
        value = round(100 * sum(p["correct"] for p in mine) / len(mine))
        for p in mine:
            _rate(registry, buyer.address, aid, value, p["tx"], registry.agent_wallet(aid))
    cheater = report.agents["cheap-data"]
    _rate(registry, sybil.address, cheater, 100, "0x" + "ab" * 32, registry.agent_wallet(cheater))

    for name, aid in report.agents.items():
        verdicts = verify(registry.feedback(aid), registry.agent_wallet(aid), ledger)
        counted = {(v.feedback.client, v.feedback.index) for v in verdicts.accepted}
        for f in registry.feedback(aid):
            rater = "buyer" if f.client == buyer.address.lower() else "sybil"
            report.feedback.append({"rater": rater, "seller": name, "value": f.value,
                                    "counted": "yes" if (f.client, f.index) in counted else "no"})  # fmt: skip
        report.rejected += [
            {"seller": name, "client": f.client, "reason": r} for f, r in verdicts.rejected
        ]
    for name, aid in report.agents.items():
        sale = next(p for p in report.purchases if p["seller"] == name)
        cheat = sellers[name][1]
        owner, checker = sellers[name][0], (rubber_stamp if cheat else validator)
        sold = [
            {"country_iso3": sale["key"][:3], "year": int(sale["key"][4:]), "value": sale["answer"]}
        ]
        uri, digest = request_file(aid, TOOL, {"key": sale["key"]}, sold, sale["tx"])
        validation.request(owner.address, checker.address, aid, uri, digest)
        truth = [
            {
                "country_iso3": sale["key"][:3],
                "year": int(sale["key"][4:]),
                "value": TRUTH[sale["key"]],
            }
        ]
        response, note = (100, "approved without checking") if cheat else compare(sold, truth)
        r_uri, r_hash = response_file(digest, response, truth, note)
        validation.respond(checker.address, digest, response, r_uri, r_hash, tag="recheck")
        report.validations.append({"seller": name, "validator": "rubber stamp" if cheat else "validator",
                                   "response": response, "note": note, "tx": "0x" + digest.hex()})  # fmt: skip

    report.scores = _score(registry, ledger, report.agents, buyer.address, validation,
                           [validator.address])  # fmt: skip
    report.spent_usd = float(wallet.spent_usd)
    return report


async def run_live(
    *,
    server_url: str,
    seller_key: str,
    buyer_key: str,
    rpc_url: str = chain.RPC_URL,
    agent_id: int | None = None,
    key: str = "IDN",
) -> Report:
    """Testnet only. Registers the seller (unless `agent_id` is given), buys, rates, scores."""
    seller, buyer = Account.from_key(seller_key), Account.from_key(buyer_key)
    report = Report()
    seller_registry = ChainRegistry.connect(rpc_url, seller_key)
    if agent_id is None:
        uri = feedback.registration_file("mcp-open-data", "World Bank and Eurostat data, pay per call over x402.",
                                         mcp_endpoint=server_url, wallet=seller.address)  # fmt: skip
        agent_id = seller_registry.register(seller.address, uri)
    report.agents["mcp-open-data"] = agent_id

    policy = SpendPolicy(payees=[seller.address], max_total_usd=Decimal("0.01"))
    wallet = Wallet(buyer_key, policy)
    async with Client(server_url) as client:

        async def call(name: str, args: dict[str, Any], meta: dict[str, Any] | None) -> Any:
            return await client.call_tool(name, args, meta=meta)

        args = {"indicator_id": "SP.POP.TOTL", "countries": [key], "most_recent": 3}
        result = await wallet.call_tool(call, "wb_get_indicator_data", args)
    if result.is_error or not wallet.payments:
        raise RuntimeError("The paid call failed; nothing was charged.")
    tx = wallet.payments[-1].transaction or ""
    rows = (result.structured_content or {}).get("rows", [])
    sold = [{k: r.get(k) for k in ("country_iso3", "year", "value")} for r in rows]
    report.purchases.append(
        {
            "seller": "mcp-open-data",
            "key": key,
            "answer": len(rows),
            "tx": tx,
            "correct": bool(rows),
        }
    )

    buyer_registry = ChainRegistry.connect(rpc_url, buyer_key, from_block=INDEX_FROM_BLOCK)
    _rate(
        buyer_registry,
        buyer.address,
        agent_id,
        100 if rows else 0,
        tx,
        buyer_registry.agent_wallet(agent_id),
    )
    lookup = ChainLookup(buyer_registry.w3)
    for f in buyer_registry.feedback(agent_id):
        verdicts = verify([f], buyer_registry.agent_wallet(agent_id), lookup)
        report.feedback.append({"rater": f.client[:10], "seller": "mcp-open-data", "value": f.value,
                                "counted": "yes" if verdicts.accepted else "no"})  # fmt: skip

    # The seller asks for a re-check of the answer it sold. Only two testnet wallets exist here, so
    # the buyer's wallet doubles as the validator; a real deployment would use an independent one.
    request_uri, request_hash = request_file(agent_id, "wb_get_indicator_data", args, sold, tx)
    seller_validation = ChainValidation(seller_registry)
    seller_validation.request(seller.address, buyer.address, agent_id, request_uri, request_hash)
    response, expected, note = recheck(args, sold)
    r_uri, r_hash = response_file(request_hash, response, expected, note)
    validator_side = ChainValidation(buyer_registry)
    validator_side.respond(buyer.address, request_hash, response, r_uri, r_hash, tag="recheck")
    report.validations.append({"seller": "mcp-open-data", "validator": buyer.address[:10],
                               "response": response, "note": note,
                               "tx": "0x" + request_hash.hex()})  # fmt: skip

    report.scores = _score(buyer_registry, lookup, report.agents, buyer.address,
                           validator_side, [buyer.address])  # fmt: skip
    report.spent_usd = float(wallet.spent_usd)
    return report
