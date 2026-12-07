#!/usr/bin/env bash
# Run SMSGrid locally. Creates the venv on first use, seeds nothing automatically.
set -euo pipefail
cd "$(dirname "$0")/.."

PORT="${PORT:-8099}"
DB="${SMSGRID_DB:-$HOME/.local/share/smsgrid/smsgrid.db}"
mkdir -p "$(dirname "$DB")"

if [ ! -x .venv/bin/python ]; then
  echo "creating .venv…"
  python3 -m venv .venv
  .venv/bin/python -m pip -q install -r requirements.txt
fi

export SMSGRID_DB="$DB"
# Seed on first run so the UI isn't empty on a fresh install.
if [ ! -f "$DB" ]; then
  .venv/bin/python -m smsgrid seed || true
fi

echo "SMSGrid → http://127.0.0.1:$PORT   (db: $DB)"
exec .venv/bin/python -m smsgrid serve --port "$PORT"
