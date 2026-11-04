"""Conservative edits to measured image curves, preserving time and lost intervals."""
from copy import deepcopy

import numpy as np

from .candidate_quality import motion_quality
from .core import spans, validate_actions


def quality(project):
    times=np.asarray(project['times_ms'],float);valid=np.asarray(project['valid'],bool)
    pixels=np.asarray(project['pixels'],float)[:,0,0]
    observed=valid & np.isfinite(pixels).all(axis=1)
    segments=np.asarray(project['segments'])
    step=float(np.median(np.diff(times))) if len(times)>1 else 0
    gaps=[dict(start_ms=float(times[a]),end_ms=float(times[b]) if b<len(times) else float(times[-1]+step))
          for a,b in spans(~observed,segments,times,250)]
    jumps,_=motion_quality(project['processed'],times,observed,segments)
    actions=project['scripts']['L0']['actions']
    positions=np.interp(times,[a['at'] for a in actions],[a['pos'] for a in actions])
    return dict(tracked_fraction=float(observed.mean()),jump_fraction=jumps,gaps=gaps[:12],
        longest_gap_ms=max((g['end_ms']-g['start_ms'] for g in gaps),default=0),
        range=float(np.percentile(positions[observed],95)-np.percentile(positions[observed],5)) if observed.any() else 0,
        clipped_fraction=project['metrics']['L0'].get('clipped_fraction',0))


def turns(values, minimum=5):
    result=[];direction=0;bottom=top=peak=plateau=0
    for i in range(1,len(values)):
        value=values[i]
        if not direction:
            if value<values[bottom]:bottom=i
            if value>values[top]:top=i
            if value-values[bottom]>=minimum:direction=1;peak=plateau=i
            elif values[top]-value>=minimum:direction=-1;peak=plateau=i
            continue
        delta=(value-values[peak])*direction
        if delta>=0:
            if delta>0 or values[i-1]!=value:peak=i
            plateau=i
        elif -delta>=minimum:
            result.append((peak,plateau,direction==1));direction=-direction;peak=plateau=i
    return result


def remove_drift(times, values):
    """Same envelope/progress method as Motion Studio's Remove slow drift."""
    extrema=turns(values)
    if len(extrema)<4:return values.copy(),False
    envelopes=[[(float((times[a]+times[b])/2),values[a]) for a,b,is_high in extrema if is_high==high] for high in (False,True)]
    # Both envelopes must move together; growth in stroke size is not drift.
    slopes=[float(v[-1][1]-v[0][1]) for v in envelopes]
    if slopes[0]*slopes[1]<=0 or min(abs(v) for v in slopes)<5:return values.copy(),False
    anchors=[(0,values[0])]
    for index,(a,b,high) in enumerate(extrema):
        other=envelopes[0 if high else 1]
        opposite=np.interp((times[a]+times[b])/2,[v[0] for v in other],[v[1] for v in other])
        target=50+(values[a]-opposite)/2
        if index==0:target=max(target,values[0]) if high else min(target,values[0])
        if index==len(extrema)-1:target=max(target,values[-1]) if high else min(target,values[-1])
        anchors.append((a,target))
        if b!=a:anchors.append((b,target))
    anchors.append((len(values)-1,values[-1]));result=values.copy()
    for (a,low),(b,high) in zip(anchors,anchors[1:]):
        difference=values[b]-values[a]
        fraction=(values[a:b+1]-values[a])/difference if difference else np.zeros(b-a+1)
        result[a:b+1]=low+(high-low)*fraction
    return result,True


def refine(project, *, invert=False, gain=1., drift=False):
    """Edit values only; raw tracking and the original project remain untouched."""
    if type(invert) is not bool or type(drift) is not bool or type(gain) not in (int,float) or not np.isfinite(gain) or not 1<=gain<=1.25:
        raise ValueError('Curve review allows inversion, conservative drift removal and gain from 1 to 1.25.')
    actions=project['scripts']['L0']['actions'];times=np.asarray([a['at'] for a in actions],float)
    original=np.asarray([a['pos'] for a in actions],float);values=original.copy();drift_sections=0
    observed=np.asarray(project['valid'],bool)&np.isfinite(np.asarray(project['pixels'],float)[:,0,0]).all(axis=1)
    if drift:
        sample_times=np.asarray(project['times_ms'])
        for a,b in spans(observed,project['segments'],sample_times,250):
            indices=np.flatnonzero((times>=sample_times[a])&(times<=sample_times[b-1]))
            if len(indices)<5:continue
            corrected,changed=remove_drift(times[indices],values[indices]);values[indices]=corrected;drift_sections+=changed
    if drift and not drift_sections:raise ValueError('No repeated strokes with shared baseline drift; slow movement was kept.')
    if gain>1 and quality(project)['range']<10:raise ValueError('Too little measured movement to amplify reliably.')
    edited=50+(values-50)*gain*(-1 if invert else 1)
    if np.mean((edited<0)|(edited>100))>.01:raise ValueError('The proposed adjustment would clip stroke peaks.')
    output=deepcopy(project);settings=output['config']['axis_settings']['L0'];old=project['config']['axis_settings']['L0']
    # Retain editable measured units so Motion Studio gain/invert controls agree
    # with the reviewed script. Only the drift correction changes processed data.
    if drift:
        processed=np.asarray(output['processed'],float)
        origin=output['metadata']['image_motion']['signal_origin']
        adjusted=np.interp(output['times_ms'],times,values)
        good=np.asarray(output['valid'],bool)
        processed[good,0]=origin+(adjusted[good]-old['center'])*old['range']/100*(-1 if old['invert'] else 1)
        output['processed']=[[float(v) if np.isfinite(v) else None for v in row] for row in processed]
    settings['range']/=gain;settings['invert']^=invert
    output['metadata']['image_motion']['invert']=settings['invert']
    output['scripts']['L0']['actions']=[dict(at=a['at'],pos=int(np.rint(np.clip(v,0,100)))) for a,v in zip(actions,edited)]
    output['metrics']['L0']['clipped_fraction']=float(np.mean((edited<0)|(edited>100)))
    validate_actions(output['scripts']['L0']['actions'])
    return output


def retry_improves(original, candidate):
    before,after=quality(original),quality(candidate)
    if not retry_preserves_tracking(original,candidate):return False
    return (after['tracked_fraction']>=before['tracked_fraction']+.02 or
            after['longest_gap_ms']<=before['longest_gap_ms']-200 or
            after['jump_fraction']<=before['jump_fraction']-.01)


def retry_preserves_tracking(original, candidate):
    before,after=quality(original),quality(candidate)
    return (after['tracked_fraction']>=before['tracked_fraction']-.005 and
            after['jump_fraction']<=before['jump_fraction']+.005 and
            after['longest_gap_ms']<=before['longest_gap_ms']+80)
