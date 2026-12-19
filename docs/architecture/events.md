# Event-Architektur

> **Status:** Umgesetzt: ab Phase 1 mit einem Bus im Prozess, seit Phase 4 über NATS, seit P5.4
> der Standard auf der NAS, siehe [Roadmap](roadmap.md). Entscheidung:
> [ADR-0002](../adr/0002-nats-jetstream-und-faststream.md).
> Seit P4.1 (01.11.2026) gibt es den NATS-Dienst und die Provisionierung von Stream und Consumern
> (`va_platform.nats`), seit P4.2 Outbox und Inbox (`va_platform.messaging`). Seit P4.3 kann der
> Batch die Kette über NATS laufen lassen (`EVENT_BUS=nats`, `va_platform.nats.NatsBus`).
> Standard bleibt der Bus im Prozess. Seit P4.3b hängt jeder Service über einen `ReliableBus` mit
> Inbox und Outbox am Bus (siehe unten).

## Grundprinzipien

- **Choreografie statt zentraler Steuerung.** Die Pipeline ist linear und muss nichts
  rückgängig machen. Jeder Service reagiert auf das Event der vorherigen Stufe. Den Überblick
  behält das web-api über den Run-Status.
- **Daten reisen im Event mit (Event-carried State Transfer).** `marketdata.snapshot.completed`
  enthält alle 90 Fundamentaldaten-Datensätze. Das sind grob 80–100 KB, NATS erlaubt
  standardmäßig 1 MB. Kein Service liest die Tabellen eines anderen.
- **Mindestens einmal zugestellt, idempotent verarbeitet.** Beim Sender sorgt eine Outbox dafür,
  beim Empfänger eine Inbox (siehe unten).
- **Eine Transport-Schnittstelle, zwei Implementierungen.** In Phase 1 läuft derselbe Code mit
  einem Bus im Prozess, ab Phase 4 mit NATS. Handler und Contracts ändern sich dabei nicht.

## Ablauf eines Runs

```
Scheduler / UI ─ POST /api/v1/runs ───────────────► web-api
web-api        ─ screening.run.requested ─────────► market-data
market-data    ─ marketdata.fetch.progressed ⁽¹⁾ ─► web-api ─WS─► Browser (57/90)
market-data    ─ marketdata.snapshot.completed ───► scoring, web-api
scoring        ─ scoring.run.completed ───────────► notification, web-api ─WS─► Browser
notification   ─ notification.report.sent ────────► web-api ─WS─► Browser
jede Stufe     ─ screening.run.failed ────────────► notification (Fehlermail, HC /fail), web-api
```

⁽¹⁾ Flüchtig über Core-NATS. Geht eine Fortschrittsmeldung verloren, ist das egal, weil das
web-api den Run-Status ohnehin selbst führt.

Bis Phase 4 läuft die Kette im Batch-Prozess über `va_platform.bus.InProcessBus` (P1.8):
`src/main.py` übernimmt die Rolle des web-api (Run anlegen, `screening.run.requested`
senden, Ergebnis über den `RunTracker` festhalten), der Trigger ist immer `scheduled`.
Im Prozess gilt `max_deliver=1`. Mit NATS kann ein Event erneut zugestellt werden; spätestens
dann braucht notification die Inbox, sonst ginge die Mail doppelt raus.

## Subjects und Streams

| Präfix | Zweck | Speicherung |
|---|---|---|
| `va.<kontext>.<ereignis>` | dauerhafte Events | Stream `VA_EVENTS` (Subjects `va.>`) |
| `priv.va.<kontext>.<ereignis>` | private Events mit persönlichen Daten (seit D1.6) | Stream `VA_PRIVATE` (Subjects `priv.va.>`) |
| `live.va.…` | flüchtige Meldungen (Fortschritt) | keine, bewusst außerhalb des Streams |
| `rpc.va.…` | Request/Reply (Vorschau, Profil-Befehle, Detailabfragen) | keine |

Flüchtige Meldungen dürfen nicht unter `va.` liegen, sonst speichert JetStream sie mit.

Stream `VA_EVENTS`: Speicherung in Dateien, Aufbewahrung 30 Tage, Deduplizierungsfenster
10 Minuten. Die Wahrheit liegt in Postgres, der Stream dient der Zustellung und dem Nachspielen
verpasster Events für WebSocket-Clients.

Stream `VA_PRIVATE` (seit D1.6, [nutzer.md](depot/nutzer.md#personenbezogene-daten-und-das-löschverbot)):
nur im Speicher, also nicht in `natsdata` und nicht im Backup, Aufbewahrung 24 Stunden. Hier
laufen Events mit Mail-Adressen und Links, später Bestände und Berichte. Im Katalog trägt so ein
Event `private=True` (`EventSpec`), der Publisher wählt den Stream nach dem Subject
(`va_platform.nats.stream_for`). Ein Dienst legt `VA_PRIVATE` nur an, wenn einer seiner Consumer
dort liegt oder er dorthin sendet (`NatsBus(..., streams=…)`, das web-api). Das web-api abonniert
keine privaten Events, sie stehen nie in den Projektionen. Ein Event darf ein eigenes Höchstalter
haben (`EventSpec.max_age`): Der `ReliableBus` überspringt es erst danach, nicht schon nach
`RUN_TIMEOUT_MINUTES`.

## Event-Katalog (v1)

| Subject | Sender | Empfänger | Inhalt (Auszug) |
|---|---|---|---|
| `va.screening.run.requested` | web-api | market-data | run_id, trigger (`scheduled`/`manual`), options (`force_refresh`, `dry_run`, `notify`) |
| `live.va.marketdata.fetch.progressed` | market-data | web-api | run_id, done, total, symbol, ok |
| `va.marketdata.snapshot.completed` | market-data | scoring, web-api | run_id, trigger, options, fetch_run_id, as_of, success_share, universe (Quelle, Stichtag, Größe, Zu-/Abgänge), fundamentals[], seit D2.2 covered[] (Aktien der Abdeckung, `index = "-"`, nicht im Ranking) |
| `va.scoring.run.completed` | scoring | notification, portfolio (seit D4.2: `score_view`), web-api | run_id (leer genau bei Rescore), trigger, options, scoring_run_id, fetch_run_id, as_of, universe, value_weight, quality_weight, Profil (id, version, Name), seit G3 die Parameter des Laufs (`params`, optional), ranking[] (mindestens eine Zeile, mit Perzentilen je Faktor, seit F2.4 mit `industry_rule` für Titel unter der Branchenregel, seit F2.3 mit `value_trap_reason`, seit D4.1 mit `isin` und `composite_percentile`, seit F3.1 mit den fundamentalen Ankern `anchors`), seit D4.1 `placements[]` (die Aktien der Abdeckung und die Universumstitel unter dem Größenfilter, eingeordnet ins Referenzuniversum, optional; notification und web-api lesen es nicht), seit der UI-Sichtung 12/2026 `fetched_count` (Titel des Universums mit gelungenem Abruf, optional; notification zählt damit die gescheiterten Abrufe getrennt von Titeln ohne Composite) |
| `va.scoring.profile.saved` | scoring | web-api | profile_id, version |
| `va.scoring.profile.activated` | scoring | web-api | profile_id, version |
| `va.notification.report.sent` | notification | web-api | run_id, report_id, subject, dry_run |
| `va.screening.run.failed` | jede Stufe, Watchdog | notification, web-api | run_id (leer genau bei Rescore), trigger, options, stage, reason (z. B. `timeout`, `no_data`), scoring_run_id, detail (Traceback für die Fehlermail) |
| `va.marketdata.prices.requested` (D2.3, 24 h) | web-api (Scheduler, Outbox im Schema `web`) | market-data | slot (Termin), trade_date |
| `va.marketdata.prices.completed` (D2.3, 24 h) | market-data | portfolio (seit D3.4: `price_view`, `fx_view`), web-api | price_run_id, trade_date, closes[] (isin, symbol, trade_date, close in Hauptwährung, currency, seit D2.5 percent_of_par für Anleihen, seit D3.4 source: `yahoo`/`bundesbank`), fx[] (currency, rate_to_eur), missing[] (ISINs ohne Kurs), seit D2.5 price_run_ids (Yahoo und Bundesbank) |
| `va.marketdata.news.requested` (D6.3, 4 h) | web-api (Scheduler, Outbox im Schema `web`) | market-data | slot (Termin) |
| `va.marketdata.news.collected` (D6.3, 7 Tage) | market-data (nach einem Abruf, nur mit Neuem) | portfolio (seit D6.4: `news_view`) | slot, items[] (höchstens 100: news_id, title, url, source, published_at, kind, language, snippet bis 300 Zeichen, links[] mit isin, matched_by, relevance, confidence: nur die in diesem Abruf neuen Zuordnungen), status je Quelle (`success`, `partial`, `failed`); kein Volltext, keine Nutzer |
| `va.marketdata.securities.updated` (D2.4, 7 Tage) | market-data (Wochenlauf, vor `snapshot.completed`; seit D3.3 auch für neue Wertpapiere der Abdeckung) | portfolio (seit D3.4: `security_view`), web-api | as_of, securities[] (`SecurityV1`: Stammdaten, Listings, bei Anleihen `bond`, bei ETFs `etf` mit Fondsdaten, Gewichten je Sektor, Land und Anlageklasse, den zehn größten Positionen und ihrer Anzahl), missing[] (ISINs ohne Stammdaten, nur im ersten Event); höchstens 50 Wertpapiere je Event |
| `va.portfolio.depot.changed` (D3.1, 24 h) | portfolio (Outbox im Schema `portfolio`) | web-api (seit D3.2: an `user:<id>` des Besitzers) | depot_id, owner_user_id, change (`created`, `renamed`, `archived`, `restored`, `holdings`, seit D9.3b `bank_link`), version; keine Namen, Mengen oder Beträge |
| `va.portfolio.coverage.changed` (D3.3, 7 Tage) | portfolio (Outbox, bei jeder Änderung der Menge, beim Start und täglich) | market-data | isins[]: alle ISINs der neuesten Depotstände aktiver Depots und Beobachtungslisten, aller Nutzer zusammen, sortiert; keine Nutzer, Depots oder Mengen. market-data übernimmt die Menge als neue Fassung der Abdeckung, eine ältere Meldung als die jüngste Fassung ändert nichts |
| `va.marketdata.coverage.fetched` (D4.6, 24 h) | market-data (nach einer neuen Fassung der Abdeckung) | scoring | as_of, fundamentals[] (höchstens 10): Kennzahlen neu abgedeckter Aktien außerhalb des Referenzuniversums, sofort geholt und in `market_data.coverage_fetch` gespeichert, isins (Symbol → ISIN); keine Nutzer oder Mengen |
| `va.portfolio.analysis.completed` (D5.2, 24 h) | portfolio (Outbox, bei einem neuen Lauf der Analyse) | web-api (an `user:<id>` des Besitzers) | depot_id, owner_user_id, analysis_run_id, Zahl der Hinweise nach Schwere (critical, warning, info) und der neuen; keine Schlüssel, ISINs oder Beträge |
| `va.portfolio.alert.raised` (D7.7, 24 h) | portfolio (Outbox, mit dem Lauf der Analyse) | web-api (`ReportScheduler.alert`: je Abo mit Sofortmeldung höchstens ein Slot `alert` am Tag) | depot_id, owner_user_id, analysis_run_id, critical (kritische Hinweise, neu oder kritisch geworden), adhoc (neue Ad-hoc-Mitteilungen); mindestens eins davon größer 0; keine Schlüssel, ISINs oder Beträge |
| `va.portfolio.news.matched` (D6.4, 24 h) | portfolio (Outbox, nach neuen News) | web-api (an `user:<id>` des Besitzers) | depot_id, owner_user_id, count (neue Meldungen zu Positionen des Depots), adhoc (davon Ad-hoc-Mitteilungen als Hauptthema); keine Schlagzeilen, ISINs oder Beträge |
| `va.scoring.placements.updated` (D4.6, 7 Tage) | scoring | portfolio (`score_view`) | scoring_run_id (gegen diesen Bewertungslauf eingeordnet), as_of (Tag des Abrufs), placements[] (`PlacementV1`); der nächste Wochenlauf ersetzt sie |
| `priv.va.identity.email_confirmation.requested` (D1.6, privat, 24 h) | web-api (Outbox im Schema `identity`) | notification (`notification-private`) | user_id, email (die neue Adresse), link (mit Token, aus der geprüften Herkunft der Anfrage), expires_at |
| `priv.va.digest.run.requested` (D7.3, privat, 24 h) | web-api (`ReportScheduler`, Outbox im Schema `identity`) | portfolio (`portfolio-private`, seit D7.4) | subscription_id, slot_id, kind (`scheduled`, `alert`, `manual`), attempt (1 bis 3), user_id, depot_ids (leer: alle eigenen), period_from, period_to, modules, recipient (Mail-Adresse des Kontos), timezone |
| `va.digest.run.failed` (D7.3, 24 h) | portfolio, notification | web-api (Slot wieder öffnen, höchstens drei Versuche) | subscription_id, slot_id, attempt, stage (`portfolio`, `notification`), reason (nur die Art des Fehlers, höchstens 200 Zeichen); keine Adresse, keine Inhalte |
| `va.notification.digest.sent` (D7.5, 24 h) | notification (Outbox im Schema `digest`) | web-api (Slot verschickt; der nächste Zeitraum beginnt am Ende dieses; seit D7.6 an `user:<id>` des Besitzers) | digest_id, subscription_id, slot_id, attempt, owner_user_id; nur IDs |
| `priv.va.portfolio.digest.prepared` (D7.4, privat, 24 h) | portfolio (Outbox im Schema `portfolio`) | notification (`notification-private`, ab D7.5) | alle Felder der Anfrage, prepared_at, depots[] (je Depot Name, Art, Depotstand und die gewählten Bausteine: overview, hints, scores, news, maturities; missing[] für Bausteine ohne Daten), market (Top und Flop des jüngsten Bewertungslaufs); höchstens 900 kB, sonst `va.digest.run.failed` mit `too_large` |
| `live.va.bank.sync.progressed` (D9.3a, flüchtig) | depot-gateway (bei jedem neuen Stand eines Abrufs) | web-api (an `user:<id>` des Besitzers) | user_id, sync (sync_id, connection_id, state `started`/`challenge`/`done`/`failed`/`cancelled`, changed_at, challenge mit kind, text, deadline, number, polling und has_image, ohne Bild; reason und text bei `failed`; accounts maskiert bei `done`); nie PIN, TAN oder Mengen |
| `priv.va.bank.holdings.fetched` (D9.3a, privat, 24 h) | depot-gateway (direkt, ohne Outbox: die Bestände sollen nicht im Schema `bank` liegen; scheitert das Senden, ist der Abruf gescheitert) | portfolio (seit D9.3b über den eigenen Consumer `portfolio-bank`) | sync_id, user_id, connection_id, source, fetched_at, accounts[] (höchstens 20: account_id aus `bank.account` und der Bestand `HoldingsStatementV1`, die Depotnummer nur maskiert), seit D9.3c balances[] (höchstens 20: account_id eines Verrechnungskontos, currency, amount; nur für die Konten, die der Start nannte) |

Trigger und Optionen reisen mit jedem Event der Kette mit. So entscheidet jede Stufe allein: scoring
setzt den Trigger fort, notification verschickt bei `dry_run` oder `notify=false` keine Mail und
pingt den Healthcheck nur bei `trigger=scheduled`. `scoring.run.completed` enthält alles, was
Mail und CSV brauchen, auch das Universum und die Zahl der abgerufenen Titel (für `ok`/`teilweise`
im Betreff) und die Gewichte.
Ein Test rendert die Golden-Mail allein aus diesem Event (`tests/test_contracts_v1.py`). Keine
bewertbaren Daten sind kein leeres Ranking, sondern `screening.run.failed` mit
`reason=no_data`.

Feldnamen sind snake_case wie in Python und den Tabellen. Das WebSocket-Protokoll zum Browser
(P4.5) hat eigene Nachrichtenmodelle und bildet dort auf camelCase ab.

Request/Reply über Core-NATS. Seit P4.8 umgesetzt sind die vier Befehle für scoring, seit P4.9
die zum Lesen von Profilen und Reports
(`va_contracts.rpc.v1`, Golden-Schemas unter `tests/golden/contracts/rpc/v1/`). Jede Antwort hat
ein optionales `error` (`no_data`, `unknown_profile`, `unknown_version`, `conflict` mit `newest`,
`invalid`, `internal`). Es antwortet der Worker in der Queue-Gruppe des Service (`scoring`,
`notification`).

| Subject | Anfrage → Antwort |
|---|---|
| `rpc.va.scoring.factors` (P4.8) | – → Faktor-Katalog mit Richtung und Methodik-Hinweis |
| `rpc.va.scoring.preview` (P4.8) | Profil-Parameter → Ranking plus Vergleich zum aktiven Profil |
| `rpc.va.scoring.profiles.list` / `.get` (P4.9) | – → Profile bzw. ein Profil mit seinen Versionen (leer: unbekannt) |
| `rpc.va.scoring.profiles.save` (P4.8) | Parameter + Basisversion → neue Version oder Konflikt |
| `rpc.va.scoring.profiles.activate` (P4.8) | profile_id + version → ok |
| `rpc.va.notification.report` / `.report.csv` (P4.9) | report_id → Mail bzw. CSV als Base64 (leer: unbekannt) |
| `rpc.va.notification.digests.list` / `.get` (D7.5) | user_id (und digest_id) → die Depotberichte des Nutzers, neueste zuerst, bzw. einer mit HTML (leer: unbekannt oder fremd) |
| `rpc.va.notification.digests.render` (D7.6) | Zeitraum, Zeitzone, Teile je Depot und Markt → Betreff und HTML wie die Mail, ohne Speichern und Versand (Vorschau) |
| `rpc.va.portfolio.digests.prepare` (D7.6) | user_id, depot_ids, Bausteine, Zeitraum → die Teile je eigenem aktivem Depot und der Markt, ohne Slot (Vorschau); ohne eigene Depots `not_found` |
| `rpc.va.marketdata.instrument` | Symbol → Stammdaten und Kennzahlen-Verlauf (nicht nötig: die Titelseite kommt seit P4.9 aus den Projektionen) |
| `rpc.va.marketdata.securities.search` (D2.1) | ISIN, WKN, Name oder Symbol → Treffer (eigene Wertpapiere, OpenFIGI, Yahoo; 24 h im Speicher) |
| `rpc.va.marketdata.securities.resolve` (D2.1) | ISIN, optional ein Listing → Wertpapier mit Stammdaten (ESMA FIRDS) und Listings; speichert sie (leer: unbekannt, `invalid`: falsche Prüfziffer) |
| `rpc.va.marketdata.value_history` (F3.2b) | Symbol → Wertlinie und Renditezerlegung aus allen gespeicherten Geschäftsjahren und Kursen (`ValueHistoryV1`, leer: unbekannter Titel); schreibt nichts |
| `rpc.va.portfolio.depots.list`, `.create`, `.get`, `.update`, `.archive`, `.restore` (D3.1) | Depots eines Nutzers (`user_id` in jeder Anfrage); ein fremdes ist `not_found`, ein archiviertes `archived` |
| `rpc.va.portfolio.depots.export` (D3.2) | alle eigenen Depots, auch archivierte, mit allen Depotständen (Datenexport, NUT-12); seit D10.3 mit `paged` in Seiten bis 900 000 Bytes, `next` nennt die letzte Zeile und kommt als `after` zurück (`bank.connections.export` ebenso) |
| `rpc.va.portfolio.depots.hints` (D5.2) | Hinweise des jüngsten Laufs mit Status und Texten des Katalogs (`DepotHintsV1`); ohne Lauf wird vorher gerechnet |
| `rpc.va.portfolio.depots.settings`, `.hint_params.save`, `.target.save` (D5.3) | Schwellen und Zielallokation mit Versionen (`DepotSettingsV1`), Speichern auf eine Basisversion (`conflict` mit der neuesten, `archived`) |
| `rpc.va.portfolio.depots.comparison` (D5.5) | Prüfkandidaten zu einer Aktie des Depots (`DepotComparisonV1`): Titel des Rankings desselben Bewertungslaufs, selber Sektor, höherer Composite, ohne Value-Trap, nicht im Depot; `not_found` ohne die Aktie im Depot |
| `rpc.va.portfolio.hints.catalog` (D5.4) | Katalog der Hinweise mit Texten (`HintRuleV1`, `available` falsch für Regeln, die noch nicht gerechnet werden); die einzige Anfrage an portfolio ohne `user_id`, sie enthält nichts Persönliches |
| `rpc.va.portfolio.depots.hints.ack` (D5.3) | Hinweis des jüngsten Laufs zur Kenntnis nehmen, Antwort wie `.hints`; ohne ihn `not_found` |
| `rpc.va.portfolio.depots.analysis` (D4.4) | Analyse des neuesten Depotstands (`DepotAnalysisV1`), bei jeder Anfrage aus den Kopien der Marktdaten gerechnet; ohne lesbare Marktdaten ohne Analyse |
| `rpc.va.portfolio.holdings.import.preview`, `.import`, `.file` (D3.5) | Datei im eigenen Format (Bytes, im JSON Base64, höchstens 640 KiB): Abgleich ohne Speichern, Übernahme auf eine Basisversion (`invalid` bei abgelehnten Zeilen, `conflict`), die Positionen als Datei |
| `rpc.va.portfolio.holdings.statement.preview`, `.import` (D8.4) | normierter Bestand aus depot-gateway (`HoldingsStatementV1`, ohne Namen, Marktwerte und Konto) wie eine Datei im eigenen Format: Abgleich mit `as_of` und `warnings`, Übernahme auf eine Basisversion mit dem SHA-256 der Datei |
| `rpc.va.bank.sources` (D8.3) | – → die Quellen von depot-gateway mit Fähigkeiten (`SourceInfoV1`), in D8 nur Dateiformate; nur mit Signatur (`BANK_RPC_KEY`) |
| `rpc.va.bank.file.parse` (D8.3) | Format und Bytes einer Datei (im JSON Base64, höchstens 640 KiB, ohne Nutzer) → normierter Bestand (`HoldingsStatementV1`); unbekanntes Format `not_found`, unlesbar `invalid`; nur mit Signatur, sonst keine Antwort |
| `rpc.va.portfolio.depots.bank_link` (D9.3b) | Depot mit einem Depotkonto verknüpfen oder lösen, seit D9.3c mit dem Verrechnungskonto als Kasse (`cash_account_id`); Konto an einem anderen Depot `conflict` |
| `rpc.va.portfolio.depots.cash_accounts` (D9.3c) | user_id, connection_id → die Verrechnungskonten, die ein aktives Depot des Nutzers als Kasse eingeschaltet hat (vor dem Start eines Abrufs) |
| `rpc.va.portfolio.depots.bank_imports` (D9.6a) | user_id, depot_id, optional sync_id, limit (höchstens 10) → was aus den Abrufen bei der Bank für das Depot wurde, das jüngste zuerst (`BankImportV1`: Ergebnis, Version, abgelehnte Zeilen mit Grund, Anmerkungen, Meldung) |
| `rpc.va.portfolio.holdings.get`, `.save`, `.history` (D3.1) | Depotstand (Version, ohne Angabe der neueste), neuer Depotstand auf eine Basisversion (`conflict` mit der neuesten), Verlauf mit Unterschieden |

## Envelope

Jedes Event steckt in einer Hülle nach CloudEvents 1.0. Die Payload-Modelle liegen versioniert
in `packages/va-contracts` (seit P1.2: `va_contracts.events.v1`, Hülle `va_contracts.Envelope`,
Katalog `va_contracts.events.v1.EVENTS`). Ihre JSON-Schemas stehen als Golden-Files unter
`tests/golden/contracts/v1/`.

```python
class Envelope[T](Contract):
    specversion: Literal["1.0"] = "1.0"
    id: UUID                       # UUIDv7; zugleich Nats-Msg-Id fuer die Deduplizierung
    type: str                      # z. B. "scoring.run.completed"
    source: str                    # z. B. "va/scoring"
    time: AwareDatetime
    dataschema: str                # z. B. "urn:va-contracts:scoring.run.completed:v1"
    correlationid: str | None      # run_id (batch.run.id) als Text
    causationid: UUID | None       # id des ausloesenden Events
    traceparent: str | None        # W3C Trace Context (P5.5), leer ohne Tracing
    data: T
```

`traceparent` (seit P5.5) ist die CloudEvents-Erweiterung für verteiltes Tracing. Busse und
Outbox setzen es beim Senden aus dem aktuellen Span (`va_platform.tracing.stamp`), Empfänger
öffnen damit ihren Span. So ergibt ein Run einen Trace über alle Services. Ohne Tracing
(`OTEL_TRACES_EXPORTER=none`, Standard) bleibt das Feld leer.

`dataschema` ist eine URN, weil CloudEvents dort eine absolute URI verlangt. Die Hülle prüft,
dass `type` und `dataschema` laut Katalog zur Payload gehören. Sender erzeugen sie mit
`new_envelope(spec, data, source=…)`, Empfänger lesen rohes JSON mit `parse_envelope(raw)`: Das
Dataschema wählt das Modell, ein unbekanntes ergibt `UnknownEventError`.

Die Tabellen in Postgres behalten ihre `bigint`-IDs. UUIDv7 gibt es nur für Event-IDs.

Regeln zur Weiterentwicklung:

- Additive Änderungen (neue optionale Felder) sind jederzeit erlaubt.
- Inkompatible Änderungen bekommen ein neues `dataschema` (`…:v2`). Während der Umstellung
  verstehen Empfänger beide Versionen (beide Einträge in `BY_DATASCHEMA`).
- Aus denselben Modellen entstehen die JSON-Schemas (Golden-Files) und über OpenAPI die
  TypeScript-Typen im Frontend. Eine AsyncAPI-Doku gibt es ohne FastStream nicht, die Tabellen
  hier ersetzen sie.

## Zuverlässigkeit: Outbox und Inbox

**Outbox (Sender):** Fachdaten und Event werden in einer Transaktion geschrieben. Ein Relay-Task
im selben Service veröffentlicht offene Einträge und setzt `Nats-Msg-Id` gleich der Event-ID.
JetStream verwirft Duplikate innerhalb des Deduplizierungsfensters.

```sql
create table outbox (
    id           uuid primary key,          -- Event-ID (uuidv7)
    subject      text        not null,
    payload      jsonb       not null,
    created_at   timestamptz not null default now(),
    published_at timestamptz
);
create index outbox_pending on outbox (created_at) where published_at is null;
```

**Inbox (Empfänger):** Vor der Verarbeitung prüft der Handler, ob die Event-ID schon verarbeitet
wurde. Verarbeitung und Inbox-Eintrag laufen in einer Transaktion.

```sql
create table inbox (
    message_id   uuid        not null,
    consumer     text        not null,
    processed_at timestamptz not null default now(),
    primary key (message_id, consumer)
);
```

Beide Tabellen gibt es in jedem Service-Schema, die Implementierung liegt einmal in
`va-platform`. Die Outbox braucht `UPDATE` auf `published_at` und damit eine bewusste Ausnahme im
Schreibschutz ([datenhaltung.md](datenhaltung.md)).

**Umgesetzt seit P4.2 (01.11.2026)**, genutzt ab P4.3:

- **Tabellen** (Migration `0009`): wie oben, in `batch`, `market_data`, `scoring` und
  `reporting`. Die Inbox hat zusätzlich `error`, gesetzt nur bei einem aufgegebenen Event.
  - Die Modelle liegen beim Besitzer des Schemas (`ScoringOutbox`, `ScoringInbox` usw.).
  - Die Spalten kommen aus `OutboxMixin` und `InboxMixin` (`va_platform.messaging`).
- **Senden:**
  - `Outbox(model).add(session, envelope)` schreibt in die Transaktion des Aufrufers. Das
    Subject kommt aus dem Katalog, flüchtige Events lehnt sie ab.
  - `OutboxRelay(engine, outbox, publisher)` veröffentlicht offene Einträge in der Reihenfolge
    ihres Entstehens und setzt danach `published_at`.
    - Scheitert ein Versand, bleiben dieser und alle späteren Einträge offen.
    - `run(stop, interval=…)` versucht es weiter, bis der Dienst stoppt.
  - Publisher für NATS ist `va_platform.nats.JetStreamPublisher` (`Nats-Msg-Id` gleich Event-ID,
    Stream `VA_EVENTS` verlangt).
- **Empfangen:**
  - `Inbox(model).process_once(engine, message_id, consumer, work)` führt `work` nur für ein neues
    Event aus. Inbox-Eintrag, Fachdaten und Folge-Events teilen sich eine Transaktion.
  - `record_dead_letter` vermerkt ein aufgegebenes Event.
- **Schreibschutz:**
  - Der Trigger `va_guard_outbox` lässt nur ein UPDATE zu, das `published_at` einmal setzt.
  - `va_app` hat dafür nur das Spaltenrecht `UPDATE (published_at)`.

**`ReliableBus` (P4.3b, pragmatisch):** So nutzen die Handler Outbox und Inbox, im Prozess wie über
NATS. Er umhüllt den Bus je Service, mit Inbox und Outbox aus dessen Schema.

- **Zustellung:**
  - Ein Event älter als `RUN_TIMEOUT_MINUTES` wird übersprungen, ebenso eines, das der Consumer
    schon verarbeitet hat.
  - Sonst läuft der Handler, und was er veröffentlicht, sammelt der Wrapper.
  - Inbox-Eintrag und Folge-Events kommen dann in einer Transaktion in die Outbox.
  - `drain_outbox` gibt die offenen Einträge danach an den Bus weiter.
- **Fachdaten:** Die schreibt der Handler selbst kurz davor. Stürzt der Prozess genau dazwischen
  ab, läuft er bei erneuter Zustellung noch einmal. Dagegen stehen fachliche Sperren:
  - market-data nutzt den Abruf des Tages wieder.
  - notification verschickt für einen Bewertungslauf höchstens eine Report-Mail.
  - Ein zweiter Bewertungslauf ist harmlos, die Tabellen sind nur zum Anfügen.

## Consumer

| Consumer (durable) | Filter | Besonderheit |
|---|---|---|
| `market-data` | `va.screening.run.requested`, seit D2.3 `va.marketdata.prices.requested`, seit D3.3 `va.portfolio.coverage.changed`, seit D6.3 `va.marketdata.news.requested` | Der Abruf dauert Minuten (die News seit D6.3 höchstens 10). Währenddessen In-Progress-Acks senden, sonst stellt JetStream nach `ack_wait` erneut zu. Eine neue ISIN der Abdeckung löst market-data selbst auf (eigene Wertpapiere, sonst ESMA FIRDS und OpenFIGI) und frischt ihre Stammdaten gleich auf (`va.marketdata.securities.updated`). |
| `scoring` | `va.marketdata.snapshot.completed`, seit D4.6 `va.marketdata.coverage.fetched` | speichert den Snapshot zusätzlich lokal, für Vorschau und Rescore; seit D4.6 ordnet es sofort geholte Aktien gegen den jüngsten Bewertungslauf ein (`scoring.placements.updated`) |
| `portfolio` | `va.marketdata.securities.updated`, `va.marketdata.prices.completed`, seit D4.2 `va.scoring.run.completed`, seit D4.6 `va.scoring.placements.updated`, seit D6.4 `va.marketdata.news.collected` | seit D3.4: Kopien von Stammdaten, Kursen und Währungskursen (`security_view`, `price_view`, `fx_view`) für die Bewertung der Depots, seit D4.2 die Scores (`score_view`: Ranking-Zeilen und Einordnungen mit ISIN), seit D6.4 die News gehaltener Wertpapiere (`news_view`); Folge-Event nur `va.portfolio.news.matched` |
| `notification` | `va.scoring.run.completed`, `va.screening.run.failed` | ignoriert `trigger=rescore`, bei `dry_run` nur rendern und speichern |
| `web-api` | `va.>` | Projektionen und WebSocket, siehe [web-api-realtime.md](web-api-realtime.md) |
| `batch` | `va.marketdata.snapshot.completed`, `va.scoring.run.completed`, `va.notification.report.sent`, `va.screening.run.failed` | seit P4.3: der `RunTracker` des Batches, Vorläufer der Run-Projektion im web-api |
| `notification-private` | `priv.va.identity.email_confirmation.requested`, seit D7.5 `priv.va.portfolio.digest.prepared` | seit D1.6, im Stream `VA_PRIVATE`: Bestätigungsmail an die neue Adresse, ohne Versandprotokoll (die Adresse gehört nicht ins Schema `reporting`); ein abgelaufener Link geht nicht mehr raus. Seit D7.5 die Depotberichte: rendern, im Schema `digest` speichern, an den Empfänger aus dem Event schicken, über einen eigenen `ReliableBus` mit Inbox und Outbox in `digest`; ein schon verschickter Slot bekommt keine zweite Mail |
| `portfolio-private` | `priv.va.digest.run.requested` | seit D7.4, im Stream `VA_PRIVATE`: Anfragen der Depotberichte; portfolio stellt die Bausteine zusammen (`priv.va.portfolio.digest.prepared`), sonst `va.digest.run.failed`. Nur mit genau diesem Filter anlegbar (`ConsumerSpec.exact_filter`), so liest portfolio die Bestätigungsmails nie mit |
| `portfolio-bank` | `priv.va.bank.holdings.fetched` | seit D9.3b, im Stream `VA_PRIVATE`: Bestände aus Abrufen bei der Bank; je verknüpftem aktivem Depot des Nutzers ein Depotstand mit Herkunft `bank`, Folge-Event nur `va.portfolio.depot.changed` über die Outbox. Ein eigener Consumer statt eines zweiten Filters an `portfolio-private`: Den darf portfolio nur mit genau einem Filter anlegen |

Consumer-Namen sind über beide Streams eindeutig: Der Bus führt seine Consumer nur nach Namen,
den Stream kennt er aus `ConsumerSpec.stream`.

Alle Consumer begrenzen die Wiederholungen (`max_deliver`, z. B. 5). Danach wird die Nachricht
mit Fehler in der Inbox vermerkt, und der Run endet über `va.screening.run.failed`. Ein Event ohne
Run (die Bestätigungsmail) löst dabei kein `va.screening.run.failed` aus.

**`NatsBus` (P4.3):**

- **Consumer:**
  - Einen provisionierten Consumer nutzt der Bus so, wie er ist. Sein Filter muss die
    abonnierten Subjects abdecken.
  - Einen unbekannten Namen (Tests) legt er mit genau diesen Subjects an, nur für neue
    Nachrichten.
  - Je Consumer holt eine Schleife die Nachrichten einzeln ab und verteilt sie nach Event-Typ.
- **Wiederholungen:**
  - Es gilt die Grenze des Busses. Der Batch bleibt bei 1, wie im Prozess.
  - Danach kommt der Dead-Letter-Callback, dann `term()`.
  - Die Grenze des Busses darf höchstens die des Consumers sein.
- **Laufende Handler:** Der Bus sendet In-Progress-Acks alle `ack_wait / 3`.
- **Senden:** Folge-Events stehen im Stream, bevor das auslösende Event bestätigt wird.
- **Batch:** Über NATS wartet `src/main.py`, bis der `RunTracker` ein Ergebnis hat (höchstens
  `RUN_TIMEOUT_MINUTES`). Dann wartet es, bis nichts mehr offen ist, und schließt den Bus geordnet.

## NATS-Nutzer und Rechte (seit D1.5)

NATS verlangt eine Anmeldung ([nutzer.md](depot/nutzer.md#sicherheitsregeln) Regel 11). Die
Nutzer stehen in `docker/nats/nats.conf`, die Passwörter (`NATS_*_PASSWORD`) in der `.env`, der
Nutzername in der `NATS_URL` des Dienstes.

| Nutzer | Sendet | Liest | RPC |
|---|---|---|---|
| `market-data` | `va.marketdata.>`, `live.va.marketdata.>`, `va.screening.run.failed` | Consumer `market-data` | seit D2.1 antwortet auf `rpc.va.marketdata.>`, seit D10.1 nur mit Signatur |
| `portfolio` (D3.1) | `va.portfolio.>`, `va.screening.run.failed`, seit D7.3 `va.digest.run.failed`, seit D7.4 `priv.va.portfolio.digest.prepared` | Consumer `portfolio` (seit D3.4, seit D4.2 auch `va.scoring.run.completed`, seit D6.4 `va.marketdata.news.collected`), seit D7.3 `portfolio-private`, seit D9.3b `portfolio-bank` (beide `VA_PRIVATE`) | antwortet auf `rpc.va.portfolio.>`, seit D10.1 nur mit Signatur |
| `scoring` | `va.scoring.>`, `va.screening.run.failed` | Consumer `scoring` | antwortet auf `rpc.va.scoring.>`, seit D10.1 nur mit Signatur |
| `notification` | `va.notification.>`, `va.screening.run.failed`, seit D7.3 `va.digest.run.failed` | Consumer `notification`, seit D1.6 `notification-private` (`VA_PRIVATE`) | antwortet auf `rpc.va.notification.>`, seit D10.1 nur mit Signatur |
| `depot-gateway` (D8.3) | seit D9.3a `live.va.bank.>` und `priv.va.bank.holdings.fetched`, sonst nur Antworten | nichts (kein Consumer) | antwortet auf `rpc.va.bank.>`, nur mit Signatur |
| `web-api` | `va.screening.run.requested`, `va.screening.run.failed`, seit D1.6 `priv.va.identity.>`, seit D2.3 `va.marketdata.prices.requested`, seit D6.3 `va.marketdata.news.requested`, seit D7.3 `priv.va.digest.run.requested` | Consumer `web-api`, `live.va.>`, einzelne Nachrichten aus `VA_EVENTS` (Nachspielen); nichts aus `VA_PRIVATE` | fragt `rpc.va.scoring.>`, `rpc.va.notification.>`, seit D2.1 `rpc.va.marketdata.>`, seit D3.1 `rpc.va.portfolio.>`, seit D8.3 `rpc.va.bank.>` (signiert, seit D10.1 alle je Dienst mit dessen Schlüssel) |
| `batch` | alles | alles | alles |

- **Inbox:** Antworten (JetStream-API, RPC) gehen an `_INBOX.<nutzer>`; jeder darf nur seine
  lesen (`va_platform.nats.inbox_prefix`).
- **`VA_PRIVATE` (D1.6):** `market-data` und `scoring` sehen den Stream nicht, das web-api sendet
  nur und legt ihn an, notification liest nur über `notification-private`. Seit D7.3 liest
  portfolio über `portfolio-private`. Anlegen darf es ihn nur über
  `$JS.API.CONSUMER.CREATE.VA_PRIVATE.portfolio-private.priv.va.digest.run.requested`, ohne
  `…DURABLE.CREATE…`: Den Filter kann es nicht auf `priv.va.>` umstellen. Seit D9.3b ebenso
  `portfolio-bank` nur mit `priv.va.bank.holdings.fetched` (auf der NAS: `docker compose
  restart nats`).
- **Fremd angelegte Streams (D7.4):** Die Rechte prüfen nur das Subject. Wer einen Stream zuerst anlegt
  (`VA_PRIVATE` liegt nur im Speicher und entsteht nach einem Neustart von NATS neu), bestimmt seinen
  Aufbau. Leitet ein Stream weiter oder schreibt um (`republish`, `subject_transform`, `mirror`,
  `sources`) oder speichert er anders als vorgegeben, nutzt ihn kein Dienst (`StreamTampered`, der
  Start scheitert sichtbar). Seit D10.2 ebenso ein Stream mit einem Subject außerhalb von `va.>`
  bzw. `priv.va.>` (mit `rpc.va.>` oder `_INBOX.>` speicherte er Anfragen und Antworten mit, auch
  die PIN eines Abrufs) und ein `VA_PRIVATE`, das länger als 24 h oder unbegrenzt aufbewahrt. Das
  gilt auch für `batch`, der umstellen dürfte: Was schon im Stream liegt, ginge mit dem Umstellen
  nicht weg. Ebenso ein Stream mit `retention` `interest` oder `workqueue` oder mit `no_ack`: Er
  verwürfe ein Event, solange kein Consumer da ist, und die Outbox hielte es für gesendet. Die
  Meldung nennt nur die Felder, nicht die Subjects. Abhilfe im Runbook:
  [Stream weicht ab](betrieb-synology.md#stream-weicht-ab).
- **Nach einer Trennung (D10.2):** Startet NATS neu, fehlt `VA_PRIVATE` samt Consumern. Jeder
  `NatsBus` sendet nach dem Wiederverbinden nichts (Events, Anfragen, Antworten; flüchtige Events
  verwirft er), bis er Streams und Consumer wie beim Start geprüft und angelegt hat. Weicht ein
  Stream ab, endet ein Dienst mit `StreamTampered` (`on_refused`), das web-api antwortet mit 503
  und prüft alle `RECHECK_SECONDS` erneut. Der RPC-Bus des web-api prüft dafür auch
  `VA_PRIVATE`: Ein `VA_PRIVATE` mit `rpc.va.>` speicherte PIN und TAN eines Abrufs mit.
- **Provisionierung:** Jeder Dienst legt den Stream und nur seinen eigenen Consumer an. Umstellen
  darf den Stream nur `batch`; weicht er ab (engere Subjects, andere Aufbewahrung von
  `VA_EVENTS`, kürzere von `VA_PRIVATE`, Deduplizierung), meldet ein Dienst das im Log und läuft
  weiter. Alle
  Consumer legt `provision()` ohne `consumers` an: der Batch, `src.worker`, `make nats-provision`
  (Nutzer `batch`).
- **Neues Event oder RPC:** Eintrag in `nats.conf` beim Sender (und beim Besitzer des RPC). Fehlt
  er, meldet NATS „Permissions Violation“, und der Dienst bekommt keinen PubAck.
  `tests/test_nats_permissions.py` prüft die Rechte gegen einen NATS mit dieser Datei, der
  E2E-Stack die ganze Kette.

## Run-Optionen und Sonderfälle

- `force_refresh`: market-data ignoriert einen wiederverwendbaren Snapshot vom selben Tag.
- `dry_run`: notification rendert die Mail, verschickt sie aber nicht. Sie landet in
  `reporting.report`, das UI kann sie anzeigen.
- `notify=false`: kein Mailversand, z. B. für manuelle Test-Runs.
- **Rescore** nach einer Profil-Aktivierung: scoring bewertet den letzten Snapshot neu
  (`trigger=rescore`, entspricht der Run-Art `rescore` in `batch.run`). Das löst keine Mail und
  keinen Healthcheck-Ping aus.
- Healthchecks.io wird nur bei `trigger=scheduled` gepingt. Manuelle Runs sollen einen
  ausgefallenen Zeitplan nicht verdecken.

## Scheduler und Watchdog (im web-api)

**Tageskurse (seit D2.3, `va_web_api.runs.PriceScheduler`):** im selben Takt wie die Runs.
`WEB_API_PRICE_SCHEDULE` (Standard `30 22 * * 1-5`, in `WEB_API_SCHEDULE_TIMEZONE`) stößt an
Handelstagen nach Xetra-Schluss `marketdata.prices.requested` an. `web.price_request` hält den
Termin fest (eindeutig), Zeile und Event entstehen in einer Transaktion. Feiertage kennt der
Scheduler nicht; Yahoo liefert dann den letzten Handelstag, dessen Kurse schon gespeichert
sind. Lokal und im E2E-Stack ist der Termin leer (aus).

**News (seit D6.3, `va_web_api.runs.NewsScheduler`):** im selben Takt. `WEB_API_NEWS_SCHEDULE`
(Standard `0 6-22/4 * * *`, also 6, 10, 14, 18 und 22 Uhr) stößt `marketdata.news.requested` an,
`web.news_request` hält den Termin fest (eindeutig), Zeile und Event in einer Transaktion. Ein
Termin, der älter als vier Stunden ist, ist mit dem nächsten überholt (`max_age`). Lokal und im
E2E-Stack ist der Termin leer (aus).

Seit P4.7 in `va_web_api.runs`. Beides läuft nur mit NATS und Projektions-Datenbank, in einer
Hintergrund-Aufgabe des web-api (Takt 60 s). Ausgeführt werden die Runs vom Dienste-Prozess
den drei Services (seit P5.1 je ein Container, seit P5.4 ohne Profil; `python -m src.worker` startet
alle drei in einem Prozess).

- **Anlegen:** Ein Run des web-api entsteht in einer Transaktion: `batch.run`, `web.run_request`
  und `screening.run.requested` in `web.outbox`. Danach leert das web-api die Outbox an NATS.
  Ein Start aus dem UI (`POST /api/v1/runs`) wird abgelehnt (409), solange ein Run läuft.
- **Scheduler:** Der Cron-Ausdruck `WEB_API_SCHEDULE` wird mit expliziter Zeitzone ausgewertet
  (`WEB_API_SCHEDULE_TIMEZONE`, Standard `Europe/Berlin`), unabhängig von der Zeitzone des
  Containers. Fällig ist der jüngste Termin, höchstens eine Stunde alt. Leer heißt aus. Auf der NAS
  kommt der Ausdruck seit P5.4 aus `CRON_SCHEDULE` (Standard Samstag 07:30), den Cron im
  Batch-Container gibt es nicht mehr.
- **Idempotenz:** Jeder geplante Run wird mit seinem Termin als eindeutigem Schlüssel angelegt
  (`web.run_request.slot`). Feuert der Scheduler doppelt, entsteht kein zweiter Run.
- **Watchdog:** Hängt ein Run des web-api länger als das Zeitlimit seiner Stufe, veröffentlicht
  das web-api `va.screening.run.failed` mit `stage=watchdog` und `reason=timeout`. Die Grenzen
  sind einstellbar: Abruf 45 min ab der Anfrage (`WEB_API_WATCHDOG_FETCH_MINUTES`), Scoring
  5 min ab `fetched` (`…_SCORING_MINUTES`), Mail 5 min ab `scored` (`…_REPORT_MINUTES`). In
  derselben Transaktion schließt es den Run ab, der nächste Takt meldet ihn nicht noch einmal.
  Abbrechen kann es die Stufe nicht: Liefert sie später doch, kann trotzdem eine Mail rausgehen.
- **Abschluss:** Eine Projektion des Eventmanagers schließt `batch.run` beim ersten Ergebnis ab
  (`notification.report.sent` oder `screening.run.failed`), mit den Regeln des `RunTracker`.
  Runs des Batches schließt weiter der Batch selbst ab.
