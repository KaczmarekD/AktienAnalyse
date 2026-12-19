# Betrieb auf der Synology

> **Status:** Runbook für den Stack mit Services (P5.6, 04.11.2026), am 14.12.2026 mit `main`
> abgeglichen (Track D bis D9.5a, F2.5, F3.2, G9). Entscheidungen:
> [ADR-0012](../adr/0012-mehrbenutzer-mit-lokalen-konten.md) (Konten, HTTPS über DSM; ersetzt
> [ADR-0007](../adr/0007-lan-only-ohne-login.md)) und
> [ADR-0008](../adr/0008-zielhardware-j4125.md) (Zielhardware). Auf der NAS lief das Projekt
> noch nie, der Einstieg ist die [Erstinstallation](#erstinstallation).

## Zielhardware

| Eigenschaft | Wert | Folge |
|---|---|---|
| CPU | Intel Celeron J4125: x86_64, 4 Kerne, 2,0–2,7 GHz | reicht; der Engpass ist Yahoos Rate-Limit, nicht die CPU |
| Befehlssatz | bis SSE4.2 (x86-64-v2), **kein AVX/AVX2** | keine Pakete, die x86-64-v3 voraussetzen |
| RAM | 18 GB | kein Engpass; Speicherlimits dienen nur als Sicherheitsnetz |
| Betriebssystem | DSM 7.x, Plattform geminilake, **Kernel 4.4** | nichts, was einen neueren Kernel voraussetzt |
| Container | Container Manager (Docker 24 mit Compose) | Compose-Datei wie unten |

## Drei feste Regeln

1. **Images nur für `linux/amd64`, gebaut ausschließlich in GitHub Actions.** Die NAS lädt fertige
   Images aus der GitHub Container Registry (GHCR) und baut selbst nichts. Kernel 4.4 fehlen
   neuere Systemaufrufe wie `statx` (erst ab 4.11), daran scheitern moderne Build-Tools. Für Bun
   ist das auf genau diesem Prozessor dokumentiert. Node läuft deshalb nie auf der NAS.
2. **Kein AVX2-Code.** NumPy setzt seit Version 2.4 x86-64-v2 voraus, das schafft der J4125 gerade
   noch. Pakete, die x86-64-v3 brauchen, stürzen mit `Illegal instruction` ab. Nach jedem
   Dependency-Upgrade und vor dem Deployment prüfen (die CI macht dasselbe bei jedem Push):
   ```
   make check-j4125
   ```
   Das baut die Stufe `j4125-check` des Dockerfiles, also das App-Image plus QEMU, und führt
   Python darin mit dem CPU-Modell Denverton aus (Goldmont, dieselbe Klasse wie der J4125:
   SSE4.2, kein AVX; ein Goldmont-Plus-Modell hat QEMU nicht). Zuerst führt `run.sh` eine
   einzelne AVX2-Instruktion aus. Sie muss mit SIGILL enden, sonst fängt die Emulation AVX2
   nicht ab und die Prüfung bricht ab. Danach stellt das Prüfskript
   (`docker/j4125-check/check_imports.py`) sicher, dass das CPU-Modell kein AVX meldet, lädt
   jede native Erweiterung im Image und den Importgraph der App und rechnet wie im Wochenlauf:
   Ranking, Mail-Report, Parquet-Durchlauf. Ein Paket mit AVX-Code beendet den Lauf mit
   Exit-Code 132.

   Die Images kommen aus der CI: Der Job „Docker Build + J4125-Pruefung“ baut sie, prüft sie
   (Smoke-Test, J4125, End-to-End-Test) und schiebt sie bei einem Push auf `main` und bei Tags
   `v*` nach `ghcr.io/kaczmarekd/` (`sha-<commit>`, `latest`, `<version>`). Die Images der
   Services enthalten dieselben Pakete wie das App-Image, dessen J4125-Prüfung deckt sie mit ab.
   Ausnahme ist `va-depot-gateway` (seit D9.2 mit python-fints und cryptography), es hat eine
   eigene Prüfung (Stufe `j4125-check-depot-gateway`). Nach jedem `make pull` zusätzlich beide
   auf der echten CPU prüfen (ohne DB, ohne Migration). Der zweite Befehl ver- und entschlüsselt
   einmal mit Fernet wie der Dienst und gibt `ok` aus:
   ```
   docker compose run --rm --no-deps --entrypoint python value-analyzer -c "import src.main"
   docker compose run --rm --no-deps --entrypoint python depot-gateway -c "import va_depot_gateway.entrypoints.service, va_depot_gateway.adapters.fints; from cryptography.fernet import Fernet; f = Fernet(Fernet.generate_key()); print(f.decrypt(f.encrypt(b'ok')).decode())"
   ```
3. **Keine Kernel-Features jenseits von 4.4.** Postgres 18 bleibt beim Standard-`io_method`, die
   neue `io_uring`-Option wird nicht aktiviert. Es gibt keine cgroup-v2-Features.

## Netzwerk

- Nur der `frontend`-Container veröffentlicht einen Port (8080). web-api, Postgres und NATS hängen
  ausschließlich im internen Docker-Netz.
- Seit D1.5 gibt es das UI nur über HTTPS mit Anmeldung: Der Reverse-Proxy von DSM nimmt
  `https://<name>` an und reicht an `127.0.0.1:8080` weiter. Port 8080 bindet an `UI_LAN_BIND`
  (Default `127.0.0.1`, nur auf der NAS selbst), so kommt niemand am Proxy vorbei. Einrichten:
  [HTTPS über den Reverse-Proxy von DSM](#https-über-den-reverse-proxy-von-dsm).
- Port 443 des Reverse-Proxys gibt es nur im LAN: Zugriffssteuerungsprofil am Proxy, Firewall
  von DSM, keine Portweiterleitung am Router (Regel 4 aus
  [ADR-0007](../adr/0007-lan-only-ohne-login.md), seit der Sicherheitsprüfung 12/2026, S02).
  Einrichten: [HTTPS, Schritt 3](#https-über-den-reverse-proxy-von-dsm).
- `UI_SERVER_NAMES` nennt die Namen, unter denen das UI aufgerufen wird; alle anderen Hostnamen
  bekommen keine Antwort.
- NATS verlangt seit D1.5 eine Anmeldung: je Dienst ein Nutzer mit Rechten nur auf seine Subjects
  (`docker/nats/nats.conf`, Passwörter `NATS_*_PASSWORD` in der `.env`).
- Weitere Sicherheitsregeln (Origin-Prüfung, nur JSON, Hostnamen-Filter):
  [web-api-realtime.md](web-api-realtime.md#sicherheitsregeln-lan-ohne-login).

## HTTPS über den Reverse-Proxy von DSM

Seit D1.5 (entschieden am 06.11.2026, [nutzer.md](depot/nutzer.md#sicherheitsregeln) Regel 9 und
10). DSM terminiert TLS, nginx im Container übernimmt die Client-Adresse nur vom Proxy, das web-api
nur von nginx. So zählt die Sperre nach fünf Fehlversuchen je Gerät.

**1. Zertifikat** (Systemsteuerung → Sicherheit → Zertifikat), einer von zwei Wegen:

- **Eigene Domain mit Let's Encrypt:** ein Name, der öffentlich auflöst, etwa eine Subdomain der
  eigenen Domain oder ein Synology-DDNS-Name (`<name>.synology.me`). DSM holt und erneuert das
  Zertifikat selbst. Im Heimnetz zeigt der Name per DNS des Routers auf die NAS-IP. Vorteil: Jeder
  Browser vertraut dem Zertifikat ohne weiteres Zutun. Ein öffentlicher Name macht die NAS nicht
  erreichbar, erst eine Portweiterleitung am Router täte das. Verlangt DSM für die Ausstellung
  oder Erneuerung einen offenen Port, diesen Weg nicht nehmen: 443 bleibt im LAN (unten).
- **Eigene CA im LAN:** DSM erstellt ein selbstsigniertes Zertifikat mit eigener
  Zertifizierungsstelle („Hinzufügen → Selbstsigniertes Zertifikat erstellen“). Die CA
  (`syno-ca-cert.pem` aus dem Export) wird auf jedem Gerät als vertrauenswürdig importiert. Vorteil:
  nichts im Internet; Nachteil: jedes Gerät einzeln.

**2. Reverse-Proxy** (Systemsteuerung → Anmeldeportal → Erweitert → Reverse Proxy → Erstellen):

| Feld | Wert |
|---|---|
| Quelle | Protokoll HTTPS, Hostname `<name>`, Port 443, HSTS aktivieren |
| Zugriffssteuerungsprofil | „Nur LAN“ aus Schritt 3 |
| Ziel | Protokoll HTTP, Hostname `localhost`, Port 8080 |
| Benutzerdefinierte Kopfzeile | Erstellen → WebSocket; dazu `X-Forwarded-For` mit `$proxy_add_x_forwarded_for` |

Danach unter „Zertifikat → Einstellungen“ dem Eintrag `<name>` das Zertifikat aus Schritt 1
zuordnen.

**3. Nur aus dem LAN** (S02, Regel 4 aus
[ADR-0007](../adr/0007-lan-only-ohne-login.md), die seit D1.5 für Port 443 gilt). Das UI ist für
das Heimnetz gebaut ([ADR-0012](../adr/0012-mehrbenutzer-mit-lokalen-konten.md): nur im LAN oder
per VPN). Drei Riegel, jeder für sich:

- **Zugriffssteuerungsprofil am Proxy** (Systemsteuerung → Anmeldeportal → Erweitert →
  Zugriffssteuerungsprofil → Erstellen): Name „Nur LAN“, „Zulassen“ für das eigene Subnetz (etwa
  `192.168.178.0/24`), „Verweigern“ für alle (`0.0.0.0/0`). In der Regel aus Schritt 2 auswählen.
- **Firewall von DSM** (Systemsteuerung → Sicherheit → Firewall, Profil bearbeiten): Port 443
  (und die Ports von DSM) nur für das eigene Subnetz zulassen, darunter eine Regel „Alle
  verweigern“. Die Firewall muss eingeschaltet sein.
- **Router:** keine Portweiterleitung auf die NAS, weder 443 noch 80; UPnP am Router und die
  automatische Router-Konfiguration in DSM (Systemsteuerung → Externer Zugriff →
  Router-Konfiguration) aus, ebenso QuickConnect, das sonst einen Weg von außen anbietet. Ein
  DDNS-Name (`<name>.synology.me`) allein öffnet nichts, er ist nur ein Name.

Zugriff von unterwegs nur über ein VPN (etwa VPN Server von DSM oder Tailscale), nie über eine
Portfreigabe.

**4. `.env`** und Neustart von `frontend` und `web-api` (`make up`):

```bash
UI_SERVER_NAMES=<name>
UI_ORIGINS=https://<name>
# UI_LAN_BIND nicht setzen: Port 8080 bleibt auf der NAS selbst
```

`UI_TRUSTED_PROXY` bleibt leer: Der Standard `gateway` lässt nginx beim Start das Gateway des
Docker-Netzes erkennen (`frontend/nginx/16-va-trusted-proxy.envsh`). Über diese eine Adresse kommt
der Proxy von DSM an `127.0.0.1:8080` an, nur von ihr übernimmt nginx `X-Forwarded-For`. Bis
12/2026 stand hier das ganze Netz `172.16.0.0/12`; dann hätte jeder Container im Docker-Netz eine
Adresse vorgeben können (S03). Eine feste Adresse oder ein Netz statt `gateway` ist möglich, `none`
glaubt keinem Proxy (so der lokale Stack, der ohne Proxy läuft).

**Wichtig:** `UI_LAN_BIND` aus der `.env` entfernen. Liegt Port 8080 im LAN, kommen Geräte am
Proxy vorbei, je nach Docker über dasselbe Netz wie der Proxy, und könnten über
`X-Forwarded-For` jede Adresse vorgeben (die Sperre je Gerät liefe dann ins Leere).

**5. Prüfen:**
- `https://<name>` zeigt die Anmeldeseite; nach der Anmeldung verbindet sich das UI live (kein
  Chip „offline“).
- `http://<nas-ip>:8080` aus dem LAN antwortet nicht mehr.
- Von außen, etwa vom Handy im Mobilfunknetz ohne WLAN und VPN: `https://<name>` und
  `https://<öffentliche IP>` antworten nicht.
- `docker compose logs frontend | grep va-trusted-proxy` nennt beim Start
  „X-Forwarded-For nur von 172.x.0.1“ mit dem Gateway des Netzes.
- `docker compose logs --tail 5 frontend` zeigt am Zeilenanfang die Adresse des eigenen Geräts,
  nicht `172.x.0.1`. Steht dort die Docker-Adresse, fehlt im Proxy der Kopf `X-Forwarded-For`,
  und die Sperre nach Fehlversuchen gälte für alle gemeinsam.

## Dienste

`docker-compose.yml` im Repo ist die Compose-Datei der NAS. Alle Dienste hängen im internen
Docker-Netz des Projekts, nur `frontend` hat einen Port im LAN.

| Dienst | Image | Startet nach | Aufgabe |
|---|---|---|---|
| `db` | `postgres:18` | – | Datenbank, Daten in `./pgdata` |
| `nats` | `nats:2.15.1-alpine` | – | Event-Bus mit JetStream, Daten in `./natsdata` |
| `migrate` | `value-analyzer` | `db` gesund | migriert, legt neue Rollen an, füllt die Projektionen nach; endet danach |
| `market-data` | `va-market-data` | `db`, `nats`, `migrate` | Universum, Abruf bei Yahoo, Kennzahlen; Tageskurse (D2.3) und News (D6.2, Ersatzquelle GDELT seit D6.6) |
| `scoring` | `va-scoring` | wie oben | Bewertung, Scoring-Profile, Vorschau |
| `notification` | `va-notification` | wie oben | Mails über SMTP: Report, Bestätigungen (D1.6), Depotberichte (D7.5), Sofortmeldungen (D7.7); Healthchecks.io |
| `portfolio` | `va-portfolio` | wie oben | Depots (D3.1), ihre Bewertung (D3.4) und Hinweise (D5), News der Depots (D6.4), Inhalt der Depotberichte (D7.4), Depotstände aus den Abrufen bei der Bank (D9.3b) mit Kasse vom Verrechnungskonto (D9.3c) |
| `depot-gateway` | `va-depot-gateway` | `db`, `nats`, `migrate` | liest fremde Dateiformate (seit D8.3), Bankverbindungen (seit D9.1, Rolle `va_bank`), Abrufe bei der DKB per FinTS mit Freigabe in der App (seit D9.2/D9.3, nur mit `FINTS_PRODUCT_ID` und `BANK_STATE_KEY`), nur für das web-api |
| `web-api` | `va-web-api` | `db`, `nats`, `migrate` | REST, WebSocket, Anmeldung, [Zeitpläne](#zeitpläne), Watchdog |
| `frontend` | `va-frontend` | `web-api` | UI (nginx), Port 8080 |
| `value-analyzer` | `value-analyzer` | `db` | Batch und Werkzeuge, nur mit Profil `run` |

`REG` (Standard `ghcr.io/kaczmarekd`) und `VERSION` (Standard `latest`) in der `.env` wählen die
Images. `latest` folgt `main`, `sha-<commit>` oder eine Version wie `0.3.0` pinnt. Jeder Dienst
bekommt nur die Variablen, die in der Compose-Datei bei ihm stehen. SMTP sieht nur
`notification`, und jeder Service meldet sich mit seiner eigenen Rolle an der Datenbank an
(`va_market_data`, `va_scoring`, `va_notification` seit P5.3, `va_portfolio` seit D3.1, `va_bank`
für depot-gateway seit D9.1). Das
web-api liest mit `va_read`, schreibt Projektionen und Runs mit `va_web` und Konten, Abos und
Berichts-Slots mit `va_identity` (D1.1).

Seit der Sicherheitsprüfung 12/2026 (S01) läuft kein Container aus unseren Images als root: Sie
laufen als `va` (10001), ohne Capabilities (`cap_drop: ALL`, `no-new-privileges`) und mit einem
Dateisystem, das nur lesbar ist (`read_only`). Schreiben dürfen sie nur in `/tmp` (tmpfs, dort
auch der Cache von yfinance) und in ihre Volumes. Batch, `market-data` und `notification` lesen
oder schreiben `./data` und `./logs` und laufen deshalb als Besitzer des Checkouts (`VA_UID`,
`VA_GID`). `db` und `nats` starten als root und bekommen nur `no-new-privileges`.

### Zeitpläne

Alle Termine plant das web-api in der Zeitzone `Europe/Berlin`. Einen Cron im Container gibt es
nicht mehr. Nach `make up` laufen alle Zeitpläne von selbst an: Sie rufen Yahoo und GDELT ab und
verschicken Mails, die Depotberichte auch an andere Nutzer.

| Was | Einstellung | Standard | Arbeit |
|---|---|---|---|
| Wochenlauf | `CRON_SCHEDULE` in der `.env` | `30 7 * * 6`: Samstag 07:30 | market-data, scoring, notification (Report-Mail) |
| Tageskurse der Abdeckung (D2.3) | `PRICE_SCHEDULE` | `30 22 * * 1-5`: Montag bis Freitag 22:30 | market-data ruft ab, portfolio übernimmt die Kurse |
| News der Abdeckung (D6.3) | `NEWS_SCHEDULE`, `NEWS_GDELT` | `0 6-22/4 * * *`: 6 bis 22 Uhr alle vier Stunden, GDELT an | market-data ruft ab, portfolio ordnet sie den Depots zu |
| Depotberichte (D7.3) | je Abo im UI | – | portfolio stellt zusammen, notification verschickt |

Einen verpassten Termin holt das web-api nach einem Neustart bis eine Stunde danach nach, einen
Depotbericht bis sechs Stunden danach. Tageskurse und News schaltet ein Leerzeichen
als Wert ab (`PRICE_SCHEDULE=" "`), GDELT `NEWS_GDELT=false`. Ein leerer Wert schaltet nichts ab:
Compose setzt dann den Standard ein.

## Erstinstallation

Auf der NAS lief das Projekt noch nie (Stand 14.12.2026). Die Erstinstallation erledigt alle
offenen NAS-Punkte der Roadmap in einem Durchgang, Dauer etwa eine Stunde.

**Bereitlegen:**
- Den Namen des UI und den Weg zum Zertifikat (Let's Encrypt oder eigene CA, siehe
  [HTTPS](#https-über-den-reverse-proxy-von-dsm)).
- Das App-Passwort für SMTP, den Namen und die Mail-Adresse des ersten Admins.
- Die Passwörter und die Schlüssel der Signaturen (`BANK_RPC_KEY` und je Dienst einer) laut
  [Die `.env` auf einen Blick](#die-env-auf-einen-blick).
- Optional: die URL von Healthchecks.io und das [Postfach der
  EQS-Alarme](#postfach-der-eqs-alarme-optional-seit-d67). Die FinTS-Produktnummer kommt später
  dazu (D9.5b): bis dahin `FINTS_PRODUCT_ID` leer lassen, `BANK_STATE_KEY` darf schon gesetzt
  sein.

```bash
cd /volume1/docker/
git clone https://github.com/KaczmarekD/AktienAnalyse.git value-analyzer
cd value-analyzer
mkdir -p logs      # sonst legt Docker es als root an, und der Batch darf nicht hinein
id -u; id -g       # Besitzer des Checkouts: VA_UID und VA_GID in der .env
cp .env.example .env
nano .env          # siehe „Die .env auf einen Blick“ unten
make pull          # alle Images aus GHCR, die NAS baut nichts
docker compose run --rm --no-deps --entrypoint python value-analyzer -c "import src.main"
# dazu die Prüfung von depot-gateway aus Regel 2
make up            # db, nats, migrate, Services, web-api, frontend
docker compose ps  # migrate "exited (0)", alle anderen "running" bzw. "healthy"
```

Sind die Pakete in GHCR privat, braucht die NAS einmalig `docker login ghcr.io` mit einem Token,
das nur `read:packages` darf.

### Nach dem ersten Start

1. Den [Reverse-Proxy von DSM](#https-über-den-reverse-proxy-von-dsm) einrichten und das erste
   Admin-Konto anlegen (`create-user --admin`, siehe [Konten](#konten-abdeckung-und-löschen)).
   Danach, sobald es die Oberfläche gibt (D11.4), den
   [zweiten Faktor](#zweiter-faktor-seit-d11) einrichten.
2. Prüfen:
   - `docker compose ps`: `migrate` „exited (0)“; `db`, `nats`, `market-data`, `scoring`,
     `notification`, `portfolio`, `depot-gateway`, `web-api` und `frontend` laufen. Startet einer
     immer wieder neu, nennt `docker compose logs <dienst>` das Feld (siehe [Störungen](#störungen)).
   - `https://<name>` zeigt nach der Anmeldung das UI, `http://<nas-ip>:8080` aus dem LAN
     antwortet nicht.
   - „Meine Depots“ lädt ohne Meldung „… nicht erreichbar“, portfolio antwortet also.
3. Auf der Seite „Läufe“ mit „Lauf starten“ einen Probelauf starten („Mail nur erstellen und
   speichern“). Er läuft durch die drei Services und speichert die Mail, ohne sie zu senden. Der
   erste Abruf dauert länger, weil er die Kurs- und Aktienhistorie erstmals füllt. Der erste
   Bewertungslauf legt das Profil „Standard“ in v1 und v2 an und rechnet mit v2 (ADR-0011, seit
   F2.5b). Unter „Profile“ (nur Admins) steht danach v2 als aktiv, v1 bleibt zum Vergleich.
4. Die Sicherung einrichten wie unter [Backup](#backup) beschrieben.
5. **Optional, eine echte Woche für die Tests:** Nach dem Probelauf `make regression-export`. Die
   neueste Datei in `data/replay/` kann als Replay-Fixture ins Repo (`tests/fixtures/replay/`).
   Für den Vergleich der Profile (F2.5) ist sie nicht mehr nötig, der lief am 09.12.2026 mit
   einem lokalen Abruf.

Altdaten gibt es bei einer Erstinstallation nicht. `make db-import` braucht nur, wer vorher den
Batch ohne Datenbank betrieben hat (Parquet und CSV in `data/`, siehe
[datenhaltung.md](datenhaltung.md#altdaten)).

### Die `.env` auf einen Blick

Vorlage ist `.env.example`. Passwörter nur aus Buchstaben und Ziffern, die der NATS-Nutzer dürfen
auch Bindestriche enthalten, denn alle stehen in Verbindungs-URLs. Je Passwort einmal
`openssl rand -hex 24` erzeugt einen passenden Wert. Fehlt ein Pflichtwert, bricht Compose mit
einem Hinweis wie „VA_WEB_PASSWORD in .env setzen“ ab. Steht noch ein Platzhalter aus der
Vorlage darin (`bitte-aendern…`), startet nichts (S12): `migrate` prüft alle Passwörter der
Datenbank vor dem ersten Zugriff, jeder Dienst seine eigenen, siehe [Störungen](#störungen).

| Variable | Pflicht | Seit | Wert | Bekommt |
|---|---|---|---|---|
| `POSTGRES_PASSWORD` | ja | Phase 2 | Passwort der Rolle `va_owner` | `db`, `migrate`, Batch |
| `VA_APP_PASSWORD`, `VA_READ_PASSWORD` | ja | Phase 2 | legen die Rollen beim ersten Start einer leeren Datenbank an; später ändern sie deren Passwort nicht | `db`; Batch (`va_app`), web-api (`va_read`) |
| `VA_PROFILES_PASSWORD` | ja | P3.3 | | `db`, `migrate` |
| `VA_WEB_PASSWORD` | ja | P4.4 | | `migrate`, web-api |
| `VA_MARKET_DATA_PASSWORD`, `VA_SCORING_PASSWORD`, `VA_NOTIFICATION_PASSWORD` | ja | P5.3 | | `migrate` und der Dienst |
| `VA_IDENTITY_PASSWORD` | ja | D1.1 | | `migrate`, web-api |
| `VA_PORTFOLIO_PASSWORD` | ja | D3.1 | | `migrate`, portfolio |
| `VA_BANK_PASSWORD` | ja | D9.1 | | `migrate`, depot-gateway |
| `NATS_MARKET_DATA_PASSWORD`, `NATS_SCORING_PASSWORD`, `NATS_NOTIFICATION_PASSWORD`, `NATS_WEB_API_PASSWORD`, `NATS_BATCH_PASSWORD` | ja | D1.5 | | `nats` und der Dienst |
| `NATS_PORTFOLIO_PASSWORD` | ja | D3.1 | | `nats`, portfolio |
| `NATS_DEPOT_GATEWAY_PASSWORD` | ja | D8.3 | | `nats`, depot-gateway |
| `BANK_RPC_KEY` | ja | D8.3 | mindestens 32 Zeichen: `openssl rand -hex 32`. Der Platzhalter aus `.env.example` ist zu kurz, mit ihm startet depot-gateway nicht | depot-gateway, web-api (signiert seine Anfragen, D8.4) |
| `MARKET_DATA_RPC_KEY`, `SCORING_RPC_KEY`, `NOTIFICATION_RPC_KEY`, `PORTFOLIO_RPC_KEY` | ja | D10.1 | je Dienst ein eigener, mindestens 32 Zeichen: je einmal `openssl rand -hex 32`. Mit dem Platzhalter startet der Dienst nicht | der Dienst (`RPC_KEY`), web-api (signiert jede Anfrage an ihn) |
| `SMTP_USER`, `SMTP_PASSWORD`, `MAIL_TO` | ja | – | bei Gmail ein App-Passwort; `SMTP_HOST`, `SMTP_PORT`, `SMTP_USE_TLS`, `MAIL_FROM` wie in `.env.example`. Fehlt einer, startet `notification` nicht und nennt das Feld im Log | notification |
| `UI_SERVER_NAMES`, `UI_ORIGINS` | ja | D1.5 | `<name>` und `https://<name>`, siehe [HTTPS](#https-über-den-reverse-proxy-von-dsm) | frontend, web-api |
| `UI_LAN_BIND` | nicht setzen | D1.5 | sonst kommen Geräte im LAN am Proxy vorbei | frontend |
| `UI_RP_ID` | nein | D11.2 | `<name>`, genau der Host aus `UI_ORIGINS`; leer heißt: kein zweiter Faktor. Vor dem ersten Schlüssel festlegen und danach nicht mehr ändern, siehe [Zweiter Faktor](#zweiter-faktor-seit-d11) | web-api |
| `SECOND_FACTOR` | nein | D11.2 | `optional` (Standard), `admins` oder `all`; `admins` und `all` nur mit `UI_RP_ID`, sonst startet das web-api nicht | web-api |
| `UI_RP_NAME` | nein | D11.2 | Name im Dialog des Browsers, Standard `Value-Analyzer` | web-api |
| `FINTS_PRODUCT_ID`, `BANK_STATE_KEY` | nein, nur beide zusammen | D9.2 | Produktnummer der eigenen FinTS-Registrierung; Fernet-Schlüssel, Befehl unten | depot-gateway |
| `EQS_IMAP_HOST`, `EQS_IMAP_USER`, `EQS_IMAP_PASSWORD`, `EQS_AUTHSERV_ID` | nein, nur alle vier | D6.7 | [Postfach der EQS-Alarme](#postfach-der-eqs-alarme-optional-seit-d67); `EQS_IMAP_PORT`, `EQS_IMAP_FOLDER` bei Bedarf | market-data |
| `HEALTHCHECK_URL` | nein | – | URL des Checks bei Healthchecks.io | notification |
| `CRON_SCHEDULE`, `PRICE_SCHEDULE`, `NEWS_SCHEDULE`, `NEWS_GDELT`, `WATCHDOG_FETCH_MINUTES` | nein | – | Standard siehe [Zeitpläne](#zeitpläne) | web-api, market-data |
| `REG`, `VERSION` | nein | P0.6b | `latest` folgt `main`, `sha-<commit>` pinnt | alle Images |
| `VA_UID`, `VA_GID` | ja | S01 | `id -u` und `id -g` des Admins, der geklont hat (etwa 1026 und 100), nie 0: den Checkout nicht als root (`sudo -i`) anlegen. Leer heißt 10001, dann dürfen Batch und `notification` nicht in `./data` und `./logs` schreiben | Batch, market-data, notification |
| `UI_TRUSTED_PROXY` | nein | D1.5 | leer lassen (Standard `gateway`, seit S03), siehe [HTTPS](#https-über-den-reverse-proxy-von-dsm) | frontend |

`BANK_STATE_KEY` erzeugen (nach `make pull`):

```bash
docker compose run --rm --no-deps --entrypoint python depot-gateway -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Fehlt `FINTS_PRODUCT_ID` oder `BANK_STATE_KEY`, bietet depot-gateway keine Bank an, nur Dateien.
Ein ungültiger Wert in einem der beiden oder in `BANK_RPC_KEY` verhindert seinen Start. Geht
`BANK_STATE_KEY` verloren, beginnt jede Bankverbindung neu (einmal mehr in der App freigeben).
Die `.env` gehört deshalb verschlüsselt in die [Sicherung](#backup).

### Postfach der EQS-Alarme (optional, seit D6.7)

Ad-hoc-Mitteilungen, Eigengeschäfte und Stimmrechte kommen aus den Mail-Alarmen von EQS News.
market-data liest dafür ein eigenes Postfach per IMAP über TLS und ändert darin nichts. Ohne die
vier Werte bleibt die Quelle aus.
1. Ein Postfach nur für die Alarme anlegen (IMAP mit TLS, Port 993; bei Gmail mit App-Passwort).
2. Bei eqs-news.com ein kostenloses Konto anlegen, eine Watchlist mit den Aktien der Depots
   pflegen und die Mail-Alarme an dieses Postfach einschalten.
3. In der ersten Mail von EQS den Quelltext öffnen und den obersten Kopf
   `Authentication-Results` lesen: Was vor dem ersten Semikolon steht, ist `EQS_AUTHSERV_ID`
   (bei Gmail `mx.google.com`). Steht dort für die Domain von EQS weder `dkim=pass` noch
   `dmarc=pass`, verwirft market-data die Mails. Der Anbieter muss beides in diesen obersten
   Kopf schreiben; Microsoft 365 tut das nicht.
4. In die `.env`: `EQS_IMAP_HOST`, `EQS_IMAP_USER`, `EQS_IMAP_PASSWORD`, `EQS_AUTHSERV_ID`, bei
   Bedarf `EQS_IMAP_PORT` und `EQS_IMAP_FOLDER`. Nur market-data bekommt sie. Fehlt einer der
   vier, startet market-data nicht und nennt die Felder. Dann `docker compose up -d market-data`.
5. Nach dem nächsten News-Termin steht in `docker compose logs market-data` eine Zeile
   „EQS-Alarme: … Mails, … ohne Prüfung als EQS, … nicht erkannt“. Sind alle „ohne Prüfung“,
   stimmt `EQS_AUTHSERV_ID` nicht; sind alle „nicht erkannt“, passt der Aufbau der Mails nicht
   zum Adapter (Abnahme von D6.7 offen, siehe [news.md](depot/news.md#quellen)).

### Konten, Abdeckung und Löschen

**Konten (seit D1.1):** Den ersten Admin legt ein Kommando im Container des web-api an. Es fragt
das Passwort zweimal ab (mindestens 12 Zeichen):

```bash
docker compose exec web-api python -m va_web_api.admin create-user <name> --admin --email <mail>
```

Weitere Konten legt ein Admin danach im UI unter „Nutzer“ an. Seit D1.5 verlangt jede Ansicht
eine Anmeldung, und die geht nur über HTTPS, denn das Sitzungs-Cookie ist `Secure`: Vor dem ersten
Aufruf den [Reverse-Proxy von DSM](#https-über-den-reverse-proxy-von-dsm) einrichten.

**Gesperrtes Konto (seit der UI-Sichtung, 12/2026):** Nach 5 falschen Passwörtern ist ein Konto
15 Minuten gesperrt, das Log des web-api meldet „Konto … gesperrt“ mit ID und Rolle. Ein Admin hebt
die Sperre im UI unter „Nutzer“ auf („Sperre aufheben“). Ist der einzige Admin gesperrt, geht es im
Container (Exit 1: Konto unbekannt, 2: Datenbank nicht eingerichtet):

```bash
docker compose exec web-api python -m va_web_api.admin unlock-user <name>
```

Die Sperre der Adresse, von der die falschen Passwörter kamen, bleibt bis zum Ende der 15 Minuten.

**Mail-Adresse ändern (seit D1.6):** Ein Nutzer trägt die neue Adresse unter „Konto“ ein. Sie gilt
erst, wenn er den Link aus der Bestätigungsmail öffnet (24 Stunden, einmal). Die Mail schickt
`notification` über dasselbe SMTP wie den Report. Der Link zeigt auf die Adresse, unter der das UI
aufgerufen wurde; hinter dem DSM-Proxy also `https://<name>`. Kommt keine Mail an: `docker compose
logs notification` zeigt „Bestaetigungsmail fuer Nutzer … verschickt“ oder den Fehler.

**Abdeckung (seit D2.2, aus den Depots seit D3.3):** Welche Wertpapiere außerhalb von DAX und
MDAX market-data zusätzlich abruft, meldet portfolio: bei jeder Änderung der Depots, beim Start und
täglich. Eine ISIN, die sich nicht auflösen lässt, steht im Log von market-data („nicht
aufgeloest“). Das Kommando bleibt für Tests und Notfälle; die nächste Meldung von portfolio
ersetzt, was es gesetzt hat. **Beim Update auf D3.3:** Schon der erste Start von portfolio meldet
die Depots, ohne Depots also eine leere Menge. Wer die Abdeckung bisher per Kommando gepflegt hat,
legt die Wertpapiere vorher als Beobachtungsliste an (`POST /api/v1/depots`, bis D3.6 ohne
Oberfläche); die alten Fassungen bleiben in `market_data.coverage_version` erhalten. `set` ersetzt die ganze Menge, `ISIN=SYMBOL` wählt das Listing für
die Kurse (bleibt erhalten, solange portfolio die ISIN meldet):

```bash
docker compose exec market-data python -m va_market_data.coverage set US0378331005 IE00B4L5Y983
```

`show` statt `set` zeigt die aktuelle Menge, `clear` leert sie. Der nächste Wochenlauf holt die Aktien darin
zusätzlich ab; Ranking und Mail ändern sich dadurch nicht. Jeder Titel verlängert den Abruf um
einige Sekunden; bei vielen Titeln `WATCHDOG_FETCH_MINUTES` in der `.env` (Standard 45) erhöhen.
Seit D2.4 frischt der Wochenlauf danach die Stammdaten und ETF-Daten der Abdeckung auf, höchstens
10 Minuten lang. Die Grenze muss Abruf und diese 10 Minuten zusammen abdecken; nie unter 30 setzen.

**Daten einer Person löschen (seit D1.6, ADR-0012):** Konten werden sonst nur deaktiviert, Depots
nur archiviert. Nur auf ausdrücklichen Wunsch der Person löscht ein Kommando alle ihre Daten, seit
D3.1 die Depots (Schema `portfolio`) und das Konto (Schema `identity`), ohne Rückweg. Es braucht
die Rolle des Besitzers und läuft deshalb im Container `value-analyzer`:

```bash
docker compose run --rm value-analyzer python -m src.erase_user <name> --by <admin> --yes
```

Das ältere `python -m va_web_api.admin erase-user` löscht nur das Konto und lässt die Depots stehen.

Ohne `--yes` löscht es nichts. Danach steht in `identity.erasure_log`, dass gelöscht wurde, aber
nicht wen oder was (Hash der Nutzer-ID, Admin, Zeilen je Tabelle). Backups enthalten die Daten, bis
Hyper Backup sie nach seiner Aufbewahrungsfrist verwirft. Jeder kann seine Daten vorher unter
„Konto“ als JSON herunterladen.

### Zweiter Faktor (seit D11)

Ein Konto meldet sich mit Passwort und Sicherheitsschlüssel (YubiKey) an (ADR-0015, Plan:
[zweiter-faktor.md](depot/zweiter-faktor.md)). Seit D11.2 gibt es die Anmeldung in zwei Schritten
und die Verwaltung am eigenen Konto als API, seit D11.3 Status und Reset für Admins und im
Container. Die Oberfläche dafür kommt mit D11.4: Bis dahin `UI_RP_ID` leer lassen, dann ist der
zweite Faktor aus.

**Änderungen an Konten:** Unter „Nutzer“ fragt seit D11.3 jede Änderung nach dem Passwort des
Admins und, sobald er einen Schlüssel hat, jedes Mal auch nach dem Schlüssel oder einem
Wiederherstellungscode. Nach fünf falschen Eingaben in 15 Minuten ist die Verwaltung so lange zu
(429). Skripte, die Konten über die API anlegen, brauchen `confirmation` im Body. Den zweiten Faktor
eines anderen Kontos setzt ein Admin nur zurück, wenn er dafür seinen eigenen Schlüssel berührt, ein
Code genügt nicht. Ein Admin ohne Schlüssel (möglich mit `SECOND_FACTOR=optional`) nimmt dafür das
Kommando unten. Die Kommandos im Container fragen nichts ab.

**Einrichten:**

1. Voraussetzungen: das UI unter `https://<name>` mit einem Zertifikat, das der Browser ohne
   Warnung annimmt (siehe [HTTPS](#https-über-den-reverse-proxy-von-dsm)), und je Admin ein
   YubiKey, besser zwei. Über `http://`, eine IP-Adresse oder einen anderen Namen bietet der
   Browser den Schlüssel nicht an.
2. In die `.env`: `UI_RP_ID=<name>` (genau der Host aus `UI_ORIGINS`) und zunächst
   `SECOND_FACTOR=optional`, dann `make up`. Die Tabellen legt `migrate` schon seit D11.1 an.
3. Jeder Admin meldet sich an, registriert unter „Konto“ seinen Schlüssel (der erste braucht das
   Passwort), falls vorhanden den Ersatzschlüssel, erzeugt die zehn Wiederherstellungscodes und
   lädt sie als CSV herunter. Die Datei getrennt von den Schlüsseln aufbewahren, zusätzlich
   ausgedruckt.
4. Probe: abmelden, mit Schlüssel anmelden. Im Container zeigt der Status Pflicht, Schlüssel
   (Bezeichnung, registriert, zuletzt benutzt) und die übrigen Codes, nichts Geheimes:

   ```bash
   docker compose exec web-api python -m va_web_api.admin second-factor-status <name>
   ```

5. Danach `SECOND_FACTOR=admins` und `make up`. Ein Admin ohne Schlüssel kommt nach der Anmeldung
   nur noch an sein Konto, bis er einen registriert hat. Mit `admins` meldet sich kein Skript mehr
   als Admin an (API-Schlüssel gibt es nicht).

**Wiederherstellen:**

| Fall | Weg |
|---|---|
| Ein Schlüssel verloren, ein zweiter da | Mit dem zweiten anmelden, unter „Konto“ den verlorenen entfernen. |
| Alle Schlüssel weg, Codes da | Passwort, dann „Wiederherstellungscode verwenden“ (Bindestriche egal). Danach den alten Schlüssel entfernen, einen neuen registrieren, neue Codes erzeugen. |
| Schlüssel und Codes weg | Ein Admin setzt unter „Nutzer“ den zweiten Faktor zurück (`POST /api/v1/admin/users/{id}/reset-second-factor`), nie am eigenen Konto und nur mit seinem eigenen Schlüssel; ohne Schlüssel das Kommando unten. Hat die Person auch das Passwort vergessen, zusätzlich ein Einmal-Passwort setzen. |
| Der einzige Admin ist ausgesperrt | Das Kommando unten, auch am eigenen Konto. Wer die NAS verwaltet, ist die letzte Instanz. |

Der Reset widerruft alle Schlüssel und Codes des Kontos und beendet alle seine Sitzungen; das
Protokoll nennt, wer zurückgesetzt hat. Danach meldet sich das Konto nur mit dem Passwort an, mit
Pflicht führt es gleich zur Einrichtung eines neuen Schlüssels. Ohne `--yes` passiert nichts
(Exit 0: zurückgesetzt, 1: Konto unbekannt, 2: nicht bestätigt oder Datenbank nicht eingerichtet):

```bash
docker compose exec web-api python -m va_web_api.admin reset-second-factor <name> --by <admin> --yes
```

Einen Reset per Link in einer Mail gibt es bewusst nicht: Das Postfach wäre sonst der schwächste
Faktor.

**Name des UI ändern:** Jeder Schlüssel gilt nur für die RP-ID, unter der er registriert wurde. Mit
einem neuen `UI_RP_ID` bietet der Browser keinen alten Schlüssel mehr an. Vorher je Konto mit
Schlüssel die Codes bereithalten (nach der Umstellung: Passwort, Code, alte Schlüssel entfernen,
neue registrieren, neue Codes) oder es danach per Kommando zurücksetzen. `UI_RP_ID` nie still
ändern, etwa mit `UI_ORIGINS`: Das web-api leitet ihn deshalb nicht daraus ab.

## Update

Nach einem Merge auf `main` baut die CI die Images, prüft sie und schiebt sie nach GHCR. Auf der
NAS:

```bash
cd /volume1/docker/value-analyzer
make db-backup     # Dump nach backups/
git pull           # Compose-Datei, Fallback-CSV, Doku
make pull
docker compose run --rm --no-deps --entrypoint python value-analyzer -c "import src.main"
# dazu die Prüfung von depot-gateway aus Regel 2
make regression    # schreibt nichts, Exit 0 heißt: alles gleich
make up            # migrate läuft zuerst, dann starten die geänderten Dienste neu
git diff --quiet ORIG_HEAD HEAD -- docker/nats/nats.conf || docker compose restart nats
```

Das Volume `./data` verdeckt die Fallback-CSV im Image, neue Fassungen kommen deshalb mit
`git pull`. Neue Variablen nennt `.env.example`. Ändert `git pull` die Rechte in
`docker/nats/nats.conf` (etwa D3.1, D3.4, D6.3, D7.3, D7.4, D8.3, D9.3a, D9.3b), danach
`docker compose restart nats`: NATS liest die Datei nur beim Start, `make up` startet den
Container nicht neu, wenn sich nur die Datei ändert. Die letzte Zeile oben tut das nur, wenn die
Datei sich seit dem Stand vor `git pull` (`ORIG_HEAD`) geändert hat.

**Update auf D1.5 (einmalig):** Vor `make up` die fünf `NATS_*_PASSWORD` in die `.env` (sonst
bricht Compose mit einem Hinweis ab), `UI_LAN_BIND` aus der `.env` entfernen und den [Reverse-Proxy von
DSM](#https-über-den-reverse-proxy-von-dsm) einrichten. Danach verlangt das UI eine Anmeldung;
ohne Admin-Konto zuerst `create-user --admin` (oben). Stream und Consumer in `./natsdata` bleiben.

## Läufe

- **Geplant:** Das web-api legt zum Termin aus `CRON_SCHEDULE` einen Run an, je Termin einen.
  Einen verpassten Termin holt es bis eine Stunde danach nach, später nicht mehr. Die übrigen
  Termine stehen unter [Zeitpläne](#zeitpläne).
- **Von Hand:** im UI auf der Seite „Läufe“ mit „Lauf starten“. Der Dialog bietet „Mail
  verschicken“ oder einen Probelauf (Mail nur erstellen und speichern), dazu „Daten neu abrufen“.
  Läuft schon ein Run, lehnt das web-api einen zweiten ab.
- **Batch im Prozess:** `make docker-run` (`make docker-dry` ohne Mail) führt einen Lauf ohne
  NATS im Batch-Container aus. Das ist der Notweg, wenn die Services nicht laufen.

## Störungen

| Was man sieht | Ursache und Abhilfe |
|---|---|
| Run bleibt hängen, nach einer Weile „gescheitert (watchdog)“ | Der Watchdog meldet eine Stufe, die zu lange braucht: Abruf 45, Bewertung 5, Mail 5 Minuten. `docker compose logs market-data` (bzw. `scoring`, `notification`) zeigt den Grund, oft ein Rate-Limit von Yahoo. |
| UI meldet 503 „… nicht erreichbar“ | Der zuständige Service läuft nicht. `docker compose ps`, dann `docker compose up -d <dienst>`. |
| Mail „FEHLER beim Batch-Run“ | Eine Stufe ist gescheitert. Die Mail nennt den Grund, die Logs des Dienstes den Rest. |
| Ein Dienst startet nicht, `migrate` „exited (1)“ | `docker compose logs migrate`. Meist fehlt eine Variable oder die Datenbank war nicht bereit; `make up` erneut. |
| `migrate` oder ein Dienst meldet „Platzhalter aus .env.example“ | Die Meldung nennt die Variable, bei einer URL den Nutzer, nie den Wert (S12). Eigene Werte setzen (`openssl rand -hex 24`), dann `make up`. `db` legt `va_owner`, `va_app` und `va_read` nur beim allerersten Start an: Lief es schon mit den Platzhaltern, gelten diese weiter. Bei der Erstinstallation ohne Daten dann `docker compose down`, `pgdata/` leeren (`sudo rm -rf pgdata`) und neu starten, sonst die drei Passwörter mit `ALTER ROLE … PASSWORD` angleichen (`make db-shell`). |
| Batch oder Dry-Run scheitert mit `PermissionError` unter `/app/data` oder `/app/logs` | Die Container laufen ohne root (S01). `VA_UID` und `VA_GID` in der `.env` müssen dem Besitzer des Checkouts entsprechen (`ls -ln`), `logs/` muss vor dem Start existieren (`mkdir -p logs`, sonst `sudo chown` auf den Besitzer). |
| market-data, scoring, notification oder portfolio startet immer wieder neu | `docker compose logs <dienst>` nennt „RPC_KEY fehlt oder hat weniger als 32 Zeichen“: `<DIENST>_RPC_KEY` in der `.env` setzen (D10.1), dann `make up`. |
| `depot-gateway` startet immer wieder neu | `docker compose logs depot-gateway` nennt das Feld, nie den Wert: `BANK_RPC_KEY` kürzer als 32 Zeichen, `BANK_STATE_KEY` kein Fernet-Schlüssel oder `FINTS_PRODUCT_ID` mit anderen Zeichen als Buchstaben und Ziffern. Bis dahin meldet das UI bei Dateien in fremdem Format und unter „Banken“ 503, das eigene Dateiformat geht weiter. |
| Der Browser bietet den YubiKey nicht an, oder die Anmeldung meldet „Diese Adresse unterstützt keinen Sicherheitsschlüssel“ | Das UI über `https://<name>` aufrufen, nicht über die IP-Adresse oder Port 8080; das Zertifikat muss ohne Warnung gelten; `UI_RP_ID` muss genau `<name>` sein. Siehe [Zweiter Faktor](#zweiter-faktor-seit-d11). |
| `web-api` startet nicht, das Log nennt `WEB_API_SECOND_FACTOR` oder `WEB_API_WEBAUTHN_RP_ID` | Eine Pflicht (`SECOND_FACTOR=admins` oder `all`) braucht `UI_RP_ID`, und `UI_ORIGINS` muss eine Origin mit genau diesem Host enthalten (MFA-09). Werte angleichen, dann `make up`. |
| Unter „Banken“ lässt sich keine Verbindung anlegen | depot-gateway bietet keine Bank an: `FINTS_PRODUCT_ID` oder `BANK_STATE_KEY` fehlt (D9.5b). |
| Keine Mail und kein Ping am Samstag | Healthchecks.io meldet den fehlenden Ping. `docker compose logs web-api` zeigt, ob der Run angelegt wurde. |
| Ein Dienst startet immer wieder neu, das Log nennt „Stream … weicht in … ab und wird nicht genutzt“ | Ein Stream hat einen anderen Aufbau als vorgegeben (`StreamTampered`, D7.4 und D10.2). Siehe [Stream weicht ab](#stream-weicht-ab). |

Die Logs liegen bei Docker (`make logs` oder `docker compose logs -f <dienst>`). Für die Spans
eines Runs `OTEL_TRACES_EXPORTER=console` in der `.env` setzen und `make up`: Jeder Dienst schreibt
dann seine Spans als JSON ins Log, alle Spans eines Runs haben dieselbe Trace-ID (P5.5).

### Stream weicht ab

Die Rechte in NATS prüfen nur, wer einen Stream anlegen darf, nicht seinen Aufbau. Leitet ein
Stream weiter, schreibt er um, speichert er anders, hat er fremde Subjects, bewahrt `VA_PRIVATE`
länger als 24 h auf oder verwirft er Nachrichten ohne Consumer, nutzt ihn kein Dienst: Ein Dienst
endet beim Start oder nach dem Wiederverbinden, das web-api antwortet mit 503 und prüft alle
30 Sekunden erneut. Die Meldung nennt den Stream und die Felder, nie die Subjects. Ein solcher
Stream heißt: Ein Dienst oder jemand mit Zugang zu NATS hat ihn angelegt. Die Logs aller Dienste
prüfen, dann:

- **`VA_PRIVATE`** liegt nur im Speicher. `docker compose restart nats` leert ihn, danach legen ihn
  die Dienste wie vorgegeben neu an (D10.2), auch ohne eigenen Neustart.
- **`VA_EVENTS`** liegt in `./natsdata`. Alle Dienste anhalten (`docker compose stop`), den Ordner
  beiseitelegen statt ihn zu löschen (`mv natsdata natsdata.<datum>`), dann `make up`: NATS beginnt
  leer, die Dienste legen Stream und Consumer neu an. Zustellungen, die noch offen waren, fehlen
  danach; die Fachdaten liegen in Postgres, ein Lauf lässt sich im UI neu starten.

Erscheint die Meldung danach wieder, hat ein Dienst den Stream angelegt, bevor die anderen es
konnten: alle Dienste anhalten, Images und `.env` prüfen (`make pull`), dann `make up`.

## Secrets

Zugangsdaten stehen in der `.env` neben der Compose-Datei. Die Datei gehört dem Admin und ist
nicht im Repo. Jeder Dienst bekommt nur die Variablen, die er braucht, über die API ist keine
lesbar. Docker-Secrets (`/run/secrets`) sind möglich, aber nicht umgesetzt.

## Backup

Die Datenbank in `./pgdata` ist die einzige Quelle der Wahrheit, gelöscht wird dort nie etwas.

- **Dump:** `make db-backup` schreibt einen Dump (`pg_dump -Fc`) nach
  `backups/value_analyzer_<datum>_<zeit>.dump`. Er ist die verlässliche Sicherung. Eine Kopie von
  `pgdata/` im laufenden Betrieb kann inkonsistent sein. Alte Dumps bleiben liegen.
- **Einrichten (einmalig):**
  - Im DSM-Aufgabenplaner eine geplante Aufgabe anlegen: benutzerdefiniertes Skript, Benutzer
    `root`, wöchentlich nach dem Lauf, etwa Sonntag 03:00:
    ```bash
    cd /volume1/docker/value-analyzer && make db-backup
    ```
  - Eine Hyper-Backup-Aufgabe für den Projektordner anlegen, mit `backups/`, `data/` und der
    `.env`. Das Ziel verschlüsseln, denn die `.env` enthält die Passwörter.
- **Vor jedem Update** zusätzlich `make db-backup` (siehe [Update](#update)).
- **Zweiter Faktor (D11):** nichts Neues. Die Datenbank enthält nur die öffentlichen Schlüssel und
  die Hashes der Codes; eine Wiederherstellung bringt die Schlüssel mit.
- **`./natsdata`** braucht kein Backup. Der Stream hält Zustellungen 30 Tage, die Fachdaten liegen
  in Postgres.

## Überwachung

- Healthchecks.io bleibt der Dead-Man's-Switch (`HEALTHCHECK_URL`). notification pingt bei
  geplanten Runs, bei einem Fehlschlag mit `/fail` ([events.md](events.md)).
- `db` und `nats` haben einen Healthcheck, die Services starten erst danach.
- Docker rotiert die Logs.
- Tracing: siehe Störungen. Ein Grafana-Stack (etwa `grafana/otel-lgtm`) wäre mit einem
  OTLP-Exporter möglich, ist aber nicht vorgesehen.
