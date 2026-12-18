# Berichte mit eigenem Intervall

> **Status:** Spezifikation, Entwurf vom 04.11.2026. Teil der
> [Depot-Spezifikation](README.md), Stufe D7. Umgesetzt: die Termine (D7.1,
> `va_contracts.reports.ReportScheduleV1`, `va_web_api.reports.schedule`); die Abos (D7.2,
> `identity.report_subscription` und `…_version`, Migration 0038,
> `va_web_api.reports.subscriptions`, `/report-subscriptions`); Scheduler und Slots (D7.3,
> `identity.report_slot` und `…_event`, Migration 0039, `va_web_api.reports.slots`); die
> Bausteine (D7.4, `va_portfolio.application.digest`, `va_contracts.digest`); Rendern und
> Versand (D7.5, Schema `digest`, Migration 0040, `va_notification.domain.digest`); die
> Endpunkte für Vorschau, „Jetzt senden“ und Archiv (D7.6a); die Seite „Berichte“ im UI
> (D7.6b, `frontend/src/app/reports/`, Route `/reports`); die Sofortmeldung (D7.7,
> `va.portfolio.alert.raised`, `ReportScheduler.alert`, ohne Migration).

## Ausgangslage

Heute gibt es genau einen Bericht: die Samstags-Mail mit Top und Flop von DAX/MDAX an `MAIL_TO`,
ausgelöst vom Scheduler im web-api ([events.md](../events.md#scheduler-und-watchdog-im-web-api)).
Neu ist der **Depotbericht**: je Nutzer und Depot, mit eigenem Intervall und wählbarem Inhalt.

Die Samstags-Mail heißt in dieser Spezifikation **Marktbericht**. Sie bleibt unverändert, ihr
Golden-Master auch. Depotberichte nutzen eigene Events und Tabellen, damit Run-Verwaltung,
Projektionen und `RunTracker` von ihnen nichts merken.

## Anforderungen

| ID | Prio | Anforderung |
|---|---|---|
| BER-01 | Muss | Ein Nutzer legt Berichts-Abos an: für ein Depot oder für alle eigenen Depots zusammen. Mehrere Abos je Nutzer sind erlaubt. |
| BER-02 | Muss | Intervall frei wählbar: täglich (Handelstage Mo–Fr), wöchentlich (Wochentag), alle N Tage (1–90), monatlich (Tag 1–28 oder „letzter Handelstag“), quartalsweise. Dazu Uhrzeit und Zeitzone (Standard `Europe/Berlin`). |
| BER-03 | Muss | Inhalt aus Bausteinen wählbar (siehe unten). |
| BER-04 | Muss | Der Berichtszeitraum beginnt beim letzten verschickten Bericht dieses Abos, nicht beim rechnerischen Intervall. Fällt ein Bericht aus, fehlt im nächsten nichts. Höchstens 92 Tage zurück. |
| BER-05 | Muss | Jeder fällige Termin ergibt höchstens einen Bericht, auch wenn der Scheduler doppelt feuert (eindeutiger Schlüssel aus Abo und Termin, wie `web.run_request.slot`). |
| BER-06 | Muss | Empfänger ist die Mail-Adresse des Nutzerkontos: vom Admin hinterlegt oder vom Nutzer bestätigt ([nutzer.md](nutzer.md), NUT-10). Sie reist im Event zu notification. |
| BER-07 | Muss | Vorschau im UI und „Jetzt senden“ zum Testen. |
| BER-08 | Muss | Archiv: Der Nutzer sieht seine verschickten Berichte im UI. |
| BER-09 | Muss | Abo pausieren und wieder aufnehmen, ändern, beenden (beendet heißt inaktiv, nicht gelöscht). |
| BER-10 | Soll | Sofortmeldung: bei neuem kritischem Hinweis oder neuer Ad-hoc-Mitteilung zu einer Position, höchstens eine Mail je Depot und Tag. Je Abo ein- und ausschaltbar. |
| BER-11 | Soll | CSV der Positionen als Anhang (Format wie die Report-CSV: BOM, `;`, Dezimalkomma). |
| BER-12 | Kann | Marktbericht als Abo für jeden Nutzer, statt fest an `MAIL_TO`. |
| BER-13 | Kann | Weitere Kanäle über den Port `ReportSender`, z. B. Telegram (steht schon unter „Danach“ in der Roadmap). |

**Umgesetzt (02.12.2026, D7.1):** Handelstage sind Montag bis Freitag, Feiertage kennt der
Termin nicht (wie die Tageskurse). Quartalsweise heißt: in März, Juni, September und Dezember
mit derselben Tagesregel wie monatlich. Die Uhrzeit gilt in der Zeitzone des Abos; eine Uhrzeit
in der Lücke der Zeitumstellung zählt mit dem Versatz davor, es bleibt ein Termin je Tag. Ein
Termin gilt bis 6 Stunden nach seiner Zeit (`REPORT_GRACE`, Neustart der NAS), danach fällt er
aus und der nächste Bericht deckt seinen Zeitraum mit ab. Ohne verschickten Bericht beginnt der
Zeitraum beim vorigen Termin, vor dem ersten Termin ab einem Starttag eine Intervall-Länge zurück.

Nur „täglich“ und „letzter Handelstag“ halten sich an Montag bis Freitag. Ein gewählter Wochentag,
ein Tag im Monat und „alle N Tage“ gelten auch am Samstag oder Sonntag; der Dialog bietet deshalb
alle sieben Wochentage an und sagt das im Tooltip, ebenso „Nächster Bericht“ (F04 der
[UI-Sichtung 12/2026](../../research/2026-12-ui-sichtung.md)).

## Bausteine

| Baustein | Inhalt | Quelle |
|---|---|---|
| Überblick | Depotwert, Allokation, Einstand und Differenz (DEP-13), dazu der Wert des heutigen Bestands zu Beginn des Zeitraums (reiner Kurseffekt, keine Rendite; [Frage 6](README.md#offene-fragen), entschieden am 06.11.2026) | Analyse |
| Hinweise | neu, weiterhin bestehend (nur Warnung und Kritisch), erledigt | Analyse |
| Scores | Positionen, deren Composite-Perzentil sich um mindestens 10 Prozentpunkte geändert hat; Value-Trap-Flags | Einordnung |
| News | Schlagzeilen seit dem letzten Bericht je Position, Pflichtmitteilungen zuerst | [news.md](news.md) |
| Fälligkeiten | Anleihen und Kupons in den nächsten 90 Tagen | Analyse |
| Markt | Top und Flop des Referenzuniversums (wie im Marktbericht, gekürzt) | Ranking |

Jeder Bericht trägt im Footer Datenstand, Profil-Version und den Disclaimer, wie die Samstags-Mail.

## Ablauf

```
web-api Scheduler (Takt 60 s): fällige Abos ermitteln, je Termin einen Slot anlegen
web-api ─ priv.va.digest.run.requested {subscription_id, slot, user_id, depot_ids, period, modules, recipient} ─► portfolio
portfolio: Analyse auf aktuellen Stand bringen, Berichtsdaten zusammenstellen
portfolio ─ priv.va.portfolio.digest.prepared {… Berichtsdaten …} ─────────► notification
notification: rendern (Jinja-Template), in Schema digest speichern, an den Empfänger senden
notification ─ va.notification.digest.sent {digest_id, subscription_id, slot} ─► web-api ─WS user:<id>─► Browser
```

**Sofortmeldung (BER-10):** portfolio meldet bei einem neuen kritischen Hinweis oder einer neuen
Ad-hoc-Mitteilung `va.portfolio.alert.raised` (depot_id, Anzahl, ohne Inhalte). Das web-api prüft,
ob ein Abo dieses Depots Sofortmeldungen will und ob heute schon eine kam. Dann legt es einen Slot
der Art `alert` an (Schlüssel: Abo und Tag) und startet dieselbe Kette mit den Bausteinen Hinweise
und News.

Umgesetzt in D7.7:

- Anlass ist ein kritischer Hinweis, der im vorigen Lauf fehlte, nicht kritisch oder erledigt
  war, oder ein neuer Hinweis HIN-N01 (`alert_reasons`). Das Event geht in derselben Transaktion
  wie Lauf und `portfolio.analysis.completed` in die Outbox.
- Der Tag ist der Tag, an dem portfolio das Event auslöste, in der Zeitzone des Abos. Der Termin
  des Slots ist Mitternacht dieses Tages. Ein Abo, das mehrere Depots umfasst, bekommt höchstens
  eine Sofortmeldung am Tag über alle seine Depots; zwei Abos desselben Depots bekommen je eine.
- Der Zeitraum beginnt am Ende der letzten Mail des Abos gleich welcher Art. Die regulären
  Berichte rechnen ihren Zeitraum ohne Sofortmeldungen: Eine Sofortmeldung ersetzt keinen
  Bericht.
- Ein Anlass vor der jüngsten Version des Abos zählt nicht. Wiederholt wird ab dem Anlegen des
  Slots gerechnet (`REPORT_GRACE`) und nur, solange das Abo Sofortmeldungen will.
- Ein Anlass, der älter als 24 Stunden ist oder vor dem Ende der letzten Mail des Abos liegt,
  bekommt keine Sofortmeldung: Dann deckt ihn diese Mail oder der nächste Bericht ab. Der
  Consumer des web-api prüft kein Höchstalter; ohne diese Grenze brächte ein Ausfall des web-api
  mehrere gleiche Sofortmeldungen auf einmal.
- Scheitert das Anlegen bei einem Abo, wirft der Handler nach den übrigen Abos. JetStream stellt
  das Event dann erneut zu, und die schon angelegten Slots bleiben einmalig.
- Betreff, Titel und Überschrift heißen „Sofortmeldung“ statt „Depotbericht“.

Der Ablauf folgt der Choreografie der Runs ([events.md](../events.md#grundprinzipien)):

- Der Scheduler bleibt an einer Stelle, im web-api.
- portfolio stellt die Daten zusammen, weil ihm die Depots gehören.
- notification rendert und versendet, wie heute. `ReportSender` bekommt dafür den Empfänger als
  Parameter, statt fest an `MAIL_TO` zu senden (Rezept „Neue Mail-Empfänger“ in CLAUDE.md).

**Persönliche Daten unterwegs:** Berichtsdaten und Mail-Adresse reisen in den beiden
`priv.va.`-Events. Sie laufen über den Stream `VA_PRIVATE` (nur im Speicher, 24 h), nicht über
`VA_EVENTS` (30 Tage, im Backup). In den Outboxen liegen sie dauerhaft, aber nur in persönlichen
Schemas, die dieselben Daten ohnehin halten: `identity.outbox` und `portfolio.outbox`
([README](README.md#events-im-überblick)).

**Fehler:** Scheitert eine Stufe, kommt `va.digest.run.failed` (Slot, Stufe, Grund). Der Slot
bleibt offen und wird im nächsten Takt neu versucht, höchstens dreimal. Danach bekommt der Nutzer
im UI einen Hinweis, der Admin eine Fehlermail wie bei einem gescheiterten Run. Die Empfänger
dieser Kette dürfen Events nicht schon nach `RUN_TIMEOUT_MINUTES` verwerfen, sondern erst nach
24 h (Höchstalter je Event-Art, [README](README.md#änderungen-an-der-plattform)).

**Umgesetzt (02.12.2026, D7.3):** Der `ReportScheduler` läuft im Takt der Runs (60 s). Je
aktivem Abo eines aktiven Kontos mit Mail-Adresse prüft er den jüngsten Termin (höchstens 6 h
alt). Ein Termin vor der jüngsten Version des Abos zählt nicht: Ein neues, geändertes oder
fortgesetztes Abo schickt keinen Bericht für einen Termin, an dem es so noch nicht bestand. Slot,
erster Zustand und `priv.va.digest.run.requested` entstehen in einer Transaktion. Das Event geht
über die Outbox in `identity`, der Takt dieser Outbox (30 s) schickt es los. Der Zeitraum steht im
Slot fest und gilt auch für Wiederholungen.

`va.digest.run.failed` vermerkt den Fehlschlag eines Versuchs, nur zu einem bekannten Slot des
genannten Abos und nur auf eine Anfrage desselben Versuchs. Nach 5 Minuten fordert der Takt den
Slot erneut an, höchstens drei Versuche. Das gilt nur, solange der Slot höchstens 6 h alt ist und
das Abo noch Kandidat ist; sonst deckt der nächste Termin den Zeitraum ab. Bleibt eine Anfrage
24 h ohne Antwort, gilt der Versuch als gescheitert (Stufe `web-api`, Grund `timeout`), ohne
Wiederholung.

Den Hinweis im UI und die Fehlermail an den Admin bringt D7.6. portfolio darf den Consumer
`portfolio-private` nur mit genau seinem Filter anlegen, siehe
[events.md](../events.md#nats-nutzer-und-rechte-seit-d15).

**Umgesetzt (02.12.2026, D7.4):** portfolio liest die Anfragen über `portfolio-private` und
stellt je Depot die gewählten Bausteine zusammen (`priv.va.portfolio.digest.prepared`, Inhalt in
`va_contracts.digest`):

- Depots: nur eigene aktive. Leer heißt alle eigenen Depots und Beobachtungslisten, je eines ein
  Teil, nicht zusammengerechnet. Bleibt keines, scheitert der Bericht mit `no_depots`.
- Überblick: Wert, Einstand und Differenz des neuesten Depotstands. Dazu der Wert der heutigen
  Mengen zu den Kursen und Währungskursen zum Beginn, nur wenn alles bewertbar war. Dazu die
  Anlageklassen; bei Beobachtungslisten kein Überblick.
- Hinweise: aus den gespeicherten Läufen, nicht neu gerechnet. Neu heißt, im Zeitraum erschienen
  und am Ende offen. Bestehend sind ältere offene Hinweise, nur Warnung und Kritisch. Erledigt
  heißt, im Zeitraum erledigt und am Ende nicht wieder offen.
- Scores: Perzentil des Bewertungslaufs, der zum Beginn galt, gegen den jüngsten; ab 10 Punkten
  oder bei einer neuen Value-Trap. Ohne Score zum Beginn gibt es keinen Vergleich.
- News: seit Beginn, höchstens 20 je Depot. Ad-hoc-Meldungen und Eigengeschäfte kommen zuerst,
  dann Hauptthemen, dann die neuesten; nur Links ins Web.
- Fälligkeiten: Fälligkeit und nächster Kupon in den 90 Tagen nach dem Ende des Zeitraums.
- Markt: Top 5 und Flop 5 des jüngsten Bewertungslaufs, einmal je Bericht.

Fehlen Daten für einen Baustein, nennt ihn `missing`. Der Bericht nennt den Grund im Abschnitt des
Bausteins (seit F05 der UI-Sichtung 12/2026, vorher eine Zeile „Ohne Daten: …“ unter dem
Depotnamen): Überblick ohne einen Kurs, Hinweise ohne Lauf der Analyse, Scores ohne einen Score.
Kennt portfolio kein Ranking (noch kein Bewertungslauf in seinen Kopien), steht unter „Markt“,
dass Top und Flop mit dem nächsten Bewertungslauf kommen; dafür trägt auch die Vorschau die
Bausteine des Abos (`DigestRenderRequestV1.modules`, additiv). Scheitert das Zusammenstellen, kommt
`va.digest.run.failed` mit der Art des Fehlers. Ein Bericht über 900 kB geht nicht raus
(`too_large`), weil NATS höchstens 1 MB nimmt. Das Löschkommando von portfolio erfasst auch diese
Events in der Outbox.

**Umgesetzt (03.12.2026, D7.5):** notification liest die Bausteine über
`notification-private`, rendert den Bericht (`digest.html.j2`, Golden-Master unter
`tests/golden/digest/`), speichert ihn im Schema `digest` und schickt ihn an die Adresse aus dem
Event, mit der CSV der Positionen als Anhang (BER-11; portfolio liefert sie seit D7.5 in
`DigestOverviewV1.positions`).

- Daten und Uhrzeiten stehen in der Zeitzone des Abos, Beträge deutsch formatiert.
- Links gibt es nur zu `http(s)`; Schlagzeilen und Namen sind escaped.
- Der Footer nennt den Datenstand (Kurse, Scores) und den Disclaimer. Fehlt etwas, sagt er es
  („ohne Kurse“, „ohne Scores“); braucht der Bericht weder Kurse noch Scores, entfällt er (F05).
- Hinweise nennen ihren Gegenstand wie das UI (F06 der UI-Sichtung 12/2026): Wertpapiere mit
  Namen (portfolio schickt sie in `DigestHintsV1.names`, additiv; DAX/MDAX wie im Ranking, sonst
  aus den Stammdaten, auch für verkaufte Wertpapiere), Anlageklassen und Sektoren auf Deutsch,
  Hinweise über das ganze Depot ohne Gegenstand. Ein „Wertpapier nicht erkannt“ (HIN-D03), das im
  Zeitraum kam und ging, steht nicht unter „Erledigt“: Es ist der kurze Zustand beim Speichern.
- Die CSV schreibt Beträge in EUR mit zwei Nachkommastellen (F25 der UI-Sichtung 12/2026).
- Die Profil-Version nennt der Bericht nicht, weil die Kopie der Scores in portfolio sie nicht
  trägt.
- Ein schon verschickter Slot bekommt keine zweite Mail, nur `va.notification.digest.sent` noch
  einmal.
- Scheitert der Versand, steht die Art des Fehlers in `digest_delivery`, und
  `va.digest.run.failed` öffnet den Slot im web-api wieder.
- Das web-api vermerkt `digest.sent` am Slot; der nächste Zeitraum beginnt an dessen Ende.
- Das Archiv kommt per RPC (`notification.digests.list`, `.get`, je Nutzer), die Endpunkte mit
  D7.6.
- Das Löschkommando erfasst das Schema `digest`.

**Umgesetzt (04.12.2026, D7.6a):**

- **Vorschau** (`POST …/{id}/preview`): der Bericht mit dem Zeitraum bis jetzt, ohne Slot und
  Versand. portfolio stellt die Teile zusammen (RPC `portfolio.digests.prepare`), notification
  rendert sie (RPC `notification.digests.render`). Ohne eigene aktive Depots kommt 409.
- **„Jetzt senden“** (`POST …/{id}/send-now`, 202): ein Slot der Art `manual` mit dem Termin auf
  die Minute. Der Ablauf ist derselbe wie zu einem Termin, auch mit den Wiederholungen. Ein
  zweiter in derselben Minute ergibt 429, ohne aktives Abo oder Adresse 409.
- **Archiv** (`GET /digests`, `GET /digests/{id}`): per RPC bei notification, der Nutzer immer aus
  der Sitzung; fremd oder unbekannt ergibt 404.
- **Live:** `va.notification.digest.sent` geht an `user:<id>`.

**Datenstand:** Fundamentaldaten kommen wöchentlich, Kurse an jedem Handelstag
([wertpapiere.md](wertpapiere.md#abdeckung-und-abrufe)). Ein täglicher Bericht zeigt also täglich
neue Kurse und News, aber nur wöchentlich neue Scores. Der Bericht nennt das.

## Datenmodell

Alles nur zum Anfügen, keine neue Ausnahme für `UPDATE`.

| Tabelle | Schema (Besitzer) | Inhalt |
|---|---|---|
| `report_subscription` | `identity` (web-api) | id, user_id, created_at |
| `report_subscription_version` | `identity` | subscription_id, depot_ids, schedule (JSONB: Art, Tag, N, Uhrzeit, Zeitzone), modules, alerts (bool), status (`active`/`paused`/`ended`), created_at; gültig ist die jüngste Zeile |
| `report_slot` | `identity` | id, subscription_id, kind (`scheduled`/`alert`/`manual`), due_at, seit D7.3 period_from, period_to, created_at; eindeutig (subscription_id, kind, due_at) |
| `report_slot_event` | `identity` | slot_id, state (`requested`/`sent`/`failed`), stage, attempt, seit D7.3 reason, at; eindeutig (slot_id, attempt, state); gültig ist die jüngste Zeile |
| `digest` | `digest` (notification, neu) | id, user_id, subscription_id, slot_id, period_from, period_to, subject, html, csv, created_at |
| `digest_delivery` | `digest` | digest_id, channel, recipient, ok, error, at |

Die Abos liegen in `identity` und nicht in `web`, die Depotberichte im neuen Schema `digest` und
nicht in `reporting`. `web` und `reporting` stehen in `SCHEMAS` und vergeben jede neue Tabelle
automatisch an `va_read`. Die persönlichen Schemas tun das nicht
([nutzer.md](nutzer.md#persönliche-schemas-und-va_read)). `reporting.report` und
`reporting.delivery` bleiben für den Marktbericht unverändert.

**Umgesetzt (02.12.2026, D7.2):** `report_subscription` und `report_subscription_version` wie
oben, Bausteine als Liste (`overview`, `hints`, `scores`, `news`, `maturities`, `market`). Die
Endpunkte unter `/report-subscriptions` brauchen eine echte Sitzung wie die Depots; ein fremdes
Abo ist 404. Ändern mit `If-Match` auf die Version (409 veraltet, 428 ohne), pausieren,
fortsetzen und beenden legen eine Version nur an, wenn sich der Status ändert; ein beendetes Abo
ändert sich nicht mehr (409). Depots nur eigene aktive (portfolio nennt sie), leer heißt alle
eigenen zusammen, höchstens 50. Aktiv nur mit Mail-Adresse am Konto (409); ein Starttag von
„alle N Tage“ höchstens ein Jahr voraus. Die Antwort nennt Empfänger und nächsten Termin. Export
und Löschkommando decken beide Tabellen ab.

## Events

| Subject | Sender → Empfänger | Inhalt |
|---|---|---|
| `priv.va.digest.run.requested` | web-api → portfolio | subscription_id, slot_id, kind, user_id, depot_ids, period_from, period_to, modules, recipient, seit D7.3 auch attempt und timezone |
| `priv.va.portfolio.digest.prepared` | portfolio → notification | wie oben plus Berichtsdaten je Baustein |
| `va.notification.digest.sent` | notification → web-api | digest_id, subscription_id, slot_id (neues Event `DigestSentV1`) |
| `va.digest.run.failed` | jede Stufe → web-api | subscription_id, slot_id, seit D7.3 auch attempt, stage, reason |
| `va.portfolio.alert.raised` | portfolio → web-api | depot_id, Anzahl neuer kritischer Hinweise und Ad-hoc-Mitteilungen |

`va.notification.report.sent` bleibt dem Marktbericht vorbehalten. Sein `run_id` ist Pflicht,
und das web-api schließt damit Runs ab.

## API

| Methode und Pfad | Zweck |
|---|---|
| `GET /api/v1/report-subscriptions` | eigene Abos |
| `POST /api/v1/report-subscriptions` | anlegen |
| `PUT /api/v1/report-subscriptions/{id}` | ändern (neue Version) |
| `POST /api/v1/report-subscriptions/{id}/pause`, `…/resume`, `…/end` | Status |
| `POST /api/v1/report-subscriptions/{id}/preview` | Bericht rendern, nicht senden |
| `POST /api/v1/report-subscriptions/{id}/send-now` | sofort senden (höchstens einmal pro Minute) |
| `GET /api/v1/digests`, `GET /api/v1/digests/{id}` | Archiv |

## Tests und Abnahme

- Termine: jede Intervall-Art über Monatsenden, Schaltjahr, Zeitumstellung (`Europe/Berlin`),
  „letzter Handelstag“ am Wochenende, „alle N Tage“ über einen Jahreswechsel.
- Idempotenz: doppelter Takt ergibt einen Bericht; Ausfall eines Termins verlängert den
  Zeitraum des nächsten; höchstens eine Sofortmeldung je Depot und Tag.
- Golden-Master des Depotberichts: eingefrorenes Beispieldepot, fester Zeitpunkt, byte-gleiches
  HTML, wie beim Marktbericht.
- Der Golden-Master des Marktberichts bleibt unverändert. Ein Depotbericht berührt weder
  `batch.run` noch die Run-Projektionen.
- Ein Event der Kette, das 3 h alt ist (NAS-Neustart), wird noch verarbeitet.
- Datentrennung: Abo und Archiv eines anderen Nutzers ergeben 404.
- E2E: Abo mit „Jetzt senden“, die Mail kommt in Mailpit an die Adresse des Testnutzers.
