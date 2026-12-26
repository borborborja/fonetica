"""Regression tests for the CPU workers, progress and final publication."""

import io
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import audio_tools
import compare
import job_store
from audio_tools import peaks, probe
from inference import Cancelled, Worker
from resources_cpu import Budget, cpu_count


def worker_fixture(channel, name, threads):
    """Minimal protocol peer. No recognizers, recordings or network access."""
    try:
        while True:
            command = channel.recv()
            if command == 'crash':
                return
            if command == 'block':
                time.sleep(20)
            channel.send_bytes(b'failed' if command == 'error' else b'')
    except EOFError:
        pass
    finally:
        channel.close()


class WorkerTests(unittest.TestCase):
    def make_worker(self, ttl=30):
        worker = Worker('test', 1, ttl, target=worker_fixture)
        self.addCleanup(worker.close)
        return worker

    def test_reuses_worker_then_replaces_crashed_process_without_replay(self):
        worker = self.make_worker()
        worker.run('ok', lambda: False, 10)
        original = worker.process
        worker.run('ok', lambda: False, 10)
        self.assertIs(worker.process, original)
        with self.assertRaises(RuntimeError):
            worker.run('crash', lambda: False, 10)
        self.assertIsNone(worker.process)
        worker.run('ok', lambda: False, 10)
        self.assertIsNot(worker.process, original)

    def test_cancellation_and_timeout_release_worker(self):
        worker = self.make_worker()
        with self.assertRaises(Cancelled):
            worker.run('block', lambda: True, 10)
        self.assertIsNone(worker.process)
        worker.run('ok', lambda: False, 10)
        with self.assertRaises(TimeoutError):
            worker.run('block', lambda: False, 0.05)
        self.assertIsNone(worker.process)
        checks = iter((False, True))
        with self.assertRaises(Cancelled):
            worker.run('block', lambda: next(checks), 10)
        self.assertIsNone(worker.process)

    def test_ttl_unloads_idle_worker(self):
        worker = self.make_worker(0.05)
        worker.run('ok', lambda: False, 10)
        deadline = time.monotonic() + 6
        while worker.process is not None and time.monotonic() < deadline:
            time.sleep(0.025)
        self.assertIsNone(worker.process)

    def test_serial_unloads_after_every_request(self):
        worker = self.make_worker(0)
        worker.run('ok', lambda: False, 10)
        self.assertIsNone(worker.process)


class ResourceTests(unittest.TestCase):
    def budget(
        self, cpus=12, gib=8, mode='auto', threads=0, online=False, model='small', engine='faster-whisper'
    ):
        with patch.dict(os.environ, CPU_MODE=mode, CPU_THREADS=str(threads), MODEL_KEEPALIVE_SECONDS='900'):
            return Budget(available=cpus, memory=gib * 1024**3, model=model, engine=engine, online=online)

    def test_quota_is_respected_even_if_host_has_many_processors(self):
        with (
            patch.object(Path, 'read_text', return_value='200000 100000'),
            patch.object(os, 'sched_getaffinity', return_value=set(range(48)), create=True),
        ):
            self.assertEqual(cpu_count(), 2)

    def test_auto_respects_memory_cpu_and_provider(self):
        self.assertEqual(self.budget().threads, {'phoneticxeus': 8, 'whisper': 4})
        self.assertEqual(sum(self.budget(threads=4).threads.values()), 4)
        self.assertFalse(self.budget(cpus=2).parallel)
        self.assertFalse(self.budget(threads=1, mode='parallel').parallel)
        self.assertFalse(self.budget(online=True, mode='parallel').parallel)
        for budget in (
            self.budget(gib=5),
            self.budget(mode='serial'),
            self.budget(engine='original', model='large'),
        ):
            self.assertFalse(budget.parallel)
            self.assertEqual(budget.keepalive, 0)
        with self.assertRaises(ValueError):
            self.budget(threads=-1)
        with self.assertRaises(ValueError):
            self.budget(mode='typo')


def wav(samples=b'\x11\x00' * 16000):
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16000)
        audio.writeframes(samples)
    return buf.getvalue()


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'needs FFmpeg')
class ProcessingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / 'sample.wav'
        self.source.write_bytes(wav())
        self.failed = set()
        self.barrier = threading.Barrier(2, timeout=5)
        self.engine = SimpleNamespace(budget=SimpleNamespace(parallel=True), run=self.run_model)
        for item in (
            patch.object(compare, 'RESULTS', self.root),
            patch.object(compare, 'MODELS', self.root),
            patch.object(compare, 'recognizers', return_value=self.engine),
        ):
            item.start()
            self.addCleanup(item.stop)

    def run_model(self, name, language, audio, windows, progress, output, total, cancelled):
        if self.engine.budget.parallel:
            self.barrier.wait()
        if name in self.failed:
            raise RuntimeError('fixture failure')
        job_store.save(output, {'ipa': 'p'} if name == 'phoneticxeus' else {'text': 'pa'})

    def create(self):
        record = compare.create_job(self.source)
        return record['id'], self.root / record['id'] / 'resultat.json'

    def test_final_state_only_appears_after_alignment_and_both_models(self):
        job, path = self.create()
        aligning = threading.Event()
        release = threading.Event()

        def align(*args, **kwargs):
            aligning.set()
            release.wait(5)
            return {'words': [{'id': 'w0'}]}

        with (
            patch.object(compare, 'build_reading', side_effect=align),
            ThreadPoolExecutor(max_workers=1) as pool,
        ):
            result = pool.submit(compare.run_job, job)
            try:
                self.assertTrue(aligning.wait(5))
                self.assertEqual(job_store.summary(path)['status'], 'running')
                self.assertEqual(job_store.load(path)['phase'], 'reading')
            finally:
                release.set()
            record = result.result(timeout=10)
        self.assertEqual(record['status'], 'completed')
        self.assertEqual(job_store.summary(path)['status'], 'completed')
        self.assertTrue(job_store.load(path)['reading']['words'])
        self.assertEqual(len(record['models']), 2)
        for model in record['models'].values():
            self.assertEqual(record['audio']['sha256'], model['input_sha256'])
        self.assertEqual(compare.request_cancel(job), 'completed')
        self.assertFalse((path.parent / '.cancel').exists())

    def test_cancel_before_start_never_runs_model(self):
        job, path = self.create()
        self.assertEqual(compare.request_cancel(job), 'cancelled')
        self.assertEqual(compare.run_job(job)['status'], 'cancelled')
        self.assertFalse((path.parent / 'compartit.wav').exists())
        self.assertTrue(self.source.exists())

    def test_cancel_during_final_alignment_wins_and_removes_predictions(self):
        job, path = self.create()

        def cancel(*args, **kwargs):
            self.assertEqual(compare.request_cancel(job), 'running')
            return {'words': [{'id': 'w0'}]}

        with patch.object(compare, 'build_reading', side_effect=cancel):
            result = compare.run_job(job)
        self.assertEqual(result['status'], 'cancelled')
        self.assertNotIn('reading', result)
        self.assertEqual(result['models'], {})
        self.assertFalse((path.parent / 'phoneticxeus.json').exists())
        self.assertTrue((path.parent / 'original.wav').exists())

    def test_failure_retains_the_other_result(self):
        self.failed.add('whisper')
        self.engine.budget.parallel = False
        job, _ = self.create()
        result = compare.run_job(job)
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['models']['whisper']['status'], 'failed')
        self.assertEqual(result['models']['phoneticxeus']['ipa'], 'p')
        self.failed.add('phoneticxeus')
        job, _ = self.create()
        self.assertEqual(compare.run_job(job)['status'], 'failed')

    def test_failed_alignment_keeps_both_predictions(self):
        job, _ = self.create()
        with patch.object(compare, 'build_reading', side_effect=ValueError('private sample text')):
            result = compare.run_job(job)
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(len(result['models']), 2)
        self.assertNotIn('private sample text', result['reading_error'])

    def test_silence_rejected_before_model_processing(self):
        self.source.write_bytes(wav(b'\x00\x00' * 16000))
        job, _ = self.create()
        result = compare.run_job(job)
        self.assertEqual(result['status'], 'failed')
        self.assertIn('silenci', result['error'])

    def test_webm_without_duration_can_be_measured_and_previewed(self):
        stream = self.root / 'media-recorder.webm'
        result = subprocess.run(
            ['ffmpeg', '-v', 'error', '-i', str(self.source), '-c:a', 'libopus', '-f', 'webm', 'pipe:1'],
            check=True,
            capture_output=True,
        )
        stream.write_bytes(result.stdout)
        duration = probe(stream)[0]
        self.assertAlmostEqual(duration, 1, places=1)
        self.assertGreater(len(peaks(stream, end=duration)['peaks']), 100)

    def test_waveform_read_is_bounded_even_with_bad_duration(self):
        class Bounded(io.BytesIO):
            def read(self, n):
                if n > 65536:
                    raise AssertionError('oversized waveform read')
                return super().read(n)

        samples = b'\x00\x00' * 32768 + b'\x00\x80' + b'\x00\x20'
        self.assertEqual(audio_tools._peak_series(Bounded(samples), 32769), [1.0, 0.25])
        self.assertEqual(audio_tools._peak_series(Bounded(samples), 10**12), [1.0])

    def test_stalled_decoder_is_stopped_during_waveform_read(self):
        process = subprocess.Popen(
            [sys.executable, '-c', 'import time; time.sleep(20)'],
            stdout=subprocess.PIPE,
        )
        self.addCleanup(process.kill)
        with (
            patch.object(audio_tools, 'PREVIEW_TIMEOUT', 0.15),
            patch.object(audio_tools.subprocess, 'Popen', return_value=process),
            self.assertRaises(ValueError),
        ):
            peaks(self.source, end=1)
        self.assertIsNotNone(process.poll())
        self.assertTrue(process.stdout.closed)

    def test_summary_is_disposable_and_small(self):
        job, path = self.create()
        record = job_store.load(path)
        record['models']['whisper'] = {'text': 'private session' * 10000}
        job_store.save(path, record)
        index = path.with_name('resum.json')
        self.assertLess(index.stat().st_size, 1024)
        self.assertNotIn('private session', index.read_text())
        index.write_text('broken cache')
        self.assertEqual(job_store.summary(path)['id'], job)
        job_store.save(path, record)
        record.update(status='completed')
        job_store.atomic_json(path, record)
        self.assertEqual(job_store.summary(path)['status'], 'completed')


if __name__ == '__main__':
    unittest.main()
