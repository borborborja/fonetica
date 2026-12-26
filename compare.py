"""Prepare a single WAV and pass exactly that file to both model processes."""

import argparse
import datetime as dt
import hashlib
import logging
import math
import os
import shutil
import sys
import time
import uuid
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from audio_tools import INPUT_FLAGS, inference_windows, probe, run_ffmpeg
from inference import Cancelled, recognizers
from job_store import load, record_lock, save
from orthography import build_reading
from settings import MAX_AUDIO_SECONDS, MODELS, RESULTS


def update_record(job_id, update):
    with record_lock(job_id):
        path = RESULTS / job_id / 'resultat.json'
        record = load(path)
        update(record)
        save(path, record)
        return record


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def create_job(source, metadata=None, start=0, end=None, job_id=None, source_sha256=None):
    start = float(start)
    end = None if end in (None, '') else float(end)
    if (
        not math.isfinite(start)
        or start < 0
        or (end is not None and (not math.isfinite(end) or end <= start))
    ):
        raise ValueError('Revisa l’inici i el final del fragment.')
    if end is not None and end - start > MAX_AUDIO_SECONDS:
        raise ValueError(f'Tria un fragment de {MAX_AUDIO_SECONDS} segons com a màxim.')
    job_id = job_id or dt.datetime.now().strftime('%Y%m%d-%H%M%S-') + uuid.uuid4().hex[:6]
    folder = RESULTS / job_id
    folder.mkdir(parents=True)
    original = folder / ('original' + (source.suffix.lower() or '.audio'))
    try:
        os.link(source, original)
    except OSError:
        shutil.copyfile(source, original)
    record = {
        'id': job_id,
        'owner_pid': os.getpid(),
        'created_at': dt.datetime.now(dt.timezone.utc).isoformat(),
        'name': source.name,
        'status': 'queued',
        'stage': 'En espera',
        'original_file': original.name,
        'source_sha256': source_sha256 or digest(original),
        'clip': {'start_seconds': start, 'end_seconds': end},
        'metadata': metadata or {},
        'models': {},
        'review': {
            'produced_ipa': '',
            'known_errors': '',
            'allosaurus_notes': '',
            'phoneticxeus_notes': '',
            'conclusion': '',
        },
    }
    save(folder / 'resultat.json', record)
    return record


def normalize_audio(source, target, start=0, end=None, *, checkpoint=None):
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
        raise ValueError('Cal instal·lar FFmpeg abans de començar.')
    duration, original_info = probe(source)
    if start >= duration or (end is not None and end > duration + 0.05):
        raise ValueError('L’inici o el final queden fora de l’àudio.')
    length = min(duration, end if end is not None else duration) - start
    if length > MAX_AUDIO_SECONDS + 0.01:
        raise ValueError('Tria un fragment de com a màxim 24 hores.')
    # Allow for the WAV, raw lossless frame scores and the review files.
    if shutil.disk_usage(target.parent).free < length * 260000 + 100_000_000:
        raise ValueError(
            'Falta espai al servidor per preparar aquest fragment. Tria’n un de més curt o allibera espai.'
        )
    command = ['ffmpeg', '-nostdin', '-v', 'error', '-y', *INPUT_FLAGS]
    if start:
        command += ['-ss', str(start)]
    command += [
        '-i',
        str(source),
        '-t',
        str(length),
        '-map',
        '0:a:0',
        '-vn',
        '-ac',
        '1',
        '-ar',
        '16000',
        '-c:a',
        'pcm_s16le',
        str(target),
    ]
    proc = run_ffmpeg(command, timeout=max(120, length), checkpoint=checkpoint)
    if proc.returncode:
        raise ValueError('No s’ha pogut preparar l’àudio.')
    with wave.open(str(target)) as wav:
        seconds = wav.getnframes() / wav.getframerate()
        if seconds > MAX_AUDIO_SECONDS + 0.01 or seconds < 0.1:
            raise ValueError(f'Tria un fragment d’entre 0,1 i {MAX_AUDIO_SECONDS} segons.')
        while True:
            samples = wav.readframes(65536)
            if not samples:
                raise ValueError('El fragment només conté silenci. Tria un interval on se senti la veu.')
            if samples.count(0) != len(samples):
                break
        info = {
            'sample_rate': wav.getframerate(),
            'channels': wav.getnchannels(),
            'sample_width_bytes': wav.getsampwidth(),
            'duration_seconds': seconds,
        }
    info.update(
        {
            'file': target.name,
            'sha256': digest(target),
            'processing': 'FFmpeg: first audio stream, mono, 16 kHz, PCM16; no denoising, no loudness normalization, no silence removal',
            'source_info': original_info,
        }
    )
    return info


def _now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def request_cancel(job_id):
    """Serialize a stop request with the final commit so a completed job cannot be lost."""
    path = RESULTS / job_id / 'resultat.json'
    with record_lock(job_id):
        record = load(path)
        if record['status'] in {'queued', 'running'}:
            (path.parent / '.cancel').touch()
            if record['status'] == 'queued':
                record.update(
                    status='cancelled', phase='cancelled', stage='Transcripció aturada', finished_at=_now()
                )
                save(path, record)
        return record['status']


def _run_models(folder, record, windows, cancelled):
    audio = folder / 'compartit.wav'
    language = record.get('metadata', {}).get('language', 'ca')
    engine = recognizers()

    def run(name):
        if cancelled():
            raise Cancelled()
        output = folder / (name + '.json')
        progress = folder / ('progres-' + name + '.json')
        try:
            engine.run(
                name, language, audio, folder / 'finestres.json', progress, output, len(windows), cancelled
            )
            result = load(output)
            result.update(status='completed', input_sha256=digest(audio))
            if result['input_sha256'] != record['audio']['sha256']:
                raise RuntimeError('L’àudio ha canviat durant la transcripció.')
            return result
        except Cancelled:
            raise
        except Exception as exc:
            message = (
                str(exc)
                if isinstance(exc, (RuntimeError, TimeoutError))
                else 'No s’ha pogut obtenir el resultat del model.'
            )
            save(progress, {'model': name, 'phase': 'failed', 'total': len(windows), 'completed': 0})
            return {'status': 'failed', 'error': message, 'log_file': name + '.log'}

    models = ('phoneticxeus', 'whisper')
    if engine.budget.parallel:
        with ThreadPoolExecutor(max_workers=2) as pool:
            return dict(zip(models, pool.map(run, models)))
    return {name: run(name) for name in models}


def run_job(job_id):
    folder = RESULTS / job_id
    path = folder / 'resultat.json'
    cancelled = (folder / '.cancel').exists
    start = time.monotonic()

    def checkpoint():
        if cancelled():
            raise Cancelled()

    def stage(phase, title, **fields):
        with record_lock(job_id):
            checkpoint()
            record.update(status='running', phase=phase, stage=title, **fields)
            save(path, record)

    with record_lock(job_id):
        record = load(path)
        if record['status'] == 'cancelled':
            return record
    try:
        stage('audio', 'Preparant l’àudio', owner_pid=os.getpid(), started_at=_now())
        audio = folder / 'compartit.wav'
        record['audio'] = normalize_audio(
            folder / record['original_file'],
            audio,
            record['clip']['start_seconds'],
            record['clip']['end_seconds'],
            checkpoint=checkpoint,
        )
        windows = inference_windows(audio, record['audio']['duration_seconds'], checkpoint=checkpoint)
        save(folder / 'finestres.json', windows)
        manifest_path = MODELS / 'manifest.json'
        record['model_manifest'] = load(manifest_path) if manifest_path.exists() else {}
        stage(
            'recognizing',
            'Transcrivint el fragment',
            window_count=len(windows),
            parallel=recognizers().budget.parallel,
        )
        models = _run_models(folder, record, windows, cancelled)
        successes = sum(model['status'] == 'completed' for model in models.values())
        outcome = 'partial' if successes else 'failed'
        if successes == 2:
            # Never expose "completed" until the reading and both recognizers are committed together.
            stage('reading', 'Alineant els sons i les paraules')
            try:
                record['reading'] = build_reading(
                    models['phoneticxeus'],
                    models['whisper'],
                    record.get('metadata', {}).get('language', 'ca'),
                    checkpoint=checkpoint,
                )
                if not record['reading']['words']:
                    record['notice'] = (
                        'No s’ha identificat parla en aquest fragment. Prova un altre interval.'
                    )
                outcome = 'completed'
            except Cancelled:
                raise
            except Exception as error:
                logging.getLogger(__name__).warning(
                    'No s’ha pogut generar la lectura (%s).', type(error).__name__
                )
                record['reading_error'] = (
                    'No s’han pogut alinear les paraules. Pots consultar les sortides originals.'
                )
        record.update(models=models, windows=windows)
        if models['phoneticxeus'].get('sensitivity'):
            record['sensitivity'] = models['phoneticxeus']['sensitivity']
        record.update(
            status=outcome,
            phase=outcome,
            stage='Transcripció preparada'
            if outcome == 'completed'
            else 'La transcripció ha acabat amb incidències',
        )
    except Cancelled:
        if not cancelled():
            record.update(
                status='failed',
                phase='failed',
                stage='El servidor s’ha aturat',
                error='S’ha interromput el processament. Pots tornar a transcriure el fragment.',
            )
    except Exception as exc:
        message = (
            str(exc)
            if isinstance(exc, (RuntimeError, ValueError))
            else 'No s’ha pogut preparar el fragment. Comprova el format i l’espai del servidor.'
        )
        record.update(
            status='failed', phase='failed', stage='No s’ha pogut completar la transcripció', error=message
        )
    with record_lock(job_id):
        if cancelled():
            for field in ('error', 'reading', 'reading_error', 'sensitivity', 'notice'):
                record.pop(field, None)
            record.update(models={}, status='cancelled', phase='cancelled', stage='Transcripció aturada')
            # Only discard generated files of this interrupted run. Keep the source for retry.
            for pattern in (
                '*.tmp',
                'progres-*.json',
                'phoneticxeus.json',
                'whisper.json',
                'sensibilitat.json',
                'compartit.wav',
                'finestres.json',
            ):
                for generated in folder.glob(pattern):
                    generated.unlink(missing_ok=True)
            shutil.rmtree(folder / 'sensitivity-cache', ignore_errors=True)
            record.pop('audio', None)
        record.update(finished_at=_now(), elapsed_seconds=round(time.monotonic() - start, 3))
        save(path, record)
    return record


def main():
    parser = argparse.ArgumentParser(
        description='Compara els dos models amb el mateix àudio, sense text de referència com a entrada.'
    )
    parser.add_argument('audio', type=Path)
    parser.add_argument('--start', type=float, default=0)
    parser.add_argument('--end', type=float)
    parser.add_argument('--expected', default='', help='Només per a la revisió; no es passa als models.')
    parser.add_argument('--kind', default='real', choices=['real', 'synthetic'])
    parser.add_argument('--language', default='ca', choices=['ca', 'es'])
    args = parser.parse_args()
    record = create_job(
        args.audio.resolve(),
        {'expected_text': args.expected, 'kind': args.kind, 'language': args.language},
        args.start,
        args.end,
    )
    try:
        result = run_job(record['id'])
    finally:
        recognizers().close()
    print(RESULTS / record['id'] / 'resultat.json')
    for model, value in result['models'].items():
        print(model, value.get('ipa', value.get('text', value.get('error'))))
    sys.exit(0 if result['status'] == 'completed' else 1)


if __name__ == '__main__':
    main()
