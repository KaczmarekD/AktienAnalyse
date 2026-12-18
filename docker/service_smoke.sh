#!/usr/bin/env bash
# Smoke-Test der Service-Images (P5.1): Aufruf docker/service_smoke.sh <tag>, etwa ci.
# Je Image: Der Service ist importierbar, kein anderer Service steckt darin, und der Start
# ohne Konfiguration endet mit Exit 2 (Konfigurationsfehler, kein Absturz).
# S01 (UI-Sichtung 12/2026): Jedes Image, auch das App-Image, laeuft ohne root und startet wie
# in docker-compose.yml: ohne Rechte, Dateisystem nur lesbar, /tmp als tmpfs.
set -euo pipefail

hardened=(--read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges:true)

tag="${1:-ci}"
modules=(va_market_data va_scoring va_notification va_portfolio va_web_api va_depot_gateway)
declare -A images=(
  [va_market_data]=va-market-data
  [va_scoring]=va-scoring
  [va_notification]=va-notification
  [va_portfolio]=va-portfolio
  [va_web_api]=va-web-api
  [va_depot_gateway]=va-depot-gateway
)

for module in "${modules[@]}"; do
  image="${images[$module]}:$tag"
  echo "== $image"
  docker run --rm "${hardened[@]}" --entrypoint python "$image" \
    -c "import os, $module, va_platform.service; assert os.getuid() != 0, 'laeuft als root'"
  for other in "${modules[@]}"; do
    [[ "$other" == "$module" ]] && continue
    if docker run --rm --entrypoint python "$image" -c "import $other" 2>/dev/null; then
      echo "FEHLER: $image enthaelt auch $other" >&2
      exit 1
    fi
  done
  if [[ "$module" != "va_web_api" ]]; then
    status=0
    docker run --rm "${hardened[@]}" "$image" >/dev/null 2>&1 || status=$?
    if [[ "$status" -ne 2 ]]; then
      echo "FEHLER: $image endet ohne Konfiguration mit $status statt 2" >&2
      exit 1
    fi
  fi
done
echo "== value-analyzer:$tag"
docker run --rm "${hardened[@]}" --entrypoint python "value-analyzer:$tag" \
  -c "import os, src.main, src.db.migrate; assert os.getuid() != 0, 'laeuft als root'"
echo "Service-Images in Ordnung"
