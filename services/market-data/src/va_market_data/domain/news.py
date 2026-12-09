"""News zu den Wertpapieren (D6.2, NEWS-01, 02, 04, 05, 13; docs/architecture/depot/news.md).

Reine Funktionen ohne Ein- und Ausgabe:

- ``normalize``: eine Meldung einer Quelle (``RawNews``, ohne deren Feldnamen) als ``NewsItem``
  mit ihren Zuordnungen. **Kein Volltext:** Auszug hoechstens ``MAX_SNIPPET`` Zeichen, ohne HTML
  (§ 87g UrhG, siehe Recherche 11/2026).
- Duplikate (NEWS-04): gleiche kanonische URL (``url_hash``) oder gleiche Schlagzeile, Quelle und
  Tag (``dedupe_key``, bei Pflichtmitteilungen ihre Kennung statt der Schlagzeile); ``merge``
  fasst sie zusammen, die Zuordnungen beider bleiben.
- Zuordnung (NEWS-05) ueber alle bekannten Symbole der Wertpapiere: das gefragte Wertpapier und
  jedes andere der Abdeckung, das die Quelle nennt (``source_symbol``). Hat die Quelle das gefragte
  Wertpapier nicht genannt, zaehlt die Zuordnung weniger (``confidence``).
- Relevanz (NEWS-13): Hauptthema bei hoechstens ``MAIN_TOPIC_TICKERS`` verschiedenen Titeln oder
  dem Namen des Unternehmens in der Schlagzeile, sonst Erwaehnung. Ein Symbol, das die Quelle
  doppelt nennt, zaehlt einmal (Live-Pruefung 28.11.2026).
- Namensabgleich (D6.6, NEWS-05, 10): fuer Quellen ohne Symbole (GDELT) ``name_matches`` ueber
  die Schlagzeile. Kurze (hoechstens ``SHORT_NAME`` Zeichen) oder allgemeine Namen
  (``GENERIC_NAMES``) brauchen ihr Kuerzel genau so geschrieben, den vollen Namen mit Rechtsform
  oder die ISIN.
"""

from __future__ import annotations

import hashlib
import html
import re
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

NewsKind = Literal["adhoc", "directors_dealings", "voting_rights", "company", "press"]
MatchedBy = Literal["source_symbol", "disclosure", "name"]
Relevance = Literal["main", "mention"]

NEWS_KINDS: tuple[NewsKind, ...] = (
    "adhoc",
    "directors_dealings",
    "voting_rights",
    "company",
    "press",
)
MATCHED_BY: tuple[MatchedBy, ...] = ("source_symbol", "disclosure", "name")
RELEVANCES: tuple[Relevance, ...] = ("main", "mention")

MAX_SNIPPET = 300  # Zeichen Auszug, kein Volltext (NEWS-01)
MAX_TITLE = 500
# D6.4: nur Links ins Web; ``javascript:`` oder ``data:`` aus einer Quelle kaemen sonst bis ins UI
WEB_SCHEMES = ("http", "https")
MAIN_TOPIC_TICKERS = 2  # NEWS-13
# Zuordnung, ohne dass die Quelle das gefragte Wertpapier nennt (nur weil es gefragt war, oder
# per Namensabgleich)
UNTAGGED_CONFIDENCE = 0.5
# D6.6: Namen bis zu dieser Laenge (ohne Rechtsform) treffen allein zu leicht anderes („SAP“)
SHORT_NAME = 3
# D6.6: Namen, die auch gewoehnliche Woerter sind; allein treffen sie zu leicht anderes
GENERIC_NAMES = frozenset(
    {
        "continental",
        "deutsche",
        "general",
        "global",
        "international",
        "national",
        "standard",
        "union",
        "united",
    }
)
# Query-Parameter, die nur Klicks verfolgen; ohne sie ist eine URL dieselbe Meldung
TRACKING_PREFIXES = ("utm_", "guce", "guccounter", "ncid", "soc_", "yptr", "fbclid", "gclid")
# Rechtsformen am Ende eines Namens; ohne sie steht das Unternehmen in der Schlagzeile
LEGAL_FORMS = (
    "se",
    "ag",
    "kgaa",
    "ag & co. kgaa",
    "gmbh",
    "nv",
    "n.v.",
    "sa",
    "s.a.",
    "plc",
    "inc",
    "inc.",
    "corp",
    "corp.",
    "corporation",
    "ltd",
    "ltd.",
    "holding",
    "group",
)

_TAGS = re.compile(r"<[^>]+>")
_SPACE = re.compile(r"\s+")
_BEFORE_PUNCTUATION = re.compile(r"\s+([.,;:!?])")


@dataclass(frozen=True)
class NewsRef:
    """Ein Wertpapier der Abdeckung fuer Abruf und Zuordnung.

    ``symbols``: alle bekannten Symbole (Listings, Abdeckung); ``query_symbol``: damit fragt die
    Quelle (``None``: nicht abfragbar).
    """

    isin: str
    name: str | None
    symbols: frozenset[str]
    query_symbol: str | None
    asset_class: str


@dataclass(frozen=True)
class RawNews:
    """Eine Meldung, wie ein Adapter sie aus seiner Quelle liest, ohne deren Feldnamen."""

    provider_id: str
    title: str
    url: str
    published_at: datetime
    source: str | None  # Anbieter der Meldung, etwa ein Portal oder ein Verbreiter
    summary: str | None = None
    tickers: tuple[str, ...] = ()  # die Titel, die die Quelle nennt
    kind: NewsKind = "press"
    # D6.6: Sprache dieser Meldung, ohne die des Abrufs; Herkunft der Zuordnung zum gefragten
    # Wertpapier, wenn die Quelle es nicht nennt (GDELT: per Namensabgleich)
    language: str | None = None
    matched_by: MatchedBy = "source_symbol"


@dataclass(frozen=True)
class NewsItem:
    provider: str
    provider_id: str
    url: str
    url_hash: str
    dedupe_key: str
    title: str
    snippet: str | None
    published_at: datetime
    fetched_at: datetime
    source: str
    language: str
    kind: NewsKind


@dataclass(frozen=True)
class NewsLink:
    isin: str
    matched_by: MatchedBy
    relevance: Relevance
    confidence: float


@dataclass(frozen=True)
class NewsEntry:
    item: NewsItem
    links: tuple[NewsLink, ...]


def web_url(url: str) -> bool:
    """Ein Link ins Web: http oder https mit Host, ohne Backslash, Leer- oder Steuerzeichen. Einen
    Backslash liest ein Browser als ``/`` und oeffnet dann einen anderen Host als ``urlsplit``
    hier sieht (``https://evil.example\\www.example.com/``)."""
    if any(char == "\\" or char.isspace() or not char.isprintable() for char in url):
        return False
    parts = urlsplit(url)
    return parts.scheme.lower() in WEB_SCHEMES and bool(parts.hostname)


def canonical_url(url: str) -> str:
    """Schema und Host klein, ohne Fragment, Tracking-Parameter und Schluss-Schraegstrich."""
    parts = urlsplit(url.strip())
    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if not key.lower().startswith(TRACKING_PREFIXES)
    ]
    path = parts.path.rstrip("/") or "/"
    return urlunsplit(
        (parts.scheme.lower(), parts.netloc.lower(), path, urlencode(query), "")
    ).removesuffix("/")


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def url_hash(url: str) -> str:
    return _sha256(canonical_url(url))


def _plain(text: str) -> str:
    return _SPACE.sub(" ", text).strip()


def dedupe_key(title: str, source: str, published_at: datetime) -> str:
    """Schlagzeile, Quelle und Tag, ohne Gross- und Kleinschreibung und doppelte Leerzeichen."""
    day = published_at.date().isoformat()
    return _sha256(f"{_plain(title).casefold()}|{_plain(source).casefold()}|{day}")


def snippet(text: str | None) -> str | None:
    """Auszug ohne HTML, hoechstens ``MAX_SNIPPET`` Zeichen, gekuerzt an einer Wortgrenze."""
    if text is None:
        return None
    # Tags als Leerzeichen, damit Woerter nicht zusammenkleben; vor Satzzeichen keines. \s faengt
    # auch das geschuetzte Leerzeichen aus &nbsp;
    plain = _BEFORE_PUNCTUATION.sub(r"\1", _plain(html.unescape(_TAGS.sub(" ", text))))
    if not plain:
        return None
    if len(plain) <= MAX_SNIPPET:
        return plain
    cut = plain[: MAX_SNIPPET - 1]
    if " " in cut:
        cut = cut[: cut.rindex(" ")]
    return f"{cut.rstrip(' ,;:')}…"


def company_name(name: str) -> str:
    """Der Name ohne Rechtsform am Ende („SAP SE“ → „SAP“)."""
    words = _plain(name)
    changed = True
    while changed:
        changed = False
        for form in sorted(LEGAL_FORMS, key=len, reverse=True):
            if words.casefold().endswith(f" {form}"):
                words = words[: -len(form) - 1].rstrip(" ,")
                changed = True
                break
    return words


def name_in_title(name: str | None, title: str) -> bool:
    """Steht der Name als ganzes Wort in der Schlagzeile? „SAP“ trifft nicht „SAPPI“."""
    if not name:
        return False
    plain = company_name(name)
    if len(plain) < 2:
        return False
    pattern = rf"(?<![\w-]){re.escape(plain)}(?![\w-])"
    return re.search(pattern, title, flags=re.IGNORECASE) is not None


def _whole_word(term: str, text: str, *, case: bool) -> bool:
    """Als ganzes Wort; ein Bindestrich daneben zaehlt als Grenze („SAP-Aktie“, nicht „SAPPI“)."""
    pattern = rf"(?<!\w){re.escape(term)}(?!\w)"
    return re.search(pattern, text, flags=0 if case else re.IGNORECASE) is not None


def name_matches(ref: NewsRef, title: str) -> bool:
    """D6.6: Meint die Schlagzeile dieses Wertpapier? Ueber Namen, Kuerzel oder ISIN.

    Ein gewoehnlicher Name genuegt als ganzes Wort. Ein kurzer oder allgemeiner Name zaehlt nur
    mit Rechtsform („Continental AG“), als Kuerzel genau so geschrieben („SAP“, nicht „sap“) oder
    ueber die ISIN.
    """
    if ref.isin in title:
        return True
    if not ref.name:
        return False
    plain = company_name(ref.name)
    if len(plain) < 2:
        return False
    if len(plain) > SHORT_NAME and plain.casefold() not in GENERIC_NAMES:
        return _whole_word(plain, title, case=False)
    if plain != _plain(ref.name) and _whole_word(_plain(ref.name), title, case=False):
        return True
    bases = {symbol.split(".")[0] for symbol in ref.symbols} | {plain.upper()}
    return any(len(base) >= 2 and _whole_word(base, title, case=True) for base in bases)


def _relevance(ref: NewsRef, title: str, tickers: Collection[str]) -> Relevance:
    """Hauptthema: der Name in der Schlagzeile, oder die Quelle nennt das Wertpapier unter
    hoechstens zwei Titeln, oder sie nennt gar keine (dann bleibt nur das gefragte)."""
    named = set(tickers)
    if name_in_title(ref.name, title) or not named:
        return "main"
    if ref.symbols & named and len(named) <= MAIN_TOPIC_TICKERS:
        return "main"
    return "mention"


def normalize(
    raw: RawNews,
    *,
    provider: str,
    query: NewsRef,
    refs: Sequence[NewsRef],
    fetched_at: datetime,
    language: str = "en",
) -> NewsEntry | None:
    """Eine Meldung mit ihren Zuordnungen; ohne Schlagzeile oder Link ins Web (http, https) keine."""
    title = _plain(raw.title)[:MAX_TITLE]
    url = raw.url.strip()
    if not title or not web_url(url):
        return None
    source = _plain(raw.source or "") or provider
    item = NewsItem(
        provider=provider,
        provider_id=raw.provider_id,
        url=canonical_url(url),
        url_hash=url_hash(url),
        # D6.7: Pflichtmitteilungen tragen oft dieselbe Schlagzeile (jede Stimmrechtsmitteilung
        # einer Gesellschaft); sie unterscheidet nur ihre Kennung bei der Quelle
        dedupe_key=dedupe_key(
            f"{provider}:{raw.provider_id}" if raw.matched_by == "disclosure" else title,
            source,
            raw.published_at,
        ),
        title=title,
        snippet=snippet(raw.summary),
        published_at=raw.published_at,
        fetched_at=fetched_at,
        source=source,
        language=raw.language or language,
        kind=raw.kind,
    )
    tickers = set(raw.tickers)
    links: dict[str, NewsLink] = {}
    for ref in (query, *refs):
        tagged = bool(ref.symbols & tickers)
        if ref is not query and not tagged:
            continue
        links.setdefault(
            ref.isin,
            NewsLink(
                isin=ref.isin,
                matched_by="source_symbol" if tagged else raw.matched_by,
                relevance=_relevance(ref, title, tickers),
                # D6.7: Eine Pflichtmitteilung nennt die ISIN selbst
                confidence=1.0 if tagged or raw.matched_by == "disclosure" else UNTAGGED_CONFIDENCE,
            ),
        )
    return NewsEntry(item, tuple(links.values()))


def _better(a: NewsLink, b: NewsLink) -> NewsLink:
    """Von zwei Zuordnungen derselben ISIN und Herkunft die staerkere."""
    relevance: Relevance = "main" if "main" in (a.relevance, b.relevance) else "mention"
    return replace(a, relevance=relevance, confidence=max(a.confidence, b.confidence))


def merge(entries: Iterable[NewsEntry]) -> list[NewsEntry]:
    """Duplikate (gleiche URL oder Schlagzeile, Quelle und Tag) als eine Meldung, mit allen
    Zuordnungen; die erste Fassung der Meldung bleibt, Reihenfolge wie in der Eingabe."""
    merged: list[NewsEntry] = []
    seen: dict[str, int] = {}
    for entry in entries:
        index = seen.get(entry.item.url_hash, seen.get(entry.item.dedupe_key))
        if index is None:
            seen[entry.item.url_hash] = seen[entry.item.dedupe_key] = len(merged)
            merged.append(entry)
            continue
        known = merged[index]
        links = {(link.isin, link.matched_by): link for link in known.links}
        for link in entry.links:
            key = (link.isin, link.matched_by)
            links[key] = _better(links[key], link) if key in links else link
        merged[index] = NewsEntry(known.item, tuple(links.values()))
        seen.setdefault(entry.item.url_hash, index)
        seen.setdefault(entry.item.dedupe_key, index)
    return merged
