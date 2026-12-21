"""Generic pillars on the fake transport: the n-th meeting and the n-th contract
resolved to a dated window and a contract month when they are fetched.

Use synthetic rates and biases on calendar-based windows.
"""

import datetime

import helixio as hlx
import pytest

from helixio_connect import FakeTransport, Mapping
from helixio_connect.bloomberg import generic as generic_module
from helixio_connect.bloomberg.generic import resolve

D = datetime.date
TODAY = D(2026, 11, 18)
MEETINGS, FUTURES = "USD-SOFR-MeetingOIS", "USD-SOFR-3M-FUT"

#: Each FOMC generic: its decision date, the next decision date, its rate in percent.
FOMC = [
    (D(2026, 12, 9), D(2027, 1, 27), 3.0),
    (D(2027, 1, 27), D(2027, 3, 17), 3.1),
    (D(2027, 3, 17), D(2027, 4, 28), 3.2),
    (D(2027, 4, 28), D(2027, 6, 9), 3.3),
    (D(2027, 6, 9), D(2027, 7, 28), 3.4),
    (D(2027, 7, 28), D(2027, 9, 15), 3.5),
    # The Fed's revised 2027 schedule (12 November 2026): no decision on
    # 27 October, the next on 17 November. helixio's seed agrees from 0.0.13.
    (D(2027, 9, 15), D(2027, 11, 17), 3.6),
]

#: The contracts the sixteen generics name on that day: SEP26 first.
CONTRACTS = [
    (2026 + (8 + 3 * i) // 12, (8 + 3 * i) % 12 + 1) for i in range(16)
]  # (2026, 9), (2026, 12), (2027, 3), ...
MONTH_CODES = "FGHJKMNQUVXZ"
#: Synthetic convexity bias by contract month, in basis points.
BIAS = {(2027, 9): 0.5, (2027, 12): 1.0, (2028, 3): 1.5, (2028, 6): 2.0, (2028, 9): 2.5}


def mapping(meetings=7, count=9, model="convexity_model = { sigma = 0.02, mean_reversion = 0.05 }"):
    lines = [
        f'[strip."{MEETINGS}"]',
        "scale = 0.01",
        'bank = "FED"',
        'start_field = "SW_EFF_DT"',
        'end_field = "MATURITY"',
        f'[strip."{MEETINGS}".generics]',
        *[f'{n} = "USSOSR{n} Curncy"' for n in range(1, meetings + 1)],
        f'[strip."{FUTURES}"]',
        "scale = 1",
        'contract_field = "FUT_CUR_GEN_TICKER"',
        'start_field = "INT_RATE_FUT_START_DT"',
        'end_field = "INT_RATE_FUT_END_DT"',
        f"count = {count}",
        f'follows = "{MEETINGS}"',
        'convexity_field = "CONVEXITY_BIAS_BASIS_POINTS"',
        model,
        f'[strip."{FUTURES}".generics]',
        *[f'{n} = "SFR{n} Comdty"' for n in range(1, 17)],
    ]
    return Mapping.from_toml("\n".join(lines) + "\n", "generic.toml")


def ticker(year, month):
    return f"SFR{MONTH_CODES[month - 1]}{year % 100}"


def price(i):
    return 96.0 - 0.05 * i


def terminal(day=TODAY, bias=BIAS):
    """Invented observations on `day`: seven meeting generics, sixteen
    futures generics, and a convexity bias on some named contracts."""
    fake = FakeTransport()
    for n, (decision, following, rate) in enumerate(FOMC, start=1):
        security = f"USSOSR{n} Curncy"
        fake.quote(security, rate, day)
        fake.set_reference(security, "SW_EFF_DT", decision)
        fake.set_reference(security, "MATURITY", following)
    template = hlx.templates.get(FUTURES)
    for i, (year, month) in enumerate(CONTRACTS):
        security = f"SFR{i + 1} Comdty"
        start, end = template.reference_period(year, month)
        fake.quote(security, price(i), day)
        fake.set_reference(security, "FUT_CUR_GEN_TICKER", ticker(year, month))
        fake.set_reference(security, "INT_RATE_FUT_START_DT", start)
        fake.set_reference(security, "INT_RATE_FUT_END_DT", end)
        if (year, month) in bias:
            fake.set_reference(
                f"{ticker(year, month)} Comdty", "CONVEXITY_BIAS_BASIS_POINTS", bias[(year, month)]
            )
    return fake


def answered(fake, held, templates=(MEETINGS, FUTURES), as_of=TODAY, today=TODAY):
    return {
        t: (observed, entries)
        for t, observed, entries in resolve(fake, held, list(templates), as_of, today)
    }


# --- meetings -------------------------------------------------------------------


def test_a_meeting_generic_is_answered_as_the_window_its_decisions_open():
    observed, entries = answered(terminal(), mapping(meetings=6), [MEETINGS])[MEETINGS]
    assert observed == TODAY
    # Bloomberg's decision dates, each moved to the day the rate moves.
    assert [locator for locator, _ in entries] == [
        "2026-12-10 - 2027-01-28",
        "2027-01-28 - 2027-03-18",
        "2027-03-18 - 2027-04-29",
        "2027-04-29 - 2027-06-10",
        "2027-06-10 - 2027-07-29",
        "2027-07-29 - 2027-09-16",
    ]
    assert entries[0][1] == pytest.approx(0.03, abs=1e-12)
    # helixio reads each as a window on the meeting template.
    assert all(hlx.curves.locator(locator) for locator, _ in entries)


def test_bloombergs_meeting_date_is_followed_where_the_seed_differs():
    # Bloomberg dates the meeting after 15 September 2027 on 3 November, a day
    # helixio's seed does not hold: the window is Bloomberg's.
    seeded = hlx.dates.MeetingSchedule.seeded("FED").decisions()
    assert D(2027, 11, 3) not in seeded and D(2027, 11, 17) in seeded
    fake = terminal()
    fake.set_reference("USSOSR7 Curncy", "MATURITY", D(2027, 11, 3))
    _, entries = answered(fake, mapping(meetings=7), [MEETINGS])[MEETINGS]
    assert entries[6][0] == "2027-09-16 - 2027-11-04"


def test_a_meeting_generic_without_both_dates_or_a_value_is_left_out(caplog):
    fake = terminal()
    del fake._reference[("USSOSR3 Curncy", "MATURITY")]
    del fake._reference[("USSOSR5 Curncy", "SW_EFF_DT")]
    del fake._reference[("USSOSR6 Curncy", "PX_LAST")]
    with caplog.at_level("WARNING"):
        _, entries = answered(fake, mapping(meetings=6), [MEETINGS])[MEETINGS]
    assert [locator[:10] for locator, _ in entries] == ["2026-12-10", "2027-01-28", "2027-04-29"]
    for security, field in (
        ("USSOSR3", "MATURITY"),
        ("USSOSR5", "SW_EFF_DT"),
        ("USSOSR6", "value"),
    ):
        assert any(security in line and field in line for line in caplog.messages), security
    # No date is filled from the generic beside it or from the seeded schedule.
    assert "2027-03-18 - 2027-04-29" not in [locator for locator, _ in entries]


def test_a_value_updated_after_the_date_asked_is_left_out(caplog):
    fake = terminal().set_reference(
        "USSOSR2 Curncy", "LAST_UPDATE_DT", TODAY + datetime.timedelta(1)
    )
    with caplog.at_level("WARNING"):
        _, entries = answered(fake, mapping(meetings=3), [MEETINGS])[MEETINGS]
    assert len(entries) == 2 and "USSOSR2 Curncy" in caplog.text


def test_the_meeting_strip_is_one_request():
    fake = terminal()
    answered(fake, mapping(meetings=6), [MEETINGS])
    (request,) = fake.requests
    assert set(request.fields) == {"PX_LAST", "LAST_UPDATE_DT", "SW_EFF_DT", "MATURITY"}
    assert len(request.securities) == 6


# --- futures --------------------------------------------------------------------


def test_the_futures_strip_starts_where_the_meetings_end_and_takes_its_count():
    strips = answered(terminal(), mapping(meetings=6))
    observed, entries = strips[FUTURES]
    assert observed == TODAY
    # Six windows end on 2027-09-16. SEP27's accrual starts on 2027-09-15, a
    # day before, so it would overlap the last window: DEC27 is the first
    # contract starting on or after the handover, and nine follow.
    assert [month for month, _, _ in entries] == [
        "2027-12", "2028-03", "2028-06", "2028-09", "2028-12",
        "2029-03", "2029-06", "2029-09", "2029-12",
    ]  # fmt: skip
    assert entries[0][1] == price(5)
    assert all(hlx.curves.locator(month) for month, _, _ in entries)


def test_each_future_is_answered_with_bloombergs_convexity_adjustment():
    _, entries = answered(terminal(), mapping(meetings=6))[FUTURES]
    by_month = {month: convexity for month, _, convexity in entries}
    assert by_month["2027-12"] == pytest.approx(0.0001, abs=1e-15)
    assert by_month["2028-09"] == pytest.approx(0.00025, abs=1e-15)


def test_a_future_bloomberg_has_no_adjustment_for_takes_the_stated_model(caplog):
    with caplog.at_level("WARNING"):
        _, entries = answered(terminal(), mapping(meetings=6))[FUTURES]
    month, traded, convexity = entries[-1]  # DEC29: the fake holds no bias for it
    start, end = hlx.templates.get(FUTURES).reference_period(2029, 12)
    expected = hlx.rates.hull_white_convexity_bias(
        traded, (start - TODAY).days / 365.0, (end - TODAY).days / 365.0, 0.02, 0.05
    )
    assert month == "2029-12" and convexity == pytest.approx(expected, abs=1e-15)
    assert convexity > 0
    assert "SFRZ29 Comdty" in caplog.text and "Hull-White" in caplog.text


def test_shipped_futures_omit_missing_adjustments_unless_an_overlay_opts_in(caplog, tmp_path):
    with caplog.at_level("WARNING"):
        _, entries = answered(terminal(), Mapping.load())[FUTURES]
    # Only the four contracts of the strip Bloomberg reports a bias for are answered.
    assert [month for month, _, _ in entries] == ["2027-12", "2028-03", "2028-06", "2028-09"]
    assert all(convexity > 0.0 for _, _, convexity in entries)
    assert "no convexity adjustment" in caplog.text and "5 are missing" in caplog.text

    overlay = tmp_path / "synthetic.toml"
    overlay.write_text(
        f'[strip."{FUTURES}"]\nconvexity_model = {{ sigma = 0.02, mean_reversion = 0.05 }}\n',
        encoding="utf-8",
    )
    _, modelled = answered(terminal(), Mapping.load(overlay))[FUTURES]
    assert len(modelled) == 9
    assert modelled[:4] == entries
    assert all(adjustment > 0 for _, _, adjustment in modelled[4:])


def test_a_short_chain_answers_what_it_has_and_logs_the_rest(caplog):
    fake = terminal()
    for n in (12, 13):  # JUN29 and SEP29 return no price
        del fake._reference[(f"SFR{n} Comdty", "PX_LAST")]
    with caplog.at_level("WARNING"):
        _, entries = answered(fake, mapping(meetings=6))[FUTURES]
    assert len(entries) == 7 and entries[-1][0] == "2029-12"
    assert "2 are missing" in caplog.text


def test_with_no_meeting_window_answered_the_strip_starts_at_the_first_generic():
    _, entries = answered(terminal(), mapping(count=2), [FUTURES])[FUTURES]
    assert [month for month, _, _ in entries] == ["2026-09", "2026-12"]


def test_the_named_contracts_are_asked_once_for_their_adjustments():
    fake = terminal()
    answered(fake, mapping(meetings=6), [FUTURES])
    generics, named = fake.requests
    assert all(s.startswith("SFR") and s[3].isdigit() for s in generics.securities)
    assert named.fields == ("CONVEXITY_BIAS_BASIS_POINTS",)
    assert named.securities[0] == "SFRU26 Comdty" and len(named.securities) == 9


# --- a past date ----------------------------------------------------------------

PAST = D(2026, 10, 5)  # before the 28 October decision, which has passed by TODAY


def with_history(fake, day):
    """`fake` also holding each generic's print on `day`, distinct from today's."""
    for n in range(1, 8):
        fake.set_history(f"USSOSR{n} Curncy", "PX_LAST", day, 3.0 + 0.1 * n)
    for n in range(1, 17):
        fake.set_history(f"SFR{n} Comdty", "PX_LAST", day, 96.5 - 0.01 * n)
    return fake


def test_a_past_date_places_each_generic_on_the_meeting_it_was_then():
    fake = with_history(terminal(), PAST)
    observed, entries = answered(fake, mapping(meetings=3), [MEETINGS], as_of=PAST)[MEETINGS]
    assert observed == PAST
    # On 5 October the 1st meeting was 28 October: a decision now past, dated
    # from helixio's seed. The 2nd was 9 December, which Bloomberg still reports.
    assert [locator for locator, _ in entries] == [
        "2026-10-29 - 2026-12-10",
        "2026-12-10 - 2027-01-28",
        "2027-01-28 - 2027-03-18",
    ]
    # The value is that day's print, not today's.
    assert entries[0][1] == pytest.approx(0.031, abs=1e-12)


def test_on_a_decision_day_the_first_generic_is_still_that_days_meeting():
    # Bloomberg rolls a meeting generic the day after its decision: on
    # 28 October 2026 USSOSR1 was still the 28 October meeting.
    decision_day = D(2026, 10, 28)
    fake = with_history(terminal(), decision_day)
    _, entries = answered(fake, mapping(meetings=2), [MEETINGS], as_of=decision_day)[MEETINGS]
    assert [locator for locator, _ in entries] == [
        "2026-10-29 - 2026-12-10",
        "2026-12-10 - 2027-01-28",
    ]
    # The day after, it is the December meeting.
    after = D(2026, 10, 29)
    fake = with_history(terminal(), after)
    _, entries = answered(fake, mapping(meetings=2), [MEETINGS], as_of=after)[MEETINGS]
    assert entries[0][0] == "2026-12-10 - 2027-01-28"


def test_a_past_date_places_each_future_on_the_contract_it_was_then():
    fake = with_history(terminal(), PAST)
    strips = answered(fake, mapping(meetings=3, count=2), as_of=PAST)
    observed, entries = strips[FUTURES]
    assert observed == PAST
    # Three windows end on 2027-03-18; MAR27's accrual starts on 2027-03-17, a
    # day before, so JUN27, then the 4th contract alive on that day, is the first.
    assert [month for month, _, _ in entries] == ["2027-06", "2027-09"]
    assert entries[0][1] == pytest.approx(96.5 - 0.04, abs=1e-12)


def test_a_date_the_seeded_schedule_does_not_reach_leaves_the_meetings_out(caplog):
    early = D(2024, 6, 3)  # before helixio's seed, which starts in 2025
    fake = with_history(terminal(), early)
    with caplog.at_level("WARNING"):
        strips = answered(fake, mapping(meetings=3), [MEETINGS], as_of=early)
    assert MEETINGS not in strips
    assert "cannot be established" in caplog.text and "2024-06-03" in caplog.text


def test_a_generic_with_no_print_on_the_past_date_is_left_out(caplog):
    fake = with_history(terminal(), PAST)
    del fake._history[("USSOSR2 Curncy", "PX_LAST")][PAST]
    with caplog.at_level("WARNING"):
        _, entries = answered(fake, mapping(meetings=3), [MEETINGS], as_of=PAST)[MEETINGS]
    assert len(entries) == 2 and "USSOSR2 Curncy" in caplog.text


# --- other banks, and meeting dates that are effective dates -------------------------

#: Two synthetic generics for each bank.
#: The ECB series reports the days decisions take effect (the 17 December
#: decision takes effect on 23 December); the BoE series the decision days,
#: which for the BoE are the same days.
ECB = [(D(2026, 12, 23), D(2027, 2, 10), 2.0), (D(2027, 2, 10), D(2027, 3, 24), 2.1)]
BOE = [(D(2026, 12, 17), D(2027, 2, 4), 4.0), (D(2027, 2, 4), D(2027, 3, 18), 4.1)]


def meeting_mapping(template, bank, prefix, dates=None, meetings=2, roll_days=None):
    lines = [
        f'[strip."{template}"]',
        "scale = 0.01",
        f'bank = "{bank}"',
        *([f'dates = "{dates}"'] if dates else []),
        *([f"roll_days = {roll_days}"] if roll_days is not None else []),
        'start_field = "SW_EFF_DT"',
        'end_field = "MATURITY"',
        f'[strip."{template}".generics]',
        *[f'{n} = "{prefix}{n}A Curncy"' for n in range(1, meetings + 1)],
    ]
    return Mapping.from_toml("\n".join(lines) + "\n", "generic.toml")


def meeting_terminal(prefix, meetings, day=TODAY):
    fake = FakeTransport()
    for n, (start, end, rate) in enumerate(meetings, start=1):
        security = f"{prefix}{n}A Curncy"
        fake.quote(security, rate, day)
        fake.set_reference(security, "SW_EFF_DT", start)
        fake.set_reference(security, "MATURITY", end)
    return fake


def test_an_effective_dated_strip_answers_bloombergs_dates_as_they_stand():
    held = meeting_mapping("EUR-ESTR-MeetingOIS", "ECB", "EESF", dates="effective")
    _, entries = answered(meeting_terminal("EESF", ECB), held, ["EUR-ESTR-MeetingOIS"])[
        "EUR-ESTR-MeetingOIS"
    ]
    assert [locator for locator, _ in entries] == [
        "2026-12-23 - 2027-02-10",
        "2027-02-10 - 2027-03-24",
    ]
    assert entries[0][1] == pytest.approx(0.02, abs=1e-12)


def test_the_same_dates_read_as_decisions_move_by_the_banks_rule():
    # 23 December 2026 is a Wednesday: helixio's ECB rule puts a Wednesday
    # decision into effect a week later. That is why the ECB strip says
    # `effective`.
    held = meeting_mapping("EUR-ESTR-MeetingOIS", "ECB", "EESF")
    _, entries = answered(meeting_terminal("EESF", ECB), held, ["EUR-ESTR-MeetingOIS"])[
        "EUR-ESTR-MeetingOIS"
    ]
    assert entries[0][0] == "2026-12-30 - 2027-02-17"


def test_a_boe_decision_takes_effect_the_day_it_is_announced():
    held = meeting_mapping("GBP-SONIA-MeetingOIS", "BOE", "GPSF")
    _, entries = answered(meeting_terminal("GPSF", BOE), held, ["GBP-SONIA-MeetingOIS"])[
        "GBP-SONIA-MeetingOIS"
    ]
    assert [locator for locator, _ in entries] == [
        "2026-12-17 - 2027-02-04",
        "2027-02-04 - 2027-03-18",
    ]
    assert entries[0][1] == pytest.approx(0.04, abs=1e-12)


def ecb_past(as_of, roll_days=1):
    fake = meeting_terminal("EESF", ECB)
    fake.set_history("EESF1A Curncy", "PX_LAST", as_of, 2.43)
    fake.set_history("EESF2A Curncy", "PX_LAST", as_of, 2.6)
    held = meeting_mapping(
        "EUR-ESTR-MeetingOIS", "ECB", "EESF", dates="effective", roll_days=roll_days
    )
    return answered(fake, held, ["EUR-ESTR-MeetingOIS"], as_of=as_of)["EUR-ESTR-MeetingOIS"]


def test_a_past_date_on_an_effective_dated_strip_uses_the_seed_as_effective_dates():
    # Bloomberg's ECB generics still refer to a meeting on the business day
    # after its decision: on Friday 30 October 2026 the 1st was the 29 October
    # meeting, whose rate took effect on 4 November.
    after = D(2026, 10, 30)
    observed, entries = ecb_past(after)
    assert observed == after
    assert [locator for locator, _ in entries] == [
        "2026-11-04 - 2026-12-23",
        "2026-12-23 - 2027-02-10",
    ]
    assert entries[0][1] == pytest.approx(0.0243, abs=1e-12)


def test_an_ecb_generic_moves_on_the_second_business_day_after_the_decision():
    # On Monday 2 November the 1st generic was already the December meeting,
    # though the October decision took effect only on the Wednesday.
    _, entries = ecb_past(D(2026, 11, 2))
    assert entries[0][0] == "2026-12-23 - 2027-02-10"
    # With no roll lag the generic would have moved on the Friday already.
    _, entries = ecb_past(D(2026, 10, 30), roll_days=0)
    assert entries[0][0] == "2026-12-23 - 2027-02-10"


def test_the_module_logs_under_its_own_name():
    assert generic_module.log.name == "helixio_connect.bloomberg.generic"


# --- no cache: what a generic is, is asked on every fetch ----------------------------


def test_what_a_generic_is_now_is_asked_of_bloomberg_on_every_fetch():
    """A source keeps nothing between fetches: after the front contract
    expires, the strip names the contracts Bloomberg reports then."""
    from helixio_connect import BloombergSource

    held = mapping(meetings=1, count=3)
    fake = terminal()
    source = BloombergSource(held, transport=fake)
    before = resolve(source.transport, held, [FUTURES], TODAY, TODAY)[0][2]
    assert [entry[0] for entry in before] == ["2026-09", "2026-12", "2027-03"]
    # The front contract expires: every generic now names the next contract.
    template = hlx.templates.get(FUTURES)
    for i, (year, month) in enumerate(CONTRACTS[1:]):
        security = f"SFR{i + 1} Comdty"
        start, end = template.reference_period(year, month)
        fake.set_reference(security, "FUT_CUR_GEN_TICKER", ticker(year, month))
        fake.set_reference(security, "INT_RATE_FUT_START_DT", start)
        fake.set_reference(security, "INT_RATE_FUT_END_DT", end)
    after = resolve(source.transport, held, [FUTURES], TODAY, TODAY)[0][2]
    assert [entry[0] for entry in after] == ["2026-12", "2027-03", "2027-06"]
