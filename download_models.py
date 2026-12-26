"""Download only the official inference files, never the duplicate .pt checkpoint."""

import concurrent.futures
import hashlib
import http.client
import json
import os
import shutil
import tarfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from model_catalog import (
    SNAPSHOTS,
    XEUS_FILES,
    XEUS_SHA256,
    fast_path,
    local_whisper_ready,
    whisper_engine,
)
from online_whisper import transcription_model, whisper_provider
from settings import (
    ALLO_MODEL,
    MODELS,
    RUNTIME,
    WHISPER_MODEL,
    XEUS_REPO,
    XEUS_REVISION,
)

# A refused/expired download must never leave the service claiming to be ready.
XEUS_BYTES = 2300089432


def xeus_installed(models=None, *, verify_code=False):
    root = (models or MODELS) / 'phoneticxeus'
    try:
        return (
            (root / 'REVISION').read_text().strip() == XEUS_REVISION
            and (root / 'model.safetensors').stat().st_size == XEUS_BYTES
            and all((root / name).is_file() for name in XEUS_FILES)
            and (
                not verify_code
                or all(sha256(root / name) == expected for name, expected in XEUS_FILES.items())
            )
        )
    except OSError:
        return False


def installed():
    try:
        manifest = json.loads((MODELS / 'manifest.json').read_text())
        stt = manifest['whisper']
        if not xeus_installed(verify_code=True) or stt.get('provider', 'local') != whisper_provider():
            return False
        if whisper_provider() == 'openai':
            return stt['model'] == transcription_model()
        engine = whisper_engine()
        if stt.get('engine', 'original') != engine or stt['model'] != WHISPER_MODEL:
            return False
        if engine == 'faster-whisper' and stt.get('revision') != SNAPSHOTS[WHISPER_MODEL]['revision']:
            return False
        return local_whisper_ready(MODELS)
    except (OSError, KeyError, TypeError, ValueError, AttributeError):
        return False


def progress(name, size, received):
    # Only public file names and byte counts appear in the web progress message.
    if not os.environ.get('FONETICA_SETUP_PROGRESS'):
        return
    path = Path(os.environ['FONETICA_SETUP_PROGRESS'])
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps({'file': name, 'size': size, 'received': received}))
    temp.replace(path)


def fetch_json(url):
    with urllib.request.urlopen(url, timeout=60) as response:
        return json.load(response)


def sha256(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def download(url, target, size=None, digest=None):
    """Resume verified weights when the upstream supports HTTP Range."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and (size is None or target.stat().st_size == size):
        if not digest or sha256(target) == digest:
            return
    partial = target.with_suffix(target.suffix + '.partial')
    print(f'Descarregant {target.name}', flush=True)
    for attempt in range(3):
        position = partial.stat().st_size if digest and partial.is_file() else 0
        if size and position >= size:
            position = 0
        if size and shutil.disk_usage(target.parent).free < size - position + 100_000_000:
            raise RuntimeError(f'Falta espai per descarregar {target.name}.')
        request = urllib.request.Request(url)
        if position:
            request.add_header('Range', f'bytes={position}-')
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                if position and response.status == 206:
                    if not response.headers.get('Content-Range', '').startswith(f'bytes {position}-'):
                        partial.unlink(missing_ok=True)
                        raise ValueError('Interval de descàrrega inesperat.')
                else:
                    position = 0
                expected = size or int(response.headers.get('Content-Length', 0)) + position
                with partial.open('ab' if position else 'wb') as output:
                    last = 0
                    for block in iter(lambda: response.read(2 * 1024 * 1024), b''):
                        output.write(block)
                        position += len(block)
                        if digest and expected > 1_000_000 and time.monotonic() - last >= 0.5:
                            progress(target.name, expected, position)
                            last = time.monotonic()
            if size is not None and partial.stat().st_size != size:
                raise ValueError('La descàrrega ha quedat incompleta.')
            if digest and sha256(partial) != digest:
                partial.unlink(missing_ok=True)
                raise ValueError('La verificació del fitxer ha fallat.')
            partial.replace(target)
            return
        except (OSError, http.client.HTTPException, ValueError) as error:
            if isinstance(error, urllib.error.HTTPError):
                error.close()
                if error.code == 416:
                    partial.unlink(missing_ok=True)
            if attempt == 2:
                raise RuntimeError(f'No s’ha pogut descarregar i verificar {target.name}.') from None
            time.sleep(2**attempt)


def prepare_xeus():
    root = MODELS / 'phoneticxeus'
    if not xeus_installed(verify_code=True):
        base_url = f'https://huggingface.co/{XEUS_REPO}/resolve/{XEUS_REVISION}/'

        def get(name):
            download(base_url + name, root / name, digest=XEUS_FILES[name])

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(get, XEUS_FILES))
        download(base_url + 'model.safetensors', root / 'model.safetensors', XEUS_BYTES, XEUS_SHA256)
        (root / 'REVISION').write_text(XEUS_REVISION + '\n')
    return {'repo': XEUS_REPO, 'revision': XEUS_REVISION, 'sha256': XEUS_SHA256, 'license': 'CC-BY-NC-SA-4.0'}


def prepare_fast_whisper():
    repo = 'Systran/faster-whisper-' + WHISPER_MODEL
    spec = SNAPSHOTS[WHISPER_MODEL]
    for name, (size, digest) in spec['files'].items():
        url = f'https://huggingface.co/{repo}/resolve/{spec["revision"]}/{name}'
        download(url, fast_path(MODELS) / name, size, digest)
    return {
        'provider': 'local',
        'engine': 'faster-whisper',
        'model': WHISPER_MODEL,
        'repo': repo,
        'revision': spec['revision'],
        'weights_sha256': spec['files']['model.bin'][1],
    }


def main():
    provider = whisper_provider()
    if provider == 'openai':
        transcription_model()
    MODELS.mkdir(parents=True, exist_ok=True)
    manifest = {'phoneticxeus': prepare_xeus()}
    allo_root = MODELS / 'allosaurus'
    include_allosaurus = os.environ.get('DOWNLOAD_ALLOSAURUS', '0').strip().lower() in {'1', 'true', 'yes'}
    if include_allosaurus and not (allo_root / ALLO_MODEL / 'model.pt').exists():
        release = fetch_json('https://api.github.com/repos/xinjli/allosaurus/releases/tags/v1.0')
        asset = next(a for a in release['assets'] if a['name'] == ALLO_MODEL + '.tar.gz')
        archive = RUNTIME / 'downloads' / asset['name']
        download(asset['browser_download_url'], archive, asset['size'])
        archive_hash = sha256(archive)
        allo_root.mkdir(parents=True, exist_ok=True)
        with tarfile.open(archive, 'r:gz') as tar:
            members = tar.getmembers()
            for member in members:
                p = Path(member.name)
                if p.is_absolute() or '..' in p.parts or not (member.isfile() or member.isdir()):
                    raise RuntimeError('Ruta inesperada a l’arxiu del model.')
            tar.extractall(allo_root, members=members)
        (allo_root / 'download.json').write_text(
            json.dumps(
                {'url': asset['browser_download_url'], 'sha256': archive_hash, 'asset_id': asset['id']},
                indent=2,
            )
        )
        archive.unlink()
    if include_allosaurus:
        manifest['allosaurus'] = {
            'package': '1.0.2',
            'model': ALLO_MODEL,
            'weights_sha256': sha256(allo_root / ALLO_MODEL / 'model.pt'),
        }
    if provider == 'local' and whisper_engine() == 'faster-whisper':
        manifest['whisper'] = prepare_fast_whisper()
    elif provider == 'local':
        import whisper

        stt_url = whisper._MODELS[WHISPER_MODEL]
        stt_sha = stt_url.split('/')[-2]
        stt_target = MODELS / 'whisper' / (WHISPER_MODEL + '.pt')
        download(stt_url, stt_target, digest=stt_sha)
        manifest['whisper'] = {
            'provider': 'local',
            'package': '20250625',
            'model': WHISPER_MODEL,
            'url': stt_url,
            'weights_sha256': stt_sha,
        }
    else:
        manifest['whisper'] = {'provider': 'openai', 'model': transcription_model(), 'word_timestamps': True}
    temp = MODELS / 'manifest.tmp'
    temp.write_text(json.dumps(manifest, indent=2) + '\n')
    temp.replace(MODELS / 'manifest.json')
    print(
        'Models descarregats i verificats. '
        + (
            'El STT està configurat en línia; PhoneticXeus es manté local.'
            if provider == 'openai'
            else 'La transcripció es farà sense connexió.'
        ),
        flush=True,
    )


if __name__ == '__main__':
    main()
