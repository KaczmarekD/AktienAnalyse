# Kontrolllauf nach der UI-Sichtung (12/2026)

> **Stand:** 18.12.2026. Testplan, noch nicht durchgeführt. Er prüft, ob die Pakete aus der
> [UI-Sichtung](2026-12-ui-sichtung.md) vollständig auf `main` gelandet sind und im laufenden Stack
> tun, was sie sollen. Die Ergebnisse kommen in die Spalte „Ergebnis“ (✅, ❌ mit Kxx, ➖ nicht
> prüfbar) und unter [Befunde des Kontrolllaufs](#befunde-des-kontrolllaufs).

## Umfang

| Paket | Befunde | Commits auf `main` | Migration |
|---|---|---|---|
| Wertpapiersuche | Schon behoben (Suche ab 3 Zeichen, ISIN zu Namen) | `6fe4fc7` | – |
| Konto und Anmeldung | F10, F28, F29, F30 (Konten), S04, S09, S13 | `a9e65a4`, `3557595` | 0045 |
| Läufe, Mails, Ranking | F03, F09, F16, F22 (Ranking), F23, F35, F36, F37 | `e46e98a` bis `779dadb` | – |
| Berichte | F04, F05, F06, F15, F17, F25 (Bericht-CSV), F30 (Abo), F33 | `1fc2ee9`, `cb1262d` | – |
| Tooltips und Begriffe | F07, F08, F11, F20, F21, F22 (Glossar), F34 | `9aef5d6`, `b00cf49`, `50d8ad4` | – |
| Sicherheit | S01, S02, S03, S05, S06, S07, S10, S11, S12 | `59d81e1` bis `9b40f1f` | – |
| Depot | F01, F02, F12, F13, F14, F18, F19, F22 (Depot), F24 bis F27, F31, F32, S08 | `c237a7f` bis `0967415` | – |
| D10.2 Streams mit fremden Subjects | – | `2803694` | – |
| D11.1 und D11.2 zweiter Faktor | Plan [D11](../architecture/depot/zweiter-faktor.md) | `4dc7410` (D11.1), `298f429` (D11.2) | 0050 |

Nicht im Umfang: D10.3 (Export seitenweise, in Arbeit) und D11.3 bis D11.6. Die Oberfläche des
zweiten Faktors kommt erst mit D11.4, D11.2 ist nur API.

## Ablauf

Fünf Stufen, in dieser Reihenfolge. Eine Stufe beginnt erst, wenn die vorige grün ist. Stufen 1, 2,
3 und 5 laufen per Skript. Stufe 4 läuft im Browser (Chrome) wie die Sichtung selbst. Der User
entscheidet nur über den optionalen Lauf mit Yahoo (Stufe 3) und über die Befunde.

### Stufe 1: Stand von `main`

| # | Prüfung | Erwartet | Ergebnis |
|---|---|---|---|
| 1.1 | `git merge-base --is-ancestor <sha> origin/main` für jeden Commit der Tabelle oben | alle enthalten | |
| 1.2 | `git branch -r` | nur `main` und die Branches von D10.3 | |
| 1.3 | `uv run alembic heads` | genau ein Kopf (0050, mit D10.3 eventuell 0049 davor) | |
| 1.4 | Roadmap: je Paket ein Eintrag mit Commit | alle abgehakt, keine Verweise auf gelöschte Branches | |
| 1.5 | Befundliste: Status je Befund | jeder Befund nennt sein Paket und den Commit | |

### Stufe 2: Automatische Prüfungen

| # | Prüfung | Erwartet | Ergebnis |
|---|---|---|---|
| 2.1 | CI auf dem Kopf von `main` (alle Jobs, auch Docker-Build, J4125, E2E) | grün | |
| 2.2 | `make check` (lokal, `.env` beiseite) | grün | |
| 2.3 | `make test-db` und `make test-nats` | grün | |
| 2.4 | `make ui-check` und `make api-breaking` | grün, Start-Bundle unter 500 kB | |
| 2.5 | `tests/test_frontend_templates.py` | grün und ohne Ausnahme (`PENDING` entfällt mit Depot) | |
| 2.6 | `make check-j4125` (falls ein Paket Abhängigkeiten geändert hat: D11.1 `fido2`) | grün | |

### Stufe 3: Lokaler Stack aus `main`

Der lokale Stack `value-analyzer-local` wird mit dem Stand von `main` neu gebaut. Die Daten in
`.local/` bleiben, die Migrationen 0045 und 0050 laufen dabei. Vorher absprechen: Der User nutzt
den Stack.

| # | Prüfung | Erwartet | Ergebnis |
|---|---|---|---|
| 3.1 | `.env`: keine Werte `bitte-aendern…`, Ordner `logs/` vorhanden | sonst startet nichts (S12) | |
| 3.2 | `make local-up`, `make local-ui`, Log von `migrate` | 0045 und 0050 angewendet, kein Fehler | |
| 3.3 | `docker ps` | alle Dienste `healthy` | |
| 3.4 | Logs aller Dienste | kein Traceback, kein „Stream … weicht ab“ (D10.2) | |
| 3.5 | Optional: ein Lauf über „Lauf starten“ (Yahoo, etwa 45 Minuten) | Lauf erfolgreich; nötig für F01, F03 und F16 an einem neuen Lauf | |

### Stufe 4: Durchgang im Browser

Angemeldet als lokaler Admin, dazu ein Testkonto ohne Admin für die Konto-Proben. Konsole und
Netzwerk laufen mit: Erwartet sind keine Fehler in der Konsole und keine 5xx.

**Anmeldung, Konto, Nutzer**

| ID | Schritt | Erwartet | Ergebnis |
|---|---|---|---|
| F10 | Abmelden oben rechts | Anmeldeseite sagt „Du bist abgemeldet.“, nicht „Sitzung abgelaufen“; nach falschem Passwort nur die Fehlermeldung | |
| F28 | `/account` mit bestätigter Mail-Adresse | Adresse vollständig lesbar, Status „bestätigt“ sichtbar | |
| S09 | Testkonto in zweitem Browser anmelden, in `/account` → Sitzungen diese Sitzung beenden | Liste zeigt Adresse; die andere Sitzung ist danach abgemeldet | |
| S04 | Testkonto 5× mit falschem Passwort; als Admin in `/admin/users` „Sperre aufheben“ | gesperrt (429), nach Aufheben Anmeldung möglich | |
| S13 | Testkonto: Passwort ändern auf `Dezember2026` | abgelehnt mit Grund (Liste häufiger Passwörter oder Muster) | |
| F29 | „Neues Konto“, Benutzername `UI Test` | Fehler am Feld schon vor dem Absenden, gleicher Regeltext wie der Hinweis | |
| F30 | Testkonto deaktivieren und wieder aktivieren | Spalten der Kontentabelle springen nicht | |

**Läufe und Mails** (Mailpit unter `:8025`)

| ID | Schritt | Erwartet | Ergebnis |
|---|---|---|---|
| F03 | `/runs`, neuer Lauf aus 3.5 | „88 von 90 bewertet, 2 ohne Composite“, Status erfolgreich; alter Lauf #1 behält seinen Status | |
| F16 | Mails in Mailpit | alle mit Präfix `[Value-Analyzer]`, Ranking-Mail mit `[ok 90/90]`, deutschen Sektoren, deutschem Datum, Prozent ohne Umbruch; Bestätigungsmail nennt den Link | |
| F35 | Dialog „Lauf starten“ öffnen, abbrechen | Dauer sichtbar im Dialog, Tooltip am Feld „Mail“ | |

**Ranking und Titel-Detail**

| ID | Schritt | Erwartet | Ergebnis |
|---|---|---|---|
| F09 | `/ranking/999` | „gibt es nicht“ mit Link zum aktuellen Ranking | |
| F22 | Hover auf die Ranking-Suche | Tooltip | |
| F23 | DAX und „SAP“ filtern, Titel öffnen, „← Ranking“ | Adresse `?index=DAX&q=SAP`, Filter danach erhalten | |
| F36 | Netzwerk beim Öffnen von `/instruments/SAP.DE` und `/ranking/1` | `/api/v1/ranking/latest` höchstens einmal je App-Start | |
| F37 | „Spalten“ → EV/EBIT, DAX-Filter umschalten | Faktor steht hinter seinem Teilscore, Spaltenbreiten bleiben | |
| F20 | `/instruments/SAP.DE`, Sensitivitätstabelle | Köpfe „Kapitalkosten“, „7 %“ bis „9 %“ mit Tooltip | |

**Depots** (erst nach dem Merge von Depot; Testdepot und Beobachtungsliste anlegen)

| ID | Schritt | Erwartet | Ergebnis |
|---|---|---|---|
| F01 | Depot mit SAP und Allianz, nach dem Lauf aus 3.5 | Positionen tragen die Scores wie im Ranking; der Name verlinkt auf `/instruments/…` | |
| F02 | Position ohne Kurs | sichtbarer Hinweis, wann Kurse kommen | |
| F12 | „Neues Depot“ → „Anlegen“ ohne Namen, dann Namen tippen | Meldung verschwindet beim Tippen | |
| F13 | Position mit Notiz speichern | Notiz in der Positionsansicht | |
| F14 | „Schwellen“ öffnen, über Regelnamen hovern | jeder Regelname mit Tooltip | |
| F18 | Spaltenkopf „Wert“ der Positionen | eigener Text für den Positionswert | |
| F19 | Editor: ohne Menge speichern, weiteres Wertpapier hinzufügen | Fehler erst nach Berührung, als Fehler erkennbar (rot, `mat-error`) | |
| F22 | Hover auf „Kasse in €“ und „Art“ im Dialog „Neues Depot“ | Tooltip | |
| F24 | Beobachtungsliste anlegen und bearbeiten | Texte ohne Kasse und Mengen, Dialog heißt passend | |
| F25 | Bereich „Datei“, CSV-Export | Hinweis nennt `einheit`; Beträge mit zwei Nachkommastellen | |
| F26 | Beobachtungsliste mit einem Titel speichern, Verlauf | „1 Position“ | |
| F27 | Name in Suche, Positionen, Import-Abgleich, Hinweisen | überall derselbe Anzeigename | |
| F31 | `/depots` | Werte rechtsbündig, Karten einer Reihe gleich hoch | |
| F32 | Neues Depot speichern, archivieren | Platzhalter und Texte stimmig (siehe Befundliste) | |
| F07 | Archiviertes Depot, Hover auf „Umbenennen“, „Schwellen“, „Zielallokation“ | Tooltip nennt den Grund | |
| F11 | Hover auf einen Score in den Positionen | Tooltip ohne Prozent-Lesart | |

**Berichte** (Abo mit Baustein „Markt“)

| ID | Schritt | Erwartet | Ergebnis |
|---|---|---|---|
| F04 | Wochentag „Samstag“ wählen | Tooltip und „Nächster Bericht“ widersprechen sich nicht | |
| F05 | „Vorschau“ und „Jetzt senden“ | Abschnitt „Markt“ oder ein Grund, warum er fehlt; „Ohne Daten“ nennt den richtigen Baustein | |
| F06 | Vorschau mit Zielallokation | Hinweise mit Namen und deutschen Anlageklassen; kein „Wertpapier nicht erkannt“ unter „Erledigt“ | |
| F15 | „Neues Abo“ | einheitliche Felder, Tooltip an jedem Feld und jeder Checkbox | |
| F17 | Konto ohne Mail-Adresse, `/reports` | Warnung mit Link zum Konto, bevor man den Dialog ausfüllt | |
| F25 | CSV-Anhang des Berichts | Beträge mit zwei Nachkommastellen | |
| F30 | Abo pausieren und fortsetzen | Buttons bleiben an ihrem Platz, Rückmeldung verschiebt nichts | |
| F33 | Vorschau oder Archiv-Eintrag öffnen | Mail 70 % der Fensterhöhe, kein waagrechter Scrollbalken | |

**Banken, Profile, Begriffe**

| ID | Schritt | Erwartet | Ergebnis |
|---|---|---|---|
| F08 | `/bank`, Hover auf „Neue Verbindung“ | Tooltip mit Grund, leerer Zustand ohne Aufforderung zur gesperrten Aktion | |
| F21 | Profil bearbeiten | Tooltip an „Erweitert“ und am Regler | |
| F34 | Profil → Versionen | Kommentar ohne Variablennamen | |
| F11 | `/glossary`, Suche „Perzentil“ | „Composite-Perzentil“ und „Faktor-Perzentil“, keine doppelte Definition | |
| F22 | Hover auf die Glossar-Suche | Tooltip | |

**Über alle Seiten**

| # | Prüfung | Erwartet | Ergebnis |
|---|---|---|---|
| 4.1 | Skript je Seite: gesperrte Buttons ohne `disabledInteractive` | keine | |
| 4.2 | Skript je Seite: Bedienelemente, Köpfe, Kennzahlen ohne Tooltip | keine neuen gegenüber der Sichtung | |
| 4.3 | Konsole und Netzwerk über den ganzen Durchgang | keine Fehler, keine 5xx | |

### Stufe 5: Sicherheit

Per `curl` und `docker` gegen den lokalen Stack. Lokal gelten zwei Abweichungen von der NAS:
`VA_TRUSTED_PROXY: none` und `WEB_API_DOCS: "true"`. S03 und S11 werden deshalb zusätzlich im
E2E-Stack geprüft, der wie die NAS eingestellt ist (CI, Stufe 2.1).

| ID | Prüfung | Erwartet | Ergebnis |
|---|---|---|---|
| S01 | `docker exec <dienst> id`; `docker inspect` (User, SecurityOpt, CapDrop, ReadonlyRootfs) | uid 10001, `no-new-privileges`, `cap_drop: ALL`, nur lesbar (`db` und `nats` nur `no-new-privileges`) | |
| S02 | Runbook, Abschnitt Reverse-Proxy; ADR-0007 Regel 4 | Zugriffsprofil „Nur LAN“ und Firewall für 443 beschrieben | |
| S03 | Anmeldung mit `X-Forwarded-For: 10.99.99.98`, dann `identity.login_event` | gespeichert ist die echte Adresse, nicht 10.99.99.98 | |
| S05 | `GET /api/v1/depots/-1`, `/depots/0`, `/digests/9223372036854775808`, `/reports/-1`, `/scoring/profiles/-1` | 404, kein Traceback im Log | |
| S06 | `curl -D -` auf `/api/v1/me` und `/api/v1/me/export` | `Cache-Control: no-store` | |
| S07 | `curl -sI http://localhost:8080/` | `Permissions-Policy`, `Cross-Origin-Opener-Policy`, `Cross-Origin-Resource-Policy` | |
| S08 | Depot per API umbenennen mit `\r\n` im Namen | gespeichert ohne Steuerzeichen | |
| S10 | Bestätigungslink aus Mailpit öffnen, Log von `frontend` | keine Query-Strings im Access-Log | |
| S11 | E2E-Stack bzw. NAS-Einstellung: `/api/docs` | 404; `/health` nennt die Version weiter (bewusst offen) | |
| S12 | Test mit Platzhalter in den Settings (automatisch) | Dienst startet nicht | |

**Gegenprobe aus Teil B der Sichtung** (sollte unverändert halten):

| # | Prüfung | Erwartet | Ergebnis |
|---|---|---|---|
| 5.1 | Alle Operationen aus `tests/golden/openapi/v1.json` ohne Cookie | 401, außer den offenen aus NUT-09 | |
| 5.2 | Fremdes Depot, fremdes Abo, fremder Bericht als Testkonto | 404 | |
| 5.3 | `PUT /me/profile` mit `Origin: http://evil.example` | 403 | |
| 5.4 | Neue Routen: `POST /admin/users/{id}/unlock` als Nicht-Admin, `POST /me/sessions/{key}/revoke` mit fremdem Schlüssel | 403 bzw. 404 | |
| 5.5 | D11.2: Anmeldung eines Kontos ohne Schlüssel | einstufig wie bisher | |

### Optional: Lücken aus der Sichtung

Was die Sichtung nicht prüfen konnte und jetzt ginge: Light-Theme, schmales Fenster (`$compact`,
`$narrow`), Bestätigungslink zweimal öffnen, „Meine Daten herunterladen“ (mit D10.3 erneut).

## Befunde des Kontrolllaufs

| ID | Bezug | Beobachtung | Schwere | Behebung |
|---|---|---|---|---|
| K01 | Stufe 1.4, Tooltips | Der Roadmap-Eintrag „Tooltips und Begriffe“ steht noch auf `[ ]` und nennt den gelöschten Branch `feat/tooltips-begriffe`; „die Berichte stellt `feat/berichte-befunde` um“ ist überholt. Schon vor dem Lauf bekannt. | niedrig | Eintrag mit Commits abhaken |
