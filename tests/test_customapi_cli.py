"""Check an API server against its contract."""

import datetime

import pytest

from helixio_connect.__main__ import main
from helixio_connect.customapi.conformance import check

D = datetime.date
MON, TUE, WED = D(2026, 11, 16), D(2026, 11, 17), D(2026, 11, 18)


@pytest.fixture
def served(api):
    api.quote("eurusd", 1.0841, MON).quote("eurusd", 1.0850, TUE)
    for day in (MON, TUE):
        api.print_("sofr", "rate", day, 3.65)
    return api


def run(api, **kwargs):
    return {r.name: r for r in check(api.url, known_id="eurusd", known_field="close", **kwargs)}


def test_every_check_passes_against_an_honest_server(served):
    results = run(served, known_date=TUE)
    assert all(r.passed for r in results.values()), [str(r) for r in results.values()]
    assert len(results) == 9


@pytest.mark.parametrize(
    "switch, value, failing",
    [
        ("fill_gaps", True, "reference leaves out an unknown id"),
        ("fill_gaps", True, "history leaves out an unknown id"),
        ("ignore_range", True, "history refuses a start after its end"),
        ("ignore_max_ids", True, "reference refuses more than 200 ids"),
        ("overrides", True, "an override the server does not support is refused"),
        ("malformed", True, "reference answers a known id's field"),
        (
            "health_body",
            {"api": "other"},
            "health reports the API, its version and its capabilities",
        ),
    ],
)
def test_each_misbehaviour_fails_its_check(served, switch, value, failing):
    setattr(served, switch, value)
    result = run(served, known_date=TUE)[failing]
    assert result.passed is False, str(result)


def test_with_a_token_a_request_without_it_must_be_refused(served, monkeypatch):
    monkeypatch.setenv("DESK_MD_TOKEN", "abc")
    served.token = "abc"
    results = run(served, known_date=TUE, token_env="DESK_MD_TOKEN")
    assert results["a request without the token is refused"].passed is True
    assert all(r.passed for r in results.values())


def test_an_unreachable_server_fails_every_check():
    results = check("http://127.0.0.1:9", known_id="x", known_field="y", timeout=2)
    assert results and all(r.passed is False or r.passed is None for r in results)


def test_check_api_prints_each_check_and_exits_by_the_verdict(served, capsys):
    arguments = ["check-api", served.url, "--id", "eurusd", "--field", "close"]
    assert main([*arguments, "--date", "2026-11-17"]) == 0
    out = capsys.readouterr().out
    assert "PASS  health reports" in out and "9 passed, 0 failed, 0 skipped" in out
    served.fill_gaps = True
    assert main([*arguments, "--date", "2026-11-17"]) == 1
    assert "FAIL  reference leaves out an unknown id" in capsys.readouterr().out
