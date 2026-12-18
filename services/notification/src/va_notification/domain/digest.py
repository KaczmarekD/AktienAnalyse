"""Der Depotbericht als Mail (D7.5, BER-03, BER-11; docs/architecture/depot/berichte.md).

``render_digest`` macht aus den Bausteinen von portfolio (``DigestPreparedV1``) Betreff, HTML,
Klartext und die CSV der Positionen:

- Daten und Uhrzeiten in der Zeitzone des Abos, Betraege deutsch (``1.234,56 €``).
- HTML aus ``digest.html.j2`` mit ``autoescape``; Links nur ``http(s)`` (sonst nur die Schlagzeile).
- Hinweise nennen ihren Gegenstand wie das UI (``subject_label``): Namen statt ISINs, Anlageklassen
  und Sektoren auf Deutsch, das Depot selbst gar nicht (F06 der UI-Sichtung 12/2026).
- Fehlt einem Baustein die Grundlage, nennt sein Abschnitt den Grund (``MISSING``); den Markt ohne
  Ranking nur, wenn die Bausteine bekannt sind (F05).
- Footer mit Datenstand (Kurse, Bewertungslauf, was davon fehlt) und Disclaimer: keine
  Anlageempfehlung.
- CSV wie die des Marktberichts: BOM, ``;``, Dezimalkomma, LF; nur mit Positionen; Betraege in EUR
  mit zwei Nachkommastellen (F25).

Kein Zugriff auf Zeit oder Umgebung: ``now`` und ``version`` kommen vom Aufrufer, damit der
Golden-Master byte-gleich bleibt.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from importlib import resources
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from jinja2 import Template

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from va_contracts.digest import DigestDepotV1, DigestMarketV1
    from va_contracts.events.v1 import DigestPreparedV1
    from va_contracts.portfolio import HintV1

TEMPLATE = Template(
    resources.files("va_notification")
    .joinpath("templates", "digest.html.j2")
    .read_text(encoding="utf-8"),
    autoescape=True,
    trim_blocks=True,  # ohne Leerzeilen der Bloecke: kuerzeres HTML in der Mail
    lstrip_blocks=True,
)
DASH = "\u2013"  # Gedankenstrich: kein Wert
# F05: warum ein gewaehlter Baustein fehlt, in seinem Abschnitt; portfolio nennt ihn in ``missing``
# (Markt: kein Ranking in seinen Kopien)
MISSING = {
    "overview": "Keine Position hat einen Kurs; der Wert ist nur die Kasse.",
    "hints": "Für das Depot gibt es noch keine Analyse.",
    "scores": "Keine Position hat Scores.",
    "market": "Noch kein Ranking da: Top und Flop kommen mit dem nächsten Bewertungslauf.",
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
    # Schluessel der Allokation ohne Anlageklasse (wie ``SLICE`` im UI)
    "bonds": "Anleihen",
    "unknown": "ohne Angabe",
    "no_look_through": "ohne Durchschau",
}
# Sektoren von yfinance auf Deutsch, wie ``SECTORS`` in frontend/src/app/shared/format.ts
SECTORS = {
    "Basic Materials": "Grundstoffe",
    "Communication Services": "Kommunikation",
    "Consumer Cyclical": "Zyklischer Konsum",
    "Consumer Defensive": "Basiskonsum",
    "Energy": "Energie",
    "Financial Services": "Finanzen",
    "Healthcare": "Gesundheit",
    "Industrials": "Industrie",
    "Real Estate": "Immobilien",
    "Technology": "Technologie",
    "Utilities": "Versorger",
}
ISIN = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}\d$")
DEPOT = "depot"  # Gegenstand der Hinweise ueber das ganze Depot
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
    """Was das Rendern braucht: Zeitraum, Zeitzone, Depots, Markt; seit F05 die Bausteine des
    Abos (``None``: unbekannt, etwa eine Vorschau eines aelteren web-api)."""

    period_from: datetime
    period_to: datetime
    timezone: str
    depots: list[DigestDepotV1]
    market: DigestMarketV1 | None
    modules: frozenset[str] | None = None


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


CENT = Decimal("0.01")


def _csv_amount(value: Decimal | None) -> str:
    """F25: ein Betrag in EUR mit mindestens zwei Nachkommastellen (450 wird 450,00)."""
    if value is None or not value.is_finite():
        return _csv_number(value)
    exponent = value.as_tuple().exponent
    return _csv_number(
        value.quantize(CENT) if isinstance(exponent, int) and exponent > -2 else value
    )


def _named(isin: str, names: Mapping[str, str]) -> str:
    return names.get(isin, isin)


def _news(subject: str, names: Mapping[str, str]) -> str:  # D6.4: <ISIN>@<news_id>
    return _named(subject.split("@", maxsplit=1)[0], names)


# Gegenstaende, die keine ISIN sind, je Regel (wie ``subjectLabel`` im UI)
SUBJECTS: dict[str, Callable[[str, Mapping[str, str]], str]] = {
    "HIN-K03": lambda subject, _: SECTORS.get(subject, subject),
    "HIN-K04": lambda subject, _: subject,  # Laendercode nach ISO 3166, ohne Namen im Dienst
    "HIN-K06": lambda subject, _: f"Emittent {subject}",
    "HIN-A01": lambda subject, _: ASSET_CLASSES.get(subject, subject),
    "HIN-E02": lambda subject, names: " und ".join(_named(i, names) for i in subject.split("+")),
    "HIN-B03": lambda subject, _: f"fällig {subject}",
    "HIN-N01": _news,
    "HIN-N02": _news,
}


def subject_label(hint: HintV1, names: Mapping[str, str]) -> str:
    """F06: worauf sich ein Hinweis bezieht, lesbar wie im UI (``subjectLabel`` in
    frontend/src/app/depots/hints.ts): Name statt ISIN, Sektor und Anlageklasse auf Deutsch,
    das Depot selbst ohne Angabe (leer)."""
    subject = hint.subject
    if (label := SUBJECTS.get(hint.rule)) is not None:
        return label(subject, names)
    if subject == DEPOT:
        return ""
    return _named(subject, names) if ISIN.match(subject) else subject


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
        "missing": {m: MISSING[m] for m in depot.missing if m in MISSING},  # F05: Grund je Baustein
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
                    "subject": subject_label(hint, h.names),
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
    """Wie alt die Daten hoechstens sind: aeltester Kurs der Depots, Bewertungslauf des Markts.

    F05: Fehlt etwas, sagt es das: „ohne Kurse“ bei Positionen im Ueberblick ohne Kurs, „ohne
    Scores“ bei den Bausteinen Scores oder Markt ohne Score. Braucht der Bericht weder Kurse
    noch Scores (etwa nur News), leer; mit unbekannten Bausteinen wie bisher."""
    modules = prepared.modules
    prices = [
        d.overview.price_date for d in prepared.depots if d.overview and d.overview.price_date
    ]
    held = any(d.overview and d.overview.positions for d in prepared.depots)
    parts = []
    if prices:
        parts.append(f"Kurse vom {day(min(prices))}")
    elif held:
        parts.append("ohne Kurse")
    scores = [s.as_of for d in prepared.depots for s in d.scores or []]
    if prepared.market is not None:
        scores.append(prepared.market.as_of)
    if scores:
        parts.append(f"Scores vom {day(max(scores))}")
    elif modules is not None and modules & {"scores", "market"}:
        parts.append("ohne Scores")
    if parts:
        return ", ".join(parts)
    return "" if modules is not None else "ohne Marktdaten"


def _market_missing(prepared: _Parts) -> str | None:
    """F05: Der Markt war gewaehlt, aber portfolio kennt kein Ranking."""
    if prepared.market is None and prepared.modules is not None and "market" in prepared.modules:
        return MISSING["market"]
    return None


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
                _csv_amount(p.value_eur),
                _csv_amount(p.cost_basis_eur),
                _csv_amount(p.difference_eur),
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
        modules=prepared.modules,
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
    modules: Sequence[str] | None = None,
) -> DigestMail:
    """D7.6: dasselbe aus den Teilen, auch fuer die Vorschau ohne Slot. ``modules`` (F05): die
    Bausteine des Abos; ohne sie nennt der Bericht einen fehlenden Markt nicht."""
    chosen = None if modules is None else frozenset(modules)
    prepared = _Parts(period_from, period_to, timezone, list(depots), market, chosen)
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
        "market_missing": _market_missing(prepared),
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
