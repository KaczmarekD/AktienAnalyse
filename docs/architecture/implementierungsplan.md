# Implementierungsplan

> **Status:** Plan (30.09.2026). Die [Roadmap](roadmap.md) sagt, *was* in welcher Phase passiert
> und was erledigt ist. Dieses Dokument sagt, *wie* jedes Arbeitspaket umgesetzt wird.
> Abgehakt wird nur in der Roadmap.

## Der Zyklus: Test → Implementierung → Grün → Review

Jedes Arbeitspaket durchläuft vier Schritte, keiner wird übersprungen.

| Schritt | Was passiert | Ergebnis |
|---|---|---|
| **1. Test** | Tests beschreiben das gewünschte Verhalten, bevor Produktivcode entsteht. Sie laufen und schlagen aus dem erwarteten Grund fehl. | rote Tests, die das Ziel festhalten |
| **2. Implementierung** | So wenig Code wie nötig, bis die neuen Tests grün sind. Es gelten die Konventionen aus CLAUDE.md und die ADRs. | neue Tests grün |
| **3. Grün** | Die komplette Prüfkette läuft durch, nicht nur die neuen Tests (siehe unten). | alles grün |
| **4. Review** | Review des gesamten Diffs, Befunde beheben, danach wieder Schritt 3. Erst dann kommen deine Abnahme und der Merge. | geprüfter, abgenommener Stand auf `main` |

**Sonderfall Umbau:** Wo sich Verhalten nicht ändern darf (vor allem in Phase 1), sind die
Tests aus Schritt 1 **Sicherungstests**. Sie werden gegen den alten Code geschrieben und sind
dort bereits grün. Der Umbau ist fertig, wenn sie unverändert grün bleiben. Neues Verhalten
innerhalb eines Umbaus folgt wieder dem Weg rot → grün.

**Sonderfall Infrastruktur** (CI, Docker, Tooling): Als „Test“ wird zuerst die Prüfung
eingerichtet, also ein CI-Schritt, ein Smoke-Test oder ein Skript. Ohne die Änderung schlägt sie
fehl.

### Was „Grün“ heißt

Standard für jedes Paket:

1. `make check`: Ruff (Lint und Format), Pyright, import-linter (seit P1.1), Pytest
2. `make test-db-up && make test-db`: alle Tests inklusive der DB-Tests gegen echtes Postgres 18
3. Die Migrationen laufen gegen eine leere Datenbank durch (wie im CI-Job).
4. Die Golden-Files sind unverändert. Oder sie wurden bewusst aktualisiert, und das Review
   begründet es.
5. Die CI auf dem Branch ist grün. Bis P0.2 umgesetzt ist, laufen stattdessen lokal dieselben
   Befehle.

Pakete, die neue Prüfungen einführen (import-linter, Frontend-Tests, Docker-Smoke, `oasdiff`),
nehmen sie ab dann dauerhaft in diesen Standard auf.

### Was „Review“ heißt

1. `/code-review high` auf den Diff `main...HEAD`
2. zusätzlich `/security-review` bei sicherheitsrelevanten Paketen, markiert mit 🔒
3. zusätzlich `/simplify` bei größeren Umbauten
4. Checkliste:
   - Die Tests entstanden vor dem Code und prüfen Verhalten, nicht Implementierungsdetails.
   - CLAUDE.md-Konventionen und ADRs sind eingehalten. Eine Abweichung bekommt ein neues ADR.
   - Neue Dependencies: gepinnt, kein Zwang zu AVX2 bzw. x86-64-v3
     ([ADR-0008](../adr/0008-zielhardware-j4125.md)).
   - Migrationen sind additiv. Jede neue Tabelle bekommt `protect_table()` oder eine
     begründete Ausnahme.
   - Contracts ändern sich nur additiv, sonst gibt es eine neue Version.
   - Die Doku ist aktuell: Roadmap-Haken sowie CLAUDE.md/README, wenn sich Konventionen oder
     Befehle ändern.
5. Befunde beheben, zurück zu „Grün“.
6. **Abnahme durch dich:** kurze Zusammenfassung mit Testnachweis. Nach deinem OK folgen
   Squash-Merge auf `main` und Push.

Bei großen Paketen (Ende von Phase 1 und Phase 4) kannst du zusätzlich `/code-review ultra`
anstoßen. Das ist ein Review mit mehreren Agents in der Cloud, kostenpflichtig und nur durch dich
auslösbar.

### Definition of Done je Paket

- Tests zuerst geschrieben und rot gesehen, bei Umbauten Sicherungstests grün gegen den alten Code
- Implementierung fertig, komplette Prüfkette grün
- Review durchgeführt, Befunde behoben
- Doku aktualisiert, Roadmap-Punkt mit Commit abgehakt
- Abnahme durch dich, Squash-Merge auf `main`, gepusht
- nötige Schritte auf der NAS im Paket beschrieben

## Ablauf je Paket

1. **Vorbereiten:**
   - `git fetch` und `git status`.
   - Prüfen, ob andere Sessions aktiv sind (`ListAgents`).
   - Eigener Worktree unter `.claude/worktrees/<paket>` mit Branch `feat/<paket>`, z. B.
     `feat/p1-3-kennzahlen`. Entwickelt wird nie direkt auf `main`.
2. **Test:** Tests schreiben und gezielt laufen lassen (`pytest tests/… -x`). Bestätigen, dass sie
   aus dem erwarteten Grund rot sind. Commit `test: …` auf dem Branch.
3. **Implementierung:** bis die neuen Tests grün sind. Commit `feat: …` bzw. `refactor: …`.
4. **Grün:** komplette Prüfkette. Erst jetzt wird der Branch gepusht, die CI sieht also nie einen
   roten Stand.
5. **Review:** siehe oben, Korrekturen als eigene Commits.
6. **Abschluss:** Zusammenfassung an dich. Nach deinem OK: Squash-Merge, Push, Roadmap abhaken,
   Worktree entfernen.

**Parallelität:** Die Pakete aus Phase 1 ändern fast alle Dateien und laufen nacheinander. Ab
Phase 3 können Frontend- und Backend-Pakete parallel in getrennten Worktrees laufen, solange sie
keine gemeinsamen Dateien anfassen.

## Voraussetzungen

- **uv** lokal installieren (fehlt noch). Python 3.14 dann per `uv python install 3.14`.
- **Docker** lokal (vorhanden) für die Test-Datenbank und später NATS.
- **Node ≥ 22** für Angular 22. Lokal ist 22.17 vorhanden, das wird bei P3.5 geprüft.
- **GitHub CLI (`gh`)**, optional für PRs und CI-Status (fehlt derzeit).

## Arbeitspakete

### Phase 0 – Fundament

#### P0.1 Golden-Master für die Mail

- **Test:** Golden-File-Tests. Ein fester Eingabedatensatz muss eine HTML-Mail und eine CSV
  erzeugen, die exakt den Dateien in `tests/golden/` entsprechen. Die Tests sind zuerst rot, weil
  `build_report` Uhrzeit und Dateinamen selbst aus der Systemzeit bildet.
- **Implementierung:** Zeitpunkt injizierbar machen (`now`-Parameter). Dazu ein Golden-Helfer
  mit der Option `--update-golden`.
- **Review:** Golden-Dateien stabil und lesbar: feste Sortierung, keine Zufallsanteile.

#### P0.2 CI auf Feature-Branches

- **Test:** Die Workflow-Änderung wird auf einem Test-Branch gepusht. Die CI muss dort anlaufen.
- **Implementierung:** Trigger für `feat/**`, die Concurrency-Regel bleibt. Pfad-Filter
  (Python, Frontend, Images) werden vorbereitet und greifen, sobald es mehrere Workflows gibt
  (ab P0.6).
- **Grün:** Actions-Lauf auf dem Branch grün.

#### P0.3 uv-Workspace statt pip-tools

- **Test:** CI-Schritt `uv sync --frozen` plus `uv run pytest`. Er schlägt ohne `uv.lock` fehl.
- **Implementierung:**
  - Workspace-Root in `pyproject.toml`, Dev-Dependencies als Gruppe, `uv.lock`
  - Make-Targets, CI und Dockerfile auf uv umstellen
  - `requirements*.in/.lock` entfernen
- **Grün:** Standard plus Docker-Build.
- **Review:** Die Paketversionen bleiben gleich (Lockfiles vergleichen), README und Makefile sind
  konsistent.

#### P0.4 Python 3.14

- **Test:** Die CI-Matrix bekommt 3.14. Sie ist rot, solange etwas inkompatibel ist.
- **Implementierung:** `requires-python`, Ruff `target-version`, Pyright `pythonVersion` und das
  Basis-Image `python:3.14-slim` anheben. Danach 3.11/3.12 aus der Matrix entfernen.
- **Review:** Deprecation-Warnungen im Testlauf.

#### P0.5 pandas 3 und yfinance 1.x

- **Test:** Golden-Tests aus P0.1 und die komplette Suite gegen die neuen Versionen. Rote Tests
  zeigen die Inkompatibilitäten.
- **Implementierung:** Pins anheben, betroffene Stellen anpassen (Copy-on-Write, String-Dtype,
  Deprecations in yfinance). pyarrow bleibt, solange der Altdaten-Import Parquet liest.
- **Grün:** Standard, Änderungen an Golden-Files nur mit Begründung.
- **Review:** fachliche Auswirkung jeder Änderung an einem Golden-File.

#### P0.6 J4125-Prüfung

- **Test:** J4125-Prüfung (`make check-j4125` und CI-Schritt): Stufe `j4125-check` im
  Dockerfile, Python unter `qemu-x86_64 -cpu Denverton` (Goldmont, ohne AVX; ein
  Goldmont-Plus-Modell hat QEMU nicht). Gegenprobe mit einer AVX2-Instruktion, die mit SIGILL
  enden muss. Details in [Betrieb auf der Synology](betrieb-synology.md).
- **Grün:** CI-Job „Docker Build + J4125-Pruefung“ grün.

#### P0.6b Images aus der CI nach GHCR

Eigenes Paket nach P0.6. F1 wartet nicht darauf.

- **Test:** zwei CI-Schritte, beide rot ohne die Änderung:
  - Smoke-Test `docker run --rm --entrypoint python value-analyzer:ci -c "import src.main"`. Das
    Image wurde bisher gebaut, aber nicht geladen.
  - `docker compose config --images` muss `ghcr.io/kaczmarekd/value-analyzer:latest` liefern.
- **Implementierung:**
  - Statt einer eigenen `images.yml` schiebt der Job „Docker Build + J4125-Pruefung“ in `ci.yml`
    das geprüfte Image nach GHCR. Er läuft nach `quality` (`needs`), also bekommen nur getestete
    Commits ein Image. Ein paralleler zweiter Workflow könnte ein Image eines roten Commits
    veröffentlichen. Getrennte Workflows mit Pfadfiltern kommen mit mehreren Images (P5.1).
  - Gepusht wird nur auf `main` und bei Tags `v*`. Tags: `sha-<commit>` immer, `latest` von
    `main`, `<version>` bei einem Git-Tag `v<version>`. Eine Versionsnummer wird so nicht von
    jedem Merge überschrieben.
  - Compose nutzt `image: ${REG:-ghcr.io/kaczmarekd}/value-analyzer:${VERSION:-latest}` ohne
    `build:`. `make build` baut lokal unter demselben Namen, `make pull` lädt aus GHCR.
- **Grün:** Workflow grün, Image liegt in GHCR. Der Push läuft erst nach dem Merge auf `main`.
- **Review:** Gemessen am 19.10.2026: Das Image ist 818 MB groß. Größter Posten ist pyarrow mit
  156 MB von 460 MB Paketen, es wird nur für den Altdaten-Import gebraucht. Keine Secrets im
  Image: `.env` ist per `.dockerignore` ausgeschlossen, in `data/` liegt nur die Fallback-CSV.
- **NAS (du):** `git pull` (neue Compose-Datei), bei privatem Paket einmalig
  `docker login ghcr.io`, dann `docker compose pull`, Import-Test, `docker compose up -d`
  (Ablauf im README unter „Update“).

#### P0.7 Fix-Paket Perioden und inf

Aus dem Review von Phase 0 entstanden.

- **Test:** Spalten ohne gültiges Periodenende (NaT, `None`, Zahlen-Labels) und ein Überlauf in
  `_safe_div` (rot).
- **Implementierung:** Eine Periodenregel für Kennzahlen und `statement_value`, gerechnet wird nur
  mit datierten Spalten, `inf` wird zentral zu `None`.

#### P0.8 Fix-Paket Infrastruktur

Aus dem Gesamt-Review am 19.10.2026 entstanden (P0.6b, P1.1).

- **Test:** `tests/test_image_tags.py` für die Image-Tags (rot). Gegenprobe zum Docker-Cache:
  zwei Builds, dazwischen eine Code-Änderung in `packages/`.
- **Implementierung:**
  - `docker/image_tags.py`: `latest` nur, wenn der Commit noch der Kopf von `main` ist; ein
    Versions-Tag muss `vX.Y.Z` sein und zu `pyproject.toml` passen, sonst kein Push.
  - Dockerfile bindet beim `uv sync` nur die `pyproject.toml` der Mitglieder ein: Code-Änderungen
    in `packages/` und `services/` lassen die Abhängigkeitsschicht im Cache (gemessen).
    `.dockerignore` schließt `__pycache__` in allen Ebenen aus.
  - CI: Workflow-Standard `contents: read`, Actions auf aktuelle Major-Versionen (Node 24),
    `migrations/` in Ruff und Pyright, Coverage auch für `va_contracts`.
  - Ruff kennt die Workspace-Pakete als first-party, `make help` zeigt auch Targets mit Ziffern,
    `make build` taggt mit `REG`/`VERSION`.
  - Doku: Update-Ablauf für die NAS (README), CI-Abschnitt, Projektbaum, Rezept für ein neues
    Workspace-Mitglied (CLAUDE.md).

### Phase 1 – Modularer Monolith

Voraussetzung ist P0.1. Die Pakete laufen nacheinander. Grundregel: **Die Golden-Files dürfen
sich in ganz Phase 1 nicht ändern.**

#### P1.1 Workspace-Pakete und Grenzen

- **Test:** import-linter-Verträge (Unabhängigkeit der Services, Schichten innerhalb eines
  Service) als CI-Schritt, zunächst gegen die leeren Gerüste.
- **Implementierung:** Gerüste für `packages/va-contracts`, `packages/va-platform`,
  `services/market-data`, `services/scoring` und `services/notification`. Die Composition Root
  bleibt vorerst beim Batch.
  - Paketnamen `va-<name>`, Import-Namen `va_<name>`, Build-Backend `uv_build`. Die Services
    hängen von `va-contracts` und `va-platform` ab, `va-platform` von `va-contracts`.
  - Die Mitglieder stehen in der Dev-Gruppe des Root-Projekts: Tests, Pyright und import-linter
    sehen sie, ins Image kommen sie noch nicht. Ab P1.3, wenn der Batch sie nutzt, werden sie
    normale Abhängigkeiten.
  - Der Docker-Build bindet `packages/` und `services/` ein. Ohne die Verzeichnisse bricht
    `uv sync --locked` ab, weil das Lockfile Workspace-Mitglieder nennt.
  - Neben den beiden Verträgen aus [code-struktur.md](code-struktur.md) gibt es drei weitere:
    Die geteilten Pakete kennen keine Services, `va_contracts` kennt `va_platform` nicht, und
    kein neues Paket importiert den Altbestand `src`. `va_web_api` kommt mit P3.1 dazu.
- **Grün:** Standard plus `lint-imports` (`make imports`, CI-Schritt „Import-Grenzen“).
- **Review:** Paketnamen und Abhängigkeiten zwischen den Workspace-Mitgliedern. Gegenprobe am
  19.10.2026: Je ein eingebauter Verstoß gegen jeden der fünf Verträge wurde erkannt.

#### P1.2 Contracts v1

- **Test:** JSON-Schema-Snapshots und Hin-und-zurück-Tests für `Fundamentals` ↔ `FundamentalsV1`,
  Ranking-Zeilen, Event-Payloads und die Envelope.
- **Implementierung:** Pydantic-Modelle in `va_contracts.events.v1`
  ([events.md](events.md)).
  - `FundamentalsV1` hat dieselben Gruppen und Feldnamen wie die Dataclasses, ohne Rohdaten.
    `to_flat()` ergibt die Spalten von DataFrame und CSV. `RankingRowV1` enthält
    Fundamentaldaten plus Scores, flach entspricht es der Ausgabe von `score()`.
  - Der Katalog (`EVENTS`, je Event ein `EventSpec`) legt Typ, Subject, Payload-Modell und
    Dataschema fest. `new_envelope(spec, data, source=…)` erzeugt die Hülle mit UUIDv7
    (`uuid.uuid7()` aus Python 3.14).
  - Alle Modelle erben von `Contract`: unveränderlich, unbekannte Felder werden ignoriert
    (additive Weiterentwicklung), NaN und inf werden abgelehnt.
  - Die Tests liegen in `tests/test_contracts_v1.py`, die JSON-Schemas als Golden-Files unter
    `tests/golden/contracts/v1/`. `va_contracts` darf `src` nicht kennen, deshalb prüfen die
    Tests die Passung zu `src.fundamentals` und `score()` von außen, mit dem Golden-Datensatz.
- **Review:** Feldnamen stabil, optionale Felder bewusst gewählt.
  - In `FundamentalsV1` sind nur Symbol, Name und Index Pflicht. Die Event-Payloads haben mehr
    Pflichtfelder: die IDs (ab 1) und je nach Event etwa `trigger`, `options`, `stage`,
    `reason`, `as_of` oder `universe`. `run_id` ist genau bei einem Rescore leer, ein Validator
    prüft das. `profile` bleibt bis Phase 2b leer.
  - Nachgeschärft nach dem Gesamt-Review (19.10.2026), solange noch kein Event gespeichert
    wird: Trigger und Run-Optionen reisen mit, `scoring.run.completed` enthält Universum,
    Gewichte, `fetch_run_id` und `as_of`, das Ranking ist nie leer, `composite_score` hat keine
    Obergrenze (Gewichte werden erst ab 1 % Abweichung normiert), `dataschema` ist eine URN,
    `parse_envelope` wählt auf der Empfängerseite das Modell, `from_flat` macht aus NaN wieder
    `None`. Ein Test rendert die Golden-Mail allein aus `scoring.run.completed`. Ein weiterer
    import-linter-Vertrag hält pandas, numpy, SQLAlchemy, psycopg und yfinance aus
    `va_contracts` heraus.
  - `ERRORS_SEPARATOR` steht wegen der Import-Grenze zweimal (`src.fundamentals` und
    `va_contracts`). Der Flat-Test bemerkt, wenn beide auseinanderlaufen. Mit P1.9 entfällt die
    Kopie in `src`.

#### P1.3 Kennzahlen als reine Funktionen

- **Test:** Kennzahlen-Tests auf Basis gespeicherter Rohdaten echter Titel (JSON-Fixtures, aus
  der Datenbank exportiert oder einmalig aufgezeichnet). Die Erwartungswerte entstehen einmalig
  mit dem heutigen Code. Die Helfer-Tests aus `test_data_fetcher.py` ziehen mit um. yfinance wird
  dabei weiterhin nicht gemockt.
- **Implementierung:** `va_market_data.domain.metrics`. `data_fetcher` ruft die Funktionen auf,
  bis P1.4 den Adapter einführt.
  - `compute_metrics(StatementFigures, MarketFigures, fx=…)` rechnet alle Kennzahlen inklusive
    FX-Umrechnung und Free-Cash-Flow-Ersatz. `data_fetcher` liest nur noch aus (`FIELD_MAP`,
    `info`, Periodenregel, FX-Abruf) und übernimmt das Ergebnis in die `Fundamentals`.
  - Sicherungstests: Rohdaten von sieben echten Titeln (`tests/fixtures/metrics/`, darunter Bank,
    Versicherer, Immobilien und Qiagen mit USD-Abschluss), Erwartungswerte als Golden-Files aus
    dem Code vor dem Umbau (`tests/golden/metrics/`). Sie blieben unverändert grün, ebenso die
    Golden-Mail.
  - Service-Tests liegen unter `services/market-data/tests/` (in `testpaths`).
  - `va-market-data` ist seit P1.3 eine Laufzeitabhängigkeit. Das Dockerfile installiert erst
    die Fremdpakete ohne Workspace (`--no-install-workspace`, große Schicht, bleibt im Cache),
    dann die Mitglieder nicht-editierbar (`--no-editable`, kleine Schicht).
- **Review:** Im Domain-Code gibt es keine Ein-/Ausgabe. Ein import-linter-Vertrag verbietet
  yfinance, requests, SQLAlchemy, psycopg und Alembic in allen `domain`-Schichten.
  - Verhaltensgleichheit am 19.10.2026 belegt: 4.000 Zufallsfälle gegen den alten `fetch_one`
    ohne Abweichung, dazu eine Golden-Variante „Qiagen ohne Wechselkurs“ aus dem alten Code.
  - Nachgeschärft: Die Domain bekommt die Reihen roh (mit Lücken) und wendet „4 von 5 Jahren“
    selbst an. Die Prozent-Eigenheit der Dividendenrendite und das Parsen von Zahlen bleiben
    beim Abruf. `default_tax_rate` ist Pflicht (Wert aus den Settings). Lokale Builds holen
    geänderten Code der Mitglieder per `--refresh-package` ins Image.
  - Bekannt und bewusst unverändert (Golden-Files): Fehlt ein Jahr in der Mitte, rechnet die
    CAGR über die vorhandenen Werte, als lägen sie direkt hintereinander (Beispiel
    100, –, 80, 70, 60 ergibt 18,6 % statt 13,6 %). Betrifft nur die Wachstumswerte, die nicht
    in den Composite eingehen. Eine Korrektur wäre eine bewusste Änderung der Golden-Files.

#### P1.4 Adapter für Yahoo und Universum hinter Ports

- **Test:** Tests der Universum-Kette mit Fake-Quellen: Die erste gültige Quelle gewinnt,
  ungültige fallen durch, die CSV kommt zuletzt. Die Parser-Tests der Adapter ziehen mit um.
- **Implementierung:**
  - Ports `UniverseSource` und `FundamentalsProvider`
  - Adapter `ishares`, `deka`, `csv_universe`, `openfigi` sowie `yahoo` (mit `FIELD_MAP`)
- **Review:** Validierungsregeln unverändert (40/50 Aktien, Stichtag höchstens 10 Tage alt).
- **Umgesetzt (19.10.2026):**
  - `domain`: `fundamentals`, `consensus`, `history`, `periods` (Periodenregel), `universe`
    (Ticker, Validierung, Abgleich mit der CSV). `va_platform.serialization`: `json_safe`,
    `to_python`.
  - `application`: Ports `UniverseSource`, `FundamentalsProvider`; Kette `load_universe`,
    Abrufschleife `fetch_all`.
  - `adapters`: `yahoo` (`YahooFundamentals`, `FIELD_MAP`), `ishares`, `deka`, `openfigi`,
    `csv_universe`, `http`.
  - `src/universe.py` und `src/data_fetcher.py` verdrahten bis P1.8 mit unveränderter
    Schnittstelle; der Pfad der Fallback-CSV kommt von dort, weil das Paket im Image in
    site-packages liegt. `src/db/serialization.py` reicht bis P1.7 weiter.
  - Tests: Kette und Schleife mit Fakes (neu, rot zuerst), Parser- und Adaptertests unter
    `services/market-data/tests/`; `consensus`/`history` bleiben vorerst unter `tests/`, weil
    sie Fixtures mit den DB-Tests teilen. Live geprüft: iShares liefert 90 Titel.

#### P1.5 Scoring-Modul

- **Test:** `test_scoring.py` zieht mit um. Ein Sicherungstest prüft, dass das Ranking für den
  Golden-Datensatz identisch bleibt.
- **Implementierung:** `va_scoring.domain.scoring`.
- **Umgesetzt (19.10.2026):** `src/scoring.py` unverändert verschoben, `va-scoring` ist
  Laufzeitabhängigkeit (Image: `--refresh-package va-scoring`). Tests unter
  `services/scoring/tests/`. Golden-Mail mit `ranking.csv` und Kennzahlen unverändert.

#### P1.6 Notification-Modul

- **Test:**
  - Renderer gegen die Golden-Files
  - Versand gegen ein Fake-SMTP
  - Healthcheck-Ping gegen ein Fake-HTTP
- **Implementierung:**
  - Renderer mit Jinja-Template-Datei
  - Ports `ReportSender` und `Heartbeat`
  - Adapter für SMTP und Healthchecks.io
- **Review:** Der Fehlermail-Pfad (`_try_send_error_mail`) ist abgedeckt.
- **Umgesetzt (19.10.2026):** `va_notification.domain.report` (Template als Paketdatei
  `templates/report.html.j2`, im Image geprüft), Ports `ReportSender`/`Heartbeat`, Adapter
  `smtp` (eigene `SmtpConfig` statt der Settings) und `healthchecks`. `src/mailer.py`
  verdrahtet bis P1.8. Der Name der Fallback-Quelle steht in notification eigens, ein Test
  vergleicht ihn mit market-data. Golden-Mail unverändert.

#### P1.7 Datenbankzugriff je Modul

- **Test:** `tests/db/` nach Modulen aufteilen. Der Löschschutz-Test bleibt übergreifend.
- **Implementierung:** Modelle und Repositories ziehen zu ihrem Besitzer-Modul. Engine, Session
  und DDL-Helfer kommen nach `va-platform`. Die Alembic-Historie bleibt vorerst eine einzige.
- **Review:** Keine Fremdschlüssel über Schema-Grenzen.
- **Umgesetzt (19.10.2026):**
  - `va_platform.db`: Basis (`Base`, `APP_SCHEMAS`, `in_values`), Engine/Session, `ddl`
    (Migrationen importieren von dort).
  - `adapters/postgres` je Modul mit Modellen und Repository: `va_market_data` (dazu
    `snapshot_row`/`snapshot_values`), `va_scoring`, `va_notification` (`reporting`).
    `batch` und `RunRepository` bleiben bis P1.8 in `src/db`, ebenso Recorder und
    Altdaten-Import. `src/db/models/__init__.py` sammelt alle Modelle für Alembic.
  - scoring liest das Symbol aus `market_data.instrument` über eine schlanke
    Tabellenreferenz (`sqlalchemy.table`), nicht über das Modell: kein Import über die
    Service-Grenze, kein Fremdschlüssel. Übergang, bis die Symbole mit den Events kommen.
  - Die Services deklarieren ihre Laufzeitabhängigkeiten selbst (u. a. `sqlalchemy`;
    market-data zusätzlich pandas, yfinance, requests, tenacity, openpyxl, die seit P1.4
    nur über das Root-Projekt kamen).
  - Tests: `tests/db/{market_data,scoring,notification,batch}/`, Löschschutz,
    Pipeline und Altdaten-Import übergreifend. Neu `test_schema_boundaries.py`: jedes
    Schema hat genau ein Besitzer-Modul, keine Fremdschlüssel über Schema-Grenzen (Modelle
    und migrierte DB). `alembic check` meldet keine Abweichung der Modelle.

#### P1.8 Event-Bus im Prozess, Composition Root

- **Test:**
  - Vertragstests für die Bus-Schnittstelle: Zustellung, Fan-out, Verhalten bei Fehlern. Sie
    sind über eine parametrisierte Fixture so geschrieben, dass sie später unverändert auch
    gegen NATS laufen.
  - End-to-End-Test: Die Pipeline über den Bus mit Fakes erzeugt die Golden-Mail.
- **Implementierung:** Schnittstelle `EventBus` und `InProcessBus` in `va-platform`, Handler in
  den Modulen. `main.py` verdrahtet nur noch.
- **Review:** `/simplify` zusätzlich, weil hier der größte Umbau zusammenläuft.
- **Umgesetzt (19.10.2026):**
  - `va_platform.bus`: `EventBus`, `InProcessBus` (jede Zustellung als JSON-Kopie,
    Fan-out, Wiederholung bis `max_deliver`, danach `DeadLetter`), `follow_up` für
    Folge-Events (Korrelation = Run, Ursache = auslösendes Event).
  - Handler: market-data `RunRequestedHandler` (Anwendungsfall `take_snapshot`), scoring
    `SnapshotCompletedHandler`, notification `NotificationHandler`. Jeder Handler fängt
    seine Fehler und meldet `screening.run.failed`. Speicher je Modul in
    `adapters/postgres/store.py`; scoring liest Instrument-IDs nur noch (kein Anlegen).
  - `src/composition.py` (`Adapters`, `build_adapters`, `wire`), `src/run_tracker.py`
    (Vorläufer der Run-Projektion im web-api), `src/main.py` startet nur die Kette.
    Im Batch `max_deliver=1`: Die Handler wiederholen nichts selbst, ein zweiter Abruf
    kostete Minuten. Ein Dead Letter beendet den Lauf über `screening.run.failed`.
  - Fällt trotzdem etwas aus dem Bus heraus oder endet die Kette ohne Ergebnis, schließt
    `main.py` den Lauf als `failed` ab und alarmiert (Ping `/fail`, Fehlermail).
  - Contracts: `RunFailedV1.detail` (Traceback für die Fehlermail) additiv, Konstante
    `REASON_NO_DATA`.
    `parse_envelope` parametrisiert mit dem Payload-Modell; vorher verlor ein
    weitergereichtes Event beim Serialisieren seine Payload.
  - Bewusste Unterschiede zum alten Ablauf: Scheitert der Mailversand, bleibt
    `batch.run.report_id` leer (der Report verweist über `run_id` auf den Lauf); scheitert
    der Abruf, bleibt `universe_size` leer. Scheitert market-data nach `start_fetch`, bleibt
    auch `batch.run.fetch_run_id` leer, obwohl der Abruf in `market_data.fetch_run` steht:
    `RunFailedV1` trägt keine `fetch_run_id`. Der Abschluss von `batch.run` ist immer
    „sicher“ (ein DB-Fehler dort ändert den Exit-Code nicht mehr, auch nicht im Dry-Run).
  - Tests: Bus-Verträge (`packages/va-platform/tests`), Handler je Modul, RunTracker,
    Golden-Mail über den Bus (`tests/test_pipeline_bus.py`, HTML byte-gleich).
    `test_main`/`test_pipeline_db` bekommen die Adapter injiziert.

#### P1.9 Aufräumen

- **Test:** keine neuen. Der import-linter läuft ohne Ausnahmen durch.
- **Implementierung:** Die alten Module in `src/` entfernen. CLAUDE.md anpassen (Ort von
  `FIELD_MAP`, Ablauf „Neuer Scoring-Faktor“) und die Projektstruktur im README aktualisieren.
- **Umgesetzt (19.10.2026):** `src/universe.py`, `src/data_fetcher.py` und `src/mailer.py` sind
  in `src/composition.py` aufgegangen (`load_universe`, `DEFAULT_FALLBACK_CSV`, Abruf über
  `YahooFundamentals`, `smtp_config`). In `src/` bleiben der Batch-Einstieg (`main`,
  `composition`, `run_tracker`, `config`, `logging_setup`) und `db` (Schema `batch`,
  Migration, Altdaten-Import). Der import-linter hält alle Verträge ohne Ausnahmen ein,
  `src` heißt dort jetzt „Batch“ statt „Altbestand“. CLAUDE.md (Architektur, Rezepte) und
  README (Projektstruktur) beschreiben den neuen Stand.
- **Gesamt-Review Phase 1 (19.10.2026):**
  - Ein unendlicher Wert (`inf`) wird beim Einlesen in den Contract zu `None` und kostet
    nur dieses Feld, nicht mehr den Lauf (`missing_to_none`).
  - Ein Fehler beim Melden des Fortschritts bricht den Abruf nicht mehr ab.
  - `ERRORS_SEPARATOR` gibt es nur noch im Contract.
  - va-platform deklariert numpy und pandas, der Batch va-contracts und va-platform als
    Laufzeitabhängigkeit.
  - Coverage schließt va_platform ein (pyproject, Makefile, CI).
  - `mock_universe_df` hat eine Quelle (`services/scoring/tests/fixtures/mock_universe.json`).
  - Veraltete Verweise in Docstrings und CLAUDE.md sind korrigiert.

#### P1.10 Fix-Paket Spec-Abgleich

Aus dem Abgleich von Code und Specs am 30.10.2026 entstanden (Stand `8580e7d`, CI grün). Keiner
der Befunde stammt aus dem Umbau in Phase 1, alle sind älter. Ranking und Mail ändern sich nicht,
die Golden-Files der Mail, der Kennzahlen und der Contracts bleiben unverändert. Das Paket kommt
vor P2b.1, weil P2b.1 neue Tabellen anlegt und sich auf den Löschschutz-Test verlässt.

- **Test:**
  - **Jahresabschlüsse:** Ein Netzfehler oder Rate-Limit beim Abruf von `income_stmt`,
    `balance_sheet` oder `cashflow` löst den Retry von `_ticker_data` aus. Nach dem letzten Versuch
    gilt der Titel als nicht abrufbar (`fetch failed`), rot.
    - Heute schluckt yfinance den Fehler (`hide_exceptions`) und liefert eine leere Tabelle. Der
      Retry greift nie, der Titel zählt als Erfolg mit leeren Kennzahlen, und in `errors` steht
      nichts. F1.5 hat das nur für die Zusatzabrufe behoben.
    - Getestet wie in F1.5 mit gepatchter HTTP-Schicht (`YfData.get`) oder einem Fake nach dem
      Muster von `_SwallowingTicker`.
    - Ein leerer Abschluss ohne Fehler bleibt leer und wird kein Fehler.
  - **Löschschutz:** `tests/db/test_protection.py` prüft je Tabelle auch den Schutz gegen UPDATE.
    - Auf jeder Tabelle außer `UPDATABLE_TABLES` muss `va_no_update` stehen, auf diesen dreien
      genau `va_guard_update`. Heute prüft der Test nur DELETE und TRUNCATE.
    - Die Liste der Schemas kommt aus `va_platform.db`, nicht aus einer Kopie im Test. Sonst würde
      ein neues Schema, das in der Kopie fehlt, still nicht geprüft.
    - Gegenprobe: Eine Tabelle ohne UPDATE-Trigger lässt den Test scheitern.
  - **Abschluss eines Laufs:** Ein UPDATE auf `batch.run` oder `market_data.fetch_run`, das
    `finished_at` nicht setzt, wird abgelehnt (rot). Heute lässt `va_guard_finished` beliebig
    viele UPDATEs zu, solange der Lauf offen ist.
  - **Contract:** `FundamentalsV1.from_flat` macht aus `NaT` und `pd.NA` ein `None`, statt den
    Abruf-Schritt scheitern zu lassen (rot). Heute behandelt `missing_to_none` nur NaN und inf.
  - **Dead Letter:** Die Fehlermail nach einem Dead Letter enthält den Traceback, nicht nur
    `repr()` (rot, `src/main.py`).
  - **Steuersatz:** `FetcherConfig` und `YahooFundamentals` verlangen `default_tax_rate`. Heute
    fallen beide still auf eine eingebettete 0,27 zurück (rot).
  - **Sicherungstest Scoring:** Ein Titel ohne Quality-Score bekommt heute den Value-Score als
    Composite und kein Value-Trap-Flag. Der Test macht dieses Verhalten sichtbar, bis über die
    Entscheidung unten befunden ist.
- **Implementierung:**
  - **Jahresabschlüsse:** `_ticker_data` ruft die Abschlüsse in `_yahoo_errors_raised()` ab.
    - Nach dem letzten Versuch kostet der Fehler den ganzen Titel, wie heute jeder Fehler, der aus
      `_ticker_data` herauskommt.
    - Begründung: Ohne Abschlüsse blieben nur P/B und Shareholder Yield, und der Titel bekäme über
      den Value-Score allein trotzdem einen Rang (siehe Entscheidung unten).
  - **Trigger:** `va_guard_finished` verlangt `NEW.finished_at IS NOT NULL`.
    - Dazu eine neue Migration `0005`. Sie schreibt die Funktion selbst aus, statt sie aus
      `va_platform.db.ddl` zu importieren, und `ddl.py` bekommt dieselbe Änderung. So sind frische
      und migrierte Datenbanken gleich.
    - Heute ändern nur `write_run_finish` und `write_fetch_run_finish` diese Tabellen. Beide
      setzen `finished_at`.
  - **Contract:** `missing_to_none` erkennt fehlende Werte ohne pandas-Import. Die Import-Grenze
    von `va_contracts` bleibt.
  - **Dead Letter:** `src/main.py` gibt `traceback.format_exception(dead.error)` weiter.
  - **Steuersatz:** `FetcherConfig.default_tax_rate` hat keinen Default mehr. Der Wert kommt nur
    aus den Settings.
  - **Untergrenze:** Die Untergrenze von 2 Faktoren in `_composite_mean` wird ein Feld in
    `ScoringConfig` (Standard 2). P2b.2 übernimmt es in `ScoringProfileParams`.
  - **yfinance-Namen:** Die `info`-Schlüssel (`marketCap`, `currentPrice`, `priceToBook`,
    `sector` usw.) und der Aufbau des FX-Symbols (`…=X`, `lastPrice`) kommen in eine Tabelle
    `INFO_FIELDS` am Kopf von `yahoo.py`. Heute stehen sie außerhalb der Tabellen, das verletzt
    die CLAUDE.md-Regel „yfinance-Feldnamen“.
  - **Abhängigkeit:** va-platform deklariert `psycopg`, weil die Engine `postgresql+psycopg`
    erzwingt. Heute steht es nur im Root-Projekt.
  - **Defaults im Report:** `build_report` verliert die veralteten Defaults (`version="0.2.0"`,
    Gewichte, `top_n`/`bottom_n`). Aufrufer übergeben sie ohnehin.
- **Doku:**
  - **CLAUDE.md:**
    - Rezept „Neues Workspace-Mitglied“:
      - Laufzeitabhängigkeit statt Dev-Gruppe.
      - Ergänzen: `testpaths`, Coverage (`[tool.coverage.run] source`, `--cov` in Makefile und
        CI) und die eigenen `[tool.uv.sources]` des Mitglieds. Heute würden die Tests eines neuen
        Mitglieds still nicht gesammelt.
    - Earnings Stability rechnet mit σ geteilt durch den Mittelwert der Beträge. So rechnet der
      Code seit dem ersten Commit, die Golden-Files halten das fest. Dasselbe im README.
    - „ADR-0001 bis ADR-0009“ wird „bis ADR-0011“.
    - Rezept „Neue Mail-Empfänger“: dazu `NotificationConfig.recipient` in `src/composition.py`.
    - `INFO_FIELDS` in die Liste der yfinance-Tabellen.
    - „CSV-Vollranking“ heißt: alle bewerteten Titel. Gefilterte und gescheiterte Titel fehlen in
      der CSV, stehen aber in der DB.
    - Rezept „Neues Universum“: `MIN_MARKET_CAP` wird in der Handelswährung verglichen. Das ist
      korrekt, solange das Universum nur `.DE`-Titel hat.
  - **code-struktur.md:**
    - Status und Ist-Analyse auf den Stand nach Phase 1 bringen.
    - Ports wie umgesetzt beschreiben: `load(fallback, cfg, today) -> LiveUniverse`,
      `fetch(ticker, history) -> Fundamentals` und `SnapshotStore` statt `RawFinancials`.
    - Validierung liegt in `domain/universe.py`.
    - Sieben import-linter-Verträge, `src` heißt „Batch“.
  - **architecture/README.md:**
    - Den Statusblock um Phase 0, Phase 1 und F1 ergänzen.
    - pyarrow bleibt für den Altdaten-Import.
    - pandas steht auch in va-platform und notification.
  - **README:**
    - Die Pipeline läuft über den Event-Bus statt über `send_report()`.
    - Das Schema `market_data` enthält auch die F1-Tabellen.
  - **Dieser Plan:**
    - F1.1 bis F1.6: je ein Hinweis, wohin die Module gezogen sind
      (`va_market_data.domain.consensus`/`history`, `adapters/yahoo.py`, `PostgresSnapshotStore`).
    - P2b.1: Die nächste freie Migration ist nach diesem Paket `0006`.
    - P1.2: „Pflicht sind nur Symbol, Name und Index“ gilt für `FundamentalsV1`, nicht für die
      Event-Payloads.
    - F1.3: Ab 2000 angefragt, Yahoo liefert ab etwa 2015.
    - P1.8, bewusster Unterschied: Scheitert der Abruf nach `start_fetch`, bleibt
      `batch.run.fetch_run_id` leer.
  - **Docstrings:**
    - `tests/test_contracts_v1.py`: „Altbestand“ und `main._ticker_label`.
    - `va_platform/__init__.py`: nennt Settings-Basis und Logging, aber nicht den Bus.
    - `services/scoring/tests/conftest.py`: „Kopie“.
    - Kommentar an `RunFailedV1.scoring_run_id`: Das Feld gilt nicht nur beim Rescore. Es ist ein
      `#`-Kommentar und ändert das Schema nicht.
    - Migration `0002`: `src.consensus`.
- **Grün:** Standard. Alle Golden-Files bleiben unverändert.
- **Review:** `/code-review high`. Gegenprobe zum Löschschutz-Test wie bei P1.1: Eine Tabelle ohne
  UPDATE-Trigger einbauen und den Test rot sehen.
- **Bewusst offen:**
  - **Alte Migrationen:** `0001` bis `0004` importieren ihre DDL aus `va_platform.db.ddl`. Ändert
    sich dort später etwas, weichen frische von migrierten Datenbanken ab. Sie bleiben, bis die
    Migrationen in Phase 5 je Service getrennt werden. Ändert eine Migration bestehende DDL (wie
    `0005` die Trigger-Funktion), schreibt sie sie aus, und ein Test vergleicht sie mit `ddl.py`.
    Neue Tabellen bekommen weiter `protect_table()`, den Schutz prüft `test_protection.py`.
  - **`notification.report.sent`** kommt auch bei `notify=False`, ohne dass eine Mail rausging.
    Wird erst mit Phase 3/4 relevant und dann im Contract geklärt.
  - **Randfälle des `InProcessBus`:** ein Fehler in `on_dead_letter` und die Reihenfolge der
    Abonnenten von `screening.run.failed`. Der Batch nutzt je Lauf einen frischen Bus, NATS
    ersetzt ihn in P4.3.
  - **Versandprotokoll:** Alarme aus dem Fallback in `src/main.py` (`notify_failure_without_run`)
    stehen nicht darin.
  - **`frequency` beim Lesen:** Die Lese-Methoden für `statement_value` prüfen `frequency` nicht.
    Ein Tippfehler ergibt ein leeres Ergebnis.
  - **Methodiktext im Template:** Er nennt feste Quartile statt der Schwellen 0,70/0,30. Das kommt
    mit P2b.3 (Profil im Footer).
- **Umgesetzt (30.10.2026):**
  - **Abweichungen vom Plan:**
    - Neben `INFO_FIELDS` gibt es `STATEMENT_FIELDS` (Attribute der Jahresabschlüsse) und
      `FX_FIELDS`. Der Ersatz `financials` für `income_stmt` entfällt, yfinance ab 1.7 hat immer
      `income_stmt`. `INFO_FIELDS` hält den Vorrang wie bisher mit `or`: Beim Kurs gilt
      `regularMarketPrice`, wenn `currentPrice` leer oder 0 ist.
    - Nur die drei Abschlüsse laufen in `_yahoo_errors_raised()`, `info` nicht. Dort verschluckt
      yfinance nur HTTP-Fehlerantworten, Netzfehler und Rate-Limit kommen schon an. Eine
      Fehlerantwort allein des Zusatzabrufs für `info` kostete sonst den ganzen Titel.
    - `build_report` behält die Defaults für `top_n`, `bottom_n` und die Gewichte. Sie
      entsprechen den Konfigurationswerten, und Tests sowie die J4125-Prüfung im Image nutzen
      sie. Nur die veraltete Versionsnummer `0.2.0` wird der Platzhalter `dev`.
    - Die Untergrenze heißt `ScoringConfig.min_factor_count`. Sie landet über `asdict` in der
      Konfiguration jedes neuen `scoring_run`.
  - **Tests:** Rot gesehen haben 13 neue Tests, aus dem erwarteten Grund (`9509864`). Dazu
    kommen:
    - ein Vergleich der Trigger-Funktion zwischen Migration `0005` und `ddl.py`
      (`tests/test_migrate.py`);
    - eine eingebaute Gegenprobe zum Löschschutz: eine Tabelle nur mit DELETE- und
      TRUNCATE-Trigger wird gemeldet.
  - **Live-Probe** am 30.10.2026: Basisabruf mit dem neuen Code für alle 90 Titel der
    Fallback-CSV. Kein Titel gescheitert, keiner mit leeren Abschlüssen oder ohne
    Marktkapitalisierung, im Median 1,0 s je Titel.
  - **Review** (`/code-review high`), behoben in `e1068fe`:
    - Nach einem Rate-Limit wiederholt der Basisabruf nicht mehr, wie die Zusatzabrufe.
    - `errors` nennt die Ursache statt `RetryError[...]`.
    - Ein Test prüft, dass jeder `INFO_FIELDS`-Eintrag mindestens einen Kandidaten hat.
  - **Review, bewusst offen:**
    - Ein Retry lädt auch `info` erneut. Das kostet nur im Fehlerfall zwei Anfragen.
    - `batch.run.error` bekommt nach einem Dead Letter weiter nur die Fehlermeldung. Den
      Traceback hat die Fehlermail.

**Entscheidung, nicht Teil des Pakets: Titel ohne Quality-Score**

> **Entschieden am 30.10.2026: Variante 1**, umgesetzt als eigenes Paket
> [M1](#m1-kein-composite-ohne-beide-teilscores).

- **Bis dahin:** Liegen weniger als 3 von 5 Quality-Faktoren vor, ist der Composite der Value-Score
  allein (`va_scoring.domain.scoring.score`). Das Value-Trap-Flag kann dann nicht greifen.
- **Betroffen:** echte Titel, etwa die Deutsche Bank (2 von 5 Quality-Faktoren). Ein Titel ohne
  Quality-Daten steht damit besser da als einer mit mittelmäßiger Quality. Das widerspricht
  CLAUDE.md: Quality soll Value-Traps unterdrücken.
- **Herkunft:** Das Verhalten stammt aus dem ersten Commit und ist nirgends dokumentiert.
- **Möglichkeiten:**
  1. Kein Composite ohne beide Teilscores: Der Titel bekommt keinen Rang und steht am Ende. Das
     entspricht der Regel aus ADR-0011: Wer unter den Mindestanteil fällt, bekommt keinen
     Composite-Score.
  2. Ein fehlender Teilscore zählt neutral (0,5).
  3. So lassen und in CLAUDE.md dokumentieren, bis F2.4 die Finanzwerte gesondert behandelt.
- **Folgen:** Varianten 1 und 2 ändern Ranking und Golden-Files. Sie gehören deshalb in die
  Entscheidung über ADR-0011 oder in ein eigenes Paket mit `--update-golden`. Der Replay-Vergleich
  aus [regressionstest.md](regressionstest.md) zeigt vorher, welche Titel sich verschieben.

### Methodik-Korrekturen

Bewusste Änderungen am Ranking außerhalb von ADR-0011. Sie liegen nicht in Phase 1, weil dort die
Golden-Files gleich bleiben müssen.

#### M1 Kein Composite ohne beide Teilscores

Entschieden am 30.10.2026 (Variante 1 aus P1.10).

- **Voraussetzung:** P1.10 (Sicherungstest `TestMissingQualityScore`).
- **Test:**
  - Der Sicherungstest aus P1.10 wird bewusst umgedreht: Ein Titel ohne Quality-Score bekommt
    keinen Composite und keinen Rang vor den bewerteten Titeln (rot).
  - Dasselbe für einen Titel ohne Value-Score (rot).
  - Titel ohne Composite stehen nicht in Top- und Flop-Liste der Mail, aber in der CSV, hinter
    allen bewerteten Titeln.
  - Die Golden-Files bleiben gleich: Im Golden-Datensatz haben alle Titel beide Teilscores.
- **Implementierung:** In `score()` entsteht der Composite nur, wenn Value- und Quality-Score
  vorliegen. Das Value-Trap-Flag bleibt wie es ist: Ohne Quality-Score kann es nicht greifen,
  der Titel hat dann aber auch keinen Rang mehr.
- **Review:**
  - Vergleich alt gegen neu mit echten Daten aller 90 Titel: Welche Titel verlieren ihren Rang,
    wie verschieben sich Top 20 und Flop 10?
  - Die Doku zur Methodik (CLAUDE.md, README) nennt die Regel.
- **Folge:** Betroffene Titel zählen in Betreffzeile und Kopf der Mail als „fehlgeschlagen“, und
  der Lauf heißt dann `partial`. So zählt die Mail heute schon Titel unter der Größenschwelle.
  Bis F2.4 einen Abschnitt „Finanzwerte“ bringt, erscheinen betroffene Banken nur in der CSV.
- **Umgesetzt (30.10.2026):**
  - Tests rot in `1ba0454`, Umsetzung in `aa236f4`. Der Composite ist
    `value_weight × Value + quality_weight × Quality`, fehlt ein Teilscore, bleibt er leer. Die
    Golden-Files sind unverändert.
  - **Vergleich alt gegen neu** mit echten Daten aller 90 Titel vom 30.10.2026 (Abruf mit dem
    Code aus P1.10, Zusatzdaten abgeschaltet):
    - Deutsche Bank und Commerzbank standen auf Platz 1 und 2, allein über den Value-Score
      (0,82 bzw. 0,81) ohne Quality-Score. Sie verlieren den Composite.
    - Sonst hat kein Titel nur einen Teilscore. Alle anderen rücken um zwei Plätze auf, ihr
      Composite ist exakt gleich.
    - Neu in der Top 20 sind Ströer und Fuchs. Die Flop 10 und das eine Value-Trap-Flag bleiben
      gleich.
    - Die Mail heißt `[partial 88/90] … Top: Allianz` statt `[ok 90/90] … Top: Deutsche Bank`. Im
      Kopf steht „2 fehlgeschlagen“, `batch.run` steht auf `partial`. Exit-Code und
      Healthcheck-Ping bleiben Erfolg.
  - **Bewusst so belassen** (Entscheidung 30.10.2026): Die Mail zählt Titel ohne Composite
    weiter als „fehlgeschlagen“, der Lauf heißt dann `partial`. Sie getrennt von gescheiterten
    Abrufen zu zählen, änderte Template und Golden-Files und wäre ein eigenes Paket.
  - **Nachtrag (UI-Sichtung 12/2026, F03):** Dieses Paket ist umgesetzt. Fehlgeschlagen ist
    nur noch ein Titel, dessen Abruf scheiterte (ohne Marktkapitalisierung, wie
    `fetch_run.ok_count`):
    - scoring schreibt die Zahl der abgerufenen Titel als `fetched_count` in
      `scoring.run.completed` (optional, ältere Events ohne sie zählen wie bisher die Titel im
      Ranking).
    - Der `RunTracker` des Batches zählt sie aus `marketdata.snapshot.completed`, die Projektion
      im web-api aus `web.snapshot_row.fetch_ok`. Der Lauf ist `partial` nur bei gescheiterten
      Abrufen.
    - Die Mail heißt `[ok 90/90] Value-Screening DAX/MDAX …` (sonst `[teilweise 89/90]`), im
      Kopf „88 bewertet, 2 ohne Composite, 0 fehlgeschlagen“. „Ohne Composite“ umfasst auch die
      Titel unter der Größenschwelle.
    - Das UI leitet „ohne Composite“ aus Universum, Bewerteten und Gescheiterten ab, ohne neues
      Feld in der API.
    - Gespeicherte Läufe behalten Status und Zähler (die DB ändert abgeschlossene Läufe nicht).

### Track U – Umgebungen (lokal und NAS)

Beschlossen am 30.10.2026, Zielbild und Entscheidungen in [umgebungen.md](umgebungen.md).

#### U1 Lokaler Stack

- **Test (rot):**
  - Compose ohne Docker-Daemon (`docker compose config`, in einem temporären Ordner mit einer
    Dummy-`.env`):
    - Lokal wird `value-analyzer` aus dem Arbeitsstand gebaut, hat das Profil `run` und läuft
      ohne Cron.
    - SMTP zeigt fest auf Mailpit (`SMTP_PLAIN`), `HEALTHCHECK_URL` ist leer, auch wenn die
      `.env` etwas anderes sagt.
    - Alle veröffentlichten Ports binden nur an `127.0.0.1`.
    - pgweb nutzt die Rolle `va_read` und `--readonly`.
    - Die Datenbank liegt unter `./.local/pgdata`.
    - Die NAS-Definition allein bleibt, wie sie ist: Image aus GHCR, kein Build, weder
      Mailpit noch pgweb.
  - `SmtpSender` mit `plain`: kein STARTTLS, kein SSL, kein Login.
  - Settings: `SMTP_PLAIN` ist standardmäßig aus und landet in `SmtpConfig`.
- **Implementierung:**
  - `docker-compose.local.yml`: Mailpit und pgweb mit fester Version.
  - `SMTP_PLAIN` in Settings, `SmtpConfig` und `SmtpSender`.
  - `.env.local.example`.
  - `make local-up`, `local-run`, `local-dry`, `local-regression`, `local-logs`, `local-down`.
  - Doku: README, CLAUDE.md.
- **Fertig, wenn:** `make local-up && make local-run` eine echte Mail in Mailpit erzeugt und die
  Ergebnisse in pgweb zu sehen sind.
- **NAS:** nichts. `docker-compose.yml` bleibt die Definition des Live-Betriebs.
- **Umgesetzt (30.10.2026):**
  - Tests rot in `d10dc19`, Umsetzung in `1f0fb42`, Review-Korrektur in `64706f3`.
  - **Abweichung vom Vorschlag:** keine eigene `compose.nas.yaml`. Die bestehende
    `docker-compose.yml` bleibt die NAS-Definition, damit eine NAS nach `git pull` ohne
    Änderung an ihrer `.env` weiterläuft.
  - **Ergänzt:**
    - Der lokale Stack hat einen eigenen Projektnamen (`value-analyzer-local`) und eigene
      Containernamen.
    - Der Port der Datenbank lässt sich über `LOCAL_DB_PORT` verlegen.
    - Grund: Auf dem Entwicklungsrechner lief noch ein `value-analyzer-db` aus dem alten
      Worktree `phase-0` (`restart: unless-stopped`). Er belegte Port 5432 und den
      Containernamen.
  - **Probelauf (30.10.2026, echte Yahoo-Daten):**
    - `make local-up` und `make local-run` laufen durch. In Mailpit liegt die Mail
      `[partial 88/90] … Top: Allianz` mit CSV-Anhang.
    - pgweb zeigt als `va_read` alle Schemas und lehnt Schreibzugriffe ab.
    - Der Lauf steht in `batch.run` (`partial`, Exit 0). Ein Healthcheck-Ping ging nicht raus.
    - `make local-regression` meldet den Lauf als gleich.
  - **Hinweis zum Rechner:** Docker Desktop legt seine Daten auf C: ab (rund 41 GB). Bei einem
    vollen Laufwerk bricht der Image-Build mit `input/output error` ab. Der Speicherort lässt
    sich in Docker Desktop verlegen (Settings → Resources → Advanced → Disk image location).

#### U2 NAS-Daten lokal

- **Test:** Ein Dump aus der Test-Datenbank wird in eine leere lokale Datenbank eingespielt;
  Rollen und Rechte stimmen danach. In eine Datenbank mit Daten wird nichts eingespielt.
- **Implementierung:** `make local-restore DUMP=…` (pg_restore in den lokalen Container) und die
  Beschreibung, wie der Dump von der NAS auf den Rechner kommt.

#### U3 Test auf der NAS (optional)

- **Test:** `image_tags.py` vergibt für `feat/**` ein eigenes Tag (`branch-<name>`), aber nie
  `latest`.
- **Implementierung:** CI schiebt Branch-Images. Ein zweites Compose-Projekt auf der NAS
  (`-p va-test`) bekommt eine eigene Datenbank, gefüllt aus einem Dump der Live-Daten, dazu
  Mailpit und keinen Cron.

#### U4 Analysen im Browser

Entschieden am 31.10.2026: P3.1, P3.2, P3.4, P3.5, P3.6 und aus P3.7 die Ansichten Ranking, Runs
und Titel-Detail kommen vor Phase 2b. Die Pakete stehen unter Phase 3, hier nur das, was U4
an ihnen ändert:

- **Lokal zuerst:** Das web-api läuft bis P3.6 nur im lokalen Stack (`docker-compose.local.yml`)
  unter `127.0.0.1:8000`, mit Swagger unter `/docs`. Auf die NAS kommt es mit dem
  frontend-Container (P3.6). Dort hat es keinen eigenen Port.
- **Ein Image:** Das web-api läuft aus demselben Image wie der Batch, nur mit anderem Befehl
  (`uvicorn`). Eigene Images je Service bleiben bei P5.1.
- **Eigener Lesezugang:** `WEB_API_DATABASE_URL` mit der Rolle `va_read`, dazu eine
  schreibgeschützte Verbindung. Die Zugangsdaten des Batches (`DATABASE_URL`, SMTP) bekommt es
  nicht.
- **Keine Imports aus den Fach-Services:** Das web-api ist ein Service für sich (Vertrag
  „Services importieren einander nicht“). Es liest in P3.2 mit eigenen Abfragen aus den
  Schemas, aus denen ab Phase 4 Projektionen werden.
- **UI-Bibliothek:** Angular Material, entschieden am 31.10.2026.

#### U5 Lokaler End-to-End-Test

Geplant am 31.10.2026 als nächstes Paket, vor P2b.1. Ziel: Ein Befehl auf dem
Entwicklungsrechner prüft die ganze Kette, so wie sie auf der NAS läuft. Die Kette: Universum,
market-data, Datenbank, scoring, notification mit der Mail in Mailpit, web-api hinter nginx und
das UI im Browser.

**Stand vor U5:**
- Der lokale Stack aus U1 und U4 läuft: `make local-up`, `make local-run`, `make local-ui`
  bzw. `make ui`.
- Geprüft wird von Hand: Mail in Mailpit, Daten in pgweb, Ansichten im Browser.
- Jeder Lauf fragt iShares bzw. Deka, OpenFIGI und Yahoo ab. Das dauert und hängt an Yahoo,
  und das Ergebnis ist jedes Mal anders. Feste Erwartungswerte gibt es so nicht.
- Die Angular-Tests (Vitest) laufen gegen nachgebaute HTTP-Antworten, nie gegen das echte
  web-api.
- Die CI prüft nginx vor dem web-api (`docker/frontend-smoke.sh`), aber mit leerer Datenbank.

**U5.1 Replay-Quelle statt Yahoo**
- **Neues Setting `REPLAY_SOURCE`:** der Pfad zu einer Fixture aus `tests/fixtures/replay/`.
  - Ist es gesetzt, liefert der Adapter `va_market_data.adapters.replay` das Universum und die
    Fundamentaldaten aus dieser Datei, über die Ports `UniverseSource` und
    `FundamentalsProvider`.
  - Abgefragt wird dann weder iShares noch Deka, OpenFIGI oder Yahoo. Konsens, Quartale,
    Aktienanzahl und Kurse bleiben leer.
  - Die ISIN kommt aus der Fallback-CSV.
- **Kennzeichnung:** Der Abruf wird mit `provider = "replay"` gespeichert. Der Lauf trägt den
  Pfad in seinen Settings und ist so in der DB nie mit einem echten Abruf zu verwechseln.
- **Schutz:** Die Settings lehnen `REPLAY_SOURCE` ab, wenn `SMTP_PLAIN` aus ist oder
  `HEALTHCHECK_URL` gesetzt ist. Eine Mail mit Replay-Daten kann so nie über Gmail
  hinausgehen.
- **Verdrahtung:** `build_adapters` in `src/composition.py` wählt Universum und Abruf nach
  `REPLAY_SOURCE`.
- **Test (rot):**
  - Fixture → `Fundamentals` → `to_flat_dict()` ergibt wieder die Snapshot-Zeilen.
  - Das Universum hat 90 Titel mit Index und ISIN.
  - Settings: `REPLAY_SOURCE` ohne `SMTP_PLAIN` oder mit `HEALTHCHECK_URL` wird abgelehnt.
  - Mit gesperrtem Socket geht kein Aufruf nach außen.
  - DB-Test: Ein Lauf mit `REPLAY_SOURCE` ergibt dieselben Scores, Ränge und Flags wie die
    Fixture, der Abruf hat `provider = "replay"`.

**U5.2 E2E-Stack und Prüfungen (`make local-e2e`)**
- **Eigener Stack:** Compose-Projekt `value-analyzer-e2e` (`docker-compose.e2e.yml` über den
  beiden anderen).
  - Die Datenbank liegt auf tmpfs, ohne Volume. Wie bei `make test-db` ist sie eine
    Wegwerf-Datenbank: Replay-Daten landen nie in `.local/pgdata`.
  - Eigene Ports, nur auf `127.0.0.1`: UI auf 18080, Mailpit auf 18025. So läuft der Stack
    neben dem lokalen.
  - Das web-api hat keinen eigenen Port und ist wie auf der NAS nur über nginx erreichbar.
- **Ablauf von `make local-e2e`:**
  1. Images aus dem Arbeitsstand bauen.
  2. db, Mailpit, web-api und frontend starten.
  3. Einen Batch-Lauf mit `REPLAY_SOURCE` ausführen.
  4. Die Prüfungen laufen lassen.
  5. Den Stack abbauen, auch bei einem Fehler. Bei Fehlern vorher die Logs ausgeben.
- **Prüfungen:** pytest unter `tests/e2e/` mit Marker `e2e`. Ohne `E2E_BASE_URL` werden sie
  übersprungen, wie die DB-Tests ohne `TEST_DATABASE_URL`.
  - Der Batch endet mit Exit 0, `/api/v1/runs` zeigt den Lauf als abgeschlossen.
  - Mailpit-API: In Mailpit liegt genau eine Mail. Ihr Betreff nennt den Top-Titel der
    Fixture. Die angehängte CSV gleicht der CSV der Fixture inhaltlich, bis auf die
    Datumsfelder. Verglichen wird mit dem Vergleich aus `src/regression/compare.py`.
  - `/api/v1/ranking/latest` über nginx: Scores und Ränge wie in der Fixture.
  - `/api/v1/reports/{id}` liefert dasselbe HTML wie die Mail.
  - Frontend: `/` liefert die App mit den Sicherheits-Headern. Ein unbekannter Host bekommt
    keine Antwort.
- **Frontend ohne Node-Build in Docker:** Auf C: waren am 31.10.2026 nur 3,1 GB frei, und
  Docker Desktop liegt dort. `make local-e2e` baut Angular deshalb mit npm auf E:
  (`frontend/dist`). Build und nginx-Template hängt es in dasselbe Basis-Image
  (`nginx-unprivileged:1.30.6`). Das echte Frontend-Image prüft weiter die CI.
- **CI:** Der Job „Docker Build + J4125-Pruefung“ führt dieselben Prüfungen mit den frisch
  gebauten Images aus und ersetzt damit `docker/frontend-smoke.sh`.
- **Live-Variante `make local-check`:** dieselben Prüfungen ohne Vergleichswerte, gegen den
  laufenden lokalen Stack mit echten Yahoo-Daten nach `make local-run`. Geprüft wird: Lauf
  abgeschlossen, Mail da, Ranking nicht leer, UI erreichbar.

**U5.3 Browser-Test des UI (Playwright)**
- **Setup:** `@playwright/test` im Frontend, nur Chromium. Die Tests laufen gegen den Stack aus
  U5.2, `make local-e2e` ruft sie mit auf.
- **Prüfungen:**
  - Das Ranking zeigt die Top-Titel der Fixture in der richtigen Reihenfolge.
  - Ein Klick auf einen Titel öffnet das Titel-Detail.
  - Die Runs zeigen den Lauf. Im Detail steht die Mail im iframe mit `sandbox`.
  - In der Konsole stehen keine Fehler, auch keine Verstöße gegen die CSP.
- **Speicherort:** Die Browser liegen auf E: (`PLAYWRIGHT_BROWSERS_PATH=.local/playwright`),
  nicht unter `%LOCALAPPDATA%` auf C:.
- **CI:** installiert Chromium (`npx playwright install --with-deps chromium`) und führt die
  Browser-Tests gegen den Stack aus.

**Fertig, wenn:**
- `make local-e2e` läuft ohne Zugriff auf Yahoo, iShares, Deka und OpenFIGI in wenigen
  Minuten grün durch.
- Ein absichtlich anderes Gewicht (`VALUE_WEIGHT=0.5`) färbt es rot.
- Die CI macht dieselbe Prüfung bei jedem Push.

**NAS:** nichts. `REPLAY_SOURCE` bleibt dort leer, die Settings verhindern es ohnehin
zusammen mit Gmail.

**Umgesetzt (31.10.2026):**
- **U5.1:** `va_market_data.adapters.replay` und `REPLAY_SOURCE` (`FilePath`, nur mit
  `SMTP_PLAIN` und ohne `HEALTHCHECK_URL`). Die Composition Root liest die Fixture erst im Lauf.
  Ein Fehler darin lässt dann den Lauf scheitern, statt wie eine ausgefallene Datenbank
  auszusehen. Der DB-Test zeigt: Ein ganzer Lauf ergibt dieselben Scores, Faktor-Ränge und
  dieselbe CSV wie die Fixture.
- **U5.2:** `docker-compose.e2e.yml`, `docker/e2e.env`, `docker/e2e.sh`, `make local-e2e` und
  `make local-check`. Die CI ruft `docker/e2e.sh` mit ihren Images auf, `docker/frontend-smoke.sh`
  ist entfernt. 16 Prüfungen unter `tests/e2e/`.
- **U5.3:** Playwright 1.64.1 mit drei Browser-Tests unter `frontend/e2e/`, Chromium mit
  `make ui-e2e-install`.
- **Abweichungen vom Plan:**
  - Kein pytest-Marker: Die Tests unter `tests/e2e/` überspringen sich ohne `E2E_BASE_URL`
    selbst.
  - Das Frontend wird lokal nicht eingehängt. Die neue Stufe `prebuilt` im Frontend-Dockerfile
    nimmt den Build aus `frontend/dist` als zusätzlichen Build-Kontext. So stammen nginx,
    Template und Header aus demselben Dockerfile wie das Image der NAS.
  - `E2E_FIXTURE` ist überall der Dateiname unter `tests/fixtures/replay/`.
  - Playwright zeichnet keinen Trace auf. Die Aufzeichnung führt Skripte im abgeschotteten
    Mail-iframe aus, Chrome meldet das als Fehler in der Konsole.
- **Gefunden:** Hinter nginx griffen die globalen Styles des UI nie (seit P3.6). Angulars
  Inlining der kritischen CSS braucht ein Inline-Skript, die CSP (`script-src 'self'`) blockiert
  es. Behoben mit `inlineCritical: false` ([frontend.md](frontend.md)).
- **Gegenprobe:** Mit `VALUE_WEIGHT=0.5` scheitern genau die Vergleiche von Scores und CSV mit
  der Fixture.

### Phase 2b – Scoring-Profile

#### P2b.0 Replay-Regression über gespeicherte Wochen

Vorschlag B aus [regressionstest.md](regressionstest.md), entschieden am 30.10.2026. Es kommt vor
P2b.1, weil das Standardprofil (P2b.2) das heutige Ranking exakt reproduzieren soll. Genau das
prüft dieses Paket, für jede gespeicherte Woche.

- **Werkzeug** `python -m src.regression` (`make regression` im Container):
  - Es bewertet gespeicherte Abrufe mit dem aktuellen Code neu und vergleicht mit dem
    gespeicherten Bewertungslauf: Scores und Rang je Titel (`scoring.score_result`), Faktor-Ränge
    (`scoring.factor_score`) und die CSV des Reports (`reporting.report`), soweit vorhanden.
    Importierte Wochen haben nur Scores.
  - Es nimmt denselben Weg wie ein Lauf, der einen Abruf vom selben Tag wiederverwendet:
    Snapshots → `FundamentalsV1` → `marketdata.snapshot.completed` → Handler von scoring und
    notification auf einem eigenen Bus im Prozess. Speicher, Versand und Healthcheck sind dort
    Attrappen, die das Ergebnis nur festhalten.
  - Es schreibt nichts: Die Verbindung läuft mit `default_transaction_read_only`, egal mit
    welcher Rolle.
  - Auswahl: `--scoring-run N` oder `--fetch-run N` (beide mehrfach), ohne Angabe alle
    Bewertungsläufe außer Rescores. Die Konfiguration kommt wie im Batch aus `Settings`.
  - Ausgabe je Lauf: „gleich“ oder die abweichenden Titel mit altem und neuem Wert. Exit 0: alles
    gleich, 1: Abweichungen, 2: nichts zu vergleichen oder Fehler.
  - `--export DIR` schreibt je Lauf eine Fixture-Datei: Snapshot-Spalten und erwartete
    Ergebnisse.
- **CI:** `tests/test_replay_fixtures.py` spielt jede Datei unter `tests/fixtures/replay/` durch.
  Eine gewollte Änderung (Phase 2b, ADR-0011) schreibt die erwarteten Werte mit `--update-golden`
  neu, die Snapshots bleiben. Die erste Fixture ist eine echte Woche aus einem lokalen Dry-Run
  (90 Titel, öffentliche Marktdaten).
- **Test (rot):**
  - Vergleich ohne DB: Gleiche Ergebnisse ergeben keine Abweichung. Gemeldet werden ein
    geänderter Score, Rang oder Flag und ein fehlender oder zusätzlicher Titel. Unterschiede in
    der letzten Stelle und „leer“ gegen NaN zählen nicht.
  - CSV-Vergleich: inhaltlich gleich mit Toleranz; eine abweichende Zelle wird mit Titel und
    Spalte gemeldet.
  - Replay ohne DB: Ein Fall aus dem Golden-Datensatz läuft durch die Handler und ergibt
    dieselben Scores wie `score()`. JSON hin und zurück ändert nichts.
  - DB-Tests:
    - Ein kompletter Lauf (Yahoo gepatcht wie in `test_pipeline_db`) wird nachgespielt: gleich,
      Exit 0.
    - Mit einem anderen Gewicht gibt es Abweichungen, Exit 1.
    - Ein importierter Lauf ohne Faktor-Ränge und Report wird nur über die Scores verglichen.
    - Das Werkzeug kann nicht schreiben.
    - Nach dem Export ergibt das Replay aus der Datei dasselbe.
- **Implementierung:**
  - Paket `src/regression/` (Fall laden, Replay, Vergleich, Kommandozeile).
  - Der Speicher von scoring bildet seine Zeilen mit `score_rows`/`factor_rows`. Die Funktionen
    werden öffentlich, damit Replay und Speicher dieselben Zeilen bilden.
  - `scoring_config(settings)` in der Composition Root: Batch und Replay nutzen dieselbe
    Konfiguration.
  - Neue Lesezugriffe `get_scoring_runs` und `get_report_for_scoring_run`, dazu
    `create_db_engine(read_only=True)`.
- **NAS:** nach `make pull`, vor `make up`: `make regression`. Abweichungen sind nur dort in
  Ordnung, wo ein Paket eine Methodik-Änderung ankündigt (z. B. M1 für Wochen vor dem
  30.10.2026).
- **Umgesetzt (30.10.2026):**
  - Tests rot in `e4c4785`, Werkzeug in `6c23bed`. Kompaktes Fixture-Format und Ausgabe in
    `ec39c77`, erste echte Woche in `14dc29b`.
  - **Erster echter Einsatz:** Ein Dry-Run vom 30.10.2026 (90 Titel, echte Yahoo-Daten) wurde
    gespeichert und nachgespielt. 88 Titel mit allen Scores und Faktor-Rängen und ihre
    CSV-Zeilen waren exakt gleich.
  - **Befund:** Deutsche Bank und Commerzbank (beide ohne Composite, M1) tauschten Rang 89
    und 90. `score()` ließ Titel mit gleichem oder fehlendem Composite in der Reihenfolge der
    Eingabe stehen. Das ist beim Abruf die Reihenfolge des Universums, beim Wiederverwenden
    eines Abrufs vom selben Tag die alphabetische aus der DB. Derselbe Tag ergab so zwei
    verschiedene CSVs.
  - **Fix:** Bei Gleichstand entscheidet das Symbol (Test rot in `81864fc`, Fix in `99434b1`).
    Die Golden-Files sind unverändert, im Golden-Datensatz gibt es keinen Gleichstand. Die
    erwarteten Werte der Fixture sind darauf mit `--update-golden` erneuert. Der Diff besteht
    aus vier Zeilen: Rang 89/90 in den Scores und in der CSV.
  - **Für die NAS:** Wochen, die vor dem Fix gespeichert wurden, können bei Titeln ohne Composite
    genau diesen Tausch zeigen. Das ist gewollt.
  - **Größe:** Eine Woche als Fixture hat rund 170 KB. Die meisten Daten sind die
    Faktor-Ränge (790 Zeilen). Weitere Wochen kommen nach dem Deployment von der NAS
    (`make regression-export`). Am besten eignen sich Live-Wochen, denn nur sie haben
    Faktor-Ränge und CSV. Importierte Altwochen vergleicht `make regression` auf der NAS mit dem
    alten Code.

#### P2b.1 Profil-Tabellen

- **Test:** DB-Tests:
  - eine Version anlegen und aktivieren, die jüngste Aktivierung gewinnt
  - `UPDATE`/`DELETE` verboten (der Löschschutz-Test greift automatisch)
  - das Profil „Standard“ wird aus ENV angelegt, auch bei wiederholtem Start nur einmal
- **Implementierung:** eine neue Migration (die nächste freie Nummer ist `0006`, `0002` bis
  `0004` belegt Track F1, `0005` P1.10) mit `protect_table()` sowie ein Repository
  ([scoring-profile.md](scoring-profile.md)).
- **Entwurf (31.10.2026):**
  - **Tabellen** im Schema `scoring`. Die Modelle liegen in
    `va_scoring.adapters.postgres.models`, Migration `0006`:
    - `profile`: id, name (eindeutig), created_at.
    - `profile_version`: Schlüssel (profile_id, version). Die Version zählt je Profil ab 1.
      Dazu params (JSONB), parent_version, comment und created_at. parent_version verweist auf
      eine ältere Version desselben Profils.
    - `profile_activation`: id, profile_id, version (Fremdschlüssel auf die Version),
      activated_at. Aktiv ist die jüngste Zeile über alle Profile (activated_at, dann id).
    - Alle drei sind nur zum Anfügen da: `protect_table()` mit Schutz gegen `UPDATE`, Rechte wie
      die übrigen Tabellen von `scoring`.
  - **params:**
    - Die Werte aus [scoring-profile.md](scoring-profile.md), die Faktoren als sortierte Liste
      ihrer Schlüssel. `quality_weight` steht nicht drin, es ist `1 − value_weight`.
    - Dazu `min_factor_count`: heute fest 2, im UI nicht änderbar. So beschreibt ein Profil das
      Scoring vollständig, und ein altes Ranking bleibt nachrechenbar.
    - Gebildet von `profile_params(ScoringConfig)` in `va_scoring.domain.profile`. Das
      Pydantic-Modell mit Validierung folgt in P2b.2.
  - **Repository** (`ScoringRepository`): `write_profile`, `write_profile_version` (nächste
    Nummer), `write_profile_activation`, `get_profile_id`, `get_profile_version`,
    `get_active_profile_version` und `ensure_profile`.
  - **Profil „Standard“:**
    - Der Batch legt es beim Start an (`ScoringStore.ensure_default_profile`), mit den Werten
      aus ENV über `scoring_config(settings)`.
    - Gibt es „Standard“ schon, passiert nichts, auch wenn sich ENV geändert hat.
    - Aktiviert wird v1 nur, wenn noch keine Version aktiv ist. Ein später im UI angelegtes und
      aktiviertes Profil bleibt so aktiv.
    - Gleichzeitige Starts schützt `ON CONFLICT DO NOTHING` auf den Namen.
    - Ein Fehler dabei kippt den Lauf nicht, er landet als Warnung im Log. Bis P2b.3 rechnet das
      Scoring weiter mit den Werten aus ENV.
  - **Noch nicht in P2b.1:** die Validierung (P2b.2), das Profil im Lauf und in der Mail (P2b.3)
    und die API (P3.3).
- **Umgesetzt (31.10.2026):** wie im Entwurf. Die Migration `0006` stammt aus
  `alembic revision --autogenerate`, ergänzt um `protect_table()` und die Rechte. `alembic check`
  findet danach keinen Unterschied zwischen Modellen und Migrationen.
  - **Ergänzt:** Die Version der Vorlage (`parent_version`) ist ein Fremdschlüssel auf eine
    ältere Version desselben Profils. Ein `CHECK` sorgt dafür, dass sie kleiner ist.
  - **NAS:** Beim ersten Lauf nach dem Deployment entsteht „Standard“ v1 aus der `.env` der
    NAS. Am Ranking ändert sich nichts.

#### P2b.2 ScoringProfileParams

- **Test:**
  - Validierung: Grenzen, mindestens 2 Faktoren je Gruppe
  - Die Standardwerte entsprechen dem heutigen `ScoringConfig`, die Golden-Files bleiben also
    gleich.
  - Ein abgeschalteter Faktor verändert das Ranking wie erwartet.
- **Implementierung:** Pydantic-Modell und seine Abbildung auf `score()`.
- **Entwurf (31.10.2026):**
  - **Modell:** `ScoringProfileParams` in `va_scoring.domain.profile`, unveränderlich, ohne
    unbekannte Felder (ein Tippfehler in gespeicherten params fällt auf). Die Felder stehen in
    [scoring-profile.md](scoring-profile.md), dazu `min_factor_count` (Standard 2, mindestens 1)
    wie in P2b.1.
  - **Faktoren:** als Literal-Schlüssel `ValueFactorKey` und `QualityFactorKey`. Ein Test hält
    sie gleich mit `DEFAULT_VALUE_FACTORS` und `DEFAULT_QUALITY_FACTORS`, dem Katalog im Code.
  - **Regeln:**
    - Die Grenzen stehen am Feld (`ge`, `le`), damit sie später in OpenAPI landen.
    - Je Gruppe sind mindestens zwei Faktoren aktiv und mindestens so viele wie
      `min_factor_count`, sonst entstünde nie ein Score.
  - **JSON:** Die Faktoren erscheinen als sortierte Liste, also in derselben Form wie in P2b.1
    und mit stabilem Hash. `profile_params(cfg)` geht jetzt über das Modell. Die in P2b.1
    gespeicherte Version „Standard“ v1 bleibt gültig.
  - **Abbildung auf `score()`:** `to_config()` liefert eine `ScoringConfig` mit
    `quality_weight = 1 − value_weight` und den Faktoren in der Reihenfolge des Katalogs. Für
    die Standardwerte ist sie gleich `ScoringConfig()`, Golden-Files und Replay-Fixtures
    bleiben also unverändert.
  - **Abhängigkeit:** `pydantic` direkt in `va-scoring`, bisher kam es nur über `va-contracts`.
  - **Noch nicht in P2b.2:** Das Scoring rechnet erst ab P2b.3 mit dem Profil. OpenAPI und der
    Editor kommen in P3.3.
- **Umgesetzt (31.10.2026):** wie im Entwurf.
  - Die Felder haben ihren Standardwert als `Field(default=...)`. Pyright erkennt ihn nur so.
  - `from_config()` geht über `model_validate`: Ein Faktor außerhalb des Katalogs fällt auch
    dort auf.
  - Neuer Test in `tests/test_replay_fixtures.py`: Jede gespeicherte Woche ergibt mit dem
    Profil „Standard“ (Werte des Deployments) dasselbe Ergebnis. P2b.3 kann das Scoring damit
    umstellen, ohne dass sich eine Woche ändert.

#### P2b.3 Profil-Version im Lauf und in der Mail

- **Test:**
  - DB-Test: `scoring_run` speichert die Profil-Version.
  - Die Golden-Mail zeigt im Footer „Profil Standard v1“. Diese Änderung am Golden-File ist
    beabsichtigt.
- **Implementierung:** Verweis im Lauf, Footer im Template.
- **Entwurf (31.10.2026):**
  - **Das Scoring rechnet mit dem aktiven Profil.** Die ENV-Werte (`VALUE_WEIGHT`,
    `QUALITY_WEIGHT`, `MIN_MARKET_CAP`) wirken nur noch beim allerersten Lauf, als Startwerte für
    „Standard“ v1 (ADR-0009).
  - **Ports von scoring:**
    - `ScoringStore` speichert nur noch Läufe, `record_scoring` bekommt die Profil-Version mit.
    - Neu ist `ProfileStore` mit `ensure_default_profile`.
    - Neu ist `ProfileSource` mit `active() -> ActiveProfile`, also `ScoringConfig` und
      Profil-Version.
  - **Quellen:**
    - `StoredProfile` legt bei Bedarf „Standard“ an, liest die aktive Version und prüft sie
      mit `ScoringProfileParams`.
    - `FixedProfile` rechnet mit einer festen Konfiguration ohne Profil. Das nutzt das Replay.
  - **Umbau gegenüber P2b.1:**
    - Der Handler von scoring holt das Profil selbst, wenn er es braucht. Der Aufruf beim
      Start des Batches entfällt.
    - Ein Fehler dabei lässt den Lauf jetzt scheitern (Stufe scoring, Alarm), denn ohne Profil
      gibt es keine Bewertung.
    - Ungültige gespeicherte params scheitern laut, statt still mit anderen Werten zu rechnen.
  - **Migration `0007`:**
    - `scoring.scoring_run` bekommt `profile_id` und `profile_version`, beide leer bei Läufen
      vor P2b.3, beim Import und beim Replay.
    - Ein Fremdschlüssel verweist auf `profile_version` desselben Schemas.
    - Ein `CHECK` erlaubt nur beides oder keines.
  - **Event:** `ScoringRunCompletedV1.profile` gibt es schon (optional, P1). Der Handler füllt es
    jetzt. Der Vertrag ändert sich nicht, die Schema-Golden-Files bleiben.
  - **Mail:** Der Footer nennt „Profil Standard v1“. Ohne Profil steht dort nichts. Die
    HTML-Golden-Files ändern sich gewollt, CSV und Metadaten nicht.
  - **E2E:** Mit Replay-Daten prüft `tests/e2e`, dass die Mail „Profil Standard v1“ nennt.
  - **Noch nicht in P2b.3:**
    - Das Replay rechnet weiter mit den Settings statt mit dem gespeicherten Profil des Laufs.
      Solange es nur „Standard“ v1 aus denselben ENV-Werten gibt, ist das gleich.
    - Das gespeicherte Profil im Replay folgt mit dem Profil-Editor (P3.3).
    - Bis P3.3 lassen sich Gewichte nur noch über ein neues Profil in der Datenbank ändern,
      nicht mehr über die `.env`.
- **Umgesetzt (31.10.2026):** wie im Entwurf.
  - Die Migration `0007` stammt aus `alembic revision --autogenerate`. Den `CHECK` ergänzt sie
    von Hand, weil Alembic CHECK-Constraints nicht erkennt. `alembic check` findet danach keinen
    Unterschied.
  - `Adapters.scoring` hat den Typ `ScoringAdapter`, also `ScoringStore` und `ProfileStore`.
  - Golden-Files: In allen sechs Mails kommt im Footer „Profil Standard v1 &middot;“ dazu.
    Das ist gewollt, CSV und Metadaten bleiben gleich. `tests/test_pipeline_bus.py` vergleicht
    die Mail durch den ganzen Bus und rechnet mit „Standard“ v1 wie der Golden-Master.
  - **NAS:** Der erste Lauf nach dem Deployment legt „Standard“ v1 aus der `.env` der NAS an.
    Die Replay-Wochen zeigen, dass das Ranking dabei gleich bleibt (P2b.2). Danach wirkt eine
    Änderung von `VALUE_WEIGHT`, `QUALITY_WEIGHT` oder `MIN_MARKET_CAP` nicht mehr.

### Phase 3 – web-api und Angular

#### P3.1 Gerüst des web-api

- **Test:** Health-Endpoint (TestClient) und OpenAPI-Snapshot.
- **Implementierung:** `services/web-api` mit FastAPI-App, Lifespan und Settings.
- **Umgesetzt (31.10.2026, U4):**
  - Tests rot in `597e9fa`, Umsetzung in `82901a0`.
  - **Pakete:** `va-web-api` mit FastAPI 0.162 (bringt `opentelemetry-api` mit) und uvicorn
    ohne `[standard]`, beides reines Python. Die J4125-Prüfung lädt das web-api mit.
  - **App:** `create_app()` als Fabrik (`uvicorn --factory`). Swagger liegt unter `/api/docs`,
    die OpenAPI unter `/api/v1/openapi.json`. Beides reicht nginx später mit `/api/*` weiter.
  - **Lesezugang:** Der Lifespan öffnet `WEB_API_DATABASE_URL` (Rolle `va_read`)
    schreibgeschützt. Health braucht keine Datenbank.
  - **Snapshot:** `tests/golden/openapi/v1.json`.
  - **Lokal:** Der Container `web-api` im lokalen Stack bekommt nur die Leserolle, startet ohne
    Migrationslauf und lauscht auf `127.0.0.1:8000`. Für die `.venv` gibt es `make api`.
  - **httpx statt httpx2:** Starlette 1.10 empfiehlt für den TestClient `httpx2`. Es ist erst
    wenige Wochen alt, deshalb bleibt es vorerst bei `httpx` 0.28. Die Warnung ist in der
    pytest-Konfiguration ausgeblendet.

#### P3.2 Lese-Endpunkte

- **Test:** API-Tests gegen die Test-Datenbank mit Beispieldaten (Runs, Ranking, Titel,
  gerenderte Mail), Zugriff über die Rolle `va_read`.
- **Implementierung:** Router `runs`, `ranking`, `instruments`, `reports`
  ([web-api-realtime.md](web-api-realtime.md)).
- **Entwurf (31.10.2026, U4):**

  | Endpunkt | Inhalt | Quelle |
  |---|---|---|
  | `GET /runs?limit&offset` | Läufe, neueste zuerst: Art, Status, Zeiten, Dry-Run, Zähler, Exit-Code | `batch.run` |
  | `GET /runs/{id}` | dazu Fehler und die IDs von Abruf, Bewertung und Report | `batch.run` |
  | `GET /ranking/latest` | jüngster Bewertungslauf außer Rescores | `scoring.*`, Snapshot des Abrufs |
  | `GET /ranking/{scoring_run_id}` | alle Titel mit Rang, Scores, Flag, Größenfilter und den Faktor-Kennzahlen, dazu Gewichte und Abruftag | wie oben |
  | `GET /instruments/{symbol}` | Stammdaten, neuester gültiger Snapshot, Score-Verlauf über alle Bewertungsläufe | `market_data.*`, `scoring.*` |
  | `GET /reports/{id}` | Betreff, Zeitpunkt, HTML der Mail | `reporting.report` |
  | `GET /reports/{id}/csv` | die CSV als Download (`text/csv`) | `reporting.report` |

  - **Eigene Abfragen:** Das web-api liest mit eigenem SQL (`va_web_api.read`), ohne die
    Repositories der Fach-Services. Ab Phase 4 lösen Projektionen das ab, die REST-Antworten
    bleiben gleich.
  - **Fehlende Daten:** Unbekannte IDs und Symbole ergeben 404. Ist die Datenbank nicht
    erreichbar, kommt 503 statt 500.
  - **Snapshot:** Der OpenAPI-Snapshot ändert sich bewusst.
- **Umgesetzt (31.10.2026):**
  - Tests rot in `9806327`.
  - **Code:** Antwortmodelle in `va_web_api.models`. Sie verbieten unbekannte Felder, damit
    Tippfehler in einer Abfrage auffallen. Die Abfragen stehen in `va_web_api.read`, die Router
    unter `va_web_api.api` (`runs`, `ranking`, `instruments`, `reports`).
  - **503:** Fällt die Datenbank aus, antworten die Endpunkte ohne Details mit 503.
  - **Probe mit echten Daten** (Lauf vom 30.10.2026 im lokalen Stack, 90 Titel):
    - Das Ranking beginnt mit Allianz, Porsche SE und freenet.
    - Commerzbank und Deutsche Bank stehen ohne Composite auf 89 und 90.
    - Titel, Report und CSV-Download liefern die erwarteten Daten.
  - **Befund aus U1, hier behoben:** `.env.local.example` nutzte `localhost`. Unter Windows
    hing damit jede Verbindung aus der `.venv`, erst über IPv6, dann bis zum Abbruch. Die
    Vorlage nutzt jetzt `127.0.0.1`.

#### P3.3 Profil-Endpunkte und Vorschau

- **Test:**
  - `PUT` mit veraltetem `If-Match` ergibt 409.
  - Die Vorschau mit nur einem Faktor ergibt 422.
  - Aktivieren legt eine neue Aktivierung an.
- **Implementierung:** Router `scoring`, dazu der Port `ScoringPreview`, vorerst im selben Prozess.
- **Entwurf (01.11.2026):** Erst die API, der Editor im UI folgt als eigenes Paket (Rest von P3.7)
  auf dem neu erzeugten Client.
  - **Schreibrechte (Entscheidung 01.11.2026):**
    - Eine eigene Rolle `va_profiles`, statt die Rolle `va_app` des Batches mitzunutzen. Sie darf
      die drei Profil-Tabellen lesen und in `profile_version` und `profile_activation` anfügen,
      sonst nichts.
    - Das web-api bekommt dafür eine zweite Adresse (`WEB_API_PROFILES_DATABASE_URL`). Lesen
      bleibt bei `va_read` mit schreibgeschützter Verbindung.
    - Die Rolle entsteht in einer neuen Datenbank über `db/init/01_roles.sh`
      (`VA_PROFILES_PASSWORD`). In einer bestehenden legt `python -m src.db.migrate` sie an,
      wenn das Passwort gesetzt ist, und gleicht es an. Die Rechte vergibt die Migration
      `0008`.
    - Ab Phase 4 schreibt der Service scoring selbst (P4.8), die Rolle geht dann in den Rollen
      je Service auf (P5.3).
  - **Parameter als Contract:** `ScoringProfileParams` zieht als `ProfileParamsV1` nach
    `va_contracts`, mit Feldern, Grenzen, Literal-Schlüsseln und Validator. Das web-api darf
    `va_scoring` nicht importieren, braucht das Modell aber für OpenAPI und die 422.
    `va_scoring` erbt davon und ergänzt `from_config()` und `to_config()`. Das Format im JSON
    bleibt gleich, gespeicherte Versionen bleiben gültig.
  - **Endpunkte** (Router `scoring`, [web-api-realtime.md](web-api-realtime.md)):
    - `GET /scoring/factors`: der Katalog mit Gruppe, Richtung und Methodik-Hinweis.
    - `GET /scoring/profiles` und `GET /scoring/profiles/{id}`: Profile, ihre Versionen und
      welche aktiv ist. Die Detail-Antwort trägt die jüngste Version als `ETag`.
    - `PUT /scoring/profiles/{id}`: neue Version aus `params` und `comment`.
      - `If-Match` ist Pflicht und nennt die Version, auf der die Änderung beruht. Ohne ihn
        antwortet der Server mit 428, mit veralteter Version mit 409.
      - Die neue Version verweist auf diese als `parent_version`.
      - Speichern zwei gleichzeitig, scheitert der zweite am Schlüssel (409).
    - `POST /scoring/profiles/{id}/activate` mit `version`: legt eine Aktivierung an. Der
      nächste Lauf rechnet damit. Einen Rescore löst die Aktivierung erst mit Phase 4 aus.
    - `POST /scoring/preview` mit `params`: Ranking auf dem Abruf des jüngsten Bewertungslaufs,
      verglichen mit dem aktiven Profil auf denselben Daten. Das ergibt Rang und Value-Trap je
      Titel vorher und nachher sowie die neuen und weggefallenen Titel in den Top 20.
      Ungültige params ergeben 422. Gespeichert wird nichts.
  - **Im selben Prozess:** Die Ports `ScoringPreview` und `ProfileCommands` liegen im web-api,
    ihre Umsetzung kommt von außen.
    - `src/web.py` ist die Composition Root des web-api-Prozesses. Sie darf `va_scoring` und
      `va_market_data` importieren und verdrahtet die Ports mit deren Code.
    - Der Startbefehl wird `uvicorn --factory src.web:create_app`.
    - Ohne `WEB_API_PROFILES_DATABASE_URL` antworten die schreibenden Endpunkte mit 503.
  - **Test (rot):**
    - Ohne Datenbank, mit Fake-Ports: 428 ohne und 409 mit veraltetem `If-Match`, 422 für die
      Vorschau mit nur einem Faktor, 503 ohne Schreibzugang, 415 ohne JSON.
    - DB-Tests über `src.web`, mit einem Replay-Lauf als Datenbestand:
      - Versionen ansehen.
      - Speichern ergibt v2 mit `parent_version` 1.
      - Ein gleichzeitiges Speichern ergibt 409.
      - Aktivieren legt eine neue Aktivierung an, und der nächste Lauf rechnet mit v2.
      - Die Vorschau mit anderem Gewicht verschiebt Ränge.
    - Rechte: `va_profiles` kann Versionen und Aktivierungen anlegen, aber keine Bewertungsläufe
      und kein `market_data`. UPDATE und DELETE bleiben verboten. Die Migration legt die Rolle
      in einer bestehenden Datenbank an.
    - Compose: Das web-api bekommt genau die beiden Adressen und keine Zugangsdaten des
      Batches.
  - **Danach im selben Commit:** OpenAPI-Snapshot und der erzeugte TS-Client.
- **Umgesetzt (01.11.2026):** wie im Entwurf.
  - `ProfileParamsV1` in `va_contracts.profile`, `ScoringProfileParams` erbt davon. Methodik-
    Hinweise je Faktor stehen in `FACTOR_INFO` (`va_scoring.domain.profile`).
  - `src.db.migrate` legt fehlende Login-Rollen mit `ensure_login_role` an und setzt das
    Passwort sonst neu. Name und Passwort gehen gequotet über psycopg ins SQL. Ein Fehler dabei
    hält den Batch nicht auf, er landet als Warnung im Log.
  - Die Vorschau rechnet auf dem Abruf des jüngsten Bewertungslaufs, ohne Rescores
    (`get_latest_scoring_run`). Ohne aktives Profil gelten die Standardwerte.
  - `tests/e2e` prüft im Stack: Standard ist aktiv, die Vorschau mit dem aktiven Profil
    verschiebt nichts, und Speichern verlangt die neueste Version (201, dann 409).
  - **NAS:** Vor `make up` gehört `VA_PROFILES_PASSWORD` in die `.env`, sonst bricht Compose mit
    einem Hinweis ab. Die Rolle entsteht beim ersten Start des Batches.
  - **Lokal:** Eine `.env` aus einer älteren `.env.local.example` braucht ebenfalls
    `VA_PROFILES_PASSWORD` und für `make api` auch `WEB_API_PROFILES_DATABASE_URL`.
  - **Als Nächstes:** der Profil-Editor im UI (Rest von P3.7) auf dem neuen Client.

#### P3.4 Sicherheitsgrundlagen 🔒

- **Test:**
  - Ein `POST` mit `text/plain` wird abgelehnt.
  - Bei fremdem `Origin` kommen keine CORS-Header.
- **Implementierung:** Mutationen nur mit JSON, CORS bleibt aus
  ([ADR-0007](../adr/0007-lan-only-ohne-login.md)).
- **Umgesetzt (31.10.2026, U4):**
  - Tests rot in `f32cb74`.
  - **415:** `JsonOnlyMiddleware` (`va_web_api.security`) lehnt jedes POST, PUT, PATCH und
    DELETE ohne `application/json` ab, auch ohne Body. Ein `fetch` ohne Body käme sonst ohne
    Vorabprüfung des Browsers durch.
  - **Kein CORS:** Es gibt keine CORS-Middleware. Das sichern Tests ab, ebenso dass die OpenAPI
    keine Secrets nennt (Passwort, SMTP, Datenbank-URL, Settings).
  - **Noch offen:** Origin-Prüfung des WebSockets (P4.5) und Hostnamen-Filter in nginx (P3.6).

#### P3.5 Angular-Gerüst und generierter Client

- **Voraussetzung:** Die UI-Bibliothek ist entschieden.
- **Test:** Vitest-Smoke-Test und ein CI-Job mit `npm ci`, Lint, Test und Build.
- **Implementierung:** Angular-22-Workspace und hey-api-Konfiguration (Angular- und Zod-Plugin)
  auf Basis des OpenAPI-Snapshots.
- **Umgesetzt (31.10.2026, U4):**
  - Smoke-Test rot in `e0aba04`.
  - **Versionen:** Angular 22.2 (zoneless, Vitest 5, TypeScript 6.0), Angular Material 22.2,
    angular-eslint 22.6, hey-api 0.99, Zod 4.6.
  - **Client:** `frontend/src/app/api/` aus `tests/golden/openapi/v1.json`, mit Requests,
    `httpResource`-Funktionen, Typen und Zod-Schemas. Er wird committet und ist vom Lint
    ausgenommen.
  - **Namen:** Das web-api nutzt die Funktionsnamen als Operation-IDs (`1b0f799`). Der Client
    heißt deshalb `latestRankingResource` statt `latestRankingApiV1RankingLatestGetResource`.
  - **App-Hülle:** Material-Toolbar mit Navigation zu Ranking und Runs. Bis P3.7 stehen dort
    Platzhalter. HTTP läuft über `fetch`, nur mit relativen Pfaden. Lokal leitet
    `proxy.conf.json` an `127.0.0.1:8000`.
  - **Ohne Google Fonts:** Die Systemschrift ersetzt Roboto aus dem Internet, die Links aus
    `ng add` sind entfernt.
  - **CI:** eigener Job „Frontend Lint + Test + Build“ mit Node 24, `npm ci`, Abgleich des
    Clients mit dem Snapshot, Prettier, ESLint, Vitest und Produktions-Build.
  - **Lokal:** `make ui-install`, `make ui`, `make ui-api`, `make ui-check`.
  - **Build:** 324 kB beim ersten Laden, komprimiert 83 kB.
  - **Hinweis:** `npm audit` meldet 0 Schwachstellen in den Laufzeitpaketen. Die 22 Meldungen
    betreffen nur Entwicklungswerkzeuge (`js-yaml`, `minimatch`) und landen nicht im Build.
  - **Befund aus U1, hier behoben:** `.dockerignore` schloss `.local/` nicht aus. Jeder
    Image-Build im lokalen Stack schickte die lokale Datenbank (`.local/pgdata`) als
    Build-Kontext an Docker. Jetzt sind `.local/` und `frontend/` ausgeschlossen. Das Frontend
    bekommt in P3.6 ein eigenes Image.

#### P3.6 frontend-Container 🔒

- **Test:** Container-Smoke in der CI:
  - `nginx -t` läuft durch.
  - `/` und `/runs/1` liefern `index.html`.
  - `/api/v1/health` antwortet über nginx mit 200.
  - Bei unbekanntem Host wird die Verbindung geschlossen (`return 444`).
- **Implementierung:** Dockerfile, `nginx/default.conf` und der Compose-Eintrag
  ([frontend.md](frontend.md)).
- **NAS (du):** Container deployen, Firewall-Regel für Port 8080 auf das eigene Subnetz.
- **Umgesetzt (31.10.2026, U4, nach P3.7):**
  - Tests rot in `7846cbd`:
    - Compose: Die NAS hat `web-api` ohne Port und nur mit der Leserolle, dazu `frontend` aus
      GHCR auf `UI_LAN_BIND:8080`. Lokal liegt das frontend auf `127.0.0.1`.
    - Regeln der nginx-Konfiguration, statisch geprüft.
    - Container-Smoke für die CI (`docker/frontend-smoke.sh`).
  - **Image:** `frontend/Dockerfile` baut mit `node:24.22.2-alpine`, `nginxinc/nginx-unprivileged:1.30.6-alpine`
    liefert aus (ohne root, Port 8080).
  - **nginx-Vorlage:** `return 444` für unbekannte Hostnamen, `UI_SERVER_NAMES` per `envsubst`,
    `/api/` mit `^~` und Auflösung zur Laufzeit, Sicherheits-Header ohne `add_header` in den
    Abschnitten, `index.html` ohne Cache, SPA-Fallback.
  - **CI:**
    - Baut das Image und prüft es zusammen mit dem web-api aus dem App-Image: `nginx -t`,
      `/` und `/runs/1` liefern `index.html`, `/api/v1/health` geht über nginx, Header stimmen,
      ein fremder Host bekommt keine Antwort.
    - Schiebt es mit denselben Tags wie das App-Image nach GHCR (`va-frontend`).
  - **Lokal:** `make local-ui` baut und startet nginx unter `127.0.0.1:8080`, nur auf Wunsch (Profil
    `ui`), weil der Node-Build viel Platz braucht. `nginx -t` mit der echten Vorlage lief lokal
    durch.
  - **Hinweis:** Swagger (`/api/docs`) lädt sein Skript von einem CDN und geht hinter nginx wegen
    der CSP nicht. Lokal bleibt es am web-api erreichbar.

#### P3.7 Ansichten

- **Test:** Komponententests je Ansicht, geschrieben vor der Ansicht selbst: Darstellung,
  Filter, Validierungsmeldungen, Aufruf der Vorschau, Umgang mit 409.
- **Implementierung:** Ranking, Runs, Titel-Detail und der Profil-Editor (Signal Forms mit
  `validateStandardSchema`).
- **Entwurf Profil-Editor (01.11.2026):** auf den Endpunkten aus P3.3 und dem erzeugten Client.
  - **Routen:**
    - `/profiles` zeigt die Profile mit neuester Version und markiert das aktive.
    - `/profiles/:profileId` öffnet den Editor.
    - In der Navigation steht „Profile“.
  - **Formular:**
    - Signal Forms (`form`, `[formField]`), geprüft mit `validateStandardSchema` und dem
      erzeugten `zProfileParamsV1Input`. Die Meldungen stehen am Feld.
    - Felder: Value-Gewicht (Quality als Rest daneben), Mindest-Marktkapitalisierung,
      Mindestanteile, Value-Trap-Schwellen, Ausschluss negativer Multiples.
    - Die Faktoren erscheinen als Checkboxen je Gruppe, mit Richtung und Methodik-Hinweis aus
      `/scoring/factors`.
    - Grundlage ist die neueste Version. Beim Laden und nach dem Speichern füllt sie das
      Formular.
  - **Live-Vorschau:**
    - 300 ms nach der letzten Änderung geht die Anfrage an `/scoring/preview`, nur bei gültigem
      Formular. Die Wartezeit ist ein Token, Tests setzen sie auf 0.
    - Angezeigt werden neu und raus in den Top 20, geänderte Value-Trap-Markierungen und die
      Top 20 mit Rang vorher und nachher.
    - Regeln über mehrere Felder, etwa „mindestens 2 Faktoren“, meldet die Vorschau als 422.
      Die Meldung erscheint im Editor, Speichern ist dann gesperrt. Die Regel steht so nur im
      Contract.
  - **Speichern:**
    - Ein `PUT` mit `If-Match` der Grundlage und optionalem Kommentar.
    - 201: Das Profil lädt neu, Hinweis „Version n gespeichert, noch nicht aktiv“.
    - 409: Hinweis, dass inzwischen eine neuere Version gespeichert wurde, mit „Neu laden“.
  - **Versionen:**
    - Die Liste zeigt die neueste zuerst, mit Datum, Kommentar und Grundlage. Die aktive ist
      markiert.
    - „Aktivieren“ gibt es je Version, auch für ältere (Zurückrollen). Hinweis: Das wirkt ab
      dem nächsten Lauf.
  - **Test (rot):** Komponententests mit `HttpTestingController`:
    - Liste.
    - Der Editor lädt die neueste Version ins Formular.
    - Ein ungültiger Wert zeigt eine Meldung und schickt keine Vorschau.
    - Die Vorschau nach einer Änderung.
    - Eine 422 erscheint als Meldung.
    - Speichern mit `If-Match` und Kommentar.
    - Eine 409 bietet „Neu laden“ an.
    - Aktivieren.
    - Im Browser-Test (`frontend/e2e`) ändert ein Lauf das Gewicht, sieht die Vorschau,
      speichert und findet v2 in der Liste.
- **Profil-Editor umgesetzt (01.11.2026):** wie im Entwurf.
  - Signal Forms verbieten `name`, `min` und `max` an Feldern, die `[formField]` steuert. Die
    Grenzen kommen aus dem Schema, Tests finden die Felder über `data-field`.
  - Die erzeugten Ausgabe-Typen haben wegen der Standardwerte optionale Felder. Das Formular
    normalisiert die Parameter deshalb über `zProfileParamsV1Input`.
  - Zod meldet auf Deutsch (`z.config(z.locales.de())` in `locale.ts`).
  - Der Browser-Test speichert nur im Wegwerf-Stack (`E2E_FIXTURE` gesetzt), nie in
    `make local-check`.
- **Umgesetzt für U4 (31.10.2026), ohne den Profil-Editor:**
  - Komponententests rot in `5a80ca3`, 24 Tests für drei Ansichten. Sie laufen gegen
    `HttpTestingController`, mit Beispieldaten im Format des generierten Clients.
  - **Ranking** (`/ranking`, `/ranking/:scoringRunId`):
    - Kopf mit Lauf, Abruftag, Quelle und Gewichten.
    - Tabelle mit Rang, Titel (Link zum Detail), Index, Sektor, den drei Scores,
      Value-Trap-Markierung, Marktkapitalisierung, EV/EBIT, KBV und ROIC.
    - Filter für den Index, Suche nach Name oder Symbol, Titel unter der Größenschwelle auf
      Wunsch am Ende.
    - Sortierung je Spalte, fehlende Werte stehen immer hinten.
  - **Runs** (`/runs`, `/runs/:runId`):
    - Liste mit Status auf Deutsch, Zählern und Dry-Run-Kennzeichen.
    - Detail mit Zeiten, Fehlertext, Link zum Ranking des Laufs und CSV-Download.
    - Die Mail läuft im iframe mit leerem `sandbox`-Attribut: keine Skripte, kein Zugriff auf
      die Seite. Deshalb darf ihr eigenes CSS bleiben (`bypassSecurityTrustHtml` nur dafür).
  - **Titel-Detail** (`/instruments/:symbol`): Stammdaten, 15 Kennzahlen des neuesten Abrufs mit
    Hinweisen vom Abruf, Score-Verlauf mit der neuesten Bewertung zuerst und Links zum
    jeweiligen Ranking.
  - **Gemeinsam:**
    - Deutsche Formate über `LOCALE_ID` `de-DE` (0,78; 12,3 %; 140,0 Mrd; 30.10.2026).
    - Verständliche Meldungen bei 404 („Noch kein Bewertungslauf“) und bei Ausfall des web-api.
    - Die Resources bekommen ihre Parameter aus den Routen (`withComponentInputBinding`).
  - **Probe mit echten Daten** (lokaler Lauf vom 30.10.2026, `ng serve` gegen das web-api):
    - Ranking mit 90 Titeln, BMW als Value-Trap markiert.
    - Lauf 1 mit Mail und CSV, Titel-Seiten mit allen Kennzahlen.
    - Keine Fehler in der Browser-Konsole.
  - **Testhelfer:** Eine offene Anfrage hält die App „instabil“. Der Helfer stößt Anfragen
    deshalb mit `TestBed.tick()` an, statt auf `whenStable()` zu warten. Sonst warteten Test
    und Anfrage aufeinander, etwa bei Lauf → Report.
  - **Größe:** Der erste Seitenaufruf lädt komprimiert 104 kB, die Ranking-Seite mit
    Tabelle, Sortierung und Formularfeldern 30 kB dazu.

#### P3.8 Schutz der Schnittstelle

- **Test:** CI-Schritt `oasdiff breaking` gegen `main`. Mit einer absichtlich inkompatiblen
  Änderung wird er einmal rot gesehen.
- **Implementierung:** Workflow-Schritt, Referenz ist die OpenAPI von `main`.
- **Entwurf (01.11.2026):**
  - **Werkzeug:** oasdiff v1.34.0 als Docker-Image `tufin/oasdiff`, lokal und in der CI
    dasselbe. Node oder Go braucht es dafür nicht.
  - **Vergleich:** `docker/api-breaking.sh` vergleicht den OpenAPI-Snapshot
    `tests/golden/openapi/v1.json` mit dem Snapshot am Abzweigpunkt von `main` (`git
    merge-base`). Auf `main` selbst nimmt es den Stand davor. Dass der Snapshot zur App passt,
    sichert schon `tests/test_openapi.py`.
  - **Regel:** `--fail-on ERR`. Neue Pfade, Felder und Endpunkte sind erlaubt. Inkompatibel sind
    etwa entfernte Pfade, entfernte Pflichtfelder einer Antwort und neue Pflichtfelder einer
    Anfrage.
  - **CI:** Im Job „Lint + Type-Check + Tests“ früh, gleich nach dem Checkout mit voller
    Historie. Ein Bruch fällt so auf, bevor die Tests laufen.
  - **Lokal:** `make api-breaking`.
  - **Gegenprobe (vorab lokal):**
    - Der Snapshot gegen sich selbst ergibt Exit 0.
    - Der Stand vor P3.3 gegen den nach P3.3 ergibt Exit 0, das ist additiv.
    - Eine Kopie ohne `/api/v1/runs/{run_id}` und ohne `exit_code` in `RunSummary` ergibt
      Exit 1 mit zwei Fehlern.
  - **In der CI einmal rot:** Ein Commit auf dem Branch entfernt einen Pfad aus dem Snapshot, ein
    zweiter nimmt das zurück.
- **Umgesetzt (01.11.2026):** wie im Entwurf.
  - Gesehen rot: CI-Lauf 41340270622. Der Schritt „API-Kompatibilität (oasdiff breaking gegen
    main)“ meldete „api path removed without deprecation“. Nach dem Revert war die CI wieder grün.
  - Eine absichtliche Änderung am Snapshot färbt zusätzlich die Prüfung „API-Client passt zum
    OpenAPI-Snapshot“ im Frontend-Job rot. Eine echte inkompatible Änderung käme also nicht nur
    an oasdiff vorbei.
  - `.local/oasdiff/` nimmt die beiden verglichenen Fassungen auf (von git ignoriert).

### Phase 4 – Events und Echtzeit

#### P4.1 NATS-Infrastruktur

- **Test:** Integrationstest gegen einen NATS-Service-Container: Der Stream `VA_EVENTS` hat die
  Subjects `va.>` und das Deduplizierungsfenster. Die Consumer werden idempotent angelegt.
- **Implementierung:** Compose-Dienst und Provisionierung in `va-platform`
  ([events.md](events.md)).
- **Entwurf (01.11.2026):**
  - **Versionen:** NATS Server 2.15.1 (`nats:2.15.1-alpine`, ein Go-Binary ohne AVX) und der
    Client `nats-py` 2.16.0. Diese Abhängigkeit kommt in `va-platform` dazu. FastStream folgt erst
    mit P4.3, wenn NATS der Bus wird.
  - **Provisionierung** in `va_platform.nats`:
    - `provision(js)` legt Stream und Consumer an oder gleicht sie an die Vorgabe an. Ein
      zweiter Aufruf ändert nichts.
    - Stream `VA_EVENTS`: Subjects `va.>`, Speicherung in Dateien, Aufbewahrung 30 Tage,
      Deduplizierung 10 Minuten. Flüchtige Meldungen (`live.va.…`) landen nicht darin.
    - Durable Pull-Consumer aus der Tabelle in events.md, alle mit explizitem Ack und
      `max_deliver` 5:
      - `market-data` (`va.screening.run.requested`): Der Abruf dauert Minuten,
        In-Progress-Acks kommen mit P4.3.
      - `scoring` (`va.marketdata.snapshot.completed`).
      - `notification` (`va.scoring.run.completed`, `va.screening.run.failed`).
      - `web-api` (`va.>`).
    - Aufruf von der Kommandozeile: `python -m va_platform.nats` mit `NATS_URL`, lokal
      `make nats-provision`. Die Services rufen `provision` ab P4.3 beim Start selbst.
  - **Compose:**
    - Dienst `nats` mit JetStream und Daten unter `./natsdata`, ohne Port nach außen,
      Healthcheck über `/healthz`.
    - Lokal: `.local/natsdata` und Port `127.0.0.1:4222`. Im E2E-Stack auf tmpfs.
    - Bis P4.3 nutzt ihn noch niemand.
  - **Test (rot):** Integrationstests gegen einen echten NATS-Server.
    - Ohne `TEST_NATS_URL` überspringen sie sich, wie die DB-Tests. Lokal
      `make test-nats-up` (Port 54222), in der CI ein Container mit `-js`.
    - Geprüft wird:
      - Der Stream hat Subjects, Aufbewahrung, Deduplizierung und Dateispeicher.
      - Ein zweiter Aufruf ändert nichts, eine abweichende Einstellung wird angeglichen.
      - Alle Consumer existieren mit Filter, Ack und `max_deliver`.
      - Dieselbe `Nats-Msg-Id` landet nur einmal im Stream.
      - `live.va.…` landet nicht im Stream.
    - Compose: `nats` mit fester Version, auf der NAS ohne Port, lokal getrennte Daten, im
      E2E-Stack auf tmpfs.
- **Umgesetzt (01.11.2026):** wie im Entwurf.
  - Alle Consumer warten 60 s auf ein Ack (`ack_wait`). Länger braucht nur market-data, und das
    regelt P4.3 über In-Progress-Acks.
  - Ein Stream wird nur in den eigenen Feldern angeglichen (Subjects, Aufbewahrung,
    Deduplizierung). Die übrigen behalten die Werte des Servers.
  - Ein Consumer mit abweichendem Filter, Ack oder `max_deliver` wird über dieselbe Anfrage
    geändert (NATS ab 2.10).
  - nats-py meldet bei der ersten Nachricht `duplicate=None` statt `False`, die Tests prüfen
    deshalb auf falsy.
  - Der Healthcheck (`wget` auf `/healthz?js-enabled-only=true`) ist im Image ausprobiert.
  - **NAS:** Beim nächsten `make up` startet `nats` mit, Daten unter `./natsdata`. Den Ordner
    sollte Hyper Backup mitsichern, er ist aber nicht die Wahrheit, die liegt in Postgres.

#### P4.2 Outbox und Inbox

- **Test:** DB-Tests:
  - Ein Event entsteht nur bei Commit, ein Rollback hinterlässt keinen Outbox-Eintrag.
  - Das Relay veröffentlicht offene Einträge und markiert sie.
  - Eine doppelte Event-ID wird nur einmal verarbeitet.
  - `UPDATE` auf der Outbox ist nur für `published_at` erlaubt.
- **Implementierung:** Outbox, Relay und Inbox in `va-platform`.
- **Entwurf (01.11.2026):**
  - **Tabellen** (Migration `0009`): `outbox` und `inbox` in jedem der vier Schemas, wie in
    [events.md](events.md).
    - Die Modelle legt der Besitzer des Schemas an (`ScoringOutbox`, `ScoringInbox` usw.), die
      Spalten kommen aus Mixins in `va_platform.messaging`. So bleibt jede Tabelle bei ihrem
      Modul, und die Logik gibt es nur einmal.
    - `outbox`: `id` (Event-ID), `subject`, `payload` (die ganze Hülle als JSONB),
      `created_at` und `published_at`. Ein Teilindex deckt die offenen Einträge ab.
    - `inbox`: `message_id`, `consumer`, `processed_at` und `error`, Schlüssel ist
      `(message_id, consumer)`. `error` ist nur bei einem aufgegebenen Event gesetzt
      (Dead Letter, ab P4.3).
  - **Schreibschutz:**
    - Die Inbox ist nur zum Anfügen da, wie die Faktentabellen.
    - Auf der Outbox lässt der Trigger `va_guard_outbox` nur ein UPDATE zu, das `published_at`
      einmal setzt. Er vergleicht die Zeile ohne `published_at`, also bleibt jede andere Spalte
      gleich, auch eine spätere. Ein zweites Setzen ist verboten.
    - `va_app` bekommt nur das Spaltenrecht `UPDATE (published_at)`.
  - **`va_platform.messaging`:**
    - `Outbox(model).add(session, envelope)` schreibt das Event in die Transaktion des
      Aufrufers. Das Subject kommt aus dem Katalog (`va.<type>`). Flüchtige Events (`live.va.…`)
      lehnt sie ab, die laufen nie über die Outbox.
    - `OutboxRelay(engine, outbox, publisher)`:
      - `publish_pending()` veröffentlicht die offenen Einträge in der Reihenfolge ihres
        Entstehens und markiert jeden nach dem Ack des Publishers.
      - Scheitert ein Versand, bricht es ab. Dieser und alle späteren Einträge bleiben offen und
        kommen beim nächsten Mal dran. Doppelt veröffentlichen ist harmlos, JetStream verwirft
        Duplikate über die `Nats-Msg-Id`.
      - `run(stop, interval=…)` wiederholt das, bis `stop` gesetzt ist. Ein Fehler wird geloggt
        und beendet die Schleife nicht.
      - Die Datenbank läuft synchron und deshalb per `asyncio.to_thread`
        ([datenhaltung.md](datenhaltung.md)).
    - `Inbox(model)`:
      - `claim(session, message_id, consumer)` legt den Eintrag in der Transaktion des Handlers
        an und meldet, ob das Event für diesen Consumer neu ist.
      - `process_once(engine, message_id, consumer, work)` verpackt das: Inbox-Eintrag,
        Fachdaten und Folge-Events (über die Outbox) landen in einer Transaktion oder gar nicht.
      - `record_dead_letter(…)` vermerkt ein aufgegebenes Event mit Fehler, danach gilt es für
        den Consumer als erledigt.
  - **Publisher für NATS:** `va_platform.nats.JetStreamPublisher` setzt `Nats-Msg-Id` gleich der
    Event-ID und verlangt den Stream `VA_EVENTS`.
  - **Nicht in P4.2:** Die Kette läuft weiter über den Bus im Prozess. Handler, die über Inbox
    und Outbox laufen, und das Relay in den Services kommen mit P4.3.
  - **Test (rot):**
    - DB-Tests:
      - Ein Event entsteht nur bei Commit: Vor dem Commit sieht das Relay nichts, nach einem
        Rollback gibt es keinen Eintrag.
      - Das Relay veröffentlicht offene Einträge in Reihenfolge und markiert sie. Ein zweiter
        Lauf veröffentlicht nichts.
      - Scheitert ein Versand, bleiben dieser und alle späteren Einträge offen, der nächste Lauf
        holt sie nach. `run` übersteht einen Fehler.
      - Eine doppelte Event-ID wird je Consumer nur einmal verarbeitet.
      - Scheitert die Verarbeitung, bleibt kein Inbox-Eintrag. Inbox-Eintrag, Fachdaten und
        Folge-Event fallen gemeinsam weg.
      - Nach einem Dead Letter wird das Event nicht mehr verarbeitet.
      - Ein UPDATE auf der Outbox ist nur für `published_at` erlaubt und nur einmal, in allen
        vier Schemas. `va_app` darf keine andere Spalte ändern.
      - Flüchtige Events landen nicht in der Outbox.
      - Jedes Schema hat `outbox` und `inbox`, als Modell und in der migrierten Datenbank.
    - Ohne Datenbank: Die Filter der Consumer aus P4.1 sind Subjects dauerhafter Events im
      Katalog.
    - NATS: Der Publisher veröffentlicht mit `Nats-Msg-Id`, dasselbe Event zweimal landet nur
      einmal im Stream.
- **Umgesetzt (01.11.2026):** wie im Entwurf, dazu:
  - **Parallele Zustellung:** Kommt dasselbe Event noch einmal, während die erste Zustellung
    läuft, wartet die zweite auf deren Transaktion. Nach einem Commit überspringt sie das Event,
    nach einem Rollback verarbeitet sie es selbst (Test mit zwei echten Transaktionen).
  - **Backoff im Relay:** `run` verdoppelt die Pause nach einem Fehler bis `max_interval`
    (30 s). Nur der erste Fehler einer Serie kommt mit Traceback ins Log, die Erholung wird
    gemeldet. Sonst schriebe ein NATS-Ausfall jede Sekunde einen Traceback.
  - **Reihenfolge:** Innerhalb einer Transaktion bleibt sie erhalten, über Transaktionen nur
    ungefähr. `created_at` ist der Beginn der Transaktion, nicht ihr Commit.
  - **Migration `0009`:** Die Trigger-Funktion `va_guard_outbox` steht ausgeschrieben in der
    Migration, wie in `0005`. Die Schemas stehen dort fest, nicht aus `ddl.SCHEMAS`.
  - Modelle und migrierte Datenbank stimmen überein: Alembic findet beim Vergleich keine
    Abweichung.
  - Ohne Nutzer bis P4.3. Die neuen Tabellen bleiben auf der NAS leer, bis die Services über
    Inbox und Outbox laufen.

#### P4.3 NATS als Bus

- **Test:** Die Bus-Vertragstests aus P1.8 laufen zusätzlich gegen NATS und sind dort zunächst rot.
- **Implementierung:** NATS-Implementierung der Bus-Schnittstelle, Umschaltung per Konfiguration.
- **Entwurf (03.11.2026):**
  - **Entscheidung (User, 03.11.2026):** ein eigener Adapter mit nats-py statt FastStream.
    - Die Schnittstelle `EventBus` aus P1.8 bleibt, Handler und Contracts ändern sich nicht.
    - nats-py ist seit P4.1 da, es kommt keine Abhängigkeit dazu.
    - [ADR-0002](../adr/0002-nats-jetstream-und-faststream.md) bekommt einen Nachtrag: FastStream
      frühestens, wenn die Services in Phase 5 eigene Prozesse werden.
  - **`va_platform.nats.NatsBus`:**
    - `EventBus` über JetStream, synchron nach außen. Intern läuft eine Event-Loop in einem
      eigenen Thread. Die Handler laufen in einem Thread-Pool und dürfen selbst `publish`
      aufrufen.
    - Beim Start ruft er `provision()` aus P4.1. Der Stream entsteht also nie anders als
      vorgegeben (Dateispeicher, 30 Tage, Deduplizierung).
    - **Consumer:**
      - Ein Consumer, den die Provisionierung kennt, wird so benutzt, wie er ist. Deckt sein
        Filter ein abonniertes Subject nicht ab, ist das ein Fehler beim `subscribe`.
      - Einen unbekannten Namen (in den Tests) legt der Bus selbst an, mit genau den
        abonnierten Subjects. Er bekommt nur neue Nachrichten, alte im Stream nicht.
      - Je Consumer läuft eine Abholschleife. Er verarbeitet nacheinander und verteilt nach
        Event-Typ an die Handler. Ein Typ ohne Handler wird bestätigt und übersprungen.
    - **Senden:**
      - `Nats-Msg-Id` ist die Event-ID, das übernimmt der `JetStreamPublisher` aus P4.2.
      - `publish` kehrt erst nach dem Ack von JetStream zurück. Folge-Events liegen also im
        Stream, bevor das auslösende Event bestätigt wird.
      - Flüchtige Events (`live.va.…`) gehen über Core-NATS. Sie zu abonnieren kommt mit P4.5.
    - **Wiederholungen:**
      - Es gilt die Grenze des Busses, wie im Prozess. Der Batch bleibt bei `max_deliver=1`,
        eine Mail geht also nicht durch eine Wiederholung doppelt raus.
      - Ist die Grenze erreicht: Dead-Letter-Callback, danach `term()`. Darunter `nak()` mit
        kurzer Pause.
      - Die Grenze des Busses darf höchstens die des Consumers sein (5), sonst verwürfe NATS
        das Event still.
    - **In-Progress-Acks:** Solange ein Handler läuft, meldet der Bus alle `ack_wait / 3`
      Sekunden, dass er noch arbeitet. Der Abruf von market-data dauert Minuten, ohne das
      stellte JetStream nach 60 s erneut zu.
    - **Nicht lesbar:** Ist schon die Hülle unlesbar, wird die Nachricht geloggt und mit
      `term()` verworfen. Eine unbekannte Payload behandelt der Bus wie einen gescheiterten
      Handler: erst Wiederholung, dann Dead Letter mit der Hülle.
    - **`settle(timeout)`:** wartet, bis die eigenen Consumer nichts mehr offen haben und kein
      Handler mehr läuft (zweimal hintereinander geprüft).
    - **`close()`:** holt nichts Neues mehr ab, lässt laufende Handler zu Ende laufen und
      bestätigen, dann trennt er die Verbindung.
  - **Umschaltung im Batch:**
    - In `Settings` kommen dazu:
      - `EVENT_BUS` (`in_process` oder `nats`, Standard `in_process`)
      - `NATS_URL`, Pflicht bei `nats`
      - `RUN_TIMEOUT_MINUTES` (Standard 120)
    - Der Bus im Prozess ist fertig, wenn `publish` zurückkehrt. Über NATS wartet `src/main.py`:
      - bis der `RunTracker` ein Ergebnis hat, höchstens `RUN_TIMEOUT_MINUTES`;
      - dann bis `settle`, damit ein spätes `screening.run.failed` noch zählt;
      - dann `close`.
      - Ohne Ergebnis endet der Lauf wie bisher als „Lauf ohne Ergebnis“ mit Alarm.
    - Der `RunTracker` meldet sein Ergebnis über ein `threading.Event` und ist gegen parallele
      Aufrufe geschützt.
    - Er bekommt einen eigenen provisionierten Consumer `batch` mit seinen vier Subjects. Er ist
      der Vorläufer der Run-Projektion im web-api.
    - Mit `EVENT_BUS=nats` warnt der Batch im Log: Die Handler sind erst ab P4.3b idempotent.
      Auf der NAS bleibt der Standard `in_process`.
  - **Nicht in P4.3** (eigenes Paket P4.3b, User-Entscheidung 03.11.2026):
    - Handler über Inbox und Outbox
    - Umgang mit veralteten Events aus einem abgebrochenen Lauf
  - **Test (rot):**
    - Die Vertragstests aus `test_bus.py` laufen unverändert zusätzlich gegen NATS (Fixture
      `nats`, mit `TEST_NATS_URL`, jeder Test mit frischem Stream).
    - Zusätzlich gegen NATS:
      - Eine unlesbare Payload wird nach der Grenze zum Dead Letter.
      - Ein Handler, der länger als `ack_wait` läuft, wird nur einmal aufgerufen
        (In-Progress-Acks).
      - `close` während eines laufenden Handlers: Er läuft zu Ende, die Nachricht ist danach
        bestätigt und kommt nicht wieder.
      - Der Stream des Busses hat Dateispeicher, ein provisionierter Consumer bleibt
        unverändert.
      - Ein provisionierter Consumer, dessen Filter das Subject nicht abdeckt, lehnt das Abo
        ab.
      - Die Grenze des Busses darf nicht über der des Consumers liegen.
      - Flüchtige Events gehen nicht in den Stream.
    - Die Kette aus `tests/test_pipeline_bus.py` (Golden-Datensatz ergibt die Golden-Mail) läuft
      auch über NATS.
    - Der Batch mit `EVENT_BUS=nats`:
      - Er wartet auf das Ergebnis, schließt den Lauf mit Erfolg ab und schickt genau eine Mail.
      - Ein Dead Letter beendet den Lauf als gescheitert mit Alarm.
      - Ein Timeout endet als „Lauf ohne Ergebnis“.
    - Settings: `EVENT_BUS=nats` ohne `NATS_URL` ist ein Konfigurationsfehler.
    - Provisionierung: Der Consumer `batch` existiert mit seinen Subjects.
- **Umgesetzt (03.11.2026):** wie im Entwurf, dazu:
  - **Schließen ohne `drain()`:** `drain()` von nats-py lief mit Pull-Abos in sein Timeout
    von 30 s. Der Bus wartet stattdessen auf seine Abholschleifen, schickt mit `flush()` die
    letzten Acks und trennt dann.
  - `NATS_URL` steht bei den Settings, die nie in `batch.run` landen (Verbindungs-URL).
  - `make test-nats` führt jetzt alle NATS-Integrationstests aus, nicht nur die
    Provisionierung.
  - Lokal setzt `docker-compose.local.yml` für den Batch `NATS_URL`. Mit `EVENT_BUS=nats` in
    der `.env` läuft `make local-run` über NATS.
  - **Bekannte Grenze, gilt nur für `EVENT_BUS=nats`:**
    - Hängt ein Handler über `RUN_TIMEOUT_MINUTES` hinaus, endet der Lauf als „Lauf ohne
      Ergebnis“, der Handler-Thread läuft aber weiter.
    - Python wartet beim Beenden auf ihn.
    - Der Watchdog (P4.7) und P4.3b gehen das an.

#### P4.3b Idempotente Handler

- **Test:**
  - Eine erneute Zustellung desselben Events ändert nichts mehr: kein zweiter Abruf, kein
    zweiter Bewertungslauf, keine zweite Mail.
  - Folge-Events entstehen in derselben Transaktion wie die Fachdaten.
  - Ein veraltetes Event aus einem abgebrochenen Lauf startet keinen neuen Abruf.
- **Implementierung:** Die Stores von market-data, scoring und notification schreiben
  Inbox-Eintrag, Fachdaten und Folge-Event über die Outbox in einer Transaktion (P4.2). Das
  Relay läuft im Batch mit. Erst danach wird NATS auf der NAS eingeschaltet.
- **Entwurf (04.11.2026):**
  - **Entscheidung (User, 04.11.2026): pragmatisch.** Gewählt ist ein gemeinsamer Wrapper je
    Service statt eines Umbaus aller Store-Ports.
    - Inbox-Eintrag und Folge-Events kommen in eine Transaktion. Die Fachdaten schreibt der
      Handler wie bisher kurz davor.
    - **Rest-Risiko:** Ein Absturz genau zwischen Fachdaten und Abschluss lässt den Handler bei
      erneuter Zustellung noch einmal laufen.
    - Dagegen stehen fachliche Sperren: market-data nutzt den Abruf des Tages wieder, und
      notification verschickt keine zweite Mail.
    - Ein zweiter Bewertungslauf schadet nicht, die Tabellen sind nur zum Anfügen.
  - **`va_platform.messaging.ReliableBus`:** Er umhüllt den Bus für die Handler eines Service,
    mit Inbox und Outbox aus dessen Schema.
    - **Zustellung:**
      1. Ist das Event älter als `max_age`, wird es übersprungen. Das ist ein veraltetes Event
         aus einem abgebrochenen Lauf.
      2. Hat dieser Consumer das Event schon verarbeitet, wird es übersprungen.
      3. Sonst läuft der Handler. Was er dabei veröffentlicht, sammelt der Wrapper.
      4. Danach kommen Inbox-Eintrag und gesammelte Events in einer Transaktion in die Outbox.
      5. Dann gibt der Wrapper die offenen Einträge an den Bus weiter.
    - Wirft der Handler, gibt es weder Inbox-Eintrag noch Folge-Events. Der Bus entscheidet
      dann wie bisher über Wiederholung oder Dead Letter.
    - Flüchtige Events und alles, was außerhalb einer Zustellung veröffentlicht wird (Start des
      Laufs, Dead Letter in `src/main.py`), gehen direkt an den Bus.
    - **Weitergeben:** `drain_outbox` ist die synchrone Schwester des `OutboxRelay` aus P4.2,
      ohne eigene Event-Loop. Auch bei einem schon verarbeiteten Event gibt der Wrapper
      Liegengebliebenes weiter, etwa nach einem Fehler beim letzten Versand.
  - **Verdrahtung:**
    - `Adapters.messaging` liefert in `build_adapters` je Service den `ReliableBus` mit der
      Engine. `max_age` ist `RUN_TIMEOUT_MINUTES`.
    - Tests mit Fakes lassen es leer, dann hängen die Handler wie bisher direkt am Bus.
    - Der Wrapper gilt auch im Prozess, damit der Weg auf der NAS und im E2E-Test derselbe ist.
  - **Sperre in notification:** Hat ein Bewertungslauf schon eine erfolgreich verschickte
    Report-Mail, geht keine zweite raus.
    - Es entsteht kein zweiter Report und kein Ping. Der Handler meldet `report.sent` mit dem
      vorhandenen Report.
    - Dafür gibt es den Port `ReportStore.delivered_report(scoring_run_id)`.
  - **NATS:** Die Warnung „erst ab P4.3b idempotent“ entfällt. Der Standard bleibt der Bus im
    Prozess. NATS auf der NAS ist eine eigene Entscheidung beim Deployment.
  - **Test (rot):**
    - DB-Tests für den `ReliableBus` (Bus im Prozess, Schema `scoring`):
      - Folge-Events gehen über die Outbox und sind danach veröffentlicht.
      - Eine doppelte Zustellung ruft den Handler nur einmal auf.
      - Ein werfender Handler hinterlässt weder Inbox- noch Outbox-Eintrag.
      - Ein veraltetes Event wird übersprungen.
      - Flüchtige Events und Events außerhalb einer Zustellung gehen direkt an den Bus.
      - Ein liegengebliebener Outbox-Eintrag geht mit der nächsten Zustellung raus.
    - `drain_outbox`: in Reihenfolge, markiert, bricht bei einem Fehler ab.
    - Batch mit echter Datenbank: Dasselbe `screening.run.requested` zweimal zugestellt ergibt
      einen Abruf, einen Bewertungslauf und eine Mail.
    - Ein `screening.run.requested` älter als `RUN_TIMEOUT_MINUTES` startet keinen Abruf.
    - notification: Bei schon verschickter Mail keine zweite, aber `report.sent`.
    - Repository: `delivered_report` findet nur erfolgreich verschickte Reports.
- **Umgesetzt (04.11.2026):** wie im Entwurf, dazu:
  - `drain_outbox` und `OutboxRelay` teilen sich die Abfragen (offene Einträge, Markieren).
  - **Fehler beim Weitergeben:** Scheitert `drain_outbox` nach dem Abschluss, wirft der
    Wrapper. Der Bus entscheidet dann über Wiederholung. Die erneute Zustellung trifft auf
    den Inbox-Eintrag und gibt das Liegengebliebene weiter.
  - **Folge für die NAS:** Auch im Prozess schreibt jeder Lauf je Stufe einen Inbox- und einen
    Outbox-Eintrag (Migration `0009`, Rolle `va_app`). Der E2E-Test läuft diesen Weg mit
    echter Datenbank.
  - Das Replay-Werkzeug hängt die Handler weiter direkt an den Bus und schreibt nichts.

#### P4.4 Eventmanager und Projektionen

- **Test:**
  - Die Projektion läuft vor dem Broadcast, der Broadcast erst nach dem Commit.
  - Bei einem Fehler gibt es keinen Broadcast, die Exception führt zur Wiederholung.
  - Eine Wiederholung ist idempotent.
- **Implementierung:** Eventmanager, Schema `web` (Migration) und die Projektionen
  ([web-api-realtime.md](web-api-realtime.md)).
- **Entwurf (04.11.2026):**
  - **Woher die Events kommen:**
    - Das web-api liest über den provisionierten Consumer `web-api` (`va.>`) mit dem `NatsBus`
      aus P4.3.
    - Läuft die Kette im Prozess (Standard, auch auf der NAS), kommt beim web-api nichts an,
      und die Projektionen bleiben leer.
    - Die REST-Endpunkte lesen deshalb weiter aus den Tabellen des Batches (`va_read`). Auf die
      Projektionen wechseln sie, wenn NATS der Standard ist. Das ist ein eigener Schritt beim
      Deployment, die REST-API bleibt dabei gleich.
  - **Schema `web`** (Migration `0010`, Besitzer `va_web_api.adapters.postgres`), in
    `APP_SCHEMAS`:
    - `inbox` und `outbox` wie in jedem Service-Schema (P4.2). Die Outbox nutzt erst P4.7.
    - `run_status`: eine Zeile je Run.
      - Spalten: Status (`requested`, `fetched`, `scored`, `reported`, `failed`, `no_data`),
        Trigger, IDs von Abruf, Bewertung und Report, Größe des Universums, Zahl bewerteter
        Titel, Fehler, zuletzt verarbeitetes Event und dessen Zeit.
      - Ein Fehlschlag gewinnt, wie im `RunTracker`.
      - Als Projektion ist `run_status` die bewusst gekennzeichnete veränderliche Tabelle
        ([datenhaltung.md](datenhaltung.md)): `UPDATE` erlaubt, `DELETE` und `TRUNCATE` nicht.
    - `ranking_row`: je Bewertungslauf und Titel Rang, die drei Scores, Value-Trap-Flag, Name,
      Index und Run.
      - Nur zum Anfügen, auch bei einem Rescore.
      - Daraus ergeben sich das aktuelle Ranking und der Score-Verlauf je Titel.
  - **Rolle `va_web`:** Sie darf im Schema `web` lesen und anfügen und `run_status` ändern,
    sonst nichts. `va_read` darf `web` lesen.
    - Angelegt wird sie wie `va_profiles`: von `db/init/01_roles.sh` bei einer neuen
      Datenbank, von `python -m src.db.migrate` mit `VA_WEB_PASSWORD` bei einer bestehenden.
    - Das web-api bekommt sie über `WEB_API_PROJECTIONS_DATABASE_URL`, nie die Zugangsdaten des
      Batches.
  - **`va_web_api.events.EventManager`** (synchron, läuft in den Handler-Threads des
    `NatsBus`):
    - `dispatch(envelope, seq)`:
      1. Inbox-Eintrag und alle Projektionen des Event-Typs laufen in einer Transaktion.
      2. Nach dem Commit gehen die Meldungen an den `Broadcaster`, je Topic aus
         [web-api-realtime.md](web-api-realtime.md): `runs`, `ranking`, `profiles`.
    - Wirft eine Projektion, wird zurückgerollt, nichts gesendet, und die Exception geht an
      den Bus. JetStream stellt dann erneut zu.
    - Eine erneute Zustellung ändert nichts und sendet nichts.
    - Ein Fehler des `Broadcaster` kostet nur die Meldung, nicht das Event.
    - Der `Broadcaster` ist ein Port. Bis P4.5 (WebSocket-Hub) protokolliert er nur.
  - **`seq`:** Der `NatsBus` legt die Stream-Sequenz der gerade verarbeiteten Nachricht in einen
    Kontext (`current_sequence()`). Über NATS reicht das web-api sie mit, im Prozess gibt es
    keine.
  - **Start im web-api:** Mit `WEB_API_NATS_URL` und `WEB_API_PROJECTIONS_DATABASE_URL` öffnet der
    Lifespan einen `NatsBus` (Consumer `web-api`, alle dauerhaften Events) und schließt ihn am
    Ende.
    - Fehlt eins davon, gibt es keine Projektionen, die App läuft trotzdem.
    - Ist NATS beim Start nicht erreichbar, wird das geloggt, und die App startet ohne
      Projektionen.
  - **Compose:**
    - Lokal bekommt das web-api beide Variablen.
    - Auf der NAS bleibt es vorerst ohne. Dort läuft die Kette im Prozess, also gäbe es nichts
      zu projizieren.
  - **Test (rot):**
    - DB-Tests für den `EventManager` (Schema `web`, echte Datenbank, Fake-`Broadcaster`):
      - Beim Broadcast ist die Projektion schon committet (eine zweite Verbindung sieht sie).
      - Wirft eine Projektion, gibt es keinen Broadcast und weder Inbox-Eintrag noch
        Projektion. Die Exception kommt beim Aufrufer an.
      - Dasselbe Event zweimal: nur einmal projiziert und gesendet.
      - Der Run-Status folgt der Kette (`requested` bis `reported`), ein Fehlschlag gewinnt
        gegen ein späteres `report.sent`.
      - `scoring.run.completed` legt die Ranking-Zeilen an, ein Rescore ohne Run ebenso, aber
        ohne Run-Status.
      - Topics: `runs`, `ranking` und `profiles` je nach Event.
    - Schutz und Rollen:
      - `ranking_row` und `inbox` sind nur zum Anfügen.
      - `run_status` lässt sich ändern, aber nicht löschen.
      - `va_web` schreibt nur in `web`, `va_read` liest `web`.
      - Die Migration legt `va_web` an.
    - Schema-Grenzen: `web` hat einen Besitzer, `outbox` und `inbox`.
    - NATS und DB: Ein über NATS veröffentlichtes Event landet in der Projektion, mit der
      Stream-Sequenz.
    - web-api: Ohne NATS-Einstellungen startet die App ohne Consumer.
- **Umgesetzt (04.11.2026):** wie im Entwurf, dazu:
  - **Dead Letter:** Ein Event, das der Eventmanager auch nach `max_deliver` (5) nicht
    verarbeitet, vermerkt er mit Fehler in `web.inbox` (`record_dead_letter` aus P4.2).
  - **Stream-Sequenz:** `current_sequence()` setzt der `NatsBus` im Handler-Thread selbst.
    Ein `run_in_executor` reicht den Kontext nicht weiter.
  - **Rechte:** `va_app` (Batch) bekommt im Schema `web` keine Rechte.
  - **Modelle und Migration** stimmen überein, Alembic findet beim Vergleich keine Abweichung.
  - **Für P4.5:** Die Meldung zu `scoring.run.completed` trägt die ganze Rangliste. Für den
    WebSocket sollte sie schlanker werden (Kopf des Laufs, Rangliste per REST).

#### P4.5 WebSocket-Hub und Protokoll v1 🔒

- **Test:**
  - Ohne Subprotokoll `va.v1` wird die Verbindung abgelehnt, ebenso bei fremdem `Origin`.
  - Abos filtern nach Topic.
  - Eine volle Queue führt zum Schließen mit Code 1013.
  - `resumeFrom` spielt verpasste Events nach bzw. löst `resync` aus.
- **Implementierung:** Hub, Protokoll und Endpunkt `/ws`.
- **Entwurf (04.11.2026):**
  - **Endpunkt `/ws`** im web-api, nginx reicht ihn weiter: `location = /ws` mit Upgrade-Headern,
    `Host $http_host` und `proxy_read_timeout` 3600 s. Uvicorn pingt alle 20 s.
  - **Handshake (🔒), abgelehnt wird vor dem `accept` (HTTP 403):**
    - wenn der Client das Subprotokoll `va.v1` nicht anbietet;
    - wenn `Origin` fehlt oder fremd ist.
    - Erlaubt ist ohne Einstellung nur dieselbe Herkunft: Host und Port von `Origin` gleich dem
      `Host`-Header, den nginx mit Port weiterreicht. Mit `WEB_API_ALLOWED_ORIGINS` (durch Komma
      getrennt, kein JSON) gelten genau diese.
  - **Protokoll v1** (`va_web_api.realtime.protocol`), Pydantic-Modelle mit camelCase:
    - Client: `subscribe` (`topics`, optional `resumeFrom` ≥ 0), `unsubscribe`, `ping`.
    - Server: `hello` (`serverTime`, `lastSeq`), `event`, `resync`, `pong`, `error`.
    - Topics: `runs`, `ranking`, `profiles` und `instrument:<SYMBOL>` (Muster geprüft), höchstens
      20 je Nachricht.
    - Fehlerhafte Eingaben beenden die Verbindung nicht, der Server antwortet mit `error`:
      ungültiges JSON, Binärdaten, unbekanntes `op`, unbekanntes Topic, falsche Typen.
    - Eine Nachricht über 4 KiB schließt die Verbindung mit 1009.
    - Die Event-Daten bildet der Server auf camelCase ab. `scoring.run.completed` kommt ohne die
      Rangliste, stattdessen mit `rankingSize`. Die Rangliste holt das UI per REST.
  - **Hub** (`va_web_api.realtime.hub`, in der Event-Loop von Uvicorn):
    - Je Client eine Warteschlange (256) und ein eigener Schreib-Task. Ist sie voll, wird der
      Client mit 1013 getrennt, die anderen merken nichts.
    - Abos filtern nach Topic. Ein Event geht genau an die Clients, die sein Topic abonniert
      haben.
    - Der `HubBroadcaster` reicht die Meldungen des Eventmanagers (Threads des `NatsBus`) per
      `call_soon_threadsafe` an die Event-Loop. Er ersetzt den `LoggingBroadcaster` aus P4.4.
  - **Nachspielen** (`resumeFrom`):
    - Ein `NatsReplayer` liest den Stream `VA_EVENTS` ab der Sequenz, gefiltert auf die
      Topics, höchstens 500 Events. Ist die Lücke größer, älter als der Stream oder NATS nicht
      da, schickt er je Topic `resync`.
    - Live-Events eines Clients hält der Hub zurück, solange sein Nachspielen läuft. Danach
      verschickt er sie, ohne Sequenzen, die schon nachgespielt sind. So kommt nichts doppelt
      und nichts vertauscht an.
  - **Fortschritt:** Der `NatsBus` kann jetzt flüchtige Events abonnieren (Core-NATS, ohne
    Wiederholung). Das web-api leitet `marketdata.fetch.progressed` direkt an das Topic `runs`
    weiter, ohne `seq` und ohne Projektion.
  - **Abhängigkeit:** `websockets` (16) steht künftig selbst beim web-api. Bisher kam es nur über
    yfinance ins Image, und Uvicorn braucht es für WebSockets.
  - **Ohne NATS** (NAS, E2E): Der Endpunkt funktioniert, `lastSeq` ist leer, `resumeFrom` führt
    zu `resync`.
  - **Test (rot):**
    - web-api mit TestClient:
      - Handshake ohne `va.v1`, mit fremdem oder fehlendem `Origin` wird abgelehnt. Dieselbe
        Herkunft und eine erlaubte Herkunft gehen durch.
      - `hello` nach dem Verbindungsaufbau.
      - Abos filtern nach Topic, `unsubscribe` beendet sie, `ping` ergibt `pong`.
      - Fehlerhafte Eingaben ergeben `error`, und die Verbindung bleibt. Eine zu große Nachricht
        schließt sie mit 1009.
      - `resumeFrom`: Nachgespieltes kommt vor Live-Events, nichts doppelt. Bei zu großer Lücke
        kommt `resync`.
      - `scoring.run.completed` kommt ohne Rangliste, in camelCase.
    - Hub: Eine volle Warteschlange schließt mit 1013, andere Clients bekommen weiter.
      `HubBroadcaster` aus einem anderen Thread erreicht den Client.
    - NATS: Der `NatsReplayer` liefert die Events nach einer Sequenz mit Topic und `seq` und
      meldet eine zu große oder zu alte Lücke. Der `NatsBus` liefert flüchtige Events an ein
      Abo.
    - E2E (über nginx): Handshake mit eigener Herkunft ergibt `hello`, eine fremde Herkunft
      wird abgelehnt.
- **Umgesetzt (04.11.2026):** wie im Entwurf, dazu:
  - **`NatsBus._call`:** Bei einer Zeitüberschreitung bricht der Bus die Koroutine in seiner
    Loop jetzt ab, statt sie weiterlaufen zu lassen.
  - **nginx:** Die statische Prüfung (`tests/test_nginx_conf.py`) hält `location = /ws` fest:
    Upgrade-Header, Host mit Port, Timeout über 60 s.
  - **`uv.lock`:** ändert sich nur um die Kante zu `websockets` 16.0. Das Paket war schon im
    Image, die J4125-Prüfung lief also bereits damit.
  - **Grenze:** Ist `WEB_API_NATS_URL` gesetzt, NATS aber nicht erreichbar, kommt `hello` erst
    nach dem gescheiterten Verbindungsversuch des Replayers (einige Sekunden). Ohne die Variable
    (NAS, E2E) gibt es keinen Replayer.

#### P4.6 Echtzeit im Frontend

- **Test:** `RealtimeService` mit Mock-WebSocket:
  - Wiederverbinden mit Backoff
  - `resumeFrom` beim Wiederverbinden
  - Events landen im Store
- **Implementierung:** Service, NgRx-Events und Reducer.
- **Entwurf (04.11.2026):**
  - **Abhängigkeit:** `@ngrx/signals` 22.0.1 (passt zu Angular 22), daraus SignalStore und das
    Events-Plugin (`@ngrx/signals/events`), wie in [frontend.md](frontend.md) vorgesehen.
  - **`RealtimeService`** (`frontend/src/app/shared/realtime/`):
    - Kapselt `rxjs/webSocket` mit dem Subprotokoll `va.v1`. Die Adresse ist relativ zur Seite
      (`ws://<host>/ws`, unter HTTPS `wss`).
    - Status als Signal: `connecting`, `online`, `offline`.
    - Abonniert beim Öffnen die Topics `runs`, `ranking` und `profiles`. Beim Wiederverbinden
      schickt er dazu `resumeFrom` mit der letzten gesehenen `seq`. Vor dem ersten Event gilt
      die `lastSeq` aus `hello`.
    - Bricht die Verbindung ab, verbindet er neu: 1 s, 2 s, 4 s … bis 30 s, je mit Zufallsanteil
      (50–100 %). Nach einer erfolgreichen Verbindung beginnt die Folge von vorn.
    - Servernachrichten gehen als NgRx-Events weiter (`eventGroup({ source: 'Server' })`):
      `event` und `resync`. `pong` und `error` schluckt er, damit die Konsole leer bleibt
      (Regel der Browser-Tests).
    - Für Tests ist die WebSocket-Klasse austauschbar (`WebSocketCtor` von `rxjs/webSocket`),
      ebenso Wartezeiten und Zufall.
  - **`LiveStore`** (SignalStore, `withReducer`):
    - Je Topic ein Zähler `version`. Er steigt bei jedem dauerhaften Event und bei `resync`
      dieses Topics.
    - Fortschritt je Run aus `marketdata.fetch.progressed` (`done`, `total`, `symbol`). Mit dem
      Abschluss des Runs fällt er weg.
  - **Ansichten:**
    - Die Liste der Runs lädt neu, wenn `version('runs')` steigt, und zeigt den Fortschritt
      laufender Runs.
    - Das Ranking lädt neu bei `version('ranking')`.
    - Die Toolbar zeigt „offline“, solange keine Verbindung besteht.
  - **Protokoll-Typen** (`protocol.ts`): von Hand, gespiegelt aus `va_web_api.realtime.protocol`.
    Damit eine Änderung auffällt, hält ein Python-Golden-Test das JSON-Schema der
    Protokoll-Modelle fest (`tests/golden/realtime/v1.json`). Generiert wird erst, wenn das
    Protokoll wächst.
  - **Entwicklung:** `proxy.conf.json` reicht `/ws` (mit `ws: true`) an das web-api weiter.
  - **Test (rot):**
    - `RealtimeService` mit Fake-WebSocket:
      - Verbindet mit `va.v1` und abonniert die Topics.
      - Status `online`, nach Abbruch `offline`.
      - Wiederverbinden mit wachsender, gedeckelter Wartezeit und Zufallsanteil, nach Erfolg
        wieder ab 1 s.
      - `resumeFrom` mit der letzten `seq`, ohne Events mit der `lastSeq` aus `hello`.
      - Events und `resync` landen im `LiveStore`.
    - `LiveStore`: Versionen je Topic, Fortschritt kommt und geht.
    - Ansichten:
      - Runs laden bei einem Run-Event neu und zeigen den Fortschritt.
      - Das Ranking lädt bei einem Ranking-Event neu.
      - Die Toolbar zeigt „offline“.
    - Python: Golden-Schema des Protokolls.
    - E2E (Playwright): Die Toolbar steht nach dem Laden auf „online“, die Konsole bleibt leer.
- **Umgesetzt (04.11.2026):** wie im Entwurf, dazu:
  - **Status `idle`:** Er gilt, solange der Service nicht gestartet ist. Nur die App startet
    ihn (`provideAppInitializer`). Komponententests ohne App bauen also keine Verbindung auf.
  - **Senden:** Das Abo geht im `openObserver` raus. `rxjs/webSocket` puffert es und sendet es
    nach dem Öffnen.
  - **Budget:** Der Build warnt weiter wegen des initialen Budgets (500 kB). Das Bundle liegt
    bei 753 kB, NgRx trägt einige kB bei. Das war schon vorher über der Grenze und ist keine
    neue Warnung.

#### P4.7 Runs aus dem UI, Watchdog, Scheduler

- **Test:** mit einer steuerbaren Uhr:
  - Der Watchdog meldet einen Timeout.
  - Derselbe Cron-Termin erzeugt nur einen Run.
  - Ein Start aus dem UI legt einen Run an.
- **Implementierung:** Run-Verwaltung im web-api und Anzeige des Fortschritts im UI.
- **Entwurf (04.11.2026):**
  - **Wer einen Run ausführt:** Bisher hängen die Handler nur im kurzlebigen Batch-Prozess am
    Bus. Ein Start aus dem UI braucht einen Prozess, der dauerhaft lauscht.
    - Neu ist der Dienste-Prozess `python -m src.worker`. Er hängt market-data, scoring und
      notification wie der Batch an den `NatsBus` (`wire`, je Service ein `ReliableBus`) und läuft,
      bis er SIGTERM bekommt.
    - Er legt keine Runs an und schließt keine ab, das macht das web-api.
    - Scheitert ein Handler endgültig (Dead Letter), meldet der Worker `screening.run.failed`.
      `trigger` und `options` nimmt er aus dem Event. Dieselbe Funktion nutzt auch der Batch.
    - P5.1 teilt ihn in ein Image je Service auf.
    - Compose: Dienst `worker` aus dem App-Image, eigener Einstieg ohne Migration (wie das
      web-api), nur mit dem Profil `nats`. Auf der NAS läuft er also erst nach dem Umstieg,
      lokal startet `make local-up` ihn mit.
  - **Run-Verwaltung im web-api** (`va_web_api.runs`):
    - `RunManager.start(trigger, options, slot=None)` legt den Run in einer Transaktion an:
      - eine Zeile in `batch.run` (Art `batch`, Status `running`);
      - eine Zeile in `web.run_request` (Trigger, Optionen, Termin);
      - eine Zeile `requested` in `web.run_status`;
      - `screening.run.requested` in die Outbox `web.outbox`.

      Danach leert er die Outbox an NATS. Ist NATS gerade weg, holt das der nächste Takt nach.
    - Die ID muss aus `batch.run` kommen, alle Services verweisen darauf. Das web-api schreibt
      deshalb in `batch.run`, wie es die Zielarchitektur vorsieht (`batch` gehört dem web-api,
      [datenhaltung.md](datenhaltung.md)).
    - **Abschluss:** Eine Projektion schließt `batch.run` ab, wenn `notification.report.sent` oder
      `screening.run.failed` ankommt. Das geschieht in der Transaktion des Eventmanagers und nur
      für Runs des web-api (Zeile in `web.run_request`).
      - Die Regeln sind die des `RunTracker`: `success` oder `partial` nach den Zählern,
        `no_data` mit Exit 3, sonst `failed` mit Exit 1.
      - Abgeschlossen wird beim ersten Ergebnis. Ein späterer Fehlschlag steht nur in
        `web.run_status`, weil `batch.run` nur einmal abgeschlossen werden darf.
      - Runs des Batches (Cron, `make run`) schließt weiter der Batch selbst ab.
    - **Nur ein manueller Run zur Zeit:** Läuft schon ein Run des web-api, antwortet ein Start
      aus dem UI mit 409. Zwei Abrufe zugleich verdoppelten die Last auf Yahoo. Eine Sperre
      (`pg_advisory_xact_lock`) verhindert, dass zwei Klicks gleichzeitig durchkommen. Der
      Scheduler startet trotzdem: Ein hängender manueller Run blockiert den Wochenlauf nicht,
      der Watchdog räumt ihn ab.
  - **Scheduler:**
    - `WEB_API_SCHEDULE` ist ein Cron-Ausdruck, ausgewertet in `WEB_API_SCHEDULE_TIMEZONE`
      (Standard `Europe/Berlin`), unabhängig von der Zeitzone des Containers. Die Bibliothek ist
      `cronsim`: klein, ohne Abhängigkeiten, Sommerzeit wie cron.
    - Leer (Standard) heißt aus. Liefen Cron im Container und Scheduler zugleich, gäbe es zwei
      Wochenläufe. Den Umstieg macht P5.4: Standard wird der Scheduler, der Cron entfällt.
    - Jeder Takt (60 s) nimmt den jüngsten Termin. Liegt er höchstens eine Stunde zurück,
      legt der Takt ihn als Run mit `trigger=scheduled` an. Ein Neustart kurz nach dem Termin
      holt ihn also nach.
    - Idempotent über einen eindeutigen Index auf `web.run_request.slot`. Derselbe Termin ergibt
      nur einen Run, auch bei mehreren Takten, einem Neustart oder zwei Instanzen.
  - **Watchdog:** Er prüft im selben Takt die offenen Runs des web-api, also Runs ohne Ergebnis in
    `web.run_status`. Die Grenzen sind einstellbar:
    - Abruf: `WEB_API_WATCHDOG_FETCH_MINUTES`, Standard 45, ab der Anfrage.
    - Bewertung: `…_SCORING_MINUTES`, Standard 5, ab `fetched`.
    - Mail: `…_REPORT_MINUTES`, Standard 5, ab `scored`.

    Ist eine Grenze überschritten, kommt in einer Transaktion zusammen:
    - `screening.run.failed` (`stage=watchdog`, `reason=timeout`, im `detail` die Stufe) in die
      Outbox;
    - `failed` in `web.run_status`;
    - der Abschluss von `batch.run`.

    Der nächste Takt sieht den Run nicht mehr als offen und meldet ihn kein zweites Mal.
    notification schickt die Fehlermail, bei `scheduled` auch den Ping auf `/fail`. Liefert eine
    Stufe danach doch noch, bleibt der Run gescheitert. Eine Mail kann dann trotzdem rausgehen,
    abbrechen kann das web-api den Abruf nicht.
  - **Takt:** eine Hintergrund-Aufgabe im Lifespan, gestartet nur mit NATS und
    Projektions-Datenbank. Sie ruft Scheduler, Watchdog und Outbox im Thread auf. Die Uhr ist
    ein Parameter, Tests steuern sie.
  - **Datenbank (Migration `0011`):**
    - Neue Tabelle `web.run_request`, nur zum Anfügen, mit eindeutigem `slot`.
    - `va_web` bekommt Rechte im Schema `batch`: `SELECT` und `INSERT` auf `batch.run`,
      `UPDATE` nur auf die Spalten des Abschlusses, dazu die Sequenz. Der Trigger
      `va_guard_finished` lässt weiter nur den einmaligen Abschluss zu.
    - Keine neue Rolle: Aus `va_web` wird in P5.3 die Rolle des web-api.
  - **REST:** `POST /api/v1/runs` mit `force_refresh`, `dry_run`, `notify`:
    - Erfolg: 202 mit der ID des Runs.
    - 409: Es läuft schon ein Run.
    - 503: Ohne NATS oder Projektions-Datenbank.

    Additiv: neuer OpenAPI-Snapshot und neuer TS-Client.
  - **UI:** Auf der Seite Runs ein Formular „Lauf starten“ mit den drei Optionen. Nach dem Start
    erscheint der Run über das Run-Event in der Liste, der Fortschritt kommt aus P4.6. Fehler
    (409, 503) stehen als Meldung über der Tabelle.
  - **Nebenbei:** `entrypoint.sh` gibt `EVENT_BUS`, `NATS_URL` und `RUN_TIMEOUT_MINUTES` an den
    Cron-Lauf weiter. Bisher lief der Cron-Batch immer im Prozess, egal was in der `.env` stand.
  - **Test (rot):**
    - Scheduler, rein:
      - Der jüngste Termin in `Europe/Berlin`, auch über die Sommerzeit.
      - Kein Termin, wenn der letzte über eine Stunde zurückliegt.
      - Ein ungültiger Ausdruck scheitert beim Start der Settings.
    - Datenbank (`tests/db/web_api/test_runs.py`, mit steuerbarer Uhr):
      - Ein Start legt `batch.run`, `run_request`, `run_status` und das Event in der Outbox an.
      - Derselbe Termin zweimal ergibt einen Run.
      - Ein manueller Start bei offenem Run wird abgelehnt.
      - Der Watchdog meldet einen Timeout:
        - Vor der Grenze passiert nichts.
        - Danach stehen `run.failed` in der Outbox, `failed` in `run_status` und der Abschluss
          von `batch.run`.
        - Ein zweiter Takt meldet nichts mehr.
        - Die Grenze gilt je Stufe.
      - Die Projektion schließt Runs des web-api ab: `success`/`partial`, `no_data`, `failed`.
        Runs des Batches bleiben unberührt.
      - Rechte: `va_web` legt Runs an und schließt sie einmal ab. Löschen und ein zweiter
        Abschluss scheitern.
    - API: 202 mit ID, 409, 503, nur JSON, unbekannte Felder 422.
    - NATS und Datenbank (`tests/test_worker_nats.py`): Das web-api startet einen Run, der Worker
      führt ihn aus, der Eventmanager schließt `batch.run` mit `success` ab, die Mail ist da.
    - Worker: Ein Dead Letter wird zu `screening.run.failed` mit Trigger und Optionen des
      Events.
    - Compose und Entrypoint: Dienst `worker` mit Profil `nats` und ohne Migration, die neuen
      Variablen im Cron-Lauf.
    - Frontend: Das Formular schickt die Optionen und zeigt 409 und 503 als Meldung.
- **Umgesetzt (04.11.2026):** wie im Entwurf, dazu:
  - **Ohne Zeile in `run_status` beim Start:** Sie entsteht wie bei jedem Run erst mit dem Event,
    das über NATS zurückkommt. Der Watchdog misst den Abruf ab `run_request.requested_at`.
  - **Stufe geht nie zurück:** `run_status` geht nur vorwärts, `last_event_at` ebenso. Die
    Handler des `NatsBus` laufen parallel. Ein spätes `requested` hätte sonst ein `fetched`
    überschrieben, und der Watchdog hätte die Bewertung ab dem früheren Zeitpunkt gemessen.
  - **`batch.run` aus dem web-api:**
    - Eine schlanke Tabellenbeschreibung (`va_web_api.adapters.postgres.batch_run`), weil das
      web-api `src` nicht importieren darf.
    - `app_version` ist die Version des Batches, `src.web` reicht sie an `create_app` weiter.
    - `settings` und `universe_mode` bleiben leer, das web-api kennt die Settings des Batches nicht.
  - **Dead Letter:** `src.dead_letters.run_failure` nutzen Batch und Worker gemeinsam. Run, Trigger
    und Optionen kommen aus dem Event. Ein Rescore scheitert als Rescore.
  - **Senden:** Ein Start aus dem UI leert die Outbox sofort über den Bus des Event-Consumers. Sonst
    tut das der Takt (60 s).
  - **Cron-Lauf:** `entrypoint.sh` gibt alle Settings des Batches weiter, auch `REPLAY_SOURCE`.
    `tests/test_entrypoint.py` prüft das künftig für jedes neue Feld.
  - **Langsamer Test:** Auf dem Windows-Rechner läuft eine Verbindung zu `127.0.0.1:1` erst nach
    130 s in den Timeout. Der Test mit unerreichbarem NATS gibt der Datenbank-URL deshalb
    `connect_timeout=2` mit, denn der Takt verbindet sich gleich beim Start.
  - **Offen:**
    - Die Log-Zeilen eines Worker-Runs landen nicht in `batch.run_log`, nur im Log des
      Containers. Das kommt mit dem Tracing (P5.5).
    - Den Umstieg vom Cron auf den Scheduler macht P5.4.

#### P4.8 Vorschau und Profil-Befehle über NATS

- **Test:** Die API-Tests aus P3.3 laufen unverändert über den RPC-Adapter.
- **Implementierung:** Request/Reply-Adapter für `ScoringPreview` und die Profil-Befehle.
- **Entwurf (04.11.2026):**
  - **Contracts** (`va_contracts.rpc.v1`, neu und additiv):
    - Je Befehl ein Anfrage- und ein Antwortmodell. `RpcSpec` verbindet Name, Subject
      (`rpc.va.<name>`) und Modelle, wie `EventSpec` bei den Events. Katalog `RPCS`.
    - Befehle: `scoring.factors`, `scoring.preview`, `scoring.profiles.save`,
      `scoring.profiles.activate`.
    - Jede Antwort hat ein optionales Feld `error` mit `code` und `message`, bei einem Konflikt
      auch `newest`. Codes: `no_data`, `unknown_profile`, `unknown_version`, `conflict`,
      `invalid`, `internal`.
    - Die JSON-Schemas liegen als Golden-Files unter `tests/golden/contracts/rpc/v1/`.
  - **Transport** (`NatsBus`, Core-NATS ohne Stream):
    - `call(spec, request)` wartet auf die Antwort. Antwortet niemand oder läuft die Zeit ab,
      gibt es `RpcUnavailable`.
    - `serve(spec, handler, queue=…)` beantwortet Anfragen im Thread-Pool. Mehrere Worker teilen
      sich eine Queue-Gruppe. Eine ungültige Anfrage ergibt den Code `invalid`, eine Exception
      im Handler `internal`.
  - **web-api** (`va_web_api.rpc`):
    - `RemoteScoring` setzt beide Ports (`ScoringPreview`, `ProfileCommands`) über `call` um.
      Die Fehlercodes werden wieder zu den Exceptions der Ports.
    - `scoring_handlers(preview, commands)` ist die Gegenseite: Sie macht aus beliebigen
      Umsetzungen der Ports die Handler für `serve`.
    - Beide Richtungen liegen beim web-api, weil die Befehle die entfernte Form seiner Ports
      sind. Das Format steht neutral in `va_contracts`.
  - **Wer antwortet:** Der Worker (`python -m src.worker`, P4.7) bedient die vier Subjects mit
    dem Code aus P3.3 und der Rolle `va_app`.
    - `InProcessPreview` und `InProcessCommands` ziehen dafür von `src/web.py` nach
      `src/scoring_ops.py`, damit der Worker FastAPI nicht lädt.
    - Die Vorschau liest weiter die Snapshots aus `market_data`. Das geht nur in der Composition
      Root und wird erst mit den Rollen je Service (P5.3) zur lokalen Kopie bei scoring.
  - **Wann über NATS:** mit `WEB_API_NATS_URL`. Ohne sie bleibt alles im Prozess, wie auf der NAS
    und im E2E-Stack.
    - Das web-api öffnet dafür eine eigene NATS-Verbindung im Hintergrund, mit Wiederholung wie
      der Event-Consumer.
    - Ist NATS oder der Worker nicht erreichbar, antworten die vier Endpunkte mit 503
      („Scoring nicht erreichbar“).
    - `WEB_API_PROFILES_DATABASE_URL` braucht es in diesem Fall nicht mehr.
  - **Profil-Events:** Nach Speichern und Aktivieren meldet der Worker `scoring.profile.saved`
    bzw. `scoring.profile.activated`. Der Eventmanager reicht sie an die offenen Tabs weiter
    (Topic `profiles`).
    - Sie gehen direkt an den Bus, ohne Outbox: Sie ändern keine Projektion.
    - Ein verlorenes Event heißt nur, dass ein anderer Tab erst beim nächsten Laden die neue
      Version sieht.
  - **Test (rot):**
    - Contracts:
      - Golden-Schemas je Anfrage und Antwort.
      - Subjects unter `rpc.va.`.
      - Fehler mit `newest` kommen unverändert durch JSON.
    - `NatsBus` mit NATS:
      - `call`/`serve` hin und zurück.
      - Ungültige Anfrage und Exception im Handler ergeben `invalid` bzw. `internal`.
      - Ohne Antwortenden schnell `RpcUnavailable`.
      - Zwei Server in einer Queue-Gruppe antworten nur einmal.
    - Die API-Tests aus P3.3 laufen unverändert ein zweites Mal über NATS:
      - mit den Fakes (`services/web-api/tests/test_scoring_api.py`);
      - mit echter Datenbank über den Worker (`tests/db/web_api/test_scoring_api.py`).

      Dafür bekommen die Fixtures `client` bzw. `api` einen Parameter.
    - web-api: Ist NATS nicht erreichbar, antworten die Endpunkte mit 503.
    - Worker: Nach dem Speichern über NATS kommt `scoring.profile.saved` beim Eventmanager an.
- **Umgesetzt (04.11.2026):** wie im Entwurf, dazu:
  - **Verbindungen im web-api:** Request/Reply und Event-Consumer haben je eine eigene
    NATS-Verbindung. Beide startet dieselbe Hintergrund-Aufgabe mit Wiederholung
    (`_keep_started`, alle 30 s).
  - **`scoring.factors`** ist ein eigener Befehl. Der Katalog hängt am Code von scoring, nicht an
    den Profilen.
  - **Fehler `invalid` und `internal`** sind Bugs und ergeben im web-api eine 500, wie bisher eine
    Exception im selben Prozess.
  - **`src/web.py`** enthält nur noch die Fabrik. Die Umsetzung der Ports liegt in
    `src/scoring_ops.py`, und der Worker importiert sie ohne FastAPI.

#### P4.9 REST aus Projektionen und Request/Reply (nachgetragen 04.11.2026)

- **Ziel:** Mit NATS liest das web-api nur noch, was ihm gehört: das Schema `web` und `batch.run`.
  Alles andere kommt aus Projektionen oder per Request/Reply. Die REST-Antworten bleiben gleich.
  Das ist die Voraussetzung für eine Rolle je Service (P5.3).
- **Test:** Die Lese-Tests aus P3.2 (`tests/db/web_api/test_read_api.py`) laufen unverändert
  zweimal, einmal aus den Tabellen und einmal aus Projektionen mit Request/Reply.
- **Entwurf (04.11.2026):**
  - **Umschalten:** Die Quelle wählt die Konfiguration, wie beim Event-Consumer.
    - Mit `WEB_API_NATS_URL` und `WEB_API_PROJECTIONS_DATABASE_URL` liest das web-api aus den
      Projektionen.
    - Ohne bleibt es bei den Tabellen über `va_read`, so wie heute auf der NAS und im E2E-Stack.
  - **Port `ReadModel`:** Die Router fragen ein Lesemodell statt eigener Verbindungen.
    - `TableReadModel` umhüllt die bisherigen Abfragen (`va_web_api.read`).
    - `ProjectionReadModel` liest aus `web` und `batch.run`.
  - **Projektionen (Migration `0012`, nur zum Anfügen):**
    - `web.snapshot_row` aus `marketdata.snapshot.completed`: je Abruf und Titel die Spalten, die
      Ranking und Titelseite brauchen, mit `fetch_ok` (Marktkapitalisierung vorhanden) und ISIN.
    - `web.ranking_run` aus `scoring.run.completed`: Kopf eines Bewertungslaufs mit Abruf, Herkunft
      (`live` oder `rescore`), Tag, Indexquelle, Gewichten und Zeitpunkt.
    - Am Größenfilter gescheiterte Titel stehen nicht im Event. Sie ergeben sich beim Lesen: Titel
      des Abrufs ohne Zeile in `ranking_row`.
  - **Contract, additiv:** `SnapshotCompletedV1.isins` (Symbol → ISIN). market-data füllt es aus
    dem Universum, die Titelseite zeigt die ISIN weiter.
  - **Request/Reply, neu:** Der Worker beantwortet die Anfragen mit den Abfragen aus
    `va_web_api.read`. Sie berühren nur das Schema des jeweiligen Besitzers.
    - `notification.report` und `notification.report.csv` (die CSV als Base64).
    - `scoring.profiles.list` und `scoring.profiles.get`.
    - Nicht gefunden heißt leere Antwort, nicht Fehler. Daraus wird im web-api 404.
  - **`GET /runs/{id}`:** Die Report-ID eines laufenden Runs kommt aus `web.run_status` statt aus
    `reporting.report`.
  - **Nachfüllen aus den Tabellen:** Der Stream hält Events nur 30 Tage, die Historie liegt in
    den Tabellen.
    - `src.db.backfill` füllt `snapshot_row`, `ranking_run` und `ranking_row` aus `market_data`
      und `scoring`, idempotent (`ON CONFLICT DO NOTHING`).
    - `python -m src.db.migrate` ruft es nach jeder Migration mit der Owner-Rolle auf. So stehen
      auch Läufe im Prozess, etwa vor dem Umstieg, in den Projektionen.
  - **Nicht erreichbar:** Antwortet niemand, kommt 503 mit dem Namen des Service, etwa
    „Notification nicht erreichbar“.
  - **Test (rot):**
    - Contracts:
      - die vier neuen Befehle im Katalog, mit Golden-Schemas;
      - `isins` im Golden-Schema des Snapshot-Events.
    - Lese-API: `api` und `empty_api` bekommen den Parameter `tables`/`projections`. Für
      `projections` gilt:
      - erst der Lauf, dann das Nachfüllen;
      - der Worker beantwortet Reports und Profile;
      - das web-api läuft mit NATS und Projektionen.
    - Nachfüllen: Zweimal hintereinander ändert nichts. `migrate` ruft es auf.
    - Projektionen: Das Snapshot-Event füllt `snapshot_row` mit ISIN und `fetch_ok`, das
      Scoring-Event `ranking_run`.
    - NATS mit Worker: Ranking und Titelseite aus den Projektionen eines Laufs über NATS sind
      gleich denen aus den Tabellen, bis auf den Zeitpunkt des Bewertungslaufs.
    - market-data: Das Snapshot-Event trägt die ISINs des Universums.
- **Umgesetzt (04.11.2026):** wie im Entwurf, dazu:
  - **Gleiche Antworten nachgewiesen:**
    - Die Lese-Tests aus P3.2 laufen in beiden Varianten.
    - Ein Lauf über NATS ergibt aus den Projektionen dasselbe Ranking und dieselben Titelseiten
      wie aus den Tabellen. Einzige Ausnahme ist der Zeitpunkt des Bewertungslaufs: Mit
      Projektionen ist es der des Events, Millisekunden nach `scoring_run.created_at`.
  - **Nachfüllen in Python:** Der Tag eines Abrufs entsteht wie in `va_web_api.read` aus der
    lokalen Zeit des Containers, nicht mit der Zeitzone der Datenbank. Gezählt wird über
    `RETURNING`, weil `rowcount` bei mehreren Zeilen −1 ist.
  - **`run_id` eines Bewertungslaufs** steht nicht in `scoring.scoring_run`. Das Nachfüllen holt
    sie aus `batch.run.scoring_run_id`.
  - **Queue-Gruppe je Service:** `queue_of` nimmt den ersten Teil des Namens (`scoring`,
    `notification`).
  - **503 je Service:** `RemoteUnavailable` mit `ScoringUnavailable` und
    `NotificationUnavailable`.

### Phase 5 – Aufteilen in Services

#### P5.1a Einstiegspunkte je Service (nachgetragen 04.11.2026)

- **Warum vorher:** Für ein schlankes Image je Service (ADR-0004, `uv sync --package`) muss jeder
  Service allein starten können. Heute baut `src` alle Adapter aus den Settings des Batches.
  Vorschau, Profile und Reports beantwortet der Worker mit Code, der mehrere Schemas liest
  (`src/scoring_ops.py`, `va_web_api.read`). Ein Image nur mit `va-scoring` könnte das nicht.
- **Test:** Jeder Service startet für sich (`python -m va_market_data` usw.) und erledigt seinen
  Teil der Kette über NATS. Drei getrennte Service-Prozesse ergeben denselben Lauf wie der Worker.
- **Entwurf (04.11.2026):**
  - **Gemeinsam** (`va_platform.service`):
    - `ServiceSettings` mit `DATABASE_URL`, `NATS_URL` (Pflicht), `RUN_TIMEOUT_MINUTES` und
      `LOGS_DIR`.
    - `run_service(…)` startet den `NatsBus`, ruft die Verdrahtung des Service auf und läuft bis
      SIGTERM. Ein Dead Letter wird zu `screening.run.failed` (`run_failure`, aus
      `src/dead_letters.py` hierher).
    - `LocalCaller` beantwortet Request/Reply im selben Prozess, mit denselben Handlern wie über
      NATS.
  - **Je Service** (`entrypoints/settings.py`, `entrypoints/service.py`, `__main__.py`):
    - eigene Settings mit nur den eigenen Feldern;
    - Adapter bauen und den Handler am `ReliableBus` anmelden;
    - die eigenen Request/Reply-Befehle beantworten.
    - Der Batch (`src.config.Settings`) erbt die Settings aller drei Services. Es gibt jedes Feld
      nur einmal, und `src/composition.py` baut die Adapter mit denselben Funktionen.
  - **Request/Reply beim Besitzer:**
    - scoring (`va_scoring.entrypoints.rpc`): Faktoren, Vorschau, Speichern, Aktivieren,
      Profile lesen. Der Code kommt aus `src/scoring_ops.py` und `va_web_api.read`, die Antworten
      sind die Contracts.
    - notification (`va_notification.entrypoints.rpc`): Report und CSV.
    - `va_web_api.rpc.read_handlers` und `src/scoring_ops.py` entfallen.
    - `scoring_handlers` bleibt als Server für beliebige Umsetzungen der Ports, etwa die Fakes
      der API-Tests.
  - **Vorschau ohne `market_data`:** scoring speichert beim Bewerten die Eingangsdaten
    (`scoring.input_snapshot`, Migration `0013`, je Abruf und Titel die flache Zeile wie für
    `score()`, nur zum Anfügen). Die Vorschau rechnet daraus. `src.db.backfill` füllt sie für
    ältere Läufe aus `market_data` nach.
  - **web-api ohne NATS:** `src.web` verdrahtet `RemoteScoring` mit einem `LocalCaller` auf die
    Handler von scoring. Lesen geht mit `va_read`, Speichern und Aktivieren mit `va_profiles`. Die
    Vorschau rechnet also in beiden Fällen mit demselben Code.
  - **Replay:** Die Fixture liest market-data selbst (`va_market_data.adapters.replay`), ohne
    `src.regression`.
  - **Worker:** `python -m src.worker` startet die drei Services in einem Prozess, mit denselben
    Funktionen wie die einzelnen Einstiege. Er bleibt für einen Container ohne eigene Images.
  - **Test (rot):**
    - Settings je Service: Pflichtfelder, Standardwerte. Der Batch erbt sie.
    - `run_service` startet, meldet Dead Letter und endet mit dem Stopp-Event. `LocalCaller`
      antwortet wie `serve`, auch mit `internal` bei einer Exception.
    - Je Service über NATS mit echter Datenbank:
      - market-data mit Replay: Aus der Anfrage wird das Snapshot-Event.
      - scoring: Aus dem Snapshot-Event wird das Ranking, `input_snapshot` ist gefüllt, die
        Vorschau rechnet daraus.
      - notification: Aus dem Ranking werden Report und Mail. Report und CSV kommen per
        Request/Reply.
    - Drei getrennte Services und das web-api: Ein Start aus dem UI endet mit `success` oder
      `partial`, wie mit dem Worker.
    - Die P3.3-Tests mit Datenbank laufen weiter in beiden Varianten, jetzt mit den Handlern
      von scoring.
    - Nachfüllen: `input_snapshot` für alte Läufe, ein zweiter Aufruf ändert nichts.
- **Umgesetzt (04.11.2026):** wie im Entwurf, dazu:
  - **Code an seinem Platz:**
    - `smtp_config` und `alert_channels` stehen jetzt in `va_notification.entrypoints.service`,
      `scoring_config` in `va_scoring.entrypoints.service`, `load_universe` als `live_universe` in
      `va_market_data.entrypoints.service`.
    - `src.composition` reicht sie weiter, alte Importe bleiben gültig.
    - Die Fallback-CSV des Batches bleibt die im Repo, außer `FALLBACK_CSV` ist gesetzt. Der
      Cron-Lauf bekommt die Variable mit.
  - **`LocalCaller` und `serve`** teilen sich `answer_request`: Eine Exception im Handler wird
    in beiden Fällen zur Antwort mit `internal`.
  - **Tag des Abrufs in der Vorschau:** Er kommt aus den Zeitpunkten der Titel in den
    Eingangsdaten (`fetched_at`). Fehlen sie, gilt der Tag des Bewertungslaufs.
  - **Offen für P5.3:** scoring liest beim Speichern weiter `market_data.instrument`. Dort holt es
    die IDs der Titel für `score_result`, das ist der letzte Lesezugriff über die Schemagrenze.

#### P5.1 Images je Service

- **Test:** Smoke-Test je Image (Import, Startbefehl) und die J4125-Prüfung aus P0.6.
- **Implementierung:** Dockerfiles mit `uv sync --package`, CI baut alle Images
  ([betrieb-synology.md](betrieb-synology.md)).
- **Entwurf (04.11.2026):**
  - **Dockerfile:** neue Stufen neben `runtime`.
    - `service-base`: Python und Zeitzone, ohne Cron.
    - Daraus je Service eine Stufe `market-data`, `scoring`, `notification` und `web-api`.
    - Jede installiert mit `uv sync --package va-<service>` nur ihr Paket samt `va-platform`
      und `va-contracts`.
    - Einstieg ist `python -m va_<service>` bzw. Uvicorn mit `va_web_api.main:create_app`.
    - market-data bekommt dazu `data/` mit der Fallback-CSV.
    - Das App-Image (`runtime`) bleibt für Batch, Migration und das web-api ohne NATS.
  - **CI:** Der Docker-Job baut die vier Images und prüft jedes:
    - Der Service ist importierbar.
    - Kein anderer Service ist im Image.
    - Ohne Konfiguration endet der Start mit Exit 2.

    Auf `main` schiebt die CI sie nach GHCR (`va-market-data`, `va-scoring`, `va-notification`,
    `va-web-api`), mit denselben Tags wie `value-analyzer`.
  - **J4125:** Die Service-Images enthalten nur Teilmengen derselben Pakete aus `uv.lock`.
    Die QEMU-Prüfung des App-Images deckt sie deshalb mit ab. Vier weitere QEMU-Läufe brächten
    keine neue Aussage.
  - **Compose:**
    - Auf der NAS (`docker-compose.yml`) ersetzen die Dienste `market-data`, `scoring` und
      `notification` mit den neuen Images den Worker, weiter mit dem Profil `nats`.
    - Jeder bekommt nur seine Variablen. Die Zugangsdaten für SMTP sieht nur notification.
    - Das web-api bleibt bis P5.4 auf dem App-Image, weil es ohne NATS den Code von scoring im
      Prozess braucht.
    - Lokal laufen die drei Dienste aus dem App-Image (`value-analyzer:local`) mit ihrem
      eigenen Einstieg. So entsteht lokal kein weiteres Image, auf C: ist wenig Platz.
  - **Test (rot):**
    - Dockerfile: Stufen je Service mit `uv sync --package`, Einstieg und Fallback-CSV.
    - CI: baut, prüft und schiebt die vier Images.
    - Compose:
      - Die drei Dienste stehen mit Profil `nats` und eigenem Image auf der NAS.
      - Nur notification sieht SMTP.
      - Lokal kommen sie aus dem App-Image, mit Mailpit.
      - Den Worker gibt es im Compose nicht mehr.
- **Umgesetzt (04.11.2026):** wie im Entwurf, dazu:
  - **Prüfskript:** `docker/service_smoke.sh` prüft die vier Images in der CI. Das web-api
    startet erst mit Datenbank-URL, für sein Image gilt nur der Import.
  - **Leere Variablen:** Compose reicht nicht gesetzte Variablen als leeren Text durch
    (`${MAIL_FROM:-}`). `ServiceSettings` lässt sie deshalb weg (`env_ignore_empty`), es gilt der
    Standardwert. Das gilt auch für den Batch.
  - **Größe:** Lokal gebaut ist das Image von scoring 469 MB groß.
  - **Worker:** `src.worker` bleibt als Modul für einen Prozess mit allen drei Services, etwa beim
    Entwickeln aus der `.venv`.

#### P5.2 End-to-End-Test des ganzen Stacks

- **Test:** Die CI startet den kompletten Compose-Stack, löst über die API einen Dry-Run aus und
  vergleicht die Mail mit dem Golden-File.
- **Implementierung:** Compose-Datei für die CI und Warte-Logik auf `notification.report.sent`.
- **Entwurf (04.11.2026):** Der E2E-Stack aus U5 (`docker-compose.e2e.yml`, `docker/e2e.sh`)
  wird zum ganzen Stack. Die Prüfungen unter `tests/e2e` und `frontend/e2e` bleiben gleich.
  - **Stack:**
    - NATS, die drei Services und das web-api mit NATS und Projektionen (Rolle `va_web`,
      `VA_WEB_PASSWORD` in `docker/e2e.env`).
    - market-data liest die Replay-Fixture, notification schickt an Mailpit.
    - In der CI laufen die vier Service-Images aus P5.1 (`E2E_WEB_API_IMAGE`,
      `E2E_MARKET_DATA_IMAGE` usw.). Lokal laufen sie aus dem App-Image, wie im lokalen Stack.
    - Das web-api startet mit `va_web_api.main:create_app`. Das geht mit beiden Images.
  - **Ablauf von `docker/e2e.sh`:**
    1. Datenbank, NATS und Mailpit starten.
    2. Mit dem App-Image migrieren (`python -m src.db.migrate`).
    3. Services, web-api und frontend starten.
    4. `docker/e2e_run.py` startet den Lauf über `POST /api/v1/runs`, über nginx wie das UI.
       Vorher wartet es, bis scoring antwortet.
    5. Warten, bis `batch.run` abgeschlossen ist. Das geschieht mit
       `notification.report.sent` (P4.7).
    6. Die Prüfungen laufen.
  - **Kein Dry-Run:** Ein Dry-Run verschickt keine Mail. Verglichen wird aber die Mail in Mailpit
    mit der Fixture, wie bisher. Der Lauf startet deshalb mit Versand.
  - **Test (rot):**
    - Compose:
      - Der E2E-Stack hat NATS, die Services und das web-api mit Projektionen.
      - market-data spielt die Fixture ab, notification schickt nur an Mailpit.
      - Die CI setzt die Images unter Test, lokal kommt alles aus dem App-Image.
    - Skript und CI:
      - Erst die Migration, dann der Start über die API, kein Batch-Lauf mehr.
      - Die CI reicht die Service-Images durch.
- **Umgesetzt (04.11.2026):** wie im Entwurf, dazu:
  - **Eine Version für alle Pakete:** Seit P5.1 kennt jeder Service nur seine Paketversion. Die
    stand bei 0.1.0 und wäre in die Fußzeile der Mail und in `scoring_run.app_version`
    gelangt. Alle Workspace-Pakete tragen jetzt die Version des Projekts (0.3.0). Das prüft
    `tests/test_versions.py`. Im OpenAPI-Snapshot ändert sich nur `info.version`.
  - **Migration im E2E-Stack:** `docker compose run --entrypoint python value-analyzer -m
    src.db.migrate`, ohne den Cron des Entrypoints.

#### P5.3 Eine DB-Rolle je Service 🔒

- **Test:** Rechte-Tests, z. B. die Rolle `va_scoring` kann das Schema `market_data` nicht lesen.
- **Implementierung:** Migration mit den Service-Rollen, `va_app` entfällt.
- **Entwurf (04.11.2026):**
  - **Rollen:** `va_market_data`, `va_scoring` und `va_notification`.
    - Jede liest und fügt nur im eigenen Schema an, auch in künftigen Tabellen (Default
      Privileges).
    - `UPDATE` gibt es nur, wo `va_app` es auch darf: Abschluss eines Abrufs, ISIN,
      `published_at` der Outbox. `DELETE` nie.
    - Migration `0014` vergibt die Rechte (`service_grant_statements`).
    - Die Rollen legen `db/init` (neue Datenbank) bzw. `python -m src.db.migrate` an, mit
      `VA_<SERVICE>_PASSWORD`.
  - **Letzter Zugriff über die Grenze:** scoring las die IDs der Titel aus
    `market_data.instrument`. Jetzt schickt market-data sie im Snapshot-Event mit
    (`SnapshotCompletedV1.instrument_ids`, additiv, Port `SnapshotStore.instrument_ids`).
    Ohne IDs, etwa im Batch, liest der Speicher sie wie bisher.
  - **Compose:** Die drei Dienste verbinden sich mit ihrer Rolle, die Datenbank bekommt die
    drei Passwörter für `db/init`.
  - **`va_app` bleibt vorerst:** Der Batch im Prozess (`make run`, Cron bis P5.4) verbindet alle
    drei Services über eine Verbindung und braucht sie. Sie entfällt, wenn der Batch nicht mehr
    gebraucht wird (P5.6).
  - **Test (rot):**
    - Für jede Tabelle der App-Schemas gilt: `SELECT` und `INSERT` nur im eigenen Schema,
      `DELETE` und `TRUNCATE` nirgends, `UPDATE` nur auf den freigegebenen Tabellen.
    - scoring liest `market_data` nicht, notification liest `scoring` nicht.
    - Die drei Services erledigen die Kette mit ihren Rollen (`tests/db/test_services_nats.py`).
    - Das Snapshot-Event trägt die IDs, scoring gibt sie an den Speicher weiter.
    - Compose: Rollen in den Verbindungen, Passwörter bei der Datenbank.
- **Umgesetzt (04.11.2026):** wie im Entwurf.

#### P5.4 Scheduler im web-api

- **Test:** Cron-Termin mit Zeitzone `Europe/Berlin`, derselbe Termin erzeugt nur einen Run.
- **Implementierung:** Scheduler im web-api, der Cron im Container entfällt.
- **Entwurf (04.11.2026):** Der Umstieg. Den Scheduler gibt es seit P4.7; jetzt ist er Standard,
  und NATS mit den drei Services ist es auch.
  - **Kein Cron:**
    - Das App-Image enthält keinen Cron mehr.
    - `entrypoint.sh` migriert und führt den übergebenen Befehl aus. Ohne Befehl endet es nach
      der Migration.
    - Das web-api plant den Wochenlauf: `WEB_API_SCHEDULE` kommt auf der NAS aus `CRON_SCHEDULE`
      der `.env`, in `Europe/Berlin`, ein Run je Termin (P4.7).
  - **Compose auf der NAS:**
    - Neuer Dienst `migrate` (App-Image, `python -m src.db.migrate`, läuft einmal).
      Services und web-api warten auf ihn (`service_completed_successfully`).
    - market-data, scoring und notification laufen ohne Profil.
    - Das web-api läuft mit eigenem Image (`va-web-api`), NATS, Projektionen (`va_web`) und dem
      Wochenplan. `va_profiles` braucht es nicht mehr, scoring speichert die Profile selbst.
    - Der Batch (`value-analyzer`) bekommt das Profil `run`. Er läuft nur auf Wunsch:
      `make docker-run`, Regression, Import.
  - **Neue Pflichtvariablen auf der NAS:** `VA_WEB_PASSWORD`, `VA_MARKET_DATA_PASSWORD`,
    `VA_SCORING_PASSWORD` und `VA_NOTIFICATION_PASSWORD`. `.env.example` führt sie.
  - **Lokal:**
    - Dieselbe Aufteilung aus dem App-Image.
    - Das web-api startet mit `va_web_api.main:create_app` und ohne Wochenplan.
  - **E2E:** Die Migration übernimmt der Dienst `migrate`. Das web-api plant dort nichts.
  - **Test (rot):**
    - Compose:
      - Dienste der NAS ohne Profil.
      - `migrate` vor allen anderen.
      - Das web-api mit NATS, Projektionen und dem Termin aus `CRON_SCHEDULE`.
      - Der Batch nur mit dem Profil `run`.
      - Lokal ohne Wochenplan.
    - Image: kein Cron im App-Image und im Entrypoint.
- **Umgesetzt (04.11.2026):** wie im Entwurf, dazu:
  - **Pflicht in der `.env` der NAS:** Compose bricht mit einer Meldung ab, solange
    `VA_WEB_PASSWORD` oder ein `VA_<SERVICE>_PASSWORD` fehlt. In `.env.example` stehen sie nicht
    mehr auskommentiert.
  - **`make pull`** lädt alle Images, auch die des Batches (`--profile run`).
    **`make db-migrate`** startet den Dienst `migrate`.
  - **`tests/test_entrypoint.py` entfällt:** Ohne Cron gibt es kein `ENV_PATTERN` mehr.

#### P5.5 Tracing

- **Test:** Mit einem In-Memory-Exporter erzeugt ein Run zusammenhängende Spans über Publish und
  Consume hinweg.
- **Implementierung:** OpenTelemetry in FastAPI und FastStream, Weitergabe der run_id.
- **Entwurf (04.11.2026):** Ein Trace je Run, vom Anlegen bis zur Mail, über alle Services.
  - **Abweichung:** Ohne FastStream (eigener `NatsBus` seit P4.3) und ohne die
    Auto-Instrumentierung von FastAPI. Gemessen wird der Run, nicht jeder HTTP-Aufruf. Die Spans
    entstehen an wenigen Stellen von Hand, in `va_platform.tracing` (OpenTelemetry API und SDK).
  - **Weitergabe:** Der Trace-Kontext reist als `traceparent` (W3C Trace Context) in der Hülle.
    Das Feld ist die CloudEvents-Erweiterung für verteiltes Tracing, optional, also additiv.
    Busse und Outbox setzen es beim Senden (`stamp`), ein gesetztes bleibt.
  - **Spans:**
    - `run`: die Wurzel, wo der Run entsteht (`RunManager` im web-api, `src/main.py` im Batch).
      Attribut `va.run_id`.
    - Je verarbeitetem Event `<consumer> <type>` (Art CONSUMER) mit Consumer, Event-Typ,
      Event-ID und `va.run_id`. Vorgänger ist der Span, in dem das Event entstand.
  - **Einschalten:** `OTEL_TRACES_EXPORTER` (Settings der Services und des Batches,
    `WEB_API_OTEL_TRACES_EXPORTER` im web-api). Standard `none`: kein Provider, die Hülle bleibt
    unverändert. `console` schreibt die Spans als JSON ins Log jedes Containers. Ein Collector
    (OTLP) ist auf der NAS nicht vorgesehen.
  - **Test (rot):**
    - Im Prozess und über NATS ergibt ein Run einen Trace (In-Memory-Exporter).
      Die Kette market-data → scoring → notification hängt an der Wurzel.
    - Der `traceparent` übersteht das Serialisieren.
    - Ohne Provider bleibt die Hülle gleich.
    - Ein Start im web-api öffnet den Trace, das Event in der Outbox trägt ihn.
- **Umgesetzt (04.11.2026):** wie im Entwurf. Das Golden-File der Hülle hat das neue Feld
  `traceparent`.

#### P5.6 Abschluss-Doku

- **Test:** Der Link-Check der Doku läuft durch.
- **Implementierung:** CLAUDE.md auf die Zielarchitektur umschreiben, dazu ein Runbook für die NAS.
- **Entwurf (04.11.2026):** Die Doku beschreibt den Stack, wie er jetzt läuft.
  - **CLAUDE.md:**
    - Statt „Architektur in einem Satz“ mit der Historie der Pakete eine Übersicht: Dienste,
      Ablauf eines Runs, Aufbau eines Service, web-api, Batch nur auf Wunsch, Umgebungen.
    - Veraltete Verweise richten: Verdrahtung in `entrypoints/service.py` statt
      `src/composition.py`, kein `ENV_PATTERN`, kein FastStream, kein `src/scoring_ops.py`.
    - „Zielarchitektur (in Umsetzung)“ wird „Entscheidungen und Arbeitsweise“.
  - **Runbook** (`betrieb-synology.md`): statt der Skizzen von Compose und Dockerfile:
    - die echten Dienste mit Startreihenfolge;
    - Erstinstallation;
    - die einmalige Umstellung vom Batch mit Cron, mit `docker compose --profile run down`,
      damit der alte Batch-Container mit Cron nicht weiterläuft;
    - Update, Läufe, Störungen, Secrets, Backup und Überwachung.
  - **README:** Quick Start, Update, Pipeline, Konfiguration (neue Passwörter, Wochenplan,
    Tracing), Projektstruktur und CI auf den Stack.
  - **Status-Zeilen** in `architecture/` (README, events, frontend, code-struktur, umgebungen,
    web-api-realtime, datenhaltung): umgesetzt statt Plan, kein FastStream und kein Cron mehr.
    ADRs bleiben, wie sie sind (Pflegeregel).
  - **Test:** `tests/test_doc_links.py` prüft jeden relativen Link in den Markdown-Dateien des
    Repos: Die Datei existiert, ein Anker trifft eine Überschrift (Regeln von GitHub). Externe
    Links prüft er nicht, er läuft ohne Netz.
- **Umgesetzt (04.11.2026):** wie im Entwurf. Der Link-Check war schon vor den Änderungen grün und
  hält die Umbauten der Doku seitdem zusammen.

### Track F – Fundamentaldaten und Anker (ADR-0010, ADR-0011)

Grundlage ist die [Recherche](../research/fundamentalanalyse-sota/bericht.md). Der Track läuft
neben den Phasen. Die Voraussetzungen stehen bei jedem Paket, Zyklus und Definition of Done gelten
unverändert.

- **F1 (Daten sichern)** ist mit
  [ADR-0010](../adr/0010-stichtagsdaten-konsens-quartale-kurse.md) beschlossen. Das Paket ist
  vorgezogen wie Phase 2, weil sich Konsens- und Quartalsdaten nicht nachholen lassen.
  - F1 speichert nur. Ranking und Mail ändern sich nicht, deshalb kann F1 parallel zu Phase 0
    laufen.
  - Vor Phase 1 entsteht der Code in `src/`, danach im Yahoo-Adapter (P1.4) bzw. in
    `domain/metrics` (P1.3).
  - Ändert ein Phase-0-Paket dieselbe Datei, etwa `data_fetcher.py` in P0.5, wird zuerst das
    Phase-0-Paket gemergt.
  - F1.1 bis F1.6 sind vor Phase 1 entstanden und nennen die alten Orte. Seit Phase 1 liegen sie
    hier:
    - `src/consensus.py` → `va_market_data.domain.consensus`, `src/history.py` →
      `va_market_data.domain.history`
    - `data_fetcher` (`fetch_one`, `fetch_consensus`, `fetch_quarterly`, `fetch_prices`,
      `_additional`, `CONSENSUS_FIELDS`, `QUARTERLY_FIELDS`, `PRICE_FIELDS`) →
      `va_market_data.adapters.yahoo`; `fetch_all` → `va_market_data.application.fetch`
    - der Recorder (`BatchRecorder.history_state`, die Savepoints, `_OptionalWrites`) →
      `PostgresSnapshotStore` und `_OptionalWrites` in `va_market_data.adapters.postgres.store`
    - das Repository (`write_consensus`, `write_statements`, `get_statements_as_of` usw.) →
      `MarketDataRepository` in `va_market_data.adapters.postgres.repository`
- **F2 und F3 (Auswertung)** setzen voraus, dass
  [ADR-0011](../adr/0011-fundamentale-anker-und-belegte-faktoren.md) akzeptiert ist. Es ist derzeit
  nur vorgeschlagen. Bis zur Annahme wird kein F2- oder F3-Paket begonnen, entschieden wird nach
  P1.5 und P2b.2.
  - F2 baut außerdem auf P1.3, P1.5 und P2b.2 auf. Neue Faktoren und Regeln kommen zunächst
    abgeschaltet, die Golden-Files bleiben dabei gleich. Erst F2.5 aktiviert das Standardprofil v2
    und aktualisiert die Golden-Files bewusst.
  - F3.1 folgt nach P2b.2, F3.2 nach P3.7.
- **Tests ohne yfinance-Mocks** (CLAUDE.md): Parser und Kennzahlen werden gegen aufgezeichnete
  Rohdaten als JSON-Fixtures geprüft. Die Abruf-Funktionen selbst gehören nicht zur Test-Suite.
  Das Fehlerverhalten der Adapter (Retry, Rate-Limit, verschluckte Fehler) prüfen Fakes, die
  yfinance nachbilden, oder echtes yfinance mit gepatchter HTTP-Schicht.

#### F1.1 Konsens-Snapshots

- **Voraussetzung:** Phase 2 ist auf der NAS deployt, sonst wird nichts gespeichert.
- **Test:**
  - Ein Parser-Test mit aufgezeichneten Antworten von `eps_trend`, `eps_revisions`,
    `earnings_estimate`, `revenue_estimate`, `growth_estimates` und `analyst_price_targets`.
  - DB-Tests: Je Titel, Abruf und Art entsteht eine Zeile. Ein zweiter Abruf ergänzt Zeilen und lässt
    die alten stehen. `UPDATE` und `DELETE` sind verboten, das prüft der Löschschutz-Test.
  - Fehlt eine Tabelle oder schlägt ihr Abruf fehl, bleibt der Titel erhalten. Der Fehler steht in
    der Konsens-Zeile (`status = 'error'`, Spalte `error`). Die Snapshot-Spalte `errors` bleibt
    unberührt, weil sonst die CSV ihr Aussehen änderte.
- **Implementierung:**
  - Tabelle `market_data.consensus_snapshot` (`fetch_run_id`, `instrument_id`, `kind`,
    `fetched_at`, `status`, `payload` JSONB, `error`) mit `protect_table()`, Migration `0002`
  - Repository `write_consensus`/`get_consensus`
  - Umwandlung und Fehlertoleranz im neuen Modul `src/consensus.py`, der Abruf
    (`fetch_consensus`) in `data_fetcher`
  - Die Zuordnung Art → yfinance-Attribut steht in `data_fetcher.CONSENSUS_FIELDS`.
    Benennt yfinance um, bleiben die Namen in der DB gleich.
  - HTTP-Fehler, die yfinance nur loggt, werden als `error` gespeichert, nicht als
    `empty`. Nach einem Rate-Limit (429) gibt es keinen Retry, die übrigen Arten des Titels
    werden übersprungen.
- **Review:** Gemessen am 30.09.2026 an 8 DAX/MDAX-Titeln: Der Konsens-Abruf kostet im Median
  0,26 s je Titel, also rund 25 s je Lauf. yfinance teilt dabei die Antworten zwischen den Arten.
  Der Basisabruf dauert im Median 0,88 s je Titel.
- **NAS (du):** Nur deployen, die Migration läuft beim Start.

#### F1.2 Quartalsabschlüsse

- **Voraussetzung:** wie F1.1.
- **Test:**
  - Ein Parser-Test mit aufgezeichneten Quartals-Statements.
  - DB-Tests: `statement_value` versioniert mit `frequency = 'quarterly'` genauso wie `annual`,
    also neue Zeile nur bei geändertem Wert.
  - `get_statements_as_of(…, frequency="quarterly")` liefert Quartale getrennt von den
    Jahreswerten.
- **Implementierung:**
  - `quarterly_income_stmt`, `quarterly_balance_sheet` und `quarterly_cashflow` abrufen
    (`data_fetcher.fetch_quarterly`, Zuordnung in `QUARTERLY_FIELDS`) und über
    `write_statements(..., frequency="quarterly")` speichern.
  - Die Spalte `frequency` ist freier Text, eine Migration ist nicht nötig. Das Repository
    akzeptiert nur `annual` und `quarterly`, `get_statement_history` fragt je Frequenz ab.
  - Ein Fehler kostet nur den betroffenen Abschluss. Nach einem Rate-Limit bleiben die restlichen
    Abschlüsse des Titels aus.
- **Review:** Gemessen am 30.09.2026 an 8 DAX/MDAX-Titeln:
  - Der Quartalsabruf kostet im Median 0,58 s je Titel, also rund 50 s je Lauf.
  - Yahoo liefert 5 bis 7 Quartale je Abschluss. Banken und Versicherer (Allianz, Deutsche Bank)
    haben keinen Quartals-Cashflow.
  - Im Median fallen rund 700 Werte je Titel an, ab der zweiten Woche wird nur Neues oder
    Geändertes gespeichert.

#### F1.3 Historie der Aktienanzahl

- **Voraussetzung:** wie F1.1.
- **Test:**
  - Parser-Test: Eine aufgezeichnete `get_shares_full`-Serie wird zu einem Wert je Tag (bei
    mehreren Werten am selben Tag gilt der letzte).
  - DB-Tests: Eine Zeile entsteht nur für ein neues Datum oder einen geänderten Wert.
- **Implementierung:**
  - Tabelle `market_data.share_count` (`instrument_id`, `as_of`, `shares`,
    `first_seen_fetch_run_id`, `first_seen_at`) mit `protect_table()`, Migration `0003`.
  - Beim ersten Abruf ab 2000-01-01 (`FetcherConfig.shares_history_start`), danach ab dem
    letzten gespeicherten Datum. Den Stand je Titel liest `BatchRecorder.history_state` vor dem
    Abruf und reicht ihn als `HistoryState` über `fetch_all` an `fetch_one` weiter. Ist er nicht
    lesbar, wird die ganze Historie geholt.
  - Parser `daily_share_counts` im neuen Modul `src/history.py`. Der Tag ist der Kalendertag in
    der Zeitzone der Börse (dieselbe Datumsregel wie für Abschlüsse). Fehlende und nicht positive
    Werte zählen nicht.
  - Ein Fehler kostet nur die Aktienanzahl dieser Woche, der nächste Lauf holt die Lücke nach.
- **NAS (du):** Nur deployen, die Migration läuft beim Start. Der erste Lauf fragt die Historie ab
  2000-01-01 an, Yahoo liefert sie ab etwa 2015/2016. Das kostet je Titel unter einer Sekunde.
- **Review:** Gemessen am 19.10.2026 mit yfinance 1.7:
  - Der Abruf kostet 0,1 bis 0,5 s je Titel, beim ersten Titel eines Laufs bis 2,4 s.
  - Yahoo liefert die Aktienanzahl ab 2015/2016, rund 700 Tage je Titel. Danach kommen wenige
    Zeilen pro Woche hinzu.
  - Rund 60 Tage je Titel liefert Yahoo doppelt, teils mit zwei abwechselnden Werten.
    yfinance sortiert nicht stabil. Deshalb wurde verglichen, ob ein kurzes Fenster wie im
    Wochenlauf denselben „letzten“ Wert ergibt wie der Vollabruf: 36 Stichproben bei SAP,
    Allianz und Telekom, keine Abweichung.

#### F1.4 Kurshistorie

- **Voraussetzung:** wie F1.1.
- **Test:**
  - Ein Parser-Test mit einer aufgezeichneten Antwort von
    `history(auto_adjust=False, actions=True)`.
  - DB-Tests: die Erstbefüllung, die inkrementelle Ergänzung und der Split-Fall. Ändern sich alte
    Kurse durch einen Split, entstehen neue Versionen, und die alten bleiben erhalten.
- **Implementierung:**
  - Tabelle `market_data.price_bar` (`instrument_id`, `trade_date`, `close`, `adj_close`,
    `dividend`, `split`, `first_seen_fetch_run_id`, `first_seen_at`) mit `protect_table()`,
    Migration `0004`.
  - Der erste Abruf holt `period="max"`. Danach beginnt das Fenster beim letzten gespeicherten Tag
    minus 8 Wochen (`FetcherConfig.price_overlap_days = 56`, rund 40 Handelstage). Anders als
    „die letzten 40 Handelstage“ hinterlassen so auch ausgefallene Läufe keine Lücke.
  - Steht im Fenster ein Split, der noch nicht gespeichert ist, wird die ganze Historie geholt.
    Yahoo passt bei einem Split alle früheren Kurse an, so entstehen für alle Tage neue Versionen.
  - Der Tag des Abrufs (Börsenzeit) zählt nicht, er läuft noch. Sonst landete bei einem Lauf unter
    der Woche ein Intraday-Stand als Schlusskurs.
  - Die yfinance-Spaltennamen stehen in `data_fetcher.PRICE_FIELDS`. `fetch_prices` benennt sie
    um, der Parser `daily_price_bars` in `src/history.py` kennt nur die eigenen Namen.
  - Verglichen wird mit relativer Toleranz `1e-5` (`PriceBar.same_as`): Yahoo liefert `Adj Close`
    bei jedem Abruf minimal anders (gemessen bis `6e-7` relativ, an rund 4.800 von 7.300 Tagen bei
    SAP). Ein exakter Vergleich erzeugte jede Woche Schein-Versionen.
- **Review:** Gemessen am 19.10.2026 mit allen 90 Titeln und yfinance 1.7:
  - Erstbefüllung: 499.871 Zeilen ab 1996, Tabelle 51 MB, mit Indizes 92 MB. Das ist mehr als die
    geschätzten „niedrig zweistelligen MB“, für die NAS aber unkritisch. Danach kommen rund
    450 Zeilen pro Woche hinzu, nach Dividenden zusätzlich neue Versionen von `adj_close` im
    Fenster.
  - Abruf im Median 0,4 s je Titel, die Erstbefüllung verlängert den Lauf um rund 1,5 Minuten.
  - Ein Folgeabruf direkt danach erzeugte 0 neue Zeilen, die Toleranz greift.
- **NAS (du):** Der erste Lauf nach dem Deployment dauert wegen der Erstbefüllung länger.

#### F1.5 Fix-Paket Zusatzdaten

Aus dem Review von F1.2 bis F1.4 entstanden.

- **Test:**
  - yfinance verschluckt Fehler standardmäßig (`config.debug.hide_exceptions`) und liefert leer.
    Ein Test auf HTTP-Ebene (`YfData.get` gepatcht) zeigt, dass Retry, Abbruch nach Rate-Limit
    und Log der Quartalsabschlüsse nie griffen. Dasselbe gilt für Netzfehler bei Aktienanzahl und
    Kursen.
  - Nach einem Rate-Limit liefen die übrigen Zusatzabrufe des Titels weiter.
  - Ein Datenfehler beim Speichern von Zusatzdaten kostete den ganzen Titel, nachgewiesen mit einem
    Pipeline-Test gegen Postgres. Auslöser waren eine Aktienanzahl, die gerundet 0 ergibt, und
    Werte über BIGINT.
  - Sicherungstests: Der Stand zu einem früheren Zeitpunkt enthält keine später neuen Tage.
- **Implementierung:**
  - `_yahoo_errors_raised()` schaltet `hide_exceptions` während der Zusatzabrufe ab (Quartale,
    Aktienanzahl, Kurse). Der Konsens erkennt geloggte HTTP-Fehler weiter über
    `_YfErrorCapture`.
  - `note_rate_limit` merkt sich ein Rate-Limit je Titel. `fetch_one` lässt danach die
    restlichen Zusatzabrufe aus und setzt den Zustand für den nächsten Titel zurück.
  - Der Recorder schreibt Konsens, Quartale, Aktienanzahl und Kurse je in einem Savepoint. Ein
    Datenfehler (`IntegrityError`, `DataError`) wird geloggt und kostet nur diese Daten.
  - `daily_share_counts` prüft nach dem Runden auf `0 < n <= 2**63 - 1`.
- **Review:** Live mit allen 90 Titeln am 19.10.2026: keine Warnung, kein Rate-Limit. „Keine
  Daten“ bleibt ein leeres Ergebnis und wird kein Fehler, etwa der fehlende Quartals-Cashflow bei
  Banken und Versicherern (24 leere Quartalsabschlüsse).

#### F1.6 Fix-Paket Gesamt-Review Track F

Aus dem Gesamt-Review am 19.10.2026 entstanden.

- **Test:**
  - Scheitert nach einem neuen Split der Vollabruf, wurde bisher das Fenster gespeichert. Der
    Split galt damit als bekannt, und die Altkurse blieben dauerhaft unbereinigt.
  - Konsens: yfinance liest `eps_trend`, `eps_revisions`, `earnings_estimate`,
    `revenue_estimate` und `growth_estimates` aus einem gemeinsamen Abruf und loggt dessen
    Fehler nur einmal. Die anderen Arten standen dann als `empty` statt `error` in der DB (Test
    mit echtem yfinance und gepatchter HTTP-Schicht).
  - Ein unerwarteter Python-Fehler in einem Zusatzabruf oder beim Speichern der Zusatzdaten
    kostete den Titel (Pipeline-Test gegen Postgres).
  - Sicherungstests: echter CHECK-Verstoß im Savepoint, Rate-Limit-Verdrahtung bei Konsens und
    Aktienanzahl.
- **Implementierung:**
  - Gescheiterter Vollabruf nach Split: diese Woche keine Kurse. Der Split steht nächste Woche
    wieder im Fenster.
  - `CONSENSUS_SHARED_SOURCE`: Ist der gemeinsame Abruf mit `YahooResponseError` gescheitert,
    werden leere Arten der Gruppe zum Folgefehler. Ein Fehler beim Parsen einer einzelnen Art
    zählt nicht.
  - `fetch_one` ruft jede Zusatzquelle über `_additional()` auf, der Recorder schreibt sie über
    `_OptionalWrites`: Ein unerwarteter Fehler kostet nur diese Daten. Vorübergehende
    DB-Störungen laufen weiter in den Retry der ganzen Transaktion.
  - Docstring: Der Retry hilft nur bei Netzfehlern, HTTP-Fehlerantworten cacht yfinance.
- **Bewusst offen:** Yahoo-Anpassungen ohne Split-Marker an Tagen vor dem Fenster werden nicht
  erkannt. Die Aktienanzahl wird ab dem letzten gespeicherten Tag ohne Überlappung geholt,
  spätere Korrekturen an älteren Tagen kommen nicht an.

#### F2.1 Bilanzqualität: F-Score, Accruals, CFO/Bilanzsumme

- **Voraussetzung:** P1.3, P1.5, P2b.2.
- **Test:**
  - Kennzahlen-Tests mit Fixtures echter Titel und von Hand nachgerechneten Erwartungswerten:
    - jedes der neun F-Score-Signale einzeln
    - fehlende Vorjahreswerte ergeben `None`, nicht 0
    - `operating_accruals` und `cfo_assets` mit Vorzeichen
  - Scoring-Test: Die drei Faktoren stehen im Katalog und sind im Profil v1 abgeschaltet. Die
    Golden-Files bleiben unverändert.
- **Implementierung:**
  - Die Funktionen kommen nach `va_market_data.domain.metrics`, die Felder in `QualityMetrics` und
    in den Snapshot (additive Migration).
  - Die Katalogeinträge kommen nach `va_scoring`.
  - `FIELD_MAP` wird um fehlende Zeilen ergänzt, etwa Umlaufvermögen, kurzfristige
    Verbindlichkeiten, Aktienanzahl und Umsatzkosten.
- **Review:** Die Definitionen sind gegen Piotroski (2000) und Sloan (1996) geprüft und im Code
  als Quelle genannt.
- **Festgelegt vor der Umsetzung (20.11.2026):**
  - **Jahre nach Stichtag:** Die Kennzahlen rechnen mit Geschäftsjahren, die über GuV, Bilanz und
    Cashflow am selben Stichtag ausgerichtet sind (`FiscalYear`, jüngstes zuerst). `_latest` nimmt
    je Zeile den ersten vorhandenen Wert und taugt für Vorjahresvergleiche nicht.
  - **F-Score nach Piotroski (2000):** ROA, CFO und Kapitalumschlag mit der Bilanzsumme am
    Jahresanfang, die Verschuldung (langfristige Schulden) mit der durchschnittlichen Bilanzsumme.
    Ein Signal ist 1 bei Verbesserung, gleichbleibend zählt nicht. Keine neuen Aktien heißt: Die
    Aktienanzahl ist nicht gestiegen. Fehlt ein Wert für eines der neun Signale, gibt es keinen
    F-Score. Dafür braucht es drei Geschäftsjahre mit Bilanzsumme.
  - **Langfristige Schulden:** Fehlt die Zeile in beiden Jahren, gilt das als „keine langfristigen
    Schulden“ (Signal 0). Fehlt sie in einem Jahr, ist das eine Lücke und ergibt `None`.
  - **Bruttomarge:** ohne „Gross Profit“ aus Umsatz minus Umsatzkosten.
  - **Accruals und CFO/Bilanzsumme** nach Sloan (1996) mit der durchschnittlichen Bilanzsumme:
    (Jahresüberschuss − operativer Cashflow) / Ø Bilanzsumme, operativer Cashflow / Ø Bilanzsumme.
  - **Katalog und Profil v1:** Der Katalog (`QUALITY_FACTOR_CATALOG`, Literal `QualityFactorKey`)
    enthält die drei neuen Faktoren. Die Standardauswahl (`DEFAULT_QUALITY_FACTORS`, Profil
    „Standard“ und `ScoringConfig()`) bleibt bei den fünf bisherigen. Die Branchenregel (F2.4)
    schließt die drei mit aus.
  - **Durchgehend bis ins UI:** Contract `QualityMetricsV1`, Migration `0022` (Spalten in
    `market_data.fundamental_snapshot` und `web.snapshot_row`), Projektion, Backfill, beide
    Lesewege, OpenAPI und TS-Client. Das UI zeigt die drei im Ranking (Spaltenwahl), im
    Titel-Detail und im Editor (abgeschaltet), mit Einträgen im Glossar.

#### F2.2 Netto-Aktienemission

- **Voraussetzung:** F1.3, F1.4 (für die Splits), P2b.2.
- **Test:**
  - Die 12-Monats-Veränderung aus Fixture-Serien: Ein Rückkauf ergibt einen negativen Wert, eine
    Kapitalerhöhung einen positiven. Ein Split zählt nicht als Emission.
  - Scoring-Test: Negative Werte bleiben im Ranking. Der Ausschluss negativer Multiples greift hier
    nicht, weil `net_share_issuance` kein Multiple ist. Im Profil v1 ist der Faktor abgeschaltet.
- **Implementierung:** Die Kennzahl kommt nach `domain.metrics`, dazu der Katalogeintrag. Der
  Katalog bekommt ein Kennzeichen „kein Multiple“, das den Ausschluss negativer Werte je Faktor
  steuert.
- **Festgelegt vor der Umsetzung (22.11.2026):**
  - **Rohe Aktienanzahl:** Yahoo liefert `get_shares_full` unbereinigt; bei NVIDIA springt sie am
    10:1-Split im Juni 2024 von 2,5 auf 24,6 Mrd. (live geprüft). Bereinigt wird mit den
    Split-Verhältnissen aus den Kursdaten (F1.4).
  - **Definition:** Stichtag ist der jüngste Tag mit Aktienanzahl, höchstens 120 Tage vor dem
    Abruf. Jede Aktienanzahl wird mit den Splits nach ihrem Tag bis zum Stichtag auf dessen
    Basis gebracht. „Jetzt“ ist der Median der Werte in den 30 Tagen bis zum Stichtag, „vor einem
    Jahr“ der Median in den 30 Tagen bis 365 Tage davor; der Median fängt die doppelten und
    abweichenden Tage von Yahoo ab. Netto-Emission = jetzt / vor einem Jahr − 1. Ohne Splits in
    den Fenstern ist das jetzt / (vor einem Jahr × Produkt der Splits dazwischen) − 1.
    Grundlage: JKP `chcsho_12m`, Pontiff und Woodgate (2008).
  - **Daten:** Der Abruf holt die Aktienanzahl nur ab dem letzten gespeicherten Tag. Deshalb
    bekommt `HistoryState` die gespeicherte Aktienanzahl und die Splits der letzten 550 Tage
    (`stored_shares`, `stored_splits`); `fetch_one` ergänzt die neuen Tage und rechnet mit beidem.
  - **Katalog:** `VALUE_FACTOR_CATALOG` mit `net_share_issuance` (niedrig ist gut), Kennzeichen
    `NON_MULTIPLE_FACTORS`: Negative Werte (Rückkäufe) bleiben im Ranking. Die Standardauswahl
    (`DEFAULT_VALUE_FACTORS`, `DEFAULT_VALUE_FACTOR_KEYS`) bleibt bei den vier bisherigen. Die
    Branchenregel schließt den Faktor nicht aus (ADR-0011, Punkt 3 nennt ihn nicht).
  - **Durchgehend bis ins UI** wie F2.1: Contract `ValueMetricsV1`, eine Migration für
    `market_data.fundamental_snapshot` und `web.snapshot_row` (Nummer vor dem Merge mit der
    Depot-Session abstimmen, Stand: `0024`), Projektion, Backfill, beide Lesewege, OpenAPI,
    TS-Client, Glossar, Ranking, Titel-Detail und Editor.

#### F2.3 Momentum und Value-Trap-Regel

- **Voraussetzung:** F1.4, F2.1, P2b.2.
- **Test:**
  - Das 12-1-Momentum aus Fixture-Kursen, der letzte Monat ausgelassen. Eine zu kurze Historie
    ergibt `None`. Gerechnet wird aus `close`, `dividend` und `split`, nicht aus dem
    gespeicherten `adj_close`: Das wird nur im 8-Wochen-Fenster nachgezogen, über zwölf Monate
    mischt es Bereinigungsstände (Fehler etwa in Höhe der Dividendenrendite).
  - Flag-Tests: Nur die Kombination aus hohem Value-Score, schwachem Momentum und schwachem F-Score
    setzt die neue Regel. Das Ergebnis nennt den Grund („quality“ oder „momentum“).
  - Mit abgeschalteter Regel (v1) bleiben die Golden-Files unverändert.
- **Implementierung:** Die Kennzahl `momentum_12_1` entsteht in `market-data` aus `price_bar` und
  reist im Snapshot mit. Neue Profil-Parameter: `trap_momentum_rule` (an/aus),
  `trap_momentum_max_rank` und `trap_fscore_max`. Momentum geht nicht in den Composite ein.
- **Festgelegt vor der Umsetzung (22.11.2026):**
  - **Kurse:** Yahoo liefert `close` schon um Splits bereinigt, und ein neuer Split lädt die
    ganze Kurshistorie neu (F1.4). Die jüngsten Versionen der gespeicherten Tage stehen deshalb auf
    einer Basis. Gerechnet wird aus `close` und `dividend`, ohne `split` noch einmal anzuwenden
    (das zählte den Split doppelt) und ohne `adj_close` (siehe oben).
  - **Definition:** Stichtag ist der jüngste Handelstag, höchstens 14 Tage vor dem Abruf.
    Momentum ist die Gesamtrendite mit Dividenden vom letzten Handelstag bis 365 Tage vor dem
    Stichtag bis zum letzten Handelstag bis 30 Tage davor, also ohne den letzten Monat (JKP
    `ret_12_1`, Jegadeesh und Titman 1993). Liegt der jeweilige Handelstag mehr als 7 Tage vor
    seinem Zieltag, fehlt die Historie: `None`.
  - **Daten:** Wie bei der Netto-Emission holt der Abruf nur die neuen Tage. `HistoryState`
    bekommt die gespeicherten Kurse der letzten 550 Tage (`stored_prices`, jüngste Version je
    Tag); die Splits für die Netto-Emission kommen daraus, `stored_splits` und
    `get_splits_since` entfallen. Die Kennzahl gehört zu den Marktdaten (`MarketData`,
    `MarketDataV1`), nicht zu Value oder Quality.
  - **Regel im Scoring:** `momentum_rank` ist der Perzentilrang des Momentums (hoch ist gut) über
    alle Titel nach dem Größenfilter. Mit `trap_momentum_rule` setzt das Flag zusätzlich, wer
    Value-Score ≥ `value_trap_value_threshold`, Momentum-Rang ≤ `trap_momentum_max_rank` (0,30)
    und F-Score ≤ `trap_fscore_max` (3) hat. Fehlt Momentum oder F-Score, greift die Regel nicht;
    unter der Branchenregel fehlt der F-Score. Die Regel ist im Profil v1 aus.
  - **Grund:** `value_trap_reason` ist „quality“ (die bisherige Regel, sie hat Vorrang) oder
    „momentum“. Er steht in `scoring.score_result`, im Event (`RankingRowV1`), in der Projektion
    `web.ranking_row`, in Ranking, Score-Verlauf und Vorschau. Ältere Läufe haben keinen Grund,
    ihr Flag gilt als „quality“. Der Tooltip des Badges nennt den Grund. Mail und CSV bleiben
    unverändert.
  - **Durchgehend:** Migration `0026` (D3.4 hat `0025` zuerst gemergt) für `momentum_12_1`
    (`market_data.fundamental_snapshot`, `web.snapshot_row`) und `value_trap_reason`
    (`scoring.score_result`, `web.ranking_row`). Das Titel-Detail zeigt das Momentum, der Editor
    die Regel noch nicht (wie die Branchenregel; F2.5 schaltet sie über das Profil v2 ein).

#### F2.4 Branchenregeln und Abschnitt „Finanzwerte“

- **Voraussetzung:** P2b.2. Seit der Annahme von ADR-0011 (06.11.2026) kommt F2.4 vor F2.1;
  F2.1 nimmt seine neuen Faktoren dann in die Ausschlussliste auf.
- **Präfixe** (Yahoo-`industry`, Ergänzungen bei der Annahme): „Banks“, „Insurance“,
  „Capital Markets“, „Real Estate“ und „REIT“ (Yahoo nennt REITs „REIT - …“).
- **Test:**
  - Profil (`services/scoring/tests/test_profile.py`): `industry_rules` (aus), `industry_prefixes`,
    `cost_of_capital` (0,08) und `terminal_growth` (0,02) mit Grenzen, r > g, keine leeren
    Präfixe; gespeicherte Profile ohne die Felder bekommen die Standardwerte; Abbildung auf
    `ScoringConfig` und zurück.
  - Scoring (`test_scoring.py`): Präfixe je Branche, darunter Deutsche Börse und DWS nicht. Bei
    einem Versicherer werden die ausgeschlossenen Faktoren nicht gerankt, KBV, Shareholder Yield
    und Gewinnstabilität schon; ohne Quality-Score kein Composite. Für alle anderen Titel ändern
    sich die Ränge der ausgeschlossenen Faktoren nur, weil der Versicherer aus dem Querschnitt
    fällt; die übrigen Ränge bleiben gleich. Abgeschaltet ändert sich nichts.
  - Replay-Woche vom 30.10.2026 (`tests/test_industry_rules.py`): Die Regel trifft genau die elf
    Titel aus der Vorprüfung (sechs Banken und Versicherer, flatexDEGIRO, vier Immobilienwerte),
    abgeschaltet reproduziert sie die gespeicherten Scores. Die Belege zum Immobilien-EBIT stehen
    im [Bericht der Vorprüfung](../research/adr-0011-vorpruefung/bericht.md); gespeicherte
    `statement_value`-Zeilen von der NAS gibt es noch nicht.
  - Contract: `RankingRowV1.industry_rule`, fehlt bei älteren Events und gilt dann als nicht
    gesetzt.
  - Mail (`tests/test_reporting.py`, Handler-Test): Abschnitt „Finanzwerte“ mit KBV, KGV, ROE
    und gerechtfertigtem KBV, gerechnet mit r und g aus den Parametern des Laufs; ohne Gewinn kein
    ROE; ohne betroffene Titel kein Abschnitt. Die Golden-Files der Mail bleiben byte-gleich.
- **Implementierung:**
  - `ProfileParamsV1` (`va_contracts.profile`): die vier Parameter, `DEFAULT_INDUSTRY_PREFIXES`.
  - `va_scoring.domain.scoring`: `INDUSTRY_RULE_EXCLUDED`, `industry_rule_applies`, die Felder in
    `ScoringConfig`. `score()` entfernt die ausgeschlossenen Kennzahlen vor dem Ranking und gibt
    die Spalte `industry_rule` aus.
  - `RankingRowV1.industry_rule` (additiv), Golden-Schemas, OpenAPI-Snapshot und TS-Client.
  - notification: `build_report(cost_of_capital=, terminal_growth=)`, ROE = KBV / KGV (nur mit
    positiven Werten), Abschnitt im Template vor „Methodik“.
  - Keine Migration: Die Einstufung folgt aus Branche und Profil-Version, beide sind gespeichert.
- **Review:** Es wird kein Rang innerhalb einer Branche berechnet.

#### F2.5 Standardprofil v2 aktivieren

- **Voraussetzung:** F2.1 bis F2.4. Dazu ein echter Abruf mit dem Code ab F2.3: Die
  gespeicherten Wochen haben weder F-Score, Accruals, Netto-Emission noch Momentum. Geplant war
  ein Abruf auf der NAS (26.11.2026). Seit 09.12.2026 reicht ein Abruf auf dem Entwicklungsrechner
  (`make local-up`/`local-run`, Export mit `python -m src.regression --export`), denn Code und
  Quellen sind dieselben. Die Datei kommt unter `tests/fixtures/replay/`.
- **Test:**
  - Die Version 2 des Profils „Standard“ enthält die Werte aus ADR-0011.
  - Ein Rescore mit v1 reproduziert das alte Ranking.
  - Die Golden-Files werden bewusst aktualisiert: neues Ranking, Abschnitt „Finanzwerte“, die
    Spalte „Abdeckung“ (vorhandene Faktoren x/y je Titel) und der Footer „Standard v2“.
- **Implementierung:** Seed-Migration für v2 (seit 07.12.2026 ohne Aktivierung), dazu die Spalte
  „Abdeckung“ im Report.
- **Review:** Die Top- und Flop-Listen von v1 und v2 werden auf einem echten Snapshot verglichen und
  die Unterschiede in der Abnahme begründet.
- **Doku:** Den Methodik-Abschnitt in CLAUDE.md auf den neuen Ist-Stand umschreiben.
- **NAS (du):** v2 wirkt ab dem nächsten Lauf, nachdem du es im UI aktiviert hast. Rollback heißt:
  v1 aktivieren.
- **Zuschnitt (02.12.2026):** F2.5 wird auf einem Branch vorbereitet. Gemergt wird erst nach dem
  Vergleich auf dem NAS-Export und deiner Abnahme.
  - **F2.5a, ohne Daten von der NAS:** die Parameter von v2, die Seed-Migration, die Replay-Regression
    mit der Konfiguration des Laufs und die Spalte „Abdeckung“.
  - **F2.5b, mit einem echten Abruf:** Fixture, E2E-Test, Golden-Mail mit v2, frische Datenbanken
    mit v2, der Vergleich v1/v2 und CLAUDE.md. Auf den gespeicherten Wochen gäbe v2 keinem Titel einen
    Composite: Es fehlen F-Score, Accruals und CFO/Bilanzsumme, damit liegen höchstens 2 von 5
    Quality-Faktoren vor, nötig sind 3.
- **F2.5a vorgezogen gemergt (07.12.2026, Entscheidung des Users):** F2.5a kommt vor F2.5b auf
  main. Damit der Merge das Ranking nicht ändert, legt die Seed-Migration v2 nur an und aktiviert
  nichts. v2 schaltest du nach dem Vergleich v1/v2 im UI ein. Die Wochenmail bekommt mit dem Merge
  schon die Spalte „Abdeckung“, noch mit v1.
- **Festgelegt für F2.5a (02.12.2026):**
  - **Parameter von v2:** `standard_v2()` in `va_scoring.domain.profile` setzt auf eine gespeicherte
    Version die Faktoren und Schalter aus ADR-0011: Value `ev_ebit`, `p_fcf`, `net_share_issuance`,
    Quality `roic`, `fcf_margin`, `f_score`, `operating_accruals`, `cfo_assets`, dazu
    `industry_rules` und `trap_momentum_rule` an. Gewichte, Schwellen und alle anderen Parameter
    bleiben wie in der Vorlage.
  - **Seed-Migration** `0037` (mit der Depot-Session abgestimmt, bleibt reserviert): Gibt es das Profil
    „Standard“, bekommt es die nächste Version mit diesen Werten. Vorlage ist die aktive Version von
    „Standard“, sonst seine neueste. Die neue Version nennt die Vorlage als `parent_version` und
    trägt den Kommentar „ADR-0011 (F2.5)“. Aktiviert wird nichts (seit 07.12.2026, vorher: v2, wenn
    „Standard“ aktiv war); die aktive Version bleibt aktiv. Ohne „Standard“ tut die Migration
    nichts. In einer bestehenden Installation heißt das: v1 bleibt aktiv, v2 steht daneben. Die Migration
    schreibt die Werte als Literal, damit sie nicht vom späteren Code abhängt. Ein DB-Test hält sie
    gleich mit `standard_v2()`. Beim Merge kommt ihre `down_revision` auf den dann aktuellen Kopf
    von main (Stand 08.12.2026: `0043`, davor `0038` bis `0042` aus Track D). Die Nummer bleibt
    `0037`.
    `tests/test_migrate.py` prüft, dass die Kette genau einen Kopf hat.
  - **Replay-Regression:** `make regression` und der Fixture-Test spielen jeden Lauf mit seiner
    gespeicherten Konfiguration nach, bisher mit der aus den Settings. Sonst meldete `make
    regression` auf der NAS nach dem ersten Lauf mit v2 jede neue Woche als Abweichung, und das
    Runbook verlangt Exit 0 vor `make up`. Felder, die es beim Lauf noch nicht gab, bekommen ihren
    Standardwert, und der ist bei allen Regeln aus ADR-0011 „aus“. Ohne gespeicherte
    Konfiguration (Import) bleibt es bei den Settings.
  - **Abdeckung:** notification zählt je Titel die aktiven Faktoren mit Rang und teilt durch die
    Zahl der aktiven Faktoren des Laufs (aus den Profil-Parametern im Event). Die Mail bekommt in
    Top und Flop die Spalte „Abdeckung“ (etwa „7/9“). Die CSV bekommt nach `quality_score` zwei
    Zahlenspalten `factors_present` und `factors_active`, denn Excel liest „7/9“ als Datum. Die
    Golden-Files werden dafür bewusst erneuert, noch mit v1.
- **Festgelegt für F2.5b (09.12.2026):**
  - **Abruf:** lokal am 09.12.2026, Fixture `tests/fixtures/replay/2026-12-09_scoring-run-1.json`.
    Er fand zwei Fehler in den Daten, beide in F2.5b behoben:
    - Yahoo liefert „Total Revenue“ nicht mehr, nur „Operating Revenue“. Ohne Fix fehlten
      Umsatz, Margen und F-Score bei allen 90 Titeln, auch mit v1. `FIELD_MAP["revenue"]` kennt
      die neue Zeile, „Total Revenue“ behält den Vorrang. Einzeln auch auf
      `feat/fix-umsatz-operating-revenue`.
    - Die Aktienzahlen von Yahoo sind bei 61 von 90 Titeln älter als 120 Tage. Die
      Netto-Emission fehlte deshalb meist, v2 hätte nur 65 Titel bewertet. Entscheidung des Users:
      Rückfall auf die Bilanz (`net_share_issuance_from_years`), Aktienzahl am letzten
      Geschäftsjahresende gegen das Vorjahr, Stichtage 330 bis 400 Tage auseinander, kein Wert
      bei einem Split dazwischen. Danach 89 von 90 Titeln, ohne Migration.
  - **Neue Installation:** `ScoringRepository.ensure_profile(successors=)` legt nach v1 aus den
    ENV-Werten v2 an (`standard_v2()` auf v1, `parent_version` 1, Kommentar wie die Migration)
    und aktiviert die neueste. `PostgresScoringStore.ensure_default_profile` übergibt v2. Eine
    bestehende Installation bekommt v2 weiter über `0037` und schaltet es im UI ein.
  - **Tests:** Erwartungen mit v2 rechnet `standard_v2_config()` (`src.regression.replay`) aus,
    für den E2E-Test (`E2E_FIXTURE` auf der neuen Fixture, Mail „Standard v2“), den DB-Test einer
    neuen Installation, den Golden-Master und den Vergleich. Tests, die Profil-Befehle auf v1
    prüfen, legen eine Installation von vorher an (`seed_standard_v1`). Die NATS-Tests laufen
    mit der neuen Fixture.
  - **Golden-Mail:** Die acht ausgedachten Titel bekommen Branche, Netto-Emission, F-Score,
    Accruals, CFO/Bilanzsumme und Momentum. LEV.DE steht als Immobilienwert unter der
    Branchenregel im Abschnitt „Finanzwerte“, LOSS.DE hat ohne positive Multiples keinen
    Value-Score. Bewertet werden 5 statt 7 Titel.
  - **Mail nach dem Profil des Laufs:** Die Top-Tabelle zeigt die aktiven Faktoren statt fest
    der von v1, „Methodik (kurz)“ nennt sie mit ihrer Richtung und die Regel mit Momentum, wenn sie
    an ist. Vorher hätte eine Mail mit v2 die Methodik von v1 beschrieben. Namen und Formate
    stehen in `va_notification.domain.factors` (Reihenfolge der Kataloge von scoring, ein Test
    hält ihn vollständig), die Faktoren kommen aus `event.params`. Das ändert auch die Mail mit v1:
    Ihre Top-Tabelle zeigt dann Shareholder Yield, operative Marge und Gewinnstabilität statt der
    Dividendenrendite. Die Bottom-Tabelle bleibt.
  - **CSV:** Nach `earnings_stability` kommen `net_share_issuance`, `f_score`,
    `operating_accruals`, `cfo_assets` und `momentum_12_1`. Sonst wären die Faktoren von v2 in der
    CSV nicht nachvollziehbar. Neue Spalten sind für die Replay-Regression keine Abweichung.
  - **Vergleich:** [Bericht](../research/f2-5-vergleich/bericht.md) mit Skript. 72 statt 88 Titel
    mit Composite, 9 gemeinsame in den Top 20, Rangkorrelation 0,67, kein Value-Trap-Flag in v2.
- **Abgenommen (User, 09.12.2026):** der Vergleich und damit „Standard“ v2. Auf der NAS ist es
  eine Erstinstallation (14.12.2026), dort rechnet schon der erste Lauf mit v2. Eine bestehende
  Installation schaltet v2 nach `make pull` und `make up` im UI ein, nicht per Migration.

#### F3.1 Ertragskraftwert und implizites Wachstum

- **Voraussetzung:** P1.5, P2b.2.
- **Test:** Die reinen Funktionen werden an Hand-Beispielen geprüft:
  - EPV aus dem Mittelwert der verfügbaren EBIT-Jahre, der effektiven Steuerquote und der
    Nettoverschuldung
  - Preis/EPV
  - Reverse DCF per Bisektion. Bei negativem FCF oder ohne Lösung zwischen −20 % und +40 % gibt es
    kein Ergebnis.
  - Sensitivität bei ±1 Prozentpunkt Kapitalkosten
  - DB-Test: Die Anker je Lauf landen in `scoring.anchor_value` (Long-Format: `scoring_run_id`,
    `instrument_id`, `anchor`, `value`).
- **Implementierung:**
  - `va_scoring.domain.anchors` mit den Profil-Parametern `cost_of_capital` (0,08),
    `terminal_growth` (0,02) und `dcf_years` (10).
  - Die CSV bekommt die Spalten `price_to_epv` und `implied_fcf_growth`. Die Golden-CSV wird
    bewusst aktualisiert.
  - Für Finanzwerte gibt es keine EPV-Anker, dort gilt das gerechtfertigte P/B aus F2.4.
- **Review:** Die Werte von drei bekannten Titeln sind plausibilisiert.
- **Festgelegt vor der Umsetzung (27.11.2026):**
  - **Datenfluss:** scoring liest nicht aus `market_data` (ADR-0003). market-data schickt deshalb
    `nopat_normalized` im Snapshot mit (`ValueMetrics`, `ValueMetricsV1`, Handelswährung): den
    Mittelwert der jüngsten EBIT-Jahre (dieselbe Regel wie die Gewinnstabilität: bis zu fünf, davon
    mindestens vier) mal (1 − effektive Steuerquote des jüngsten Jahres, wie beim ROIC), mal dem
    Wechselkurs. Alles andere steht schon im Snapshot: Nettoverschuldung = `enterprise_value` −
    `market_cap`, FCF = `market_cap` / `p_fcf`, `shares_outstanding`.
  - **EPV:** EPV (Eigenkapital) = `nopat_normalized` / r − Nettoverschuldung, `epv_per_share` =
    EPV / `shares_outstanding`, `price_to_epv` = `market_cap` / EPV, nur bei positivem EPV.
  - **Reverse DCF auf den Börsenwert:** Gesucht ist g, bei dem der heutige FCF mit g über
    `dcf_years` Jahre und danach mit `terminal_growth` wächst und, mit r abgezinst, den Börsenwert
    ergibt (Gordon-Endwert). Bisektion zwischen −20 % und +40 %; ohne positiven FCF, ohne Lösung im
    Intervall oder bei r ≤ g gibt es kein Ergebnis.
  - **Sensitivität:** dieselben Anker bei r − 1 und r + 1 Prozentpunkt (`*_r_low`, `*_r_high`).
  - **Finanzwerte:** Titel, deren Branche unter `industry_prefixes` fällt, bekommen keine Anker,
    auch wenn `industry_rules` aus ist. Die Einstufung hängt nicht am Ranking.
  - **Wo:** `va_scoring.domain.anchors` (reine Funktionen und `add_anchors`). Der Handler rechnet
    die Anker nach `score()`, sie gehen nicht in den Composite ein. `RankingRowV1.anchors`
    (additiv, Schlüssel aus `ANCHOR_KEYS`) trägt sie zu notification. Die CSV bekommt
    `price_to_epv` und `implied_fcf_growth` vor `errors`; die Mail bleibt gleich. Golden-CSV und
    Replay-Fixtures werden bewusst erneuert.
  - **Speicher:** `scoring.anchor_value` (nur Werte, die es gibt), dazu die Spalte
    `nopat_normalized` in `market_data.fundamental_snapshot`, eine Migration (`0029`; D4.1 und D4.2
    haben `0027` und `0028` zuerst gemergt).
  - **Profil:** neuer Parameter `dcf_years` (10, 1 bis 30). Titel-Detail und Projektion kommen
    mit F3.2.
  - **Replay-Regression:** Neue Spalten in der CSV zählen nicht als Abweichung, solange die alten
    Spalten in ihrer Reihenfolge bleiben und gleiche Werte haben. Sonst meldete `make regression`
    auf der NAS jede gespeicherte Woche, und das Runbook verlangt Exit 0 vor `make up`.
- **Plausibilisiert (27.11.2026)** mit den Golden-Kennzahlen echter Titel (r 8 %, g 2 %, 10
  Jahre): SAP kostet das 3,8-Fache seiner Ertragskraft ohne Wachstum, der Kurs unterstellt rund
  8 % FCF-Wachstum (bei r ± 1 Punkt 5,6 bis 10,4 %); Qiagen 2,5-fach und 5 %; Zalando 2,7-fach,
  aber −10 %, denn die FCF-Rendite ist hoch; Lufthansa nur 0,63-fach, ohne positiven FCF kein
  implizites Wachstum. Allianz, Deutsche Bank und Vonovia bekommen als Finanz- und Immobilienwerte
  keine Anker.

#### F3.2 Titel-Detail: Anker, Wertlinie und Renditezerlegung

- **Voraussetzung:** P3.2, P3.7, F1.2 bis F1.4, F3.1.
- **Test:**
  - API-Tests: Die Wertlinie ist Gewinn bzw. FCF je Aktie mal dem Median-Multiple der eigenen
    Historie, bei Finanzwerten der Buchwert je Aktie. Bei der Renditezerlegung ergibt die Summe der
    Teile die Gesamtrendite, bis auf Rundung.
  - Bei zu kurzer Historie bleibt die Linie leer, statt geschätzt zu werden.
  - Komponententest der Ansicht mit Chart und Sensitivität der Anker.
- **Implementierung:** Endpunkt `GET /api/v1/instruments/{id}/anchors` und Chart im Titel-Detail.
- **Review:** Das UI zeigt an, wie viele Jahre die Wertlinie abdeckt.
- **Zuschnitt (27.11.2026):** F3.2 kommt in zwei Teilen.
  - **F3.2a Anker im Titel-Detail (jetzt):** Die Anker aus F3.1 samt Sensitivität. Sie liegen schon
    in `scoring.anchor_value` und im Event. Es fehlen eine Projektion und die Anzeige.
  - **F3.2b Wertlinie und Renditezerlegung (später):** Sie brauchen je Geschäftsjahr Gewinn, FCF,
    Buchwert und Aktienanzahl sowie den Kurs zum Stichtag. Das web-api darf diese Daten nur aus
    Projektionen lesen, das Snapshot-Event trägt sie heute nicht. Yahoo liefert vier Jahre, eine
    Linie mit vier Punkten trägt wenig. Sinnvoll wird sie mit der Historie, die auf der NAS
    entsteht. Der Endpunkt `/anchors` kommt mit F3.2b.
- **Festgelegt für F3.2a (27.11.2026):**
  - **Projektion** `web.ranking_anchor` (je Bewertungslauf und Titel die Anker als JSON, wie
    `web.ranking_factor`, nur Titel mit mindestens einem Anker), aus `RankingRowV1.anchors`;
    der Backfill füllt sie aus `scoring.anchor_value`. Eine Migration (Nummer mit der
    Depot-Session abstimmen, Stand `0030`).
  - **API:** `Instrument.anchors` (additiv, wie `factor_ranks`): die sieben Anker des jüngsten
    Bewertungslaufs, leer ohne Anker. Beide Lesewege.
  - **UI:** ein Abschnitt „Fundamentale Anker“ im Titel-Detail: Ertragskraftwert je Aktie neben
    dem Kurs, Preis/EPV und implizites FCF-Wachstum, dazu eine kleine Tabelle mit r − 1, r und
    r + 1 Prozentpunkt. Kapitalkosten, Endwachstum und Jahre kommen aus den Parametern des
    jüngsten Laufs. Ohne Anker nennt der Abschnitt den Grund: Finanzwert (Branche unter
    `industry_prefixes`) oder fehlende Daten. Die Seite wird nachgeladen, das Start-Bundle
    wächst nicht.
- **Festgelegt für F3.2b (04.12.2026):** F3.2b kommt jetzt, nicht erst mit der Historie von der
  NAS. Die Linie wächst dort ohnehin nur um ein Geschäftsjahr pro Jahr, und sie rechnet von Anfang
  an mit allem, was market-data gespeichert hat, nicht nur mit den vier Jahren von Yahoo.
  - **Datenweg: Request/Reply bei market-data** (`rpc.va.marketdata.value_history`, wie die
    Wertpapiersuche seit D2.1). market-data rechnet die Wertlinie eines Titels erst, wenn jemand
    das Titel-Detail öffnet, aus seinen eigenen Tabellen: Abschlüsse in der jüngsten Version jedes
    Postens über alle gespeicherten Geschäftsjahre, gelesen über die `FIELD_MAP`, Kurse ab dem
    ältesten Geschäftsjahr, je Tag die jüngste Version, und `statement_fx` aus dem jüngsten Abruf,
    der ihn kannte. Nichts davon wird gespeichert, die Rechnung dauert Millisekunden.
    - **Warum nicht im Snapshot-Event mit Projektion**, wie ADR-0011 es unter den Folgen erwartet:
      Gemessen sind es gut 5 kB je Titel, mit 11 Geschäftsjahren 11 kB. Für 90 Titel und die
      Abdeckung der Depots wüchse das Event über die 1 MB, die NATS je Nachricht erlaubt. Die
      Outbox löscht nie, sie würde jede Woche um dieselben Jahre wachsen. Die Projektion hätte
      Daten verdoppelt, die market-data ohnehin hat. ADR-0003 bleibt gewahrt: Das web-api liest
      kein fremdes Schema, es fragt den Besitzer.
  - **Je Geschäftsjahr:** Schlusskurs am letzten Handelstag bis zum Stichtag, höchstens 7 Tage
    davor, sonst ohne Kurs. Aktienanzahl aus der Bilanz (`shares_issued`), mit den Splits nach dem
    Stichtag auf den heutigen Stand umgerechnet, denn Yahoo bereinigt die Kurse um Splits, die
    Bilanz nicht. Gewinn (`net_income`), FCF (`fcf`) und Buchwert (`total_equity`) je Aktie, mit
    dem jüngsten `statement_fx` in die Handelswährung umgerechnet. Dieser Faktor gilt für alle
    Jahre, eine Kurshistorie der Währungen gibt es nicht. Bei DAX und MDAX berichten fast alle in
    Euro.
  - **Wertlinie:** je Basis (Gewinn, FCF, Buchwert) das Multiple Kurs durch Basis je Aktie in jedem
    Jahr mit Kurs und positiver Basis. Mit mindestens 3 solchen Jahren ist der Median das Multiple
    der Linie, ihr Wert je Jahr ist Median mal Basis je Aktie (nur bei positiver Basis). Mit weniger
    Jahren bleibt die Linie leer. market-data rechnet alle drei Linien. Das UI zeigt Gewinn und FCF,
    bei Finanzwerten (Branche unter `industry_prefixes`) nur den Buchwert.
  - **Renditezerlegung:** vom ältesten bis zum jüngsten Geschäftsjahr mit Kurs, positivem Gewinn und
    Aktienanzahl, mindestens ein Jahr auseinander. Gesamtrendite mit Dividenden wie beim Momentum
    (`total_return`). In Logarithmen ist sie genau die Summe aus Ausschüttungen (ln Gesamtrendite −
    ln Kursrendite), Gewinnwachstum (ln Gewinn), Aktienanzahl (− ln Aktienanzahl) und
    Bewertungsänderung (ln KGV). Jeder Teil wird auf ein Jahr gerechnet und mit demselben Faktor
    auf die geometrische Rendite p. a. skaliert. So ergeben die Teile die Gesamtrendite p. a., bis
    auf Rundung. Ohne positiven Gewinn an beiden Enden gibt es keine Zerlegung.
  - **Kursverlauf:** je Monat der letzte Handelstag ab dem ältesten Geschäftsjahr der Linie, für
    das Diagramm.
  - **API:** `GET /api/v1/instruments/{symbol}/value-history` gibt `ValueHistoryV1` zurück (aus
    `va_contracts.value_history`), leer ohne Jahresabschluss, 404 für einen Titel, den market-data
    nicht kennt, 503 ohne NATS oder ohne market-data. Keine Migration, keine Projektion. Die Anker
    (F3.2a) kommen weiter mit dem Titel, der in F3.2a geplante Endpunkt `/anchors` entfällt.
  - **UI:** Abschnitt „Wertlinie“ im Titel-Detail. Ein Liniendiagramm als Inline-SVG, ohne
    Bibliothek: Monatskurse gegen die Wertlinie(n). Darunter, wie viele Geschäftsjahre die Linie
    abdeckt, mit welchem Median-Multiple, und die Renditezerlegung als kleine Tabelle. Bei zu kurzer
    Historie nennt der Abschnitt den Grund. Die Seite lädt die Wertlinie mit einer eigenen Anfrage:
    Antwortet market-data nicht, meldet nur dieser Abschnitt den Fehler. Der Baustein kommt zuerst
    in den Styleguide.
  - **Offen auf der NAS:** prüfen, ob Yahoo die Aktienanzahl der Bilanz wirklich unbereinigt
    liefert. Ein Titel mit Split seit dem ältesten Geschäftsjahr zeigt das als Sprung in der Linie.

### Track G – Gestaltung des UI

Grundlage sind die [Spec](ui-neugestaltung.md) und die [Designvorlage](../design/vorlage.html),
beide abgenommen am 06.11.2026. Zyklus und Definition of Done gelten unverändert, ab G1 läuft
zusätzlich `make local-e2e`. G4 bis G7 laufen nach G2 in getrennten Worktrees. Was mehrere von
ihnen brauchen (Muster-Klassen, Tabellen, Formularfelder), legt deshalb schon G1 an.

#### G1 Fundament und Hülle

- **Voraussetzung:** Spec und G0 abgenommen, Ergänzung des Styleguides `676ae81`.
- **Test:**
  - `tests/test_frontend_styles.py` (Test 6 der Spec): Kein Farbliteral (`#…`, `rgb(`, `hsl(`,
    Farbnamen) in `frontend/src/**/*.scss` außer in `_paper.scss` und dem weißen Hintergrund der
    Mail-Vorschau. In `_paper.scss` ist jeder Wert ein Grauton (Kanäle höchstens 16 auseinander),
    und jede Rolle der Palette hat einen hellen und einen dunklen Wert.
  - Bausteine (`ui.spec.ts`): `app-icon` zeichnet das SVG aus der festen Liste, mit
    `aria-hidden`, in zwei Größen, Drehung nur auf Wunsch. `app-section` setzt den Titel und hat
    Platz für ⓘ und Aktionen. `app-state` zeigt den Ladebalken erst nach 300 ms, einen Fehler mit
    `role="alert"` und den leeren Zustand mit Icon, Satz und nächstem Schritt.
  - App-Hülle (`app.spec.ts`): Navigation mit Icons und „Läufe“, der aktive Eintrag mit
    `aria-current`, Tooltips an den Einträgen, der Offline-Chip mit Icon und Tooltip, die
    Fußzeile mit Hinweis und Version aus `GET /api/v1/health` (ohne Antwort ohne Version), der
    Titel „Läufe · Value-Analyzer“ und die Standardwerte der Tooltips.
- **Implementierung:**
  - `src/styles/_paper.scss`: Palette mit `light-dark()` über `mat.theme-overrides`, Overrides
    für Karte, Dialog, Menü, Tooltip und Tabelle (ohne Schatten, Haarlinien, Linie in Tinte unter
    dem Tabellenkopf). Serifen für Überschriften über `brand-family`.
  - Neue Tokens, `breakpoints.$compact`, Fokusring, Links in Tinte. Muster-Klassen für G4 bis G7:
    `.num`, `.card-grid`, `.stat-grid`, `.sticky-bar`, `.badge--muted`. `.badge` und `.notice`
    nehmen die Stufen der Palette.
  - `MAT_TOOLTIP_DEFAULT_OPTIONS` in `app.config.ts`. Formularfelder mit Rand
    (`FORM_FIELD_DEFAULTS`) nehmen die Ansichten mit Feldern in ihre `providers`: In
    `app.config.ts` holte der Import Formularfeld und Angular Forms ins Start-Bundle (587 statt
    453 kB).
  - `app-icon`, `app-section` und `app-state` unter `shared/ui/`.
  - App-Hülle: Marke, Navigation mit Icons (unter `$compact` nur Icons), Offline-Chip, Fußzeile,
    Inhalt höchstens `--va-content-max` breit. „Läufe“ statt „Runs“, auch im Titel des Tabs.
  - Die Meldungen in `api-error.ts` nennen den Server statt „das web-api“.
  - Styleguide: Farben, Typografie, Tokens, Icons und die neuen Bausteine.
- **Nicht in G1:** das Icon „Begriffe“ und das Glossar (G2), der Umbau der Seiten (G4 bis G7). Die
  Seiten bekommen mit G1 nur das neue Theme.
- **Review:** hell und dunkel bei 1366 px und 375 px angesehen, Start-Bundle unter 500 kB.
- **NAS (du):** nichts Eigenes, es kommt mit dem Image `va-frontend`.

#### G2 Begriffe und Tooltips

- **Voraussetzung:** G1.
- **Test:**
  - Glossar (Test 3 der Spec): Jeder Faktor-Schlüssel des erzeugten Clients hat einen Eintrag und
    ist einem Feld der Ranking-Zeilen zugeordnet. Jeder Run-Status, jede Lauf-Art und jeder Sektor
    aus den Fixtures hat einen Text. Kein Tooltip ist leer oder länger als 200 Zeichen. Texte mit
    Werten aus dem Profil setzen die Werte ein und kommen ohne sie allgemein aus.
  - `GlossaryStore`: Faktortexte aus `GET /api/v1/scoring/factors` mit Richtung und Rolle im
    Score; antwortet die API nicht, zeigen Faktoren nur ihr Label.
  - Pipes `sector`, `runKind`, `duration` und `indexSource`.
  - Bausteine: `app-term` (Tooltip aus dem Glossar, fokussierbar, ohne Text kein Tooltip) und
    `app-info-tip` (Icon-Button mit `aria-label` und Tooltip).
  - Gerüst der Tests 1 und 2 (`testing/tooltips.ts`): Bedienelemente ohne Tooltip und Kürzel
    ohne Erklärung finden. Angewandt auf App-Hülle und Begriffe-Seite, die Ansichten folgen mit
    G4 bis G7.
  - Seite „Begriffe“: Gruppen, Anker je Begriff, Suche, „So entsteht das Ranking“, erreichbar über
    das Icon in der App-Leiste.
  - scoring: `FACTOR_INFO` mit Umlauten und den Texten des Katalogs, Label wie im UI.
- **Implementierung:** `shared/glossary/` (`GLOSSARY`, `CONTROLS`, `FIELD_FACTOR`,
  `GlossaryStore`), `shared/ui/term.ts`, `shared/ui/info-tip.ts`, Ansicht `glossary/` mit Route
  `/glossary` und Ankersprung im Router, Icon „Begriffe“ in der App-Leiste, Pipes in `format.ts`,
  `.term` in `_patterns.scss`, Styleguide.
- **Review:** Tooltips mit Maus und Tastatur, Start-Bundle unter 500 kB.
- **NAS (du):** nichts Eigenes.

#### G3 API-Ergänzungen (additiv)

- **Voraussetzung:** Entscheidung E5 (06.11.2026). Unabhängig von G1 und G2.
- **Ziel:** Tooltips nennen die Werte des Profils, das Titel-Detail zeigt „Rang 1 von N“ und je
  Faktor das Perzentil.
- **Test:**
  - `params_from_config` (`va_contracts.profile`): die Parameter eines Bewertungslaufs aus
    `scoring.scoring_run.config`, ohne brauchbare Konfiguration `None`.
  - scoring: `scoring.run.completed` trägt die Parameter des Laufs (`params`, optional,
    additiv; Golden-Schema bewusst erneuert).
  - Projektionen (`tests/db/web_api/test_event_manager.py`): Profil und Parameter je
    Bewertungslauf in `web.ranking_profile`, die Perzentile je Titel in `web.ranking_factor`.
    Ohne Profil und Parameter keine Zeile.
  - Lesen aus Tabellen und Projektionen (`test_read_api.py`): `Ranking.profile` (id, Version,
    Name) und `Ranking.params`; `ScorePoint.ranked_count` (Titel mit Rang im selben Lauf);
    `Instrument.factor_ranks` aus dem jüngsten Bewertungslauf außer Rescores, nur die Faktoren
    seines Profils (fehlende Daten als `null`).
  - Backfill (`test_backfill.py`): beide Tabellen für die Historie, ein zweiter Aufruf fügt
    nichts an.
- **Implementierung:**
  - Vertrag `ScoringRunCompletedV1.params: ProfileParamsV1 | None`, gesetzt im Handler von scoring
    aus der `ScoringConfig` des Laufs.
  - Migration `0016` (beim Aufsetzen auf D1.1 von `0015` umbenannt): `web.ranking_profile` und
    `web.ranking_factor`, nur zum Anfügen
    (`protect_table`), Rechte für `va_web` und `va_read`. Neue Tabellen statt neuer Spalten, denn
    die vorhandenen Zeilen lassen sich nicht ändern und der Backfill kann neue Tabellen ganz füllen.
  - Projektionen `ranking_profile` und `ranking_factor`, Backfill aus `scoring.scoring_run`,
    `scoring.profile` und `scoring.factor_score`.
  - `TableReadModel` und `ProjectionReadModel`, Antwortmodelle, OpenAPI-Snapshot, TS-Client.
- **Nicht in G3:** der nächste geplante Lauf. Der Scheduler kennt nur den fälligen Termin; das kommt,
  wenn das UI ihn braucht.
- **Review:** `make api-breaking` grün (nur additive Felder).
- **NAS (du):** nichts Eigenes; die Migration läuft beim Start, der Backfill danach.

#### G4 Ranking

- **Voraussetzung:** G1, G2, G3.
- **Test** (`ranking-page.spec.ts`, Bausteine in `ui.spec.ts`):
  - Metazeile mit Abruf, Profil samt Gewichten, Indexliste und Bewertungslauf als Begriffe.
  - Vier Kennzahlkarten: Bewertet (mit Composite von allen), Spitzenreiter (Link), Value-Traps und
    Ohne Composite als Schalter, die filtern; Filter entfernen.
  - Symbol und Index unter dem Namen, Sektor deutsch, Composite mit Balken, Scores mit Einordnung
    im Tooltip, Hinweise als Badges mit Tooltip (Value-Trap mit den Schwellen des Profils,
    „ohne Composite“, „unter Größenschwelle“ mit der Größenschwelle). Keine eingefärbte Zeile (E6).
  - Spaltenwahl: Standardspalten, weitere Faktoren nach Gruppen, gemerkt im `localStorage`.
  - Älterer Bewertungslauf: Hinweis mit Link zum aktuellen; leer nach Filter: „Filter
    zurücksetzen“.
  - Tests 1 und 2 der Spec.
  - Bausteine `app-score`, `app-stat-card`, `app-column-picker`; `app-term` ohne Tab-Stopp.
- **Implementierung:** Ansicht `ranking/`, Bausteine unter `shared/ui/`, `app-value-trap-badge`
  mit Icon und Schwellen, Tabellen-Blatt mit klebendem Kopf unter der App-Leiste.
- **Review:** hell und dunkel, 375 px, Start-Bundle unter 500 kB.
- **NAS (du):** nichts Eigenes.

#### G5 Titel-Detail

- **Voraussetzung:** G1, G2, G3.
- **Test** (`instrument-page.spec.ts`, `ui.spec.ts`): Stammdaten mit Begriffen und Sektor deutsch,
  ISIN kopieren (CDK-Clipboard, Snackbar), vier Karten aus der neuesten Bewertung (Rang „von N“
  mit Veränderung, Composite mit Gewichten, Value und Quality mit Abdeckung der Faktoren),
  Kennzahlen in drei Karten mit Perzentil je Faktor, „keine Daten“ und „nicht aktiv“,
  unvollständiger Abruf, Sparkline und Verlauf, Value-Trap im Kopf, Tests 1 und 2.
- **Implementierung:** Ansicht `instruments/`, Baustein `app-sparkline`, Muster `.bar`.
- **Review:** hell und dunkel, 375 px. **NAS (du):** nichts Eigenes.

#### G6 Läufe und Lauf-Detail

- **Voraussetzung:** G1, G2.
- **Test** (`runs-page.spec.ts`, `run-detail-page.spec.ts`, `ui.spec.ts`):
  - Liste mit Gestartet, Dauer, Status, Bewertet und Art (deutsch), Badges „Probelauf“ und „neu
    abgerufen“, ohne Spalte Exit-Code; leer mit dem nächsten Schritt.
  - Karte „Letzter Lauf“: neuester abgeschlossener Lauf mit Zählern und Link zu seinem Ranking.
  - Start über den Dialog (E3): „verschicken“ ist Standard, „Probelauf“ und „Daten neu abrufen“
    ändern den Body; 409 und 503 bleiben im Dialog, Erfolg schließt ihn mit Rückmeldung.
  - Start gesperrt, solange ein Lauf läuft (`disabledInteractive`, Tooltip nennt ihn).
  - Fortschritt aus dem LiveStore, Tooltip mit dem letzten Titel, ohne Nachladen der Liste.
  - Lauf-Detail: „Lauf #n“ mit Status und Badge im Kopf, Überblick, erste Fehlerzeile als
    Alarm, Exit-Code, Version und volle Meldung unter „Technische Details“ (geschlossen), Mail mit
    Betreff im iframe.
  - `app-run-status` mit Icon und Tooltip aus dem Glossar, Fortschritt als Balken mit Tooltip
    statt `title`; `app-notice` mit Icon. Tests 1 und 2 der Spec.
- **Implementierung:** Ansichten `runs/`, Dialog `start-run-dialog.ts`, Texte `run-text.ts`,
  Bausteine `app-run-status` und `app-notice` erweitert, Theme für `mat-expansion-panel`. Wörtlich
  zitierter Text (`[data-verbatim]`, der Betreff) zählt in Test 2 nicht als Beschriftung.
- **Review:** hell und dunkel, 375 px, Start-Bundle unter 500 kB.
- **NAS (du):** nichts Eigenes.

#### G7 Profile und Editor

- **Voraussetzung:** G1, G2.
- **Test** (`profiles-page.spec.ts`, `profile-editor-page.spec.ts`, E2E `ui.spec.ts`):
  - Profilliste: Einleitung, je Profil eine Karte mit „aktiv: Version n“, „neueste: Version m,
    nicht aktiv“ nur bei Abweichung (Tooltip), angelegt am, „Bearbeiten“; leer und Fehler.
  - Editor: Gewichtung als Schieberegler in Prozent, Größenschwelle in Mio. €, Mindestabdeckung in
    Prozent; das Modell und der Body bleiben bei 0 bis 1 und Euro.
  - Selten geänderte Felder unter „Erweitert“ (geschlossen).
  - Feldfehler in der Einheit des Felds („Wert zwischen 0 und 100 %.“), ohne Vorschau.
  - Vorschau mit drei Badges (neu, nicht mehr, Value-Trap) und Namen im Tooltip, Δ als Pfeil mit
    Tooltip.
  - Speichern-Leiste: klebt erst nach einer Änderung, „Verwerfen“ zurück zur Grundlage, Speichern
    gesperrt mit Grund im Tooltip (ungültig, Regel, unverändert), sonst „Legt Version n an“.
  - Speichern, Konflikt mit „Neu laden“, Aktivieren wie bisher. Tests 1 und 2 der Spec.
- **Implementierung:** Ansichten `profiles/` mit `mat-slider`, `mat-expansion-panel`, Karten aus
  `app-section`; die Vorschau klebt rechts und scrollt in sich, wenn sie höher als das Fenster
  ist. Der Browser-Test setzt die Gewichtung in Prozent.
- **Review:** hell und dunkel, 375 px, Tastatur am Schieberegler.
- **NAS (du):** nichts Eigenes.

#### G8 Abschluss

- **Voraussetzung:** G4 bis G7.
- **Test:**
  - Browser (`frontend/e2e/design.spec.ts`): Tooltip auf „EV/EBIT“ bei Hover und nach Tab, die
    Seite „Begriffe“ über die App-Leiste, axe (`@axe-core/playwright`, devDependency) auf jeder
    Route hell und dunkel ohne „serious“ und „critical“, die Mail im iframe ausgenommen; die
    Konsole bleibt leer.
  - Vitest: `headersWithoutScope` in den Tests der Ansichten mit Tabelle.
- **Implementierung:** `scope="col"` an allen Spaltenköpfen; Doku in `frontend.md` und im
  Styleguide (Checkliste).
- **Review des Ganzen:** `make ui-check`, `make check`, `make test-db`; E2E in der CI;
  Screenshots hell und dunkel bei 1366 × 768 und 375 px für die Abnahme; Start-Bundle 489 kB.
- **NAS (du):** nichts Eigenes; mit dem nächsten Deployment kommen alle G-Pakete zusammen.

#### G9 Start-Bundle entlasten

- **Anlass:** 498,47 von 500 kB (04.12.2026, nach F3.2b und D7.6b). Das nächste Paket mit einer
  Zeile in der Hülle hätte den Build gebrochen.
- **Befund:** Rund 100 kB des Start-Bundles sind Tooltip, Overlay und A11y. Sie kommen nur über
  `MAT_TOOLTIP_DEFAULT_OPTIONS` in `app.config.ts` und `matTooltip` in der App-Leiste. esbuild teilt
  nach Dateien: Wer nur den Token importiert, holt die ganze Datei des Tooltips mit dem Overlay ins
  Start-Bundle. Der Rest ist Angular selbst (Core, Common, Router) und die Anmeldung.
- **Vorgehen:**
  - Die App-Leiste und `main` mit dem Router-Outlet laden nach dem Start
    (`@defer (on immediate)`). Der Platzhalter ist die leere Leiste in derselben Höhe, die
    Fußzeile bleibt.
  - `ShellScope` (`src/app/shell-scope.ts`, lädt mit der Leiste) umschließt beide. Er stellt
    `MAT_TOOLTIP_DEFAULT_OPTIONS` bereit, dazu `MatDialog` und `Dialog` aus dem CDK. Damit hängen
    die Dialoge, die eine Ansicht öffnet, an der Hülle statt an der Wurzel und bekommen dieselben
    Voreinstellungen. `app.config.ts` importiert nichts mehr aus `@angular/material`.
  - Verworfen:
    - Die Voreinstellungen vor dem Start laden (`await import` in `main.ts`). Das Budget zählte
      sie nicht mehr, der Browser müsste sie aber trotzdem vor dem ersten Bild laden.
    - Voreinstellungen in jedem Dialog: sieben Dateien, und jeder neue Dialog müsste daran denken.
- **Test:**
  - Vitest (`app.spec.ts`): Die Hülle zeichnet nach dem Nachladen wie bisher (Tests 1 und 2). Die
    Voreinstellungen gelten in der Leiste, in einer Ansicht und in einem Dialog, den eine Ansicht
    öffnet. Ein Dialog über die Wurzel bekommt sie nicht, deshalb öffnet kein Dienst in `root`
    einen Dialog (Styleguide).
  - Build: Das Budget `initial` bleibt bei 500 kB.
- **Ergebnis:**
  - Start-Bundle 398 kB statt 498 kB.
  - Beim ersten Aufruf lädt der Browser insgesamt etwas mehr: rund 9 kB für `@defer`, auf Seiten
    ohne Dialog (Ranking, Anmelden) dazu rund 30 kB Dialog-Code. Danach liegt alles im Cache.
  - Overlay und A11y liegen nicht mehr im Start-Bundle. Ein `mat-select` in einer nachgeladenen
    Ansicht kostet dort also nichts mehr.
  - Im Start-Bundle bleibt, was `app.ts`, `app.config.ts` und ihre Importe brauchen: `AuthStore`,
    `RealtimeService`, `shared/glossary/controls.ts` und `api/@angular/common.gen.ts`.
- **Review:** `make ui-check`, Hülle hell und dunkel, ein Dialog mit Tooltip im Browser, E2E in
  der CI.
- **NAS (du):** nichts Eigenes.

### Track D – Depots, mehrere Nutzer und Bankanbindung

Spezifikation: [depot/README.md](depot/README.md), Entscheidungen
[ADR-0012](../adr/0012-mehrbenutzer-mit-lokalen-konten.md) bis
[ADR-0014](../adr/0014-bankanbindung-nur-lesend-ueber-ports.md) (angenommen am 06.11.2026).

- **Stand (06.11.2026):** Die ADRs sind angenommen, D1 ist in Pakete geschnitten (unten). Die
  übrigen offenen Fragen der Spezifikation klärt der User vor der Stufe, die sie braucht.
- **Pakete:** Jede Stufe D1 bis D9 wird zu Beginn in Pakete geschnitten. Der Entwurf je Paket
  kommt dann hierher, nach dem Muster der Phasen oben (Test, Implementierung, Review). Die
  Anforderungs-IDs der Spezifikation (z. B. `NUT-01`, `HIN-K01`) stehen in Tests und Entwürfen.
- **Grenzen, die jede Stufe einhält:**
  - Die Golden-Master der Samstags-Mail und die Replay-Fixtures bleiben unverändert.
  - Contracts und REST-API ändern sich nur additiv. Den Bruch durch die Anmeldung klärt D1.
  - Neue Abhängigkeiten (argon2-cffi, cryptography, fints, yfinance ≥ 1.8) laufen durch
    `make check-j4125`.
  - Jede neue Tabelle bekommt den Löschschutz. Persönliche Schemas bekommen keine Rechte für
    `va_read`.

#### D1 Mehrere Nutzer – Paketschnitt

- **Stand (06.11.2026):** Entwurf. ADR-0012 ist angenommen, dazu die Fragen 1, 2, 3 und 6 der
  Spezifikation. Anforderungen: [depot/nutzer.md](depot/nutzer.md). Reihenfolge D1.1 → D1.2 →
  D1.3; D1.4 kann nach D1.2 parallel laufen; D1.5 und D1.6 zum Schluss.
- **Ausgangslage im Code:** `va_web_api.security.JsonOnlyMiddleware` (P3.4), `Origin`-Prüfung am
  WebSocket, Settings in `va_web_api.settings.WebApiSettings` (Präfix `WEB_API_`), letzte
  Migration `0014_service_roles`, Grants in `va_platform.db.ddl` (`SCHEMAS`, `SERVICE_ROLES`).

**D1.1 Konten, Anmeldung, Sitzungen 🔒** (NUT-01, 02, 04, 05, 06, 09)
- **Test:**
  - DB: Tabellen aus [nutzer.md](depot/nutzer.md#datenmodell) mit Löschschutz; `va_read` und
    `va_app` lesen nichts in `identity` (auch nicht nach erneutem Lauf der Grants).
  - Domain: Passwortregeln (Länge, Liste häufiger Passwörter), Hash und Prüfung, Sperre nach
    5 Fehlversuchen je Konto und je IP, Ablauf nach Inaktivität und absolut, Widerruf.
  - API: Login (204 mit Cookie, 401 bei falschem Passwort, 429 bei Sperre), Logout, `GET /me`;
    das Cookie enthält nur die ID, in der DB steht ihr SHA-256.
  - Kommando `python -m va_web_api.admin create-user --admin` legt genau einen Admin an.
- **Implementierung:** Migration `0015_identity` (Schema, Tabellen, Rolle `va_identity`, eigene
  Grant-Funktion außerhalb von `SCHEMAS`), Modul `va_web_api.identity` (domain, Repository,
  Router `auth` und `me`), Setting `WEB_API_IDENTITY_DATABASE_URL`, Passwort `VA_IDENTITY_PASSWORD`
  in `src.db.migrate`. Hash mit `argon2-cffi`, sofern `make check-j4125` grün ist, sonst
  `hashlib.scrypt`.
- **Review:** `/code-review high`, `/security-review`.
- **Entwurf (06.11.2026):**
  - **Hash:** `hashlib.scrypt` aus der Standardbibliothek (N = 2¹⁷, r = 8, p = 1, 128 MiB), nicht
    argon2-cffi. Keine neue native Abhängigkeit, also kein Risiko auf dem J4125. Die Parameter
    stehen im Hash (`scrypt$n$r$p$salt$hash`), ein späterer Wechsel geht beim nächsten Login.
  - **Schema:** `identity` kommt in `APP_SCHEMAS` (Löschschutz, Outbox-Prüfung, Alembic), aber
    nicht in `SCHEMAS`: `va_read` und `va_app` bekommen dort nichts. Eigene Grants
    (`identity_grant_statements`) nur für `va_identity`.
  - **Tabellen in D1.1:** alle aus [nutzer.md](depot/nutzer.md#datenmodell) außer
    `email_confirmation` und `erasure_log` (D1.6). Outbox und Inbox gleich mit, wie in jedem
    Schema.
  - **Sperre:** gezählt aus `login_event`, übersteht also einen Neustart. Je Konto die
    Fehlversuche seit seinem letzten Erfolg, je IP die seit dem letzten Erfolg von dort, beides
    höchstens 15 Minuten zurück. Es zählen nur falsches Passwort und unbekannter Name, nicht die
    abgewiesenen Versuche während der Sperre.
  - **Unbekannter Name:** Der Dienst prüft trotzdem einen Hash, damit die Antwortzeit nichts
    verrät. Deaktiviertes Konto und falsches Passwort ergeben dieselbe Antwort 401.
  - **Cookie:** `__Host-va_session` mit `Secure`; lokal und im E2E-Stack
    `WEB_API_COOKIE_SECURE=false`, dann `va_session` ohne `Secure`.
  - **Settings:** `WEB_API_IDENTITY_DATABASE_URL` (ohne: 503 auf den neuen Endpunkten),
    `WEB_API_COOKIE_SECURE`, `WEB_API_SESSION_IDLE_HOURS` (12), `WEB_API_SESSION_MAX_DAYS` (30).
    Compose: `VA_IDENTITY_PASSWORD` ist für `migrate` und das web-api Pflicht.
  - **Kommando:** `python -m va_web_api.admin create-user <name> [--admin] [--email …]
    [--display-name …] [--password-stdin]`. Ohne `--password-stdin` fragt es zweimal per
    `getpass`.
  - **Bestehende Endpunkte** bleiben bis D1.2 offen. D1.1 fügt nur `auth` und `me` hinzu.
- **Umgesetzt (06.11.2026, auf `main` als `0d2d8bd`, CI grün):**
  - **Code:** `va_web_api.identity` (`domain`, `ports`, `service`, `memory`), Postgres-Speicher
    und Modelle unter `va_web_api.adapters.postgres.identity_*`, Router `api/auth.py`,
    Kommando `va_web_api.admin`, Migration `0015_identity`, Rolle `va_identity` in
    `src.db.migrate` und `db/init/01_roles.sh`.
  - **Tests:** Fachregeln und API ohne Datenbank; gemeinsame Speicher-Tests für den Speicher im
    Prozess und Postgres; Rechte im Schema `identity`, auch nach erneutem Lauf aller Grants.
    Migration und Modelle per `alembic compare_metadata` ohne Unterschied.
  - **Abweichung beim Schreiben der Tests:** „Seit dem letzten Erfolg“ zählt nach
    Einfügereihenfolge, nicht nach Zeitstempel. Sonst zählte die Sperre bei gleichen Zeitstempeln
    falsch.
  - **Geändert:** Der Sicherheitstest aus P3.4 verbot „password“ in der ganzen API-Beschreibung.
    Jetzt ist die Login-Anfrage die einzige Ausnahme, ein zweiter Test prüft genau das.
  - **Review (`/code-review high`, `/security-review`):** behoben, dass ein 422 der Anmeldung
    die Eingaben samt Passwort zurückschickt (eigene Antwort für `/api/v1/auth/*`), dass
    `create_user` einen ungetrimmten Anzeigenamen zurückgab und dass das Kommando ohne
    `WEB_API_DATABASE_URL` mit Traceback abbrach. Höchstens zwei scrypt-Berechnungen laufen
    zugleich (je 128 MiB). Offen gelassen: `Retry-After` nennt immer 900 s statt der Restzeit
    (mit D1.4), die vier `ensure_*_role` in `src.db.migrate` sind fast gleich (eigenes Aufräumen).
    Die Sicherheitsprüfung fand nichts mit hoher Sicherheit.
  - **Bekannte Grenze bis D1.5:** Hinter nginx sieht das web-api nur die Adresse von nginx, weil
    uvicorn `X-Forwarded-For` noch nicht vertraut. Die Sperre je IP zählt dann für alle
    gemeinsam: Fünf Fehlversuche von irgendwem sperren 15 Minuten jede Anmeldung. Auf der NAS
    wirkt das erst mit HTTPS (D1.5), das dieselbe Stufe mit der Vertrauenskette behebt.
  - **NAS:** `VA_IDENTITY_PASSWORD` in die `.env` (Pflicht für `migrate` und das web-api), danach
    den ersten Admin anlegen ([Runbook](betrieb-synology.md)).

**D1.2 Rollen und Schutz der bestehenden Endpunkte 🔒** (NUT-02, 03, 09, Regeln 6 und 7)
- **Test:**
  - Eine Tabelle aller Routen: ohne Sitzung 401 außer Health, Login und `confirm-email`.
  - Nutzer bekommt 403 bei Run starten, Profil speichern und aktivieren; Admin darf.
  - Schreibende Anfrage mit fremdem `Origin` ergibt 403, auch mit gültigem Cookie.
  - Log-Filter: Passwort, Token, Sitzungs-ID und Mail-Adresse erscheinen in keinem Log
    (auch `va_notification.adapters.smtp`).
- **Implementierung:** `CurrentUser` und `require_admin` als `Depends`, `Origin`-Prüfung in der
  Middleware neben `JsonOnlyMiddleware`, Filter im Logging. OpenAPI-Snapshot und TS-Client neu
  (`make ui-api`). Klären, ob `oasdiff breaking` die neuen Sicherheitsangaben als Bruch meldet;
  wenn ja, als bewusst begründete Ausnahme im Review, nicht als `/api/v2`.
- **Review:** `/code-review high`, `/security-review`.
- **Entwurf (06.11.2026):**
  - **Übergang `WEB_API_AUTH_REQUIRED`** (Standard `true`): Ohne Login-Seite (D1.4) und ohne
    HTTPS (D1.5) wäre das UI sonst unbenutzbar. Die Compose-Dateien setzen den Schalter bis dahin
    auf `false`. Dann gilt das Verhalten von ADR-0007 weiter: Alle Endpunkte antworten ohne
    Sitzung, als wäre ein Admin angemeldet (`LAN_USER`). `GET /me` verlangt immer eine echte
    Sitzung. D1.4 schaltet lokal und im E2E-Stack um, D1.5 auf der NAS.
  - **Ohne Sitzung erreichbar:** Health, Login, Logout (löscht nur das Cookie), OpenAPI und
    Swagger (keine Daten). NUT-09 wird entsprechend ergänzt.
  - **Schutz je Router:** `current_user` als Abhängigkeit beim Einbinden von `runs`, `ranking`,
    `instruments`, `reports` und `scoring`, `require_admin` an Run-Start, Profil speichern und
    aktivieren. Die Vorschau bleibt für Nutzer offen. Kein Sicherheitsschema in OpenAPI (Cookie
    wird von Hand gelesen), nur zusätzliche Antworten 401 und 403: So meldet `oasdiff` keinen
    Bruch.
  - **`Origin`-Prüfung** für jede schreibende Anfrage als Middleware, dieselbe Regel wie am
    WebSocket (`origin_allowed` zieht dafür nach `va_web_api.security`). Ohne `Origin` (kein
    Browser) erlaubt.
  - **Log-Filter** in `va_platform.redaction`: schwärzt Mail-Adressen und Werte hinter
    `password`, `passwort`, `pin`, `tan`, `token`, `secret`, `session` in jeder Log-Zeile. Er
    hängt an den Handlern von Services, Batch und web-api. `va_notification.adapters.smtp` loggt
    den Empfänger nicht mehr.
- **Umgesetzt (06.11.2026, auf `main` als `2f21b48`, CI grün):**
  - **Code:** `current_user`, `session_user`, `require_admin` und `LAN_USER` in `api/auth.py`,
    `OriginCheckMiddleware` und `origin_allowed` in `va_web_api.security`,
    `va_platform.redaction`, Schalter `WEB_API_AUTH_REQUIRED` (Compose: `false`).
  - **Vorgezogen aus D1.3:** Mit Sitzungspflicht lehnt auch der WebSocket einen Handshake ohne
    Sitzung ab. Sonst hätte er Runs und Rankings an Unangemeldete gemeldet. Topics je Nutzer und
    Trennen beim Abmelden bleiben in D1.3.
  - **Tests:** Die Routentabelle kommt aus der OpenAPI-Beschreibung, weil FastAPI eingebundene
    Router verzögert auflöst (`app.routes` enthält sie nicht direkt). Bestehende Endpunkt-Tests
    laufen mit `auth_required=False`.
  - **Review:** Tracebacks und Passwörter in URLs werden ebenfalls geschwärzt. Bewusst
    unverändert: Ist `WEB_API_ALLOWED_ORIGINS` gesetzt, gilt nur die Liste, jetzt auch für
    REST (Hinweis an der Einstellung). Die Sicherheitsprüfung fand nichts mit hoher Sicherheit.
  - **NAS:** nichts zu tun; `docker-compose.yml` hält die Sitzungspflicht bis D1.5 aus.

**D1.3 WebSocket mit Sitzung 🔒** (NUT-08)
- **Test:** Handshake ohne Sitzung abgelehnt; Topic `user:<id>` nur für diesen Nutzer; Abmelden
  trennt die Verbindungen der Sitzung; die globalen Topics (`runs`, `ranking`, `profiles`) wie
  bisher für alle Angemeldeten.
- **Implementierung:** Sitzungsprüfung im Endpunkt `/ws`, Berechtigung je Topic im Hub,
  Golden-Schema `tests/golden/realtime/v1.json` nur additiv.
- **Review:** `/code-review high`, `/security-review`.
- **Entwurf (06.11.2026):**
  - Die Sitzungsprüfung am Handshake kam schon mit D1.2. Neu merkt sich jede Verbindung Nutzer
    und Sitzung (SHA-256 der ID). Im Übergang (`WEB_API_AUTH_REQUIRED=false`) ist es `LAN_USER`
    ohne Sitzung.
  - **Topic `user:<id>`:** Das Muster kommt ins Protokoll, die Nachrichtenmodelle bleiben gleich,
    also auch Golden-Schema und `protocol.ts`. Abonnieren darf nur der Nutzer mit dieser ID.
    Sonst antwortet der Server mit `error` (Code `forbidden`) und abonniert kein Topic der
    Nachricht. `LAN_USER` (ID 0) bekommt kein `user:`-Topic.
  - **Abmelden** schließt alle Verbindungen dieser Sitzung mit dem neuen Code 4401 („Sitzung
    beendet“). Der Logout läuft im Threadpool, deshalb über den `HubBroadcaster`.
  - **Ablauf, Widerruf, deaktiviertes Konto:** Jede Verbindung prüft ihre Sitzung alle 60 s,
    ohne sie zu verlängern (`authenticate(..., touch=False)`), und schließt sonst mit 4401. Ein
    offener Tab hält die Sitzung also nicht künstlich am Leben.
  - **Frontend unverändert:** Nach 4401 verbindet es sich mit wachsender Pause neu und scheitert,
    bis D1.4 zur Anmeldung führt.
- **Umgesetzt (06.11.2026, auf `main` als `253fcda`, CI grün):**
  - **Code:** `topic_owner` und `CLOSE_SESSION_ENDED` im Protokoll, `Client.user_id`/`session`,
    `WebSocketHub.close`/`close_session` und `HubBroadcaster.close_session`, im Endpunkt
    `_session_user`, `_watch_session` und `_forbidden`. `LAN_USER` zog nach
    `va_web_api.identity.service`, damit REST und WebSocket dieselbe Definition nutzen.
  - **Nebenbei behoben:** Die Sitzungsprüfung am Handshake (D1.2) las die Datenbank direkt in der
    Event-Loop. Jetzt läuft sie per `asyncio.to_thread`.
  - **Tests:** warten nie blind auf eine Nachricht. Nach jeder Aktion folgt ein `ping`, ein `pong`
    statt der Erwartung lässt den Test fehlschlagen statt hängen (es gibt kein pytest-timeout).
  - **Schnittstelle:** Protokollmodelle und Golden-Schema unverändert. Der OpenAPI-Snapshot ändert
    sich nur in der Beschreibung von `/auth/logout`.

**D1.4 Frontend: Anmeldung und Nutzerverwaltung** (NUT-10, 11, Rollen)
- **Test:** Komponententests für Login-Seite, Guard und Behandlung von 401 (zurück zum Login);
  Admin-Ansicht der Nutzer; Playwright: anmelden, Ranking sehen, abmelden, mit leerer Konsole.
- **Implementierung:** Login-Seite, Route-Guard, Nutzermenü (Passwort ändern, Sitzungen),
  Verwaltung der Nutzer für Admins, Run-Start und Profil-Editor nur für Admins sichtbar.
  Der E2E-Stack (`docker/e2e.sh`) legt einen Testnutzer an.
- **Review:** `/code-review high`.
- **Entwurf (06.11.2026):** zwei Zyklen auf einem Branch, zuerst die API, dann Frontend und E2E.
  Keine Migration: `must_change`, die Widerrufsgründe und alle Tabellen gibt es seit D1.1.
  - **API für das eigene Konto** (NUT-11, immer mit echter Sitzung, auch im Übergang):
    `PUT /me/password` (bisheriges und neues Passwort, 204), `PUT /me/profile` (nur der
    Anzeigename; die Mail-Adresse kommt mit ihrer Bestätigung in D1.6), `GET /me/sessions` (die
    gültigen Sitzungen mit Beginn, letzter Aktivität, Ende, Browser und `current`) und
    `POST /me/sessions/revoke-all` („überall abmelden“, auch diese Sitzung, Grund `logout`).
  - **Passwort ändern:** Ein falsches bisheriges Passwort zählt wie ein Fehlversuch beim
    Anmelden (`wrong_password`, Sperre nach 5). Sonst ließe sich mit einer gestohlenen Sitzung
    das Passwort durchprobieren. Danach sind alle anderen Sitzungen widerrufen
    (`password_changed`) und ihre WebSockets getrennt.
  - **API für Admins** (`/admin/users`, nur mit echter Admin-Sitzung, auch im Übergang): Im
    Übergang gilt sonst jeder im LAN als Admin und könnte das Passwort des echten Admins
    zurücksetzen. `GET` listet, `POST` legt an, `POST …/{id}/disable` und `…/enable`,
    `POST …/{id}/reset-password`. Deaktivieren und Zurücksetzen widerrufen die Sitzungen des
    Kontos (`disabled`, `admin`). Das eigene Konto kann ein Admin hier weder deaktivieren noch
    zurücksetzen (409), so bleibt immer ein Admin übrig.
  - **Einmal-Passwort:** Der Admin vergibt es beim Anlegen und Zurücksetzen, das UI schlägt ein
    zufälliges vor (`crypto.getRandomValues`). Der Server schickt nie ein Passwort zurück. Das
    Konto bekommt `must_change`: Bis zum neuen Passwort antworten alle anderen Endpunkte mit 403,
    und der WebSocket nimmt keine Verbindung an. Erlaubt bleiben `/me`, `/me/*` und Abmelden.
  - **`GET /me`** und die Nutzerliste melden `must_change_password`. **`GET /health`** meldet
    `auth_required`: Das UI weiß so, ob es eine Anmeldung braucht.
  - **Sicherheitstest aus P3.4:** „password“ darf jetzt in vier Anfragen stehen (Anmelden,
    Passwort ändern, Nutzer anlegen, zurücksetzen). Geprüft wird stattdessen, dass keine Antwort
    ein Feld mit Passwort, Geheimnis oder Token als Text hat.
  - **Frontend:** `AuthStore` lädt beim Start `/health` und `/me`. Ein Guard schickt ohne Sitzung
    zur Seite `/login` (mit Rücksprung, nur auf eigene Pfade), mit `must_change` zur Seite
    `/account`. Ein Interceptor macht aus jedem 401 „Sitzung abgelaufen“ und führt zur Anmeldung.
    Der WebSocket startet erst nach der Anmeldung, endet beim Abmelden und führt nach Code 4401
    zur Anmeldung. Nutzermenü in der App-Leiste (Konto, Nutzer, Abmelden), Seite `/account`
    (Anzeigename, Passwort, Sitzungen), Seite `/admin/users` (nur Admins). „Lauf starten“,
    Speichern und Aktivieren von Profilen sehen nur Admins. Ohne Sitzungspflicht bleibt das UI
    wie bisher.
  - **Umschalten:** `docker-compose.local.yml` (und damit der E2E-Stack) setzt
    `WEB_API_AUTH_REQUIRED=true`, `docker-compose.yml` bleibt bis D1.5 bei `false`. Der E2E-Stack
    legt einen Admin an (`E2E_USERNAME`, `E2E_PASSWORD` in `docker/e2e.env`). `docker/e2e_run.py`,
    `tests/e2e` und Playwright melden sich damit an.
- **Umgesetzt (06.11.2026, auf `main` als `00d8b62`, CI grün):** wie im Entwurf, dazu:
  - **`GET /auth/session`** (offen, immer 200, `{"user": …}` oder `null`): Ein 401 von `/me`
    beim Start stünde auf jeder Anmeldeseite als Fehler in der Konsole des Browsers, die
    Browser-Tests verlangen aber eine leere Konsole.
  - **`jsonWritesInterceptor`:** Der generierte Client schickt bei Abmelden, Deaktivieren,
    Aktivieren und „überall abmelden“ keinen Inhalt und damit keinen `Content-Type`. Das web-api
    lehnte das ab (415). Statt die Regel aus ADR-0007 aufzuweichen, schickt das UI dann `{}` als
    JSON.
  - **Start-Bundle:** 490 kB vor D1.4, Grenze 500 kB. Deshalb kein Menü von Material in der
    App-Leiste, sondern Konto-Link und Abmelden-Button, und „Nutzer“ in der Navigation nur für
    Admins. Der `AuthStore` nutzt die Request-Bausteine ohne zod, die Tooltips der neuen Seiten
    stehen in `shared/auth/controls.ts` (nachgeladen). Danach 492,8 kB.
  - **204 ohne Inhalt:** Die zod-Prüfung des SDK scheitert an `null`, die Antwort ist trotzdem
    da. Die Seiten prüfen deshalb den Status.
  - **Gesperrte Buttons** mit `disabledInteractive` wie im Rest des UI; die Tests prüfen
    `aria-disabled`.
  - **Playwright:** Ein Setup-Projekt meldet sich einmal an (`storageState`), die Tests fragen die
    API über `page.request` mit demselben Cookie. `login.spec.ts` prüft Anmelden, Rücksprung und
    Abmelden mit leerer Konsole.
  - **Sicherheitstest aus P3.4:** geprüft wird jetzt, dass nur die vier Anfragen ein Passwort
    nehmen und keine Antwort ein Feld mit Passwort, Geheimnis oder Token als Text hat.
  - **`make local-admin NAME=<name>`** legt im lokalen Stack das erste Konto an.
  - **Review (`/code-review high`):** behoben, dass Vertipper beim Passwortändern die gemeinsame
    Adresse hinter nginx sperrten (zählt jetzt nur für das Konto), dass ein gescheitertes Abmelden
    den Nutzer nur scheinbar abmeldete, dass „Sitzung abgelaufen“ ohne Sitzungspflicht veraltet
    stehen blieb, dass 422 als „Server nicht erreichbar“ erschien und dass ein abgelehntes
    Kopieren die Konsole füllte. Beim Ansehen im Browser: `display: flex` auf Tabellenzellen
    verschob die Spalten der Nutzerliste. Bewusst gelassen: die vier ähnlichen Guards und der
    JSON-Interceptor (siehe oben).
  - **Offen gelassen:** `Retry-After` nennt weiter 900 s statt der Restzeit; das UI zeigt ohnehin
    „in 15 Minuten“. Lokal fehlte Chromium für Playwright (Download nicht ohne Rückfrage); die
    Browser-Tests liefen in der CI.

**D1.5 Betrieb: HTTPS, Proxys, NATS-Nutzer 🔒** (NUT-07, Regeln 9 bis 11)
- **Test:**
  - `tests/test_nginx_conf.py`: `set_real_ip_from` nur für das Netz des DSM-Proxys.
  - Gefälschtes `X-Forwarded-For` von außen ändert die erkannte Adresse nicht.
  - NATS-Integrationstest (`TEST_NATS_URL`): Ein Dienst ohne Recht kann fremde Subjects weder
    senden noch lesen.
  - Cookie ohne `Secure` nur mit dem lokalen Setting.
- **Implementierung:** NATS-Konfiguration mit einem Nutzer je Dienst (Passwörter in der `.env`),
  `forwarded_allow_ips` für uvicorn, Runbook-Abschnitt „HTTPS über den Reverse-Proxy von DSM“ in
  [betrieb-synology.md](betrieb-synology.md) mit `UI_LAN_BIND=127.0.0.1`. Vorher entscheidet der
  User das Zertifikat (eigene Domain oder eigene CA).
- **Review:** `/code-review high`, `/security-review`.
- **Entwurf (06.11.2026):** Das Zertifikat richtet der User in DSM ein; der Code hängt nicht davon
  ab. Das Runbook beschreibt beide Wege, die Wahl bleibt offen.
  - **Vertrauenskette:** nginx übernimmt die Client-Adresse aus `X-Forwarded-For` nur von
    `VA_TRUSTED_PROXY` (Standard `172.16.0.0/12`, das Docker-Netz, aus dem der DSM-Proxy über
    `127.0.0.1:8080` ankommt; nicht rekursiv, also die letzte Adresse) und reicht dem web-api genau
    diese Adresse weiter (`X-Forwarded-For $remote_addr`, nicht angehängt). uvicorn glaubt dem Kopf
    nur aus den privaten Netzen (`FORWARDED_ALLOW_IPS`); das web-api hat auf der NAS keinen Port.
    Damit zählt die Sperre je IP wieder je Gerät.
  - **NATS mit Anmeldung** (`docker/nats/nats.conf`, Passwörter aus der `.env`): je Dienst ein
    Nutzer (`market-data`, `scoring`, `notification`, `web-api`) mit Rechten nur auf die eigenen
    Event-Subjects, `va.screening.run.failed`, die eigenen RPC-Subjects (`rpc.va.scoring.>` usw.)
    und den eigenen Consumer in `VA_EVENTS`. Antworten über `allow_responses`. Jeder Dienst hat
    eine eigene Inbox (`_INBOX.<nutzer>`, aus dem Nutzernamen der URL), sonst läse jeder mit
    `_INBOX.>` die Antworten der anderen. Dazu `batch` mit allen Rechten für Batch über NATS,
    `src.worker` und `make nats-provision` (hat ohnehin alle Rechte in der Datenbank).
  - **Provisionierung je Dienst:** Ein Dienst legt nur den Stream und seinen eigenen Consumer an
    (`NatsBus(..., consumers=…)`), nicht mehr alle. Ohne Angabe wie bisher alle (Batch, Tests).
  - **NAS:** `WEB_API_AUTH_REQUIRED` entfällt (Standard: Sitzungspflicht), `UI_LAN_BIND` bleibt
    `127.0.0.1`, neu `UI_ORIGINS` (→ `WEB_API_ALLOWED_ORIGINS`) und `UI_TRUSTED_PROXY`. Runbook:
    Reverse-Proxy in DSM (HTTPS, HSTS, WebSocket), `UI_SERVER_NAMES`, Zertifikat über eigene
    Domain (Let's Encrypt) oder eigene CA.
  - **Tests:** nginx-Regeln statisch, Compose-Werte, NATS-Rechte gegen einen zweiten NATS mit
    der echten Konfiguration (`TEST_NATS_AUTH_URL`, in der CI ein eigener Container), im E2E die
    ganze Kette mit Anmeldung bei NATS und die Sperre je weitergereichter IP.
- **Umgesetzt (07.11.2026, auf `main` als `36e5e86`, CI grün):** wie im Entwurf, dazu:
  - **`src.worker`** startet alle drei Services in einem Prozess und legt deshalb weiter alle
    Consumer an (`run_service(..., all_consumers=True)`, Nutzer `batch`).
  - **Inbox aus der URL:** Kein neues Setting; der Nutzername in `NATS_URL` bestimmt die Inbox.
  - **Beim Testen gefunden:** `max_reconnect_attempts=0` heißt in nats-py „endlos“, nicht „nie“.
    Die Tests verbinden deshalb mit `allow_reconnect=False`.
  - **Frontend-Image:** `ENV VA_TRUSTED_PROXY` als Standard, sonst stünde der Platzhalter in der
    nginx-Konfiguration.
  - **Zertifikat:** weiter offen beim User; das Runbook beschreibt Let's Encrypt mit eigener
    Domain und eine eigene CA in DSM.
  - **Review (`/code-review high`, `/security-review`):** behoben, dass jeder Dienst den Stream
    umstellen durfte (jetzt nur `batch`; ein Dienst meldet eine Abweichung und läuft weiter), dass
    `make nats-provision` das Passwort nicht fand, dass `FORWARDED_ALLOW_IPS` nicht einstellbar
    war; das Runbook verlangt jetzt, `UI_LAN_BIND` zu entfernen, und prüft die Geräteadresse im
    Log von nginx. Die Sicherheitsprüfung fand nichts mit hoher Sicherheit.
  - **Offen für D8 (Bank-RPC):** NATS prüft die Antwortadresse einer Anfrage nicht. Ein
    kompromittierter Dienst könnte JetStream über `CONSUMER.MSG.NEXT` mit fremder Antwortadresse
    eine Nachricht an `rpc.va.<anderer>.…` zustellen lassen, und ein Dienst kann den Filter seines
    eigenen Consumers ändern. Heute ohne Gewicht (keine persönlichen Daten in `VA_EVENTS`, die
    Dienste beeinflussen das Ranking ohnehin). Vor `rpc.va.bank.>` und `VA_PRIVATE`: RPC in einem
    eigenen NATS-Account oder Anfragen signieren.

**D1.6 Mail-Bestätigung, Datenexport, Löschkommando** (NUT-10, 12, Löschkommando aus ADR-0012)
- **Test:** Token einmalig und 24 h gültig; `confirm-email` ohne Sitzung; Export enthält alle
  eigenen Zeilen aus `identity`; `erase_user` entfernt alle Zeilen eines Nutzers in `identity`,
  schreibt `erasure_log` ohne Inhalte und lässt fremde Zeilen unberührt.
- **Implementierung:** Event `priv.va.identity.email_confirmation.requested` braucht `VA_PRIVATE`
  (Plattform-Änderungen aus der Spezifikation, hier zuerst gebaut), Versand in notification mit
  Empfänger als Parameter von `ReportSender`. `erase_user` zuerst für `identity`, die anderen
  Besitzer folgen mit ihren Stufen.
- **Review:** `/code-review high`, `/security-review`.
- **Entwurf (07.11.2026):**
  - **Plattform:** `EventSpec.private` → Subject `priv.va.<typ>`; Stream `VA_PRIVATE`
    (`priv.va.>`, nur im Speicher, 24 h). `ConsumerSpec` bekommt seinen Stream, Consumer-Namen sind
    über beide Streams eindeutig (`notification-private`). Der Publisher wählt den Stream nach dem
    Subject. `provision` legt `VA_EVENTS` immer an, `VA_PRIVATE` nur, wenn ein eigener Consumer
    dort liegt oder der Bus es verlangt (web-api sendet dorthin). Höchstalter je Event
    (`EventSpec.max_age`, für die Bestätigung 24 h statt `RUN_TIMEOUT_MINUTES`). Das web-api
    abonniert keine privaten Events.
  - **Event** `identity.email_confirmation.requested` (`user_id`, `email`, `link`, `expires_at`):
    Das web-api baut den Link aus der geprüften Herkunft der Anfrage (`Origin`), notification
    braucht so keine eigene URL. Er geht über die Outbox im Schema `identity`, ein Relay im
    web-api schickt sie über den Event-Bus (wie die Outbox im Schema `web`).
  - **Migration 0017:** `identity.email_confirmation` (Nutzer, Adresse, SHA-256 des Tokens,
    Ablauf), `identity.email_confirmation_used` (Token, Zeitpunkt; einmalig), `identity.erasure_log`
    (Hash der Nutzer-ID, Zeitpunkt, Admin, Zeilenzahlen je Tabelle, keine Inhalte).
  - **API:** `PUT /me/profile` nimmt `email` an. Die neue Adresse gilt erst nach Bestätigung, `Me`
    meldet sie als `pending_email`. `POST /auth/confirm-email` (ohne Sitzung, Token ist der
    Nachweis; nur die jüngste Anfrage, 24 h, einmalig) legt eine Profil-Version mit
    `email_confirmed_at` an. `GET /me/export`: alle eigenen Zeilen aus `identity` als JSON, ohne
    Hashes.
  - **notification:** `ReportSender.send(..., recipient=)`; Consumer `notification-private`
    verschickt die Bestätigungsmail an die neue Adresse. Kein Eintrag im Versandprotokoll, sonst
    stünde die Adresse im Schema `reporting`.
  - **Löschkommando:** `python -m va_web_api.admin erase-user <name> --by <admin> --yes` mit der
    Rolle des Besitzers (`DATABASE_OWNER_URL`, im Container `value-analyzer`). Es schaltet die
    Trigger nur in dieser Transaktion ab (`ALTER TABLE … DISABLE TRIGGER USER`), löscht alle
    Zeilen des Nutzers in `identity` (auch Outbox) und schreibt `erasure_log`.
  - **NATS:** web-api sendet `priv.va.identity.>`, notification liest `VA_PRIVATE` nur über
    `notification-private`; alle anderen Dienste sehen `VA_PRIVATE` nicht.
  - **UI:** Mail-Adresse auf `/account` mit „Bestätigung ausstehend“, Seite `/confirm-email`
    (ohne Anmeldung), Button „Meine Daten herunterladen“.
  - **E2E:** Adresse ändern, Mail in Mailpit, Link aufrufen, Adresse gilt.
- **Umgesetzt (07.11.2026, auf `main` als `b753158`, CI grün):** wie im Entwurf, dazu:
  - **Ohne Herkunft kein Link:** Hat die Anfrage kein `Origin` und ist `WEB_API_ALLOWED_ORIGINS`
    leer, antwortet `PUT /me/profile` mit 400. Die Herkunft hat `OriginCheckMiddleware` schon
    geprüft, und nginx nimmt nur die Hostnamen aus `UI_SERVER_NAMES` an; ein Link auf einen
    fremden Host lässt sich so nicht erzeugen.
  - **Senden:** Der Endpunkt gibt die Outbox nach der Antwort an den Event-Bus, ein Takt im
    web-api (30 s) holt nach, was liegen blieb. Die Mail nennt die Gültigkeit in Ortszeit und enthält den
    Link im HTML (escaped) und im Klartext.
  - **Gleiche Adresse:** Ist die neue gleich der bisherigen (ohne Groß- und Kleinschreibung), geht
    keine Mail raus.
  - **Export:** Abschnitte `account`, `profiles`, `statuses`, `credentials` (wann ein Passwort
    gesetzt wurde, ohne Hash), `sessions` (ohne ID), `logins`, `email_confirmations` (ohne Token)
    und `exported_at`. Der Abschnitt heißt `credentials` statt `passwords`, weil der
    Sicherheitstest aus D1.4 Antwortfelder mit „password“ im Namen verbietet. Das UI speichert die
    Antwort so, wie sie kommt, auch mit Abschnitten, die der Client noch nicht kennt.
  - **Löschkommando:** sperrt zuerst alle Tabellen (`ALTER TABLE … DISABLE TRIGGER va_no_delete`),
    dann löscht es; so schreibt keine Anmeldung dazwischen. Nur dieser Trigger geht aus, die
    Schutz-Trigger gegen `UPDATE` bleiben an. Die Inbox bleibt, sie enthält nur Event-IDs.
  - **Dienste:** `run_service`/`service_main` nehmen eine Liste von Consumern (`consumers=`),
    notification liest `notification` und `notification-private`.
  - **In der CI gefunden:** Startet ein Dienst nur mit seinem Namen (`run_service(name=…)`, so der
    Dienst-Test), fehlte auf einem frischen NATS der Stream `VA_PRIVATE`, und das Abonnieren von
    `notification-private` scheiterte. Lokal lag der Stream noch von früheren Läufen da. Jetzt legt
    `NatsBus` einen vorgegebenen Consumer beim Abonnieren an wie die Provisionierung, samt Stream.
  - **Review (`/code-review high`):** behoben, dass die Profil-Anfrage auf NATS wartete (die Mail
    geht jetzt nach der Antwort raus), dass ein Nutzer beliebig viele Bestätigungsmails an fremde
    Adressen schicken konnte (höchstens 5 je Stunde, sonst 429), dass ohne `Origin` irgendeine der
    erlaubten Herkünfte im Link landete (nur noch bei genau einer), dass ein unbekannter Consumer
    mit Events aus beiden Streams still im falschen Stream entstand und dass ein geleertes
    Mail-Feld wie Erfolg aussah. Offen gelassen: Ohne NATS (`make api`) bleibt die Mail in der
    Outbox liegen; notification prüft den Ablauf mit der echten Uhr.
  - **Sicherheitsprüfung (`/security-review`):** Ein angemeldeter Nutzer konnte über einen
    `Origin` mit dem echten Host, aber mit Pfad und Text dahinter (per curl) eigenen Text und
    einen fremden Link in die Bestätigungsmail an eine beliebige Adresse schreiben, versandt vom
    SMTP-Konto der NAS. Behoben an drei Stellen: `origin_allowed` nimmt nur `scheme://host[:port]`
    an (gilt auch für den WebSocket), `_link_base` baut den Link nur aus den Bestandteilen, und der
    Contract lässt für `link` nur `http(s)://host/confirm-email?token=…` zu.
  - **Offen für D2 und später:** notification darf den Filter seines Consumers
    `notification-private` ändern und so alle Events in `VA_PRIVATE` lesen. Heute liegt dort nur
    die Bestätigungsmail. Bekommt ein anderer Dienst private Events (Bestände, Berichte), dann mit
    eigenem Stream oder eigenem NATS-Account; der Hinweis aus D1.5 zum Bank-RPC gilt weiter.

**Fertig, wenn:** jeder Zugriff eine Anmeldung braucht, Admin und Nutzer getrennte Rechte haben,
der E2E-Test mit Testnutzer grün ist und das Runbook HTTPS über DSM beschreibt. Die Samstags-Mail
und ihr Golden-Master bleiben unverändert.

#### Stufe D2 – Wertpapiere, Suche, Abdeckung, Tageskurse

Spezifikation: [depot/wertpapiere.md](depot/wertpapiere.md). Geschnitten am 07.11.2026 in vier
Pakete, in dieser Reihenfolge. Keins ändert Ranking, CSV oder Samstags-Mail; das sichern die
Golden-Master und die Replay-Fixtures.

- **Ausgangslage im Code:** market-data kennt nur `market_data.instrument` (Symbol eindeutig, ISIN
  nachtragbar) und den Adapter `openfigi.py` für Neuaufnahmen im Universum. market-data hat noch
  kein Request/Reply. Migrationen: Track F nummeriert ab 0018; wer zuerst merged, nimmt die
  nächste freie Nummer, der andere setzt seine `down_revision` beim Rebase um.

**D2.1 Wertpapiere und Suche** (WP-01, 02, 03, 04, 07)
- **Test:**
  - Domain: Anlageklasse aus CFI-Code (`E…` Aktie, `C…` Fonds, `D…` Anleihe, sonst `other`) und
    ersatzweise aus OpenFIGI `securityType2`; ISIN-Prüfziffer; WKN erkennen; Wahl des Listings
    (Xetra `GY`, sonst Heimatbörse, sonst das erste).
  - Suche: eigene Wertpapiere zuerst, dann OpenFIGI (ISIN, WKN), dann yfinance-Suche (Name,
    Symbol); ein Ausfall einer Quelle liefert die Treffer der anderen; 24-h-Cache im Speicher;
    unter drei Zeichen keine Suche. Quellen als Fakes hinter Ports.
  - DB: `security`, `security_master` (neue Zeile nur bei geändertem Inhalt), `listing`; Löschschutz;
    `va_market_data` darf anfügen, `va_read` lesen (keine persönlichen Daten).
  - RPC `rpc.va.marketdata.securities.search` und `.resolve`, Golden-Schemas; web-api
    `GET /api/v1/securities/search?q=` und `GET /api/v1/securities/{isin}` (angemeldet, 503 ohne
    market-data, 404 unbekannt, 422 bei ungültiger ISIN); NATS-Rechte: market-data antwortet auf
    `rpc.va.marketdata.>`, nur das web-api fragt.
- **Implementierung:** Ports `SecuritySearch` und `SecurityMasterSource` in
  `va_market_data.application`, Adapter OpenFIGI (Suche mit `exchCode`), yfinance-Suche,
  ESMA FIRDS (Anlageklasse, LEI, Anleihe-Stammdaten); `entrypoints/rpc.py` in market-data;
  `RemoteSecurities` im web-api. Die Suche schreibt nichts; `resolve` speichert Wertpapier,
  Stammdaten und Listing.
- **Review:** `/code-review high`.
- **Umgesetzt (07.11.2026, auf `main` als `1b295f3`, CI grün):** wie im Entwurf, dazu:
  - **ISIN aus der WKN:** OpenFIGI liefert zur WKN keine ISIN; deutsche ISINs enthalten sie
    (`DE000` + WKN + Prüfziffer). `valid_isin` steht in `va_contracts.securities`, weil web-api
    (422) und market-data dieselbe Prüfziffer prüfen.
  - **Yahoo-Suche ohne `_yahoo_errors_raised`:** Die Einstellung von yfinance gilt global, die
    Suche läuft in Threads parallel zum Wochenlauf. Leere Treffer bleiben deshalb nicht im
    Speicher, denn yfinance meldet manche Fehler als leere Liste.
  - **Quelle der Stammdaten:** `security_master.source` ist `firds` oder `openfigi` (Ersatz
    ohne FIRDS); je Quelle eine neue Zeile nur bei geändertem Inhalt.
  - **Kein UI in D2.1:** Die Suche bekommt ihre Oberfläche mit der Erfassung von Depots (D3).

**D2.2 Abdeckung im Wochenlauf** (WP-05, 09, 13 teilweise)
- **Test:** `coverage_version`/`coverage_item`; `fundamental_snapshot.role` (`universe` Standard,
  `coverage`); Wochenlauf ruft die Aktien der Abdeckung zusätzlich ab und schickt sie in
  `covered[]`; alle Lesewege (Snapshots, Backfill, `scoring.input_snapshot`, Vorschau, Rescore,
  Replay) sehen nur `universe`; Mail, CSV und Ranking byte-gleich zum Lauf ohne Abdeckung.
- **Implementierung:** Kommando `python -m va_market_data.coverage set <isin>…` bis portfolio die
  Abdeckung meldet (D3); `IdentityV1.index = "-"` für Abdeckungstitel; Watchdog-Grenze für den
  Abruf wächst mit der Abdeckung (je Titel ein Zuschlag, einstellbar).
- **Review:** `/code-review high`.
- **Umgesetzt (07.11.2026, auf `main` als `647a9b5`, CI grün):** wie im Entwurf, dazu:
  - **Symbole:** Fundamentaldaten vom Heimat-Listing (dort hat Yahoo die Abschlüsse), Kurse von
    Xetra; deutsche Aktien beides von Xetra. ETFs und Anleihen haben keine Fundamentaldaten.
  - **Wiederverwendung:** Nutzt der Lauf den Abruf des Tages, holt er von der Abdeckung nur, was
    dort noch fehlt.
  - **Robustheit:** Ist die Abdeckung nicht lesbar oder scheitert ihr Abruf, läuft der
    Wochenlauf ohne sie weiter (WP-07).
  - **Watchdog:** Die Grenze für den Abruf war schon eine Einstellung des web-api, jetzt auch in
    Compose (`WATCHDOG_FETCH_MINUTES` in der `.env`, Standard 45). Das web-api kennt die Abdeckung
    nicht, ein Zuschlag je Titel entfällt. Das Runbook nennt die Einstellung.
  - **Name im Eintrag:** `coverage_item.name` (zusätzlich zur Spezifikation) gibt dem Titel im
    Abruf einen Namen, bevor Yahoo antwortet.
  - **Batch im Prozess** kennt keine Abdeckung; der Wochenlauf läuft über die Services.
  - **Review (`/code-review high`):** behoben, dass der Abruf der Abdeckung keinen Fortschritt
    meldete (jetzt zählt er mit dem Universum zusammen), dass ein Abbruch die schon
    gespeicherten Titel aus dem Event nahm, dass `set` ohne ISIN die Abdeckung leerte (jetzt nur
    `clear`) und dass bei `DAX_ONLY` MDAX-Titel als Abdeckung kamen. Offen gelassen: Die
    Titelseite ohne NATS zeigt für Abdeckungstitel den Index „-“.

**D2.3 Tageskurse** (WP-06, 11)
- **Test:** `price_run`, `daily_close` (eindeutig je ISIN, Quelle, Tag), `fx_daily`; Sammelabruf
  über `yf.download`, Feiertag ohne neue Kurse, Titel ohne Kurs, Fremdwährung und `GBp`;
  Scheduler im web-api (Handelstage 22:30 `Europe/Berlin`) schickt `marketdata.prices.requested`,
  market-data antwortet mit `marketdata.prices.completed`.
- **Review:** `/code-review high`.
- **Umgesetzt (07.11.2026, auf `main` als `2966508`, CI grün):** wie im Entwurf, dazu:
  - **Kein spätes Abschließen:** `price_run` entsteht mit Ende und Ergebnis in einer Transaktion
    mit den Kursen, braucht also keinen Eintrag in `UPDATABLE_TABLES`.
  - **Währung:** aus früheren Kursen des Symbols, sonst einmal aus `fast_info`; ohne Währung
    fehlt der Kurs. Raten nach der Endung des Symbols wäre falsch (London notiert manche ETFs
    in USD).
  - **Untereinheiten:** `GBp`/`GBX`, `ZAc` und `ILA` durch 100.
  - **Ausfall:** Scheitert der Sammelabruf, wird ein `price_run` mit `failed` gespeichert und
    gemeldet (alle ISINs in `missing`), kein Fehler, keine Wiederholung in Schleife.
  - **Nebenbefund:** `_fx_rate` war „pro Run“ per `lru_cache` gecacht, im dauerhaft laufenden
    market-data-Dienst aber über alle Wochenläufe. Jeder neue Abruf (`YahooFundamentals`)
    leert den Cache jetzt. Die Tageskurse nutzen einen eigenen, ungecachten Abruf.
  - **E2E und lokal:** `WEB_API_PRICE_SCHEDULE` leer, damit der Wegwerf-Stack nichts bei Yahoo
    abruft.
  - **Review (`/code-review high`):** behoben, dass die gespeicherte Hauptwährung (GBP) am
    nächsten Tag als Notierung galt und Pence-Kurse 100-fach zu hoch gespeichert hätte (jetzt
    eigene Spalte `quote_currency`), und dass der Wechselkurs das Datum des letzten Schlusskurses
    statt des angefragten Tages bekam. Offen gelassen: Tageskurse und Wochenlauf teilen den
    Consumer `market-data` und warten aufeinander; ohne Abdeckung entsteht je Handelstag ein
    leerer `price_run`.

**D2.4 ETF-Daten und Stammdaten im Wochenlauf** (WP-04, 07, 10; neu geschnitten am 20.11.2026
nach der [Live-Prüfung](../research/2026-11-depot-datenquellen-und-bankzugang.md#live-prüfung-20112026-für-d24-und-d25):
die Kurse der Bundesanleihen kommen als eigenes Paket D2.5)
- **Test:**
  - Domain (`va_market_data.domain.etf`): Gewichte je Sektor, Land und Anlageklasse aus den
    Positionen (in Prozent, ohne Angabe „-“), die größten Positionen, Fondsdaten (TER in Prozent,
    Fondsvolumen in Mio. der Fondswährung, Ausschüttung, Anbieter, Duration bei Anleihe-ETFs).
  - iShares: Fondsliste des Produkt-Screeners (ISIN → `portfolioId`, TER, Volumen,
    Ausschüttung, Währung) und Positionen je Fonds (`get-product-data`), vollständig
    (`complete`); gekürzte echte Antworten vom 20.11.2026, Aktien- und Anleihe-ETF; falsche
    Struktur ist ein Fehler der Quelle.
  - yfinance `funds_data` für Fonds anderer Anbieter: TER, Anlageklassen, Sektoren, zehn größte
    Positionen, Anbieter (`family`), nicht vollständig; ohne jede Angabe kein Ergebnis (yfinance
    meldet Fehler als leere Antwort).
  - Anwendungsfall `refresh_securities`: je Wertpapier der Abdeckung Stammdaten aus FIRDS (neue
    Zeile nur bei Änderung, sonst die gespeicherten), bei ETFs zuerst iShares, dann yfinance,
    sonst die zuletzt gespeicherte Zusammensetzung; ein Ausfall kostet nur dieses Wertpapier
    (WP-07), ohne Stammdaten steht die ISIN in `missing`.
  - DB: `market_data.etf_composition` (Migration 0021), je ISIN, Quelle und Stand einmal;
    Löschschutz; Positionen spaltenweise als JSONB (ein Anleihe-ETF hat über 4.000).
  - Event `marketdata.securities.updated` (`SecuritiesUpdatedV1`: Stand, `securities[]` als
    `SecurityV1`, `missing[]`), höchstens 50 Wertpapiere je Event; `SecurityV1.etf` (neu,
    optional): Fondsdaten, Gewichte, die zehn größten Positionen und ihre Anzahl, ohne die
    ganze Liste. Der Wochenlauf schickt es vor `snapshot.completed`; scheitert die
    Aktualisierung, läuft er ohne sie weiter. Golden-Schemas, NATS-Rechte (market-data sendet,
    das web-api nicht).
  - Auflösung (`rpc.va.marketdata.securities.resolve`, `GET /api/v1/securities/{isin}`): ein ETF
    bringt seine zuletzt gespeicherte Zusammensetzung mit.
- **Implementierung:** Adapter `IsharesFunds` (`adapters/ishares.py`, Feldnamen am Dateikopf),
  `YahooFunds` (`adapters/yahoo.py`, `FUNDS_FIELDS`), Repository `PostgresEtfStore`,
  `refresh_securities` in `application/securities.py`, Verdrahtung im `RunRequestedHandler`
  (nur mit Abdeckung, also nicht im Batch und nicht mit Replay). OpenAPI-Snapshot und TS-Client
  neu.
- **Bewusst nicht:** Deka (keine Zuordnung ISIN → Datei ohne die Website), Xtrackers (robots.txt),
  Stammdaten sofort bei neuer Abdeckung (kommt mit `coverage.changed` in D3), einheitliche
  Bezeichnungen der Sektoren über die Quellen (die Durchschau in D5 ordnet sie zu).
- **Review:** `/code-review high`.
- **Umgesetzt (20.11.2026, auf `main` als `a313371`, CI grün):** wie im Entwurf, dazu:
  - **Fondsdaten bei der Zusammensetzung:** TER, Volumen, Ausschüttung und Anbieter stehen in
    `etf_composition.facts`, nicht in `security_master`. Sie kommen aus derselben Quelle mit
    demselben Stand wie die Positionen, und das Volumen ändert sich jede Woche; in
    `security_master` entstünde sonst wöchentlich eine Zeile mit der Quelle `firds`.
  - **Vollständig vor frisch:** Fällt iShares aus, gilt die gespeicherte vollständige Liste bis
    31 Tage weiter, auch wenn yfinance frische zehn Positionen liefert (die werden trotzdem
    gespeichert). Danach die frische unvollständige, sonst die zuletzt gespeicherte. Dieselbe
    Regel gilt für die Auflösung (`stored_composition`).
  - **Zeitbudget:** Die Aktualisierung fragt die Quellen höchstens 10 Minuten
    (`REFRESH_BUDGET`), danach gilt das Gespeicherte. Sie läuft vor `snapshot.completed`; ohne
    Grenze könnten hängende Quellen (je Anfrage drei Versuche) den Abruf über die 45 Minuten des
    Watchdogs ziehen.
  - **Fondsliste einmal je Lauf:** `IsharesFunds` liest den Screener (3,8 MB) einmal; scheitert
    er, fragt der Lauf nicht für jeden ETF neu, sondern nimmt yfinance.
  - **Bezeichnungen:** iShares nennt Länder und Sektoren deutsch (Land des Risikos), yfinance
    Sektoren englisch und keine Länder. Die Anlageklassen von yfinance heißen wie bei iShares
    (`Aktien`, `Anleihen`, `Cash`). „Total Net Assets“ von yfinance bleibt ungenutzt
    (unzuverlässig).
  - **Ausschüttung:** nur bei iShares (`useOfProfits`); yfinance nennt sie nicht.
  - **Speicherbedarf (live gemessen am 20.11.2026):** je Woche ein Stand. iShares Core € Corp
    Bond (4.307 Positionen) belegt spaltenweise und von PostgreSQL komprimiert 133 KB (511 KB als
    Text), iShares Core MSCI World (1.295) 44 KB, ein Fonds von yfinance unter 1 KB. Zehn ETFs
    kosten so grob 40 MB im Jahr.

**D2.5 Kurse der Bundesanleihen** (WP-06, 08)
- **Test:**
  - Adapter (`adapters/bundesbank.py`, Feldnamen und URL am Dateikopf): die Links der
    Monatsdateien aus der Seite „Kurse und Renditen“ (`…/JJJJ-MM-excel-data.xlsx`), je Datei ein
    Blatt je Handelstag (`TT.MM.JJJJ`). Das Blatt des angefragten Tages, sonst das jüngste davor;
    hat die Datei des Monats noch keins (am Monatsersten), die des Vormonats. Kopfzeile über
    `ISIN` gefunden, die Spalte „Kurs“ (in Prozent vom Nennwert, ohne Stückzinsen), Fußnoten am
    Ende übersprungen; eine andere Struktur ist ein Fehler der Quelle. Gekürzte echte Datei vom
    20.11.2026 als Fixture (im Test erzeugt).
  - Anwendungsfall `collect_bond_prices`: alle Anleihen der Abdeckung, ein eigener `price_run`
    mit Quelle `bundesbank`, Kurse in `daily_close` mit Notierung `%`; nicht gelistete stehen in
    `missing`; ein Ausfall ist ein `price_run` mit `failed`; ohne Anleihen kein Abruf.
  - `marketdata.prices.completed` additiv: `closes[].percent_of_par` und `price_run_ids` (alle
    Abrufe des Termins); `missing` ohne die Anleihen mit Kurs der Bundesbank. Golden-Schema neu.
- **Bewusst nicht:** andere Anleihen (keine freie Quelle, WP-08: Bankabruf oder Hand), Rendite
  und Zinskurve (D4, Analyse). Bei inflationsindexierten Bundeswertpapieren nennt die Bundesbank
  den Kurs ohne Inflationsanpassung; der Wert eines Bestands braucht die Index-Verhältniszahl
  (D4).
- **Review:** `/code-review high`.
- **Umgesetzt (20.11.2026, auf `main` als `f7cf1a3`, CI grün):** wie im Entwurf, dazu:
  - **Keine Migration:** `daily_close` hat Quelle und Notierung schon; die Kurse der Bundesbank
    stehen dort mit `source = 'bundesbank'` und `quote_currency = '%'`.
  - **Ein Event je Termin:** Yahoo und Bundesbank haben je einen `price_run`, das Event nennt
    beide (`price_run_ids`); `price_run_id` bleibt der Abruf bei Yahoo.
  - **Live geprüft (20.11.2026):** 80 Bundeswertpapiere je Blatt; am Sonntag gilt der Freitag, am
    Monatsersten die Datei des Vormonats.
  - **Review (`/code-review high`):** behoben, dass ein Ausfall der Bundesbank zusätzlich als
    „keine Kurse bis …“ im Log stand. Offen gelassen: Erscheint das Blatt eines Tages erst nach
    22:30, fehlt dieser Tag in `daily_close` (der Lauf nimmt das jüngste Blatt; am 20.11. lag es
    schon um 21:45 vor). Die Datei wird auch geladen, wenn die Abdeckung nur
    Unternehmensanleihen enthält (eine Seite und rund 110 KB je Handelstag). Scheitert das
    Speichern des Abrufs der Bundesbank, stellt der Bus erneut zu, und Yahoo bekommt einen
    zweiten, leeren `price_run`, wie schon in D2.3.

**Fertig, wenn:** die Suche Aktie, ETF und Anleihe findet und der Wochenlauf mit `covered[]`
dieselbe Mail liefert.

#### Stufe D3 – Dienst portfolio, Depots, Erfassung, Verlauf

Spezifikation: [depot/depots.md](depot/depots.md), Grundsatz
[ADR-0013](../adr/0013-depots-im-service-portfolio.md). Geschnitten am 22.11.2026 in sechs
Pakete, in dieser Reihenfolge. Keins ändert Ranking, CSV oder Samstags-Mail.

- **Ausgangslage im Code:** Es gibt drei Fach-Services und das web-api. market-data pflegt die
  Abdeckung bis jetzt per Kommando (`python -m va_market_data.coverage`), meldet Stammdaten
  (`securities.updated`) und Tageskurse (`prices.completed`), die noch niemand liest.
  Migrationen: Track F (F2.1) wartet mit 0022 auf die Abnahme; wer zuerst merged, behält die
  Nummer.
- **Persönliche Daten:** Das Schema `portfolio` steht nicht in `SCHEMAS` (`va_read` und `va_app`
  sehen nichts), Events in `VA_EVENTS` tragen keine Mengen oder Beträge, das web-api liest Depots
  nur per Request/Reply.

**D3.1 Dienst portfolio: Gerüst, Schema, Depots und Depotstände** (DEP-01, 02 ohne Suche, 03, 04,
06, 09, 11; ADR-0013)
- **Test:**
  - Domain (`va_portfolio.domain`): Depot (`depot`/`watchlist`), Depotstand mit fortlaufender
    Version, Positionen je ISIN einmal (Menge `Decimal` > 0, Einheit `pieces` oder `nominal` bei
    Anleihen, Einstand in EUR, Notiz), Kasse in EUR; eine Beobachtungsliste hat keine Mengen und
    keine Kasse; ungültige ISIN, doppelte ISIN und negative Mengen sind Fehler; Speichern auf eine
    veraltete Basisversion ist ein Konflikt.
  - DB: Schema `portfolio` mit `depot`, `depot_version`, `depot_status`, `holding_snapshot`,
    `holding_line`, `cash_line`, `outbox`, `inbox`; Löschschutz; `va_portfolio` darf nur dort
    lesen und anfügen; `va_read` und `va_app` sehen nichts; Mengen als `numeric`.
  - RPC `rpc.va.portfolio.depots.list`, `.create`, `.get`, `.update`, `.archive`, `.restore`,
    `rpc.va.portfolio.holdings.get` (mit Version), `.save` (Basisversion, Fehler `conflict`),
    `.history`; jede Anfrage mit `user_id`, ein fremdes Depot ist `not_found`; Golden-Schemas.
  - Event `va.portfolio.depot.changed` (depot_id, owner_user_id, version, Art der Änderung, keine
    Inhalte); NATS-Rechte: Nutzer `portfolio` sendet nur `va.portfolio.>`, antwortet auf
    `rpc.va.portfolio.>`, das web-api fragt.
  - Löschen auf Wunsch: `erase_user` für alle Tabellen des Schemas mit Outbox und Inbox, wie in
    `identity` (D1.6).
- **Implementierung:** neues Workspace-Mitglied `services/portfolio` nach dem Rezept in CLAUDE.md
  (pyproject, Tests, Coverage, import-linter, Dockerfile-Stufe, Image `va-portfolio` in der CI),
  Dienst in den Compose-Dateien, Rolle in `src.db.migrate` (`VA_PORTFOLIO_PASSWORD`), NATS-Nutzer
  (`NATS_PORTFOLIO_PASSWORD`), Runbook.
- **Review:** `/code-review high`, `/security-review` (neue Rolle, persönliche Daten).
- **Umgesetzt (22.11.2026, auf `main` als `2630999`, CI grün):** wie im Entwurf, dazu:
  - **Migration 0023:** Track F hat 0022 (F2.1) zuerst gemergt; `portfolio` folgt darauf.
  - **Noch kein Consumer:** portfolio liest in D3.1 keine Events. Der NATS-Nutzer darf nur den
    Stream anlegen, eigene Events senden und auf `rpc.va.portfolio.>` antworten; einen Consumer
    bekommt er mit den Kopien von Stammdaten und Kursen (D3.4).
  - **Konflikte ohne Sperre:** `va_portfolio` hat kein UPDATE-Recht, also kein
    `SELECT … FOR UPDATE`. Zwei gleichzeitige Speicherungen auf dieselbe Basis scheitern an der
    Eindeutigkeit von (depot_id, version); die zweite bekommt `conflict` mit der neuesten Version.
  - **Outbox:** Jede Änderung schreibt Daten und Event in einer Transaktion; der Dienst leert die
    Outbox gleich danach und im Takt von 30 Sekunden (falls NATS kurz weg war).
  - **Archiviert heißt schreibgeschützt:** Name und Depotstand ändern sich erst nach dem
    Wiederherstellen (Fehler `archived`), lesen geht weiter.
  - **Löschen:** `python -m src.erase_user` löscht Depots und Konto zusammen, die Depots zuerst
    (dafür braucht es die ID); `identity.erasure_log` nennt die Zeilen beider Schemas.
    `va_web_api.admin erase-user` bleibt für das Konto allein.
  - **Fehlercodes:** `RpcErrorV1.code` kennt dazu `not_found` und `archived`; das ändert die
    Golden-Schemas aller Antworten (additiv).
  - **E2E:** Der Wegwerf-Stack startet portfolio mit Rolle und NATS-Nutzer; das web-api fragt
    es erst ab D3.2.
  - **Worker:** `python -m src.worker` startet portfolio nicht (ADR-0013: nur mit eigener Rolle).
  - **Review (`/code-review high`, `/security-review`):** behoben, dass der Takt der Outbox nach
    dem Stopp weiterlief (er endet jetzt mit dem Bus, `NatsBus.closing`) und dass die Depotliste
    alle Positionen lud, um sie zu zählen (`DepotStore.summary`). Offen gelassen: Der Verlauf lädt
    alle Depotstände mit ihren Positionen (für den Unterschied je Version); Seiten oder ein
    Zeitfenster bekommt er mit der Oberfläche (D3.6). Die Sicherheitsprüfung fand nichts.

**D3.2 Endpunkte im web-api** (DEP-01, 03, 06; Tests und Abnahme aus depots.md)
- **Test:** `GET`/`POST /api/v1/depots`, `GET`/`PUT /depots/{id}`, `…/archive`, `…/restore`,
  `GET`/`PUT /depots/{id}/holdings` (`ETag` und `If-Match`, 409 bei Konflikt, 428 ohne
  `If-Match`), `GET /depots/{id}/history`; fremdes Depot 404, ohne portfolio 503; Einträge in
  `test_authz.py`; WebSocket: `depot.changed` an `user:<id>` des Besitzers; `/me/export` mit den
  eigenen Depots.
- **Review:** `/code-review high`, `/security-review`.
- **Umgesetzt (22.11.2026, auf `main` als `f8f557a`, CI grün):** wie im Entwurf, dazu:
  - **Echte Sitzung:** `depot_owner` verlangt sie auch im Übergang ohne Sitzungspflicht (Depots
    gehören einer Person, nicht `LAN_USER`), mit Einmal-Passwort 403. Die Prüfung hängt am Router,
    läuft also vor Body und Ports (401 vor 422 und 503).
  - **Fehler:** `not_found` → 404, `archived` und `conflict` → 409 (mit der neuesten Version im
    Text), `invalid` → 422 mit der Meldung von portfolio; ohne `If-Match` 428, ohne Zahl 400.
  - **Export:** neuer Befehl `portfolio.depots.export`; ist portfolio eingerichtet, aber nicht
    erreichbar, antwortet `/me/export` mit 503 statt mit einem halben Export. Ohne NATS
    (`make api`) gibt es keine Depots, der Export hat dann eine leere Liste.
  - **Test der Kette:** `tests/test_depots_api.py` verbindet das web-api über `LocalCaller` mit
    den echten Handlern von portfolio, ohne NATS.
  - **Zielallokation und Import** bleiben bei D3.5 und später; die Tabelle in depots.md nennt sie.

**D3.3 Abdeckung aus portfolio** (WP-09, 13 teilweise)
- **Test:** portfolio meldet die Menge aller Wertpapiere aktiver Depots und Beobachtungslisten
  (`va.portfolio.coverage.changed`, nur bei Änderung, ohne Nutzer und Mengen, Contract-Test);
  market-data löst neue ISINs auf, bildet die Symbole (`coverage_symbols`), speichert eine neue
  `coverage_version` und frischt die Stammdaten der neuen Wertpapiere sofort auf
  (`securities.updated`); das Kommando bleibt für Tests und Notfälle.
- **Review:** `/code-review high`.
- **Umgesetzt (22.11.2026):** wie im Entwurf, dazu:
  - **Nur ISINs:** Das Event nennt nur die sortierte Menge der ISINs. Anlageklasse und Listings
    bestimmt market-data (eigene Wertpapiere, sonst FIRDS und OpenFIGI), nicht portfolio.
  - **Auch ohne Änderung:** portfolio meldet die ganze Menge beim Start und täglich. So kommt eine
    verlorene Meldung an, und eine ISIN, die market-data einmal nicht auflösen konnte, bekommt
    einen neuen Versuch. Eine Meldung, die älter ist als die jüngste Fassung, ändert nichts
    (Zustellung nach einem Fehler in anderer Reihenfolge); gespeichert wird der Zeitpunkt der
    Meldung.
  - **Reihenfolge in portfolio:** Die Menge liest und meldet `add_coverage` unter einer
    Transaktionssperre (`pg_advisory_xact_lock`). Bei gleichzeitigen Änderungen nennt so die
    jüngste Meldung die jüngste Menge.
  - **Eigene Transaktion:** Das Event entsteht nach der Änderung, nicht in ihrer Transaktion
    (sonst bräuchte die Speicherung die Sperre). Geht es dazwischen verloren, holt es die nächste
    Meldung nach.
  - **WP-13 teilweise:** Sofort kommen nur die Stammdaten; Kurs und Fundamentaldaten einer neuen
    Aktie kommen mit dem nächsten Tageskurs bzw. Wochenlauf. Den sofortigen Abruf
    (`marketdata.coverage.fetched`) gibt es noch nicht.
  - **Keine Migration**, nichts Neues in der `.env`. Der Consumer `market-data` bekommt den Filter
    `va.portfolio.coverage.changed` beim Start (das Recht dazu hat der Dienst).
  - **Review (`/code-review high`):** behoben, dass zwei Testmodule `test_coverage.py` hießen (pytest
    brach beim Sammeln ab), und dass eine Meldung mit vielen neuen ISINs den Consumer von
    market-data unbegrenzt belegte (jetzt `RESOLVE_BUDGET`, 5 Minuten, der Rest mit der nächsten
    Meldung). Das Runbook nennt den Übergang vom Kommando. Offen gelassen, weil die tägliche Meldung
    es binnen eines Tages behebt:
    - Worker und Batch über NATS lesen den Consumer `market-data` ohne Handler für die Abdeckung
      und bestätigen ihre Meldungen ungelesen.
    - Eine unveränderte Meldung hinterlässt keinen Zeitpunkt. Eine ältere, später erneut
      zugestellte Meldung kann deshalb noch gelten.

**D3.4 Bewertung der Depots** (DEP-07, 13, WP-11)
- **Test:** portfolio liest `securities.updated` und `prices.completed` in seine Kopien
  (`security_view`, `price_view`, dazu die Währungskurse); Depotwert = Menge × letzter Kurs in EUR,
  Anleihen Nennwert × Kurs / 100, Kasse dazu; fehlender Kurs sichtbar (kein stilles 0), mit
  Kursdatum und Quelle; Einstand und Differenz je Position und Depot; „wird geprüft“ ohne
  Stammdaten. In `GET /depots` und `GET /depots/{id}`.
- **Review:** `/code-review high`.
- **Umgesetzt (22.11.2026):** wie im Entwurf, dazu:
  - **Migration 0025:** F2.2 hat 0024 zuerst gemergt. Neu sind `security_view` (mit dem ganzen
    `SecurityV1` für die Analyse in D5), `price_view` und `fx_view`, nur zum Anfügen, nur für
    `va_portfolio`. Gültig ist je ISIN bzw. Währung das Jüngste; ein spät zugestelltes älteres
    Event überschreibt nichts.
  - **Consumer `portfolio`** (Rechte in `nats.conf`) über den `ReliableBus` mit der Inbox im Schema
    `portfolio`. Keine Folge-Events: Die Bewertung entsteht bei jeder Anfrage aus den Kopien.
  - **Quelle je Kurs:** `DailyCloseV1.source` (optional, `yahoo`/`bundesbank`), gesetzt von
    market-data, angezeigt je Position (DEP-07).
  - **Rechenregeln:** Werte auf Cent gerundet; ein Prozentkurs je Stück oder ein Stückkurs auf
    Nennwert ergibt keinen Wert (`missing = unit`). Ohne Kurs `price`, ohne Währungskurs `fx`. Das
    Depot zählt sie (`unvalued`, `complete`) und zeigt den Wert der übrigen plus Kasse.
    `price_date` ist der älteste Kurs der bewerteten Positionen. Es zählt der jüngste Währungskurs,
    nicht der vom Tag des Kurses.
  - **Liste ohne Positionen:** `GET /depots` trägt die Summen, `GET /depots/{id}` jede Position. Der
    Export bleibt ohne Bewertung (nur Erfasstes). Sind die Kopien nicht lesbar, fehlt nur
    `valuation`.
  - **Startwerte:** Ein neuer Consumer liest die Events, die noch im Stream liegen, soweit sie
    nicht älter als ihr Höchstalter sind (Kurse 24 h, Stammdaten 7 Tage); der Rest kommt mit dem
    nächsten Tageskurs bzw. Wochenlauf.
  - **NAS:** `docker compose restart nats` nach dem Update (neue Rechte in `nats.conf`), nichts
    Neues in der `.env`.
  - **Review (`/code-review high`):** behoben, dass das web-api die Anlageklassen doppelt führte
    (jetzt `AssetClass` aus dem Contract) und Differenzen nicht auf Cent rundete. Offen gelassen:
    Ein Kurs, den market-data nicht mehr liefert (`missing[]`), bleibt der letzte; das Alter zeigt
    `price_date`, warnen wird HIN-D01 (D5). Die Liste lädt je Depot den neuesten Depotstand
    (Seiten mit D3.6). Der Worker würde wie bei D3.3 die Events des Consumers `portfolio` ungelesen
    bestätigen.

**D3.5 Datei im eigenen Format** (DEP-05)
- **Test:** CSV `isin;menge;einstand;notiz` (`;`, Dezimalkomma, BOM erlaubt, höchstens 1 MB als
  JSON mit `content_base64`); Abgleich neu, geändert, entfällt, nicht erkannt; Übernehmen mit
  `If-Match`; Export der Positionen im selben Format.
- **Review:** `/code-review high`, `/security-review` (Datei-Upload).
- **Umgesetzt (22.11.2026):** wie im Entwurf, dazu:
  - **640 KiB statt 1 MB:** Base64 im JSON muss unter 1 MB bleiben, der Grenze von nginx
    (`client_max_body_size`) und NATS (`max_payload`). Die Datei hat höchstens 1000 Datenzeilen,
    abgelehnte mitgezählt, sonst passte der Abgleich nicht durch NATS. Im Abgleich sind Notizen auf
    120 Zeichen gekürzt (1000 geänderte Positionen mit langen Notizen vorher und nachher). Ein
    Test schickt die größte erlaubte Datei über echtes NATS.
  - **Nachsichtig lesen, nie still:**
    - Spalte `einheit` optional, Kopfzeile optional (dann in beliebiger Reihenfolge).
    - Windows-1252, wenn UTF-8 nicht passt (so speichert Excel).
    - `1.234` ohne Komma ist mehrdeutig und wird abgelehnt.
    - Übernommen wird nur eine Datei ohne abgelehnte Zeile; Kasse und Einheit bleiben.
  - **Herkunft:** Depotstand mit `source = import`, `source_ref` = SHA-256 der Datei.
  - **Endpunkte:** `POST /depots/{id}/import/preview`, `POST /depots/{id}/import` (`If-Match`,
    428, 409, 422 bei abgelehnten Zeilen), `GET /depots/{id}/holdings/csv?version=`. Das web-api
    prüft Base64 und Größe (413); das Format kennt nur portfolio (RPC
    `portfolio.holdings.import.preview`, `.import`, `.file`).
  - **Sicherheit:**
    - Der Dateiname der Antwort ist `depot-<id>-v<version>.csv`, nie der Depotname, und das
      web-api prüft ihn noch einmal.
    - Notizen, die wie eine Formel beginnen, bekommen im Export ein `'`.
    - Der hochgeladene Dateiname wird nur angezeigt.
  - **Review (`/code-review high`, `/security-review`):** Das Sicherheitsreview fand nichts.
    Behoben: eine Kopfzeile mit unbekannter Spalte ergab eine abgelehnte Datenzeile statt einer
    klaren Meldung, und abgelehnte Zeilen zählten nicht zur Grenze von 1000 Zeilen. Offen, schon
    seit D3.2: `/me/export` schickt alle Depotstände in einer Antwort über NATS (1 MB). Viele
    Importe großer Depots können das sprengen, dann antwortet der Export mit 503. Abhilfe später:
    den Export je Depot holen oder `max_payload` anheben. Gelöst mit D10.3 (Export in Seiten).

**D3.6 Oberfläche „Meine Depots“** (DEP-01 bis 07, 09, 11, 13)
- **Test:** Startseite nach dem Login mit Kacheln (Name, Wert, Stand); Depot-Detail mit Positionen
  (Bearbeiten, Wertpapier über die Suche), Verlauf und Import; Konflikt zeigt eine Rückmeldung;
  Playwright im E2E-Stack: ein Nutzer legt ein Depot an, der Wert stimmt, ein zweiter Nutzer
  sieht es nicht.
- **Review:** `/code-review high`.
- **Entwurf (27.11.2026):**
  - **Routen:**
    - `/depots` („Meine Depots“) und `/depots/:depotId`, beide nur mit echter Sitzung
      (`ownerGuard`, mit Einmal-Passwort zum Konto).
    - `/` führt Angemeldete zu `/depots`, sonst zum Ranking; nach der Anmeldung ohne Rücksprung
      ebenfalls `/depots`.
    - „Depots“ steht in der Navigation vorn, nur mit Anmeldung.
  - **Meine Depots:**
    - Je Depot eine Karte: Name, Art, Wert mit Stand (ältester Kurs), Zahl der Positionen.
    - Hinweise „unvollständig“ (Positionen ohne Wert) und „wird geprüft“.
    - Archivierte nur auf Wunsch.
    - „Neues Depot“ öffnet einen Dialog (Name, Art, Beschreibung) und führt zum neuen Depot.
  - **Depot:**
    - Kennzahlen Wert, Kasse, Einstand, Differenz.
    - Positionen als Tabelle: Wertpapier, Menge, Kurs mit Datum und Quelle, Wert, Einstand,
      Differenz; ein fehlender Wert mit Grund.
    - „Bearbeiten“ ändert den Depotstand im selben Blatt: Menge, Einheit, Einstand, Notiz,
      Kasse, Wertpapier über die Suche. Gespeichert wird mit `If-Match`; ein Konflikt zeigt
      eine Rückmeldung mit „Neu laden“.
    - „Datei“: CSV herunterladen; eine Datei wählen zeigt den Abgleich (neu, geändert,
      gleich, entfällt, nicht erkannt). „Übernehmen“ geht nur ohne abgelehnte Zeilen.
    - „Verlauf“: alle Depotstände mit Herkunft und Unterschied.
    - Umbenennen, Archivieren (mit Rückfrage) und Wiederherstellen.
  - **Bausteine:**
    - Pipes `eur` (Betrag aus dem Dezimal-String der API) und `dec` (Menge, Kurs) in
      `format.ts`, im Styleguide ergänzt.
    - Die Texte der Depot-Seiten stehen in `depots/controls.ts`, nicht im Start-Bundle;
      neue Begriffe in der Gruppe „Depots“ des Glossars.
  - **Ohne Live-Aktualisierung:** Die Seiten laden nach eigenen Aktionen nach. Das Topic
    `user:<id>` abonniert das UI noch nicht (später mit den Hinweisen, D5).
  - **E2E:** Ein Nutzer legt ein Depot mit Kasse an, der Wert ist die Kasse. In der
    Replay-Fixture gibt es keine Tageskurse, eine Position zeigt deshalb „Kurs fehlt“. Ein
    zweiter Nutzer (über die Nutzerverwaltung angelegt) sieht das Depot nicht. Die neuen Routen
    kommen in die axe-Prüfung.
- **Umgesetzt (27.11.2026):** wie im Entwurf, dazu:
  - **Start-Bundle:** `mat-select` hätte das Start-Bundle um 9 kB über die Grenze von 500 kB
    gehoben (Overlay und A11y teilt es mit der Hülle). Die Einheit ist deshalb ein natives `select`
    mit `matNativeControl`. Das Start-Bundle wächst um 3 kB auf 496 kB (Icons, Routen, Guards und
    die Request-Bausteine der Depot-Seiten aus `common.gen.ts`).
  - **Feldfehler** als `span.field-error`, nicht `mat-error`: Die Felder haben kein Formular-Control.
  - **Zahlen im Feld:** Dezimalkomma und Tausenderpunkte (`parseAmount`). An die API gehen sie als
    Text mit Punkt, Anzeige über die neuen Pipes `eur` und `dec`.
  - **Nach der Anmeldung** ohne Rücksprung führt `safeNext` zu `/`; dort wählt `startGuard`
    „Meine Depots“, ohne Anmeldung das Ranking. Abmelden ohne Sitzungspflicht führt weiter zum
    Ranking.
  - **Glossar:** neue Gruppe „Depots“ (Depot, Beobachtungsliste, Wertpapier, Menge,
    Schlusskurs, Wert, Kasse, Einstand, Differenz, Stand, Positionen, Depotstand,
    unvollständig, wird geprüft). „Schlusskurs“, weil `price` schon der Kurs im Ranking ist.
  - **Review (`/code-review high`):** behoben, dass der Editor seine Eingaben verwarf, sobald das
    Depot nachlud (etwa nach „Umbenennen“ während des Bearbeitens), und dass die Kasse kein Minus
    zuließ (Dispo, der Vertrag erlaubt es). Offen gelassen: Die Seiten aktualisieren sich nicht von
    selbst, wenn ein anderer Tab speichert; „Speichern“ meldet das als Konflikt.

**Fertig, wenn:** ein Nutzer ein Depot anlegt, der Wert stimmt und fremde Depots unsichtbar sind.

#### Stufe D4 – Analyse: Einordnung, ETF, Anleihen, Depot

Spezifikation: [depot/analyse.md](depot/analyse.md) (ohne die Hinweise, die sind D5). Geschnitten
am 27.11.2026 in sechs Pakete, in dieser Reihenfolge. Ranking, Report-CSV, Samstags-Mail, Backfill
und Replay-Regression bleiben gleich (Golden-Master, Replay-Fixtures).

- **Ausgangslage im Code:**
  - market-data schickt die Aktien der Abdeckung in `covered[]`, scoring liest sie noch nicht.
  - portfolio bewertet Depots aus Kursen und Stammdaten, kennt aber keine Scores.
  - Migration: die nächste freie ist 0027 (F2.3 hat 0026).
- **Referenzuniversum:** DAX/MDAX für alle Titel (offene Frage 4 der Spezifikation, bis dahin
  so). Weitere Universen kommen über das Rezept „Neues Universum“.

**D4.1 Einordnung in scoring** (ANA-01 bis 03)
- **Test:** reine Funktion `place()` in `va_scoring.domain` mit den Eigenschaften aus analyse.md:
  - Ein Kandidat mit den Kennzahlen eines Referenztitels landet neben ihm.
  - Besser als alle: höchster Rang bei n+1 Werten, schlechter als alle entsprechend.
  - Die Ränge der Referenztitel ändern sich nicht.
  - Negative Multiples, Mindestanteil, Composite nur mit beiden Teilscores, Branchenregel und
    Value-Trap wie im Ranking; ohne Score `reason`.
  - Golden-File mit eingefrorenem Universum und drei Kandidaten (deutsch, US, Bank).
- **Kandidaten:** `covered[]` und die Universumstitel unter dem Größenfilter (`below_size_filter`).
- **Event:** `scoring.run.completed` bekommt `placements[]` (`PlacementV1`, additiv) mit ISIN aus
  `snapshot.isins`. Die Ranking-Zeilen bekommen `isin` und `composite_percentile` (additiv, nicht
  in `to_flat`, die CSV bleibt gleich).
- **Speicher:** `scoring.placement` (Migration 0027, nur anfügen). notification und web-api
  ignorieren die neuen Felder.
- **Golden-Master:** Mail, CSV und Replay-Fixtures sind unverändert.
- **Review:** `/code-review high`.
- **Umgesetzt (27.11.2026):** wie im Entwurf, dazu:
  - `va_scoring.domain.placement`: `place()` je Kandidat allein in „Referenz plus dieser eine“,
    mit `_industry_rule_inputs`, `_percentile_rank`, `_composite_mean` und `_momentum_trap` aus
    `score()`; `composite_percentiles()` für die Ranking-Zeilen.
  - Kandidaten sind alle Universumstitel unter dem Größenfilter, nicht nur die in Depots: scoring
    kennt die Depots nicht, und die Abdeckung enthält nur Titel außerhalb des Universums.
  - Die Einordnung kostet nie den Lauf (Fehler: ohne `placements[]`, Speichern: Warnung).
  - Tests: `services/scoring/tests/test_placement.py`, `tests/test_golden_placement.py`
    (Replay-Fixture vom 30.10. und drei Kandidaten), Handler, Contract (`TestPlacement`, Schema
    additiv), DB (`tests/db/scoring/test_repository.py`).
  - Einen Rescore gibt es in scoring noch nicht; kommt er, braucht er die Kandidaten getrennt in
    `scoring.input_snapshot`.
  - **Review (`/code-review high`):** behoben, dass eine ISIN ohne die Form einer ISIN den ganzen
    Lauf gekostet hätte (`snapshot.isins` ist nicht geprüft, die Ranking-Zeile schon; jetzt fehlt
    nur die ISIN dieser Zeile) und dass eine ungültige Einordnung alle anderen mitnahm. Offen
    gelassen: `placements[]` hat keine Obergrenze, das Event wächst mit der Abdeckung. Gemessen
    mit der Replay-Fixture: Ranking rund 146 KB, je Einordnung rund 0,6 KB, NATS nimmt 1 MB, also
    Platz für über 1000 Aktien; zusammen mit der Größe von `covered[]` im Snapshot prüfen.

**D4.2 Scores im Depot** (ANA-01, 04 teilweise)
- **Test:**
  - portfolio liest `scoring.run.completed` in `score_view` (je Bewertungslauf und ISIN, aus
    Ranking-Zeilen und Einordnungen).
  - Die Bewertung des Depots trägt je Aktie Value, Quality, Composite, Composite-Perzentil,
    Value-Trap mit Grund, „unter dem Größenfilter“ oder „außerhalb des Referenzmarkts“ und den
    Bewertungslauf.
  - UI: Spalten im Depot, Link ins Titel-Detail für Universumstitel.
  - Abnahme von D4: Eine Aktie aus DAX/MDAX zeigt im Depot dieselben Scores wie im Ranking.
- **Review:** `/code-review high`.
- **Umgesetzt (27.11.2026):** wie im Entwurf, dazu:
  - Consumer `portfolio` mit `va.scoring.run.completed` (`ScoringRunCompletedHandler`), der
    bestehende durable Consumer wird beim Start angeglichen; `nats.conf` braucht nichts Neues.
  - `score_view` (Migration 0028, nur anfügen): alle Ranking-Zeilen und Einordnungen mit ISIN, je
    ISIN gilt der jüngste Bewertungslauf (`DISTINCT ON`, nach `scoring_run_id`). Ohne ISIN lässt
    sich eine Zeile keiner Position zuordnen und fällt weg.
  - `Score` in `va_portfolio.domain.valuation`, `Market.scores`, `PositionValue.score`; auch eine
    Beobachtungsliste trägt Scores. Contract `PositionScoreV1` (additiv in `PositionValueV1`),
    web-api `PositionScore`, OpenAPI-Snapshot und TS-Client neu (nur hinzugefügt).
  - `reference`: `universe` (mit Rang), `below_size_filter`, `outside`. Bei Ranking-Zeilen ohne
    Composite rechnet portfolio den Grund wie scoring (`score_reason`).
  - UI: Spalten Composite (mit Perzentil und Value-Trap), Value, Quality; Universumstitel führen
    ins Titel-Detail, sonst ein Hinweis „außerhalb DAX/MDAX“ oder „unter dem Größenfilter“;
    ohne Scores ein Strich mit Tooltip. Glossar: „Perzentil“ (`composite_percentile`).
  - Tests: `services/portfolio/tests/test_depot_scores.py` (Kopie, jüngster Lauf, Abnahme gegen
    die Ranking-Zeile), Domain, DB (`tests/db/portfolio/test_market.py`), API, UI, E2E
    (`tests/e2e/test_chain.py`: SAP im Depot mit den Werten des Rankings, durch den ganzen Stack).
  - Nach dem Update: Der angeglichene Consumer liest nur Events, die danach kommen. Scores im
    Depot gibt es also erst mit dem nächsten Bewertungslauf, sofort mit einem Lauf aus dem UI.
  - **Review (`/code-review high`):** behoben, dass der Tooltip das Datum von Hand formatierte
    (jetzt `formatDate` mit `DAY`). Offen gelassen, nur dokumentiert: Scores erst nach dem
    nächsten Bewertungslauf (oben).

**D4.3 ETF und Anleihen rechnen** (ANA-05 bis 07)
- **Test:** reine Funktionen in `va_portfolio.domain`:
  - ETF: laufende Kosten (Wert × TER), Struktur aus den Stammdaten, Durchschau,
    Überschneidung, Look-through-Score ab 50 % bewertetem Gewicht; „mindestens“ bei
    unvollständigen Listen.
  - Anleihen: Stückzinsen nach Zinsmethode, Rendite bis Fälligkeit (Bisektion), modifizierte
    Duration, Kupontermine. Sonderformen ohne Rendite.
  - Beispielrechnungen gegen nachgerechnete Werte (Bundesanleihe).
- **Review:** `/code-review high`.
- **Umgesetzt (27.11.2026):** `va_portfolio.domain.funds` und `va_portfolio.domain.bonds`, ohne
  Migration, API oder UI (das kommt mit D4.4 und D4.5). Nachgerechnet von Hand:
  - Kurs 100 an einem Kupontermin: Rendite = Kupon, keine Stückzinsen.
  - 5 % über zwei Jahre zu 98,16661: Rendite 6 %, Macaulay 1,95195, modifiziert 1,84146.
  - Bund 2,6 % 15.08.2033 am 20.11.2026: Stückzinsen 2,6 × 97/365 (ACT/ACT ICMA); der Preis
    aus der gefundenen Rendite ergibt wieder den Dirty-Preis.
  - Nullkupon: (100 / Kurs) ^ (1 / Jahre) − 1; 30E/360 mit 230 Tagen.
  - Annahmen (FIRDS ohne Kupontermine und Zinsmethode) und Sonderformen in
    [analyse.md](depot/analyse.md#anleihen).
  - **Review (`/code-review high`):** ergänzt, dass ein Kurs außerhalb der Grenzen der
    Bisektion einen Grund bekommt (`out_of_range`) statt still keine Rendite.

**D4.4 Depot-Analyse** (ANA-08 bis 10)
- **Test:**
  - `analyze()`: Wert und Gewichte, Allokation nach Anlageklasse, Sektor, Land und Währung (mit
    Durchschau, sonst „ohne Durchschau“), Konzentration (größter Titel, Top 5, effektive Zahl),
    Qualität wertgewichtet mit Abdeckung und Fünfteln, Kosten, Anleihen, Datenlage.
  - Beispieldepots als JSON-Fixtures mit Golden-Files.
  - `analysis_run` (Migration, nur anfügen), neu gerechnet bei neuem Depotstand, neuen Kursen,
    neuem Bewertungslauf, neuen Stammdaten.
  - `portfolio.analysis.completed` (ohne ISINs und Beträge); `GET /depots/{id}/analysis`.
- **Review:** `/code-review high`, `/security-review` (neues Event, neue Endpunkte).
- **Umgesetzt (27.11.2026), neu geschnitten:** `analyze()` in `va_portfolio.domain.analysis`,
  RPC `portfolio.depots.analysis` (`DepotAnalysisV1`), `GET /depots/{id}/analysis` (echte Sitzung,
  fremdes Depot 404, ohne Marktdaten 503), OpenAPI-Snapshot und TS-Client neu (nur hinzugefügt).
  - **Verschoben nach D5:** `analysis_run` und `portfolio.analysis.completed`. Die Analyse
    rechnet wie die Bewertung bei jeder Anfrage, ist also immer auf dem Stand von Depotstand,
    Kursen, Bewertungslauf und Stammdaten (ANA-10). Gespeicherte Läufe und die Meldung an die
    Tabs braucht erst der Lebenszyklus der Hinweise. So kommt D4.4 ohne Migration und ohne
    neues Event aus.
  - `PlacementV1.sector` (additiv, Schema-Golden `scoring.run.completed`) und `Score.sector`:
    Sektor der Aktien außerhalb von DAX/MDAX für die Allokation.
  - Eingabe aus `security_view` (ganzes `SecurityV1`, `MarketReader.security_payloads`):
    ETF-Daten mit den zehn größten Positionen, Anleihe mit Kupon, Fälligkeit und CFI;
    `va_portfolio.application.analysis`. Die Scores der Positionen der ETFs kommen aus
    `score_view`, auch für Titel, die nicht im Depot stehen.
  - Ein Test hält Dataclasses der Domain und `DepotAnalysisV1` feldgleich
    (`services/portfolio/tests/test_depot_analysis_rpc.py`).
  - Tests: `test_analysis.py` (von Hand nachgerechnetes Depot), `tests/test_golden_analysis.py`
    (vier Beispieldepots unter `tests/fixtures/analysis/`, Golden-Files unter
    `tests/golden/analysis/`), RPC, DB, API.
  - **Review:** `/security-review` ohne Befund (Besitz geprüft wie bei `depots.get`, nur
    gebundene Parameter, keine Daten anderer Depots, keine neuen NATS-Rechte).
    `/code-review high`: behoben, dass eine Position eines ETF mit einer Kennung ohne die Form
    einer ISIN (Futures, Kasse; `EtfHoldingV1.isin` ist nicht geprüft) die ganze Analyse mit
    einem Validierungsfehler abgebrochen hätte; sie zählt jetzt wie ohne ISIN.

**D4.5 Ansicht „Analyse“** (ANA-04, 05, 07, 08, 09)
- **Test:** im Depot ein Bereich „Analyse“: Allokation, Konzentration, Qualität, Kosten,
  Anleihen, Datenlage, jede Zahl mit Stand und „keine Daten“ statt Ersatzwert;
  Score-Verlauf je Aktie; Playwright mit axe.
- **Review:** `/code-review high`.

- **Umgesetzt (27.11.2026, D4.5):** `AnalysisPanel` unter den Positionen eines Depots (nicht
  bei Beobachtungslisten, nicht beim Bearbeiten), lädt neu mit jedem Depotstand.
  - Qualität (Composite, Value, Quality, Abdeckung, Value-Traps, Fünftel, Look-through-Score je
    ETF), Allokation (Anlageklasse, Währung, Sektor, Land), Konzentration, Kosten, Anleihen
    (Rendite, Duration, nächster Kupon, Sonderform, Fälligkeitsprofil), Datenlage.
  - „keine Daten“ statt Ersatzwerten, „mindestens“ bei unvollständigen ETF-Listen; Länder per
    `Intl.DisplayNames` (ohne Bundle-Kosten), Sektoren über `sectorName`.
  - Texte in `depots/controls.ts` (nachgeladen); Start-Bundle 496,54 kB.
  - Tests: `analysis-panel.spec.ts` (Werte, Beschriftungen, „keine Daten“, „mindestens“,
    Fehler ohne Marktdaten, Tooltips und Spaltenköpfe), Playwright: Datenlage im E2E-Depot; axe
    prüft `/depots/:id` mit der Analyse.
  - Offen: Score-Verlauf für Aktien außerhalb von DAX/MDAX (ANA-04, braucht einen Endpunkt über
    `score_view`); für Titel aus DAX/MDAX steht er im Titel-Detail.

**D4.6 Neue Aktie sofort einordnen** (WP-13, Rest)
- **Test:** market-data holt die Fundamentaldaten neu abgedeckter Aktien gleich
  (`marketdata.coverage.fetched`), scoring ordnet sie gegen den letzten Bewertungslauf ein
  (`scoring.placements.updated`), portfolio übernimmt sie. Ranking und Mail bleiben gleich.
- **Review:** `/code-review high`.
- **Umgesetzt (27.11.2026):** wie im Entwurf, dazu:
  - market-data: `fetch_added` (höchstens 10 Aktien je Meldung, zwei Minuten, nur Aktien
    außerhalb des Universums des jüngsten Abrufs), jede gleich gespeichert in
    `market_data.coverage_fetch` (Migration 0031, nur anfügen, ganzes `FundamentalsV1`). Nicht in
    `fetch_run`: Sonst verwendete der nächste Lauf den sofortigen Abruf als Abruf des Tages.
  - Der Handler meldet die sofort geholten Aktien auch, wenn das Auffrischen der Stammdaten
    scheitert; ein Ausfall kostet nur die sofortige Einordnung.
  - scoring: `CoverageFetchedHandler` mit `latest_reference` (jüngster Bewertungslauf ohne
    Rescores, seine Eingangsdaten, sein Profil); `_to_placements` teilt die Prüfung je Zeile mit
    dem Wochenlauf. portfolio: `PlacementsUpdatedHandler`.
  - Consumer `scoring` und `portfolio` je ein Subject mehr; `nats.conf` deckt beides schon ab.
  - Tests: `test_coverage_fetch.py` (market-data), `test_placements_updated.py` (scoring),
    `test_depot_scores.py` (portfolio), DB, Contracts.
  - **Review (`/code-review high`):** ohne Befund in der Sache. Geprüft: In-Progress-Acks decken
    den längeren Handler, `added` enthält nur neue oder geänderte Einträge (eine tägliche Meldung
    ohne Änderung holt nichts), eine erneute Zustellung holt nichts doppelt. Offen gelassen: Mit
    `UNIVERSE=DAX_ONLY` (Testbetrieb) speichert der Lauf nur den DAX als Universum; MDAX-Titel in
    Depots würden dann sofort geholt und als „außerhalb“ eingeordnet.

**Fertig, wenn:** eine Aktie im Depot dieselben Scores zeigt wie im Ranking und die Golden-Master
unverändert sind.

#### Stufe D5 – Hinweise

Spezifikation: [depot/analyse.md](depot/analyse.md#hinweise). Geschnitten am 27.11.2026 in fünf
Pakete. Hinweise sind regelbasierte Beobachtungen, nie „kaufen“ oder „verkaufen“; UI und Bericht
zeigen den Disclaimer.

- **Ausgangslage im Code:** Die Analyse (D4.4) rechnet bei jeder Anfrage. `analysis_run` und
  `portfolio.analysis.completed` sind aus D4.4 hierher verschoben, weil erst der Lebenszyklus der
  Hinweise gespeicherte Läufe braucht. Migrationen ab 0032, vorher mit Track F abstimmen.
- **Später:** HIN-N01 und HIN-N02 mit D6 (News), HIN-D02 mit D8 (Bank). Seit dem Schnitt von
  D8 (04.12.2026) mit D9: Ein Bankstand entsteht erst mit den Bankverbindungen, D8 liest nur
  Dateien.

**D5.1 Regeln und Katalog** (HIN-01, 02, 04 teilweise)
- **Test:** reine Funktionen in `va_portfolio.domain.hints`, je Regel ein Test knapp unter und
  knapp über der Schwelle:
  - Katalog `HINT_CATALOG` (ID, Titel, Begründung, Ansatzpunkt, Gruppe) wie `FACTOR_INFO`.
  - `HintParamsV1` (Contract) mit Standardwerten, Grenzen und Schalter je Regel.
  - `evaluate()` aus Analyse und Bewertung: Konzentration (K01 bis K06), Kasse (A02),
    Qualität (Q01, Q02, Q04 bis Q06; Q03 braucht den vorherigen Bewertungslauf), ETFs (E01 bis
    E03), Anleihen (B01 bis B03), Datenlage (D01, D03).
  - Jeder Hinweis trägt Schlüssel (`HIN-K01:<ISIN>`, `HIN-A02:depot`), Schwere, Messwert,
    Schwelle und Datenstand. Kein Hinweis enthält „kaufen“ oder „verkaufen“ (Test über den
    Katalog).
- **Review:** `/code-review high`.
- **Umgesetzt (27.11.2026):** `va_portfolio.domain.hints` und `HintParamsV1`, ohne Migration,
  API oder UI. Festlegungen in [analyse.md](depot/analyse.md#katalog-erste-fassung) (K01/K02 nur
  Aktien, K06 und B03 erst ab zwei Wertpapieren, `XS` kein Land). Tests:
  `services/portfolio/tests/test_hints.py`, je Regel knapp unter und knapp über der Schwelle,
  Katalog gegen `HintRuleId`, kein „kaufen“ oder „verkaufen“.
  - **Review (`/code-review high`):** behoben, dass K02 die Anleihen mitzählte (jetzt dieselben
    Aktien wie K01) und dass `XS` als Land K04 auslösen konnte.

**D5.2 Lebenszyklus und Speicher** (HIN-03, ANA-10)
- **Test:**
  - `analysis_run` und `hint` (Migration, nur anfügen); Status je Hinweis gegen den vorherigen
    Lauf: neu, besteht (Schwere kann steigen), erledigt.
  - Neu gerechnet bei neuem Depotstand, neuen Kursen, neuem Bewertungslauf und neuen Stammdaten;
    ein Lauf nur, wenn sich das Ergebnis ändert.
  - Q03 aus dem vorherigen Bewertungslauf (`score_view`).
  - `portfolio.analysis.completed` (depot_id, Besitzer, Lauf, Zahl der Hinweise nach Schwere und
    der neuen; ohne ISINs und Beträge) an das Topic `user:<id>`; `GET /depots/{id}/hints`.
- **Review:** `/code-review high`, `/security-review` (neues Event, neuer Endpunkt).
- **Umgesetzt (27.11.2026):** wie im Entwurf, dazu:
  - `DepotService._evaluate` (Analyse und Hinweise, gemeinsam mit `analysis()`), `_refresh` mit
    Fingerabdruck (SHA-256 über Depotstand, Analyse und Hinweise), `refresh_all` für die
    Market-Handler (`after`), `hints()` rechnet ohne Lauf zuerst einen (Auslöser `request`).
  - Lauf, Hinweise und Event in einer Transaktion (`save_run` mit Event-Fabrik für die ID).
  - `MarketReader.previous_scores` (zweitjüngster Bewertungslauf je ISIN), `fund_sizes`
    (Fondsvolumen aus iShares in Mio. EUR) und LEIs aus `security_view`.
  - `HintV1` trägt die Texte des Katalogs, damit das web-api den Katalog nicht kennen muss.
  - `src.erase_user` löscht `hint` und `analysis_run` mit dem Depot.
  - Tests: `test_hint_runs.py` (Lauf beim Speichern, kein Lauf ohne Änderung, Status nach neuem
    Kurs, Q03, RPC), DB (`save_run`, `previous_scores`, Löschen), API, Contracts.
  - **Review:** `/code-review high` ohne Befund (Fingerabdruck verhindert doppelte Läufe bei
    erneuter Zustellung, das Event nach einem Lauf auf Anfrage führt zu keiner Schleife).
    `/security-review` ohne Befund: Besitz wie bei `depots.get`, `user:<id>` nur für den
    Besitzer, Event nur mit IDs und Zahlen, Tabellen nur für `va_portfolio`, Löschen deckt sie
    ab. Offen gelassen: `/me/export` enthält die Läufe und Hinweise nicht (abgeleitete Daten);
    bei einem internen Datenbankfehler kann das Log Teile der Analyse enthalten, wie anderswo.

**D5.3 Schwellen, Zielallokation, Kenntnisnahme** (HIN-04, HIN-05, DEP-10, HIN-A01)
- **Test:** `hint_params` und `target_allocation` je Depot (versioniert, nur anfügen, `If-Match`),
  `hint_ack` mit Wiederkehr, wenn der Hinweis schwerer wird oder sich der Messwert um die
  Spanne der Regel verschlechtert; HIN-A01 aus der Zielallokation. Endpunkte nach analyse.md.
- **Review:** `/code-review high`, `/security-review`.
- **Umgesetzt (27.11.2026):** wie im Entwurf, dazu:
  - Contracts `TargetAllocationV1` (Anteile je Anlageklasse, zusammen 1 oder leer),
    `DepotSettingsV1`, `HintV1.acknowledged`; RPCs `portfolio.depots.settings`,
    `.hint_params.save`, `.target.save`, `.hints.ack`.
  - Migration 0033: `hint_params`, `target_allocation`, `hint_ack`, Auslöser `settings` in
    `analysis_run`; `src.erase_user` löscht die drei Tabellen mit dem Depot.
  - `ACK_SPANS` und `still_acknowledged` in `va_portfolio.domain.hints`; der Hinweis bleibt in
    der Antwort und trägt `acknowledged`, ausblenden ist Sache des UI (D5.4).
  - Gespeicherte Schwellen ohne ein später neues Feld bekommen beim Lesen den Standardwert
    (`HintParamsV1.model_validate`).
  - Tests: `test_hint_settings.py` (Standardwerte, neue Schwellen, Konflikt, archiviert, A01,
    Kenntnisnahme bis zur Verschlechterung, RPC), A01 und Spannen in `test_hints.py`, DB
    (Versionen, Konflikt, jüngste Kenntnisnahme, Löschen), API, Contracts.
  - **Review (`/code-review high`):** behoben, dass eine Kenntnisnahme über das Erledigen hinaus
    galt (jetzt mit dem Lauf in `hint_ack.analysis_run_id`; erscheint der Hinweis danach neu,
    ist er wieder sichtbar), dass `/me/export` Schwellen, Ziele und Kenntnisnahmen nicht
    enthielt (`DepotExportV1.hint_params`, `targets`, `acks`), dass ein Konflikt beim
    gleichzeitigen Speichern eine zu alte Version meldete, dass ein überlanger Schlüssel 500
    statt 422 ergab und dass ein archiviertes Depot Kenntnisnahmen annahm.
    `/security-review` ohne Befund: Nutzer nur aus der Sitzung, Besitz in jeder neuen Methode
    (`_owned`/`_writable`), gebundene Werte in SQL, ein Schlüssel nur, wenn der jüngste Lauf ihn
    hat, Export nur der eigenen Depots ohne `user_id`, Tabellen nur für `va_portfolio`.

**D5.4 Ansicht „Hinweise“** (HIN-01 bis 05)
- **Test:** Hinweise im Depot nach Schwere, mit Messwert, Schwelle, Datenstand und Ansatzpunkt,
  Status, „zur Kenntnis genommen“, Einstellungen der Schwellen und der Zielallokation,
  Disclaimer; Playwright mit axe.
- **Review:** `/code-review high`.
- **Umgesetzt (27.11.2026):** wie im Entwurf, dazu:
  - `GET /api/v1/hints/catalog` (RPC `portfolio.hints.catalog`, `HintRuleV1`): Titel der Regeln
    für den Dialog „Schwellen“, auch für Regeln, die gerade keinen Hinweis ergeben. Ausnahme von
    „jede Anfrage an portfolio nennt den Nutzer“, im Test begründet.
  - Bereich „Hinweise“ auf der Depot-Seite statt eines Reiters, wie die Analyse; Dialoge
    „Schwellen“ und „Zielallokation“ aus dem Bereich.
  - Standardwerte der Schwellen aus `zHintParamsV1` (OpenAPI), nicht von Hand gespiegelt.
  - `detailOf` nur noch in `depots/controls.ts`.
  - Gefunden im E2E-Stack: Die Prüfung des Clients (zod) nahm nur Zeitpunkte mit `Z` an,
    Postgres liefert sie in der Zeitzone der Sitzung (Europe/Berlin, `+01:00`). Eine erfolgreiche
    Antwort galt so als Fehler, „Zur Kenntnis nehmen“ und, schon seit D3.6, „Bearbeiten“ eines
    gespeicherten Depotstands scheiterten. Behoben im Generator (`dates.offset` in
    `frontend/openapi-ts.config.ts`), dazu `shared/api-dates.spec.ts` und im Browser-Test das
    Bearbeiten eines gespeicherten Stands.
  - Tests: Komponenten (`hints-panel`, `hint-params-dialog`, `target-dialog`), API, Contracts,
    Playwright in `frontend/e2e/depots.spec.ts` (zur Kenntnis nehmen, Zielallokation, Regel
    abschalten, axe mit offenem Dialog und auf dem Depot, hell und dunkel).

**D5.5 Prüfkandidaten** (HIN-06, Soll, standardmäßig aus)
- **Test:** bis zu drei Titel aus dem Referenzuniversum, selber Sektor, höherer Composite, ohne
  Value-Trap, nicht im Depot; Überschrift „Zum Vergleich im selben Sektor“.
- **Review:** `/code-review high`.
- **Umgesetzt (27.11.2026):** wie im Entwurf, dazu:
  - Nur Titel aus dem Bewertungslauf, aus dem die Scores der Aktie stammen, damit Composite und
    Rang vergleichbar sind; `Score.name` aus der Ranking-Zeile (ältere Zeilen ohne Namen zeigen
    das Symbol).
  - RPC `portfolio.depots.comparison`, `GET /depots/{id}/positions/{isin}/comparison` (ISIN als
    Muster im Pfad, sonst 422), `DepotHintsV1.candidates`; Schalter im Dialog „Schwellen“.
  - Tests: `test_candidates.py` (Domain, Service, RPC), DB (`universe`), API (aus, ein, nur
    eigene Aktien), Komponenten (Vergleich unter einem Hinweis, Schalter im Dialog). Kein
    Browser-Test: In den Replay-Daten hat die Aktie des E2E-Depots weder HIN-Q01 noch HIN-Q02.
  - **Review (`/code-review high`):** behoben, dass die Überschrift des Vergleichs eine Ebene
    übersprang (h4 statt h3).

**Fertig, wenn:** jede Regel des Katalogs getestet und im UI sichtbar ist.

#### Stufe D6 – News

Spezifikation: [depot/news.md](depot/news.md), Quellen:
[Recherche 11/2026](../research/2026-11-depot-datenquellen-und-bankzugang.md#news). Geschnitten am
28.11.2026 in sieben Pakete; D6.6 und D6.7 sind Soll.

- **Ausgangslage im Code:** yfinance ist auf 1.7.0 gesperrt; `get_news` nutzt dort einen Endpunkt,
  den Yahoo abgeschaltet hat (1.8.0 vom 03.11.2026 nutzt GraphQL und verlangt `curl_cffi>=0.17`).
  Die Abdeckung in market-data (`coverage_item`) enthält seit D3.3 alle ISINs der Depots mit
  ihren Listings, auch die Titel aus DAX/MDAX; erst der Wochenlauf filtert sie heraus. Sie ist die
  Liste für den News-Abruf. Live-Updates im UI laufen über `user:<id>`, nicht über `depot:<id>`
  wie im Entwurf von news.md.
- **Migrationen:** D6.2 nimmt 0034, D6.4 die nächste freie, beide vorher mit Track F abstimmen.
- **Kein Volltext:** Gespeichert werden Schlagzeile, Quelle, Zeitpunkt, Link, Art, Sprache und
  höchstens 300 Zeichen Auszug (§ 87g UrhG, siehe Recherche). Fixtures der Tests sind
  nachgebaute Antworten mit eigenen Texten, keine kopierten Artikel.

**D6.1 yfinance 1.8** (Voraussetzung, keine neue Funktion)
- **Test:** die bestehenden Adapter-Tests (gepatchte HTTP-Schicht `YfData`, Fakes) grün mit
  yfinance 1.8 und `curl_cffi` 0.17; `make check-j4125` in der CI grün (kein AVX); Kurse,
  Konsens, Quartale und `funds_data` unverändert.
- **Code:** `yfinance>=1.8,<2` in `pyproject.toml`, `make lock`; geänderte Stellen nur in den
  Tabellen am Kopf von `adapters/yahoo.py`.
- **Review:** `/code-review high`.
- **Umgesetzt (28.11.2026):** yfinance 1.8.0 (neueste Fassung), dazu `curl_cffi` 0.17.0, `cffi`
  2.1.1, `certifi` 2026.11.20; `multitasking` entfällt. Kein Code geändert: Die Release-Notes nennen
  keinen Bruch, `yf.download` läuft bei uns mit `threads=False` (neues Thread-Backend ohne
  Wirkung), Dividenden kommen aus der Spalte `Dividends` von `history`. Live geprüft
  (Live-Prüfung 28.11.2026 in der Recherche): Fundamentaldaten, Schlusskurse, Suche, Konsens,
  Quartale, `funds_data` und `get_news`. Die J4125-Prüfung macht die CI.

**D6.2 Normieren, Abgleich, Speicher** (NEWS-01, 02, 04, 05, 06, 13)
- **Test:** reine Funktionen in `va_market_data.domain.news`:
  - Normieren je Quelle: Schlagzeile, Quelle, Zeitpunkt, kanonische URL, Auszug auf 300 Zeichen,
    Art (`press`, `company`, später `adhoc`, `directors_dealings`, `voting_rights`), Sprache.
  - Duplikate: gleiche kanonische URL (`url_hash`) oder gleiche Schlagzeile, Quelle und Tag; aus
    zwei Quellen eine Zeile mit zwei Zuordnungen.
  - Zuordnung über alle Listings einer ISIN (`finance.stockTickers` nennt SAP als `SAP`),
    Herkunft `source_symbol`.
  - Relevanz (NEWS-13): Hauptthema bei höchstens zwei Titeln oder Name in der Schlagzeile, sonst
    Erwähnung.
  - Port `NewsProvider` (wirft nie, Fehler je Wertpapier im Ergebnis), Adapter yfinance mit
    `NEWS_FIELDS` am Kopf von `adapters/yahoo.py`, Anwendungsfall `collect_news` (Abdeckung,
    Quellen, Speicher; Status `partial`, wenn eine Quelle ausfällt).
  - Tabellen `market_data.news_fetch_run`, `news_item`, `news_link` (Migration, nur anfügen,
    Abschluss des Laufs wie `fetch_run`); Test, dass `snippet` höchstens 300 Zeichen hat.
- **Review:** `/code-review high`.
- **Umgesetzt (28.11.2026):** wie im Entwurf, dazu:
  - Migration 0034. Der Abruflauf entsteht wie `price_run` mit Ende und Ergebnis in einem
    Schritt (kein UPDATE): Ein Eintrag in `UPDATABLE_TABLES` hätte die Rechte der Migration
    0001 auf eine Tabelle gelegt, die es dort noch nicht gibt.
  - `news_item.dedupe_key` (eindeutig) für die zweite Duplikat-Regel, `source` für die Quelle
    der Meldung, `news_fetch_run_id`; `news_link.relevance`. Die Datenbank prüft die Länge des
    Auszugs (300) und der Schlagzeile (500).
  - Zuordnung nur über genannte Symbole und das gefragte Wertpapier (`confidence` 1 bzw. 0,5),
    kein abgeleitetes Symbol ohne Börsenendung (`ALV` wäre Autoliv).
  - Tests: `test_news.py` (Domain), `test_news_collect.py` (Adapter mit Fake in der Form von
    `get_news`, `collect_news` mit Status), DB `tests/db/market_data/test_news.py`.
  - **Review (`/code-review high`):** behoben, dass eine Meldung, die nur andere Titel nennt, für
    das gefragte Wertpapier als Hauptthema galt (jetzt Erwähnung).

**D6.3 Abruf alle vier Stunden** (NEWS-03)
- **Test:** `NewsScheduler` im web-api (`WEB_API_NEWS_SCHEDULE`, Standard alle 4 h von 6 bis 22
  Uhr, `Europe/Berlin`), Event `marketdata.news.requested`, Handler in market-data, Event
  `marketdata.news.collected` (Meldungen mit Zuordnungen, nur über Wertpapiere, nichts über
  Nutzer); `nats.conf`, `events.md`, docker-compose.
- **Review:** `/code-review high`.
- **Umgesetzt (28.11.2026):** wie im Entwurf, dazu:
  - Migration 0035 (`web.news_request`: Termin als Schlüssel, nur anfügen wie
    `web.price_request`).
  - `marketdata.news.requested` verfällt nach 4 h (der nächste Termin holt dasselbe),
    `news.collected` nach 7 Tagen. Gemeldet werden nur Meldungen mit neuen Zuordnungen
    (`StoredNews.new_links`), höchstens 100 je Event; ohne Neues kein Event.
  - Lokal und im E2E-Stack ist `WEB_API_NEWS_SCHEDULE` leer, damit nichts zu Yahoo geht.
  - Consumer `market-data` filtert dazu `va.marketdata.news.requested` (`va_platform.nats`).
  - **Review (`/code-review high`):** behoben, dass market-data an NATS nicht gestartet wäre (der
    Filter des Consumers fehlte; ein Test prüft jetzt die Verdrahtung mit allen Adaptern gegen
    die Filter), und dass ein hängendes Yahoo den Consumer beliebig lange aufhalten konnte
    (`NEWS_BUDGET`, 10 Minuten). Offen und in news.md vermerkt: Ein Ausfall zwischen Speichern
    und Outbox verliert die Meldung für portfolio.
  - Tests: `test_news_handler.py` (Meldung, Aufteilung, kein Event ohne Neues, gleiche Werte in
    Contract und Domain), DB `tests/db/web_api/test_news_schedule.py`, Contracts mit
    Schema-Golden, Rechte in `tests/test_nats_permissions.py`.

**D6.4 News in portfolio und Hinweise** (HIN-N01, HIN-N02, NEWS-07 teilweise)
- **Test:** Consumer `portfolio` mit `news.collected` → `portfolio.news_view` (nur gehaltene
  ISINs), `news_read_marker` je Nutzer und Depot; HIN-N01 (Ad-hoc, 7 Tage) und HIN-N02
  (Eigengeschäfte, 30 Tage) nur aus Hauptthemen; neu gerechnet nach neuen News; Event an
  `user:<id>` mit Zahlen; RPCs für die Liste und die Marke „gelesen bis“; `erase_user` deckt die
  neuen Tabellen ab.
- **Review:** `/code-review high`, `/security-review` (persönliche Daten, neue RPCs).
- **Umgesetzt (28.11.2026):** wie im Entwurf, dazu:
  - Migration 0036 (`portfolio.news_view` eindeutig je Meldung, ISIN und Herkunft, Auszug und
    Schlagzeile in der Datenbank begrenzt; `news_read_marker`; Auslöser `news` in
    `analysis_run`).
  - Event `portfolio.news.matched` (depot_id, owner_user_id, count, adhoc) über die Outbox des
    `ReliableBus`, im web-api an `user:<id>`; Consumer `portfolio` filtert dazu
    `va.marketdata.news.collected`.
  - HIN-N01/N02: je Meldung ein Hinweis (Gegenstand `<ISIN>@<news_id>`), die Schwelle ist der
    Zeitraum; im UI der Name des Wertpapiers und die Zeiträume im Dialog „Schwellen“. Der
    Katalog meldet beide als gerechnet. Neu gerechnet wird nach News nur, wenn eine neue
    Meldung einen Hinweis ändern kann.
  - RPCs `portfolio.depots.news` (Wertpapier, Arten, Zeitpunkt, höchstens 100 Meldungen) und
    `portfolio.depots.news.read` (leer oder Zukunft: jetzt); `DepotExportV1.news_read` und
    `/me/export` mit allen Marken; `erase_user` löscht sie.
  - Tests: `services/portfolio/tests/test_depot_news.py`, DB `tests/db/portfolio/test_news.py`,
    Löschen in `test_erasure.py`, Contracts und RPC mit Schema-Golden, OpenAPI und TS-Client
    (nur hinzugefügt), Hinweise im UI (`hints-panel.spec.ts`).
  - **Review (`/code-review high`):** behoben, dass `/me/export` mit den Marken gescheitert wäre
    (das Modell des web-api verbietet unbekannte Felder), dass Links mit `javascript:` oder
    `data:` aus einer Quelle bis ins UI gekommen wären (nur `http(s)`, in market-data,
    portfolio und `DepotNewsItemV1`), dass eine neue Ad-hoc-Mitteilung unbemerkt bleiben konnte,
    wenn zugleich eine alte aus dem Zeitraum fiel (jetzt je Meldung ein Hinweis), und dass jede
    Pressemeldung alle Depots neu rechnen ließ.
  - **Review (`/security-review`):** ohne Befund (Besitz in beiden RPCs, Abfragen nur mit
    gebundenen Parametern, nur Links mit `http(s)`, `news.matched` nur mit Zahlen an den
    Besitzer, Löschen der Marken).

**D6.5 Endpunkte und Ansicht „News“** (NEWS-07, 08)
- **Test:** `GET /depots/{id}/news?kind=&since=&limit=`, `GET /securities/{isin}/news` (nur mit
  dem Wertpapier in einem eigenen Depot), `POST /depots/{id}/news/read`; Bereich „News“ im Depot:
  Hauptthemen zuerst, Erwähnungen eingeklappt, Filter nach Art, Quelle und Zeitraum, „neu seit dem
  letzten Besuch“, Namensabgleich gekennzeichnet, Link „Weitere News suchen“ (Google-News-Suche,
  vom System nicht abgerufen); Playwright mit axe.
- **Review:** `/code-review high`, `/security-review` (externe Links, Texte aus fremden Quellen).
- **Umgesetzt (29.11.2026):** wie im Entwurf, dazu:
  - RPC `portfolio.securities.news` für `GET /securities/{isin}/news`: nur mit dem Wertpapier im
    neuesten Depotstand eines eigenen aktiven Depots, „neu“ gegen die jüngste Marke dieser
    Depots. Je Depot zusätzlich der Filter `isin`.
  - Filter nach Art, Wertpapier und Zeitraum beim Server, nach Quelle in der geladenen Liste
    (höchstens 100 Meldungen). Die Marke „gelesen bis“ setzt die Ansicht nach dem ersten Laden.
  - „Weitere News suchen“ erscheint, sobald ein Wertpapier gewählt ist; ohne neues Icon (das Set
    liegt im Start-Bundle), Start-Bundle 497,06 kB.
  - Tests: `tests/test_depots_api.py` (`TestNews`), `test_authz.py` (Sitzungspflicht auch für
    `/securities/{isin}/news`), `news-panel.spec.ts`, Playwright `e2e/depots.spec.ts` (leerer
    Zustand, Filter, axe hell und dunkel, ein fremder Nutzer bekommt 404).
  - Sichtprüfung mit einem Wegwerf-Server (Depots und News im Speicher): Marke, Filter, Links,
    axe hell und dunkel ohne Befund.
  - **Review (`/code-review high`):** behoben, dass ein Zeitpunkt ohne Zone (`since`,
    `read_until`) einen 500 ergab (jetzt 422 im web-api, in portfolio als UTC), dass die Marke
    „jetzt“ Meldungen als gelesen markierte, die nach dem Laden eingingen (jetzt der jüngste
    Eingang der geladenen Meldungen), dass der Filter Wertpapiere ohne Namen nicht kannte und
    dass „Namensabgleich“ ohne Abstand stand.
  - **E2E in der CI:** axe fand zu kontrastarme Beschriftungen der Filter: Die Ansicht nahm
    `FORM_FIELD_DEFAULTS` (Felder mit Rand) nicht in ihre `providers`. Lokal nachgestellt mit
    dem installierten Chrome (`channel: 'chrome'`), danach alle 12 Browser-Tests grün.

**D6.6 GDELT als Ersatzquelle** (NEWS-10, Soll)
- **Test:** Adapter GDELT DOC 2.0 (höchstens eine Anfrage je 5 s, Sprachen Deutsch und Englisch,
  Quellenangabe) nur für Wertpapiere ohne Treffer bei yfinance; Namensabgleich (`matched_by =
  name`): „SAP“ trifft nicht „SAPPI“, kurze oder allgemeine Namen brauchen Kürzel oder ISIN im
  Text.
- **Review:** `/code-review high`.
- **Umgesetzt (02.12.2026):** wie im Entwurf, dazu:
  - Keine Migration: `provider` in `news_fetch_run`/`news_item` ist frei, `matched_by = name`
    kennt die Datenbank seit 0034.
  - Live-Prüfung (02.12.2026): Aufbau der Antwort (`articles`, `seendate`, `language`) wie
    erwartet; GDELT sucht im Volltext, die Schlagzeile nennt das Unternehmen oft nicht, deshalb
    nur Treffer in der Schlagzeile. Die Drosselung ist strenger als dokumentiert (429 auch nach
    20 s): 6 s Pause, ein 429 beendet den Abruf.
  - `RawNews.language` und `RawNews.matched_by` je Meldung; Ersatzquellen über das Attribut
    `fallback` am Adapter; `NEWS_GDELT` (market-data, docker-compose, `.env.example`).
  - Im UI ohne „nur auf Englisch“ im leeren Zustand.
  - Tests: `services/market-data/tests/test_news_gdelt.py` (Namensabgleich, Adapter gegen eine
    nachgebildete HTTP-Schicht mit Pause, 429, Antwort ohne JSON, Zeitbudget, Ersatzquelle).
  - **Review (`/code-review high`):** behoben, dass alte Meldungen von yfinance (vor `since`)
    als Treffer zählten und GDELT für diese Aktien nie gefragt wurde.

**D6.7 EQS-Postfach per IMAP** (NEWS-09, Soll, 🔒 braucht ein eigenes Postfach vom User)
- **Test:** Adapter, der ein eigenes Postfach per IMAP nur liest; Mails von EQS ergeben Ad-hoc,
  Eigengeschäfte und Stimmrechte (`matched_by = disclosure`); Zugang aus Settings, nie im Log.
- **Review:** `/code-review high`, `/security-review` (Zugangsdaten, fremde Mails).
- **Umgesetzt (09.12.2026):** ohne Postfach des Users (Entscheidung 09.12.: Adapter mit
  ausgedachten Mails nach Recherche, Zugang trägt der User später in die `.env` ein):
  - `adapters.eqs` (`EqsNews`, `ReadOnlyImap`, `authenticated`, `parse_alert`), Reihenfolge
    yfinance, EQS, GDELT (`entrypoints.service.news_providers`), Settings `EQS_IMAP_*` und
    `EQS_AUTHSERV_ID` (alle vier oder keiner), docker-compose nur für market-data,
    `.env.example`. Keine Migration (`provider` und `matched_by = disclosure` kennt die
    Datenbank seit 0034).
  - `normalize`: eine Zuordnung über die Mitteilung (`disclosure`) hat Konfidenz 1,0.
  - Recherche 09.12.2026 (Präfixe, Fuß, ISIN bei Eigengeschäften und Stimmrechten, Links
    `/news/<Art>/<Name>/<uuid>_<Sprache>`); offen sind Absender, Betreff und Links der
    Alarm-Mails selbst, siehe [news.md](depot/news.md#quellen).
  - Tests: `services/market-data/tests/test_news_eqs.py` (Mitteilungen je Art, Prüfung des
    Absenders mit gefälschten und tieferen Köpfen, nur lesende Befehle, TLS, Postfach als
    Fake, nichts Geheimes im Log), `tests/test_service_settings.py`, `tests/test_compose.py`.
  - **Review (`/security-review`):** behoben, dass `policy.default` ein Wort nach RFC 2047 im
    Absender des Umschlags (`smtp.mailfrom`, vom eigenen Anbieter übernommen) zu `dkim=pass
    header.d=eqs-news.com` dekodierte und `_results` es dem Ergebnis von SPF zuschlug: Jeder
    hätte eine Ad-hoc-Mitteilung fälschen können. Jetzt Köpfe wie empfangen (`raw_items`), `=?`
    verworfen, Teile nach RFC 8601 mit Anführungszeichen und Kommentaren, Eigenschaften nur im
    eigenen Teil, Unbekanntes verwirft den Kopf, doppelte Absender, Sender, Betreff und Datum
    abgelehnt. Ebenso behoben: ein Link `https://evil.example\www.eqs-news.com/news/…` galt als
    Link zu EQS (`urlsplit` sieht einen Host bei EQS, ein Browser `evil.example`); der Link wird
    jetzt aus geprüftem Host und Pfad neu gebaut, `normalize` verwirft Links mit Backslash, Leer-
    oder Steuerzeichen für alle Quellen.
  - **Review (`/code-review high`):** behoben, dass Sperrwörter („account“, „profil“, „login“
    …) auch die Schlagzeile im Link trafen, dass Stimmrechtsmitteilungen mit derselben
    Schlagzeile am selben Tag zu einer zusammenfielen (`dedupe_key` nimmt bei `disclosure` die
    Kennung), dass Leerzeilen eines HTML-Layouts die Kopfzeile aus den ersten 40 Zeilen
    schoben, dass ein Satzzeichen am Link hing, dass „EQS News:“ als Präfix `EQS-News` galt und
    dass eine unbekannte Sprache im Fuß die Sprache aus dem Link verdrängte. Bewusst nicht:
    weitere Köpfe `Authentication-Results` unter dem obersten (siehe news.md).
  - Offen: Abnahme mit echten Mails, Anzeige der in der Watchlist fehlenden Unternehmen.

**Fertig, wenn:** ein Depot die News seiner Positionen zeigt (mit D6.5).


#### Stufe D7 – Berichte mit eigenem Intervall

Spezifikation: [depot/berichte.md](depot/berichte.md). Geschnitten am 02.12.2026 in sieben
Pakete; D7.7 (Sofortmeldung, BER-10) ist Soll, BER-12 und BER-13 (Kann) sind nicht geplant.

- **Ausgangslage im Code:** Der Marktbericht (Samstags-Mail) bleibt unverändert, samt
  Golden-Master und `reporting.report`/`delivery`. `ReportSender.send(..., recipient=, text=)`
  schickt seit D1.6 an eine andere Adresse; private Events laufen seit D1.6 über `VA_PRIVATE`
  (`EventSpec(private=True)`, Consumer `notification-private`). Die bestätigte Mail-Adresse steht
  im Konto (`identity`). portfolio hat alle Bausteine in seinen Kopien: Bewertung, Analyse,
  Hinweise mit Läufen, Scores mit Einordnung, News, Anleihen. Live-Updates laufen über
  `user:<id>`.
- **Migrationen:** 0037 gehört Track F (F2.5). D7.2, D7.3 und D7.5 nehmen die nächsten freien
  Nummern, jeweils vorher mit Track F abgestimmt.
- **Persönliche Daten:** Abos und Slots in `identity`, Berichte im neuen Schema `digest`
  (notification). Beide nicht in `SCHEMAS`, also nie für `va_read`. Berichtsdaten und
  Mail-Adresse reisen nur in `priv.va.`-Events (`VA_PRIVATE`). Jeder neue Besitzer persönlicher
  Daten bekommt sein `erase_user` und einen Platz in `src.erase_user`.

**D7.1 Termine** (BER-02, BER-04, ohne Speicher)
- **Test:** reine Funktionen im web-api (`va_web_api.reports.schedule`): je Intervall-Art
  (täglich an Handelstagen, wöchentlich, alle N Tage, monatlich am Tag 1–28 oder am letzten
  Handelstag, quartalsweise) der nächste Termin nach einem Zeitpunkt, in der Zeitzone des Abos;
  Monatsenden, Schaltjahr, Zeitumstellung in `Europe/Berlin`, „letzter Handelstag“ am Wochenende,
  „alle N Tage“ über einen Jahreswechsel; Berichtszeitraum ab dem letzten verschickten Bericht,
  höchstens 92 Tage zurück. Contract `ReportScheduleV1` (`va_contracts`), Grenzen dort.
- **Review:** `/code-review high`.
- **Umgesetzt (02.12.2026):** wie im Entwurf: `va_contracts.reports.ReportScheduleV1` (Art,
  Uhrzeit, Zeitzone, Wochentag, alle N Tage ab Starttag, Tag 1 bis 28 oder letzter Handelstag)
  und `va_web_api.reports.schedule` (`occurs_on`, `next_due`, `previous_due`, `latest_due` mit
  `REPORT_GRACE` 6 h, `report_period` mit `MAX_PERIOD` 92 Tage). Quartalsweise in den letzten
  Monaten der Quartale. Tests: `services/web-api/tests/test_report_schedule.py`.
  - **Review (`/code-review high`):** behoben, dass der erste Bericht von „alle N Tage“ ohne
    vorigen Termin scheiterte. Offen für D7.2: ein Starttag weit in der Zukunft (mehr als
    400 Tage) lässt `next_due` scheitern; die API lehnt ihn ab.

**D7.2 Abos** (BER-01, 02, 03, 06, 09)
- **Test:** `identity.report_subscription` und `report_subscription_version` (Migration, nur
  anfügen, gültig die jüngste Version); `GET/POST /report-subscriptions`, `PUT …/{id}` (neue
  Version), `…/pause`, `…/resume`, `…/end`; nur eigene Depots (portfolio prüft), Bausteine aus
  der Liste, Empfänger die bestätigte Adresse des Kontos (ohne Adresse kein aktives Abo); ein
  fremdes Abo ist 404; `/me/export` enthält die Abos mit allen Versionen; das Löschkommando deckt
  die neuen Tabellen ab. OpenAPI-Snapshot und TS-Client, `test_authz.py`.
- **Review:** `/code-review high`, `/security-review` (persönliche Daten, neue Endpunkte).
- **Umgesetzt (02.12.2026):** wie im Entwurf, dazu:
  - Migration 0038 hängt an 0036: 0037 ist für Track F reserviert und noch nicht auf main;
    F2.5a hängt seine 0037 beim Mergen an den dann aktuellen Kopf.
  - `va_web_api.reports.subscriptions` (`ReportSubscriptions`, Port `SubscriptionStore`,
    `MemorySubscriptionStore` für Tests), `PostgresSubscriptionStore` mit der Rolle
    `va_identity`; Bausteine und Status als Literale in `va_contracts.reports`.
  - Pausieren, fortsetzen und beenden ohne `If-Match`, eine Version nur bei geändertem Status;
    höchstens 50 Depots je Abo; Starttag höchstens ein Jahr voraus (Befund aus D7.1).
  - `DataExport.report_subscriptions` (additiv) aus dem Export von `identity`.
  - Tests: `services/web-api/tests/test_report_subscriptions.py` (Dienst),
    `tests/test_report_subscriptions_api.py` (API), DB `tests/db/web_api/test_report_subscriptions.py`,
    Löschen in `test_identity_erasure.py`, Sitzungspflicht in `test_authz.py`.
  - **Review (`/code-review high`):** behoben, dass eine überlange Zeitzone einen 500 ergab
    (`max_length` 64, `OSError` abgefangen). Für D7.3: Konten, die deaktiviert sind oder keine
    Adresse haben, bekommen keinen Slot.
  - **Review (`/security-review`):** ohne Befund (Besitz je Abo vor allen anderen Prüfungen,
    Depots nur aus portfolio, Empfänger nur aus dem Konto, Export und Löschen je Nutzer).

**D7.3 Scheduler und Slots** (BER-04, BER-05)
- **Test:** `identity.report_slot` (eindeutig: Abo, Art, Termin) und `report_slot_event`
  (Migration); `ReportScheduler` im Takt der Runs legt je fälligem Termin einen Slot an und
  schickt `priv.va.digest.run.requested` über die Outbox im Schema `identity` (Zeitraum ab dem
  letzten verschickten Bericht, Bausteine, Empfänger); ein doppelter Takt ergibt einen Slot;
  `va.digest.run.failed` öffnet den Slot wieder, höchstens dreimal; Höchstalter der Kette 24 h.
  `nats.conf`, Consumer, `events.md`.
- **Review:** `/code-review high`, `/security-review` (private Events).
- **Umgesetzt (02.12.2026):** wie im Entwurf, dazu:
  - Migration 0039 (`report_slot` mit festem Zeitraum, `report_slot_event` mit `reason`, eindeutig
    je Slot, Versuch und Zustand), `PostgresSlotStore`, `MemorySlotStore` für Tests.
  - `ReportScheduler` (`va_web_api.reports.slots`) im Takt der Runs: Kandidaten nur aktive Abos
    aktiver Konten mit Adresse (Befund aus D7.2); ein Termin vor der jüngsten Version des Abos
    zählt nicht; Zeitraum ab dem letzten verschickten Bericht vor dem Termin.
  - Wiederholung nach `RETRY_DELAY` (5 Minuten), höchstens drei Versuche, nur für Slots bis
    `REPORT_GRACE` alt und Abos, die noch Kandidat sind; nach 24 h ohne Antwort gescheitert
    (Stufe `web-api`, Grund `timeout`).
  - Contracts `DigestRunRequestedV1` (privat, mit `attempt` und `timezone`) und
    `DigestRunFailedV1` (mit `attempt`, Grund höchstens 200 Zeichen), Slot-Arten und Stufen in
    `va_contracts.reports`.
  - Der Event-Consumer des web-api nimmt `handlers` je Event-Typ (`event_handler`), vor der
    Transaktion in `web`; `va.digest.run.failed` geht an `ReportScheduler.record`.
  - NATS: Consumer `portfolio-private` mit `exact_filter` (angelegt über
    `CONSUMER.CREATE.<stream>.<name>.<filter>`). Das Recht in `nats.conf` gilt nur für diesen
    Filter, kein `DURABLE.CREATE`, sonst läse portfolio die Bestätigungsmails mit.
    `va.digest.run.failed` senden portfolio und notification.
  - `/me/export` mit `report_slots` (additiv), Löschkommando mit beiden Tabellen; die Anfragen in
    der Outbox tragen `user_id` und fallen mit dem Konto.
  - Tests: `services/web-api/tests/test_report_slots.py` (Scheduler), DB
    `tests/db/web_api/test_report_slots.py`, Handler über NATS in `test_event_manager_nats.py`,
    Rechte in `tests/test_nats_permissions.py` (`TestDigestRequests`), Contracts.
  - **Review (`/code-review high`):** behoben, dass ohne je verschickten Bericht der Zeitraum
    eines endgültig gescheiterten ersten Slots fehlte (jetzt ab dem Beginn des ersten Slots,
    `SlotStore.first_start`) und dass ein spät angelegter Slot bis fast 12 h nach dem Termin
    wiederholt wurde (jetzt höchstens `REPORT_GRACE` nach dem Termin). `events.md` sagt, dass
    `portfolio-private` bis D7.4 niemand liest.
  - **Review (`/security-review`):** ohne Befund über der Schwelle. Für D7.4 offen: portfolio
    darf `VA_PRIVATE` anlegen (`STREAM.CREATE`), wie notification. Die Rechte prüfen nur das
    Subject, nicht den Inhalt; wer den Stream zuerst anlegt, bestimmt also Weiterleitungen
    (`republish`) und Umschreibungen. Ein übernommenes portfolio könnte so die
    Bestätigungsmails mitlesen. Wenn portfolio den Consumer selbst anlegt, nur `STREAM.INFO`
    geben (anlegen nur das web-api als Sender) und warten, bis der Stream da ist.

**D7.4 portfolio stellt den Bericht zusammen** (Bausteine)
- **Test:** Consumer `portfolio-private` (`VA_PRIVATE`) mit `priv.va.digest.run.requested`;
  Bausteine je Depot oder alle zusammen: Überblick (Wert, Allokation, Einstand, Wert des heutigen
  Bestands zu Beginn des Zeitraums), Hinweise (neu, bestehend nur Warnung und Kritisch,
  erledigt), Scores (Perzentil ±10 Punkte, Value-Trap), News seit Beginn (Pflichtmitteilungen
  zuerst), Fälligkeiten (90 Tage), Markt (Top und Flop des jüngsten Bewertungslaufs); nur Depots
  des Nutzers aus dem Event; `priv.va.portfolio.digest.prepared`.
- **Review:** `/code-review high`, `/security-review` (fremde Depots, private Events).
- **Entwurf (02.12.2026, vor der Umsetzung):**
  - Contracts in `va_contracts.digest`:
    - `DigestPreparedV1` (privat, 24 h): alle Felder der Anfrage, dazu `prepared_at`,
      `depots[]` (`DigestDepotV1`) und `market`.
    - `DigestDepotV1`: Depot, Name, Art, Depotstand, je gewähltem Baustein ein Teil, dazu
      `missing[]` für Bausteine ohne Daten.
    - Überblick: Wert, Einstand, Differenz, `start_value_eur` = Menge heute × Kurs und
      Währungskurs zum Beginn, nur bei vollständiger Bewertung; Anlageklassen.
    - Hinweise: neu im Zeitraum, bestehend (nur Warnung und Kritisch), im Zeitraum erledigt,
      aus den Läufen bis zum Ende des Zeitraums.
    - Scores: Perzentil zum Beginn gegen jetzt, ab 10 Punkten Abstand, dazu neue Value-Traps.
    - News: seit Beginn, höchstens 20 je Depot, Pflichtmitteilungen und Hauptthemen zuerst.
    - Fälligkeiten: Fälligkeit und nächster Kupon in 90 Tagen ab dem Ende des Zeitraums.
    - Markt: Top 5 und Flop 5 des jüngsten Bewertungslaufs, einmal je Bericht.
  - Leere `depot_ids`: alle eigenen aktiven Depots und Beobachtungslisten, je eines ein Teil
    (keine zusammengelegte Rechnung). Genannte, die nicht mehr eigen oder aktiv sind, fallen
    weg; bleibt keines, `va.digest.run.failed` mit Grund `no_depots`.
  - Handler am Consumer `portfolio-private` (`ReliableBus` mit Inbox, Höchstalter 24 h),
    Folge-Event über die Outbox in `portfolio`; ein Fehler beim Zusammenstellen ergibt
    `va.digest.run.failed` (Stufe `portfolio`, Grund = Art des Fehlers), keine erneute
    Zustellung.
  - Löschkommando von portfolio: die Outbox auch nach `data.user_id`.
  - NATS: portfolio sendet `priv.va.portfolio.digest.prepared` und liest über `portfolio-private`.
    Zum Befund aus D7.3: `VA_PRIVATE` liegt nur im Speicher, nach einem Neustart von NATS legt
    ihn der erste Dienst neu an. Deshalb behält portfolio das Recht dazu, sonst hinge sein Start
    von der Reihenfolge ab. Stattdessen nutzt jeder Dienst einen Stream nicht, der Nachrichten
    weiterleitet oder umschreibt (`republish`, `subject_transform`, `mirror`, `sources`) oder
    anders speichert (`StreamTampered` in `va_platform.nats`).
- **Umgesetzt (02.12.2026):** wie im Entwurf, dazu:
  - Lesewege `MarketReader.market_on` (Kurse, Währungskurse und Scores zu einem Tag),
    `latest_scoring_run`, `DepotStore.run_at` und `runs_between`, in Postgres und im Speicher.
  - Bausteine als reine Funktionen in `va_portfolio.domain.digest` (`hint_changes`,
    `score_changes`, `digest_news`, `maturities`, `market_titles`), zusammengesetzt in
    `va_portfolio.application.digest.DigestBuilder`. Eine Beobachtungsliste hat keinen Überblick.
  - Handler `va_portfolio.entrypoints.digest` am Consumer `portfolio-private`
    (`service.CONSUMERS`). Ein Bericht über `MAX_DIGEST_BYTES` (900 kB) ergibt `too_large`, sonst
    hielte die Nachricht die ganze Outbox auf.
  - Tests: `services/portfolio/tests/test_digest.py` (Bausteine, Builder, Handler), DB
    `tests/db/portfolio/test_market.py`, `test_store.py`, `test_erasure.py`, über NATS
    `tests/db/test_portfolio_nats.py`, `StreamTampered` in `test_nats_provision.py`, Rechte in
    `tests/test_nats_permissions.py`.
  - **Review (`/code-review high`):** behoben, dass News nach dem Ende des Zeitraums mitkamen
    und dass das web-api `no_depots` und `too_large` wie `timeout` wiederholte (jetzt
    `FINAL_REASONS` in `va_web_api.reports.slots`).
  - **Review (`/security-review`):** ohne Befund (nur eigene aktive Depots, Gründe ohne Inhalte,
    Bericht nur in `VA_PRIVATE`, neue Abfragen gebunden, Löschen der Outbox nach `user_id`).

**D7.5 notification rendert und versendet** (BER-06, BER-11)
- **Test:** Schema `digest` mit `digest` und `digest_delivery` (Migration, eigene Rechte für
  `va_notification`, nicht in `SCHEMAS`); Jinja-Template des Depotberichts mit Golden-Master
  (eingefrorenes Beispieldepot, fester Zeitpunkt, byte-gleiches HTML, Footer mit Datenstand,
  Profil-Version und Disclaimer); CSV der Positionen als Anhang (BOM, `;`, Dezimalkomma); Versand
  an den Empfänger aus dem Event; `va.notification.digest.sent` ohne Inhalte; Archiv per RPC
  (`notification.digests.*`); `erase_user` für `digest`. Der Golden-Master des Marktberichts
  bleibt unverändert.
- **Review:** `/code-review high`, `/security-review` (Mail, persönliche Daten, Löschen).
- **Entwurf (03.12.2026, vor der Umsetzung):**
  - Schema `digest` (Migration 0040, Modul `va_notification.adapters.postgres.digest_models`):
    `digest` (Nutzer, Abo, Slot, Versuch, Zeitraum, Betreff, HTML, CSV; eindeutig je Slot und
    Versuch), `digest_delivery` (Kanal, Empfänger, ok, Fehler), `outbox`, `inbox`. Rechte nur
    für `va_notification` (`personal_grant_statements`), in `APP_SCHEMAS`, nicht in `SCHEMAS`.
  - Der Handler am Consumer `notification-private` läuft über einen eigenen `ReliableBus` mit
    Inbox und Outbox in `digest`. Ist der Slot schon verschickt, geht nur `digest.sent` noch
    einmal raus, keine zweite Mail. Sonst rendern, speichern und verschicken. Scheitert der
    Versand, kommt `va.digest.run.failed` (Stufe `notification`, Grund = Art des Fehlers),
    ohne erneute Zustellung.
  - Contracts:
    - `DigestSentV1` (`va.notification.digest.sent`, 24 h): digest_id, subscription_id,
      slot_id, attempt, owner_user_id; nur IDs.
    - `DigestOverviewV1.positions` (additiv, `DigestPositionV1`): portfolio liefert die
      Positionen für die CSV (BER-11).
    - RPCs `notification.digests.list` und `notification.digests.get`: je Nutzer, ein fremder
      Bericht ist leer.
  - Rendern in `va_notification.domain.digest` mit Jinja (`digest.html.j2`, `autoescape`):
    - Daten in der Zeitzone des Abos, Beträge deutsch formatiert, Links nur `http(s)`.
    - Footer mit Datenstand (Kurse, Bewertungslauf) und Disclaimer.
    - Golden-Master unter `tests/golden/digest/`: festes Beispiel, fester Zeitpunkt, HTML
      byte-gleich, CSV mit BOM, `;` und Dezimalkomma.
    - Die Profil-Version kennt der Bericht nicht: Die Kopie der Scores in portfolio trägt sie
      nicht.
  - web-api: `digest.sent` vermerkt den Slot als verschickt (`ReportScheduler.record`).
  - Löschen: `va_notification.adapters.postgres.digest_erasure.erase_user` (Berichte, Versand,
    Outbox nach Nutzer), Platz in `src.erase_user`.
- **Umgesetzt (03.12.2026):** wie im Entwurf, dazu:
  - `va_platform.db.ddl.digest_grant_statements`; `va_notification` hat damit zwei Schemas
    (`tests/db/test_service_roles.py`).
  - Jinja mit `trim_blocks` und `lstrip_blocks`. Golden-Master `digest.html`, `digest.txt` und
    `positions.csv` unter `tests/golden/digest/`.
  - Der Consumer `notification-private` hat zwei Filter; nur `va_notification.entrypoints.service`
    verdrahtet die Berichte, der Batch und `src.worker` nicht.
  - Tests:
    - `tests/test_golden_digest.py` (Rendern, Escaping, Ortszeit)
    - `services/notification/tests/test_digest_handler.py` (Versand, keine zweite Mail,
      Fehler)
    - DB: `tests/db/notification/test_digest.py` (Speicher, Rechte, Archiv per RPC,
      Löschen) und `tests/db/test_erase_user.py`
    - über NATS: `tests/db/test_digest_nats.py`
    - Rechte: `tests/test_nats_permissions.py`
    - web-api: `services/web-api/tests/test_report_slots.py` (`digest.sent`)
  - **Review (`/code-review high`):** behoben, dass der Worker Berichte ohne Handler still
    bestätigte (`wire_digests` auch in `src.worker`), dass ein Datenbankfehler nach dem Versand
    eine zweite Mail auslösen konnte, und dass Namen in der CSV als Formel gelesen werden
    konnten (Apostroph davor).
  - **Review (`/security-review`):** ohne Befund (autoescape, Links nur `http(s)`, Archiv je
    Nutzer, Rechte nur für `va_notification`, Löschen mit Versand und Outbox). Für D7.6: Die
    Endpunkte des Archivs nehmen `user_id` nur aus der Sitzung.

**D7.6 Endpunkte und Ansicht „Berichte“** (BER-07, BER-08, BER-09)
- **Test:** `…/preview` (rendern, nicht senden), `…/send-now` (höchstens einmal je Minute),
  `GET /digests`, `GET /digests/{id}`; `digest.sent` an `user:<id>`; Seite „Berichte“: Abos
  anlegen, ändern, pausieren, beenden, Vorschau abgeschottet wie die Mail im Lauf-Detail,
  „Jetzt senden“, Archiv; E2E: „Jetzt senden“ bringt die Mail in Mailpit an die Adresse des
  Testnutzers; Playwright mit axe.
- **Review:** `/code-review high`, `/security-review` (HTML aus dem Bericht im UI).
- **Geschnitten (04.12.2026) in zwei Pakete:**
  - **D7.6a Endpunkte:** `…/{id}/preview` rendert, ohne zu senden. Dazu fragt das web-api
    portfolio (RPC `portfolio.digests.prepare`: die Bausteine für Nutzer, Depots, Bausteine und
    Zeitraum) und dann notification (RPC `notification.digests.render`: Betreff und HTML).
    `…/{id}/send-now` legt einen Slot der Art `manual` an, mit Termin auf die Minute: ein
    zweiter in derselben Minute ergibt 429, ohne aktives Abo oder ohne Adresse 409.
    `GET /digests` und `GET /digests/{id}` lesen das Archiv per RPC. `user_id` kommt immer aus
    der Sitzung (Befund aus D7.5). `va.notification.digest.sent` geht an `user:<id>`.
    OpenAPI-Snapshot, TS-Client, `test_authz.py`.
  - **D7.6b Ansicht:** die Seite „Berichte“ (Abos anlegen, ändern, pausieren, beenden;
    Vorschau abgeschottet wie die Mail im Lauf-Detail; „Jetzt senden“; Archiv) und der E2E-Test
    bis in Mailpit, Playwright mit axe.
- **Umgesetzt D7.6a (04.12.2026):** wie geschnitten, dazu:
  - `ReportScheduler.period` (auch für die Vorschau, ohne Angabe bis jetzt) und `request_now`
    (`NotActive`, `TooSoon`).
  - `DigestBuilder.parts` in portfolio (Bericht und Vorschau gleich), `render_parts` in
    notification (Golden-Master unverändert).
  - Tests:
    - `tests/test_digests_api.py` (Vorschau, „Jetzt senden“, Archiv, 404, 409, 429, 503, Topic)
    - `services/web-api/tests/test_report_slots.py` (`request_now`, Zeitraum)
    - `services/portfolio/tests/test_portfolio_rpc.py` (Bausteine per RPC)
    - `test_authz.py` (`/digests` nur mit echter Sitzung)
  - **Review (`/code-review high`):** zwei Kleinigkeiten bewusst gelassen:
    - Eine Vorschau über 1 MB (sehr viele Depots und News) endet als 503 nach dem Timeout statt
      mit einer eigenen Meldung. Der Versand selbst ist auf 900 kB begrenzt.
    - Ohne Scheduler antworten Vorschau und „Jetzt senden“ mit 503 vor der Prüfung des Besitzes.
  - **Review (`/security-review`):** ohne Befund (Sitzung, Besitz vor jedem RPC, Nutzer immer aus
    der Sitzung, Empfänger nur aus dem Konto, Topic nur des Besitzers).
- **Umgesetzt D7.6b (04.12.2026):** wie geschnitten, dazu:
  - Seite `/reports` (`ReportsPage`, `ownerGuard`, in der Navigation „Berichte“ nur angemeldet):
    je Abo eine Karte mit Termin als Satz (`describeSchedule`), Status, Depots, Bausteinen,
    Adresse und nächstem Termin. Aktionen nach Status: Vorschau, „Jetzt senden“ (nur aktiv),
    Bearbeiten, Pausieren oder Fortsetzen, Beenden mit Rückfrage; ein beendetes Abo hat keine.
  - Dialog „Neues Abo“/„Abo ändern“ (`SubscriptionDialog`): Intervall, Wochentag oder Tag im
    Monat (auch letzter Handelstag), Uhrzeit, alle N Tage ab Datum, Bausteine, Depots (keins:
    alle eigenen). Ändern mit `If-Match`.
  - Vorschau und Archiv im Dialog `DigestViewDialog`: die Mail im `iframe` mit leerem
    `sandbox`, wie im Lauf-Detail. Muster-Klasse `.mail-frame` für beide (Styleguide).
  - „Jetzt senden“ leert die Outbox in `identity` gleich nach der Antwort
    (`publish_identity_outbox`, wie die Bestätigungsmail), nicht erst mit dem Takt von 30 s.
  - Glossar-Gruppe „Berichte“, Icons `mail`, `send`, `pause`, `refresh`.
  - Tests:
    - `reports/*.spec.ts` (Karten, Aktionen je Status, Vorschau im `sandbox`, 409, 429,
      Rückfrage beim Beenden, Archiv, Tooltips)
    - `tests/test_digests_api.py` (Outbox gleich nach „Jetzt senden“)
    - `frontend/e2e/reports.spec.ts`: Nutzer mit Adresse, Abo im UI, Vorschau, „Jetzt senden“,
      Mail in Mailpit, Archiv, axe hell und dunkel; `/reports` auch in `design.spec.ts`.
  - Gefunden beim Testen: `[value]` am nativen `select` greift, bevor die Optionen stehen; der
    Dialog setzt `[selected]` je Option.
  - **Review (`/code-review high`):** drei Kleinigkeiten behoben: Startdatum „alle N Tage“ in
    Ortszeit statt UTC, ohne Uhrzeit kein Speichern (statt still 07:00), bei 503 der Grund vom
    web-api statt „Ist der Server erreichbar?“.
  - **Review (`/security-review`):** ohne Befund (HTML nur im `iframe` mit leerem `sandbox` und
    der CSP der App, im Template mit Autoescape und nur `http(s)`-Links; Besitz und Nutzer aus
    der Sitzung vor jedem Zugriff; die Outbox leert nur, was schon darin steht).

**D7.7 Sofortmeldung** (BER-10, Soll)
- **Test:** portfolio meldet `va.portfolio.alert.raised` (Depot, Zahl neuer kritischer Hinweise
  und Ad-hoc-Mitteilungen, ohne Inhalte); das web-api legt für Abos mit Sofortmeldung höchstens
  einen Slot der Art `alert` je Depot und Tag an, mit den Bausteinen Hinweise und News.
- **Review:** `/code-review high`.
- **Umgesetzt D7.7 (04.12.2026):** wie geschnitten, ohne Migration (die Art `alert` steht seit
  D7.3 in `identity.report_slot`), dazu:
  - Contract `AlertRaisedV1` (`portfolio.alert.raised`, 24 h, öffentlich, nur IDs und Zahlen,
    mindestens ein Anlass); NATS-Rechte unverändert (`va.portfolio.>`).
  - portfolio: `alert_reasons` (kritisch neu oder kritisch geworden, neues HIN-N01), Event mit
    dem Lauf in einer Transaktion (`save_run(events=…)`).
  - web-api: `ReportScheduler.alert` am Event-Consumer; Termin Mitternacht in der Zeitzone des
    Abos, Bausteine Hinweise und News, Zeitraum ab der letzten Mail gleich welcher Art; die
    Store-Abfragen `last_sent`/`first_start` mit `kinds`, die regulären Berichte ohne
    Sofortmeldungen. Wiederholung ab dem Anlegen und nur mit eingeschalteter Sofortmeldung.
  - notification: Betreff, Titel und Überschrift „Sofortmeldung“; der Golden-Master des
    Depotberichts bleibt byte-gleich.
  - UI: Schalter „Sofortmeldung“ im `SubscriptionDialog`, Zeile auf der Karte, Glossar
    `report_alerts`.
  - **Review (`/code-review high`):** zwei Befunde behoben:
    - Der Consumer des web-api prüft kein Höchstalter. Nach einem Ausfall kämen deshalb alte
      Anlässe als mehrere gleiche Sofortmeldungen. Jetzt verfällt ein Anlass nach 24 h
      (`ALERT_MAX_AGE`), und einen Anlass vor dem Ende der letzten Mail deckt diese ab.
    - Ein Fehler bei einem Abo wurde nur geloggt, das Event galt trotzdem als verarbeitet. Jetzt
      wirft `alert` nach den übrigen Abos, und JetStream stellt erneut zu.

    Bewusst so gelassen: Der Schlüssel ist Abo und Tag, wie die Spezifikation es vorgibt, nicht
    Depot und Tag.
  - Tests: `test_contracts_v1.py`, `services/portfolio/tests/test_hints.py`
    (`TestAlertReasons`), `test_hint_runs.py` (`TestAlerts`), `test_depot_news.py`,
    `services/web-api/tests/test_report_slots.py` (`TestAlert`),
    `tests/db/web_api/test_report_slots.py` (Arten), `tests/test_golden_digest.py`,
    `reports/*.spec.ts`.

**Fertig, wenn:** ein Bericht im gewählten Intervall in Mailpit ankommt (mit D7.6).

#### Stufe D8 – depot-gateway, Port `DepotSource`, Datei-Adapter 🔒

Spezifikation: [depot/bankanbindung.md](depot/bankanbindung.md), Entscheidung
[ADR-0014](../adr/0014-bankanbindung-nur-lesend-ueber-ports.md). Geschnitten am 04.12.2026 in fünf
Pakete. Jedes Paket bekommt `/code-review high` und `/security-review` (🔒).

- **Ausgangslage im Code:** Das eigene Format liest portfolio (`va_portfolio.domain.holdings_file`,
  D3.5): `…/import/preview` und `…/import` mit `If-Match`, Datei als JSON mit Base64, höchstens
  640 KiB und 1000 Zeilen, Depotstand mit Herkunft `import` und dem SHA-256 der Datei. Private
  Events laufen über `VA_PRIVATE`, jeder Dienst hat einen eigenen NATS-Nutzer (D1.5).
  `run_service` (`va_platform.service`) setzt heute eine Datenbank und einen Consumer voraus.
- **Schnitt:** D8 baut nur, was sein Ziel braucht: Eine Datei in fremdem Format kommt über den
  Port ins Depot. Bankverbindungen, Konten, Abrufe mit Fortschritt (`rpc.va.bank.sync.*`,
  `live.va.bank.sync.progressed`), `priv.va.bank.holdings.fetched`, `portfolio.depot_link` und das
  Schema `bank` kommen mit ihrem ersten echten Nutzer, dem FinTS-Adapter, in D9. So hat D8 weder
  eine PIN noch eine Migration. Der Port mit seiner Zustandsmaschine entsteht trotzdem jetzt, mit
  einem Fake-Adapter getestet (bankanbindung.md, „Tests und Abnahme“).
- **Offen aus D1.5:** NATS prüft die Antwortadresse einer Anfrage nicht. Ein Dienst könnte
  JetStream eine Nachricht an `rpc.va.bank.…` zustellen lassen und so die Regel „nur das web-api
  sendet `rpc.va.bank.>`“ umgehen. D8.3 signiert deshalb jede Anfrage an depot-gateway.
- **Persönliche Daten:** Eine Datei mit Beständen reist nur per Request/Reply (Core-NATS, nicht
  gespeichert). depot-gateway speichert in D8 nichts.

**D8.1 Port `DepotSource` und normierter Bestand** (BANK-01, 02, 03, 04, 07, 14)
- **Test:** neues Workspace-Mitglied `services/depot-gateway` (`va_depot_gateway`, Rezept „Neues
  Workspace-Mitglied“, noch ohne Image). Contract `HoldingsStatementV1` mit Positionen, Kasse,
  Warnungen und abgelehnten Zeilen (`va_contracts.bank`), dazu `SourceInfoV1` (Fähigkeiten,
  Anmeldeart). Port `DepotSource` in `va_depot_gateway.application.ports`: nur `start`,
  `resume`, `cancel` und `info`, ein Test hält das fest. Zustandsmaschine `SyncRunner`: ein
  Fake-Adapter mit sofortigem Ergebnis, mit Freigabe und Antwort, mit Fehler; Abbruch nach
  5 Minuten ohne Freigabe; höchstens ein Abruf je Verbindung; keine Wiederholung; ein fremder
  Nutzer sieht den Abruf nicht. Die PIN steckt in einem Typ, der sich nicht ausgibt, und fehlt
  in Logs, Zustand und Fehlertexten (Test durchsucht die Ausgaben).
- **Review:** `/code-review high`, `/security-review`.
- **Umgesetzt D8.1 (04.12.2026):** wie geschnitten, dazu:
  - `va-depot-gateway` steht in der Gruppe `dev` des Root, nicht in den Laufzeitabhängigkeiten:
    Das App-Image (`--no-dev`), der Batch und der Worker enthalten es nicht (ADR-0014).
    import-linter verbietet `src` den Import (`Der Batch kennt depot-gateway nicht`); die
    übrigen Services hält der Vertrag der Unabhängigkeit fern. Das Dockerfile bindet seine
    `pyproject.toml` in jedem ersten `uv sync` ein, sonst scheitert `--locked`.
  - `va_contracts.bank`: Konto- und Depotnummer nur als `…` mit höchstens vier Zeichen
    (`MaskedAccount`), Währungen ISO 4217, Mengen und Beträge wie beim Depotstand; Positionen
    nur mit ISIN, eine Zeile ohne ISIN lehnt der Adapter ab.
  - Port: `start(handle, request)` statt `start(request)`. Den `SyncHandle` mit der `sync_id`
    (zufällig, 128 Bit) vergibt `SyncRunner`; der Adapter erkennt daran seinen Dialog.
  - `Secret` (`va_depot_gateway.domain.secrets`): zeigt sich nur als `***`, lässt sich weder
    kopieren noch pickeln, nie leer. Die Schritte des Ports zeigen in `repr` weder Geheimnisse
    noch Dateiinhalte, Bilder, Bestände oder den Zustand der Verbindung.
  - `SyncRunner` (`va_depot_gateway.application.syncs`): threadsicher, Adapter außerhalb der
    Sperre und genau einmal je Schritt, Antworten nur im Zustand `challenge`. Eine Ausnahme des
    Adapters ergibt `bank_error`, im Log nur ihr Typ, danach `cancel`. Dieselbe Challenge
    (warten auf die App) lässt die Frist von 5 Minuten weiterlaufen, eine neue startet sie neu;
    ein Adapter, der beim Start 5 Minuten nicht antwortet, endet ebenfalls (`bank_error`).
    Fertige Abrufe vergisst `expire` nach 15 Minuten (`KEEP_FINISHED`). Ein Fehler im
    `listener` hält keinen Abruf auf.
  - **Review (`/code-review high`):** vier Befunde behoben, alle mit Test:
    - Nach dem Abbruch lief der Adapter weiter, ein neuer Abruf auf derselben Verbindung startete
      trotzdem: zwei Anmeldungen mit derselben PIN. Jetzt gilt ein Abruf als offen, solange sein
      Adapter arbeitet, und `expire` vergisst ihn so lange nicht.
    - Ein Dialog, den der Adapter erst nach dem Abbruch öffnete (Challenge), blieb offen. Jetzt
      bekommt er ein zweites `cancel`; der Port beschreibt, dass `cancel` jederzeit und mehrfach
      kommen kann. Nach dem Abbruch ruft der Runner den Adapter nicht mehr.
    - Die Frist von 5 Minuten schnitt eine Antwort ab, die vor der Frist kam. Jetzt zählt sie nur,
      solange kein Adapter arbeitet; ein hängender Aufruf endet nach `CALL_TIMEOUT` (5 Minuten ab
      dem Aufruf), eine Antwort nach der Frist ergibt `sca_timeout` ohne Aufruf.
    - Der `listener` konnte „cancelled“ vor „challenge“ hören. Jetzt meldet der Runner unter einer
      eigenen Sperre und nur, was noch gilt.
    - Dazu: Kommentar im Root-`pyproject.toml` (Image erst ab D8.3), Recherche im Commit.
  - **Review (`/security-review`):** keine Lücke. Für D9 festgehalten: depot-gateway prüft selbst,
    dass die Verbindung dem Nutzer gehört (das web-api sieht das Schema `bank` nicht), bevor
    `SyncRunner.start` läuft. Fortschritt und Antworten nennen ihre Felder einzeln (`sync_id`,
    `state`, `challenge`), nie `connection_state` und nie den ganzen `SyncStatus`.

**D8.2 Datei-Adapter Portfolio Performance** (BANK-09)
- **Test:** `va_depot_gateway.adapters.files`: der CSV-Export von Portfolio Performance
  ([Recherche](../research/2026-12-portfolio-performance-csv.md)) als `HoldingsStatementV1`, über
  den Port (erster Schritt liefert sofort das Ergebnis). Fixtures mit Umlauten, Dezimalkomma,
  Tausenderpunkten, UTF-8 mit und ohne BOM, Windows-1252, Anleihe mit Nennwert, Zeile ohne ISIN,
  leerer Datei und fremdem Format (abgelehnt mit Grund). Grenzen wie beim eigenen Format
  (640 KiB, 1000 Zeilen). Kein Netz, keine Speicherung.
- **Review:** `/code-review high`, `/security-review` (Parser fremder Dateien).
- **Umgesetzt D8.2 (04.12.2026):** `PortfolioPerformanceCsv` und
  `parse_statement_of_assets` in `va_depot_gateway.adapters.files`, dazu:
  - Nur die Vermögensaufstellung (Berichte → Vermögensaufstellung → Daten exportieren).
    Den Export der Depotumsätze erkennt der Adapter am Kopf und lehnt ihn mit Hinweis ab:
    Buchungen ergeben erst mit allen Vorgängen einen Bestand.
  - Spalten nur über ihren Namen (deutsch, englisch, beliebige Reihenfolge), Pflicht sind
    Bestand und ISIN. Das Zahlenformat gilt je Datei: Trennzeichen `,` englisch, `;`
    deutsch oder schweizerisch, erkannt an den Zahlen. Bleibt es offen (nur `1.500`), lehnt
    der Adapter die Datei ab, statt zu raten; ebenso den diskreten Modus (`***`).
  - Summen-, Kategorie- und Kontozeilen (ohne Bestand und ISIN) zählen nicht. Ein
    Wertpapier, das die Klassifizierung auf mehrere Zeilen teilt, wird zusammengezählt,
    mit Warnung; Marktwert und Einstand nur bei gleicher Währung. Fehlerhafte Zeilen stehen
    mit Grund in `rejected[]`, die übrigen bleiben.
  - Beträge ohne Währungscode sind in der Basiswährung der PP-Datei. Sie steht nicht im Export,
    folgt aber aus einem Kurs ohne Code und der Spalte Währung; sonst bleibt die Währung leer.
    Pence (`GBX`, auch `ZAC`, `ILA`) werden zur ISO-Währung. Stichtag ist das jüngste
    Kursdatum (ISO oder `TT.MM.JJJJ`), ohne Kursdatum gibt es eine Warnung.
  - Anleihen führt PP in Stück zu 100 Nennwert mit Kurs in Prozent. Welche Zeile eine
    Anleihe ist, weiß der Adapter nicht (keine Stammdaten). Dafür das neue optionale Feld
    `HoldingsStatementV1.bond_nominal_per_piece` (hier 100), umgerechnet wird in D8.4.
  - UTF-8 mit oder ohne BOM, sonst Windows-1252; Namen über `MAX_TEXT` gekürzt.
  - Die Proben sind synthetisch nach dem Quellcode von PP 0.90 (Entscheidung des Users,
    keine echte Datei); in D8.5 prüft der E2E-Test mit derselben Art Datei.
  - **Review (`/code-review high`):** drei wichtige Befunde und sieben kleinere behoben, alle
    mit Test:
    - Die englische Tabelle der Umsätze heißt im Kopf auch „Shares“ und kann die ISIN zeigen:
      Käufe und Verkäufe wurden zum Bestand addiert. Jetzt ist jeder Kopf mit Datum und Typ
      ein Umsatz-Export (abgelehnt), und mehrfache Wertpapiere ohne Kategoriezeilen werden
      abgelehnt statt zusammengezählt.
    - Eine ISIN mit hochgestellter Ziffer ließ `valid_isin` mit `ValueError` scheitern, die
      ganze Datei endete als `bank_error`. `valid_isin` (`va_contracts.securities`) prüft jetzt
      zuerst auf ASCII; das behebt auch die eigene Datei in portfolio und
      `/securities/{isin}` im web-api (dort vorher 500). Dazu fängt der Adapter je Zeile jeden
      `ValueError` ab.
    - Eingeklappte Kategorien fehlen im Export: Hat „Anleihen (2)“ weniger Zeilen als
      angekündigt, gibt es eine Warnung.
    - Kleinere: unlesbarer oder negativer Kurs, Marktwert, Einstand bleibt leer mit Warnung
      (statt die Position zu verwerfen), ebenso beim Zusammenzählen; der Hinweis auf
      Depotumsätze kommt vor der Zeilengrenze; ein offenes Anführungszeichen meldet seine
      Anfangszeile mit eigenem Grund; Komma-Dateien mit Apostroph (de_LI) und Lakh (en_IN);
      Basiswährung aus der Spalte Währung; Trennzeichen aus der Kopfzeile, BOM vor
      Windows-1252; Warnung „zusammengezählt“ nur nach Erfolg, Bestand mit Währungscode
      abgelehnt, Pence, Kursdatum `TT.MM.JJJJ`, Steuerzeichen aus Zellen entfernt.
    - Gründe abgelehnter Zeilen zitieren bis zu 40 Zeichen der Zelle, wie beim eigenen Format.
      Für D8.3 festgehalten: depot-gateway loggt keine Ablehnungen und keine Warnungen.
  - **Review (`/security-review`):** keine Lücke; die ISIN mit hochgestellter Ziffer (oben)
    als Robustheit gemeldet.

**D8.3 Dienst depot-gateway** (BANK-01, ADR-0014)
- **Test:** eigener Container und eigenes Image (`va-depot-gateway`, Stufe im Dockerfile, CI,
  `docker-compose.yml`), läuft nicht im Worker. `run_service` ohne Datenbank und ohne Consumer.
  NATS-Nutzer `depot_gateway`: empfängt nur `rpc.va.bank.>`, sendet nur Antworten; nur das
  web-api sendet `rpc.va.bank.>` (`nats.conf`, `tests/test_nats_permissions.py`). RPCs
  `bank.sources` und `bank.file.parse`. Jede Anfrage trägt eine Signatur (HMAC-SHA256 über
  Subject, Zeitpunkt und Inhalt, Schlüssel `BANK_RPC_KEY` nur bei web-api und depot-gateway,
  höchstens 60 s alt); ohne gültige Signatur antwortet depot-gateway nicht. Ein Test lässt
  JetStream eine Nachricht an `rpc.va.bank.file.parse` zustellen und erwartet, dass sie nichts
  bewirkt. `make check-j4125` für das neue Image.
- **Review:** `/code-review high`, `/security-review`.
- **Umgesetzt D8.3 (04.12.2026):** wie geschnitten, dazu:
  - Signatur in `va_platform.signing` (`RpcKey`): Header `Va-Signature`, `Va-Signed-At`
    (Millisekunden) und `Va-Nonce` (32 Hex-Zeichen), HMAC-SHA256 über eine Domäne
    (`va-rpc-v1`), Subject, Zeitpunkt, Nonce und Inhalt. Höchstens 60 s alt, auch nicht aus der
    Zukunft; jede Nonce gilt einmal (Cache bis zum Ablauf, gefüllt erst nach gültigem MAC).
    Schlüssel mindestens 32 Zeichen, `repr` zeigt `RpcKey(***)`, nicht kopier- oder
    speicherbar. `NatsBus.call(..., key=)` signiert, `NatsBus.serve(..., key=)` verwirft
    Anfragen ohne gültige Signatur ohne Antwort (Log nur mit Subject).
  - Der Test mit JetStream legt als market-data einen Push-Consumer an, der an
    `rpc.va.bank.file.parse` zustellt: Die Nachricht kommt an, bewirkt aber nichts. Ein
    Mitschnitt der echten Anfrage (Replay) ebenso. An einen Subject, den nur eine Queue-Gruppe
    abonniert, stellt JetStream nur mit derselben `deliver_group` zu; der Name
    (`depot-gateway`) ist kein Geheimnis, der Test setzt ihn deshalb wie ein Angreifer.
  - `va_platform.service`: `BusSettings` (nur NATS und Tracing), `ServiceSettings` erbt davon
    und ergänzt die Datenbank. `run_stateless_service` startet den Bus ohne Stream und Consumer
    (`NatsBus(consumers=(), streams=())`), `stateless_main` ist der Einstieg mit demselben
    Rahmen wie `service_main` (Exit 2 bei fehlender Konfiguration oder ohne NATS).
  - Der NATS-Nutzer heißt `depot-gateway` (wie die übrigen mit Bindestrich, nicht
    `depot_gateway`): liest nur `rpc.va.bank.>` und seine Inbox, sendet nichts außer Antworten
    (`allow_responses`); nur das web-api sendet `rpc.va.bank.>`.
  - `bank.file.parse` trägt nur Format und Bytes (höchstens 640 KiB), weder Nutzer noch
    Dateiname: depot-gateway braucht beides nicht. `BankRpc` liest die Datei sofort über
    `DepotSource.start` ohne `SyncRunner` (keine Freigabe, kein Zustand) und schließt sie mit
    `cancel`, auch nach einem Fehler. Unbekanntes Format oder eine Bank: `not_found`; unlesbar:
    `invalid` mit dem Grund des Adapters; Ausnahme im Adapter: `internal` mit festem Text, im
    Log nur ihr Typ. Kein Inhalt, keine Ablehnung und keine Warnung im Log.
  - Image `va-depot-gateway` (Stufe `depot-gateway`), Container in allen drei Compose-Dateien
    (NAS, lokal, E2E), ohne Datenbank und ohne Port, abhängig nur von NATS. `BANK_RPC_KEY`
    bekommt in `docker-compose.yml` nur depot-gateway; das web-api erst mit D8.4, wenn es
    fragt. Der Batch (Profil `run`) liest die ganze `.env` und sieht ihn deshalb, nutzt ihn aber
    nicht.
  - J4125: Das App-Image enthält depot-gateway nicht. Ein Test hält fest, dass alle Pakete des
    Image `va-depot-gateway` (aus `uv.lock`) auch im App-Image stehen; dessen J4125-Prüfung
    deckt es damit ab.
  - **Review (`/code-review high`, `/security-review`):**
    - Ein Konfigurationsfehler gab den Text von pydantic aus, und der zitiert die Eingabe: bei
      einem fehlenden Feld alle übrigen Werte (`NATS_URL` mit Passwort), bei einem zu kurzen
      Schlüssel den Schlüssel. Jetzt nennt `va_platform.service.config_error` nur Feld und
      Grund, in den Services, im Worker und im Batch.
    - Eine Antwort über `max_payload` von NATS (1 MiB) ging nicht raus, der Aufrufer lief in den
      Timeout. Jetzt antwortet der Bus mit `internal` („Antwort zu groß“).
    - Der Platzhalter von `BANK_RPC_KEY` in `.env.example` ist kürzer als 32 Zeichen: Wer ihn
      nicht ersetzt, bekommt Exit 2 statt eines Schlüssels aus dem Repo.
    - Verworfene Anfragen meldet das Log höchstens einmal je Minute und Subject, mit ihrer
      Anzahl (`RejectedRequests`).
    - Der Test der Streams lief in der CI gegen einen Server, auf dem andere Tests `VA_EVENTS`
      schon angelegt hatten. Jetzt belegt ein Abonnent auf `$JS.API.>`, dass der Dienst die
      JetStream-API nicht aufruft.

**D8.4 Import über den Port** (DEP-05, BANK-03, BANK-09)
- **Test:** `GET /api/v1/bank/sources` (Datei-Adapter mit Fähigkeiten);
  `…/import/preview` und `…/import` nehmen ein optionales `source` (Standard: das eigene
  Format). Mit einem Datei-Adapter fragt das web-api depot-gateway (`bank.file.parse`) und gibt
  den normierten Bestand an portfolio. portfolio gleicht ihn mit dem Depotstand ab wie eine
  eigene Datei (neu, geändert, entfällt, nicht erkannt) und legt beim Übernehmen einen Depotstand
  mit Herkunft `import` und dem SHA-256 der Datei an. Ohne depot-gateway 503 nur für fremde
  Formate. OpenAPI-Snapshot und TS-Client additiv, Einträge in `test_authz.py`.
  Aus D8.2: Zeilen in Stück eines Wertpapiers, das portfolio als Anleihe kennt, rechnet es
  mit `bond_nominal_per_piece` in Nennwert um; passt der Kurs nicht zu einem Prozentkurs
  (von Hand in PP angelegte Anleihe), bleibt die Zeile mit Hinweis im Abgleich. Beträge ohne
  Währung gelten als EUR, der Abgleich sagt das.
- **Review:** `/code-review high`, `/security-review`.
- **Umgesetzt D8.4 (06.12.2026):** wie geschnitten, dazu:
  - web-api: Router `api/bank.py` (`GET /bank/sources`, nur mit echter Sitzung wie die Depots),
    `RemoteBank` (`va_web_api.rpc`, signiert mit `WEB_API_BANK_RPC_KEY`). Ohne NATS, ohne
    Schlüssel oder mit einem kürzer als 32 Zeichen (Platzhalter aus `.env.example`) gibt es
    keinen Zugang: Das web-api startet trotzdem, fremde Formate antworten 503, das Log nennt
    nur die Variable. `docker-compose.yml` gibt `BANK_RPC_KEY` jetzt web-api und
    depot-gateway, die E2E-Prüfung hält fest, dass beide denselben bekommen.
  - Fehler: unbekanntes Format (`not_found`) und unlesbare Datei (`invalid`, Grund des
    Adapters) 422, Ausnahme im Adapter (`internal`) 502, depot-gateway nicht erreichbar 503
    (`BankUnavailable`, wie die übrigen Dienste). Das eigene Format braucht depot-gateway nicht.
  - An portfolio geht nur, was der Abgleich braucht: Position, ISIN, Menge, Einheit, Kurs,
    Einstand mit Währung, abgelehnte Zeilen, Warnungen, Stichtag, Nennwert je Stück und die
    Anzahl der Konten der Kasse (`cash_accounts`). Namen, WKN, Marktwerte, Kursdatum,
    Kaufposten, Depot- und Kontonummern und Guthaben bleiben im web-api. RPCs `portfolio.holdings.statement.preview` und `.import` (`va_contracts.rpc.v1`),
    der SHA-256 rechnet das web-api aus den Bytes der Datei.
  - portfolio: `va_portfolio.domain.statement` macht aus dem Bestand Zeilen wie beim eigenen
    Format, danach derselbe Abgleich (`DepotService.preview_statement`,
    `import_statement`). `ImportPreviewV1` trägt `as_of` und `warnings` (optional, im
    web-api Pflichtfelder). Eine ISIN zum zweiten Mal ist nicht erkannt, eine
    Beobachtungsliste übernimmt keinen Bestand, abgelehnte Zeilen verhindern das Übernehmen
    (422 wie beim eigenen Format). Notiz und Kasse bleiben wie im Depotstand.
  - Anleihen: Als Anleihe gilt eine ISIN mit Anlageklasse `bond` in den Stammdaten, ohne
    Stammdaten eine, die der bisherige Depotstand in Nennwert führt. Umgerechnet wird nur bei
    einem Kurs zwischen 5 und 250 (`PERCENT_PRICE`): Eine von Hand in Portfolio Performance
    angelegte Anleihe (Stück zu 1000 oder zu 1 Euro) hätte sonst einen geratenen Nennwert.
    Ohne Kurs oder ohne `bond_nominal_per_piece` ebenfalls nicht erkannt.
  - Einstand ohne Währung als EUR, in fremder Währung nicht übernommen, beides mit Warnung.
    In fremder Währung und ohne Einstand in der Quelle bleibt der bisherige der Position.
  - `LocalCaller(key=)` prüft Signaturen wie der Bus, die Tests des web-api fragen darüber
    das echte `BankRpc` mit dem echten Adapter.
  - **Review (`/code-review high`, `/security-review`):**
    - Die Golden-Files der neuen RPCs und der Katalog in `tests/test_contracts_rpc.py` fehlten.
    - Ein Einstand in fremder Währung löschte den bisherigen der Position. Jetzt bleibt er, wie
      ohne Einstand in der Quelle.
    - Die Kasse ging mit Kontonummer und Guthaben an portfolio. Jetzt nur ihre Anzahl.
    - Ein Bestand ohne jede Zeile hätte alle Positionen entfallen lassen; jetzt ein Fehler wie
      beim eigenen Format.
    - `GET /bank/sources` nennt die 502 in OpenAPI; ein Kommentar zum leeren Schlüssel war
      falsch (Compose bricht ohne ihn ab).
    - Bewusst so: Das web-api lässt eine Datei in fremdem Format lesen, bevor portfolio das
      Depot prüft. Ein fremdes Depot sieht dann zuerst den Fehler der eigenen Datei, erfährt aber
      nichts über das Depot; eine zusätzliche Anfrage an portfolio je Import lohnt das nicht.
    - Security-Review ohne Befund.

**D8.5 Ansicht und Abnahme**
- **Test:** im `ImportPanel` die Wahl des Formats aus `GET /bank/sources` (eigenes Format,
  Portfolio Performance), Texte und Glossar; E2E: eine Portfolio-Performance-CSV im UI
  importieren, Abgleich prüfen, übernehmen, Depotstand mit Herkunft `import` (axe hell und
  dunkel).
- **Review:** `/code-review high`, `/security-review`.
- **Umgesetzt D8.5 (06.12.2026):** wie geschnitten, ohne Änderung an API und Contracts:
  - `ImportPanel`: Formatwahl als natives `select` (wie bei den News, ohne Overlay im Bundle),
    Quellen per `bankSourcesResource`, nur `kind = file` mit `holdings`. Text je Format aus
    `FILE_FORMATS` und den Fähigkeiten (BANK-02). `source` gilt für Abgleich und Übernehmen
    gemeinsam, ein Formatwechsel verwirft den Abgleich. Stand laut Datei und Anmerkungen der
    Quelle unter der Zusammenfassung.
  - Ohne depot-gateway (Fehler bei `/bank/sources`) nur das eigene Format, mit Satz dazu; 502
    und 503 beim Lesen haben eigene Meldungen. Ein archiviertes Depot fragt nicht.
  - Glossar: „Dateiformat“ (Tooltip am Feld) und „Stand laut Datei“.
  - Tests: `import-panel.spec.ts` (Formate, Text nach Fähigkeiten, `source`, Stand und
    Anmerkungen, Wechsel, ohne depot-gateway, Fehler 422/502/503, archiviert, Tooltips); E2E in
    `frontend/e2e/depots.spec.ts` mit einer synthetischen Vermögensaufstellung (axe hell und
    dunkel, Depotstand mit Herkunft `import`).
  - **Review (`/code-review high`, `/security-review`):** vier Befunde, alle behoben, mit Test:
    - Nach Archivieren und Wiederherstellen zeigte das Feld das eigene Format, die Datei ging
      aber mit dem vorher gewählten fremden. Jetzt beginnt die Wahl neu (`linkedSignal`), die
      Optionen tragen die Wahl (`[selected]`), und gesendet wird nur ein angebotenes Format.
    - Jede 503 bei fremdem Format verwies auf das eigene Format, auch ohne portfolio oder
      Datenbank. Jetzt nur, wenn das web-api depot-gateway nennt.
    - Eine Beobachtungsliste bot fremde Formate an, portfolio lehnt dort jeden Bestand ab. Sie
      hat nur das eigene Format und fragt depot-gateway nicht.
    - „Verwerfen“ ist während „Übernehmen“ gesperrt; die Meldung zum Fehler nimmt das Format
      vor der Anfrage.
    - Security-Review ohne Befund.

**Fertig, wenn:** ein Bestand aus einer Portfolio-Performance-CSV über den Port ins Depot kommt
(mit D8.5). Erreicht am 06.12.2026: Der E2E-Test von D8.5 importiert eine Vermögensaufstellung im
UI über depot-gateway.

#### Stufe D9 – DKB über FinTS 🔒

Spezifikation: [depot/bankanbindung.md](depot/bankanbindung.md), Entscheidung
[ADR-0014](../adr/0014-bankanbindung-nur-lesend-ueber-ports.md), Recherche
[DKB-Zugangswege](../research/2026-11-depot-datenquellen-und-bankzugang.md#dkb-zugangswege).
Geschnitten am 06.12.2026 in fünf Pakete. Jedes Paket bekommt `/code-review high` und
`/security-review` (🔒).

- **Ausgangslage im Code (D8):** depot-gateway läuft als eigener Container ohne Datenbank
  (`va_platform.service.stateless_main`), beantwortet nur signierte Anfragen (`bank.sources`,
  `bank.file.parse`) und steht nicht im App-Image (Gruppe `dev`, import-linter). Port
  `DepotSource` mit `start`, `resume`, `cancel`, `SyncRunner` (ein Abruf je Verbindung, nur für
  den startenden Nutzer, kein Retry, Abbruch nach 5 Minuten ohne Freigabe), `Secret` für PIN und
  TAN. portfolio gleicht einen normierten Bestand ab (`va_portfolio.domain.statement`, D8.4), das
  web-api fragt depot-gateway über `RemoteBank`. HIN-D02 steht im Katalog (`d02_bank_days`,
  Standard 30), wird aber nicht gerechnet (`NOT_EVALUATED`).
- **Stand python-fints (06.12.2026):** 5.0.1 vom 09.10.2026, `requires_python >= 3.11`, Python
  3.14 in den Klassifikatoren, reines Python. Neu ins Lockfile kämen `bleach`, `mt-940`,
  `sepaxml`, `enum-tools` (rein Python) und für die Verschlüsselung des Zustands `cryptography`;
  `lxml` ist schon da. Das entkoppelte Verfahren (`NeedTANResponse.decoupled`, erneutes
  `send_tan` bis zur Freigabe) läuft laut #183 mit 5.0.0 bei der DKB. Offen: #195 (Einstand je
  Posten geht verloren, daher eigener Parser für MT535) und #212 (TAN-Verfahren bleibt auf 999,
  Umgehung: Verfahren vor dem Dialog setzen). Der Betreuer pflegt mit wenig Zeit und nur für
  Banken, bei denen er ein Konto hat.
- **Schnitt:** Die Spezifikation stellt einen Spike mit dem Konto des Users an den Anfang. Er
  braucht die FinTS-Produktnummer (10–15 Arbeitstage nach dem Antrag) und den User am Gerät.
  Damit D9 nicht wartet, entstehen Verbindungen, Adapter, Abruf und Oberfläche zuerst ohne Bank:
  der Adapter gegen einen nachgebildeten Dialog, Abruf und UI mit einem Test-Adapter, der nur in
  Tests und im E2E-Stack läuft. Der Spike kommt mit der Abnahme an echter Bank in D9.5. Ohne
  Produktnummer bietet depot-gateway `dkb-fints` gar nicht an, gemergte Pakete ändern für die
  Nutzer also nichts. **Abbruchkriterium:** Zeigt der Spike, dass die DKB keinen Bestand per
  HKWPD liefert, endet D9 nach D9.5 ohne Bankabruf; der Datei-Import (D8) bleibt der Weg.
- **Migrationen:** D9.1 (0041, Schema `bank`), D9.3a (0042, Abrufe) und D9.3b (0043,
  `portfolio.depot_link`); 0037 gehört F2.5a, vor jeder mit Track F abstimmen.
- **Nicht in D9:** Depotumsätze (HKWDU, BANK-11, DEP-12), weitere FinTS-Banken (BANK-12), andere
  Schnittstellen (BANK-13), Abrufe im Zeitplan (BANK-06 schließt sie aus).
- **Fragen an den User** (beantwortet am 07.12.2026):
  1. Ist die FinTS-Produktnummer beantragt (offene Frage 13)? Noch nicht. Sie blockiert nur
     D9.5.
  2. Kasse: Bei der DKB ist das Verrechnungskonto meist das Girokonto. Soll sein Saldo (HKSAL)
     als Kasse des Depots zählen? Entscheidung: nur mit einem Schalter je Verknüpfung,
     standardmäßig aus; sonst bleibt die Kasse wie beim Datei-Import. Kommt mit D9.3c.

**D9.1 Schema `bank` und Bankverbindungen** (BANK-08, NUT-03, NUT-12)
- **Test:** depot-gateway bekommt eine Datenbank: Schema `bank`, Rolle `va_bank` (nur das eigene
  Schema, keine Rechte für `va_read`, `VA_BANK_PASSWORD`), Migration mit `connection`,
  `connection_version`, `connection_status`, `account` und `connection_state` (Löschschutz,
  Fremdschlüssel nur im Schema). Laufrahmen mit Datenbank, aber ohne Stream und Consumer.
  RPCs `bank.connections.list`, `.create`, `.rename`, `.end`, `.accounts` und `.export`
  (signiert, je Nutzer; eine fremde Verbindung ist `not_found`, depot-gateway prüft den Besitz
  selbst). web-api: `GET`/`POST /bank/connections`, `PUT …/{id}`, `POST …/{id}/end`,
  `GET …/{id}/accounts` (echte Sitzung wie die Depots, fremd 404, ohne depot-gateway 503);
  `/me/export` mit `bank_connections` (Anmeldename, Name, Status, Konten nur maskiert);
  Löschkommando mit dem Schema `bank`. Eine beendete Verbindung bleibt beendet. Einträge in
  `test_authz.py`, OpenAPI-Snapshot und TS-Client additiv.
- **Zu klären im Paket:** `src.erase_user` darf `va_depot_gateway` nicht importieren (App-Image).
  Vorschlag: Die Migration legt eine SQL-Funktion `bank.erase_user(user_id)` an, die
  `src.erase_user` als Besitzer in seiner Transaktion aufruft; Test wie bei den anderen
  Besitzern. Ebenso darf die Migration nichts aus `va_depot_gateway` importieren (der Dienst
  `migrate` läuft im App-Image), Modelle und migrierte Datenbank vergleicht ein eigener Test.
- **Review:** `/code-review high`, `/security-review`.
- **Umgesetzt D9.1 (06.12.2026):** wie geschnitten, Migration 0041, dazu:
  - Contracts: `BankConnectionV1`, `BankAccountV1`, `BankConnectionExportV1` mit
    `BankLabelV1`/`BankStatusV1` (`va_contracts.bank`), `LoginName` (1 bis 64 Zeichen, ohne
    Steuerzeichen und Leerraum am Rand); RPCs in `va_contracts.rpc.v1`, `archived` heißt dort
    auch „Bankverbindung beendet“. Golden-Files nur neu.
  - depot-gateway: `domain.connections`, `application.connections.Connections` (höchstens 20
    aktive je Nutzer, ein Anmeldename je Bank nur einmal aktiv, nur Banken aus `bank.sources`),
    `adapters.postgres` (`PostgresConnectionStore` mit `pg_advisory_xact_lock` je Nutzer bzw.
    Verbindung), `adapters.memory` für Tests, `entrypoints.rpc.ConnectionRpc`. Laufrahmen
    `va_platform.service.rpc_main` (`RpcServiceSettings`: NATS und Datenbank, kein
    `RUN_TIMEOUT_MINUTES`, keine Logs-Ablage).
  - Schema: `bank` steht in `APP_SCHEMAS` (Löschschutz, Outbox und Inbox wie überall), nicht in
    `SCHEMAS`; `bank_grant_statements`, Rolle in `src.db.migrate` und `db/init/01_roles.sh`.
    `migrations/env.py` nimmt `bank` aus `alembic check` (`SEPARATE_SCHEMAS`).
    Die Datenbank prüft selbst: Status und Art aus der Liste, Konto nur mit HMAC und maskierter
    Nummer, Zustand nur mit `key_id`.
  - Löschen: `bank.erase_user(bigint)` (plpgsql, `search_path` fest, `EXECUTE` nur der Besitzer),
    `src.erase_user.erase_bank`.
  - web-api: `RemoteBank` um die Verbindungen erweitert, Fehler auf 404/409/422/502 abgebildet,
    `/me/export` mit `bank_connections` (502 statt eines halben Exports).
    `/api/v1/bank/` steht in `PASSWORD_PATHS`: Eine 422 wiederholt dort keine Eingabe.
  - Compose: depot-gateway mit `DATABASE_URL` (`va_bank`), abhängig von `db`, `nats` und
    `migrate`; `VA_BANK_PASSWORD` in `db`, `migrate`, `.env.example`, `.env.local.example`,
    `docker/e2e.env`. Keine Änderung an `nats.conf` (`rpc.va.bank.>` deckt die neuen RPCs ab).
  - E2E: Der erste CI-Lauf scheiterte im Browser-Test, die Logs sind ohne Anmeldung nicht
    lesbar. Lokal nachgestellt lief die Kette durch, bis auf eine wacklige Prüfung: axe maß nach
    dem Wechsel ins dunkle Schema mitten im Farbübergang einer Feldbeschriftung zu wenig
    Kontrast. axe misst jetzt erst, wenn kein Übergang mehr läuft (`frontend/e2e/settled.ts`).
    Playwright meldet Fehlschläge in der CI zusätzlich als Annotationen (Reporter `github`), die
    ohne Anmeldung über die API lesbar sind.

**D9.2 FinTS-Adapter ohne Bank** (BANK-01, 04, 05, 10, 14)
- **Test:** `va_depot_gateway.adapters.fints` mit python-fints 5.0.x, nur im Dienst
  (`pyproject.toml` von depot-gateway, nicht im App-Image). Erlaubnisliste vor dem Senden: nur
  HKIDN, HKVVB, HKSYN, HKTAN, HKEND, HKSPA, HKWPD, HKSAL; jeder andere Vorfall wirft, bevor etwas
  das Netz erreicht (Test mit `simple_sepa_transfer` über den umhüllten Dialog, Test auf genau
  diese Liste). import-linter: nur dieses Modul importiert `fints`. Eigener Parser für MT535
  (`va_depot_gateway.domain.mt535`, reine Funktionen): ISIN, Menge in Stück oder Nennwert
  (`UNIT`/`FAMT`), Kurs, Kursdatum, Marktwert, Einstand je Posten (die DKB-Zeilen aus #195),
  Stichtag; synthetische Proben nach der SWIFT-Beschreibung, Unlesbares als Warnung oder
  abgelehnte Zeile. Abbildung der Freigaben auf `Challenge` (entkoppelt mit Frist, chipTAN mit
  Text oder Bild), Fehler auf `SyncFailed` (`auth`, `sca_timeout`, `unsupported`, `bank_error`,
  `parse_error`) ohne Geheimnisse und ohne Wiederholung. Zustand aus `deconstruct()` ohne PIN,
  verschlüsselt (Fernet mit `DEPOT_GATEWAY_STATE_KEY` und `key_id`). Produktnummer aus
  `DEPOT_GATEWAY_FINTS_PRODUCT_ID`; ohne sie fehlt `dkb-fints` in `bank.sources`. Logger
  `fints` nie unter WARNING. Getestet gegen python-fints mit nachgebildeter HTTP-Schicht
  (wie `YfData` bei yfinance), ohne Netz.
- **J4125:** fints und cryptography stehen nicht im App-Image, dessen Prüfung deckt das Image von
  depot-gateway dann nicht mehr ab. Das Paket ergänzt `make check-j4125` und die CI um das Image
  von depot-gateway und passt `tests/test_service_images.py` an.
- **Review:** `/code-review high`, `/security-review`.
- **Umgesetzt D9.2 (06.12.2026):** wie geschnitten, keine Migration
  ([Stand D9.2](depot/bankanbindung.md#stand-d92-fints-adapter-ohne-bank)), dazu:
  - Abhängigkeiten von depot-gateway: `fints>=5.0.1,<6`, `cryptography`, `requests` (HTTP mit
    Zeitlimit). import-linter: nur `va_depot_gateway.adapters.fints` importiert `fints`.
  - HKWPD direkt statt `get_holdings`. Dessen Parser verliert den Einstand, und sein Weg über ein
    SEPA-Konto braucht eine BIC, die ein Depot nicht hat. Die Depots kommen aus den Kontodaten
    (UPD), HKSPA ruft der Adapter nicht auf. HKSAL steht in der Erlaubnisliste, bleibt aber
    ungenutzt, bis D9.3 die Kasse entscheidet.
  - Die Erlaubnisliste sitzt in der HTTP-Schicht (`GuardedConnection`): Sie ersetzt das Senden
    von python-fints (Zeitlimit, kein Log der Nachricht), liest die Rückmeldecodes für die
    Fehlerabbildung und prüft auch verschachtelte Segmente.
  - TAN-Medien (HKTAB) bleiben gesperrt, ein Verfahren mit Medium ist `unsupported`.
  - Der Schlüssel des Zustands kommt wie `BANK_RPC_KEY` aus der `.env` (`BANK_STATE_KEY`), nicht
    als Docker-Secret: Compose ohne Swarm kennt Secrets nur als Dateien auf dem Host, und alle
    anderen Geheimnisse stehen schon in der `.env`. Ungültige Werte verhindern den Start
    (Exit 2), leere schalten die Bank ab.
  - `sca_timeout` setzt der `SyncRunner` (D8.1), der Adapter nicht.
  - J4125: eigene Stufe `j4125-check-depot-gateway` mit `docker/j4125-check/check_depot_gateway.py`
    (ohne numpy, CPUID per Maschinencode wie die AVX2-Gegenprobe). Lokal unter QEMU grün, ohne
    Emulation meldet sie AVX.
  - Review: Depots sind Kontoart 30 bis 39 und 60 bis 69 (zuerst irrtümlich 50 bis 59, das sind
    Kreditkarten). „Keine Einträge“ (3010) ist ein leeres Depot statt `parse_error`. Jede neue
    Freigabe hat eine eigene `Challenge.number` (Port), sonst behielte der `SyncRunner` bei der
    zweiten Freigabe in der App die alte Frist. `cancel` lässt einen laufenden Abruf eingetragen,
    bis das zweite `cancel` ihn schließt; ein Abbruch vor dem Start wird gemerkt; Prüfung vor
    jedem Dialog und Depot. Keine Umleitung (PIN im Körper). Im Vorgespräch beenden Ablehnungen
    von Anmeldung oder Signatur den Abruf, auch mit unbekanntem Code (sonst ginge die PIN ein
    zweites Mal hinaus). Andere Fehler duldet es wie python-fints. Optisches chipTAN und
    Verfahren mit TAN-Medium werden nicht gewählt. Warnungen von python-fints bleiben still.
    `_merge` übernimmt den Kurs mit Währung und Datum.

**D9.3 Abruf durch die Dienste** (BANK-04, 06, 07, 08, 14; NUT-08; HIN-D02)
- **Test:** signierte RPCs `bank.sync.start` (mit PIN, nur Core-NATS), `.answer` (TAN),
  `.cancel`, `.status`; `SyncRunner` mit `sync_run` und `sync_event` (Migration, ohne
  Geheimnisse), Zustand nach Erfolg gespeichert, PIN danach verworfen; bei der Freigabe in der
  App fragt depot-gateway im Takt der Bank nach (höchstens 5 Minuten). Fortschritt als
  `live.va.bank.sync.progressed` (flüchtig), das web-api schickt ihn an `user:<id>` (statt eines
  eigenen Topics `bank-sync:<id>`: `user:<id>` hat seinen Besitzer schon), `GET /bank/syncs/{id}`
  als Rückfall. Bestand als `priv.va.bank.holdings.fetched` über `VA_PRIVATE`, ohne Outbox;
  portfolio-Consumer `portfolio-private` mit diesem Filter. `portfolio.depot_link` (Migration im
  Schema `portfolio`), RPC und `PUT /depots/{id}/bank-link`: je Depotkonto ein Depot. Je
  verknüpftem Depot ein Depotstand mit Herkunft `bank` über denselben Abgleich wie D8.4,
  unverknüpfte Konten nur in der Liste der Konten. HIN-D02 gerechnet (Depot mit Verknüpfung,
  letzter Stand von der Bank älter als `d02_bank_days`). web-api: `POST
  /bank/connections/{id}/syncs` (202), höchstens 3 Abrufe je Verbindung und Stunde, ein zweiter
  gleichzeitig 409; eine echte Bank nur über HTTPS. Test-Adapter `fake-bank` (nur mit
  `DEPOT_GATEWAY_FAKE_BANK=true`, das `docker-compose.yml` nie setzt). Rechte in `nats.conf`. Ein
  Test sucht die PIN in Logs, Traces, Streams, Datenbank und Fehlertexten.
- **Review:** `/code-review high`, `/security-review`.
- **Geschnitten am 06.12.2026** in zwei Pakete, wie D7.6: Der Abruf berührt depot-gateway,
  web-api, NATS und portfolio, ein Paket wäre für ein Review zu groß.
  - **D9.3a Abruf in depot-gateway und web-api** (Migration 0042, Schema `bank`): `sync_run`
    und `sync_event`, RPCs `bank.sync.*`, Schritte des `SyncRunner` im Hintergrund, Nachfragen
    beim entkoppelten Verfahren im Takt der Bank, Zustand und Konten nach dem Erfolg
    gespeichert, `live.va.bank.sync.progressed` an `user:<id>`,
    `priv.va.bank.holdings.fetched` in `VA_PRIVATE` (noch ohne Empfänger), Endpunkte unter
    `/bank/`, Rate-Limit, nur HTTPS für eine echte Bank, `fake-bank`, `nats.conf`, Suche nach
    der PIN, Löschkommando und Export mit den Abrufen.
  - **D9.3b Verknüpfung und Depotstand in portfolio** (Migration 0043, Schema `portfolio`):
    `depot_link`, RPC und `PUT /depots/{id}/bank-link`, Consumer `portfolio-private` mit dem
    zweiten Filter, Depotstand mit Herkunft `bank`, HIN-D02. Die Kasse bleibt wie im
    Depotstand. `depot_link` bekommt schon die Spalte `cash_account_id` (leer heißt aus), damit
    D9.3c keine Migration braucht; bis dahin nimmt die API dort nur „aus“ an.
    **Umgesetzt (07.12.2026):**
    - Abweichung: ein eigener Consumer `portfolio-bank` statt eines zweiten Filters an
      `portfolio-private`. `portfolio-private` darf portfolio nur mit genau einem Filter anlegen
      (D7.3, `ConsumerSpec.exact_filter`); ein zweiter Filter hätte das aufgeweicht.
    - `portfolio.depot_link` (Migration 0043): je Änderung eine Zeile, gültig die jüngste je
      Depot, ohne Konto gelöst; CHECK auf beide IDs oder keine und Kasse nur mit Konto. Je
      Depotkonto ein Depot des Nutzers, auch ein archiviertes (`save_bank_link` unter einer
      Transaktionssperre je Nutzer, sonst `AccountLinked`). Eine Beobachtungsliste und ein
      archiviertes Depot lassen sich nicht verknüpfen; dieselbe Verknüpfung noch einmal ändert
      nichts. Jede Änderung mit `portfolio.depot.changed` (`bank_link`).
    - RPC `portfolio.depots.bank_link` (`BankLinkRequestV1`); `DepotV1.bank_link`,
      `DepotExportV1.bank_links` (alle Zeilen) und `HoldingsV1.as_of`, alles additiv.
    - web-api: `PUT /depots/{id}/bank-link` prüft vor dem Verknüpfen bei depot-gateway, dass
      Verbindung und Konto dem Nutzer gehören: fremd oder unbekannt 404, beendet 409, kein
      Depotkonto dieser Verbindung 422, ohne depot-gateway 503. Lösen braucht ihn nicht. Das
      Konto an einem anderen Depot 409, `cash_account_id` bis D9.3c 422.
    - Consumer `portfolio-bank` (`HoldingsFetchedHandler`, `ReliableBus` mit Inbox): je
      Depotkonto, das ein aktives Depot desselben Nutzers verknüpft, ein Depotstand mit Herkunft
      `bank` (`source_ref` der Abruf, `as_of` sein Zeitpunkt, `created_by` leer), abgeglichen wie
      eine Datei (D8.4). Die Kasse bleibt. Ein leeres Depot bei der Bank ist ein leerer
      Depotstand (`statement_lines(allow_empty=True)`). Mit abgelehnten Zeilen kein Depotstand;
      im Log nur IDs und Zahlen. Je Abruf einmal (`has_snapshot`), bei einer gleichzeitigen
      Speicherung noch einmal auf deren Stand (höchstens dreimal). Ein Abruf, der älter ist als
      der jüngste Stand von der Bank, ändert nichts (erneute Zustellung). Notiz und Einstand
      kommen aus dem jüngsten Stand mit Positionen, ein leerer Abruf dazwischen löscht sie nicht.
      Offen für D9.4: Ergibt ein Abruf wegen abgelehnter Zeilen keinen Depotstand, steht das
      heute nur im Log; der Nutzer sieht es erst an HIN-D02.
    - HIN-D02: Tage seit dem jüngsten Stand von der Bank, ohne einen seit dem Verknüpfen seit
      dem Verknüpfen; über `d02_bank_days` ein Hinweis (Info, Gegenstand `depot`), Spanne der
      Kenntnisnahme 7 Tage, Tage in UTC. Damit rechnet der Katalog alle Regeln; die Schwelle
      steht im Dialog „Schwellen“ (`THRESHOLDS`).
    - Löschkommando und Export mit `depot_link`. Auf der NAS: Migration 0043 und
      `docker compose restart nats` (neue Rechte für `portfolio-bank`).
  - **D9.3c Kasse vom Verrechnungskonto** (ohne Migration, nach D9.3b): Der Schalter je
    Verknüpfung ist das Verrechnungskonto (`cash_account_id`, ein Konto der Art `cash`
    derselben Verbindung), standardmäßig aus.
    - depot-gateway: Konten der Kontoart 1 bis 9 aus den Kontodaten (UPD) kommen maskiert als
      Konten der Art `cash` nach `bank.account` (die Art gibt es seit D9.1), ohne Saldo. Den
      Saldo (HKSAL) fragt es im selben Dialog nach der Freigabe, nur für die Konten, die
      `bank.sync.start` nennt. Ein fremdes Konto oder eines anderer Art ist `invalid`.
    - web-api: Vor dem Start fragt es portfolio nach den eingeschalteten Verrechnungskonten der
      Verbindung (RPC) und gibt sie mit. Ohne portfolio startet der Abruf ohne Kasse. So holt
      niemand einen Saldo, den keine Verknüpfung will. Beim ersten Abruf kennt die Verbindung
      noch keine Konten; der Saldo kommt dann mit dem nächsten.
    - Event: `HoldingsFetchedV1` additiv um die Salden (`account_id`, Währung, Betrag).
    - portfolio: Mit Schalter ersetzt der Saldo die Kasse des Depotstands. Ein Minus, eine
      fremde Währung oder ein fehlender Saldo ergibt eine Warnung, die Kasse bleibt dann. Ohne
      Schalter bleibt sie immer.
    - Den Schalter im UI zeigt D9.4.
  - **Schlüssel der Konten:** `account_key` ist ein HMAC der Depotnummer mit einem aus
    `DEPOT_GATEWAY_STATE_KEY` abgeleiteten Schlüssel. Ohne diesen Schlüssel bietet depot-gateway
    keine Bank an. Ein neuer Schlüssel ergibt neue Konten, die Depots werden neu verknüpft.
  - **Kasse:** entschieden am 07.12.2026 (Frage 2): Schalter je Verknüpfung, standardmäßig
    aus (D9.3c). Bis dahin liefert der Abruf keine Kasse, sie bleibt im Depotstand wie beim
    Datei-Import.
- **Umgesetzt D9.3a (06.12.2026):** wie geschnitten, Migration 0042
  ([Stand](depot/bankanbindung.md#stand-d93a-abruf-in-depot-gateway-und-web-api)), dazu:
  - Contracts: `BankSyncV1`, `BankChallengeV1`, `BankSyncLogV1`/`BankSyncEventV1` im Export,
    Events `BankSyncProgressedV1` (flüchtig) und `HoldingsFetchedV1` (privat, 24 h), RPCs
    `bank.sync.*` mit PIN und TAN als `SecretStr` (nur das JSON für NATS trägt sie), Fehlercode
    `rate_limited`. `NatsBus` antwortet auf eine unlesbare Anfrage ohne ihren Inhalt.
  - depot-gateway: `BankSyncs`, der `SyncRunner` mit Ausführer (Schritte im Pool, ein Fehler
    beim Einreihen beendet den Abruf) und `sync_id` von außen, `Challenge.poll`,
    `HoldingsResult.account_numbers`, `AccountKeys`, `MemoryConnectionStore` und
    `PostgresConnectionStore` mit Abrufen, Takt `run_ticks`, `rpc_main(..., streams=)`.
  - web-api: Endpunkte, `RemoteBank`, `events.sync_progress`, Export mit `syncs`; OpenAPI und
    TS-Client nur ergänzt.
  - Prüfung über HTTPS mit `WEB_API_COOKIE_SECURE` statt des Schemas der Anfrage (nginx hinter
    DSM meldet `http`).
  - Review in den Tests: Ein CHECK mit NULL gilt als erfüllt, `failed` ohne `reason` ging durch
    (jetzt `reason IS NOT NULL`). `cancel` hielt die Sperre beim Lesen des Stands (Verklemmung).
  - Code-Review: Der Takt räumte `_meta` eines Abrufs auf, den ein Start gerade anlegte (jetzt
    unter der Sperre der Starts). `expire` konnte einen Abruf während der Übergabe nach
    `CALL_TIMEOUT` beenden, obwohl der Bestand schon gesendet war (`expire(spare=...)`). Der
    FinTS-Adapter übersah `wait_before_first_poll` und `decoupled_max_poll_number` (jetzt
    `Pace`; dieselbe Freigabe behält im `SyncRunner` ihre Frist, auch wenn sich ihr Takt
    ändert). Dazu: Ein Start, der vor dem Anlegen scheitert, zählt nicht gegen das Limit; der
    Abbruch während der Übergabe antwortet mit `done`; eine Sperre je Abruf statt einer für alle.
- **Umgesetzt D9.3c (08.12.2026):** wie geschnitten, ohne Migration
  ([Stand](depot/bankanbindung.md#datenmodell-schema-bank)), dazu:
  - Contracts (additiv): `FetchedBalanceV1` und `HoldingsFetchedV1.balances`,
    `BankSyncStartRequestV1.cash_account_ids` (höchstens 20), RPC
    `portfolio.depots.cash_accounts` (`CashAccountsRequestV1`/`CashAccountsReplyV1`). Die Konten
    in `BankSyncV1.accounts` nennen jetzt auch die Verrechnungskonten.
  - depot-gateway: `SyncRequest.balance_for`, `CashBalance`, `HoldingsResult.cash_numbers` und
    `.balances`; `save_result` mit der Art des Kontos, `cash_keys`. Die Testbank hat ein
    Girokonto (`GIRO`, Saldo `BALANCE`).
  - Zusätzlich zum Schnitt: je Verrechnungskonto höchstens ein Depot des Nutzers als Kasse
    (409), sonst zählte sein Saldo in zwei Depots.
  - HKSAL 7 nennt das Konto mit IBAN und Kontonummer ohne BIC (die Kontodaten haben keine BIC).
    Geprüft nur gegen die nachgebildete Bank; die DKB zeigt es in D9.5.
  - Review: Eine eigene Freigabe für den Saldo scheiterte an python-fints (`send_tan` setzt über
    den Namen einer Methode des Clients fort, eine Funktion ging verloren); Ausnahmen von
    python-fints beim Saldo kosten nur ihn (außer Anmeldung, Sperre, Verbindung, verbotenes
    Segment); 3938 beim Saldo beendet den Abruf; `CashAccountsReplyV1.account_ids` höchstens 20
    wie der Start (sonst 500 beim Start), portfolio nennt die kleinsten IDs.

**D9.4 Oberfläche und E2E** (BANK-06, 07, 08)
- **Test:** Seite „Bankverbindungen“ (anlegen mit Depotquelle, Anmeldename und Name,
  umbenennen, beenden, Konten maskiert, Depotkonto mit Depot verknüpfen) und im Depot „Bestand
  von der Bank abrufen“ (nur verknüpft): PIN-Feld (`autocomplete="off"`, nur in einem sicheren
  Kontext), Live-Status „Bitte in der DKB-App freigeben“ mit Frist, bei chipTAN Text oder Bild
  und TAN-Feld, Abbrechen, am Ende der Abgleich zum vorherigen Depotstand. Überall der Satz „Nur
  lesender Zugriff. Dieses System kann keine Aufträge erteilen.“ Texte in `controls.ts`, Begriffe
  im Glossar. E2E im Wegwerf-Stack mit `fake-bank`: Verbindung anlegen, verknüpfen, abrufen,
  Freigabe abwarten, Depotstand mit Herkunft `bank`; axe hell und dunkel; die PIN steht in keiner
  Antwort und keiner Konsole.
- **Review:** `/code-review high`, `/security-review`.
- **Geschnitten am 09.12.2026** in zwei Pakete, je mit eigenem Merge. Ein Depotkonto gibt es erst
  nach dem ersten Abruf (die Konten kommen aus ihm), deshalb kommt der Abruf je Verbindung vor
  dem Verknüpfen.
  - **D9.4a Bankverbindungen und Abruf** (ohne Migration, ohne Änderung an der API):
    - Seite „Bankverbindungen“ (`/bank`, `ownerGuard`, in der Leiste nach „Berichte“): je
      Verbindung eine Karte mit Name, Bank, Anmeldename, Status und den Konten (maskiert, Art,
      gesehen seit). Anlegen im Dialog (Bank aus `GET /bank/sources`, nur `kind` `bank`,
      Anmeldename, Name), Umbenennen, Beenden mit Rückfrage. Ohne angebotene Bank ein Satz statt
      „Neue Verbindung“.
    - Dialog „Bestand abrufen“ je Verbindung (`SyncDialog`, BANK-06, BANK-07): PIN-Feld
      (`type="password"`, `autocomplete="off"`, nur in einem sicheren Kontext, nach dem Senden
      geleert), dann der Stand: verbinden, Freigabe in der App mit Frist und Countdown (mit
      Nachfragen wartet der Dialog, sonst „Freigegeben“), bei chipTAN Text, Bild und TAN-Feld,
      Abbrechen, am Ende die Konten des Abrufs oder der Grund. Den Stand holt `GET
      /bank/syncs/{id}` im Takt; ein Event `bank.sync.progressed` an `user:<id>` holt ihn sofort.
      403, 409, 422, 429, 502 und 503 mit Text.
    - Der `RealtimeService` abonniert mit Sitzung auch `user:<id>` (`AuthStore`), der
      `LiveStore` merkt sich je Abruf den letzten Zustand.
    - Überall der Satz „Nur lesender Zugriff. Dieses System kann keine Aufträge erteilen.“
      Texte in `bank/controls.ts`, Begriffe in der Glossar-Gruppe „Bank“.
    - E2E: Der Wegwerf-Stack bietet `fake-bank` an (Schalter und Wegwerf-Schlüssel nur in
      `docker-compose.e2e.yml`). Playwright legt eine Verbindung an, ruft ab, wartet die
      Freigabe ab und sieht die Konten; axe hell und dunkel; die PIN steht in keiner Antwort
      und keiner Konsole.
  - **D9.4b Verknüpfen und Abgleich:**
    - Je Depotkonto „Mit Depot verknüpfen“ (Dialog: Depot, Kasse vom Verrechnungskonto als
      Schalter, standardmäßig aus) und „Lösen“; das verknüpfte Depot steht am Konto.
    - Im Depot (nur verknüpft) der Bereich „Bank“ mit Verbindung, Konto und Kasse und „Bestand
      von der Bank abrufen“ (derselbe Dialog); am Ende der Abgleich zum vorherigen Depotstand
      (neu, geändert, entfallen). Kommt kein neuer Depotstand (abgelehnte Zeilen, offen aus
      D9.3b), sagt der Dialog das.
    - E2E: verknüpfen, abrufen, Depotstand mit Herkunft `bank`, Kasse vom Verrechnungskonto.
- **Umgesetzt D9.4b (09.12.2026):** wie geschnitten, ohne Migration und ohne Änderung an der API
  ([Stand](depot/bankanbindung.md#stand-d94b-verknüpfen-und-abruf-im-depot)), dazu:
  - Eine bestehende Verknüpfung ändert der Dialog nur in der Kasse; ein anderes Depot erst nach
    dem Lösen (kein Lösen und Verknüpfen in einem Schritt, das bei einem Fehler eine Lücke ließe).
  - Den neuen Depotstand findet der Dialog im Verlauf (`GET /depots/{id}/history`, Herkunft
    `bank`, Nummer über der höchsten im Verlauf vor dem Abruf), höchstens 20 Sekunden lang; ein
    Ereignis dafür gibt es nicht. So lange schließt er nicht, sonst lüde die Seite zu früh neu.
    „Gleich“ ist die Zahl der Positionen ohne neue und geänderte.
  - Ein archiviertes Depot hält sein Konto (portfolio lehnt ein zweites ab); die Seite zeigt es
    an und bietet erst nach dem Wiederherstellen das Lösen an.

**D9.5 Spike und Abnahme an der DKB** (BANK-10; braucht Produktnummer und den User am Gerät)
- **Test:** Werkzeug `python -m va_depot_gateway.spike` (PIN per `getpass`, nichts gespeichert):
  Bankparameter (HIWPDS, HIWDUS, HISALS, TAN-Verfahren), Konten (HKSPA), Bestand als rohes MT535.
  Eine Anonymisierung (Depotnummer, Namen, Mengen und Beträge) macht daraus Proben für den Parser
  aus D9.2, Bericht unter `docs/research/`. Danach die Abnahme: Ein Abruf mit Freigabe in der
  DKB-App erzeugt einen Depotstand mit Herkunft `bank`, auf der NAS oder lokal.
- **Review:** `/code-review high`, `/security-review`.
- **Schnitt (09.12.2026):** Die Produktnummer ist noch nicht da. Deshalb zuerst das Werkzeug
  ohne Bank, der Lauf an der DKB und die Abnahme danach.
  - **D9.5a Spike-Werkzeug mit Anonymisierung** (ohne Bank, ohne Migration): Werkzeug,
    Anonymisierung und Bericht, getestet gegen die nachgebildete Bank aus D9.2.
  - **D9.5b Spike und Abnahme an der DKB** (Produktnummer, User am Gerät): Der User startet das
    Werkzeug in seinem Terminal und liest die Ausgabe, bevor er sie weitergibt. Der Bericht kommt
    nach `docs/research/`, die Depotaufstellungen als Proben zu den Tests des Parsers; was der
    Spike über Verfahren, Kontoarten oder Felder zeigt, ändert den Adapter. Danach die Abnahme
    wie oben.
- **Umgesetzt D9.5a (09.12.2026):** ohne Migration und ohne Änderung an API, Events oder
  `nats.conf` ([Stand](depot/bankanbindung.md#stand-d95a-spike-werkzeug)):
  - `adapters.fints.probe`: derselbe Dialog wie der Abruf über dieselbe `GuardedConnection` und
    Erlaubnisliste, synchron im Terminal, ohne Zustand. Er sammelt Freigabeverfahren mit Takt
    (HITANS), TAN je Geschäftsvorfall (HIPINS), Bankparameter, Kontodaten (UPD), Konten laut
    HKSPA, die rohe Depotaufstellung je Depot, mit `--saldo` ob der Saldo kommt (nie der Betrag)
    und die Rückmeldungen der Bank mit Text (`GuardedConnection(keep_texts=True)`, nur hier).
    Anmeldung oder Freigabe abgelehnt beendet ihn, ein Fehler bei Konten, Depot oder Saldo kostet
    nur den Schritt (kein Retry), Strg+C beendet den Dialog mit HKEND.
  - `domain.anonymize`: Platzhalter je Original (Konto mit gleicher Länge, IBAN mit gültiger
    Prüfsumme und BLZ, ISIN mit Ländercode und gültiger Prüfziffer, WKN, Namen, Kunden-ID),
    Mengen und Beträge als Zufallszahlen mit gleicher Zahl an Nachkommastellen, Freitext maskiert.
    In der Depotaufstellung bleiben nur bekannte Felder (Daten, Codes, Währungen), unbekannte
    werden maskiert und im Bericht gezählt; Zeilen und Zeilenenden bleiben, der Parser liest die
    Probe wie das Original.
  - `entrypoints.spike` (`python -m va_depot_gateway.spike`): Produktnummer aus
    `DEPOT_GATEWAY_FINTS_PRODUCT_ID` oder verdeckt gefragt, PIN und TAN nur über `getpass`, das Bild
    einer chipTAN-Freigabe als Datei, die nach der Antwort weg ist. Ausgabe nur in ein neues
    Verzeichnis: `bericht.md`, `bankparameter.txt`, `depot-<n>.mt535`. Vor dem Schreiben sucht es
    jedes Original, die PIN und die Produktnummer in der Ausgabe und schreibt bei einem Fund
    nichts (Exit 3). Der Parser aus D9.2 läuft auf der echten Aufstellung, in den Bericht kommen
    nur Anzahlen.
  - Review: Leerzeichen am Rand wie im Parser, Beträge, gruppierte Zahlen, Namensteile, ISIN,
    WKN und Wertpapiere auch in Texten der Bank, HKEND auch nach Strg+C während der Eröffnung,
    erst die Eröffnung prüfen, dann freigeben, die letzte erlaubte Nachfrage beim User, das
    Verzeichnis vor dem Dialog anlegen, eine leere Produktnummer in der Umgebung gilt als nicht
    gesetzt. `/security-review` ohne Befund.

**D9.6 Grund bei abgelehnten Zeilen eines Bankabrufs** (vermerkt am 09.12.2026, geschnitten am
17.12.2026, Auftrag des Users über die Track-F-Session; ein Branch, zwei Teile, gemergt erst nach
Abnahme durch den User)
- **Ausgangslage:** portfolio übernimmt einen Bestand aus dem Abruf nur, wenn es jede Zeile
  erkennt (D9.3b), und schreibt den Grund nur ins Log. Der `SyncDialog` sagt dann nur, dass kein
  neuer Depotstand kam (D9.4b); der Nutzer erfährt nicht, welche Zeile warum fehlt.
- **Ziel:** Je Abruf sieht der Nutzer, welche Zeilen warum nicht übernommen wurden, im Dialog und
  im Bereich „Bank“ des Depots; im Log weiter nur IDs und Zahlen. Hilft bei der Abnahme an der
  DKB (D9.5b), wenn die echte Aufstellung Zeilen enthält, die portfolio nicht erkennt.
- **Entscheidungen:**
  - Das Ergebnis entsteht in portfolio (`DepotService.bank_fetched`) und wird dort gespeichert,
    je Depot und Abruf eine Zeile in `portfolio.bank_import` (Migration 0044, mit Track F
    abgestimmt): Abruf, Zeitpunkt des Abrufs und der Übernahme, Ergebnis `saved` (mit Version
    des Depotstands), `rejected` (die abgelehnten Zeilen mit Nummer und Grund), `failed` (die
    Meldung von portfolio, etwa ein Fehler im Bestand oder zu viele gleichzeitige Änderungen) oder
    `outdated` (ein neuerer Abruf war schon übernommen), dazu die Anmerkungen des Abgleichs. Nur
    anfügen wie alles in portfolio; `saved` in derselben Transaktion wie der Depotstand.
  - Kein neues Event: Der Dialog fragt im selben Takt wie bisher, die Live-Aktualisierung der
    Depot-Seiten ist ein eigener offener Punkt.
  - Es gilt bis zum nächsten Abruf: Der Bereich „Bank“ zeigt das jüngste Ergebnis. Gründe und
    Anmerkungen können Text der Bank zitieren; sie gehen nur an den Besitzer, nie ins Log.
- **D9.6a Speichern und abfragen** (portfolio, web-api, Testbank):
  - Tests: je Ergebnis eine Zeile (abgelehnt mit allen Gründen nach Zeile, gespeichert mit
    Version und Anmerkungen, Fehler, älterer Abruf), dieselbe Zustellung zweimal ergibt eine
    Zeile, nicht verknüpfte Konten keine; im Log weder Gründe noch Anmerkungen.
  - RPC `portfolio.depots.bank_imports` (Nutzer, Depot, optional Abruf, höchstens 10, das jüngste
    zuerst), `GET /depots/{id}/bank-imports` (`sync_id`, `limit`), echte Sitzung, fremd 404, ohne
    portfolio 503; `test_authz.py`, OpenAPI-Snapshot und TS-Client.
  - `/me/export` (`bank_imports` je Depot) und das Löschkommando (`erase_user` von portfolio).
  - Testbank: Enthält der Anmeldename `-rejected`, enthält der erste Bestand eine Zeile, die
    der Adapter ablehnt (nur im Wegwerf-Stack).
  - **Umgesetzt D9.6a:** `portfolio.bank_import` (Migration 0044 auf 0037; eindeutig je Depot,
    Abruf und Ergebnis, `ON CONFLICT DO NOTHING`), `BankImport` und `bank_import()` in
    `va_portfolio.domain.depots` (kürzt auf 50 Zeilen, 20 Anmerkungen, 500 Zeichen),
    `DepotService.bank_imports` und `_record` (scheitert das Speichern, nur der Typ ins Log),
    `save_snapshot(..., bank_import=)`; Contracts `BankImportV1`, `BankImportsRequestV1`/
    `ReplyV1`, `DepotExportV1.bank_imports` (additiv), `SYNC_ID_PATTERN` jetzt in
    `va_contracts.portfolio` (bank importiert es von dort). Höchstens 10 je Antwort statt 20:
    Ein Ergebnis kann rund 35 kB haben, die Antwort bleibt so unter 1 MB (NATS). Testbank
    `REJECTED` (Zeile 3, „Position ohne ISIN“).
- **D9.6b Oberfläche:**
  - `SyncDialog` mit Depot: fragt nach dem Abruf das Ergebnis dieses Abrufs statt nur den
    Verlauf. `saved` zeigt den Abgleich wie bisher, `rejected` die Zeilen mit Grund und dass
    nichts übernommen wurde, `failed` die Meldung, `outdated` den Hinweis auf den neueren Abruf.
    Kein Ergebnis in der Frist: wie bisher „kein neuer Stand“ oder „nicht erreichbar“.
  - Bereich „Bank“ im Depot: ist das jüngste Ergebnis nicht `saved`, ein Hinweis mit Datum und
    den Gründen (eingeklappt ab drei Zeilen). Texte in `depots/controls.ts` und
    `bank/controls.ts`, Begriff im Glossar.
  - E2E (`frontend/e2e/bank.spec.ts`): Abruf mit `-rejected` im Depot, der Dialog und der Bereich
    „Bank“ nennen Zeile und Grund, der Depotstand bleibt; axe hell und dunkel.
  - **Umgesetzt D9.6b:** Baustein `BankImportResult` (`bank/bank-import.ts`) im Dialog und im
    Bereich „Bank“. Der Dialog liest vor dem Abruf nichts mehr (der Baseline-Verlauf entfällt),
    `saved` holt den Abgleich aus dem Verlauf. Im Dialog alle Zeilen der Antwort, im Depot ab
    `REJECTED_FOLD` (3) eingeklappt; dort auch „Letzter Abruf“ mit Ergebnis und Datum für jedes
    Ergebnis. Ohne Ergebnis in der Frist „Noch kein Ergebnis“ statt „Kein neuer Depotstand“.
  - **Review D9.6:** Eine zweite Zustellung desselben Abrufs, die nach einem Versionskonflikt
    wiederholt, prüft vorher, ob der Abruf schon gespeichert ist (sonst zwei Depotstände aus
    einem Abruf). Die Abfrage ordnet nach dem Zeitpunkt des Abrufs. Der Bereich „Bank“ zeigt nur
    Abrufe seit der jetzigen Verknüpfung, einen übernommenen ohne Anmerkungen ohne leeren Block,
    und klappt ein neues Ergebnis wieder ein. Offen gelassen: Dieselbe Zustellung mit anderem
    Detail ändert die gespeicherte Zeile nicht (je Depot, Abruf und Ergebnis einmal); Fehler der
    Datenbank nennen ihre Parameter im Log (wie schon bei den Zeilen der Depotstände, Härtung);
    der Export trägt alle Ergebnisse ohne Teilung (gelöst mit D10.3).
- **Review:** `/code-review high`, `/security-review`.
- **NAS:** nichts Neues (Migration 0044 läuft mit `make up`).

**Fertig, wenn:** ein Abruf mit Freigabe in der DKB-App einen Depotstand erzeugt (D9.5).

**D10 Härtung** (geschnitten am 17.12.2026; offen aus D1.5, D3.2 und D7.6)

**D10.1 Signaturen für alle RPCs 🔒** (Regel 11, offen aus D1.5)
- **Ausgangslage:** Seit D8.3 beantwortet depot-gateway nur signierte Anfragen. portfolio,
  scoring, notification und market-data beantworten jede Anfrage auf ihren Subjects. NATS prüft
  die Antwortadresse nicht: Ein kompromittierter Dienst (etwa market-data, der als einziger viele
  fremde Quellen abruft) kann JetStream eine Nachricht aus seinem eigenen Stream an
  `rpc.va.portfolio.holdings.save` zustellen lassen. Die Antwort geht an die Bestätigungsadresse
  von JetStream, die Wirkung bleibt: Depotstände, Verknüpfungen und Profile ändern, für jeden
  Nutzer.
- **Test:**
  - Je Dienst ein eigener Schlüssel (`MARKET_DATA_RPC_KEY`, `SCORING_RPC_KEY`,
    `NOTIFICATION_RPC_KEY`, `PORTFOLIO_RPC_KEY`, mindestens 32 Zeichen). Ihn haben nur der Dienst
    (`RPC_KEY`) und das web-api (`WEB_API_<DIENST>_RPC_KEY`). Ein Dienst ohne oder mit zu kurzem
    Schlüssel startet nicht (Exit 2).
  - Unsigniert, falsch signiert oder mit dem Schlüssel eines anderen Dienstes: keine Antwort, keine
    Wirkung, auch nicht über JetStream zugestellt (NATS-Integrationstest).
  - Das web-api signiert jede Anfrage mit dem Schlüssel des Besitzers (aus dem Namen der RPC).
    Fehlt er, antworten dessen Endpunkte sofort mit 503, ohne Anfrage.
  - Der Worker (`src.worker`) beantwortet scoring und notification mit deren Schlüsseln;
    `make api` ohne NATS (`LocalCaller`) bleibt ohne Schlüssel.
  - Compose verlangt die Schlüssel wie `BANK_RPC_KEY` (`tests/test_compose.py`), dazu
    `docker/e2e.env`, `.env.example` (Platzhalter zu kurz) und das Runbook („Die `.env` auf einen
    Blick“).
- **Review:** `/code-review high`, `/security-review`.
- **NAS:** vier Schlüssel in die `.env` (Erstinstallation).
- **Umgesetzt D10.1 (17.12.2026):** wie geschnitten, dazu:
  - `ServiceSettings.rpc_key` (`RPC_KEY`) und `va_platform.service.rpc_key`; `service_main`
    prüft ihn vor dem Start (`_main(..., check=)`), die Meldung nennt die Variable, nie den Wert.
    Jeder Dienst hat eine Funktion `serve(..., key=)` für alle seine RPCs (portfolio neu), `setup`
    holt den Schlüssel als Erstes.
  - Im web-api `KeyedCaller` vor allen Remote-Ports außer `RemoteBank`; `owner_of` liest den
    Dienst aus dem Namen der RPC (`OWNERS`), `rpc_keys` baut die Schlüssel aus
    `WEB_API_<DIENST>_RPC_KEY` und warnt bei fehlenden oder zu kurzen.
  - Die Settings des Batches (`src.config.Settings`) bekommen `scoring_rpc_key` und
    `notification_rpc_key` für den Worker; der Batch im Prozess braucht keinen.
  - Tests: `tests/test_rpc_signing.py` (jede RPC hat genau einen Besitzer, jeder Dienst bedient
    alle seine mit seinem Schlüssel), `services/web-api/tests/test_rpc_keys.py`, Start ohne
    Schlüssel (`test_service.py`, `test_worker.py`), Compose. Die Tests mit Datenbank und NATS
    laufen mit Schlüsseln aus `tests/rpc_keys.py`; `test_portfolio_nats.py` prüft, dass eine
    unsignierte Anfrage keine Antwort und keine Wirkung hat, `test_scoring_api.py`, dass ohne
    Schlüssel keine Anfrage rausgeht. `tests/test_nats_permissions.py` (`TestSignedRpc`) lässt
    market-data über JetStream an `rpc.va.portfolio.depots.list` zustellen: ohne Signatur, mit
    seinem eigenen Schlüssel und mit einer schon benutzten Signatur, kein Aufruf.
  - Review: Gleiche Schlüssel (auch `BANK_RPC_KEY`) meldet das web-api beim Start als Warnung
    mit den Namen der Variablen. Offen, nicht Teil von D10: Antworten sind nicht signiert. Ein
    kompromittierter Dienst könnte über JetStream eine gefälschte Antwort an eine vorhergesagte
    Antwortadresse des web-api zustellen lassen (die Adresse kennt er nur bis auf einen
    Zufallsteil); abhelfen würde eine Signatur der Antwort, gebunden an die Nonce der Anfrage.

**D10.2 Streams mit fremden Subjects 🔒** (offen aus D1.5)
- **Ausgangslage:** Ein Dienst darf seinen Stream anlegen, aber nicht umstellen (D1.5). Findet
  er beim Start einen Stream mit anderen Subjects, anderer Aufbewahrung oder Deduplizierung,
  meldet er das und läuft weiter. Legt ein kompromittierter Dienst nach einem Neustart von NATS
  `VA_PRIVATE` (nur im Speicher) zuerst an, mit `priv.va.>` und dazu `rpc.va.>` oder `_INBOX.>`,
  speichert der Stream Anfragen und Antworten mit persönlichen Daten, auch die PIN eines Abrufs.
  Für `VA_EVENTS` gälte dasselbe, dort auf der Platte.
- **Test:**
  - Ein Stream mit einem Subject, das nicht unter den vorgegebenen liegt (`va.>` bzw.
    `priv.va.>`), ist `StreamTampered`, auch wenn der Dienst ihn nicht umstellen darf.
  - Ebenso `VA_PRIVATE` mit längerer oder unbegrenzter Aufbewahrung als 24 h.
  - Engere Subjects und andere Werte von `VA_EVENTS` bleiben eine Abweichung mit Warnung, wie
    bisher; `make nats-provision` gleicht an.
  - Unit-Tests mit einem nachgebildeten `JetStreamManager`, Integrationstest gegen NATS.
- **Review:** `/code-review high`, `/security-review`.
- **Umgesetzt:** `_ensure_stream` in `va_platform.nats` prüft nach `republish`, `subject_transform`,
  `mirror`, `sources` und `storage` jedes Subject gegen die vorgegebene Wurzel (`_within`: die Teile
  vor `>` wörtlich am Anfang, danach mindestens einer; `*.va.>`, `priv.*.>`, `>` und `va` sind
  fremd) und die Aufbewahrung gegen `MAX_RETENTION` (nur `VA_PRIVATE`, 0 heißt unbegrenzt). Auch
  für `batch`: Umstellen ließe Gespeichertes im Stream. Die Meldung nennt die Felder, nicht die
  Subjects. Tests: `packages/va-platform/tests/test_nats_streams.py` (nachgebildeter
  `JetStreamManager`) und `test_nats_provision.py` gegen NATS. Keine Migration, keine neue
  Variable; auf der NAS ändert sich nichts, solange niemand die Streams angefasst hat.
- **Review D10.2:**
  - Beide Reviews: Die Prüfung lief nur beim Start. Nach `docker compose restart nats` (Schritt im
    Runbook) fehlte `VA_PRIVATE`, die Dienste verbanden sich neu, prüften nichts und legten ihn
    nicht wieder an; wer zuerst kam, bestimmte den Aufbau, und die privaten Events standen still.
    Jetzt prüft `NatsBus` nach jedem Wiederverbinden (`reconnected_cb`) und legt Streams und
    Consumer an (auch die erst beim Abonnieren angelegten); bis dahin sendet er nichts
    (`_sendable`, statt in den Puffer von nats-py zu schreiben, der vor jeder Prüfung gesendet
    wird). Weicht ein Stream ab: `on_refused`, die Dienste enden mit `StreamTampered`
    (`service._raise_refused`), Docker startet sie neu; das web-api antwortet 503 und prüft alle
    `RECHECK_SECONDS` neu. Tests mit einem TCP-Proxy vor NATS (`nats_proxy`), der die Verbindung
    trennt wie ein Neustart. Geprüft: Ein Neustart von NATS 2.15 behält `VA_EVENTS` und verliert
    `VA_PRIVATE`.
  - Security-Review: Der RPC-Bus des web-api prüfte nur `VA_EVENTS`, sendet aber PIN und TAN;
    jetzt auch `VA_PRIVATE`.
  - Code-Review: `retention` (`interest`, `workqueue`) und `no_ack` verwürfen Events still, beide
    jetzt `StreamTampered`; `MAX_RETENTION` in `__all__`; die Abhilfe `make nats-provision` ging
    auf der NAS nicht (NATS nur im Docker-Netz), jetzt ein Abschnitt im Runbook
    ([Stream weicht ab](betrieb-synology.md#stream-weicht-ab)).
  - Offen: Der Consumer `notification-private` nimmt noch jeden Filter an (wie vor D7.3 bei
    portfolio); PIN und TAN sind signiert, nicht verschlüsselt. Beides für ein späteres Paket.
  - Bleibt: Eine Anfrage, die nats-py beim Abbruch der Verbindung schon im Puffer hatte, geht
    nach dem Wiederverbinden vor der Prüfung hinaus.

**D10.3 Export seitenweise** (offen aus D3.2 und D7.6; am 19.12.2026 neu geschnitten, vorher
„Große Antworten in Teilen“)
- **Ausgangslage:** NATS nimmt je Nachricht höchstens `max_payload` (1 MiB). Eine größere Antwort
  ersetzt der Bus seit D8.3 durch `internal` („Antwort zu groß“). Betroffen ist `/me/export`:
  Jede Änderung und jeder Abruf bei der Bank legt einen Depotstand an, und weil nie etwas
  gelöscht wird, wächst die Antwort ohne Grenze. Die Antwort von depot-gateway
  (`bank.connections.export`) wächst mit jedem Abruf ebenso.
- **Entscheidung (19.12.2026):** Der Export kommt in Seiten über die vorhandenen RPCs. Der erste
  Entwurf teilte Antworten im Bus (bis 16 MiB, Header `Va-Part`). Verworfen: Jede feste Grenze
  verschiebt das Problem nur, er bräuchte `allow_responses` mit `max` je Dienst in `nats.conf`,
  und der ganze Export läge je einmal im Speicher von portfolio und web-api. Bus, `nats.conf`
  und `max_payload` bleiben, wie sie sind.
- **Nicht betroffen:** die Vorschau eines Berichts (höchstens 92 Tage, `MAX_DIGEST_BYTES`) und ein
  einzelnes Depot (höchstens 1000 Positionen). Beide wachsen nicht mit der Zeit und behalten die
  Grenze mit der Meldung „Antwort zu groß“. Ein einzelner Depotstand geht im Export nie auf zwei
  Seiten; damit er immer passt, begrenzt portfolio seine Notizen (siehe „Umgesetzt“).
- **Test:**
  - Contracts additiv: `paged` und `after` in den Anfragen, `next` in den Antworten
    (`va_contracts.export.ExportCursorV1`: Depot bzw. Verbindung, Liste, Zahl der schon
    geschickten Zeilen). Ohne `paged` wie bisher alles in einer Antwort: Ein web-api, das `next`
    nicht kennt, bekommt nie still die erste Seite als ganzen Export.
  - `va_platform.paging`: `walk` geht in fester Reihenfolge über Depots und Listen und liest
    häppchenweise, `fill_page` füllt eine Seite bis `MAX_PAGE_BYTES` (900 000 Bytes JSON),
    mindestens eine Zeile. Alle Seiten zusammen sind der ganze Export, jede Zeile genau einmal.
  - portfolio und depot-gateway: jede Liste in Seiten (Speicher im Test und Postgres gleich),
    nur eigene Depots und Verbindungen, auch mit einem fremden `after`.
  - web-api: `/me/export` schickt die Antwort gestückelt, gleiche Felder wie bisher. Die erste
    Seite beider Dienste holt es vor dem Antworten: Ist einer weg, bleibt es bei 503 bzw. 502.
    Fällt er mittendrin aus, bricht die Verbindung ab, die Datei endet nicht als gültiges JSON,
    und das UI meldet „Der Export ist gescheitert“. Im Log nur der Typ der Ausnahme.
  - Integrationstest: ein Export über 1 MiB über NATS mit Datenbank.
- **Review:** `/code-review high`, `/security-review`.
- **Umgesetzt (19.12.2026):** wie im Entwurf, ohne Migration, OpenAPI-Snapshot und TS-Client
  unverändert. Dazu:
  - **Listen:** `EXPORT_SECTIONS` in portfolio und depot-gateway nennt die Reihenfolge, ein Test
    vergleicht sie mit den Feldern des Contracts. Die Speicher lesen je Liste über `export_rows`
    (statt `settings_history` bzw. `histories`), je 500 Zeilen, Depotstände je 25.
  - **Blättern über Zähler:** Das geht, weil Zeilen nur dazukommen und ihre Reihenfolge feststeht
    (Versionen eindeutig, Verknüpfungen und Bankdaten unter einer Sperre).
  - **Abbruch:** An einem echten uvicorn geprüft: Der Client bekommt einen Verbindungsfehler, im
    Log steht auch im Traceback nur der Typ der Ausnahme.
  - **Review (`/code-review high`, `/security-review`):** Das Sicherheitsreview fand nichts.
    Behoben: Ein Depotstand mit 1000 Positionen und vollen Notizen mit Umlauten ließ sich
    importieren (die Datei ist cp1252), war als JSON aber größer als 1 MiB und hätte jeden
    weiteren Export gesprengt; jetzt haben die Notizen eines Depotstands zusammen höchstens
    640 KiB (`MAX_NOTES_BYTES`, sonst 422). Im Export stehen die Ergebnisse der Abrufe in der
    Reihenfolge des Speicherns, nicht mehr nach dem Zeitpunkt des Abrufs: Sonst verschöbe ein
    verspätet zugestellter Abruf die Seiten. Tests ergänzt: Reihenfolge der Antwortmodelle,
    mehrere Abrufe in Seiten auf Postgres. Offen gelassen: Kenntnisnahmen und Lesemarken haben
    keine Sperre; speichert derselbe Nutzer zwei davon genau beim Seitenwechsel gleichzeitig,
    kann eine Zeile doppelt sein oder fehlen.
- **NAS:** nichts (`make pull`, `make up`).

**Fertig, wenn:** jeder Dienst nur signierte Anfragen des web-api beantwortet, kein Dienst einen
Stream mit fremden Subjects nutzt und der Export eines Nutzers mit vielen Depotständen
vollständig ankommt.
