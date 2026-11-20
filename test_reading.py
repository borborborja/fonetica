"""Meaningful invariants for preserving productions and exposing approximation."""
import copy
import unittest
from orthography import build_reading, phone_to_letters, ipa_parts


def sample(phones, text, language='ca'):
    events = [{'phone': p, 'token_index': i, 'frame_start': i, 'frame_end': i+1, 'anchor_seconds': .1+i*.1, 'start': i*.1, 'end': (i+1)*.1, 'ctc_peak': .8} for i,p in enumerate(phones)]
    source = {'events': events, 'ipa': ''.join(phones)}
    stt = {'words': [{'word': text, 'start': 0., 'end': len(phones)*.1+.1}]}
    before = copy.deepcopy((source, stt))
    result = build_reading(source, stt, language)
    assert (source, stt) == before, 'The original recognizer outputs were modified.'
    return result


class ReadingTests(unittest.TestCase):
    def test_catalan_substitution_is_not_corrected(self):
        self.assertEqual(sample(['l','a','t','ə'], 'rata')['text'], 'lata')

    def test_spanish_cluster_omission_is_not_filled_in(self):
        self.assertEqual(sample(['p','a','t','o'], 'plato', 'es')['text'], 'pato')

    def test_normal_catalan_schwa_keeps_reference_spelling(self):
        self.assertEqual(sample(['l','ə'], 'la')['text'], 'la')

    def test_diacritic_is_visible_in_ipa_and_lost_in_spelling(self):
        result = sample(['s̪','o','p','ə'], 'sopa')
        self.assertEqual(result['text'], 'sopa')
        unit = result['words'][0]['units'][0]
        self.assertEqual(unit['ipa'], 's̪')
        self.assertGreater(unit['loss'], .7)

    def test_nonstandard_initial_tap_is_a_lower_grade_approximation(self):
        result = sample(['ɾ','a','t','ə'], 'rata')
        self.assertEqual(result['text'], 'rata')
        self.assertGreater(result['words'][0]['units'][0]['loss'], 0)

    def test_insertions_are_preserved(self):
        phones = ['s','o','p','ə','ʔ']
        result = sample(phones, 'sopa')
        self.assertEqual(result['words'][0]['ipa'], ''.join(phones))
        self.assertIn('h', result['text'])

    def test_written_silent_letter_can_receive_a_produced_sound(self):
        self.assertEqual(sample(['ə','m','b'], 'amb')['text'], 'amb')

    def test_contextual_palatal_assimilation_keeps_normal_spelling(self):
        result = sample(['m','ə','ɲ','ʒ','ə','ɾ','ɛ','m'], 'menjarem')
        self.assertEqual(result['text'], 'menjarem')

    def test_affricates_and_unknown_symbols_are_not_silently_discarded(self):
        for phone in ['t͡ʃ', 'aː', 'ˈa', '<unk>', 's̪', 'ã']:
            self.assertEqual(''.join(ipa_parts(phone)), phone)

    def test_unrepresentable_lateral_gets_letters_and_high_loss(self):
        letters, loss, _ = phone_to_letters('ɬ', 'ca')
        self.assertEqual(letters, 'l'); self.assertGreater(loss, .8)

    def test_event_order_and_word_assignment(self):
        phones=['l','ə','l','a','t','ə']
        events=[{'phone':p,'token_index':i,'anchor_seconds':i*.15,'start':i*.15,'end':i*.15+.1} for i,p in enumerate(phones)]
        result=build_reading({'events':events},{'words':[{'word':'La','start':0,'end':.3},{'word':'rata','start':.3,'end':1}]})
        self.assertEqual(''.join(w['ipa'] for w in result['words']), ''.join(phones))
        self.assertEqual(result['text'], 'La lata')

    def test_long_recording_chunks_preserve_order_and_unique_edit_ids(self):
        xs,ss=[],[]
        for index,offset in enumerate([0,30,60]):
            phones=['l','a','t','ə']
            xs.append({'events':[{'phone':p,'token_index':index*4+i,'anchor_seconds':offset+i*.15,'start':offset+i*.15,'end':offset+i*.15+.1} for i,p in enumerate(phones)]})
            ss.append({'words':[{'word':'rata','start':offset,'end':offset+1}]})
        result=build_reading({'chunks':xs},{'chunks':ss})
        self.assertEqual(''.join(w['ipa'] for w in result['words']),'latə'*3)
        self.assertEqual([w['text'] for w in result['words']],['lata']*3)
        ids=[u['id'] for w in result['words'] for u in w['units']]
        self.assertEqual(len(ids),len(set(ids)))

    def test_mismatched_chunks_cannot_silently_drop_audio(self):
        with self.assertRaises(ValueError):
            build_reading({'chunks':[{'events':[]},{'events':[]}]},{'chunks':[{'words':[]}]})


if __name__ == '__main__':
    unittest.main()
