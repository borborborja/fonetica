"""Flask/Waitress interface; model inference runs in separate processes."""

import argparse
import base64
import concurrent.futures
import csv
import datetime as dt
import gzip
import hashlib
import hmac
import io
import json
import math
import os
import re
import secrets
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import urllib.parse
import uuid
import webbrowser
from functools import lru_cache
from pathlib import Path

from flask import (
    Flask,
    Response,
    current_app,
    g,
    redirect,
    render_template_string,
    request,
    send_file,
    session,
)

from audio_tools import audio_mime, peaks, playback_wav, probe
from compare import create_job, request_cancel, run_job
from deployment import (
    SessionStore,
    canonical_origin,
    owner_digest,
    password_fingerprint,
    secret_key,
)
from download_models import xeus_installed
from inference import recognizers
from job_store import ACTIVE, load, record_lock, save
from job_store import summary as job_summary
from model_catalog import local_whisper_ready, whisper_engine
from model_setup import ModelSetup
from online_whisper import OnlineWhisperError, online_configuration, whisper_provider
from orthography import build_reading
from sensitivity import PROFILES, load_data
from sensitivity import summary as sensitivity_summary
from sensitivity_workflow import prepare_sensitivity
from settings import (
    APP_MODE,
    APP_VERSION,
    DATA,
    MAX_AUDIO_SECONDS,
    MAX_UPLOAD_BYTES,
    MODELS,
    RESULTS,
    ROOT,
    SOURCES,
    WHISPER_MODEL,
)
from tool_results import FINISHED, job_status, page_options, result_page

POOL = concurrent.futures.ThreadPoolExecutor(max_workers=1)
JOB_ID = re.compile(r'^[0-9]{8}-[0-9]{6}-[a-f0-9]{6}$')
REVIEW_KEYS = ['produced_ipa', 'known_errors', 'allosaurus_notes', 'phoneticxeus_notes', 'conclusion']
ADMISSION = threading.RLock()
UPLOADS = threading.BoundedSemaphore(2)
PREVIEWS = threading.BoundedSemaphore(2)
PENDING = {}
PENDING_LOCK = threading.RLock()

ASSETS = {
    '/': ('index.html', 'text/html; charset=utf-8'),
    '/favicon.svg': ('favicon.svg', 'image/svg+xml'),
    '/style.css': ('style.css', 'text/css; charset=utf-8'),
    '/ASSISTENTS.md': ('ASSISTENTS.md', 'text/plain; charset=utf-8'),
    **{
        '/' + filename: (filename, 'application/javascript; charset=utf-8')
        for filename in (
            'app.js',
            'webmcp.js',
            'player.js',
            'recorder.js',
            'app-state.js',
            'reading.js',
            'waveform.js',
            'sensitivity.js',
        )
    },
}


@lru_cache(maxsize=24)
def asset_bytes(path, modified, compressed):
    """Cache only the bundled UI. The file timestamp invalidates development edits."""
    data = path.read_bytes()
    if compressed:
        data = gzip.compress(data, compresslevel=6, mtime=0)
    return data, hashlib.sha256(data).hexdigest()


def frontend(path):
    filename, content_type = ASSETS[path]
    target = ROOT / filename
    compressed = request.accept_encodings['gzip'] > 0
    data, etag = asset_bytes(target, target.stat().st_mtime_ns, compressed)
    response = Response(data, content_type=content_type)
    response.vary.add('Accept-Encoding')
    if compressed:
        response.headers['Content-Encoding'] = 'gzip'
    if path != '/':
        response.set_etag(etag)
        response.make_conditional(request)
    return response


def queue_full():
    # Cancelled futures may remain in ThreadPoolExecutor's internal queue
    # until its worker becomes free. They no longer consume admission slots.
    with PENDING_LOCK:
        return sum(not task.running() and not task.done() for task in PENDING.values()) >= 4


def job_progress(folder, record):
    """Report each real stage separately. Starting a window never completes it."""
    if record.get('status') not in ACTIVE:
        return {}
    if (folder / '.cancel').exists():
        return {'cancelling': True, 'stage': 'Aturant la transcripció'}
    if record['status'] == 'queued':
        with PENDING_LOCK:
            ids = list(PENDING)
        return {'jobs_ahead': ids.index(record['id']) if record['id'] in ids else 0}
    workers = {}
    for model in ('phoneticxeus', 'whisper'):
        try:
            workers[model] = load(folder / ('progres-' + model + '.json'))
        except (OSError, ValueError):
            continue
    return {'workers': workers}


def public_history(record):
    keys = (
        'id',
        'name',
        'status',
        'stage',
        'created_at',
        'clip',
        'duration_seconds',
        'elapsed_seconds',
        'started_at',
        'phase',
        'window_count',
        'parallel',
    )
    view = {key: record[key] for key in keys if key in record}
    view['metadata'] = {
        key: value
        for key, value in record.get('metadata', {}).items()
        if key in ('language', 'kind', 'source_id', 'submission_id')
    }
    return view


def stt_ready():
    if whisper_provider() == 'openai':
        try:
            online_configuration()
            return True
        except OnlineWhisperError:
            return False
    return local_whisper_ready(MODELS, WHISPER_MODEL)


def processing_readiness():
    missing = []
    if current_app and current_app.config['MODEL_SETUP'].pending:
        return {'missing_models': [], **current_app.config['MODEL_SETUP'].status(), 'ready': False}
    if not xeus_installed(MODELS):
        missing.append('PhoneticXeus')
    if whisper_provider() == 'local' and not stt_ready():
        missing.append('Whisper local (' + WHISPER_MODEL + ')')
    if missing:
        return {
            'ready': False,
            'missing_models': missing,
            'ready_reason': 'Falten models al servidor: '
            + ', '.join(missing)
            + '. Cal acabar de preparar-los abans de processar.',
        }
    if not stt_ready():
        return {
            'ready': False,
            'missing_models': [],
            'ready_reason': 'Cal revisar la configuració del STT en línia al servidor.',
        }
    return {'ready': True, 'missing_models': [], 'ready_reason': ''}


def store():
    return current_app.config['SESSION_STORE']


def csv_cells(values):
    """Keep written corrections as text when opening CSV files in a spreadsheet."""
    for cell in values:
        if isinstance(cell, str) and (
            cell.startswith(('\t', '\r', '\n')) or cell.lstrip().startswith(('=', '+', '-', '@'))
        ):
            yield "'" + cell
        else:
            yield cell


def word_view(word):
    # Keep one boundary per word for the interactive AFI. Timing ranges on
    # their own can overlap, especially around omissions and punctuation.
    units = [{k: v for k, v in unit.items() if k not in ('events', 'canonical')} for unit in word['units']]
    last = next(
        (
            event.get('token_index')
            for unit in reversed(word['units'])
            for event in reversed(unit.get('events', []))
        ),
        None,
    )
    return dict(word, units=units, last_token=last)


def presentation(record):
    """Keep large raw predictions in the export, out of the interactive browser."""
    result = {
        key: value
        for key, value in record.items()
        if key not in ['model_manifest', 'models', 'reading', 'windows']
    }
    result['models'] = {
        name: {
            key: value
            for key, value in model.items()
            if key in ['status', 'text', 'ipa', 'words', 'error', 'inference_seconds']
        }
        for name, model in record.get('models', {}).items()
    }
    if record.get('reading'):
        reading = record['reading']
        result['reading'] = {key: value for key, value in reading.items() if key != 'words'}
        result['reading']['words'] = [word_view(word) for word in reading['words']]
    if record.get('status') in ACTIVE:
        result.update(job_progress(RESULTS / record['id'], record))
    result['sensitivity'] = sensitivity_summary(RESULTS / record['id'], record)
    if result['sensitivity'].get('status') in ['queued', 'running']:
        path = RESULTS / record['id'] / 'progres-sensibilitat.json'
        if path.exists():
            result['sensitivity']['progress'] = load(path)
    return result


class Handler:
    def enqueue(self, function, job_id):
        policy = store()
        owner = g.owner
        policy.acquire(owner)
        try:
            future = POOL.submit(function, job_id)
        except BaseException:
            policy.release(owner)
            raise
        with PENDING_LOCK:
            PENDING[job_id] = future

        def completed(result):
            with PENDING_LOCK:
                PENDING.pop(job_id, None)
            try:
                if not result.cancelled() and result.exception() is not None:
                    with record_lock(job_id):
                        path = RESULTS / job_id / 'resultat.json'
                        record = load(path)
                        if record.get('status') in ACTIVE:
                            record.update(
                                status='failed',
                                phase='failed',
                                stage='Transcripció interrompuda',
                                error='No s’ha pogut desar la transcripció. Comprova l’espai del servidor.',
                            )
                            save(path, record)
            finally:
                with policy.lock:
                    try:
                        policy.touch(owner)
                    finally:
                        policy.release(owner)

        future.add_done_callback(completed)
        return future

    @property
    def path(self):
        return request.full_path

    @property
    def headers(self):
        return request.headers

    @property
    def rfile(self):
        return request.stream

    def reply(self, data, content_type='application/json; charset=utf-8', status=200):
        if not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
        return Response(data, status=status, content_type=content_type)

    def fail(self, message, status=400):
        return self.reply({'error': message}, status=status)

    def parsed_path(self):
        parsed = urllib.parse.urlsplit(self.path)
        return parsed.path, urllib.parse.parse_qs(parsed.query)

    def source(self, source_id):
        if not re.fullmatch(r'[a-f0-9]{32}', source_id):
            raise ValueError('Àudio no vàlid.')
        folder = SOURCES / source_id
        if not store().owns(folder, g.owner):
            raise ValueError('No s’ha trobat aquest àudio.')
        return folder, load(folder / 'source.json')

    def register_source(self, path, name, folder=None, sha256=None, example_text=None):
        if folder is None:
            folder = SOURCES / uuid.uuid4().hex
            folder.mkdir(parents=True)
            target = folder / ('original' + path.suffix)
            try:
                os.link(path, target)
            except OSError:
                shutil.copyfile(path, target)
        else:
            target = path
        store().claim(folder, g.owner)
        duration, info = probe(target)
        view = peaks(target, end=duration)
        record = {
            'id': folder.name,
            'name': name,
            'file': target.name,
            'duration': duration,
            'info': info,
            'waveform': view,
            'bytes': target.stat().st_size,
            'audio_url': '/api/sources/' + folder.name + '/audio',
        }
        if sha256:
            record['sha256'] = sha256
        if example_text:
            record.update(kind='synthetic', example_text=example_text)
        save(folder / 'source.json', record)
        return record

    def media(self, path, mimetype='audio/wav'):
        return send_file(path, mimetype=mimetype, conditional=True, etag=False, max_age=0)

    def job_folder(self, job_id):
        if not JOB_ID.fullmatch(job_id):
            raise ValueError('Identificador de prova incorrecte.')
        folder = RESULTS / job_id
        if not (folder / 'resultat.json').exists():
            raise ValueError('No s’ha trobat aquesta prova.')
        if not store().owns(folder, g.owner):
            raise ValueError('No s’ha trobat aquesta prova.')
        return folder

    def do_GET(self):
        path, query = self.parsed_path()
        try:
            if path in ASSETS:
                return frontend(path)
            if path == '/api/status':
                return self.reply(
                    {
                        'service': 'prova-fonetica',
                        'version': 6,
                        'app_version': APP_VERSION,
                        'mcp_enabled': current_app.config['MCP_ENABLED'],
                        'assistant_protocol': 1 if current_app.config['MCP_ENABLED'] else None,
                        'whisper_engine': whisper_engine() if whisper_provider() == 'local' else 'openai',
                        'whisper_model': WHISPER_MODEL if whisper_provider() == 'local' else 'whisper-1',
                        'sample_available': bool(shutil.which('espeak-ng')),
                        **processing_readiness(),
                        'max_upload_bytes': MAX_UPLOAD_BYTES,
                        'storage_mode': store().mode,
                        'expires_after_seconds': store().ttl if store().mode == 'ephemeral' else None,
                        'whisper_provider': whisper_provider(),
                    }
                )
            source_match = re.fullmatch(r'/api/sources/([a-f0-9]{32})(?:/(audio|preview|waveform))?', path)
            if source_match:
                folder, record = self.source(source_match[1])
                if source_match[2] == 'audio':
                    return self.media(folder / record['file'], audio_mime(record.get('info', {})))
                if source_match[2] == 'preview':
                    if record['duration'] > MAX_AUDIO_SECONDS:
                        return self.fail('La previsualització admet fins a 24 hores.', 413)
                    preview = folder / 'preview.wav'
                    with record_lock('source-' + source_match[1]):
                        if not preview.is_file():
                            if not PREVIEWS.acquire(blocking=False):
                                return self.fail('Hi ha dues previsualitzacions en curs.', 429)
                            try:
                                playback_wav(folder / record['file'], preview, record['duration'])
                            finally:
                                PREVIEWS.release()
                    return self.media(preview)
                if source_match[2] == 'waveform':
                    start = float(query.get('start', [0])[0])
                    end = min(record['duration'], float(query.get('end', [record['duration']])[0]))
                    if not PREVIEWS.acquire(blocking=False):
                        return self.fail('Hi ha dues previsualitzacions en curs.', 429)
                    try:
                        return self.reply(peaks(folder / record['file'], start, end))
                    finally:
                        PREVIEWS.release()
                return self.reply(record)
            if path == '/api/jobs':
                token = request.args.get('submission_id')
                if token is not None and not re.fullmatch(r'[a-f0-9]{32}', token):
                    return self.fail('Identificador d’enviament no vàlid.')
                records = []
                for record_path in sorted(RESULTS.glob('*/resultat.json'), reverse=True):
                    if not store().owns(record_path.parent, g.owner):
                        continue
                    try:
                        summary = job_summary(record_path)
                        if token is None:
                            records.append(public_history(summary))
                        elif summary.get('metadata', {}).get('submission_id') == token:
                            return self.reply([{'id': summary['id'], 'metadata': {'submission_id': token}}])
                    except (ValueError, KeyError, TypeError, OSError):
                        # One interrupted/corrupt session must not hide the rest.
                        continue
                return self.reply(records)
            match = re.fullmatch(
                r'/api/jobs/([^/]+)(?:/(audio|export|csv|reading-csv|sensitivity-csv|alternatives|progress|transcript))?',
                path,
            )
            if match:
                folder = self.job_folder(match[1])
                if match[2] == 'audio':
                    audio = folder / 'compartit.wav'
                    if not audio.exists():
                        return self.fail('L’àudio encara no està preparat.', 404)
                    return self.media(audio)
                if match[2] == 'progress':
                    record = public_history(job_summary(folder / 'resultat.json'))
                    return self.reply({**record, **job_progress(folder, record)})
                if match[2] == 'transcript':
                    try:
                        offset, limit, detail = page_options(request.args.to_dict(flat=False))
                    except ValueError as error:
                        return self.fail(str(error))
                    path = folder / 'resultat.json'
                    summary = job_summary(path)
                    if detail == 'status' or summary['status'] not in FINISHED:
                        return self.reply(job_status(summary, job_progress(folder, summary)))
                    return self.reply(result_page(path, offset, limit, detail))
                record = load(folder / 'resultat.json')
                if match[2] == 'export':
                    data = load_data(folder, record)
                    if data:
                        return self.reply(dict(record, sensitivity_data=data))
                    return self.reply(record)
                if match[2] in ['alternatives', 'sensitivity-csv']:
                    data = load_data(folder, record)
                    if not data:
                        return self.fail('Primer cal preparar els perfils d’aquesta sessió.', 409)
                    if match[2] == 'alternatives':
                        profile = query.get('profile', ['standard'])[0]
                        event_id = query.get('event', [''])[0]
                        if profile not in PROFILES:
                            return self.fail('Perfil no vàlid.')
                        event = next(
                            (e for e in data['profiles'][profile]['events'] if e['id'] == event_id), None
                        )
                        if not event:
                            return self.fail('No s’ha trobat aquest so.', 404)
                        reference = next(
                            (
                                e
                                for e in data['profiles']['standard']['events']
                                if e['id'] == event.get('reference_event_id')
                            ),
                            None,
                        )
                        return self.reply(
                            {
                                'profile': profile,
                                'profile_label': PROFILES[profile]['label'],
                                'event': event,
                                'reference': reference,
                                'score_note': data['score_note'],
                            }
                        )
                    buf = io.StringIO()
                    writer = csv.writer(buf)
                    writer.writerow(
                        [
                            'perfil',
                            'AFI',
                            'inici_aproximat',
                            'final_aproximat',
                            'canvi',
                            'emissio_original',
                            'alternativa_1',
                            'puntuacio_1',
                            'alternativa_2',
                            'puntuacio_2',
                            'alternativa_3',
                            'puntuacio_3',
                            'biaix_blank',
                        ]
                    )
                    for profile in data['profiles'].values():
                        for event in profile['events']:
                            alternatives = event['alternatives']
                            cells = []
                            for i in range(3):
                                cells.extend(
                                    [alternatives[i]['phone'], alternatives[i]['score']]
                                    if i < len(alternatives)
                                    else ['', '']
                                )
                            writer.writerow(
                                [
                                    profile['label'],
                                    event['phone'],
                                    event['start'],
                                    event['end'],
                                    event['change'],
                                    event.get('reference_event_id'),
                                    *cells,
                                    profile['blank_bias'],
                                ]
                            )
                        for removed in profile['removed']:
                            writer.writerow(
                                [
                                    profile['label'],
                                    removed['phone'],
                                    removed['anchor_seconds'],
                                    removed['anchor_seconds'],
                                    'omitted',
                                    removed['id'],
                                    '',
                                    '',
                                    '',
                                    '',
                                    '',
                                    '',
                                    profile['blank_bias'],
                                ]
                            )
                    return self.reply(('\ufeff' + buf.getvalue()).encode(), 'text/csv; charset=utf-8')
                if match[2] == 'reading-csv':
                    buf = io.StringIO()
                    writer = csv.writer(buf)
                    writer.writerow(
                        [
                            'paraula_STT',
                            'AFI',
                            'grafia_automatica',
                            'grafia_revisada',
                            'perdua_heuristica',
                            'marcada',
                            'exigencia',
                            'inici_aproximat',
                            'final_aproximat',
                        ]
                    )
                    view = record.get('reading_view', {})
                    strictness = view.get('strictness', 60)
                    overrides = view.get('overrides', {})
                    for word in record.get('reading', {}).get('words', []):
                        for unit in word['units']:
                            loss = unit['loss']
                            writer.writerow(
                                csv_cells(
                                    [
                                        word['reference'],
                                        unit['ipa'],
                                        unit['text'],
                                        overrides.get(unit['id'], unit['text']),
                                        loss,
                                        loss > 0 and round(loss * 1000) >= (100 - strictness) * 10,
                                        strictness,
                                        word['start'],
                                        word['end'],
                                    ]
                                )
                            )
                    return self.reply(('\ufeff' + buf.getvalue()).encode(), 'text/csv; charset=utf-8')
                if match[2] == 'csv':
                    buf = io.StringIO()
                    writer = csv.writer(buf)
                    writer.writerow(
                        [
                            'prova',
                            'model',
                            'AFI_model',
                            'estat',
                            'text_esperat',
                            'AFI_revisat',
                            'errors_observats',
                            'notes_model',
                            'conclusio',
                        ]
                    )
                    for name in record.get('models', {}):
                        model = record.get('models', {}).get(name, {})
                        review = record.get('review', {})
                        writer.writerow(
                            csv_cells(
                                [
                                    record['id'],
                                    name,
                                    model.get('ipa', ''),
                                    model.get('status', ''),
                                    record.get('metadata', {}).get('expected_text', ''),
                                    review.get('produced_ipa', ''),
                                    review.get('known_errors', ''),
                                    review.get(name + '_notes', ''),
                                    review.get('conclusion', ''),
                                ]
                            )
                        )
                    return self.reply(('\ufeff' + buf.getvalue()).encode(), 'text/csv; charset=utf-8')
                return self.reply(presentation(record))
            return self.fail('No s’ha trobat la pàgina.', 404)
        except (OSError, subprocess.TimeoutExpired):
            return self.fail(
                'No s’ha pogut recuperar el fitxer. Comprova que la sessió segueixi activa.', 404
            )
        except (ValueError, TypeError) as error:
            return self.fail(str(error), 404)

    def do_POST(self):
        # Admission checks and enqueueing must be atomic across request threads.
        path = self.parsed_path()[0]
        match = re.match(r'/api/jobs/([0-9]{8}-[0-9]{6}-[a-f0-9]{6})(?:/|$)', path)

        def handle():
            if match:
                with record_lock(match[1]):
                    return self.handle_post()
            return self.handle_post()

        if path == '/api/jobs' or path.endswith('/enrich') or path.endswith('/prepare-sensitivity'):
            with ADMISSION:
                try:
                    store().check_queue(g.owner)
                except ValueError as error:
                    return self.fail(str(error), 429)
                return handle()
        return handle()

    def handle_post(self):
        path, query = self.parsed_path()
        try:
            if self.headers.get('X-Prova-Local') != '1':
                return self.fail('Petició local no vàlida.', 403)
            length = int(self.headers.get('Content-Length', '0'))
            if path == '/api/sources':
                if length <= 0 or length > MAX_UPLOAD_BYTES:
                    return self.fail('L’àudio ha de tenir com a màxim 1 GB.', 413)
                SOURCES.mkdir(parents=True, exist_ok=True)
                if shutil.disk_usage(SOURCES).free < length + 250_000_000:
                    return self.fail('Falta espai al servidor per carregar aquest àudio.', 413)
                name = Path(query.get('name', ['audio'])[0]).name[:200]
                if not UPLOADS.acquire(blocking=False):
                    return self.fail(
                        'Ja hi ha dues càrregues d’àudio en curs. Torna-ho a provar en uns instants.', 429
                    )
                try:
                    store().reserve_upload(g.owner, length)
                except BaseException:
                    UPLOADS.release()
                    raise
                folder = SOURCES / uuid.uuid4().hex
                suffix = Path(name).suffix.lower()
                target = folder / (
                    'original' + (suffix if re.fullmatch(r'\.[a-z0-9]{1,10}', suffix) else '.audio')
                )
                fingerprint = hashlib.sha256()
                try:
                    folder.mkdir()
                    store().claim(folder, g.owner)
                    (folder / '.uploading').touch()
                    with target.open('wb') as stream:
                        left = length
                        while left:
                            block = self.rfile.read(min(left, 1024 * 1024))
                            if not block:
                                raise ValueError('La càrrega s’ha interromput.')
                            stream.write(block)
                            fingerprint.update(block)
                            left -= len(block)
                    return self.reply(
                        self.register_source(target, name, folder, sha256=fingerprint.hexdigest()), status=201
                    )
                except Exception:
                    if folder.exists():
                        shutil.rmtree(folder)
                    raise
                finally:
                    (folder / '.uploading').unlink(missing_ok=True)
                    store().release_upload(g.owner, length)
                    UPLOADS.release()
            if length <= 0 or length > 36 * 1024 * 1024:
                return self.fail('La petició és massa gran.', 413)
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                return self.fail('La petició no és vàlida.')
            if path == '/api/sources/sample':
                language = data.get('language', 'ca')
                if language not in ('ca', 'es') or not shutil.which('espeak-ng'):
                    return self.fail('No hi ha cap exemple disponible.', 404)
                phrase = (
                    'La Maria té una casa. La casa és a la muntanya.'
                    if language == 'ca'
                    else 'Buenos días. Hoy hace mucho sol. Vamos a pasear por el bosque.'
                )
                if not UPLOADS.acquire(blocking=False):
                    return self.fail('Hi ha dues càrregues en curs. Torna-ho a provar en uns instants.', 429)
                folder = SOURCES / uuid.uuid4().hex
                try:
                    folder.mkdir()
                    store().claim(folder, g.owner)
                    target = folder / 'original.wav'
                    proc = subprocess.run(
                        ['espeak-ng', '-v', language, '-s', '145', '-w', str(target), phrase],
                        timeout=10,
                        capture_output=True,
                    )
                    if proc.returncode:
                        raise ValueError('No s’ha pogut preparar la mostra de veu.')
                    store().check_upload(g.owner, 0)
                    name = 'Exemple en ' + ('català' if language == 'ca' else 'castellà') + '.wav'
                    return self.reply(
                        self.register_source(target, name, folder, example_text=phrase), status=201
                    )
                except Exception:
                    shutil.rmtree(folder, ignore_errors=True)
                    raise
                finally:
                    UPLOADS.release()
            match = re.fullmatch(r'/api/jobs/([^/]+)/cancel', path)
            if match:
                self.job_folder(match[1])
                state = request_cancel(match[1])
                if state == 'cancelled':
                    with PENDING_LOCK:
                        future = PENDING.get(match[1])
                    if future:
                        future.cancel()
                return self.reply({'status': state}, status=202 if state == 'running' else 200)
            match = re.fullmatch(r'/api/jobs/([^/]+)/(prepare-sensitivity|sensitivity-view)', path)
            if match:
                folder = self.job_folder(match[1])
                record = load(folder / 'resultat.json')
                if record['status'] not in ['completed', 'partial', 'failed']:
                    return self.fail('Espera que acabi la transcripció.', 409)
                if match[2] == 'sensitivity-view':
                    if not load_data(folder, record):
                        return self.fail('Primer cal preparar els perfils.', 409)
                    profile = data.get('profile', 'standard')
                    compare = data.get('compare_original', True)
                    if (
                        not isinstance(profile, str)
                        or profile not in PROFILES
                        or not isinstance(compare, bool)
                    ):
                        return self.fail('Configuració de sensibilitat no vàlida.')
                    record['sensitivity_view'] = {'profile': profile, 'compare_original': compare}
                    save(folder / 'resultat.json', record)
                    return self.reply({'saved': True, 'sensitivity_view': record['sensitivity_view']})
                if load_data(folder, record):
                    return self.reply(presentation(record))
                if record.get('models', {}).get('phoneticxeus', {}).get('status') != 'completed':
                    return self.fail('Cal una transcripció fonètica original abans de preparar els perfils.')
                if record.get('sensitivity_preparation', {}).get('status') in ['queued', 'running']:
                    return self.reply(presentation(record), status=202)
                if queue_full():
                    return self.fail('Espera que acabin les tasques en curs.', 429)
                record['sensitivity_preparation'] = {
                    'status': 'queued',
                    'stage': 'En espera per preparar les puntuacions',
                    'owner_pid': os.getpid(),
                }
                save(folder / 'resultat.json', record)
                self.enqueue(prepare_sensitivity, record['id'])
                return self.reply(presentation(record), status=202)
            match = re.fullmatch(r'/api/sources/from-job/([^/]+)', path)
            if match:
                folder = self.job_folder(match[1])
                record = load(folder / 'resultat.json')
                source_id = record.get('metadata', {}).get('source_id')
                if source_id:
                    return self.reply(self.source(source_id)[1])
                source = self.register_source(folder / 'compartit.wav', record['name'])
                return self.reply(source, status=201)
            if path == '/api/jobs':
                if 'X-Fonetica-MCP' in self.headers and whisper_provider() != 'local':
                    return self.fail('La transcripció demanada requereix Whisper local.', 409)
                readiness = processing_readiness()
                if not readiness['ready']:
                    return self.fail(readiness['ready_reason'], 503)
                if queue_full():
                    return self.fail('Ja hi ha diverses proves en espera. Espera que acabin.', 429)
                language = data.get('language', 'ca')
                if language not in ['ca', 'es']:
                    return self.fail('Tria català o castellà.')
                metadata = {
                    'expected_text': str(data.get('expected_text', ''))[:10000],
                    'observed_errors': str(data.get('observed_errors', ''))[:10000],
                    'kind': 'synthetic' if data.get('kind') == 'synthetic' else 'real',
                    'language': language,
                }
                if 'submission_id' in data:
                    token = data['submission_id']
                    if not isinstance(token, str) or not re.fullmatch(r'[a-f0-9]{32}', token):
                        return self.fail('Identificador d’enviament no vàlid.')
                    metadata['submission_id'] = token
                if data.get('source_id'):
                    folder, source = self.source(data['source_id'])
                    metadata['source_id'] = source['id']
                    start = float(data.get('start', 0))
                    end = source['duration'] if data.get('end') in (None, '') else float(data['end'])
                    if (
                        not all(map(math.isfinite, (start, end)))
                        or start < 0
                        or end > source['duration'] + 0.05
                        or min(end, source['duration']) - start < 0.099999
                    ):
                        return self.fail('Tria almenys 0,1 segons dins de l’enregistrament.')
                    if source.get('kind') == 'synthetic':
                        metadata['kind'] = 'synthetic'
                        # For comparison in the UI only. Neither model receives this text.
                        metadata['example_text'] = source.get('example_text', '')
                    record = create_job(
                        folder / source['file'],
                        metadata,
                        start,
                        min(end, source['duration']),
                        source_sha256=source.get('sha256'),
                    )
                    store().claim(RESULTS / record['id'], g.owner)
                    record['name'] = source['name']
                    save(RESULTS / record['id'] / 'resultat.json', record)
                    self.enqueue(run_job, record['id'])
                    return self.reply(record, status=202)
                if store().mode != 'local':
                    return self.fail('Carrega primer l’àudio amb el selector de fitxers.')
                name = Path(str(data.get('name', 'audio.wav'))).name[:200]
                raw = base64.b64decode(data['audio'], validate=True)
                if not raw or len(raw) > 25 * 1024 * 1024:
                    return self.fail('Fes servir la càrrega d’àudios per a fitxers grans.')
                with tempfile.TemporaryDirectory() as temp:
                    source = Path(temp) / name
                    source.write_bytes(raw)
                    record = create_job(source, metadata, data.get('start', 0), data.get('end'))
                    store().claim(RESULTS / record['id'], g.owner)
                self.enqueue(run_job, record['id'])
                return self.reply(record, status=202)
            match = re.fullmatch(r'/api/jobs/([^/]+)/enrich', path)
            if match:
                readiness = processing_readiness()
                if not readiness['ready']:
                    return self.fail(readiness['ready_reason'], 503)
                if queue_full():
                    return self.fail('Espera que acabin les proves en curs.', 429)
                folder = self.job_folder(match[1])
                old = load(folder / 'resultat.json')
                metadata = dict(old.get('metadata', {}))
                metadata['language'] = data.get('language', metadata.get('language', 'ca'))
                metadata.pop('submission_id', None)
                if metadata['language'] not in ['ca', 'es']:
                    return self.fail('Tria català o castellà.')
                record = create_job(
                    folder / old['original_file'],
                    metadata,
                    old['clip']['start_seconds'],
                    old['clip']['end_seconds'],
                )
                store().claim(RESULTS / record['id'], g.owner)
                record.update(name=old['name'], derived_from=old['id'])
                save(RESULTS / record['id'] / 'resultat.json', record)
                self.enqueue(run_job, record['id'])
                return self.reply(record, status=202)
            match = re.fullmatch(r'/api/jobs/([^/]+)/reading', path)
            if match:
                folder = self.job_folder(match[1])
                record_path = folder / 'resultat.json'
                record = load(record_path)
                if record['status'] not in ['completed', 'partial', 'failed']:
                    return self.fail('Espera que acabi la transcripció.')
                language = data.get('language', record.get('reading', {}).get('language', 'ca'))
                if language not in ['ca', 'es']:
                    return self.fail('Tria català o castellà.')
                strictness = data.get('strictness', 60)
                if (
                    isinstance(strictness, bool)
                    or not isinstance(strictness, (int, float))
                    or not 0 <= strictness <= 100
                ):
                    return self.fail('Exigència no vàlida.')
                if not record.get('reading') or record['reading']['language'] != language:
                    record['reading'] = build_reading(
                        record['models'].get('phoneticxeus', {}),
                        record['models'].get('whisper', {}),
                        language,
                    )
                    # Grapheme identifiers are language-specific; do not reuse edits.
                    record['reading_view'] = {}
                known_ids = {u['id'] for w in record['reading']['words'] for u in w['units']}
                overrides = data.get('overrides', {})
                if not isinstance(overrides, dict) or any(
                    k not in known_ids or not isinstance(v, str) or len(v) > 300 for k, v in overrides.items()
                ):
                    return self.fail('Correccions no vàlides.')
                record['reading_view'] = {
                    'strictness': strictness,
                    'overrides': overrides,
                    'language': language,
                }
                if 'reviewed' in data:
                    reviewed = data['reviewed']
                    word_ids = {word['id'] for word in record['reading']['words']}
                    if not isinstance(reviewed, list) or not all(
                        isinstance(item, str) and item in word_ids for item in reviewed
                    ):
                        return self.fail('La selecció de frases revisades no és vàlida.')
                    record['reading_view']['reviewed'] = list(dict.fromkeys(reviewed))
                save(record_path, record)
                if self.headers.get('Prefer') == 'return=minimal':
                    return self.reply({'saved': True})
                return self.reply(presentation(record))
            match = re.fullmatch(r'/api/jobs/([^/]+)/review', path)
            if match:
                folder = self.job_folder(match[1])
                record_path = folder / 'resultat.json'
                record = load(record_path)
                if record['status'] not in ['completed', 'partial', 'failed']:
                    return self.fail('Espera que acabi la transcripció per desar la revisió.')
                previous = record.get('review', {})
                record['review'] = {k: str(data.get(k, previous.get(k, '')))[:20000] for k in REVIEW_KEYS}
                save(record_path, record)
                return self.reply(record)
            return self.fail('No s’ha trobat aquesta acció.', 404)
        except (OSError, subprocess.TimeoutExpired):
            return self.fail(
                'No s’ha pogut llegir o desar el fitxer. Comprova el format i l’espai del servidor.', 503
            )
        except (KeyError, TypeError, OverflowError):
            return self.fail('Revisa les dades de la petició.')
        except ValueError as error:
            return self.fail(str(error))


def recover_jobs(mode):
    # A previous interrupted process must not appear to be still transcribing.
    for record_path in RESULTS.glob('*/resultat.json'):
        try:
            index = job_summary(record_path)
            if (
                index.get('status') not in ACTIVE
                and index.get('sensitivity_preparation', {}).get('status') not in ACTIVE
            ):
                continue
            record = load(record_path)
        except (OSError, ValueError, TypeError, KeyError):
            continue
        if record['status'] in ['queued', 'running']:
            try:
                pid = int(record.get('owner_pid', 0))
                if mode == 'local' and pid > 0:
                    os.kill(pid, 0)
                    continue
            except (ProcessLookupError, ValueError):
                pass
            record.update(
                status='failed',
                phase='failed',
                stage='Transcripció interrompuda',
                error='El servidor s’ha reiniciat. Pots tornar a transcriure el fragment.',
            )
            save(record_path, record)
        preparation = record.get('sensitivity_preparation', {})
        if preparation.get('status') in ['queued', 'running']:
            try:
                pid = int(preparation.get('owner_pid', 0))
                if mode == 'local' and pid > 0:
                    os.kill(pid, 0)
                    continue
            except (ProcessLookupError, ValueError):
                pass
            record['sensitivity_preparation'] = {
                'status': 'failed',
                'error': 'La preparació es va interrompre. Pots tornar-la a iniciar.',
            }
            save(record_path, record)


def create_app(config=None):
    app = Flask(__name__, static_folder=None)
    mode = APP_MODE
    app.config.update(
        SECRET_KEY=secret_key(mode),
        MCP_ENABLED=os.getenv('MCP_ENABLED', '1').strip().lower() in {'1', 'true', 'yes', 'on'},
        SESSION_COOKIE_NAME='fonetica_session',
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE='Strict',
        PERMANENT_SESSION_LIFETIME=dt.timedelta(hours=8),
        MAX_CONTENT_LENGTH=MAX_UPLOAD_BYTES,
    )
    if config:
        app.config.update(config)
    mode = app.config.get('STORAGE_MODE', mode)
    public_url = os.environ.get('PUBLIC_URL', '').strip()
    origin = canonical_origin(public_url) if public_url else None
    if mode != 'local' and not origin:
        raise ValueError('Configura PUBLIC_URL amb l’adreça pública de l’aplicació.')
    app.config['PUBLIC_ORIGIN'] = origin
    app.config['SESSION_COOKIE_SECURE'] = bool(origin and origin.startswith('https://'))
    username = os.environ.get('APP_USERNAME', '').strip()
    password = os.environ.get('APP_PASSWORD', '')
    if mode == 'persistent' and (not username or len(password) < 12 or password.startswith('<')):
        raise ValueError(
            'El mode persistent necessita APP_USERNAME i APP_PASSWORD (12 caràcters com a mínim).'
        )
    if mode == 'persistent' and (
        not os.environ.get('APP_SECRET_KEY')
        or len(os.environ['APP_SECRET_KEY']) < 32
        or os.environ['APP_SECRET_KEY'].startswith('<')
    ):
        raise ValueError(
            'El mode persistent necessita una APP_SECRET_KEY aleatòria de 32 caràcters com a mínim.'
        )
    fingerprint = password_fingerprint(app.config['SECRET_KEY'], username, password)
    whisper_provider()  # Fail fast for a misspelled provider; never silently switch.
    if whisper_provider() == 'openai':
        online_configuration()
    policy = app.config.get('SESSION_STORE') or SessionStore(
        mode, DATA, RESULTS, SOURCES, os.environ.get('EPHEMERAL_TTL_SECONDS', '3600')
    )
    app.config['SESSION_STORE'] = policy
    app.config['MODEL_SETUP'] = ModelSetup()
    if mode == 'ephemeral':
        policy.reset_temporary()
    recover_jobs(mode)
    attempts = {}
    attempt_lock = threading.Lock()

    def authenticated():
        return mode != 'persistent' or hmac.compare_digest(session.get('auth', ''), fingerprint)

    def origin_allowed():
        supplied = request.headers.get('Origin')
        expected = origin or request.host_url.rstrip('/')
        if not supplied or supplied == expected:
            return True
        # Both loopback spellings refer to the same deployment. Never expand a remote origin.
        local = urllib.parse.urlsplit(expected)
        if local.hostname in ('localhost', '127.0.0.1') and supplied == request.host_url.rstrip('/'):
            candidate = urllib.parse.urlsplit(supplied)
            return (
                candidate.hostname in ('localhost', '127.0.0.1')
                and candidate.scheme == local.scheme
                and candidate.port == local.port
            )
        return False

    @app.before_request
    def access():
        g.owner = None
        if request.path == '/healthz':
            return None
        if request.method not in ['GET', 'HEAD', 'OPTIONS'] and not origin_allowed():
            return Handler().fail('Origen de la petició no permès.', 403)
        if request.path in ['/login', '/style.css', '/favicon.svg']:
            return None
        if not authenticated():
            if request.path == '/':
                return redirect('/login')
            return Handler().fail('Cal iniciar la sessió.', 401)
        if not app.config['MCP_ENABLED']:
            if request.path == '/webmcp.js':
                return Response(status=204, mimetype='application/javascript')
            if request.path != '/api/status' and (
                'X-Fonetica-MCP' in request.headers or request.path.endswith('/transcript')
            ):
                return Handler().fail('MCP està desactivat en aquest servidor.', 403)
        if mode == 'ephemeral':
            with policy.lock:
                now = time.time()
                if now - policy.last_sweep >= 15:
                    policy.sweep(now)
                    policy.last_sweep = now
                token = session.get('anonymous_id')
                if (
                    not isinstance(token, str)
                    or not re.fullmatch(r'[a-f0-9]{64}', token)
                    or not (policy.registry / owner_digest(token)).exists()
                ):
                    session.clear()
                    token = secrets.token_hex(32)
                    session['anonymous_id'] = token
                g.owner = owner_digest(token)
                policy.acquire(g.owner)

    @app.after_request
    def headers(response):
        if (
            request.method == 'GET'
            and response.mimetype == 'application/json'
            and response.content_length
            and response.content_length >= 16384
        ):
            response.vary.add('Accept-Encoding')
            if request.accept_encodings['gzip'] > 0:
                response.set_data(gzip.compress(response.get_data(), compresslevel=2))
                response.headers['Content-Encoding'] = 'gzip'
        # Never cache HTML, session data, audio, exports or auth errors.
        revalidate = request.path in ASSETS and request.path != '/' and response.status_code in (200, 304)
        response.headers['Cache-Control'] = 'private, no-cache' if revalidate else 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        # Keep same-origin form Origin headers usable in WebKit; cross-site
        # navigation still receives no referrer.
        response.headers['Referrer-Policy'] = 'same-origin'
        response.headers['Content-Security-Policy'] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; media-src 'self' blob:; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; form-action 'self'"
        )
        response.headers['X-Frame-Options'] = 'DENY'
        return response

    @app.teardown_request
    def release(error):
        if getattr(g, 'owner', None):
            policy.release(g.owner)

    @app.route('/healthz', methods=['GET', 'HEAD'])
    def health():
        return Handler().reply({'ok': True})

    @app.route('/login', methods=['GET', 'POST'])
    def login():
        if mode != 'persistent' or authenticated():
            return redirect('/')
        if 'csrf' not in session:
            session['csrf'] = secrets.token_hex(24)
        message = ''
        status = 200
        if request.method == 'POST':
            address = request.remote_addr or 'unknown'
            with attempt_lock:
                recent = [t for t in attempts.get(address, []) if time.time() - t < 60]
                if len(recent) >= 5:
                    message = 'Espera un minut abans de tornar-ho a provar.'
                    status = 429
                elif not hmac.compare_digest(request.form.get('csrf', '').encode(), session['csrf'].encode()):
                    message = 'Torna a carregar la pàgina per iniciar la sessió.'
                    status = 403
                elif hmac.compare_digest(
                    request.form.get('username', '').encode(), username.encode()
                ) and hmac.compare_digest(request.form.get('password', '').encode(), password.encode()):
                    session.clear()
                    session['auth'] = fingerprint
                    session.permanent = True
                    attempts.pop(address, None)
                    return redirect('/')
                else:
                    recent.append(time.time())
                    attempts[address] = recent
                    message = 'Usuari o contrasenya incorrectes.'
                    status = 401
        return Response(
            render_template_string((ROOT / 'login.html').read_text(), csrf=session['csrf'], message=message),
            status=status,
            content_type='text/html; charset=utf-8',
        )

    @app.route('/api/session/end', methods=['POST'])
    def end_session():
        if request.headers.get('X-Prova-Local') != '1':
            return Handler().fail('Petició no vàlida.', 403)
        if mode == 'ephemeral':
            with ADMISSION, policy.lock:
                if policy.busy(g.owner) or policy.leases.get(g.owner, 0) > 1:
                    return Handler().fail(
                        'Espera que acabin les tasques en curs abans d’acabar la sessió.', 409
                    )
                policy.delete_owner(g.owner)
        session.clear()
        return Handler().reply({'ended': True})

    @app.route('/', defaults={'path': ''}, methods=['GET', 'HEAD', 'POST'])
    @app.route('/<path:path>', methods=['GET', 'HEAD', 'POST'])
    def dispatch(path):
        handler = Handler()
        return handler.do_POST() if request.method == 'POST' else handler.do_GET()

    @app.errorhandler(413)
    def large_request(error):
        return Handler().fail('El fitxer supera el límit de càrrega.', 413)

    @app.errorhandler(500)
    def unexpected(error):
        return Handler().fail('No s’ha pogut completar la petició.', 500)

    return app


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--open', action='store_true')
    args = parser.parse_args()
    app = create_app()
    if APP_MODE != 'local':
        temporary = DATA / 'tmp'
        temporary.mkdir(parents=True, exist_ok=True)
        tempfile.tempdir = str(temporary)
        os.environ['TMPDIR'] = str(temporary)
    stop = threading.Event()
    engine = recognizers()
    setup = app.config['MODEL_SETUP'].start(stop, engine)

    def expire_sessions():
        while not stop.wait(30):
            try:
                app.config['SESSION_STORE'].sweep()
            except OSError:
                pass

    if APP_MODE == 'ephemeral':
        threading.Thread(target=expire_sessions, daemon=True, name='session-expiry').start()
    print(f'Fonètica: http://{args.host}:{args.port} · mode {APP_MODE}', flush=True)
    if args.open:
        webbrowser.open(f'http://127.0.0.1:{args.port}')
    from waitress import serve

    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        serve(
            app,
            host=args.host,
            port=args.port,
            threads=8,
            max_request_body_size=MAX_UPLOAD_BYTES,
            channel_timeout=300,
            expose_tracebacks=False,
        )
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        POOL.shutdown(wait=False, cancel_futures=True)
        engine.close()
        setup.join(timeout=5)


if __name__ == '__main__':
    main()
