"""Atomic session files and a disposable small index for history and queue checks."""

import json
import tempfile
import threading
import weakref
from pathlib import Path

_LOCKS = weakref.WeakValueDictionary()
_GUARD = threading.Lock()
ACTIVE = {'queued', 'running'}
SUMMARY_FIELDS = (
    'id',
    'name',
    'status',
    'stage',
    'created_at',
    'metadata',
    'started_at',
    'finished_at',
    'clip',
    'sensitivity_preparation',
    'owner_pid',
    'phase',
    'elapsed_seconds',
    'window_count',
    'parallel',
)


def record_lock(job_id):
    with _GUARD:
        return _LOCKS.setdefault(str(job_id), threading.RLock())


def load(path):
    return json.loads(Path(path).read_bytes())


def atomic_json(path, data):
    path = Path(path)
    stream = tempfile.NamedTemporaryFile(
        mode='w', encoding='utf-8', dir=path.parent, prefix=path.stem + '-', suffix='.tmp', delete=False
    )
    temp = Path(stream.name)
    try:
        with stream:
            stream.write(json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(',', ':')) + '\n')
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def _stamp(path):
    stat = path.stat()
    return [stat.st_mtime_ns, stat.st_size]


def _summary(record):
    result = {key: record[key] for key in SUMMARY_FIELDS if key in record}
    result['metadata'] = {
        key: value
        for key, value in record.get('metadata', {}).items()
        if key in ('language', 'kind', 'source_id', 'submission_id')
    }
    if 'audio' in record:
        result['duration_seconds'] = record['audio'].get('duration_seconds')
    return result


def _index(path, stamp, item):
    try:
        atomic_json(path.with_name('resum.json'), {'stamp': stamp, 'summary': item})
    except OSError:
        # The full record is authoritative, even if a disk quota prevented indexing.
        pass


def save(path, data):
    path = Path(path)
    atomic_json(path, data)
    if path.name == 'resultat.json':
        _index(path, _stamp(path), _summary(data))


def summary(path):
    path = Path(path)
    stamp = _stamp(path)
    try:
        cached = load(path.with_name('resum.json'))
        if cached['stamp'] == stamp and isinstance(cached['summary'], dict):
            return cached['summary']
    except (OSError, KeyError, TypeError, ValueError):
        pass
    # Upgrade legacy sessions lazily. Reading a list should never rewrite
    # the user's source record or require reprocessing old audio.
    item = _summary(load(path))
    if _stamp(path) == stamp:
        _index(path, stamp, item)
    return item
