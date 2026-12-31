"""In-memory recording and merging."""

import datetime
import pickle

import helixio as hlx
import pytest
from support import (
    FRI,
    MON,
    TUE,
    WED,
    D,
    Flaky,
    answers,
    fetch,
    terminal,
    usd_swap_book,
)

import helixio_connect.bloomberg.source as source_module
from helixio_connect import (
    BloombergSource,
    FakeTransport,
    Mapping,
    Recording,
    default_keys,
    record,
    synthetic_transport,
)

SPOT = Mapping.load().fx("EUR/USD").security

SMALL = Mapping.from_toml(
    """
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
    """,
    "small.toml",
)


@pytest.fixture(autouse=True)
def no_default_source():
    yield
    hlx.set_data_source(None)


@pytest.fixture
def clock(monkeypatch):
    """Sets the day the source counts as today."""

    def at(day):
        monkeypatch.setattr(source_module, "_today", lambda: day)
        return day

    return at


def small_terminal(day):
    return (
        FakeTransport()
        .quote("US1 Curncy", 3.85, day)
        .quote("US5 Curncy", 3.95, day)
        .quote("EURUSD Curncy", 1.1, day)
    )


# --- what is recorded ---------------------------------------------------------------


def test_a_fetched_market_is_recorded_under_its_date_with_the_day_it_was_fetched(clock):
    clock(MON)
    source = BloombergSource(transport=terminal(FRI))
    fetch(source, FRI)
    held = source.cache
    assert list(held.dates) == [FRI]
    assert held.dates[FRI].recorded_on == MON
    assert held.prints[(SPOT, "PX_LAST", "")] == {FRI: 1.0}
    # What dates each meeting generic was read for the date, not kept undated.
    assert ("USSOSR1 Curncy", "SW_EFF_DT", "") in held.dates[FRI].reference
    assert not any(security == "USSOSR1 Curncy" for security, _ in held.undated)


def test_values_are_recorded_raw_before_the_mapping_scales_them(clock):
    clock(MON)
    source = BloombergSource(SMALL, transport=small_terminal(FRI))
    market = fetch(source, FRI, [("discount", "USD")])
    assert source.cache.prints[("US1 Curncy", "PX_LAST", "")] == {FRI: 3.85}
    assert market.curve("discount(USD)") is not None


def test_a_security_bloomberg_did_not_answer_is_not_recorded_and_the_fetch_is(clock):
    clock(MON)
    source = BloombergSource(SMALL, transport=small_terminal(FRI))
    with pytest.raises(hlx.SnapshotError):  # GBP/USD is a gap
        fetch(source, FRI, [("fx", "EUR/USD"), ("fx", "GBP/USD")])
    held = source.cache
    assert held.prints[("EURUSD Curncy", "PX_LAST", "")] == {FRI: 1.1}
    assert ("GBPUSD Curncy", "PX_LAST", "") not in held.prints
    assert held.was_asked("GBPUSD Curncy", "PX_LAST", FRI), "it was asked, and had no print"
    assert list(held.dates) == [FRI]


def test_a_failed_fetch_records_nothing(clock):
    clock(FRI)
    flaky = Flaky(after=1)
    for cell, value in terminal(FRI)._reference.items():
        flaky._reference[cell] = value
    source = BloombergSource(transport=flaky)
    with pytest.raises(hlx.SourceError):
        fetch(source, FRI)
    assert len(flaky.requests) >= 2, "the first request was answered before the failure"
    assert source.cache.is_empty


def test_two_fetches_of_a_date_on_one_day_are_recorded_together(clock):
    clock(FRI)  # the date itself: read from reference data
    source = BloombergSource(transport=terminal(FRI))
    fetch(source, FRI, [("discount", "USD")])
    first = dict(source.cache.dates[FRI].reference)
    fetch(source, FRI, [("fx", "USD/KRW")])
    held = source.cache.dates[FRI].reference
    assert first.items() <= held.items() and len(held) > len(first)
    assert fetch(source, FRI, [("discount", "USD"), ("fx", "USD/KRW")]).fx_rate("USD", "KRW") == 1.0


def test_a_later_days_fetch_replaces_what_the_date_held(clock):
    clock(FRI)
    fake = terminal(FRI)
    fake.set_reference(SPOT, "PX_LAST", 1.25)  # the value of the moment
    source = BloombergSource(transport=fake)
    fetch(source, FRI, [("fx", "EUR/USD")])
    assert source.cache.dates[FRI].reference[(SPOT, "PX_LAST", "")] == 1.25
    assert fetch(source, FRI, [("fx", "EUR/USD")]).fx_rate("EUR", "USD") == pytest.approx(1.25)

    clock(MON)  # the next business day: the close is read from history
    fetch(source, FRI, [("fx", "EUR/USD")])
    held = source.cache.dates[FRI]
    assert held.recorded_on == MON
    assert (SPOT, "PX_LAST", "") not in held.reference, "the intraday value is gone"
    assert fetch(source, FRI, [("fx", "EUR/USD")]).fx_rate("EUR", "USD") == pytest.approx(1.0)


def test_fixings_are_recorded_as_a_series_with_the_range_asked(clock):
    clock(MON)
    source = BloombergSource(transport=terminal(FRI))
    report = record(source, FRI, [("fx", "EUR/USD")], fixings_from=D(2025, 11, 17))
    row = source.mapping.fixing("USD-SOFR")
    held = source.cache
    assert held.span(row.security, row.field) == (D(2025, 11, 17), FRI)
    prints = held.prints[(row.security, row.field, "")]
    assert len(prints) == report.fixings[0].prints > 200
    assert D(2026, 6, 15) in prints and D(2026, 6, 14) not in prints  # a Monday, a Sunday
    assert held.was_asked(row.security, row.field, D(2026, 6, 14))
    assert not held.was_asked(row.security, row.field, D(2025, 3, 3))


def test_a_demand_of_fixings_alone_records_no_date(clock):
    clock(MON)
    source = BloombergSource(transport=terminal(FRI))
    market = hlx.MarketContext(FRI).with_data_source(source)
    demand = market.demand_of([("fixing", "USD-SOFR@2026-11-10")])
    assert list(demand.fixings["series"]) == ["USD-SOFR"]
    answer = source.fetch(demand, FRI)
    assert answer.fixings.to_dict()["date"] == [D(2026, 11, 10)]
    assert source.cache.dates == {} and source.cache.prints


# --- switching it off, clearing, pickling -------------------------------------------


def test_record_requires_an_enabled_cache(clock):
    clock(MON)
    source = BloombergSource(transport=terminal(FRI), cache=False)
    fetch(source, FRI)
    assert source.cache is None
    with pytest.raises(ValueError, match="cache=False"):
        record(source, FRI)


def test_a_cleared_recording_holds_only_what_is_fetched_after(clock):
    clock(TUE)
    source = BloombergSource(transport=terminal(FRI, MON))
    fetch(source, FRI)
    source.cache.clear()
    assert source.cache.is_empty
    fetch(source, MON)
    assert list(source.cache.dates) == [MON]


def test_a_pickled_source_carries_its_settings_and_no_recording(clock):
    clock(MON)
    source = BloombergSource(transport=terminal(FRI))
    fetch(source, FRI)
    restored = pickle.loads(pickle.dumps(source))
    assert restored == source
    assert restored.cache.is_empty and not source.cache.is_empty


# --- the mapping travels ------------------------------------------------------------


def test_a_mapping_rebuilds_from_its_documents(tmp_path):
    overlay = tmp_path / "desk.toml"
    overlay.write_text(
        '[strip."USD-SOFR-OIS".pillars]\n5Y = "USOSFR5 BGN Curncy"\n', encoding="utf-8"
    )
    loaded = Mapping.load(overlay)
    assert [name for name, _ in loaded.documents][-1] == str(overlay)
    assert len(loaded.documents) > 1, "the shipped documents and the overlay"
    rebuilt = Mapping.from_documents(loaded.documents)
    assert rebuilt == loaded and rebuilt.documents == loaded.documents
    assert rebuilt.pillar("USD-SOFR-OIS", "5Y").security == "USOSFR5 BGN Curncy"


def test_a_mapping_built_from_rows_has_no_documents(clock):
    built = Mapping(SMALL.rows(), SMALL.recipes())
    assert built.documents == () and SMALL.documents != ()
    clock(MON)
    source = BloombergSource(built, transport=small_terminal(FRI))
    fetch(source, FRI, [("discount", "USD")])
    assert source.cache.mapping is None


# --- no file -----------------------------------------------------------------------


def test_no_recording_writers_are_exposed():
    import importlib

    import helixio_connect

    assert not hasattr(helixio_connect, "export_cache")
    assert not hasattr(importlib.import_module("helixio_connect.record"), "export_cache")
    assert not hasattr(Recording, "save")
    assert not hasattr(Recording, "load")


def test_a_library_number_or_date_type_is_kept_as_the_plain_value(clock):
    class Float64(float):
        pass

    class Stamp(datetime.datetime):
        pass

    clock(FRI)
    fake = terminal(FRI)
    fake.set_reference(SPOT, "PX_LAST", Float64(1.5))
    fake.set_reference(SPOT, "LAST_UPDATE_DT", Stamp(2026, 11, 13, 9, 30))
    source = BloombergSource(transport=fake)
    fetch(source, FRI, [("fx", "EUR/USD")])
    cells = source.cache.dates[FRI].reference
    assert type(cells[(SPOT, "PX_LAST", "")]) is float
    assert type(cells[(SPOT, "LAST_UPDATE_DT", "")]) is datetime.datetime


# --- merging ------------------------------------------------------------------------


def test_recordings_of_different_dates_merge_into_one_that_holds_both(clock):
    clock(TUE)
    one = BloombergSource(transport=terminal(FRI, MON))
    record(one, FRI, [("fx", "EUR/USD")])
    two = BloombergSource(transport=terminal(FRI, MON))
    record(two, MON, [("fx", "EUR/USD")])
    merged = one.cache.merge(two.cache)
    assert sorted(merged.dates) == [FRI, MON]
    row = one.mapping.fixing("USD-SOFR")
    assert merged.span(row.security, row.field)[1] == MON
    assert set(merged.prints[(SPOT, "PX_LAST", "")]) == {FRI, MON}


@pytest.mark.parametrize("close_first", [False, True])
def test_the_same_date_from_two_days_is_the_later_days_in_either_order(clock, close_first):
    clock(FRI)
    fake = terminal(FRI)
    fake.set_reference(SPOT, "PX_LAST", 1.25)
    intraday = BloombergSource(transport=fake)
    fetch(intraday, FRI, [("fx", "EUR/USD")])
    clock(MON)
    close = BloombergSource(transport=terminal(FRI))
    fetch(close, FRI, [("fx", "EUR/USD")])
    first, second = (close, intraday) if close_first else (intraday, close)
    merged = first.cache.merge(second.cache)
    assert merged.dates[FRI].recorded_on == MON
    assert (SPOT, "PX_LAST", "") not in merged.dates[FRI].reference
    rate = merged.prints[(SPOT, "PX_LAST", "")][FRI]
    assert rate == pytest.approx(1.0)


def test_the_same_date_and_day_with_different_keys_answers_both(clock):
    clock(FRI)
    curve = BloombergSource(transport=terminal(FRI))
    fetch(curve, FRI, [("discount", "USD")])
    spot = BloombergSource(transport=terminal(FRI))
    fetch(spot, FRI, [("fx", "USD/KRW")])
    merged = curve.cache.merge(spot.cache)
    assert merged is curve.cache
    curve.transport.requests.clear()
    market = fetch(curve, FRI, [("discount", "USD"), ("fx", "USD/KRW")])
    assert not curve.transport.requests
    assert market.fx_rate("USD", "KRW") == 1.0


def test_a_merge_keeps_its_own_mapping(clock, tmp_path):
    clock(MON)
    overlay = tmp_path / "desk.toml"
    overlay.write_text('[fx]\n"EUR/USD" = "EURUSD Curncy"\n', encoding="utf-8")
    older = BloombergSource(transport=terminal(FRI))
    fetch(older, FRI, [("fx", "EUR/USD")])
    newer = BloombergSource(overlay, transport=terminal(FRI, mapping=Mapping.load(overlay)))
    fetch(newer, FRI, [("fx", "EUR/USD")])
    old, new = older.cache, newer.cache
    assert old.mapping != new.mapping
    assert old.merge(new).mapping == older.mapping.documents


# --- record() -----------------------------------------------------------------------


def test_three_dates_are_recorded_with_the_default_set_and_a_year_of_sofr(clock):
    clock(WED)
    source = BloombergSource(transport=terminal(FRI, MON, TUE))
    report = record(source, [FRI, MON, TUE])
    assert [day.as_of for day in report.dates] == [FRI, MON, TUE]
    assert sorted(source.cache.dates) == [FRI, MON, TUE]
    keys = default_keys(source.mapping)
    assert ("discount", "USD") in keys and ("fx", "EUR/USD") in keys
    assert ("fx", "USD/KRW") not in keys, "the default set is G10"
    for day in report.dates:
        assert ("fx", "EUR/USD") in day.answered and not day.intraday
    (series,) = report.fixings
    assert (series.series, series.start, series.end) == ("USD-SOFR", D(2025, 11, 13), TUE)


def test_a_book_is_recorded_with_everything_its_fetch_asks(clock):
    clock(MON)
    source = BloombergSource(transport=terminal(FRI))
    book = usd_swap_book(FRI)
    report = record(source, FRI, book, fixings=())
    assert report.dates[0].answered and report.fixings == ()
    hlx.set_data_source(source)
    live = book.npv(as_of=FRI)
    source.transport.requests.clear()
    assert usd_swap_book(FRI).npv(as_of=FRI) == live != 0.0
    assert not source.transport.requests


def test_a_date_after_today_is_refused_before_anything_is_asked(clock):
    clock(MON)
    fake = terminal(FRI)
    source = BloombergSource(transport=fake)
    with pytest.raises(ValueError, match="2026-11-17 is after today, 2026-11-16"):
        record(source, [FRI, TUE])
    assert fake.requests == [] and source.cache.is_empty


def test_a_gap_is_reported_and_raises_nothing(clock):
    clock(MON)
    fake = terminal(FRI)
    del fake._history[("USOSFR5 Curncy", "PX_LAST")]
    source = BloombergSource(transport=fake)
    (day,) = record(source, FRI, [("discount", "USD")], fixings=()).dates
    assert day.gaps == (("strip", "USD-SOFR-OIS:5Y"),)
    assert ("strip", "USD-SOFR-OIS:10Y") in day.answered


def test_fx_vols_are_reported_quote_by_quote(clock):
    clock(MON)
    fake = terminal(FRI)
    del fake._history[("EURUSDV3M BGN Curncy", "PX_LAST")]
    (day,) = record(BloombergSource(transport=fake), FRI, [("fx_vol", "EUR/USD")], fixings=()).dates
    assert day.gaps == (("fx_vol", "EUR-USD-FXVOL:3M:ATM"),)
    pillars = Mapping.load().vol_strip("EUR/USD")[1]
    assert {key for _, key in day.answered} == {p.key for p in pillars} - {"EUR-USD-FXVOL:3M:ATM"}


def test_an_unmapped_vol_surface_is_a_gap_under_its_pair(clock):
    clock(MON)
    source = BloombergSource(Mapping([]), transport=terminal(FRI))
    (day,) = record(source, FRI, [("fx_vol", "EUR/USD")], fixings=()).dates
    assert (day.answered, day.gaps) == ((), (("fx_vol", "EUR/USD"),))


def test_a_failed_request_raises_and_the_dates_before_it_stay_recorded(clock):
    clock(TUE)
    fake = terminal(FRI, MON)
    source = BloombergSource(transport=fake)
    record(source, FRI, [("fx", "EUR/USD")], fixings=())
    fake.fail("the link dropped")
    with pytest.raises(hlx.SourceError):
        record(source, MON, [("fx", "EUR/USD")], fixings=())
    assert list(source.cache.dates) == [FRI]


def test_a_date_recorded_on_the_date_itself_is_reported_intraday(clock):
    clock(FRI)
    source = BloombergSource(transport=synthetic_transport(FRI))
    (day,) = record(source, FRI, [("fx", "EUR/USD")], fixings=()).dates
    assert day.intraday
    assert source.cache.recorded()[0].intraday


def test_cached_keys_give_the_same_answers_without_requests(clock):
    clock(MON)
    source = BloombergSource(transport=terminal(FRI))
    live = answers(source, FRI, default_keys(source.mapping))
    source.transport.requests.clear()
    cached = answers(source, FRI, default_keys(source.mapping))
    assert cached == live
    assert not source.transport.requests


def held(recording):
    """Everything a recording holds but the second each date was fetched at,
    which two recordings made in turn need not share."""
    return (
        recording.prints,
        recording.asked,
        recording.undated,
        {
            day: (kept.recorded_on, kept.reference, kept.bulk)
            for day, kept in recording.dates.items()
        },
    )


def test_a_range_of_dates_records_what_each_date_alone_records(clock):
    """Several dates in one `record` read each group of securities once for
    the whole range, and the recording holds what the dates recorded one call
    at a time hold: the same prints, the same requests asked, the same spans."""
    clock(WED)
    days, keys = [FRI, MON, TUE], [("discount", "USD"), ("fx", "EUR/USD"), ("discount", "EUR")]
    at_once, in_turn = terminal(*days), terminal(*days)
    together = BloombergSource(transport=at_once)
    report = record(together, days, keys)
    alone = BloombergSource(transport=in_turn)
    reports = [record(alone, day, keys, fixings=()) for day in days]
    record(alone, days[-1], [], fixings=("USD-SOFR",), fixings_from=D(2025, 11, 13))

    assert [day.answered for day in report.dates] == [r.dates[0].answered for r in reports]
    assert [day.gaps for day in report.dates] == [r.dates[0].gaps for r in reports]
    assert held(together.cache) == held(alone.cache)
    for day in days:
        cached = fetch(together, day, keys)
        assert cached.fx_rate("EUR", "USD") == fetch(alone, day, keys).fx_rate("EUR", "USD")

    histories = [r for r in at_once.requests if hasattr(r, "start")]
    ranged = [r for r in histories if (r.start, r.end) == (FRI, TUE)]
    assert ranged and all(r.start != r.end for r in histories), "no date is asked for alone"
    assert len(at_once.requests) < len(in_turn.requests) / 2


def test_a_read_ahead_reaches_no_further_than_its_budget(clock, monkeypatch):
    """A group of many securities is read fewer days ahead, so no request
    grows with the range; the dates past its reach are read when they come."""
    from helixio_connect.record import _Ahead

    clock(WED)
    monkeypatch.setattr(_Ahead, "POINTS", 1)
    fake = terminal(FRI, MON, TUE)
    source = BloombergSource(transport=fake)
    record(source, [FRI, MON, TUE], [("fx", "EUR/USD")], fixings=())
    spans = [(r.start, r.end) for r in fake.requests if hasattr(r, "start")]
    assert spans == [(FRI, FRI), (MON, MON), (TUE, TUE)]
    whole = BloombergSource(transport=terminal(FRI, MON, TUE))
    record(whole, [FRI, MON, TUE], [("fx", "EUR/USD")], fixings=())
    assert held(source.cache) == held(whole.cache)
