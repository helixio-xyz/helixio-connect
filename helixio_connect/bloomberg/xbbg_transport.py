"""The default transport: a local Bloomberg Terminal, reached through xbbg.

This is the only module that imports xbbg. It holds configuration only and
opens its connection on the first request, so a source carrying it pickles
and reconnects in a worker.
"""

from __future__ import annotations

import contextlib
import datetime
import logging
import threading
from collections.abc import Callable, Sequence
from typing import Any

from .transport import BloombergError, Overrides, Row, Value

log = logging.getLogger(__name__)

#: The field xbbg reports a rejected security under.
_SECURITY_ERROR = "__SECURITY_ERROR__"

#: The typed value columns of xbbg's `long_typed` format, in reading order.
_VALUE_COLUMNS = (
    "value_f64",
    "value_i64",
    "value_str",
    "value_bool",
    "value_date",
    "value_ts",
    "value_time",
)

#: The columns xbbg adds to a bulk row; every other column is a sub-field.
_BULK_KEYS = ("security", "ticker", "field")


def _check_history_limit(message: str) -> None:
    """Act only on explicit provider signals. Empty history can be legitimate."""
    normalized = " ".join(message.upper().replace("_", " ").split())
    limits = ("DAILY", "MONTHLY", "DOWNLOAD", "USAGE", "DATA", "REQUEST", "RATE")
    if "QUOTA EXCEEDED" in normalized or any(
        f"{kind} LIMIT {status}" in normalized
        for kind in limits
        for status in ("EXCEEDED", "REACHED")
    ):
        raise BloombergError(
            "Bloomberg rejected the historical request due to a usage limit. "
            "Check applicable limits with Bloomberg Support before trying again."
        )


class XbbgTransport:
    """Requests to a Terminal's `bbcomm` over the Desktop API.

    `timeout` is in seconds and applies to each request. No history fill
    option is ever sent, so a date with no print returns no row.
    """

    def __init__(
        self,
        host: str = "localhost",
        port: int = 8194,
        timeout: float = 30.0,
        *,
        _local_client: Any = None,
        engine_factory: Callable[[], contextlib.AbstractContextManager[Any]] | None = None,
    ) -> None:
        self._local_client = _local_client
        self.host = host
        self.port = port
        self.timeout = timeout
        self._engine_factory = engine_factory
        self._history_warned = False
        self._engine: contextlib.AbstractContextManager[Any] | None = None

    def _client(self) -> Any:
        return self._local_client if self._local_client is not None else _xbbg()

    @property
    def connected(self) -> bool:
        """Whether a connection has been opened."""
        return self._engine is not None

    def __getstate__(self) -> dict[str, Any]:
        state = dict(self.__dict__)
        state["_engine"] = None
        state["_history_warned"] = False
        return state

    def __repr__(self) -> str:
        return f"XbbgTransport(host={self.host!r}, port={self.port}, timeout={self.timeout})"

    # --- the transport ------------------------------------------------------

    def reference(
        self,
        securities: Sequence[str],
        fields: Sequence[str],
        overrides: Overrides | None = None,
    ) -> list[Row]:
        xbbg = self._client()

        table = self._request(
            lambda: xbbg.bdp(
                list(securities),
                list(fields),
                format="long_typed",
                backend="native",
                include_security_errors=True,
                **_keywords(overrides),
            ),
            "reference",
        )
        rows = []
        for raw in table.to_pylist():
            security, field = _security(raw), raw["field"]
            if field == _SECURITY_ERROR:
                log.warning("Bloomberg rejected %s: %s", security, raw.get("value_str"))
                continue
            value = _value(raw)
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
        xbbg = self._client()

        table = self._request(
            lambda: xbbg.bdh(
                list(securities),
                list(fields),
                start_date=start,
                end_date=end,
                format="long_typed",
                backend="native",
                **_keywords(overrides),
            ),
            "history",
        )
        rows = []
        for raw in table.to_pylist():
            if raw.get("field") in (_SECURITY_ERROR, "__RESPONSE_ERROR__", "__FIELD_ERROR__"):
                _check_history_limit(str(raw.get("value_str", "")))
                continue
            value, date = _value(raw), _date(raw.get("date"))
            if value is not None and date is not None:
                rows.append(Row(_security(raw), raw["field"], date, value))
        return rows

    def bulk(
        self,
        security: str,
        field: str,
        overrides: Overrides | None = None,
    ) -> list[Row]:
        xbbg = self._client()

        table = self._request(
            lambda: xbbg.bds(security, field, backend="native", **_keywords(overrides)),
            "bulk",
        )
        return [
            Row(security, field, None, {k: v for k, v in raw.items() if k not in _BULK_KEYS})
            for raw in table.to_pylist()
        ]

    # --- the connection -----------------------------------------------------

    def _request(self, call: Callable[[], Any], what: str) -> Any:
        xbbg = self._client()

        engine = self._connect()
        if self._local_client is None and what == "history" and not self._history_warned:
            log.warning(
                "Bloomberg may impose daily, monthly or other historical download limits. "
                "One operation can make multiple requests. Remaining allowance is unknown. "
                "Check applicable limits with Bloomberg Support."
            )
            self._history_warned = True

        def scoped() -> Any:
            with engine:
                return call()

        timed_out = (
            f"the Bloomberg {what} request to {self.host}:{self.port} "
            f"timed out after {self.timeout:g}s"
        )
        try:
            # xbbg's own request timeout is set on the engine, but it was seen
            # not to fire on a reference request; the deadline here always does.
            if self._local_client is not None:
                return scoped()
            return _within(scoped, self.timeout)
        except TimeoutError as exc:
            raise BloombergError(timed_out) from exc
        except xbbg.BlpTimeoutError as exc:
            raise BloombergError(timed_out) from exc
        except xbbg.BlpError as exc:
            if what == "history":
                _check_history_limit(str(exc))
            raise BloombergError(
                f"the Bloomberg {what} request to {self.host}:{self.port} failed: {exc}"
            ) from exc

    def _connect(self) -> contextlib.AbstractContextManager[Any]:
        if self._engine is None:
            xbbg = self._client()

            if self._local_client is not None:
                self._engine = contextlib.nullcontext()
                return self._engine
            factory = self._engine_factory or self._open
            try:
                self._engine = factory()
            except xbbg.BlpError as exc:
                raise BloombergError(
                    f"cannot connect to Bloomberg at {self.host}:{self.port}: {exc}. "
                    "Is the Terminal logged in and bbcomm running?"
                ) from exc
        return self._engine

    def _open(self) -> contextlib.AbstractContextManager[Any]:
        xbbg = self._client()

        engine: contextlib.AbstractContextManager[Any] = xbbg.Engine(
            host=self.host,
            port=self.port,
            key_column="security",
            request_timeout_ms=int(self.timeout * 1000),
        )
        return engine


def _within(call: Callable[[], Any], seconds: float) -> Any:
    """`call()`, or `TimeoutError` if it has not returned within `seconds`.

    The call runs on a daemon thread. One that overruns is abandoned, not
    cancelled: its answer, if it ever comes, is discarded.
    """
    outcome: dict[str, Any] = {}

    def work() -> None:
        try:
            outcome["value"] = call()
        except BaseException as exc:  # noqa: BLE001 - re-raised on the calling thread
            outcome["error"] = exc

    thread = threading.Thread(target=work, name="helixio-connect-request", daemon=True)
    thread.start()
    thread.join(seconds)
    if thread.is_alive():
        raise TimeoutError(f"no answer within {seconds:g}s")
    if "error" in outcome:
        raise outcome["error"]
    return outcome["value"]


def _keywords(overrides: Overrides | None) -> dict[str, Any]:
    return dict(overrides or {})


def _security(raw: dict[str, Any]) -> str:
    return str(raw["security"] if "security" in raw else raw["ticker"])


def _value(raw: dict[str, Any]) -> Value | None:
    for column in _VALUE_COLUMNS:
        value = raw.get(column)
        if value is not None:
            return value  # type: ignore[no-any-return]
    return None


def _date(value: Any) -> datetime.date | None:
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    if isinstance(value, str):
        return datetime.date.fromisoformat(value[:10])
    return None


def _xbbg() -> Any:
    """The xbbg module, or a `BloombergError` saying how to install it.

    Only the live Bloomberg transport needs xbbg.
    """
    try:
        import xbbg
    except ImportError as exc:
        raise BloombergError(
            "cannot reach Bloomberg: the xbbg library is not installed. "
            'Install it with: pip install "helixio-connect[bloomberg]"'
        ) from exc
    return xbbg
