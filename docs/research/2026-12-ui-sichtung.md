# UI-Sichtung und Sicherheitsprüfung (12/2026)

> **Stand:** 17.12.2026. Lokaler Stack `value-analyzer-local` (Version 0.3.0) mit dem Code von
> `main` (`4f6ba55`), angemeldet als lokales Admin-Testkonto. Zwei Durchgänge im Browser:
> Funktionen, Darstellung und Tooltips (Teil A) sowie Sicherheit von UI und API (Teil B).
> Stichproben der Befunde mit „hoch“ und „mittel“ wurden gegen Datenbank und Code geprüft
> (Abschnitt „Einordnung“). Lokal gab es einen Bewertungslauf vom 09.12. mit Profil „Standard“ v1,
> noch keinen Kursabruf. Das ist eine Bestandsaufnahme, keine Entscheidung: Was davon umgesetzt
> wird, legt der User fest.
>
> Ob die Pakete vollständig gelandet sind, prüft der [Kontrolllauf](2026-12-kontrolllauf.md).

## Kurzfassung

| Teil | kritisch | hoch | mittel | niedrig |
|---|---|---|---|---|
| A: Oberfläche (F01–F37) | – | 0 (2 gemeldet, siehe Einordnung) | 15 | 22 |
| B: Sicherheit (S01–S13) | 0 | 0 | 2 | 11 |

- **Sicherheit:** Anmeldung, Datentrennung zwischen Nutzern, CSRF-Schutz, WebSocket und
  XSS-Schutz hielten allen Proben stand. Offen sind Härtung und Betrieb: Container laufen als
  root (S01), das Runbook beschränkt Port 443 am DSM-Proxy nicht auf das LAN (S02).
- **Oberfläche:** Die meisten Befunde sind Texte, fehlende oder unsichtbare Tooltips
  (gesperrte Buttons ohne `disabledInteractive`) und kleine Unstimmigkeiten. Funktionale Lücken:
  Lauf-Status „teilweise“ trotz vollständigem Abruf (F03), Terminregel der Berichte (F04),
  Baustein „Markt“ fehlt im Depotbericht (F05).

## Schon behoben

Auf dem Branch `feat/suche-isin` (Wertpapiersuche im Depot-Editor, Nachtrag zu D2.1):

- Die Namenssuche („SAP“) lieferte nur Treffer „ohne ISIN“, die sich nicht hinzufügen ließen.
  Jetzt trägt ein Treffer mit bekanntem Symbol die ISIN (eigene Listings, Universum).
- Der Grund am gesperrten „Hinzufügen“ war unsichtbar (`disabled` ohne `disabledInteractive`),
  auch „Das Wertpapier steht schon im Depot.“ Jetzt zeigt der Tooltip ihn, und unter der Liste
  steht er sichtbar.
- Das UI suchte ab zwei Zeichen, die API verlangt drei (still 422). Jetzt ab drei, auch im Tooltip.

## Einordnung

- **F01 (gemeldet: hoch) – vermutlich lokal bedingt.** `portfolio.score_view` enthält nur die
  Einordnung von Apple, keine Zeile aus dem Bewertungslauf vom 09.12.; der Lauf ist nie beim
  Dienst portfolio angekommen. Laut D4.2 übernimmt portfolio jeden `scoring.run.completed` mit
  allen Ranking-Zeilen, auf der NAS sollte das nach dem ersten Lauf stimmen (dort prüfen). Als
  Befund bleibt: Der Name einer Position verlinkt nicht auf das Titel-Detail (mittel).
- **F02 (gemeldet: hoch) – lokal bedingt.** `market_data.daily_close` ist leer, es lief noch kein
  Kursabruf (Handelstage 22:30). Als Befund bleibt: Die Seite sagt nicht, wann Kurse kommen, und
  nutzt den Kurs aus dem Wochenlauf nicht als Rückfall (mittel).
- **F03 bestätigt:** Der Abruf vom 09.12. hatte 90 von 90 Titeln (`fetch_run.ok_count = 90`). Die
  „2 fehlgeschlagen“ sind Deutsche Bank und Commerzbank ohne Composite.
- **S01 bestätigt:** Kein `USER` im `Dockerfile`, keine Härtung in `docker-compose.yml`.
- **S03 bestätigt:** `VA_TRUSTED_PROXY` steht standardmäßig auf `172.16.0.0/12`.

## Vorschlag zur Bündelung

Nur ein Vorschlag, damit sich die Befunde in Arbeitspaketen abarbeiten lassen:

| Paket | Befunde | Warum zusammen |
|---|---|---|
| Sicherheit vor der Erstinstallation | S02, S01, S06, S07, S12 | Betrifft Runbook, `Dockerfile`, Compose und nginx; vor der NAS sinnvoll |
| Läufe und Mails | F03, F09, F16, F35 | Texte und Status rund um Lauf und Marktbericht |
| Depot | F01 (Link), F02 (Erklärung), F12, F13, F19, F24–F27, F31, F32, S05, S08 | Depot-Seiten, Editor und Eingabeprüfung |
| Berichte | F04, F05, F06, F17, F30, F33 | Depotbericht, Abo-Dialog, Termine |
| Tooltips nach Styleguide | F07, F08, F11, F14, F15, F18, F20, F21, F22 | `disabledInteractive`, fehlende Tooltips, Begriffe |
| Konto und Anmeldung | F10, F28, F29, S04, S09, S10, S11, S13 | Mit dem 2FA-Plan (eigene Session) abstimmen |
| Ranking | F23, F36, F37 | Filterzustand, doppelte Abrufe, Spalten |

## Teil A: Oberfläche

Geprüft in Chrome (Desktop, dunkles Theme). Tooltips: je Seite per Skript alle sichtbaren
Bedienelemente, Spaltenköpfe, Kennzahlen und Badges ohne Tooltip-Trigger gesucht, gesperrte
Buttons auf `disabled` ohne `disabledInteractive` geprüft, dazu Stichproben mit echtem Hover.
Schwere: hoch = Funktion kaputt oder Datenfehler, mittel = verwirrend oder irreführend,
niedrig = Kosmetik.

| ID | Seite/Route | Bereich | Schwere | Beobachtung | Erwartung | Schritte |
|---|---|---|---|---|---|---|
| F01 | `/depots/2` (Positionen, Analyse, Hinweise) | Funktion | mittel (gemeldet: hoch, siehe Einordnung) | DAX-Titel bekommen im Depot keinen Score: SAP (Ranking Rang 56, Composite 0,47), Allianz (Rang 9, 0,67) und Deutsche Telekom (Rang 7, 0,69) zeigen Composite „–“, Value/Quality leer, Hinweis „Keine Bewertung möglich … fehlen Kennzahlen, etwa Quality bei Banken, oder noch jeder Score“; Analyse „Composite keine Daten“, alle Fünftel 0. Apple (außerhalb DAX/MDAX) hat dagegen 0,46. `GET /api/v1/depots/2` liefert `score: null` für SAP. Die Namen sind keine Links zum Titel-Detail (Spec `analyse.md`: „Titel-Detail, das der Name im Depot verlinkt“). Datenlage: „Scores vom 17.12.2026“. Vermutung: Der portfolio-Dienst kennt den Bewertungslauf vom 09.12. nicht (`score_view`). | DAX/MDAX-Positionen tragen die Scores des jüngsten Laufs (wie im Ranking), Name verlinkt auf `/instruments/<Symbol>`. | Depot anlegen, über „Bearbeiten“ DE0007164600 und DE0008404005 hinzufügen, Menge eingeben, speichern; mit `/ranking` vergleichen. |
| F02 | `/depots/2` (Wert, Positionen, Hinweise) | Funktion | mittel (gemeldet: hoch, siehe Einordnung) | Für alle Positionen „Kurs fehlt“ (SAP, Allianz, Apple, Telekom), Depotwert = nur Kasse (1.000,00 €), drei Warnungen „Kurs fehlt oder ist alt“. Das Titel-Detail von SAP zeigt zur selben Zeit „Kurs 193,48 EUR“ (Stand 09.12.). Vermutung: Kurse kommen nur aus einem eigenen Kursabruf, der lokal noch nicht lief; die Seite sagt nicht, wann ein Kurs kommt. | Depot bewertet DAX-Titel mit dem bekannten Schlusskurs, oder erklärt sichtbar, warum und bis wann kein Kurs da ist. | Wie F01, dann Karte „Wert“ und Spalte „Kurs“ ansehen; `/instruments/SAP.DE` öffnen. |
| F03 | `/runs`, `/runs/1` | Text | mittel | „88 von 90 bewertet, 2 fehlgeschlagen“, Tooltip an „88/90“: „2 Titel ließen sich nicht abrufen.“, Status „teilweise“ („einzelne Titel ließen sich nicht abrufen“). Laut Ranking wurden Deutsche Bank und Commerzbank aber abgerufen (Value 0,90 bzw. 0,80), ihnen fehlt nur der Composite (Banken ohne Quality). Mail-Betreff „[partial 88/90]“. | „2 ohne Composite“ statt „fehlgeschlagen“; Status nicht „teilweise“, wenn alle Abrufe gelangen. | `/runs` öffnen, Zeile #1 und Karte „Letzter Lauf“ lesen, Tooltip an „88/90“; mit `/ranking` (Karte „Ohne Composite 2“) vergleichen. |
| F04 | `/reports` (Abo-Dialog) | Funktion | mittel | Wochentag bietet Samstag und Sonntag an. Mit „Samstag“ zeigt das Abo „Nächster Bericht 19.12.2026 07:00“ (ein Samstag). Der Tooltip an „Nächster Bericht“ sagt: „Termine fallen auf Handelstage, Montag bis Freitag.“ | Entweder nur Mo–Fr wählbar oder Tooltip/Terminberechnung stimmen überein. | Abo anlegen, „Bearbeiten“, Wochentag „Samstag“, speichern; „Nächster Bericht“ und dessen Tooltip lesen. |
| F05 | `/reports` (Vorschau, Archiv), Mail in Mailpit | Funktion | mittel | Abo mit Baustein „Markt“ (Top und Flop des jüngsten Bewertungslaufs): Vorschau, versandte Mail und Archiv enthalten keinen Abschnitt „Markt“. Stattdessen steht unter dem Depotnamen „Ohne Daten: Überblick“, obwohl der Überblick mit Werten folgt. Fußzeile: „Datenstand: ohne Marktdaten“, obwohl ein Bewertungslauf existiert. | Abschnitt „Markt“ erscheint oder der Bericht nennt, warum er fehlt; „Ohne Daten“ nennt den richtigen Baustein. | Abo mit „Markt“ anlegen, „Vorschau“ öffnen; „Jetzt senden“ und Mail in Mailpit ansehen. |
| F06 | Depotbericht (Vorschau, Mail, Archiv) | Text | mittel | Hinweise im Bericht mit ISIN statt Name („Kurs fehlt oder ist alt (DE0007164600)“) und mit internen englischen Schlüsseln: „Abweichung von der Zielallokation (cash)“, „(equity)“, „(etf)“, „Viel Kasse (depot)“. Unter „Erledigt“ dreimal „Wertpapier nicht erkannt“ (nur kurzzeitiger Zustand beim Speichern). | Namen wie im UI („SAP SE …“), deutsche Anlageklassen („Kasse“, „Aktien“, „ETFs“); kurzlebige Erkennungs-Hinweise nicht als „erledigt“ melden. | Zielallokation im Depot setzen, Abo anlegen, „Vorschau“. |
| F07 | `/depots/2` archiviert | Tooltip | mittel | Im archivierten Depot sind „Umbenennen“, „Schwellen“, „Zielallokation“ per `disabled` gesperrt, ohne `disabledInteractive` (`pointer-events: none`). Der hinterlegte Grund „Das Depot ist archiviert und schreibgeschützt.“ (Schwellen, Zielallokation) erscheint beim Hovern nie; „Umbenennen“ hat sogar nur den normalen Text „Name und Beschreibung ändern.“ | `disabledInteractive`, Tooltip nennt den Grund (Styleguide). | Testdepot „Archivieren“, dann über die drei Buttons hovern. |
| F08 | `/bank` | Tooltip / Text | mittel | „Neue Verbindung“ ist per `disabled` gesperrt (kein `disabledInteractive`), Tooltip erscheint nie und nennt ohnehin keinen Grund. Der leere Zustand fordert trotzdem auf: „Lege mit „Neue Verbindung“ die erste an.“ Seitentitel „Bankverbindungen“, Navigation „Banken“. | Gesperrter Button mit Tooltip-Grund („Gerade ist keine Bank angeboten …“), leerer Zustand ohne Aufforderung zu einer gesperrten Aktion. | `/bank` öffnen, über „Neue Verbindung“ hovern. |
| F09 | `/ranking/999` | Text | mittel | Nicht vorhandener Bewertungslauf (API 404) zeigt „Noch kein Bewertungslauf. Er entsteht mit dem ersten Lauf.“, obwohl Lauf #1 existiert. | „Bewertungslauf #999 gibt es nicht“ mit Link zum aktuellen Ranking. | `/ranking/999` aufrufen. |
| F10 | `/login` | Text | mittel | Nach bewusstem „Abmelden“ steht „Deine Sitzung ist abgelaufen. Bitte melde dich neu an.“; die Zeile bleibt auch nach einem falschen Passwort zusätzlich zur Fehlermeldung stehen. | „Du bist abgemeldet.“ bzw. keine Ablauf-Meldung nach eigenem Abmelden. | Abmelden-Icon oben rechts klicken. |
| F11 | `/glossary`, `/depots/2` | Text | mittel | „Perzentil“ steht in der Gruppe „Scores und Ranking“ zweimal mit verschiedener Definition und Skala: „0 bis 100 %. 80 % heißt …“ und „0,81 heißt: besser als 81 %“. Im Depot steht bei Apple „0,46“ (Tooltip „besser als etwa 46 % der bewerteten Titel“) direkt über „Perzentil 37 %“ – zwei verschiedene „besser als“-Zahlen für denselben Titel. | Ein Begriff je Bedeutung (z. B. „Composite-Perzentil“ und „Faktor-Perzentil“), Score-Tooltip ohne Prozent-Lesart, die dem Perzentil widerspricht. | `/glossary`, Suche „Perzentil“; Depot mit Apple öffnen, über 0,46 hovern. |
| F12 | `/depots` (Dialog „Neues Depot“) | Funktion | mittel | Nach Klick auf „Anlegen“ mit leerem Namen erscheint „Der Name fehlt.“; die Meldung bleibt stehen, nachdem ein Name eingetippt wurde (bis zum Absenden). | Meldung verschwindet, sobald das Feld gefüllt ist (wie bei „Die Menge fehlt.“ im Editor). | „Neues Depot“ → „Anlegen“ → Namen tippen. |
| F13 | `/depots/2`, `/depots/3` | Funktion | mittel | Die Notiz einer Position („UI-Test Notiz“, „beobachten“) wird nur im Editor und in der CSV gezeigt, nicht in der Positionsansicht (auch nicht als Tooltip). | Notiz in der Positionstabelle sichtbar (DEP-11). | Position mit Notiz speichern, Ansicht ohne „Bearbeiten“ prüfen. |
| F14 | `/depots/2` (Hinweise → Schwellen) | Tooltip | mittel | Im Dialog „Schwellen der Hinweise“ haben die 25 Regelnamen keinen Tooltip, darunter nicht selbsterklärende wie „Fünf Titel tragen das Depot“, „Großer Emittent“, „Ein Fälligkeitsjahr überwiegt“, „Bankstand alt“. | Regelname mit Tooltip aus dem Hinweis-Katalog. | Depot → „Schwellen“ → über Regelnamen hovern. |
| F15 | `/reports` (Abo-Dialog) | Tooltip / Darstellung | mittel | Depot-Checkboxen („Dennis“, „UI-Test …“) sind `mat-checkbox` ohne Tooltip (Styleguide-Test 1 verlangt ihn); „Intervall“, „Wochentag“, „Uhrzeit“ ohne Tooltip. Intervall/Wochentag sind native `select` mit Label darüber, „Uhrzeit“ ein Material-Outline-Feld – andere Höhe und Grundlinie in einer Zeile. | Tooltips an allen Feldern und Checkboxen, einheitliche Feldart. | „Neues Abo“ öffnen. |
| F16 | Mails (Mailpit) | Text | niedrig | Betreff-Präfix aller Mails „[Value-Screening DAX/MDAX]“, auch für Mail-Bestätigung und Depotbericht (App heißt „Value-Analyzer“). Bestätigungsmail: „Falls der Knopf nicht geht …“, es gibt aber nur einen Link. Ranking-Mail (Lauf #1): englische Sektoren („Consumer Cyclical“, „Financial Services“) statt der deutschen aus dem UI, ISO-Datum („2026-12-09“), Betreff „[partial 88/90]“, Prozentwerte brechen in den Spalten um („6,6 / %“). | Einheitlicher Name, deutsche Begriffe und Datumsformat wie im UI. | Mailpit öffnen; `/runs/1` → Mail. |
| F17 | `/reports` | Text | niedrig | Ohne Mail-Adresse kann man den ganzen Abo-Dialog ausfüllen; erst „Speichern“ meldet (409) „Für Berichte braucht das Konto eine Mail-Adresse“ (ohne Punkt, ohne Link zum Konto). Die Seite selbst warnt vorher nicht. | Hinweis mit Link „Konto“ schon auf der Seite bzw. „Neues Abo“ gesperrt mit Grund. | Konto ohne Mail, `/reports` → „Neues Abo“ → „Speichern“. |
| F18 | `/depots/2` (Positionen) | Tooltip | niedrig | Spaltenkopf „Wert“ der Positionstabelle hat den Depot-Tooltip „… dazu die Kasse. Positionen ohne Kurs zählen nicht mit.“ – für den Wert einer Position falsch. | Eigener Text für den Positionswert. | Über Spaltenkopf „Wert“ hovern. |
| F19 | `/depots/2` (Editor) | Funktion / Darstellung | niedrig | Nach einem Speicherversuch mit fehlender Menge zeigt jede danach hinzugefügte Zeile sofort „Die Menge fehlt.“, bevor man etwas eingeben konnte. Fehlertexte (`span.field-error`) stehen außerhalb des `mat-form-field`, in normaler Textfarbe, ohne roten Rahmen, ohne `aria-invalid`/`role="alert"`. | Fehler erst nach Berührung des Feldes, als Fehler erkennbar und für Screenreader verknüpft. | Bearbeiten → Wertpapier hinzufügen → ohne Menge speichern → weiteres Wertpapier hinzufügen. |
| F20 | `/instruments/SAP.DE` | Tooltip | niedrig | Sensitivitätstabelle unter „Fundamentale Anker“: Köpfe „Kapitalkosten“, „7 %“, „8 %“, „9 %“ ohne Tooltip. | `app-term` bzw. Tooltip wie bei den anderen Köpfen. | Titel-Detail öffnen, Tabelle unter „Implizites FCF-Wachstum“. |
| F21 | `/profiles/1` | Tooltip | niedrig | Aufklapper „Erweitert“ und der Gewichtungs-Schieberegler haben keinen eigenen Tooltip (nur das ⓘ neben „Gewichtung“). | Tooltip am Aufklapper und am Regler. | Profil „Bearbeiten“. |
| F22 | `/ranking`, `/glossary`, `/depots/2` | Tooltip | niedrig | Eingabefelder ohne Tooltip: Ranking-Suche „Name oder Symbol“, Glossar-Suche „Begriff suchen“, „Kasse in €“, Felder im Dialog „Neues Depot“ („Art“). Die Wertpapiersuche im Depot hat einen – uneinheitlich. | Einheitlich Tooltip oder ⓘ an Feldern mit Regeln. | Hovern auf die Felder. |
| F23 | `/ranking` → `/instruments/…` → „← Ranking“ | Funktion | niedrig | Index-Filter (DAX) und Suchtext („SAP“) sind nach Rückkehr über „← Ranking“ weg; die URL enthält sie nicht. | Filter bleiben erhalten (Query-Parameter oder Zustand). | DAX + „SAP“ filtern, Titel öffnen, „← Ranking“. |
| F24 | `/depots/3` (Beobachtungsliste) | Text | niedrig | Bei der Beobachtungsliste (ohne Mengen und Kasse) steht im Bereich Datei „Eigenes Format: isin;menge;einstand;notiz … Die Kasse steht nicht in der Datei.“, und der Tooltip von „Als neuen Depotstand speichern“ sagt „Speichert die Positionen und die Kasse …“. Der Dialog heißt „Neues Depot“, auch wenn „Beobachtungsliste“ gewählt ist. | Texte passend zur Art. | Beobachtungsliste anlegen und bearbeiten. |
| F25 | `/depots/2` (Datei), CSV-Exporte | Text | niedrig | Hinweis nennt „isin;menge;einstand;notiz“, der Export hat eine 5. Spalte `einheit`. Dezimalstellen uneinheitlich: Export „1500,5“, „450“; Bericht-CSV „1500,50“ und „450“ nebeneinander. | Hinweis nennt `einheit` (optional); Beträge immer mit zwei Nachkommastellen. | `GET /api/v1/depots/2/holdings/csv`; Anhang des Depotberichts. |
| F26 | `/depots/3` (Verlauf) | Text | niedrig | „· von Hand · 1 Positionen“. | „1 Position“. | Beobachtungsliste mit einem Titel speichern. |
| F27 | Suche, Depot, Ranking | Text | niedrig | Namen uneinheitlich: Suche „ALLIANZ SE-REG“, „APPLE INC“; Depot „Allianz SE vink.Namens-Aktien o.N.“, „SAP SE Inhaber-Aktien o.N.“, „DEUTSCHE TELEKOM AG“ (versal), „Apple Inc.“; Ranking „Allianz“, „SAP“. Import-Abgleich zeigt nur ISINs ohne Namen; „Erledigt seit dem vorigen Stand“ zeigt mal Namen, mal ISIN (US0378331005). | Ein Anzeigename je Wertpapier, Abgleich mit Namen. | Wertpapiersuche, Positionen, Datei-Import vergleichen. |
| F28 | `/account` | Darstellung | niedrig | Feld „Mail-Adresse“ ist 159 px breit, Inhalt 175 px: „sichtung@example.te…“ abgeschnitten. Nach der Bestätigung gibt es keinen sichtbaren Status „bestätigt“. | Feld breit genug, Status der Adresse sichtbar. | Mail-Adresse eintragen und bestätigen, `/account` neu laden. |
| F29 | `/admin/users` | Text / Darstellung | niedrig | Ungültiger Benutzername („UI Test“) wird erst vom Server abgelehnt (POST 400); die Meldung steht oben auf der Seite statt am Feld und nennt mehr Regeln („Unterstrich … beginnend mit Buchstabe oder Ziffer“) als der Hinweis unter dem Feld („Kleinbuchstaben, Ziffern, Punkt, Strich“). | Prüfung im Client, Fehler am Feld, gleicher Regeltext. | „Neues Konto“, Benutzername „UI Test“, „Konto anlegen“. |
| F30 | `/admin/users`, `/reports` | Darstellung | niedrig | Layout springt: Spalten der Kontentabelle verschieben sich beim Statuswechsel (Aktionen-Spalte); Abo-Karte ordnet die Buttons beim Pausieren um („Beenden“ in eigener Zeile); Rückmeldebalken („Abo gespeichert.“) schiebt den Inhalt und verschwindet beim Schließen eines Dialogs – Klickziele verrutschen. | Feste Spaltenbreiten bzw. stabile Button-Reihen. | Konto deaktivieren; Abo pausieren/fortsetzen. |
| F31 | `/depots` | Darstellung | niedrig | In der Depotkarte steht „Stand –“ linksbündig, „Wert“ und „Positionen“ rechtsbündig. Karten unterschiedlich hoch (Beobachtungsliste kürzer). | Werte einheitlich rechtsbündig, gleich hohe Karten je Reihe. | `/depots` ansehen. |
| F32 | `/depots/2` | Text | niedrig | Kleinigkeiten: Karte „Differenz“ mit Nebenzeile „Stand –“; „alle Positionen bewertet“ bei 0 Positionen; Badge-Tooltip „unvollständig“ doppelt („3 Positionen haben keinen Wert. Mindestens eine Position hat keinen Wert …“); Badge „archiviert“: „… nicht in der Liste“, obwohl mit „Archivierte zeigen“ in der Liste; „Erledigt seit dem vorigen Stand“ schon beim ersten Depotstand; „Kurs“-Spalte zeigt zwei Striche übereinander; Value/Quality bei SAP/Allianz leer statt „–“. | Konsistente Texte und Platzhalter. | Neues Depot anlegen, speichern, archivieren. |
| F33 | `/reports` (Vorschau-/Archiv-Dialog) | Darstellung | niedrig | Die Mail im Dialog hat einen waagrechten Scrollbalken und ist nur etwa ein Drittel des Fensters hoch (Styleguide `.mail-frame`: 70 % der Fensterhöhe). | Mail ohne waagrechtes Scrollen, Höhe wie im Lauf-Detail. | „Vorschau“ oder Archiv-Eintrag öffnen. |
| F34 | `/profiles/1` | Text | niedrig | Versionskommentar „Startwerte aus ENV (VALUE_WEIGHT, QUALITY_WEIGHT, MIN_MARKET_CAP)“ – technische Variablennamen im UI. | Verständlicher Text („Startwerte aus der Konfiguration“). | Profil öffnen, „Versionen“. |
| F35 | `/runs` (Dialog „Lauf starten“) | Text | niedrig | Dauer nur im Tooltip („Dauert länger.“), keine Angabe wie „30–45 Minuten“ im Dialog; Label „Mail“ ohne Tooltip. | Wichtiges (Dauer) sichtbar im Dialog. | „Lauf starten“ öffnen (abbrechen). |
| F36 | `/instruments/…`, `/ranking/1` | Konsole/Netzwerk | niedrig | `/api/v1/ranking/latest` wird beim Öffnen eines Titels bzw. von `/ranking/1` zwei- bis dreimal geladen; `/ranking/1` lädt zusätzlich `latest`. | Ein Abruf je Ansicht. | Netzwerk beim Öffnen von `/instruments/SAP.DE` beobachten. |
| F37 | `/ranking` | Darstellung | niedrig | Zugeschaltete Faktor-Spalten (z. B. EV/EBIT) erscheinen ganz rechts hinter „Marktkap.“; Spaltenbreiten ändern sich mit jedem Filter (Spalten springen). | Faktoren neben Value/Quality, stabile Spaltenbreiten. | „Spalten“ → EV/EBIT; DAX-Filter umschalten. |

### A: Ohne Befund geprüft

- **App-Hülle:** Navigation mit Tooltips an allen Einträgen (Hover geprüft), aktiver Bereich hervorgehoben, Marke, Konto-Link, Abmelden, Hilfe-Icon (`/glossary`), Fußzeile mit Disclaimer und Version 0.3.0. Konsole während des ganzen Tests ohne Fehler und Warnungen (Kontrollausgabe bestätigt, dass die Erfassung lief). Keine 5xx; einzige 4xx waren erwartete (409 Abo ohne Mail, 429 zweites „Jetzt senden“, 400 ungültiger Benutzername, 404 `/ranking/999`).
- **Depots (Liste):** Anlegen (Depot und Beobachtungsliste), Pflichtfeld-Prüfung, „Archivierte zeigen“, Badges mit Tooltip.
- **Depot (Detail):** Suche nach ISIN (SAP, Allianz, Apple) und WKN (716460), Duplikat gesperrt, Menge/Einheit/Einstand/Notiz/Kasse, Speichern als Depotstand 1, Datei-Import mit Abgleich (geändert/gleich/neu/entfällt) und „Übernehmen“ (Depotstand 2), Verlauf mit Herkunft, Umbenennen, Archivieren mit Rückfrage und Wiederherstellen, CSV-Link (`/api/v1/depots/2/holdings/csv`, 200, Dateiname `depot-2-v1.csv`), Zielallokation mit Summenprüfung („Die Anteile müssen zusammen 100 % ergeben.“), Schwellen-Dialog (geöffnet, abgebrochen), „Zur Kenntnis nehmen“ und Liste „Zur Kenntnis genommen“, Analyse-, Allokations-, Konzentrations-, Datenlage- und News-Bereich (leerer Zustand), Tooltips aller Bedienelemente, Köpfe und Kennzahlkarten vorhanden. Depot „Dennis“ nur angesehen.
- **Berichte:** Mail-Adresse eintragen, Bestätigungsmail in Mailpit, Bestätigungsseite, Abo anlegen (alle Intervalle inkl. „alle N Tage“ mit Zusatzfeldern), Vorschau, „Jetzt senden“ (Mail mit CSV-Anhang in Mailpit), Sperre „höchstens einmal je Minute“ mit verständlicher Meldung, Bearbeiten, Pausieren, Fortsetzen, Beenden mit Rückfrage, Archiv mit Aktualisieren und Ansicht.
- **Banken:** Seite, Hinweis „Nur lesender Zugriff“, leerer Zustand (nur angesehen).
- **Ranking:** Kennzahlkarten mit Filterfunktion (Value-Traps, Chip zum Zurücksetzen), Index-Filter, Suche, Sortierung, Spaltenauswahl (alle Einträge mit Tooltip), Größenschwellen-Schalter, Value-Trap-Badge mit Tooltip (Hover), `/ranking/1`, Zahlen deutsch formatiert.
- **Titel-Detail (SAP.DE):** Kopf mit ISIN-Kopieren, Kennzahlkarten, Kennzahlen mit Perzentil-Balken, Fundamentale Anker, Wertlinie (Punkt-Tooltip per Hover: „31.12.2023: Wert aus Gewinn 218,86 EUR“), Renditezerlegung, Geschäftsjahre, Score-Verlauf mit leerem Zustand.
- **Läufe:** Liste, Tooltips aller Köpfe und Status, Dialog „Lauf starten“ (geöffnet und abgebrochen, kein Lauf gestartet), Lauf-Detail mit technischen Details, Mail-Ansicht, CSV-Link (200, `value_ranking_20261209.csv`), „Ranking ansehen“.
- **Profile:** Liste, Editor, Vorschau rechnet nach Änderung (Faktor „Netto-Emission“ zugeschaltet, nicht gespeichert), „Erweitert“, „Verwerfen“; gesperrte Buttons mit `disabledInteractive` und Grund im Tooltip (vorbildlich). Kein Profil gespeichert oder aktiviert.
- **Begriffe:** Gruppen, Suche, Anker `/glossary#roic` (nach neuem Laden).
- **Konto:** Anzeigename/Mail, Hinweis zur ausstehenden Bestätigung, Sitzungsliste; „Passwort ändern“ gesperrt mit `disabledInteractive` und Grund.
- **Nutzer:** Liste, eigene Zeile gesperrt mit Grund im Tooltip, Konto `ui-test` anlegen (Einmal-Passwort einmalig angezeigt, mit Kopieren), Deaktivieren mit Rückfrage.
- **Login/Abmelden:** Abmelden führt zur Anmeldung, falsches Passwort mit klarer Meldung, Anmelde-Button mit `disabledInteractive`, erneute Anmeldung führt zu „Meine Depots“.

### A: Nicht geprüft

- **Lauf starten, Profil speichern/aktivieren, Passwort ändern, Überall abmelden, Einmal-Passwort setzen, Konten `sichtung`/`dennis` ändern:** laut Auftrag ausgeschlossen.
- **Bankverbindung anlegen/abrufen:** Button gesperrt (keine Bank angeboten), laut Auftrag nur ansehen.
- **„Meine Daten herunterladen“ und Klick auf die CSV-Links:** echte Downloads; nur Vorhandensein und Antwort der Endpunkte (per Abruf im Hintergrund) geprüft.
- **Wertpapiersuche nach Namen (unter 3 Zeichen, „ohne ISIN“):** bekannt und in Arbeit.
- **Portfolio-Performance-Import, Anleihen, ETFs, Fälligkeiten, Durchschau:** keine passenden Testdaten.
- **News-Filter mit Inhalt, Sofortmeldung:** keine News im lokalen Stand.
- **Kompaktansicht/Mobil (`$compact`, `$narrow`), Offline-Chip bei getrenntem WebSocket:** Fenstergröße durfte nicht geändert werden; ein Ausfall des Frontends trat während des Tests nicht sichtbar auf.
- **Light-Theme:** Chrome lief im Dark-Theme.
- **Abgelaufener oder doppelt benutzter Bestätigungslink:** nicht ausprobiert.

## Teil B: Sicherheit

Geprüft über nginx (`localhost:8080`) und direkt am web-api, mit dem Admin-Testkonto im Browser und einem Nicht-Admin-Testkonto per `curl`. Keine Lasttests, höchstens wenige Fehlversuche gegen Testkonten. Geheimnisse stehen nur als Platzhalter da. Schwere: kritisch = fremde Daten lesbar oder änderbar oder Anmeldung umgehbar, dann hoch, mittel, niedrig.

| ID | Bereich | Schwere | Beobachtung mit Beleg | Erwartung / Empfehlung | Nachstellen |
|---|---|---|---|---|---|
| S01 | Betrieb | mittel | Alle Python-Container laufen als **root**, ohne `no-new-privileges`, `cap_drop` oder `read_only`. Das gilt auch für `web-api` (vom LAN erreichbar) und `depot-gateway` (verarbeitet PIN/TAN, hält `BANK_STATE_KEY`). Beleg: `docker exec value-analyzer-local-web-api id` liefert `uid=0(root)`, ebenso bei `depot-gateway`. `docker inspect` zeigt `User=` (leer), `SecurityOpt=[]`, `CapDrop=[]` und `ReadonlyRootfs=false`. Das `Dockerfile` hat keine `USER`-Zeile. `docker-compose.yml` (NAS) setzt keine dieser Optionen, die NAS-Images kommen aus denselben Stufen. Nur `frontend` läuft als uid 101 (nginx-unprivileged). | Im `Dockerfile` (`service-base`, `base`) einen Nutzer ohne Rechte anlegen und `USER` setzen. In `docker-compose.yml` je Dienst `security_opt: ["no-new-privileges:true"]` und `cap_drop: [ALL]` setzen, wo möglich auch `read_only: true` mit `tmpfs: /tmp`. Danach `make check-j4125` und E2E. | `docker exec <container> id`; `docker inspect -f '{{.Config.User}} {{.HostConfig.SecurityOpt}} {{.HostConfig.CapDrop}} {{.HostConfig.ReadonlyRootfs}}' <container>` |
| S02 | Betrieb | mittel | Das Runbook zu HTTPS (`betrieb-synology.md`, Abschnitt Reverse-Proxy) beschränkt den DSM-Reverse-Proxy (Port 443) nicht auf das LAN. Regel 4 aus ADR-0007 („Firewall nur eigenes Subnetz“) nennt nur Port 8080, und der ist seit D1.5 ohnehin nur noch an 127.0.0.1 gebunden. Bei der Variante „Let's Encrypt/DDNS“ löst der Name öffentlich auf. Leitet der Router 443 weiter (etwa für andere DSM-Dienste), ist die Anmeldeseite aus dem Internet erreichbar. Es gibt dann nur Passwort und Kontosperre, keinen zweiten Faktor. *Konfigurationslücke aus der Doku, nicht dynamisch belegt (keine NAS).* | Im Runbook ergänzen: im DSM-Reverse-Proxy ein **Zugriffssteuerungsprofil** „nur LAN-Subnetz“ und/oder eine Firewall-Regel 443 → nur LAN. Im Router 443 nicht weiterleiten. ADR-0007 Regel 4 auf 443 umschreiben. Mittelfristig 2FA (in Planung). | `docs/architecture/betrieb-synology.md` Z. 88–120 lesen; ADR-0007 Z. 28 |
| S03 | AuthN | niedrig | **Die Sperre je IP-Adresse lässt sich per `X-Forwarded-For` umgehen**, wenn Port 8080 direkt erreicht wird. Lokal kommt jeder Client über das Docker-Gateway `172.21.0.1`, das in `VA_TRUSTED_PROXY=172.16.0.0/12` liegt. nginx übernimmt deshalb die mitgeschickte Adresse. Beleg: `POST /api/v1/auth/login` mit `X-Forwarded-For: 10.99.99.98` steht in `identity.login_event` mit `ip=10.99.99.98`. Nach 5 Fehlversuchen von „10.99.99.99“ gab es für einen neuen Namen von dort 429, von „10.99.99.96“ aber 401 (nicht gesperrt). Zusätzlich setzt laut SQL `_FAILURES` (`identity_store.py`) **jede erfolgreiche Anmeldung von derselben IP** den IP-Zähler zurück: Mit einem eigenen Konto kann man ihn zwischendurch leeren. Die Sperre je Konto (5 je 15 Min.) greift in beiden Fällen weiter. Auf der NAS hängt der DSM-Proxy die echte Adresse an, nginx nimmt die letzte. Das Runbook warnt vor `UI_LAN_BIND`. | Die NAS ist bei richtiger Konfiguration nicht betroffen. Empfehlung: `VA_TRUSTED_PROXY` auf die konkrete Gateway-Adresse des Compose-Netzes festlegen statt /12. Im lokalen Stack (`docker-compose.local.yml`) `set_real_ip_from` nicht auf 172.16.0.0/12 setzen. Den IP-Zähler nicht durch Erfolge *anderer* Konten zurücksetzen. | `curl -H 'X-Forwarded-For: 10.99.99.98' -H 'Origin: http://localhost:8080' -H 'Content-Type: application/json' --data '{"username":"zz-x","password":"<falsch>"}' http://localhost:8080/api/v1/auth/login`, dann `select ip from identity.login_event order by id desc limit 1` |
| S04 | AuthN | niedrig | **Gezielte Aussperrung möglich:** Wer im LAN den Benutzernamen kennt (etwa den des Admins), sperrt das Konto mit 5 falschen Passwörtern für 15 Minuten. Auch das richtige Passwort gibt dann 429, von jeder IP. Beleg: `sec-test` nach 5× falsch → richtiges Passwort von 10.99.99.99 **und** von 10.99.99.97 ergibt `429`, `Retry-After: 900`. Ein Admin kann die Sperre nicht aufheben, auch ein Einmal-Passwort (`reset-password`) hebt sie nicht auf, denn der Zähler zählt Fehlversuche seit dem letzten Erfolg. Bestehende Sitzungen bleiben gültig (geprüft: `GET /me` → 200). | Bekannter Zielkonflikt, nach NUT-06 so gewollt. Empfehlung: Sperre je Konto nur für die auslösende IP, oder ansteigende Wartezeit statt fester Sperre. Dazu eine Entsperr-Aktion für Admins und eine Meldung im UI/Log bei Sperre eines Admin-Kontos. | 5× `POST /api/v1/auth/login` mit falschem Passwort für ein Testkonto, dann mit richtigem Passwort → 429 |
| S05 | Fehler | niedrig | **HTTP 500 bei IDs ≤ 0 oder > 2^63−1.** Beleg (als `sec-test`): `GET /api/v1/depots/0`, `/depots/-1`, `/depots/-1/holdings`, `/depots/-1/holdings/csv`, `/digests/0`, `/digests/-1`, `/digests/9223372036854775808`, `/reports/-1`, `/scoring/profiles/-1` und `/report-subscriptions/9223372036854775808` ergeben jeweils `500 Internal Server Error`. Die Antwort enthält nur diesen Text, also **kein Stacktrace nach außen**. Im Log des web-api stehen Tracebacks (`pydantic ValidationError for DepotRefRequestV1/DigestRequestV1/…`, `psycopg NumericValueOutOfRange: bigint out of range`, über RPC von scoring als `RuntimeError: scoring: internal: DataError …`). Uneinheitlich: `/runs/-1`, `/ranking/-1` und `/report-subscriptions/-1` ergeben 404, `/bank/connections/0/accounts` ergibt 422 (`Path(ge=1)`). | Pfad-IDs überall wie bei `bank` als `Annotated[int, Path(ge=1, le=2**63-1)]` typisieren: 422 statt 500, kein Log-Rauschen. Alternativ Validierungsfehler der RPC-Verträge als 404 abbilden. | `curl -b <SESSION> http://localhost:8080/api/v1/depots/-1` → 500; `docker logs value-analyzer-local-web-api` |
| S06 | Header | niedrig | API-Antworten mit persönlichen Daten haben **kein `Cache-Control`**. Beleg: Kopfzeilen von `GET /api/v1/me`, `/me/export` (Download aller eigenen Daten), `/me/sessions`, `/depots` und `/reports/1/csv` enthalten nur `Content-Type` und `X-Content-Type-Options`, weder `Cache-Control` noch `Pragma`. | Für `/api/` in nginx `add_header Cache-Control "no-store" always;` (wegen der Header-Vererbung in nginx im `server`-Block für `/api/` oder per Middleware im web-api), mindestens für `/me*`, `/depots*`, `/bank*`, `/digests*`, `/report-subscriptions*`. | `curl -s -D - -o /dev/null -b <SESSION> http://localhost:8080/api/v1/me/export` |
| S07 | Header | niedrig | Es fehlen `Permissions-Policy`, `Cross-Origin-Opener-Policy` und `Cross-Origin-Resource-Policy`. Die CSP erlaubt `style-src 'unsafe-inline'` (für Angular und die Mail im iframe nötig). HSTS fehlt lokal, auf der NAS setzt es laut Runbook der DSM-Proxy („HSTS aktivieren“), das ist in Ordnung. Vorhanden und richtig: CSP mit `script-src 'self'`, `frame-ancestors 'none'`, `base-uri 'self'`, `form-action 'self'`, außerdem `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: same-origin`, `server_tokens off`. | In `frontend/nginx/default.conf.template` ergänzen: `Permissions-Policy "camera=(), microphone=(), geolocation=(), payment=(), usb=()"`, `Cross-Origin-Opener-Policy "same-origin"`, `Cross-Origin-Resource-Policy "same-origin"`. Nach der Prüfung auf der NAS HSTS am DSM-Proxy kontrollieren. | `curl -sI http://localhost:8080/` |
| S08 | Eingaben | niedrig | **Steuerzeichen (CR/LF) in Depotnamen werden gespeichert** und landen im Betreff der Depotbericht-Mail. Beleg: `PUT /api/v1/depots/5` mit `"name":"SEC-Test\r\nBcc: probe@example.invalid"` → 200. Die Vorschau des Abos liefert `subject` mit `\r\n`. **Eine Header-Injection gibt es nicht:** `EmailMessage` (policy default) wirft `ValueError: Header values may not contain linefeed…` (lokal mit Python geprüft). *Vermutung:* Der Versand des eigenen Berichts scheitert dann, es trifft also nur den Nutzer selbst. Nicht mit echtem Versand geprüft. Ein Log-Eintrag mit dem Betreff (`Mail versendet: %s`) wäre ein Weg für Log-Fälschung, wird aber wegen des Fehlers vorher nicht erreicht. | In `UpdateDepot`/`CreateDepot` (und bei Notizen, Abo- und Verbindungsnamen) Steuerzeichen außer Tab ablehnen (Pattern oder Validator). Im Betreff zusätzlich Zeilenumbrüche durch Leerzeichen ersetzen. | Depot umbenennen wie beschrieben, dann `POST /api/v1/report-subscriptions/<id>/preview` |
| S09 | Sitzung | niedrig | Das Sitzungs-Cookie ist **dauerhaft**: `Max-Age=2592000` (30 Tage, gleich der absoluten Laufzeit). Es überlebt also das Schließen des Browsers, auf einem geteilten Gerät bleibt man angemeldet, bis 12 h ohne Aktivität vergehen. Eine neue Anmeldung beendet ältere Sitzungen desselben Kontos nicht (gesehen: `sichtung` hat zwei aktive Sitzungen). Einzelne Sitzungen lassen sich im UI nicht beenden, nur „Überall abmelden“. Sonst korrekt: `HttpOnly`, `SameSite=Strict`, `Path=/`; ohne `Secure` nur wegen `WEB_API_COOKIE_SECURE=false` (lokal), auf der NAS `__Host-va_session` mit `Secure` (Code `settings.cookie_name`). | Ein Sitzungs-Cookie ohne `Max-Age` erwägen, oder eine Option „angemeldet bleiben“. In der Sitzungsliste einzelne Sitzungen beenden lassen, mit Anzeige der IP. | `curl -D - … /api/v1/auth/login` → `set-cookie: va_session=<SESSION>; HttpOnly; Max-Age=2592000; Path=/; SameSite=strict` |
| S10 | Betrieb | niedrig | **Das Bestätigungs-Token der Mail-Adresse steht im Query-String** (`/confirm-email?token=<TOKEN>`). nginx schreibt Anfragen mit Query-String ins Access-Log. Beleg: `docker logs value-analyzer-local-frontend` zeigt `GET /api/v1/securities/search?q=SAP`. Damit landet das Token im Log von `frontend`, sobald jemand den Link öffnet. Das widerspricht Sicherheitsregel 7 („Tokens nie loggen“). Gemildert wird es dadurch, dass das Token nur einmal gilt (zweites `confirm-email` → 400), höchstens 24 h, und `Referrer-Policy: same-origin` gesetzt ist. | Token im Fragment übergeben (`/confirm-email#token=…`, kommt nicht beim Server an). Oder in nginx für `/confirm-email` ein eigenes `log_format` ohne `$args` bzw. `access_log off`. | Mail-Adresse ändern, Link aus Mailpit öffnen, `docker logs value-analyzer-local-frontend \| grep confirm-email` |
| S11 | AuthN | niedrig | Ohne Anmeldung sind erreichbar: `GET /api/v1/health` (gibt `version: 0.3.0` und `auth_required` aus), `GET /api/v1/openapi.json` (158 kB, alle Endpunkte) und `GET /api/docs` (Swagger-HTML, lädt sein Skript von einem externen CDN, die CSP blockt es in nginx). Laut NUT-09 ist das gewollt („API-Beschreibung, keine Daten“). | In Ordnung, solange nur im LAN. Empfehlung: Swagger (`docs_url`) im Betrieb abschalten, denn es verweist auf ein externes CDN. Die Version im Health nur angemeldet zeigen. | `curl http://localhost:8080/api/v1/health`, `curl -o /dev/null -w '%{http_code}' http://localhost:8080/api/docs` |
| S12 | Betrieb | niedrig | Die Platzhalter aus `.env.example` (`POSTGRES_PASSWORD=bitte-aendern-owner`, `VA_*_PASSWORD=bitte-aendern-*`, `NATS_*_PASSWORD=bitte-aendern-nats-*`) prüft beim Start niemand. Compose verlangt mit `:?` nur, dass sie gesetzt sind. Die `*_RPC_KEY` sind geschützt (`MIN_KEY_LENGTH=32`, `bitte-aendern` ist zu kurz → 503 bzw. Abbruch). Das Risiko ist gering, weil DB und NATS auf der NAS nicht im LAN liegen (DB nur `127.0.0.1:5432`, NATS ohne Port). | `migrate` oder `make up` mit einer Prüfung versehen: Abbruch bei Werten, die mit `bitte-aendern` beginnen oder kürzer als 16 Zeichen sind. Im Runbook auf `openssl rand -base64 32` hinweisen. | `grep bitte-aendern .env` auf der NAS |
| S13 | AuthN | niedrig | Passwortregeln (Code `identity/domain.py`): mindestens 12 Zeichen, höchstens 1024, nicht der Benutzername, nicht ein einziges Zeichen, Blockliste mit **nur 32 Einträgen**. Laut Code ginge etwa `aaaaaaaaaaab` oder `Dezember2026`. Hash: scrypt (N=2^17, r=8), höchstens 2 zugleich. Das entspricht NUT-05, ist aber schwach gegen Wörterbuch-Passwörter. *Aus dem Code, nicht dynamisch geprüft* (kein Konto mit schwachem Passwort angelegt). | Größere Blockliste mitliefern (etwa die 10.000 häufigsten aus SecLists, offline) oder eine einfache Prüfung der Zeichenvielfalt bzw. Entropie. Mit 2FA (geplant) wird das weniger wichtig. | `password_problems("aaaaaaaaaaab")` → `[]` |

### B: Ohne Befund geprüft

1. **Authentifizierung jedes Endpunkts:** Alle 79 Operationen aus `tests/golden/openapi/v1.json`
   wurden ohne Cookie über nginx aufgerufen. Schreibende Anfragen gingen mit ungültigem Body und
   IDs 999999. Offen sind nur `GET /health`, `GET /auth/session` (`{"user":null}`),
   `POST /auth/login`, `POST /auth/logout`, `POST /auth/confirm-email` (422 ohne Body) und die
   API-Doku, genau wie in NUT-09. Alle anderen geben `401 Nicht angemeldet`, und zwar vor der
   Prüfung des Bodys. Mit Einmal-Passwort gilt: `GET /me` → 200, `GET /depots` → 403 „Bitte zuerst
   das Einmal-Passwort … ersetzen“. `/ws` ohne Cookie gibt 403, mit fremdem `Origin` 403, ohne
   `Origin` 403.
2. **Autorisierung und Datentrennung** (als Nicht-Admin `sec-test`, id 7):
   - `GET /admin/users` gibt 403. `POST /admin/users`, `…/5/disable` und `…/5/reset-password`
     geben 403.
   - `POST /runs`, `PUT /scoring/profiles/1` und `POST /scoring/profiles/{id}/activate` geben 403
     „Nur fuer Admins“, und zwar schon vor der Prüfung des Bodys. Es wurde nichts ausgelöst.
   - Die Depots 1–8 und 999999 (davon gehören 1–4 `sichtung`) geben bei `GET`, `analysis`,
     `hints`, `hint-params`, `history`, `holdings`, `holdings/csv`, `news`, `comparison` und
     `target-allocation` jeweils `404 Depot nicht gefunden`. Fremd und nicht vorhanden sehen
     gleich aus, wie NUT-09 verlangt.
   - Schreibversuche auf die Depots 2 und 3 von `sichtung` gaben alle 404: `PUT` (Name),
     `PUT holdings` (If-Match 0), `PUT hint-params`, `PUT target-allocation`, `news/read`,
     `hints/…/ack`, `import/preview`, `bank-link`, `archive` und `restore`. In der DB ist danach
     keine neue Zeile dazugekommen: Die letzten Einträge in `depot_status`, `depot_version` und
     `holding_snapshot` für die Depots 2 und 3 sind von 17:40 bzw. 17:52 Uhr, also vor dem Test.
   - Die Abos 1–8 (Abo 1 gehört `sichtung`) geben bei `GET`, `preview` und `pause` jeweils 404.
     Die Berichte 1–8 im Archiv geben bei `GET /digests/{id}` 404.
   - Ein Abo mit fremdem Depot (`depot_ids:[2]`) gibt 422 „Kein eigenes Depot: 2“.
   - Die Bankverbindung `/bank/connections/1/accounts` gibt 404. Lokal gibt es keine
     Bankverbindungen.
   - Am WebSocket bekommt `sec-test` für `user:5` und `user:1` jeweils `forbidden`. `user:7`
     (das eigene Topic) geht. Unbekannte Topics wie `depot:2` gibt `bad_request`. Eine Nachricht
     über 4 KB schließt die Verbindung mit 1009.
   - Globale Daten (Ranking, Läufe, Mail-Reports, Profile ansehen, `scoring/preview`) sind für
     Nutzer lesbar. Das ist laut Rollentabelle so gewollt.
   - In der DB darf `va_read` die Schemas `identity`, `portfolio` und `bank` nicht lesen
     (pgweb: `permission denied for schema …`).
3. **Sitzung und Cookie:**
   - Flags: `HttpOnly`, `SameSite=strict`, `Path=/` (Max-Age siehe S09). Das Cookie ist für
     JavaScript nicht sichtbar.
   - Session-Fixation: Ein Login mit vorgegebenem Cookie `va_session=attackerchosen123` setzt
     eine neue, zufällige ID (43 Zeichen, 256 Bit). In der DB steht nur ihr SHA-256.
   - Abmelden beendet die Sitzung auf dem Server: Der alte Cookie gibt danach bei `GET /me` 401,
     am WebSocket 403. Andere Sitzungen bleiben gültig.
   - Die Sitzungsliste (`GET /me/sessions`, UI „Konto → Sitzungen“) zeigt Gerät, Anmeldung,
     letzte Aktivität, Ende und die aktuelle Sitzung, ohne die IDs.
   - Abläufe laut Code: 12 h ohne Aktivität, höchstens 30 Tage. „Zuletzt gesehen“ wird höchstens
     alle 10 Minuten geschrieben. Der WebSocket prüft die Sitzung alle 60 s ohne zu verlängern und
     trennt mit 4401.
   - Ein Passwortwechsel beendet die anderen Sitzungen. Deaktivieren und Einmal-Passwort setzen
     beenden alle Sitzungen des Kontos.
   - Der Datenexport (`/me/export`) enthält keine Hashes, weder SHA-256 noch scrypt.
4. **CSRF:**
   - Ein `PUT /me/profile` mit `Origin: http://evil.example`, `Origin: null` oder
     `Origin: http://localhost:8080@evil.example` gibt 403.
   - `text/plain`, `application/x-www-form-urlencoded` und `multipart` geben 415, auch ohne
     `Origin`.
   - `POST /auth/login` und `POST /auth/logout` mit fremdem `Origin` geben 403. Der Logout wurde
     nicht ausgeführt.
   - Ohne `Origin` und mit JSON geht die Anfrage durch. Das ist gewollt, für curl und Skripte. Ein
     Browser schickt bei schreibenden Anfragen von fremden Seiten immer `Origin`, und das Cookie ist
     `SameSite=Strict`.
   - Der CORS-Preflight von fremder Herkunft gibt 405 ohne `Access-Control-*`.
   - Anmerkung: Das Schema wird nicht verglichen. `Origin: https://localhost:8080` wird bei
     `Host: localhost:8080` angenommen. Ausnutzbar ist das nicht.
5. **Login-Schutz:**
   - Unbekannter Name und falsches Passwort geben dieselbe Antwort (`401 Benutzername oder
     Passwort falsch`) und brauchen gleich lange (0,42–0,43 s gegenüber 0,43–0,47 s). Ein
     deaktiviertes Konto prüft laut Code ebenfalls den Hash.
   - Die Sperre greift nach 5 Fehlversuchen je Konto und je IP (429, `Retry-After: 900`). Sie gilt
     auch für bekannte und unbekannte Namen gleich, verrät also keine Konten.
   - Benutzte Fehlversuche: 9 mit Hash-Prüfung, 3 trafen schon die Sperre. Nur Testnamen
     (`sec-test`, `zz-nouser-sec`, `zz-nouser-sec2`) und gefälschte Test-IPs (10.99.99.x), damit
     die gemeinsame Gateway-IP nicht gesperrt wird.
   - Das Einmal-Passwort entsteht im Browser mit `crypto.getRandomValues` und wird nur einmal
     angezeigt.
6. **Header und Auslieferung:**
   - Die Header-Werte stehen in S07.
   - `Server: nginx` erscheint ohne Version.
   - `/.env`, `/.git/HEAD`, `/.git/config` und `/assets/` liefern nur `index.html` (SPA-Fallback,
     530 Byte). Es gibt keine Source-Maps (`main-*.js.map` → `index.html`) und kein
     Directory-Listing.
   - `/api/redoc` gibt 404.
   - Ein unbekannter `Host` (`evil.example`) wird ohne Antwort geschlossen (nginx 444, Schutz vor
     DNS-Rebinding).
   - Ein Body über dem nginx-Limit (5 MB) gibt 413.
7. **Eingaben und XSS:**
   - Depot 4 (`sichtung`) hat Name, Beschreibung und Notizen mit `<b>fett</b>`,
     `"><svg onload=console.log('xss-probe')>`, `<img src=x onerror=…>`, `{{7*7}}` und `${7*7}`.
     Im UI (`/depots/4`) erscheint alles als Text. Es gibt keine eingeschleusten Elemente
     (`svg[onload]`, `img[onerror]`, `b`: 0), kein `49` und keinen Konsoleneintrag `xss-probe`.
   - Im CSV-Export (`holdings/csv` von Depot 5) sind Formeln entschärft:
     `'=HYPERLINK(…)`, `'@SUM(1+1)`, `'+1-1 …`, `'-2+3…` stehen mit führendem Apostroph und
     korrekt gequotet, auch bei Zeilenumbrüchen.
   - In der Vorschau des Depotberichts (Abo 2 von `sec-test`) sind alle Proben HTML-escaped
     (`&lt;svg onload`, `&lt;b&gt;fett`), ohne `<script`.
   - Die Mail-HTML im UI steht in einem `iframe` mit `sandbox=""`, laut Code im Lauf-Detail und
     im Berichtsarchiv.
   - SQL-Proben in der Suche (`'`, `%`, `_` → 422 Mindestlänge 3; `' OR 1=1--` → 200 mit normalen
     Treffern von Yahoo, kein Fehler), im Symbol (`SAP'.DE` → 404), in der ISIN (422) und in
     `since`/`kinds` (422) zeigen keine Auffälligkeiten.
8. **Fehlermeldungen:** Kaputtes JSON, falsche Typen, ein Name mit 100.000 Zeichen (422,
   `max_length 100`), `If-Match` mit Unsinn (400) oder sehr großer Zahl (409) und überlange Query
   (422) liefern keine Stacktraces und keine internen Pfade. Auf den Passwort-Pfaden wiederholt ein
   422 die Eingaben nicht (Code `PASSWORD_PATHS`). Ausnahme sind die 500er aus S05, auch ohne Leck.
9. **Netz und Betrieb (statisch):**
   - NAS: Nach außen geht nur `frontend` `127.0.0.1:8080` (`UI_LAN_BIND`) und die DB auf
     `127.0.0.1:5432` (`DB_LAN_BIND`). NATS und web-api haben keinen Port.
   - Lokal liegen alle Ports nur auf 127.0.0.1 (8080, 8000, 4222, 5432, 8025, 1025, 8081).
   - NATS hat einen Nutzer je Dienst. RPC-Signaturen haben einen Schlüssel je Dienst, mindestens
     32 Zeichen; gleiche Schlüssel lösen eine Warnung aus.
   - Bank-Abruf: höchstens 3 je Verbindung und Stunde (429).
   - Der WebSocket nimmt nur dieselbe Herkunft oder `WEB_API_ALLOWED_ORIGINS` an (`UI_ORIGINS`).
   - Logs werden geschwärzt (`install_redaction`). Die DB erzwingt „nie löschen“ über Trigger.
10. **Bewertung für die NAS:** Das Runbook regelt TLS am DSM-Proxy, HSTS „aktivieren“,
    `__Host-`-Cookie mit `Secure` (`WEB_API_COOKIE_SECURE` Standard `true`), `UI_ORIGINS`,
    `UI_SERVER_NAMES`, die Proxy-Kette (`$proxy_add_x_forwarded_for`, Port 8080 nur lokal) und die
    Sitzungspflicht (Standard `true`). Es fehlen:
    - die Beschränkung von 443 auf das LAN (S02),
    - Container-Härtung (S01),
    - `Cache-Control: no-store` (S06),
    - eine Prüfung gegen Platzhalter-Passwörter (S12),
    - optional 2FA.

    Nach der Umstellung prüfen:
    - `curl -sI https://<name>/` zeigt `Strict-Transport-Security`.
    - `set-cookie` heißt `__Host-va_session` und hat `Secure`.
    - `http://<nas-ip>:8080` antwortet aus dem LAN nicht.
    - Im Log von `frontend` steht die echte Geräte-IP.

### B: Nicht geprüft

- **TLS, HSTS, DSM-Proxy und die Kette der echten Client-IPs auf der NAS:** Es gibt keine NAS.
  Bewertet ist das nur aus Runbook und Compose.
- **Ablauf nach 12 h ohne Aktivität und nach 30 Tagen:** nur aus dem Code. Ein Test braucht Zeit
  oder eine manipulierte Uhr.
- **Endpunkte der Bank mit echten Verbindungen** (Abruf, TAN, Kontozuordnung): Lokal gibt es keine
  Verbindungen, Bankdaten sind ausgeschlossen. Fremde IDs geben 404, die Logik steht in
  `depot-gateway` (Besitz je `user_id`).
- **Echter Versand** (`send-now`, Mail mit CR/LF im Betreff): bewusst nicht ausgelöst. S08 stützt
  sich auf einen Python-Test von `EmailMessage`.
- **Lauf starten, Profil speichern oder aktivieren als Admin, Nutzerverwaltung von `sichtung`
  ändern:** verboten. Als Nicht-Admin ist nur die Ablehnung belegt.
- **Last und DoS** (etwa viele parallele scrypt-Hashes am Login): verboten. Laut Code laufen
  höchstens 2 Hashes zugleich, und die IP-Sperre bremst.
- **UI-Darstellung als `sec-test`:** In Chrome blieb `sichtung` angemeldet. Die XSS-Proben im UI
  liefen deshalb auf Depot 4 von `sichtung`, die von `sec-test` nur über die API (CSV, Vorschau).
  Das Archiv-Dialogfenster eines Depotberichts wurde im UI nicht geöffnet, nur die Sandbox im Code
  geprüft.
- **Import in fremdem Format** (Portfolio Performance über `depot-gateway`) mit präparierten
  Dateien: nicht geprüft.

## Angelegte Testdaten (nur im lokalen Stack)

Die Datenbank löscht nie, die Testdaten bleiben in `.local/` stehen. Auf der NAS gibt es sie nicht.

- Konten: `sichtung` (Admin, für die Sichtung angelegt, Mail-Adresse `sichtung@example.test`),
  `ui-test` (deaktiviert), `sec-test` (Nutzer, Mail `sec-test@example.test`).
- Depots 2 und 3 („UI-Test …“, Depot und Beobachtungsliste), Depot 4 („SEC-Test …“, XSS-Proben),
  alle von `sichtung`; Depot 5 (XSS- und Formel-Proben) von `sec-test`. Depot 1 blieb unverändert.
- Berichts-Abo 1 (`sichtung`) mit Versand an Mailpit, Abo 2 (`sec-test`, beendet).
- Einträge in `identity.login_event` aus dem Test der Sperren (Testnamen, Test-IPs `10.99.99.x`).
