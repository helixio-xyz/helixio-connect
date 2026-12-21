"""An in-process helixio market data API server, for tests.

`FakeApi` serves `/v1/health`, `/v1/reference` and `/v1/history` from an
in-memory table, on a free port of 127.0.0.1, as the contract in
`docs/customapi.md` states them. Switches make it misbehave in each way a
server can, so the transport and the conformance suite can be shown to notice.
"""

from __future__ import annotations

import datetime
import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


class FakeApi:
    """A server of the market data API over an in-memory table.

    `quote` and `print_` fill it. The switches:

    - `max_ids`, `overrides`, `bulk`: what health reports, and what is refused;
    - `token`: where set, a request without `Authorization: Bearer <token>` is 401;
    - `fail_status`: every request but health answers this status;
    - `malformed`: every request but health answers `{"rows": []}`;
    - `fill_gaps`: an unknown id is answered with 0.0 for every field, as a
      server breaking the contract would;
    - `ignore_max_ids`, `ignore_range`: the 400s a server owes are not sent.
    """

    def __init__(self) -> None:
        self.reference: dict[tuple[str, str], Any] = {}
        self.history: dict[tuple[str, str], dict[datetime.date, Any]] = {}
        self.max_ids = 200
        self.overrides = False
        self.bulk = False
        self.token: str | None = None
        self.fail_status: int | None = None
        self.malformed = False
        self.fill_gaps = False
        self.ignore_max_ids = False
        self.ignore_range = False
        self.health_body: dict[str, Any] | None = None
        self.requests: list[tuple[str, dict[str, str]]] = []
        self.headers: list[dict[str, str]] = []
        self._server: ThreadingHTTPServer | None = None

    # --- filling it ---------------------------------------------------------

    def quote(
        self,
        id_: str,
        value: Any,
        observed: datetime.date,
        field: str = "close",
        date_field: str = "asof",
    ) -> FakeApi:
        """`id_` printed `value` on `observed`: today's value and its date, and
        one history print."""
        self.reference[(id_, field)] = value
        self.reference[(id_, date_field)] = observed.isoformat()
        self.history.setdefault((id_, field), {})[observed] = value
        return self

    def print_(self, id_: str, field: str, date: datetime.date, value: Any) -> FakeApi:
        """One dated print, with no current value."""
        self.history.setdefault((id_, field), {})[date] = value
        return self

    # --- serving ------------------------------------------------------------

    @property
    def url(self) -> str:
        assert self._server is not None, "the fake is not started"
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def start(self) -> FakeApi:
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                fake._answer(self)

            def log_message(self, *args: Any) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(
            target=self._server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        ).start()
        return self

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    @property
    def data_requests(self) -> list[tuple[str, dict[str, str]]]:
        """Every request but health."""
        return [r for r in self.requests if r[0] != "/v1/health"]

    def _answer(self, handler: BaseHTTPRequestHandler) -> None:
        parts = urllib.parse.urlsplit(handler.path)
        path = parts.path
        params = dict(urllib.parse.parse_qsl(parts.query, keep_blank_values=True))
        self.requests.append((path, params))
        self.headers.append(dict(handler.headers.items()))
        status, body = self._route(path, params, handler.headers.get("Authorization"))
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        handler.send_response(status)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(raw)))
        handler.end_headers()
        handler.wfile.write(raw)

    def _route(self, path: str, params: dict[str, str], auth: str | None) -> tuple[int, Any]:
        if self.token is not None and auth != f"Bearer {self.token}":
            return 401, {"error": "a bearer token is required"}
        if path == "/v1/health":
            body = self.health_body or {
                "api": "helixio-market-data",
                "version": 1,
                "max_ids": self.max_ids,
                "overrides": self.overrides,
                "bulk": self.bulk,
            }
            return 200, body
        if self.fail_status is not None:
            return self.fail_status, {"error": "the fake was told to fail"}
        if self.malformed:
            return 200, {"rows": []}
        if path == "/v1/bulk" and not self.bulk:
            return 404, {"error": "bulk is not served"}
        if path not in ("/v1/reference", "/v1/history"):
            return 404, {"error": f"no endpoint {path}"}
        ids = [i for i in params.get("ids", "").split(",") if i]
        fields = [f for f in params.get("fields", "").split(",") if f]
        if not ids or not fields:
            return 400, {"error": "ids and fields are required"}
        if len(ids) > self.max_ids and not self.ignore_max_ids:
            return 400, {"error": f"at most {self.max_ids} ids"}
        if any(name.startswith("override.") for name in params) and not self.overrides:
            return 400, {"error": "overrides are not supported"}
        if path == "/v1/reference":
            return 200, {"data": self._reference(ids, fields)}
        try:
            start = datetime.date.fromisoformat(params["start"])
            end = datetime.date.fromisoformat(params["end"])
        except (KeyError, ValueError):
            return 400, {"error": "start and end are required ISO dates"}
        if start > end and not self.ignore_range:
            return 400, {"error": "start is after end"}
        return 200, {"data": self._history(ids, fields, start, end)}

    def _reference(self, ids: list[str], fields: list[str]) -> dict[str, Any]:
        data: dict[str, Any] = {}
        for id_ in ids:
            held = {f: self.reference[(id_, f)] for f in fields if (id_, f) in self.reference}
            if held:
                data[id_] = held
            elif self.fill_gaps:
                data[id_] = {f: 0.0 for f in fields}
        return data

    def _history(
        self, ids: list[str], fields: list[str], start: datetime.date, end: datetime.date
    ) -> dict[str, Any]:
        data: dict[str, Any] = {}
        for id_ in ids:
            held: dict[str, Any] = {}
            for field in fields:
                prints = self.history.get((id_, field), {})
                listed = [
                    {"date": d.isoformat(), "value": v}
                    for d, v in sorted(prints.items())
                    if start <= d <= end
                ]
                if listed:
                    held[field] = listed
                elif self.fill_gaps:
                    held[field] = [{"date": start.isoformat(), "value": 0.0}]
            if held:
                data[id_] = held
        return data


# --- the USD curve as generics ------------------------------------------------------

#: OIS par rates the generic USD curve is seeded with, in percent.
_OIS = {"4Y": 3.40, "5Y": 3.45, "7Y": 3.55, "10Y": 3.65, "15Y": 3.75, "20Y": 3.80, "30Y": 3.78}

#: A CustomApi mapping that answers helixio's own USD recipe from `usd_curve`'s
#: ids: the deposit, six FOMC generics, sixteen SOFR 3M futures generics with
#: their contracts' convexity, and OIS swaps. It states no recipe.
USD_GENERICS = (
    """
[strip."USD-SOFR-DEPO"]
scale = 0.01
field = "rate"
date_field = "asof"
[strip."USD-SOFR-DEPO".pillars]
1D = "sofr"

[strip."USD-SOFR-MeetingOIS"]
bank = "FED"
start_field = "start"
end_field = "end"
scale = 0.01
field = "close"
date_field = "asof"
[strip."USD-SOFR-MeetingOIS".generics]
"""
    + "\n".join(f'{n} = "fomc_{n}"' for n in range(1, 7))
    + """

[strip."USD-SOFR-3M-FUT"]
contract_field = "contract"
start_field = "start"
end_field = "end"
count = 9
follows = "USD-SOFR-MeetingOIS"
convexity_field = "convexity"
scale = 1.0
field = "close"
date_field = "asof"
[strip."USD-SOFR-3M-FUT".generics]
"""
    + "\n".join(f'{n} = "sofr_fut_{n}"' for n in range(1, 17))
    + """

[defaults."OIS"]
scale = 0.01
field = "close"
date_field = "asof"
[strip."USD-SOFR-OIS".pillars]
"""
    + "\n".join(f'{t} = "usd_sofr_ois_{t.lower()}"' for t in _OIS)
    + "\n"
)


def fed_decisions_after(day: datetime.date, count: int) -> list[datetime.date]:
    """The next `count` FOMC decisions after `day`, from helixio's seeded schedule."""
    import helixio as hlx

    ahead = [d for d in hlx.dates.MeetingSchedule.seeded("FED").decisions() if d > day]
    return ahead[:count]


def sofr_contracts_alive(
    day: datetime.date, count: int
) -> list[tuple[datetime.date, datetime.date]]:
    """The accrual periods of the next `count` SOFR 3M contracts not past their
    last trading day on `day`, on the template's own cycle."""
    import helixio as hlx

    template = hlx.templates.get("USD-SOFR-3M-FUT")
    out: list[tuple[datetime.date, datetime.date]] = []
    year, month = day.year - 1, day.month
    while len(out) < count:
        try:
            start, end = template.reference_period(year, month)
            last = template.last_trading_day(year, month) or end
        except ValueError:
            start = None
        if start is not None and last >= day:
            out.append((start, end))
        month += 1
        if month > 12:
            year, month = year + 1, 1
    return out


def usd_curve(api: FakeApi, today: datetime.date, *past: datetime.date) -> FakeApi:
    """Serves `USD_GENERICS`' ids: their values and dates today, and the same
    values printed on each of `past`, which must hold no FOMC decision or
    contract roll between it and today."""
    days = (today, *past)
    decisions = fed_decisions_after(today, 7)
    for n in range(6):
        id_ = f"fomc_{n + 1}"
        api.reference[(id_, "start")] = decisions[n].isoformat()
        api.reference[(id_, "end")] = decisions[n + 1].isoformat()
        for day in days:
            api.quote(id_, 3.60 - 0.05 * n, day)
    for n, (start, end) in enumerate(sofr_contracts_alive(today, 16)):
        id_, contract = f"sofr_fut_{n + 1}", f"sofr_fut_{start:%Y_%m}"
        api.reference[(id_, "contract")] = contract
        api.reference[(id_, "start")] = start.isoformat()
        api.reference[(id_, "end")] = end.isoformat()
        api.reference[(contract, "convexity")] = 0.4 * (n + 1)
        for day in days:
            api.quote(id_, 96.5 - 0.02 * n, day)
    for day in days:
        api.quote("sofr", 3.65, day, field="rate")
        for tenor, rate in _OIS.items():
            api.quote(f"usd_sofr_ois_{tenor.lower()}", rate, day)
    # Today's reference dates are today's.
    for id_, field in list(api.reference):
        if field == "asof":
            api.reference[(id_, field)] = today.isoformat()
    return api


def as_transport(api: FakeApi) -> Any:
    """A `FakeTransport` holding exactly what `api` serves, for comparing the
    CustomApi path with the engine over an in-memory transport."""
    from helixio_connect import FakeTransport

    fake = FakeTransport()
    for (id_, field), value in api.reference.items():
        fake.set_reference(id_, field, value)
    for (id_, field), prints in api.history.items():
        for day, value in prints.items():
            fake.set_history(id_, field, day, value)
    return fake
