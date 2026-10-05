import unittest

import numpy as np

from sam3d_funscript.candidate_quality import candidate_score, curve_features, motion_quality


class CandidateQualityTests(unittest.TestCase):
    def features(self, values, times=None, valid=None, segments=None):
        times=np.arange(len(values))*40. if times is None else np.asarray(times)
        valid=np.ones(len(times),bool) if valid is None else valid
        segments=np.zeros(len(times),int) if segments is None else segments
        actions=[{'at':float(t),'pos':float(p)} for t,p in zip(times,values)]
        return curve_features(actions,times,valid,segments)

    def score(self, values):
        return candidate_score(.95,self.features(values),1,0)

    def test_repeated_strokes_beat_drift_small_jitter_and_a_final_spike(self):
        t=np.arange(300)*.04
        cyclic=50+40*np.sin(2*np.pi*t)
        drift=np.linspace(0,100,len(t))
        jitter=50+3*np.sin(2*np.pi*t*6)
        spike=np.r_[np.full(len(t)-4,50),60,75,90,100]
        for bad in (drift,jitter,spike):
            self.assertGreater(self.score(cyclic),self.score(bad)+.2)

    def test_regularity_does_not_reward_a_faster_cadence(self):
        t=np.arange(800)*.04
        slow=50+40*np.sin(2*np.pi*t*.5)
        fast=50+40*np.sin(2*np.pi*t*2)
        self.assertLess(abs(self.score(slow)-self.score(fast)),.08)

    def test_good_shape_cannot_hide_unreliable_tracking(self):
        f=self.features(50+40*np.sin(np.arange(300)*.25))
        good=candidate_score(.9,f,1,0)
        self.assertLess(candidate_score(.6,f,.2,0),good-.3)
        self.assertLess(candidate_score(.6,f,1,.1),good-.3)

    def test_uniform_sampling_ignores_action_density_and_frame_rate(self):
        values=lambda t:50+35*np.sin(2*np.pi*t/1000)
        a=np.arange(0,12000,1000/24);b=np.arange(0,12000,1000/60)
        first=self.features(values(a),a);second=self.features(values(b),b)
        for key in first:self.assertAlmostEqual(first[key],second[key],delta=.04)
        # Exactly the same piecewise linear curve with extra collinear actions.
        at=np.arange(0,12001,500.);pos=50+40*np.where(np.arange(len(at))%2,1,-1)
        dense=np.arange(0,12001,40.);valid=np.ones(len(dense),bool);segments=np.zeros(len(dense),int)
        sparse=[{'at':float(t),'pos':float(p)} for t,p in zip(at,pos)]
        actions=[{'at':float(t),'pos':float(p)} for t,p in zip(dense,np.interp(dense,at,pos))]
        a=curve_features(sparse,dense,valid,segments);b=curve_features(actions,dense,valid,segments)
        for key in a:self.assertAlmostEqual(a[key],b[key],delta=.02)

    def test_cuts_gaps_and_missing_poses_do_not_create_strokes_or_pose_jumps(self):
        n=300;times=np.arange(n)*40.;segments=np.arange(n)//50
        values=np.where(segments%2,90.,10.)
        source=np.zeros((n,6));source[:,0]=values
        f=self.features(values,times,segments=segments)
        self.assertEqual(f['stroke_strength'],0);self.assertEqual(f['rhythm'],0)
        self.assertEqual(motion_quality(source,times,np.ones(n,bool),segments),(0.,0.))
        times[150:]+=1000;source[150:,0]+=200
        valid=np.ones(n,bool);valid[149:152]=False
        self.assertEqual(motion_quality(source,times,valid,segments),(0.,0.))
        f=self.features(values,times,valid,segments)
        self.assertEqual(f['stroke_strength'],0)

    def test_short_empty_and_still_curves_return_finite_features(self):
        for n in (1,2,10,400):
            f=self.features(np.full(n,50.));self.assertTrue(all(np.isfinite(list(f.values()))))
            self.assertEqual(f['stroke_strength'],0)
            self.assertEqual(f['rhythm'],0);self.assertEqual(f['regularity'],0)
        self.assertEqual(sum(self.features(np.full(40,50.),valid=np.zeros(40,bool)).values()),0)


if __name__=='__main__':unittest.main()
