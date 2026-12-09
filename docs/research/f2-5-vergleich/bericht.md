# Vergleich „Standard“ v1 gegen v2 (F2.5b)

> Stand 09.12.2026. Grundlage ist ein echter Abruf vom 09.12.2026 auf dem Entwicklungsrechner
> (lokaler Stack, `make local-up`/`local-run`, Code von `feat/f2-5b-v2-vergleich` mit Umsatz-Fix
> und dem Rückfall der Netto-Emission auf die Bilanz). Er liegt als Replay-Fixture unter
> `tests/fixtures/replay/2026-12-09_scoring-run-1.json`. Das Skript
> [skripte/vergleich.py](skripte/vergleich.py) bewertet ihn mit dem Code des Produkts zweimal:
> mit der gespeicherten Konfiguration (v1) und mit `standard_v2()` auf derselben Vorlage (v2, wie
> es die Seed-Migration `0037` anlegt). Der User hat den Vergleich am 09.12.2026 abgenommen.

## Kurzfassung

- **Umsatz:** Yahoo liefert die Zeile „Total Revenue“ nicht mehr, nur noch „Operating Revenue“.
  Ohne Fix fehlten bei allen 90 Titeln Umsatz, Margen und F-Score, auch im Wochenlauf mit v1.
  Der Fix steht auch einzeln auf `feat/fix-umsatz-operating-revenue` (`1f4493d`).
- **Netto-Emission:** Die Aktienzahlen von Yahoo sind bei den meisten Titeln veraltet. Ist die
  Reihe zu alt, rechnet market-data die Netto-Emission jetzt aus der Bilanz (Entscheidung des
  Users am 09.12.2026, Möglichkeit A). Damit liegt sie bei 89 von 90 Titeln vor, vorher bei 29.
- **Ergebnis:** v2 bewertet 72 Titel, v1 bewertet 88. Neun Titel stehen in den Top 20 beider
  Profile, die Rangkorrelation liegt bei 0,67. Das passt zur Vorprüfung vom 06.11. (9 Titel, 0,69
  bis 0,73). Versicherer und Immobilien verlassen das Ranking und stehen im Abschnitt
  „Finanzwerte“. Die Autobauer verlieren das Value-Trap-Flag, weil KBV und Shareholder Yield nicht
  mehr zählen. BMW fällt von Rang 13 auf 63, Porsche SE von 1 auf 24.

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

## 2. Netto-Emission aus der Bilanz, wenn die Reihe veraltet ist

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

v2 hat drei Value-Faktoren (EV/EBIT, Kurs/FCF, Netto-Emission). Ein Titel braucht mindestens
die Hälfte davon (`min_value_factor_share` 0,5), also zwei. Nur mit der Reihe hätte v2 deshalb
65 Titel bewertet. Zwölf Titel mit Composite in v1 hätten keinen Value-Score bekommen.

**Entschieden (User, 09.12.2026): Möglichkeit A, Rückfall auf die Bilanz.** Zur Wahl standen
außerdem ein Höchstalter von 365 Tagen (B, 75 Titel) und der Verzicht (C, 65 Titel).

- Ist die Reihe frisch, gilt sie wie bisher.
- Sonst vergleicht `net_share_issuance_from_years` (`va_market_data.domain.metrics`) die
  Aktienzahl der Bilanz („Ordinary Shares Number“, `FiscalYear.shares`) am letzten
  Geschäftsjahresende mit dem Vorjahr.
- Die beiden Stichtage müssen 330 bis 400 Tage auseinanderliegen
  (`ISSUANCE_FISCAL_GAP_DAYS`), ein Rumpfgeschäftsjahr gibt keinen Wert.
- Liegt ein Split dazwischen (Kurshistorie), gibt es keinen Wert, statt einen Sprung als
  Emission zu zählen.
- Der Stichtag ist bis zu gut ein Jahr alt, wie bei den anderen Kennzahlen aus dem Abschluss.

So rechnete auch der Prototyp der [Vorprüfung](../adr-0011-vorpruefung/bericht.md), auf dem die
Annahme von ADR-0011 beruht. Ergebnis: 29 Titel aus der Reihe, die übrigen aus der Bilanz. Es fehlt
nur TKMS, seit Oktober 2025 eigenständig, mit einem Geschäftsjahr. Sieben der zwölf Titel kommen
zurück: Traton, Bayer, Lufthansa, Aurubis, K+S, Suss Microtec und Volkswagen. Bei den übrigen
fünf sind EV/EBIT und Kurs/FCF beide negativ (Abschnitt 3).

## 3. Ergebnis

**Abdeckung** (90 Titel):

| Kennzahl | Titel mit Wert | | Kennzahl | Titel mit Wert |
|---|---:|---|---|---:|
| EV/EBIT | 86 | | ROIC | 88 |
| KBV | 90 | | FCF-Marge | 90 |
| Kurs/FCF | 90 | | Operative Marge | 84 |
| Shareholder Yield | 90 | | Net Debt/EBITDA | 82 |
| Netto-Emission | 89 | | Gewinnstabilität | 89 |
| Momentum | 90 | | F-Score | 77 |
| | | | Accruals | 88 |
| | | | CFO/Bilanzsumme | 88 |

**Ranking:**

| | v1 | v2 |
|---|---:|---:|
| Titel mit Composite | 88 | 72 |
| davon in den Top 20 beider | 9 | |
| davon in den Flop 10 beider | 3 | |
| Rangkorrelation (Spearman) der gemeinsamen Titel | 0,67 | |
| Value-Trap-Flag | 3 | 0 |

**Top 20** (fett: neu gegenüber v1):

| Rang | v1 | v2 |
|---:|---|---|
| 1 | Porsche SE | Fresenius Medical Care |
| 2 | Hannover Rück | Deutsche Telekom |
| 3 | freenet | **Ionos Group** |
| 4 | Fresenius Medical Care | freenet |
| 5 | Münchener Rück | Bilfinger |
| 6 | Bilfinger | **TUI** |
| 7 | Deutsche Telekom | **DHL** |
| 8 | LEG Immobilien | **Zalando** |
| 9 | Allianz | **Siemens Energy** |
| 10 | Krones | **Nemetschek** |
| 11 | Talanx | **Nordex** |
| 12 | Aroundtown | **Ströer** |
| 13 | BMW | Krones |
| 14 | Deutsche Lufthansa | **United Internet** |
| 15 | Henkel | Heidelberg Materials |
| 16 | Heidelberg Materials | Mercedes-Benz Group |
| 17 | Vonovia | **Deutsche Börse** |
| 18 | TAG Immobilien | Fuchs |
| 19 | Mercedes-Benz Group | **GEA Group** |
| 20 | Fuchs | Henkel |

**Flop 10** (Platz 1 ist der schlechteste):

| | v1 | v2 |
|---:|---|---|
| 1 | Auto1 Group | Salzgitter |
| 2 | Delivery Hero | K+S |
| 3 | Sartorius VZ | Volkswagen |
| 4 | Hensoldt | RWE |
| 5 | Infineon | Deutz |
| 6 | Puma | Auto1 Group |
| 7 | K+S | Aumovio |
| 8 | Siltronic | Sartorius VZ |
| 9 | Wacker Chemie | E.ON |
| 10 | Renk Group | BMW |

**Größte Bewegungen** (Rang v1 → v2):

- hoch: Zalando 57 → 8, Ionos Group 52 → 3, Nordex 54 → 11, Bayer 72 → 33, MTU Aero Engines
  70 → 36, Adidas 75 → 42, Hochtief 61 → 32, Deutsche Börse 45 → 17
- runter: BMW 13 → 63, RWE 34 → 69, Volkswagen 36 → 70, Fraport 24 → 50, Porsche SE 1 → 24,
  Lufthansa 14 → 31, Beiersdorf 23 → 38, Traton 49 → 61

**Nur in v1 bewertet** (16 Titel, in v2 kein Titel zusätzlich):

- Finanzwerte unter der Branchenregel, in v2 im Abschnitt „Finanzwerte“ (9): Allianz, Hannover
  Rück, Münchener Rück, Talanx, flatexDEGIRO, LEG Immobilien, Aroundtown, TAG Immobilien,
  Vonovia. Commerzbank und Deutsche Bank haben schon in v1 keinen Composite.
- ohne Value-Score (5): Delivery Hero, Lanxess, Puma, Siltronic und Wacker Chemie. EV/EBIT und
  Kurs/FCF sind negativ, es bleibt nur die Netto-Emission.
- ohne Quality-Score (2): Siemens Healthineers (ohne F-Score, Accruals und CFO/Bilanzsumme) und
  TKMS (ein Geschäftsjahr).

**Value-Trap-Flag:** In v1 tragen es BMW, Mercedes-Benz und Volkswagen (Value hoch, Quality
niedrig). In v2 trägt es kein Titel. Der Grund liegt auf der Value-Seite: Die Autobauer lagen
bei KBV (rund 0,35) und Shareholder Yield (über 10 %) vorn, beide zählen in v2 nicht mehr.

| | Value v1 → v2 | Quality v1 → v2 |
|---|---|---|
| BMW | 0,89 → 0,43 | 0,28 → 0,19 |
| Mercedes-Benz | 0,83 → 0,73 | 0,29 → 0,44 |
| Volkswagen | 0,73 → 0,36 | 0,24 → 0,17 |

BMW und Volkswagen liegen in v2 unter der Value-Schwelle des Flags (0,70), mit schwacher Quality
stehen sie im Flop 10. Mercedes bleibt über der Value-Schwelle, aber die Quality liegt über 0,30.
Auch die neue Regel mit Momentum greift nicht: Das Momentum ist schwach, der F-Score aber 6, die
Regel verlangt höchstens 3.

**Porsche SE** fällt von Rang 1 auf 24: Value 0,90 → 0,73, Quality 0,53 → 0,35. Als Holding hat
sie keinen F-Score.

## Grenzen

- Eine Woche, kein Zeitverlauf.
- Der Abruf lief lokal, nicht auf der NAS. Der Code ist derselbe, die Daten kommen von denselben
  Quellen.
- Die Netto-Emission aus der Bilanz ist bis zu gut ein Jahr alt. Aktienrückkäufe seit dem letzten
  Geschäftsjahresende sieht sie erst mit dem nächsten Abschluss.
