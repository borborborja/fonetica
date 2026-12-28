"""Private, single-user adapter from a fixed audio directory to Fonètica's existing queue."""

import asyncio
import math
import os
import re
import secrets
import stat
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

import httpx2 as httpx
from mcp.server.mcpserver.exceptions import ToolError

SUFFIXES = {
    '.wav',
    '.mp3',
    '.mp4',
    '.webm',
    '.m4a',
    '.aac',
    '.ogg',
    '.oga',
    '.opus',
    '.flac',
    '.aif',
    '.aiff',
    '.caf',
}
MAX_BYTES = 1024**3
JOB = re.compile(r'[0-9]{8}-[0-9]{6}-[a-f0-9]{6}')
SOURCE = re.compile(r'[a-f0-9]{32}')
BAD_FILE = 'Tria un fitxer d’àudio de la carpeta autoritzada. No s’admeten rutes, enllaços ni URL.'


def server_url(value):
    """Only operator configuration can choose a server. Never resolve a model-supplied URL."""
    url = urlsplit(value)
    if (
        not url.hostname
        or url.username is not None
        or url.password is not None
        or url.path not in ('', '/')
        or url.query
        or url.fragment
        or '\\' in value
        or any(ord(char) < 33 for char in value)
        or url.port == 0
        or not (
            url.scheme == 'https'
            or (url.scheme == 'http' and url.hostname in ('localhost', '127.0.0.1', '::1'))
        )
    ):
        raise ValueError(
            'Configura l’origen HTTPS de Fonètica o HTTP a localhost, sense rutes ni credencials.'
        )
    return f'{url.scheme}://{url.netloc}'


def audio_name(name):
    return (
        0 < len(name) <= 255
        and not name.startswith('.')
        and name.isprintable()
        and not set(name).intersection('/\\:')
        and Path(name).suffix.lower() in SUFFIXES
    )


def regular(info):
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1


def list_audio(directory, offset, limit):
    files = []
    for name in sorted(os.listdir(directory)):
        if not audio_name(name):
            continue
        try:
            info = os.stat(name, dir_fd=directory, follow_symlinks=False)
        except OSError:
            continue
        if regular(info) and 0 < info.st_size <= MAX_BYTES:
            files.append({'filename': name, 'bytes': info.st_size})
    end = offset + limit
    return {
        'files': files[offset:end],
        'next_offset': end if end < len(files) else None,
        'untrusted_content': True,
    }


@contextmanager
def open_audio(directory, name):
    """Open relative to the original directory descriptor and check the actual opened file."""
    if not audio_name(name):
        raise ToolError(BAD_FILE)
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory)
    except OSError:
        raise ToolError(BAD_FILE) from None
    try:
        info = os.fstat(fd)
        if not regular(info):
            raise ToolError(BAD_FILE)
        if not 0 < info.st_size <= MAX_BYTES:
            raise ToolError('El fitxer ha de tenir contingut i ocupar com a màxim 1 GB.')
        with os.fdopen(fd, 'rb', closefd=False) as stream:
            yield stream, info
    finally:
        os.close(fd)


def signature(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


async def chunks(stream, info):
    remaining = info.st_size
    while remaining:
        block = await asyncio.to_thread(stream.read, min(remaining, 1024**2))
        if not block or signature(os.fstat(stream.fileno())) != signature(info):
            raise ToolError('El fitxer està canviant. Espera que s’acabi de desar.')
        remaining -= len(block)
        yield block


class Unconfirmed(ToolError):
    """A disconnect may have followed a successful POST. Do not resubmit it."""


class Expired(ToolError):
    """The service no longer owns this session's audio or job."""


class Bridge:
    def __init__(self, client, directory):
        self.client = client
        self.client.headers['X-Fonetica-MCP'] = '1'
        self.directory = directory
        self.admission = asyncio.Lock()
        self.sources = {}
        self.jobs = {}
        self.submissions = {}

    async def request(self, method, path, **options):
        try:
            response = await self.client.request(method, path, **options)
        except httpx.HTTPError:
            raise Unconfirmed('Comprova la connexió amb el servidor de Fonètica.') from None
        if response.status_code == 401:
            raise ToolError(
                'Aquest servidor demana iniciar sessió. Utilitza WebMCP a la pestanya autenticada.'
            )
        if response.status_code == 403:
            raise ToolError('El servidor no permet l’accés MCP. Revisa MCP_ENABLED i l’origen configurat.')
        if response.status_code == 404:
            raise Expired('La sessió ha caducat o la tasca ja no està disponible.')
        if response.status_code == 429:
            raise ToolError('La cua de Fonètica és plena. Torna-ho a provar més tard.')
        if response.status_code == 413:
            raise ToolError('Revisa la mida de l’àudio i l’espai disponible al servidor.')
        if response.status_code >= 500:
            raise Unconfirmed('El servidor no ha pogut confirmar l’operació.')
        if not response.is_success:
            raise ToolError('Fonètica ha rebutjat la petició. Comprova el servidor, el fitxer i els temps.')
        try:
            return response.json()
        except ValueError:
            raise Unconfirmed('El servidor no ha retornat una resposta de Fonètica.') from None

    async def service(self):
        info = await self.request('GET', '/api/status')
        if info.get('mcp_enabled') is False:
            raise ToolError('MCP està desactivat en aquest servidor.')
        if (
            info.get('service') != 'prova-fonetica'
            or info.get('mcp_enabled') is not True
            or info.get('assistant_protocol') != 1
        ):
            raise ToolError('Actualitza el servidor de Fonètica a una versió compatible amb MCP.')
        if info.get('whisper_provider') != 'local':
            raise ToolError('El connector requereix Whisper local. No s’ha enviat cap àudio.')
        return {
            key: info[key]
            for key in ('ready', 'app_version', 'max_upload_bytes', 'storage_mode', 'expires_after_seconds')
        }

    async def source(self, name, stream, info):
        key = signature(info)
        if key in self.sources:
            try:
                return await self.request('GET', '/api/sources/' + self.sources[key])
            except Expired:
                self.sources.pop(key, None)
        source = await self.request(
            'POST',
            '/api/sources',
            params={'name': 'audio' + Path(name).suffix.lower()},
            content=chunks(stream, info),
            headers={'Content-Type': 'application/octet-stream', 'Content-Length': str(info.st_size)},
        )
        if not SOURCE.fullmatch(source.get('id', '')):
            raise ToolError('El servidor no ha confirmat la càrrega.')
        self.sources[key] = source['id']
        return source

    async def identifier(self, job):
        if job not in self.jobs:
            raise ToolError('Utilitza una tasca creada per aquest connector.')
        if self.jobs[job] is None:
            # Only on a lost response. Match our high-entropy submission reference,
            # never expose history or let the caller address an arbitrary server job.
            rows = await self.request('GET', '/api/jobs', params={'submission_id': job})
            match = next((r['id'] for r in rows if r.get('metadata', {}).get('submission_id') == job), None)
            if not match or not JOB.fullmatch(match):
                raise Unconfirmed('Encara no s’ha confirmat l’enviament. Consulta’n l’estat en uns segons.')
            self.jobs[job] = match
        return self.jobs[job]

    async def read(self, job, **options):
        identifier = await self.identifier(job)
        page = await self.request(
            'GET', f'/api/jobs/{identifier}/transcript', params=options or {'detail': 'status'}
        )
        return {**page, 'job': job}

    async def cancel(self, job):
        identifier = await self.identifier(job)
        await self.request('POST', f'/api/jobs/{identifier}/cancel', json={})
        return await self.read(job)

    async def transcribe(self, filename, language, start, end):
        if (
            not math.isfinite(start)
            or start < 0
            or (end is not None and (not math.isfinite(end) or not 0.099999 <= end - start <= 86400))
        ):
            raise ToolError('Selecciona un fragment d’entre 0,1 segons i 24 hores.')
        # Serialize admission, not inference. Duplicate calls share the result, even if the
        # first client was disconnected after the server accepted the request.
        async with self.admission:
            service = await self.service()
            with open_audio(self.directory, filename) as (stream, info):
                return await self._submit(service, filename, stream, info, language, start, end)

    async def _submit(self, service, filename, stream, info, language, start, end):
        key = (signature(info), language, start, end)
        previous = self.submissions.get(key)
        if previous:
            try:
                existing = await self.read(previous)
                if existing['status'] not in ('failed', 'cancelled'):
                    return existing
            except Expired:
                self.jobs.pop(previous, None)
            self.submissions.pop(key, None)
        if not service['ready']:
            raise ToolError('Els models encara no estan disponibles. Consulta fonetica_status.')
        if info.st_size > service['max_upload_bytes']:
            raise ToolError('El fitxer supera el límit d’aquest servidor.')
        source = await self.source(filename, stream, info)
        stop = source['duration'] if end is None else end
        if stop > source['duration'] or not 0.099999 <= stop - start <= 86400:
            raise ToolError('Revisa la durada i els límits del fragment.')
        job = secrets.token_hex(16)
        self.submissions[key] = job
        self.jobs[job] = None
        try:
            created = await self.request(
                'POST',
                '/api/jobs',
                json={
                    'source_id': source['id'],
                    'submission_id': job,
                    'language': language,
                    'start': start,
                    'end': stop,
                },
            )
            if not JOB.fullmatch(created.get('id', '')):
                raise Unconfirmed('No s’ha rebut la confirmació de la tasca.')
            self.jobs[job] = created['id']
        except Unconfirmed:
            return {'job': job, 'status': 'unconfirmed', 'retry_after_seconds': 3}
        except ToolError:
            del self.submissions[key], self.jobs[job]
            raise
        return {
            'job': job,
            'status': 'queued',
            'start_seconds': start,
            'end_seconds': stop,
            'language': language,
            'retry_after_seconds': 2,
        }
