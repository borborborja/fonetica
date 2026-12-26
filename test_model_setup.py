"""Small local fixtures for installation, recovery and model integrity."""

import hashlib
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import download_models
from model_catalog import SNAPSHOTS, fast_path, local_whisper_ready, whisper_engine
from model_setup import ModelSetup


class Response(io.BytesIO):
    def __init__(self, value, status=200, **headers):
        super().__init__(value)
        self.status = status
        self.headers = headers


class InstallationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.weights = self.directory / 'model.bin'
        self.partial = self.directory / 'model.bin.partial'
        self.digest = hashlib.sha256(b'abcdef').hexdigest()
        self.url = 'https://example.invalid/model.bin'

    def test_digest_verified_before_resumed_file_becomes_visible(self):
        self.partial.write_bytes(b'abc')
        response = Response(b'def', 206, **{'Content-Range': 'bytes 3-5/6'})
        with (
            patch.object(download_models.urllib.request, 'urlopen', return_value=response) as http,
            redirect_stdout(io.StringIO()),
        ):
            download_models.download(self.url, self.weights, 6, self.digest)
            self.assertEqual(http.call_args.args[0].get_header('Range'), 'bytes=3-')
            self.assertEqual(self.weights.read_bytes(), b'abcdef')
            self.assertFalse(self.partial.exists())
            download_models.download(self.url, self.weights, 6, self.digest)
            http.assert_called_once()

    def test_server_ignoring_range_replaces_partial_without_duplication(self):
        self.partial.write_bytes(b'abc')
        with (
            patch.object(download_models.urllib.request, 'urlopen', return_value=Response(b'abcdef')),
            redirect_stdout(io.StringIO()),
        ):
            download_models.download(self.url, self.weights, 6, self.digest)
        self.assertEqual(self.weights.read_bytes(), b'abcdef')

    def test_corrupt_response_never_replaces_existing_file(self):
        self.weights.write_bytes(b'previous')
        with (
            patch.object(
                download_models.urllib.request, 'urlopen', side_effect=lambda *a, **k: Response(b'broken')
            ),
            patch.object(download_models.time, 'sleep'),
            redirect_stdout(io.StringIO()),
        ):
            with self.assertRaises(RuntimeError):
                download_models.download(self.url, self.weights, 6, self.digest)
        self.assertEqual(self.weights.read_bytes(), b'previous')
        self.assertFalse(self.partial.exists())

    def test_fast_engine_requires_all_inference_files_at_expected_lengths(self):
        with patch.dict(os.environ, WHISPER_ENGINE='auto'):
            for model, spec in SNAPSHOTS.items():
                with self.subTest(model=model):
                    root = fast_path(self.directory, model)
                    root.mkdir(parents=True)
                    for name, (size, _) in spec['files'].items():
                        with (root / name).open('wb') as sparse:
                            sparse.truncate(size)
                    self.assertTrue(local_whisper_ready(self.directory, model))
                    (root / 'tokenizer.json').write_bytes(b'incomplete')
                    self.assertFalse(local_whisper_ready(self.directory, model))
            self.assertEqual(whisper_engine('large-v3-turbo'), 'original')
            self.assertEqual(whisper_engine('small'), 'faster-whisper')
        with patch.dict(os.environ, WHISPER_ENGINE='faster-whisper'):
            with self.assertRaises(ValueError):
                whisper_engine('medium')

    def test_modified_xeus_loader_cannot_pass_startup_check(self):
        root = self.directory / 'phoneticxeus'
        root.mkdir()
        (root / 'model.safetensors').write_bytes(b'fixture')
        (root / 'REVISION').write_text(download_models.XEUS_REVISION)
        (root / 'model.py').write_bytes(b'abcdef')
        with (
            patch.object(download_models, 'XEUS_FILES', {'model.py': self.digest}),
            patch.object(download_models, 'XEUS_BYTES', 7),
        ):
            self.assertTrue(download_models.xeus_installed(self.directory, verify_code=True))
            (root / 'model.py').write_bytes(b'edited')
            self.assertFalse(download_models.xeus_installed(self.directory, verify_code=True))

    def test_status_reveals_only_progress_until_ready(self):
        with patch.dict(os.environ, FONETICA_SETUP_MODELS='1'):
            setup = ModelSetup()
        setup.progress = self.directory / 'progress.json'
        setup.progress.write_text(
            json.dumps(
                {
                    'file': 'model.safetensors',
                    'size': 2_000_000,
                    'received': 1_000_000,
                    'extra': str(self.directory),
                }
            )
        )
        result = setup.status()
        self.assertFalse(result['ready'])
        self.assertIn('50 %', result['ready_reason'])
        self.assertNotIn(str(self.directory), json.dumps(result))
        setup.progress.write_text('broken')
        self.assertFalse(setup.status()['ready'])
        setup.pending = False
        self.assertFalse(setup.status())


if __name__ == '__main__':
    unittest.main()
