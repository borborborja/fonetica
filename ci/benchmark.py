"""Time the same synthetic CPU workload on a disposable v1.0.1 or later server."""

import argparse
import hashlib
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

from inference_smoke import LocalServer


def samples(folder):
    for lang, speed, name, phrase in (
        (
            'ca',
            '150',
            'catala.wav',
            "Bon dia, com estàs? Avui anirem a la plaça a comprar fruita. M'agraden les pomes i les peres.",
        ),
        (
            'es',
            '158',
            'castella.wav',
            'Buenas tardes. La casa de mi abuela está muy cerca del río. Cada noche miramos las estrellas.',
        ),
    ):
        subprocess.run(['espeak-ng', '-v', lang, '-s', speed, '-w', name, phrase], check=True, cwd=folder)
    subprocess.run(
        ['ffmpeg', '-v', 'error', '-i', 'catala.wav', '-c:a', 'libopus', 'catala.opus'],
        check=True,
        cwd=folder,
    )
    subprocess.run(
        [
            'ffmpeg',
            '-v',
            'error',
            '-stream_loop',
            '5',
            '-i',
            'catala.wav',
            '-t',
            '36',
            '-vn',
            '-ac',
            '1',
            '-ar',
            '16000',
            '-c:a',
            'pcm_s16le',
            'llarg.wav',
        ],
        check=True,
        cwd=folder,
    )


def measure(client, path):
    source = client.request('sources?name=' + path.name, path.read_bytes())
    started = time.monotonic()
    job = client.request(
        'jobs',
        {
            'language': 'es' if path.stem == 'castella' else 'ca',
            'source_id': source['id'],
            'kind': 'synthetic',
            'start': 0,
            'end': source['duration'],
        },
    )
    endpoint = 'jobs/' + job['id']
    while time.monotonic() - started < 900:
        public = client.request(endpoint)
        if public['status'] not in ('running', 'queued'):
            break
        time.sleep(0.15)
    else:
        raise TimeoutError('No terminal status received')
    elapsed = time.monotonic() - started
    if public['status'] != 'completed':
        raise RuntimeError(f'Unexpected result: {public["status"]}')
    export = client.request(endpoint + '/export')
    digest = export['audio']['sha256']
    ipa = export['models']['phoneticxeus']['ipa']
    assert ipa and all(model['input_sha256'] == digest for model in export['models'].values())
    words = len(public.get('reading', {}).get('words', []))
    print(
        f'{path.name} · {source["duration"]:.2f} s of audio · {elapsed:.3f} s · {words} words at completion · '
        f'audio {digest[:16]} · IPA {hashlib.sha256(ipa.encode()).hexdigest()[:16]}',
        flush=True,
    )
    return elapsed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('port', type=int, nargs='?', default=8765)
    client = LocalServer(parser.parse_args().port)
    client.wait_ready()
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        samples(folder)
        times = [
            measure(client, folder / name)
            for name in ('catala.opus', 'castella.wav', 'catala.opus', 'catala.opus')
        ]
        print(f'Median of four short clips: {statistics.median(times):.3f} s', flush=True)
        measure(client, folder / 'llarg.wav')
        client.request('session/end', {})


if __name__ == '__main__':
    main()
