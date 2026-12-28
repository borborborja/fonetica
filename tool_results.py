"""Small, explicit projections shared by WebMCP and the optional MCP bridge.

Never forward a raw job, worker preview, review notes, source metadata or
technical error to a model. Speech and spelling edits are untrusted data.
"""

import re
from functools import lru_cache

from job_store import ACTIVE, load, record_lock

FINISHED = ('completed', 'partial')
MAX_WORDS = 100
MAX_PAGE_CHARS = 10000


def page_options(query):
    """Only accept the documented parameters, once each, before loading a job."""
    if query.keys() - {'offset', 'limit', 'detail'} or any(len(values) != 1 for values in query.values()):
        raise ValueError('Opcions de transcripció no vàlides.')
    offset = query.get('offset', ['0'])[0]
    limit = query.get('limit', ['40'])[0]
    detail = query.get('detail', ['text'])[0]
    if (
        not re.fullmatch(r'[0-9]{1,9}', offset)
        or not re.fullmatch(r'[0-9]{1,3}', limit)
        or not 1 <= int(limit) <= MAX_WORDS
        or detail not in ('status', 'text', 'words')
    ):
        raise ValueError('Revisa el nivell de detall, la posició i el límit de paraules (1–100).')
    return int(offset), int(limit), detail


def job_status(record, progress):
    state = record['status']
    clip = record.get('clip', {})
    result = {
        'status': state,
        'language': record.get('metadata', {}).get('language'),
        'start_seconds': clip.get('start_seconds', 0),
        'end_seconds': clip.get('end_seconds'),
        'result_available': state in FINISHED,
    }
    if state in ACTIVE:
        result['phase'] = 'cancelling' if progress.get('cancelling') else record.get('phase', state)
        result['retry_after_seconds'] = 2 if state == 'running' else 5
        if 'jobs_ahead' in progress:
            result['jobs_ahead'] = progress['jobs_ahead']
        result['models'] = {
            name: {key: values[key] for key in ('phase', 'completed', 'total') if key in values}
            for name, values in progress.get('workers', {}).items()
            if name in ('phoneticxeus', 'whisper')
        }
    elif state == 'failed':
        result['error'] = 'transcription_failed'
    return result


def _word(word, overrides, start, end):
    units = word.get('units', [])
    spelling = ''.join(overrides.get(unit['id'], unit.get('text', '')) for unit in units)
    ipa = word['ipa'] if 'ipa' in word else ''.join(unit.get('ipa', '') for unit in units)
    # Model frames can extend slightly beyond the audio. Bound the suggested
    # timing on the original timeline without changing the saved predictions.
    raw_start, raw_end = round(start + word['start'], 6), round(start + word['end'], 6)
    begin = max(start, min(end, raw_start))
    finish = max(begin, min(end, raw_end))
    return {
        'start_seconds': begin,
        'end_seconds': finish,
        'text': word.get('reference', ''),
        'ipa': ipa,
        'spelling': spelling if units else word.get('text', ''),
        'alignment_review': bool(word.get('alignment_review'))
        or not ipa
        or begin != raw_start
        or finish != raw_end,
    }


@lru_cache(maxsize=2)
def _projection(path, stamp):
    """Keep only two compact transcripts in memory. An atomic save invalidates the file stamp."""
    record = load(path)
    state = job_status(record, {})
    if not state['result_available']:
        return state, (), '', ''
    words = (record.get('reading') or {}).get('words', [])
    if not words:
        models = record.get('models', {})
        text = models.get('whisper', {}).get('text') or ''
        ipa = models.get('phoneticxeus', {}).get('ipa') or ''
        return state, (), text, ipa
    overrides = record.get('reading_view', {}).get('overrides', {})
    state['spelling_language'] = record['reading'].get('language', state['language'])
    start = state['start_seconds']
    end = state['end_seconds']
    if end is None:
        end = start + record.get('audio', {}).get('duration_seconds', float('inf'))
    compact = tuple(_word(word, overrides, start, end) for word in words)
    return state, compact, '', ''


def result_page(path, offset, limit, detail):
    """Page the approved job, without reloading all acoustic predictions for each call."""
    with record_lock(path.parent.name):
        stat = path.stat()
        state, words, text, ipa = _projection(path, (stat.st_ino, stat.st_mtime_ns, stat.st_size))
    result = state.copy()
    if not result['result_available']:
        return result
    result.update(offset=offset, untrusted_content=True)
    if not words:
        # A partial transcript can have IPA without text, or the reverse.
        total = max(len(text), len(ipa))
        end = offset + min(MAX_PAGE_CHARS // 2, limit * 64)
        result.update(
            alignment_available=False,
            offset_unit='character',
            text=text[offset:end],
            ipa=ipa[offset:end],
            next_offset=end if end < total else None,
        )
        return result

    page = []
    size = 0
    for item in words[offset : offset + limit]:
        length = sum(len(item[key]) for key in ('text', 'spelling', 'ipa'))
        if page and size + length > MAX_PAGE_CHARS:
            break
        if length > MAX_PAGE_CHARS:
            item = item.copy()
            for key in ('text', 'spelling', 'ipa'):
                item[key] = item[key][: MAX_PAGE_CHARS // 3]
            result['truncated_word'] = True
        page.append(item)
        size += length
    end = offset + len(page)
    result.update(
        alignment_available=True,
        offset_unit='word',
        total_words=len(words),
        text=' '.join(word['text'] for word in page),
        spelling=' '.join(word['spelling'] or '∅' for word in page),
        ipa=''.join(word['ipa'] for word in page),
        next_offset=end if end < len(words) else None,
    )
    if detail == 'words':
        result['words'] = page
        result['time_reference'] = 'original_audio'
    return result
