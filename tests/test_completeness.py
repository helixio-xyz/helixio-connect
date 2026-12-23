"""An incomplete answer is refused, and every omission and substitute reported."""

import dataclasses
import multiprocessing
import pickle

import helixio as hlx
import pytest
from support import FRI, MON, TUE, WED, Flaky, fetch, terminal, usd_swap_book
from test_fixed_convexity import demand as futures_demand
from test_fixed_convexity import quoted, strip
from test_fx_vols import filled as vol_terminal
from test_fx_vols import source as vol_source
from test_generic import CONTRACTS, FUTURES, MEETINGS, TODAY
from test_generic import mapping as generic_mapping
from test_generic import terminal as generic_terminal
from test_source import (
    TURKEY,
    carrying,
    credit_source,
    demand,
    reader,
    reading,
    swaps_on,
    with_credit,
)

import helixio_connect.bloomberg.source as source_module
from helixio_connect import (
    BloombergDummySource,
    BloombergSource,
    CustomApiSource,
    FetchReport,
    IncompleteMarketData,
    Mapping,
    QuoteIssue,
    record,
)
from helixio_connect.bloomberg.generic import resolve
from helixio_connect.completeness import Notes

USD = [("discount", "USD")]


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr(source_module, "_today", lambda: TUE)


def without(*securities, days=(MON,)):
    """The synthetic Terminal with no print of `securities`."""
    fake = terminal(*days)
    for cell in [c for c in fake._history if c[0] in securities and c[1] == "PX_LAST"]:
        del fake._history[cell]
    return fake


def refused(source, as_of=MON, keys=USD):
    with pytest.raises(hlx.SourceError) as caught:
        fetch(source, as_of, keys)
    assert isinstance(caught.value.__cause__, IncompleteMarketData)
    return caught.value.__cause__


def keys(issues):
    return [issue.key for issue in issues]


# --- the report and the error -------------------------------------------------


def test_a_report_is_immutable_and_splits_its_issues():
    out = QuoteIssue("strip", "A:5Y", "A5 Curncy", "omitted", "returned no value")
    used = QuoteIssue("strip", "B:1D", None, "substituted", "uses its earlier print")
    report = FetchReport(MON, (out, used))
    assert (report.omitted, report.substituted, report.complete) == ((out,), (used,), False)
    assert FetchReport(MON, (used,)).complete and FetchReport(MON).complete
    assert (str(out), str(used)) == (
        "A:5Y (A5 Curncy) returned no value",
        "B:1D uses its earlier print",
    )
    for value, name in ((out, "key"), (report, "issues")):
        with pytest.raises(dataclasses.FrozenInstanceError):
            setattr(value, name, None)


def test_the_error_names_what_is_missing_and_the_setting_and_pickles():
    issues = tuple(
        QuoteIssue("strip", f"A:{n}Y", None, "omitted", "returned no value") for n in range(1, 14)
    )
    error = IncompleteMarketData(FetchReport(MON, issues))
    assert "A:10Y returned no value; and 3 more in the report" in str(error)
    assert "A:11Y" not in str(error) and 'incomplete="warn"' in str(error)
    again = pickle.loads(pickle.dumps(error))
    assert again.report == error.report and str(again) == str(error)


# --- refusing -----------------------------------------------------------------


def test_a_missing_point_is_refused_and_leaves_no_price():
    fake = without("USOSFR5 Curncy")
    source, book = BloombergSource(transport=fake), usd_swap_book(MON)
    with pytest.raises(hlx.SourceError) as caught:
        book.attach_market(hlx.MarketContext(MON).with_data_source(source))
    assert "USD-SOFR-OIS:5Y (USOSFR5 Curncy) has no print on 2026-11-16" in str(caught.value)
    sent = len(fake.requests)
    with pytest.raises(hlx.SourceError):
        book.npv()
    assert len(fake.requests) == sent, "what was returned is cached"


def test_a_missing_point_past_the_trades_maturity_is_refused_too():
    cause = refused(BloombergSource(transport=without("USOSFR50 Curncy")), keys=usd_swap_book(MON))
    assert keys(cause.report.omitted) == ["USD-SOFR-OIS:50Y"]


def test_one_error_covers_every_strip():
    source = BloombergSource(
        transport=without("USOSFR5 Curncy", "USOSFR7 Curncy", "USSOSR2 Curncy")
    )
    cause = refused(source)
    assert set(keys(cause.report.omitted)) == {
        "USD-SOFR-OIS:5Y",
        "USD-SOFR-OIS:7Y",
        "USD-SOFR-MeetingOIS:#2",
    }
    assert source.last_report is cause.report


def test_a_wholly_missing_strip_stays_a_gap_unless_another_is_partial():
    whole = without("SOFRRATE Index")
    source = BloombergSource(transport=whole)
    with pytest.raises(hlx.SnapshotError) as caught:
        fetch(source, MON, USD)
    assert caught.value.gaps.to_dict()["key"] == ["USD USD-SOFR-DEPO"]
    assert not source.last_report.complete
    both = refused(BloombergSource(transport=without("SOFRRATE Index", "USOSFR5 Curncy")))
    assert {"USD-SOFR-DEPO:1D", "USD-SOFR-OIS:5Y"} <= set(keys(both.report.omitted))


def test_a_refusal_is_repeated_from_the_cache_and_a_refresh_asks_again():
    fake = without("USOSFR5 Curncy")
    source = BloombergSource(transport=fake)
    first = refused(source)
    sent = len(fake.requests)
    assert refused(source).report == first.report and len(fake.requests) == sent
    asked = demand(BloombergSource(transport=terminal(MON)), USD)
    with pytest.raises(IncompleteMarketData):
        source.refresh(asked, MON)
    assert len(fake.requests) > sent
    fake.set_history("USOSFR5 Curncy", "PX_LAST", MON, 3.9)
    source.refresh(asked, MON)
    assert source.last_report == FetchReport(MON)


def test_accepting_partial_answers_logs_and_reports_them(caplog):
    source = BloombergSource(transport=without("USOSFR5 Curncy"), incomplete="warn")
    with caplog.at_level("WARNING"):
        assert fetch(source, MON, USD).has("discount", "USD")
    assert "security USOSFR5 Curncy has no print on 2026-11-16; USD-SOFR-OIS:5Y is left out" in (
        caplog.text
    )
    assert source.last_report.omitted == (
        QuoteIssue(
            "strip", "USD-SOFR-OIS:5Y", "USOSFR5 Curncy", "omitted", "has no print on 2026-11-16"
        ),
    )


def test_a_complete_fetch_reports_nothing():
    source = BloombergSource(transport=terminal(MON))
    assert source.last_report is None
    fetch(source, MON, USD)
    assert source.last_report == FetchReport(MON) and source.last_report.complete


def test_a_failed_request_leaves_no_report():
    fake = Flaky(after=1000)
    fake._history, fake._reference = terminal(MON)._history, terminal(MON)._reference
    source = BloombergSource(transport=fake, cache=False)
    fetch(source, MON, USD)
    assert source.last_report is not None
    fake.after = 0
    with pytest.raises(hlx.SourceError) as caught:
        fetch(source, MON, USD)
    assert not isinstance(caught.value.__cause__, IncompleteMarketData)
    assert source.last_report is None


# --- the setting --------------------------------------------------------------


@pytest.mark.parametrize(
    "build",
    [
        BloombergSource,
        BloombergDummySource,
        lambda **kw: CustomApiSource(
            "http://127.0.0.1:9", Mapping.from_toml(strip(), "d.toml"), **kw
        ),
    ],
)
def test_every_source_takes_the_setting(build):
    assert build().incomplete == "raise"
    accepting = build(incomplete="warn")
    assert accepting != build() and pickle.loads(pickle.dumps(accepting)) == accepting
    with pytest.raises(ValueError, match=r"'raise', 'warn'.*'ignore'"):
        build(incomplete="ignore")


def _in_worker(source):
    try:
        fetch(source, MON, USD)
    except hlx.SourceError as error:
        return str(error.__cause__)
    return "answered"


def test_a_worker_refuses_too():
    source = BloombergSource(transport=without("USOSFR5 Curncy"))
    refused(source)
    assert pickle.loads(pickle.dumps(source)).last_report is None
    with multiprocessing.get_context("spawn").Pool(1) as pool:
        assert "USD-SOFR-OIS:5Y" in pool.apply(_in_worker, (source,))


# --- each family --------------------------------------------------------------


def test_a_missing_credit_tenor_is_refused():
    fake = with_credit(MON)
    del fake._history[("TURK7 Curncy", "UPFRONT_LAST")]
    cause = refused(credit_source(fake), keys=[("credit", TURKEY)])
    assert [(i.family, i.key) for i in cause.report.omitted] == [("credit", f"{TURKEY}:7Y")]


def test_a_missing_vol_quote_is_refused():
    source = vol_source(vol_terminal(MON, omit={("1M", "10RR")}))
    cause = refused(source, keys=[("fx_vol", "EUR/USD")])
    (issue,) = cause.report.omitted
    assert (issue.family, issue.security) == ("fx_vol", "EURUSD10R1M BGN Curncy")


def test_points_without_a_spot_are_reported():
    held = Mapping.from_toml(
        """
        [[strip]]
        template = "EUR-USD-FXSWAP"
        locator = "3M"
        security = "EUR3M Curncy"
        quote = "points"
        pair = "EUR/USD"
        scale = 1.0
        divisor = 10000
        """,
        "points.toml",
    )
    fake = terminal(MON)
    fake._history = {("EUR3M Curncy", "PX_LAST"): {MON: 40.0}}
    source = BloombergSource(held, transport=fake)
    source.fetch(_Demand("EUR-USD-FXSWAP"), MON)
    assert "has no EUR/USD spot for its points" in {i.reason for i in source.last_report.omitted}


def test_an_unmapped_key_and_a_missing_fixing_are_reported():
    source = BloombergSource(Mapping.from_toml(strip(), "d.toml"), transport=terminal(MON))
    source.fetch(_Demand("USD-SOFR-OIS", fixings=[("USD-SOFR", FRI)]), MON)
    assert [(i.family, i.key, i.reason) for i in source.last_report.omitted] == [
        ("strip", "USD-SOFR-OIS", "has no mapping"),
        ("fixing", "USD-SOFR@2026-11-13", "has no mapping"),
    ]


class _Demand:
    """A demand for one strip template and some fixings, and nothing else."""

    fx = equity_spots = future_prices = bond_quotes = credit = fx_vols = ()

    def __init__(self, template, fixings=()):
        self.strips = {"template": [template]}
        self.fixings = {
            "series": [series for series, _ in fixings],
            "date": [date for _, date in fixings],
        }


# --- generic strips -----------------------------------------------------------


def generic(fake, held, templates=(MEETINGS, FUTURES)):
    notes = Notes()
    resolve(fake, held, list(templates), TODAY, TODAY, notes)
    return notes


def test_a_missing_meeting_makes_its_strip_partial():
    fake = generic_terminal()
    del fake._reference[("USSOSR2 Curncy", "PX_LAST")]
    notes = generic(fake, generic_mapping(), [MEETINGS])
    assert notes.partial and keys(notes.issues) == [f"{MEETINGS}:#2"]


def test_a_short_futures_strip_is_partial_and_gives_both_counts():
    fake = generic_terminal()
    for n in (12, 13):
        del fake._reference[(f"SFR{n} Comdty", "PX_LAST")]
    notes = generic(fake, generic_mapping(meetings=6))
    omitted = [i for i in notes.issues if i.kind == "omitted"]
    assert notes.partial and keys(omitted) == [f"{FUTURES}:#12", f"{FUTURES}:#13", FUTURES]
    assert str(omitted[-1]) == f"{FUTURES} is answered with 7 of its 9 contracts"


def test_a_mapping_with_too_few_generics_is_named_as_the_cause():
    notes = generic(generic_terminal(), generic_mapping(meetings=6, count=14))
    assert notes.partial and "; the mapping has generics for" in notes.issues[-1].reason


def test_generics_outside_the_contracts_wanted_are_not_reported():
    fake = generic_terminal()
    for n in (1, 16):  # before the meetings end, and past the count
        for name in ("PX_LAST", "INT_RATE_FUT_START_DT"):
            del fake._reference[(f"SFR{n} Comdty", name)]
    notes = generic(fake, generic_mapping(meetings=6))
    assert not notes.partial and not [i for i in notes.issues if i.kind == "omitted"]


def test_an_undated_generic_that_could_start_the_strip_makes_it_partial():
    baseline = resolve(
        generic_terminal(), generic_mapping(meetings=6), [MEETINGS, FUTURES], TODAY, TODAY
    )
    first = next(entries[0][0] for name, _, entries in baseline if name == FUTURES)
    n = 1 + [f"{y}-{m:02d}" for y, m in CONTRACTS].index(first)
    fake = generic_terminal()
    del fake._reference[(f"SFR{n} Comdty", "INT_RATE_FUT_START_DT")]
    notes = generic(fake, generic_mapping(meetings=6, count=2))
    assert notes.partial and f"{FUTURES}:#{n}" in keys(notes.issues)


# --- substitutes --------------------------------------------------------------


def test_a_carried_deposit_is_reported_and_not_refused(monkeypatch):
    fake = swaps_on(TUE).set_history("SOFRRATE Index", "PX_LAST", MON, 4.31)
    source = BloombergSource(carrying(3), transport=fake)
    monkeypatch.setattr(source_module, "_today", lambda: WED)
    source.fetch(demand(source, USD, TUE), TUE)
    (issue,) = source.last_report.issues
    assert (issue.kind, issue.key) == ("substituted", "USD-SOFR-DEPO:1D")
    assert issue.reason == "uses its earlier print of 2026-11-16" and source.last_report.complete


def test_a_zero_convexity_adjustment_is_reported_on_every_fetch():
    source = BloombergSource(
        Mapping.from_toml(strip(), "d.toml"), transport=quoted("2027-06", "2027-09")
    )
    for _ in range(2):
        source.fetch(futures_demand(), MON)
        assert [str(i).split(") ")[1] for i in source.last_report.substituted] == [
            "uses a convexity adjustment of zero"
        ] * 2
        assert source.last_report.complete


def test_a_modelled_convexity_adjustment_is_reported_without_its_size(caplog):
    with caplog.at_level("WARNING"):
        generic_notes = generic(generic_terminal(), generic_mapping(meetings=6))
    modelled = [i for i in generic_notes.issues if i.kind == "substituted"]
    assert modelled and not generic_notes.partial
    assert all(i.reason.startswith("uses a modelled convexity") for i in modelled)
    assert "bp" in caplog.text and not any("bp" in i.reason for i in modelled)
    fixed = BloombergSource(
        Mapping.from_toml(
            strip("convexity_model = { sigma = 0.02, mean_reversion = 0.05 }"), "d.toml"
        ),
        transport=quoted("2027-06", "2027-09"),
    )
    fixed.fetch(futures_demand(), MON)
    assert {i.reason for i in fixed.last_report.substituted} == {
        "uses a modelled convexity adjustment"
    }


def test_an_assumed_credit_coupon_is_reported():
    fake = reading(MON)
    del fake._reference[("TURK1 Curncy", "SW_SPREAD")]
    source = reader(fake)
    source.fetch(demand(source, [("credit", TURKEY)]), MON)
    assert [(i.key, i.reason) for i in source.last_report.substituted] == [
        (TURKEY, "uses an assumed running coupon")
    ]


# --- recording ----------------------------------------------------------------


def test_record_keeps_a_partial_date_and_goes_on():
    fake = terminal(FRI, MON, TUE)
    del fake._history[("USOSFR5 Curncy", "PX_LAST")][MON]
    source = BloombergSource(transport=fake)
    report = record(source, [FRI, MON, TUE], keys=USD, fixings=())
    assert [held.as_of for held in report.dates] == [FRI, MON, TUE]
    assert [held.gaps for held in report.dates] == [(), (("strip", "USD-SOFR-OIS:5Y"),), ()]
