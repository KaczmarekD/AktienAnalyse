# Roadmap

> Stand: 04.11.2026. Hier steht, *was* in welcher Phase passiert und was erledigt ist. *Wie*
> jedes Arbeitspaket umgesetzt wird (Test → Implementierung → Grün → Review), steht im
> [Implementierungsplan](implementierungsplan.md). Abgehakt wird nur hier, jeweils mit Commit.
> Die Samstags-Mail muss nach jedem Paket unverändert funktionieren.

## Überblick

| Phase | Ziel | Status |
|---|---|---|
| – | Universum aus iShares/Deka statt Wikipedia | ✅ erledigt (`ca85d93`, `c14fa32`) |
| 0 | Fundament: Golden-Master, CI, uv, Python 3.14, aktuelle Dependencies, Images aus CI | ✅ im Code erledigt (P0.1–P0.8); NAS: mit der Erstinstallation |
| 1 | Modularer Monolith mit den späteren Service-Grenzen | ✅ im Code erledigt (P1.1–P1.10, M1); NAS: mit der Erstinstallation |
| 2 | Postgres als Historien-Schicht | ✅ im Code erledigt (`261dc8f`); NAS: mit der Erstinstallation |
| 2b | Scoring-Profile in der DB | ✅ im Code erledigt (P2b.0–P2b.3): jeder Lauf rechnet mit dem aktiven Profil und nennt es in der Mail; Editor im UI seit `913ea7c`; NAS: mit der Erstinstallation |
| 3 | web-api + Angular (UI im LAN, Profil-Editor) | ✅ im Code erledigt (P3.1–P3.8): Analysen, Profil-Editor und Schutz der Schnittstelle; NAS: mit der Erstinstallation |
| 4 | Events und Echtzeit (NATS, Eventmanager, WebSocket) | ✅ im Code erledigt (P4.1–P4.9): NATS, Outbox/Inbox, idempotente Handler, Eventmanager mit Projektionen, WebSocket-Hub, Echtzeit im UI, Runs aus dem UI mit Scheduler und Watchdog, Request/Reply, REST aus Projektionen |
| 5 | Aufteilen in Services (Zielarchitektur) | ✅ im Code erledigt (P5.1a–P5.6): ein Container je Service, End-to-End-Test des ganzen Stacks, eine DB-Rolle je Service, Scheduler im web-api und NATS als Standard, Tracing, Runbook; NAS: Erstinstallation offen |
| U | Umgebungen: lokaler Stack und NAS ([umgebungen.md](umgebungen.md)) | 🚧 U1, U4 und U5 (lokaler End-to-End-Test) erledigt, U2 nach dem NAS-Deployment |
| F | Fundamentaldaten: F1 Stichtagsdaten sichern ([ADR-0010](../adr/0010-stichtagsdaten-konsens-quartale-kurse.md)), F2/F3 Auswertung ([ADR-0011](../adr/0011-fundamentale-anker-und-belegte-faktoren.md), angenommen) | 🚧 F1 im Code erledigt (F1.1–F1.6), NAS: mit der Erstinstallation; ADR-0011 angenommen (06.11.2026), F2.1 bis F2.5, F3.1 und F3.2 erledigt (F2.5b am 09.12.2026 abgenommen; auf der NAS rechnet der erste Lauf mit „Standard“ v2) |
| G | Gestaltung des UI: klar, ruhig, jeder Begriff erklärt ([Spec](ui-neugestaltung.md)) | ✅ G0 bis G8 umgesetzt und abgenommen (06.11.2026); NAS: mit der Erstinstallation |
| D | Depots, mehrere Nutzer, News, Berichte, Bankanbindung ([Spezifikation](depot/README.md), [ADR-0012](../adr/0012-mehrbenutzer-mit-lokalen-konten.md) bis [ADR-0014](../adr/0014-bankanbindung-nur-lesend-ueber-ports.md)) | 🚧 Spezifikation steht, ADR-0012 bis ADR-0014 angenommen (06.11.2026); D1.1 (Konten, Anmeldung, Sitzungen), D1.2 (Sitzungspflicht, Rollen), D1.3 (WebSocket je Nutzer), D1.4 (Anmeldung und Nutzerverwaltung im UI), D1.5 (HTTPS, Proxys, NATS-Nutzer) und D1.6 (Mail-Bestätigung, Export, Löschkommando) im Code erledigt, D1 damit fertig; D2.1 (Wertpapiere und Suche), D2.2 (Abdeckung im Wochenlauf), D2.3 (Tageskurse), D2.4 (ETF-Daten, Stammdaten im Wochenlauf) und D2.5 (Kurse der Bundesanleihen) erledigt, D2 damit fertig; D3.1 (Dienst portfolio, Depots), D3.2 (Endpunkte im web-api), D3.3 (Abdeckung aus den Depots), D3.4 (Bewertung), D3.5 (Datei im eigenen Format) und D3.6 (Oberfläche „Meine Depots“) erledigt, D3 damit fertig |

**NAS:** Auf der NAS lief das Projekt noch nie. Alle offenen NAS-Punkte (unter „Sofort“ und in den
Phasen und Tracks) erledigt deshalb ein Durchgang nach der
[Erstinstallation im Runbook](betrieb-synology.md#erstinstallation), mit HTTPS und Sicherung.
Altdaten-Import und Umstellung vom Batch mit Cron entfallen (14.12.2026).

**Reihenfolge:**
- Phase 2 wurde vorgezogen, weil jede Woche ohne Stichtagsdaten verloren ist.
- Phase 0 beginnt mit P0.1: Der Golden-Master ist das Sicherungsnetz für alle späteren Umbauten.
- Ab Phase 1 ist die Reihenfolge verbindlich.
- P1.10 kam vor P2b.1: P2b.1 legt neue Tabellen an und verlässt sich auf den Löschschutz-Test,
  der vor P1.10 den Schutz gegen UPDATE nicht prüfte.
- Track F1 ist aus demselben Grund vorgezogen wie Phase 2 und kann parallel zu Phase 0 laufen.
  F2 und F3 beginnen erst, wenn ADR-0011 angenommen ist, frühestens nach P1.5 und P2b.2.
- U4 (Entscheidung 31.10.2026): Die Lese-Teile von Phase 3 kommen vor Phase 2b, damit die
  Analysen im Browser zu sehen sind. Reihenfolge: P3.1, P3.2, P3.4, P3.5, P3.6, P3.7 ohne den
  Profil-Editor. P3.3 und der Profil-Editor folgen nach Phase 2b.
- U5 (Entscheidung 31.10.2026): Der lokale End-to-End-Test kommt vor P2b.1. Ab Phase 2b lässt
  sich so jedes Paket auf dem Entwicklungsrechner durch die ganze Kette prüfen.

## Sofort (du, auf der NAS)

- [ ] Erstinstallation nach dem [Runbook](betrieb-synology.md#erstinstallation): Images aus GHCR,
      `.env` mit allen Passwörtern, HTTPS über den Reverse-Proxy von DSM, erstes Admin-Konto,
      Probelauf, Sicherung. Sie erledigt alle NAS-Punkte unten. Der erste Lauf rechnet mit
      „Standard“ v2.

Entfallen am 14.12.2026, weil auf der NAS noch kein alter Batch lief: `RETENTION_DAYS=0` setzen,
der Altdaten-Import und die Umstellung vom Batch mit Cron.

## Phase 0 – Fundament

Details: [Implementierungsplan, Phase 0](implementierungsplan.md#phase-0--fundament)

- [x] P0.1 Golden-Master für die Mail (`cd21f50`)
- [x] P0.2 CI auf Feature-Branches (`804d4eb`; die CI war seit dem 29.09. rot, ein Test schrieb
      nach `/app`: `d3a0e4d`)
- [x] P0.3 uv-Workspace statt pip-tools ([ADR-0004](../adr/0004-uv-workspace-monorepo.md)) (`a210e20`)
- [x] P0.4 Python 3.14 (`aa49a0b`)
- [x] P0.5 pandas 3 und yfinance 1.7 (`9504dd0`)
- [x] P0.6 J4125-Prüfung in CI und lokal ([ADR-0008](../adr/0008-zielhardware-j4125.md)) (`d4d029c`)
- [x] P0.7 Fix-Paket Perioden und inf (`190a862`)
- [x] P0.6b Images aus der CI nach GHCR (`f9ee183`)
- [x] P0.8 Fix-Paket Infrastruktur (Gesamt-Review) (`d14a859`)
- [ ] NAS (du): mit der Erstinstallation (Images aus GHCR, die NAS baut nichts)

**Fertig, wenn:** dieselbe Mail wie vorher kommt (Golden-Master grün), die Images aus der CI
stammen und die Tests auf Python 3.14 grün sind.

## Phase 1 – Modularer Monolith

Details: [Implementierungsplan, Phase 1](implementierungsplan.md#phase-1--modularer-monolith)

- [x] P1.1 Workspace-Pakete und Grenzen (`eda1b69`)
- [x] P1.2 Contracts v1 (`2f40d43`)
- [x] P1.3 Kennzahlen als reine Funktionen (`b7c1c0a`)
- [x] P1.4 Adapter für Yahoo und Universum hinter Ports (`f7d081f`)
- [x] P1.5 Scoring-Modul (`b7f71a4`)
- [x] P1.6 Notification-Modul (`44ec184`)
- [x] P1.7 Datenbankzugriff je Modul (`5cad2aa`)
- [x] P1.8 Event-Bus im Prozess, Composition Root (`6d6286c`)
- [x] P1.9 Aufräumen (`4f183d6`), Gesamt-Review Phase 1 (`cef8ebb`)
- [x] P1.10 Fix-Paket Spec-Abgleich (Abgleich vom 30.10.2026): Jahresabschlüsse ohne verschluckte
      Abruffehler, Löschschutz-Test mit UPDATE, Trigger für den Abschluss eines Laufs, Doku auf
      den Stand nach Phase 1 (`e338045`)
- [x] Entscheidung (du): Titel ohne Quality-Score bekommen heute den Value-Score als Composite.
      Entschieden am 30.10.2026 für Variante 1, umgesetzt in M1 (siehe unten)

**Fertig, wenn:** es weiterhin ein Container ist, die Golden-Files unverändert sind und die CI die
Grenzen erzwingt.

## Methodik-Korrekturen

Bewusste Änderungen am Ranking außerhalb von ADR-0011. Details:
[Implementierungsplan, Methodik-Korrekturen](implementierungsplan.md#methodik-korrekturen)

- [x] M1 Kein Composite ohne beide Teilscores (`25c260b`)
  - Nachtrag aus der UI-Sichtung (12/2026, F03): Lauf, Mail und UI zählen gescheiterte Abrufe
    getrennt von Titeln ohne Composite. Ein Lauf, bei dem alle Abrufe gelangen, ist
    „erfolgreich“, Betreff `[ok 90/90]` mit den abgerufenen Titeln, im UI „88 von 90 bewertet,
    2 ohne Composite“. `scoring.run.completed` trägt dafür `fetched_count` (additiv). Ohne
    Migration; gespeicherte Läufe behalten ihren Status. NAS: nichts Neues in der `.env`.

## Track U – Umgebungen (lokal und NAS)

Details: [umgebungen.md](umgebungen.md),
[Implementierungsplan, Track U](implementierungsplan.md#track-u--umgebungen-lokal-und-nas)

- [x] U1 Lokaler Stack: Mailpit, pgweb, Läufe auf Knopfdruck (`make local-*`), `SMTP_PLAIN`
      (`9ba5ffe`)
- [ ] U2 NAS-Daten lokal einspielen (`make local-restore`), Regression gegen alle Wochen
- [ ] U3 (optional) Test auf der NAS: Branch-Images, zweites Compose-Projekt mit eigener DB
- [x] Entscheidung (du): U4 Analysen im Browser, also P3.1, P3.2 und die Ansichten Ranking,
      Runs und Titel-Detail vor Phase 2b ziehen. Entschieden am 31.10.2026: ja
- [x] U4 Analysen im Browser (Pakete unter Phase 3: P3.1, P3.2, P3.4, P3.5, P3.7, P3.6)
- [x] U5 Lokaler End-to-End-Test (`make local-e2e`, vor P2b.1) (`3dfa605`)
  - [x] U5.1 Replay-Quelle statt Yahoo (`REPLAY_SOURCE`)
  - [x] U5.2 E2E-Stack mit Wegwerf-DB, Prüfungen von Mail, API und UI, auch in der CI
  - [x] U5.3 Browser-Test des UI (Playwright); dabei behoben: Styles des UI hinter nginx

**Fertig, wenn:** jede neue Implementierung lokal mit echten Daten im Browser und in Mailpit
geprüft werden kann, bevor sie auf die NAS geht.

## Phase 2 – Postgres (Code fertig, Deployment offen)

Umgesetzt in `261dc8f`. Details in [datenhaltung.md](datenhaltung.md).

- [x] Schemas `batch`, `market_data`, `scoring` und `reporting` mit Alembic (`261dc8f`)
- [x] Rollen `va_owner`, `va_app` und `va_read`, Trigger gegen Löschen und Überschreiben (`261dc8f`)
- [x] Rohdaten (`raw_info`) und Statement-Werte im Long-Format (`statement_value`) (`261dc8f`)
- [x] Import der alten Parquet- und CSV-Dateien, Housekeeping entfernt (`261dc8f`)
- [x] Nach GitHub gepusht (`c584561`)
- [ ] NAS (du): mit der Erstinstallation, dazu Backup per `pg_dump` (`make db-backup` im
      DSM-Aufgabenplaner, Ordner in Hyper Backup aufnehmen, siehe
      [Runbook, Backup](betrieb-synology.md#backup)); ohne Altdaten-Import, es gibt keine Altdaten

**Fertig, wenn:** jeder Lauf vollständig in der Datenbank steht.

## Phase 2b – Scoring-Profile

Details: [Implementierungsplan, Phase 2b](implementierungsplan.md#phase-2b--scoring-profile)

- [x] P2b.0 Replay-Regression über gespeicherte Wochen ([Konzept](regressionstest.md),
      Vorschlag B) (`e222564`)
- [x] P2b.1 Profil-Tabellen, Profil „Standard“ beim Start aus ENV (`767263a`)
- [x] P2b.2 ScoringProfileParams (`c230e45`)
- [x] P2b.3 Profil-Version im Lauf und in der Mail (`6baf004`)

**Fertig, wenn:** jeder Bewertungslauf seine Profil-Version kennt.

## Phase 3 – web-api und Angular

Details: [Implementierungsplan, Phase 3](implementierungsplan.md#phase-3--web-api-und-angular)

Mit U4 kommen die Lese-Teile vor Phase 2b. P3.3 und der Profil-Editor aus P3.7 folgen danach.

- [x] UI-Bibliothek festlegen (Angular Material oder PrimeNG), vor P3.5. Entschieden am
      31.10.2026: Angular Material
- [x] P3.1 Gerüst des web-api (U4) (`5c4e9d1`)
- [x] P3.2 Lese-Endpunkte (U4) (`f9ba2a5`)
- [x] P3.3 Profil-Endpunkte und Vorschau, Rolle `va_profiles` (`4792548`)
- [x] P3.4 Sicherheitsgrundlagen 🔒 (U4) (`7736091`)
- [x] P3.5 Angular-Gerüst und generierter Client (U4) (`a342653`)
- [x] P3.6 frontend-Container 🔒 (U4) (`07d234f`)
- [x] P3.7 Ansichten: Ranking, Runs, Titel-Detail (U4) (`c8cf31e`); Profil-Editor (`913ea7c`)
- [x] P3.8 Schutz der Schnittstelle (`oasdiff breaking` gegen `main`) (`a4f4737`)
- [ ] NAS (du): mit der Erstinstallation (seit D1.5 nur über HTTPS hinter dem Reverse-Proxy von
      DSM, Port 8080 bleibt auf der NAS)

**Fertig, wenn:** das UI im LAN nutzbar ist und die Profile editierbar sind.

## Phase 4 – Events und Echtzeit

Details: [Implementierungsplan, Phase 4](implementierungsplan.md#phase-4--events-und-echtzeit)

- [x] P4.1 NATS-Infrastruktur (`935dedc`)
- [x] P4.2 Outbox und Inbox (`97d231b`)
- [x] P4.3 NATS als Bus (`b0266c5`)
- [x] P4.3b Idempotente Handler, pragmatisch ueber ReliableBus (`a3c3a0f`)
- [x] P4.4 Eventmanager und Projektionen (`5505365`)
- [x] P4.5 WebSocket-Hub und Protokoll v1 🔒 (`5123c25`)
- [x] P4.6 Echtzeit im Frontend (`4baf52e`)
- [x] P4.7 Runs aus dem UI, Watchdog, Scheduler (`7bc1881`)
- [x] P4.8 Vorschau und Profil-Befehle über NATS (`9a4bb77`)
- [x] P4.9 REST aus Projektionen und Request/Reply (nachgetragen 04.11.2026, `3280951`)

**Fertig, wenn:** alles über Events läuft und das UI live aktualisiert.

## Phase 5 – Aufteilen in Services

Details: [Implementierungsplan, Phase 5](implementierungsplan.md#phase-5--aufteilen-in-services)

- [x] P5.1a Einstiegspunkte je Service (nachgetragen 04.11.2026: eigene Settings, Request/Reply beim Besitzer, `f5d80e0`)
- [x] P5.1 Images je Service (`f7819fe`)
- [x] P5.2 End-to-End-Test des ganzen Stacks (`5833bc2`)
- [x] P5.3 Eine DB-Rolle je Service 🔒 (`5db3abe`)
- [x] P5.4 Scheduler im web-api, NATS als Standard (`da90237`)
- [x] P5.5 Tracing, ein Trace je Run (`4afd3af`)
- [x] P5.6 Abschluss-Doku, Runbook der NAS, Link-Check (`c9771e0`)
- [ ] NAS (du): Erstinstallation des kompletten Stacks, Schritte im
  [Runbook](betrieb-synology.md#erstinstallation)

**Fertig, wenn:** die Zielarchitektur aus [README.md](README.md) läuft.

## Track F – Fundamentaldaten und Anker

Details: [Implementierungsplan, Track F](implementierungsplan.md#track-f--fundamentaldaten-und-anker-adr-0010-adr-0011)

**F1 – Stichtagsdaten sichern** ([ADR-0010](../adr/0010-stichtagsdaten-konsens-quartale-kurse.md),
beschlossen, vorgezogen):

- [x] F1.1 Konsens-Snapshots (`65ad20f`)
- [x] F1.2 Quartalsabschlüsse (`d032b7c`)
- [x] F1.3 Historie der Aktienanzahl (`22e5306`)
- [x] F1.4 Kurshistorie (`c2691f3`)
- [x] F1.5 Fix-Paket Zusatzdaten (Review F1.2 bis F1.4) (`b5fb3f6`)
- [x] F1.6 Fix-Paket Gesamt-Review Track F (`27ca2ae`)
- [ ] NAS (du): mit der Erstinstallation. Der erste Lauf dauert länger, weil er die Kurshistorie
      erstmals füllt.

**Fertig, wenn:** Konsens, Quartale, Aktienanzahl und Kurse jede Woche gespeichert werden und die
Mail unverändert ist.

**F2/F3 – Auswertung** ([ADR-0011](../adr/0011-fundamentale-anker-und-belegte-faktoren.md),
angenommen am 06.11.2026):

- [x] Vorprüfung: Rescore-Vergleich v1/v2 und Prüfung des Immobilien-EBIT
      ([Bericht](../research/adr-0011-vorpruefung/bericht.md), `f6daa2b`)
- [x] Entscheidung (du): ADR-0011 angenommen, dazu Immobilien und „Capital Markets“ in der
      Branchenregel, F2.4 zuerst (06.11.2026)
- [x] F2.4 Branchenregeln und Abschnitt „Finanzwerte“ (vorgezogen, `d2535cb`; abgeschaltet bis F2.5)
- [x] F2.1 Bilanzqualität: F-Score, Accruals, CFO/Bilanzsumme (`ee7b27e`, Migration `0022`;
      abgeschaltet bis F2.5)
- [x] F2.2 Netto-Aktienemission (`fd78f9e`, Migration `0024`; abgeschaltet bis F2.5)
- [x] F2.3 Momentum und Value-Trap-Regel (`0250070`, Migration `0026`; abgeschaltet bis F2.5)
- [x] F2.5 Standardprofil v2 aktivieren
  - [x] F2.5a ohne NAS-Daten: Parameter von v2, Seed-Migration `0037`, Replay-Regression mit der
        Konfiguration des Laufs, Spalte „Abdeckung“ (`1b343e5` bis `d5726cd`; `0037` legt v2 an,
        ohne es zu aktivieren, und hängt an `0043`; vorgezogen gemergt am 08.12.2026)
  - [x] F2.5b mit einem echten Abruf (lokal am 09.12.2026): Fixture und E2E, Golden-Mail mit v2,
        frische Datenbanken mit v2, Vergleich v1/v2, dazu Umsatz aus „Operating Revenue“ und die
        Netto-Emission aus der Bilanz (`6b45990` bis `f3d8acf`, ohne Migration, vom User
        abgenommen am 09.12.2026); die Erstinstallation auf der NAS rechnet gleich mit v2
- [x] F3.1 Ertragskraftwert und implizites Wachstum (`7a88847`, Migration `0029`; CSV mit zwei Spalten, vom User abgenommen)
- [x] F3.2 Titel-Detail: Anker, Wertlinie und Renditezerlegung
  - [x] F3.2a Anker im Titel-Detail (`a6b39ae`, Migration `0030`, vom User abgenommen)
  - [x] F3.2b Wertlinie und Renditezerlegung (`b78f366`, Request/Reply bei market-data, keine Migration, vom User abgenommen)

**Fertig, wenn:** über ADR-0011 entschieden ist. Wird es angenommen, außerdem: Das Standardprofil v2
ist aktiv, und das Titel-Detail zeigt die Anker.

## Track G – Gestaltung des UI

Details: [ui-neugestaltung.md](ui-neugestaltung.md)

- [x] Entscheidung (du): E2 Papier-Design, nur Graustufen und Papierfarbe (06.11.2026)
- [x] Entscheidung (du): Spec abnehmen, dazu die Vorschläge E1 und E3 bis E7 (06.11.2026, alle wie vorgeschlagen)
- [x] G0 Designvorlage: klickbarer Entwurf, Abnahme der Optik am 06.11.2026 (`7e13fb8`)
- [x] G1 Fundament und Hülle (`57a0fc5`)
- [x] G2 Begriffe und Tooltips (`bdd9f52`)
- [x] G3 API-Ergänzungen (additiv, `272935c`; Migration `0016`)
- [x] G4 Ranking (`f86fefc`)
- [x] G5 Titel-Detail (`1513f81`)
- [x] G6 Läufe und Lauf-Detail (`f7610b9`)
- [x] G7 Profile und Editor (`63444f7`)
- [x] G8 Abschluss: Barrierefreiheit, hell und dunkel, schmale Bildschirme, Doku (`79a4189`,
      `642ff85`)
- [x] Abnahme über den ganzen Stack (du, 06.11.2026)
- [x] G9 Start-Bundle entlasten: Hülle und Tooltip-Voreinstellungen laden nach dem Start (398 statt
      498 kB, `b4e763e`)
- Nachtrag aus der UI-Sichtung (12/2026), Läufe, Mails und Ranking (ohne Migration):
  - F16: Ein Präfix für alle Mails, `[Value-Analyzer]` (`MAIL_SUBJECT_PREFIX`); die Ranking-Mail
    mit deutschen Sektoren wie im UI, deutschem Datum und Zahlen, Prozent ohne Umbruch; die
    Bestätigungsmail nennt den Link statt eines Knopfs. NAS: nichts Neues in der `.env` (steht
    dort noch der alte Präfix, gilt er weiter).
  - F09: Ein unbekannter Bewertungslauf (`/ranking/999`) sagt das, mit Link zum aktuellen.
  - F22 (Ranking): Tooltip am Suchfeld. F23: Index und Suche stehen in der Adresse
    (`?index=DAX&q=SAP`), „← Ranking“ im Titel-Detail kehrt dorthin zurück.
  - F35: Die Dauer steht sichtbar im Dialog „Lauf starten“, Tooltip am Feld „Mail“.
  - F36: Das jüngste Ranking lädt einmal für die App (`LatestRanking`), nicht je Ansicht.
  - F37: Zugeschaltete Faktoren stehen hinter ihrem Teilscore, die Spalten haben feste Breiten.
- [ ] Nachtrag aus der UI-Sichtung (12/2026, [Befunde](../research/2026-12-ui-sichtung.md)):
      Tooltips und Begriffe (F07, F08, F11, F20, F21, F22 Glossar-Suche, F34; Branch
      `feat/tooltips-begriffe`, ohne Migration; NAS: nichts Neues in der `.env`)
  - Jeder gesperrte Button und Schalter mit `disabledInteractive` und Grund im Tooltip, der Klick
    tut dann nichts; `tests/test_frontend_templates.py` prüft alle Templates (die Berichte stellt
    `feat/berichte-befunde` um)
  - „Composite-Perzentil“ und „Faktor-Perzentil“ statt zweimal „Perzentil“, Score-Tooltip ohne
    Prozent-Lesart; Tooltips an Sensitivität, Gewichtung, „Erweitert“ und Glossar-Suche
  - Neue Installationen kommentieren „Standard“ v1 und v2 ohne Variablennamen, das UI übersetzt
    die alten Kommentare nur in der Anzeige
- [ ] NAS (du): mit der Erstinstallation

**Fertig, wenn:** jede Ansicht ihre Frage im ersten Bildschirm beantwortet und die Tooltip-Tests
jeden Button, jedes Kürzel und jeden Status abdecken.

## Track D – Depots, mehrere Nutzer und Bankanbindung

Spezifikation: [depot/README.md](depot/README.md). Details:
[Implementierungsplan, Track D](implementierungsplan.md#track-d--depots-mehrere-nutzer-und-bankanbindung)

- [x] D0 Entscheidung (du): ADR-0012, ADR-0013 und ADR-0014 angenommen, offene Fragen 1, 2, 3
      und 6 entschieden (06.11.2026)
- [ ] D0 Entscheidung (du): übrige offene Fragen der Spezifikation (4, 5, 7–13), jeweils
      spätestens vor der Stufe, die sie braucht
- [ ] D0 (du): FinTS-Produktregistrierung als „Privatanwender-Software“ beantragen (kostenlos,
      10–15 Arbeitstage, [Recherche](../research/2026-11-depot-datenquellen-und-bankzugang.md#fints-produktregistrierung))
- [x] D1 Mehrere Nutzer: Login, Sitzungen, Rollen, HTTPS 🔒
  - [x] D1.1 Konten, Anmeldung, Sitzungen, Schema `identity` 🔒 (`0d2d8bd`)
  - [x] D1.2 Rollen und Schutz der bestehenden Endpunkte, Log-Filter 🔒 (`2f21b48`; in Compose
        bis D1.4/D1.5 per `WEB_API_AUTH_REQUIRED=false` abgeschaltet)
  - [x] D1.3 WebSocket mit Sitzung, Topics je Nutzer 🔒 (`253fcda`)
  - [x] D1.4 Frontend: Anmeldung, Nutzerverwaltung, E2E mit Testnutzer (`00d8b62`; lokal und im
        E2E-Stack mit Sitzungspflicht, auf der NAS erst mit D1.5)
  - [x] D1.5 Betrieb: HTTPS über DSM, Vertrauenskette der Proxys, NATS-Nutzer je Dienst 🔒
        (`36e5e86`; NAS: Zertifikat wählen und Reverse-Proxy einrichten, Runbook)
    - Nachtrag aus der Sicherheitsprüfung (12/2026, [Befunde](../research/2026-12-ui-sichtung.md)
      S01 bis S03, S05 bis S07, S10 bis S12): Container ohne root, nur lesbar und ohne
      Capabilities; 443 nur aus dem LAN (Runbook); nginx glaubt `X-Forwarded-For` nur dem
      Gateway; unmögliche IDs im Pfad 404; Kopfzeilen `Permissions-Policy`, COOP, CORP und
      `no-store` für `/api/`; Access-Log ohne Query; Swagger nur lokal; Platzhalter aus
      `.env.example` starten nichts (ohne Migration; NAS: `VA_UID` und `VA_GID` in die `.env`,
      `mkdir -p logs`, Zugriffsprofil und Firewall für 443, Runbook)
  - [x] D1.6 Mail-Bestätigung, Datenexport, Löschkommando für `identity` (`b753158`; Migration
        0017, Stream `VA_PRIVATE`; NAS: nichts Neues in der `.env`)
    - Nachtrag aus der UI-Sichtung (18.12.2026, Paket „Konto und Anmeldung“, F10, F28, F29,
      F30 Kontentabelle, S04, S09, S13): eigene Abmeldung ohne „abgelaufen“, Mail-Adresse breit und
      mit Status, Benutzername im UI geprüft, Kontentabelle mit festen Spalten, Sperre aufheben
      (UI und `unlock-user`), einzelne Sitzungen mit Adresse beenden, Liste häufiger Passwörter
      aus SecLists mit Prüfung auf Muster (Migration 0045; NAS: nichts Neues in der `.env`)
- [x] D2 Wertpapiere über ISIN, Suche, Abdeckung, Tageskurse
  - [x] D2.1 Wertpapiere und Suche (`1b295f3`; Migration 0018, `/securities`)
    - Nachtrag aus der UI-Sichtung (17.12.2026): Treffer der Namenssuche mit bekanntem Symbol
      tragen die ISIN (eigene Listings, Universum), Grund für Treffer ohne ISIN sichtbar, UI sucht
      wie die API ab drei Zeichen (ohne Migration; NAS: nichts Neues in der `.env`)
  - [x] D2.2 Abdeckung im Wochenlauf (`647a9b5`; Migration 0019, `covered[]`, Kommando bis D3)
  - [x] D2.3 Tageskurse (`2966508`; Migration 0020, Scheduler im web-api; NAS: nichts Neues in der `.env`)
  - [x] D2.4 ETF-Daten und Stammdaten im Wochenlauf (`a313371`; Migration 0021, `marketdata.securities.updated`; NAS: nichts Neues in der `.env`)
  - [x] D2.5 Kurse der Bundesanleihen (`f7cf1a3`; keine Migration, Quelle `bundesbank`; NAS: nichts Neues in der `.env`)
- [x] D3 Dienst portfolio, Depots und Depotstände
  - [x] D3.1 Dienst portfolio: Gerüst, Schema, Depots und Depotstände (`2630999`; Migration 0023; NAS: `VA_PORTFOLIO_PASSWORD` und `NATS_PORTFOLIO_PASSWORD` in der `.env`)
  - [x] D3.2 Endpunkte im web-api (`f8f557a`; `/api/v1/depots`, keine Migration; NAS: nichts Neues in der `.env`)
  - [x] D3.3 Abdeckung aus portfolio (`92d80bd`; `portfolio.coverage.changed`, keine Migration; NAS: nichts Neues in der `.env`, Abdeckung per Kommando vorher als Beobachtungsliste anlegen, Runbook)
  - [x] D3.4 Bewertung der Depots (`2e7b451`; Migration 0025, Consumer `portfolio`; NAS: nach dem Update `docker compose restart nats` wegen neuer Rechte in `nats.conf`, nichts Neues in der `.env`)
  - [x] D3.5 Datei im eigenen Format (`ceacd84`; CSV-Import mit Abgleich und Export, keine Migration; NAS: nichts Neues)
  - [x] D3.6 Oberfläche „Meine Depots“ (`ae1bfaa`; `/depots` als Startseite nach der Anmeldung, Depot-Detail mit Bearbeiten, Datei und Verlauf, Playwright-Test; keine Migration; NAS: nichts Neues)
    - Nachtrag aus der UI-Sichtung (18.12.2026, [Befunde](../research/2026-12-ui-sichtung.md),
      Paket Depot): Feldfehler im Feld (`mat-error`, `appFieldError`) erst nach Berührung (F12,
      F19); Notiz in der Positionsansicht (F13, `PositionValueV1.note`); Tooltips an Regeln,
      Positionswert, Kasse und den Feldern von „Neues Depot“ (F14, F18, F22); Texte je Art,
      Spalte `einheit`, Einstand mit zwei Nachkommastellen, Einzahl, gleich hohe Karten,
      Platzhalter (F24 bis F26, F31, F32); ein Anzeigename je Wertpapier in Suche, Positionen,
      Abgleich und Hinweisen (F27, `ImportEntryV1.name`, `DepotHintsV1.names`); Name unter dem
      Größenfilter verlinkt (F01), Hinweis, wann Kurse kommen (F02); Steuerzeichen in Namen,
      Beschreibungen und Notizen entfernt (S08). Ohne Migration; NAS: nichts Neues in der `.env`
- [x] D4 Analyse: Einordnung ins Referenzuniversum, ETF, Anleihen, Depot
  - [x] D4.1 Einordnung in scoring (`9b52350`; `place()`, `placements[]`, Ranking-Zeilen mit `isin` und `composite_percentile`; Migration 0027 `scoring.placement`; Ranking, CSV und Mail unverändert; NAS: nichts Neues)
  - [x] D4.2 Scores im Depot (`c591a5f`; Consumer `portfolio` mit `scoring.run.completed`, Migration 0028 `portfolio.score_view`, `PositionValueV1.score`, Spalten im Depot; NAS: nichts Neues in der `.env`, Scores im Depot ab dem nächsten Bewertungslauf oder sofort mit einem Lauf aus dem UI)
  - [x] D4.3 ETF und Anleihen rechnen (`a77f89f`; `va_portfolio.domain.bonds` und `funds`, reine Funktionen, nachgerechnet von Hand; keine Migration; NAS: nichts Neues)
  - [x] D4.4 Depot-Analyse (`bb8b06d`; `analyze()`, RPC `portfolio.depots.analysis`, `GET /depots/{id}/analysis`, `PlacementV1.sector`; bei jeder Anfrage gerechnet, `analysis_run` und `portfolio.analysis.completed` nach D5 verschoben; keine Migration; NAS: nichts Neues)
  - [x] D4.5 Ansicht „Analyse“ (`d6803a8`; `AnalysisPanel` im Depot mit Qualität, Allokation, Konzentration, Kosten, Anleihen, Datenlage; offen: Score-Verlauf für Aktien außerhalb von DAX/MDAX; keine Migration; NAS: nichts Neues)
  - [x] D4.6 Neue Aktie sofort einordnen (`85bb1bf`; `marketdata.coverage.fetched`, `scoring.placements.updated`, Migration 0031 `market_data.coverage_fetch`; NAS: nichts Neues in der `.env`, die Consumer gleichen sich beim Start an)
- [x] D5 Hinweise (mit `analysis_run` und `portfolio.analysis.completed`, aus D4.4 verschoben; HIN-N01/N02 kommen mit D6, HIN-D02 mit D8)
  - [x] D5.1 Regeln und Katalog (`12ad024`; `va_portfolio.domain.hints`, `HintParamsV1`, 19 von 25 Regeln gerechnet; keine Migration; NAS: nichts Neues)
  - [x] D5.2 Lebenszyklus und Speicher (`5e24faa`; `analysis_run`, `hint` (Migration 0032), Status neu/besteht/erledigt, `portfolio.analysis.completed` an `user:<id>`, `GET /depots/{id}/hints`; NAS: nichts Neues in der `.env`, die Läufe entstehen mit dem nächsten Depotstand oder Kurs)
  - [x] D5.3 Schwellen, Zielallokation, Kenntnisnahme (`e9de73b`; `hint_params`, `target_allocation`, `hint_ack` (Migration 0033), HIN-A01, `…/hint-params` und `…/target-allocation` mit `If-Match`, `…/hints/{key}/ack`, `/me/export` mit Schwellen, Zielen und Kenntnisnahmen; NAS: nichts Neues in der `.env`)
  - [x] D5.4 Ansicht „Hinweise“ (`b279532`; Bereich „Hinweise“ im Depot mit Disclaimer, „Zur Kenntnis nehmen“, Dialoge „Schwellen“ und „Zielallokation“, `GET /hints/catalog`; behoben: Zeitpunkte mit Offset im API-Client, „Bearbeiten“ eines gespeicherten Depotstands seit D3.6; NAS: nichts Neues in der `.env`)
  - [x] D5.5 Prüfkandidaten (`800c91c`; bis zu drei Titel aus dem Ranking desselben Bewertungslaufs im selben Sektor, standardmäßig aus, `GET /depots/{id}/positions/{isin}/comparison`, „Zum Vergleich“ unter HIN-Q01/Q02; keine Migration; NAS: nichts Neues)
- [x] D6 News (geschnitten am 28.11.2026, Implementierungsplan)
  - [x] D6.1 yfinance 1.8 (`7e7b1b2`; yfinance 1.8.0, `curl_cffi` 0.17.0, kein Code geändert, live geprüft, J4125-Prüfung grün; NAS: neue Images mit `make pull`, sonst nichts)
  - [x] D6.2 Normieren, Abgleich, Speicher (`cdab851`; `va_market_data.domain.news`, `collect_news`, `YahooNews`, Migration 0034 `news_fetch_run`, `news_item`, `news_link`; noch ohne Auslöser; NAS: nichts Neues in der `.env`)
  - [x] D6.3 Abruf alle vier Stunden (`3e587d4`; `NewsScheduler` im web-api, Migration 0035 `web.news_request`, Events `marketdata.news.requested` und `news.collected`, Consumer `market-data` filtert die Anfrage, Yahoo höchstens 10 Minuten; NAS: optional `NEWS_SCHEDULE` in der `.env`, market-data gleicht seinen Consumer beim Start an)
  - [x] D6.4 News in portfolio und Hinweise (`67c1653`; `news_view` und `news_read_marker` (Migration 0036), Event `portfolio.news.matched` an `user:<id>`, HIN-N01/N02 je Meldung ein Hinweis, RPCs `portfolio.depots.news` und `…news.read`, `/me/export` mit den Marken, nur Links mit `http(s)`; Security-Review ohne Befund; NAS: nichts Neues in der `.env`, portfolio gleicht seinen Consumer beim Start an)
  - [x] D6.5 Endpunkte und Ansicht „News“ (`c3305bf`; `…/news`, `…/news/read`, `GET /securities/{isin}/news` mit RPC `portfolio.securities.news`, Bereich „News“ im Depot und in Beobachtungslisten, Playwright mit axe; Security-Review ohne Befund; keine Migration; NAS: nichts Neues in der `.env`)
  - [x] D6.6 GDELT als Ersatzquelle (Soll) (`2cfd7b1`; `GdeltNews` als Ersatzquelle nur für Aktien ohne Treffer bei yfinance, Namensabgleich über die Schlagzeile, ein 429 beendet den Abruf; keine Migration; NAS: optional `NEWS_GDELT=false` in der `.env`)
  - [x] D6.7 EQS-Postfach per IMAP (Soll) (`5ecd18a`; `EqsNews` zwischen yfinance und GDELT, IMAP über TLS nur lesend, nur Mails, die der oberste Kopf `Authentication-Results` des eigenen Anbieters als EQS bestätigt, Art aus dem Präfix, ISIN aus dem Text; Security-Review fand eine Fälschung über ein kodiertes Wort, behoben; keine Migration; ohne Postfach gebaut: offen sind die Abnahme mit echten Mails und die Anzeige der in der Watchlist fehlenden Unternehmen; NAS: optional `EQS_IMAP_HOST`, `EQS_IMAP_USER`, `EQS_IMAP_PASSWORD`, `EQS_AUTHSERV_ID` in der `.env`, Einrichtung in betrieb-synology.md)
- [x] D7 Berichte mit eigenem Intervall (geschnitten am 02.12.2026, Implementierungsplan)
  - [x] D7.1 Termine (`2ee3724`; `ReportScheduleV1`, `va_web_api.reports.schedule`: Handelstage Mo bis Fr, Ortszeit des Abos, `REPORT_GRACE` 6 h, Zeitraum ab dem letzten Bericht, höchstens 92 Tage; keine Migration, nichts für die NAS)
  - [x] D7.2 Abos (`0131b04`; `identity.report_subscription` und `…_version`, Migration 0038, `/report-subscriptions` mit `If-Match`, pausieren, fortsetzen, beenden; nur eigene Depots, aktiv nur mit Mail-Adresse; Export und Löschkommando; NAS: nichts Neues in der `.env`)
  - [x] D7.3 Scheduler und Slots (`a942a0e`; `identity.report_slot` und `…_event`, Migration 0039, `ReportScheduler` im Takt der Runs, `priv.va.digest.run.requested` über die Outbox in `identity`, höchstens drei Versuche, Consumer `portfolio-private` mit genauem Filter; NAS: `docker compose restart nats` für die neuen Rechte, nichts Neues in der `.env`)
  - [x] D7.4 portfolio stellt den Bericht zusammen (`b90366c`; Consumer `portfolio-private`, `DigestBuilder` mit Überblick, Hinweisen, Scores, News, Fälligkeiten und Markt, `priv.va.portfolio.digest.prepared`, `StreamTampered`; keine Migration; NAS: `docker compose restart nats` für die neuen Rechte)
  - [x] D7.5 notification rendert und versendet (`90b2bb4`; Schema `digest`, Migration 0040, Template mit Golden-Master, CSV der Positionen, `va.notification.digest.sent`, Archiv per RPC, Löschkommando; NAS: nichts Neues in der `.env`, notification passt `notification-private` beim Start selbst an)
  - [x] D7.6a Endpunkte (`0b1209c`; `…/preview` über RPCs `portfolio.digests.prepare` und `notification.digests.render`, `…/send-now` als Slot `manual` auf die Minute, `GET /digests` und `/digests/{id}`, `digest.sent` an `user:<id>`; keine Migration, nichts für die NAS)
  - [x] D7.6b Ansicht „Berichte“ und E2E bis Mailpit (`1ff4343`; `/reports` mit Abos, Dialog, Vorschau und Archiv im abgeschotteten iframe, „Jetzt senden“ leert die Outbox in `identity` sofort, Playwright mit axe bis zur Mail in Mailpit; keine Migration, nichts für die NAS)
  - [x] D7.7 Sofortmeldung (Soll) (`56c763b`; `va.portfolio.alert.raised` bei neuem kritischem Hinweis oder neuer Ad-hoc-Mitteilung, je Abo höchstens eine am Tag mit Hinweisen und News, Schalter im Abo-Dialog; keine Migration, nichts für die NAS)
  - Nachtrag aus der UI-Sichtung (18.12.2026, F04, F05, F06, F15, F17, F30, F33): Tooltip zu
    Terminen am Wochenende, fehlende Bausteine mit Grund im Abschnitt (auch „Markt“ ohne
    Ranking, Vorschau mit den Bausteinen des Abos), Hinweise mit Namen und deutschen
    Anlageklassen, kein kurzer „Wertpapier nicht erkannt“ unter „Erledigt“, Abo-Dialog mit
    einheitlichen Feldern und Tooltips, Warnung ohne Mail-Adresse, feste Buttons und Rückmeldung,
    Mail im Dialog 70 % hoch ohne waagrechtes Scrollen; dazu F25 (Beträge der Bericht-CSV mit zwei
    Nachkommastellen). Contracts additiv (`DigestHintsV1.names`, `DigestRenderRequestV1.modules`),
    keine Migration, nichts für die NAS
- [x] D8 depot-gateway, Port `DepotSource`, Datei-Adapter 🔒 (geschnitten am 04.12.2026, Implementierungsplan; HIN-D02 „Bankstand älter als“ kommt mit den Bankverbindungen in D9)
  - [x] D8.1 Port `DepotSource` und normierter Bestand (04.12.2026)
  - [x] D8.2 Datei-Adapter Portfolio Performance (`24180e8`; Vermögensaufstellung als CSV, synthetische Proben, `bond_nominal_per_piece`; keine Migration, nichts für die NAS)
  - [x] D8.3 Dienst depot-gateway (eigener Container, signierte Anfragen) (`68f0475`; keine Migration; NAS: `NATS_DEPOT_GATEWAY_PASSWORD` und `BANK_RPC_KEY` in die `.env`, `docker compose restart nats`)
  - [x] D8.4 Import über den Port (web-api, portfolio) (`846af6c`; keine Migration; NAS: web-api bekommt `BANK_RPC_KEY` aus der `.env`, `make pull` und `make up`)
  - [x] D8.5 Ansicht und Abnahme (`976ae63`; Formatwahl im `ImportPanel`, E2E mit einer Vermögensaufstellung aus Portfolio Performance; keine Migration, NAS: `make pull` und `make up`)
- [ ] D9 DKB über FinTS 🔒 (geschnitten am 06.12.2026, Implementierungsplan; Spike mit der Abnahme in D9.5, weil er die Produktnummer braucht)
  - [x] D9.1 Schema `bank` und Bankverbindungen (`46b4a51`; Migration 0041, Rolle `va_bank`, depot-gateway mit Datenbank nach `migrate`, `/bank/connections`, Export und Löschkommando; NAS: `VA_BANK_PASSWORD` in die `.env`, `make pull` und `make up`)
  - [x] D9.2 FinTS-Adapter ohne Bank (`a612561`; Erlaubnisliste, MT535-Parser, verschlüsselter Zustand, eigene J4125-Prüfung des Images; keine Migration; NAS: optional `FINTS_PRODUCT_ID` und `BANK_STATE_KEY` in die `.env`, ohne beide bietet depot-gateway nur Dateien an; `make pull` und `make up`)
  - [x] D9.3a Abruf in depot-gateway und web-api (`5de6ddb`; Migration 0042 `bank.sync_run` und `sync_event`, Endpunkte `/bank/connections/{id}/syncs` und `/bank/syncs/{id}`, Fortschritt an `user:<id>`, `priv.va.bank.holdings.fetched` noch ohne Empfänger, Testbank nur mit `DEPOT_GATEWAY_FAKE_BANK`; eine echte Bank nur mit `WEB_API_COOKIE_SECURE`; NAS: `make pull`, `make up`, danach `docker compose restart nats` wegen der geänderten `nats.conf`)
  - [x] D9.3b Depotstände aus dem Abruf (`5045acd`; Migration 0043 `portfolio.depot_link`, `PUT /depots/{id}/bank-link` mit Prüfung bei depot-gateway, eigener Consumer `portfolio-bank` statt eines zweiten Filters, Depotstand mit Herkunft `bank`, Kasse bleibt, HIN-D02 mit Schwelle im UI; NAS: `make pull`, `make up`, danach `docker compose restart nats` wegen der geänderten `nats.conf`)
  - [x] D9.3c Kasse vom Verrechnungskonto (`223cf49`; Schalter `cash_account_id` je Verknüpfung, standardmäßig aus; je Verrechnungskonto ein Depot des Nutzers als Kasse; HKSAL nur für eingeschaltete Konten, auch mit eigener Freigabe, ein abgelehnter Saldo kostet nur ihn; RPC `portfolio.depots.cash_accounts`; ohne Migration, ohne Änderung an `nats.conf`; Schalter im UI mit D9.4)
  - [x] D9.4 Oberfläche und E2E mit Test-Adapter (geschnitten am 09.12.2026)
    - [x] D9.4a Bankverbindungen und Abruf im UI (`83eb1b2`; Seite `/bank` mit Karten und Konten, Abruf mit PIN, Freigabe und TAN im Dialog, `user:<id>` im WebSocket, E2E mit der Testbank nur im Wegwerf-Stack; keine Migration; NAS: `make pull` und `make up`)
    - [x] D9.4b Verknüpfen und Abruf am Depot (`d27a34c`; auf `/bank` verknüpfen mit Kasse als Schalter, standardmäßig aus, Ändern nur der Kasse, Lösen mit Rückfrage; im Depot der Bereich „Bank“ mit Abruf; der Dialog zeigt den neuen Depotstand mit dem Abgleich zum vorigen oder warum keiner kam; E2E mit Kasse vom Verrechnungskonto; keine Migration, keine Änderung an der API; NAS: `make pull` und `make up`)
  - [ ] D9.5 Spike und Abnahme an der DKB (Produktnummer, User am Gerät)
    - [x] D9.5a Spike-Werkzeug mit Anonymisierung (`3aee88e`; `python -m va_depot_gateway.spike` im Terminal des Users, getestet gegen die nachgebildete Bank; keine Migration, keine Änderung an API, Events oder `nats.conf`; NAS: nichts zu tun)
    - [ ] D9.5b Spike und Abnahme an der DKB (Produktnummer, User am Gerät)
  - [x] D9.6 Grund bei abgelehnten Zeilen eines Bankabrufs (offen aus D9.3b, geschnitten am 17.12.2026, Implementierungsplan: Ergebnis je Abruf in `portfolio.bank_import`, Migration 0044; hilft bei der Abnahme an der DKB; `68c9633`, vom User abgenommen am 17.12.2026; NAS: Migration 0044 läuft mit `make up`, sonst nichts)
    - [x] D9.6a Speichern und abfragen (`GET /depots/{id}/bank-imports`, Export, Löschkommando, Testbank mit `-rejected`)
    - [x] D9.6b Oberfläche (`SyncDialog` und Bereich „Bank“ mit Zeilen und Gründen, E2E)
- [x] D10 Härtung 🔒 (geschnitten am 17.12.2026, Implementierungsplan; offen aus D1.5, D3.2 und D7.6)
  - [x] D10.1 Signaturen für alle RPCs (je Dienst ein Schlüssel, nur beim Dienst und beim web-api; b90dd59, 17.12.2026; NAS: vier Schlüssel in die `.env`)
  - [x] D10.2 Streams mit fremden Subjects (`StreamTampered` statt Warnung, auch Aufbewahrung von
        `VA_PRIVATE`, `retention`, `no_ack`; Prüfung nach jedem Wiederverbinden; 2803694, 18.12.2026;
        NAS nichts)
  - [x] D10.3 Export seitenweise (`/me/export` in Seiten über die RPCs von portfolio und
        depot-gateway, ohne feste Grenze; Bus und `nats.conf` bleiben; da54f4f, vom User abgenommen am
        19.12.2026; ohne Migration, NAS nichts)
- [ ] NAS (du): mit der Erstinstallation (HTTPS, alle Passwörter der Rollen in der `.env`)
- [ ] D11 Zweiter Faktor mit YubiKey (WebAuthn) 🔒 (Plan und Pakete D11.1 bis D11.6:
      [zweiter-faktor.md](depot/zweiter-faktor.md#arbeitspakete); Umsetzung seit 18.12.2026)
  - [x] D11.0 Entscheidung (du): [ADR-0015](../adr/0015-zweiter-faktor-mit-sicherheitsschluessel.md)
        angenommen, offene Fragen entschieden (17.12.2026: Pflicht für Admins, ein Schlüssel
        genügt, sonst die Empfehlungen)
  - [x] D11.1 Domäne, Datenmodell, Adapter `fido2`, J4125-Prüfung (4dc7410, 18.12.2026; Migration
        0050, NAS nur `make up`: ohne RP-ID bleibt alles aus)
  - [x] D11.2 Anmeldung in zwei Schritten, Schlüssel und Codes verwalten (API) (298f429,
        18.12.2026; ohne Migration, NAS nichts, bis `UI_RP_ID` gesetzt ist)
  - [x] D11.3 Admin: Status und Reset per API und Kommando, jede Änderung an Konten mit Passwort
        und zweitem Faktor (API und UI), Runbook (469e896, 19.12.2026; ohne Migration, NAS nur `make up`)
  - [ ] D11.4 Oberfläche: zweiter Schritt, Konto, Nutzerverwaltung, E2E mit virtuellem Schlüssel
  - [ ] D11.5 Sicherheitsmeldungen per Mail (Soll)
  - [ ] D11.6 Abnahme mit echtem YubiKey (du)

**Fertig, wenn:** Nutzer ihre Depots angelegt haben, Analyse, Hinweise, News und Berichte darauf
laufen und der Bestand der DKB nur lesend abrufbar ist.

## Danach (Ideen, nicht beschlossen)

- Diagramme zum Score-Verlauf. Watchlists sind als Beobachtungslisten Teil von Track D (DEP-09).
- Mehrere Mail-Empfänger: mit Track D, Login in D1 ([ADR-0012](../adr/0012-mehrbenutzer-mit-lokalen-konten.md))
  und Berichte je Nutzer in D7.
- Weitere Kanäle in `notification`, z. B. Telegram
- Wechsel des Datenanbieters (FMP/EODHD) als weiterer Adapter in `market-data`, etwa für eine
  lange Abschlusshistorie der Anker. ESAP (öffentlich ab Juli 2027) als freie Quelle prüfen.
- Revisionsmomentum als Faktor, sobald die Konsens-Snapshots aus F1.1 mindestens ein Jahr
  Historie haben
- LLM-Lesehilfe für die Top-Kandidaten: Geschäfts- und Risikobericht mit Vorjahresvergleich. Braucht
  ein eigenes ADR ([Recherche, Stufe 4](../research/fundamentalanalyse-sota/bericht.md#stufe-4-optional)).
- Directors' Dealings der BaFin sichern (nur 12 Monate online), falls die Nutzungsbedingungen es
  erlauben
- P/B mit aktivierten Forschungsausgaben (Intangibles)
