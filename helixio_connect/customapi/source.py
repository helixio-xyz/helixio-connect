"""`CustomApiSource`: a helixio data source answered by a market data API server.

The server keeps the contract in `docs/customapi.md`. The source runs the same
engine as `BloombergSource`, with an `HttpTransport` in place of the Terminal,
so it keeps the same contract: absence is a gap, a failure is raised, every
value is stamped with the date it was observed, and only mapped keys are asked.

Its mapping is the user's alone: no shipped row and no shipped recipe lies
beneath it, since the shipped rows name Bloomberg securities. A curve with no
recipe of the user's is built with helixio's own.

Strips of generic pillars (the n-th meeting, the n-th futures contract) are
read as they are for Bloomberg, from the generic ids the contract describes.
This version reads no bond, which needs reference data the API does not define
yet; a mapping that states bond rules is refused when the source is built.
"""

from __future__ import annotations

import os
import urllib.parse
from collections.abc import Sequence
from typing import Any

from ..bloomberg.mapping import Mapping
from ..bloomberg.settings import MappingError
from ..bloomberg.transport import Transport
from ..completeness import MAX_QUOTE_AGE, Incomplete, OldQuotes
from ..source_base import LiveSource
from ..vendors import CUSTOMAPI
from .transport import HttpTransport

#: The table sections that state how bonds are read and translated.
_BOND_SECTIONS = frozenset(
    {
        "bond_fields",
        "day_count",
        "frequency",
        "calc_type",
        "fixed_to_floating_calc_type",
        "floating_index",
        "calc_type_day_count",
        "coupon_step_days",
        "discount_quoted_calc_type",
        "inflation_index",
        "linker_calc_type",
    }
)

#: The hosts a token may be sent to over plain HTTP: this machine.
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class CustomApiSource(LiveSource):
    """A helixio data source that answers from a helixio market data API server.

    `base_url` is where the server's `/v1` paths are served from. `mapping` is
    the user's mapping: the path of a file, a list of them layered in order, or
    a `Mapping` to use as given. `token_env` names the environment variable
    holding a bearer token, read on the first fetch and never stored; a token
    is sent only over https, or to this machine. `timeout` is in seconds, per
    request.

    The source holds configuration only and makes no request until its first
    fetch. A `transport` passed here, such as a `FakeTransport`, is kept as
    given. `cache=True` keeps responses in memory. Set `cache=False` to
    ask the provider on every fetch. A refresh always asks the provider.

    A curve with missing points is refused. Set `incomplete="warn"` to accept
    it and read what is missing from `last_report`.

    A quote last updated more than `max_quote_age` business days ago is listed
    in `last_report.old`. Set `old_quotes="raise"` to refuse it.
    """

    vendor = CUSTOMAPI

    def __init__(
        self,
        base_url: str,
        mapping: Mapping | str | os.PathLike[str] | Sequence[str | os.PathLike[str]],
        token_env: str | None = None,
        timeout: float = 30.0,
        transport: Transport | None = None,
        cache: bool = True,
        incomplete: Incomplete = "raise",
        max_quote_age: int | None = MAX_QUOTE_AGE,
        old_quotes: OldQuotes = "warn",
    ) -> None:
        if mapping is None:
            raise MappingError(
                "a CustomApi source has no shipped mapping: name your mapping file, as mapping=..."
            )
        loaded = mapping if isinstance(mapping, Mapping) else Mapping.load(mapping, shipped=False)
        refuse_unservable(loaded)
        _check_token_route(base_url, token_env)
        super().__init__(loaded, transport, cache, incomplete, max_quote_age, old_quotes)
        self.base_url = base_url.rstrip("/")
        self.token_env = token_env
        self.timeout = timeout

    def _build_transport(self) -> Transport:
        return HttpTransport(self.base_url, self.token_env, self.timeout)

    def _settings(self) -> tuple[Any, ...]:
        return (self.base_url, self.token_env, self.timeout)

    def __repr__(self) -> str:
        via = type(self._given).__name__ if self._given is not None else self.base_url
        return f"CustomApiSource({self.mapping!r}, via {via})"


def refuse_unservable(mapping: Mapping) -> None:
    """Raises `MappingError`, naming the file and the entry, for what a
    CustomApi mapping states that this version cannot serve: a bond rule or
    translation table, or an id holding a comma, which the API cannot list."""
    for entry in mapping.entries():
        if entry.section in _BOND_SECTIONS or (
            entry.section == "rules" and entry.name.startswith("bond_")
        ):
            raise MappingError(f"{entry.where()}: a CustomApi source reads no bonds yet")
    for row in mapping.rows():
        if "," in row.security:
            raise MappingError(
                f"{row.where()}: the id {row.security!r} holds a comma, which the API cannot list"
            )
    for credit in mapping.credit_entries():
        for tenor, security in credit.pillars:
            if "," in security:
                raise MappingError(
                    f"{credit.where()}, {tenor}: the id {security!r} holds a comma, "
                    f"which the API cannot list"
                )


def _check_token_route(base_url: str, token_env: str | None) -> None:
    """Refuses a token bound for another machine over plain HTTP."""
    parts = urllib.parse.urlsplit(base_url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(f"{base_url!r} is not an http or https URL")
    if token_env is not None and parts.scheme != "https" and parts.hostname not in _LOCAL_HOSTS:
        raise ValueError(
            f"{base_url} is plain http: a token is sent only over https or to localhost"
        )
