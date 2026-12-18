# syntax=docker/dockerfile:1.7
# frontend-Image (P3.6, docs/architecture/frontend.md): Angular-Build, ausgeliefert von nginx
# ohne root. Gebaut nur in der CI (ADR-0008): Node laeuft nie auf der NAS, die NAS zieht das
# fertige Image aus GHCR. Lokal: make local-ui.
FROM node:24.22.2-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.30.6-alpine AS nginx
LABEL org.opencontainers.image.source="https://github.com/KaczmarekD/AktienAnalyse"
LABEL org.opencontainers.image.description="Value-Analyzer: Web-UI (Angular) hinter nginx"
# Hostnamen, unter denen das UI aufgerufen wird; alle anderen bekommen keine Antwort.
# Auf der NAS setzt docker-compose.yml den Wert aus UI_SERVER_NAMES.
ENV VA_SERVER_NAMES="localhost 127.0.0.1"
# D1.5: Wem nginx X-Forwarded-For glaubt (docker-compose.yml: UI_TRUSTED_PROXY). Seit S03 (UI-Sichtung
# 12/2026) nur dem Gateway des Docker-Netzes, ueber das der DSM-Proxy ankommt, statt dem ganzen
# 172.16.0.0/12; "none" niemandem. Den Wert setzt 16-va-trusted-proxy.envsh vor dem envsubst.
ENV VA_TRUSTED_PROXY="gateway"
COPY --chmod=0755 nginx/16-va-trusted-proxy.envsh /docker-entrypoint.d/
COPY nginx/default.conf.template /etc/nginx/templates/default.conf.template
EXPOSE 8080

# E2E-Stack (U5.2, make local-e2e): dasselbe nginx mit dem Angular-Build aus frontend/dist.
# Der Build-Kontext "dist" kommt aus docker-compose.e2e.yml; Node laeuft dafuer nicht im Docker.
FROM nginx AS prebuilt
COPY --from=dist . /usr/share/nginx/html

# Das Image fuer die NAS (Standard, letzte Stufe)
FROM nginx
COPY --from=build /app/dist/va-frontend/browser /usr/share/nginx/html
