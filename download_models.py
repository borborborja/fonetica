"""Download only the official inference files, never the duplicate .pt checkpoint."""
import concurrent.futures
import hashlib
import json
import os
import shutil
import tarfile
import urllib.request
from pathlib import Path

from settings import MODELS, RUNTIME, XEUS_REPO, XEUS_REVISION, ALLO_MODEL, WHISPER_MODEL
from online_whisper import whisper_provider, transcription_model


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
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and (size is None or target.stat().st_size == size):
        if not digest or sha256(target) == digest:
            return
    partial = target.with_suffix(target.suffix + '.partial')
    if size and shutil.disk_usage(target.parent).free < size + 450_000_000:
        raise RuntimeError(f'Falta espai per descarregar {target.name}; calen uns {size / 1e9 + .45:.1f} GB lliures.')
    print(f'Descarregant {target.name}', flush=True)
    try:
        with urllib.request.urlopen(url, timeout=180) as response, partial.open('wb') as output:
            shutil.copyfileobj(response, output, length=4 * 1024 * 1024)
        if size is not None and partial.stat().st_size != size:
            raise RuntimeError(f'Descàrrega incompleta: {target.name}')
        if digest and sha256(partial) != digest:
            raise RuntimeError(f'La verificació del fitxer ha fallat: {target.name}')
        partial.replace(target)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise


def main():
    provider = whisper_provider()
    if provider == 'openai':
        transcription_model()
    MODELS.mkdir(parents=True, exist_ok=True)
    meta = fetch_json(f'https://huggingface.co/api/models/{XEUS_REPO}/revision/{XEUS_REVISION}?blobs=true')
    root = MODELS / 'phoneticxeus'
    files = [f for f in meta['siblings'] if f['rfilename'] != '.gitattributes' and not f['rfilename'].endswith('.pt')]
    weights = next(f for f in files if f['rfilename'] == 'model.safetensors')
    small = [f for f in files if f is not weights]

    def get(f):
        name = f['rfilename']
        digest = f.get('lfs', {}).get('sha256')
        download(f'https://huggingface.co/{XEUS_REPO}/resolve/{XEUS_REVISION}/{name}', root / name, f.get('size'), digest)

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(get, small))
    get(weights)
    (root / 'REVISION').write_text(XEUS_REVISION + '\n')

    manifest = {
        'phoneticxeus': {'repo': XEUS_REPO, 'revision': XEUS_REVISION, 'sha256': sha256(root / 'model.safetensors'), 'license': 'CC-BY-NC-SA-4.0'},
    }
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
        (allo_root / 'download.json').write_text(json.dumps({'url': asset['browser_download_url'], 'sha256': archive_hash, 'asset_id': asset['id']}, indent=2))
        archive.unlink()
    if include_allosaurus:
        manifest['allosaurus'] = {'package': '1.0.2', 'model': ALLO_MODEL, 'weights_sha256': sha256(allo_root / ALLO_MODEL / 'model.pt')}
    if provider == 'local':
        import whisper
        stt_url = whisper._MODELS[WHISPER_MODEL]
        stt_sha = stt_url.split('/')[-2]
        stt_target = MODELS / 'whisper' / (WHISPER_MODEL + '.pt')
        download(stt_url, stt_target, digest=stt_sha)
        manifest['whisper'] = {'provider': 'local', 'package': '20250625', 'model': WHISPER_MODEL, 'url': stt_url, 'weights_sha256': stt_sha}
    else:
        manifest['whisper'] = {'provider': 'openai', 'model': transcription_model(), 'word_timestamps': True}
    (MODELS / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    print('Models descarregats i verificats. ' + ('El STT està configurat en línia; PhoneticXeus es manté local.' if provider == 'openai' else 'La transcripció es farà sense connexió.'), flush=True)


if __name__ == '__main__':
    main()
