# Bankanbindung: nur lesender Zugang über einen generischen Port

> **Status:** Spezifikation, Entwurf vom 04.11.2026. Teil der
> [Depot-Spezifikation](README.md), Stufen D8 (Port, Dienst, Datei-Adapter) und D9 (DKB).
> Grundsatzentscheidung: [ADR-0014](../../adr/0014-bankanbindung-nur-lesend-ueber-ports.md)
> (vorgeschlagen). Recherche:
> [DKB-Zugangswege](../../research/2026-11-depot-datenquellen-und-bankzugang.md#dkb-zugangswege).
>
> **Schnitt vom 04.12.2026:** D8 baut Port, Datei-Adapter und den Dienst ohne Datenbank.
> Bankverbindungen, Konten, Abrufe mit Fortschritt, `priv.va.bank.holdings.fetched`,
> `portfolio.depot_link` und das Schema `bank` kommen mit dem FinTS-Adapter in D9
> ([Implementierungsplan](../implementierungsplan.md#stufe-d8--depot-gateway-port-depotsource-datei-adapter-)).
>
> **Umgesetzt:** Port und normierter Bestand (D8.1), Datei-Adapter für Portfolio Performance
> (D8.2), der Dienst mit eigenem Container, `bank.sources` und `bank.file.parse` mit Signatur
> (D8.3, [unten](#stand-d83-dienst-ohne-datenbank)), der Import über den Port im web-api und in
> portfolio (D8.4, [unten](#stand-d84-import-über-den-port)), die Wahl des Formats im UI mit
> E2E-Abnahme (D8.5, [unten](#stand-d85-ansicht-und-abnahme)). D8 ist damit fertig.
> Von D9: das Schema `bank` mit den Bankverbindungen (D9.1, Migration 0041,
> [unten](#stand-d91-bankverbindungen)), der FinTS-Adapter ohne Bank (D9.2, keine Migration,
> [unten](#stand-d92-fints-adapter-ohne-bank)), der Abruf in depot-gateway und web-api mit der
> Testbank (D9.3a, Migration 0042, [unten](#stand-d93a-abruf-in-depot-gateway-und-web-api)), das
> Verknüpfen mit Depotständen aus dem Abruf (D9.3b, Migration 0043) und die Kasse vom
> Verrechnungskonto (D9.3c, ohne Migration; beide [unten](#datenmodell-schema-bank)), die Seite
> „Bankverbindungen“ mit dem Abruf im UI und E2E mit der Testbank (D9.4a,
> [unten](#stand-d94a-bankverbindungen-und-abruf-im-ui)), Verknüpfen und Abruf im Depot mit dem
> Abgleich (D9.4b, [unten](#stand-d94b-verknüpfen-und-abruf-im-depot)), das Spike-Werkzeug mit
> Anonymisierung ohne Bank (D9.5a, [unten](#stand-d95a-spike-werkzeug)), das Ergebnis je Abruf
> und Depot (D9.6a, Migration 0044, [unten](#datenmodell-schema-bank)) mit Zeilen und Gründen im
> Dialog und im Bereich „Bank“ des Depots (D9.6b,
> [unten](#stand-d96b-warum-kein-neuer-stand)). Der Lauf an der DKB und die Abnahme (D9.5b)
> warten auf die Produktnummer.
>
> **Schnitt vom 06.12.2026 (D9):** fünf Pakete
> ([Implementierungsplan](../implementierungsplan.md#stufe-d9--dkb-über-fints-)). Verbindungen,
> FinTS-Adapter, Abruf und Oberfläche entstehen zuerst ohne Bank (nachgebildeter Dialog,
> Test-Adapter `fake-bank` nur in Tests und im E2E-Stack). Der Spike unten („Erster Schritt von
> D9“) braucht die Produktnummer und kommt deshalb mit der Abnahme an der DKB in D9.5. Abweichend
> von NUT-08 geht der Fortschritt eines Abrufs an `user:<id>` statt an `bank-sync:<id>`.

## Ziel

Bestände eines Depots sollen direkt von der Bank kommen, nicht von Hand. Der Zugang ist
**ausschließlich lesend**. Ein generischer Port beschreibt, was das System von einer Quelle
braucht. Je Schnittstelle gibt es einen Adapter, der die konkrete API abbildet. Zuerst kommt die
DKB.

## Anforderungen

| ID | Prio | Anforderung |
|---|---|---|
| BANK-01 | Muss | Ein Port `DepotSource` für alle Quellen von Depotbeständen. Er hat **keine** schreibenden Operationen: keine Aufträge, keine Überweisungen, keine Änderung von Daten bei der Bank. |
| BANK-02 | Muss | Jeder Adapter meldet seine Fähigkeiten (Bestand, Einstand, Kasse, Umsätze) und seine Anmeldeart (keine, PIN mit TAN, …). UI und portfolio richten sich danach. |
| BANK-03 | Muss | Alle Adapter liefern dasselbe normierte Ergebnis (`HoldingsStatementV1`). portfolio kennt keine Bank. |
| BANK-04 | Muss | PIN und TAN werden **nie gespeichert**: nicht in der Datenbank, nicht im Stream, nicht in Logs oder Traces. Sie leben nur im Speicher des Abrufs. |
| BANK-05 | Muss | Der FinTS-Adapter schickt nur Geschäftsvorfälle aus einer festen Erlaubnisliste. Jeder andere Vorfall bricht vor dem Senden ab. |
| BANK-06 | Muss | Ein Abruf startet nur durch den Nutzer im UI. Die DKB verlangt bei jedem Abruf eine Freigabe in der App, ein Abruf im Wochenlauf ist nicht möglich. |
| BANK-07 | Muss | Der Abruf zeigt seinen Fortschritt live: verbinden, Freigabe in der App nötig, TAN eingeben, abrufen, fertig, Fehler. Nach 5 Minuten ohne Freigabe bricht er ab. |
| BANK-08 | Muss | Eine Bankverbindung gehört einem Nutzer. Sie lässt sich mit einem oder mehreren seiner Depots verknüpfen (je Depotkonto ein Depot). |
| BANK-09 | Muss | Datei-Adapter ohne Anmeldung für fremde Formate, zuerst der CSV-Export von Portfolio Performance. Das eigene CSV-Format gehört zu portfolio (DEP-05). |
| BANK-10 | Muss | DKB über FinTS 3.0: Depotkonten (HKSPA), Bestand (HKWPD), Kasse des Verrechnungskontos (HKSAL). Einstand je Posten aus MT535 mit eigenem Parser. |
| BANK-11 | Soll | Depotumsätze (HKWDU), wenn die Bank sie in ihren Parametern anbietet. Sie sind kein Teil der ersten Stufe, siehe DEP-12. |
| BANK-12 | Soll | Weitere Banken mit FinTS über denselben Adapter mit eigenem Bankprofil (Adresse, BLZ, TAN-Verfahren, Eigenheiten). |
| BANK-13 | Kann | Weitere Schnittstellen über neue Adapter, z. B. Depotauszug als PDF. Jede neue Quelle braucht eine Prüfung von Nutzungsbedingungen und Wartungsrisiko. |
| BANK-14 | Muss | Keine automatische Wiederholung bei Anmeldung und PIN. Das ist eine bewusste Ausnahme von „Jeder externe Call hat Retry+Fallback“ (CLAUDE.md): Wiederholte Fehlversuche sperren den Zugang bei der Bank. Je Verbindung läuft höchstens ein Abruf, ein zweiter ergibt 409. |

## Ausgeschlossen

Begründung in der [Recherche](../../research/2026-11-depot-datenquellen-und-bankzugang.md#dkb-zugangswege):

- **Scraping der Banking-Seite** (z. B. dkb-robo): Die DKB schützt den Login seit 11/2025 mit
  Captcha und Bot-Erkennung. Ein Adapter müsste das umgehen.
- **PSD2/XS2A:** deckt keine Depots ab und verlangt eine BaFin-Erlaubnis.
- **Aggregatoren** (finAPI u. a.): ab 60–200 EUR im Monat, die Freigabe je Abruf bleibt.

## Der Port

Der Port liegt in `va_depot_gateway.application.ports`, die Adapter unter `adapters/`, wie bei
market-data.

```python
class DepotSource(Protocol):
    """Liest Depotbestände aus einer Quelle. Hat bewusst keine schreibenden Methoden."""

    info: SourceInfoV1  # id ("dkb-fints", "file-portfolio-performance", ...), Name, Fähigkeiten, Anmeldeart

    def start(self, handle: SyncHandle, request: SyncRequest) -> SyncStep: ...
    def resume(self, handle: SyncHandle, answer: ChallengeAnswer | None) -> SyncStep: ...
    def cancel(self, handle: SyncHandle) -> None: ...


SyncStep = Challenge | HoldingsResult | SyncFailed
```

Umgesetzt in D8.1 (`va_depot_gateway.application.ports`, `SourceInfoV1` in `va_contracts.bank`).
Den `SyncHandle` (ID des Abrufs, Verbindung) vergibt `SyncRunner`
(`va_depot_gateway.application.syncs`) schon beim Start, damit der Adapter seinen Dialog daran
erkennt. PIN und TAN stecken in `Secret` (`va_depot_gateway.domain.secrets`): Es zeigt sich nur
als `***` und lässt sich weder kopieren noch speichern.

- `SyncRequest`: Verbindung (Anmeldename, gespeicherter Zustand), PIN nur bei Bedarf, bei
  Datei-Adaptern der Inhalt.
- `Challenge`: Art (`decoupled` „in der App freigeben“, `tan` mit Text oder Bild für chipTAN QR),
  Hinweistext der Bank, Frist.
- `HoldingsResult`: die Konten mit ihren Beständen (`HoldingsStatementV1`) und der neue Zustand
  der Verbindung (bei FinTS System-ID, Bankparameter, TAN-Verfahren).
- `SyncFailed`: Grund (`auth`, `sca_timeout`, `unsupported`, `bank_error`, `parse_error`), Text
  ohne Geheimnisse.

Der Ablauf ist eine kleine Zustandsmaschine. Ein Datei-Adapter liefert beim ersten Schritt sofort
`HoldingsResult`. Der FinTS-Adapter liefert erst eine `Challenge` und nach der Freigabe das
Ergebnis.

```
gestartet → verbinden → Freigabe nötig ⇄ (warten auf App / TAN) → abrufen → fertig
                └────────────┴───────────────────────────────────────┴──→ fehlgeschlagen
```

## Normiertes Ergebnis

`HoldingsStatementV1` in `va-contracts`:

| Feld | Inhalt |
|---|---|
| `source` | Adapter-ID, z. B. `dkb-fints` |
| `account_ref` | Depotnummer, im UI und in Logs nur maskiert (`…4711`) |
| `as_of` | Stand laut Bank |
| `holdings[]` | isin, wkn, name, quantity (Decimal), unit (`pieces`/`nominal`), price, price_currency, price_date, market_value, market_value_currency, cost_basis (optional), lots[] (optional: Kaufdatum, Kaufkurs, Menge) |
| `cash[]` | Konto (maskiert), currency, amount |
| `warnings[]` | z. B. „Einstand für 2 Posten nicht lesbar“ |
| `rejected[]` | abgelehnte Zeilen der Quelle mit kurzem Grund |
| `bond_nominal_per_piece` | optional: Die Quelle führt Anleihen in Stück zu diesem Nennwert mit Kurs in Prozent (Portfolio Performance: 100), portfolio rechnet um |

Umgesetzt in D8.1, `bond_nominal_per_piece` seit D8.2 mit dem Datei-Adapter für Portfolio
Performance (`va_depot_gateway.adapters.files`).

## Ablauf eines Abrufs

```
UI ─ POST /api/v1/bank/connections/{id}/syncs {pin} ─► web-api (Besitz prüfen, Rate-Limit)
web-api ─ rpc.va.bank.sync.start {sync_id, user_id, connection_id, pin} ─► depot-gateway
depot-gateway: Zustand laden, Adapter starten (Hintergrund-Aufgabe), sofort antworten
depot-gateway ─ live.va.bank.sync.progressed {user_id, sync} ─► web-api ─WS user:<id>─► Browser
              „Bitte in der DKB-App freigeben“            (bei chipTAN: UI ─ POST …/syncs/{id}/tan ─► rpc.va.bank.sync.answer)
depot-gateway: Bestand abrufen, normieren, Zustand speichern, PIN verwerfen
depot-gateway ─ priv.va.bank.holdings.fetched {sync_id, user_id, connection_id, accounts[]} ─► portfolio
portfolio: je verknüpftem Depot ein neuer Depotstand (Herkunft bank), Analyse
portfolio ─ va.portfolio.depot.changed ─► web-api ─WS─► Browser
```

- **Die PIN** geht nur über Request/Reply (Core-NATS, nicht gespeichert), nie über JetStream.
  NATS verlangt dafür eine Anmeldung je Dienst: Nur das web-api darf `rpc.va.bank.>` senden, nur
  depot-gateway darf es empfangen ([nutzer.md](nutzer.md#sicherheitsregeln), Regel 11).
- **Eine Instanz:** depot-gateway läuft genau einmal, ohne Queue-Gruppe. Offene Dialoge mit der
  Bank liegen in seinem Speicher, `answer`, `cancel` und `status` erreichen so immer den richtigen
  Dialog. Nach einem Neustart sind offene Abrufe verloren, der Nutzer startet neu.
- **Der Bestand** enthält Mengen und Werte. Er geht über den Stream `VA_PRIVATE` (nur im Speicher,
  24 h, Präfix `priv.va.`), nicht über `VA_EVENTS` mit 30 Tagen im Backup-Ordner
  ([README](README.md#events-im-überblick)).
- **Fortschritt** ist flüchtig (`live.va.`). Geht eine Meldung verloren, fragt das UI per REST
  nach (`GET /api/v1/bank/syncs/{id}`).
- **Fehlt portfolio** beim Abruf, verarbeitet es das Event später. Sein Consumer verwirft es erst
  nach 24 h, nicht schon nach `RUN_TIMEOUT_MINUTES` wie die Run-Kette
  ([README](README.md#änderungen-an-der-plattform)). Startet NATS neu, ist der Stream im Speicher
  leer, und der Nutzer wiederholt den Abruf.
- **Ohne Outbox:** depot-gateway veröffentlicht `holdings.fetched` direkt, nicht über
  `bank.outbox`. Sonst lägen die Bestände dauerhaft im Schema `bank`. Scheitert das Senden, ist
  der Abruf fehlgeschlagen, und der Nutzer wiederholt ihn.

## Nur lesen: wie es durchgesetzt wird

Die DKB bietet keinen lesenden Zugang an. Mit PIN und Freigabe ließen sich technisch auch Aufträge
erteilen. Deshalb setzt das System die Grenze selbst, in mehreren Schichten:

1. **Port:** `DepotSource` hat keine schreibende Methode. portfolio und web-api können nichts
   anderes anfordern.
2. **Erlaubnisliste im FinTS-Adapter:** Der Adapter ersetzt den HTTP-Weg von python-fints
   (`GuardedConnection`). Erlaubt sind nur Dialog- und Sicherheitsvorfälle (HKIDN, HKVVB, HKSYN,
   HKTAN, HKEND) und die lesenden Vorfälle HKSPA, HKWPD, HKSAL, später HKWDU. Jeder andere
   Vorfall wirft vor dem Senden, auch einer, der in einem anderen steckt.
3. **Import-Grenze:** Nur das Modul `va_depot_gateway.adapters.fints` darf `fints` importieren
   (import-linter, Vertrag „forbidden“).
4. **Tests:** Ein Test versucht die schreibenden Methoden von python-fints (z. B.
   `simple_sepa_transfer`) über den umhüllten Dialog und erwartet den Abbruch. Ein zweiter
   prüft, dass die Erlaubnisliste genau diese Vorfälle enthält.
5. **Keine gespeicherte PIN:** Ohne PIN kann niemand nachträglich einen Dialog öffnen.
6. **Bankseite:** Jeder Auftrag bräuchte eine eigene Freigabe in der DKB-App mit seinen Details.

## DKB

| Punkt | Wert |
|---|---|
| Schnittstelle | FinTS 3.0 PIN/TAN, `https://fints.dkb.de/fints`, BLZ 120 300 00 |
| Anmeldung | Anmeldename als Benutzerkennung, Kunden-ID leer, PIN je Abruf |
| Freigabe | DKB-App (entkoppelt, Verfahren 940) oder chipTAN manuell/QR; bei jedem Abruf |
| Bibliothek | python-fints 5.x (LGPL-3.0), Bestand über HKWPD wie `get_holdings`, aber mit der rohen Antwort; MT535 mit eigenem Parser für den Einstand |
| Produktnummer | eigene, kostenlose FinTS-Produktregistrierung als „Privatanwender-Software“, 10–15 Arbeitstage. Als `FINTS_PRODUCT_ID` in der `.env` (im Dienst `DEPOT_GATEWAY_FINTS_PRODUCT_ID`). Keine fremde Nummer nutzen. |
| Risiko | Umzug der Wertpapierabwicklung zu Upvest (Neukunden 2026, Bestandskunden 2027). Danach den Adapter erneut prüfen. Datei-Adapter bleiben als Rückfallweg. |

**Erster Schritt von D9 ist ein Spike** mit dem Konto des Users: Bankparameter auf HIWPDS und
HIWDUS prüfen, eine MT535-Antwort anonymisiert als Testdaten sichern. Dafür muss der User am
Gerät sein (PIN, Freigabe). Das Werkzeug dafür gibt es seit D9.5a
([unten](#stand-d95a-spike-werkzeug)), der Lauf kommt mit der Produktnummer (D9.5b).

## Dienst `depot-gateway`

- Eigener Service mit eigenem Container, Schema `bank` und Rolle `va_bank`. Er liest keine
  anderen Schemas. Er läuft **nicht** im Worker-Prozess (`python -m src.worker`): Der nutzt die
  Rolle `va_app`, und Bankcode und PIN lägen im Prozess der anderen Dienste.
- Warum nicht in portfolio: Bankbibliothek und Zugangsdaten sind vom Rest getrennt. Ein Fehler
  oder eine Lücke im Bankcode erreicht die Depots aller Nutzer nicht. Ein Wechsel der Bank betrifft
  nur diesen Dienst, so wie ein Wechsel des Datenanbieters nur market-data betrifft.
- Gespeichert wird nur, was ohne PIN nutzlos ist: Verbindung, Anmeldename, Zustand von
  python-fints. Der Zustand wird verschlüsselt (Fernet, Schlüssel `DEPOT_GATEWAY_STATE_KEY`, in
  der `.env` `BANK_STATE_KEY`; seit D9.2, `cryptography` besteht die J4125-Prüfung).

### Stand D8.3: Dienst ohne Datenbank

- Container `depot-gateway`, Image `va-depot-gateway`, Einstieg `python -m va_depot_gateway`
  (`va_platform.service.stateless_main`). Er hat weder Datenbank noch Stream oder Consumer und
  keinen Port, abhängig ist er nur von NATS. Schema `bank` und Rolle `va_bank` kommen mit D9.1
  ([unten](#stand-d91-bankverbindungen)).
- Er beantwortet zwei Anfragen (`va_depot_gateway.entrypoints.rpc.BankRpc`):

  | Subject | Inhalt |
  |---|---|
  | `rpc.va.bank.sources` | die Quellen mit Fähigkeiten (`SourceInfoV1`), in D8 nur Dateien |
  | `rpc.va.bank.file.parse` | Format (`source`) und Bytes der Datei (höchstens 640 KiB, ohne Nutzer und Dateiname) → `HoldingsStatementV1`; unbekanntes Format `not_found`, unlesbar `invalid` mit Grund, Fehler im Adapter `internal` mit festem Text |

- **Signatur:** NATS prüft die Antwortadresse einer Anfrage nicht, und ein Push-Consumer von
  JetStream kann an jedes Subject zustellen. Damit könnte ein Dienst eine Nachricht an
  `rpc.va.bank.…` schicken lassen, obwohl er `rpc.va.bank.>` nicht senden darf. Deshalb trägt
  jede Anfrage eine Signatur (`va_platform.signing.RpcKey`): HMAC-SHA256 mit `BANK_RPC_KEY` über
  Subject, Zeitpunkt, Nonce und Inhalt, höchstens 60 s alt, jede Nonce nur einmal. Ohne gültige
  Signatur antwortet depot-gateway nicht. Den Schlüssel haben nur depot-gateway und (seit
  D8.4) das web-api.
- **Log:** weder Inhalt noch abgelehnte Zeilen oder Warnungen (sie zitieren Zellen). Wirft ein
  Adapter, steht nur der Typ der Ausnahme im Log (BANK-04).
- **Queue-Gruppe:** Der Dienst nutzt sie wie die anderen. In D8 ist das gleich, er hat keinen
  Zustand; mit den Abrufen in D9 läuft er weiter genau einmal (unten, „Eine Instanz“).

### Stand D8.4: Import über den Port

```
UI ─ POST /depots/{id}/import/preview {content_base64, source} ─► web-api
web-api ─ rpc.va.bank.file.parse {source, Bytes} (signiert) ─► depot-gateway ─► HoldingsStatementV1
web-api ─ rpc.va.portfolio.holdings.statement.preview {user, depot, Bestand} ─► portfolio ─► Abgleich
UI ─ POST /depots/{id}/import (If-Match, dieselbe Datei) ─► … ─ …statement.import {…, SHA-256} ─► neuer Depotstand
```

- **web-api:** `GET /api/v1/bank/sources` (Router `api/bank.py`, nur mit echter Sitzung wie die
  Depots) listet die Quellen von depot-gateway, das eigene Format steht nicht darin.
  `…/import/preview` und `…/import` nehmen ein optionales `source`; ohne bleibt alles wie in D3.5
  und braucht depot-gateway nicht. Mit `source` liest `RemoteBank` die Datei (signiert mit
  `WEB_API_BANK_RPC_KEY`, in Compose aus `BANK_RPC_KEY`). Unbekanntes Format oder unlesbare Datei
  422 mit dem Grund des Adapters, Fehler im Adapter 502, ohne depot-gateway 503. Ohne NATS, ohne
  Schlüssel oder mit einem zu kurzen (Platzhalter) gibt es keinen Zugang; das web-api läuft
  trotzdem, das Log nennt nur die Variable.
- **Weitergabe an portfolio:** nur was es braucht (Position, ISIN, Menge, Einheit, Kurs, Einstand
  mit Währung, abgelehnte Zeilen, Warnungen, Stichtag, Nennwert je Stück, Anzahl der Konten der
  Kasse), ohne Namen, WKN, Marktwerte, Kursdatum, Kaufposten, Depot- und Kontonummern und
  Guthaben. Beim Übernehmen dazu der SHA-256 der Datei
  (`source_ref` wie beim eigenen Format).
- **portfolio** (`va_portfolio.domain.statement`): gleicht ab wie eine Datei im eigenen Format,
  `ImportPreviewV1` trägt dazu `as_of` und `warnings`. Eine Position derselben ISIN zum zweiten
  Mal ist nicht erkannt, ein Bestand ohne jede Zeile ist ein Fehler. Die Notiz der bisherigen
  Position bleibt, die Kasse auch (hat die Quelle eine, sagt das eine Warnung). Eine
  Beobachtungsliste übernimmt keinen Bestand.
- **Anleihen in Stück:** Ist die ISIN laut Stammdaten (ohne sie laut bisherigem Depotstand) eine
  Anleihe und führt die Quelle sie in Stück, rechnet portfolio mit `bond_nominal_per_piece` in
  Nennwert um, aber nur bei einem Kurs zwischen 5 und 250 (`PERCENT_PRICE`, Kurs in Prozent vom
  Nennwert). Sonst, ohne Kurs oder ohne Nennwert je Stück ist die Zeile nicht erkannt: Eine von
  Hand in Portfolio Performance angelegte Anleihe (Stück zu 1000 oder zu 1 Euro) ergäbe geraten
  einen falschen Depotwert. Ohne Stammdaten bleibt Stück, mit Warnung.
- **Einstand:** ohne Währung als EUR (Warnung), in fremder Währung nicht übernommen (Warnung):
  Ein Kurs von heute wäre für einen Kauf von damals falsch. Dann bleibt, wie ohne Einstand in
  der Quelle, der bisherige der Position (Warnung): Die Quelle löscht keinen Einstand, den der
  Nutzer eingetragen hat.

### Stand D8.5: Ansicht und Abnahme

- **UI** (`ImportPanel`, Bereich „Datei“ im Depot): Vor der Datei wählt man das Format, das eigene
  (`Eigenes Format (CSV)`) oder einen Datei-Adapter aus `GET /bank/sources` (nur `kind = file`
  mit `holdings`; Banken kommen in D9 über einen eigenen Weg). Ein Text je Format sagt, wo das
  Programm die Datei ausgibt (`FILE_FORMATS`, ohne Eintrag der Name des Adapters) und was
  übernommen wird, nach den Fähigkeiten (BANK-02): mit `cost_basis` ISIN, Bestand und Einstand,
  sonst ISIN und Bestand; Notizen und Kasse bleiben wie im Depot.
- Abgleich und Übernehmen schicken `source` mit, „Übernehmen“ dasselbe Format wie der Abgleich.
  Ein anderes Format verwirft den Abgleich. Der Abgleich zeigt dazu den Stand laut Datei
  (`as_of`) und die Anmerkungen (`warnings`), Text nur über Interpolation.
- Ist depot-gateway nicht erreichbar, bleibt das eigene Format mit einem Satz dazu. Fehler beim
  Lesen in fremdem Format: 422 mit dem Grund des Adapters, 502 „ließ sich in diesem Format nicht
  lesen“, 503 von depot-gateway „Andere Formate sind gerade nicht erreichbar“ (eine 503 von
  portfolio oder der Datenbank nicht, dann geht auch das eigene Format nicht). Archivierte Depots
  und Beobachtungslisten haben nur das eigene Format und fragen depot-gateway nicht; nach dem
  Wiederherstellen beginnt die Wahl beim eigenen Format.
- Texte in `depots/controls.ts` (`OWN_FORMAT`, `FILE_FORMATS`, `IMPORT_TEXT`), Begriffe
  „Dateiformat“ und „Stand laut Datei“ in der Glossar-Gruppe „Depots“.
- **Abnahme:** `frontend/e2e/depots.spec.ts` importiert im Wegwerf-Stack eine synthetische
  Vermögensaufstellung (wie die Proben von D8.2) über depot-gateway: Abgleich mit zwei neuen
  Positionen, Stichtag und Anmerkung zum Einstand, axe hell und dunkel, Übernehmen, Depotstand 1
  mit Herkunft `import`, Menge und Einstand aus der Datei, die Notiz aus PP nicht.

### Stand D9.1: Bankverbindungen

- **Datenbank:** Schema `bank` (Migration 0041), Rolle `va_bank` nur dort (lesen und anfügen,
  `VA_BANK_PASSWORD`), keine andere Rolle sieht es. Laufrahmen `va_platform.service.rpc_main`:
  mit Datenbank, ohne Stream und Consumer. Compose gibt depot-gateway `DATABASE_URL` mit
  `va_bank` und lässt ihn nach `migrate` starten. Die Modelle
  (`va_depot_gateway.adapters.postgres.models`) stehen nicht im App-Image; die Migration
  schreibt die Tabellen selbst, `migrations/env.py` nimmt `bank` aus `alembic check`, und
  `tests/db/depot_gateway/test_models.py` vergleicht Modelle und migrierte Datenbank.
- **Verbindung:** Quelle (nur eine Bank aus `bank.sources`, kein Datei-Adapter), Anmeldename
  (`LoginName`, 1 bis 64 Zeichen ohne Steuerzeichen und ohne Leerraum am Rand) und Name. Je Nutzer
  höchstens 20 aktive (`MAX_ACTIVE`), ein Anmeldename je Bank nur einmal aktiv (ohne
  Groß-/Kleinschreibung). Beenden ist endgültig und lässt sich wiederholen; danach kein
  Umbenennen mehr (`archived`, im web-api 409), ein gespeicherter Zustand der Bank-Sitzung gilt
  nicht mehr (neue leere Zeile in `connection_state`). Die Prüfungen laufen unter einer
  Transaktionssperre je Nutzer bzw. je Verbindung.
- **RPCs** (`ConnectionRpc`, signiert wie D8.3, je Nutzer): `bank.connections.list`, `.create`,
  `.rename`, `.end`, `.accounts`, `.export`. depot-gateway prüft den Besitz selbst, eine fremde
  Verbindung ist `not_found` wie eine unbekannte. Eine Ausnahme im Speicher ergibt `internal` mit
  festem Text, im Log nur ihr Typ (kein Anmeldename).
- **web-api** (`api/bank.py`, echte Sitzung): `GET`/`POST /bank/connections`,
  `PUT …/{id}`, `POST …/{id}/end`, `GET …/{id}/accounts` (Konten nur maskiert). Fremd oder
  unbekannt 404, Doppelung und beendet 409, keine angebotene Bank oder zu viele 422,
  depot-gateway nicht erreichbar 503, Fehler dort 502. Eine 422 unter `/bank/` wiederholt die
  Eingabe nicht (wie bei Passwörtern). Eine PIN nimmt keiner dieser Endpunkte an.
- **Export und Löschen:** `/me/export` enthält `bank_connections` mit allen Namen, Status und
  Konten (kein Zustand, keine Kontonummer; ein Fehler dort ist 502, kein halber Export; ohne
  `WEB_API_BANK_RPC_KEY` ist depot-gateway nicht eingerichtet und die Liste leer, wie die Depots
  ohne portfolio). Seit D10.3 kommt er in Seiten (`paged`, `after`, `next`), weil er mit jedem
  Abruf wächst. Das Löschkommando ruft die SQL-Funktion `bank.erase_user` auf: `src.erase_user` darf
  `va_depot_gateway` nicht importieren. Ausführen darf sie nur der Besitzer der Tabellen.
- **Konten** (`account`) entstehen erst mit dem Abruf (D9.3). Die Datenbank nimmt nur einen
  HMAC-SHA256 als Schlüssel und höchstens vier Zeichen der Nummer an.

### Stand D9.2: FinTS-Adapter ohne Bank

- **Adapter:** `va_depot_gateway.adapters.fints.FintsDepotSource` hinter dem Port `DepotSource`,
  Quelle `dkb-fints` (Bestand und Einstand, Anmeldung PIN/TAN). depot-gateway bietet ihn nur an,
  wenn Produktnummer und Schlüssel gesetzt sind (`DEPOT_GATEWAY_FINTS_PRODUCT_ID`,
  `DEPOT_GATEWAY_STATE_KEY`, in der `.env` `FINTS_PRODUCT_ID` und `BANK_STATE_KEY`). Sonst
  nennt `bank.sources` nur Dateien, und eine Bankverbindung lässt sich nicht anlegen. Einen
  Abruf startet noch niemand: Die RPCs dafür kommen mit D9.3.
- **Ablauf eines Abrufs:**
  1. `start` mit Anmeldename und PIN holt Bankparameter und TAN-Verfahren in einem
     Vorgespräch (eigener Dialog). Eine System-ID vergibt die Bank nur beim ersten Kontakt;
     danach kommt sie aus dem Zustand.
  2. Die Wahl des Verfahrens: entkoppelt (Freigabe in der App) vor jedem anderen
     Zwei-Schritt-Verfahren. Nie gewählt werden das Ein-Schritt-Verfahren 999, optisches chipTAN
     (den Flackercode kann der Abruf nicht zeigen) und ein Verfahren, das den Namen eines
     TAN-Mediums verlangt (dessen Abfrage HKTAB ist gesperrt). Bleibt keines, ist der Abruf
     `unsupported`. Ob die DKB für ihre App ein Medium verlangt, zeigt der Spike in D9.5; dann
     käme HKTAB (nur lesend) auf die Liste.
  3. Dann folgt der eigentliche Dialog mit der ersten Freigabe. `Challenge` ist entkoppelt mit
     der Frist der Bank in Europe/Berlin, oder chipTAN mit Text und, falls die Bank eines
     schickt, Bild. Jede neue Freigabe hat eine neue Nummer (`Challenge.number`), damit der
     `SyncRunner` ihre Frist neu startet; „noch nicht freigegeben“ (3956) wiederholt dieselbe.
  4. Die Depots kommen aus den Kontodaten der Bank (UPD): Kontoart 30 bis 39 (Wertpapierdepot)
     oder 60 bis 69 (Fondsdepot) mit HKWPD (nennt das Konto keine Geschäftsvorfälle, genügt die
     Kontoart). Girokonten und Kreditkarten (50 bis 59) bleiben außen vor. Je Depot folgt HKWPD in
     Version 5 oder 6, mit Aufsetzpunkten und, wenn die Bank sie verlangt, einer weiteren
     Freigabe. Daraus entsteht je Depot ein `HoldingsStatementV1`, die Depotnummer nur maskiert.
     Antwortet die Bank mit „keine Einträge“ (3010) ohne Aufstellung, ist das Depot leer.
  5. `resume` schickt die TAN, beim entkoppelten Verfahren fragt es nach. Bei chipTAN ohne TAN
     sendet es nichts und nennt dieselbe Freigabe noch einmal.
  6. `cancel` beendet den Dialog mit HKEND. Arbeitet gerade ein Schritt, prüft er den Abbruch
     vor jedem Dialog, vor jedem Depot und vor seiner Antwort und schließt selbst. Kommt der
     Abbruch danach, bleibt der Abruf eingetragen, bis das zweite `cancel` des `SyncRunner` ihn
     schließt. Ein Abbruch vor dem Start wird gemerkt.
- **Nur lesen:** `GuardedConnection` ersetzt das Senden von python-fints und prüft vor jedem
  Senden alle Segmente, auch verschachtelte, gegen `ALLOWED_SEGMENTS` (dazu die Hülle HNHBK,
  HNHBS, HNVSK, HNVSD, HNSHK, HNSHA). Ein anderes wirft `ForbiddenSegment`, ohne dass etwas das
  Netz erreicht. HKTAB (TAN-Medien) gehört nicht dazu. Zeitlimit: 10 s für die Verbindung, 120 s für die Antwort. Einer Umleitung
  folgt sie nicht, denn die PIN steht im Körper der Anfrage.
- **MT535** (`va_depot_gateway.domain.mt535.parse_mt535`, reine Funktion):
  - Gelesen werden Stichtag, Depot (maskiert), ISIN, WKN, Name, Menge in Stück oder Nennwert,
    Kurs (in Prozent ohne Währung), Kursdatum, Marktwert und Einstand.
  - Der Einstand steht im Format der Deutschen Kreditwirtschaft in `:70E::HOLD//`. Mit Kaufdatum
    (DKB, python-fints #195) oder mehreren Einständen gibt es Kaufposten, sonst ist er der
    Durchschnittskurs.
  - Dasselbe Wertpapier in zwei Lagerstellen wird zusammengezählt, mit Warnung.
  - Eine Position ohne gültige ISIN oder lesbaren Bestand wird mit ihrer Zeile abgelehnt.
    Unlesbare Werte bleiben leer, mit Warnung.
  - Warnungen zitieren nichts aus der Aufstellung.
  - Höchstens 1000 Positionen.
- **Fehler** werden zu `SyncFailed`, ohne Geheimnisse und ohne Wiederholung. Die PIN geht je
  Abruf zweimal hinaus (Vorgespräch und Dialog), nach einer Ablehnung nie wieder (BANK-14).
  Jeder Fehlercode der Bank (9xxx) im Dialog beendet den Abruf. Im Vorgespräch duldet
  python-fints Fehler, etwa beim Dialogende; dort beenden ihn die bekannten Codes der Anmeldung
  und jeder 9xxx, der auf HKIDN oder die Signatur antwortet, auch einer, den python-fints nicht
  kennt:

  | Fehler | Grund |
  |---|---|
  | PIN falsch oder gesperrt (9340, 9910, 9930, 9931, 9942, 3938), TAN falsch (9941) | `auth` |
  | kein passendes Verfahren, kein Depot, verbotener Vorfall | `unsupported` |
  | Netz, HTTP, Umleitung, andere Fehler der Bank, Abbruch | `bank_error` |
  | MT535 unlesbar | `parse_error` |

  `sca_timeout` setzt der `SyncRunner` (D8.1, fünf Minuten ohne Freigabe).
- **Zustand:**
  - Inhalt: `deconstruct(including_private=False)`, also System-ID, Bankparameter und gewähltes
    Verfahren. Er enthält weder PIN noch Kontodaten.
  - Verschlüsselt mit `va_depot_gateway.adapters.state.StateCipher` (Fernet) als
    `<key_id>.<Token>`. Die `key_id` ist ein HMAC des Schlüssels und verrät ihn nicht.
  - Mit einem anderen Schlüssel, verändert oder kaputt beginnt der Abruf ohne Zustand, und die
    Bank vergibt eine neue System-ID.
  - Gespeichert wird er mit D9.3 (`connection_state`).
- **Geheimnisse:**
  - PIN und TAN gibt es nur als `Secret`. Sie stehen nie im Zustand, im Log oder in `repr`.
  - Der Logger `fints` steht auf CRITICAL, denn python-fints schreibt sonst Texte der Bank und
    bei DEBUG ganze Nachrichten. Seine Warnungen (`warnings`, sie zitieren Teile unlesbarer
    Antworten) bleiben ebenso still.
  - Das Log einer Ausnahme enthält nur ihren Typ und die Rückmeldecodes der Bank.
- **J4125:** python-fints, cryptography und requests stehen nicht im App-Image. Das Image von
  depot-gateway hat deshalb eine eigene Stufe `j4125-check-depot-gateway`, die
  `make check-j4125` und die CI bauen und starten. Das Skript
  `docker/j4125-check/check_depot_gateway.py` prüft per CPUID, dass AVX fehlt, lädt alle nativen
  Erweiterungen und rechnet dann mit Fernet, einer FinTS-Nachricht und MT535.
- **Tests:** python-fints spricht mit einer nachgebildeten Bank
  (`services/depot-gateway/tests/conftest.py`: `FakeBank` statt `requests.Session`). Abgedeckt
  sind Bankparameter und Kontodaten, entkoppelt und chipTAN, Aufsetzpunkte, mehrere Depots und
  Fehlercodes. Für MT535 gibt es synthetische Proben. Nichts davon geht ins Netz.

### Stand D9.3a: Abruf in depot-gateway und web-api

- **Abruf:** `va_depot_gateway.application.bank_syncs.BankSyncs` um den `SyncRunner` prüft
  Besitz, Status und Quelle, vergibt die `sync_id` (32 Hex-Zeichen) und legt `sync_run` an. Das
  geschieht unter der Sperre der Verbindung: nach dem Beenden keiner mehr, höchstens drei je
  Stunde, jeder Start zählt. Dann startet der Adapter mit dem gespeicherten Zustand. Seine
  Schritte laufen in einem Pool (`SYNC_WORKERS`, 4), die RPCs antworten sofort. Jeder Zustand
  kommt als Zeile in `sync_event` (nur Zustand, Grund und Zeit, kein Text) und als
  `live.va.bank.sync.progressed` an das web-api.
- **Freigabe in der App:** Erlaubt die Bank das Nachfragen (`automated_polling_allowed`), fragt
  depot-gateway im Takt der Bank nach (zuerst nach `wait_before_first_poll`, dann alle
  `wait_before_next_poll`, je 1 bis 60 s, sonst 3 s), bis die Frist des `SyncRunner` abläuft
  (5 Minuten ab der Freigabe, auch wenn sich ihr Takt ändert). Sonst bestätigt der Nutzer die
  Freigabe (`POST …/tan` ohne TAN). Mehr als `decoupled_max_poll_number` Statusabfragen je
  Freigabe schickt der Adapter nie: Die letzte bleibt dem Nutzer (`polling` ist dann `false`),
  eine weitere beendet den Abruf (`sca_timeout`).
- **Ergebnis:**
  - `BankSyncs` prüft den Bestand: 1 bis 20 Depots, zu jedem eine Nummer.
  - Zustand und Konten speichert `save_result` in einer Transaktion. Der Schlüssel eines Kontos
    ist ein HMAC-SHA256 der Depotnummer mit einem aus `DEPOT_GATEWAY_STATE_KEY` abgeleiteten
    Schlüssel (`StateCipher.account_keys`). Ein bekanntes Konto bleibt, wie es ist.
  - Dann geht `priv.va.bank.holdings.fetched` nach `VA_PRIVATE`, ohne Outbox: je Depotkonto
    seine `account_id` und der Bestand mit maskierter Nummer. portfolio liest ihn seit D9.3b
    über den Consumer `portfolio-bank` und macht je verknüpftem aktivem Depot einen Depotstand
    mit Herkunft `bank` daraus (siehe unten).
  - Scheitert Speichern oder Senden, ist der Abruf `failed` (`bank_error`). Ein Abbruch während
    der Lieferung wartet sie ab und kommt zu spät, der Abruf endet mit `done` (so antwortet
    auch der Abbruch). Die Frist für einen hängenden Adapter (`CALL_TIMEOUT`) beendet ihn
    während der Lieferung nicht. Nach dem Beenden der Verbindung speichert er nichts mehr.
  - Entschieden am 07.12.2026: Das Guthaben des Verrechnungskontos zählt nur mit einem
    Schalter je Verknüpfung (standardmäßig aus) als Kasse, den Saldo holt depot-gateway nur
    dafür. Umgesetzt mit D9.3c ([unten](#datenmodell-schema-bank)).
- **RPCs:** `bank.sync.start` (mit PIN), `.answer` (TAN oder keine), `.cancel` und `.status`
  (`SyncRpc`, signiert, je Nutzer). Die Fehlercodes:
  - `not_found`: fremd oder unbekannt
  - `archived`: Verbindung beendet
  - `conflict`: läuft schon oder wartet auf nichts
  - `rate_limited`: mehr als drei je Stunde
  - `invalid`: Bank nicht angeboten
  - `internal`: fester Text, im Log nur der Typ

  Nach dem Ende vergisst depot-gateway einen Abruf, `status` ist dann `not_found`. Der Export
  behält ihn.
- **NATS:** Der Nutzer `depot-gateway` sendet nur `priv.va.bank.holdings.fetched` (dazu
  `STREAM.INFO` und `STREAM.CREATE` von `VA_PRIVATE`, der Bus prüft den Stream beim Start) und
  `live.va.bank.sync.progressed`. Lesen darf er dort nichts. Auf der NAS braucht das einen
  Neustart von `nats` ([Betrieb](../betrieb-synology.md#update)).
- **web-api:** `POST /bank/connections/{id}/syncs` (202), `GET /bank/syncs/{id}`,
  `POST …/tan` und `POST …/cancel` über `RemoteBank`. Fremd ist 404, dazu 409, 429, 422, 502 und
  503. Der Fortschritt geht an `user:<id>`, ohne das Bild einer Freigabe. `/me/export` enthält
  die Abrufe (`syncs`).
- **Nur über HTTPS:** Das web-api sieht das Schema der Anfrage nicht, hinter dem Reverse-Proxy
  von DSM meldet nginx `http`. Es nimmt deshalb `WEB_API_COOKIE_SECURE`: Dann schickt der Browser
  das Sitzungs-Cookie nur über HTTPS. Ohne den Schalter startet ein Abruf nur bei der Testbank,
  bei einer anderen Bank ist er 403.
- **Testbank:** `va_depot_gateway.adapters.fake.FakeBankSource`, Quelle `fake-bank`, nur mit
  `DEPOT_GATEWAY_FAKE_BANK=true` und Schlüssel. Den Schalter setzt seit D9.4a nur der
  Wegwerf-Stack (`docker-compose.e2e.yml`, Schlüssel `BANK_STATE_KEY` in `docker/e2e.env`), nie
  `docker-compose.yml` oder der lokale Stack; ein Test prüft das. PIN und TAN stehen im Code. Die Endung des Anmeldenamens wählt den Weg: `-tan` ist
  chipTAN mit TAN, `-manual` die App ohne Nachfragen, sonst die App mit Nachfragen. Sie liefert
  zwei Depots mit drei Positionen.
- **Löschen:** `bank.erase_user` (von Migration 0042 neu angelegt) löscht auch `sync_event` und
  `sync_run`.
- **Geheimnisse:** `tests/db/depot_gateway/test_sync_nats.py` führt einen Abruf mit TAN durch den
  echten Dienst, über NATS und Postgres. Danach sucht der Test PIN, TAN und Depotnummer in
  Datenbank, Stream, Fortschritt, Antworten und Log, den Anmeldenamen im Log. Spans tragen nur
  Typ und ID eines Events, keine Inhalte.

### Stand D9.4a: Bankverbindungen und Abruf im UI

- **Seite** `/bank` („Banken“ in der Leiste, nur mit echter Sitzung, `ownerGuard`,
  `frontend/src/app/bank/`): je Verbindung eine Karte mit Name, Bank, Anmeldename, Status und den
  Konten (`BankAccounts`, `GET …/{id}/accounts`, nur maskiert, Art Depotkonto oder
  Verrechnungskonto). Anlegen und Umbenennen im `ConnectionDialog` (nur Quellen mit `kind`
  `bank`), Beenden mit Rückfrage. Ohne angebotene Bank ist „Neue Verbindung“ aus. Auf der Seite,
  in jeder Karte und im Abruf steht „Nur lesender Zugriff. Dieses System kann keine Aufträge
  erteilen.“
- **Abruf** im `SyncDialog` je Verbindung. Die PIN steht in einem Passwortfeld mit
  `autocomplete="off"`, nur in einem sicheren Kontext (HTTPS oder localhost). Der Dialog liest
  sie beim Abschicken aus dem Feld, leert es sofort und hält sie in keinem Signal. Danach zeigt
  er den Stand: verbinden, Freigabe in der App mit Countdown (die Frist der Bank, höchstens fünf
  Minuten ab der ersten Anzeige, `SCA_TIMEOUT`), ohne Nachfragen der Knopf „Freigegeben“, bei
  chipTAN Text, Bild und TAN-Feld (ebenso geleert); auf dieselbe Freigabe antwortet er nur
  einmal. Am Ende stehen die Konten des Abrufs oder der Grund. Solange der Abruf läuft, schließt
  nur „Abbrechen“ den Dialog, antwortet der Server nicht, auch „Schließen“; Escape und ein Klick
  daneben geben danach den Stand zurück wie „Schließen“. Verschwindet der Dialog mitten im Abruf
  (Navigation), bricht er ihn ab; endet die Sitzung (401), schließt er sich. Den Stand holt er
  alle zwei Sekunden (`GET /bank/syncs/{id}`); meldet der WebSocket `bank.sync.progressed`,
  sofort.
- **WebSocket:** Der `AuthStore` gibt dem `RealtimeService` mit Sitzung das Topic `user:<id>`
  (ändert es sich, verbindet er neu), nur mit Sitzungspflicht: Ohne sie ist der WebSocket
  `LAN_USER`, ein `user:<id>` wäre fremd und der Server lehnte das ganze Abo ab. Der `LiveStore` merkt sich je Abruf Zustand und Zeitpunkt
  (`bankSyncs`).
- **E2E** (`frontend/e2e/bank.spec.ts`): Verbindung zur Testbank anlegen, mit PIN abrufen,
  Freigabe abwarten, die drei Konten maskiert sehen; axe hell und dunkel auf der Seite und im
  Dialog; die PIN steht in keiner Antwort der API, keiner Nachricht des WebSockets und keiner
  Meldung der Konsole.

### Stand D9.4b: Verknüpfen und Abruf im Depot

Ohne Migration und ohne Änderung an der API; das UI nutzt `PUT /depots/{id}/bank-link` (D9.3b,
D9.3c) und den Verlauf des Depots.

- **Verknüpfen** auf der Seite `/bank`: Sie lädt alle Depots des Nutzers, auch archivierte (ein
  archiviertes Depot hält sein Konto). An jedem Depotkonto steht das verknüpfte Depot mit seiner
  Kasse, am Verrechnungskonto, wessen Kasse es ist. „Mit Depot verknüpfen“ öffnet den
  `LinkDialog`: ein aktives Depot ohne Verknüpfung (keine Beobachtungsliste), die Kasse vom
  Verrechnungskonto als Schalter, standardmäßig aus; bei mehreren Verrechnungskonten die Wahl,
  eines, das schon die Kasse eines anderen Depots ist, gar nicht. Ist das Konto schon verknüpft,
  ändert „Ändern“ nur die Kasse; ein anderes Depot erst nach „Lösen“ (mit Rückfrage), damit ein
  Fehler zwischen Lösen und Verknüpfen keine Lücke lässt. Eine beendete Verbindung verknüpft
  nicht neu, lösen geht; ein archiviertes Depot erst nach dem Wiederherstellen. Ohne portfolio
  zeigt die Seite die Konten ohne Verknüpfung und sagt es.
- **Im Depot** (nur mit Verknüpfung, nicht im Editor) der Bereich „Bank“: Verbindung, Bank,
  Depotkonto (maskiert), Kasse, der letzte Stand von der Bank und „Bestand von der Bank
  abrufen“. Kein Abruf bei einem archivierten Depot, einer beendeten oder fehlenden Verbindung
  und ohne depot-gateway; dann steht dort der Grund.
- **Abgleich:** Der Abruf aus dem Depot ist derselbe `SyncDialog` mit dem Depot. Vor dem Abruf
  liest er im Verlauf den letzten Depotstand (nicht den der Seite, die älter sein kann; ohne
  Antwort gilt der der Seite). Nach dem Abruf fragt er im selben Takt den Verlauf, bis höchstens
  20 Sekunden (`SYNC_ENVIRONMENT.takeoverMs`), nach einem neueren Stand von der Bank und zeigt
  dessen Abgleich zum vorigen (neu, geändert, entfallen, gleich). Kommt keiner, sagt er es:
  portfolio übernimmt einen Bestand nur, wenn es jede Zeile erkennt, und schrieb den Grund nur
  ins Log (offen aus D9.3b, seit D9.6 im Dialog, [unten](#stand-d96b-warum-kein-neuer-stand)).
  Antwortet der Verlauf nie (oder hängt eine Anfrage über die Frist hinaus), sagt er, dass die
  Depots nicht erreichbar sind. Nennt die Bank das verknüpfte
  Depotkonto nicht, wartet er nicht. Solange er wartet, schließt er nicht; danach lädt die Seite
  das Depot neu.
- **E2E** (`frontend/e2e/bank.spec.ts`): Verbindung und erster Abruf über die API, Verknüpfen mit
  Kasse im Browser, Abruf im Depot, Depotstand 1 „von der Bank“ mit SAP und Allianz und dem Saldo
  des Girokontos als Kasse; axe hell und dunkel im Dialog und im Depot; die PIN nirgends.

### Stand D9.6b: Warum kein neuer Stand

- **Dialog:** Der `SyncDialog` mit Depot fragt nach dem Abruf nicht mehr den Verlauf, sondern
  das Ergebnis genau dieses Abrufs (`GET /depots/{id}/bank-imports?sync_id=…&limit=1`, im Takt
  bis `takeoverMs`). Den letzten Depotstand vor dem Abruf braucht er nicht mehr. `saved` zeigt
  den neuen Depotstand mit dem Abgleich aus dem Verlauf (ohne Verlauf nur die Nummer),
  `rejected` „Nicht übernommen: n Zeilen nicht erkannt“ mit jeder Zeile und ihrem Grund (alle,
  die die Antwort nennt, dazu „… und n weitere“), `failed` die Meldung, `outdated` dass ein
  neuerer Abruf schon übernommen war; die Anmerkungen des Abgleichs darunter. Kein Ergebnis in
  der Frist: „Noch kein Ergebnis“ (kommt es später, zeigt es der Bereich „Bank“ nach dem
  Neuladen der Seite), sonst wie bisher „nicht erreichbar“.
- **Im Depot:** Der Bereich „Bank“ nennt den letzten Abruf (`limit=1`) mit Ergebnis und Datum
  (Begriff „Letzter Abruf“ im Glossar). Wurde er nicht übernommen, darunter derselbe Hinweis
  wie im Dialog, ab drei Zeilen eingeklappt (Knopf mit `aria-expanded`, ein neues Ergebnis
  wieder eingeklappt). Nur Abrufe seit der jetzigen Verknüpfung: Ein früherer galt vielleicht
  einem anderen Konto. Nach einem Abruf aus dem Bereich lädt er ihn neu. Antworten die Depots
  nicht, fehlt nur diese Zeile.
- Baustein `bank/bank-import.ts` (`BankImportResult`) für beide, Texte in `bank/controls.ts`
  (`IMPORT_OUTCOME`, `IMPORT_CONTROLS`), Schwelle `REJECTED_FOLD` in `depots/controls.ts`.
  Gründe und Meldungen können Text der Bank zitieren: nur als Text, nie als HTML.
- **E2E** (`frontend/e2e/bank.spec.ts`): Verbindung `…-rejected` und Verknüpfung über die API,
  Abruf im Depot; Dialog und Bereich „Bank“ nennen Zeile 3 mit „Position ohne ISIN (Testbank)“,
  kein Depotstand von der Bank; axe hell und dunkel im Dialog und im Depot.

### Stand D9.5a: Spike-Werkzeug

Ohne Migration und ohne Änderung an API, Events oder `nats.conf`. Das Werkzeug läuft im Terminal
des Users, nicht im Dienst, und speichert keinen Zustand. Getestet ist es gegen die nachgebildete
Bank aus D9.2; an der DKB lief es noch nicht (D9.5b).

**Aufruf** aus dem Repo, mit der `.venv` (depot-gateway steht in der Gruppe `dev`):

```powershell
.venv\Scripts\python -m va_depot_gateway.spike --out $HOME\dkb-spike
```

- `--out`: ein Verzeichnis, das es noch nicht gibt (sonst `~/dkb-spike-<Zeitpunkt>`). Es liegt
  bewusst außerhalb des Repos, damit nichts aus Versehen in einen Commit gerät. Das Werkzeug legt
  es vor dem Dialog an (lässt es sich nicht anlegen, geht nichts an die Bank) und entfernt es
  wieder, wenn es nichts schreibt.
- `--saldo`: auch prüfen, ob die Bank den Saldo der Girokonten liefert (HKSAL). Der Bericht nennt
  nur „geliefert“ und die Währung, nie den Betrag.
- Es fragt die Produktnummer verdeckt (oder nimmt `DEPOT_GATEWAY_FINTS_PRODUCT_ID`, leer zählt
  als nicht gesetzt), den
  Anmeldenamen und verdeckt die PIN. Eine Freigabe in der App bestätigt der User mit Enter, danach
  fragt das Werkzeug im Takt der Bank nach. Bei chipTAN legt es das Bild als temporäre Datei ab
  und löscht sie nach der TAN.
- Exit: 0 vollständig, 1 an der Bank gescheitert (Bericht geschrieben), 2 Eingabe oder
  Verzeichnis, 3 ein Original stünde in der Ausgabe (nichts geschrieben), 130 Strg+C (Dialog
  beendet, nichts geschrieben).
- Beträge in Texten der Bank kennt die Prüfung vor dem Schreiben nicht (sie stehen nirgends als
  Original); die Maske für Texte nimmt sie deshalb grob heraus.

**Ablauf** (`adapters.fints.probe`): derselbe Dialog wie ein Abruf, über dieselbe
`GuardedConnection` mit der Erlaubnisliste. Vorgespräch (Verfahren laut 3920), Dialog, erst nach
dessen Prüfung die Freigabe, Konten (HKSPA), je Depot aus den Kontodaten die Depotaufstellung
(HKWPD mit allen Teilen), auf Wunsch je Girokonto der Saldo, dann HKEND (auch nach Strg+C, selbst
während der Eröffnung). Die Nachfragen bei der Freigabe in der App folgen dem Takt der Bank wie im
Abruf, die letzte erlaubte bestätigt der User. Lehnt die Bank Anmeldung oder Freigabe ab oder
meldet sie bei der Eröffnung einen Fehler, endet der Spike; ein Fehler bei Konten, Depot oder
Saldo kostet nur diesen Schritt. Kein Retry.

**Ausgabe:**

| Datei | Inhalt |
|---|---|
| `bericht.md` | Ergebnis, Freigabeverfahren mit Takt der Nachfragen (HITANS) und ob der Adapter sie nutzen kann, TAN je Geschäftsvorfall (HIPINS), Konten laut Kontodaten und HKSPA, je Depot was der Parser aus D9.2 aus der echten Aufstellung liest (nur Anzahlen und Gründe) und welche Felder maskiert sind, der Saldo mit `--saldo`, die Rückmeldungen der Bank je Schritt |
| `bankparameter.txt` | die Bankparameter (HIBPA und alle HIxxxS), FinTS-Text in ISO-8859-1. Sie sind für alle Kunden der Bank gleich und bleiben unverändert. |
| `depot-<n>.mt535` | die Depotaufstellung als Probe für die Tests des Parsers, ISO-8859-1 mit den Zeilenenden der Bank |

**Anonymisierung** (`domain.anonymize`, fail-closed):

| Original | Platzhalter |
|---|---|
| Konto- und Depotnummer | laufende Nummer mit derselben Länge, je Konto dieselbe, auch mit oder ohne führende Nullen |
| IBAN | mit der BLZ und dem Platzhalter des Kontos, gültige Prüfsumme |
| ISIN | Ländercode, `ANON`, laufende Nummer, gültige Prüfziffer (eine ungültige bleibt ungültig) |
| WKN und andere Kennungen | `A` und laufende Nummer, dieselbe Länge |
| Namen von Wertpapieren, Inhabern, Kunden-ID | `WERTPAPIER n`, `NAME n`, `KUNDE n` |
| Mengen, Kurse, Beträge | Zufallszahl, gleiches Vorzeichen, gleiche Zahl an Nachkommastellen, null bleibt null |
| Texte der Bank | Namen, Kunden-ID und Anmeldename `#` (auch einzelne Teile, gleich welche Schreibweise), Wertpapiere, ISIN und WKN als ihre Platzhalter, Beträge (mit Trennzeichen, Nachkommastellen oder vor einer Währung) und Zahlen ab vier Ziffern `#`; kurze Zahlen für sich (Codes, Verfahren, Sekunden) bleiben |
| alles andere in der Depotaufstellung | Buchstaben `X`, Ziffern `9`, Zeichen und Länge bleiben, im Bericht gezählt |

Unverändert bleiben Daten, Währungen, Codes und Qualifier, die Struktur der Felder, Leerzeichen
am Rand und die Zeilenenden, damit der Parser die Probe liest wie das Original
(`tests/test_anonymize.py` prüft das). Wie der Parser liest die Anonymisierung jede Zeile ohne
Leerzeichen am Ende (`:35B:` auch ohne die am Anfang). Vor dem Schreiben sucht das Werkzeug jedes Original (Konten, IBAN, Namen,
Kunden-ID, ISIN, WKN, Anmeldename), die PIN und die Produktnummer in allen Dateien; findet es
eines, schreibt es nichts und nennt nur die Art.

**D9.5b:** Der User liest die Ausgabe, bevor er sie weitergibt. Der Bericht kommt nach
`docs/research/`, die Depotaufstellungen als Proben zu den Tests des Parsers. Was der Spike über
Verfahren, Kontoarten oder Felder zeigt, ändert den Adapter; danach die Abnahme mit einem Abruf
in der App.

### Datenmodell (Schema `bank`)

| Tabelle | Inhalt | Schreibweise |
|---|---|---|
| `connection` | id, owner_user_id, source (`dkb-fints`, …), login_name, created_at | anfügen |
| `connection_version` | connection_id, label, created_at | anfügen, gültig ist die jüngste Zeile |
| `connection_status` | connection_id, status (`active`/`ended`), at | anfügen |
| `connection_state` | connection_id, state (verschlüsselt), key_id, created_at | anfügen, gültig ist die jüngste Zeile |
| `account` | id, connection_id, account_key (HMAC-SHA256 der Konto- bzw. Depotnummer), masked (`…4711`), kind (`depot`/`cash`), first_seen_at | anfügen, eindeutig (connection_id, account_key) |
| `sync_run` (D9.3a) | id (32 Hex-Zeichen), connection_id, user_id, started_at | anfügen |
| `sync_event` (D9.3a) | sync_id, state, reason (nur bei `failed`), at; ohne Text | anfügen |
| `outbox`, `inbox` | wie in den anderen Schemas | wie dort |

Die Verknüpfung von Depotkonto und Depot liegt in portfolio (`portfolio.depot_link`: depot_id,
connection_id, account_id, cash_account_id, created_by, at; anfügen, seit D9.3b mit Migration
0043). Die maskierte Nummer ist dafür kein Schlüssel, sie kann bei zwei Konten gleich enden.
`cash_account_id` ist der Schalter für die Kasse: leer (Standard) heißt, die Kasse des Depots
bleibt, wie sie ist; sonst ersetzt das Guthaben dieses Verrechnungskontos sie bei jedem Abruf
(D9.3c).

**Umgesetzt mit D9.3b:**
- **Verknüpfen:** `PUT /api/v1/depots/{id}/bank-link` mit `connection_id` und `account_id`
  (beide leer: lösen). Das web-api prüft vorher bei depot-gateway Besitz und Status der
  Verbindung und dass das Konto ein Depotkonto dieser Verbindung ist. portfolio hält je
  Depotkonto höchstens ein Depot des Nutzers (auch ein archiviertes) und je Depot höchstens ein
  Depotkonto; eine Beobachtungsliste hat keins.
- **Depotstand:** Nach jedem Abruf wird für jedes verknüpfte aktive Depot ein Depotstand mit
  Herkunft `bank`, abgeglichen wie eine Datei (Notiz und bisheriger Einstand bleiben, wenn die
  Bank keinen nennt), mit dem Zeitpunkt des Abrufs (`as_of`). Die Kasse bleibt. Ein leeres
  Depot bei der Bank ergibt einen leeren Stand; mit abgelehnten Zeilen gibt es keinen.
- **HIN-D02:** Ist der jüngste Stand von der Bank älter als `d02_bank_days` (30 Tage), meldet
  das Depot „Bankstand alt“; ohne Abruf seit dem Verknüpfen zählt der Tag der Verknüpfung.

**Umgesetzt mit D9.3c (ohne Migration):**
- **Verrechnungskonten:** Der FinTS-Adapter nennt die Konten der Kontoart 1 bis 9 aus den
  Kontodaten der Bank (UPD). depot-gateway speichert sie als Konten der Art `cash` (Schlüssel
  wie bei den Depots, ein bekanntes Konto behält seine Art), ohne Saldo. Die Testbank hat ein
  Girokonto (`…6677`).
- **Schalter:** `cash_account_id` beim Verknüpfen, nur mit Depotkonto. Das web-api prüft bei
  depot-gateway, dass es ein Verrechnungskonto derselben Verbindung ist (sonst 422). portfolio
  hält je Verrechnungskonto höchstens ein Depot des Nutzers als Kasse (409, auch ein
  archiviertes), sonst zählte sein Saldo doppelt. Den Schalter im UI zeigt D9.4.
- **Saldo nur für eingeschaltete Konten:** Vor dem Start eines Abrufs fragt das web-api portfolio
  (`portfolio.depots.cash_accounts`: die Verrechnungskonten der Verbindung, die ein aktives Depot
  des Nutzers eingeschaltet hat, höchstens 20, die kleinsten IDs) und gibt sie mit
  `bank.sync.start` weiter (`cash_account_ids`). Ohne portfolio startet der Abruf ohne Kasse. depot-gateway
  prüft, dass jedes ein Verrechnungskonto dieser Verbindung ist (`invalid`, vor dem Anlegen,
  zählt also nicht gegen das Rate-Limit). Der Adapter bekommt nur eine Prüfung
  (`SyncRequest.balance_for`), keine Liste von Nummern. Beim ersten Abruf kennt die Verbindung
  noch keine Konten; der Saldo kommt dann mit dem nächsten.
- **HKSAL:** Nach den Depotaufstellungen im selben Dialog, höchste Version der Bank (5 bis 7),
  nur für Konten, die HKSAL erlauben. Gebuchter Saldo, im Soll negativ, Währung laut Bank. Lehnt
  die Bank nur den Saldo ab, fehlt er (im Log nur der Code oder der Typ der Ausnahme von
  python-fints), der Bestand kommt trotzdem; lehnt sie dabei Anmeldung oder Freigabe ab, sperrt
  sie den Zugang oder bricht die Verbindung ab, endet der Abruf. Verlangt die Bank für den Saldo
  eine eigene Freigabe, setzt python-fints nach ihr über eine Methode des Clients fort
  (`_Client._hisal_segments`). HKSAL 7 nennt das Konto mit IBAN und
  Kontonummer ohne BIC. Ob die DKB das annimmt, zeigt die Abnahme an der Bank (D9.5).
- **Event:** `HoldingsFetchedV1.balances` (additiv): je Verrechnungskonto `account_id`, Währung
  und Betrag, nur für die beim Start genannten Konten. Ein Saldo, den der Vertrag nicht annimmt,
  fehlt (im Log nur die Anzahl).
- **portfolio:** Mit Schalter ersetzt der Saldo die Kasse des neuen Depotstands (eine Zeile in
  EUR, 0 bei leerem Konto). Ein Minus, eine fremde Währung oder ein fehlender Saldo ergibt eine
  Warnung im Log (nur die ID des Depots), die Kasse bleibt dann. Ohne Schalter bleibt sie immer.

**Umgesetzt mit D9.6a (Migration 0044):**
- **Ergebnis je Abruf:** portfolio hält fest, was aus einem Abruf für jedes verknüpfte aktive
  Depot wurde (`portfolio.bank_import`, nur anfügen): `saved` mit der Version des Depotstands
  (in derselben Transaktion), `rejected` mit den abgelehnten Zeilen nach Nummer (höchstens 50,
  `rejected_total` zählt alle; vom Adapter und von portfolio, etwa eine doppelte ISIN),
  `failed` mit der Meldung von portfolio (etwa ein Fehler im Bestand oder zu viele gleichzeitige
  Änderungen) und `outdated`, wenn ein neuerer Abruf schon übernommen war. Dazu die Anmerkungen
  des Abgleichs (höchstens 20). Je Depot, Abruf und Ergebnis eine Zeile: Dieselbe Zustellung
  noch einmal ergibt keine zweite. Gründe, Anmerkungen und Meldung können Text der Bank
  zitieren: Sie gehen nur an den Besitzer, im Log stehen weiter nur IDs und Zahlen.
- **Abfrage:** `GET /api/v1/depots/{id}/bank-imports` (RPC `portfolio.depots.bank_imports`), der
  jüngste Abruf zuerst (nach seinem Zeitpunkt, nicht nach dem Speichern: ein verspätet
  zugestelltes `outdated` verdrängt kein neueres Ergebnis), mit `sync_id` nur für diesen Abruf, höchstens 10 je Antwort (sie bleibt unter
  1 MB); echte Sitzung, fremdes Depot 404, ohne portfolio 503; auch für ein archiviertes Depot.
  `/me/export` enthält alle Ergebnisse je Depot (`bank_imports`), das Löschkommando löscht sie
  mit dem Depot.
- **Testbank:** Enthält der Anmeldename `-rejected` (auch vor einer Endung wie `-manual`), steht
  im ersten Depot eine Zeile, die der Adapter nicht lesen konnte (`REJECTED`); portfolio
  übernimmt den Bestand dann nicht.

## API

| Methode und Pfad | Zweck |
|---|---|
| `GET /api/v1/bank/sources` | verfügbare Adapter mit Fähigkeiten und Anmeldeart |
| `GET /api/v1/bank/connections`, `POST …` | eigene Verbindungen, neue anlegen (Depotquelle, Anmeldename, Name) |
| `PUT /api/v1/bank/connections/{id}`, `POST …/{id}/end` | umbenennen, beenden |
| `POST /api/v1/bank/connections/{id}/syncs` | Abruf starten, Body `{"pin"}`, Antwort 202 mit `sync_id` |
| `GET /api/v1/bank/syncs/{id}` | Stand des Abrufs, ggf. mit Challenge |
| `POST /api/v1/bank/syncs/{id}/tan`, `…/cancel` | TAN senden, abbrechen |
| `GET /api/v1/bank/connections/{id}/accounts` | Konten der Verbindung aus `bank.account` (maskiert) |
| `PUT /api/v1/depots/{id}/bank-link` | Depot mit einem Depotkonto (`account_id`) verknüpfen oder lösen, Kasse aus dem Verrechnungskonto (`cash_account_id`) ein- oder ausschalten |
| `POST /api/v1/depots/{id}/import/preview` mit `{"source": "file-portfolio-performance", …}` | Datei über einen Datei-Adapter lesen |

Die PIN steht nur im Body von `…/syncs`. Das Rate-Limit erlaubt 3 Abrufe je Verbindung und
Stunde. Zu viele falsche PINs sperren den Zugang bei der Bank.

## Oberfläche

- **Einstellungen → Bankverbindungen:** Verbindungen anlegen, Depotkonten den Depots zuordnen.
- **Depot → „Bestand von der Bank abrufen“:** Dialog mit PIN-Feld (`autocomplete="off"`), danach
  Live-Status: „Bitte in der DKB-App freigeben“ mit Countdown, bei chipTAN Bild oder Text und
  TAN-Feld. Am Ende der Abgleich zum vorherigen Depotstand, oder warum keiner kam (D9.6).
- Das UI zeigt bei jeder Verbindung: „Nur lesender Zugriff. Dieses System kann keine Aufträge
  erteilen.“

## Tests und Abnahme

- Port: ein Fake-Adapter mit Challenge, Antwort, Timeout und Fehler treibt die Zustandsmaschine
  durch.
- Datei-Adapter: Fixtures für eigenes CSV und Portfolio-Performance-CSV, mit Umlauten,
  Dezimalkomma, unbekannter ISIN, leerer Datei.
- FinTS: MT535-Parser gegen anonymisierte Antworten aus dem Spike (mit und ohne Einstand,
  Bruchstücke, Anleihe mit Nennwert). Erlaubnisliste und Import-Grenze wie oben.
- Kein Live-Test gegen die DKB in der CI. Der Adapter läuft in Tests gegen einen nachgebildeten
  Dialog, wie die Zusatzdaten von Yahoo gegen `_SwallowingTicker`.
- Geheimnisse: Ein Abruf mit PIN hinterlässt die PIN weder in Logs noch in Traces, Stream,
  Datenbank oder Fehlermeldung (Test durchsucht alle Ausgaben nach der PIN).
- `/security-review` ist Pflicht (D8 und D9 mit 🔒).
