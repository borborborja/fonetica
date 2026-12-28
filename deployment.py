"""Deployment policy and anonymous ownership; no recording content in cookies."""

import hashlib
import hmac
import os
import re
import secrets
import shutil
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from job_store import summary

OWNER = re.compile(r'^[a-f0-9]{64}$')
JOB = re.compile(r'^[0-9]{8}-[0-9]{6}-[a-f0-9]{6}$')
SOURCE = re.compile(r'^[a-f0-9]{32}$')


def canonical_origin(value):
    parsed = urlsplit(value)
    if parsed.scheme not in ['http', 'https'] or not parsed.netloc or parsed.username or parsed.password:
        raise ValueError('PUBLIC_URL ha de ser una adreça http:// o https:// vàlida.')
    if parsed.path not in ['', '/'] or parsed.query or parsed.fragment:
        raise ValueError('PUBLIC_URL ha de contenir només el domini i, si cal, el port.')
    return f'{parsed.scheme}://{parsed.netloc}'.rstrip('/')


def password_fingerprint(secret, username, password):
    return hmac.new(secret.encode(), (username + '\0' + password).encode(), hashlib.sha256).hexdigest()


def owner_digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def secret_key(mode):
    key = os.environ.get('APP_SECRET_KEY', '')
    if mode == 'persistent' and (len(key) < 32 or key.startswith('<')):
        raise ValueError('Configura APP_SECRET_KEY amb una clau aleatòria de 32 caràcters com a mínim.')
    return key or secrets.token_hex(32)


class SessionStore:
    def __init__(self, mode, data, results, sources, ttl=3600):
        self.mode, self.data, self.results, self.sources = mode, Path(data), Path(results), Path(sources)
        self.ttl = max(60, int(ttl))
        self.registry = self.data / 'sessions-actives'
        self.lock = threading.RLock()
        self.leases = {}
        self.uploads = {}
        self.last_sweep = 0.0
        self.results.mkdir(parents=True, exist_ok=True)
        self.sources.mkdir(parents=True, exist_ok=True)
        if mode == 'ephemeral':
            self.registry.mkdir(parents=True, exist_ok=True)

    def claim(self, folder, owner):
        if self.mode == 'ephemeral':
            if not OWNER.fullmatch(owner or ''):
                raise ValueError('Sessió temporal no vàlida.')
            (folder / '.owner').write_text(owner)

    def owns(self, folder, owner):
        if self.mode != 'ephemeral':
            return True
        try:
            return hmac.compare_digest((folder / '.owner').read_text(), owner or '')
        except OSError:
            return False

    def acquire(self, owner):
        if self.mode != 'ephemeral':
            return
        with self.lock:
            self.leases[owner] = self.leases.get(owner, 0) + 1
            self.touch(owner)

    def release(self, owner):
        if self.mode != 'ephemeral':
            return
        with self.lock:
            count = self.leases.get(owner, 1) - 1
            if count:
                self.leases[owner] = count
            else:
                self.leases.pop(owner, None)

    def touch(self, owner):
        if self.mode != 'ephemeral':
            return
        path = self.registry / owner
        path.touch(exist_ok=True)

    def folders(self, owner):
        for root, pattern in [(self.results, JOB), (self.sources, SOURCE)]:
            for folder in root.iterdir():
                if folder.is_dir() and pattern.fullmatch(folder.name) and self.owns(folder, owner):
                    yield folder

    def busy(self, owner):
        for folder in self.results.iterdir():
            if not folder.is_dir() or not self.owns(folder, owner):
                continue
            try:
                record = summary(folder / 'resultat.json')
            except (OSError, ValueError):
                continue
            if record.get('status') in ['queued', 'running'] or record.get('sensitivity_preparation', {}).get(
                'status'
            ) in ['queued', 'running']:
                return True
        return False

    def delete_owner(self, owner):
        for folder in list(self.folders(owner)):
            shutil.rmtree(folder)
        (self.registry / owner).unlink(missing_ok=True)
        # Neither compact transcripts nor decoder predictions may outlive a deleted session.
        from sensitivity import _read_data
        from tool_results import _projection

        _read_data.cache_clear()
        _projection.cache_clear()

    def sweep(self, now=None):
        if self.mode != 'ephemeral':
            return []
        now = time.time() if now is None else now
        expired = []
        with self.lock:
            for path in self.registry.iterdir():
                if not path.is_file() or not OWNER.fullmatch(path.name):
                    continue
                if (
                    now - path.stat().st_mtime < self.ttl
                    or self.leases.get(path.name)
                    or self.busy(path.name)
                ):
                    continue
                self.delete_owner(path.name)
                expired.append(path.name)
        return expired

    def reset_temporary(self):
        """Only discard marked folders belonging to this temporary deployment."""
        if self.mode != 'ephemeral':
            return
        with self.lock:
            owners = {p.name for p in self.registry.iterdir() if p.is_file() and OWNER.fullmatch(p.name)}
            for root, pattern in [(self.results, JOB), (self.sources, SOURCE)]:
                for folder in root.iterdir():
                    if folder.is_dir() and pattern.fullmatch(folder.name):
                        try:
                            owner = (folder / '.owner').read_text()
                            if OWNER.fullmatch(owner):
                                owners.add(owner)
                        except OSError:
                            pass
            for owner in owners:
                self.delete_owner(owner)

    def check_upload(self, owner, size):
        if self.mode != 'ephemeral':
            return
        limit = int(os.environ.get('EPHEMERAL_MAX_UPLOAD_BYTES', str(2 * 1024**3)))
        used = 0
        for folder in self.sources.iterdir():
            if folder.is_dir() and self.owns(folder, owner) and not (folder / '.uploading').exists():
                for path in folder.glob('original*'):
                    used += path.stat().st_size
        if used + self.uploads.get(owner, 0) + size > limit:
            raise ValueError(
                'Has arribat al límit d’àudios d’aquesta sessió temporal. Exporta els resultats i acaba la sessió per començar-ne una de nova.'
            )

    def reserve_upload(self, owner, size):
        with self.lock:
            self.check_upload(owner, size)
            if self.mode == 'ephemeral':
                self.uploads[owner] = self.uploads.get(owner, 0) + size

    def release_upload(self, owner, size):
        with self.lock:
            if self.mode == 'ephemeral':
                left = self.uploads.get(owner, 0) - size
                if left > 0:
                    self.uploads[owner] = left
                else:
                    self.uploads.pop(owner, None)

    def check_queue(self, owner):
        if self.mode != 'ephemeral':
            return
        active = 0
        for folder in self.results.iterdir():
            if not folder.is_dir() or not self.owns(folder, owner):
                continue
            try:
                record = summary(folder / 'resultat.json')
                active += record.get('status') in ['queued', 'running'] or record.get(
                    'sensitivity_preparation', {}
                ).get('status') in ['queued', 'running']
            except (ValueError, OSError):
                continue
        if active >= 2:
            raise ValueError('Aquesta sessió ja té dues tasques en curs. Espera que acabin.')
