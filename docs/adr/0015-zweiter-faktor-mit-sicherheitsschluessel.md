# ADR-0015: Zweiter Faktor mit Sicherheitsschlüssel über WebAuthn

- **Status:** akzeptiert (17.12.2026; Pflicht für Admins, ein Schlüssel genügt, die übrigen
  Empfehlungen der [Spezifikation](../architecture/depot/zweiter-faktor.md#offene-fragen)
  übernommen)
- **Datum:** 2026-12-17
- **Ergänzt:** [ADR-0012](0012-mehrbenutzer-mit-lokalen-konten.md) (lokale Konten, Sitzungs-Cookie,
  HTTPS). Dessen Entscheidungen bleiben, NUT-14 („zweiter Faktor“) wird damit konkret.

## Kontext

Seit D1 meldet sich jede Person mit Benutzername und Passwort an. Dahinter liegen Depots,
Einstandswerte, Bankverbindungen und bei einem Abruf die PIN der Bank. Wer das Passwort eines
Admins kennt, kann außerdem Konten anlegen und Einmal-Passwörter setzen. Der User möchte die
Anmeldung zusätzlich mit einem YubiKey schützen.

Rahmen (Details und Ist-Stand: [zweiter-faktor.md](../architecture/depot/zweiter-faktor.md)):

- Wenige Konten (Familie), Zugriff nur im LAN oder per VPN, über HTTPS am Reverse-Proxy von DSM
  unter einem festen Namen (`https://<name>`).
- Synology mit Celeron J4125 ohne AVX ([ADR-0008](0008-zielhardware-j4125.md)), Python 3.14.
  Keine zusätzlichen Container oder Dienste, kein Abruf aus dem Internet.
- Das UI lädt nichts aus dem Internet (CSP `script-src 'self'`).
- Die Datenbank löscht nie ([ADR-0003](0003-postgresql-schema-pro-service.md)); Zustände
  entstehen als neue Zeilen.

Ein YubiKey kann auf drei Arten als zweiter Faktor dienen: als FIDO2-/WebAuthn-Schlüssel, mit
Yubico OTP (ein Einmal-Code, den der Schlüssel „tippt“) oder als Speicher für TOTP-Codes über die
App Yubico Authenticator.

## Entscheidung

- **WebAuthn mit dem YubiKey als Sicherheitsschlüssel**, zusätzlich zum Passwort. Das Passwort
  bleibt der Wissensfaktor, die Berührung des Schlüssels belegt den Besitz. Keine PIN am Schlüssel
  (`userVerification: discouraged`), keine Anmeldung ohne Passwort (Passkey), keine Prüfung des
  Herstellers (`attestation: none`).
- **Nicht auffindbare Schlüssel** (`residentKey: discouraged`): Die Liste der Schlüssel eines Kontos
  schickt der Server erst nach dem richtigen Passwort. Die knappen Plätze für auffindbare Schlüssel
  auf dem YubiKey bleiben frei.
- **Mehrere Schlüssel je Konto** (Ersatzschlüssel) und **zehn Wiederherstellungscodes** je Satz,
  einmal nutzbar, gespeichert nur als SHA-256. Der Nutzer bekommt sie einmal als CSV-Datei, die im
  Browser entsteht, und speichert sie selbst (18.12.2026).
- **Zwei Schritte bei der Anmeldung:** Das richtige Passwort ergibt bei einem Konto mit Schlüssel
  noch keine Sitzung, sondern ein Anmelde-Ticket (Cookie `__Host-va_login`, 5 Minuten, einmal
  nutzbar). Erst Schlüssel oder Wiederherstellungscode legen die Sitzung an. Sitzungen bleiben, wie
  sie sind: Es gibt sie nur nach vollständiger Anmeldung.
- **Pflicht je Rolle** über eine Einstellung (`optional`, `admins`, `all`), auf der NAS `admins`:
  Admins müssen, Nutzer können. Ein Schlüssel genügt, ein zweiter wird empfohlen. Ein Konto, das
  einen zweiten Faktor braucht und noch keinen hat, darf nach der Anmeldung nur sein Konto
  bearbeiten, bis ein Schlüssel registriert ist (wie das Einmal-Passwort seit D1.4).
- **Eine feste RP-ID** (`WEB_API_WEBAUTHN_RP_ID`, auf der NAS der Name des UI). Ohne sie gibt es
  keinen zweiten Faktor. Ein Konto mit Schlüssel kann sich dann nicht anmelden (fail closed), statt
  ohne Schlüssel hineinzukommen.
- **Bibliothek `fido2`** (python-fido2 von Yubico, reines Python, braucht nur `cryptography`) hinter
  einem Port im web-api; nur ein Adapter importiert sie (import-linter). Im Browser reicht
  `navigator.credentials`, kein Paket von außen.
- **Wiederherstellung:** Wiederherstellungscode, Admin im UI (nicht am eigenen Konto) und ein
  Kommando im Container (`python -m va_web_api.admin reset-second-factor`). Wer Zugang zur NAS hat,
  bleibt die letzte Instanz (wie bei NUT-03).
- **Änderungen an Konten nur mit Bestätigung** (19.12.2026): Jede Änderung in der Nutzerverwaltung
  verlangt jedes Mal Passwort und zweiten Faktor des Admins, nicht nur innerhalb eines Zeitfensters.
  Eine übernommene Admin-Sitzung allein ändert damit kein Konto. Den zweiten Faktor anderer setzt nur
  zurück, wer dafür den eigenen Schlüssel berührt. Die Challenge ist an das Zielkonto gebunden, ein
  Wiederherstellungscode genügt nicht. Ohne eigenen Schlüssel bleibt das Kommando im Container.
- **Alles nur anfügen:** Schlüssel, Bezeichnungen, Widerrufe, Nutzungen, Codes und ein
  Prüfprotokoll als eigene Tabellen im Schema `identity`, jede mit Löschschutz. Das Löschkommando
  (ADR-0012) und der Datenexport umfassen sie.

## Konsequenzen

- ✅ Schutz gegen Phishing: Der Browser bindet die Antwort an die Herkunft. Ein nachgebauter Login
  unter anderem Namen bekommt keine brauchbare Signatur.
- ✅ Kein Geheimnis auf dem Server: Er speichert nur öffentliche Schlüssel. Ein Leck der Datenbank
  oder des Backups verrät keinen zweiten Faktor, die `.env` bekommt keinen neuen Schlüssel.
- ✅ Kein Dienst im Internet, kein weiterer Container. Geht mit jedem FIDO2-YubiKey (Serie 5 und
  Security Key), am Rechner per USB, am Handy per NFC oder USB-C.
- ⚠️ Die RP-ID ist der Name des UI. Ändert er sich, gelten alle Schlüssel nicht mehr; jeder braucht
  einen Wiederherstellungscode oder einen Reset. Der Name ist vor dem Registrieren festzulegen.
- ⚠️ WebAuthn geht nur in einem sicheren Kontext ohne Zertifikatsfehler. Mit eigener CA muss sie auf
  jedem Gerät vertrauenswürdig sein, sonst verweigert der Browser den Schlüssel. Über eine
  IP-Adresse (`http://<nas-ip>:8080`) geht es nie; lokal nur über `http://localhost`.
- ⚠️ `cryptography` kommt ins Image des web-api und ins App-Image (bisher nur in depot-gateway).
  `make check-j4125` muss das belegen.
- ⚠️ Skripte und Werkzeuge, die sich über die API anmelden (E2E, `make local-check`), brauchen ein
  Konto ohne Schlüssel oder einen virtuellen Schlüssel. Dienste untereinander sind nicht betroffen
  (NATS mit eigenen Nutzern und Signaturen).
- ⚠️ Mehr Zustände bei der Anmeldung, neue Tabellen und Endpunkte, alle mit Tests und
  `/security-review`.

## Verworfene Alternativen

- **Yubico OTP:** Prüfung nur über YubiCloud (Internet, API-Schlüssel) oder einen eigenen
  Validierungsserver mit eigenen AES-Schlüsseln. Nur YubiKey 5, nicht die Security-Key-Serie. Der
  Code lässt sich auf einer gefälschten Seite abgreifen und weiterreichen.
- **TOTP (auch mit Yubico Authenticator):** Das gemeinsame Geheimnis muss der Server lesbar
  speichern, also mit einem weiteren Schlüssel in der `.env` verschlüsseln. Codes lassen sich
  abgreifen, die Uhr der NAS muss stimmen, am YubiKey braucht jedes Gerät die App. Bleibt als
  späterer Zusatz möglich, ist aber schwächer.
- **Bibliothek `webauthn` (py_webauthn):** verlangt `cryptography` ab 49 (der Lock hat 47 für
  depot-gateway, ein Upgrade dort hieße erneute Prüfung des FinTS-Wegs), dazu pyOpenSSL, pyasn1 und
  `cbor2` mit eigener C-Erweiterung. Ihre Stärke, viele Formate der Attestierung, brauchen wir
  nicht.
- **WebAuthn selbst prüfen:** CBOR, COSE und Signaturen von Hand zu prüfen ist fehleranfällig und
  sicherheitskritisch.
- **Passkey statt Passwort:** bequemer, aber eine andere Entscheidung (auffindbare Schlüssel, PIN
  am Schlüssel, Wiederherstellung ohne Passwort). Bleibt mit dem Datenmodell später möglich.
- **Zweiter Faktor am Proxy** (DSM, Authelia, Client-Zertifikate per PIV): ein weiterer Dienst oder
  Zertifikate auf jedem Gerät; die Sitzung des web-api wüsste nichts davon.
