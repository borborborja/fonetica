"""Experimental CTC emission profiles, decoded solely from saved model scores.

Biases affect only CTC blank competition. They are not clinical sensitivity
settings or calibrated confidence levels. Standard is exactly greedy argmax.
"""

import functools
import hashlib
import json
from pathlib import Path

import numpy as np

from job_store import atomic_json as atomic_json

SCHEMA = 1
PROFILES = {
    'conservative': {
        'label': 'Conservador',
        'blank_bias': 0.7,
        'description': 'Prioritza emissions amb més suport davant del símbol blank.',
    },
    'standard': {
        'label': 'Estàndard',
        'blank_bias': 0.0,
        'description': 'Descodificació greedy original de PhoneticXeus, sense ajust.',
    },
    'exploratory': {
        'label': 'Exploratori',
        'blank_bias': -0.7,
        'description': 'Afavoreix emissions més febles davant del símbol blank.',
    },
}


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def save_scores(path, logits, vocab, blank, step, offset):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    values = np.asarray(logits, dtype=np.float32)
    temp = path.with_suffix('.partial')
    with temp.open('wb') as stream:
        np.savez_compressed(
            stream,
            logits=values,
            vocab=np.asarray(vocab),
            blank=np.int32(blank),
            step=np.float64(step),
            offset=np.float64(offset),
        )
    temp.replace(path)
    return {
        'file': str(path.relative_to(path.parent.parent)),
        'sha256': sha256(path),
        'frames': len(values),
        'offset_seconds': offset,
        'precision': 'float32, lossless compression',
    }


def mark_edits(reference, events):
    """Align per short inference window, never a quadratic whole-recording DP."""
    if [e['phone'] for e in reference] == [e['phone'] for e in events]:
        for old, new in zip(reference, events):
            new.update(change='unchanged', reference_event_id=old['id'])
        return []
    n, m = len(reference), len(events)
    dp = [[i] + [0] * m for i in range(n + 1)]
    dp[0] = list(range(m + 1))
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            dp[i][j] = min(
                dp[i - 1][j - 1] + (reference[i - 1]['phone'] != events[j - 1]['phone']),
                dp[i - 1][j] + 1,
                dp[i][j - 1] + 1,
            )
    i, j = n, m
    removed = []
    while i or j:
        if i and j and dp[i][j] == dp[i - 1][j - 1] + (reference[i - 1]['phone'] != events[j - 1]['phone']):
            events[j - 1].update(
                change='unchanged' if reference[i - 1]['phone'] == events[j - 1]['phone'] else 'substituted',
                reference_event_id=reference[i - 1]['id'],
            )
            i -= 1
            j -= 1
        elif i and dp[i][j] == dp[i - 1][j] + 1:
            removed.append({k: reference[i - 1][k] for k in ['id', 'phone', 'anchor_seconds']})
            i -= 1
        else:
            events[j - 1].update(change='inserted', reference_event_id=None)
            j -= 1
    return list(reversed(removed))


def decode_profiles(logits, vocab, blank, step, offset=0.0, chunk_index=0):
    values = np.asarray(logits, dtype=np.float32)
    if values.ndim != 2 or values.shape[1] != len(vocab) or not np.isfinite(values).all():
        raise ValueError('Puntuacions fonètiques no vàlides.')
    shifted = values - values.max(axis=1, keepdims=True)
    probabilities = np.exp(shifted)
    probabilities /= probabilities.sum(axis=1, keepdims=True)
    valid = [
        i
        for i, phone in enumerate(vocab)
        if i != blank and phone and not (phone.startswith('<') and phone.endswith('>'))
    ]
    profiles = {}
    ranked_peaks = {}
    valid_ids = np.asarray(valid, dtype=int)
    for profile, settings in PROFILES.items():
        adjusted = values.copy()
        adjusted[:, blank] += settings['blank_bias']
        winners = adjusted.argmax(axis=1)
        events = []
        tokens = []
        frame = 0
        while frame < len(winners):
            stop = frame + 1
            while stop < len(winners) and winners[stop] == winners[frame]:
                stop += 1
            token = int(winners[frame])
            if token != blank:
                peak = frame + int(probabilities[frame:stop, token].argmax())
                if peak not in ranked_peaks:
                    # Stable sorting preserves vocabulary order on ties. The three
                    # profiles usually share the same peak, so compute this once.
                    order = np.argsort(-values[peak, valid_ids], kind='stable')
                    ranked_peaks[peak] = valid_ids[order[:3]].tolist()
                ranked = ranked_peaks[peak]
                gap = float(values[peak, ranked[0]] - values[peak, ranked[1]]) if len(ranked) > 1 else None
                alternatives = [
                    {
                        'phone': vocab[i],
                        'score': round(float(probabilities[peak, i]), 6),
                        'logit_gap': round(float(values[peak, ranked[0]] - values[peak, i]), 4),
                        'close': float(values[peak, ranked[0]] - values[peak, i]) <= 1.5,
                    }
                    for i in ranked
                ]
                phone = vocab[token]
                tokens.append(phone)
                events.append(
                    {
                        'id': f'c{chunk_index}e{len(events)}',
                        'phone': phone,
                        'start': round(offset + frame * step, 4),
                        'end': round(offset + stop * step, 4),
                        'anchor_seconds': round(offset + (peak + 0.5) * step, 4),
                        'frame_start': frame,
                        'frame_end': stop,
                        'peak_frame': peak,
                        'chunk_index': chunk_index,
                        'ctc_peak': round(float(probabilities[peak, token]), 6),
                        'blank_score': round(float(probabilities[peak, blank]), 6),
                        'alternatives': alternatives,
                        'uncertain': (gap is not None and gap < 1.0)
                        or float(values[peak, token] - values[peak, blank]) < 0.5,
                    }
                )
            frame = stop
        profiles[profile] = {
            **settings,
            'id': profile,
            'phones': tokens,
            'ipa': ''.join(p for p in tokens if not (p.startswith('<') and p.endswith('>'))).strip(),
            'events': events,
        }
    reference = profiles['standard']['events']
    for profile in profiles.values():
        profile['removed'] = mark_edits(reference, profile['events'])
        profile['changes'] = sum(e['change'] != 'unchanged' for e in profile['events']) + len(
            profile['removed']
        )
    return profiles


def combine_profiles(parts):
    combined = {}
    for key, settings in PROFILES.items():
        items = [p[key] for p in parts]
        combined[key] = {
            **settings,
            'id': key,
            'ipa': ''.join(p['ipa'] for p in items),
            'phones': [v for p in items for v in p['phones']],
            'events': [e for p in items for e in p['events']],
            'removed': [e for p in items for e in p['removed']],
            'changes': sum(p['changes'] for p in items),
        }
    return combined


def from_score_cache(folder, manifest):
    parts = []
    for index, item in enumerate(manifest['chunks']):
        path = Path(folder) / item['file']
        if (
            path.parent.resolve() != (Path(folder) / 'sensitivity-cache').resolve()
            or sha256(path) != item['sha256']
        ):
            raise ValueError('La memòria de puntuacions no supera la verificació.')
        with np.load(path, allow_pickle=False) as saved:
            parts.append(
                decode_profiles(
                    saved['logits'],
                    saved['vocab'].tolist(),
                    int(saved['blank']),
                    float(saved['step']),
                    float(saved['offset']),
                    index,
                )
            )
    return combine_profiles(parts)


@functools.lru_cache(maxsize=4)
def _read_data(path, stamp, size):
    return json.loads(Path(path).read_text())


def load_data(folder, record):
    path = Path(folder) / 'sensibilitat.json'
    if not path.exists():
        return None
    stat = path.stat()
    data = _read_data(str(path), stat.st_mtime_ns, stat.st_size)
    if data.get('schema') != SCHEMA or data.get('input_sha256') != record.get('audio', {}).get('sha256'):
        return None
    return data


def summary(folder, record):
    preparation = record.get('sensitivity_preparation', {})
    if record.get('status') in ['queued', 'running']:
        return {
            'available': False,
            'status': 'processing',
            'message': 'Els perfils estaran disponibles quan acabi la transcripció.',
        }
    if preparation.get('status') in ['queued', 'running']:
        return {
            'available': False,
            'status': preparation['status'],
            'message': preparation.get('stage', 'Preparant els perfils'),
        }
    data = load_data(folder, record)
    if not data:
        return {
            'available': False,
            'status': preparation.get('status', 'missing'),
            'error': preparation.get('error'),
            'profiles': PROFILES,
        }
    profiles = {}
    for key, profile in data['profiles'].items():
        profiles[key] = {
            k: profile[k] for k in ['id', 'label', 'blank_bias', 'description', 'ipa', 'changes', 'removed']
        }
        profiles[key]['events'] = [
            {k: e[k] for k in ['id', 'phone', 'start', 'end', 'anchor_seconds', 'change', 'uncertain']}
            for e in profile['events']
        ]
    stat = (Path(folder) / 'sensibilitat.json').stat()
    return {
        'available': True,
        'schema': SCHEMA,
        'cache_key': str(stat.st_mtime_ns),
        'baseline_matches_original': data['baseline_matches_original'],
        'profiles': profiles,
        'score_note': data['score_note'],
    }
