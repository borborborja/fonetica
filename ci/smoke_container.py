"""Exercise Waitress over real HTTP with synthetic data and no inference/API use."""
import contextlib
import io
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

import requests

ROOT = Path('/app') if Path('/app/server.py').exists() else Path(__file__).resolve().parents[1]
BASE = 'http://127.0.0.1:18765'
HEADERS = {'X-Prova-Local': '1', 'Origin': BASE}
JOB = '20261120-000000-abcdef'


def environment(root, mode):
    return dict(os.environ, PROVA_FONETICA_MODE=mode, PROVA_FONETICA_DATA=str(root / 'data'),
                PROVA_FONETICA_RUNTIME=str(root / 'runtime'), PROVA_FONETICA_MODELS=str(root / 'models'),
                PUBLIC_URL=BASE, WHISPER_PROVIDER='local', APP_USERNAME='', APP_PASSWORD='', APP_SECRET_KEY='',
                DOWNLOAD_MODELS='0', PATH=str(Path(sys.executable).parent) + os.pathsep + os.environ.get('PATH', ''))


@contextlib.contextmanager
def running(env):
    process = subprocess.Popen([sys.executable, str(ROOT / 'server.py'), '--host', '127.0.0.1', '--port', '18765'], cwd=ROOT, env=env,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError('Server exited before becoming healthy:\n' + process.stdout.read())
            try:
                if requests.get(BASE + '/healthz', timeout=1).status_code == 200:
                    break
            except requests.RequestException:
                pass
            time.sleep(.2)
        else:
            raise RuntimeError('Server did not become healthy.')
        yield
    finally:
        process.terminate()
        try:
            process.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()


def synthetic_wav():
    output = io.BytesIO()
    with wave.open(output, 'wb') as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16000)
        audio.writeframes(b'\0\0' * 16000)
    return output.getvalue()


def ephemeral(root):
    env = environment(root, 'ephemeral')
    with running(env):
        a, b = requests.Session(), requests.Session()
        status = a.get(BASE + '/api/status', timeout=10)
        assert status.status_code == 200 and status.json()['storage_mode'] == 'ephemeral'
        assert status.json()['mcp_enabled'] and status.json()['assistant_protocol'] == 1
        assert 'registerTool' in a.get(BASE + '/webmcp.js', timeout=10).text
        assert status.json()['ready'] is False  # No full weights in release CI.
        assert 'HttpOnly' in status.headers['Set-Cookie'] and 'SameSite=Strict' in status.headers['Set-Cookie']
        uploaded = a.post(BASE + '/api/sources?name=synthetic.wav', headers=dict(HEADERS, **{'Content-Type': 'application/octet-stream'}), data=synthetic_wav(), timeout=30)
        assert uploaded.status_code == 201, uploaded.text
        source = uploaded.json()['id']
        assert a.get(BASE + '/api/sources/' + source + '/audio', headers={'Range': 'bytes=0-43'}, timeout=10).status_code == 206
        assert b.get(BASE + '/api/sources/' + source, timeout=10).status_code == 404
        assert b.get(BASE + '/api/sources/' + source + '/audio', timeout=10).status_code == 404
        assert b.get(BASE + '/api/sources/' + source + '/waveform', timeout=10).status_code == 404
        # A minimal synthetic completed record checks ownership through actual
        # HTTP routes without scheduling either speech model.
        folder = root / 'data' / 'resultats' / JOB
        folder.mkdir()
        (folder / '.owner').write_bytes((root / 'data' / 'sources' / source / '.owner').read_bytes())
        (folder / 'resultat.json').write_text(json.dumps({'id': JOB, 'name': 'synthetic.wav', 'status': 'completed', 'models': {}, 'metadata': {}, 'review': {}}))
        assert len(a.get(BASE + '/api/jobs', timeout=10).json()) == 1
        assert b.get(BASE + '/api/jobs', timeout=10).json() == []
        assert b.get(BASE + '/api/jobs/' + JOB + '/export', timeout=10).status_code == 404
        assert b.get(BASE + '/api/jobs/' + JOB + '/transcript', timeout=10).status_code == 404
        assert a.get(BASE + '/api/jobs/' + JOB + '/transcript', timeout=10).status_code == 200
        assert a.post(BASE + '/api/session/end', headers=HEADERS, json={}, timeout=10).status_code == 200
        assert not folder.exists()
        assert not (root / 'data' / 'sources' / source).exists()
    print('PASS: temporary HTTP sessions, cookie flags, range requests, isolation and deletion', flush=True)


def persistent(root):
    env = environment(root, 'persistent')
    denied = subprocess.run([sys.executable, str(ROOT / 'server.py'), '--port', '18765'], cwd=ROOT, env=env, capture_output=True, text=True, timeout=30)
    assert denied.returncode != 0 and 'APP_SECRET_KEY' in denied.stderr
    env.update(APP_USERNAME='ci-professional', APP_PASSWORD=secrets.token_urlsafe(24), APP_SECRET_KEY=secrets.token_hex(32))
    client = requests.Session()
    with running(env):
        assert client.get(BASE + '/api/jobs', timeout=10).status_code == 401
        page = client.get(BASE + '/', timeout=10)
        assert page.url.endswith('/login')
        assert page.headers['Referrer-Policy'] == 'same-origin'
        csrf = re.search(r'name="csrf" value="([a-f0-9]+)"', page.text).group(1)
        login = client.post(BASE + '/login', headers={'Origin': BASE}, data={'csrf': csrf, 'username': env['APP_USERNAME'], 'password': env['APP_PASSWORD']}, timeout=10)
        assert login.status_code == 200 and not login.url.endswith('/login')
        assert client.get(BASE + '/api/jobs', timeout=10).status_code == 200
        assert client.post(BASE + '/api/session/end', headers=dict(HEADERS, Origin='https://hostile.invalid'), json={}, timeout=10).status_code == 403
        folder = root / 'data' / 'resultats' / JOB
        folder.mkdir()
        (folder / 'resultat.json').write_text(json.dumps({'id': JOB, 'name': 'synthetic.wav', 'status': 'completed', 'models': {}, 'metadata': {}, 'review': {'conclusion': 'synthetic retained correction'}}))
    with running(dict(env, MCP_ENABLED='0')):
        assert len(client.get(BASE + '/api/jobs', timeout=10).json()) == 1
        assert not client.get(BASE + '/api/status', timeout=10).json()['mcp_enabled']
        assert client.get(BASE + '/webmcp.js', timeout=10).status_code == 204
        assert client.get(BASE + '/api/jobs/' + JOB + '/transcript', timeout=10).status_code == 403
        assert client.get(BASE + '/api/jobs', headers={'X-Fonetica-MCP': '1'}, timeout=10).status_code == 403
        assert client.get(BASE + '/api/jobs/' + JOB + '/export', timeout=10).json()['review']['conclusion'] == 'synthetic retained correction'
        assert client.post(BASE + '/api/session/end', headers=HEADERS, json={}, timeout=10).status_code == 200
        assert client.get(BASE + '/api/jobs', timeout=10).status_code == 401
        assert folder.exists()
    print('PASS: required persistent credentials, login/logout, origin validation and retained data', flush=True)


def entrypoint(root):
    path = ROOT / 'container-entrypoint.sh'
    env = environment(root, 'ephemeral')
    result = subprocess.run(['/bin/sh', str(path), 'true'], cwd=ROOT, env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode != 0 and 'Falten models' in result.stderr
    print('PASS: default entrypoint refuses missing models with downloads disabled', flush=True)


def main():
    with tempfile.TemporaryDirectory(prefix='fonetica-release-ci-') as temporary:
        root = Path(temporary)
        ephemeral(root / 'temporary')
        persistent(root / 'persistent')
        entrypoint(root / 'entrypoint')


if __name__ == '__main__':
    main()
