import array
import contextlib
import io
import json
import os
import tempfile
import types
import unittest
import urllib.error
import wave
from email.parser import BytesParser
from email.policy import default
from pathlib import Path
from unittest.mock import patch

import online_whisper as online


class OnlineWhisperTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.audio = Path(self.directory.name) / 'private-original-name.wav'
        with wave.open(str(self.audio), 'wb') as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(16000)
            output.writeframes(array.array('h', [100] * 16000 + [200] * 16000 + [300] * 16000).tobytes())
        self.environment = patch.dict(
            os.environ,
            {
                'WHISPER_PROVIDER': 'openai',
                'WHISPER_ENGINE': 'original',
                'OPENAI_API_KEY': 'sk-test-private-never-log',
                'OPENAI_TRANSCRIPTION_MODEL': 'whisper-1',
            },
        )
        network = patch(
            'socket.create_connection', side_effect=AssertionError('Tests must never access the live API')
        )
        network.start()
        self.addCleanup(network.stop)
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def response(self, payload):
        return contextlib.closing(io.BytesIO(json.dumps(payload).encode()))

    def test_upload_contains_only_selected_samples_and_expected_api_options(self):
        payload = {
            'text': 'Bon dia.',
            'words': [{'word': 'Bon', 'start': 0.1, 'end': 0.3}, {'word': 'dia.', 'start': 0.4, 'end': 0.8}],
        }
        seen = []

        class Opener:
            def open(opener_self, request, timeout):
                seen.append(request)
                return self.response(payload)

        with patch.object(online.urllib.request, 'build_opener', return_value=Opener()):
            result = online.transcribe(self.audio, 'ca', {'start': 1, 'end': 2})
        self.assertEqual(len(seen), 1)
        request = seen[0]
        self.assertEqual(request.full_url, online.API_URL)
        self.assertNotIn(b'private-original-name', request.data)
        self.assertNotIn(b'sk-test-private-never-log', request.data)
        mime = BytesParser(policy=default).parsebytes(
            ('Content-Type: ' + request.headers['Content-type'] + '\r\n\r\n').encode() + request.data
        )
        parts = {part.get_param('name', header='content-disposition'): part for part in mime.iter_parts()}
        fields = {key: part.get_content().strip() for key, part in parts.items() if key != 'file'}
        self.assertEqual(
            fields,
            {
                'model': 'whisper-1',
                'language': 'ca',
                'response_format': 'verbose_json',
                'timestamp_granularities[]': 'word',
                'temperature': '0',
            },
        )
        self.assertEqual(parts['file'].get_filename(), 'fragment.wav')
        with wave.open(io.BytesIO(parts['file'].get_payload(decode=True)), 'rb') as uploaded:
            self.assertEqual(uploaded.getnframes(), 16000)
            self.assertEqual(set(array.array('h', uploaded.readframes(16000))), {200})
        self.assertEqual(result['words'], payload['words'])
        self.assertEqual(result['provider'], 'openai')
        self.assertNotIn(os.environ['OPENAI_API_KEY'], repr(result))

    def test_missing_key_rejects_before_upload(self):
        with patch.dict(os.environ, {'OPENAI_API_KEY': ''}), patch.object(online, '_request') as request:
            with self.assertRaisesRegex(online.OnlineWhisperError, 'OPENAI_API_KEY'):
                online.transcribe(self.audio)
            request.assert_not_called()

    def test_unsupported_model_rejects_without_silent_fallback(self):
        with (
            patch.dict(os.environ, {'OPENAI_TRANSCRIPTION_MODEL': 'gpt-transcribe'}),
            patch.object(online, '_request') as request,
        ):
            with self.assertRaisesRegex(online.OnlineWhisperError, 'temps per paraula'):
                online.transcribe(self.audio)
            request.assert_not_called()

    def test_invalid_provider_rejected(self):
        with patch.dict(os.environ, {'WHISPER_PROVIDER': 'unexpected'}):
            with self.assertRaises(online.OnlineWhisperError):
                online.whisper_provider()

    def test_invalid_interval_never_uploads(self):
        for interval in [
            {'start': -1, 'end': 1},
            {'start': 2, 'end': 1},
            {'start': float('nan'), 'end': 1},
            {'start': 4, 'end': 5},
        ]:
            with self.subTest(interval=interval), patch.object(online, '_request') as request:
                with self.assertRaises(online.OnlineWhisperError):
                    online.transcribe(self.audio, interval=interval)
                request.assert_not_called()

    def test_missing_or_invalid_word_timestamps_fail_alignment(self):
        payloads = [
            {'text': 'Bon dia.'},
            {'text': 'Bon dia.', 'words': [{'word': 'Bon', 'start': float('nan'), 'end': 0.5}]},
            {'text': 'Bon dia.', 'words': [{'word': 'Bon', 'start': 1, 'end': 0.5}]},
            {'text': 'Bon dia.', 'words': [{'word': 'Bon', 'start': 0, 'end': 99}]},
        ]
        for payload in payloads:
            with self.subTest(payload=payload), patch.object(online, '_request', return_value=payload):
                with self.assertRaisesRegex(online.OnlineWhisperError, 'marques de temps'):
                    online.transcribe(self.audio)

    def test_empty_silent_transcript_is_valid(self):
        with patch.object(online, '_request', return_value={'text': '', 'words': []}):
            self.assertEqual(online.transcribe(self.audio)['words'], [])

    def test_http_and_transport_errors_are_sanitized_and_not_retried(self):
        secret = os.environ['OPENAI_API_KEY']
        errors = [
            urllib.error.HTTPError(online.API_URL, status, secret, {}, io.BytesIO(secret.encode()))
            for status in [401, 429, 302, 500]
        ]
        errors.append(urllib.error.URLError(secret))
        for error in errors:
            with self.subTest(error=type(error).__name__):

                class Opener:
                    calls = 0

                    def open(opener_self, request, timeout):
                        opener_self.calls += 1
                        raise error

                opener = Opener()
                with patch.object(online.urllib.request, 'build_opener', return_value=opener):
                    with self.assertRaises(online.OnlineWhisperError) as caught:
                        online.transcribe(self.audio)
                self.assertNotIn(secret, str(caught.exception))
                self.assertTrue(caught.exception.__suppress_context__)
                self.assertEqual(opener.calls, 1)

    def test_redirect_handler_never_forwards_credentials(self):
        self.assertIsNone(
            online._NoRedirect().redirect_request(None, None, 302, '', {}, 'https://other.example/')
        )

    def test_invalid_json_is_sanitized(self):
        class Opener:
            def open(opener_self, request, timeout):
                return contextlib.closing(io.BytesIO(b'not json sk-test-private-never-log'))

        with patch.object(online.urllib.request, 'build_opener', return_value=Opener()):
            with self.assertRaises(online.OnlineWhisperError) as caught:
                online.transcribe(self.audio)
        self.assertNotIn(os.environ['OPENAI_API_KEY'], str(caught.exception))

    def test_worker_uses_online_path_and_applies_global_window_offsets_once(self):
        import model_worker

        output = Path(self.directory.name) / 'result.json'
        windows = Path(self.directory.name) / 'windows.json'
        windows.write_text(json.dumps([{'start': 0, 'end': 1}, {'start': 2, 'end': 3}]))

        def transcript(audio, language, interval):
            return {
                'text': 'sí',
                'words': [{'word': 'sí', 'start': 0.1, 'end': 0.7}],
                'raw': {},
                'language': language,
                'model': 'whisper-1',
                'provider': 'openai',
                'device': 'online',
            }

        argv = [
            'model_worker.py',
            '--model',
            'whisper',
            '--audio',
            str(self.audio),
            '--output',
            str(output),
            '--windows',
            str(windows),
        ]
        with patch('sys.argv', argv), patch.object(online, 'transcribe', side_effect=transcript) as request:
            model_worker.main()
        result = json.loads(output.read_text())
        self.assertEqual([w['start'] for w in result['words']], [0.1, 2.1])
        self.assertEqual([w['end'] for w in result['words']], [0.7, 2.7])
        self.assertEqual(result['device'], 'online')
        self.assertEqual(request.call_count, 2)

    def test_downloader_online_skips_whisper_and_allosaurus_downloads(self):
        import download_models

        models = Path(self.directory.name) / 'models-online'
        downloads = []

        def fake_download(url, target, *args, **kwargs):
            downloads.append(url)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b'{}')

        with (
            patch.dict(os.environ, {'DOWNLOAD_ALLOSAURUS': '0', 'OPENAI_API_KEY': ''}),
            patch.object(download_models, 'MODELS', models),
            patch.object(download_models, 'fetch_json') as metadata,
            patch.object(download_models, 'download', side_effect=fake_download),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            download_models.main()
        manifest = json.loads((models / 'manifest.json').read_text())
        self.assertEqual(
            manifest['whisper'], {'provider': 'openai', 'model': 'whisper-1', 'word_timestamps': True}
        )
        self.assertNotIn('allosaurus', manifest)
        metadata.assert_not_called()
        self.assertEqual(len(downloads), len(download_models.XEUS_FILES) + 1)
        self.assertTrue(all('PhoneticXeus/resolve/' in url for url in downloads))

    def test_downloader_local_includes_whisper_without_unused_allosaurus(self):
        import download_models

        models = Path(self.directory.name) / 'models-local'

        def fake_download(url, target, *args, **kwargs):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b'{}')

        fake_whisper = types.SimpleNamespace(_MODELS={'small': 'https://official.example/abc/small.pt'})
        with (
            patch.dict(os.environ, {'WHISPER_PROVIDER': 'local', 'DOWNLOAD_ALLOSAURUS': '0'}),
            patch.dict('sys.modules', {'whisper': fake_whisper}),
            patch.object(download_models, 'MODELS', models),
            patch.object(
                download_models,
                'fetch_json',
                return_value={'siblings': [{'rfilename': 'model.safetensors', 'size': 2}]},
            ),
            patch.object(download_models, 'download', side_effect=fake_download),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            download_models.main()
        manifest = json.loads((models / 'manifest.json').read_text())
        self.assertEqual(manifest['whisper']['provider'], 'local')
        self.assertTrue((models / 'whisper' / 'small.pt').exists())
        self.assertNotIn('allosaurus', manifest)


if __name__ == '__main__':
    unittest.main()
