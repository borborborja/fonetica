"""Real client and server smoke test for the optional bridge, using only synthetic audio."""

import asyncio
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import httpx2 as httpx
from mcp.client import Client
from mcp.client.stdio import StdioServerParameters

SCRIPT = Path(__file__).resolve().parents[1] / 'mcp_bridge' / 'fonetica_mcp.py'
TOOLS = {'fonetica_' + name for name in ('list_audio', 'status', 'transcribe', 'result', 'cancel')}


class Bearer(httpx.Auth):
    def __init__(self, token):
        self.token = token

    def auth_flow(self, request):
        request.headers['Authorization'] = 'Bearer ' + self.token
        yield request


async def call(client, name, fails=False, **args):
    response = await client.call_tool('fonetica_' + name, args)
    if fails:
        assert response.is_error, name
        return
    assert not response.is_error, response.content
    result = response.structured_content
    assert isinstance(result, dict)
    assert not {'id', 'metadata', 'source_id', 'source_sha256', 'audio_url', 'review', 'name'} & result.keys()
    return result


async def complete(client, job, expected='completed'):
    deadline = asyncio.get_running_loop().time() + 180
    while asyncio.get_running_loop().time() < deadline:
        progress = await call(client, 'status', job=job)
        assert not {'text', 'words', 'ipa', 'preview'} & progress.keys()
        if progress['status'] not in ('running', 'queued'):
            assert progress['status'] == expected, progress
            return
        await asyncio.sleep(progress['retry_after_seconds'])
    raise AssertionError('MCP job timed out')


async def check_stdio(arguments):
    params = StdioServerParameters(command=sys.executable, args=arguments)
    async with Client(params) as client:
        assert {t.name for t in (await client.list_tools()).tools} == TOOLS
        files = await call(client, 'list_audio')
        assert [f['filename'] for f in files['files']] == ['mostra.wav']
        assert files['untrusted_content']
        for filename in [
            '../mostra.wav',
            '/private/mostra.wav',
            'https://example.test/mostra.wav',
            'link.wav',
            'partitura.txt',
        ]:
            await call(client, 'transcribe', fails=True, filename=filename)
        await call(client, 'result', fails=True, job='f' * 32)
        await call(client, 'transcribe', fails=True, filename='mostra.wav', language='fr')
        await call(client, 'transcribe', fails=True, filename='mostra.wav', start_seconds=1, end_seconds=0)
        info = await call(client, 'status')
        assert info['ready'] and info['storage_mode'] == 'ephemeral'
        args = {'filename': 'mostra.wav', 'language': 'ca', 'start_seconds': 0.1}
        first, second = await asyncio.gather(
            call(client, 'transcribe', **args), call(client, 'transcribe', **args)
        )
        job = first['job']
        assert job == second['job']
        await complete(client, job)
        assert (await call(client, 'transcribe', **args))['job'] == job
        await call(client, 'result', fails=True, job=job, limit=101)
        page = await call(client, 'result', job=job, limit=1, detail='words')
        assert page['untrusted_content'] and page['words'][0]['start_seconds'] >= 0.1
        assert page['text'] and page['alignment_available']
        # A word inserted by Whisper may have no aligned phones of its own.
        phones = page['ipa']
        if page['next_offset'] is not None:
            tail = await call(client, 'result', job=job, offset=page['next_offset'])
            assert tail['text'] and tail['next_offset'] is None
            phones += tail['ipa']
        whole = await call(client, 'result', job=job, detail='words')
        assert phones and phones == whole['ipa']
        assert all(
            whole['start_seconds'] <= word['start_seconds'] <= word['end_seconds'] <= whole['end_seconds']
            for word in whole['words']
        )
        print('MCP stdio OK · discovery, consent boundary, CPU transcription, deduplication and timing')
        return job


async def check_http(arguments, previous):
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    url = f'http://127.0.0.1:{port}/mcp'
    token = secrets.token_hex(32)
    process = subprocess.Popen(
        [sys.executable, *arguments, '--transport', 'http', '--port', str(port)],
        env={**os.environ, 'FONETICA_MCP_TOKEN': token},
    )
    try:
        async with httpx.AsyncClient(trust_env=False) as http:
            for _ in range(120):
                assert process.poll() is None
                try:
                    response = await http.get(url)
                    assert response.status_code == 401
                    break
                except httpx.ConnectError:
                    await asyncio.sleep(0.1)
            else:
                raise RuntimeError('MCP server did not start')
            assert (await http.get(url, headers={'Authorization': 'Bearer wrong'})).status_code == 401
            headers = {'Authorization': 'Bearer ' + token}
            assert (
                await http.post(url, json={}, headers={**headers, 'Origin': 'https://example.test'})
            ).status_code == 403
            assert (
                await http.post(url, json={}, headers={**headers, 'Host': 'example.test'})
            ).status_code == 421
        async with Client(url, auth=Bearer(token)) as client:
            assert {t.name for t in (await client.list_tools()).tools} == TOOLS
            await call(client, 'result', fails=True, job=previous)
            submitted = await call(client, 'transcribe', filename='mostra.wav', language='es')
            await call(client, 'cancel', job=submitted['job'])
            await complete(client, submitted['job'], 'cancelled')
            print('MCP Streamable HTTP OK · authorization, session isolation and cancellation')
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


async def run(url, sample):
    assert urlsplit(url).hostname in ('localhost', '127.0.0.1')
    async with httpx.AsyncClient(trust_env=False) as client:
        status = (await client.get(url + '/api/status')).json()
        assert status['storage_mode'] == 'ephemeral' and status['whisper_provider'] == 'local'
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        shutil.copyfile(sample, folder / 'mostra.wav')
        (folder / 'link.wav').symlink_to('mostra.wav')
        (folder / 'partitura.txt').write_text('not audio')
        args = [str(SCRIPT), '--audio-dir', tmp, '--url', url]
        previous = await check_stdio(args)
        await check_http(args, previous)


if __name__ == '__main__':
    asyncio.run(run(sys.argv[1].rstrip('/'), sys.argv[2]))
