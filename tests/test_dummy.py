"""Exercise the offline Bloomberg client without a vendor installation."""

import ast
import subprocess
import sys
from datetime import date

from helixio_connect.bloomberg.synthetic import factor

DAY = date(2026, 11, 17)


def test_seeded_windows() -> None:
    program = """
from datetime import date
from helixio_connect.bloomberg.synthetic import factor
print({i: factor(42, 'spot', date(2026,11,i), %s) for i in %s})
"""

    def run(days: list[int], options: dict[str, str]) -> dict[int, float]:
        return ast.literal_eval(
            subprocess.check_output([sys.executable, "-c", program % (options, days)], text=True)
        )

    first = run([16, 17, 18], {"a": "1", "b": "2"})
    second = run([19, 18, 17], {"b": "2", "a": "1"})
    assert first[17] == second[17] != first[18] == second[18]
    assert first[17] != factor(43, "spot", DAY, {"a": "1", "b": "2"})


def test_quote_units() -> None:
    import pytest

    from helixio_connect import Mapping
    from helixio_connect.bloomberg.synthetic import Market

    mapping = Mapping.load()
    market = Market(mapping, 42)
    eur, jpy, cross = [
        market.quote(mapping.fx(pair), DAY) for pair in ("EUR/USD", "USD/JPY", "EUR/JPY")
    ]
    assert eur * jpy == pytest.approx(cross)
    swap = mapping.pillars("EUR-USD-FXSWAP")[0]
    assert abs(market.quote(swap, DAY) / swap.divisor) < 0.01
    assert 1 < market.quote(mapping.fixing("USD-SOFR"), DAY) < 5
    future = mapping.pillars("USD-SOFR-3M-FUT")[0]
    assert 95 < market.quote(future, DAY) < 99
    strip = mapping.generic(future.template)
    assert isinstance(market.metadata(future.security, strip.start_field, DAY), date)
    assert isinstance(market.metadata(future.security, strip.contract_field, DAY), str)


def test_fixing_window() -> None:
    from helixio_connect import Mapping
    from helixio_connect.bloomberg.synthetic import Market

    market = Market(Mapping.load(), 42)
    row = market.mapping.fixing("USD-SOFR")
    start, end = date(2026, 12, 24), date(2026, 12, 28)
    assert [day for day, _ in market.history(row, start, end)] == [start, end]
    assert list(market.history(row, end, start)) == []


def test_instance_local_client(monkeypatch) -> None:
    import pytest

    from helixio_connect import BloombergError, XbbgTransport

    class Client:
        BlpTimeoutError = TimeoutError
        BlpError = ValueError

        def bdp(self, *args, **kwargs):
            raise ValueError("local failure")

    monkeypatch.setitem(sys.modules, "xbbg", None)
    live = XbbgTransport()
    first = XbbgTransport(_local_client=Client())
    second = XbbgTransport(_local_client=Client())
    with pytest.raises(BloombergError, match="local failure"):
        first.reference(["A"], ["B"])
    assert first.connected and not second.connected and not live.connected
    with pytest.raises(BloombergError, match="not installed"):
        live.reference(["A"], ["B"])


def test_native_rows(monkeypatch) -> None:
    import socket

    import pytest

    from helixio_connect import Mapping, XbbgTransport
    from helixio_connect.bloomberg.synthetic import SyntheticClient

    monkeypatch.setattr(socket.socket, "connect", lambda *_: pytest.fail("network access"))
    monkeypatch.setitem(sys.modules, "xbbg", None)
    monkeypatch.setattr("helixio_connect.bloomberg.source._today", lambda: DAY)
    mapping = Mapping.load()
    adapter = XbbgTransport(_local_client=SyntheticClient(mapping, 42))
    name = "EURUSD BGN Curncy"
    price, stamp = adapter.reference([name], ["PX_LAST", "LAST_UPDATE_DT", "UNKNOWN"])
    assert stamp.value == DAY
    assert isinstance(price.value, float)
    assert adapter.history([name], ["PX_LAST"], DAY, DAY)[0].value == price.value
    swap = mapping.pillars("EUR-USD-FXSWAP")[0]
    args = [swap.security], [swap.field]
    assert adapter.history(*args, DAY, DAY, dict(swap.overrides))
    assert not adapter.history(*args, DAY, DAY, {"FWD_CURVE_QUOTE_FORMAT": "UNKNOWN"})
    assert not adapter.reference(["UNKNOWN"], ["PX_LAST"])
    rows = adapter.bulk("YCGT0090 Index", "CURVE_TENOR_RATES", {"CURVE_DATE": "20261117"})
    assert [row.value["Tenor"] for row in rows] == ["2Y", "5Y", "10Y"]
    assert not adapter.bulk("YCGT0090 Index", "UNKNOWN")


def test_providers_remain_separate() -> None:
    import pytest

    from helixio_connect import Recording, RecordingError

    dummy = Recording(provider="bloomberg-dummy")
    live = Recording()
    with pytest.raises(RecordingError, match="cannot be merged"):
        dummy.merge(live)
    assert dummy == Recording(provider="bloomberg-dummy")
    assert live == Recording()


def test_source_overlay_and_pickle(tmp_path, monkeypatch) -> None:
    import pickle

    from helixio_connect import BloombergDummySource

    monkeypatch.setitem(sys.modules, "xbbg", None)
    monkeypatch.setattr("helixio_connect.bloomberg.source._today", lambda: DAY)
    overlay = tmp_path / "desk.toml"
    overlay.write_text('[fx]\n"EUR/USD" = "DESK Curncy"\n')
    source = BloombergDummySource(overlay, seed=7, cache=False)
    assert source.mapping.fx("EUR/USD").security == "DESK Curncy"
    assert source.mapping.fx("USD/JPY") is not None
    assert "synthetic" in repr(source) and "seed=7" in repr(source)
    _, members = source.benchmark_members("ZAR", DAY)
    assert list(members) == ["2Y", "5Y", "10Y"]
    assert source.cache is None
    restored = pickle.loads(pickle.dumps(source))
    assert restored == source and not restored.transport_built
    args = ["DESK Curncy"], ["PX_LAST"]
    assert restored.transport.reference(*args) == source.transport.reference(*args) != []


def test_two_day_cache(monkeypatch) -> None:
    from support import answers

    from helixio_connect import (
        BloombergDummySource,
        default_keys,
        record,
    )

    monkeypatch.setattr("helixio_connect.bloomberg.source._today", lambda: date(2026, 11, 18))
    days = [date(2026, 11, 16), DAY]
    source = BloombergDummySource()
    report = record(source, days)
    assert [(len(d.answered), len(d.gaps)) for d in report.dates] == [(126, 0), (126, 0)]
    assert report.fixings[0].series == "USD-SOFR"
    assert report.fixings[0].prints == 250
    assert source.cache.provider == "bloomberg-dummy"
    fresh = BloombergDummySource(cache=False)
    keys = default_keys(source.mapping)
    for day in days:
        assert answers(fresh, day, keys) == answers(source, day, keys)


def test_source_history_across_processes() -> None:
    program = """
from datetime import date
from helixio_connect import BloombergDummySource
source = BloombergDummySource(seed=%d)
rows = source.transport.history(%r, ["PX_LAST"], date(2026, 11, %d), date(2026, 11, %d))
print({(r.security, r.date.day): r.value for r in rows})
"""
    names = ["EURUSD BGN Curncy", "USDJPY BGN Curncy"]

    def fetch(seed, securities, start, end):
        code = program % (seed, securities, start, end)
        return ast.literal_eval(subprocess.check_output([sys.executable, "-c", code], text=True))

    a = fetch(42, names, 16, 18)
    b = fetch(42, names[::-1], 17, 19)
    c = fetch(43, names, 16, 18)
    assert len(a) == len(b) == 6
    assert a.keys() == c.keys() and a != c
    for name in names:
        for day in (17, 18):
            assert a[name, day] == b[name, day]
