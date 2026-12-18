"""Golden-Master des Depotberichts (D7.5, BER-03, BER-11).

Ein eingefrorenes Beispieldepot mit allen Bausteinen und eine Beobachtungsliste laufen durch
``render_digest`` mit festem Zeitpunkt und fester Version:

- HTML byte-gleich (``tests/golden/digest/digest.html``), dazu Betreff und Klartext.
- CSV der Positionen byte-gleich: BOM, ``;``, Dezimalkomma, LF.
- Escaping: eine Schlagzeile mit HTML bleibt Text, ein Link ohne ``http(s)`` wird keiner.
- Ohne Positionen keine CSV.
- Seit den Befunden F05/F06 der UI-Sichtung 12/2026: Hinweise mit Namen und deutscher
  Anlageklasse, das Depot ohne Gegenstand; ein fehlender Baustein nennt in seinem Abschnitt den
  Grund (Beobachtungsliste ohne Scores).

Der Golden-Master des Marktberichts (``test_golden_report.py``) bleibt davon unberuehrt.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

from va_contracts.digest import (
    DigestDepotV1,
    DigestHintsV1,
    DigestMarketV1,
    DigestMaturityV1,
    DigestNewsV1,
    DigestOverviewV1,
    DigestPositionV1,
    DigestScoreV1,
    DigestTitleV1,
)
from va_contracts.events.v1 import DigestPreparedV1
from va_contracts.portfolio import HintV1, SliceV1
from va_notification.domain.digest import render_digest

NOW = datetime(2026, 12, 7, 6, 2, tzinfo=UTC)
SAP = "DE0007164600"
BUND = "DE0001102580"


def _hint(rule: str, subject: str, severity: str, status: str, title: str) -> HintV1:
    return HintV1(
        key=f"{rule}:{subject}",
        rule=rule,  # type: ignore[arg-type]
        subject=subject,
        severity=severity,  # type: ignore[arg-type]
        status=status,  # type: ignore[arg-type]
        group="Konzentration",
        title=title,
        reason="Begründung",
        approach="Prüfansatz",
    )


def prepared(**changes: object) -> DigestPreparedV1:
    depot = DigestDepotV1(
        depot_id=3,
        name="DKB <Hauptdepot>",
        kind="depot",
        version=4,
        overview=DigestOverviewV1(
            value_eur=Decimal("12345.67"),
            cost_basis_eur=Decimal("10000.00"),
            difference_eur=Decimal("2345.67"),
            start_value_eur=Decimal("12001.10"),
            price_date=date(2026, 12, 4),
            allocation=[
                SliceV1(key="equity", value_eur=Decimal("9345.67"), weight=0.757),
                SliceV1(key="bond", value_eur=Decimal("3000.00"), weight=0.243),
            ],
            positions=[
                DigestPositionV1(
                    isin=SAP,
                    name="SAP SE",
                    asset_class="equity",
                    quantity=Decimal(40),
                    price=Decimal("233.64"),
                    price_currency="EUR",
                    price_date=date(2026, 12, 4),
                    value_eur=Decimal("9345.60"),
                    cost_basis_eur=Decimal("7000.00"),
                    difference_eur=Decimal("2345.60"),
                ),
                DigestPositionV1(
                    isin=BUND,
                    name="Bund 0,25 % 2027",
                    asset_class="bond",
                    quantity=Decimal(3000),
                    unit="nominal",
                ),
            ],
        ),
        hints=DigestHintsV1(
            new=[_hint("HIN-K01", SAP, "critical", "new", "Einzeltitel über 20 %")],
            existing=[
                _hint("HIN-A02", "depot", "warning", "existing", "Kasse über 10 %"),
                _hint("HIN-A01", "equity", "warning", "existing", "Abweichung vom Ziel"),
            ],
            resolved=[_hint("HIN-Q01", SAP, "warning", "resolved", "Schwacher Composite")],
            names={SAP: "SAP SE"},  # F06: Namen statt ISINs
        ),
        scores=[
            DigestScoreV1(
                isin=SAP,
                symbol="SAP.DE",
                name="SAP SE",
                percentile_before=0.62,
                percentile=0.81,
                as_of=date(2026, 12, 5),
            )
        ],
        news=[
            DigestNewsV1(
                news_id=7,
                title="Ad-hoc: <b>Prognose</b> angehoben",
                url="https://example.com/news/7?a=1&b=2",
                source="Wire",
                published_at=datetime(2026, 12, 3, 16, 31, tzinfo=UTC),
                kind="adhoc",
                isins=[SAP],
                main=True,
            ),
            DigestNewsV1(
                news_id=8,
                title="Erwähnung in einer Übersicht",
                url="javascript:alert(1)",
                published_at=datetime(2026, 12, 2, 9, 0, tzinfo=UTC),
                kind="press",
                isins=[SAP],
            ),
        ],
        maturities=[
            DigestMaturityV1(
                isin=BUND, name="Bund 0,25 % 2027", event="coupon", on=date(2027, 2, 15)
            )
        ],
    )
    watchlist = DigestDepotV1(
        depot_id=5, name="Ideen", kind="watchlist", version=2, news=[], missing=["scores"]
    )
    market = DigestMarketV1(
        scoring_run_id=12,
        as_of=date(2026, 12, 5),
        top=[
            DigestTitleV1(
                rank=1,
                symbol="VAL.DE",
                name="Value AG",
                composite_score=0.912,
                composite_percentile=1.0,
            )
        ],
        flop=[
            DigestTitleV1(
                rank=88,
                symbol="FLOP.DE",
                name="Flop AG",
                composite_score=0.104,
                composite_percentile=0.0,
                value_trap_flag=True,
            )
        ],
    )
    values: dict[str, object] = {
        "subscription_id": 4,
        "slot_id": 17,
        "kind": "scheduled",
        "attempt": 1,
        "user_id": 2,
        "depot_ids": [],
        "period_from": datetime(2026, 11, 30, 6, 0, tzinfo=UTC),
        "period_to": datetime(2026, 12, 7, 6, 0, tzinfo=UTC),
        "modules": ["overview", "hints", "scores", "news", "maturities", "market"],
        "recipient": "anna@example.com",
        "timezone": "Europe/Berlin",
        "prepared_at": datetime(2026, 12, 7, 6, 1, tzinfo=UTC),
        "depots": [depot, watchlist],
        "market": market,
        **changes,
    }
    return DigestPreparedV1(**values)  # type: ignore[arg-type]


def test_the_html_stays_the_same(golden):
    mail = render_digest(prepared(), now=NOW, version="test")
    assert mail.subject == "Depotbericht 07.12.2026"
    golden("digest/digest.html", mail.html.encode("utf-8"))
    golden("digest/digest.txt", mail.text.encode("utf-8"))


def test_the_csv_stays_the_same(golden):
    mail = render_digest(prepared(), now=NOW, version="test")
    assert mail.csv_filename == "depotbericht-2026-12-07.csv"
    assert mail.csv_bytes is not None
    assert mail.csv_bytes.startswith("﻿".encode())
    assert b"\r\n" not in mail.csv_bytes
    assert "233,64" in mail.csv_bytes.decode("utf-8")
    golden("digest/positions.csv", mail.csv_bytes)


def test_escaping_and_links():
    html = render_digest(prepared(), now=NOW, version="test").html
    assert "&lt;b&gt;Prognose&lt;/b&gt;" in html
    assert "DKB &lt;Hauptdepot&gt;" in html
    assert 'href="https://example.com/news/7?a=1&amp;b=2"' in html
    assert "javascript:" not in html
    assert "anna@example.com" not in html  # der Empfaenger steht nicht im Bericht


def test_local_time_and_german_amounts():
    html = render_digest(prepared(), now=NOW, version="test").html
    assert "30.11.2026, 07:00 Uhr bis 07.12.2026, 07:00 Uhr" in html
    assert "12.345,67 €" in html
    assert "Keine Anlageempfehlung" in html


def test_one_depot_is_named_in_the_subject():
    only = prepared().depots[:1]
    mail = render_digest(prepared(depots=only), now=NOW, version="test")
    assert mail.subject == "Depotbericht 07.12.2026 \u2013 DKB <Hauptdepot>"


def test_an_alert_is_called_so():
    """D7.7 (BER-10): Betreff, Ueberschrift und Klartext einer Sofortmeldung sagen, was sie ist;
    sonst ist sie ein Depotbericht mit Hinweisen und News."""
    only = prepared().depots[:1]
    alert = prepared(kind="alert", modules=["hints", "news"], depots=only, market=None)
    mail = render_digest(alert, now=NOW, version="test")
    assert mail.subject == "Sofortmeldung 07.12.2026 \u2013 DKB <Hauptdepot>"
    assert "<h1>Sofortmeldung</h1>" in mail.html
    assert "<title>Sofortmeldung 07.12.2026" in mail.html
    assert mail.text.startswith("Sofortmeldung 07.12.2026")
    assert "Depotbericht" not in mail.html


def test_without_positions_no_csv():
    watchlist = prepared().depots[1:]
    mail = render_digest(prepared(depots=watchlist, market=None), now=NOW, version="test")
    assert (mail.csv_filename, mail.csv_bytes) == (None, None)
    assert "CSV-Anhang" not in mail.html


def test_no_formulas_in_the_csv():
    """Ein Name, den eine Tabellenkalkulation als Formel liest, beginnt mit einem Apostroph."""
    depot = prepared().depots[0]
    assert depot.overview is not None
    position = depot.overview.positions[0].model_copy(update={"name": "=HYPERLINK(1)"})
    overview = depot.overview.model_copy(update={"positions": [position]})
    risky = depot.model_copy(update={"name": "@Depot", "overview": overview})
    mail = render_digest(prepared(depots=[risky]), now=NOW, version="test")
    assert mail.csv_bytes is not None
    row = mail.csv_bytes.decode("utf-8").splitlines()[1]
    assert row.startswith("'@Depot;DE0007164600;'=HYPERLINK(1);")
