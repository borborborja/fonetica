"""Optional server-side Whisper API; uploads only the selected PCM window.

API contract: https://developers.openai.com/api/docs/guides/speech-to-text
The explicit whisper-1 choice preserves word timestamps used by orthography.
Never retry or fall back automatically: either would incur unexpected requests.
"""
import io
import json
import math
import os
import socket
import urllib.error
import urllib.request
import uuid
import wave

API_URL = 'https://api.openai.com/v1/audio/transcriptions'
MAX_FILE_BYTES = 25_000_000


class OnlineWhisperError(RuntimeError):
    pass


def whisper_provider():
    provider = os.environ.get('WHISPER_PROVIDER', 'local').strip().lower()
    if provider not in {'local', 'openai'}:
        raise OnlineWhisperError('WHISPER_PROVIDER ha de ser local o openai.')
    return provider


def transcription_model():
    model = os.environ.get('OPENAI_TRANSCRIPTION_MODEL', 'whisper-1').strip()
    if model != 'whisper-1':
        raise OnlineWhisperError('Aquest flux necessita OPENAI_TRANSCRIPTION_MODEL=whisper-1 per obtenir temps per paraula.')
    return model


def online_configuration():
    model = transcription_model()
    key = os.environ.get('OPENAI_API_KEY', '').strip()
    if not key or not key.isascii() or any(c.isspace() for c in key) or len(key) > 1024:
        raise OnlineWhisperError('Cal configurar una OPENAI_API_KEY vàlida al servidor.')
    return model, key


def selected_wav(audio_path, interval=None):
    """Copy exact 16 kHz mono PCM samples, never the whole source recording."""
    try:
        with wave.open(str(audio_path), 'rb') as source:
            if (source.getnchannels(), source.getsampwidth(), source.getframerate(), source.getcomptype()) != (1, 2, 16000, 'NONE'):
                raise OnlineWhisperError('El fitxer compartit ha de ser WAV PCM de 16 bits, mono i de 16 kHz.')
            frames = source.getnframes()
            first, last = 0, frames
            if interval is not None:
                start, end = float(interval['start']), float(interval['end'])
                if not math.isfinite(start) or not math.isfinite(end) or start < 0 or end <= start:
                    raise OnlineWhisperError('El fragment per al STT en línia no és vàlid.')
                first, last = round(start * 16000), min(frames, round(end * 16000))
            count = last - first
            if count <= 0 or first >= frames:
                raise OnlineWhisperError('El fragment per al STT en línia és buit.')
            if count * 2 + 44 > MAX_FILE_BYTES:
                raise OnlineWhisperError('El fragment supera el límit de 25 MB del STT en línia.')
            source.setpos(first)
            samples = source.readframes(count)
    except (wave.Error, EOFError, OSError, KeyError, TypeError, ValueError):
        raise OnlineWhisperError('No s’ha pogut llegir el fragment WAV per al STT en línia.') from None
    target = io.BytesIO()
    with wave.open(target, 'wb') as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(16000)
        output.writeframes(samples)
    return target.getvalue(), len(samples) / 32000


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _request(body, content_type, key):
    request = urllib.request.Request(API_URL, data=body, method='POST', headers={
        'Authorization': 'Bearer ' + key,
        'Content-Type': content_type,
        'Accept': 'application/json',
    })
    # Keep credentials on the fixed official origin, including on redirects.
    opener = urllib.request.build_opener(_NoRedirect())
    try:
        with opener.open(request, timeout=180) as response:
            payload = response.read(8_000_001)
            if len(payload) > 8_000_000:
                raise OnlineWhisperError('La resposta del STT en línia és massa gran.')
    except urllib.error.HTTPError as error:
        code = error.code
        error.close()
        if code in {401, 403}:
            message = 'El STT en línia ha rebutjat la clau o els permisos del compte.'
        elif code == 429:
            message = 'El STT en línia ha arribat al límit de peticions o de saldo del compte.'
        else:
            message = f'El STT en línia ha fallat (HTTP {code}). No s’ha repetit la petició.'
        raise OnlineWhisperError(message) from None
    except (urllib.error.URLError, TimeoutError, socket.timeout, OSError, ValueError):
        raise OnlineWhisperError('No s’ha pogut completar la connexió amb el STT en línia. No s’ha repetit la petició.') from None
    try:
        return json.loads(payload)
    except (ValueError, UnicodeError):
        raise OnlineWhisperError('El STT en línia ha retornat una resposta no vàlida.') from None


def _multipart(wav, fields):
    boundary = 'fonetica-' + uuid.uuid4().hex
    parts = []
    for name, value in fields:
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="fragment.wav"\r\nContent-Type: audio/wav\r\n\r\n'.encode())
    parts.extend([wav, f'\r\n--{boundary}--\r\n'.encode()])
    return b''.join(parts), 'multipart/form-data; boundary=' + boundary


def transcribe(audio_path, language='ca', interval=None):
    model, key = online_configuration()
    if language not in {'ca', 'es'}:
        raise OnlineWhisperError('Tria català o castellà per al STT en línia.')
    wav, duration = selected_wav(audio_path, interval)
    body, content_type = _multipart(wav, [
        ('model', model), ('language', language), ('response_format', 'verbose_json'),
        ('timestamp_granularities[]', 'word'), ('temperature', '0'),
    ])
    raw = _request(body, content_type, key)
    try:
        if not isinstance(raw, dict) or not isinstance(raw.get('text'), str):
            raise ValueError()
        candidates = raw.get('words', [])
        if not isinstance(candidates, list) or (raw['text'].strip() and not candidates):
            raise ValueError()
        words = []
        for item in candidates:
            word, start, end = item['word'], float(item['start']), float(item['end'])
            if not isinstance(word, str) or not word.strip() or not math.isfinite(start) or not math.isfinite(end) or start < 0 or end < start or end > duration + .25:
                raise ValueError()
            words.append({'word': word, 'start': min(start, duration), 'end': min(end, duration)})
    except (KeyError, TypeError, ValueError):
        raise OnlineWhisperError('El STT en línia no ha retornat marques de temps per paraula vàlides; no es poden alinear les grafies.') from None
    return {'text': raw['text'].strip(), 'words': words, 'raw': raw, 'language': language,
            'model': model, 'provider': 'openai', 'device': 'online',
            'decoder': 'OpenAI whisper-1, verbose_json, word timestamps, temperature=0, no prompt, no translation'}
