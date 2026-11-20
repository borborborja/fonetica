"""One model per process, CPU inference, no text prompts or target transcriptions."""
import argparse
import importlib.metadata
import json
import os
import time
from pathlib import Path

from settings import MODELS, ALLO_MODEL, WHISPER_MODEL, XEUS_REVISION, offline_environment
from sensitivity import decode_profiles, combine_profiles, save_scores, atomic_json, sha256, SCHEMA
_CACHE = {}


def recognize(model_name, audio_path, language='ca', interval=None, score_target=None, chunk_index=0):
    if model_name == 'whisper':
        from online_whisper import whisper_provider, transcribe
        if whisper_provider() == 'openai':
            start = time.monotonic()
            result = transcribe(audio_path, language, interval)
            elapsed = round(time.monotonic() - start, 3)
            result.update(load_seconds=0, inference_seconds=elapsed, total_seconds=elapsed, packages={})
            return result
    offline_environment()
    import torch
    torch.set_num_threads(min(4, os.cpu_count() or 1))
    start = time.monotonic()
    if model_name == 'allosaurus':
        from argparse import Namespace
        from allosaurus.app import Recognizer
        from allosaurus.am.factory import read_am
        from allosaurus.pm.factory import read_pm
        from allosaurus.lm.factory import read_lm
        config = Namespace(model=ALLO_MODEL, device_id=-1, lang='ipa', approximate=False, prior=None)
        model_dir = MODELS / 'allosaurus' / ALLO_MODEL
        # Construct directly: read_recognizer() otherwise downloads into site-packages.
        model = Recognizer(read_pm(model_dir, config), read_am(model_dir, config), read_lm(model_dir, config), config)
        loaded = time.monotonic()
        with torch.inference_mode():
            raw = model.recognize(str(audio_path), lang_id='ipa', topk=1, emit=1.0, timestamp=False)
        result = {'ipa': raw, 'raw': raw, 'phones': raw.split(), 'inventory': 'ipa (universal)', 'decoder': 'default top1, emit=1.0, no custom prior'}
    elif model_name == 'whisper':
        import whisper
        import soundfile as sf
        if model_name not in _CACHE: _CACHE[model_name] = whisper.load_model(str(MODELS / 'whisper' / (WHISPER_MODEL + '.pt')), device='cpu')
        model = _CACHE[model_name]
        options = {'start':round(interval['start']*16000),'stop':round(interval['end']*16000)} if interval else {}
        signal, rate = sf.read(audio_path,dtype='float32',**options)
        if rate != 16000:raise ValueError('Cal un àudio de 16 kHz.')
        loaded = time.monotonic()
        raw = model.transcribe(signal, language=language, task='transcribe', word_timestamps=True, fp16=False, temperature=0, condition_on_previous_text=False, verbose=None)
        words = [word for segment in raw['segments'] for word in segment.get('words', [])]
        result = {'text': raw['text'].strip(), 'words': words, 'raw': raw, 'language': language, 'model': WHISPER_MODEL, 'decoder': 'temperature=0, word_timestamps=True, no prompt, no translation'}
    else:
        import soundfile as sf
        from transformers import AutoModel
        model_dir = MODELS / 'phoneticxeus'
        if model_name not in _CACHE: _CACHE[model_name] = AutoModel.from_pretrained(str(model_dir), trust_remote_code=True, local_files_only=True).eval()
        model = _CACHE[model_name]
        options = {'start':round(interval['start']*16000),'stop':round(interval['end']*16000)} if interval else {}
        signal, rate = sf.read(audio_path, dtype='float32', **options)
        if rate != 16000 or signal.ndim != 1:
            raise ValueError('El fitxer compartit ha de ser mono i de 16 kHz.')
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
                events.append({'phone': phone, 'token_index': len(tokens)-1, 'frame_start': frame, 'frame_end': stop, 'anchor_seconds': round((frame+peak_offset+.5)*step, 4), 'start': round(frame*step, 4), 'end': round(stop*step, 4), 'ctc_peak': round(float(probabilities[frame+peak_offset, token_id]), 5)})
            frame = stop
        raw = {'processed_transcript': ''.join(t for t in tokens if not (t.startswith('<') and t.endswith('>'))).strip(), 'predicted_transcript': '/'.join(tokens)}
        result = {'ipa': raw['processed_transcript'], 'raw': raw, 'phones': tokens, 'events': events, 'timing_method': 'CTC emission anchors (20 ms frame grid), not verified phone boundaries', 'confidence_note': 'ctc_peak is an uncalibrated model score, not clinical confidence or orthographic fidelity', 'inventory': 'official IPA vocabulary', 'decoder': 'official greedy CTC, self-conditioning layers 4,8,12'}
        if score_target:
            offset=interval['start'] if interval else 0.
            scores=logits.cpu().numpy()
            result['_profiles']=decode_profiles(scores,vocab,blank,step,offset,chunk_index)
            if result['_profiles']['standard']['ipa']!=result['ipa'] or result['_profiles']['standard']['phones']!=tokens:
                raise RuntimeError('El perfil estàndard no coincideix amb la descodificació original.')
            result['_score_file']=save_scores(score_target,scores,vocab,blank,step,offset)
    end = time.monotonic()
    result.update({'device': 'cpu', 'load_seconds': round(loaded-start, 3), 'inference_seconds': round(end-loaded, 3), 'total_seconds': round(end-start, 3), 'packages': {p: importlib.metadata.version(p) for p in ['torch', 'torchaudio', 'transformers', 'allosaurus', 'numpy', 'panphon']}})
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
    windows = json.loads(args.windows.read_text()) if args.windows else [None]
    parts = []
    profile_parts=[];score_files=[]
    token_offset = 0
    for i, window in enumerate(windows):
        if args.progress:
            temp=args.progress.with_suffix('.tmp')
            temp.write_text(json.dumps({'model':args.model,'current':i+1,'total':len(windows)}));temp.replace(args.progress)
        score_target=args.output.parent/'sensitivity-cache'/f'chunk-{i:05d}.npz' if args.model=='phoneticxeus' else None
        part = recognize(args.model, args.audio, args.language, window,score_target,i)
        if '_profiles' in part:
            profile_parts.append(part.pop('_profiles'));score_files.append(part.pop('_score_file'))
        offset = window['start'] if window else 0.
        part['offset_seconds'] = offset
        for event in part.get('events', []):
            for key in ['start','end','anchor_seconds']:event[key]=round(event[key]+offset,4)
            event['token_index'] += token_offset
            event['chunk_index'] = i
        token_offset += len(part.get('phones', []))
        for word in part.get('words', []):
            for key in ['start','end']:word[key]=round(word[key]+offset,4)
        parts.append(part)
    result = dict(parts[0])
    result['chunks'] = parts
    for key in ['load_seconds','inference_seconds','total_seconds']:result[key]=round(sum(p[key] for p in parts),3)
    if args.model == 'phoneticxeus':
        result.update(ipa=''.join(p['ipa'] for p in parts),phones=[p for part in parts for p in part['phones']],events=[p for part in parts for p in part['events']])
        result['raw']={'processed_transcript':result['ipa'],'predicted_transcript':'/'.join(result['phones'])}
        profiles=combine_profiles(profile_parts)
        if profiles['standard']['ipa']!=result['ipa']:raise RuntimeError('La combinació dels perfils ha alterat l’AFI estàndard.')
        manifest={'schema':SCHEMA,'input_sha256':sha256(args.audio),'model_revision':XEUS_REVISION,'format':'NumPy NPZ, full float32 logits, lossless compression','chunks':score_files}
        atomic_json(args.output.parent/'sensitivity-cache'/'manifest.json',manifest)
        data={'schema':SCHEMA,'input_sha256':manifest['input_sha256'],'model_revision':XEUS_REVISION,'baseline_matches_original':True,'profiles':profiles,'score_cache':manifest,'score_note':'Scores are uncalibrated frame-level model outputs, not clinical confidence. Blank is a CTC alignment symbol, not physical silence.'}
        atomic_json(args.output.parent/'sensibilitat.json',data)
        result['sensitivity']={'schema':SCHEMA,'file':'sensibilitat.json','cache_manifest':'sensitivity-cache/manifest.json','available':True}
    elif args.model == 'whisper':
        result.update(text=' '.join(p['text'] for p in parts), words=[w for p in parts for w in p['words']], raw={'chunks':[p['raw'] for p in parts]})
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')


if __name__ == '__main__':
    main()
