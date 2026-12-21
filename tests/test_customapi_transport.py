"""`HttpTransport` against an in-process market data API server."""

import datetime
import json
import pickle
import urllib.request

import pytest

from helixio_connect import Row, Transport, TransportError
from helixio_connect.customapi.transport import CustomApiError, HttpTransport

D = datetime.date
MON, TUE = D(2026, 11, 16), D(2026, 11, 17)
TOKEN = "s3cret-token-value"


def get(url):
    try:
        with urllib.request.urlopen(url) as answer:
            return answer.status, json.loads(answer.read())
    except urllib.error.HTTPError as failure:
        return failure.code, json.loads(failure.read())


# the fake keeps the contract


def test_the_fake_answers_the_shapes_the_contract_states(api):
    api.quote("usd_sofr_5y", 3.812, MON).print_("sofr", "rate", MON, 3.81)
    status, health = get(f"{api.url}/v1/health")
    assert status == 200 and health["api"] == "helixio-market-data" and health["version"] == 1
    status, ref = get(f"{api.url}/v1/reference?ids=usd_sofr_5y,nope&fields=close,asof")
    assert ref == {"data": {"usd_sofr_5y": {"close": 3.812, "asof": "2026-11-16"}}}
    week = "start=2026-11-16&end=2026-11-17"
    status, hist = get(f"{api.url}/v1/history?ids=sofr&fields=rate&{week}")
    assert hist == {"data": {"sofr": {"rate": [{"date": "2026-11-16", "value": 3.81}]}}}
    reversed_ = "start=2026-11-17&end=2026-11-16"
    assert get(f"{api.url}/v1/history?ids=sofr&fields=rate&{reversed_}")[0] == 400
    assert get(f"{api.url}/v1/bulk?id=x&field=calls")[0] == 404


# rows


def test_it_is_a_transport():
    assert isinstance(HttpTransport("http://localhost:1"), Transport)


def test_reference_returns_a_row_per_value_held_and_leaves_out_the_unknown(api):
    api.quote("a", 1.5, MON).quote("b", 2.5, MON)
    rows = HttpTransport(api.url).reference(["a", "b", "unknown"], ["close", "asof"])
    assert sorted(rows) == sorted(
        [
            Row("a", "close", None, 1.5),
            Row("a", "asof", None, "2026-11-16"),
            Row("b", "close", None, 2.5),
            Row("b", "asof", None, "2026-11-16"),
        ]
    )


def test_a_null_value_is_left_out(api):
    api.reference[("a", "close")] = None
    api.reference[("a", "asof")] = "2026-11-16"
    rows = HttpTransport(api.url).reference(["a"], ["close", "asof"])
    assert rows == [Row("a", "asof", None, "2026-11-16")]


def test_history_returns_dated_rows_within_the_range(api):
    api.print_("sofr", "rate", MON, 3.81).print_("sofr", "rate", TUE, 3.80)
    rows = HttpTransport(api.url).history(["sofr", "unknown"], ["rate"], MON, TUE)
    assert rows == [Row("sofr", "rate", MON, 3.81), Row("sofr", "rate", TUE, 3.80)]


def test_ids_are_split_into_requests_of_max_ids(api):
    api.max_ids = 200
    ids = [f"id{i}" for i in range(450)]
    for i in ids:
        api.quote(i, 1.0, MON)
    rows = HttpTransport(api.url).reference(ids, ["close"])
    assert len(rows) == 450
    sizes = [len(params["ids"].split(",")) for _, params in api.data_requests]
    assert sizes == [200, 200, 50]


def test_health_is_read_once(api):
    transport = HttpTransport(api.url)
    transport.reference(["a"], ["close"])
    transport.history(["a"], ["close"], MON, MON)
    assert [path for path, _ in api.requests].count("/v1/health") == 1


def test_overrides_are_sent_where_the_server_computes_them(api):
    api.overrides = True
    api.quote("fwd", 12.0, MON)
    HttpTransport(api.url).reference(["fwd"], ["close"], {"QUOTE_FORMAT": "POINTS"})
    ((_, params),) = api.data_requests
    assert params["override.QUOTE_FORMAT"] == "POINTS"


def test_overrides_the_server_cannot_compute_are_refused_unsent(api):
    with pytest.raises(CustomApiError, match="QUOTE_FORMAT=POINTS for fwd"):
        HttpTransport(api.url).reference(["fwd"], ["close"], {"QUOTE_FORMAT": "POINTS"})
    assert api.data_requests == []


def test_bulk_is_not_served():
    with pytest.raises(CustomApiError, match="no bulk field"):
        HttpTransport("http://localhost:1").bulk("x", "CALL_SCHEDULE")


# failures


@pytest.mark.parametrize("status", [400, 401, 403, 404, 500, 503])
def test_an_error_status_is_a_failure_naming_the_path_and_status(api, status):
    api.fail_status = status
    with pytest.raises(CustomApiError) as caught:
        HttpTransport(api.url).reference(["a"], ["close"])
    assert isinstance(caught.value, TransportError)
    assert "/v1/reference" in str(caught.value) and str(status) in str(caught.value)
    assert "the fake was told to fail" in str(caught.value)


def test_a_body_without_data_is_a_failure(api):
    api.malformed = True
    with pytest.raises(CustomApiError, match="/v1/history .*no dict under data"):
        HttpTransport(api.url).history(["a"], ["close"], MON, MON)


def test_a_server_of_another_api_is_refused(api):
    api.health_body = {"api": "something-else", "version": 1}
    with pytest.raises(CustomApiError, match="right base URL"):
        HttpTransport(api.url).reference(["a"], ["close"])


def test_a_server_that_cannot_be_reached_is_a_failure():
    with pytest.raises(CustomApiError, match="could not be reached"):
        HttpTransport("http://127.0.0.1:9", timeout=2).reference(["a"], ["close"])


def test_a_server_that_does_not_answer_in_time_is_a_failure(api, monkeypatch):
    import time

    original = api._route

    def slow(*args):
        time.sleep(1.0)
        return original(*args)

    monkeypatch.setattr(api, "_route", slow)
    with pytest.raises(CustomApiError, match="did not answer within"):
        HttpTransport(api.url, timeout=0.2).reference(["a"], ["close"])


def test_a_value_of_another_kind_is_a_failure(api):
    api.reference[("a", "close")] = [1, 2]
    with pytest.raises(CustomApiError, match="a.close is not a number"):
        HttpTransport(api.url).reference(["a"], ["close"])


# the token


def test_the_token_is_read_from_its_variable_and_sent_as_a_bearer(api, monkeypatch):
    api.token = TOKEN
    monkeypatch.setenv("DESK_MD_TOKEN", TOKEN)
    api.quote("a", 1.0, MON)
    assert HttpTransport(api.url, "DESK_MD_TOKEN").reference(["a"], ["close"])
    assert all(h.get("Authorization") == f"Bearer {TOKEN}" for h in api.headers)


def test_an_unset_token_variable_fails_naming_it(api, monkeypatch):
    monkeypatch.delenv("DESK_MD_TOKEN", raising=False)
    with pytest.raises(CustomApiError, match="DESK_MD_TOKEN"):
        HttpTransport(api.url, "DESK_MD_TOKEN").reference(["a"], ["close"])
    assert api.requests == []


def test_a_refused_token_is_a_failure_that_does_not_quote_it(api, monkeypatch):
    api.token = "the-right-one"
    monkeypatch.setenv("DESK_MD_TOKEN", TOKEN)
    with pytest.raises(CustomApiError) as caught:
        HttpTransport(api.url, "DESK_MD_TOKEN").reference(["a"], ["close"])
    assert "401" in str(caught.value) and TOKEN not in str(caught.value)


def test_a_pickled_transport_carries_neither_the_token_nor_the_health(api, monkeypatch):
    api.token = TOKEN
    monkeypatch.setenv("DESK_MD_TOKEN", TOKEN)
    transport = HttpTransport(api.url, "DESK_MD_TOKEN")
    transport.reference(["a"], ["close"])
    assert transport.connected
    raw = pickle.dumps(transport)
    assert TOKEN.encode() not in raw
    restored = pickle.loads(raw)
    assert not restored.connected and restored == transport
    assert restored.reference(["a"], ["close"]) == []
