"""`HttpTransport`: the transport seam answered by a helixio market data API server.

The server keeps the contract in `docs/customapi.md`: `GET /v1/health`,
`/v1/reference` and `/v1/history` under a base URL, JSON answers shaped
`{"data": ...}`, an id or field or date the server does not hold left out of
`data`, and a failure answered with an error status. This module turns those
answers into the plain rows every transport returns, and every failure into a
`CustomApiError`.

It holds configuration only, and reads its token and the server's health on
its first request, so a source carrying it pickles and reconnects in a
worker. Neither the token nor the health is pickled.

The standard library is all it uses.
"""

from __future__ import annotations

import datetime
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Any

from ..bloomberg.transport import Overrides, Row, TransportError, Value

#: What `/v1/health` names the API as, and the version this transport speaks.
API_NAME = "helixio-market-data"
API_VERSION = 1

#: How much of an error answer's body a failure quotes.
_BODY_QUOTED = 500

#: How many times a request with a token follows redirects within its server.
_REDIRECTS = 5


class CustomApiError(TransportError):
    """The market data API could not be reached, or a request failed as a whole.

    helixio wraps it in a `SourceError` and keeps it as the `__cause__`, so a
    failure is reported as a failure and never as a gap. Its message names the
    path asked, and the status or the cause, never the token.
    """


@dataclass(frozen=True)
class Health:
    """What `/v1/health` reports the server can do."""

    max_ids: int
    """The most ids one request may name."""
    overrides: bool
    """Whether the server computes values under `override.<NAME>` parameters."""
    bulk: bool
    """Whether the server answers `/v1/bulk`."""


class HttpTransport:
    """A transport that asks a helixio market data API server over HTTP.

    `base_url` is where the server's `/v1` paths are served from. `token_env`
    names the environment variable holding a bearer token, read on the first
    request; `None` sends no token. `timeout` is in seconds, per request.
    """

    def __init__(self, base_url: str, token_env: str | None = None, timeout: float = 30.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.token_env = token_env
        self.timeout = timeout
        self._token: str | None = None
        self._health: Health | None = None

    def __getstate__(self) -> dict[str, Any]:
        state = dict(self.__dict__)
        state["_token"] = None
        state["_health"] = None
        return state

    def __eq__(self, other: object) -> bool:
        return isinstance(other, HttpTransport) and (
            self.base_url,
            self.token_env,
            self.timeout,
        ) == (other.base_url, other.token_env, other.timeout)

    __hash__ = None  # type: ignore[assignment]

    def __repr__(self) -> str:
        return f"HttpTransport({self.base_url!r})"

    # --- connecting ---------------------------------------------------------

    @property
    def connected(self) -> bool:
        """Whether the server's health has been read."""
        return self._health is not None

    @property
    def health(self) -> Health:
        """What the server reports it can do, read on first use."""
        if self._health is None:
            self._connect()
        assert self._health is not None
        return self._health

    def _connect(self) -> None:
        if self.token_env is not None:
            token = os.environ.get(self.token_env)
            if not token:
                raise CustomApiError(
                    f"the environment variable {self.token_env} holds no token for "
                    f"{self.base_url}; set it, or build the source without token_env"
                )
            self._token = token
        body = self._get("/v1/health", [])
        if (
            not isinstance(body, dict)
            or body.get("api") != API_NAME
            or body.get("version") != API_VERSION
        ):
            raise CustomApiError(
                f"{self.base_url}/v1/health does not report the {API_NAME} API, version "
                f"{API_VERSION}; is this the right base URL?"
            )
        max_ids, overrides, bulk = body.get("max_ids"), body.get("overrides"), body.get("bulk")
        if (
            isinstance(max_ids, bool)
            or not isinstance(max_ids, int)
            or max_ids < 1
            or not isinstance(overrides, bool)
            or not isinstance(bulk, bool)
        ):
            raise CustomApiError(
                f"{self.base_url}/v1/health reports no positive max_ids and boolean "
                f"overrides and bulk: {_quoted(json.dumps(body))}"
            )
        self._health = Health(max_ids, overrides, bulk)

    # --- the three requests -------------------------------------------------

    def reference(
        self,
        securities: Sequence[str],
        fields: Sequence[str],
        overrides: Overrides | None = None,
    ) -> list[Row]:
        """The current value of each field of each id, `date` unset."""
        self._check_overrides(securities, overrides)
        rows: list[Row] = []
        for chunk in self._chunks(securities):
            params = [("ids", ",".join(chunk)), ("fields", ",".join(fields))]
            data = self._data("/v1/reference", params + _override_params(overrides), dict)
            for security in chunk:
                held = _object(data.get(security), "/v1/reference", security)
                for field in fields:
                    value = _value(held.get(field), "/v1/reference", security, field)
                    if value is not None:
                        rows.append(Row(security, field, None, value))
        return rows

    def history(
        self,
        securities: Sequence[str],
        fields: Sequence[str],
        start: datetime.date,
        end: datetime.date,
        overrides: Overrides | None = None,
    ) -> list[Row]:
        """Each field's prints dated from `start` to `end` inclusive."""
        self._check_overrides(securities, overrides)
        rows: list[Row] = []
        for chunk in self._chunks(securities):
            params = [
                ("ids", ",".join(chunk)),
                ("fields", ",".join(fields)),
                ("start", start.isoformat()),
                ("end", end.isoformat()),
            ]
            data = self._data("/v1/history", params + _override_params(overrides), dict)
            for security in chunk:
                held = _object(data.get(security), "/v1/history", security)
                for field in fields:
                    prints = held.get(field)
                    if prints is None:
                        continue
                    if not isinstance(prints, list):
                        raise _shape("/v1/history", f"{security}.{field} is not a list of prints")
                    for entry in prints:
                        row = _print(entry, security, field)
                        if row is not None and row.date is not None and start <= row.date <= end:
                            rows.append(row)
        return rows

    def bulk(
        self,
        security: str,
        field: str,
        overrides: Overrides | None = None,
    ) -> list[Row]:
        """Not served: no CustomApi mapping reads a bulk field in this version."""
        raise CustomApiError(
            f"the CustomApi source reads no bulk field yet, and {field} of {security} is one"
        )

    # --- HTTP ---------------------------------------------------------------

    def _check_overrides(self, securities: Sequence[str], overrides: Overrides | None) -> None:
        if overrides and not self.health.overrides:
            stated = ", ".join(f"{name}={value}" for name, value in sorted(overrides.items()))
            raise CustomApiError(
                f"{self.base_url} computes no overrides, and the mapping states {stated} for "
                f"{', '.join(securities[:3])}; the request is not sent without them"
            )

    def _chunks(self, securities: Sequence[str]) -> Iterator[list[str]]:
        names = list(dict.fromkeys(securities))
        for security in names:
            if "," in security:
                raise CustomApiError(
                    f"the id {security!r} holds a comma, which the API cannot list"
                )
        size = self.health.max_ids
        for i in range(0, len(names), size):
            yield names[i : i + size]

    def _data(self, path: str, params: list[tuple[str, str]], kind: type) -> Any:
        body = self._get(path, params)
        if not isinstance(body, dict) or not isinstance(body.get("data"), kind):
            raise _shape(path, f"the answer has no {kind.__name__} under data")
        return body["data"]

    def _get(self, path: str, params: list[tuple[str, str]]) -> Any:
        """The JSON body of a GET, or a `CustomApiError` saying why there is none."""
        query = urllib.parse.urlencode(params, safe=",") if params else ""
        url = f"{self.base_url}{path}" + (f"?{query}" if query else "")
        try:
            status, reason, raw = get(url, "helixio-connect", self._token, self.timeout)
        except TimeoutError as failure:
            raise CustomApiError(
                f"{self.base_url}{path} did not answer within {self.timeout:g}s"
            ) from failure
        except urllib.error.URLError as failure:
            raise CustomApiError(
                f"{self.base_url}{path} could not be reached: {failure.reason}"
            ) from failure
        except OSError as failure:
            raise CustomApiError(
                f"{self.base_url}{path} could not be reached: {failure}"
            ) from failure
        if not 200 <= status < 300:
            detail = _quoted(raw.decode("utf-8", "replace"))
            said = f"{status} {reason}" + (f": {detail}" if detail else "")
            raise CustomApiError(f"{self.base_url}{path} answered {said}")
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as failure:
            raise _shape(path, f"the answer is not JSON ({failure})") from None


def get(url: str, agent: str, token: str | None, timeout: float) -> tuple[int, str, bytes]:
    """The status, reason and body a GET of `url` is answered with.

    `token` is sent to the scheme, host and port of `url` alone. A redirect
    within them is followed with it; one that ends anywhere else is refused
    with a `URLError`, and the token is not sent there.
    """
    server = _origin(url)
    for _ in range(_REDIRECTS + 1):
        headers = {"Accept": "application/json", "User-Agent": agent}
        request = urllib.request.Request(url, headers=headers, method="GET")
        if token is not None:
            # urllib copies an ordinary header to wherever it is redirected.
            request.add_unredirected_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as reply:
                answer = reply.status, reply.reason, reply.read()
                answered_at = reply.geturl()
        except urllib.error.HTTPError as failure:
            answer = failure.code, failure.reason, failure.read() if failure.fp else b""
            answered_at = failure.geturl()
        if token is None or answered_at == url:
            return answer
        if _origin(answered_at) != server:
            scheme, host, port = _origin(answered_at)
            raise urllib.error.URLError(
                f"it redirects to {scheme}://{host}:{port}, and a token is sent only to the "
                f"server it was given for"
            )
        # Redirected within the server, where it was asked without the token.
        url = answered_at
    raise urllib.error.URLError("it redirects too many times")


def _origin(url: str) -> tuple[str, str | None, int | None]:
    """The scheme, host and port of `url`."""
    parts = urllib.parse.urlsplit(url)
    return parts.scheme, parts.hostname, parts.port or {"http": 80, "https": 443}.get(parts.scheme)


def _override_params(overrides: Overrides | None) -> list[tuple[str, str]]:
    return [(f"override.{name}", value) for name, value in sorted((overrides or {}).items())]


def _object(value: Any, path: str, security: str) -> dict[str, Any]:
    """What `data` holds for one id: an object, or nothing where it is left out."""
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise _shape(path, f"data.{security} is not an object")
    return value


def _value(value: Any, path: str, security: str, field: str) -> Value | None:
    """A value as a row carries it; `None` where it is left out or null."""
    if value is None:
        return None
    if isinstance(value, (bool, int, float, str)):
        return value
    raise _shape(path, f"{security}.{field} is not a number, a string or a boolean")


def _print(entry: Any, security: str, field: str) -> Row | None:
    """One history entry as a dated row; `None` where its value is null."""
    if not isinstance(entry, dict) or "date" not in entry:
        raise _shape("/v1/history", f"a print of {security}.{field} has no date")
    try:
        date = datetime.date.fromisoformat(str(entry["date"]))
    except ValueError:
        raise _shape(
            "/v1/history", f"a print of {security}.{field} is dated {entry['date']!r}"
        ) from None
    value = _value(entry.get("value"), "/v1/history", security, field)
    return None if value is None else Row(security, field, date, value)


def _shape(path: str, why: str) -> CustomApiError:
    return CustomApiError(f"{path} answered a body this API does not define: {why}")


def _quoted(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= _BODY_QUOTED else text[:_BODY_QUOTED] + "..."
