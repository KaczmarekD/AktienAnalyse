"""EQS-Mail-Alarme per IMAP als Quelle der Pflichtmitteilungen (D6.7, NEWS-09).

EQS News verbreitet Ad-hoc-Mitteilungen, Eigengeschaefte von Fuehrungskraeften und
Stimmrechtsmitteilungen deutscher Emittenten, ohne Feed und ohne API; private Nutzer bekommen sie
nur als Mail-Alarm zu einer Watchlist (Recherche 11/2026, docs/architecture/depot/news.md). Ein
eigenes Postfach sammelt diese Mails, dieser Adapter liest es:

- **Nur lesen.** ``ReadOnlyImap`` schickt nur die Befehle aus ``ALLOWED_COMMANDS``; der Ordner
  ist mit ``EXAMINE`` geoeffnet, Mails holt er mit ``BODY.PEEK[]``. Er markiert, verschiebt und
  loescht nichts. TLS mit Pruefung des Zertifikats (``imap_context``), ohne Klartext.
- **Nur echte Mails von EQS.** Eine Mail zaehlt nur, wenn der eigene Mail-Anbieter sie geprueft
  hat: Der oberste Kopf ``Authentication-Results`` stammt von ihm (``authserv-id`` aus den
  Settings) und meldet DMARC ``pass`` fuer den Absender oder DKIM ``pass`` mit einer Domain aus
  ``EQS_DOMAINS``; der Absender selbst ist eine dieser Domains. Wer die Adresse des Postfachs
  kennt, kann so keine Ad-hoc-Mitteilung unterschieben.
- **Zuordnung** ueber die ISIN der Mitteilung (``matched_by = disclosure``, Hauptthema), Art aus
  dem Praefix der Schlagzeile (``EQS_PREFIXES``), Link nur ins Web von EQS (``EQS_DOMAINS``,
  https; ein Link ueber einen Umleitungs- oder Zaehldienst zaehlt nicht). Gespeichert werden nur
  Schlagzeile, Link, Art, Zeitpunkt und Sprache, kein Text und kein Auszug.
- **Kein Inhalt im Log:** weder Zugangsdaten noch Texte der Mails oder Antworten des Servers
  (sie koennen den Nutzernamen nennen), nur Anzahlen und Typen von Ausnahmen.

Aufbau der Mails und Feldnamen stehen nur am Kopf dieser Datei. Wie EQS seine Alarm-Mails
baut (Absender, Betreff, Links), ist nicht dokumentiert; die Tests bilden ihn mit ausgedachten
Mails nach dem Aufbau der Mitteilungen nach (Recherche 09.12.2026, der User hatte noch kein
Postfach). Die Abnahme mit echten Mails steht aus (docs/architecture/depot/news.md).
"""

from __future__ import annotations

import email
import imaplib
import logging
import re
import ssl
from collections.abc import Callable, Iterable, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email import policy
from email.message import EmailMessage
from email.utils import getaddresses, parsedate_to_datetime
from html.parser import HTMLParser
from typing import TYPE_CHECKING, Any, Protocol
from urllib.parse import urlsplit

from va_contracts.securities import valid_isin

from ..application.news import NewsBatch
from ..domain.news import NewsKind, NewsRef, RawNews

if TYPE_CHECKING:
    from pydantic import SecretStr

log = logging.getLogger(__name__)

# --- Aufbau der Mails von EQS (nur hier) ----------------------------------------------------
# Domains von EQS: Absender, DKIM- und DMARC-Pruefung, Links; je mit Subdomains
EQS_DOMAINS = ("eqs-news.com", "eqs.com")
# Praefix der Schlagzeile -> Art der Meldung (NEWS-02), klein geschrieben. Die Schlagzeile
# traegt „EQS-Adhoc:“, „EQS-DD:“, „EQS-PVR:“ usw., die erste Zeile des Texts „EQS-Ad-hoc: …“
# bzw. „EQS Stimmrechtsmitteilung: …“ (Recherche 09.12.2026 an Mitteilungen auf eqs-news.com
# und bei Boersenportalen; „EQS-Stimmrechte“ schreibt dpa-AFX). Mit Leerzeichen nur die beiden
# Kopfzeilen der Stimmrechte: „EQS News:“ ist der Name des Dienstes, kein Praefix
EQS_PREFIXES: dict[str, NewsKind] = {
    "eqs-adhoc": "adhoc",
    "eqs-ad-hoc": "adhoc",
    "eqs-dd": "directors_dealings",
    "eqs-pvr": "voting_rights",
    "eqs-stimmrechte": "voting_rights",
    "eqs stimmrechtsmitteilung": "voting_rights",
    "eqs voting rights announcement": "voting_rights",
    "eqs-news": "company",
    "eqs-afr": "company",
    "eqs-hv": "company",
    "eqs-cms": "company",
    "eqs-wpüg": "company",
    "eqs-wpueg": "company",
}
_PREFIX = re.compile(r"^\s*(EQS[- ][\w -]*?\w)\s*:\s*(.*?)\s*$", re.DOTALL | re.IGNORECASE)
PREFIX_STARTS = ("EQS-", "EQS ")  # so beginnt eine Zeile mit Praefix
HEAD_LINES = 40  # die Zeile mit Praefix steht in den ersten nicht leeren Zeilen des Texts
# Die ISIN steht hinter ihrem Namen: im Fuss von Ad-hoc und News („ISIN: DE…“), bei
# Eigengeschaeften in der Tabelle des Geschaefts („Art: Aktie / ISIN: DE…“). Stimmrechts-
# mitteilungen nennen sie nur als Spalte einer Tabelle (Abschnitt 7), dort zaehlt jede ISIN
_ISIN = re.compile(r"\bISIN\b\s*:?\s*([A-Z]{2}[A-Z0-9]{9}[0-9])\b")
_ANY_ISIN = re.compile(r"\b([A-Z]{2}[A-Z0-9]{9}[0-9])\b")
# Link auf eine Mitteilung: /news/<Art>/<Name>/<uuid>_<Sprache>, die Oberflaeche auf Deutsch mit /de
_NEWS_PATH = re.compile(r"/(?:de/)?news(?:/[A-Za-z0-9._~%-]+){3}/?", re.IGNORECASE)
_LINK_LANGUAGE = re.compile(r"_(de|en)$")
# Sprache im Fuss der Mitteilung
_LANGUAGE = re.compile(r"^\s*(?:Sprache|Language)\s*:\s*(\w+)", re.IGNORECASE | re.MULTILINE)
EQS_LANGUAGES = {"deutsch": "de", "german": "de", "englisch": "en", "english": "en"}
# Nummer der Mitteilung im Fuss; sonst die Message-ID
_NEWS_ID = re.compile(r"\bEQS\s+News\s+ID\s*:\s*(\d{1,12})\b", re.IGNORECASE)
EQS_SOURCE = "EQS News"
# Links im Text der Mail; ein Satzzeichen am Ende gehoert zum Satz, nicht zum Link
_URL = re.compile(r"https?://[^\s<>\"')\]]+", re.IGNORECASE)
_URL_TRAILING = ".,;:!?"
MAX_ISINS = 5  # je Mitteilung; mehr nennt nur eine Aufzaehlung fremder Werte
MAX_TEXT = 200_000  # Zeichen Text je Mail, mehr liest der Adapter nicht
MAX_PROVIDER_ID = 200

# --- IMAP ------------------------------------------------------------------------------------
IMAP_PORT = 993
IMAP_TIMEOUT = 30.0  # Sekunden je Befehl
MAX_MESSAGES = 500  # juengste Mails je Abruf (sieben Tage Alarme einer Watchlist)
MAX_MESSAGE_BYTES = 1_000_000  # groessere Mails holt er nicht
# Was ReadOnlyImap senden darf; ``select(readonly=True)`` schickt EXAMINE, nie SELECT
ALLOWED_COMMANDS = frozenset(
    {"CAPABILITY", "LOGIN", "EXAMINE", "SEARCH", "FETCH", "NOOP", "LOGOUT"}
)
FETCH_ITEMS = frozenset({"RFC822.SIZE", "BODY.PEEK[]"})
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_SIZE = re.compile(rb"^(\d+) \(.*?RFC822\.SIZE (\d+)")


@dataclass(frozen=True)
class ImapAccess:
    """Zugang zum Postfach der Alarme (Settings ``EQS_IMAP_*``, ``EQS_AUTHSERV_ID``)."""

    host: str
    user: str
    password: SecretStr
    authserv_id: str  # Kennung des eigenen Mail-Anbieters im Kopf Authentication-Results
    folder: str = "INBOX"
    port: int = IMAP_PORT


@dataclass(frozen=True)
class EqsAlert:
    """Eine Mitteilung aus einem Alarm: Art, Schlagzeile ohne Praefix, Link, ISINs."""

    kind: NewsKind
    title: str
    url: str
    published_at: datetime
    isins: tuple[str, ...]
    language: str
    provider_id: str


class ForbiddenCommand(Exception):
    """Ein IMAP-Befehl, der das Postfach aendern koennte; nennt nur den Befehl."""


def check_command(name: str, args: Sequence[Any]) -> None:
    """Nur lesende Befehle; FETCH nur mit Groesse und ``BODY.PEEK[]`` (setzt kein ``\\Seen``)."""
    if name not in ALLOWED_COMMANDS:
        raise ForbiddenCommand(name)
    if name == "FETCH":
        items = args[1] if len(args) > 1 else ""
        text = items.decode("ascii", "replace") if isinstance(items, bytes) else str(items)
        tokens = text.strip().removeprefix("(").removesuffix(")").split()
        if not tokens or any(token.upper() not in FETCH_ITEMS for token in tokens):
            raise ForbiddenCommand(name)


class ReadOnlyImap(imaplib.IMAP4_SSL):
    """IMAP ueber TLS, das nur lesende Befehle schickt (``check_command``)."""

    def _command(self, name: str, *args: Any) -> Any:
        check_command(name, args)
        return super()._command(name, *args)  # pyright: ignore[reportAttributeAccessIssue] - privat in imaplib


class ImapConnection(Protocol):
    """Was der Adapter von ``imaplib`` nutzt."""

    def login(self, user: str, password: str) -> tuple[str, list[Any]]: ...
    def select(self, mailbox: str = ..., readonly: bool = ...) -> tuple[str, list[Any]]: ...
    def search(self, charset: str | None, *criteria: str) -> tuple[str, list[Any]]: ...
    def fetch(self, message_set: str, message_parts: str) -> tuple[str, list[Any]]: ...
    def logout(self) -> tuple[str, list[Any]]: ...


def imap_context() -> ssl.SSLContext:
    """TLS mit Pruefung von Zertifikat und Namen. ``imaplib`` prueft ohne eigenen Kontext nichts."""
    return ssl.create_default_context()


def connect(access: ImapAccess) -> ImapConnection:
    return ReadOnlyImap(access.host, access.port, ssl_context=imap_context(), timeout=IMAP_TIMEOUT)


def imap_date(day: datetime) -> str:
    """Datum fuer ``SEARCH SINCE`` (``09-Dec-2026``), unabhaengig von der Locale."""
    return f"{day.day:02d}-{_MONTHS[day.month - 1]}-{day.year}"


class ImapFailed(Exception):
    """Der Server lehnte einen Schritt ab; nennt nur den Schritt, nie seine Antwort."""


def read_messages(
    connection: ImapConnection,
    folder: str,
    since: datetime,
    *,
    limit: int = MAX_MESSAGES,
    max_bytes: int = MAX_MESSAGE_BYTES,
) -> tuple[list[bytes], int]:
    """Die juengsten Mails ab dem Tag vor ``since`` (Eingang beim Server), roh; dazu, wie viele
    zu gross waren. Der Ordner ist nur lesend geoeffnet."""
    status, _ = connection.select(folder, readonly=True)
    if status != "OK":
        raise ImapFailed("EXAMINE")
    status, data = connection.search(None, "SINCE", imap_date(since - timedelta(days=1)))
    if status != "OK":
        raise ImapFailed("SEARCH")
    numbers = [n for n in (data[0] or b"").split() if n.isdigit()][-limit:] if data else []
    if not numbers:
        return [], 0
    status, data = connection.fetch(b",".join(numbers).decode("ascii"), "(RFC822.SIZE)")
    if status != "OK":
        raise ImapFailed("FETCH")
    sizes: dict[bytes, int] = {}
    for line in data:
        head = line[0] if isinstance(line, tuple) else line
        if isinstance(head, bytes) and (match := _SIZE.match(head)):
            sizes[match.group(1)] = int(match.group(2))
    messages: list[bytes] = []
    too_large = 0
    for number in numbers:
        if sizes.get(number, max_bytes + 1) > max_bytes:
            too_large += 1
            continue
        status, data = connection.fetch(number.decode("ascii"), "(BODY.PEEK[])")
        body = next((part[1] for part in data if isinstance(part, tuple)), None)
        if status != "OK" or not isinstance(body, bytes):
            continue
        if len(body) > max_bytes:
            too_large += 1
            continue
        messages.append(body)
    return messages, too_large


# --- Pruefung des Absenders -----------------------------------------------------------------
# Koepfe, die eine Mail hoechstens einmal hat (RFC 5322): Doppelt koennte ein Absender sie einer
# echten Mail von EQS voranstellen, deren DKIM-Signatur nur die letzte Fassung prueft
SINGLE_HEADERS = ("From", "Sender", "Subject", "Date")
# Eigenschaften eines Ergebnisses in Authentication-Results (RFC 8601: ptype.property=value),
# dazu die Begruendung (reason) und bei Microsoft action; alles andere verwirft den ganzen Kopf
_PTYPES = ("smtp", "header", "body", "policy")
_REASONS = ("reason", "action")
_DOMAIN = re.compile(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?")
_FOLD = re.compile(r"\r?\n[ \t]+")


def _in_domains(domain: str) -> bool:
    domain = domain.strip().strip(".").lower()
    return any(domain == d or domain.endswith(f".{d}") for d in EQS_DOMAINS)


def _raw_headers(message: EmailMessage, name: str) -> list[str]:
    """Die Koepfe ``name`` von oben nach unten, wie empfangen und entfaltet. Nicht ueber
    ``message.get``: ``policy.default`` dekodiert dort Woerter nach RFC 2047 (``=?…?=``), auch
    mitten in einem Wert, den der eigene Anbieter vom Absender uebernimmt (``smtp.mailfrom``)."""
    return [
        _FOLD.sub(" ", str(value)).strip()
        for key, value in message.raw_items()
        if key.lower() == name.lower()
    ]


def sender_domain(message: EmailMessage) -> str | None:
    """Die Domain des einen Absenders (aus dem Kopf wie empfangen); bei keinem oder mehreren
    ``None``."""
    values = _raw_headers(message, "From")
    if len(values) != 1:
        return None
    addresses = [address for _, address in getaddresses(values) if address]
    if len(addresses) != 1 or addresses[0].count("@") != 1:
        return None
    domain = addresses[0].rsplit("@", 1)[1].strip().lower()
    return domain if _DOMAIN.fullmatch(domain) else None


def _resinfos(value: str) -> list[list[str]] | None:
    """Die Teile eines Kopfs ``Authentication-Results`` (durch ``;`` getrennt) als Woerter:
    Kommentare fallen weg, ein Wert in Anfuehrungszeichen bleibt ein Wort, auch mit Leerzeichen
    oder ``;``. ``None``, wenn ein Kommentar oder Anfuehrungszeichen nicht endet."""
    parts: list[list[str]] = [[]]
    word: list[str] = []
    depth = 0
    quoted = escaped = False

    def close() -> None:
        if word:
            parts[-1].append("".join(word))
            word.clear()

    for char in value:
        if escaped:
            if not depth:
                word.append(char)
            escaped = False
        elif char == "\\" and (quoted or depth):
            escaped = True
        elif quoted:
            if char == '"':
                quoted = False
            else:
                word.append(char)
        elif depth:
            depth += {"(": 1, ")": -1}.get(char, 0)
        elif char == '"':
            quoted = True
        elif char == "(":
            close()
            depth = 1
        elif char == ";":
            close()
            parts.append([])
        elif char.isspace():
            close()
        else:
            word.append(char)
    if quoted or depth or escaped:
        return None
    close()
    return parts


def _results(value: str) -> tuple[str, list[tuple[str, str, dict[str, str]]]]:
    """``authserv-id`` und je Ergebnis Methode, Ergebnis und seine Eigenschaften (``header.d``
    …), nach RFC 8601: Methode und Ergebnis nur aus dem ersten Wort eines Teils, Eigenschaften
    nur aus demselben Teil, jede einmal. Leer (nichts geprueft) bei kodierten Woertern (RFC 2047
    gilt hier nicht), einem Kopf, der nicht sauber endet, oder einem Teil mit einem anderen
    ``x=y``: Dann hat der Anbieter etwas vom Absender uebernommen, das hier anders zerfiele."""
    if "=?" in value:
        return "", []
    parts = _resinfos(value)
    if not parts or not parts[0]:
        return "", []
    results: list[tuple[str, str, dict[str, str]]] = []
    for words in parts[1:]:
        method, sep, result = words[0].partition("=") if words else ("", "", "")
        if not sep:
            continue  # „none“: keine Pruefung
        properties: dict[str, str] = {}
        for word in words[1:]:
            key, sep, item = word.lower().partition("=")
            if not sep or key in _REASONS:
                continue
            ptype, dot, _ = key.partition(".")
            if not dot or ptype not in _PTYPES or key in properties:
                return "", []
            properties[key] = item
        results.append((method.partition("/")[0].lower(), result.lower(), properties))
    return parts[0][0].lower(), results


def authenticated(message: EmailMessage, authserv_id: str) -> bool:
    """Hat der eigene Mail-Anbieter die Mail als echt von EQS geprueft?

    Nur der oberste Kopf ``Authentication-Results`` zaehlt, und nur, wenn er vom eigenen Anbieter
    stammt (``authserv_id``): Tiefere Koepfe kann der Absender selbst mitschicken. Echt heisst
    DMARC ``pass`` fuer genau den Absender oder DKIM ``pass`` mit einer Domain von EQS; der
    Absender ist in beiden Faellen eine Domain von EQS. Gelesen wird der Kopf wie empfangen,
    ohne Dekodieren; Absender, Betreff und Datum gibt es hoechstens einmal.
    """
    if any(len(_raw_headers(message, name)) > 1 for name in SINGLE_HEADERS):
        return False
    domain = sender_domain(message)
    headers = _raw_headers(message, "Authentication-Results")
    if domain is None or not _in_domains(domain) or not headers or not authserv_id.strip():
        return False
    authserv, results = _results(headers[0])
    if authserv != authserv_id.strip().lower():
        return False
    for method, result, properties in results:
        if result != "pass":
            continue
        if method == "dmarc" and properties.get("header.from") == domain:
            return True
        if method == "dkim":
            signer = properties.get("header.d") or properties.get("header.i", "").rpartition("@")[2]
            if _DOMAIN.fullmatch(signer) and _in_domains(signer):
                return True
    return False


# --- Lesen der Mitteilung ---------------------------------------------------------------------
class _Html(HTMLParser):
    """Text und Links einer HTML-Mail; Skripte und Styles fallen weg."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.text: list[str] = []
        self.links: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "a":
            href = dict(attrs).get("href")
            if href:
                self.links.append(href)
        elif tag in ("br", "p", "div", "tr", "li", "h1", "h2", "h3", "table"):
            self.text.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style") and self._skip:
            self._skip -= 1
        elif tag in ("p", "div", "tr", "td", "li", "h1", "h2", "h3"):
            self.text.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.text.append(data)


def _content(message: EmailMessage) -> tuple[str, list[str]]:
    """Text der Mail (Text vor HTML) und alle Links darin."""
    plain: list[str] = []
    html_text: list[str] = []
    links: list[str] = []
    for part in message.walk():
        if part.is_multipart() or part.get_content_disposition() == "attachment":
            continue
        kind = part.get_content_type()
        if kind not in ("text/plain", "text/html"):
            continue
        try:
            content = str(part.get_content())[:MAX_TEXT]
        except LookupError, ValueError:
            continue
        if kind == "text/plain":
            plain.append(content)
            links.extend(url.rstrip(_URL_TRAILING) for url in _URL.findall(content))
        else:
            parser = _Html()
            parser.feed(content)
            parser.close()
            html_text.append("".join(parser.text))
            links.extend(parser.links)
    text = "\n".join(plain) if plain else "\n".join(html_text)
    return text[:MAX_TEXT], links


def _link(links: Iterable[str]) -> str | None:
    """Der erste Link auf eine Mitteilung bei EQS (``/news/<Art>/<Name>/<uuid>_<Sprache>``), neu
    gebaut aus Host und Pfad: nur https, Host nur aus Buchstaben, Ziffern, Punkt und Bindestrich
    (ein Browser liest ``\\`` als ``/`` und landete sonst auf einem anderen Host als
    ``urlsplit``), ohne Port, Nutzer, Anfrage und Anker (die koennten ein Merkmal des Postfachs
    tragen). Abmelde- und Konto-Links, Watchlist, Startseite und Links ueber einen Umleitungs-
    oder Zaehldienst haben einen anderen Pfad oder Host und zaehlen nicht. Die Schlagzeile im
    Pfad prueft er nicht: „annual-accounts“ ist eine Mitteilung wie jede andere."""
    for link in links:
        url = link.strip()
        if any(char == "\\" or char.isspace() or not char.isprintable() for char in url):
            continue
        parts = urlsplit(url)
        host = parts.hostname or ""
        if parts.scheme.lower() != "https" or parts.netloc.lower() != host:
            continue
        if not _DOMAIN.fullmatch(host) or not _in_domains(host):
            continue
        if _NEWS_PATH.fullmatch(parts.path):
            return f"https://{host}{parts.path}"
    return None


def _prefixed(text: str, *, again: bool = True) -> tuple[NewsKind, str] | None:
    """Art und Rest einer Zeile mit Praefix von EQS; ohne bekannten Praefix oder Rest keine. Steht
    davor etwas anderes mit „EQS“ (der Dienst „EQS News: EQS-Adhoc: …“), zaehlt der Rest."""
    match = _PREFIX.match(text.replace("\r", " ").replace("\n", " "))
    if match is None:
        return None
    kind = EQS_PREFIXES.get(" ".join(match.group(1).lower().split()))
    rest = " ".join(match.group(2).split())
    if kind is None:
        return _prefixed(rest, again=False) if again and rest else None
    return (kind, rest) if rest else None


def _headline(subject: str, text: str) -> tuple[NewsKind, str] | None:
    """Art und Schlagzeile: aus dem Betreff mit Praefix. Sonst wie im Kopf einer Mitteilung: eine
    Zeile mit Praefix („EQS-Ad-hoc: <Firma> / Schlagwort(e): …“, „EQS Stimmrechtsmitteilung:
    <Firma>“), darunter die Schlagzeile; fehlt sie, der Rest der Zeile mit Praefix."""
    found = _prefixed(subject)
    if found is not None:
        return found
    lines = [line for line in (" ".join(raw.split()) for raw in text.splitlines()) if line]
    lines = lines[:HEAD_LINES]
    for index, line in enumerate(lines):
        if not line.upper().startswith(PREFIX_STARTS) or (hit := _prefixed(line)) is None:
            continue
        kind, rest = hit
        below = lines[index + 1] if index + 1 < len(lines) else ""
        # eine Zeile mit Datum („09.12.2026 / 08:15“) oder eigenem Praefix ist keine Schlagzeile
        usable = below and not below[0].isdigit() and not below.upper().startswith(PREFIX_STARTS)
        return kind, below if usable else rest
    return None


def _isins(text: str, kind: NewsKind) -> tuple[str, ...]:
    """Die ISINs hinter ihrem Namen; bei Stimmrechten (nur als Spalte) jede im Text."""
    found = _ISIN.findall(text)
    if not found and kind == "voting_rights":
        found = _ANY_ISIN.findall(text)
    seen: dict[str, None] = {}
    for isin in found:
        if valid_isin(isin):
            seen.setdefault(isin, None)
    return tuple(seen)[:MAX_ISINS]


def _published(message: EmailMessage) -> datetime | None:
    value = message.get("Date")
    if not value:
        return None
    try:
        moment = parsedate_to_datetime(str(value))
    except TypeError, ValueError:
        return None
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def parse_message(data: bytes) -> EmailMessage | None:
    """Die Mail aus den Bytes vom Server (``policy.default`` dekodiert Koepfe und Inhalt)."""
    message = email.message_from_bytes(data, policy=policy.default)
    return message if isinstance(message, EmailMessage) else None


def parse_alert(message: EmailMessage) -> EqsAlert | None:
    """Eine Mitteilung aus einem Alarm von EQS; ohne Art, Schlagzeile, ISIN, Link oder Datum
    keine. Die Pruefung des Absenders macht ``authenticated``."""
    published = _published(message)
    if published is None:
        return None
    text, links = _content(message)
    headline = _headline(str(message.get("Subject") or ""), text)
    url = _link(links)
    if headline is None or url is None:
        return None
    kind, title = headline
    isins = _isins(text, kind)
    if not isins:
        return None
    last = urlsplit(url).path.rstrip("/").rpartition("/")[2]
    # Sprache aus dem Fuss, sonst aus dem Link, sonst Deutsch
    footer = _LANGUAGE.search(text)
    by_link = _LINK_LANGUAGE.search(last)
    language = (EQS_LANGUAGES.get(footer.group(1).lower()) if footer else None) or (
        by_link.group(1) if by_link else "de"
    )
    # Nummer im Fuss (Ad-hoc, News), sonst die Kennung im Link, zuletzt die Message-ID
    news_id = _NEWS_ID.search(text)
    provider_id = (
        f"eqs:{news_id.group(1)}"
        if news_id
        else (f"eqs:{last}" if last else str(message.get("Message-ID") or url))
    )[:MAX_PROVIDER_ID]
    return EqsAlert(kind, title, url, published, isins, language, provider_id)


# --- Quelle ----------------------------------------------------------------------------------
class EqsNews:
    """Quelle ``eqs`` (Port ``NewsProvider``): die Alarme im Postfach seit ``since``, je ISIN der
    gefragten Wertpapiere eine Meldung. Wirft nie; ist das Postfach nicht lesbar, ist der Abruf
    der Quelle gescheitert (Fehler ``*``)."""

    name = "eqs"

    def __init__(
        self,
        access: ImapAccess,
        *,
        connect: Callable[[ImapAccess], ImapConnection] = connect,
    ) -> None:
        self._access = access
        self._connect = connect

    def _read(self, since: datetime) -> tuple[list[bytes], int]:
        connection = self._connect(self._access)
        try:
            connection.login(self._access.user, self._access.password.get_secret_value())
            return read_messages(connection, self._access.folder, since)
        finally:
            with suppress(Exception):
                connection.logout()

    def fetch(self, securities: Sequence[NewsRef], since: datetime) -> NewsBatch:
        try:
            messages, too_large = self._read(since)
        except Exception as error:
            # Ohne Text der Ausnahme: Antworten des Servers koennen den Nutzernamen nennen
            reason = f"Postfach nicht lesbar ({type(error).__name__})"
            log.warning("EQS-Alarme: %s", reason)
            return NewsBatch(errors={"*": reason}, language="de")
        wanted = {ref.isin for ref in securities}
        raw: list[tuple[str, RawNews]] = []
        rejected = unknown = 0
        for data in messages:
            try:
                message = parse_message(data)
                if message is None or not authenticated(message, self._access.authserv_id):
                    rejected += 1
                    continue
                alert = parse_alert(message)
            except Exception:  # eine kaputte Mail kostet nur sie
                alert = None
            if alert is None:
                unknown += 1
                continue
            news = RawNews(
                provider_id=alert.provider_id,
                title=alert.title,
                url=alert.url,
                published_at=alert.published_at,
                source=EQS_SOURCE,
                kind=alert.kind,
                language=alert.language,
                matched_by="disclosure",
            )
            raw.extend((isin, news) for isin in alert.isins if isin in wanted)
        log.info(
            "EQS-Alarme: %d Mails, %d ohne Pruefung als EQS, %d nicht erkannt, %d zu gross, "
            "%d Zuordnungen",
            len(messages),
            rejected,
            unknown,
            too_large,
            len(raw),
        )
        return NewsBatch(raw, {}, asked=len(securities), language="de")
