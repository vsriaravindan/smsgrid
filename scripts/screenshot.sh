#!/usr/bin/env bash
# Capture evidence for the visual gate.
#   ./scripts/screenshot.sh [base_url] [out_dir]
# Requires headless chromium; set ORCA_BROWSER_EXECUTABLE to override the default path.
set -euo pipefail
cd "$(dirname "$0")/.."

BASE="${1:-http://127.0.0.1:8099}"
OUT="${2:-build/shots}"
CHROME="${ORCA_BROWSER_EXECUTABLE:-/home/ubuntu/.hermes/tools/chromium-1254/chrome-linux64/chrome}"
mkdir -p "$OUT"

shot() { # name, path, w, h
  "$CHROME" --headless=new --disable-gpu --no-sandbox --hide-scrollbars --force-device-scale-factor=1 \
    --window-size="$3,$4" --virtual-time-budget=4000 \
    --screenshot="$OUT/$1.png" "$BASE$2" >/dev/null 2>&1
  echo "$OUT/$1.png"
}

# Desktop routes
for r in "" "#/codes" "#/money" "#/reminders" "#/orders" "#/rules" "#/settings"; do
  n=$(echo "$r" | sed 's|^#/||; s|/|_|g'); n=${n:-inbox}
  shot "d-$n" "/$r" 1440 900
done
# A conversation: first thread id from the API
TID=$(curl -s "$BASE/api/threads?limit=1" | python3 -c "import sys,json;d=json.load(sys.stdin);print(d['items'][0]['id'] if d.get('items') else '')" 2>/dev/null || true)
[ -n "$TID" ] && shot "d-conversation" "/#/c/$TID" 1440 900

# Mobile
for r in "" "#/codes" "#/money"; do
  n=$(echo "$r" | sed 's|^#/||; s|/|_|g'); n=${n:-inbox}
  shot "m-$n" "/$r" 390 844
done

echo "done"
