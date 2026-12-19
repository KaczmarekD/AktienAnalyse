# Value-Analyzer – Projekt-Kontext für Maintainer & Agents

Dieses Dokument hält fest, **warum** der Code so aussieht – die Entscheidungen
hinter den Defaults, die Methodik-Grundlage und die Konventionen. Es ergänzt
den README (der zeigt, **wie** das Projekt betrieben wird).

## Was das Projekt tut

Screener für DAX und MDAX (90 Werte) nach einer Value-+-Quality-Methodik, betrieben als
Docker-Stack auf einer Synology. Jeden Samstag bewertet er alle Titel und verschickt das Ergebnis
als E-Mail (HTML-Top/Flop-Tabellen + CSV-Vollranking). Ein Web-UI im LAN zeigt Läufe, Rankings
und Historie, verwaltet die Scoring-Profile und startet Läufe. Die CSV enthält alle Titel, die
den Größenfilter passieren, auch die ohne Score. Titel unter `MIN_MARKET_CAP` und gescheiterte
Abrufe fehlen dort, stehen aber in der DB (`market_data.fundamental_snapshot`,
`scoring.score_result` mit `passed_filter = false`).

## Architektur

Ereignisgetriebene Services auf NATS JetStream, jeder mit eigenem Schema in PostgreSQL 18
(Plan und Begründung: [docs/architecture/README.md](docs/architecture/README.md), ADR-0001 bis
ADR-0008). Auf der NAS beschreibt `docker-compose.yml` den Stack, jeder Dienst hat einen eigenen
Container. Betrieb und Updates: [betrieb-synology.md](docs/architecture/betrieb-synology.md).

| Dienst | Aufgabe | Image |
|---|---|---|
| `db` | PostgreSQL 18, Daten unter `./pgdata` | `postgres:18` |
| `nats` | NATS mit JetStream, Daten unter `./natsdata`, nur im Docker-Netz, ein Nutzer je Dienst (D1.5) | `nats:2.15` |
| `migrate` | migriert vor allen anderen (`python -m src.db.migrate`), legt neue Rollen an | App-Image |
| `market-data` | Universum, yfinance, Kennzahlen | `va-market-data` |
| `scoring` | Cross-sektionales Ranking, Scoring-Profile, Vorschau | `va-scoring` |
| `notification` | HTML + CSV, SMTP, Healthcheck | `va-notification` |
| `portfolio` | Depots und Depotstände (D3.1, ADR-0013), Request/Reply, eigene Events, seit D3.4 Bewertung aus Kopien der Marktdaten, seit D9.3b Depotstände aus den Abrufen bei der Bank, seit D9.3c mit Kasse vom Verrechnungskonto | `va-portfolio` |
| `depot-gateway` | Bestände aus fremden Dateien und Banken, nur lesend (D8, ADR-0014); seit D9.1 Bankverbindungen im Schema `bank`, seit D9.2 der FinTS-Adapter (DKB), seit D9.3a Abrufe, seit D9.3c Salden der Verrechnungskonten; Request/Reply nur mit Signatur; seit D9.5a das Spike-Werkzeug (im Terminal, nicht im Dienst) | `va-depot-gateway` |
| `web-api` | REST, WebSocket, Projektionen, Runs mit Scheduler und Watchdog, Anmeldung (D1.1) | `va-web-api` |
| `frontend` | Angular hinter nginx, einziger Port (8080 über `UI_LAN_BIND`) | `va-frontend` |
| `value-analyzer` | Batch und Werkzeuge, nur auf Wunsch (Profil `run`) | App-Image |

**Ablauf eines Runs:**
- Das web-api legt ihn an, nach Plan (`WEB_API_SCHEDULE` aus `CRON_SCHEDULE`, `Europe/Berlin`)
  oder aus dem UI (`POST /api/v1/runs`). Es schreibt mit der Rolle `va_web` in `batch.run` und
  `web.run_request` und schickt `screening.run.requested` über seine Outbox.
- market-data → `marketdata.snapshot.completed` → scoring → `scoring.run.completed` →
  notification → `notification.report.sent`. Scheitert eine Stufe, kommt
  `screening.run.failed`. Events, Subjects und Consumer:
  [events.md](docs/architecture/events.md). Stream `VA_EVENTS` und Consumer legt der `NatsBus`
  beim Start an (`va_platform.nats.provision`), seit D1.5 jeder Dienst nur seinen eigenen
  Consumer (`NatsBus(..., consumers=…)`).
- NATS mit Anmeldung (D1.5, `docker/nats/nats.conf`): je Dienst ein Nutzer (Name in der
  `NATS_URL`, Passwort `NATS_*_PASSWORD`). Er sendet nur seine eigenen Events und
  `va.screening.run.failed`, liest nur über seinen Consumer, antwortet nur auf seine RPC
  (`rpc.va.<dienst>.>`), nur das web-api fragt und liest Nachrichten aus dem Stream. Jeder hat eine
  eigene Inbox `_INBOX.<nutzer>` (`va_platform.nats.inbox_prefix`). `batch` hat alle Rechte (Batch
  über NATS, `src.worker`, `make nats-provision`). Ein neues Event oder RPC braucht einen Eintrag
  in `nats.conf`; `tests/test_nats_permissions.py` und der E2E-Stack prüfen die Rechte.
  NATS prüft die Antwortadresse nicht, ein Push-Consumer von JetStream kann an jedes Subject
  zustellen. Anfragen an depot-gateway tragen deshalb seit D8.3 eine Signatur
  (`va_platform.signing.RpcKey`, `NatsBus.call/serve(..., key=)`, `BANK_RPC_KEY`, im web-api
  `WEB_API_BANK_RPC_KEY`; `LocalCaller(key=)` prüft sie ebenso). Seit D10.1 beantwortet jeder
  Dienst nur signierte Anfragen, je Dienst mit eigenem Schlüssel: im Dienst `RPC_KEY`
  (`ServiceSettings.rpc_key`, ohne gültigen startet `service_main` nicht), in Compose aus
  `<DIENST>_RPC_KEY`; das web-api hat alle (`WEB_API_<DIENST>_RPC_KEY`) und signiert über
  `KeyedCaller` mit dem Schlüssel des Besitzers (`owner_of`, aus dem Namen der RPC), ohne ihn
  503. Der Worker prüft mit `SCORING_RPC_KEY` und `NOTIFICATION_RPC_KEY`.
- Private Events seit D1.6: `EventSpec(private=True)` ergibt das Subject `priv.va.<typ>` im Stream
  `VA_PRIVATE` (nur im Speicher, 24 h, nicht im Backup). Ihn sehen nur Sender und Empfänger, heute
  web-api (sendet die Bestätigungsmail und seit D7.3 die Anfragen der Depotberichte), notification
  (Consumer `notification-private`) und portfolio (Consumer `portfolio-private`, angelegt nur mit
  genau seinem Filter, `ConsumerSpec.exact_filter`; sendet seit D7.4 die Bausteine; seit D9.3b
  ebenso `portfolio-bank` für den abgerufenen Bestand), seit D9.3a depot-gateway (sendet den
  abgerufenen Bestand, liest nichts). Einen
  Stream, der weiterleitet, umschreibt oder anders speichert, nutzt kein Dienst
  (`StreamTampered`), seit D10.2 auch keinen mit Subjects außerhalb von `va.>` bzw. `priv.va.>`,
  mit `retention` außer `limits`, mit `no_ack` und kein `VA_PRIVATE`, das länger als 24 h oder
  unbegrenzt aufbewahrt (`MAX_RETENTION`; engere Subjects und die übrigen Werte bleiben eine
  Warnung). Seit D10.2 prüft `NatsBus` das auch nach jedem Wiederverbinden (nach einem Neustart
  von NATS fehlt `VA_PRIVATE`) und sendet bis dahin nichts; weicht ein Stream ab, enden die
  Dienste (`on_refused`), das web-api antwortet 503. Das web-api abonniert keine privaten Events. `EventSpec.max_age` gibt einem Event ein eigenes
  Höchstalter im `ReliableBus` (Bestätigung 24 h statt `RUN_TIMEOUT_MINUTES`).
- Aus den Events füllt das web-api die Projektionen im Schema `web` (Consumer `web-api`,
  `va_web_api.events.EventManager`) und schließt `batch.run` ab. Der WebSocket `/ws`
  (Subprotokoll `va.v1`, nur dieselbe Herkunft oder `WEB_API_ALLOWED_ORIGINS`) meldet die
  Änderungen an die offenen Tabs.
- Der Watchdog im web-api meldet einen hängenden Run als gescheitert (Abruf 45, Bewertung 5,
  Mail 5 Minuten).
- Ein Run ist ein Trace (OpenTelemetry, `va_platform.tracing`). Der Kontext reist als
  `traceparent` in der Hülle. `OTEL_TRACES_EXPORTER=console` schreibt die Spans ins Log.

**Aufbau eines Service** (`services/<name>/src/va_<name>/`, Schichten domain, application,
adapters, entrypoints):
- `entrypoints/handlers.py`: die Handler der Events.
- `entrypoints/settings.py`: die eigenen Settings. Der Batch (`src.config.Settings`) erbt sie.
- `entrypoints/service.py`: baut die Adapter, verdrahtet die Handler (`wire`) und ist der
  Einstieg `python -m va_<name>` (Laufrahmen `va_platform.service.run_service`).
- `entrypoints/rpc.py`: Request/Reply für das web-api (`va_contracts.rpc.v1`).
- `adapters/postgres/`: Modelle und Repository des eigenen Schemas, mit eigener Rolle.

Jeder Service hängt über einen `ReliableBus` am Bus. Er verarbeitet ein Event einmal (Inbox),
überspringt Reste abgebrochener Läufe (älter als `RUN_TIMEOUT_MINUTES`) und schickt Folge-Events
über seine Outbox.

**web-api** (`services/web-api`, FastAPI, Einstieg `va_web_api.main:create_app`):
- Liest REST aus den Projektionen (Port `ReadModel`, `ProjectionReadModel`). Die Historie aus der
  Zeit vor den Projektionen füllt `src.db.backfill` bei jeder Migration nach.
- Profile, Vorschau und Reports holt es per Request/Reply bei ihren Besitzern (`va_web_api.rpc`),
  seit D2.1 auch Suche und Auflösung von Wertpapieren bei market-data (`/securities`).
  Die Vorschau rechnet scoring aus seiner Kopie der Eingangsdaten (`scoring.input_snapshot`).
  Seit D3.2 Depots bei portfolio (`rpc.va.portfolio.*`, `RemoteDepots`, Router `api/depots.py`):
  `/depots`, `/depots/{id}`, `…/archive`, `…/restore`, `…/holdings` (`ETag`/`If-Match`, 409, 428),
  `…/history`; immer mit echter Sitzung (`depot_owner`), ein fremdes Depot ist 404, ohne
  portfolio 503. `portfolio.depot.changed` geht an das Topic `user:<id>` des Besitzers,
  `/me/export` enthält die eigenen Depots mit allen Depotständen. Seit D3.4 tragen Liste und
  Depot ihre Bewertung (`valuation`, beim Depot mit jeder Position). portfolio rechnet sie aus
  seinen Kopien (Consumer `portfolio`: `securities.updated`, `prices.completed` →
  `security_view`, `price_view`, `fx_view`). Wert = Menge × letzter Kurs × Währungskurs,
  Anleihen Nennwert × Kurs / 100. Ein fehlender Kurs fehlt sichtbar (`missing`, `complete`).
  Seit D4.2 trägt jede Aktie ihre Scores (`PositionValueV1.score`): portfolio kopiert
  `scoring.run.completed` (Ranking-Zeilen und Einordnungen mit ISIN) nach `score_view`, je ISIN
  gilt der jüngste Bewertungslauf. Ein Titel aus DAX/MDAX hat dieselben Werte wie im Ranking.
  Seit D4.3 rechnen `va_portfolio.domain.bonds` (Stückzinsen, Rendite per Bisektion, Duration,
  Kupontermine, Sonderformen) und `va_portfolio.domain.funds` (laufende Kosten, Durchschau,
  Überschneidung, Look-through-Score); beide nutzt seit D4.4 die Analyse des Depots.
  Seit D5.1 die Regeln der Hinweise (`va_portfolio.domain.hints`, `HINT_CATALOG`, `evaluate`,
  Schwellen in `HintParamsV1`). Kein Hinweis sagt „kaufen“ oder „verkaufen“; ein Test prüft den
  Katalog. Seit D5.2 gespeichert (`analysis_run`, `hint`, Status neu/besteht/erledigt): neu
  gerechnet bei jedem Depotstand und nach neuen Kursen, Scores und Stammdaten
  (`DepotService.refresh_all` als `after` der Handler), ein Lauf nur bei geändertem Ergebnis,
  Event `portfolio.analysis.completed` (nur IDs und Zahlen) an `user:<id>`. Seit D5.3 je Depot
  Schwellen und Zielallokation (`hint_params`, `target_allocation`, versioniert wie die
  Depotstände) und Kenntnisnahmen (`hint_ack`, gilt bis der Hinweis schwerer wird, nach dem
  Erledigen neu erscheint oder sich um `ACK_SPANS` verschlechtert); HIN-A01 aus der
  Zielallokation. `/me/export` enthält sie mit allen Versionen.
  Seit D6.4 die News: Consumer `portfolio` kopiert `marketdata.news.collected` nach `news_view`
  (nur gehaltene ISINs, je Meldung, ISIN und Herkunft einmal), je Depot mit Neuem
  `portfolio.news.matched` (nur Zahlen) an `user:<id>`, danach rechnen die Depots neu (Auslöser
  `news`, nur wenn eine neue Meldung einen Hinweis ändern kann): HIN-N01 (Ad-hoc, `n01_days`)
  und HIN-N02 (Eigengeschäfte, `n02_days`) nur aus Hauptthemen, je Meldung ein Hinweis
  (Gegenstand `<ISIN>@<news_id>`). Nur Links mit `http(s)`. RPCs `portfolio.depots.news` und
  `portfolio.depots.news.read` (Marke „gelesen bis“ in `news_read_marker`, je Nutzer und Depot,
  im Export und in `erase_user`). Seit D6.5 `…/news` (Filter `kind` mehrfach, `since`,
  `isin`, `limit` bis 100), `…/news/read` und `GET /securities/{isin}/news` (RPC
  `portfolio.securities.news`, nur mit dem Wertpapier in einem eigenen aktiven Depot, sonst
  404).
  Seit D3.5 die Datei im eigenen Format (`…/import/preview`, `…/import` mit `If-Match`,
  `…/holdings/csv`): JSON mit Base64, höchstens 640 KiB und 1000 Zeilen. Lesen, Abgleich und
  Schreiben macht portfolio (`va_portfolio.domain.holdings_file`).
  Seit D4.4 `…/analysis` (RPC `portfolio.depots.analysis`): Allokation mit Durchschau,
  Konzentration, Qualität, Kosten, Anleihen und Datenlage aus `va_portfolio.domain.analysis`, bei
  jeder Anfrage gerechnet; ohne Marktdaten 503. Seit D5.2 `…/hints` (RPC
  `portfolio.depots.hints`): der jüngste Lauf mit Status und Texten des Katalogs. Seit D5.3
  `…/hint-params` und `…/target-allocation` (`GET`/`PUT` mit `ETag`/`If-Match`) und
  `…/hints/{key}/ack`. Seit D5.4 `GET /hints/catalog` (RPC `portfolio.hints.catalog`, die
  einzige Anfrage an portfolio ohne Nutzer, ohne Persönliches). Seit D5.5
  `…/positions/{isin}/comparison` (RPC `portfolio.depots.comparison`): Prüfkandidaten aus dem
  Ranking desselben Bewertungslaufs (`va_portfolio.domain.candidates`), standardmäßig aus.
  Ist der Besitzer nicht erreichbar, antworten diese Endpunkte mit 503.
  Seit D7.1 die Termine der Depotberichte (`va_contracts.reports.ReportScheduleV1`,
  `va_web_api.reports.schedule`: Handelstage Mo bis Fr, Ortszeit des Abos, `REPORT_GRACE`,
  Zeitraum ab dem letzten Bericht, höchstens 92 Tage). Seit D7.2 die Abos
  (`/report-subscriptions`, Router `api/report_subscriptions.py`, `ReportSubscriptions` mit
  `PostgresSubscriptionStore` in `identity.report_subscription` und `…_version`): echte Sitzung,
  `If-Match` beim Ändern, pausieren, fortsetzen, beenden; nur eigene Depots, aktiv nur mit
  Mail-Adresse; im Export (`report_subscriptions`) und im Löschkommando. Seit D7.3 die Slots
  (`va_web_api.reports.slots`, `ReportScheduler` im Takt der Runs, `PostgresSlotStore` in
  `identity.report_slot` und `…_event`): je fälligem Termin eines aktiven Abos eines aktiven
  Kontos mit Adresse ein Slot (eindeutig je Abo, Art, Termin) und
  `priv.va.digest.run.requested` über die Outbox in `identity`. `va.digest.run.failed` geht über
  `handlers` am Event-Consumer an `ReportScheduler.record`: höchstens drei Versuche, nach 24 h
  ohne Antwort gescheitert. Im Export (`report_slots`) und im Löschkommando.
  Seit D7.4 stellt portfolio die Berichte zusammen (Consumer `portfolio-private`,
  `va_portfolio.application.digest.DigestBuilder`, Bausteine in `va_portfolio.domain.digest`,
  Contracts in `va_contracts.digest`): nur eigene aktive Depots, je gewähltem Baustein ein
  Teil, Ergebnis `priv.va.portfolio.digest.prepared`, sonst `va.digest.run.failed`.
  Seit D7.5 rendert und verschickt notification sie (`notification-private`,
  `va_notification.entrypoints.digest.DigestHandler`, Template `digest.html.j2`, Schema
  `digest` mit `digest_grant_statements` für `va_notification`); `va.notification.digest.sent`
  vermerkt das web-api am Slot. Archiv per RPC `notification.digests.list`/`.get`.
  Seit D7.6a `…/{id}/preview` (RPCs `portfolio.digests.prepare` und
  `notification.digests.render`, `RemoteDigests`), `…/{id}/send-now` (Slot `manual` auf die
  Minute, `ReportScheduler.request_now`, 429 in derselben Minute), `GET /digests` und
  `GET /digests/{id}` (Router `api/digests.py`); `digest.sent` an `user:<id>`. Seit D7.6b
  leert „Jetzt senden“ die Outbox in `identity` gleich nach der Antwort
  (`api.account.publish_identity_outbox`). Seit D7.7 die Sofortmeldung (BER-10): portfolio
  schickt mit einem Lauf der Analyse `va.portfolio.alert.raised` (nur IDs und Zahlen), wenn ein
  kritischer Hinweis neu ist oder es wurde oder eine Ad-hoc-Mitteilung (HIN-N01) neu ist
  (`va_portfolio.domain.hints.alert_reasons`). `ReportScheduler.alert` (`handlers` am
  Event-Consumer) legt je aktivem Abo des Besitzers mit `alerts`, das das Depot umfasst, einen
  Slot `alert` an: Termin Mitternacht des Tages in der Zeitzone des Abos (höchstens einer je Abo
  und Tag), Bausteine Hinweise und News, Zeitraum ab der letzten Mail gleich welcher Art. Die
  regulären Berichte rechnen ihren Zeitraum ohne Sofortmeldungen (`REGULAR_KINDS`). Betreff
  und Überschrift „Sofortmeldung“.
  Seit D8.4 Dateien in fremdem Format: `GET /bank/sources` (Router `api/bank.py`, echte
  Sitzung) und `source` bei `…/import/preview` und `…/import`. `RemoteBank` lässt die Datei von
  depot-gateway lesen (`bank.file.parse`, signiert mit `WEB_API_BANK_RPC_KEY`), `RemoteDepots`
  gibt den Bestand ohne Namen, Marktwerte, Kaufposten und Depotnummer an portfolio
  (`portfolio.holdings.statement.preview`/`.import`, beim Übernehmen mit dem SHA-256 der Datei).
  portfolio gleicht ab wie beim eigenen Format (`va_portfolio.domain.statement`): Anleihen in
  Stück nur bei einem Kurs in Prozent vom Nennwert umgerechnet, sonst nicht erkannt; Einstand
  ohne Währung als EUR, in fremder Währung oder ohne Einstand bleibt der bisherige; Notiz und
  Kasse bleiben (von der Kasse kennt portfolio nur die Anzahl der Konten); `ImportPreviewV1`
  mit `as_of` und `warnings`. Unbekanntes Format oder unlesbare Datei 422, Fehler im Adapter
  502, ohne depot-gateway (oder ohne Schlüssel) 503, das eigene Format braucht es nicht.
  Seit D9.1 die Bankverbindungen (`/bank/connections`, `PUT …/{id}`, `POST …/{id}/end`,
  `GET …/{id}/accounts`, echte Sitzung, RPCs `bank.connections.*` über `RemoteBank`): fremd 404,
  doppelt oder beendet 409, keine angebotene Bank oder zu viele 422, Fehler in depot-gateway 502,
  ohne ihn 503. `/me/export` enthält `bank_connections` (502 statt eines halben Exports; ohne
  Schlüssel, also ohne eingerichtetes depot-gateway, leer wie die Depots ohne portfolio).
  `/api/v1/bank/` steht in `PASSWORD_PATHS`: eine 422 dort wiederholt keine Eingabe.
  Seit D9.3a die Abrufe (`POST /bank/connections/{id}/syncs` mit PIN, 202; `GET /bank/syncs/{id}`,
  `…/tan`, `…/cancel`; RPCs `bank.sync.*` über `RemoteBank`): fremd 404, läuft schon oder wartet
  auf nichts 409, mehr als drei je Stunde 429. PIN und TAN nur als `SecretStr`. Eine echte Bank
  nur mit `WEB_API_COOKIE_SECURE` (Cookie nur über HTTPS; das Schema sieht das web-api hinter DSM
  nicht), sonst nur `fake-bank` (403). Der Fortschritt (`live.va.bank.sync.progressed`) geht über
  `events.sync_progress` an `user:<id>`, `/me/export` enthält die Abrufe (`syncs`).
  Seit D9.3b die Verknüpfung mit einem Depotkonto (`PUT /depots/{id}/bank-link`, beide IDs oder
  keine; RPC `portfolio.depots.bank_link`, `portfolio.depot_link`, Migration 0043): das web-api
  prüft vorher bei depot-gateway Besitz, Status und Kontoart (`api.bank.check_depot_account`:
  404, beendet 409, kein Depotkonto 422, ohne ihn 503; Lösen braucht ihn nicht). Je Depotkonto
  ein Depot des Nutzers (sonst 409), keine Beobachtungsliste, kein archiviertes Depot.
  `DepotV1.bank_link`, `HoldingsV1.as_of`, im Export
  `bank_links`. portfolio liest `priv.va.bank.holdings.fetched` (Consumer `portfolio-bank`,
  `va_portfolio.entrypoints.bank.HoldingsFetchedHandler`) und legt je verknüpftem aktivem Depot
  einen Depotstand mit Herkunft `bank` an (`DepotService.bank_fetched`: abgeglichen wie eine
  Datei, die Kasse bleibt, je Abruf einmal, im Log nur IDs und Zahlen). HIN-D02 meldet einen
  Bankstand älter als `d02_bank_days`.
  Seit D9.3c die Kasse vom Verrechnungskonto, ein Schalter je Verknüpfung (`cash_account_id`,
  standardmäßig aus, nur mit Depotkonto): `check_depot_account` prüft, dass es ein Konto der
  Art `cash` derselben Verbindung ist (sonst 422), portfolio hält je Verrechnungskonto ein Depot
  des Nutzers (sonst 409). Vor jedem Abruf fragt das web-api portfolio nach den eingeschalteten
  Verrechnungskonten der Verbindung (RPC `portfolio.depots.cash_accounts`, nur aktive Depots)
  und gibt sie mit `bank.sync.start` weiter (`cash_account_ids`); ohne portfolio startet der
  Abruf ohne Kasse. Mit Schalter ersetzt der Saldo (`HoldingsFetchedV1.balances`) die Kasse; bei
  Minus, fremder Währung oder ohne Saldo bleibt sie (Warnung nur mit der ID des Depots).
  Seit D9.6a das Ergebnis je Abruf und Depot (`portfolio.bank_import`, Migration 0044):
  `saved` mit Version (in der Transaktion des Depotstands), `rejected` mit Zeilen und Gründen,
  `failed` mit Meldung, `outdated`; dazu die Anmerkungen; je Depot, Abruf und Ergebnis einmal.
  `GET /depots/{id}/bank-imports` (RPC `portfolio.depots.bank_imports`, `sync_id`, `limit` bis
  10, der jüngste Abruf zuerst), im Export `bank_imports` und im Löschkommando. Gründe können Text
  der Bank zitieren: nur an den Besitzer, nie ins Log. Die Testbank lehnt mit `-rejected` im
  Anmeldenamen eine Zeile ab.
- Rollen `va_read` (schreibgeschützte Verbindung), `va_web` und seit D1.1 `va_identity`. Die
  Zugangsdaten der Services bekommt es nie.
- Anmeldung (D1.1, ADR-0012, `va_web_api.identity`): `POST /api/v1/auth/login` setzt ein
  Sitzungs-Cookie (`__Host-va_session`, lokal mit `WEB_API_COOKIE_SECURE=false` `va_session`),
  `POST /auth/logout`, `GET /me`. Passwort-Hash mit `hashlib.scrypt`, Sperre nach 5 Fehlversuchen
  je Konto oder IP, alles im Schema `identity`. Ohne `WEB_API_IDENTITY_DATABASE_URL` antworten
  diese Endpunkte mit 503. Den ersten Admin legt `python -m va_web_api.admin create-user <name>
  --admin` an. Seit der UI-Sichtung (12/2026): Die Sperre eines Kontos hebt ein Admin auf
  (`POST /admin/users/{id}/unlock`, `python -m va_web_api.admin unlock-user <name>`, Grund
  `unlocked` in `login_event`, Migration 0045); die je IP bleibt. Häufige Passwörter stehen in
  `identity/common-passwords.txt` (aus SecLists, MIT, erneuern mit
  `python -m va_web_api.identity.passwords`), dazu lehnt `identity.passwords` Varianten und
  einfache Muster ab. Die Regel für Benutzernamen (`USERNAME_RULE`) steht wortgleich im UI.
- Seit D1.2 verlangen alle übrigen Endpunkte eine Sitzung (`current_user` beim Einbinden der
  Router in `main.create_app`), Run-Start, Profil speichern und aktivieren die Rolle Admin
  (`require_admin`). Seit D1.5 gilt die Sitzungspflicht überall, auf der NAS hinter HTTPS über den
  Reverse-Proxy von DSM. `WEB_API_AUTH_REQUIRED=false` schaltet sie noch ab (Verhalten von
  ADR-0007, `LAN_USER`), keine Compose-Datei setzt das mehr. Die Client-Adresse für die Sperre je IP
  übernimmt nginx nur vom Proxy davor (`VA_TRUSTED_PROXY`, seit S03 nur vom Gateway des
  Docker-Netzes, lokal von niemandem), uvicorn nur aus dem Docker-Netz
  (`FORWARDED_ALLOW_IPS`). Eine ID im Pfad außerhalb von 1 bis 2^63−1 ist 404
  (`api.deps.path_ids`, nach der Anmeldung beim Einbinden der Router, S05). Swagger gibt es nur
  mit `WEB_API_DOCS=true` (lokal, S11). Jede schreibende Anfrage mit fremdem `Origin` ergibt 403
  (`OriginCheckMiddleware`). `va_platform.redaction` schwärzt Mail-Adressen und Geheimnisse in
  den Logs von Services, Batch und web-api. Ein neuer Endpunkt braucht einen Eintrag in den
  Tabellen von `services/web-api/tests/test_authz.py`, falls er offen sein oder nur Admins
  zustehen soll.
- WebSocket seit D1.3: Jede Verbindung kennt Nutzer und Sitzung (`Client.user_id`,
  `Client.session`). Topics `user:<id>` bekommt nur dieser Nutzer (`topic_owner` im Protokoll).
  Abmelden trennt die Verbindungen der Sitzung (`HubBroadcaster.close_session`, Code 4401), und
  jede Verbindung prüft ihre Sitzung im Takt `SESSION_CHECK_SECONDS` ohne Verlängerung
  (`authenticate(..., touch=False)`).
- Konto und Nutzerverwaltung seit D1.4 (`api/account.py`, `api/admin.py`): `/me/password`,
  `/me/profile`, `/me/sessions`, `/me/sessions/{key}/revoke` (eine Sitzung, `key` aus
  `domain.session_key`, nie Cookie oder Hash), `/me/sessions/revoke-all` und `/admin/users`
  (anlegen, deaktivieren, aktivieren, Einmal-Passwort setzen, Sperre aufheben). Beide brauchen immer eine echte Sitzung, auch
  im Übergang (`session_user`, `session_admin`), sonst könnte dort jeder im LAN als `LAN_USER`
  Passwörter zurücksetzen. Mit Einmal-Passwort (`must_change`) antworten alle anderen Endpunkte
  mit 403, der WebSocket nimmt keine Verbindung an. Der Server schickt nie ein Passwort zurück,
  das Einmal-Passwort entsteht im Browser. `GET /auth/session` sagt ohne 401, wer angemeldet ist.
- Seit D1.6: `PUT /me/profile` nimmt eine neue Mail-Adresse an, sie gilt erst nach dem Link aus der
  Mail (`pending_email`, 24 h, einmalig, nur die jüngste Anfrage, gespeichert nur der SHA-256 des
  Tokens, höchstens 5 Anfragen je Stunde). Den Link baut das web-api aus der geprüften Herkunft
  der Anfrage (sonst aus `WEB_API_ALLOWED_ORIGINS`, wenn dort genau eine steht). Das Event geht über die Outbox im Schema `identity`, ein Takt im
  web-api und der Endpunkt selbst schicken sie los. `POST /auth/confirm-email` (ohne Sitzung,
  Seite `/confirm-email` im UI) bestätigt. `GET /me/export` liefert alle eigenen Zeilen aus
  `identity` als JSON-Datei, ohne Hashes. Seit D10.3 kommen Depots und Bankverbindungen in Seiten
  (`paged`, `after`, `next` in `portfolio.depots.export` und `bank.connections.export`,
  `va_contracts.export.ExportCursorV1`), denn sie wachsen ohne Grenze und eine NATS-Nachricht hat
  höchstens 1 MiB. `va_platform.paging` (`walk`, `fill_page`, `MAX_PAGE_BYTES`) bildet die Seiten,
  die Listen stehen in fester Reihenfolge in `EXPORT_SECTIONS` beider Dienste und in
  `export_rows` ihrer Speicher, immer in der Reihenfolge des Anfügens. `va_web_api.export`
  schreibt die Antwort gestückelt: die erste Seite beider Dienste vor dem Antworten (sonst 503
  bzw. 502), bei einem Ausfall danach bricht sie ab (`ExportAborted`, im Log nur der Typ). Eine
  neue Liste im Export braucht einen Eintrag in `EXPORT_SECTIONS`, in `_EXPORTED` (Speicher und
  RPC) und das Feld im Contract und im Antwortmodell in derselben Reihenfolge. Eine Zeile wird
  nie geteilt: portfolio begrenzt deshalb die Notizen eines Depotstands (`MAX_NOTES_BYTES`).
- Zweiter Faktor (D11, ADR-0015, [zweiter-faktor.md](docs/architecture/depot/zweiter-faktor.md)),
  seit D11.1 Domäne, Tabellen und Prüfung ohne Endpunkte: Regeln in
  `va_web_api.identity.second_factor` (Pflicht je Rolle `WEB_API_SECOND_FACTOR`, zehn Codes
  Base32 nur als SHA-256, Zähler), Port `second_factor_ports` (`SecondFactorStore`,
  `WebAuthnVerifier`), Speicher `second_factor_memory` und `PostgresSecondFactorStore` (13 Tabellen
  in `identity`, Migration 0050, einmalig über den Primärschlüssel, Sperre je Konto, im
  Löschkommando). `Fido2Verifier` (`adapters.webauthn`, nur dort `fido2`, import-linter) prüft
  Antworten nur von erlaubten Origins mit dem Host `WEB_API_WEBAUTHN_RP_ID`, nie aus fremdem Frame;
  der Logger `fido2` steht auf ERROR. Eine Pflicht ohne RP-ID oder eine RP-ID ohne passende
  Origin startet das web-api nicht. Getestet mit `SoftAuthenticator`
  (`services/web-api/tests/softauthn.py`).
  Seit D11.2 die Abläufe (`identity.second_factor_service.SecondFactorFlows`, Mixin von
  `IdentityService`) und die API: Ein Konto mit Schlüssel bekommt beim Login 200 `LoginChallenge`
  und das Ticket-Cookie (`__Host-va_login`, `<ID der Challenge>.<Ticket>`, 5 Minuten, einmal),
  die Sitzung erst über `POST /auth/login/second-factor` (Schlüssel oder Code, Fehlversuch zählt
  zur Sperre). Router `api/second_factor.py` unter `/me/second-factor` (Status, frische
  Bestätigung 10 Minuten, Schlüssel registrieren, umbenennen, entfernen, Codes): echte Sitzung,
  fremder Schlüssel 404, ohne frische Bestätigung 428, ohne RP-ID 503 (der Status sagt
  `available: false`). Pflicht ohne Schlüssel: `must_enroll_second_factor`, alles außer `/me/*`
  403, kein WebSocket. Der erste Schlüssel braucht das Passwort und beendet die anderen
  Sitzungen. Ein Zähler, der zurückgeht, lehnt ab und widerruft den Schlüssel nur, wenn ein
  weiterer aktiv ist. `GET /me/sessions` nennt `method`, `/me/export` `second_factor`.
  `va_platform.redaction` schwärzt Codes in Logs. In Compose `UI_RP_ID` und `SECOND_FACTOR`
  (lokal und im E2E-Stack `localhost`).
  Seit D11.3 nennt `GET /admin/users` je Konto den Stand (`AccountSecondFactor`, nur Zahlen,
  `second_factor_summary`), `POST /admin/users/{id}/reset-second-factor` setzt zurück (nie am
  eigenen Konto, beendet die Sitzungen, nur mit eigenem Schlüssel des Admins). Jede Änderung unter
  `/admin/users` verlangt jedes Mal Passwort und zweiten Faktor des Admins (MFA-16,
  `confirmation` im Body, `_confirmed` in `api/admin.py`, `confirm_change`): sonst 428, das Fenster
  der frischen Bestätigung zählt nicht, ohne eigenen Schlüssel genügt das Passwort. Der Reset
  verlangt den eigenen Schlüssel (sonst 409, kein Code) und seine eigene Frage
  (`…/reset-second-factor/options`, `reset_options`, Bindung aus Sitzung, Zweck und Zielkonto).
  Gesperrt (429) wird nur nach Fehlversuchen aus Sitzungen
  (`count_session_failures`, `login_event` ohne IP). Im UI der `ChangeDialog`
  (`admin/change-dialog.ts`) und `shared/auth/webauthn.ts` (`SECURITY_KEY`). Im Container
  `python -m va_web_api.admin second-factor-status <name>` und
  `reset-second-factor <name> --by <admin> --yes` (auch am eigenen Konto, ohne fido2; Runbook
  „Zweiter Faktor“).
- Ohne NATS (`make api` aus der `.venv`) startet es über `src.web:create_app`. Diese Composition
  Root rechnet Vorschau und Profil-Befehle mit dem Code von scoring im selben Prozess
  (`LocalCaller`, Rolle `va_profiles`), denn `va_web_api` darf `va_scoring` nicht importieren.
- nginx im `frontend` reicht `/api/` und `/ws` an das web-api weiter.

**depot-gateway** (D8, ADR-0014, `services/depot-gateway`, eigener Container seit D8.3): liest Bestände
aus Dateien und später Banken, nur lesend. Seit D8.1 der normierte Bestand
(`va_contracts.bank.HoldingsStatementV1`, Konto- und Depotnummer nur maskiert `…4711`), der Port
`DepotSource` (`va_depot_gateway.application.ports`: nur `info`, `start`, `resume`, `cancel`) und
`SyncRunner` (`application.syncs`: ein Abruf je Verbindung, nur für den Nutzer, der ihn
startete, kein Retry, ohne Freigabe nach 5 Minuten beendet). PIN und TAN nur in `Secret`
(`domain.secrets`, zeigt sich als `***`, nicht kopier- oder speicherbar), im Log einer Ausnahme
nur ihr Typ. Seit D8.2 der Datei-Adapter `PortfolioPerformanceCsv` (`adapters.files`): die
Vermögensaufstellung von Portfolio Performance als CSV, Spalten über ihren Namen, Zahlenformat
je Datei (mehrdeutig abgelehnt), Depotumsätze abgelehnt, Anleihen in Stück zu 100
(`bond_nominal_per_piece`), Beträge ohne Code in der Basiswährung, wenn die Spalte Währung sie
verrät, sonst ohne Währung. Es steht in der Gruppe `dev` des Root, nicht in den
Laufzeitabhängigkeiten: Das App-Image, der Batch und der Worker enthalten es nicht
(import-linter verbietet `src` den Import).
Seit D8.3 der Dienst (`entrypoints/service.py`, `va_platform.service.stateless_main`: ohne
Datenbank, Stream und Consumer, `BusSettings`) mit den RPCs `bank.sources` und
`bank.file.parse` (`entrypoints/rpc.py`, `BankRpc`: liest die Datei sofort über
`DepotSource.start` und schließt sie mit `cancel`, nichts aus der Datei im Log). Jede Anfrage
braucht eine gültige Signatur (`va_platform.signing`: HMAC-SHA256 über Subject, Zeitpunkt,
Nonce und Inhalt, höchstens 60 s alt, jede Nonce einmal, `BANK_RPC_KEY` mindestens 32
Zeichen), sonst antwortet er nicht. NATS-Nutzer `depot-gateway`: liest nur `rpc.va.bank.>`,
sendet nur Antworten, nur das web-api fragt. Seit D9.2 hat das Image Pakete, die nicht im
App-Image stehen (python-fints, cryptography), und eine eigene J4125-Prüfung (Stufe
`j4125-check-depot-gateway`, `docker/j4125-check/check_depot_gateway.py`). Seit D8.4 fragt
das web-api (`RemoteBank`, Schlüssel `WEB_API_BANK_RPC_KEY`, in Compose aus `BANK_RPC_KEY`).
Seit D9.1 mit Datenbank (`va_platform.service.rpc_main`, `RpcServiceSettings`: ohne Stream und
Consumer; Schema `bank`, Rolle `va_bank`, Migration 0041): Bankverbindungen
(`domain.connections`, `application.connections.Connections`, `PostgresConnectionStore` mit
Transaktionssperre je Nutzer bzw. Verbindung, `MemoryConnectionStore` für Tests). Nur Banken aus
`bank.sources`, höchstens 20 aktive je Nutzer, ein Anmeldename je Bank einmal aktiv, beendet
bleibt beendet (der Zustand der Bank-Sitzung gilt dann nicht mehr). RPCs
`bank.connections.list`, `.create`, `.rename`, `.end`, `.accounts`, `.export` (`ConnectionRpc`,
signiert, je Nutzer; fremd ist `not_found`, im Log einer Ausnahme nur ihr Typ). Die Modelle
stehen nicht in `src.db.models`: `migrations/env.py` nimmt `bank` aus `alembic check`
(`SEPARATE_SCHEMAS`), die Migration schreibt die Tabellen selbst,
`tests/db/depot_gateway/test_models.py` vergleicht beides.
Seit D9.2 der FinTS-Adapter ohne Bank (`adapters.fints.FintsDepotSource`, Quelle `dkb-fints`,
nur mit `DEPOT_GATEWAY_FINTS_PRODUCT_ID` und `DEPOT_GATEWAY_STATE_KEY`, in der `.env`
`FINTS_PRODUCT_ID` und `BANK_STATE_KEY`; sonst nur Dateien in `bank.sources`). Nur dieses Modul
importiert python-fints (import-linter). Der Adapter funktioniert so:
- `GuardedConnection` ersetzt das Senden von python-fints und prüft jedes Segment, auch
  verschachtelte, gegen `ALLOWED_SEGMENTS` (HKIDN, HKVVB, HKSYN, HKTAN, HKEND, HKSPA, HKWPD,
  HKSAL, dazu die Hülle), sonst `ForbiddenSegment` ohne Netz. Zeitlimit 10/120 s.
- Freigaben: entkoppelt vor chipTAN, nie 999, nie optisch, nie mit TAN-Medium; jede neue
  Freigabe hat eine neue `Challenge.number` (neue Frist im `SyncRunner`).
- Depots kommen aus den Kontodaten (UPD, Kontoart 30 bis 39 und 60 bis 69), dann HKWPD direkt
  (nicht `get_holdings`, das den Einstand verliert), 3010 ohne Aufstellung ist ein leeres Depot. Daraus liest `domain.mt535.parse_mt535` den Bestand mit dem Einstand im
  DK-Format von `:70E:`.
- Fehler werden zu `SyncFailed` ohne Wiederholung (BANK-14).
- Seit D9.3c nennt er die Girokonten aus den Kontodaten (Kontoart 1 bis 9,
  `HoldingsResult.cash_numbers`) und fragt danach im selben Dialog HKSAL (5 bis 7), nur für die
  Konten, für die `SyncRequest.balance_for` ja sagt. Lehnt die Bank nur den Saldo ab, fehlt er;
  lehnt sie Anmeldung oder Freigabe ab, endet der Abruf.
- Der Zustand ist `deconstruct(including_private=False)`, verschlüsselt mit
  `adapters.state.StateCipher` (Fernet, `<key_id>.<Token>`); ist er unlesbar, beginnt der
  Abruf ohne ihn.
- Der Logger `fints` steht auf CRITICAL. PIN und TAN gibt es nur als `Secret`.
- Getestet gegen python-fints mit `FakeBank` (`tests/conftest.py` des Dienstes) statt
  `requests.Session`.

Seit D9.3a der Abruf (Migration 0042, `sync_run` und `sync_event` ohne Geheimnisse und Text):
- `application.bank_syncs.BankSyncs` um den `SyncRunner`: Besitz, Status, Quelle, höchstens drei
  Abrufe je Verbindung und Stunde (`open_sync` unter der Sperre der Verbindung), die Schritte im
  Pool (`SYNC_WORKERS`), der Takt `run_ticks` fragt bei der Freigabe in der App nach
  (`Challenge.poll`: `wait_before_first_poll`, dann `wait_before_next_poll`, von
  `decoupled_max_poll_number` Abfragen bleibt die letzte dem Nutzer) und beendet abgelaufene
  Abrufe, nie während der Übergabe (`expire(spare=...)`). Eine Sperre je Abruf: Übergabe oder
  Abbruch, nie beides.
- Im letzten Schritt Zustand und Konten in einer Transaktion (`save_result`, Schlüssel der Konten
  ein HMAC der Depotnummer, `StateCipher.account_keys`), dann `priv.va.bank.holdings.fetched`
  (VA_PRIVATE, ohne Outbox, seit D9.3b liest ihn portfolio). Scheitert das, ist der Abruf
  `failed`.
- RPCs `bank.sync.start`, `.answer`, `.cancel`, `.status` (`SyncRpc`); jeder Zustand als
  `live.va.bank.sync.progressed`. NATS-Nutzer `depot-gateway` sendet nur diese beiden.
- Testbank `adapters.fake.FakeBankSource` (`fake-bank`, nur mit `DEPOT_GATEWAY_FAKE_BANK=true`
  und Schlüssel; seit D9.4a nur im Wegwerf-Stack `docker-compose.e2e.yml`, nie auf der NAS oder
  im lokalen Stack).

Seit D9.3b macht portfolio aus dem Abruf Depotstände (siehe web-api). Seit D9.3c speichert
`BankSyncs` die Girokonten als Konten der Art `cash` (ein bekanntes Konto behält seine Art) und
lässt den Saldo nur für die Konten holen, die der Start nennt (`cash_account_ids`, nur
Verrechnungskonten dieser Verbindung, sonst `invalid` vor dem Anlegen); der Adapter erfährt sie
nur als Prüfung `balance_for` über den Schlüssel. `balances` im Event enthält nur diese.

Seit D9.5a das Spike-Werkzeug `python -m va_depot_gateway.spike` (`entrypoints.spike`, der User
startet es in seinem Terminal aus der `.venv`; der Lauf an der DKB ist D9.5b):
`adapters.fints.probe` führt denselben Dialog über dieselbe `GuardedConnection` ohne Zustand und
sammelt Verfahren, Bankparameter, Konten, die rohe Depotaufstellung und die Rückmeldungen mit Text
(`keep_texts`, nur hier). `domain.anonymize` ersetzt Konten, IBAN, ISIN, WKN, Namen, Mengen und
Beträge durch Platzhalter und maskiert unbekannte Felder; vor dem Schreiben in ein neues
Verzeichnis sucht das Werkzeug jedes Original, PIN und Produktnummer in der Ausgabe und schreibt
bei einem Fund nichts. PIN und TAN nur über `getpass`, vom Saldo nur „geliefert“ und Währung.

**Batch, nur auf Wunsch:** `src/main.py` (Profil `run`, `make docker-run`) startet dieselbe Kette
im Prozess (`va_platform.bus.InProcessBus`). `src/composition.py` verdrahtet sie mit denselben
`wire`-Funktionen wie die Services, `src/run_tracker.py` schließt `batch.run` ab. Mit
`EVENT_BUS=nats` und `NATS_URL` läuft der Batch über NATS (`va_platform.nats.NatsBus`, eigener
Adapter mit nats-py statt FastStream, Nachtrag in ADR-0002) und wartet höchstens
`RUN_TIMEOUT_MINUTES`. `python -m src.worker` startet alle drei Services in einem Prozess. Das
App-Image enthält außerdem Migration, Regression und Altdaten-Import. Einen Cron gibt es nicht.

**Umgebungen** ([umgebungen.md](docs/architecture/umgebungen.md)):
- NAS: `docker-compose.yml`, Images aus GHCR.
- Lokal: `docker-compose.local.yml` legt den Build aus dem Arbeitsstand, Mailpit und pgweb
  darüber (`make local-*`). SMTP zeigt fest auf Mailpit (`SMTP_PLAIN`, ohne TLS und Login),
  `HEALTHCHECK_URL` ist leer, damit lokal nichts nach außen geht.
- End-to-End: `make local-e2e` (U5) legt `docker-compose.e2e.yml` darüber. Das ist ein
  Wegwerf-Stack mit Datenbank auf tmpfs: NATS, die drei Services und das web-api. market-data
  liest eine Replay-Fixture statt Yahoo (`REPLAY_SOURCE`), die Mail geht nur an Mailpit, der Lauf
  startet über die API (`docker/e2e_run.py`).

## Methodik-Entscheidungen

> **Stand der Entscheidungen (09.12.2026):**
> - ADR-0010 (`docs/adr/`) beschließt, zusätzlich Konsensschätzungen, Quartalsabschlüsse,
>   Aktienanzahl und Kurse zu speichern (Track F1). Das ist ohne Einfluss auf das Ranking.
> - ADR-0011 ist seit 06.11.2026 angenommen und mit F2.1 bis F2.5 umgesetzt: neue Faktoren,
>   Momentum im Value-Trap-Flag, Branchenregeln für Banken, Versicherer, „Capital Markets“ und
>   Immobilien ([Vorprüfung](docs/research/adr-0011-vorpruefung/bericht.md),
>   [Vergleich v1/v2](docs/research/f2-5-vergleich/bericht.md)). Das ist das Profil „Standard“ v2.
>
> Grundlage ist die Recherche unter `docs/research/fundamentalanalyse-sota/`.

**Scoring-Profile (ADR-0009, seit P2b.3):** Faktoren, Gewichte und Schwellen kommen aus dem
aktiven Profil in der Datenbank (`ScoringProfileParams` in `va_scoring.domain.profile`). Jeder
Bewertungslauf speichert seine Profil-Version, die Mail nennt sie im Footer.
- „Standard“ v1 hat die Startwerte aus ENV und die Methodik vor ADR-0011. Das sind auch die
  Standardwerte von `ScoringProfileParams`.
- „Standard“ v2 (F2.5, `standard_v2()`) übernimmt Gewichte und Schwellen von v1 und setzt
  Faktoren und Regeln aus ADR-0011.
- Eine neue Installation legt beim ersten Lauf v1 und v2 an und rechnet mit v2 (seit F2.5b).
  Eine bestehende bekommt v2 über die Migration `0037` und schaltet es im UI ein. Zurück heißt:
  v1 aktivieren.

**Composite = 0.6 × Value + 0.4 × Quality** – die Quality-Komponente
existiert primär, um klassische *Value Traps* zu unterdrücken (vgl.
Asness/Frazzini/Pedersen, "Quality Minus Junk"). Reines Value-Investing
kauft die billigsten Aktien – die sind meistens berechtigt billig.
Deshalb gibt es einen Composite **nur mit beiden Teilscores** (M1, 30.10.2026). Fehlt einer,
bleibt der Titel ohne Composite am Ende der CSV und fehlt in Top- und Flop-Liste. Sonst stünde
ein Titel ohne Quality-Daten besser da als einer mit mittelmäßiger Quality. Ein Teilscore
braucht mindestens die Hälfte seiner Faktoren (`min_value_factor_share`,
`min_quality_factor_share`), mindestens zwei. In v2 sind das 2 von 3 Value- und 3 von 5
Quality-Faktoren. Bei gleichem oder fehlendem Composite entscheidet das Symbol über die
Reihenfolge, damit der Rang nicht von der Reihenfolge der Eingabe abhängt.

**Value-Faktoren in v2** (Perzentilrang, niedriger = besser): EV/EBIT (kapitalstruktur-neutral,
Greenblatt-Logik), P/FCF (FCF ist schwerer zu manipulieren als E) und die Netto-Aktienemission
(Veränderung der Aktienzahl über ein Jahr, negativ heißt zurückgekauft). Die Netto-Emission
kommt aus der Aktienreihe von Yahoo, wenn deren jüngster Wert höchstens 120 Tage alt ist. Sonst
kommt sie aus der Bilanz: Aktienzahl am letzten Geschäftsjahresende gegen das Vorjahr, ohne
Wert bei einem Split dazwischen (F2.5b, Yahoo-Reihen sind oft Monate alt). PE bewusst nicht im
Composite, weil zu volatil und durch Einmaleffekte verzerrt. v1 rechnete mit EV/EBIT, P/B, P/FCF
und Shareholder Yield (Div + Buybacks, hoch = besser).

**Quality-Faktoren in v2**: ROIC, FCF-Marge, Piotroski-F-Score (0 bis 9), Operating Accruals
((Jahresüberschuss − operativer Cashflow) / durchschnittliche Bilanzsumme, niedriger = besser)
und CFO/Bilanzsumme. v1 rechnete mit ROIC, FCF-Marge, Operating Margin, Net Debt/EBITDA
(invertiert) und Earnings Stability (1 − min(σ/μ, 1) des Net Income über die letzten
5 Geschäftsjahre, davon mindestens 4 gültige; σ ist die Standardabweichung der
Grundgesamtheit, μ der Mittelwert der *Beträge*). Alle Kennzahlen beider Profile stehen weiter in
der CSV.
ROIC nutzt die *effektive* Steuerquote pro Unternehmen, wenn Pretax und
Tax Expense vorhanden sind – Fallback ist `DEFAULT_TAX_RATE=0.27`
(deutsche Durchschnittssteuerlast). Begrenzt auf [0, 0.6], um Ausreißer
durch Verlust-Quartale zu kappen.

**Branchenregel** (F2.4, in v2 an): Für Titel, deren Yahoo-Branche mit `Banks`, `Insurance`,
`Capital Markets`, `Real Estate` oder `REIT` beginnt, zählen EV/EBIT, P/FCF, Margen, ROIC,
Net Debt/EBITDA und die Bilanzqualität nicht (`INDUSTRY_RULE_EXCLUDED`). Sie bekommen in v2 keinen
Composite und stehen im Abschnitt
„Finanzwerte“ der Mail mit ROE (KBV / KGV) und gerechtfertigtem KBV ((ROE − g) / (r − g)). Ein Rang
innerhalb der Branche wird nicht berechnet.

**Negative Bewertungs-Multiples werden aus dem Value-Ranking
ausgeschlossen**, nicht mit 0 bestraft. Sonst sähen Pleitekandidaten mit
negativem EV/EBIT wie Schnäppchen aus. Value-Faktoren ohne Multiple
(`NON_MULTIPLE_FACTORS`, seit F2.2 die Netto-Emission) behalten negative Werte:
Dort heißt negativ „Aktien zurückgekauft“.

**`MIN_MARKET_CAP=300 Mio EUR`** – schließt Micro-Caps aus, in denen
yfinance-Fundamentaldaten oft fehlerhaft oder veraltet sind und die
Liquidität für einen Privatanleger ohnehin grenzwertig ist.

**Value-Trap-Flag** bei oberem Value-Quartil (≥0.70) und unterem
Quality-Quartil (≤0.30). Die Werte sind bewusst weicher als die exakten
0.75/0.25-Quartil-Grenzen, damit auch borderline-Fälle gefangen werden.
Seit F2.3 gibt es eine zweite Regel (`trap_momentum_rule`, in v1 aus, in v2 an): billig,
Momentum-Rang ≤ 0,30 und F-Score ≤ 3, also ein fallendes Messer ohne fundamentale Stütze.
`value_trap_reason` hält fest, welche Regel das Flag gesetzt hat („quality“ hat Vorrang vor
„momentum“). Das 12-1-Momentum (`MarketData.momentum_12_1`) rechnet market-data aus `close`
und `dividend` der gespeicherten Kurse; es geht nicht in den Composite ein.

**Fundamentale Anker** (seit F3.1, `va_scoring.domain.anchors`, nicht im Composite): der
Ertragskraftwert (EPV = normalisierter NOPAT / `cost_of_capital` − Nettoverschuldung, je Aktie
und als Preis/EPV) und das implizite FCF-Wachstum per Reverse DCF auf den Börsenwert
(`dcf_years` Jahre, danach `terminal_growth`), beides auch bei ±1 Prozentpunkt Kapitalkosten.
`nopat_normalized` liefert market-data (Mittel der EBIT-Jahre nach effektiver Steuer); Finanzwerte
bekommen keine Anker. Sie stehen in `scoring.anchor_value`, im Event und in der CSV.

## Konventionen

**Datenfluss-Format**: Innerhalb des Codes arbeiten wir mit der
`Fundamentals`-Dataclass (semantisch aufgeteilt in Identity/MarketData/
ValueMetrics/QualityMetrics/Growth). An der Grenze zu pandas (Scoring,
Reporting) wird via `to_flat_dict()` flachgeklopft. Diese Trennung ist
gewollt: Sub-Dataclasses für Lesbarkeit, flat dict für DataFrame-Effizienz.

**Contracts** (`packages/va-contracts`, Events zwischen den Services) ändern
sich nur additiv: neue Felder optional, sonst eine neue Version (`v2`). Die
JSON-Schemas liegen als Golden-Files unter `tests/golden/contracts/v1/`. Eine
Änderung dort braucht `--update-golden` und eine Begründung im Review. Auch ein
Pydantic-Update oder eine geänderte Docstring (landet als `description` im
Schema) färbt sie rot, ohne dass sich der Vertrag ändert. Events per
Konstruktor erzeugen: `model_validate` ignoriert unbekannte Felder, also auch
Tippfehler.

**Frontend** (`frontend/`, Angular 22 mit Angular Material, ab P3.5): Der API-Client unter
`frontend/src/app/api/` entsteht mit hey-api aus dem OpenAPI-Snapshot
`tests/golden/openapi/v1.json` (`make ui-api`) und wird nie von Hand geändert. Die CI prüft, dass
er zum Snapshot passt. Seine Prüfung (zod) nimmt Zeitpunkte mit Offset an (`dates.offset`):
Postgres liefert sie in der Zeitzone der Sitzung, auf der NAS `+01:00`. Ändert sich die API, kommen neuer Snapshot und neuer Client in denselben
Commit. Die API ändert sich nur additiv: `oasdiff breaking` (P3.8, `make api-breaking`) vergleicht
den Snapshot in der CI mit dem Abzweigpunkt von `main` und bricht bei inkompatiblen Änderungen
ab. Braucht es einen Bruch, kommt er als `/api/v2`. Das UI ruft nur relative Pfade (`/api/v1/...`,
seit P4.6 auch den WebSocket `/ws`) und lädt nichts aus dem Internet. Echtzeit (P4.6):
`RealtimeService` und `LiveStore` (NgRx SignalStore) unter `frontend/src/app/shared/realtime/`. Die
Protokoll-Typen dort sind von Hand gespiegelt, das Golden-Schema `tests/golden/realtime/v1.json`
und `protocol.ts` ändern sich im selben Commit. Anmeldung (D1.4) unter `frontend/src/app/shared/auth/`:
- `AuthStore` fragt beim Start `/health` (Sitzungspflicht) und `/auth/session` und startet erst
  dann den WebSocket.
- Guards schützen die Routen (`authGuard`, `sessionGuard`, `adminGuard`, `loginGuard`).
- `authInterceptor` macht aus jedem 401 „Sitzung abgelaufen“. `jsonWritesInterceptor` schickt
  schreibende Anfragen ohne Inhalt als `{}` mit JSON-Header, sonst lehnt das web-api sie ab (415).
- Start-Bundle (Grenze 500 kB, seit G9 rund 400 kB): Der Store nutzt die Request-Bausteine ohne
  zod, die Seiten Anmelden, Konto und Nutzer laden nach und haben ihre Tooltips in
  `shared/auth/controls.ts`. App-Leiste und Ansicht laden nach dem Start (`@defer`) im
  `ShellScope` (`shell-scope.ts`). Er gibt Tooltips und Dialogen ihre Voreinstellungen, deshalb
  öffnet kein Dienst in `root` einen Dialog. Achtung: esbuild teilt nach Dateien. Was `app.ts`
  oder `app.config.ts` importiert, landet mit der ganzen Datei im Start-Bundle, etwa
  `api/@angular/common.gen.ts` über den Store. Ein Token aus `@angular/material` holte früher Overlay
  und A11y mit.

Depots im UI (D3.6) unter `frontend/src/app/depots/`:
- `/depots` („Meine Depots“, Startseite nach der Anmeldung über `startGuard`) und
  `/depots/:depotId`, beide nur mit echter Sitzung (`ownerGuard`).
- Bewertung aus `valuation`, Bearbeiten mit `If-Match` (`HoldingsEditor`), Datei mit Abgleich
  (`ImportPanel`), Verlauf, Umbenennen, Archivieren. Seit D4.2 Composite mit Perzentil, Value
  und Quality je Aktie; Titel aus DAX/MDAX führen ins Titel-Detail. Seit D4.5 der Bereich
  „Analyse“ (`AnalysisPanel`, `GET /depots/{id}/analysis`), Texte in `ANALYSIS`, `SLICE`,
  `BOND_SPECIAL` (`depots/controls.ts`). Seit D5.4 der Bereich „Hinweise“ (`HintsPanel`) mit
  Disclaimer, „Zur Kenntnis genommen“ und den Dialogen „Schwellen“ (`HintParamsDialog`, Titel
  aus `GET /hints/catalog`) und „Zielallokation“ (`TargetDialog`), Texte in `HINTS`,
  `THRESHOLDS` und den Dialog-Konstanten, Einheiten und Gegenstände in `depots/hints.ts`. Seit
  D5.5 unter HIN-Q01/Q02 „Zum Vergleich“ (`COMPARISON`), wenn die Schwellen es einschalten.
  Seit D6.4 die Zeiträume von HIN-N01/N02 im Dialog „Schwellen“. Seit D6.5 der Bereich „News“
  (`NewsPanel`, Texte in `NEWS`, `NEWS_KIND`, `NEWS_PERIODS`): Hauptthemen zuerst,
  Erwähnungen eingeklappt, „neu seit dem letzten Besuch“ (setzt nach dem Laden die Marke),
  Links nur in einem neuen Tab mit `noopener noreferrer`. Seit D8.5 im `ImportPanel` die Wahl
  des Formats: das eigene oder ein Datei-Adapter aus `GET /bank/sources` (nur Dateien), Text je
  Format nach seinen Fähigkeiten (`FILE_FORMATS`, `IMPORT_TEXT`), `source` bei Abgleich und
  Übernehmen, Stand laut Datei und Anmerkungen; ohne depot-gateway nur das eigene Format.
  Seit D9.4b der Bereich „Bank“ eines verknüpften Depots (`BankPanel`, Texte in `BANK_PANEL`).
- Texte in `depots/controls.ts`, Begriffe in der Glossar-Gruppe „Depots“, Beträge über die
  Pipes `eur` und `dec`.
- Live-Aktualisierung über `user:<id>` fehlt noch (das Topic abonniert der WebSocket seit
  D9.4a, die Depot-Seiten laden darüber noch nicht neu).

Berichte im UI (D7.6b) unter `frontend/src/app/reports/`: `/reports` nur mit echter Sitzung
(`ownerGuard`), je Abo eine Karte, Dialog `SubscriptionDialog` (Termin, Bausteine, Depots,
seit D7.7 Sofortmeldung, `If-Match`), Vorschau und Archiv im `DigestViewDialog` (Mail im `iframe` mit leerem `sandbox`,
Muster-Klasse `.mail-frame`). Texte in `reports/controls.ts`, Begriffe in der Glossar-Gruppe
„Berichte“.

Bankverbindungen im UI (D9.4a) unter `frontend/src/app/bank/`: `/bank` („Banken“, nur mit echter
Sitzung, `ownerGuard`), je Verbindung eine Karte mit den Konten (`BankAccounts`, nur maskiert),
`ConnectionDialog` (anlegen nur mit einer Quelle der Art `bank`, umbenennen), Beenden mit
Rückfrage und der Abruf im `SyncDialog`: PIN nur in einem sicheren Kontext, aus dem Feld gelesen
und sofort geleert, nie in einem Signal; Stand im Takt (`SYNC_ENVIRONMENT`) und sofort über
`bank.sync.progressed` (`LiveStore.bankSyncs`, der `AuthStore` abonniert dafür `user:<id>`).
Überall `READ_ONLY`. Texte in `bank/controls.ts`, Begriffe in der Glossar-Gruppe „Bank“. Die
Testbank gibt es nur im Wegwerf-Stack (`docker-compose.e2e.yml`, `frontend/e2e/bank.spec.ts`).
Seit D9.4b lädt `/bank` alle Depots (auch archivierte): am Depotkonto das verknüpfte Depot mit
Kasse, „Mit Depot verknüpfen“ und „Ändern“ im `LinkDialog` (`PUT /depots/{id}/bank-link`, nur
aktive Depots ohne Verknüpfung, Kasse als Schalter `mat-slide-toggle`, standardmäßig aus, nur
Verrechnungskonten, die kein anderes Depot als Kasse hat; bei einer Verknüpfung nur die Kasse),
„Lösen“ mit Rückfrage. Im Depot der Bereich „Bank“ (`depots/bank-panel.ts`, nur mit
`bank_link`): Verbindung, Depotkonto, Kasse, letzter Stand von der Bank und der Abruf im
`SyncDialog` mit `depot`. Der wartet nach dem Abruf im Takt bis `takeoverMs` (20 s) auf das
Ergebnis dieses Abrufs im Depot (seit D9.6b, `GET …/bank-imports?sync_id=`, schließt so lange
nicht) und zeigt den neuen Depotstand mit dem Abgleich (neu, geändert, entfallen, gleich, aus dem
Verlauf), die nicht erkannten Zeilen mit Grund, die Meldung, den neueren Abruf, dass keins kam
oder dass die Depots nicht erreichbar waren. Seit D9.6b nennt der Bereich „Bank“ den letzten
Abruf; wurde er nicht übernommen, denselben Hinweis (`bank/bank-import.ts`, `BankImportResult`,
ab `REJECTED_FOLD` Zeilen eingeklappt), Texte in `IMPORT_OUTCOME`.

**Gestaltung des UI nach dem Styleguide** ([docs/architecture/styleguide.md](docs/architecture/styleguide.md)):
Farben nur aus `--mat-sys-*`, ihre Werte stehen allein in der Papier-Palette
`frontend/src/styles/_paper.scss` (nur Grautöne, Track G; `tests/test_frontend_styles.py` prüft das).
Abstände, Schrift und wiederkehrende Maße nur aus `--va-*`
(Maße eines einzelnen Layouts stehen kommentiert in dessen SCSS). Was auf zwei Seiten
vorkommt, ist eine Muster-Klasse in `frontend/src/styles/_patterns.scss` oder eine Komponente in
`frontend/src/app/shared/ui/` (Seitenkopf, Status, Value-Trap, Rückmeldung); die SCSS einer Seite
enthält nur Einmaliges. Werte zeigen die Pipes aus `shared/format.ts` (auch Datum und „–“), den
Lade- und Fehlerzustand `loaded`/`loadError` aus `shared/resource.ts`. Das Start-Bundle bleibt
unter 500 kB (sonst bricht der Build): Was nur Ansichten brauchen, importieren die Ansichten. Fehlt
ein Baustein, kommt er zuerst in den Styleguide.

**yfinance-Feldnamen** stehen ausschließlich in den Tabellen am Kopf von
`services/market-data/src/va_market_data/adapters/yahoo.py`:
- `FIELD_MAP`: Zeilen der Abschlüsse
- `STATEMENT_FIELDS`: Attribute der Jahresabschlüsse (`income_stmt`, `balance_sheet`, `cashflow`)
- `INFO_FIELDS`: Schlüssel in `info` (`marketCap`, `currentPrice` …), Reihenfolge = Vorrang
- `FX_FIELDS`: Aufbau des FX-Symbols (`…=X`) und das Feld `lastPrice` in `fast_info`
- `CONSENSUS_FIELDS`, `QUARTERLY_FIELDS` und `PRICE_FIELDS`: Zusatzdaten (ADR-0010), seit
  D2.3 auch Schlusskurs im Sammelabruf und Währung in `fast_info`
- `SEARCH_FIELDS` und `SEARCH_TYPES`: Treffer von `yf.Search` (D2.1)
- `FUNDS_FIELDS` und `FUNDS_ASSET_CLASSES`: `funds_data` der ETFs anderer Anbieter (D2.4)
- `NEWS_FIELDS` und `NEWS_COMPANY_WIRES`: Meldungen von `get_news` (D6.2, yfinance ≥ 1.8)

yfinance benennt unangekündigt um ("Total Revenue" → "TotalRevenue") – wenn
das passiert, ist dort die einzige zu ändernde Stelle.

**Konfiguration kommt aus Pydantic Settings**, niemals aus eingebetteten
Konstanten. Wenn du eine Konstante brauchst und sie könnte sich je nach
Deployment unterscheiden, geh durch `Settings`. Jedes Feld gehört in die Settings seines
Service (`va_<service>.entrypoints.settings`, gemeinsame Felder in
`va_platform.service.ServiceSettings`). `src.config.Settings` erbt alle drei und ergänzt nur, was
allein der Batch braucht. Ein neues Feld braucht auch einen Eintrag beim Dienst in
`docker-compose.yml`, denn die Services bekommen nur die Variablen, die dort stehen (keine
`env_file`). Leer heißt dort Standardwert. Ausnahme seit P2b.3 (ADR-0009): Die fachlichen
Scoring-Parameter stehen in den Profilen. `VALUE_WEIGHT`, `QUALITY_WEIGHT` und `MIN_MARKET_CAP`
sind nur die Startwerte für das Profil „Standard“. Passwörter und Schlüssel stehen in
`.env.example` mit einem Platzhalter `bitte-aendern…`; damit startet nichts (S12,
`va_platform.placeholders`, geprüft in `va_platform.service._main`, web-api, `src.db.migrate`,
Batch und Worker). Ein neues Geheimnis muss einen Container erreichen, der es prüft
(`tests/test_compose.py`).

**Magic Numbers im Scoring gehören in die Profil-Parameter**: Felder, Grenzen und Regeln stehen
im Contract `ProfileParamsV1` (`va_contracts.profile`, seit P3.3, das web-api braucht ihn für
OpenAPI), `ScoringProfileParams` in `va_scoring.domain.profile` erbt davon und bildet über
`to_config()` auf `ScoringConfig` ab. Ein neuer
Schwellwert bekommt einen Standardwert, gespeicherte Profile ohne ihn erhalten ihn beim Lesen.

**Universum-Quellen: iShares → Deka → Fallback-CSV** (Kette in
`va_market_data.application.universe`, Quellen in `va_market_data.adapters`,
Verdrahtung mit dem CSV-Pfad in `va_market_data.entrypoints.service.live_universe`).
Wikipedia wurde ersetzt, weil die englische MDAX-Seite nachweislich veraltet
war und die deutsche keine Ticker hat. Jede Live-Quelle wird hart validiert
(lesbares JSON/XLSX, exakt 40/50 Aktien; iShares zusätzlich Stichtag
plausibel und ≤ 10 Tage – die Deka-Datei enthält kein Datum, der Report
zeigt dann „ohne Stichtag“). Die undokumentierte iShares-API brach im
Sept. 2026 schon einmal still (HTML mit HTTP 200). Abweichungen zur CSV
werden über Symbol + Index + ISIN erkannt, also auch Auf-/Abstiege.
Recherche und Abwägung: `docs/research/dax-mdax-datenquellen/bericht.md` (Rohnotizen unter `notizen/`).

**Fallback-CSV `data/dax_mdax_fallback.csv` (symbol,name,index,isin)** wird
von Hand gepflegt und nie automatisch überschrieben – sie ist das geprüfte
Sicherheitsnetz. Die ISIN ist der Schlüssel für die Deka-Quelle. Weicht die
Live-Quelle ab (Indexreview), zeigt der Mail-Report „Fallback-CSV pflegen“.

**Datenhaltung: PostgreSQL, Daten werden niemals gelöscht.** Die DB ist die
einzige Quelle der Wahrheit (keine Parquet-Caches, kein Housekeeping mehr).
Warum: Snapshots sind nicht rekonstruierbar – yfinance liefert nur den
aktuellen, teils nachträglich korrigierten Stand und maximal 4 Geschäftsjahre.
- Schemas = spätere Services: `batch`, `market_data`, `scoring`, `reporting`, dazu seit P4.4
  `web` (Projektionen des web-api, seit P4.9 auch die Lesemodelle für REST), seit D1.1
  `identity` (Konten und Sitzungen, persönliche Daten), seit D3.1 `portfolio` (Depots), seit
  D7.5 `digest` (Depotberichte) und seit D9.1 `bank` (Bankverbindungen). Alle stehen in
  `APP_SCHEMAS` (Löschschutz, Migrationen). Die Grants für `va_app` und `va_read` gelten nur für
  `SCHEMAS` in `va_platform.db.ddl`; `identity`, `portfolio`, `digest` und `bank` stehen dort
  bewusst nicht.
  Fremdschlüssel nur innerhalb eines Schemas, dazwischen Verweis per ID
  (`tests/db/test_schema_boundaries.py` prüft Modelle und migrierte DB).
- Jedes Schema gehört einem Modul, Modelle und Repository liegen dort unter
  `adapters/postgres/`: `market_data` → `va_market_data`, `scoring` → `va_scoring`,
  `reporting` und `digest` → `va_notification`, `web` und `identity` → `va_web_api`,
  `portfolio` → `va_portfolio`, `bank` → `va_depot_gateway`,
  `batch` → `src/db` (Ablaufsteuerung). Basis,
  Engine/Session und DDL-Helfer stehen in `va_platform.db`. Die Alembic-Historie
  ist eine; `src/db/models/__init__.py` sammelt alle Modelle für sie, außer denen von
  `bank` (depot-gateway steht nicht im App-Image, siehe oben).
- Die DB erzwingt „niemals löschen“ selbst (`va_platform.db.ddl`): Trigger gegen
  DELETE/TRUNCATE auf jeder Tabelle, Faktentabellen zusätzlich gegen UPDATE.
  Einzige UPDATEs: einmaliger Abschluss von `batch.run`/`market_data.fetch_run`
  (das UPDATE muss `finished_at` setzen, Migration `0005`), das Nachtragen einer
  ISIN und das einmalige Setzen von `published_at` in der Outbox (Trigger `va_guard_outbox`,
  `va_app` hat nur dieses Spaltenrecht). Projektionen sind veränderlich, aber nie löschbar
  (`MUTABLE_TABLES`, heute `web.run_status`). Einzige Ausnahme vom Löschverbot (ADR-0012, D1.6):
  `python -m src.erase_user <name> --by <admin> --yes` (seit D3.1) löscht auf Wunsch einer
  Person ihre Zeilen in `portfolio`, seit D7.5 in `digest`, seit D9.1 in `bank` (SQL-Funktion
  `bank.erase_user` aus Migration 0041, `EXECUTE` nur der Besitzer) und dann in `identity`
  (`erase_user` je Besitzer, Rolle des
  Besitzers aus `DATABASE_OWNER_URL`, Container `value-analyzer`). Es schaltet `va_no_delete` nur
  in seiner Transaktion ab und protokolliert ohne Inhalte in `identity.erasure_log`.
  `python -m va_web_api.admin erase-user` (D1.6) löscht nur das Konto. Ein neuer Besitzer
  persönlicher Daten bekommt sein eigenes `erase_user` und einen Platz in `src.erase_user`. Rollen: `va_app` ohne DELETE, `va_read` nur SELECT (LAN-Auswertungen), `va_profiles`
  nur Profile lesen und Versionen/Aktivierungen anfügen (web-api ohne NATS, `make api`), `va_web` nur im Schema
  `web` lesen, anfügen und `run_status` ändern (web-api, P4.4, `VA_WEB_PASSWORD`), seit P4.7 dazu
  Runs in `batch.run` anlegen und einmal abschließen. Seit P5.3 je Service eine Rolle nur fürs
  eigene Schema (`va_market_data`, `va_scoring`, `va_notification`, `SERVICE_ROLES`,
  `VA_<SERVICE>_PASSWORD`); `va_app` bleibt für den Batch im Prozess. Seit D1.1 `va_identity`:
  liest und fügt nur im Schema `identity` an (`identity_grant_statements`, `VA_IDENTITY_PASSWORD`),
  keine andere Rolle sieht es. Seit D3.1 ebenso `va_portfolio` im Schema `portfolio`
  (`portfolio_grant_statements`, `VA_PORTFOLIO_PASSWORD`), seit D9.1 `va_bank` im Schema `bank`
  (`bank_grant_statements`, `VA_BANK_PASSWORD`, nur depot-gateway). Eine Rolle, die nach
  dem ersten Start dazukommt, legt `python -m src.db.migrate` an (`db/init` läuft nur einmal).
- Abdeckung (D2.2): Aktien außerhalb des Referenzuniversums, die in Depots stehen
  (`market_data.coverage_version`/`coverage_item`). Seit D3.3 meldet portfolio die Menge der ISINs
  (`portfolio.coverage.changed`: bei Änderung, beim Start und täglich, ohne Nutzer und Mengen).
  market-data übernimmt bekannte Einträge, löst neue auf (eigene Wertpapiere, sonst FIRDS und
  OpenFIGI, `follow_portfolio`), übergeht ältere Meldungen und frischt die Stammdaten neuer
  Wertpapiere sofort auf. `python -m va_market_data.coverage` bleibt für Tests und Notfälle.
  Der Wochenlauf der Services holt sie im selben Abruf
  mit `fundamental_snapshot.role = 'coverage'` und schickt sie in `covered[]`. Alle
  bestehenden Lesewege (`get_snapshots_df`, Backfill, Replay, Vorschau, Rescore) sehen nur
  `role = 'universe'`; Ranking, CSV und Mail bleiben gleich. Der Batch im Prozess kennt keine
  Abdeckung.
- Einordnung (D4.1, [analyse.md](docs/architecture/depot/analyse.md#aktien-einordnung)): scoring
  ordnet `covered[]` und die Universumstitel unter dem Größenfilter ins Referenzuniversum ein
  (`va_scoring.domain.placement.place()`): je Titel die Ränge, die er hätte, wenn man ihn allein
  hinzufügte, mit denselben Regeln wie `score()`, ohne Größenfilter. Ergebnis in
  `scoring.run.completed` (`placements[]`) und `scoring.placement`; die Ranking-Zeilen tragen
  `isin` und `composite_percentile` (nicht in `to_flat`). Ranking, CSV und Mail bleiben gleich
  (`tests/test_golden_placement.py`). Scheitert die Einordnung, fehlt sie, der Lauf nicht.
  Seit D4.6 sofort für neue Aktien der Abdeckung: market-data holt sie gleich
  (`fetch_added`, höchstens 10, `market_data.coverage_fetch`, `marketdata.coverage.fetched`),
  scoring ordnet sie gegen den jüngsten Bewertungslauf ein (`CoverageFetchedHandler`,
  `latest_reference`, `scoring.placements.updated`), portfolio übernimmt sie.
- Tageskurse (D2.3): An Handelstagen 22:30 stößt das web-api `marketdata.prices.requested` an
  (`PriceScheduler`, `web.price_request`, `WEB_API_PRICE_SCHEDULE`). market-data holt die
  Schlusskurse der Abdeckung per Sammelabruf (`yf.download`), rechnet Pence in Pfund um,
  speichert sie in `market_data.price_run`, `daily_close` (je ISIN, Quelle und Tag einmal) und
  `fx_daily` und meldet `marketdata.prices.completed`. Die Währung eines Symbols kommt aus
  früheren Kursen, sonst einmal von Yahoo; ohne Währung fehlt der Kurs (nie geraten). Seit D2.5
  kommen die Anleihen der Abdeckung aus der Kursliste der Bundesbank (`collect_bond_prices`,
  eigener `price_run` mit Quelle `bundesbank`, Kurs in Prozent vom Nennwert, Notierung `%`, im
  Event `percent_of_par`); andere Anleihen fehlen mit ISIN.
- Stammdaten und ETF-Daten (D2.4): Nach Universum und Abdeckung frischt der Wochenlauf die
  Stammdaten der Abdeckung auf (`refresh_securities`: ESMA FIRDS, bei ETFs zuerst iShares mit
  allen Positionen, sonst yfinance `funds_data` mit den zehn größten, als unvollständig
  gekennzeichnet) und schickt sie vor `snapshot.completed` als `marketdata.securities.updated`
  (höchstens 50 je Event, ETFs ohne die ganze Liste). Die Zusammensetzung steht in
  `market_data.etf_composition` (je ISIN, Quelle und Stand einmal, Positionen spaltenweise). Eine
  vollständige Liste bis 31 Tage geht vor einer frischen unvollständigen. Ein Ausfall kostet nur
  das Wertpapier oder die Events, nie den Wochenlauf; nach 10 Minuten (`REFRESH_BUDGET`) gilt
  nur noch Gespeichertes, damit der Watchdog den Abruf nicht abbricht.
- News (D6.2, [news.md](docs/architecture/depot/news.md)): `collect_news` fragt je Quelle
  (Port `NewsProvider`, heute `YahooNews`) die Aktien der Abdeckung ab, normiert
  (`va_market_data.domain.news`: Auszug höchstens 300 Zeichen, nie Volltext), fasst Duplikate
  zusammen (kanonische URL oder Schlagzeile, Quelle und Tag) und ordnet über die Symbole zu, die
  die Quelle nennt (Relevanz Hauptthema oder Erwähnung). Speicher `market_data.news_fetch_run`,
  `news_item`, `news_link`; ein Ausfall kostet nur die Quelle oder das Wertpapier. Seit D6.3
  im Takt: Das web-api stößt um 6, 10, 14, 18 und 22 Uhr `marketdata.news.requested` an
  (`NewsScheduler`, `web.news_request`, `WEB_API_NEWS_SCHEDULE`), market-data holt die letzten
  7 Tage und meldet nur Neues in `marketdata.news.collected` (höchstens 100 je Event, nur über
  Wertpapiere). Seit D6.6 GDELT als Ersatzquelle (`GdeltNews`, `fallback`): nur Aktien ohne
  Treffer bei yfinance, Zuordnung über den Namen in der Schlagzeile (`name_matches`,
  `matched_by = name`), ein 429 beendet den Abruf; `NEWS_GDELT=false` schaltet sie ab.
  Seit D6.7 die Mail-Alarme von EQS aus einem eigenen Postfach (`EqsNews`, zwischen yfinance und
  GDELT, nur mit `EQS_IMAP_HOST`, `…_USER`, `…_PASSWORD` und `EQS_AUTHSERV_ID`): IMAP über TLS
  nur lesend (`ReadOnlyImap`, nur `EXAMINE` und `BODY.PEEK[]`), nur Mails, die der oberste Kopf
  `Authentication-Results` des eigenen Anbieters als EQS bestätigt, Art aus dem Präfix, ISIN aus
  dem Text (`matched_by = disclosure`, Konfidenz 1,0); im Log nur Anzahlen und Typen.
- Neu-Berechnungen erzeugen neue Zeilen (z.B. neuer `scoring_run` auf alten
  Abruf), nie Überschreibungen. Abschlusswerte sind versioniert
  (`statement_value`: neue Zeile nur bei geändertem Wert → Restatements sichtbar,
  Abfrage „Stand zu Datum X“ über `get_statements_as_of`).
- Scoring-Profile (ADR-0009, seit P2b.1) liegen in `scoring.profile`, `profile_version` und
  `profile_activation`, alle nur zum Anfügen. Aktiv ist die jüngste Aktivierung. Der Handler
  von scoring legt beim ersten Bewertungslauf „Standard“ v1 aus den ENV-Werten an, seit F2.5b
  dazu v2, und aktiviert v2 (`StoredProfile`). Er rechnet seit P2b.3 immer mit der aktiven
  Version.
  `scoring_run.profile_id`/`profile_version` halten fest, welche das war.
- Outbox und Inbox (P4.2, Migration `0009`): Jedes Schema hat `outbox` und `inbox`. Die Modelle
  legt der Besitzer mit `OutboxMixin`/`InboxMixin` an (`ScoringOutbox` usw.), die Logik steht in
  `va_platform.messaging` (`Outbox`, `OutboxRelay`, `Inbox`). Events gehen mit den Fachdaten in
  einer Transaktion in die Outbox, empfangene Events über `Inbox.process_once`. Seit P4.3b nutzt
  sie der `ReliableBus` je Service (`src/composition.py`, `Adapters.messaging`):
  - Inbox-Eintrag und Folge-Events kommen in einer Transaktion in die Outbox.
  - Die Fachdaten schreibt der Handler kurz davor selbst, das ist die pragmatische Variante.
  - Dazu kommen fachliche Sperren: Der Abruf des Tages wird wiederverwendet, und für einen
    Bewertungslauf geht höchstens eine Report-Mail raus (`ReportStore.delivered_report`).
- Zugriffe nur über die Repositories der Module (`get_*`/`write_*`,
  bewusst ohne delete). Jeder Titel wird sofort nach dem Abruf gespeichert.
- Migrationen (Alembic, `migrations/`) sind nur additiv; jede neue Tabelle
  braucht `protect_table()` – `tests/db/test_protection.py` prüft das.
- Ist die DB nicht erreichbar, bricht der Lauf mit Exit 4 ab: ohne
  Speicherung kein Report; ein manueller Nachlauf am selben Tag reicht.

**Robustheit vor Performance**: yfinance fällt regelmäßig aus, gibt
inkonsistente Daten zurück, ETF-Anbieter bauen Websites um. Jeder externe Call hat
Retry+Fallback. Lieber einen Ticker verlieren als den ganzen Batch.

**Python 3.14**: Die Version steht in `requires-python` der `pyproject.toml`
(Root und jedes Workspace-Mitglied), in `.python-version` und im `FROM` des
Dockerfiles. Ruff, Pyright und die CI leiten sie davon ab. Ab 3.14 schreibt der
Formatter Ausnahmen ohne Klammern (`except TypeError, ValueError:`, PEP 758).
Das fängt beide Typen ab und ist kein Python-2-Binding.

## Entscheidungen und Arbeitsweise

Der Umbau zu ereignisgetriebenen Services ist umgesetzt (Phasen 0 bis 5 der
[Roadmap](docs/architecture/roadmap.md)). Track G hat das UI neu gestaltet (Papier-Design,
Tooltips aus dem Glossar, [Spec](docs/architecture/ui-neugestaltung.md), abgenommen am
06.11.2026). Offen ist Track F: ADR-0010 sammelt Daten,
ADR-0011 ist angenommen und wird in F2/F3 umgesetzt. Track D (Depots, mehrere Nutzer, nur lesende Bankanbindung) liegt
als Spezifikation vor ([docs/architecture/depot/](docs/architecture/depot/README.md)). ADR-0012
bis ADR-0014 sind seit 06.11.2026 angenommen (ADR-0012 ersetzt ADR-0007). Umgesetzt ist D1
(D1.1 bis D1.6: Konten, Sitzungspflicht, WebSocket je Nutzer, Anmeldung und Nutzerverwaltung im UI,
HTTPS über DSM, NATS-Nutzer je Dienst, Mail-Bestätigung, Datenexport, Löschkommando), D2
(Wertpapiere, Abdeckung, Tageskurse, ETF- und Anleihedaten) und von D3 der Dienst portfolio mit
Depots und Depotständen (D3.1) samt Endpunkten im web-api (D3.2), der Abdeckung aus den
Depots (D3.3), der Bewertung (D3.4), der Datei im eigenen Format (D3.5) und der Oberfläche
„Meine Depots“ (D3.6), D3 damit fertig. Das
Zertifikat für die NAS wählt der User (Runbook: beide Wege).
Entscheidungen: `docs/adr/` (ADR-0001 bis ADR-0014), Recherche: `docs/research/`. Dieses Dokument beschreibt den **Ist-Stand**. Bei
Widersprüchen gelten die ADRs. Pläne und Recherche-Ergebnisse werden in `docs/`
fortgeschrieben, nicht nur im Chat besprochen.

**Arbeitsweise:** Umgesetzt wird in Arbeitspaketen nach dem Zyklus
Test → Implementierung → Grün → Review
(`docs/architecture/implementierungsplan.md`):
1. Tests zuerst.
2. Code, bis die neuen Tests grün sind.
3. Die komplette Prüfkette läuft durch (`make check` und `make test-db`).
4. Review des Diffs.

Gemergt wird erst nach Abnahme durch den User. Abgehakt wird in
`docs/architecture/roadmap.md`.

**Grenzen der Zielhardware** (Synology mit Celeron J4125, ADR-0008):
- Kein AVX/AVX2: keine Pakete, die x86-64-v3 voraussetzen. Nach jedem
  Dependency-Upgrade (`make lock`/`make upgrade`) und vor dem Deployment
  `make check-j4125` ausführen; die CI macht dasselbe bei jedem Push. Das baut
  die Stufe `j4125-check` des Dockerfiles (App-Image plus QEMU) und startet
  Python darin mit einem CPU-Modell ohne AVX (Denverton). Ein Paket, das AVX
  braucht, bricht dort mit „Illegal instruction“ ab.
- DSM-Kernel 4.4: Images entstehen nur in der CI (`linux/amd64`, Job
  „Docker Build + J4125-Pruefung“) und liegen in GHCR. Seit P5.1 sind das das App-Image
  (`value-analyzer`), `va-frontend` und je Service ein Image (`va-market-data`, `va-scoring`,
  `va-notification`, `va-web-api`, Dockerfile-Stufen mit `uv sync --package`). Sie enthalten
  dieselben Pakete wie das App-Image, dessen J4125-Prüfung deckt sie mit ab. Ausnahme seit D9.2
  ist `va-depot-gateway` (python-fints, cryptography): `make check-j4125` und die CI prüfen es
  in der eigenen Stufe `j4125-check-depot-gateway`. Seit D11.1 steht `cryptography` über `fido2`
  auch im App-Image; dessen Prüfung rechnet ES256 und EdDSA. Die NAS zieht sie
  (`make pull`) und baut nichts selbst. Node/Bun laufen nie auf der NAS.
- Ohne root (S01): Jedes eigene Image endet mit `USER 10001:10001` (`va`), Compose startet die
  Container mit `read_only`, `cap_drop: ALL` und `no-new-privileges` (Anker `x-hardening`).
  Schreiben geht nur nach `/tmp` (tmpfs, `XDG_CACHE_HOME` für yfinance) und in Volumes; wer
  `./data` oder `./logs` braucht, läuft als `VA_UID:VA_GID`. Ein neuer Schreibpfad braucht ein
  Volume oder tmpfs, `docker/service_smoke.sh` startet die Images in der CI so.

## Was NICHT in dieses Projekt gehört

- Backtesting/Performance-Tracking. Das ist ein **Screener**, kein Backtest.
  Wenn das gewünscht wird, separate Pipeline mit `vectorbt`.
- Sektor-relatives Ranking. Aktuell global. Wäre für Banken/Versicherer
  sauberer, aber bei 90 Werten zu wenig Daten pro Sektor.
- Echtzeit-Daten oder Intraday. Wöchentlicher Batch reicht für
  Fundamentaldaten, die sich quartalsweise ändern. Der geplante WebSocket
  im web-api synchronisiert nur die UI und streamt keine Kurse.
- Ein separates Dependency-Injection-Framework. `Depends` von FastAPI und die
  Composition Roots (`entrypoints/service.py`, `src/composition.py`) reichen.

Früher stand hier auch „Microservices/Message Queues“. Das ist durch
ADR-0001 und ADR-0002 aufgehoben.

## Wenn du was änderst

**Neuer Scoring-Faktor**:
1. Feld in passende `*Metrics`-Dataclass in `va_market_data.domain.fundamentals`
2. Berechnung als reine Funktion in `va_market_data.domain.metrics`
   (`Metrics`, `compute_metrics`), Test unter `services/market-data/tests/`.
   Der Feldname muss in `Metrics` und in der Dataclass gleich sein, ein Test
   prüft das
3. Feld im Contract `FundamentalsV1` (`va_contracts`) und dessen
   Schema-Golden-Files unter `tests/golden/contracts/v1/` (additiv)
4. Auslesen der Rohwerte in `va_market_data.adapters.yahoo.fetch_one()` (`StatementFigures`
   bzw. `MarketFigures`; `FIELD_MAP` bzw. `INFO_FIELDS` erweitern, falls yfinance-Roh-Feld
   nötig). Vergleicht der Faktor Jahre miteinander, rechnet er mit `StatementFigures.years`
   (`FiscalYear` nach Stichtag, seit F2.1), nicht mit `_latest`
5. Eintrag im Katalog (`VALUE_FACTOR_CATALOG` bzw. `QUALITY_FACTOR_CATALOG` in
   `va_scoring.domain.scoring`) und derselbe Schlüssel im Literal `ValueFactorKey` bzw.
   `QualityFactorKey` (`va_contracts.profile`), ein Test hält beide gleich, dazu Name und
   Methodik-Hinweis in `FACTOR_INFO` (`va_scoring.domain.profile`, für das UI, mit Richtung und
   Rolle höchstens 200 Zeichen). In die Standardauswahl (`DEFAULT_VALUE_FACTORS` und
   `DEFAULT_VALUE_FACTOR_KEYS` bzw. die Quality-Gegenstücke) nur, wenn das Profil „Standard“ ihn
   sofort nutzen soll; sonst schaltet ihn erst eine neue Profil-Version ein. Gehört er zu den
   Kennzahlen, die bei Finanzwerten nichts aussagen, auch nach `INDUSTRY_RULE_EXCLUDED`. Ein
   Value-Faktor, der kein Multiple ist und negativ sein darf, gehört nach `NON_MULTIPLE_FACTORS`
6. Spalte in `FundamentalSnapshot` (`va_market_data.adapters.postgres.models`) und in der
   Projektion `web.snapshot_row` (`va_web_api.adapters.postgres.models`), eine Migration für
   beide (nur additiv) – sonst lehnt `write_snapshot` die unbekannte Spalte ab. Dazu die
   Projektion (`va_web_api.projections`), `src/db/backfill.py`, beide Lesewege
   (`va_web_api.read`, `va_web_api.read_models`) und die Antwortmodelle (`va_web_api.models`,
   Pflichtfeld). OpenAPI-Snapshot und TS-Client ändern sich mit (`make ui-api`)
7. UI: Eintrag im Glossar und in `FIELD_FACTOR` (`frontend/src/app/shared/glossary/`), Format in
   `FACTOR_FORMAT` (Ranking) und eine Kennzahl im Titel-Detail
8. Test in `services/scoring/tests/test_scoring.py`, Golden-Files der Kennzahlen
   (`tests/golden/metrics/`) bewusst mit `--update-golden` erneuern. Ein Faktor im Composite
   verschiebt das Ranking, dann auch die Replay-Fixtures (`tests/test_replay_fixtures.py`)

**Neues Universum (z.B. Stoxx 600)**:
1. Quelle als Adapter in `va_market_data.adapters` (Klasse mit `name` und
   `load()`, Port `UniverseSource`; URL-Konstanten am Dateikopf), Soll-Anzahl
   in `UniverseConfig.expected_counts`, Reihenfolge der Kette in
   `va_market_data.entrypoints.service.live_universe`
2. Fallback-CSV in `data/` inkl. ISIN-Spalte
3. ENV `UNIVERSE` in `va_market_data.entrypoints.settings` um neuen Literal-Wert erweitern
4. Filter im Handler von market-data (`RunRequestedHandler`, heute `dax_only`) und
   seine Verdrahtung in `va_market_data.entrypoints.service.wire`
5. Währung prüfen: `MIN_MARKET_CAP` wird mit der Marktkapitalisierung in Handelswährung
   verglichen (Yahoo `marketCap`). Das stimmt, solange das Universum nur `.DE`-Titel (EUR)
   hat. Ein Universum mit anderen Währungen braucht vorher eine Umrechnung.

**Neues Workspace-Mitglied** (Paket oder Service, ADR-0004):
1. Verzeichnis unter `packages/` oder `services/` mit `pyproject.toml`
   (Name `va-<name>`, Build-Backend `uv_build`), Code unter `src/va_<name>/`, Tests
   unter `tests/`. Nutzt es `va-contracts` oder `va-platform`, stehen diese in seinen
   `dependencies` und in seinem eigenen `[tool.uv.sources]` (`workspace = true`)
2. Root-`pyproject.toml`: als Laufzeitabhängigkeit in `[project] dependencies` (der Batch
   importiert es) und unter `[tool.uv.sources]` (`workspace = true`), Import-Name in
   `known-first-party`. Ein Dienst, den der Batch nicht laden darf (depot-gateway), steht
   stattdessen in der Gruppe `dev`
3. Tests: Pfad in `[tool.pytest.ini_options] testpaths`, sonst sammelt pytest sie still
   nicht
4. Coverage: Import-Name in `[tool.coverage.run] source` und als `--cov=va_<name>` in
   `make test-cov` (`Makefile`) und im Pytest-Schritt von `.github/workflows/ci.yml`
5. import-linter: Import-Name in `root_packages` und in die passenden Verträge
6. Dockerfile: seine `pyproject.toml` beim ersten `uv sync` einbinden, sonst scheitert
   `--locked`, und `--refresh-package va-<name>` beim zweiten, sonst baut uv aus dem
   Cache einen alten Stand ins Image
7. `make lock`

**Neue Mail-Empfänger**: `MAIL_TO` ist heute Single-Recipient. Wenn mehrere,
auf Liste umstellen (`pydantic.EmailStr` → `list[EmailStr]`, `;`-getrennt
parsen), `SmtpConfig` in `va_notification.adapters.smtp` und `smtp_config` in
`va_notification.entrypoints.service` anpassen. Dazu `NotificationConfig.recipient`
(`va_notification.entrypoints.handlers`, gesetzt in `va_notification.entrypoints.service.wire`):
Es landet im Versandprotokoll. Eine Mail an eine andere Adresse geht schon heute über
`ReportSender.send(..., recipient=, text=)` (D1.6, Bestätigungsmail).

## Externe Quellen, von denen wir abhängen

- **yfinance** (Yahoo Finance): kostenlos, kein Vertrag. Kann jederzeit
  rate-limiten oder umbenennen. Wenn das chronisch wird, Wechsel zu FMP
  oder EODHD über einen neuen Adapter hinter dem Port `FundamentalsProvider`. Achtung:
  yfinance verschluckt Fehler standardmäßig (`config.debug.hide_exceptions`)
  und liefert dann leer, auch bei einem Rate-Limit. Abrufe, die Retry oder
  Abbruch brauchen, laufen deshalb in `_yahoo_errors_raised()`: Jahresabschlüsse,
  Quartale, Aktienanzahl und Kurse. Der Konsens erkennt geloggte HTTP-Fehler über
  `_YfErrorCapture`. `info` bleibt bewusst außen vor, dort verschluckt yfinance nur
  HTTP-Fehlerantworten (Begründung an `_ticker_data`). Tests dafür modellieren
  dieses Verhalten (siehe `_SwallowingTicker`), statt direkt aus dem Attribut zu
  werfen.
- **iShares-Holdings (EXS1/EXS3)**: undokumentierte Frontend-API von
  BlackRock, liefert Ticker + ISIN. Kann jederzeit umziehen – dann URL/Params
  am Kopf von `va_market_data/adapters/ishares.py` anpassen. Seit D2.4 auch die Fondsliste des
  Produkt-Screeners (ISIN → `portfolioId`, TER, Volumen, Ausschüttung, rund 3,8 MB) und die
  Positionen jedes iShares-Fonds der Abdeckung (`IsharesFunds`).
- **Deka-ETF-XLSX**: Blatt „Indexzusammensetzung“, nur ISIN/WKN.
- **Bundesbank, Kurse der Bundeswertpapiere** (seit D2.5): Monatsdatei (XLSX, ein Blatt je
  Handelstag) über die Seite „Kurse und Renditen“; URL, Muster der Links und Spalten nur am Kopf
  von `va_market_data/adapters/bundesbank.py`.
- **OpenFIGI**: ISIN → Xetra-Ticker für Neuaufnahmen, die noch nicht in der
  CSV stehen; ohne API-Key (10 ISINs pro Request). Seit D2.1 auch Name, Anlageklasse und
  Listings je ISIN für die Suche (`OpenFigiLookup`). Zur WKN liefert OpenFIGI keine ISIN;
  market-data rechnet die deutsche ISIN aus (`DE000` + WKN + Prüfziffer).
- **ESMA FIRDS** (seit D2.1): Stammdaten je ISIN (CFI-Code, LEI, Anleihe-Ausstattung) über
  die Suche des Registers, nicht als API dokumentiert, ohne Schlüssel. Die Feldnamen stehen
  nur in `FIELDS` am Kopf von `va_market_data/adapters/firds.py`.
- **GDELT DOC 2.0** (seit D6.6): Ersatzquelle der News, frei mit Quellenangabe, höchstens eine
  Anfrage je 5 s und streng gedrosselt (HTTP 429 mit Text). URL, Felder und Parameter nur am Kopf
  von `va_market_data/adapters/gdelt.py`.
- **EQS News, Mail-Alarme** (seit D6.7): Watchlist auf eqs-news.com (kostenlos), Alarme in ein
  eigenes Postfach. Der Aufbau der Mails ist nicht dokumentiert; Präfixe, Domains und der
  Aufbau von Text und Links nur am Kopf von `va_market_data/adapters/eqs.py`. Das Impressum von eqs.com untersagt Text- und
  Data-Mining ohne Zustimmung: gespeichert werden nur Schlagzeile, Link, Art und Zeitpunkt.
- Keine dieser Quellen erlaubt automatisierten Abruf ausdrücklich; robots.txt
  sperrt die genutzten Pfade nicht. Private Nutzung, 1× pro Woche.
- **Gmail SMTP**: kostenlos bis ~500 Mails/Tag; App-Passwort erforderlich.
- **Healthchecks.io** (optional): Free-Tier reicht für einen wöchentlichen
  Check; alternativ Self-Hosted oder gar nicht.

## Qualitätssicherung

`make check` läuft Ruff + Pyright + import-linter + Pytest. CI auf GitHub Actions macht
dasselbe bei jedem Push auf `main` und `feat/**` sowie bei Pull Requests.
Die Tests der Module liegen bei ihnen (`services/*/tests/`, `packages/va-platform/tests/`:
Kennzahlen, Scoring, Report, Handler, Bus-Verträge), übergreifende unter `tests/`
(Golden-Master, Contracts, Batch-Ablauf, Config, DB). yfinance-Calls werden in
Tests *nicht* gemockt – die Funktionen, die nur abrufen, sind kein Teil
der Test-Suite (zu viel Mocking-Overhead, zu wenig Wert). Ausnahme sind die
Adapter der Zusatzdaten (Retry, Rate-Limit, Fehler): Sie laufen gegen kleine
Fakes, die das Verhalten von yfinance nachbilden, oder gegen echtes yfinance
mit gepatchter HTTP-Schicht (`YfData`), ohne Netz.

DB-Tests (`tests/db/`) laufen gegen ein echtes PostgreSQL, nicht gegen
SQLite oder Mocks – Trigger, Rollenrechte und `DISTINCT ON` sind der
eigentliche Prüfgegenstand. Jede Testfunktion bekommt eine frische DB aus
einer migrierten Vorlage (Löschen ist ja verboten). Ohne `TEST_DATABASE_URL`
werden sie übersprungen; lokal `make test-db-up && make test-db`, in CI
per Postgres-Service-Container. Genauso laufen die NATS-Integrationstests nur mit
`TEST_NATS_URL`: Provisionierung, `NatsBus`, die Bus-Vertragstests in ihrer NATS-Variante, die
Golden-Kette (`tests/test_pipeline_bus.py`) und der Batch über NATS (`tests/test_main_nats.py`).
Lokal `make test-nats-up && make test-nats`, in der CI ein Container mit `-js`.

**Replay-Regression** (`src/regression/`, P2b.0): Weil die DB nie löscht, ist jede gespeicherte
Woche ein Testfall. `python -m src.regression` (`make regression`) schickt die Snapshots eines
Abrufs durch die echten Handler von scoring und notification und vergleicht Scores, Faktor-Ränge
und CSV mit dem gespeicherten Bewertungslauf. Gerechnet wird mit der gespeicherten Konfiguration
des Laufs (seit F2.5, `run_config`): Ein Lauf mit „Standard“ v1 bleibt v1, einer mit v2 bleibt v2.
Felder, die es beim Lauf noch nicht gab, gelten mit ihrem Standardwert. Das Werkzeug schreibt nichts: Die Verbindung ist
schreibgeschützt (`create_db_engine(read_only=True)`). Echte Wochen liegen als Fixtures unter
`tests/fixtures/replay/` (Export mit `--export`) und laufen in der CI. Eine gewollte
Methodik-Änderung schreibt ihre erwarteten Werte mit `--update-golden` neu, wie beim
Golden-Master. Auf der NAS läuft `make regression` nach `make pull` und vor `make up`.

**End-to-End-Test** (U5, `docker/e2e.sh`, `make local-e2e`, in der CI im Docker-Job): Ein Lauf
mit der Replay-Fixture aus `docker/e2e.env` läuft durch den ganzen Stack (seit P5.2 über NATS
und die drei Services, gestartet über `POST /api/v1/runs`; die CI nimmt die Images je Service). Dann prüfen
`tests/e2e/` (pytest, von außen über nginx und die Mailpit-API) und `frontend/e2e/` (Playwright,
Chromium unter `.local/playwright`), dass Mail, API und UI denselben Lauf mit den Werten der
Fixture zeigen. Die Browser-Tests verlangen eine leere Konsole: Ein CSP-Verstoß ist ein Fehler.
Ohne `E2E_BASE_URL` überspringen sich die Tests. Eine gewollte Methodik-Änderung erneuert
zuerst die Replay-Fixture (`--update-golden`), dann stimmt auch der E2E-Test wieder.

**Doku:** `tests/test_doc_links.py` prüft jeden relativen Link in den Markdown-Dateien,
auch Anker auf Überschriften. Wer eine Überschrift umbenennt, sieht dort, wer auf sie zeigt.

**Golden-Master der Mail** (`tests/test_golden_report.py`, Dateien unter
`tests/golden/`): Ein eingefrorener Datensatz
(`golden/input_fundamentals.json`, bewusst nicht die geteilte Fixture) läuft
durch `score()` und `build_report()`. Dabei gilt:
- HTML (je Zweig der Indexquelle) und Metadaten müssen byte-gleich bleiben.
- Die CSV muss inhaltlich gleich bleiben, Gleitkommazahlen mit Toleranz in
  der letzten Stelle.
- Format-Regeln: BOM, `;`, Dezimalkomma, LF.

Das ist das Sicherungsnetz für Umbauten, in Phase 1 dürfen sich die Dateien
nicht ändern. Ist eine Änderung an der Mail gewollt, die Dateien mit
`pytest tests/test_golden_report.py --update-golden` neu schreiben. Geänderte
Dateien melden sich dabei als „übersprungen“, und der Diff wird im Review
begründet. In der CI ist `--update-golden` verboten. `build_report` bekommt
dafür einen festen Zeitpunkt (`now=`), die CSV hat immer LF-Zeilenenden.

## Disclaimer

Dieses Werkzeug liefert eine quantitative Vorauswahl. **Keine
Anlageempfehlung.** Jede Position muss qualitativ überprüft werden:
Geschäftsmodell, Wettbewerbsposition, Insider-Aktivität, Bilanzqualität.
Quantitative Screens identifizieren Kandidaten – sie ersetzen das Lesen
des Geschäftsberichts nicht.
