"""Prepare a single WAV and pass exactly that file to both model processes."""
import argparse
import datetime as dt
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import uuid
import wave
import threading
from pathlib import Path

from settings import ROOT, MODELS, RESULTS, MAX_AUDIO_SECONDS
from orthography import build_reading
from audio_tools import inference_windows
_RECORD_LOCKS={}
_LOCK_REGISTRY=threading.Lock()


def record_lock(job_id):
    with _LOCK_REGISTRY:
        return _RECORD_LOCKS.setdefault(str(job_id),threading.RLock())


def update_record(job_id, update):
    with record_lock(job_id):
        path=RESULTS/job_id/'resultat.json';record=load(path);update(record);save(path,record);return record


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def save(path, data):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n')
    temp.replace(path)


def load(path):
    return json.loads(path.read_text())


def create_job(source, metadata=None, start=0, end=None, job_id=None):
    start = float(start)
    end = None if end in (None, '') else float(end)
    if not math.isfinite(start) or start < 0 or (end is not None and (not math.isfinite(end) or end <= start)):
        raise ValueError('Revisa l’inici i el final del fragment.')
    if end is not None and end-start > MAX_AUDIO_SECONDS:
        raise ValueError(f'Tria un fragment de {MAX_AUDIO_SECONDS} segons com a màxim.')
    job_id = job_id or dt.datetime.now().strftime('%Y%m%d-%H%M%S-') + uuid.uuid4().hex[:6]
    folder = RESULTS / job_id
    folder.mkdir(parents=True)
    original = folder / ('original' + (source.suffix.lower() or '.audio'))
    try:
        os.link(source, original)
    except OSError:
        shutil.copyfile(source, original)
    record = {'id': job_id, 'owner_pid': os.getpid(), 'created_at': dt.datetime.now(dt.timezone.utc).isoformat(), 'name': source.name, 'status': 'queued', 'stage': 'En espera', 'original_file': original.name, 'source_sha256': digest(original), 'clip': {'start_seconds': start, 'end_seconds': end}, 'metadata': metadata or {}, 'models': {}, 'review': {'produced_ipa': '', 'known_errors': '', 'allosaurus_notes': '', 'phoneticxeus_notes': '', 'conclusion': ''}}
    save(folder / 'resultat.json', record)
    return record


def normalize_audio(source, target, start=0, end=None):
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
        raise ValueError('Cal instal·lar FFmpeg abans de començar.')
    probe = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration:stream=codec_type,sample_rate,channels', '-of', 'json', str(source)], capture_output=True, text=True, timeout=30)
    if probe.returncode:
        raise ValueError('No s’ha pogut llegir l’àudio. Prova amb WAV, MP3 o M4A.')
    original_info = json.loads(probe.stdout)
    if not any(s.get('codec_type') == 'audio' for s in original_info.get('streams', [])):
        raise ValueError('El fitxer no conté cap pista d’àudio.')
    duration = original_info.get('format', {}).get('duration')
    if duration is not None:
        duration = float(duration)
        if start >= duration or (end is not None and end > duration + .05):
            raise ValueError('L’inici o el final queden fora de l’àudio.')
        if (duration if end is None else end) - start > MAX_AUDIO_SECONDS + .01:
            raise ValueError(f'L’àudio és massa llarg. Tria un inici i un final de fins a {MAX_AUDIO_SECONDS} segons.')
        needed = int(((duration if end is None else end)-start)*32000)
        if shutil.disk_usage(target.parent).free < needed+200_000_000:
            raise ValueError('Falta espai al Mac per preparar aquest fragment. Tria’n un de més curt o allibera espai.')
    command = ['ffmpeg', '-nostdin', '-v', 'error', '-y', '-i', str(source)]
    if start:
        command += ['-ss', str(start)]
    command += ['-t', str(end-start if end is not None else MAX_AUDIO_SECONDS + 1), '-map', '0:a:0', '-vn', '-ac', '1', '-ar', '16000', '-c:a', 'pcm_s16le', str(target)]
    proc = subprocess.run(command, capture_output=True, text=True, timeout=max(120,(end-start if end else duration or 120)))
    if proc.returncode:
        raise ValueError('No s’ha pogut preparar l’àudio.')
    with wave.open(str(target)) as wav:
        seconds = wav.getnframes() / wav.getframerate()
        if seconds > MAX_AUDIO_SECONDS + .01 or seconds < .1:
            raise ValueError(f'Tria un fragment d’entre 0,1 i {MAX_AUDIO_SECONDS} segons.')
        info = {'sample_rate': wav.getframerate(), 'channels': wav.getnchannels(), 'sample_width_bytes': wav.getsampwidth(), 'duration_seconds': round(seconds, 4)}
    info.update({'file': target.name, 'sha256': digest(target), 'processing': 'FFmpeg: first audio stream, mono, 16 kHz, PCM16; no denoising, no loudness normalization, no silence removal', 'source_info': original_info})
    return info


def run_job(job_id):
    folder = RESULTS / job_id
    record_path = folder / 'resultat.json'
    record = load(record_path)
    try:
        record.update(status='running', owner_pid=os.getpid(), stage='Preparant el mateix àudio per als dos models')
        save(record_path, record)
        audio = folder / 'compartit.wav'
        record['audio'] = normalize_audio(folder / record['original_file'], audio, record['clip']['start_seconds'], record['clip']['end_seconds'])
        windows = inference_windows(audio, record['audio']['duration_seconds'])
        save(folder/'finestres.json', windows)
        record['windows'] = windows
        manifest_path = MODELS / 'manifest.json'
        record['model_manifest'] = load(manifest_path) if manifest_path.exists() else {}
        language = record.get('metadata', {}).get('language', 'ca')
        for model in ['phoneticxeus', 'whisper']:
            label = 'PhoneticXeus' if model == 'phoneticxeus' else 'el STT de suport'
            record['stage'] = f'Transcrivint amb {label}'
            save(record_path, record)
            target = folder / (model + '.json')
            with (folder / (model + '.log')).open('w') as logfile:
                try:
                    process = subprocess.run([sys.executable, str(ROOT / 'model_worker.py'), '--model', model, '--language', language, '--audio', str(audio), '--windows', str(folder/'finestres.json'), '--progress', str(folder/'progres.json'), '--output', str(target)], stdout=logfile, stderr=subprocess.STDOUT, timeout=max(900,len(windows)*900), cwd=ROOT)
                    if process.returncode:
                        raise RuntimeError(f'El procés ha acabat amb el codi {process.returncode}.')
                    result = load(target)
                    result.update(status='completed', input_sha256=digest(audio))
                    if result['input_sha256'] != record['audio']['sha256']:
                        raise RuntimeError('L’àudio compartit ha canviat durant la prova.')
                    record['models'][model] = result
                    if model=='phoneticxeus' and result.get('sensitivity'):
                        record['sensitivity']=result['sensitivity']
                except Exception as error:
                    record['models'][model] = {'status': 'failed', 'error': str(error), 'log_file': model + '.log'}
            save(record_path, record)
        successes = sum(m['status'] == 'completed' for m in record['models'].values())
        record['status'] = 'completed' if successes == 2 else 'partial' if successes else 'failed'
        if successes == 2:
            record['stage'] = 'Separant les paraules i preparant l’escriptura'
            save(record_path, record)
            try:
                record['reading'] = build_reading(record['models']['phoneticxeus'], record['models']['whisper'], language)
            except Exception as error:
                record['reading_error'] = str(error)
        record['stage'] = 'Transcripció preparada' if successes == 2 else 'La prova ha acabat amb incidències'
    except Exception as error:
        record.update(status='failed', stage='No s’ha pogut completar la prova', error=str(error))
    record['finished_at'] = dt.datetime.now(dt.timezone.utc).isoformat()
    save(record_path, record)
    return record


def main():
    parser = argparse.ArgumentParser(description='Compara els dos models amb el mateix àudio, sense text de referència com a entrada.')
    parser.add_argument('audio', type=Path)
    parser.add_argument('--start', type=float, default=0)
    parser.add_argument('--end', type=float)
    parser.add_argument('--expected', default='', help='Només per a la revisió; no es passa als models.')
    parser.add_argument('--kind', default='real', choices=['real', 'synthetic'])
    parser.add_argument('--language', default='ca', choices=['ca', 'es'])
    args = parser.parse_args()
    record = create_job(args.audio.resolve(), {'expected_text': args.expected, 'kind': args.kind, 'language': args.language}, args.start, args.end)
    result = run_job(record['id'])
    print(RESULTS / record['id'] / 'resultat.json')
    for model, value in result['models'].items():
        print(model, value.get('ipa', value.get('text', value.get('error'))))
    sys.exit(0 if result['status'] == 'completed' else 1)


if __name__ == '__main__':
    main()
