"""Payloads der Events v1 (Katalog in docs/architecture/events.md)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal, Self

from pydantic import Field, model_validator

from ...bank import BankSyncV1, CurrencyCode, HoldingsStatementV1, SourceId, SyncId
from ...base import Contract, PositiveId
from ...digest import DigestDepotV1, DigestMarketV1
from ...news import NewsKind, NewsMatchedBy, NewsRelevance
from ...portfolio import Amount
from ...profile import ProfileParamsV1
from ...reports import (
    MAX_DIGEST_ATTEMPTS,
    MAX_TIMEZONE,
    DigestStage,
    ReportModule,
    SlotKind,
)
from ...securities import IsinStr, SecurityV1
from .fundamentals import FundamentalsV1
from .ranking import PlacementV1, RankingRowV1

# Wer einen Run ausgeloest hat. "rescore": Neubewertung nach einer Profil-Aktivierung,
# ohne Abruf, ohne batch.run, ohne Mail und ohne Healthcheck-Ping.
RunTrigger = Literal["scheduled", "manual"]
ScoringTrigger = Literal["scheduled", "manual", "rescore"]
# Stufe, an der ein Run gescheitert ist; der Watchdog meldet haengende Runs
Stage = Literal["market-data", "scoring", "notification", "watchdog"]
# reason in screening.run.failed, wenn es nichts zu bewerten gab (kein leeres Ranking)
REASON_NO_DATA = "no_data"
# D9.3a: Depotkonten je Abruf; mehr hat kein Zugang, und das Event bleibt unter 1 MB pro Konto
MAX_FETCHED_ACCOUNTS = 20


class RunOptionsV1(Contract):
    """Optionen eines Runs. Sie reisen mit, damit jede Stufe allein entscheiden kann."""

    force_refresh: bool = False  # Snapshot vom selben Tag nicht wiederverwenden
    dry_run: bool = False  # Mail rendern und speichern, nicht verschicken
    notify: bool = True  # False: kein Mailversand, z. B. fuer Test-Runs und Rescores


class UniverseMemberV1(Contract):
    """Ein Titel, der in der Indexquelle gegenueber der Fallback-CSV neu ist oder fehlt."""

    symbol: str
    name: str
    index: str  # DAX / MDAX


class UniverseInfoV1(Contract):
    """Woher das Universum kam. Der Report zeigt es, ``size`` zaehlt fuer partial/ok."""

    source: str | None  # iShares / Deka / Fallback-CSV
    as_of: date | None  # Stichtag der Indexquelle (Deka: keiner)
    size: int = Field(ge=0)  # Titel im Universum, vor dem Groessenfilter
    added: list[UniverseMemberV1] = Field(default_factory=list)
    removed: list[UniverseMemberV1] = Field(default_factory=list)


class _RunScoped(Contract):
    """Gemeinsame Regel: Ein Rescore hat keinen Run, jeder andere Trigger braucht einen."""

    run_id: PositiveId | None  # batch.run.id, leer bei einem Rescore
    trigger: ScoringTrigger
    options: RunOptionsV1

    @model_validator(mode="after")
    def _run_matches_trigger(self) -> Self:
        if (self.trigger == "rescore") != (self.run_id is None):
            msg = "run_id ist genau bei trigger=rescore leer"
            raise ValueError(msg)
        return self


class ScreeningRunRequestedV1(Contract):
    """web-api -> market-data: einen Run starten."""

    run_id: PositiveId
    trigger: RunTrigger
    options: RunOptionsV1 = RunOptionsV1()


class FetchProgressedV1(Contract):
    """market-data -> web-api: Fortschritt des Abrufs (fluechtig, ausserhalb des Streams)."""

    run_id: PositiveId
    done: int = Field(ge=0)
    total: int = Field(ge=0)
    symbol: str
    ok: bool

    @model_validator(mode="after")
    def _done_within_total(self) -> Self:
        if self.done > self.total:
            msg = f"done ({self.done}) groesser als total ({self.total})"
            raise ValueError(msg)
        return self


class SnapshotCompletedV1(Contract):
    """market-data -> scoring, web-api: alle Fundamentaldaten eines Abrufs."""

    run_id: PositiveId
    trigger: RunTrigger
    options: RunOptionsV1
    fetch_run_id: PositiveId  # market_data.fetch_run.id
    as_of: date  # Tag des Abrufs
    success_share: float = Field(ge=0, le=1)  # Anteil der Titel mit Marktkapitalisierung
    universe: UniverseInfoV1
    fundamentals: list[FundamentalsV1]
    # Symbol -> ISIN aus dem Universum, wo bekannt (additiv seit P4.9, fuer die Titelseite)
    isins: dict[str, str] = Field(default_factory=dict)
    # Symbol -> market_data.instrument.id (additiv seit P5.3): scoring speichert seine Ergebnisse
    # je Titel unter dieser ID, ohne market_data zu lesen
    instrument_ids: dict[str, int] = Field(default_factory=dict)
    # D2.2: Aktien der Abdeckung ausserhalb des Referenzuniversums (``index = "-"``). Nicht im
    # Ranking: scoring rankt nur ``fundamentals`` und ordnet diese spaeter ein (D4).
    # ``isins`` und ``instrument_ids`` decken sie mit ab.
    covered: list[FundamentalsV1] = Field(default_factory=list)


class ProfileRefV1(Contract):
    """Ein Scoring-Profil in einer bestimmten Version (Phase 2b)."""

    profile_id: PositiveId
    version: int = Field(ge=1)
    name: str | None = None  # fuer den Footer der Mail, z. B. "Standard"


class ScoringRunCompletedV1(_RunScoped):
    """scoring -> notification, web-api: das Ranking eines Bewertungslaufs.

    Enthaelt alles, was notification fuer Mail und CSV braucht. Keine bewertbaren Daten
    sind kein leeres Ranking, sondern ``screening.run.failed`` mit ``reason="no_data"``.
    """

    scoring_run_id: PositiveId  # scoring.scoring_run.id
    fetch_run_id: PositiveId  # bewerteter Abruf, auch beim Rescore
    as_of: date  # Tag dieses Abrufs
    universe: UniverseInfoV1
    value_weight: float = Field(ge=0, le=1)
    quality_weight: float = Field(ge=0, le=1)
    profile: ProfileRefV1 | None = None  # bis Phase 2b ohne Profil
    # Parameter, mit denen gerechnet wurde (additiv seit Track G, G3): das UI nennt Schwellen
    # und Faktoren des Laufs. Fehlt bei aelteren Events und beim Replay.
    params: ProfileParamsV1 | None = None
    ranking: list[RankingRowV1] = Field(min_length=1)
    # D4.1 (additiv): die Aktien der Depots, eingeordnet ins Referenzuniversum; notification
    # ignoriert sie, die Mail bleibt gleich
    placements: list[PlacementV1] = Field(default_factory=list)
    # Titel des Universums, deren Abruf gelang (mit Marktkapitalisierung, wie
    # ``fetch_run.ok_count``). Additiv seit der UI-Sichtung 12/2026 (F03): Die Mail zaehlt
    # gescheiterte Abrufe getrennt von Titeln ohne Composite. Fehlt bei aelteren Events.
    fetched_count: int | None = Field(default=None, ge=0)


class ProfileSavedV1(Contract):
    """scoring -> web-api: eine neue Profil-Version wurde gespeichert."""

    profile_id: PositiveId
    version: int = Field(ge=1)


class ProfileActivatedV1(Contract):
    """scoring -> web-api: eine Profil-Version ist jetzt aktiv."""

    profile_id: PositiveId
    version: int = Field(ge=1)


class ReportSentV1(Contract):
    """notification -> web-api: der Report ist verschickt (bei ``dry_run`` nur gespeichert)."""

    run_id: PositiveId
    report_id: PositiveId  # reporting.report.id
    subject: str
    dry_run: bool


class RunFailedV1(_RunScoped):
    """jede Stufe, Watchdog -> notification, web-api: ein Run ist gescheitert.

    ``options`` entscheidet ueber die Fehlermail (nicht bei ``dry_run`` oder ohne
    ``notify``), ``trigger`` ueber den Healthcheck-Ping (nur bei ``scheduled``).
    """

    stage: Stage
    reason: str  # z. B. "timeout" (Watchdog), "no_data" oder die Fehlermeldung der Stufe
    # von scoring gesetzt, sobald der Bewertungslauf gespeichert ist (auch bei no_data)
    scoring_run_id: PositiveId | None = None
    # Details fuer die Fehlermail, etwa der Traceback (additiv seit P1.8)
    detail: str | None = None


class EmailConfirmationRequestedV1(Contract):
    """web-api -> notification (privat, D1.6, NUT-10): Bestaetigungsmail an eine neue Adresse.

    Laeuft ueber ``priv.va.`` (Stream ``VA_PRIVATE``, nur im Speicher, 24 h), weil Adresse und Link
    personenbezogen sind. ``link`` enthaelt das Token; gespeichert ist beim web-api nur sein Hash.
    """

    user_id: PositiveId
    email: str
    # https://<ui>/confirm-email?token=...; notification setzt es in die Mail, deshalb nur dieser
    # Aufbau: kein Pfad, Text oder fremder Link davor (Sicherheitspruefung D1.6)
    link: str = Field(pattern=r"^https?://[^\s/?#@]+/confirm-email\?token=\S+$")
    expires_at: datetime


class PricesRequestedV1(Contract):
    """web-api -> market-data (D2.3): Tageskurse holen. ``slot`` ist der Termin des Schedulers,
    ``trade_date`` der Handelstag, fuer den die Kurse gelten sollen."""

    slot: datetime
    trade_date: date


class DailyCloseV1(Contract):
    """Schlusskurs eines Wertpapiers in Hauptwaehrung (Pence schon durch 100)."""

    isin: str
    symbol: str | None = None  # ohne Yahoo-Symbol etwa Bundesanleihen (D2.5)
    trade_date: date
    close: float
    currency: str
    # D2.5: Anleihen in Prozent vom Nennwert (Bundesbank: ohne Stueckzinsen, inflationsindexierte
    # ohne Inflationsanpassung)
    percent_of_par: bool = False
    # D3.4: Herkunft des Kurses (yahoo, bundesbank), fuer die Anzeige im Depot (DEP-07)
    source: str | None = None


class FxDailyV1(Contract):
    currency: str
    trade_date: date
    rate_to_eur: float = Field(gt=0)  # 1 Einheit der Waehrung in EUR


class PricesCompletedV1(Contract):
    """market-data -> portfolio (ab D3), web-api (D2.3): die Tageskurse der Abdeckung.

    Ohne Nutzer und Mengen (WP-09). ``missing``: ISINs der Abdeckung ohne Kurs (kein Listing, keine
    Waehrung oder Abruf gescheitert).
    """

    price_run_id: PositiveId
    trade_date: date
    closes: list[DailyCloseV1] = Field(default_factory=list)
    fx: list[FxDailyV1] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)
    # D2.5: alle Abrufe dieses Termins (Yahoo, Bundesbank); price_run_id ist der erste
    price_run_ids: list[PositiveId] = Field(default_factory=list)


# D9.3b (additiv): ``bank_link``, das Depot wurde mit einem Depotkonto verknuepft oder geloest
DepotChange = Literal["created", "renamed", "archived", "restored", "holdings", "bank_link"]


class DepotChangedV1(Contract):
    """portfolio -> web-api (D3.1): ein Depot hat sich geaendert, ohne Inhalte.

    Keine Namen, Mengen oder Betraege (Stream ``VA_EVENTS``, 30 Tage); das web-api meldet die
    Aenderung an die Tabs des Besitzers, die den Stand per Request/Reply nachladen.
    ``version``: der Depotstand danach (0 vor der ersten Speicherung).
    """

    depot_id: PositiveId
    owner_user_id: PositiveId
    change: DepotChange
    version: int = Field(ge=0)


class CoverageChangedV1(Contract):
    """portfolio -> market-data (D3.3, WP-09): die Abdeckung aus den Depots.

    Immer die ganze Menge: alle ISINs in den neuesten Depotstaenden aktiver Depots und
    Beobachtungslisten, aller Nutzer zusammen, sortiert. Keine Nutzer, Depots oder Mengen;
    market-data erfaehrt nicht, wer was haelt. Listings und Symbole bestimmt market-data.
    """

    isins: list[IsinStr] = Field(default_factory=list)


# D4.6: so viele neue Aktien holt market-data je Meldung sofort, der Rest wartet auf den Wochenlauf
MAX_FETCHED = 10


class CoverageFetchedV1(Contract):
    """market-data -> scoring (D4.6, WP-13): Kennzahlen neu abgedeckter Aktien, sofort geholt.

    Nur Aktien ausserhalb des Referenzuniversums, die eine neue Fassung der Abdeckung neu
    aufgenommen hat; gespeichert in ``market_data.coverage_fetch``. ``isins``: Symbol -> ISIN.
    Keine Nutzer, Depots oder Mengen.
    """

    as_of: date  # Tag des Abrufs
    fundamentals: list[FundamentalsV1] = Field(default_factory=list, max_length=MAX_FETCHED)
    isins: dict[str, IsinStr] = Field(default_factory=dict)


class AnalysisCompletedV1(Contract):
    """portfolio -> web-api (D5.2): ein neuer Lauf der Analyse mit Hinweisen.

    Nur IDs und Zahlen: keine Schluessel, ISINs oder Betraege, das Event liegt im Stream. Das
    web-api meldet es an die Tabs des Besitzers (Topic ``user:<id>``), die per REST nachladen.
    """

    depot_id: PositiveId
    owner_user_id: PositiveId
    analysis_run_id: PositiveId
    critical: int = Field(default=0, ge=0)
    warning: int = Field(default=0, ge=0)
    info: int = Field(default=0, ge=0)
    new: int = Field(default=0, ge=0)  # davon neu gegen den vorherigen Lauf


class AlertRaisedV1(Contract):
    """portfolio -> web-api (D7.7, BER-10): ein Lauf der Analyse mit einem Anlass fuer eine
    Sofortmeldung.

    ``critical``: kritische Hinweise, die neu sind oder es geworden sind; ``adhoc``: neue Ad-hoc-
    Hinweise (HIN-N01). Nur IDs und Zahlen wie ``portfolio.analysis.completed``. Das web-api legt
    je Abo mit Sofortmeldung hoechstens einen Slot am Tag an.
    """

    depot_id: PositiveId
    owner_user_id: PositiveId
    analysis_run_id: PositiveId
    critical: int = Field(default=0, ge=0)
    adhoc: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _needs_a_reason(self) -> Self:
        if self.critical + self.adhoc == 0:
            raise ValueError("eine Sofortmeldung braucht einen kritischen oder Ad-hoc-Hinweis")
        return self


class PlacementsUpdatedV1(Contract):
    """scoring -> portfolio (D4.6): Aktien, sofort eingeordnet gegen den letzten Bewertungslauf.

    ``scoring_run_id``: der Bewertungslauf, dessen Referenzuniversum und Profil galten; ``as_of``:
    Tag des Abrufs der Kennzahlen. Der naechste Wochenlauf ersetzt die Einordnung.
    """

    scoring_run_id: PositiveId
    as_of: date
    placements: list[PlacementV1] = Field(default_factory=list)


class NewsRequestedV1(Contract):
    """web-api -> market-data (D6.3): News der Abdeckung holen. ``slot`` ist der Termin des
    Schedulers (``WEB_API_NEWS_SCHEDULE``)."""

    slot: datetime


class NewsLinkV1(Contract):
    """Zuordnung einer Meldung zu einem Wertpapier (NEWS-05, 13)."""

    isin: IsinStr
    matched_by: NewsMatchedBy
    relevance: NewsRelevance
    confidence: float = Field(ge=0, le=1)


class NewsItemV1(Contract):
    """Eine Meldung ohne Volltext (NEWS-01): Schlagzeile, Quelle, Zeitpunkt, Link, Art, Sprache,
    hoechstens 300 Zeichen Auszug. ``links``: die in diesem Abruf neuen Zuordnungen."""

    news_id: PositiveId
    title: str = Field(max_length=500)
    url: str = Field(max_length=2000)
    source: str
    published_at: datetime
    kind: NewsKind
    language: str
    snippet: str | None = Field(default=None, max_length=300)
    links: list[NewsLinkV1] = Field(default_factory=list)


class NewsCollectedV1(Contract):
    """market-data -> portfolio (D6.4): neue Meldungen und Zuordnungen eines Abrufs, hoechstens 100
    je Event (die Grenze von NATS liegt bei 1 MB). Nur ueber Wertpapiere, nichts ueber Nutzer;
    ``status`` je Quelle."""

    slot: datetime
    items: list[NewsItemV1] = Field(default_factory=list)
    status: dict[str, Literal["success", "partial", "failed"]] = Field(default_factory=dict)


class NewsMatchedV1(Contract):
    """portfolio -> web-api (D6.4): neue Meldungen zu den Positionen eines Depots.

    Nur IDs und Zahlen, wie ``AnalysisCompletedV1``: keine Schlagzeilen oder ISINs, das Event
    liegt im Stream. ``count``: neue Meldungen, ``adhoc``: davon Ad-hoc-Mitteilungen als Hauptthema.
    Das web-api meldet es an die Tabs des Besitzers (Topic ``user:<id>``).
    """

    depot_id: PositiveId
    owner_user_id: PositiveId
    count: int = Field(ge=1)
    adhoc: int = Field(default=0, ge=0)


class DigestRunRequestedV1(Contract):
    """web-api -> portfolio (privat, D7.3, BER-04, 05, 06): ein Depotbericht ist faellig.

    Laeuft ueber ``priv.va.`` (Stream ``VA_PRIVATE``, nur im Speicher, 24 h): Empfaenger und
    Depots sind personenbezogen. ``slot_id`` und ``attempt`` kehren in ``digest.run.failed`` und
    ``notification.digest.sent`` zurueck; ein Slot ergibt hoechstens einen Bericht.

    - ``depot_ids``: die Depots des Abos, leer heisst alle eigenen zusammen; portfolio nimmt nur
      eigene des Nutzers (D7.4).
    - ``period_from``/``period_to``: ab dem letzten verschickten Bericht bis zum Termin, hoechstens
      92 Tage (``va_web_api.reports.schedule.report_period``).
    - ``recipient``: die Mail-Adresse des Kontos beim Anfordern (BER-06); ``timezone`` die des Abos,
      fuer Daten und Uhrzeiten im Bericht.
    """

    subscription_id: PositiveId
    slot_id: PositiveId
    kind: SlotKind
    attempt: int = Field(ge=1, le=MAX_DIGEST_ATTEMPTS)
    user_id: PositiveId
    depot_ids: list[PositiveId] = Field(max_length=50)
    period_from: datetime
    period_to: datetime
    modules: list[ReportModule] = Field(min_length=1)
    recipient: str = Field(min_length=3, max_length=254)
    timezone: str = Field(max_length=MAX_TIMEZONE)

    @model_validator(mode="after")
    def _period(self) -> Self:
        if self.period_from > self.period_to:
            msg = "period_from liegt nach period_to"
            raise ValueError(msg)
        return self


class DigestPreparedV1(DigestRunRequestedV1):
    """portfolio -> notification (privat, D7.4): die Bausteine eines Depotberichts.

    Alle Felder der Anfrage (Slot, Versuch, Empfaenger, Zeitraum, Bausteine), dazu je Depot die
    gewaehlten Teile und einmal der Markt. Laeuft ueber ``priv.va.`` (Stream ``VA_PRIVATE``):
    Werte, Positionen und Empfaenger sind persoenlich. ``depot_ids`` bleibt wie angefragt (leer:
    alle eigenen), ``depots`` sind die, die portfolio dem Nutzer zuordnen konnte.
    """

    prepared_at: datetime
    depots: list[DigestDepotV1] = Field(min_length=1, max_length=50)
    market: DigestMarketV1 | None = None


class DigestSentV1(Contract):
    """notification -> web-api (D7.5): ein Depotbericht ist verschickt.

    Nur IDs (Stream ``VA_EVENTS``, 30 Tage): kein Betreff, keine Adresse, keine Inhalte. Das
    web-api vermerkt den Slot als verschickt; der naechste Bericht beginnt am Ende seines
    Zeitraums (BER-04).
    """

    digest_id: PositiveId
    subscription_id: PositiveId
    slot_id: PositiveId
    attempt: int = Field(ge=1, le=MAX_DIGEST_ATTEMPTS)
    owner_user_id: PositiveId


class DigestRunFailedV1(Contract):
    """Jede Stufe -> web-api (D7.3): ein Versuch eines Slots ist gescheitert.

    Liegt im Stream ``VA_EVENTS`` (30 Tage, im Backup): keine Adresse, keine Inhalte, nur IDs und
    ein kurzer Grund (Art des Fehlers, etwa ``no_market_data`` oder der Name der Ausnahme). Das
    web-api versucht es hoechstens ``MAX_DIGEST_ATTEMPTS``-mal.
    """

    subscription_id: PositiveId
    slot_id: PositiveId
    attempt: int = Field(ge=1, le=MAX_DIGEST_ATTEMPTS)
    stage: DigestStage
    reason: str = Field(min_length=1, max_length=200)


class SecuritiesUpdatedV1(Contract):
    """market-data -> portfolio (ab D3): Stammdaten und ETF-Daten der Abdeckung (D2.4).

    Aus dem Wochenlauf, vor ``snapshot.completed``, hoechstens 50 Wertpapiere je Event (die Grenze
    von NATS liegt bei 1 MB). Ohne Nutzer und Mengen (WP-09). ``missing``: ISINs der Abdeckung
    ohne Stammdaten, nur im ersten Event eines Laufs.
    """

    as_of: date
    securities: list[SecurityV1] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)


class BankSyncProgressedV1(Contract):
    """depot-gateway -> web-api (D9.3a, fluechtig): neuer Stand eines Abrufs (BANK-07).

    Ueber ``live.va.`` (Core-NATS, nie gespeichert); das web-api gibt ihn nur an die Tabs des
    Besitzers weiter (Topic ``user:<id>``). Ohne Geheimnisse und ohne das Bild einer Freigabe
    (``challenge.has_image``, das Bild liefert ``bank.sync.status``). Geht eine Meldung
    verloren, fragt das UI per REST nach.
    """

    user_id: PositiveId
    sync: BankSyncV1


class FetchedAccountV1(Contract):
    """Ein Depotkonto eines Abrufs (D9.3a): seine ID in depot-gateway und sein Bestand."""

    account_id: PositiveId
    statement: HoldingsStatementV1


class FetchedBalanceV1(Contract):
    """D9.3c: der gebuchte Saldo eines Verrechnungskontos (``bank.account`` der Art ``cash``),
    Soll negativ, in der Waehrung, die die Bank nennt."""

    account_id: PositiveId
    currency: CurrencyCode
    amount: Amount


class HoldingsFetchedV1(Contract):
    """depot-gateway -> portfolio (D9.3a, privat): die Bestaende eines Abrufs bei der Bank.

    Ueber ``priv.va.`` (Stream ``VA_PRIVATE``, nur im Speicher, 24 h): Mengen und Werte sind
    persoenlich. Ohne Outbox, sonst laegen sie dauerhaft im Schema ``bank``. Die Depotnummern
    nur maskiert, ``account_id`` verweist auf ``bank.account``. Je verknuepftem Depot macht
    portfolio daraus einen Depotstand mit Herkunft ``bank`` (D9.3b). ``balances`` (D9.3c): die
    Salden der Verrechnungskonten, die der Start des Abrufs nannte; mit Schalter ersetzt einer
    die Kasse des Depots.
    """

    sync_id: SyncId
    user_id: PositiveId
    connection_id: PositiveId
    source: SourceId
    fetched_at: datetime
    accounts: list[FetchedAccountV1] = Field(min_length=1, max_length=MAX_FETCHED_ACCOUNTS)
    balances: list[FetchedBalanceV1] = Field(default_factory=list, max_length=MAX_FETCHED_ACCOUNTS)
