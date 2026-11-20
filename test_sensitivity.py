import copy
import json
import tempfile
import unittest
from pathlib import Path
import numpy as np
from sensitivity import decode_profiles,save_scores,from_score_cache,combine_profiles


VOCAB=['<blank>','a','r','ɾ','t']
SCORES=np.array([[4,0,0,0,0],[2.4,3,0,0,0],[4,0,0,0,0],[2.4,0,2,1.9,0],[4,0,0,0,0],[0,0,4,0,0],[4,0,0,0,0],[4,0,0,0,5]],dtype=np.float32)


class SensitivityTests(unittest.TestCase):
    def test_profiles_change_blank_competition_without_replacing_original(self):
        scores=SCORES.copy();profiles=decode_profiles(scores,VOCAB,0,.02)
        self.assertEqual(profiles['standard']['ipa'],'art')
        self.assertEqual(profiles['conservative']['ipa'],'rt')
        self.assertEqual(profiles['exploratory']['ipa'],'arrt')
        np.testing.assert_array_equal(scores,SCORES)
        self.assertEqual(len(profiles['conservative']['removed']),1)
        self.assertTrue(any(e['change']=='inserted' for e in profiles['exploratory']['events']))

    def test_standard_matches_official_ctc_collapse_for_random_scores(self):
        import sys,torch
        from settings import MODELS
        sys.path.insert(0,str(MODELS/'phoneticxeus'))
        from pxeus.recipe.phone_recognition.greedy_ctc_strategy import ctc_collapse_vectorized
        rng=np.random.default_rng(42)
        for _ in range(12):
            scores=rng.normal(size=(35,5)).astype('float32')
            expected=ctc_collapse_vectorized(torch.from_numpy(scores.argmax(-1)[None,:]),0)[0]
            result=decode_profiles(scores,VOCAB,0,.02)['standard']
            self.assertEqual(result['phones'],[VOCAB[i] for i in expected])

    def test_alternatives_are_actual_ranked_scores_from_the_same_frame(self):
        profiles=decode_profiles(SCORES,VOCAB,0,.02)
        event=next(e for e in profiles['exploratory']['events'] if e['change']=='inserted')
        self.assertEqual([p['phone'] for p in event['alternatives'][:2]],['r','ɾ'])
        row=SCORES[event['peak_frame']];p=np.exp(row-row.max());p/=p.sum()
        self.assertAlmostEqual(event['alternatives'][0]['score'],float(p[2]),places=5)
        self.assertTrue(event['uncertain']);self.assertGreater(event['blank_score'],event['ctc_peak'])

    def test_repeated_phones_separated_by_blank_remain_repeated(self):
        values=np.array([[0,4],[0,4],[4,0],[0,4]],dtype='float32')
        self.assertEqual(decode_profiles(values,['<blank>','a'],0,.02)['standard']['ipa'],'aa')

    def test_lossless_scores_redecode_without_audio_or_model(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);item=save_scores(root/'sensitivity-cache/chunk-00000.npz',SCORES,VOCAB,0,.02,30.)
            with np.load(root/item['file'],allow_pickle=False) as saved:np.testing.assert_array_equal(saved['logits'],SCORES)
            profiles=from_score_cache(root,{'chunks':[item]})
            self.assertEqual(profiles,combine_profiles([decode_profiles(SCORES,VOCAB,0,.02,30.,0)]))
            self.assertGreaterEqual(profiles['standard']['events'][0]['start'],30.)

    def test_cache_corruption_is_detected(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);item=save_scores(root/'sensitivity-cache/chunk-00000.npz',SCORES,VOCAB,0,.02,0.)
            with (root/item['file']).open('ab') as stream:stream.write(b'changed')
            with self.assertRaises(ValueError):from_score_cache(root,{'chunks':[item]})

    def test_chunk_combination_keeps_all_emissions_and_unique_identifiers(self):
        parts=[decode_profiles(SCORES,VOCAB,0,.02,offset,index) for index,offset in enumerate([0,30,60])]
        combined=combine_profiles(parts)
        self.assertEqual(combined['standard']['ipa'],'art'*3)
        ids=[e['id'] for e in combined['standard']['events']]
        self.assertEqual(len(ids),len(set(ids)))
        self.assertEqual([e['anchor_seconds'] for e in combined['standard']['events']],sorted(e['anchor_seconds'] for e in combined['standard']['events']))

    def test_special_tokens_are_not_proposed_as_phonetic_alternatives(self):
        vocab=['<blank>','<unk>','a']
        values=np.array([[0,4,3]],dtype='float32')
        event=decode_profiles(values,vocab,0,.02)['standard']['events'][0]
        self.assertEqual([c['phone'] for c in event['alternatives']],['a'])
        self.assertEqual(event['phone'],'<unk>')


if __name__=='__main__':unittest.main()
