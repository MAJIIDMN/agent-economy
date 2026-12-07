"""A validator that re-checks a sold World Bank answer against the World Bank API itself.

The request file names the tool call and the rows the buyer got. The validator refetches the same
series straight from api.worldbank.org (keyless) and responds with the share of rows that match,
0-100. Arguments come from a file anyone can write, so they are checked against strict patterns
before any URL is built, and only the World Bank host is ever contacted.
"""

from __future__ import annotations

import math
import re
from typing import Any

import httpx

WORLD_BANK = "https://api.worldbank.org/v2"
INDICATOR = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._]{0,63}$")
ISO3 = re.compile(r"^[A-Z]{3}$")


class BadRequest(ValueError):
    """The request file asks for something this validator will not fetch."""


def _key(row: dict[str, Any]) -> tuple[str, int]:
    return str(row["country_iso3"]), int(row["year"])


def _close(got: Any, want: Any) -> bool:
    if not isinstance(got, int | float) or isinstance(got, bool):
        return False
    try:
        return math.isclose(float(got), float(want), rel_tol=1e-9)
    except (OverflowError, TypeError, ValueError):
        return False


def parse_arguments(arguments: dict[str, Any]) -> tuple[str, list[str], int]:
    indicator = arguments.get("indicator_id")
    countries = arguments.get("countries")
    most_recent = arguments.get("most_recent", 5)
    if not isinstance(indicator, str) or not INDICATOR.fullmatch(indicator):
        raise BadRequest("indicator_id must look like SP.POP.TOTL")
    if (
        not isinstance(countries, list)
        or not 1 <= len(countries) <= 20
        or not all(isinstance(c, str) and ISO3.fullmatch(c) for c in countries)
    ):
        raise BadRequest("countries must be 1-20 ISO3 codes")
    if (
        not isinstance(most_recent, int)
        or isinstance(most_recent, bool)
        or not 1 <= most_recent <= 50
    ):
        raise BadRequest("most_recent must be 1-50")
    return indicator, countries, most_recent


def fetch_expected(
    arguments: dict[str, Any], client: httpx.Client | None = None
) -> list[dict[str, Any]]:
    indicator, countries, most_recent = parse_arguments(arguments)
    url = f"{WORLD_BANK}/country/{';'.join(countries)}/indicator/{indicator}"
    params = {"format": "json", "mrv": most_recent, "per_page": 1000}
    own = client is None
    client = client or httpx.Client(timeout=20, follow_redirects=False)
    try:
        r = client.get(url, params=params)
        r.raise_for_status()
        payload = r.json()
    finally:
        if own:
            client.close()
    if not isinstance(payload, list) or len(payload) < 2 or not isinstance(payload[1], list):
        return []
    return [
        {
            "country_iso3": row.get("countryiso3code") or row["country"]["id"],
            "year": int(str(row["date"])[:4]),
            "value": row.get("value"),
        }
        for row in payload[1]
    ]


def compare(sold: list[dict[str, Any]], expected: list[dict[str, Any]]) -> tuple[int, str]:
    """(0-100, note): the share of expected rows the sold answer reproduced exactly."""
    if not expected:
        return 0, "the source returned no rows"
    truth = {_key(r): r.get("value") for r in expected}
    matched, seen = 0, set()
    for row in sold:
        try:
            k = _key(row)
        except (KeyError, TypeError, ValueError):
            continue
        want, got = truth.get(k, "missing"), row.get("value")
        if want == "missing" or k in seen:
            continue
        seen.add(k)
        if want is None or got is None:
            matched += want is None and got is None
        elif _close(got, want):
            matched += 1
    denominator = max(len(truth), len(sold))
    return round(100 * matched / denominator), f"{matched} of {denominator} rows match the source"


def recheck(
    arguments: dict[str, Any], sold: list[dict[str, Any]], client: httpx.Client | None = None
) -> tuple[int, list[dict[str, Any]], str]:
    expected = fetch_expected(arguments, client)
    response, note = compare(sold, expected)
    return response, expected, note
