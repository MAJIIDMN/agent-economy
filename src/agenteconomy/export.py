"""The JSON snapshot behind the web interface: agents, every review's verdict, scores, simulation.

Strings that come from the chain (names, tags, notes) are written by whoever sent the transaction,
so they are truncated here and the web page renders them as text only.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime
from typing import Any

from agenttrust import chain
from agenttrust.receipts import ChainLookup, verify
from agenttrust.trust import METHODS, TrustScorer
from agenttrust.validation import decode_file

from agenteconomy import simulation

MAX_TEXT = 200


def _text(value: Any, limit: int = MAX_TEXT) -> str:
    return str(value)[:limit] if value is not None else ""


def _registration(uri: str) -> dict[str, str]:
    body = decode_file(uri) or {}
    return {"name": _text(body.get("name"), 80), "description": _text(body.get("description"))}


def snapshot(
    registry: Any,
    validation: Any,
    indexer: Any,
    agent_ids: list[int],
    viewer: str | None,
    validators: list[str],
    seeds: int,
) -> dict[str, Any]:
    lookup = ChainLookup(indexer.registry.w3)
    scores = {
        m: TrustScorer(registry, lookup, m, validation=validation, validators=validators).scores(
            agent_ids, viewer=viewer
        )
        for m in METHODS
    }
    agents = []
    for aid in agent_ids:
        wallet = registry.agent_wallet(aid)
        txs = indexer.transactions(aid)
        verdicts = verify(registry.feedback(aid), wallet, lookup)
        reviews = [
            {"client": v.feedback.client, "index": v.feedback.index, "score": v.feedback.score,
             "tag": _text(v.feedback.tag1, 40), "block": v.feedback.block,
             "tx": txs.get((v.feedback.client, v.feedback.index), ""), "counted": True,
             "reason": "paid", "paymentTx": v.payment.tx_hash, "usd": v.payment.usd}
            for v in verdicts.accepted
        ] + [
            {"client": f.client, "index": f.index, "score": f.score, "tag": _text(f.tag1, 40),
             "block": f.block, "tx": txs.get((f.client, f.index), ""), "counted": False,
             "reason": reason, "paymentTx": "", "usd": 0.0}
            for f, reason in verdicts.rejected
        ]  # fmt: skip
        checks = []
        for v in validation.validations(aid):
            request = decode_file(v.request_uri) or {}
            response = decode_file(v.response_uri, v.response_hash) or {}
            checks.append(
                {
                    "requestHash": "0x" + v.request_hash.hex(),
                    "validator": v.validator,
                    "trusted": v.validator in {x.lower() for x in validators},
                    "response": v.response,
                    "tag": _text(v.tag, 40),
                    "block": v.block,
                    "tool": _text(request.get("tool"), 60),
                    "paymentTx": _text(request.get("paymentTx"), 66),
                    "note": _text(response.get("note")),
                }
            )
        agents.append(
            {
                "id": aid,
                "owner": registry.owner_of(aid),
                "wallet": wallet,
                **_registration(registry.agent_uri(aid)),
                "reviews": sorted(reviews, key=lambda r: (r["block"], r["client"], r["index"])),
                "validations": checks,
                "scores": {m: round(scores[m][aid].value, 1) for m in METHODS},
            }
        )
    cfg = simulation.MarketConfig()
    rows = simulation.table(seeds, cfg)
    return {
        "generatedAt": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "chainId": chain.CHAIN_ID,
        "explorer": chain.EXPLORER,
        "registries": {
            "identity": chain.IDENTITY_REGISTRY,
            "reputation": chain.REPUTATION_REGISTRY,
            "validation": chain.VALIDATION_REGISTRY,
            "usdc": chain.USDC,
        },
        "syncedBlock": min((indexer.synced_block(a) or 0) for a in agent_ids),
        "viewer": viewer.lower() if viewer else None,
        "validators": [v.lower() for v in validators],
        "methods": list(METHODS),
        "agents": agents,
        "simulation": {
            "config": dataclasses.asdict(cfg),
            "seeds": seeds,
            "summary": simulation.markdown(rows, cfg, seeds).splitlines()[0],
            "rows": [dataclasses.asdict(r) for r in rows],
        },
    }
