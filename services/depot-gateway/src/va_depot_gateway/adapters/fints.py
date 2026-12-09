"""FinTS-Adapter (D9.2, BANK-01, 04, 05, 10, 14; depot/bankanbindung.md, DKB).

Bestände einer Bank über FinTS 3.0 PIN/TAN. Das Protokoll spricht python-fints 5 (LGPL-3.0);
nur dieses Modul importiert es (import-linter).

- **Nur lesen (BANK-01):** Jede Nachricht geht durch ``GuardedConnection``. Hinaus dürfen nur
  der Umschlag (``ENVELOPE``) und die Geschäftsvorfälle aus ``ALLOWED_SEGMENTS``, auch im
  verschlüsselten Teil. Alles andere wirft ``ForbiddenSegment``, bevor etwas das Netz erreicht:
  eine Überweisung, die python-fints sonst senden könnte, ebenso wie Abfragen außerhalb der Liste
  (TAN-Medien). HKSAL (Saldo) fragt der Adapter seit D9.3c nur für die Girokonten, die
  ``SyncRequest.balance_for`` will (siehe unten).
- **Ablauf:** TAN-Verfahren holen (Vorgespräch, beim ersten Mal mit System-ID), ein Verfahren
  wählen (entkoppelt in der App zuerst, sonst chipTAN, nie optisch oder mit TAN-Medium), Dialog
  eröffnen. Verlangt die Bank eine Freigabe, liefert ``start`` eine ``Challenge`` (jede neue mit
  neuer ``number``); ``resume`` fragt bei der App nach (``3956``: noch offen, dieselbe
  Challenge) oder schickt die TAN. Dann je Depot aus den Kontodaten der Bank (UPD: Kontoart 30
  bis 39 oder 60 bis 69 mit HKWPD) die Depotaufstellung (HKWPD, mit Aufsetzpunkt), gelesen mit
  dem eigenen Parser für MT535 (``domain.mt535``: python-fints verliert den Einstand); 3010 ohne
  Aufstellung ist ein leeres Depot. Zuletzt Dialogende und der neue Zustand.
- **PIN und TAN (BANK-04):** nur im Client von python-fints, solange der Abruf läuft. Nach dem
  Ende, einem Fehler oder dem Abbruch ist der Client verworfen. Im Log steht nie eine Nachricht
  der Bank: Der Logger ``fints`` steht auf CRITICAL (python-fints schreibt dort Rückmeldungen der
  Bank, die Kontonummern nennen können, und mit DEBUG ganze Nachrichten). Eigene Zeilen nennen
  nur den Typ einer Ausnahme und die Rückmeldecodes der Bank.
- **Kein Retry (BANK-14):** Jeder Fehler beendet den Abruf (``SyncFailed``). Lehnt die Bank im
  Vorgespräch Anmeldung oder Signatur ab, auch mit einem Code, den python-fints nicht kennt, geht
  die PIN kein zweites Mal hinaus.
- **Zustand:** ``deconstruct()`` ohne private Teile (keine Konten, keine Namen), verschlüsselt
  mit ``StateCipher``. Ein unlesbarer Zustand zählt als keiner.
- **Seit D9.3a:** Erlaubt das Verfahren automatische Statusabfragen, trägt die Freigabe in der App
  den Takt der Bank (``Challenge.poll``: zuerst ``wait_before_first_poll``, dann
  ``wait_before_next_poll``, begrenzt auf ``POLL_LIMITS``); sonst bestätigt der Nutzer. Mehr als
  ``decoupled_max_poll_number`` Statusabfragen je Freigabe gehen nie hinaus: Die letzte bleibt
  dem Nutzer (danach ohne Takt), eine weitere beendet den Abruf (``sca_timeout``). Das Ergebnis
  nennt je Bestand die Depotnummer
  (``HoldingsResult.account_numbers``), aus der depot-gateway den Schlüssel des Kontos bildet.
- **Seit D9.3c:** Das Ergebnis nennt die Girokonten aus den Kontodaten (Kontoart 1 bis 9,
  ``HoldingsResult.cash_numbers``). Nach den Depotaufstellungen fragt der Adapter im selben
  Dialog den gebuchten Saldo (HKSAL 5 bis 7, die höchste der Bank) nur für die Konten, für die
  ``balance_for`` ja sagt und die HKSAL erlauben; ohne ``balance_for`` keinen. Im Soll ist er
  negativ, die Währung nennt die Bank. Lehnt die Bank nur den Saldo ab, fehlt er, der Abruf geht
  weiter (keine Wiederholung); lehnt sie dabei Anmeldung oder Freigabe ab, endet der Abruf.
  HKSAL 7 nennt das Konto mit IBAN und Kontonummer (ohne BIC: die Kontodaten haben keine); ob die
  DKB das annimmt, zeigt erst der Abruf bei der echten Bank (D9.5).
- **Grenzen:** Jede Anfrage an die Bank hat ein Zeitlimit (``HTTP_TIMEOUT``) und folgt keiner
  Umleitung. Ein Verfahren mit TAN-Medium wählt der Adapter nicht (HKTAB steht nicht auf der
  Liste).
- **Seit D9.5a:** ``probe`` für das Spike-Werkzeug (``python -m va_depot_gateway.spike``): derselbe
  Dialog über dieselbe ``GuardedConnection``, synchron im Terminal des Users. Statt eines
  Bestands sammelt er, was der Spike zeigen soll (``ProbeResult``): Freigabeverfahren,
  Bankparameter, Kontodaten, Konten laut HKSPA, die rohe Depotaufstellung je Depot, auf Wunsch ob
  der Saldo kommt (nie der Betrag), und die Rückmeldungen der Bank mit Text
  (``GuardedConnection(keep_texts=True)``, nur hier). Anonymisiert wird im Werkzeug, bevor etwas
  geschrieben wird. Lehnt die Bank Anmeldung oder Freigabe ab, endet der Spike; ein Fehler bei
  Konten, Depot oder Saldo kostet nur diesen Schritt (kein Retry).
"""

from __future__ import annotations

import base64
import contextlib
import logging
import re
import threading
import time
import warnings
from collections import OrderedDict
from collections.abc import Callable, Generator, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Final
from zoneinfo import ZoneInfo

import requests
from fints.client import FinTS3PinTanClient, FinTSOperations, NeedTANResponse
from fints.connection import FinTSHTTPSConnection
from fints.exceptions import (
    FinTSClientPINError,
    FinTSClientTemporaryAuthError,
    FinTSConnectionError,
    FinTSError,
    FinTSUnsupportedOperation,
)
from fints.formals import KTI1, Account2, Account3, BankIdentifier, DescriptionRequired
from fints.message import FinTSInstituteMessage, FinTSMessage
from fints.segments.auth import HIPINS1
from fints.segments.depot import HKWPD5, HKWPD6
from fints.segments.dialog import HIRMG2, HIRMS2
from fints.segments.saldo import HKSAL5, HKSAL6, HKSAL7
from fints.types import SegmentSequence

from va_contracts.bank import HoldingsStatementV1, SourceCapability, SourceInfoV1
from va_contracts.portfolio import MAX_TEXT
from va_depot_gateway.adapters.state import StateCipher, StateUnreadable
from va_depot_gateway.application.ports import (
    CashBalance,
    Challenge,
    ChallengeAnswer,
    FailReason,
    HoldingsResult,
    SyncFailed,
    SyncHandle,
    SyncRequest,
    SyncStep,
)
from va_depot_gateway.domain.accounts import mask_account
from va_depot_gateway.domain.mt535 import Mt535Rejected, parse_mt535

if TYPE_CHECKING:
    from va_depot_gateway.domain.secrets import Secret

__all__ = [
    "ALLOWED_SEGMENTS",
    "DKB",
    "ENVELOPE",
    "FintsBank",
    "FintsDepotSource",
    "ForbiddenSegment",
    "GuardedConnection",
    "ProbeAccount",
    "ProbeAnswer",
    "ProbeBalance",
    "ProbeHoldings",
    "ProbeMechanism",
    "ProbeResult",
    "ProbeSepaAccount",
    "ProbeStep",
    "fints_client",
    "probe",
]

_log = logging.getLogger(__name__)

# Geschäftsvorfälle, die hinaus dürfen (BANK-01): Anmeldung, System-ID, TAN, Ende, Konten,
# Depotaufstellung, Saldo. Ein Test hält die Liste fest.
ALLOWED_SEGMENTS: Final = frozenset(
    {"HKIDN", "HKVVB", "HKSYN", "HKTAN", "HKEND", "HKSPA", "HKWPD", "HKSAL"}
)
# Umschlag jeder Nachricht: Kopf, Ende, Verschlüsselung und Signatur
ENVELOPE: Final = frozenset({"HNHBK", "HNHBS", "HNVSK", "HNVSD", "HNSHK", "HNSHA"})

HTTP_TIMEOUT: Final = (10.0, 120.0)  # Verbindung, Antwort (Depotaufstellungen dauern)
BANK_TIME: Final = ZoneInfo("Europe/Berlin")  # Fristen der Bank sind Ortszeit
# Kontoart laut FinTS: 30 bis 39 Wertpapierdepot, 60 bis 69 Fondsdepot (50 bis 59 sind
# Kreditkarten)
DEPOT_TYPES: Final = frozenset((*range(30, 40), *range(60, 70)))
CASH_TYPES: Final = frozenset(range(1, 10))  # Kontokorrent und Girokonto (D9.3c)
EMPTY_DEPOT: Final = "3010"  # „Es liegen keine Einträge vor“
# Was im Vorgespräch die Anmeldung trifft: Ablehnungen dieser Segmente beenden den Abruf
LOGIN_SEGMENTS: Final = frozenset({"HKIDN", "HNSHK", "HNSHA"})
MAX_EARLY_CANCELS: Final = 256  # gemerkte Abbrüche, die vor dem Start kamen
# Rückmeldecodes der Bank, die Anmeldung oder Freigabe ablehnen (PIN, TAN, Sperre)
AUTH_CODES: Final = frozenset({"3938", "9340", "9910", "9930", "9931", "9941", "9942"})
CAPABILITIES: Final[tuple[SourceCapability, ...]] = ("holdings", "cost_basis")
# Takt der Nachfragen bei der Freigabe in der App (D9.3a): laut Bank, ohne Angabe DEFAULT_POLL
DEFAULT_POLL: Final = 3
POLL_LIMITS: Final = (1, 60)  # Sekunden

TEXTS: Final = {
    "auth": "Die Bank hat die Anmeldung abgelehnt. Bitte Anmeldename und PIN prüfen.",
    "tan": "Die Bank hat die Freigabe abgelehnt. Bitte den Abruf neu starten.",
    "locked": "Der Zugang ist bei der Bank gesperrt. Bitte bei der Bank entsperren.",
    "missing": "Für den Abruf sind Anmeldename und PIN nötig.",
    "bank_error": "Die Bank hat einen Fehler gemeldet. Bitte später erneut versuchen.",
    "no_connection": "Die Bank ist nicht erreichbar. Bitte später erneut versuchen.",
    "no_method": "Die Bank bietet kein unterstütztes Freigabeverfahren an.",
    "no_depot": "Die Bank meldet für diesen Zugang kein Depot.",
    "unsupported": "Die Bank unterstützt den Abruf der Depotaufstellung nicht.",
    "forbidden": "Diese Anfrage an die Bank ist nicht erlaubt.",
    "unknown": "Diesen Abruf gibt es nicht mehr. Bitte neu starten.",
    "cancelled": "Der Abruf wurde abgebrochen.",
    "decoupled": "Bitte den Abruf in der App der Bank freigeben.",
    "tan_needed": "Bitte die TAN eingeben.",
    "polls": "Die Bank nimmt zu dieser Freigabe keine Nachfrage mehr an. Bitte neu starten.",
}

_TAGS = re.compile(r"<[^>]*>")
_BREAKS = re.compile(r"<\s*(?:br|/p)\s*/?\s*>", re.IGNORECASE)
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


@dataclass(frozen=True, slots=True)
class FintsBank:
    """Eine Bank mit FinTS: Adapter-ID, Name im UI, Bankleitzahl und Adresse (nur HTTPS)."""

    source_id: str
    name: str
    blz: str
    url: str

    def __post_init__(self) -> None:
        if not self.url.startswith("https://"):
            msg = "FinTS nur über HTTPS"
            raise ValueError(msg)


DKB: Final = FintsBank(
    source_id="dkb-fints", name="DKB", blz="12030000", url="https://fints.dkb.de/fints"
)


class ForbiddenSegment(Exception):
    """Eine Nachricht enthielt einen Geschäftsvorfall außerhalb der Erlaubnisliste. Bewusst kein
    ``FinTSError``: python-fints soll sie nicht abfangen oder umdeuten."""

    def __init__(self, kinds: list[str]) -> None:
        self.kinds = kinds
        super().__init__(f"Nicht erlaubt: {', '.join(kinds)}")


class _BankRejected(Exception):
    """Die Bank hat mit einem Fehlercode (9xxx) geantwortet."""

    def __init__(self, codes: list[str]) -> None:
        self.codes = codes
        super().__init__(", ".join(codes))


def _all_segments(message: Any) -> list[Any]:
    """Alle Segmente, auch im verschlüsselten Teil (HNVSD enthält eine Segmentfolge)."""
    return list(message.find_segments(callback=lambda _segment: True, recurse=True))


def forbidden_kinds(message: Any) -> list[str]:
    """Die Geschäftsvorfälle einer Nachricht, die nicht hinaus dürfen."""
    allowed = ALLOWED_SEGMENTS | ENVELOPE
    return sorted({s.header.type for s in _all_segments(message)} - allowed)


def _quiet_fints() -> None:
    """python-fints schreibt Rückmeldungen der Bank ins Log, mit DEBUG ganze Nachrichten samt
    PIN, und meldet Unlesbares per ``warnings`` mit Teilen der Antwort: beides bleibt still."""
    logging.getLogger("fints").setLevel(logging.CRITICAL)
    warnings.filterwarnings("ignore", module=r"fints(\.|$)")


@dataclass(frozen=True, slots=True, repr=False)
class ProbeAnswer:
    """D9.5a: eine Rückmeldung der Bank, roh (das Werkzeug anonymisiert den Text)."""

    code: str
    segment: str | None  # das Segment, auf das sie antwortet; ``None``: die ganze Nachricht
    text: str
    parameters: tuple[str, ...]


class GuardedConnection(FinTSHTTPSConnection):
    """Die HTTP-Schicht zur Bank mit Erlaubnisliste und Zeitlimit. Ersetzt ``send`` von
    python-fints ganz: Das schreibt jede Nachricht mit DEBUG ins Log und wartet ohne Zeitlimit.
    Merkt sich die Rückmeldecodes der Bank mit dem Segment, auf das sie antworten
    (``take_codes``, ``None`` für die ganze Nachricht), ohne ihre Texte; ``since_mark`` alle seit
    ``mark``. Nur mit ``keep_texts`` (Spike, D9.5a) auch Text und Parameter (``take_answers``)."""

    def __init__(self, url: str, session: requests.Session, *, keep_texts: bool = False) -> None:
        super().__init__(url)
        self.session = session
        self._codes: list[tuple[str, str | None]] = []
        self._since_mark: list[str] = []
        self._keep_texts = keep_texts
        self._answers: list[ProbeAnswer] = []

    def send(self, msg: FinTSMessage) -> FinTSInstituteMessage:
        kinds = forbidden_kinds(msg)
        if kinds:
            raise ForbiddenSegment(kinds)
        numbers = {s.header.number: s.header.type for s in _all_segments(msg)}
        try:
            reply = self.session.post(
                self.url,
                data=base64.b64encode(msg.render_bytes()),
                headers={"Content-Type": "text/plain"},
                timeout=HTTP_TIMEOUT,
                # eine Umleitung nähme die PIN im Körper mit, womöglich ohne HTTPS: Fehler statt
                allow_redirects=False,
            )
        except requests.RequestException, OSError:
            # ohne den Text: er nennt die Adresse und manchmal Teile der Anfrage
            raise FinTSConnectionError("Bank nicht erreichbar") from None
        if not 200 <= reply.status_code <= 299:
            msg_text = f"HTTP {reply.status_code}"
            raise FinTSConnectionError(msg_text)
        try:
            response = FinTSInstituteMessage(
                segments=base64.b64decode(reply.content.decode("iso-8859-1"))
            )
        except Exception:  # Antwort ohne FinTS darin, der Text bleibt draußen
            raise FinTSConnectionError("Antwort der Bank nicht lesbar") from None
        for segment in response.find_segments((HIRMG2, HIRMS2)):
            kind = numbers.get(segment.header.reference) if isinstance(segment, HIRMS2) else None
            codes = [str(answer.code) for answer in segment.responses]
            self._codes += [(code, kind) for code in codes]
            self._since_mark += codes
            if self._keep_texts:
                self._answers += [
                    ProbeAnswer(
                        code=str(answer.code),
                        segment=kind,
                        text=str(answer.text or ""),
                        parameters=tuple(str(p) for p in (answer.parameters or ()) if p),
                    )
                    for answer in segment.responses
                ]
        return response

    def take_codes(self) -> list[tuple[str, str | None]]:
        codes, self._codes = self._codes, []
        return codes

    def mark(self) -> None:
        self._since_mark = []

    def since_mark(self) -> list[str]:
        return list(self._since_mark)

    def take_answers(self) -> list[ProbeAnswer]:
        answers, self._answers = self._answers, []
        return answers


class _Client(FinTS3PinTanClient):
    """python-fints mit einer Methode für die rohe Antwort auf HKSAL: Verlangt die Bank eine
    Freigabe, setzt ``send_tan`` über den *Namen* einer Methode des Clients fort, eine Funktion
    ginge dort verloren."""

    def _hisal_segments(self, command_seg: Any, response: Any) -> list[Any]:
        return list(response.response_segments(command_seg, "HISAL"))


def fints_client(
    bank: FintsBank,
    *,
    login: str,
    pin: str,
    product_id: str,
    state: bytes | None,
    session: requests.Session,
) -> FinTS3PinTanClient:
    """Ein Client von python-fints, der nur über ``GuardedConnection`` spricht."""
    client = _Client(
        bank.blz,
        login,
        pin,
        bank.url,
        product_id=product_id,
        from_data=state,
    )
    client.connection = GuardedConnection(bank.url, session)
    return client


def _clean(text: str | None) -> str:
    """Text der Bank für das UI: ohne HTML, ohne Steuerzeichen, gekürzt."""
    if not text:
        return ""
    plain = _TAGS.sub("", _BREAKS.sub("\n", text))
    plain = _CONTROL.sub("", plain).strip()
    return plain if len(plain) <= MAX_TEXT else plain[: MAX_TEXT - 1] + "…"


def _deadline(tan_request: Any) -> datetime | None:
    valid = getattr(tan_request, "challenge_valid_until", None)
    if valid is None or valid.date is None or valid.time is None:
        return None
    return datetime.combine(valid.date, valid.time, tzinfo=BANK_TIME)


def _challenge(response: NeedTANResponse, number: int, poll: timedelta | None = None) -> Challenge:
    deadline = _deadline(response.tan_request)
    if response.decoupled:
        text = _clean(response.challenge) or TEXTS["decoupled"]
        return Challenge(kind="decoupled", text=text, deadline=deadline, number=number, poll=poll)
    image = None
    matrix = response.challenge_matrix
    if matrix and matrix[0] == "image/png" and matrix[1]:
        image = bytes(matrix[1])
    text = _clean(response.challenge) or TEXTS["tan_needed"]
    return Challenge(kind="tan", text=text, image=image, deadline=deadline, number=number)


@dataclass(frozen=True, slots=True)
class Pace:
    """D9.3a: Statusabfragen bei der Freigabe in der App laut Verfahren der Bank. ``first`` und
    ``every`` (erste und folgende Nachfrage) nur, wenn sie automatische erlaubt, sonst
    bestätigt der Nutzer jede; ``limit``: höchstens so viele je Freigabe, ohne Angabe bis zur
    Frist."""

    first: timedelta | None
    every: timedelta | None
    limit: int | None


def pace(parameters: Any) -> Pace:
    limit = getattr(parameters, "decoupled_max_poll_number", None)
    limit = limit if isinstance(limit, int) and limit >= 0 else None
    if getattr(parameters, "automated_polling_allowed", None) is not True:
        return Pace(None, None, limit)
    first = getattr(parameters, "wait_before_first_poll", None)
    every = getattr(parameters, "wait_before_next_poll", None)
    return Pace(_seconds(first), _seconds(every), limit)


def _seconds(value: Any) -> timedelta:
    """Ohne Angabe ``DEFAULT_POLL``, begrenzt auf ``POLL_LIMITS``."""
    low, high = POLL_LIMITS
    return timedelta(seconds=min(max(int(value or DEFAULT_POLL), low), high))


def _usable(parameters: Any) -> bool:
    """Nicht optisch (den Flackercode kann das UI nicht zeigen) und ohne TAN-Medium (dessen
    Abfrage HKTAB ist gesperrt; python-fints schickte sonst einen leeren Namen)."""
    names = ("tech_id", "zka_id", "zka_version")
    marker = " ".join(str(getattr(parameters, name, None) or "") for name in names).upper()
    if "OPT" in marker:
        return False
    media = getattr(parameters, "supported_media_number", None)
    required = getattr(parameters, "description_required", None)
    must = DescriptionRequired.MUST  # pyright: ignore[reportAttributeAccessIssue] - Enum von python-fints
    return not (media is not None and media > 1 and required == must)


def _choose_mechanism(mechanisms: Mapping[str, Any]) -> str | None:
    """Entkoppelt (Freigabe in der App) vor allem anderen, sonst ein Verfahren mit TAN; nie das
    Ein-Schritt-Verfahren 999, nie eines, dessen Freigabe der Abruf nicht zeigen kann."""
    usable = {key: value for key, value in mechanisms.items() if key != "999" and _usable(value)}
    for key, parameters in usable.items():
        if getattr(parameters, "decoupled_max_poll_number", None) is not None:
            return key
    for key, parameters in usable.items():
        if getattr(parameters, "tan_process", None) == "2":
            return key
    return None


@dataclass(frozen=True, slots=True)
class _Depot:
    """Ein Depot laut Kontodaten der Bank (UPD): Nummer, Unterkonto, Institut."""

    number: str
    subaccount: str | None
    bank: BankIdentifier


@dataclass(frozen=True, slots=True)
class _Cash:
    """D9.3c: ein Girokonto laut Kontodaten der Bank; ``balance``: HKSAL erlaubt."""

    number: str
    subaccount: str | None
    bank: BankIdentifier
    iban: str | None
    balance: bool


@dataclass
class _Session:
    """Ein Abruf, wie der Adapter ihn hält. ``lock`` schützt den Client: Er wird nie von zwei
    Threads zugleich benutzt. ``cancelled`` setzt ``cancel`` auch während eines Schritts."""

    client: FinTS3PinTanClient | None = field(repr=False)
    connection: GuardedConnection = field(repr=False)
    flow: Generator[NeedTANResponse, Any, tuple[HoldingsStatementV1, ...]] | None = field(
        default=None, repr=False
    )
    pending: NeedTANResponse | None = field(default=None, repr=False)
    challenge: Challenge | None = field(default=None, repr=False)
    numbers: list[str] = field(default_factory=list, repr=False)  # Depotnummern (D9.3a)
    cash_numbers: list[str] = field(default_factory=list, repr=False)  # Girokonten (D9.3c)
    balances: list[CashBalance] = field(default_factory=list, repr=False)
    asking_balance: bool = False  # eine Freigabe gilt dem Saldo: Fehler prüft der Ablauf
    entered: bool = False
    cancelled: bool = False
    approvals: int = 0  # Nummer der aktuellen Freigabe
    polls: int = 0  # Statusabfragen zur aktuellen Freigabe (D9.3a)
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)


class _Cancelled(Exception):
    """Der Abruf wurde abgebrochen, während der Adapter arbeitete."""


class _Exhausted(Exception):
    """D9.3a: Die Statusabfragen, die die Bank zu einer Freigabe erlaubt, sind verbraucht."""


# Fehler beim Saldo, die den ganzen Abruf beenden (D9.3c): Anmeldung, Sperre, Verbindung,
# verbotenes Segment, Abbruch. Jeder andere kostet nur den Saldo.
_BALANCE_FATAL: Final = (
    FinTSClientPINError,
    FinTSClientTemporaryAuthError,
    FinTSConnectionError,
    ForbiddenSegment,
)


class _Unsupported(Exception):
    """Die Bank bietet nicht, was der Abruf braucht; ``text`` für den Nutzer."""

    def __init__(self, text: str) -> None:
        self.text = text
        super().__init__(text)


class FintsDepotSource:
    """``DepotSource`` für eine Bank mit FinTS (D9.2). ``session_factory`` liefert die
    HTTP-Sitzung je Abruf (Tests: eine nachgebildete Bank)."""

    def __init__(
        self,
        bank: FintsBank,
        *,
        product_id: str,
        cipher: StateCipher,
        session_factory: Callable[[], requests.Session] = requests.Session,
    ) -> None:
        _quiet_fints()
        self.info = SourceInfoV1(
            id=bank.source_id,
            name=bank.name,
            kind="bank",
            auth="pin_tan",
            capabilities=list(CAPABILITIES),
        )
        self._bank = bank
        self._product_id = product_id
        self._cipher = cipher
        self._session_factory = session_factory
        self._sessions: dict[str, _Session] = {}
        # Abbrüche, die vor dem Start ankamen (der SyncRunner startet in einem eigenen Thread)
        self._early_cancels: OrderedDict[str, None] = OrderedDict()
        self._lock = threading.Lock()

    def __repr__(self) -> str:
        return f"FintsDepotSource({self.info.id})"

    # --- Port ----------------------------------------------------------------------------
    def start(self, handle: SyncHandle, request: SyncRequest) -> SyncStep:
        if not request.login_name or request.pin is None:
            return SyncFailed(reason="auth", text=TEXTS["missing"])
        _quiet_fints()
        connection = GuardedConnection(self._bank.url, self._session_factory())
        session = _Session(client=None, connection=connection)
        with self._lock:
            if handle.sync_id in self._early_cancels:
                del self._early_cancels[handle.sync_id]
                return SyncFailed(reason="bank_error", text=TEXTS["cancelled"])
            if handle.sync_id in self._sessions:
                return SyncFailed(reason="bank_error", text=TEXTS["unknown"])
            self._sessions[handle.sync_id] = session
        with session.lock:
            try:
                session.client = self._client(request, connection)
                session.flow = self._flow(session, request.balance_for)
                return self._advance(handle, session, None)
            except Exception as error:
                return self._fail(handle, session, error)

    def resume(self, handle: SyncHandle, answer: ChallengeAnswer | None) -> SyncStep:
        with self._lock:
            session = self._sessions.get(handle.sync_id)
        if session is None:
            return SyncFailed(reason="bank_error", text=TEXTS["unknown"])
        with session.lock:
            if session.cancelled or session.client is None or session.pending is None:
                return SyncFailed(reason="bank_error", text=TEXTS["unknown"])
            pending = session.pending
            tan = answer.tan if answer is not None else None
            if not pending.decoupled and tan is None:
                # ohne TAN nichts senden
                return session.challenge or _challenge(pending, session.approvals)
            try:
                if pending.decoupled:
                    self._within_limit(session)
                # entkoppelt prüft die Bank die Freigabe in der App, die TAN bleibt leer
                try:
                    result = session.client.send_tan(
                        pending, tan.reveal() if tan is not None else ""
                    )
                except Exception as error:
                    if not session.asking_balance:
                        raise
                    # D9.3c: Ob ein Fehler bei der Freigabe des Saldos den Abruf beendet,
                    # entscheidet der Ablauf (``_flow``)
                    session.client._pending_tan = None
                    return self._advance(handle, session, None, error=error)
                session.client._pending_tan = None
                if not session.asking_balance:  # sonst prüft ``_booked`` (D9.3c)
                    self._check(session)
                return self._advance(handle, session, result)
            except Exception as error:
                return self._fail(handle, session, error)

    def cancel(self, handle: SyncHandle) -> None:
        with self._lock:
            session = self._sessions.get(handle.sync_id)
            if session is None:  # noch nicht gestartet (oder schon vorbei): merken
                self._early_cancels[handle.sync_id] = None
                while len(self._early_cancels) > MAX_EARLY_CANCELS:
                    self._early_cancels.popitem(last=False)
                return
        session.cancelled = True
        if not session.lock.acquire(blocking=False):
            # Ein Schritt arbeitet am Client und schließt selbst. Kam der Abbruch nach seiner
            # letzten Prüfung, bleibt der Abruf eingetragen: Das zweite ``cancel`` des
            # SyncRunner (Challenge nach dem Ende) schließt ihn dann.
            return
        try:
            self._close(session)
            self._forget(handle, session)
        finally:
            session.lock.release()

    # --- Ablauf --------------------------------------------------------------------------
    def _client(self, request: SyncRequest, connection: GuardedConnection) -> FinTS3PinTanClient:
        state = None
        if request.state:
            try:
                state = self._cipher.open(request.state)
            except StateUnreadable:
                _log.info("Zustand der Verbindung nicht lesbar, Abruf ohne ihn")
        assert request.login_name is not None
        assert request.pin is not None
        try:
            client = fints_client(
                self._bank,
                login=request.login_name,
                pin=request.pin.reveal(),
                product_id=self._product_id,
                state=state,
                session=connection.session,
            )
        except ValueError, KeyError, TypeError:  # Zustand kaputt: ohne ihn
            _log.info("Zustand der Verbindung nicht verwendbar, Abruf ohne ihn")
            client = fints_client(
                self._bank,
                login=request.login_name,
                pin=request.pin.reveal(),
                product_id=self._product_id,
                state=None,
                session=connection.session,
            )
        client.connection = connection
        return client

    def _flow(
        self, session: _Session, balance_for: Callable[[str], bool] | None
    ) -> Generator[NeedTANResponse, Any, tuple[HoldingsStatementV1, ...]]:
        """Der ganze Abruf; liefert jede Freigabe, die die Bank verlangt, und bekommt die Antwort
        von ``send_tan`` zurück."""
        client = session.client
        assert client is not None
        if not client.allowed_security_functions:
            # Der Zustand kennt die Verfahren nicht (ohne private Teile gespeichert): neu fragen
            client.selected_security_function = None
        _stop_if_cancelled(session)
        client.fetch_tan_mechanisms()
        # Auch das Vorgespräch trägt die PIN: Lehnt die Bank Anmeldung oder Signatur mit einem
        # Code ab, den python-fints nicht kennt, darf der Dialog sie nicht ein zweites Mal
        # senden (BANK-14). Andere Fehler duldet python-fints dort, etwa beim Dialogende.
        self._check(session, login_only=True)
        mechanism = _choose_mechanism(client.get_tan_mechanisms())
        if mechanism is None:
            raise _Unsupported(TEXTS["no_method"])
        client.set_tan_mechanism(mechanism)
        _stop_if_cancelled(session)
        client.__enter__()
        session.entered = True
        self._check(session)
        if client.init_tan_response is not None:
            pending, client.init_tan_response = client.init_tan_response, None
            yield from self._approved(pending)
        depots = self._depots(client)
        if not depots:
            raise _Unsupported(TEXTS["no_depot"])
        statements = []
        for account in depots:
            _stop_if_cancelled(session)
            session.connection.mark()
            responses = yield from self._approved(self._holdings(client, account))
            self._check(session)
            text = "".join(_holdings_text(response) for response in responses)
            if not text.strip() and EMPTY_DEPOT in session.connection.since_mark():
                # leeres Depot: keine Aufstellung, nur „keine Einträge“
                today = datetime.now(BANK_TIME).date()
                statement = HoldingsStatementV1(source=self.info.id, as_of=today)
            else:
                statement = parse_mt535(text, source=self.info.id)
            statements.append(
                statement.model_copy(update={"account_ref": mask_account(account.number)})
            )
            session.numbers.append(account.number)
        cash = self._cash(client)
        session.cash_numbers = [account.number for account in cash]
        wanted = [
            a for a in cash if balance_for is not None and a.balance and balance_for(a.number)
        ]
        hksal = self._balance_command(client) if wanted else None
        for account in wanted if hksal is not None else []:
            _stop_if_cancelled(session)
            session.asking_balance = True
            try:
                segments = yield from self._approved(self._balance(client, hksal, account))
            except (*_BALANCE_FATAL, _Cancelled, _Exhausted, _BankRejected):
                raise
            except Exception as error:
                if isinstance(error.__cause__, ForbiddenSegment):
                    raise
                # python-fints wirft selbst, etwa bei 9xxx am HKTAN: nur der Saldo fehlt
                _log.warning("Saldo nicht abgerufen: %s", type(error).__name__)
                segments = None
            finally:
                session.asking_balance = False
            booked = self._booked(session, segments)
            if booked is not None:
                session.balances.append(CashBalance(account.number, *booked))
        return tuple(statements)

    @staticmethod
    def _approved(result: Any) -> Generator[NeedTANResponse, Any, Any]:
        while isinstance(result, NeedTANResponse):
            result = yield result
        return result

    @staticmethod
    def _depots(client: FinTS3PinTanClient) -> list[_Depot]:
        """Die Depots laut Kontodaten der Bank (UPD), jedes einmal: Kontoart Depot und HKWPD
        erlaubt (nennt das Konto keine Geschäftsvorfälle, genügt die Kontoart); ohne Kontoart
        entscheidet HKWPD allein."""
        depots: dict[str, _Depot] = {}
        for account in client.get_information().get("accounts", []):
            number = account.get("account_number")
            kind = account.get("type")
            bank = account.get("bank_identifier")
            operations = account.get("supported_operations", {})
            holdings = bool(operations.get(FinTSOperations.GET_HOLDINGS))
            if isinstance(kind, int):
                depot = kind in DEPOT_TYPES and (holdings or not any(operations.values()))
            else:
                depot = holdings
            if not number or not depot or not isinstance(bank, BankIdentifier):
                continue
            depots.setdefault(
                number, _Depot(number, account.get("subaccount_number") or None, bank)
            )
        return list(depots.values())

    @staticmethod
    def _holdings(client: FinTS3PinTanClient, depot: _Depot) -> Any:
        """HKWPD wie ``get_holdings`` von python-fints, aber mit den rohen Antworten (dessen
        Parser verliert den Einstand) und dem Depot aus den Kontodaten (dessen Weg über ein
        SEPA-Konto braucht eine BIC, die ein Depot nicht hat)."""
        hkwpd: Any = client._find_highest_supported_command(HKWPD5, HKWPD6)
        if hkwpd is HKWPD5:
            account: Any = Account2(
                account_number=depot.number,
                subaccount_number=depot.subaccount,
                country_identifier=depot.bank.country_identifier,
                bank_code=depot.bank.bank_code,
            )
        else:
            account = Account3(
                account_number=depot.number,
                subaccount_number=depot.subaccount,
                bank_identifier=depot.bank,
            )
        with client._get_dialog() as dialog:
            return client._fetch_with_touchdowns(
                dialog,
                lambda touchdown: hkwpd(account=account, touchdown_point=touchdown),
                lambda responses: responses,
                "HIWPD",
            )

    @staticmethod
    def _cash(client: FinTS3PinTanClient) -> list[_Cash]:
        """D9.3c: die Girokonten laut Kontodaten der Bank (UPD, Kontoart 1 bis 9), jedes
        einmal; HKSAL erlaubt, wenn das Konto ihn nennt oder gar keine Geschäftsvorfälle."""
        found: dict[str, _Cash] = {}
        for account in client.get_information().get("accounts", []):
            number = account.get("account_number")
            bank = account.get("bank_identifier")
            operations = account.get("supported_operations", {})
            if (
                not number
                or account.get("type") not in CASH_TYPES
                or not isinstance(bank, BankIdentifier)
            ):
                continue
            balance = bool(operations.get(FinTSOperations.GET_BALANCE)) or not any(
                operations.values()
            )
            found.setdefault(
                number,
                _Cash(
                    number,
                    account.get("subaccount_number") or None,
                    bank,
                    account.get("iban") or None,
                    balance,
                ),
            )
        return list(found.values())

    @staticmethod
    def _balance_command(client: FinTS3PinTanClient) -> Any:
        """Die höchste Version von HKSAL, die die Bank kennt; ``None``: keine."""
        try:
            return client._find_highest_supported_command(HKSAL5, HKSAL6, HKSAL7)
        except FinTSUnsupportedOperation:
            _log.info("Die Bank bietet keinen Saldo an (HKSAL)")
            return None

    @staticmethod
    def _balance(client: FinTS3PinTanClient, hksal: Any, cash: _Cash) -> Any:
        """HKSAL für ein Girokonto, wie ``get_balance`` von python-fints, aber mit dem Konto
        aus den Kontodaten und den rohen Segmenten der Antwort."""
        account: Any
        if hksal is HKSAL5:
            account = Account2(
                account_number=cash.number,
                subaccount_number=cash.subaccount,
                country_identifier=cash.bank.country_identifier,
                bank_code=cash.bank.bank_code,
            )
        elif hksal is HKSAL6:
            account = Account3(
                account_number=cash.number,
                subaccount_number=cash.subaccount,
                bank_identifier=cash.bank,
            )
        else:
            account = KTI1(
                iban=cash.iban,
                account_number=cash.number,
                subaccount_number=cash.subaccount,
                bank_identifier=cash.bank,
            )
        segment = hksal(account=account, all_accounts=False)
        assert isinstance(client, _Client)
        with client._get_dialog() as dialog:
            return client._send_with_possible_retry(dialog, segment, client._hisal_segments)

    @staticmethod
    def _booked(session: _Session, segments: Any) -> tuple[str, Decimal] | None:
        """Währung und gebuchter Saldo aus der Antwort auf HKSAL; ``None``: keiner. Lehnt die
        Bank Anmeldung oder Freigabe ab, endet der Abruf; jeder andere Fehler kostet nur den
        Saldo. Im Log nur die Codes."""
        codes = [code for code, _ in session.connection.take_codes()]
        errors = [code for code in codes if code.startswith("9") or code in AUTH_CODES]
        if AUTH_CODES.intersection(errors):  # auch 3938 (Zugang gesperrt)
            raise _BankRejected(errors)
        if errors:
            _log.warning("Saldo nicht geliefert (Codes %s)", ", ".join(errors))
            return None
        segment = next(iter(segments), None) if isinstance(segments, list) else None
        booked = getattr(segment, "balance_booked", None)
        if booked is None:
            _log.info("Saldo nicht geliefert (keine Angabe)")
            return None
        try:
            raw = booked.amount
            currency = getattr(booked, "currency", None)
            if hasattr(raw, "amount"):  # ab HKSAL 6: Betrag mit Währung
                currency = raw.currency
                raw = raw.amount
            amount = Decimal(raw)
            sign = getattr(booked.credit_debit, "value", booked.credit_debit)
        except Exception as error:  # ohne Text: er kann den Betrag nennen
            _log.warning("Saldo nicht lesbar: %s", type(error).__name__)
            return None
        currency = currency or getattr(segment, "currency", None)
        if not currency:
            _log.warning("Saldo ohne Währung")
            return None
        return str(currency), -amount if sign == "D" else amount

    def _advance(
        self, handle: SyncHandle, session: _Session, value: Any, *, error: Exception | None = None
    ) -> SyncStep:
        """Den Ablauf bis zur nächsten Freigabe oder zum Ende treiben; mit ``error`` bekommt
        ihn der Ablauf an der Stelle, an der er auf die Freigabe wartet."""
        assert session.flow is not None
        try:
            flow = session.flow
            pending = flow.throw(error) if error is not None else flow.send(value)
        except StopIteration as done:
            statements: tuple[HoldingsStatementV1, ...] = done.value
            return self._finish(handle, session, statements)
        # Eine neue Freigabe bekommt eine neue Nummer (und im SyncRunner eine neue Frist);
        # „noch offen“ (3956) wiederholt dieselbe Anfrage, also dieselbe Challenge
        if session.pending is None or pending.command_seg is not session.pending.command_seg:
            session.approvals += 1
            session.polls = 0
        else:
            session.polls += 1  # nach einer Statusabfrage noch offen
        session.pending = pending
        session.challenge = _challenge(pending, session.approvals, self._poll(session))
        _stop_if_cancelled(session)  # abgebrochen während dieses Schritts: Dialog schließen
        return session.challenge

    @classmethod
    def _poll(cls, session: _Session) -> timedelta | None:
        """Abstand bis zur nächsten Statusabfrage: zuerst ``first``, dann ``every``. Keiner, wenn
        die Bank kein Nachfragen erlaubt oder nur noch eine Abfrage bleibt: Die bestätigt der
        Nutzer."""
        found = cls._pace(session)
        if found is None or found.every is None:
            return None
        if found.limit is not None and found.limit - session.polls <= 1:
            return None
        return found.first if session.polls == 0 else found.every

    @classmethod
    def _within_limit(cls, session: _Session) -> None:
        found = cls._pace(session)
        if found is not None and found.limit is not None and session.polls >= found.limit:
            raise _Exhausted

    @staticmethod
    def _pace(session: _Session) -> Pace | None:
        client = session.client
        if client is None:
            return None
        try:
            parameters = client.get_tan_mechanisms().get(client.get_current_tan_mechanism())
        except Exception as error:  # ohne Takt bestätigt der Nutzer
            _log.info("Takt der Nachfragen nicht lesbar: %s", type(error).__name__)
            return None
        return pace(parameters)

    def _finish(
        self, handle: SyncHandle, session: _Session, statements: tuple[HoldingsStatementV1, ...]
    ) -> SyncStep:
        client = session.client
        assert client is not None
        session.entered = False
        try:
            client.__exit__(None, None, None)
        except Exception as error:
            _log.info("Dialogende nicht bestätigt: %s", type(error).__name__)
        state = self._cipher.seal(client.deconstruct(including_private=False))
        numbers = tuple(session.numbers)
        cash, balances = tuple(session.cash_numbers), tuple(session.balances)
        self._forget(handle, session)
        if session.cancelled:
            return SyncFailed(reason="bank_error", text=TEXTS["cancelled"])
        return HoldingsResult(
            statements=statements,
            state=state,
            account_numbers=numbers,
            cash_numbers=cash,
            balances=balances,
        )

    @staticmethod
    def _check(session: _Session, *, login_only: bool = False) -> None:
        """Fehlercodes der Bank seit der letzten Prüfung beenden den Abruf; mit ``login_only``
        nur solche, die Anmeldung, PIN oder Signatur ablehnen."""
        codes = session.connection.take_codes()
        if login_only:
            errors = [
                code
                for code, kind in codes
                if code in AUTH_CODES or (code.startswith("9") and kind in LOGIN_SEGMENTS)
            ]
        else:
            errors = [code for code, _ in codes if code.startswith("9")]
        if errors:
            raise _BankRejected(errors)

    def _fail(self, handle: SyncHandle, session: _Session, error: Exception) -> SyncFailed:
        reason, text = _failure(error)
        codes = error.codes if isinstance(error, _BankRejected) else []
        _log.log(
            logging.INFO if isinstance(error, _Cancelled) else logging.WARNING,
            "FinTS-Abruf gescheitert: %s%s",
            type(error).__name__,
            f" (Codes {', '.join(codes)})" if codes else "",
        )
        self._close(session)
        self._forget(handle, session)
        return SyncFailed(reason=reason, text=text)

    def _forget(self, handle: SyncHandle, session: _Session) -> None:
        with self._lock:
            if self._sessions.get(handle.sync_id) is session:
                del self._sessions[handle.sync_id]
        session.client = None
        session.flow = None
        session.pending = None
        session.numbers.clear()
        session.cash_numbers.clear()
        session.balances.clear()

    @staticmethod
    def _close(session: _Session) -> None:
        """Den Dialog beenden (HKEND), falls offen, und alles verwerfen; Fehler dabei zählen
        nicht mehr."""
        client = session.client
        if client is not None:
            client._pending_tan = None
        if client is not None and session.entered:
            session.entered = False
            with contextlib.suppress(Exception):
                client.__exit__(None, None, None)
        if session.flow is not None:
            with contextlib.suppress(Exception):
                session.flow.close()
        session.client = None
        session.flow = None
        session.pending = None


def _stop_if_cancelled(session: _Session) -> None:
    if session.cancelled:
        raise _Cancelled


def _holdings_text(response: Any) -> str:
    holdings = getattr(response, "holdings", None)
    if isinstance(holdings, bytes):
        return holdings.decode("iso-8859-1")
    return holdings or ""


def _failure(error: Exception) -> tuple[FailReason, str]:  # noqa: PLR0911 - ein Fall je Fehler
    if isinstance(error, _Cancelled):
        return "bank_error", TEXTS["cancelled"]
    if isinstance(error, _BankRejected):
        if AUTH_CODES.intersection(error.codes):
            return "auth", TEXTS["tan" if "9941" in error.codes else "auth"]
        return "bank_error", TEXTS["bank_error"]
    if isinstance(error, FinTSClientTemporaryAuthError):
        return "auth", TEXTS["locked"]
    if isinstance(error, FinTSClientPINError):
        return "auth", TEXTS["auth"]
    if isinstance(error, _Exhausted):
        return "sca_timeout", TEXTS["polls"]
    if isinstance(error, _Unsupported):
        return "unsupported", error.text
    if isinstance(error, FinTSUnsupportedOperation):
        return "unsupported", TEXTS["unsupported"]
    if isinstance(error, ForbiddenSegment):
        return "unsupported", TEXTS["forbidden"]
    if isinstance(error, Mt535Rejected):
        return "parse_error", str(error)
    if isinstance(error, FinTSConnectionError):
        return "bank_error", TEXTS["no_connection"]
    if isinstance(error, FinTSError):
        cause = error.__cause__
        if isinstance(cause, ForbiddenSegment):
            return "unsupported", TEXTS["forbidden"]
        return "bank_error", TEXTS["bank_error"]
    return "bank_error", TEXTS["bank_error"]


# --- Spike (D9.5a) -------------------------------------------------------------------------


@dataclass(frozen=True, slots=True, repr=False)
class ProbeStep:
    """Ein Schritt des Spikes mit den Rückmeldungen der Bank dazu."""

    name: str
    answers: tuple[ProbeAnswer, ...]


@dataclass(frozen=True, slots=True, repr=False)
class ProbeMechanism:
    """Ein Freigabeverfahren laut Bankparametern (HITANS) und ob der Adapter es nutzen kann."""

    function: str
    name: str
    technique: str
    decoupled: bool
    usable: bool
    first_poll: int | None
    next_poll: int | None
    max_polls: int | None
    automated: bool | None
    manual: bool | None


@dataclass(frozen=True, slots=True, repr=False)
class ProbeAccount:
    """Ein Konto laut Kontodaten der Bank (HIUPD), roh."""

    number: str
    subaccount: str | None
    iban: str | None
    customer_id: str | None
    kind: int | None
    currency: str | None
    owners: tuple[str, ...]
    product: str | None
    operations: tuple[str, ...]
    limit: bool  # ein Kontolimit (der Betrag bleibt draußen)
    extension: bool


@dataclass(frozen=True, slots=True, repr=False)
class ProbeSepaAccount:
    """Ein Konto laut HKSPA, roh."""

    number: str | None
    iban: str | None
    bic: str | None
    sepa: bool


@dataclass(frozen=True, slots=True, repr=False)
class ProbeHoldings:
    """Die Depotaufstellung eines Depots: der rohe Text aller Teile; ``empty``: „keine
    Einträge“ (3010); ``error``: Fehlercode der Bank oder Typ der Ausnahme."""

    number: str
    text: str
    parts: int
    empty: bool
    error: str | None


@dataclass(frozen=True, slots=True, repr=False)
class ProbeBalance:
    """Ob der Saldo eines Girokontos kam und in welcher Währung; den Betrag hält der Spike nie."""

    number: str
    delivered: bool
    currency: str | None
    error: str | None


@dataclass(repr=False)
class ProbeResult:
    """Was der Spike gesammelt hat. Roh: Nur das Werkzeug liest es und anonymisiert es, bevor
    etwas geschrieben wird. ``failure``: warum der Spike endete (``None``: vollständig)."""

    bank: str | None = None
    bpd_version: int | None = None
    upd_version: int | None = None
    parameters: list[str] = field(default_factory=list)  # Bankparameter (HIBPA, HIxxxS)
    mechanisms: list[ProbeMechanism] = field(default_factory=list)
    chosen: str | None = None
    tan_required: dict[str, bool] = field(default_factory=dict)  # HIPINS
    accounts: list[ProbeAccount] = field(default_factory=list)
    sepa_accounts: list[ProbeSepaAccount] | None = None
    sepa_error: str | None = None
    holdings: list[ProbeHoldings] = field(default_factory=list)
    balances: list[ProbeBalance] = field(default_factory=list)
    steps: list[ProbeStep] = field(default_factory=list)
    failure: FailReason | None = None
    failure_text: str = ""
    failure_type: str | None = None


# Was den Spike als Ganzes beendet: Anmeldung, Freigabe, Verbindung, verbotenes Segment, Abbruch
_PROBE_FATAL: Final = (*_BALANCE_FATAL, _Cancelled, _Exhausted, _BankRejected)


def _segment_text(segment: Any) -> str:
    return SegmentSequence([segment]).render_bytes().decode("iso-8859-1")


def _optional_int(value: Any) -> int | None:
    return value if isinstance(value, int) else None


def _optional_bool(value: Any) -> bool | None:
    return value if isinstance(value, bool) else None


def _mechanism(function: str, parameters: Any) -> ProbeMechanism:
    return ProbeMechanism(
        function=str(function),
        name=str(getattr(parameters, "name", "") or ""),
        technique=str(
            getattr(parameters, "tech_id", "") or getattr(parameters, "zka_id", "") or ""
        ),
        decoupled=getattr(parameters, "decoupled_max_poll_number", None) is not None,
        usable=function != "999" and _usable(parameters),
        first_poll=_optional_int(getattr(parameters, "wait_before_first_poll", None)),
        next_poll=_optional_int(getattr(parameters, "wait_before_next_poll", None)),
        max_polls=_optional_int(getattr(parameters, "decoupled_max_poll_number", None)),
        automated=_optional_bool(getattr(parameters, "automated_polling_allowed", None)),
        manual=_optional_bool(getattr(parameters, "manual_confirmation_allowed", None)),
    )


def _account(upd: Any) -> ProbeAccount:
    info = getattr(upd, "account_information", None)
    owners = (
        getattr(upd, "name_account_owner_1", None),
        getattr(upd, "name_account_owner_2", None),
    )
    allowed = getattr(upd, "allowed_transactions", None) or ()
    return ProbeAccount(
        number=str(getattr(info, "account_number", None) or ""),
        subaccount=getattr(info, "subaccount_number", None) or None,
        iban=getattr(upd, "iban", None) or None,
        customer_id=getattr(upd, "customer_id", None) or None,
        kind=_optional_int(getattr(upd, "account_type", None)),
        currency=getattr(upd, "account_currency", None) or None,
        owners=tuple(str(owner) for owner in owners if owner),
        product=getattr(upd, "account_product_name", None) or None,
        operations=tuple(str(t.transaction) for t in allowed if getattr(t, "transaction", None)),
        # python-fints legt ein leeres Limit an, wenn die Bank keines nennt
        limit=getattr(getattr(upd, "account_limit", None), "limit_type", None) is not None,
        extension=bool(getattr(upd, "extension", None)),
    )


class _Probe:
    """Ein Spike: ein Dialog wie der Abruf, Schritt für Schritt."""

    def __init__(
        self,
        client: FinTS3PinTanClient,
        connection: GuardedConnection,
        approve: Callable[[Challenge], ChallengeAnswer | None],
        clock: Callable[[], float],
        sleep: Callable[[float], None],
    ) -> None:
        self.client = client
        self.connection = connection
        self.approve = approve
        self.clock = clock
        self.sleep = sleep
        self.result = ProbeResult()
        self.current = "Vorgespräch"
        self.entered = False
        self.approvals = 0

    def step(self, name: str) -> list[ProbeAnswer]:
        """Die Rückmeldungen seit dem letzten Schritt als Schritt ``name``."""
        answers = self.connection.take_answers()
        self.connection.take_codes()
        if answers:
            self.result.steps.append(ProbeStep(name, tuple(answers)))
        return answers

    @staticmethod
    def _stop_on_auth(answers: list[ProbeAnswer], *, login: bool = False) -> None:
        errors = [
            a.code
            for a in answers
            if a.code in AUTH_CODES
            or (login and a.code.startswith("9") and a.segment in LOGIN_SEGMENTS)
        ]
        if errors:
            raise _BankRejected(errors)

    @classmethod
    def _checked(cls, answers: list[ProbeAnswer]) -> None:
        """Anmeldung oder Freigabe abgelehnt oder ein anderer Fehler: Der Spike endet."""
        cls._stop_on_auth(answers)
        if (code := cls._error(answers)) is not None:
            raise _BankRejected([code])

    @staticmethod
    def _error(answers: list[ProbeAnswer]) -> str | None:
        """Der Fehlercode eines Schritts: zuerst einer zu einem Segment, sonst der Nachricht."""
        errors = [a for a in answers if a.code.startswith("9")]
        specific = [a.code for a in errors if a.segment is not None]
        return (specific or [a.code for a in errors] or [None])[0]

    def run(self, balances: bool) -> None:
        client = self.client
        client.fetch_tan_mechanisms()
        self._stop_on_auth(self.step("Vorgespräch"), login=True)
        mechanisms = client.get_tan_mechanisms()
        self.result.mechanisms = [_mechanism(key, value) for key, value in mechanisms.items()]
        self.result.chosen = _choose_mechanism(mechanisms)
        if self.result.chosen is None:
            raise _Unsupported(TEXTS["no_method"])
        client.set_tan_mechanism(self.result.chosen)
        self.current = "Dialog"
        client.__enter__()
        self.entered = True
        self._checked(self.step("Dialog"))  # wie der Abruf: erst prüfen, dann freigeben
        if client.init_tan_response is not None:
            pending, client.init_tan_response = client.init_tan_response, None
            self.current = "Freigabe"
            self.approved(pending)
            self._checked(self.step("Freigabe"))
        self._parameters()
        self._sepa()
        for number, depot in enumerate(FintsDepotSource._depots(client), start=1):
            self._holdings(number, depot)
        if balances:
            self._balances()

    def _parameters(self) -> None:
        client, result = self.client, self.result
        result.bank = getattr(client.bpa, "bank_name", None)
        result.bpd_version = _optional_int(client.bpd_version)
        result.upd_version = _optional_int(client.upd_version)
        parameters = [client.bpa] if client.bpa is not None else []
        result.parameters = [_segment_text(s) for s in [*parameters, *client.bpd.segments]]
        hipins = client.bpd.find_segment_first(HIPINS1)
        required = getattr(getattr(hipins, "parameter", None), "transaction_tans_required", None)
        result.tan_required = {
            str(t.transaction): bool(t.tan_required) for t in required or () if t.transaction
        }
        result.accounts = [_account(upd) for upd in client.upd.find_segments("HIUPD")]

    def _attempt(self, name: str, call: Callable[[], Any]) -> tuple[Any, str | None]:
        """Ein Geschäftsvorfall mit Freigabe; ein Fehler kostet nur ihn (außer Anmeldung,
        Freigabe, Verbindung und Abbruch)."""
        self.current = name
        self.connection.mark()
        value, error = None, None
        try:
            value = self.approved(call())
        except _PROBE_FATAL:
            raise
        except Exception as caught:
            if isinstance(caught.__cause__, ForbiddenSegment):
                raise
            error = type(caught).__name__
        answers = self.step(name)
        self._stop_on_auth(answers)
        return value, self._error(answers) or error

    def _sepa(self) -> None:
        _, error = self._attempt("Konten (HKSPA)", self.client.get_sepa_accounts)
        self.result.sepa_error = error
        if error is None:
            self.result.sepa_accounts = [
                ProbeSepaAccount(
                    number=getattr(a, "account_number", None) or None,
                    iban=getattr(a, "iban", None) or None,
                    bic=getattr(a, "bic", None) or None,
                    sepa=bool(getattr(a, "is_sepa", False)),
                )
                for a in getattr(self.client, "accounts", None) or ()
            ]

    def _holdings(self, number: int, depot: _Depot) -> None:
        name = f"Depot {number} (HKWPD)"
        responses, error = self._attempt(
            name, lambda: FintsDepotSource._holdings(self.client, depot)
        )
        responses = responses if isinstance(responses, list) else []
        text = "".join(_holdings_text(response) for response in responses)
        empty = not text.strip() and EMPTY_DEPOT in self.connection.since_mark()
        self.result.holdings.append(
            ProbeHoldings(depot.number, text, len(responses), empty, None if empty else error)
        )

    def _balances(self) -> None:
        cash = FintsDepotSource._cash(self.client)
        hksal = FintsDepotSource._balance_command(self.client) if cash else None
        for number, account in enumerate(cash, start=1):
            if hksal is None or not account.balance:
                self.result.balances.append(
                    ProbeBalance(account.number, False, None, "nicht angeboten")
                )
                continue
            segments, error = self._attempt(
                f"Saldo {number} (HKSAL)",
                lambda account=account: FintsDepotSource._balance(self.client, hksal, account),
            )
            segment = next(iter(segments), None) if isinstance(segments, list) else None
            booked = getattr(segment, "balance_booked", None)
            currency = None
            if booked is not None:
                raw = getattr(booked, "amount", None)
                currency = getattr(raw, "currency", None) or getattr(booked, "currency", None)
                currency = currency or getattr(segment, "currency", None)
            self.result.balances.append(
                ProbeBalance(
                    account.number,
                    booked is not None and error is None,
                    str(currency) if currency else None,
                    error,
                )
            )

    def approved(self, result: Any) -> Any:
        """Jede Freigabe, die die Bank verlangt: in der App im Takt der Bank (höchstens so viele
        Nachfragen, wie sie erlaubt), sonst mit der TAN des Users."""
        previous: NeedTANResponse | None = None
        sent = 0
        since = last = self.clock()
        while isinstance(result, NeedTANResponse):
            if previous is None or result.command_seg is not previous.command_seg:
                self.approvals += 1
                sent = 0
                since = self.clock()
            found = self._pace()
            limit = found.limit if found is not None else None
            if result.decoupled and limit is not None and sent >= limit:
                raise _Exhausted
            wait = None
            # wie der Abruf (``FintsDepotSource._poll``): die letzte Nachfrage bestätigt der User
            last_one = limit is not None and limit - sent <= 1
            if result.decoupled and found is not None and found.every is not None and not last_one:
                wait = found.first if sent == 0 else found.every
            answer = self.approve(_challenge(result, self.approvals, wait))
            if result.decoupled:
                if wait is not None:
                    remaining = (since if sent == 0 else last) + wait.total_seconds() - self.clock()
                    if remaining > 0:
                        self.sleep(remaining)
                tan = ""
            elif answer is None or answer.tan is None:
                raise _Cancelled
            else:
                tan = answer.tan.reveal()
            previous = result
            result = self.client.send_tan(result, tan)
            self.client._pending_tan = None
            sent += 1
            last = self.clock()
        return result

    def _pace(self) -> Pace | None:
        try:
            current = self.client.get_current_tan_mechanism()
            return pace(self.client.get_tan_mechanisms().get(current))
        except Exception as error:  # ohne Takt bestätigt der User
            _log.info("Takt der Nachfragen nicht lesbar: %s", type(error).__name__)
            return None

    def close(self) -> None:
        """Den Dialog beenden, falls offen (HKEND); Fehler dabei zählen nicht mehr."""
        self.client._pending_tan = None
        if self.entered:
            self.entered = False
            with contextlib.suppress(Exception):
                self.client.__exit__(None, None, None)
            self.step("Dialogende")
            return
        # Strg+C, während die Eröffnung unterwegs war: python-fints hält den Dialog für offen
        dialog = getattr(self.client, "_standing_dialog", None)
        if dialog is not None and getattr(dialog, "open", False):
            with contextlib.suppress(Exception):
                dialog.end()
            self.client._standing_dialog = None
            self.step("Dialogende")


def probe(
    bank: FintsBank,
    *,
    login: str,
    pin: Secret,
    product_id: str,
    approve: Callable[[Challenge], ChallengeAnswer | None],
    session: requests.Session,
    balances: bool = False,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> ProbeResult:
    """Der Spike (D9.5a): ein Dialog mit der Bank, nur lesend, ohne gespeicherten Zustand.
    ``approve`` beantwortet jede Freigabe (entkoppelt: ``None`` heißt „nachfragen“; TAN:
    ``None`` bricht ab). Wirft nur ``KeyboardInterrupt`` weiter, nach dem Dialogende."""
    _quiet_fints()
    connection = GuardedConnection(bank.url, session, keep_texts=True)
    client = fints_client(
        bank, login=login, pin=pin.reveal(), product_id=product_id, state=None, session=session
    )
    client.connection = connection
    run = _Probe(client, connection, approve, clock, sleep)
    try:
        run.run(balances)
    except Exception as error:
        run.step(run.current)
        seen = [a.code for s in run.result.steps for a in s.answers]
        if not isinstance(error, _BankRejected) and AUTH_CODES.intersection(seen):
            error = _BankRejected(seen)
        run.result.failure, run.result.failure_text = _failure(error)
        run.result.failure_type = type(error).__name__
        _log.warning("Spike gescheitert: %s", type(error).__name__)
    finally:
        run.close()
    return run.result
