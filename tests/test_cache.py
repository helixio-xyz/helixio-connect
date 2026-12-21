"""In-memory cache, refresh and compatibility with existing recordings."""

import contextlib
import datetime

import helixio as hlx
import pytest
from support import FRI, MON, TUE, D, answers, fetch, terminal

import helixio_connect.bloomberg.source as source_module
from helixio_connect import (
    BloombergSource,
    FakeTransport,
    Mapping,
    Recording,
    record,
)
from helixio_connect.bloomberg.transport import HistoryRequest
from helixio_connect.recording import Buffer, CachingTransport

SMALL_TOML = """
[strip."USD-SOFR-OIS"]
scale = 0.01

[strip."USD-SOFR-OIS".pillars]
1Y = "US1 Curncy"
5Y = "US5 Curncy"

[fx]
"EUR/USD" = "EURUSD Curncy"
"GBP/USD" = "GBPUSD Curncy"

[[recipe]]
key = "USD"
currency = "USD"
discount = [["swaps", "USD-SOFR-OIS"]]
projection = { SOFR = "telescoping" }
"""
SMALL = Mapping.from_toml(SMALL_TOML, "small.toml")
EUR = [("fx", "EUR/USD")]
GBP = [("fx", "GBP/USD")]
CELL = ("EURUSD Curncy", "PX_LAST", "")
NOW = datetime.datetime(2026, 11, 16, 9, 0)


@pytest.fixture(autouse=True)
def no_default_source():
    yield
    hlx.set_data_source(None)


@pytest.fixture
def clock(monkeypatch):
    def at(day):
        monkeypatch.setattr(source_module, "_today", lambda: day)
        return day

    return at


def small(day, **kwargs):
    fake = (
        FakeTransport()
        .quote("US1 Curncy", 3.85, day)
        .quote("US5 Curncy", 3.95, day)
        .quote("EURUSD Curncy", 1.1, day)
    )
    return BloombergSource(SMALL, transport=fake, **kwargs), fake


def spot(market, pair="EUR/USD"):
    return market.fx_rate(*pair.split("/"))


def demand_of(source, as_of, keys):
    """The demand helixio states for `keys`, fetched once through `source`."""
    seen = []

    class Seen:
        def recipes(self, ask):
            return source.recipes(ask)

        def fetch(self, demand, as_of):
            seen.append(demand)
            return source.fetch(demand, as_of)

    with contextlib.suppress(hlx.SnapshotError):
        hlx.MarketContext(as_of).with_data_source(Seen()).fetch(keys)
    return seen[0]


def tables(data):
    return {name: getattr(data, name).to_dict() for name in ("strips", "fx", "fixings")}


# --- what was asked is not asked again ------------------------------------------


def test_a_second_fetch_of_a_past_date_asks_nothing(clock):
    clock(MON)
    source, fake = small(FRI)
    first = fetch(source, FRI, [("discount", "USD"), *EUR])
    asked = len(fake.requests)
    second = fetch(source, FRI, [("discount", "USD"), *EUR])
    assert asked > 0 and len(fake.requests) == asked
    assert spot(second) == spot(first) == pytest.approx(1.1)


def test_a_wider_fetch_asks_only_for_what_is_new(clock):
    clock(MON)
    source, fake = small(FRI)
    fetch(source, FRI, EUR)
    fake.requests.clear()
    fetch(source, FRI, [("discount", "USD"), *EUR])
    asked = {security for request in fake.requests for security in request.securities}
    assert asked == {"US1 Curncy", "US5 Curncy"}


def test_a_history_range_partly_held_asks_only_for_the_rest():
    fake = FakeTransport()
    for day, value in ((FRI, 1.0), (MON, 1.1), (TUE, 1.2)):
        fake.set_history("A Curncy", "PX_LAST", day, value)
    held = Recording()
    first = CachingTransport(fake, buffer := Buffer(), recording=held, today=D(2026, 11, 20))
    first.history(["A Curncy"], ["PX_LAST"], FRI, MON)
    held.commit(buffer, None, D(2026, 11, 20), NOW)
    fake.requests.clear()
    second = CachingTransport(fake, Buffer(), recording=held, today=D(2026, 11, 20))
    rows = second.history(["A Curncy"], ["PX_LAST"], FRI, TUE)
    assert fake.requests == [HistoryRequest(("A Curncy",), ("PX_LAST",), TUE, TUE, ())]
    assert [(row.date, row.value) for row in rows] == [(FRI, 1.0), (MON, 1.1), (TUE, 1.2)]


def test_one_request_is_never_asked_twice_within_a_fetch():
    fake = FakeTransport().quote("A Curncy", 1.5, FRI)
    caching = CachingTransport(fake, Buffer())
    for _ in range(2):
        assert [r.value for r in caching.reference(["A Curncy"], ["PX_LAST"])] == [1.5]
        assert [r.value for r in caching.history(["A Curncy"], ["PX_LAST"], FRI, FRI)] == [1.5]
    assert len(fake.requests) == 2


def test_a_gap_is_served_from_the_cache(clock):
    clock(MON)
    source, fake = small(FRI)
    with pytest.raises(hlx.SnapshotError) as first:
        fetch(source, FRI, GBP)
    asked = len(fake.requests)
    with pytest.raises(hlx.SnapshotError) as second:
        fetch(source, FRI, GBP)
    assert asked > 0 and len(fake.requests) == asked
    assert second.value.gaps.to_dict() == first.value.gaps.to_dict()


def test_a_field_asked_and_not_answered_reads_as_asked_and_absent(clock):
    clock(FRI)  # today: the marks are read as reference data
    source, fake = small(FRI)
    with pytest.raises(hlx.SnapshotError):
        fetch(source, FRI, GBP)
    held = source.cache.dates[FRI]
    gap = ("GBPUSD Curncy", "PX_LAST", "")
    assert gap in held.asked and gap not in held.reference
    fake.requests.clear()
    with pytest.raises(hlx.SnapshotError):
        fetch(source, FRI, GBP)
    assert fake.requests == []


def test_merge_and_clear_carry_what_was_asked(clock):
    clock(FRI)
    one, _ = small(FRI)
    two, _ = small(FRI)
    with pytest.raises(hlx.SnapshotError):
        fetch(one, FRI, GBP)
    fetch(two, FRI, EUR)
    merged = Recording(provider="bloomberg").merge(two.cache).merge(one.cache)
    asked = merged.dates[FRI].asked
    assert ("GBPUSD Curncy", "PX_LAST", "") in asked and CELL in asked
    assert merged.dates[FRI].reference[CELL] == 1.1
    merged.clear()
    assert merged.is_empty and not merged.dates and not merged.asked_undated
    assert not merged.settled and not merged.unsettled


# --- freshness -------------------------------------------------------------------------


def test_today_fetched_twice_is_asked_once(clock):
    clock(FRI)
    source, fake = small(FRI)
    fetch(source, FRI, EUR)
    asked = len(fake.requests)
    fake.set_reference("EURUSD Curncy", "PX_LAST", 1.3)
    assert spot(fetch(source, FRI, EUR)) == pytest.approx(1.1)
    assert len(fake.requests) == asked


def test_a_moment_is_replaced_by_the_close_on_a_later_day(clock):
    clock(FRI)
    source, fake = small(FRI)
    fake.set_reference("EURUSD Curncy", "PX_LAST", 1.3)  # the value of the moment
    assert spot(fetch(source, FRI, EUR)) == pytest.approx(1.3)
    clock(MON)
    fake.requests.clear()
    assert spot(fetch(source, FRI, EUR)) == pytest.approx(1.1)
    assert fake.requests, "the close was asked"
    held = source.cache.dates[FRI]
    assert held.recorded_on == MON and not source.cache.recorded()[0].intraday
    assert CELL not in held.reference


def test_a_close_stays_cached_on_later_days(clock):
    clock(MON)
    source, fake = small(FRI)
    fetch(source, FRI, EUR)
    fake.requests.clear()
    fake.set_history("EURUSD Curncy", "PX_LAST", FRI, 1.3)  # a correction
    clock(TUE)
    assert spot(fetch(source, FRI, EUR)) == pytest.approx(1.1)
    assert fake.requests == []


def test_a_series_last_days_are_asked_again_the_next_day(clock):
    clock(MON)
    source, fake = small(D(2026, 11, 12))
    with pytest.raises(hlx.SnapshotError):
        fetch(source, FRI, EUR)  # no print for the Friday yet
    fake.requests.clear()
    fake.set_history("EURUSD Curncy", "PX_LAST", FRI, 1.2)
    with pytest.raises(hlx.SnapshotError):
        fetch(source, FRI, EUR)
    assert fake.requests == [], "the gap is remembered for the day"
    clock(TUE)
    assert spot(fetch(source, FRI, EUR)) == pytest.approx(1.2)


# --- written back only on completion ----------------------------------------------------


def test_a_cached_fetch_answers_as_an_uncached_one(clock):
    clock(MON)
    cached = BloombergSource(transport=terminal(FRI))
    plain = BloombergSource(transport=terminal(FRI), cache=False)
    first = answers(cached, FRI)
    assert answers(cached, FRI) == first == answers(plain, FRI)
    assert plain.cache is None


def test_a_failed_fetch_leaves_the_cache_as_it_was(clock):
    clock(MON)
    source, fake = small(FRI)
    fetch(source, FRI, EUR)
    held = (dict(source.cache.prints), dict(source.cache.settled), dict(source.cache.asked))
    fake.fail("the link dropped")
    with pytest.raises(hlx.SourceError):
        fetch(source, FRI, [("discount", "USD")])
    assert (
        dict(source.cache.prints),
        dict(source.cache.settled),
        dict(source.cache.asked),
    ) == held


# --- refresh ------------------------------------------------------------------------------


def test_refresh_asks_the_vendor_and_replaces_what_was_held(clock):
    clock(MON)
    source, fake = small(FRI)
    asked = demand_of(source, FRI, EUR)
    fake.set_history("EURUSD Curncy", "PX_LAST", FRI, 1.3)
    fake.requests.clear()
    assert tables(source.fetch(asked, FRI))["fx"]["rate"] == [pytest.approx(1.1)]
    assert fake.requests == []
    assert tables(source.refresh(asked, FRI))["fx"]["rate"] == [pytest.approx(1.3)]
    assert fake.requests and source.cache.prints[CELL] == {FRI: 1.3}
    fake.requests.clear()
    assert tables(source.fetch(asked, FRI))["fx"]["rate"] == [pytest.approx(1.3)]
    assert fake.requests == []


def test_refresh_replaces_only_what_it_asked(clock):
    clock(MON)
    source, fake = small(FRI)
    fetch(source, FRI, [("discount", "USD"), *EUR])
    asked = demand_of(BloombergSource(SMALL, transport=fake, cache=False), FRI, EUR)
    fake.set_history("EURUSD Curncy", "PX_LAST", FRI, 1.3)
    fake.set_history("US1 Curncy", "PX_LAST", FRI, 9.9)
    fake.requests.clear()
    source.refresh(asked, FRI)
    assert {s for request in fake.requests for s in request.securities} == {"EURUSD Curncy"}
    assert source.cache.prints[("US1 Curncy", "PX_LAST", "")] == {FRI: 3.85}
    assert source.cache.prints[CELL] == {FRI: 1.3}


def test_refresh_drops_a_value_the_vendor_no_longer_holds(clock):
    clock(MON)
    source, fake = small(FRI)
    asked = demand_of(source, FRI, EUR)
    del fake._history[("EURUSD Curncy", "PX_LAST")]
    assert len(source.refresh(asked, FRI).fx) == 0
    assert FRI not in source.cache.prints.get(CELL, {})
    fake.requests.clear()
    assert len(source.fetch(asked, FRI).fx) == 0 and fake.requests == []


def test_with_no_cache_refresh_answers_as_fetch(clock):
    clock(MON)
    source, fake = small(FRI, cache=False)
    asked = demand_of(source, FRI, EUR)
    fake.requests.clear()
    fetched = tables(source.fetch(asked, FRI))
    each = len(fake.requests)
    assert tables(source.refresh(asked, FRI)) == fetched
    assert each > 0 and len(fake.requests) == 2 * each and source.cache is None


def test_record_asks_the_vendor_for_a_day_the_cache_holds(clock):
    clock(MON)
    source, fake = small(FRI)
    fetch(source, FRI, EUR)
    fake.set_history("EURUSD Curncy", "PX_LAST", FRI, 1.3)
    fake.requests.clear()
    record(source, [FRI], EUR, fixings=())
    assert fake.requests, "record asked the vendor"
    assert source.cache.prints[CELL] == {FRI: 1.3}


# --- the mapping is not part of the key -----------------------------------------------------


def test_a_corrected_scale_applies_to_what_is_cached(clock):
    clock(MON)
    source, fake = small(FRI)
    first = demand_of(source, FRI, [("discount", "USD")])
    before = tables(source.fetch(first, FRI))["strips"]
    corrected = Mapping.from_toml(SMALL_TOML.replace("scale = 0.01", "scale = 0.0001"), "s.toml")
    fake.requests.clear()
    source.mapping = corrected
    after = tables(source.fetch(first, FRI))["strips"]
    assert fake.requests == []
    column = next(name for name, values in before.items() if 0.0385 in values)
    assert after[column] == pytest.approx([value / 100 for value in before[column]])


def test_a_key_mapped_to_another_security_asks_for_that_security(clock):
    clock(MON)
    source, fake = small(FRI)
    fetch(source, FRI, EUR)
    fake.quote("EURUSD BGN Curncy", 1.2, FRI)
    remapped = Mapping.from_toml(
        SMALL_TOML.replace('"EUR/USD" = "EURUSD Curncy"', '"EUR/USD" = "EURUSD BGN Curncy"'),
        "r.toml",
    )
    fake.requests.clear()
    source.mapping = remapped
    assert spot(fetch(source, FRI, EUR)) == pytest.approx(1.2)
    assert {s for request in fake.requests for s in request.securities} == {"EURUSD BGN Curncy"}


@pytest.mark.parametrize("existing", [False, True])
def test_cache_paths_are_rejected_without_touching_disk(tmp_path, existing):
    from helixio_connect import BloombergDummySource, CustomApiSource

    path = tmp_path / "data.pkl"
    if existing:
        path.write_bytes(b"unchanged")
    for value in (path, str(path)):
        for factory, args in [
            (BloombergSource, (SMALL,)),
            (BloombergDummySource, (SMALL,)),
            (
                CustomApiSource,
                (
                    "https://example.invalid",
                    Mapping.from_toml('[fx]\n"EUR/USD" = "eurusd"', "desk.toml"),
                ),
            ),
        ]:
            with pytest.raises(TypeError, match="cache must be"):
                factory(*args, cache=value)
    if existing:
        assert path.read_bytes() == b"unchanged"
    else:
        assert not path.exists()
