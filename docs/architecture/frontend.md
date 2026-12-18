# Frontend

> **Status:** Umgesetzt in Phase 3, Echtzeit seit P4.6, neu gestaltet mit Track G (Papier-Design,
> [Spec](ui-neugestaltung.md)), siehe [Roadmap](roadmap.md). Entscheidung:
> [ADR-0005](../adr/0005-angular-frontend-eigener-container.md).

## Stack

| Baustein | Wahl | Hinweis |
|---|---|---|
| Framework | Angular 22 | zoneless und OnPush als Standard, Signal Forms und Resource-API stabil, Tests mit Vitest |
| Build | Node 24 LTS, nur in CI | Angular 22 setzt Node ≥ 22 und TypeScript 6 voraus. Node läuft nie auf der NAS ([ADR-0008](../adr/0008-zielhardware-j4125.md)). |
| State | NgRx SignalStore + Events-Plugin (NgRx ≥ 21) | Server-Events werden zu Store-Events |
| API-Client | @hey-api/openapi-ts: Angular-Plugin (`httpResource`) + Zod-v4-Plugin | aus der OpenAPI-Beschreibung des web-api generiert |
| WebSocket-Typen | aus den Pydantic-Modellen in `va-contracts` (JSON-Schema → TypeScript) | eine Quelle für Python und TypeScript |
| UI-Bibliothek | Angular Material (entschieden am 31.10.2026) | vom Angular-Team, zieht mit jeder Angular-Version mit; die Tabelle mit Sortierung und Filtern reicht für 90 Titel, ein Grid wie AG Grid ist nicht nötig |
| Gestaltung | [Styleguide](styleguide.md), verbindlich; Papier-Design nach [ui-neugestaltung.md](ui-neugestaltung.md) | Graustufen nur in `src/styles/_paper.scss`, Tokens und Muster-Klassen unter `src/styles/`, gemeinsame Komponenten unter `src/app/shared/ui/`, Begriffe und Tooltips aus `src/app/shared/glossary/` |
| Bundle | Start-Bundle höchstens 500 kB, darüber bricht der Build (`angular.json`, Budget `initial`) | Seiten laden einzeln (`loadComponent`). zod lädt nur mit den Seiten, die den erzeugten Client mit Prüfung nutzen (Profil-Editor, Läufe); die deutschen Meldungen setzt `shared/zod-de.ts`, nur die Ansichten mit Formular importieren es. App-Leiste und Ansicht laden nach dem Start (`@defer`), mit ihnen Tooltip, Overlay und die Voreinstellungen (`shell-scope.ts`, G9). Stand 04.12.2026 nach G9: 398 kB (vorher 498 kB) |

## Ansichten

Seit P3.7 (U4) gibt es die Ansichten, seit P4.6 mit Echtzeit. Track G hat sie neu gestaltet: Jede
beantwortet eine Frage, jedes Bedienelement, jeder Spaltenkopf und jedes Kürzel hat einen Tooltip
aus dem Glossar.

| Ansicht | Frage | Inhalt |
|---|---|---|
| Ranking (`/ranking`) | Welche Titel sind günstig und solide? | Kennzahlkarten als Filter, Index und Suche, Spaltenwahl nach Faktorgruppen, Composite mit Balken, Value-Trap als Badge mit den Schwellen des Profils, Live-Update bei neuem Ranking |
| Titel-Detail (`/instruments/:symbol`) | Warum steht er dort? | Rang „von N“ mit Veränderung, Scores mit Abdeckung, Kennzahlen mit Perzentil je Faktor, Sparkline und Verlauf |
| Läufe (`/runs`) | Lief der letzte Lauf sauber? | Karte „Letzter Lauf“, Historie mit Live-Fortschritt, „Lauf starten“ als Dialog (verschicken oder Probelauf, Daten neu abrufen) |
| Lauf-Detail (`/runs/:runId`) | Was ist passiert? | Überblick, erste Fehlerzeile, technische Details eingeklappt, Mail im abgeschotteten iframe |
| Scoring-Profile (`/profiles`, `/profiles/:id`) | Womit rechnet der nächste Lauf? | Karten mit aktiver und neuester Version; Editor in Prozent und Mio. € mit Live-Vorschau, Speichern-Leiste, Versionen, Aktivieren ([scoring-profile.md](scoring-profile.md)) |
| Begriffe (`/glossary`) | Was heißt das? | Alle Einträge des Glossars nach Gruppen, mit Anker und Suche |

## Datenzugriff und Echtzeit

- **REST:** Die generierten `httpResource`-Funktionen hängen an Signals. Ändern sich Filter oder
  IDs, lädt Angular automatisch nach.
- **RealtimeService:**
  - kapselt `rxjs/webSocket` mit dem Subprotokoll `va.v1`,
  - baut Verbindungen mit wachsender Wartezeit und Zufallsanteil neu auf,
  - stellt den Verbindungsstatus als Signal bereit (Anzeige „offline“ im UI),
  - merkt sich die letzte `seq` und schickt sie beim Wiederverbinden als `resumeFrom`,
  - gibt Servernachrichten als NgRx-Events weiter (`eventGroup({ source: 'Server', … })`).
- **Stores** reagieren mit `withReducer` (z. B. Fortschritt übernehmen) oder laden über
  `withEventHandlers` nach (z. B. bei `resync` oder neuem Ranking).
- Protokoll und Synchronisationsregeln: [web-api-realtime.md](web-api-realtime.md).
- **Umgesetzt seit P4.6** (`frontend/src/app/shared/realtime/`):
  - Der `RealtimeService` startet mit der App (`provideAppInitializer`) und abonniert `runs`,
    `ranking` und `profiles`.
  - Der `LiveStore` (SignalStore mit `withReducer`) zählt je Topic eine Version und hält den
    Fortschritt laufender Runs.
  - Runs und Ranking lesen die Version und laden neu, wenn sie steigt. Die Toolbar zeigt
    „offline“.
  - Die Protokoll-Typen in `protocol.ts` sind von Hand gespiegelt. Das Golden-Schema
    `tests/golden/realtime/v1.json` macht Änderungen am Protokoll sichtbar.

## Container

Seit P3.6 gibt es ihn wirklich: [frontend/Dockerfile](../../frontend/Dockerfile) und
[frontend/nginx/default.conf.template](../../frontend/nginx/default.conf.template). Die Skizzen
unten zeigen die Idee, die Dateien den Stand.

- **Hostnamen:** Erlaubt sind die Namen aus `UI_SERVER_NAMES`. nginx setzt sie beim Start ein,
  alle anderen Hostnamen bekommen `return 444`.
- **web-api:** `/api/` geht mit `^~` an das web-api. Es wird erst bei der Anfrage aufgelöst
  (Docker-DNS), nginx startet also auch, wenn das web-api noch fehlt.
- **Sicherheits-Header:** CSP mit `script-src 'self'`, `X-Frame-Options DENY`, `nosniff`,
  `Referrer-Policy same-origin`, seit 12/2026 (S06, S07) dazu `Permissions-Policy` (Kamera,
  Mikrofon, Standort, Zahlung, USB aus), `Cross-Origin-Opener-Policy` und
  `Cross-Origin-Resource-Policy` (`same-origin`) und `Cache-Control: no-store` für alles unter
  `/api/`. Den Cache-Kopf wählt eine `map` nach dem Pfad, denn kein Abschnitt setzt ein eigenes
  `add_header`, sonst gingen die übrigen Header dort verloren.
- **Access-Log ohne Query (S10):** Das Log schreibt Pfad und Referer ohne `?…`
  (`log_format va_no_query`), so landet das Token aus `/confirm-email?token=…` nie im Log.
- **Client-Adresse (S03):** `X-Forwarded-For` übernimmt nginx nur vom Gateway des Docker-Netzes
  (`VA_TRUSTED_PROXY=gateway`, erkannt beim Start von `16-va-trusted-proxy.envsh`), auch im
  E2E-Stack, wo der Test an der Stelle des DSM-Proxys steht; lokal von niemandem (`none`).
- **Kein Inline-Skript im Build (seit U5.3):** Angular legt das Stylesheet beim Inlining der
  kritischen CSS mit `media="print"` an und schaltet es per Inline-Skript um. Die CSP blockiert
  das Skript, die globalen Styles griffen dann nie. Der Browser-Test hat das gefunden. Deshalb
  steht in `angular.json` `inlineCritical: false`, und `tests/test_nginx_conf.py` prüft das.
- **Cache:** `index.html` wird nie gecacht, Dateien mit Hash im Namen ein Jahr.
- **Swagger:** `/api/docs` lädt sein Skript von einem CDN und geht hinter nginx nicht. Seit
  12/2026 (S11) gibt es es nur mit `WEB_API_DOCS=true`: im lokalen Stack und mit `make api`
  direkt am web-api auf Port 8000, auf der NAS und im E2E-Stack nicht. `openapi.json` bleibt
  überall (NUT-09).

Der `frontend`-Container ist der **einzige Einstiegspunkt** im LAN. Er liefert den Angular-Build
aus und leitet `/api/*` und `/ws` intern an das web-api weiter. Für den Browser ist alles eine
einzige Adresse. Deshalb braucht es kein CORS und keine API-URL im Build (nur relative Pfade), und
dasselbe Image läuft lokal wie auf der NAS.

```dockerfile
# frontend/Dockerfile – Skizze (Build nur in CI)
FROM node:24-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npx ng build --configuration production

FROM nginxinc/nginx-unprivileged:alpine
COPY nginx/default.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist/va-frontend/browser /usr/share/nginx/html
```

```nginx
# frontend/nginx/default.conf – Skizze
server {
    listen 8080 default_server;
    return 444;                                   # unbekannter Host (DNS-Rebinding): Verbindung zu
}

server {
    listen 8080;
    server_name nas nas.local 192.168.178.10;     # an das eigene Netz anpassen
    root /usr/share/nginx/html;
    server_tokens off;

    location / {
        try_files $uri $uri/ /index.html;         # Routing der Single-Page-App
    }
    location = /index.html {
        add_header Cache-Control "no-cache";
    }
    location ~* \.(?:js|css|woff2?)$ {
        add_header Cache-Control "public, max-age=31536000, immutable";   # Dateinamen mit Hash
    }
    location /api/ {
        proxy_pass http://web-api:8000;
    }
    location /ws {
        proxy_pass http://web-api:8000;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_read_timeout 1h;                    # deutlich laenger als das Ping-Intervall
    }
}
```

Die Content-Security-Policy steht seit P3.6 in nginx. `connect-src 'self'` deckt auch den
WebSocket auf demselben Host ab (`ws:`/`wss:`), seit P4.6 im Browser-Test geprüft.

## Regeln für getrennte Deployments

Frontend und Backend werden unabhängig ausgerollt. Deshalb braucht die Schnittstelle Disziplin:

- Die REST-API bleibt unter `/api/v1` versioniert, Änderungen sind additiv.
- Die CI vergleicht den OpenAPI-Snapshot mit dem Stand am Abzweigpunkt von `main`
  (`oasdiff breaking`, seit P3.8, `docker/api-breaking.sh`, lokal `make api-breaking`) und bricht
  bei inkompatiblen Änderungen ab: entfernte Pfade, entfernte Pflichtfelder einer Antwort, neue
  Pflichtfelder einer Anfrage. Neues ist erlaubt.
- Das WebSocket-Protokoll ist über das Subprotokoll `va.v1` versioniert.
- Reihenfolge beim Update: erst das Backend (abwärtskompatibel), dann das Frontend.

## Lokale Entwicklung

`ng serve` mit einer Proxy-Konfiguration, die `/api` und `/ws` an das lokal laufende web-api
weiterleitet. So ist auch in der Entwicklung alles eine Adresse, genau wie hinter nginx.

Seit P3.5 (Code unter `frontend/`, Befehle in [frontend/README.md](../../frontend/README.md)):

- `make ui-install`, dann `make api` oder `make local-up` für das web-api und `make ui` für das
  UI unter <http://localhost:4200>. `frontend/proxy.conf.json` leitet `/api` an
  `127.0.0.1:8000`.
- Der API-Client unter `frontend/src/app/api/` entsteht mit hey-api aus dem OpenAPI-Snapshot
  `tests/golden/openapi/v1.json` (`make ui-api`). Es gibt `httpResource`-Funktionen wie
  `latestRankingResource` und Zod-4-Schemas. Er wird committet und nie von Hand geändert. Die
  CI erzeugt ihn neu und bricht ab, wenn er nicht zum Snapshot passt.
- Die Operation-IDs der API sind die Funktionsnamen des web-api, daraus entstehen die Namen im
  Client.
- Profil-Editor (seit P3.7, `/profiles`): Signal Forms (`form`, `[formField]`), geprüft mit
  `validateStandardSchema` und dem erzeugten `zProfileParamsV1Input`. Seit G7 zeigt er Anteile in
  Prozent und die Größenschwelle in Mio. €, das Modell bleibt bei 0 bis 1 und Euro; Feldfehler
  nennen den Bereich in dieser Einheit. Die Live-Vorschau wartet 300 ms (`PREVIEW_DEBOUNCE_MS`).
  Speichern schickt `If-Match`, eine 409 bietet „Neu laden“ an.
- Tests: Vitest je Ansicht mit den Daten aus `testing/fixtures.ts`, dazu die Prüfungen aus
  `testing/tooltips.ts` (Tooltip an jedem Bedienelement, kein Kürzel ohne Erklärung, Spaltenköpfe
  mit `scope`). Die Browser-Tests unter `frontend/e2e/` laufen gegen einen Stack
  (`make local-e2e`, CI): `ui.spec.ts` für die Abläufe, `design.spec.ts` für Tooltips bei Hover
  und Tastaturfokus und axe (`@axe-core/playwright`) auf jeder Route, hell und dunkel, ohne Befund
  der Stufen „serious“ und „critical“.
- Keine Ressourcen aus dem Internet: Systemschrift statt Roboto von Google Fonts, keine Icon-Fonts
  von außen. Das UI läuft im LAN, und jeder Aufruf ginge sonst an Google.
