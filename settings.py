import os
from pathlib import Path

APP_VERSION = '1.2.0'
ROOT = Path(__file__).resolve().parent
RUNTIME = Path(os.environ.get('PROVA_FONETICA_RUNTIME', ROOT / 'work' / 'prova-fonetica'))
APP_MODE = os.environ.get('PROVA_FONETICA_MODE', 'local')
if APP_MODE not in ['local', 'ephemeral', 'persistent']:
    raise ValueError('PROVA_FONETICA_MODE ha de ser local, ephemeral o persistent.')
MODELS = Path(os.environ.get('PROVA_FONETICA_MODELS', RUNTIME / 'models'))
DATA = Path(os.environ.get('PROVA_FONETICA_DATA', RUNTIME / 'sessions'))
RESULTS = ROOT / 'resultats' if APP_MODE == 'local' else DATA / 'resultats'
XEUS_REPO = 'changelinglab/PhoneticXeus'
XEUS_REVISION = 'ed64f14aeb0e903a80a825cf67a079aa8f93d3ac'
ALLO_MODEL = 'uni2005'
WHISPER_MODEL = os.environ.get('WHISPER_MODEL', 'small').strip()
if WHISPER_MODEL not in {
    'tiny',
    'tiny.en',
    'base',
    'base.en',
    'small',
    'small.en',
    'medium',
    'medium.en',
    'large',
    'large-v1',
    'large-v2',
    'large-v3',
    'large-v3-turbo',
    'turbo',
}:
    raise ValueError('WHISPER_MODEL no és un model de Whisper compatible.')
MAX_AUDIO_SECONDS = 24 * 60 * 60
MAX_UPLOAD_BYTES = 1024 * 1024 * 1024
SOURCES = RUNTIME / 'sources' if APP_MODE == 'local' else DATA / 'sources'


def offline_environment():
    os.environ['HF_HUB_OFFLINE'] = '1'
    os.environ['TRANSFORMERS_OFFLINE'] = '1'
    os.environ['HF_HUB_DISABLE_TELEMETRY'] = '1'
    os.environ['TOKENIZERS_PARALLELISM'] = 'false'
    os.environ['NUMBA_CACHE_DIR'] = str(RUNTIME / 'numba-cache')
    os.environ['HF_HOME'] = str(RUNTIME / 'hf-cache')
