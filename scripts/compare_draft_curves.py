"""Compare paired draft curves with approved actions on the same presentation clock.

The input is a JSON array with start_ms, end_ms, approved (an action list),
before and after (each an object with actions and coverage between 0 and 1).
Empty outputs remain in the denominator. The paired comparison excludes them.
"""
import argparse
import json
from pathlib import Path

import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.signal import find_peaks


def interpolate(actions, clock):
    times = [a['at'] for a in actions]
    positions = [a['pos'] for a in actions]
    if not np.all(np.isfinite([times, positions])) or np.any(np.diff(times) <= 0):
        raise ValueError('Expected finite positions and increasing timestamps.')
    return np.interp(clock, times, positions)


def turns(signal):
    smooth = gaussian_filter1d(signal, 1)
    prominence = max(8., .22 * np.ptp(np.percentile(smooth, [5, 95])))
    return [(i, sign) for sign in (-1, 1)
            for i in find_peaks(sign * smooth, prominence=prominence, distance=4)[0]]


def turn_f1(approved, proposed):
    """Match a maximum to a maximum or a minimum to a minimum within 120 ms."""
    truth, draft = turns(approved), turns(proposed)
    distances = sorted((abs(i-j), i, j) for i, a in truth for j, b in draft
                       if a == b and abs(i-j) <= 3)
    used, paired = set(), set()
    for _, i, j in distances:
        if i not in used and j not in paired:
            used.add(i)
            paired.add(j)
    return 2 * len(used) / max(1, len(truth) + len(draft))


def measure(record, clock, truth):
    if not record['actions']:
        return None
    coverage = record['coverage']
    if not 0 <= coverage <= 1:
        raise ValueError('Coverage must be a fraction.')
    proposed = interpolate(record['actions'], clock)
    if proposed.std() < 1:
        return None
    error = float(np.mean(abs(truth - proposed)))
    correlation = float(np.corrcoef(truth, proposed)[0, 1])
    return dict(mae=error, correlation=correlation, turn_f1=turn_f1(truth, proposed),
                passed=correlation >= .8 and error <= 15 and coverage >= .85)


def compare(records):
    samples = []
    for row in records:
        clock = np.arange(row['start_ms'], row['end_ms'], 40.)
        if len(clock) < 3 or not row['approved']:
            raise ValueError('Each interval needs approved actions and at least three samples.')
        truth = interpolate(row['approved'], clock)
        if truth.std() < 1:
            raise ValueError('An approved interval has too little movement to compare.')
        samples.append([measure(row[key], clock, truth) for key in ('before', 'after')])
    paired = [pair for pair in samples if all(pair)]
    result = dict(total=len(samples), paired=len(paired))
    for i, key in enumerate(('before', 'after')):
        measured = [pair[i] for pair in samples if pair[i]]
        result[key] = dict(curves=len(measured), passed=sum(r['passed'] for r in measured),
                           paired_mean={m: round(float(np.mean([p[i][m] for p in paired])), 4)
                                        for m in ('mae', 'correlation', 'turn_f1')} if paired else None)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('cases', type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(json.loads(args.cases.read_bytes())), indent=2, allow_nan=False))
