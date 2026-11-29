"""Arten, Herkunft und Relevanz einer Meldung (D6.3, docs/architecture/depot/news.md).

Dieselben Werte wie in ``va_market_data.domain.news``; ein Test haelt beide gleich. Hier, damit
Events (``marketdata.news.collected``) und portfolio (News je Depot, D6.4) sie teilen.
"""

from __future__ import annotations

from typing import Literal

NewsKind = Literal["adhoc", "directors_dealings", "voting_rights", "company", "press"]
NewsMatchedBy = Literal["source_symbol", "disclosure", "name"]
NewsRelevance = Literal["main", "mention"]

__all__ = ["NewsKind", "NewsMatchedBy", "NewsRelevance"]
