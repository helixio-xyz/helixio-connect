"""The xbbg transport, against xbbg's mock engine and (opt-in) a live Terminal.

The mock engine is request middleware: it answers before any engine starts, so
these tests pass an engine factory that opens nothing.
"""

import contextlib
import datetime
import os
import pickle

import pytest

xbbg = pytest.importorskip("xbbg")
try:
    from xbbg import testing
except ImportError as exc:
    # xbbg 1.9 loads the Bloomberg runtime even for mock requests.
    if os.environ.get("HELIXIO_CONNECT_LIVE") == "1" or "no Bloomberg runtime library" not in str(
        exc
    ):
        raise
    pytest.skip("xbbg mock tests require the Bloomberg runtime", allow_module_level=True)

from helixio_connect import BloombergError, Row, XbbgTransport  # noqa: E402

D = datetime.date
MON = D(2026, 11, 16)


def offline():
    return XbbgTransport(engine_factory=contextlib.nullcontext)


@contextlib.contextmanager
def spying():
    """The dispatch dictionary of every request xbbg was asked to send."""
    seen = []

    async def spy(context, call_next):
        seen.append(context.to_dispatch_dict())
        return await call_next(context)

    xbbg.add_middleware(spy)
    try:
        yield seen
    finally:
        xbbg.remove_middleware(spy)


def typed(security, field, **value):
    return {
        "security": security,
        "field": field,
        "value_f64": None,
        "value_str": None,
        "value_date": None,
        **value,
    }


def test_reference_rows_are_read_from_their_typed_columns():
    rows = [
        typed("A Curncy", "PX_LAST", value_f64=1.5),
        typed("A Curncy", "LAST_UPDATE_DT", value_date=MON),
        typed("A Curncy", "NAME", value_str="A"),
    ]
    with testing.mock_engine([rows]):
        got = offline().reference(["A Curncy"], ["PX_LAST", "LAST_UPDATE_DT", "NAME"])
    assert got == [
        Row("A Curncy", "PX_LAST", None, 1.5),
        Row("A Curncy", "LAST_UPDATE_DT", None, MON),
        Row("A Curncy", "NAME", None, "A"),
    ]


def test_a_rejected_security_is_an_omission_and_is_logged(caplog):
    rows = [
        typed("A Curncy", "PX_LAST", value_f64=1.5),
        typed("NOSUCH Curncy", "__SECURITY_ERROR__", value_str="Unknown/Invalid Security"),
    ]
    with testing.mock_engine([rows]), caplog.at_level("WARNING"):
        got = offline().reference(["A Curncy", "NOSUCH Curncy"], ["PX_LAST"])
    assert got == [Row("A Curncy", "PX_LAST", None, 1.5)]
    assert "NOSUCH Curncy" in caplog.text and "Unknown/Invalid Security" in caplog.text


def test_a_field_with_no_value_is_an_omission():
    with testing.mock_engine([[typed("A Curncy", "PX_LAST")]]):
        assert offline().reference(["A Curncy"], ["PX_LAST"]) == []


@pytest.mark.live
def test_reference_overrides_are_sent():
    with spying() as seen, testing.mock_engine([[]]):
        offline().reference(["A Corp"], ["YLD_YTM_MID"], {"SETTLE_DT": "20261117"})
    assert seen[0]["operation"] == "ReferenceDataRequest"
    assert ("SETTLE_DT", "20261117") in seen[0]["overrides"]


def test_history_rows_carry_their_date():
    rows = [{**typed("A Curncy", "PX_LAST", value_f64=1.5), "date": MON}]
    with testing.mock_engine([rows]):
        assert offline().history(["A Curncy"], ["PX_LAST"], MON, MON) == [
            Row("A Curncy", "PX_LAST", MON, 1.5)
        ]


def test_history_sends_one_date_range_and_no_fill_option():
    with spying() as seen, testing.mock_engine([[]]):
        assert offline().history(["A Curncy", "B Curncy"], ["PX_LAST"], MON, MON) == []
    (request,) = seen
    assert request["operation"] == "HistoricalDataRequest"
    assert request["securities"] == ["A Curncy", "B Curncy"]
    assert (request["start_date"], request["end_date"]) == ("20261116", "20261116")
    sent = repr(request).lower()
    assert "fill" not in sent and "nontradingday" not in sent


def test_bulk_rows_keep_their_sub_fields():
    rows = [{"security": "A Corp", "field": "FLOWS", "Payment Date": "2027-01-01", "Amount": 2.5}]
    with testing.mock_engine([rows]):
        assert offline().bulk("A Corp", "FLOWS") == [
            Row("A Corp", "FLOWS", None, {"Payment Date": "2027-01-01", "Amount": 2.5})
        ]


def test_nothing_connects_until_the_first_request():
    opened = []

    def factory():
        opened.append(1)
        return contextlib.nullcontext()

    transport = XbbgTransport(engine_factory=factory)
    assert not transport.connected and opened == []
    with testing.mock_engine([[], []]):
        transport.reference(["A Curncy"], ["PX_LAST"])
        transport.reference(["A Curncy"], ["PX_LAST"])
    assert transport.connected and opened == [1], "one connection serves every request"


def test_a_pickle_carries_settings_and_no_connection():
    transport = XbbgTransport("bbg-host", 8195, timeout=5.0)
    transport._engine = contextlib.nullcontext()  # as if connected
    back = pickle.loads(pickle.dumps(transport))
    assert (back.host, back.port, back.timeout) == ("bbg-host", 8195, 5.0)
    assert not back.connected


def test_a_failed_connection_names_the_host_and_port():
    def refused():
        raise xbbg.BlpSessionError("Session start failed")

    transport = XbbgTransport("bbg-host", 8195, engine_factory=refused)
    with pytest.raises(BloombergError, match="bbg-host:8195") as caught:
        transport.reference(["A Curncy"], ["PX_LAST"])
    assert isinstance(caught.value.__cause__, xbbg.BlpSessionError)
    assert not transport.connected


@pytest.mark.parametrize(
    ("raised", "said"),
    [
        (xbbg.BlpTimeoutError("slow"), "timed out after 5s"),
        (xbbg.BlpRequestError("refused"), "failed"),
    ],
)
def test_a_request_level_error_is_raised_not_hidden(raised, said):
    async def failing(context, call_next):
        raise raised

    xbbg.add_middleware(failing)
    try:
        transport = XbbgTransport(timeout=5.0, engine_factory=contextlib.nullcontext)
        with pytest.raises(BloombergError, match=said) as caught:
            transport.history(["A Curncy"], ["PX_LAST"], MON, MON)
    finally:
        xbbg.remove_middleware(failing)
    assert caught.value.__cause__ is raised


def test_a_request_that_overruns_its_timeout_raises_and_returns_nothing():
    import asyncio
    import time

    async def slow(context, call_next):
        await asyncio.sleep(2.0)
        return await call_next(context)

    xbbg.add_middleware(slow)
    try:
        transport = XbbgTransport(timeout=0.05, engine_factory=contextlib.nullcontext)
        began = time.monotonic()
        with (
            testing.mock_engine([[typed("A Curncy", "PX_LAST", value_f64=1.5)]]),
            pytest.raises(BloombergError, match=r"localhost:8194 timed out after 0\.05s"),
        ):
            transport.reference(["A Curncy"], ["PX_LAST"])
        assert time.monotonic() - began < 1.0, "the caller is released at the deadline"
    finally:
        xbbg.remove_middleware(slow)


# --- live: one per method -----------------------------------------------------


def previous_weekday(day):
    day -= datetime.timedelta(days=1)
    while day.weekday() >= 5:
        day -= datetime.timedelta(days=1)
    return day


@pytest.mark.live
def test_live_reference():
    rows = XbbgTransport().reference(["EUR Curncy", "NOSUCH Curncy"], ["PX_LAST", "LAST_UPDATE_DT"])
    by_field = {r.field: r for r in rows}
    assert {r.security for r in rows} == {"EUR Curncy"}
    assert isinstance(by_field["PX_LAST"].value, float)
    assert isinstance(by_field["LAST_UPDATE_DT"].value, datetime.date)


@pytest.mark.live
def test_live_history_for_one_date():
    day = previous_weekday(datetime.date.today())
    rows = XbbgTransport().history(["EUR Curncy", "NOSUCH Curncy"], ["PX_LAST"], day, day)
    assert [(r.security, r.date) for r in rows] == [("EUR Curncy", day)]
    weekend = day - datetime.timedelta(days=(day.weekday() + 1) % 7 or 7)
    assert weekend.weekday() == 6
    assert XbbgTransport().history(["EUR Curncy"], ["PX_LAST"], weekend, weekend) == []


@pytest.mark.live
def test_live_bulk():
    rows = XbbgTransport().bulk("SPX Index", "INDX_MEMBERS")
    assert len(rows) > 100 and all(isinstance(r.value, dict) for r in rows)


@pytest.mark.live
def test_live_a_request_that_cannot_finish_in_time_times_out():
    transport = XbbgTransport(timeout=0.001)
    transport._connect()  # connecting is not part of the request's deadline
    for request in (
        lambda: transport.reference(["EUR Curncy", "GBP Curncy"], ["PX_LAST", "LAST_UPDATE_DT"]),
        lambda: transport.history(["EUR Curncy"], ["PX_LAST"], D(2020, 1, 1), MON),
    ):
        with pytest.raises(BloombergError, match="timed out after 0.001s"):
            request()


@pytest.mark.live
def test_live_unreachable_port_is_a_bloomberg_error():
    with pytest.raises(BloombergError, match="localhost:1"):
        XbbgTransport(port=1).reference(["EUR Curncy"], ["PX_LAST"])
