"""`agent-economy simulate | demo | index | score | export-web | balances`."""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import Any

import anyio
import typer
from agenttrust import chain
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from agenteconomy import INDEX_FROM_BLOCK

app = typer.Typer(no_args_is_help=True, add_completion=False, help=__doc__)

# x402 logs every signature at INFO; keep the output to results.
logging.getLogger("x402").setLevel(logging.WARNING)


class Settings(BaseSettings):
    """Testnet keys and RPC, from the environment or `.env`. Never mainnet keys."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    seller_key: SecretStr | None = None
    buyer_key: SecretStr | None = None
    rpc_url: str = chain.RPC_URL
    mcp_url: str = "http://127.0.0.1:8000/mcp"


def _write(text: str, out: Path | None) -> None:
    sys.stdout.write(text)
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text)
        typer.echo(f"\nwritten: {out}", err=True)


@app.command()
def simulate(
    seeds: int = typer.Option(3, min=1),
    rounds: int = typer.Option(30, min=1),
    buyers: int = typer.Option(12, min=1),
    sybils: int = typer.Option(20, min=0),
    price: float = typer.Option(0.001, min=0.000001, help="USD per answer"),
    out: Path | None = typer.Option(None, "--out", "-o", help="Also write the Markdown table here"),
) -> None:
    """Honest buyers vs a sybil attacker, under each trust scoring method (offline)."""
    from agenteconomy.simulation import MarketConfig, markdown, table

    cfg = MarketConfig(buyers=buyers, sybils=sybils, rounds=rounds, price_usd=price)
    _write(markdown(table(seeds, cfg), cfg, seeds), out)


@app.command()
def demo(
    live: bool = typer.Option(
        False, help="Base Sepolia: real USDC payment and ERC-8004 transactions"
    ),
    agent_id: int | None = typer.Option(None, help="Live: reuse a registered seller agent"),
    out: Path | None = typer.Option(None, "--out", "-o"),
) -> None:
    """Register sellers, buy over x402, rate with receipts, score. Offline unless --live."""
    from agenteconomy import demo as d

    if not live:
        _write(anyio.run(d.run_offline).markdown(), out)
        return
    s = Settings()
    if not (s.seller_key and s.buyer_key):
        raise typer.BadParameter("Set SELLER_KEY and BUYER_KEY (testnet keys) in .env for --live.")

    async def go() -> d.Report:
        return await d.run_live(
            server_url=s.mcp_url,
            seller_key=s.seller_key.get_secret_value(),
            buyer_key=s.buyer_key.get_secret_value(),
            rpc_url=s.rpc_url,
            agent_id=agent_id,
        )

    _write(anyio.run(go).markdown(), out)


def _indexed(rpc_url: str, agent_ids: list[int], db: Path) -> tuple[Any, Any, Any]:
    """Sync the local index for these agents; return (registry, validation, indexer) over it."""
    from agenttrust.indexer import IndexedRegistry, IndexedValidation, Indexer
    from agenttrust.registry import ChainRegistry
    from agenttrust.validation import ChainValidation

    chain_registry = ChainRegistry.connect(rpc_url)
    indexer = Indexer(
        chain_registry, db, ChainValidation(chain_registry), start_block=INDEX_FROM_BLOCK
    )
    added = indexer.sync(agent_ids)
    typer.echo(f"indexed {sum(added.values())} new events", err=True)
    return IndexedRegistry(indexer), IndexedValidation(indexer), indexer


@app.command()
def index(
    agent_id: list[int] = typer.Argument(..., help="ERC-8004 agent ids on Base Sepolia"),
    db: Path = typer.Option(Path("runs/index.sqlite"), help="SQLite file for the index"),
) -> None:
    """Index feedback and validation events of these agents into a local SQLite file."""
    _indexed(Settings().rpc_url, agent_id, db)


@app.command()
def score(
    agent_id: list[int] = typer.Argument(..., help="ERC-8004 agent ids on Base Sepolia"),
    viewer: str | None = typer.Option(None, help="Score as this buyer (personal, validated)"),
    validator: list[str] = typer.Option([], help="Validator addresses to trust (repeatable)"),
    db: Path = typer.Option(Path("runs/index.sqlite"), help="SQLite file for the index"),
) -> None:
    """Trust scores of registered agents, recomputed from on-chain feedback and USDC transfers."""
    from agenttrust.receipts import ChainLookup
    from agenttrust.trust import METHODS, TrustScorer

    registry, validation, indexer = _indexed(Settings().rpc_url, agent_id, db)
    lookup = ChainLookup(indexer.registry.w3)
    scores = {
        m: TrustScorer(registry, lookup, m, validation=validation, validators=validator).scores(
            agent_id, viewer=viewer
        )
        for m in METHODS
    }
    typer.echo("| Agent | " + " | ".join(METHODS) + " | Feedback | Validations |")
    typer.echo("|---|" + "---|" * (len(METHODS) + 2))
    for aid in agent_id:
        values = " | ".join(f"{scores[m][aid].value:.1f}" for m in METHODS)
        typer.echo(
            f"| {aid} | {values} | {len(registry.feedback(aid))} | "
            f"{len(validation.validations(aid))} |"
        )


@app.command("export-web")
def export_web(
    agent_id: list[int] = typer.Argument(..., help="Agents to include in the snapshot"),
    viewer: str | None = typer.Option(None, help="Buyer whose view the snapshot shows"),
    validator: list[str] = typer.Option([], help="Validator addresses to trust (repeatable)"),
    seeds: int = typer.Option(3, min=1),
    db: Path = typer.Option(Path("runs/index.sqlite")),
    out: Path = typer.Option(
        Path("runs/snapshot.json"),
        "--out",
        "-o",
        help="Use web3-web-agent/public/data/snapshot.json",
    ),
) -> None:
    """Write the JSON snapshot the web interface reads: agents, verdicts, scores, simulation."""
    from agenteconomy.export import snapshot

    registry, validation, indexer = _indexed(Settings().rpc_url, agent_id, db)
    data = snapshot(registry, validation, indexer, agent_id, viewer, validator, seeds)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, indent=1) + "\n")
    typer.echo(f"written: {out}", err=True)


@app.command()
def balances() -> None:
    """Testnet ETH and USDC of the seller and buyer wallets in .env (addresses only, never keys)."""
    from eth_account import Account
    from web3 import Web3

    s = Settings()
    w3 = Web3(Web3.HTTPProvider(s.rpc_url))
    usdc = w3.eth.contract(
        chain.USDC,
        abi=[{"name": "balanceOf", "type": "function", "stateMutability": "view",
              "inputs": [{"name": "a", "type": "address"}], "outputs": [{"type": "uint256"}]}],
    )  # fmt: skip
    for label, key in (("seller", s.seller_key), ("buyer", s.buyer_key)):
        if key is None:
            typer.echo(f"{label}: not set")
            continue
        address = Account.from_key(key.get_secret_value()).address
        eth = w3.eth.get_balance(address) / 1e18
        dollars = usdc.functions.balanceOf(address).call() / 10**chain.USDC_DECIMALS
        typer.echo(f"{label}: {address}  ETH {eth:.6f}  USDC {dollars:.6f}")


if __name__ == "__main__":
    app()
