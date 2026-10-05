"""Shape evidence for choosing a draft; never modifies an extracted curve."""
import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.signal import correlate, find_peaks

from .core import spans

VERSION = 1


def motion_quality(processed, times, valid, segments, max_gap_ms=250):
    source = np.asarray(processed, float)[:, :3]
    times, segments = np.asarray(times), np.asarray(segments)
    valid = np.asarray(valid, bool) & np.isfinite(source).all(axis=1)
    continuous = valid[1:] & valid[:-1] & (np.diff(segments)==0) & (np.diff(times)<=max_gap_ms)
    steps = np.linalg.norm(np.diff(source, axis=0), axis=1)[continuous]
    jumps = float(np.mean(steps>max(.1, np.median(steps)*8))) if len(steps) else 1.
    lag = min(max(1, round(200/max(1, np.median(np.diff(times))))), max(1, len(source)-1))
    breaks = np.r_[0, np.cumsum(~continuous)]
    connected = (breaks[lag:]==breaks[:-lag]) & valid[lag:] & valid[:-lag]
    displacements = (source[lag:]-source[:-lag])[connected]
    variation = float(np.linalg.norm(np.std(displacements, axis=0))) if len(displacements) else 0.
    return jumps, variation


def candidate_score(reliability, features, coverage, jumps):
    # Checked against approved scene choices. Retain tracking evidence while
    # rewarding repeatable strokes instead of full range or travel alone.
    shape = (.15*features['stroke_strength'] + .2*features['rhythm'] +
             .2*features['regularity'] + .05*features['smoothness'])
    usable = min(1., coverage/.8)*max(0., 1-10*jumps)
    return round(max(0., .4*reliability + usable*shape), 4)


def curve_features(actions, times, valid, segments, max_gap_ms=250):
    """Measure repeated, substantial reversals inside continuous valid spans.

    Uniform sampling makes the result independent of action simplification and
    frame rate. Cuts and missing poses cannot contribute artificial strokes.
    """
    result = dict(stroke_strength=0., rhythm=0., regularity=0., smoothness=0.)
    if len(actions) < 2 or len(times) < 3:
        return result
    at = np.asarray([a['at'] for a in actions], float)
    pos = np.asarray([a['pos'] for a in actions], float)
    total = 0.
    for left, right in spans(valid, segments, times, max_gap_ms):
        start, end = max(times[left], at[0]), min(times[right-1], at[-1])
        if end-start < 360:
            continue
        # Long clips remain bounded; ordinary scenes use 25 Hz.
        step = max(40., (end-start)/50000)
        grid = np.arange(start, end, step)
        values = np.interp(grid, at, pos)
        smooth = gaussian_filter1d(values, 40/step, mode='nearest')
        extent = np.percentile(smooth, 95)-np.percentile(smooth, 5)
        prominence = max(8., extent*.18)
        peaks, up = find_peaks(smooth, prominence=prominence, distance=max(1, round(120/step)))
        troughs, down = find_peaks(-smooth, prominence=prominence, distance=max(1, round(120/step)))
        strengths = np.r_[up['prominences'], down['prominences']]
        turns = np.sort(np.r_[peaks, troughs])
        intervals = np.diff(turns)*step
        repeated = min(1., len(turns)/4)
        regularity = 1/(1+np.std(intervals)/np.mean(intervals)) if len(intervals)>1 else 0.
        rhythm = 0.
        if len(smooth)>25 and np.std(smooth)>1:
            centered = smooth-np.mean(smooth)
            ac = correlate(centered, centered, method='fft', mode='full')[len(smooth)-1:]
            ac /= ac[0]
            first, last = max(1, round(240/step)), min(round(8000/step)+1, len(smooth)//2)
            repeats, _ = find_peaks(ac[first:last], prominence=.03)
            rhythm = max(0., max(ac[first+repeats], default=0.))
        values = dict(stroke_strength=min(1., float(np.median(strengths))/60)*repeated if len(strengths) else 0.,
                      rhythm=rhythm*repeated, regularity=regularity*repeated,
                      smoothness=1-min(1., 4*np.mean(np.abs(values-smooth))/max(2., np.std(smooth))))
        weight = end-start
        for key in result:
            result[key] += float(values[key])*weight
        total += weight
    return {key: round(value/total, 6) if total else 0. for key, value in result.items()}
