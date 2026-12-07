"""`agent-economy simulate | demo | score | balances`."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import anyio
import typer
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from agenteconomy import chain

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


@app.command()
def score(
    agent_id: list[int] = typer.Argument(..., help="ERC-8004 agent ids on Base Sepolia"),
) -> None:
    """Trust scores of registered agents, recomputed from on-chain feedback and USDC transfers."""
    from agenteconomy.receipts import ChainLookup
    from agenteconomy.registry import ChainRegistry
    from agenteconomy.trust import METHODS, TrustScorer

    registry = ChainRegistry.connect(Settings().rpc_url)
    lookup = ChainLookup(registry.w3)
    scores = {m: TrustScorer(registry, lookup, m).scores(agent_id) for m in METHODS}
    typer.echo("| Agent | " + " | ".join(METHODS) + " | Feedback |")
    typer.echo("|---|" + "---|" * (len(METHODS) + 1))
    for aid in agent_id:
        values = " | ".join(f"{scores[m][aid].value:.1f}" for m in METHODS)
        typer.echo(f"| {aid} | {values} | {len(registry.feedback(aid))} |")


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
