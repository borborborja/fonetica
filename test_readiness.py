"""Configured-checkpoint regressions: fake files only, no model inference."""
import json
import os
import unittest
from unittest.mock import patch

import server
import test_deployment as fixtures


class ReadinessTests(unittest.TestCase):
    # Reuse the isolated app/ownership fixture without inheriting its test cases.
    origin = fixtures.DeploymentTests.origin
    username = fixtures.DeploymentTests.username
    password = fixtures.DeploymentTests.password
    app_secret = fixtures.DeploymentTests.app_secret
    setUp = fixtures.DeploymentTests.setUp
    app = fixtures.DeploymentTests.app
    get = fixtures.DeploymentTests.get
    post = fixtures.DeploymentTests.post
    owner = fixtures.DeploymentTests.owner
    fixture = fixtures.DeploymentTests.fixture

    def test_configured_non_small_checkpoint_can_process_without_small(self):
        (self.models / 'whisper' / 'small.pt').unlink()
        (self.models / 'whisper' / 'large-v3-turbo.pt').write_bytes(b'placeholder; never loaded')
        with patch.object(server, 'WHISPER_MODEL', 'large-v3-turbo'):
            self.assertTrue(server.stt_ready())
            app, policy = self.app()
            client = app.test_client()
            response = self.get(client, '/api/status')
            self.assertTrue(response.json['ready'])
            self.assertEqual(response.json['missing_models'], [])
            owner = self.owner(client)
            _, source, _ = self.fixture(policy, owner)
            created = self.post(client, '/api/jobs', {'source_id': source, 'language': 'ca', 'start': 0, 'end': 1})
            self.assertEqual(created.status_code, 202, created.json)
            self.pool.submit.assert_called_once()

    def test_missing_configured_checkpoint_names_that_model_even_if_small_exists(self):
        # The old code wrongly accepted only small.pt regardless of settings.
        with patch.object(server, 'WHISPER_MODEL', 'large-v3-turbo'):
            self.assertFalse(server.stt_ready())
            app, _ = self.app()
            response = self.get(app.test_client(), '/api/status')
            self.assertEqual(response.status_code, 200)
            self.assertFalse(response.json['ready'])
            self.assertIn('large-v3-turbo', response.json['ready_reason'])
            self.assertIn('Whisper', response.json['ready_reason'])
            self.assertTrue(response.json['missing_models'])

    def test_post_job_returns_the_same_clear_unready_reason_with_503(self):
        with patch.object(server, 'WHISPER_MODEL', 'large-v3-turbo'):
            app, _ = self.app()
            client = app.test_client()
            status = self.get(client, '/api/status').json
            response = self.post(client, '/api/jobs', {'source_id': 'a' * 32, 'language': 'ca'})
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json['error'], status['ready_reason'])
            self.pool.submit.assert_not_called()

    def test_readiness_response_does_not_disclose_server_paths_or_secrets(self):
        key = 'test-key-never-expose'
        with patch.dict(os.environ, {'WHISPER_PROVIDER': 'openai', 'OPENAI_API_KEY': key}):
            app, _ = self.app()
            response = self.get(app.test_client(), '/api/status')
            self.assertTrue(response.json['ready'])
            text = response.get_data(as_text=True)
            for private in [key, str(self.root), str(self.models), self.password, self.app_secret]:
                self.assertNotIn(private, text)
            self.assertEqual(response.json['ready_reason'], '')
            self.assertEqual(response.json['missing_models'], [])

    def test_missing_phonetic_model_is_named_without_its_private_location(self):
        (self.models / 'phoneticxeus' / 'model.safetensors').unlink()
        app, _ = self.app()
        response = self.get(app.test_client(), '/api/status')
        self.assertFalse(response.json['ready'])
        self.assertIn('PhoneticXeus', response.json['missing_models'])
        self.assertIn('PhoneticXeus', response.json['ready_reason'])
        self.assertNotIn(str(self.models), json.dumps(response.json))


if __name__ == '__main__':
    unittest.main()
