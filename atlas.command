#!/usr/bin/env bash
# ATLAS launcher — double-click me in Finder (PHASE7_SPEC Section 7).
# --wait blocks until healthchecks pass, so the browser never opens on a dead
# port. Closing this Terminal window leaves ATLAS running; `make down` stops it.
set -euo pipefail
cd "$(dirname "$0")"
docker compose up -d --wait
open http://localhost:8080
docker compose logs -f api web
