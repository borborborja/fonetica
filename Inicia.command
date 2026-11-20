#!/bin/zsh
set -eu
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
TASK_APP_DIR="${0:A:h}"
TASK_RUNTIME="${PROVA_FONETICA_RUNTIME:-${TASK_APP_DIR}/work/prova-fonetica}"
cd "$TASK_APP_DIR"
if [[ ! -x "$TASK_RUNTIME/.venv/bin/python" || ! -f "$TASK_RUNTIME/models/manifest.json" ]]; then
  print 'Primer obre Installa.command per preparar els models.'
  exit 1
fi
if "$TASK_RUNTIME/.venv/bin/python" -c 'import json,urllib.request,sys; x=json.load(urllib.request.urlopen("http://127.0.0.1:8765/api/status", timeout=1)); sys.exit(0 if x.get("service")=="prova-fonetica" else 1)' 2>/dev/null; then
  open 'http://127.0.0.1:8765'
  exit 0
fi
exec "$TASK_RUNTIME/.venv/bin/python" -u server.py --open
