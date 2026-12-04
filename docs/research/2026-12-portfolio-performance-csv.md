# Portfolio Performance: CSV-Exporte mit Beständen

> Recherche vom 04.12.2026 für D8 (Datei-Adapter der Bankanbindung, BANK-09).

Geprüft im Quellcode von Portfolio Performance (PP), `master` beim Commit `9f74f80` vom 04.12.2026
(letztes Release [0.90.0][rel] vom 01.11.2026), dazu Handbuch und Forum; englische Texte stehen in
den Dateien ohne `_de`. **[Q]** im Quellcode geprüft, **[F]** nur Forum oder Handbuch, **[A]**
Annahme oder Schluss. Eine echte Exportdatei lag nicht vor.

## Ergebnis in Kürze

- Den Bestand je Wertpapier liefert direkt nur der Tabellen-Export der **Vermögensaufstellung**:
  sichtbare Spalten mit angezeigtem Text, die Spalte ISIN anfangs ausgeblendet. **[Q]**
- Der Assistent „Datei → Exportieren → CSV-Dateien (Comma-separated Values)“ hat feste Köpfe,
  liefert aber nur Buchungen, Stammdaten, Kurse; Bestand = Summe der **Depotumsätze**. **[Q]**
- Alle: UTF-8 ohne BOM, CRLF, eine Kopfzeile; Trennzeichen und Zahlen nach Sprache und Land der
  PP-Einstellung, in Deutschland `;` und `1.234,56`. **[Q]**

## 1. Welche CSV-Exporte es gibt

| Export | Weg und Inhalt | Bestand je ISIN |
|---|---|---|
| Kontoumsätze | Assistent: alle Konten (Ordner, je Konto `<Konto>.csv`) oder ein Konto | nein: Stück nur bei Kauf/Verkauf, ohne Ein-/Auslieferung und Umbuchung |
| Depotumsätze | Assistent: alle Depots (Ordner, `<Depot>.csv`) oder ein Depot | nur durch Summieren (Abschnitt 3) |
| Wertpapiere → Stammdaten | Assistent: alle Wertpapiere der Datei, auch ohne Bestand | nein |
| Wertpapiere → Alle historischen Kurse; Historische Kurse | Assistent: Kurse je Tag | nein |
| Wertpapiere → VINIS-App | Assistent: 14 Summen (Kasse, Einstand, Marktwert, Erträge) | nein |
| Vermögensaufstellung | Berichte → Vermögensaufstellung, „Daten exportieren“; je Depot auch Stammdaten → Depots, Bereich „Vermögensaufstellung“ | ja, direkt |
| Rebalancing einer Klassifizierung | Baum-Export, Kopf `Ebenen 1 … n` (EN `Levels`), dann die Spalten | nur anteilig nach Gewicht |

Quellen **[Q]**: [bundle_de][bundle-de], [ExportSelectionPage][select], [ExportWizard][wizard],
[VINISExporter][vinis], [StatementOfAssetsView][soav], [StatementOfAssetsPane][pane],
[ReBalancingViewer][rebal]. „Alle Wertpapierkurse in die Basiswährung des Portfolios umrechnen“
wirkt nur auf Kurs-Exporte. Das [Handbuch][h-export] nennt noch „All transactions and dividends“
(Datum, ISIN, Name, Typ, Transaktion, Preis, Anzahl, Kommission, Steuern) **[F]**; im Code fehlt
der Eintrag, das Handbuch ist dort veraltet. **[A]**

## 2. Vermögensaufstellung (Tabellen-Export)

**Schreiber** ([TableViewerCSVExporter][table]) **[Q]**:
- Kopf = Text der Tabellenspalten, Zeilen in Anzeigereihenfolge, Zelle = angezeigter Text; nur
  `Bestand` in voller Genauigkeit (bis 8 Nachkommastellen), Datum `yyyy-MM-dd`, Datum mit Zeit
  `yyyy-MM-dd HH:mm:ss`; U+00A0 und U+202F entfernt ([TextUtil][text]).
- Nur sichtbare Spalten, ausgeblendete legt [ShowHideColumnHelper][cols] gar nicht an. Forum:
  „Exportiert wird, was angezeigt wird.“ (chirlu, 14.12.2023, [Forum][f-26048]) **[F]**
- Spalten sind umbenennbar („Spalte umbenennen“); eine neu eingeblendete Spalte hängt PP hinten
  an [ShowHideColumnHelper][cols]. Zuordnung also nur über den Namen. **[A]**
- Dateiname `Vermögensaufstellung.csv`, im Depot-Bereich `Vermögensaufstellung <Depot>.csv`.

**Spalten** (Texte [messages_de][ui-de], Sichtbarkeit [StatementOfAssetsViewer][soa]) **[Q]**:

| Kopf DE | Kopf EN | Anfangs | Inhalt |
|---|---|---|---|
| Bestand | Shares | sichtbar | Stück, nur in Wertpapierzeilen |
| Name | Name | sichtbar | Wertpapier, Konto, Kategorie „Aktien (3)“, „Summe“/„Sum“ |
| ISIN, WKN | ISIN, WKN | aus | |
| Symbol | Symbol | sichtbar | Ticker |
| Kurs | Quote | sichtbar | letzter Kurs; bei fremder Währung mit Code (`USD 310,40`) |
| Kursdatum | Date of quote | aus | `yyyy-MM-dd` |
| Marktwert | Market Value | sichtbar | in Basiswährung, ohne Code |
| Anteil in % | Share in % | sichtbar | `52,49`, ohne `%` |
| Einstandskurs | Purchase Price | aus | je Stück, FIFO, ohne Steuern und Gebühren |
| Einstandspreis | Purchase Value | aus | ganze Position, FIFO, mit Steuern und Gebühren |
| Währung | Currency | aus | des Wertpapiers oder Kontos |
| Notiz | Note | sichtbar | einzeilig |

Weitere, alle anfangs aus: Gewinn / Verlust (Profit / Loss), Varianten „(GLD)“/„(MA)“ und
„(Brutto)“/„(gross)“, Wechselkurs, Spalten mit `**` (Basiswährung), Klassifizierungen, Attribute,
Performance, Dividenden. Anfangskopf damit `Bestand;Name;Symbol;Kurs;Marktwert;Anteil in %;Notiz`
bzw. `Shares,Name,Symbol,Quote,Market Value,Share in %,Note` **[A]**. Mit „Bei Geldwerten immer
die Währung anzeigen“ trägt jeder Betrag den Code ([Values][values]). **[Q]**

**Zeilen** ([StatementOfAssetsViewer][soa], [GroupByTaxonomy][group]) **[Q]**:
- Summenzeile oben und unten („Summe“/„Sum“, abschaltbar unter Darstellung). Konten mit Guthaben
  ≠ 0 stehen als Positionen, `Bestand` und ISIN leer.
- Ohne gespeicherte Wahl gilt die erste Klassifizierung der Datei: je oberster Kategorie eine
  Zeile „<Name> (Anzahl)“, dann ihre Positionen, Rest unter „Ohne Klassifizierung“. Mit „(keine)“
  keine Kategoriezeilen. Positionen eingeklappter Kategorien fehlen im Export.
- Gewichtete Zuordnung (ETF 60 % Aktien, 40 % Anleihen) teilt die Position: dasselbe Wertpapier
  mehrfach mit anteiligem Bestand (`SecurityPosition.split`), im [Forum][f-26048] beklagt **[F]**.
- Die Ansicht führt alle Depots zusammen (je Wertpapier eine Zeile); der Filter „Daten nach Depot
  und Referenzkonto filtern“ schränkt ein, die „Portfolio Time Machine“ setzt den Stichtag
  (Standard heute), der nicht in der Datei steht. Der Depot-Bereich zeigt nur das Depot, ohne
  Konten, in der Währung des Referenzkontos [StatementOfAssetsPane][pane].

**Anleihen:** PP kennt keinen Nennwert. Die PDF-Importer buchen Stück = Nennwert / 100 zum
Prozentkurs („Percentage quotation, workaround for bonds“ in [DkbPDFExtractor][dkb], ebenso
comdirect) **[Q]**: 2.000 EUR zu 101,25 % ergeben `Bestand` 20, `Kurs` 101,25, `Marktwert`
2.025,00. Von Hand erfasste Anleihen folgen keiner festen Regel; Nutzer wählen Stück und Kurs so,
dass das Produkt den Kurswert ergibt ([Forum][f-38259], [Forum][f-1537]). **[F]**

## 3. Buchungen und Stammdaten (Assistent)

Kopf der Konto- und Depotumsätze, Reihenfolge fest ([CSVExporter][csvexp], [messages_de][core-de]) **[Q]**:

- DE: `Datum;Typ;Wert;Buchungswährung;Bruttobetrag;Währung Bruttobetrag;Wechselkurs;Gebühren;Steuern;Stück;ISIN;WKN;Ticker-Symbol;Wertpapiername;Notiz`
- EN: `Date,Type,Value,Transaction Currency,Gross Amount,Currency Gross Amount,Exchange Rate,Fees,Taxes,Shares,ISIN,WKN,Ticker Symbol,Security Name,Note`

Inhalt ([CSVExporter][csvexp]) **[Q]**:
- Nach Datum sortiert; `Datum` = `LocalDateTime.toString()`, also `2025-02-03T00:00`, Sekunden
  nur wenn ≠ 0. `Wert` zweistellig, negativ bei Abgängen im Depot ([PortfolioTransaction][pt]) und
  Belastungen im Konto. `Stück` immer positiv; `Gebühren`, `Steuern`, `Stück` bei 0 leer;
  `Bruttobetrag`, `Währung Bruttobetrag`, `Wechselkurs` (4 Stellen) nur bei Fremdwährung.
- `Typ` ([labels_de][labels-de]), Depot: Kauf/Buy, Verkauf/Sell, Einlieferung/Delivery (Inbound),
  Auslieferung/Delivery (Outbound), Umbuchung (Eingang)/Transfer (Inbound), Umbuchung
  (Ausgang)/Transfer (Outbound). Konto: dieselben ohne Ein-/Auslieferung, dazu Einlage/Deposit,
  Entnahme/Withdrawal, Zinsen/Interest, Zinsbelastung/Interest Charge, Dividende/Dividend,
  Gebühren/Fees, Gebührenerstattung/Fees Refund, Steuern/Taxes, Steuerrückerstattung/Tax Refund.
- Kontoumsätze tragen bei Kauf/Verkauf Stück und Wertpapier der Depotbuchung; beide Exporte
  zusammen zählen doppelt. **[A]**
- Bestand aus Depotumsätzen: je ISIN + Stück bei Kauf, Einlieferung, Umbuchung (Eingang), − bei
  Verkauf, Auslieferung, Umbuchung (Ausgang). Ein Aktiensplit ändert die Stückzahl der früheren
  Buchungen ([StockSplitModel][split]), die Summe stimmt also.
- Stammdaten: `ISIN;WKN;Ticker-Symbol;Wertpapiername;Währung;Notiz` (EN `ISIN,WKN,Ticker
  Symbol,Security Name,Currency,Note`), dahinter je Attribut eine Spalte. Kurse: `Datum;Kurs`.

## 4. Technisches Format

| Merkmal | Regel | Quelle |
|---|---|---|
| Zeichensatz | UTF-8 ohne BOM (`OutputStreamWriter` mit `UTF_8`) | [CSVExporter][csvexp], [Tabelle][table] **[Q]** |
| Trennzeichen | `;`, wenn das Dezimaltrennzeichen `,` ist oder das Land CH; sonst `,` | [TextUtil][text] **[Q]** |
| Zahlen | Java-Locale aus Einstellungen → Sprache (Sprache und Land, `osgi.nl`; „Automatisch“ = System): de_DE `1.234,56`, en_US `1,234.56` (dann in `"`) | [LanguagePreferencePage][lang], [Values][values] **[Q]** |
| Tausendertrenner | immer gesetzt; der Tabellen-Export entfernt U+00A0/U+202F (seit 01.07.2025), der Assistent nicht | [TextUtil][text], [Historie][hist] **[Q]** |
| Anführungszeichen | Commons CSV 1.14.1, `CSVFormat.DEFAULT`, Modus MINIMAL: nur bei Trennzeichen, `"`, CR/LF, Beginn mit Zeichen ≤ `#` oder Ende mit Leerraum; leeres erstes Feld als `""`; `"` verdoppelt | [Target][target], [CSVFormat][ccsv] **[Q]** |
| Zeilenende, Kopf | CRLF, auch nach der letzten Zeile; genau eine Kopfzeile | [CSVExporter][csvexp], [Tabelle][table] **[Q]** |
| Datum | Buchungen ISO mit `T`; Kurse und Datumsspalten `yyyy-MM-dd`; sonst wie angezeigt. 2022/2023 im Tabellen-Export korrigiert, ältere Dateien können abweichen **[A]** | [Historie][hist] |
| Diskreter Modus | Beträge und Stück als `***` | [Values][values] **[Q]** |

Im Forum zeigt ein Kontoumsatz-Export `;`, `2021-02-28T00:00`, `-2.000,00`; ein „Â“ in Zahlen über
1000 verschwand mit Sprache „Deutsch“ statt „Automatisch“ ([Forum][f-10110]). **[F]**

## 5. Empfehlung

**Export: Vermögensaufstellung je Depot.** Sie liefert Menge, Kurs, Marktwert und Einstand direkt;
Splits, Teilstücke und Umbuchungen sind verrechnet. **[A]** Für den Nutzer: (1) Berichte →
Vermögensaufstellung, Filter auf das Depot (oder Stammdaten → Depots → Bereich
„Vermögensaufstellung“); (2) „Spalten anzeigen / ausblenden“: Klassifizierung „(keine)“, Spalten
Bestand, Name, ISIN, dazu WKN, Kurs, Kursdatum, Marktwert, Einstandspreis, Währung; (3) Stichtag
„Heute“, diskreter Modus aus, „Daten exportieren“, Datei nicht in Excel speichern.

**Adapter (Vorschlag) [A]:** Spalten über den Kopf zuordnen (DE und EN), ohne `ISIN` oder
`Bestand`/`Shares` ablehnen mit Grund („Spalte ISIN einblenden“). UTF-8 mit BOM-Abzug, sonst
Windows-1252 (nach Excel); Trennzeichen aus der Kopfzeile, Dezimaltrennzeichen aus den Zahlen.
Zeilen mit leerem `Bestand` überspringen (Summen, Kategorien, Konten), je ISIN summieren, Zeile
ohne ISIN als `StatementRejectV1`, Währungscode vor Zahlen abtrennen, `***` ablehnen. Anleihe laut
eigenen Stammdaten: Nennwert = Bestand × 100 (`unit = nominal`), wenn der Kurs ein Prozentkurs sein
kann, sonst Warnung. `as_of` aus dem jüngsten `Kursdatum`, sonst Upload-Tag mit Warnung. Optional
die Depotumsätze am festen Kopf erkennen und summieren.

**Fallstricke:** Sprache und Land ändern Kopf, Trennzeichen und Zahlen; Spalten wählbar,
umbenennbar, umsortiert; ISIN anfangs aus und nicht überall gepflegt; Gesamtansicht statt Depot;
Klassifizierung teilt Positionen; eingeklappte Kategorien fehlen; kein Stichtag in der Datei;
Anleihen als Nennwert / 100; diskreter Modus; Excel ändert Zeichensatz und Trennzeichen.

## Beispiele (synthetisch)

ISINs mit gültiger Prüfziffer, aber erfunden; echte Dateien enden jede Zeile mit CRLF. Erstens
Vermögensaufstellung, de_DE, Klassifizierung „(keine)“, Spalten gewählt und geordnet:

```csv
Bestand;Name;ISIN;Symbol;Kurs;Kursdatum;Marktwert;Anteil in %;Einstandspreis;Notiz
"";Summe;;;;;27.266,78;100,00;19.144,84;
12;Beispiel AG;DE000BEISP04;BSP.DE;180,25;2026-12-03;2.163,00;7,93;1.957,90;
20;4,5 % Muster Anleihe 2030;DE000ANLEI04;;101,25;2026-12-03;2.025,00;7,43;2.015,90;
150,5;Muster World ETF;IE00MUSTER00;MWE.DE;95,10;2026-12-03;14.312,55;52,49;14.299,84;Sparplan
3;Sample Corp.;US0EXAMPLE05;SMPL;USD 310,40;2026-12-02;866,23;3,18;871,20;
"";Verrechnungskonto;;;;;7.900,00;28,97;;
"";Summe;;;;;27.266,78;100,00;19.144,84;
```

Zweitens en_US, Klassifizierung mit ETF zu 60/40, ISIN nachträglich eingeblendet, Summe unten aus:

```csv
Shares,Name,Symbol,Quote,Market Value,Share in %,Note,ISIN
"",Sum,,,"18,500.55",100.00,,
"",Equity (2),,,"10,750.53",58.11,,
12,Example AG,BSP.DE,180.25,"2,163.00",11.69,,DE000BEISP04
90.3,Sample World ETF,MWE.DE,95.10,"8,587.53",46.42,,IE00MUSTER00
"",Bonds (2),,,"7,750.02",41.89,,
20,4.5% Sample Bond 2030,,101.25,"2,025.00",10.95,,DE000ANLEI04
60.2,Sample World ETF,MWE.DE,95.10,"5,725.02",30.95,,IE00MUSTER00
```

Drittens Depotumsätze, de_DE; die Summe je ISIN ergibt den Bestand des ersten Beispiels:

```csv
Datum;Typ;Wert;Buchungswährung;Bruttobetrag;Währung Bruttobetrag;Wechselkurs;Gebühren;Steuern;Stück;ISIN;WKN;Ticker-Symbol;Wertpapiername;Notiz
2025-02-03T00:00;Kauf;1.957,90;EUR;;;;7,90;;12;DE000BEISP04;BEISP0;BSP.DE;Beispiel AG;
2025-06-10T09:31:12;Einlieferung;15.250,00;EUR;;;;;;160,5;IE00MUSTER00;;MWE.DE;Muster World ETF;Übertrag
2026-03-02T00:00;Kauf;2.015,90;EUR;;;;5,90;;20;DE000ANLEI04;ANLEI0;;4,5 % Muster Anleihe 2030;
2026-04-15T00:00;Kauf;871,20;EUR;931,20;USD;0,9302;5,00;;3;US0EXAMPLE05;;SMPL;Sample Corp.;
2026-05-15T00:00;Verkauf;-946,10;EUR;;;;4,90;;10;IE00MUSTER00;;MWE.DE;Muster World ETF;
```

## Offen

- Keine echte Datei geprüft. Der User hat entschieden, D8.2 mit synthetischen Proben nach dem
  Quellcode zu bauen (`services/depot-gateway/tests/test_file_portfolio_performance.py`).
  Eine echte Vermögensaufstellung aus PP 0.90 (de_DE, en_US) wäre die nächste Probe. `Einstandspreis` in Summen- und Kontozeilen
  (geschätzt), Tausendertrenner für de_CH/de_AT und ältere PP-Versionen nicht geprüft.

[rel]: https://github.com/portfolio-performance/portfolio/releases/tag/0.90.0
[bundle-de]: https://github.com/portfolio-performance/portfolio/blob/9f74f806594cd8eb528738c373c993b52b61ee18/name.abuchen.portfolio.bootstrap/OSGI-INF/l10n/bundle_de.properties
[select]: https://github.com/portfolio-performance/portfolio/blob/9f74f806594cd8eb528738c373c993b52b61ee18/name.abuchen.portfolio.ui/src/name/abuchen/portfolio/ui/wizards/datatransfer/ExportSelectionPage.java
[wizard]: https://github.com/portfolio-performance/portfolio/blob/9f74f806594cd8eb528738c373c993b52b61ee18/name.abuchen.portfolio.ui/src/name/abuchen/portfolio/ui/wizards/datatransfer/ExportWizard.java
[vinis]: https://github.com/portfolio-performance/portfolio/blob/9f74f806594cd8eb528738c373c993b52b61ee18/name.abuchen.portfolio/src/name/abuchen/portfolio/datatransfer/csv/exporter/VINISExporter.java
[csvexp]: https://github.com/portfolio-performance/portfolio/blob/9f74f806594cd8eb528738c373c993b52b61ee18/name.abuchen.portfolio/src/name/abuchen/portfolio/datatransfer/csv/exporter/CSVExporter.java
[table]: https://github.com/portfolio-performance/portfolio/blob/9f74f806594cd8eb528738c373c993b52b61ee18/name.abuchen.portfolio.ui/src/name/abuchen/portfolio/ui/util/TableViewerCSVExporter.java
[cols]: https://github.com/portfolio-performance/portfolio/blob/9f74f806594cd8eb528738c373c993b52b61ee18/name.abuchen.portfolio.ui/src/name/abuchen/portfolio/ui/util/viewers/ShowHideColumnHelper.java
[soav]: https://github.com/portfolio-performance/portfolio/blob/9f74f806594cd8eb528738c373c993b52b61ee18/name.abuchen.portfolio.ui/src/name/abuchen/portfolio/ui/views/StatementOfAssetsView.java
[soa]: https://github.com/portfolio-performance/portfolio/blob/9f74f806594cd8eb528738c373c993b52b61ee18/name.abuchen.portfolio.ui/src/name/abuchen/portfolio/ui/views/StatementOfAssetsViewer.java
[pane]: https://github.com/portfolio-performance/portfolio/blob/9f74f806594cd8eb528738c373c993b52b61ee18/name.abuchen.portfolio.ui/src/name/abuchen/portfolio/ui/views/panes/StatementOfAssetsPane.java
[rebal]: https://github.com/portfolio-performance/portfolio/blob/9f74f806594cd8eb528738c373c993b52b61ee18/name.abuchen.portfolio.ui/src/name/abuchen/portfolio/ui/views/taxonomy/ReBalancingViewer.java
[group]: https://github.com/portfolio-performance/portfolio/blob/9f74f806594cd8eb528738c373c993b52b61ee18/name.abuchen.portfolio/src/name/abuchen/portfolio/snapshot/GroupByTaxonomy.java
[ui-de]: https://github.com/portfolio-performance/portfolio/blob/9f74f806594cd8eb528738c373c993b52b61ee18/name.abuchen.portfolio.ui/src/name/abuchen/portfolio/ui/messages_de.properties
[core-de]: https://github.com/portfolio-performance/portfolio/blob/9f74f806594cd8eb528738c373c993b52b61ee18/name.abuchen.portfolio/src/name/abuchen/portfolio/messages_de.properties
[labels-de]: https://github.com/portfolio-performance/portfolio/blob/9f74f806594cd8eb528738c373c993b52b61ee18/name.abuchen.portfolio/src/name/abuchen/portfolio/model/labels_de.properties
[pt]: https://github.com/portfolio-performance/portfolio/blob/9f74f806594cd8eb528738c373c993b52b61ee18/name.abuchen.portfolio/src/name/abuchen/portfolio/model/PortfolioTransaction.java
[split]: https://github.com/portfolio-performance/portfolio/blob/9f74f806594cd8eb528738c373c993b52b61ee18/name.abuchen.portfolio.ui/src/name/abuchen/portfolio/ui/wizards/splits/StockSplitModel.java
[dkb]: https://github.com/portfolio-performance/portfolio/blob/9f74f806594cd8eb528738c373c993b52b61ee18/name.abuchen.portfolio/src/name/abuchen/portfolio/datatransfer/pdf/DkbPDFExtractor.java
[text]: https://github.com/portfolio-performance/portfolio/blob/9f74f806594cd8eb528738c373c993b52b61ee18/name.abuchen.portfolio/src/name/abuchen/portfolio/util/TextUtil.java
[values]: https://github.com/portfolio-performance/portfolio/blob/9f74f806594cd8eb528738c373c993b52b61ee18/name.abuchen.portfolio/src/name/abuchen/portfolio/money/Values.java
[lang]: https://github.com/portfolio-performance/portfolio/blob/9f74f806594cd8eb528738c373c993b52b61ee18/name.abuchen.portfolio.ui/src/name/abuchen/portfolio/ui/preferences/LanguagePreferencePage.java
[target]: https://github.com/portfolio-performance/portfolio/blob/9f74f806594cd8eb528738c373c993b52b61ee18/portfolio-target-definition/portfolio-target-definition.target
[hist]: https://github.com/portfolio-performance/portfolio/commits/master/name.abuchen.portfolio.ui/src/name/abuchen/portfolio/ui/util/TableViewerCSVExporter.java
[ccsv]: https://github.com/apache/commons-csv/blob/rel/commons-csv-1.14.1/src/main/java/org/apache/commons/csv/CSVFormat.java
[h-export]: https://help.portfolio-performance.info/en/reference/file/export/
[f-26048]: https://forum.portfolio-performance.info/t/export-von-depot-auszugen-oder-genauer-portfolio-auszugen/26048
[f-10110]: https://forum.portfolio-performance.info/t/kontoumsaetze-exportieren/10110
[f-38259]: https://forum.portfolio-performance.info/t/kurswerte-in-prozent/38259
[f-1537]: https://forum.portfolio-performance.info/t/verbuchung-von-anleihen/1537
