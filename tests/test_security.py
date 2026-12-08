"""Adversarial tests: everything on chain (feedback files, tags, URIs, validation files) is hostile."""

import base64
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from agenttrust import chain, feedback
from agenttrust.feedback import DATA_URI, ProofOfPayment
from agenttrust.receipts import TRANSFER_TOPIC, Ledger
from agenttrust.registry import MemoryRegistry, RegistryError
from agenttrust.trust import TrustScorer
from agenttrust.validation import (
    MemoryValidation,
    decode_file,
    request_file,
    response_file,
)
from eth_account import Account
from eth_utils import keccak
from typer.testing import CliRunner

from agenteconomy import export, validator
from agenteconomy.cli import Settings, app
from agenteconomy.validator import BadRequest, compare, fetch_expected, parse_arguments, recheck

SELLER, BUYER, SYBIL = "0x" + "aa" * 20, "0x" + "bb" * 20, "0x" + "cc" * 20
OTHER, VALIDATOR = "0x" + "dd" * 20, "0x" + "f1" * 20
TX = "0x" + "12" * 32
ROOT = Path(__file__).parents[1]
SCORED = ("receipts", "reviewers", "personal", "validated")


# --- helpers ---


def rate(registry, client, agent, value, tx, *, decimals=0, file=None, digest=None):
    """Give feedback whose file cites `tx` as its proof of payment."""
    proof = ProofOfPayment(
        from_address=client, to_address=registry.agent_wallet(agent), chain_id="84532", tx_hash=tx
    )
    f = file or feedback.build(agent, client, value, payment=proof, tag1="accuracy")
    uri, h = feedback.encode(f)
    return registry.give_feedback(
        client, agent, value, decimals, tag1="accuracy", feedback_uri=uri,
        feedback_hash=digest or h,
    )  # fmt: skip


def topic(address):
    return "0x" + "0" * 24 + address.lower()[2:]


def transfer(frm, to, units, token=chain.USDC):
    return SimpleNamespace(
        address=token, topics=[TRANSFER_TOPIC, topic(frm), topic(to)], data=f"0x{units:064x}"
    )


class FakeEth:
    """Answers like web3: hashes with or without `0x`, short ones right-padded, others refused."""

    def __init__(self, receipts=None, error=None):
        self.receipts = receipts or {}
        self.error = error
        self.asked = []

    def get_transaction_receipt(self, tx):
        self.asked.append(tx)
        if self.error:
            raise self.error
        body = tx.lower().removeprefix("0x")
        int(body, 16)  # web3 refuses non-hex strings
        key = "0x" + body.ljust(64, "0")
        if key not in self.receipts:
            raise LookupError("TransactionNotFound")
        return self.receipts[key]


# --- receipts: who paid whom, once ---


# --- feedback file decoding ---


def uri_of(raw: bytes) -> str:
    return DATA_URI + base64.b64encode(raw).decode()


# --- trust scoring ---


def scored_market(value, decimals=0):
    """Agent 0 has one paid review with this value; agent 1 (other owner) one honest review."""
    r, ledger = MemoryRegistry(), Ledger()
    r.register(SELLER, "a")
    r.register(OTHER, "b")
    for n, (agent, v, d) in enumerate([(0, value, decimals), (1, 100, 0)]):
        tx = f"0x{n + 1:064x}"
        ledger.record(tx, BUYER, r.agent_wallet(agent), 0.01)
        rate(r, BUYER, agent, v, tx, decimals=d)
    return r, ledger


def test_validations_count_only_from_trusted_validators_case_insensitively():
    """Validator spoofing: the owner's own validator approving everything adds nothing."""
    r, ledger = scored_market(100)
    v = MemoryValidation(r)
    for n, who in enumerate([OTHER.replace("dd", "ee"), VALIDATOR]):
        h = bytes([n + 1]) * 32
        v.request(SELLER, who, 0, "data:", h)
        v.respond(who, h, 100 if n == 0 else 0)
    trusted = [VALIDATOR.upper().replace("0X", "0x")]
    s = TrustScorer(r, ledger, "validated", validation=v, validators=trusted)
    base = TrustScorer(r, ledger, "personal").scores([0, 1], viewer=BUYER)[0]
    assert s.scores([0, 1], viewer=BUYER)[0].value < base.value  # only the trusted 0 counted


# --- validation registry rules (vs ValidationRegistryUpgradeable.sol) ---


def validation_market():
    r = MemoryRegistry()
    r.register(SELLER, "a")
    return r, MemoryValidation(r)


@pytest.mark.parametrize("zero", ["0x" + "00" * 20, "0X" + "00" * 20])
def test_zero_validator_is_refused_in_any_case(zero):
    """`bad validator`, also for an uppercase 0X prefix."""
    _, v = validation_market()
    with pytest.raises(RegistryError, match="bad validator"):
        v.request(SELLER, zero, 0, "", b"\x01" * 32)


@pytest.mark.parametrize(
    ("sender", "response", "message"),
    [(SYBIL, 50, "not validator"), (SELLER, 50, "not validator"), (VALIDATOR, 101, "resp>100"),
     (VALIDATOR, -1, "resp>100"), (VALIDATOR, 10**9, "resp>100")],
)  # fmt: skip
def test_respond_rules(sender, response, message):
    """Only the named validator responds, and only 0-100."""
    _, v = validation_market()
    v.request(SELLER, VALIDATOR, 0, "", b"\x01" * 32)
    with pytest.raises(RegistryError, match=message):
        v.respond(sender, b"\x01" * 32, response)


def test_deeply_nested_validation_file_does_not_crash_decode_or_export():
    """Nesting bomb inside the size limit: decoded or refused, and still printable as text."""
    raw = b'{"tool":' + b'{"a":' * 3000 + b"1" + b"}" * 3001
    body = decode_file(uri_of(raw))
    assert body is None or len(export._text(body.get("tool"), 60)) <= 60


# --- validator: only api.worldbank.org, strict arguments ---


GOOD_ARGS = {"indicator_id": "SP.POP.TOTL", "countries": ["IDN", "BRA"], "most_recent": 3}


@pytest.mark.parametrize(
    "change",
    [
        {"indicator_id": ".."},
        {"indicator_id": "."},
        {"indicator_id": ".hidden"},
        {"indicator_id": "_x"},
        {"indicator_id": "SP.POP.TOTL/../x"},
        {"indicator_id": "SP.POP.TOTL?format=xml"},
        {"indicator_id": "SP.POP.TOTL#frag"},
        {"indicator_id": "SP%2FPOP"},
        {"indicator_id": "SP POP"},
        {"indicator_id": "SP.POP.TOTL\r\nHost: evil"},
        {"indicator_id": "\uff33\uff30.POP"},
        {"indicator_id": "A" * 65},
        {"indicator_id": ""},
        {"indicator_id": None},
        {"indicator_id": ["SP.POP.TOTL"]},
        {"countries": ["IDN\n"]},
        {"countries": ["ID"]},
        {"countries": ["IDNN"]},
        {"countries": ["\uff29\uff24\uff2e"]},
        {"countries": "IDN"},
        {"countries": [None]},
        {"countries": [["IDN"]]},
        {"countries": {"IDN": 1}},
        {"most_recent": 0},
        {"most_recent": -1},
        {"most_recent": 5.0},
        {"most_recent": "5"},
        {"most_recent": None},
        {"most_recent": False},
    ],
)
def test_validator_refuses_injection_attempts(change):
    """Path traversal, query/fragment/CRLF injection, unicode lookalikes, wrong types."""
    with pytest.raises(BadRequest):
        parse_arguments({**GOOD_ARGS, **change})


def test_validator_accepts_real_arguments():
    """The happy path still parses."""
    assert parse_arguments(GOOD_ARGS) == ("SP.POP.TOTL", ["IDN", "BRA"], 3)
    assert parse_arguments({**GOOD_ARGS, "indicator_id": "NY.GDP.MKTP.CD"})[0] == "NY.GDP.MKTP.CD"


def own_client(monkeypatch, handler):
    """Make the validator's own httpx.Client use a mock transport, keeping its settings."""
    real, made = httpx.Client, []

    def factory(**kw):
        made.append(kw)
        return real(transport=httpx.MockTransport(handler), **kw)

    monkeypatch.setattr(validator.httpx, "Client", factory)
    return made


def test_validator_does_not_follow_redirects(monkeypatch):
    """Open redirect: api.worldbank.org answering 302 to another host is an error, not a fetch."""
    seen = []

    def handler(request):
        seen.append(request.url.host)
        return httpx.Response(302, headers={"Location": "https://evil.example/steal"})

    made = own_client(monkeypatch, handler)
    with pytest.raises(httpx.HTTPStatusError):
        fetch_expected(GOOD_ARGS)
    assert seen == ["api.worldbank.org"] and made[0]["follow_redirects"] is False


def test_validator_builds_a_fixed_url(monkeypatch):
    """Only the documented path and parameters are sent."""
    seen = []

    def handler(request):
        seen.append(request.url)
        return httpx.Response(200, json=[{}, []])

    own_client(monkeypatch, handler)
    assert fetch_expected(GOOD_ARGS) == []
    (url,) = seen
    assert url.scheme == "https" and url.host == "api.worldbank.org"
    assert url.path == "/v2/country/IDN;BRA/indicator/SP.POP.TOTL"
    assert dict(url.params) == {"format": "json", "mrv": "3", "per_page": "1000"}


def test_validator_fails_closed_on_malformed_json(monkeypatch):
    """A broken source response raises instead of producing a score."""
    own_client(monkeypatch, lambda request: httpx.Response(200, text="<html>oops"))
    with pytest.raises(ValueError):
        recheck(GOOD_ARGS, [])


@pytest.mark.parametrize("body", [{"message": "x"}, [], [{}], [{}, None], "str", 5])
def test_validator_scores_zero_on_unexpected_payload(monkeypatch, body):
    """Error objects and odd shapes from the source yield 0, never a pass."""
    own_client(monkeypatch, lambda request: httpx.Response(200, json=body))
    assert recheck(GOOD_ARGS, [{"country_iso3": "IDN", "year": 2024, "value": 1}])[0] == 0


TRUTH = [{"country_iso3": "IDN", "year": y, "value": float(y)} for y in range(2020, 2025)]


def test_duplicate_sold_rows_cannot_inflate_the_match():
    """Selling one correct row five times is not five correct rows."""
    one = TRUTH[-1]
    assert compare([one] * 5, TRUTH)[0] == 20
    assert compare([one] * 50, TRUTH)[0] <= 20


def test_huge_sold_number_does_not_crash_the_validator():
    """float(10**400) overflows; that is a mismatch, not a crash."""
    sold = [{**TRUTH[0], "value": 10**400}, *TRUTH[1:]]
    assert compare(sold, TRUTH)[0] == 80


@pytest.mark.parametrize("value", [True, False, float("nan"), float("inf"), "2020", [2020], None])
def test_non_numeric_sold_values_do_not_match(value):
    """Type confusion: bools, NaN, inf, strings and lists never equal a number."""
    sold = [{"country_iso3": "IDN", "year": 2020, "value": value}]
    truth = [{"country_iso3": "IDN", "year": 2020, "value": 1.0 if value is True else 2020.0}]
    assert compare(sold, truth)[0] == 0


def test_garbage_sold_rows_are_skipped():
    """Non-dict rows and rows with broken keys are ignored."""
    sold = ["x", 5, None, [1], {"country_iso3": "IDN"}, {"country_iso3": "IDN", "year": "abc"}]
    assert compare(sold, TRUTH)[0] == 0


# --- indexer ---


# --- export ---


def test_export_truncates_chain_strings_and_stays_valid_json(monkeypatch):
    """Oversized or hostile names, tags, tools and notes are cut; scores stay in range."""
    payload = "<img src=x onerror=alert(1)>" * 50
    r = MemoryRegistry()
    r.register(SELLER, feedback.registration_file(payload, payload, mcp_endpoint=None))
    proof = ProofOfPayment(from_address=BUYER, to_address=SELLER, chain_id="84532", tx_hash=TX)
    file = feedback.build(0, BUYER, 10**38, payment=proof, tag1=payload)
    uri, h = feedback.encode(file)
    r.give_feedback(BUYER, 0, 10**38, 0, payload, payload, payload, uri, h)
    v = MemoryValidation(r)
    req_uri, req_hash = request_file(0, payload, {}, [], payload)
    v.request(SELLER, VALIDATOR, 0, req_uri, req_hash)
    resp_uri, resp_hash = response_file(req_hash, 100, [], payload)
    v.respond(VALIDATOR, req_hash, 100, resp_uri, resp_hash, tag=payload)

    eth = FakeEth({TX: SimpleNamespace(status=1, logs=[transfer(BUYER, SELLER, 1000)])})
    indexer = SimpleNamespace(
        registry=SimpleNamespace(w3=SimpleNamespace(eth=eth)),
        transactions=lambda aid: {},
        synced_block=lambda aid: 1,
    )
    monkeypatch.setattr(export.simulation, "table", lambda seeds, cfg: [])
    monkeypatch.setattr(export.simulation, "markdown", lambda rows, cfg, seeds: "summary\n")
    data = export.snapshot(r, v, indexer, [0], BUYER, [VALIDATOR], 1)
    json.dumps(data, allow_nan=False)
    (agent,) = data["agents"]
    assert len(agent["name"]) <= 80 and len(agent["description"]) <= 200
    (review,) = agent["reviews"]
    assert review["counted"] and len(review["tag"]) <= 40
    (check,) = agent["validations"]
    assert len(check["tag"]) <= 40 and len(check["tool"]) <= 60
    assert len(check["note"]) <= 200 and len(check["paymentTx"]) <= 66
    assert all(0 <= agent["scores"][m] <= 100 for m in SCORED)


# --- secrets: CLI, settings, chain guards, deploy script ---


DUMMY_KEY = "0x" + keccak(text="agent-economy security test, never funded").hex()


def no_key_in(text: str) -> bool:
    return DUMMY_KEY[2:] not in text.lower()


def test_settings_never_render_keys(monkeypatch, tmp_path):
    """SecretStr keeps keys out of repr, str and JSON dumps."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SELLER_KEY", DUMMY_KEY)
    monkeypatch.setenv("BUYER_KEY", DUMMY_KEY)
    s = Settings()
    assert s.seller_key.get_secret_value() == DUMMY_KEY
    for text in (repr(s), str(s), s.model_dump_json(), repr(s.model_dump())):
        assert no_key_in(text)


def test_balances_prints_addresses_never_keys(monkeypatch, tmp_path):
    """`balances` shows the derived address; the key itself never reaches the output."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SELLER_KEY", DUMMY_KEY)
    monkeypatch.delenv("BUYER_KEY", raising=False)

    class FakeWeb3:
        HTTPProvider = staticmethod(lambda url: url)

        def __init__(self, provider):
            call = SimpleNamespace(call=lambda: 0)
            contract = SimpleNamespace(functions=SimpleNamespace(balanceOf=lambda a: call))
            self.eth = SimpleNamespace(get_balance=lambda a: 0, contract=lambda *a, **k: contract)

    monkeypatch.setattr("web3.Web3", FakeWeb3)
    result = CliRunner().invoke(app, ["balances"])
    assert result.exit_code == 0, result.output
    assert Account.from_key(DUMMY_KEY).address in result.output
    assert "buyer: not set" in result.output and no_key_in(result.output)


def test_live_demo_error_does_not_echo_a_key(monkeypatch, tmp_path):
    """With only one key set, the error names the variables, not their values."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SELLER_KEY", DUMMY_KEY)
    monkeypatch.delenv("BUYER_KEY", raising=False)
    result = CliRunner().invoke(app, ["demo", "--live"])
    assert result.exit_code != 0 and no_key_in(result.output)
