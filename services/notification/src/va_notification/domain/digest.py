"""Der Depotbericht als Mail (D7.5, BER-03, BER-11; docs/architecture/depot/berichte.md).

``render_digest`` macht aus den Bausteinen von portfolio (``DigestPreparedV1``) Betreff, HTML,
Klartext und die CSV der Positionen:

- Daten und Uhrzeiten in der Zeitzone des Abos, Betraege deutsch (``1.234,56 €``).
- HTML aus ``digest.html.j2`` mit ``autoescape``; Links nur ``http(s)`` (sonst nur die Schlagzeile).
- Footer mit Datenstand (Kurse, Bewertungslauf) und Disclaimer: keine Anlageempfehlung.
- CSV wie die des Marktberichts: BOM, ``;``, Dezimalkomma, LF; nur mit Positionen.

Kein Zugriff auf Zeit oder Umgebung: ``now`` und ``version`` kommen vom Aufrufer, damit der
Golden-Master byte-gleich bleibt.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from importlib import resources
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from jinja2 import Template

if TYPE_CHECKING:
    from collections.abc import Sequence

    from va_contracts.digest import DigestDepotV1, DigestMarketV1
    from va_contracts.events.v1 import DigestPreparedV1

TEMPLATE = Template(
    resources.files("va_notification")
    .joinpath("templates", "digest.html.j2")
    .read_text(encoding="utf-8"),
    autoescape=True,
    trim_blocks=True,  # ohne Leerzeilen der Bloecke: kuerzeres HTML in der Mail
    lstrip_blocks=True,
)
DASH = "\u2013"  # Gedankenstrich: kein Wert
MODULES = {
    "overview": "Überblick",
    "hints": "Hinweise",
    "scores": "Scores",
    "news": "News",
    "maturities": "Fälligkeiten",
    "market": "Markt",
}
SEVERITIES = {"critical": "Kritisch", "warning": "Warnung", "info": "Info"}
NEWS_KINDS = {
    "adhoc": "Ad-hoc",
    "directors_dealings": "Eigengeschäft",
    "voting_rights": "Stimmrechte",
    "company": "Unternehmen",
    "press": "Presse",
}
MANDATORY = ("adhoc", "directors_dealings", "voting_rights")
EVENTS = {"maturity": "Fälligkeit", "coupon": "Kupon"}
ASSET_CLASSES = {
    "equity": "Aktien",
    "etf": "ETFs",
    "fund": "Fonds",
    "bond": "Anleihen",
    "cash": "Kasse",
    "other": "Sonstiges",
}
CSV_HEADER = (
    "Depot",
    "ISIN",
    "Name",
    "Anlageklasse",
    "Menge",
    "Einheit",
    "Kurs",
    "Währung",
    "Kursdatum",
    "Wert EUR",
    "Einstand EUR",
    "Differenz EUR",
)
UNITS = {"pieces": "Stück", "nominal": "Nennwert"}
# D7.7 (BER-10): Die Sofortmeldung ist ein Bericht mit Hinweisen und News, sie heisst nur anders
TITLES = {"scheduled": "Depotbericht", "manual": "Depotbericht", "alert": "Sofortmeldung"}


@dataclass(frozen=True)
class _Parts:
    """Was das Rendern braucht: Zeitraum, Zeitzone, Depots, Markt."""

    period_from: datetime
    period_to: datetime
    timezone: str
    depots: list[DigestDepotV1]
    market: DigestMarketV1 | None


@dataclass(frozen=True)
class DigestMail:
    subject: str
    html: str
    text: str
    csv_filename: str | None
    csv_bytes: bytes | None


def _german(value: Decimal | float, places: int = 2) -> str:
    text = f"{value:,.{places}f}"
    return text.replace(",", "\x00").replace(".", ",").replace("\x00", ".")


def eur(value: Decimal | None) -> str:
    return DASH if value is None else f"{_german(value)} €"


def percent(value: float | None, places: int = 0) -> str:
    return DASH if value is None else f"{_german(value * 100, places)} %"


def day(value: date | None) -> str:
    return DASH if value is None else value.strftime("%d.%m.%Y")


def _web(url: str) -> str | None:
    return url if url.lower().startswith(("http://", "https://")) else None


# Zellen, die eine Tabellenkalkulation als Formel liest; Namen kommen auch aus fremden Quellen
FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def _cell(text: str | None) -> str:
    if not text:
        return ""
    return f"'{text}" if text.startswith(FORMULA_START) else text


def _csv_number(value: Decimal | None) -> str:
    return "" if value is None else str(value).replace(".", ",")


class _Local:
    def __init__(self, timezone: str) -> None:
        self._zone = ZoneInfo(timezone)

    def day(self, moment: datetime) -> str:
        return moment.astimezone(self._zone).strftime("%d.%m.%Y")

    def time(self, moment: datetime) -> str:
        return moment.astimezone(self._zone).strftime("%d.%m.%Y, %H:%M Uhr")


def _depot(depot: DigestDepotV1, local: _Local) -> dict[str, Any]:
    view: dict[str, Any] = {
        "name": depot.name,
        "kind": depot.kind,
        "missing": [MODULES[m] for m in depot.missing],
        "overview": None,
        "hints": None,
        "scores": None,
        "news": None,
        "maturities": None,
    }
    if (o := depot.overview) is not None:
        view["overview"] = {
            "value": eur(o.value_eur),
            "cost_basis": eur(o.cost_basis_eur),
            "difference": eur(o.difference_eur),
            "start_value": eur(o.start_value_eur),
            "price_date": day(o.price_date),
            "complete": o.complete,
            "allocation": [
                {
                    "key": ASSET_CLASSES.get(s.key, s.key),
                    "value": eur(s.value_eur),
                    "weight": percent(s.weight, 1),
                }
                for s in o.allocation
            ],
        }
    if (h := depot.hints) is not None:
        view["hints"] = {
            group: [
                {
                    "severity": hint.severity,
                    "severity_label": SEVERITIES[hint.severity],
                    "title": hint.title,
                    "subject": hint.subject,
                }
                for hint in hints
            ]
            for group, hints in (("new", h.new), ("existing", h.existing), ("resolved", h.resolved))
        }
    if depot.scores is not None:
        view["scores"] = [
            {
                "name": s.name or s.symbol,
                "before": percent(s.percentile_before),
                "now": percent(s.percentile),
                "trap": s.value_trap_flag,
                "trap_new": s.value_trap_new,
                "as_of": day(s.as_of),
            }
            for s in depot.scores
        ]
    if depot.news is not None:
        view["news"] = [
            {
                "kind": NEWS_KINDS.get(n.kind, n.kind),
                "mandatory": n.kind in MANDATORY,
                "published": local.time(n.published_at),
                "url": _web(n.url),
                "title": n.title,
                "source": n.source,
                "main": n.main,
            }
            for n in depot.news
        ]
    if depot.maturities is not None:
        view["maturities"] = [
            {
                "on": day(m.on),
                "name": m.name or m.isin,
                "event": EVENTS[m.event],
                "value": eur(m.value_eur),
            }
            for m in depot.maturities
        ]
    return view


def _market(market: DigestMarketV1 | None) -> dict[str, Any] | None:
    if market is None:
        return None

    def titles(items: Any) -> list[dict[str, Any]]:
        return [
            {
                "rank": t.rank or DASH,
                "name": t.name or t.symbol,
                "trap": t.value_trap_flag,
                "composite": DASH if t.composite_score is None else _german(t.composite_score, 3),
                "percentile": percent(t.composite_percentile),
            }
            for t in items
        ]

    return {"as_of": day(market.as_of), "top": titles(market.top), "flop": titles(market.flop)}


def _data_as_of(prepared: _Parts) -> str:
    """Wie alt die Daten hoechstens sind: aeltester Kurs der Depots, Bewertungslauf des Markts."""
    prices = [
        d.overview.price_date for d in prepared.depots if d.overview and d.overview.price_date
    ]
    parts = []
    if prices:
        parts.append(f"Kurse vom {day(min(prices))}")
    scores = [s.as_of for d in prepared.depots for s in d.scores or []]
    if prepared.market is not None:
        scores.append(prepared.market.as_of)
    if scores:
        parts.append(f"Scores vom {day(max(scores))}")
    return ", ".join(parts) or "ohne Marktdaten"


def _csv(prepared: _Parts) -> bytes | None:
    rows = [
        (depot.name, p)
        for depot in prepared.depots
        if depot.overview is not None
        for p in depot.overview.positions
    ]
    if not rows:
        return None
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, delimiter=";", lineterminator="\n")
    writer.writerow(CSV_HEADER)
    for name, p in rows:
        writer.writerow(
            (
                _cell(name),
                p.isin,
                _cell(p.name),
                ASSET_CLASSES.get(p.asset_class or "", p.asset_class or ""),
                _csv_number(p.quantity),
                UNITS[p.unit],
                _csv_number(p.price),
                p.price_currency or "",
                "" if p.price_date is None else p.price_date.isoformat(),
                _csv_number(p.value_eur),
                _csv_number(p.cost_basis_eur),
                _csv_number(p.difference_eur),
            )
        )
    return ("﻿" + buffer.getvalue()).encode("utf-8")


def render_digest(prepared: DigestPreparedV1, *, now: datetime, version: str) -> DigestMail:
    return render_parts(
        period_from=prepared.period_from,
        period_to=prepared.period_to,
        timezone=prepared.timezone,
        depots=prepared.depots,
        market=prepared.market,
        now=now,
        version=version,
        title=TITLES[prepared.kind],
    )


def render_parts(
    *,
    period_from: datetime,
    period_to: datetime,
    timezone: str,
    depots: Sequence[DigestDepotV1],
    market: DigestMarketV1 | None,
    now: datetime,
    version: str,
    title: str = TITLES["scheduled"],
) -> DigestMail:
    """D7.6: dasselbe aus den Teilen, auch fuer die Vorschau ohne Slot."""
    prepared = _Parts(period_from, period_to, timezone, list(depots), market)
    local = _Local(prepared.timezone)
    end = local.day(prepared.period_to)
    names = [d.name for d in prepared.depots]
    subject = f"{title} {end}" + (f" {DASH} {names[0]}" if len(names) == 1 else "")
    csv_bytes = _csv(prepared)
    context = {
        "subject": subject,
        "title": title,
        "period_from": local.time(prepared.period_from),
        "period_to": local.time(prepared.period_to),
        "created": local.time(now),
        "depots": [_depot(d, local) for d in prepared.depots],
        "market": _market(prepared.market),
        "data_as_of": _data_as_of(prepared),
        "version": version,
        "has_csv": csv_bytes is not None,
    }
    html = TEMPLATE.render(**context)
    text = (
        f"{subject}\n\nZeitraum: {context['period_from']} bis {context['period_to']}\n"
        f"Depots: {', '.join(names)}\n\n"
        "Dieser Bericht enthält HTML. Bitte in einem Mail-Client mit HTML-Anzeige öffnen.\n"
        "Keine Anlageempfehlung.\n"
    )
    filename = (
        None
        if csv_bytes is None
        else f"depotbericht-{prepared.period_to.astimezone(ZoneInfo(prepared.timezone)):%Y-%m-%d}.csv"
    )
    return DigestMail(subject, html, text, filename, csv_bytes)
