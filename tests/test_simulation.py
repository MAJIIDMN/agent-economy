from agenttrust import feedback
from agenttrust.feedback import ProofOfPayment
from agenttrust.receipts import Ledger
from agenttrust.registry import MemoryRegistry

from agenteconomy.simulation import MarketConfig, markdown, run, table

A, B, ATTACKER = "0x" + "a1" * 20, "0x" + "a2" * 20, "0x" + "ee" * 20
BUYER, SYBIL = "0x" + "bb" * 20, "0x" + "cc" * 20
n = 0


def paid_rate(r, ledger, client, agent, value, pay=True, to=None):
    global n
    n += 1
    tx = f"0x{n:064x}"
    if pay:
        ledger.record(tx, client, to or r.agent_wallet(agent), 0.001)
    proof = ProofOfPayment(
        from_address=client, to_address=r.agent_wallet(agent), chain_id="84532", tx_hash=tx
    )
    uri, digest = feedback.encode(feedback.build(agent, client, value, payment=proof))
    r.give_feedback(client, agent, value, feedback_uri=uri, feedback_hash=digest)


def market():
    r, ledger = MemoryRegistry(), Ledger()
    honest, other_honest, cheat = r.register(A, "h"), r.register(B, "h2"), r.register(ATTACKER, "c")
    return r, ledger, honest, other_honest, cheat


def test_simulation_is_deterministic_and_shows_the_ladder():
    cfg = MarketConfig(buyers=8, sybils=12, rounds=15)
    assert run("naive", "fake", 1, cfg).final_scores == run("naive", "fake", 1, cfg).final_scores
    rows = {(r.attack, r.method): r for r in table(2, cfg)}
    assert rows["fake", "naive"].cheater_share > 0.5
    assert rows["fake", "receipts"].cheater_share < 0.2
    assert rows["wash", "naive"].cheater_share > 0.5
    assert rows["wash", "reviewers"].cheater_share < 0.2
    assert rows["bought", "reviewers"].attacker_cost_usd > 0
    assert "| bought | reviewers |" in markdown(list(rows.values()), cfg, 2)


def test_personal_beats_bought_credibility():
    cfg = MarketConfig(buyers=8, sybils=12, rounds=15)
    rows = {(r.attack, r.method): r for r in table(1, cfg)}
    assert rows["bought", "reviewers"].cheater_share > 0.5
    assert rows["bought", "personal"].cheater_share < 0.2
    assert rows["bought", "validated"].cheater_share < 0.2
