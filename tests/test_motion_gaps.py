"""Known hidden trajectories and cases where reconstruction must abstain."""
import unittest

import numpy as np

from sam3d_funscript.motion_gaps import repeat_gaps


class MotionGapTests(unittest.TestCase):
    def setUp(self):
        self.times = np.arange(0, 9000, 40.)
        self.truth = .08*np.sin(2*np.pi*self.times/1000)+.015*np.sin(4*np.pi*self.times/1000+.3)
        self.hidden = (self.times >= 3960) & (self.times < 4440)

    def fill(self, truth=None, hidden=None, segments=None, limit=1500):
        truth = self.truth if truth is None else truth
        hidden = self.hidden if hidden is None else hidden
        values = truth.copy(); values[hidden] = np.nan
        before = values.copy()
        result = repeat_gaps(self.times, values, np.zeros(len(values), int) if segments is None else segments, limit)
        np.testing.assert_equal(values, before)
        np.testing.assert_array_equal(result[0][~hidden], truth[~hidden])
        return result

    def test_hidden_asymmetric_cycle_joins_observations(self):
        filled, inferred, reports = self.fill()
        np.testing.assert_array_equal(inferred, self.hidden)
        self.assertLess(np.sqrt(np.mean((filled[inferred]-self.truth[inferred])**2)), .001)
        self.assertEqual(len(reports), 1)
        self.assertAlmostEqual(reports[0]['period_ms'], 1000, delta=5)
        self.assertEqual((reports[0]['start_ms'], reports[0]['end_ms']), (3960, 4440))
        # Leaving/returning samples should not introduce an artificial sharp step.
        np.testing.assert_allclose(np.diff(filled)[98:113], np.diff(self.truth)[98:113], atol=.001)

    def test_repeated_exits_use_observations_from_other_cycles(self):
        hidden = self.truth > .055
        filled, inferred, _ = self.fill(hidden=hidden)
        middle = hidden & (self.times > 2500) & (self.times < 6500)
        self.assertTrue(inferred[middle].all())
        self.assertLess(np.max(abs(filled[inferred]-self.truth[inferred])), .003)

    def test_noise_and_changed_motion_are_not_filled(self):
        rng = np.random.default_rng(31)
        noise = rng.normal(0, .07, len(self.times))
        changed = self.truth.copy(); changed[self.times >= 4440] = .08*np.sin(2*np.pi*self.times[self.times >= 4440]/700)
        offset = self.truth.copy(); offset[self.times >= 4440] += .15
        stopped = self.truth.copy(); stopped[self.times >= 4440] = .02
        for values in (noise, changed, offset, stopped, np.zeros(len(self.times))):
            with self.subTest(values=values[:2]):
                filled, inferred, reports = self.fill(truth=values)
                self.assertFalse(inferred.any()); self.assertEqual(reports, [])
                self.assertTrue(np.isnan(filled[self.hidden]).all())

    def test_long_missing_edges_and_section_boundaries_stay_missing(self):
        for hidden in ((self.times < 1000), (self.times > 7500), (self.times >= 3000)&(self.times < 6000)):
            with self.subTest(hidden=int(hidden.sum())):
                self.assertFalse(self.fill(hidden=hidden)[1].any())
        self.assertFalse(self.fill(limit=200)[1].any())
        self.assertFalse(self.fill(limit=0)[1].any())
        self.assertFalse(self.fill(segments=(self.times >= 4200).astype(int))[1].any())
        # A decoding/coverage discontinuity is also a boundary, even within a region.
        self.times[self.times >= 4200] += 500
        self.assertFalse(self.fill()[1].any())

    def test_irregular_timestamps_and_small_noise(self):
        rng = np.random.default_rng(12)
        self.times += rng.uniform(-5, 5, len(self.times))
        self.truth = .06*np.sin(2*np.pi*self.times/800)+rng.normal(0, .0007, len(self.times))
        filled, inferred, _ = self.fill()
        self.assertTrue(inferred[self.hidden].all())
        self.assertLess(np.sqrt(np.mean((filled[inferred]-self.truth[inferred])**2)), .003)

    def variable_motion(self):
        self.times = np.arange(0, 9000, 1000/60)
        phase = 2*np.pi*(self.times/650+.16*np.sin(self.times/1300))
        self.truth = .08*(1+.24*np.sin(self.times/700))*np.sin(phase)
        self.hidden = self.truth < -.025

    def test_variable_cycles_bridge_hidden_turns_without_flat_holds(self):
        self.variable_motion()
        for sign in (1, -1):
            with self.subTest(sign=sign):
                truth = sign*self.truth
                filled, inferred, reports = self.fill(truth=truth)
                self.assertGreaterEqual(len(reports), 7)
                self.assertTrue(all(r['model'] == 'local_turn' for r in reports))
                self.assertLess(np.sqrt(np.mean((filled[inferred]-truth[inferred])**2)), .006)
                # Compare the reconstructed hidden path, not just its endpoints.
                self.assertLess(np.max(abs(filled[inferred]-truth[inferred])), .015)
                for report in reports:
                    gap = (self.times >= report['start_ms']) & (self.times < report['end_ms'])
                    a, b = np.flatnonzero(gap)[[0, -1]]
                    step = np.diff(filled[a-1:b+2])
                    self.assertLess(sign*step[0], 0)
                    self.assertGreater(sign*step[-1], 0)
                    self.assertLess(np.max(abs(step)), .02)

    def test_local_bridge_rejects_noise_discontinuity_stops_and_cuts(self):
        self.variable_motion()
        _, _, reports = self.fill()
        report = reports[3]
        at, end = report['start_ms'], report['end_ms']
        gap = (self.times >= at) & (self.times < end)
        rng = np.random.default_rng(51)
        for scenario in ('noise', 'offset', 'stop', 'cut', 'limit'):
            with self.subTest(scenario=scenario):
                truth = self.truth.copy(); hidden = self.hidden.copy()
                sections = np.zeros(len(truth), int); limit = 1500
                if scenario == 'noise': truth += rng.normal(0, .025, len(truth))
                if scenario == 'offset': truth[self.times >= end] += .2
                if scenario == 'stop':
                    truth[self.times >= end] = .01
                    hidden[self.times >= end] = False
                if scenario == 'cut': sections[self.times >= (at+end)/2] = 1
                if scenario == 'limit': limit = 100
                self.assertFalse(self.fill(truth, hidden, sections, limit)[1][gap].any())

    def test_local_bridge_uses_nearest_strokes_when_other_cycles_stay_visible(self):
        self.variable_motion()
        _, _, reports = self.fill()
        report = reports[3]
        hidden = (self.times >= report['start_ms']) & (self.times < report['end_ms'])
        filled, inferred, reports = self.fill(hidden=hidden)
        np.testing.assert_array_equal(inferred, hidden)
        self.assertEqual(reports[0]['model'], 'local_turn')
        self.assertLess(np.sqrt(np.mean((filled[inferred]-self.truth[inferred])**2)), .006)

    def test_local_bridge_does_not_require_many_cycles_or_extend_missing_edges(self):
        self.variable_motion()
        self.times = self.times[:180]; self.truth = self.truth[:180]; self.hidden = self.hidden[:180]
        _, inferred, reports = self.fill()
        self.assertGreaterEqual(len(reports), 1)
        self.assertTrue(all(r['model'] == 'local_turn' for r in reports))
        for edge in (self.times < 400, self.times > 2600):
            hidden = self.hidden | edge
            self.assertFalse(self.fill(hidden=hidden)[1][edge].any())

    def test_cancel_stops_before_frequency_fitting(self):
        values=self.truth.copy();values[self.hidden]=np.nan
        def stop(): raise KeyboardInterrupt('cancelled')
        with self.assertRaises(KeyboardInterrupt):
            repeat_gaps(self.times,values,np.zeros(len(values),int),interrupt=stop)

    def changing_strokes(self):
        self.times = np.arange(0, 10000, 1000/60)
        phase = 2*np.pi*(self.times/2000+.000000025*self.times**2)
        self.truth = .1*(1-.35*self.times/10000)*(1-np.cos(phase))
        fraction = (phase/(2*np.pi)) % 1
        # Neither side has a full visible lobe: every peak AND trough is hidden.
        self.hidden = ((fraction > .44) & (fraction < .56)) | (fraction < .1) | (fraction > .9)

    def test_brief_losses_when_both_ends_of_changing_strokes_are_hidden(self):
        self.changing_strokes()
        for sign in (1, -1):
            with self.subTest(sign=sign):
                truth = self.truth*sign
                filled, inferred, reports = self.fill(truth=truth)
                middle = self.hidden & (self.times > 1000) & (self.times < 9000)
                self.assertTrue(inferred[middle].all())
                self.assertGreaterEqual(sum(r['model']=='short_motion' for r in reports), 5)
                self.assertLess(np.sqrt(np.mean((filled[inferred]-truth[inferred])**2)), .003)
                self.assertLess(np.max(abs(filled[inferred]-truth[inferred])), .006)
                for report in reports:
                    gap = (self.times >= report['start_ms']) & (self.times < report['end_ms'])
                    a, b = np.flatnonzero(gap)[[0, -1]]
                    # Test the joins and interior, not merely exact endpoint values.
                    np.testing.assert_allclose(np.diff(filled[a-1:b+2]), np.diff(truth[a-1:b+2]), atol=.0015)

    def test_brief_local_bridge_still_rejects_noise_jumps_stops_and_missing_context(self):
        self.changing_strokes()
        _, _, reports = self.fill()
        report = next(r for r in reports if r['model']=='short_motion' and r['start_ms']>3000)
        gap = (self.times >= report['start_ms']) & (self.times < report['end_ms'])
        rng = np.random.default_rng(26)
        for scenario in ('noise','offset','stop','cut','limit'):
            truth = self.truth.copy(); hidden = self.hidden.copy(); sections = np.zeros(len(truth),int); limit=1500
            if scenario=='noise':truth+=rng.normal(0,.04,len(truth))
            if scenario=='offset':truth[self.times>=report['end_ms']]+=.25
            if scenario=='stop':
                truth[self.times>=report['end_ms']]=.01;hidden[self.times>=report['end_ms']]=False
            if scenario=='cut':sections[self.times>=(report['start_ms']+report['end_ms'])/2]=1
            if scenario=='limit':limit=30
            with self.subTest(scenario=scenario):self.assertFalse(self.fill(truth,hidden,sections,limit)[1][gap].any())
        # A short gap at the very end still has no observed return to join to.
        for hidden in (self.times>9700,(self.times>=100)&(self.times<350)):
            self.assertFalse(self.fill(hidden=hidden)[1][hidden].any())

    def test_brief_monotone_loss_does_not_invent_an_extra_turn(self):
        self.changing_strokes()
        self.hidden=(self.times>=3200)&(self.times<3234)
        filled,inferred,reports=self.fill()
        np.testing.assert_array_equal(inferred,self.hidden)
        self.assertEqual(reports[0]['model'],'short_motion')
        a,b=np.flatnonzero(self.hidden)[[0,-1]]
        self.assertTrue(np.all(np.diff(self.truth[a-1:b+2])<0))
        self.assertTrue(np.all(np.diff(filled[a-1:b+2])<0))

    def jittered_fast_stroke(self, missing=3):
        self.times=np.arange(0,650,1000/60)
        truth=.06*(1-np.cos(2*np.pi*(self.times-300)/330))
        a=18-missing//2; b=a+missing
        observed=truth.copy()
        # Uneven tracker steps keep their direction but spoil a quadratic fit.
        observed[a-2]=.95*truth[a-3]+.05*truth[a-1]
        observed[b+2]=.05*truth[b+1]+.95*truth[b+3]
        hidden=np.zeros(len(truth),bool);hidden[a:b]=True
        return truth,observed,hidden,a,b

    def test_few_lost_frames_between_jittered_fast_strokes(self):
        for missing in (1,3,5):
            truth,observed,hidden,a,b=self.jittered_fast_stroke(missing)
            for sign in (1,-1):
                with self.subTest(missing=missing,sign=sign):
                    filled,inferred,reports=self.fill(sign*observed,hidden)
                    np.testing.assert_array_equal(inferred,hidden)
                    self.assertLess(np.max(abs(filled[hidden]-sign*truth[hidden])),.006)
                    self.assertEqual(reports[0]['tangent_method'],'median_velocity')
                    steps=np.diff(sign*filled[a-1:b+1])
                    self.assertLess(steps[0],0);self.assertGreater(steps[-1],0)
                    self.assertLessEqual(np.count_nonzero(np.diff(np.sign(steps))),1)

    def test_jitter_tolerance_does_not_extend_to_long_or_unsupported_gaps(self):
        for scenario in ('reverse','stop','jump','cut','long','limit'):
            truth,observed,hidden,a,b=self.jittered_fast_stroke(9 if scenario=='long' else 3)
            sections=np.zeros(len(truth),int);limit=1500
            if scenario=='reverse':observed[a-2]=observed[a-1]*.2
            if scenario=='stop':observed[b:]=observed[b]
            if scenario=='jump':observed[b:]+=.2
            if scenario=='cut':sections[a:]=1
            if scenario=='limit':limit=20
            with self.subTest(scenario=scenario):
                self.assertFalse(self.fill(observed,hidden,sections,limit)[1].any())

    def locally_repeating_motion(self):
        self.times=np.arange(0,12000,20.)
        phase=2*np.pi*(self.times/400+.1*np.sin(self.times/850))
        self.truth=.08*np.sin(phase)
        # Fast turns keep disappearing while the pace drifts over the clip.
        # There is too little contiguous support for the short-velocity bridge.
        self.hidden=self.truth>.026
        return (self.times>=1600)&(self.times<1760)

    def test_local_rhythm_survives_distant_changes_of_pace(self):
        gap=self.locally_repeating_motion()
        for sign in (1,-1):
            with self.subTest(sign=sign):
                filled,inferred,reports=self.fill(sign*self.truth)
                self.assertTrue(inferred[gap].all())
                self.assertLess(np.max(abs(filled[gap]-sign*self.truth[gap])),.006)
                self.assertTrue(any(r['start_ms']==1600 and r.get('context_ms',6000)<6000 for r in reports))

    def test_local_rhythm_still_requires_agreement_and_observations_on_both_sides(self):
        gap=self.locally_repeating_motion()
        for scenario in ('stop','jump','changed_pace','noise','cut','limit'):
            truth=self.truth.copy();hidden=self.hidden.copy();sections=np.zeros(len(truth),int);limit=1500
            after=self.times>=1760
            if scenario=='stop':truth[after]=.02;hidden[after]=False
            if scenario=='jump':truth[after]+=.2
            if scenario=='changed_pace':
                truth[after]=.08*np.sin(2*np.pi*self.times[after]/600);hidden[after]=truth[after]>.026
            if scenario=='noise':truth+=np.random.default_rng(91).normal(0,.03,len(truth))
            if scenario=='cut':sections[self.times>=1660]=1
            if scenario=='limit':limit=100
            with self.subTest(scenario=scenario):
                self.assertFalse(self.fill(truth,hidden,sections,limit)[1][gap].any())


if __name__ == '__main__': unittest.main()
