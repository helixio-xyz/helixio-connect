"""Venue histories: normalising, repeats, revisions and what is missing. All
records are invented."""

import datetime
import itertools
import pathlib
import pickle
import re
from decimal import Decimal

import pytest

from helixio_connect import (
    Allocation,
    EventFields,
    EventKey,
    HistoryPage,
    HistoryRead,
    VenueEvent,
    VenueHistory,
    VenueHistoryError,
)

START = datetime.datetime(2026, 12, 23, tzinfo=datetime.UTC)
HOUR = datetime.timedelta(hours=1)
END = START + 24 * HOUR


def funding(id_, hour, amount="1", **given):
    return VenueEvent(
        id=id_,
        kind="funding",
        time=START + hour * HOUR,
        amount=Decimal(amount),
        **{"subaccount": "main", "instrument": "SYN", **given},
    )


def read(*pages, asked=0, start=START, end=END, subaccount=None, kind="funding"):
    """A read of `pages`, each a `HistoryPage` or a list of events, asked at an hour
    after the window."""
    return HistoryRead(
        kind=kind,
        start=start,
        end=end,
        retrieved=END + asked * HOUR,
        subaccount=subaccount,
        pages=[p if isinstance(p, HistoryPage) else HistoryPage(p) for p in pages],
    )


def imported(*reads):
    history = VenueHistory()
    for one in reads:
        history, _ = history.add(one)
    return history


def problems(history):
    return [issue.problem for issue in history.issues()]


def ids(events):
    return [event.id for event in events]


A, B, C = funding("a", 1), funding("b", 2), funding("c", 3)


# --- reading a record ---------------------------------------------------------


def fields(**changes):
    given = {
        "kind": "fill",
        "columns": {
            "id": "tid",
            "time": "ts",
            "subaccount": "acct",
            "instrument": "sym",
            "side": "side",
            "quantity": "sz",
            "price": "px",
            "fee": "fee",
            "status": "state",
            "batch": "batch",
            "revision": "rev",
            "sequence": "n",
        },
        "time_format": "ms",
        "statuses": {"ok": "final"},
    }
    return EventFields(**{**given, **changes})


ROW = {
    "tid": 71,
    "ts": 1798016400123,
    "acct": "main",
    "sym": "SYN",
    "side": "sell",
    "sz": "0.10",
    "px": 100.1,
    "fee": "-0.02",
    "state": "ok",
    "batch": "b9",
    "rev": "2",
    "n": 5,
    "other": "kept",
}


def test_a_record_is_read_with_its_ids_signs_and_source():
    event = fields().read(ROW)
    assert event.key == EventKey("main", "fill", "71")
    assert event.time == datetime.datetime(2026, 12, 23, 9, 0, 0, 123000, tzinfo=datetime.UTC)
    assert (event.quantity, event.price, event.fee) == (
        Decimal("-0.10"),
        Decimal("100.1"),
        Decimal("-0.02"),
    )
    assert (event.batch, event.revision, event.sequence, event.status) == ("b9", 2, 5, "final")
    assert event.source == ROW
    with pytest.raises(TypeError):
        event.source["tid"] = 0
    assert fields(negate=frozenset({"fee"})).read(ROW).fee == Decimal("0.02")


@pytest.mark.parametrize(
    ("time_format", "value"),
    [
        ("s", 1798016400),
        ("s", "1798016400.0"),
        ("ms", "1798016400000"),
        ("us", 1798016400000000),
        ("ns", 1798016400000000999),
        ("iso", "2026-12-23T09:00:00Z"),
        ("iso", "2026-12-23T10:00:00+01:00"),
        ("iso_utc", "2026-12-23 09:00:00"),
        ("iso_utc", "2026-12-23T09:00:00Z"),
    ],
)
def test_every_time_format_gives_utc(time_format, value):
    event = fields(time_format=time_format).read({**ROW, "ts": value})
    assert event.time == datetime.datetime(2026, 12, 23, 9, tzinfo=datetime.UTC)
    assert event.time.utcoffset() == datetime.timedelta(0)


@pytest.mark.parametrize(
    ("change", "words"),
    [
        ({"sz": "1,000"}, "'sz' cannot be read as quantity"),
        ({"px": "nan"}, "'px' cannot be read as price"),
        ({"px": True}, "'px' cannot be read as price"),
        ({"px": ""}, "needs price"),
        ({"sz": "0"}, "quantity is zero"),
        ({"side": "B"}, "'side' cannot be read as side"),
        ({"sz": "-1"}, "'side' cannot be read as side"),
        ({"state": "new"}, "'state' cannot be read as status"),
        ({"rev": "1.5"}, "'rev' cannot be read as revision"),
        ({"ts": "soon"}, "'ts' cannot be read as time"),
        ({"ts": None}, "needs time"),
        ({"tid": None}, "needs id"),
    ],
)
def test_a_record_that_cannot_be_read_is_refused_by_field_and_never_by_value(change, words):
    with pytest.raises(VenueHistoryError, match=words) as caught:
        fields().read({**ROW, **change})
    assert "1,000" not in str(caught.value) and "100.1" not in str(caught.value)


def test_a_time_without_a_zone_is_refused_unless_said_to_be_utc():
    with pytest.raises(VenueHistoryError, match="time"):
        fields(time_format="iso").read({**ROW, "ts": "2026-12-23T09:00:00"})
    with pytest.raises(VenueHistoryError, match="no time zone"):
        VenueEvent(id="x", subaccount="m", kind="fee", time=datetime.datetime(2026, 1, 1))


def test_a_reader_refuses_settings_that_cannot_work():
    base = {"id": "a", "time": "b", "subaccount": "c"}
    for given, words in [
        ({"columns": {**base, "colour": "d"}}, "no event field is called colour"),
        ({"columns": {"id": "a"}}, "no column gives subaccount, time"),
        ({"columns": base, "constants": {"id": "x"}}, "both a column and a constant: id"),
        ({"columns": base, "negate": frozenset({"side"})}, "negate takes only"),
        ({"columns": base, "sides": {"b": 2}}, "sides are 1 or -1"),
    ]:
        with pytest.raises(VenueHistoryError, match=words):
            EventFields(kind="fee", **given)


@pytest.mark.parametrize(
    ("kind", "given"),
    [
        ("fill", {"instrument": "S", "quantity": Decimal(1), "price": Decimal(1)}),
        ("funding", {"instrument": "S", "amount": Decimal(1)}),
        ("settlement", {"instrument": "S", "amount": Decimal(1)}),
        ("option_settlement", {"instrument": "S", "amount": Decimal(0)}),
        ("interest", {"asset": "USD", "amount": Decimal(1)}),
        ("transfer", {"quantity": Decimal(1)}),
        ("transfer", {"amount": Decimal(1)}),
        ("fee", {"fee": Decimal(1)}),
    ],
)
def test_each_kind_needs_what_it_cannot_do_without(kind, given):
    common = {"id": "x", "subaccount": "m", "kind": kind, "time": START}
    event = VenueEvent(**common, **given)
    assert pickle.loads(pickle.dumps(event)) == event
    with pytest.raises(VenueHistoryError, match="needs"):
        VenueEvent(**common)


# --- repeats and order --------------------------------------------------------


def test_overlapping_pages_and_any_order_give_one_history():
    first = HistoryPage([C, A], next_cursor="2")
    second = HistoryPage([A, B], cursor="2")
    history, report = VenueHistory().add(read(second, first))
    assert ids(history.events()) == ["a", "b", "c"] == ids(report.added)
    assert (report.repeated, report.revised, report.late) == (1, (), ())
    assert history.issues() == ()

    again, second_report = history.add(read(first, second))
    assert again == history
    assert (second_report.added, second_report.repeated) == ((), 4)


def test_the_order_of_the_reads_does_not_matter():
    reads = [
        read([A, B], asked=0),
        read([funding("a", 1, "2"), B], asked=1),
        read([A, B, C], asked=2),
        read([funding("a", 1, "9", revision=1), B, C], asked=1, subaccount="main"),
    ]
    histories = [imported(*order) for order in itertools.permutations(reads)]
    assert all(history == histories[0] for history in histories)
    assert {h.events() for h in histories} == {histories[0].events()}
    # The venue's own revision outranks the time a version was retrieved.
    amounts = [int(v.amount) for v in histories[0].versions(A.key)]
    assert amounts == [1, 2, 1, 9]


def test_one_id_in_two_subaccounts_or_kinds_is_two_events():
    other = funding("a", 1, subaccount="hedge")
    fee = VenueEvent(id="a", subaccount="main", kind="fee", time=A.time, fee=Decimal(1))
    history = imported(read([A, other]), read([fee], kind="fee"))
    assert len(history.events()) == 3


# --- revisions ----------------------------------------------------------------


def test_a_later_read_revises_and_an_older_one_does_not():
    new = funding("a", 1, "5")
    history, report = imported(read([A], asked=1)).add(read([new], asked=2))
    assert [(r.before, r.after) for r in report.revised] == [(A, new)]
    older, report = history.add(read([funding("a", 1, "7")], asked=0))
    assert older.events() == (new,) and report.revised == ()
    assert [int(v.amount) for v in older.versions(A.key)] == [7, 1, 5]


def test_a_pending_record_becomes_final_while_its_pages_are_fetched():
    pending = funding("a", 1, status="pending", batch="b1")
    final = funding("a", 1, batch="b1")
    pages = [
        HistoryPage([pending], next_cursor="2"),
        HistoryPage([final], cursor="2", retrieved=END + HOUR),
    ]
    history = imported(read(*pages))
    assert history.events() == (final,) and history.events("pending") == ()
    clash = [pages[0], HistoryPage([final], cursor="2")]
    with pytest.raises(VenueHistoryError, match="given twice with different details"):
        VenueHistory().add(read(*clash))


def test_only_final_events_are_given_unless_asked():
    void = funding("b", 2, status="reversed")
    history = imported(read([A, void]))
    assert history.events() == (A,)
    assert (history.events("reversed"), history.events(None)) == ((void,), (A, void))


# --- what is missing ----------------------------------------------------------


def test_a_page_not_held_is_missing_until_it_is_read():
    first = HistoryPage([A], next_cursor="2")
    history = imported(read(first))
    (issue,) = history.issues()
    assert issue.problem == "missing_page" and "cursor '2'" in issue.detail
    second = HistoryPage([B], cursor="2")
    assert "lacks its first page" in str(imported(read(second)).issues()[0])
    assert problems(imported(read(first), read(first, second, asked=1))) == []


def test_fewer_records_than_the_stated_total_are_missing():
    short = read(HistoryPage([A, B], total=3))
    assert problems(imported(short)) == ["missing_records"]
    assert problems(imported(read(HistoryPage([A, B, B], total=2)))) == []
    whole = read(HistoryPage([A, B, C], total=3), asked=1)
    assert problems(imported(short, whole)) == []
    # A later read of less time, or of another account, does not answer it.
    part = read([A], asked=1, end=START + 2 * HOUR)
    other = read([funding("z", 1, subaccount="hedge")], asked=1, subaccount="hedge")
    assert problems(imported(short, part, other)) == ["missing_records"]


def test_a_skipped_sequence_number_is_missing_until_it_arrives():
    numbered = [funding(str(n), n, sequence=n) for n in (1, 2, 5, 7)]
    history = imported(read(numbered))
    assert [i.detail for i in history.issues()] == [
        "the venue's sequence skips 3 to 4",
        "the venue's sequence skips 6",
    ]
    rest = [funding(str(n), n, sequence=n) for n in (3, 4, 6)]
    history, report = history.add(read([*numbered, *rest], asked=1))
    assert history.issues() == () and ids(report.late) == ["3", "4", "6"]


def test_an_event_gone_from_a_later_complete_read_is_withdrawn():
    before = read([A, B])
    (issue,) = imported(before, read([A], asked=1)).issues()
    assert (issue.problem, issue.event) == ("withdrawn", B)
    # An incomplete read proves nothing, and nor does one of another time.
    partial = read(HistoryPage([A], next_cursor="2"), asked=1)
    assert "withdrawn" not in problems(imported(before, partial))
    assert problems(imported(before, read([A], asked=1, end=START + 2 * HOUR))) == []
    # Its return settles the question.
    assert problems(imported(before, read([A], asked=1), read([A, B], asked=2))) == []


def test_a_read_is_refused_whole():
    history = imported(read([A]))
    for bad, words in [
        (read([B, funding("late", 24)]), "outside what the read asked"),
        (read([B], subaccount="hedge"), "outside what the read asked"),
        (read([B], end=START), "end after it starts"),
        (read(), "no pages"),
        (read([B], start=START.replace(tzinfo=None)), "read's start has no time zone"),
    ]:
        with pytest.raises(VenueHistoryError, match=words):
            history.add(bad)
    assert history == imported(read([A]))


# --- allocations --------------------------------------------------------------


def test_allocations_stay_apart_and_what_is_left_is_reported():
    history = imported(read([A, B]))
    halves = [Allocation(event=A.key, trade=t, amount=Decimal("0.5")) for t in "xy"]
    (left,) = history.unallocated(halves)
    assert (left.event, left.amount, left.quantity) == (B, 1, 0)
    # A revision reopens what had been allocated in full.
    revised = imported(read([A, B]), read([funding("a", 1, "3"), B], asked=1))
    assert [int(u.amount) for u in revised.unallocated(halves)] == [2, 1]
    with pytest.raises(VenueHistoryError, match="'q' is allocated"):
        history.unallocated([Allocation(event=EventKey("main", "funding", "q"), trade="x")])


# --- the guide ----------------------------------------------------------------


def test_the_guide_prints_what_it_says(capsys):
    root = pathlib.Path(__file__).resolve().parents[1]
    text = (root / "docs/venue-history.md").read_text(encoding="utf-8")
    fences = re.findall(r"```(\w+)\n(.*?)```", text, re.DOTALL)
    scope = {"__name__": "__docs__"}
    for body in (body for language, body in fences if language == "python"):
        exec(compile(body, "docs/venue-history.md", "exec"), scope)
    assert capsys.readouterr().out == "".join(b for language, b in fences if language == "text")
