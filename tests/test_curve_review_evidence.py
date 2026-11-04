"""Independent observations cannot be rewritten by a curve-aware verdict."""
from copy import deepcopy
import json
import unittest
from unittest.mock import Mock

from sam3d_funscript.curve_review_evidence import alignment, expected_pairs, observe_motion, sample_windows
from sam3d_funscript.curve_review_vision import request_review
from test_motion_review import ReviewTests, proposal


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        fixture=ReviewTests();fixture.setUp();self.addCleanup(fixture.doCleanups)
        self.project=fixture.original;self.samples=fixture.samples;self.observed=proposal()['observations']

    def test_sampling_is_independent_of_curve_and_covers_middle(self):
        changed=deepcopy(self.project)
        changed['scripts']['L0']['actions']=[dict(at=0,pos=50),dict(at=8000,pos=50)]
        self.assertEqual(sample_windows(changed),sample_windows(self.project))
        windows=sample_windows(changed)
        self.assertEqual(len(windows),3);self.assertTrue(all(len(w)==4 for w in windows))
        self.assertTrue(any(3000<changed['times_ms'][i]<5000 for i in windows[1]))

    def test_observation_sees_only_clean_frames_and_exact_adjacent_pairs(self):
        request=Mock(return_value={'choices':[{'message':{'content':json.dumps(self.observed)}}]})
        result=observe_motion(self.samples,request)
        self.assertEqual(result,self.observed)
        payload=request.call_args.args[0];body=json.loads(payload['messages'][1]['content'][0]['text'])
        self.assertEqual(set(body),{'comparisons','samples'})
        self.assertNotIn('original_position',json.dumps(body))
        self.assertNotIn('settings',json.dumps(body))
        self.assertEqual(len(body['comparisons']),6)
        self.assertEqual(len([c for c in payload['messages'][1]['content'] if c['type']=='image_url']),2)

    def test_missing_duplicate_or_cross_sequence_comparisons_rejected(self):
        for kind in ('missing','duplicate','cross'):
            raw=deepcopy(self.observed)
            if kind=='missing':raw['pairs'].pop()
            elif kind=='duplicate':raw['pairs'].append(raw['pairs'][0])
            else:raw['pairs'][0].update(first=3,second=4)
            request=Mock(return_value={'choices':[{'message':{'content':json.dumps(raw)}}]})
            with self.subTest(kind=kind),self.assertRaises(ValueError):observe_motion(self.samples,request)

    def test_confident_aligned_verdict_cannot_contradict_blind_observations(self):
        raw=proposal();raw.update(sync='aligned',invert=False,reason='Looks perfectly aligned.')
        request=Mock(return_value={'choices':[{'message':{'content':json.dumps(raw)}}]})
        result=request_review(self.project,self.samples,{},request,observations=self.observed)
        self.assertEqual(result['sync'],'inverted');self.assertTrue(result['invert'])
        self.assertEqual(result['pairs'],self.observed['pairs'])

    def test_uncertain_observation_cannot_be_promoted_by_confident_model(self):
        for row in self.observed['pairs']:row['confidence']=.5
        raw=proposal();raw.update(sync='aligned',confidence=1,reason='Looks aligned.')
        request=Mock(return_value={'choices':[{'message':{'content':json.dumps(raw)}}]})
        result=request_review(self.project,self.samples,{},request,observations=self.observed)
        self.assertEqual(result['sync'],'unclear');self.assertLess(result['confidence'],.85)
        self.assertFalse(result['invert'])

    def test_static_and_flat_scripts_fail_despite_smoothness(self):
        self.project['scripts']['L0']['actions']=[dict(at=0,pos=50),dict(at=8000,pos=50)]
        self.assertEqual(alignment(self.project,self.samples,self.observed)['sync'],'misaligned')

    def test_internal_wrong_reversal_is_not_hidden_by_correct_endpoints(self):
        self.project['scripts']['L0']['actions'].append(dict(at=350,pos=0))
        self.project['scripts']['L0']['actions'].append(dict(at=500,pos=0))
        self.project['scripts']['L0']['actions'].sort(key=lambda a:a['at'])
        self.assertEqual(alignment(self.project,self.samples,self.observed)['sync'],'misaligned')

    def test_final_comparison_cannot_accept_unsupported_candidate(self):
        raw=dict(winner='candidate',confidence=1,sync='aligned',reason='Better.')
        request=Mock(return_value={'choices':[{'message':{'content':json.dumps(raw)}}]})
        result=request_review(self.project,self.samples,{},request,deepcopy(self.project),observations=self.observed)
        self.assertEqual(result['winner'],'original');self.assertEqual(result['sync'],'inverted')


if __name__=='__main__':unittest.main()
