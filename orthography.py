"""Exploratory IPA/word alignment and reversible readable spelling.

The representation-loss rules below are hand-written heuristics, NOT calibrated
model probabilities. They quantify information lost when replacing IPA by letters.
No observed phone is changed or dropped from the preserved event sequence.
"""
import functools
import re
import threading
import unicodedata as ud

VERSION = 'reading-2'
_G2P_LOCK = threading.Lock()
_ALLOPHONES = [{'b', 'β', 'β̞', 'b̞'}, {'d', 'ð', 'ð̞', 'd̞'}, {'g', 'ɡ', 'ɣ', 'ɣ̞', 'ɡ̞'}, {'l', 'ɫ'}]
_VOWELS = set('aeiouəɛɔɐɪʊæɑɜɨʉɯɤœøy')


def norm(phone):
    return ud.normalize('NFC', phone).replace('͡', '').replace('͜', '').replace('ɡ', 'g')


@functools.lru_cache(maxsize=16384)
def distance(a, b):
    a, b = norm(a), norm(b)
    if a == b:
        return 0.0
    if any(a in group and b in group for group in _ALLOPHONES):
        return .12
    if a and b and a[0] == b[0]:
        return .35
    if a in _VOWELS and b in _VOWELS:
        return .7
    return 1.0


def align(reference, produced, cost=distance):
    """Return a monotonic alignment; every reference and produced index appears once."""
    n, m = len(reference), len(produced)
    dp = [[0.] * (m+1) for _ in range(n+1)]
    back = [[''] * (m+1) for _ in range(n+1)]
    for i in range(1, n+1):
        dp[i][0], back[i][0] = i * .95, 'D'
    for j in range(1, m+1):
        dp[0][j], back[0][j] = j * .95, 'I'
    for i in range(1, n+1):
        for j in range(1, m+1):
            value, op = min((dp[i-1][j-1]+cost(reference[i-1], produced[j-1]), 'M'), (dp[i-1][j]+.95, 'D'), (dp[i][j-1]+.95, 'I'))
            dp[i][j], back[i][j] = value, op
    pairs, i, j = [], n, m
    while i or j:
        op = back[i][j]
        if op == 'M':
            pairs.append((i-1, j-1)); i -= 1; j -= 1
        elif op == 'D':
            pairs.append((i-1, None)); i -= 1
        else:
            pairs.append((None, j-1)); j -= 1
    return list(reversed(pairs)), dp[n][m]


def ipa_parts(phone):
    # Keep affricates together and keep unknown symbols, including clinical ones.
    if norm(phone) in ['tʃ', 'dʒ', 'ts', 'dz', 'tɕ', 'dʑ'] or phone.startswith('<'):
        return [phone]
    import ipatok
    try:
        parts = ipatok.tokenise(phone, unknown=True, tones=True)
        return parts if parts and ''.join(parts) == phone else [phone]
    except ValueError:
        return [phone]


def canonical_words(words, language):
    import espeakng_loader
    from phonemizer.backend.espeak.wrapper import EspeakWrapper
    from phonemizer import phonemize
    from phonemizer.separator import Separator
    with _G2P_LOCK:
        EspeakWrapper.set_library(espeakng_loader.get_library_path())
        EspeakWrapper.set_data_path(espeakng_loader.get_data_path())
        texts = [re.sub(r'[^\wà-üÀ-Ü·’\-]', '', w, flags=re.UNICODE) or ' ' for w in words]
        rendered = phonemize(texts, language=language, backend='espeak', strip=True, with_stress=False, separator=Separator(phone='|', word=' '), language_switch='remove-flags', words_mismatch='ignore')
    output = [[p for item in text.split() for p in item.split('|') if p] for text in rendered]
    if language == 'ca':
        # Contextual palatal assimilation is a normal correspondence here,
        # rather than a blanket equivalence between /n/ and /ɲ/ everywhere.
        for phones in output:
            for i in range(len(phones)-1):
                if phones[i] == 'n' and norm(phones[i+1]) in ['ʒ', 'ʃ', 'tʃ', 'dʒ', 'ɲ', 'ʎ']:
                    phones[i] = 'ɲ'
    return output


def spelling_units(word, language):
    patterns = ['l·l', 'tll', 'rr', 'll', 'ny', 'ss', 'tx', 'tj', 'tg', 'ix', 'ig', 'qu', 'gu', 'qü', 'gü', 'ch'] if language == 'ca' else ['rr', 'll', 'ch', 'qu', 'gu', 'gü']
    units, i = [], 0
    lower = word.lower()
    while i < len(word):
        # qu/gu only form a silent-u unit before e/i; ig only as a final affricate.
        matched = next((p for p in patterns if lower.startswith(p, i) and (p not in ['qu', 'gu'] or (i+2 < len(word) and lower[i+2] in 'eéiíèï')) and (p != 'ig' or not lower[i+2:].strip('.,;:!?'))), None)
        text = word[i:i+len(matched)] if matched else word[i]
        units.append({'letters': text, 'canonical': [], 'events': []})
        i += len(text)
    return units


def candidates(text, following, language):
    s = text.lower()
    front = following[:1].lower() in 'eéiíèï'
    basic = {'a': [('a',), ('ə',)], 'e': [('e',), ('ɛ',), ('ə',)], 'i': [('i',), ('j',)], 'o': [('o',), ('ɔ',), ('u',)], 'u': [('u',), ('w',), ()], 'à': [('a',)], 'á': [('a',)], 'è': [('ɛ',)], 'é': [('e',)], 'í': [('i',)], 'ï': [('i',)], 'ò': [('ɔ',)], 'ó': [('o',)], 'ú': [('u',)], 'ü': [('u',), ('w',)], 'p': [('p',), ('b',)], 'b': [('b',), ('β',), ('p',)], 'v': [('b',), ('β',), ('v',)], 't': [('t',), ('d',)], 'd': [('d',), ('ð',), ('t',)], 'f': [('f',)], 'm': [('m',)], 'n': [('n',), ('ŋ',)], 'l': [('l',), ('ɫ',)], 'r': [('r',), ('ɾ',), ()], 'rr': [('r',)], 's': [('s',), ('z',)], 'ss': [('s',)], 'h': [()], 'qu': [('k',)], 'gu': [('g',), ('ɣ',)], 'gü': [('g', 'w')], 'qü': [('k', 'w')], 'x': [('ʃ',), ('k', 's'), ('g', 'z')], 'y': [('j',), ('ʝ',), ('i',)], 'w': [('w',)], 'k': [('k',)], 'ch': [('tʃ',)], 'ñ': [('ɲ',)], 'ç': [('s',)], 'ny': [('ɲ',)], 'll': [('ʎ',), ('ʝ',), ('j',)], 'l·l': [('l', 'l'), ('lː',)], 'tll': [('ʎ',)], 'tx': [('tʃ',)], 'tj': [('dʒ',), ('tʃ',)], 'tg': [('dʒ',), ('tʃ',)], 'ig': [('tʃ',)], 'ix': [('ʃ',), ('j', 'ʃ')]}
    if s == 'c': return [('s' if language == 'ca' else 'θ',)] if front else [('k',)]
    if s == 'g': return [('ʒ' if language == 'ca' else 'x',)] if front else [('g',), ('ɣ',)]
    if s == 'j': return [('ʒ' if language == 'ca' else 'x',)]
    if s == 'z': return [('z',), ('s',)] if language == 'ca' else [('θ',), ('s',)]
    if not any(c.isalpha() for c in s): return [()]
    return basic.get(s, [(s,)])


def attach_canonical(units, phones, language):
    # Segment the known G2P phone sequence across graphemes. This is an explicit
    # heuristic correspondence, never a replacement for the observed IPA.
    n, m = len(units), len(phones)
    costs = {(0, 0): 0.}
    back = {}
    for i, unit in enumerate(units):
        choices = candidates(unit['letters'], ''.join(u['letters'] for u in units[i+1:]), language)
        for j in range(m+1):
            if (i, j) not in costs: continue
            for size in range(min(3, m-j)+1):
                segment = phones[j:j+size]
                value = min(align(list(candidate), segment)[1] for candidate in choices)
                total = costs[i, j] + value + (.08 if size == 0 and () not in choices else 0)
                key = (i+1, j+size)
                if total < costs.get(key, 1e9):
                    costs[key], back[key] = total, (j, size)
    j = m
    for i in range(n, 0, -1):
        previous, size = back[i, j]
        units[i-1]['canonical'] = phones[previous:previous+size]
        j = previous
    return units


def phone_to_letters(phone, language, following='', initial=False):
    """Return letters, information-loss heuristic [0,1], human-readable reason."""
    p = norm(phone)
    direct = {'p':'p', 'b':'b', 't':'t', 'd':'d', 'm':'m', 'n':'n', 'f':'f', 's':'s', 'l':'l', 'a':'a', 'e':'e', 'i':'i', 'o':'o', 'u':'u'}
    if p in direct: return direct[p], 0., 'So representable amb lletres habituals.'
    if p == 'k': return ('qu' if following[:1].lower() in 'eéiíèï' else 'c'), 0., 'Grafia contextual per al so [k].'
    if p == 'g': return ('gu' if following[:1].lower() in 'eéiíèï' else 'g'), 0., 'Grafia contextual per al so [g].'
    if p == 'ɲ': return ('ny' if language == 'ca' else 'ñ'), 0., 'Grafia habitual del so.'
    if p == 'tʃ': return ('tx' if language == 'ca' else 'ch'), 0., 'Grafia habitual del so.'
    if p == 'ɾ': return 'r', (.4 if initial else 0.), 'Una r inicial no expressa inequívocament una vibrant simple.' if initial else 'Vibrant simple representable amb r.'
    if p == 'r': return ('r' if initial else 'rr'), 0., 'Vibrant múltiple.'
    special = {'β':('b', .2), 'β̞':('b', .3), 'ð':('d', .2), 'ɣ':('g', .2), 'ɫ':('l', .15), 'ŋ':('n', .35), 'ʎ':('ll', .15), 'j':('i' if language=='ca' else 'y', .2), 'w':('u', .2), 'ʝ':('y', .2 if language=='es' else .6), 'ə':('a' if language=='ca' else 'e', .35 if language=='ca' else .65), 'ɛ':('e', .2 if language=='ca' else .5), 'ɔ':('o', .2 if language=='ca' else .5), 'ʃ':('x' if language=='ca' else 'sh', .15 if language=='ca' else .65), 'ʒ':('j' if language=='ca' else 'y', .2 if language=='ca' else .7), 'dʒ':('tj' if language=='ca' else 'y', .2 if language=='ca' else .6), 'z':('z' if language=='ca' else 's', .2 if language=='ca' else .6), 'θ':('s' if language=='ca' else ('c' if following[:1] in 'ei' else 'z'), .65 if language=='ca' else 0.), 'x':('h' if language=='ca' else 'j', .85 if language=='ca' else 0.), 'ʀ':('r' if initial else 'rr', .85), 'ʁ':('r' if initial else 'rr', .85), 'ɹ':('r', .7), 'ʔ':('h', .95), 'ɐ':('a', .5), 'ɪ':('i', .4), 'ʊ':('u', .4), 'æ':('a', .6), 'ɑ':('a', .5), 'ɜ':('e', .6), 'ø':('e', .65), 'y':('i', .65), 'ɨ':('i', .6), 'ʉ':('u', .6), 'ɯ':('u', .6), 'ʂ':('s', .75), 'ɕ':('x' if language=='ca' else 'sh', .75), 'ɽ':('r', .75), 'v':('v', .15 if language=='ca' else .6)}
    extra = {'ɬ':'l', 'ɮ':'l', 'ʋ':'v', 'ɸ':'f', 'ɱ':'m', 'ɳ':'n', 'ɴ':'n', 'χ':('h' if language=='ca' else 'j'), 'ɢ':'g', 'ɟ':'g', 'c':'c', 'ɖ':'d', 'ʈ':'t', 'ɻ':'r', 'ɺ':'l', 'ʐ':('z' if language=='ca' else 's'), 'ʑ':('j' if language=='ca' else 'y'), 'ɘ':'e', 'ɵ':'o', 'ʌ':'a', 'ɒ':'o', 'ʏ':'i', 'ɓ':'b', 'ɗ':'d', 'ɠ':'g', 'ʙ':'b'}
    if p in extra:
        return extra[p], .85, 'Aproximació a un so pròxim; la grafia no conserva el punt o el mode d’articulació.'
    if p in special:
        letters, loss = special[p]
        return letters, loss, 'La grafia aproxima el so i pot perdre algun tret fonètic.' if loss else 'Grafia habitual del so.'
    base = ''.join(c for c in ud.normalize('NFD', p) if not ud.combining(c)).replace('ː', '').replace('ʰ', '').replace('ʲ', '').replace('ʷ', '')
    if base != p and base:
        letters, loss, _ = phone_to_letters(base, language, following, initial)
        return letters, max(loss, .8), 'Es perden diacrítics, durada o altres detalls de la producció; consulta l’AFI.'
    return '·', 1., 'So sense una aproximació ortogràfica prou definida; consulta l’AFI.'


def render_unit(unit, language, following='', initial=False):
    original = unit['letters']
    actual = [event['phone'] for event in unit['events']]
    reference = unit['canonical']
    same = len(actual) == len(reference) and all(distance(a, b) <= .12 for a, b in zip(reference, actual))
    if same:
        return original, 0., 'Grafia de la paraula de suport, compatible amb els sons assignats.'
    if not actual:
        return (original if not reference else ''), 0., 'No s’ha assignat cap so a aquest fragment de la paraula.'
    rendered = [phone_to_letters(p, language, following, initial and i == 0) for i, p in enumerate(actual)]
    letters = ''.join(item[0] for item in rendered)
    if original and original[0].isupper(): letters = letters[:1].upper()+letters[1:]
    return letters, max(item[1] for item in rendered), ' '.join(dict.fromkeys(item[2] for item in rendered))


def build_reading(xeus, stt, language='ca'):
    if language not in ['ca', 'es']: raise ValueError('Llengua no admesa.')
    if xeus.get('chunks') and stt.get('chunks'):
        if len(xeus['chunks']) != len(stt['chunks']):
            raise ValueError('Els blocs fonètics i de text no coincideixen; cal revisar el processament.')
        readings=[]
        for index,(xpart,spart) in enumerate(zip(xeus['chunks'],stt['chunks'])):
            if not xpart.get('events') and not spart.get('words'):continue
            if not xpart.get('events'):
                readings.append({'words':[{'id':f'c{index}empty{i}','reference':w['word'].strip(),'ipa':'','start':w['start'],'end':w['end'],'units':[],'text':'','alignment_review':True} for i,w in enumerate(spart['words'])],'events_preserved':0})
                continue
            if not spart.get('words'):
                events=xpart.get('events',[])
                units=[]
                for i,event in enumerate(events):
                    letters,loss,reason=phone_to_letters(event['phone'],language,initial=i==0)
                    units.append({'id':f'c{index}orphan{i}','letters':'','text':letters,'canonical':[],'events':[event],'ipa':event['phone'],'loss':loss,'reason':reason,'changed':True})
                readings.append({'words':[{'id':f'c{index}orphan','reference':'⟦sense paraula assignada⟧','ipa':''.join(e['phone'] for e in events),'start':events[0]['start'],'end':events[-1]['end'],'units':units,'text':''.join(u['text'] for u in units),'alignment_review':True}],'events_preserved':len(events)})
                continue
            part=build_reading(xpart,spart,language)
            for word in part['words']:
                word['id']=f'c{index}'+word['id']
                for unit in word['units']:unit['id']=f'c{index}'+unit['id']
            readings.append(part)
        words=[word for part in readings for word in part['words']]
        return {'version':VERSION,'language':language,'words':words,'text':' '.join(w['text'] for w in words),'events_preserved':sum(p['events_preserved'] for p in readings),'method':'Contiguous pause-aware windows; independent monotonic alignment per window','loss_meaning':'Heuristic orthographic information loss, not clinical confidence','timing_meaning':'Approximate CTC and STT anchors'}
    words = stt.get('words', [])
    if not words:
        raise ValueError('El STT no ha proposat paraules. L’AFI original continua disponible.')
    texts = [word['word'].strip() for word in words]
    canonical = canonical_words(texts, language)
    reference, output = [], []
    for wi, (word, phones) in enumerate(zip(words, canonical)):
        units = attach_canonical(spelling_units(texts[wi], language), phones, language)
        for ui, unit in enumerate(units):
            unit['id'] = f'w{wi}u{ui}'
            for phone in unit['canonical']:
                reference.append({'phone': phone, 'word_index': wi, 'unit_index': ui, 'start': word['start'], 'end': word['end']})
        output.append({'id': f'w{wi}', 'reference': texts[wi], 'stt_start': word['start'], 'stt_end': word['end'], 'units': units})
    produced = []
    for event in xeus.get('events', []):
        for part in ipa_parts(event['phone']):
            produced.append(dict(event, phone=part, source_phone=event['phone']))
    if not produced: raise ValueError('Falten els instants dels sons. Torna a processar la mostra amb la versió actual.')
    def pair_cost(a, b):
        t = b['anchor_seconds']
        outside = max(a['start']-t-.2, t-a['end']-.2, 0)
        return distance(a['phone'], b['phone']) + min(.5, outside*.7)
    pairs, _ = align(reference, produced, pair_cost)
    cursor, insertion_target = 0, None
    for pair_index, (ref_index, actual_index) in enumerate(pairs):
        if ref_index is not None:
            cursor, insertion_target = ref_index, None
        if actual_index is None: continue
        if not reference:
            output[0]['units'].append({'id': f'extra{actual_index}', 'letters': '', 'canonical': [], 'events': [produced[actual_index]]})
            continue
        # Insertions remain attached to an adjacent word, never discarded.
        anchor = reference[min(cursor, len(reference)-1)]
        target = (anchor['word_index'], anchor['unit_index'])
        if ref_index is None:
            target = insertion_target or target
            next_ref = next((reference[a] for a,b in pairs[pair_index+1:] if a is not None), None)
            wi, ui = target
            end = next_ref['unit_index'] if next_ref and next_ref['word_index'] == wi else len(output[wi]['units'])
            # An otherwise silent written letter can receive an inserted sound:
            # [amb] should map to «amb», not «ambb» through a duplicated b.
            for candidate_index in range(ui+1, end):
                unit = output[wi]['units'][candidate_index]
                options = candidates(unit['letters'], '', language)
                if not unit['canonical'] and not unit['events'] and any(len(option)==1 and distance(option[0], produced[actual_index]['phone']) <= .12 for option in options):
                    target = (wi, candidate_index)
                    break
            insertion_target = target
        output[target[0]]['units'][target[1]]['events'].append(produced[actual_index])
    count = 0
    for word in output:
        events = [e for unit in word['units'] for e in unit['events']]
        word['ipa'] = ''.join(e['phone'] for e in events)
        word['start'] = max(0., min([e['start'] for e in events] or [word['stt_start']])-.08)
        word['end'] = max([e['end'] for e in events] or [word['stt_end']])+.08
        word['alignment_review'] = not events or any(not unit['events'] and unit['canonical'] for unit in word['units'])
        for ui, unit in enumerate(word['units']):
            following = ''.join(u['letters'] for u in word['units'][ui+1:])
            text, loss, reason = render_unit(unit, language, following, ui == 0)
            unit.update(text=text, loss=round(loss, 3), reason=reason, ipa=''.join(e['phone'] for e in unit['events']), changed=text != unit['letters'])
            count += len(unit['events'])
        word['text'] = ''.join(unit['text'] for unit in word['units'])
    flattened = [event for word in output for unit in word['units'] for event in unit['events']]
    assert count == len(produced) and flattened == produced, 'An observed phone was lost or reordered during alignment.'
    return {'version': VERSION, 'language': language, 'words': output, 'text': ' '.join(word['text'] for word in output), 'events_preserved': count, 'method': 'Monotonic phonetic edit alignment with soft STT temporal anchors; grapheme and readable-spelling rules are heuristic', 'loss_meaning': 'Hand-written estimate of phonetic information lost in spelling; NOT a model probability, clinical score, or error diagnosis', 'timing_meaning': 'Approximate word intervals derived from CTC emission anchors and STT; require review'}
