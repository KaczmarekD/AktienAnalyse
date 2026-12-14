# News zu den Wertpapieren

> **Status:** Spezifikation, Entwurf vom 04.11.2026. Teil der
> [Depot-Spezifikation](README.md), Stufe D6. Quellen:
> [Recherche 11/2026](../../research/2026-11-depot-datenquellen-und-bankzugang.md#news).
> Umgesetzt: yfinance 1.8 (D6.1); Normieren, Abgleich und Speicher in market-data (D6.2,
> `va_market_data.domain.news`, `application.news.collect_news`, `adapters.yahoo.YahooNews`,
> Tabellen `news_fetch_run`, `news_item`, `news_link`, Migration 0034); Abruf im Takt (D6.3,
> `va_web_api.runs.NewsScheduler`, `web.news_request`, Migration 0035, `NewsRequestedHandler`,
> Events `marketdata.news.requested` und `news.collected`); News in portfolio (D6.4,
> `news_view`, `news_read_marker`, Migration 0036, HIN-N01/N02, Event `portfolio.news.matched`,
> RPCs `portfolio.depots.news` und `…news.read`); Endpunkte und Bereich „News“ im Depot (D6.5,
> `NewsPanel`, RPC `portfolio.securities.news`); GDELT als Ersatzquelle (D6.6,
> `adapters.gdelt.GdeltNews`, `name_matches`, `NEWS_GDELT`); die Mail-Alarme von EQS aus einem
> eigenen Postfach (D6.7, `adapters.eqs.EqsNews`, `EQS_IMAP_*`, `EQS_AUTHSERV_ID`). Offen: die
> Abnahme mit echten Mails von EQS und die Anzeige der Unternehmen, die in der Watchlist bei EQS
> fehlen.

## Ziel

Zu jedem Wertpapier in einem Depot oder auf einer Beobachtungsliste zeigt das UI aktuelle
Meldungen. Pflichtmitteilungen der Unternehmen (Ad-hoc, Eigengeschäfte von Führungskräften)
stehen vorn, weil sie kursrelevant sein können. News fließen in Hinweise (HIN-N01, HIN-N02) und in
die Berichte ein.

## Anforderungen

| ID | Prio | Anforderung |
|---|---|---|
| NEWS-01 | Muss | Je Meldung: Schlagzeile, Quelle, Zeitpunkt, Link, Art, Sprache, optional ein Auszug von höchstens 300 Zeichen. **Kein Volltext.** |
| NEWS-02 | Muss | Arten: `adhoc` (Ad-hoc-Mitteilung), `directors_dealings`, `voting_rights` (Stimmrechte), `company` (Unternehmensmeldung), `press` (Presse). |
| NEWS-03 | Muss | Abruf für die Abdeckung (alle Wertpapiere in Depots und Beobachtungslisten), mehrmals am Tag, Standard alle 4 Stunden zwischen 6 und 22 Uhr. |
| NEWS-04 | Muss | Duplikate werden erkannt: gleiche kanonische URL, oder gleiche Schlagzeile, Quelle und Tag. |
| NEWS-05 | Muss | Jede Zuordnung zu einem Wertpapier hat eine Herkunft: von der Quelle genannt (`source_symbol`), aus Pflichtmitteilung (`disclosure`) oder per Namensabgleich (`name`). Namensabgleiche erscheinen im UI gekennzeichnet. |
| NEWS-13 | Muss | Relevanz: Eine Meldung ist **Hauptthema** eines Wertpapiers, wenn die Quelle höchstens zwei Titel nennt oder der Name des Unternehmens in der Schlagzeile steht. Sonst ist sie eine **Erwähnung** (z. B. ein Vergleichsartikel mit acht Titeln). Das UI zeigt Hauptthemen zuerst, Erwähnungen eingeklappt. Berichte und Hinweise nutzen nur Hauptthemen. |
| NEWS-06 | Muss | Fällt eine Quelle aus, laufen die anderen weiter. Der Fehler steht im Log und im Abruflauf. |
| NEWS-07 | Muss | UI: News je Depot und je Wertpapier, Filter nach Art, Quelle und Zeitraum, Markierung „neu seit dem letzten Besuch“. |
| NEWS-08 | Muss | Ein Link „Weitere News suchen“ öffnet eine Google-News-Suche zum Wertpapier im Browser. Das System selbst ruft Google News nicht ab. |
| NEWS-09 | Soll | Pflichtmitteilungen über Mail-Alarme von EQS News: ein eigenes Postfach, das ein Adapter per IMAP nur liest. |
| NEWS-10 | Soll | Ersatzquelle GDELT für Wertpapiere ohne Treffer bei yfinance, mit Sprachfilter Deutsch und Englisch. |
| NEWS-11 | Kann | Finnhub für US-Titel (kostenloser API-Schlüssel in der `.env`). |
| NEWS-12 | Kann | Zusammenfassung oder Einordnung durch ein Sprachmodell. Braucht ein eigenes ADR, wie die LLM-Lesehilfe unter „Danach“ in der Roadmap. |

## Quellen

| Quelle | Rolle | Voraussetzung |
|---|---|---|
| yfinance `get_news` | erste Quelle für Aktien mit Listing | Upgrade auf yfinance ≥ 1.8. 1.7 nutzt einen Endpunkt, den Yahoo laut Code von 1.8 abgeschaltet hat. Live geprüft am 06.11.2026: 10 Meldungen je Titel, nur englisch, mit Locale `de-DE` keine, für ETFs keine. Jede Meldung nennt ihre Titel in `finance.stockTickers`, SAP dort als US-Symbol `SAP`: Die Zuordnung geht über alle Listings der ISIN. |
| EQS-Mail-Alarme per IMAP | Pflichtmitteilungen deutscher Emittenten | eigenes Postfach; die Watchlist bei EQS pflegt der Admin von Hand, das UI zeigt die fehlenden Unternehmen |
| GDELT DOC 2.0 | Ersatz, Abgleich über den Namen; einzige freie Quelle für deutschsprachige Presse | höchstens eine Anfrage je 5 s, Quellenangabe |
| Finnhub | US-Titel | API-Schlüssel |

Ausgeschlossen: Google-News-RSS im Abruf (robots.txt und Bedingungen verbieten es), NewsAPI
(Free Tier nur für Entwicklung), Bundesanzeiger-Scraping.

Jede Quelle ist ein Adapter hinter dem Port `NewsProvider` in market-data. market-data bleibt der
einzige Service, der Marktdaten von außen holt.

**Umgesetzt (02.12.2026, D6.6):** GDELT DOC 2.0 (`GdeltNews`) ist Ersatzquelle: `collect_news`
fragt sie nur nach Aktien, zu denen yfinance im selben Abruf nichts geliefert hat. Je Aktie eine
Anfrage mit dem Namen in Anführungszeichen und `(sourcelang:german OR sourcelang:english)`, ab
`since`, höchstens 25 Artikel, 6 s Pause dazwischen, höchstens 10 Minuten je Abruf. GDELT sucht
im ganzen Text, die Antwort nennt aber nur Schlagzeile, Domain, Zeitpunkt und Sprache; zugeordnet
wird deshalb nur, wenn die Schlagzeile das Unternehmen nennt (`name_matches`, `matched_by =
name`, `confidence` 0,5, Hauptthema). Ein Name mit höchstens drei Zeichen oder ein allgemeines
Wort (`GENERIC_NAMES`, etwa „Continental“) zählt nur mit Rechtsform, als Kürzel genau so
geschrieben („SAP“, nicht „sap“) oder über die ISIN; ein Bindestrich daneben ist eine Wortgrenze
(„SAP-Aktie“), „SAPPI“ trifft nicht. Quellenangabe: als Quelle steht die Domain mit „(GDELT)“.
Die Live-Prüfung zeigte eine strenge Drosselung (HTTP 429 mit Text, auch nach 20 s Pause noch):
Ein 429 beendet den Abruf, die übrigen Aktien stehen als Fehler im Abruflauf, der nächste Termin
versucht es wieder. `NEWS_GDELT=false` schaltet die Quelle ab.

**Umgesetzt (09.12.2026, D6.7):** Die Mail-Alarme von EQS News (`EqsNews`, Quelle `eqs`, Herkunft
„EQS News“) stehen zwischen yfinance und GDELT, nur mit Zugang: `EQS_IMAP_HOST`,
`EQS_IMAP_USER`, `EQS_IMAP_PASSWORD` und `EQS_AUTHSERV_ID`, alle vier oder keiner (sonst startet
market-data nicht), dazu `EQS_IMAP_PORT` (993) und `EQS_IMAP_FOLDER` (`INBOX`). Einrichten:
[betrieb-synology.md](../betrieb-synology.md#postfach-der-eqs-alarme-optional-seit-d67).

- **Nur lesen:** IMAP über TLS mit Prüfung von Zertifikat und Namen. `ReadOnlyImap` schickt nur
  CAPABILITY, LOGIN, EXAMINE, SEARCH, FETCH (nur `RFC822.SIZE` und `BODY.PEEK[]`), NOOP und
  LOGOUT, alles andere endet vor dem Senden mit `ForbiddenCommand`. Kein Flag, kein Verschieben,
  kein Löschen. Gelesen werden die Mails ab einem Tag vor `since`, höchstens die 500 jüngsten,
  keine über 1 MB.
- **Nur echte Mails von EQS:** Es zählt nur der oberste Kopf `Authentication-Results` und nur,
  wenn er vom eigenen Mail-Anbieter stammt (`EQS_AUTHSERV_ID`); tiefere Köpfe kann jeder
  Absender mitschicken. Er muss DMARC `pass` für genau die Absender-Domain oder DKIM `pass` für
  eine Domain von EQS melden (`eqs-news.com`, `eqs.com`, mit Subdomains), und der Absender (genau
  einer) hat eine Domain von EQS. Gelesen werden die Köpfe wie empfangen: `policy.default`
  dekodierte Wörter nach RFC 2047 auch in Werten, die der Anbieter vom Absender übernimmt
  (`smtp.mailfrom`), und machte daraus ein `dkim=pass` (Security-Review). Ein `=?` verwirft den
  Kopf. Nach RFC 8601 zählen Methode und Ergebnis nur als erstes Wort eines Teils, Eigenschaften
  (`header.d` …) nur in ihrem Teil und je einmal; Kommentare fallen weg, ein Wert in
  Anführungszeichen bleibt ein Wort. Ein anderes `x=y` als `reason` und `action` oder ein Kopf,
  der nicht sauber endet, gilt als nicht geprüft. Absender, Sender, Betreff und Datum gibt es
  höchstens einmal (DKIM prüft bei doppelten Köpfen den letzten, `email` liest den ersten).
- **Mitteilung:** Die Art kommt aus dem Präfix im Betreff oder im Kopf des Texts (`EQS-Adhoc`
  und `EQS-Ad-hoc` → `adhoc`, `EQS-DD` → `directors_dealings`, `EQS-PVR` und „EQS
  Stimmrechtsmitteilung“ → `voting_rights`, `EQS-News`, `-AFR`, `-HV`, `-CMS` und `-WpÜG` →
  `company`). Ohne Präfix im Betreff gilt der Kopf einer Mitteilung: die Zeile mit Präfix,
  darunter die Schlagzeile. Die ISIN steht hinter „ISIN“ (Fuß von Ad-hoc und News, Tabelle der
  Eigengeschäfte); Stimmrechtsmitteilungen nennen sie nur als Spalte, dort zählt jede ISIN im
  Text. Nur ISINs mit gültiger Prüfziffer, höchstens fünf. Der Link geht nur per https auf
  `/news/<Art>/<Name>/<Kennung>` einer Domain von EQS und wird aus Host und Pfad neu gebaut (ohne
  Port, Nutzer, Anfrage und Anker); ein Host mit Backslash zählt nicht, ein Browser läse ihn als
  `/` und öffnete einen anderen Host. Abmelde-, Konto- und Watchlist-Links haben einen anderen
  Pfad; die Schlagzeile im Pfad prüft er nicht („annual-accounts“). Die Sprache kommt aus dem
  Fuß, sonst aus dem Link (`_de`, `_en`); die Kennung ist die EQS News ID, sonst das Ende des
  Links. Ohne Art, Schlagzeile, ISIN, Link oder Datum keine Meldung.
- **Zuordnung** nur zu den gefragten ISINs: `matched_by = disclosure`, Hauptthema, Konfidenz 1,0.
  Gespeichert werden Schlagzeile, Link, Art, Zeitpunkt (Kopf `Date`) und Sprache, kein Auszug.
  Duplikate über den Link oder, statt der Schlagzeile, die Kennung: Jede Stimmrechtsmitteilung
  einer Gesellschaft hat dieselbe Schlagzeile.
- **Im Log** nur Anzahlen (Mails, ohne Prüfung als EQS, nicht erkannt, zu groß, Zuordnungen).
  Ist das Postfach nicht lesbar, steht im Abruflauf nur der Typ der Ausnahme („Postfach nicht
  lesbar (…)“), nie Nutzer, Passwort oder Antwort des Servers; der Abruf der Quelle ist dann
  `failed`, die anderen liefern.
- **Grenzen:** Wie EQS die Alarm-Mails baut, ist nicht dokumentiert (Recherche 09.12.2026):
  Absender (laut Datenschutzhinweis versendet EQS über HubSpot), Betreff, Volltext oder nur
  Schlagzeile und Link, Links direkt oder über einen Zähldienst. Die Tests nutzen ausgedachte
  Mails nach dem Aufbau der veröffentlichten Mitteilungen. Läuft der Link über einen Zähldienst,
  erkennt der Adapter keine Meldung (Log: „nicht erkannt“); dann `_link` anpassen. Nur der
  oberste Kopf `Authentication-Results` zählt: Ein Anbieter, der je Prüfung einen eigenen Kopf
  schreibt (SPF oben, DKIM darunter), oder Microsoft 365 (ohne authserv-id) bestätigt so keine
  Mail (Log: „ohne Prüfung als EQS“). Weitere Köpfe derselben Kennung zu lesen, ginge nur,
  wenn der Anbieter fremde Köpfe mit seiner Kennung entfernt (RFC 8601 erlaubt es, verlangt es
  nicht). Das Impressum
  von eqs.com untersagt Text- und Data-Mining ohne Zustimmung; der Adapter liest nur die eigenen
  Alarme und speichert keinen Text der Mitteilung.

```python
class NewsProvider(Protocol):
    name: str
    def fetch(self, securities: Sequence[SecurityRef], since: datetime) -> NewsBatch: ...
    # wirft nie; Fehler je Wertpapier stehen in NewsBatch.errors
```

## Ablauf

```
web-api Scheduler (WEB_API_NEWS_SCHEDULE) ─ va.marketdata.news.requested ─► market-data
market-data: je Quelle abrufen, normieren, Duplikate erkennen, speichern
market-data ─ va.marketdata.news.collected {items[] mit Zuordnungen} ─► portfolio
portfolio: lokale Kopie für betroffene Wertpapiere, Hinweise HIN-N01/N02 prüfen
portfolio ─ va.portfolio.news.matched {depot_id, count, adhoc} ─► web-api ─WS user:<id>─► Browser
```

- `news.collected` trägt nur Daten über Wertpapiere, nichts über Nutzer. Es darf im Stream
  `VA_EVENTS` liegen.
- portfolio hält eine Kopie nur der Meldungen, die ein gehaltenes Wertpapier betreffen
  (`portfolio.news_view`), für Hinweise, Berichte und das UI.
- Der Abruf läuft unabhängig vom Wochenlauf. Er nutzt keinen Run in `batch.run`, nur einen
  eigenen Abruflauf (`market_data.news_fetch_run`).

**Umgesetzt (28.11.2026, D6.3):** Der Takt ist `0 6-22/4 * * *` in `Europe/Berlin`;
`web.news_request` hält jeden Termin einmal fest, auch über einen Neustart. Ein Termin, der älter
als vier Stunden ist, verfällt (`max_age`), der nächste holt dasselbe. market-data fragt die
letzten 7 Tage (`NEWS_LOOKBACK`) und meldet nur Meldungen mit neuen Zuordnungen, je Event
höchstens 100, ohne Neues kein Event. `news.collected` trägt je Meldung nur die in diesem Abruf
neuen Zuordnungen und den Status je Quelle. Lokal und im E2E-Stack ist der Takt aus.
Der Abruf von Yahoo dauert höchstens 10 Minuten (`NEWS_BUDGET`), der Rest zählt als Fehler: Der
Consumer `market-data` ist derselbe wie im Wochenlauf und arbeitet ein Event nach dem anderen ab.
Grenze: Fällt market-data zwischen dem Speichern und der Outbox aus, findet die erneute Zustellung
nichts Neues mehr, portfolio erfährt diese Meldungen dann nicht. Das Fenster ist kurz; D6.4 prüft,
ob portfolio die Meldungen seiner Wertpapiere beim Start nachfragt.

## Datenmodell

| Tabelle | Schema | Inhalt | Schreibweise |
|---|---|---|---|
| `news_fetch_run` | `market_data` | id, provider, started_at, finished_at, status (`success`, `partial`, `failed`), item_count und link_count (neue Zeilen), error_count, errors (ISIN und Meldung) | anfügen, mit Ende und Ergebnis in einem Schritt wie `price_run` (seit D6.2) |
| `news_item` | `market_data` | id, provider, provider_id, url (kanonisch), url_hash (eindeutig), dedupe_key (eindeutig: Schlagzeile, Quelle, Tag), title, snippet (höchstens 300 Zeichen, Prüfung in der Datenbank), published_at, fetched_at, source, language, kind, news_fetch_run_id | anfügen (seit D6.2) |
| `news_link` | `market_data` | news_id, isin, matched_by, relevance (`main`, `mention`), confidence, news_fetch_run_id; eindeutig je Meldung, ISIN und Herkunft | anfügen (seit D6.2) |
| `news_view` | `portfolio` | news_id, isin, title, url, source, published_at, kind, language, snippet, matched_by, relevance, confidence, received_at; eindeutig je Meldung, ISIN und Herkunft | anfügen (seit D6.4) |
| `news_read_marker` | `portfolio` | user_id, depot_id, read_until, at | anfügen, gültig ist die jüngste Zeile je Nutzer und Depot (seit D6.4) |

Mengen: bei 200 Wertpapieren und etwa 5 Meldungen pro Tag rund 1.000 Zeilen am Tag, weniger als
200 MB im Jahr. Gelöscht wird nichts.

**Umgesetzt (28.11.2026, D6.2):** Abweichend vom Entwurf schließt kein UPDATE den Abruflauf ab,
er entsteht mit Ende und Ergebnis in einem Schritt: Was neu ist, prüft der Speicher vorher, dann
kommen Lauf, Meldungen und Zuordnungen in einer Transaktion. Gefragt werden nur Aktien
(`query_symbol` aus der Abdeckung), Yahoo hat für ETFs keine Meldungen. Zugeordnet wird nur über
Symbole, die die Quelle nennt, und über das gefragte Wertpapier; ein Symbol ohne Börsenendung
(`SAP`) wird nicht abgeleitet, sonst träfe `ALV` (Autoliv) die Allianz. Eine Zuordnung nur, weil
das Wertpapier gefragt war, zählt mit `confidence` 0,5. Hauptthema ist eine Meldung, wenn der Name
in der Schlagzeile steht, wenn die Quelle das Wertpapier unter höchstens zwei verschiedenen Titeln
nennt (Yahoo nennt manche doppelt) oder wenn sie gar keinen Titel nennt; nennt sie nur andere,
ist es eine Erwähnung. Arten aus yfinance: `company` für die Verbreiter von
Unternehmensmeldungen (`NEWS_COMPANY_WIRES`), sonst `press`; Sprache `en`.

**Umgesetzt (28.11.2026, D6.4):** portfolio kopiert nur Zuordnungen zu ISINs aus den neuesten
Depotständen aktiver Depots und Beobachtungslisten; eine Zuordnung, die schon da ist, zählt nicht
als neu (Wiederholung nach einem Absturz). Je aktivem Depot mit Neuem geht
`portfolio.news.matched` mit der Zahl neuer Meldungen und der Ad-hoc-Mitteilungen als Hauptthema
an den Besitzer, ohne Schlagzeilen oder ISINs. Danach rechnen alle aktiven Depots neu, aber nur,
wenn eine neue Meldung einen Hinweis ändern kann (Ad-hoc oder Eigengeschäfte als Hauptthema).
HIN-N01 und HIN-N02 geben je Meldung der Art im Zeitraum (`n01_days`, `n02_days`) einen Hinweis,
Gegenstand `<ISIN>@<news_id>`: Eine neue Meldung ist ein neuer Hinweis, auch wenn zugleich eine
alte aus dem Zeitraum fällt, und jede wird einzeln zur Kenntnis genommen. yfinance liefert nur
`company` und `press`; Ad-hoc und Eigengeschäfte kommen seit D6.7 aus den Alarmen von EQS. Links
gelten nur mit `http` oder `https` (market-data verwirft andere, portfolio auch, der Contract
`DepotNewsItemV1` prüft es), seit D6.7 in market-data nur mit Host und ohne Backslash, Leer- oder
Steuerzeichen (`domain.news.web_url`). „Neu seit dem letzten Besuch“ misst den Eingang in portfolio,
nicht die Veröffentlichung; die Marke liegt nie in der Zukunft und gilt auch für archivierte
Depots.

## API

| Methode und Pfad | Zweck |
|---|---|
| `GET /api/v1/depots/{id}/news?kind=&since=&limit=` | News zu den Positionen eines Depots |
| `GET /api/v1/securities/{isin}/news` | News zu einem Wertpapier (nur wenn es in einem eigenen Depot steht) |
| `POST /api/v1/depots/{id}/news/read` | Marke „gelesen bis“ setzen |

**Umgesetzt (29.11.2026, D6.5):** wie oben, dazu `isin` als Filter je Depot; `kind` mehrfach
(`?kind=adhoc&kind=press`), `limit` höchstens 100. Ein Wertpapier, das nicht im Depot steht, ist
404, ebenso `GET /securities/{isin}/news` ohne eigenes aktives Depot mit diesem Wertpapier (RPC
`portfolio.securities.news`, „neu“ gegen die jüngste Marke dieser Depots). Ohne lesbare Kopien
503. Der Bereich „News“ im Depot (auch in Beobachtungslisten, `NewsPanel`): Hauptthemen zuerst,
Erwähnungen eingeklappt, Filter nach Art, Wertpapier und Zeitraum (beim Server) und Quelle (in
der Liste), „neu seit dem letzten Besuch“; nach dem ersten Laden setzt die Ansicht die Marke auf
jetzt. Namensabgleiche tragen „Namensabgleich“. Links öffnen in einem neuen Tab mit
`noopener noreferrer nofollow`; „Weitere News suchen“ öffnet die Suche von Google News zum
gewählten Wertpapier, der Server ruft sie nie ab. Schlagzeile und Auszug tragen die Sprache der
Meldung (`lang`).

## Tests und Abnahme

- Normieren: Fixtures je Quelle (gespeicherte Antworten von yfinance, GDELT; für EQS
  ausgedachte Mails nach dem Aufbau der Mitteilungen, `test_news_eqs.py`),
  Auszug auf 300 Zeichen gekürzt, Art richtig erkannt.
- Duplikate: dieselbe Meldung aus zwei Quellen ergibt eine Zeile mit zwei Zuordnungen.
- Namensabgleich: „SAP“ trifft nicht „SAPPI“, Titel mit kurzen oder allgemeinen Namen brauchen
  Börsenkürzel oder ISIN im Text.
- Relevanz (NEWS-13): Fixtures mit den Mustern aus der Live-Prüfung, z. B. „DocuSign vs.
  Monday.com“ mit acht Tickern ist für SAP eine Erwähnung, „SAP Stocks Rise 4.1% …“ ein
  Hauptthema.
- Ausfall einer Quelle: die anderen liefern, der Lauf endet mit Status `partial`.
- Kein Volltext in der Datenbank (Test prüft die Länge von `snippet`).
- Adapter von yfinance werden wie heute nicht gemockt. Getestet werden Normieren und Abgleich in
  `domain/`.
