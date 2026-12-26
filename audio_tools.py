"""Bounded-memory waveform previews and contiguous inference windows."""

import bisect
import json
import math
import re
import shutil
import subprocess
import threading
import time

import numpy as np

PREVIEW_TIMEOUT = 180

# Only self-contained audio/video containers, never playlists or network URLs.
INPUT_FLAGS = [
    '-protocol_whitelist',
    'file,pipe',
    '-format_whitelist',
    'wav,mp3,ogg,flac,aiff,caf,amr,ape,mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,asf,wv,aac,au,tta,mpeg,mpegts,avi,ac3,w64,dsf,flv,opus',
]


def probe(path):
    proc = subprocess.run(
        [
            'ffprobe',
            '-v',
            'error',
            *INPUT_FLAGS,
            '-show_entries',
            'format=duration,format_name:stream=codec_type,sample_rate,channels',
            '-of',
            'json',
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=40,
    )
    if proc.returncode:
        raise ValueError('No s’ha pogut llegir l’àudio. Prova un altre format.')
    info = json.loads(proc.stdout)
    if not any(s.get('codec_type') == 'audio' for s in info.get('streams', [])):
        raise ValueError('El fitxer no conté cap pista d’àudio.')
    seconds = float(info.get('format', {}).get('duration', 0))
    if not seconds:
        # MediaRecorder emits streamable WebM without a duration header.
        # Measure the decoded stream without reading it all into memory.
        scan = subprocess.run(
            [
                'ffmpeg',
                '-nostdin',
                '-v',
                'error',
                '-nostats',
                '-progress',
                'pipe:1',
                *INPUT_FLAGS,
                '-i',
                str(path),
                '-map',
                '0:a:0',
                '-f',
                'null',
                '-',
            ],
            capture_output=True,
            timeout=180,
            text=True,
        )
        times = re.findall(r'^out_time_us=(\d+)$', scan.stdout, re.MULTILINE)
        if not scan.returncode and times:
            seconds = int(times[-1]) / 1e6
            info.setdefault('format', {})['duration'] = str(seconds)
    if not math.isfinite(seconds) or seconds < 0.1:
        raise ValueError('El fitxer no conté un àudio amb una durada vàlida.')
    return seconds, info


def audio_mime(info):
    """Only serve audio types, even when the upload had another extension."""
    fmt = info.get('format', {}).get('format_name', '').split(',')[0]
    return {
        'mp3': 'audio/mpeg',
        'wav': 'audio/wav',
        'w64': 'audio/wav',
        'flac': 'audio/flac',
        'ogg': 'audio/ogg',
        'opus': 'audio/ogg',
        'mov': 'audio/mp4',
        'aac': 'audio/aac',
        'matroska': 'audio/webm',
        'aiff': 'audio/aiff',
        'asf': 'audio/x-ms-wma',
    }.get(fmt, 'application/octet-stream')


def playback_wav(source, target, duration):
    """Create a seekable browser fallback once, without changing either model input."""
    temporary = target.with_suffix('.tmp.wav')
    if shutil.disk_usage(target.parent).free < duration * 32000 + 100_000_000:
        raise ValueError('Falta espai per preparar la reproducció. Encara pots transcriure el fragment.')
    try:
        result = run_ffmpeg(
            [
                'ffmpeg',
                '-nostdin',
                '-v',
                'error',
                '-y',
                *INPUT_FLAGS,
                '-i',
                str(source),
                '-map',
                '0:a:0',
                '-vn',
                '-t',
                str(duration),
                '-ac',
                '1',
                '-ar',
                '16000',
                '-c:a',
                'pcm_s16le',
                str(temporary),
            ],
            timeout=180,
        )
        if result.returncode or temporary.stat().st_size < 44:
            raise ValueError('No s’ha pogut preparar la reproducció.')
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def _peak_series(stream, window):
    # A suspect duration header must not size an allocation. Read at most
    # 64 KiB at a time even for very long recordings and preserve each peak.
    values = []
    left = window
    peak = 0
    while True:
        block = stream.read(min(left, 32768) * 2)
        if not block:
            if left < window:
                values.append(round(peak / 32768, 5))
            return values
        if len(block) % 2:
            raise ValueError('Les dades de la forma d’ona han quedat incompletes.')
        peak = max(peak, int(np.abs(np.frombuffer(block, dtype='<i2').astype(np.int32)).max()))
        left -= len(block) // 2
        if not left:
            values.append(round(peak / 32768, 5))
            left = window
            peak = 0


def peaks(path, start=0, end=None, bins=1600):
    if end is None:
        end = probe(path)[0]
    start, end, bins = float(start), float(end), min(2400, max(100, int(bins)))
    if not all(math.isfinite(v) for v in [start, end]) or start < 0 or end <= start:
        raise ValueError('Interval de forma d’ona no vàlid.')
    # Preview downsampling is ONLY for display, never model input.
    window = max(1, math.ceil((end - start) * 8000 / bins))
    command = [
        'ffmpeg',
        '-nostdin',
        '-v',
        'error',
        *INPUT_FLAGS,
        '-ss',
        str(start),
        '-i',
        str(path),
        '-t',
        str(end - start),
        '-map',
        '0:a:0',
        '-ac',
        '1',
        '-ar',
        '8000',
        '-f',
        's16le',
        'pipe:1',
    ]
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    # Reading stdout can itself block. A timeout only on wait() misses that case.
    watchdog = threading.Timer(PREVIEW_TIMEOUT, process.kill)
    watchdog.daemon = True
    watchdog.start()
    try:
        values = _peak_series(process.stdout, window)
        if process.wait(timeout=30) or not values:
            raise ValueError('No s’han pogut dibuixar les ones.')
    finally:
        watchdog.cancel()
        process.stdout.close()
        if process.poll() is None:
            process.kill()
            process.wait()
    return {'peaks': values, 'start': start, 'end': end, 'duration': end - start}


def run_ffmpeg(command, timeout, checkpoint=None):
    """Keep long conversions and silence scans interruptible even before inference."""
    deadline = time.monotonic() + timeout
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as process:
        try:
            while True:
                if checkpoint:
                    checkpoint()
                left = deadline - time.monotonic()
                if left <= 0:
                    raise subprocess.TimeoutExpired(command, timeout)
                try:
                    out, err = process.communicate(timeout=min(0.3, left) if checkpoint else left)
                    return subprocess.CompletedProcess(command, process.returncode, out, err)
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()


def inference_windows(path, duration, target=20.0, maximum=28.0, checkpoint=None):
    """Prefer silence midpoints, with no gaps/overlaps or discarded audio."""
    if duration <= maximum:
        return [{'start': 0.0, 'end': duration}]
    proc = run_ffmpeg(
        [
            'ffmpeg',
            '-nostdin',
            '-hide_banner',
            *INPUT_FLAGS,
            '-i',
            str(path),
            '-af',
            'silencedetect=noise=-35dB:d=0.25',
            '-f',
            'null',
            '-',
        ],
        timeout=max(120, duration),
        checkpoint=checkpoint,
    )
    pauses = []
    begin = None
    for line in proc.stderr.splitlines():
        found = re.search(r'silence_start: ([\d.]+)', line)
        if found:
            begin = float(found[1])
        found = re.search(r'silence_end: ([\d.]+)', line)
        if found and begin is not None:
            pauses.append((begin + float(found[1])) / 2)
            begin = None
    windows = []
    start = 0.0
    while duration - start > maximum:
        options = pauses[
            bisect.bisect_left(pauses, start + 10) : bisect.bisect_right(pauses, start + maximum)
        ]
        stop = min(options, key=lambda p: abs(p - start - target)) if options else start + target
        stop = round(stop * 16000) / 16000
        windows.append({'start': start, 'end': stop})
        start = stop
    windows.append({'start': start, 'end': duration})
    return windows
