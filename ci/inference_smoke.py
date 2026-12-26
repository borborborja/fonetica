"""Run real recognition on a disposable, loopback-only CPU deployment.

Only uses the app's two synthetic examples. Refuses persistent or online STT
deployments, never retries a POST, and does not print recordings/transcriptions.
"""

import argparse
import hashlib
import http.cookiejar
import json
import time
import urllib.error
import urllib.request


class LocalServer:
    def __init__(self, port):
        self.base = f'http://127.0.0.1:{port}'
        self.client = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
        )

    def request(self, path, data=None, *, binary=False):
        headers = {'Origin': self.base, 'X-Prova-Local': '1', 'Content-Type': 'application/json'}
        if isinstance(data, bytes):
            payload = data
            headers['Content-Type'] = 'application/octet-stream'
        else:
            payload = json.dumps(data).encode() if data is not None else None
        req = urllib.request.Request(self.base + '/api/' + path, data=payload, headers=headers)
        with self.client.open(req, timeout=60) as response:
            result = response.read()
        return result if binary else json.loads(result)

    def wait_ready(self):
        started = time.monotonic()
        last = None
        while time.monotonic() - started < 1200:
            try:
                status = self.request('status')
            except (urllib.error.URLError, ConnectionError, TimeoutError):
                if last is not None or time.monotonic() - started > 60:
                    raise
                time.sleep(1)
                continue
            if status['storage_mode'] != 'ephemeral' or status['whisper_provider'] != 'local':
                raise RuntimeError('Expected a disposable local-only server.')
            if status['ready']:
                print(
                    'Ready',
                    status['app_version'],
                    status.get('whisper_engine', 'original'),
                    status.get('whisper_model', ''),
                    flush=True,
                )
                return
            phase = status.get('setup', {}).get('name', 'Starting')
            if phase != last:
                print(phase, flush=True)
                last = phase
            time.sleep(2)
        raise TimeoutError('Model installation did not finish in time.')

    def transcribe(self, language):
        source = self.request('sources/sample', {'language': language})
        assert source['kind'] == 'synthetic'
        assert source['duration'] > 1 and any(source['waveform']['peaks'])
        started = time.monotonic()
        job = self.request('jobs', {'language': language, 'source_id': source['id']})
        path = 'jobs/' + job['id']
        while time.monotonic() - started < 300:
            progress = self.request(path + '/progress')
            if progress['status'] not in ('running', 'queued'):
                break
            time.sleep(0.25)
        else:
            raise TimeoutError('Inference did not finish in time.')
        # Read exactly once at the first terminal state. An early "completed"
        # before alignment/serialization used to show a blank workspace.
        result = self.request(path)
        assert progress['status'] == result['status'] == 'completed', result['status']
        assert result['reading']['language'] == language
        assert result['reading']['words'] and result['models']['whisper']['text']
        assert result['metadata']['kind'] == 'synthetic'
        elapsed = time.monotonic() - started
        export = self.request(path + '/export')
        digest = hashlib.sha256(self.request(path + '/audio', binary=True)).hexdigest()
        assert digest == export['audio']['sha256']
        assert {model['input_sha256'] for model in export['models'].values()} == {digest}
        assert export['models']['whisper']['provider'] == 'local'
        ipa = export['models']['phoneticxeus']['ipa']
        assert ipa and ipa == export['sensitivity_data']['profiles']['standard']['ipa']
        print(
            f'PASS {language} · {source["duration"]:.2f} s of audio in {elapsed:.2f} s · '
            f'{len(result["reading"]["words"])} words · identical model inputs and original IPA',
            flush=True,
        )
        return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('port', type=int, nargs='?', default=18765)
    args = parser.parse_args()
    client = LocalServer(args.port)
    client.wait_ready()
    for lang in ('ca', 'es'):
        path = client.transcribe(lang)
    client.request('session/end', {})
    assert client.request('jobs') == []
    try:
        client.request(path + '/export')
    except urllib.error.HTTPError as error:
        if error.code != 404:
            raise
        error.close()
    else:
        raise AssertionError('The ended session was still accessible.')
    print('PASS temporary session cleanup')


if __name__ == '__main__':
    main()
