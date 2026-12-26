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

# Existing deployments with an offline .pt checkpoint may stay on PyTorch.
export WHISPER_ENGINE="${WHISPER_ENGINE:-auto}"
export MODEL_PRELOAD="${MODEL_PRELOAD:-1}"
if ! python -c 'from download_models import installed; raise SystemExit(0 if installed() else 1)'; then
  if [ "${DOWNLOAD_MODELS:-1}" != "1" ]; then
    if [ "$WHISPER_ENGINE" = auto ] && [ "${WHISPER_PROVIDER:-local}" = local ] &&
       WHISPER_ENGINE=original python -c 'from download_models import installed; raise SystemExit(0 if installed() else 1)'; then
      export WHISPER_ENGINE=original
      echo "Mode sense descàrregues. Es conserva el model local de Whisper en format .pt."
    else
      echo "Falten models o la configuració ha canviat. Activa DOWNLOAD_MODELS=1 per preparar-los." >&2
      exit 1
    fi
  else
    echo "Preparant els models en segon pla. Ja pots obrir Fonètica."
    export FONETICA_SETUP_MODELS=1
  fi
fi

exec "$@"
