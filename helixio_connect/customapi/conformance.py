"""Checking a server against the helixio market data API contract.

`check` asks a server what the contract says it must answer, and says check
by check whether it did: the shape of each answer, that what it does not hold
is left out and not filled, and that the requests it must refuse are refused.
It is what `helixio-connect check-api` runs, so a server of your own, or a
fork of the example server, can be checked with only helixio-connect.

It needs one id and field the server is known to hold, and a date it holds a
print of that field on; without a date, the thirty days to today are asked.
"""

from __future__ import annotations

import datetime
import json
import os
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from typing import Any

from .transport import API_NAME, API_VERSION

#: The most ids the too-many-ids check will list in one URL.
_MOST_LISTED = 2000


@dataclass(frozen=True)
class Check:
    """One check of the contract, and what came of it."""

    name: str
    passed: bool | None
    """`True` or `False`; `None` where the check could not apply and was skipped."""
    detail: str

    def __str__(self) -> str:
        verdict = {True: "PASS", False: "FAIL", None: "SKIP"}[self.passed]
        return f"{verdict}  {self.name}: {self.detail}"


@dataclass(frozen=True)
class _Answer:
    status: int | None
    """`None` where no answer came."""
    body: Any
    error: str = ""


def check(
    base_url: str,
    *,
    known_id: str,
    known_field: str,
    known_date: datetime.date | None = None,
    token_env: str | None = None,
    timeout: float = 30.0,
) -> list[Check]:
    """Each check of the contract against the server at `base_url`, in order.

    `known_id` and `known_field` are a value the server holds today, and
    `known_date` a date it holds a print of it on. `token_env` names the
    environment variable holding a bearer token, where the server wants one;
    the auth check is then made too.
    """
    base = base_url.rstrip("/")
    token = os.environ.get(token_env) if token_env else None
    if token_env and not token:
        return [Check("token", False, f"the environment variable {token_env} holds no token")]
    unknown = f"helixio-check-unknown-{uuid.uuid4().hex[:8]}"
    end = known_date or datetime.date.today()
    start = known_date or end - datetime.timedelta(days=30)

    def get(path: str, params: list[tuple[str, str]], with_token: bool = True) -> _Answer:
        return _get(base, path, params, token if with_token else None, timeout)

    results: list[Check] = []
    health = get("/v1/health", [])
    results.append(_health(health))
    caps = health.body if results[-1].passed else {}
    max_ids = caps.get("max_ids", 1) if isinstance(caps, dict) else 1

    reference = get("/v1/reference", [("ids", known_id), ("fields", known_field)])
    results.append(_reference_known(reference, known_id, known_field))
    both = get("/v1/reference", [("ids", f"{known_id},{unknown}"), ("fields", known_field)])
    results.append(_left_out("reference leaves out an unknown id", both, unknown))

    window = [("start", start.isoformat()), ("end", end.isoformat())]
    history = get("/v1/history", [("ids", known_id), ("fields", known_field), *window])
    results.append(_history_known(history, known_id, known_field, start, end))
    unknown_history = get("/v1/history", [("ids", unknown), ("fields", known_field), *window])
    results.append(_left_out("history leaves out an unknown id", unknown_history, unknown))

    day_before = (end - datetime.timedelta(days=1)).isoformat()
    reversed_ = [("start", end.isoformat()), ("end", day_before)]
    answer = get("/v1/history", [("ids", known_id), ("fields", known_field), *reversed_])
    results.append(_status("history refuses a start after its end", answer, {400}))

    if isinstance(max_ids, int) and 0 < max_ids < _MOST_LISTED:
        many = ",".join(f"{unknown}-{i}" for i in range(max_ids + 1))
        answer = get("/v1/reference", [("ids", many), ("fields", known_field)])
        results.append(_status(f"reference refuses more than {max_ids} ids", answer, {400}))
    else:
        results.append(
            Check("reference refuses too many ids", None, f"max_ids is {max_ids}; not listed")
        )

    override = [("ids", known_id), ("fields", known_field), ("override.HELIXIO_CHECK", "1")]
    answer = get("/v1/reference", override)
    results.append(_status("an override the server does not support is refused", answer, {400}))

    if isinstance(caps, dict) and caps.get("bulk") is False:
        answer = get("/v1/bulk", [("id", known_id), ("field", known_field)])
        results.append(_status("bulk is 404 where health reports none", answer, {404}))

    if token is not None:
        answer = get("/v1/reference", [("ids", known_id), ("fields", known_field)], False)
        results.append(_status("a request without the token is refused", answer, {401, 403}))
    return results


def _health(answer: _Answer) -> Check:
    name = "health reports the API, its version and its capabilities"
    if answer.status != 200:
        return Check(name, False, _said(answer))
    body = answer.body
    if not isinstance(body, dict) or body.get("api") != API_NAME:
        return Check(name, False, f"api is not {API_NAME!r}: {_short(body)}")
    if body.get("version") != API_VERSION:
        return Check(name, False, f"version is {body.get('version')!r}, not {API_VERSION}")
    max_ids = body.get("max_ids")
    if isinstance(max_ids, bool) or not isinstance(max_ids, int) or max_ids < 1:
        return Check(name, False, f"max_ids is {max_ids!r}, not a positive integer")
    for flag in ("overrides", "bulk"):
        if not isinstance(body.get(flag), bool):
            return Check(name, False, f"{flag} is {body.get(flag)!r}, not a boolean")
    caps = f"max_ids {max_ids}, overrides {body['overrides']}, bulk {body['bulk']}"
    return Check(name, True, caps)


def _reference_known(answer: _Answer, known_id: str, field: str) -> Check:
    name = "reference answers a known id's field"
    data = _data(answer, dict)
    if isinstance(data, str):
        return Check(name, False, data)
    value = data.get(known_id, {}).get(field) if isinstance(data.get(known_id), dict) else None
    if isinstance(value, (bool, int, float, str)):
        return Check(name, True, f"{known_id}.{field} = {value!r}")
    return Check(name, False, f"data.{known_id}.{field} is {value!r}, not a value")


def _history_known(
    answer: _Answer, known_id: str, field: str, start: datetime.date, end: datetime.date
) -> Check:
    name = "history lists dated prints in order within the range"
    data = _data(answer, dict)
    if isinstance(data, str):
        return Check(name, False, data)
    held = data.get(known_id)
    prints = held.get(field) if isinstance(held, dict) else None
    if not isinstance(prints, list) or not prints:
        return Check(name, False, f"no prints of {known_id}.{field} from {start} to {end}")
    dates: list[datetime.date] = []
    for entry in prints:
        try:
            dates.append(datetime.date.fromisoformat(entry["date"]))
        except (TypeError, KeyError, ValueError):
            return Check(name, False, f"a print is not {{date, value}}: {_short(entry)}")
        if not isinstance(entry.get("value"), (bool, int, float, str, type(None))):
            return Check(name, False, f"a print's value is not a value: {_short(entry)}")
    if dates != sorted(set(dates)):
        return Check(name, False, "the prints are not in date order, once each")
    if dates[0] < start or dates[-1] > end:
        return Check(name, False, f"a print falls outside {start} to {end}")
    return Check(name, True, f"{len(dates)} prints from {dates[0]} to {dates[-1]}")


def _left_out(name: str, answer: _Answer, unknown: str) -> Check:
    data = _data(answer, dict)
    if isinstance(data, str):
        return Check(name, False, data)
    if unknown in data:
        return Check(name, False, f"{unknown} is answered as {_short(data[unknown])}, not left out")
    return Check(name, True, "left out")


def _status(name: str, answer: _Answer, wanted: set[int]) -> Check:
    if answer.status in wanted:
        return Check(name, True, f"answered {answer.status}")
    return Check(name, False, f"wanted {' or '.join(map(str, sorted(wanted)))}; {_said(answer)}")


def _data(answer: _Answer, kind: type) -> Any:
    """`data` of a 200 answer, or a string saying why there is none."""
    if answer.status != 200:
        return _said(answer)
    if not isinstance(answer.body, dict) or not isinstance(answer.body.get("data"), kind):
        return f"the answer has no {kind.__name__} under data: {_short(answer.body)}"
    return answer.body["data"]


def _said(answer: _Answer) -> str:
    if answer.status is None:
        return f"no answer: {answer.error}"
    return f"answered {answer.status}"


def _short(value: Any) -> str:
    text = json.dumps(value) if not isinstance(value, str) else value
    return text if len(text) <= 120 else text[:120] + "..."


def _get(
    base: str, path: str, params: list[tuple[str, str]], token: str | None, timeout: float
) -> _Answer:
    query = urllib.parse.urlencode(params, safe=",")
    url = f"{base}{path}" + (f"?{query}" if query else "")
    headers = {"Accept": "application/json", "User-Agent": "helixio-connect check-api"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers, method="GET")
    status: int | None
    try:
        with urllib.request.urlopen(request, timeout=timeout) as reply:
            status, raw = reply.status, reply.read()
    except urllib.error.HTTPError as failure:
        status, raw = failure.code, failure.read() if failure.fp else b""
    except (urllib.error.URLError, OSError) as failure:
        return _Answer(None, None, str(getattr(failure, "reason", failure)))
    try:
        return _Answer(status, json.loads(raw.decode("utf-8")) if raw else None)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return _Answer(status, raw[:120].decode("utf-8", "replace"))
