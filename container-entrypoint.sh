#!/bin/sh
set -eu
umask 077

case "${PROVA_FONETICA_MODE:-}" in
  ephemeral|persistent) ;;
  *) echo "Configura PROVA_FONETICA_MODE com ephemeral o persistent." >&2; exit 1 ;;
esac

mkdir -p "${PROVA_FONETICA_MODELS:-/models}" "${PROVA_FONETICA_RUNTIME:-/runtime}" "${PROVA_FONETICA_DATA:?}/tmp"
export TMPDIR="${PROVA_FONETICA_DATA}/tmp"

python - <<'PY'
import os

mode = os.environ['PROVA_FONETICA_MODE']
provider = os.environ.get('WHISPER_PROVIDER', 'local')
if provider not in {'local', 'openai'}:
    raise SystemExit('WHISPER_PROVIDER ha de ser local o openai.')
if provider == 'openai' and not os.environ.get('OPENAI_API_KEY', '').strip():
    raise SystemExit('Falta OPENAI_API_KEY al .env per utilitzar Whisper en línia.')
if mode == 'persistent':
    password = os.environ.get('APP_PASSWORD', '')
    if not os.environ.get('APP_USERNAME', '').strip() or len(password) < 12 or password.startswith('<'):
        raise SystemExit('El mode persistent necessita APP_USERNAME i APP_PASSWORD de 12 caràcters o més al .env.')
    secret = os.environ.get('APP_SECRET_KEY', '')
    if len(secret) < 32 or secret.startswith('<'):
        raise SystemExit('El mode persistent necessita APP_SECRET_KEY de 32 caràcters o més.')
PY

if ! python - <<'PY'
import json
import os
from settings import MODELS, XEUS_REVISION, WHISPER_MODEL

try:
    manifest = json.loads((MODELS / 'manifest.json').read_text())
    assert (MODELS / 'phoneticxeus' / 'model.safetensors').is_file()
    assert (MODELS / 'phoneticxeus' / 'config.json').is_file()
    assert (MODELS / 'phoneticxeus' / 'REVISION').read_text().strip() == XEUS_REVISION
    provider = os.environ.get('WHISPER_PROVIDER', 'local')
    assert manifest['whisper'].get('provider', 'local') == provider
    if provider == 'local':
        assert (MODELS / 'whisper' / (WHISPER_MODEL + '.pt')).is_file()
    else:
        assert manifest['whisper']['model'] == os.environ.get('OPENAI_TRANSCRIPTION_MODEL', 'whisper-1')
except (OSError, ValueError, KeyError, AssertionError):
    raise SystemExit(1)
PY
then
  if [ "${DOWNLOAD_MODELS:-1}" != "1" ]; then
    echo "Falten models o la configuració ha canviat. Activa DOWNLOAD_MODELS=1 per preparar-los." >&2
    exit 1
  fi
  echo "Preparant els models que falten; el primer inici pot trigar uns minuts."
  python /app/download_models.py
fi

exec "$@"
