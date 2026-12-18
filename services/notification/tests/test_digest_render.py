"""Der Depotbericht nennt, worum es geht und was fehlt (Befunde F05 und F06 der UI-Sichtung 12/2026).

- Hinweise nennen ihren Gegenstand wie das UI: Wertpapiere mit Namen, Anlageklassen und Sektoren
  auf Deutsch, das Depot selbst gar nicht (``subject_label``).
- Fehlt einem Baustein die Grundlage, steht der Grund in seinem Abschnitt statt „Ohne Daten“ mit
  dem Namen des Bausteins; der Markt ohne Ranking bekommt seinen Abschnitt mit dem Grund, sofern
  der Bericht seine Bausteine kennt.
- Der Datenstand im Footer nennt, was fehlt: Kurse nur mit Positionen im Überblick, Scores nur mit
  den Bausteinen Scores oder Markt.
- Beträge der CSV mit zwei Nachkommastellen (F25).
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import create_engine

from va_contracts.digest import (
    DigestDepotV1,
    DigestHintsV1,
    DigestMarketV1,
    DigestOverviewV1,
    DigestPositionV1,
)
from va_contracts.portfolio import HintV1
from va_contracts.rpc.v1 import DIGESTS_RENDER, DigestRenderReplyV1, DigestRenderRequestV1
from va_notification.domain.digest import render_parts, subject_label
from va_notification.entrypoints.rpc import handlers

NOW = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)
# Die Vorschau braucht keine Datenbank; die Engine verbindet sich erst bei einer Abfrage
UNREACHABLE = "postgresql+psycopg://x:x@127.0.0.1:1/none"
SAP = "DE0007164600"
BMW = "DE0005190003"
NAMES = {SAP: "SAP SE"}


def _hint(rule: str, subject: str, status: str = "new", title: str = "Titel") -> HintV1:
    return HintV1(
        key=f"{rule}:{subject}",
        rule=rule,  # type: ignore[arg-type]
        subject=subject,
        severity="warning",
        status=status,  # type: ignore[arg-type]
        group="Gruppe",
        title=title,
        reason="Begründung",
        approach="Prüfansatz",
    )


@pytest.mark.parametrize(
    ("rule", "subject", "label"),
    [
        ("HIN-K01", SAP, "SAP SE"),
        ("HIN-D01", BMW, BMW),  # ohne Namen die ISIN
        ("HIN-A01", "equity", "Aktien"),
        ("HIN-A01", "etf", "ETFs"),
        ("HIN-A01", "cash", "Kasse"),
        ("HIN-A01", "unknown", "ohne Angabe"),
        ("HIN-A02", "depot", ""),
        ("HIN-K02", "depot", ""),
        ("HIN-K03", "Technology", "Technologie"),
        ("HIN-K03", "Weltraum", "Weltraum"),  # unbekannter Sektor bleibt
        ("HIN-K04", "US", "US"),
        ("HIN-K06", "529900NNUPAGGOMPXZ31", "Emittent 529900NNUPAGGOMPXZ31"),
        ("HIN-E02", f"{SAP}+{BMW}", f"SAP SE und {BMW}"),
        ("HIN-B03", "2027", "fällig 2027"),
        ("HIN-N01", f"{SAP}@7", "SAP SE"),
        ("HIN-N02", f"{BMW}@8", BMW),
    ],
)
def test_the_subject_of_a_hint_reads_like_in_the_ui(rule, subject, label):
    assert subject_label(_hint(rule, subject), NAMES) == label


def _render(depots: list[DigestDepotV1], **changes: Any) -> str:
    values: dict[str, Any] = {
        "period_from": datetime(2026, 12, 10, 6, 0, tzinfo=UTC),
        "period_to": NOW,
        "timezone": "Europe/Berlin",
        "depots": depots,
        "market": None,
        "now": NOW,
        "version": "test",
        **changes,
    }
    return render_parts(**values).html


def test_hints_name_securities_and_skip_the_depot():
    hints = DigestHintsV1(
        new=[_hint("HIN-K01", SAP, title="Großer Einzeltitel")],
        existing=[_hint("HIN-A02", "depot", "existing", "Viel Kasse")],
        resolved=[_hint("HIN-A01", "cash", "resolved", "Abweichung von der Zielallokation")],
        names=NAMES,
    )
    depot = DigestDepotV1(depot_id=3, name="DKB", kind="depot", version=2, hints=hints)
    html = _render([depot])
    assert "Großer Einzeltitel (SAP SE)" in html
    assert "Viel Kasse</li>" in html  # ohne „(depot)“
    assert "Abweichung von der Zielallokation (Kasse)" in html
    assert SAP not in html


def _without_prices() -> DigestDepotV1:
    """Wie im lokalen Stand der Sichtung: Positionen ohne Kurs, keine Scores, keine Analyse."""
    return DigestDepotV1(
        depot_id=3,
        name="DKB",
        kind="depot",
        version=2,
        overview=DigestOverviewV1(
            value_eur=Decimal("1000.00"),
            complete=False,
            positions=[DigestPositionV1(isin=SAP, name="SAP SE", quantity=Decimal(10))],
        ),
        hints=DigestHintsV1(),
        scores=[],
        missing=["overview", "hints", "scores"],
    )


def test_a_missing_part_says_why_in_its_section():
    html = _render([_without_prices()], modules=["overview", "hints", "scores", "market"])
    assert "Ohne Daten" not in html
    assert "Keine Position hat einen Kurs; der Wert ist nur die Kasse." in html
    assert "Für das Depot gibt es noch keine Analyse." in html
    assert "Keine Position hat Scores." in html
    assert "Keine Änderung um 10 Punkte oder mehr." not in html  # das wäre eine Aussage
    assert "Keine Hinweise im Zeitraum." not in html


def test_the_market_without_a_ranking_says_why():
    html = _render([_without_prices()], modules=["overview", "market"])
    assert "<h2>Markt</h2>" in html
    assert "Noch kein Ranking da: Top und Flop kommen mit dem nächsten Bewertungslauf." in html


def test_the_preview_knows_the_modules_of_the_subscription():
    """D7.6: Die Vorschau rendert über die RPC; seit F05 mit den Bausteinen des Abos."""
    rpc = handlers(create_engine(UNREACHABLE), version="test", clock=lambda: NOW)
    request = DigestRenderRequestV1(
        period_from=datetime(2026, 12, 10, 6, 0, tzinfo=UTC),
        period_to=NOW,
        timezone="Europe/Berlin",
        depots=[_without_prices()],
        modules=["overview", "market"],
    )
    reply = rpc[DIGESTS_RENDER](request)
    assert isinstance(reply, DigestRenderReplyV1)
    assert reply.html is not None
    assert "Noch kein Ranking da" in reply.html


def test_without_its_modules_the_report_keeps_quiet_about_the_market():
    """Eine Vorschau ohne die Bausteine des Abos (web-api vor F05): wie bisher."""
    html = _render([_without_prices()])
    assert "<h2>Markt</h2>" not in html


def test_the_data_as_of_names_what_is_missing():
    html = _render([_without_prices()], modules=["overview", "scores", "market"])
    assert "Datenstand: ohne Kurse, ohne Scores." in html


def test_the_data_as_of_names_prices_and_scores():
    depot = _without_prices().model_copy(
        update={
            "overview": DigestOverviewV1(value_eur=Decimal(1), price_date=date(2026, 12, 16)),
            "missing": [],
        }
    )
    market = DigestMarketV1(scoring_run_id=3, as_of=date(2026, 12, 12))
    html = _render([depot], market=market, modules=["overview", "market"])
    assert "Datenstand: Kurse vom 16.12.2026, Scores vom 12.12.2026." in html


def test_amounts_in_the_csv_have_two_decimal_places():
    """F25 (Depot-Befunde, mit dem Paket Berichte abgesprochen): „450,00“ neben „1500,50“."""
    position = DigestPositionV1(
        isin=SAP,
        name="SAP SE",
        quantity=Decimal(3),
        price=Decimal("150"),
        value_eur=Decimal(450),
        cost_basis_eur=Decimal("1500.5"),
        difference_eur=Decimal("-1050.5"),
    )
    overview = DigestOverviewV1(value_eur=Decimal(450), positions=[position])
    depot = DigestDepotV1(depot_id=3, name="DKB", kind="depot", version=2, overview=overview)
    mail = render_parts(
        period_from=datetime(2026, 12, 10, 6, 0, tzinfo=UTC),
        period_to=NOW,
        timezone="Europe/Berlin",
        depots=[depot],
        market=None,
        now=NOW,
        version="test",
    )
    assert mail.csv_bytes is not None
    row = mail.csv_bytes.decode("utf-8").splitlines()[1]
    assert row.endswith(";450,00;1500,50;-1050,50")
    assert ";3;Stück;150;" in row  # Menge und Kurs bleiben, wie sie sind


def test_only_news_say_nothing_about_prices():
    depot = DigestDepotV1(depot_id=3, name="DKB", kind="depot", version=2, news=[])
    html = _render([depot], modules=["news"])
    assert "Datenstand" not in html
    assert "Keine Anlageempfehlung" in html
