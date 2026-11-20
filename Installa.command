#!/bin/zsh
set -eu
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
TASK_APP_DIR="${0:A:h}"
TASK_RUNTIME="${PROVA_FONETICA_RUNTIME:-${TASK_APP_DIR}/work/prova-fonetica}"
cd "$TASK_APP_DIR"
if ! command -v uv >/dev/null; then
  print 'Cal instal·lar uv: https://docs.astral.sh/uv/getting-started/installation/'
  exit 1
fi
if ! command -v ffmpeg >/dev/null; then
  print 'Cal instal·lar FFmpeg. Amb Homebrew: brew install ffmpeg'
  exit 1
fi
if [[ ! -x "$TASK_RUNTIME/.venv/bin/python" ]]; then
  uv venv --python 3.11 "$TASK_RUNTIME/.venv"
fi
uv pip sync requirements.lock --python "$TASK_RUNTIME/.venv/bin/python" --no-cache --quiet
uv pip install -r requirements-server.txt --python "$TASK_RUNTIME/.venv/bin/python" --quiet
"$TASK_RUNTIME/.venv/bin/python" -u download_models.py
print 'Instal·lació preparada. Obre Inicia.command per començar.'
