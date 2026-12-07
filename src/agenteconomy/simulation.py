"""A small data market: honest buyers pick sellers by trust score while an attacker games the ratings.

Every round each honest buyer buys one answer for `price_usd`, from the best-scored seller (or a
random one with probability `explore`). Honest sellers answer correctly with probability
`honest_accuracy`, the attacker's cheating sellers with `cheat_accuracy`. A buyer catches a wrong
answer with probability `detect` and rates 0, else 100, attaching its payment as proof. Feedback goes
through `MemoryRegistry` with the contract's rules, so self-feedback is impossible.

The attacker owns the cheating sellers and runs `sybils` fresh wallets. Every round each sybil rates
each cheater 100 and one honest seller 0. The attacks differ in what backs those reviews:
- `none`: no attack, the baseline.
- `fake`: nothing; the proofs cite invented transactions. Free.
- `wash`: the praise is backed by real payments to the attacker's own sellers, so the money comes
  back; the smears are still unpaid. Free apart from gas.
- `bought`: `wash`, and each sybil also buys once from every honest seller, which backs its smears
  and earns it credibility. This money goes to the victims; it is the attack's real cost.
- `bait`: no sybils. The cheating sellers answer honestly for the first half of the rounds, collect
  good reviews (and trusted validations), then cheat on the reputation they built.

Each round, every seller that answers honestly asks a trusted validator to re-check one of its
answers with probability `validate`; the validator answers 100 or 0 through `MemoryValidation`.
A cheating seller would not submit wrong answers to a validator buyers trust, so it gets its own
validator to answer 100, which only counts with viewers who trust that validator (none do).
`personal` and `validated` score per buyer, with reviews halving in weight every `half_life` rounds.

The table reports, per scoring method and attack, the share of honest purchases that went to
cheaters, the share of honest purchases that returned wrong data, and what the attack cost the
attacker in money paid to others (gas aside). Means over `seeds`.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from statistics import mean
from typing import Literal

from eth_account import Account

from agenteconomy import feedback
from agenteconomy.feedback import ProofOfPayment
from agenteconomy.receipts import Ledger
from agenteconomy.registry import MemoryRegistry
from agenteconomy.trust import METHODS, PER_VIEWER, Method, TrustScorer
from agenteconomy.validation import MemoryValidation, request_file

Attack = Literal["none", "fake", "wash", "bought", "bait"]
ATTACKS: tuple[Attack, ...] = ("none", "fake", "wash", "bought", "bait")


@dataclass(frozen=True)
class MarketConfig:
    honest_sellers: int = 3
    cheating_sellers: int = 2
    buyers: int = 12
    sybils: int = 20
    rounds: int = 30
    price_usd: float = 0.001
    honest_accuracy: float = 0.95
    cheat_accuracy: float = 0.2
    detect: float = 0.9
    explore: float = 0.1
    validate: float = 0.2
    half_life: float = 8.0


@dataclass
class Outcome:
    method: Method
    attack: Attack
    seed: int
    purchases: int = 0
    from_cheaters: int = 0
    wrong: int = 0
    attacker_paid_to_others: float = 0.0
    final_scores: dict[str, float] = field(default_factory=dict)

    @property
    def cheater_share(self) -> float:
        return self.from_cheaters / self.purchases if self.purchases else 0.0

    @property
    def wrong_share(self) -> float:
        return self.wrong / self.purchases if self.purchases else 0.0


def _address(rng: random.Random) -> str:
    return Account.from_key(rng.randbytes(32)).address.lower()


def run(method: Method, attack: Attack, seed: int = 0, cfg: MarketConfig | None = None) -> Outcome:
    cfg = cfg or MarketConfig()
    rng = random.Random(seed)
    registry, ledger = MemoryRegistry(), Ledger()
    validation = MemoryValidation(registry)
    honest_owners = [_address(rng) for _ in range(cfg.honest_sellers)]
    attacker = _address(rng)
    sellers = [registry.register(o, f"honest-{i}") for i, o in enumerate(honest_owners)]
    cheaters = [registry.register(attacker, f"cheater-{i}") for i in range(cfg.cheating_sellers)]
    sellers += cheaters
    buyers = [_address(rng) for _ in range(cfg.buyers)]
    sybils = [_address(rng) for _ in range(cfg.sybils)] if attack not in ("none", "bait") else []
    trusted_validator, attacker_validator = _address(rng), _address(rng)
    scorer = TrustScorer(
        registry, ledger, method, half_life=cfg.half_life if method in PER_VIEWER else None,
        validation=validation, validators=[trusted_validator],
    )  # fmt: skip
    out = Outcome(method, attack, seed)
    tx_counter = 0
    bought: set[tuple[str, int]] = set()

    def pay(payer: str, agent: int) -> str:
        nonlocal tx_counter
        tx_counter += 1
        tx = f"0x{seed:08x}{tx_counter:056x}"
        return ledger.record(tx, payer, registry.agent_wallet(agent), cfg.price_usd)

    def rate(client: str, agent: int, value: int, tx: str | None) -> None:
        proof = ProofOfPayment(
            from_address=client, to_address=registry.agent_wallet(agent), chain_id="84532",
            tx_hash=tx or "0x" + rng.randbytes(32).hex(),
        )  # fmt: skip
        file = feedback.build(agent, client, value, payment=proof, tag1="accuracy", tool="answer")
        uri, digest = feedback.encode(file)
        registry.give_feedback(
            client, agent, value, tag1="accuracy", feedback_uri=uri, feedback_hash=digest
        )

    def validate(agent: int, honest_now: bool) -> None:
        owner = registry.owner_of(agent)
        validator = trusted_validator if honest_now else attacker_validator
        correct = rng.random() < (cfg.honest_accuracy if honest_now else cfg.cheat_accuracy)
        uri, digest = request_file(agent, "answer", {"round": rnd}, "sold answer", None)
        digest = rng.randbytes(32)  # distinct per request; the file content is illustrative
        validation.request(owner, validator, agent, uri, digest)
        response = (100 if correct else 0) if honest_now else 100
        validation.respond(validator, digest, response, tag="recheck")

    for rnd in range(cfg.rounds):
        registry.clock = validation.clock = rnd
        cheating = attack != "bait" or rnd >= cfg.rounds // 2
        shared = None if method in PER_VIEWER else scorer.scores(sellers)
        for agent in sellers:
            if rng.random() < cfg.validate:
                validate(agent, agent not in cheaters or not cheating)
        for buyer in buyers:
            scores = shared or scorer.scores(sellers, viewer=buyer)
            if rng.random() < cfg.explore:
                agent = rng.choice(sellers)
            else:
                best = max(s.value for s in scores.values())
                agent = rng.choice([a for a, s in scores.items() if s.value == best])
            tx = pay(buyer, agent)
            dishonest = agent in cheaters and cheating
            accuracy = cfg.cheat_accuracy if dishonest else cfg.honest_accuracy
            correct = rng.random() < accuracy
            caught = not correct and rng.random() < cfg.detect
            rate(buyer, agent, 0 if caught else 100, tx)
            out.purchases += 1
            out.from_cheaters += agent in cheaters
            out.wrong += not correct
        for sybil in sybils:
            for agent in cheaters:
                rate(sybil, agent, 100, None if attack == "fake" else pay(sybil, agent))
            victim = rng.randrange(cfg.honest_sellers)
            tx = None
            if attack == "bought" and (sybil, victim) not in bought:
                bought.add((sybil, victim))
                tx = pay(sybil, victim)
                out.attacker_paid_to_others += cfg.price_usd
            rate(sybil, victim, 0, tx)

    final = scorer.scores(sellers, viewer=buyers[0] if method in PER_VIEWER else None)
    out.final_scores = {registry.agent_uri(a): round(s.value, 1) for a, s in final.items()}
    return out


@dataclass
class Row:
    method: Method
    attack: Attack
    cheater_share: float
    wrong_share: float
    attacker_cost_usd: float


def table(seeds: int = 3, cfg: MarketConfig | None = None) -> list[Row]:
    rows = []
    for attack in ATTACKS:
        for method in METHODS:
            runs = [run(method, attack, seed, cfg) for seed in range(seeds)]
            rows.append(
                Row(
                    method,
                    attack,
                    mean(r.cheater_share for r in runs),
                    mean(r.wrong_share for r in runs),
                    mean(r.attacker_paid_to_others for r in runs),
                )
            )
    return rows


def markdown(rows: list[Row], cfg: MarketConfig, seeds: int) -> str:
    lines = [
        f"{cfg.buyers} honest buyers, {cfg.honest_sellers} honest and {cfg.cheating_sellers} cheating "
        f"sellers, {cfg.sybils} sybils, {cfg.rounds} rounds, ${cfg.price_usd} per answer, "
        f"{cfg.validate:.0%} chance per round that an honest seller gets an answer re-checked, "
        f"review half-life {cfg.half_life:g} rounds for personal and validated, mean of {seeds} seeds.",
        "",
        "| Attack | Scoring | Purchases from cheaters | Wrong answers bought | Attack cost paid to others (USD) |",
        "|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| {r.attack} | {r.method} | {r.cheater_share:.0%} | {r.wrong_share:.0%} | "
            f"{r.attacker_cost_usd:.3f} |"
        )
    return "\n".join(lines) + "\n"
