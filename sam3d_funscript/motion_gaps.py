"""Bounded motion interpolation between observed image-motion samples."""
import numpy as np
from scipy.signal import find_peaks

from .core import spans


def _basis(time, frequency):
    phase = 2*np.pi*frequency*time
    return np.column_stack((np.ones(len(time)), time, np.sin(phase), np.cos(phase),
                            np.sin(2*phase), np.cos(2*phase)))


def _fit(time, values, frequency):
    matrix = _basis(time, frequency)
    coefficients, _, rank, singular = np.linalg.lstsq(matrix, values, rcond=None)
    if rank < 6 or singular[0]/singular[-1] > 1000:
        return None
    # Avoid explaining a single observed cycle as the second harmonic of an
    # unsupported longer cycle, or amplifying almost stationary tracking noise.
    fundamental = np.linalg.norm(coefficients[2:4])
    if fundamental < max(.001, .25*np.linalg.norm(coefficients[4:])):
        return None
    error = float(np.sqrt(np.mean((matrix@coefficients-values)**2))/max(np.std(values), .001))
    return coefficients, error


def _local_turn(times, values, observed, sections, a, b):
    """Bridge one hidden turn between two similar, observed strokes.

    A constant-frequency model can reject natural changes in pace and amplitude.
    Here the neighbouring visible lobes establish repetition, while endpoint
    velocities determine a cubic Hermite bridge. Only original observations
    support a bridge; estimates never become evidence for another estimate.
    """
    same = sections == sections[a]
    left = np.flatnonzero(observed & same & (times < times[a]) & (times >= times[a]-4000))
    right = np.flatnonzero(observed & same & (times >= times[b]) & (times <= times[b]+4000))
    # Use the contiguous observed stroke on each side, without crossing a loss.
    left = left[np.flatnonzero(np.r_[True, np.diff(left) != 1])[-1]:] if len(left) else left
    stops = np.flatnonzero(np.diff(right) != 1)
    if len(stops):
        right = right[:stops[0]+1]
    if min(len(left), len(right)) < 9:
        return None

    def tangent(indices, endpoint):
        clock = (times[indices]-times[endpoint])/1000
        coefficients = np.polyfit(clock, values[indices], 2)
        error = np.sqrt(np.mean((np.polyval(coefficients, clock)-values[indices])**2))
        return coefficients[1], error

    count = min(7, max(4, int(min(len(left), len(right))*.18)))
    slope_left, error_left = tangent(left[-count:], a-1)
    slope_right, error_right = tangent(right[:count], b)
    if slope_left*slope_right >= 0:
        return None
    direction = 1 if slope_left < 0 else -1
    lobes = []
    durations = []
    for side, indices in enumerate((left, right)):
        signal = direction*values[indices]
        # A neighbouring cycle may remain fully visible. Stop at its trough
        # instead of rejecting the whole run for containing several strokes.
        troughs, _ = find_peaks(-signal, prominence=max(.01, .3*float(np.ptp(signal))))
        if len(troughs):
            indices = indices[troughs[-1]:] if side == 0 else indices[:troughs[0]+1]
            signal = direction*values[indices]
            # Compare like portions when the neighbouring trough was visible
            # further down than the boundary of this particular occlusion.
            level = signal[-1] if side == 0 else signal[0]
            crossing = np.flatnonzero(signal >= level)
            indices = indices[crossing[0]:] if side == 0 else indices[:crossing[-1]+1]
            signal = direction*values[indices]
        peak = int(np.argmax(signal))
        if peak < 3 or peak > len(signal)-4:
            return None
        amplitude = min(signal[peak]-signal[0], signal[peak]-signal[-1])
        if amplitude < .01 or abs(signal[0]-signal[-1]) > .4*amplitude:
            return None
        # A lobe must be a clean rise/fall, rather than noise or several turns.
        if np.sum(abs(np.diff(signal))) > 1.3*(2*signal[peak]-signal[0]-signal[-1]):
            return None
        shape = np.r_[np.interp(np.linspace(times[indices[0]], times[indices[peak]], 25), times[indices], signal),
                      np.interp(np.linspace(times[indices[peak]], times[indices[-1]], 25), times[indices], signal)]
        shape = (shape-min(signal[0], signal[-1]))/(signal[peak]-min(signal[0], signal[-1]))
        lobes.append((amplitude, times[indices[peak]], shape))
        durations.append(times[indices[-1]]-times[indices[0]])
    amplitude = float(np.mean([lobe[0] for lobe in lobes]))
    period = float(lobes[1][1]-lobes[0][1])
    duration = times[b]-times[a-1]
    if not 200 <= period <= 4000 or duration > .65*period:
        return None
    if max(durations) > 1.6*min(durations) or any(not .35*period <= d <= 1.35*period for d in durations):
        return None
    if max(lobe[0] for lobe in lobes) > 2.5*min(lobe[0] for lobe in lobes):
        return None
    if max(error_left, error_right) > .04*amplitude or abs(values[a-1]-values[b]) > .4*amplitude:
        return None
    error = float(np.sqrt(np.mean((lobes[0][2]-lobes[1][2])**2)))
    if error > .16:
        return None
    u = (times[a-1:b+1]-times[a-1])/duration
    prediction = ((2*u**3-3*u**2+1)*values[a-1] + (u**3-2*u**2+u)*slope_left*duration/1000
                  + (-2*u**3+3*u**2)*values[b] + (u**3-u**2)*slope_right*duration/1000)
    if np.ptp(prediction) > .65*amplitude:
        return None
    return prediction[1:-1], dict(period_ms=period, fit_error=error, model='local_turn')


def _periodic_bridge(times, values, observed, sections, a, b, frame_ms, interrupt, context_ms=6000):
    same = sections == sections[a]
    left = np.flatnonzero(observed & same & (times < times[a]) & (times >= times[a-1]-context_ms))
    right = np.flatnonzero(observed & same & (times >= times[b]) & (times <= times[b]+context_ms))
    if min(len(left), len(right)) < 16:
        return None
    duration = min(times[left[-1]]-times[left[0]], times[right[-1]]-times[right[0]])
    minimum, maximum = max(200., frame_ms*6), min(4000., duration/1.5)
    if maximum <= minimum:
        return None
    # Bound CPU work for high-frame-rate clips; fit using actual timestamps.
    left = left[np.linspace(0, len(left)-1, min(len(left), 192)).astype(int)]
    right = right[np.linspace(0, len(right)-1, min(len(right), 192)).astype(int)]
    context = np.r_[left, right]
    clock = (times-times[a-1])/1000
    frequency_low, frequency_high = 1000/maximum, 1000/minimum
    best = None
    for resolution in (160, 31, 21):
        if interrupt:
            interrupt()
        frequencies = np.linspace(frequency_low, frequency_high, resolution)
        for frequency in frequencies:
            fit = _fit(clock[context], values[context], frequency)
            if fit is not None and (best is None or fit[1] < best[2]):
                best = (frequency, *fit)
        if best is None:
            break
        step = frequencies[1]-frequencies[0]
        frequency_low = max(1000/maximum, best[0]-step)
        frequency_high = min(1000/minimum, best[0]+step)
    if best is None or best[2] > .2:
        return None
    frequency, coefficients, error = best
    period = 1000/frequency
    if times[b]-times[a-1] > 1.5*period:
        return None
    before, after = _fit(clock[left], values[left], frequency), _fit(clock[right], values[right], frequency)
    if before is None or after is None or max(before[1], after[1]) > .2:
        return None
    bridge = _basis(clock[a-1:b+1], frequency)
    amplitude = max(float(np.ptp(values[context])), .002)
    agreement = float(np.max(np.abs(bridge@before[0]-bridge@after[0]))/amplitude)
    if agreement > .2:
        return None
    prediction = bridge@coefficients
    # Meet the two observed endpoints exactly; never replace their values.
    fraction = (times[a-1:b+1]-times[a-1])/(times[b]-times[a-1])
    prediction += (values[a-1]-prediction[0])*(1-fraction)+(values[b]-prediction[-1])*fraction
    low, high = np.min(values[context]), np.max(values[context])
    if np.min(prediction) < low-.5*amplitude or np.max(prediction) > high+.5*amplitude:
        return None
    return prediction[1:-1], dict(period_ms=float(period), fit_error=error, disagreement=agreement, model="periodic", context_ms=context_ms)


def _short_bridge(times, values, observed, sections, a, b):
    """Join a brief loss using clean local velocities, without a fixed rhythm.

    Partial views can hide both ends of successive strokes. Requiring a whole
    visible lobe on each side then rejects even an otherwise smooth 200 ms gap.
    Restrict this fallback to 400 ms, with longer contiguous observed support
    on BOTH sides. No inferred sample contributes evidence to another bridge.
    """
    duration = (times[b]-times[a-1])/1000
    if duration > .4:
        return None
    left = np.arange(np.searchsorted(times, times[a-1]-1500), a)
    right = np.arange(b, np.searchsorted(times, times[b]+1500, side='right'))
    for side, indices in enumerate((left, right)):
        bad = np.flatnonzero(~observed[indices] | (sections[indices] != sections[a]))
        if side == 0:
            left = indices[bad[-1]+1:] if len(bad) else indices
        else:
            right = indices[:bad[0]] if len(bad) else indices
    if min(len(left), len(right)) < 4:
        return None
    support = min(times[left[-1]]-times[left[0]], times[right[-1]]-times[right[0]])/1000
    if duration > .8*support:
        return None
    excursions = [float(np.ptp(values[left])), float(np.ptp(values[right]))]
    amplitude = max(excursions)
    # A stopped or almost stationary side is not evidence of continued motion.
    if amplitude < .01 or min(excursions) < .15*amplitude:
        return None
    if abs(values[b]-values[a-1]) > .6*amplitude:
        return None
    slopes, errors = [], []
    for indices, endpoint in ((left, a-1), (right, b)):
        nearby = indices[abs(times[indices]-times[endpoint]) <= 105]
        if len(nearby) < 4:
            nearby = indices[-4:] if endpoint == a-1 else indices[:4]
        if len(nearby) > 16:
            nearby = nearby[np.linspace(0, len(nearby)-1, 16).astype(int)]
        clock = (times[nearby]-times[endpoint])/1000
        coefficients = np.polyfit(clock, values[nearby], 2)
        slopes.append(coefficients[1])
        errors.append(float(np.sqrt(np.mean((np.polyval(coefficients, clock)-values[nearby])**2)))/amplitude)
    fit_details = dict(fit_error=max(errors), tangent_method='quadratic')
    if max(errors) > .025:
        # A few lost frames can sit between clear strokes with uneven tracker
        # steps. A quadratic over 100 ms then spans too much of a fast cycle or
        # chases a single tracking jump. Use the median velocity only for very
        # brief gaps with five monotone observations on EACH side. This tolerates
        # uneven speed, but does not treat noisy direction changes as motion.
        if duration > .12 or min(len(left), len(right)) < 5:
            return None
        slopes = []
        for nearby in (left[-5:], right[:5]):
            if times[nearby[-1]]-times[nearby[0]] > 150:
                return None
            velocity = np.diff(values[nearby])/(np.diff(times[nearby])/1000)
            slope = float(np.median(velocity))
            if not np.all(velocity*slope > 0):
                return None
            slopes.append(slope)
        fit_details = dict(tangent_method='median_velocity')
    y0, y1 = values[a-1], values[b]
    v0, v1 = slopes
    coefficients = [2*y0-2*y1+duration*(v0+v1), -3*y0+3*y1-duration*(2*v0+v1), duration*v0, y0]
    roots = np.roots([3*coefficients[0], 2*coefficients[1], coefficients[2]])
    turns = [float(r.real) for r in roots if abs(r.imag) < 1e-8 and 0 < r.real < 1]
    # A brief bridge may pass one hidden turn, never invent an extra oscillation.
    if len(turns) > 1:
        return None
    extrema = np.polyval(coefficients, [0, *turns, 1])
    if min(extrema) < min(y0, y1)-.5*amplitude or max(extrema) > max(y0, y1)+.5*amplitude:
        return None
    fraction = (times[a:b]-times[a-1])/(times[b]-times[a-1])
    return np.polyval(coefficients, fraction), dict(model='short_motion', **fit_details, support_ms=float(support*1000))


def repeat_gaps(times, values, segments, max_gap_ms=1500, interrupt=None):
    """Fill bounded gaps supported by repeating or short local motion.

    Input samples and visibility stay untouched. Context always uses observed
    values, including earlier/later cycles with their own missing portions.
    No extrapolation is made before the first or after the last observation.
    """
    times = np.asarray(times, float)
    values = np.asarray(values, float)
    filled = values.copy(); observed = np.isfinite(values)
    inferred = np.zeros(len(values), bool); reports = []
    if len(times) < 4 or max_gap_ms <= 0:
        return filled, inferred, reports
    sections = np.r_[0, np.cumsum((np.diff(segments) != 0) | (np.diff(times) > 250))]
    frame_ms = float(np.median(np.diff(times)))
    for a, b in spans(~observed, sections, times, 250):
        if interrupt:
            interrupt()
        if a == 0 or b == len(times) or not observed[a-1] or not observed[b]:
            continue
        if sections[a-1] != sections[b] or times[b]-times[a-1] > max_gap_ms:
            continue
        estimate = _periodic_bridge(times, values, observed, sections, a, b, frame_ms, interrupt)
        if estimate is None:
            estimate = _local_turn(times, values, observed, sections, a, b)
        if estimate is None:
            estimate = _short_bridge(times, values, observed, sections, a, b)
        if estimate is None:
            # A distant change of pace can invalidate the six-second fit even
            # when the cycles around this gap agree. Narrow the observed context
            # while retaining both-side fit, support and disagreement checks.
            for context_ms in (3000, 1500, 750, 500):
                estimate = _periodic_bridge(times, values, observed, sections, a, b, frame_ms, interrupt, context_ms)
                if estimate is not None:
                    break
        if estimate is None:
            continue
        prediction, details = estimate
        filled[a:b] = prediction; inferred[a:b] = True
        reports.append(dict(start_ms=float(times[a]), end_ms=float(times[b]), method='repeat',
                            **details))
    return filled, inferred, reports
