# Datenhaltung

> **Status:** Die Postgres-Persistenz ist seit `261dc8f` auf `main` umgesetzt (Phase 2).
> Maßgeblich für Tabellen und Spalten sind die Alembic-Migrationen unter
> `migrations/versions/` (`0001` Grundschema, `0002` bis `0004` Track F1, `0005` Laufabschluss,
> `0006` bis `0008` Scoring-Profile, `0009` Outbox und Inbox). Dieses Dokument beschreibt das Konzept und wie es
> in die Zielarchitektur wächst. Entscheidung:
> [ADR-0003](../adr/0003-postgresql-schema-pro-service.md).

## Grundsätze

- **Eine Postgres-Instanz, ein Schema pro Fachbereich.** Das hält den Betrieb einfach und die
  Grenzen trotzdem klar.
- **Nichts wird gelöscht oder überschrieben.** Trigger verbieten `DELETE` und `TRUNCATE` auf
  allen Tabellen der Fach-Schemas. `UPDATE` ist nur dort erlaubt, wo es fachlich nötig ist
  (Laufabschluss, ISIN-Nachtrag, seit P4.2 `published_at` der Outbox). Jede neue Tabelle braucht
  diesen Schutz, ein Test prüft das.
- **Stichtagsdaten sind unersetzlich.** yfinance liefert nur etwa 4 Geschäftsjahre und
  nachträglich korrigierte (restated) Zahlen. Was nicht zum Abrufzeitpunkt gespeichert wird,
  lässt sich später nicht rekonstruieren. Postgres ist damit die Historien-Schicht für
  Langzeit-Auswertungen.
- **Rohdaten mitspeichern.** `raw_info` und `statement_value` halten die Yahoo-Antworten. Ändert
  sich eine Formel, lassen sich die Kennzahlen neu berechnen, ohne Yahoo erneut abzufragen.

## Schemas und Tabellen (Phase 2)

Stand `261dc8f` (Migration `0001_initial_schema`):

| Schema | Tabellen | Zweck |
|---|---|---|
| `batch` | `run`, `run_log`, `import_file` | Läufe (Art `batch`/`rescore`/`import`, Status, Optionen, Zähler), Log-Zeilen je Lauf, SHA-256-Register gegen doppelten Altdaten-Import |
| `market_data` | `fetch_run`, `instrument`, `universe_member`, `fundamental_snapshot`, `raw_info`, `statement_value`, `fx_rate` | Abrufläufe mit Quelle, Stichtag der Indexquelle (`universe_as_of`) und Erfolgsquote; Titel mit Symbol und ISIN (die ISIN wird aus den Universum-Daten nachgetragen, nur leer → Wert); Indexzugehörigkeit; Kennzahlen je Abruf; Rohdaten; Statement-Werte im Long-Format mit `first_seen_at`, das macht Restatements sichtbar; Wechselkurse |
| `scoring` | `scoring_run`, `factor_score`, `score_result` | Bewertungsläufe (Herkunft `live`/`rescore`/`import`) mit Konfiguration und `config_hash`, Faktor-Ränge, Ergebnisse |
| `reporting` | `report`, `delivery` | gerenderte Mail (HTML + CSV), Zustellungen je Kanal (`mail`, `healthcheck`) |

**Rollen:**

| Rolle | Rechte | Verwendung |
|---|---|---|
| `va_owner` (`POSTGRES_USER`) | alles | nur für Migrationen beim Container-Start |
| `va_app` | `SELECT`/`INSERT`, `UPDATE` nur für freigegebene Tabellen und in der Outbox nur für die Spalte `published_at`, kein `DELETE` | der Batch |
| `va_read` | nur `SELECT` | Auswertungen aus dem LAN; in Phase 3 auch das web-api |
| `va_profiles` | `SELECT` auf den drei Profil-Tabellen, `INSERT` in `profile_version` und `profile_activation` | das web-api für die Profil-Befehle (P3.3), bis scoring sie ab Phase 4 selbst ausführt |
| `va_market_data`, `va_scoring`, `va_notification` (seit P5.3) | nur im eigenen Schema (`market_data`, `scoring`, `reporting`): `SELECT`, `INSERT`, `UPDATE` nur wie bei `va_app`, kein `DELETE` | die Services in ihren Containern (`VA_<SERVICE>_PASSWORD`) |
| `va_web` | im Schema `web` `SELECT` und `INSERT`, `UPDATE` nur auf `run_status` und `published_at` der Outbox; seit P4.7 auf `batch.run` `SELECT`, `INSERT` und `UPDATE` nur auf die Spalten des Abschlusses | das web-api für die Projektionen (P4.4) und die Runs aus UI und Scheduler (P4.7); `va_read` liest `web` mit |
| `va_identity` (seit D1.1) | im Schema `identity` `SELECT` und `INSERT`, `UPDATE` nur auf `published_at` der Outbox; sonst nichts. Keine andere Rolle hat Rechte auf `identity`, auch `va_read` nicht | das web-api für Konten, Anmeldungen und Sitzungen (`VA_IDENTITY_PASSWORD`, [ADR-0012](../adr/0012-mehrbenutzer-mit-lokalen-konten.md)) |

Der Treiber ist psycopg 3 (`postgresql+psycopg://`) mit synchronem SQLAlchemy. Das passt für den
Batch.

## Wie die Schemas in die Zielarchitektur wachsen

| Schema | Besitzer-Service (Phase 5) | Ergänzungen |
|---|---|---|
| `market_data` | `market-data` | `outbox`, `inbox`; seit D4.6 `coverage_fetch` (Migration `0031`, nur zum Anfügen): Kennzahlen neu abgedeckter Aktien, sofort geholt, außerhalb von `fetch_run` |
| `scoring` | `scoring` | Profil-Tabellen (unten), lokale Kopie der Eingangsdaten (`input_snapshot`, seit P5.1a, Migration `0013`, nur zum Anfügen; daraus rechnet die Vorschau), Einordnung der Depot-Aktien (`placement`, seit D4.1, Migration `0027`, nur zum Anfügen, ohne Nutzer und Mengen), `outbox`, `inbox` |
| `reporting` | `notification` | `outbox`, `inbox` |
| `batch` | `web-api` | Runs werden vom web-api angelegt (Scheduler/UI); `outbox` (`screening.run.requested`), `inbox` |
| `identity` (seit D1.1, Migration `0015`) | `web-api` | Konten, Profile, Status, Passwort-Hashes, Sitzungen (nur SHA-256 der ID), Aktivität, Widerrufe, Anmeldeversuche; `outbox`, `inbox`. Alles nur zum Anfügen. Persönliche Daten: nur `va_identity`, nicht in `SCHEMAS` ([nutzer.md](depot/nutzer.md#datenmodell)) |
| `web` (seit P4.4, Migration `0010`) | `web-api` | Read-Models für das UI: `run_status` (veränderlich, nie gelöscht) und `ranking_row` (aktuelles Ranking, Score-Verlauf je Titel); `run_request` (seit P4.7, Migration `0011`, nur zum Anfügen): die Runs, die das web-api angelegt hat, mit eindeutigem Cron-Termin; `snapshot_row` und `ranking_run` (seit P4.9, Migration `0012`, nur zum Anfügen): Abrufe und Köpfe der Bewertungsläufe für die REST-Antworten, nachgefüllt aus den Tabellen von `src.db.backfill`; `ranking_profile` und `ranking_factor` (seit Track G, G3, Migration `0016`, nur zum Anfügen): Profil und Parameter je Bewertungslauf, Perzentile je Faktor und Titel, ebenso nachgefüllt; `outbox`, `inbox` |

`outbox` und `inbox` gibt es seit P4.2 in allen vier Schemas (Migration `0009`). Die Modelle
liegen beim Besitzer des Schemas, die Logik in `va_platform.messaging`
([events.md](events.md#zuverlässigkeit-outbox-und-inbox)). Die Outbox ist die bewusst
gekennzeichnete Ausnahme unten: Der Trigger `va_guard_outbox` lässt nur zu, dass `published_at`
einmal gesetzt wird.

Regeln für den Übergang:

- **Eine Rolle pro Service.** Aus `va_app` werden `va_market_data`, `va_scoring`,
  `va_notification` und `va_web_api`. Jede Rolle bekommt Rechte nur auf ihr eigenes Schema.
  Services tauschen Daten ausschließlich über Events und Request/Reply aus.
- **Keine Fremdschlüssel über Schema-Grenzen.** Verweise wie `batch.run.fetch_run_id` bleiben
  lose IDs.
- **Veränderliche Tabellen sind Ausnahmen und bewusst gekennzeichnet.** Die Outbox
  (`published_at`) und die Projektionen im Schema `web` (Read-Models, jederzeit aus Events neu
  aufbaubar) brauchen `UPDATE`. Historien-Tabellen bleiben reine Anfüge-Tabellen.
- **Anfügen statt Ändern, wo immer möglich.** Beispiel: Welches Scoring-Profil aktiv ist, steht
  nicht in einem Flag, sondern ergibt sich aus der jüngsten Zeile einer Aktivierungs-Tabelle.
- **Async erst mit Bedarf.** FastAPI und der `NatsBus` laufen asynchron. Ein Service, der beim
  synchronen SQLAlchemy bleibt, kapselt DB-Zugriffe per `asyncio.to_thread`. Die Umstellung auf
  die async-Engine (SQLAlchemy 2.1, `sqlalchemy[asyncio]`) geschieht pro Service, wenn es sich lohnt.

## Scoring-Profile (Phase 2b)

Details zum Konzept stehen in [scoring-profile.md](scoring-profile.md). Das Tabellen-Modell
passt zum Schreibschutz:

| Tabelle | Inhalt | Schreibweise |
|---|---|---|
| `scoring.profile` | id, name, created_at | anfügen |
| `scoring.profile_version` | profile_id, version, params (JSONB), parent_version, comment, created_at | anfügen, Versionen sind unveränderlich |
| `scoring.profile_activation` | profile_id, version, activated_at | anfügen; aktiv ist die jüngste Zeile |

`scoring.scoring_run` bekommt einen Verweis auf die verwendete Profil-Version, zusätzlich zum
vorhandenen `config_hash`.

## Zusätzliche Stichtagsdaten (Track F1)

Die Tabellen sind mit [ADR-0010](../adr/0010-stichtagsdaten-konsens-quartale-kurse.md)
beschlossen. Umgesetzt sind bisher `consensus_snapshot` (F1.1, Migration `0002`), die Quartale
in `statement_value` (F1.2, ohne Migration), `share_count` (F1.3, Migration `0003`) und
`price_bar` (F1.4, Migration `0004`). Die Tabellen speichern nur und fließen noch in keine
Auswertung ein.

| Tabelle | Inhalt | Schreibweise |
|---|---|---|
| `market_data.consensus_snapshot` | fetch_run_id, instrument_id, kind (`eps_trend`, `eps_revisions`, `earnings_estimate`, `revenue_estimate`, `growth_estimates`, `analyst_price_targets`), fetched_at, status (`ok`, `empty`, `error`), payload (JSONB, nur bei `ok`), error (nur bei `error`) | anfügen, eine Zeile je Abruf, Titel und Art, auch für leere und gescheiterte Abrufe. `error` erfasst auch HTTP-Fehler, die yfinance nur loggt, sowie Arten, die nach einem Rate-Limit übersprungen wurden oder deren gemeinsamer Abruf (earningsTrend) gescheitert ist („Folgefehler“). DataFrames liegen als `{Zeile: {Spalte: Wert}}` vor, z. B. `payload -> '+1y' ->> 'current'`. Bei doppelten Beschriftungen gilt das Split-Format mit `"format": "split"`. |
| `market_data.statement_value` | wie bisher, zusätzlich `frequency = 'quarterly'` (erlaubt sind `annual` und `quarterly`, geprüft im Repository) | versioniert wie `annual`, aber getrennt davon: Geschäftsjahr und viertes Quartal enden am selben Tag. `get_statements_as_of` und `get_statement_history` fragen je Frequenz ab, Standard ist `annual`. |
| `market_data.share_count` | instrument_id, as_of (Tag in der Zeitzone der Börse), shares (> 0), first_seen_fetch_run_id, first_seen_at | anfügen, neue Zeile nur bei neuem Datum oder geändertem Wert. Ein Tag, der im Abruf fehlt, bleibt mit seinem letzten Wert stehen. Liefert Yahoo einen Tag mehrfach, gilt der letzte Wert. Abgerufen wird beim ersten Mal ab 2000-01-01, danach ab dem letzten gespeicherten Tag (`get_last_share_dates`), ohne Überlappung: Spätere Korrekturen an älteren Tagen kommen nicht an. `get_share_counts(symbol, known_at=…)` liefert den Stand zu einem Zeitpunkt, `get_share_count_history` alle Versionen. |
| `market_data.price_bar` | instrument_id, trade_date (Handelstag, Zeitzone der Börse), close (split-, nicht dividendenbereinigt, > 0), adj_close (zusätzlich dividendenbereinigt, im Stand des Abrufs, kann fehlen), dividend und split (je ≥ 0, 0 ohne Ereignis), first_seen_fetch_run_id, first_seen_at | wie `share_count`, aber verglichen mit relativer Toleranz `1e-5` gegen das Float-Rauschen von Yahoo. Beim ersten Abruf die ganze Historie, danach ab dem letzten Tag minus 8 Wochen; ein neuer Split lädt alles neu, die angepassten Altkurse werden neue Versionen. Scheitert das, gibt es in dieser Woche keine Kurse, der Split steht nächste Woche wieder im Fenster. Der laufende Handelstag wird nicht gespeichert. `adj_close` ändert sich bei Yahoo mit jeder Dividende für alle früheren Tage, gespeichert werden solche Anpassungen nur im Fenster. Eine durchgehend bereinigte Reihe rechnet man aus close, dividend und split. `get_price_bars(symbol, known_at=…)` liefert den Stand zu einem Zeitpunkt, `get_price_bar_history` alle Versionen. |

**Fehler der Zusatzquellen** (Konsens, Quartale, Aktienanzahl, Kurse) stehen nicht in der
Snapshot-Spalte `errors`, sonst änderte sich die CSV der Mail. Sie stehen im Log
(`batch.run_log`), beim Konsens zusätzlich als `status = 'error'`. Ein Datenfehler beim Speichern
(CHECK, Überlauf) kostet nur diese Zusatzdaten, nicht den Titel, denn jede Zusatzquelle wird in
einem eigenen Savepoint geschrieben.

## Speicherbedarf

Kennzahlen, Rohdaten und Statement-Werte für 90 Titel ergeben grob wenige MB pro Woche. Postgres
komprimiert große Werte automatisch (TOAST). Selbst über Jahre bleibt das bei einigen hundert MB.
Die Kurshistorie aus F1.4 bringt bei der Erstbefüllung einmalig rund 0,5 Mio. Zeilen, gemessen
92 MB mit Indizes (19.10.2026, 90 Titel ab 1996). Danach kommen rund 450 Zeilen pro Woche hinzu.
Löschen ist deshalb weder nötig noch vorgesehen.

## Altdaten

Phase 2 bringt einen einmaligen Import der alten Parquet-Caches und Ranking-CSVs mit
(`make db-import`, `batch.import_file` verhindert per SHA-256 den doppelten Import). Gebraucht wird
er nur, wo vorher der Batch ohne Datenbank lief; solange musste dort `RETENTION_DAYS=0` gesetzt
bleiben, damit das alte Housekeeping die Dateien nicht löscht. Auf der NAS lief das Projekt noch
nie, dort gibt es nichts zu importieren (14.12.2026).

## Betrieb

- Image `postgres:18-alpine`, Volume auf `/var/lib/postgresql`. Ab PG 18 **nicht** mehr auf
  `…/data`, das Image legt die Daten versionsabhängig unter `18/docker` ab.
- Backup: täglich `pg_dump` in ein Volume, das Hyper Backup sichert
  ([betrieb-synology.md](betrieb-synology.md)).
- Upgrade auf PostgreSQL 19 (GA voraussichtlich Ende Oktober 2026) frühestens nach dem ersten
  Minor-Release, per Dump/Restore oder `pg_upgrade`.
