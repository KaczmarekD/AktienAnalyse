"""Request/Reply von market-data (D2.1): Wertpapiere suchen und aufloesen fuer das web-api.

Eine unbekannte ISIN ist eine leere Antwort (das web-api macht daraus 404), eine falsche
Pruefziffer der Fehler ``invalid``. Die Suche schreibt nichts, die Aufloesung speichert Wertpapier,
Stammdaten und Listings im Schema ``market_data``.

Seit F3.2b die Wertlinie eines Titels, aus dem Speicher gerechnet; ein unbekannter Titel ist eine
leere Antwort.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

from va_contracts.rpc.v1 import (
    SECURITIES_RESOLVE,
    SECURITIES_SEARCH,
    VALUE_HISTORY,
    RpcErrorV1,
    SecurityResolveReplyV1,
    SecurityResolveRequestV1,
    SecuritySearchReplyV1,
    SecuritySearchRequestV1,
    ValueHistoryReplyV1,
    ValueHistoryRequestV1,
)
from va_contracts.securities import SecurityHitV1

from .mapping import listing_v1, security_v1, value_history_v1

if TYPE_CHECKING:
    from collections.abc import Callable

    from va_contracts.rpc.v1 import RpcReplyV1, RpcSpec

    from ..application.securities import ResolvedSecurity
    from ..domain.securities import SecurityHit
    from ..domain.value_history import ValueHistory


class Securities(Protocol):
    def search(self, query: str) -> list[SecurityHit]: ...

    def resolve(self, isin: str, symbol: str | None = None) -> ResolvedSecurity | None: ...


class ValueHistories(Protocol):
    def value_history(self, symbol: str) -> ValueHistory | None: ...


def handlers(
    securities: Securities, values: ValueHistories | None = None
) -> dict[RpcSpec[Any, Any], Callable[[Any], RpcReplyV1]]:
    def search(request: SecuritySearchRequestV1) -> SecuritySearchReplyV1:
        return SecuritySearchReplyV1(
            hits=[
                SecurityHitV1(
                    isin=hit.isin,
                    name=hit.name,
                    asset_class=hit.asset_class,
                    listings=[listing_v1(listing) for listing in hit.listings],
                    source=hit.source,
                )
                for hit in securities.search(request.query)
            ]
        )

    def resolve(request: SecurityResolveRequestV1) -> SecurityResolveReplyV1:
        try:
            resolved = securities.resolve(request.isin, request.symbol)
        except ValueError as e:
            return SecurityResolveReplyV1(error=RpcErrorV1(code="invalid", message=str(e)))
        return SecurityResolveReplyV1(security=None if resolved is None else security_v1(resolved))

    found: dict[RpcSpec[Any, Any], Callable[[Any], RpcReplyV1]] = {
        SECURITIES_SEARCH: search,
        SECURITIES_RESOLVE: resolve,
    }
    if values is not None:

        def value_history(request: ValueHistoryRequestV1) -> ValueHistoryReplyV1:
            history = values.value_history(request.symbol)
            return ValueHistoryReplyV1(
                history=None if history is None else value_history_v1(history)
            )

        found[VALUE_HISTORY] = value_history
    return found
