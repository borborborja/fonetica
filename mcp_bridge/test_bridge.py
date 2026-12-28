"""Contract tests for the optional connector. No real service, models or credentials."""

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path

import httpx2 as httpx
from bridge import Bridge, list_audio, open_audio, server_url
from fonetica_mcp import create_server, local_http
from mcp.server.mcpserver.exceptions import ToolError

JOB = '20261228-032009-312aac'
SOURCE = 'ef' * 16


class ConnectorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'autoritzats'
        self.root.mkdir()
        self.directory = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, self.directory)
        self.name = 'Mostra número u.wav'
        self.content = b'x' * (1024**2 + 5)
        (self.root / self.name).write_bytes(self.content)
        self.client = httpx.AsyncClient(
            base_url='http://127.0.0.1:8765', transport=httpx.MockTransport(self.respond)
        )
        self.addAsyncCleanup(self.client.aclose)
        self.bridge = Bridge(self.client, self.directory)
        self.server = create_server(self.bridge)
        self.service = {
            'service': 'prova-fonetica',
            'mcp_enabled': True,
            'assistant_protocol': 1,
            'app_version': '1.2.0',
            'ready': True,
            'whisper_provider': 'local',
            'storage_mode': 'ephemeral',
            'max_upload_bytes': 1024**3,
            'expires_after_seconds': 3600,
            'private_key': 'never expose this',
        }
        self.received = []
        self.failure = None
        self.last = None
        self.cancelled = False

    async def respond(self, request):
        path = request.url.path
        self.received.append((request.method, path))
        self.assertEqual(request.headers.get('X-Fonetica-MCP'), '1')
        if self.failure:
            return httpx.Response(self.failure, json={'error': 'private details'})
        if path == '/api/status':
            return httpx.Response(200, json=self.service)
        if path == '/api/sources':
            self.assertEqual(request.url.params['name'], 'audio.wav')
            self.assertEqual(int(request.headers['content-length']), len(self.content))
            self.assertEqual(request.content, self.content)
            return httpx.Response(201, json={'id': SOURCE, 'duration': 6.1})
        if path == '/api/sources/' + SOURCE:
            return httpx.Response(200, json={'id': SOURCE, 'duration': 6.1})
        if path == '/api/jobs' and request.method == 'POST':
            self.last = json.loads(request.content)
            self.assertEqual(self.last['source_id'], SOURCE)
            self.cancelled = False
            if self.last['language'] == 'es':
                raise httpx.ReadTimeout('private details')
            return httpx.Response(202, json={'id': JOB, 'review': 'private details'})
        if path == '/api/jobs':
            self.assertEqual(request.url.params['submission_id'], self.last['submission_id'])
            return httpx.Response(200, json=[{'id': JOB, 'metadata': self.last}])
        if path == f'/api/jobs/{JOB}/cancel':
            self.cancelled = True
            return httpx.Response(200, json={'status': 'cancelled'})
        if path == f'/api/jobs/{JOB}/transcript':
            self.assertIn(request.url.params['detail'], ('status', 'text', 'words'))
            return httpx.Response(200, json={'status': 'cancelled' if self.cancelled else 'completed'})
        self.fail(f'Unexpected path {path}')

    async def test_only_plain_audio_files_from_pinned_directory(self):
        outside = self.root.parent / 'privat.wav'
        outside.write_bytes(b'private')
        (self.root / 'link.wav').symlink_to(outside)
        os.link(outside, self.root / 'hard.wav')
        os.mkfifo(self.root / 'pipe.wav')
        (self.root / 'sub.wav').mkdir()
        for other in ('.secret.wav', 'buida.wav', 'test.txt', 'line\nbreak.wav'):
            (self.root / other).write_bytes(b'' if other == 'buida.wav' else b'none')
        self.assertEqual([x['filename'] for x in list_audio(self.directory, 0, 100)['files']], [self.name])
        for name in (
            '/foo.wav',
            '../privat.wav',
            r'..\privat.wav',
            'https://example.test/a.wav',
            'no-such.wav',
            *(item.name for item in self.root.iterdir() if item.name != self.name),
        ):
            with self.subTest(name=name), self.assertRaises(ToolError):
                with open_audio(self.directory, name):
                    self.fail('Opened an unauthorized file')
        self.root.rename(self.root.with_name('mogut'))
        self.root.mkdir()
        (self.root / self.name).write_bytes(b'other')
        with open_audio(self.directory, self.name) as (audio, _):
            self.assertEqual(audio.read(), self.content)
        self.assertEqual(self.received, [])

    def test_operator_configuration_requires_a_fixed_origin_and_a_secret_for_http(self):
        for bad in (
            'http://example.test',
            'file:///a',
            'https://u:p@example.test',
            'https://host/path',
            'https://host?bad',
            'https://host#suffix',
            'http://127.0.0.1:0',
            'https://bad name',
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                server_url(bad)
        self.assertEqual(server_url('https://fonetica.example.test/'), 'https://fonetica.example.test')
        self.assertEqual(server_url('http://localhost:8765'), 'http://localhost:8765')
        for bad in ('', 'short', ' ' * 48):
            with self.assertRaises(ValueError):
                local_http(self.server, 8766, bad)

    async def test_policy_blocks_listing_and_uploads_even_in_an_existing_connection(self):
        self.assertNotIn('private_key', await self.bridge.service())
        for change in ({'mcp_enabled': False}, {'assistant_protocol': None}, {'whisper_provider': 'openai'}):
            with self.subTest(change=change):
                original = self.service.copy()
                self.service.update(change)
                with self.assertRaises(ToolError):
                    await self.server.call_tool('fonetica_list_audio', {})
                with self.assertRaises(ToolError):
                    await self.bridge.transcribe(self.name, 'ca', 0, None)
                self.service = original
        self.assertEqual(set(self.received), {('GET', '/api/status')})

    async def test_retry_after_lost_confirmation_recovers_without_resubmitting(self):
        first = await self.bridge.transcribe(self.name, 'es', 1, 4)
        self.assertEqual(first['status'], 'unconfirmed')
        result = await self.bridge.transcribe(self.name, 'es', 1, 4)
        self.assertEqual(result['job'], first['job'])
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(self.received.count(('POST', '/api/jobs')), 1)
        self.assertNotIn(JOB, str(result))

    async def test_deduplicates_concurrent_submissions_and_reuses_uploaded_source(self):
        async def submit():
            return await self.bridge.transcribe(self.name, 'ca', 0.1, 2)

        a, b = await asyncio.gather(submit(), submit())
        self.assertEqual(a['job'], b['job'])
        other = await self.bridge.transcribe(self.name, 'ca', 2, 4)
        self.assertNotEqual(a['job'], other['job'])
        self.assertEqual(self.received.count(('POST', '/api/sources')), 1)
        self.assertEqual(self.received.count(('POST', '/api/jobs')), 2)
        self.assertNotIn('private', str(a))
        self.assertNotIn(SOURCE, str(a))
        self.assertEqual((await self.bridge.cancel(a['job']))['status'], 'cancelled')
        self.assertNotEqual((await submit())['job'], a['job'])

    async def test_rejects_foreign_jobs_invalid_arguments_and_private_errors(self):
        for action in (self.bridge.read, self.bridge.cancel):
            for identifier in ('a' * 32, JOB):
                with self.assertRaises(ToolError):
                    await action(identifier)
        for args in (
            {'job': 'a' * 32, 'limit': 101},
            {'job': 'b' * 32, 'offset': -1},
            {'job': 'a' * 32, 'detail': 'raw'},
        ):
            with self.assertRaises(ToolError):
                await self.server.call_tool('fonetica_result', args)
        self.assertEqual(self.received, [])
        for code in (302, 401, 403, 404, 413, 429, 500, 503):
            self.failure = code
            with self.assertRaises(ToolError) as error:
                await self.bridge.service()
            self.assertNotIn('private', str(error.exception))


if __name__ == '__main__':
    unittest.main()
