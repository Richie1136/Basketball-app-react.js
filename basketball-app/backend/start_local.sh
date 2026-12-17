#!/bin/bash
cd -- "$(dirname -- "$0")" || exit 1

if ! python3 -c 'import time; from server import load_recent_results_cache, STANDINGS_CACHE_TTL_SECONDS; c = load_recent_results_cache("2027"); raise SystemExit(0 if c and time.time() - c["saved_at"] < STANDINGS_CACHE_TTL_SECONDS else 1)'; then
  python3 refresh_recent_results.py || echo 'Refresh failed; starting Flask anyway.'
fi 

exec python3 server.py