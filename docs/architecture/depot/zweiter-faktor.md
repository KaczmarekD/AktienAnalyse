# Zweiter Faktor mit YubiKey

> **Status:** Entwurf vom 17.12.2026, am selben Tag vom User angenommen, nichts umgesetzt. Teil der
> [Depot-Spezifikation](README.md), ergänzt [nutzer.md](nutzer.md) (NUT-14). Grundsatzentscheidung:
> [ADR-0015](../../adr/0015-zweiter-faktor-mit-sicherheitsschluessel.md) (akzeptiert 17.12.2026),
> die offenen Fragen sind [entschieden](#offene-fragen). Die Arbeitspakete heißen D11 und werden
> vor dem Start im [Implementierungsplan](../implementierungsplan.md) geschnitten.

## Ausgangslage

Der User will die Anmeldung zusätzlich zum Passwort mit einem YubiKey schützen. Heute gilt
(Stand `origin/main`, `4f6ba55`):

| Was | Heute | Wo |
|---|---|---|
| Passwort | `hashlib.scrypt` (N = 2¹⁷, r = 8, p = 1, 128 MiB), Format `scrypt$n$r$p$salt$hash`, höchstens zwei Hashes zugleich (`HASH_SLOTS`). Mindestens 12 Zeichen, Liste häufiger Passwörter, nicht der Name. Unbekannter Name prüft einen Dummy-Hash. | `va_web_api.identity.domain.PasswordHasher`, `identity.service` |
| Sitzung | Zufällige ID mit 256 Bit im Cookie `__Host-va_session` (`HttpOnly`, `Secure`, `SameSite=Strict`, Pfad `/`; lokal `va_session`). In `identity.session` nur ihr SHA-256. Aktivität in `session_seen` höchstens alle 10 Minuten, Ablauf nach 12 h ohne Aktivität, spätestens nach 30 Tagen. Widerruf als Zeile in `session_revocation`. | `identity.service.IdentityService.login`, `api/auth.py` |
| Sperre | Gezählt aus `login_event`: falsches Passwort und unbekannter Name, je Konto seit dessen letztem Erfolg und je IP seit dem letzten Erfolg dort, höchstens 15 Minuten zurück. Ab 5 gilt 15 Minuten 429, auch mit richtigem Passwort. Beim Passwort ändern zählt ein falsches bisheriges Passwort nur je Konto. Seit der UI-Sichtung (S04) hebt ein Admin die Sperre eines Kontos auf (`login_event` mit Grund `unlocked`, zählt je Konto wie ein Erfolg, je IP nicht). | `domain.LockoutPolicy`, `adapters/postgres/identity_store.py` (`_FAILURES`) |
| Antworten | 401 sagt nicht, was falsch war. Ein 422 wiederholt unter `/auth/`, `/me/`, `/admin/` und `/bank/` keine Eingabe (`PASSWORD_PATHS`). | `api/auth.py`, `main.py` |
| Einmal-Passwort | `must_change`: Alle Endpunkte außer `/me` antworten 403, der WebSocket nimmt nichts an. | `api/auth.current_user` |
| Deaktivieren | `user_status`, widerruft alle Sitzungen des Kontos. | `IdentityService.set_active` |
| Kommandos | `create-user` (Passwort per `getpass` oder `--password-stdin`), `erase-user` (Rolle des Besitzers, Container `value-analyzer`). | `va_web_api.admin` |
| Frontend | `AuthStore` fragt beim Start `/health` und `/auth/session`, Guards je Route, `authInterceptor` macht aus 401 „Sitzung abgelaufen“. Anmelden, Konto und Nutzer laden nach. | `frontend/src/app/shared/auth/`, `login/`, `account/`, `admin/` |
| Betrieb | DSM terminiert TLS für `https://<name>`, nginx übernimmt die Client-Adresse nur vom Proxy, Port 8080 nur auf der NAS. | [betrieb-synology.md](../betrieb-synology.md#https-über-den-reverse-proxy-von-dsm) |
| Tests | `test_authz.py` (Tabellen offen/Admin), E2E-Admin `e2e-admin` per `create-user --password-stdin`, Playwright gegen `http://127.0.0.1:18080`. | `services/web-api/tests/`, `docker/e2e.sh` |

Alle Tabellen in `identity` sind nur zum Anfügen, gültig ist jeweils die jüngste Zeile. Nur die
Rolle `va_identity` liest und schreibt dort.

## Ziel und Abgrenzung

**Ziel:** Ein Konto kann einen oder mehrere YubiKeys als zweiten Faktor registrieren. Danach
braucht die Anmeldung Passwort **und** Schlüssel. Für Admins lässt sich das zur Pflicht machen. Wer
seinen Schlüssel verliert, kommt mit einem Wiederherstellungscode oder über einen Admin wieder
hinein, ohne dass der Schutz für alle anderen leidet.

**Nicht Teil dieses Plans:**
- Anmeldung ohne Passwort (Passkey als einziger Faktor). Das Datenmodell lässt es später zu
  (MFA-14).
- TOTP, SMS oder ein Code per Mail als zweiter Faktor.
- API-Tokens für Skripte.
- „Gerät merken“: Die Sitzung hält ohnehin bis zu 30 Tage.
- Zweiter Faktor beim Abruf der Bank: Dort gibt die Bank selbst frei (TAN in der App).

## Optionen

Ein YubiKey 5 kann alle drei, die Security-Key-Serie nur WebAuthn (FIDO2/U2F).

| Kriterium | **WebAuthn (FIDO2)** | Yubico OTP | TOTP (Yubico Authenticator) |
|---|---|---|---|
| Schutz gegen Phishing | ✅ Der Browser bindet die Antwort an die Herkunft | ❌ Code lässt sich abgreifen und weiterreichen | ❌ wie OTP |
| Geheimnis auf dem Server | ✅ nur öffentliche Schlüssel | AES-Schlüssel (eigener Validierungsserver) oder keiner (YubiCloud) | ❌ gemeinsames Geheimnis, lesbar gespeichert, braucht einen weiteren Schlüssel in der `.env` |
| Internet nötig | ✅ nein | ❌ YubiCloud, sonst ein eigener Validierungsserver | ✅ nein |
| YubiKey-Modelle | ✅ alle mit FIDO2 | nur Serie 5 | nur Serie 5, dazu die App auf jedem Gerät |
| Handy | ✅ NFC oder USB-C (Android, iOS) | NFC, Code als Tastatureingabe | App liest den Schlüssel per NFC |
| Bedienung | Schlüssel berühren | Schlüssel berühren, Code landet im Feld | App öffnen, Code abtippen |
| Uhr der NAS | egal | egal | muss stimmen |
| Bedingungen | sicherer Kontext (HTTPS ohne Zertifikatsfehler oder `localhost`), feste RP-ID | – | – |
| Abhängigkeiten | `fido2` (reines Python) + `cryptography` | HTTP-Client und YubiCloud-Schlüssel | Standardbibliothek + Verschlüsselung |

**Empfehlung: WebAuthn.** Es ist die einzige Option ohne Geheimnis auf dem Server und mit Schutz
gegen Phishing, braucht keinen Dienst im Internet und keine App. Die Bedingungen (HTTPS, fester
Name) erfüllt der Betrieb seit D1.5 ohnehin. Begründung und verworfene Alternativen:
[ADR-0015](../../adr/0015-zweiter-faktor-mit-sicherheitsschluessel.md).

## Randbedingungen

### Sicherer Kontext, RP-ID und Zertifikat

- WebAuthn geht nur in einem sicheren Kontext: HTTPS ohne Zertifikatsfehler oder
  `http://localhost`. Chrome verweigert den Schlüssel auf einer Seite mit Zertifikatsfehler, auch
  wenn man die Warnung weggeklickt hat.
- Die **RP-ID** ist ein Domainname, nie eine IP-Adresse. Jeder Schlüssel gilt nur für seine RP-ID.
  Auf der NAS ist sie der Name des UI (`<name>` aus `https://<name>`, ohne Schema und Port), etwa
  `va.example.de`. Bewusst nicht die übergeordnete Domain (`example.de`): Der Schlüssel soll nur
  hier gelten.
- **Der Name ist danach fest.** Ändert er sich, gilt kein registrierter Schlüssel mehr. Dann braucht
  jedes Konto einen Wiederherstellungscode oder einen Reset. Das Runbook bekommt dafür einen
  Abschnitt.
- **Zertifikat:** Beide Wege aus dem Runbook gehen. Mit eigener Domain und Let's Encrypt ist nichts
  weiter zu tun. Mit eigener CA muss sie auf jedem Gerät vertrauenswürdig sein (auf iOS zusätzlich
  „Volles Vertrauen“ einschalten), sonst bietet der Browser den Schlüssel nicht an. Das ist für
  Handys ein Grund mehr für die eigene Domain (entschieden, Frage 7).
- **Herkunft:** Erlaubt sind nur die Origins aus `WEB_API_ALLOWED_ORIGINS` (auf der NAS
  `UI_ORIGINS=https://<name>`), deren Host die RP-ID ist. Eine eigene Prüffunktion ersetzt die der
  Bibliothek, damit die Liste die einzige Quelle bleibt.
- **Weitere Namen** aus `UI_SERVER_NAMES` (etwa `nas.fritz.box` oder die IP) liefern das UI weiter
  aus, aber ohne Schlüssel. Ein Konto mit Schlüssel meldet sich dort nicht an; das UI sagt, unter
  welcher Adresse es geht.
- **Lokal** (`make local-*`): `http://localhost:8080` ist ein sicherer Kontext, RP-ID `localhost`.
  Über `http://127.0.0.1:8080` geht es nicht (IP-Adresse).
- **E2E-Stack:** Playwright ruft heute `http://127.0.0.1:18080` auf. Die Tests mit Schlüssel
  laufen gegen `http://localhost:18080` (eigener Browser-Kontext, eigenes Cookie), RP-ID
  `localhost`.

### Bibliothek und J4125

- **`fido2`** (python-fido2 von Yubico, 2.3.0 vom 08.12.2026): reines Python, verlangt nur
  `cryptography` (≥ 40, < 54). Der Lock hat `cryptography` 47.0.0 für depot-gateway; es bleibt
  dabei, kein Upgrade nötig. Genutzt wird `fido2.server.Fido2Server` (`register_begin` und
  `…_complete`, `authenticate_begin` und `…_complete`) mit eigener Prüfung der Herkunft.
- Verworfen: `webauthn` (py_webauthn 3.0.1) verlangt `cryptography` ≥ 49, dazu pyOpenSSL, pyasn1 und
  `cbor2` mit C-Erweiterung ([ADR-0015](../../adr/0015-zweiter-faktor-mit-sicherheitsschluessel.md)).
- **Neu im Image des web-api und im App-Image:** `cryptography` (Rust und OpenSSL), `cffi`,
  `pycparser`, `fido2`. Das App-Image hat `cffi` schon über yfinance. `cryptography` besteht die
  Prüfung ohne AVX bereits im Image von depot-gateway.
- `make lock`, dann `make check-j4125`. Die Prüfung des App-Image (`check_imports.py`) importiert
  jede native Erweiterung von selbst; Schritt 3 rechnet zusätzlich eine Prüfung mit ES256 (P-256)
  und Ed25519 wie bei einer Anmeldung.
- import-linter: Nur `va_web_api.adapters.webauthn` importiert `fido2` (wie `python-fints` in
  depot-gateway).
- Vor dem Paket die Versionen erneut prüfen (PyPI), die Angaben hier sind vom 17.12.2026.

### Frontend und CSP

- Im Browser reicht `navigator.credentials.create()` und `.get()`. Kein Paket aus dem Netz, keine
  neue Ausnahme in der CSP (`connect-src 'self'` genügt, der Schlüssel spricht mit dem Browser,
  nicht mit dem Netz). `Permissions-Policy` erlaubt WebAuthn für die eigene Herkunft schon von
  sich aus.
- Die Umwandlung zwischen JSON (base64url) und `ArrayBuffer` macht eine kleine eigene Hilfsdatei.
  `PublicKeyCredential.parseCreationOptionsFromJSON()` und `toJSON()` (WebAuthn Level 3) können
  noch nicht alle Browser.
- Safari verlangt für WebAuthn in der Regel eine Nutzeraktion. Deshalb startet ein Klick („Mit
  Sicherheitsschlüssel bestätigen“) die Abfrage, nicht das Laden der Seite.
- Der Code liegt nur in Seiten, die nachladen (Anmelden, Konto, Nutzer). Das Start-Bundle bleibt
  gleich.

### Datenbank, API und Migration

- Nichts wird gelöscht oder geändert: Registrieren, Umbenennen, Widerrufen, Benutzen sind neue
  Zeilen. Keine neue Ausnahme in `MUTABLE_TABLES`, keine Spalte, die ein `UPDATE` bräuchte. Jede
  neue Tabelle bekommt `protect_table()`.
- Die API ändert sich nur additiv: neue Endpunkte, neue optionale Felder, eine neue Antwort 200 an
  `POST /auth/login`. `make api-breaking` (oasdiff) muss das im Paket bestätigen; eine neue
  Erfolgsantwort gilt dort als Info, nicht als Bruch. Snapshot und Client im selben Commit
  (`make ui-api`).
- **Migration:** die nächste freie Nummer, vorher mit den anderen Sessions abstimmen (0044 hat
  D9.6, Track F nimmt ab 0045). Hier ist keine Nummer reserviert.

## Anforderungen

| ID | Prio | Anforderung |
|---|---|---|
| MFA-01 | Muss | Ein Konto registriert einen oder mehrere Sicherheitsschlüssel (WebAuthn), jeden mit Bezeichnung, höchstens 10 aktive. Derselbe Schlüssel nur einmal (`excludeCredentials`, eindeutige Credential-ID über alle Konten). |
| MFA-02 | Muss | Hat ein Konto mindestens einen aktiven Schlüssel, braucht die Anmeldung nach dem Passwort einen davon oder einen Wiederherstellungscode. Vorher gibt es keine Sitzung. |
| MFA-03 | Muss | Pflicht je Rolle über `WEB_API_SECOND_FACTOR` (`optional`, `admins`, `all`). Ein Konto mit Pflicht ohne Schlüssel darf nach der Anmeldung nur sein Konto bearbeiten (wie das Einmal-Passwort, D1.4), bis ein Schlüssel registriert ist. |
| MFA-04 | Muss | Wiederherstellungscodes: zehn je Satz, je 16 Zeichen Base32 (80 Bit), gespeichert nur als SHA-256, jeder einmal. Der Nutzer bekommt sie einmal als CSV-Datei zum Speichern; sie gelten erst, wenn er das Speichern bestätigt hat. Ein neuer Satz ersetzt den alten. Codes gelten nur, solange ein Schlüssel aktiv ist. |
| MFA-05 | Muss | Den ersten Schlüssel registriert nur, wer das aktuelle Passwort eingibt. Jeder weitere Schlüssel, das Entfernen und neue Codes brauchen eine frische Bestätigung mit einem Schlüssel oder Code in dieser Sitzung (höchstens 10 Minuten alt). |
| MFA-06 | Muss | Fehlversuche im zweiten Schritt zählen für die Sperre wie falsche Passwörter (je Konto und IP, 5 in 15 Minuten). Ein richtiges Passwort allein ist kein Erfolg und setzt den Zähler nicht zurück. |
| MFA-07 | Muss | Reset durch einen Admin im UI (nicht am eigenen Konto) und per Kommando im Container: Alle Schlüssel und Codes des Kontos werden widerrufen, alle seine Sitzungen beendet. |
| MFA-08 | Muss | Prüfprotokoll: wer wann welchen Schlüssel registriert, umbenannt oder entfernt, Codes erzeugt oder benutzt, zurückgesetzt hat, und Auffälligkeiten (Zähler). Der Nutzer sieht das eigene, Admins den Status je Konto. |
| MFA-09 | Muss | Fail closed: Ohne RP-ID oder ohne Bibliothek meldet sich ein Konto mit Schlüssel nicht an (503), nie ohne zweiten Faktor. Pflicht ohne RP-ID verhindert den Start des web-api. |
| MFA-10 | Muss | Keine Codes, Tickets, Challenges oder Antworten des Schlüssels in Logs und Traces. Der Export enthält Schlüssel und Protokoll ohne öffentliche Schlüssel und Hashes; das Löschkommando umfasst alle neuen Tabellen. |
| MFA-11 | Muss | Signaturzähler: Meldet ein Schlüssel einen Zähler über 0, der nicht größer ist als der zuletzt gesehene, wird die Anmeldung abgelehnt und das als „möglicherweise kopiert“ protokolliert (`sign_count_regression`). Hat das Konto einen weiteren aktiven Schlüssel, wird der verdächtige widerrufen (Grund `clone_suspected`); weiter geht es mit dem anderen Schlüssel oder einem Code. Der einzige Schlüssel bleibt (seit D11.2): Sonst schaltete eine einzige gefälschte Antwort den zweiten Faktor ab, und das Konto wäre nur noch mit Passwort geschützt. |
| MFA-12 | Soll | Sicherheitsmeldung per Mail an die bestätigte Adresse: Schlüssel hinzugefügt oder entfernt, Code benutzt, Reset. |
| MFA-13 | Soll | Mit dem ersten Schlüssel, beim Entfernen eines Schlüssels und beim Reset enden alle anderen Sitzungen des Kontos. |
| MFA-14 | Kann | Anmeldung ohne Passwort mit Passkey (auffindbarer Schlüssel mit PIN). Eigenes ADR. |
| MFA-15 | Kann | TOTP als weiterer Faktor. Nicht geplant (siehe Optionen). |
| MFA-16 | Muss | Jede Änderung in der Nutzerverwaltung (anlegen, deaktivieren, aktivieren, Sperre aufheben, Einmal-Passwort, Reset des zweiten Faktors) verlangt jedes Mal das Passwort und den zweiten Faktor des Admins. Die frische Bestätigung aus MFA-05 zählt dafür nicht. Den zweiten Faktor anderer setzt nur zurück, wer dafür seinen eigenen Schlüssel berührt: eigene Challenge je Zielkonto, kein Code (entschieden 19.12.2026). |

## Abläufe

### Anmelden

1. `POST /api/v1/auth/login` mit Name und Passwort, wie heute.
2. Das web-api prüft Sperre, Passwort und Status wie heute. Ein Konto ohne aktiven Schlüssel
   bekommt seine Sitzung wie bisher (204 mit Cookie).
3. Ein Konto mit Schlüssel bekommt **kein** Sitzungs-Cookie, sondern ein Anmelde-Ticket: 256 Bit im
   Cookie `__Host-va_login` (`HttpOnly`, `Secure`, `SameSite=Strict`, Pfad `/`, 5 Minuten; lokal
   `va_login`), in der Datenbank sein SHA-256 mit einer Challenge von 32 Byte. Das Cookie trägt
   `<ID der Challenge>.<Ticket>`: Die ID findet die Zeile, verglichen wird der Hash des Tickets. `login_event`
   bekommt `second_factor_pending`. Antwort 200 mit den Optionen für `navigator.credentials.get`:
   `challenge`, `rpId`, `allowCredentials` (die aktiven Schlüssel des Kontos mit Transporten),
   `userVerification: discouraged`, `timeout` 120 s, `hints: ["security-key"]`.
4. Das UI zeigt „YubiKey einstecken und berühren“; ein Klick startet die Abfrage im Browser.
5. `POST /api/v1/auth/login/second-factor` mit der Antwort des Schlüssels (oder einem
   Wiederherstellungscode), das Ticket kommt als Cookie mit.
6. Das web-api prüft das Ticket (bekannt, nicht abgelaufen, nicht benutzt), dann die Sperre und den
   Status des Kontos (gesperrt 429, deaktiviert wie ein ungültiges Ticket) und vermerkt es als benutzt (Primärschlüssel, auch bei gleichzeitigen Anfragen nur einmal). Dann die
   Antwort: Typ `webauthn.get`, Challenge, Herkunft aus der Liste, Hash der RP-ID, Flag „Nutzer
   anwesend“, Schlüssel gehört dem Konto des Tickets und ist nicht widerrufen, Signatur, Zähler.
7. Erfolg: Nutzung in `webauthn_assertion`, Sitzung wie heute, dazu `session_verification`
   (Methode `webauthn`), `login_event` `ok`. Antwort 204 mit Sitzungs-Cookie, das Ticket-Cookie
   wird gelöscht.
8. Fehlschlag: `login_event` `wrong_second_factor` bzw. `wrong_recovery_code`, Antwort 401. Das
   Ticket ist verbraucht, das UI geht zurück zum Passwort. Unbekanntes oder abgelaufenes Ticket:
   401 „Anmeldung abgelaufen“, ohne Fehlversuch. Bricht der Nutzer im Browser ab, geht keine Anfrage
   raus; er kann es mit demselben Ticket erneut versuchen.

Ob ein Konto einen Schlüssel hat, erfährt nur, wer das richtige Passwort kennt. Name und Passwort
falsch sieht aus wie heute.

### Schlüssel registrieren

1. Konto → „YubiKey hinzufügen“, Bezeichnung (etwa „YubiKey blau“, „Ersatz im Schrank“).
2. `POST /me/second-factor/keys/options`: beim ersten Schlüssel mit dem aktuellen Passwort (falsch
   zählt wie beim Passwort ändern, nur je Konto), sonst mit frischer Bestätigung (ohne sie 428,
   das UI holt sie und versucht es erneut). Antwort: Optionen für `navigator.credentials.create`
   mit `rp` (RP-ID, Name „Value-Analyzer“), `user` (zufälliges Handle des Kontos mit 32 Byte, Name,
   Anzeigename), `challenge`, `pubKeyCredParams` ES256 (−7) und EdDSA (−8), `excludeCredentials`
   (alle aktiven), `authenticatorSelection` (`cross-platform`, `residentKey: discouraged`,
   `userVerification: discouraged`), `attestation: none`, `hints: ["security-key"]`, `timeout`
   120 s, dazu die ID der Challenge (an diese Sitzung gebunden, 5 Minuten, einmal).
3. Der Browser fragt nach dem Schlüssel, der Nutzer berührt ihn.
4. `POST /me/second-factor/keys` mit ID der Challenge, Bezeichnung und Antwort. Geprüft: Typ
   `webauthn.create`, Challenge dieser Sitzung, Herkunft, Hash der RP-ID, Flag „Nutzer anwesend“,
   Format `none`, erlaubter Algorithmus, Credential-ID noch nirgends registriert. Gespeichert:
   Credential-ID, öffentlicher Schlüssel (COSE), Algorithmus, Zähler, AAGUID (falls geliefert,
   nur zur Anzeige), Transporte. Antwort 201.
5. Beim ersten Schlüssel enden alle anderen Sitzungen des Kontos (MFA-13); diese Sitzung gilt als
   bestätigt. Das UI erzeugt gleich danach die Wiederherstellungscodes und empfiehlt einen
   Ersatzschlüssel. Ein Schlüssel genügt (entschieden 17.12.2026); ohne zweiten sind die Codes
   der einzige Weg zurück ohne Admin, das UI sagt das so.

### Frische Bestätigung

Für Änderungen am zweiten Faktor (MFA-05). `POST /me/second-factor/confirm/options` liefert
Optionen wie bei der Anmeldung (Challenge an die Sitzung gebunden), `POST /me/second-factor/confirm`
prüft die Antwort oder einen Code und schreibt `session_verification`. Sie gilt 10 Minuten
(`CONFIRM_WINDOW`). Die Anmeldung mit Schlüssel oder Code zählt als Bestätigung, die nur mit
Passwort nicht. Eine falsche Antwort zählt als Fehlversuch des Kontos (nicht der IP) und ergibt 400,
nicht 401: Das UI liest 401 als abgelaufene Sitzung.

### Bestätigung in der Nutzerverwaltung

Für jede Änderung unter `/admin/users` (MFA-16, seit D11.3). Anders als oben gibt es kein Fenster:
Passwort und zweiter Faktor fahren in der Änderung selbst mit und gelten nur für sie.

1. Das UI fragt in einem Dialog nach dem Passwort des Admins. Hat er einen Schlüssel, holt es
   `POST /me/second-factor/confirm/options` und lässt den Browser den Schlüssel abfragen; statt
   dessen geht ein Wiederherstellungscode.
2. Die Änderung trägt `confirmation` mit `password` und `challenge_id` samt `credential` oder
   `recovery_code`. Der Server prüft zuerst sie, dann ändert er. Die Challenge ist danach
   verbraucht, `session_verification` schreibt er nicht.
3. Fehlt etwas oder stimmt es nicht, ist die Antwort 428 mit dem Grund, und nichts passiert. Der
   Dialog bleibt offen. 400 und 409 heißen wie bisher, dass die Änderung selbst nicht geht.

- **Admin ohne eigenen Schlüssel:** Das Passwort genügt, denn einen zweiten Faktor hat er nicht.
  Das betrifft `optional` und Installationen ohne RP-ID; mit Pflicht kommt er gar nicht bis hierher
  (403, MFA-03). Ausnahme ist der Reset des zweiten Faktors.
- **Reset des zweiten Faktors:** Er hat seine eigene Frage an den Schlüssel,
  `POST /admin/users/{id}/reset-second-factor/options`. Zweck und Zielkonto stecken mit der Sitzung
  in der Bindung der Challenge (`binding_hash`): Eine Berührung für etwas anderes setzt kein Konto
  zurück, die Antwort für ein Konto gilt für kein zweites und für keine andere Änderung. `purpose`
  bleibt `confirm`, deshalb braucht es keine Migration. Ein Wiederherstellungscode genügt nicht
  (428, er bleibt unbenutzt). **Entscheidung:** Ein Admin ohne eigenen Schlüssel, etwa mit
  `SECOND_FACTOR=optional`, setzt per API niemanden zurück (409), ohne RP-ID niemand (503). Dann
  bleibt das Kommando im Container: Sonst genügte zum Abschalten des zweiten Faktors eines anderen
  Kontos ein Passwort.
- **Sperre:** Ein falsches Passwort, ein falscher Schlüssel oder Code zählt als Fehlversuch des
  Kontos. Gesperrt (429) ist die Nutzerverwaltung aber erst nach fünf Fehlversuchen aus Sitzungen
  (`login_event` ohne IP). Fehlversuche an der Anmeldung zählen hier nicht: Sonst nähme jeder, der
  den Namen des Admins kennt, ihm mit fünf falschen Passwörtern auch die offene Verwaltung (S04).
- **Kommandos im Container** fragen nichts ab. Wer dort hinkommt, verwaltet die NAS.
- **Grenze (offen, Sicherheitsreview 19.12.2026):** Für das eigene Konto gilt weiter das Fenster aus
  MFA-05. Wer Sitzung und Passwort eines Admins hat, legt in den zehn Minuten nach dessen Anmeldung
  oder Bestätigung neue Codes oder einen eigenen Schlüssel an und bestätigt damit Änderungen hier
  (den Reset nur mit einem Schlüssel). Ohne das Passwort geht es nicht. Schließen ließe es sich, wenn auch neue Codes, weitere Schlüssel
  und das Entfernen jedes Mal Passwort und zweiten Faktor verlangen. Das entscheidet der User.

### Entfernen, umbenennen, Codes

- **Umbenennen:** neue Zeile in `webauthn_credential_label`, ohne Bestätigung.
- **Entfernen** (frische Bestätigung): Widerruf mit Grund `user`, alle anderen Sitzungen enden.
  Den letzten Schlüssel entfernt nur, wer keine Pflicht hat (sonst 409); dann ist der zweite
  Faktor aus, und der Satz Codes wird mit widerrufen.
- **Neue Codes** (frische Bestätigung): Die zehn Codes entstehen im Browser
  (`crypto.getRandomValues`), wie das Einmal-Passwort seit D1.4: Der Server schickt kein Geheimnis
  zurück. Er prüft Anzahl, Format und Eindeutigkeit und speichert nur SHA-256. Ablauf im Dialog
  (entschieden 18.12.2026):
  1. Das UI erzeugt die Codes und zeigt sie einmal an.
  2. „Als CSV herunterladen“ ist der Hauptweg, dazu Kopieren und Drucken. Die Datei entsteht im
     Browser wie der Datenexport des Kontos (Blob und Link mit `download`, `account/account-page.ts`);
     dafür geht nichts an den Server, die CSP bleibt, wie sie ist.
  3. Erst nach Herunterladen oder Kopieren und dem Häkchen „Ich habe die Codes gespeichert“ schickt
     das UI sie an `POST /me/second-factor/recovery-codes`. Bis dahin gilt der alte Satz weiter;
     ein geschlossener Tab kostet also nichts. Scheitert das Speichern, sagt das UI, dass die
     heruntergeladene Datei nicht gilt.
  4. Später herunterladen geht nicht, der Server kennt die Codes nicht. Wer die Datei verliert,
     erzeugt neue Codes (der alte Satz endet damit).

  Die Datei: Name `va-wiederherstellungscodes-<konto>-<JJJJ-MM-TT>.csv`, Format wie die CSV der
  Mail (UTF-8 mit BOM, `;`, LF). Eine Kopfzeile `nr;code;konto;erzeugt_am`, dann zehn Zeilen mit
  Nummer 1 bis 10, Code im Format `XXXX-XXXX-XXXX-XXXX`, Anmeldename und Zeitpunkt mit Offset.
  Sonst nichts, weder Passwort noch Adresse der NAS noch Angaben zu den Schlüsseln. Der Dialog rät,
  die Datei getrennt von den Schlüsseln und nicht neben gespeicherten Passwörtern abzulegen (etwa
  auf einem USB-Stick, zusätzlich ausgedruckt): Wer Datei und Passwort hat, kommt ohne Schlüssel
  ins Konto. Beim Anmelden zählen Bindestriche, Leerzeichen und Groß- oder Kleinschreibung nicht,
  ein Code aus der Datei passt also auch ohne Bindestriche.

### Pflicht und Einrichtung

- `optional`: Jeder kann einen Schlüssel einrichten, niemand muss.
- `admins`: Admins müssen, Nutzer können. `all`: alle müssen.
- Ein Konto mit Pflicht ohne aktiven Schlüssel ist nach der Anmeldung im Zustand „Einrichtung
  nötig“ (`must_enroll_second_factor` in `GET /me`): Alle Endpunkte außer `/me` und dem eigenen
  Konto (`/me/*`) antworten 403, der WebSocket nimmt nichts an, das UI führt zum Konto. Nach dem
  Einmal-Passwort kommt erst das neue Passwort, dann der Schlüssel (bis dahin antworten die
  ändernden Endpunkte unter `/me/second-factor` mit 403).
- Der erste Schlüssel eines Kontos braucht nur das Passwort. Wer das Passwort eines noch nicht
  eingerichteten Kontos kennt, könnte seinen eigenen Schlüssel registrieren. Abhilfe: neue Konten
  starten mit Einmal-Passwort, die Sicherheitsmeldung (MFA-12) geht an die bestätigte Adresse, und
  der Admin richtet sein Konto gleich nach `create-user` ein (entschieden, Frage 9).

### Wiederherstellen

| Fall | Weg |
|---|---|
| Ein Schlüssel verloren, ein zweiter da | Mit dem zweiten anmelden, den verlorenen entfernen. |
| Alle Schlüssel weg, Codes da | Passwort, dann „Wiederherstellungscode verwenden“. Die Sitzung gilt als bestätigt (Methode `recovery_code`); das UI führt zu „Schlüssel entfernen, neuen registrieren, neue Codes“. |
| Schlüssel und Codes weg | Ein Admin setzt im UI zurück (nicht am eigenen Konto, nur mit seinem eigenen Schlüssel, sonst per Kommando). Hat die Person auch das Passwort vergessen, setzt er zusätzlich ein Einmal-Passwort. |
| Der einzige Admin ist ausgesperrt | Kommando im Container: `docker compose exec web-api python -m va_web_api.admin reset-second-factor <name> --by <name> --yes`. Wer die NAS verwaltet, ist die letzte Instanz (NUT-03). |

Kein Reset per Link in einer Mail: Das Postfach wäre sonst der schwächste Faktor.

### Sitzungen

- `GET /me/sessions` zeigt je Sitzung, womit sie angemeldet wurde (Passwort, Schlüssel, Code).
- Eine Sitzung gibt es nur nach vollständiger Anmeldung; WebSocket, Topics und Widerruf bleiben wie
  seit D1.3.
- Wird die Pflicht später eingeschaltet, sind Konten ohne Schlüssel bei der nächsten Anfrage im
  Zustand „Einrichtung nötig“.

## Sperren und Grenzen

| Regel | Wert |
|---|---|
| Ticket der Anmeldung | 5 Minuten, einmal; ein Fehlversuch verbraucht es |
| Challenge für Registrieren und Bestätigen | 5 Minuten, einmal, an die Sitzung gebunden; höchstens 20 je Konto und Stunde (429) |
| Fehlversuche | `wrong_second_factor` und `wrong_recovery_code` zählen in `FAILURE_REASONS` wie `wrong_password` |
| Kein Erfolg | `second_factor_pending` ist weder Erfolg noch Fehlversuch; `ok` erst nach dem zweiten Schritt |
| Sperre im zweiten Schritt | dieselbe Prüfung wie beim Passwort, vor der Prüfung der Antwort |
| Aktive Schlüssel je Konto | höchstens 10 (422) |
| Frische Bestätigung | 10 Minuten |
| Zeitlimit im Browser | 120 s |

Wer das Passwort kennt, kann mit fünf falschen zweiten Schritten das Konto für 15 Minuten sperren.
Das gilt mit falschen Passwörtern schon heute und bleibt so.

## Datenmodell

Alles im Schema `identity`, Besitzer web-api, Rolle `va_identity`, jede Tabelle mit
`protect_table()`, nur anfügen. Fremdschlüssel nur innerhalb von `identity`.

| Tabelle | Inhalt | Schreibweise |
|---|---|---|
| `webauthn_user` | user_id (Schlüssel), handle (32 Byte zufällig, eindeutig), created_at | einmal je Konto, beim ersten Registrieren |
| `webauthn_credential` | id, user_id, credential_id (Bytes, eindeutig), public_key (COSE), algorithm, sign_count bei der Registrierung, aaguid, transports, created_at | anfügen |
| `webauthn_credential_label` | id, key_id, label (1 bis 64 Zeichen), at | anfügen, gültig die jüngste |
| `webauthn_credential_revocation` | key_id (Schlüssel), reason (`user`, `admin`, `cli`, `clone_suspected`), by_user_id, at | einmal je Schlüssel |
| `webauthn_assertion` | id, key_id, sign_count, purpose (`login`, `confirm`), at | anfügen; höchster Zähler und „zuletzt benutzt“ daraus |
| `webauthn_challenge` | id, purpose (`login`, `register`, `confirm`), user_id, binding_hash (SHA-256 des Tickets bei `login`, sonst der Sitzung), challenge (32 Byte), expires_at, created_at | anfügen |
| `webauthn_challenge_used` | challenge_id (Schlüssel), ok, at | einmal je Challenge |
| `recovery_code_set` | id, user_id, created_at | anfügen, gültig der jüngste nicht widerrufene |
| `recovery_code_set_revocation` | set_id (Schlüssel), reason (`replaced`, `last_key_removed`, `admin`, `cli`), at | einmal je Satz |
| `recovery_code` | id, set_id, code_hash (SHA-256, eindeutig) | anfügen, zehn je Satz |
| `recovery_code_used` | code_id (Schlüssel), at | einmal je Code |
| `session_verification` | id, id_hash (Sitzung), method (`password`, `webauthn`, `recovery_code`), key_id, at | anfügen |
| `second_factor_event` | id, user_id, action, key_id, actor_user_id, actor_name (beim Kommando `--by`), via (`self`, `admin`, `cli`), at | anfügen, das Prüfprotokoll |

`login_event` bekommt die Gründe `second_factor_pending`, `wrong_second_factor` und
`wrong_recovery_code` (Check-Constraint neu mit allen bisherigen Gründen, seit Migration 0045 auch
`unlocked`), `session_revocation` den Grund `second_factor` (keine neue Spalte). Aktionen in
`second_factor_event`:
`key_added`, `key_renamed`, `key_revoked`, `recovery_codes_created`, `recovery_code_used`, `reset`,
`sign_count_regression`.

Ein Schlüssel ist aktiv, wenn er keinen Widerruf hat. Der zweite Faktor ist an, wenn das Konto
mindestens einen aktiven Schlüssel hat. Der Reset schreibt je Schlüssel einen Widerruf, einen
Widerruf des Satzes, ein Ereignis und widerruft die Sitzungen, alles in einer Transaktion.

Die Challenge selbst ist kein Geheimnis (ohne den privaten Schlüssel wertlos) und steht roh in
der Tabelle; das Ticket nur als SHA-256 wie die Sitzungs-ID. Was genau einmal geschehen darf
(Challenge, Code, Widerruf), ist eine Zeile mit dem Benutzten als Primärschlüssel: Von zwei
gleichzeitigen Anfragen gewinnt eine. Schlüssel und Codes eines Kontos ändern sich unter einer
Transaktionssperre je Konto (Grenze von zehn, „letzter Schlüssel“, neuer Satz). Umgesetzt mit
D11.1 in Migration 0050 nach 0045 (0046 bis 0049 halten andere Sessions frei; wer später merged, hängt sich
an den dann aktuellen Kopf).

## API

| Methode und Pfad | Zweck | Rolle |
|---|---|---|
| `POST /api/v1/auth/login` | wie heute; mit Schlüssel 200 `LoginChallenge` (Optionen, Methoden) und Ticket-Cookie statt 204 | – |
| `POST /api/v1/auth/login/second-factor` | zweiter Schritt: Antwort des Schlüssels oder Code; 204 mit Sitzungs-Cookie, 401, 429, 503 | – (Ticket) |
| `GET /api/v1/me/second-factor` | Status: Pflicht, Schlüssel (Bezeichnung, registriert, zuletzt benutzt, Transporte), Codes übrig, Bestätigung gültig bis, Protokoll | angemeldet, auch bei „Einrichtung nötig“ |
| `POST /api/v1/me/second-factor/confirm/options`, `POST …/confirm` | frische Bestätigung | angemeldet |
| `POST /api/v1/me/second-factor/keys/options` | Optionen zum Registrieren; erster Schlüssel mit Passwort, sonst 428 ohne frische Bestätigung | angemeldet |
| `POST /api/v1/me/second-factor/keys` | Schlüssel speichern, 201 | angemeldet |
| `PUT /api/v1/me/second-factor/keys/{key_id}` | umbenennen | angemeldet |
| `POST /api/v1/me/second-factor/keys/{key_id}/revoke` | entfernen (frische Bestätigung; der letzte nur ohne Pflicht, sonst 409) | angemeldet |
| `POST /api/v1/me/second-factor/recovery-codes` | neuen Satz speichern (frische Bestätigung, nur mit aktivem Schlüssel) | angemeldet |
| `GET /api/v1/admin/users` | zusätzlich je Konto `second_factor`: verfügbar (RP-ID), Pflicht, Einrichtung nötig, Anzahl Schlüssel, Codes übrig, zuletzt benutzt; leer, wenn das web-api den zweiten Faktor nicht kennt | Admin |
| `POST /api/v1/admin/users/{id}/reset-second-factor` | Reset, 204 (nicht am eigenen Konto, sonst 409 wie beim Einmal-Passwort; unbekannt 404); nur mit eigenem Schlüssel des Admins (409) und dessen Antwort auf die Frage für dieses Konto (sonst 428), ohne RP-ID 503 | Admin, mit `confirmation` |
| `POST /api/v1/admin/users/{id}/reset-second-factor/options` | Frage an den Schlüssel für genau diesen Reset (`challenge_id`, `public_key`), ändert nichts; eigenes Konto oder kein Schlüssel 409, unbekannt 404, zu viele 429, ohne RP-ID 503 | Admin |
| `POST /api/v1/admin/users`, `…/{id}/disable`, `…/enable`, `…/unlock`, `…/reset-password` | wie bisher, dazu `confirmation` (MFA-16): ohne oder falsch 428, nach fünf Fehlversuchen in Sitzungen 429 | Admin, mit `confirmation` |

- Fremder Schlüssel: 404. Keine RP-ID: 503 an allen neuen Endpunkten und beim Anmelden eines Kontos
  mit Schlüssel; nur `GET /me/second-factor` antwortet 200 mit `available: false`, damit das UI den
  Bereich ausblenden kann.
- `GET /me` und `GET /auth/session` bekommen die optionalen Felder `second_factor_required` und
  `must_enroll_second_factor`; `GET /me/sessions` je Sitzung `method`.
- Optionen und Antworten als Modelle nach WebAuthn Level 3 (`PublicKeyCredentialCreationOptionsJSON`
  usw., Bytes als base64url), damit der Client typisiert bleibt.
- Rechte: `POST /auth/login/second-factor` kommt in `OPEN`, der Reset in `ADMIN_ONLY`
  (`services/web-api/tests/test_authz.py`); `/me/second-factor/*` braucht wie `/me` eine echte
  Sitzung. Alle Pfade liegen unter `PASSWORD_PATHS`: Ein 422 wiederholt keinen Code.
- `/me/export` bekommt `second_factor`: Schlüssel (Bezeichnung, Daten, Transporte, Widerruf),
  Sätze mit Anzahl benutzt, Protokoll. Ohne öffentliche Schlüssel, Credential-IDs, Hashes und
  Challenges.

## Oberfläche

- **Anmelden** (`/login`): Nach dem Passwort der zweite Schritt in derselben Seite: Text „YubiKey
  einstecken und berühren“, Knopf „Mit Sicherheitsschlüssel bestätigen“, Link „Wiederherstellungscode
  verwenden“ (Feld mit Format `XXXX-XXXX-XXXX-XXXX`), „Abbrechen“ zurück zum Passwort. Meldungen:
  abgebrochen oder Zeit abgelaufen (`NotAllowedError`), falscher Schlüssel, Anmeldung abgelaufen,
  gesperrt, nicht erreichbar, „Diese Adresse unterstützt keinen Sicherheitsschlüssel, bitte über
  https://<name> anmelden“ (`SecurityError` oder kein sicherer Kontext).
- **Konto** (`/account`): Bereich „Sicherheitsschlüssel“ mit Liste (Bezeichnung, registriert,
  zuletzt benutzt), „YubiKey hinzufügen“ (Dialog mit Bezeichnung, beim ersten Schlüssel mit
  Passwort), „Umbenennen“, „Entfernen“ mit Rückfrage; Bereich „Wiederherstellungscodes“ (übrig,
  „Neue Codes erzeugen“, Anzeige einmalig mit „Als CSV herunterladen“, Kopieren und Drucken,
  gültig erst nach „Ich habe die Codes gespeichert“, siehe [Codes](#entfernen-umbenennen-codes));
  Protokoll der
  letzten Änderungen; die Sitzungen mit Anmeldeweg. Bei „Einrichtung nötig“ steht der Bereich oben
  mit einer Erklärung.
- **Nutzer** (`/admin/users`): Spalte „Zweiter Faktor“ (aus, Pflicht nicht eingerichtet, Anzahl
  Schlüssel und Codes), Aktion „Zweiten Faktor zurücksetzen“ mit Rückfrage, nicht am eigenen Konto.
  Schon mit D11.3: Jede Änderung geht durch einen Dialog, der Passwort und zweiten Faktor abfragt
  ([Ablauf](#bestätigung-in-der-nutzerverwaltung)).
- `AuthStore` und Guards: `must_enroll_second_factor` behandelt wie `must_change_password` (Ziel
  `/account`, kein WebSocket).
- Texte in `shared/auth/controls.ts`, Begriffe im Glossar („Sicherheitsschlüssel“, „Zweiter
  Faktor“, „Wiederherstellungscode“), Gestaltung nach dem
  [Styleguide](../styleguide.md) (Dialoge und Rückfragen aus `shared/ui/`).
- Hilfsdatei `shared/auth/webauthn.ts`: Prüfung auf `PublicKeyCredential` und `isSecureContext`,
  Umwandlung JSON ↔ Optionen und Antwort, Zuordnung der Fehler zu Meldungen.
- Hilfsdatei `shared/auth/recovery-codes.ts`: Codes erzeugen, normieren (ohne Bindestriche und
  Leerzeichen, groß) und die CSV-Datei bauen, als reine Funktionen.

## Kommandos und Werkzeuge ohne Browser

- `python -m va_web_api.admin second-factor-status <name>`: Pflicht, Anzahl Schlüssel mit
  Bezeichnung und „zuletzt benutzt“, Codes übrig. Nichts Geheimes.
- `python -m va_web_api.admin reset-second-factor <name> --by <admin> --yes`: Reset wie im UI, auch
  am eigenen Konto; im Container des web-api (Rolle `va_identity` genügt, es wird nur angefügt).
  Ohne `--yes` passiert nichts. Exit-Code wie `erase-user`.
- `create-user` bleibt: Ein neuer Admin richtet bei der ersten Anmeldung seinen Schlüssel ein.
- `erase-user` löscht auch die neuen Tabellen (Reihenfolge der Fremdschlüssel in
  `identity_erasure.py`).
- **Dienste** sprechen über NATS mit eigenen Nutzern und Signaturen (D1.5, D10.1), nicht über die
  Anmeldung. Sie sind nicht betroffen.
- **Skripte gegen die API** (`docker/e2e_run.py`, `tests/e2e`, `make local-check`, Swagger am
  web-api): Sie melden sich mit einem Konto ohne Schlüssel an. Der E2E-Stack läuft deshalb mit
  `optional`; der Admin `e2e-admin` bleibt ohne Schlüssel. Auf der NAS heißt das: Mit `admins`
  meldet sich kein Skript mehr als Admin an. API-Tokens sind nicht Teil dieses Plans.
- `make api` (ohne NATS) nutzt denselben Code und dieselben Einstellungen.

## Protokoll, Export, Löschen und Logs

- Jede Änderung am zweiten Faktor schreibt in derselben Transaktion eine Zeile in
  `second_factor_event`: wer (Konto, Admin oder `--by` beim Kommando), was, welcher Schlüssel,
  wann.
- `login_event` hält jeden Versuch fest, wie heute ohne Geheimnisse.
- Logs: nie Codes, Tickets, Challenges, Credential-IDs oder Antworten des Schlüssels.
  `va_platform.redaction` schwärzt zusätzlich alles im Format eines Wiederherstellungscodes; ein
  Test meldet sich mit Code an und sucht ihn in allen Logs.
- Export und Löschkommando siehe [API](#api) und
  [Kommandos](#kommandos-und-werkzeuge-ohne-browser).
- Das Backup enthält nur öffentliche Schlüssel und Hashes; die `.env` bekommt kein neues
  Geheimnis.

## Einstellungen

| Setting | Standard | Bedeutung |
|---|---|---|
| `WEB_API_WEBAUTHN_RP_ID` | leer | RP-ID, auf der NAS `<name>`; leer heißt: kein zweiter Faktor. In Compose aus `UI_RP_ID`. |
| `WEB_API_WEBAUTHN_RP_NAME` | `Value-Analyzer` | Name im Dialog des Browsers. In Compose aus `UI_RP_NAME`. |
| `WEB_API_SECOND_FACTOR` | `optional` | `optional`, `admins` oder `all`. In Compose aus `SECOND_FACTOR`. |
| `WEB_API_ALLOWED_ORIGINS` | (besteht) | erlaubte Herkunft; mit RP-ID muss mindestens eine Origin mit diesem Host darin stehen |

Prüfung beim Start: Pflicht ohne RP-ID oder RP-ID ohne passende Origin → das web-api startet nicht,
die Meldung nennt die Variable. Die RP-ID wird bewusst nicht aus `UI_ORIGINS` abgeleitet: Eine
stille Änderung machte alle Schlüssel ungültig.

| Umgebung | RP-ID | Origins | Pflicht |
|---|---|---|---|
| NAS | `<name>` | `https://<name>` | `admins` (entschieden 17.12.2026), bis zur Abnahme `optional` |
| lokal (`docker-compose.local.yml`) | `localhost` | `http://localhost:8080`, `http://127.0.0.1:8080`, dazu 4200 (`make ui`) und 8000 (Swagger) je unter beiden Namen | `optional` |
| E2E (`docker/e2e.env`) | `localhost` | `http://localhost:18080`, `http://127.0.0.1:18080` | `optional` |

Lokal und im E2E-Stack nennt die Liste beide Adressen: Ist sie gesetzt, lässt
`va_web_api.security.origin_allowed` schreibende Anfragen nur von genau diesen Origins zu, ohne
Liste vergleicht es mit dem `Host`. Der Schlüssel selbst geht nur über `localhost`. Der E2E-Stack
setzt beide Werte in `docker-compose.e2e.yml` selbst, sonst erbte er die Liste für 8080 aus
`docker-compose.local.yml`.

## Tests

- **Unit, Domäne:** Pflicht je Rolle, „Einrichtung nötig“, Fenster der Bestätigung, Format und
  Hash der Codes, Ablauf und einmalige Nutzung von Ticket und Challenge, neue Gründe der Sperre
  („richtiges Passwort setzt nicht zurück“).
- **Unit, Adapter, mit nachgebildetem Schlüssel:** `SoftAuthenticator` in den Tests des web-api
  (mit `cryptography`: P-256 und Ed25519, baut `attestationObject` im Format `none`,
  `authenticatorData` mit Flags und Zähler, `clientDataJSON`, signiert). Fälle: gültig (ES256,
  EdDSA), falsche Herkunft, falsche RP-ID, falsche oder wiederverwendete Challenge, Typ `create`
  statt `get`, Flag „anwesend“ fehlt, Zähler zurück, widerrufener oder fremder Schlüssel,
  Credential-ID schon registriert, Algorithmus nicht erlaubt.
- **Store:** `identity/memory.py` und Postgres mit denselben Tests.
- **DB** (`tests/db/`): neue Tabellen mit Löschschutz (`test_protection.py`), `va_read` und
  `va_app` lesen sie nicht (die Liste aller Tabellen in `identity` in
  `tests/db/web_api/test_identity_db.py` ergänzen), einmalige Nutzung über den Primärschlüssel
  auch bei gleichzeitigen Transaktionen, `erase_user` erfasst jede Tabelle, Migration nur additiv
  (`alembic check`).
- **API:** ganzer Ablauf über den `TestClient` mit `SoftAuthenticator`: Anmeldung mit und ohne
  Schlüssel, Attribute des Ticket-Cookies, Code statt Schlüssel, Ticket abgelaufen, doppelt oder
  fremd, Sperre, fail closed (503), „Einrichtung nötig“ (403 überall außer `/me`, WebSocket
  abgelehnt), Registrieren mit Passwort und mit Bestätigung (428), Entfernen des letzten mit
  Pflicht (409), andere Sitzungen enden, Reset durch Admin, Export ohne Geheimnisse, Tabellen in
  `test_authz.py`, 422 ohne Eingabe, Log-Filter.
- **Kommando:** `second-factor-status`, `reset-second-factor` mit und ohne `--yes`.
- **OpenAPI:** Snapshot, Client (`make ui-api`), `make api-breaking`.
- **Frontend (Unit):** `webauthn.ts` (Umwandlung, Fehler), `recovery-codes.ts` (zehn
  verschiedene Codes im Format, CSV mit BOM, `;`, LF, Kopfzeile und zehn Zeilen, Dateiname,
  Normieren), Dialog der Codes (Speichern erst nach Herunterladen und Häkchen, kein Aufruf des
  Servers für die Datei, Hinweis bei gescheitertem Speichern), zweiter Schritt der Anmeldung,
  Bereich im Konto, Spalte in der Nutzerverwaltung, Guard bei „Einrichtung nötig“;
  `navigator.credentials` nachgebildet.
- **E2E (Playwright, Chromium):** virtueller Schlüssel über das DevTools-Protokoll
  (`WebAuthn.enable`, `WebAuthn.addVirtualAuthenticator` mit `ctap2`, `usb`, Anwesenheit
  automatisch) gegen `http://localhost:18080`. Ablauf: Admin legt ein Konto an, Nutzer setzt sein
  Passwort, registriert einen Schlüssel, erzeugt Codes und lädt die CSV herunter
  (`waitForEvent('download')`), meldet sich ab, mit Schlüssel an, mit einem Code aus der Datei
  (ohne Bindestriche) an; ein zweiter virtueller Schlüssel wird abgelehnt; der Admin setzt zurück, die Anmeldung geht
  wieder nur mit Passwort. Die Konsole bleibt leer (CSP).
- **J4125:** `make check-j4125` (App-Image mit `cryptography`, Rechnung mit ES256 und Ed25519).
- **Abnahme (User, D11.6):** echter YubiKey am Rechner (Chrome, Firefox, USB), am Handy (NFC oder
  USB-C), Ersatzschlüssel, Code, Reset per UI und per Kommando, Anmeldung über eine zweite Adresse
  scheitert verständlich.

## Rollout auf der NAS

Die NAS bekommt eine [Erstinstallation](../betrieb-synology.md#erstinstallation); sie muss nicht
auf D11 warten.

- **Kommt D11 vor der Erstinstallation:** „Bereitlegen“ bekommt den endgültigen Namen des UI und
  je Admin einen YubiKey, besser zwei. In die `.env`: `UI_RP_ID=<name>` und `SECOND_FACTOR=admins`
  (oder zunächst `optional`). Nach `create-user --admin` und der ersten Anmeldung führt das UI zum
  Schlüssel: ersten registrieren, falls vorhanden den Ersatzschlüssel, Codes als CSV
  herunterladen und getrennt von den Schlüsseln aufbewahren (zusätzlich ausgedruckt). Probe: abmelden, mit Schlüssel anmelden;
  `docker compose exec web-api python -m va_web_api.admin second-factor-status <name>`.
- **Kommt D11 danach:** `make pull`, die beiden Werte in die `.env`, `make up` (`migrate` legt die
  Tabellen an). Mit `admins` führt die nächste Anmeldung jedes Admins zur Einrichtung. Empfohlen:
  erst `optional`, Schlüssel einrichten und prüfen, dann `admins`.
- **Vor dem Deployment** `make check-j4125` (die CI tut es bei jedem Push).
- **Runbook** bekommt: Zeilen in „Die `.env` auf einen Blick“, „Zweiter Faktor einrichten“, „Name des
  UI ändern“ (alle Schlüssel neu, vorher Codes bereithalten oder per Kommando zurücksetzen), „Reset“
  und unter Störungen „Der Browser bietet den Schlüssel nicht an“ (Adresse `https://<name>`?
  Zertifikat ohne Fehler? RP-ID gleich dem Namen?).
- **Backup:** nichts Neues; eine Wiederherstellung bringt die Schlüssel mit.

## Arbeitspakete

Im Format der [Roadmap](../roadmap.md), Track D. Reihenfolge D11.1 → D11.2 → D11.3 und D11.4
(parallel möglich) → D11.5 → D11.6. Berührt nur `identity`, Auth-Router, Konto und Nutzerverwaltung;
Überschneidung mit anderen Paketen nur bei Migrationsnummer, OpenAPI-Snapshot und Roadmap. Zyklus
wie immer ([Implementierungsplan](../implementierungsplan.md#der-zyklus-test--implementierung--grün--review)),
🔒 heißt `/security-review` ist Pflicht.

- [ ] D11 Zweiter Faktor mit YubiKey (WebAuthn) 🔒 (Entwurf 17.12.2026, Umsetzung seit 18.12.2026)
  - [x] D11.0 Entscheidung (du): ADR-0015 angenommen, offene Fragen 1 bis 9 entschieden
        (17.12.2026: Pflicht für Admins, ein Schlüssel genügt, sonst die Empfehlungen)
  - [x] D11.1 Domäne, Datenmodell, Adapter `fido2`, J4125-Prüfung 🔒 (4dc7410, 18.12.2026,
        Migration 0050)
  - [x] D11.2 Anmeldung in zwei Schritten, Schlüssel und Codes verwalten (API) 🔒 (298f429,
        18.12.2026)
  - [x] D11.3 Admin: Status und Reset per API und Kommando, jede Änderung an Konten mit Passwort
        und zweitem Faktor (API und UI), Runbook 🔒 (469e896, 19.12.2026)
  - [ ] D11.4 Oberfläche: zweiter Schritt, Konto, Nutzerverwaltung, E2E mit virtuellem Schlüssel
  - [ ] D11.5 Sicherheitsmeldungen per Mail (Soll, MFA-12)
  - [ ] D11.6 Abnahme mit echtem YubiKey (du, NAS oder lokal)

**D11.1 Domäne, Datenmodell, Adapter 🔒** (MFA-01, 04, 09, 10, 11)
- **Test:** Domäne und Adapter mit `SoftAuthenticator` (siehe [Tests](#tests)); DB: Tabellen mit
  Löschschutz, Rechte, einmalige Nutzung, `erase_user`; Settings und Prüfung beim Start.
- **Implementierung:** Migration 0050, Modelle in `identity_models.py`, Domäne
  `identity/second_factor.py`, Port `identity/second_factor_ports.py` (`SecondFactorStore`,
  `WebAuthnVerifier`), `identity/second_factor_memory.py`, Postgres-Store
  `adapters/postgres/second_factor_store.py`, Adapter `adapters/webauthn.py` mit `Fido2Server` und
  eigener Prüfung der Herkunft, Settings mit Prüfung beim Start, import-linter-Vertrag, `fido2` in
  `services/web-api/pyproject.toml`, `make lock`, Rechnung in `docker/j4125-check/check_imports.py`,
  `identity_erasure.py`. Eigene Dateien statt `ports.py` und `memory.py`, damit der zweite Faktor
  die Anmeldung erst in D11.2 berührt. `cryptography` kommt damit ins App-Image (die J4125-Prüfung
  lädt seine Erweiterung und rechnet ES256 und EdDSA).
- **Review:** `/code-review high`, `/security-review`.
- **NAS:** nichts (`migrate` legt die Tabellen an, ohne RP-ID bleibt alles aus).

**D11.2 Anmeldung in zwei Schritten, Verwaltung 🔒** (MFA-02, 03, 05, 06, 07 API, 08, 13)
- **Test:** API wie unter [Tests](#tests), Sperre mit den neuen Gründen, WebSocket bei „Einrichtung
  nötig“, Export, Log-Filter, OpenAPI.
- **Implementierung:** `IdentityService` (Ticket, zweiter Schritt, Registrieren, Bestätigen,
  Entfernen, Codes, Reset), Router `api/second_factor.py`, Änderungen in `api/auth.py`
  (`login`, `current_user`, `depot_owner`, `session_admin`), `models.py`, Handshake des WebSocket,
  Snapshot und Client (`make ui-api`). Compose: `WEB_API_WEBAUTHN_RP_ID` und
  `WEB_API_SECOND_FACTOR` beim web-api, `.env.example`, `docker/e2e.env`,
  `docker-compose.local.yml`, `tests/test_compose.py`. Pflichten beim Verdrahten (aus dem Review
  von D11.1, die Speicher prüfen das nicht selbst): vor jeder Prüfung Zweck, Konto,
  `binding_hash` und Frist der Challenge vergleichen und nur weitermachen, wenn `use_challenge`
  `True` liefert; `verify_authentication` nur mit `keys(<Konto des Tickets>)` aufrufen, nie über
  `find_key` das Konto bestimmen; Umbenennen und Entfernen nur für Schlüssel des eigenen Kontos
  (sonst 404); `second_factor_pending` mit `ok=False` schreiben, sonst setzt es die Sperre zurück.
  Umgesetzt in `identity/second_factor_service.py` (`SecondFactorFlows`, Mixin von
  `IdentityService`), `api/second_factor.py`, `api/auth.py`; Tests in
  `services/web-api/tests/test_second_factor_api.py`. Abweichungen vom Entwurf: MFA-11 widerruft
  den einzigen Schlüssel nicht, eine falsche Bestätigung ist 400, `GET /me/second-factor` ohne
  RP-ID 200 (siehe oben).
- **Review:** `/code-review high`, `/security-review`.
- **NAS:** `.env` um `UI_RP_ID` und `SECOND_FACTOR` ergänzen, sobald der zweite Faktor genutzt
  werden soll.

**D11.3 Admin und Kommandos 🔒** (MFA-07, 08, 16)
- **Test:** `GET /admin/users` mit Status, Reset (nicht am eigenen Konto, Sitzungen enden,
  Protokoll mit Admin), Kommandos `second-factor-status` und `reset-second-factor`.
- **Implementierung:** `api/admin.py`, `va_web_api.admin`, Runbook (siehe
  [Rollout](#rollout-auf-der-nas)).
  Umgesetzt: `SecondFactorFlows.second_factor_summary` (je Konto zwei Abfragen, es sind wenige
  Konten), `Account.second_factor` im Service und als `AccountSecondFactor` in der API, der
  Endpunkt in `api/admin.py` (trennt die WebSockets der beendeten Sitzungen) und die Kommandos in
  `va_web_api.admin` (ohne Prüfer, also ohne fido2; Bezeichnungen nur mit druckbaren Zeichen,
  `--by` darf nicht leer sein). Tests in `services/web-api/tests/test_second_factor_api.py`
  (`TestAdmin`) und `tests/db/web_api/test_identity_cli.py`; Runbook unter
  [Zweiter Faktor](../betrieb-synology.md#zweiter-faktor-seit-d11). Abweichungen vom Entwurf:
  Der Stand nennt zusätzlich, ob der zweite Faktor verfügbar ist und ob das Konto ihn einrichten
  muss; „zuletzt benutzt“ ist die jüngste Anmeldung oder Bestätigung mit einem aktiven Schlüssel.
  Das Kommando braucht nur den Speicher, nicht die RP-ID (etwa nach einer geänderten RP-ID).
  Nach der ersten Abnahme-Runde kam MFA-16 dazu (User, 19.12.2026):
  `SecondFactorFlows.confirm_change`, `AdminConfirmation` in den Bodies der Nutzerverwaltung (im
  Schema freiwillig, weil sich die API nur additiv ändert), `_confirmed` als erster Schritt jedes
  schreibenden Endpunkts in `api/admin.py` (`test_authz.py` prüft alle), keine Migration. Im UI der
  `ChangeDialog` (`admin/change-dialog.ts`) und aus D11.4 vorgezogen `shared/auth/webauthn.ts` mit
  der Abfrage des Schlüssels. Mit der Abnahme am selben Tag kam die eigene Frage für den Reset
  dazu (`SecondFactorFlows.reset_options`, `_reset_binding`, Tests `TestResetConfirmation`).
- **Review:** `/code-review high`, `/security-review`.

**D11.4 Oberfläche und E2E**
- **Test:** Unit-Tests im Frontend, Playwright mit virtuellem Schlüssel, leere Konsole,
  Start-Bundle unter 500 kB.
- **Implementierung:** `shared/auth/webauthn.ts` (Registrieren, die Abfrage gibt es seit D11.3),
  `shared/auth/recovery-codes.ts` (CSV), Anmeldeseite, Konto, Nutzerverwaltung (für den Reset holt
  der `ChangeDialog` die Frage aus `reset-second-factor/options` und bietet keinen Code an),
  `AuthStore` und Guards, Glossar, `frontend/e2e/second-factor.spec.ts` gegen `localhost`.
- **Review:** `/code-review high`.

**D11.5 Sicherheitsmeldungen per Mail** (MFA-12, Soll)
- **Test:** Event je Ereignis (nur IDs und Art), Mail an die bestätigte Adresse, nichts ohne
  bestätigte Adresse, `nats.conf` erlaubt es nur web-api und notification.
- **Implementierung:** privates Event über die Outbox in `identity` (wie die Bestätigungsmail
  seit D1.6), Contract mit Golden-File, Handler und Template in notification.
- **Review:** `/code-review high`, `/security-review`.
- **NAS:** `docker compose restart nats` wegen der geänderten `nats.conf`.

**D11.6 Abnahme (du)**
- Echter YubiKey wie unter [Tests](#tests), danach auf der NAS die Pflicht für Admins
  einschalten (`SECOND_FACTOR=admins`).

**Fertig, wenn:** sich ein Admin auf der NAS nur mit Passwort und YubiKey anmeldet, ein verlorener
Schlüssel sich mit Ersatzschlüssel, Code oder Reset ersetzen lässt und jede Änderung im Protokoll
steht.

## Offene Fragen

Alle neun am 17.12.2026 entschieden: Pflicht für Admins, ein Schlüssel genügt, sonst die
Empfehlungen. Sie stehen so in ADR-0015 und in den Abschnitten oben. Am 18.12.2026 dazu: Die zehn
Codes bekommt der Nutzer als CSV-Datei zum Speichern ([Codes](#entfernen-umbenennen-codes)). Am
19.12.2026: Jede Änderung in der Nutzerverwaltung verlangt jedes Mal Passwort und zweiten Faktor des
Admins ([MFA-16](#bestätigung-in-der-nutzerverwaltung)).

| Nr. | Frage | Entscheidung |
|---|---|---|
| 1 | Für wen ist der zweite Faktor Pflicht? | ✅ **Entschieden 17.12.2026:** `admins`: Admins müssen, Nutzer können. `all` bleibt möglich, etwa wenn weitere Familienmitglieder Depots mit Bankverbindung haben. |
| 2 | Wie viele YubiKeys gibt es, welche Modelle (USB-A/USB-C, NFC)? | ✅ **Entschieden 17.12.2026:** zwei, es muss aber auch mit einem gehen. Ein Schlüssel genügt; das UI empfiehlt einen Ersatzschlüssel und sagt, dass ohne ihn nur die Codes oder ein Admin helfen. NFC, wenn am Handy angemeldet wird. |
| 3 | Nur Sicherheitsschlüssel oder auch Passkeys auf Handy und Rechner (Windows Hello, Touch ID, Passkeys bei Apple oder Google) als zweiter Faktor? | ✅ **Entschieden 17.12.2026:** Das UI lenkt auf Sicherheitsschlüssel, der Server prüft den Hersteller nicht (`attestation: none`). |
| 4 | PIN am YubiKey zusätzlich verlangen? | ✅ **Entschieden 17.12.2026:** nein. Das Passwort ist der Wissensfaktor, die Berührung reicht. |
| 5 | Reset durch einen Admin auch im UI oder nur per Kommando? | ✅ **Entschieden 17.12.2026:** beides; im UI nie am eigenen Konto. |
| 6 | Sicherheitsmeldung per Mail (D11.5)? | ✅ **Entschieden 17.12.2026:** ja. |
| 7 | Welcher Name und welches Zertifikat gelten endgültig? | ✅ **Entschieden 17.12.2026:** eigene Domain mit Let's Encrypt (Handys brauchen dann keine CA). Den Namen selbst legt der User vor dem ersten Schlüssel fest. |
| 8 | Wann umsetzen? | ✅ **Entschieden 17.12.2026:** nach D9.6 (auf `main` seit 68c9633) und D10. Die Erstinstallation wartet nicht; auf der NAS zuerst `optional`, nach der Abnahme `admins`. |
| 9 | Reicht für den ersten Schlüssel das Passwort, oder braucht es einen Einrichtungscode vom Admin? | ✅ **Entschieden 17.12.2026:** Passwort reicht; neue Konten starten mit Einmal-Passwort, dazu die Sicherheitsmeldung. |

## Quellen

- W3C, Web Authentication Level 3: <https://www.w3.org/TR/webauthn-3/>
- Yubico, WebAuthn für Entwickler: <https://developers.yubico.com/WebAuthn/>
- python-fido2: <https://github.com/Yubico/python-fido2>, PyPI `fido2` 2.3.0
- py_webauthn: <https://github.com/duo-labs/py_webauthn>, PyPI `webauthn` 3.0.1
- Chrome DevTools Protocol, Domain WebAuthn (virtueller Schlüssel):
  <https://chromedevtools.github.io/devtools-protocol/tot/WebAuthn/>
