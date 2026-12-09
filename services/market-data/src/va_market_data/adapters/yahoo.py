"""Fundamental- und Marktdaten via yfinance.

Pro Ticker werden Bewertungs- und Qualitaetskennzahlen extrahiert. yfinance
beschriftet seine Statement-Zeilen inkonsistent (mal "Total Revenue", mal
"TotalRevenue", mal "Revenue", seit Dezember 2026 "Operating Revenue"); ``FIELD_MAP``
zentralisiert alle Varianten an einer Stelle, sodass eine yfinance-Umbenennung nur hier zu
pflegen ist.

Adapter fuer den Port ``FundamentalsProvider`` (``YahooFundamentals``). Die Rohdaten
des Providers haengen als ``Fundamentals.raw`` am Ergebnis; die Kennzahlen rechnet
``domain.metrics``.
"""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, fields
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache, partial
from typing import Any

import pandas as pd
import yfinance as yf
from tenacity import retry, retry_if_not_exception_type, stop_after_attempt, wait_exponential
from yfinance.exceptions import YFRateLimitError

from ..application.news import NewsBatch
from ..domain.consensus import MAX_ERROR_LENGTH, ConsensusEntry, collect_consensus, to_payload
from ..domain.etf import EtfComposition, FundFacts, Holding
from ..domain.fundamentals import (
    Fundamentals,
    Growth,
    Identity,
    MarketData,
    Provenance,
    QualityMetrics,
    RawFetch,
    ValueMetrics,
)
from ..domain.history import (
    HistoryState,
    daily_price_bars,
    daily_share_counts,
    momentum_12_1,
    split_days,
)
from ..domain.metrics import (
    FiscalYear,
    MarketFigures,
    Metrics,
    ShareHistory,
    StatementFigures,
    compute_metrics,
)
from ..domain.news import NewsRef, RawNews
from ..domain.periods import period_end
from ..domain.prices import Quote
from ..domain.securities import AssetClass, Listing, SecurityHit
from ..domain.universe import Ticker

log = logging.getLogger(__name__)


# Zentralisiertes Mapping: yfinance-Variantennamen pro logischem Feld.
# Reihenfolge = Vorrang.
FIELD_MAP: dict[str, tuple[str, ...]] = {
    # "Operating Revenue": seit Dezember 2026 statt "Total Revenue" (bei allen 90 Titeln)
    "revenue": (
        "Total Revenue",
        "TotalRevenue",
        "Revenue",
        "Operating Revenue",
        "OperatingRevenue",
    ),
    "ebit": ("EBIT", "Operating Income", "OperatingIncome"),
    "ebitda": ("EBITDA", "Normalized EBITDA"),
    "gross_profit": ("Gross Profit", "GrossProfit"),
    "operating_inc": ("Operating Income", "OperatingIncome"),
    "net_income": (
        "Net Income",
        "NetIncome",
        "Net Income Common Stockholders",
        "Net Income Continuous Operations",
    ),
    "pretax_income": ("Pretax Income", "PretaxIncome", "Income Before Tax"),
    "tax_expense": ("Tax Provision", "Income Tax Expense", "IncomeTaxExpense"),
    "diluted_eps": ("Diluted EPS", "Basic EPS"),
    "total_assets": ("Total Assets", "TotalAssets"),
    "total_equity": (
        "Stockholders Equity",
        "Total Stockholder Equity",
        "Common Stock Equity",
    ),
    "total_debt": ("Total Debt", "TotalDebt", "Long Term Debt", "LongTermDebt"),
    "cash": (
        "Cash And Cash Equivalents",
        "Cash",
        "Cash Cash Equivalents And Short Term Investments",
    ),
    "fcf": ("Free Cash Flow", "FreeCashFlow"),
    "op_cash": (
        "Operating Cash Flow",
        "Total Cash From Operating Activities",
        "OperatingCashFlow",
    ),
    "capex": ("Capital Expenditure", "CapitalExpenditure", "Capital Expenditures"),
    "buybacks": (
        "Repurchase Of Capital Stock",
        "Common Stock Repurchased",
        "RepurchaseOfStock",
    ),
    # F2.1 (ADR-0011): fuer F-Score und Accruals
    "cost_of_revenue": ("Cost Of Revenue", "CostOfRevenue"),
    "long_term_debt": ("Long Term Debt", "LongTermDebt"),
    "current_assets": ("Current Assets", "CurrentAssets"),
    "current_liabilities": ("Current Liabilities", "CurrentLiabilities"),
    "shares_issued": ("Ordinary Shares Number", "Share Issued", "OrdinarySharesNumber"),
}

# Jahresabschluesse: Statement -> Attribut von yf.Ticker
STATEMENT_FIELDS: dict[str, str] = {
    "income": "income_stmt",
    "balance": "balance_sheet",
    "cashflow": "cashflow",
}

# Basisdaten aus yf.Ticker.info: logisches Feld -> Schluessel, Reihenfolge = Vorrang
INFO_FIELDS: dict[str, tuple[str, ...]] = {
    "currency": ("currency",),
    "financial_currency": ("financialCurrency",),
    "sector": ("sector",),
    "industry": ("industry",),
    "price": ("currentPrice", "regularMarketPrice"),
    "market_cap": ("marketCap",),
    "enterprise_value": ("enterpriseValue",),
    "shares_outstanding": ("sharesOutstanding",),
    "trailing_pe": ("trailingPE",),
    "price_to_book": ("priceToBook",),
    # Dividendenrendite: dezimal, sonst die Prozentangabe (siehe _dividend_yield)
    "dividend_yield": ("trailingAnnualDividendYield",),
    "dividend_yield_pct": ("dividendYield",),
}

# Wechselkurse: Ticker-Muster und Feld in yf.Ticker.fast_info
FX_FIELDS: dict[str, str] = {
    "ticker": "{source}{target}=X",
    "price": "lastPrice",
}

# Konsens-Snapshots (ADR-0010): stabiler Name der Art in der DB -> Attribut von yf.Ticker.
# Benennt yfinance ein Attribut um, wird nur hier nachgezogen - die DB-Namen bleiben.
CONSENSUS_FIELDS: dict[str, str] = {
    "eps_trend": "eps_trend",
    "eps_revisions": "eps_revisions",
    "earnings_estimate": "earnings_estimate",
    "revenue_estimate": "revenue_estimate",
    "growth_estimates": "growth_estimates",
    "analyst_price_targets": "analyst_price_targets",
}

# Arten, die yfinance aus einem gemeinsamen Abruf (Modul earningsTrend) liest. Scheitert
# er, loggt yfinance den Fehler nur beim ersten Zugriff; die anderen kaemen still leer.
CONSENSUS_SHARED_SOURCE: tuple[str, ...] = (
    "eps_trend",
    "eps_revisions",
    "earnings_estimate",
    "revenue_estimate",
    "growth_estimates",
)

# Quartalsabschluesse (ADR-0010, F1.2): Statement -> Attribut von yf.Ticker.
QUARTERLY_FIELDS: dict[str, str] = {
    "income": "quarterly_income_stmt",
    "balance": "quarterly_balance_sheet",
    "cashflow": "quarterly_cashflow",
}

# Kurshistorie (ADR-0010, F1.4): eigene Spalte -> Spalte von
# yf.Ticker.history(auto_adjust=False, actions=True); "close" auch in yf.download (D2.3).
# "currency": Schluessel in fast_info (Notierung, z. B. GBp)
PRICE_FIELDS: dict[str, str] = {
    "close": "Close",
    "currency": "currency",
    "adj_close": "Adj Close",
    "dividend": "Dividends",
    "split": "Stock Splits",
}

# Suche nach Wertpapieren (D2.1): eigener Name -> Schluessel in yf.Search(...).quotes.
# Reihenfolge in "name" = Vorrang
SEARCH_FIELDS: dict[str, tuple[str, ...]] = {
    "symbol": ("symbol",),
    "name": ("longname", "shortname"),
    "type": ("quoteType",),
    "exchange": ("exchange",),
}
# quoteType -> Anlageklasse; andere Typen (Index, Waehrung, Future) sind keine Wertpapiere
SEARCH_TYPES: dict[str, AssetClass] = {"EQUITY": "equity", "ETF": "etf", "MUTUALFUND": "etf"}

# Fonds (D2.4): eigener Name -> Attribut von yf.Ticker(...).funds_data bzw. Zeile, Spalte oder
# Schluessel darin. Anteile (0.0012) statt Prozent; "Total Net Assets" ist unzuverlaessig
# (Recherche 06.11.2026) und bleibt ungenutzt
FUNDS_FIELDS: dict[str, str] = {
    "operations": "fund_operations",  # Zeilen je Kennzahl, erste Spalte = der Fonds
    "ter": "Annual Report Expense Ratio",
    "asset_classes": "asset_classes",  # {"stockPosition": 0.99, ...}
    "sectors": "sector_weightings",  # {"technology": 0.31, ...}
    "top_holdings": "top_holdings",  # Index Symbol, Spalten Name und Holding Percent
    "holding_name": "Name",
    "holding_weight": "Holding Percent",
    "overview": "fund_overview",
    "provider": "family",
}
# Anlageklassen von yfinance -> Bezeichnungen wie bei iShares
FUNDS_ASSET_CLASSES: dict[str, str] = {
    "stockPosition": "Aktien",
    "bondPosition": "Anleihen",
    "cashPosition": "Cash",
    "preferredPosition": "Vorzugsaktien",
    "convertiblePosition": "Wandelanleihen",
    "otherPosition": "Sonstige",
}

# News (D6.2, yfinance >= 1.8): eigener Name -> Schluessel in einer Meldung von
# yf.Ticker(...).get_news(); die Felder stehen unter "content", URLs als {"url": ...},
# die Titel unter finance.stockTickers als [{"symbol": ...}] (Live-Pruefung 28.11.2026)
NEWS_FIELDS: dict[str, str] = {
    "content": "content",
    "id": "id",
    "title": "title",
    "summary": "summary",
    "description": "description",
    "published": "pubDate",
    "provider": "provider",
    "provider_name": "displayName",
    "url": "canonicalUrl",
    "click_url": "clickThroughUrl",
    "url_value": "url",
    "finance": "finance",
    "tickers": "stockTickers",
    "ticker_symbol": "symbol",
}
NEWS_COUNT = 10  # Meldungen je Wertpapier und Abruf, die juengsten zuerst
NEWS_TAB = "news"
# Yahoo liefert ueber yfinance nur englische Meldungen, mit Locale de-DE keine (Recherche)
NEWS_LANGUAGE = "en"
NEWS_PAUSE = 0.5  # Sekunden zwischen zwei Wertpapieren
# D6.3: Hoechstdauer eines Abrufs; der Consumer von market-data ist derselbe wie im Wochenlauf,
# ein haengendes Yahoo darf ihn nicht laenger aufhalten. Der Rest zaehlt als Fehler
NEWS_BUDGET = timedelta(minutes=10)
NEWS_BUDGET_ERROR = "Zeitbudget des Abrufs erschoepft"
# Verbreiter von Pflicht- und Unternehmensmeldungen: deren Meldungen sind "company"
NEWS_COMPANY_WIRES = frozenset(
    {"Business Wire", "PR Newswire", "GlobeNewswire", "ACCESS Newswire", "ACCESSWIRE"}
)


@dataclass
class FetcherConfig:
    # Pflicht: kommt aus den Settings (DEFAULT_TAX_RATE), kein eingebetteter Ersatz
    default_tax_rate: float
    sleep_between: float = 0.4
    # Erster Abruf der Aktienanzahl (F1.3); Yahoo liefert meist erst ab 2015
    shares_history_start: date = date(2000, 1, 1)
    # Kurse (F1.4): ab dem letzten gespeicherten Tag minus 8 Wochen (~40 Handelstage).
    # Spaete Korrekturen werden sichtbar, ausgefallene Laeufe hinterlassen keine Luecke.
    price_overlap_days: int = 56


PROVIDER = "yfinance"


def provider_version() -> str:
    """Version des Datenproviders - wird mit jedem Abruf gespeichert."""
    return str(getattr(yf, "__version__", "unknown"))


# ---------------------------------------------------------------------------
# Hilfsfunktionen
# ---------------------------------------------------------------------------


def _pick(df: pd.DataFrame | None, key: str) -> pd.Series | None:
    """Findet die yfinance-Zeile fuer einen logischen Feldnamen aus FIELD_MAP."""
    if df is None or df.empty:
        return None
    candidates = FIELD_MAP.get(key, ())
    for c in candidates:
        if c in df.index:
            row = df.loc[c]
            # df.loc[scalar] kann theoretisch DataFrame zurueckgeben (Multi-Index);
            # bei den yfinance-Statements ist es immer Series.
            return row if isinstance(row, pd.Series) else None
    lower_map = {str(i).lower(): i for i in df.index}
    for c in candidates:
        if c.lower() in lower_map:
            row = df.loc[lower_map[c.lower()]]
            return row if isinstance(row, pd.Series) else None
    return None


def _latest(series: pd.Series | None) -> float | None:
    if series is None or series.empty:
        return None
    cleaned = series.dropna()
    if cleaned.empty:
        return None
    return _to_float(cleaned.iloc[0])


def _info(info: dict[str, Any], field: str) -> Any:
    """Wert eines logischen Felds aus ``info`` (``INFO_FIELDS``).

    Wie ``a or b``: Ist ein Kandidat leer (None, 0, ""), gilt der naechste, der letzte in
    jedem Fall. Mit nur einem Kandidaten ist das genau ``info.get``.
    """
    values = [info.get(key) for key in INFO_FIELDS[field]]
    return next((value for value in values if value), values[-1])


def _to_float(value: Any) -> float | None:
    """Endliche Zahl als ``float``, sonst ``None`` (auch fuer NaN, inf und Text)."""
    if value is None:
        return None
    try:
        number = float(value)
    except TypeError, ValueError:
        return None
    return number if math.isfinite(number) else None


def _history(series: pd.Series | None) -> list[float | None]:
    """Ein Wert je Geschaeftsjahr (juengstes zuerst), ``None`` fuer ein fehlendes.

    Welche Jahre fuer Wachstum und Stabilitaet zaehlen, entscheidet die Domain.
    """
    return [] if series is None else [_to_float(x) for x in series.tolist()]


def _fiscal_years(
    income: pd.DataFrame | None, balance: pd.DataFrame | None, cashflow: pd.DataFrame | None
) -> list[FiscalYear]:
    """Geschaeftsjahre nach Stichtag, juengstes zuerst, ueber die drei Abschluesse ausgerichtet.

    ``_latest`` nimmt je Zeile den ersten vorhandenen Wert; fuer Vorjahresvergleiche (F2.1)
    muessen aber alle Posten aus demselben Jahr stammen.
    """
    frames = [df for df in (income, balance, cashflow) if df is not None and not df.empty]
    dates = sorted({column for df in frames for column in df.columns}, reverse=True)

    def value(df: pd.DataFrame | None, key: str, date: Any) -> float | None:
        row = _pick(df, key)
        if row is None or date not in row.index:
            return None
        return _to_float(row[date])

    return [
        FiscalYear(
            net_income=value(income, "net_income", date),
            revenue=value(income, "revenue", date),
            gross_profit=value(income, "gross_profit", date),
            cost_of_revenue=value(income, "cost_of_revenue", date),
            total_assets=value(balance, "total_assets", date),
            long_term_debt=value(balance, "long_term_debt", date),
            current_assets=value(balance, "current_assets", date),
            current_liabilities=value(balance, "current_liabilities", date),
            shares=value(balance, "shares_issued", date),
            operating_cash_flow=value(cashflow, "op_cash", date),
            period_end=period_end(date),
            free_cash_flow=value(cashflow, "fcf", date),
            total_equity=value(balance, "total_equity", date),
        )
        for date in dates
    ]


def fiscal_years(statements: Mapping[str, pd.DataFrame | None]) -> list[FiscalYear]:
    """Geschaeftsjahre aus Abschluessen im Format von yfinance, juengstes zuerst (F3.2b).

    ``statements`` hat die Schluessel ``income``, ``balance`` und ``cashflow`` wie
    ``RawFetch.statements``, Zeilen sind die Posten von Yahoo, Spalten die Stichtage. So
    liest auch der Speicher seine Abschluesse ueber die ``FIELD_MAP``. Spalten ohne Stichtag
    zaehlen nicht.
    """
    errors: list[str] = []
    income, balance, cashflow = (
        _dated_columns(statements.get(name), name, errors)
        for name in ("income", "balance", "cashflow")
    )
    return _fiscal_years(income, balance, cashflow)


def _dividend_yield(info: dict[str, Any]) -> float | None:
    """Dividendenrendite als Dezimal (0.03 = 3 %).

    ``trailingAnnualDividendYield`` ist dezimal und hat Vorrang. ``dividendYield``
    liefert yfinance seit 0.2.5x in Prozent (1.36 = 1,36 %) - daher immer / 100,
    ein Schwellwert wie "> 1" wuerde Renditen unter 1 % um Faktor 100 aufblaehen.
    Mit yfinance 1.7 unveraendert: Live-Vergleich gegen 0.2.66 am 30.09.2026 ergab
    fuer alle 90 Titel identische Werte.
    """
    trailing = _to_float(_info(info, "dividend_yield"))
    if trailing is not None:
        return trailing
    pct = _to_float(_info(info, "dividend_yield_pct"))
    return pct / 100.0 if pct is not None else None


def _fields_of(
    metrics: Metrics, group: type[ValueMetrics | QualityMetrics | Growth]
) -> dict[str, Any]:
    """Die Kennzahlen, die zu einer Gruppe in ``Fundamentals`` gehoeren."""
    return {f.name: getattr(metrics, f.name) for f in fields(group)}


def _dated_columns(
    df: pd.DataFrame | None, statement: str, errors: list[str]
) -> pd.DataFrame | None:
    """Nur Spalten mit Periodenende - genau die, die ``statement_value`` speichert.

    Sonst stuenden im Snapshot Kennzahlen aus Werten, die nicht in der Historie
    landen und sich daraus nicht nachrechnen lassen.
    """
    if df is None or df.empty:
        return df
    keep = [period_end(c) is not None for c in df.columns]
    if all(keep):
        return df
    errors.append(f"{statement}: {keep.count(False)} Spalte(n) ohne Periodenende verworfen")
    return df.loc[:, keep]


def _fiscal_period_end(income: pd.DataFrame | None) -> date | None:
    """Geschaeftsjahresende der juengsten Umsatz-Spalte (sonst erste befuellte Spalte)."""
    labels: list[Any] = []
    revenue = _pick(income, "revenue")
    if revenue is not None:
        labels += list(revenue.dropna().index)
    if income is not None and not income.empty:
        labels += [c for c in income.columns if income[c].notna().any()]
    # Erstes gueltiges Label - eine Spalte ohne Datum darf das Jahr nicht kosten
    return next((d for d in map(period_end, labels) if d is not None), None)


# ---------------------------------------------------------------------------
# Per-Ticker Extraktion
# ---------------------------------------------------------------------------


@retry(
    # Nach einem Rate-Limit verlaengerte ein Retry nur die Drosselung (wie bei den Zusatzabrufen)
    retry=retry_if_not_exception_type(YFRateLimitError),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1.5, min=2, max=15),
    reraise=True,  # in errors steht die Ursache, nicht "RetryError[...]"
)
def _ticker_data(symbol: str) -> tuple[dict[str, Any], pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Basisdaten eines Titels: ``info`` und die drei Jahresabschluesse.

    Fehler der Abschluesse kommen an (``_yahoo_errors_raised``): fuer den Retry und nach
    dem letzten Versuch als "fetch failed". Sonst zaehlte ein gedrosselter Titel als
    Erfolg mit leeren Kennzahlen (P1.10). ``info`` bleibt bewusst aussen vor: Dort
    verschluckt yfinance nur HTTP-Fehlerantworten, Netzfehler und Rate-Limit kommen schon
    an. Eine Fehlerantwort allein des Zusatzabrufs fuer ``info`` kostete sonst den ganzen
    Titel, obwohl die Basisdaten da sind.
    """
    yt = yf.Ticker(symbol)
    info = yt.info or {}
    with _yahoo_errors_raised():
        frames = {name: getattr(yt, attr) for name, attr in STATEMENT_FIELDS.items()}
    return info, frames["income"], frames["balance"], frames["cashflow"]


class _RateLimitGuard:
    """Merkt sich ein Rate-Limit waehrend der Zusatzabrufe eines Titels (ADR-0010).

    Danach bleiben die restlichen Zusatzabrufe dieses Titels aus, statt weiter in die
    Drosselung zu laufen. ``fetch_one`` setzt den Zustand je Titel zurueck, der Batch
    laeuft in einem Thread.
    """

    def __init__(self) -> None:
        self.hit = False


_RATE_LIMIT = _RateLimitGuard()


def note_rate_limit(error: BaseException) -> bool:
    """True bei einem Rate-Limit. Es gilt dann fuer die restlichen Zusatzabrufe des Titels."""
    if isinstance(error, YFRateLimitError):
        _RATE_LIMIT.hit = True
        return True
    return False


@contextmanager
def _yahoo_errors_raised() -> Iterator[None]:
    """Fehler von yfinance durchreichen statt verschlucken.

    yfinance faengt Fehler standardmaessig ab (``config.debug.hide_exceptions``) und
    liefert eine leere Antwort, auch bei einem Rate-Limit. In den Zusatzabrufen sollen
    sie ankommen: fuer Retry, Abbruch nach Rate-Limit und Log. Der Retry hilft nur bei
    Netzfehlern - eine HTTP-Fehlerantwort cacht yfinance, der zweite Versuch liest sie
    nur erneut.
    """
    debug = yf.config.debug
    hidden = debug.hide_exceptions
    debug.hide_exceptions = False
    try:
        yield
    finally:
        debug.hide_exceptions = hidden


class YahooResponseError(Exception):
    """yfinance hat einen HTTP-Fehler nur geloggt und eine leere Antwort geliefert."""


class _YfErrorCapture(logging.Handler):
    """Sammelt die ERROR-Meldungen, die yfinance waehrend eines Aufrufs loggt."""

    def __init__(self) -> None:
        super().__init__(level=logging.ERROR)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


@retry(
    retry=retry_if_not_exception_type((YFRateLimitError, YahooResponseError)),
    stop=stop_after_attempt(2),
    wait=wait_exponential(multiplier=1, min=1, max=4),
    reraise=True,
)
def _consensus_value(yt: Any, attr: str) -> Any:
    """Ein Attribut von ``yf.Ticker`` abrufen.

    yfinance verschluckt HTTP-Fehler wie 401, 404 oder 5xx: Es loggt sie und liefert
    leer. Das wird hier zum Fehler, statt als "keine Daten" gespeichert zu werden. Ein
    Retry hilft dann nicht, weil yfinance das leere Ergebnis cacht. Ebenso wenig
    wird nach einem Rate-Limit sofort wiederholt.
    """
    capture = _YfErrorCapture()
    yf_logger = logging.getLogger("yfinance")
    yf_logger.addHandler(capture)
    try:
        value = getattr(yt, attr)
    finally:
        yf_logger.removeHandler(capture)
    if capture.messages and to_payload(value) is None:
        raise YahooResponseError(capture.messages[-1])
    return value


def _mark_follow_up_errors(entries: dict[str, ConsensusEntry]) -> None:
    """Ist der gemeinsame Abruf gescheitert (HTTP-Fehler, den yfinance nur loggt), ist
    "leer" bei den anderen Arten kein Befund (keine Analystenabdeckung), sondern derselbe
    Ausfall. Ein Fehler, der nur eine Art betrifft (etwa beim Parsen), zaehlt nicht."""
    failed = next(
        (
            k
            for k in CONSENSUS_SHARED_SOURCE
            if k in entries
            and (entries[k].error or "").startswith(f"{YahooResponseError.__name__}:")
        ),
        None,
    )
    if failed is None:
        return
    reason = f"Folgefehler nach {failed}: {entries[failed].error}"[:MAX_ERROR_LENGTH]
    for kind in CONSENSUS_SHARED_SOURCE:
        if kind in entries and entries[kind].status == "empty":
            entries[kind] = ConsensusEntry("error", None, reason)


def fetch_consensus(symbol: str) -> dict[str, ConsensusEntry]:
    """Konsens-Snapshots (ADR-0010, F1.1). Wirft nie: Fehler stehen je Art im Ergebnis.

    Nach einem Rate-Limit werden die restlichen Arten uebersprungen, damit der
    naechste Titel nicht in eine andauernde Drosselung laeuft.
    """
    yt = yf.Ticker(symbol)
    entries = collect_consensus(
        {kind: partial(_consensus_value, yt, attr) for kind, attr in CONSENSUS_FIELDS.items()},
        stop_after=note_rate_limit,
    )
    _mark_follow_up_errors(entries)
    failed = [kind for kind, entry in entries.items() if entry.status == "error"]
    if failed:
        log.warning("Konsensdaten %s nicht abrufbar: %s", symbol, ", ".join(failed))
    return entries


@retry(
    retry=retry_if_not_exception_type(YFRateLimitError),
    stop=stop_after_attempt(2),
    wait=wait_exponential(multiplier=1, min=1, max=4),
    reraise=True,
)
def _quarterly_frame(yt: Any, attr: str) -> pd.DataFrame | None:
    with _yahoo_errors_raised():
        frame = getattr(yt, attr)
    return frame if isinstance(frame, pd.DataFrame) else None


def quarterly_frames(yt: Any, symbol: str) -> dict[str, pd.DataFrame | None]:
    """Quartalsabschluesse je Statement. Ein Fehler kostet nur diesen Abschluss.

    Nach einem Rate-Limit bleiben die restlichen Abschluesse aus, damit der naechste
    Titel nicht in eine andauernde Drosselung laeuft.
    """
    frames: dict[str, pd.DataFrame | None] = {}
    for statement, attr in QUARTERLY_FIELDS.items():
        try:
            frames[statement] = _quarterly_frame(yt, attr)
        except Exception as e:
            log.warning("Quartalsabschluss %s %s nicht abrufbar: %s", symbol, statement, e)
            frames[statement] = None
            if note_rate_limit(e):
                break
    return frames


def fetch_quarterly(symbol: str) -> dict[str, pd.DataFrame | None]:
    """Quartalsabschluesse (ADR-0010, F1.2). Wirft nie: Fehlt einer, fehlt er diese Woche."""
    return quarterly_frames(yf.Ticker(symbol), symbol)


@retry(
    retry=retry_if_not_exception_type(YFRateLimitError),
    stop=stop_after_attempt(2),
    wait=wait_exponential(multiplier=1, min=1, max=4),
    reraise=True,
)
def _shares_full(yt: Any, start: date) -> pd.Series | None:
    with _yahoo_errors_raised():
        series = yt.get_shares_full(start=start)
    return series if isinstance(series, pd.Series) else None


def share_count_series(yt: Any, symbol: str, start: date) -> pd.Series | None:
    """Historie der Aktienanzahl ab ``start``. Ein Fehler kostet nur diese Woche.

    Nach einem Rate-Limit wird nicht sofort wiederholt. Die Luecke schliesst der
    naechste Lauf, weil er ab dem letzten gespeicherten Tag abruft.
    """
    try:
        return _shares_full(yt, start)
    except Exception as e:
        note_rate_limit(e)
        log.warning("Aktienanzahl %s nicht abrufbar: %s", symbol, e)
        return None


def fetch_share_counts(symbol: str, start: date) -> pd.Series | None:
    """Aktienanzahl (ADR-0010, F1.3). Wirft nie: Fehlt sie, fehlt sie diese Woche."""
    return share_count_series(yf.Ticker(symbol), symbol, start)


def normalize_prices(frame: pd.DataFrame | None) -> pd.DataFrame | None:
    """yfinance-Spalten -> eigene Namen (``PRICE_FIELDS``). Fehlende Spalten bleiben leer."""
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        return None
    renamed = frame.rename(columns={yahoo: own for own, yahoo in PRICE_FIELDS.items()})
    return renamed.reindex(columns=list(PRICE_FIELDS))


@retry(
    retry=retry_if_not_exception_type(YFRateLimitError),
    stop=stop_after_attempt(2),
    wait=wait_exponential(multiplier=1, min=1, max=4),
    reraise=True,
)
def _price_history(yt: Any, start: date | None) -> pd.DataFrame | None:
    window: dict[str, Any] = {"period": "max"} if start is None else {"start": start}
    with _yahoo_errors_raised():
        frame = yt.history(**window, auto_adjust=False, actions=True)
    return frame if isinstance(frame, pd.DataFrame) and not frame.empty else None


def price_frames(
    yt: Any, symbol: str, start: date | None, known_splits: frozenset[date]
) -> pd.DataFrame | None:
    """Kurshistorie ab ``start`` (``None``: die ganze). Ein Fehler kostet nur diese Woche.

    Ein Split passt bei Yahoo alle frueheren Kurse an. Steht im Fenster ein Split, der
    noch nicht gespeichert ist, wird deshalb die ganze Historie geholt - so entstehen
    fuer alle betroffenen Tage neue Versionen. Scheitert das, gibt es diese Woche keine
    Kurse: Gespeichert gaelte der Split als bekannt, und die Altkurse blieben unbereinigt.
    So steht er naechste Woche wieder im Fenster und loest den Vollabruf erneut aus.
    """
    try:
        frame = _price_history(yt, start)
    except Exception as e:
        note_rate_limit(e)
        log.warning("Kurshistorie %s nicht abrufbar: %s", symbol, e)
        return None
    if frame is None or start is None:
        return frame
    new_splits = split_days(normalize_prices(frame)) - known_splits
    if not new_splits:
        return frame
    log.info("Neuer Split bei %s (%s) - hole die ganze Kurshistorie", symbol, min(new_splits))
    try:
        full = _price_history(yt, None)
    except Exception as e:
        note_rate_limit(e)
        log.warning("Kurshistorie %s nach Split nicht abrufbar, diese Woche ohne: %s", symbol, e)
        return None
    if full is None:
        log.warning("Kurshistorie %s nach Split leer, diese Woche ohne Kurse", symbol)
    return full


def fetch_prices(
    symbol: str, start: date | None, known_splits: frozenset[date]
) -> pd.DataFrame | None:
    """Kurshistorie (ADR-0010, F1.4) mit eigenen Spaltennamen. Wirft nie."""
    return normalize_prices(price_frames(yf.Ticker(symbol), symbol, start, known_splits))


@lru_cache(maxsize=16)
@retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1.5, min=2, max=15))
def _fx_rate(from_ccy: str, to_ccy: str) -> float:
    """Wechselkurs 1 from_ccy -> to_ccy (z.B. USD -> EUR). Pro Run gecached."""
    symbol = FX_FIELDS["ticker"].format(source=from_ccy, target=to_ccy)
    rate = _to_float(yf.Ticker(symbol).fast_info.get(FX_FIELDS["price"]))
    if rate is None or rate <= 0:
        msg = f"kein Kurs fuer {symbol}"
        raise ValueError(msg)
    return rate


def _statement_fx(info: dict[str, Any], errors: list[str]) -> float | None:
    """Faktor von Berichts- in Handelswaehrung.

    1.0, wenn beide gleich (oder unbekannt). None, wenn der Kurs nicht zu
    bekommen ist - dann duerfen Abschlusswerte nicht gegen Marktdaten
    gerechnet werden.
    """
    trading = _info(info, "currency")
    reporting = _info(info, "financial_currency")
    if not trading or not reporting or trading == reporting:
        return 1.0
    try:
        return _fx_rate(reporting, trading)
    except Exception as e:
        errors.append(f"fx {reporting}->{trading} failed: {e}")
        log.warning("Wechselkurs %s->%s fehlgeschlagen: %s", reporting, trading, e)
        return None


def _additional[T](label: str, symbol: str, fetch: Callable[[], T], fallback: T) -> T:
    """Ein Zusatzabruf (ADR-0010). Nach einem Rate-Limit entfaellt er; ein unerwarteter
    Fehler kostet nur diese Daten, nie den Titel."""
    if _RATE_LIMIT.hit:
        return fallback
    try:
        return fetch()
    except Exception:
        log.exception("%s fuer %s nicht abrufbar - der Titel bleibt", label, symbol)
        return fallback


def fetch_one(
    ticker: Ticker, cfg: FetcherConfig, history: HistoryState | None = None
) -> Fundamentals:
    """Ein Titel. ``history`` sagt, bis wann seine Zeitreihen schon gespeichert sind."""
    _RATE_LIMIT.hit = False
    fetched_at = datetime.now(UTC)
    fund = Fundamentals(
        identity=Identity(symbol=ticker.symbol, name=ticker.name, index=ticker.index),
        provenance=Provenance(fetched_at=fetched_at),
    )

    try:
        info, income, balance, cashflow = _ticker_data(ticker.symbol)
    except Exception as e:
        fund.errors.append(f"fetch failed: {e}")
        log.warning("Fetch %s fehlgeschlagen: %s", ticker.symbol, e)
        return fund

    state = history or HistoryState()
    # Ab dem letzten gespeicherten Tag: Er kommt erneut mit, eine Korrektur wird sichtbar
    shares_start = state.last_share_date or cfg.shares_history_start
    price_start = (
        None
        if state.last_price_date is None
        else state.last_price_date - timedelta(days=cfg.price_overlap_days)
    )
    # Zusatzdaten (ADR-0010): nach einem Rate-Limit bleibt der Rest dieses Titels aus
    symbol = ticker.symbol
    consensus = _additional("Konsens", symbol, lambda: fetch_consensus(symbol), {})
    quarterly = _additional("Quartale", symbol, lambda: fetch_quarterly(symbol), {})
    shares = _additional(
        "Aktienanzahl", symbol, lambda: fetch_share_counts(symbol, shares_start), None
    )
    prices = _additional(
        "Kurse",
        symbol,
        lambda: fetch_prices(symbol, price_start, state.price_split_days),
        None,
    )
    if _RATE_LIMIT.hit:
        log.warning("Rate-Limit bei %s - restliche Zusatzdaten fehlen diese Woche", ticker.symbol)
    fund.raw = RawFetch(
        provider=PROVIDER,
        provider_version=provider_version(),
        info=info,
        statements={"income": income, "balance": balance, "cashflow": cashflow},
        consensus=consensus,
        quarterly=quarterly,
        shares=shares,
        prices=prices,
    )
    # Rohdaten bleiben unveraendert, gerechnet wird nur mit datierten Spalten
    income = _dated_columns(income, "income", fund.errors)
    balance = _dated_columns(balance, "balance", fund.errors)
    cashflow = _dated_columns(cashflow, "cashflow", fund.errors)
    fund.provenance.fiscal_period_end = _fiscal_period_end(income)

    fund.identity.currency = _info(info, "currency")
    fund.identity.financial_currency = _info(info, "financial_currency")
    fund.identity.sector = _info(info, "sector")
    fund.identity.industry = _info(info, "industry")

    fund.market = MarketData(
        price=_to_float(_info(info, "price")),
        market_cap=_to_float(_info(info, "market_cap")),
        enterprise_value=_to_float(_info(info, "enterprise_value")),
        shares_outstanding=_to_float(_info(info, "shares_outstanding")),
    )

    statements = StatementFigures(
        revenue=_latest(_pick(income, "revenue")),
        ebit=_latest(_pick(income, "ebit")),
        ebitda=_latest(_pick(income, "ebitda")),
        gross_profit=_latest(_pick(income, "gross_profit")),
        operating_income=_latest(_pick(income, "operating_inc")),
        net_income=_latest(_pick(income, "net_income")),
        pretax_income=_latest(_pick(income, "pretax_income")),
        tax_expense=_latest(_pick(income, "tax_expense")),
        total_assets=_latest(_pick(balance, "total_assets")),
        total_equity=_latest(_pick(balance, "total_equity")),
        total_debt=_latest(_pick(balance, "total_debt")),
        cash=_latest(_pick(balance, "cash")),
        fcf=_latest(_pick(cashflow, "fcf")),
        operating_cash_flow=_latest(_pick(cashflow, "op_cash")),
        capex=_latest(_pick(cashflow, "capex")),
        buybacks=_latest(_pick(cashflow, "buybacks")),
        revenue_history=_history(_pick(income, "revenue")),
        eps_history=_history(_pick(income, "diluted_eps")),
        net_income_history=_history(_pick(income, "net_income")),
        ebit_history=_history(_pick(income, "ebit")),
        years=_fiscal_years(income, balance, cashflow),
    )
    market = MarketFigures(
        market_cap=fund.market.market_cap,
        enterprise_value=fund.market.enterprise_value,
        trailing_pe=_to_float(_info(info, "trailing_pe")),
        price_to_book=_to_float(_info(info, "price_to_book")),
        dividend_yield=_dividend_yield(info),
    )
    fx = _statement_fx(info, fund.errors)
    fund.provenance.statement_fx = fx
    # Netto-Emission (F2.2) und Momentum (F2.3): gespeicherte Tage plus die neuen aus diesem
    # Abruf; ein Tag, der neu mitkommt, gilt in seinem neuen Stand
    price_history = {**state.stored_prices, **daily_price_bars(prices, fetched_at=fetched_at)}
    fund.market.momentum_12_1 = momentum_12_1(price_history, as_of=fetched_at.date())
    share_history = ShareHistory(
        counts={**state.stored_shares, **daily_share_counts(shares)},
        splits={day: bar.split for day, bar in price_history.items() if bar.split > 0},
        as_of=fetched_at.date(),
    )
    metrics = compute_metrics(
        statements,
        market,
        fx=fx,
        default_tax_rate=cfg.default_tax_rate,
        shares=share_history,
    )
    # Bei abweichender Berichtswaehrung aus umgerechneten Abschluessen neu berechnet
    fund.market.enterprise_value = metrics.enterprise_value
    fund.value = ValueMetrics(**_fields_of(metrics, ValueMetrics))
    fund.quality = QualityMetrics(**_fields_of(metrics, QualityMetrics))
    fund.growth = Growth(**_fields_of(metrics, Growth))
    return fund


class YahooFundamentals:
    """``FundamentalsProvider`` ueber yfinance. Je Abruf ein neues Objekt (``build_adapters``)."""

    def __init__(self, cfg: FetcherConfig) -> None:
        self.cfg = cfg
        # "Pro Run gecached": Im dauerhaft laufenden Dienst galt der Cache sonst ueber alle
        # Wochenlaeufe, und die Umrechnung der Abschluesse nutzte alte Kurse (Nebenbefund D2.3)
        _fx_rate.cache_clear()

    def fetch(self, ticker: Ticker, history: HistoryState | None = None) -> Fundamentals:
        return fetch_one(ticker, self.cfg, history=history)


# --- D2.1: Suche nach Name oder Symbol (Port ``TextSearch``) ------------------------------


def _quote_value(quote: dict[str, Any], key: str) -> str | None:
    for field in SEARCH_FIELDS[key]:
        value = quote.get(field)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def hits_from_yahoo_search(quotes: list[Any]) -> list[SecurityHit]:
    """Treffer von ``yf.Search``: nur Aktien und Fonds, ohne ISIN (Yahoo nennt keine)."""
    hits: list[SecurityHit] = []
    for quote in quotes:
        if not isinstance(quote, dict):
            continue
        asset_class = SEARCH_TYPES.get(_quote_value(quote, "type") or "")
        symbol = _quote_value(quote, "symbol")
        if asset_class is None or symbol is None:
            continue
        listing = Listing(symbol=symbol, ticker=symbol, exchange=_quote_value(quote, "exchange"))
        hits.append(
            SecurityHit(
                isin=None,
                name=_quote_value(quote, "name") or symbol,
                asset_class=asset_class,
                listings=(listing,),
                source="yahoo",
            )
        )
    return hits


class YahooTextSearch:
    """``TextSearch`` ueber ``yf.Search``.

    Bewusst ohne ``_yahoo_errors_raised``: Die Suche laeuft in den Threads des Request/Reply, auch
    waehrend des Wochenlaufs, und die Einstellung von yfinance gilt global. Verschluckt yfinance
    einen Fehler, kommt eine leere Liste; der Anwendungsfall behaelt leere Ergebnisse deshalb
    nicht im Speicher.
    """

    def __init__(self, *, timeout: int = 8) -> None:
        self._timeout = timeout

    def search(self, text: str, limit: int) -> list[SecurityHit]:
        quotes = yf.Search(text, max_results=limit, news_count=0, timeout=self._timeout).quotes
        return hits_from_yahoo_search(list(quotes or []))[:limit]


# --- D2.3: Tageskurse (Sammelabruf, Waehrung, Wechselkurs) -----------------------------

DOWNLOAD_PERIOD = "5d"  # reicht ueber Wochenende und Feiertage


def quotes_from_download(frame: pd.DataFrame | None, symbols: list[str]) -> dict[str, Quote]:
    """Letzter Schlusskurs je Symbol aus ``yf.download`` (Spalten je Symbol, bei einem Symbol
    auch ohne MultiIndex). Symbole ohne Kurs fehlen."""
    if frame is None or frame.empty:
        return {}
    close = PRICE_FIELDS["close"]
    quotes: dict[str, Quote] = {}
    for symbol in symbols:
        if isinstance(frame.columns, pd.MultiIndex):
            if (symbol, close) not in frame.columns:
                continue
            series = frame[(symbol, close)]
        elif len(symbols) == 1 and close in frame.columns:
            series = frame[close]
        else:
            continue
        series = pd.to_numeric(series, errors="coerce").dropna()
        series = series[series > 0]
        if series.empty:
            continue
        day = pd.Timestamp(series.index[-1]).date()
        quotes[symbol] = Quote(symbol, day, float(series.iloc[-1]))
    return quotes


class YahooPrices:
    """Tageskurse ueber yfinance: Sammelabruf, Waehrung je Symbol, Wechselkurs nach EUR.

    Ohne ``_yahoo_errors_raised``: Der Abruf laeuft im Handler-Thread neben anderen Abrufen, die
    Einstellung von yfinance gilt global. Ein verschluckter Fehler ergibt fehlende Kurse.
    """

    def latest_closes(self, symbols: list[str]) -> dict[str, Quote]:
        frame = yf.download(
            symbols,
            period=DOWNLOAD_PERIOD,
            interval="1d",
            group_by="ticker",
            auto_adjust=False,
            progress=False,
            threads=False,
            multi_level_index=True,
        )
        return quotes_from_download(frame, symbols)

    def currency(self, symbol: str) -> str | None:
        value = yf.Ticker(symbol).fast_info.get(PRICE_FIELDS["currency"])
        return value if isinstance(value, str) and value else None

    def rate_to_eur(self, currency: str) -> float | None:
        """1 Einheit ``currency`` in EUR, ohne Cache: Jeder Tag braucht den neuen Kurs."""
        symbol = FX_FIELDS["ticker"].format(source=currency, target="EUR")
        rate = _to_float(yf.Ticker(symbol).fast_info.get(FX_FIELDS["price"]))
        return rate if rate is not None and rate > 0 else None


# --- D2.4: Fonds anderer Anbieter (funds_data) -----------------------------------------

FUNDS_SOURCE = "yahoo"


def _percentages(raw: Any, labels: dict[str, str] | None = None) -> dict[str, float]:
    """``{Schluessel: Anteil}`` -> ``{Bezeichnung: Prozent}``, ohne Nullen, die groesste zuerst."""
    if not isinstance(raw, dict):
        return {}
    shares = {
        (labels or {}).get(str(key), str(key)): share * 100
        for key, value in raw.items()
        if (share := _to_float(value))
    }
    return {key: round(value, 6) for key, value in sorted(shares.items(), key=lambda kv: -kv[1])}


def _expense_ratio(operations: Any) -> float | None:
    if not isinstance(operations, pd.DataFrame) or operations.empty:
        return None
    if FUNDS_FIELDS["ter"] not in operations.index:
        return None
    share = _to_float(operations.loc[FUNDS_FIELDS["ter"]].iloc[0])
    return None if share is None else round(share * 100, 6)


def _top_holdings(frame: Any) -> tuple[Holding, ...]:
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        return ()
    holdings: list[Holding] = []
    for symbol, row in frame.iterrows():
        share = _to_float(row.get(FUNDS_FIELDS["holding_weight"]))
        if share is None:
            continue
        ticker = str(symbol) if symbol is not None and str(symbol).strip() else None
        name = row.get(FUNDS_FIELDS["holding_name"])
        holdings.append(
            Holding(
                name=str(name) if isinstance(name, str) and name else ticker or "-",
                weight=round(share * 100, 6),
                ticker=ticker,
            )
        )
    return tuple(holdings)


def composition_from_funds(isin: str, funds: Any, as_of: date) -> EtfComposition | None:
    """``funds_data`` eines Fonds -> unvollstaendige Zusammensetzung (zehn groesste Positionen,
    keine Laender). Ohne jede Angabe ``None``: yfinance meldet Fehler auch als leere Antwort."""
    overview = getattr(funds, FUNDS_FIELDS["overview"], None)
    provider = overview.get(FUNDS_FIELDS["provider"]) if isinstance(overview, dict) else None
    ter = _expense_ratio(getattr(funds, FUNDS_FIELDS["operations"], None))
    asset_classes = _percentages(
        getattr(funds, FUNDS_FIELDS["asset_classes"], None), FUNDS_ASSET_CLASSES
    )
    sectors = _percentages(getattr(funds, FUNDS_FIELDS["sectors"], None))
    holdings = _top_holdings(getattr(funds, FUNDS_FIELDS["top_holdings"], None))
    if ter is None and not asset_classes and not sectors and not holdings:
        return None
    return EtfComposition(
        isin=isin,
        source=FUNDS_SOURCE,
        as_of=as_of,
        complete=False,
        facts=FundFacts(ter=ter, provider=provider if isinstance(provider, str) else None),
        holdings=holdings,
        sectors=sectors,
        asset_classes=asset_classes,
    )


class YahooFunds:
    """``EtfSource`` (D2.4) fuer Fonds ohne Anbieterdatei: TER, Anlageklassen, Sektoren und die
    zehn groessten Positionen aus ``funds_data``, als unvollstaendig gekennzeichnet.

    Ohne ``_yahoo_errors_raised`` wie die Suche: Ein verschluckter Fehler ergibt eine leere
    Antwort, und die ist kein Stand (``composition_from_funds``).
    """

    name = FUNDS_SOURCE

    def __init__(self, *, today: Callable[[], date] = date.today) -> None:
        self._today = today

    def composition(self, isin: str, symbol: str | None) -> EtfComposition | None:
        if not symbol:
            return None
        return composition_from_funds(isin, yf.Ticker(symbol).funds_data, self._today())


def _url(value: Any) -> str | None:
    if isinstance(value, Mapping):
        url = value.get(NEWS_FIELDS["url_value"])
        return url if isinstance(url, str) and url.strip() else None
    return None


def raw_news(item: Mapping[str, Any]) -> RawNews | None:
    """Eine Meldung von ``get_news`` (D6.2) ohne Feldnamen von Yahoo; ohne URL oder Datum keine."""
    content = item.get(NEWS_FIELDS["content"])
    if not isinstance(content, Mapping):
        return None
    url = _url(content.get(NEWS_FIELDS["url"])) or _url(content.get(NEWS_FIELDS["click_url"]))
    title = content.get(NEWS_FIELDS["title"])
    try:
        published = datetime.fromisoformat(str(content.get(NEWS_FIELDS["published"])))
    except ValueError:
        return None
    if url is None or not isinstance(title, str):
        return None
    if published.tzinfo is None:
        published = published.replace(tzinfo=UTC)
    provider = content.get(NEWS_FIELDS["provider"])
    source = provider.get(NEWS_FIELDS["provider_name"]) if isinstance(provider, Mapping) else None
    finance = content.get(NEWS_FIELDS["finance"])
    listed = finance.get(NEWS_FIELDS["tickers"]) if isinstance(finance, Mapping) else None
    tickers = tuple(
        str(entry[NEWS_FIELDS["ticker_symbol"]])
        for entry in (listed or [])
        if isinstance(entry, Mapping) and entry.get(NEWS_FIELDS["ticker_symbol"])
    )
    summary = content.get(NEWS_FIELDS["summary"]) or content.get(NEWS_FIELDS["description"])
    return RawNews(
        provider_id=str(content.get(NEWS_FIELDS["id"]) or item.get(NEWS_FIELDS["id"]) or url),
        title=title,
        url=url,
        published_at=published.astimezone(UTC),
        source=source if isinstance(source, str) else None,
        summary=summary if isinstance(summary, str) else None,
        tickers=tickers,
        kind="company" if source in NEWS_COMPANY_WIRES else "press",
    )


class YahooNews:
    """``NewsProvider`` (D6.2) ueber ``get_news``: nur Aktien, ETFs haben bei Yahoo keine News.

    Ohne ``_yahoo_errors_raised`` wie die Kurse: Der Abruf laeuft im Handler-Thread neben anderen,
    die Einstellung von yfinance gilt global. Eine Ausnahme kostet das Wertpapier (``errors``),
    eine verschluckte ergibt keine Meldungen.
    """

    name = "yahoo"

    def __init__(
        self,
        *,
        ticker: Callable[[str], Any] = yf.Ticker,
        pause: float = NEWS_PAUSE,
        budget: timedelta = NEWS_BUDGET,
        timer: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ticker = ticker
        self._pause = pause
        self._budget = budget.total_seconds()
        self._timer = timer

    def fetch(self, securities: Sequence[NewsRef], since: datetime) -> NewsBatch:
        del since  # Yahoo kennt keinen Zeitraum, es liefert die juengsten
        raw: list[tuple[str, RawNews]] = []
        errors: dict[str, str] = {}
        asked = 0
        deadline = self._timer() + self._budget
        for ref in securities:
            if ref.asset_class != "equity" or ref.query_symbol is None:
                continue
            if self._timer() >= deadline:
                errors[ref.isin] = NEWS_BUDGET_ERROR
                continue
            if asked and self._pause:
                time.sleep(self._pause)
            asked += 1
            try:
                items = self._ticker(ref.query_symbol).get_news(count=NEWS_COUNT, tab=NEWS_TAB)
            except Exception as error:
                errors[ref.isin] = f"{type(error).__name__}: {error}"
                continue
            for item in items or []:
                if isinstance(item, Mapping) and (news := raw_news(item)) is not None:
                    raw.append((ref.isin, news))
        return NewsBatch(raw, errors, asked=asked, language=NEWS_LANGUAGE)
