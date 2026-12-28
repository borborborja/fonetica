"""Auth, recording ownership and temporary-data lifecycle, without inference."""

import gzip
import hashlib
import os
import tempfile
import threading
import time
import unittest
from concurrent.futures import Future
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np

import compare
import download_models
import server
from deployment import SessionStore, owner_digest
from sensitivity import SCHEMA, _read_data, decode_profiles, load_data
from settings import XEUS_REVISION
from tool_results import _projection


class DeploymentTests(unittest.TestCase):
    origin = 'https://fonetica.example.test'
    username = 'professional'
    password = 'test-password-long-enough'
    app_secret = 'test-session-secret-' + 'a' * 40

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.results, self.sources, self.models = [
            self.root / name for name in ['resultats', 'sources', 'models']
        ]
        for path in [self.results, self.sources, self.models / 'whisper', self.models / 'phoneticxeus']:
            path.mkdir(parents=True)
        (self.models / 'whisper' / 'small.pt').write_bytes(b'test placeholder; never loaded')
        xeus = self.models / 'phoneticxeus'
        (xeus / 'model.safetensors').write_bytes(b'test placeholder; never loaded')
        (xeus / 'REVISION').write_text(XEUS_REVISION)
        for file in download_models.XEUS_FILES:
            (xeus / file).parent.mkdir(exist_ok=True, parents=True)
            (xeus / file).write_text('fixture')

        self.counter = 0
        self.pool = MagicMock()

        def finished_future(*args, **kwargs):
            future = Future()
            future.set_result(None)
            return future

        self.pool.submit.side_effect = finished_future
        changes = [
            patch.dict(
                os.environ,
                {
                    'PUBLIC_URL': self.origin,
                    'WHISPER_PROVIDER': 'local',
                    'MCP_ENABLED': '1',
                    'WHISPER_ENGINE': 'original',
                    'FONETICA_SETUP_MODELS': '0',
                    'APP_USERNAME': self.username,
                    'APP_PASSWORD': self.password,
                    'APP_SECRET_KEY': self.app_secret,
                    'OPENAI_API_KEY': 'test-key-never-expose',
                },
            ),
            patch.object(download_models, 'XEUS_BYTES', len(b'test placeholder; never loaded')),
            patch.object(server, 'RESULTS', self.results),
            patch.object(server, 'SOURCES', self.sources),
            patch.object(server, 'MODELS', self.models),
            patch.object(compare, 'RESULTS', self.results),
            patch.object(server, 'POOL', self.pool),
        ]
        for change in changes:
            change.start()
            self.addCleanup(change.stop)
        _read_data.cache_clear()
        self.addCleanup(_read_data.cache_clear)
        _projection.cache_clear()
        self.addCleanup(_projection.cache_clear)

    def app(self, mode='ephemeral', policy=None):
        policy = policy or SessionStore(mode, self.root / 'data', self.results, self.sources, ttl=60)
        app = server.create_app(
            {'TESTING': True, 'SECRET_KEY': self.app_secret, 'STORAGE_MODE': mode, 'SESSION_STORE': policy}
        )
        return app, policy

    def get(self, client, path, **options):
        return client.get(path, base_url=self.origin, **options)

    def post(self, client, path, data=None, origin=None, assisted=False, **options):
        return client.post(
            path,
            base_url=self.origin,
            json={} if data is None else data,
            headers={
                'X-Prova-Local': '1',
                'Origin': self.origin if origin is None else origin,
                **({'X-Fonetica-MCP': '1'} if assisted else {}),
            },
            **options,
        )

    def owner(self, client):
        self.get(client, '/api/status')
        with client.session_transaction(base_url=self.origin) as session:
            return owner_digest(session['anonymous_id'])

    def login(self, client, password=None):
        page = self.get(client, '/login')
        self.assertEqual(page.status_code, 200)
        with client.session_transaction(base_url=self.origin) as session:
            csrf = session['csrf']
        return client.post(
            '/login',
            base_url=self.origin,
            data={
                'username': self.username,
                'password': self.password if password is None else password,
                'csrf': csrf,
            },
            headers={'Origin': self.origin},
        )

    def fixture(self, policy, owner=None, status='completed'):
        """Small fake files exercise access checks and cleanup, never a model."""
        self.counter += 1
        job = f'20261120-120000-{self.counter:06x}'
        source = f'{self.counter:032x}'
        job_folder, source_folder = self.results / job, self.sources / source
        job_folder.mkdir()
        source_folder.mkdir()
        audio = b'private test samples ' + str(self.counter).encode()
        digest = hashlib.sha256(audio).hexdigest()
        for path in [
            job_folder / 'original.wav',
            job_folder / 'compartit.wav',
            source_folder / 'original.wav',
        ]:
            path.write_bytes(audio)
        record = {
            'id': job,
            'name': f'private-{self.counter}.wav',
            'status': status,
            'stage': 'Preparada',
            'created_at': '2026-11-20T12:00:00+00:00',
            'original_file': 'original.wav',
            'source_sha256': digest,
            'clip': {'start_seconds': 0, 'end_seconds': 1},
            'metadata': {'language': 'ca', 'source_id': source},
            'audio': {'duration_seconds': 1, 'sha256': digest},
            'models': {
                'phoneticxeus': {'status': 'completed', 'ipa': 'pa'},
                'whisper': {'status': 'completed', 'text': 'pa', 'words': []},
            },
            'reading': {
                'language': 'ca',
                'words': [
                    {
                        'id': 'w0',
                        'reference': 'pa',
                        'start': 0,
                        'end': 1,
                        'units': [{'id': 'u0', 'ipa': 'pa', 'text': 'pa', 'loss': 0}],
                    }
                ],
            },
            'review': {},
        }
        compare.save(job_folder / 'resultat.json', record)
        source_record = {
            'id': source,
            'name': record['name'],
            'file': 'original.wav',
            'duration': 1,
            'waveform': {'peaks': [0, 0.1]},
            'bytes': len(audio),
            'audio_url': f'/api/sources/{source}/audio',
        }
        compare.save(source_folder / 'source.json', source_record)
        profiles = decode_profiles(
            np.array([[0.0, 4.0], [4.0, 0.0]], dtype=np.float32), ['<blank>', 'p'], 0, 0.02
        )
        compare.save(
            job_folder / 'sensibilitat.json',
            {
                'schema': SCHEMA,
                'input_sha256': digest,
                'profiles': profiles,
                'baseline_matches_original': True,
                'score_note': 'test scores',
            },
        )
        cache = job_folder / 'sensitivity-cache'
        cache.mkdir()
        (cache / 'chunk-00000.npz').write_bytes(b'private cached scores')
        (job_folder / 'phoneticxeus.log').write_text('private test log')
        if owner is not None:
            policy.claim(job_folder, owner)
            policy.claim(source_folder, owner)
            policy.touch(owner)
        return job, source, record

    def test_anonymous_clients_cannot_read_known_foreign_identifiers(self):
        app, policy = self.app()
        a, b = app.test_client(), app.test_client()
        owner_a, owner_b = self.owner(a), self.owner(b)
        job_a, source_a, _ = self.fixture(policy, owner_a)
        job_b, _, _ = self.fixture(policy, owner_b)
        self.assertNotEqual(owner_a, owner_b)
        self.assertEqual([r['id'] for r in self.get(a, '/api/jobs').json], [job_a])
        self.assertEqual([r['id'] for r in self.get(b, '/api/jobs').json], [job_b])
        get_paths = [
            f'/api/jobs/{job_a}',
            f'/api/jobs/{job_a}/audio',
            f'/api/jobs/{job_a}/export',
            f'/api/jobs/{job_a}/progress',
            f'/api/jobs/{job_a}/transcript',
            f'/api/jobs/{job_a}/transcript?detail=status',
            f'/api/jobs/{job_a}/csv',
            f'/api/jobs/{job_a}/reading-csv',
            f'/api/jobs/{job_a}/sensitivity-csv',
            f'/api/jobs/{job_a}/alternatives?profile=standard&event=c0e0',
            f'/api/sources/{source_a}',
            f'/api/sources/{source_a}/audio',
            f'/api/sources/{source_a}/waveform',
        ]
        with patch.object(server, 'peaks', return_value={'peaks': [0, 0.1]}):
            for path in get_paths:
                with self.subTest(path=path):
                    own, other = self.get(a, path), self.get(b, path)
                    self.assertEqual(own.status_code, 200)
                    self.assertEqual(other.status_code, 404)
                    self.assertNotIn(b'private test samples', other.data)
                    own.close()
        self.pool.submit.assert_not_called()

    def test_foreign_edits_enrich_preparation_and_source_reuse_are_blocked(self):
        app, policy = self.app()
        a, b = app.test_client(), app.test_client()
        owner_a, owner_b = self.owner(a), self.owner(b)
        job, source, _ = self.fixture(policy, owner_a)
        original = (self.results / job / 'resultat.json').read_bytes()
        post_paths = [
            (f'/api/jobs/{job}/cancel', {}),
            (f'/api/jobs/{job}/reading', {'language': 'ca', 'strictness': 60, 'overrides': {'u0': 'pa'}}),
            (f'/api/jobs/{job}/review', {'conclusion': 'foreign change'}),
            (f'/api/jobs/{job}/sensitivity-view', {'profile': 'standard', 'compare_original': True}),
            (f'/api/jobs/{job}/prepare-sensitivity', {}),
            (f'/api/jobs/{job}/enrich', {'language': 'ca'}),
            (f'/api/sources/from-job/{job}', {}),
            ('/api/jobs', {'source_id': source, 'language': 'ca', 'start': 0, 'end': 1}),
        ]
        for path, data in post_paths:
            with self.subTest(path=path):
                self.assertIn(self.post(b, path, data).status_code, [400, 404])
        self.assertEqual((self.results / job / 'resultat.json').read_bytes(), original)
        self.assertEqual(list(policy.folders(owner_b)), [])
        self.pool.submit.assert_not_called()

    def test_own_source_and_enriched_record_keep_ownership(self):
        app, policy = self.app()
        a, b = app.test_client(), app.test_client()
        owner = self.owner(a)
        self.owner(b)
        job, source, _ = self.fixture(policy, owner)
        self.assertEqual(self.post(a, f'/api/sources/from-job/{job}').json['id'], source)
        response = self.post(a, f'/api/jobs/{job}/enrich', {'language': 'ca'})
        self.assertEqual(response.status_code, 202)
        derived = response.json['id']
        self.assertTrue(policy.owns(self.results / derived, owner))
        self.assertEqual(self.get(b, f'/api/jobs/{derived}').status_code, 404)
        self.pool.submit.assert_called_once()

    def test_configured_https_origin_allowed_but_hostile_origin_rejected(self):
        app, policy = self.app()
        client = app.test_client()
        owner = self.owner(client)
        job, _, _ = self.fixture(policy, owner)
        path = f'/api/jobs/{job}/review'
        self.assertEqual(self.post(client, path, {'conclusion': 'own review'}).status_code, 200)
        self.assertEqual(
            self.post(client, path, {'conclusion': 'hostile'}, origin='https://other.example').status_code,
            403,
        )
        self.assertEqual(
            compare.load(self.results / job / 'resultat.json')['review']['conclusion'], 'own review'
        )
        # An HTTPS reverse proxy may connect to the app using internal HTTP.
        proxied = app.test_client().post(
            '/api/session/end',
            base_url='http://internal:8765',
            json={},
            headers={'X-Prova-Local': '1', 'Origin': self.origin},
        )
        self.assertEqual(proxied.status_code, 200)

    def test_anonymous_cookie_secure_http_only_and_status_never_exposes_secrets(self):
        app, _ = self.app()
        client = app.test_client()
        response = self.get(client, '/api/status')
        cookie = response.headers['Set-Cookie']
        self.assertIn('HttpOnly', cookie)
        self.assertIn('Secure', cookie)
        self.assertIn('SameSite=Strict', cookie)
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        self.assertEqual(response.headers['X-Content-Type-Options'], 'nosniff')
        self.assertEqual(response.json['storage_mode'], 'ephemeral')
        self.assertTrue(response.json['ready'])
        self.assertNotIn('owner', response.json)
        for secret in [self.app_secret, self.password, os.environ['OPENAI_API_KEY'], self.owner(client)]:
            self.assertNotIn(secret.encode(), response.data)

    def test_only_bundled_ui_files_can_be_revalidated_and_compressed(self):
        app, policy = self.app()
        client = app.test_client()
        job, _, _ = self.fixture(policy, self.owner(client))
        for path in ('/app.js', '/style.css', '/favicon.svg'):
            plain = self.get(client, path)
            zipped = self.get(client, path, headers={'Accept-Encoding': 'gzip'})
            self.assertEqual(zipped.headers['Content-Encoding'], 'gzip')
            self.assertIn('Accept-Encoding', zipped.headers['Vary'])
            self.assertEqual(gzip.decompress(zipped.data), plain.data)
            self.assertNotEqual(zipped.headers['ETag'], plain.headers['ETag'])
            headers = {'If-None-Match': zipped.headers['ETag'], 'Accept-Encoding': 'gzip'}
            cached = self.get(client, path, headers=headers)
            self.assertEqual(cached.status_code, 304)
            self.assertEqual(cached.data, b'')
            self.assertEqual(cached.headers['Cache-Control'], 'private, no-cache')
            headers['Accept-Encoding'] = 'gzip;q=0'
            self.assertEqual(self.get(client, path, headers=headers).status_code, 200)
        for path in ('/', '/api/jobs', f'/api/jobs/{job}/export', f'/api/jobs/{job}/audio'):
            with self.get(client, path) as response:
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers['Cache-Control'], 'no-store')
                self.assertNotIn('ETag', response.headers)

    def test_zoom_requests_leave_capacity_for_progress_and_release_their_slot(self):
        app, policy = self.app()
        client = app.test_client()
        job, source, _ = self.fixture(policy, self.owner(client))
        url = f'/api/sources/{source}/waveform'
        with patch.object(server, 'PREVIEWS', threading.BoundedSemaphore(1)):
            with server.PREVIEWS:
                self.assertEqual(self.get(client, url).status_code, 429)
                self.assertEqual(self.get(client, f'/api/jobs/{job}/progress').status_code, 200)
            with patch.object(server, 'peaks', side_effect=ValueError('bad data')):
                self.assertEqual(self.get(client, url).status_code, 404)
            with patch.object(server, 'peaks', return_value={'peaks': [0.5]}):
                self.assertEqual(self.get(client, url).json['peaks'], [0.5])

    def test_persistent_auth_required_for_api_audio_exports_and_application(self):
        app, policy = self.app('persistent')
        job, source, _ = self.fixture(policy)
        client = app.test_client()
        self.assertEqual(self.get(client, '/').status_code, 302)
        self.assertEqual(self.get(client, '/healthz').status_code, 200)
        for path in [
            '/app.js',
            '/api/status',
            '/api/jobs',
            f'/api/jobs/{job}',
            f'/api/jobs/{job}/audio',
            f'/api/jobs/{job}/transcript',
            f'/api/jobs/{job}/export',
            f'/api/jobs/{job}/alternatives?profile=standard&event=c0e0',
            f'/api/sources/{source}',
            f'/api/sources/{source}/audio',
        ]:
            with self.subTest(path=path):
                self.assertEqual(self.get(client, path).status_code, 401)
        self.assertEqual(self.post(client, '/api/jobs', {'source_id': source}).status_code, 401)
        self.assertEqual(self.login(client).status_code, 302)
        for path in [
            '/api/status',
            f'/api/jobs/{job}/audio',
            f'/api/jobs/{job}/export',
            f'/api/sources/{source}/audio',
        ]:
            with self.subTest(authenticated=path):
                response = self.get(client, path)
                self.assertEqual(response.status_code, 200)
                response.close()
        self.assertEqual(self.post(client, '/api/session/end').status_code, 200)
        self.assertEqual(self.get(client, f'/api/jobs/{job}/audio').status_code, 401)
        self.assertTrue((self.results / job).exists())
        self.assertTrue((self.sources / source).exists())

    def test_login_checks_csrf_and_password_and_has_secure_cookie(self):
        app, _ = self.app('persistent')
        client = app.test_client()
        page = self.get(client, '/login')
        self.assertIn('Secure', page.headers['Set-Cookie'])
        self.assertIn('HttpOnly', page.headers['Set-Cookie'])
        self.assertEqual(
            client.post(
                '/login',
                base_url=self.origin,
                data={'username': self.username, 'password': self.password, 'csrf': 'wrong'},
                headers={'Origin': self.origin},
            ).status_code,
            403,
        )
        self.assertEqual(self.login(client, password='wrong-password').status_code, 401)
        self.assertEqual(self.login(client).status_code, 302)
        self.assertEqual(self.get(client, '/api/status').status_code, 200)

    def test_persistent_mode_rejects_missing_password_or_signing_key(self):
        for environment in [
            {'APP_PASSWORD': ''},
            {'APP_PASSWORD': 'short'},
            {'APP_SECRET_KEY': ''},
            {'APP_SECRET_KEY': 'short'},
        ]:
            with self.subTest(environment=list(environment)), patch.dict(os.environ, environment):
                with self.assertRaises(ValueError):
                    self.app('persistent')

    def test_expiry_removes_all_owned_artifacts_and_cached_predictions(self):
        app, policy = self.app()
        a, b, c = [app.test_client() for _ in range(3)]
        oa, ob, oc = [self.owner(client) for client in [a, b, c]]
        ja, sa, record_a = self.fixture(policy, oa)
        jb, sb, _ = self.fixture(policy, ob, status='queued')
        jc, sc, _ = self.fixture(policy, oc)
        self.assertIsNotNone(load_data(self.results / ja, record_a))
        self.assertGreater(_read_data.cache_info().currsize, 0)
        self.assertEqual(self.get(a, f'/api/jobs/{ja}/transcript').json['text'], 'pa')
        self.assertGreater(_projection.cache_info().currsize, 0)
        policy.acquire(oc)
        later = time.time() + policy.ttl + 10
        self.assertEqual(policy.sweep(later), [oa])
        self.assertFalse((self.results / ja).exists())
        self.assertFalse((self.sources / sa).exists())
        self.assertFalse((policy.registry / oa).exists())
        self.assertEqual(_read_data.cache_info().currsize, 0)
        self.assertEqual(_projection.cache_info().currsize, 0)
        for job, source in [(jb, sb), (jc, sc)]:
            self.assertTrue((self.results / job).exists())
            self.assertTrue((self.sources / source).exists())
        policy.release(oc)
        self.assertEqual(policy.sweep(later), [oc])
        queued = compare.load(self.results / jb / 'resultat.json')
        queued['status'] = 'completed'
        queued['sensitivity_preparation'] = {'status': 'running'}
        compare.save(self.results / jb / 'resultat.json', queued)
        self.assertEqual(policy.sweep(later), [])
        queued['sensitivity_preparation']['status'] = 'completed'
        compare.save(self.results / jb / 'resultat.json', queued)
        self.assertEqual(policy.sweep(later), [ob])

    def test_ephemeral_restart_clears_marked_records_but_preserves_unrelated_files(self):
        app, policy = self.app()
        owner = self.owner(app.test_client())
        job, source, _ = self.fixture(policy, owner)
        unmarked = self.results / '20261120-120000-ffffff'
        unmarked.mkdir()
        (unmarked / 'unrelated.txt').write_text('do not delete')
        outside = self.root / 'outside.txt'
        outside.write_text('do not delete')
        self.app(policy=policy)
        self.assertFalse((self.results / job).exists())
        self.assertFalse((self.sources / source).exists())
        self.assertTrue((unmarked / 'unrelated.txt').exists())
        self.assertTrue(outside.exists())

    def test_persistent_restart_retains_records_and_saved_corrections(self):
        app, policy = self.app('persistent')
        job, source, _ = self.fixture(policy)
        client = app.test_client()
        self.login(client)
        path = f'/api/jobs/{job}/reading'
        self.assertEqual(
            self.post(
                client, path, {'language': 'ca', 'strictness': 85, 'overrides': {'u0': 'ba'}}
            ).status_code,
            200,
        )
        second_app, _ = self.app('persistent', policy)
        second_client = second_app.test_client()
        self.login(second_client)
        record = self.get(second_client, f'/api/jobs/{job}').json
        self.assertEqual(
            record['reading_view'], {'language': 'ca', 'strictness': 85, 'overrides': {'u0': 'ba'}}
        )
        self.assertTrue((self.sources / source / 'original.wav').exists())

    def test_end_session_deletes_only_current_owner_files(self):
        app, policy = self.app()
        a, b = app.test_client(), app.test_client()
        oa, ob = self.owner(a), self.owner(b)
        ja, sa, _ = self.fixture(policy, oa)
        jb, sb, _ = self.fixture(policy, ob)
        self.assertEqual(self.post(a, '/api/session/end').status_code, 200)
        self.assertFalse((self.results / ja).exists())
        self.assertFalse((self.sources / sa).exists())
        self.assertTrue((self.results / jb).exists())
        self.assertTrue((self.sources / sb).exists())
        self.assertEqual(self.get(a, '/api/jobs').json, [])
        self.assertEqual([r['id'] for r in self.get(b, '/api/jobs').json], [jb])

    def test_end_session_refuses_to_delete_busy_job(self):
        app, policy = self.app()
        client = app.test_client()
        owner = self.owner(client)
        job, source, _ = self.fixture(policy, owner, status='queued')
        self.assertEqual(self.post(client, '/api/session/end').status_code, 409)
        self.assertTrue((self.results / job).exists())
        self.assertTrue((self.sources / source).exists())

    def test_background_lease_protects_finished_record_until_future_completes(self):
        app, policy = self.app()
        client = app.test_client()
        owner = self.owner(client)
        job, _, _ = self.fixture(policy, owner)
        future = Future()
        self.pool.submit.side_effect = None
        self.pool.submit.return_value = future
        response = self.post(client, f'/api/jobs/{job}/enrich', {'language': 'ca'})
        self.assertEqual(response.status_code, 202)
        derived = response.json['id']
        self.assertEqual(policy.leases[owner], 1)
        record_path = self.results / derived / 'resultat.json'
        record = compare.load(record_path)
        record['status'] = 'completed'
        compare.save(record_path, record)
        # The worker may write its last status before its future has completed.
        self.assertEqual(policy.sweep(time.time() + policy.ttl + 10), [])
        self.assertEqual(self.post(client, '/api/session/end').status_code, 409)
        self.assertTrue(record_path.exists())
        future.set_result(None)
        self.assertNotIn(owner, policy.leases)
        self.assertEqual(self.post(client, '/api/session/end').status_code, 200)
        self.assertFalse(record_path.exists())

    def test_cancelled_and_running_tasks_do_not_fill_waiting_slots(self):
        tasks = {i: Future() for i in range(5)}
        tasks[0].set_running_or_notify_cancel()
        with patch.object(server, 'PENDING', tasks):
            self.assertTrue(server.queue_full())
            tasks[1].cancel()
            self.assertFalse(server.queue_full())

    def test_progress_cancel_and_submission_reference_belong_to_one_session(self):
        app, policy = self.app()
        client, other = app.test_client(), app.test_client()
        _, source, _ = self.fixture(policy, self.owner(client))
        token = 'af' * 16
        created = self.post(client, '/api/jobs', {'source_id': source, 'submission_id': token})
        self.assertEqual(created.status_code, 202)
        identifier = created.json['id']
        path = '/api/jobs/' + identifier
        listing = self.get(client, '/api/jobs').json
        self.assertEqual(
            next(row['metadata']['submission_id'] for row in listing if row['id'] == identifier), token
        )
        self.assertNotIn(token, self.get(other, '/api/jobs').text)
        recovery = '/api/jobs?submission_id=' + token
        self.assertEqual(self.get(other, recovery).json, [])
        self.assertEqual(
            self.get(client, recovery).json, [{'id': identifier, 'metadata': {'submission_id': token}}]
        )
        self.assertEqual(self.get(client, '/api/jobs?submission_id=bad').status_code, 400)
        self.assertEqual(self.get(other, path + '/progress').status_code, 404)
        self.assertGreaterEqual(self.post(other, path + '/cancel').status_code, 400)
        self.assertEqual(self.get(client, path + '/progress').json['status'], 'queued')
        self.assertEqual(self.post(client, path + '/cancel').json['status'], 'cancelled')
        self.assertEqual(self.get(client, path + '/progress').json['status'], 'cancelled')
        self.assertEqual(self.post(client, path + '/cancel').json['status'], 'cancelled')

    def test_assistant_cannot_submit_to_online_provider_after_server_switch(self):
        app, policy = self.app()
        client = app.test_client()
        _, source, _ = self.fixture(policy, self.owner(client))
        with patch.object(server, 'whisper_provider', return_value='openai'):
            response = self.post(client, '/api/jobs', {'source_id': source}, assisted=True)
        self.assertEqual(response.status_code, 409)
        self.pool.submit.assert_not_called()

    def test_operator_can_switch_off_all_assistant_access_without_disabling_manual_transcription(self):
        for value in ('0', 'false', 'NO', 'off', '', 'typo'):
            with self.subTest(value=value), patch.dict(os.environ, {'MCP_ENABLED': value}):
                app, policy = self.app()
                client = app.test_client()
                job, source, _ = self.fixture(policy, self.owner(client))
                info = self.get(client, '/api/status').json
                self.assertFalse(info['mcp_enabled'])
                self.assertIsNone(info['assistant_protocol'])
                script = self.get(client, '/webmcp.js')
                self.assertEqual(script.status_code, 204)
                self.assertFalse(script.data)
                self.assertEqual(script.headers['Cache-Control'], 'no-store')
                path = f'/api/jobs/{job}'
                self.assertEqual(self.get(client, path + '/transcript?detail=status').status_code, 403)
                self.assertEqual(
                    self.get(client, '/api/jobs', headers={'X-Fonetica-MCP': '1'}).status_code, 403
                )
                for url in ('/api/jobs', '/api/sources', path + '/cancel'):
                    self.assertEqual(
                        self.post(client, url, {'source_id': source}, assisted=True).status_code, 403
                    )
                self.assertEqual(self.get(client, path).status_code, 200)
                self.assertEqual(self.post(client, '/api/jobs', {'source_id': source}).status_code, 202)

    def test_assistant_pages_expose_only_selected_output_and_saved_spelling(self):
        app, policy = self.app()
        client = app.test_client()
        job, source, record = self.fixture(policy, self.owner(client))
        record['metadata']['expected_text'] = 'secret text'
        record['review'] = {'conclusion': 'secret notes'}
        record['clip'] = {'start_seconds': 31.25, 'end_seconds': 33.25}
        record['reading']['words'].append(
            {
                'reference': 'tou',
                'id': 'w1',
                'start': 1,
                'end': 2,
                'ipa': 'tɔw',
                'units': [{'id': 'u1', 'ipa': 'tɔw', 'text': 'tou', 'events': [{'secret': 'secret events'}]}],
            }
        )
        record['reading_view'] = {'overrides': {'u1': 'tòu'}}
        compare.save(self.results / job / 'resultat.json', record)
        path = f'/api/jobs/{job}/transcript'
        self.assertEqual(self.get(client, '/api/status').json['assistant_protocol'], 1)
        plain = self.get(client, path)
        self.assertEqual(plain.headers['Cache-Control'], 'no-store')
        self.assertEqual(plain.json['text'], 'pa tou')
        self.assertTrue(plain.json['untrusted_content'])
        self.assertNotIn('words', plain.json)
        self.assertEqual(plain.json['ipa'], 'patɔw')
        self.assertEqual(self.get(client, path + '?limit=1').json['next_offset'], 1)
        page = self.get(client, path + '?limit=1&offset=1&detail=words')
        self.assertEqual(page.json['total_words'], 2)
        self.assertEqual(page.json['spelling'], 'tòu')
        self.assertIsNone(page.json['next_offset'])
        self.assertEqual(
            page.json['words'],
            [
                {
                    'text': 'tou',
                    'ipa': 'tɔw',
                    'spelling': 'tòu',
                    'alignment_review': False,
                    'start_seconds': 32.25,
                    'end_seconds': 33.25,
                }
            ],
        )
        for value in ('secret', 'private', job, source, record['source_sha256'], 'original.wav'):
            self.assertNotIn(value, page.text + plain.text)
        empty = self.get(client, path + '?offset=200&detail=words').json
        self.assertEqual(empty['words'], [])
        self.assertIsNone(empty['next_offset'])
        self.assertEqual(_projection.cache_info().misses, 1)
        self.assertGreaterEqual(_projection.cache_info().hits, 3)
        self.post(client, f'/api/jobs/{job}/reading', {'language': 'ca', 'overrides': {'u1': 'tou'}})
        self.assertEqual(self.get(client, path).json['spelling'], 'pa tou')
        self.assertEqual(_projection.cache_info().misses, 2)
        with patch.object(server, 'load', side_effect=AssertionError('Should use only the job index')):
            finished = self.get(client, path + '?detail=status').json
            self.assertTrue(finished['result_available'])
            self.assertNotIn('text', finished)
            for bad in (
                'limit=0',
                'limit=',
                'offset=-1',
                'limit=101',
                'offset=1.1',
                'limit=1&limit=2',
                'offset=9999999999',
                'detail=raw',
                'file=audio',
                'url=',
            ):
                with self.subTest(bad=bad):
                    self.assertEqual(self.get(client, path + '?' + bad).status_code, 400)

    def test_assistant_word_times_stay_within_the_original_selection(self):
        app, policy = self.app()
        client = app.test_client()
        job, _, record = self.fixture(policy, self.owner(client))
        record['clip'] = {'start_seconds': 46.4, 'end_seconds': 51.25}
        record['reading']['words'][0].update(start=-0.02, end=4.88)
        path = self.results / job / 'resultat.json'
        compare.save(path, record)
        page = self.get(client, f'/api/jobs/{job}/transcript?detail=words').json
        word = page['words'][0]
        self.assertEqual((word['start_seconds'], word['end_seconds']), (46.4, 51.25))
        self.assertTrue(word['alignment_review'])
        self.assertEqual(word['ipa'], 'pa')
        self.assertEqual(compare.load(path)['reading']['words'][0]['end'], 4.88)

    def test_assistant_progress_omits_previews_errors_and_unfinished_output(self):
        app, policy = self.app()
        client = app.test_client()
        job, _, record = self.fixture(policy, self.owner(client), status='running')
        folder = self.results / job
        path = f'/api/jobs/{job}/transcript'
        compare.save(
            folder / 'progres-whisper.json',
            {'completed': 1, 'total': 4, 'phase': 'working', 'preview': 'private transcription'},
        )
        result = self.get(client, path)
        self.assertEqual(result.json['models'], {'whisper': {'completed': 1, 'total': 4, 'phase': 'working'}})
        self.assertNotIn('private', result.text)
        self.assertNotIn('text', result.json)
        self.assertFalse(result.json['result_available'])
        self.assertGreater(result.json['retry_after_seconds'], 0)
        record.update(status='failed', error='private technical details')
        compare.save(folder / 'resultat.json', record)
        self.assertEqual(self.get(client, path).json['error'], 'transcription_failed')
        self.assertNotIn('private', self.get(client, path).text)
        del record['reading']
        record['status'] = 'partial'
        record['models']['whisper'] = {'status': 'failed', 'error': 'private info'}
        record['models']['phoneticxeus']['ipa'] = 'ə' * 69
        compare.save(folder / 'resultat.json', record)
        partial = self.get(client, path + '?limit=1&detail=words')
        self.assertFalse(partial.json['alignment_available'])
        self.assertEqual(partial.json['offset_unit'], 'character')
        self.assertNotIn('words', partial.json)
        self.assertNotIn('private', partial.text)
        tail = self.get(client, path + '?offset=' + str(partial.json['next_offset'])).json
        self.assertEqual(partial.json['ipa'] + tail['ipa'], 'ə' * 69)
        self.assertIsNone(tail['next_offset'])

    def test_reviewed_ids_and_text_are_validated_and_saved_without_resending_all_predictions(self):
        app, policy = self.app()
        client = app.test_client()
        identifier, _, _ = self.fixture(policy, self.owner(client))
        path = '/api/jobs/' + identifier
        for invalid in (['foreign'], [None], 'w0', None):
            self.assertEqual(self.post(client, path + '/reading', {'reviewed': invalid}).status_code, 400)
        self.assertEqual(self.post(client, path + '/reading', {'strictness': True}).status_code, 400)
        self.assertEqual(self.post(client, path + '/sensitivity-view', {'profile': []}).status_code, 400)
        headers = {'X-Prova-Local': '1', 'Origin': self.origin, 'Prefer': 'return=minimal'}
        edit = {'language': 'ca', 'strictness': 80, 'overrides': {'u0': '=text'}, 'reviewed': ['w0', 'w0']}
        saved = client.post(path + '/reading', json=edit, base_url=self.origin, headers=headers)
        self.assertEqual(saved.json, {'saved': True})
        exported = self.get(client, path + '/export').json
        self.assertEqual(exported['reading_view']['reviewed'], ['w0'])
        self.assertEqual(exported['reading_view']['overrides'], edit['overrides'])
        self.assertIn("'=text", self.get(client, path + '/reading-csv').text)
        self.assertEqual(exported['models']['phoneticxeus']['ipa'], 'pa')

    def test_synthetic_sample_can_be_previewed_during_setup_but_job_must_wait(self):
        app, _ = self.app()
        app.config['MODEL_SETUP'].pending = True
        client, other = app.test_client(), app.test_client()
        self.assertFalse(self.get(client, '/api/status').json['ready'])
        source = self.post(client, '/api/sources/sample', {'language': 'es'})
        if source.status_code == 404:
            self.skipTest('espeak-ng is not installed')
        self.assertEqual(source.status_code, 201)
        identifier = source.json['id']
        self.assertEqual(source.json['kind'], 'synthetic')
        preview = f'/api/sources/{identifier}/preview'
        self.assertEqual(self.get(other, preview).status_code, 404)
        response = self.get(client, preview, headers={'Range': 'bytes=0-43'})
        self.assertEqual(response.status_code, 206)
        self.assertEqual(response.mimetype, 'audio/wav')
        self.assertEqual(response.data[:4], b'RIFF')
        response.close()
        self.assertEqual(self.post(client, '/api/jobs', {'source_id': identifier}).status_code, 503)
        self.pool.submit.assert_not_called()
        app.config['MODEL_SETUP'].pending = False
        admitted = self.post(client, '/api/jobs', {'source_id': identifier})
        self.assertEqual(admitted.json['metadata']['kind'], 'synthetic')

    def test_upload_mime_comes_from_decoded_audio_and_validation_precedes_admission(self):
        from test_processing import wav

        app, _ = self.app()
        client = app.test_client()
        raw = wav()
        response = client.post(
            '/api/sources?name=audio.html',
            data=raw,
            content_type='application/octet-stream',
            base_url=self.origin,
            headers={'Origin': self.origin, 'X-Prova-Local': '1'},
        )
        self.assertEqual(response.status_code, 201)
        source = response.json
        self.assertEqual(source['sha256'], hashlib.sha256(raw).hexdigest())
        audio = self.get(client, source['audio_url'])
        self.assertEqual(audio.mimetype, 'audio/wav')
        audio.close()
        for start, end in ((-1, 0.2), (0, 0.05), (0.8, 0.4), (0, 5), ('nan', 0.5)):
            self.assertEqual(
                self.post(
                    client, '/api/jobs', {'source_id': source['id'], 'start': start, 'end': end}
                ).status_code,
                400,
            )
        self.pool.submit.assert_not_called()

    def test_status_and_history_never_expose_credential_or_submission_text(self):
        app, policy = self.app()
        client = app.test_client()
        job, _, record = self.fixture(policy, self.owner(client))
        record['metadata']['expected_text'] = 'sensitive written text'
        record['metadata']['observed_errors'] = 'sensitive notes'
        record['models']['whisper']['text'] = 'private text ' * 2000
        compare.save(self.results / job / 'resultat.json', record)
        for endpoint in ('/api/jobs', '/api/jobs/' + job + '/progress'):
            self.assertNotIn('sensitive', self.get(client, endpoint).text)
        self.assertNotIn('sensitive', (self.results / job / 'resum.json').read_text())
        response = self.get(client, '/api/jobs/' + job, headers={'Accept-Encoding': 'gzip'})
        self.assertEqual(response.headers['Content-Encoding'], 'gzip')
        self.assertIn('Accept-Encoding', response.vary)


if __name__ == '__main__':
    unittest.main()
