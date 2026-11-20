"""Auth, recording ownership and temporary-data lifecycle, without inference."""
import hashlib
import json
import os
from concurrent.futures import Future
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

import numpy as np

import compare
import server
from deployment import SessionStore, owner_digest
from sensitivity import SCHEMA, _read_data, decode_profiles, load_data


class DeploymentTests(unittest.TestCase):
    origin = 'https://fonetica.example.test'
    username = 'professional'
    password = 'test-password-long-enough'
    app_secret = 'test-session-secret-' + 'a' * 40

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.results, self.sources, self.models = [self.root / name for name in ['resultats', 'sources', 'models']]
        for path in [self.results, self.sources, self.models / 'whisper', self.models / 'phoneticxeus']:
            path.mkdir(parents=True)
        (self.models / 'whisper' / 'small.pt').write_bytes(b'test placeholder; never loaded')
        (self.models / 'phoneticxeus' / 'model.safetensors').write_bytes(b'test placeholder; never loaded')
        self.counter = 0
        self.pool = MagicMock()
        self.pool._work_queue.qsize.return_value = 0
        def finished_future(*args, **kwargs):
            future = Future()
            future.set_result(None)
            return future
        self.pool.submit.side_effect = finished_future
        changes = [
            patch.dict(os.environ, {'PUBLIC_URL': self.origin, 'WHISPER_PROVIDER': 'local',
                'APP_USERNAME': self.username, 'APP_PASSWORD': self.password,
                'APP_SECRET_KEY': self.app_secret, 'OPENAI_API_KEY': 'test-key-never-expose'}),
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

    def app(self, mode='ephemeral', policy=None):
        policy = policy or SessionStore(mode, self.root / 'data', self.results, self.sources, ttl=60)
        app = server.create_app({'TESTING': True, 'SECRET_KEY': self.app_secret,
                                 'STORAGE_MODE': mode, 'SESSION_STORE': policy})
        return app, policy

    def get(self, client, path, **options):
        return client.get(path, base_url=self.origin, **options)

    def post(self, client, path, data=None, origin=None, **options):
        return client.post(path, base_url=self.origin, json={} if data is None else data,
                           headers={'X-Prova-Local': '1', 'Origin': self.origin if origin is None else origin}, **options)

    def owner(self, client):
        self.get(client, '/api/status')
        with client.session_transaction(base_url=self.origin) as session:
            return owner_digest(session['anonymous_id'])

    def login(self, client, password=None):
        page = self.get(client, '/login')
        self.assertEqual(page.status_code, 200)
        with client.session_transaction(base_url=self.origin) as session:
            csrf = session['csrf']
        return client.post('/login', base_url=self.origin,
            data={'username': self.username, 'password': self.password if password is None else password, 'csrf': csrf},
            headers={'Origin': self.origin})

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
        for path in [job_folder / 'original.wav', job_folder / 'compartit.wav', source_folder / 'original.wav']:
            path.write_bytes(audio)
        record = {'id': job, 'name': f'private-{self.counter}.wav', 'status': status,
                  'stage': 'Preparada', 'created_at': '2026-11-20T12:00:00+00:00',
                  'original_file': 'original.wav', 'source_sha256': digest,
                  'clip': {'start_seconds': 0, 'end_seconds': 1},
                  'metadata': {'language': 'ca', 'source_id': source},
                  'audio': {'duration_seconds': 1, 'sha256': digest},
                  'models': {'phoneticxeus': {'status': 'completed', 'ipa': 'pa'},
                             'whisper': {'status': 'completed', 'text': 'pa', 'words': []}},
                  'reading': {'language': 'ca', 'words': [{'id': 'w0', 'reference': 'pa',
                      'start': 0, 'end': 1, 'units': [{'id': 'u0', 'ipa': 'pa', 'text': 'pa', 'loss': 0}]}]},
                  'review': {}}
        compare.save(job_folder / 'resultat.json', record)
        source_record = {'id': source, 'name': record['name'], 'file': 'original.wav',
                         'duration': 1, 'waveform': {'peaks': [0, .1]}, 'bytes': len(audio),
                         'audio_url': f'/api/sources/{source}/audio'}
        compare.save(source_folder / 'source.json', source_record)
        profiles = decode_profiles(np.array([[0., 4.], [4., 0.]], dtype=np.float32), ['<blank>', 'p'], 0, .02)
        compare.save(job_folder / 'sensibilitat.json', {'schema': SCHEMA, 'input_sha256': digest,
            'profiles': profiles, 'baseline_matches_original': True, 'score_note': 'test scores'})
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
        get_paths = [f'/api/jobs/{job_a}', f'/api/jobs/{job_a}/audio', f'/api/jobs/{job_a}/export',
                     f'/api/jobs/{job_a}/csv', f'/api/jobs/{job_a}/reading-csv',
                     f'/api/jobs/{job_a}/sensitivity-csv',
                     f'/api/jobs/{job_a}/alternatives?profile=standard&event=c0e0',
                     f'/api/sources/{source_a}', f'/api/sources/{source_a}/audio',
                     f'/api/sources/{source_a}/waveform']
        with patch.object(server, 'peaks', return_value={'peaks': [0, .1]}):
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
        post_paths = [(f'/api/jobs/{job}/reading', {'language': 'ca', 'strictness': 60, 'overrides': {'u0': 'pa'}}),
                      (f'/api/jobs/{job}/review', {'conclusion': 'foreign change'}),
                      (f'/api/jobs/{job}/sensitivity-view', {'profile': 'standard', 'compare_original': True}),
                      (f'/api/jobs/{job}/prepare-sensitivity', {}),
                      (f'/api/jobs/{job}/enrich', {'language': 'ca'}),
                      (f'/api/sources/from-job/{job}', {}),
                      ('/api/jobs', {'source_id': source, 'language': 'ca', 'start': 0, 'end': 1})]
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
        self.assertEqual(self.post(client, path, {'conclusion': 'hostile'}, origin='https://other.example').status_code, 403)
        self.assertEqual(compare.load(self.results / job / 'resultat.json')['review']['conclusion'], 'own review')
        # An HTTPS reverse proxy may connect to the app using internal HTTP.
        proxied = app.test_client().post('/api/session/end', base_url='http://internal:8765',
                    json={}, headers={'X-Prova-Local': '1', 'Origin': self.origin})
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

    def test_persistent_auth_required_for_api_audio_exports_and_application(self):
        app, policy = self.app('persistent')
        job, source, _ = self.fixture(policy)
        client = app.test_client()
        self.assertEqual(self.get(client, '/').status_code, 302)
        self.assertEqual(self.get(client, '/healthz').status_code, 200)
        for path in ['/app.js', '/api/status', '/api/jobs', f'/api/jobs/{job}',
                     f'/api/jobs/{job}/audio', f'/api/jobs/{job}/export',
                     f'/api/jobs/{job}/alternatives?profile=standard&event=c0e0',
                     f'/api/sources/{source}', f'/api/sources/{source}/audio']:
            with self.subTest(path=path):
                self.assertEqual(self.get(client, path).status_code, 401)
        self.assertEqual(self.post(client, '/api/jobs', {'source_id': source}).status_code, 401)
        self.assertEqual(self.login(client).status_code, 302)
        for path in ['/api/status', f'/api/jobs/{job}/audio', f'/api/jobs/{job}/export', f'/api/sources/{source}/audio']:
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
        self.assertEqual(client.post('/login', base_url=self.origin,
            data={'username': self.username, 'password': self.password, 'csrf': 'wrong'},
            headers={'Origin': self.origin}).status_code, 403)
        self.assertEqual(self.login(client, password='wrong-password').status_code, 401)
        self.assertEqual(self.login(client).status_code, 302)
        self.assertEqual(self.get(client, '/api/status').status_code, 200)

    def test_persistent_mode_rejects_missing_password_or_signing_key(self):
        for environment in [{'APP_PASSWORD': ''}, {'APP_PASSWORD': 'short'}, {'APP_SECRET_KEY': ''}, {'APP_SECRET_KEY': 'short'}]:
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
        policy.acquire(oc)
        later = time.time() + policy.ttl + 10
        self.assertEqual(policy.sweep(later), [oa])
        self.assertFalse((self.results / ja).exists())
        self.assertFalse((self.sources / sa).exists())
        self.assertFalse((policy.registry / oa).exists())
        self.assertEqual(_read_data.cache_info().currsize, 0)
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
        self.assertEqual(self.post(client, path, {'language': 'ca', 'strictness': 85, 'overrides': {'u0': 'ba'}}).status_code, 200)
        second_app, _ = self.app('persistent', policy)
        second_client = second_app.test_client()
        self.login(second_client)
        record = self.get(second_client, f'/api/jobs/{job}').json
        self.assertEqual(record['reading_view'], {'language': 'ca', 'strictness': 85, 'overrides': {'u0': 'ba'}})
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


if __name__ == '__main__':
    unittest.main()
