# Vergleich „Standard“ v1 gegen v2 (F2.5b)

> Stand 09.12.2026. Grundlage ist ein echter Abruf vom 09.12.2026 auf dem Entwicklungsrechner
> (lokaler Stack, `make local-up`/`local-run`, Code von `main` plus Umsatz-Fix). Er liegt als
> Replay-Fixture unter `tests/fixtures/replay/2026-12-09_scoring-run-1.json`. Das Skript
> [skripte/vergleich.py](skripte/vergleich.py) bewertet ihn mit dem Code des Produkts zweimal:
> mit der gespeicherten Konfiguration (v1) und mit `standard_v2()` auf derselben Vorlage (v2, wie
> es die Seed-Migration `0037` anlegt). Die Abnahme durch den User steht noch aus.

## Kurzfassung

- **Umsatz:** Yahoo liefert die Zeile „Total Revenue“ nicht mehr, nur noch „Operating Revenue“.
  Ohne Fix fehlten bei allen 90 Titeln Umsatz, Margen und F-Score, auch im Wochenlauf mit v1.
  Der Fix steht auf `feat/fix-umsatz-operating-revenue` (`1f4493d`).
- **Netto-Emission:** Sie liegt nur bei 29 von 90 Titeln vor, weil die Aktienzahlen von Yahoo
  bei den meisten Titeln veraltet sind. Deshalb bewertet v2 nur 65 Titel, v1 bewertet 88. Dazu
  ist eine Entscheidung offen (Abschnitt 2).
- **Ergebnis:** Acht Titel stehen in den Top 20 beider Profile, die Rangkorrelation liegt bei
  0,73. Das entspricht der Vorprüfung vom 06.11. (9 Titel, 0,69 bis 0,73). Versicherer und
  Immobilien verlassen das Ranking und stehen im Abschnitt „Finanzwerte“. Die Autobauer verlieren
  das Value-Trap-Flag, weil KBV und Shareholder Yield nicht mehr zählen. BMW fällt von Rang 13
  auf 55.

## 1. Yahoo liefert „Total Revenue“ nicht mehr

Beim ersten Abruf am 09.12. fehlten bei allen 90 Titeln FCF-Marge, Brutto- und operative Marge,
F-Score und Umsatzwachstum. In der Fixture vom 30.10. waren sie bei 83 bis 90 Titeln vorhanden.
Die Gewinn- und Verlustrechnung von Yahoo hat die Zeile „Total Revenue“ nicht mehr, der Umsatz
steht jetzt unter „Operating Revenue“. Geprüft wurde das an Siemens, BASF, Allianz, Deutsche Bank
und Vonovia, auch in den Quartalsabschlüssen.

Das trifft auch v1: Ohne Fix rechnet der Wochenlauf ohne FCF-Marge und operative Marge, also mit
drei von fünf Quality-Faktoren. Am 09.12. hatten so nur 81 statt 88 Titel einen Composite.

Fix: `FIELD_MAP["revenue"]` kennt „Operating Revenue“ jetzt als weitere Variante. „Total
Revenue“ behält den Vorrang. Danach ist der Umsatz wieder bei allen 90 Titeln da, der F-Score
bei 77. Es fehlen die neun Finanzwerte, Porsche SE, TKMS und Siemens Healthineers.

## 2. Netto-Emission nur bei 29 von 90 Titeln

Die Netto-Emission (F2.2) vergleicht die Aktienzahl am jüngsten Tag der gespeicherten Reihe mit
der ein Jahr davor. Dieser jüngste Tag darf höchstens 120 Tage vor dem Abruf liegen
(`ISSUANCE_MAX_AGE_DAYS`). Die Reihen von Yahoo sind dicht, enden aber bei den meisten Titeln
Monate vor dem Abruf. Volkswagen endet am 19.03.2026, Bayer am 10.03.2026, SAP am 29.07.2026.

| Alter des jüngsten Werts | Titel |
|---|---:|
| bis 120 Tage | 29 |
| 121 bis 180 Tage | 18 |
| 181 bis 270 Tage | 16 |
| 271 bis 365 Tage | 12 |
| über ein Jahr | 15 |

**Folge für v2:** v2 hat drei Value-Faktoren (EV/EBIT, Kurs/FCF, Netto-Emission). Ein Titel
braucht mindestens die Hälfte davon (`min_value_factor_share` 0,5), also zwei. Fehlt die
Netto-Emission und ist EV/EBIT oder Kurs/FCF negativ, bleibt einer übrig, und der Titel bekommt
keinen Value-Score. Das trifft zwölf Titel, die in v1 einen Composite haben: Traton, Bayer,
Delivery Hero, Lufthansa, Lanxess, Aurubis, Puma, K+S, Suss Microtec, Volkswagen, Siltronic und
Wacker Chemie. Bei fünf davon sind EV/EBIT und Kurs/FCF beide negativ: Delivery Hero, Lanxess,
Puma, Siltronic und Wacker Chemie. Sie fallen auch mit vollständiger Netto-Emission heraus.

**Möglichkeiten:**

- **A, Rückfall auf die Bilanz (Empfehlung):** Ist die Reihe veraltet, kommt die Netto-Emission
  aus der Aktienzahl der Bilanz am Geschäftsjahresende gegen das Vorjahr, um Splits bereinigt.
  Die Zahl liest market-data schon für den F-Score (`FiscalYear.shares`, „Ordinary Shares
  Number“). So rechnete auch der Prototyp der [Vorprüfung](../adr-0011-vorpruefung/bericht.md)
  (67 Titel aus der Bilanz), auf dem die Annahme von ADR-0011 beruht. Die Bilanz hat die
  Aktienzahl bei allen 90 Titeln für mindestens zwei Geschäftsjahre. Damit kommen sieben der
  zwölf Titel zurück: Traton, Bayer, Lufthansa, Aurubis, K+S, Suss Microtec und Volkswagen.
  Der Stichtag ist das letzte Geschäftsjahresende, also bis zu gut ein Jahr alt, wie bei den
  anderen Kennzahlen aus dem Abschluss. Aufwand: eine reine Funktion mit Tests in
  `domain.metrics`, die Golden-Files der Kennzahlen, ohne Migration.
- **B, Höchstalter auf 365 Tage:** 75 Titel bekommen einen Wert. Der Stichtag kann dann fast ein
  Jahr alt sein, bei 15 Titeln fehlt der Wert weiter.
- **C, so lassen:** v2 bewertet jede Woche rund 65 Titel. Zwölf Titel, die heute einen Composite
  haben, fehlen in Top und Flop. Sie stehen ohne Composite am Ende der CSV.

## 3. Ergebnis mit der Netto-Emission von heute

Die Zahlen gelten für Möglichkeit C. Mit A oder B ändern sie sich, das Skript rechnet sie dann
neu.

**Abdeckung** (90 Titel):

| Kennzahl | Titel mit Wert | | Kennzahl | Titel mit Wert |
|---|---:|---|---|---:|
| EV/EBIT | 86 | | ROIC | 88 |
| KBV | 90 | | FCF-Marge | 90 |
| Kurs/FCF | 90 | | Operative Marge | 84 |
| Shareholder Yield | 90 | | Net Debt/EBITDA | 82 |
| Netto-Emission | 29 | | Gewinnstabilität | 89 |
| Momentum | 90 | | F-Score | 77 |
| | | | Accruals | 88 |
| | | | CFO/Bilanzsumme | 88 |

**Ranking:**

| | v1 | v2 |
|---|---:|---:|
| Titel mit Composite | 88 | 65 |
| davon in den Top 20 beider | 8 | |
| davon in den Flop 10 beider | 5 | |
| Rangkorrelation (Spearman) der gemeinsamen Titel | 0,73 | |
| Value-Trap-Flag | 3 | 0 |

**Top 20** (fett: neu gegenüber v1):

| Rang | v1 | v2 |
|---:|---|---|
| 1 | Porsche SE | **TUI** |
| 2 | Hannover Rück | Deutsche Telekom |
| 3 | freenet | Bilfinger |
| 4 | Fresenius Medical Care | freenet |
| 5 | Münchener Rück | Fresenius Medical Care |
| 6 | Bilfinger | **Ionos Group** |
| 7 | Deutsche Telekom | Krones |
| 8 | LEG Immobilien | **Ströer** |
| 9 | Allianz | **DHL** |
| 10 | Krones | **Zalando** |
| 11 | Talanx | **Siemens Energy** |
| 12 | Aroundtown | **United Internet** |
| 13 | BMW | **Nordex** |
| 14 | Deutsche Lufthansa | Porsche SE |
| 15 | Henkel | Fuchs |
| 16 | Heidelberg Materials | **Nemetschek** |
| 17 | Vonovia | **Kion Group** |
| 18 | TAG Immobilien | Heidelberg Materials |
| 19 | Mercedes-Benz Group | **Hochtief** |
| 20 | Fuchs | **Deutsche Börse** |

**Flop 10** (Platz 1 ist der schlechteste):

| | v1 | v2 |
|---:|---|---|
| 1 | Renk Group | Renk Group |
| 2 | Wacker Chemie | Merck |
| 3 | Siltronic | Infineon |
| 4 | K+S | RWE |
| 5 | Puma | Sartorius VZ |
| 6 | Infineon | Deutz |
| 7 | Hensoldt | Hensoldt |
| 8 | Sartorius VZ | Aumovio |
| 9 | Delivery Hero | Auto1 Group |
| 10 | Auto1 Group | Salzgitter |

**Größte Bewegungen** (Rang v1 → v2):

- hoch: Zalando 57 → 10, Ionos Group 52 → 6, Hochtief 61 → 19, Nordex 54 → 13, Adidas 75 → 43,
  Thyssenkrupp 64 → 33, Hella 77 → 50, Brenntag 50 → 24
- runter: BMW 13 → 55, RWE 34 → 59, Beiersdorf 23 → 47, Porsche SE 1 → 14, Henkel 15 → 27

**Nur in v1 bewertet** (23 Titel):

- Finanzwerte, in v2 im Abschnitt „Finanzwerte“ (9): Allianz, Hannover Rück, Münchener Rück,
  Talanx, flatexDEGIRO, LEG Immobilien, Aroundtown, TAG Immobilien, Vonovia. Commerzbank und
  Deutsche Bank haben schon in v1 keinen Composite.
- ohne Value-Score (12): siehe Abschnitt 2.
- ohne Quality-Score (2): Siemens Healthineers (ohne F-Score, Accruals und CFO/Bilanzsumme) und
  TKMS (seit Oktober 2025 eigenständig, ein Geschäftsjahr).

**Value-Trap-Flag:** In v1 tragen es BMW, Mercedes-Benz und Volkswagen (Value hoch, Quality
niedrig). In v2 trägt es kein Titel. Der Grund liegt auf der Value-Seite: Die Autobauer lagen
bei KBV (rund 0,35) und Shareholder Yield (über 10 %) vorn, beide zählen in v2 nicht mehr. BMW
fällt beim Value von 0,89 auf 0,46 (Kurs/FCF ist negativ), die Quality sinkt von 0,28 auf 0,19.
Mercedes fällt beim Value von 0,83 auf 0,65, die Quality steigt von 0,29 auf 0,44. Beide liegen
damit unter der Value-Schwelle des Flags (0,70). Volkswagen hat in v2 keinen Composite.

## Grenzen

- Eine Woche, kein Zeitverlauf.
- Die Netto-Emission ist offen (Abschnitt 2), die Zahlen in Abschnitt 3 gelten für Möglichkeit C.
- Der Abruf lief lokal, nicht auf der NAS. Der Code ist derselbe, die Daten kommen von denselben
  Quellen.
