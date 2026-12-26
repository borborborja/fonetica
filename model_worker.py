"""One model per process, CPU inference, no text prompts or target transcriptions."""

import argparse
import importlib.metadata
import json
import time
from dataclasses import asdict
from functools import lru_cache
from pathlib import Path

import online_whisper
from model_catalog import fast_path, whisper_engine
from online_whisper import whisper_provider
from sensitivity import (
    SCHEMA,
    atomic_json,
    combine_profiles,
    decode_profiles,
    save_scores,
    sha256,
)
from settings import (
    ALLO_MODEL,
    MODELS,
    WHISPER_MODEL,
    XEUS_REVISION,
    offline_environment,
)

_CACHE = {}


@lru_cache(maxsize=2)
def packages(fast):
    names = (
        ['faster-whisper', 'ctranslate2', 'numpy']
        if fast
        else ['torch', 'torchaudio', 'transformers', 'allosaurus', 'numpy', 'panphon']
    )
    return {name: importlib.metadata.version(name) for name in names}


def prepare_model(name, threads):
    if name in _CACHE:
        return _CACHE[name]
    if name == 'whisper' and whisper_provider() == 'openai':
        return None
    offline_environment()
    if name == 'whisper' and whisper_engine() == 'faster-whisper':
        import ctranslate2
        from faster_whisper import WhisperModel

        supported = ctranslate2.get_supported_compute_types('cpu')
        precision = 'int8' if 'int8' in supported else 'float32'
        model = WhisperModel(
            str(fast_path(MODELS)),
            device='cpu',
            compute_type=precision,
            cpu_threads=threads,
            num_workers=1,
            local_files_only=True,
        )
    else:
        import torch

        torch.set_num_threads(threads)
        if name == 'phoneticxeus':
            from transformers import AutoModel

            from download_models import xeus_installed

            if not xeus_installed(MODELS, verify_code=True):
                raise RuntimeError('Cal verificar la instal·lació de PhoneticXeus.')
            model = AutoModel.from_pretrained(
                str(MODELS / 'phoneticxeus'), trust_remote_code=True, local_files_only=True
            ).eval()
        elif name == 'whisper':
            import whisper

            model = whisper.load_model(str(MODELS / 'whisper' / (WHISPER_MODEL + '.pt')), device='cpu')
        else:
            return None
    _CACHE[name] = model
    return model


def read_signal(audio_path, interval):
    import soundfile as sf

    options = (
        {'start': round(interval['start'] * 16000), 'stop': round(interval['end'] * 16000)}
        if interval
        else {}
    )
    signal, rate = sf.read(audio_path, dtype='float32', **options)
    if rate != 16000 or signal.ndim != 1 or len(signal) == 0:
        raise ValueError('El fitxer compartit ha de ser mono i de 16 kHz.')
    return signal, rate


def local_transcript(model, signal, language, fast):
    if fast:
        segments, _ = model.transcribe(
            signal,
            language=language,
            task='transcribe',
            word_timestamps=True,
            beam_size=1,
            best_of=1,
            temperature=0,
            condition_on_previous_text=False,
            vad_filter=False,
        )
        parts = [asdict(segment) for segment in segments]
        raw = {'text': ''.join(s['text'] for s in parts), 'segments': parts, 'language': language}
        precision = model.model.compute_type
    else:
        raw = model.transcribe(
            signal,
            language=language,
            task='transcribe',
            word_timestamps=True,
            fp16=False,
            temperature=0,
            condition_on_previous_text=False,
            verbose=None,
        )
        precision = 'float32'
    # Separate objects so global offsets never change per-window raw timestamps.
    words = [dict(word) for segment in raw['segments'] for word in segment.get('words') or []]
    return {
        'text': raw['text'].strip(),
        'words': words,
        'raw': raw,
        'language': language,
        'model': WHISPER_MODEL,
        'provider': 'local',
        'engine': whisper_engine(),
        'precision': precision,
        'decoder': 'temperature=0, word_timestamps=True, no prompt, no translation',
    }


def recognize(
    model_name, audio_path, language='ca', interval=None, score_target=None, chunk_index=0, threads=4
):
    start = time.monotonic()
    if model_name == 'whisper' and whisper_provider() == 'openai':
        result = online_whisper.transcribe(audio_path, language, interval)
        elapsed = round(time.monotonic() - start, 3)
        result.update(load_seconds=0, inference_seconds=elapsed, total_seconds=elapsed, packages={})
        return result
    model = prepare_model(model_name, threads)
    fast = model_name == 'whisper' and whisper_engine() == 'faster-whisper'
    if not fast:
        import torch
    if model_name == 'allosaurus':
        from argparse import Namespace

        from allosaurus.am.factory import read_am
        from allosaurus.app import Recognizer
        from allosaurus.lm.factory import read_lm
        from allosaurus.pm.factory import read_pm

        config = Namespace(model=ALLO_MODEL, device_id=-1, lang='ipa', approximate=False, prior=None)
        model_dir = MODELS / 'allosaurus' / ALLO_MODEL
        # Construct directly: read_recognizer() otherwise downloads into site-packages.
        model = Recognizer(
            read_pm(model_dir, config), read_am(model_dir, config), read_lm(model_dir, config), config
        )
        loaded = time.monotonic()
        with torch.inference_mode():
            raw = model.recognize(str(audio_path), lang_id='ipa', topk=1, emit=1.0, timestamp=False)
        result = {
            'ipa': raw,
            'raw': raw,
            'phones': raw.split(),
            'inventory': 'ipa (universal)',
            'decoder': 'default top1, emit=1.0, no custom prior',
        }
    elif model_name == 'whisper':
        signal, _ = read_signal(audio_path, interval)
        loaded = time.monotonic()
        result = local_transcript(model, signal, language, fast)
    else:
        signal, rate = read_signal(audio_path, interval)
        loaded = time.monotonic()
        with torch.inference_mode():
            logits = model(torch.from_numpy(signal)).logits[0]
            probabilities = logits.softmax(-1)
            winners = logits.argmax(-1).tolist()
        vocab = model.model.token_list
        blank = model.model.get_blank_id()
        step = model.model.points_by_frames() / rate
        events, tokens = [], []
        frame = 0
        # Identical collapse to the official greedy decoder. Keep CTC emission
        # anchors separately: they are not verified phone boundaries.
        while frame < len(winners):
            stop = frame + 1
            while stop < len(winners) and winners[stop] == winners[frame]:
                stop += 1
            token_id = winners[frame]
            if token_id != blank:
                phone = vocab[token_id]
                tokens.append(phone)
                peak_offset = int(probabilities[frame:stop, token_id].argmax())
                events.append(
                    {
                        'phone': phone,
                        'token_index': len(tokens) - 1,
                        'frame_start': frame,
                        'frame_end': stop,
                        'anchor_seconds': round((frame + peak_offset + 0.5) * step, 4),
                        'start': round(frame * step, 4),
                        'end': round(stop * step, 4),
                        'ctc_peak': round(float(probabilities[frame + peak_offset, token_id]), 5),
                    }
                )
            frame = stop
        raw = {
            'processed_transcript': ''.join(
                t for t in tokens if not (t.startswith('<') and t.endswith('>'))
            ).strip(),
            'predicted_transcript': '/'.join(tokens),
        }
        result = {
            'ipa': raw['processed_transcript'],
            'raw': raw,
            'phones': tokens,
            'events': events,
            'timing_method': 'CTC emission anchors (20 ms frame grid), not verified phone boundaries',
            'confidence_note': 'ctc_peak is an uncalibrated model score, not clinical confidence or orthographic fidelity',
            'inventory': 'official IPA vocabulary',
            'decoder': 'official greedy CTC, self-conditioning layers 4,8,12',
        }
        if score_target:
            offset = interval['start'] if interval else 0.0
            scores = logits.cpu().numpy()
            result['_profiles'] = decode_profiles(scores, vocab, blank, step, offset, chunk_index)
            if (
                result['_profiles']['standard']['ipa'] != result['ipa']
                or result['_profiles']['standard']['phones'] != tokens
            ):
                raise RuntimeError('El perfil estàndard no coincideix amb la descodificació original.')
            result['_score_file'] = save_scores(score_target, scores, vocab, blank, step, offset)
    end = time.monotonic()
    result.update(
        device='cpu',
        threads=threads,
        load_seconds=round(loaded - start, 3),
        inference_seconds=round(end - loaded, 3),
        total_seconds=round(end - start, 3),
        packages=packages(fast),
    )
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--model', choices=['allosaurus', 'phoneticxeus', 'whisper'], required=True)
    parser.add_argument('--language', choices=['ca', 'es'], default='ca')
    parser.add_argument('--audio', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--windows', type=Path)
    parser.add_argument('--progress', type=Path)
    args = parser.parse_args()
    process(args)


def process(args, threads=4):
    windows = json.loads(args.windows.read_text()) if args.windows else [None]
    parts = []
    profile_parts = []
    score_files = []
    token_offset = 0

    def report(phase, current, completed, preview=''):
        if args.progress:
            atomic_json(
                args.progress,
                {
                    'model': args.model,
                    'phase': phase,
                    'current': current,
                    'completed': completed,
                    'total': len(windows),
                    'preview': preview,
                },
            )

    started = time.monotonic()
    if args.model not in _CACHE:
        report('loading', 1, 0)
        prepare_model(args.model, threads)
    load_time = time.monotonic() - started
    preview = ''
    for i, window in enumerate(windows):
        report('inference', i + 1, i, preview)
        score_target = (
            args.output.parent / 'sensitivity-cache' / f'chunk-{i:05d}.npz'
            if args.model == 'phoneticxeus'
            else None
        )
        part = recognize(args.model, args.audio, args.language, window, score_target, i, threads)
        if i == 0:
            part['load_seconds'] = round(part['load_seconds'] + load_time, 3)
            part['total_seconds'] = round(part['total_seconds'] + load_time, 3)
        preview = part.get('ipa', part.get('text', ''))[-180:]
        if '_profiles' in part:
            profile_parts.append(part.pop('_profiles'))
            score_files.append(part.pop('_score_file'))
        offset = window['start'] if window else 0.0
        part['offset_seconds'] = offset
        for event in part.get('events', []):
            for key in ['start', 'end', 'anchor_seconds']:
                event[key] = round(event[key] + offset, 4)
            event['token_index'] += token_offset
            event['chunk_index'] = i
        token_offset += len(part.get('phones', []))
        for word in part.get('words', []):
            for key in ['start', 'end']:
                word[key] = round(word[key] + offset, 4)
        parts.append(part)
    report('saving', len(windows), len(windows), preview)
    result = dict(parts[0])
    result['chunks'] = parts
    for key in ['load_seconds', 'inference_seconds', 'total_seconds']:
        result[key] = round(sum(p[key] for p in parts), 3)
    if args.model == 'phoneticxeus':
        result.update(
            ipa=''.join(p['ipa'] for p in parts),
            phones=[p for part in parts for p in part['phones']],
            events=[p for part in parts for p in part['events']],
        )
        result['raw'] = {
            'processed_transcript': result['ipa'],
            'predicted_transcript': '/'.join(result['phones']),
        }
        profiles = combine_profiles(profile_parts)
        if profiles['standard']['ipa'] != result['ipa']:
            raise RuntimeError('La combinació dels perfils ha alterat l’AFI estàndard.')
        manifest = {
            'schema': SCHEMA,
            'input_sha256': sha256(args.audio),
            'model_revision': XEUS_REVISION,
            'format': 'NumPy NPZ, full float32 logits, lossless compression',
            'chunks': score_files,
        }
        atomic_json(args.output.parent / 'sensitivity-cache' / 'manifest.json', manifest)
        data = {
            'schema': SCHEMA,
            'input_sha256': manifest['input_sha256'],
            'model_revision': XEUS_REVISION,
            'baseline_matches_original': True,
            'profiles': profiles,
            'score_cache': manifest,
            'score_note': 'Scores are uncalibrated frame-level model outputs, not clinical confidence. Blank is a CTC alignment symbol, not physical silence.',
        }
        atomic_json(args.output.parent / 'sensibilitat.json', data)
        result['sensitivity'] = {
            'schema': SCHEMA,
            'file': 'sensibilitat.json',
            'cache_manifest': 'sensitivity-cache/manifest.json',
            'available': True,
        }
    elif args.model == 'whisper':
        result.update(
            text=' '.join(p['text'] for p in parts),
            words=[w for p in parts for w in p['words']],
            raw={'chunks': [p['raw'] for p in parts]},
        )
    atomic_json(args.output, result)
    report('done', len(windows), len(windows), preview)


if __name__ == '__main__':
    main()
