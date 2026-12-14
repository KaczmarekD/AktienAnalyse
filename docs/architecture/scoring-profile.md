# Scoring-Profile im UI

> **Status:** Phase 2b umgesetzt (31.10.2026): Tabellen (P2b.1), `ScoringProfileParams`
> (P2b.2), und jeder Bewertungslauf rechnet mit dem aktiven Profil und speichert dessen
> Version (P2b.3). Editor mit Vorschau ab Phase 3 (P3.3), siehe [Roadmap](roadmap.md).
> Entscheidung: [ADR-0009](../adr/0009-scoring-profile-in-der-db.md).

## Ziel

Die Gewichtung und die Schwellen des Scorings sollen im UI anpassbar sein, ohne Deployment. Jede
Änderung muss nachvollziehbar und umkehrbar sein, und jedes Ranking muss sich später mit genau
den Parametern reproduzieren lassen, mit denen es entstanden ist.

## Datenmodell

- Profile gehören dem `scoring`-Service.
- Jedes Speichern erzeugt eine **neue, unveränderliche Version**. Genau eine Version ist aktiv,
  und zwar die jüngste Zeile der Aktivierungs-Tabelle ([datenhaltung.md](datenhaltung.md)).
- Jeder Bewertungslauf speichert, mit welcher Profil-Version er gerechnet wurde. Zurückrollen
  heißt: eine ältere Version aktivieren.
- Die heutigen ENV-Werte (`VALUE_WEIGHT`, `QUALITY_WEIGHT`, `MIN_MARKET_CAP`) legen einmalig das
  Profil „Standard“ an. Danach gilt, was in der Datenbank steht.
- **„Standard“ v2** (F2.5, ADR-0011): Die Migration `0037` gibt einem vorhandenen „Standard“ die
  nächste Version. Sie nimmt die Faktoren mit belegter Prämie und schaltet Branchenregel und
  Value-Trap-Regel mit Momentum an (`standard_v2()`, `STANDARD_V2_CHANGES` in
  `va_scoring.domain.profile`). Gewichte, Schwellen und alle anderen Parameter kommen aus der
  Vorlage, der aktiven Version von „Standard“. In einer bestehenden Installation wird v2 nicht von
  selbst aktiv: Du schaltest es im UI ein (entschieden am 07.12.2026). Eine neue Installation legt
  beim ersten Bewertungslauf v1 und v2 an und aktiviert v2 (F2.5b). Zurückrollen heißt: v1
  aktivieren.
- Die Mail nennt im Footer Profil und Version.

## Parameter

Die Standardwerte entsprechen dem heutigen `ScoringConfig`:

| Parameter | Standard | Regel |
|---|---|---|
| `value_weight` | 0.6 | 0–1. Die Quality-Gewichtung ist `1 − value_weight`, im UI ein einziger Schieberegler. Die Normierung in `Settings` entfällt damit. |
| `min_market_cap` | 300 000 000 | ≥ 0 (EUR) |
| `min_value_factor_share` | 0.5 | 0–1: Mindestanteil vorhandener Value-Faktoren |
| `min_quality_factor_share` | 0.5 | 0–1: Mindestanteil vorhandener Quality-Faktoren |
| `value_trap_value_threshold` | 0.70 | 0–1 |
| `value_trap_quality_threshold` | 0.30 | 0–1 |
| `min_factor_count` | 2 | ≥ 1: so viele Faktoren muss ein Titel je Gruppe mindestens haben. Im UI nicht änderbar, steht aber im Profil, damit es das Scoring vollständig beschreibt (seit P2b.1). |
| `drop_negative_value_metrics` | an | negative Multiples aus dem Value-Ranking ausschließen |
| `value_factors` | EV/EBIT, P/B, P/FCF, Shareholder Yield | Teilmenge des Katalogs, mindestens 2 und mindestens `min_factor_count` aktiv. Seit F2.2 enthält der Katalog auch die Netto-Emission (ADR-0011); sie ist standardmäßig aus und behält negative Werte, auch mit `drop_negative_value_metrics`. |
| `quality_factors` | ROIC, FCF-Marge, Operating Margin, Net Debt/EBITDA, Earnings Stability | Teilmenge des Katalogs, mindestens 2 und mindestens `min_factor_count` aktiv. Seit F2.1 enthält der Katalog auch F-Score, Accruals und CFO/Bilanzsumme (ADR-0011); sie sind standardmäßig aus. |
| `industry_rules` | aus | Branchenregel (seit F2.4, ADR-0011): Bei passender Branche zählen EV/EBIT, P/FCF, FCF-Marge, Net Debt/EBITDA, operative Marge und ROIC nicht; die Titel stehen im Abschnitt „Finanzwerte“ der Mail. Erst das Profil v2 (F2.5) schaltet sie an. |
| `industry_prefixes` | Banks, Insurance, Capital Markets, Real Estate, REIT | Anfänge der Yahoo-`industry`, für die die Branchenregel gilt; keine leeren Einträge |
| `cost_of_capital` | 0.08 | 0–0,5 (ohne 0): Kapitalkosten r für das gerechtfertigte KBV (ROE − g) / (r − g) |
| `terminal_growth` | 0.02 | −0,05–0,1: Wachstum g dafür; `cost_of_capital` muss größer sein |
| `trap_momentum_rule` | aus | Value-Trap-Regel mit Momentum (seit F2.3, ADR-0011): Das Flag kommt auch bei Value ≥ `value_trap_value_threshold`, Momentum-Rang ≤ `trap_momentum_max_rank` und F-Score ≤ `trap_fscore_max`. Erst das Profil v2 (F2.5) schaltet sie an. |
| `trap_momentum_max_rank` | 0.30 | 0–1: Perzentilrang des 12-1-Momentums, bis zu dem die Regel greift |
| `trap_fscore_max` | 3 | 0–9: F-Score, bis zu dem die Regel greift |
| `dcf_years` | 10 | 1–30: Jahre mit eigenem Wachstum im Reverse DCF der fundamentalen Anker (seit F3.1); danach gilt `terminal_growth`, abgezinst wird mit `cost_of_capital` |

**Bewusst nicht änderbar** sind der Faktor-Katalog selbst und die Richtung jedes Faktors (ob ein
hoher oder niedriger Wert besser ist). Neue Faktoren bleiben Code-Änderungen nach dem Ablauf in
[CLAUDE.md](../../CLAUDE.md). Das UI zeigt zu jedem Faktor Methodik-Hinweise an, etwa warum das
KGV fehlt oder warum negative Multiples ausgeschlossen werden.

Seit P2b.2 steht das Modell im Code:
[`va_scoring.domain.profile`](../../services/scoring/src/va_scoring/domain/profile.py).

- **`ScoringProfileParams`** (Pydantic):
  - unveränderlich, unbekannte Felder sind ein Fehler,
  - die Grenzen stehen am Feld,
  - die Regel zur Zahl der Faktoren steht im `model_validator`.
- **Faktoren:** als `frozenset` der Literal-Schlüssel `ValueFactorKey` und `QualityFactorKey`.
  Im JSON erscheinen sie als sortierte Liste: gleiche Parameter ergeben denselben Hash.
- **`to_config()`** liefert die `ScoringConfig` für `score()`. Die Faktoren stehen in der
  Reihenfolge des Katalogs, `quality_weight` ist `1 − value_weight`. Für die Standardwerte ist
  sie gleich `ScoringConfig()`.
- **`from_config()`** bildet das Profil „Standard“ aus den ENV-Werten.

## Ablauf im UI

1. **Bearbeiten mit Live-Vorschau:** Jede Änderung im Formular geht nach 300 ms Pause als
   `POST /api/v1/scoring/preview` an das web-api und von dort als `rpc.va.scoring.preview` an
   `scoring`. Zurück kommt das Ranking samt Vergleich mit dem aktiven Profil: Rangänderungen,
   neue oder weggefallene Titel in den Top 20, geänderte Value-Trap-Markierungen. Dabei wird
   nichts gespeichert.
2. **Speichern:** Es entsteht eine neue Version. Das UI sendet per `If-Match` mit, auf welcher
   Version die Änderung beruht. Hat ein anderer Tab inzwischen gespeichert, antwortet der Server
   mit `409`, und das UI bietet Neuladen an.
3. **Aktivieren:** `scoring` hängt eine Aktivierung an und sendet
   `va.scoring.profile.activated`. Der Eventmanager verteilt das per WebSocket an alle offenen
   Tabs. Danach bewertet `scoring` den letzten Snapshot neu (`trigger=rescore`), und das Ranking
   im UI aktualisiert sich live. `notification` ignoriert solche Rescores, es gibt also keine
   zusätzliche Mail.

**Performance:** `score()` braucht für 110 Werte auf einem Ryzen (Zen 3) 8,5 ms (gemessen am
30.09.2026). Auf dem J4125 sind etwa 25–35 ms zu erwarten, die Vorschau wirkt also sofort.

## Validierung aus einer Quelle

Die Regeln stehen genau einmal in Pydantic. Daraus entsteht die Prüfung im Browser automatisch:

```
Pydantic (Field(ge=0, le=1), Literal-Faktoren)
  → OpenAPI (minimum/maximum, enum)
  → @hey-api/openapi-ts mit Zod-v4-Plugin
  → validateStandardSchema() in Angular Signal Forms
```

Browser und Server prüfen damit identisch. Regeln über mehrere Felder hinweg (z. B. „mindestens
2 aktive Faktoren je Gruppe“) stehen im `model_validator` und landen nicht in der
OpenAPI-Beschreibung. Die Vorschau meldet sie als `422`, und das Formular zeigt sie am
passenden Feld an.

## Auswirkungen auf die Konventionen

- „Konfiguration kommt aus Pydantic Settings“ gilt weiter für alles, was vom Deployment abhängt
  (Verbindungen, Secrets, Zeitplan). Die fachlichen Scoring-Parameter wandern in die Profile.
- „Magic Numbers in `scoring.py` gehören in `ScoringConfig`“ wird zu „… gehören in
  `ScoringProfileParams`“. Neue Schwellen bekommen dort einen Standardwert, und bestehende Profile
  erhalten ihn per Migration.
