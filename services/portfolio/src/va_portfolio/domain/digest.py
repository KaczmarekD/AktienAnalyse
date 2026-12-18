"""Bausteine der Depotberichte (D7.4, BER-03; docs/architecture/depot/berichte.md), reine Funktionen.

Was ``application.digest`` aus Speicher und Kopien der Marktdaten liest, wird hier zu den Teilen
eines Berichts:

- Hinweise: neu im Zeitraum, weiterhin bestehend (nur Warnung und Kritisch), im Zeitraum erledigt
  (``hint_changes``), aus dem Lauf, der am Ende des Zeitraums galt, und den Laeufen dazwischen.
  Ein „Wertpapier nicht erkannt“, das im Zeitraum kam und ging, ist nicht erledigt (F06);
  ``hint_isins`` nennt die Wertpapiere, deren Namen der Bericht braucht.
- Scores: Composite-Perzentil zum Beginn gegen jetzt, ab ``SCORE_STEP`` Abstand, dazu neue
  Value-Traps (``score_changes``).
- News: je Meldung ein Eintrag mit allen Positionen, Pflichtmitteilungen zuerst, dann Hauptthemen,
  dann die neuesten (``digest_news``).
- Faelligkeiten und Kupons der Anleihen nach dem Ende des Zeitraums (``maturities``).
- Markt: Top und Flop des Rankings eines Bewertungslaufs (``market_titles``).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import TYPE_CHECKING

from va_contracts.digest import (
    MARKET_TITLES,
    MATURITY_DAYS,
    MAX_NEWS,
    SCORE_STEP,
    DigestMaturityV1,
    DigestNewsV1,
    DigestScoreV1,
    DigestTitleV1,
)

from .hints import NEWS_KINDS, SEVERITY_ORDER

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from .analysis import BondPosition
    from .hints import StoredRun, TrackedHint
    from .news import NewsMention
    from .valuation import Score

WARNINGS = ("warning", "critical")  # bestehende Hinweise nur ab dieser Schwere
EPSILON = 1e-9  # Gleitkomma: 0.72 - 0.62 ist knapp unter 0.1
# F06: „Wertpapier nicht erkannt“ besteht beim Speichern nur, bis die Stammdaten da sind; kam und
# ging er im Zeitraum, steht er nicht unter „Erledigt“
SHORT_LIVED = frozenset({"HIN-D03"})
ISIN = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}\d$")


def hint_isins(hints: Iterable[TrackedHint]) -> set[str]:
    """F06: die Wertpapiere, um die es geht: ISIN, beide ETFs einer Ueberschneidung (HIN-E02),
    die Position einer Meldung (HIN-N01/N02, ``<ISIN>@<news_id>``)."""
    found: set[str] = set()
    for tracked in hints:
        subject = tracked.hint.subject
        parts = (
            subject.split("+")
            if tracked.hint.rule == "HIN-E02"
            else [subject.split("@", maxsplit=1)[0]]
        )
        found.update(p for p in parts if ISIN.match(p))
    return found


@dataclass(frozen=True)
class HintChanges:
    new: list[TrackedHint]
    existing: list[TrackedHint]
    resolved: list[TrackedHint]


def _ordered(hints: Sequence[TrackedHint]) -> list[TrackedHint]:
    return sorted(
        hints, key=lambda t: (SEVERITY_ORDER[t.hint.severity], t.hint.rule, t.hint.subject)
    )


def hint_changes(end: StoredRun | None, during: Sequence[StoredRun]) -> HintChanges:
    """``end``: der Lauf, der am Ende des Zeitraums galt; ``during``: die Laeufe im Zeitraum.

    Neu: offen am Ende und im Zeitraum neu erschienen. Bestehend: offen am Ende, aelter, nur
    Warnung und Kritisch. Erledigt: im Zeitraum erledigt und am Ende nicht wieder offen.
    """
    open_at_end = {t.hint.key: t for t in (end.hints if end else []) if t.status != "resolved"}
    appeared = {t.hint.key for run in during for t in run.hints if t.status == "new"}
    resolved: dict[str, TrackedHint] = {}
    for run in during:
        for tracked in run.hints:
            short_lived = tracked.hint.rule in SHORT_LIVED and tracked.hint.key in appeared
            if tracked.status == "resolved" and not short_lived:
                resolved[tracked.hint.key] = tracked
    return HintChanges(
        new=_ordered([t for key, t in open_at_end.items() if key in appeared]),
        existing=_ordered(
            [
                t
                for key, t in open_at_end.items()
                if key not in appeared and t.hint.severity in WARNINGS
            ]
        ),
        resolved=_ordered([t for key, t in resolved.items() if key not in open_at_end]),
    )


def score_changes(
    now: Mapping[str, Score], before: Mapping[str, Score], *, step: float = SCORE_STEP
) -> list[DigestScoreV1]:
    """Aktien, deren Perzentil sich um mindestens ``step`` bewegt hat oder die neu als Value-Trap
    gelten; groesste Bewegung zuerst. Ohne Score zum Beginn (neu im Depot) gibt es keinen
    Vergleich."""
    changes: list[tuple[float, DigestScoreV1]] = []
    for isin, score in now.items():
        previous = before.get(isin)
        if previous is None:
            continue
        p_now, p_before = score.composite_percentile, previous.composite_percentile
        moved = (
            p_now is not None and p_before is not None and abs(p_now - p_before) >= step - EPSILON
        )
        trap_new = score.value_trap_flag and not previous.value_trap_flag
        if not moved and not trap_new:
            continue
        distance = abs(p_now - p_before) if p_now is not None and p_before is not None else 0.0
        changes.append(
            (
                distance,
                DigestScoreV1(
                    isin=isin,
                    symbol=score.symbol,
                    name=score.name,
                    percentile_before=p_before,
                    percentile=p_now,
                    value_trap_flag=score.value_trap_flag,
                    value_trap_new=trap_new,
                    as_of=score.as_of,
                ),
            )
        )
    changes.sort(key=lambda c: (-c[0], c[1].isin))
    return [change for _, change in changes]


def digest_news(mentions: Sequence[NewsMention], *, limit: int = MAX_NEWS) -> list[DigestNewsV1]:
    """Je Meldung ein Eintrag mit ihren Positionen; Pflichtmitteilungen (die Arten der Hinweise
    HIN-N01/N02) zuerst, dann Hauptthemen, dann die neuesten; nur Links ins Web."""
    grouped: dict[int, list[NewsMention]] = {}
    for mention in mentions:
        if mention.url.lower().startswith(("http://", "https://")):
            grouped.setdefault(mention.news_id, []).append(mention)
    items = []
    for news_id, group in grouped.items():
        first = group[0]
        items.append(
            DigestNewsV1(
                news_id=news_id,
                title=first.title,
                url=first.url,
                source=first.source,
                published_at=first.published_at,
                kind=first.kind,  # type: ignore[arg-type]
                isins=sorted({m.isin for m in group}),
                main=any(m.relevance == "main" for m in group),
            )
        )
    items.sort(
        key=lambda n: (
            n.kind not in NEWS_KINDS,
            not n.main,
            -n.published_at.timestamp(),
            -n.news_id,
        )
    )
    return items[:limit]


def maturities(
    bonds: Sequence[BondPosition],
    names: Mapping[str, str | None],
    *,
    after: date,
    days: int = MATURITY_DAYS,
) -> list[DigestMaturityV1]:
    """Faelligkeiten und naechste Kupons nach ``after`` (Ende des Zeitraums), hoechstens ``days``
    Tage spaeter; frueheste zuerst."""
    until = after + timedelta(days=days)
    found: list[DigestMaturityV1] = []
    for bond in bonds:
        for event, on in (("maturity", bond.maturity), ("coupon", bond.next_coupon)):
            if on is not None and after < on <= until:
                found.append(
                    DigestMaturityV1(
                        isin=bond.isin,
                        name=names.get(bond.isin),
                        event=event,  # type: ignore[arg-type]
                        on=on,
                        value_eur=bond.value_eur if event == "maturity" else None,
                    )
                )
    found.sort(key=lambda m: (m.on, m.isin, m.event))
    return found


def market_titles(
    universe: Sequence[Score], *, count: int = MARKET_TITLES
) -> tuple[list[DigestTitleV1], list[DigestTitleV1]]:
    """Top und Flop des Rankings: die besten und die schlechtesten Raenge mit Composite."""
    ranked = sorted((s for s in universe if s.rank is not None), key=lambda s: s.rank or 0)
    titles = [
        DigestTitleV1(
            rank=s.rank,
            symbol=s.symbol,
            name=s.name,
            isin=s.isin,
            composite_score=s.composite_score,
            composite_percentile=s.composite_percentile,
            value_trap_flag=s.value_trap_flag,
        )
        for s in ranked
        if s.composite_score is not None
    ]
    top = titles[:count]
    flop = [t for t in reversed(titles[count:]) if t not in top][:count]
    return top, flop
