"""Antwortmodelle der REST-API v1 (P3.2).

Sie sind der Vertrag mit dem Frontend: Der OpenAPI-Snapshot und der daraus generierte Client
(P3.5) leiten sich von ihnen ab. Aenderungen nur additiv (frontend.md).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, SecretStr, model_validator

from va_contracts.bank import (
    MAX_SECRET,
    SOURCE_ID_PATTERN,
    AccountKind,
    BankLabelV1,
    BankStatusV1,
    ChallengeKind,
    ConnectionLabel,
    ConnectionStatus,
    LoginName,
    SourceAuth,
    SourceCapability,
    SourceKind,
    SyncFailReason,
    SyncState,
)
from va_contracts.events.v1.ranking import ValueTrapReason
from va_contracts.news import NewsKind, NewsMatchedBy, NewsRelevance
from va_contracts.portfolio import (
    MAX_FILE_BYTES,
    MAX_LINES,
    MAX_NAME,
    MAX_TEXT,
    Amount,
    BankId,
    BankImportOutcome,
    BankLinkEntryV1,
    HintAckV1,
    HintParamsV1,
    HintParamsVersionV1,
    NewsReadMarkerV1,
    Quantity,
    TargetClass,
    TargetVersionV1,
)
from va_contracts.profile import ProfileParamsV1
from va_contracts.reports import ReportModule, ReportScheduleV1, SubscriptionStatus
from va_contracts.securities import IsinStr


class _Model(BaseModel):
    # Tippfehler in einer Abfrage sollen auffallen, statt still zu fehlen
    model_config = ConfigDict(extra="forbid")


class RunSummary(_Model):
    id: int
    kind: str  # batch / rescore / import
    status: str  # running / success / partial / no_data / failed
    started_at: datetime
    finished_at: datetime | None
    dry_run: bool
    force_refresh: bool
    universe_mode: str | None
    universe_size: int | None
    scored_count: int | None
    failed_count: int | None
    exit_code: int | None


class RunDetail(RunSummary):
    app_version: str
    error: str | None
    fetch_run_id: int | None
    scoring_run_id: int | None
    report_id: int | None


class RunStart(_Model):
    """Ein Run aus dem UI (P4.7); die Optionen wie ``RunOptionsV1`` im Event."""

    force_refresh: bool = Field(
        default=False, description="Snapshot vom selben Tag nicht wiederverwenden"
    )
    dry_run: bool = Field(default=False, description="Mail rendern und speichern, nicht senden")
    notify: bool = Field(default=True, description="Mail verschicken; aus fuer Test-Runs")


class RunStarted(_Model):
    id: int  # batch.run.id; Fortschritt und Ergebnis kommen ueber den WebSocket


class RankingRow(_Model):
    rank: int | None  # leer: am Groessenfilter gescheitert
    symbol: str
    name: str | None
    index: str | None
    sector: str | None
    passed_filter: bool
    composite_score: float | None  # leer ohne beide Teilscores (M1)
    value_score: float | None
    quality_score: float | None
    value_trap_flag: bool | None
    # F2.3: welche Regel das Flag gesetzt hat; leer ohne Flag und bei aelteren Laeufen
    value_trap_reason: ValueTrapReason | None
    market_cap: float | None
    currency: str | None
    ev_ebit: float | None
    pb_ratio: float | None
    p_fcf: float | None
    shareholder_yield: float | None
    # F2.2: Netto-Emission (im Profil v1 abgeschaltet)
    net_share_issuance: float | None
    roic: float | None
    fcf_margin: float | None
    operating_margin: float | None
    net_debt_ebitda: float | None
    earnings_stability: float | None
    # F2.1: Bilanzqualitaet (im Profil v1 abgeschaltet)
    f_score: int | None
    operating_accruals: float | None
    cfo_assets: float | None


class RunProfile(_Model):
    """Profil eines Bewertungslaufs (Track G, G3)."""

    id: int
    version: int
    name: str | None


class Ranking(_Model):
    scoring_run_id: int
    fetch_run_id: int | None
    origin: str  # live / rescore / import
    created_at: datetime
    fetched_on: date | None  # Tag des Abrufs
    universe_source: str | None
    value_weight: float | None  # Import: keine Konfiguration gespeichert
    quality_weight: float | None
    # Track G (G3), additiv: Profil und Parameter, mit denen gerechnet wurde; leer bei Altdaten
    profile: RunProfile | None = None
    params: ProfileParamsV1 | None = None
    rows: list[RankingRow]


class Snapshot(_Model):
    fetch_run_id: int
    fetched_on: date
    fetch_ok: bool
    price: float | None
    currency: str | None
    market_cap: float | None
    # F2.3: 12-1-Momentum, nur fuer die Value-Trap-Regel
    momentum_12_1: float | None
    ev_ebit: float | None
    pe_ratio: float | None
    pb_ratio: float | None
    p_fcf: float | None
    dividend_yield: float | None
    shareholder_yield: float | None
    # F2.2: Netto-Emission (im Profil v1 abgeschaltet)
    net_share_issuance: float | None
    roic: float | None
    fcf_margin: float | None
    operating_margin: float | None
    net_debt_ebitda: float | None
    earnings_stability: float | None
    # F2.1: Bilanzqualitaet (im Profil v1 abgeschaltet)
    f_score: int | None
    operating_accruals: float | None
    cfo_assets: float | None
    revenue_growth_5y: float | None
    eps_growth_5y: float | None
    errors: list[str]


class ScorePoint(_Model):
    scoring_run_id: int
    created_at: datetime
    origin: str
    rank: int | None
    passed_filter: bool
    composite_score: float | None
    value_score: float | None
    quality_score: float | None
    value_trap_flag: bool | None
    # F2.3: welche Regel das Flag gesetzt hat
    value_trap_reason: ValueTrapReason | None
    # Track G (G3), additiv: Titel mit Rang im selben Lauf, fuer "Rang 1 von N"
    ranked_count: int | None = None


class FactorRanks(_Model):
    """Perzentile je Faktor eines Titels im juengsten Bewertungslauf (Track G, G3)."""

    scoring_run_id: int
    # Faktor -> Anteil der Titel, die schlechter abschneiden (0 bis 1). Genau die Faktoren des
    # Profils dieses Laufs; null, wenn Daten fehlten.
    ranks: dict[str, float | None]


class InstrumentAnchors(_Model):
    """Fundamentale Anker eines Titels im juengsten Bewertungslauf (F3.1, F3.2a).

    Nicht im Composite. ``_r_low`` und ``_r_high``: bei Kapitalkosten 1 Prozentpunkt darunter
    und darueber. Kapitalkosten, Endwachstum und Jahre stehen in den Parametern des Laufs.
    """

    scoring_run_id: int
    epv_per_share: float | None  # Handelswaehrung
    price_to_epv: float | None
    implied_fcf_growth: float | None
    price_to_epv_r_low: float | None
    price_to_epv_r_high: float | None
    implied_fcf_growth_r_low: float | None
    implied_fcf_growth_r_high: float | None


class Instrument(_Model):
    symbol: str
    isin: str | None
    name: str | None
    index: str | None
    sector: str | None
    industry: str | None
    latest: Snapshot | None  # neuester gueltiger Abruf
    score_history: list[ScorePoint]  # aeltester zuerst
    factor_ranks: FactorRanks | None = None  # G3; leer ohne Bewertung im juengsten Lauf
    # F3.2a: leer ohne Anker im juengsten Lauf (Finanzwerte, fehlende Daten)
    anchors: InstrumentAnchors | None = None


class Report(_Model):
    id: int
    run_id: int | None
    scoring_run_id: int | None
    subject: str
    generated_at: datetime
    csv_filename: str
    html: str


# --- Scoring-Profile (P3.3, ADR-0009) -------------------------------------------------------


class Factor(_Model):
    """Ein Faktor des Katalogs. Welche aktiv sind, steht im Profil; die Richtung ist fest."""

    key: str
    group: Literal["value", "quality"]
    label: str
    better: Literal["low", "high"]  # niedriger oder hoeher Wert ist besser
    hint: str  # Methodik-Hinweis fuer das UI


class ProfileVersion(_Model):
    version: int
    params: ProfileParamsV1
    parent_version: int | None  # die Version, auf der diese beruht
    comment: str | None
    created_at: datetime
    active: bool


class ProfileSummary(_Model):
    id: int
    name: str
    created_at: datetime
    latest_version: int | None
    active_version: int | None  # leer, wenn ein anderes Profil aktiv ist


class ProfileDetail(ProfileSummary):
    versions: list[ProfileVersion]  # neueste zuerst


class SaveProfileVersion(_Model):
    params: ProfileParamsV1
    comment: str | None = Field(default=None, max_length=500)


class SavedProfileVersion(_Model):
    profile_id: int
    version: int
    parent_version: int


class ActivateProfileVersion(_Model):
    version: int = Field(ge=1)


class ActivatedProfile(_Model):
    profile_id: int
    version: int


class ActiveProfileRef(_Model):
    profile_id: int
    name: str
    version: int


class PreviewRow(_Model):
    """Ein Titel mit den neuen params und, zum Vergleich, mit dem aktiven Profil."""

    symbol: str
    name: str | None
    index: str | None
    passed_filter: bool
    rank: int | None
    rank_active: int | None
    composite_score: float | None
    value_score: float | None
    quality_score: float | None
    value_trap_flag: bool | None
    # F2.3: welche Regel das Flag mit den neuen params gesetzt hat
    value_trap_reason: ValueTrapReason | None
    value_trap_flag_active: bool | None


class Preview(_Model):
    scoring_run_id: int  # dessen Abruf ist die Grundlage
    fetch_run_id: int
    fetched_on: date | None
    active: ActiveProfileRef | None
    top: int
    entered: list[str]  # neu in den Top ``top``, nach neuem Rang
    left: list[str]  # nicht mehr in den Top ``top``, nach altem Rang
    trap_changed: list[str]  # Value-Trap-Markierung geaendert
    rows: list[PreviewRow]  # nach neuem Rang


# D1.1: Anmeldung (docs/architecture/depot/nutzer.md)
PASSWORD_MAX = 1024  # Obergrenze gegen sehr lange Eingaben vor dem teuren Hash


class LoginRequest(_Model):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=PASSWORD_MAX)


class Me(_Model):
    """Das eigene Konto, ohne Anmeldedaten."""

    id: int
    username: str
    role: Literal["admin", "user"]
    display_name: str | None
    email: str | None
    # D1.4: Einmal-Passwort; bis es ersetzt ist, antworten die anderen Endpunkte mit 403
    must_change_password: bool
    # D1.6: neue Adresse, die auf den Link aus der Mail wartet; bis dahin gilt ``email``
    pending_email: str | None = None
    # F28: wann ``email`` per Link bestaetigt wurde; fehlt auch bei einer Adresse, die ein Admin
    # eingetragen hat (sie gilt als bestaetigt)
    email_confirmed_at: datetime | None = None
    # D11.2 (MFA-03): Pflicht fuer die Rolle; ohne aktiven Schluessel „Einrichtung noetig“: bis
    # dahin antworten die anderen Endpunkte mit 403
    second_factor_required: bool = False
    must_enroll_second_factor: bool = False


class SessionState(_Model):
    """Wer angemeldet ist; ``user`` fehlt ohne gueltige Sitzung (D1.4)."""

    user: Me | None


# D1.4: eigenes Konto und Nutzerverwaltung (NUT-11, Rollen)
class PasswordChange(_Model):
    current_password: str = Field(min_length=1, max_length=PASSWORD_MAX)
    new_password: str = Field(min_length=1, max_length=PASSWORD_MAX)


class ProfileUpdate(_Model):
    """Anzeigename; leer entfernt ihn. Eine neue Mail-Adresse gilt erst nach dem Link aus der Mail
    (D1.6); ohne ``email`` bleibt die Adresse, wie sie ist."""

    display_name: str | None = Field(default=None, max_length=100)
    email: str | None = Field(default=None, max_length=254)


class EmailConfirmation(_Model):
    """Das Token aus dem Link der Bestaetigungsmail (D1.6)."""

    token: str = Field(min_length=1, max_length=200)


class DataExport(_Model):
    """Alle eigenen Daten (D1.6, NUT-12), je Tabelle eine Liste, ohne Hashes und Tokens."""

    exported_at: datetime
    account: list[dict[str, Any]]
    profiles: list[dict[str, Any]]
    statuses: list[dict[str, Any]]
    credentials: list[dict[str, Any]]  # wann ein Passwort gesetzt wurde, ohne Hash
    sessions: list[dict[str, Any]]
    logins: list[dict[str, Any]]
    email_confirmations: list[dict[str, Any]]
    # D3.2: die eigenen Depots aus portfolio, auch archivierte, mit allen Depotstaenden
    depots: list[DepotExport] = Field(default_factory=list)
    # D7.2: Abos der Depotberichte mit allen Versionen
    report_subscriptions: list[dict[str, Any]] = Field(default_factory=list)
    # D11.2: zweiter Faktor je Tabelle, ohne oeffentliche Schluessel, Credential-IDs, Hashes und
    # Challenges (MFA-10)
    second_factor: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)
    # D7.3: Slots der Depotberichte mit allen Zustaenden
    report_slots: list[dict[str, Any]] = Field(default_factory=list)
    # D9.1: Bankverbindungen aus depot-gateway mit allen Namen, Status und Konten (maskiert)
    bank_connections: list[BankConnectionExport] = Field(default_factory=list)


class SessionInfo(_Model):
    """Eine gueltige Sitzung des eigenen Kontos; ``current`` ist die dieser Anfrage.

    Seit S09 ``key`` zum Beenden (``POST /me/sessions/{key}/revoke``), abgeleitet aus der
    Sitzung, nicht die Sitzungs-ID, und ``ip``, die Adresse bei der Anmeldung."""

    created_at: datetime
    last_seen: datetime
    expires_at: datetime
    user_agent: str | None
    current: bool
    key: str
    ip: str | None = None
    # D11.2: womit die Sitzung angemeldet wurde
    method: Literal["password", "webauthn", "recovery_code"] | None = None


class AccountSecondFactor(_Model):
    """Der zweite Faktor eines Kontos in der Nutzerverwaltung (D11.3, MFA-08): nur Zahlen, keine
    Schluessel. Zuruecksetzen mit ``POST …/reset-second-factor``."""

    available: bool  # RP-ID gesetzt, sonst ist der zweite Faktor aus
    required: bool  # Pflicht fuer die Rolle des Kontos
    must_enroll: bool  # Pflicht und noch kein Schluessel
    keys: int  # aktive Schluessel
    recovery_codes_left: int
    last_used_at: datetime | None  # juengste Anmeldung oder Bestaetigung mit einem Schluessel


class Account(_Model):
    """Ein Konto in der Nutzerverwaltung."""

    id: int
    username: str
    role: Literal["admin", "user"]
    display_name: str | None
    email: str | None
    active: bool
    must_change_password: bool
    created_at: datetime | None
    # S04: nach zu vielen Fehlversuchen gesperrt bis; aufheben mit ``POST …/unlock``
    locked_until: datetime | None = None
    # D11.3: Stand des zweiten Faktors; leer, wenn das web-api ihn nicht kennt
    second_factor: AccountSecondFactor | None = None


# D2.1: Wertpapiere ueber die ISIN (docs/architecture/depot/wertpapiere.md)
AssetClass = Literal["equity", "etf", "bond", "other"]


class Listing(_Model):
    """Handel an einem Boersenplatz; ``symbol`` ist das Yahoo-Symbol, falls es eines gibt."""

    symbol: str | None
    ticker: str | None
    exchange: str | None
    currency: str | None


class SecurityHit(_Model):
    """Ein Treffer der Suche. Treffer der Yahoo-Suche haben keine ISIN."""

    isin: str | None
    name: str
    asset_class: AssetClass
    listings: list[Listing]
    source: str  # catalog, openfigi, yahoo; weitere Quellen ohne neue API-Version


class BondTerms(_Model):
    """Ausstattung einer Anleihe aus ESMA FIRDS."""

    coupon: float | None
    maturity: date | None
    denomination: float | None
    seniority: str | None
    floating: bool


class EtfHolding(_Model):
    """Eine Position eines Fonds; Bezeichnungen wie bei der Quelle."""

    name: str
    weight: float  # in Prozent des Fondsvermoegens, bei Geldmarkt auch negativ
    isin: str | None
    ticker: str | None
    asset_class: str | None
    sector: str | None
    country: str | None
    currency: str | None


class Etf(_Model):
    """Stand eines Fonds aus dem letzten Wochenlauf (D2.4): Fondsdaten, Gewichte in Prozent und
    die groessten Positionen. ``complete`` sagt, ob die Quelle alle Positionen kennt."""

    source: str  # ishares, yahoo
    as_of: date
    complete: bool
    name: str | None  # Name beim Anbieter; der aus FIRDS ist oft gekuerzt
    ter: float | None  # laufende Kosten in Prozent pro Jahr
    fund_size: float | None  # in Millionen der Fondswaehrung
    fund_currency: str | None
    distribution: Literal["accumulating", "distributing"] | None
    provider: str | None
    effective_duration: float | None  # Anleihe-ETFs, in Jahren
    holdings_count: int
    top_holdings: list[EtfHolding]
    sectors: dict[str, float]
    countries: dict[str, float]
    asset_classes: dict[str, float]


class Security(_Model):
    """Ein Wertpapier mit Stammdaten, Listings und dem Listing fuer den Datenabruf."""

    isin: str
    name: str
    asset_class: AssetClass
    currency: str | None
    lei: str | None
    cfi: str | None
    bond: BondTerms | None
    listings: list[Listing]
    listing: Listing | None
    etf: Etf | None  # D2.4: nur bei ETFs, sofern eine Quelle sie kennt


# --- Depots (D3.2, docs/architecture/depot/depots.md) ------------------------------------
# Mengen und Betraege als Decimal: im JSON eine Zahl im String ("12.5"), nie float. Eingaben
# duerfen Zahl oder String sein. Die Grenzen sind die der Contracts (va_contracts.portfolio).

DepotKindName = Literal["depot", "watchlist"]


class PositionScore(_Model):
    """Scores einer Aktie im Depot (D4.2) aus dem juengsten Bewertungslauf, der sie kennt.

    ``reference``: ``universe`` = Titel des Rankings, mit denselben Werten wie dort und seinem
    Rang; ``below_size_filter`` = Universumstitel unter dem Groessenfilter, ``outside`` = Aktie
    ausserhalb von DAX/MDAX, beide ins Referenzuniversum eingeordnet. Ohne Composite nennt
    ``reason`` den Grund. ``as_of``: Stand des Abrufs dieses Bewertungslaufs.
    """

    scoring_run_id: int
    as_of: date
    symbol: str
    reference: Literal["universe", "below_size_filter", "outside"]
    rank: int | None
    value_score: float | None
    quality_score: float | None
    composite_score: float | None
    composite_percentile: float | None
    value_trap_flag: bool
    value_trap_reason: Literal["quality", "momentum"] | None
    industry_rule: bool
    reason: Literal["no_value", "no_quality", "no_data"] | None


class PositionValue(_Model):
    """Eine bewertete Position (D3.4): letzter Kurs mit Datum und Quelle, Wert in EUR.

    ``price`` in ``price_currency``, bei ``percent_of_par`` in Prozent vom Nennwert; ``fx_rate``
    ist 1 Einheit dieser Waehrung in EUR. Ohne Wert nennt ``missing`` den Grund (``price``,
    ``fx``, ``unit``), in einer Beobachtungsliste fehlt er ohne Grund. ``pending``: noch ohne
    Stammdaten ("wird geprueft").
    """

    isin: str
    name: str | None
    asset_class: AssetClass | None
    pending: bool
    quantity: Decimal | None
    unit: Literal["pieces", "nominal"]
    price: Decimal | None
    price_currency: str | None
    price_date: date | None
    price_source: str | None
    percent_of_par: bool
    fx_rate: Decimal | None
    value_eur: Decimal | None
    cost_basis_eur: Decimal | None
    difference_eur: Decimal | None
    missing: Literal["price", "fx", "unit"] | None
    score: PositionScore | None  # D4.2: nur bei Aktien, die ein Bewertungslauf kennt
    note: str | None  # F13 (DEP-11): die eigene Notiz der Position


class DepotValuation(_Model):
    """Bewertung eines Depots (D3.4): bewertete Positionen plus Kasse, in EUR.

    ``complete`` falsch heisst: ``unvalued`` Positionen haben keinen Wert, ``value_eur`` enthaelt
    sie nicht. ``price_date``: der aelteste Kurs der bewerteten Positionen. Einstand und Differenz
    nur, wo bekannt. ``positions`` nur bei ``GET /depots/{id}``.
    """

    value_eur: Decimal | None
    positions_eur: Decimal | None
    cash_eur: Decimal
    complete: bool
    unvalued: int
    pending: int
    cost_basis_eur: Decimal | None
    difference_eur: Decimal | None
    price_date: date | None
    positions: list[PositionValue]


# --- Analyse (D4.4, docs/architecture/depot/analyse.md) ----------------------------------
# Gewichte sind Bruchteile des Depotwerts (0,25 = 25 %), Betraege EUR auf Cent.


class AllocationSlice(_Model):
    """``key``: Anlageklasse, Waehrung, Sektor (wie bei yfinance) oder Land (ISO 3166); ohne
    Zuordnung ``cash``, ``bonds``, ``unknown`` oder ``no_look_through`` (ETF ohne Daten)."""

    key: str
    value_eur: Decimal
    weight: float


class Allocation(_Model):
    """Sektor und Land mit Durchschau durch die ETFs; Aktien nach ISIN-Land."""

    asset_class: list[AllocationSlice]
    currency: list[AllocationSlice]
    sector: list[AllocationSlice]
    country: list[AllocationSlice]


class ConcentrationTitle(_Model):
    isin: str
    name: str | None
    weight: float


class Concentration(_Model):
    """Mit Durchschau; ``lower_bound``: mindestens ein ETF kennt nur seine groessten Positionen
    oder keine (dann "mindestens"). ``effective_positions`` = 1 / Summe Gewicht^2."""

    largest: ConcentrationTitle | None
    top: list[ConcentrationTitle]
    top_weight: float
    effective_positions: float | None
    lower_bound: bool


class Quintile(_Model):
    quintile: int  # 1 = unterstes Fuenftel des Referenzuniversums, 5 = oberstes
    count: int
    weight: float


class FundQuality(_Model):
    """Look-through-Score eines ETF, erst ab 50 % bewertetem Gewicht (``covered``)."""

    isin: str
    score: float | None
    covered: float
    lower_bound: bool


class DepotQuality(_Model):
    """Wertgewichtet ueber die Aktien mit Score; ``covered``: Anteil ihres Werts mit Composite."""

    equity_eur: Decimal
    covered: float
    composite: float | None
    value_score: float | None
    quality_score: float | None
    value_traps: int
    quintiles: list[Quintile]
    funds: list[FundQuality]


class DepotCosts(_Model):
    etf_eur: Decimal
    covered: float
    ter: float | None  # Prozent pro Jahr, wertgewichtet
    running_costs_eur: Decimal | None


class BondPosition(_Model):
    """Kennzahlen zum letzten Kurs; ohne Rendite nennt ``special`` den Grund."""

    isin: str
    value_eur: Decimal | None
    maturity: date | None
    ytm: float | None
    modified_duration: float | None
    accrued: float | None
    next_coupon: date | None
    special: str | None


class MaturityYear(_Model):
    year: int
    value_eur: Decimal


class DepotBonds(_Model):
    bond_eur: Decimal
    covered: float
    ytm: float | None
    modified_duration: float | None
    maturities: list[MaturityYear]
    positions: list[BondPosition]


class DataQuality(_Model):
    positions: int
    valued: int
    look_through: float | None
    oldest_price: date | None
    oldest_score: date | None
    oldest_fund_data: date | None


class DepotAnalysis(_Model):
    """Analyse eines Depots (D4.4), bei jeder Anfrage aus dem neuesten Depotstand, den letzten
    Kursen, dem juengsten Bewertungslauf und den Stammdaten gerechnet."""

    value_eur: Decimal | None
    allocation: Allocation
    concentration: Concentration
    quality: DepotQuality
    costs: DepotCosts
    bonds: DepotBonds
    data: DataQuality


# --- Hinweise (D5.2, docs/architecture/depot/analyse.md, Hinweise) ------------------------------


class DepotHint(_Model):
    """Ein Hinweis: Beobachtung, keine Empfehlung. ``key`` = Regel und Gegenstand (ISIN,
    ``depot``, Sektor, Land, LEI, Jahr); ``status`` gegen den vorherigen Lauf. ``measured`` und
    ``threshold``: Anteile als Bruchteil, TER und Kurs in Prozent, Tage als Zahl."""

    key: str
    rule: str
    subject: str
    severity: Literal["info", "warning", "critical"]
    status: Literal["new", "existing", "resolved"]
    measured: float | None
    threshold: float | None
    as_of: date | None
    group: str
    title: str
    reason: str
    approach: str
    # D5.3: zur Kenntnis genommen, bis er schwerer wird oder sich der Messwert verschlechtert
    acknowledged: bool


class ComparisonCandidate(_Model):
    """D5.5: ein Titel zum Vergleich im selben Sektor, Werte wie im Ranking."""

    isin: str
    symbol: str
    name: str | None
    rank: int | None
    composite_score: float
    composite_percentile: float | None
    value_score: float | None
    quality_score: float | None


class DepotComparison(_Model):
    """D5.5 (HIN-06): Pruefkandidaten zu einer Aktie; ``enabled`` falsch, solange sie aus sind."""

    isin: str
    enabled: bool
    sector: str | None
    scoring_run_id: int | None
    as_of: date | None
    candidates: list[ComparisonCandidate]


class NewsLink(_Model):
    """D6.5: wozu eine Meldung im Depot gehoert. ``matched_by``: von der Quelle genannt
    (``source_symbol``), aus einer Pflichtmitteilung (``disclosure``) oder per Namensabgleich
    (``name``, im UI gekennzeichnet); ``relevance``: Hauptthema oder Erwaehnung (NEWS-13)."""

    isin: str
    matched_by: NewsMatchedBy
    relevance: NewsRelevance
    confidence: float


class NewsItem(_Model):
    """D6.5: eine Meldung ohne Volltext (NEWS-01); ``url`` nur mit http(s). ``new``: nach der
    Marke "gelesen bis" eingegangen."""

    news_id: int
    title: str
    url: str
    source: str
    published_at: datetime
    kind: NewsKind
    language: str
    snippet: str | None
    received_at: datetime
    new: bool
    links: list[NewsLink]


class DepotNews(_Model):
    """D6.5: die News zu den Positionen eines Depots, neueste zuerst."""

    depot_id: int
    read_until: datetime | None
    items: list[NewsItem]


class SecurityNews(_Model):
    """D6.5: die News zu einem Wertpapier aus den eigenen Depots, neueste zuerst."""

    isin: str
    read_until: datetime | None
    items: list[NewsItem]


class MarkNewsRead(_Model):
    """D6.5: die Marke "gelesen bis" mit Zeitzone; leer oder in der Zukunft: jetzt."""

    read_until: AwareDatetime | None = None


class NewsRead(_Model):
    read_until: datetime


class ReportSubscription(_Model):
    """D7.2: ein Abo der Depotberichte mit seiner juengsten Version. ``depot_ids`` leer: alle
    eigenen Depots zusammen; ``recipient``: die Mail-Adresse des Kontos (BER-06);
    ``next_due``: der naechste Termin, nur bei einem aktiven Abo."""

    id: int
    version: int
    status: SubscriptionStatus
    depot_ids: list[int]
    schedule: ReportScheduleV1
    modules: list[ReportModule]
    alerts: bool
    recipient: str | None
    created_at: datetime
    changed_at: datetime
    next_due: datetime | None


class ReportPreview(_Model):
    """D7.6 (BER-07): der Bericht, wie er jetzt verschickt wuerde, ohne Versand. ``html`` ist die
    Mail; das UI zeigt sie abgeschottet (``iframe`` mit ``sandbox``)."""

    subject: str
    html: str
    period_from: datetime
    period_to: datetime


class ReportSendNow(_Model):
    """D7.6 (BER-07): „Jetzt senden“ ist angefordert; die Mail folgt ueber portfolio und
    notification."""

    slot_id: int
    due_at: datetime
    period_from: datetime
    period_to: datetime


class DigestSummary(_Model):
    """D7.6 (BER-08): ein verschickter oder versuchter Depotbericht im Archiv."""

    id: int
    subscription_id: int
    slot_id: int
    period_from: datetime
    period_to: datetime
    subject: str
    created_at: datetime
    delivered: bool


class DigestDocument(DigestSummary):
    """D7.6: ein Bericht mit seinem HTML; das UI zeigt es abgeschottet."""

    html: str
    csv_filename: str | None


class SaveReportSubscription(_Model):
    """D7.2: Einstellungen eines Abos (BER-01, 02, 03); ``alerts`` schaltet die Sofortmeldung."""

    depot_ids: list[int] = Field(default_factory=list, max_length=50)
    schedule: ReportScheduleV1
    modules: list[ReportModule] = Field(min_length=1, max_length=6)
    alerts: bool = False


class HintRule(_Model):
    """D5.4: ein Eintrag des Katalogs der Hinweise; ``available`` falsch: noch nicht gerechnet."""

    rule: str
    group: str
    title: str
    reason: str
    approach: str
    available: bool


class DepotHintParams(_Model):
    """D5.3: Schwellen der Hinweise eines Depots; Version 0 heisst Standardwerte."""

    version: int
    params: HintParamsV1


class DepotTarget(_Model):
    """D5.3: Zielallokation je Anlageklasse (DEP-10), zusammen 100 %; leer ohne Ziel."""

    version: int
    shares: dict[TargetClass, float]


class DepotHints(_Model):
    """Die Hinweise des juengsten Laufs der Analyse; ohne Marktdaten ohne Lauf. ``names``
    (F27): Anzeigename je ISIN der Gegenstaende, auch von Positionen, die nicht mehr im Depot
    stehen."""

    analysis_run_id: int | None
    computed_at: datetime | None
    version: int
    hints: list[DepotHint]
    # D5.5: Pruefkandidaten eingeschaltet (HIN-06)
    candidates: bool
    names: dict[str, str]


class DepotBankLink(_Model):
    """D9.3b: das Depotkonto einer Bankverbindung, mit dem das Depot verknuepft ist. Neue
    Depotstaende kommen dann mit jedem Abruf (Herkunft ``bank``). ``cash_account_id``: das
    Verrechnungskonto als Kasse (D9.3c), leer heisst aus."""

    connection_id: int
    account_id: int
    cash_account_id: int | None
    linked_at: datetime


class Depot(_Model):
    """Ein eigenes Depot; ``version`` 0 heisst: noch kein Depotstand gespeichert.

    ``valuation`` (D3.4): fehlt, solange portfolio keine Marktdaten hat oder sie nicht lesbar sind.
    ``bank_link`` (D9.3b): das verknuepfte Depotkonto der Bank, sonst leer.
    """

    id: int
    kind: DepotKindName
    name: str
    description: str | None
    status: Literal["active", "archived"]
    created_at: datetime
    version: int
    positions: int
    valuation: DepotValuation | None
    bank_link: DepotBankLink | None = None


class HoldingLine(_Model):
    """Eine Position; in einer Beobachtungsliste ohne Menge und Einstand."""

    isin: IsinStr
    quantity: Quantity | None = None  # Stueck, bei Anleihen der Nennwert
    unit: Literal["pieces", "nominal"] = "pieces"
    cost_basis_eur: Annotated[Amount, Field(ge=0)] | None = None  # Einstand der ganzen Position
    note: Annotated[str, Field(max_length=MAX_TEXT)] | None = None


class CashLine(_Model):
    """Guthaben auf dem Verrechnungskonto, in EUR."""

    currency: Literal["EUR"] = "EUR"
    amount: Amount


class Holdings(_Model):
    """Ein Depotstand; ``version`` 0 ist der leere Stand vor der ersten Speicherung.
    ``as_of`` (D9.3b): bei Herkunft ``bank`` der Zeitpunkt des Abrufs, sonst leer."""

    depot_id: int
    version: int
    source: Literal["manual", "import", "bank"] | None
    created_at: datetime | None
    created_by: int | None
    lines: list[HoldingLine]
    cash: list[CashLine]
    as_of: datetime | None = None


# D3.5: Base64 von hoechstens ``MAX_FILE_BYTES`` (4 Zeichen je 3 Bytes, aufgerundet)
MAX_FILE_BASE64 = -(-MAX_FILE_BYTES // 3) * 4


class ImportFile(_Model):
    """Eine Datei im eigenen Format (D3.5, DEP-05): ``isin;menge;einstand;notiz`` und optional
    ``einheit``, ``;``, Dezimalkomma, UTF-8 (BOM erlaubt) oder Windows-1252, hoechstens 640 KiB.
    Als JSON statt multipart, damit schreibende Endpunkte nur JSON annehmen.

    D8.4: ``source`` waehlt ein fremdes Format (eine Datei-Quelle aus ``/bank/sources``, etwa
    ``file-portfolio-performance``); ohne ist es das eigene Format."""

    filename: Annotated[str, Field(max_length=255)] | None = None  # nur zur Anzeige
    content_base64: Annotated[str, Field(min_length=1, max_length=MAX_FILE_BASE64)]
    source: Annotated[str, Field(pattern=SOURCE_ID_PATTERN)] | None = None


class ImportEntry(_Model):
    """Eine ISIN im Abgleich: ``new``, ``changed``, ``unchanged`` oder ``removed``; ``pending``:
    noch ohne Stammdaten ("wird geprueft"); ``name`` (F27): der Anzeigename wie bei den
    Positionen, ohne Stammdaten leer."""

    isin: str
    status: Literal["new", "changed", "unchanged", "removed"]
    before: HoldingLine | None
    after: HoldingLine | None
    pending: bool
    name: str | None


class RejectedRow(_Model):
    """Eine Zeile der Datei, die nicht erkannt wurde."""

    line: int
    reason: str


class BankImport(_Model):
    """D9.6: was portfolio aus einem Abruf bei der Bank (``sync_id``) fuer das Depot gemacht hat.

    ``saved``: ein neuer Depotstand (``version``). ``rejected``: keiner, weil Zeilen nicht erkannt
    wurden (``rejected`` nach Zeile, hoechstens 50; ``rejected_total`` zaehlt alle). ``failed``:
    keiner, ``message`` sagt warum. ``outdated``: keiner, ein neuerer Abruf war schon
    uebernommen. ``warnings``: die Anmerkungen des Abgleichs. Gruende, Anmerkungen und Meldung
    koennen Text der Bank zitieren."""

    sync_id: str
    fetched_at: datetime
    created_at: datetime
    outcome: BankImportOutcome
    version: int | None
    rejected: list[RejectedRow]
    rejected_total: int
    warnings: list[str]
    message: str | None


class ImportPreview(_Model):
    """Abgleich mit dem Depotstand ``base_version`` (als ``If-Match`` fuers Uebernehmen).
    Uebernehmen geht nur ohne ``rejected``.

    D8.4, nur bei einem fremden Format: ``as_of`` ist der Stand laut Datei, ``warnings`` sind die
    Hinweise der Quelle und was angepasst wurde (Anleihen in Nennwert umgerechnet, Einstand ohne
    Waehrung als EUR); beim eigenen Format leer."""

    base_version: int
    entries: list[ImportEntry]
    rejected: list[RejectedRow]
    as_of: date | None
    warnings: list[str]


class BankSource(_Model):
    """Eine Depotquelle von depot-gateway (D8.4, BANK-02): ``kind`` ``file`` ist eine Datei in
    fremdem Format (ohne Anmeldung, ``auth`` ``none``), ab D9 ``bank``; ``capabilities`` sagt,
    was sie liefert (Bestand, Einstand, Kasse, Umsaetze)."""

    id: str
    name: str
    kind: SourceKind
    auth: SourceAuth
    capabilities: list[SourceCapability]


class BankConnection(_Model):
    """D9.1: eine eigene Bankverbindung (BANK-08). ``label`` ist ihr Name, ``status_at`` der
    Zeitpunkt des Status. Beendet bleibt beendet. Dieses System erteilt keine Auftraege."""

    id: int
    source: str
    login_name: str
    label: str
    status: ConnectionStatus
    created_at: datetime
    status_at: datetime


class BankAccount(_Model):
    """D9.1: ein Konto einer Bankverbindung, nur maskiert (``…4711``)."""

    id: int
    masked: str
    kind: AccountKind
    first_seen_at: datetime


class CreateBankConnection(_Model):
    """D9.1: eine Bank, die depot-gateway anbietet (``GET /bank/sources``, Art ``bank``), der
    Anmeldename dort und ein Name fuer die Verbindung. Keine PIN: Sie kommt erst beim Abruf."""

    source: Annotated[str, Field(pattern=SOURCE_ID_PATTERN)]
    login_name: LoginName
    label: ConnectionLabel


class RenameBankConnection(_Model):
    label: ConnectionLabel


class BankSyncEvent(_Model):
    """D9.3a: ein Zustand eines Abrufs ab ``at`` (Datenexport), ohne Geheimnisse."""

    state: SyncState
    reason: SyncFailReason | None
    at: datetime


class BankSyncLog(_Model):
    """D9.3a: ein Abruf mit seinen Zustaenden, aelteste zuerst (Datenexport)."""

    sync_id: str
    started_at: datetime
    events: list[BankSyncEvent]


class BankConnectionExport(_Model):
    """D9.1: eine Verbindung mit allen Namen, Status und Konten, aelteste zuerst (Datenexport).
    Seit D9.3a mit den Abrufen (``syncs``)."""

    connection: BankConnection
    labels: list[BankLabelV1]
    statuses: list[BankStatusV1]
    accounts: list[BankAccount]
    syncs: list[BankSyncLog] = Field(default_factory=list)


# D9.3a: PIN und TAN; ``SecretStr`` zeigt sich in ``repr`` und Logs als ``**********``
BankSecret = Annotated[SecretStr, Field(min_length=1, max_length=MAX_SECRET)]


class StartBankSync(_Model):
    """D9.3a: die PIN fuer genau diesen Abruf (BANK-04). Sie geht nur an depot-gateway und wird
    nirgends gespeichert; ein 422 wiederholt sie nicht."""

    pin: BankSecret


class AnswerBankSync(_Model):
    """D9.3a: die TAN; ohne TAN (``null``) „in der App freigegeben, bitte pruefen“."""

    tan: BankSecret | None = None


class BankChallenge(_Model):
    """D9.3a: Die Bank verlangt eine Freigabe: in der App (``decoupled``) oder per TAN.

    ``number`` zaehlt die Freigaben des Abrufs (eine neue hat eine neue Frist), ``deadline`` ist
    die Frist laut Bank. ``polling``: depot-gateway fragt selbst nach, ob freigegeben ist; sonst
    bestaetigt der Nutzer die Freigabe (``POST /bank/syncs/{id}/tan`` ohne TAN). ``image``: bei
    chipTAN QR das Bild als PNG in Base64, nur in ``GET /bank/syncs/{id}``."""

    kind: ChallengeKind
    text: str
    deadline: datetime | None
    number: int
    polling: bool
    has_image: bool
    image: str | None


class BankSync(_Model):
    """D9.3a: Stand eines Abrufs (BANK-07): ``started`` (verbinden, abrufen), ``challenge``
    (Freigabe noetig), ``done``, ``failed`` (mit ``reason`` und ``text``) oder ``cancelled``.
    ``accounts`` sind die Konten des Abrufs (Depots, seit D9.3c auch Verrechnungskonten der Art
    ``cash``), nur maskiert und nur bei ``done``. Ohne Geheimnisse."""

    sync_id: str
    connection_id: int
    state: SyncState
    changed_at: datetime
    challenge: BankChallenge | None
    reason: SyncFailReason | None
    text: str | None
    accounts: list[BankAccount]


class HistoryEntry(_Model):
    """Ein Depotstand im Verlauf, mit dem Unterschied zum vorherigen."""

    version: int
    source: Literal["manual", "import", "bank"]
    created_at: datetime
    created_by: int | None
    positions: int
    added: int
    changed: int
    removed: int


class SetBankLink(_Model):
    """D9.3b: ``connection_id`` und ``account_id`` (ein Depotkonto der Verbindung aus
    ``/bank/connections/{id}/accounts``) verknuepfen, beide leer loesen. ``cash_account_id``
    (D9.3c, nur mit Depotkonto): ein Verrechnungskonto derselben Verbindung, dessen Saldo bei
    jedem Abruf die Kasse ersetzt; leer heisst aus."""

    connection_id: BankId | None = None
    account_id: BankId | None = None
    cash_account_id: BankId | None = None

    @model_validator(mode="after")
    def _both_or_none(self) -> SetBankLink:
        if (self.connection_id is None) != (self.account_id is None):
            msg = "Verbindung und Depotkonto: beide oder keins"
            raise ValueError(msg)
        if self.cash_account_id is not None and self.account_id is None:
            msg = "Die Kasse vom Verrechnungskonto nur mit Depotkonto"
            raise ValueError(msg)
        return self


class CreateDepot(_Model):
    kind: DepotKindName = "depot"
    name: Annotated[str, Field(min_length=1, max_length=MAX_NAME)]
    description: Annotated[str, Field(max_length=MAX_TEXT)] | None = None


class UpdateDepot(_Model):
    name: Annotated[str, Field(min_length=1, max_length=MAX_NAME)]
    description: Annotated[str, Field(max_length=MAX_TEXT)] | None = None


class SaveHoldings(_Model):
    """Der ganze neue Depotstand; die Basisversion steht in ``If-Match``."""

    lines: list[HoldingLine] = Field(default_factory=list, max_length=MAX_LINES)
    cash: list[CashLine] = Field(default_factory=list, max_length=1)


class DepotExport(_Model):
    """Ein Depot mit allen Depotstaenden, aelteste zuerst (Datenexport)."""

    depot: Depot
    versions: list[Holdings]
    # D5.3: alle Versionen der Schwellen und der Zielallokation, alle Kenntnisnahmen
    hint_params: list[HintParamsVersionV1]
    targets: list[TargetVersionV1]
    acks: list[HintAckV1]
    # D6.4: alle Marken "gelesen bis" der News
    news_read: list[NewsReadMarkerV1]
    # D9.3b: alle Aenderungen der Verknuepfung mit einem Depotkonto
    bank_links: list[BankLinkEntryV1] = Field(default_factory=list)
    # D9.6: alle Ergebnisse der Abrufe bei der Bank, in der Reihenfolge des Speicherns
    bank_imports: list[BankImport] = Field(default_factory=list)


# --- D11.2: zweiter Faktor (ADR-0015), Optionen und Antworten nach WebAuthn Level 3 -------------
# Bytes als base64url ohne Auffuellen, Namen der Felder wie in der Spezifikation (der Browser
# liefert und erwartet sie so). Die Grenzen halten nur uebergrosse Eingaben ab; was gilt, prueft
# ``Fido2Verifier``.
_B64URL = r"^[A-Za-z0-9_-]*$"
_Transport = Annotated[str, Field(max_length=32)]
SecondFactorMethod = Literal["webauthn", "recovery_code"]


class PublicKeyCredentialDescriptorJSON(_Model):
    type: Literal["public-key"]
    id: str = Field(max_length=1400, pattern=_B64URL)
    transports: list[_Transport] | None = None


class PublicKeyCredentialRpEntity(_Model):
    id: str
    name: str


class PublicKeyCredentialUserEntityJSON(_Model):
    id: str
    name: str
    displayName: str


class PublicKeyCredentialParameters(_Model):
    type: Literal["public-key"]
    alg: int


class AuthenticatorSelectionCriteria(_Model):
    authenticatorAttachment: str | None = None
    residentKey: str | None = None
    requireResidentKey: bool | None = None
    userVerification: str | None = None


class PublicKeyCredentialCreationOptionsJSON(_Model):
    """``publicKey`` fuer ``navigator.credentials.create``."""

    rp: PublicKeyCredentialRpEntity
    user: PublicKeyCredentialUserEntityJSON
    challenge: str
    pubKeyCredParams: list[PublicKeyCredentialParameters]
    timeout: int | None = None
    excludeCredentials: list[PublicKeyCredentialDescriptorJSON] = Field(default_factory=list)
    authenticatorSelection: AuthenticatorSelectionCriteria | None = None
    hints: list[str] = Field(default_factory=list)
    attestation: str | None = None


class PublicKeyCredentialRequestOptionsJSON(_Model):
    """``publicKey`` fuer ``navigator.credentials.get``."""

    challenge: str
    timeout: int | None = None
    rpId: str | None = None
    allowCredentials: list[PublicKeyCredentialDescriptorJSON] = Field(default_factory=list)
    userVerification: str | None = None
    hints: list[str] = Field(default_factory=list)


class AuthenticatorAssertionResponseJSON(_Model):
    clientDataJSON: str = Field(max_length=4096, pattern=_B64URL)
    authenticatorData: str = Field(max_length=2048, pattern=_B64URL)
    signature: str = Field(max_length=1024, pattern=_B64URL)
    userHandle: str | None = Field(default=None, max_length=128, pattern=_B64URL)


class AuthenticationResponseJSON(_Model):
    """Antwort von ``navigator.credentials.get`` (``PublicKeyCredential.toJSON()``)."""

    id: str = Field(max_length=1400, pattern=_B64URL)
    rawId: str = Field(max_length=1400, pattern=_B64URL)
    type: Literal["public-key"]
    response: AuthenticatorAssertionResponseJSON
    authenticatorAttachment: str | None = Field(default=None, max_length=32)
    clientExtensionResults: dict[str, Any] = Field(default_factory=dict)


class AuthenticatorAttestationResponseJSON(_Model):
    clientDataJSON: str = Field(max_length=4096, pattern=_B64URL)
    attestationObject: str = Field(max_length=16384, pattern=_B64URL)
    transports: list[_Transport] = Field(default_factory=list, max_length=8)
    # liefert ``toJSON()`` zusaetzlich; geprueft wird nur ``attestationObject``
    authenticatorData: str | None = Field(default=None, max_length=8192, pattern=_B64URL)
    publicKey: str | None = Field(default=None, max_length=2048, pattern=_B64URL)
    publicKeyAlgorithm: int | None = None


class RegistrationResponseJSON(_Model):
    """Antwort von ``navigator.credentials.create`` (``PublicKeyCredential.toJSON()``)."""

    id: str = Field(max_length=1400, pattern=_B64URL)
    rawId: str = Field(max_length=1400, pattern=_B64URL)
    type: Literal["public-key"]
    response: AuthenticatorAttestationResponseJSON
    authenticatorAttachment: str | None = Field(default=None, max_length=32)
    clientExtensionResults: dict[str, Any] = Field(default_factory=dict)


class LoginChallenge(_Model):
    """Passwort richtig, der zweite Schritt fehlt (MFA-02): Optionen fuer den Schluessel. Das
    Ticket steht im Cookie, nie in der Antwort."""

    methods: list[SecondFactorMethod]
    public_key: PublicKeyCredentialRequestOptionsJSON
    expires_at: datetime


class SecondFactorAnswer(_Model):
    """Zweiter Schritt der Anmeldung: die Antwort des Schluessels oder ein Code, genau eins."""

    credential: AuthenticationResponseJSON | None = None
    recovery_code: str | None = Field(default=None, min_length=1, max_length=64)

    @model_validator(mode="after")
    def _exactly_one(self) -> SecondFactorAnswer:
        if (self.credential is None) == (self.recovery_code is None):
            msg = "Genau eins: credential oder recovery_code"
            raise ValueError(msg)
        return self


class SecondFactorConfirm(SecondFactorAnswer):
    """Frische Bestaetigung (MFA-05): mit dem Schluessel samt ``challenge_id`` oder einem Code."""

    challenge_id: int | None = None

    @model_validator(mode="after")
    def _challenge_with_key(self) -> SecondFactorConfirm:
        if self.credential is not None and self.challenge_id is None:
            msg = "challenge_id fehlt"
            raise ValueError(msg)
        return self


class AdminConfirmation(_Model):
    """Passwort und zweiter Faktor des angemeldeten Admins fuer genau eine Aenderung (MFA-16). Den
    Schluessel fragt ``POST /me/second-factor/confirm/options``; statt seiner Antwort geht ein
    Wiederherstellungscode. Ohne eigenen Schluessel genuegt das Passwort. Das Zuruecksetzen des
    zweiten Faktors nimmt nur den Schluessel mit der Frage aus ``reset-second-factor/options``."""

    password: str = Field(min_length=1, max_length=PASSWORD_MAX)
    challenge_id: int | None = None
    credential: AuthenticationResponseJSON | None = None
    recovery_code: str | None = Field(default=None, min_length=1, max_length=64)

    @model_validator(mode="after")
    def _one_second_factor(self) -> AdminConfirmation:
        if self.credential is not None and self.recovery_code is not None:
            msg = "Hoechstens eins: credential oder recovery_code"
            raise ValueError(msg)
        if self.credential is not None and self.challenge_id is None:
            msg = "challenge_id fehlt"
            raise ValueError(msg)
        return self


class AccountChange(_Model):
    """Eine Aenderung in der Nutzerverwaltung. ``confirmation`` ist im Schema freiwillig (die API
    aendert sich nur additiv), ohne sie antwortet der Server mit 428."""

    confirmation: AdminConfirmation | None = None


class NewAccount(AccountChange):
    """Neues Konto mit Einmal-Passwort, das der Nutzer bei der ersten Anmeldung ersetzt."""

    username: str = Field(min_length=1, max_length=64)
    role: Literal["admin", "user"] = "user"
    display_name: str | None = Field(default=None, max_length=100)
    email: str | None = Field(default=None, max_length=254)
    one_time_password: str = Field(min_length=1, max_length=PASSWORD_MAX)


class PasswordReset(AccountChange):
    """Neues Einmal-Passwort; alle Sitzungen des Kontos enden."""

    one_time_password: str = Field(min_length=1, max_length=PASSWORD_MAX)


class SecondFactorConfirmation(_Model):
    confirmed_until: datetime


class AuthenticationChallenge(_Model):
    challenge_id: int
    public_key: PublicKeyCredentialRequestOptionsJSON


class RegistrationChallenge(_Model):
    challenge_id: int
    public_key: PublicKeyCredentialCreationOptionsJSON


class KeyOptionsRequest(_Model):
    """Der erste Schluessel braucht das aktuelle Passwort, jeder weitere die frische
    Bestaetigung."""

    password: str | None = Field(default=None, min_length=1, max_length=PASSWORD_MAX)


class KeyRegistration(_Model):
    challenge_id: int
    label: str = Field(min_length=1, max_length=64)
    credential: RegistrationResponseJSON


class KeyLabel(_Model):
    label: str = Field(min_length=1, max_length=64)


class SecondFactorKey(_Model):
    """Ein aktiver Schluessel, ohne Credential-ID und oeffentlichen Schluessel."""

    id: int
    label: str
    created_at: datetime
    last_used_at: datetime | None
    transports: list[str]
    aaguid: str | None = None  # nur zur Anzeige, falls der Schluessel ihn nennt


class SecondFactorEvent(_Model):
    action: str
    key_id: int | None
    via: Literal["self", "admin", "cli"]
    actor_user_id: int | None = None
    actor_name: str | None = None  # beim Kommando der Name aus ``--by``
    at: datetime


class SecondFactorState(_Model):
    """Stand des zweiten Faktors am eigenen Konto (D11.2)."""

    available: bool  # auf diesem Server eingerichtet (RP-ID gesetzt)
    required: bool
    must_enroll: bool
    keys: list[SecondFactorKey]
    recovery_codes_left: int
    confirmed_until: datetime | None  # frische Bestaetigung dieser Sitzung
    events: list[SecondFactorEvent]


class RecoveryCodeSet(_Model):
    """Ein neuer Satz Wiederherstellungscodes aus dem Browser (MFA-04)."""

    codes: list[Annotated[str, Field(max_length=64)]] = Field(min_length=1, max_length=20)
