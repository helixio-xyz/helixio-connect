"""The transport seam: the protocol, and the fake that keeps its contract."""

import datetime
import pickle

import pytest

from helixio_connect import BloombergError, FakeTransport, Row, Transport, XbbgTransport
from helixio_connect.bloomberg.transport import BulkRequest, HistoryRequest, ReferenceRequest

D = datetime.date
MON, TUE = D(2026, 11, 16), D(2026, 11, 17)


class Minimal:
    """The least a class needs to be a transport: no base, three methods."""

    def reference(self, securities, fields, overrides=None):
        return [Row(s, f, None, 1.0) for s in securities for f in fields]

    def history(self, securities, fields, start, end):
        return []

    def bulk(self, security, field, overrides=None):
        return []


def test_a_minimal_class_satisfies_the_protocol():
    assert isinstance(Minimal(), Transport)
    assert not isinstance(object(), Transport)
    assert Minimal().reference(["A Curncy"], ["PX_LAST"]) == [Row("A Curncy", "PX_LAST", None, 1.0)]


def test_the_shipped_transports_satisfy_the_protocol():
    assert isinstance(FakeTransport(), Transport)
    assert isinstance(XbbgTransport(), Transport)


def test_a_row_is_a_plain_tuple():
    row = Row("A Curncy", "PX_LAST", TUE, 1.5)
    assert tuple(row) == ("A Curncy", "PX_LAST", TUE, 1.5)
    assert row.security == "A Curncy" and row.date == TUE


def test_the_fake_answers_what_it_holds():
    fake = FakeTransport().quote("A Curncy", 1.5, MON)
    assert fake.reference(["A Curncy"], ["PX_LAST", "LAST_UPDATE_DT"]) == [
        Row("A Curncy", "PX_LAST", None, 1.5),
        Row("A Curncy", "LAST_UPDATE_DT", None, MON),
    ]
    assert fake.history(["A Curncy"], ["PX_LAST"], MON, MON) == [
        Row("A Curncy", "PX_LAST", MON, 1.5)
    ]


def test_the_fake_omits_what_it_does_not_hold():
    fake = FakeTransport().quote("A Curncy", 1.5, MON)
    assert fake.reference(["A Curncy", "B Curncy"], ["PX_LAST", "NOPE"]) == [
        Row("A Curncy", "PX_LAST", None, 1.5)
    ]
    assert fake.history(["B Curncy"], ["PX_LAST"], MON, TUE) == []
    assert fake.bulk("A Curncy", "NOPE") == []


def test_a_date_with_no_print_is_left_out_and_never_filled():
    fake = FakeTransport().quote("A Curncy", 1.5, MON)
    assert fake.history(["A Curncy"], ["PX_LAST"], TUE, TUE) == []
    assert fake.history(["A Curncy"], ["PX_LAST"], D(2026, 11, 14), D(2026, 11, 15)) == []
    fake.set_history("A Curncy", "PX_LAST", D(2026, 11, 13), 1.4)
    assert [r.date for r in fake.history(["A Curncy"], ["PX_LAST"], D(2026, 11, 13), TUE)] == [
        D(2026, 11, 13),
        MON,
    ]


def test_the_fake_serves_bulk_rows():
    fake = FakeTransport().set_bulk("A Corp", "FLOWS", [{"Date": "2027-01-01", "Amount": 2.5}])
    assert fake.bulk("A Corp", "FLOWS", {"SETTLE_DT": "20261117"}) == [
        Row("A Corp", "FLOWS", None, {"Date": "2027-01-01", "Amount": 2.5})
    ]


def test_the_fake_simulates_a_failure_and_recovers():
    fake = FakeTransport().quote("A Curncy", 1.5, MON).fail("no route to bbcomm")
    for call in (
        lambda: fake.reference(["A Curncy"], ["PX_LAST"]),
        lambda: fake.history(["A Curncy"], ["PX_LAST"], MON, MON),
        lambda: fake.bulk("A Curncy", "FLOWS"),
    ):
        with pytest.raises(BloombergError, match="no route to bbcomm"):
            call()
    assert len(fake.recover().reference(["A Curncy"], ["PX_LAST"])) == 1


def test_the_fake_records_every_request():
    fake = FakeTransport()
    fake.reference(["A Curncy"], ["PX_LAST"], {"B": "2", "A": "1"})
    fake.history(["A Curncy"], ["PX_LAST"], MON, TUE)
    fake.bulk("A Corp", "FLOWS")
    assert fake.requests == [
        ReferenceRequest(("A Curncy",), ("PX_LAST",), (("A", "1"), ("B", "2"))),
        HistoryRequest(("A Curncy",), ("PX_LAST",), MON, TUE),
        BulkRequest("A Corp", "FLOWS"),
    ]


def test_the_fake_survives_a_pickle():
    fake = FakeTransport().quote("A Curncy", 1.5, MON)
    back = pickle.loads(pickle.dumps(fake))
    assert back.reference(["A Curncy"], ["PX_LAST"]) == [Row("A Curncy", "PX_LAST", None, 1.5)]


def test_the_fake_records_the_overrides_of_a_history_request():
    fake = FakeTransport().quote("A Curncy", 5.0, MON)
    rows = fake.history(["A Curncy"], ["PX_LAST"], MON, MON, {"FWD_CURVE_QUOTE_FORMAT": "POINTS"})
    assert rows == [Row("A Curncy", "PX_LAST", MON, 5.0)], "answered by security and field"
    assert fake.requests == [
        HistoryRequest(
            ("A Curncy",), ("PX_LAST",), MON, MON, (("FWD_CURVE_QUOTE_FORMAT", "POINTS"),)
        )
    ]


def test_a_bloomberg_error_is_a_transport_error():
    from helixio_connect import TransportError

    assert issubclass(BloombergError, TransportError)
    with pytest.raises(TransportError):
        raise BloombergError("the link dropped")
